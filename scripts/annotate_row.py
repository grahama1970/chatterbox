#!/usr/bin/env python3
"""Annotate one row in the play-watch log, by appending (item 407).

A row that survives examination should carry the evidence that justified keeping it, or the lane's first measured reply
is the same unevidenced number it was before. This appends an `annotation` row naming the annotated timestamp, the
verdict, and the evidence itself. It never edits the original and never changes what the row counts as.

    python3 scripts/annotate_row.py --at <iso> --verdict HUMAN_REPLY --evidence '<json>' --reason '...'
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import sys

LOG = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", type=pathlib.Path, default=LOG)
    ap.add_argument("--at", required=True, help="the annotated row's timestamp, exactly as logged")
    ap.add_argument("--verdict", required=True, choices=["HUMAN_REPLY", "RENDER_OR_RIG", "UNKNOWN", "TEST_TRAFFIC"])
    ap.add_argument("--evidence", required=True, help="JSON object with the measurements behind the verdict")
    ap.add_argument("--reason", required=True)
    ap.add_argument("--turn-id", help="the turn this row answered (makes it attributable corpus material)")
    ap.add_argument("--test-traffic", action="store_true",
                    help="mark this session as operator/test traffic (item 411): counted, but not in the live numbers")
    ap.add_argument("--by", default="annotate_row.py")
    ap.add_argument("--execute", action="store_true")
    a = ap.parse_args(argv)

    # Item 411 (review finding): the reader only recognises a retrospective mark when it carries a REASON, so a
    # whitespace-only reason must be refused HERE - a writer that appends a mark the reader ignores is a fail-open.
    if not a.reason or not a.reason.strip():
        print("REFUSED: --reason is empty. A mark without a stated reason cannot distinguish operator test traffic "
              "from the room, so it must not be written.", file=sys.stderr)
        return 5
    if not a.log.exists():
        print(f"REFUSED: no log at {a.log}", file=sys.stderr)
        return 3
    rows = [json.loads(l) for l in a.log.read_text().splitlines() if l.strip()]
    targets = [r for r in rows if str(r.get("at")) == a.at and r.get("reply_classification") not in ("annotation", "retraction")]
    if not targets:
        print(f"REFUSED: no row at {a.at}", file=sys.stderr)
        return 3
    try:
        evidence = json.loads(a.evidence)
    except json.JSONDecodeError as e:
        print(f"REFUSED: --evidence is not JSON: {e}", file=sys.stderr)
        return 4
    if not isinstance(evidence, dict) or not evidence:
        print("REFUSED: --evidence must be a non-empty JSON object", file=sys.stderr)
        return 4

    target = targets[-1]
    row = {"schema": "chatterbox.play_watch.v1",
           "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
           "attempt": None, "playbacks_in_session": None,
           "reply_classification": "annotation", "annotates_at": a.at,
           "verdict": a.verdict, "evidence": evidence, "reason": a.reason, "annotated_by": a.by,
           **({"turn_id": a.turn_id} if a.turn_id else {}),
           **({"test_traffic": True} if a.test_traffic else {}),
           # what the annotated row said, so the annotation cannot be read apart from its subject
           "annotated_row": {k: target.get(k) for k in ("reply_classification", "gap_s", "capture") if target.get(k) is not None}}
    print(json.dumps(row, indent=2))
    if not a.execute:
        print("(dry run - pass --execute to append)", file=sys.stderr)
        return 0
    with a.log.open("a") as fh:
        fh.write(json.dumps(row) + "\n")
    print(f"annotated {a.at}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
