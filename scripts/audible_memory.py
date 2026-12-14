#!/usr/bin/env python3
"""Item 452: durable audible conversation context through memory's agent_conversations endpoints.

Append: POST /agent-conversations/turn (memory, live 2026-12-14) - one turn per call, content-hash keyed (retries
idempotent), rolling compaction built in on the memory side.
Read: GET /agent-conversations/turns (memory, deployed 2026-12-14, build 9417d18bfec8) - cursor paginated with
next_cursor {"after_ts", "after_key"} while has_more. On 404/405 (route not deployed) it falls back to POST /list
filters {"session_id": ...}, sorted client-side by ts_unix and labelled source "list".
Chatterbox only talks HTTP to the memory daemon; it never writes ArangoDB directly.
"""
from __future__ import annotations

import os
import time

import httpx

MEMORY_URL = os.environ.get("CHATTERBOX_MEMORY_URL", "http://127.0.0.1:8601")
USER_ID = "chatterbox-listener"
TURN_SCHEMA = "memory.archived_session_turn.v1"
TURN_TEXT_LIMIT = 4000


def _client():
    return httpx.Client(base_url=MEMORY_URL, timeout=httpx.Timeout(15.0, connect=2.0))


def append_turn(session_id: str, speaker: str, text: str, turn_id: str, ts: int | None = None, client=None) -> dict:
    """Store ONE audible turn in agent_conversations via memory. Fails loudly on any non-success."""
    ts = int(ts if ts is not None else time.time())
    if len(str(text)) > TURN_TEXT_LIMIT:
        # never silently truncate a turn: a stored conversation that differs from the spoken one is corruption
        raise RuntimeError(f"turn text is {len(str(text))} chars, over the memory limit {TURN_TEXT_LIMIT}; refusing to truncate")
    payload = {
        "session_id": session_id,
        "user_id": USER_ID,
        "messages": [{"id": turn_id, "sender": speaker, "content": str(text), "timestamp": ts}],
    }
    c = client or _client()
    try:
        r = c.post("/agent-conversations/turn", json=payload)
    except Exception as e:  # transport error: still a failed append, reported as RuntimeError
        raise RuntimeError(f"memory append transport error: {type(e).__name__}: {e}") from e
    if r.status_code != 200:
        raise RuntimeError(f"memory append failed: HTTP {r.status_code} {str(r.text)[:200]}")
    try:
        d = r.json()
    except Exception as e:
        raise RuntimeError(f"memory append returned non-JSON: {type(e).__name__}: {e}") from e
    stored = d.get("stored") if isinstance(d, dict) else None
    if not isinstance(d, dict) or d.get("ok") is not True or type(stored) is not int or stored != 1:
        # strict: JSON true or 1.0 is not an integer stored count
        raise RuntimeError(f"memory append not acknowledged: {str(d)[:200]}")
    return d


def _parse_turn(t: dict) -> dict:
    return {"speaker": t.get("speaker"), "text": t.get("text") or "", "ts": t.get("ts"), "turn_id": t.get("turn_id")}


def read_turns(session_id: str, since: int | None = None, limit: int = 500, client=None) -> dict:
    """Recent turns of one session, oldest first: {"turns": [{speaker,text,ts,turn_id}], "source": "turns"|"list"}.
    Prefers the deployed GET /agent-conversations/turns, paging forward with next_cursor while has_more; falls back to
    POST /list filters only when that route is not deployed (404/405), sorted client-side by ts_unix."""
    c = client or _client()
    params = {"session_id": session_id, "limit": int(limit)}
    try:
        r = c.get("/agent-conversations/turns", params=params)
    except Exception as e:
        raise RuntimeError(f"memory read transport error: {type(e).__name__}: {e}") from e
    if r.status_code == 200:
        out: list[dict] = []
        seen_cursors: set[tuple] = set()
        while True:
            try:
                d = r.json()
            except Exception as e:
                raise RuntimeError(f"memory read returned non-JSON: {type(e).__name__}: {e}") from e
            if not isinstance(d, dict) or not isinstance(d.get("turns"), list):
                raise RuntimeError(f"memory read invalid payload (no turns list): {str(d)[:200]}")
            for t in d["turns"]:
                if not isinstance(t, dict):
                    raise RuntimeError(f"memory read invalid turn row: {str(t)[:120]}")
                ts = t.get("ts")
                if ts is None:
                    raise RuntimeError("memory read turn has no timestamp")
                try:
                    ts_val = int(ts)
                except (TypeError, ValueError, OverflowError) as e:
                    raise RuntimeError(f"memory read invalid turn timestamp {ts!r}") from e
                if since is not None and ts_val <= int(since):
                    continue
                out.append(_parse_turn(t))
            if not d.get("has_more"):
                return {"turns": out[: int(limit)], "source": "turns"}
            cur = d.get("next_cursor")
            if not isinstance(cur, dict):
                raise RuntimeError(f"memory read has_more without a next_cursor object: {str(d)[:200]}")
            a_ts, a_key = cur.get("after_ts"), cur.get("after_key")
            if type(a_ts) is not int or not isinstance(a_key, str) or not a_key:
                raise RuntimeError(f"memory read invalid next_cursor fields: {str(d)[:200]}")
            cursor = (a_ts, a_key)
            if cursor in seen_cursors:
                raise RuntimeError(f"memory read repeated next_cursor: {str(d)[:200]}")
            seen_cursors.add(cursor)
            params = {"session_id": session_id, "limit": int(limit),
                      "after_ts": cur["after_ts"], "after_key": cur["after_key"]}
            try:
                r = c.get("/agent-conversations/turns", params=params)
            except Exception as e:
                raise RuntimeError(f"memory read page transport error: {type(e).__name__}: {e}") from e
            if r.status_code != 200:
                raise RuntimeError(f"memory read page failed: HTTP {r.status_code} {str(r.text)[:200]}")
    if r.status_code in (404, 405):
        try:
            r2 = c.post("/list", json={"collection": "agent_conversations", "filters": {"session_id": session_id},
                                       "limit": max(1, min(int(limit), 500))})
        except Exception as e:
            raise RuntimeError(f"memory read fallback transport error: {type(e).__name__}: {e}") from e
        if r2.status_code != 200:
            raise RuntimeError(f"memory read fallback failed: HTTP {r2.status_code} {str(r2.text)[:200]}")
        try:
            d2 = r2.json()
        except Exception as e:
            raise RuntimeError(f"memory read fallback returned non-JSON: {type(e).__name__}: {e}") from e
        if not isinstance(d2, dict) or not isinstance(d2.get("documents"), list):
            # a malformed 200 must not silently become an empty conversation
            raise RuntimeError(f"memory read fallback invalid payload (no documents list): {str(d2)[:200]}")
        rows = []
        for x in d2["documents"]:
            if not isinstance(x, dict):
                raise RuntimeError(f"memory read fallback invalid document row: {str(x)[:120]}")
            if x.get("schema") != TURN_SCHEMA:
                continue
            raw_ts = x.get("ts_unix") if x.get("ts_unix") is not None else x.get("ts")
            if raw_ts is None or isinstance(raw_ts, bool) or raw_ts == "":
                raise RuntimeError(f"memory read fallback turn has no usable timestamp: {x.get('ts_unix')!r}/{x.get('ts')!r}")
            try:
                ts = int(raw_ts)
            except (TypeError, ValueError, OverflowError) as e:
                raise RuntimeError(f"memory read fallback invalid turn timestamp: {raw_ts!r}") from e
            if since is not None and ts <= int(since):
                continue
            rows.append({"speaker": x.get("id_from") or x.get("sender") or "unknown",
                         "text": x.get("body") or x.get("text") or "", "ts": ts,
                         "turn_id": x.get("message_id") or x.get("turn_id")})
        rows.sort(key=lambda t: (t["ts"], str(t["turn_id"] or "")))
        rows = rows[-int(limit):] if limit else rows
        return {"turns": rows, "source": "list"}
    raise RuntimeError(f"memory read failed: HTTP {r.status_code} {str(r.text)[:200]}")


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Audible conversation turns in memory's agent_conversations.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("append"); a.add_argument("--session-id", required=True); a.add_argument("--speaker", required=True)
    a.add_argument("--text", required=True); a.add_argument("--turn-id", required=True)
    g = sub.add_parser("read"); g.add_argument("--session-id", required=True); g.add_argument("--since", type=int, default=None)
    g.add_argument("--limit", type=int, default=500)
    args = ap.parse_args(argv)
    if args.cmd == "append":
        print(json.dumps(append_turn(args.session_id, args.speaker, args.text, args.turn_id))); return 0
    print(json.dumps(read_turns(args.session_id, since=args.since, limit=args.limit))); return 0


if __name__ == "__main__":
    raise SystemExit(main())
