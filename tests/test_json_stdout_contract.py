"""Machine-readable output is a property, checked once, not a bug fixed three times.

Item 360. The same defect class was introduced and repaired three separate times on 2026-12-12:
  - reaction_log.py sliced its own query JSON with [:6000], so any payload over 6 KB was invalid;
  - label_reactions.py printed "turn: redirects (...)" on stdout immediately before its JSON document;
  - the corpus receipt builder died on both, and reported "Expecting value: line 1 column 1".
Each fix was local. These tests state the property for every tool that emits JSON, and they are written so
they FAIL if the defect returns - the checker is exercised against a sliced payload and against a stray
progress line, not merely against today's clean output.
"""
from __future__ import annotations

import ast
import json
import pathlib
import subprocess
import sys
import tempfile

import pytest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
PY = sys.executable
WATCH_LOG = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl")
RECEIPT = pathlib.Path("/tmp/spyke-voice-row/spyke-row-a.receipt.json")


class NotJSON(AssertionError):
    pass


def parse_stdout(stdout: str) -> dict:
    """The checker. Anything on stdout that is not one complete JSON document fails here."""
    text = stdout.strip()
    if not text:
        raise NotJSON("stdout was empty; a JSON-emitting command must print a document")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        head = text[:120].replace("\n", "\\n")
        raise NotJSON(f"stdout is not one JSON document ({exc}); first 120 chars: {head}") from None


def run(*args: str, allow_rc: tuple[int, ...] = (0, 1)) -> tuple[dict, str, int]:
    proc = subprocess.run([PY, *map(str, args)], capture_output=True, text=True, timeout=300)
    parsed = parse_stdout(proc.stdout)          # raises before any rc tolerance can hide bad output
    assert proc.returncode in allow_rc, (proc.returncode, proc.stdout[-300:], proc.stderr[-300:])
    return parsed, proc.stdout, proc.returncode


# --- the checker must detect the two defects it exists for -------------------------------------------------

def test_checker_rejects_a_truncated_payload():
    big = json.dumps({"rows": [{"turn_id": f"t{i}", "sha256": "a" * 64} for i in range(400)]}, indent=2)
    assert len(big) > 6000
    parse_stdout(big)                            # the whole document is fine
    with pytest.raises(NotJSON):
        parse_stdout(big[:6000])                 # the [:6000] slice is not


def test_checker_rejects_a_progress_line_before_the_json():
    line = "cycle-20261212T175955: redirects (redirect.topic-shift)\n" + json.dumps({"ok": True})
    with pytest.raises(NotJSON):
        parse_stdout(line)


def test_no_script_slices_a_printed_json_document():
    """Static guard: print(json.dumps(...)[:N]) is the exact shape that broke the receipt."""
    offenders = []
    for path in sorted(SCRIPTS.glob("*.py")):
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "print" and node.args):
                continue
            arg = node.args[0]
            if (isinstance(arg, ast.Subscript) and isinstance(arg.value, ast.Call)
                    and isinstance(arg.value.func, ast.Attribute)
                    and arg.value.func.attr == "dumps"
                    and getattr(arg.value.func.value, "id", "") == "json"):
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, f"printed JSON is sliced (invalid beyond the slice): {offenders}"


# --- every tool that emits JSON, subcommand by subcommand --------------------------------------------------

def test_reaction_log_query_round_trips_a_payload_over_6kb():
    if not WATCH_LOG.is_file():
        pytest.skip("no corpus daemon in this environment")
    parsed, stdout, _ = run(SCRIPTS / "reaction_log.py", "query", "--reaction-only", "--k", "40")
    assert "rows" in parsed
    # The >6 KB case is the one the [:6000] slice destroyed. If the corpus is small today, the checker tests
    # above still prove the class is detected; this test proves the real path emits whole documents.
    if len(stdout) > 6000:
        assert parsed["matched"] == len(parsed["rows"])


def run_refusable(*args: str) -> tuple[dict | None, int, str]:
    """A refusing command may print nothing on stdout - but if it prints, it prints one JSON document.

    Measured 2026-12-12: forget on an unknown turn refuses on stderr with exit 2, which is correct; the first
    version of this test demanded JSON on stdout even for refusals and thereby failed a correct command.
    """
    proc = subprocess.run([PY, *map(str, args)], capture_output=True, text=True, timeout=300)
    if proc.returncode == 0:
        return parse_stdout(proc.stdout), proc.returncode, proc.stderr
    # A refusal may be machine-readable (JSON on stdout, exit != 0 - what forget does: found true,
    # deleted false) or a human message on stderr with nothing on stdout. Prose on STDOUT is the defect.
    if proc.stdout.strip():
        parsed = parse_stdout(proc.stdout)
        return parsed, proc.returncode, proc.stderr
    assert proc.stderr.strip(), "a refusal must say why, on stderr or as JSON on stdout"
    return None, proc.returncode, proc.stderr


def test_reaction_log_write_paths_emit_only_json():
    if not RECEIPT.is_file():
        pytest.skip(f"UNCHECKED: receipt fixture missing ({RECEIPT}); write paths not exercised")
    turn = "json-contract-check"
    try:
        recorded, rc_r, err_r = run_refusable(SCRIPTS / "reaction_log.py", "record", "--receipt", RECEIPT,
                                              "--persona", "spyke", "--turn-id", turn)
        if rc_r == 0:
            assert isinstance(recorded, dict)
        attached, rc_a, err_a = run_refusable(SCRIPTS / "reaction_log.py", "attach", "--turn-id", turn,
                                              "--gap-s", "1.5", "--reply-rms", "0.02", "--reply-zcr", "0.05")
        if rc_a == 0:
            assert isinstance(attached, dict)
        stats, _, _ = run(SCRIPTS / "reaction_log.py", "stats", allow_rc=(0, 1))
        assert isinstance(stats, dict)
    finally:
        # Clean up through the tool itself, and require THAT to be parseable too.
        forgotten, rc_f, _ = run_refusable(SCRIPTS / "reaction_log.py", "forget", "--turn-id", turn)
        if rc_f == 0:
            assert isinstance(forgotten, dict)


def test_label_reactions_emits_only_json():
    dry, _, _ = run(SCRIPTS / "label_reactions.py", "apply", "--dry-run", allow_rc=(0, 1))
    assert isinstance(dry, dict)
    rep, _, _ = run(SCRIPTS / "label_reactions.py", "report", allow_rc=(0, 1))
    assert isinstance(rep, dict)


def test_play_watcher_report_emits_only_json():
    fh = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    fh.write(json.dumps({"playbacks_in_session": 1, "reaction_present": True,
                         "reply_classification": "reply_measured", "at": "2026-12-12T00:00:00-05:00"}) + "\n")
    fh.close()
    try:
        report, _, _ = run(SCRIPTS / "play_watcher.py", "--report", "--log", fh.name)
        assert "counts" in report and "rates" in report
    finally:
        pathlib.Path(fh.name).unlink(missing_ok=True)


def test_reaction_capture_detect_emits_only_json():
    captures = sorted(pathlib.Path("/tmp/wer").glob("gate_hi.wav"))
    if not captures:
        pytest.skip("no capture fixture available; detect output not exercised here")
    out, _, _ = run(SCRIPTS / "reaction_capture.py", "detect", "--capture", captures[0],
                    "--playback-end-s", "8.52", "--latency-s", "0.218", allow_rc=(0, 1))
    assert "reaction_present" in out
