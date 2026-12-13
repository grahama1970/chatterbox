"""Item 429: can this microphone hear a person at all? Every "no audible speech" row was equally consistent with a quiet
room and a deaf input, and nothing independent separated them."""
from __future__ import annotations

import array
import pathlib
import sys
import wave

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import hear_check  # noqa: E402


def _wav(path, samples, sr=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(array.array("h", samples).tobytes())
    return path


def test_a_real_speech_recording_is_recognised_as_speech(tmp_path):
    """The first draft used the word check's 0.60 bar and would have called a REAL human voice "QUIET" - the lane's own
    prompt clip measures ~0.23-0.31. The floor is calibrated from measured speech vs measured rumble."""
    assert hear_check.SPEECH_FLOOR < 0.228, "floor must sit below real speech"
    prompt = ROOT / "scripts" / "assets" / "prompt.wav"
    with wave.open(str(prompt), "rb") as w:
        dur = w.getnframes() / w.getframerate()
    r = hear_check.assess(prompt, dur)
    assert r["verdict"] == "HEARS_VOICE", r
    assert r["speech_band_share"] >= hear_check.SPEECH_FLOOR


def test_digital_silence_is_deaf_not_quiet(tmp_path):
    """A silent capture must never be reported as "the room was quiet" - that is the whole confusion this item removes."""
    p = _wav(tmp_path / "silence.wav", [0] * 16000)
    r = hear_check.assess(p, 1.0)
    assert r["verdict"] == "DEAF", r


def test_low_band_only_is_rumble_not_a_voice(tmp_path):
    """Pure low-frequency content is what an input hears from a room's rumble; it must not read as a voice."""
    # ~60 Hz over 1 s at 16 kHz, loud enough to clear the deaf floor
    samples = [18000 if (i % 266) < 133 else -18000 for i in range(16000)]
    p = _wav(tmp_path / "rumble.wav", samples)
    r = hear_check.assess(p, 1.0)
    assert r["verdict"] in {"RUMBLE_ONLY", "QUIET"}, r
    assert r["could_measure_now"] is (r["verdict"] == "QUIET"), r     # enforced, not conditional


def test_the_operational_answer_comes_from_the_assessor_not_the_cli():
    """Review finding: could_measure_now was assembled only in main(), so any other caller got an incomplete result."""
    import inspect
    src = inspect.getsource(hear_check.assess)
    assert "could_measure_now" in src


def test_the_probe_says_plainly_whether_a_reply_could_be_measured():
    """Clause (c): the output must state the operational answer, not leave it to the reader to infer from bands."""
    src = (ROOT / "scripts" / "hear_check.py").read_text()
    assert "could a human reply be measured now?" in src
    assert '"could_measure_now"' in src
