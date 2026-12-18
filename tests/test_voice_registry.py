"""Item 446: speaker diarization decision logic and wake-word routing."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import voice_registry as vr


def test_decide_names_the_clear_best_speaker():
    d = vr.decide({"alex": 0.723, "jordan": 0.407})
    assert d["speaker"] == "alex" and d["reason"] == "ok"


def test_decide_rejects_a_voice_under_the_floor():
    # unregistered embry voice measured through the room at 0.542
    d = vr.decide({"alex": 0.534, "jordan": 0.542})
    assert d["speaker"] is None
    assert "under min_score" in d["reason"] or "ambiguous" in d["reason"]


def test_decide_rejects_an_ambiguous_match():
    d = vr.decide({"alex": 0.700, "jordan": 0.680})
    assert d["speaker"] is None and "ambiguous" in d["reason"]


def test_wake_routes_addresses_registered_agents():
    reg = {"agents": {"alex": {"wake": ["hey alex", "alex"]}, "jordan": {"wake": ["hey jordan", "jordan"]}}}
    assert vr.wake_routes("hey alex, what do you think", reg) == "alex"
    assert vr.wake_routes("jordan, tell me", reg) == "jordan"
    assert vr.wake_routes("the kettle is ready", reg) is None


def test_decide_rejects_empty_and_non_finite_scores():
    assert vr.decide({})["speaker"] is None
    assert vr.decide({"alex": float("nan"), "jordan": 0.8})["speaker"] is None
    assert vr.decide({"alex": float("inf"), "jordan": 0.8})["speaker"] is None


def test_wake_routes_is_strict_like_the_loop():
    reg = {"agents": {"alex": {"wake": ["hey alex", "alex"]}, "jordan": {"wake": ["hey jordan", "jordan"]}}}
    assert vr.wake_routes("heyjordan", reg) is None
    assert vr.wake_routes("Jordan is right", reg) is None
    assert vr.wake_routes("I told alex about it", reg) is None


def test_wake_match_accepts_the_punctuated_hello_the_live_run_used():
    names = ["alex", "jordan"]
    assert vr.wake_match("Hey Jordan.", names) == "jordan"
    assert vr.wake_match("Hey, Alex, what do you think?", names) == "alex"
    assert vr.wake_match("jordan, tell me", names) == "jordan"
    assert vr.wake_match("Hey Jordan, T first sounds good", names) == "jordan"


def test_diarize_file_uses_the_original_time_base_after_silence():
    import numpy as np
    import soundfile as sf
    from pathlib import Path
    ref = Path(__file__).resolve().parent.parent / "voices" / "alex_longworth.wav"
    data, sr = sf.read(str(ref))
    if data.ndim > 1:
        data = data.mean(axis=1)
    clip = data[: int(4 * sr)]
    lead = np.zeros(int(3 * sr))
    wav = Path("/tmp/diarize-timebase.wav")
    sf.write(str(wav), np.concatenate([lead, clip]), sr)
    segs = vr.diarize_file(wav)
    assert segs, "expected at least one segment"
    # the 0.75 s hop can start the first window up to 0.75 s before the clip's true start (3.0 s); the pre-fix bug
    # (offsets in the silence-stripped waveform) reported ~0.0
    assert segs[0]["start_s"] >= 2.0, f"silence prefix ignored: {segs[0]}"
    assert segs[0]["speaker"] == "alex"


def test_diarize_file_end_never_rounds_past_eof_on_a_short_clip():
    import numpy as np
    import soundfile as sf
    # Deterministic 44.1 kHz, 44365-sample clip taken from a real voice (a sine tone is dropped by resemblyzer's
    # preprocess_wav as non-speech, so it cannot exercise the window): 44365/44100 = 1.006009... s, whose 2-decimal
    # rounding 1.01 exceeds EOF.
    sr = 44100
    n = 44365
    ref = Path(__file__).resolve().parent.parent / "voices" / "alex_longworth.wav"
    data, rsr = sf.read(str(ref))
    if data.ndim > 1:
        data = data.mean(axis=1)
    if rsr != sr:
        m = int(len(data) * sr / rsr)
        data = np.interp(np.linspace(0, len(data) - 1, m), np.arange(len(data)), data)
    clip = data[:n]
    assert len(clip) == n
    wav = Path("/tmp/diarize-short-44365.wav")
    sf.write(str(wav), clip, sr)
    info = sf.info(str(wav))
    assert info.samplerate == 44100 and info.frames == n
    eof = info.frames / info.samplerate
    segs = vr.diarize_file(wav)
    assert segs, "expected the partial window to produce a segment"
    assert segs[-1]["end_s"] == eof, f"end {segs[-1]['end_s']} != EOF {eof}"


def test_january_wake_alias_routes_to_sparta_but_jan_does_not():
    names = ["alex", "jordan", "sparta"]
    assert vr.wake_match("hey january, does AC-6(2) apply?", names) == "sparta"
    assert vr.wake_match("hey sparta, does AC-6(2) apply?", names) == "sparta"
    assert vr.wake_match("hey jan, does AC-6(2) apply?", names) is None
    assert vr.wake_match("in January we reviewed AC-6(2)", names) is None


def test_diarize_scores_enrolled_humans_not_only_agents():
    import inspect, voice_registry as vr
    assert "all_voices(reg)" in inspect.getsource(vr.diarize_file)
    reg = {"agents": {"alex": {"embedding": [1.0, 0.0]}}, "humans": {"graham": {"embedding": [0.0, 1.0]}}}
    assert set(vr.all_voices(reg)) == {"alex", "graham"}


def test_identify_only_voices_are_scored_but_never_wake_words():
    import voice_registry as vr
    reg = {"agents": {"alex": {"wake": ["alex"], "embedding": [1.0, 0.0]}},
           "voices": {"embry": {"embedding": [0.0, 1.0]}}}
    assert set(vr.all_voices(reg)) == {"alex", "embry"}
    assert vr.wake_routes("hey embry, what time is it", reg) is None
    assert vr.wake_routes("hey alex, what time is it", reg) == "alex"


def test_enroll_all_preserves_humans_and_voices(tmp_path, monkeypatch):
    import json, voice_registry as vr
    rp = tmp_path / "reg.json"
    rp.write_text(json.dumps({"agents": {}, "humans": {"graham": {"embedding": [0.1]}},
                              "voices": {"embry": {"embedding": [0.2]}}}))
    monkeypatch.setattr(vr, "_embed", lambda ref: [0.5])
    monkeypatch.setattr(vr, "AGENTS", {"alex": {"wake": ["alex"], "voice_ref": rp}})
    reg = vr.enroll_all(rp)
    assert "graham" in reg["humans"] and "embry" in reg["voices"] and "alex" in reg["agents"]


def test_channel_voiceprint_replaces_clean_reference_only_on_that_channel():
    reg = {"agents": {"a": {"embedding": [1.0, 0.0]}}, "humans": {"h": {"embedding": [0.0, 1.0]}},
           "channels": {"mic": {"a": {"embedding": [0.6, 0.8]}}}}
    assert vr.all_voices(reg)["a"] == [1.0, 0.0]
    mic = vr.all_voices(reg, "mic")
    assert mic["a"] == [0.6, 0.8] and mic["h"] == [0.0, 1.0]
    assert vr.all_voices(reg, "none-such")["a"] == [1.0, 0.0]


def test_enroll_all_preserves_channels(tmp_path, monkeypatch):
    import json
    rp = tmp_path / "reg.json"
    rp.write_text(json.dumps({"agents": {}, "channels": {"mic": {"alex": {"embedding": [0.3]}}}}))
    monkeypatch.setattr(vr, "_embed", lambda ref: [0.5])
    monkeypatch.setattr(vr, "AGENTS", {"alex": {"wake": ["alex"], "voice_ref": rp}})
    assert vr.enroll_all(rp)["channels"]["mic"]["alex"]["embedding"] == [0.3]


def test_enroll_channel_records_sources_and_refuses_bad_embeddings(tmp_path, monkeypatch):
    import json, pytest
    rp = tmp_path / "reg.json"
    rp.write_text(json.dumps({"agents": {}}))
    monkeypatch.setattr(vr, "_embed", lambda w: [3.0, 4.0])
    reg = vr.enroll_channel("mic", {"alex": [tmp_path / "alex_1.wav"]}, rp)
    e = reg["channels"]["mic"]["alex"]
    assert e["sources"] == ["alex_1.wav"] and abs(e["embedding"][0] - 0.6) < 1e-9
    monkeypatch.setattr(vr, "_embed", lambda w: [0.0, 0.0])
    with pytest.raises(SystemExit):
        vr.enroll_channel("mic", {"jordan": [tmp_path / "j.wav"]}, rp)
    monkeypatch.setattr(vr, "_embed", lambda w: [float("nan"), 1.0])
    with pytest.raises(SystemExit):
        vr.enroll_channel("mic", {"jordan": [tmp_path / "j.wav"]}, rp)
    assert "jordan" not in json.loads(rp.read_text()).get("channels", {}).get("mic", {})
