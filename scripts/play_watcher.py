#!/usr/bin/env python3
"""Capture the room whenever something is actually played, so supply stops depending on memory.

Item 345. Items 341-344 built the log, the detector and the probe, and measured the real problem as
SUPPLY: 1.3 % of rendered turns had a listener reaction, because nothing captures one unless a person
remembers to run a probe afterwards. This watches PulseAudio for real playback and does the capture by
itself:

    scripts/play_watcher.py --once                 # one playback, then exit (for tests)
    scripts/play_watcher.py                        # keep watching until interrupted

For every playback it starts recording the MICROPHONE, marks the moment playback ended, keeps
recording for the reply window, then runs the reaction detector. A measured reply is written to the
corpus against the turn id when one is supplied; a measured absence writes NOTHING to the corpus and
is logged as absence with its reason. Absence is a result, not a failure, and never becomes a row.

Why the microphone and why a window after playback: a PulseAudio monitor only carries what the system
plays, so a person answering out loud is invisible to it (measured, item 344). The reply arrives after
the clip stops, so the recording has to outlive the playback.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import select
import signal
import subprocess
import sys
import time
import wave

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import reaction_capture as rc  # noqa: E402

OUT_ROOT = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs")
# A playback shorter than this cannot be measured: the recorder opens after the stream starts, so a
# shorter span means we arrived late. Reported as invalid, never as a measured absence.
MIN_PLAYBACK_S = 0.25


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def pick_microphone(explicit: str | None) -> str:
    if explicit:
        if "monitor" in explicit:
            raise SystemExit("refusing a monitor source: it cannot hear a person replying")
        return explicit
    out = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1].startswith("alsa_input"):
            return parts[1]
    raise SystemExit("no microphone source found; pass --source")


class Capture:
    """One room recording, started when playback starts and stopped after the reply window."""

    def __init__(self, source: str, path: pathlib.Path):
        self.path = path
        self.proc = subprocess.Popen(
            ["parec", "--device", source, "--format=s16le", "--rate=44100", "--channels=1",
             "--file-format=wav", str(path)])
        # Register BEFORE the wait below. An independent review reproduced a SIGTERM landing inside
        # that wait: the handler found no active capture, the finally block saw none either, and the
        # recorder survived with the microphone open. The child exists from the Popen above, so it
        # must be stoppable from that instant.
        _ACTIVE["capture"] = self
        for _ in range(200):                      # wait for the file to exist, then start the clock
            if path.exists() and path.stat().st_size > 0:
                break
            time.sleep(0.05)
        self.started = time.time()

    def stop(self) -> None:
        self.proc.send_signal(signal.SIGINT)
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()


_ACTIVE: dict[str, Capture | None] = {"capture": None}


def _terminate(signum, _frame):
    """Stop the recorder before dying. Without this, SIGTERM kills the watcher and orphans parec,
    which keeps the microphone open and recording - verified by an independent review, which sent a
    real SIGTERM and found the stand-in recorder still alive."""
    cap = _ACTIVE.get("capture")
    if cap is not None:
        cap.stop()
        _ACTIVE["capture"] = None
    raise SystemExit(128 + signum)


def watch(source: str, window_s: float, once: bool, latency_s: float, turn_id: str | None,
          log_path: pathlib.Path) -> int:
    stamp = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")
    run_dir = OUT_ROOT / f"watch-{stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _terminate)
    events = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, text=True, bufsize=1)
    attempts = 0
    playbacks_observed = 0
    capture: Capture | None = None
    playback_end: float | None = None
    deadline: float | None = None          # when to stop listening for a reply
    in_session = 0                          # playbacks covered by the current capture

    def finalise(cap: Capture, end_s: float, covered: int) -> None:
        """Measure the capture and log it. A span too short to be a real playback is reported as
        invalid, never as a measured absence: 0.00 s is what a late-started capture looks like, and
        it must not be counted as "nobody replied"."""
        nonlocal turn_id
        if end_s < MIN_PLAYBACK_S:
            record = {"schema": "chatterbox.play_watch.v1", "attempt": attempts,
                      "capture": str(cap.path), "playbacks_in_session": covered,
                      "playback_end_s": round(end_s, 3), "invalid_playback_span": True,
                      "reason": f"playback span {end_s:.3f}s under {MIN_PLAYBACK_S}s: the recorder "
                                f"started after the stream did, so nothing was measured",
                      "reaction_present": False, "gap_s": None, "at": _now()}
            with log_path.open("a") as fh:
                fh.write(json.dumps(record) + "\n")
            print(f"[watch] {attempts}: invalid span ({end_s:.2f}s), nothing measured", flush=True)
            return
        result = rc.detect(cap.path, end_s, 4.0, 0.30, 4.0, None, latency_s)
        record = {"schema": "chatterbox.play_watch.v1", "attempt": attempts,
                  "capture": str(cap.path), "playbacks_in_session": covered,
                  "playback_end_s": round(end_s, 3), "rig_latency_s": latency_s,
                  "reaction_present": result["reaction_present"],
                  "reason": result.get("reason"), "gap_s": result.get("gap_s"),
                  "reply": result.get("reply"), "turn_id": turn_id, "at": _now()}
        if result["reaction_present"] and turn_id:
            record["filed"] = rc.main(
                ["detect", "--capture", str(cap.path), "--playback-end-s", str(end_s),
                 "--latency-s", str(latency_s), "--turn-id", turn_id]) == 0
        elif result["reaction_present"]:
            record["filed"] = False
            record["filed_reason"] = "no --turn-id supplied; reaction measured but not filed"
        with log_path.open("a") as fh:
            fh.write(json.dumps(record) + "\n")
        print(f"[watch] {attempts}: " +
              (f"reply measured, gap {record['gap_s']}s" if record["reaction_present"]
               else f"no reply ({record['reason']})"), flush=True)

    try:
        while True:
            # Never sleep through the reply window: overlapping playbacks arrive as events while we
            # wait, and a blocking sleep both missed them (2 of 3 attempts in a back-to-back test) and
            # produced a bogus 0.00 s playback_end.
            ready, _, _ = select.select([events.stdout], [], [], 0.25)   # type: ignore[list-item]
            eof = False
            if ready:
                line = events.stdout.readline()          # type: ignore[union-attr]
                if not line:
                    eof = True                            # subscription closed
                else:
                    line = line.strip()
                    if "on sink-input" in line:
                        if "'new'" in line:
                            playbacks_observed += 1
                            if capture is None:
                                attempts += 1
                                capture = Capture(source, run_dir / f"capture-{attempts:02d}.wav")
                                _ACTIVE["capture"] = capture
                                in_session = 0
                                print(f"[watch] playback {playbacks_observed} started -> recording "
                                      f"{source}", flush=True)
                            in_session += 1
                            playback_end = None     # a new stream means the session is still live
                            deadline = None
                        elif "'remove'" in line and capture is not None:
                            playback_end = time.time() - capture.started
                            deadline = time.time() + window_s
                            print(f"[watch] playback ended at {playback_end:.2f}s -> listening "
                                  f"{window_s:.0f}s for a reply", flush=True)

            # The deadline is checked on EVERY iteration, not in an elif. Independent review showed a
            # readable-but-empty subscription starved it: the recorder stayed open, the microphone
            # stayed on, and no reaction was ever measured.
            if capture is not None and deadline is not None and time.time() >= deadline:
                cap = capture
                capture = None
                cap.stop()
                _ACTIVE["capture"] = None
                end_s = playback_end if playback_end is not None else 0.0
                finalise(cap, end_s, in_session)
                if once:
                    return 0

            if eof:
                # PulseAudio restarting kills the subscription. Exit so the supervisor restarts us
                # with a fresh one; staying alive while deaf is the failure this guards against.
                print("[watch] subscription closed; exiting so the supervisor restarts", flush=True)
                return 2
    finally:
        if capture is not None:
            capture.stop()
        events.terminate()
    return 0


def report(log_path: pathlib.Path, since: str | None = None) -> int:
    """Rates, not counts. The day's question is: of the playbacks that happened, how many got a capture
    attempt, and of those attempts how many measured a reply. A log with no rows is "not exercised",
    never 0 %; an attempt with an invalid span is counted separately so it cannot pass as absence."""
    if not log_path.exists():
        print(json.dumps({"log": str(log_path), "status": "no measurements yet"}, indent=2))
        return 1
    rows = [json.loads(line) for line in log_path.read_text().splitlines() if line.strip()]
    excluded = 0
    if since:
        # A measurement window must be able to exclude rows written before it; otherwise a test playback
        # counts as ordinary use and the rate describes my experiments instead of the day.
        kept = [r for r in rows if str(r.get("at", "")) >= since]
        excluded = len(rows) - len(kept)
        rows = kept
    attempts = len(rows)
    playbacks = sum(int(r.get("playbacks_in_session") or 1) for r in rows)
    replies = sum(1 for r in rows if r.get("reaction_present"))
    invalid = sum(1 for r in rows if r.get("invalid_playback_span"))
    refused = sum(1 for r in rows if r.get("detector_refused"))
    measured = attempts - invalid
    print(json.dumps({
        "log": str(log_path),
        "playbacks_observed": playbacks,
        "capture_attempts": attempts,
        "attempts_invalid_span": invalid,
        "attempts_measured": measured,
        "replies_measured": replies,
        "detector_refusals": refused,
        "capture_rate_of_playbacks": round(attempts / playbacks, 3) if playbacks else None,
        "reply_rate_of_measured": round(replies / measured, 3) if measured else None,
        "first_attempt_at": rows[0]["at"] if rows else None,
        "last_attempt_at": rows[-1]["at"] if rows else None,
        "since": since, "rows_excluded_before_since": excluded,
        "status": "exercised" if attempts else "not exercised",
    }, indent=2))
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", help="microphone source; defaults to the first alsa_input")
    ap.add_argument("--window", type=float, default=10.0, help="seconds to record after playback ends")
    ap.add_argument("--latency-s", type=float, default=0.0)
    ap.add_argument("--turn-id", help="file a measured reply against this logged turn")
    ap.add_argument("--log", type=pathlib.Path,
                    default=OUT_ROOT / "play-watch.jsonl")
    ap.add_argument("--once", action="store_true", help="handle a single playback, then exit")
    ap.add_argument("--report", action="store_true", help="print capture/reply rates from the log and exit")
    ap.add_argument("--since", help="ISO timestamp; only count log rows at or after it (excludes test traffic)")
    args = ap.parse_args(argv)
    if args.report:
        return report(args.log, args.since)
    source = pick_microphone(args.source)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    print(f"[watch] microphone {source}; reply window {args.window:.0f}s; log {args.log}", flush=True)
    return watch(source, args.window, args.once, args.latency_s, args.turn_id, args.log)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
