#!/usr/bin/env python3
"""The reply detector reports what the capture contains, and refuses what it cannot measure.

The failure these prevent is a fabricated reaction: a detector that counts the render's own decay as
"the listener replied" would fill the corpus item 341 measured as empty with rows nobody spoke.
"""
from __future__ import annotations

import array
import subprocess
import sys
import wave
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import reaction_capture as rc  # noqa: E402
import reaction_log as rl  # noqa: E402

PY_BIN = sys.executable
SR = 16000


def _wav(path: Path, samples, sr: int = SR, width: int = 2, channels: int = 1) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(sr)
        w.writeframes(array.array("h", samples).tobytes())
    return path


def _speechlike(n: int, amp: int = 6000) -> list[int]:
    """Continuously voiced, amplitude-modulated, non-sinusoidal energy.

    Deliberately never fully silent: an earlier version alternated 125 ms loud/silent blocks, and the
    detector then reported a reply 0.11 s later than the fixture "intended" - because the fixture's
    first block really was silent. The instrument was wrong, not the measurement.
    """
    out = []
    for i in range(n):
        block = (i // (SR // 8)) % 4
        level = amp * (0.45 + 0.55 * (block / 3))
        out.append(int(level * (1 if i % 2 else -1)))
    return out


def test_detects_a_realistic_reply_at_the_measured_gap(tmp_path):
    render = _wav(tmp_path / "render.wav", _speechlike(SR * 2))
    cap = _speechlike(SR * 2) + [0] * int(SR * 0.75) + _speechlike(SR * 1)
    capture = _wav(tmp_path / "cap.wav", cap)
    out = rc.detect(capture, 2.0, 4.0, 0.30, 4.0, render)
    assert out["reaction_present"] is True, out
    assert abs(out["gap_s"] - 0.75) <= 0.05, out["gap_s"]


def test_reports_absence_when_nothing_follows_playback(tmp_path):
    render = _wav(tmp_path / "render.wav", _speechlike(SR * 2))
    capture = _wav(tmp_path / "cap.wav", _speechlike(SR * 2) + [0] * (SR * 5))
    out = rc.detect(capture, 2.0, 4.0, 0.30, 4.0, render)
    assert out["reaction_present"] is False
    assert "no speech" in out["reason"]


def test_a_reply_outside_the_window_is_not_counted(tmp_path):
    render = _wav(tmp_path / "render.wav", _speechlike(SR * 2))
    cap = _speechlike(SR * 2) + [0] * (SR * 6) + _speechlike(SR * 1)
    capture = _wav(tmp_path / "cap.wav", cap)
    out = rc.detect(capture, 2.0, 4.0, 0.30, 4.0, render)
    assert out["reaction_present"] is False, out


def test_playback_end_is_derived_from_the_render_alignment(tmp_path):
    """The render sat 1.0 s into the capture; the tool must find that, not trust arithmetic."""
    render = _wav(tmp_path / "render.wav", _speechlike(SR * 2))
    capture = _wav(tmp_path / "cap.wav", [0] * SR + _speechlike(SR * 2) + [0] * (SR * 3))
    out = rc.detect(capture, None, 4.0, 0.30, 4.0, render)
    assert out["reaction_present"] is False
    align = out["render_alignment"]
    assert abs(align["offset_s"] - 1.0) <= 0.05, align
    assert align["correlation"] > 0.9, align


def test_refuses_a_capture_that_is_not_16bit_mono(tmp_path):
    capture = _wav(tmp_path / "cap8.wav", [0] * SR, width=1)
    proc = subprocess.run([PY_BIN, str(SCRIPTS / "reaction_capture.py"), "detect",
                           "--capture", str(capture), "--playback-end-s", "0.5"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode != 0
    assert "16-bit mono" in (proc.stderr + proc.stdout)


def test_refuses_without_playback_end_or_render(tmp_path):
    capture = _wav(tmp_path / "cap.wav", _speechlike(SR))
    proc = subprocess.run([PY_BIN, str(SCRIPTS / "reaction_capture.py"), "detect",
                           "--capture", str(capture)],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2
    assert "--playback-end-s is required" in proc.stderr


def test_play_watcher_refuses_a_monitor_source():
    """A monitor only carries what the system plays, so it cannot hear a person replying."""
    import play_watcher as pw  # noqa: PLC0415

    try:
        pw.pick_microphone("alsa_output.usb-X.analog-stereo.monitor")
    except SystemExit as exc:
        assert "monitor" in str(exc)
    else:
        raise AssertionError("a monitor source must be refused before any recording starts")


def test_play_watcher_defaults_to_a_microphone_name_filter():
    import play_watcher as pw  # noqa: PLC0415
    src = subprocess.run([PY_BIN, "-c",
                          "import sys; sys.path.insert(0, %r); import play_watcher as p; "
                          "print(p.pick_microphone(None))" % str(SCRIPTS)],
                         capture_output=True, text=True, timeout=60)
    assert src.returncode == 0, src.stderr[-300:]
    assert "alsa_input" in src.stdout and "monitor" not in src.stdout


def test_transcription_fails_closed_when_the_helper_cannot_run(tmp_path, monkeypatch):
    """A broken interpreter must yield an error, never a fabricated or empty transcript passed off as
    content."""
    import array as _array

    samples = _array.array("h", _speechlike(SR))
    monkeypatch.setenv("CHATTERBOX_WHISPER_PYTHON", "/bin/false")
    out = rc.transcribe_slice(samples, SR, 0.0, 1.0, "base.en", timeout_s=30)
    assert "transcript_error" in out
    assert not out.get("text")


def test_reaction_schema_carries_a_transcript_and_its_model():
    import reaction_log as rl  # noqa: PLC0415
    sig = rl.ReactionSignals(channel="voice", gap_s=1.36, reply_rms=0.048, reply_zcr=0.053,
                             transcript="you build the thing", transcript_model="base.en")
    assert sig.transcript_model == "base.en"
    assert sig.model_dump()["transcript"] == "you build the thing"
    # Absence stays absence: a reaction with no transcript stores None, not "".
    assert rl.ReactionSignals(channel="voice").transcript is None


def test_transcript_gate_refuses_a_level_it_cannot_trust():
    """Item 351 measured the boundary: peak >= 0.07 gave 0.018-0.158 WER, peak 0.0177 gave 0.911."""
    assert rc.reply_below_gate({"reply": {"peak": 0.0177}}) is True
    assert rc.reply_below_gate({"reply": {"peak": 0.0472}}) is True
    assert rc.reply_below_gate({"reply": {"peak": 0.0720}}) is False
    # No measured peak: cannot prove the level, so the words are not stored.
    assert rc.reply_below_gate({}) is True
    assert rc.reply_below_gate({"reply": {}}) is True


def test_gate_threshold_is_the_measured_one():
    assert rc.TRANSCRIPT_MIN_PEAK == 0.07
