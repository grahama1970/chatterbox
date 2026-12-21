#!/usr/bin/env python3
"""Curation interface for persona memories: list, show (with its ToM graph), edit, retract, mood.

Everything goes through the memory daemon's HTTP endpoints - no AQL, no direct ArangoDB:
  /list   {collection: persona_memory, filters: {persona_id | record_type}, limit, offset}
  /list   {collection: persona_memory_edges, filters: {_from | _to}}   (outgoing/incoming edges)
  /recall/by-keys  {collection, keys}                                   (edge neighbours)
  /upsert {collection, documents}                                       (edit; validated server-side)
  /retract {collection: persona_memory, ...}                            (retract, not hard delete)
  /persona/mood {persona_id}                                            (what currently drives the mood)

Edits: read the current document, apply the patch, send the whole document back through
/upsert so validate_persona_memory_update sees every field (it preserves investigation_id).
Baseline/persona_profile documents are editable only with --as-human (author=human), the
scope Memory specified for baseline edits; persona-authored memories edit normally.

Run:  .venv/bin/python -I scripts/persona_memory_curate.py list --persona alex
      .venv/bin/python -I scripts/persona_memory_curate.py show <key>
      .venv/bin/python -I scripts/persona_memory_curate.py edit <key> --text "..." --mood calm
      .venv/bin/python -I scripts/persona_memory_curate.py retract <key> --reason "wrong"
      .venv/bin/python -I scripts/persona_memory_curate.py mood --persona alex
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import persona_memory as pm  # noqa: E402

MEMORY_URL = os.environ.get("CHATTERBOX_MEMORY_URL", "http://127.0.0.1:8601")
EDGE_COLLECTION = "persona_memory_edges"


def _client() -> httpx.Client:
    return httpx.Client(base_url=MEMORY_URL, timeout=httpx.Timeout(30.0, connect=3.0))


def _post(c: httpx.Client, path: str, payload: dict, what: str) -> tuple[int, dict]:
    r = c.post(path, json=payload)
    try:
        body = r.json()
    except Exception:  # noqa: BLE001  a non-JSON body is reported verbatim, never swallowed
        body = {"text": r.text[:400]}
    return r.status_code, body if isinstance(body, dict) else {"value": body}


def _persona_id(persona: str | None) -> str | None:
    if not persona or persona == "all":
        return None
    if persona in pm.PERSONA_ID:
        return pm.PERSONA_ID[persona]
    return persona  # allow a full persona id


def _head(text: str, n: int = 90) -> str:
    return " ".join(str(text or "").split())[:n]


def list_memories(c: httpx.Client, persona: str | None, record_type: str | None, limit: int,
                  offset: int) -> dict:
    filters: dict = {}
    pid = _persona_id(persona)
    if pid:
        filters["persona_id"] = pid
    if record_type:
        filters["record_type"] = record_type
    if not filters:
        raise RuntimeError("list needs --persona or --record-type (memory /list refuses an unbounded scan)")
    status, body = _post(c, "/list", {"collection": "persona_memory", "filters": filters,
                                      "limit": int(limit), "offset": int(offset)}, "list persona_memory")
    if status != 200:
        raise RuntimeError(f"list failed: HTTP {status} {str(body)[:300]}")
    return {"total": body.get("total"), "count": body.get("count"), "documents": body.get("documents") or []}


def edges_of(c: httpx.Client, key: str) -> dict:
    node = f"persona_memory/{key}"
    out = {"outgoing": [], "incoming": []}
    for direction, filt in (("outgoing", {"_from": node}), ("incoming", {"_to": node})):
        status, body = _post(c, "/list", {"collection": EDGE_COLLECTION, "filters": filt, "limit": 100},
                             f"list edges {direction}")
        if status != 200:
            raise RuntimeError(f"edge list {direction} failed: HTTP {status} {str(body)[:300]}")
        out[direction] = body.get("documents") or []
    return out


def show_memory(c: httpx.Client, key: str, include_retracted: bool = False) -> dict:
    status, body = _post(c, "/list", {"collection": "persona_memory",
                                      "filters": {"_key": key}, "limit": 1,
                                      **({"include_retracted": True} if include_retracted else {})},
                         "read persona_memory")
    docs = body.get("documents") or body.get("items") or [] if status == 200 else []
    if not docs:
        raise RuntimeError(f"persona_memory/{key} not found (HTTP {status})")
    doc = docs[0]
    edges = edges_of(c, key)
    neighbours = []
    targets = [e.get("_to") for e in edges["outgoing"]] + [e.get("_from") for e in edges["incoming"]]
    keys_by_coll: dict[str, list[str]] = {}
    for t in targets:
        if isinstance(t, str) and t.count("/") == 1:
            coll, k = t.split("/", 1)
            keys_by_coll.setdefault(coll, []).append(k)
    for coll, keys in keys_by_coll.items():
        status, body = _post(c, "/recall/by-keys", {"collection": coll, "keys": keys}, f"by-keys {coll}")
        if status != 200:
            raise RuntimeError(f"neighbour read failed for {coll}: HTTP {status} {str(body)[:300]}")
        neighbours.extend(body.get("documents") or body.get("items") or [])
    return {"document": doc, "edges": edges, "neighbours": neighbours}


def edit_memory(c: httpx.Client, key: str, patch: dict, as_human: bool) -> dict:
    cur = show_memory(c, key)
    doc = dict(cur["document"])
    if doc.get("record_type") == "persona_profile" and not as_human:
        raise RuntimeError("baseline persona_profile edits require --as-human (author=human only)")
    for k, v in patch.items():
        if v is None:
            continue
        if k == "tags":
            doc[k] = [t.strip() for t in v.split(",") if t.strip()]
        else:
            doc[k] = v
    if patch.get("story_text") is not None:
        doc["retrieval_text"] = patch["story_text"]
    if patch.get("text") is not None and not doc.get("story_text"):
        doc["retrieval_text"] = patch["text"]
    if patch.get("text") is not None:
        doc["claim"] = patch["text"]
    if as_human:
        doc["author"] = "human"
    # the persona_memory validator is extra=forbid: only documented store fields go back
    for drop in ("edited_at", "mood_label"):
        doc.pop(drop, None)
    status, body = _post(c, "/upsert", {"collection": "persona_memory", "documents": [doc]}, "upsert edit")
    if status != 200:
        raise RuntimeError(f"edit refused: HTTP {status} {str(body)[:400]}")
    back = show_memory(c, key, include_retracted=True)["document"]
    changed = {k: back.get(k) for k in patch if patch[k] is not None}
    return {"upsert": body, "readback": changed, "author": back.get("author")}


def retract_memory(c: httpx.Client, key: str, reason: str, actor: str) -> dict:
    """Refuse until Memory exposes key-addressed soft-retract/restore for persona_memory.

    The live /retract endpoint is sparta_controls-only. A direct delete performed by the Memory
    owner is irreversible, so the curation CLI must not pretend the typed endpoint exists.
    """
    raise RuntimeError(
        f"persona_memory/{key} was not changed: /retract does not support persona_memory. "
        "Use the Memory-owned deletion path with this key, reason, and actor; it is irreversible. "
        "Chatterbox retract will be enabled only after Memory ships auditable soft-retract/restore."
    )


def mood_for(c: httpx.Client, persona: str) -> dict:
    pid = _persona_id(persona)
    if not pid:
        raise RuntimeError("mood needs --persona alex|jordan or a full persona id")
    status, body = _post(c, "/persona/mood", {"persona_id": pid}, "persona mood")
    return {"status": status, "mood": body}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Curation interface for persona memories.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list"); ls.add_argument("--persona", default="all")
    ls.add_argument("--record-type", default=None); ls.add_argument("--limit", type=int, default=25)
    ls.add_argument("--offset", type=int, default=0); ls.add_argument("--json", action="store_true")
    sh = sub.add_parser("show"); sh.add_argument("key"); sh.add_argument("--json", action="store_true")
    ed = sub.add_parser("edit"); ed.add_argument("key")
    ed.add_argument("--text"); ed.add_argument("--story-text"); ed.add_argument("--mood")
    ed.add_argument("--tags", help="comma-separated"); ed.add_argument("--title")
    ed.add_argument("--author", choices=["persona", "human"], default=None)
    ed.add_argument("--as-human", action="store_true"); ed.add_argument("--json", action="store_true")
    rt = sub.add_parser("retract"); rt.add_argument("key"); rt.add_argument("--reason", default="incorrect")
    rt.add_argument("--actor", default="human"); rt.add_argument("--json", action="store_true")
    md = sub.add_parser("mood"); md.add_argument("--persona", required=True)
    md.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    c = _client()
    try:
        if args.cmd == "list":
            out = list_memories(c, args.persona, args.record_type, args.limit, args.offset)
            if args.json:
                print(json.dumps(out, indent=2)); return 0
            print(f"{out['count']} of {out['total']} persona_memory rows")
            for d in out["documents"]:
                text = d.get("story_text") or d.get("retrieval_text") or d.get("text") or ""
                print(f"{d.get('_key')}  {d.get('persona_id','')}  {d.get('record_type','')}  "
                      f"{d.get('author','')}  {d.get('mood_label') or d.get('mood') or ''}  {_head(text)}")
            return 0
        if args.cmd == "show":
            out = show_memory(c, args.key)
            if args.json:
                print(json.dumps(out, indent=2)); return 0
            d = out["document"]
            print(f"persona_memory/{args.key}  [{d.get('record_type')}]  persona={d.get('persona_id')} "
                  f"author={d.get('author')}")
            print((d.get("story_text") or d.get("retrieval_text") or d.get("text") or "")[:2000])
            print(f"outgoing edges: {len(out['edges']['outgoing'])}  incoming: {len(out['edges']['incoming'])}")
            for e in out["edges"]["outgoing"]:
                print(f"  -> {e.get('_to')}  [{e.get('relationship_type')}]  {_head(e.get('rationale'), 70)}")
            for e in out["edges"]["incoming"]:
                print(f"  <- {e.get('_from')}  [{e.get('relationship_type')}]  {_head(e.get('rationale'), 70)}")
            return 0
        if args.cmd == "edit":
            tags = [t.strip() for t in (args.tags or "").split(",") if t.strip()]
            if args.mood:
                tags = [t for t in tags if not t.startswith("mood:")] + [f"mood:{args.mood}"]
            patch = {"text": args.text, "story_text": args.story_text,
                     "tags": ",".join(tags) if tags else None, "title": args.title}
            if args.as_human and args.author is None:
                args.author = "human"
            if args.author:
                patch["author"] = args.author
            out = edit_memory(c, args.key, patch, args.as_human)
            print(json.dumps(out, indent=2) if args.json else
                  f"edited persona_memory/{args.key}: {json.dumps(out['readback'])[:300]}")
            return 0
        if args.cmd == "retract":
            out = retract_memory(c, args.key, args.reason, args.actor)
            print(json.dumps(out, indent=2) if args.json else
                  f"retract HTTP {out['status']}: {json.dumps(out['response'])[:400]}")
            return 0 if out["status"] == 200 else 1
        out = mood_for(c, args.persona)
        if args.json:
            print(json.dumps(out, indent=2)); return 0 if out["status"] == 200 else 1
        print(f"mood HTTP {out['status']}: {json.dumps(out['mood'])[:600]}")
        return 0 if out["status"] == 200 else 1
    except Exception as e:  # noqa: BLE001  surface the refusal plainly, exit nonzero
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
