"""Item 413: a human run must never be spent inside a capture window that already has a playback in it."""
from __future__ import annotations

import datetime
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import clean_window as cw  # noqa: E402


def _log(tmp_path, rows):
    p = tmp_path / "log.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return p


def _session(seconds_ago: float, now: datetime.datetime) -> dict:
    at = (now - datetime.timedelta(seconds=seconds_ago)).isoformat()
    return {"at": at, "attempt": 1, "playbacks_in_session": 1, "reply_classification": "no_audible_speech",
            "playback_end_s": 2.0, "capture": "/tmp/x.wav", "playback_sink": "jabra"}


def test_a_recent_playback_makes_the_window_busy_and_states_the_wait(tmp_path):
    now = datetime.datetime.now().astimezone()
    r = cw.assess(_log(tmp_path, [_session(3, now)]), window_s=12, max_wait_s=20, now=now)
    assert r["verdict"] == "BUSY"
    assert r["refuse"] is False
    assert 8 <= r["wait_s"] <= 9.5, r
    assert "unmeasurable_rig_audio_joined" in r["why"]      # names the merge that would have happened


def test_a_wait_longer_than_the_bound_is_a_refusal_not_a_hidden_delay(tmp_path):
    """Refute condition: a guard that silently makes the human wait is not an improvement over a wasted run."""
    now = datetime.datetime.now().astimezone()
    r = cw.assess(_log(tmp_path, [_session(1, now)]), window_s=12, max_wait_s=2, now=now)
    assert r["verdict"] == "BUSY" and r["refuse"] is True
    assert "not wasted" in r["why"]
    assert r["wait_s"] > r["max_wait_s"]


def test_an_old_playback_is_clean(tmp_path):
    now = datetime.datetime.now().astimezone()
    r = cw.assess(_log(tmp_path, [_session(90, now)]), window_s=12, max_wait_s=20, now=now)
    assert r["verdict"] == "CLEAN"
    assert r["wait_s"] == 0


def test_an_unreadable_log_fails_closed(tmp_path):
    r = cw.assess(tmp_path / "absent.jsonl", window_s=12, max_wait_s=20)
    assert r["verdict"] == "UNREADABLE"


def test_the_drill_refuses_before_playing_into_a_dirty_window(tmp_path):
    """The whole point: refuse BEFORE the person is asked to speak, and never play the clip."""
    now = datetime.datetime.now().astimezone()
    log = _log(tmp_path, [_session(2, now)])
    clip = tmp_path / "clip.wav"
    import array, wave
    with wave.open(str(clip), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(array.array("h", [0] * 1600).tobytes())
    q = subprocess.run(["bash", str(ROOT / "scripts" / "human_reply_drill.sh"), "--log", str(log),
                        "--render", str(clip), "--max-wait-s", "1", "--wait", "1"],
                       capture_output=True, text=True, timeout=120)
    assert q.returncode == 8, (q.returncode, q.stdout, q.stderr)
    assert "refusing before playing anything" in q.stderr
    assert "not wasted" in q.stderr
    assert "playing the render" not in q.stdout, "the guard must refuse BEFORE playback"


def _clip(tmp_path) -> pathlib.Path:
    import array, wave
    clip = tmp_path / "clip.wav"
    with wave.open(str(clip), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(array.array("h", [0] * 1600).tobytes())
    return clip


def test_an_unreadable_log_refuses_before_playing(tmp_path):
    """Review finding: an unreadable log means cleanliness cannot be claimed, so playing would be a guess."""
    q = subprocess.run(["bash", str(ROOT / "scripts" / "human_reply_drill.sh"),
                        "--log", str(tmp_path / "absent.jsonl"), "--render", str(_clip(tmp_path)), "--wait", "1"],
                       capture_output=True, text=True, timeout=120)
    assert q.returncode == 3, (q.returncode, q.stdout, q.stderr)
    assert "refusing before playing anything" in q.stderr
    assert "could not be read" in q.stderr
    assert "playing the render" not in q.stdout


def test_a_window_that_stays_busy_after_the_wait_refuses_instead_of_continuing(tmp_path):
    """Review finding: warning and continuing after the wait recreated the merge this item exists to prevent. A row
    arriving during the wait must turn the run into a refusal, not a warning."""
    now = datetime.datetime.now().astimezone()
    log = _log(tmp_path, [_session(2, now)])
    clip = _clip(tmp_path)

    # the wait is short (window 3 s), and a new playback lands DURING it: the recheck must fail
    def _inject():
        import time
        time.sleep(0.8)
        with log.open("a") as fh:
            fh.write(json.dumps(_session(0, datetime.datetime.now().astimezone())) + "\n")

    import threading
    t = threading.Thread(target=_inject, daemon=True)
    t.start()
    q = subprocess.run(["bash", str(ROOT / "scripts" / "human_reply_drill.sh"), "--log", str(log),
                        "--render", str(clip), "--window-s", "3", "--max-wait-s", "10", "--wait", "1"],
                       capture_output=True, text=True, timeout=180)
    t.join(timeout=5)
    assert q.returncode == 8, (q.returncode, q.stdout, q.stderr)
    assert "STILL busy after the" in q.stderr or "still inside the capture window" in q.stderr
    assert "playing the render" not in q.stdout


def test_a_half_written_tail_is_not_a_corrupt_log(tmp_path):
    """Item 415, measured live: the watcher appends while the guard reads, so the last line can be truncated. Treating
    that as UNREADABLE made the entry refuse ("the log could not be read") while the same guard run by hand said CLEAN -
    a false refusal that wastes the very run the guard protects."""
    log = tmp_path / "log.jsonl"
    log.write_text('{"at":"2026-12-13T12:00:00-05:00","reply_classification":"no_audible_speech","playback_end_s":2.0}\n'
                   '{"at":"2026-12-13T12:00:01-05:00","reply_cla')
    q = subprocess.run(["python3", str(ROOT / "scripts" / "clean_window.py"), "--log", str(log), "--json"],
                       capture_output=True, text=True)
    assert q.returncode == 0, (q.returncode, q.stdout, q.stderr)
    assert json.loads(q.stdout)["verdict"] in {"CLEAN", "BUSY"}


def test_a_log_with_nothing_readable_still_fails_closed(tmp_path):
    log = tmp_path / "junk.jsonl"
    log.write_text("not json\nalso not json\n")
    q = subprocess.run(["python3", str(ROOT / "scripts" / "clean_window.py"), "--log", str(log), "--json"],
                       capture_output=True, text=True)
    assert q.returncode == 3, (q.returncode, q.stdout)
    assert json.loads(q.stdout)["verdict"] == "UNREADABLE"


def test_a_synthesizer_stream_is_not_counted_as_a_prompt_playback():
    """Item 416: `espeak-ng -w file.wav` opens its own audio stream (idle control 0 events, espeak 1), so a synthesized
    prompt played twice and every run merged into a session that could never measure a reply."""
    src = (ROOT / "scripts" / "play_watcher.py").read_text()
    assert '_SYNTHESIZER_APPS = {"espeak-ng", "espeak"' in src
    assert "ignoring synthesizer stream" in src
    drill = (ROOT / "scripts" / "human_reply_drill.sh").read_text()
    assert "PULSE_PROP_application.name=chatterbox-drill" in drill
