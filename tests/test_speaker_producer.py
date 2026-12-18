"""Item 462 speaker producer: pure-logic tests plus one offline run on a saved enrollment WAV (no mic, no audio)."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import speaker_producer as sp  # noqa: E402
import voice_registry as vr  # noqa: E402

REG = {"agents": {"alex": {"embedding": [1.0, 0.0]}}, "humans": {"graham": {"embedding": [0.0, 1.0]}}}


def test_confident_human_unlocks_personal_memory():
    v = sp.classify(vr.decide({"graham": 0.88, "alex": 0.57}), REG)
    assert v["kind"] == "human" and v["speaker_id"] == "graham" and v["allow_personal_memory"] is True


def test_unknown_voice_fails_closed():
    v = sp.classify(vr.decide({"graham": 0.55, "alex": 0.50}), REG)
    assert v["kind"] == "unknown" and v["speaker_id"] is None and v["allow_personal_memory"] is False


def test_ambiguous_human_fails_closed():
    v = sp.classify(vr.decide({"graham": 0.70, "alex": 0.68}), REG)
    assert v["allow_personal_memory"] is False


def test_agent_match_never_unlocks_personal_memory():
    v = sp.classify(vr.decide({"alex": 0.80, "graham": 0.30}), REG)
    assert v["kind"] == "agent" and v["speaker_id"] is None and v["allow_personal_memory"] is False


def test_event_has_exact_journal_fields_and_no_sequence():
    v = sp.classify(vr.decide({"graham": 0.88, "alex": 0.57}), REG)
    e = sp.build_event(v, {"graham": 0.88, "alex": 0.57}, "ab" * 32, "s", "t", "evt-final", True, False, "spk-t")
    assert set(e) == {"schema", "event_id", "session_id", "turn_id", "type", "created_at", "causation_id",
                      "correlation_id", "producer", "mocked", "live", "artifact_hashes", "receipt_hash", "payload"}
    assert "sequence" not in e and e["type"] == "speaker.verification.completed"
    assert e["mocked"] is True and e["live"] is False and e["causation_id"] == "evt-final"
    assert e["payload"]["scope"] == "full_turn"


def test_resolve_payload_matches_memory_schema():
    v = sp.classify(vr.decide({"graham": 0.88, "alex": 0.57}), REG)
    p = sp.resolve_payload(v, {"graham": 0.88, "alex": 0.57}, "s", "t", "spk-t", REG)
    assert p["candidates"][0]["speaker_id"] == "graham" and p["allow_personal_memory"] is True
    assert all({"speaker_id", "confidence"} <= set(c) for c in p["candidates"])
    assert p["threshold"] == vr.MIN_SCORE and p["ambiguity_margin"] == vr.MIN_MARGIN


WAV = pathlib.Path("/tmp/enroll-answer2.wav")


@pytest.mark.skipif(not WAV.exists(), reason="saved enrollment answer not present")
def test_saved_enrollment_answer_is_graham():
    out = sp.verify_turn(WAV, "mock-s", "t", "evt-final", mocked=True, live=False)
    assert out["verdict"]["speaker_id"] == "graham" and out["resolve"]["allow_personal_memory"] is True
