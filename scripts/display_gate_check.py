#!/usr/bin/env python3
"""Offline check for the PAM-01 spoken delivery-confirmation gate (item 461).

Given a spyke.display_observation.v2 inline-display observation JSON and the independently expected bindings
(message_id, engagement_id, thread_id, revision, case_sha256, snapshot_manifest_digest), prints ALLOW or WITHHOLD
with the reason. Same function the voice path calls (audible_exchange.check_delivery_claim); this wrapper is the
offline evidence Spyke and Sparta asked for.

CLI: display_gate_check.py --observation obs.json --expected exp.json [--claim-text "I've included the evidence case..."]
"""
from __future__ import annotations
import argparse, json, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import audible_exchange as ae

DEFAULT_CLAIM = "I've included the evidence case and relevant sources here for you to review."
EXPECTED_KEYS = ("message_id", "engagement_id", "thread_id", "revision", "case_sha256", "snapshot_manifest_digest",
                 "citation_keys", "record_hashes")


def check(observation: dict | None, expected: dict | None, claim_text: str = DEFAULT_CLAIM, now: float | None = None) -> dict:
    reason = ae.check_delivery_claim(claim_text, observation, expected, now=now)
    return {"decision": "WITHHOLD" if reason else "ALLOW", "reason": reason or "observation matches expected bindings",
            "claim_text": claim_text}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--observation", default="", help="observation JSON path (omit to test missing)")
    ap.add_argument("--expected", required=True, help="expected bindings JSON path")
    ap.add_argument("--claim-text", default=DEFAULT_CLAIM)
    ap.add_argument("--now", type=float, default=None)
    a = ap.parse_args(argv)
    obs = json.loads(Path(a.observation).read_text()) if a.observation else None
    exp = json.loads(Path(a.expected).read_text())
    out = check(obs, exp, a.claim_text, a.now if a.now is not None else time.time())
    print(json.dumps(out))
    return 0 if out["decision"] == "ALLOW" else 3


if __name__ == "__main__":
    raise SystemExit(main())
