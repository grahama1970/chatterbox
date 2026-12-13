"""Item 433: the one human-reply command. Its contract is what it refuses and what it says BEFORE it runs."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "reply_try.sh"


def _run(tmp_path: pathlib.Path, log_rows: list[dict], extra_env: dict | None = None) -> subprocess.CompletedProcess:
    log = tmp_path / "play-watch.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in log_rows) + "\n")
    env = {**os.environ, "CHATTERBOX_LOG": str(log), "CHATTERBOX_RECEIPT_DIR": str(tmp_path / "receipts"),
           **(extra_env or {})}
    return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env,
                          stdin=subprocess.DEVNULL, timeout=120)


def test_it_states_what_counts_as_proof_before_it_runs(tmp_path):
    """The operator must know the rules before speaking, not after the lane says 'no reply'."""
    q = _run(tmp_path, [{"at": "2026-12-13T13:00:00-05:00", "reply_classification": "no_audible_speech",
                         "playbacks_in_session": 1}])
    head = q.stdout.split("--- window check ---")[0]
    assert "WHAT WOULD COUNT AS PROOF" in head
    assert "counted_stream_end" in head
    assert "playbacks_in_session == 1" in head
    assert "YOUR OWN confirmation" in head
    assert "WHAT WOULD NOT COUNT" in head


def test_an_unclean_window_refuses_to_play_and_still_writes_a_receipt(tmp_path):
    """Refute condition: report the measured reason. A busy window is not a broken lane, and it must not play into the
    previous capture (that session cannot measure a person at all)."""
    import datetime as dt
    now = dt.datetime.now().astimezone()
    q = _run(tmp_path, [{"at": now.isoformat(), "reply_classification": "no_audible_speech",
                         "playbacks_in_session": 1, "reply": {"start_s": 0.4, "duration_s": 2.6},
                         "playback_end_s": 2.6}])
    assert q.returncode == 8, (q.returncode, q.stdout[-400:])
    assert "BUSY" in q.stdout
    assert "Nothing was played" in q.stdout
    receipts = sorted((tmp_path / "receipts").glob("reply-try-*.json"))
    assert len(receipts) == 1, f"exactly one receipt, in this run's own directory: {receipts}"
    d = json.loads(receipts[0].read_text())
    assert d["schema"] == "chatterbox.reply_try.v1"
    assert d["outcome"] == "BUSY"
    assert d["proves_reply_path"] is False
    assert "no playback was made" in d["why"]


def test_a_missing_measurability_figure_prints_cannot_say_rather_than_a_number(tmp_path):
    """Executed, not inspected: with an unreadable readout the command must print CANNOT SAY instead of a false 'no'.
    The previous version of this test grepped the script's source, which is implementation texture, not behaviour."""
    stub = tmp_path / "broken_readout.py"
    stub.write_text("import sys\nsys.exit(1)\n")
    log = tmp_path / "play-watch.jsonl"
    log.write_text(json.dumps({"at": "2026-12-13T13:00:00-05:00", "reply_classification": "no_audible_speech",
                               "playbacks_in_session": 1}) + "\n")
    env = {**os.environ, "CHATTERBOX_LOG": str(log), "CHATTERBOX_RECEIPT_DIR": str(tmp_path / "receipts"),
           "CHATTERBOX_DAY_READOUT": str(stub)}
    q = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env,
                       stdin=subprocess.DEVNULL, timeout=180)
    assert "CANNOT SAY" in q.stdout, q.stdout[-600:]
    receipts = sorted((tmp_path / "receipts").glob("reply-try-*.json"))
    assert receipts
    d = json.loads(receipts[0].read_text())
    assert d["proves_no_speaker_path"] is None, d
    assert d["proves_reply_path"] is False
