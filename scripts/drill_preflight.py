#!/usr/bin/env python3
"""Pre-flight the microphone BEFORE asking a human to speak (item 393).

The drill is the lane's only route to its goal (one human voice), so the run it spends is the scarce resource. Item 392
made a dead input honest after the attempt; this makes it cheap to discover before the attempt.

It must NOT open a second capture stream: the watcher unit already holds the microphone, and a second parec gets
near-silence (measured on this rig). So the pre-flight reads the loudest frame of the unit's OWN most recent capture and
compares it with the bar the reply has to clear.

Exit codes: 0 = room is live (print the headroom), 6 = input is dead (do not ask the human to speak), 4 = no prior
capture to judge (proceed, but say so rather than implying the rig was verified).

    python3 scripts/drill_preflight.py --log <play-watch.jsonl> [--bar 0.003]
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import pathlib
import struct
import sys
import wave

# Item 394: how old a capture may be and still describe THIS moment. The watcher captures only around playbacks, so a
# fresh capture before a run is the exception, not the rule - STALE is therefore the normal pre-run state, and it must
# never be dressed up as "the rig is live".
FRESH_S = 900.0

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reaction_capture as rc  # noqa: E402


def newest_capture(rows: list[dict]) -> dict | None:
    """The most recent row that names a capture which still exists on disk."""
    for row in reversed(rows):
        cap = row.get("capture")
        if cap and pathlib.Path(cap).is_file():
            return row
    return None


def frame_levels(path: pathlib.Path) -> list[float]:
    """Per-frame RMS levels, in the same normalized unit reaction_capture._rms uses."""
    with wave.open(str(path)) as w:
        n, sr = w.getnframes(), w.getframerate()
        raw = w.readframes(n)
    frames = struct.unpack("<%dh" % (len(raw) // 2), raw)
    frame = max(1, sr * rc.FRAME_MS // 1000)
    return [math.sqrt(sum(v * v for v in frames[i:i + frame]) / frame) / 32768.0
            for i in range(0, len(frames) - frame, frame)]


def preflight(log: pathlib.Path, bar: float = rc.ABS_FLOOR_RMS) -> dict:
    rows = []
    for line in log.read_text().splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    row = newest_capture(rows)
    if row is None:
        return {"verdict": "NO_PRIOR_CAPTURE", "exit": 4,
                "why": ("no earlier capture with a file on disk, so the microphone cannot be verified before this "
                        "run; the drill proceeds, and this is NOT a statement that the rig works")}
    cap = pathlib.Path(row["capture"])
    levels = frame_levels(cap)
    if not levels:
        return {"verdict": "NO_PRIOR_CAPTURE", "exit": 4,
                "why": f"{cap} holds no full frame, so the microphone cannot be verified"}
    # The capture's LOUDEST frame is the playback itself, so it says nothing about the room (calling it the room level
    # printed a 0x headroom, measured 2026-12-13). The quiet decile is a better proxy, but it is still only an UPPER
    # BOUND on the room when the capture contains playback: a mostly-playback capture's quiet moments are render bleed,
    # not silence (measured: capture-04 reads 0.0042 while a genuinely quiet capture reads 0.00049). So it is labelled
    # as an upper bound and NO headroom ratio is invented from it.
    peak = max(levels)
    ordered = sorted(levels)
    room = ordered[max(0, int(len(ordered) * 0.10))]
    frames = len(levels)
    try:
        age_s = (datetime.datetime.now(datetime.timezone.utc)
                 - datetime.datetime.fromisoformat(str(row.get("at"))).astimezone(datetime.timezone.utc)
                 ).total_seconds()
    except (TypeError, ValueError):
        age_s = None
    dead = peak < rc.DEAD_INPUT_FLOOR_RMS
    stale = (age_s is None) or (age_s > FRESH_S)
    # DEAD outranks STALE: an old capture that measured silence is still evidence the input was not hearing anything,
    # and age cannot round that up (the refute condition forbids silently upgrading to ROOM_LIVE).
    if dead:
        verdict, code = "RIG_FAILURE", 6
    elif stale:
        verdict, code = "STALE", 7
    else:
        verdict, code = "ROOM_LIVE", 0
    out = {"verdict": verdict, "exit": code,
           "age_s": round(age_s, 1) if age_s is not None else None, "fresh_within_s": FRESH_S,
           "capture": str(cap), "row_at": row.get("at"), "capture_age_s": round(age_s, 1) if age_s else None,
           "capture_peak": round(peak, 6), "room_floor": round(room, 6), "frames": frames,
           "bar": bar, "dead_input_bound": rc.DEAD_INPUT_FLOOR_RMS,
           "quiet_decile_is_upper_bound_on_room": True,
           "below_bar": bool(room < bar),
           "why": (f"the microphone is not hearing the room (loudest frame {peak:.6f} under the "
                   f"{rc.DEAD_INPUT_FLOOR_RMS:g} bound): do not spend a human run on this; check the source device, "
                   f"its mute state and its level first"
                   if dead else
                   f"the newest capture is {age_s:.0f}s old (older than the {FRESH_S:.0f}s freshness bound), so this "
                   f"is NOT a check of the microphone now - and that is the normal pre-run state: the watcher captures "
                   f"only around playbacks, so the microphone will be checked by the capture this run produces"
                   if stale else
                   f"the capture's quiet decile is {room:.6f} against a bar of {bar:.5f}; that decile is an UPPER "
                   f"BOUND on the room when this capture contains playback, so it is not a measurement of the quiet "
                   f"room and no headroom claim is made from it")}
    return out


REFUSAL_CLASS = "drill_refused_rig"


def write_refusal(log: pathlib.Path, out: dict) -> dict | None:
    """Item 395: a refused run must leave a trace, or tomorrow's receipt cannot tell "the rig refused" from "nobody
    ran the drill". attempt is null so the row can never be mistaken for a capture, and the report excludes it from
    every rate (a trace that shifts the numbers it explains is worse than silence)."""
    if out.get("verdict") != "RIG_FAILURE":
        return None
    row = {"schema": "chatterbox.play_watch.v1", "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "attempt": None, "playbacks_in_session": None,
           "reply_classification": REFUSAL_CLASS, "refusal_code": "input_dead_or_muted",
           "preflight_verdict": out["verdict"], "capture_peak": out.get("capture_peak"),
           "capture_inspected": out.get("capture"), "capture_age_s": out.get("age_s"),
           "dead_input_bound": rc.DEAD_INPUT_FLOOR_RMS, "bar": out.get("bar"),
           "reason": out.get("why")}
    with log.open("a") as fh:
        fh.write(json.dumps(row) + "\n")
    return row


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--log", required=True, type=pathlib.Path)
    ap.add_argument("--bar", type=float, default=rc.ABS_FLOOR_RMS,
                    help="the bar a reply must clear (default: the absolute floor this rig decides on)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-trace", action="store_true",
                    help="do not append the refusal row (item 395) - for probes that must not write the log")
    args = ap.parse_args(argv)
    if not args.log.exists():
        raise SystemExit(f"no log at {args.log}")
    out = preflight(args.log, args.bar)
    if not args.no_trace and out["verdict"] == "RIG_FAILURE":
        row = write_refusal(args.log, out)
        if row:
            print(f"  trace: appended a {REFUSAL_CLASS} row to {args.log}", file=sys.stderr)
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(f"pre-flight: {out['verdict']} - {out['why']}")
        if out.get("capture"):
            print(f"  from {out['capture']} (row at {out['row_at']}, age {out['capture_age_s']}s)")
        print(f"  capture peak {out.get('capture_peak')} | quiet decile {out.get('room_floor')} "
              f"(upper bound on the room) | bar {out.get('bar')}")
    return int(out["exit"])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
