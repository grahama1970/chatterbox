#!/usr/bin/env python3
"""Labels must trace to a rule, and a sentence that matches no rule must stay unlabelled.

The failure this prevents: a catch-all "continues" that makes every row look classified, so the
distribution reports the shape of the default instead of the shape of the corpus.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import label_reactions as lr  # noqa: E402


def test_a_question_mark_is_labelled_questions_with_its_rule():
    label, rule = lr.classify("Why did that happen?")
    assert label == "questions" and rule == "question.interrogative-open"


def test_a_tag_question_invites_agreement_rather_than_asking_back():
    """Measured on the only real transcript in the corpus, which a plain ? rule mislabelled."""
    label, rule = lr.classify("Right, that's the whole point, isn't it? You build the thing.")
    assert label == "continues" and rule == "continue.tag-invites-agreement"


def test_a_dismissal_opens_with_negation():
    label, rule = lr.classify("No, that is not what I meant.")
    assert label == "dismisses" and rule == "dismiss.negation-open"


def test_a_redirect_marks_a_topic_shift():
    label, rule = lr.classify("Sure, but we should talk about the deadline instead.")
    assert label == "redirects" and rule == "redirect.topic-shift"


def test_a_neutral_sentence_stays_unlabelled():
    """No catch-all: silence in the taxonomy is a result, not a row to fill."""
    label, rule = lr.classify("The kettle is on the counter.")
    assert label is None and rule is None


def test_an_empty_transcript_is_unlabelled():
    assert lr.classify(None) == (None, None)
    assert lr.classify("   ") == (None, None)


def test_rule_order_is_the_contract_dismissal_wins_over_continuation():
    # starts with "no" (dismisses) even though it also contains "and" (continue.adds-detail)
    label, rule = lr.classify("No and that is final.")
    assert label == "dismisses" and rule == "dismiss.negation-open"
