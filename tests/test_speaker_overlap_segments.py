"""Item 462 overlap labelling, replayed from real chatterbox renders (fixtures: jordan wake, alex line with jordan
mixed in from 4.5 s; and a single-speaker jordan turn). Uses the enrolled registry, so it is a live-model test."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import speaker_producer as sp  # noqa: E402
import voice_registry as vr  # noqa: E402

FX = pathlib.Path(__file__).resolve().parent / "fixtures" / "speaker"


def test_overlap_turn_is_labelled_with_both_speakers_in_order():
    seg = sp.segments(FX / "overlap_jordan_alex.wav", vr.load_or_enroll())
    overlaps = [s for s in seg if s["kind"] == "overlap"]
    assert len(overlaps) == 1 and overlaps[0]["speakers"] == ["alex", "jordan"]
    assert seg[-1]["kind"] == "speaker" and seg[-1]["speakers"] == ["jordan"]


def test_single_speaker_turn_has_no_overlap():
    seg = sp.segments(FX / "jordan_single.wav", vr.load_or_enroll())
    assert not [s for s in seg if s["kind"] == "overlap"]
    assert {w for s in seg for w in s["speakers"]} == {"jordan"}


def test_segments_are_contiguous_and_cover_the_clip():
    seg = sp.segments(FX / "overlap_jordan_alex.wav", vr.load_or_enroll())
    assert seg[0]["start_s"] == 0.0 and abs(seg[-1]["end_s"] - 9.22) < 0.01
    assert all(a["end_s"] == b["start_s"] for a, b in zip(seg, seg[1:]))


def test_short_clip_and_single_enrolled_voice(tmp_path):
    import wave
    reg = vr.load_or_enroll()
    with wave.open(str(FX / "jordan_single.wav")) as w:
        p, sr = w.getparams(), w.getframerate()
        raw = w.readframes(sr)  # 1.0 s, shorter than one window
    short = tmp_path / "short.wav"
    with wave.open(str(short), "wb") as o:
        o.setparams(p)
        o.writeframes(raw)
    seg = sp.segments(short, reg)
    assert seg and abs(seg[-1]["end_s"] - 1.0) < 0.01
def test_single_enrolled_voice_is_confident(monkeypatch):
    monkeypatch.setattr(sp.vr, "identify", lambda *a, **k: {"scores": {"jordan": 0.9}})
    seg = sp.segments(FX / "jordan_single.wav", {})
    assert seg == [{"start_s": 0.0, "end_s": seg[-1]["end_s"], "kind": "speaker", "speakers": ["jordan"]}]
