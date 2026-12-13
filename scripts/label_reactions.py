#!/usr/bin/env python3
"""Label a reaction by what the listener said, deterministically, with no model in the loop.

Item 349. Item 348 made a reaction carry words; nothing read them. This classifies a stored reaction's
transcript into a small closed set and records WHICH RULE fired, so a label can be argued with instead
of trusted:

    continues   the listener stayed on the speaker's topic
    questions   they asked something back
    redirects   they moved the conversation somewhere else
    dismisses   they closed it down

Rules are ordered and explicit; a transcript that matches none stays UNLABELLED. There is deliberately
no catch-all: forcing a row into "continues" because nothing else matched would make the distribution
look meaningful when it is only the shape of the default.

    label_reactions.py apply [--dry-run]     # label stored reactions, verify by read-back
    label_reactions.py report                # distribution + every singly-occurring label listed
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass

DAEMON = "http://127.0.0.1:8601"
COLLECTION = "voice_turns"


@dataclass(frozen=True)
class Rule:
    label: str
    rule_id: str
    pattern: str


# Ordered: the first rule whose pattern matches wins, and the rule id is stored with the label.
RULES: tuple[Rule, ...] = (
    Rule("dismisses", "dismiss.negation-open",
         r"^\s*(no|nope|nah|not really|never|stop|don't|do not|i don't|that's not)\b"),
    Rule("dismisses", "dismiss.closing-phrase",
         r"\b(doesn't matter|whatever|forget it|not interested|no thanks|drop it)\b"),
    Rule("questions", "question.interrogative-open",
         r"^\s*(what|why|how|when|where|who|which|do|did|does|is|are|was|were|can|could|would|should|"
         r"will|have|has|any)\b"),
    # A tag question invites agreement ("..., isn't it?"); it is not a question back. Measured on the
    # only real transcript in the corpus, which the plain question-mark rule mislabelled as questions.
    Rule("continues", "continue.tag-invites-agreement",
         r"\b(isn'?t it|doesn'?t it|aren'?t they|don'?t you|won'?t it)\s*\?"),
    Rule("questions", "question.mark",
         r"\?(?=\s|$)"),
    Rule("redirects", "redirect.topic-shift",
         r"\b(but|however|actually|instead|anyway|let's|let us|what about|speaking of|"
         r"by the way|another thing)\b"),
    Rule("continues", "continue.agreement-open",
         r"^\s*(yeah|yes|right|exactly|true|ok|okay|sure|and|then|so|because)\b"),
    Rule("continues", "continue.adds-detail",
         r"\b(and|then|because|which|so that|also|too|same)\b"),
)

_COMPILED = tuple((r, re.compile(r.pattern, re.IGNORECASE)) for r in RULES)


def classify(transcript: str | None) -> tuple[str | None, str | None]:
    """Return (label, rule_id) or (None, None) when nothing matches."""
    if not transcript or not transcript.strip():
        return None, None
    text = transcript.strip()
    for rule, rx in _COMPILED:
        if rx.search(text):
            return rule.label, rule.rule_id
    return None, None


def _post(path: str, payload: dict) -> dict:
    req = urllib.request.Request(DAEMON + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def _query() -> list[dict]:
    aql = """
FOR t IN @@coll
  FILTER t.schema == "chatterbox.voice_turn.v1"
  FILTER t.reaction != null AND t.reaction.transcript != null
  RETURN {turn_id: t.turn_id, transcript: t.reaction.transcript, gap_s: t.reaction.gap_s,
          label: t.reaction.label, label_rule: t.reaction.label_rule, doc: t}
"""
    resp = _post("/query", {"aql": aql, "bind_vars": {"@coll": COLLECTION}})
    return resp.get("documents") or []


def cmd_apply(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    rows = _query()
    if not rows:
        print(json.dumps({"labelled": 0, "reason": "no stored reactions carry a transcript yet"},
                         indent=2))
        return 1

    changed = 0
    unlabelled = []
    for row in rows:
        label, rule_id = classify(row.get("transcript"))
        if label is None:
            unlabelled.append(row["turn_id"])
        if args.dry_run or (label == row.get("label") and rule_id == row.get("label_rule")):
            continue
        doc = {k: v for k, v in row["doc"].items() if not k.startswith("_") or k == "_key"}
        reaction = dict(doc.get("reaction") or {})
        reaction["label"] = label
        reaction["label_rule"] = rule_id
        doc["reaction"] = reaction
        stored = _post("/store", {"collection": COLLECTION, "document": doc})
        # Verify the effect rather than trusting the store response.
        check = _query()
        now = next((r for r in check if r["turn_id"] == row["turn_id"]), None)
        if not now or now.get("label") != label:
            print(f"{row['turn_id']}: label did not take ({json.dumps(stored)[:160]})",
                  file=sys.stderr)
            return 2
        changed += 1
        # stderr, not stdout: this progress line used to be printed immediately before the JSON document, so
        # anything parsing stdout (the corpus receipt) got "turn: redirects (...)" followed by JSON and failed
        # with "Expecting value: line 1 column 1" (measured 2026-12-12). A tool that prints JSON on stdout prints
        # ONLY JSON on stdout.
        print(f"{row['turn_id']}: {label or 'unlabelled'} ({rule_id or 'no rule matched'})", file=sys.stderr)
    print(json.dumps({"rows_with_transcript": len(rows), "labels_written": changed,
                      "unlabelled": unlabelled, "dry_run": args.dry_run}, indent=2))
    return 0


def cmd_report(argv: list[str]) -> int:
    argparse.ArgumentParser().parse_args(argv)
    rows = _query()
    if not rows:
        print(json.dumps({"status": "no transcripts stored yet"}, indent=2))
        return 1
    counts: dict[str, int] = {}
    for row in rows:
        label, rule_id = classify(row.get("transcript"))
        key = f"{label or 'unlabelled'} [{(rule_id or 'none')}]"
        counts[key] = counts.get(key, 0) + 1
    singles = [k for k, v in counts.items() if v == 1]
    print(json.dumps({"rows": len(rows), "distribution": counts, "single_row_labels": singles,
                      "distinct_labels": len(counts),
                      "note": ("labels resting on one row are listed so a distribution cannot hide a "
                               "classifier that fires once")}, indent=2))
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in {"apply", "report"}:
        print("usage: label_reactions.py {apply|report}", file=sys.stderr)
        return 2
    return cmd_apply(argv[1:]) if argv[0] == "apply" else cmd_report(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
