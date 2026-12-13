# CLAIMS

What this lane can and cannot say. Every claim below cites a file, a test, or a receipt field that
`tests/test_claims_document.py` checks still exists — so this page cannot quietly rot into confidence.
Two minutes to read; the ledger in `NEXT.md` is the history, not the summary.

## 1. Measured and proven

| Claim | Evidence |
|---|---|
| The capture clock is measured, not assumed: the chain refuses a run whose clock could not be established | `tests/test_capture_clock.py`; receipt `stages.2_capture.clock_measured = true` in `/mnt/storage12tb/skills/chatterbox-speak/outputs/cycle-20261212T180337/receipt.json` |
| A chain run completes all five stages with a gap matching the planted truth inside the rig's calibrated latency (1.346 s against 1.5 s planted; latency 0.211–0.218 s) | same receipt: `stages.3_detect.gap_s`, `stages.2_capture.playback_end_s = 13.856` |
| The recorder's lost time is reported, never implied: `recorder_lost_s = 0.086` on the same run | same receipt field; `tests/test_capture_clock.py` |
| Transcription of room audio is usable when the capture is loud enough (median 0.105 WER; 0.018–0.158 across four captures at peak ≥ 0.07) | gate constant `TRANSCRIPT_MIN_PEAK` in `scripts/reaction_capture.py`; `tests/test_reaction_capture.py` |
| A reaction below the level gate stores measurements and a stated reason, never invented words | `tests/test_reaction_capture.py`; `content_note` field on the row |
| Labels are deterministic ordered rules with no catch-all; the rule id is stored beside the label | `tests/test_label_reactions.py` |
| Silent captures are refused by name instead of measured | `is_silent()` in `scripts/capture_with_clock.py`; `tests/test_capture_clock.py` |
| No tool truncates its own JSON, and no tool prints prose on stdout before JSON | `tests/test_json_stdout_contract.py` |
| Every rate in the day report names its numerator and denominator, and no rate is derived by subtraction | `tests/test_play_watcher_report.py` |
| The watcher states that its clock is unmeasured, and reports its lost time on every row | `scripts/play_watcher.py` `time_basis`; `tests/test_play_watcher_report.py` |

## 1b. Refusals and unfinished runs (the accounting, and its denominator)

Refusals are coded, never silent: `no_audible_sink`, `capture_failed`, `clock_unmeasured`, `short_run`,
`no_voiced_run`, plus the stage-level codes (`log_failed`, `label_failed`) and the incomplete-run codes
(`no_transcript`, `transcript_below_level_gate`, `row_not_readable`, `gap_missing`). `render_tail` was **retired**
by item 367's refute branch: on a live capture the level 300 ms after the clock's playback end is 0.0019, so that
test cannot fire, and a code that cannot fire implies a check that does not exist.

Rates name their own numerator and denominator, and every exclusion is printed beside them:

```
python3 scripts/cycle_report.py            # runs, codes, stages, pre-receipt breakdown, refusal rate
python3 scripts/capture_with_clock.py      # exit 0 measured / 1 clock unmeasured / 2 capture unusable
python3 scripts/play_watcher.py --report --log <play-watch.jsonl>
```

The numbers below are a **frozen snapshot**, checked by `tests/test_claims_document.py` against
`tests/fixtures/cycle_report_20261212.json` — so a typo or a silent edit fails the suite, while a new run on the
machine changes the live report without breaking this page (the refute branch of item 371: a document that breaks
on every new run gets deleted by the first person who hits it).

```json claims-snapshot
{
  "runs_with_receipt": 14,
  "chain_complete": 5,
  "chain_complete_original": 4,
  "chain_complete_reconstructed": 1,
  "refused": 9,
  "refused_with_code": 5,
  "pre_coding_era": 4,
  "runs_without_receipt": 8,
  "refusal_rate": {"numerator": 5, "denominator": 14, "value": 0.357},
  "pre_receipt_breakdown": {
    "stopped_after_stage_3": 5,
    "stopped_after_stage_2": 2,
    "undetermined_readback_unusable": 1
  }
}
```

What the snapshot means, in words a reader can check against it:

- **one receipt in this corpus is reconstructed, not original** (`chain_complete_reconstructed: 1`, item 370): it
  was derived from stage files, marked `reconstructed: true`, and carries per-field provenance;
- **four refusals predate refusal codes** (`pre_coding_era: 4`) and are excluded from the rate rather than guessed;
- **one run is genuinely undetermined** (`undetermined_readback_unusable: 1`, `cycle-20261212T175433`) because its
  5-readback.json was truncated at 6001 bytes; the other seven receipt-less runs are *known stopped*
  (`stopped_after_stage_3: 5`, `stopped_after_stage_2: 2`), which is a different claim;
- **eight run directories still have no receipt at all** (`runs_without_receipt: 8`), visible as an exclusion rather
  than silently absent from the denominator.

## 2. Measured, with its boundary stated

| Claim | Boundary | Evidence |
|---|---|---|
| Room transcription works | only above capture peak ≈ 0.07; at peak 0.0177 the same path scores 0.911 WER | gate in `scripts/reaction_capture.py` |
| The watcher's timeline is admitted to be UNMEASURED | session rows carry `clock_measured: false` and a `time_basis` string saying no marker can be played into a live conversation, plus a `recorder_lost_s` figure. The 0.028 s figure this row used to quote came from a scripted drill run and is NOT in this log, so it is not claimed here; the clocked chain (item 353) is where a measured clock exists. | `clock_measured`, `time_basis` and `recorder_lost_s` in `/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl` |
| A reply is searched for | only within 4 s of playback end, and only when no other playback stream joined the session | `max_gap_s`; `reply_classification` values in the same log |
| Playback capture rate | reported as `capture_rate` with its own numerator (`capture_attempts`) and denominator (`playbacks_observed`), plus the excluded `unclassified` rows. The VALUE is deliberately not pinned in this sentence: it moves with every playback, and the version of this line that quoted 20/36 was already stale one drill later (independent review, 2026-12-12). Read it from the command; the pinned figures live in the §1b snapshot, which is checked against a frozen fixture. | `python3 scripts/play_watcher.py --report --log <log>` |

## 3. Not measured

| Claim | Why not |
|---|---|
| **A real listener's reaction** | never attributed: the command prints `reply_measured: 1` but `human_replies.attributed_to_a_known_playback: 0` — the one classified row (18:17:01) has no `turn_id` and no measured clock, so the detector fired and attribution did not. `scripts/human_reply_drill.sh` exists for it and its refusal path was run for real (verdict FAIL, exit 5, nobody speaking) — the pass path needs a human voice, and any sound this machine can make is a PulseAudio stream the watcher must count as rig audio. |
| Whether any label rule generalizes | one labelled row; a single example cannot support a generalization. |
| Long-run reliability of the watcher | 24 h readout not yet taken; the current readout covers a 13-minute window and says so. |

**Until a human-reply row exists, this lane measures playbacks, not reactions.** No 0.00 in this repo is
evidence about listeners.

## 4. Refuted and dropped

| Idea | Why it was dropped |
|---|---|
| Capture listener reactions by waiting for them to happen (mechanism 2) | 1 of 79 renders had any reaction (item 341) — the lane now builds capture machinery instead of hoping |
| "66.7 % WER means the model is wrong" | refuted: it was a low-level capture. Above peak 0.07 the same path scores 0.018–0.158 |
| A 2 kHz click marker | locked onto speech and reported the "click" at 2.23 s in four different clips; replaced by a 6 kHz train |
| A single click as the clock | never recorded at all (the recorder's stream opens late); replaced by a train that identifies itself |
| Capping printed JSON at 6000 characters | produced invalid JSON for any large payload; the contract test now forbids the shape |
| Computing the day rate by subtraction (`attempts - invalid`) | the denominator could not be named; replaced by counts of named classes |
