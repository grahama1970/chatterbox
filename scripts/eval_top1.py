#!/usr/bin/env python3
"""Turn-level identity measurements for the diarization gate.

Two numbers this lane needed and could not get from segment accuracy:

  clean   - top-1 on NON-OVERLAPPED utterances only. A turn in which two people talk
            cannot belong to one centroid, so mixed audio caps any voiceprint; measuring
            it separately is the only honest way to state the ceiling.
            Measured 2026-12-12 on 10 real VoxConverse clips: 0.9947 over 188 held-out
            turns (ledhe, gtjow, fvhrk, dxbbt, iabca all 1.000; fxnwf 0.970).
  bakeoff - the same protocol per embedding backbone over the same turns, to show whether
            the remaining error is the model. Measured (all turns, overlap included):
            campplus_en 0.8837, wespeaker_r34 0.8811, titanet_small 0.8760,
            titanet_large 0.8760, eres2net_en 0.8708 - every backbone within 1.3 points,
            so the residual is the audio, not the backbone.

    ./scripts/eval_top1.py clean   --dir /data/vox --clips a b --embedding-model emb.onnx
    ./scripts/eval_top1.py bakeoff --dir /data/vox --clips a b

Expects `<clip>16k.wav` and `<clip>.rttm` per clip. Enrollment is each speaker's earliest
turns up to --enroll-seconds (clipped to the budget); scoring uses only turns that start
after that speaker's enrollment ends, so nothing enrolled is ever scored.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

BAKEOFF_MODELS = {
    "campplus_en": "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
    "eres2net_en": "3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx",
    "titanet_small": "nemo_en_titanet_small.onnx",
    "titanet_large": "nemo_en_titanet_large.onnx",
    "wespeaker_r34": "wespeaker_en_voxceleb_resnet34_LM.onnx",
}


def turns_of(clip: str) -> list[dict]:
    turns = []
    for line in open(f"{clip}.rttm"):
        f = line.split()
        if f[0] == "SPEAKER":
            turns.append({"speaker": f[7], "start": float(f[3]),
                          "end": float(f[3]) + float(f[4])})
    return sorted(turns, key=lambda t: t["start"])


def overlaps_any(turn: dict, all_turns: list[dict]) -> bool:
    return any(o["speaker"] != turn["speaker"] and o["start"] < turn["end"]
               and turn["start"] < o["end"] for o in all_turns)


def cut(clip: str, start: float, dur: float, out: str) -> str:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(start), "-t", str(dur),
                    "-i", f"{clip}16k.wav", "-ar", "16000", "-ac", "1", out], check=True)
    return out


def concat(parts: list[str], out: str) -> str:
    lst = out + ".txt"
    with open(lst, "w") as f:
        for p in parts:
            f.write(f"file '{p}'\n")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", lst, "-ar", "16000", "-ac", "1", out], check=True)
    return out


def measure(clip: str, ex, embed, load, cos, *, budget: float,
            clean_only: bool) -> tuple[int, int]:
    """Return (correct, tested) for one clip."""
    all_turns = turns_of(clip)
    per: dict[str, list[dict]] = {}
    for t in all_turns:
        per.setdefault(t["speaker"], []).append(t)
    centroids: dict[str, tuple[list[float], float]] = {}
    for spk, ts in per.items():
        pool = [t for t in ts if not (clean_only and overlaps_any(t, all_turns))]
        used, acc, parts = [], 0.0, []
        for i, t in enumerate(pool):
            if acc >= budget:
                break
            rem = budget - acc
            dur = min(rem, t["end"] - t["start"])
            parts.append(cut(clip, t["start"], dur, f"/tmp/evo_{clip}_{spk}_{i}.wav"))
            acc += dur
            used.append(t)
        if acc < 1.0 or not used:
            continue
        merged = concat(parts, f"/tmp/evo_{clip}_{spk}_all.wav")
        centroids[spk] = (embed(ex, load(Path(merged))), used[-1]["end"])

    ok = n = 0
    for spk, ts in per.items():
        if spk not in centroids:
            continue
        end = centroids[spk][1]
        for j, t in enumerate(ts):
            if t["start"] < end or (t["end"] - t["start"]) < 1.0:
                continue
            if clean_only and overlaps_any(t, all_turns):
                continue
            q = cut(clip, t["start"], t["end"] - t["start"], f"/tmp/evo_{clip}_{spk}_q{j}.wav")
            e = embed(ex, load(Path(q)))
            pred = max(centroids, key=lambda k: cos(e, centroids[k][0]))
            ok += pred == spk
            n += 1
    return ok, n


def run(clips: list[str], models: dict[str, str], *, budget: float,
        clean_only: bool) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import diar_enroll as D

    results = {}
    for name, path in models.items():
        ex = D._extractor(path)
        ok = n = 0
        per_clip = {}
        for clip in clips:
            ck, cn = measure(clip, ex, D._embed, D._load, D._cos,
                             budget=budget, clean_only=clean_only)
            per_clip[clip] = [ck, cn]
            ok += ck
            n += cn
        results[name] = {"top1": round(ok / n, 4) if n else None, "turns": n,
                         "per_clip": per_clip}
        print(json.dumps({"model": name, **results[name]}))
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["clean", "bakeoff"])
    ap.add_argument("--dir", required=True, help="directory with <clip>16k.wav and <clip>.rttm")
    ap.add_argument("--clips", nargs="+", required=True)
    ap.add_argument("--embedding-model", default=None,
                    help="required for clean; bakeoff uses BAKEOFF_MODELS")
    ap.add_argument("--enroll-seconds", type=float, default=10.0)
    ap.add_argument("--out", default="top1.json")
    args = ap.parse_args()

    os.chdir(args.dir)
    if args.mode == "clean":
        if not args.embedding_model:
            print("clean needs --embedding-model", file=sys.stderr)
            return 2
        if not Path(args.embedding_model).is_file():
            print(f"--embedding-model not found: {args.embedding_model}", file=sys.stderr)
            return 2
        models = {"clean": args.embedding_model}
        results = run(args.clips, models, budget=args.enroll_seconds, clean_only=True)
    else:
        models = {}
        for name, fname in BAKEOFF_MODELS.items():
            candidate = Path("/tmp/diar/emb") / fname
            if candidate.is_file():
                models[name] = str(candidate)
        if not models:
            print("bakeoff needs the backbone files under /tmp/diar/emb "
                  "(see BAKEOFF_MODELS for names)", file=sys.stderr)
            return 2
        results = run(args.clips, models, budget=args.enroll_seconds, clean_only=False)

    summary = {"mode": args.mode, "clips": args.clips,
               "enroll_seconds": args.enroll_seconds, "results": results}
    Path(args.out).write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: v["top1"] for k, v in results.items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
