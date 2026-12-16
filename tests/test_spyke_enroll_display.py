"""Item 462: Spyke chat display ingress for enrollment prompts (text + audio atom) and heard lines."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import spyke_enroll_display as sed  # noqa: E402

UUID7 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def test_uuid7_shape_and_uniqueness():
    a, b = sed.uuid7(), sed.uuid7()
    assert UUID7.match(a) and UUID7.match(b) and a != b


def test_prompt_body_shape_and_tone_validation():
    b = sed.prompt_body("What should we call you?", "enroll-x.wav", "ab" * 32, "alex", 2.5)
    assert UUID7.match(b["exchange_id"]) and UUID7.match(b["txn_id"]) and b["thread_id"] == "main"
    atom = b["atoms"][0]
    assert atom["kind"] == "audio" and atom["payload"]["media_ref"] == "/api/media/enroll-x.wav"
    assert atom["provenance"]["voice"] == "alex" and atom["provenance"]["tone"] == "neutral_warm"
    assert atom["provenance"]["audio_provenance"] == "synthesized_persona_voice"
    with pytest.raises(ValueError):
        sed.prompt_body("x", "e.wav", "ab" * 32, "alex", 1.0, tone="angry")


def test_heard_line_is_labelled_not_attributed_to_human():
    b = sed.heard_body("my name is Graham")
    assert b["text"] == "Heard: my name is Graham" and b["atoms"] == []
    assert UUID7.match(b["exchange_id"])


def test_post_prompt_stages_audio_and_sends_grant_headers(tmp_path):
    wav = tmp_path / "p.wav"
    wav.write_bytes(b"RIFF....WAVEfmt ")      # bytes are only hashed/copied here; no audio decode
    media = tmp_path / "media"
    seen = {}

    class R:
        def raise_for_status(self): pass
        def json(self): return {"seq": 1, "author": "alex"}

    class C:
        def post(self, url, json, headers):
            seen.update(url=url, json=json, headers=headers)
            return R()

    out = sed.post_prompt("Hello?", wav, "alex", 1.2, token="t", engagement_id="e1", base_url="http://127.0.0.1:8770",
                          media_dir=media, client=C())
    assert out["author"] == "alex"
    assert seen["url"] == "http://127.0.0.1:8770/api/engagements/e1/chat/messages"
    assert seen["headers"]["Authorization"] == "Bearer t" and seen["headers"]["X-Spyke-Request"] == "1"
    ref = seen["json"]["atoms"][0]["payload"]["media_ref"]
    name = ref.rsplit("/", 1)[1]
    assert (media / name).exists()
    assert seen["json"]["atoms"][0]["provenance"]["audio_sha256"] == sed._sha256(media / name)


def test_missing_grant_fails_closed(monkeypatch, tmp_path):
    monkeypatch.delenv("SPYKE_ENROLL_GRANT", raising=False)
    monkeypatch.delenv("SPYKE_ENROLL_ENGAGEMENT_ID", raising=False)
    with pytest.raises(RuntimeError):
        sed.post_heard("hi")
