#!/usr/bin/env python3
"""Record which prompt clip a drill run used, so a reply can be tied to the clip that prompted it (item 398).

The drill resolves its render at run time (explicit path, env, canonical clip, or a clip synthesized with espeak-ng from
the very line the speaker is told to say). Until this existed, none of that reached the log: a measured reply carried
its transcript and reference text but nothing about the prompt, and a synthesized clip lived only in /tmp where it was
indistinguishable from one that had been used.

Two rules from the item:
  * a synthesized clip is copied to a DURABLE directory, so the recorded path still resolves after a reboot;
  * the row carries the source TEXT as well as the path, so cleaning up an old clip cannot make the row unreadable
    (the refute condition: text provenance survives, a hard path may not).

    python3 scripts/drill_provenance.py --log LOG --render PATH --provenance TEXT --line TEXT \
        [--sink S] [--mic M] [--wait 6] [--durable-dir DIR] [--dry-run]
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import shutil
import sys

CLASS = "drill_invoked"
DEFAULT_DURABLE = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/prompts")


def make_durable(render: pathlib.Path, durable_dir: pathlib.Path, stamp: str) -> pathlib.Path | None:
    """Copy a synthesized clip somewhere that survives /tmp cleanup. Returns the new path, or None if it failed."""
    try:
        durable_dir.mkdir(parents=True, exist_ok=True)
        dest = durable_dir / f"prompt-{stamp}{render.suffix or '.wav'}"
        if not dest.exists():
            shutil.copy2(render, dest)
        return dest
    except OSError:
        return None


def record(log: pathlib.Path, render: pathlib.Path, provenance: str, line: str,
           sink: str | None = None, mic: str | None = None, wait_s: float | None = None,
           durable_dir: pathlib.Path | None = None, dry_run: bool = False) -> dict:
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    synthesized = "synthesized" in provenance.lower()
    durable = None
    if synthesized and durable_dir is not None:
        durable = make_durable(render, durable_dir, stamp)
    row = {"schema": "chatterbox.play_watch.v1",
           "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "attempt": None, "playbacks_in_session": None,
           "reply_classification": CLASS,
           # the clip that prompted this run: path as used, plus the durable copy when one was made
           "render_used": str(durable or render),
           "render_as_invoked": str(render),
           "render_provenance": provenance,
           # TEXT provenance, so a row survives the clip's own cleanup (the item's refute condition)
           "render_line": line,
           "render_durable": bool(durable),
           "sink": sink, "mic": mic, "wait_s": wait_s}
    if synthesized and durable is None:
        row["render_durable_note"] = ("the clip was synthesized into a temporary file and could not be copied to a "
                                      "durable location; the source line is recorded so this row stays readable")
    if not dry_run:
        with log.open("a") as fh:
            fh.write(json.dumps(row) + "\n")
    return row


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--log", required=True, type=pathlib.Path)
    ap.add_argument("--render", required=True, type=pathlib.Path)
    ap.add_argument("--provenance", required=True)
    ap.add_argument("--line", required=True)
    ap.add_argument("--sink")
    ap.add_argument("--mic")
    ap.add_argument("--wait", type=float, default=None)
    ap.add_argument("--durable-dir", type=pathlib.Path, default=DEFAULT_DURABLE)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if not args.render.is_file():
        raise SystemExit(f"render does not exist, so nothing can be recorded about it: {args.render}")
    row = record(args.log, args.render, args.provenance, args.line, args.sink, args.mic, args.wait,
                 args.durable_dir, args.dry_run)
    print(json.dumps(row, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
