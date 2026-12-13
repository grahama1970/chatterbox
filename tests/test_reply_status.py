"""Item 434(c): one line that answers only the question a person asks."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _status(tmp_path: pathlib.Path, rows: list[dict], presence: list[dict] | None = None) -> str:
    log = tmp_path / "play-watch.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    if presence:
        (tmp_path / "presence.jsonl").write_text("\n".join(json.dumps(r) for r in presence) + "\n")
    env = {**os.environ, "CHATTERBOX_LOG": str(log)}
    q = subprocess.run(["bash", str(ROOT / "scripts" / "reply_status.sh")], capture_output=True, text=True, env=env,
                       timeout=180)
    return q.stdout


BASE = {"playbacks_in_session": 1, "playback_end_s": 2.6, "gap_s": 0.5, "reply_classification": "reply_measured"}


def test_it_says_no_and_names_the_one_thing_it_waits_for(tmp_path):
    out = _status(tmp_path, [{"at": "2026-12-13T13:00:00-05:00", "reply_classification": "no_audible_speech"}])
    assert out.startswith("NO - no usable human reply"), out
    assert "Waiting for:" in out
    # Review finding on item 434(c): answer ONLY the person's question. No instrument talk in the output.
    assert out.strip().count("\n") == 0, f"exactly one line, got: {out!r}"
    for banned in ("sessions measured", "could measure", "classified as replies", "bucket", "ended_by"):
        assert banned not in out, f"instrument talk leaked into the one-line answer: {banned!r} in {out!r}"


def test_an_awaiting_row_is_named_with_the_command_that_clears_it(tmp_path):
    out = _status(tmp_path, [{**BASE, "at": "2026-12-13T13:00:00-05:00", "turn_id": "turn-A"}])
    assert "your confirmation on 1 measured reply row(s)" in out, out
    assert "confirm_reply.py --at 2026-12-13T13:00:00-05:00 --spoke yes" in out


def test_the_yes_line_is_exactly_the_status_and_nothing_else(tmp_path):
    out = _status(tmp_path, [{**BASE, "at": "2026-12-13T13:00:00-05:00", "turn_id": "turn-A"}],
                  presence=[{"presence_signal": "operator_confirmation", "at": "2026-12-13T13:00:00-05:00",
                             "spoke": "yes", "by": "graham", "ts": "2026-12-13T18:00:00Z"}])
    assert out.strip() == "YES - 1 usable human reply row(s) on record.", out
    assert "run `bash" not in out, "no unsolicited instruction appended to the YES answer"
