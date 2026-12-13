"""Reconstructing a receipt-less run from its stage files, without inventing anything.

Item 369. Two runs reached stage 5 and never wrote receipt.json. Their outcome IS determinable from the files they
left - but only the fields those files establish, each with its provenance, and a damaged stage file must leave the
run undetermined rather than reconstructed from damaged input.

The real cases on this machine:
  cycle-20261212T180021  5-readback.json intact (10324 B), 4-label.json polluted  -> settled from the readback
  cycle-20261212T175433  5-readback.json truncated at 6001 B by the retired [:6000] cap -> undetermined, file named
"""
from __future__ import annotations

import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import cycle_report as cr  # noqa: E402


def write_run(root: pathlib.Path, name: str, *, record=None, capture=None, detect=None,
              label=None, readback=None, readback_raw=None) -> pathlib.Path:
    run = root / name
    run.mkdir(parents=True)
    for filename, doc in (("1-record.json", record), ("2-capture.json", capture),
                          ("3-detect.json", detect), ("4-label.json", label)):
        if doc is not None:
            (run / filename).write_text(json.dumps(doc))
    if readback_raw is not None:
        (run / "5-readback.json").write_text(readback_raw)
    elif readback is not None:
        (run / "5-readback.json").write_text(json.dumps(readback))
    return run


BASE = {
    "record": {"turn_id": "t-1"},
    "capture": {"clock_measured": True, "recorder_lost_s": 0.084, "playback_end_in_capture_s": 13.851,
                "clicks_detected": 6},
    "detect": {"gap_s": 1.371, "transcript": {"text": "the kettle is on the counter"}, "reaction_present": True},
    "readback": {"rows": [{"turn_id": "t-1", "next_turn": {
        "label": "continues", "label_rule": "continue.tag-invites-agreement",
        "transcript": "the kettle is on the counter", "gap_s": 1.371}}]},
}


def test_reconstruction_matches_the_raw_stage_files_exactly(tmp_path):
    run = write_run(tmp_path, "cycle-a", **BASE)
    rec = cr.reconstruct(run)
    assert rec["outcome"] == "settled_complete", rec
    # Values are the files' own values - compared against a fresh parse, not against the code's memory.
    capture = json.loads((run / "2-capture.json").read_text())
    detect = json.loads((run / "3-detect.json").read_text())
    readback = json.loads((run / "5-readback.json").read_text())
    assert rec["fields"]["clock_measured"] == capture["clock_measured"]
    assert rec["fields"]["recorder_lost_s"] == capture["recorder_lost_s"]
    assert rec["fields"]["playback_end_in_capture_s"] == capture["playback_end_in_capture_s"]
    assert rec["fields"]["gap_s"] == detect["gap_s"]
    assert rec["fields"]["transcript"] == detect["transcript"]["text"]
    assert rec["fields"]["label"] == readback["rows"][0]["next_turn"]["label"]
    # Every reconstructed field names the file it came from.
    for key in rec["fields"]:
        assert key in rec["provenance"], f"{key} has no provenance"


def test_a_truncated_readback_leaves_the_run_undetermined_and_names_the_file(tmp_path):
    big = {"rows": [{"turn_id": "t-1", "next_turn": {"transcript": "x" * 200}}] * 60}
    truncated = json.dumps(big, indent=2)[:6000]      # the retired [:6000] cap, exactly
    assert len(truncated) == 6000
    run = write_run(tmp_path, "cycle-b", **{**BASE, "readback_raw": truncated})
    rec = cr.reconstruct(run)
    assert rec["outcome"] == "undetermined_readback_unusable", rec
    problem = next(p for p in rec["problems"] if p["file"] == "5-readback.json")
    assert problem["bytes"] == pathlib.Path(run / "5-readback.json").stat().st_size
    assert "unparseable" in problem["problem"]


def test_a_polluted_label_file_does_not_stop_the_readback_settling_the_run(tmp_path):
    """cycle-20261212T180021 in miniature: 4-label.json has a progress line before its JSON."""
    run = write_run(tmp_path, "cycle-c", **{**BASE,
                                            "readback_raw": json.dumps(BASE["readback"])})
    (run / "4-label.json").write_text("t-1: redirects (redirect.topic-shift)\n" + json.dumps({"labels_written": 1}))
    rec = cr.reconstruct(run)
    assert rec["outcome"] == "settled_complete", rec
    assert any(p["file"] == "4-label.json" for p in rec["problems"]), "the damaged label file must be reported"


def test_a_run_that_stopped_early_is_not_called_undetermined(tmp_path):
    """A missing stage-5 file means the run stopped; it does not mean we cannot tell what happened."""
    run = write_run(tmp_path, "cycle-d", record=BASE["record"], capture=BASE["capture"],
                    detect={"reaction_present": False, "reason": "nothing voiced"})
    rec = cr.reconstruct(run)
    assert rec["outcome"] == "stopped_after_stage_3", rec   # it did write a detect file
    assert rec["fields"]["clock_measured"] is True


def test_report_separates_settled_stopped_and_undetermined(tmp_path):
    write_run(tmp_path, "cycle-settled", **BASE)
    write_run(tmp_path, "cycle-stopped", record=BASE["record"], capture=BASE["capture"])
    big = {"rows": [{"turn_id": "t-1", "next_turn": {"transcript": "x" * 200}}] * 60}
    write_run(tmp_path, "cycle-undet", **{**BASE, "readback_raw": json.dumps(big, indent=2)[:6000]})
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cr.main(["--root", str(tmp_path), "--json"])
    report = json.loads(buf.getvalue())
    assert report["settled_runs"] == ["cycle-settled"]
    assert report["stopped_runs"] == ["cycle-stopped"]
    assert report["undetermined_runs"] == ["cycle-undet"], report["undetermined_runs"]
    # The undetermined count is DERIVED from the classifications, not asserted separately.
    derived = [r["run"] for r in report["pre_receipt_runs"]
               if str(r["classification"]).startswith("undetermined")]
    assert derived == report["undetermined_runs"]


def test_backfill_writes_only_what_the_files_settle(tmp_path):
    """Item 370: a derived view that never lands is a second source of truth (the item 355 defect)."""
    write_run(tmp_path, "cycle-settle-me", **BASE)
    big = {"rows": [{"turn_id": "t-1", "next_turn": {"transcript": "x" * 200}}] * 60}
    write_run(tmp_path, "cycle-damaged", **{**BASE, "readback_raw": json.dumps(big, indent=2)[:6000]})

    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cr.main(["--root", str(tmp_path), "--json", "--write-reconstructed", "*", "--root-write"])
    assert rc == 0
    out = json.loads(buf.getvalue())
    written = [w["run"] for w in out["written"]]
    skipped = [s["run"] for s in out["skipped"]]
    assert written == ["cycle-settle-me"], written
    assert skipped == ["cycle-damaged"], skipped

    receipt = json.loads((tmp_path / "cycle-settle-me" / "receipt.json").read_text())
    # Marked, with provenance and the files it came from - never mistakable for an original receipt.
    assert receipt["reconstructed"] is True
    assert receipt["provenance"] and receipt["source_files"]
    assert receipt["outcome"] == "settled_complete"
    # The damaged run got no receipt at all.
    assert not (tmp_path / "cycle-damaged" / "receipt.json").exists()
    # The skip reason names the unusable file.
    assert "5-readback.json" in out["skipped"][0]["why"]


def test_backfill_refuses_without_explicit_permission(tmp_path):
    write_run(tmp_path, "cycle-x", **BASE)
    import contextlib, io
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rc = cr.main(["--root", str(tmp_path), "--write-reconstructed", "*"])
    assert rc == 2
    assert "--root-write" in err.getvalue()
    assert not (tmp_path / "cycle-x" / "receipt.json").exists()


def test_report_does_not_count_a_reconstructed_run_twice(tmp_path):
    write_run(tmp_path, "cycle-r", **BASE)
    import contextlib, io
    for _ in range(1):
        with contextlib.redirect_stdout(io.StringIO()):
            cr.main(["--root", str(tmp_path), "--json", "--write-reconstructed", "*", "--root-write"])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cr.main(["--root", str(tmp_path), "--json"])
    report = json.loads(buf.getvalue())
    assert report["runs_with_receipt"] == 1
    assert report["chain_complete"] == 1
    assert report["chain_complete_reconstructed"] == 1
    assert report["chain_complete_original"] == 0
    assert report["pre_receipt_runs"] == [], "a run with a receipt must not also be listed as receipt-less"
