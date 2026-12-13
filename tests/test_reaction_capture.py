#!/usr/bin/env python3
"""The reply detector reports what the capture contains, and refuses what it cannot measure.

The failure these prevent is a fabricated reaction: a detector that counts the render's own decay as
"the listener replied" would fill the corpus item 341 measured as empty with rows nobody spoke.
"""
from __future__ import annotations

import array
import json
import subprocess
import sys
import wave
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import reaction_capture as rc  # noqa: E402
import reaction_log as rl  # noqa: E402

PY_BIN = sys.executable
SR = 16000


def _wav(path: Path, samples, sr: int = SR, width: int = 2, channels: int = 1) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(sr)
        w.writeframes(array.array("h", samples).tobytes())
    return path


def _speechlike(n: int, amp: int = 6000) -> list[int]:
    """Continuously voiced, amplitude-modulated, non-sinusoidal energy.

    Deliberately never fully silent: an earlier version alternated 125 ms loud/silent blocks, and the
    detector then reported a reply 0.11 s later than the fixture "intended" - because the fixture's
    first block really was silent. The instrument was wrong, not the measurement.
    """
    out = []
    for i in range(n):
        block = (i // (SR // 8)) % 4
        level = amp * (0.45 + 0.55 * (block / 3))
        out.append(int(level * (1 if i % 2 else -1)))
    return out


def test_detects_a_realistic_reply_at_the_measured_gap(tmp_path):
    render = _wav(tmp_path / "render.wav", _speechlike(SR * 2))
    cap = _speechlike(SR * 2) + [0] * int(SR * 0.75) + _speechlike(SR * 1)
    capture = _wav(tmp_path / "cap.wav", cap)
    out = rc.detect(capture, 2.0, 4.0, 0.30, 4.0, render)
    assert out["reaction_present"] is True, out
    assert abs(out["gap_s"] - 0.75) <= 0.05, out["gap_s"]


def test_reports_absence_when_nothing_follows_playback(tmp_path):
    render = _wav(tmp_path / "render.wav", _speechlike(SR * 2))
    capture = _wav(tmp_path / "cap.wav", _speechlike(SR * 2) + [0] * (SR * 5))
    out = rc.detect(capture, 2.0, 4.0, 0.30, 4.0, render)
    assert out["reaction_present"] is False
    assert "no speech" in out["reason"]


def test_a_reply_outside_the_window_is_not_counted(tmp_path):
    render = _wav(tmp_path / "render.wav", _speechlike(SR * 2))
    cap = _speechlike(SR * 2) + [0] * (SR * 6) + _speechlike(SR * 1)
    capture = _wav(tmp_path / "cap.wav", cap)
    out = rc.detect(capture, 2.0, 4.0, 0.30, 4.0, render)
    assert out["reaction_present"] is False, out


def test_playback_end_is_derived_from_the_render_alignment(tmp_path):
    """The render sat 1.0 s into the capture; the tool must find that, not trust arithmetic."""
    render = _wav(tmp_path / "render.wav", _speechlike(SR * 2))
    capture = _wav(tmp_path / "cap.wav", [0] * SR + _speechlike(SR * 2) + [0] * (SR * 3))
    out = rc.detect(capture, None, 4.0, 0.30, 4.0, render)
    assert out["reaction_present"] is False
    align = out["render_alignment"]
    assert abs(align["offset_s"] - 1.0) <= 0.05, align
    assert align["correlation"] > 0.9, align


def test_refuses_a_capture_that_is_not_16bit_mono(tmp_path):
    capture = _wav(tmp_path / "cap8.wav", [0] * SR, width=1)
    proc = subprocess.run([PY_BIN, str(SCRIPTS / "reaction_capture.py"), "detect",
                           "--capture", str(capture), "--playback-end-s", "0.5"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode != 0
    assert "16-bit mono" in (proc.stderr + proc.stdout)


def test_refuses_without_playback_end_or_render(tmp_path):
    capture = _wav(tmp_path / "cap.wav", _speechlike(SR))
    proc = subprocess.run([PY_BIN, str(SCRIPTS / "reaction_capture.py"), "detect",
                           "--capture", str(capture)],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2
    assert "--playback-end-s is required" in proc.stderr


def test_play_watcher_refuses_a_monitor_source():
    """A monitor only carries what the system plays, so it cannot hear a person replying."""
    import play_watcher as pw  # noqa: PLC0415

    try:
        pw.pick_microphone("alsa_output.usb-X.analog-stereo.monitor")
    except SystemExit as exc:
        assert "monitor" in str(exc)
    else:
        raise AssertionError("a monitor source must be refused before any recording starts")


def test_play_watcher_defaults_to_a_microphone_name_filter():
    import play_watcher as pw  # noqa: PLC0415
    src = subprocess.run([PY_BIN, "-c",
                          "import sys; sys.path.insert(0, %r); import play_watcher as p; "
                          "print(p.pick_microphone(None))" % str(SCRIPTS)],
                         capture_output=True, text=True, timeout=60)
    assert src.returncode == 0, src.stderr[-300:]
    assert "alsa_input" in src.stdout and "monitor" not in src.stdout


def test_transcription_fails_closed_when_the_helper_cannot_run(tmp_path, monkeypatch):
    """A broken interpreter must yield an error, never a fabricated or empty transcript passed off as
    content."""
    import array as _array

    samples = _array.array("h", _speechlike(SR))
    monkeypatch.setenv("CHATTERBOX_WHISPER_PYTHON", "/bin/false")
    out = rc.transcribe_slice(samples, SR, 0.0, 1.0, "base.en", timeout_s=30)
    assert "transcript_error" in out
    assert not out.get("text")


def test_reaction_schema_carries_a_transcript_and_its_model():
    import reaction_log as rl  # noqa: PLC0415
    sig = rl.ReactionSignals(channel="voice", gap_s=1.36, reply_rms=0.048, reply_zcr=0.053,
                             transcript="you build the thing", transcript_model="base.en")
    assert sig.transcript_model == "base.en"
    assert sig.model_dump()["transcript"] == "you build the thing"
    # Absence stays absence: a reaction with no transcript stores None, not "".
    assert rl.ReactionSignals(channel="voice").transcript is None


def test_transcript_gate_refuses_a_level_it_cannot_trust():
    """Item 351 measured the boundary: peak >= 0.07 gave 0.018-0.158 WER, peak 0.0177 gave 0.911."""
    assert rc.reply_below_gate({"reply": {"peak": 0.0177}}) is True
    assert rc.reply_below_gate({"reply": {"peak": 0.0472}}) is True
    assert rc.reply_below_gate({"reply": {"peak": 0.0720}}) is False
    # No measured peak: cannot prove the level, so the words are not stored.
    assert rc.reply_below_gate({}) is True
    assert rc.reply_below_gate({"reply": {}}) is True


def test_gate_threshold_is_the_measured_one():
    assert rc.TRANSCRIPT_MIN_PEAK == 0.07


def test_watcher_classifies_the_three_cases_apart():
    """Item 357: "nobody replied" and "our rig consumed the reply window" must not share a bucket.

    Measured 2026-12-12: a drill gave gap_s null and reply rate 0.00 with the reason "no speech ... after
    playback end", while a second clip had registered as another playback stream and been merged into the
    session - so no reply could have been measured there at all.
    """
    import sys
    sys.path.insert(0, str(rc.__file__.rsplit("/", 1)[0]))
    import play_watcher as pw

    assert pw.classify(True, 1, False) == "reply_measured"
    assert pw.classify(False, 1, False) == "no_audible_speech"
    assert pw.classify(False, 2, False) == "unmeasurable_rig_audio_joined"
    assert pw.classify(False, 1, True) == "unmeasurable_invalid_span"
    # A measured reply stays measured even if a second stream joined: the reply was actually heard.
    assert pw.classify(True, 2, False) == "reply_measured"


def _synth(path, segments, sr=44100):
    """segments: list of (seconds, amplitude) -> square-ish tone bursts used as voiced/unvoiced material."""
    import array, math, wave
    buf = array.array("h")
    for secs, amp in segments:
        n = int(sr * secs)
        if amp == 0:
            buf.extend(array.array("h", [0] * n))
        else:
            buf.extend(array.array("h", [int(amp * math.sin(2 * math.pi * 220 * i / sr)) for i in range(n)]))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(buf.tobytes())
    return path


def test_render_tail_past_playback_end_is_not_a_reply(tmp_path):
    """Item 364: two captures gave gaps of 0.286 s and 0.304 s where the reply began ~1.5 s and ~2.8 s later.

    The voiced run at those offsets was the render finishing - the device pipeline carries audio past the clock's
    playback end. Tail guard now covers the measured overshoot.
    """
    cap = _synth(tmp_path / "tail.wav", [(0.6, 0), (1.4, 20000), (0.35, 9000), (1.2, 0)])
    out = rc.detect(cap, 2.0, 4.0, 0.30, 4.0, None, 0.0)
    assert out["reaction_present"] is False, out
    assert "0." in json.dumps(out), "the refusal must quantify what it measured"


def test_a_reply_after_the_tail_is_measured_from_playback_end(tmp_path):
    cap = _synth(tmp_path / "reply.wav", [(0.6, 0), (1.4, 20000), (0.35, 9000), (0.5, 0), (1.0, 18000), (0.4, 0)])
    out = rc.detect(cap, 2.0, 4.0, 0.30, 4.0, None, 0.0)
    assert out["reaction_present"] is True, out
    # tail ends 2.35, then 0.5 s of silence -> the turn begins at 2.85 s
    assert abs(out["gap_s"] - 0.85) < 0.12, out["gap_s"]


def _seg(path, segments, sr=44100):
    import array, math, wave
    buf = array.array("h")
    for secs, amp in segments:
        n = int(sr * secs)
        buf.extend(array.array("h", [0] * n) if amp == 0
                   else array.array("h", [int(amp * math.sin(2 * math.pi * 220 * i / sr)) for i in range(n)]))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(buf.tobytes())
    return path


def test_refusal_codes_are_distinct_and_stable(tmp_path):
    """Item 365: 'a short run' and 'the render's last buffer' were sharing one sentence, so a reader could not
    tell which mechanism fired and the day report could not count them apart."""
    # Item 367's refute branch: "render_tail" was retired as a CODE because a live chain capture measures
    # residue 0.0019 at the clock's playback end - the render is gone by then, so the ratio test cannot fire
    # there. The decay measurement stays and is reported, but the refusal is no_voiced_run.
    cases = {
        "short_run": [(0.6, 0), (1.4, 20000), (0.35, 9000), (0.5, 0), (0.12, 15000), (1.0, 0)],
        "no_voiced_run": [(0.6, 0), (1.4, 20000), (0.2, 8000), (3.0, 0)],
    }
    codes = {}
    for expected, segments in cases.items():
        out = rc.detect(_seg(tmp_path / f"{expected}.wav", segments), 2.0, 4.0, 0.30, 4.0, None, 0.0)
        assert out["reaction_present"] is False, (expected, out)
        codes[expected] = out.get("refusal_code")
    assert codes == {"short_run": "short_run", "no_voiced_run": "no_voiced_run"}, codes
    assert len(set(codes.values())) == 2, "codes must not collapse into one"
    # The decay-only case is still refused, and still reports what it measured.
    decay = rc.detect(_seg(tmp_path / "decay.wav",
                           [(0.6, 0), (1.4, 20000), (0.35, 9000), (0.3, 0), (1.2, 2500), (1.0, 0)]),
                      2.0, 4.0, 0.30, 4.0, None, 0.0)
    assert decay["reaction_present"] is False
    assert decay.get("refusal_code") == "no_voiced_run"


def test_a_real_reply_carries_no_refusal_code(tmp_path):
    out = rc.detect(_seg(tmp_path / "reply.wav",
                         [(0.6, 0), (1.4, 20000), (0.35, 9000), (0.5, 0), (1.0, 18000), (0.4, 0)]),
                    2.0, 4.0, 0.30, 4.0, None, 0.0)
    assert out["reaction_present"] is True
    assert out.get("refusal_code") is None
    assert abs(out["gap_s"] - 0.84) < 0.12


def _rej(**kw):
    base = {"at_s": 3.84, "silence_ms": 300, "window_peak": 0.00584, "residue": 0.01569,
            "capture_peak": 0.02256, "at_noise_floor": False,
            "why": "window peak is under 0.5x the decay residue; this is the render fading, not a turn"}
    base.update(kw)
    return base


def test_a_refusal_prints_the_level_it_measured_in_its_own_unit():
    """Item 388: _rms() returns 0..1 and the refusal divided by 32768 again, so every quoted level was 1/32768 of
    the truth. Measured on the real capture-01.wav: reported "peak 0.0000" while the file's loudest frame RMS is
    0.0244 (independent decode 533,610 frames @44100, max |sample| 1358/32768 = 0.0415 peak)."""
    reason = rc._refusal_reason([_rej()], 0.02256, 4.0, 2.01)
    assert "CAPTURE peak 0.0226" in reason, reason          # printed as measured, not /32768
    assert "WINDOW peak 0.00584" in reason, reason          # and the window is labelled as a window
    assert "0.0000" not in reason, reason                   # the double division cannot come back silently


def test_a_sub_floor_comparison_is_labelled_as_not_evidence():
    """When both operands sit at the noise floor the ratio must not be asserted as "the render fading"."""
    reason = rc._refusal_reason([_rej(at_noise_floor=True, window_peak=0.00012, residue=0.0009)],
                                0.0009, 4.0, 2.01)
    assert "noise floor" in reason and "not evidence" in reason, reason


def test_the_reported_capture_peak_matches_an_independent_decode():
    """The end-to-end version, on the real capture when this host has it: the number the detector reports must
    survive an independent measurement of the same file."""
    import math, struct, wave
    cap = Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/watch-20261212T230638/capture-01.wav")
    if not cap.exists():
        import pytest
        pytest.skip("the 2026-12-12 23:06 capture is not on this host")
    out = rc.detect(cap, 2.01, 4.0, 0.30, 4.0, None, 0.0)
    rej = (out.get("decay_rejected") or [None])[0]
    assert rej is not None, out.get("reason")
    w = wave.open(str(cap))
    frames = struct.unpack("<%dh" % (w.getnframes()), w.readframes(w.getnframes()))
    frame = max(1, w.getframerate() * rc.FRAME_MS // 1000)
    loudest = max(math.sqrt(sum(v * v for v in frames[i:i + frame]) / frame) / 32768.0
                  for i in range(0, len(frames) - frame, frame))
    reported = rej["capture_peak"]
    assert reported > 0.0, rej
    assert 0.5 * loudest <= reported <= 1.5 * loudest, (reported, loudest)


def test_a_refusal_states_the_bar_and_how_it_was_derived():
    """Item 389: the verdict must be reproducible from the file plus the message, not by re-deriving the threshold."""
    reason = rc._refusal_reason([_rej()], 0.02256, 4.0, 2.01, threshold=0.003, floor=0.00049, floor_mult=4)
    assert "threshold 0.00300" in reason, reason
    assert "floor 0.00049" in reason and "x 4" in reason, reason
    assert "ABS_FLOOR" in reason, reason
    assert "NOT reproducible" not in reason, reason


def test_a_bar_that_cannot_be_reproduced_says_so():
    """The refute condition: a number that invites a check it cannot survive is worse than no number."""
    silent = rc._refusal_reason([_rej()], 0.02256, 4.0, 2.01)
    assert "NOT reproducible" in silent, silent
    # operands that do not produce the stated threshold are called out rather than printed as if checkable
    wrong = rc._refusal_reason([_rej()], 0.02256, 4.0, 2.01, threshold=0.5, floor=0.00049, floor_mult=4)
    assert "DOES NOT MATCH" in wrong, wrong


def test_the_stated_threshold_is_reproducible_from_the_capture():
    """End-to-end on the real capture when this host has it: recompute floor and threshold from the wav's own frame
    levels and compare with what the detector states."""
    import math, struct, wave
    cap = Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/watch-20261212T230638/capture-01.wav")
    if not cap.exists():
        import pytest
        pytest.skip("the 2026-12-12 23:06 capture is not on this host")
    out = rc.detect(cap, 2.01, 4.0, 0.30, 4.0, None, 0.0)
    w = wave.open(str(cap))
    n, sr = w.getnframes(), w.getframerate()
    frames = struct.unpack("<%dh" % n, w.readframes(n))
    frame = max(1, sr * rc.FRAME_MS // 1000)
    levels = [math.sqrt(sum(v * v for v in frames[i * frame:(i + 1) * frame]) / frame) / 32768.0
              for i in range(n // frame)]
    ordered = sorted(levels)
    floor = ordered[max(0, int(len(ordered) * 0.10))]
    assert abs(floor - out["noise_floor"]) < 1e-4, (floor, out["noise_floor"])
    assert abs(max(floor * 4, rc.ABS_FLOOR_RMS) - out["threshold"]) < 1e-4, (floor, out["threshold"])
    assert "threshold" in out["reason"] and "floor" in out["reason"], out["reason"]


def test_the_bar_names_which_term_decided_it():
    """Item 390: a threshold alone hides whether the room or the absolute minimum set it. On the real capture the
    absolute floor decides (0.003) while floor x 4 only reaches 0.00195."""
    absolute = rc._bar_text(0.003, 0.00049, 4)
    assert "ABSOLUTE FLOOR decides it" in absolute, absolute
    assert "0.00195" in absolute or "0.00196" in absolute, absolute       # the losing candidate is printed
    assert "under the absolute minimum" in absolute, absolute
    relative = rc._bar_text(0.0824, 0.0206, 4)
    assert "NOISE FLOOR x 4 decides it" in relative, relative
    assert "above the absolute floor" in relative, relative


def test_both_refusal_branches_state_the_bar(tmp_path):
    """A quiet-window refusal and a nothing-voiced refusal must both carry the bar; the second one used to omit it."""
    render = _wav(tmp_path / "render.wav", _speechlike(SR * 2, amp=6000))
    capture = _wav(tmp_path / "cap.wav", _speechlike(SR * 2, amp=6000) + _speechlike(SR * 6, amp=1500))
    out = rc.detect(capture, 2.0, 4.0, 0.30, 4.0, render)
    assert out["reaction_present"] is False
    assert "threshold" in out["reason"] and "decides it" in out["reason"], out["reason"]
    assert "NOISE FLOOR x 4 decides it" in out["reason"], out["reason"]


def test_the_bar_uses_the_multiplier_actually_passed():
    """The refute condition: attribute the bar to the term that was USED, not the default multiplier."""
    five = rc._bar_text(0.05, 0.01, 5)
    assert "x 5" in five, five
    assert "x 4" not in five, five


def test_digital_silence_is_reported_as_a_rig_problem_not_as_silence(tmp_path):
    """Item 391: a dead input and a quiet room both used to produce "no speech", sending an operator to chase the
    listener instead of the microphone."""
    silent = _wav(tmp_path / "silence.wav", [0] * (SR * 4))
    out = rc.detect(silent, 2.0, 4.0, 0.30, 4.0, None)
    assert out["refusal_code"] == "input_dead_or_muted", out
    assert out["rig_problem"] is True, out
    assert out["noise_floor"] == 0.0, out
    assert out["dead_input_bound"] == rc.DEAD_INPUT_FLOOR_RMS
    assert "not hearing the room" in out["reason"], out["reason"]
    assert "not evidence that the listener stayed silent" in out["reason"], out["reason"]


def test_a_quiet_but_real_room_is_not_called_dead(tmp_path):
    """The refute condition: a false "dead mic" that sends an operator chasing hardware is worse than a missed hint.
    The bound was measured on this rig (silence 0.000000, live room about 0.0005), so a real quiet room must stay
    above it and be judged against the bar instead."""
    quiet = _wav(tmp_path / "quiet.wav", _speechlike(SR * 4, amp=60))
    out = rc.detect(quiet, 2.0, 4.0, 0.30, 4.0, None)
    assert out["refusal_code"] != "input_dead_or_muted", out
    assert out.get("rig_problem") is None, out
    assert out["noise_floor"] > rc.DEAD_INPUT_FLOOR_RMS, out
    assert "threshold" in out["reason"], out["reason"]


def test_the_live_room_capture_is_judged_as_quiet_not_dead():
    cap = Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/watch-20261212T230638/capture-01.wav")
    if not cap.exists():
        import pytest
        pytest.skip("the 2026-12-12 23:06 capture is not on this host")
    out = rc.detect(cap, 2.01, 4.0, 0.30, 4.0, None, 0.0)
    assert out["refusal_code"] != "input_dead_or_muted", out
    assert out.get("rig_problem") is None, out


def test_a_dead_capture_with_a_render_is_still_reported_as_dead(tmp_path):
    """Independent review F1 (item 391): the render-alignment guards SystemExit on a flat capture, so the dead-input
    verdict was unreachable exactly when the watcher supplies a render. This is the ordering regression that made
    the branch useless in production."""
    render = _wav(tmp_path / "render.wav", _speechlike(SR * 2, amp=6000))
    silence = _wav(tmp_path / "silence.wav", [0] * (SR * 4))
    out = rc.detect(silence, 2.0, 4.0, 0.30, 4.0, render)          # render supplied: used to SystemExit
    assert out["refusal_code"] == "input_dead_or_muted", out
    assert out["rig_problem"] is True, out
    # and with no playback_end_s it must still be the dead verdict, not a render-not-found exit
    out2 = rc.detect(silence, None, 4.0, 0.30, 4.0, render)
    assert out2["refusal_code"] == "input_dead_or_muted", out2


def test_the_drill_reports_a_rig_failure_instead_of_blaming_the_speaker(tmp_path):
    """Item 392: this drill is the only route to the lane's goal (one human voice). A dead input reported as "you did
    not speak" burns the one run the lane has. Runs the drill's own verdict body against fixture logs."""
    import json, re, subprocess
    src = (Path(__file__).resolve().parents[1] / "scripts" / "human_reply_drill.sh").read_text()
    body = re.search(r"<<'PY'\n(.*?)\nPY\n", src, re.S).group(1)
    bp = tmp_path / "body.py"
    bp.write_text(body)

    def run(rows, label):
        log = tmp_path / f"{label}.jsonl"
        log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        before = tmp_path / "before.json"
        before.write_text("{}")
        r = subprocess.run([sys.executable, "-", str(log), "0", "line", "0.5", str(before),
                            str(Path(__file__).resolve().parents[1] / "scripts")],
                           stdin=bp.open(), capture_output=True, text=True)
        return r.returncode, r.stdout

    rc, out = run([{"reply_classification": "input_dead_or_muted", "refusal_code": "input_dead_or_muted",
                    "rig_problem": True, "capture_peak": 0.0, "dead_input_bound": 1e-05,
                    "at": "2026-12-13T04:40:00-05:00", "attempt": 1, "playbacks_in_session": 1}], "dead")
    assert rc == 6, (rc, out)
    assert "RIG_FAILURE" in out, out
    assert "NOT a judgement of the speaker" in out, out
    assert '"capture_peak": 0.0' in out and "1e-05" in out, out

    # a normal refusal keeps its existing verdict and code: the rig branch must not swallow it
    rc2, out2 = run([{"reply_classification": "no_audible_speech", "at": "2026-12-13T04:41:00-05:00",
                      "attempt": 1, "playbacks_in_session": 1}], "speechless")
    assert rc2 == 5 and '"verdict": "FAIL"' in out2, (rc2, out2)


def _now_iso() -> str:
    """A timestamp for fixtures that must not go STALE (item 394's freshness bound)."""
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat()


def test_the_drill_preflights_the_mic_before_spending_a_human_run(tmp_path):
    """Item 393: the drill is the only route to the lane's goal, so a dead input must be found BEFORE the operator is
    asked to speak - and the pre-flight must read the unit's own last capture, never open a second stream."""
    import json, subprocess, wave
    pre = Path(__file__).resolve().parents[1] / "scripts" / "drill_preflight.py"

    def wav(path, frames, amp=0):
        with wave.open(str(path), "w") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes(b"".join(int(amp * (1 if i % 2 else -1)).to_bytes(2, "little", signed=True)
                                   for i in range(frames)))

    dead_wav = tmp_path / "dead.wav"; wav(dead_wav, 16000 * 3, amp=0)
    live_wav = tmp_path / "live.wav"; wav(live_wav, 16000 * 3, amp=6000)

    def log_for(path, label, at=None):
        lg = tmp_path / f"{label}.jsonl"
        # item 394: a fixed timestamp goes STALE once the fresh bound passes, so the live case must be timestamped now
        stamp = at or _now_iso()
        lg.write_text(json.dumps({"at": stamp, "attempt": 1,
                                  "playbacks_in_session": 1, "capture": str(path)}) + "\n")
        return lg

    dead = subprocess.run([sys.executable, str(pre), "--log", str(log_for(dead_wav, "dead"))],
                          capture_output=True, text=True)
    assert dead.returncode == 6, dead.stdout
    assert "not hearing the room" in dead.stdout, dead.stdout
    assert "UPPER BOUND" not in dead.stdout, dead.stdout        # the decile caveat belongs to the live branch only

    live = subprocess.run([sys.executable, str(pre), "--log", str(log_for(live_wav, "live"))],
                          capture_output=True, text=True)
    assert live.returncode == 0, live.stdout
    assert "quiet decile" in live.stdout and "bar" in live.stdout, live.stdout

    # no prior capture: it must say so rather than implying the rig was verified
    empty = tmp_path / "empty.jsonl"; empty.write_text("")
    none = subprocess.run([sys.executable, str(pre), "--log", str(empty)], capture_output=True, text=True)
    assert none.returncode == 4 and "NOT a statement that the rig works" in none.stdout, none.stdout


def test_a_stale_capture_is_not_called_live(tmp_path):
    """Item 394: the pre-flight said ROOM_LIVE from a capture 8,848 s old - a reading of a wav written long before the
    operator decided to run. Age must downgrade the verdict, and a dead old capture must stay dead."""
    import json, subprocess, wave, datetime
    pre = Path(__file__).resolve().parents[1] / "scripts" / "drill_preflight.py"

    def wav(path, amp):
        with wave.open(str(path), "w") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes(b"".join(int(amp * (1 if i % 2 else -1)).to_bytes(2, "little", signed=True)
                                   for i in range(16000 * 3)))

    def run(path, at, label):
        lg = tmp_path / f"{label}.jsonl"
        lg.write_text(json.dumps({"at": at, "attempt": 1, "playbacks_in_session": 1, "capture": str(path)}) + "\n")
        r = subprocess.run([sys.executable, str(pre), "--log", str(lg)], capture_output=True, text=True)
        return r.returncode, r.stdout

    old = "2026-12-12T21:15:23-05:00"                      # ~2.5 h before this run
    now = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat()

    live_old = tmp_path / "live_old.wav"; wav(live_old, 6000)
    rc, out = run(live_old, old, "old_live")
    assert rc == 7, (rc, out)
    assert "STALE" in out and "NOT a check of the microphone now" in out, out
    assert "ROOM_LIVE" not in out, out

    rc2, out2 = run(live_old, now, "fresh_live")
    assert rc2 == 0 and "ROOM_LIVE" in out2, (rc2, out2)

    # a DEAD capture outranks staleness: age must never round silence up to a verdict about the room
    dead = tmp_path / "dead.wav"; wav(dead, 0)
    rc3, out3 = run(dead, old, "old_dead")
    assert rc3 == 6 and "not hearing the room" in out3, (rc3, out3)


def test_a_refused_run_leaves_a_trace_that_never_moves_a_rate(tmp_path):
    """Item 395: a refused pre-flight must be visible to tomorrow's receipt (rig refused, not nobody ran the drill) and
    must not touch rows/playbacks/replies - a trace that shifts the numbers it explains is worse than silence."""
    import json, subprocess, wave
    pre = Path(__file__).resolve().parents[1] / "scripts" / "drill_preflight.py"
    watcher = Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py"

    dead = tmp_path / "dead.wav"
    with wave.open(str(dead), "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\x00\x00" * (16000 * 3))
    log = tmp_path / "log.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in [
        {"at": "2026-12-12T18:00:00-05:00", "heartbeat": True, "heartbeat_s": 60.0},
        {"at": "2026-12-12T18:05:00-05:00", "attempt": 1, "playbacks_in_session": 1,
         "reply_classification": "no_audible_speech"},
        {"at": "2026-12-13T04:58:00-05:00", "attempt": 1, "playbacks_in_session": 1,
         "reply_classification": "no_audible_speech", "capture": str(dead)},
    ]))

    def counts():
        q = subprocess.run([sys.executable, str(watcher), "--report", "--log", str(log)],
                           capture_output=True, text=True)
        d = json.loads(q.stdout)
        return (d["counts"]["rows"], d["counts"]["playbacks_observed"], d["counts"]["reply_measured"],
                d["counts"]["refused_attempts"], d["window"]["refused_attempts"])

    before = counts()
    assert before[3] == 0 and before[4] == 0, before
    r = subprocess.run([sys.executable, str(pre), "--log", str(log)], capture_output=True, text=True)
    assert r.returncode == 6, r.stdout
    after = counts()
    assert after[:3] == before[:3], (before, after)          # sessions, playbacks and replies unchanged
    assert after[3] == 1 and after[4] == 1, after              # the trace is counted on its own

    row = json.loads(log.read_text().splitlines()[-1])
    assert row["reply_classification"] == "drill_refused_rig"
    assert row["attempt"] is None and row["playbacks_in_session"] is None   # never a capture
    assert row["preflight_verdict"] == "RIG_FAILURE" and row["capture_peak"] == 0.0
    assert row["dead_input_bound"] == 1e-05


def test_the_drill_runs_with_no_arguments_and_states_its_plan(tmp_path):
    """Item 397: the drill is the lane's only human step, so every flag is a way for that one run to fail for a reason
    unrelated to the speaker. With no arguments it must resolve a clip, state what it will do, and stop cleanly with
    --plan."""
    import json, shutil, subprocess
    drill = Path(__file__).resolve().parents[1] / "scripts" / "human_reply_drill.sh"
    if shutil.which("espeak-ng") is None:
        import pytest
        pytest.skip("espeak-ng is what makes the no-argument path work; absent here")
    r = subprocess.run(["bash", str(drill), "--plan"], capture_output=True, text=True)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    out = r.stdout
    for field in ("render :", "sink   :", "mic    :", "speak  :", "line   :"):
        assert field in out, (field, out)
    # provenance is stated, never implied: a synthesized prompt must say so
    assert "from " in out, out
    assert ("synthesized locally" in out) or ("canonical clip" in out) or ("env CHATTERBOX_DRILL_RENDER" in out), out
    # and the resolved clip is a real, readable wav
    import wave
    render = [l.split(":", 1)[1].strip() for l in out.splitlines() if l.strip().startswith("render :")][0]
    with wave.open(render) as w:
        assert w.getnframes() > 0 and w.getframerate() > 0, render


def test_a_missing_render_gives_one_actionable_step_not_a_flag_list(tmp_path):
    import subprocess
    drill = Path(__file__).resolve().parents[1] / "scripts" / "human_reply_drill.sh"
    r = subprocess.run(["bash", str(drill), "--render", str(tmp_path / "absent.wav")],
                       capture_output=True, text=True)
    assert r.returncode == 2, (r.returncode, r.stderr)
    err = r.stderr
    assert "render not found" in err, err
    assert "next:" in err, err                       # one next step, named
    assert "--sink" not in err and "usage" not in err.lower(), err   # not a flag list


def test_a_reply_can_be_tied_to_the_clip_that_prompted_it(tmp_path):
    """Item 398: the drill synthesizes its prompt clip at run time, and nothing recorded it, so a measured reply could
    not be attributed to its prompt. The row now names the clip, its provenance and (for a synthesized clip) the text,
    and the clip is copied somewhere durable."""
    import json, subprocess, wave
    helper = Path(__file__).resolve().parents[1] / "scripts" / "drill_provenance.py"
    watcher = Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py"
    clip = tmp_path / "prompt.wav"
    with wave.open(str(clip), "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
        w.writeframes(b"\x00\x01" * 2205)
    log = tmp_path / "log.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in [
        {"at": "2026-12-12T18:00:00-05:00", "heartbeat": True, "heartbeat_s": 60.0},
        {"at": "2026-12-12T18:05:00-05:00", "attempt": 1, "playbacks_in_session": 1,
         "reply_classification": "no_audible_speech"},
    ]))

    def counts():
        q = subprocess.run([sys.executable, str(watcher), "--report", "--log", str(log)],
                           capture_output=True, text=True)
        d = json.loads(q.stdout)
        return (d["counts"]["rows"], d["counts"]["playbacks_observed"],
                d["counts"]["reply_measured"], d["counts"]["drill_invocations"])

    before = counts()
    durable = tmp_path / "durable"
    r = subprocess.run([sys.executable, str(helper), "--log", str(log), "--render", str(clip),
                        "--provenance", "synthesized locally from the line with espeak-ng",
                        "--line", "The kettle is on the counter and the tea is ready",
                        "--durable-dir", str(durable)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    row = json.loads(log.read_text().splitlines()[-1])
    assert row["reply_classification"] == "drill_invoked"
    assert row["attempt"] is None and row["playbacks_in_session"] is None
    assert Path(row["render_used"]).is_file(), row            # durable copy actually exists
    assert Path(row["render_used"]).parent == durable, row
    assert row["render_line"] == "The kettle is on the counter and the tea is ready"
    assert "synthesized" in row["render_provenance"]
    assert row["render_durable"] is True

    after = counts()
    assert after[:3] == before[:3], (before, after)          # sessions, playbacks, replies unchanged
    assert after[3] == before[3] + 1, (before, after)         # counted on its own

    # the refute condition: deleting the clip must not make the row unreadable
    Path(row["render_used"]).unlink()
    kept = json.loads(log.read_text().splitlines()[-1])
    assert kept["render_line"] and "synthesized" in kept["render_provenance"], kept


def test_a_prompt_record_names_no_clip_it_could_not_verify(tmp_path):
    """A missing render is refused rather than recorded as if it existed."""
    import subprocess
    helper = Path(__file__).resolve().parents[1] / "scripts" / "drill_provenance.py"
    r = subprocess.run([sys.executable, str(helper), "--log", str(tmp_path / "l.jsonl"),
                        "--render", str(tmp_path / "absent.wav"), "--provenance", "explicit",
                        "--line", "x"], capture_output=True, text=True)
    assert r.returncode != 0, r.stdout
    assert "does not exist" in (r.stdout + r.stderr)
    assert not (tmp_path / "l.jsonl").exists(), "no row may be written for a clip that does not exist"


def test_prompt_clips_are_pruned_by_age_but_never_a_measured_prompt(tmp_path):
    """Item 399: item 398 copies a ~115 KB prompt clip per run into a durable directory and nothing pruned them. The rule
    is age-based, dry-run by default, and a clip named by a reply_measured row is never deleted - it is the evidence for
    the lane's one success signal."""
    import json, os, subprocess, time, wave
    tool = Path(__file__).resolve().parents[1] / "scripts" / "prompt_retention.py"
    prompts = tmp_path / "prompts"; prompts.mkdir()

    def clip(name):
        p = prompts / name
        with wave.open(str(p), "w") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050); w.writeframes(b"\x00\x01" * 2205)
        return p

    old_unused, old_used, young = clip("prompt-old-unused.wav"), clip("prompt-old-used.wav"), clip("prompt-young.wav")
    for p in (old_unused, old_used):
        t = time.time() - 10 * 86400
        os.utime(p, (t, t))
    log = tmp_path / "log.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in [
        {"at": "2026-12-12T18:02:00-05:00", "reply_classification": "drill_invoked", "attempt": None,
         "render_used": str(old_used), "render_provenance": "synthesized locally", "render_line": "say this"},
        {"at": "2026-12-12T18:03:00-05:00", "reply_classification": "reply_measured", "attempt": 1,
         "render_used": str(old_used), "render_provenance": "synthesized locally", "render_line": "say this"},
        {"at": "2026-12-12T18:09:00-05:00", "reply_classification": "drill_invoked", "attempt": None,
         "render_used": str(old_unused), "render_provenance": "synthesized locally", "render_line": "old line"},
    ]))

    def run(*extra):
        r = subprocess.run([sys.executable, str(tool), "--dir", str(prompts), "--log", str(log),
                            "--older-than-days", "7", *extra], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout) if "--json" in extra else r.stdout

    planned = run("--json")
    assert [Path(i["path"]).name for i in planned["would_delete"]] == ["prompt-old-unused.wav"], planned
    assert planned["scan"]["passes"] == 1, planned["scan"]           # one log pass, not one per file
    assert old_unused.exists(), "a dry run must delete nothing"

    done = run("--execute")
    assert "deleted 1 clip" in done, done
    assert not old_unused.exists(), "the old unused clip should be gone"
    assert old_used.exists(), "a clip named by a reply_measured row must survive"
    assert young.exists(), "a young clip must survive"
    # and the surviving evidence still reads by text, even if the clip is cleaned later
    measured = [json.loads(l) for l in log.read_text().splitlines() if "reply_measured" in l][0]
    assert measured["render_line"] == "say this" and measured["render_provenance"]


def test_retention_refuses_when_the_evidence_log_is_missing(tmp_path):
    """Review B1 on item 399: an unreadable log used to return empty evidence sets, so every clip became a candidate and
    --execute would delete the very evidence the rule protects. A missing source of truth must be fatal."""
    import os, subprocess, time, wave
    tool = Path(__file__).resolve().parents[1] / "scripts" / "prompt_retention.py"
    prompts = tmp_path / "prompts"; prompts.mkdir()
    clip = prompts / "prompt-old.wav"
    with wave.open(str(clip), "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050); w.writeframes(b"\x00\x01" * 2205)
    t = time.time() - 10 * 86400
    os.utime(clip, (t, t))

    r = subprocess.run([sys.executable, str(tool), "--dir", str(prompts),
                        "--log", str(tmp_path / "typo.jsonl"), "--older-than-days", "7", "--execute"],
                       capture_output=True, text=True)
    assert r.returncode != 0, r.stdout
    assert "cannot read the log" in (r.stdout + r.stderr), (r.stdout, r.stderr)
    assert clip.exists(), "a missing log must never license a deletion"


def test_retention_refuses_when_the_log_names_no_clip_at_all(tmp_path):
    """The log exists but says nothing about prompts: that is absent evidence, not "nothing was measured"."""
    import json, os, subprocess, time, wave
    tool = Path(__file__).resolve().parents[1] / "scripts" / "prompt_retention.py"
    prompts = tmp_path / "prompts"; prompts.mkdir()
    clip = prompts / "prompt-old.wav"
    with wave.open(str(clip), "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050); w.writeframes(b"\x00\x01" * 2205)
    t = time.time() - 10 * 86400
    os.utime(clip, (t, t))
    log = tmp_path / "log.jsonl"
    log.write_text(json.dumps({"at": "2026-12-12T18:00:00-05:00", "heartbeat": True, "heartbeat_s": 60.0}) + "\n")

    r = subprocess.run([sys.executable, str(tool), "--dir", str(prompts), "--log", str(log),
                        "--older-than-days", "7", "--execute"], capture_output=True, text=True)
    assert r.returncode == 3, (r.returncode, r.stdout, r.stderr)
    assert "cannot say which clips are evidence" in r.stderr, r.stderr
    assert clip.exists()

    # the override is explicit, and only then does it proceed
    r2 = subprocess.run([sys.executable, str(tool), "--dir", str(prompts), "--log", str(log),
                         "--older-than-days", "7", "--accept-no-evidence"], capture_output=True, text=True)
    assert r2.returncode == 0, r2.stderr
    assert "would delete 1 clip" in r2.stdout, r2.stdout
    assert clip.exists(), "the override is still a dry run without --execute"


def test_a_rehearsal_row_is_synthetic_evidence_and_moves_no_rate(tmp_path):
    """Item 400b: a rehearsal proves the chain works, but a synthetic success must never be readable as a human reply.
    The row is excluded from every rate and counted on its own."""
    import json, subprocess
    watcher = Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py"
    base = [
        {"at": "2026-12-12T18:00:00-05:00", "heartbeat": True, "heartbeat_s": 60.0},
        {"at": "2026-12-12T18:05:00-05:00", "attempt": 1, "playbacks_in_session": 1,
         "reply_classification": "no_audible_speech"},
    ]
    log = tmp_path / "log.jsonl"

    def counts(rows):
        log.write_text("".join(json.dumps(r) + "\n" for r in rows))
        q = subprocess.run([sys.executable, str(watcher), "--report", "--log", str(log)],
                           capture_output=True, text=True)
        assert q.returncode == 0, q.stderr
        d = json.loads(q.stdout)
        c = d["counts"]
        return (c["rows"], c["playbacks_observed"], c["reply_measured"], c["drill_invocations"],
                c.get("rehearsal_rows"))

    before = counts(base)
    after = counts(base + [{"at": "2026-12-13T05:10:00-05:00", "attempt": 1, "playbacks_in_session": 1,
                            "reply_classification": "reply_measured", "gap_s": 0.837, "rehearsal": True,
                            "beat_interval_s": 60.0}])
    assert after[:4] == before[:4], (before, after)     # nothing a human did moved
    assert after[4] == before[4] + 1, (before, after)   # but the rehearsal is visible as itself


def test_a_retraction_withholds_a_row_without_deleting_it(tmp_path):
    """Item 402: a synthetic clip captured as reply_measured must stop counting, but the log must keep the evidence.
    The retraction is an APPENDED row carrying the withheld row's own measured fields."""
    import json, subprocess
    watcher = Path(__file__).resolve().parents[1] / "scripts" / "play_watcher.py"
    retract = Path(__file__).resolve().parents[1] / "scripts" / "retract_row.py"
    log = tmp_path / "log.jsonl"
    readouts = tmp_path / "readouts"
    readouts.mkdir()
    rows = [
        {"at": "2026-12-12T18:17:01-05:00", "attempt": 1, "playbacks_in_session": 1,
         "reply_classification": "reply_measured", "gap_s": 1.587, "capture": "real.wav"},
        {"at": "2026-12-13T10:09:35-05:00", "attempt": 2, "playbacks_in_session": 1,
         "reply_classification": "reply_measured", "gap_s": 0.793, "capture": "synthetic.wav"},
    ]
    log.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def counts():
        q = subprocess.run([sys.executable, str(watcher), "--report", "--log", str(log)],
                           capture_output=True, text=True)
        assert q.returncode == 0, q.stderr
        return json.loads(q.stdout)

    before = counts()
    assert before["counts"]["reply_measured"] == 2
    assert before["counts"].get("retractions", 0) == 0

    q = subprocess.run([sys.executable, str(retract), "--log", str(log),
                        "--at", "2026-12-13T10:09:35-05:00", "--reason", "synthetic clip",
                        "--readouts", str(readouts), "--execute"],
                       capture_output=True, text=True)
    assert q.returncode == 0, q.stderr

    after = counts()
    assert after["counts"]["reply_measured"] == before["counts"]["reply_measured"] - 1
    assert after["counts"]["retractions"] == 1
    assert after["window"]["retracted_ats"] == ["2026-12-13T10:09:35-05:00"]
    # the evidence is still on disk, and the retraction says what it withheld
    kept = [json.loads(l) for l in log.read_text().splitlines() if l.strip()]
    assert sum(1 for r in kept if r.get("at") == "2026-12-13T10:09:35-05:00"
               and r.get("reply_classification") == "reply_measured") == 1
    retr = [r for r in kept if r.get("reply_classification") == "retraction"][-1]
    assert retr["retracted_row"]["gap_s"] == 0.793
    assert retr["retracted_row"]["capture"] == "synthetic.wav"

    # a second retraction of the same row is refused, and so is an unknown row
    again = subprocess.run([sys.executable, str(retract), "--log", str(log),
                            "--at", "2026-12-13T10:09:35-05:00", "--reason", "x",
                            "--readouts", str(readouts)], capture_output=True, text=True)
    assert again.returncode == 4, again.stderr
    missing = subprocess.run([sys.executable, str(retract), "--log", str(log),
                              "--at", "2020-01-01T00:00:00-05:00", "--reason", "x",
                              "--readouts", str(readouts)], capture_output=True, text=True)
    assert missing.returncode == 3, missing.stderr


    # a receipt that cites the row must block a retraction unless --force, and --force must record the citation
    (readouts / "readout-20261213T000000000000Z.json").write_text(
        json.dumps({"counts": {"reply_measured": 1}, "window": {"at": "2026-12-12T18:17:01-05:00"}}))
    blocked = subprocess.run([sys.executable, str(retract), "--log", str(log),
                              "--at", "2026-12-12T18:17:01-05:00", "--reason", "cited row",
                              "--readouts", str(readouts)], capture_output=True, text=True)
    assert blocked.returncode == 5, blocked.stderr
    assert "cited by" in blocked.stderr
    forced = subprocess.run([sys.executable, str(retract), "--log", str(log),
                             "--at", "2026-12-12T18:17:01-05:00", "--reason", "cited row", "--force",
                             "--readouts", str(readouts), "--execute"], capture_output=True, text=True)
    assert forced.returncode == 0, forced.stderr
    last = [json.loads(l) for l in log.read_text().splitlines() if l.strip()][-1]
    assert last["cited_by"], last


# --- item 409: the drill must know WHAT was said, not only that something was -----------------------------------

def _drill_from_row(tmp_path, row: dict):
    """Score one already-measured row with --from-row: no playback, no microphone, no noise in a test run."""
    import json, subprocess
    drill = Path(__file__).resolve().parents[1] / "scripts" / "human_reply_drill.sh"
    log = tmp_path / "log.jsonl"
    log.write_text(json.dumps(row) + "\n")
    # a real, readable clip: --from-row plays nothing, but the drill still validates that its render exists
    import wave
    clip = tmp_path / "clip.wav"
    with wave.open(str(clip), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 1600)
    return subprocess.run(["bash", str(drill), "--log", str(log), "--from-row", row["at"],
                           "--render", str(clip)], capture_output=True, text=True)


def _payload(out: str) -> dict:
    """The drill prints several JSON objects (plan, payload, counts, final report). Pick the one that IS the payload.

    json.loads on the whole output fails with "Extra data": the objects are concatenated, not wrapped in a list.
    """
    import json
    dec = json.JSONDecoder()
    i = 0
    while True:
        i = out.find("{", i)
        if i < 0:
            raise AssertionError(f"no payload object in drill output:\n{out}")
        try:
            obj, _ = dec.raw_decode(out[i:])
        except json.JSONDecodeError:
            i += 1
            continue
        if isinstance(obj, dict) and "transcript" in obj and "verdict" in obj:
            return obj
        i += 1


def test_the_drill_reads_the_replys_words_from_the_row_itself(tmp_path):
    """A watcher-captured reply is not in reaction_log, so the drill used to score transcript=None and read PASS just
    because a reply existed. The word check already stored the words on the row."""
    row = {"schema": "chatterbox.play_watch.v1", "at": "2026-12-13T11:30:00-05:00", "attempt": 1,
           "playbacks_in_session": 1, "reply_classification": "reply_measured", "gap_s": 1.4, "playback_end_s": 2.6,
           "capture": "x.wav", "word_check": {"verdict": "SPEECH", "words": "I don't know.", "decided_by": "word_check"}}
    r = _drill_from_row(tmp_path, row)
    assert r.returncode in (0, 5), (r.returncode, r.stdout, r.stderr)   # 0 = PASS, 5 = anything else
    p = _payload(r.stdout)
    assert p["transcript"] == "I don't know."
    assert "word_check" in p["transcript_source"]
    assert p["wer"] is not None                      # scored against the scripted line, not skipped
    assert p["wer"] == 1.0 and p["verdict"] == "FAIL"  # "I don't know" is not the kettle line, and the drill says so


def test_a_reply_whose_words_cannot_be_read_is_not_a_pass(tmp_path):
    row = {"schema": "chatterbox.play_watch.v1", "at": "2026-12-13T11:30:00-05:00", "attempt": 1,
           "playbacks_in_session": 1, "reply_classification": "reply_measured", "gap_s": 1.4, "playback_end_s": 2.6,
           "capture": "x.wav"}
    r = _drill_from_row(tmp_path, row)
    p = _payload(r.stdout)
    assert p["transcript"] is None
    assert p["verdict"] == "UNVERIFIED_TEXT", p
    assert "not a pass" in p["why"]


def test_words_from_a_rejected_candidate_are_never_offered_as_a_reply(tmp_path):
    """Refute condition: a row the word check REJECTED must not lend its words as a reply transcript."""
    row = {"schema": "chatterbox.play_watch.v1", "at": "2026-12-13T11:30:00-05:00", "attempt": 1,
           "playbacks_in_session": 1, "reply_classification": "unmeasurable_no_words",
           "downgraded_from": "reply_measured", "gap_s": None, "playback_end_s": 2.6, "capture": "x.wav",
           "word_check": {"verdict": "NO_SPEECH", "words": "the kettle", "decided_by": "word_check+speech_band"}}
    r = _drill_from_row(tmp_path, row)
    p = _payload(r.stdout)
    assert p["transcript"] is None, p            # the rejected row's words are not a reply transcript
    assert p["verdict"] == "FAIL"
