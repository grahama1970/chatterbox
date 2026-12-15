#!/usr/bin/env python3
"""Item 462: voice enrollment + "who am I speaking with".

Pure decision core (no audio I/O, no network in the decisions) so every rule is unit-testable:
- may_enroll: owner enrolls himself; a guest only with the owner's authorization in the same session.
- build_voiceprint: average the enrollment clip embeddings, then accept only if the held-out spontaneous check matches
  the new print and the print does not collide with a registered agent voice.
- resolve_speaker: ask the memory service's /speaker/resolve for routing; "known" is routing metadata, never a grant.
- enrollment_memory: the verified persona_memory /store shape for one user-confirmed answer (text kept verbatim).

Still owner-undecided (NEXT.md 462): RETAIN_RAW_AUDIO defaults to False (voiceprint only, the reversible choice) and
PROMPTS is WebGPT-Pro's proposed set, pending Graham's acceptance.
"""
from __future__ import annotations

import math

import numpy as np

OWNER = "graham"
MEMORY_URL = "http://127.0.0.1:8601"
RESOLVE_THRESHOLD = 0.62
UNKNOWN_SCORE_FLOOR = 0.558   # unregistered voice scored this in the 458 live run; a holdout must clear it clearly
HOLDOUT_MARGIN = 0.05         # holdout must beat UNKNOWN_SCORE_FLOOR by this much (uncalibrated on Jabra humans)
AGENT_COLLISION = 0.62        # a new print this close to an agent voice is refused
MIN_CLIPS = 3
RETAIN_RAW_AUDIO = False      # owner decision pending; voiceprint-only until decided

# (facet, prompt, stored_as_memory). Proposed by WebGPT-Pro (receipts/p462/webgpt_pro_enrollment.answer.md).
PROMPTS = [
    ("identity", "What would you like us to call you?", True),
    ("boundaries", "Are there any topics you'd like us to leave for you to bring up?", True),
    ("relationship", "Tell me about one person or pet you'd like us to remember.", True),
    ("routine", "Tell me how you like one regular part of your day to go.", True),
    ("uplift", "What's a small thing that usually brightens your day?", True),
    ("pressure", "When you're under pressure, how would you like us to respond?", True),
    ("voice_check", "One last voice check. Describe an everyday object and how you use it.", False),
]


def may_enroll(speaker_id: str, owner_verified: bool, owner_approved: bool) -> tuple[bool, str]:
    """Owner may always enroll himself. A guest needs the owner's voice verified this session or explicit approval."""
    if speaker_id == OWNER:
        return True, "owner"
    if not speaker_id.startswith("guest:") or len(speaker_id) <= len("guest:"):
        return False, "guest speaker_id must be guest:<slug>"
    if owner_verified or owner_approved:
        return True, "owner authorized"
    return False, "guest enrollment needs the owner's authorization"


def _cos(a, b) -> float:
    va, vb = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    na, nb = float(np.linalg.norm(va)), float(np.linalg.norm(vb))
    return 0.0 if na == 0 or nb == 0 else float(np.dot(va, vb) / (na * nb))


def build_voiceprint(clips: list[list[float]], holdout: list[float], agents: dict[str, list[float]]) -> dict:
    """Average clip embeddings; accept only when the holdout clearly matches and no agent voice collides."""
    if len(clips) < MIN_CLIPS:
        return {"ok": False, "reason": f"need >= {MIN_CLIPS} clips, got {len(clips)}"}
    arr = np.asarray(clips, dtype=float)
    if not np.all(np.isfinite(arr)) or not np.all(np.isfinite(np.asarray(holdout, dtype=float))):
        return {"ok": False, "reason": "non-finite embedding"}
    mean = arr.mean(axis=0)
    norm = float(np.linalg.norm(mean))
    if norm == 0 or not math.isfinite(norm):
        return {"ok": False, "reason": "zero voiceprint"}
    print_ = (mean / norm).tolist()
    holdout_score = _cos(print_, holdout)
    agent_scores = {n: _cos(print_, e) for n, e in agents.items()}
    need = UNKNOWN_SCORE_FLOOR + HOLDOUT_MARGIN
    if holdout_score < need:
        return {"ok": False, "reason": f"holdout {holdout_score:.3f} under {need:.3f}", "holdout_score": holdout_score,
                "agent_scores": agent_scores}
    hit = {n: s for n, s in agent_scores.items() if s >= AGENT_COLLISION}
    if hit:
        return {"ok": False, "reason": f"collides with agent voice {hit}", "holdout_score": holdout_score,
                "agent_scores": agent_scores}
    return {"ok": True, "reason": "ok", "embedding": print_, "holdout_score": holdout_score,
            "agent_scores": agent_scores, "clips": len(clips)}


def resolve_request(session_id: str, turn_id: str, persona_id: str, candidates: list[tuple[str, str, float]]) -> dict:
    return {"session_id": session_id, "turn_id": turn_id, "persona_id": persona_id, "threshold": RESOLVE_THRESHOLD,
            "candidates": [{"speaker_id": s, "display_name": d, "confidence": float(c), "source": "resemblyzer"}
                           for s, d, c in candidates]}


def resolve_speaker(request: dict, client=None) -> dict:
    """POST /speaker/resolve. Routing metadata only: callers must not treat status "known" as authorization."""
    import httpx
    c = client or httpx.Client(base_url=MEMORY_URL, timeout=httpx.Timeout(10, connect=2))
    r = c.post("/speaker/resolve", json=request)
    r.raise_for_status()
    return r.json()


def enrollment_memory(persona_id: str, speaker_id: str, facet: str, confirmed_text: str, session_id: str,
                      turn_id: str, synthetic: bool = False) -> dict:
    """persona_memory /store document for one user-confirmed answer; the confirmed text is stored verbatim."""
    if not confirmed_text.strip():
        raise ValueError("empty confirmed text is not a memory")
    if facet not in {f for f, _, stored in PROMPTS if stored}:
        raise ValueError(f"facet {facet!r} is not a stored enrollment facet")
    tags = [f"speaker:{speaker_id}", f"user:{speaker_id}", f"memory:{facet}"]
    return {"persona_id": persona_id, "record_type": "tom_observation", "source_kind": "session",
            "synthetic": synthetic, "author": "human", "speaker": speaker_id, "speaker_id": speaker_id,
            "session_id": session_id, "turn_id": turn_id, "text": confirmed_text, "retrieval_text": confirmed_text,
            "claim": confirmed_text, "summary": f"enrollment {facet}", "scope": "default", "tags": tags,
            "provenance": {"kind": "voice_enrollment", "source": "chatterbox item 462"}}
