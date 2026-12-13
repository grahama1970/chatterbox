#!/usr/bin/env python3
"""Retract one row in the play-watch log - by appending, never by editing (item 402).

A synthetic clip played to the Jabra was captured by the production watcher and written as reply_measured, so the live
count claimed two human replies when it had one. A false reply is the worst artifact this lane can hold: every rate
downstream inherits it. This command appends a retraction row that carries the retracted row's own measured fields, so
what was withheld stays visible, and the report withholds that row from every count.

    python3 scripts/retract_row.py --at 2026-12-13T10:09:35-05:00 --reason "..."            # dry run
    python3 scripts/retract_row.py --at ... --reason "..." --execute                       # append

Refuses when the target row is cited by a readout receipt already on disk, because retracting evidence a published
receipt relied on needs a human decision (--force overrides, and records which receipts cited it).
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import sys

LOG = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl")
READOUTS = LOG.parent / "readouts"


def load(log: pathlib.Path) -> list[dict]:
    if not log.exists():
        return []
    rows = []
    for line in log.read_text().splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def citing_receipts(at: str, readouts: pathlib.Path | None = None) -> list[str]:
    """Which published readouts already counted the row being retracted."""
    hits = []
    readouts = readouts or READOUTS
    if not readouts.exists():
        return hits
    for f in sorted(readouts.glob("readout-*.json")):
        try:
            if at in f.read_text():
                hits.append(str(f))
        except OSError:
            continue
    return hits


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", type=pathlib.Path, default=LOG)
    ap.add_argument("--at", required=True, help="the retracted row's timestamp, exactly as logged")
    ap.add_argument("--reason", required=True)
    ap.add_argument("--by", default="play_watcher/retract_row.py")
    ap.add_argument("--force", action="store_true", help="retract even if a published readout cited the row")
    ap.add_argument("--execute", action="store_true", help="append the retraction (default: dry run)")
    ap.add_argument("--readouts", type=pathlib.Path, default=READOUTS,
                    help="where to look for receipts that already cite the row (default: the live readouts)")
    a = ap.parse_args(argv)

    rows = load(a.log)
    targets = [r for r in rows if str(r.get("at")) == a.at and r.get("reply_classification") != "retraction"]
    if not targets:
        print(f"REFUSED: no row at {a.at} in {a.log}", file=sys.stderr)
        return 3
    if any(r.get("reply_classification") == "retraction" for r in rows if str(r.get("retracts_at")) == a.at):
        print(f"REFUSED: {a.at} is already retracted", file=sys.stderr)
        return 4
    target = targets[-1]

    cited = citing_receipts(a.at, a.readouts)
    if cited and not a.force:
        print(f"REFUSED: {a.at} is cited by {len(cited)} published readout(s):", file=sys.stderr)
        for c in cited:
            print(f"  {c}", file=sys.stderr)
        print("Retracting evidence a receipt relied on needs a human decision; pass --force to record that.", file=sys.stderr)
        return 5

    row = {
        "schema": "chatterbox.play_watch.v1",
        "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "attempt": None,
        "playbacks_in_session": None,
        "reply_classification": "retraction",
        "retracts_at": a.at,
        "reason": a.reason,
        "retracted_by": a.by,
        "cited_by": cited,
        # The withheld row's own measured fields travel with the retraction: a retraction that hides what it removed
        # would be worse than the false row it corrects.
        "retracted_row": {k: target.get(k) for k in
                          ("reply_classification", "gap_s", "capture", "playback_sink", "rehearsal")
                          if target.get(k) is not None},
    }
    print(json.dumps(row, indent=2))
    if not a.execute:
        print("(dry run - pass --execute to append)", file=sys.stderr)
        return 0
    with a.log.open("a") as fh:
        fh.write(json.dumps(row) + "\n")
    print(f"retracted {a.at} in {a.log}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
