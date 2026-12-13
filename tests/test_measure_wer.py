"""measure_wer must still run after its WER moved into scripts/wer.py.

Item 372. Item 363 deleted this harness's private norm_words/wer and made it import the shared module so the gate,
the stored row and this harness cannot drift. Nothing exercised the harness itself, so the refactor was checked by
an import line and nothing else.

Two halves, tested separately and labelled honestly:
  scoring half  - score_only(pairs)  runs anywhere; distribution arithmetic is asserted here
  playback half - run_case(...)      needs the speaker rig; it is NOT exercised by these tests and this file says so
"""
from __future__ import annotations

import json
import pathlib
import statistics
import sys

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import measure_wer as mw  # noqa: E402
import wer as shared_wer  # noqa: E402


PAIRS = [
    {"label": "clean", "reference": "the kettle is on the counter, not the stove",
     "hypothesis": "the kettle is on the counter not the stove"},
    {"label": "substituted", "reference": "i would keep going, the daft part is the waiting",
     "hypothesis": "i would keep going the draft part is the waiting"},
]


def test_the_harness_scores_with_the_shared_implementation():
    """Not "it imports wer" - the same OBJECT, so a future private copy cannot slip back in."""
    assert mw.wer is shared_wer.wer
    assert mw.norm_words is shared_wer.norm_words


def test_score_only_matches_an_independent_computation():
    out = mw.score_only(PAIRS)
    for case, pair in zip(out["cases"], PAIRS):
        independent = shared_wer.wer(pair["reference"], pair["hypothesis"])
        assert case["wer"] == round(independent, 3), case
    scores = [c["wer"] for c in out["cases"]]
    assert out["median_wer"] == round(statistics.median(scores), 3)
    assert out["worst_wer"] == round(max(scores), 3)
    assert out["scored"] == 2


def test_score_only_says_which_half_it_measured():
    """The report must not let a scoring run look like a room measurement."""
    out = mw.score_only(PAIRS)
    assert out["measured"]["playback"].startswith("NOT EXERCISED")
    assert "live" in out["measured"]["scoring"]
    assert out["mode"] == "score_only"


def test_the_decision_rule_uses_the_median_and_names_the_bar():
    usable = mw.score_only([{"reference": "a b c", "hypothesis": "a b c"}] * 2)
    assert usable["median_wer"] == 0.0 and usable["decision"] == "transcripts usable"
    unusable = mw.score_only([{"reference": "a b c d", "hypothesis": "x y z w"}] * 2)
    assert unusable["decision"] == "room path yields measurements without reliable content"
    assert usable["bar"] == unusable["bar"] == 0.25


def test_an_empty_pair_file_does_not_claim_a_verdict():
    out = mw.score_only([])
    assert out["scored"] == 0
    assert out["median_wer"] is None and out["decision"] is None


def test_hardware_mode_still_requires_a_sink_and_a_source(tmp_path):
    """The playback half is hardware-only; invoking it without the rig must fail loudly, not silently score."""
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([{"wav": "/nonexistent.wav", "ref": "x", "label": "x"}]))
    import contextlib
    import io
    err = io.StringIO()
    rc = 0
    with contextlib.redirect_stderr(err):
        try:
            mw.main(["--cases", str(cases)])
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else 2
    assert rc != 0
    assert "--sink" in err.getvalue() or "--score-only" in err.getvalue()


def test_score_only_reads_a_pairs_file_end_to_end(tmp_path, capsys):
    path = tmp_path / "pairs.json"
    path.write_text(json.dumps(PAIRS))
    rc = mw.main(["--score-only", str(path)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "score_only" and out["scored"] == 2
