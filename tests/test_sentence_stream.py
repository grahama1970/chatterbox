"""First-audio streaming test for POST /synthesize-sentence-stream.

Uses a fake backend whose synthesize sleeps and returns distinguishable PCM per
sentence, then asserts by timestamps that sentence 1's bytes arrive before
sentence 2's render finishes, and that total bytes equal the sum of sentences.
"""

from __future__ import annotations

import sys
import time
import types
import wave
from pathlib import Path

import torch
from starlette.testclient import TestClient

import chatterbox.agent.server as server

ANSWER_TEXT = "First sentence one. Second sentence two. Third sentence three."
SENTENCE_COUNT = 3
RENDER_SECONDS = 0.3
SAMPLES = 2400  # 0.1 s of audio per sentence at 24 kHz


def _tiny_ref_wav(path: Path) -> str:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(b"\x00\x00" * 240)
    return str(path)


class _Caps:
    backend_id = "chatterbox_turbo"

    def digest(self):
        return "fake"


class _FakeBackend:
    def __init__(self) -> None:
        self.caps = _Caps()
        self.calls: list[dict] = []

    def synthesize(self, *, text, ref_audio, params=None, knobs=None):
        call = {"text": text, "start": time.perf_counter(), "end": None, "marker": len(self.calls) + 1}
        self.calls.append(call)
        time.sleep(RENDER_SECONDS)
        call["end"] = time.perf_counter()
        wav = torch.full((1, SAMPLES), float(call["marker"]) * 1000.0 / 32767.0)
        return wav, 24000, {}


def _payload(ref_path: str) -> dict:
    return {
        "answer_text": ANSWER_TEXT,
        "max_chars": 80,
        "pause_after_ms": 0,
        "completion_cue": "",
        "include_completion_cue": False,
        "crossfade_ms": 0,
        "use_blessed_qra_cache": False,
        "ref_audio": ref_path,
        "label": "ss-first-audio",
    }


def test_first_sentence_bytes_arrive_before_second_render_finishes(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(server, "turn_controls", {})
    monkeypatch.setattr(server, "resolve_reference_audio", lambda value, roots=None: Path(value))
    monkeypatch.setitem(sys.modules, "torchaudio", types.SimpleNamespace(load=lambda p: (torch.zeros(1, 1), 24000)))
    fake = _FakeBackend()
    monkeypatch.setattr(
        server,
        "select_voice_backend_for_request",
        lambda requested, knobs: (fake, {"id": fake.caps.backend_id, "selection_source": "test"}),
    )
    ref_path = _tiny_ref_wav(tmp_path / "ref.wav")

    # Instrument at the response boundary (not the endpoint): record when the
    # generator yields each chunk, since TestClient buffers client-side reads.
    yields: list[float] = []
    real_streaming_response = server.StreamingResponse

    def instrumented(content, **kwargs):
        def wrapped():
            for chunk in content:
                yields.append(time.perf_counter())
                yield chunk

        return real_streaming_response(wrapped(), **kwargs)

    monkeypatch.setattr(server, "StreamingResponse", instrumented)

    client = TestClient(server.app)
    with client.stream("POST", "/synthesize-sentence-stream", json=_payload(ref_path)) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("audio/L16")
        chunks: list[bytes] = list(response.iter_bytes())

    assert len(fake.calls) == SENTENCE_COUNT
    assert [c["text"] for c in fake.calls] == [
        "First sentence one.",
        "Second sentence two.",
        "Third sentence three.",
    ]

    audio = b"".join(chunks)
    # Distinguishable PCM per sentence, streamed in order: marker N -> int16 N*1000.
    ints = [int.from_bytes(audio[i : i + 2], "little") for i in range(0, len(audio), 2)]
    assert ints[:SAMPLES] == [1000] * SAMPLES
    assert ints[SAMPLES : 2 * SAMPLES] == [2000] * SAMPLES
    assert ints[2 * SAMPLES :] == [3000] * SAMPLES
    # Total bytes equal the sum of the sentences' PCM.
    assert len(audio) == SAMPLES * 2 * SENTENCE_COUNT
    # Sentence 1's bytes were yielded before sentence 2's render finished
    # (in fact before it started): generator is consumed incrementally.
    assert len(yields) == SENTENCE_COUNT
    assert yields[0] < fake.calls[1]["end"]
    assert fake.calls[0]["end"] < yields[0] < fake.calls[1]["start"]


def test_stop_between_sentences_ends_stream_early(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(server, "turn_controls", {})
    monkeypatch.setattr(server, "resolve_reference_audio", lambda value, roots=None: Path(value))
    monkeypatch.setitem(sys.modules, "torchaudio", types.SimpleNamespace(load=lambda p: (torch.zeros(1, 1), 24000)))
    fake = _FakeBackend()
    monkeypatch.setattr(
        server,
        "select_voice_backend_for_request",
        lambda requested, knobs: (fake, {"id": fake.caps.backend_id, "selection_source": "test"}),
    )
    ref_path = _tiny_ref_wav(tmp_path / "ref.wav")
    turn = "ss-stopped"
    original_synthesize = fake.synthesize

    def synth_with_stop(*, text, ref_audio, params=None, knobs=None):
        result = original_synthesize(text=text, ref_audio=ref_audio, params=params, knobs=knobs)
        if len(fake.calls) == 1:
            server.turn_controls[turn] = {"cancelled": True, "events": []}
        return result

    fake.synthesize = synth_with_stop  # type: ignore[method-assign]

    client = TestClient(server.app)
    payload = _payload(ref_path)
    payload["turn_id"] = turn
    response = client.post("/synthesize-sentence-stream", json=payload)
    assert response.status_code == 200
    assert len(response.content) == SAMPLES * 2  # only sentence 1's bytes
    assert len(fake.calls) == 1


# --- D1/D2/D3 guards: bounded render units, CJK splits, up-front validation ---

UNIT_LIMIT = min(300, server.SENTENCE_RENDER_MAX_CHARS)  # 300: min(max_chars, 300)


def _setup(monkeypatch, tmp_path, *, patch_resolver: bool = True):
    monkeypatch.setattr(server, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(server, "turn_controls", {})
    if patch_resolver:
        monkeypatch.setattr(server, "resolve_reference_audio", lambda value, roots=None: Path(value))
    monkeypatch.setitem(sys.modules, "torchaudio", types.SimpleNamespace(load=lambda p: (torch.zeros(1, 1), 24000)))
    fake = _FakeBackend()
    monkeypatch.setattr(
        server,
        "select_voice_backend_for_request",
        lambda requested, knobs: (fake, {"id": fake.caps.backend_id, "selection_source": "test"}),
    )
    return fake, _tiny_ref_wav(tmp_path / "ref.wav")


def _bounded_payload(ref_path: str, text: str, **overrides) -> dict:
    payload = _payload(ref_path)
    payload["max_chars"] = 300
    payload["answer_text"] = text
    payload.update(overrides)
    return payload


def test_long_sentence_is_split_under_limit_without_losing_text(tmp_path, monkeypatch):
    fake, ref_path = _setup(monkeypatch, tmp_path)
    clause_words = ("alpha,", "beta;", "gamma:", "delta")
    words = []
    while len(" ".join(words)) < UNIT_LIMIT + 100:
        words.append(clause_words[len(words) % len(clause_words)])
    sentence = " ".join(words)
    assert len(sentence) >= UNIT_LIMIT + 100

    client = TestClient(server.app)
    response = client.post("/synthesize-sentence-stream", json=_bounded_payload(ref_path, sentence))

    assert response.status_code == 200
    assert len(response.content) > 0
    rendered = [c["text"] for c in fake.calls]
    assert len(rendered) > 1
    assert all(len(text) <= UNIT_LIMIT for text in rendered)
    assert " ".join(rendered) == " ".join(sentence.split())


def test_cjk_sentences_split_on_ideographic_full_stop(tmp_path, monkeypatch):
    fake, ref_path = _setup(monkeypatch, tmp_path)
    sentences = ["あいうえお" * 26 for _ in range(3)]  # 130 chars each
    text = "。".join(sentences) + "。"
    assert len(text) > UNIT_LIMIT

    client = TestClient(server.app)
    response = client.post("/synthesize-sentence-stream", json=_bounded_payload(ref_path, text))

    assert response.status_code == 200
    assert len(response.content) > 0
    rendered = [c["text"] for c in fake.calls]
    assert len(rendered) >= 2
    assert all(len(part) <= UNIT_LIMIT for part in rendered)
    assert "".join(rendered).replace(" ", "") == text.replace(" ", "")


def test_missing_reference_audio_fails_before_streaming(tmp_path, monkeypatch):
    fake, _ref_path = _setup(monkeypatch, tmp_path, patch_resolver=False)
    missing = str(tmp_path / "does-not-exist.wav")

    client = TestClient(server.app)
    response = client.post("/synthesize-sentence-stream", json=_bounded_payload(missing, "One sentence only."))

    assert 400 <= response.status_code < 500
    assert fake.calls == []


def test_stop_after_valid_sentence_does_not_render_next(tmp_path, monkeypatch):
    fake, ref_path = _setup(monkeypatch, tmp_path)
    turn = "ss-stop-bounded"
    original_synthesize = fake.synthesize

    def synth_with_stop(*, text, ref_audio, params=None, knobs=None):
        result = original_synthesize(text=text, ref_audio=ref_audio, params=params, knobs=knobs)
        server.turn_controls[turn] = {"cancelled": True, "events": []}
        return result

    fake.synthesize = synth_with_stop  # type: ignore[method-assign]

    client = TestClient(server.app)
    response = client.post(
        "/synthesize-sentence-stream",
        json=_bounded_payload(ref_path, "First sentence one. Second sentence two.", turn_id=turn),
    )

    assert response.status_code == 200
    assert len(response.content) == SAMPLES * 2
    assert [c["text"] for c in fake.calls] == ["First sentence one."]
