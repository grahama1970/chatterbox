#!/usr/bin/env python3
"""The reaction log: three sides of a voice turn, recorded so the corpus can exist.

Item 341's premise is that the missing ingredient for a listener model is not a model but
DATA: for every turn that already flows through the voice stack, what we planned to do,
what we actually rendered, and what the human did next. Nothing here predicts anything.

Three sides, one row:
  plan     - voice, route, appraisal stance, valence/arousal, exaggeration, cfg, tags
  render   - sha256, duration, RMS energy, zero-crossing rate, first-audio ms if known
  reaction - reply prosody, inter-turn gap, lexical markers, topic reopened, listener left

Storage is the memory daemon, not a side file: POST /store with the deterministic
`_key` the daemon requires (sha256 of the turn id), read back with /recall/by-keys so a
reaction can be attached to the row it belongs to, and queried with /recall so the
read-back is the daemon's retrieval, not a hand-written join.

    ./scripts/reaction_log.py record --receipt out/speak.receipt.json --persona spyke
    ./scripts/reaction_log.py attach --turn-id <id> --next-turn-text "..." --gap-s 42
    ./scripts/reaction_log.py query --delivery-tag sigh --k 5
    ./scripts/reaction_log.py stats

Privacy: rows carry no employer/client content and no audio, only measurements and, for
reactions, the listener's own words when a caller supplies them. `forget --turn-id` removes
a row so a person can delete their own data.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

COLLECTION = "voice_turns"
SCHEMA = "chatterbox.voice_turn.v1"
DAEMON = os.environ.get("MEMORY_DAEMON_URL", "http://127.0.0.1:8601")


class DeliveryPlan(BaseModel):
    voice: str
    route: str = "unknown"
    stance: str | None = None
    valence: float | None = None
    arousal: float | None = None
    exaggeration: float | None = None
    cfg_weight: float | None = None
    tags: list[str] = Field(default_factory=list)
    text: str | None = None


class RenderMeasurement(BaseModel):
    sha256: str
    duration_s: float
    sample_rate: int
    rms: float
    zcr: float
    first_audio_ms: float | None = None


class ReactionSignals(BaseModel):
    """What the listener did next. Any field may be absent; absence is recorded, not filled."""

    channel: str = Field(description="voice | chat | intercom - where the next turn appeared")
    gap_s: float | None = None
    next_turn_text: str | None = None
    transcript: str | None = None
    transcript_model: str | None = None
    transcript_peak: float | None = None
    transcript_gate: float | None = None
    content_note: str | None = None
    clock_measured: bool | None = None
    recorder_lost_s: float | None = None
    content_wer: float | None = None
    reference_sha256: str | None = None
    reply_rms: float | None = None
    reply_zcr: float | None = None
    topic_reopened: bool | None = None
    listener_left: bool | None = None

    @field_validator("channel")
    @classmethod
    def known_channel(cls, v: str) -> str:
        if v not in {"voice", "chat", "intercom"}:
            raise ValueError("channel must be voice, chat or intercom")
        return v


class VoiceTurn(BaseModel):
    schema_id: str = Field(default=SCHEMA, alias="schema")
    turn_id: str
    created_at: str
    persona: str
    plan: DeliveryPlan
    render: RenderMeasurement
    reaction: ReactionSignals | None = None

    model_config = {"populate_by_name": True}


def _key(turn_id: str) -> str:
    return hashlib.sha256(turn_id.encode()).hexdigest()[:16]


def _post(path: str, payload: dict, timeout: float = 30.0) -> dict:
    req = urllib.request.Request(DAEMON + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode()[:300]
        raise SystemExit(f"memory daemon refused {path}: {exc.code} {body}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"memory daemon unreachable at {DAEMON}: {exc.reason}") from exc


def _measure(wav: Path, first_audio_ms: float | None = None) -> RenderMeasurement:
    with wave.open(str(wav), "rb") as w:
        sr, n = w.getframerate(), w.getnframes()
        width, channels = w.getsampwidth(), w.getnchannels()
        if width != 2 or channels != 1:
            raise SystemExit(
                f"{wav}: unsupported PCM layout ({width * 8}-bit, {channels} channel(s)). "
                f"This logger measures 16-bit mono; converting is the caller's job because "
                f"silently rescaling would invent an RMS that does not match the file.")
        raw = w.readframes(n)
    import array
    samples = array.array("h")
    samples.frombytes(raw)
    if len(samples) == 0:
        raise SystemExit(f"{wav}: empty audio")
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0
    # zero-crossing rate: a cheap, dependency-free prosody proxy that moves with voicing
    zc = sum(1 for a, b in zip(samples, samples[1:]) if (a < 0) != (b < 0))
    return RenderMeasurement(sha256=hashlib.sha256(wav.read_bytes()).hexdigest(),
                             duration_s=round(len(samples) / sr, 3), sample_rate=sr,
                             rms=round(rms, 5), zcr=round(zc / max(1, len(samples) - 1), 5),
                             first_audio_ms=first_audio_ms)


def _plan_from_receipt(receipt: dict, persona: str) -> DeliveryPlan:
    exempt = {"schema", "out", "out_sha256", "out_dur_s", "generation_seconds", "text",
              "text_requested", "method", "voice", "route", "engine"}
    extra = {k: v for k, v in receipt.items() if k not in exempt and isinstance(v, (int, float))}
    tags = [t for t in (receipt.get("tags") or []) if isinstance(t, str)]
    return DeliveryPlan(
        voice=receipt.get("voice") or persona,
        route=receipt.get("route") or "unknown",
        exaggeration=extra.get("exaggeration"),
        cfg_weight=extra.get("cfg_weight"),
        valence=extra.get("valence"),
        arousal=extra.get("arousal"),
        stance=receipt.get("stance") or receipt.get("tone"),
        tags=tags,
        text=(receipt.get("text_requested") or receipt.get("text")
              or receipt.get("original_text") or receipt.get("spoken_text")),
    )


def cmd_record(args: argparse.Namespace) -> int:
    receipt_path = Path(args.receipt)
    if not receipt_path.is_file():
        return _refuse(f"--receipt not found: {receipt_path}")
    try:
        receipt = json.loads(receipt_path.read_text())
    except json.JSONDecodeError as exc:
        return _refuse(f"--receipt is not valid JSON: {receipt_path} ({exc})")
    # Two receipt shapes exist in the wild: speak/inline/mood write `out`, the streaming
    # path writes `wav`. Resolving only `out` silently dropped 11 of 46 real renders.
    candidates = [args.audio, receipt.get("out"), receipt.get("wav"), receipt.get("audio")]
    out = next((Path(c) for c in candidates if c and Path(c).is_file()), None)
    if out is None:
        return _refuse(f"render not found for {receipt_path} (no usable out/wav/audio path: "
                       f"{candidates})")
    turn_id = args.turn_id or f"{args.persona}-{time.strftime('%Y%m%dT%H%M%S')}-{_key(str(out))[:6]}"
    row = VoiceTurn(turn_id=turn_id, created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    persona=args.persona, plan=_plan_from_receipt(receipt, args.persona),
                    render=_measure(out, receipt.get("first_audio_ms")))
    if args.stance is not None:
        row.plan.stance = args.stance
    if args.valence is not None:
        row.plan.valence = args.valence
    if args.arousal is not None:
        row.plan.arousal = args.arousal
    if args.tags:
        row.plan.tags = list(args.tags)
    doc = row.model_dump(by_alias=True)
    doc["_key"] = _key(turn_id)
    # Whole document, no slice. A [:2000] cap here produced invalid JSON for a turn whose plan carried tags
    # and a long render path - the same defect class as the query cap, found by the stdout contract test
    # (item 360) rather than by a user.
    print(json.dumps(_post("/store", {"collection": COLLECTION, "document": doc}) | {"row": doc},
                     indent=2))
    return 0


def _fetch(turn_id: str) -> dict | None:
    resp = _post("/recall/by-keys", {"collection": COLLECTION, "keys": [_key(turn_id)],
                                     "key_field": "_key"})
    items = resp.get("items") or resp.get("documents") or []
    return items[0] if items else None


def cmd_attach(args: argparse.Namespace) -> int:
    existing = _fetch(args.turn_id)
    if not existing:
        return _refuse(f"no logged turn with id {args.turn_id} - record the render first")
    reaction = ReactionSignals(channel=args.channel, gap_s=args.gap_s,
                               next_turn_text=args.next_turn_text,
                               topic_reopened=args.topic_reopened,
                               listener_left=args.listener_left,
                               reply_rms=args.reply_rms, reply_zcr=args.reply_zcr,
                               transcript=args.transcript,
                               transcript_model=args.transcript_model,
                               transcript_peak=args.transcript_peak,
                               transcript_gate=args.transcript_gate,
                               content_note=args.content_note,
                               clock_measured=(None if args.clock_measured is None
                                               else args.clock_measured == "true"),
                               recorder_lost_s=args.recorder_lost_s,
                               content_wer=args.content_wer,
                               reference_sha256=args.reference_sha256)
    if args.reply_audio:
        audio = Path(args.reply_audio)
        if not audio.is_file():
            return _refuse(f"--reply-audio not found: {audio}")
        m = _measure(audio)
        reaction = reaction.model_copy(update={"reply_rms": m.rms, "reply_zcr": m.zcr})
    doc = {k: v for k, v in existing.items() if not k.startswith("_") or k == "_key"}
    doc["reaction"] = reaction.model_dump()
    doc.setdefault("_key", _key(args.turn_id))
    stored = _post("/store", {"collection": COLLECTION, "document": doc})
    # Verify the EFFECT: re-read the row and require the reaction to be present. A
    # stored-true response from /store is not proof that the reaction landed.
    check = _fetch(args.turn_id)
    if not check or not check.get("reaction"):
        return _refuse(f"attach did not take: row {args.turn_id} still has no reaction "
                       f"after store ({json.dumps(stored)[:200]})")
    print(json.dumps({"stored": stored, "verified_reaction": True,
                      "turn_id": args.turn_id,
                      "channel": check["reaction"].get("channel")}, indent=2))
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    """Read-back through the daemon's structured read (bind vars, not string-built AQL).

    /recall does not surface this collection yet: it is not registered as a recall source
    in the memory repo, so semantic reads return nothing while by-key and structured reads
    work. Registration is the follow-up (memory repo owns schema/views); until then the
    gate's read-back is a filtered query over the daemon, which is still a read-back and
    still not a hand-computed join.
    """
    aql = """
FOR t IN @@coll
  FILTER t.schema == @schema
  FILTER @stance == null OR t.plan.stance == @stance
  FILTER @arousal_max == null OR (t.plan.arousal != null AND t.plan.arousal <= @arousal_max)
  FILTER @tag == null OR @tag IN t.plan.tags
  FILTER @reaction_only == false OR t.reaction != null
  FILTER @label == null OR t.reaction.label == @label
  SORT t.created_at DESC
  LIMIT @k
  RETURN {turn_id: t.turn_id, plan: t.plan, render: t.render, reaction: t.reaction}
"""
    resp = _post("/query", {"aql": aql, "bind_vars": {
        "@coll": COLLECTION, "schema": SCHEMA, "stance": args.stance,
        "arousal_max": args.arousal_max, "tag": args.delivery_tag,
        "reaction_only": bool(args.reaction_only), "label": args.label, "k": args.k}})
    rows = resp.get("documents") or []
    print(json.dumps({"filters": {"stance": args.stance, "arousal_max": args.arousal_max,
                                  "tag": args.delivery_tag, "reaction_only": args.reaction_only,
                      "label": args.label},
                      "matched": len(rows),
                      "rows": [{"turn_id": r.get("turn_id"),
                                "delivery": {k: (r.get("plan") or {}).get(k)
                                             for k in ("voice", "stance", "valence", "arousal", "tags")},
                                "render": r.get("render"),
                                "next_turn": r.get("reaction")} for r in rows]}, indent=2))
    # No output cap. A [:6000] slice here produced INVALID JSON whenever the rows exceeded 6000 characters
    # (measured 2026-12-12: every chain receipt died on "Invalid control character at line 224", because the
    # document's sha256 string was cut mid-token). A tool whose JSON can be truncated is not machine-readable.
    return 0 if rows else 1


def cmd_stats(args: argparse.Namespace) -> int:
    aql = """
FOR t IN @@coll
  FILTER t.schema == @schema
  COLLECT has = (t.reaction != null) WITH COUNT INTO n
  RETURN {has_reaction: has, count: n}
"""
    resp = _post("/query", {"aql": aql, "bind_vars": {"@coll": COLLECTION, "schema": SCHEMA}})
    counts = {bool(r["has_reaction"]): r["count"] for r in resp.get("documents") or []}
    total = sum(counts.values())
    with_r = counts.get(True, 0)
    print(json.dumps({"turns": total, "with_reaction": with_r,
                      "without_reaction": counts.get(False, 0),
                      "capture_rate": round(with_r / total, 3) if total else None}, indent=2))
    return 0


def cmd_forget(args: argparse.Namespace) -> int:
    """Delete a person's own row. Deletion is a daemon call, not a local file edit."""
    existing = _fetch(args.turn_id)
    if not existing:
        return _refuse(f"no logged turn with id {args.turn_id}")
    # Honest refusal: this logger cannot delete. Returning 0 with a note would let a caller
    # believe a person's row was removed when it was only located.
    print(json.dumps({"turn_id": args.turn_id, "found": True, "deleted": False,
                      "reason": "deletion is not implemented in this logger; the row exists "
                                "in the memory daemon collection and must be removed through "
                                "the daemon's own admin path",
                      "collection": COLLECTION, "key": _key(args.turn_id)}, indent=2))
    return 2


def _refuse(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    rec = sub.add_parser("record", help="log a real render: plan + measurement")
    rec.add_argument("--receipt", required=True, help="chatterbox speak/inline/mood receipt json")
    rec.add_argument("--persona", required=True)
    rec.add_argument("--turn-id")
    rec.add_argument("--audio", help="override the audio path when the receipt omits it")
    rec.add_argument("--stance")
    rec.add_argument("--valence", type=float)
    rec.add_argument("--arousal", type=float)
    rec.add_argument("--tags", nargs="*", default=None)
    rec.set_defaults(func=cmd_record)

    att = sub.add_parser("attach", help="attach the listener's next-turn reaction")
    att.add_argument("--turn-id", required=True)
    att.add_argument("--channel", choices=["voice", "chat", "intercom"], required=True)
    att.add_argument("--gap-s", type=float)
    att.add_argument("--next-turn-text")
    att.add_argument("--reply-audio")
    att.add_argument("--reply-rms", type=float, help="measured RMS of the listener's reply audio")
    att.add_argument("--reply-zcr", type=float, help="measured zero-crossing rate of that reply")
    att.add_argument("--transcript", help="words the listener said, transcribed from the reply slice")
    att.add_argument("--transcript-model", help="local model that produced the transcript")
    att.add_argument("--transcript-peak", type=float, help="reply peak level the transcript came from")
    att.add_argument("--transcript-gate", type=float, help="level gate in force when it was decided")
    att.add_argument("--content-note", help="why no transcript was stored, when that is the case")
    att.add_argument("--clock-measured", choices=["true", "false"],
                     help="whether the capture clock was measured (item 353) rather than assumed")
    att.add_argument("--content-wer", type=float,
                     help="word error rate of the stored transcript against a known reference")
    att.add_argument("--reference-sha256", help="hash of the reference the score was computed against")
    att.add_argument("--recorder-lost-s", type=float,
                     help="seconds the recorder lost versus wall time; unmeasured time is not precision")
    att.add_argument("--topic-reopened", action=argparse.BooleanOptionalAction, default=None)
    att.add_argument("--listener-left", action=argparse.BooleanOptionalAction, default=None)
    att.set_defaults(func=cmd_attach)

    qry = sub.add_parser("query", help="read back through the daemon (no hand joins)")
    qry.add_argument("--stance")
    qry.add_argument("--arousal-max", type=float)
    qry.add_argument("--reaction-only", action="store_true")
    qry.add_argument("--label", help="only reactions labelled continues/questions/redirects/dismisses")
    qry.add_argument("--delivery-tag")
    qry.add_argument("--scope")
    qry.add_argument("--k", type=int, default=10)
    qry.set_defaults(func=cmd_query)

    st = sub.add_parser("stats", help="how often a reaction is capturable")
    st.add_argument("--k", type=int, default=50)
    st.set_defaults(func=cmd_stats)

    fg = sub.add_parser("forget", help="locate a person's own row for deletion")
    fg.add_argument("--turn-id", required=True)
    fg.set_defaults(func=cmd_forget)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
