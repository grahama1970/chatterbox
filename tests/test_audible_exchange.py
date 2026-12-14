"""Item 445/446: wake-word routing, lock-in, compaction, fail-closed asks, and expected-vs-observed speaker."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import audible_exchange as ae
import voice_registry as vr
import persona_graph as pg
import persona_memory as pm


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


def _run_loop(monkeypatch, rows_by_turn, diar_by_turn, replies=None, turns=1, first="jordan", extra=None):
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
    monkeypatch.setattr(pg, "recall_with_edges", lambda *a, **k: [])
    monkeypatch.setattr(pm, "store_persona_story", lambda *a, **k: {"stored": True, "record_id": "pm-test"})
    import conversation_graph as cg
    monkeypatch.setattr(cg, "graph_conversation", lambda **k: {"created": [], "edges": []})
    rc = ae.main(["--first", first, "--opening", "the kettle is on.", "--turns", str(turns), *(extra or [])])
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


def test_context_tells_the_agent_about_chatterbox_emotion_tags_and_the_arc():
    ctx = ae.build_context([("prompt", "the kettle is on.")])
    assert "chatterbox-speak" in ctx and "[chuckle]" in ctx and "emotion-tags-and-pauses.md" in ctx
    assert "arc" in ctx


def test_reply_text_handover_is_detected_by_wake_target():
    # The loop routes the next turn from the agent's written reply when ASR garbles "hey alex" -> "Hey, Ellen.".
    assert ae.wake_target("hey alex, [chuckle] shall we pour the tea?", ["alex", "jordan"]) == "alex"
    assert ae.wake_target("Hey, Ellen.", ["alex", "jordan"]) is None
    ctx = ae.build_context([("prompt", "hi")], memories=[])
    assert "Include ONE fitting tag" in ctx


def test_delivery_claim_needs_trusted_current_observation_matching_expected_values():
    """v1 boolean proof and non-matching citation keys/record hashes are refused; need a fresh
    spyke.display_observation.v2 inline_display matching every independently expected value incl. citation_keys and
    record_hashes from pam-expected.rev1.json."""
    import time
    claim = "I've included the evidence case and relevant sources here for you to review."
    exp = {"message_id": "m1", "engagement_id": "e1", "thread_id": "t1", "revision": "rev3",
           "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "snapshot_manifest_digest": "abc123", "snapshot_id": "sc_1",
           "citation_keys": ["ctrl__AC-6(2)", "ctrl__AC-6"], "record_hashes": {"ctrl__AC-6(2)": "b445", "ctrl__AC-6": "e04f"}}
    obs = {"schema": "spyke.display_observation.v2", "observation_kind": "inline_display",
           "case_visible": True, "citations_visible": True,
           "citation_keys": ["ctrl__AC-6(2)", "ctrl__AC-6"], "record_hashes": {"ctrl__AC-6(2)": "b445", "ctrl__AC-6": "e04f"},
           "observed_at": time.time(), **{k: exp[k] for k in ("message_id", "engagement_id", "thread_id", "revision", "case_sha256", "snapshot_manifest_digest", "snapshot_id")}}
    v1 = {"schema": "spyke.display_confirmation.v1", "evidence_rev": "rev3", "message_id": "m1",
          "case_visible": True, "citations_visible": True}
    assert ae.check_delivery_claim("The plan's assignment is unknown.", None, exp) is None
    assert ae.check_delivery_claim(claim, obs, exp) is None
    assert ae.check_delivery_claim(claim, v1, exp)
    assert ae.check_delivery_claim(claim, None, exp)
    assert ae.check_delivery_claim(claim, {**obs, "citations_visible": False}, exp)
    assert ae.check_delivery_claim(claim, {**obs, "citation_keys": ["ctrl__UNRELATED"]}, exp)
    assert ae.check_delivery_claim(claim, {**obs, "citation_keys": []}, exp)
    assert ae.check_delivery_claim(claim, {**obs, "record_hashes": {"ctrl__AC-6(2)": "deadbeef"}}, exp)
    assert ae.check_delivery_claim(claim, {**obs, "record_hashes": {}}, exp)
    assert ae.check_delivery_claim(claim, {**obs, "observed_at": time.time() - 5000}, exp)
    assert ae.check_delivery_claim(claim, obs, {**exp, "citation_keys": []})
    assert ae.check_delivery_claim(claim, obs, {**exp, "record_hashes": {}})
    for k in ("message_id", "engagement_id", "thread_id", "revision", "case_sha256", "snapshot_manifest_digest", "snapshot_id"):
        assert ae.check_delivery_claim(claim, {**obs, k: "wrong"}, exp)
        assert ae.check_delivery_claim(claim, obs, {**exp, k: ""})
    assert ae.check_delivery_claim("The evidence case is visible in this chat.", None, exp)
    assert ae.check_delivery_claim("The evidence case is visible in this chat.", obs, exp) is None


def test_delivery_confirmation_from_sparta_without_observation_fails_closed(monkeypatch):
    """461: inside the loop, sparta's delivery confirmation with no trusted inline-display observation is refused
    before render/play (rc=2, nothing rendered)."""
    claim = "I've included the evidence case and relevant sources here for you to review."
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[claim], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta"])
    assert rc == 2 and renders == []


def test_voice_map_override_lets_a_session_use_another_voice():
    m = ae.parse_voice_map("sparta=january")
    assert m["sparta"] == "january" and m["alex"] == "alex"
    assert ae.voice_for("sparta", m) == "january"
    with pytest.raises(SystemExit):
        ae.parse_voice_map("sparta")


def test_deterministic_delivery_confirmation_exists_only_after_verification():
    import time
    exp = {"message_id": "m1", "engagement_id": "e1", "thread_id": "t1", "revision": "rev3",
           "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "snapshot_manifest_digest": "abc123", "snapshot_id": "sc_1",
           "citation_keys": ["ctrl__AC-6(2)"], "record_hashes": {"ctrl__AC-6(2)": "b445"}}
    obs = {"schema": "spyke.display_observation.v2", "observation_kind": "inline_display",
           "case_visible": True, "citations_visible": True, "citation_keys": ["ctrl__AC-6(2)"],
           "record_hashes": {"ctrl__AC-6(2)": "b445"}, "observed_at": time.time(),
           **{k: exp[k] for k in ("message_id", "engagement_id", "thread_id", "revision", "case_sha256", "snapshot_manifest_digest", "snapshot_id")}}
    assert ae.delivery_confirmation(obs, exp) == ae.DELIVERY_CONFIRM_SENTENCE
    assert ae.delivery_confirmation(None, exp) is None
    assert ae.delivery_confirmation({**obs, "revision": "rev2"}, exp) is None
    assert ae.delivery_confirmation({**obs, "citation_keys": ["ctrl__UNRELATED"]}, exp) is None
    assert ae.delivery_confirmation({**obs, "observed_at": time.time() - 5000}, exp) is None


def test_delivery_confirmation_from_sparta_with_matching_bound_observation_is_allowed(monkeypatch, tmp_path):
    """461 positive loop check: with a fresh observation AND expected bindings wired (incl. citation_keys and
    record_hashes), the loop lets sparta's delivery confirmation through and renders it."""
    import json, time
    exp = {"schema_note": "pam-expected.v1", "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "snapshot_id": "sc_1",
           "snapshot_manifest_digest": "abc123", "citation_keys": ["ctrl__AC-6(2)"],
           "record_hashes": {"ctrl__AC-6(2)": "b445"}}
    obs = {"schema": "spyke.display_observation.v2", "observation_kind": "inline_display",
           "case_visible": True, "citations_visible": True, "citation_keys": ["ctrl__AC-6(2)"],
           "record_hashes": {"ctrl__AC-6(2)": "b445"}, "observed_at": 987654321.0,
           "message_id": "m1", "engagement_id": "e1", "thread_id": "t1", "revision": "rev3",
           "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "snapshot_manifest_digest": "abc123", "snapshot_id": "sc_1"}
    bf = tmp_path / "bindings.json"; bf.write_text(json.dumps(exp))
    of = tmp_path / "obs.json"; of.write_text(json.dumps(obs))
    claim = "I've included the evidence case and relevant sources here for you to review."
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[claim], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta", "--display-proof", str(of),
                                          "--expected-bindings", str(bf), "--expected-message-id", "m1",
                                          "--spyke-engagement-id", "e1", "--spyke-thread-id", "t1",
                                          "--evidence-rev", "rev3"])
    assert rc == 0 and any(claim in text for text, _ in renders)


def test_sparta_url_narration_without_companion_is_refused_before_synthesis(monkeypatch):
    """sparta seq 211: a URL line that is not a DELIVERY_CONFIRM_RE match no longer bypasses the gate; it is
    refused before render_line/play (rc=2, nothing rendered)."""
    url_line = "The NIST catalog is at https://csrc.nist.gov/projects/cprt/catalog for the AC-6(2) record."
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[url_line], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta"])
    assert rc == 2 and renders == []


def test_sparta_case_narration_without_companion_is_refused_before_synthesis(monkeypatch):
    narration = "AC-6(2) requires a non-privileged account for nonsecurity functions and the evidence case is open."
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[narration], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta"])
    assert rc == 2 and renders == []


def _valid_observation_and_bindings(tmp_path):
    import json
    exp = {"schema_note": "pam-expected.v1", "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "snapshot_id": "sc_1",
           "snapshot_manifest_digest": "abc123", "citation_keys": ["ctrl__AC-6(2)"],
           "record_hashes": {"ctrl__AC-6(2)": "b445"}}
    obs = {"schema": "spyke.display_observation.v2", "observation_kind": "inline_display",
           "case_visible": True, "citations_visible": True, "citation_keys": ["ctrl__AC-6(2)"],
           "record_hashes": {"ctrl__AC-6(2)": "b445"}, "observed_at": 987654321.0,
           "message_id": "m1", "engagement_id": "e1", "thread_id": "t1", "revision": "rev3",
           "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "snapshot_manifest_digest": "abc123", "snapshot_id": "sc_1"}
    bf = tmp_path / "bindings.json"; bf.write_text(json.dumps(exp))
    of = tmp_path / "obs.json"; of.write_text(json.dumps(obs))
    return exp, obs, bf, of


def test_sparta_typed_companion_linked_to_validated_visual_case_is_allowed(monkeypatch, tmp_path):
    import json
    exp, obs, bf, of = _valid_observation_and_bindings(tmp_path)
    comp_text = "The account label alone cannot decide it; the plan's assignment and the task are still needed."
    cf = tmp_path / "companion.json"
    cf.write_text(json.dumps({"schema": "sparta.spoken_companion.v1", "text": comp_text,
                              "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "revision": "rev3"}))
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[comp_text], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta", "--display-proof", str(of),
                                          "--expected-bindings", str(bf), "--expected-message-id", "m1",
                                          "--spyke-engagement-id", "e1", "--spyke-thread-id", "t1",
                                          "--evidence-rev", "rev3", "--sparta-companion", str(cf)])
    assert rc == 0 and any(comp_text in text for text, _ in renders)


def test_sparta_bound_companion_short_answer_pending_display_is_allowed(monkeypatch, tmp_path):
    """sparta seq 231: a companion BOUND to the expected case/revision may speak a short answer while the display
    observation is pending (no proof); pending status is preserved (no delivery is announced)."""
    import json
    comp_text = "The account label alone cannot decide it; the plan's assignment and the task are still needed."
    cf = tmp_path / "companion.json"
    cf.write_text(json.dumps({"schema": "sparta.spoken_companion.v1", "text": comp_text,
                              "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "revision": "rev3"}))
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[comp_text], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta", "--evidence-rev", "rev3",
                                          "--expected-case-sha256", "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "--sparta-companion", str(cf)])
    assert rc == 0 and any(comp_text in text for text, _ in renders)


def test_sparta_substantive_answer_without_companion_is_refused(monkeypatch):
    """sparta seq 231: every substantive Sparta answer needs a bound typed spoken companion; the reproduced
    counterexample no longer passes with companion/proof/expected all None."""
    line = "The answer depends on the assigned permissions."
    assert ae.check_sparta_speech(line, None, None, None)
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[line], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta"])
    assert rc == 2 and renders == []


def test_sparta_companion_mismatched_case_or_revision_is_refused(monkeypatch, tmp_path):
    import json
    line = "The account label alone cannot decide it; the plan's assignment is still needed."
    for comp in ({"schema": "sparta.spoken_companion.v1", "text": line, "case_sha256": "deadbeef", "revision": "rev3"},
                 {"schema": "sparta.spoken_companion.v1", "text": line, "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "revision": "rev2"}):
        cf = tmp_path / "companion.json"; cf.write_text(json.dumps(comp))
        rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                       [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                       replies=[line], turns=1, first="sparta",
                                       extra=["--names", "alex,jordan,sparta", "--evidence-rev", "rev3",
                                              "--expected-case-sha256", "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "--sparta-companion", str(cf)])
        assert rc == 2 and renders == []


def test_sparta_exact_confirmation_needs_current_display_even_with_bound_companion(monkeypatch, tmp_path):
    """Exact confirmation only after current display; bound companion + pending display is not enough."""
    import json
    claim = ae.DELIVERY_CONFIRM_SENTENCE
    cf = tmp_path / "companion.json"
    cf.write_text(json.dumps({"schema": "sparta.spoken_companion.v1", "text": claim,
                              "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "revision": "rev3"}))
    exp = {"case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "revision": "rev3"}
    assert ae.check_sparta_speech(claim, json.loads(cf.read_text()), None, exp)
    assert ae.check_sparta_speech(claim, None, None, exp)


def test_other_speaker_url_narration_is_not_gated(monkeypatch):
    line = "The NIST catalog is at https://csrc.nist.gov/projects/cprt/catalog for the AC-6(2) record."
    rc, asked, renders = _run_loop(monkeypatch, [_row("the kettle is on.")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[line], turns=1, first="alex",
                                   extra=["--names", "alex,jordan,sparta"])
    assert rc == 0 and any(line in text for text, _ in renders)


def test_sparta_url_refused_even_with_valid_proof_and_companion(monkeypatch, tmp_path):
    """sparta seq 214: URL/case narration is prohibited unconditionally, even with a matching companion and a valid
    display proof; it is refused before synthesis and before companion checks."""
    import json
    exp, obs, bf, of = _valid_observation_and_bindings(tmp_path)
    url_line = "See https://csrc.nist.gov/projects/cprt/catalog for the requirement."
    cf = tmp_path / "companion.json"
    cf.write_text(json.dumps({"schema": "sparta.spoken_companion.v1", "text": url_line,
                              "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "revision": "rev3"}))
    assert ae.check_sparta_speech(url_line, json.loads(cf.read_text()), obs, {**exp, "revision": "rev3"}) == "sparta URL/case narration is prohibited before synthesis"
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[url_line], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta", "--display-proof", str(of),
                                          "--expected-bindings", str(bf), "--expected-message-id", "m1",
                                          "--spyke-engagement-id", "e1", "--spyke-thread-id", "t1",
                                          "--evidence-rev", "rev3", "--sparta-companion", str(cf)])
    assert rc == 2 and renders == []


def test_sparta_long_nonmatching_speech_is_refused_before_synthesis(monkeypatch):
    """sparta seq 214: ordinary nonmatching speech no longer returns immediately; every sparta answer must be
    bounded concise text."""
    long_line = "The kettle is on and the tea is brewing while we wait for the morning to settle. " * 4
    assert len(long_line) > ae.SPOKEN_COMPANION_MAX_CHARS
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[long_line], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta"])
    assert rc == 2 and renders == []


def test_sparta_concise_natural_answer_pending_display_still_speaks(monkeypatch, tmp_path):
    """sparta seq 231: a concise natural answer still speaks while display proof is pending WHEN its typed spoken
    companion is bound to the expected case/revision (short answer before display when bound)."""
    import json
    line = "The account label alone cannot decide it; the plan's assignment and the task are still needed."
    cf = tmp_path / "companion.json"
    cf.write_text(json.dumps({"schema": "sparta.spoken_companion.v1", "text": line,
                              "case_sha256": "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "revision": "rev3"}))
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[line], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta", "--evidence-rev", "rev3",
                                          "--expected-case-sha256", "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590", "--sparta-companion", str(cf)])
    assert rc == 0 and any(line in text for text, _ in renders)


def test_sparta_seq215_counterexamples_are_refused_by_both_checks():
    """sparta seq 215: with proof/expected/companion all None, both checks in sequence must refuse bare-domain URL,
    attached-documents announcement and citations-in-chat announcement."""
    for line in ("See example.org/review",
                 "I attached the supporting documents below.",
                 "You can see the citations in this chat now."):
        refused = ae.check_delivery_claim(line, None, None) or ae.check_sparta_speech(line, None, None, None)
        assert refused, line


def test_sparta_delivery_announcements_refused_before_synthesis(monkeypatch):
    for line in ("I attached the supporting documents below.",
                 "You can see the citations in this chat now."):
        rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                       [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                       replies=[line], turns=1, first="sparta",
                                       extra=["--names", "alex,jordan,sparta"])
        assert rc == 2 and renders == []


def test_sparta_bare_domain_url_refused_before_synthesis(monkeypatch):
    line = "See example.org/review"
    rc, asked, renders = _run_loop(monkeypatch, [_row("hey sparta, go on")],
                                   [{"speaker": "alex", "score": 0.8, "margin": 0.3, "reason": "ok"}],
                                   replies=[line], turns=1, first="sparta",
                                   extra=["--names", "alex,jordan,sparta"])
    assert rc == 2 and renders == []


def test_sparta_negated_factual_answer_with_delivery_words_is_not_a_claim():
    assert ae.looks_like_delivery_claim("The evidence case is not visible yet.") is False
    assert ae.looks_like_delivery_claim("The plan's assignment is unknown.") is False
    assert ae.looks_like_delivery_claim("I attached the supporting documents below.") is True
    assert ae.looks_like_delivery_claim("You can see the citations in this chat now.") is True


def test_sparta_seq233_malformed_digest_and_blank_revision_are_refused():
    """sparta seq 233: case_sha256 must be a lowercase 64-hex digest and revision non-blank at the typed boundary
    (companion, expected bindings, and the confirmation proof gate)."""
    good = "9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590"
    line = "The account label alone cannot decide it; the plan's assignment is still needed."
    comp = {"schema": "sparta.spoken_companion.v1", "text": line, "case_sha256": good, "revision": "rev3"}
    exp = {"case_sha256": good, "revision": "rev3"}
    # both expected and companion case_sha256='x' previously returned None
    assert ae.check_sparta_speech(line, {**comp, "case_sha256": "x"}, None, {**exp, "case_sha256": "x"})
    assert ae.check_sparta_speech(line, comp, None, {**exp, "case_sha256": "x"})
    assert ae.check_sparta_speech(line, {**comp, "case_sha256": good.upper()}, None, exp)
    assert ae.check_sparta_speech(line, {**comp, "revision": "   "}, None, exp)
    assert ae.check_sparta_speech(line, comp, None, {**exp, "revision": " "})
    # confirmation gate has the same shape constraints
    claim = ae.DELIVERY_CONFIRM_SENTENCE
    obs = {"schema": "spyke.display_observation.v2", "observation_kind": "inline_display",
           "case_visible": True, "citations_visible": True, "citation_keys": ["ctrl__AC-6(2)"],
           "record_hashes": {"ctrl__AC-6(2)": "b445"}, "observed_at": 987654321.0,
           "message_id": "m1", "engagement_id": "e1", "thread_id": "t1", "revision": "rev3",
           "case_sha256": good, "snapshot_manifest_digest": "abc123", "snapshot_id": "sc_1"}
    exp_full = {**exp, "message_id": "m1", "engagement_id": "e1", "thread_id": "t1",
                "citation_keys": ["ctrl__AC-6(2)"], "record_hashes": {"ctrl__AC-6(2)": "b445"},
                "snapshot_manifest_digest": "abc123", "snapshot_id": "sc_1"}
    assert ae.check_delivery_claim(claim, {**obs, "case_sha256": "x"}, {**exp_full, "case_sha256": "x"})
    assert ae.check_delivery_claim(claim, {**obs, "case_sha256": good.upper()}, exp_full)
    assert ae.check_delivery_claim(claim, {**obs, "revision": "   "}, exp_full)
    assert ae.check_delivery_claim(claim, obs, {**exp_full, "revision": ""})
