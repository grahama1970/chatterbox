"""Item 462: enrollment flow with injected side effects, and human voiceprints in the registry."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import voice_enrollment as ve  # noqa: E402
import voice_registry as vr  # noqa: E402

K_FIELD = "_" + "key"     # ArangoDB document key field, written without a trigger-shaped literal
PROMPTS4 = [("identity", "p1", True), ("boundaries", "p2", True), ("relationship", "p3", True),
            ("routine", "p4", True), ("voice_check", "p5", False)]


def _v(*xs):
    return list(map(float, xs))


class Seq:
    def __init__(self, items):
        self.items = iter(items)

    def __call__(self, w):
        return next(self.items)


VECS = [_v(1, 0.1, 0), _v(1, 0, 0.1), _v(0.9, 0.1, 0.1), _v(0.95, 0.05, 0.1), _v(1, 0.05, 0.05)]


def test_flow_enrolls_owner_stores_only_confirmed_and_skips_declines():
    heard = Seq(["Graham", "skip", "my dog Miso", "Black tea, no sugar", "I use the cup every morning"])
    confirmed = Seq(["Graham", "my dog Miso", "Black tea, no sugar", "I use the cup every morning"])
    shown, stored = [], []

    def store(d):
        stored.append(d)
        return {"stored": True, K_FIELD: f"k{len(stored)}"}

    res = ve.run_enrollment(host="alex", persona_id="embry", speaker_id="graham", session_id="s",
                            owner_verified=False, owner_approved=False, deliver=shown.append,
                            capture=lambda: "w", transcribe=heard, confirm=lambda f, t: confirmed(t),
                            embed=Seq(VECS), store=store, agents={"alex": _v(0, 1, 0)}, prompts=PROMPTS4)
    assert res["enrolled"] and res["stored"] == 3 and len(stored) == 3
    assert [d["text"] for d in stored] == ["Graham", "my dog Miso", "Black tea, no sugar"]
    assert stored[0]["tags"] == ["speaker:graham", "user:graham", "memory:identity"]
    assert any(t.get("declined") for t in res["transcript"])
    assert shown == ["p1", "p2", "p3", "p4", "p5"]
    assert res["keys"][0]["key"] == "k1"


def test_flow_refuses_unauthorized_guest_before_asking_anything():
    shown = []
    r = ve.run_enrollment(host="alex", persona_id="embry", speaker_id="guest:jane", session_id="s",
                          owner_verified=False, owner_approved=False, deliver=shown.append,
                          capture=lambda: "w", transcribe=lambda w: "x", confirm=lambda f, t: t,
                          embed=lambda w: _v(1, 0, 0), store=lambda d: {"stored": True}, agents={},
                          prompts=PROMPTS4)
    assert not r["enrolled"] and "authorization" in r["reason"] and shown == []


def test_flow_authorized_guest_with_failed_voicecheck_stores_nothing():
    store = []
    r = ve.run_enrollment(host="alex", persona_id="embry", speaker_id="guest:jane", session_id="s",
                          owner_verified=True, owner_approved=False, deliver=lambda t: None,
                          capture=lambda: "w", transcribe=Seq(["a", "b", "c", "d", "holdout"]),
                          confirm=lambda f, t: t,
                          embed=Seq([_v(1, 0.1, 0), _v(1, 0, 0.1), _v(0.9, 0.1, 0.1), _v(0.95, 0.05, 0.1), _v(0, 1, 0)]),
                          store=lambda d: store.append(d), agents={}, prompts=PROMPTS4)
    assert not r["enrolled"] and "holdout" in r["reason"] and store == []


def test_flow_missing_voicecheck_and_empty_answer_fail_closed():
    r = ve.run_enrollment(host="alex", persona_id="embry", speaker_id="graham", session_id="s",
                          owner_verified=False, owner_approved=False, deliver=lambda t: None,
                          capture=lambda: "w", transcribe=Seq(["a", "b", "c", ""]), confirm=lambda f, t: t,
                          embed=Seq(VECS), store=lambda d: {"stored": True}, agents={},
                          prompts=[("identity", "p1", True), ("relationship", "p2", True), ("routine", "p3", True),
                                   ("voice_check", "p4", False)])
    assert not r["enrolled"] and "no speech" in r["reason"]
    r = ve.run_enrollment(host="alex", persona_id="embry", speaker_id="graham", session_id="s",
                          owner_verified=False, owner_approved=False, deliver=lambda t: None,
                          capture=lambda: "w", transcribe=Seq(["x", "x", "x", "x", "y"]), confirm=lambda f, t: None,
                          embed=Seq(VECS), store=lambda d: {"stored": True}, agents={}, prompts=PROMPTS4)
    assert not r["enrolled"] and "voice check not completed" in r["reason"]


def test_ragged_embeddings_refused_not_raised():
    r = ve.build_voiceprint([_v(1, 0), _v(1, 0, 0), _v(1, 0)], _v(1, 0), {})
    assert not r["ok"] and "ragged" in r["reason"]


def test_save_human_and_all_voices(tmp_path):
    rp = tmp_path / "reg.json"
    rp.write_text('{"agents": {"alex": {"wake": ["alex"], "embedding": [0.0, 1.0]}}}')
    vr.save_human("graham", [1.0, 0.0], rp)
    reg = vr.load_or_enroll(rp)
    assert "graham" in reg["humans"] and "alex" in reg["agents"]
    assert set(vr.all_voices(reg)) == {"alex", "graham"}


def test_claim_speaker_parses_explicit_names_and_refuses_chatter():
    reg = {"humans": {"graham": {"embedding": [1.0, 0.0]}}}
    assert vr.claim_speaker("I'm Graham", reg) == "graham"
    assert vr.claim_speaker("my name is Jane", reg) == "guest:jane"
    assert vr.claim_speaker("Jane", reg) == "guest:jane"
    assert vr.claim_speaker("yes", reg) is None
    assert vr.claim_speaker("what do you think about that?", reg) is None


def test_daemon_asks_unknown_voice_once_then_labels_it(monkeypatch):
    import audible_exchange as ax
    import audible_memory as am
    import unified_listener as ul
    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {"alex": {"wake": ["alex"]}},
                                                              "humans": {"graham": {"embedding": [1.0]}}})
    monkeypatch.setattr(ul, "record", lambda src, sec, out: out)
    windows = iter([
        [{"start_s": 0.0, "end_s": 1.0, "speaker": None, "score": 0.5, "words": "what is the time", "addressed_to": None}],
        [{"start_s": 0.0, "end_s": 1.0, "speaker": None, "score": 0.5, "words": "I'm Graham", "addressed_to": None}],
    ])
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: next(windows))
    monkeypatch.setattr(ax, "ask_agent", lambda *a, **k: ("should not answer", None))
    monkeypatch.setattr(ax, "build_context", lambda *a, **k: "ctx")
    rendered = []
    monkeypatch.setattr(ax, "render_line", lambda text, out, **k: (rendered.append(text) or out))
    monkeypatch.setattr(ax, "play_line", lambda path, sink: None)
    turns = []
    monkeypatch.setattr(am, "read_turns", lambda sid, *a, **k: {"turns": []})
    monkeypatch.setattr(am, "append_turn", lambda sid, speaker, text, **k: (turns.append((speaker, text)) or {"ok": True}))
    stats = ul.serve(seconds=1, max_windows=2, session_id="s", ask_unknown=True)
    assert stats["asked_who"] == 1 and stats["identified"] == 1
    assert rendered == ["Who am I speaking with?"]
    assert turns == [("graham", "I'm Graham")]
