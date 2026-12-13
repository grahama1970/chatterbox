"""Word error rate, in one place.

Item 363. The score a row carries and the score the transcript gate reasons about must be the same arithmetic;
two copies of a WER function is how a corpus ends up with numbers that disagree with the claim made about them.
measure_wer.py and reaction_capture.py both import this module.
"""
from __future__ import annotations

import hashlib
import re

TAG_RE = re.compile(r"\[[a-z ]+\]")
NON_WORD_RE = re.compile(r"[^a-z0-9' ]+")


def norm_words(text: str) -> list[str]:
    """Lowercase words with delivery tags and punctuation removed, so WER compares speech, not formatting."""
    text = TAG_RE.sub(" ", (text or "").lower())
    text = NON_WORD_RE.sub(" ", text)
    return [w for w in text.split() if w]


def wer(reference: str, hypothesis: str) -> float:
    """Levenshtein word error rate. An empty reference scores 1.0: nothing can be transcribed correctly."""
    r, h = norm_words(reference), norm_words(hypothesis)
    if not r:
        return 1.0
    prev = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        cur = [i] + [0] * len(h)
        for j in range(1, len(h) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r[i - 1] != h[j - 1]))
        prev = cur
    return prev[len(h)] / len(r)


def reference_sha256(reference: str) -> str:
    """The reference travels as a hash on the row: the text may live with the clip, but the score always has a
    named reference to have been computed against."""
    return hashlib.sha256((reference or "").encode("utf-8")).hexdigest()
