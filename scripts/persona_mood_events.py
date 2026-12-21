#!/usr/bin/env python3
"""Mood-event producers: turn recorded experiences into persona_memory emotional_event docs.

Memory's strict emotional_event contract (sha ec0ef6fb on :8601):
  _key(optional), persona_id, record_type="emotional_event", synthetic=true,
  event_kind in {thrash, unanswered_ask, disagreement, resolution, teammate_help,
  unmet_expectation}, valence (-1..1), arousal (-1..1), half_life_s (>0), occurred_at,
  retrieval_text; optional project_ref, counterpart_persona_id, occasion_ref,
  expected_from[], source_ref.
/persona/mood computes each driver as value * 0.5 ** (age_s / half_life_s); a
`resolves` edge from a later event to the earlier one cuts the earlier weight to 0.

Producers implemented here (both read local, recorded evidence; no model calls):
  thrash          ~/.local/state/ops-magpie/thrash-events.jsonl (ops-magpie thrash_events.py).
                  Attributed ONLY when the recorded session is exactly a persona name or that
                  persona's known session id (no guessing from unrelated sessions).
  unanswered-ask  ~/.pi/agent/intercom/pending-asks/*.json (pi-intercom broker records:
                  asker{t sessionId,name}, target{...}, createdAt, expiresAt, question).
                  Emitted for the ASKING persona once the ask is past its timeout, with the
                  silent peer as counterpart_persona_id when the target is the other persona.

Not emitted here: unmet_expectation needs occasion_ref + expected_from[] from a persona
profile; no persona_profile collection exists on :8601 yet, so there is no data to read.
disagreement / resolution / teammate_help are emitted by whoever observed the exchange via
`emit` (one explicit event, same schema).

Dedupe: source_ref is stable per underlying record; an event whose source_ref already
exists for the persona is skipped. Fail closed: a daemon refusal is printed and exits 1.

Run:  .venv/bin/python -I scripts/persona_mood_events.py run --json
      .venv/bin/python -I scripts/persona_mood_events.py thrash --hours 24 --dry-run
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sys
import time

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import persona_memory as pm  # noqa: E402

MEMORY_URL = os.environ.get("CHATTERBOX_MEMORY_URL", "http://127.0.0.1:8601")
THRASH_STORE = pathlib.Path.home() / ".local/state/ops-magpie/thrash-events.jsonl"
PENDING_ASKS = pathlib.Path.home() / ".pi/agent/intercom/pending-asks"
ASK_TIMEOUT_S = int(os.environ.get("CHATTERBOX_ASK_TIMEOUT_S", "600"))  # pi-intercom ask default 10 min
# The broker keeps a pending-ask record only while now < createdAt + timeout (pruneAskEdges
# deletes it at expiry), so the producer must emit BEFORE expiry: an ask still pending after
# this many seconds is the "emotionally unanswered" signal. Poll interval must be < timeout -
# threshold (the scheduler job polls every 5 min; threshold 300 s gives a 5 min window).
UNANSWERED_THRESHOLD_S = int(os.environ.get("CHATTERBOX_UNANSWERED_ASK_S", "300"))
# persona -> the pi-intercom session ids known to belong to it (beyond its own name)
PERSONA_SESSION_IDS = {
    "alex": {"01a1c620"},
    "jordan": {"01a1c622"},
}
# Event shape tuning (drives /persona/mood): thrash -> low mood (negative valence, low arousal);
# unanswered_ask -> irritated (negative valence, higher arousal). half_life_s in seconds.
EVENT_TUNING = {
    "thrash": {"valence": -0.55, "arousal": -0.25, "half_life_s": 28800},         # 8 h -> depressed
    "unanswered_ask": {"valence": -0.45, "arousal": 0.40, "half_life_s": 14400},  # 4 h -> irritated
    "unmet_expectation": {"valence": -0.40, "arousal": -0.20, "half_life_s": 172800},  # 48 h -> neglected
}


class ThrashRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")
    ts: str
    session: str
    task: str
    thrashed_on: list[str] = Field(default_factory=list)
    fixed_by: str = ""
    required_model: str | None = None


class PendingAsk(BaseModel):
    model_config = ConfigDict(extra="ignore")
    askId: str
    messageId: str
    asker: dict
    target: dict
    question: str = ""
    createdAt: int
    expiresAt: int


class PersonaRef(BaseModel):
    model_config = ConfigDict(extra="ignore")
    sessionId: str
    name: str | None = None


class EmotionalEvent(BaseModel):
    """Exact strict emotional_event document (extra=forbid on the daemon side)."""

    model_config = ConfigDict(extra="forbid")
    persona_id: str
    record_type: str = "emotional_event"
    synthetic: bool = True
    event_kind: str
    valence: float
    arousal: float
    half_life_s: float
    occurred_at: str
    retrieval_text: str
    source_ref: str
    project_ref: str | None = None
    counterpart_persona_id: str | None = None


def _client() -> httpx.Client:
    return httpx.Client(base_url=MEMORY_URL, timeout=httpx.Timeout(25.0, connect=3.0))


def _iso(epoch_ms: int | float) -> str:
    return dt.datetime.fromtimestamp(float(epoch_ms) / 1000.0, tz=dt.timezone.utc).isoformat()


def _persona_for_session(session: str) -> str | None:
    s = str(session or "").strip().lower()
    for persona in ("alex", "jordan"):
        if s == persona or s == pm.PERSONA_ID[persona].lower() or s in PERSONA_SESSION_IDS.get(persona, set()):
            return persona
    return None


def _persona_for_name(name: str | None, session_id: str | None) -> str | None:
    for persona in ("alex", "jordan"):
        if (name or "").strip().lower() == persona:
            return persona
        if session_id and session_id in PERSONA_SESSION_IDS.get(persona, set()):
            return persona
    return None


def existing_source_refs(c: httpx.Client, persona_id: str) -> set[str]:
    status, body = _post(c, "/list", {"collection": "persona_memory",
                                      "filters": {"persona_id": persona_id, "record_type": "emotional_event"},
                                      "limit": 200}, "list emotional_event")
    if status != 200:
        raise RuntimeError(f"list emotional_event failed: HTTP {status} {str(body)[:200]}")
    return {str(d.get("source_ref")) for d in body.get("documents") or [] if d.get("source_ref")}


def _post(c: httpx.Client, path: str, payload: dict, what: str) -> tuple[int, dict]:
    r = c.post(path, json=payload)
    try:
        body = r.json()
    except Exception:  # noqa: BLE001
        body = {"text": r.text[:300]}
    return r.status_code, body if isinstance(body, dict) else {"value": body}


def _store(c: httpx.Client, event: EmotionalEvent, dry_run: bool) -> dict:
    if dry_run:
        return {"stored": False, "dry_run": True, "doc": event.model_dump(exclude_none=True)}
    status, body = _post(c, "/store", {"collection": "persona_memory",
                                       "document": event.model_dump(exclude_none=True)}, "store emotional_event")
    if status != 200 or body.get("stored") is not True:
        raise RuntimeError(f"emotional_event store refused: HTTP {status} {str(body)[:300]}")
    return {"stored": True, "record_id": body.get("_key"), "persona_id": event.persona_id,
            "event_kind": event.event_kind, "source_ref": event.source_ref}


def thrash_events(hours: int | None, now_ms: float) -> list[tuple[str, ThrashRecord, str]]:
    """(persona, record, source_ref) for thrash records attributable to a persona."""
    if not THRASH_STORE.is_file():
        return []
    out = []
    cutoff = None if hours is None else now_ms / 1000.0 - hours * 3600
    for line in THRASH_STORE.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = ThrashRecord.model_validate_json(line)
        except ValidationError:
            continue
        try:
            ts = dt.datetime.fromisoformat(rec.ts.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if cutoff is not None and ts < cutoff:
            continue
        persona = _persona_for_session(rec.session)
        if not persona:
            continue
        out.append((persona, rec, f"thrash-event:{rec.ts}:{rec.session}"))
    return out


def pending_ask_events(now_ms: float) -> list[tuple[str, PendingAsk, str]]:
    """(asker_persona, record, source_ref) for open asks by a persona that are past timeout."""
    if not PENDING_ASKS.is_dir():
        return []
    out = []
    for f in sorted(PENDING_ASKS.glob("*.json")):
        try:
            rec = PendingAsk.model_validate_json(f.read_text())
        except ValidationError:
            continue
        asker = PersonaRef.model_validate(rec.asker)
        persona = _persona_for_name(asker.name, asker.sessionId)
        if not persona:
            continue
        if now_ms < rec.createdAt + UNANSWERED_THRESHOLD_S * 1000:
            continue
        out.append((persona, rec, f"intercom-ask:{rec.messageId}"))
    return out


def build_thrash_event(persona: str, rec: ThrashRecord, source_ref: str) -> EmotionalEvent:
    t = EVENT_TUNING["thrash"]
    text = (f"Thrash on '{rec.task}' (session {rec.session}): repeated the same failed approach; "
            f"thrashed on {', '.join(rec.thrashed_on) or 'unknown'}; fixed by {rec.fixed_by or 'unknown'}.")
    return EmotionalEvent(persona_id=pm.PERSONA_ID[persona], event_kind="thrash",
                          valence=t["valence"], arousal=t["arousal"], half_life_s=t["half_life_s"],
                          occurred_at=rec.ts, retrieval_text=text, source_ref=source_ref,
                          project_ref=rec.session or None)


def build_unanswered_event(persona: str, rec: PendingAsk, source_ref: str) -> EmotionalEvent:
    t = EVENT_TUNING["unanswered_ask"]
    target = PersonaRef.model_validate(rec.target)
    other = _persona_for_name(target.name, target.sessionId)
    counterpart = pm.PERSONA_ID[other] if other and other != persona else None
    q = " ".join((rec.question or "").split())[:160]
    age_s = int((time.time() * 1000 - rec.createdAt) / 1000)
    text = (f"Asked {target.name or target.sessionId} and got no answer after "
            f"{age_s} s (ask timeout {int((rec.expiresAt - rec.createdAt) / 1000)} s): {q}")
    return EmotionalEvent(persona_id=pm.PERSONA_ID[persona], event_kind="unanswered_ask",
                          valence=t["valence"], arousal=t["arousal"], half_life_s=t["half_life_s"],
                          occurred_at=_iso(rec.createdAt), retrieval_text=text,
                          source_ref=source_ref, counterpart_persona_id=counterpart)


def run(thrash_hours: int | None, dry_run: bool, client: httpx.Client | None = None) -> dict:
    c = client or _client()
    now_ms = time.time() * 1000
    known: dict[str, set[str]] = {}
    stored, skipped, refused = [], 0, []
    for persona, rec, source_ref in thrash_events(thrash_hours, now_ms):
        pid = pm.PERSONA_ID[persona]
        known.setdefault(pid, existing_source_refs(c, pid))
        if source_ref in known[pid]:
            skipped += 1
            continue
        ev = build_thrash_event(persona, rec, source_ref)
        try:
            stored.append(_store(c, ev, dry_run))
            known[pid].add(source_ref)
        except Exception as e:  # noqa: BLE001
            refused.append({"persona": persona, "source_ref": source_ref, "error": str(e)[:300]})
    for persona, rec, source_ref in pending_ask_events(now_ms):
        pid = pm.PERSONA_ID[persona]
        known.setdefault(pid, existing_source_refs(c, pid))
        if source_ref in known[pid]:
            skipped += 1
            continue
        ev = build_unanswered_event(persona, rec, source_ref)
        try:
            stored.append(_store(c, ev, dry_run))
            known[pid].add(source_ref)
        except Exception as e:  # noqa: BLE001
            refused.append({"persona": persona, "source_ref": source_ref, "error": str(e)[:300]})
    return {"stored": stored, "skipped_existing": skipped, "refused": refused,
            "thrash_hours": thrash_hours, "dry_run": dry_run}


def emit(persona: str, event_kind: str, retrieval_text: str, source_ref: str,
         valence: float | None = None, arousal: float | None = None,
         half_life_s: float | None = None, counterpart: str | None = None,
         project_ref: str | None = None, occurred_at: str | None = None,
         occasion_ref: str | None = None, expected_from: list[str] | None = None,
         dry_run: bool = False, client: httpx.Client | None = None) -> dict:
    """Store one explicit emotional_event (disagreement, resolution, teammate_help, unmet_expectation)."""
    if persona not in pm.PERSONA_ID:
        raise RuntimeError(f"unknown persona {persona!r}")
    if event_kind not in ("thrash", "unanswered_ask", "disagreement", "resolution",
                          "teammate_help", "unmet_expectation"):
        raise RuntimeError(f"event_kind must be one of the 6 agreed kinds, got {event_kind!r}")
    t = EVENT_TUNING.get(event_kind, {"valence": -0.3, "arousal": 0.0, "half_life_s": 14400})
    doc = {
        "persona_id": pm.PERSONA_ID[persona],
        "record_type": "emotional_event",
        "synthetic": True,
        "event_kind": event_kind,
        "valence": float(valence if valence is not None else t["valence"]),
        "arousal": float(arousal if arousal is not None else t["arousal"]),
        "half_life_s": float(half_life_s if half_life_s is not None else t["half_life_s"]),
        "occurred_at": occurred_at or dt.datetime.now(dt.timezone.utc).isoformat(),
        "retrieval_text": retrieval_text,
        "source_ref": source_ref,
    }
    if counterpart:
        doc["counterpart_persona_id"] = pm.PERSONA_ID.get(counterpart, counterpart)
    if project_ref:
        doc["project_ref"] = project_ref
    if event_kind == "unmet_expectation":
        if not occasion_ref or not expected_from:
            raise RuntimeError("unmet_expectation requires --occasion-ref and --expected-from (comma list)")
        doc["occasion_ref"] = occasion_ref
        doc["expected_from"] = expected_from
    c = client or _client()
    known = existing_source_refs(c, doc["persona_id"])
    if source_ref in known:
        return {"stored": False, "skipped_existing": True, "source_ref": source_ref}
    status, body = _post(c, "/store", {"collection": "persona_memory", "document": doc},
                         "store emotional_event")
    if status != 200 or body.get("stored") is not True:
        raise RuntimeError(f"emotional_event store refused: HTTP {status} {str(body)[:300]}")
    return {"stored": True, "record_id": body.get("_key"), "event_kind": event_kind,
            "persona_id": doc["persona_id"], "source_ref": source_ref}


def resolve(persona: str, earlier_key: str, reason: str, source_ref: str,
            dry_run: bool = False, client: httpx.Client | None = None) -> dict:
    """Emit a resolution event for `persona` and add the `resolves` edge later -> earlier.

    Memory's contract: the `resolves` edge from the later event to the earlier event is what cuts
    the earlier driver's weight to 0 (observed: weight 0.89 -> 0.0, resolved=true).
    """
    import persona_graph as pg
    c = client or _client()
    doc = {
        "persona_id": pm.PERSONA_ID[persona],
        "record_type": "emotional_event",
        "synthetic": True,
        "event_kind": "resolution",
        "valence": 0.35, "arousal": -0.1, "half_life_s": 28800.0,
        "occurred_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "retrieval_text": f"Resolved the earlier event {earlier_key}: {reason}",
        "source_ref": source_ref,
    }
    if dry_run:
        return {"dry_run": True, "doc": doc, "edge": [f"persona_memory/<resolution>", "resolves",
                                                     f"persona_memory/{earlier_key}"]}
    known = existing_source_refs(c, doc["persona_id"])
    if source_ref in known:
        return {"stored": False, "skipped_existing": True, "source_ref": source_ref}
    status, body = _post(c, "/store", {"collection": "persona_memory", "document": doc}, "store resolution")
    if status != 200 or body.get("stored") is not True:
        raise RuntimeError(f"resolution store refused: HTTP {status} {str(body)[:300]}")
    new_key = body.get("_key")
    edge = pg.link_nodes(f"persona_memory/{new_key}", f"persona_memory/{earlier_key}", "resolves",
                         weight=1.0, rationale=reason, persona=persona,
                         key=pg._slug(f"persona_memory-{new_key}-resolves-{earlier_key}"), client=c)
    return {"stored": True, "record_id": new_key, "event_kind": "resolution", "edge": edge}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mood-event producers -> persona_memory emotional_event.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the thrash + unanswered_ask producers")
    r.add_argument("--thrash-hours", type=int, default=24)
    r.add_argument("--dry-run", action="store_true"); r.add_argument("--json", action="store_true")
    t = sub.add_parser("thrash", help="thrash producer only")
    t.add_argument("--hours", type=int, default=24)
    t.add_argument("--dry-run", action="store_true"); t.add_argument("--json", action="store_true")
    a = sub.add_parser("unanswered-ask", help="pending-ask producer only")
    a.add_argument("--dry-run", action="store_true"); a.add_argument("--json", action="store_true")
    e = sub.add_parser("emit", help="explicit single event (disagreement/resolution/teammate_help/unmet_expectation)")
    e.add_argument("--persona", required=True); e.add_argument("--event-kind", required=True)
    e.add_argument("--text", required=True); e.add_argument("--source-ref", required=True)
    e.add_argument("--valence", type=float); e.add_argument("--arousal", type=float)
    e.add_argument("--half-life-s", type=float); e.add_argument("--counterpart")
    e.add_argument("--project-ref"); e.add_argument("--occurred-at")
    e.add_argument("--occasion-ref"); e.add_argument("--expected-from", default="")
    e.add_argument("--dry-run", action="store_true"); e.add_argument("--json", action="store_true")
    rv = sub.add_parser("resolve", help="emit a resolution event and the resolves edge to an earlier event key")
    rv.add_argument("--persona", required=True); rv.add_argument("--earlier-key", required=True)
    rv.add_argument("--reason", required=True); rv.add_argument("--source-ref", required=True)
    rv.add_argument("--dry-run", action="store_true"); rv.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        c = _client()
        if args.cmd == "run":
            out = run(args.thrash_hours, args.dry_run, client=c)
        elif args.cmd == "thrash":
            now_ms = time.time() * 1000
            items = thrash_events(args.hours, now_ms)
            out = {"candidates": len(items), "events": [
                (_store(c, build_thrash_event(p, rec, ref), args.dry_run) if True else None)
                for p, rec, ref in items]}
        elif args.cmd == "unanswered-ask":
            out = {"candidates": len(pending_ask_events(time.time() * 1000))}
        elif args.cmd == "resolve":
            out = resolve(args.persona, args.earlier_key, args.reason, args.source_ref,
                          dry_run=args.dry_run, client=c)
        else:
            out = emit(args.persona, args.event_kind, args.text, args.source_ref,
                       valence=args.valence, arousal=args.arousal, half_life_s=args.half_life_s,
                       counterpart=args.counterpart, project_ref=args.project_ref,
                       occurred_at=args.occurred_at, occasion_ref=args.occasion_ref,
                       expected_from=[x.strip() for x in args.expected_from.split(",") if x.strip()],
                       dry_run=args.dry_run, client=c)
        print(json.dumps(out, indent=2) if args.json else json.dumps(out)[:600])
        if isinstance(out, dict) and out.get("refused"):
            print(f"error: {len(out['refused'])} emotional_event store(s) refused; see the JSON above",
                  file=sys.stderr)
            return 1
        return 0
    except Exception as e:  # noqa: BLE001  surface refusal plainly, exit nonzero
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
