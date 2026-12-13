"""Item 410: one receipt must let a reader follow a single reply from playback to corpus decision."""
from __future__ import annotations

import array
import json
import pathlib
import sys
import wave

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import chain_receipt as cr  # noqa: E402


def _wav(path: pathlib.Path, seconds: float = 1.0, sr: int = 16000) -> pathlib.Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(array.array("h", [0] * int(sr * seconds)).tobytes())
    return path


def _row(**kw):
    base = {"schema": "chatterbox.play_watch.v1", "at": "2026-12-13T10:00:00-05:00", "attempt": 1,
            "playbacks_in_session": 1, "reply_classification": "reply_measured", "gap_s": 1.4,
            "playback_end_s": 2.6, "capture": None, "clock_measured": False, "turn_id": None}
    base.update(kw)
    return base


def test_a_row_with_no_turn_is_refused_as_corpus_material_and_the_receipt_says_why(tmp_path):
    cap = _wav(tmp_path / "cap.wav", 5.0)
    rows = [_row(capture=str(cap))]
    r = cr.build(rows, "2026-12-13T10:00:00-05:00", tmp_path / "readouts")
    assert r["corpus_decision"]["corpus_eligible"] is False
    assert "no turn" in r["corpus_decision"]["why"]
    assert r["capture"]["available"] is True and r["capture"]["seconds"] == 5.0


def test_an_annotated_turn_makes_the_row_corpus_material(tmp_path):
    cap = _wav(tmp_path / "cap.wav")
    rows = [_row(capture=str(cap)),
            {"at": "2026-12-13T10:05:00-05:00", "reply_classification": "annotation",
             "annotates_at": "2026-12-13T10:00:00-05:00", "turn_id": "turn-1", "verdict": "HUMAN_REPLY",
             "reason": "the drill played this turn"}]
    r = cr.build(rows, "2026-12-13T10:00:00-05:00", tmp_path / "readouts")
    assert r["corpus_decision"]["corpus_eligible"] is True
    assert "turn-1" in r["corpus_decision"]["why"]
    assert r["corrections"]["annotations"][0]["turn_id"] == "turn-1"


def test_a_retracted_row_cannot_be_corpus_material_even_with_a_turn(tmp_path):
    cap = _wav(tmp_path / "cap.wav")
    rows = [_row(capture=str(cap), turn_id="turn-1"),
            {"at": "2026-12-13T10:09:00-05:00", "reply_classification": "retraction",
             "retracts_at": "2026-12-13T10:00:00-05:00", "reason": "synthetic clip"}]
    r = cr.build(rows, "2026-12-13T10:00:00-05:00", tmp_path / "readouts")
    assert r["corrections"]["retracted"] is True
    assert r["corpus_decision"]["corpus_eligible"] is False
    assert "RETRACTED" in r["corpus_decision"]["why"]


def test_the_receipt_states_what_it_could_not_measure(tmp_path):
    """The proof boundary is part of the artefact: a row with no capture and no word check must SAY so."""
    rows = [_row(capture="/nonexistent/cap.wav")]
    r = cr.build(rows, "2026-12-13T10:00:00-05:00", tmp_path / "readouts")
    assert r["capture"]["available"] is False
    assert r["word_check"]["available"] is False
    assert any("word check" in u for u in r["proof_boundary"]["unavailable"])
    assert any("not on disk" in u for u in r["proof_boundary"]["unavailable"])


def test_an_unknown_row_is_refused_not_invented(tmp_path):
    r = cr.build([_row()], "2020-01-01T00:00:00-05:00", tmp_path)
    assert r.get("error") == "no such row in the log"


def _readout(dirpath: pathlib.Path, *, replies: int, attributed: int, retractions: int = 0) -> pathlib.Path:
    dirpath.mkdir(parents=True, exist_ok=True)
    f = dirpath / "readout-20261213T999999000000Z.json"
    f.write_text(json.dumps({"counts": {"reply_measured": replies, "retractions": retractions},
                             "human_replies": {"attributed_to_a_known_playback": attributed}}))
    (dirpath / "latest.json").write_text(json.dumps({"receipt_path": str(f)}))
    return f


def test_a_receipt_that_contradicts_the_day_readout_is_detected(tmp_path):
    """The cross-check must DECIDE, not merely place two numbers side by side: a row that is not attributed cannot
    coexist with a day readout that attributes every reply it has."""
    cap = _wav(tmp_path / "cap.wav")
    rows = [_row(capture=str(cap))]                       # reply_measured, no turn -> not attributed
    ro = tmp_path / "readouts"
    _readout(ro, replies=1, attributed=1)                 # claims the only reply is attributed: impossible
    r = cr.build(rows, "2026-12-13T10:00:00-05:00", ro)
    x = r["day_readout_cross_check"]
    assert x["agrees"] is False, x
    assert x["contradictions"], x


def test_agreement_is_true_when_both_instruments_describe_the_same_log(tmp_path):
    cap = _wav(tmp_path / "cap.wav")
    rows = [_row(capture=str(cap))]
    ro = tmp_path / "readouts"
    _readout(ro, replies=1, attributed=0)                 # one reply, none attributed: consistent with this row
    r = cr.build(rows, "2026-12-13T10:00:00-05:00", ro)
    assert r["day_readout_cross_check"]["agrees"] is True
    assert r["day_readout_cross_check"]["contradictions"] == []


def test_the_command_exits_nonzero_on_a_contradiction(tmp_path):
    """A cross-check whose failure does not change the exit code is decorative."""
    import subprocess
    cap = _wav(tmp_path / "cap.wav")
    log = tmp_path / "log.jsonl"
    log.write_text(json.dumps(_row(capture=str(cap))) + "\n")
    ro = tmp_path / "readouts"
    _readout(ro, replies=1, attributed=1)
    q = subprocess.run([sys.executable, str(ROOT / "scripts" / "chain_receipt.py"), "--log", str(log),
                        "--readouts", str(ro), "--at", "2026-12-13T10:00:00-05:00"],
                       capture_output=True, text=True)
    assert q.returncode == 4, (q.returncode, q.stdout, q.stderr)
    assert "DISAGREEMENT" in q.stderr


# --- item 411: the lane's own numbers include the operator's testing ---------------------------------------------

def _report(log):
    import subprocess
    q = subprocess.run([sys.executable, str(ROOT / "scripts" / "play_watcher.py"), "--report", "--log", str(log)],
                       capture_output=True, text=True)
    assert q.returncode == 0, q.stderr
    return json.loads(q.stdout)


def test_a_marked_test_session_is_reported_apart_from_the_live_numbers(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in [
        _row(at="2026-12-13T09:00:00-05:00", reply_classification="no_audible_speech"),
        _row(at="2026-12-13T09:05:00-05:00", reply_classification="no_audible_speech", test_traffic=True),
        {"at": "2026-12-13T09:06:00-05:00", "reply_classification": "annotation", "annotates_at": "2026-12-13T09:00:00-05:00",
         "test_traffic": True, "reason": "operator test: my rumble", "verdict": "TEST_TRAFFIC"},
    ]))
    c = _report(log)["counts"]
    assert c["rows"] == 2                       # rows counts SESSIONS; the annotation is not one
    assert c["no_audible_speech"] == 2
    assert c["test_traffic_sessions"] == 2      # the marked row, and the row an annotation marks WITH a reason
    # every session here is marked, so the live-only view is empty - and it says so rather than repeating the totals
    assert c["live_only"]["no_audible_speech"] == 0
    assert c["live_only"]["rows"] == 0


def test_an_annotation_without_a_reason_does_not_mark_a_session(tmp_path):
    """Refute condition: evidence, not inference. A bare mark with no reason cannot remove a session from the live
    numbers, because a guess that hides a real listener's silence is worse than a number that includes a test."""
    log = tmp_path / "log.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in [
        _row(at="2026-12-13T09:00:00-05:00", reply_classification="no_audible_speech"),
        {"at": "2026-12-13T09:06:00-05:00", "reply_classification": "annotation",
         "annotates_at": "2026-12-13T09:00:00-05:00", "test_traffic": True, "verdict": "TEST_TRAFFIC"},
    ]))
    c = _report(log)["counts"]
    assert c["test_traffic_sessions"] == 0, c
    assert c["live_only"]["no_audible_speech"] == 1


def test_a_mark_with_an_empty_reason_is_refused_at_the_writer(tmp_path):
    """Item 411 review finding: the report only recognises a retrospective mark that carries a reason, so the WRITER
    must refuse an empty one - a writer that appends a mark the reader ignores is a fail-open."""
    import subprocess
    log = tmp_path / "log.jsonl"
    log.write_text(json.dumps(_row(at="2026-12-13T10:52:00-05:00", reply_classification="no_audible_speech")) + "\n")
    before = log.read_text()
    for bad_reason in ("", "   "):
        q = subprocess.run([sys.executable, str(ROOT / "scripts" / "annotate_row.py"), "--log", str(log),
                            "--at", "2026-12-13T10:52:00-05:00", "--verdict", "TEST_TRAFFIC", "--test-traffic",
                            "--evidence", '{"x": 1}', "--reason", bad_reason, "--execute"],
                           capture_output=True, text=True)
        assert q.returncode == 5, (bad_reason, q.returncode, q.stderr)
        assert "REFUSED" in q.stderr
        assert log.read_text() == before, "a refused mark must not be appended"
