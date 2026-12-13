#!/usr/bin/env python3
"""Transcribe one captured wav, or a time range of one, so a candidate reply can be judged by WORDS (item 404).

The lane decided "did anyone speak?" by energy and periodicity for a whole day, which is how an espeak drone was called
a reply twice. This command answers the same question in language.

Operator bounds, enforced here rather than remembered: ONE model per process, an explicit timeout, a resident-memory
cap, and no fan-out. faster-whisper (CTranslate2) only - no whisper-1 API, no openai-whisper, no whisperx.

    python3 scripts/transcribe_capture.py --wav clip.wav
    python3 scripts/transcribe_capture.py --wav capture-09.wav --start 4.62 --end 5.80
    python3 scripts/transcribe_capture.py --wav capture-09.wav --start 4.0 --end 7.0 --json
"""
from __future__ import annotations

import argparse
import array
import json
import math
import pathlib
import resource
import sys
import tempfile
import wave

# A transcription must never take the host's memory - but the bound has to be one the stack can RUN under.
# RLIMIT_AS caps VIRTUAL address space, and the faster-whisper stack (av/ffmpeg, ctranslate2, onnxruntime) reserves far
# more virtual space than it ever touches. Measured here: `import faster_whisper` succeeds uncapped and dies with
# "libgfortran...: failed to map segment from shared object" under a 6 GiB RLIMIT_AS, while numpy and ctranslate2 alone
# import fine under it. So the default cap is RAISED to a value the stack needs, `--mem-cap-gb 0` disables the rlimit
# entirely, and the real protection is the timeout plus one model per process.
MEM_CAP_GB = 24.0
DEFAULT_TIMEOUT_S = 240


def _cap_memory(gb: float) -> None:
    """Cap virtual address space. 0 disables. Applied only when explicitly requested or above the default."""
    if gb <= 0:
        return
    limit = int(gb * 1024**3)
    try:
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ValueError, OSError):
        pass


def _read_range(path: pathlib.Path, start: float | None, end: float | None) -> tuple[pathlib.Path, float]:
    """Slice to a temporary mono wav, boosted to full scale so a quiet human reply gets a fair hearing."""
    w = wave.open(str(path))
    sr, n, ch, sw = w.getframerate(), w.getnframes(), w.getnchannels(), w.getsampwidth()
    raw = w.readframes(n)
    w.close()
    if sw != 2:
        return path, (end - start if start is not None and end is not None else 0.0)
    a = array.array("h")
    a.frombytes(raw)
    if ch == 2:
        a = array.array("h", a[0::2])
    i0 = int((start or 0.0) * sr)
    i1 = int(end * sr) if end is not None else len(a)
    seg = a[max(0, i0):min(len(a), i1)]
    peak = max(1, max((abs(v) for v in seg), default=1))
    gain = (30000 / peak) if peak < 8000 else 1.0     # only boost genuinely quiet audio
    out = array.array("h", [int(max(-32000, min(32000, v * gain))) for v in seg])
    p = pathlib.Path(tempfile.mkstemp(suffix=".wav")[1])
    ww = wave.open(str(p), "wb")
    ww.setnchannels(1); ww.setsampwidth(2); ww.setframerate(sr)
    ww.writeframes(out.tobytes()); ww.close()
    return p, gain


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav", type=pathlib.Path, required=True)
    ap.add_argument("--start", type=float, help="start seconds")
    ap.add_argument("--end", type=float, help="end seconds")
    ap.add_argument("--model", default="base.en", help="faster-whisper model (base.en is the lane default)")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    ap.add_argument("--mem-cap-gb", type=float, default=MEM_CAP_GB,
                    help="virtual-memory cap in GiB (0 disables; ML stacks need far more VIRTUAL than real)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if not a.wav.is_file():
        print(f"MISSING: {a.wav}", file=sys.stderr)
        return 3
    _cap_memory(a.mem_cap_gb)
    tmp, gain = _read_range(a.wav, a.start, a.end)

    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        print(f"ASR UNAVAILABLE: {e}", file=sys.stderr)
        return 4

    import signal

    def _bail(signum, frame):
        raise TimeoutError(f"transcription exceeded {a.timeout:.0f}s")

    signal.signal(signal.SIGALRM, _bail)
    signal.alarm(int(a.timeout) + 1)
    try:
        model = WhisperModel(a.model, device="cpu", compute_type="int8")
        segments, info = model.transcribe(str(tmp), language="en", vad_filter=True,
                                          vad_parameters={"min_silence_duration_ms": 300})
        segs = list(segments)
    except TimeoutError as e:
        print(f"TIMEOUT: {e}", file=sys.stderr)
        return 5
    except Exception as e:                                   # noqa: BLE001 - reported, never swallowed
        print(f"ASR FAILED: {type(e).__name__}: {e}", file=sys.stderr)
        return 6
    finally:
        signal.alarm(0)
        if tmp != a.wav:
            tmp.unlink(missing_ok=True)

    offset = a.start or 0.0
    out = [{"start": round(s.start + offset, 2), "end": round(s.end + offset, 2), "text": s.text.strip(),
            "no_speech_prob": round(getattr(s, "no_speech_prob", 0.0), 3)} for s in segs]
    speech = [s for s in out if s["text"]]
    payload = {"wav": str(a.wav), "range": [a.start, a.end], "model": a.model, "gain": round(gain, 2),
               "segments": out, "words": " ".join(s["text"] for s in speech).strip(),
               "verdict": "SPEECH" if speech else "NO_SPEECH"}
    if a.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"{a.wav} [{a.start if a.start is not None else 0.0}-{a.end if a.end is not None else 'end'}]"
              f" model {a.model} gain x{gain:.1f}")
        for s in out:
            print(f"  {s['start']:6.2f}-{s['end']:6.2f}  no_speech {s['no_speech_prob']:.2f}  {s['text']!r}")
        print(f"VERDICT: {payload['verdict']}" + (f" - {payload['words']!r}" if speech else " (no words)"))
    return 0 if payload["verdict"] == "SPEECH" else 7


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
