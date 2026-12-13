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
import os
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
# Item 364. A 120 ms dip is exactly what the render's own decay produces, and accepting it as a turn boundary
# gave gap 0.304 (truth ~2.8 s) and gap 0.286 (no transcript at all) on 2026-12-12. A listener turn needs a
# longer silence than the decay's own dips, and the run that follows must recover a meaningful share of the
# level that was present right after playback stopped - otherwise it is the decay continuing, not somebody
# speaking.
REPLY_MIN_SILENCE_MS = 200
DECAY_RESIDUE_WINDOW_MS = 300
DECAY_RECOVERY_RATIO = 0.5
# Item 388: below this fraction of full scale a ratio between two levels is noise, not evidence.
DECAY_ASSERT_FLOOR = 0.002
# Item 391: MEASURED on this rig 2026-12-13 - a capture of pure digital silence gives a 10th-percentile frame RMS of
# exactly 0.00000, while the live room capture-01.wav gives 0.00049 and a deliberately quiet room (amp 60) gives
# 0.00082. A floor under this bound is therefore an input that is not hearing the room at all (muted, unplugged, wrong
# device), not a quiet room - and "no speech" for both sends an operator chasing the wrong problem.
DEAD_INPUT_FLOOR_RMS = 1e-5
# The listener's turn ends at the first silence longer than this, or at the measurement cap.
REPLY_GAP_MS = 400
REPLY_CAP_S = 30.0
# Transcription window: keep going across natural pauses, stop at a long one, never run unbounded.
# Measured on the known-text room capture: a natural 1.25 s pause inside one sentence exceeded a
# 1200 ms cut and the transcript stopped mid-sentence ("Right, that's the whole point, isn't it?").
# The cap below still bounds the window, so a longer pause tolerance cannot run away.
TRANSCRIBE_TAIL_MS = 2000
TRANSCRIBE_CAP_S = 25.0
# Item 351 measured where transcription stops working: peak >= 0.07 gave 0.018-0.158 WER across four room
# captures; peak 0.0177 gave 0.911. Storing a confident-looking sentence from a marginal capture would put
# plausible words next to a real measurement with nothing downstream able to tell them apart.
TRANSCRIPT_MIN_PEAK = 0.07

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wer import reference_sha256, wer  # noqa: E402  (the same arithmetic the row will carry, item 363)
# Acoustic decay after playback: measured loud-to-silent on the real monitor capture over ~0.2 s.
# How long after the clock's playback end the render's own audio can still be voiced. The clock stops when
# paplay returns, and the device pipeline carries roughly one calibrated buffer past that: measured 2026-12-12 on
# two captures that produced gaps of 0.286 s and 0.304 s where the reply actually began ~1.5 s and ~2.8 s later -
# the voiced run found at those offsets was the render finishing, not a person. 250 ms was shorter than that
# overshoot, so the guard skipped less than the tail lasted.
TAIL_GUARD_MS = 400
# Below this peak/floor ratio a capture has no usable signal (silence or a muted microphone).
MIN_DYNAMIC_RANGE = 4.0
# A render's presence must be demonstrated, not assumed: near-flat envelopes correlate by accident.
MIN_ALIGN_CORRELATION = 0.80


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
    """Return (normalized correlation, lag in frames) for the render's position in the capture.

    Prefers the EARLIEST strong peak, not the global maximum. Measured on a microphone capture whose
    render was partly suppressed by the speakerphone's echo canceller: the global maximum sat at a
    spurious lag of 5.16 s (correlation 0.685) and derived a playback_end past the end of the file,
    which then read as "nothing was recorded after the render". The render cannot start late and
    early: any lag within 2% of the best score is preferred if it comes first.
    """
    span = len(ren_env)
    scored: list[tuple[float, int]] = []
    for lag in range(0, max(1, len(cap_env) - span)):
        window = cap_env[lag:lag + span]
        num = sum(a * b for a, b in zip(window, ren_env))
        den = math.sqrt(sum(a * a for a in window) * sum(b * b for b in ren_env)) or 1.0
        scored.append((num / den, lag))
    if not scored:
        return (0.0, 0)
    best = max(c for c, _ in scored)
    if best <= 0:
        return (0.0, 0)
    for c, lag in scored:                      # first lag effectively as good as the best
        if c >= best * 0.98:
            return (c, lag)
    return (best, max(scored, key=lambda t: t[0])[1])


def dynamic_range(env: list[float]) -> float:
    """Peak frame RMS divided by the 10th-percentile frame RMS. Below ~4 there is nothing to hear."""
    ordered = sorted(env)
    floor = ordered[max(0, int(len(ordered) * 0.10))] or 1e-9
    return max(env) / floor


def transcribe_slice(samples: array.array, sr: int, start_s: float, duration_s: float,
                     model: str = "base.en", timeout_s: int = 240) -> dict:
    """Transcribe ONLY the reply region, in a fresh process.

    The render is excluded on purpose: transcribing the whole capture would attribute the clip's own
    words to the listener. One model per process keeps memory bounded and the timeout keeps a stuck
    model from holding the watcher.
    """
    import subprocess  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    f0, f1 = int(start_s * sr), int((start_s + duration_s) * sr)
    interp = os.environ.get("CHATTERBOX_WHISPER_PYTHON") or ""
    if not interp:
        venv_py = Path(__file__).resolve().parents[1] / ".venv" / "bin" / "python"
        interp = str(venv_py) if venv_py.is_file() else sys.executable
    slice_path = Path(tempfile.mkstemp(suffix=".wav", prefix="reply-")[1])
    try:
        with wave.open(str(slice_path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(array.array("h", samples[f0:f1]).tobytes())
        helper = Path(__file__).resolve().parent / "transcribe_reply.py"
        proc = subprocess.run([interp, str(helper), "--wav", str(slice_path),
                               "--model", model], capture_output=True, text=True, timeout=timeout_s)
        if proc.returncode != 0:
            return {"transcript_error": (proc.stderr or proc.stdout).strip()[:300]}
        return json.loads(proc.stdout)
    except subprocess.TimeoutExpired:
        return {"transcript_error": f"transcription exceeded {timeout_s}s"}
    finally:
        slice_path.unlink(missing_ok=True)


def reply_below_gate(out: dict) -> bool:
    """True when the reply's level cannot support a reliable transcript (item 351's measured gate)."""
    return (out.get("reply") or {}).get("peak", 0.0) < TRANSCRIPT_MIN_PEAK


def _bar_text(threshold: float | None, floor: float | None, floor_mult: float | None) -> str:
    """Item 389/390: the bar that judged, and WHICH term set it.

    On the real capture the absolute floor decides it (0.003) while the room's own floor x 4 only reaches 0.00195 -
    invisible from the threshold alone, and exactly what an operator needs when a quiet room reports nothing.
    """
    if threshold is None or floor is None or floor_mult is None:
        return "threshold not stated: this verdict is NOT reproducible from the message"
    rel = floor * floor_mult
    abs_floor = ABS_FLOOR_RMS          # never name a local `abs`: it shadows the builtin
    if abs_floor >= rel - 1e-12:
        winner = (f"ABSOLUTE FLOOR decides it ({abs_floor:g}); the noise floor x {floor_mult:g} would have been "
                  f"{rel:.5f}, i.e. the room sits {abs_floor - rel:.5f} under the absolute minimum")
    else:
        winner = (f"NOISE FLOOR x {floor_mult:g} decides it ({rel:.5f}); that is above the absolute floor "
                  f"{abs_floor:g}")
    return (f"threshold {threshold:.5f} = max(floor {floor:.5f} x {floor_mult:g}, ABS_FLOOR {abs_floor:g}); "
            f"{winner}"
            + ("" if abs(threshold - max(rel, abs_floor)) < 1e-9
               else " - DOES NOT MATCH the operands above: not reproducible"))


def _refusal_reason(decay_rejections: list[dict], capture_peak: float,
                    max_gap_s: float, playback_end_s: float,
                    threshold: float | None = None, floor: float | None = None,
                    floor_mult: float | None = None) -> str:
    """Item 388: name the level that was measured, in the unit it was measured in.

    _rms() returns 0..1, so these values are printed as-is. They used to be divided by 32768 a second time, which
    made every quoted level 1/32768 of the truth: the real capture-01.wav measures 0.0226 loudest-frame RMS and was
    reported as "peak 0.0000". A reader took that as silence.
    """
    first = decay_rejections[0]
    floor_note = ("; both window and residue are at the noise floor, so the decay comparison is not evidence"
                  if first.get("at_noise_floor") else "")
    # Item 389: state the bar and how it was derived, so the verdict is reproducible from the file plus this text
    # instead of having to re-derive the threshold. max(floor * mult, ABS_FLOOR) is printed with every operand.
    bar = _bar_text(threshold, floor, floor_mult)
    return (f"candidate rejected ({len(decay_rejections)} candidate(s); first at {first['at_s']:.2f}s; "
            f"CAPTURE peak {capture_peak:.4f}; candidate WINDOW peak {first['window_peak']:.5f} vs residue "
            f"{first['residue']:.5f}{floor_note}; {bar}) - no turn followed within {max_gap_s:.2f}s of playback "
            f"end {playback_end_s:.2f}s. A reply quieter than the render cannot be timed here.")


def detect(capture: Path, playback_end_s: float | None, max_gap_s: float, min_reply_s: float,
           floor_mult: float, render_path: Path | None = None, latency_s: float = 0.0,
           transcribe_model: str | None = None) -> dict:
    samples, sr = _load_mono(capture)
    frame = max(1, sr * FRAME_MS // 1000)
    count = len(samples) // frame
    if count == 0:
        raise SystemExit(f"{capture}: shorter than one {FRAME_MS} ms frame")
    levels = [_rms(samples, i * frame, (i + 1) * frame) for i in range(count)]
    capture_peak = max(levels) if levels else 0.0     # normalized frame RMS: no further division

    # Item 391, ordered correctly (independent review F1): the dead-input verdict must be reachable BEFORE the
    # render-alignment guards, which SystemExit on a flat capture. Otherwise a capture from a muted microphone with a
    # render supplied exits with "no audible audio ... check the microphone", and the specific dead-input verdict -
    # including the measured bound and the "this is not evidence the listener stayed silent" clause - never runs.
    if capture_peak < DEAD_INPUT_FLOOR_RMS:
        return {"reaction_present": False,
                "refusal_code": "input_dead_or_muted",
                "reason": (f"this capture's loudest frame is {capture_peak:.6f}, under the {DEAD_INPUT_FLOOR_RMS:g} "
                           f"bound measured on this rig (a digital-silence capture measures 0.000000 while the live "
                           f"room measures about 0.0005): the microphone is not hearing the room, so no reply could "
                           f"be detected whatever happened. Check the source device, its mute state and its level "
                           f"BEFORE re-running - this is not evidence that the listener stayed silent."),
                "capture": str(capture), "noise_floor": round(min(levels), 6),
                "capture_peak": round(capture_peak, 6),
                "dead_input_bound": DEAD_INPUT_FLOOR_RMS,
                "playback_end_s": playback_end_s,
                "rig_problem": True}

    cancelled = None
    if render_path is not None:
        render, rsr = _load_mono(render_path)
        if rsr != sr:
            raise SystemExit(f"render is {rsr} Hz but capture is {sr} Hz; resampling here would "
                             f"invent an alignment that does not match the room")
        ren_env = envelope(render, sr)
        cap_env_pre = envelope(samples, sr)
        span = dynamic_range(cap_env_pre)
        if span < MIN_DYNAMIC_RANGE:
            raise SystemExit(
                f"{capture}: no audible audio in this capture (peak/floor frame RMS = {span:.2f}, "
                f"needs >= {MIN_DYNAMIC_RANGE}). A nearly flat capture cannot prove an alignment, so "
                f"no reaction is reported rather than a spurious one - check the microphone is actually "
                f"hearing the room.")
        corr, lag = align_render(cap_env_pre, ren_env)
        if playback_end_s is None and corr < MIN_ALIGN_CORRELATION:
            raise SystemExit(
                f"{capture}: the render was not found in this capture (best envelope correlation "
                f"{corr:.3f} < {MIN_ALIGN_CORRELATION}). Either the microphone did not hear the clip "
                f"or the wrong render was given; refusing to guess playback_end.")
        offset_s = lag * FRAME_MS / 1000
        cancelled = {"render": str(render_path), "offset_s": round(offset_s, 3),
                     "correlation": round(corr, 4)}
        if playback_end_s is None:
            # Where the render actually sat in the capture is the only honest answer to "when did
            # playback stop"; arithmetic on when the recorder started is a guess.
            playback_end_s = offset_s + len(render) / sr
    ordered = sorted(levels)
    floor = ordered[max(0, int(len(ordered) * 0.10))]
    threshold = max(floor * floor_mult, ABS_FLOOR_RMS)
    # The floor (10th percentile) is 0.0 whenever a capture contains >=10% digital silence - which is normal: a
    # capture with speech then a long pause has floor 0 and is NOT dead. The capture's own loudest frame is the honest
    # signal, so the dead-input test uses that (three existing tests caught this the first time round).


    first = int(playback_end_s * 1000 / FRAME_MS) + int(TAIL_GUARD_MS / FRAME_MS)
    horizon = first + int(max_gap_s * 1000 / FRAME_MS)
    if first >= count:
        return {"reaction_present": False,
                "refusal_code": "capture_ends_before_playback",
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
    # Level of the decay residue: what the room was still carrying right after playback stopped. A candidate
    # reply that does not recover a meaningful share of this is the render fading, not a person.
    # Residue is measured FROM PLAYBACK END, not after the tail guard. Measuring it after the guard was wrong in
    # a way that made the whole ratio test inert: by then the tail has faded, so any quiet run "recovered" plenty
    # (measured 2026-12-12: a synthetic render-tail case reported reaction_present true with code None).
    residue_from = max(0, int(playback_end_s * 1000 / FRAME_MS))
    residue_end = min(count, residue_from + int(DECAY_RESIDUE_WINDOW_MS / FRAME_MS))
    residue = max(levels[residue_from:residue_end], default=0.0)

    i = first
    decay_rejections: list[dict] = []
    while i < limit:
        if levels[i] >= threshold:
            i += 1
            continue
        dip_start = i
        while i < limit and levels[i] < threshold:
            i += 1
        if i >= limit:
            break
        dip_ms = (i - dip_start) * FRAME_MS
        if dip_ms < max(TAIL_DIP_MS, REPLY_MIN_SILENCE_MS):
            continue  # too short to be a turn boundary: still inside the render's own decay
        run_peak = max(levels[i:min(i + int(1000 / FRAME_MS), count)], default=0.0)
        # Item 388: a ratio between two sub-LSB levels is not evidence of anything. Name it instead of asserting.
        # _rms() already returns 0..1, so these are compared in that unit and never divided again (item 388).
        below_floor = (run_peak < DECAY_ASSERT_FLOOR and (residue or 0) < DECAY_ASSERT_FLOOR)
        if residue and run_peak < DECAY_RECOVERY_RATIO * residue:
            decay_rejections.append({"at_s": round(i * FRAME_MS / 1000, 3),
                                     "silence_ms": dip_ms,
                                     "window_peak": round(run_peak, 5),
                                     "residue": round(residue, 5),
                                     "capture_peak": round(capture_peak, 5),
                                     "at_noise_floor": below_floor,
                                     "why": (f"both the candidate window ({run_peak:.5f}) and the decay "
                                             f"residue ({(residue or 0):.5f}) are under the "
                                             f"{DECAY_ASSERT_FLOOR:.4f} floor: this comparison is not evidence of "
                                             f"decay (the capture's own peak is {capture_peak:.4f})"
                                             if below_floor else
                                             f"window peak is under {DECAY_RECOVERY_RATIO:.1f}x the decay residue; "
                                             f"this is the render fading, not a turn")})
            continue  # keep looking for a later, real turn
        break

    run_start = None
    for j in range(i, limit):
        if levels[j] >= threshold:
            run_start = j
            break
    if run_start is None or run_start + min_frames > limit:
        if decay_rejections:
            return {"reaction_present": False,
                    # NOT "render_tail": measured 2026-12-12, the level of the capture 300 ms after the clock's
                    # playback end is 0.0019 on this rig - the render is already gone by then, so the ratio test
                    # cannot fire in a chain run. A code that cannot fire implies a check that does not exist, so
                    # the refusal is reported as no_voiced_run and decay_rejected carries the measurement.
                    "refusal_code": "no_voiced_run",
                    "reason": _refusal_reason(decay_rejections, capture_peak, max_gap_s, playback_end_s,
                                              threshold=threshold, floor=floor, floor_mult=floor_mult),
                    "capture": str(capture), "playback_end_s": playback_end_s,
                    "threshold": round(threshold, 5), "noise_floor": round(floor, 5),
                "threshold_derivation": {"floor_mult": floor_mult, "abs_floor_rms": ABS_FLOOR_RMS,
                                         "recomputed": round(max(floor * floor_mult, ABS_FLOOR_RMS), 5)},
                    "decay_rejected": decay_rejections,
                    "gap_uncertainty": "unmeasured: candidates were indistinguishable from render decay"}
        return {"reaction_present": False,
                "refusal_code": "no_voiced_run",
                "reason": f"no speech of at least {min_reply_s:.2f}s starting within "
                          f"{max_gap_s:.2f}s after playback end {playback_end_s:.2f}s "
                          f"(nothing voiced after the render's own decay; "
                          f"{_bar_text(threshold, floor, floor_mult)})",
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
                "refusal_code": "short_run",
                "reason": f"voiced run after playback end was only "
                          f"{(run_end - run_start) * FRAME_MS / 1000:.2f}s, under {min_reply_s:.2f}s",
                "capture": str(capture), "playback_end_s": playback_end_s}
    out = _reaction(samples, frame, sr, levels, run_start, run_end, playback_end_s, threshold, floor)
    if decay_rejections:
        out["decay_rejected"] = decay_rejections
    if transcribe_model and reply_below_gate(out):
        # Below the gate: keep the measurements, refuse the words, and say why on the row.
        peak = out["reply"]["peak"]
        out["transcript_skipped"] = {
            "reason": (f"capture peak {peak:.4f} below the {TRANSCRIPT_MIN_PEAK:.2f} gate; measured "
                       f"basis: peak >= 0.07 gave 0.018-0.158 WER, peak 0.0177 gave 0.911"),
            "peak": peak, "gate": TRANSCRIPT_MIN_PEAK}
    elif transcribe_model:
        reply = out["reply"]
        # A sentence contains pauses, and the measurement window ends at the FIRST 400 ms one. Scanning
        # forward from run_end therefore sits in that silence and stops immediately - measured: a 7.4 s
        # utterance transcribed as 2.1 s. Instead scan from the reply start to the last voiced frame,
        # stopping only after a LONG silence with nothing voiced since it.
        cap_end = min(count, run_start + int(TRANSCRIBE_CAP_S * 1000 / FRAME_MS))
        last_voiced = run_start
        i = run_start
        while i < cap_end:
            if levels[i] >= threshold:
                last_voiced = i
            elif (i - last_voiced) * FRAME_MS >= TRANSCRIBE_TAIL_MS:
                break
            i += 1
        span = max(reply["duration_s"], (last_voiced - run_start + 1) * FRAME_MS / 1000)
        out["transcript"] = transcribe_slice(samples, sr, reply["start_s"], span, transcribe_model)
        out["transcribed_span_s"] = round(span, 3)
    if latency_s:
        # The rig's own delay is not part of the listener's gap: measure it once with
        # calibrate_latency.sh and subtract it, so a reported gap is what the person experienced.
        out["gap_raw_s"] = out["gap_s"]
        out["gap_s"] = round(out["gap_s"] - latency_s, 3)
        out["latency_s"] = latency_s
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
    d.add_argument("--transcribe", nargs="?", const="base.en", default=None, metavar="MODEL",
                   help="also transcribe the reply slice with local faster-whisper (default base.en)")
    d.add_argument("--latency-s", type=float, default=0.0,
                   help="rig latency from calibrate_latency.sh, subtracted from the reported gap")
    d.add_argument("--render", type=Path,
                   help="the WAV that was played; cancels it out of the capture before detection")
    d.add_argument("--turn-id", help="attach the detected reaction to this logged turn")
    d.add_argument("--reference-text", default=None,
                   help="what the speaker is known to have said; stores content_wer and the reference hash")
    d.add_argument("--clock-measured", choices=["true", "false"], default=None,
                   help="whether the capture clock was measured (item 353) rather than assumed")
    d.add_argument("--recorder-lost-s", type=float, default=None,
                   help="seconds the recorder lost against wall time, recorded with the reaction")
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
                    args.floor_mult, args.render, args.latency_s, args.transcribe)
    # Carry the clock facts into the result so the attach step can store them on the row. Without this the
    # receipt claimed clock_measured=True while the stored reaction had clock_measured=None (measured
    # 2026-12-12): a receipt is not evidence if the row it describes disagrees with it.
    # The quality number belongs ON THE ROW. A transcript without its score asks the next reader to trust that
    # somebody checked once; item 363 exists because that check lived in a one-off script under /tmp.
    _ref = getattr(args, "reference_text", None)
    if _ref and (result.get("transcript") or {}).get("text"):
        result["content_wer"] = round(wer(_ref, result["transcript"]["text"]), 3)
        result["reference_sha256"] = reference_sha256(_ref)
    elif _ref:
        result["content_wer"] = None          # a reference with no transcript scores nothing; never 0.0
        result["reference_sha256"] = reference_sha256(_ref)

    result["clock_measured"] = (None if getattr(args, "clock_measured", None) is None
                                else args.clock_measured == "true")
    result["recorder_lost_s"] = getattr(args, "recorder_lost_s", None)

    if args.turn_id:
        if not result["reaction_present"]:
            # Do not attach an absence as if it were a reaction; say why nothing was written.
            print(json.dumps({**result, "attached": False,
                              "reason_not_attached": "no reaction detected"}, indent=2))
            return 1
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import reaction_log as rl  # noqa: PLC0415
        saved = sys.argv
        import io
        import contextlib
        # reaction_log prints its own JSON; swallow it so this command emits ONE document.
        _buf = io.StringIO()
        sys.argv = ["reaction_log.py", "attach", "--turn-id", args.turn_id,
                    "--channel", args.channel, "--gap-s", str(result["gap_s"]),
                    "--reply-rms", str(result["reply"]["rms"]),
                    "--reply-zcr", str(result["reply"]["zcr"])] + (
                    ["--transcript", (result.get("transcript") or {}).get("text"),
                     "--transcript-model", (result.get("transcript") or {}).get("model")]
                    if (result.get("transcript") or {}).get("text") else []) + [
                    "--transcript-peak", str((result.get("reply") or {}).get("peak")),
                    "--transcript-gate", str(TRANSCRIPT_MIN_PEAK)] + (
                    ["--clock-measured", "true"] if result.get("clock_measured") else
                    (["--clock-measured", "false"] if result.get("clock_measured") is False else [])) + (
                    ["--recorder-lost-s", str(result["recorder_lost_s"])]
                    if result.get("recorder_lost_s") is not None else []) + (
                    ["--content-note", result["transcript_skipped"]["reason"]]
                    if result.get("transcript_skipped") else []) + (
                    ["--content-wer", str(result["content_wer"]),
                     "--reference-sha256", result["reference_sha256"]]
                    if result.get("content_wer") is not None else [])
        try:
            with contextlib.redirect_stdout(_buf):
                proc_run = rl.main()
        finally:
            sys.argv = saved
        result["attach_receipt"] = _buf.getvalue().strip()[:600]
        result["attached"] = proc_run == 0
    print(json.dumps(result, indent=2))
    return 0 if result["reaction_present"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
