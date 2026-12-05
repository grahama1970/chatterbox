# Goal: DUPLEX-TIMING-V1 (immutable goal, r1)

Owner: Graham. Seat: chatterbox session 01a1e9b5. Created 2026-12-05 on the owner's instruction
("we should create a goal and benchmarks now"). Source: NEXT.md items 331 (Haru-4B evaluation, closed) and 332.

## Target state

The Embry voice agent (stock Chatterbox Turbo on :8018 + the chatterbox-speak skill) converses with live
timing while keeping its existing turn-based design (persona LLM decides what to say; Chatterbox renders it):

1. **Fast first audio.** When Embry starts a turn, the first sound reaches the listener within the bar in
   BENCHMARKS.md G-B, by rendering and flushing sentence by sentence instead of a whole line.
2. **Barge-in.** When Graham speaks over Embry, her audio stops within the bar in G-A. Today the server only
   sets a flag (`/playback/{turn_id}/stop`, server.py `mark_turn_control`) and nothing listens.
3. **Backchannels.** While another speaker talks, an "mm-hmm" can be placed in that speaker's pauses and
   judged natural by ear (G-C). Placement already passed 3/3 on 2026-12-02.

Each gate is verified by the measurement named in BENCHMARKS.md and recorded as a receipt (file path + numbers).

## Scope

- In scope: code in this repo (`src/chatterbox/agent/`), the agent-skills `chatterbox-speak` skill, a minimal
  listening player used to measure G-A, and the measurement scripts under `scripts/`.
- Owner decisions reserved: changing a gate, adding a stage, spending (GPU pods), and who owns the production
  player (by contract `embry-voice-control`, which currently has no live session).

## Non-goals (do not start without a goal amendment)

- Replacing the voice agent with Haru-4B or any full-duplex speech model. Item 331 closed 2026-12-04: Haru
  "sounds more irritated" than our Embry (owner's ear) and cannot do 3+ speakers or deliberate delivery. It is a
  source of timing ideas only.
- Emotional IndexTTS reference clips for embry/jordan.
- Multi-speaker diarization, memory-to-turn receipts, or any item other than 332 in NEXT.md.

## Done means

All three gates in BENCHMARKS.md read MET with receipts, the owner has listened, and the result is landed.
Then STOP: no new stages, components or experiments without an explicit goal amendment (operator 2026-10-10).
