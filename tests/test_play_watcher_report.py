"""The day report must reconcile with the log it describes, recomputed independently.

Item 358 exists because the report used to compute `attempts_measured = attempts - invalid` and then quote a
reply rate over that remainder. A residual denominator cannot be named, so nobody could say what the rate was
over. These tests read a log, recount every class from the rows themselves, and require the report to agree -
including that unclassified rows are excluded from rates and counted beside them.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "play_watcher.py"
LIVE_LOG = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl")


def run_report(log: pathlib.Path) -> dict:
    proc = subprocess.run([sys.executable, str(SCRIPT), "--report", "--log", str(log)],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-400:]
    return json.loads(proc.stdout)


def recount(rows: list[dict]) -> dict:
    """Independent accounting straight from the rows, with no reference to the report's code."""
    counts = {"reply_measured": 0, "no_audible_speech": 0, "unmeasurable_rig_audio_joined": 0,
              "unmeasurable_invalid_span": 0, "unmeasurable_no_words": 0, "unclassified": 0,
              # item 442: the class a session gets when the stream that opened it was not this lane's prompt
              "unmeasurable_not_the_prompt": 0}
    # The lane's contract (item 374): heartbeat rows are evidence of liveness, never a session. Excluding them here
    # keeps this recount INDEPENDENT rather than conveniently matching the report - the exclusion is part of the
    # stated contract, so the independent version encodes it too.
    beats = sum(1 for r in rows if r.get("heartbeat"))
    # A mechanism-start marker is neither a session nor a beat (item 380): the independent recount excludes it too.
    markers = sum(1 for r in rows if r.get("mechanism_started"))
    # Item 402: a retraction is an appended row, not a session, and the row it names is withheld. The evidence stays
    # in the log; this independent recount encodes the same contract the report does.
    retracted = {str(r.get("retracts_at")) for r in rows
                 if r.get("reply_classification") == "retraction" and r.get("retracts_at")}
    rows = [r for r in rows if not r.get("heartbeat") and not r.get("mechanism_started")
            and r.get("reply_classification") not in ("retraction", "annotation", "playback_ignored",
                                                      "drill_refused_rig", "drill_invoked")
            and not r.get("rehearsal")
            and str(r.get("at")) not in retracted]
    for r in rows:
        if r.get("reply_classification"):
            counts[r["reply_classification"]] += 1
        elif r.get("invalid_playback_span"):
            counts["unmeasurable_invalid_span"] += 1
        elif r.get("reaction_present"):
            counts["reply_measured"] += 1
        else:
            counts["unclassified"] += 1
    playbacks = sum(int(r.get("playbacks_in_session") or 1) for r in rows)
    return {"counts": counts, "rows": len(rows), "playbacks": playbacks, "heartbeats": beats,
            "markers": markers}


def write_log(rows: list[dict]) -> pathlib.Path:
    fh = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    for r in rows:
        fh.write(json.dumps(r) + "\n")
    fh.close()
    return pathlib.Path(fh.name)


def test_report_reconciles_with_its_own_rows():
    rows = [
        {"playbacks_in_session": 1, "reaction_present": True, "reply_classification": "reply_measured"},
        {"playbacks_in_session": 1, "reaction_present": True, "reply_classification": "reply_measured"},
        {"playbacks_in_session": 1, "reaction_present": True, "reply_classification": "reply_measured"},
        {"playbacks_in_session": 1, "reaction_present": False, "reply_classification": "no_audible_speech"},
        {"playbacks_in_session": 1, "reaction_present": False, "reply_classification": "no_audible_speech"},
        {"playbacks_in_session": 2, "reaction_present": False,
         "reply_classification": "unmeasurable_rig_audio_joined"},
        {"playbacks_in_session": 1, "reaction_present": False},           # unclassified: predates the field
        {"playbacks_in_session": 1, "reaction_present": False},
        {"playbacks_in_session": 1, "invalid_playback_span": True},       # unclassified, invalid span
        {"playbacks_in_session": 1, "reaction_present": False},
    ]
    log = write_log(rows)
    try:
        report = run_report(log)
    finally:
        log.unlink(missing_ok=True)

    truth = recount(rows)
    counts = report["counts"]
    for cls, n in truth["counts"].items():
        assert counts[cls] == n, (cls, counts[cls], n)
    assert counts["rows"] == truth["rows"]
    assert counts["playbacks_observed"] == truth["playbacks"]

    # reply rate: numerator and denominator are NAMED, and both are recountable from the rows.
    rr = report["rates"]["reply_rate"]
    assert rr["numerator"]["name"] == "reply_measured"
    assert rr["numerator"]["count"] == truth["counts"]["reply_measured"]
    assert rr["denominator"]["name"] == "sessions_reply_measurable"
    measurable = truth["counts"]["reply_measured"] + truth["counts"]["no_audible_speech"]
    assert rr["denominator"]["count"] == measurable
    assert rr["value"] == round(truth["counts"]["reply_measured"] / measurable, 3)
    # unclassified rows are excluded from the rate and counted beside it
    assert rr["excluded"]["unclassified_rows"] == truth["counts"]["unclassified"]
    assert rr["denominator"]["count"] != truth["rows"]

    # capture rate likewise
    cr = report["rates"]["capture_rate"]
    assert cr["numerator"]["count"] == truth["rows"]
    assert cr["denominator"]["count"] == truth["playbacks"]


def test_no_rate_is_computed_by_subtraction():
    """Named counts only: a residual denominator cannot be defended."""
    rows = [{"playbacks_in_session": 1, "reaction_present": False, "reply_classification": "no_audible_speech"}] * 4
    log = write_log(rows)
    try:
        report = run_report(log)
    finally:
        log.unlink(missing_ok=True)
    flat = json.dumps(report)
    for banned in ("attempts_measured", "reply_rate_of_measured", "reply_rate_of_measurable"):
        assert banned not in flat, f"residual-derived key came back: {banned}"


def test_too_few_classified_sessions_reports_counts_not_a_rate():
    rows = [{"playbacks_in_session": 1, "reaction_present": True, "reply_classification": "reply_measured"}]
    log = write_log(rows)
    try:
        report = run_report(log)
    finally:
        log.unlink(missing_ok=True)
    rr = report["rates"]["reply_rate"]
    assert rr["value"] is None
    assert "not enough classified sessions" in rr["note"]
    assert rr["numerator"]["count"] == 1


def test_live_log_reconciles_if_present():
    """The same check against the real day log, when this machine has one."""
    if not LIVE_LOG.is_file():
        return
    rows = [json.loads(line) for line in LIVE_LOG.read_text().splitlines() if line.strip()]
    report = run_report(LIVE_LOG)
    truth = recount(rows)
    for cls, n in truth["counts"].items():
        assert report["counts"][cls] == n, (cls, report["counts"][cls], n)
    # The live log now carries heartbeat rows; the exclusion must be visible, not a coincidence of there being none.
    assert report["window"]["heartbeat_rows"] == truth["heartbeats"], (
        report["window"]["heartbeat_rows"], truth["heartbeats"])
    assert report["window"]["mechanism_markers"] == truth["markers"], (
        report["window"]["mechanism_markers"], truth["markers"])
    rr = report["rates"]["reply_rate"]
    assert rr["numerator"]["count"] == truth["counts"]["reply_measured"]
    measurable = truth["counts"]["reply_measured"] + truth["counts"]["no_audible_speech"]
    assert rr["denominator"]["count"] == measurable


# --- item 373: the window the numbers describe, and who a reply is attributed to ---------------------------

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import play_watcher as pw  # noqa: E402


def _row(**kw):
    base = {"schema": "chatterbox.play_watch.v1", "attempt": 1, "playbacks_in_session": 1,
            "reply_classification": "no_audible_speech", "at": "2026-12-12T18:00:00-05:00"}
    base.update(kw)
    return base


def report_out(rows, tmp_path, capsys, extra=()):
    log = tmp_path / "play-watch.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    rc = pw.main(["--report", "--log", str(log), *extra])
    return rc, json.loads(capsys.readouterr().out)


def test_window_reports_span_and_calls_a_gappy_observation_intermittent(tmp_path, capsys):
    rows = [_row(at="2026-12-12T18:00:00-05:00"), _row(at="2026-12-12T18:05:00-05:00"),
            _row(at="2026-12-12T19:00:00-05:00")]      # a 55-minute gap
    _, out = report_out(rows, tmp_path, capsys)
    window = out["window"]
    assert window["known"] is True
    assert window["span_human"] == "60min"
    assert window["continuous"] is False
    # 374 replaced the vague "INTERMITTENT" wording with a cause: with no heartbeat rows the span is unattributable.
    assert "cannot be attributed" in window["note"]


def test_a_short_dense_observation_is_not_dressed_up_as_a_day(tmp_path, capsys):
    rows = [_row(at=f"2026-12-12T18:0{m}:00-05:00") for m in range(4)]
    _, out = report_out(rows, tmp_path, capsys)
    # With no heartbeat rows anywhere, liveness is unproven for every gap: the window is reported with its real
    # span but is NOT called continuous, and each gap says the beat mechanism was not running yet.
    assert out["window"]["continuous"] is False
    assert {g["label"] for g in out["window"]["gaps"]} == {"unknown_no_heartbeats"}
    assert out["window"]["span_s"] == 180.0
    assert out["window"]["span_human"] == "3min"   # 180 s renders as minutes, not seconds


def test_a_row_without_a_timestamp_makes_the_window_unknown(tmp_path, capsys):
    """Refute branch: no window is claimed from rows that cannot bound one."""
    rows = [_row(), {k: v for k, v in _row().items() if k != "at"}]
    _, out = report_out(rows, tmp_path, capsys)
    window = out["window"]
    assert window["known"] is False
    assert window["missing_field"] == "at"
    assert window["rows_without_timestamp"] == 1


def test_zero_human_replies_is_stated_as_zero_not_left_blank(tmp_path, capsys):
    """Assert the CONTRACT, not a phrase: the statement must say zero, name what attribution now requires (a turn and a
    playback position), and refuse unattributed rows as corpus material. Pinning exact wording is what let a stale
    sentence survive a rule change (item 408 review finding)."""
    _, out = report_out([_row()], tmp_path, capsys)
    human = out["human_replies"]
    assert human["attributed_to_a_known_playback"] == 0
    stmt = human["statement"].lower()
    assert "zero" in stmt
    assert "turn" in stmt and "playback position" in stmt
    # item 428 replaced "refused as corpus material" with the stricter, accurate rule; the intent of this assertion is
    # that refused rows are still accounted for rather than vanishing from the statement.
    assert "refused rows stay in the log" in stmt, stmt
    assert "measured clock" not in stmt, "the statement must not describe the rule that was replaced"


def test_a_detector_firing_without_provenance_is_not_counted_as_a_person(tmp_path, capsys):
    """The live 18:17:01 row: reply_measured, turn_id null, clock_measured false."""
    rows = [_row(reply_classification="reply_measured", reaction_present=True,
                 turn_id=None, clock_measured=False)]
    _, out = report_out(rows, tmp_path, capsys)
    human = out["human_replies"]
    assert human["attributed_to_a_known_playback"] == 0
    assert human["classified_reply_rows"] == 1
    assert human["rows_without_provenance"] == 1
    assert "attribution did not" in human["note"]


def test_an_attributed_reply_needs_a_turn_and_a_playback_position_not_a_marker_clock(tmp_path, capsys):
    """Item 408. This test used to require `turn_id AND clock_measured`, and clock_measured is False for EVERY watcher
    capture (a marker cannot be played into a live conversation), so the attributed count was structurally pinned at
    zero. Attribution needs the reply tied to a turn and positioned against that turn's playback; the clock basis is
    reported separately and honestly."""
    rows = [_row(reply_classification="reply_measured", reaction_present=True,
                 turn_id="turn-abc", clock_measured=False, playback_end_s=2.6, gap_s=1.4)]
    _, out = report_out(rows, tmp_path, capsys)
    # Item 432: attribution alone is no longer usable - the person must confirm they spoke, because no audio feature
    # separates a bleed from a soft voice on this mic. Attribution is still what makes the row a CANDIDATE.
    assert out["human_replies"]["attributed_to_a_known_playback"] == 0, out["human_replies"]
    assert out["human_replies"]["awaiting_presence_confirmation"] == ["2026-12-12T18:00:00-05:00"]
    (tmp_path / "presence.jsonl").write_text(json.dumps(
        {"presence_signal": "operator_confirmation", "at": "2026-12-12T18:00:00-05:00", "spoke": "yes",
         "by": "graham", "ts": "2026-12-12T23:05:00Z"}) + "\n")
    _, out = report_out(rows, tmp_path, capsys)
    assert out["human_replies"]["attributed_to_a_known_playback"] == 1, out["human_replies"]
    assert out["human_replies"]["corpus_eligible"] == 1
    # and the clock basis is not quietly upgraded by attribution
    assert "capture-relative" in out["human_replies"]["clock_basis"]


# --- item 374: heartbeat rows, and the silence they attribute ----------------------------------------------

def _beat(at, interval=60.0):      # the interval the watcher actually runs at, not a token value
    return {"schema": "chatterbox.play_watch.v1", "heartbeat": True, "at": at,
            "heartbeat_s": interval, "attempt": None, "playbacks_in_session": 0,
            "reply_classification": "heartbeat"}


def test_heartbeat_rows_cannot_move_any_rate(tmp_path, capsys):
    """Refute condition: an instrument that changes the numbers it reports on is worse than an unclear window."""
    plain = [_row(at="2026-12-12T18:00:00-05:00"), _row(at="2026-12-12T18:05:00-05:00")]
    _, without = report_out(plain, tmp_path, capsys)
    with_beats = plain + [_beat("2026-12-12T18:01:00-05:00"), _beat("2026-12-12T18:02:00-05:00")]
    _, withb = report_out(with_beats, tmp_path, capsys)
    assert withb["counts"] == without["counts"], (withb["counts"], without["counts"])
    assert withb["rates"] == without["rates"]
    assert withb["window"]["heartbeat_rows"] == 2


def test_a_gap_with_no_heartbeat_is_called_downtime(tmp_path, capsys):
    rows = [_beat("2026-12-12T17:59:00-05:00"),
            _row(at="2026-12-12T18:00:00-05:00"),
            _row(at="2026-12-12T18:05:00-05:00"),          # 5 min with no beat inside it
            _beat("2026-12-12T18:09:00-05:00"),
            _row(at="2026-12-12T18:10:00-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    gap = out["window"]["gaps"][0]      # gaps are built from non-beat rows: 18:00 -> 18:05
    assert gap["heartbeats_inside"] == 0, gap
    assert gap["label"] == "downtime", gap
    # Both gaps are downtime, but the seconds are the UNCOVERED stretches (item 379), not the whole gaps:
    # downtime_s equals the sum of the gaps' uncovered_s, and every band still sums to the span.
    w = out["window"]
    assert w["downtime_s"] == sum(g["uncovered_s"] for g in w["gaps"] if g["label"] == "downtime"), w
    assert w["downtime_s"] <= 600.0, w
    total = (w["downtime_s"] + w["quiet_gap_s"] + w["missed_beats_s"]
             + w["indistinguishable_s"] + w["unattributed_s"])
    assert round(total, 1) == round(w["span_s"], 1), (total, w["span_s"])
    assert "DOWNTIME" in out["window"]["note"]


def test_a_gap_with_heartbeats_inside_is_quiet_not_downtime(tmp_path, capsys):
    rows = [_row(at="2026-12-12T18:00:00-05:00"),
            _beat("2026-12-12T18:01:00-05:00"), _beat("2026-12-12T18:02:00-05:00"),
            _row(at="2026-12-12T18:03:00-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    gap = out["window"]["gaps"][0]
    assert gap["label"] == "quiet" and gap["heartbeats_inside"] == 2
    assert out["window"]["continuous"] is True
    assert out["window"]["downtime_s"] == 0.0


def test_a_log_of_only_heartbeats_still_reports_a_window(tmp_path, capsys):
    """The quiet-day case: the watcher was alive and nothing played. Previously this fell into "no rows"."""
    beats = [_beat(f"2026-12-12T18:0{m}:00-05:00", interval=60.0) for m in range(4)]
    _, out = report_out(beats, tmp_path, capsys)
    window = out["window"]
    assert window["known"] is True
    assert window["heartbeat_rows"] == 4
    assert out["counts"]["rows"] == 0 and out["counts"]["playbacks_observed"] == 0
    assert window["continuous"] is True
    assert "alive" in window["note"]


def test_write_heartbeat_marks_itself_as_not_an_attempt(tmp_path):
    log = tmp_path / "l.jsonl"
    pw.write_heartbeat(log, 3, "mic", 10.0)
    row = json.loads(log.read_text().strip())
    assert row["heartbeat"] is True
    assert row["attempt"] is None
    assert row["reply_classification"] == "heartbeat"
    assert row["playbacks_observed"] == 3


def test_report_keeps_the_unknown_label_when_there_are_no_heartbeats_at_all(tmp_path, capsys):
    rows = [_row(at="2026-12-12T18:00:00-05:00"), _row(at="2026-12-12T18:30:00-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    assert out["window"]["gaps"][0]["label"] == "unknown_no_heartbeats"
    assert out["window"]["continuous"] is False


def test_a_gap_with_no_beat_inside_is_never_called_quiet(tmp_path, capsys):
    """The defect this item found by measuring: an 80 s unit stop was labelled "quiet" (80 < 2*300), which is a
    claim of liveness nobody observed. "quiet" now REQUIRES a beat inside the gap."""
    rows = [_row(at="2026-12-12T18:00:00-05:00"),
            _row(at="2026-12-12T18:01:20-05:00"),      # 80 s, no beat inside
            _row(at="2026-12-12T18:05:00-05:00")]      # 220 s, no beat inside
    _, out = report_out(rows, tmp_path, capsys)
    labels = [g["label"] for g in out["window"]["gaps"]]
    # With NO heartbeat rows anywhere, liveness is unproven for every gap - and so is downtime: the beat
    # mechanism was not running yet, so the only honest label is "unknown_no_heartbeats".
    assert "quiet" not in labels, labels
    assert set(labels) == {"unknown_no_heartbeats"}, labels
    # And a gap longer than the idle threshold is explicitly unknown rather than quietly assumed.
    rows2 = [_row(at="2026-12-12T18:00:00-05:00"), _row(at="2026-12-12T18:20:00-05:00")]
    _, out2 = report_out(rows2, tmp_path, capsys)
    assert out2["window"]["gaps"][0]["label"] == "unknown_no_heartbeats"


def test_a_long_beatless_gap_outranks_a_stale_beat_interval(tmp_path, capsys):
    """The interval comes from the MOST RECENT beat: a log that began at 300 s beats must not keep hiding stops
    after the watcher moved to 60 s beats (measured 2026-12-12)."""
    rows = [_row(at="2026-12-12T18:00:00-05:00"),
            _beat("2026-12-12T18:00:30-05:00", interval=300.0),
            _beat("2026-12-12T18:01:00-05:00", interval=60.0),
            _row(at="2026-12-12T18:02:00-05:00"),      # this gap has both beats inside -> quiet
            _row(at="2026-12-12T18:04:00-05:00")]      # 120 s, no beat inside, interval is now 60 -> downtime
    _, out = report_out(rows, tmp_path, capsys)
    gaps = out["window"]["gaps"]
    assert out["window"]["heartbeat_interval_s"] == 60.0, "must use the most recent beat, not the first"
    assert gaps[0]["label"] == "quiet" and gaps[0]["heartbeats_inside"] == 2
    assert gaps[1]["heartbeats_inside"] == 0
    # 120 s == 2 x 60 s: exactly two beats' worth, with one beat already missed -> not yet "downtime".
    assert gaps[1]["label"] == "missed_beats", gaps[1]


def test_one_rule_for_both_branches(tmp_path, capsys):
    """Round 5's finding: a beatless gap was "quiet" in the heartbeat-only branch (2x interval) and "downtime" in
    the main branch (1.2x). Identical evidence, two labels. One rule now governs both."""
    # heartbeat-only branch, 60 s cadence held -> quiet
    beats_ok = [_beat(f"2026-12-12T18:0{m}:00-05:00", interval=60.0) for m in range(4)]
    _, ok = report_out(beats_ok, tmp_path, capsys)
    assert {g["label"] for g in ok["window"]["gaps"]} == {"quiet"}, ok["window"]["gaps"]

    # Each band must be reached by BOTH branches from the same evidence, and one late beat must never be death.
    # 100 s with a 60 s interval = 1.67 intervals: one beat missed, a live-but-stalled loop looks exactly like it.
    beats_missed = [_beat("2026-12-12T18:00:00-05:00", interval=60.0),
                    _beat("2026-12-12T18:01:40-05:00", interval=60.0)]
    _, missed = report_out(beats_missed, tmp_path, capsys)
    assert missed["window"]["gaps"][0]["gap_s"] == 100.0
    assert missed["window"]["gaps"][0]["label"] == "missed_beats", missed["window"]["gaps"]

    rows = [_row(at="2026-12-12T18:00:00-05:00"), _beat("2026-12-12T17:50:00-05:00", interval=60.0),
            _row(at="2026-12-12T18:01:40-05:00")]
    _, main = report_out(rows, tmp_path, capsys)
    assert main["window"]["gaps"][0]["label"] == "missed_beats", main["window"]["gaps"]

    # 150 s = 2.5 intervals: at least two beats missed -> DOWNTIME in both branches.
    beats_dead = [_beat("2026-12-12T18:00:00-05:00", interval=60.0),
                  _beat("2026-12-12T18:02:30-05:00", interval=60.0)]
    _, dead = report_out(beats_dead, tmp_path, capsys)
    assert dead["window"]["gaps"][0]["label"] == "downtime", dead["window"]["gaps"]
    rows_dead = [_row(at="2026-12-12T18:00:00-05:00"), _beat("2026-12-12T17:50:00-05:00", interval=60.0),
                 _row(at="2026-12-12T18:02:30-05:00")]
    _, main_dead = report_out(rows_dead, tmp_path, capsys)
    assert main_dead["window"]["gaps"][0]["label"] == "downtime", main_dead["window"]["gaps"]


def test_heartbeat_is_owed_even_during_a_capture():
    """Item 375: suppressing beats during a capture made 102 s of a live, recording watcher read as DOWNTIME.
    The decision must not depend on capture state - which is why it takes none."""
    assert pw.heartbeat_due(100.0, 39.9, 60.0) is True
    assert pw.heartbeat_due(100.0, 40.1, 60.0) is False
    import inspect
    params = list(inspect.signature(pw.heartbeat_due).parameters)
    assert params == ["now", "last_heartbeat", "interval"], params


def test_beats_written_later_cannot_testify_about_an_earlier_gap(tmp_path, capsys):
    """Item 377's found defect: the live log's first 22 gaps predate the first heartbeat row, yet every one was
    labelled downtime/missed_beats - 100% of the reported downtime sat in that pre-beat window."""
    rows = [_row(at="2026-12-12T17:20:00-05:00"),
            _row(at="2026-12-12T17:30:00-05:00"),      # 600 s, no beat yet anywhere
            _beat("2026-12-12T18:45:00-05:00", interval=60.0),   # beats start LATER
            _row(at="2026-12-12T18:50:00-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    first = out["window"]["gaps"][0]
    assert first["gap_s"] == 600.0
    assert first["label"] == "unknown_no_heartbeats", first
    assert out["window"]["downtime_s"] == 0.0
    assert out["window"]["missed_beats_s"] == 0.0
    # Both gaps begin before the first heartbeat (17:20->17:30 and 17:30->18:50), so both are unattributable -
    # even the second one, whose only beat (18:45) is inside it but comes after the gap began.
    assert out["window"]["unattributed_s"] == 600.0 + 4800.0
    assert out["window"]["quiet_gap_s"] == 0.0
    assert {g["label"] for g in out["window"]["gaps"]} == {"unknown_no_heartbeats"}


def test_quiet_is_not_the_remainder_after_only_downtime(tmp_path, capsys):
    """Item 377 round 2: quiet_gap_s subtracted only downtime, so a missed-beat gap was counted as quiet
    observation on the quiet-day path. quiet must exclude BOTH failing bands."""
    beats = [_beat("2026-12-12T18:00:00-05:00", interval=60.0),
             _beat("2026-12-12T18:02:30-05:00", interval=60.0)]     # 150 s: one dead band? no - downtime
    _, out = report_out(beats, tmp_path, capsys)
    w = out["window"]
    assert w["downtime_s"] == 150.0
    assert w["quiet_gap_s"] == 0.0, w

    beats_late = [_beat("2026-12-12T18:00:00-05:00", interval=60.0),
                  _beat("2026-12-12T18:01:40-05:00", interval=60.0)]  # 100 s: missed_beats, not quiet
    _, out2 = report_out(beats_late, tmp_path, capsys)
    w2 = out2["window"]
    assert w2["missed_beats_s"] == 100.0, w2
    assert w2["quiet_gap_s"] == 0.0, w2


def test_a_mixed_gap_reports_only_its_uncovered_seconds(tmp_path, capsys):
    """Item 379: one label per gap, but only the uncovered stretches were unobserved. The live 18:45->19:05 gap
    reported 1194 s of downtime whose beats covered 230 s of it; the remainder is observation and counts as quiet."""
    rows = [_beat("2026-12-12T18:00:00-05:00", interval=60.0),
            _row(at="2026-12-12T18:01:00-05:00"),
            _row(at="2026-12-12T18:21:00-05:00")]      # 1200 s gap: first 20 min unobserved
    # beats covering the LAST 10 minutes of that gap, at the 60 s cadence
    import datetime as dt
    base = dt.datetime.fromisoformat("2026-12-12T18:11:00-05:00")
    rows += [_beat((base + dt.timedelta(minutes=m)).isoformat(), interval=60.0) for m in range(10)]
    _, out = report_out(rows, tmp_path, capsys)
    gap = out["window"]["gaps"][0]
    w = out["window"]
    assert gap["label"] == "downtime", gap
    assert gap["gap_s"] == 1200.0, gap
    assert gap["uncovered_s"] < gap["gap_s"], gap          # the covered part is not claimed as downtime
    assert gap["uncovered_s"] == w["downtime_s"], (gap, w["downtime_s"])
    # the covered remainder lands in quiet, and every band sums to the span without double counting
    assert w["quiet_gap_s"] == round(gap["gap_s"] - gap["uncovered_s"], 1) + 0.0, w
    total = (w["downtime_s"] + w["quiet_gap_s"] + w["missed_beats_s"]
             + w["indistinguishable_s"] + w["unattributed_s"])
    assert round(total, 1) == round(w["span_s"], 1), (total, w["span_s"])


def _marker(at, interval=60.0):
    return {"schema": "chatterbox.play_watch.v1", "mechanism_started": True, "at": at,
            "beat_interval_s": interval, "version": "play_watcher.v1",
            "attempt": None, "playbacks_in_session": 0, "reply_classification": "mechanism_started"}


def test_a_mechanism_marker_states_the_boundary_and_is_not_a_session(tmp_path, capsys):
    """Item 380: the log should STATE when liveness recording began, not leave the report to infer it from the
    first beat - and the marker must not enter a count, a rate, or a gap."""
    rows = [_marker("2026-12-12T18:00:00-05:00"),
            _row(at="2026-12-12T18:05:00-05:00"),
            _beat("2026-12-12T18:04:00-05:00", interval=60.0),
            _row(at="2026-12-12T18:06:00-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    w = out["window"]
    assert w["liveness_boundary_source"] == "mechanism_start_marker", w
    assert w["liveness_recording_from"] == "2026-12-12T18:00:00-05:00"
    assert w["mechanism_markers"] == 1
    # the marker is not a session: only the two rows are counted
    assert out["counts"]["rows"] == 2, out["counts"]
    assert len(w["gaps"]) == 1, w["gaps"]


def test_with_no_marker_the_report_says_it_inferred_the_boundary(tmp_path, capsys):
    rows = [_row(at="2026-12-12T18:00:00-05:00"), _beat("2026-12-12T18:01:00-05:00"),
            _row(at="2026-12-12T18:02:00-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    assert out["window"]["liveness_boundary_source"] == "first_heartbeat_row", out["window"]
    assert out["window"]["mechanism_markers"] == 0


def test_with_neither_marker_nor_beats_the_source_says_so(tmp_path, capsys):
    rows = [_row(at="2026-12-12T18:00:00-05:00"), _row(at="2026-12-12T18:01:00-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    assert out["window"]["liveness_boundary_source"] == "no_heartbeats_in_log", out["window"]


def test_a_late_marker_does_not_move_the_boundary_forward(tmp_path, capsys):
    """A marker written by tonight's restart says nothing about beats from hours earlier: the earliest liveness
    evidence wins, or real recorded time would be reclassified as pre-mechanism (measured 2026-12-13)."""
    rows = [_beat("2026-12-12T18:45:00-05:00", interval=60.0),
            _row(at="2026-12-12T19:00:00-05:00"),
            _marker("2026-12-12T22:27:00-05:00"),
            _row(at="2026-12-12T22:30:00-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    w = out["window"]
    assert w["liveness_recording_from"] == "2026-12-12T18:45:00-05:00", w
    assert w["liveness_boundary_source"] == "first_heartbeat_row", w
    assert w["mechanism_markers"] == 1, w


def test_a_cadence_change_is_an_event_not_a_spot_the_difference(tmp_path, capsys):
    """Item 385: two eras in one log must be visible without diffing heartbeat rows by hand."""
    rows = [_beat("2026-12-12T18:00:00-05:00", interval=300.0),
            _beat("2026-12-12T18:05:00-05:00", interval=300.0),
            _beat("2026-12-12T18:10:00-05:00", interval=60.0),
            _beat("2026-12-12T18:11:00-05:00", interval=60.0),
            _row(at="2026-12-12T18:00:30-05:00"), _row(at="2026-12-12T18:11:30-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    changes = out["window"]["interval_changes"]
    assert changes == [{"at": "2026-12-12T18:10:00-05:00", "from_s": 300.0, "to_s": 60.0}], changes


def test_the_beats_outrank_a_markers_claim_about_its_interval(tmp_path, capsys):
    """The refute condition: a marker must never override measured cadence. A marker claiming 60 s while the beats
    under it are written at 300 s is NAMED as disputed, and the beats set the tolerance."""
    rows = [_marker("2026-12-12T18:00:00-05:00", interval=60.0),
            _beat("2026-12-12T18:00:30-05:00", interval=300.0),
            _beat("2026-12-12T18:05:30-05:00", interval=300.0),
            _beat("2026-12-12T18:10:30-05:00", interval=300.0),
            _row(at="2026-12-12T18:01:00-05:00"), _row(at="2026-12-12T18:09:00-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    disputes = out["window"]["marker_claims_disputed_by_beats"]
    assert len(disputes) == 1, disputes
    assert disputes[0]["marker_claims_s"] == 60.0 and disputes[0]["beats_measured_s"] == 300.0, disputes
    # the measured cadence is what judged the gap: 8 min of beats at 300 s is covered, not downtime at 60 s
    gap = out["window"]["gaps"][0]
    assert gap["label"] == "quiet", gap


def test_a_session_row_states_its_own_beat_era(tmp_path, capsys):
    """Item 387: a reader must not have to infer the era from the nearest beat. A row that carries the field is
    self-describing, and the gap says the row supplied the interval."""
    rows = [_row(at="2026-12-12T18:00:00-05:00", beat_interval_s=300.0),
            _row(at="2026-12-12T18:20:00-05:00", beat_interval_s=300.0)]
    _, out = report_out(rows, tmp_path, capsys)
    gap = out["window"]["gaps"][0]
    assert gap["interval_s"] == 300.0, gap
    assert gap["interval_source"] == "session_row_beat", gap


def test_older_rows_still_fall_back_to_the_nearest_beat_and_say_so(tmp_path, capsys):
    rows = [_beat("2026-12-12T18:00:00-05:00", interval=60.0),
            _row(at="2026-12-12T18:05:00-05:00"),
            _beat("2026-12-12T18:10:00-05:00", interval=60.0),
            _row(at="2026-12-12T18:31:00-05:00")]
    _, out = report_out(rows, tmp_path, capsys)
    gap = out["window"]["gaps"][0]
    assert gap["interval_source"] == "heartbeat_row", gap     # the fallback names itself
    assert gap["interval_s"] == 60.0, gap


def test_a_stale_row_claim_never_outranks_the_beats(tmp_path, capsys):
    """The refute condition: row says 300 s, the beats around it say 60 s. The beats judge the gap and the row is
    NAMED as stale."""
    rows = [_beat("2026-12-12T18:00:00-05:00", interval=60.0),
            _row(at="2026-12-12T18:05:00-05:00", beat_interval_s=300.0),
            _beat("2026-12-12T18:10:00-05:00", interval=60.0),
            _row(at="2026-12-12T18:31:00-05:00", beat_interval_s=300.0)]
    _, out = report_out(rows, tmp_path, capsys)
    gap = out["window"]["gaps"][0]
    assert gap["interval_s"] == 60.0, gap                     # measured cadence wins
    assert gap["stale_row_claim"], gap                        # and the disagreement is not silent
    assert gap["stale_row_claim"]["row_claims_s"] == 300.0
    assert gap["stale_row_claim"]["beats_say_s"] == 60.0


def test_a_session_ends_only_when_a_stream_it_counted_ends():
    """Item 419: the watcher closed a session on ANY 'remove' event while a capture was open, including streams it never
    counted (espeak's own output, another sink, a notification). Captures were 10.2 s long while the rows claimed a
    0.18 s span and were marked unmeasurable_invalid_span - 61 sessions of one day - even though the whole prompt had
    been recorded. The refute condition held: the span was an artefact of the COMPUTATION, not of a late start."""
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py").read_text()
    assert "counted_inputs" in src
    # item 422 renamed the log line while generalising the guard; the behaviour it names is what matters
    assert "not closing on unattributable stream end" in src
    # the remove branch must consult the set before closing the session
    remove_block = src.split('elif "\'remove\'" in line and capture is not None:', 1)[1][:600]
    assert "counted_inputs" in remove_block, remove_block[:300]


def test_the_session_clock_is_the_request_and_startup_is_measured_separately():
    """Item 421: `started` was stamped only after parec had written bytes (a poll loop of up to 10 s), so a 2.6 s prompt
    whose recorder took 2.3 s to produce first bytes was reported as a 0.27 s span - the startup billed to the prompt -
    and that number decided whether a session counted as "human silence" or an instrument fault."""
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py").read_text()
    assert "self.started = self.spawned" in src, "the epoch must be the request, not the first bytes"
    assert "self.startup_s = round(self.file_ready_at - self.spawned, 3)" in src
    assert '"recorder_startup_s"' in src
    assert "capture start:" in src            # the measured gap is printed, not inferred


def test_a_short_span_names_the_startup_and_the_capture_length():
    """Item 421's blame rule: a bare 0.25 s constant must not decide that a human was silent. The reason has to carry the
    two numbers that attribute the fault - the recorder's measured startup and how much audio the capture holds."""
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py").read_text()
    # Item 439 replaced the bare cause with a measured one: the startup and capture length are still quoted, but the
    # cause now follows from span rms vs post-span rms.
    assert "recorder startup" in src
    assert "capture holds" in src
    assert "span_rms" in src and "post_span_rms" in src
    # the retracted wording may survive only as a comment explaining what was replaced - never in emitted text
    for line in src.splitlines():
        if "this is an INSTRUMENT fault" in line:
            assert line.lstrip().startswith("#"), f"unearned bare-cause wording is in live text: {line!r}"
    assert "_capture_seconds(cap.path)" in src


def test_capture_seconds_reports_real_audio_length(tmp_path):
    import sys, wave
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
    import play_watcher
    p = tmp_path / "c.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 16000)          # exactly 1 s
    assert abs(play_watcher._capture_seconds(p) - 1.0) < 0.01
    assert play_watcher._capture_seconds(tmp_path / "missing.wav") != play_watcher._capture_seconds(tmp_path / "missing.wav")


def test_a_remove_never_closes_a_session_it_cannot_be_attributed_to():
    """Item 422: the item-419 guard was `if removed and counted_inputs and removed not in counted_inputs`, so when no id
    had been resolved (or the line carried none) ANY removal still closed the session - the same early close 419 fixed,
    reachable through the hole. The decision is now a pure function with four shapes."""
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
    import play_watcher as w

    # 1. the counted prompt stream ends -> the session ends
    assert w.session_end_decision("1354067", {"1354067"}) == "close"
    # 2. a stream that was never counted (synthesizer, other sink) -> ignored (item 419)
    assert w.session_end_decision("1359999", {"1354067"}) == "ignore"
    # 3. no id on the line -> cannot attribute -> ignored (this was the hole)
    assert w.session_end_decision("", {"1354067"}) == "ignore"
    # 4. no id was ever resolved for this session -> nothing can be attributed -> ignored (this was the hole)
    assert w.session_end_decision("1354067", set()) == "ignore"
    assert w.session_end_decision("", set()) == "ignore"


def test_the_bound_exists_so_failing_closed_cannot_hold_the_microphone_open():
    """Item 422's refute condition: an unbounded capture that keeps the mic open is worse than an early close. The bound
    must exist, be enforced every iteration, and record that IT ended the session."""
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py").read_text()
    assert "MAX_SESSION_S" in src
    # item 423 made the bound a parameter (--max-session-s), so assert the behaviour, not the old literal
    assert "(time.time() - capture.spawned) >= max_session_s" in src
    assert 'ended_by="session_bound"' in src
    # and the row carries which mechanism ended it
    assert '"ended_by": ended_by' in src
    assert 'ended_by: str = "counted_stream_end"' in src


def test_the_bound_is_overridable_so_it_can_be_exercised_without_a_two_minute_wait():
    """Item 423: the bound that makes failing closed safe had only ever been proven by inspection. It must be an option
    (with a documented default) so a live run can drive it."""
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py").read_text()
    assert '"--max-session-s"' in src
    assert 'CHATTERBOX_MAX_SESSION_S' in src
    assert "max_session_s: float = MAX_SESSION_S" in src


def test_a_bound_that_would_truncate_every_session_refuses_to_start():
    """Found by proving item 423 live: with --max-session-s 5 and --window 6 the bound always fired before the reply
    window, so every session was truncated and nothing could be measured - while the rows still read as ordinary
    'no audible speech'. A bound at or below the reply window is a ceiling, not a safety net."""
    q = subprocess.run([sys.executable, str(pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py"),
                        "--window", "6", "--max-session-s", "5"], capture_output=True, text=True, timeout=60)
    assert q.returncode == 2, (q.returncode, q.stdout, q.stderr)
    assert "not longer than the reply window" in q.stderr
    assert "nothing could ever be measured" in q.stderr


def test_the_bound_test_hook_has_one_meaning_per_value():
    """Item 423 review finding: the hook was documented as "first session only" but "1" forced EVERY session, so a
    multi-session run could produce all-bound evidence while the docs claimed otherwise. One value, one meaning."""
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
    import play_watcher as w

    assert w.forced_unresolved_scope("first") == "first"
    assert w.forced_unresolved_scope("FIRST") == "first"
    assert w.forced_unresolved_scope("all") == "all"
    # the old ambiguous value no longer means anything, and an unknown value is never silently treated as "all"
    assert w.forced_unresolved_scope("1") == "none"
    assert w.forced_unresolved_scope("bogus") == "none"
    assert w.forced_unresolved_scope("") == "none"
    assert w.forced_unresolved_scope(None) == "none"
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py").read_text()
    assert "the only values" in src          # an unusable value is announced, not guessed


def test_the_bleed_ratio_is_recorded_but_never_vetoes(tmp_path):
    """Item 431, and its refute condition. The bleed-ratio rule was implemented as a veto (candidate quieter than the
    prompt's own bleed => not a voice) and then WITHDRAWN: applied to the real log it bucketed the lane's ONLY human-reply
    candidate (2026-12-13T10:44:56, annotated HUMAN_REPLY, ratio 0.551) with the two false rows (0.079, 0.018). A soft or
    distant voice is quieter than a loud prompt's bleed, so the measurement is recorded and nothing is rejected by it."""
    import sys, array, wave
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
    import play_watcher as w

    # a capture whose first 2 s is loud "bleed" and whose candidate segment is much quieter
    p = tmp_path / "cap.wav"
    sr = 16000
    loud = [8000, -8000] * sr          # 1 s at ~0.24 amplitude
    quiet = [400, -400] * sr
    with wave.open(str(p), "wb") as fh:
        fh.setnchannels(1); fh.setsampwidth(2); fh.setframerate(sr)
        fh.writeframes(array.array("h", loud + quiet).tobytes())

    reply = {"start_s": 1.0, "duration_s": 0.5}
    cls, wc = w.classify_candidate(True, str(p), reply, word_check_enabled=False, bleed_end_s=1.0)
    # recorded...
    assert wc.get("bleed_ratio") is not None, wc
    assert wc["bleed_ratio"] < 1.0, wc
    assert wc.get("bleed_veto") is False, wc
    # ...and NOT used to reject
    assert cls is None, (cls, wc)
    assert "bleed_note" in wc and "soft real voice" in wc["bleed_note"]


def test_the_withdrawn_veto_is_documented_with_the_number_that_killed_it():
    """The reason must live in the code, not only in a ledger: the next agent will otherwise re-add the same floor."""
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py").read_text()
    assert "0.551" in src, "the measurement that made the veto unusable must be quoted"
    assert "refute condition" in src.lower()
    assert "no veto" in src.lower()


# --- item 437: the speech-band safeguard, measured rather than tuned ------------------------------------------------

def _pw():
    import sys, pathlib as _p
    sys.path.insert(0, str(_p.Path(__file__).resolve().parents[1] / "scripts"))
    import play_watcher
    return play_watcher


def _asr_misses(pw):
    import unittest.mock as m
    return m.patch.object(pw, "word_check", lambda *a, **k: {"verdict": "NO_SPEECH", "words": ""})


PROMPT = str(pathlib.Path(__file__).resolve().parents[1] / "scripts" / "assets" / "prompt.wav")


def test_a_short_real_speech_window_is_not_vetoed_when_the_recogniser_misses():
    """Item 437: the safety net must work for a real reply at the reply lengths that occur. A 1.18 s window of the stored
    prompt clip measures band 0.842, above the 0.60 floor, so an ASR miss must NOT bin it."""
    pw = _pw()
    with _asr_misses(pw):
        cls, wc = pw.classify_candidate(True, PROMPT, {"start_s": 0.0, "duration_s": 1.18}, True)
    assert cls is None, (cls, wc)
    assert wc["decided_by"] == "speech_band_over_recogniser"
    assert wc["band_floor"] == 0.60
    assert wc["speech_band_share"] >= 0.60


def test_a_long_real_speech_window_is_binned_and_the_row_says_why():
    """The measured limitation, locked so it cannot be forgotten: at 1.88 s real speech scores 0.568, under the floor, and
    is binned as unmeasurable_no_words. That is the FAIL-CLOSED direction - the alternative was measured worse (a 0.30
    floor admits the 0.582 and 0.520 rumble rows as possible replies)."""
    pw = _pw()
    with _asr_misses(pw):
        cls, wc = pw.classify_candidate(True, PROMPT, {"start_s": 0.2, "duration_s": 1.88}, True)
    assert cls == "unmeasurable_no_words", (cls, wc)
    assert wc["band_floor"] == 0.60
    assert "below the measured floor" in wc["why"]
    assert str(wc["speech_band_share"]) in wc["why"]


def test_the_withdrawn_lower_floor_is_documented_with_the_numbers_that_killed_it():
    """A future agent will otherwise 'fix' the unreachable branch by lowering the floor. The two rumble values that make
    that unsafe must be in the code, next to the constant."""
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py").read_text()
    assert "0.582" in src, "the highest measured rumble band share must be quoted"
    assert "0.502" in src, "the lowest measured real-speech band share must be quoted"
    assert "POPULATIONS OVERLAP" in src
    assert "SPEECH_BAND_FLOOR = 0.60" in src


# --- item 439: the invalid-span row must MEASURE its cause instead of asserting one --------------------------------

def _short_cap(tmp_path, name, loud_first: float, quiet_after: float):
    import array, wave, pathlib as _p
    p = tmp_path / name
    sr = 16000
    head = [int(32768 * loud_first), -int(32768 * loud_first)] * int(sr * 0.05)
    tail = [int(32768 * quiet_after), -int(32768 * quiet_after)] * int(sr * 1.0)
    with wave.open(str(p), "wb") as fh:
        fh.setnchannels(1); fh.setsampwidth(2); fh.setframerate(sr)
        fh.writeframes(array.array("h", head + tail).tobytes())
    return _p.Path(p)


def test_a_span_with_audio_is_named_a_late_started_capture(tmp_path):
    """Item 439(b): if the claimed span carries audio at least 2x the level after it, something WAS playing and the
    recorder started late. Before this, the row asserted 'this is an INSTRUMENT fault' for every short span."""
    pw = _pw()
    cap = _short_cap(tmp_path, "loud.wav", 0.12, 0.01)
    span = pw._seg_rms(str(cap), 0.0, 0.05)
    post = pw._seg_rms(str(cap), 0.05, 1.0)
    assert span >= 2.0 * post, (span, post)

    class C:
        path = cap
        startup_s = 0.05
    reason = pw._short_span_reason(0.05, C, span, post, "late_started_capture")
    assert "audio IS present in the span" in reason
    assert "recorder started after the playback had begun" in reason
    assert "INSTRUMENT fault" not in reason


def test_a_silent_span_is_not_called_an_instrument_fault(tmp_path):
    """The live case that made this item: 12:39:39 has span rms 0.00129 vs 0.00123 after it. Nothing distinct was
    playing, so a late-started capture is NOT supported and the row must say so."""
    pw = _pw()
    cap = _short_cap(tmp_path, "flat.wav", 0.0013, 0.0012)
    span = pw._seg_rms(str(cap), 0.0, 0.056)
    post = pw._seg_rms(str(cap), 0.056, 1.0)
    class C:
        path = cap
        startup_s = 0.05
    reason = pw._short_span_reason(0.056, C, span, post, "short_or_quiet_stream")
    assert "no distinct playback audio in the span" in reason
    assert "NOT evidence of a late-started capture" in reason
    assert "INSTRUMENT fault" not in reason


def test_an_unreadable_span_claims_no_cause():
    pw = _pw()
    class C:
        path = pathlib.Path("/nonexistent/x.wav")
        startup_s = float("nan")
    reason = pw._short_span_reason(0.05, C, None, None, "unmeasured")
    assert "no cause is claimed" in reason


def test_the_two_live_cases_are_the_same_class_and_the_code_says_so():
    """Item 439's REFUTE CONDITION fired: ratios 1.04 and 1.09 are both far under 2x, so the audio does not support a
    two-way split on live data. This test pins the honest wording so the split is not later presented as measured."""
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py").read_text()
    assert "short_or_quiet_stream" in src and "late_started_capture" in src
    assert "no distinct playback audio in the span" in src
    assert "late-started capture" in src


# --- item 440: sequential playbacks must not merge into one unmeasurable session ------------------------------------

def test_a_sequential_playback_is_split_into_its_own_session():
    """Item 440: the previous counted playback has ENDED (reply window running) and a new one starts -> separate."""
    pw = _pw()
    assert pw.should_split_session(capture_open=True, in_reply_window=True, new_input="12345") is True


def test_an_overlapping_playback_still_merges():
    """The refute branch. With no reply window yet (the previous stream is still playing) a reply cannot be attributed,
    so merging - and refusing to count - stays right."""
    pw = _pw()
    assert pw.should_split_session(capture_open=True, in_reply_window=False, new_input="12345") is False


def test_a_first_playback_is_not_a_split():
    pw = _pw()
    assert pw.should_split_session(capture_open=False, in_reply_window=False, new_input="12345") is False
    assert pw.should_split_session(capture_open=True, in_reply_window=True, new_input=None) is False


def test_the_live_split_shape_is_two_single_playback_sessions(tmp_path):
    """The evidence the item asks for: the split produces two rows with playbacks_in_session 1 and no rig_audio_joined
    row. This test pins the shape using the rows the live proof produced (2026-12-13T18:09:56 and 18:10:05)."""
    import io, contextlib
    pw = _pw()
    base = {"schema": "chatterbox.play_watch.v1", "playbacks_in_session": 1, "playback_end_s": 2.61,
            "gap_s": 0.4, "ended_by": "counted_stream_end"}
    rows = [{**base, "at": "2026-12-13T18:09:56-05:00", "reply_classification": "no_audible_speech"},
            {**base, "at": "2026-12-13T18:10:05-05:00", "reply_classification": "no_audible_speech"}]
    log = tmp_path / "split.jsonl"
    log.write_text("\n".join(__import__("json").dumps(r) for r in rows) + "\n")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        pw.report(log)
    d = __import__("json").loads(buf.getvalue())
    assert d["counts"]["reply_measured"] == 0
    assert "unmeasurable_rig_audio_joined" not in __import__("json").dumps(d.get("measurability") or {})


# --- item 441: a merged session can never be a measured reply --------------------------------------------------------

def test_a_merged_session_keeps_its_class_but_is_never_counted():
    """Item 441's REFUTE branch, per item 357: a reply heard in a merged session really was heard, so the CLASS stays
    reply_measured - what is refused is the COUNT (test_a_stored_merged_reply_is_not_usable_and_is_named)."""
    pw = _pw()
    assert pw.classify(True, 2, False) == "reply_measured"      # heard: keep the class
    assert pw.classify(False, 2, False) == "unmeasurable_rig_audio_joined"


def test_a_single_playback_with_energy_is_still_a_reply():
    """The re-ordering must not cost a real single-playback measurement."""
    pw = _pw()
    assert pw.classify(True, 1, False) == "reply_measured"
    assert pw.classify(False, 1, False) == "no_audible_speech"
    assert pw.classify(True, 1, True) == "unmeasurable_invalid_span"


def test_a_stored_merged_reply_is_not_usable_and_is_named(tmp_path):
    """Item 441(b): a row that contradicts the rule is refused AND listed, not silently dropped."""
    import io, contextlib, json
    pw = _pw()
    base = {"schema": "chatterbox.play_watch.v1", "playback_end_s": 2.6, "gap_s": 0.4,
            "ended_by": "counted_stream_end", "reply_classification": "reply_measured", "turn_id": "turn-X"}
    rows = [{**base, "at": "2026-12-13T18:03:27-05:00", "playbacks_in_session": 2},
            {**base, "at": "2026-12-13T18:10:09-05:00", "playbacks_in_session": 1}]
    log = tmp_path / "merged.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    (tmp_path / "presence.jsonl").write_text("".join(
        json.dumps({"presence_signal": "operator_confirmation", "at": r["at"], "spoke": "yes", "by": "g",
                    "ts": "2026-12-13T23:00:00Z"}) + "\n" for r in rows))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        pw.report(log)
    h = json.loads(buf.getvalue())["human_replies"]
    assert h["attributed_to_a_known_playback"] == 1, h   # only the single-playback row counts
    assert h["merged_but_stored_as_reply"] == ["2026-12-13T18:03:27-05:00"]


# --- item 442: the stream that opened a session is identified, and other audio is not our prompt ---------------------

def test_the_prompt_clip_is_counted_and_other_media_is_not():
    """The discriminator had to change: application.name is 'paplay' for everything (measured), so media.name decides."""
    pw = _pw()
    assert pw.prompt_app_decision("paplay", "/home/x/scripts/assets/prompt.wav") == "count"
    assert pw.prompt_app_decision("paplay", "/tmp/espeak_probe.wav") == "not_the_prompt"
    assert pw.prompt_app_decision("firefox", "https://youtube.com/watch?v=1") == "not_the_prompt"


def test_an_unidentifiable_stream_cannot_become_a_reply():
    """Review finding on item 442: the first draft counted an unidentifiable stream, which codified the hole the item was
    opened to close (a media player publishing no media.name would have been scored as a reply). Fail-closed now: it is
    its own visible class, neither a reaction nor silently dropped."""
    pw = _pw()
    assert pw.prompt_app_decision(None, None) == "unidentified"
    assert pw._session_class("unidentified", True, 1) == "unmeasurable_unidentified_stream"
    assert pw._session_class("unidentified", False, 1) == "unmeasurable_unidentified_stream"


def test_a_resolved_prompt_still_counts_and_media_still_does_not():
    pw = _pw()
    assert pw._session_class("count", True, 1) == "reply_measured"
    assert pw._session_class("not_the_prompt", True, 1) == "unmeasurable_not_the_prompt"


def test_the_row_records_what_played(tmp_path):
    """Provenance the lane did not have: 0 of 227 sessions carried playback_app before this item."""
    src = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py").read_text()
    assert '"playback_app": session_app' in src
    assert '"playback_media": session_media' in src
    assert "unmeasurable_not_the_prompt" in src
