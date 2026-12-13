#!/usr/bin/env python3
"""End-to-end proof for this lane (item 430).

Every link of this instrument has been proven by hand at some point, and every integration defect was found by a human
noticing that two numbers disagreed: two playbacks for one prompt, a 0.18 s span for a 2.6 s clip, a chain receipt that
crashed, a receipt that said "reply 2" over zero usable replies. This command checks the disagreement itself.

It does one thing:

  1. read the published figures (measurability split + usable replies) from the log
  2. run ONE entry invocation with the stored prompt clip
  3. find the session row that run produced
  4. read the figures again
  5. assert the DELTA the code promises, and print before/after so a disagreement is visible, not asserted away

The delta that must hold for a no-speaker run:
    exactly one new session row, classified no_audible_speech
    ended_by = counted_stream_end           (an instrument-attributed end, not the bound)
    span >= the prompt criterion            (it really was the prompt)
    could_measure +1                        (it counts as an opportunity someone could have answered)
    not_a_prompt unchanged, could_not_measure unchanged
    usable replies unchanged (0)            (nobody spoke, so no reply may appear)

Usage:
    python3 scripts/lane_proof.py                       # live log, plays one 2.6 s clip
    python3 scripts/lane_proof.py --log /tmp/x.jsonl    # scratch log (the entry is pointed at it)
    python3 scripts/lane_proof.py --broken-merge        # deliberately broken: must REFUSE (proves it can fail)

Exit codes: 0 the delta held, 1 the delta did not hold, 2 the run could not be performed (busy, rig, no row).
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import day_readout  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
LOG_DEFAULT = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl")
SESSION_CLASSES = {"reply_measured", "no_audible_speech", "unmeasurable_no_words",
                   "unmeasurable_rig_audio_joined", "unmeasurable_invalid_span"}


def rows_of(log: pathlib.Path) -> list[dict]:
    out = []
    try:
        for line in log.read_text().splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass
    return out


def figures(log: pathlib.Path) -> dict:
    """The published figures, from the same functions the readout uses - not a second implementation."""
    m = day_readout.measurability(log)
    q = subprocess.run([sys.executable, str(ROOT / "scripts" / "play_watcher.py"), "--report", "--log", str(log)],
                       capture_output=True, text=True)
    usable = None
    usable_error = None
    if q.returncode != 0:
        usable_error = f"play_watcher --report exited {q.returncode}"
    elif not q.stdout.strip():
        usable_error = "play_watcher --report printed nothing"
    else:
        try:
            d = json.loads(q.stdout)
            usable = (d.get("human_replies") or {}).get("attributed_to_a_known_playback")
            if usable is None:
                usable_error = "the report carried no attributed_to_a_known_playback figure"
        except json.JSONDecodeError as e:
            usable_error = f"the report was not JSON: {e}"
    return {"could_measure": m.get("could_measure"), "could_not_measure": m.get("could_not_measure"),
            "not_a_prompt": m.get("not_a_prompt"), "unknown": len(m.get("unknown") or []),
            "usable": usable, "usable_error": usable_error,
            "criterion_s": m.get("prompt_criterion_s")}


def check_delta(before: dict, after: dict, new_rows: list[dict], entry_rc: int,
                entry_row_at: str | None = None) -> list[str]:
    """The delta the code promises for ONE no-speaker entry run. Pure, so it can be tested without playing audio.

    Review findings on item 430 (all fixed here): every field check used to be CONDITIONAL on the field existing, so a
    malformed row could pass; a failed usable readback was coerced to 0 on both sides, so the invariant could pass without
    a reading; and row discovery could select an unrelated concurrent row. The checks are now unconditional, a missing
    readback is a failure, and when the entry printed its row the selection must match it.
    """
    failures: list[str] = []
    if entry_rc not in (0, 1):
        failures.append(f"the entry did not complete a run (rc {entry_rc}; 8 = the window was busy, 6 = the rig refused)")

    # a missing figure is not a passing figure
    for key in ("could_measure", "could_not_measure", "not_a_prompt"):
        if before.get(key) is None or after.get(key) is None:
            failures.append(f"{key} could not be read from the measurability split (before {before.get(key)}, "
                            f"after {after.get(key)})")
    if before.get("usable") is None or after.get("usable") is None:
        failures.append("the usable-reply figure could not be read back "
                        f"(before: {before.get('usable_error') or before.get('usable')}, "
                        f"after: {after.get('usable_error') or after.get('usable')})")

    if len(new_rows) != 1:
        failures.append(f"expected exactly 1 new session row, found {len(new_rows)}")
    row = new_rows[-1] if new_rows else {}

    if entry_row_at and row.get("at") != entry_row_at:
        failures.append(f"the row this run printed ({entry_row_at}) is not the session row selected "
                        f"({row.get('at')}): the proof cannot prove the row belongs to its own invocation")

    # REQUIRED fields: absence is a defect, never a silent pass
    cls = row.get("reply_classification")
    if not cls:
        failures.append("the new session row carries no reply_classification")
    elif cls != "no_audible_speech":
        failures.append(f"the new session was classified {cls!r}, not no_audible_speech "
                        f"(playbacks_in_session {row.get('playbacks_in_session')}, ended_by {row.get('ended_by')})")
    if not row.get("ended_by"):
        failures.append("the new session row carries no ended_by: an instrument-attributed end must be recorded")
    elif row.get("ended_by") != "counted_stream_end":
        failures.append(f"the session ended by {row.get('ended_by')!r} - an instrument end is required, not the bound")
    span = row.get("playback_end_s")
    criterion = after.get("criterion_s") or 0.0
    if span is None:
        failures.append("the new session row carries no playback_end_s, so its span cannot be checked")
    elif criterion and float(span) < criterion:
        failures.append(f"span {span}s is below the prompt criterion {criterion}s: the session was not the prompt")

    for key, delta in (("could_measure", 1), ("could_not_measure", 0), ("not_a_prompt", 0)):
        if before.get(key) is None or after.get(key) is None:
            continue      # already reported above; do not double-count a missing figure as a wrong delta
        got = after.get(key)
        want = (before.get(key) or 0) + delta
        if got != want:
            failures.append(f"{key}: expected {want} (before {before.get(key)} + {delta}), got {got}")
    if before.get("usable") is not None and after.get("usable") is not None:
        if after["usable"] != before["usable"]:
            failures.append(f"usable replies changed from {before['usable']} to {after['usable']} on a no-speaker run")
    return failures


def run_entry(log: pathlib.Path) -> tuple[int, str]:
    env = {"CHATTERBOX_LOG": str(log), "PATH": "/usr/local/bin:/usr/bin:/bin"}
    q = subprocess.run(["bash", str(ROOT / "scripts" / "listen_once.sh")],
                       capture_output=True, text=True, env={**__import__("os").environ, **env}, timeout=300)
    return q.returncode, (q.stdout or "") + (q.stderr or "")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--log", type=pathlib.Path, default=LOG_DEFAULT)
    ap.add_argument("--broken-merge", action="store_true",
                    help="deliberately play a second clip inside the reply window: the proof MUST then refuse, which is "
                         "how we know it is able to fail")
    args = ap.parse_args(argv)
    log = args.log

    before_rows = len(rows_of(log))
    before = figures(log)
    print(f"lane proof: {log}")
    print(f"  before : could_measure {before['could_measure']} | could_not {before['could_not_measure']} | "
          f"not_a_prompt {before['not_a_prompt']} | unknown {before['unknown']} | usable {before['usable']}")

    if args.broken_merge:
        # a second playback inside the same capture window is exactly the merge defect: two streams -> playbacks 2
        print("  broken variant: playing a second clip inside the reply window on purpose", flush=True)
        subprocess.Popen(["bash", "-c",
                          f"sleep 4; env 'PULSE_PROP_application.name=chatterbox-broken' paplay -d "
                          f"\"$(pactl get-default-sink)\" {ROOT / 'scripts' / 'assets' / 'prompt.wav'}"])

    rc, out = run_entry(log)
    print(f"  entry  : rc {rc}")
    for line in out.splitlines():
        if line.strip().startswith(("RESULT:", "row", "receipt")):
            print(f"    {line.strip()}")

    # wait for the watcher's session row (the entry already waits, but a merge can land later)
    deadline = time.time() + 40
    new = []
    while time.time() < deadline:
        all_rows = rows_of(log)
        new = [r for r in all_rows[before_rows:] if r.get("reply_classification") in SESSION_CLASSES]
        if new:
            break
        time.sleep(1)

    after = figures(log)
    print(f"  after  : could_measure {after['could_measure']} | could_not {after['could_not_measure']} | "
          f"not_a_prompt {after['not_a_prompt']} | unknown {after['unknown']} | usable {after['usable']}")

    printed_row = None
    for line in out.splitlines():
        if line.strip().lower().startswith("row"):
            printed_row = line.split(":", 1)[1].strip() if ":" in line else None
    failures = check_delta(before, after, new, rc, printed_row)

    print()
    if failures:
        print("  RESULT: REFUSED - the delta the code promises did not hold:")
        for f in failures:
            print(f"    - {f}")
        shown = (new[-1] if new else {})
        print(f"    row: {json.dumps({k: shown.get(k) for k in ('at','reply_classification','playback_end_s','ended_by','playbacks_in_session')})}")
        return 3 if args.broken_merge else 1
    row = new[-1]      # extracted check_delta() owns the analysis; the summary re-reads the row it accepted
    print("  RESULT: PASS - one entry run moved the readout exactly as the code says it should:")
    print(f"    session : {row.get('at')} {row.get('reply_classification')} span {row.get('playback_end_s')}s "
          f"ended_by {row.get('ended_by')}")
    print(f"    delta   : could_measure {before['could_measure']} -> {after['could_measure']}, "
          f"usable {before['usable']} -> {after['usable']} (unchanged, nobody spoke)")
    print("    NOTE: this proves the NO-SPEAKER path only. It does not exercise a measured human reply (items 429/417).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
