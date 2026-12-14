454. [ ] PERSONA MEMORY INJECTION INTO AUDIBLE CONTEXT + DELIVERY (tone/intensity/sfx/volume) + ON-DEMAND MEMORY
   REQUIREMENT (Graham 2026-12-14): relevant persona memories must be injected into the audible conversation context -
   e.g. the cat's name, the speaker's favorite tea, what happened the last time the cat knocked over the kettle (a vet
   trip? did alex and/or jordan get scalded?). They are graph nodes in memory reachable by multi-hop graph traversal,
   and missing memories must be CREATED ON DEMAND when the conversation needs them and added to persona memory the way
   $persona-dream does (provenance-bound persona-memory deltas). These memories drive the arc's facts and the DELIVERY:
   emotional tone, intensity, sfx and volume, which chatterbox-speak can set.
   MEASURED TODAY: /recall persona_memory tags persona:alex q "cat knocked over kettle / name of the cat" -> found False,
   items 0. No alex/jordan persona memories exist yet; audible_exchange.build_context injects only the turn history
   (now also memory agent_conversations turns, item 452) and calls chatterbox-speak as `speak --voice <v> --text <t>
   --no-play` with NO --tone/--intensity/--exaggeration/--arc/--context/--pace and a fixed +12 dB gain.
   CHATTERBOX-SPEAK Knobs that exist (speak --help): --tone (calibrated tone, e.g. careful_concerned, firm_boundary),
   --intensity low|medium|high (0.3/0.6/0.9), --exaggeration (audible emotion on turbo), --arc / --arc-input
   (conversation arc), --context (grounding note), --pace, --planned-pauses, --analyze, --engine turbo|indextts.
   PLAN: (1) per turn, a question-shaped /recall over persona_memory + persona_memory_edges / tom_edges /
   persona_entity_edges with tags persona:alex / persona:jordan (multi-hop), inject provenance-bound items into
   build_context; (2) on-demand creation: when the turn references a detail absent from memory, write it (owner- or
   agent-confirmed) as a persona_memory doc with persona tag + provenance, the persona-dream memory-write shape;
   (3) map the recalled affect to chatterbox-speak delivery (--tone/--intensity/--exaggeration/--arc/--context) and a
   per-line playback volume/sfx instead of the fixed +12 dB. Needs owner agreement on on-demand write policy.

452. [x] DURABLE AUDIBLE CONVERSATION CONTEXT VIA MEMORY agent_conversations ENDPOINT
   memory session (01a1ad5c, intercom c3e099d1): APPEND = POST /agent-conversations/turn (exists); READ-BACK
   GET /agent-conversations/turns is in review (404 today) - until deployed, POST /list filters{"session_id"}.
   scripts/audible_memory.py + unified_listener.serve(--session-id): seed history from read_turns, append heard+answer
   turns (HTTP only). LIVE: probe append -> {'ok': True, 'stored': 1}; daemon run --session-id audible-live-20261214b
   heard alex "Jordan, what do you think about the cat?" (0.685) -> jordan answered -> read-back listed heard+answer
   turns (source "list").
   REVIEW FIXES (first 452 review FAILed): oversized text (>4000) is REJECTED not truncated; `stored` must be a real int
   (true/1.0 rejected); transport/JSON errors wrapped as RuntimeError; read_turns fails closed on a 200 without a turns
   list and does not fall back on unexpected statuses; per-run unique turn id (uuid) instead of epoch seconds.
   TESTS: tests/test_audible_memory.py + the rest -> 61 passed.
   KNOWN: GET /agent-conversations/turns not deployed yet (fallback in use).

453. [ ] EMOTION TAGS HEARD IN THE AUDIBLE CONVERSATION + A CONVERSATION ARC
   WHY (Graham 2026-12-14): "why are we not hearing injected emotion tags as part of the responses in accordance to
   $chatterbox-speak" and "the conversation needs to have enough turns for a conversation arc".
   WHAT WAS WRONG: build_context told agents "plain text" and never mentioned the chatterbox-speak tag contract, so
   agents emitted no tags. Renderer check: `speak --voice jordan --text 'hey alex, [chuckle] that is funny'` ->
   tags_interpreted TRUE (Turbo accepts singular event tags [laugh][chuckle][sigh][gasp][surprised][angry][sarcastic]
   [happy] + pause tags; plural tags are v3-only and speak as literal text). FIX: build_context now describes the tag
   contract (sparingly, at most one, reference references/emotion-tags-and-pauses.md) and says the conversation is an
   arc of several turns; audible_exchange --turns default 2 -> 6.
   LIVE 6-TURN ARC 2026-12-14 (audible_exchange --first jordan --turns 6): all 6 turns stayed on jordan and ZERO tags
   were emitted. Causes found: jordan's spoken "hey alex, let's pour the tea..." was transcribed by ASR as "Hey, Ellen."
   (wake word lost -> lock-in never switched); later "Alex, shall we pour?" is mid-sentence (not a leading wake word);
   first two reply crops diarized None (scores 0.563 / 0.440). So: tags not heard because none were in the text, and the
   arc was one-voice because the wake word did not survive ASR - both open.
   NEXT: test whether the agents emit tags when prompted more directly; make the hand-over robust to ASR (e.g. name
   anywhere in the sentence, or a stronger prompt such as 'start with hey alex,'); re-run a >=6-turn two-voice arc.

451. [x] UNIFIED LISTENER BACKGROUND DAEMON - ALWAYS LISTENING, CONVERSATION STATE ACROSS WINDOWS
   scripts/unified_listener.py: serve() + `--daemon [--max-windows N] [--state ledger.jsonl]` runs window after window:
   record 44.1 kHz from the Jabra mic, collapse overlapping segments of one utterance, diarize + transcribe, route a
   wake word (or the locked partner) via pi-intercom, speak the answer in the agent's own voice, keep the conversation
   history/partner across windows, skip duplicate utterances and echoes of its own last answer (is_echo), fail closed
   (ASR UNAVAILABLE, unanswered addressed ask, recorder error). Tests: tests/test_unified_listener.py (+4 daemon tests:
   lock-in/wake switch, duplicate skip, echo skip, no-wake wait, overlap collapse).
   LIVE SMOKE 2026-12-14 (live watcher stopped, one 9 s window, alex-voiced "Hey Jordan, what do you think about the
   kettle?" played from Anker):
     first run: heard 2 overlapping rows ("Hey Jordan." 0.0-1.5 speaker None + full sentence 0.75-3.0 alex) -> asked
     jordan TWICE (defect found live) -> added collapse_overlapping();
     re-run /tmp/p451_live2.out:
       heard alex score 0.666 "Hey Jordan, what do you think about the kettle?" -> addressed_to jordan
       answer_from jordan "It's on and thirty is ready, so I'd pour it before it stews too long."
       stats {"windows": 1, "heard": 1, "answered": 1, "skipped_duplicate": 0, "skipped_echo": 0}
   BLOCKER HIT AND CLEARED: the pi-intercom broker refused the CLI with "Too many registered intercom sessions"
   (broker.ts MAX_SESSIONS 128); three finished reviewer subagents were still alive holding slots - interrupted them,
   CLI `list --json` returned {"ok": true}, daemon then ran.
   KNOWN LIMITS: the daemon records, then asks (may take seconds), then speaks - speech during the ask/speak is not
   recorded; it is not yet a systemd user service (run `--daemon`); conversation state is in-process (not restored
   from --state on restart).
   REVIEW FIXES (first daemon review FAILed): window WAVs are unlinked after each window (318 MB/h); collapse_overlapping
   now requires shared utterance text (a fragment of the other row) so distinct overlapping utterances are both kept;
   last_answer is set only after playback succeeds (text-only replies are not echo-suppressed); seen key set bounded
   at 2000. Suites: 50 passed.

450. [x] ENROL SPYKE (EMBRY) AND AGREE THE VOICE MAP WITH SPYKE/SPARTA - DEFERRED BY SPYKE LANE
   DECISION (spyke 01a2086c, intercom id da765801, 2026-12-14): keep Alex and Jordan as the current voice scope; defer
   Spyke/Embry and Sparta voice enrollment; preserve unknown speaker labeling. No training, deployment or new voice.
   MEASURED (not enrolled): the repo's authorized embry reference persona_dream_voice_refs/embry_authorized_ref_30s_8s.wav
   (8.0 s, 24 kHz) vs the captured renders: embry 0.658, alex 0.524, jordan 0.558 - separable but with a small margin,
   and still not enrolled because enrollment is deferred.
   STATE: voice_registry.py enrols alex + jordan only; VOICE_OF = alex->alex, jordan->jordan; wording for an unknown
   speaker stays "unknown" with the explicit unattributed voice; an addressed agent with no mapping fails loudly.
   Replied to sparta (intercom reply 468bfab3) and spyke (message to 01a2086c) with the mapping and the deferral.

449. [x] LAND 445-448 (audible agent conversation) ONCE THE REVIEWER RETURNS A CLEAN VERDICT
   LANDED 151c76197166b92b120b733338cadf6db609d676 on origin/main:
     scripts/audible_exchange.py, scripts/voice_registry.py, scripts/unified_listener.py,
     tests/test_audible_exchange.py, tests/test_voice_registry.py, tests/test_unified_listener.py, NEXT.md
   REVIEWER: after 8 FAILs (each a real defect, all fixed), 9th pass PASS - /tmp/chatterbox-445i-review.log
     VERDICT: PASS, receipt /tmp/chatterbox-445i-receipt.json, review_verdict.py rc 0 verdict_captured.
   TESTS: .venv/bin/python -m pytest -q tests/test_audible_exchange.py tests/test_voice_registry.py
          tests/test_unified_listener.py -> 41 passed, 2 warnings in 2.92s.
   FIXES ON THE WAY: fail-closed ask/render/capture/ASR; sender `from` must match the asked session; expected partner vs
   observed speaker kept separate; strict shared wake matcher ("Hey Jordan." ok, "Jordan is right"/"heyjordan" not);
   diarization in the original file time base with per-window preprocessing and exact sample-derived timestamps; the
   unified live listener fails on recorder error, tiny file, no speech, unanswered ask, render/play failure.

448. [x] A LIVE ALEX-JORDAN CONVERSATION WITH A SPOKEN WAKE-WORD SWITCH
   LIVE RUN 2026-12-14, /tmp/audible-1797260707/watch.jsonl (live watcher stopped for the run, .venv python, 3 turns):
     turn 1 jordan (diarized jordan 0.679 margin 0.153) -> "hey alex, let's pour the tea first and then go through your
       AC-6(2) question."   transcript heard by the lane: "Hey Alex, let's pour the tea first ..." -> wake word names alex
     turn 2 target alex (diarized alex 0.742 margin 0.331) -> "hey jordan, tea first sounds good ..." -> wake word
       names jordan
     turn 3 target jordan (diarized jordan 0.685 margin 0.198) -> answers alex again.
   So the partner really switches on a spoken wake word heard through the mic (not just unit-tested): jordan -> alex ->
   jordan, each answer voiced in its own registered voice, transcribed, diarized, and carried in context.
   Context prompt now tells each agent to start with "hey <name>," to hand the conversation to that agent.
   Suite: .venv pytest tests/test_audible_exchange.py 21 passed.
   NOTE: the agents drifted into an AC-6(2) topic (from their own conversation context); that is agent content, not a
   lane defect. Transcripts are ASR of the spoken line and truncate slightly at the 1.5 s diarization window edge.

447. [x] UNIFIED LISTENER SERVICE - ONE PROCESS THAT REGISTERS AGENTS, WAKES THEM BY NAME, AND HOLDS THE CONVERSATION
   scripts/unified_listener.py: ONE command that owns the ear - register agents (voice_registry enrols alex/jordan by
   wake word + voice embedding), split a recording by speaker (resemblyzer windows, energy-gated, merged), transcribe
   each turn, route a wake word ("hey <name>" / "<name>,") to that pi session through pi-intercom, speak the answer in
   the agent's own voice, and carry the conversation history (compacted) across turns. File mode: --wav; live mic mode:
   --live --seconds N --turns N.
   LIVE EVIDENCE 2026-12-14 (live watcher stopped; listener recorded 9 s from the Jabra mic at 44.1 kHz while
   /tmp/p447_alex_call.wav, alex's voice saying "Hey Jordan, what do you think about the kettle?", played from the Anker
   speaker):
     {"heard": {"start_s": 0.0, "end_s": 1.5, "speaker": "alex", "score": 0.669, "words": "Hey Jordan.",
                "addressed_to": "jordan"}}
     {"answer": {"answer_from": "jordan", "text": "Hey Alex, good to hear from you. What can I help you with?"}}
   TWO-SPEAKER FILE PROOF (/tmp/p447_two_speakers.wav = alex line + 1 s gap + jordan line):
     0.0-3.0 alex score 0.78 "The kettle is on the counter and 30 is ready."
     2.25-5.25 jordan score 0.88
   FIX FOUND ON THE WAY: faster-whisper's PyAV decode fails on parec's 16 kHz wav here (PatchWelcomeError); 44.1 kHz
   (the rate the watcher's captures already use) transcribes cleanly - record() now captures at 44.1 kHz.
   TESTS: tests/test_unified_listener.py + test_voice_registry.py + test_audible_exchange.py -> 18 passed.
   LIMITS: the live heard segment was only 1.5 s ("Hey Jordan.", not the whole sentence) - diarize_file windows are
   1.5 s with 0.75 s hop and only the first window survived the decision; a live wake word switches the addressee in
   the loop, but a full spoken switch between alex and jordan across two live agents (with both answering in turn) was
   not run - jordan answered the alex-voiced call once. The listener does not yet run as a background daemon.

446. [x] DIARIZATION + A UNIFIED LISTENER THAT REGISTERS EACH AGENT - WHO IS IN THE CONVERSATION
   WHAT SHIPPED: scripts/voice_registry.py registers each agent with wake words AND a voice (resemblyzer embedding of its
   voice reference clip: alex -> voices/alex_longworth.wav, jordan -> voices/jordan_osmanski.wav), and identifies the
   speaker of a captured reply by cosine similarity with a score floor and a margin (unknown stays unknown, never forced
   onto the nearest agent). audible_exchange.py now speaks each agent in ITS OWN registered voice (VOICE_OF; an
   unregistered agent fails loudly instead of being voiced as embry), crops the reply segment from the capture and
   diarizes it, and keeps EXPECTED partner vs OBSERVED speaker separate.
   CALIBRATION 2026-12-14 (through the speaker -> room -> mic path, /tmp/p446): alex 0.723 (margin 0.316), jordan 0.652
   (margin 0.228), unregistered embry 0.542 (margin 0.008, rejected). MIN_SCORE 0.62, MIN_MARGIN 0.06. Direct-file
   scores were higher (alex 0.897, jordan 0.877, embry unknown 0.636) - the room path loses level/quality, which is why
   the floor is calibrated through the room.
   LIVE PROOF 2026-12-14, /tmp/audible-1797260306/watch.jsonl (loop, .venv python, one turn with jordan):
     jordan says: "Yes, the kettle is on the counter and thirty is ready. I'll leave it to steep a moment."
     diarized speaker: jordan (score 0.686, margin 0.226) | expected jordan
     transcript: 'Yes, the kettle is on the counter and 30 is ready.'
   TESTS: tests/test_voice_registry.py + tests/test_audible_exchange.py -> 17 passed (.venv python).
   ALSO FIXED FROM THE 445 REVIEW (FAIL receipt /tmp/chatterbox-445-receipt.json): ask_agent/render_line failures now
   end the loop non-zero and never promote an error payload to dialogue; missing venv fails loudly; fresh-capture rows
   are correlated per turn; --budget is passed into build_context; the heard transcript enters the context; wake words
   require a greeting or a comma ("Jordan is right" / "heyjordan" are not wake words); compact_history emits a marker.
   REMAINING: a UNIFIED RealtimeSTT listener service (one process that registers all agents and routes "hey <name>" to
   their pi session) is still unbuilt - today the watcher transcribes and audible_exchange routes; the voice registry is
   the enrollment half. A live spoken "hey jordan" switch (routing from a wake word in the captured transcript) was not
   exercised live - only by unit test.

445. [x] AUDIBLE TURN LOOP - SPEAK, LISTEN, TRANSCRIBE, ROUTE BY WAKE WORD, REPLY
   scripts/audible_exchange.py: the incoming line is rendered (chatterbox-speak, +12 dB) and played on the watched Jabra
   sink (the watcher opens a session and the prompt clip is accepted via CHATTERBOX_PROMPT_MEDIA=audible-in.wav); the
   addressed agent's answer is rendered BEFORE playback and played from the unwatched Anker speaker inside the 8 s reply
   window; the watcher (venv interpreter - system python3 has no faster_whisper) transcribes it, a "hey <name>" /
   "<name>," wake word routes the utterance via the pi-intercom CLI, LOCK-IN keeps the conversation with that agent
   until another wake word names someone else, and the history is carried in context and compacted (character budget,
   oldest turns dropped). Agents are told they have their normal tools and skills ($brave-search).
   LIVE EVIDENCE 2026-12-14, /tmp/audible-1797259547/watch.jsonl, two turns with jordan:
     turn 1: prompt 'The kettle is on the counter and 30 is ready.' -> jordan: 'Sure, the kettle is on the counter and
             30 is ready.' -> reply_measured playbacks 1 span 2.563, verdict SPEECH words exact.
     turn 2: no wake word -> lock-in to jordan -> heard 'The kettle is on and 30 is ready. Nothing else for me to do until
             someone pours.' -> reply_measured span 3.417, verdict SPEECH words exact.
   Named-agent wake matching unit-tested (tests/test_audible_exchange.py 4 passed both interpreters).
   KNOWN LIMITS: alex did not answer in this loop (provider 429 on anthropic/claude-opus-5-5, and one 240 s ask timeout);
   acl not exercised live. Wake-word routing was exercised by unit test, not by a live spoken 'hey alex' turn.
   DIARIZATION (Graham): the lane has no speaker identity - who is in the room is inferred by wake word / lock-in and
   the sink a playback came from, not by voice. A unified RealtimeSTT service with per-agent speaker registration is
   the next item; WhisperLive and pyannote embeddings are the local options (web_search 2026-12-14).

444. [x] ANOTHER AGENT CAN AUDIBLY ANSWER THE PROMPT - PROVEN WITH THE JORDAN SESSION (a human is still the only human)
   WHY: Graham: agents should be able to audibly listen and respond to each other, each addressable by a wake word
   ("hey, Alex"). This is the capability test: a real pi session replies, its line is spoken into the room, and the lane
   hears and transcribes it.
   WHAT RAN 2026-12-14 (live unit stopped during the exchange, scratch log /tmp/p444b/scratch.jsonl):
     1. alex (01a1c620) asked via intercom -> could not answer: provider 429 on anthropic/claude-opus-5-5 (rate limit).
     2. jordan (01a1c622, orchestrator) answered: "The kettle is on the counter and everything is ready."
     3. that line rendered through chatterbox-speak (voice embry, chatterbox_turbo, 2.72 s,
        outputs/1797258313-chatterbox-speak-f17fb3dd764548dd8d015051760b20ad/audio.wav)
     4. prompt played on the Jabra sink (watched); jordan's line played from the ANKER speaker (unwatched sink, so it is a
        voice in the room, not a counted playback); watcher on the Jabra mic.
   RESULT - THE LANE HEARD AND TRANSCRIBED IT, BUT ONLY AT +12 dB:
       normal level : no_audible_speech - reply window rms 0.0021, "voiced run after playback end was only 0.00s"
                       (the detector's gate did not open; espeak in item 443 was 0.0116 rms and did)
       +12 dB       : reply_measured  playbacks 1  span 2.607  reply rms 0.01284  start 4.34  dur 2.32
                       word_check: SPEECH  "The kettle is on the counter and everything is ready."   (exact)
   SO: agent-to-agent audible exchange WORKS end to end - session -> intercom -> TTS -> speaker -> mic -> detector -> ASR
   -> transcript. The sharp edge is DETECTOR SENSITIVITY, not the concept: a chatterbox_turbo reply at normal playback
   volume fell under the voiced-run gate. Raising the voice/volume (or lowering the gate on evidence) is the next
   engineering question, not a blocker to the path.
   DESIGN DIRECTION (not built, recorded because it is the point): each agent registers a wake word; a unified
   RealtimeSTT listener transcribes the room, matches "hey <name>", and routes the utterance to that pi session via
   intercom, whose reply is rendered by chatterbox-speak and played - so agents converse audibly and the lane's capture is
   the shared ear. Wake routing is the missing layer; the speak/listen legs are now demonstrated.
   NOT A HUMAN REPLY: this is an agent voice, synthetic, in a scratch log; usable human replies remain 0.

443. [x] THE REPLY LEG FIRES FOR A VOICE IN THE ROOM - PROVEN WITH A SYNTHETIC VOICE (NOT A HUMAN REPLY)
   WHY THIS ITEM EXISTS: every reply_measured row this lane ever produced had been either bleed or a misclassification, so
   the detector had never been shown to fire for an actual VOICE in the room. Graham pointed out the reply leg could be
   exercised with a generated voice instead of waiting for a person.
   EXPERIMENT 2026-12-14, live unit stopped, scratch log /tmp/p443/scratch.jsonl, watcher on the Jabra mic and watching
   only the Jabra sink:
     prompt played on the Jabra sink (watched),
     then a synthetic voice (espeak-ng, "I don't know, what do you think?") played from the ANKER speaker - an UNWATCHED
     sink, so it is a voice in the room, not a counted playback.
   RESULT:
     09:12:21  playback_ignored (the Anker playback, correctly not counted as the prompt)
     09:12:28  reply_measured  playbacks_in_session 1  span 2.603  reaction_present True
               reply start 3.94s dur 2.06s rms 0.01161
               word_check: SPEECH  words "I don't know what to do you think."  band 0.719  periodic 0.512
   WHAT THIS SETTLES: the reply leg works - mic -> capture -> detector -> ASR transcribes a voice in the room correctly,
   and the watched-sink filter keeps a playback from another speaker from being counted as the prompt. The instrument is
   not deaf to a voice.
   WHAT IT DOES NOT SETTLE, and why a human is still needed: this is SYNTHETIC audio. It is our own signal, not a person
   reacting, so it can never be a usable human reply (items 431/432) and it stays in a scratch log, not the live one.
   A synthetic voice proves the detector fires; only a person proves someone reacted.
   Suites unchanged (no code change).

439. [x] THE INVALID-SPAN ROW ASSERTS AN INSTRUMENT FAULT WITHOUT MEASURING ANYTHING - ONE OF THE TWO LIVE CASES SHOWS NO PLAYBACK AUDIO AT ALL
   WHY, from the day readout: 66 sessions carry unmeasurable_invalid_span. Most predate item 419's counted-stream fix (45 of
   them in the 11:00 hour alone), but TWO postdate the running build (mechanism start 12:32:37):
       2026-12-13T12:39:39  playback_end_s 0.056  span rms 0.00129  post-span rms 0.00123
       2026-12-13T12:56:01  playback_end_s 0.154  span rms 0.00327  post-span rms 0.00284
   The row's `reason` says, for ANY span under MIN_PLAYBACK_S, "this is an INSTRUMENT fault, not a silent room". That is a
   CAUSE ASSERTED WITHOUT MEASUREMENT, and the first case does not support it: its audio during the claimed span is
   indistinguishable from the audio after it (0.00129 vs 0.00123), so nothing was playing - a very short or very quiet
   stream is a different event from a recorder that started late.
   WHAT "DONE" MEANS.
     (a) The row MEASURES the span instead of asserting: span rms and the post-span rms are recorded, and the
         interpretation follows from them, not from the fact that the span was short.
     (b) The two interpretations are named: audio in the span at least 2x the post-span level => a late-started capture
         (instrument fault); otherwise => the stream itself was shorter/quieter than a playback (not an instrument fault).
     (c) Proven both ways on synthetic captures, and re-read against the two live rows so their reason matches their audio.
   REFUTE CONDITION. If the 2x criterion cannot separate the two live cases (0.00129/0.00123 = 1.05 vs 0.00327/0.00284 =
     1.15), then BOTH are the same class and the item must say so and name the single class rather than inventing a split
     the audio does not support.
   DONE 2026-12-13. THE REFUTE CONDITION FIRED AND IS THE OUTCOME: measured on the two live rows, span rms vs the level
   after it is 1.04 (12:39:39: 0.00129 vs 0.00124) and 1.09 (12:56:01: 0.00327 vs 0.00300) - both far under the 2x split, so
   BOTH live cases are ONE class: `short_or_quiet_stream` (the stream itself was shorter/quieter than a playback). No live
   row supports a "late-started capture" reading, and the split is NOT presented as measured on real data.
   WHAT SHIPPED:
     (a) finalise() now MEASURES the span before naming a cause: `span_rms` and `post_span_rms` are recorded on the row,
         and `_short_span_reason()` builds the reason FROM those numbers. The old text asserted "this is an INSTRUMENT
         fault, not a silent room" for any span under 0.25 s regardless of the audio.
     (b) Two interpretations are named and each is exercised: `late_started_capture` only when the span carries >= 2x the
         audio after it (audio IS present in the span), otherwise `short_or_quiet_stream` ("no distinct playback audio in
         the span ... NOT evidence of a late-started capture"). Unreadable audio => "no cause is claimed".
     (c) Proven on synthetic captures in both directions (a loud 50 ms head then quiet tail -> late_started_capture; a flat
         capture -> short_or_quiet_stream; missing file -> no cause), plus the wording pinned so the bare cause cannot
         return in emitted text (it may survive only in a comment).
   WHY THIS MATTERED: the row was telling a reader the recorder was at fault when, for the one live case we could measure,
   nothing distinct was playing. That is the same failure the lane keeps recording - a cause asserted in the grammar of a
   measured fact.
   Suites: system python3 492 passed; .venv 484 passed, 2 skipped; tests/test_play_watcher_report.py 50 passed.


438. [x] THE "ASK THE OPERATOR ABOUT WORDLESS ROWS" GAP IS REAL BUT UNFIXABLE WITHOUT ATTRIBUTION - MEASURED, CHANGE REVERTED
   HYPOTHESIS (raised by 437, tested here): the classifier deliberately bins some real replies as unmeasurable_no_words,
   and those rows are finalised with NO human prompt at all, so a reply the recogniser missed would silently vanish and
   never reach item 432's confirmation step.
   MEASURED 2026-12-13 (.venv, on every unmeasurable_no_words row in the live log):
     9 rows carry that class. 3 of them hold voice-band energy a lower floor would have kept:
       11:19:42  band 0.322  dur 1.00
       11:20:51  band 0.582  dur 0.60
       17:28:04  band 0.360  dur 0.42   <- 11 minutes after attempt #1 of the human run
     So the gap is real and not hypothetical: a row with voice-band energy was finalised with nobody asked.
   WHY IT WAS NOT SHIPPED: reading the same three rows' own fields shows they cannot support a confirmation:
       all three  turn_id = None          -> not attributed, so "do not know which turn it answered"
       two of three  playbacks_in_session = 2  -> a merged session, which item 419 forbids counting
       one records   playback_end_s = 0.267   -> on a 2.6015 s prompt, so its playback position is not credible
     A confirmation against those rows would attach a person's word to evidence that cannot be tied to a playback - the
     defect items 407/408 refused twice. The candidate rule was implemented, produced an EMPTY awaiting list against the
     live log (the operator would still never be asked), and was REVERTED in the same session rather than shipped as dead
     code. play_watcher.py was verified byte-identical to the landed version afterwards (sha256 db55ec1c55483410...).
   WHAT THIS MEANS FOR THE ONE HUMAN RUN: the rows a person could confirm are exactly the ones with a turn id and a single
     playback - which is what reply_try.sh produces (attributed row, playbacks_in_session 1, counted_stream_end). The 3
     wordless rows above came from earlier ad-hoc drills, not from the shipped command.
   RE-OPEN CONDITION: if a reply_try run produces an unmeasurable_no_words row WITH a turn id, playbacks_in_session 1 and a
     credible playback_end_s, then the operator CAN and SHOULD be asked about it - that is a new measurement, and this
     item's refutation does not cover it.
   Suites after the revert: system python3 488 passed; .venv 480 passed, 2 skipped.

437. [x] THE SPEECH-BAND SAFEGUARD CANNOT SEPARATE A VOICE FROM RUMBLE - CLOSED AS A MEASURED NEGATIVE RESULT, AND THE FLOOR STAYS CONSERVATIVE
   CORRECTION FIRST, because this item was opened on a number of MINE that was wrong: it claimed real speech measures 0.23
   (and that the highest rumble row measures 0.144). Both came from calling speech_band_share(path, start, DURATION) with
   an END time in the duration slot on the full 2.6 s clip. Measured with the call done correctly (third argument = the
   segment's own duration, 0.32-1.90 s), the real figures are different and they change the conclusion.
   MEASUREMENTS, all reproduced in this session (.venv, recogniser available):
     real speech, stored prompt clip + espeak probe, reply-sized windows:  0.502 - 0.904
       above 0.60 up to ~1.6 s; 1.80 s -> 0.502-0.554; 1.88 s -> 0.506-0.605
     every capture/rumble segment in the live log, on each row's own stored start+duration:
       0.582 (11:20:51), 0.520 (13:11:23), 0.468, 0.329, 0.322, 0.275, ... , 0.036
   THE TWO POPULATIONS OVERLAP: rumble reaches 0.582, real speech falls to 0.502 - margin -0.080. No band floor separates
   them, so the branch ("no words recognised but voice-band energy is present, do NOT veto a possible real reply") cannot
   be made both reachable and safe.
   WHAT WAS TRIED AND WITHDRAWN IN THE SAME SESSION: a floor of 0.30. It admits the 0.520 and 0.582 rumble rows as possible
   replies, which is the exact failure item 431 already paid for. SPEECH_BAND_FLOOR stays 0.60.
   WHAT SHIPPED:
     (a) The floor is unchanged; the accepted consequence is recorded rather than hidden: a real reply the recogniser misses
         at 1.80-1.88 s IS binned as unmeasurable_no_words. That is the fail-closed direction - losing a possible long/quiet
         reply beats publishing rumble as a human reply, and item 432's presence confirmation is the protection that does
         not depend on audio features at all.
     (b) Verified both ways with the recogniser forced to miss: short real speech (1.18 s, band 0.842) is KEPT
         (decided_by speech_band_over_recogniser); long real speech (1.88 s, band 0.568) is BINNED; the 0.582 and 0.322
         rumble rows are BINNED.
     (c) Every row now records band_floor and a `why` naming the measured band share and the floor that decided it, so a
         reader can see why a segment was kept or binned.
     (d) The code comment quotes 0.582 and 0.502, states "POPULATIONS OVERLAP", records the withdrawn 0.30 and names the
         author's end-vs-duration error - so the next agent cannot re-derive 0.23 and lower the floor "to fix" this.
   REVIEW: openai/gpt-5.6-luna FAIL on documentation only (findings 1 and 2 PASS) - item 437 still carried the superseded
   0.23/0.144 numbers and an unmet DONE requirement; this rewrite is that correction.
   Suites: system python3 488 passed; .venv 480 passed, 2 skipped; tests/test_play_watcher_report.py 46 passed.

436. [x] THE CAPTURE PATH IS A LIVE MICROPHONE, NOT A DEAD OR MUTED DEVICE - MEASURED
   WHY THIS ITEM EXISTED: attempt #1 of the human run (435) measured nothing, and "nobody spoke" and "the mic never
   delivers signal" would look identical in the log. Before asking for another attempt, that had to be ruled out - it
   needs no human and it decides whether the next run can possibly work.
   MEASURED 2026-12-13, read-backs in this turn:
     default source : alsa_input.usb-0b0e_Jabra_SPEAK_510_USB_501AA5274B1D022000-00.mono-fallback  (1ch 16000Hz)
     mute/volume    : mute=no, volume 60%
     capture        : 32000 frames / 2.00 s -> peak 0.00311, rms 0.00062, exact-zero samples 4.2%
     verdict        : LIVE - the capture path delivers real signal; a muted or disconnected device would be ~100% zeros.
   WHAT THIS SETTLES: the mic is not the blocker. It also puts the earlier false rows in context - their reply peaks
   (0.011-0.040) sit well above this 0.0031 room floor, so they were real acoustic events (prompt bleed and a knock), not
   numeric noise, which is consistent with item 431's finding that they cannot be told from a soft voice by level.
   WHAT IT DOES NOT SETTLE: whether a person speaking at normal distance produces enough level for the recogniser at 60%
   gain. A soft voice here could land in unmeasurable_no_words - "the mic works" and "the mic hears you" are different
   claims, and only attempt #2 with a person can distinguish them.
   REFUTE CONDITION. If three human attempts in a row measure nothing while the operator did speak during the window, the
       mic path itself is the defect: capture `python3 scripts/hear_check.py --seconds 6 --label speaking` (verdict
       HEARS_VOICE / RUMBLE_ONLY / DEAF) before any further change.
   ATTEMPT LOG (the run is the work; each line is one invocation, recorded whether or not it measures a reply).
     #1  2026-12-13T17:17:16Z  `bash scripts/reply_try.sh`  exit 1  UNMEASURED
         row 2026-12-13T17:17:30-05:00  no_audible_speech  ended_by counted_stream_end  span 2.621s
         playbacks_in_session 1  receipt /tmp/reply-try-20261213T221716Z.json
         proves: reply path NO (no usable reply yet) | no-speaker path yes
         reading: the prompt played and the session closed on the counted stream exactly as designed; no reply was
         captured. The tool cannot tell whether a person spoke - only the confirmation can, and there is none for this
         row, so it stays awaiting rather than usable. This run produced no candidate reply_measured row at all.
         If the operator DID speak during this window, this counts as attempt 1 of the 3-strike REFUTE escalation.
