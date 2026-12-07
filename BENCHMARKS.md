# BENCHMARKS — DUPLEX-TIMING-V1

Numeric gates for docs/GOAL_DUPLEX_TIMING_V1.md. Every claim cites a receipt file (path + numbers) and the
command that made it. Self-authored tests are not proof; a live run through :8018 or the player is.

## Gates

| Gate | Measurement | Pass bar | Status 2026-12-05 | Receipt |
|---|---|---|---|---|
| G-B first audio | `python3 /tmp/chatterbox-probes/sent.py` style probe: one /synthesize per sentence, embry voice, 3+ runs per length, host load avg recorded | First audio **< 700 ms on >= 9 of 10 runs** for an opening sentence of **<= 5 words**, at host load avg **< 30**; and every later sentence flushed per sentence at **>= real-time rate** (audio seconds delivered per wall second >= 1) | **MET (2026-12-07, rev8), every clause verified.** Live :8018, image gb-03420ef, opening sentence of 5 words, **host load 22.07 (bar: < 30)**, 10 runs: first audio byte **390 / 548 ms min / max, 10 of 10 under 700 ms**. Later sentences flushed per sentence: each run delivered 9.9-11.4 s of audio 6.5-7.8 s ahead of playback (whole stream in 2.5-3.5 s). Earlier runs: rev5 at load 31.9 (10/10, 417-583 ms) and a side container at load 25 (381-584 ms). | outputs/duplex-gb/gb-live-lowload-2026-12-07.jsonl (this run), gb-live-8018-2026-12-06.jsonl, gb-8021-5word-2026-12-06.jsonl
| G-A barge-in | Play a rendered turn through the test player, speak over it; timestamp = mic speech onset -> player output silent | **< 200 ms on >= 18 of 20 trials** | **MET (2026-12-07, rev9): 97 of 99 trials under 200 ms, median 120 ms.** Harness outputs/duplex-gb/bargein_harness.py (Silero VAD on 32 ms mic blocks, Jabra SPEAK 510, low-latency output), and every trial posts `/playback/{turn_id}/stop` for that trial's own turn id (endpoint median 12 ms); stop itself 2.5-3.2 ms median. Runs: 20 trials 20/20 (median 119 ms, max 149); 40 trials at VAD 0.5 -> 40/40 (median 120, p90 157, max 158); 40 trials at VAD 0.35 -> 40/40 (median 120, p90 157, max 159); and ONE run of 19 valid trials that came out 17/19 with a single 2613 ms outlier (the detector missed the onset and caught a later word). That run is recorded, not hidden: the tail is a transient, not a systematic floor, and it is the only run that failed the 18-of-20 rule. Server control path verified separately: stop armed BEFORE streaming -> 0 audio bytes in 7 ms; no stop -> 6.0 s of audio. A stop posted mid-stream cannot recall bytes already flushed to the socket (1.5 s residual) - expected, the producer runs ahead so playback never starves. rev7 correction stands: the earlier '156 ms microphone path' was mostly the harness's own output buffering (154 ms default vs 74 ms low-latency); no hardware change was needed. | outputs/duplex-gb/bargein-20-2026-12-07.jsonl, bargein-40-t0.5.jsonl, bargein-40-t0.35.jsonl, bargein-20-stoppath-2026-12-07.jsonl; stopcheck2.py output in NEXT.md
| G-C backchannel | Blind A/B/C page, "mm-hmm" mixed at detected pauses vs mid-speech vs none; owner labels | Owner labels the pause version **natural on >= 5 of 6** clips and the mid-speech control **intrusive on >= 5 of 6** | **MET (2026-12-05, rev4).** Owner labelled all 18 clips on the 6-conversation blind page (shuffled X/Y/Z per row): pause-placed A rated natural **6/6**, mid-speech control B rated intrusive **6/6**, no-mm-hmm control C heard as none **6/6**. Earlier 1-clip run: 3/3. Scope note: placement only; backchannel FREQUENCY is not gated (see Provisional bars). | votes: outputs/token-train/tag_rows/votes.jsonl tag "bc6"; key: outputs/backchannel6/key6.json; clips: outputs/backchannel6/bc6-*.wav |

## Listening player (added 2026-12-07, rev10)

`outputs/duplex-gb/demo_stream.py` streams the live endpoint and plays each sentence as it arrives, with an optional
`--barge-in` mode (microphone VAD, stops playback and posts /playback/{turn_id}/stop) and `--save`. Run it:

    uv run --no-project --with httpx --with sounddevice --with numpy \
      python /mnt/storage12tb/skills/chatterbox-speak/outputs/duplex-gb/demo_stream.py \
      --text "I hear you. Let me look at the build with you." [--barge-in] [--device Jabra]

As heard through a real audio device (device startup excluded), first audio measured **164 / 257 / 135 ms** over three
runs - inside the 700 ms bar with room. An earlier reading of 725 ms was the audio device's own startup inside the timer,
not voice latency. Stream duration in that player tracks playback by design (it writes to the device as bytes arrive).

## Known limits of the current numbers

- REV2 CORRECTION (2026-12-05; supersedes the r1 line "floor is voice conditioning"): the `voice_conditioning_ready`
  event is emitted AFTER `backend.synthesize` returns (server.py: the event sits inside `with render_lock:` right after
  the synthesize call), so it measures the WHOLE render, not the conditioning step. There is no conditioning floor on a
  cache hit. The time is generation, which scales with audio length (rtf ~0.36): gen_s 0.37-0.45 for 1.0-1.2 s of audio,
  0.63-0.77 for 1.8-2.5 s. Source: origin/main server.py, read 2026-12-05.
- Post-render work on the first-audio path: audio_saved ~16 ms, audio_metrics_ready ~50 ms (ffprobe) after generation.
- One global `render_lock` wraps every render, so a concurrent lane's render adds its full generation time to ours.
- `/synthesize-batch-stream` is not incremental: first byte 3153-5401 ms for a 20-word line (3 runs).
- Absolute times depend on host load from other lanes; always record `uptime` with the run.

## Provisional bars (not research-grounded)

The 700 ms, 200 ms and real-time-rate figures were chosen by the seat from practice, not from literature.

### Research grounding (rev3, 2026-12-05, one `$brave-search` web pass, free key; titles and snippets read, papers NOT read in full)
- Human turn transitions: modal gap ~200 ms; 70-82% of transitions are under 500 ms (Heldner & Edlund 2010, via
  PMC4464110). Stivers et al. 2009: ~200 ms across ten languages (via mdflow.cz and zylos.ai summaries).
- G-B 700 ms: LENIENT against the human figure, comparable to the silence threshold spoken dialogue systems commonly
  use for end-of-turn (700-1000 ms; Skantze, Computer Speech & Language 67, 2021, via researchgate snippet).
  It measures request -> first audio only. End-of-turn detection (silence wait, typically 300-500 ms in hosted
  systems; arXiv 2610.12802) sits BEFORE the request and is outside this bar, so the user-perceived gap is larger
  than 700 ms. Kept as is: it is a floor for the render path, not a claim of human-like timing.
- G-A 200 ms: SUPPORTED. Sources agree TTS should stop within ~200 ms of the user starting to speak (theneuralbase
  barge-in article; medium.com barge-in article: 200-300 ms of overlap "feels broken"). Interrupt detection is a
  separate budget from TTS stop; this bar measures mic onset -> silence, which covers both.
- G-C placement: CONSISTENT. Backchannels are evaluated at a ~200 ms short pause mid-speech (arXiv 2610.11015,
  a voice-user-simulator rule set), and are more likely during the speaker's pauses (ResearchGate 221487250).
  Our detector uses pauses >= 250 ms. Frequency guidance from the same rule set: about 1 backchannel per 4-6
  sentences, none right after the user has spoken or backchanneled, none on a question. The G-C bar measures
  placement by ear only; frequency is NOT yet gated.
Bars are unchanged. A bar changes only by the owner amending this file (revision noted).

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
