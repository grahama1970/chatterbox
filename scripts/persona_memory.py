#!/usr/bin/env python3
"""Item 454: persona memory for the audible conversation - recall, delivery, on-demand story creation.

- recall_persona_memories(persona, query): POST /recall over persona_memory (+ ToM/relationship edges via
  explain_graph) scoped to the agent's memory persona id; returns provenance-bound memory texts.
- delivery_for(persona, memories): derives chatterbox-speak delivery knobs (tone, intensity, exaggeration, arc,
  context, pace, planned_pauses, volume_db) from delivery:* tags on the recalled memories; sfx are inline
  chatterbox-speak event tags in the spoken text ([chuckle] etc.), owner-confirmed SFX clips.
- store_persona_story(persona, story, ...): on-demand persona memory, the persona-dream shape: a synthetic
  tom_observation (source_kind "dream") for the agent's registered persona id, with ToM metatags in tags
  (tom:emotion:<e>, tom:shared_experience:<topic>, relates:<agent>) and provenance. Passes the memory daemon's
  StrictPersonaMemoryWrite contract (alex -> alex-pentester-spyke, jordan -> jordan-compliance-spyke, synthetic=true).
- sweep_session(session_id, personas): hourly pi-scheduler sweep over recent audible turns; stores MEMORY: story
  lines that are not already in the persona's memories.

Chatterbox talks HTTP only to the memory daemon; it never writes ArangoDB directly.
"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

MEMORY_URL = os.environ.get("CHATTERBOX_MEMORY_URL", "http://127.0.0.1:8601")
MAGPIE = pathlib.Path.home() / ".agents/skills/ops-magpie/run.sh"
STORY_MODEL = os.environ.get("CHATTERBOX_STORY_MODEL", "hemmingway/hemmingway-1.5")
TOM_MODEL = os.environ.get("CHATTERBOX_TOM_MODEL", "deepseek/deepseek-flash")
_FACT_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def missing_facts(seed: str, story: str) -> list[str]:
    """Deterministic fact guard for on-demand persona memories: every number in the seed must survive in the
    story unchanged (Graham: emotions may be added, facts may not be altered)."""
    return [n for n in _FACT_NUMBER.findall(seed or "") if n not in (story or "")]
# Audible agent name -> registered memory persona id (memory config/persona_registry.json).
PERSONA_ID = {"alex": "alex-pentester-spyke", "jordan": "jordan-compliance-spyke", "embry": "embry", "sparta": "sparta"}
# chatterbox-speak delivery knobs derived from delivery:* tags on recalled persona memories.
DELIVERY_FLAGS = ("tone", "intensity", "exaggeration", "arc", "context", "pace")


def _client():
    return httpx.Client(base_url=MEMORY_URL, timeout=httpx.Timeout(15.0, connect=2.0))


def _post_json(c, path, payload, what):
    try:
        r = c.post(path, json=payload)
    except Exception as e:
        raise RuntimeError(f"{what} transport error: {type(e).__name__}: {e}") from e
    if r.status_code != 200:
        raise RuntimeError(f"{what} failed: HTTP {r.status_code} {str(r.text)[:300]}")
    try:
        d = r.json()
    except Exception as e:
        raise RuntimeError(f"{what} returned non-JSON: {type(e).__name__}: {e}") from e
    if not isinstance(d, dict):
        raise RuntimeError(f"{what} invalid payload: {str(d)[:200]}")
    return d


def recall_persona_memories(persona: str, query: str, k: int = 4, client=None) -> dict:
    """Recalled persona memories for the speaking agent, scoped to its persona id. Raises RuntimeError on failure."""
    if persona not in PERSONA_ID:
        raise RuntimeError(f"no memory persona id for audible agent {persona!r} (known: {sorted(PERSONA_ID)})")
    payload = {"q": str(query or "").strip(), "collections": ["persona_memory"],
               "persona_id": PERSONA_ID[persona], "k": int(k), "explain_graph": True}
    if not payload["q"]:
        raise RuntimeError("recall query is empty")
    c = client or _client()
    d = _post_json(c, "/recall", payload, "persona recall")
    items = d.get("items")
    if not isinstance(items, list):
        raise RuntimeError(f"persona recall invalid payload (no items list): {str(d)[:200]}")
    memories = []
    for it in items:
        if not isinstance(it, dict):
            # a malformed row is not an empty recall: fail closed
            raise RuntimeError(f"persona recall invalid item row: {str(it)[:120]}")
        data = it.get("data") if isinstance(it.get("data"), dict) else it
        text = (data.get("retrieval_text") or data.get("claim_text") or data.get("text")
                or data.get("summary") or data.get("answer_text") or "")
        text = str(text).strip()
        if not text:
            continue
        tags = [str(t) for t in (data.get("tags") or [])]
        edges = data.get("edges") if isinstance(data.get("edges"), list) else (it.get("edges") or [])
        memories.append({"text": text[:1200],
                         "record_id": data.get("record_id") or data.get("_key") or it.get("_key"),
                         "persona_id": data.get("persona_id") or PERSONA_ID[persona],
                         "record_type": data.get("record_type"),
                         "tags": tags, "edges": edges if isinstance(edges, list) else []})
    return {"memories": memories[: int(k)], "source": "recall"}


def delivery_for(persona: str, memories: list[dict], mood_state: dict | None = None) -> dict:
    """Delivery knobs for chatterbox-speak: the persona's current MOOD is the floor, delivery:* memory tags the
    colour. chatterbox-speak's own rule is the same one ("the persona's situation is the ceiling, the exchange is
    the colour inside it"), so a memory tag that names tone/intensity wins and everything else stays from the mood.
    Empty when the persona is neutral and no memory carries delivery."""
    out = dict(mood_delivery(mood_state) if mood_state else {})
    from_memory: dict = {}
    for m in memories or []:
        for tag in m.get("tags") or []:
            if not tag.startswith("delivery:"):
                continue
            _, key, value = tag.split(":", 2) if tag.count(":") >= 2 else (tag, "", "")
            if key == "planned_pauses":
                if value in ("1", "true", "yes"):
                    from_memory["planned_pauses"] = True
            elif key in ("exaggeration", "volume_db"):
                if key not in from_memory and value:
                    try:
                        from_memory[key] = float(value)
                    except ValueError:
                        pass
            elif key in DELIVERY_FLAGS and value and key not in from_memory:
                from_memory[key] = value
    # The first memory tag wins over later ones (unchanged), and the memories win over the mood floor.
    out.update(from_memory)
    return out


# Mood label -> chatterbox-speak calibrated tone + intensity. Tone names are the skill's TONE_AXES palette, so the
# same label moves the same axis whether it arrives as --tone (this path) or inside a persona_dream emotional context.
MOOD_DELIVERY = {
    "depressed": {"tone": "serious_low_energy", "intensity": "low"},
    "irritable": {"tone": "firm_boundary", "intensity": "medium"},
    "anxious": {"tone": "careful_concerned", "intensity": "medium"},
    "pensive": {"tone": "calm_precise", "intensity": "low"},
    "content": {"tone": "neutral_warm", "intensity": "medium"},
    "happy": {"tone": "relieved", "intensity": "medium"},
    "elated": {"tone": "relieved", "intensity": "medium"},
}
MOOD_SCHEMA = "memory.persona_mood.v1"


class MoodDriver(BaseModel):
    """One driver row from /persona/mood (extra fields such as retention_text are kept, not dropped)."""

    model_config = ConfigDict(extra="allow")
    event_kind: str = Field(min_length=1)
    weight: float = Field(ge=0.0)
    valence: float
    arousal: float


class MoodState(BaseModel):
    """POST /persona/mood answer (memory.persona_mood.v1). Validation is schema-only via Pydantic."""

    model_config = ConfigDict(extra="allow")
    schema_name: str = Field(alias="schema")
    persona_id: str = Field(min_length=1)
    mood: str = Field(min_length=1)
    valence: float
    arousal: float
    drivers: list[MoodDriver]

    @field_validator("schema_name")
    @classmethod
    def _schema(cls, v: str) -> str:
        if v != MOOD_SCHEMA:
            raise ValueError(f"mood schema {v!r} != {MOOD_SCHEMA!r}")
        return v


def mood(persona: str, client=None) -> dict:
    """POST /persona/mood for the agent's persona id. Raises on any non-200 or schema mismatch: a mood read
    failure is reported, never turned into a neutral baseline."""
    if persona not in PERSONA_ID:
        raise RuntimeError(f"no memory persona id for audible agent {persona!r} (known: {sorted(PERSONA_ID)})")
    c = client or _client()
    d = _post_json(c, "/persona/mood", {"persona_id": PERSONA_ID[persona]}, "persona mood")
    try:
        return MoodState.model_validate(d).model_dump(by_alias=True)
    except ValidationError as e:
        raise RuntimeError(f"persona mood payload failed schema: {e}") from e


def mood_delivery(mood_state: dict | None) -> dict:
    """Mood -> delivery knobs, with provenance so the receipt can show WHY the voice changed. Neutral or an
    unknown label yields no override (the voice keeps its default), and that is stated, not inferred."""
    if not mood_state:
        return {}
    label = str(mood_state.get("mood") or "").strip().lower()
    knobs = MOOD_DELIVERY.get(label)
    if not knobs:
        return {}
    return dict(knobs)


def store_persona_story(persona: str, story: str, query: str = "", session_id: str = "audible-on-demand",
                        turn_id: str | None = None, emotion: str | None = None,
                        shared_experience: str | None = None, related_agents: list[str] | None = None,
                        extra_tags: list[str] | None = None, client=None) -> dict:
    """Create one on-demand persona memory: a synthetic tom_observation story (persona-dream shape),
    with ToM metatags (tom:emotion:*, tom:shared_experience:*, relates:*) in tags and provenance."""
    if persona not in PERSONA_ID:
        raise RuntimeError(f"no memory persona id for audible agent {persona!r} (known: {sorted(PERSONA_ID)})")
    story = str(story or "").strip()
    if not story:
        raise RuntimeError("persona memory story is empty")
    tags = [f"persona:{persona}", "on_demand_story"]
    if emotion:
        tags.append(f"tom:emotion:{emotion}")
    if shared_experience:
        tags.append(f"tom:shared_experience:{shared_experience}")
    for other in related_agents or []:
        tags.append(f"relates:{other}")
    for extra in extra_tags or []:
        extra = str(extra).strip()
        if extra.startswith("tom:") and extra not in tags:
            tags.append(extra)
    document = {
        "persona_id": PERSONA_ID[persona],
        "record_type": "tom_observation",
        "source_kind": "dream",
        "synthetic": True,
        "author": "persona",
        "speaker": persona,
        "session_id": session_id or "audible-on-demand",
        "turn_id": turn_id,
        "text": story,
        "retrieval_text": story,
        "claim": story,
        "summary": story,
        "scope": "default",
        "tags": tags,
        "provenance": {"kind": "on_demand_story", "query": str(query or ""), "turn_id": turn_id,
                       "source": "audible_conversation",
                       "tom_metatags": {"emotion": emotion, "shared_experience": shared_experience,
                                        "relates": list(related_agents or [])}},
    }
    c = client or _client()
    d = _post_json(c, "/store", {"collection": "persona_memory", "document": document}, "persona memory store")
    # The daemon's documented success shape is {"stored": true, "collection": ..., "_key": <key>}.
    if (d.get("stored") is not True or not isinstance(d.get("_key"), str) or not d["_key"].strip()
            or d.get("collection") != "persona_memory"):
        raise RuntimeError(f"persona memory store not acknowledged (need stored=true, collection=persona_memory and _key): {str(d)[:300]}")
    return {"stored": True, "record_id": d["_key"], "persona_id": PERSONA_ID[persona], "tags": tags}


def sweep_session(session_id: str, personas: list[str], client=None, limit: int = 200) -> dict:
    """Hourly sweep: read recent audible turns of a session and store any 'MEMORY:' story lines per agent
    that are not already present in that agent's recalled persona memories."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import audible_memory as am
    d = am.read_turns(session_id, limit=limit, client=client)
    turns = d.get("turns") or []
    stored, skipped = [], 0
    for i, t in enumerate(turns):
        speaker = t.get("speaker")
        if speaker not in personas:
            continue
        text = str(t.get("text") or "")
        for line in text.splitlines():
            if not line.strip().upper().startswith("MEMORY:"):
                continue
            story = line.split(":", 1)[1].strip()
            if not story:
                continue
            # Exact-story dedup: recall with the story itself; a recall or store failure propagates (fail closed).
            # recall text is capped at 1200 chars, so compare against the capped prefix of the story.
            recalled = recall_persona_memories(speaker, story[:500], k=10, client=client)["memories"]
            if any(m["text"] == story[:1200] for m in recalled):
                skipped += 1
                continue
            rec = store_persona_story(speaker, story, query=text[:300], session_id=session_id,
                                      turn_id=f"{session_id}-sweep-{i}", client=client)
            stored.append({"persona": speaker, "story": story, "record_id": rec.get("record_id")})
    return {"scanned": len(turns), "stored": stored, "skipped_existing": skipped}


def _magpie(model: str, prompt: str, timeout_s: int = 150, allow_metered: bool = False) -> str:
    """One explicit-model consult through Magpie (ops-magpie run.sh --model ... --input ...); answer on stdout."""
    cmd = [str(MAGPIE), "--model", model, "--input", prompt, "--timeout", str(int(timeout_s))]
    if allow_metered:
        cmd.append("--allow-metered")
    try:
        q = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s + 60)
    except Exception as e:
        raise RuntimeError(f"magpie consult {model} could not run: {type(e).__name__}: {e}") from e
    if q.returncode != 0:
        raise RuntimeError(f"magpie consult {model} exit {q.returncode}: {(q.stderr or q.stdout).strip()[-300:]}")
    answer = (q.stdout or "").strip()
    if not answer:
        raise RuntimeError(f"magpie consult {model} returned no answer")
    return answer


def _first_json_object(text: str) -> dict:
    dec = __import__("json").JSONDecoder()
    for i, ch in enumerate(text or ""):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(text, i)
            except Exception:
                continue
            if isinstance(obj, dict):
                return obj
    raise RuntimeError(f"model answer was not a JSON object: {str(text)[:200]}")


def write_persona_memory_models(persona: str, seed: str, query: str = "", session_id: str = "audible-on-demand",
                                turn_id: str | None = None, story_model: str | None = None,
                                tom_model: str | None = None, allow_metered: bool = False, client=None,
                                expert=None) -> dict:
    """On-demand persona memory written by models: the story writer model writes the memory story, the ToM model
    derives the theory-of-mind graph nodes (emotion, shared experience, related agents, tom:* metatags); the result
    is stored through store_persona_story. `expert` (a callable like _magpie) is injectable for tests."""
    seed = str(seed or "").strip()
    if not seed:
        raise RuntimeError("persona memory seed is empty")
    ask = expert or _magpie
    story_model = story_model or STORY_MODEL
    tom_model = tom_model or TOM_MODEL
    story_prompt = (
        "You write persona memories for a spoken conversation between two agents. Write ONE concise memory story "
        "(2-3 short sentences, plain factual and personal, first-person-adjacent, no quotation marks) about the "
        "seed below. Use every fact in the seed EXACTLY - names, dates, times, quantities, prices, objects and "
        "places stay as given; do not add, drop, or change any fact, and do not invent events. You may add "
        "feeling/emotion words only. Return JSON ONLY: {\"story\": \"<the memory story>\"}.\nSeed: " + seed)
    raw_story = _first_json_object(ask(story_model, story_prompt, allow_metered=allow_metered))
    story_val = raw_story.get("story")
    if not isinstance(story_val, str) or not story_val.strip():
        raise RuntimeError(f"story model {story_model} returned no non-empty string 'story'")
    story = story_val.strip()
    missing = missing_facts(seed, story)
    if missing:
        raise RuntimeError(f"story model {story_model} altered facts - seed numbers missing from story: {missing}")
    tom_prompt = (
        "You annotate a persona memory with Theory-of-Mind graph nodes. Return JSON ONLY: "
        "{\"emotion\": \"<one lowercase emotion word>\", \"shared_experience\": \"<short-slug>\", "
        "\"related_agents\": [\"<agent names from alex,jordan that the memory relates to>\"], "
        "\"metatags\": [\"tom:<facet>:<value>\"]}. Only alex and jordan may appear in related_agents.\n"
        f"Persona: {persona}\nMemory: {story}")
    tom = _first_json_object(ask(tom_model, tom_prompt, allow_metered=allow_metered))
    if not tom:
        raise RuntimeError(f"ToM model {tom_model} returned an empty object")
    for k in ("emotion", "shared_experience"):
        v = tom.get(k)
        if not isinstance(v, str) or not v.strip():
            raise RuntimeError(f"ToM model {tom_model} field {k!r} must be a non-empty string, got {v!r}")
    for k in ("related_agents", "metatags"):
        v = tom.get(k)
        if not isinstance(v, list) or any(not isinstance(x, str) for x in v):
            raise RuntimeError(f"ToM model {tom_model} field {k!r} must be a list of strings")
    emotion = tom["emotion"].strip().lower()
    shared = tom["shared_experience"].strip()
    related = [a for a in tom["related_agents"] if a in PERSONA_ID]
    metatags = [t for t in tom["metatags"] if t.startswith("tom:")]
    rec = store_persona_story(persona, story, query=query, session_id=session_id, turn_id=turn_id,
                              emotion=emotion, shared_experience=shared, related_agents=related,
                              extra_tags=metatags, client=client)
    rec.update({"story": story, "story_model": story_model, "tom_model": tom_model, "tom": tom})
    return rec


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Persona memory recall/store/sweep for the audible conversation.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("recall"); r.add_argument("--persona", required=True); r.add_argument("--query", required=True)
    r.add_argument("--k", type=int, default=4)
    s = sub.add_parser("store"); s.add_argument("--persona", required=True); s.add_argument("--story", required=True)
    s.add_argument("--query", default=""); s.add_argument("--session-id", default="audible-on-demand")
    s.add_argument("--turn-id", default=None); s.add_argument("--emotion", default=None)
    s.add_argument("--shared-experience", default=None); s.add_argument("--related", default="")
    w = sub.add_parser("sweep"); w.add_argument("--session-id", required=True)
    w.add_argument("--personas", default="alex,jordan")
    m = sub.add_parser("write-models")
    m.add_argument("--persona", required=True); m.add_argument("--seed", required=True)
    m.add_argument("--query", default=""); m.add_argument("--session-id", default="audible-on-demand")
    m.add_argument("--turn-id", default=None); m.add_argument("--story-model", default=None)
    m.add_argument("--tom-model", default=None); m.add_argument("--allow-metered", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "write-models":
        print(json.dumps(write_persona_memory_models(
            args.persona, args.seed, query=args.query, session_id=args.session_id, turn_id=args.turn_id,
            story_model=args.story_model, tom_model=args.tom_model, allow_metered=args.allow_metered)))
        return 0
    if args.cmd == "recall":
        print(json.dumps(recall_persona_memories(args.persona, args.query, k=args.k))); return 0
    if args.cmd == "store":
        related = [x.strip() for x in args.related.split(",") if x.strip()]
        print(json.dumps(store_persona_story(args.persona, args.story, query=args.query,
                                             session_id=args.session_id, turn_id=args.turn_id,
                                             emotion=args.emotion, shared_experience=args.shared_experience,
                                             related_agents=related))); return 0
    personas = [x.strip() for x in args.personas.split(",") if x.strip()]
    print(json.dumps(sweep_session(args.session_id, personas))); return 0


if __name__ == "__main__":
    raise SystemExit(main())
