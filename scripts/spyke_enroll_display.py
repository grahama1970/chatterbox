#!/usr/bin/env python3
"""Item 462: show enrollment prompt text (and the heard transcript) in Spyke's existing chat display.

Spyke's display polls GET /api/engagements/{eid}/chat/messages?limit=200&thread_id=main every 4 s, so a row posted to
the chat ingress appears within ~4 s. Attribution comes from the authenticated grant, never the body:
- A prompt row is posted with the host agent's chat grant (Authorization: Bearer <grant>) and carries text plus an
  audio atom for the spoken clip; the WAV must sit in SPYKE_MEDIA_DIR (the server re-hashes it).
- Only a human browser session can post author="human", so an unattended heard transcript is posted by the agent with
  explicit "Heard: ..." wording, never presented as the user's own message.
The grant token is read from the environment at call time (SPYKE_ENROLL_GRANT); it is never written to a file.
"""
from __future__ import annotations

import hashlib
import os
import pathlib
import secrets
import shutil

DEFAULT_URL = "http://127.0.0.1:8770"
DEFAULT_MEDIA_DIR = "/mnt/storage12tb/embry-voice/turns"
AUDIO_PROVENANCE = "synthesized_persona_voice"
TONES = {"neutral_warm", "calm_precise", "careful_concerned", "serious_low_energy", "memory_confident",
         "memory_uncertain", "curious_searching", "playful_light", "relieved", "firm_boundary"}


def uuid7() -> str:
    """RFC 9562 UUIDv7: 48-bit unix ms timestamp, version 7, variant 10, random tail."""
    import time
    ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rand = int.from_bytes(secrets.token_bytes(10), "big")
    val = (ms << 80) | (0x7 << 76) | ((rand >> 62) & 0xFFF) << 64 | (0b10 << 62) | (rand & ((1 << 62) - 1))
    h = f"{val:032x}"
    return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def _sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "X-Spyke-Request": "1", "Content-Type": "application/json"}


def _post(client, base_url: str, engagement_id: str, token: str, body: dict) -> dict:
    r = client.post(f"{base_url}/api/engagements/{engagement_id}/chat/messages", json=body,
                    headers={**_headers(token), "Origin": base_url})
    r.raise_for_status()
    return r.json()


def stage_audio(wav_path: str | pathlib.Path, media_dir: str | pathlib.Path | None = None) -> tuple[str, str]:
    """Copy the prompt WAV into SPYKE_MEDIA_DIR under a fresh name; returns (media_name, sha256)."""
    root = pathlib.Path(media_dir or os.environ.get("SPYKE_MEDIA_DIR", DEFAULT_MEDIA_DIR))
    root.mkdir(parents=True, exist_ok=True)
    name = f"enroll-{uuid7()}.wav"
    dest = root / name
    shutil.copyfile(wav_path, dest)
    return name, _sha256(dest)


def prompt_body(text: str, media_name: str, audio_sha256: str, voice: str, duration_seconds: float,
                tone: str = "neutral_warm") -> dict:
    if tone not in TONES:
        raise ValueError(f"unknown audio tone {tone!r}")
    return {"exchange_id": uuid7(), "txn_id": uuid7(), "thread_id": "main", "text": text,
            "atoms": [{"kind": "audio", "title": f"{voice} prompt",
                       "payload": {"media_ref": f"/api/media/{media_name}"},
                       "provenance": {"tone": tone, "audio_sha256": audio_sha256,
                                      "audio_provenance": AUDIO_PROVENANCE,
                                      "duration_seconds": float(duration_seconds), "voice": voice}}]}


def post_prompt(text: str, wav_path: str | pathlib.Path, voice: str, duration_seconds: float, *,
                token: str | None = None, engagement_id: str | None = None, base_url: str | None = None,
                media_dir=None, tone: str = "neutral_warm", client=None) -> dict:
    """Post one spoken prompt (text + audio atom) as the host agent."""
    tok = token or os.environ.get("SPYKE_ENROLL_GRANT", "")
    eid = engagement_id or os.environ.get("SPYKE_ENROLL_ENGAGEMENT_ID", "")
    if not tok or not eid:
        raise RuntimeError("spyke enrollment display needs SPYKE_ENROLL_GRANT and SPYKE_ENROLL_ENGAGEMENT_ID")
    base = base_url or os.environ.get("SPYKE_API_URL", DEFAULT_URL)
    name, sha = stage_audio(wav_path, media_dir)
    body = prompt_body(text, name, sha, voice, duration_seconds, tone)
    if client is None:
        import httpx
        with httpx.Client(timeout=httpx.Timeout(10, connect=2), trust_env=False) as c:
            return _post(c, base, eid, tok, body)
    return _post(client, base, eid, tok, body)


def heard_body(text: str) -> dict:
    """The heard transcript, explicitly labelled as the agent repeating what it heard (never as the user's row)."""
    return {"exchange_id": uuid7(), "txn_id": uuid7(), "thread_id": "main", "text": f"Heard: {text}", "atoms": []}


def post_heard(text: str, *, token: str | None = None, engagement_id: str | None = None,
               base_url: str | None = None, client=None) -> dict:
    tok = token or os.environ.get("SPYKE_ENROLL_GRANT", "")
    eid = engagement_id or os.environ.get("SPYKE_ENROLL_ENGAGEMENT_ID", "")
    if not tok or not eid:
        raise RuntimeError("spyke enrollment display needs SPYKE_ENROLL_GRANT and SPYKE_ENROLL_ENGAGEMENT_ID")
    base = base_url or os.environ.get("SPYKE_API_URL", DEFAULT_URL)
    if client is None:
        import httpx
        with httpx.Client(timeout=httpx.Timeout(10, connect=2), trust_env=False) as c:
            return _post(c, base, eid, tok, heard_body(text))
    return _post(client, base, eid, tok, heard_body(text))
