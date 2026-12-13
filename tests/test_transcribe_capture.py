"""Item 404: the lane must be able to answer "did anyone speak?" in words, under bounds it can actually run."""
from __future__ import annotations

import array
import math
import pathlib
import subprocess
import sys
import wave

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "transcribe_capture.py"
sys.path.insert(0, str(ROOT / "scripts"))

import transcribe_capture as tc  # noqa: E402


def _write_wav(path: pathlib.Path, samples: list[int], sr: int = 16000) -> pathlib.Path:
    w = wave.open(str(path), "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(sr)
    w.writeframes(array.array("h", samples).tobytes())
    w.close()
    return path


def _tone(n: int, amp: int, sr: int = 16000, freq: float = 220.0) -> list[int]:
    return [int(amp * math.sin(2 * math.pi * freq * i / sr)) for i in range(n)]


def test_a_missing_capture_is_refused_not_transcribed(tmp_path):
    q = subprocess.run([sys.executable, str(SCRIPT), "--wav", str(tmp_path / "nope.wav")],
                       capture_output=True, text=True, timeout=120)
    assert q.returncode == 3, q.stderr
    assert "MISSING" in q.stderr


def test_a_time_range_slices_exactly_the_requested_span(tmp_path):
    sr = 16000
    samples = _tone(sr * 4, amp=20000)            # 4 s of a loud tone
    src = _write_wav(tmp_path / "src.wav", samples, sr)
    out, gain = tc._read_range(src, 1.5, 2.5)
    try:
        w = wave.open(str(out))
        got = w.getnframes() / w.getframerate()
        w.close()
        assert abs(got - 1.0) < 0.01, got
        assert gain == 1.0, gain                  # loud audio is not boosted
    finally:
        out.unlink(missing_ok=True)


def test_a_quiet_capture_is_boosted_so_a_whisper_gets_a_fair_hearing(tmp_path):
    sr = 16000
    src = _write_wav(tmp_path / "quiet.wav", _tone(sr, amp=300), sr)
    out, gain = tc._read_range(src, None, None)
    try:
        assert gain > 10, gain                    # peak 300 -> full scale
        w = wave.open(str(out))
        data = array.array("h")
        data.frombytes(w.readframes(w.getnframes()))
        w.close()
        assert max(abs(v) for v in data) >= 29000
    finally:
        out.unlink(missing_ok=True)


def test_the_memory_cap_can_be_disabled_and_never_raises():
    # The default is deliberately large: a 6 GiB RLIMIT_AS kills the av/ctranslate2 load (measured: rc 124 / a
    # libgfortran mmap failure), so the bound must be one the stack can run under.
    tc._cap_memory(0)
    tc._cap_memory(-1)
    assert tc.MEM_CAP_GB >= 16
