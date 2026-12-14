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


def _run_daemon(monkeypatch, windows_rows, answers):
    """Run serve() over mocked windows. windows_rows: list of listen_file results per window."""
    import itertools
    import voice_registry as vr
    import audible_exchange as ax
    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {"alex": {}, "jordan": {}}})
    monkeypatch.setattr(ul, "record", lambda src, sec, out: out)
    rows_it = itertools.cycle(windows_rows)
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: next(rows_it))
    asked: list[str] = []
    ans_it = itertools.cycle(answers)
    monkeypatch.setattr(ax, "ask_agent", lambda t, text, **k: (asked.append(t) or (next(ans_it), None)))
    monkeypatch.setattr(ax, "build_context", lambda *a, **k: "ctx")
    rendered: list[tuple[str, str]] = []
    monkeypatch.setattr(ax, "render_line", lambda text, out, **k: (rendered.append((text, k.get("voice"))), out)[1])
    monkeypatch.setattr(ax, "play_line", lambda *a, **k: None)
    stats = ul.serve(seconds=1, max_windows=len(windows_rows))
    return stats, asked, rendered


def _heard(words, speaker="alex", addressed_to=None):
    return [{"start_s": 0.0, "end_s": 1.0, "speaker": speaker, "score": 0.8, "verdict": "SPEECH",
             "words": words, "addressed_to": addressed_to}]


def test_daemon_lock_in_keeps_partner_and_switch_by_wake_word(monkeypatch):
    import voice_registry as vr
    w1 = _heard("hey jordan, what do you think?", addressed_to=vr.wake_routes("hey jordan, what do you think?", {"agents": {"jordan": {"wake": ["jordan"]}}}))
    w2 = _heard("and what about the kettle?")
    w3 = _heard("hey alex, your turn", addressed_to="alex")
    stats, asked, rendered = _run_daemon(monkeypatch, [w1, w2, w3], ["first answer here", "second answer here", "third answer here"])
    # w1 wake->jordan, w2 no wake->stays jordan, w3 wake->alex
    assert asked == ["jordan", "jordan", "alex"], asked
    assert stats["answered"] == 3 and stats["windows"] == 3
    assert rendered[0][1] == "jordan" and rendered[2][1] == "alex"


def test_daemon_skips_a_duplicate_utterance(monkeypatch):
    w1 = _heard("hey jordan, what do you think?", addressed_to="jordan")
    w2 = _heard("Hey Jordan, what do you think?")
    stats, asked, _ = _run_daemon(monkeypatch, [w1, w2], ["answer one", "answer two"])
    assert asked == ["jordan"]
    assert stats["skipped_duplicate"] == 1


def test_daemon_skips_echo_of_its_own_answer(monkeypatch):
    w1 = _heard("hey jordan, what do you think?", addressed_to="jordan")
    # window 2 is the room mic hearing our own spoken answer (a fragment of it)
    w2 = _heard("hey alex kettle is on the counter")
    stats, asked, _ = _run_daemon(monkeypatch, [w1, w2], ["Hey Alex, kettle is on the counter and 30 is ready."])
    assert asked == ["jordan"]
    assert stats["skipped_echo"] == 1


def test_daemon_without_a_wake_word_waits_for_one(monkeypatch):
    w1 = _heard("the kettle is on the counter.")
    stats, asked, _ = _run_daemon(monkeypatch, [w1], ["unused"])
    assert asked == [] and stats["heard"] == 1


def test_daemon_collapses_overlapping_segments_of_one_utterance(monkeypatch):
    # the live 2026-12-14 window: two overlapping rows for the same spoken line
    w1 = [
        {"start_s": 0.0, "end_s": 1.5, "speaker": None, "score": 0.558, "verdict": "SPEECH",
         "words": "Hey Jordan.", "addressed_to": "jordan"},
        {"start_s": 0.75, "end_s": 3.0, "speaker": "alex", "score": 0.675, "verdict": "SPEECH",
         "words": "Hey Jordan, what do you think about the kettle?", "addressed_to": "jordan"},
    ]
    stats, asked, _ = _run_daemon(monkeypatch, [w1], ["one answer only"])
    assert asked == ["jordan"], asked
    assert stats["answered"] == 1


def test_collapse_overlapping_keeps_the_fuller_sentence():
    rows = [
        {"start_s": 0.0, "end_s": 1.5, "words": "hey jordan", "speaker": None},
        {"start_s": 0.75, "end_s": 3.0, "words": "hey jordan what do you think about the kettle", "speaker": "alex"},
    ]
    out = ul.collapse_overlapping(rows)
    assert len(out) == 1 and out[0]["speaker"] == "alex"


def test_collapse_overlapping_keeps_distinct_utterances_that_merely_overlap():
    rows = [
        {"start_s": 0.0, "end_s": 2.0, "words": "turn off the lights", "speaker": "alex"},
        {"start_s": 1.5, "end_s": 3.5, "words": "what time is it now", "speaker": "jordan"},
    ]
    out = ul.collapse_overlapping(rows)
    assert len(out) == 2


def test_daemon_removes_its_window_wav(monkeypatch):
    import voice_registry as vr
    import audible_exchange as ax
    from pathlib import Path
    created = []

    def fake_record(src, sec, out):
        Path(out).write_bytes(b"audio" * 100)
        created.append(Path(out))
        return out

    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {"alex": {}, "jordan": {}}})
    monkeypatch.setattr(ul, "record", fake_record)
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: [])
    ul.serve(seconds=1, max_windows=2)
    assert created and not any(p.exists() for p in created)


def test_text_only_reply_is_not_echo_suppressed(monkeypatch):
    w1 = _heard("hey jordan, what should I do?", addressed_to="jordan")
    w2 = _heard("pour now")
    # serve with speak_replies=False: "pour now" is a fragment of the text-only answer but was never played
    import itertools
    import voice_registry as vr
    import audible_exchange as ax
    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {"alex": {}, "jordan": {}}})
    monkeypatch.setattr(ul, "record", lambda src, sec, out: out)
    rows_it = itertools.cycle([w1, w2])
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: next(rows_it))
    asked = []
    ans_it = itertools.cycle(["please pour now", "ok pouring"])
    monkeypatch.setattr(ax, "ask_agent", lambda t, text, **k: (asked.append(t) or (next(ans_it), None)))
    monkeypatch.setattr(ax, "build_context", lambda *a, **k: "ctx")
    stats = ul.serve(seconds=1, max_windows=2, speak_replies=False)
    # w2 "pour now" is answered by the locked partner (not skipped as an echo of the unplayed text answer)
    assert asked == ["jordan", "jordan"], asked
    assert stats["skipped_echo"] == 0


def _serve_capture_turns(monkeypatch, rows, human="", session_id="s-human"):
    """Run serve() over one mocked window and capture appended conversation turns via audible_memory."""
    import voice_registry as vr
    import audible_exchange as ax
    import audible_memory as am
    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {"alex": {}, "jordan": {}}})
    monkeypatch.setattr(ul, "record", lambda src, sec, out: out)
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: rows)
    monkeypatch.setattr(ax, "ask_agent", lambda t, text, **k: ("The answer is conditional.", None))
    monkeypatch.setattr(ax, "build_context", lambda *a, **k: "ctx")
    monkeypatch.setattr(ax, "render_line", lambda text, out, **k: out)
    monkeypatch.setattr(ax, "play_line", lambda *a, **k: None)
    turns = []
    monkeypatch.setattr(am, "read_turns", lambda sid, *a, **k: {"turns": []})
    monkeypatch.setattr(am, "append_turn", lambda sid, speaker, text, **k: (turns.append((speaker, text)) or {"ok": True}))
    stats = ul.serve(seconds=1, max_windows=1, session_id=session_id, human=human)
    return stats, turns


def test_daemon_attributes_unregistered_human_voice_to_named_human(monkeypatch):
    """Item 458: an unregistered voice in the room (diarization speaker None) is attributed to the named human
    speaker, and the addressed agent still answers."""
    rows = _heard("hey alex, what about the plan?", speaker=None, addressed_to="alex")
    stats, turns = _serve_capture_turns(monkeypatch, rows, human="graham")
    assert stats["answered"] == 1
    assert turns[0] == ("graham", "hey alex, what about the plan?"), turns
    assert turns[1][0] == "alex"


def test_daemon_keeps_unknown_speaker_without_named_human(monkeypatch):
    rows = _heard("hey alex, what about the plan?", speaker=None, addressed_to="alex")
    stats, turns = _serve_capture_turns(monkeypatch, rows)
    assert turns[0][0] == "unknown", turns


def test_daemon_registered_agent_speaker_is_not_relabelled_as_human(monkeypatch):
    rows = _heard("hey alex, check the kettle.", speaker="alex", addressed_to="alex")
    stats, turns = _serve_capture_turns(monkeypatch, rows, human="graham")
    assert turns[0][0] == "alex", turns
