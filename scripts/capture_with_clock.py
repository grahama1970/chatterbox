#!/usr/bin/env python3
"""Start the capture clock from a measured event, not from when the file appeared.

Item 353. Items 350/352 hit this twice: a 7.44 s render produced a 6.69 s capture, and the detector correctly
refused because playback_end fell past the end of the recording. The old code took its clock when the capture
file first had bytes, while PulseAudio still needed time to open the stream, so the clock started late by an
unknown amount and every derived playback_end inherited that error.

The clock is a CLICK TRAIN played from the moment the recorder is spawned. Whatever part of the train lands in
the capture is a chain with the measured spacing, which identifies which clicks those were, and therefore what
wall-clock moment the first recorded sample corresponds to:

    capture_start_wall = click_wall[first_recorded_click] - its_position_in_capture

Item 361 moved the three decision rules into functions (capture_peak, is_silent, measure_clock) so they can be
pinned by synthetic tests instead of only by live runs against whatever the hardware was doing that day.

    capture_with_clock.py --clip clip.wav --source <mic> --sink <sink> [--preroll 1.5] [--postroll 1.0]
                          [--reply reply.wav --gap 1.5 --window 6] [--late-start-demo]

Exit 0 only when the clock was measured AND playback_end lands inside the capture.
"""
from __future__ import annotations

import argparse
import array
import json
import math
import os
import signal
import subprocess
import sys
import time
import wave
from pathlib import Path

SPACING = 0.25                 # nominal click spacing; the real one is measured per run
CLICKS = 12
MARKER_HZ = 6000.0             # above the speech band, so a train cannot be confused with sibilance
SILENCE_FLOOR = 0.003
MIN_TRAIN = 3                  # connected bursts needed before the clock is trusted
# Fault-injection hook: raise the requirement to force the "clock unmeasured" refusal on otherwise good hardware,
# so that refusal path can be drilled and its receipt read back (item 366). Not a tuning knob.
MIN_TRAIN_OVERRIDE = os.environ.get("CHATTERBOX_MIN_TRAIN_CLICKS")


def _click(path: Path, sr: int = 44100, ms: int = 40, amp: int = 12000, freq: float = MARKER_HZ) -> None:
    n = int(sr * ms / 1000)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(array.array("h", [int(amp * math.sin(2 * math.pi * freq * i / sr))
                                        for i in range(n)]).tobytes())


def click_onsets_hz(capture: Path, freq: float = MARKER_HZ, frame_ms: int = 5) -> list[float]:
    """Every 6 kHz transient onset in the capture, in seconds.

    Two earlier versions of this measurement were wrong and both errors are why the marker sits at 6 kHz:
    an amplitude-onset detector returned None whenever the click overlapped speech, and a 2 kHz tone detector
    locked onto sibilance, reporting the "click" at exactly 2.23 s in four different clips.
    """
    with wave.open(str(capture), "rb") as w:
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
    a = array.array("h")
    a.frombytes(raw)
    f = max(1, sr * frame_ms // 1000)
    coeff = 2 * math.cos(2 * math.pi * freq / sr)
    energies = []
    for i in range(len(a) // f):
        chunk = a[i * f:(i + 1) * f]
        s1 = s2 = 0.0
        for v in chunk:
            s0 = v + coeff * s1 - s2
            s2, s1 = s1, s0
        energies.append((s1 * s1 + s2 * s2 - coeff * s1 * s2) / max(1, len(chunk)))
    if not energies:
        return []
    ordered = sorted(energies)
    floor = ordered[max(0, int(len(ordered) * 0.5))] or 1e-9
    peak = max(energies)
    if peak < floor * 6:
        return []
    thr = max(floor * 6, peak * 0.25)
    hits = [i * frame_ms / 1000 for i, e in enumerate(energies) if e >= thr]
    onsets: list[float] = []
    for t in hits:
        if not onsets or t - onsets[-1] > 0.06:
            onsets.append(t)
    return onsets


def train_chain(onsets: list[float], spacing: float = SPACING, tol: float = 0.08) -> list[float]:
    """Longest run of onsets whose gaps match the click spacing; that run is the train and therefore the clock."""
    if not onsets:
        return []
    best: list[float] = []
    for i in range(len(onsets)):
        chain = [onsets[i]]
        for t in onsets[i + 1:]:
            if abs((t - chain[-1]) - spacing) <= tol:
                chain.append(t)
        if len(chain) > len(best):
            best = chain
    return best


def capture_peak(path: Path, frame_ms: int = 20) -> float:
    """Peak frame RMS of a capture, 0.0 when it holds nothing.

    This used to live inline in main(), which made the silence rule untestable without a microphone (item 361).
    """
    try:
        with wave.open(str(path), "rb") as w:
            a = array.array("h")
            a.frombytes(w.readframes(w.getnframes()))
            sr = w.getframerate()
    except Exception:
        return 0.0
    f = max(1, sr * frame_ms // 1000)
    env = [math.sqrt(sum(v * v for v in a[i * f:(i + 1) * f]) / f) for i in range(len(a) // f)]
    return (max(env) / 32768) if env else 0.0


def is_silent(path: Path, floor: float = SILENCE_FLOOR) -> bool:
    """A digitised-silence capture is refused by name rather than measured.

    Measured 2026-12-12: a chain run wrote a 24.2 s capture at peak 0.0013 while the same sink/mic pair read
    0.105 by hand minutes later; the run only failed three stages later with a misleading reason.
    """
    return capture_peak(path) < floor


def measure_clock(click_walls: list[float], onsets: list[float],
                  nominal_spacing: float = SPACING) -> dict:
    """Decide the capture's start from the click train that landed in it.

    Three rules, each paid for by a live failure:
      1. the spacing is the MEDIAN GAP OF THE CLICKS ACTUALLY PLAYED, not the nominal constant (paplay costs
         ~0.2 s per burst, so a nominal 0.25 s train is really ~0.38-0.45 s apart; using the constant made every
         run report clicks_detected=1 and weakened the clock to one unidentifiable click);
      2. the clock needs a CONNECTED TRAIN (>= 3 bursts). Two isolated 6 kHz transients inside speech once
         produced an offset of -19.8 s and a playback_end beyond the end of the file;
      3. the recorded clicks are the LAST len(chain) played, so the first recorded one is that index.
    """
    gaps = [b - a for a, b in zip(click_walls, click_walls[1:])]
    spacing = sorted(gaps)[len(gaps) // 2] if gaps else nominal_spacing
    chain = train_chain(onsets, spacing=spacing, tol=max(0.08, spacing * 0.3))
    start = (click_walls[len(click_walls) - len(chain)] - chain[0]) if chain else None
    required = int(MIN_TRAIN_OVERRIDE) if MIN_TRAIN_OVERRIDE else MIN_TRAIN
    return {"chain": chain, "spacing": spacing, "capture_start_wall": start,
            "clock_measured": start is not None and len(chain) >= required}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--clip", required=True, type=Path)
    ap.add_argument("--source", required=True)
    ap.add_argument("--sink", required=True)
    ap.add_argument("--preroll", type=float, default=1.5,
                    help="silence between the click train and the clip")
    ap.add_argument("--postroll", type=float, default=1.0)
    ap.add_argument("--reply", type=Path, default=None,
                    help="optional reply clip played after the render, inside the same clocked capture")
    ap.add_argument("--gap", type=float, default=1.5, help="seconds between the render and the reply")
    ap.add_argument("--window", type=float, default=4.0, help="seconds recorded after the reply ends")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--latency-msec", type=int, default=100,
                    help="recorder buffer. Without a flag PulseAudio hands parec ~2 s fragments and the final "
                         "partial burst is lost at shutdown, which shortens the capture by up to 2 s")
    ap.add_argument("--late-start-demo", action="store_true",
                    help="start the clip BEFORE the recorder, to prove a late start is detected")
    args = ap.parse_args(argv)

    if "monitor" in args.source:
        raise SystemExit("refusing a monitor source: it cannot hear the room")
    if not args.clip.is_file():
        raise SystemExit(f"clip not found: {args.clip}")
    if args.reply is not None and not args.reply.is_file():
        raise SystemExit(f"reply not found: {args.reply}")

    out = args.out or Path("/tmp") / f"clocked-{int(time.time())}.wav"
    click = Path("/tmp/capture_clock_click.wav")
    _click(click)

    early = None
    if args.late_start_demo:
        early = subprocess.Popen(["paplay", "-d", args.sink, str(args.clip)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.0)

    # Keep the sink awake for the whole capture: PulseAudio suspends an idle sink after ~2 s, and paplay then
    # returns its wall time while the device is still opening - measured 2026-12-12, the render's audio appeared
    # 2.2 s after play_start_wall, which made "planted gap 1.5 s" false.
    subprocess.run(["pactl", "suspend-sink", args.sink, "0"], capture_output=True)

    rec = subprocess.Popen(["parec", "--device", args.source, "--format=s16le",
                            "--rate=44100", "--channels=1", "--file-format=wav",
                            f"--latency-msec={args.latency_msec}", str(out)])
    spawn_wall = time.time()
    click_walls: list[float] = []
    for _ in range(CLICKS):
        click_walls.append(time.time())
        subprocess.run(["paplay", "-d", args.sink, str(click)], capture_output=True)
        time.sleep(SPACING)

    reply_start_wall = reply_end_wall = None
    if early is not None:
        play_start_wall = click_walls[0] - 1.0         # playback actually began 1 s before the first click
        early.wait()
        play_end_wall = time.time()
    else:
        time.sleep(args.preroll)
        play_start_wall = time.time()
        subprocess.run(["paplay", "-d", args.sink, str(args.clip)], capture_output=True)
        play_end_wall = time.time()
        if args.reply is not None:
            time.sleep(args.gap)
            reply_start_wall = time.time()
            subprocess.run(["paplay", "-d", args.sink, str(args.reply)], capture_output=True)
            reply_end_wall = time.time()

    time.sleep(args.postroll if args.reply is None else args.window)
    end_wall = time.time()
    rec.send_signal(signal.SIGINT)
    try:
        rec.wait(timeout=20)
    except subprocess.TimeoutExpired:
        rec.kill()

    # A silent capture must not be dressed up as a measurement (now pinned by tests).
    if is_silent(out):
        print(json.dumps({"schema": "chatterbox.capture_clock.v1", "capture": str(out),
                          "error": "recorder captured silence",
                          "peak": round(capture_peak(out), 5),
                          "reason": "no audible audio in the capture; check the source device and whether "
                                    "another recorder holds it"}, indent=2))
        return 2

    clock = measure_clock(click_walls, click_onsets_hz(out))
    chain, spacing = clock["chain"], clock["spacing"]
    capture_start_wall = clock["capture_start_wall"]

    with wave.open(str(out), "rb") as w:
        cap_duration = w.getnframes() / w.getframerate()
    with wave.open(str(args.clip), "rb") as w:
        clip_duration = w.getnframes() / w.getframerate()

    elapsed = end_wall - spawn_wall
    result = {
        "schema": "chatterbox.capture_clock.v1",
        "elapsed_s": round(elapsed, 3),
        "recorder_lost_s": round(elapsed - cap_duration, 3),
        "capture": str(out),
        "capture_duration_s": round(cap_duration, 3),
        "clip": str(args.clip),
        "clip_duration_s": round(clip_duration, 3),
        "clicks_detected": len(chain),
        "click_spacing_s": round(spacing, 3),
        "click_onset_in_capture_s": round(chain[0], 3) if chain else None,
        "spawn_to_first_audio_s": (round(capture_start_wall - spawn_wall, 3)
                                   if capture_start_wall else None),
        "playback_start_in_capture_s": (round(play_start_wall - capture_start_wall, 3)
                                        if capture_start_wall else None),
        "playback_end_in_capture_s": (round(play_end_wall - capture_start_wall, 3)
                                      if capture_start_wall else None),
    }
    if reply_start_wall is not None and capture_start_wall:
        result["reply_start_in_capture_s"] = round(reply_start_wall - capture_start_wall, 3)
        result["reply_end_in_capture_s"] = round(reply_end_wall - capture_start_wall, 3)
        result["planted_gap_s"] = round(reply_start_wall - play_end_wall, 3)

    ps, pe = result["playback_start_in_capture_s"], result["playback_end_in_capture_s"]
    result["clock_measured"] = clock["clock_measured"]
    result["capture_started_after_playback_began"] = bool(ps is not None and ps < 0)
    result["playback_end_inside_capture"] = bool(pe is not None and 0 < pe <= result["capture_duration_s"])
    result["capture_covers_clip"] = bool(result["capture_duration_s"] >= clip_duration - 0.05)
    print(json.dumps(result, indent=2))
    return 0 if (result["clock_measured"] and result["playback_end_inside_capture"]) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
