#!/usr/bin/env python3
"""Is the watcher's capture window clean right now? (item 413)

Item 412's real drill run produced `unmeasurable_rig_audio_joined` with playbacks_in_session 2: the prompt merged with a
playback already inside the watcher's window, so the session could never measure a reply - the merge happened before
anyone spoke, and the person was still asked to speak. This refuses (or waits) before that cost is paid.

Verdicts, by exit code:
    0 CLEAN        the last playback is older than the window: play now
    8 BUSY         a playback is inside the window; prints how long to wait and whether that is acceptable
    3 UNREADABLE   the log cannot be read, so cleanliness cannot be claimed (fail closed, never "probably fine")

Refute condition (item 413): a guard that silently makes the human wait is not an improvement over a wasted run, so the
wait length is ALWAYS printed, and a wait longer than --max-wait-s is a refusal, not a hidden delay.

    python3 scripts/clean_window.py --log <log> [--window-s 12] [--max-wait-s 20] [--json]
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import sys

LOG = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl")
# Item 415, measured: one `paplay` creates exactly ONE sink-input (pactl subscribe during a drill showed a single
# #1353339 new -> playbacks_in_session 1), so a "2 playbacks" session is never the player duplicating itself. It happens
# when a run starts while the PREVIOUS session is still live: the watcher's session outlives its own capture window by
# the 4 s speech deadline, so a 12 s guard window let a run begin inside a live session and merge with it. The default
# must cover playback end + capture window (10 s) + speech deadline (4 s) + margin.
WINDOW_S = 20.0        # playback end + the watcher's 10 s capture window + 4 s speech deadline + margin


def _parse(stamp: str) -> datetime.datetime | None:
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def assess(log: pathlib.Path, window_s: float, max_wait_s: float, now: datetime.datetime | None = None) -> dict:
    now = now or datetime.datetime.now().astimezone()
    if not log.is_file():
        return {"verdict": "UNREADABLE", "why": f"no log at {log}"}
    last_playback = None
    last_row = None
    parsed = 0
    skipped = 0
    try:
        text = log.read_text()
        for line in text.splitlines():
            if not line.strip():
                continue
            # Item 415, measured live: the watcher appends while we read, so the LAST line can be half-written. Treating
            # that as UNREADABLE made the entry refuse with "the log could not be read" while the same guard run by hand
            # said CLEAN - a false refusal that wastes exactly the run this guard exists to protect. A truncated tail is
            # not a corrupt log; it is a log being written. Skip what cannot be read, but fail closed if NOTHING parses.
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            parsed += 1
            at = _parse(str(r.get("at", "")))
            if at is None:
                continue
            # a capture window is opened by a playback, and its session row lands later; either means "busy"
            if r.get("reply_classification") not in ("heartbeat", "mechanism_started", "annotation", "retraction",
                                                     "drill_invoked", "playback_ignored"):
                if last_row is None or at > last_row:
                    last_row = at
            if r.get("playback_end_s") is not None or r.get("playback_sink"):
                if last_playback is None or at > last_playback:
                    last_playback = at
    except OSError as e:
        return {"verdict": "UNREADABLE", "why": f"{type(e).__name__}: {e}"}
    if parsed == 0 and skipped:
        return {"verdict": "UNREADABLE", "why": f"none of {skipped} line(s) in the log could be read"}

    reference = max([t for t in (last_playback, last_row) if t is not None], default=None)
    if reference is None:
        return {"verdict": "CLEAN", "why": "no playback has ever been recorded in this log", "wait_s": 0.0}
    age = (now - reference).total_seconds()
    wait = max(0.0, window_s - age)
    out = {"last_playback_at": reference.isoformat(), "age_s": round(age, 1),
           "window_s": window_s, "wait_s": round(wait, 1), "max_wait_s": max_wait_s}
    if wait <= 0:
        return {**out, "verdict": "CLEAN", "why": f"the last playback was {age:.1f}s ago, outside the {window_s:.0f}s window"}
    if wait > max_wait_s:
        return {**out, "verdict": "BUSY", "refuse": True,
                "why": (f"a playback at {reference.isoformat()} is still inside the {window_s:.0f}s capture window: "
                        f"waiting would take {wait:.1f}s, longer than the {max_wait_s:.0f}s I will keep you waiting. "
                        f"Nothing was played and your voice was not wasted - re-run in about {wait:.0f}s.")}
    return {**out, "verdict": "BUSY", "refuse": False,
            "why": (f"a playback at {reference.isoformat()} is inside the {window_s:.0f}s capture window; waiting "
                    f"{wait:.1f}s first, otherwise this run would merge with it and report "
                    f"unmeasurable_rig_audio_joined (playbacks_in_session 2) - exactly the run that cannot measure you")}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", type=pathlib.Path, default=LOG)
    ap.add_argument("--window-s", type=float, default=WINDOW_S)
    ap.add_argument("--max-wait-s", type=float, default=20.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    r = assess(a.log, a.window_s, a.max_wait_s)
    if a.json:
        print(json.dumps(r, indent=2))
    else:
        print(f"clean-window check: {r['verdict']} - {r.get('why')}")
    if r["verdict"] == "UNREADABLE":
        return 3
    if r["verdict"] == "BUSY":
        return 8
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
