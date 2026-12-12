# VISION — the most advanced local voice agent on earth

Status: ambition document, 2026-12-12. Every external number below is
**vendor-reported or paper-reported**, labeled as such; only the Chatterbox
numbers are measured on this machine (RTX A5000 24 GB, service on `:8018`).

Author: chatterbox lane, for Graham and the spyke orchestrating session.

---

## The thesis

The current field is racing on one axis: *"who has the best single model."*
Full-duplex giants already win that axis on paper (Moshi 160 ms theoretical /
~200 ms on an L4; PersonaPlex 205 ms with interruptions; NemotronLabs
VoiceChat 11B at 448 ms turn-taking with live tool calls). Chasing that axis
locally means owning an 11B-80GB model we cannot run and would not control.

**The unclaimed axis is the loop.** No local agent today can:

1. *anticipate* the end of your turn 240 ms before it happens,
2. decide in that window whether you are **finishing**, **pausing**, or
   **backchanneling** ("mm-hm" — don't yield the floor),
3. answer with a **prosody target** rather than a tag ("this sentence at pitch
   +0.6σ, rate −0.4σ, louder 2 dB"),
4. **verify** it hit that target from its own render, and
5. **remember the room** — who said what, in what voice, 40 minutes ago.

Chatterbox already has the hardest pieces of 3 and 4 (arc receipts, per-phase
tone, `--exaggeration`, analyzer read-back). It has none of 1, 2 and 5. That
is the gap worth owning, and it is ownable locally because it is *engineering*,
not parameter count.

Corollary — the strategic choice: **do not rebuild Chatterbox as a full-duplex
model.** Full-duplex end-to-end models lose exactly what spyke needs: a text
middle you can audit, tool-call, and gate. The literature names the production
pattern plainly — "Moshi+LLM+TTS hybrid" for the low-latency conversational
layer, cascade where controls must attach. Our version:

> **Duplex senses, expressive mouth, auditable cortex.**
> A duplex *interaction layer* (turn detection, barge-in, backchannels,
> diarization) wrapped around the *auditable* path (spyke's LLM, tool calls,
> receipts) driving an *expressive, steered* mouth (Chatterbox).

---

## The six pillars

Each pillar states: what exists, what we build, the **decisive measurement**,
and the **drop rule** (what result means "don't ship it").

### Pillar 1 — Predictive turn-taking (own the 240 ms before you stop)

**Exists.** Smart Turn v3 (BSD-2, audio-native semantic VAD, 23 languages,
commits interruptions in 159 ms per TurnBench); Easy-Turn (open, 4 states:
complete / incomplete / backchannel / wait, 1,145 h trainset); Anyreach-style
4-action models (start_speaking / continue_listening / start_listening /
continue_speaking, 240 ms anticipation, ~78 ms on CPU with KV-cache);
DualTurn (predicts turn ends 220 ms earlier than VAP); a 1.14 M-parameter
hierarchical model reporting ~36 ms median delay and 70.6 % backchannel F1.

**Build.** A `chatbox/turn` service on the same box: Silero VAD → Easy-Turn
(four states) → policy layer. Policy is ours and is where the intelligence
lives: a 4-state model alone is not a decision. Our policy must distinguish
"paused mid-thought" from "finished" using the *transcript so far* plus the
persona's expectation (spyke asking a long question gets a longer patience
window than a yes/no).

**Decisive measurement.** A 200-event labeled set recorded locally (not
borrowed): 3 speakers, 4 conversation types (casual, task, interview,
frustrated-user), each event labeled by a human as TURN-END / PAUSE /
BACKCHANNEL / INTERRUPT. Gate: end-of-turn recall ≥ 0.90 **and**
interruption false-positive rate ≤ 5 %. TurnBench warns the FPR is worst in
casual conversation precisely because backchannels look like interruptions — so
the casual subset must be reported separately, never averaged away.

**Drop rule.** If FPR on the casual subset cannot get under 10 % without
end-of-turn recall falling below 0.85, ship the model as *advisory* (it can
extend patience, never shorten it) and stop there.

### Pillar 2 — Agent backchannels that the *agent* decides to make

**Exists.** 3/6 owner-verified placements in the last round; the audio side is
solved (ear-confirmed clips, `[uh-huh]`-class macros, deterministic splicing).

**Build.** Move backchannel selection from "caller remembers to ask" to a
first-class decision: the turn model publishes a *floor state*; a small policy
decides "acknowledge now" and emits a <=300 ms clip at a splice-safe boundary.
Persona memory sets the ceiling (a grieving user gets no cheerful "mm-hm").

**Decisive measurement.** 30 real conversation minutes, each backchannel
judged by Graham as natural / intrusive / unnoticed. Gate: ≥ 80 % natural,
0 intrusive-back-to-back, and the *rate* must fall inside human norms
(roughly one every 20-40 s of listening, not per sentence).

**Drop rule.** Intrusive rate above 10 % at any naturalness level = the policy
is guessing; revert to caller-triggered backchannels.

### Pillar 3 — A prosody control plane (tone becomes a number, not a tag)

**Exists in the field.** SteerTTS exposes 12 prosody dimensions as z-scores
relative to the voice's neutral speech so a planner can slide pitch/rate/
loudness per sentence (vendor-reported: ~half a second to first streamed audio
on CPU, but weak on pause/voicing control and cloning similarity); ZONOS3-Mini
steers pace/emotion/projection/liveliness by activation steering in a ~100 M
active-parameter model; Boson Higgs Audio v2 (~4B, 102 languages) takes inline
`<|emotion:…|>`-style control tags with sub-40 ms TTFA reported on an H100;
Qwen3-TTS reports 97 ms streaming with natural-language emotion control and
3-second cloning.

**Exists here.** `--exaggeration` (base model, measured pitch 190→253 Hz for
embry, 173→312 Hz for jordan), per-phase arcs, tone presets, ear-verified SFX,
`arc-chart` receipts, `analyze-chatterbox-emotions` read-back.

**Build.** The thing nobody has: a **closed-loop prosody controller**. For each
sentence, spyke states an intent (`concerned, not alarmed`), a mapping layer
turns it into targets (F0 mean Δ, F0 range, rate, loudness, pause tier), the
voice renders, the analyzer measures, and a bounded corrector re-renders **at
most once** if the measurement misses by more than tolerance. The receipt then
carries intent → target → measured, which makes "did the voice actually sound
worried?" an arithmetic question instead of a vibe.

**Decisive measurement.** 40 sentences spanning 8 intents, 2 voices. For each,
the *measured* deviation from target. Gate: ≥ 80 % of sentences land inside the
declared tolerance on pitch and rate, and the residual misses are explainable
(the voice's own range, not the controller's).

**Drop rule.** If the corrector needs more than one re-render to hit tolerance,
or if the measured↔perceived correlation fails Graham's blind listen, stop —
prosody numbers that do not track perception are worse than tags, because they
look rigorous.

### Pillar 4 — Acoustic barge-in with duck-then-decide (not stop-then-restart)

**Exists here.** Turn-scoped stop (97/99 trials under 200 ms), measured 135-257 ms
first audio as heard.

**Build.** Three-stage response instead of binary stop:
1. **Duck** to −18 dB within ~40 ms of detected onset (keeps the thread of
   speech audible; humans do this),
2. **Decide** in the next 150-250 ms using the Pillar-1 floor state,
3. **Act**: resume if it was a backchannel; stop + acknowledge if it was an
   interruption; yield if it was a turn-end.

The distinction is the whole product. Today every sound stops the agent. A
human listener does not stop on "mm-hm" — they keep going, slightly quieter.

**Decisive measurement.** 60 injected events mid-utterance: 20 backchannels,
20 interruptions, 20 false alarms (cough, door, laugh). Gate: ≥ 90 % of
backchannels cause **no** stop and no audible discontinuity; ≤ 150 ms to duck;
0 resumptions that talked over a real interruption.

**Drop rule.** If ducking is perceptible as a glitch on more than 1 in 10
backchannels, drop to binary stop — a clean stop beats a broken duck.

### Pillar 5 — The room: streaming diarization + voiceprint identity

**Exists.** pyannote Community-1 (CC-BY-4.0), streaming Sortformer v2.1
(NeMo, up to 4 speakers, reported ~214× real-time factor), Nemotron 3
Diarization (open-weight, streaming, 8 speakers), DiariZen (open, competitive).

**Build.** Each input frame is attributed to a speaker cluster *and* matched to
a persona voiceprint (spyke / alex / jordan / Graham). Consequences spyke gets
for free:
- "who said that" answers grounded in a diarized transcript,
- per-persona memory writes (the *user's* turns and *another persona's* turns
  are different evidence),
- a party mode: several agents in one room, each with its own voice and its own
  turn-taking policy — the thing a single full-duplex model cannot do at all.

**Decisive measurement.** 20 minutes of 3-speaker local audio with ground-truth
turns; gate: DER ≤ 15 % (the pyannote-class published range on AMI/CALLHOME)
and voiceprint top-1 identification ≥ 95 % on speakers enrolled from their own
reference clips. Then a live 10-minute 3-agent conversation: does each agent
answer only its own name, and is every speaker attributed correctly?

**Drop rule.** If overlapping speech degrades attribution below the point where
spyke's memory writes would pollute the wrong persona, ship diarization as
*annotation only* (never as a memory-routing gate).

### Pillar 6 — Endless persona memory (the thing full-duplex models cannot do)

**Exists.** PersonaPlex keeps a system prompt pinned but its conversation
memory is a ~2.5-minute context window (2048 frames) — vendor-documented, and
the paper's "Endless Conversations" work is essentially admitting the problem.
MoshiRAG shows async retrieval bolted onto a duplex front end.

**Build.** Our advantage is already installed: `$memory` + persona journals +
`--recall-context`. The work is a **conversation state compiler**: every N
turns, compress the live conversation into a typed state (open threads,
commitments, emotional arc, unresolved questions) stored in Memory and
re-injected as a small prompt block. The voice never needs a long context; the
*agent* does, and the agent is auditable text.

**Decisive measurement.** A 45-minute scripted conversation with 6 planted
commitments and 3 planted emotional turns. Gate: at minute 40 the agent
recalls all 6 commitments, correctly attributes which persona made each, and
its delivery on the emotional threads still matches the arc it declared at
minute 5.

**Drop rule.** If the compiled state loses a commitment or misattributes one,
the compiler is not ready — and a voice agent that forgets what it promised is
worse than one that never promised.

---

## What "most advanced" is measured against (public benchmarks, adopted as gates)

We cannot honestly claim a leaderboard position without running the same
harness. So we adopt them, locally, as regression gates:

| Benchmark | What it measures | Published snapshot to beat |
|---|---|---|
| **Full-Duplex-Bench v3** (real disfluent human audio + chained tool calls) | Pass@1, interruption avoidance, tool-call latency | GPT-Realtime 0.600 Pass@1 / 13.5 % interruption avoidance; Gemini Live 3.1 fastest at 4.25 s but lowest turn-take rate 78 %; **no configuration passes > 60 %** |
| **Full-Duplex-Bench v1/v2** | pause handling, smooth turn-taking, overlap handling, backchannel | per-version tables |
| **TurnBench** | TURN / INTERRUPTION / BACKCHANNEL event accuracy + FPR by conversation type | 14 systems, including Smart Turn v3 at 159 ms commit |
| **Big Bench Audio** (HuggingFace speech-to-speech eval) | per-category answer accuracy + audio latency | run the pinned 40-question sample first |
| **Our own gates** | first audio p50/p95, barge-in, backchannel naturalness, prosody tolerance, DER | DUPLEX-TIMING-V1 rev10 receipts |

The ambitious statement, stated so it can be falsified: **on FDB-v3's tool-use
subset and TurnBench's casual-conversation FPR, a local spyke+Chatterbox stack
beats the best published open model** — because our cortex is a real LLM with
real tools and our floor policy is explicit, and because everyone else's FPR
problem is exactly the backchannel problem we are solving in Pillar 2.

If it does not beat them, the honest claim is "locally competitive on
turn-taking, superior on persona control and memory," which is still a claim
nobody else local can make.

---

## Latency budget (the arithmetic that makes it possible)

Measured today, as heard: **135-257 ms** to first audio; 390-548 ms from a
cold request at host load 22.

| Stage | Today | Target | How |
|---|---|---|---|
| user stops speaking → detected | VAD silence only | **0 ms** (anticipatory, 240 ms early) | Pillar 1 |
| decision (floor state + policy) | not present | 20-40 ms | CPU-resident model, KV-cached |
| first audio out | 135-257 ms | **< 120 ms p50, < 200 ms p95** | stream-first-token, voice conditioning cache (already 8 entries), CUDA graphs |
| duck on barge-in | n/a (hard stop) | **≤ 60 ms** | Pillar 4, mastered gain, no re-render |
| backchannel splice | 1 ms | 1 ms | already solved |

The only genuinely hard number is first audio under 120 ms with an expressive
voice. If Chatterbox cannot reach it, the honest options are (a) a dual-voice
design — a fast 100-200 ms voice for conversational turns, Chatterbox for
anything that must sound like *that* persona — or (b) accept 200 ms and win on
the other five pillars. Both are respectable; pretending is not.

---

## Roadmap with gates (each phase ships or dies on one measurement)

**P0 — Instrument the loop (1 week).** Turn/diarization services running offline;
the 200-event local turn set and the 20-minute 3-speaker set recorded. No
product changes. *Gate: the two datasets exist with human labels and a baseline
table.* Without this, every later comparison is vibes.

**P1 — Predictive turn-taking + duck-then-decide (2 weeks).**
`chatbox/turn` publishes floor state; `stream` consumes it; duck/resume/stop
three-stage barge-in. *Gate: Pillar 1 and Pillar 4 numbers above, on the local
sets.*

**P2 — Closed-loop prosody (2-3 weeks).** Intent → targets → render → measure →
one bounded correction; receipt carries all three. *Gate: Pillar 3 tolerance.*

**P3 — The room (2 weeks).** Diarization + voiceprints; per-persona memory
routing; party mode with 3 agents. *Gate: DER and voiceprint identification.*

**P4 — Conversation state compiler + public benchmark runs (3 weeks).**
45-minute memory test; FDB-v3 subset, TurnBench, Big Bench Audio wired as
retained evals with receipts. *Gate: Pillar 6 + a published comparison table.*

P0-P2 change the *experience*. P3-P4 change what is *possible to claim*.

---

## Non-goals (chosen, not forgotten)

- **Not** training a full-duplex speech model. The 11B-class models need an
  80 GB GPU and are research-licensed; PersonaPlex-class needs care with a
  2.5-minute memory ceiling we would fight.
- **Not** replacing Chatterbox's voice. Its ear-verified character is the
  product. New voices are additive, never a silent swap.
- **Not** letting a prosody number overrule ears. Measurement proposes; the
  blind listen disposes.
- **Not** shipping diarization as a memory-routing gate until DER is proven.
  Misattributed memory is worse than no memory.

## The one-line version

Everyone else is building a better mouth. We are building **a nervous system**
around the mouth we already ear-approved: it hears you finishing before you
finish, keeps talking through your "mm-hm", turns "concerned" into a number it
can hit and prove, ducks instead of dying, knows who is in the room, and
remembers what it promised 40 minutes ago — entirely on one local box.

That is the most advanced local voice agent on earth, and every piece of it is
measurable.
