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
import signal
import subprocess
import sys
import time
import wave

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import reaction_capture as rc  # noqa: E402

OUT_ROOT = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs")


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
    capture: Capture | None = None
    playback_end: float | None = None

    try:
        for line in events.stdout:                # type: ignore[union-attr]
            line = line.strip()
            if "on sink-input" not in line:
                continue
            if "'new'" in line and capture is None:
                attempts += 1
                cap_path = run_dir / f"capture-{attempts:02d}.wav"
                capture = Capture(source, cap_path)
                _ACTIVE["capture"] = capture
                playback_end = None
                print(f"[watch] playback {attempts} started -> recording {source}", flush=True)
            elif "'remove'" in line and capture is not None and playback_end is None:
                playback_end = time.time() - capture.started
                print(f"[watch] playback {attempts} ended at {playback_end:.2f}s "
                      f"-> listening {window_s:.0f}s for a reply", flush=True)
                time.sleep(window_s)
                cap = capture
                capture = None
                cap.stop()
                # Clear only after the recorder is actually stopped, so the handler can never see a
                # registered capture that is already gone or an unregistered one still running.
                _ACTIVE["capture"] = None
                result = rc.detect(cap.path, playback_end, 4.0, 0.30, 4.0, None, latency_s)
                record = {"schema": "chatterbox.play_watch.v1", "attempt": attempts,
                          "capture": str(cap.path), "playback_end_s": round(playback_end, 3),
                          "rig_latency_s": latency_s, "reaction_present": result["reaction_present"],
                          "reason": result.get("reason"), "gap_s": result.get("gap_s"),
                          "reply": result.get("reply"), "turn_id": turn_id, "at": _now()}
                if result["reaction_present"] and turn_id:
                    record["filed"] = rc.main(
                        ["detect", "--capture", str(cap.path), "--playback-end-s", str(playback_end),
                         "--latency-s", str(latency_s), "--turn-id", turn_id]) == 0
                elif result["reaction_present"]:
                    record["filed"] = False
                    record["filed_reason"] = "no --turn-id supplied; reaction measured but not filed"
                with log_path.open("a") as fh:
                    fh.write(json.dumps(record) + "\n")
                print(f"[watch] {attempts}: " +
                      (f"reply measured, gap {record['gap_s']}s" if record["reaction_present"]
                       else f"no reply ({record['reason']})"), flush=True)
                if once:
                    return 0
    finally:
        if capture is not None:
            capture.stop()
        events.terminate()
    return 0


def report(log_path: pathlib.Path) -> int:
    """Rates, not counts: what fraction of observed playbacks got a capture attempt, and what fraction
    of those attempts measured a reply. A day with no playbacks is "not exercised", never 0 %."""
    if not log_path.exists():
        print(json.dumps({"log": str(log_path), "status": "no measurements yet"}, indent=2))
        return 1
    rows = [json.loads(line) for line in log_path.read_text().splitlines() if line.strip()]
    attempts = len(rows)
    replies = sum(1 for r in rows if r.get("reaction_present"))
    refusals = sum(1 for r in rows if r.get("detector_refused"))
    first = rows[0]["at"] if rows else None
    last = rows[-1]["at"] if rows else None
    print(json.dumps({
        "log": str(log_path),
        "capture_attempts": attempts,
        "replies_measured": replies,
        "detector_refusals": refusals,
        "reply_rate_of_attempts": round(replies / attempts, 3) if attempts else None,
        "first_attempt_at": first, "last_attempt_at": last,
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
    args = ap.parse_args(argv)
    if args.report:
        return report(args.log)
    source = pick_microphone(args.source)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    print(f"[watch] microphone {source}; reply window {args.window:.0f}s; log {args.log}", flush=True)
    return watch(source, args.window, args.once, args.latency_s, args.turn_id, args.log)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
