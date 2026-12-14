"""Item 452: durable audible conversation context via memory's agent_conversations endpoints."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import audible_memory as am
import unified_listener as ul


class _Resp:
    def __init__(self, status, payload):
        self.status_code = status
        self._p = payload
        self.text = str(payload)

    def json(self):
        return self._p


class _FakeClient:
    def __init__(self, get_resp=None, post_resp=None, list_resp=None):
        self.get_resp = get_resp
        self.post_resp = post_resp
        self.list_resp = list_resp
        self.calls = []

    def get(self, path, params=None):
        self.calls.append(("get", path, params)); return self.get_resp

    def post(self, path, json=None):
        self.calls.append(("post", path, json))
        if path == "/list":
            return self.list_resp
        return self.post_resp


def test_append_turn_sends_minimal_payload_and_checks_ack():
    c = _FakeClient(post_resp=_Resp(200, {"ok": True, "stored": 1}))
    d = am.append_turn("s1", "alex", "hello", "t1", ts=123, client=c)
    assert d["stored"] == 1
    method, path, payload = c.calls[0]
    assert path == "/agent-conversations/turn"
    assert payload["session_id"] == "s1" and payload["user_id"] == am.USER_ID
    assert payload["messages"] == [{"id": "t1", "sender": "alex", "content": "hello", "timestamp": 123}]


def test_append_turn_fails_loudly_on_rejection():
    c = _FakeClient(post_resp=_Resp(500, {"detail": "boom"}))
    with pytest.raises(RuntimeError):
        am.append_turn("s1", "alex", "hello", "t1", ts=1, client=c)
    c = _FakeClient(post_resp=_Resp(200, {"ok": False, "stored": 0}))
    with pytest.raises(RuntimeError):
        am.append_turn("s1", "alex", "hello", "t1", ts=1, client=c)


def test_read_turns_prefers_the_turns_endpoint():
    c = _FakeClient(get_resp=_Resp(200, {"turns": [{"speaker": "alex", "text": "hi", "ts": 5, "turn_id": "t1"}]}))
    d = am.read_turns("s1", client=c)
    assert d["source"] == "turns" and d["turns"][0]["turn_id"] == "t1"


def test_read_turns_falls_back_to_list_when_turns_not_deployed():
    docs = [
        {"schema": am.TURN_SCHEMA, "id_from": "jordan", "body": "second", "ts_unix": 20, "message_id": "t2"},
        {"schema": am.TURN_SCHEMA, "id_from": "alex", "body": "first", "ts_unix": 10, "message_id": "t1"},
        {"schema": "other", "id_from": "x", "body": "skip", "ts_unix": 5},
    ]
    c = _FakeClient(get_resp=_Resp(404, {"detail": "Not Found"}), list_resp=_Resp(200, {"documents": docs}))
    d = am.read_turns("s1", client=c)
    assert d["source"] == "list"
    assert [t["text"] for t in d["turns"]] == ["first", "second"]


def test_daemon_seeds_history_and_appends_turns_to_memory(monkeypatch):
    import itertools
    import audible_exchange as ax
    import voice_registry as vr
    import audible_memory as am2
    seeded = {"turns": [{"speaker": "jordan", "text": "earlier jordan line", "ts": 1, "turn_id": "t0"}]}
    appended = []
    monkeypatch.setattr(am2, "read_turns", lambda sid, **k: seeded)
    monkeypatch.setattr(am2, "append_turn", lambda sid, speaker, text, turn_id, **k: appended.append((speaker, text, turn_id)) or {"ok": True})
    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {"alex": {}, "jordan": {}}})
    monkeypatch.setattr(ul, "record", lambda src, sec, out: out)
    rows = [[{"start_s": 0.0, "end_s": 1.0, "speaker": "alex", "score": 0.9, "verdict": "SPEECH",
              "words": "hey jordan, what do you think?", "addressed_to": "jordan"}]]
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: next(itertools.cycle(rows)))
    seen_ctx = []
    monkeypatch.setattr(ax, "ask_agent", lambda t, text, **k: ("jordan answer", None))
    monkeypatch.setattr(ax, "build_context", lambda history, budget: (seen_ctx.append(list(history)), "ctx")[1])
    monkeypatch.setattr(ax, "render_line", lambda *a, **k: "w.wav")
    monkeypatch.setattr(ax, "play_line", lambda *a, **k: None)
    stats = ul.serve(seconds=1, max_windows=1, session_id="audible-test")
    # seeded turn was in the context sent to the agent
    assert any("earlier jordan line" in text for _, text in seen_ctx[0])
    # the heard turn and the answer were appended to memory
    assert [a[0] for a in appended] == ["alex", "jordan"]
    assert appended[0][1] == "hey jordan, what do you think?" and appended[1][1] == "jordan answer"
    assert stats["answered"] == 1


def test_append_rejects_oversized_text_instead_of_truncating():
    c = _FakeClient(post_resp=_Resp(200, {"ok": True, "stored": 1}))
    with pytest.raises(RuntimeError):
        am.append_turn("s1", "alex", "x" * (am.TURN_TEXT_LIMIT + 1), "t1", ts=1, client=c)
    assert c.calls == []


def test_append_rejects_non_integer_stored_and_non_ok():
    for payload in ({"ok": True, "stored": True}, {"ok": True, "stored": 1.0}, {"ok": False, "stored": 1}):
        c = _FakeClient(post_resp=_Resp(200, payload))
        with pytest.raises(RuntimeError):
            am.append_turn("s1", "alex", "hi", "t1", ts=1, client=c)


def test_append_wraps_transport_errors_as_runtime_error():
    class Boom:
        def post(self, *a, **k):
            raise OSError("conn refused")
    with pytest.raises(RuntimeError):
        am.append_turn("s1", "alex", "hi", "t1", ts=1, client=Boom())


def test_read_turns_invalid_200_fails_closed():
    c = _FakeClient(get_resp=_Resp(200, {"session_id": "s1"}))   # no turns list
    with pytest.raises(RuntimeError):
        am.read_turns("s1", client=c)
    c = _FakeClient(get_resp=_Resp(500, {"detail": "boom"}))
    with pytest.raises(RuntimeError):
        am.read_turns("s1", client=c)   # no fallback on an unexpected status


def test_turn_ids_are_unique_across_runs_in_the_same_second(monkeypatch):
    import itertools
    import audible_exchange as ax
    import voice_registry as vr
    import audible_memory as am2
    appended = []
    monkeypatch.setattr(am2, "read_turns", lambda sid, **k: {"turns": []})
    monkeypatch.setattr(am2, "append_turn", lambda sid, speaker, text, turn_id, **k: appended.append(turn_id) or {"ok": True})
    monkeypatch.setattr(vr, "load_or_enroll", lambda *a, **k: {"agents": {"alex": {}, "jordan": {}}})
    monkeypatch.setattr(ul, "record", lambda src, sec, out: out)
    rows = [[{"start_s": 0.0, "end_s": 1.0, "speaker": "alex", "score": 0.9, "verdict": "SPEECH",
              "words": "hey jordan hello", "addressed_to": "jordan"}]]
    monkeypatch.setattr(ul, "listen_file", lambda wav, reg: next(itertools.cycle(rows)))
    monkeypatch.setattr(ax, "ask_agent", lambda t, text, **k: ("answer", None))
    monkeypatch.setattr(ax, "build_context", lambda *a, **k: "ctx")
    monkeypatch.setattr(ax, "render_line", lambda *a, **k: "w.wav")
    monkeypatch.setattr(ax, "play_line", lambda *a, **k: None)
    monkeypatch.setattr(ul.time, "time", lambda: 1000.0)
    ul.serve(seconds=1, max_windows=1, session_id="s")
    ul.serve(seconds=1, max_windows=1, session_id="s")
    assert len(appended) == 4 and len(set(appended)) == 4


class _SeqClient:
    def __init__(self, get_resps, post_resp=None):
        self.get_resps = list(get_resps)
        self.post_resp = post_resp
        self.calls = []

    def get(self, path, params=None):
        self.calls.append(("get", path, dict(params or {})))
        r = self.get_resps.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def post(self, path, json=None):
        self.calls.append(("post", path, json))
        if isinstance(self.post_resp, Exception):
            raise self.post_resp
        return self.post_resp


def test_read_turns_pages_with_next_cursor():
    p1 = _Resp(200, {"turns": [{"speaker": "alex", "text": "one", "ts": 1, "turn_id": "t1"}], "has_more": True,
                     "next_cursor": {"after_ts": 1, "after_key": "k1"}})
    p2 = _Resp(200, {"turns": [{"speaker": "jordan", "text": "two", "ts": 2, "turn_id": "t2"}], "has_more": False,
                     "next_cursor": None})
    c = _SeqClient([p1, p2])
    d = am.read_turns("s1", client=c)
    assert [t["text"] for t in d["turns"]] == ["one", "two"]
    assert c.calls[1][2]["after_ts"] == 1 and c.calls[1][2]["after_key"] == "k1"


def test_read_turns_fails_on_incomplete_cursor():
    p1 = _Resp(200, {"turns": [], "has_more": True, "next_cursor": {"after_ts": 1}})
    with pytest.raises(RuntimeError):
        am.read_turns("s1", client=_SeqClient([p1]))


def test_fallback_list_path_is_wrapped_and_validated():
    # transport error on the fallback
    c = _SeqClient([_Resp(404, {"detail": "Not Found"})], post_resp=OSError("conn refused"))
    with pytest.raises(RuntimeError):
        am.read_turns("s1", client=c)
    # malformed JSON on the fallback
    class BadJson:
        status_code = 200
        text = "not json"

        def json(self):
            raise ValueError("bad json")
    c = _SeqClient([_Resp(404, {"detail": "Not Found"})], post_resp=BadJson())
    with pytest.raises(RuntimeError):
        am.read_turns("s1", client=c)
    # 200 without a documents list
    c = _SeqClient([_Resp(404, {"detail": "Not Found"})], post_resp=_Resp(200, {}))
    with pytest.raises(RuntimeError):
        am.read_turns("s1", client=c)
