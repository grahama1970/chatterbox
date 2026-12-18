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
COLLISION_MARGIN = 0.06
AGENT_COLLISION = 0.62        # a new print this close to an agent voice is refused
MIN_CLIPS = 3
RETAIN_RAW_AUDIO = False      # owner decision pending; voiceprint-only until decided

# (facet, prompt, stored_as_memory). Proposed by WebGPT-Pro (receipts/p462/webgpt_pro_enrollment.answer.md).
PROMPTS = [
    ("identity", "What would you like me to call you?", True),
    ("boundaries", "Are there any topics you'd like me to leave for you to bring up?", True),
    ("relationship", "Tell me about one person or pet you'd like me to remember.", True),
    ("routine", "Tell me how you like one regular part of your day to go.", True),
    ("uplift", "What's a small thing that usually brightens your day?", True),
    ("pressure", "When you're under pressure, how would you like me to respond?", True),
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
    try:
        arr = np.asarray(clips, dtype=float)
        ho = np.asarray(holdout, dtype=float)
        if arr.ndim != 2 or ho.ndim != 1 or arr.shape[1] != ho.shape[0]:
            return {"ok": False, "reason": f"ragged or mismatched embedding shapes clips={arr.shape} holdout={ho.shape}"}
    except ValueError as exc:
        return {"ok": False, "reason": f"ragged embedding: {exc}"}
    if not np.all(np.isfinite(arr)) or not np.all(np.isfinite(ho)):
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
    # Refuse when an agent voice is nearly as close to the new print as the owner's own held-out clip is (identify()
    # needs MIN_MARGIN of separation). Measured 2026-12-17: owner holdout 0.82, alex 0.62, jordan 0.57, sparta 0.58.
    hit = {n: s for n, s in agent_scores.items() if s >= AGENT_COLLISION and s > holdout_score - COLLISION_MARGIN}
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


DECLINE_WORDS = {"skip", "pass", "next", "stop", "decline", "don't save that", "don't save", "not now"}


def is_decline(transcript: str) -> bool:
    t = " ".join((transcript or "").lower().replace(".", " ").split())
    return t in DECLINE_WORDS


NEGATIVE_WORDS = {"no", "nope", "nah", "not", "wrong", "incorrect", "dont", "isnt", "wasnt", "doesnt", "never", "cancel",
                  "stop", "redo", "again"}
POSITIVE_WORDS = {"yes", "yeah", "yep", "yup", "right", "correct", "save", "ok", "okay", "sure"}


def is_confirmation(reply: str) -> bool:
    """Whole-word match. Any negative word wins ("no, that's correct" is ambiguous -> not confirmed, nothing stored)."""
    import re
    words = set(re.findall(r"[a-z]+", (reply or "").lower().replace("'", "")))
    return bool(words & POSITIVE_WORDS) and not (words & NEGATIVE_WORDS)


def run_enrollment(*, host: str, persona_id: str, speaker_id: str, session_id: str, owner_verified: bool,
                   owner_approved: bool, deliver, capture, transcribe, confirm, embed, store,
                   agents: dict[str, list[float]], prompts=None, retain_audio: bool = RETAIN_RAW_AUDIO) -> dict:
    """Item 462 enrollment flow with injected side effects so it can be driven live or by fixtures.
    deliver(text) speaks the prompt in `host`'s voice AND shows the same text; capture() -> wav path;
    transcribe(wav) -> str; confirm(facet, text) -> confirmed text or None if the user declines;
    embed(wav) -> vector; store(doc) -> receipt. Nothing is stored unless the voiceprint is accepted."""
    allowed, why = may_enroll(speaker_id, owner_verified, owner_approved)
    if not allowed:
        return {"enrolled": False, "reason": why}
    clips: list[list[float]] = []
    holdout: list[float] | None = None
    memories: list[dict] = []
    transcript_log: list[dict] = []
    for facet, prompt, stored in (prompts if prompts is not None else PROMPTS):
        deliver(prompt)
        wav = capture()
        heard = (transcribe(wav) or "").strip()
        transcript_log.append({"facet": facet, "heard": heard})
        if not heard:
            return {"enrolled": False, "reason": f"no speech heard for {facet}", "transcript": transcript_log}
        if is_decline(heard):
            transcript_log[-1]["declined"] = True
            continue
        confirmed = confirm(facet, heard)
        if confirmed is None:
            transcript_log[-1]["declined"] = True
            continue
        confirmed = str(confirmed).strip()
        if not confirmed:
            return {"enrolled": False, "reason": f"empty confirmed text for {facet}", "transcript": transcript_log}
        vec = embed(wav)
        if facet == "voice_check" or not stored:
            holdout = vec
            continue
        clips.append(vec)
        memories.append({"facet": facet, "doc": enrollment_memory(persona_id, speaker_id, facet, confirmed,
                                                                  session_id, f"{session_id}-{facet}")})
    if holdout is None:
        return {"enrolled": False, "reason": "voice check not completed", "transcript": transcript_log}
    vp = build_voiceprint(clips, holdout, agents)
    if not vp["ok"]:
        return {"enrolled": False, "reason": vp["reason"], "voiceprint": vp, "transcript": transcript_log,
                "stored": 0}
    keys = []
    for m in memories:
        rec = store(m["doc"])
        keys.append({"facet": m["facet"], "key": (rec or {}).get("_key"), "stored": bool((rec or {}).get("stored"))})
    return {"enrolled": True, "reason": "ok", "speaker_id": speaker_id, "voiceprint": vp, "host": host,
            "retain_audio": bool(retain_audio), "stored": len(keys), "keys": keys, "transcript": transcript_log}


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


# --- live wiring (item 462) -------------------------------------------------------------------------------------
DISPLAY_LOG = "/tmp/chatterbox-enroll-display.jsonl"


def _show(rec: dict, display_log: str = DISPLAY_LOG) -> None:
    """The simultaneous-text side: one JSONL row per displayed line for the display surface (Spyke's chat)."""
    import json
    line = json.dumps(rec)
    print(line, flush=True)
    with open(display_log, "a") as f:
        f.write(line + "\n")


def _spyke_display_ready() -> bool:
    import os
    return bool(os.environ.get("SPYKE_ENROLL_GRANT") and os.environ.get("SPYKE_ENROLL_ENGAGEMENT_ID"))


def _say_and_show(host: str, text: str, display_log: str = DISPLAY_LOG, play: bool = True):
    """Speak `text` in the host agent's voice and show the same text at the same time (shown before playback).
    With a Spyke enrollment grant in the environment the prompt is also posted to Spyke's chat display with its audio."""
    import os
    import pathlib
    import wave
    import audible_exchange as ax
    _show({"display": {"agent": host, "text": text}}, display_log)
    wav = pathlib.Path(f"/tmp/enroll-prompt-{host}.wav")
    p = ax.render_line(text, wav, voice=ax.voice_for(host))
    if _spyke_display_ready():
        import spyke_enroll_display as sed
        with wave.open(str(p)) as w:
            dur = w.getnframes() / float(w.getframerate())
        sed.post_prompt(text, p, host, dur)
    if play:
        ax.play_line(p, ax.JABRA_OUT)
    return p


def _heard(text: str, facet: str, display_log: str = DISPLAY_LOG) -> None:
    _show({"heard": {"facet": facet, "text": text}}, display_log)
    if _spyke_display_ready():
        import spyke_enroll_display as sed
        sed.post_heard(text)


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    import pathlib
    import subprocess
    ap = argparse.ArgumentParser(description="Item 462: spoken voice enrollment (agent voice + simultaneous text).")
    ap.add_argument("--host", default="alex", help="agent whose voice asks the questions")
    ap.add_argument("--persona-id", default="embry", help="listening persona that owns the stored memories")
    ap.add_argument("--speaker-id", default="graham", help="graham or guest:<slug>")
    ap.add_argument("--owner-verified", action="store_true", help="the owner's voice was matched in this session")
    ap.add_argument("--owner-approved", action="store_true", help="the owner approved this guest on the display")
    ap.add_argument("--session-id", default="voice-enrollment")
    ap.add_argument("--registry", default=None)
    ap.add_argument("--seconds", type=int, default=12, help="capture window per answer")
    ap.add_argument("--source", default="")
    ap.add_argument("--display-log", default=DISPLAY_LOG)
    ap.add_argument("--dry-run", action="store_true", help="print the questions and stop")
    a = ap.parse_args(argv)
    allowed, why = may_enroll(a.speaker_id, a.owner_verified, a.owner_approved)
    if not allowed:
        print(json.dumps({"enrolled": False, "reason": why}), flush=True)
        return 2
    if a.dry_run:
        for facet, prompt, stored in PROMPTS:
            _show({"display": {"agent": a.host, "text": prompt, "facet": facet, "stored": stored}}, a.display_log)
        return 0
    import httpx
    import audible_exchange as ax
    import play_watcher as pw
    import voice_registry as vr
    import unified_listener as ul
    source = a.source or ax.JABRA_IN
    reg_path = pathlib.Path(a.registry) if a.registry else vr.REGISTRY
    reg = vr.load_or_enroll(reg_path)
    agents = {n: x["embedding"] for n, x in reg["agents"].items()}
    agents.update({n: x["embedding"] for n, x in reg.get("voices", {}).items()})  # identify-only voices collide too
    client = httpx.Client(base_url=MEMORY_URL, timeout=httpx.Timeout(15, connect=2))

    import barge_capture as bc
    answer_n = [0]
    pending: list[pathlib.Path] = []

    def deliver(prompt: str) -> None:
        pending.append(_say_and_show(a.host, prompt, a.display_log, play=False))

    def capture(facet: str | None = None, max_s: float = 30.0, silence_s: float = 1.4) -> pathlib.Path:
        if facet is None:
            answer_n[0] += 1
            facet = f"answer{answer_n[0]}"
        play = pending.pop() if pending else None
        r = bc.speak_and_capture(play, ax.JABRA_OUT, source, pathlib.Path(f"/tmp/enroll-{facet}.wav"),
                                max_s=max_s, silence_s=silence_s)
        if r["barged"]:
            print(json.dumps({"barge_in": facet}), flush=True)
        return r["wav"]

    def transcribe(wav: pathlib.Path) -> str:
        import wave
        with wave.open(str(wav)) as w:
            dur = w.getnframes() / float(w.getframerate())
        wc = pw.word_check(str(wav), 0.0, dur)
        if wc.get("verdict") not in ("SPEECH", "NO_SPEECH"):
            raise SystemExit(f"FAIL: ASR {wc.get('verdict')}: {wc.get('error') or wc}")
        return (wc.get("words") or "").strip()

    def confirm(facet: str, text: str) -> str | None:
        _heard(text, facet, a.display_log)
        pending.append(_say_and_show(a.host, f"I heard: {text}. Is that right?", a.display_log, play=False))
        yes = transcribe(capture(f"confirm-{facet}", max_s=8.0, silence_s=0.7))
        _heard(yes, f"confirm-{facet}", a.display_log)
        return text if is_confirmation(yes) else None

    def store(doc: dict) -> dict:
        r = client.post("/store", json={"collection": "persona_memory", "document": doc})
        r.raise_for_status()
        return r.json()

    result = run_enrollment(host=a.host, persona_id=a.persona_id, speaker_id=a.speaker_id, session_id=a.session_id,
                            owner_verified=a.owner_verified, owner_approved=a.owner_approved,
                            deliver=deliver, capture=capture,
                            transcribe=transcribe, confirm=confirm, embed=vr._embed, store=store, agents=agents)
    if result["enrolled"]:
        vr.save_human(a.speaker_id, result["voiceprint"]["embedding"], reg_path)
    print(json.dumps(result), flush=True)
    return 0 if result["enrolled"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
