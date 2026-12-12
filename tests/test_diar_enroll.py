#!/usr/bin/env python3
"""`diar_enroll` refuses a request before it loads a model.

The failure these tests prevent: a caller with no enrollment list (or a malformed
one) got either a misattribution from an arbitrary centroid or a traceback. Both are
worse than a named refusal, and the refusal must work on a machine that does not even
have sherpa-onnx installed — so validation happens before any import of it.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "diar_enroll.py"
PY_BIN = sys.executable


def run(*args: str):
    return subprocess.run([PY_BIN, str(SCRIPT), "attribute", *args],
                          capture_output=True, text=True, timeout=120)


def test_no_enrollment_is_refused():
    proc = run("--audio", "/nonexistent.wav")
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "at least one --enroll" in proc.stderr


def test_malformed_enrollment_is_refused():
    proc = run("--audio", "/nonexistent.wav", "--enroll", "alex")
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "NAME=PATH" in proc.stderr


def test_empty_name_or_path_is_refused():
    proc = run("--audio", "/nonexistent.wav", "--enroll", "=/tmp/x.wav")
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "non-empty NAME and PATH" in proc.stderr


def test_missing_audio_is_refused_not_a_traceback():
    proc = run("--audio", "/nonexistent.wav", "--enroll", "a=/tmp/x.wav")
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "not found" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_stream_requires_enrollment():
    proc = subprocess.run([PY_BIN, str(SCRIPT), "stream", "--audio", "/nonexistent.wav"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "at least one --enroll" in proc.stderr


def test_stream_refuses_missing_audio():
    proc = subprocess.run([PY_BIN, str(SCRIPT), "stream", "--audio", "/nonexistent.wav",
                           "--enroll", "a=/nonexistent.wav"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "not found" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_stream_explains_the_container_owned_socket():
    """The RTSTT tap is mode 660 and container-owned; the refusal must say so."""
    src = SCRIPT.read_text()
    assert "container-owned" in src and "namespace" in src, \
        "the socket refusal must name the cause and the fix, not just fail"


def test_stream_refuses_zero_window():
    proc = subprocess.run([PY_BIN, str(SCRIPT), "stream", "--audio", "/nonexistent.wav",
                           "--enroll", "a=/nonexistent.wav", "--window-seconds", "0"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "window-seconds" in proc.stderr


def test_stream_refuses_missing_socket(tmp_path):
    clip = tmp_path / "clip.wav"
    clip.write_bytes(b"RIFF")
    proc = subprocess.run([PY_BIN, str(SCRIPT), "stream", "--socket", "/tmp/definitely-absent.sock",
                           "--enroll", f"a={clip}"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "socket not found" in proc.stderr


def test_attribute_refuses_missing_ground_truth():
    proc = subprocess.run([PY_BIN, str(SCRIPT), "attribute", "--audio",
                           "/tmp/definitely-absent.wav", "--enroll", "a=/nonexistent.wav",
                           "--ground-truth", "/tmp/absent.json"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "not found" in proc.stderr and "Traceback" not in proc.stderr


def test_socket_read_is_bounded_in_bytes_not_only_time():
    src = SCRIPT.read_text()
    assert "max_bytes = int(SR * PCM16_BYTES_PER_SAMPLE * seconds)" in src
    assert "min(65536, max_bytes - len(buf))" in src, \
        "recv must be capped so a fast tap cannot grow the buffer without limit"


def test_split_threshold_out_of_range_is_refused():
    proc = subprocess.run([PY_BIN, str(SCRIPT), "attribute", "--audio", "/nonexistent.wav",
                           "--enroll", "a=/nonexistent.wav", "--split-change-threshold", "0"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "split-change-threshold" in proc.stderr


def test_split_win_shorter_than_hop_is_refused():
    proc = subprocess.run([PY_BIN, str(SCRIPT), "attribute", "--audio", "/nonexistent.wav",
                           "--enroll", "a=/nonexistent.wav", "--split-change-threshold", "0.8",
                           "--split-hop", "0.7", "--split-win", "0.3"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "--split-win" in proc.stderr


def test_negative_accept_delta_is_refused():
    proc = subprocess.run([PY_BIN, str(SCRIPT), "attribute", "--audio", "/nonexistent.wav",
                           "--enroll", "a=/nonexistent.wav", "--split-accept-delta", "-0.1"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert "split-accept-delta" in proc.stderr


def test_smoothing_is_off_unless_asked():
    """Default behaviour must not silently rewrite labels."""
    src = SCRIPT.read_text()
    assert 'a.add_argument("--min-margin", type=float, default=None' in src
    assert 'a.add_argument("--smooth", action="store_true"' in src
    assert 'a.add_argument("--split-accept-delta", type=float, default=None' in src


def test_smoothing_only_borrows_from_a_confident_neighbour():
    """Reviewer finding F1: a merely 'less unsure' neighbour must not lend its label."""
    src = SCRIPT.read_text()
    assert "Only a CONFIDENT neighbour may lend its label" in src
    assert 'if cand["margin"] is not None and cand["margin"] >= args.min_margin:' in src
    # the old fallback that propagated low-confidence labels must be gone
    assert 'if cand["margin"] is not None and cand["margin"] > (row["margin"] or 0):' not in src


def test_selector_requires_both_signals():
    """The measured boundary: long regions alone split fxnwf (which gets worse), and
    instability alone splits clips whose regions are already short and correct."""
    src = SCRIPT.read_text()
    assert 'a.add_argument("--auto-split-metric", choices=["mean_region", "instability"]' in src
    assert 'a.add_argument("--auto-split-min-instability", type=float, default=0.20' in src
    assert "mean_region > args.auto_split_max_mean_region" in src
    assert "instability > args.auto_split_min_instability" in src
    assert "def _region_instability(" in src


def test_selector_defaults_match_the_fitted_boundary():
    src = SCRIPT.read_text()
    # dxbbt: 17.2 s mean region / 0.306 instability -> must split
    # fxnwf:  5.7 s mean region / 0.202 instability -> must NOT split
    assert 'a.add_argument("--auto-split-max-mean-region", type=float, default=15.0' in src


def test_old_single_signal_rule_is_still_selectable():
    src = SCRIPT.read_text()
    assert 'if args.auto_split_metric == "instability":' in src
    assert "else:\n            do_split = mean_region > args.auto_split_max_mean_region" in src
