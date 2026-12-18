#!/usr/bin/env python3
"""Item 462: label who spoke for every turn that :8020 saved audio for.

Claims `listener.final_transcript` events from the :8019 journal, verifies the saved WAV against the hash on the
event, scores it with scripts/speaker_producer.py (full-turn voiceprint, fail-closed), and journals
`speaker.verification.completed` with causation_id = the final_transcript event_id. The event id is derived from the
source event id, so a retry after a crash cannot create a second label (the journal answers 409 and we ack).

Events with no audio_path are acked and skipped (nothing to score). A missing file or a hash mismatch is acked with a
logged error and NO label: the reader then sees an unidentified turn, never a guess.

Usage: speaker_worker.py --once | --loop [--interval 1.0]
Path mapping for a containerised :8020: --map /container/dir=/host/dir (repeatable).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
import time

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import speaker_producer as sp  # noqa: E402

BASE = "http://127.0.0.1:8019"
CONSUMER = "chatterbox-speaker-worker"


def host_path(path: str, maps: list[tuple[str, str]]) -> pathlib.Path:
    for src, dst in maps:
        if path == src or path.startswith(src.rstrip("/") + "/"):
            return pathlib.Path(dst.rstrip("/") + path[len(src.rstrip("/")):])
    return pathlib.Path(path)


def inside(path: pathlib.Path, roots: list[pathlib.Path]) -> bool:
    """True only if the fully resolved path (symlinks and '..' followed) is under one of the allowed audio roots."""
    try:
        real = path.resolve(strict=True)
    except OSError:
        return False
    return any(real.is_relative_to(r.resolve()) for r in roots)


def process(event: dict, maps: list[tuple[str, str]], client: httpx.Client, post_memory: bool = True,
            roots: list[pathlib.Path] | None = None) -> dict:
    """Return {status, ...}. status: labelled | no_audio | skipped_error. Raises only for transient transport errors.
    `roots` are the only directories an event's audio_path may point into (default: the host side of --map)."""
    payload = event.get("payload") or {}
    if event.get("type") != "listener.final_transcript" or not payload.get("audio_path"):
        return {"status": "no_audio", "event_id": event.get("event_id")}
    roots = roots if roots is not None else [pathlib.Path(dst) for _, dst in maps]
    if bool(event.get("mocked")) == bool(event.get("live")):  # exactly one provenance flag must be set
        return {"status": "skipped_error", "event_id": event["event_id"], "error": "mocked/live flags are not exclusive"}
    wav = host_path(payload["audio_path"], maps)
    if not inside(wav, roots):
        return {"status": "skipped_error", "event_id": event["event_id"], "error": "audio_path outside the allowed audio roots"}
    try:
        data = wav.read_bytes()
    except OSError as exc:
        return {"status": "skipped_error", "event_id": event["event_id"], "error": f"wav unreadable: {type(exc).__name__}"}
    if hashlib.sha256(data).hexdigest() != payload.get("audio_sha256"):
        return {"status": "skipped_error", "event_id": event["event_id"], "error": "wav sha256 differs from event"}
    # Physical mic audio (no digital sender tag) went speakers->room->mic: score it against mic-channel enrollment.
    channel = None if payload.get("sender") else "mic"
    out = sp.verify_turn(wav, event["session_id"], event["turn_id"], event["event_id"],
                         mocked=bool(event.get("mocked")), live=bool(event.get("live")), channel=channel)
    out["event"]["event_id"] = f"evt-spk-{event['event_id']}"  # deterministic: retry never double-labels
    sender = payload.get("sender")  # digital feed tag from :8020; None = physical mic. Recorded, never trusted over the voiceprint.
    if isinstance(sender, str) and sender:
        sp_payload = out["event"]["payload"]
        sp_payload["sender"] = sender
        sp_payload["sender_agrees"] = out["verdict"].get("matched") == sender
        out["event"]["receipt_hash"] = hashlib.sha256(json.dumps(sp_payload, sort_keys=True).encode()).hexdigest()
    r = client.post(f"{BASE}/v1/listener/events", json=out["event"])
    if r.status_code != 409:  # 409 = already journaled by an earlier attempt
        r.raise_for_status()
    memory = None
    # Resolution and its journal write are retried independently of the label: on a retry the label answers 409, but
    # Memory resolution / memory.speaker_resolved may not have completed, so they always run (both are idempotent:
    # speaker_evidence_id and evt-mspk-<id> are deterministic, and a 409 on the journal write is tolerated).
    if post_memory:
        memory = sp.post(sp.MEMORY_URL, out["resolve"])
        # Journal Memory's answer so chat_projection's chain (memory.speaker_resolved -> memory.intent_resolved) can start.
        rev = {"schema": "embry.voice_event.v2", "event_id": f"evt-mspk-{event['event_id']}",
               "session_id": event["session_id"], "turn_id": event["turn_id"], "type": "memory.speaker_resolved",
               "created_at": out["event"]["created_at"], "causation_id": event["event_id"],
               "correlation_id": event["session_id"], "producer": sp.PRODUCER,
               "mocked": bool(event.get("mocked")), "live": bool(event.get("live")),
               "artifact_hashes": {}, "payload": {
                   "status": memory.get("status"), "speaker_id": memory.get("speaker_id"),
                   "confidence": memory.get("confidence"), "allow_personal_memory": memory.get("allow_personal_memory"),
                   "speaker_evidence_id": out["resolve"]["speaker_evidence_id"]}}
        rev["receipt_hash"] = hashlib.sha256(json.dumps(rev["payload"], sort_keys=True).encode()).hexdigest()
        rr = client.post(f"{BASE}/v1/listener/events", json=rev)
        if rr.status_code != 409:
            rr.raise_for_status()
    return {"status": "labelled", "event_id": event["event_id"], "verdict": out["verdict"],
            "journal_status": r.status_code, "memory_status": (memory or {}).get("status")}


def run_once(maps: list[tuple[str, str]], limit: int = 20, post_memory: bool = True,
             roots: list[pathlib.Path] | None = None) -> list[dict]:
    results = []
    with httpx.Client(timeout=15) as client:
        r = client.post(f"{BASE}/v1/listener/events/claim",
                        json={"consumer_name": CONSUMER, "limit": limit, "lease_seconds": 120})
        r.raise_for_status()
        for event in r.json()["events"]:
            try:
                res = process(event, maps, client, post_memory, roots)
            except httpx.HTTPError as exc:  # transient: leave unacked, the lease expires and it is retried
                results.append({"status": "retry_later", "event_id": event.get("event_id"), "error": str(exc)})
                continue
            except Exception as exc:  # poison event (bad fields, undecodable audio): no label, ack, keep the loop alive
                res = {"status": "skipped_error", "event_id": event.get("event_id"),
                       "error": f"{type(exc).__name__}: {exc}"[:200]}
            client.post(f"{BASE}/v1/listener/events/ack",
                        json={"consumer_name": CONSUMER, "event_id": event["event_id"]}).raise_for_status()
            results.append(res)
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--map", action="append", default=[], help="container_dir=host_dir")
    ap.add_argument("--audio-root", action="append", default=[], help="extra directory an audio_path may live in")
    ap.add_argument("--no-memory", action="store_true", help="journal the label but do not call Memory /speaker/resolve")
    a = ap.parse_args(argv)
    maps = [tuple(m.split("=", 1)) for m in a.map]
    if not (a.once or a.loop):
        ap.error("pass --once or --loop")
    roots = [pathlib.Path(dst) for _, dst in maps] + [pathlib.Path(r) for r in a.audio_root]
    while True:
        try:
            for res in run_once(maps, post_memory=not a.no_memory, roots=roots):
                print(json.dumps(res, default=str), flush=True)
        except httpx.HTTPError as exc:  # journal down: report and retry, never die in --loop
            print(json.dumps({"status": "journal_unavailable", "error": str(exc)[:200]}), flush=True)
            if a.once:
                return 1
        if a.once:
            return 0
        time.sleep(a.interval)


if __name__ == "__main__":
    raise SystemExit(main())
