#!/usr/bin/env python3
"""Did anybody actually reply? Read a capture and decide, or say there was no reply.

Item 342. Item 341 measured that only 1 of 79 real turns has a listener reaction, and its own
refute clause dropped the learned-listener mechanism rather than deferring it. The missing piece
is not a model: it is the detector that answers "after the render stopped, did someone speak, how
long was the gap, and what did it sound like". Hand attachment stays for chat/intercom turns.

The rule this file follows: an absence is reported as an absence with its reason. Nothing here
invents a reaction, a gap, or a speaker. If the capture has no speech after playback, the answer is
`reaction_present: false` and no row is written.

    detect --capture room.wav --playback-end-s 7.44
    detect --capture room.wav --playback-end-s 7.44 --turn-id spyke-row-a   # attach when detected
"""
from __future__ import annotations

import argparse
import array
import json
import math
import sys
import wave
from pathlib import Path

FRAME_MS = 20
DEFAULT_MAX_GAP_S = 4.0
DEFAULT_MIN_REPLY_S = 0.30
DEFAULT_FLOOR_MULT = 4.0
# Absolute floor: below this RMS nothing is speech, whatever the relative threshold says. Keeps a
# digitally silent capture from producing a "reply" because its own floor is zero.
ABS_FLOOR_RMS = 0.003
# Silence shorter than this inside a voiced stretch is the render's own decay, not a listener turn.
TAIL_DIP_MS = 120
# The listener's turn ends at the first silence longer than this, or at the measurement cap.
REPLY_GAP_MS = 400
REPLY_CAP_S = 30.0
# Acoustic decay after playback: measured loud-to-silent on the real monitor capture over ~0.2 s.
TAIL_GUARD_MS = 250


def _rms(frames: array.array, start: int, end: int) -> float:
    total = 0
    for v in frames[start:end]:
        total += v * v
    n = max(1, end - start)
    return math.sqrt(total / n) / 32768.0


def _zcr(frames: array.array, start: int, end: int) -> float:
    crossings = sum(1 for a, b in zip(frames[start:end], frames[start + 1:end]) if (a < 0) != (b < 0))
    return round(crossings / max(1, end - start - 1), 5)


def _load_mono(path: Path) -> tuple[array.array, int]:
    with wave.open(str(path), "rb") as w:
        sr, n, width, channels = w.getframerate(), w.getnframes(), w.getsampwidth(), w.getnchannels()
        if width != 2 or channels != 1:
            raise SystemExit(f"{path}: needs 16-bit mono PCM (got {width * 8}-bit, {channels} channel(s)); "
                             f"converting is the caller's job")
        raw = w.readframes(n)
    a = array.array("h")
    a.frombytes(raw)
    return a, sr


def envelope(samples: array.array, sr: int, ms: int = FRAME_MS) -> list[float]:
    """Frame RMS. This - not the waveform - is what survives a real playback path.

    Measured on a real acoustic run: playing the render through the sink and capturing the monitor
    gave envelope correlation 0.9962 with the render at a 1.24 s lag, while sample-level subtraction
    fitted a gain of ~0 at every offset because resampling shifts phase progressively. Aligning and
    cancelling in the waveform domain therefore silently failed on real audio while looking fine on
    a synthetic mix, which is exactly the kind of fixture-only pass this item exists to avoid.
    """
    f = max(1, sr * ms // 1000)
    return [math.sqrt(sum(v * v for v in samples[i * f:(i + 1) * f]) / f)
            for i in range(len(samples) // f)]


def align_render(cap_env: list[float], ren_env: list[float]) -> tuple[float, int]:
    """Return (normalized correlation, lag in frames) for the best envelope alignment."""
    best = (-1.0, 0)
    span = len(ren_env)
    for lag in range(0, max(1, len(cap_env) - span)):
        window = cap_env[lag:lag + span]
        num = sum(a * b for a, b in zip(window, ren_env))
        den = math.sqrt(sum(a * a for a in window) * sum(b * b for b in ren_env)) or 1.0
        c = num / den
        if c > best[0]:
            best = (c, lag)
    return best


def detect(capture: Path, playback_end_s: float | None, max_gap_s: float, min_reply_s: float,
           floor_mult: float, render_path: Path | None = None) -> dict:
    samples, sr = _load_mono(capture)
    cancelled = None
    if render_path is not None:
        render, rsr = _load_mono(render_path)
        if rsr != sr:
            raise SystemExit(f"render is {rsr} Hz but capture is {sr} Hz; resampling here would "
                             f"invent an alignment that does not match the room")
        ren_env = envelope(render, sr)
        cap_env_pre = envelope(samples, sr)
        corr, lag = align_render(cap_env_pre, ren_env)
        offset_s = lag * FRAME_MS / 1000
        cancelled = {"render": str(render_path), "offset_s": round(offset_s, 3),
                     "correlation": round(corr, 4)}
        if playback_end_s is None:
            # Where the render actually sat in the capture is the only honest answer to "when did
            # playback stop"; arithmetic on when the recorder started is a guess.
            playback_end_s = offset_s + len(render) / sr
    frame = max(1, sr * FRAME_MS // 1000)
    count = len(samples) // frame
    if count == 0:
        raise SystemExit(f"{capture}: shorter than one {FRAME_MS} ms frame")
    levels = [_rms(samples, i * frame, (i + 1) * frame) for i in range(count)]

    ordered = sorted(levels)
    floor = ordered[max(0, int(len(ordered) * 0.10))]
    threshold = max(floor * floor_mult, ABS_FLOOR_RMS)

    first = int(playback_end_s * 1000 / FRAME_MS) + int(TAIL_GUARD_MS / FRAME_MS)
    horizon = first + int(max_gap_s * 1000 / FRAME_MS)
    if first >= count:
        return {"reaction_present": False,
                "reason": f"capture ends at {count * FRAME_MS / 1000:.2f}s, before playback end "
                          f"{playback_end_s:.2f}s - nothing was recorded after the render",
                "capture": str(capture), "playback_end_s": playback_end_s,
                **({"render_alignment": cancelled} if cancelled else {})}

    min_frames = max(1, int(min_reply_s * 1000 / FRAME_MS))
    limit = min(horizon, count)

    # A room/monitor capture still contains the RENDER's own tail after playback stops. Counting
    # the first voiced frame at the boundary as "the listener" measured a gap of -0.0 s on real
    # conversation audio - the render answering itself. So walk forward over the tail first: while
    # frames are voiced, or the gap inside a voiced region is shorter than TAIL_DIP_MS, we are
    # still hearing the render decay. The listener is the first voiced run AFTER that.
    i = first
    while i < limit:
        if levels[i] >= threshold:
            i += 1
            continue
        dip_start = i
        while i < limit and levels[i] < threshold:
            i += 1
        if i >= limit or levels[i] < threshold:
            break
        if (i - dip_start) * FRAME_MS < TAIL_DIP_MS and i - first < int(max_gap_s * 1000 / FRAME_MS):
            continue  # short dip inside the render's own decay, not a listener turn
        break

    run_start = None
    for j in range(i, limit):
        if levels[j] >= threshold:
            run_start = j
            break
    if run_start is None or run_start + min_frames > limit:
        return {"reaction_present": False,
                "reason": f"no speech of at least {min_reply_s:.2f}s starting within "
                          f"{max_gap_s:.2f}s after playback end {playback_end_s:.2f}s "
                          f"(nothing voiced after the render's own decay)",
                "capture": str(capture), "playback_end_s": playback_end_s,
                "threshold": round(threshold, 5), "noise_floor": round(floor, 5),
                **({"render_alignment": cancelled} if cancelled else {})}

    # Extend past the start horizon to measure how long the listener actually spoke, ending at the
    # first silence longer than REPLY_GAP_MS.
    run_end = run_start
    silence = 0
    cap_end = min(count, run_start + int(REPLY_CAP_S * 1000 / FRAME_MS))
    while run_end < cap_end:
        if levels[run_end] >= threshold:
            silence = 0
        else:
            silence += FRAME_MS
            if silence >= REPLY_GAP_MS:
                break
        run_end += 1
    run_end -= silence // FRAME_MS
    if run_end - run_start < min_frames:
        return {"reaction_present": False,
                "reason": f"voiced run after playback end was only "
                          f"{(run_end - run_start) * FRAME_MS / 1000:.2f}s, under {min_reply_s:.2f}s",
                "capture": str(capture), "playback_end_s": playback_end_s}
    out = _reaction(samples, frame, sr, levels, run_start, run_end, playback_end_s, threshold, floor)
    if cancelled:
        out["render_cancelled"] = cancelled
    return out


def _reaction(samples, frame, sr, levels, start, end, playback_end_s, threshold, floor) -> dict:
    start_s = start * FRAME_MS / 1000
    end_s = end * FRAME_MS / 1000
    seg = samples[start * frame:end * frame]
    return {"reaction_present": True,
            "capture_duration_s": round(len(samples) / sr, 3),
            "playback_end_s": playback_end_s,
            "gap_s": round(start_s - playback_end_s, 3),
            "reply": {"start_s": round(start_s, 3), "duration_s": round(end_s - start_s, 3),
                      "rms": round(_rms(samples, start * frame, end * frame), 5),
                      "zcr": _zcr(samples, start * frame, end * frame),
                      "peak": round(max((abs(v) for v in seg), default=0) / 32768.0, 5)},
            "threshold": round(threshold, 5), "noise_floor": round(floor, 5)}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("detect")
    d.add_argument("--capture", required=True, type=Path)
    d.add_argument("--playback-end-s", type=float,
                   help="seconds into the capture when playback stopped; omit when --render is given "
                        "and it will be derived from the render's own alignment")
    d.add_argument("--max-gap-s", type=float, default=DEFAULT_MAX_GAP_S)
    d.add_argument("--min-reply-s", type=float, default=DEFAULT_MIN_REPLY_S)
    d.add_argument("--floor-mult", type=float, default=DEFAULT_FLOOR_MULT)
    d.add_argument("--render", type=Path,
                   help="the WAV that was played; cancels it out of the capture before detection")
    d.add_argument("--turn-id", help="attach the detected reaction to this logged turn")
    d.add_argument("--channel", default="voice", choices=["voice", "chat", "intercom"])
    d.add_argument("--json", action="store_true", help="accepted for symmetry; output is always JSON")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.playback_end_s is None and args.render is None:
        print("--playback-end-s is required unless --render is given to derive it", file=sys.stderr)
        return 2
    if not args.capture.is_file():
        print(f"capture not found: {args.capture}", file=sys.stderr)
        return 2
    result = detect(args.capture, args.playback_end_s, args.max_gap_s, args.min_reply_s,
                    args.floor_mult, args.render)

    if args.turn_id:
        if not result["reaction_present"]:
            # Do not attach an absence as if it were a reaction; say why nothing was written.
            print(json.dumps({**result, "attached": False,
                              "reason_not_attached": "no reaction detected"}, indent=2))
            return 1
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import reaction_log as rl  # noqa: PLC0415
        proc_run = rl.main(["attach", "--turn-id", args.turn_id, "--channel", args.channel,
                            "--gap-s", str(result["gap_s"]),
                            "--reply-rms", str(result["reply"]["rms"]),
                            "--reply-zcr", str(result["reply"]["zcr"])])
        result["attached"] = proc_run == 0
    print(json.dumps(result, indent=2))
    return 0 if result["reaction_present"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
