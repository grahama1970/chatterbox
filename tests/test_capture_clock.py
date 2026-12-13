"""The clock rules, pinned without a microphone.

Item 361. Every rule below was learned by a live failure on 2026-12-12, and until now each was protected only by
whoever remembered it:

  * a 2 kHz marker locked onto speech and reported the "click" at exactly 2.23 s in four different clips;
  * the nominal 0.25 s spacing was used instead of the measured one (paplay costs ~0.2 s per burst), so every run
    found one click and the clock silently degraded to a single unidentifiable transient;
  * two isolated 6 kHz transients inside speech were accepted as a train, producing an offset of -19.8 s and a
    playback_end beyond the end of the file;
  * a 24.2 s capture at peak 0.0013 (digital silence) was measured rather than refused, and the run failed three
    stages later with a misleading reason.

Each test builds the audio it needs, so it says something about the code today and not about the hardware.
"""
from __future__ import annotations

import array
import math
import pathlib
import sys
import tempfile
import wave

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import capture_with_clock as cc  # noqa: E402


def write_wav(samples: array.array, sr: int = 44100) -> pathlib.Path:
    fh = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    with wave.open(fh.name, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(samples.tobytes())
    return pathlib.Path(fh.name)


def tone(freq: float, ms: int, amp: int = 12000, sr: int = 44100) -> array.array:
    n = int(sr * ms / 1000)
    return array.array("h", [int(amp * math.sin(2 * math.pi * freq * i / sr)) for i in range(n)])


def silence(ms: int, sr: int = 44100) -> array.array:
    return array.array("h", [0] * int(sr * ms / 1000))


def build(bursts: list[tuple[float, array.array]], sr: int = 44100) -> array.array:
    """Place bursts at the given second offsets in a silent bed."""
    total = max(int(t * sr) + len(b) for t, b in bursts) + sr // 2
    buf = array.array("h", [0] * total)
    for t, b in bursts:
        start = int(t * sr)
        buf[start:start + len(b)] = b
    return buf


# --- rule: the marker is found by ITS tone, at the position it was played ---------------------------------

def test_onsets_are_found_where_the_bursts_were_played():
    bursts = [(0.50, tone(6000, 40)), (1.00, tone(6000, 40)), (1.50, tone(6000, 40))]
    path = write_wav(build(bursts))
    try:
        onsets = cc.click_onsets_hz(path)
    finally:
        path.unlink(missing_ok=True)
    assert len(onsets) == 3, onsets
    for expected, found in zip((0.50, 1.00, 1.50), onsets):
        assert abs(found - expected) < 0.03, (expected, found)


def test_speech_band_energy_is_not_the_marker():
    """A 2 kHz tone is what the first detector used; at the 6 kHz marker it must not register."""
    bursts = [(0.30, tone(2000, 1200)), (1.00, tone(2000, 1200))]     # long speech-band 'sibilance'
    path = write_wav(build(bursts))
    try:
        onsets = cc.click_onsets_hz(path)
    finally:
        path.unlink(missing_ok=True)
    assert onsets == [], f"speech-band tone was mistaken for the marker: {onsets}"


# --- rule: spacing is measured from the clicks that were actually played ----------------------------------

def test_spacing_comes_from_the_measured_click_times_not_the_constant():
    # paplay makes a nominal 0.25 s train land ~0.45 s apart.
    click_walls = [0.0, 0.45, 0.90, 1.35, 1.80]
    onsets = [0.12, 0.57, 1.02, 1.47, 1.92]          # the last five clicks, all recorded
    clock = cc.measure_clock(click_walls, onsets)
    assert abs(clock["spacing"] - 0.45) < 0.001, clock["spacing"]
    assert len(clock["chain"]) == 5, clock["chain"]
    assert clock["clock_measured"] is True
    # With the nominal constant, the same onsets are not a chain (0.45 gaps vs 0.25 expected).
    wrong = cc.train_chain(onsets, spacing=cc.SPACING, tol=0.08)
    assert len(wrong) <= 1, f"nominal spacing should not connect a 0.45 s train: {wrong}"


def test_start_time_is_taken_from_the_first_recorded_click():
    click_walls = [10.0, 10.45, 10.90, 11.35]
    onsets = [0.20, 0.65, 0.85]                      # first two are the train; the third is a stray
    clock = cc.measure_clock(click_walls, onsets)
    # chain = the first two (0.45 apart); recorded clicks are the last 2 played -> click_walls[2] = 10.90
    assert len(clock["chain"]) == 2, clock["chain"]
    assert abs(clock["capture_start_wall"] - (10.90 - 0.20)) < 1e-6


# --- rule: an isolated transient in speech is NOT a train -------------------------------------------------

def test_isolated_transient_is_not_accepted_as_a_clock():
    click_walls = [0.0, 0.38, 0.76, 1.14, 1.52, 1.90, 2.28, 2.66, 3.04, 3.42, 3.80, 4.18]
    onsets = [23.59, 23.71]                          # what a quiet sink produced: two stray hits in speech
    clock = cc.measure_clock(click_walls, onsets)
    assert clock["clock_measured"] is False, clock
    assert len(clock["chain"]) < cc.MIN_TRAIN


def test_clock_is_unmeasured_when_the_train_is_too_short():
    click_walls = [0.0, 0.38, 0.76, 1.14]
    for n in (0, 1, 2):
        clock = cc.measure_clock(click_walls, [0.10 + 0.38 * i for i in range(n)])
        assert clock["clock_measured"] is False, (n, clock)


def test_three_connected_bursts_are_enough():
    click_walls = [0.0, 0.38, 0.76, 1.14]
    clock = cc.measure_clock(click_walls, [0.10, 0.48, 0.86])
    assert clock["clock_measured"] is True
    assert len(clock["chain"]) == 3


# --- rule: digitised silence is refused by name -----------------------------------------------------------

def test_silent_capture_is_refused():
    path = write_wav(silence(2000))
    try:
        assert cc.is_silent(path) is True
        assert cc.capture_peak(path) < cc.SILENCE_FLOOR
    finally:
        path.unlink(missing_ok=True)


def test_audible_capture_is_not_refused():
    path = write_wav(silence(200) + tone(440, 800) + silence(200))
    try:
        assert cc.is_silent(path) is False
        assert cc.capture_peak(path) > cc.SILENCE_FLOOR
    finally:
        path.unlink(missing_ok=True)


def test_missing_file_reads_as_silent_not_as_an_exception():
    """A capture that does not exist must not look like a measurement - and must not crash the caller."""
    assert cc.capture_peak(pathlib.Path("/tmp/definitely-not-a-capture-361.wav")) == 0.0
    assert cc.is_silent(pathlib.Path("/tmp/definitely-not-a-capture-361.wav")) is True
