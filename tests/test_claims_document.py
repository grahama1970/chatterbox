"""CLAIMS.md must resolve, not merely sound confident.

Item 362. The lane's claim is now much smaller than its ledger suggests, and a reader needs it in one place.
That only helps if the page cannot rot: every file, test and receipt it cites is checked here, so a claim whose
evidence disappears fails the suite instead of sitting in prose looking proven.
"""
from __future__ import annotations

import json
import pathlib
import re

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
CLAIMS = ROOT / "CLAIMS.md"

# Backticked spans that look like a path a reviewer could open.
PATH_RE = re.compile(r"`([^`\s]+)`")


def cited_spans(text: str) -> list[str]:
    out = []
    for span in PATH_RE.findall(text):
        if span.startswith(("tests/", "scripts/", "/mnt/", "./")) or span.endswith(
                (".py", ".json", ".jsonl", ".md", ".sh", ".wav")):
            out.append(span)
    return out


def test_claims_document_exists_and_has_the_four_sections():
    assert CLAIMS.is_file(), "CLAIMS.md is missing"
    text = CLAIMS.read_text()
    for heading in ("## 1. Measured and proven", "## 2. Measured, with its boundary stated",
                    "## 3. Not measured", "## 4. Refuted and dropped"):
        assert heading in text, f"missing section: {heading}"


def test_every_cited_path_still_exists():
    text = CLAIMS.read_text()
    missing, checked = [], []
    for span in cited_spans(text):
        target, _, node = span.partition("::")
        path = pathlib.Path(target) if target.startswith("/") else (ROOT / target)
        if not path.exists():
            missing.append(span)
            continue
        checked.append(span)
        if node:                                  # a cited test function must exist in that file
            assert path.suffix == ".py", f"{span}: node id on a non-python file"
            body = path.read_text()
            assert re.search(rf"^def {re.escape(node)}\(", body, re.M), \
                f"{span}: cited test function not found in {target}"
    assert not missing, f"CLAIMS.md cites paths that no longer exist: {missing}"
    assert len(checked) >= 8, f"only {len(checked)} citations checked; the page should cite its evidence"


def test_claims_does_not_cite_the_volatile_tmp_tree():
    """A path under /tmp exists today and vanishes on reboot; citing one makes the page expire silently."""
    bad = [s for s in cited_spans(CLAIMS.read_text()) if s.startswith("/tmp/")]
    assert not bad, f"CLAIMS.md cites volatile /tmp paths: {bad}"


def test_the_restated_claim_is_present():
    """Item 359's honest restatement must live at the top level of the page, not only inside a ledger entry."""
    text = CLAIMS.read_text()
    assert "measures playbacks, not reactions" in text


# --- item 371: quoted numbers must match the frozen snapshot ------------------------------------------------

SNAPSHOT_RE = re.compile(r"```json claims-snapshot\n(.*?)```", re.S)
FIXTURE = HERE / "fixtures" / "cycle_report_20261212.json"


def _claims_snapshot() -> dict:
    m = SNAPSHOT_RE.search(CLAIMS.read_text())
    assert m, "CLAIMS.md has no ```json claims-snapshot block"
    return json.loads(m.group(1))


def test_claims_snapshot_is_valid_json_and_cites_its_fixture():
    assert _claims_snapshot(), "empty snapshot"
    text = CLAIMS.read_text()
    assert "tests/fixtures/cycle_report_20261212.json" in text, "the snapshot must name the fixture it mirrors"


def test_claims_snapshot_numbers_match_the_fixture():
    """A stale number in prose is the defect; the fixture is frozen so new runs do not break the page."""
    snapshot = _claims_snapshot()
    fixture = json.loads(FIXTURE.read_text())
    for key, claimed in snapshot.items():
        assert key in fixture, f"snapshot quotes {key!r}, which the fixture does not carry"
        assert claimed == fixture[key], (
            f"CLAIMS.md quotes {key}: {claimed!r} but the fixture says {fixture[key]!r}")
    # And the fixture must agree with itself on the derivation of the rate.
    rate = fixture["refusal_rate"]
    assert rate["value"] == round(rate["numerator"] / rate["denominator"], 3)


def test_snapshot_covers_every_number_a_reader_would_check():
    snapshot = _claims_snapshot()
    for required in ("refusal_rate", "pre_coding_era", "chain_complete_reconstructed",
                     "runs_without_receipt", "pre_receipt_breakdown"):
        assert required in snapshot, f"snapshot omits {required}"
