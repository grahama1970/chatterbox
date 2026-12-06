# BENCHMARKS — DUPLEX-TIMING-V1

Numeric gates for docs/GOAL_DUPLEX_TIMING_V1.md. Every claim cites a receipt file (path + numbers) and the
command that made it. Self-authored tests are not proof; a live run through :8018 or the player is.

## Gates

| Gate | Measurement | Pass bar | Status 2026-12-05 | Receipt |
|---|---|---|---|---|
| G-B first audio | `python3 /tmp/chatterbox-probes/sent.py` style probe: one /synthesize per sentence, embry voice, 3+ runs per length, host load avg recorded | First audio **< 700 ms on >= 9 of 10 runs** for an opening sentence of **<= 5 words**, at host load avg **< 30**; and every later sentence flushed per sentence at **>= real-time rate** (audio seconds delivered per wall second >= 1) | **MET (2026-12-06, rev5), on the live :8018.** Image embry-voice-chatterbox:gb-03420ef (code 03420ef), opening sentence of 5 words, 10 runs: first audio byte 417 / 583 ms min / max, **10 of 10 under 700 ms**. Later sentences: each run delivered 9.5-10.9 s of audio 6.2-7.5 s before playback would have ended (whole stream in 3.1-4.4 s), so every later sentence was buffered before the previous one finished. Side-container run at load 25: 381-584 ms, 10/10. CAVEAT: live-run load avg read 31.9 at the end (bar says < 30); the side-container run was under 30. REGRESSION during rollout (fixed): the promotion dropped the /work mount and two env values; alex/jordan/spyke returned 400 for ~30 min (17:57-18:28Z); restored, 4/4 voices render (spyke cli-ee4e4933…) | outputs/duplex-gb/gb-live-8018-2026-12-06.jsonl, gb-8021-5word-2026-12-06.jsonl (under /mnt/storage12tb/skills/chatterbox-speak)
| G-A barge-in | Play a rendered turn through the test player, speak over it; timestamp = mic speech onset -> player output silent | **< 200 ms on >= 18 of 20 trials** | **NOT MET as measured through the test speakerphone; the player's own path is met (rev6, 2026-12-06).** Harness outputs/duplex-gb/bargein_harness.py: Silero VAD on 32 ms mic blocks (Jabra SPEAK 510 USB speakerphone), injected speech clip, 20/20 valid trials. Detected speech -> output stopped: **1.3 / 12.6 / 37.8 ms** (min / median / max), 20/20 under 200 ms. Speech actually starts -> output silent (what a person feels): **~190 ms median, up to ~345 ms**, about 10 of 20 under 200 ms. Why: the rig has a FIXED ~156 ms speaker-to-mic path (1 kHz pulse, 137-157 ms over 6 runs: output buffering + air + the speakerphone's own mic DSP); the clip's speech begins 96 ms into the file. Detector reaction after removing both: ~24 ms median. Software is at its floor; the remaining latency is the microphone hardware. Open: whether the bar counts the microphone's own processing delay (then a lower-latency mic is needed), or measures the player path only (then MET). Server stop endpoint was not exercised (the /synthesize response carries no turn_id). | outputs/duplex-gb/bargein-20-2026-12-06.jsonl (trials), rig pulse measurement in NEXT.md (under /mnt/storage12tb/skills/chatterbox-speak)
| G-C backchannel | Blind A/B/C page, "mm-hmm" mixed at detected pauses vs mid-speech vs none; owner labels | Owner labels the pause version **natural on >= 5 of 6** clips and the mid-speech control **intrusive on >= 5 of 6** | **MET (2026-12-05, rev4).** Owner labelled all 18 clips on the 6-conversation blind page (shuffled X/Y/Z per row): pause-placed A rated natural **6/6**, mid-speech control B rated intrusive **6/6**, no-mm-hmm control C heard as none **6/6**. Earlier 1-clip run: 3/3. Scope note: placement only; backchannel FREQUENCY is not gated (see Provisional bars). | votes: outputs/token-train/tag_rows/votes.jsonl tag "bc6"; key: outputs/backchannel6/key6.json; clips: outputs/backchannel6/bc6-*.wav |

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
