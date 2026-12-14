"""Item 445/446: wake-word routing, lock-in, compaction, fail-closed asks, and expected-vs-observed speaker."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import audible_exchange as ae
import voice_registry as vr


def test_wake_word_names_an_agent():
    names = ["alex", "jordan"]
    assert ae.wake_target("hey, alex what do you think", names) == "alex"
    assert ae.wake_target("Hey Jordan, tell me", names) == "jordan"
    assert ae.wake_target("jordan, tell me", names) == "jordan"


def test_bare_name_in_a_sentence_is_not_a_wake_word():
    names = ["alex", "jordan"]
    assert ae.wake_target("the kettle is ready", names) is None
    assert ae.wake_target("I told alex about it", names) is None
    assert ae.wake_target("Jordan is right", names) is None
    assert ae.wake_target("heyjordan", names) is None


def test_compaction_drops_oldest_turns_and_marks_it():
    history = [(f"agent{i}", "x" * 200) for i in range(40)]
    kept = ae.compact_history(history, budget=500)
    assert kept[0] == ae.MARKER
    assert kept[-1] == history[-1]
    assert ae.compact_history(history, budget=100000) == history


def test_context_carries_the_conversation_and_lets_the_agent_use_tools():
    ctx = ae.build_context([("prompt", "the kettle is on the counter and 30 is ready."),
                            ("jordan", "the kettle is on.")])
    assert "the kettle is on the counter" in ctx
    assert "jordan: the kettle is on." in ctx
    assert "$brave-search" in ctx
    assert "Reply now:" in ctx


def test_ask_agent_treats_an_error_payload_as_a_failure_not_dialogue(monkeypatch):
    payload = {"ok": False, "error": "ask timed out"}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(payload), ""))
    reply, err = ae.ask_agent("alex", "hi")
    assert reply is None and "error payload" in err


def test_ask_agent_rejects_a_nonzero_exit_and_bad_json(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "boom"))
    reply, err = ae.ask_agent("alex", "hi")
    assert reply is None and "exit 1" in err
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "not json", ""))
    reply, err = ae.ask_agent("alex", "hi")
    assert reply is None and "unparseable" in err


def test_ask_agent_reads_the_cli_text_field(monkeypatch):
    payload = {"ok": True, "from": "jordan", "text": "OK"}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(payload), ""))
    reply, err = ae.ask_agent("jordan", "hi")
    assert reply == "OK" and err is None


def test_ask_agent_rejects_a_mismatched_or_missing_sender(monkeypatch):
    payload = {"ok": True, "from": "jordan", "text": "OK"}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(payload), ""))
    reply, err = ae.ask_agent("alex", "hi")
    assert reply is None and "sender mismatch" in err
    payload = {"ok": True, "text": "OK"}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(payload), ""))
    reply, err = ae.ask_agent("alex", "hi")
    assert reply is None and "sender mismatch" in err


def test_ask_agent_requires_a_nonempty_string_reply(monkeypatch):
    payload = {"ok": True, "from": "alex", "text": ""}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(payload), ""))
    reply, err = ae.ask_agent("alex", "hi")
    assert reply is None and "non-empty string 'text'" in err
    payload = {"ok": True, "from": "alex", "text": 12345}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(payload), ""))
    reply, err = ae.ask_agent("alex", "hi")
    assert reply is None and "non-empty string 'text'" in err
    payload = {"ok": True, "from": "alex", "text": {"nested": "object"}}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(payload), ""))
    reply, err = ae.ask_agent("alex", "hi")
    assert reply is None and "non-empty string 'text'" in err


def test_render_line_fails_loudly_on_a_nonzero_speak_exit(monkeypatch, tmp_path):
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 3, '{"wav": "/tmp/x.wav"}', "boom"))
    with pytest.raises(SystemExit):
        ae.render_line("hi", tmp_path / "x.wav", voice="alex")


def test_voice_for_refuses_an_unregistered_agent():
    assert ae.voice_for("alex") == "alex"
    with pytest.raises(SystemExit):
        ae.voice_for("stranger")


def test_fresh_session_rows_only_returns_rows_after_the_mark(tmp_path):
    log = tmp_path / "watch.jsonl"
    old = {"reply": {"start_s": 1.0}, "capture": "/tmp/old.wav", "word_check": {"words": "old"}}
    new = {"reply": {"start_s": 1.0}, "capture": "/tmp/new.wav", "word_check": {"words": "new"}}
    log.write_text(json.dumps(old) + "\n")
    assert ae.fresh_session_rows(log, 1) == []
    log.write_text(json.dumps(old) + "\n" + json.dumps(new) + "\n")
    assert [r["word_check"]["words"] for r in ae.fresh_session_rows(log, 1)] == ["new"]


def test_decide_names_the_clear_best_speaker_and_rejects_unknown():
    assert vr.decide({"alex": 0.723, "jordan": 0.407})["speaker"] == "alex"
    assert vr.decide({"alex": 0.534, "jordan": 0.542})["speaker"] is None
    assert vr.decide({"alex": 0.700, "jordan": 0.680})["speaker"] is None


def test_wake_routes_addresses_registered_agents():
    reg = {"agents": {"alex": {"wake": ["hey alex", "alex"]}, "jordan": {"wake": ["hey jordan", "jordan"]}}}
    assert vr.wake_routes("hey alex, what do you think", reg) == "alex"
    assert vr.wake_routes("jordan, tell me", reg) == "jordan"
    assert vr.wake_routes("the kettle is ready", reg) is None


class _DummyProc:
    def terminate(self): pass
    def wait(self, timeout=None): return 0
    def kill(self): pass


def _run_loop(monkeypatch, rows_by_turn, diar_by_turn, replies=None, turns=1):
    """Run main() with every external effect mocked. Returns (rc, asked_targets, renders)."""
    ts = 987654321.0
    logdir = Path("/tmp") / f"audible-{int(ts)}"
    logdir.mkdir(exist_ok=True)
    log = logdir / "watch.jsonl"
    log.write_text("")
    asked: list[str] = []
    renders: list[tuple[str, str]] = []
    import itertools
    rows_it = itertools.cycle(rows_by_turn)
    diar_it = itertools.cycle(diar_by_turn)
    rep_it = itertools.cycle(replies or ["answer " * 3] * turns)

    monkeypatch.setattr(ae.time, "time", lambda: ts)
    monkeypatch.setattr(ae.time, "sleep", lambda *a: None)
    monkeypatch.setattr(ae.subprocess, "Popen", lambda *a, **k: _DummyProc())
    monkeypatch.setattr(ae, "fresh_session_rows", lambda log, mark: [next(rows_it)])
    monkeypatch.setattr(ae, "diarize_reply", lambda *a, **k: next(diar_it))
    monkeypatch.setattr(ae, "ask_agent", lambda target, text, **k: (asked.append(target) or (next(rep_it), None)))
    monkeypatch.setattr(ae, "render_line", lambda text, out, **k: (renders.append((text, k.get("voice"))), out)[1])
    monkeypatch.setattr(ae, "play_line", lambda *a, **k: None)
    rc = ae.main(["--first", "jordan", "--opening", "the kettle is on.", "--turns", str(turns)])
    return rc, asked, renders


def _row(words):
    return {"reply": {"start_s": 0.0, "duration_s": 1.0}, "capture": "/tmp/x.wav",
            "word_check": {"words": words}}


def test_loop_fails_nonzero_on_an_unreadable_capture(monkeypatch):
    def boom(*a, **k):
        raise OSError("cannot read capture")
    monkeypatch.setattr(ae, "fresh_session_rows", lambda log, mark: [_row("hello")])
    monkeypatch.setattr(ae, "diarize_reply", boom)
    monkeypatch.setattr(ae, "ask_agent", lambda *a, **k: ("fine", None))
    monkeypatch.setattr(ae, "render_line", lambda text, out, **k: out)
    monkeypatch.setattr(ae, "play_line", lambda *a, **k: None)
    monkeypatch.setattr(ae.time, "time", lambda: 987654322.0)
    monkeypatch.setattr(ae.time, "sleep", lambda *a: None)
    monkeypatch.setattr(ae.subprocess, "Popen", lambda *a, **k: _DummyProc())
    assert ae.main(["--first", "jordan", "--opening", "x", "--turns", "1"]) == 2


def test_loop_fails_nonzero_when_the_venv_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(ae, "HERE", tmp_path)
    assert ae.main(["--first", "jordan", "--opening", "x", "--turns", "1"]) == 2


def test_lock_in_stays_on_the_partner_without_a_wake_word(monkeypatch):
    rc, asked, _ = _run_loop(monkeypatch, [_row("the kettle is on the counter.")],
                             [{"speaker": "jordan", "score": 0.8, "margin": 0.3, "reason": "ok"}], turns=2)
    assert rc == 0 and asked == ["jordan", "jordan"]


def test_wake_word_switches_the_partner(monkeypatch):
    rc, asked, _ = _run_loop(monkeypatch, [_row("hey alex, what do you think?")],
                             [{"speaker": "jordan", "score": 0.8, "margin": 0.3, "reason": "ok"}], turns=2)
    assert rc == 0 and asked == ["jordan", "alex"]


def test_unknown_speaker_is_not_voiced_as_the_target(monkeypatch):
    rc, _, renders = _run_loop(monkeypatch, [_row("something unclear")],
                               [{"speaker": None, "score": 0.4, "margin": 0.05, "reason": "under min_score"}], turns=2)
    assert rc == 0
    # turn 2's incoming line (rendered first in turn 2) must use the unattributed voice, not jordan's
    assert renders[2][1] == ae.UNATTRIBUTED_VOICE


def test_mismatched_speaker_keeps_routing_and_voices_the_observed_agent(monkeypatch):
    rc, asked, renders = _run_loop(monkeypatch, [_row("the kettle is on.")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}], turns=2)
    assert rc == 0 and asked == ["jordan", "jordan"]     # routing stays on the expected partner
    assert renders[2][1] == "alex"                       # the heard line is voiced as the OBSERVED speaker


def test_render_line_fails_when_ffmpeg_fails(monkeypatch, tmp_path):
    wav = tmp_path / "a.wav"; wav.write_bytes(b"x")
    calls = {"n": 0}

    def fake_run(args, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return subprocess.CompletedProcess(args, 0, json.dumps({"ok": True, "wav": str(wav)}), "")
        raise subprocess.CalledProcessError(1, args)
    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(subprocess.CalledProcessError):
        ae.render_line("hi", tmp_path / "out.wav", voice="alex")


def test_render_line_rejects_a_not_ok_receipt(monkeypatch, tmp_path):
    wav = tmp_path / "a.wav"; wav.write_bytes(b"x")
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps({"ok": False, "wav": str(wav)}), ""))
    with pytest.raises(SystemExit):
        ae.render_line("hi", tmp_path / "out.wav", voice="alex")


def test_named_observed_speaker_without_a_voice_mapping_fails_loudly(monkeypatch):
    with pytest.raises(SystemExit):
        _run_loop(monkeypatch, [_row("the kettle is on.")],
                  [{"speaker": "sam", "score": 0.9, "margin": 0.4, "reason": "ok"}], turns=2)
