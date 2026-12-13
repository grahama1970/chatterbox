#!/usr/bin/env python3
"""Item 432: the presence signal for a measured reply, kept OUTSIDE the audio.

Why this exists, with item 431's measurements: no audio feature separates the lane's only candidate human reply from
two rows that were provably recorded in an empty room. Level (0.551 vs 0.079/0.018), waveform correlation (0.111 vs
0.052/0.106) and a post-playback quiet gap (0.19 vs 0.22/0.46) all overlap. The acceptance decision was being made from
the same audio the bleed contaminates, so it cannot be re-tuned into correctness. This records a human's own statement
that they spoke, which the audio cannot supply, and the report refuses any reply row without one.

Fail-closed: a row with no presence record is NOT usable. `--spoke no` is a denial and is kept as evidence.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sys

DEFAULT_LOG = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl")


def presence_path(log_path: pathlib.Path) -> pathlib.Path:
    env = os.environ.get("CHATTERBOX_PRESENCE")
    return pathlib.Path(env) if env else log_path.parent / "presence.jsonl"


def _rows(log_path: pathlib.Path) -> list[dict]:
    """Every parseable row that carries a classification (a half-written trailing line is skipped, never guessed at)."""
    out: list[dict] = []
    if not log_path.exists():
        return out
    for line in log_path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("reply_classification"):
            out.append(row)
    return out


def row_exists(log_path: pathlib.Path, at: str) -> bool:
    return any(str(r.get("at")) == at for r in _rows(log_path))


def nearby_rows(log_path: pathlib.Path, at: str, within_minutes: float = 15.0) -> list[dict]:
    """The rows closest to a timestamp the caller got wrong, so a typo is not mistaken for a missing reply.

    Item 434(b): the refusal must show what DOES exist near the timestamp. Nearest first, the ones that could be a
    reply candidate named by their classification and turn, so the operator can copy the right value.
    """
    import datetime as _dt
    try:
        want = _dt.datetime.fromisoformat(at)
    except ValueError:
        return []
    if want.tzinfo is None:
        want = want.astimezone()
    scored: list[tuple[float, dict]] = []
    for r in _rows(log_path):
        try:
            got = _dt.datetime.fromisoformat(str(r.get("at")))
        except ValueError:
            continue
        if got.tzinfo is None:
            got = got.astimezone()
        delta = abs((got - want).total_seconds())
        if delta <= within_minutes * 60:
            scored.append((delta, r))
    scored.sort(key=lambda x: x[0])
    return [r for _, r in scored]


def record(log_path: pathlib.Path, at: str, spoke: bool, by: str, reason: str | None) -> dict:
    """Append one presence decision. Refuses a timestamp that names no row, so a confirmation cannot float free."""
    if not row_exists(log_path, at):
        near = nearby_rows(log_path, at)
        msg = [f"refused: no row at {at} in {log_path} - a presence record must name the row it confirms"]
        if near:
            msg.append(f"rows that DO exist near that timestamp ({len(near)} within 15 min, nearest first):")
            for r in near[:6]:
                msg.append(f"  {r.get('at')}  {r.get('reply_classification')}"
                           f"  turn {r.get('turn_id') or '-'}"
                           f"  playbacks_in_session {r.get('playbacks_in_session')}")
            msg.append("copy one of those timestamps exactly, or run --show to list every presence record")
        else:
            msg.append("nothing in the log is within 15 minutes of that timestamp, so this is not a near-miss: "
                       "either the run never wrote a row, or the timestamp is from a different machine's clock")
        raise SystemExit("\n".join(msg))
    rec = {
        "presence_signal": "operator_confirmation",
        "at": at,
        "spoke": "yes" if spoke else "no",
        "by": by,
        "reason": reason,
        "ts": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    p = presence_path(log_path)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Record whether the operator actually spoke during a candidate reply row.")
    ap.add_argument("--at", required=True, help="the row's `at` timestamp, exactly as the log carries it")
    ap.add_argument("--spoke", required=True, choices=["yes", "no"], help="did you speak during that reply window?")
    ap.add_argument("--by", default=os.environ.get("USER", "operator"))
    ap.add_argument("--reason", default=None)
    ap.add_argument("--log", default=os.environ.get("CHATTERBOX_LOG") or str(DEFAULT_LOG), type=pathlib.Path,
                    help="the watch log the row lives in (defaults to $CHATTERBOX_LOG, else the live log)")
    ap.add_argument("--show", action="store_true", help="print the presence file's records and exit")
    args = ap.parse_args(argv)

    if args.show:
        p = presence_path(args.log)
        print(json.dumps({"presence_file": str(p),
                          "records": ([json.loads(x) for x in p.read_text().splitlines() if x.strip()]
                                      if p.exists() else [])}, indent=2))
        return 0

    rec = record(args.log, args.at, args.spoke == "yes", args.by, args.reason)
    print(json.dumps({"recorded": rec, "presence_file": str(presence_path(args.log))}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
