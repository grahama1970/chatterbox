"""The day readout must be a dated file a ledger can cite, with its own soundness verdict.

Item 376. Failures this guards:
  * prose quoting a number the command no longer prints (the 374 window note, the CLAIMS 0.028 s claim);
  * a receipt that quotes a rate whose denominator contains time nobody observed.
"""
from __future__ import annotations

import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import day_readout as dr  # noqa: E402


def write_log(path: pathlib.Path, rows: list[dict]) -> pathlib.Path:
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return path


def row(at: str, **kw) -> dict:
    base = {"schema": "chatterbox.play_watch.v1", "attempt": 1, "playbacks_in_session": 1,
            "reply_classification": "no_audible_speech", "at": at, "clock_measured": False,
            "recorder_lost_s": 0.1}
    base.update(kw)
    return base


def beat(at: str, interval: float = 60.0) -> dict:
    return {"schema": "chatterbox.play_watch.v1", "heartbeat": True, "at": at,
            "heartbeat_s": interval, "attempt": None, "playbacks_in_session": 0,
            "reply_classification": "heartbeat"}


def test_a_day_long_window_is_written_as_hours_with_the_command_it_came_from(tmp_path, capsys):
    # A real day: a session every 6 h, with beats at the interval the log declares (1 h), so every gap is covered.
    import datetime as _dt
    base = _dt.datetime(2026, 12, 12, tzinfo=_dt.timezone.utc)
    rows = []
    for hour in range(0, 25):
        at = (base + _dt.timedelta(hours=hour)).isoformat()
        rows.append(row(at) if hour % 6 == 0 else beat(at, interval=3600.0))
    log = write_log(tmp_path / "l.jsonl", rows)
    rc = dr.main(["--log", str(log), "--out-dir", str(tmp_path / "out")])
    assert rc == 0
    files = sorted((tmp_path / "out").glob("readout-*.json"))
    assert len(files) == 1, files
    receipt = json.loads(files[0].read_text())
    assert receipt["schema"] == dr.SCHEMA
    assert receipt["window_class"] == "hours"
    assert "play_watcher.py" in receipt["command"] and " --report " in receipt["command"]
    assert receipt["soundness"]["ok"] is True, receipt["soundness"]
    # the file, not the terminal, carries the facts
    for key in ("window", "counts", "rates", "human_replies", "refusal_codes", "report"):
        assert key in receipt, key
    out = capsys.readouterr().out
    assert "hours" in out and "receipt:" in out


def test_a_minutes_long_check_cannot_be_read_as_a_day(tmp_path):
    log = write_log(tmp_path / "m.jsonl", [row("2026-12-12T00:00:00+00:00"), beat("2026-12-12T00:01:00+00:00"),
                                           row("2026-12-12T00:02:00+00:00"), beat("2026-12-12T00:03:00+00:00"),
                                           row("2026-12-12T00:04:00+00:00")])
    rc = dr.main(["--log", str(log), "--out-dir", str(tmp_path / "out"), "--json"])
    assert rc == 0
    receipt = json.loads(sorted((tmp_path / "out").glob("readout-*.json"))[0].read_text())
    assert receipt["window_class"] == "minutes", receipt["window"]
    assert receipt["window"]["span_human"].endswith("min")
    # the class and the rendered span may never disagree
    assert dr.window_class(102.0) == "minutes"   # 102 s renders as "2min"
    assert dr.window_class(60.0) == "seconds"
    assert dr.window_class(7200.0) == "hours"
    assert dr.window_class(200000.0) == "days"        # F1: >2 days must not claim "hours"
    assert dr.window_class(0.0, known=False) == "unknown"   # F2


def test_an_unknown_window_is_marked_unsound_and_exits_2(tmp_path):
    # rows with no usable timestamp cannot bound a window
    log = write_log(tmp_path / "u.jsonl", [row("2026-12-12T00:00:00+00:00"),
                                           {k: v for k, v in row("2026-12-12T00:01:00+00:00").items() if k != "at"}])
    rc = dr.main(["--log", str(log), "--out-dir", str(tmp_path / "out"), "--json"])
    assert rc == 2
    receipt = json.loads(sorted((tmp_path / "out").glob("readout-*.json"))[0].read_text())
    assert receipt["soundness"]["ok"] is False
    assert any("UNKNOWN" in p for p in receipt["soundness"]["problems"]), receipt["soundness"]


def test_unattributable_time_is_named_rather_than_counted_as_observation(tmp_path):
    # no heartbeat rows at all and a 20-minute gap: that span cannot be called observed
    log = write_log(tmp_path / "a.jsonl", [row("2026-12-12T00:00:00+00:00"), row("2026-12-12T00:20:00+00:00")])
    rc = dr.main(["--log", str(log), "--out-dir", str(tmp_path / "out"), "--json"])
    assert rc == 2
    receipt = json.loads(sorted((tmp_path / "out").glob("readout-*.json"))[0].read_text())
    assert receipt["soundness"]["ok"] is False
    assert any("unattributable" in p for p in receipt["soundness"]["problems"])


def test_each_invocation_writes_its_own_dated_file(tmp_path):
    # a short gap COVERED by beats at the 60 s cadence: 00:00 -> 00:02 with a beat at 00:01
    log = write_log(tmp_path / "l.jsonl", [row("2026-12-12T00:00:00+00:00"), beat("2026-12-12T00:01:00+00:00"),
                                           row("2026-12-12T00:02:00+00:00")])
    # Two invocations in the SAME second must not overwrite each other: the first version did, and a minutes-long
    # check destroyed the day receipt (measured 2026-12-12).
    assert dr.main(["--log", str(log), "--out-dir", str(tmp_path / "out")]) == 0
    assert dr.main(["--log", str(log), "--out-dir", str(tmp_path / "out")]) == 0
    files = sorted((tmp_path / "out").glob("readout-*.json"))
    assert len(files) == 2, files
    assert len({f.name for f in files}) == 2


def test_a_rate_that_disagrees_with_its_counts_is_named():
    """A check that cannot fire implies a check that does not exist: the counts-sum test alone is vacuous because
    report() derives both numbers from the same rows. These cross-checks can fail."""
    report = {
        "counts": {"rows": 4, "playbacks_observed": 4, "reply_measured": 1, "no_audible_speech": 3,
                   "unmeasurable_rig_audio_joined": 0, "unmeasurable_invalid_span": 0, "unclassified": 0},
        "rates": {"capture_rate": {"numerator": {"count": 4}, "denominator": {"count": 4}},
                  "reply_rate": {"numerator": {"count": 2},          # wrong: counts say 1
                                 "denominator": {"count": 4}}},
        "window": {"known": True, "unattributed_s": 0},
    }
    verdict = dr.soundness(report)
    assert verdict["ok"] is False
    assert any("reply_rate numerator" in p for p in verdict["problems"]), verdict


def test_a_consistent_report_is_sound():
    report = {
        "counts": {"rows": 2, "playbacks_observed": 3, "reply_measured": 0, "no_audible_speech": 2,
                   "unmeasurable_rig_audio_joined": 0, "unmeasurable_invalid_span": 0, "unclassified": 0},
        "rates": {"capture_rate": {"numerator": {"count": 2}, "denominator": {"count": 3}},
                  "reply_rate": {"numerator": {"count": 0}, "denominator": {"count": 2}}},
        "window": {"known": True, "unattributed_s": 0},
    }
    assert dr.soundness(report)["ok"] is True


def test_scoping_to_the_beat_era_makes_a_receipt_sound(tmp_path):
    """The day log contains rows from before heartbeats existed; a whole-log rate is unsound, and the receipt must
    say so until it is scoped. --since travels into the cited command."""
    log = write_log(tmp_path / "s.jsonl", [
        row("2026-12-12T17:20:00+00:00"), row("2026-12-12T17:40:00+00:00"),   # pre-beat era
        beat("2026-12-12T18:00:00+00:00"), row("2026-12-12T18:00:30+00:00"),
        beat("2026-12-12T18:01:00+00:00"), row("2026-12-12T18:02:00+00:00"),
    ])
    # Item 382: with no --since the receipt scopes ITSELF to the liveness evidence, so it is sound without a
    # shell-built boundary - and it states the pre-boundary time it excluded rather than dropping it.
    auto = dr.main(["--log", str(log), "--out-dir", str(tmp_path / "a"), "--json"])
    assert auto == 0, "auto-scoped to the liveness evidence the log is sound"
    auto_receipt = json.loads(sorted((tmp_path / "a").glob("readout-*.json"))[0].read_text())
    assert auto_receipt["since_source"] == "auto:first_heartbeat_row", auto_receipt["since_source"]
    # earliest row 17:20 -> boundary 18:00 is 40 min = 2400 s of excluded pre-beat time
    assert auto_receipt["liveness"]["pre_boundary_excluded_s"] == 2400.0, auto_receipt["liveness"]
    # An EXPLICIT scope that reaches back into pre-beat time is still unsound: the guard survives auto mode.
    early = dr.main(["--log", str(log), "--out-dir", str(tmp_path / "c"), "--json",
                     "--since", "2026-12-12T17:20:00+00:00"])
    assert early == 2, "an explicit scope covering pre-beat time must still be unsound"
    scoped = dr.main(["--log", str(log), "--out-dir", str(tmp_path / "b"), "--json",
                      "--since", "2026-12-12T18:00:00+00:00"])
    assert scoped == 0, "scoped to the beat era the same log is sound"
    receipt = json.loads(sorted((tmp_path / "b").glob("readout-*.json"))[0].read_text())
    assert "--since" in receipt["command"]
    assert receipt["since_source"] == "explicit"
    assert receipt["soundness"]["ok"] is True
    assert float(receipt["window"].get("unattributed_s") or 0) == 0.0


def test_a_heartbeat_only_log_summarises_without_none(tmp_path, capsys):
    """F3: the heartbeat-only window lacked indistinguishable_s, so the summary printed "indistinguishable None"."""
    log = write_log(tmp_path / "h.jsonl", [beat("2026-12-12T18:0{m}:00+00:00".format(m=m), interval=60.0)
                                           for m in range(4)])
    assert dr.main(["--log", str(log), "--out-dir", str(tmp_path / "out")]) in (0, 2)
    out = capsys.readouterr().out
    assert "None" not in out, out


def test_unit_state_is_labelled_as_not_the_log_producer(tmp_path):
    log = write_log(tmp_path / "u2.jsonl", [row("2026-12-12T00:00:00+00:00"), beat("2026-12-12T00:01:00+00:00"),
                                            row("2026-12-12T00:05:00+00:00")])
    dr.main(["--log", str(log), "--out-dir", str(tmp_path / "out")])
    receipt = json.loads(sorted((tmp_path / "out").glob("readout-*.json"))[0].read_text())
    assert "not the producer" in receipt["unit_describes"]


def test_an_unsound_receipt_carries_no_quotable_rates(tmp_path, capsys):
    """F6: the discipline must live in the file, not only on stdout - an unsound receipt held rates that a reader
    could quote beside ok:false."""
    log = write_log(tmp_path / "u.jsonl", [row("2026-12-12T00:00:00+00:00"),
                                           {k: v for k, v in row("2026-12-12T00:01:00+00:00").items() if k != "at"}])
    assert dr.main(["--log", str(log), "--out-dir", str(tmp_path / "out")]) == 2
    out = capsys.readouterr().out
    assert "None" not in out, out
    assert "WITHHELD" in out
    receipt = json.loads(sorted((tmp_path / "out").glob("readout-*.json"))[0].read_text())
    assert receipt["rates"] is None
    assert "withheld" in (receipt["rates_withheld"] or "")


def _all_dicts(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _all_dicts(v)
    elif isinstance(node, list):
        for v in node:
            yield from _all_dicts(v)


def test_nothing_rate_shaped_survives_in_an_unsound_receipt(tmp_path):
    """Round 3's finding: withholding the top-level "rates" left a full copy inside the embedded report, so the
    numbers were still quotable from the same file. Checked recursively, not by top-level key."""
    log = write_log(tmp_path / "u.jsonl", [row("2026-12-12T00:00:00+00:00"),
                                           {k: v for k, v in row("2026-12-12T00:01:00+00:00").items() if k != "at"}])
    assert dr.main(["--log", str(log), "--out-dir", str(tmp_path / "out"), "--json"]) == 2
    receipt = json.loads(sorted((tmp_path / "out").glob("readout-*.json"))[0].read_text())
    assert receipt["rates"] is None
    assert receipt["report_rates_stripped"] is True
    offenders = [d for d in _all_dicts(receipt)
                 if "value" in d and ("numerator" in d or "denominator" in d)]
    assert offenders == [], offenders


def test_a_stable_pointer_names_the_newest_receipt_without_replacing_any(tmp_path):
    """Item 381: a ledger or the day job needs ONE path that stays true, not a directory listing."""
    log = write_log(tmp_path / "w.jsonl", [
        row("2026-12-12T18:00:00-05:00"),
        row("2026-12-12T18:01:00-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T18:02:00-05:00"),
    ])
    out = tmp_path / "out"
    assert dr.main(["--log", str(log), "--out-dir", str(out)]) == 0
    first = json.loads((out / "latest.json").read_text())["receipt"]
    assert dr.main(["--log", str(log), "--out-dir", str(out)]) == 0
    pointer = json.loads((out / "latest.json").read_text())
    assert pointer["receipt"] != first, pointer                # it moved to the newer receipt
    assert (out / first).exists(), "the first receipt must not be replaced"
    assert (out / pointer["receipt"]).exists()
    # the pointer states the verdict inline, so citing "latest" cannot launder an unsound receipt
    for key in ("soundness_ok", "window_class", "window_span_human", "rates_withheld", "written_at"):
        assert key in pointer, (key, pointer)


def test_the_pointer_reports_withheld_rates_for_an_unsound_receipt(tmp_path):
    log = write_log(tmp_path / "w.jsonl", [row("2026-12-12T18:00:00-05:00"),
                                           row("2026-12-12T18:05:00-05:00")])   # no beats at all
    out = tmp_path / "out"
    assert dr.main(["--log", str(log), "--out-dir", str(out)]) == 2
    pointer = json.loads((out / "latest.json").read_text())
    assert pointer["soundness_ok"] is False, pointer
    assert pointer["rates_withheld"] is True, pointer


def test_a_deleted_receipt_does_not_leave_a_dangling_pointer(tmp_path):
    log = write_log(tmp_path / "w.jsonl", [
        row("2026-12-12T18:00:00-05:00"),
        row("2026-12-12T18:01:00-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T18:02:00-05:00"),
    ])
    out = tmp_path / "out"
    assert dr.main(["--log", str(log), "--out-dir", str(out)]) == 0
    gone = json.loads((out / "latest.json").read_text())["receipt"]
    (out / gone).unlink()
    assert dr.main(["--log", str(log), "--out-dir", str(out)]) == 0
    pointer = json.loads((out / "latest.json").read_text())
    assert pointer["receipt"] != gone and (out / pointer["receipt"]).exists(), pointer


def test_no_since_scopes_the_window_from_the_log_itself(tmp_path):
    """Item 382: the receipt derives its own window from the liveness evidence, so the day job stops building the
    boundary in shell - and it says which evidence it used."""
    log = write_log(tmp_path / "w.jsonl", [
        row("2026-12-12T18:44:00-05:00"),                                   # pre-boundary session row
        row("2026-12-12T18:45:00-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T19:45:00-05:00"),
        row("2026-12-12T19:46:00-05:00", heartbeat=True, heartbeat_s=60.0),
    ])
    out = tmp_path / "out"
    rc = dr.main(["--log", str(log), "--out-dir", str(out), "--json"])
    rec = json.loads((out / "latest.json").read_text())
    receipt = json.loads((out / rec["receipt"]).read_text())
    assert rc == 0, receipt.get("soundness")
    assert receipt["since"] == "2026-12-12T18:45:00-05:00", receipt["since"]
    assert receipt["since_source"] == "auto:first_heartbeat_row", receipt["since_source"]
    assert receipt["liveness"]["boundary_source"] == "first_heartbeat_row"


def test_restarts_are_counted_from_the_markers(tmp_path):
    log = write_log(tmp_path / "w.jsonl", [
        {"at": "2026-12-12T18:00:00-05:00", "mechanism_started": True},
        row("2026-12-12T18:00:30-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T18:01:00-05:00"),
        {"at": "2026-12-12T18:30:00-05:00", "mechanism_started": True},
        row("2026-12-12T18:30:30-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T18:31:00-05:00"),
    ])
    out = tmp_path / "out"
    assert dr.main(["--log", str(log), "--out-dir", str(out)]) == 0
    receipt = json.loads((out / json.loads((out / "latest.json").read_text())["receipt"]).read_text())
    assert receipt["liveness"]["mechanism_starts"] == 2, receipt["liveness"]
    assert receipt["liveness"]["restarts"] == 1, receipt["liveness"]


def test_auto_scoping_states_the_time_it_excluded(tmp_path):
    """The refute condition: scoping must not hide pre-mechanism time - a real outage there would vanish."""
    log = write_log(tmp_path / "w.jsonl", [
        row("2026-12-12T17:00:00-05:00"),                                   # 1 h before the first beat
        row("2026-12-12T18:00:00-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T18:30:00-05:00"),
        row("2026-12-12T18:31:00-05:00", heartbeat=True, heartbeat_s=60.0),
    ])
    out = tmp_path / "out"
    assert dr.main(["--log", str(log), "--out-dir", str(out)]) == 0
    receipt = json.loads((out / json.loads((out / "latest.json").read_text())["receipt"]).read_text())
    assert receipt["liveness"]["pre_boundary_excluded_s"] == 3600.0, receipt["liveness"]
    assert "OUTSIDE this window" in receipt["pre_boundary_note"], receipt["pre_boundary_note"]


def test_two_readers_that_disagree_make_the_receipt_unsound(tmp_path, monkeypatch):
    """Item 383: play_watcher.report() and day_readout.liveness_evidence() derive the same boundary independently.
    If they disagree the receipt must be unsound and name BOTH values - it must never pick a winner."""
    log = write_log(tmp_path / "w.jsonl", [
        row("2026-12-12T18:00:00-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T18:30:00-05:00"),
        row("2026-12-12T18:31:00-05:00", heartbeat=True, heartbeat_s=60.0),
    ])
    out = tmp_path / "out"
    real = dr.liveness_evidence

    # direction 1: the receipt's own scan claims a LATER boundary than the report
    def later(log_path):
        got = real(log_path)
        got = dict(got, boundary_at="2026-12-12T18:20:00-05:00")
        return got
    monkeypatch.setattr(dr, "liveness_evidence", later)
    rc = dr.main(["--log", str(log), "--out-dir", str(out), "--since", "2026-12-12T18:00:00-05:00"])
    rec = json.loads(sorted(out.glob("readout-*.json"))[-1].read_text())
    assert rc == 2, (rc, rec["soundness"])
    joined = " ".join(rec["soundness"]["problems"])
    assert "18:20:00" in joined and "18:00:00" in joined, joined   # both values, no winner chosen

    # direction 2: the scan claims an EARLIER boundary - the comparison is not one-sided
    monkeypatch.setattr(dr, "liveness_evidence",
                        lambda p: dict(real(p), boundary_at="2026-12-12T17:00:00-05:00"))
    out2 = tmp_path / "out2"
    rc2 = dr.main(["--log", str(log), "--out-dir", str(out2), "--since", "2026-12-12T18:00:00-05:00"])
    rec2 = json.loads(sorted(out2.glob("readout-*.json"))[-1].read_text())
    assert rc2 == 2, (rc2, rec2["soundness"])
    assert "17:00:00" in " ".join(rec2["soundness"]["problems"])


def test_agreeing_readers_do_not_fire_on_the_live_log():
    """The comparison must not fire spuriously: on the real log both readers name the same boundary."""
    log = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl")
    if not log.exists():
        import pytest
        pytest.skip("live log not present on this host")
    live = dr.liveness_evidence(log)
    report, _cmd = dr.run_report(log, live["boundary_at"])
    assert dr.liveness_disagreements(live, report.get("window") or {}) == [], (
        live.get("boundary_at"), report["window"].get("liveness_recording_from"))


def test_an_unreadable_unit_is_a_named_problem_not_an_empty_block(tmp_path):
    """Item 384: {} or {"error": ...} used to read like a healthy unit with no restarts."""
    log = write_log(tmp_path / "w.jsonl", [
        row("2026-12-12T18:00:00-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T18:30:00-05:00"),
        row("2026-12-12T18:31:00-05:00", heartbeat=True, heartbeat_s=60.0),
    ])
    out = tmp_path / "out"
    rc = dr.main(["--log", str(log), "--out-dir", str(out), "--json"])
    receipt = json.loads((out / json.loads((out / "latest.json").read_text())["receipt"]).read_text())
    assert "readable" in receipt["unit"], receipt["unit"]          # stated either way, never absent
    if receipt["unit"]["readable"] is False:
        assert rc == 2, "an unreadable unit must demote the receipt"
        assert any("could not be read" in p for p in receipt["soundness"]["problems"]), receipt["soundness"]


def test_the_producer_is_admitted_unknown_rather_than_guessed(tmp_path):
    """The refute condition: a producer must be verified or UNDETERMINED - never a pid that merely exists."""
    log = write_log(tmp_path / "w.jsonl", [
        row("2026-12-12T18:00:00-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T18:30:00-05:00"),
    ])
    out = tmp_path / "out"
    assert dr.main(["--log", str(log), "--out-dir", str(out)]) in (0, 2)
    receipt = json.loads((out / json.loads((out / "latest.json").read_text())["receipt"]).read_text())
    prod = receipt["producer"]
    assert prod["state"] in ("unit_writes_log", "UNDETERMINED"), prod
    if prod["state"] == "UNDETERMINED":
        assert prod["reason"], prod                                # an unknown always explains itself


def test_a_missing_unit_cannot_read_as_no_restarts(tmp_path, monkeypatch):
    """A systemctl that fails must not yield a receipt that looks healthy."""
    monkeypatch.setattr(dr, "unit_state", lambda: {"readable": False, "error": "systemctl rc=1 with no output"})
    log = write_log(tmp_path / "w.jsonl", [
        row("2026-12-12T18:00:00-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T18:30:00-05:00"),
        row("2026-12-12T18:31:00-05:00", heartbeat=True, heartbeat_s=60.0),
    ])
    out = tmp_path / "out"
    rc = dr.main(["--log", str(log), "--out-dir", str(out)])
    receipt = json.loads((out / json.loads((out / "latest.json").read_text())["receipt"]).read_text())
    assert rc == 2, receipt["soundness"]
    assert receipt["producer"]["state"] == "UNDETERMINED", receipt["producer"]
    assert "cannot speak to" in " ".join(receipt["soundness"]["problems"]), receipt["soundness"]


def test_the_receipt_states_the_log_size_and_the_cost_of_reading_it(tmp_path):
    """Item 386: growth must be visible in the receipt, and the two passes are declared, not assumed."""
    log = write_log(tmp_path / "w.jsonl", [
        row("2026-12-12T18:00:00-05:00", heartbeat=True, heartbeat_s=60.0),
        row("2026-12-12T18:30:00-05:00"),
        row("2026-12-12T18:31:00-05:00", heartbeat=True, heartbeat_s=60.0),
    ])
    out = tmp_path / "out"
    assert dr.main(["--log", str(log), "--out-dir", str(out)]) == 0
    receipt = json.loads((out / json.loads((out / "latest.json").read_text())["receipt"]).read_text())
    assert receipt["log_file"]["bytes"] == log.stat().st_size, receipt["log_file"]
    assert receipt["read_cost"]["rows_read"] == 3, receipt["read_cost"]   # exactly the three rows written
    assert receipt["read_cost"]["passes"] == 2, receipt["read_cost"]
    assert isinstance(receipt["read_cost"]["scan_s"], float) and receipt["read_cost"]["scan_s"] >= 0


def test_a_doubled_log_reads_about_twice_the_rows(tmp_path):
    """The cost is linear in rows; this pins the row accounting rather than a wall-clock threshold."""
    base = [row("2026-12-12T18:00:00-05:00", heartbeat=True, heartbeat_s=60.0),
            row("2026-12-12T18:30:00-05:00")]
    one = write_log(tmp_path / "one.jsonl", base)
    two = tmp_path / "two.jsonl"
    two.write_text(one.read_text() + one.read_text())
    a, b = dr.liveness_evidence(one), dr.liveness_evidence(two)
    assert b["rows_read"] == 2 * a["rows_read"], (a["rows_read"], b["rows_read"])
    assert b["scan_s"] >= 0 and a["scan_s"] >= 0


def test_a_refused_day_is_not_an_untried_day(tmp_path):
    """Item 396: "not exercised" invites waiting; "refused by the rig" invites fixing the microphone. Tomorrow's ledger
    is written from this summary, so the two must not read alike."""
    beats = [{"at": "2026-12-12T18:00:00-05:00", "heartbeat": True, "heartbeat_s": 60.0},
             {"at": "2026-12-12T19:00:00-05:00", "heartbeat": True, "heartbeat_s": 60.0}]
    trace = {"at": "2026-12-13T04:58:00-05:00", "attempt": None, "playbacks_in_session": None,
             "reply_classification": "drill_refused_rig", "refusal_code": "input_dead_or_muted",
             "capture_peak": 0.0, "dead_input_bound": 1e-05}

    refused_log = tmp_path / "refused.jsonl"
    refused_log.write_text("\n".join(json.dumps(r) for r in beats + [trace]) + "\n")
    out = tmp_path / "a"
    rc = dr.main(["--log", str(refused_log), "--out-dir", str(out)])
    rec = json.loads((out / json.loads((out / "latest.json").read_text())["receipt"]).read_text())
    assert rc == 2, rec["soundness"]
    assert rec["day_status"]["status"] == "refused_by_rig", rec["day_status"]
    assert rec["day_status"]["refusal_code"] == "input_dead_or_muted"
    assert rec["counts"]["refused_attempts"] == 1
    problems = " ".join(rec["soundness"]["problems"])
    assert "input_dead_or_muted" in problems and "0.0" in problems, problems
    assert "NOT a measurement of whether a listener replies" in problems, problems

    untried = tmp_path / "untried.jsonl"
    untried.write_text("\n".join(json.dumps(r) for r in beats) + "\n")
    out2 = tmp_path / "b"
    dr.main(["--log", str(untried), "--out-dir", str(out2)])
    rec2 = json.loads((out2 / json.loads((out2 / "latest.json").read_text())["receipt"]).read_text())
    assert rec2["day_status"]["status"] == "not_exercised", rec2["day_status"]
    assert not any("refused by the rig" in p for p in rec2["soundness"]["problems"]), rec2["soundness"]


def test_a_rig_failure_and_a_silent_room_land_in_different_buckets(tmp_path):
    """Item 418: "no reply today" has two very different meanings. A session that could have measured a reply and
    recorded nothing is evidence about the ROOM; a merged or invalid-span session is evidence about the INSTRUMENT.
    Reporting them identically let a broken rig read as human silence."""
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
    import day_readout

    log = tmp_path / "log.jsonl"
    rows = [
        {"at": "2026-12-13T12:09:54-05:00", "reply_classification": "no_audible_speech", "playbacks_in_session": 1},
        {"at": "2026-12-13T12:10:44-05:00", "reply_classification": "no_audible_speech", "playbacks_in_session": 1},
        {"at": "2026-12-13T12:14:53-05:00", "reply_classification": "unmeasurable_rig_audio_joined",
         "playbacks_in_session": 2, "reason": "voiced run after playback end was only 0.00s"},
        {"at": "2026-12-13T12:16:00-05:00", "reply_classification": "unmeasurable_invalid_span",
         "reason": "playback span 0.070s under 0.25s"},
        {"at": "2026-12-13T12:17:00-05:00", "reply_classification": "heartbeat"},
        {"at": "2026-12-13T12:18:00-05:00", "reply_classification": "drill_invoked"},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    m = day_readout.measurability(log)
    assert m["derived"] is True
    assert m["could_measure"] == 2, m
    assert m["could_not_measure"] == 2, m
    assert m["unknown"] == [], m
    # reasons are named per CAUSE, and heartbeats/provenance are not sessions
    assert "the prompt merged with another playback (playbacks_in_session > 1)" in m["could_not_reasons"]
    assert "the recorded playback span was too short to measure (the recorder started after the stream)" in m["could_not_reasons"]
    assert "could have measured a reply" in m["statement"]


def test_a_blip_is_not_a_prompt_opportunity(tmp_path):
    """Item 425: of 15 post-fix sessions, 9 were ~0.35 s sounds, yet the split counted 14 as "could have measured a
    reply". Nobody was asked to answer a 0.35 s blip. The criterion is anchored to the prompt clip the lane actually
    plays (scripts/assets/prompt.wav, 2.60 s): anything under half of it cannot be that prompt."""
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
    import day_readout

    prompt_s = day_readout.prompt_seconds()
    assert prompt_s and 2.5 < prompt_s < 2.7, prompt_s

    log = tmp_path / "log.jsonl"
    rows = [
        {"at": "2026-12-13T12:33:18-05:00", "reply_classification": "no_audible_speech",
         "playback_end_s": 0.348, "ended_by": "counted_stream_end"},
        {"at": "2026-12-13T12:36:14-05:00", "reply_classification": "no_audible_speech",
         "playback_end_s": 0.354, "ended_by": "counted_stream_end"},
        {"at": "2026-12-13T12:28:50-05:00", "reply_classification": "no_audible_speech",
         "playback_end_s": 2.613, "ended_by": "counted_stream_end"},
        {"at": "2026-12-13T12:32:16-05:00", "reply_classification": "no_audible_speech",
         "playback_end_s": 20.139, "ended_by": "session_bound"},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    m = day_readout.measurability(log)
    assert m["could_measure"] == 1, m          # only the 2.613 s prompt session
    assert m["not_a_prompt"] == 3, m           # two blips + the bound-ended session
    assert m["prompt_criterion_s"] and 1.2 < m["prompt_criterion_s"] < 1.4
    whys = [r["why"] for r in m["not_a_prompt_rows"]]
    assert any("shorter than half" in w for w in whys)
    assert any("ended by the bound" in w for w in whys)
    assert "were not the prompt at all" in m["statement"]


def test_a_missing_prompt_clip_does_not_crash_and_says_what_it_could_not_judge(tmp_path, monkeypatch):
    """Review finding on item 425: with the clip missing, prompt_s was None and the statement formatted it with :.2f,
    raising TypeError on any bound-ended row - the missing-asset path crashed instead of being honest. It must also keep
    its counts and its words in agreement."""
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
    import day_readout

    monkeypatch.setattr(day_readout, "PROMPT_CLIP", tmp_path / "absent.wav")
    assert day_readout.prompt_seconds() is None

    log = tmp_path / "log.jsonl"
    rows = [
        {"at": "2026-12-13T12:32:16-05:00", "reply_classification": "no_audible_speech",
         "playback_end_s": 20.1, "ended_by": "session_bound"},
        {"at": "2026-12-13T12:33:18-05:00", "reply_classification": "no_audible_speech",
         "playback_end_s": 0.348, "ended_by": "counted_stream_end"},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    m = day_readout.measurability(log)          # must not raise
    assert m["prompt_s"] is None
    assert m["prompt_criterion_s"] is None
    # the bound row is still excluded (structural: no playback span), the short sound is not judged by length
    assert m["not_a_prompt"] == 1, m
    assert m["could_measure"] == 1, m
    # counts and words agree
    assert m["could_measure"] + m["could_not_measure"] + m["not_a_prompt"] + len(m["unknown"]) == len(rows)
    assert "could not be read" in m["statement"]
    assert "NO playback was judged by length" in m["statement"]


def test_a_reply_count_that_cannot_be_read_as_people_replied(tmp_path):
    """Item 427: the published receipt read "reply_measured 2" while the lane's headline was ZERO usable replies - one of
    those rows was annotated UNKNOWN and the other came from a 4-playback merged session. The count must carry how many
    rows are USABLE. Built through the real build() path so the fixture cannot drift from what the summary consumes."""
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
    import day_readout

    log = tmp_path / "log.jsonl"
    rows = [
        {"at": "2026-12-13T12:00:00-05:00", "reply_classification": "reply_measured", "playbacks_in_session": 1,
         "playback_end_s": 2.6, "turn_id": None, "capture": "/tmp/x.wav"},
        {"at": "2026-12-13T12:01:00-05:00", "reply_classification": "reply_measured", "playbacks_in_session": 4,
         "playback_end_s": 2.6, "turn_id": None, "capture": "/tmp/y.wav"},
        {"at": "2026-12-13T12:02:00-05:00", "reply_classification": "no_audible_speech", "playbacks_in_session": 1,
         "playback_end_s": 2.6},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    receipt, _trace = day_readout.build(log, since=None)
    out = day_readout.human_summary(receipt)
    counted = (receipt.get("counts") or {}).get("reply_measured")
    usable = receipt.get("usable_replies")
    assert usable == 0, receipt.get("usable_replies")
    # the figure a human reads states both numbers, so "2" cannot be read as two people replying
    assert f"reply_measured {counted} (0 usable," in out, out
    assert "0 usable" in out


def test_the_usable_reply_figure_is_in_the_receipt(tmp_path):
    """The takeaway number must be a field, not something a reader has to infer from two other figures."""
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "day_readout.py").read_text()
    assert '"usable_replies"' in src
    assert "attributed_to_a_known_playback" in src


def test_usable_excludes_test_traffic_and_unknown_annotations(tmp_path):
    """Item 428, the reviewer's finding on 427: attribution alone is not usability. Demonstrated on this scratch log
    BEFORE the fix: 3 "attributed" replies where only 1 was real - one was operator test traffic, one annotated UNKNOWN."""
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
    import play_watcher

    base = {"schema": "chatterbox.play_watch.v1", "playbacks_in_session": 1, "playback_end_s": 2.6, "gap_s": 0.5,
            "reply_classification": "reply_measured"}
    rows = [
        {**base, "at": "2026-12-13T13:00:00-05:00", "turn_id": "turn-A", "capture": "/tmp/a.wav"},
        {**base, "at": "2026-12-13T13:01:00-05:00", "turn_id": "turn-B", "capture": "/tmp/b.wav"},
        {"reply_classification": "annotation", "at": "2026-12-13T13:01:30-05:00",
         "annotates_at": "2026-12-13T13:01:00-05:00", "verdict": "TEST_TRAFFIC", "test_traffic": True},
        {**base, "at": "2026-12-13T13:02:00-05:00", "turn_id": "turn-C", "capture": "/tmp/c.wav"},
        {"reply_classification": "annotation", "at": "2026-12-13T13:02:30-05:00",
         "annotates_at": "2026-12-13T13:02:00-05:00", "verdict": "UNKNOWN"},
    ]
    log = tmp_path / "hole.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    # Item 432: usable now requires the presence signal, so the rows this test expects to be usable are confirmed by the
    # operator; the test_traffic and UNKNOWN rows stay unconfirmed and must remain excluded on BOTH grounds.
    (tmp_path / "presence.jsonl").write_text("".join(json.dumps(
        {"presence_signal": "operator_confirmation", "at": a, "spoke": "yes", "by": "graham", "ts": "2026-12-13T18:00:00Z"}) + "\n"
        for a in ("2026-12-13T13:00:00-05:00", "2026-12-13T13:02:00-05:00")))

    rc = play_watcher.report(log)
    assert rc == 0
    # the same figures the CLI prints, computed the same way
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        play_watcher.report(log)
    d = json.loads(buf.getvalue())
    h = d["human_replies"]
    assert h["attributed_to_a_known_playback"] == 1, h      # only turn-A is usable
    assert h["attributed_before_exclusions"] == 3, h        # the audit figure keeps all three visible
    assert h["excluded_as_test_traffic"] == 1, h
    assert h["excluded_as_unknown"] == 1, h
    assert d["counts"]["live_only"]["usable_reply"] == 1, d["counts"]["live_only"]
    assert "usable reply" in h["statement"]
