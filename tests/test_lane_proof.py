"""Item 430: the end-to-end proof must be able to FAIL, so its delta check is a pure function tested on its own."""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import lane_proof  # noqa: E402

GOOD_ROW = {"at": "2026-12-13T13:09:44-05:00", "reply_classification": "no_audible_speech",
            "playback_end_s": 2.61, "ended_by": "counted_stream_end", "playbacks_in_session": 1}
BEFORE = {"could_measure": 3, "could_not_measure": 1, "not_a_prompt": 11, "unknown": 0,
          "usable": 0, "criterion_s": 1.301}
AFTER = {**BEFORE, "could_measure": 4}


def test_the_promised_delta_is_accepted():
    assert lane_proof.check_delta(BEFORE, AFTER, [GOOD_ROW], 1) == []


def test_a_merged_session_is_refused_with_the_numbers():
    merged = {**GOOD_ROW, "reply_classification": "unmeasurable_rig_audio_joined", "playbacks_in_session": 2}
    failures = lane_proof.check_delta(BEFORE, BEFORE, [merged], 1)
    joined = " ".join(failures)
    assert "unmeasurable_rig_audio_joined" in joined
    assert "playbacks_in_session 2" in joined


def test_a_session_ended_by_the_bound_is_refused():
    bound = {**GOOD_ROW, "ended_by": "session_bound", "playback_end_s": 20.1}
    failures = lane_proof.check_delta(BEFORE, AFTER, [bound], 1)
    assert any("ended by 'session_bound'" in f for f in failures)


def test_a_span_below_the_prompt_criterion_is_refused():
    blip = {**GOOD_ROW, "playback_end_s": 0.35}
    failures = lane_proof.check_delta(BEFORE, AFTER, [blip], 1)
    assert any("below the prompt criterion" in f for f in failures)


def test_two_sessions_and_a_changed_usable_figure_are_refused():
    assert any("expected exactly 1 new session row" in f
               for f in lane_proof.check_delta(BEFORE, AFTER, [GOOD_ROW, GOOD_ROW], 1))
    assert any("usable replies changed" in f
               for f in lane_proof.check_delta(BEFORE, {**AFTER, "usable": 1}, [GOOD_ROW], 1))


def test_a_busy_or_refused_entry_is_refused():
    assert any("did not complete a run" in f for f in lane_proof.check_delta(BEFORE, BEFORE, [], 8))


# --- review findings on item 430: every check used to be conditional, so an incomplete reading could PASS -------------

def test_a_row_missing_its_fields_is_refused_not_accepted():
    """Finding 1: reply_classification / ended_by / playback_end_s were each checked only if present, so a malformed row
    could pass the end-to-end proof."""
    bare: dict = {"at": "2026-12-13T13:12:24-05:00"}
    failures = lane_proof.check_delta(BEFORE, AFTER, [bare], 1)
    joined = " ".join(failures)
    assert "no reply_classification" in joined
    assert "no ended_by" in joined
    assert "no playback_end_s" in joined


def test_a_failed_usable_readback_is_a_failure_not_a_zero():
    """Finding 2: figures() mapped a failed report to usable None, and None was coerced to 0 on both sides, so the usable
    invariant could pass without any reading at all."""
    broken = {**BEFORE, "usable": None, "usable_error": "play_watcher --report exited 1"}
    failures = lane_proof.check_delta(broken, AFTER, [GOOD_ROW], 1)
    assert any("usable-reply figure could not be read back" in f for f in failures), failures

    failures = lane_proof.check_delta(BEFORE, {**AFTER, "usable": None}, [GOOD_ROW], 1)
    assert any("usable-reply figure could not be read back" in f for f in failures), failures


def test_a_missing_measurability_figure_is_a_failure():
    failures = lane_proof.check_delta({**BEFORE, "could_measure": None}, AFTER, [GOOD_ROW], 1)
    assert any("could_measure could not be read" in f for f in failures), failures


def test_the_row_must_be_the_one_this_invocation_printed():
    """Finding 3: discovery took any qualifying row after the pre-run count, so an unrelated concurrent row could be
    selected and the proof could not show the row belonged to its own entry run."""
    failures = lane_proof.check_delta(BEFORE, AFTER, [GOOD_ROW], 1, entry_row_at="2026-12-13T09:99:99-05:00")
    assert any("cannot prove the row belongs to its own invocation" in f for f in failures), failures
    assert lane_proof.check_delta(BEFORE, AFTER, [GOOD_ROW], 1, entry_row_at=GOOD_ROW["at"]) == []
