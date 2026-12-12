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
generation loop; streaming TTS chunking. Nothing combines it with *dialogue
branch selection*.

**Why not now:** each candidate costs a render and a slot in the voice
conditioning cache (currently 8 entries, 4 voices). Three branches × several
personas evicts the cache we depend on for latency. Needs a cached-branch store
keyed on predicted-intent, plus a cheap predictor good enough that the
probability mass on the chosen branch is high — otherwise we pay for branches we
discard, and the cost/latency tradeoff inverts.

**Refuting measurement:** on 200 real turns, does a 3-branch predictor put the
chosen branch in the top-1 more than 60 % of the time, and does that beat the
no-branch baseline on p95 time-to-first-audio? Below 60 %, branching is a tax.

### 2. A learned listener model (theory of mind, computationally)

Before choosing a delivery, simulate how *this* person will take it. Not "what
emotion should I convey" but "what will this sentence do to them, given what I
remember about them". The agent then picks the variant whose predicted effect
matches the intended effect (repair, de-escalate, celebrate, set a boundary).

**Why this is the real 6-18 month item:** there is no public dataset of
"utterance emotion → listener's measured reaction" at conversational granularity.
We would have to build it from our own conversations: reaction signals are
cheap and continuous (voice prosody of the reply, inter-turn gap, lexical
markers, whether the next turn re-opens the same topic, whether the human leaves).
That corpus is the moat, and it takes months of real use to reach a size where a
small model beats a hand-written policy.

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
is a horoscope with a tensor shape.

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

1. **A reaction corpus** — 10k+ real turns with measurable listener response.
   Without it, mechanism 2 does not exist and the composition collapses.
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
