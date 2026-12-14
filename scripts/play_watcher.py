#!/usr/bin/env python3
"""Capture the room whenever something is actually played, so supply stops depending on memory.

Item 345. Items 341-344 built the log, the detector and the probe, and measured the real problem as
SUPPLY: 1.3 % of rendered turns had a listener reaction, because nothing captures one unless a person
remembers to run a probe afterwards. This watches PulseAudio for real playback and does the capture by
itself:

    scripts/play_watcher.py --once                 # one playback, then exit (for tests)
    scripts/play_watcher.py                        # keep watching until interrupted

For every playback it starts recording the MICROPHONE, marks the moment playback ended, keeps
recording for the reply window, then runs the reaction detector. A measured reply is written to the
corpus against the turn id when one is supplied; a measured absence writes NOTHING to the corpus and
is logged as absence with its reason. Absence is a result, not a failure, and never becomes a row.

Why the microphone and why a window after playback: a PulseAudio monitor only carries what the system
plays, so a person answering out loud is invisible to it (measured, item 344). The reply arrives after
the clip stops, so the recording has to outlive the playback.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import select
import signal
import subprocess
import sys
import time
import wave

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import reaction_capture as rc  # noqa: E402

OUT_ROOT = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs")
# A playback shorter than this cannot be measured: the recorder opens after the stream starts, so a
# shorter span means we arrived late. Reported as invalid, never as a measured absence.
# Item 377: a single late beat is NOT evidence of death. The loop runs transcription synchronously (measured
# 2.0 s per 3 s clip through the lane venv, plus ~1-2 s filing), so a beat can legitimately be late by ~10 s under
# load. One missed beat therefore gets its own label; DOWNTIME needs at least two missed beats.
BEAT_LATE_S = 1.2       # multiplier: cadence held
BEAT_DEAD_S = 2.0       # multiplier: two beats missed -> the process was not running. 2 x 60 s = 120 s
                        # is tight on purpose: the largest VERIFIED live-but-busy span is 102 s (item 375), so
                        # 120 s leaves only 18 s - the cheap direction to be wrong in is under-claiming death
                        # (missed_beats claims nothing), not over-claiming it.
IDLE_GAP_S = 600.0      # a gap beyond 10 min means the watcher was not running; 8-min checks stay continuous
# Item 374: while idle the watcher writes one heartbeat row per interval. A gap in the log then means the PROCESS
# was not running (no heartbeat across it), which the rows could not previously distinguish from a quiet room.
HEARTBEAT_S = float(os.environ.get("CHATTERBOX_HEARTBEAT_S", "60"))
MIN_RATE_SESSIONS = 3
MIN_PLAYBACK_S = 0.25
# Item 422: the bound that makes fail-closed safe. A session whose stream ends can never be attributed would otherwise
# record until the machine reboots; this cap ends it and the row records that the BOUND ended it, not a stream.
MAX_SESSION_S = 120.0


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def pick_microphone(explicit: str | None) -> str:
    if explicit:
        if "monitor" in explicit:
            raise SystemExit("refusing a monitor source: it cannot hear a person replying")
        return explicit
    out = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1].startswith("alsa_input"):
            return parts[1]
    raise SystemExit("no microphone source found; pass --source")


class Capture:
    """One room recording, started when playback starts and stopped after the reply window."""

    def __init__(self, source: str, path: pathlib.Path, latency_msec: int = 100):
        self.path = path
        # --latency-msec matters for the same reason it matters in the on-demand capture: without it
        # PulseAudio hands parec ~2 s fragments and the final partial burst is lost on stop, so the
        # recording is short by up to 2 s and every derived time inherits the error (measured 2026-12-12:
        # a 7.44 s render produced a 6.69 s capture).
        # Item 421, measured: `started` used to be stamped only AFTER parec had written bytes (the wait loop below,
        # up to 200 x 0.05 s). A 2.6 s prompt whose recorder took ~2.3 s to produce its first bytes was therefore
        # reported as a 0.27 s span - the startup billed to the prompt - and that value then decided whether the
        # session counted as "human silence" or as an instrument fault. The session clock is now the moment recording
        # was REQUESTED (which is also where the audio's first sample belongs); the startup is measured separately.
        self.event_at = time.time()          # when the sink-input 'new' event was seen
        self.spawned = time.time()
        self.proc = subprocess.Popen(
            ["parec", "--device", source, f"--latency-msec={latency_msec}", "--format=s16le",
             "--rate=44100", "--channels=1", "--file-format=wav", str(path)])
        # Register BEFORE the wait below. An independent review reproduced a SIGTERM landing inside
        # that wait: the handler found no active capture, the finally block saw none either, and the
        # recorder survived with the microphone open. The child exists from the Popen above, so it
        # must be stoppable from that instant.
        _ACTIVE["capture"] = self
        for _ in range(200):                      # wait for the file to exist; this is STARTUP, not the session clock
            if path.exists() and path.stat().st_size > 0:
                break
            time.sleep(0.05)
        self.file_ready_at = time.time()
        self.startup_s = round(self.file_ready_at - self.spawned, 3)
        # The epoch for every derived time is the request, because that is where the audio's first sample belongs.
        self.started = self.spawned
        print(f"[watch] capture start: event at {self.event_at:.3f}, recording requested {self.spawned:.3f}, "
              f"first bytes {self.file_ready_at:.3f} (recorder startup {self.startup_s:.3f}s)", flush=True)

    def stop(self) -> None:
        self.stopped = time.time()
        self.proc.send_signal(signal.SIGINT)
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()

    def clock_facts(self) -> dict:
        """What this capture can and cannot say about its own timeline.

        The watcher cannot play a click train into a live conversation, so its clock is NOT measured the way
        the on-demand chain's is. What it can measure is how much time the recorder lost: wall time from spawn
        to stop versus the audio it actually wrote. Reporting that is the difference between "we do not know
        our start" and "we are pretending we do".
        """
        elapsed = getattr(self, "stopped", None)
        elapsed = (elapsed - self.spawned) if elapsed else None
        captured = None
        try:
            with wave.open(str(self.path), "rb") as w:
                captured = w.getnframes() / w.getframerate()
        except Exception:
            pass
        lost = round(elapsed - captured, 3) if (elapsed is not None and captured is not None) else None
        return {"clock_measured": False,
                "time_basis": ("unmeasured: watcher capture, no marker can be played into a live "
                               "conversation"),
                "recorder_lost_s": lost,
                # Item 421: the startup is a MEASURED number, not an inference, and it travels with the row so a short
                # span can be attributed to the recorder instead of to the person who was asked to speak.
                "recorder_startup_s": getattr(self, "startup_s", None)}


_ACTIVE: dict[str, Capture | None] = {"capture": None}


def _terminate(signum, _frame):
    """Stop the recorder before dying. Without this, SIGTERM kills the watcher and orphans parec,
    which keeps the microphone open and recording - verified by an independent review, which sent a
    real SIGTERM and found the stand-in recorder still alive."""
    cap = _ACTIVE.get("capture")
    if cap is not None:
        cap.stop()
        _ACTIVE["capture"] = None
    raise SystemExit(128 + signum)


# --- item 405: the detector asks for WORDS before it calls something a reply ---------------------------------
# Two false replies reached the live log in one day because the detector decides on energy and periodicity alone:
# an espeak render (gap 0.793) and a segment indistinguishable from the render itself (gap 1.587). Item 404 proved the
# missing check is cheap. This is where it is used - on CANDIDATES only, never on every capture.
WORD_CHECK_TIMEOUT_S = 60.0


def periodic_fraction(wav_path: str, start_s: float, dur_s: float) -> float | None:
    """Fraction of frames in the segment that are periodic enough to be a voice (autocorrelation > 0.45).

    Returns None when the audio cannot be read, so a missing measurement is never mistaken for a low one.
    """
    try:
        import wave as _wave
        import array as _array
        w = _wave.open(str(wav_path))
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
        w.close()
        a = _array.array("h")
        a.frombytes(raw)
        if w.getnchannels() == 2:
            a = _array.array("h", a[0::2])
    except (OSError, EOFError, _wave.Error, ValueError):
        return None
    i0, i1 = int((start_s or 0.0) * sr), int(((start_s or 0.0) + (dur_s or 0.0)) * sr)
    seg_all = a[max(0, i0):min(len(a), i1)]
    hop = max(1, int(0.05 * sr))
    lo, hi = int(sr / 350), int(sr / 60)
    total = periodic = 0
    for st in range(0, max(0, len(seg_all) - hop), hop):
        seg = seg_all[st:st + hop]
        if not seg:
            continue
        mean = sum(seg) / len(seg)
        seg = [v - mean for v in seg]
        energy = sum(v * v for v in seg)
        if energy <= 0:
            continue
        total += 1
        best = 0.0
        for lag in range(lo, min(hi, len(seg) - 1)):
            num = sum(seg[i] * seg[i + lag] for i in range(len(seg) - lag))
            den = energy
            # a lagged autocorrelation, normalised so a stationary wobble does not score as a voice
            r = num / den if den else 0.0
            if r > best:
                best = r
        if best > 0.45:
            periodic += 1
    return (periodic / total) if total else None


def speech_band_share(wav_path: str, start_s: float, dur_s: float) -> tuple[float, float] | None:
    """(share of energy in 300-3000 Hz, share below 200 Hz) for a segment.

    Measured on the two false replies and one control: periodicity alone does NOT separate a rumble from a voice - the
    retracted 18:17 row scores 0.217 and the synthetic espeak capture scores 0.571, both "periodic", because a 76 Hz hum
    correlates with itself perfectly. Speech-band share does separate them: control 84.5%, false reply 46.9%, synthetic
    3.6%. Returns None when unreadable, so a missing measurement is never read as a low one.
    """
    try:
        import array as _array
        import cmath
        import wave as _wave
        w = _wave.open(str(wav_path))
        sr, ch = w.getframerate(), w.getnchannels()
        raw = w.readframes(w.getnframes())
        w.close()
        a = _array.array("h")
        a.frombytes(raw)
        if ch == 2:
            a = _array.array("h", a[0::2])
    except (OSError, EOFError, _wave.Error, ValueError):
        return None
    i0 = int((start_s or 0.0) * sr)
    i1 = int(((start_s or 0.0) + (dur_s or 0.0)) * sr)
    seg = a[max(0, i0):min(len(a), i1)]
    n = len(seg)
    if n < 256:
        return None
    mean = sum(seg) / n
    seg = [v - mean for v in seg]
    # Goertzel-free coarse DFT over the bands we care about, at 32 Hz resolution
    import math
    step = max(1, n // 2048)
    xs = seg[::step]
    m = len(xs)
    if m < 128:
        return None
    energy = [0.0] * (m // 2)
    win = [0.5 - 0.5 * math.cos(2 * math.pi * i / (m - 1)) for i in range(m)]
    xs = [xs[i] * win[i] for i in range(m)]
    # real FFT by hand would be slower than numpy when present; use numpy if available, else a coarse DFT
    try:
        import numpy as np
        spec = np.abs(np.fft.rfft(np.asarray(xs))) ** 2
        freqs = np.fft.rfftfreq(m, step / sr)
        tot = float(spec.sum()) or 1.0
        sp = float(spec[(freqs >= 300) & (freqs <= 3000)].sum()) / tot
        low = float(spec[freqs < 200].sum()) / tot
        return sp, low
    except ImportError:
        return None


def word_check(wav_path: str, start_s: float, dur_s: float, model: str = "base.en") -> dict:
    """Transcribe a candidate segment. Bounded, one model per process, and FAILS OPEN: an unavailable ASR returns
    UNAVAILABLE and never vetoes a possible reply, because a check that silences real people is worse than one that
    admits it cannot tell (item 405's refute condition)."""
    t0 = time.time()
    try:
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        import transcribe_capture as tc                                  # noqa: PLC0415 - heavy import, on demand only
    except Exception as e:                                               # noqa: BLE001 - reported, never swallowed
        return {"verdict": "UNAVAILABLE", "words": "", "error": f"{type(e).__name__}: {e}"}
    import contextlib
    import io
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = tc.main(["--wav", str(wav_path), "--start", f"{start_s:.3f}",
                          "--end", f"{(start_s or 0.0) + (dur_s or 0.0):.3f}",
                          "--model", model, "--timeout", f"{WORD_CHECK_TIMEOUT_S:.0f}", "--json"])
    except Exception as e:                                               # noqa: BLE001
        return {"verdict": "UNAVAILABLE", "words": "", "error": f"{type(e).__name__}: {e}"}
    words = ""
    try:
        words = (json.loads(buf.getvalue()) or {}).get("words", "") or ""
    except (json.JSONDecodeError, TypeError):
        words = ""
    return {"verdict": "SPEECH" if rc == 0 else ("NO_SPEECH" if rc == 7 else "UNAVAILABLE"),
            "words": words, "rc": rc, "elapsed_s": round(time.time() - t0, 1)}


# Item 431, MEASURED: the two false rows the item-430 proof caught had reply levels of 0.0053 and 0.0021 rms while the
# prompt's own bleed in the same capture measured 0.0581 and 0.0532 - a reply/bleed ratio of 0.09 and 0.04. Every row this
# lane ever judged speech-like sits at 1.01-3.10, and the two rows a human had already retracted by hand sit at 0.06 and
# 0.22. So the separating quantity is not an absolute level (known-good speech in a capture is far quieter than the clips:
# clips 0.75-0.95 peak, capture segments <= 0.074) but whether the candidate is louder than the prompt's own bleed.
# NOTE: there is deliberately no BLEED_RATIO_MIN constant. One existed while the veto was being tried; keeping an unused
# threshold in the module would invite the next agent to re-arm it. The withdrawal and its numbers are documented below.


def _seg_rms(wav_path: str, start_s: float, dur_s: float) -> float | None:
    """rms of one segment, or None when it cannot be read (never silently 0)."""
    try:
        import array as _arr
        with wave.open(str(wav_path), "rb") as w:
            sr = w.getframerate()
            a = max(0, int(start_s * sr))
            n = max(1, int(dur_s * sr))
            w.setpos(min(a, w.getnframes()))
            frames = w.readframes(n)
        x = _arr.array("h")
        x.frombytes(frames[: len(frames) - (len(frames) % 2)])
        if not x:
            return None
        return (sum(v * v for v in x) / len(x)) ** 0.5 / 32768.0
    except Exception:
        return None


def classify_candidate(reaction_present: bool, wav_path: str | None, reply: dict | None,
                       word_check_enabled: bool = True,
                       bleed_end_s: float | None = None) -> tuple[str | None, dict]:
    """Decide whether an energy candidate is really a reply. Returns (downgraded_class_or_None, word_check record).

    The word check may only DOWNGRADE when the segment ALSO lacks speech-like periodicity: a quiet human reply that
    the recogniser misses still has a voice's autocorrelation structure, and silencing real people is the one failure
    this lane cannot afford.
    """
    if not reaction_present or not wav_path or not reply:
        return None, {}
    start, dur = reply.get("start_s"), reply.get("duration_s")
    if start is None or dur is None:
        return None, {}
    # Item 431: MEASURE the candidate against the prompt's own bleed and RECORD it. There is deliberately NO veto here.
    # A ratio < 1.0 veto was implemented and then withdrawn because it failed the item's own refute condition: applied to
    # the existing log it bucketed the lane's ONLY human-reply candidate (2026-12-13T10:44:56, annotated HUMAN_REPLY,
    # ratio 0.551) together with the two false rows the item-430 proof caught (0.079 and 0.018). A soft or distant voice
    # is quieter than a loud prompt's bleed, so no level rule can separate them yet; a floor that excludes real speech is
    # the same defect in the other direction. Until one measured real reply exists to place the boundary, the ratio is a
    # recorded fact (it travels on the row) and nothing is rejected by it.
    bleed_facts: dict = {}
    if bleed_end_s is not None:
        bleed = _seg_rms(wav_path, 0.0, float(bleed_end_s))
        cand = _seg_rms(wav_path, float(start), float(start) + float(dur))
        if bleed and cand and bleed > 0:
            ratio = round(cand / bleed, 3)
            bleed_facts = {"bleed_rms": round(bleed, 5), "candidate_rms": round(cand, 5),
                           "bleed_ratio": ratio, "bleed_end_s": round(float(bleed_end_s), 3),
                           "bleed_veto": False,
                           "bleed_note": ("recorded, not enforced: a <1.0 ratio also describes a soft real voice "
                                          "(the lane's only HUMAN_REPLY candidate measures 0.551)")}
    if not word_check_enabled:
        # the bleed measurement stands on its own: it must not disappear just because the recogniser is switched off
        return None, bleed_facts
    wc = word_check(wav_path, float(start), float(dur))
    if bleed_facts:
        wc.update(bleed_facts)
    periodic = periodic_fraction(wav_path, float(start), float(dur))
    bands = speech_band_share(wav_path, float(start), float(dur))
    wc["periodic_fraction"] = None if periodic is None else round(periodic, 3)
    wc["speech_band_share"] = None if bands is None else round(bands[0], 3)
    wc["low_band_share"] = None if bands is None else round(bands[1], 3)
    # Item 437, MEASURED - and the answer is that this safeguard CANNOT work, so it stays conservative.
    # The branch below is "no words recognised, but the audio carries voice-band energy: do NOT veto a possible real
    # reply". Two questions had to be settled by measurement, and the first attempt at both was wrong:
    #   1. Does real speech reach the floor? The old value was 0.60. Measured over reply-sized windows (0.32-1.90 s), the
    #      stored prompt clip and the espeak probe score 0.502-0.904: real speech DIPS BELOW 0.60 for long reply windows
    #      (1.80 s -> 0.502-0.554). So the protection is unreachable exactly for the longest replies.
    #   2. Can a lower floor separate rumble from speech? NO. Measured on the row's own stored start/duration across every
    #      capture segment in the log, the capture population reaches 0.582 (row 11:20:51) and 0.520 (row 13:11:23) while
    #      real speech bottoms out at 0.502 - THE POPULATIONS OVERLAP, margin -0.080. A floor of 0.30 was tried and
    #      withdrawn in the same session because it lets the 0.520 and 0.582 rumble rows through as possible replies.
    # A note that appeared earlier in item 437 quoted 0.23 for real speech: that was an artifact of passing an END time
    # where speech_band_share takes a DURATION (2.6 s instead of the segment's 0.3-1.2 s), which is why the numbers moved
    # when the call was corrected. The figures above are from the corrected call.
    # CONSEQUENCE, accepted deliberately: this branch stays effectively unreachable for real speech, which is the
    # FAIL-CLOSED direction - a reply the recogniser misses is reported as unmeasurable_no_words rather than risk
    # publishing rumble as a human reply. The presence confirmation (item 432) is what actually protects a real reply, and
    # the row always records the band share, the floor and which branch decided (item 437(c)).
    SPEECH_BAND_FLOOR = 0.60      # conservative on purpose: a lower floor admits measured rumble (0.582) as speech
    if wc["verdict"] == "NO_SPEECH" and (bands is None or bands[0] < SPEECH_BAND_FLOOR):
        wc["decided_by"] = "word_check+speech_band"
        # item 437(c): the row must show the value and the floor, so a reader can see why it was binned
        wc["band_floor"] = SPEECH_BAND_FLOOR
        wc["why"] = (f"the recogniser found no words AND the speech-band share "
                     f"{'is unreadable' if bands is None else round(bands[0], 3)} is below the measured floor "
                     f"{SPEECH_BAND_FLOOR}")
        return "unmeasurable_no_words", wc
    if wc["verdict"] == "NO_SPEECH":
        # no words recognised, but the audio carries voice-band energy: do NOT veto a possible real reply
        wc["decided_by"] = "speech_band_over_recogniser"
        wc["band_floor"] = SPEECH_BAND_FLOOR
        wc["why"] = (f"the recogniser found no words but the speech-band share {round(bands[0], 3)} is at or above the "
                     f"measured floor {SPEECH_BAND_FLOOR}: a possible real reply is NOT vetoed")
        return None, wc
    wc["decided_by"] = "word_check" if wc["verdict"] == "SPEECH" else "unavailable"
    if bleed_end_s is not None:
        bleed = _seg_rms(wav_path, 0.0, float(bleed_end_s))
        cand = _seg_rms(wav_path, float(start), float(start) + float(dur))
        if bleed and cand and bleed > 0:
            wc["bleed_rms"] = round(bleed, 5)
            wc["candidate_rms"] = round(cand, 5)
            wc["bleed_ratio"] = round(cand / bleed, 3)
    return None, wc


def classify(reaction_present: bool, playbacks_in_session: int, invalid_span: bool) -> str:
    """Which of the three things happened. "Nobody replied" and "our own rig consumed the reply window" are
    different facts, and a rate that adds them together describes neither.

    Measured 2026-12-12: a drill playing a clip and then a second clip produced gap_s null and the rate 0.00,
    with the row explaining only "no speech ... after playback end" - while the second clip had registered as
    another playback stream and been merged into the same session by design, so no reply could have been
    measured in that session at all.
    """
    if invalid_span:
        return "unmeasurable_invalid_span"
    # Item 441 REFUTE CONDITION, settled by item 357's existing rule and test: a merged session KEEPS the class
    # reply_measured, because the reply really was heard - re-ordering these two checks would hide a real reply, which is
    # the worse error. What changes is the COUNT: the report refuses a merged row as usable (playbacks_in_session must be
    # 1) and names it in merged_but_stored_as_reply, so a session covering two playbacks is never counted even though it
    # is honestly labelled. An earlier draft of item 441 re-ordered these lines; that draft was reverted because it
    # relabelled a heard reply as unmeasurable, and this comment exists so the ordering is not "fixed" again.
    if reaction_present:
        return "reply_measured"
    if playbacks_in_session > 1:
        return "unmeasurable_rig_audio_joined"
    return "no_audible_speech"


def write_heartbeat(log_path: pathlib.Path, playbacks_observed: int, source: str,
                    window_s: float) -> dict:
    """One row proving the watcher was alive at this moment, carrying NO playback.

    Every rate in report() filters heartbeat rows out before it counts anything, so adding this row cannot move a
    numerator or a denominator (item 374's refute condition). What it adds is attributable silence.
    """
    row = {"schema": "chatterbox.play_watch.v1", "heartbeat": True, "at": _now(),
           "heartbeat_s": HEARTBEAT_S, "playbacks_observed": playbacks_observed,
           "source": source, "reply_window_s": window_s,
           # Explicit: this row is not an attempt, so a reader or a script cannot mistake it for one.
           "attempt": None, "playbacks_in_session": 0, "reply_classification": "heartbeat"}
    with log_path.open("a") as fh:
        fh.write(json.dumps(row) + "\n")
    return row


def heartbeat_due(now: float, last_heartbeat: float, interval: float) -> bool:
    """Whether a liveness beat is owed. Deliberately takes NO capture state: the beat must be written whether or
    not a capture is in progress, or a long capture leaves the watcher's own liveness unrecorded (item 375)."""
    return (now - last_heartbeat) >= interval


# Item 416, measured: `espeak-ng -w file.wav` opens an audio stream of its own (an idle 12 s control period produced
# ZERO sink-input events; running espeak-ng alone produced one; AUDIODEV=null and friends do not stop it). The drill
# synthesizes its prompt with espeak-ng and then plays it with paplay, so every synthesized prompt produced TWO streams,
# was counted as playbacks_in_session 2, and was therefore classified unmeasurable_rig_audio_joined - a session that can
# never measure a reply. The synthesizer's stream is not a prompt playback, so it is not counted.
_SYNTHESIZER_APPS = {"espeak-ng", "espeak", "espeak-ng.exe"}

# Item 442: which applications count as THIS LANE playing its prompt. Measured 2026-12-12/13: no row recorded the playing
# app, so a video the operator watched was indistinguishable from our prompt and its dialogue was classified as a reply
# on three live rows. The default is the name this lane's own tooling sets (item 416: drill and entry mark their stream
# "chatterbox-drill"); the env var exists so a different player can be added without editing code, and an empty value
# restores the old count-everything behaviour explicitly rather than by accident.
PROMPT_APPS = {"chatterbox-drill"} | {
    a.strip().lower() for a in (os.environ.get("CHATTERBOX_PROMPT_APPS") or "").split(",") if a.strip()
}
# Item 442, MEASURED: `application.name` is NOT a usable discriminator here - paplay reports "paplay" whatever
# PULSE_PROP_application.name is set to (measured 2026-12-13: with PULSE_PROP=firefox and =chatterbox-drill both streams
# read application.name = "paplay"). An app allowlist would therefore have refused the lane's OWN prompt. What does
# distinguish them is `media.name`, which carries the file being played ("/tmp/espeak_probe.wav" versus the stored prompt
# clip). So the prompt test is: the stream's media.name must name the prompt clip this lane ships. Anything else that can
# be resolved is someone else's audio.
PROMPT_CLIP_NAMES = {"prompt.wav"} | {
    n.strip().lower() for n in (os.environ.get("CHATTERBOX_PROMPT_MEDIA") or "").split(",") if n.strip()
}


def prompt_app_decision(app: str | None, media_name: str | None = None) -> str:
    """Item 442: is the stream that opened this session OUR prompt, someone else's audio, or unknown?

    unknown -> "count": a stream whose identity cannot be read is still counted, because refusing unreadable evidence
    would silently stop measuring real prompt playbacks. Resolvable and matching the lane's prompt clip, or its app
    allowlist -> "count". Resolvable and matching neither -> "not_the_prompt": a video the operator is watching is not a
    reaction to our prompt, and its dialogue must not be counted as one.
    """
    if media_name:
        base = str(media_name).strip().rsplit("/", 1)[-1].lower()
        if base in PROMPT_CLIP_NAMES:
            return "count"
    if app and str(app).strip().lower() in PROMPT_APPS:
        return "count"
    if media_name or app:
        return "not_the_prompt"
    # Item 442 (review finding): an UNIDENTIFIABLE stream must not be able to become a human reply. It is its own class,
    # so it is neither counted as a reaction nor silently dropped - the row exists, is visible in the could-not-measure
    # split, and says the stream could not be identified. Counting it (the first draft) codified exactly the hole the
    # item was opened to close: a media player that publishes no media.name would have been scored as a reply.
    return "unidentified"


def forced_unresolved_scope(value: str | None) -> str:
    """Which sessions the item-423 test hook applies to: "first", "all", or "none" (item 423 follow-up).

    Review finding: the hook was documented as "first session only" but the value "1" forced EVERY session, so a
    multi-session run could silently produce all-bound evidence while the docs said otherwise. One value, one meaning:
      "first" -> the first session of the run only
      "all"   -> every session
      anything else (including the old "1") -> none, and the caller says so instead of guessing
    """
    v = (value or "").strip().lower()
    if v == "first":
        return "first"
    if v == "all":
        return "all"
    return "none"


def session_end_decision(removed: str, counted_inputs: set[str]) -> str:
    """Does this 'remove' event end the session? (item 422)

    Returns "close" only when the end can be ATTRIBUTED to a stream counted into this session. Everything else is
    "ignore" and the session ends on the bound instead:

      counted ids present, removed is one of them   -> close   (the prompt's own stream ended)
      counted ids present, removed is something else -> ignore  (item 419: a synthesizer or another sink's stream)
      counted ids present, removed is empty          -> ignore  (cannot attribute it)
      no counted ids at all, anything                -> ignore  (nothing in this session could ever be attributed)

    Failing closed here is only safe because the caller enforces MAX_SESSION_S, so an unattributable session ends on a
    named bound rather than holding the microphone open.
    """
    if not removed:
        return "ignore"
    if not counted_inputs:
        return "ignore"
    return "close" if removed in counted_inputs else "ignore"


def _capture_seconds(path) -> float:
    """How much audio a capture file actually holds (item 421). Used to tell an early-ended session from a silent room."""
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / w.getframerate()
    except Exception:
        return float("nan")


def _media_name_for_input(input_id: str) -> str | None:
    """Item 442: the `media.name` of a sink-input - the file/stream it is playing. This, not application.name, is what
    separates this lane's prompt from other audio on the same sink (paplay reports "paplay" for everything)."""
    try:
        q = subprocess.run(["pactl", "list", "sink-inputs"], capture_output=True, text=True, timeout=5)
    except Exception:
        return None
    current = None
    for line in q.stdout.splitlines():
        t = line.strip()
        if t.startswith("Sink Input #"):
            current = t.split("#", 1)[1].strip()
        elif current == str(input_id) and t.startswith("media.name ="):
            return t.split("=", 1)[1].strip().strip('"') or None
    return None


def _app_for_input(input_id: str) -> str | None:
    """The application.name of a sink-input (item 416). Used to recognise a synthesizer's own output stream."""
    try:
        q = subprocess.run(["pactl", "list", "sink-inputs"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    current = None
    for line in q.stdout.splitlines():
        line = line.strip()
        if line.startswith("Sink Input #"):
            current = line.split("#", 1)[1].strip()
        elif current == input_id and line.startswith("application.name ="):
            return line.split("=", 1)[1].strip().strip('"')
    return None


def _sink_for_input(input_id: str) -> str | None:
    """Which sink an input is playing to (item 401). The watcher used to count every sink-input as a render, so any
    browser tab or notification produced a phantom playback."""
    try:
        q = subprocess.run(["pactl", "list", "sink-inputs"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    current, sink_idx = None, None
    for line in q.stdout.splitlines():
        line = line.strip()
        if line.startswith("Sink Input #"):
            current = line.split("#", 1)[1].strip()
            sink_idx = None
        elif current == input_id and line.startswith("Sink:"):
            sink_idx = line.split(":", 1)[1].strip()
            break
    if sink_idx is None:
        return None
    try:
        r = subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in r.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].strip() == sink_idx:
            return parts[1].strip()
    return None


def _watched_sink(explicit: str | None) -> str | None:
    """The sink this watcher should believe. Explicit wins; else the Jabra the drill plays to; else the default sink."""
    if explicit:
        return explicit
    try:
        r = subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True, text=True, timeout=5)
        for line in r.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and "Jabra" in parts[1]:
                return parts[1].strip()
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        r = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def should_split_session(capture_open: bool, in_reply_window: bool, new_input: str | None) -> bool:
    """Item 440: is this new playback a SEPARATE measurement, or the same session still live?

    Split only when a capture is open AND the previous counted playback has already ended (its reply window is running)
    AND there is an input to attribute. An OVERLAPPING playback (the previous stream is still playing - no reply window
    yet) must NOT split: a reply heard while two prompts are playing cannot be attributed to either one, so merging and
    refusing to count (item 419) stays correct there. Measured 2026-12-13: 66 merged sessions in a day, 48 with no
    ended_by and no reply block at all, all of them sequential playbacks this rule now separates.
    """
    return bool(capture_open and in_reply_window and new_input)


def _session_class(prompt_decision: str, reaction_present: bool, covered: int) -> str:
    """Item 442: the class for a session, given what opened it.

    not_the_prompt -> unmeasurable_not_the_prompt (someone else's audio: never a reaction to our prompt)
    unidentified   -> unmeasurable_unidentified_stream (fail-closed: an unidentifiable stream is not a human reply)
    count          -> the ordinary classification
    """
    if prompt_decision == "not_the_prompt":
        return "unmeasurable_not_the_prompt"
    if prompt_decision == "unidentified":
        return "unmeasurable_unidentified_stream"
    return classify(reaction_present, covered, False)


def _short_span_reason(end_s: float, cap, span_rms: float | None, post_rms: float | None,
                       interp: str) -> str:
    """Item 439: state what the audio supports, never a bare cause. Both levels are quoted so a reader can check the
    claim against the numbers."""
    startup = getattr(cap, "startup_s", float("nan"))
    held = _capture_seconds(cap.path) if hasattr(cap, "path") else float("nan")
    head = (f"playback span {end_s:.3f}s under {MIN_PLAYBACK_S}s (recorder startup {startup:.3f}s, capture holds "
            f"{held:.3f}s)")
    if interp == "late_started_capture":
        return (f"{head}: audio IS present in the span ({span_rms:.5f} rms vs {post_rms:.5f} after it, "
                f"{span_rms / post_rms:.1f}x) - the recorder started after the playback had begun")
    if interp == "short_or_quiet_stream":
        return (f"{head}: no distinct playback audio in the span ({span_rms:.5f} rms vs {post_rms:.5f} after it) - "
                f"the stream itself was shorter or quieter than a playback, so this is NOT evidence of a "
                f"late-started capture")
    return f"{head}: the span's audio could not be read, so no cause is claimed"


def watch(source: str, window_s: float, once: bool, latency_s: float, turn_id: str | None,
          log_path: pathlib.Path, sink: str | None = None, max_session_s: float = MAX_SESSION_S) -> int:
    stamp = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")
    run_dir = OUT_ROOT / f"watch-{stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _terminate)
    events = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, text=True, bufsize=1)
    attempts = 0
    playbacks_observed = 0
    capture: Capture | None = None
    playback_end: float | None = None
    deadline: float | None = None          # when to stop listening for a reply
    session_end_reason: str | None = None  # "counted_stream_end" | "session_bound" (item 422)
    in_session = 0                          # playbacks covered by the current capture
    # Item 419: which sink-inputs this session actually counted. A 'remove' for anything else (a synthesizer stream, a
    # notification, another sink's audio) must NOT close a session: doing so recorded a 0.18 s span for a 2.6 s prompt -
    # the captures were 10.2 s long while the rows claimed the recorder started after the stream. That mislabelled 61
    # sessions of the day as unmeasurable_invalid_span when the recorder had in fact captured the whole prompt.
    counted_inputs: set[str] = set()
    session_app: str | None = None      # item 442: the app that opened the current session
    session_media: str | None = None    # item 442: the media.name that opened it (the real discriminator)
    watched_sink = _watched_sink(sink)
    ignored_playbacks = 0
    unfiltered = 0
    print(f"[watch] watching playback on {watched_sink or 'ANY sink (could not determine one)'}", flush=True)
    last_heartbeat = time.time()
    # Item 380: state when liveness recording BEGAN, instead of leaving the report to infer it from the first
    # heartbeat row (item 377 had to do exactly that, and a late first beat would mark real observation as
    # unattributed). The marker is neither a session nor a beat.
    # Item 385: say what this start INHERITED, so a cadence change announces itself instead of being discoverable
    # only by noticing that a row's heartbeat_s came back different.
    prev_beat = None
    try:
        with log_path.open() as fh:
            for line in fh:
                if '"heartbeat"' in line:
                    try:
                        cand = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if cand.get("heartbeat"):
                        prev_beat = cand
    except OSError:
        prev_beat = None
    prev_interval = (prev_beat or {}).get("heartbeat_s")
    marker = {"schema": "chatterbox.play_watch.v1", "mechanism_started": True, "at": _now(),
              "beat_interval_s": HEARTBEAT_S, "version": "play_watcher.v1",
              "previous_interval_s": prev_interval,
              "previous_interval_row_at": (prev_beat or {}).get("at"),
              "interval_changed": (prev_interval is not None and float(prev_interval) != float(HEARTBEAT_S)),
              "source": source, "reply_window_s": window_s,
              "attempt": None, "playbacks_in_session": 0, "reply_classification": "mechanism_started"}
    with log_path.open("a") as fh:
        fh.write(json.dumps(marker) + "\n")

    def finalise(cap: Capture, end_s: float, covered: int, ended_by: str = "counted_stream_end") -> None:
        """Measure the capture and log it. A span too short to be a real playback is reported as
        invalid, never as a measured absence: 0.00 s is what a late-started capture looks like, and
        it must not be counted as "nobody replied"."""
        nonlocal turn_id
        if end_s < MIN_PLAYBACK_S:
            # Item 439: measure before claiming. A span is compared with the audio AFTER it in the same capture: if the
            # span is carrying playback audio it stands out against the tail; if it does not, nothing was playing and
            # this was a very short/quiet stream, not a recorder that started late.
            _span_rms = _seg_rms(str(cap.path), 0.0, max(end_s, 0.005))
            _tail_from = max(end_s, 0.005)
            _post_rms = _seg_rms(str(cap.path), _tail_from, 1.0)
            if _span_rms is None or _post_rms is None:
                _interp = "unmeasured"
            elif _span_rms >= 2.0 * _post_rms:
                _interp = "late_started_capture"
            else:
                _interp = "short_or_quiet_stream"
            record = {"schema": "chatterbox.play_watch.v1", "attempt": attempts,
                      "capture": str(cap.path), "playbacks_in_session": covered,
                      "beat_interval_s": HEARTBEAT_S,
                      "playback_end_s": round(end_s, 3), "invalid_playback_span": True,
                      "ended_by": ended_by,
                      "reply_classification": classify(False, covered, True),
                      **cap.clock_facts(),
                      # Item 421: this used to blame the hand-off with a bare constant. It now carries the two
                      # numbers that decide the question - what the recorder's own startup was, and how much audio the
                      # capture actually holds - so the fault is attributed to the recorder on evidence. A span far
                      # shorter than the capture itself means the session ended early, not that the room was silent.
                      # Item 439: this used to ASSERT "this is an INSTRUMENT fault" for any short span. Two live rows
                      # (12:39:39 and 12:56:01) showed the claim was not earned: one had no distinct playback audio in
                      # the claimed span at all. The row now measures the span against the audio that follows it and
                      # names the interpretation the numbers support.
                      "span_rms": (None if _span_rms is None else round(_span_rms, 5)),
                      "post_span_rms": (None if _post_rms is None else round(_post_rms, 5)),
                      "span_interpretation": _interp,
                      "reason": _short_span_reason(end_s, cap, _span_rms, _post_rms, _interp),
                      "reaction_present": False, "gap_s": None, "at": _now()}
            with log_path.open("a") as fh:
                fh.write(json.dumps(record) + "\n")
            print(f"[watch] {attempts}: invalid span ({end_s:.2f}s), nothing measured", flush=True)
            return
        result = rc.detect(cap.path, end_s, 4.0, 0.30, 4.0, None, latency_s)
        record = {"schema": "chatterbox.play_watch.v1", "attempt": attempts,
                  "capture": str(cap.path), "playbacks_in_session": covered, "ended_by": ended_by,
                  "beat_interval_s": HEARTBEAT_S,
                  "playback_sink": watched_sink, "playback_app": session_app,
                  "playback_media": session_media,
                  **({"rehearsal": True} if os.environ.get("CHATTERBOX_REHEARSAL") else {}),
                  # Item 411: a session the operator caused (a test playback, a drill, a rig probe) is not the room's
                  # behaviour. Marked at creation so the receipt can report live-only numbers beside the totals.
                  **({"test_traffic": True} if os.environ.get("CHATTERBOX_TEST_TRAFFIC") else {}),
                  "playback_end_s": round(end_s, 3), "rig_latency_s": latency_s,
                  **cap.clock_facts(),
                  "reaction_present": result["reaction_present"],
                  "reply_classification": _session_class(
                      prompt_app_decision(session_app, session_media), result["reaction_present"], covered),
                  "refusal_code": result.get("refusal_code"),
                  "reason": result.get("reason"), "gap_s": result.get("gap_s"),
                  "reply": result.get("reply"), "turn_id": turn_id, "at": _now()}
        # Item 405: an energy candidate must survive a word check before it is called a reply.
        downgraded, word_check_record = classify_candidate(
            bool(result["reaction_present"]), str(cap.path), result.get("reply"),
            word_check_enabled=not os.environ.get("CHATTERBOX_NO_WORD_CHECK"), bleed_end_s=end_s)
        if word_check_record:
            record["word_check"] = word_check_record
        if downgraded:
            record["reply_classification"] = downgraded
            record["downgraded_from"] = "reply_measured"
            record["reason"] = (f"energy candidate rejected by the word check: no words recognised and speech-band "
                                f"energy {word_check_record.get('speech_band_share')} below 0.60")
            print(f"[watch] {attempts}: candidate NOT counted as a reply ({downgraded})", flush=True)
            with log_path.open("a") as fh:
                fh.write(json.dumps(record) + "\n")
            return
        if result["reaction_present"] and turn_id:
            # Carry the clock facts into the corpus row. An independent review of this change found the
            # watcher-filed row stored clock_measured null while the log record beside it said false and gave
            # a lost-time figure: two records of one capture disagreeing about its time basis.
            _cf = cap.clock_facts()
            _clock_args = ["--clock-measured", "true" if _cf["clock_measured"] else "false"]
            _ref = os.environ.get("CHATTERBOX_REFERENCE_TEXT")
            if _ref:
                _clock_args += ["--reference-text", _ref]
            if _cf.get("recorder_lost_s") is not None:
                _clock_args += ["--recorder-lost-s", str(_cf["recorder_lost_s"])]
            record["filed"] = rc.main(
                ["detect", "--capture", str(cap.path), "--playback-end-s", str(end_s),
                 "--latency-s", str(latency_s), "--turn-id", turn_id] + _clock_args) == 0
        elif result["reaction_present"]:
            record["filed"] = False
            record["filed_reason"] = "no --turn-id supplied; reaction measured but not filed"
        with log_path.open("a") as fh:
            fh.write(json.dumps(record) + "\n")
        print(f"[watch] {attempts}: " +
              (f"reply measured, gap {record['gap_s']}s" if record["reaction_present"]
               else f"no reply ({record['reason']})"), flush=True)

    try:
        while True:
            # Never sleep through the reply window: overlapping playbacks arrive as events while we
            # wait, and a blocking sleep both missed them (2 of 3 attempts in a back-to-back test) and
            # produced a bogus 0.00 s playback_end.
            ready, _, _ = select.select([events.stdout], [], [], 0.25)   # type: ignore[list-item]
            eof = False
            if ready:
                line = events.stdout.readline()          # type: ignore[union-attr]
                if not line:
                    eof = True                            # subscription closed
                else:
                    line = line.strip()
                    if "on sink-input" in line:
                        if "'new'" in line:
                            # Item 401: believe only a playback on the sink this watcher was told to watch, and say
                            # which sink each one came from. If we cannot tell, count it and SAY so - a watcher that
                            # silently stops hearing the drill is worse than one that hears too much.
                            inp = line.split("#", 1)[1].strip().split()[0] if "#" in line else ""
                            app = _app_for_input(inp) if inp else None
                            if app and app.lower() in _SYNTHESIZER_APPS:
                                # Item 416: a synthesizer writing its prompt IS the prompt being prepared, not a
                                # second playback. Counting it merged every synthesized drill run into a session that
                                # could never measure a reply (playbacks_in_session 2 -> unmeasurable_rig_audio_joined).
                                print(f"[watch] ignoring synthesizer stream {inp} ({app}) - not a prompt playback",
                                      flush=True)
                                continue
                            got = _sink_for_input(inp) if inp else None
                            if watched_sink is None or got is None:
                                unfiltered += 1
                                matches = True
                            else:
                                matches = got == watched_sink
                            if not matches:
                                ignored_playbacks += 1
                                print(f"[watch] ignored playback on {got} (watching {watched_sink})", flush=True)
                                # Item 401b: a busy machine must be VISIBLE, not silently inflating playbacks.
                                with log_path.open("a") as fh:
                                    fh.write(json.dumps({"schema": "chatterbox.play_watch.v1", "at": _now(),
                                                         "attempt": None, "playbacks_in_session": None,
                                                         "reply_classification": "playback_ignored",
                                                         "playback_sink": got,
                                                         "watched_sink": watched_sink}) + "\n")
                                continue
                            playbacks_observed += 1
                            if capture is None:
                                attempts += 1
                                session_app = app          # item 442: who opened this session
                                session_media = _media_name_for_input(inp) if inp else None
                                capture = Capture(source, run_dir / f"capture-{attempts:02d}.wav")
                                _ACTIVE["capture"] = capture
                                in_session = 0
                                # Item 423 test hook: "an id that cannot be resolved" is a real condition (item 401's
                                # `_sink_for_input` returns None when a stream is gone or unlisted). This makes the
                                # FIRST session behave exactly like that, so the bound can be exercised live without a
                                # 120 s wait. It is not a new behaviour: it only chooses which of the two existing
                                # branches this session takes, and the row says which mechanism ended it.
                                _raw = os.environ.get("CHATTERBOX_FORCE_UNRESOLVED_IDS")
                                _scope = forced_unresolved_scope(_raw)
                                if _raw is not None and _scope == "none":
                                    print(f"[watch] ignoring CHATTERBOX_FORCE_UNRESOLVED_IDS={_raw!r}: the only values "
                                          f"with a meaning are 'first' (first session) and 'all'", flush=True)
                                if _scope == "all" or (_scope == "first" and attempts == 1):
                                    print(f"[watch] test hook: treating sink-input {inp or '(no id)'} as unresolvable "
                                          f"for this session (CHATTERBOX_FORCE_UNRESOLVED_IDS={_scope})", flush=True)
                                    counted_inputs = set()
                                else:
                                    counted_inputs = {inp} if inp else set()
                            elif inp:
                                # Item 440: a playback that starts AFTER the previous counted playback has ENDED is a
                                # different measurement. Merging it (add + in_session += 1) started the reply window
                                # from the LAST stream's end and left the session uncountable: 66 such sessions in one
                                # day, 48 with no ended_by and no reply block at all. Finalise the finished session at
                                # ITS OWN playback end - the window the person was answering - then open a fresh
                                # capture for this playback.
                                if should_split_session(capture is not None, deadline is not None, inp):
                                    _prev = capture
                                    capture = None
                                    _prev.stop()
                                    _ACTIVE["capture"] = None
                                    finalise(_prev, playback_end if playback_end is not None else 0.0,
                                             in_session, ended_by="counted_stream_end")
                                    print(f"[watch] item 440 split: playback {playbacks_observed} starts after the "
                                          f"previous one ended - finished session finalised at its own end "
                                          f"({playback_end:.2f}s), new capture opened", flush=True)
                                    attempts += 1
                                    capture = Capture(source, run_dir / f"capture-{attempts:02d}.wav")
                                    _ACTIVE["capture"] = capture
                                    in_session = 0
                                    counted_inputs = {inp} if inp else set()
                                else:
                                    counted_inputs.add(inp)
                                    print(f"[watch] playback {playbacks_observed} started -> recording "
                                          f"{source}", flush=True)
                            in_session += 1
                            playback_end = None     # a new stream means the session is still live
                            deadline = None
                        elif "'remove'" in line and capture is not None:
                            removed = line.split("#", 1)[1].strip().split()[0] if "#" in line else ""
                            if session_end_decision(removed, counted_inputs) == "ignore":
                                # Item 419/422: an end that cannot be ATTRIBUTED to a stream counted into this session
                                # says nothing about when the prompt ended. Closing on it produced 0.18 s spans for
                                # 2.6 s prompts; the old guard only caught the case where ids were known, so an
                                # unresolvable id still closed the session. Now it never does - MAX_SESSION_S bounds it.
                                print(f"[watch] not closing on unattributable stream end {removed or '(no id)'} "
                                      f"(session streams: {sorted(counted_inputs) or 'none resolved'})", flush=True)
                                continue
                            session_end_reason = "counted_stream_end"
                            playback_end = time.time() - capture.started
                            deadline = time.time() + window_s
                            print(f"[watch] playback ended at {playback_end:.2f}s -> listening "
                                  f"{window_s:.0f}s for a reply", flush=True)

            # Beats are written even DURING a capture. Suppressing them made a capture-spanning gap beatless, and
            # the report then labelled 102 s of the watcher being alive and recording as DOWNTIME (measured live
            # 2026-12-12, item 375). A beat is a log line, not audio: every rate strips it, the measurement reads
            # the capture file, and the drill ignores it, so it cannot perturb the session it describes.
            if heartbeat_due(time.time(), last_heartbeat, HEARTBEAT_S):
                write_heartbeat(log_path, playbacks_observed, source, window_s)
                last_heartbeat = time.time()

            # The deadline is checked on EVERY iteration, not in an elif. Independent review showed a
            # readable-but-empty subscription starved it: the recorder stayed open, the microphone
            # stayed on, and no reaction was ever measured.
            # Item 422's refute condition: failing closed must never hold the microphone open, so the bound is
            # enforced here, on every iteration, and the row records that the BOUND ended the session.
            if capture is not None and (time.time() - capture.spawned) >= max_session_s:
                cap = capture
                capture = None
                cap.stop()
                _ACTIVE["capture"] = None
                finalise(cap, time.time() - cap.started, in_session, ended_by="session_bound")
                if once:
                    return 0

            if capture is not None and deadline is not None and time.time() >= deadline:
                cap = capture
                capture = None
                cap.stop()
                _ACTIVE["capture"] = None
                end_s = playback_end if playback_end is not None else 0.0
                finalise(cap, end_s, in_session)
                if once:
                    return 0

            if eof:
                # PulseAudio restarting kills the subscription. Exit so the supervisor restarts us
                # with a fresh one; staying alive while deaf is the failure this guards against.
                print("[watch] subscription closed; exiting so the supervisor restarts", flush=True)
                return 2
    finally:
        if capture is not None:
            capture.stop()
        events.terminate()
    return 0


def _human(seconds: float) -> str:
    seconds = float(seconds)
    if seconds < 90:
        return f"{seconds:.0f}s"
    if seconds < 5400:
        return f"{seconds / 60:.0f}min"
    if seconds < 172800:
        return f"{seconds / 3600:.1f}h"
    return f"{seconds / 86400:.1f}d"


def _marker_disputes(markers: list[dict], heartbeats: list[dict]) -> list[dict]:
    """Item 385 refute condition: if a marker's claimed interval disagrees with the beats written under it, the BEATS
    win and the disagreement is named - a marker must never override measured cadence."""
    out = []
    for m in markers:
        try:
            claim = float(m.get("beat_interval_s"))
        except (TypeError, ValueError):
            continue
        after = [r for r in heartbeats if str(r.get("at")) >= str(m.get("at"))]
        if len(after) < 3:
            continue                       # too few beats to measure the era it started
        measured = sorted(float(r["heartbeat_s"]) for r in after[:5] if r.get("heartbeat_s") is not None)
        if not measured:
            continue
        med = measured[len(measured) // 2]
        if abs(med - claim) > max(1.0, 0.2 * claim):
            out.append({"marker_at": m.get("at"), "marker_claims_s": claim,
                        "beats_measured_s": med,
                        "note": "the beats written after this start disagree with the interval it claims"})
    return out


def report(log_path: pathlib.Path, since: str | None = None) -> int:
    """Rates, not counts. The day's question is: of the playbacks that happened, how many got a capture
    attempt, and of those attempts how many measured a reply. A log with no rows is "not exercised",
    never 0 %; an attempt with an invalid span is counted separately so it cannot pass as absence."""
    if not log_path.exists():
        print(json.dumps({"log": str(log_path), "status": "no measurements yet"}, indent=2))
        return 1
    raw_rows = [json.loads(line) for line in log_path.read_text().splitlines() if line.strip()]
    # Item 374's refute condition: heartbeat rows are removed BEFORE any rate is built, so they cannot enter a
    # numerator or a denominator. They are kept only to attribute silence to downtime.
    heartbeats = [r for r in raw_rows if r.get("heartbeat")]
    # A mechanism-start marker is evidence of when recording began, not a session and not a beat.
    markers = [r for r in raw_rows if r.get("mechanism_started")]
    # Item 395: a refused pre-flight is a trace, not a capture - excluded from sessions and rates, counted on its own.
    refusal_traces = [r for r in raw_rows if r.get("reply_classification") == "drill_refused_rig"]
    # Item 400b: a rehearsal row is synthetic evidence. Excluded from every rate so a synthetic success can never be
    # read as a human reply, and counted separately.
    rehearsals = [r for r in raw_rows if r.get("rehearsal")]
    ignored_playbacks_rows = [r for r in raw_rows if r.get("reply_classification") == "playback_ignored"]
    # Item 402: a retraction is an APPENDED row that names a row's timestamp and carries that row's own measured
    # fields. The original bytes stay in the log - deleting evidence is how a lane loses the ability to audit itself -
    # but a retracted row moves no count and no rate, and the retraction is reported so it cannot be silent.
    retraction_rows = [r for r in raw_rows if r.get("reply_classification") == "retraction"]
    retracted_ats = {str(r.get("retracts_at")) for r in retraction_rows if r.get("retracts_at")}
    # Item 407: an annotation adds provenance to a row WITHOUT changing what it counts as. Excluded from rows so no
    # rate moves, reported on its own so the evidence is visible beside the number it supports.
    annotation_rows = [r for r in raw_rows if r.get("reply_classification") == "annotation"]
    # Item 411: a session is test traffic when the watcher marked it at capture time, or when an annotation marks it
    # afterwards WITH a reason. Evidence, never inference: an unmarked session stays in the live count.
    marked_test_ats = {str(r.get("annotates_at")) for r in annotation_rows
                       if r.get("test_traffic") and r.get("annotates_at") and r.get("reason")}
    test_rows = [r for r in raw_rows if r.get("test_traffic") and r.get("reply_classification") not in
                 ("annotation", "retraction") or (str(r.get("at")) in marked_test_ats
                                                  and r.get("reply_classification") not in ("annotation", "retraction"))]
    test_ats = {str(r.get("at")) for r in test_rows}
    # Item 398: a prompt record says which clip prompted a run. It is not a session and moves no rate.
    prompt_records = [r for r in raw_rows if r.get("reply_classification") == "drill_invoked"]
    rows = [r for r in raw_rows if not r.get("heartbeat") and not r.get("mechanism_started")
            and r.get("reply_classification") not in ("drill_refused_rig", "drill_invoked", "playback_ignored")
            and not r.get("rehearsal")
            and r.get("reply_classification") not in ("retraction", "annotation")
            and str(r.get("at")) not in retracted_ats]
    excluded = 0
    if since:
        # A measurement window must be able to exclude rows written before it; otherwise a test playback
        # counts as ordinary use and the rate describes my experiments instead of the day.
        kept = [r for r in rows if str(r.get("at", "")) >= since]
        excluded = len(rows) - len(kept)
        rows = kept
    attempts = len(rows)
    playbacks = sum(int(r.get("playbacks_in_session") or 1) for r in rows)
    replies = sum(1 for r in rows if r.get("reaction_present"))
    invalid = sum(1 for r in rows if r.get("invalid_playback_span"))
    # Was `sum(... r.get("detector_refused"))`, a field no writer in the tree ever sets: the count was hardwired
    # to zero while refusal_codes beside it reported a real refusal. Derived now from the code the detector
    # actually writes, so the two numbers cannot contradict each other (independent review, 2026-12-12).
    refused = sum(1 for r in rows if r.get("refusal_code"))
    # Three outcomes, counted apart. Rows written before this classification existed are "unclassified" and
    # are NOT assumed to be silence - an unknown is not a zero.
    def _cls(r: dict) -> str:
        if r.get("reply_classification"):
            return str(r["reply_classification"])
        if r.get("invalid_playback_span"):
            return "unmeasurable_invalid_span"
        # Item 442: the stream that opened this session was not our prompt (a video on the same sink). Its dialogue is
        # not a reaction to our prompt, so it is its own named class rather than silence or a rig fault.
        if r.get("reply_classification") == "unmeasurable_not_the_prompt":
            return "unmeasurable_not_the_prompt"
        if r.get("reaction_present"):
            return "reply_measured"
        if r.get("reply_classification") == "unmeasurable_rig_audio_joined":
            return "unmeasurable_rig_audio_joined"
        return "unclassified"

    classes: dict[str, int] = {}
    for r in rows:
        classes[_cls(r)] = classes.get(_cls(r), 0) + 1

    # Every rate below is built from COUNTS OF NAMED CLASSES. Nothing is derived by subtracting one reported
    # number from another: measured == attempts - invalid was a residual that could only say "whatever the
    # others were not", and it let two unclassified rows appear in a denominator whose size nobody could name.
    unclassified = classes.get("unclassified", 0)
    reply_measured = classes.get("reply_measured", 0)
    no_speech = classes.get("no_audible_speech", 0)
    rig_joined = classes.get("unmeasurable_rig_audio_joined", 0)
    invalid_span = classes.get("unmeasurable_invalid_span", 0)
    not_the_prompt = classes.get("unmeasurable_not_the_prompt", 0)      # item 442
    measurable = reply_measured + no_speech          # both mean "a reply could have been measured here"
    unmeasurable = rig_joined + invalid_span + not_the_prompt

    capture_rate = {
        "value": round(attempts / playbacks, 3) if playbacks else None,
        "numerator": {"name": "capture_attempts", "count": attempts},
        "denominator": {"name": "playbacks_observed", "count": playbacks},
        "excluded": {"unclassified_rows": unclassified},
    }
    reply_rate = {
        "value": (round(reply_measured / measurable, 3) if measurable and measurable >= MIN_RATE_SESSIONS
                  else None),
        "numerator": {"name": "reply_measured", "count": reply_measured},
        "denominator": {"name": "sessions_reply_measurable", "count": measurable},
        "excluded": {"unclassified_rows": unclassified, "unmeasurable_sessions": unmeasurable,
                     "unmeasurable_breakdown": {"rig_audio_joined": rig_joined,
                                                "invalid_span": invalid_span}},
    }
    if measurable and measurable < MIN_RATE_SESSIONS:
        # The refute branch, stated instead of printed as a number: a rate over one or two sessions is noise
        # dressed as a finding.
        reply_rate["note"] = (f"not enough classified sessions for a rate "
                              f"({measurable} < {MIN_RATE_SESSIONS}); counts are reported instead")

    # Refusal codes counted apart from silence: a widening tail guard that starts swallowing real replies must
    # show up as a rising count, not vanish into "nobody replied" (item 365).
    refusal_codes: dict[str, int] = {}
    for r in rows:
        code = r.get("refusal_code")
        if code:
            refusal_codes[str(code)] = refusal_codes.get(str(code), 0) + 1

    # Item 373: the window the numbers describe. An eight-minute mechanism check and a day of watching produce
    # the same shape of table, so the span and the gaps have to travel with the counts - and a row without a
    # usable timestamp makes the window UNKNOWN rather than silently shorter.
    def _parse(at) -> datetime.datetime | None:
        try:
            return datetime.datetime.fromisoformat(str(at))
        except Exception:
            return None

    hb_stamps = sorted(t for t in (_parse(r.get("at")) for r in heartbeats) if t is not None)
    # The boundary liveness recording began at: STATED by a marker when one exists, else inferred from the first
    # beat - and the report always says which, so a reader can tell evidence from inference.
    # Item 385: cadence changes as EVENTS, derived from the beat rows themselves (which carry the interval they were
    # written at). A marker's claim is never the source here: beats win, and a marker that disagrees is named below.
    interval_changes = []
    prev_s = None
    for r in sorted(heartbeats, key=lambda x: str(x.get("at"))):
        try:
            cur = float(r.get("heartbeat_s"))
        except (TypeError, ValueError):
            continue
        if prev_s is not None and abs(cur - prev_s) > 1e-9:
            interval_changes.append({"at": r.get("at"), "from_s": prev_s, "to_s": cur})
        prev_s = cur
    marker_stamps = sorted(t for t in (_parse(r.get("at")) for r in markers) if t is not None)
    # EARLIEST LIVENESS EVIDENCE wins, not "a marker if any exists": a marker written by tonight's restart says
    # nothing about a log whose beats go back further, and taking it would move the boundary forward and mark real
    # recorded time as pre-mechanism (measured 2026-12-13: a marker at 22:27 beside beats from 18:45).
    liveness_candidates = [(t, "mechanism_start_marker") for t in marker_stamps] + \
                          [(t, "first_heartbeat_row") for t in hb_stamps]
    if liveness_candidates:
        liveness_from, boundary_source = min(liveness_candidates, key=lambda pair: pair[0])
    else:
        liveness_from, boundary_source = None, "no_heartbeats_in_log"
    # The interval that matters is the one the RUNNING watcher uses, i.e. the most recent beat - not the first
    # row in a log that may predate an interval change (measured 2026-12-12: a log whose first beat was 300 s kept
    # hiding an 80 s stop after the watcher moved to 60 s beats).
    hb_interval = None
    for r in reversed(heartbeats):
        try:
            hb_interval = float(r.get("heartbeat_s"))
            break
        except Exception:
            continue

    stamps = [_parse(r.get("at")) for r in rows]
    usable = [t for t in stamps if t is not None]
    missing_at = sum(1 for t in stamps if t is None)
    if not rows and heartbeats:
        # A log of heartbeats and nothing else is the "the watcher was alive and nothing played" case - exactly
        # what a quiet day looks like. Deriving the window from the beats is the whole point of writing them.
        span = (hb_stamps[-1] - hb_stamps[0]).total_seconds() if len(hb_stamps) > 1 else 0.0
        detail = []
        for a, b in zip(hb_stamps, hb_stamps[1:]):
            gap_s = (b - a).total_seconds()
            interval = hb_interval or HEARTBEAT_S
            # ONE rule for both branches (independent review, round 5): a gap longer than 1.2 x the beat interval
            # means a beat was MISSED, i.e. the process was not running. This branch used 2 x, so a 100 s gap with
            # a 60 s interval was called "quiet" here and "downtime" by the main branch - the same evidence with
            # two labels. Beats are the evidence themselves in this branch, so "inside" is measured against cadence.
            detail.append({"from": a.isoformat(), "to": b.isoformat(), "gap_s": round(gap_s, 1),
                           "label": ("quiet" if gap_s <= interval * BEAT_LATE_S else
                                     ("downtime" if gap_s > interval * BEAT_DEAD_S else "missed_beats")),
                           "heartbeats_inside": 0, "cadence_held": gap_s <= interval * BEAT_LATE_S})
        downtime_s = sum(d["gap_s"] for d in detail if d["label"] == "downtime")
        late_only_s = sum(d["gap_s"] for d in detail if d["label"] == "missed_beats")
        window = {"known": True, "first": heartbeats[0].get("at"), "last": heartbeats[-1].get("at"),
                  "span_s": round(span, 1), "span_human": _human(span),
                  "heartbeat_rows": len(heartbeats), "heartbeat_interval_s": hb_interval,
                  "liveness_recording_from": liveness_from.isoformat() if liveness_from else None,
                  "liveness_boundary_source": boundary_source,
                  "mechanism_markers": len(markers),
                  "refused_attempts": len(refusal_traces),
                  "drill_invocations": len(prompt_records),
                  "rehearsal_rows": len(rehearsals),
                  "playbacks_ignored": len(ignored_playbacks_rows),
                  "ignored_sinks": sorted({r.get("playback_sink") for r in ignored_playbacks_rows if r.get("playback_sink")}),
                  "retracted_ats": sorted(retracted_ats),
                  "retraction_reasons": sorted({str(r.get("reason")) for r in retraction_rows if r.get("reason")}),
                  "annotated_ats": sorted({str(r.get("annotates_at")) for r in annotation_rows if r.get("annotates_at")}),
                  "last_prompt": (prompt_records[-1].get("render_used") if prompt_records else None),
                  "interval_changes": interval_changes,
                  "marker_claims_disputed_by_beats": _marker_disputes(markers, heartbeats),
                  "downtime_s": round(downtime_s, 1), "downtime_human": _human(downtime_s),
                  # quiet is the REMAINDER, so it must subtract both failing bands: subtracting only downtime
                  # let a missed-beat gap be counted as quiet observation (independent review, item 377 round 2).
                  "quiet_gap_s": round(span - downtime_s - late_only_s, 1), "unattributed_s": 0.0,
                  # Consecutive beats cannot be indistinguishable (every gap is beat evidence), so this is 0 -
                  # but the field must exist, or a summary prints "indistinguishable None" (review F3).
                  "indistinguishable_s": 0.0,
                  "missed_beats_s": round(late_only_s, 1),
                  "continuous": downtime_s == 0, "gaps": detail,
                  "note": (f"no playbacks in the window; {len(heartbeats)} heartbeats confirm the watcher was "
                           f"alive" + ("" if downtime_s == 0 else
                                       f", with {_human(downtime_s)} of DOWNTIME"))}
    elif not rows:
        window = {"known": False, "why": "no rows", "heartbeat_rows": len(heartbeats)}
    elif missing_at:
        window = {"known": False, "missing_field": "at",
                  "rows_without_timestamp": missing_at,
                  "why": "rows without a timestamp cannot bound a window, so no span is claimed"}
    elif len(usable) < len(rows):
        window = {"known": False, "why": "some timestamps unparseable"}
    else:
        span = (usable[-1] - usable[0]).total_seconds()
        # Each gap is labelled from the heartbeats inside it: heartbeats present means the watcher was alive and
        # nothing was playing (QUIET); no heartbeat across a gap longer than the interval means it was not running
        # (DOWNTIME). With no heartbeat rows at all the label is UNKNOWN - the honest answer, not a guess.
        detail = []
        for a, b in zip(usable, usable[1:]):
            gap_s = (b - a).total_seconds()
            inside = [t for t in hb_stamps if a < t < b]
            # The interval in force WHEN THIS GAP HAPPENED, not today's: a log whose beats were written at 300 s
            # and later at 60 s must not judge the older gaps by the newer bar - doing so labelled a beat-covered
            # 1194 s gap as downtime (measured 2026-12-13). The latest beat at or before the gap end carries it.
            era_beat = max((r for r in heartbeats if (_parse(r.get("at")) or b) <= b),
                           key=lambda r: str(r.get("at")), default=None)
            # Item 387: a session row states its own era, so a reader no longer infers it from the nearest beat. The
            # heartbeats still outrank a stale row (the refute condition): a row claiming an interval the beats around
            # it do not corroborate is NAMED, and the beats set the tolerance.
            era_rows = [r for r in rows if a <= (_parse(r.get("at")) or a) <= b and r.get("beat_interval_s")]
            row_claim, row_at = None, None
            for r in era_rows:
                try:
                    row_claim, row_at = float(r["beat_interval_s"]), r.get("at")
                except (TypeError, ValueError):
                    continue
            beat_interval = None
            try:
                beat_interval = float((era_beat or {}).get("heartbeat_s")) or None
            except (TypeError, ValueError):
                beat_interval = None
            stale_row_claim = None
            if row_claim is not None and beat_interval is not None and abs(row_claim - beat_interval) > 1e-9:
                stale_row_claim = {"row_at": row_at, "row_claims_s": row_claim,
                                   "beats_say_s": beat_interval,
                                   "note": "the session row's own interval disagrees with the beats around it; "
                                           "the beats win"}
            interval = beat_interval or row_claim or hb_interval or HEARTBEAT_S
            interval_source = ("session_row_beat" if (beat_interval is None and row_claim is not None)
                               else "heartbeat_row")
            # Beats that were written LATER cannot testify about a gap that happened before the first one.
            # Measured 2026-12-12: every one of the 22 gaps before the first heartbeat row (17:20 -> 18:45,
            # a pre-heartbeat era) was labelled downtime/missed_beats using beats that did not exist yet -
            # 100% of the reported downtime_s sat in that window. A gap with no beat before it is UNKNOWN.
            beats_before = any(t <= a for t in hb_stamps)
            # COVERAGE, not merely presence: the beats that fall inside the gap (plus its own endpoints) cover it
            # when no stretch between them exceeds the tolerance. A single beat in the middle of a long gap leaves
            # the rest uncovered, and its later timestamp cannot testify about the earlier time.
            points = [a, *inside, b]
            deltas = [(y - x).total_seconds() for x, y in zip(points, points[1:])]
            biggest_inside = max(deltas) if deltas else gap_s
            # Item 379: a whole gap carries one label, but only the UNCOVERED stretches were not observed. The
            # 18:45->19:05 gap is labelled downtime while its beats cover all but the first 671 s (the unit stop);
            # it used to report all 1194 s. The covered remainder is observation, so it counts as quiet.
            uncovered_s = sum(d for d in deltas if d > interval * BEAT_LATE_S)
            if inside and biggest_inside <= interval * BEAT_LATE_S:
                label = "quiet"
            elif not beats_before:
                # No beat at or before the gap started: the mechanism was not running yet, whatever beats exist
                # later. Death and suspicion cannot be inferred from evidence that post-dates the gap.
                label = "unknown_no_heartbeats"
            elif gap_s > interval * BEAT_DEAD_S:
                # At least two beats missing with no beat inside: the process was not running.
                label = "downtime"
            elif hb_stamps and gap_s > interval * BEAT_LATE_S:
                # ONE beat late. A live-but-stalled loop (transcription runs synchronously) produces exactly this,
                # so calling it downtime would claim death without evidence. This band claims nothing.
                label = "missed_beats"
            elif not hb_stamps and gap_s > IDLE_GAP_S:
                label = "unknown_no_heartbeats"
            else:
                # Short gap, no beat inside: cannot tell a stop-and-restart from a quiet stretch. Saying "quiet"
                # here was the defect; this label claims nothing.
                label = "indistinguishable"
            detail.append({"from": a.isoformat(), "to": b.isoformat(),
                           "gap_s": round(gap_s, 1), "label": label,
                           "uncovered_s": round(0.0 if label == "quiet" else
                                               (uncovered_s if label in ("downtime", "missed_beats")
                                                else gap_s), 1),
                           "heartbeats_inside": len(inside),
                           "interval_s": round(interval, 1),
                           "interval_source": interval_source,
                           "stale_row_claim": stale_row_claim})
        downtime_s = sum(d["uncovered_s"] for d in detail if d["label"] == "downtime")
        unknown_s = sum(d["uncovered_s"] for d in detail if d["label"] == "unknown_no_heartbeats")
        # quiet = gaps labelled quiet + the COVERED remainder of mixed gaps: beats did witness that time.
        quiet_gaps = sum(d["gap_s"] for d in detail if d["label"] == "quiet") + sum(
            d["gap_s"] - d["uncovered_s"] for d in detail if d["label"] in ("downtime", "missed_beats"))
        unclear_s = sum(d["uncovered_s"] for d in detail if d["label"] == "indistinguishable")
        late_s = sum(d["uncovered_s"] for d in detail if d["label"] == "missed_beats")
        biggest = max((d["gap_s"] for d in detail), default=0.0)
        # A short unbeat gap does not condemn the window - it is simply not proof of liveness - but it is
        # reported (indistinguishable_s) so a reader can see how much of the span rests on assumption.
        continuous = downtime_s == 0 and unknown_s == 0
        window = {"known": True, "first": rows[0].get("at"), "last": rows[-1].get("at"),
                  "span_s": round(span, 1), "span_human": _human(span),
                  "liveness_recording_from": liveness_from.isoformat() if liveness_from else None,
                  "liveness_boundary_source": boundary_source,
                  "mechanism_markers": len(markers),
                  "interval_changes": interval_changes,
                  "marker_claims_disputed_by_beats": _marker_disputes(markers, heartbeats),
                                    "retracted_ats": sorted(retracted_ats),
                                    "annotated_ats": sorted({str(r.get("annotates_at")) for r in annotation_rows if r.get("annotates_at")}),
                  "retraction_reasons": sorted({str(r.get("reason")) for r in retraction_rows if r.get("reason")}),
                  "largest_gap_s": round(biggest, 1),
                  "refused_attempts": len(refusal_traces),
                  "drill_invocations": len(prompt_records),
                  "rehearsal_rows": len(rehearsals),
                  "playbacks_ignored": len(ignored_playbacks_rows),
                  "ignored_sinks": sorted({r.get("playback_sink") for r in ignored_playbacks_rows if r.get("playback_sink")}),
                  "last_prompt": (prompt_records[-1].get("render_used") if prompt_records else None),
                  "continuous": continuous,
                  "heartbeat_rows": len(heartbeats), "heartbeat_interval_s": hb_interval,
                  "downtime_s": round(downtime_s, 1), "downtime_human": _human(downtime_s),
                  "quiet_gap_s": round(quiet_gaps, 1),
                  "indistinguishable_s": round(unclear_s, 1),
                  "missed_beats_s": round(late_s, 1),
                  "unattributed_s": round(unknown_s, 1),
                  "gaps": detail,
                  "note": (None if continuous else
                           (f"{_human(downtime_s)} of the {_human(span)} span is DOWNTIME - no heartbeat across "
                            f"it, so the watcher was not running and that time is not observation"
                            if downtime_s else
                            f"{_human(unknown_s)} of the span cannot be attributed: no heartbeat rows in the log, "
                            f"so downtime and silence are indistinguishable there"))}

    # The one sentence a reader wants first, stated even when it is zero (item 373's (b)).
    # A "reply_measured" row is not the same claim as "a person replied": a row with no turn_id and no clock
    # cannot be attributed to anyone or to any playback, and the live log contains exactly that case
    # (2026-12-12T18:17:01, turn_id null, clock_measured false, rms 0.0073). Counting it as a human reply would
    # be the same defect as calling an unexercised unit a zero rate.
    # Item 408: attribution was IMPOSSIBLE BY CONSTRUCTION - the rule required `turn_id AND clock_measured`, while
    # clock_facts() reports clock_measured False for every watcher capture (a marker cannot be played into a live
    # conversation). So `attributed` could never leave zero, however carefully a run was performed. What attribution
    # actually needs is that the reply is tied to a KNOWN TURN and positioned against that turn's playback; the clock
    # basis is a separate, honestly-reported fact. A turn is known when the row carries turn_id, or when an annotation
    # (item 407) names the row and the turn the drill played.
    annotated_turn = {}
    for r in annotation_rows:
        at_r, tid_r = str(r.get("annotates_at")), r.get("turn_id")
        if at_r and tid_r:
            annotated_turn[at_r] = tid_r
    def _turn_of(r: dict) -> str | None:
        return r.get("turn_id") or annotated_turn.get(str(r.get("at")))
    def _positioned(r: dict) -> bool:
        # the reply must sit against a known playback end in the same capture, not float in an unattributed window
        return r.get("playback_end_s") is not None and r.get("gap_s") is not None
    unattributed = sum(1 for r in rows
                       if r.get("reply_classification") == "reply_measured"
                       and not (_turn_of(r) and _positioned(r)))
    attributed = reply_measured - unattributed
    # Item 428 (review finding on 427): attribution alone is not usability. A row can carry a turn and a playback
    # position and still be something nobody said: it may be marked operator TEST TRAFFIC, or annotated UNKNOWN after an
    # examination. Counting those as usable publishes a test as a human reply - the exact error this lane has paid for
    # twice. Demonstrated on a scratch log before this fix: 3 "attributed" replies where only 1 was real.
    test_traffic_ats = {str(r.get("annotates_at")) for r in annotation_rows
                        if r.get("test_traffic") and r.get("annotates_at")}
    # Item 428/430: an examined row that was found to be a render or the rig is no more a human reply than one annotated
    # UNKNOWN. Leaving RENDER_OR_RIG out meant two no-speaker runs the item-430 proof caught (words "You", reply peak
    # 0.04, nobody in the room) stayed counted as usable replies, so the published number was wrong while the labels said
    # otherwise.
    unknown_ats = {str(r.get("annotates_at")) for r in annotation_rows
                   if str(r.get("verdict") or "").upper() in ("UNKNOWN", "RENDER_OR_RIG") and r.get("annotates_at")}

    # Item 432: the presence signal. No audio feature separates a bleed from a soft human voice on this mic (item 431
    # measured level, correlation and post-playback gap: all overlap), so a row is usable only when a human recorded that
    # they spoke during it. Fail-closed: no presence record means NOT usable, and a `spoke: no` is kept as a denial.
    presence_file = pathlib.Path(os.environ.get("CHATTERBOX_PRESENCE") or log_path.parent / "presence.jsonl")
    presence_rows: list[dict] = []
    if presence_file.exists():
        for line in presence_file.read_text().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                presence_rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue      # a half-written trailing line is not a confirmation
    # Item 434 (review finding): a wrong or mistaken confirmation is VOIDED by an appended correction, never deleted -
    # this lane's evidence is immutable revisions, so the original stays visible and a later row retires it.
    voided_ats = {str(r.get("voids_at")) for r in presence_rows if r.get("void") and r.get("voids_at")}
    confirmed_ats = {str(r.get("at")) for r in presence_rows
                     if str(r.get("spoke") or "").lower() in ("yes", "true") and r.get("at")
                     and str(r.get("at")) not in voided_ats}
    denied_ats = {str(r.get("at")) for r in presence_rows
                  if str(r.get("spoke") or "").lower() in ("no", "false") and r.get("at")
                  and str(r.get("at")) not in voided_ats}

    def _usable(r: dict) -> bool:
        at = str(r.get("at"))
        return (r.get("reply_classification") == "reply_measured"
                and int(r.get("playbacks_in_session") or 1) == 1   # item 441: a merged session cannot be counted
                and bool(_turn_of(r)) and _positioned(r)
                and at not in test_traffic_ats and at not in unknown_ats
                and at in confirmed_ats)     # item 432: a person must have said they spoke

    usable = sum(1 for r in rows if _usable(r))
    excluded_test = sum(1 for r in rows if r.get("reply_classification") == "reply_measured"
                        and bool(_turn_of(r)) and _positioned(r) and str(r.get("at")) in test_traffic_ats)
    excluded_unknown = sum(1 for r in rows if r.get("reply_classification") == "reply_measured"
                           and bool(_turn_of(r)) and _positioned(r) and str(r.get("at")) in unknown_ats)
    # noted: the audit label covers UNKNOWN and RENDER_OR_RIG together, because both mean "examined and not a person"
    human_replies = {
        # Item 428: this is now the USABLE count (attributed AND not test traffic AND not annotated UNKNOWN), because it
        # is the number published as "usable". The raw attribution figure is kept beside it for audit.
        "attributed_to_a_known_playback": usable,
        "attributed_before_exclusions": attributed,
        "excluded_as_test_traffic": excluded_test,
        "excluded_as_unknown": excluded_unknown,
        "classified_reply_rows": reply_measured,
        # Item 441: rows stored as reply_measured while covering MORE than one playback contradict classify()'s own rule.
        # They are not usable, and they are listed here so the contradiction stays visible until they age out of the
        # window - dropping them silently would be the same defect in the other direction.
        "merged_but_stored_as_reply": [
            str(r.get("at")) for r in rows
            if r.get("reply_classification") == "reply_measured"
            and int(r.get("playbacks_in_session") or 1) > 1
        ],
        "rows_without_provenance": unattributed,
        # Item 432: the presence signal and what it is holding back.
        "presence_signal": {
            "kind": "operator_confirmation",
            "file": str(presence_file),
            "records": len(presence_rows),
            "confirmed": len(confirmed_ats),
            "denied": len(denied_ats),
            "voided_by_correction": len(voided_ats),
            "why": ("no audio feature separates a bleed from a soft human voice on this mic; acceptance needs a signal "
                    "the audio cannot supply"),
        },
        "awaiting_presence_confirmation": [
            str(r.get("at")) for r in rows
            if r.get("reply_classification") == "reply_measured" and bool(_turn_of(r)) and _positioned(r)
            and str(r.get("at")) not in test_traffic_ats and str(r.get("at")) not in unknown_ats
            and str(r.get("at")) not in confirmed_ats and str(r.get("at")) not in denied_ats
        ],
        "denied_by_the_operator": sorted(denied_ats),
        # Item 408 (review finding): the statement must describe the rule the code ACTUALLY applies. It used to say
        # "no row yet carries both a turn_id and a measured clock" even when the count was nonzero, which described a
        # rule that had been replaced - a stale sentence is the same defect as a stale number.
        "statement": (
            ("ZERO usable replies - no reply_measured row is both attributed (turn + playback position) AND free of a "
             "test-traffic mark or an UNKNOWN annotation; refused rows stay in the log as audit figures")
            if not usable else
            (f"{usable} usable reply/replies (attributed to a known playback, not test traffic, not annotated UNKNOWN; "
             f"the clock is capture-relative, not marker-calibrated)")
            + ("" if not (excluded_test or excluded_unknown) else
               f"; {excluded_test} attributed row(s) excluded as test traffic and {excluded_unknown} as UNKNOWN")),
        "corpus_eligible": usable,
        "corpus_rule": ("only an attributed row is corpus material: a reply with no turn and no playback position "
                        "cannot be tied to what it answered, so it is reported and refused"),
        "clock_basis": ("capture-relative: the watcher cannot play a marker into a live conversation, so a row's "
                        "position is measured against the playback event inside its own capture, not against a "
                        "marker-calibrated clock"),
        "note": (None if not unattributed else
                 f"{unattributed} row(s) are classified reply_measured but carry no turn and no playback position: "
                 f"the detector fired, attribution did not - these are NOT corpus material"),
    }

    print(json.dumps({
        "log": str(log_path),
        "status": "exercised" if attempts else "not exercised",
        "refusal_codes": refusal_codes,
        "counts": {
            "rows": attempts,
            # Item 395: refused pre-flights are a trace, not sessions. Their own number, never inside `rows`.
            "refused_attempts": len(refusal_traces),
            "drill_invocations": len(prompt_records),
            "rehearsal_rows": len(rehearsals),
            "playbacks_ignored": len(ignored_playbacks_rows),
            "playbacks_observed": playbacks,
            "reply_measured": reply_measured,
            "no_audible_speech": no_speech,
            "unmeasurable_rig_audio_joined": rig_joined,
            "unmeasurable_invalid_span": invalid_span,
            "unmeasurable_not_the_prompt": not_the_prompt,
            "unclassified": unclassified,
            "detector_refusals": refused,
            # Item 405: an energy candidate that no words and no voice-like periodicity could support.
            "unmeasurable_no_words": classes.get("unmeasurable_no_words", 0),
            # Item 402: retracted rows are withheld from every count above, and the number withheld is reported.
            "retractions": len(retraction_rows),
            "annotations": len(annotation_rows),
            # Item 411: how much of the above was the operator's bench rather than the room.
            "test_traffic_sessions": len(test_rows),
            "live_only": {
                "rows": len([r for r in rows if str(r.get("at")) not in test_ats]),
                "reply_measured": len([r for r in rows if r.get("reply_classification") == "reply_measured"
                                       and str(r.get("at")) not in test_ats]),
                "no_audible_speech": len([r for r in rows if r.get("reply_classification") == "no_audible_speech"
                                          and str(r.get("at")) not in test_ats]),
                "unmeasurable_no_words": len([r for r in rows if r.get("reply_classification") == "unmeasurable_no_words"
                                              and str(r.get("at")) not in test_ats]),
                # Item 428(c): computed from the LIVE rows, not copied from the total, so the two figures can differ.
                "usable_reply": sum(1 for r in rows if _usable(r) and str(r.get("at")) not in test_ats),
            },
            "retractions_applied": len([a for a in retracted_ats if any(str(r.get("at")) == a for r in raw_rows)]),
        },
        "rates": {"capture_rate": capture_rate, "reply_rate": reply_rate},
        # .get, not [""]: a row written without a timestamp (older format, or a hand-made fixture) used to
        # crash the whole report with KeyError: 'at', taking the day's numbers down with one malformed line.
        "window": window,
        "human_replies": human_replies,
        "first_attempt_at": rows[0].get("at") if rows else None,
        "last_attempt_at": rows[-1].get("at") if rows else None,
        "since": since, "rows_excluded_before_since": excluded,
    }, indent=2))
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", help="microphone source; defaults to the first alsa_input")
    ap.add_argument("--window", type=float, default=10.0, help="seconds to record after playback ends")
    ap.add_argument("--latency-s", type=float, default=0.0)
    ap.add_argument("--turn-id", help="file a measured reply against this logged turn")
    ap.add_argument("--log", type=pathlib.Path,
                    default=OUT_ROOT / "play-watch.jsonl")
    ap.add_argument("--sink", help="only count playbacks to this sink (default: the Jabra, else the default sink)")
    ap.add_argument("--once", action="store_true", help="handle a single playback, then exit")
    ap.add_argument("--max-session-s", type=float,
                    default=float(os.environ.get("CHATTERBOX_MAX_SESSION_S", MAX_SESSION_S)),
                    help="bound on one session in seconds (item 422/423): the session ends by the BOUND when no stream "
                         "end can be attributed to it. Default 120 s")
    ap.add_argument("--report", action="store_true", help="print capture/reply rates from the log and exit")
    ap.add_argument("--since", help="ISO timestamp; only count log rows at or after it (excludes test traffic)")
    args = ap.parse_args(argv)
    if args.report:
        return report(args.log, args.since)
    # Item 423, measured while proving the bound live: with --max-session-s 5 and --window 6 the BOUND always fired
    # before the reply window ever elapsed, so every session was truncated to the bound and no reply could have been
    # measured - a silent, total loss of measurement that looked like ordinary "no audible speech" rows. A bound at or
    # below the reply window is not a safety net, it is a ceiling on every session.
    if args.max_session_s <= args.window:
        print(f"refusing to run: the session bound ({args.max_session_s:.0f}s) is not longer than the reply window "
              f"({args.window:.0f}s), so every session would end at the bound before its reply window elapsed and "
              f"nothing could ever be measured. Give a bound above the window.", file=sys.stderr)
        return 2
    source = pick_microphone(args.source)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    print(f"[watch] microphone {source}; reply window {args.window:.0f}s; log {args.log}", flush=True)
    print(f"[watch] session bound {args.max_session_s:.0f}s", flush=True)
    return watch(source, args.window, args.once, args.latency_s, args.turn_id, args.log, args.sink,
                 args.max_session_s)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
