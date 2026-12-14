#!/usr/bin/env python3
"""One dated receipt per readout, so the ledger can cite a file instead of a terminal paste.

Item 376. Item 347's 24h readout is the measurement that answers "has this lane ever heard a person react", and
until now its only route into the ledger was somebody pasting terminal output — which is how the 374 window note
and the CLAIMS 0.028 s claim both went stale: prose quoting a number the command no longer prints.

This writes `<out-dir>/readout-<UTC timestamp>.json` containing the exact command, the report it produced, the unit
state at write time, and a soundness verdict. The file, not the terminal, is what a ledger entry cites.

Refuse branch (item 376's refute condition): a receipt that counts the same session twice, or quotes a rate whose
denominator includes time that was never observed, is worse than a paste. Such a receipt is still written - with
`soundness.ok: false` and the offending count NAMED - and the process exits 2 instead of printing rates.
"""
from __future__ import annotations

import argparse
import datetime
import json
import wave
import os
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
REPORT = HERE / "play_watcher.py"
SCHEMA = "chatterbox.day_readout.v1"


def unit_state() -> dict:
    """Best-effort unit facts, with READABILITY stated.

    Item 384: an unreadable unit used to come back as {} or {"error": ...}, which reads like a healthy unit with no
    restarts. Now the block carries readable: true/false, so a receipt can never imply "no restarts" from a source
    it could not read.
    """
    out: dict = {"readable": False}
    try:
        q = subprocess.run(
            ["systemctl", "--user", "show", "chatterbox-play-watcher.service",
             "-p", "ActiveState", "-p", "NRestarts", "-p", "MainPID", "-p", "LoadState"],
            capture_output=True, text=True, timeout=10)
        for line in q.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                out[k] = v
        out["readable"] = bool(q.stdout.strip()) and q.returncode == 0
        if not out["readable"]:
            out["error"] = f"systemctl rc={q.returncode} with no output: {q.stderr.strip()[:200]}"
    except Exception as exc:                                     # systemd absent, or not a user session
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def producer(log: pathlib.Path, unit: dict) -> dict:
    """Item 384: is the live unit the process that writes THIS log, and can that even be determined?

    An append-and-close writer holds no descriptor between writes, so an fd check can prove the unit writes the log
    but a negative proves nothing. The honest answers are therefore verified / UNDETERMINED, never a guess: a wrong
    producer is worse than an admitted unknown (the item's refute condition).
    """
    pid = str(unit.get("MainPID") or "0")
    out = {"unit_main_pid": pid if pid != "0" else None, "log": str(log),
           "state": "UNDETERMINED",
           "reason": "the unit is unreadable, so no producer can be named"
           if not unit.get("readable") else ""}
    if not unit.get("readable"):
        return out
    if pid in ("", "0"):
        out["reason"] = "the unit is not running (MainPID 0), so no live process writes this log"
        return out
    try:
        target = str(pathlib.Path(log).resolve())
        held = []
        for fd in pathlib.Path(f"/proc/{pid}/fd").iterdir():
            try:
                if str(pathlib.Path(os.readlink(fd)).resolve()) == target:
                    held.append(fd.name)
            except OSError:
                continue
        if held:
            out.update(state="unit_writes_log", descriptor=held[0],
                       reason="the unit's MainPID holds this log open")
        else:
            # Honest negative: append-and-close means no descriptor exists between writes.
            out.update(state="UNDETERMINED",
                       reason="the unit is running and does not currently hold this log open; an append-and-close "
                              "writer holds no descriptor between writes, so this cannot be decided")
    except OSError as exc:
        out.update(state="UNDETERMINED", reason=f"could not inspect /proc/{pid}/fd: {exc}")
    return out


def log_facts(log: pathlib.Path) -> dict:
    """Item 386: state how big the log is, so growth is visible before it becomes a surprise.

    Every reader here is O(file) per invocation; at ~1.4k rows/day that is fine, but a receipt that never says how
    large the input was cannot show the day it stopped being fine.
    """
    try:
        st = log.stat()
        return {"path": str(log), "bytes": st.st_size, "mtime": st.st_mtime}
    except OSError as exc:
        return {"path": str(log), "bytes": None, "error": f"{type(exc).__name__}: {exc}"}


def liveness_evidence(log: pathlib.Path) -> dict:
    """Item 382: the log states when liveness recording began (item 380's marker) and how often it restarted.

    The window is derived HERE, so a caller no longer builds --since in shell from the first beat: one definition,
    used by the receipt, instead of two that can disagree.
    """
    rows = []
    _t0 = time.perf_counter()
    for line in log.read_text().splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    markers = [r.get("at") for r in rows if r.get("mechanism_started") and r.get("at")]
    beats = [r.get("at") for r in rows if r.get("heartbeat") and r.get("at")]
    candidates = sorted([(t, "mechanism_start_marker") for t in markers] + [(t, "first_heartbeat_row") for t in beats])
    boundary_at, boundary_source = (candidates[0] if candidates else (None, "no_liveness_evidence"))
    # Rows that predate the boundary: time the receipt must NOT silently drop (the reason --since exists at all).
    earliest_row = min((r.get("at") for r in rows if r.get("at")), default=None)
    # The refute condition for auto-scoping: time before the boundary is EXCLUDED from the window but must not
    # vanish - dropping it silently would hide a real pre-mechanism outage, which is the whole reason --since exists.
    excluded_s = 0.0
    if boundary_at and earliest_row:
        try:
            excluded_s = max(0.0, (datetime.datetime.fromisoformat(boundary_at)
                                   - datetime.datetime.fromisoformat(earliest_row)).total_seconds())
        except ValueError:
            excluded_s = 0.0
    return {"scan_s": round(time.perf_counter() - _t0, 4), "rows_read": len(rows),
            "mechanism_starts": len(markers),
            "restarts": max(0, len(markers) - 1),
            "boundary_at": boundary_at,
            "boundary_source": boundary_source,
            "earliest_row_at": earliest_row,
            "pre_boundary_excluded_s": round(excluded_s, 1)}


def run_report(log: pathlib.Path, since: str | None = None) -> tuple[dict, str]:
    """Return (report_json, exact_command). The command string is what the receipt cites."""
    argv = [sys.executable, str(REPORT), "--report", "--log", str(log)]
    if since:
        # A log that contains rows from before the heartbeat mechanism existed cannot be judged sound as a whole
        # (measured 2026-12-12: 5106 s of the day log is pre-beat and therefore unattributable). Scoping to the
        # beat era is how a receipt becomes sound, and the scope travels in the command it cites.
        argv += ["--since", since]
    q = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    command = " ".join(argv)
    if q.returncode != 0 or not q.stdout.strip():
        raise SystemExit(f"report failed rc={q.returncode}: {q.stderr.strip()[:400]}")
    return json.loads(q.stdout), command


# Item 418: a day can produce two completely different kinds of "no reply", and the readout used to report them
# identically. A session that COULD have measured a reply and recorded nothing is evidence about the room. A session that
# could never have measured one - the prompt merged with another playback, or the capture span was invalid - is evidence
# about the INSTRUMENT. Lumping them together let a broken rig read as human silence, which is the confusion that has
# kept this lane from knowing whether it has ever measured anything.
_COULD_MEASURE = {"reply_measured", "no_audible_speech", "unmeasurable_no_words"}
# Item 442: `unmeasurable_not_the_prompt` is a session that could not measure a REACTION TO OUR PROMPT because the stream
# that opened it was someone else's audio (a video on the same sink). It belongs in the could-not-measure split with its
# own named reason - it is not a silent room and not a rig fault.
_COULD_NOT_MEASURE = {"unmeasurable_rig_audio_joined", "unmeasurable_invalid_span", "unmeasurable_not_the_prompt",
                      "unmeasurable_unidentified_stream"}
PROMPT_MIN_S = 0.0   # item 425: half the prompt clip's duration; 0.0 means the criterion could not be derived
_NOT_A_SESSION = {"heartbeat", "mechanism_started", "annotation", "retraction", "drill_invoked", "drill_refused_rig",
                  "playback_ignored"}


PROMPT_CLIP = pathlib.Path(__file__).resolve().parent / "assets" / "prompt.wav"


def prompt_seconds() -> float | None:
    """The length of the prompt the lane actually plays (item 425).

    The criterion below is anchored to this artifact rather than to a number chosen to make the buckets look right: the
    lane has exactly one prompt clip, so its duration is a fact about the instrument. If the clip is missing the caller
    must not invent a duration - it reports that the criterion could not be derived.
    """
    try:
        with wave.open(str(PROMPT_CLIP), "rb") as w:
            return w.getnframes() / w.getframerate()
    except Exception:
        return None


def measurability(log: pathlib.Path, since: str | None = None) -> dict:
    """Split the day's sessions into 'could have measured a reply' and 'could not have measured one at all'.

    Derived only from fields the rows actually carry; anything that fits neither bucket is reported as unknown rather
    than guessed into one (the item's refute condition).
    """
    rows: list[dict] = []
    unreadable = 0
    try:
        for line in log.read_text().splitlines():
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                unreadable += 1
    except OSError as e:
        return {"derived": False, "why": f"{type(e).__name__}: {e}"}

    def in_window(r: dict) -> bool:
        if not since:
            return True
        at = str(r.get("at") or "")
        return at >= since

    prompt_s = prompt_seconds()
    # half the prompt: a playback shorter than that cannot be the prompt, whatever else it is
    global PROMPT_MIN_S
    PROMPT_MIN_S = round(prompt_s / 2.0, 3) if prompt_s else 0.0
    could, could_not, unknown, short = [], [], [], []
    reasons: dict[str, int] = {}
    for r in rows:
        cls = r.get("reply_classification")
        if not cls or cls in _NOT_A_SESSION or not in_window(r):
            continue
        if cls in _COULD_MEASURE:
            # Item 425: a session is only an OPPORTUNITY if the sound that opened it could have been the prompt. A 0.35 s
            # blip on the watched sink is not something a person was asked to answer, and counting it as "could have
            # measured a reply" inflated the one number this lane uses to say it is ready.
            if r.get("ended_by") == "session_bound":
                short.append({"at": r.get("at"), "why": "the session ended by the bound, so no playback span was observed"})
                continue
            span = r.get("playback_end_s")
            if prompt_s is not None and span is not None and float(span) < PROMPT_MIN_S:
                short.append({"at": r.get("at"), "span_s": round(float(span), 3),
                              "why": f"shorter than half the {prompt_s:.2f}s prompt clip, so it cannot be that prompt"})
                continue
            could.append(r.get("at"))
        elif cls in _COULD_NOT_MEASURE:
            could_not.append(r.get("at"))
            why = str(r.get("reason") or cls)
            if "playbacks_in_session" in str(why) or (r.get("playbacks_in_session") or 0) > 1:
                why = "the prompt merged with another playback (playbacks_in_session > 1)"
            elif str(why) == "unmeasurable_not_the_prompt" or cls == "unmeasurable_not_the_prompt":
                app = r.get("playback_app")
                media = r.get("playback_media")
                why = (f"the stream that opened the session was not this lane's prompt "
                       f"(app {app or 'unknown'}, media {media or 'unknown'})")
            elif str(why).startswith("playback span"):
                # one key per CAUSE, not per millisecond: a summary with 60 near-identical keys cannot be read
                why = "the recorded playback span was too short to measure (the recorder started after the stream)"
            reasons[why[:120]] = reasons.get(why[:120], 0) + 1
        else:
            unknown.append({"at": r.get("at"), "class": cls})

    if could_not and not reasons:
        reasons["unmeasurable session with no reason field"] = len(could_not)
    return {
        "derived": True,
        "derived_from": ["reply_classification", "reason", "playbacks_in_session", "at"],
        "could_measure": len(could),
        "prompt_s": round(prompt_s, 3) if prompt_s else None,
        "prompt_criterion_s": PROMPT_MIN_S if prompt_s else None,
        "not_a_prompt": len(short),
        "not_a_prompt_rows": short[-8:],
        "could_measure_kinds": {
            "reply_measured": sum(1 for a in could if any(r.get("at") == a and r.get("reply_classification")
                                                           == "reply_measured" for r in rows)),
            "silent_room": sum(1 for a in could if any(r.get("at") == a and r.get("reply_classification")
                                                      in ("no_audible_speech", "unmeasurable_no_words") for r in rows)),
        },
        "could_not_measure": len(could_not),
        "could_not_reasons": reasons,
        "could_not_at": could_not[-5:],
        "unknown": unknown,
        "unreadable_lines": unreadable,
        # Review finding on item 425: with the prompt clip missing, prompt_s is None and formatting it with :.2f raised
        # TypeError on any bound-ended row - so the missing-asset path crashed instead of being honest. The statement is
        # now built in two shapes, and the no-criterion case SAYS that nothing was excluded, because silently counting
        # every short blip as an opportunity is the defect this item removed.
        "statement": (
            "no session at all in this window" if not (could or could_not or unknown or short) else
            (f"{len(could)} session(s) could have measured a reply, {len(could_not)} could not have measured one "
             f"whatever anyone said, {len(short)} were not the prompt at all (shorter than half of the "
             f"{prompt_s:.2f}s prompt, or ended by the bound), {len(unknown)} carried a class this split does not know"
             if prompt_s is not None else
             # No clip, so no length criterion: say exactly which exclusions still happened (the bound ones, which are
             # structural - a session_bound row has no playback span at all) and which could not be made.
             f"{len(could)} session(s) could have measured a reply, {len(could_not)} could not have measured one "
             f"whatever anyone said, {len(short)} ended by the bound and therefore had no playback span to judge, "
             f"{len(unknown)} carried a class this split does not know - and NO playback was judged by length because "
             f"the prompt clip could not be read, so short sounds are still counted as opportunities here")),
    }


def soundness(report: dict) -> dict:
    """Name every count that cannot be trusted. An empty problems list is the only 'ok'."""
    problems: list[str] = []
    counts = report.get("counts") or {}
    # Item 410 (found by the chain receipt's cross-check): this sum omitted `unmeasurable_no_words`, the class the
    # word check (item 405) writes when it rejects an energy candidate. Every downgraded row therefore made the day
    # receipt declare itself UNSOUND - "counts sum to 110 but rows is 113" - which withheld every rate. A class the
    # report can emit must be in the sum, or the sum is an alarm that fires on correct behaviour.
    classified = sum(int(counts.get(k) or 0) for k in
                     ("reply_measured", "no_audible_speech", "unmeasurable_rig_audio_joined",
                     "unmeasurable_not_the_prompt", "unmeasurable_unidentified_stream",
                      "unmeasurable_invalid_span", "unmeasurable_no_words", "unclassified"))
    rows = int(counts.get("rows") or 0)
    if classified != rows:
        problems.append(f"classification counts sum to {classified} but rows is {rows}: "
                        f"a session would be counted twice or dropped")

    # The sum check above is a cheap invariant, but on its own it can never fire: report() derives `rows` and the
    # classes from the same list. These checks compare INDEPENDENTLY produced numbers - the rates against the
    # counts - so they can actually fail when something double-counts (a check that cannot fire implies a check
    # that does not exist; that was item 367's lesson).
    rates = report.get("rates") or {}
    cap = rates.get("capture_rate") or {}
    if cap:
        if int((cap.get("numerator") or {}).get("count") or 0) != rows:
            problems.append(f"capture_rate numerator {cap['numerator']['count']} != counts.rows {rows}")
        if int((cap.get("denominator") or {}).get("count") or 0) != int(counts.get("playbacks_observed") or 0):
            problems.append(f"capture_rate denominator {cap['denominator']['count']} != "
                            f"counts.playbacks_observed {counts.get('playbacks_observed')}")
    rr = rates.get("reply_rate") or {}
    if rr:
        measurable = int(counts.get("reply_measured") or 0) + int(counts.get("no_audible_speech") or 0)
        if int((rr.get("numerator") or {}).get("count") or 0) != int(counts.get("reply_measured") or 0):
            problems.append(f"reply_rate numerator {rr['numerator']['count']} != "
                            f"counts.reply_measured {counts.get('reply_measured')}")
        if int((rr.get("denominator") or {}).get("count") or 0) != measurable:
            problems.append(f"reply_rate denominator {rr['denominator']['count']} != "
                            f"reply_measured + no_audible_speech {measurable}")

    window = report.get("window") or {}
    if window.get("known") is False:
        problems.append("window is UNKNOWN: no span can be claimed, so no rate describes a window")
    if float(window.get("unattributed_s") or 0) > 0:
        problems.append(f"{window['unattributed_s']} s of the span is unattributable "
                        f"(no heartbeat rows): it must not enter a denominator as observation")
    return {"ok": not problems, "problems": problems}


def liveness_disagreements(live: dict, window: dict) -> list[str]:
    """Item 383: two readers derive the liveness boundary from the same log - play_watcher.report() (embedded here)
    and liveness_evidence() above. Each can be right alone and wrong together, so compare them and DEMOTE only.

    Both directions are compared and neither side is trusted: a disagreement names both values. The check can never
    promote a receipt - it only appends problems - so it cannot turn an unsound receipt sound.
    """
    problems: list[str] = []
    report_at = window.get("liveness_recording_from")
    report_src = window.get("liveness_boundary_source")
    mine_at, mine_src = live.get("boundary_at"), live.get("boundary_source")
    if report_at is None and mine_at is None:
        return problems
    if report_at != mine_at:
        problems.append(f"the report says liveness recording began at {report_at} but the receipt's own scan says "
                        f"{mine_at}: two readers of one log disagree, so neither number is quotable")
    if report_src != mine_src:
        problems.append(f"the report names the boundary evidence {report_src!r} but the receipt's own scan names "
                        f"{mine_src!r}: the two readers disagree about what proves liveness began")
    return problems


def window_class(span_s: float, known: bool = True) -> str:
    """Same thresholds as play_watcher._human, so the class can never contradict the rendered span.

    Measured 2026-12-12: a 102 s span printed "2min" beside class "seconds"; and with no days rung a >2 day
    accumulation rendered "3.0d" beside class "hours" (independent review F1). An UNKNOWN window gets the class
    "unknown" rather than a substituted unit (F2).
    """
    if not known:
        return "unknown"
    if span_s >= 172800:      # _human switches to days at 2 days
        return "days"
    if span_s >= 5400:        # _human switches to hours at 1.5 h
        return "hours"
    if span_s >= 90:          # _human switches to minutes at 90 s
        return "minutes"
    return "seconds"


def build(log: pathlib.Path, since: str | None = None) -> tuple[dict, dict]:
    # Item 382: "auto" (and no --since at all) scopes the window from the log's own liveness evidence, so the day
    # job stops building the boundary in shell. An explicit timestamp still wins.
    live = liveness_evidence(log)
    if since in (None, "auto"):
        since = live["boundary_at"]
        scope_source = f"auto:{live['boundary_source']}"
    else:
        scope_source = "explicit"
    report, command = run_report(log, since)
    # Item 418: what KIND of day this was, computed from the rows themselves rather than from the totals.
    meas = measurability(log, since)
    unit = unit_state()
    prod = producer(log, unit)
    sound = soundness(report)
    trace = newest_refusal_trace(log)
    status = day_status(report.get("counts") or {}, trace)
    if status["status"] == "refused_by_rig":
        # Item 396's refute condition: a refusable day is not a measured day, and that statement lives in the same
        # verdict as every other one - never alongside a sound receipt.
        sound["problems"] = list(sound.get("problems") or []) + [
            f"{status['refused_attempts']} attempt(s) were refused by the rig before any speech was recorded "
            f"({status.get('refusal_code')}; loudest frame {status.get('capture_peak')} against the "
            f"{status.get('dead_input_bound')} bound): this day is NOT a measurement of whether a listener replies"]
        sound["ok"] = False
    window = report.get("window") or {}
    # Compare the two readers AFTER the report exists; disagreements can only add problems.
    if not unit.get("readable"):
        # An unreadable unit must be a NAMED problem: otherwise an empty block reads as "no restarts".
        sound["problems"] = list(sound.get("problems") or []) + [
            f"the live unit could not be read ({unit.get('error') or 'no output'}): this receipt cannot speak to "
            f"its ActiveState or NRestarts, and restarts below come from the log's markers, not from systemd"]
        sound["ok"] = False
    disagreements = liveness_disagreements(live, window)
    if disagreements:
        sound["problems"] = list(sound.get("problems") or []) + disagreements
        sound["ok"] = False
    span = float(window.get("span_s") or 0.0)
    receipt = {
        "schema": SCHEMA,
        "written_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "command": command,
        "log": str(log),
        "since": since,
        "since_source": scope_source,
        "liveness": live,
        # Item 386: the input's size, and the measured cost of the two passes over it (this scan, plus the report
        # subprocess). Declared rather than assumed: a shared single pass would have to change report()'s contract.
        "log_file": log_facts(log),
        "read_cost": {"scan_s": live.get("scan_s"), "rows_read": live.get("rows_read"),
                      "passes": 2,
                      "note": "two passes over one log (this scan + the report subprocess); measured, not assumed"},
        # The live unit is NOT necessarily the process that wrote the log (F4): say which one this is, and whether
        # the relationship could be determined at all (item 384).
        "unit": unit,
        "producer": prod,
        "unit_describes": "live unit state at write time, not the producer of this log",
        "window_class": window_class(span, known=window.get("known") is not False),
        "day_status": status,
        # Item 418: "no reply" is two different findings, and a human must be able to tell which one they are reading.
        "measurability": meas,
        "window": window,
        "counts": report.get("counts"),
        "pre_boundary_note": (f"{live['pre_boundary_excluded_s']} s before {live['boundary_at']} "
                              f"(from the earliest log row {live['earliest_row_at']}) is OUTSIDE this window: "
                              f"liveness was not recorded there, so it is excluded rather than counted as "
                              f"observation or as downtime")
        if live.get("pre_boundary_excluded_s") else "no log time precedes the liveness boundary",
        # Refuse branch, made true in the FILE and not only on stdout: an unsound receipt carries no rates, so
        # nothing can be quoted out of it (independent review, item 376 F6). The counts and the problems remain,
        # because they are what a reader needs to see WHY it is unsound.
        "rates": (report.get("rates") if sound["ok"] else None),
        "rates_withheld": (None if sound["ok"] else
                           "withheld: this receipt is unsound, so no rate may be quoted from it"),
        "human_replies": report.get("human_replies"),
        # Item 427: the one number a reader should take away about replies. Rows can CARRY reply_measured while being
        # retracted, annotated UNKNOWN, or produced by a merged session; only an attributed row is usable corpus.
        "usable_replies": ((report.get("human_replies") or {}).get("attributed_to_a_known_playback") or 0),
        # Item 411: the live-only figures travel WITH the totals, so neither can be mistaken for the other.
        "live_only": report.get("counts", {}).get("live_only"),
        "test_traffic_sessions": report.get("counts", {}).get("test_traffic_sessions"),
        "refusal_codes": report.get("refusal_codes"),
        "soundness": sound,
        # The embedded raw report carried its own copy of the rates, so withholding the top-level key left the
        # numbers quotable inside the same file (independent review, item 376 F6, round 3). The copy is stripped.
        "report": (report if sound["ok"] else
                   {k: v for k, v in report.items() if k != "rates"}
                   | {"rates_withheld": "withheld: this receipt is unsound"}),
        "report_rates_stripped": not sound["ok"],
    }
    return receipt, report


def _secs(value, label: str) -> str:
    """Never render a missing field as "None": on an UNKNOWN window these are absent, and "quiet Nones" is not a
    number a reader can use (independent review, item 376 C1)."""
    return "n/a" if value is None else f"{label} {value}s"


def newest_refusal_trace(log: pathlib.Path) -> dict | None:
    """The most recent drill_refused_rig row, so the refusal can be described by its own measurements (item 396)."""
    newest = None
    try:
        for line in log.read_text().splitlines():
            if "drill_refused_rig" in line:
                try:
                    newest = json.loads(line)
                except json.JSONDecodeError:
                    continue
    except OSError:
        return None
    return newest


def day_status(counts: dict, trace: dict | None = None) -> dict:
    """Item 396: a day whose attempts were all refused by the rig is NOT a day nobody tried.

    The difference matters because tomorrow's ledger is written from this receipt: "not exercised" invites waiting,
    "refused by the rig" invites fixing the microphone.
    """
    playbacks = int(counts.get("playbacks_observed") or 0)
    refused = int(counts.get("refused_attempts") or 0)
    if playbacks > 0:
        return {"status": "exercised", "refused_attempts": refused}
    if refused > 0:
        code = (trace or {}).get("refusal_code") or "unknown_code"
        peak = (trace or {}).get("capture_peak")
        bound = (trace or {}).get("dead_input_bound")
        return {"status": "refused_by_rig", "refused_attempts": refused,
                "refusal_code": code, "capture_peak": peak, "dead_input_bound": bound,
                "meaning": (f"{refused} attempt(s) were refused by the rig ({code}; loudest frame {peak} against the "
                            f"{bound} bound), so this day holds no measurement of the listener - fix the input before "
                            f"reading anything into the zero")}
    return {"status": "not_exercised", "refused_attempts": 0,
            "meaning": "no playback was observed and no run was refused: nobody tried this day"}


def human_summary(receipt: dict) -> str:
    w = receipt["window"]
    c = receipt["counts"] or {}
    h = receipt["human_replies"] or {}
    # Item 411: the live-only block, if this receipt carries one (older receipts do not, and then the totals stand).
    lv = receipt.get("live_only") or c.get("live_only") or {}
    lines = [
        f"day readout  {receipt['written_at']}",
        f"  window : {w.get('span_human') or 'unknown'} ({w.get('first') or 'n/a'} -> {w.get('last') or 'n/a'}), "
        f"class {receipt['window_class']}",
        f"  time   : {_secs(w.get('quiet_gap_s'), 'quiet')} | {_secs(w.get('downtime_s'), 'downtime')} | "
        f"{_secs(w.get('missed_beats_s'), 'missed_beats')} | "
        f"{_secs(w.get('indistinguishable_s'), 'indistinguishable')} | "
        f"{_secs(w.get('unattributed_s'), 'unattributable')}",
        f"  day    : {receipt.get('day_status', {}).get('status')}"
        + (f" - {receipt['day_status']['meaning']}" if receipt.get("day_status", {}).get("meaning") else ""),
        # Item 418: this line exists so "no reply today" cannot silently mean "the instrument was broken today".
        (lambda m: f"  measurable: {m['statement']}" if m.get("derived") else
                   f"  measurable: UNKNOWN - {m.get('why')}")(receipt.get("measurability") or {}),
        f"  counts : rows {c.get('rows')} | playbacks {c.get('playbacks_observed')} | "
        f"refused_by_rig {c.get('refused_attempts')} | "
        # Item 427: a bare "reply_measured 2" is what let this lane's published status say two replies while its own
        # headline said zero. The number now carries how many of those rows are USABLE (attributed to a known playback),
        # so the count can never again be read as "two people replied".
        f"reply_measured {c.get('reply_measured')} "
        f"({(receipt.get('human_replies') or {}).get('attributed_to_a_known_playback') or 0} usable, "
        f"{c.get('reply_measured')} rows carry the class) | no_speech {c.get('no_audible_speech')} | "
        f"rig_audio {c.get('unmeasurable_rig_audio_joined')} | unclassified {c.get('unclassified')}",
        # Item 428(c): the live figure is the LIVE rows' usable count, not the total. Copying the total would report a
        # test-traffic row as usable in both places, which is the hole the item exists to close.
        (f"  live   : rows {lv.get('rows')} | reply {lv.get('reply_measured')} "
         f"({lv.get('usable_reply', 0)} usable) | no_speech "
         f"{lv.get('no_audible_speech')} | no_words {lv.get('unmeasurable_no_words')} "
         f"({c.get('test_traffic_sessions')} session(s) of operator test traffic excluded)"
         if c.get("test_traffic_sessions") else
         "  live   : identical to the totals - no session is marked as operator test traffic"),
        f"  replies: attributed {h.get('attributed_to_a_known_playback')} | classified {h.get('classified_reply_rows')}"
        f" | without provenance {h.get('rows_without_provenance')}",
        f"  sound  : {'OK' if receipt['soundness']['ok'] else 'UNSOUND - ' + '; '.join(receipt['soundness']['problems'])}",
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--log", required=True, type=pathlib.Path)
    ap.add_argument("--out-dir", type=pathlib.Path,
                    default=pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/readouts"))
    ap.add_argument("--since", help="ISO timestamp: judge only rows at or after this (scopes out the pre-beat era)")
    ap.add_argument("--json", action="store_true", help="print the receipt instead of the human summary")
    args = ap.parse_args(argv)

    if not args.log.exists():
        raise SystemExit(f"no log at {args.log}")
    receipt, _report = build(args.log, args.since)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    # Microseconds AND a collision check: two invocations in the same second overwrote each other and the day
    # receipt was destroyed by a minutes-long check (measured 2026-12-12). A receipt is never replaced.
    now = datetime.datetime.now(datetime.timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    # Exclusive create (F5): exists()+write is a TOCTOU window, and the claim is "never overwrites".
    payload = json.dumps(receipt, indent=2)
    n = 0
    while True:
        path = args.out_dir / (f"readout-{stamp}.json" if not n else f"readout-{stamp}-{n}.json")
        try:
            with open(path, "x") as fh:
                fh.write(payload)
            break
        except FileExistsError:
            n += 1
            if n > 1000:
                raise SystemExit("could not find a free receipt name")
    receipt["receipt_path"] = str(path)

    # Item 381: ONE stable path a ledger or the day job can cite without listing the directory. It never replaces a
    # receipt, and it carries the soundness verdict and window class inline, so citing "latest" cannot launder an
    # unsound receipt or an hours-window rate into a day claim. Written atomically (temp + rename) so a reader never
    # sees a half-written pointer; if it fails, say so rather than leaving a stale one.
    pointer_path = args.out_dir / "latest.json"
    pointer = {"receipt": path.name, "receipt_path": str(path),
               "written_at": now.isoformat(),
               "window_class": receipt["window_class"],
               "window_span_human": (receipt.get("window") or {}).get("span_human")
               if isinstance(receipt.get("window"), dict) else None,
               "soundness_ok": bool(receipt["soundness"]["ok"]),
               "rates_withheld": not bool(receipt["soundness"]["ok"]),
               "command": receipt["command"]}
    try:
        tmp = pointer_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(pointer, indent=2))
        os.replace(tmp, pointer_path)
    except OSError as exc:
        print(f"  pointer: FAILED to update {pointer_path} ({exc}); the receipt above is still valid")
        return 3

    if args.json:
        print(json.dumps(receipt, indent=2))
    else:
        print(human_summary(receipt))
        if not receipt["soundness"]["ok"]:
            print("  rates  : WITHHELD (receipt is unsound; counts and problems above)")
        print(f"  receipt: {path}")
    return 0 if receipt["soundness"]["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
