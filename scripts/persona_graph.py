#!/usr/bin/env python3
"""Item 455: multimodal persona memory graph - script-style memories, media nodes (sound, image, YouTube video
snippet, text) and ToM edges linking them, the same shape $persona-dream writes through memory /upsert.

- store_memory_script(...): a persona memory written like a script: setting, every element with its state, how it
  interacts with the environment, and its sensory detail (sight/sound/touch/taste/smell/temperature) - a memory, not
  a vague story. Written through persona_memory.store_persona_story (StrictPersonaMemoryWrite tom_observation).
- store_media_node(...): a media asset vertex (sound clip, image, YouTube video snippet with start_s/end_s, or text)
  in collection persona_memory_media, schema persona_memory.media_node.v1.
- link_nodes(from_id, to_id, relationship_type, ...): a ToM edge in persona_memory_edges
  (schema persona_memory.tom_edge.v1), _from/_to are full <collection>/<key> ids.
- traverse(node_id, depth): multi-hop traversal over persona_memory_edges using memory endpoints only - POST /list
  filtered on _from / _to for the edges, POST /recall/by-keys for the neighbour documents. NO AQL.
- recall_with_edges(persona, query): /recall over persona_memory then traverse() per recalled memory so the
  multi-hop graph (cat -> vet -> kitten, memory -> media) is visible to the context builder.

Chatterbox talks HTTP only to the memory daemon; it never writes ArangoDB directly.
"""
from __future__ import annotations

import os
import re
import time

import httpx

MEMORY_URL = os.environ.get("CHATTERBOX_MEMORY_URL", "http://127.0.0.1:8601")
MEDIA_COLLECTION = "persona_memory_media"
EDGE_COLLECTION = "persona_memory_edges"
PERSONA_ID = {"alex": "alex-pentester-spyke", "jordan": "jordan-compliance-spyke", "embry": "embry", "sparta": "sparta"}
MEDIA_KINDS = {"sound", "image", "video_snippet", "youtube_snippet", "text"}
RELATIONSHIPS = {"same_character", "related_experience", "depicts", "sounds_like", "video_evidence",
                 "shared_with", "caused_by", "follows",
                 # agreed persona-memory edge vocabulary (memory session 01a1ad5c)
                 "involves_persona", "about_project", "resolves", "observed", "recalls",
                 "mentions_persona", "mentions_media"}
SENSE_KEYS = ("sight", "sound", "touch", "taste", "smell", "temperature")


def _client():
    return httpx.Client(base_url=MEMORY_URL, timeout=httpx.Timeout(20.0, connect=2.0))


def _slug(value: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "-", str(value or "")).strip("-").lower()
    if not s:
        raise RuntimeError("cannot build a key from an empty value")
    return s[:180]


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _post(c, path: str, payload: dict, what: str) -> dict:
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


def upsert_documents(collection: str, documents: list[dict], client=None) -> dict:
    """POST /upsert {collection, documents} (memory's document upsert, HTTP only). Requires the daemon's positive
    acknowledgement: {collection, nonnegative inserted (+updated) ints summing to the batch size, int total, errors []}."""
    if not documents:
        raise RuntimeError("no documents to upsert")
    c = client or _client()
    d = _post(c, "/upsert", {"collection": collection, "documents": documents}, f"upsert {collection}")
    inserted, updated, errors, total = d.get("inserted"), d.get("updated"), d.get("errors"), d.get("total")
    if (type(inserted) is not int or inserted < 0 or type(updated) is not int or updated < 0
            or inserted + updated != len(documents) or type(total) is not int or total != len(documents)
            or errors != [] or d.get("collection") != collection):
        raise RuntimeError(f"upsert {collection} not acknowledged: {str(d)[:300]}")
    return d


def compose_script_text(title: str, setting: str, elements: list[dict], outcome: str) -> str:
    """A persona memory written as a script: setting, every element with its state, how it interacts with the
    environment, and the sensory detail (sight/sound/touch/taste/smell/temperature) that makes it a memory rather than
    a story. Every element MUST carry a non-empty string 'element' and 'interaction'; the script MUST carry sensory
    detail. Vague elements or an unsensed memory are refused."""
    title = str(title or "").strip()
    setting = str(setting or "").strip()
    outcome = str(outcome or "").strip()
    if not title or not setting or not outcome:
        raise RuntimeError("a memory script needs a title, a setting and an outcome")
    if not isinstance(elements, list) or not elements:
        raise RuntimeError("a memory script needs at least one element")
    lines = [f"SCRIPT: {title}", f"Setting: {setting}", "Elements:"]
    sensed = False
    for i, e in enumerate(elements):
        if not isinstance(e, dict):
            raise RuntimeError(f"element {i} is not an object")
        if not isinstance(e.get("element"), str) or not e["element"].strip():
            raise RuntimeError(f"element {i} needs a string name")
        if not isinstance(e.get("interaction"), str) or not e["interaction"].strip():
            raise RuntimeError(f"element {i} needs a string describing how it interacts with the environment")
        name = e["element"].strip()
        inter = e["interaction"].strip()
        raw_state = e.get("state")
        if raw_state is not None and not isinstance(raw_state, str):
            raise RuntimeError(f"element {i} state must be a string")
        state = (raw_state or "").strip()
        senses = e.get("senses") or {}
        if not isinstance(senses, dict):
            raise RuntimeError(f"element {i} senses must be an object of sense->description")
        bad = [k for k in senses if k not in SENSE_KEYS]
        if bad:
            raise RuntimeError(f"element {i} has unknown sense keys {bad}; allowed: {list(SENSE_KEYS)}")
        sense_bits = []
        for k, v in senses.items():
            if v is None:
                continue
            if not isinstance(v, str):
                raise RuntimeError(f"element {i} sense {k!r} must be a string")
            if v.strip():
                sense_bits.append(f"{k}={v.strip()}")
        if sense_bits:
            sensed = True
        line = f"- {name}" + (f" [{state}]" if state else "") + f": {inter}"
        if sense_bits:
            line += " | senses: " + "; ".join(sense_bits)
        lines.append(line)
    if not sensed:
        raise RuntimeError("a memory script must describe at least one sensation (sight/sound/touch/taste/smell/temperature)")
    lines.append(f"Outcome: {outcome}")
    return "\n".join(lines)


def store_memory_script(persona: str, title: str, setting: str, elements: list[dict], outcome: str,
                        query: str = "", session_id: str = "audible-on-demand", turn_id: str | None = None,
                        emotion: str | None = None, shared_experience: str | None = None,
                        related_agents: list[str] | None = None, client=None) -> dict:
    """Write one script-style persona memory through persona_memory.store_persona_story."""
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import persona_memory as pm
    text = compose_script_text(title, setting, elements, outcome)
    rec = pm.store_persona_story(persona, text, query=query, session_id=session_id, turn_id=turn_id,
                                 emotion=emotion, shared_experience=shared_experience,
                                 related_agents=related_agents, client=client)
    rec["text"] = text
    rec["node_id"] = f"persona_memory/{rec.get('record_id')}" if rec.get("record_id") else None
    return rec


def store_media_node(persona: str, media_kind: str, title: str, script_description: str, source: str | None = None,
                     start_s: float | None = None, end_s: float | None = None, tags: list[str] | None = None,
                     key: str | None = None, client=None) -> dict:
    """Store one media vertex: sound clip, image, YouTube video snippet (start_s/end_s) or text.
    script_description says what the asset shows/sounds and how it connects to the environment (nothing vague)."""
    if persona not in PERSONA_ID:
        raise RuntimeError(f"no memory persona id for audible agent {persona!r} (known: {sorted(PERSONA_ID)})")
    if media_kind not in MEDIA_KINDS:
        raise RuntimeError(f"media_kind must be one of {sorted(MEDIA_KINDS)}, got {media_kind!r}")
    title = str(title or "").strip()
    script_description = str(script_description or "").strip()
    if not title or not script_description:
        raise RuntimeError("a media node needs a title and a script_description (how it connects to the environment)")
    if media_kind in ("video_snippet", "youtube_snippet") and (start_s is None or end_s is None):
        raise RuntimeError("a video snippet needs start_s and end_s")
    if start_s is not None and end_s is not None and float(end_s) <= float(start_s):
        raise RuntimeError("snippet end_s must be greater than start_s")
    doc_key = key or _slug(f"{persona}-{media_kind}-{title}")
    doc = {
        "_key": doc_key,
        "schema": "persona_memory.media_node.v1",
        "kind": "persona_memory_media_node",
        "persona": persona,
        "persona_id": PERSONA_ID[persona],
        "media_kind": media_kind,
        "title": title,
        "description": script_description,
        "source": source,
        "start_s": None if start_s is None else float(start_s),
        "end_s": None if end_s is None else float(end_s),
        "tags": [f"persona:{persona}", "persona-memory-media", f"media:{media_kind}", *(tags or [])],
        "retrieval_text": f"{title}\n{script_description}\n{source or ''}",
        "created_at": _now_iso(),
    }
    upsert_documents(MEDIA_COLLECTION, [doc], client=client)
    return {"stored": True, "key": doc_key, "node_id": f"{MEDIA_COLLECTION}/{doc_key}", "media_kind": media_kind,
            "persona": persona, "tags": doc["tags"]}


def link_nodes(from_id: str, to_id: str, relationship_type: str, weight: float = 1.0, rationale: str = "",
               tom_tags: list[str] | None = None, persona: str | None = None, key: str | None = None,
               client=None) -> dict:
    """Write one ToM edge between two graph nodes (<collection>/<key> ids) into persona_memory_edges."""
    for label, node_id in (("from_id", from_id), ("to_id", to_id)):
        if not isinstance(node_id, str) or node_id.count("/") != 1 or not all(node_id.split("/")):
            raise RuntimeError(f"{label} must be a full <collection>/<key> node id, got {node_id!r}")
    if relationship_type not in RELATIONSHIPS:
        raise RuntimeError(f"relationship_type must be one of {sorted(RELATIONSHIPS)}, got {relationship_type!r}")
    if not str(rationale or "").strip():
        raise RuntimeError("an edge needs a rationale (how the two nodes connect)")
    edge_key = key or _slug(f"{from_id.replace('/', '-')}-{relationship_type}-{to_id.replace('/', '-')}")[:180]
    edge = {
        "_key": edge_key,
        "_from": from_id,
        "_to": to_id,
        "schema": "persona_memory.tom_edge.v1",
        "kind": "tom_memory_edge",
        "relationship_type": relationship_type,
        "weight": float(weight),
        "rationale": str(rationale).strip(),
        "tom_tags": [str(t) for t in (tom_tags or [])],
        "persona": persona,
        "tags": ["persona-memory-edge", "tom-edge", f"relationship:{relationship_type}", *(tom_tags or [])],
        "created_at": _now_iso(),
    }
    upsert_documents(EDGE_COLLECTION, [edge], client=client)
    return {"stored": True, "key": edge_key, "edge_id": f"{EDGE_COLLECTION}/{edge_key}", "from": from_id,
            "to": to_id, "relationship_type": relationship_type}


def _list_collection(collection: str, filters: dict, limit: int, client=None) -> list[dict]:
    c = client or _client()
    d = _post(c, "/list", {"collection": collection, "filters": filters, "limit": int(limit)}, f"list {collection}")
    docs = d.get("documents") if d.get("documents") is not None else d.get("items")
    if not isinstance(docs, list):
        raise RuntimeError(f"list {collection} invalid payload (no documents list): {str(d)[:200]}")
    return docs


def _by_keys(collection: str, keys: list[str], client=None) -> list[dict]:
    c = client or _client()
    d = _post(c, "/recall/by-keys", {"collection": collection, "keys": list(keys)}, f"by-keys {collection}")
    docs = d.get("documents")
    if not isinstance(docs, list):
        raise RuntimeError(f"by-keys {collection} invalid payload (no documents list): {str(d)[:200]}")
    return docs


def traverse(node_id: str, depth: int = 2, limit: int = 20, client=None) -> dict:
    """Multi-hop traversal from one node over persona_memory_edges using memory endpoints only: POST /list filtered
    on _from / _to for the edges, POST /recall/by-keys for the neighbour documents. NO AQL. Validates both edge
    endpoints, the filter direction and the neighbour document identity; any mismatch raises RuntimeError."""
    if not isinstance(node_id, str) or node_id.count("/") != 1 or not all(node_id.split("/")):
        raise RuntimeError(f"node_id must be a full <collection>/<key> node id, got {node_id!r}")
    depth = max(1, min(4, int(depth)))
    limit = max(1, int(limit))
    frontier = [node_id]
    seen = {node_id}
    records: dict[str, dict] = {}
    for _hop in range(depth):
        nxt: list[str] = []
        for nid in frontier:
            for filters in ({"_from": nid}, {"_to": nid}):
                for e in _list_collection(EDGE_COLLECTION, filters, limit, client=client):
                    if not isinstance(e, dict):
                        raise RuntimeError(f"persona_memory_edges row is not an object: {str(e)[:120]}")
                    a, b = e.get("_from"), e.get("_to")
                    if ("_from" in filters and a != nid) or ("_to" in filters and b != nid):
                        raise RuntimeError(f"edge row does not match the requested filter {filters}: {a!r}->{b!r}")
                    if a == nid and b != nid:
                        other = b
                    elif b == nid and a != nid:
                        other = a
                    else:
                        raise RuntimeError(f"edge row has no single other endpoint for {nid!r}: {a!r}->{b!r}")
                    if not isinstance(other, str) or other.count("/") != 1 or not all(other.split("/")):
                        raise RuntimeError(f"malformed edge endpoint in persona_memory_edges: {other!r}")
                    if other in seen:
                        continue
                    seen.add(other)
                    nxt.append(other)
                    coll, key = other.split("/", 1)
                    records[other] = {"identity": other, "collection": coll, "key": key,
                                      "relationship": e.get("relationship_type"),
                                      "rationale": e.get("rationale"), "weight": e.get("weight"),
                                      "edge_key": e.get("_key")}
                    if len(records) >= limit:
                        break
                if len(records) >= limit:
                    break
            if len(records) >= limit:
                break
        if len(records) >= limit or not nxt:
            break
        frontier = nxt
    groups: dict[str, list[tuple[str, dict]]] = {}
    for nid, rec in records.items():
        groups.setdefault(rec["collection"], []).append((nid, rec))
    for coll, items in groups.items():
        docs = _by_keys(coll, [rec["key"] for _, rec in items], client=client)
        by_id = {d.get("_id"): d for d in docs if isinstance(d, dict)}
        by_key = {d.get("_key"): d for d in docs if isinstance(d, dict)}
        for nid, rec in items:
            doc = by_id.get(nid) or by_key.get(rec["key"])
            if not isinstance(doc, dict):
                raise RuntimeError(f"traverse neighbour node not found: {nid}")
            doc_id = doc.get("_id")
            if doc_id is not None and doc_id != nid:
                raise RuntimeError(f"traverse neighbour identity mismatch: wanted {nid}, got {doc_id!r}")
            doc_key = doc.get("_key")
            if doc_key is not None and doc_key != rec["key"]:
                raise RuntimeError(f"traverse neighbour key mismatch: wanted {rec['key']!r}, got {doc_key!r}")
            rec["title"] = doc.get("title")
            rec["text"] = str(doc.get("text") or doc.get("retrieval_text") or doc.get("description")
                              or doc.get("summary") or "")[:400]
            rec["media_kind"] = doc.get("media_kind")
            rec["source"] = doc.get("source")
            rec["start_s"] = doc.get("start_s")
            rec["end_s"] = doc.get("end_s")
    return {"node_id": node_id, "neighbors": list(records.values())}


def recall_with_edges(persona: str, query: str, k: int = 6, depth: int = 2, limit: int = 12,
                      client=None) -> list[dict]:
    """Recall the persona's memories and attach their multi-hop graph neighbours (related memories, media nodes,
    other agents) through persona_memory_edges. A traversal failure is loud (RuntimeError)."""
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import persona_memory as pm
    d = pm.recall_persona_memories(persona, query, k=k, client=client)
    memories = []
    for m in d["memories"]:
        edges = list(m.get("edges") or [])
        rid = m.get("record_id")
        if rid:
            trav = traverse(f"persona_memory/{rid}", depth=depth, limit=limit, client=client)
            edges = edges + trav["neighbors"]
        memories.append({"text": m.get("text"), "record_id": rid, "tags": m.get("tags") or [], "edges": edges})
    return memories


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Multimodal persona memory graph (script memories, media nodes, ToM edges).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("media"); s.add_argument("--persona", required=True); s.add_argument("--kind", required=True)
    s.add_argument("--title", required=True); s.add_argument("--description", required=True)
    s.add_argument("--source", default=None); s.add_argument("--start-s", type=float, default=None)
    s.add_argument("--end-s", type=float, default=None)
    l = sub.add_parser("link"); l.add_argument("--from-id", required=True); l.add_argument("--to-id", required=True)
    l.add_argument("--relationship", required=True); l.add_argument("--rationale", required=True)
    l.add_argument("--weight", type=float, default=1.0); l.add_argument("--persona", default=None)
    l.add_argument("--tom-tag", action="append", default=[])
    sc = sub.add_parser("script"); sc.add_argument("--persona", required=True); sc.add_argument("--script-json", required=True)
    sc.add_argument("--emotion", default=None); sc.add_argument("--shared-experience", default=None)
    sc.add_argument("--related", default=""); sc.add_argument("--query", default="")
    r = sub.add_parser("recall"); r.add_argument("--persona", required=True); r.add_argument("--query", required=True)
    r.add_argument("--k", type=int, default=6); r.add_argument("--depth", type=int, default=2)
    t = sub.add_parser("traverse"); t.add_argument("--node-id", required=True)
    t.add_argument("--depth", type=int, default=2); t.add_argument("--limit", type=int, default=20)
    args = ap.parse_args(argv)
    if args.cmd == "media":
        print(json.dumps(store_media_node(args.persona, args.kind, args.title, args.description, source=args.source,
                                          start_s=args.start_s, end_s=args.end_s))); return 0
    if args.cmd == "link":
        print(json.dumps(link_nodes(args.from_id, args.to_id, args.relationship, weight=args.weight,
                                    rationale=args.rationale, tom_tags=args.tom_tag, persona=args.persona))); return 0
    if args.cmd == "script":
        spec = json.loads(args.script_json)
        related = [x.strip() for x in args.related.split(",") if x.strip()]
        print(json.dumps(store_memory_script(args.persona, spec["title"], spec["setting"], spec["elements"],
                                             spec["outcome"], query=args.query, emotion=args.emotion,
                                             shared_experience=args.shared_experience, related_agents=related))); return 0
    if args.cmd == "traverse":
        print(json.dumps(traverse(args.node_id, depth=args.depth, limit=args.limit))); return 0
    print(json.dumps(recall_with_edges(args.persona, args.query, k=args.k, depth=args.depth))); return 0


if __name__ == "__main__":
    raise SystemExit(main())
