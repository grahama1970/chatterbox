# BENCHMARKS — DUPLEX-TIMING-V1

Numeric gates for docs/GOAL_DUPLEX_TIMING_V1.md. Every claim cites a receipt file (path + numbers) and the
command that made it. Self-authored tests are not proof; a live run through :8018 or the player is.

## Gates

| Gate | Measurement | Pass bar | Status 2026-12-05 | Receipt |
|---|---|---|---|---|
| G-B first audio | `python3 /tmp/chatterbox-probes/sent.py` style probe: one /synthesize per sentence, embry voice, 3+ runs per length, host load avg recorded | First audio **< 700 ms on >= 9 of 10 runs** for an opening sentence of **<= 5 words**, at host load avg **< 30**; and every later sentence flushed per sentence at **>= real-time rate** (audio seconds delivered per wall second >= 1) | NOT MET. Load 24: 2 words 426-634 ms (met), 5 words 824-894 ms (missed), 11 words 1177-1346, 20 words 1935-2147 | NEXT.md lines "332b PROBE" and "332b REPEAT" |
| G-A barge-in | Play a rendered turn through the test player, speak over it; timestamp = mic speech onset -> player output silent | **< 200 ms on >= 18 of 20 trials** | NOT BUILT. Server only sets a flag; no listening player exists | NEXT.md "BARGE-IN SOURCE READ" |
| G-C backchannel | Blind A/B/C page, "mm-hmm" mixed at detected pauses vs mid-speech vs none; owner labels | Owner labels the pause version **natural on >= 5 of 6** clips and the mid-speech control **intrusive on >= 5 of 6** | PARTIAL. 1 clip, 3/3 correct (X=A natural, Y=C none, Z=B intrusive) | outputs/token-train/tag_rows/votes.jsonl 2026-12-02 11:37 |

## Known limits of the current numbers

- G-B floor is voice conditioning, not generation: `latency_events` on a cache hit shows
  `voice_conditioning_ready` at 684.6 ms of 778.6 ms total (load 60); ~425 ms at load 24.
- `/synthesize-batch-stream` is not incremental: first byte 3153-5401 ms for a 20-word line (3 runs).
- Absolute times depend on host load from other lanes; always record `uptime` with the run.

## Provisional bars (not research-grounded)

The 700 ms, 200 ms and real-time-rate figures were chosen by the seat from practice, not from literature.
Ground them with `$brave-search` (conversational-turn latency and interruption-response studies) before any
gate is declared failed on a near miss. If research moves a bar, the owner amends this file (revision noted).

## Drift check (every scheduled review)

Read this file and the goal doc. For the work done since the last check, name the gate it served (G-A, G-B, G-C)
or say "none". These are drift and must stop:
- Work on Haru integration, IndexTTS emotion, diarization, memory receipts, or any non-goal item.
- Harness polish, extra dashboards, or "one more detector" not on the path to a gate.
- A report that cites runs or tests without saying which gate and whether the bar was met.
- Loosening a bar, or re-running a near miss until it passes, without the owner amending the file.

## Early stopping

- STOP when all three gates are MET with receipts and the owner has listened: mark the goal complete and do not
  add stages.
- STOP and ask the owner if two focused attempts on the same gate fail with no measured movement; do not attempt
  a third mutation of the same thing.
- No change, no new evidence, and an unchanged blocker: say "no change, blocked on X" and stop.
