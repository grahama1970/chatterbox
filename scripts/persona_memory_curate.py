#!/usr/bin/env python3
"""Curation interface for persona memories: list, show, edit, retract, restore, history, mood.

Everything goes through the memory daemon's HTTP endpoints - no AQL, no direct ArangoDB:
  /list   {collection: persona_memory, filters: {persona_id | record_type | _key}, include_retracted?}
  /list   {collection: persona_memory_edges, filters: {_from | _to}}   (active edges only)
  /list   {collection: persona_memory_lifecycle, filters: {target_ref}} (append-only audit)
  /recall/by-keys  {collection, keys}                                   (edge neighbours)
  /upsert {collection, documents}                                       (edit; Memory refuses retracted rows)
  /persona-memory/retract {key, actor, reason}                           (reversible retire + audit)
  /persona-memory/restore {key, actor, reason}                           (restore + audit)
  /persona/mood {persona_id}                                            (what currently drives the mood)

Retraction is reversible and audited: Memory stamps retracted_at/retraction_reason/
retraction_actor/retraction_id on the record, removes its incident graph edges, and appends
a persona_memory_lifecycle row carrying the removed edge snapshots. Retracted records are
excluded from /list, recall and mood unless include_retracted is passed. A local edit is
refused before the write while the record is retracted; the CLI never hard-deletes.

Every lifecycle call is verified by read-back, not by the endpoint's own success: the audit
row must be readable and the default visibility must have changed as claimed.

Edits: read the current document, apply the patch, send the whole document back through
/upsert so validate_persona_memory_update sees every field (it preserves investigation_id).
Baseline/persona_profile documents are editable only with --as-human (author=human), the
scope Memory specified for baseline edits; persona-authored memories edit normally.

Run:  .venv/bin/python -I scripts/persona_memory_curate.py list --persona alex
      .venv/bin/python -I scripts/persona_memory_curate.py list --persona alex --include-retracted
      .venv/bin/python -I scripts/persona_memory_curate.py show <key> --include-retracted
      .venv/bin/python -I scripts/persona_memory_curate.py edit <key> --text "..." --mood calm
      .venv/bin/python -I scripts/persona_memory_curate.py retract <key> --reason "incorrect" --actor human
      .venv/bin/python -I scripts/persona_memory_curate.py restore <key> --reason "corrected" --actor human
      .venv/bin/python -I scripts/persona_memory_curate.py history <key>
      .venv/bin/python -I scripts/persona_memory_curate.py mood --persona alex
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import persona_memory as pm  # noqa: E402

MEMORY_URL = os.environ.get("CHATTERBOX_MEMORY_URL", "http://127.0.0.1:8601")
EDGE_COLLECTION = "persona_memory_edges"
LIFECYCLE_COLLECTION = "persona_memory_lifecycle"


# --------------------------------------------------------------------------- contracts

class ListPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    documents: list[dict[str, Any]] = Field(default_factory=list)
    items: list[dict[str, Any]] | None = None
    total: int | None = None
    count: int | None = None


class MemoryRow(BaseModel):
    model_config = ConfigDict(extra="allow")
    key: str = Field(alias="_key", min_length=1)
    persona_id: str | None = None
    record_type: str | None = None
    author: str | None = None
    retracted_at: str | None = None
    retraction_reason: str | None = None
    retraction_actor: str | None = None
    retraction_id: str | None = None


class LifecycleRow(BaseModel):
    model_config = ConfigDict(extra="allow")
    key: str = Field(alias="_key", min_length=1)
    schema_id: str | None = Field(default=None, alias="schema")
    target_ref: str = Field(min_length=1)
    operation: Literal["retract", "restore"]
    reason: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    occurred_at: str = Field(min_length=1)
    retraction_id: str | None = None
    edge_refs: list[str] = Field(default_factory=list)
    skipped_edge_refs: list[str] = Field(default_factory=list)
    retract_event_ref: str | None = None


class EdgeRow(BaseModel):
    model_config = ConfigDict(extra="allow")
    key: str | None = Field(default=None, alias="_key")
    from_ref: str = Field(alias="_from", min_length=1)
    to_ref: str = Field(alias="_to", min_length=1)
    relationship_type: str | None = None


class NeighborRow(BaseModel):
    model_config = ConfigDict(extra="allow")
    key: str = Field(alias="_key", min_length=1)


class LifecycleRequest(BaseModel):
    """Memory's PersonaMemoryLifecycleRequest is extra=forbid; mirror those limits."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    key: str = Field(min_length=1, max_length=254)
    actor: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)


class LifecycleResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    ok: bool
    operation: Literal["retract", "restore"]
    committed: bool
    target_ref: str = Field(min_length=1)
    retraction_id: str | None = None
    edge_refs_changed: list[str] = Field(default_factory=list)
    skipped_edge_refs: list[str] = Field(default_factory=list)
    already_retracted: bool = False
    already_active: bool = False
    audit_ref: str | None = None
    retracted: bool | None = None


# --------------------------------------------------------------------------- transport

def _client() -> httpx.Client:
    return httpx.Client(base_url=MEMORY_URL, timeout=httpx.Timeout(30.0, connect=3.0))


def _post(c: httpx.Client, path: str, payload: dict, what: str) -> tuple[int, dict]:
    r = c.post(path, json=payload)
    try:
        body = r.json()
    except Exception:  # noqa: BLE001  a non-JSON body is reported verbatim, never swallowed
        body = {"text": r.text[:400]}
    return r.status_code, body if isinstance(body, dict) else {"value": body}


def _reason_of(body: dict) -> str:
    detail = body.get("detail")
    if isinstance(detail, dict):
        return str(detail.get("reason") or detail)
    if isinstance(detail, list):
        return json.dumps(detail)[:400]
    return str(detail or body)[:400]


def _validate(model: type[BaseModel], value: Any, what: str) -> BaseModel:
    try:
        return model.model_validate(value)
    except ValidationError as e:
        raise RuntimeError(f"{what} failed schema: {e}") from e


def _documents(body: dict, what: str) -> list[dict[str, Any]]:
    result: ListPayload = _validate(ListPayload, body, f"{what} response")
    return result.documents or result.items or []


def _persona_id(persona: str | None) -> str | None:
    if not persona or persona == "all":
        return None
    if persona in pm.PERSONA_ID:
        return pm.PERSONA_ID[persona]
    return persona  # allow a full persona id


def _head(text: str, n: int = 90) -> str:
    return " ".join(str(text or "").split())[:n]


# --------------------------------------------------------------------------- reads

def list_memories(c: httpx.Client, persona: str | None, record_type: str | None, limit: int,
                  offset: int, include_retracted: bool = False) -> dict:
    filters: dict = {}
    pid = _persona_id(persona)
    if pid:
        filters["persona_id"] = pid
    if record_type:
        filters["record_type"] = record_type
    if not filters:
        raise RuntimeError("list needs --persona or --record-type (memory /list refuses an unbounded scan)")
    payload = {"collection": "persona_memory", "filters": filters,
               "limit": int(limit), "offset": int(offset)}
    if include_retracted:
        payload["include_retracted"] = True
    status, body = _post(c, "/list", payload, "list persona_memory")
    if status != 200:
        raise RuntimeError(f"list failed: HTTP {status} {_reason_of(body)}")
    rows = [_validate(MemoryRow, d, "persona_memory row") for d in _documents(body, "persona_memory list")]
    return {"total": body.get("total"), "count": body.get("count"),
            "documents": [r.model_dump(by_alias=True, exclude_none=True) for r in rows]}


def _document_by_key(c: httpx.Client, key: str, include_retracted: bool = False) -> dict | None:
    payload = {"collection": "persona_memory", "filters": {"_key": key}, "limit": 2}
    if include_retracted:
        payload["include_retracted"] = True
    status, body = _post(c, "/list", payload, "read persona_memory")
    if status != 200:
        raise RuntimeError(f"persona_memory/{key} read failed: HTTP {status} {_reason_of(body)}")
    docs = _documents(body, "persona_memory list")
    if len(docs) > 1:
        raise RuntimeError(f"persona_memory/{key} returned {len(docs)} rows; expected at most one")
    if not docs:
        return None
    return dict(_validate(MemoryRow, docs[0], f"persona_memory/{key}").model_dump(by_alias=True,
                                                                                 exclude_none=True))


def lifecycle_for(c: httpx.Client, key: str) -> list[dict]:
    target = f"persona_memory/{key}"
    status, body = _post(c, "/list", {"collection": LIFECYCLE_COLLECTION,
                                      "filters": {"target_ref": target}, "limit": 100},
                         f"list lifecycle for {target}")
    if status != 200:
        raise RuntimeError(f"lifecycle read failed: HTTP {status} {_reason_of(body)}")
    rows = [_validate(LifecycleRow, d, "persona_memory_lifecycle row")
            for d in _documents(body, "persona_memory_lifecycle list")]
    rows.sort(key=lambda row: (row.occurred_at, row.key))
    return [row.model_dump(by_alias=True, exclude_none=True) for row in rows]


def edges_of(c: httpx.Client, key: str) -> dict:
    node = f"persona_memory/{key}"
    out = {"outgoing": [], "incoming": []}
    for direction, filt in (("outgoing", {"_from": node}), ("incoming", {"_to": node})):
        status, body = _post(c, "/list", {"collection": EDGE_COLLECTION, "filters": filt, "limit": 100},
                             f"list edges {direction}")
        if status != 200:
            raise RuntimeError(f"edge list {direction} failed: HTTP {status} {_reason_of(body)}")
        out[direction] = [
            _validate(EdgeRow, row, f"{direction} persona_memory_edges row").model_dump(
                by_alias=True, exclude_none=True
            )
            for row in _documents(body, f"{direction} edge list")
        ]
    return out


def show_memory(c: httpx.Client, key: str, include_retracted: bool = False) -> dict:
    doc = _document_by_key(c, key, include_retracted=include_retracted)
    if doc is None:
        scope = "including retracted rows" if include_retracted else "active rows"
        raise RuntimeError(f"persona_memory/{key} not found ({scope})")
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
            raise RuntimeError(f"neighbour read failed for {coll}: HTTP {status} {_reason_of(body)}")
        neighbours.extend(
            _validate(NeighborRow, row, f"by-keys {coll} row").model_dump(by_alias=True, exclude_none=True)
            for row in _documents(body, f"by-keys {coll}")
        )
    return {"document": doc, "edges": edges, "neighbours": neighbours}


# --------------------------------------------------------------------------- writes

def edit_memory(c: httpx.Client, key: str, patch: dict, as_human: bool) -> dict:
    if as_human and patch.get("author") not in (None, "human"):
        raise RuntimeError("--as-human writes author=human; --author persona contradicts it (nothing was written)")
    cur = show_memory(c, key, include_retracted=True)
    doc = dict(cur["document"])
    if doc.get("retracted_at") is not None:
        raise RuntimeError(
            f"persona_memory/{key} is retracted ({doc.get('retraction_reason')} by "
            f"{doc.get('retraction_actor')} at {doc.get('retracted_at')}); restore it before editing"
        )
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
        raise RuntimeError(f"edit refused: HTTP {status} {_reason_of(body)}")
    back = show_memory(c, key, include_retracted=True)["document"]
    expected: dict[str, Any] = {}
    if patch.get("text") is not None:
        expected["claim"] = patch["text"]
    if patch.get("story_text") is not None:
        expected["story_text"] = patch["story_text"]
        expected["retrieval_text"] = patch["story_text"]
    if patch.get("tags") is not None:
        expected["tags"] = [t.strip() for t in patch["tags"].split(",") if t.strip()]
    for field in ("title", "author"):
        if patch.get(field) is not None:
            expected[field] = patch[field]
    mismatches = {field: {"expected": value, "actual": back.get(field)}
                  for field, value in expected.items() if back.get(field) != value}
    if mismatches:
        raise RuntimeError(f"edit read-back mismatch for persona_memory/{key}: {json.dumps(mismatches)}")
    return {"upsert": body, "readback": {k: back.get(k) for k in expected}, "author": back.get("author")}


def _lifecycle_call(c: httpx.Client, key: str, operation: Literal["retract", "restore"],
                    reason: str, actor: str) -> dict:
    """POST the lifecycle change, then prove it from independent read-backs."""
    req: LifecycleRequest = _validate(LifecycleRequest,
                                      {"key": key, "actor": actor, "reason": reason},
                                      "lifecycle request")
    target = f"persona_memory/{key}"
    status, body = _post(c, f"/persona-memory/{operation}", req.model_dump(), f"{operation} persona_memory")
    if status != 200:
        raise RuntimeError(f"{operation} refused: HTTP {status} {_reason_of(body)}")
    response: LifecycleResponse = _validate(LifecycleResponse, body, f"{operation} response")
    if not response.ok or response.operation != operation:
        raise RuntimeError(f"{operation} returned inconsistent success body: {body}")
    if response.target_ref != target:
        raise RuntimeError(f"{operation} answered for {response.target_ref}, expected {target}")
    already_settled = response.already_retracted if operation == "retract" else response.already_active
    if not response.committed and not already_settled:
        raise RuntimeError(f"{operation} returned neither committed nor already-settled: {body}")

    history = lifecycle_for(c, key)
    latest_audit = None
    if response.audit_ref:
        collection, separator, audit_key = response.audit_ref.partition("/")
        if not separator or collection != LIFECYCLE_COLLECTION or not audit_key:
            raise RuntimeError(f"{operation} returned invalid audit_ref {response.audit_ref!r}")
        matches = [row for row in history if row.get("_key") == audit_key]
        if len(matches) != 1:
            raise RuntimeError(f"{operation} audit_ref {response.audit_ref} resolved to {len(matches)} rows")
        latest_audit = matches[0]
    elif response.retraction_id:
        matches = [row for row in history
                   if row.get("operation") == "retract" and row.get("retraction_id") == response.retraction_id]
        if len(matches) > 1:
            raise RuntimeError(f"{operation} retraction_id {response.retraction_id} resolved to {len(matches)} audit rows")
        latest_audit = matches[0] if matches else None
    committed = response.committed
    if committed and latest_audit is None:
        raise RuntimeError(f"{operation} reported committed, but no exact {operation} audit row is readable "
                           f"for {target}")
    if committed:
        for field, expected in (("operation", operation), ("actor", actor), ("reason", reason)):
            if latest_audit.get(field) != expected:
                raise RuntimeError(f"{operation} audit read-back {field}={latest_audit.get(field)!r}, "
                                   f"expected {expected!r}")
        if response.retraction_id and latest_audit.get("retraction_id") != response.retraction_id:
            raise RuntimeError(f"{operation} audit row retraction_id "
                               f"{latest_audit.get('retraction_id')} != response {response.retraction_id}")

    visible_default = _document_by_key(c, key) is not None
    visible_audit = _document_by_key(c, key, include_retracted=True)
    if visible_audit is None:
        raise RuntimeError(f"{target} is not readable even with include_retracted after {operation}")
    retracted_at = visible_audit.get("retracted_at")
    if operation == "retract":
        if visible_default:
            raise RuntimeError(f"{operation} reported success but {target} still appears in the default read")
        if retracted_at is None:
            raise RuntimeError(f"{operation} reported success but {target} carries no retracted_at stamp")
        if committed:
            for field, expected in (("retraction_reason", reason), ("retraction_actor", actor),
                                    ("retraction_id", response.retraction_id)):
                if visible_audit.get(field) != expected:
                    raise RuntimeError(f"retract record read-back {field}={visible_audit.get(field)!r}, "
                                       f"expected {expected!r}")
    else:
        if not visible_default:
            raise RuntimeError(f"{operation} reported success but {target} is still hidden from the default read")
        if retracted_at is not None:
            raise RuntimeError(f"{operation} reported success but {target} still carries retracted_at")
        stale_stamps = {field: visible_audit[field] for field in
                        ("retraction_reason", "retraction_actor", "retraction_id")
                        if visible_audit.get(field) is not None}
        if stale_stamps:
            raise RuntimeError(f"restore left stale retraction stamps on {target}: {stale_stamps}")
    return {
        "operation": operation,
        "status": status,
        "committed": committed,
        "already_settled": already_settled,
        "target_ref": target,
        "retraction_id": response.retraction_id or (visible_audit.get("retraction_id") if operation == "retract" else None),
        "audit_ref": response.audit_ref or (f"{LIFECYCLE_COLLECTION}/{latest_audit['_key']}" if latest_audit else None),
        "audit": latest_audit,
        "edge_refs_changed": response.edge_refs_changed,
        "skipped_edge_refs": response.skipped_edge_refs,
        "default_read_visible": visible_default,
        "record": {k: visible_audit.get(k) for k in
                   ("_key", "retracted_at", "retraction_reason", "retraction_actor", "retraction_id")},
    }


def retract_memory(c: httpx.Client, key: str, reason: str, actor: str) -> dict:
    return _lifecycle_call(c, key, "retract", reason, actor)


def restore_memory(c: httpx.Client, key: str, reason: str, actor: str) -> dict:
    return _lifecycle_call(c, key, "restore", reason, actor)


def mood_for(c: httpx.Client, persona: str) -> dict:
    pid = _persona_id(persona)
    if not pid:
        raise RuntimeError("mood needs --persona alex|jordan or a full persona id")
    status, body = _post(c, "/persona/mood", {"persona_id": pid}, "persona mood")
    if status != 200:
        return {"status": status, "mood": body}
    mood = _validate(pm.MoodState, body, "persona mood response")
    return {"status": status, "mood": mood.model_dump(by_alias=True)}


# --------------------------------------------------------------------------- cli

def _print_lifecycle(rows: list[dict]) -> None:
    if not rows:
        print("  (no lifecycle rows)")
        return
    for row in rows:
        print(f"  {row.get('occurred_at','')}  {row.get('operation',''):<7}  actor={row.get('actor','')}  "
              f"reason={_head(row.get('reason'), 60)}  retraction_id={row.get('retraction_id') or '-'}  "
              f"edges={len(row.get('edge_refs') or [])}"
              + (f"  skipped={len(row['skipped_edge_refs'])}" if row.get("skipped_edge_refs") else ""))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Curation interface for persona memories.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list"); ls.add_argument("--persona", default="all")
    ls.add_argument("--record-type", default=None); ls.add_argument("--limit", type=int, default=25)
    ls.add_argument("--offset", type=int, default=0); ls.add_argument("--json", action="store_true")
    ls.add_argument("--include-retracted", action="store_true",
                    help="audit view: include retracted records (they are hidden by default)")
    sh = sub.add_parser("show"); sh.add_argument("key"); sh.add_argument("--json", action="store_true")
    sh.add_argument("--include-retracted", action="store_true")
    ed = sub.add_parser("edit"); ed.add_argument("key")
    ed.add_argument("--text"); ed.add_argument("--story-text"); ed.add_argument("--mood")
    ed.add_argument("--tags", help="comma-separated"); ed.add_argument("--title")
    ed.add_argument("--author", choices=["persona", "human"], default=None)
    ed.add_argument("--as-human", action="store_true"); ed.add_argument("--json", action="store_true")
    rt = sub.add_parser("retract"); rt.add_argument("key")
    rt.add_argument("--reason", required=True, help="why the record is retired (audited)")
    rt.add_argument("--actor", required=True, help="who retired it (audited)")
    rt.add_argument("--json", action="store_true")
    rs = sub.add_parser("restore"); rs.add_argument("key")
    rs.add_argument("--reason", required=True, help="why the record is restored (audited)")
    rs.add_argument("--actor", required=True, help="who restored it (audited)")
    rs.add_argument("--json", action="store_true")
    hi = sub.add_parser("history"); hi.add_argument("key"); hi.add_argument("--json", action="store_true")
    md = sub.add_parser("mood"); md.add_argument("--persona", required=True)
    md.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    c = _client()
    try:
        if args.cmd == "list":
            out = list_memories(c, args.persona, args.record_type, args.limit, args.offset,
                                include_retracted=args.include_retracted)
            if args.json:
                print(json.dumps(out, indent=2)); return 0
            print(f"{out['count']} of {out['total']} persona_memory rows"
                  + (" (including retracted)" if args.include_retracted else ""))
            for d in out["documents"]:
                text = d.get("story_text") or d.get("retrieval_text") or d.get("text") or ""
                stamp = f"[retracted {d.get('retracted_at')}] " if d.get("retracted_at") else ""
                print(f"{d.get('_key')}  {d.get('persona_id','')}  {d.get('record_type','')}  "
                      f"{d.get('author','')}  {d.get('mood_label') or d.get('mood') or ''}  {stamp}{_head(text)}")
            return 0
        if args.cmd == "show":
            out = show_memory(c, args.key, include_retracted=args.include_retracted)
            if args.json:
                print(json.dumps(out, indent=2)); return 0
            d = out["document"]
            print(f"persona_memory/{args.key}  [{d.get('record_type')}]  persona={d.get('persona_id')} "
                  f"author={d.get('author')}")
            if d.get("retracted_at"):
                print(f"RETRACTED {d.get('retracted_at')} by {d.get('retraction_actor')}: "
                      f"{d.get('retraction_reason')}  (retraction_id {d.get('retraction_id')})")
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
        if args.cmd in ("retract", "restore"):
            fn = retract_memory if args.cmd == "retract" else restore_memory
            out = fn(c, args.key, args.reason, args.actor)
            if args.json:
                print(json.dumps(out, indent=2)); return 0
            state = "committed" if out["committed"] else f"already settled ({out['already_settled']})"
            print(f"{args.cmd} persona_memory/{args.key}: {state}")
            print(f"  audit: {out['audit_ref']}  retraction_id={out['retraction_id'] or '-'}")
            print(f"  edges changed: {len(out['edge_refs_changed'])}")
            print(f"  default read visible: {out['default_read_visible']}")
            print(f"  stamps: {json.dumps({k: v for k, v in out['record'].items() if k != '_key'})}")
            return 0
        if args.cmd == "history":
            rows = lifecycle_for(c, args.key)
            if args.json:
                print(json.dumps(rows, indent=2)); return 0
            print(f"persona_memory/{args.key}: {len(rows)} lifecycle row(s)")
            _print_lifecycle(rows)
            return 0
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
