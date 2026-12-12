#!/usr/bin/env python3
"""Attribute speech to KNOWN voices by enrollment, not by clustering.

Measured 2026-12-12 (chatterbox lane, RTX A5000): on a 16.5 s clip built from our
own three voices, unsupervised diarization (sherpa-onnx + pyannote segmentation-3.0
+ 3dspeaker eres2net) collapses embry and jordan into ONE cluster at every threshold
tried (0.5/0.4/0.3/0.2/0.1) and even with `num_clusters=3` forced: DER 0.235, always
2 clusters. The same embeddings, assigned by cosine similarity to ENROLLED reference
clips, identified all 5 segments correctly (5/5, margins >= 0.69 between the right
speaker and the runner-up).

That is not a defect of the diarizer: clustering has to discover how many speakers
exist. We already know - every voice in the stack has a reference clip - so identity
should be a lookup, and segmentation is the only thing that needs discovering.

    ./scripts/diar_enroll.py attribute --audio conv.wav \
        --enroll embry=/data/embry_ref.wav --enroll alex=/work/voices/... \
        --out receipt.json
    ./scripts/diar_enroll.py attribute --audio conv.wav --ground-truth gt.json

Ground truth (optional) is {"turns": [{"speaker": "...", "start": s, "end": e}, ...]};
with it the receipt carries per-segment correctness and overall accuracy.

Requires: sherpa-onnx, the pyannote segmentation model and an embedding model on disk
(paths via --segmentation-model/--embedding-model, or SHERPA_* env). Everything is
local; no credential and no network call at run time.
"""
from __future__ import annotations

import argparse
import array
import json
import math
import os
import sys
import time
import wave
from pathlib import Path

SR = 16000
DEFAULT_SEG = os.environ.get(
    "SHERPA_PYANNOTE_SEG",
    "/tmp/diar/sherpa-onnx-pyannote-segmentation-3-0/model.onnx")
DEFAULT_EMB = os.environ.get(
    "SHERPA_EMBEDDING", "/tmp/diar/emb.onnx")


def _load(path: Path) -> list[float]:
    with wave.open(str(path), "rb") as w:
        if w.getframerate() != SR or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise SystemExit(
                f"{path}: need 16 kHz mono PCM16 (got {w.getframerate()} Hz, "
                f"{w.getnchannels()}ch, {w.getsampwidth()*8}bit). "
                f"Convert with: ffmpeg -i in.wav -ar 16000 -ac 1 out.wav")
        a = array.array("h")
        a.frombytes(w.readframes(w.getnframes()))
    return [v / 32768.0 for v in a]


def _extractor(emb_model: str):
    import sherpa_onnx
    return sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=emb_model))


def _embed(extractor, samples: list[float]) -> list[float]:
    stream = extractor.create_stream()
    stream.accept_waveform(SR, samples)
    stream.input_finished()
    if not extractor.is_ready(stream):
        raise SystemExit("embedding extractor refused a segment (too short?)")
    return extractor.compute(stream)


def _cos(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return -1.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def _segments(audio: Path, seg_model: str, *, min_on: float, min_off: float) -> list[dict]:
    """Speech regions only. Boundaries come from segmentation; identity is ours."""
    import sherpa_onnx
    cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=seg_model)),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=DEFAULT_EMB),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=1, threshold=0.5),
        min_duration_on=min_on, min_duration_off=min_off)
    diar = sherpa_onnx.OfflineSpeakerDiarization(cfg)
    if diar.sample_rate != SR:
        raise SystemExit(f"unexpected diarizer sample rate {diar.sample_rate}")
    samples = _load(audio)
    if len(samples) < SR:
        raise SystemExit(f"{audio}: shorter than one second")
    result = diar.process(samples).sort_by_start_time()
    return [{"start": round(s.start, 3), "end": round(s.end, 3)} for s in result]


def _truth_at(gt: dict, t: float) -> str | None:
    for turn in gt.get("turns") or []:
        if turn["start"] <= t < turn["end"]:
            return turn.get("speaker")
    return None


def cmd_attribute(args) -> int:
    # Validate the request BEFORE importing/loading anything heavy: a refused request
    # must fail on a machine that does not even have sherpa-onnx installed, and must
    # never come back as a traceback from a missing file.
    pairs: list[tuple[str, Path]] = []
    for spec in args.enroll:
        if "=" not in spec:
            print(f"--enroll needs NAME=PATH (got {spec!r})", file=sys.stderr)
            return 2
        name, path = spec.split("=", 1)
        if not name.strip() or not path.strip():
            print(f"--enroll needs a non-empty NAME and PATH (got {spec!r})", file=sys.stderr)
            return 2
        pairs.append((name.strip(), Path(path.strip())))
    if not pairs:
        print("at least one --enroll NAME=PATH is required: attribution by enrollment "
              "needs the centroids it is attributing to", file=sys.stderr)
        return 2

    # Shape validated above (no I/O); now the files. Still before any model import.
    audio = Path(args.audio)
    if not audio.is_file():
        print(f"--audio not found: {audio}", file=sys.stderr)
        return 2
    for name, clip in pairs:
        if not clip.is_file():
            print(f"--enroll {name}: reference clip not found: {clip}", file=sys.stderr)
            return 2

    extractor = _extractor(args.embedding_model)
    enroll: dict[str, list[float]] = {}
    for name, path in pairs:
        enroll[name] = _embed(extractor, _load(path))

    t0 = time.time()
    segs = _segments(audio, args.segmentation_model,
                     min_on=args.min_duration_on, min_off=args.min_duration_off)
    truth_doc = json.loads(args.ground_truth.read_text()) if args.ground_truth else None
    samples = _load(audio)
    rows, correct, scored = [], 0, 0
    for seg in segs:
        region = samples[int(seg["start"] * SR):int(seg["end"] * SR)]
        if len(region) < SR // 2:
            continue
        emb = _embed(extractor, region)
        scores = {name: _cos(emb, c) for name, c in enroll.items()}
        pred = max(scores, key=scores.get)
        ranked = sorted(scores.values(), reverse=True)
        margin = ranked[0] - ranked[1] if len(ranked) > 1 else None
        row = {**seg, "speaker": pred,
               "scores": {k: round(v, 3) for k, v in scores.items()},
               "margin": round(margin, 3) if margin is not None else None}
        if truth_doc is not None:
            truth = _truth_at(truth_doc, (seg["start"] + seg["end"]) / 2)
            row["truth"] = truth
            row["correct"] = pred == truth
            scored += 1
            correct += bool(row["correct"])
        rows.append(row)

    elapsed = time.time() - t0
    audio_s = len(samples) / SR
    receipt = {
        "schema": "chatterbox_speak.diar_enroll.v1",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "method": "enrollment-attribution",
        "audio": str(args.audio),
        "audio_seconds": round(audio_s, 3),
        "enrolled": sorted(enroll),
        "segments": rows,
        "segment_count": len(rows),
        "accuracy": round(correct / scored, 4) if scored else None,
        "scored_segments": scored,
        "min_margin": min((r["margin"] for r in rows if r["margin"] is not None), default=None),
        "elapsed_seconds": round(elapsed, 3),
        "realtime_factor": round(elapsed / audio_s, 3) if audio_s else None,
        "boundary": ("identity comes from the enrolled reference clips; only speech "
                     "boundaries come from segmentation. Unenrolled speakers are forced "
                     "onto the nearest enrolled voice - treat low margins as unknown."),
    }
    out = args.out or Path(str(Path(args.audio).with_suffix("")) + ".diar-enroll.json")
    out.write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps({k: receipt[k] for k in
                      ("schema", "segment_count", "accuracy", "min_margin",
                       "elapsed_seconds", "realtime_factor")} |
                     {"out": str(out)}, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("attribute", help="attribute speech regions to enrolled voices")
    a.add_argument("--audio", required=True, type=Path, help="16 kHz mono PCM16 WAV")
    a.add_argument("--enroll", action="append", default=[],
                   metavar="NAME=PATH", help="reference clip for a known voice (repeatable)")
    a.add_argument("--ground-truth", type=Path,
                   help='optional {"turns":[{"speaker","start","end"}]} to score accuracy')
    a.add_argument("--segmentation-model", default=DEFAULT_SEG)
    a.add_argument("--embedding-model", default=DEFAULT_EMB)
    a.add_argument("--min-duration-on", type=float, default=0.2)
    a.add_argument("--min-duration-off", type=float, default=0.25)
    a.add_argument("--out", type=Path)
    a.set_defaults(func=cmd_attribute)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
