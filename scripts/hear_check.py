#!/usr/bin/env python3
"""Can this microphone hear a person at all? (item 429)

Every "no audible speech" row in this lane is equally consistent with two opposite facts: the room was quiet, or the
microphone hears nothing. Nothing independent has ever separated them, so a rig fault reads exactly like human silence.

This probe records a few seconds of the room with no prompt and no watcher session, measures the same bands the watcher
measures, and says one of four things:

  HEARS_VOICE   speech-band share above the floor: a human reply COULD be measured right now
  QUIET         room-level audio, but almost no speech band: someone speaking would show up, so try the run
  RUMBLE_ONLY   low-band energy without speech band: the input hears the room's rumble, not voices
  DEAF          essentially no signal at all: the microphone is not hearing this room

Usage:
  python3 scripts/hear_check.py                 # 6 s control, prints a verdict
  python3 scripts/hear_check.py --seconds 8 --json
  python3 scripts/hear_check.py --label speaking --out /tmp/hear-speaking.json

Run it twice - once quiet, once while a person speaks - and compare speech_band_share. If the two do not differ, the mic
cannot hear a person: that is a rig finding, not a failed test.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import wave

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from play_watcher import pick_microphone, speech_band_share  # noqa: E402

# Calibrated from measurements this lane already holds, not from a round number (item 429's first draft used the word
# check's 0.60 bar, which would have called a REAL human voice "QUIET" - scripts/assets/prompt.wav measures 0.228 and a
# synthetic voice clip 0.516, while rumble measures 0.000-0.036). The floor therefore sits between real speech and rumble,
# with room on both sides:
#   real speech recordings : 0.228 (prompt.wav), 0.516 (espeak clip)
#   rumble / room hum      : 0.000 (this probe's control), 0.036 (the kettle control's speech band)
SPEECH_FLOOR = 0.15      # at or above this, a voice is present in the capture
RUMBLE_FLOOR = 0.20      # low band present but no speech band -> the room's rumble, not voices
DEAF_PEAK = 1e-4         # below this the input is effectively silent


def capture(seconds: float, source: str | None) -> tuple[pathlib.Path, str]:
    src = pick_microphone(source)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hear-check-")) / "room.wav"
    cmd = ["parec", "--device", src, "--latency-msec=100", "--format=s16le", "--rate=44100", "--channels=1",
           "--file-format=wav", str(tmp)]
    proc = subprocess.Popen(cmd)
    try:
        time.sleep(seconds)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return tmp, src


def peak(path: pathlib.Path) -> float:
    try:
        with wave.open(str(path), "rb") as w:
            frames = w.readframes(w.getnframes())
    except Exception:
        return 0.0
    if not frames:
        return 0.0
    import array
    a = array.array("h")
    a.frombytes(frames[: len(frames) - (len(frames) % 2)])
    return max(abs(x) for x in a) / 32768.0 if a else 0.0


def assess(path: pathlib.Path, seconds: float) -> dict:
    p = peak(path)
    bands = speech_band_share(str(path), 0.0, seconds) or (None, None)
    speech, low = bands
    try:
        with wave.open(str(path), "rb") as w:
            got = w.getnframes() / w.getframerate()
    except Exception:
        got = 0.0
    if p < DEAF_PEAK:
        verdict, why = "DEAF", "essentially no signal: the microphone is not hearing this room"
    elif speech is not None and speech >= SPEECH_FLOOR:
        verdict, why = "HEARS_VOICE", "speech-band share above the floor: a human reply could be measured now"
    elif low is not None and low >= RUMBLE_FLOOR:
        verdict, why = "RUMBLE_ONLY", "low-band energy without speech band: the input hears rumble, not voices"
    else:
        verdict, why = "QUIET", "room-level audio with little speech band: a voice would stand out, so try the run"
    # Review finding on item 429: could_measure_now was only added by main(), so the reusable assessor returned an
    # incomplete answer and a test's conditional assertion could not enforce it. The operational answer belongs with the
    # assessment itself.
    return {"verdict": verdict, "why": why,
            "could_measure_now": verdict in ("HEARS_VOICE", "QUIET"), "capture_peak": round(p, 5),
            "speech_band_share": None if speech is None else round(speech, 3),
            "low_band_share": None if low is None else round(low, 3),
            "captured_s": round(got, 2), "requested_s": seconds}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seconds", type=float, default=6.0, help="how long to listen (default 6 s)")
    ap.add_argument("--source", help="microphone source; defaults to the lane's input")
    ap.add_argument("--label", default="control", help="what this capture is (control | speaking | ...)")
    ap.add_argument("--out", help="write the report as JSON to this path")
    ap.add_argument("--json", action="store_true", help="print JSON instead of the human summary")
    args = ap.parse_args(argv)

    print(f"hearing check ({args.label}): listening {args.seconds:.0f}s - make the sound you want measured now.",
          flush=True)
    path, src = capture(args.seconds, args.source)
    report = {"schema": "chatterbox.hear_check.v1", "label": args.label,
              "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "mic": src, **assess(path, args.seconds)}

    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(report, indent=2) + "\n")
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"  verdict : {report['verdict']} - {report['why']}")
        print(f"  peak    : {report['capture_peak']}  speech band {report['speech_band_share']}  "
              f"low band {report['low_band_share']}")
        print(f"  mic     : {report['mic']}")
        print(f"  could a human reply be measured now? {'YES' if report['could_measure_now'] else 'NO'}")
        if args.out:
            print(f"  receipt : {args.out}")
    # exit codes: 0 measurable-now, 1 not (a rig finding), so a caller can branch without parsing text
    return 0 if report["could_measure_now"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
