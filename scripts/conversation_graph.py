#!/usr/bin/env python3
"""Item 459: conversation-end analyze -> node graph pass. Every conversation session is an evolving node graph: when
a conversation ends, read its turns, ask the annotation model (DeepSeek via Magpie, injectable for tests) for facts the
speakers raised that are NOT already in their recalled persona memories, write each as a script memory with senses,
and link it by ToM edges to the existing memories it relates to.

- extract_new_facts(turns, existing, expert): JSON-only model output {"facts": [...]} with persona, title, setting,
  elements[{element,state,interaction,senses{...}}], outcome, emotion, shared_experience, related_agents,
  links_to (record ids or titles of existing memories), relationship.
- graph_conversation(turns|session_id, personas): recalls existing memories per persona, extracts missing facts,
  stores scripts through persona_graph.store_memory_script, and edges each new memory to the matched existing memory.
- CLI: analyze --session-id <id> --personas alex,jordan   (turns read from audible_memory.read_turns).

HTTP only to the memory daemon; no AQL.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import persona_graph as pg  # noqa: E402
import persona_memory as pm  # noqa: E402

ANALYZE_PROMPT = (
    "You analyze an audible conversation between agents for NEW persona memories. Below are the EXISTING persona "
    "memories recalled from memory, then the conversation transcript. Find facts the speakers raised that are NOT "
    "already in the existing memories (e.g. a car, who drove, the weather, a place, an object, an event). For each new "
    "fact return one script memory: setting, EVERY element with name, state, how it interacts with the environment, and "
    "senses (sight/sound/touch/taste/smell/temperature); outcome; emotion; shared_experience slug; related_agents "
    "(only alex, jordan, sparta); links_to (existing memory record ids or titles it relates to); relationship "
    "(same_character/related_experience/depicts/sounds_like/video_evidence/shared_with/caused_by/follows). Nothing "
    "vague. If nothing new was raised, return {\"facts\": []}. Return JSON ONLY: "
    "{\"facts\": [{\"persona\": \"alex\", \"title\": \"...\", \"setting\": \"...\", \"elements\": [{\"element\": \"...\", "
    "\"state\": \"...\", \"interaction\": \"...\", \"senses\": {\"sight\": \"...\"}}], \"outcome\": \"...\", "
    "\"emotion\": \"...\", \"shared_experience\": \"...\", \"related_agents\": [], "
    "\"links_to\": [\"<record id or title>\"], \"relationship\": \"related_experience\"}]}."
)


def _validate_fact(fact: dict, personas: list[str]) -> dict:
    if not isinstance(fact, dict):
        raise RuntimeError(f"analysis fact is not an object: {str(fact)[:120]}")
    persona = fact.get("persona")
    if persona not in personas:
        raise RuntimeError(f"analysis fact persona {persona!r} is not one of {personas}")
    for k in ("title", "setting", "outcome"):
        if not isinstance(fact.get(k), str) or not fact[k].strip():
            raise RuntimeError(f"analysis fact {k!r} must be a non-empty string")
    if not isinstance(fact.get("elements"), list) or not fact["elements"]:
        raise RuntimeError("analysis fact needs elements")
    for i, e in enumerate(fact["elements"]):
        if not isinstance(e, dict):
            raise RuntimeError(f"analysis fact element {i} is not an object")
        for k in ("element", "interaction"):
            if not isinstance(e.get(k), str) or not e[k].strip():
                raise RuntimeError(f"analysis fact element {i} needs a non-empty string {k!r}")
        if e.get("senses") is not None and not isinstance(e.get("senses"), dict):
            raise RuntimeError(f"analysis fact element {i} senses must be an object")
    rel = fact.get("relationship") or "related_experience"
    if rel not in pg.RELATIONSHIPS:
        raise RuntimeError(f"analysis fact relationship {rel!r} is not allowed")
    links = fact.get("links_to") or []
    if not isinstance(links, list) or any(not isinstance(x, str) for x in links):
        raise RuntimeError("analysis fact links_to must be a list of strings")
    for k in ("emotion", "shared_experience"):
        if fact.get(k) is not None and not isinstance(fact.get(k), str):
            raise RuntimeError(f"analysis fact {k!r} must be a string")
    ra = fact.get("related_agents") or []
    if not isinstance(ra, list) or any(not isinstance(x, str) for x in ra):
        raise RuntimeError("analysis fact related_agents must be a list of strings")
    return {**fact, "relationship": rel, "links_to": links, "related_agents": ra}


def extract_new_facts(turns: list[dict], existing: dict[str, list[dict]], expert=None, model: str | None = None,
                      allow_metered: bool = True) -> list[dict]:
    """Ask the annotation model for facts raised in the conversation that are missing from the recalled memories."""
    transcript = "\n".join(f"{t.get('speaker')}: {t.get('text')}" for t in turns if str(t.get("text") or "").strip())
    if not transcript.strip():
        return []
    ex_txt = "\n".join(f"[{p}] {m.get('record_id')}: {str(m.get('text') or '')[:300]}"
                       for p, ms in existing.items() for m in ms) or "(none)"
    prompt = ANALYZE_PROMPT + "\n\nEXISTING PERSONA MEMORIES:\n" + ex_txt + "\n\nTRANSCRIPT:\n" + transcript
    ask = expert or pm._magpie
    answer = ask(model or pm.TOM_MODEL, prompt, allow_metered=allow_metered)
    obj = pm._first_json_object(answer)
    facts = obj.get("facts")
    if not isinstance(facts, list):
        raise RuntimeError(f"analysis model returned no facts list: {str(obj)[:200]}")
    return facts


def graph_conversation(turns: list[dict] | None = None, session_id: str | None = None,
                       personas: list[str] | None = None, expert=None, model: str | None = None,
                       allow_metered: bool = True, client=None, store_script=None, link=None,
                       recall=None) -> dict:
    """End-of-conversation analyze -> node graph: create missing script memories and link them to existing ones."""
    personas = personas or ["alex", "jordan"]
    if turns is None:
        if not session_id:
            raise RuntimeError("graph_conversation needs turns or a session_id")
        import audible_memory as am
        turns = am.read_turns(session_id, client=client).get("turns") or []
    turns = [t for t in turns if isinstance(t, dict) and t.get("speaker") in personas]
    recall_fn = recall or (lambda p, q: pm.recall_persona_memories(p, q, k=8, client=client)["memories"])
    existing: dict[str, list[dict]] = {}
    for p in personas:
        existing[p] = recall_fn(p, f"conversation facts about {p}, the other agents, objects, places and events")
    if not any(existing.values()):
        existing = {p: [] for p in personas}
    facts = extract_new_facts(turns, existing, expert=expert, model=model, allow_metered=allow_metered)
    store_script = store_script or pg.store_memory_script
    link = link or pg.link_nodes
    created, edges = [], []
    for raw in facts:
        fact = _validate_fact(raw, personas)
        rec = store_script(fact["persona"], fact["title"], fact["setting"], fact["elements"], fact["outcome"],
                           query=fact["title"], session_id=session_id or "audible-conversation",
                           emotion=fact.get("emotion"), shared_experience=fact.get("shared_experience"),
                           related_agents=fact.get("related_agents") or [], client=client)
        new_node = rec.get("node_id") or f"persona_memory/{rec.get('record_id')}"
        created.append({"persona": fact["persona"], "title": fact["title"], "record_id": rec.get("record_id"),
                        "node_id": new_node})
        targets = []
        pool = existing.get(fact["persona"], []) + [x for ms in existing.values() for x in ms]
        for want in fact["links_to"]:
            for m in pool:
                rid = str(m.get("record_id") or "")
                txt = str(m.get("text") or "")
                if rid and (want == rid or want in rid or want in txt[:200]):
                    node = f"persona_memory/{rid}"
                    if node not in targets and node != new_node:
                        targets.append(node)
                    break
        if not targets and pool:
            top = pool[0].get("record_id")
            if top and f"persona_memory/{top}" != new_node:
                targets.append(f"persona_memory/{top}")
        for tgt in targets:
            e = link(tgt, new_node, fact["relationship"], rationale=f"{fact['title']} relates to an earlier memory",
                     persona=fact["persona"], client=client)
            edges.append(e.get("edge_id"))
    return {"session_id": session_id, "turns": len(turns), "facts": len(facts), "created": created, "edges": edges}


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Conversation-end analyze -> node graph pass.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze"); a.add_argument("--session-id", default=None)
    a.add_argument("--turns-json", default=None, help="JSON file with [{speaker,text}] turns instead of a session id")
    a.add_argument("--personas", default="alex,jordan"); a.add_argument("--model", default=None)
    a.add_argument("--no-metered", action="store_true")
    args = ap.parse_args(argv)
    turns = None
    if args.turns_json:
        with open(args.turns_json) as f:
            turns = json.load(f)
    personas = [x.strip() for x in args.personas.split(",") if x.strip()]
    print(json.dumps(graph_conversation(turns=turns, session_id=args.session_id, personas=personas,
                                        model=args.model, allow_metered=not args.no_metered)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
