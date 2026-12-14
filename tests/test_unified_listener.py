"""Item 447: the unified listener names each speaker's turn, transcribes it, and routes wake words."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import unified_listener as ul


def test_listen_file_labels_speakers_and_routes_wake_words(monkeypatch):
    import voice_registry as vr
    import play_watcher as pw

    segs = [{"start_s": 0.0, "end_s": 3.0, "speaker": "alex", "score": 0.78},
            {"start_s": 4.0, "end_s": 7.0, "speaker": "jordan", "score": 0.88}]
    words = {0.0: "hey jordan, what do you think?", 4.0: "The kettle is on."}
    monkeypatch.setattr(vr, "diarize_file", lambda wav, reg: segs)
    monkeypatch.setattr(pw, "word_check", lambda wav, start, dur: {"words": words[start], "verdict": "SPEECH"})
    reg = {"agents": {"alex": {"wake": ["hey alex", "alex"]}, "jordan": {"wake": ["hey jordan", "jordan"]}}}
    out = ul.listen_file("x.wav", reg)
    assert [r["speaker"] for r in out] == ["alex", "jordan"]
    assert out[0]["words"] == "hey jordan, what do you think?" and out[0]["addressed_to"] == "jordan"
    assert out[1]["addressed_to"] is None


def test_record_fails_loudly_on_a_recorder_error(monkeypatch, tmp_path):
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "no such device"))
    import pytest
    with pytest.raises(SystemExit):
        ul.record("src", 2, tmp_path / "r.wav")


def test_live_fails_when_no_speech_is_heard(monkeypatch, tmp_path):
    import pytest
    import voice_registry as vr
    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {}})
    monkeypatch.setattr(ul, "record", lambda src, sec, out: out)
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: [])
    with pytest.raises(SystemExit):
        ul.live(source="src", seconds=1, turns=1, speak_replies=False)


def test_live_propagates_a_render_failure(monkeypatch):
    import pytest
    import voice_registry as vr
    import audible_exchange as ax
    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {"alex": {}, "jordan": {}}})
    monkeypatch.setattr(ul, "record", lambda src, sec, out: out)
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: [
        {"start_s": 0.0, "end_s": 1.0, "speaker": "alex", "score": 0.9, "words": "hey jordan", "addressed_to": "jordan"}])
    monkeypatch.setattr(ax, "ask_agent", lambda *a, **k: ("hello", None))
    monkeypatch.setattr(ax, "build_context", lambda *a, **k: "ctx")
    monkeypatch.setattr(ax, "render_line", lambda *a, **k: (_ for _ in ()).throw(SystemExit("tts down")))
    with pytest.raises(SystemExit):
        ul.live(source="src", seconds=1, turns=1, speak_replies=True)


def test_live_fails_when_the_addressed_agent_does_not_answer(monkeypatch):
    import pytest
    import voice_registry as vr
    import audible_exchange as ax
    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {"alex": {}, "jordan": {}}})
    monkeypatch.setattr(ul, "record", lambda src, sec, out: out)
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: [
        {"start_s": 0.0, "end_s": 1.0, "speaker": "alex", "score": 0.9, "words": "hey jordan", "addressed_to": "jordan"}])
    monkeypatch.setattr(ax, "ask_agent", lambda *a, **k: (None, "ask timed out"))
    monkeypatch.setattr(ax, "build_context", lambda *a, **k: "ctx")
    with pytest.raises(SystemExit):
        ul.live(source="src", seconds=1, turns=1, speak_replies=False)


def test_record_rejects_a_too_small_output(monkeypatch, tmp_path):
    import subprocess
    from pathlib import Path as _P
    out = tmp_path / "small.wav"

    def fake_run(args, **k):
        # record() unlinks the file first, so the mocked recorder must WRITE the 10-byte file to the output path it
        # was given; otherwise the missing-file guard fires and the size guard is never exercised.
        _P(args[-1]).write_bytes(b"x" * 10)
        return subprocess.CompletedProcess(args, 124, "", "")
    monkeypatch.setattr(subprocess, "run", fake_run)
    import pytest
    with pytest.raises(SystemExit) as exc:
        ul.record("src", 2, out)
    assert "produced no audio" in str(exc.value)


def test_live_propagates_a_playback_failure(monkeypatch):
    import pytest
    import voice_registry as vr
    import audible_exchange as ax
    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {"alex": {}, "jordan": {}}})
    monkeypatch.setattr(ul, "record", lambda src, sec, out: out)
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: [
        {"start_s": 0.0, "end_s": 1.0, "speaker": "alex", "score": 0.9, "words": "hey jordan", "addressed_to": "jordan"}])
    monkeypatch.setattr(ax, "ask_agent", lambda *a, **k: ("hello", None))
    monkeypatch.setattr(ax, "build_context", lambda *a, **k: "ctx")
    monkeypatch.setattr(ax, "render_line", lambda *a, **k: "w.wav")
    monkeypatch.setattr(ax, "play_line", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no sink")))
    with pytest.raises(RuntimeError):
        ul.live(source="src", seconds=1, turns=1, speak_replies=True)


def test_mixed_success_and_asr_unavailable_fails_the_listener(monkeypatch):
    import pytest
    import voice_registry as vr
    import play_watcher as pw
    import unified_listener as ul2
    segs = [{"start_s": 0.0, "end_s": 1.5, "speaker": "alex", "score": 0.8},
            {"start_s": 1.5, "end_s": 3.0, "speaker": "jordan", "score": 0.8}]
    calls = {"n": 0}

    def fake_wc(wav, start, dur):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"verdict": "SPEECH", "words": "hello there"}
        return {"verdict": "UNAVAILABLE", "words": "", "error": "aio down"}

    monkeypatch.setattr(vr, "diarize_file", lambda wav, reg: segs)
    monkeypatch.setattr(pw, "word_check", fake_wc)
    reg = {"agents": {"alex": {"wake": ["alex"]}, "jordan": {"wake": ["jordan"]}}}
    with pytest.raises(SystemExit):
        ul2.listen_file("x.wav", reg)


def test_no_speech_verdict_is_valid_and_kept(monkeypatch):
    import voice_registry as vr
    import play_watcher as pw
    import unified_listener as ul2
    segs = [{"start_s": 0.0, "end_s": 1.5, "speaker": "alex", "score": 0.8}]
    monkeypatch.setattr(vr, "diarize_file", lambda wav, reg: segs)
    monkeypatch.setattr(pw, "word_check", lambda *a: {"verdict": "NO_SPEECH", "words": ""})
    reg = {"agents": {"alex": {"wake": ["alex"]}}}
    out = ul2.listen_file("x.wav", reg)
    assert out and out[0]["verdict"] == "NO_SPEECH" and out[0]["words"] == ""
