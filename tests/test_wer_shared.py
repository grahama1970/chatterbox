"""The score on the row and the score the gate uses must be the same arithmetic.

Item 363. Before this, WER existed only inside scripts/measure_wer.py runs in a file under /tmp, so a stored
transcript said nothing about whether it was right. Now scripts/wer.py is the only implementation, and the row
carries content_wer plus the hash of the reference it was computed against.

These tests:
  * recompute WER independently (full-matrix DP written here, not imported) and require identical scores;
  * fail if a second copy of the WER logic appears in a script, which is how the two numbers would drift apart;
  * pin the reference hash, so a score always names what it was scored against.
"""
from __future__ import annotations

import math
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import wer as shared  # noqa: E402


def independent_wer(reference: str, hypothesis: str) -> float:
    """Full-matrix Levenshtein over normalised words, written without reference to scripts/wer.py."""
    def words(text: str) -> list[str]:
        text = re.sub(r"\[[a-z ]+\]", " ", (text or "").lower())
        text = re.sub(r"[^a-z0-9' ]+", " ", text)
        return text.split()

    r, h = words(reference), words(hypothesis)
    if not r:
        return 1.0
    grid = [[0] * (len(h) + 1) for _ in range(len(r) + 1)]
    for i in range(len(r) + 1):
        grid[i][0] = i
    for j in range(len(h) + 1):
        grid[0][j] = j
    for i in range(1, len(r) + 1):
        for j in range(1, len(h) + 1):
            cost = 0 if r[i - 1] == h[j - 1] else 1
            grid[i][j] = min(grid[i - 1][j] + 1, grid[i][j - 1] + 1, grid[i - 1][j - 1] + cost)
    return grid[len(r)][len(h)] / len(r)


CASES = [
    ("the kettle is on the counter", "the kettle is on the counter"),
    ("the kettle is on the counter", "the kettle is on the table"),
    ("the kettle is on the counter and the tea is ready",
     "the kettle is on the counter and the tea is nearly ready"),
    ("Right, that's the whole point, isn't it?",
     "right that is the whole point isn't it"),
    ("[sigh] We shipped it on Tuesday.", "we shipped it on tuesday"),
    ("one two three four five", "one two three"),
    ("", "anything at all"),
    ("Only a reference", ""),
]


def test_shared_wer_matches_an_independent_implementation():
    for ref, hyp in CASES:
        expected = independent_wer(ref, hyp)
        got = shared.wer(ref, hyp)
        assert math.isclose(got, expected, rel_tol=0, abs_tol=1e-12), (ref, hyp, got, expected)


def test_no_second_wer_implementation_exists_in_the_scripts():
    """Two copies of this arithmetic is exactly how a row's score and a claim about it drift apart."""
    offenders = []
    for path in sorted(SCRIPTS.glob("*.py")):
        if path.name == "wer.py":
            continue
        text = path.read_text()
        if re.search(r"^def (norm_words|wer)\(", text, re.M):
            offenders.append(path.name)
    assert not offenders, f"WER reimplemented outside scripts/wer.py: {offenders}"


def test_measure_wer_uses_the_shared_functions():
    text = (SCRIPTS / "measure_wer.py").read_text()
    assert "from wer import" in text
    assert "def wer(" not in text


def test_detect_computes_and_forwards_the_score():
    text = (SCRIPTS / "reaction_capture.py").read_text()
    assert "--reference-text" in text
    assert "content_wer" in text and "reference_sha256" in text
    # The score must never be invented when there is no transcript.
    assert 'result["content_wer"] = None' in text


def test_row_schema_carries_the_score_and_its_reference():
    text = (SCRIPTS / "reaction_log.py").read_text()
    assert "content_wer: float | None = None" in text
    assert "reference_sha256: str | None = None" in text
    assert '"--content-wer"' in text and '"--reference-sha256"' in text


def test_reference_hash_is_stable_and_names_the_reference():
    a = shared.reference_sha256("the kettle is on the counter")
    b = shared.reference_sha256("the kettle is on the counter")
    c = shared.reference_sha256("the kettle is on the table")
    assert a == b and a != c
    assert len(a) == 64 and re.fullmatch(r"[0-9a-f]{64}", a)


def test_empty_reference_cannot_be_scored_as_perfect():
    """An empty reference would score 0.0 under a naive implementation, claiming perfection from nothing."""
    assert shared.wer("", "some confident words") == 1.0


def test_shell_scripts_do_not_inline_their_own_wer():
    """An independent review (2026-12-12) found human_reply_drill.sh carried a third copy; the scan only
    looked at *.py, so the duplicate was invisible to this very test."""
    import pathlib
    offenders = []
    for path in sorted((pathlib.Path(__file__).resolve().parent.parent / "scripts").glob("*.sh")):
        text = path.read_text()
        if "def wer(" in text or "levenshtein" in text.lower():
            offenders.append(path.name)
    assert offenders == [], f"these shell scripts inline their own WER: {offenders}"
