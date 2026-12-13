#!/usr/bin/env python3
"""Retention for drill prompt clips (item 399).

Item 398 copies every synthesized prompt clip into a durable directory and points a log row at it. Nothing pruned them:
each run leaves ~115 KB, and the lane is run by hand. This command states one age-based rule and applies it only on
request.

Two rules from the item:

* dry-run is the default; nothing is deleted without ``--execute``;
* a clip named as the prompt of a ``reply_measured`` row is NEVER deleted - those clips are the evidence for the lane's
  one success signal.

Cost (the item's refute condition): identifying "used by a measured reply" needs one pass over the log, so the log is
read ONCE per invocation and the scan is measured and printed (rows + milliseconds). Every clip is then looked up in
that set, so the cost is O(rows + files), never O(rows x files). If that ever stops being true the printout makes it
visible rather than silently slower each run.

    python3 scripts/prompt_retention.py [--dir DIR] [--log LOG] [--older-than-days 7] [--execute] [--json]
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import sys
import time

DEFAULT_DIR = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/prompts")
DEFAULT_LOG = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl")


def scan_log(log: pathlib.Path) -> tuple[set[str], set[str], int, float]:
    """One pass: (clips named by a MEASURED reply, all clips named anywhere, rows read, seconds).

    Reading the log once and answering from a set is what keeps the cost from growing with every file (the item's
    refute condition). A second pass per clip would be O(rows x files).
    """
    measured: set[str] = set()
    named: set[str] = set()
    rows = 0
    t0 = time.perf_counter()
    try:
        with log.open() as fh:
            for line in fh:
                if not line.strip():
                    continue
                rows += 1
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                for key in ("render_used", "render_as_invoked"):
                    val = row.get(key)
                    if val:
                        named.add(str(pathlib.Path(val)))
                        if row.get("reply_classification") == "reply_measured":
                            measured.add(str(pathlib.Path(val)))
    except OSError as exc:
        # Independent review B1: returning empty sets here turned a typo'd or rotated log into "nothing is measured",
        # which made EVERY clip a candidate - and --execute would then delete the very evidence this rule protects.
        # A missing source of truth is fatal, not permissive.
        raise SystemExit(f"cannot read the log at {log} ({type(exc).__name__}: {exc}); refusing to plan any deletion "
                         f"without the evidence that says which clips are measured")
    return measured, named, rows, time.perf_counter() - t0


def plan(dir_: pathlib.Path, log: pathlib.Path, older_than_days: float) -> dict:
    measured, named, rows, scan_s = scan_log(log)
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=older_than_days)
    candidates, kept_measured, kept_young = [], [], []
    for path in sorted(dir_.glob("prompt-*.wav")):
        key = str(pathlib.Path(path).resolve())
        try:
            mtime = datetime.datetime.fromtimestamp(path.stat().st_mtime, tz=datetime.timezone.utc)
        except OSError:
            continue
        if key in measured:
            kept_measured.append(str(path))
        elif mtime >= cutoff:
            kept_young.append(str(path))
        else:
            candidates.append({"path": str(path), "age_hours": round(
                (datetime.datetime.now(datetime.timezone.utc) - mtime).total_seconds() / 3600, 1),
                "named_by_any_row": key in named})
    return {"rule": f"prompt clips older than {older_than_days:g} day(s) are prunable, EXCEPT any clip named by a "
                    f"reply_measured row",
            "evidence": {"measured_clips_named": len(measured), "rows_named_any_clip": len(named)},
            "dir": str(dir_), "log": str(log),
            "scan": {"rows": rows, "seconds": round(scan_s, 4), "passes": 1,
                     "note": "one pass over the log; per-file lookups are set membership"},
            "would_delete": candidates, "kept_because_measured": kept_measured,
            "kept_because_young": kept_young,
            "counts": {"candidates": len(candidates), "kept_measured": len(kept_measured),
                       "kept_young": len(kept_young)}}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=pathlib.Path, default=DEFAULT_DIR)
    ap.add_argument("--log", type=pathlib.Path, default=DEFAULT_LOG)
    ap.add_argument("--older-than-days", type=float, default=7.0)
    ap.add_argument("--execute", action="store_true", help="actually delete the listed clips")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--accept-no-evidence", action="store_const", const=True, default=None,
                    help="proceed even though the log names no prompt clip (after verifying that is expected)")
    args = ap.parse_args(argv)

    if not args.dir.is_dir():
        raise SystemExit(f"no prompt directory at {args.dir}")
    result = plan(args.dir, args.log, args.older_than_days)
    # A log that names no measured clip while clips exist means the evidence is absent, not that nothing was measured.
    if (not args.accept_no_evidence and result["counts"]["candidates"] > 0
            and result["evidence"]["measured_clips_named"] == 0
            and result["evidence"]["rows_named_any_clip"] == 0):
        print(f"refusing: {result['scan']['rows']} log row(s) name no prompt clip at all, so this log cannot say which "
              f"clips are evidence. Pass --accept-no-evidence if you have verified that is expected.",
              file=sys.stderr)
        return 3
    result["executed"] = False
    if args.execute:
        deleted, failed = [], []
        for item in result["would_delete"]:
            try:
                pathlib.Path(item["path"]).unlink()
                deleted.append(item["path"])
            except OSError as exc:
                failed.append({"path": item["path"], "error": f"{type(exc).__name__}: {exc}"})
        result["executed"] = True
        result["deleted"] = deleted
        result["failed"] = failed

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"rule : {result['rule']}")
        print(f"scan : {result['scan']['rows']} rows in {result['scan']['seconds']}s (1 pass)")
        print(f"would delete {len(result['would_delete'])} clip(s):")
        for item in result["would_delete"]:
            print(f"  {item['path']}  age {item['age_hours']}h"
                  + ("" if item["named_by_any_row"] else "  (named by no row at all)"))
        print(f"kept: {result['counts']['kept_measured']} clip(s) named by a measured reply, "
              f"{result['counts']['kept_young']} too young")
        if not args.execute:
            print("nothing deleted (dry run; pass --execute to apply)")
        else:
            print(f"deleted {len(result.get('deleted', []))} clip(s), {len(result.get('failed', []))} failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
