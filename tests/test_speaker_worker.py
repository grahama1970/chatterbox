import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speaker_worker as sw  # noqa: E402


def _event(**payload):
    return {"event_id": "e1", "session_id": "s", "turn_id": "t", "type": "listener.final_transcript",
            "mocked": True, "live": False, "payload": payload}


def _in(tmp_path):
    return [tmp_path]


def test_event_without_audio_is_skipped_not_labelled():
    assert sw.process(_event(text="hi"), [], client=None)["status"] == "no_audio"


def test_hash_mismatch_gives_no_label(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"not audio")
    res = sw.process(_event(audio_path=str(wav), audio_sha256="0" * 64), [], client=None, roots=_in(tmp_path))
    assert res["status"] == "skipped_error" and "sha256" in res["error"]


def test_missing_file_gives_no_label(tmp_path):
    res = sw.process(_event(audio_path=str(tmp_path / "gone.wav"), audio_sha256="0" * 64), [], client=None,
                     roots=_in(tmp_path))
    assert res["status"] == "skipped_error"


def test_container_path_is_mapped_to_host(tmp_path):
    (tmp_path / "t.wav").write_bytes(b"x")
    assert sw.host_path("/data/turns/t.wav", [("/data/turns", str(tmp_path))]) == tmp_path / "t.wav"
    assert sw.host_path("/data/turnsX/t.wav", [("/data/turns", str(tmp_path))]) == Path("/data/turnsX/t.wav")


def test_audio_path_outside_roots_is_never_read(tmp_path):
    outside = tmp_path / "out"; outside.mkdir()
    root = tmp_path / "root"; root.mkdir()
    secret = outside / "x.wav"; secret.write_bytes(b"data")
    sha = hashlib.sha256(b"data").hexdigest()
    res = sw.process(_event(audio_path=str(secret), audio_sha256=sha), [], client=None, roots=[root])
    assert res["status"] == "skipped_error" and "outside" in res["error"]
    (root / "link.wav").symlink_to(secret)  # symlink escape
    res = sw.process(_event(audio_path=str(root / "link.wav"), audio_sha256=sha), [], client=None, roots=[root])
    assert "outside" in res["error"]
    res = sw.process(_event(audio_path=str(root / ".." / "out" / "x.wav"), audio_sha256=sha), [], client=None, roots=[root])
    assert "outside" in res["error"]


def test_provenance_flags_must_be_exclusive(tmp_path):
    ev = _event(audio_path=str(tmp_path / "a.wav"), audio_sha256="0" * 64)
    ev["live"] = True  # mocked AND live
    assert "not exclusive" in sw.process(ev, [], client=None, roots=[tmp_path])["error"]
    ev["mocked"] = False; ev["live"] = False  # neither
    assert "not exclusive" in sw.process(ev, [], client=None, roots=[tmp_path])["error"]


def test_poison_event_is_acked_and_the_batch_continues(monkeypatch):
    acked = []

    class R:
        def __init__(self, body): self._b = body
        def raise_for_status(self): pass
        def json(self): return self._b
        status_code = 200

    class C:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, url, json=None):
            if url.endswith("/claim"):
                return R({"events": [{"event_id": "bad", "type": "listener.final_transcript"}, {"event_id": "ok", "type": "x"}]})
            acked.append(json["event_id"]); return R({})

    monkeypatch.setattr(sw.httpx, "Client", C)
    def boom(*a, **k): raise KeyError("session_id")
    monkeypatch.setattr(sw, "process", lambda ev, *a, **k: boom() if ev["event_id"] == "bad" else {"status": "no_audio"})
    res = sw.run_once([])
    assert acked == ["bad", "ok"] and res[0]["status"] == "skipped_error"


def test_sender_tag_is_recorded_with_agreement_and_hash_recomputed(tmp_path, monkeypatch):
    wav = tmp_path / "a.wav"; wav.write_bytes(b"x")
    posted = []

    class C:
        def post(self, url, json=None):
            posted.append(json)
            class R: status_code = 200
            R.raise_for_status = lambda self=None: None
            return R

    def fake_verify(*a, **k):
        payload = {"decision": "agent", "matched": "alex"}
        return {"verdict": {"matched": "alex"}, "resolve": {}, "event": {"event_id": "x", "payload": payload, "receipt_hash": "old"}}

    monkeypatch.setattr(sw.sp, "verify_turn", fake_verify)
    ev = _event(audio_path=str(wav), audio_sha256=hashlib.sha256(b"x").hexdigest(), sender="jordan")
    res = sw.process(ev, [], C(), post_memory=False, roots=[tmp_path])
    body = posted[0]
    assert res["status"] == "labelled" and body["payload"]["sender"] == "jordan" and body["payload"]["sender_agrees"] is False
    assert body["receipt_hash"] != "old"


def test_worker_scores_physical_mic_on_mic_channel_and_digital_on_clean(tmp_path, monkeypatch):
    import hashlib
    wav = tmp_path / "t.wav"; wav.write_bytes(b"x")
    seen = []

    class C:
        def post(self, url, json=None):
            class R:
                status_code = 200
                def raise_for_status(self): pass
            return R()

    def fake_verify(*a, **k):
        seen.append(k.get("channel"))
        return {"verdict": {"matched": "alex"}, "resolve": {}, "event": {"event_id": "x", "payload": {}, "receipt_hash": "o"}}

    monkeypatch.setattr(sw.sp, "verify_turn", fake_verify)
    h = hashlib.sha256(b"x").hexdigest()
    sw.process(_event(audio_path=str(wav), audio_sha256=h), [], C(), post_memory=False, roots=[tmp_path])
    sw.process(_event(audio_path=str(wav), audio_sha256=h, sender="alex"), [], C(), post_memory=False, roots=[tmp_path])
    assert seen == ["mic", None]


def test_worker_journals_memory_speaker_resolved_caused_by_the_final_transcript(tmp_path, monkeypatch):
    import hashlib
    wav = tmp_path / "t.wav"; wav.write_bytes(b"x")
    posted = []

    class C:
        def post(self, url, json=None):
            posted.append(json)
            class R:
                status_code = 200
                def raise_for_status(self): pass
            return R()

    def fake_verify(*a, **k):
        return {"verdict": {"matched": "alex"}, "resolve": {"speaker_evidence_id": "spk-1"},
                "event": {"event_id": "x", "created_at": "t", "payload": {}, "receipt_hash": "o"}}

    monkeypatch.setattr(sw.sp, "verify_turn", fake_verify)
    monkeypatch.setattr(sw.sp, "post", lambda url, body: {"status": "known", "speaker_id": "alex",
                                                          "confidence": 0.9, "allow_personal_memory": False})
    ev = _event(audio_path=str(wav), audio_sha256=hashlib.sha256(b"x").hexdigest())
    sw.process(ev, [], C(), post_memory=True, roots=[tmp_path])
    m = [p for p in posted if p.get("type") == "memory.speaker_resolved"]
    assert len(m) == 1 and m[0]["causation_id"] == ev["event_id"] and m[0]["payload"]["speaker_id"] == "alex"


def test_retry_after_label_409_still_resolves_and_journals_memory_speaker_resolved(tmp_path, monkeypatch):
    import hashlib
    wav = tmp_path / "t.wav"; wav.write_bytes(b"x")
    posted = []

    class C:
        def post(self, url, json=None):
            posted.append(json)
            first = json.get("type") != "memory.speaker_resolved"

            class R:
                status_code = 409 if first else 200
                def raise_for_status(self): pass
            return R()

    monkeypatch.setattr(sw.sp, "verify_turn", lambda *a, **k: {
        "verdict": {"matched": "alex"}, "resolve": {"speaker_evidence_id": "spk-1"},
        "event": {"event_id": "x", "created_at": "t", "payload": {}, "receipt_hash": "o"}})
    monkeypatch.setattr(sw.sp, "post", lambda url, body: {"status": "known", "speaker_id": "alex",
                                                          "confidence": 0.9, "allow_personal_memory": False})
    ev = _event(audio_path=str(wav), audio_sha256=hashlib.sha256(b"x").hexdigest())
    res = sw.process(ev, [], C(), post_memory=True, roots=[tmp_path])
    m = [p for p in posted if p.get("type") == "memory.speaker_resolved"]
    assert res["status"] == "labelled" and res["journal_status"] == 409
    assert len(m) == 1 and m[0]["causation_id"] == ev["event_id"]
