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


# --- item 434: the bookkeeping around the one human run -------------------------------------------------------------

def test_a_wrong_timestamp_names_the_rows_that_do_exist(tmp_path, monkeypatch):
    """434(b): a typo must not look like a missing reply. The refusal shows the real nearby rows, nearest first."""
    log = _log(tmp_path, [{"at": "2026-12-13T13:10:32-05:00", "reply_classification": "reply_measured",
                           "turn_id": "turn-SOFT", "playbacks_in_session": 1}])
    monkeypatch.setenv("CHATTERBOX_PRESENCE", str(tmp_path / "presence.jsonl"))
    q = subprocess.run([sys.executable, str(SCRIPTS / "confirm_reply.py"), "--log", str(log),
                        "--at", "2026-12-13T13:10:00-05:00", "--spoke", "yes"], capture_output=True, text=True)
    assert q.returncode != 0
    out = q.stderr + q.stdout
    assert "rows that DO exist near that timestamp" in out, out
    assert "2026-12-13T13:10:32-05:00  reply_measured  turn turn-SOFT" in out, out
    assert not (tmp_path / "presence.jsonl").exists(), "a refused confirmation must write nothing"


def test_a_timestamp_nowhere_near_anything_says_so_instead_of_listing_nothing(tmp_path, monkeypatch):
    """434(b) refute branch: an empty 'nearby' list must not look like help. It says this is not a near-miss."""
    log = _log(tmp_path, [{"at": "2026-12-13T13:10:32-05:00", "reply_classification": "reply_measured"}])
    monkeypatch.setenv("CHATTERBOX_PRESENCE", str(tmp_path / "presence.jsonl"))
    q = subprocess.run([sys.executable, str(SCRIPTS / "confirm_reply.py"), "--log", str(log),
                        "--at", "2026-12-20T09:00:00-05:00", "--spoke", "yes"], capture_output=True, text=True)
    out = q.stderr + q.stdout
    assert "nothing in the log is within 15 minutes" in out, out
    assert "not a near-miss" in out


def test_a_confirmation_follows_the_log_the_lane_is_pointed_at(tmp_path, monkeypatch):
    """Found while proving 434(a): confirm_reply defaulted to the LIVE log, so a confirmation aimed at a scratch copy
    landed in the live presence file and falsely blessed a row nobody spoke into. It must follow CHATTERBOX_LOG."""
    log = _log(tmp_path, [{"at": "2026-12-13T13:10:32-05:00", "reply_classification": "reply_measured"}])
    monkeypatch.setenv("CHATTERBOX_LOG", str(log))
    monkeypatch.delenv("CHATTERBOX_PRESENCE", raising=False)
    q = subprocess.run([sys.executable, str(SCRIPTS / "confirm_reply.py"),
                        "--at", "2026-12-13T13:10:32-05:00", "--spoke", "yes"], capture_output=True, text=True)
    assert q.returncode == 0, q.stderr
    assert (tmp_path / "presence.jsonl").exists(), "the record must land beside the log it belongs to"


def test_a_mistaken_confirmation_is_voided_by_an_appended_correction_not_deleted(tmp_path, monkeypatch):
    """Review finding on item 434: this lane's evidence is immutable revisions. A wrong confirmation stays in the file and
    a later correction retires it; the report must honour the correction."""
    import io, contextlib, play_watcher
    log = _log(tmp_path, [{"at": A_ROW["at"], "reply_classification": "reply_measured", "turn_id": "turn-A",
                           "playback_end_s": 2.6, "gap_s": 0.5, "playbacks_in_session": 1}])
    pres = tmp_path / "presence.jsonl"
    monkeypatch.setenv("CHATTERBOX_PRESENCE", str(pres))
    confirm_reply.record(log, A_ROW["at"], True, "probe", "written by mistake")

    def usable() -> tuple[int, dict]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            play_watcher.report(log)
        h = json.loads(buf.getvalue())["human_replies"]
        return h["attributed_to_a_known_playback"], h["presence_signal"]

    assert usable()[0] == 1, "the mistaken confirmation counts until corrected"
    with pres.open("a") as fh:
        fh.write(json.dumps({"presence_signal": "correction", "voids_at": A_ROW["at"], "void": True,
                             "reason": "nobody spoke"}) + "\n")
    n, sig = usable()
    assert n == 0, "a voided confirmation must not count"
    assert sig["voided_by_correction"] == 1
    # and the original bytes are still there: nothing was deleted
    lines = pres.read_text().splitlines()
    assert len(lines) == 2 and "written by mistake" in lines[0]
