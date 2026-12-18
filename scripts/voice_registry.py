#!/usr/bin/env python3
"""Item 446: who is speaking - a voice registry for the audible conversation.

The lane could transcribe a reply but could not say WHO spoke: identity came only from the wake word or which sink a
playback left from (item 445). This registers each agent with a wake word and a voice (resemblyzer embedding of its
reference clip) and identifies the speaker of a captured segment by cosine similarity, with a margin so an unknown
voice is reported as unknown instead of being forced onto the nearest agent.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
REGISTRY = pathlib.Path(os.environ.get("CHATTERBOX_VOICE_REGISTRY")
                        or "/mnt/storage12tb/skills/chatterbox-speak/outputs/voice-registry.json")

# Who is in the conversation: wake word + the voice reference clip that identifies them.
AGENTS = {
    "alex": {"wake": ["alex"], "voice_ref": REPO / "voices/alex_longworth.wav"},
    "jordan": {"wake": ["jordan"], "voice_ref": REPO / "voices/jordan_osmanski.wav"},
    # wake aliases: "january" (the voice's name) routes to sparta; "jan" is deliberately absent (short, ASR-prone).
    "sparta": {"wake": ["sparta", "january"], "voice_ref": REPO / "voices/january_lavoy.wav"},
}
# Voices that must be IDENTIFIED when heard (agent-to-agent listening, item 462) but must not become wake words:
# wake_routes() reads registry["agents"], so these live in registry["voices"] instead.
IDENTIFY_ONLY = {
    "spyke": REPO / "voices/ray_porter.wav",
    "embry": pathlib.Path("/home/graham/workspace/experiments/agent-skills/skills/persona-dream/"
                          "voice_clone_candidates/embry_kling_clone_candidate.wav"),  # mounted as /data/embry_ref.wav
}
_WAKE_GREETING = r"(?:hey|hi|hello|ok|okay)"
_PUNCT_OR_END = r"(?=$|[\s,.;:!?])"


def wake_match(transcript: str, names: list[str]) -> str | None:
    """The ONE wake-word matcher: a greeting + name ("hey alex", "Hi, Jordan.") or the name followed by a comma
    ("jordan, tell me"). A name inside a sentence ("Jordan is right") or a fused greeting ("heyjordan") is not a wake."""
    import re
    t = (transcript or "").strip().lower()
    for name in names:
        spec = AGENTS.get(name) or {}
        variants = [name] + [w for w in spec.get("wake", []) if str(w).lower() != name.lower()]
        for v in variants:
            nm = re.escape(str(v).lower())
            if re.match(rf"^{_WAKE_GREETING}[\s,]+{nm}{_PUNCT_OR_END}", t):
                return name
            if re.match(rf"^{nm}{_PUNCT_OR_END}[\s,]*,\s*", t):
                return name
    return None

# Calibrated through the speaker->room->mic path (2026-12-14): alex 0.723, jordan 0.652, unregistered embry 0.542.
MIN_SCORE = 0.62      # cosine below this is not a match
MIN_MARGIN = 0.06     # best must beat the runner-up by this much, or it is ambiguous


def _embed(wav_path: str | pathlib.Path) -> list[float]:
    from resemblyzer import VoiceEncoder, preprocess_wav
    enc = VoiceEncoder("cpu")
    return enc.embed_utterance(preprocess_wav(pathlib.Path(wav_path))).tolist()


def _cos(a: list[float], b: list[float]) -> float:
    va, vb = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    na, nb = float(np.linalg.norm(va)), float(np.linalg.norm(vb))
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(va, vb) / (na * nb))


def enroll_all(registry_path: pathlib.Path = REGISTRY) -> dict:
    reg = {"agents": {}}
    if registry_path.exists():  # re-enrolling agents must not delete enrolled humans or identify-only voices
        old = json.loads(registry_path.read_text())
        reg.update({k: old[k] for k in ("humans", "voices", "channels") if k in old})
    for name, spec in AGENTS.items():
        ref = pathlib.Path(spec["voice_ref"])
        if not ref.exists():
            raise SystemExit(f"voice reference missing for {name}: {ref}")
        reg["agents"][name] = {"wake": spec["wake"], "embedding": _embed(ref)}
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = registry_path.with_suffix(registry_path.suffix + ".tmp")
    tmp.write_text(json.dumps(reg))
    tmp.replace(registry_path)
    return reg


def load_or_enroll(registry_path: pathlib.Path = REGISTRY) -> dict:
    if registry_path.exists():
        return json.loads(registry_path.read_text())
    return enroll_all(registry_path)


def all_voices(reg: dict, channel: str | None = None) -> dict[str, list[float]]:
    """Every enrolled voice: registered agents plus item-462 enrolled humans (registry["humans"]).
    With `channel`, voices enrolled through that channel (registry["channels"][channel]) replace the clean-reference
    voiceprint of the same name: speakers->room->mic audio is compared with speakers->room->mic enrollment."""
    out = {n: a["embedding"] for n, a in reg.get("agents", {}).items()}
    out.update({n: h["embedding"] for n, h in reg.get("humans", {}).items() if h.get("embedding")})
    out.update({n: v["embedding"] for n, v in reg.get("voices", {}).items() if v.get("embedding")})
    if channel:
        out.update({n: v["embedding"] for n, v in (reg.get("channels", {}).get(channel) or {}).items()
                    if v.get("embedding")})
    return out


def enroll_channel(channel: str, wavs_by_voice: dict[str, list], registry_path: pathlib.Path = REGISTRY) -> dict:
    """Store one centroid voiceprint per voice, built from captures recorded through `channel` (e.g. "mic")."""
    import datetime
    reg = load_or_enroll(registry_path)
    for name, wavs in wavs_by_voice.items():
        if not wavs:
            raise SystemExit(f"no captures for {name} on channel {channel}")
        embs = np.asarray([_embed(w) for w in wavs], dtype=float)
        c = np.mean(embs, axis=0)
        norm = float(np.linalg.norm(c))
        if not np.all(np.isfinite(c)) or norm == 0.0:
            raise SystemExit(f"refusing channel voiceprint for {name}: zero or non-finite embedding")
        c = c / norm
        reg.setdefault("channels", {}).setdefault(channel, {})[name] = {
            "embedding": c.tolist(), "n": len(wavs), "sources": [pathlib.Path(w).name for w in wavs],
            "enrolled_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    tmp = registry_path.with_suffix(registry_path.suffix + ".tmp")
    tmp.write_text(json.dumps(reg))
    tmp.replace(registry_path)
    return reg


def enroll_identify_only(registry_path: pathlib.Path = REGISTRY, refs: dict | None = None) -> dict:
    """Add the identify-only voices (spyke, embry) to registry["voices"]. Add-only and atomic: agents and humans
    are untouched, and a missing reference file is an error, never a silent skip."""
    import datetime
    reg = load_or_enroll(registry_path)
    for name, ref in (refs if refs is not None else IDENTIFY_ONLY).items():
        ref = pathlib.Path(ref)
        if not ref.exists():
            raise SystemExit(f"voice reference missing for {name}: {ref}")
        reg.setdefault("voices", {})[name] = {
            "embedding": _embed(ref), "source": ref.name,
            "enrolled_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        }
    tmp = registry_path.with_suffix(registry_path.suffix + ".tmp")
    tmp.write_text(json.dumps(reg))
    tmp.replace(registry_path)
    return reg


def save_human(speaker_id: str, embedding: list[float], registry_path: pathlib.Path = REGISTRY) -> dict:
    """Add or replace an enrolled human voiceprint (item 462). Atomic write; agents are left untouched."""
    import datetime
    reg = load_or_enroll(registry_path)
    reg.setdefault("humans", {})[speaker_id] = {
        "embedding": [float(x) for x in embedding],
        "enrolled_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    }
    tmp = registry_path.with_suffix(registry_path.suffix + ".tmp")
    tmp.write_text(json.dumps(reg))
    tmp.replace(registry_path)
    return reg


def identify(wav_path: str | pathlib.Path, registry: dict | None = None,
             min_score: float = MIN_SCORE, min_margin: float = MIN_MARGIN, channel: str | None = None) -> dict:
    """Name the speaker of a wav, or say unknown. Returns {"speaker", "score", "margin", "scores", "reason"}."""
    reg = registry if registry is not None else load_or_enroll()
    emb = _embed(wav_path)
    scores = {n: _cos(emb, e) for n, e in all_voices(reg, channel).items()}
    return decide(scores, min_score=min_score, min_margin=min_margin)


def decide(scores: dict[str, float], min_score: float = MIN_SCORE, min_margin: float = MIN_MARGIN) -> dict:
    """Name the speaker from similarity scores, or return None with the reason. Pure, so it is unit-testable.
    Empty scores and non-finite scores are INVALID and return an unknown speaker, never a match."""
    import math
    if not scores or any(not math.isfinite(float(v)) for v in scores.values()):
        return {"speaker": None, "score": 0.0, "margin": 0.0, "scores": scores, "reason": "invalid scores (empty or non-finite)"}
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best, best_score = ranked[0]
    margin = best_score - ranked[1][1] if len(ranked) > 1 else best_score
    if best_score < min_score:
        return {"speaker": None, "score": best_score, "margin": margin, "scores": scores,
                "reason": f"best {best}={best_score:.3f} under min_score {min_score}"}
    if margin < min_margin:
        return {"speaker": None, "score": best_score, "margin": margin, "scores": scores,
                "reason": f"ambiguous: margin {margin:.3f} under {min_margin} ({scores})"}
    return {"speaker": best, "score": best_score, "margin": margin, "scores": scores, "reason": "ok"}


def diarize_file(wav_path: str | pathlib.Path, registry: dict | None = None, win_s: float = 1.5,
                 hop_s: float = 0.75, min_rms: float = 0.005) -> list[dict]:
    """Item 447: split a recording into speaker turns in the ORIGINAL file's time base: read the file, take windows by
    sample index at its own sample rate, energy-gate, resample EACH WINDOW to 16 kHz for the embedding (resemblyzer's
    preprocess_wav removes silence, so its offsets must never be used as timestamps - review finding 2026-12-14), and
    identify. Consecutive windows of the same speaker merge. Returns [{start_s, end_s, speaker, score}]."""
    import soundfile as sf
    from resemblyzer import VoiceEncoder, preprocess_wav
    reg = registry if registry is not None else load_or_enroll()
    enc = VoiceEncoder("cpu")
    data, sr = sf.read(str(wav_path), always_2d=False)
    if data.ndim > 1:
        data = data.mean(axis=1)
    win, hop = int(win_s * sr), int(hop_s * sr)
    raw = []
    for a in range(0, max(1, len(data) - win + 1), hop):
        seg = data[a:a + win]
        if len(seg) < int(0.5 * win):
            break
        if float(np.sqrt(np.mean(seg ** 2))) < min_rms:
            continue
        w16 = preprocess_wav(seg, source_sr=sr)
        if len(w16) == 0:
            continue
        emb = enc.embed_utterance(w16).tolist()
        scores = {n: _cos(emb, e) for n, e in all_voices(reg).items()}
        d = decide(scores)
        # timestamps are exact sample-derived seconds, NOT rounded: rounding a short clip's end to 2 decimals can
        # publish an end past EOF (44365 samples at 44.1 kHz = 1.006 s -> 1.01 s; review finding 2026-12-14).
        raw.append({"start_s": a / sr, "end_s": (a + len(seg)) / sr,
                    "speaker": d["speaker"], "score": round(d["score"], 3)})
    merged: list[dict] = []
    for seg in raw:
        if merged and merged[-1]["speaker"] == seg["speaker"] and seg["start_s"] <= merged[-1]["end_s"] + hop_s:
            merged[-1]["end_s"] = seg["end_s"]
            merged[-1]["score"] = max(merged[-1]["score"], seg["score"])
        else:
            merged.append(dict(seg))
    return merged


def wake_routes(transcript: str, registry: dict | None = None) -> str | None:
    """Which registered agent a transcript addresses, using the shared strict wake matcher on the agent names."""
    reg = registry if registry is not None else load_or_enroll()
    return wake_match(transcript, list(reg["agents"].keys()))


def claim_speaker(transcript: str, reg: dict) -> str | None:
    """Item 462: the name an unidentified voice gave for itself ('I'm Graham', 'my name is Jane', 'Graham').
    Returns an enrolled human id (registry["humans"]) when the name matches one, else a guest:<slug> id, else None."""
    import re
    t = (transcript or "").strip().lower()
    if not t:
        return None
    not_names = {"yes", "yeah", "no", "nope", "what", "who", "why", "ok", "okay", "hello", "hi", "hey",
                 "thanks", "thank", "please", "sorry", "stop", "skip", "me", "you", "that", "this"}
    m = re.search(r"(?:my name is|i am|i'm|i\u2019m|it's|it\u2019s|this is|call me)\s+([a-z][a-z'-]{1,30})", t)
    name = m.group(1) if m else (t.split()[0] if len(t.split()) == 1 else None)
    if not name:
        return None
    name = name.strip("'-.")
    if not name or name in not_names:
        return None
    humans = reg.get("humans") or {}
    if name in humans:
        return name
    return f"guest:{name}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Voice registry: enroll agents, identify a speaker.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enroll"); e.add_argument("--registry", default=str(REGISTRY))
    i = sub.add_parser("identify"); i.add_argument("--wav", required=True); i.add_argument("--registry", default=str(REGISTRY))
    d = sub.add_parser("diarize"); d.add_argument("--wav", required=True); d.add_argument("--registry", default=str(REGISTRY))
    ev = sub.add_parser("enroll-voices"); ev.add_argument("--registry", default=str(REGISTRY))
    ec = sub.add_parser("enroll-channel"); ec.add_argument("--registry", default=str(REGISTRY))
    ec.add_argument("--channel", required=True); ec.add_argument("--dir", required=True,
                    help="directory of <voice>_<n>.wav captures recorded through the channel")
    sub.add_parser("list").add_argument("--registry", default=str(REGISTRY))
    a = ap.parse_args(argv)
    rp = pathlib.Path(a.registry)
    if a.cmd == "enroll":
        reg = enroll_all(rp); print(json.dumps({"enrolled": list(reg["agents"])})); return 0
    if a.cmd == "enroll-voices":
        reg = enroll_identify_only(rp); print(json.dumps({"voices": sorted(reg.get("voices", {}))})); return 0
    if a.cmd == "enroll-channel":
        by: dict[str, list] = {}
        for f in sorted(pathlib.Path(a.dir).glob("*_*.wav")):
            by.setdefault(f.stem.split("_")[0], []).append(f)
        reg = enroll_channel(a.channel, by, rp)
        print(json.dumps({"channel": a.channel, "voices": sorted(reg["channels"][a.channel])})); return 0
    if a.cmd == "identify":
        print(json.dumps(identify(a.wav, load_or_enroll(rp)))); return 0
    if a.cmd == "diarize":
        print(json.dumps(diarize_file(a.wav, load_or_enroll(rp)))); return 0
    reg = load_or_enroll(rp)
    print(json.dumps({"agents": {n: a["wake"] for n, a in reg["agents"].items()},
                      "humans": sorted(reg.get("humans", {}).keys()),
                      "voices": sorted(reg.get("voices", {}).keys()),
                      "channels": {c: sorted(v) for c, v in reg.get("channels", {}).items()}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
