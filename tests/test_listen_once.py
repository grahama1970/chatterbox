"""Item 414: one command for the lane's only human step, with a vocabulary that cannot say PASS over nothing."""
from __future__ import annotations

import array
import datetime
import json
import os
import pathlib
import subprocess
import wave

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENTRY = ROOT / "scripts" / "listen_once.sh"


def _wav(path: pathlib.Path, samples: list[int], sr: int = 16000) -> pathlib.Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(array.array("h", samples).tobytes())
    return path


def _log(tmp_path, capture, seconds_ago=0.0, name="log.jsonl"):
    now = datetime.datetime.now().astimezone()
    at = (now - datetime.timedelta(seconds=seconds_ago)).isoformat()
    p = tmp_path / name
    p.write_text(json.dumps({"at": at, "attempt": 1, "playbacks_in_session": 1,
                             "reply_classification": "no_audible_speech", "playback_end_s": 2.0,
                             "capture": str(capture), "playback_sink": "jabra"}) + "\n")
    return p


def _run(log, **env):
    e = {**os.environ, "CHATTERBOX_LOG": str(log), **{k: str(v) for k, v in env.items()}}
    return subprocess.run(["bash", str(ENTRY)], capture_output=True, text=True, env=e, timeout=180)


def test_a_dirty_window_reports_busy_without_playing_anything(tmp_path):
    """No flags: a person runs the command, gets one word, and knows nothing was wasted.

    The capture here must be a live-room level one, NOT digital silence: a silent capture is correctly reported as
    RIG_FAILURE by the pre-flight (item 391) before the window guard is reached, and using one would test the wrong gate.
    """
    cap = _wav(tmp_path / "cap.wav", [600, -600] * 800)
    log = _log(tmp_path, cap, seconds_ago=1)
    q = _run(log, CHATTERBOX_MAX_WAIT_S=1, CHATTERBOX_TURN_ID="turn-t-busy")
    assert q.returncode == 8, (q.returncode, q.stdout, q.stderr)
    assert "RESULT: BUSY" in q.stdout
    assert "nothing was played" in q.stdout
    assert "playing the render" not in q.stdout


def test_a_muted_microphone_reports_rig_failure_not_the_speakers_silence(tmp_path):
    """Item 392's lesson, at the front door: a dead input must never read as 'nobody spoke'."""
    cap = _wav(tmp_path / "silent.wav", [0] * 16000)      # digital silence
    log = _log(tmp_path, cap, seconds_ago=0)
    q = _run(log, CHATTERBOX_TURN_ID="turn-t-dead")
    assert q.returncode == 6, (q.returncode, q.stdout, q.stderr)
    assert "RESULT: RIG_FAILURE" in q.stdout
    assert "not a failed attempt by you" in q.stdout
    assert "RESULT: PASS" not in q.stdout


def test_it_carries_a_turn_id_by_default_and_says_which_one(tmp_path):
    """Attribution must not depend on the person remembering a flag (item 408)."""
    cap = _wav(tmp_path / "cap.wav", [0] * 1600)
    log = _log(tmp_path, cap, seconds_ago=1)
    q = _run(log, CHATTERBOX_MAX_WAIT_S=1)             # no CHATTERBOX_TURN_ID supplied
    assert "listen once - turn turn-" in q.stdout, q.stdout
    assert "turn-" in q.stdout


def test_the_vocabulary_cannot_say_pass_without_a_measured_reply():
    """Refute condition: PASS is printed only when a reply was measured AND its words were read."""
    src = ENTRY.read_text()
    assert 'cls == "reply_measured" and transcript' in src
    # and the fallback branch is not PASS
    assert 'word, why = "UNMEASURED", f"nothing was measured' in src


def test_the_entry_plays_a_stored_clip_so_only_one_sound_is_made():
    """Item 416: espeak-ng opens its own sink-input even with -w/--stdout/-q, so a synthesized prompt played twice and
    every run merged (playbacks_in_session 2). A stored clip means the run makes exactly one sound."""
    src = ENTRY.read_text()
    assert 'CHATTERBOX_PROMPT_CLIP' in src and 'assets/prompt.wav' in src
    assert (ROOT / "scripts" / "assets" / "prompt.wav").is_file()


def test_the_chain_receipt_is_invoked_from_the_scripts_directory():
    """Inside a stdin heredoc __file__ is not the script, so resolving the chain receipt from it pointed at the caller's
    cwd; the receipt then contained "can't open file" and every outcome claimed DISAGREES."""
    src = ENTRY.read_text()
    assert 'scripts_dir / "chain_receipt.py"' in src
    assert 'Path(__file__).resolve().parent / "chain_receipt.py"' not in src
