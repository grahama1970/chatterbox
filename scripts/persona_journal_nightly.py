#!/usr/bin/env python3
"""Nightly persona journal: memory selection -> Hemingway story -> DeepSeek ToM graph -> $memory.

The selection follows the persona-dream journal design (its R&D: emotional-intensity
scoring, deterministic dream jitter, per-mode source-role bias, source-bound prose with
the tension left standing). It is implemented here in ~50 lines so the nightly job has no
runtime dependency on the persona-dream repo; persona-dream R&D is the source of the design.

Pipeline per persona:
  1. select   POST /recall over the journal-relevant collections for an agent-chosen query:
              persona_memory, persona_journal, persona_entities, tom_edges, agent_conversations,
              code_symbols, project_activity, live_evidence_source_context, watch_content,
              dogpile_research. Keeps each row's own collection/_key so the graph edges can
              point at the real memory.
  2. story    hemmingway/hemmingway-1.5 (through ops-magpie, the owner-authorized model)
              writes the first-person journal, the carried mood and the unresolved tension.
  3. graph    deepseek/deepseek-flash picks which recalled memories the journal actually
              recalls and why; deterministic code writes the edges, never the model.
  4. persist  ONE persona_memory document with record_type=journal_entry (the exact strict
              field set the Memory session specified), then persona_memory_edges docs
              (persona_memory/<journal> -recalls-> persona_memory/<source>). Exact read-back.

Fail-closed: absent/short story, zero recalled rows, a graph answer that does not parse or
names an id that was not offered, or zero edges stops the run. The draft (story + graph +
receipt) is written to disk BEFORE the memory write, so a daemon refusal loses nothing.

Run:
  .venv/bin/python -I scripts/persona_journal_nightly.py --persona alex,jordan --allow-metered --json
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import sys

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import persona_graph as pg  # noqa: E402
import persona_memory as pm  # noqa: E402

MEMORY_URL = os.environ.get("CHATTERBOX_MEMORY_URL", "http://127.0.0.1:8601")
STORY_MODEL = os.environ.get("CHATTERBOX_JOURNAL_STORY_MODEL", "hemmingway/hemmingway-1.5")
GRAPH_MODEL = os.environ.get("CHATTERBOX_JOURNAL_GRAPH_MODEL", "deepseek/deepseek-flash")
# persona-dream's journal-relevant collections (docs/journal-creation-walkthrough.md).
JOURNAL_COLLECTIONS = [
    "persona_memory", "persona_journal", "persona_entities", "tom_edges",
    "agent_conversations", "code_symbols", "project_activity",
    "live_evidence_source_context", "watch_content", "dogpile_research",
]
# What each audible agent is actually working on; the default journal query when --query is absent.
PERSONA_QUERY = {
    "alex": "spyke F36 evaluation thrash repeated failures tests persona memory voice",
    "jordan": "spyke compliance evidence review tests persona memory voice memory web",
}
# Dream-gravity signals (persona-dream journal_memory_selector): hot memories pull harder.
HOT = re.compile(r"\b(thrash|fail(?:ed|ure)?|reject(?:ed)?|blocked|broken|bug|angry|grief|loss|"
                 r"correction|wrong|again|unanswered|ignored|forgot(?:ten)?|tension|betray|"
                 r"disagree(?:ment)?|exhausted|panic|crash)\b", re.I)
WARM = re.compile(r"\b(test|eval|memory|persona|journal|voice|graph|review|promise|deadline|"
                  r"expect|occasion|birthday|support|helped|thanks)\b", re.I)
ROLE_BY_COLLECTION = {
    "persona_memory": "persona_lived_or_dream_residue",
    "persona_journal": "persona_journal_reflection",
    "persona_entities": "persona_entity",
    "tom_edges": "tom_relationship",
    "agent_conversations": "human_agent_exchange",
    "code_symbols": "ingested_codebase_knowledge",
    "project_activity": "git_commit_push_and_current_project_event",
    "live_evidence_source_context": "live_evidence_context",
    "watch_content": "watched_media",
    "dogpile_research": "research_snapshot",
}
MODE_BIAS = {
    "persona-heavy": "persona_lived_or_dream_residue",
    "code-heavy": "ingested_codebase_knowledge",
    "agent-conversation-heavy": "human_agent_exchange",
    "project-heavy": "git_commit_push_and_current_project_event",
}


class JournalStory(BaseModel):
    """The story model's answer. Strict: a missing field is a failed run, not a blank."""

    model_config = ConfigDict(extra="forbid")
    journal: str = Field(min_length=120)
    unresolved_tension: str = Field(min_length=3)
    expanded_understanding: str = Field(min_length=3)
    mood_label: str = Field(min_length=2)
    mood_description: str = Field(min_length=3)

    @field_validator("journal")
    @classmethod
    def _words(cls, v: str) -> str:
        n = len(v.split())
        if n < 60:
            raise ValueError(f"journal too short ({n} words)")
        return v


class ChosenSource(BaseModel):
    """One source memory the journal claims to recall."""

    model_config = ConfigDict(extra="forbid")
    memory_id: str = Field(min_length=1)
    relationship: str = Field(min_length=2)
    rationale: str = Field(min_length=3)


class TomGraph(BaseModel):
    """The graph model's answer: which recalled memories the journal reflects on, and why."""

    model_config = ConfigDict(extra="forbid")
    chosen: list[ChosenSource] = Field(min_length=1, max_length=6)
    emotion: str = Field(min_length=2)


def _client() -> httpx.Client:
    return httpx.Client(base_url=MEMORY_URL, timeout=httpx.Timeout(30.0, connect=3.0))


def _post(c: httpx.Client, path: str, payload: dict, what: str) -> dict:
    r = c.post(path, json=payload)
    if r.status_code != 200:
        raise RuntimeError(f"{what} failed: HTTP {r.status_code} {r.text[:400]}")
    return r.json()


def _text_of(item: dict) -> str:
    return str(item.get("retrieval_text") or item.get("claim") or item.get("text")
               or item.get("summary") or item.get("solution") or item.get("problem") or "").strip()


def recall_sources(persona: str, query: str, k: int = 24, client: httpx.Client | None = None) -> list[dict]:
    """Recall over the journal collections, keeping each row's own key so edges can point at it."""
    c = client or _client()
    d = _post(c, "/recall", {"q": query, "k": k, "collections": JOURNAL_COLLECTIONS,
                             "persona_id": pm.PERSONA_ID[persona], "explain_graph": False}, "journal recall")
    rows = []
    for it in d.get("items") or []:
        if not isinstance(it, dict):
            continue
        data = it.get("data") if isinstance(it.get("data"), dict) else it
        key = data.get("_key") or data.get("record_id") or it.get("_key")
        text = _text_of(data) or _text_of(it)
        collection = str(data.get("_source") or data.get("collection") or it.get("source") or "persona_memory")
        if not key or not text:
            continue
        rows.append({"memory_id": f"{collection}/{key}", "collection": collection, "key": key,
                     "text": text[:700], "tags": data.get("tags") or []})
    return rows


def _jitter(seed: str, memory_id: str) -> float:
    return int(hashlib.sha256(f"{seed}\n{memory_id}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def _intensity(text: str) -> float:
    hot = len(HOT.findall(text))
    warm = len(WARM.findall(text))
    return min(1.0, 0.6 * min(1.0, hot / 3) + 0.25 * min(1.0, warm / 4) + (0.15 if "!" in text else 0.0))


def select_ingredients(sources: list[dict], *, mode: str, seed: str, limit: int = 8) -> list[dict]:
    """Dream-gravity selection (persona-dream R&D): 0.72*intensity + 0.28*seeded jitter,
    with a source-role bias for the focused modes. Deterministic for (seed, rows)."""
    bias_role = MODE_BIAS.get(mode)
    scored = []
    for s in sources:
        role = ROLE_BY_COLLECTION.get(s["collection"], "supporting_context")
        score = 0.72 * _intensity(s["text"]) + 0.28 * _jitter(seed, s["memory_id"])
        if bias_role and role == bias_role:
            score += 0.35
        scored.append({**s, "source_role": role, "selection_score": round(score, 6)})
    scored.sort(key=lambda r: (-r["selection_score"], r["memory_id"]))
    chosen, seen_text = [], set()
    for s in scored:
        sig = s["text"][:120]
        if sig in seen_text:
            continue
        seen_text.add(sig)
        chosen.append(s)
        if len(chosen) >= limit:
            break
    return chosen


class CreditsExhausted(RuntimeError):
    """The authorized prepaid balance for the story model is gone: stop, do not retry, do not top up."""


def _ask(model: str, prompt: str, allow_metered: bool, timeout_s: int = 240) -> str:
    """One consult through the ops-magpie front door. Balance/quota failures stop the whole run."""
    try:
        return pm._magpie(model, prompt, timeout_s=timeout_s, allow_metered=allow_metered)
    except RuntimeError as e:
        msg = str(e)
        if any(tag in msg for tag in ('"failure_code": "balance"', "insufficient_quota", "rate_limited")):
            raise CreditsExhausted(f"{model} unavailable, stopping without fallback: {msg[-240:]}") from e
        raise


def write_story(persona: str, query: str, selection: list[dict], mode: str, model: str,
                allow_metered: bool) -> JournalStory:
    context = "\n\n".join(f"[{s['source_role']} | {s['memory_id']}]\n{s['text']}" for s in selection)[:7000]
    name = persona.capitalize()
    prompt = (
        f"You are {name}, an agent who keeps a private journal at the end of a working day. "
        "Write ONE first-person journal entry (180-260 words, no title, no preamble, past tense) "
        "about what today actually felt like while working. Use the source material below as "
        "the day's real ingredients: it is not an outline and you may let it braid, compress, or "
        "turn symbolic, but every named person, project, file, number, and outcome you mention "
        "must come from the source material unchanged. Add no new named facts.\n\n"
        "Do not resolve the day into a lesson. End with the tension still standing - sharper and "
        "better understood, not tidier.\n\n"
        f"SOURCE MATERIAL (real recall, {mode} selection for query: {query}):\n{context}\n\n"
        "Return STRICT JSON only: {\"journal\": \"<the entry>\", \"unresolved_tension\": \"<one line>\", "
        "\"expanded_understanding\": \"<one line: the new facet the writing opened>\", "
        "\"mood_label\": \"<2-4 snake_case words for the mood carried into tomorrow>\", "
        "\"mood_description\": \"<one line: how that mood shows up in a conversation>\"}")
    try:
        return JournalStory(**pm._first_json_object(_ask(model, prompt, allow_metered)))
    except ValidationError as e:
        raise RuntimeError(f"story model {model} answer failed schema: {e}") from e


def build_graph(persona: str, story: JournalStory, selection: list[dict], model: str,
                allow_metered: bool) -> TomGraph:
    offered = {s["memory_id"]: s for s in selection}
    listed = "\n".join(f"- {s['memory_id']}: {s['text'][:220]}" for s in selection)
    prompt = (
        "You annotate a journal entry with the memories it actually reflects on. Choose 1-4 "
        "memory ids from the list below that the entry genuinely draws on, name the relationship, "
        "and say why in one line. Never invent an id that is not in the list.\n\n"
        f"JOURNAL:\n{story.journal}\n\nMEMORY IDS:\n{listed}\n\n"
        "Return STRICT JSON only: {\"chosen\": [{\"memory_id\": \"<id from the list>\", "
        "\"relationship\": \"<short phrase, e.g. recalls|observed|caused_by|about_project>\", "
        "\"rationale\": \"<one line>\"}], \"emotion\": \"<one lowercase emotion word>\"}")
    try:
        graph = TomGraph(**pm._first_json_object(_ask(model, prompt, allow_metered)))
    except ValidationError as e:
        raise RuntimeError(f"graph model {model} answer failed schema: {e}") from e
    unknown = [c.memory_id for c in graph.chosen if c.memory_id not in offered]
    if unknown:
        raise RuntimeError(f"graph model {model} chose memory ids that were not offered: {unknown}")
    return graph


def journal_document(persona: str, story: JournalStory, graph: TomGraph, query: str, seed: str,
                     entry_date: str, story_model: str, graph_model: str) -> dict:
    """The EXACT strict journal_entry document the Memory session specified (extra=forbid).

    entry_date is the ISO day the journal covers (not the run directory name), and the key is
    derived from it so one persona has exactly one journal per day.
    """
    persona_id = pm.PERSONA_ID[persona]
    return {
        "_key": f"{persona_id}-journal-{entry_date}",
        "persona_id": persona_id,
        "record_type": "journal_entry",
        "author": "persona",
        "source_kind": "dream",
        "synthetic": True,
        "entry_date": entry_date,
        "story_text": story.journal.strip(),
        "storyline_model": story_model,
        "graph_model": graph_model,
        "graph_builder": "persona_journal_nightly.v1",
        "retrieval_text": story.journal.strip(),
        "tags": [f"persona:{persona}", "journal_entry", f"tom:emotion:{graph.emotion}",
                 f"mood:{story.mood_label}"],
        "title": f"{persona} journal {entry_date}",
    }


def persist_journal(persona: str, doc: dict, graph: TomGraph, run_dir: pathlib.Path,
                    client: httpx.Client | None = None) -> dict:
    """Store the journal_entry, then its persona_memory_edges docs, then read back exactly."""
    c = client or _client()
    r = c.post("/store", json={"collection": "persona_memory", "document": doc})
    if r.status_code != 200:
        raise RuntimeError(f"journal_entry store refused: HTTP {r.status_code} {r.text[:400]}")
    stored = r.json()
    if stored.get("stored") is not True or not stored.get("_key"):
        raise RuntimeError(f"journal store not acknowledged: {str(stored)[:300]}")
    node_id = f"persona_memory/{stored['_key']}"
    builder = doc["graph_builder"]
    edges = []
    for ch in graph.chosen:
        edges.append(pg.link_nodes(node_id, ch.memory_id, "recalls", weight=0.8,
                                   rationale=ch.rationale, persona=persona,
                                   tom_tags=[f"tom:emotion:{graph.emotion}",
                                             f"relationship_note:{ch.relationship}"],
                                   key=pg._slug(f"{node_id}-recalls-{ch.memory_id}"),
                                   client=c))
    if not edges:
        raise RuntimeError("journal has no edge targets; refusing to leave an unconnected journal")
    docs = pg._by_keys("persona_memory", [stored["_key"]], client=c)
    ok = len(docs) == 1 and docs[0].get("_key") == stored["_key"] \
        and docs[0].get("story_text") == doc["story_text"] \
        and docs[0].get("record_type") == "journal_entry"
    if not ok:
        raise RuntimeError(f"journal read-back mismatch: {str(docs)[:300]}")
    return {"record_id": stored["_key"], "node_id": node_id, "readback": "exact",
            "record_type": docs[0].get("record_type"), "graph_builder": builder, "edges": edges}


def persist_draft(draft_path: pathlib.Path, client: httpx.Client | None = None) -> dict:
    """Persist an already-generated draft (story + graph were already paid for).

    Reads journal_draft.json {document, receipt}, rebuilds the TomGraph from the receipt's
    chosen_sources, writes the document + edges, and returns the receipt with the result.
    """
    draft = json.loads(draft_path.read_text())
    doc = draft.get("document") or {}
    receipt = draft.get("receipt") or {}
    if doc.get("record_type") != "journal_entry" or not str(doc.get("story_text") or "").strip():
        raise RuntimeError(f"{draft_path} is not a journal draft (no journal_entry story_text)")
    emotion = str(receipt.get("emotion") or "").strip()
    if not emotion:
        raise RuntimeError(f"{draft_path} receipt has no emotion; refusing to invent one")
    graph = TomGraph(chosen=[ChosenSource(**c) for c in receipt.get("chosen_sources") or []],
                     emotion=emotion)
    out = dict(receipt)
    out.update(persist_journal(str(receipt.get("persona") or doc["persona_id"]), doc, graph,
                               draft_path.parent, client=client))
    out["receipt_path"] = str(draft_path.parent / "journal_receipt.json")
    (draft_path.parent / "journal_receipt.json").write_text(json.dumps(out, indent=2, sort_keys=True) + "\n")
    return out


def journal_one(persona: str, query: str | None, mode: str, seed: str, out_dir: pathlib.Path,
                story_model: str, graph_model: str, allow_metered: bool, dry_run: bool,
                client: httpx.Client | None = None) -> dict:
    if persona not in pm.PERSONA_ID:
        raise RuntimeError(f"unknown persona {persona!r} (known: {sorted(pm.PERSONA_ID)})")
    c = client or _client()
    today = dt.date.today().isoformat()
    run_dir = out_dir / today / persona
    run_dir.mkdir(parents=True, exist_ok=True)
    query = (query or PERSONA_QUERY.get(persona, "")).strip()
    if not query:
        raise RuntimeError(f"no journal query for persona {persona!r}; pass --query")
    sources = recall_sources(persona, query, client=c)
    if not sources:
        raise RuntimeError(f"journal recall returned no usable rows for {persona!r} query {query!r}")
    selection = select_ingredients(sources, mode=mode, seed=seed)
    (run_dir / "journal_recall.json").write_text(json.dumps({
        "schema": "chatterbox.journal_recall.v1", "query": query, "mode": mode, "seed": seed,
        "sources": sources, "selected": selection}, indent=2, sort_keys=True) + "\n")
    story = write_story(persona, query, selection, mode, story_model, allow_metered)
    graph = build_graph(persona, story, selection, graph_model, allow_metered)
    doc = journal_document(persona, story, graph, query, seed, today, story_model, graph_model)
    receipt = {"persona": persona, "persona_id": pm.PERSONA_ID[persona], "date": today,
               "query": query, "selection_mode": mode, "seed": seed,
               "story_model": story_model, "graph_model": graph_model,
               "story": story.journal, "mood_label": story.mood_label,
               "mood_description": story.mood_description,
               "unresolved_tension": story.unresolved_tension,
               "expanded_understanding": story.expanded_understanding,
               "chosen_sources": [ch.model_dump() for ch in graph.chosen],
               "emotion": graph.emotion, "run_dir": str(run_dir), "dry_run": dry_run,
               "record_type": "journal_entry"}
    # draft saved BEFORE any memory write: a daemon refusal loses nothing
    (run_dir / "journal_draft.json").write_text(json.dumps({"document": doc, "receipt": receipt},
                                                           indent=2, sort_keys=True) + "\n")
    (run_dir / "dream_journal.md").write_text(
        f"# {persona}'s journal — {today}\n\n{story.journal.strip()}\n\n---\n"
        f"*Unresolved: {story.unresolved_tension}*\n*Mood: {story.mood_label} — {story.mood_description}*\n"
        f"*Recalls: {', '.join(ch.memory_id for ch in graph.chosen)}*\n")
    if not dry_run:
        try:
            receipt.update(persist_journal(persona, doc, graph, run_dir, client=c))
        except Exception as e:  # noqa: BLE001  keep the receipt with the failure recorded
            receipt["error"] = f"{type(e).__name__}: {e}"[:600]
            receipt["receipt_path"] = str(run_dir / "journal_receipt.json")
            (run_dir / "journal_receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
            raise
    receipt["receipt_path"] = str(run_dir / "journal_receipt.json")
    (run_dir / "journal_receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    return receipt


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Nightly persona journal (story + ToM graph -> $memory).")
    ap.add_argument("--persona", default="alex,jordan", help="comma-separated audible agents")
    ap.add_argument("--query", default=None, help="memory query for tonight's ingredients")
    ap.add_argument("--mode", default="mixed",
                    choices=["mixed", "intense", "weird", "persona-heavy", "code-heavy",
                             "agent-conversation-heavy", "project-heavy"])
    ap.add_argument("--seed", default=None)
    ap.add_argument("--out-dir", default=str(HERE.parent / "reports" / "persona-journal"))
    ap.add_argument("--story-model", default=STORY_MODEL)
    ap.add_argument("--graph-model", default=GRAPH_MODEL)
    ap.add_argument("--allow-metered", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="write the draft/receipt, skip the memory write")
    ap.add_argument("--from-draft", default=None,
                    help="persist an existing journal_draft.json without calling any model again")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    seed = args.seed or dt.date.today().isoformat()
    out_dir = pathlib.Path(args.out_dir)
    if args.from_draft:
        try:
            out = persist_draft(pathlib.Path(args.from_draft))
        except Exception as e:  # noqa: BLE001
            print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
            return 1
        print(json.dumps(out, indent=2) if args.json else
              f"{out.get('persona')}: record={out.get('record_id')} edges={len(out.get('edges') or [])}")
        return 0
    results, failed, exhausted = [], [], False
    for persona in [p.strip() for p in args.persona.split(",") if p.strip()]:
        if exhausted:
            break
        try:
            results.append(journal_one(persona, args.query, args.mode, seed, out_dir,
                                       args.story_model, args.graph_model, args.allow_metered,
                                       args.dry_run))
        except CreditsExhausted as e:
            failed.append({"persona": persona, "error": str(e)[:600], "credits_exhausted": True})
            exhausted = True
        except Exception as e:  # noqa: BLE001  one persona failing must not hide the other
            failed.append({"persona": persona, "error": f"{type(e).__name__}: {e}"[:600]})
    out = {"date": dt.date.today().isoformat(), "seed": seed, "written": results,
           "failed": failed, "credits_exhausted": exhausted}
    print(json.dumps(out, indent=2) if args.json else
          "\n".join([f"{r['persona']}: mood={r.get('mood_label')} record={r.get('record_id')}"
                     for r in results] + [f"FAILED {f['persona']}: {f['error']}" for f in failed]))
    return 3 if exhausted else (0 if not failed else 1)


if __name__ == "__main__":
    raise SystemExit(main())
