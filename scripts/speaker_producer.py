"""Item 462: per-turn "who am I speaking with" producer.

Scores ONE WHOLE TURN's audio (owner decision 2026-12-18: full turn, not a trailing window) against the enrolled
voices in the registry, builds a `speaker.verification.completed` journal event, and the Memory /speaker/resolve
request. Personal memory is allowed ONLY when the best match is an enrolled HUMAN that passes MIN_SCORE/MIN_MARGIN.
Guest / unknown / agent-matched voices resolve no personal memory: what to do for guests needs Graham's authorization
(owner 2026-12-18), so this fails closed.

Default is a dry run that prints the payloads. `--post` sends the journal event to :8019 and the resolve request
to Memory :8601. No microphone and no playback are used: it reads a WAV file.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import pathlib
import sys
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import voice_registry as vr  # noqa: E402

JOURNAL_URL = "http://127.0.0.1:8019/v1/listener/events"
MEMORY_URL = "http://127.0.0.1:8601/speaker/resolve"
PRODUCER = "chatterbox.speaker_producer"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def classify(decision: dict, reg: dict) -> dict:
    """Map vr.decide() output to a verdict. Only a confident match on an enrolled human may unlock personal memory."""
    speaker = decision.get("speaker")
    humans = set((reg.get("humans") or {}).keys())
    if speaker is None:
        kind = "unknown"
    elif speaker in humans:
        kind = "human"
    else:
        kind = "agent"
    return {
        "speaker_id": speaker if kind == "human" else None,
        "matched": speaker,
        "kind": kind,
        "score": float(decision.get("score", 0.0)),
        "margin": float(decision.get("margin", 0.0)),
        "reason": decision.get("reason"),
        "allow_personal_memory": kind == "human",
    }


def resolve_payload(verdict: dict, scores: dict[str, float], session_id: str, turn_id: str, evidence_id: str,
                    reg: dict) -> dict:
    humans = set((reg.get("humans") or {}).keys())
    candidates = [
        {"speaker_id": n, "display_name": n if n in humans else None, "confidence": float(s),
         "source": "voiceprint_full_turn", "tags": ["human" if n in humans else "agent"]}
        for n, s in sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    ]
    return {
        "speaker_evidence_id": evidence_id, "session_id": session_id, "turn_id": turn_id,
        "candidates": candidates, "threshold": vr.MIN_SCORE, "ambiguity_margin": vr.MIN_MARGIN,
        "allow_personal_memory": verdict["allow_personal_memory"],
    }


def build_event(verdict: dict, scores: dict[str, float], wav_sha256: str, session_id: str, turn_id: str,
                causation_id: str, mocked: bool, live: bool, evidence_id: str, channel: str | None = None,
                segments: list[dict] | None = None) -> dict:
    """VoiceEvent for the :8019 journal. Never carries `sequence` (the journal assigns it)."""
    payload = {
        "speaker_evidence_id": evidence_id, "scope": "full_turn", "decision": verdict["kind"],
        "speaker_id": verdict["speaker_id"], "matched": verdict["matched"], "score": verdict["score"],
        "margin": verdict["margin"], "min_score": vr.MIN_SCORE, "min_margin": vr.MIN_MARGIN,
        "scores": {k: round(float(v), 4) for k, v in scores.items()}, "reason": verdict["reason"],
        "allow_personal_memory": verdict["allow_personal_memory"],
        "enrollment_channel": channel, "segments": segments or [],
    }
    return {
        "schema": "embry.voice_event.v2", "event_id": f"evt-{uuid.uuid4()}", "session_id": session_id,
        "turn_id": turn_id, "type": "speaker.verification.completed",
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "causation_id": causation_id,
        "correlation_id": session_id, "producer": PRODUCER, "mocked": mocked, "live": live,
        "artifact_hashes": {"turn_wav_sha256": wav_sha256},
        "receipt_hash": _sha256(json.dumps(payload, sort_keys=True).encode()), "payload": payload,
    }


SEG_WIN_S, SEG_HOP_S, SEG_MIN_MARGIN = 1.5, 0.5, 0.1


def segments(wav: pathlib.Path, reg: dict, channel: str | None = None) -> list[dict]:
    """Additive to the full-turn verdict: label 1.5 s windows (0.5 s hop) whose margin >= 0.1; a run of unresolved
    windows between two DIFFERENT confident speakers becomes kind 'overlap' naming both (measured 2026-12-19:
    mixed alex+jordan windows score margin 0.004-0.019, single-speaker windows 0.13-0.25). Never drives memory."""
    import tempfile
    import wave
    with wave.open(str(wav)) as w:
        params, sr, n = w.getparams(), w.getframerate(), w.getnframes()
        bw, raw = w.getsampwidth() * w.getnchannels(), w.readframes(n)
    if n == 0 or sr < 2:
        return []  # nothing to label; also keeps hop > 0
    win, hop = int(SEG_WIN_S * sr), int(SEG_HOP_S * sr)
    starts = list(range(0, max(n - win, 0) + 1, hop))
    if n > win and starts[-1] + win < n:
        starts.append(n - win)  # trailing audio shorter than a hop still gets scored
    centers = [(st + min(st + win, n)) / 2 / sr for st in starts]
    total = n / sr
    labels: list[tuple[float, float, str | None]] = []
    with tempfile.TemporaryDirectory() as td:
        for i, st in enumerate(starts):
            f = pathlib.Path(td) / f"w{st}.wav"
            with wave.open(str(f), "wb") as o:
                o.setparams(params)
                o.writeframes(raw[st * bw:(st + win) * bw])
            sc = sorted(vr.identify(f, registry=reg, channel=channel).get("scores", {}).items(), key=lambda x: -x[1])
            ok = bool(sc) and (len(sc) == 1 or sc[0][1] - sc[1][1] >= SEG_MIN_MARGIN)
            # Each window owns the span between the midpoints to its neighbours' centres: contiguous, no overlap,
            # first starts at 0 and last ends at the clip end.
            s = 0.0 if i == 0 else (centers[i - 1] + centers[i]) / 2
            e = total if i == len(starts) - 1 else (centers[i] + centers[i + 1]) / 2
            labels.append((round(s, 3), round(e, 3), sc[0][0] if ok else None))
    runs: list[dict] = []
    for s, e, who in labels:
        if runs and runs[-1]["who"] == who:
            runs[-1]["end_s"] = e
        else:
            runs.append({"start_s": s, "end_s": e, "who": who})
    out = []
    for i, r in enumerate(runs):
        if r["who"] is not None:
            out.append({"start_s": r["start_s"], "end_s": r["end_s"], "kind": "speaker", "speakers": [r["who"]]})
            continue
        prev = runs[i - 1]["who"] if i else None
        nxt = runs[i + 1]["who"] if i + 1 < len(runs) else None
        both = prev and nxt and prev != nxt
        out.append({"start_s": r["start_s"], "end_s": r["end_s"], "kind": "overlap" if both else "unresolved",
                    "speakers": [prev, nxt] if both else []})
    return out


def verify_turn(wav: pathlib.Path, session_id: str, turn_id: str, causation_id: str, mocked: bool, live: bool,
                registry: dict | None = None, channel: str | None = None) -> dict:
    reg = registry if registry is not None else vr.load_or_enroll()
    decision = vr.identify(wav, registry=reg, channel=channel)
    scores = decision.get("scores", {})
    verdict = classify(decision, reg)
    evidence_id = f"spk-{turn_id}"
    return {
        "verdict": verdict,
        "event": build_event(verdict, scores, _sha256(wav.read_bytes()), session_id, turn_id, causation_id, mocked,
                             live, evidence_id, channel, segments(wav, reg, channel)),
        "resolve": resolve_payload(verdict, scores, session_id, turn_id, evidence_id, reg),
    }


def post(url: str, body: dict, timeout: float = 10.0) -> dict:
    import httpx
    r = httpx.post(url, json=body, timeout=timeout)
    r.raise_for_status()
    return r.json()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--wav", required=True, help="the WHOLE turn's audio")
    ap.add_argument("--session-id", required=True)
    ap.add_argument("--turn-id", required=True)
    ap.add_argument("--causation-id", required=True, help="event_id of the turn's listener.final_transcript")
    ap.add_argument("--mocked", action="store_true", help="mark the event synthetic (live=false)")
    ap.add_argument("--post", action="store_true", help="send to the :8019 journal and Memory /speaker/resolve")
    a = ap.parse_args(argv)
    out = verify_turn(pathlib.Path(a.wav), a.session_id, a.turn_id, a.causation_id, mocked=a.mocked,
                      live=not a.mocked)
    if a.post:
        out["journal_receipt"] = post(JOURNAL_URL, out["event"])
        out["memory_resolution"] = post(MEMORY_URL, out["resolve"])
    print(json.dumps(out, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
