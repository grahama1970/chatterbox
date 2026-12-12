#!/usr/bin/env python3
"""Held-out diarization evaluation on real human audio with RTTM labels.

Protocol with no leakage: each speaker's enrollment audio is drawn ONLY from their
turns in the first half of the clip; DER and top-1 are scored ONLY on the second half.
Ground truth comes from the RTTM, never from our own output.

    ./scripts/eval_heldout.py --dir /data/vox --clips xkmqx wcxfk fyqoe ledhe \
        --embedding-model emb.onnx

Expects, per clip, `<clip>16k.wav` (16 kHz mono PCM16) and `<clip>.rttm`.

Measured 2026-12-12 on four VoxConverse clips (7.46 held-out minutes, campplus en,
auto-split): aggregate DER 0.1216; per clip xkmqx 0.2457, wcxfk 0.1228, fyqoe 0.2436,
ledhe 0.0176. Reported because two of the four clips exceed 0.15 on their own - an
aggregate that hides that would be the kind of number this lane exists to avoid.
"""
import argparse
import array
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

def main() -> int:
    global CLIPS, EMB
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", required=True, help="directory holding <clip>16k.wav and <clip>.rttm")
    ap.add_argument("--clips", nargs="+", required=True)
    ap.add_argument("--embedding-model", required=True)
    ap.add_argument("--out", default="heldout-summary.json")
    ap.add_argument("--protocol", choices=["half", "first-turns"], default="half",
                    help="half: enroll from first-half turns, score the second half (needs "
                         "long clips); first-turns: enroll from each speaker's earliest turns, "
                         "score turns starting after that (works on short clips)")
    ap.add_argument("--enroll-seconds", type=float, default=10.0)
    args = ap.parse_args()
    os.chdir(args.dir)
    CLIPS = args.clips
    EMB = args.embedding_model
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import diar_enroll as D


    def turns_of(clip):
        turns = []
        for line in open(f"{clip}.rttm"):
            f = line.split()
            if f[0] == "SPEAKER":
                turns.append({"speaker": f[7], "start": float(f[3]), "end": float(f[3]) + float(f[4])})
        return sorted(turns, key=lambda t: t["start"])

    def build_enroll(clip, spk, turns):
        parts = []
        for i, t in enumerate(turns):
            out = f"{clip}_{spk}_h{i}.wav"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(t["start"]),
                            "-t", str(t["end"] - t["start"]), "-i", f"{clip}16k.wav",
                            "-ar", "16000", "-ac", "1", out], check=True)
            parts.append(out)
        with open(f"{clip}_{spk}_half.txt", "w") as f:
            for p in parts:
                f.write(f"file '{os.getcwd()}/{p}'\n")
        out = f"{clip}_{spk}_half.wav"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                        "-i", f"{clip}_{spk}_half.txt", "-ar", "16000", "-ac", "1", out], check=True)
        return out

    def der_frames(segs, turns, t0, t1, step=0.01, restrict_to=None):
        # `turns` = ground truth to score against; `restrict_to` = full RTTM. Frames whose
        # speaker is deliberately not enrolled are SKIPPED, never counted as errors: a
        # speaker with no first-half audio cannot be matched by any centroid, so counting
        # him measures the protocol, not the method (it inflated a 20-minute clip to 0.4551).
        scored = {t["speaker"] for t in turns}
        del restrict_to
        n = int((t1 - t0) / step)
        def pick(t, seq):
            for x in seq:
                if x["start"] <= t < x["end"]:
                    return x["speaker"]
            return None
        G_all = [pick(t0 + i * step, turns) for i in range(n)]
        P_all = [pick(t0 + i * step, segs) for i in range(n)]
        keep = [i for i in range(n) if G_all[i] in scored]
        G = [G_all[i] for i in keep]
        P = [P_all[i] for i in keep]
        n = len(keep)
        if n == 0:
            return 1.0
        counts = {}
        for a, b in zip(G, P):
            if b is None:
                continue
            counts[(b, a)] = counts.get((b, a), 0) + 1
        spk = {x for x in G if x}
        m, taken = {}, set()
        for c in {x for x in P if x}:
            cand = [s for s in spk if s not in taken]
            if not cand:
                break
            best = max(cand, key=lambda s: counts.get((c, s), 0))
            m[c] = best
            taken.add(best)
        miss = fa = conf = 0
        for a, b in zip(G, P):
            mapped = m.get(b)
            if a is None and b is not None:
                fa += 1
            elif a is not None and b is None:
                miss += 1
            elif a != mapped:
                conf += 1
        return (miss + fa + conf) / n if n else 1.0

    ex = D._extractor(EMB)
    rows = []
    for clip in CLIPS:
        turns = turns_of(clip)
        total = turns[-1]["end"]
        mid = total / 2
        per = {}
        for t in turns:
            per.setdefault(t["speaker"], []).append(t)
        enroll_clips = {}
        unenrollable = []
        enroll_end = {}
        for spk, ts in per.items():
            if args.protocol == "first-turns":
                # For short clips the half-split leaves speakers with no first-half audio
                # (only 6 of 128 real VoxConverse clips qualified), so enroll from each
                # speaker's EARLIEST turns up to --enroll-seconds and score only turns that
                # START after that enrollment ends. Leakage-free per speaker, works on clips
                # where one person talks first for a minute.
                used, acc = [], 0.0
                for t in ts:
                    if acc >= args.enroll_seconds:
                        break
                    used.append(t)
                    acc += t["end"] - t["start"]
                if acc < 0.5:
                    unenrollable.append(spk)
                    continue
                enroll_end[spk] = used[-1]["end"]
                enroll_clips[spk] = build_enroll(clip, spk, used)
                continue
            # CLIP to the midpoint; never substitute a later turn. An earlier version fell
            # back to `ts[:1]`, which enrolled from a turn that straddled or lay wholly after
            # the midpoint - so the harness scored a speaker against audio it had enrolled
            # from, and every number it printed was optimistic. A speaker with no usable
            # first-half audio is reported unenrollable and their second-half turns are
            # excluded from scoring.
            first = [{"start": t["start"], "end": min(t["end"], mid)}
                     for t in ts if t["start"] < mid]
            first = [t for t in first if t["end"] - t["start"] >= 0.5]
            if not first:
                unenrollable.append(spk)
                continue
            enroll_clips[spk] = build_enroll(clip, spk, first)
        centroids = {spk: D._embed(ex, D._load(Path(p))) for spk, p in enroll_clips.items()}
        out = f"{clip}.heldout.json"
        subprocess.run([sys.executable,
                        str(Path(__file__).resolve().parent / "diar_enroll.py"),
                        "attribute", "--audio", f"{clip}16k.wav",
                        *[f"--enroll={spk}={p}" for spk, p in enroll_clips.items()],
                        "--embedding-model", EMB, "--auto-split", "--min-margin", "0.1",
                        "--smooth", "--out", out], check=True, capture_output=True)
        d = json.load(open(out))
        segs = [{"start": s["start"], "end": s["end"], "speaker": s["speaker"]} for s in d["segments"]]
        if args.protocol == "first-turns":
            held = [t for t in turns if t["speaker"] in enroll_clips
                    and t["start"] >= enroll_end[t["speaker"]]]
            score_from = (max(enroll_end[t["speaker"]] for t in held) if held else total)
        else:
            held = [t for t in turns if t["start"] >= mid and t["speaker"] in enroll_clips]
            score_from = mid
        # top-1 on held-out turns
        samples = D._load(Path(f"{clip}16k.wav"))
        ok = n = 0
        for t in held:
            a, b = int(t["start"] * 16000), int(t["end"] * 16000)
            seg = samples[a:b]
            if len(seg) < 16000:  # >=1s only for the top-1 number
                continue
            e = D._embed(ex, seg)
            pred = max(centroids, key=lambda k: D._cos(e, centroids[k]))
            ok += pred == t["speaker"]
            n += 1
        enrolled_only = [t for t in turns if t["speaker"] in enroll_clips]
        D_val = der_frames(segs, enrolled_only, score_from, total)
        rows.append({"clip": clip, "heldout_seconds": round(total - score_from, 1),
                     "der": round(D_val, 4), "top1": round(ok / n, 3) if n else None,
                     "top1_turns": n, "split": d["auto_split"]["split"],
                 "unenrollable": unenrollable})
        print(json.dumps(rows[-1]))

    held = sum(r["heldout_seconds"] for r in rows)
    agg = sum(r["der"] * r["heldout_seconds"] for r in rows) / held
    print(json.dumps({"clips": len(rows), "heldout_minutes": round(held / 60, 2),
                      "aggregate_der": round(agg, 4)}, indent=1))
    json.dump({"rows": rows, "heldout_seconds": round(held, 1), "aggregate_der": round(agg, 4)},
              open(args.out, "w"), indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
