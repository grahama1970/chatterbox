#!/usr/bin/env python3
"""The reaction log refuses what it cannot honestly record.

The failure these prevent: a turn logged without a real render, or a reaction attached to a
turn that does not exist (which would silently create a row whose "next turn" belongs to
something else). Both are refusals, not guesses.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "reaction_log.py"
PY_BIN = sys.executable


def run(*args: str):
    return subprocess.run([PY_BIN, str(SCRIPT), *args], capture_output=True, text=True,
                          timeout=120)


def test_record_refuses_a_missing_receipt():
    proc = run("record", "--receipt", "/nonexistent/receipt.json", "--persona", "spyke")
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "receipt not found" in proc.stderr


def test_record_refuses_a_receipt_without_a_render(tmp_path):
    receipt = tmp_path / "r.json"
    receipt.write_text('{"voice":"spyke","out":"/nonexistent/audio.wav"}')
    proc = run("record", "--receipt", str(receipt), "--persona", "spyke")
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "render not found" in proc.stderr


def test_attach_refuses_an_unknown_turn():
    proc = run("attach", "--turn-id", "definitely-not-logged", "--channel", "intercom")
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "no logged turn" in proc.stderr


def test_attach_rejects_an_unknown_channel():
    proc = run("attach", "--turn-id", "x", "--channel", "telepathy")
    assert proc.returncode != 0
    assert "channel" in (proc.stderr + proc.stdout)


def test_schema_rejects_unknown_channel_without_touching_the_daemon():
    """Validation is schema-only (Pydantic), so a bad channel fails before any write."""
    sys.path.insert(0, str(SCRIPT.parent))
    from reaction_log import ReactionSignals  # noqa: PLC0415
    try:
        ReactionSignals(channel="telepathy")
    except Exception as exc:  # pydantic ValidationError
        assert "channel" in str(exc)
    else:
        raise AssertionError("an unknown channel must be rejected")


def test_measure_refuses_non_16bit_audio(tmp_path):
    """An 8-bit WAV read as int16 would produce a confident, wrong RMS."""
    import wave
    wav = tmp_path / "eight.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(16000)
        w.writeframes(bytes(1600))
    receipt = tmp_path / "r.json"
    receipt.write_text('{"voice":"spyke","route":"native","out":"%s"}' % wav)
    proc = run("record", "--receipt", str(receipt), "--persona", "spyke")
    assert proc.returncode != 0
    assert "unsupported PCM layout" in (proc.stderr + proc.stdout)


def test_forget_does_not_claim_deletion():
    proc = run("forget", "--turn-id", "definitely-not-logged")
    assert proc.returncode == 2
    assert "no logged turn" in proc.stderr
