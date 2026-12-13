#!/usr/bin/env python3
"""Score the room-transcription path against references, so "it works" is a number and not an anecdote.

Item 351 exists because item 348 reported 0.0 % word error on ONE capture and the very next room capture
scored 66.7 % on a different sentence. One good capture is not evidence of a reliable path.

This plays each known-text clip through a sink the microphone can hear, captures the room, transcribes the
voiced region with the same local faster-whisper path the corpus uses, and scores it against the reference
the clip was rendered from. Conditions are recorded with every case (sink volume, peak level) because a WER
without its conditions cannot be reproduced.

    measure_wer.py --cases cases.json [--sink S] [--source M] [--sink-volume 85]

Decision rule, stated in advance so the result cannot be rationalised afterwards:
    median WER <= 0.25  -> transcripts are usable and the corpus may carry words
    median WER >  0.25  -> the room path yields measurements without reliable content
"""
from __future__ import annotations

import argparse
import array
import json
import math
import os
import re
import signal
import statistics
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wer import norm_words, wer  # noqa: E402  (single implementation, item 363)

HERE = Path(__file__).resolve().parent
TRANSCRIBE = HERE / "transcribe_reply.py"
VENV_PY = HERE.parent / ".venv" / "bin" / "python"
BAR = 0.25


def levels_and_bounds(path: Path) -> tuple[float, float, float]:
    """Return (peak_frame_rms, first_voiced_s, last_voiced_s) for a 16-bit mono capture."""
    with wave.open(str(path), "rb") as w:
        sr, n = w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    a = array.array("h")
    a.frombytes(raw)
    f = max(1, sr // 50)
    env = [math.sqrt(sum(v * v for v in a[i * f:(i + 1) * f]) / f) for i in range(len(a) // f)]
    if not env:
        return 0.0, 0.0, 0.0
    ordered = sorted(env)
    floor = ordered[max(0, int(len(ordered) * 0.10))] or 1e-9
    thr = max(floor * 6, max(env) * 0.12)
    voiced = [i for i, v in enumerate(env) if v >= thr]
    if not voiced:
        return max(env) / 32768, 0.0, 0.0
    return max(env) / 32768, voiced[0] * f / sr, (voiced[-1] + 1) * f / sr


def slice_wav(src: Path, dst: Path, start_s: float, end_s: float) -> None:
    with wave.open(str(src), "rb") as w:
        sr = w.getframerate()
        w.setpos(min(int(start_s * sr), w.getnframes()))
        frames = w.readframes(max(0, int((end_s - start_s) * sr)))
    with wave.open(str(dst), "wb") as o:
        o.setnchannels(1)
        o.setsampwidth(2)
        o.setframerate(sr)
        o.writeframes(frames)


def run_case(case: dict, sink: str, source: str, volume: str) -> dict:
    clip = Path(case["wav"])
    if not clip.is_file():
        return {**case, "error": "clip not found"}
    vol = str(case.get("volume", volume))
    subprocess.run(["pactl", "set-sink-volume", sink, vol], capture_output=True)
    cap = Path(tempfile.mkstemp(suffix=".wav", prefix="wer-")[1])
    rec = subprocess.Popen(["parec", "--device", source, "--format=s16le", "--rate=44100",
                            "--channels=1", "--file-format=wav", str(cap)])
    for _ in range(200):
        if cap.exists() and cap.stat().st_size > 0:
            break
        import time as _t
        _t.sleep(0.05)
    subprocess.run(["paplay", "-d", sink, str(clip)], capture_output=True)
    import time as _t
    _t.sleep(0.8)
    rec.send_signal(signal.SIGINT)
    rec.wait(timeout=20)
    try:
        peak, first, last = levels_and_bounds(cap)
        if last - first < 0.2:
            return {**case, "error": "no audible audio in capture", "peak": peak, "volume": vol}
        sliced = cap.with_suffix(".slice.wav")
        slice_wav(cap, sliced, first, last)
        interp = os.environ.get("CHATTERBOX_WHISPER_PYTHON") or (
            str(VENV_PY) if VENV_PY.is_file() else sys.executable)
        proc = subprocess.run([interp, str(TRANSCRIBE), "--wav", str(sliced), "--model", "base.en"],
                              capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            return {**case, "error": (proc.stderr or proc.stdout).strip()[:200], "peak": peak}
        hyp = json.loads(proc.stdout).get("text", "")
        if not hyp.strip() and peak < 0.02:
            # An empty transcript from an inaudible capture is NOT a transcription error: scoring it as
            # WER 1.0 would report a capture failure as a model failure. Measured 2026-12-12, the first
            # run did exactly that at 50 % sink volume (peak 0.0149) and reported worst 1.0.
            return {**case, "peak": round(peak, 4), "volume": vol,
                    "error": "inaudible at this level; not scored"}
        return {**case, "peak": round(peak, 4), "volume": vol, "hypothesis": hyp,
                "wer": round(wer(case["ref"], hyp), 3)}
    finally:
        cap.unlink(missing_ok=True)
        cap.with_suffix(".slice.wav").unlink(missing_ok=True)


def score_only(pairs: list[dict]) -> dict:
    """Score already-obtained (reference, hypothesis) pairs through the SHARED wer(), with no hardware.

    Item 372's refute branch: the playback half of this harness needs the speaker rig, so the arithmetic half is
    split out and made runnable anywhere. Both halves call the same wer(), which is why the numbers agree; the
    test asserts that agreement by computing each score a second time independently.
    """
    cases = []
    for p in pairs:
        ref, hyp = p.get("reference", ""), p.get("hypothesis", "")
        cases.append({"label": p.get("label", ""), "reference": ref, "hypothesis": hyp,
                      "wer": round(wer(ref, hyp), 3),
                      "ref_words": len(norm_words(ref)), "hyp_words": len(norm_words(hyp))})
    scored = [c["wer"] for c in cases]
    return {"mode": "score_only", "cases": cases, "scored": len(scored),
            "median_wer": round(statistics.median(scored), 3) if scored else None,
            "worst_wer": round(max(scored), 3) if scored else None, "bar": BAR,
            "decision": (None if not scored else
                         ("transcripts usable" if statistics.median(scored) <= BAR
                          else "room path yields measurements without reliable content")),
            "measured": {"scoring": "live (shared scripts/wer.py)",
                         "playback": "NOT EXERCISED - use --sink/--source for the hardware half"}}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", required=False, type=Path,
                    help="hardware half: clips to play and capture")
    ap.add_argument("--score-only", type=Path, metavar="PAIRS_JSON",
                    help="scoring half: [{'label','reference','hypothesis'}] already transcribed; no rig needed")
    ap.add_argument("--sink")
    ap.add_argument("--source")
    ap.add_argument("--volume", default="85")
    args = ap.parse_args(argv)

    if args.score_only:
        print(json.dumps(score_only(json.loads(args.score_only.read_text())), indent=2))
        return 0
    if not (args.cases and args.sink and args.source):
        ap.error("either --score-only PAIRS_JSON, or --cases with --sink and --source")

    if "monitor" in args.source:
        raise SystemExit("refusing a monitor source: it cannot hear the room")
    cases = json.loads(args.cases.read_text())
    results = [run_case(c, args.sink, args.source, args.volume) for c in cases]
    scored = [r["wer"] for r in results if "wer" in r]
    out = {"sink": args.sink, "source": args.source, "sink_volume": args.volume,
           "cases": results, "scored": len(scored),
           "median_wer": round(statistics.median(scored), 3) if scored else None,
           "worst_wer": round(max(scored), 3) if scored else None,
           "bar": BAR,
           "decision": (None if not scored else
                        ("transcripts usable" if statistics.median(scored) <= BAR
                         else "room path yields measurements without reliable content"))}
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
