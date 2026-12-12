#!/usr/bin/env python3
"""Transcribe one short audio slice with local faster-whisper. One model per process, on purpose.

Item 348: the reaction log records gap, rms and zcr - numbers nobody can read or train on. This turns
the reply region into words so a reaction is content, not just energy.

Contract:
  * faster-whisper ONLY (local CTranslate2). No OpenAI API, no openai-whisper, no whisperx.
  * One model per process: the model is loaded once, used once, and the process exits. Callers bound it
    with an explicit timeout instead of sharing a long-lived model across many slices.
  * The caller passes the REPLY slice, not the whole capture: transcribing the render together with the
    reply would attribute the clip's words to the listener.

  transcribe_reply.py --wav reply.wav [--model base.en] [--language en]
  -> {"text": ..., "language": ..., "model": ..., "duration_s": ..., "segments": n}
"""
from __future__ import annotations

import argparse
import json
import sys
import wave
from pathlib import Path

DEFAULT_MODEL = "base.en"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--wav", required=True, type=Path)
    ap.add_argument("--model", default=DEFAULT_MODEL,
                    help="faster-whisper model name; base.en is cached locally and is enough for "
                         "short replies")
    ap.add_argument("--language", default=None, help="force a language; omit to let the model detect")
    args = ap.parse_args(argv)

    if not args.wav.is_file():
        print(f"audio not found: {args.wav}", file=sys.stderr)
        return 2
    with wave.open(str(args.wav), "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            print(f"{args.wav}: needs 16-bit mono PCM (got {w.getsampwidth() * 8}-bit, "
                  f"{w.getnchannels()} channel(s))", file=sys.stderr)
            return 2
        duration = w.getnframes() / w.getframerate()

    try:
        from faster_whisper import WhisperModel  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415
    except ImportError as exc:
        print(f"missing dependency for transcription: {exc}", file=sys.stderr)
        return 3

    # Decode here and hand the model a float32 array. Passing a PATH makes faster-whisper call PyAV's
    # decode_audio, and the installed PyAV (19.x) rejects the `metadata_errors` kwarg that
    # faster-whisper 1.2.1 still passes - a dependency break, not an audio problem. Decoding 16-bit
    # mono PCM ourselves removes av from the path entirely and keeps the transform auditable.
    with wave.open(str(args.wav), "rb") as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0
        src_rate = w.getframerate()
    if src_rate != 16000:
        target = int(round(len(pcm) * 16000 / src_rate))
        pcm = np.interp(np.linspace(0, len(pcm) - 1, target).astype("float64"),
                        np.arange(len(pcm)), pcm).astype("float32")

    # CPU int8: bounded memory, no GPU contention with the voice service on :8018.
    model = WhisperModel(args.model, device="cpu", compute_type="int8")
    segments, info = model.transcribe(pcm, language=args.language, vad_filter=True, beam_size=1)
    pieces = [seg.text.strip() for seg in segments]
    text = " ".join(p for p in pieces if p).strip()
    print(json.dumps({"text": text, "language": getattr(info, "language", None),
                      "model": args.model, "duration_s": round(duration, 3),
                      "segments": len(pieces)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
