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
PCM16_BYTES_PER_SAMPLE = 2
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
    try:
        import sherpa_onnx
    except ImportError as exc:
        # A missing dependency is a refused request, not a traceback: the caller
        # should learn what is missing and how this half still works without it.
        print(f"refused: sherpa-onnx is not installed here ({exc}). "
              f"Request validation still runs; run the model paths from the "
              f"environment that has sherpa-onnx.", file=sys.stderr)
        raise SystemExit(2)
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


def _segments(audio: Path, seg_model: str, emb_model: str, *,
              min_on: float, min_off: float) -> list[dict]:
    """Speech regions only. Boundaries come from segmentation; identity is ours."""
    import sherpa_onnx
    cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=seg_model)),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=emb_model),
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


def _pcm_windows(pcm: bytes, window_s: float) -> list[bytes]:
    """Split raw PCM16 mono into fixed windows, dropping a trailing runt."""
    step = int(SR * window_s) * 2
    return [pcm[i:i + step] for i in range(0, len(pcm) - step + 1, step)]


def _read_file_pcm(audio: Path) -> bytes:
    with wave.open(str(audio), "rb") as w:
        if w.getframerate() != SR or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise SystemExit(
                f"{audio}: need 16 kHz mono PCM16 (got {w.getframerate()} Hz, "
                f"{w.getnchannels()}ch, {w.getsampwidth()*8}bit)")
        return w.readframes(w.getnframes())


def _read_socket_pcm(path: str, seconds: float) -> bytes:
    """Drain a PCM tap for a bounded TIME and a bounded BYTE COUNT.

    The byte cap is not cosmetic: bounding only by time let a fast tap grow the buffer
    to 2.8 GB in three seconds (measured by an independent reviewer), because the loop
    had no upper bound on how much could arrive before the deadline.
    """
    import socket
    import time as _t
    max_bytes = int(SR * PCM16_BYTES_PER_SAMPLE * seconds)
    buf, deadline = bytearray(), _t.time() + seconds
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(max(0.2, min(2.0, seconds)))
    try:
        sock.connect(path)
        while _t.time() < deadline and len(buf) < max_bytes:
            try:
                data = sock.recv(min(65536, max_bytes - len(buf)))
            except socket.timeout:
                break
            if not data:
                break
            buf.extend(data)
    except PermissionError as exc:
        raise SystemExit(
            f"cannot read {path}: {exc}. The tap is container-owned (mode 660); the "
            f"consumer must run in that namespace or join its group.") from exc
    finally:
        sock.close()
    return bytes(buf)


def _split_on_change(samples: list[float], start: float, end: float,
                     *, threshold: float, hop: float = 0.35,
                     win: float = 0.7, min_len: float = 0.7,
                     centroids: dict[str, list[float]] | None = None,
                     min_disagreement: float = 0.0) -> list[tuple[float, float]]:
    """Split one speech region where the VOICEPRINT changes.

    The measured failure this addresses: region-based segmentation emits one label for a
    stretch in which two people alternate, so the label is wrong for however long the
    other person talks (on a real broadcast clip that was 10,688 of 11,252 error frames,
    with miss/false-alarm near zero). Detecting the change point - a cosine drop between
    neighbouring windows - splits exactly those regions.
    """
    if end - start < min_len * 2:
        return [(start, end)]
    marks = []
    t = start
    prev = None
    while t + win <= end:
        seg = samples[int(t * SR):int((t + win) * SR)]
        if len(seg) < SR // 2:
            break
        cur = _embed(_SPLIT_EXTRACTOR[0], seg)
        if prev is not None and _cos(prev, cur) < threshold:
            marks.append(t + win / 2)
        prev = cur
        t += hop
    if not marks:
        return [(start, end)]
    if centroids and min_disagreement > 0:
        # GUARD, measured: splitting is not free. On a clip whose regions were already
        # correct, splitting fragments them (4 -> 59 regions) and the fragments get
        # mislabelled, taking DER from 0.1237 to 0.3866. So split a region only when its
        # probes actually disagree about who is speaking - a criterion that needs no
        # ground truth and fails closed (no disagreement -> keep the region whole).
        labels = []
        t = start
        while t + win <= end:
            seg = samples[int(t * SR):int((t + win) * SR)]
            if len(seg) < SR // 2:
                break
            emb = _embed(_SPLIT_EXTRACTOR[0], seg)
            labels.append(max(centroids, key=lambda n: _cos(emb, centroids[n])))
            t += hop
        if labels:
            top = max(set(labels), key=labels.count)
            disagreement = 1.0 - labels.count(top) / len(labels)
            if disagreement < min_disagreement:
                return [(start, end)]
    bounds = [start]
    for m in marks:
        if m - bounds[-1] >= min_len:
            bounds.append(m)
    bounds.append(end)
    return [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)
            if bounds[i + 1] - bounds[i] >= min_len]


_SPLIT_EXTRACTOR: list = [None]


def _region_instability(samples: list[float], segs: list[dict],
                        centroids: dict[str, list[float]], extractor,
                        *, hop: float = 0.4, win: float = 0.7) -> float | None:
    """Fraction of probe windows whose best speaker disagrees with their region's best.

    This is the signal that separates "one long quiet turn" from "one long region that
    actually contains two speakers", using nothing but the enrolled centroids.
    """
    dis = tot = 0
    for seg in segs:
        a, b = seg["start"], seg["end"]
        region = samples[int(a * SR):int(b * SR)]
        if len(region) < SR // 2:
            continue
        whole = _embed(extractor, region)
        ref = max(centroids, key=lambda n: _cos(whole, centroids[n]))
        t = a
        while t + win <= b:
            chunk = samples[int(t * SR):int((t + win) * SR)]
            if len(chunk) >= SR // 2:
                emb = _embed(extractor, chunk)
                if max(centroids, key=lambda n: _cos(emb, centroids[n])) != ref:
                    dis += 1
                tot += 1
            t += hop
    return round(dis / tot, 3) if tot else None


def _refuse(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def cmd_stream(args) -> int:
    """Attribute a PCM stream window by window: the live-path shape.

    This is the RTSTT integration contract without needing a microphone: whatever
    produces 16 kHz mono PCM16 (the listener's tap, a file, a pipe) is consumed in
    short windows, and each window is attributed to an enrolled voice. Latency is
    measured per window, because the question is not "can it attribute" but "can it
    attribute inside a turn".
    """
    import time as _t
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
        return _refuse("at least one --enroll NAME=PATH is required")
    if not (args.window_seconds > 0):
        return _refuse(f"--window-seconds must be > 0 (got {args.window_seconds})")
    if args.socket and not args.socket.strip():
        return _refuse("--socket needs a path")
    for name, clip in pairs:
        if not clip.is_file():
            print(f"--enroll {name}: reference clip not found: {clip}", file=sys.stderr)
            return 2
    if args.socket:
        if not Path(args.socket).exists():
            return _refuse(f"--socket not found: {args.socket}")
        if not (args.seconds > 0):
            return _refuse(f"--seconds must be > 0 (got {args.seconds})")
        pcm = _read_socket_pcm(args.socket, args.seconds)
        source = f"socket:{args.socket}"
    else:
        if not args.audio or not Path(args.audio).is_file():
            print(f"--audio not found: {args.audio}", file=sys.stderr)
            return 2
        pcm = _read_file_pcm(Path(args.audio))
        source = f"file:{args.audio}"

    extractor = _extractor(args.embedding_model)
    centroids = {name: _embed(extractor, _load(clip)) for name, clip in pairs}

    import array as _array
    events, latencies = [], []
    for i, window in enumerate(_pcm_windows(pcm, args.window_seconds), start=1):
        a = _array.array("h")
        a.frombytes(window)
        samples = [v / 32768.0 for v in a]
        t0 = _t.perf_counter()
        emb = _embed(extractor, samples)
        scores = {name: _cos(emb, c) for name, c in centroids.items()}
        pred = max(scores, key=scores.get)
        ranked = sorted(scores.values(), reverse=True)
        latency_ms = (_t.perf_counter() - t0) * 1000
        latencies.append(latency_ms)
        events.append({
            "window": i,
            "start": round((i - 1) * args.window_seconds, 3),
            "end": round(i * args.window_seconds, 3),
            "speaker": pred,
            "margin": round(ranked[0] - ranked[1], 3) if len(ranked) > 1 else None,
            "scores": {k: round(v, 3) for k, v in scores.items()},
            "latency_ms": round(latency_ms, 2),
        })
    latencies.sort()
    receipt = {
        "schema": "chatterbox_speak.diar_stream.v1",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "method": "enrollment-attribution-stream",
        "source": source,
        "pcm_seconds": round(len(pcm) / 2 / SR, 3),
        "window_seconds": args.window_seconds,
        "enrolled": sorted(centroids),
        "windows": len(events),
        "events": events,
        "latency_ms": {
            "p50": round(latencies[len(latencies) // 2], 2) if latencies else None,
            "p95": round(latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))], 2) if latencies else None,
            "max": round(latencies[-1], 2) if latencies else None,
            "gate_ms": 50,
            "gate_met": bool(latencies) and latencies[int(len(latencies) * 0.95)] <= 50,
        },
        "boundary": ("fixed windows, not speech boundaries: this proves the live-path "
                     "latency and identity lookup, not segmentation quality."),
    }
    print(json.dumps({k: receipt[k] for k in
                      ("windows", "window_seconds", "pcm_seconds", "latency_ms")}, indent=2))
    if args.out:
        args.out.write_text(json.dumps(receipt, indent=2) + "\n")
        print(json.dumps({"out": str(args.out)}))
    return 0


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

    if args.split_accept_delta is not None and args.split_accept_delta < 0:
        return _refuse(f"--split-accept-delta must be >= 0 (got {args.split_accept_delta})")
    if args.min_margin is not None and not (0.0 <= args.min_margin < 2.0):
        return _refuse(f"--min-margin must be in [0, 2) (got {args.min_margin})")
    # Probe geometry must be validated on BOTH paths that use it: explicit splitting AND
    # the auto-split selector (which calls _region_instability with the same hop/win while
    # --split-change-threshold is still None). Nested under the threshold flag, `--auto-split
    # --split-hop 0` reached a loop whose index never advanced.
    if args.split_change_threshold is not None or args.auto_split:
        if args.split_change_threshold is not None and not (0.0 < args.split_change_threshold <= 1.0):
            return _refuse(f"--split-change-threshold must be in (0, 1] "
                           f"(got {args.split_change_threshold})")
        if not (args.split_hop > 0 and args.split_win > 0):
            return _refuse(f"--split-hop and --split-win must be > 0 "
                           f"(got {args.split_hop}, {args.split_win})")
        if args.split_win < args.split_hop:
            return _refuse("--split-win must be >= --split-hop")

    # Shape validated above (no I/O); now the files. Still before any model import.
    audio = Path(args.audio)
    if not audio.is_file():
        print(f"--audio not found: {audio}", file=sys.stderr)
        return 2
    for name, clip in pairs:
        if not clip.is_file():
            print(f"--enroll {name}: reference clip not found: {clip}", file=sys.stderr)
            return 2

    truth_doc = None
    if args.ground_truth:
        if not args.ground_truth.is_file():
            return _refuse(f"--ground-truth not found: {args.ground_truth}")
        try:
            truth_doc = json.loads(args.ground_truth.read_text())
        except json.JSONDecodeError as exc:
            return _refuse(f"--ground-truth is not valid JSON: {exc}")

    extractor = _extractor(args.embedding_model)
    enroll: dict[str, list[float]] = {}
    for name, path in pairs:
        enroll[name] = _embed(extractor, _load(path))

    t0 = time.time()
    segs = _segments(audio, args.segmentation_model, args.embedding_model,
                     min_on=args.min_duration_on, min_off=args.min_duration_off)
    samples = _load(audio)
    auto_decision = None
    if args.auto_split:
        # MEASURED SELECTOR (fit 2026-12-12 on 10 real clips, both configurations scored):
        # a region hides more than one speaker when it is BOTH long and internally
        # inconsistent. Either signal alone is wrong in a way that costs real accuracy:
        #   dxbbt  17.2 s mean region, instability 0.306 -> split gives 0.0349 vs 0.3049
        #   fxnwf   5.7 s mean region, instability 0.202 -> splitting makes it WORSE
        # so the rule requires both, and the boundary sits between those two clips.
        # (Old rule was mean region > 20 s alone, which declined dxbbt at 17.2 s.)
        pass
    if args.auto_split:
        # CLIP-LEVEL SELECTOR, no ground truth. Criterion: mean region duration. A
        # segmenter that emits very long regions for a multi-speaker recording has
        # collapsed speakers together, so splitting recovers it; a segmenter emitting
        # short regions is already resolving turns, and splitting only fragments correct
        # labels. Measured: 62 s/region on a clip where splitting won 2.5x, 12.5 s/region
        # on a clip where splitting lost 3x.
        durations = [seg["end"] - seg["start"] for seg in segs] or [0.0]
        mean_region = sum(durations) / len(durations)
        instability = None
        if args.auto_split_metric == "instability":
            instability = _region_instability(samples, segs, enroll, extractor,
                                             hop=args.split_hop, win=args.split_win)
        if args.auto_split_metric == "instability":
            do_split = (instability is not None
                        and mean_region > args.auto_split_max_mean_region
                        and instability > args.auto_split_min_instability)
            reason = (f"long regions ({mean_region:.1f}s) and probes disagree "
                      f"({instability:.3f})" if do_split else
                      f"mean region {mean_region:.1f}s / instability {instability} - "
                      f"regions already resolve turns")
        else:
            do_split = mean_region > args.auto_split_max_mean_region
            reason = ("long regions - the segmenter likely merged speakers"
                      if do_split else "regions already resolve turns")
        auto_decision = {
            "metric": args.auto_split_metric,
            "mean_region_seconds": round(mean_region, 2),
            "threshold_seconds": args.auto_split_max_mean_region,
            "instability": instability,
            "min_instability": (args.auto_split_min_instability
                                if args.auto_split_metric == "instability" else None),
            "split": do_split,
            "reason": reason,
        }
        if args.verbose:
            print(f"auto-split decision: {json.dumps(auto_decision)}", file=sys.stderr)
        if do_split and args.split_change_threshold is None:
            args.split_change_threshold = 0.8
        if not do_split:
            args.split_change_threshold = None
            args.min_margin = None

    if args.split_change_threshold is not None:
        _SPLIT_EXTRACTOR[0] = extractor
        regions = [{"start": seg["start"], "end": seg["end"]} for seg in segs]
        for _ in range(max(1, args.split_passes)):
            # A second pass probes inside each NEW region with a finer step: the first
            # pass finds the gross change, the second sharpens the boundary. Measured
            # motivation: at th 0.8 the residual is boundary error, not identity.
            hop = max(0.05, args.split_hop / (2 ** _))
            win = max(0.2, args.split_win / (2 ** _))
            refined = []
            for r in regions:
                pieces = _split_on_change(
                    samples, r["start"], r["end"],
                    threshold=args.split_change_threshold, hop=hop, win=win,
                    centroids=enroll, min_disagreement=args.split_min_disagreement)
                if len(pieces) > 1 and args.split_accept_delta is not None:
                    # ACCEPTANCE BY CONFIDENCE, not by number of pieces: splitting is only
                    # worth it if the pieces are identified more confidently than the whole
                    # region was. Measured motivation: on a clip whose 4 regions were
                    # already right, splitting produced 59 fragments and made DER 3x worse;
                    # there the fragments are no more confident than the region, so this
                    # criterion keeps the region whole without consulting ground truth.
                    def _margin(a: float, b: float) -> float:
                        seg = samples[int(a * SR):int(b * SR)]
                        if len(seg) < SR // 4:
                            return -1.0
                        emb = _embed(extractor, seg)
                        sc = sorted((_cos(emb, c) for c in enroll.values()), reverse=True)
                        return sc[0] - sc[1] if len(sc) > 1 else 0.0
                    whole = _margin(r["start"], r["end"])
                    frag = sum(_margin(a, b) for a, b in pieces) / len(pieces)
                    if frag <= whole + args.split_accept_delta:
                        pieces = [(r["start"], r["end"])]
                refined.extend({"start": a, "end": b} for a, b in pieces)
            if args.verbose:
                print(f"split pass {_ + 1}: {len(regions)} -> {len(refined)} regions "
                      f"(hop {hop:.2f}s, win {win:.2f}s)", file=sys.stderr)
            if len(refined) == len(regions):
                break
            regions = refined
        segs = regions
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

    if args.min_margin is not None:
        # Measured motivation: on the real 311 s clip the residual error (~46 s) was
        # almost entirely 47 low-margin segments covering 40.3 s - identity was
        # ambiguous, not misplaced. Two honest responses: adopt an adjacent confident
        # label ("smooth"), or refuse to name the speaker at all ("abstain").
        for i, row in enumerate(rows):
            if row["margin"] is None or row["margin"] >= args.min_margin:
                continue
            neighbour = None
            if args.smooth:
                # Only a CONFIDENT neighbour may lend its label. An earlier version fell
                # back to a neighbour that was merely "less unsure", which let one bad
                # label propagate and silently defeated --abstain (review finding F1).
                for j in (i - 1, i + 1):
                    if 0 <= j < len(rows):
                        cand = rows[j]
                        if cand["margin"] is not None and cand["margin"] >= args.min_margin:
                            neighbour = cand
                            break
            if neighbour is not None:
                row["speaker"] = neighbour["speaker"]
                row["smoothed_from"] = row.get("scores")
                row["low_margin"] = True
            elif args.abstain:
                row["speaker"] = "unknown"
                row["low_margin"] = True
        if truth_doc is not None:
            correct = sum(1 for row in rows if row.get("truth") == row["speaker"])
            scored = len(rows)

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
        "auto_split": auto_decision,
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
    a.add_argument("--split-change-threshold", type=float, default=None,
                   help="split each speech region where neighbouring voiceprints fall "
                        "below this cosine (e.g. 0.6); off by default")
    a.add_argument("--auto-split", action="store_true",
                   help="decide per clip whether to split, from mean region duration "
                        "(no ground truth); overrides --split-change-threshold")
    a.add_argument("--auto-split-max-mean-region", type=float, default=15.0,
                   help="split only when mean region duration exceeds this many seconds")
    a.add_argument("--auto-split-metric", choices=["mean_region", "instability"],
                   default="instability",
                   help="instability (default) requires long regions AND disagreeing probes; "
                        "mean_region reproduces the old single-signal rule")
    a.add_argument("--auto-split-min-instability", type=float, default=0.20,
                   help="minimum fraction of probes that must disagree with their region")
    a.add_argument("--split-accept-delta", type=float, default=None,
                   help="keep a split only if the fragments' mean top-1/top-2 margin beats "
                        "the whole region's by this much (e.g. 0.05)")
    a.add_argument("--split-min-disagreement", type=float, default=0.0,
                   help="only split a region when at least this fraction of its probes "
                        "disagree about the speaker (guards against fragmenting regions "
                        "that were already correct)")
    a.add_argument("--split-passes", type=int, default=1,
                   help="how many refinement passes of change-point splitting (2 = coarser "
                        "then finer)")
    a.add_argument("--split-hop", type=float, default=0.35,
                   help="seconds between voiceprint probes when splitting on change")
    a.add_argument("--split-win", type=float, default=0.7,
                   help="probe window in seconds when splitting on change")
    a.add_argument("--min-margin", type=float, default=None,
                   help="treat segments whose top-1/top-2 margin is below this as "
                        "low-confidence (see --smooth / --abstain)")
    a.add_argument("--smooth", action="store_true",
                   help="give a low-margin segment its adjacent confident neighbour's "
                        "speaker instead of asserting it")
    a.add_argument("--abstain", action="store_true",
                   help="label a low-margin segment 'unknown' rather than guessing")
    a.add_argument("--verbose", action="store_true")
    a.add_argument("--out", type=Path)
    a.set_defaults(func=cmd_attribute)

    st = sub.add_parser("stream", help="attribute a PCM stream window by window (live-path shape)")
    st.add_argument("--enroll", action="append", default=[], metavar="NAME=PATH")
    st.add_argument("--audio", type=Path, help="16 kHz mono PCM16 WAV to stream")
    st.add_argument("--socket", help="or a unix PCM tap to drain for --seconds")
    st.add_argument("--seconds", type=float, default=5.0)
    st.add_argument("--window-seconds", type=float, default=1.5)
    st.add_argument("--embedding-model", default=DEFAULT_EMB)
    st.add_argument("--out", type=Path)
    st.set_defaults(func=cmd_stream)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
