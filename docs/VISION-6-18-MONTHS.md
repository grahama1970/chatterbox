# VISION — what is 6-18 months away (and might not be buildable yet)

Companion to `VISION-ADVANCED-VOICE.md`. That document is the buildable ladder
(turn-taking, prosody control plane, duck-then-decide, diarization, state
compiler). This one is deliberately *ahead* of what we can build: it names the
capability that would make this voice stack unlike anything local today, states
honestly why it is not buildable now, and defines the smallest experiment that
would tell us the gap is closing.

The rule for this document: an idea earns its place only if it has
(a) a mechanism, not a mood board; (b) one measurement that would refute it;
(c) a named missing ingredient — the thing 6-18 months of work or data buys.

---

## The proposal: **speculative affective dialogue**

Everything we have built so far is *reactive*. The agent hears, appraises, then
speaks. Humans in a good conversation are *predictive*: they begin composing
before you finish, they model how you will take the sentence, and they choose a
delivery that lands — often before the first word is out. Our stack cannot do any
of that. This is the capability that would put it in a different category.

Four mechanisms, each individually plausible, that only work together:

### 1. Speculative speech (branch pre-rendering)

Pre-render two or three *candidate openings* while the user is still talking,
keyed on predicted endings. When the turn ends, the chosen branch is already
warm, so first audio drops toward the measurement floor instead of the render
floor.

**Existing analogues:** speculative decoding in text LLMs; Moshi's continuous
generation loop; streaming TTS chunking. The closest deployed instance is now
MoshiRAG's *pre-RAG content* (Kyutai, arXiv 2604.12928): the model speaks a
coarse answer and filler ("let me check that for you") **before** retrieval
returns, so the audio is already playing while the work completes. That is
speculative speech with a warm branch in production. What nobody has published
is branch selection keyed on a *predicted dialogue continuation* — several
candidate openings rendered, one chosen at end-of-turn.

**Why not now:** each candidate costs a render and a slot in the voice
conditioning cache (currently 8 entries, 4 voices). Three branches × several
personas evicts the cache we depend on for latency. Needs a cached-branch store
keyed on predicted-intent, plus a cheap predictor good enough that the
probability mass on the chosen branch is high — otherwise we pay for branches we
discard, and the cost/latency tradeoff inverts.

**Refuting measurement:** on 200 real turns, does a 3-branch predictor put the
chosen branch in the top-1 more than 60 % of the time, and does that beat the
no-branch baseline on p95 time-to-first-audio? Below 60 %, branching is a tax.
For the predictor itself, DualTurn (arXiv 2603.08216) is the method to beat: it
learns turn-taking by generative pretraining on dual-channel conversational
audio with no silence timeouts, and TurnBench (arXiv 2608.25218) is the scoring
surface — 154 dyadic conversations, ~30 h, 106 speakers, triple-annotated for
end-of-turn and interruption, reported as AUC over per-frame probabilities.

### 2. A learned listener model (theory of mind, computationally)

Before choosing a delivery, simulate how *this* person will take it. Not "what
emotion should I convey" but "what will this sentence do to them, given what I
remember about them". The agent then picks the variant whose predicted effect
matches the intended effect (repair, de-escalate, celebrate, set a boundary).

**Why this is the real 6-18 month item — corrected 2026-12-12, and the correction
matters:** an earlier draft of this document claimed there is *no* public dataset
of utterance→listener-reaction at conversational granularity. **That is false.**
A verified sweep found several, and the honest claim is narrower and stronger:

| corpus | what it actually measures | why it is not what we need |
|---|---|---|
| OMG-Empathy (arXiv 1812.04891) | listener empathic response over time, frame-level, actor tells a scripted story to a naive listener | scripted stories, 10 listeners, no real stakes, no counterfactuals |
| Ide & Kawahara (arXiv 2205.11867) | every utterance annotated with *expressed* and *experienced* emotion (Plutchik) | text-level labels, not measured reaction; no prosody or timing |
| Ortega et al. (arXiv 2304.04472/04478), Ruede et al. | backchannel prediction: SwDA, GECO, Switchboard (~61k BC instances over 260 h) | tells you *when* someone says "uh-huh", not how they took the sentence |
| AliCHI (arXiv 2212.05489) | 635 sessions, 52 h, 200 participants, multimodal face-to-face | general conversation acts, no affect-reaction pairing per utterance |
| TurnBench (arXiv 2608.25218) | end-of-turn / interruption events, 154 dyads, ~30 h | timing only — no affective response |
| BAEmpEval (2026) | 5,436 dialogue pairs judging empathetic response quality | judges responses; does not supply per-person reaction targets |

So the moat is **not** reaction data in the abstract — it is **per-person,
real-stakes, prosody-and-timing-measured, counterfactually-explored** reaction
data. Every public corpus above is at least one of: scripted, text-labelled,
restricted to backchannel timing, or single-shot rather than per-person over
time. What we would be building is the *calibration* layer, and that is narrower
and more defensible than "we will collect the only corpus" — it also means the
first six months are about one person's data, not thousands of strangers'.

**MEASURED REFUTATION (2026-12-12) — mechanism 2 is DROPPED until reactions are captured deliberately.**
The reaction logger was built and run against every real render this lane has produced: **79 turns logged, 1 with a
listener reaction (1.3 %)**. The single reaction exists because a listener answered on the intercom channel; the other
78 renders were played with nothing on this stack listening back. By this document's own refute clause ("if reaction
signals cannot be captured for most turns, the corpus premise fails and mechanism 2 must be dropped rather than
deferred"), mechanism 2 is dropped, not postponed. The replacement is a supply decision, not a model: reactions must
either be attached by whoever plays a clip, or captured during a real conversation by the PipeWire path that already
works. Until one of those exists, no amount of logging produces the corpus this mechanism needs.

**What makes it hard beyond data:** the model must be *causally useful* — it has
to predict counterfactuals ("had I said it flatter, would that have landed
better?"), which requires traffic we do not naturally generate. Only deliberate
exploration (occasionally choosing a non-greedy variant and recording the
outcome) produces that, and exploration has a real cost: sometimes a worse
answer to a real person.

**Refuting measurement:** held-out conversations — does the listener model's
predicted reaction correlate with the observed reaction at r > 0.35 with a
rank-consistent sign, and does delivery selected by the model beat delivery
selected by our current rules on blind human preference? Below that, the model
is a horoscope with a tensor shape. Two public baselines must be beaten before
that claim is even interesting: OMG-Empathy's temporal LSTM (arXiv 1812.04891)
and BAEmpEval's empathetic-judgment scores, which is where a "we built a
listener model" result would otherwise be re-deriving 2018 work on nicer audio.

### 3. Per-person affect calibration

The same sentence to two people should be delivered differently, because people
differ in what reads as warmth versus condescension. Learn a small private
manifold per speaker (their prosody mirroring, laughter timing, tolerance for
directness, what they do after bad news) from their own reactions, stored in
`$memory` with provenance, and use it to shift the appraisal.

**Why not now:** this is per-person overfitting done on purpose — it needs
volume per person we do not have yet, plus a privacy boundary sharper than
"it's in memory". And it must be inspectable: a person should be able to see and
correct their own affective profile. That interface does not exist.

**Refuting measurement:** two speakers, same scenario, calibrated deliveries
versus rule-based — a blind listen by each speaker picks their own calibrated
version at above chance, and neither reports it as "wrong about me".

### 4. Emotional memory that carries its own timbre

Today a memory is text, and `mood` re-derives feeling from it with lexicons.
The advanced version: a memory carries the *voice* of the moment it was formed —
a prosody fingerprint (pitch contour, pace, energy envelope) stored with it. When
the persona recalls the moment, the delivery can inherit that fingerprint, so
recalling a hard conversation sounds like remembering, not like reciting.

**Why not now:** we have no per-memory audio contract, no fingerprint schema, and
no evidence that inheriting a fingerprint reads as memory rather than as
inconsistent delivery. The failure mode is severe: it could sound like the voice
is broken rather than moved.

**Refuting measurement:** 20 memory-bearing lines, fingerprint-inherited versus
appraisal-only, blind-judged for "sounds like someone remembering". If it does not
win clearly, the idea is wrong, not prematurely early.

---

## The composed capability (the thing that would be new)

> An agent that starts answering before you finish, chooses *how* to say it by
> simulating how you will take it, calibrates that simulation per person, and
> delivers memories in the timbre they were formed in.

Every ingredient is individually plausible today. The composition is not, because
the loop closes on the *human's reaction*, and that signal is the one nobody has
collected at the needed granularity. That is why the honest estimate is 6-18
months: not model capability, but corpus, calibration and safety.

## What would have to be true

1. **A reaction corpus** — 10k+ real turns with measurable listener response,
   per person, real stakes, with the delivery that produced each response
   recorded. Public corpora cover the *generic* reaction case (see the table in
   mechanism 2) but not this, which is why the corpus is still work.
2. **A cheap branch predictor** — better than 60 % top-1 at a cost that does not
   invert the latency budget.
3. **An inspectable affect profile** — a person can read and correct what the
   system believes about them. Non-negotiable: an affective model that cannot be
   inspected is a manipulation surface.
4. **A safety gate on the optimizer** — choosing delivery by predicted effect is
   one step from optimizing the listener rather than serving them. The gate must
   be a written target function (serve the stated need), not a learned reward.

## The first legal step (do this in months, not weeks)

Not the model. **The corpus.** Log, for every conversation turn already flowing
through the stack: the utterance's delivery plan, the measured render, and the
listener's next-turn reaction signals (prosody, gap, lexical, topic-reopen).
Store it under the existing privacy rules. Nothing is predicted yet; we simply
start recording what the human actually did in response.

Six months of that corpus answers the only question that matters: *is there
learnable structure between how we said something and how they took it?* If the
answer is no, this whole document is wrong, and we will know cheaply.

If the answer is yes, the rest is engineering — and it is the only path I can see
to a local voice agent that is not merely fast and expressive, but *attuned*.

---

## Research anchors (verified 2026-12-12)

Every source below was checked against the live record on 2026-12-12, with the
one fact that changes something in this document. Anything unverified is marked
as such rather than cited.

| source | verified fact | what it changes here |
|---|---|---|
| Full-Duplex-Bench-v3, arXiv 2604.04847 (NTU; code+data public) | real human audio annotated for five disfluency categories, multi-step tool use; six duplex configs scored | gives us a public *disfluency* benchmark; our latency numbers are not comparable to a benchmark that scores tool use under disfluency until we run it |
| PersonaPlex, arXiv 2602.06053 (NVIDIA; code public) | duplex speech-to-speech with hybrid role+text prompts and voice conditioning | this is the seat our stack already sits in; the proposal must not pretend persona control is the novelty |
| NemotronLabs VoiceChat, arXiv 2609.21967 | open full-duplex speech-to-speech with tool calling | an open-weight competitor to the composition; "nobody has this" claims must be about *attunement*, not duplex+tools |
| TurnBench, arXiv 2608.25218 (Sesame; data public) | 154 dyadic conversations, ~30 h, 106 speakers, triple-annotated EOT/INT, scored as AUC | the turn-timing *data* problem is solved; mechanism 1 must be benchmarked against this, not against our own fixtures |
| DualTurn, arXiv 2603.08216 (Interspeech 2026) | turn-taking learned by generative pretraining on dual-channel audio, no silence timeouts, runs on CPU | the branch predictor has a published recipe; our 60 % top-1 gate is a *deployment* bar, not a research question |
| X-Talk, arXiv 2512.18706 | modular cascade (VAD/enhancement/ASR + LLM + TTS) argued to reach sub-second latency | refutes any claim that end-to-end duplex is required for responsiveness — our cascade is a defensible architecture, not a legacy compromise |
| MoshiRAG, arXiv 2604.12928 (Kyutai) | async retrieval; speaks coarse answer + filler *before* retrieval completes ("pre-RAG content") | speculative speech already ships; mechanism 1's novelty is branch selection on predicted dialogue, not speaking-before-knowing |
| OMG-Empathy (1812.04891), Ide & Kawahara (2205.11867), Ortega (2304.04472), Ruede (Switchboard), AliCHI (2212.05489), BAEmpEval (2026) | public utterance→listener-reaction and backchannel corpora exist, at 30-260 h scale | the moat claim in mechanism 2 was wrong and is rewritten above; the moat is per-person calibration, not reaction data |

Sweep method: web search over the named identifiers plus independent searches for
listener-reaction and backchannel corpora; each row's fact was read from the
paper page, the project page, or the repository listing. The `$ingest-youtube`
and `$dogpile` extensions named in the queue item were not run this round — no
talk was cited, so none is claimed.
