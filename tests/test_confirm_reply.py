"""Item 432: the presence signal, tested for what it must refuse as much as for what it accepts."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import confirm_reply  # noqa: E402


def _log(tmp_path: pathlib.Path, rows: list[dict]) -> pathlib.Path:
    p = tmp_path / "play-watch.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


A_ROW = {"at": "2026-12-13T13:10:32-05:00", "reply_classification": "reply_measured"}


def test_a_confirmation_that_names_no_row_is_refused(tmp_path, monkeypatch):
    """A presence record must be anchored to the row it confirms, or it could be reused to bless a different row."""
    log = _log(tmp_path, [A_ROW])
    monkeypatch.setenv("CHATTERBOX_PRESENCE", str(tmp_path / "presence.jsonl"))
    q = subprocess.run([sys.executable, str(SCRIPTS / "confirm_reply.py"), "--log", str(log),
                        "--at", "2026-01-01T00:00:00-05:00", "--spoke", "yes"],
                       capture_output=True, text=True)
    assert q.returncode != 0, q.stdout
    assert "no row at" in (q.stderr + q.stdout)
    assert not (tmp_path / "presence.jsonl").exists()


def test_yes_and_no_are_both_recorded_and_both_are_evidence(tmp_path, monkeypatch):
    log = _log(tmp_path, [A_ROW])
    monkeypatch.setenv("CHATTERBOX_PRESENCE", str(tmp_path / "presence.jsonl"))
    confirm_reply.record(log, A_ROW["at"], True, "graham", "I said that line")
    confirm_reply.record(log, A_ROW["at"], False, "graham", None)
    rows = [json.loads(x) for x in (tmp_path / "presence.jsonl").read_text().splitlines()]
    assert [r["spoke"] for r in rows] == ["yes", "no"]
    assert all(r["presence_signal"] == "operator_confirmation" for r in rows)


def test_the_report_fails_closed_without_a_confirmation():
    """The gate must be in the report, not only in the confirmation tool: an unconfirmed reply is not usable."""
    src = (SCRIPTS / "play_watcher.py").read_text()
    assert "and at in confirmed_ats" in src, "usable must require a presence record"
    assert "awaiting_presence_confirmation" in src
    assert "denied_by_the_operator" in src


def test_a_soft_reply_is_accepted_once_the_person_confirms(tmp_path, monkeypatch):
    """The whole point of item 432: the signal must ACCEPT a quiet real reply, not merely fail to reject it."""
    import play_watcher
    log = _log(tmp_path, [{"at": A_ROW["at"], "reply_classification": "reply_measured", "turn_id": "turn-SOFT",
                           "reply": {"start_s": 3.34, "duration_s": 1.18, "rms": 0.0053, "peak": 0.04},
                           "playback_end_s": 2.62, "gap_s": 0.72, "playbacks_in_session": 1}])
    pres = tmp_path / "presence.jsonl"
    monkeypatch.setenv("CHATTERBOX_PRESENCE", str(pres))

    import io, contextlib
    def usable() -> int:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            play_watcher.report(log)
        return json.loads(buf.getvalue())["human_replies"]["attributed_to_a_known_playback"]

    assert usable() == 0, "unconfirmed must not be usable"
    confirm_reply.record(log, A_ROW["at"], True, "graham", "soft voice")
    assert usable() == 1, "a confirmed soft reply must be accepted"
