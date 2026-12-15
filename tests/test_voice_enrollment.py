import sys
import pathlib

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import voice_enrollment as ve  # noqa: E402


def test_owner_enrolls_guest_needs_authorization():
    assert ve.may_enroll("graham", False, False)[0]
    assert not ve.may_enroll("guest:jane", False, False)[0]
    assert ve.may_enroll("guest:jane", True, False)[0]
    assert ve.may_enroll("guest:jane", False, True)[0]
    assert not ve.may_enroll("jane", True, True)[0]
    assert not ve.may_enroll("guest:", True, True)[0]


def _v(*xs):
    return list(map(float, xs))


def test_voiceprint_accepts_matching_holdout_and_refuses_failures():
    clips = [_v(1, 0.1, 0), _v(1, 0, 0.1), _v(0.9, 0.1, 0.1)]
    agents = {"alex": _v(0, 1, 0), "jordan": _v(0, 0, 1)}
    ok = ve.build_voiceprint(clips, _v(1, 0.05, 0.05), agents)
    assert ok["ok"] and ok["holdout_score"] > 0.9
    assert not ve.build_voiceprint(clips[:2], _v(1, 0, 0), agents)["ok"]
    bad = ve.build_voiceprint(clips, _v(0, 1, 0), agents)
    assert not bad["ok"] and "holdout" in bad["reason"]
    coll = ve.build_voiceprint(clips, _v(1, 0, 0), {"alex": _v(1, 0.05, 0.05)})
    assert not coll["ok"] and "collides" in coll["reason"]
    assert not ve.build_voiceprint(clips, _v(float("nan"), 0, 0), agents)["ok"]


def test_resolve_request_shape_and_client():
    req = ve.resolve_request("s", "t", "embry", [("graham", "Graham", 0.9)])
    assert req["threshold"] == 0.62 and req["candidates"][0]["source"] == "resemblyzer"

    class R:
        def raise_for_status(self): pass
        def json(self): return {"status": "known"}

    class C:
        def post(self, path, json):
            assert path == "/speaker/resolve" and json is req
            return R()
    assert ve.resolve_speaker(req, client=C())["status"] == "known"


def test_enrollment_memory_shape_is_verbatim_and_refuses_voice_check():
    d = ve.enrollment_memory("embry", "graham", "routine", "Black tea, no sugar, on weekdays.", "s", "t")
    assert d["text"] == d["claim"] == "Black tea, no sugar, on weekdays."
    assert d["source_kind"] == "session" and d["author"] == "human" and d["synthetic"] is False
    assert d["tags"] == ["speaker:graham", "user:graham", "memory:routine"]
    with pytest.raises(ValueError):
        ve.enrollment_memory("embry", "graham", "voice_check", "a cup", "s", "t")
    with pytest.raises(ValueError):
        ve.enrollment_memory("embry", "graham", "identity", "  ", "s", "t")
