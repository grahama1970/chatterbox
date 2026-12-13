"""Item 405: an energy candidate must survive a word check before it is called a reply - without silencing real people."""
from __future__ import annotations

import array
import math
import pathlib
import sys
import wave

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import play_watcher as pw  # noqa: E402


def _wav(path: pathlib.Path, samples: list[int], sr: int = 16000) -> pathlib.Path:
    w = wave.open(str(path), "wb")
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
    w.writeframes(array.array("h", samples).tobytes()); w.close()
    return path


def _tone(n: int, freq: float, amp: int = 9000, sr: int = 16000) -> list[int]:
    return [int(amp * math.sin(2 * math.pi * freq * i / sr)) for i in range(n)]


def test_a_voice_band_tone_keeps_its_energy_in_the_speech_band(tmp_path):
    p = _wav(tmp_path / "voice.wav", _tone(16000, 440.0))
    share = pw.speech_band_share(str(p), 0.0, 1.0)
    assert share is not None
    assert share[0] > 0.60, share          # a 440 Hz tone is speech-band energy
    assert share[1] < 0.10, share


def test_a_hum_is_not_voice_band_energy(tmp_path):
    p = _wav(tmp_path / "hum.wav", _tone(16000, 70.0))
    share = pw.speech_band_share(str(p), 0.0, 1.0)
    assert share is not None
    assert share[0] < 0.10, share
    assert share[1] > 0.80, share          # exactly the 76 Hz rumble that fooled the detector


def test_a_hum_is_periodic_which_is_why_periodicity_cannot_be_the_gate(tmp_path):
    p = _wav(tmp_path / "hum.wav", _tone(16000, 70.0))
    frac = pw.periodic_fraction(str(p), 0.0, 1.0)
    assert frac is not None and frac > 0.9, frac   # a hum correlates with itself; this measures why the gate moved


def _stub(monkeypatch, verdict):
    monkeypatch.setattr(pw, "word_check", lambda *a, **k: {"verdict": verdict, "words": ""})


def test_no_words_plus_no_speech_band_is_downgraded(tmp_path, monkeypatch):
    p = _wav(tmp_path / "hum.wav", _tone(16000, 70.0))
    _stub(monkeypatch, "NO_SPEECH")
    cls, wc = pw.classify_candidate(True, str(p), {"start_s": 0.0, "duration_s": 1.0})
    assert cls == "unmeasurable_no_words", (cls, wc)
    assert wc["decided_by"] == "word_check+speech_band", wc


def test_no_words_but_voice_band_energy_does_not_veto_a_possible_reply(tmp_path, monkeypatch):
    """The refute condition: a quiet human reply the recogniser misses still carries voice-band energy, so it must
    survive. A veto that silences real people is worse than a detector that admits it cannot tell."""
    p = _wav(tmp_path / "voice.wav", _tone(16000, 440.0))
    _stub(monkeypatch, "NO_SPEECH")
    cls, wc = pw.classify_candidate(True, str(p), {"start_s": 0.0, "duration_s": 1.0})
    assert cls is None, (cls, wc)
    assert wc["decided_by"] == "speech_band_over_recogniser", wc


def test_an_unavailable_recogniser_fails_open(tmp_path, monkeypatch):
    p = _wav(tmp_path / "hum.wav", _tone(16000, 70.0))
    _stub(monkeypatch, "UNAVAILABLE")
    cls, wc = pw.classify_candidate(True, str(p), {"start_s": 0.0, "duration_s": 1.0})
    assert cls is None, (cls, wc)          # never drop a possible reply because ASR is missing
    assert wc["decided_by"] == "unavailable"


def test_words_recognised_keep_the_reply(tmp_path, monkeypatch):
    p = _wav(tmp_path / "hum.wav", _tone(16000, 70.0))
    _stub(monkeypatch, "SPEECH")
    cls, wc = pw.classify_candidate(True, str(p), {"start_s": 0.0, "duration_s": 1.0})
    assert cls is None, (cls, wc)
    assert wc["decided_by"] == "word_check"


def test_the_check_can_be_disabled_and_skips_non_candidates(tmp_path):
    p = _wav(tmp_path / "hum.wav", _tone(16000, 70.0))
    assert pw.classify_candidate(True, str(p), {"start_s": 0.0, "duration_s": 1.0},
                                 word_check_enabled=False) == (None, {})
    assert pw.classify_candidate(False, str(p), {"start_s": 0.0, "duration_s": 1.0}) == (None, {})
    assert pw.classify_candidate(True, str(p), None) == (None, {})


def test_an_annotation_adds_evidence_without_moving_a_count(tmp_path):
    """Item 407: a row that survived examination must carry the evidence that justified keeping it - and gaining that
    provenance must not change what the row counts as."""
    import json, subprocess
    watcher = ROOT / "scripts" / "play_watcher.py"
    annotate = ROOT / "scripts" / "annotate_row.py"
    log = tmp_path / "log.jsonl"
    log.write_text(json.dumps({"at": "2026-12-13T10:44:56-05:00", "attempt": 1, "playbacks_in_session": 1,
                               "reply_classification": "reply_measured", "gap_s": 1.885,
                               "capture": "capture-41.wav"}) + "\n")

    def counts():
        q = subprocess.run([sys.executable, str(watcher), "--report", "--log", str(log)],
                           capture_output=True, text=True)
        assert q.returncode == 0, q.stderr
        d = json.loads(q.stdout)
        return d["counts"], d["window"]

    before, _ = counts()
    q = subprocess.run([sys.executable, str(annotate), "--log", str(log), "--at", "2026-12-13T10:44:56-05:00",
                        "--verdict", "HUMAN_REPLY", "--evidence", '{"transcript": "I don'+"'"+'t know."}',
                        "--reason", "examined", "--execute"], capture_output=True, text=True)
    assert q.returncode == 0, q.stderr
    after, win = counts()
    assert after["reply_measured"] == before["reply_measured"] == 1     # provenance must not change the number
    assert after["rows"] == before["rows"]
    assert after.get("annotations") == 1
    assert win["annotated_ats"] == ["2026-12-13T10:44:56-05:00"]

    # an empty or non-JSON evidence blob is refused: an annotation without evidence is the thing it exists to prevent
    bad = subprocess.run([sys.executable, str(annotate), "--log", str(log), "--at", "2026-12-13T10:44:56-05:00",
                          "--verdict", "UNKNOWN", "--evidence", "not json", "--reason", "x"],
                         capture_output=True, text=True)
    assert bad.returncode == 4, bad.stderr


def _report(log):
    import json, subprocess
    q = subprocess.run([sys.executable, str(ROOT / "scripts" / "play_watcher.py"), "--report", "--log", str(log)],
                       capture_output=True, text=True)
    assert q.returncode == 0, q.stderr
    return json.loads(q.stdout)


def test_a_reply_with_no_turn_is_not_corpus_material(tmp_path):
    """Item 408: attribution used to be impossible by construction (it required clock_measured, which is always False),
    so `attributed` could never leave zero however careful a run was. A reply is attributable when it is tied to a
    KNOWN TURN and positioned against that turn's playback."""
    import json
    log = tmp_path / "log.jsonl"
    log.write_text(json.dumps({"at": "2026-12-13T11:00:00-05:00", "attempt": 1, "playbacks_in_session": 1,
                               "reply_classification": "reply_measured", "gap_s": 1.9, "playback_end_s": 5.4,
                               "clock_measured": False, "turn_id": None}) + "\n")
    h = _report(log)["human_replies"]
    assert h["classified_reply_rows"] == 1
    assert h["attributed_to_a_known_playback"] == 0
    assert h["rows_without_provenance"] == 1
    assert h["corpus_eligible"] == 0
    assert "NOT corpus material" in h["note"]


def test_naming_the_turn_makes_it_attributable(tmp_path):
    """Item 408 + item 432: a turn id plus a playback position makes a reply ATTRIBUTED; only the operator's own
    confirmation makes it USABLE, because no audio feature can tell a bleed from a soft voice on this mic."""
    import json, subprocess
    log = tmp_path / "log.jsonl"
    log.write_text(json.dumps({"at": "2026-12-13T11:00:00-05:00", "attempt": 1, "playbacks_in_session": 1,
                               "reply_classification": "reply_measured", "gap_s": 1.9, "playback_end_s": 5.4,
                               "clock_measured": False, "turn_id": None}) + "\n")
    q = subprocess.run([sys.executable, str(ROOT / "scripts" / "annotate_row.py"), "--log", str(log),
                        "--at", "2026-12-13T11:00:00-05:00", "--verdict", "HUMAN_REPLY", "--turn-id", "turn-abc",
                        "--evidence", '{"drill": true}', "--reason", "the drill played this turn", "--execute"],
                       capture_output=True, text=True)
    assert q.returncode == 0, q.stderr
    h = _report(log)["human_replies"]
    # Item 432: attribution is no longer sufficient - the row is attributed but AWAITING the presence signal.
    assert h["rows_without_provenance"] == 0
    assert h["attributed_to_a_known_playback"] == 0, h
    assert h["awaiting_presence_confirmation"] == ["2026-12-13T11:00:00-05:00"]
    # the operator says they spoke: now it is usable
    (tmp_path / "presence.jsonl").write_text(json.dumps(
        {"presence_signal": "operator_confirmation", "at": "2026-12-13T11:00:00-05:00", "spoke": "yes",
         "by": "graham", "reason": "I said it", "ts": "2026-12-13T16:05:00Z"}) + "\n")
    h = _report(log)["human_replies"]
    assert h["attributed_to_a_known_playback"] == 1, h
    assert h["corpus_eligible"] == 1


def test_a_turn_without_a_playback_position_is_still_not_attributable(tmp_path):
    """A turn id alone is not attribution: the reply must also sit against a known playback in its own capture."""
    import json
    log = tmp_path / "log.jsonl"
    log.write_text(json.dumps({"at": "2026-12-13T11:00:00-05:00", "attempt": 1, "playbacks_in_session": 1,
                               "reply_classification": "reply_measured", "gap_s": None, "playback_end_s": None,
                               "clock_measured": False, "turn_id": "turn-abc"}) + "\n")
    h = _report(log)["human_replies"]
    assert h["attributed_to_a_known_playback"] == 0, h
    assert h["corpus_eligible"] == 0
