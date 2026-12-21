# Persona journal + memory curation — architecture

## Purpose

Two scripts in `scripts/` that give the audible personas (alex, jordan) a connected
memory graph and a way to maintain it:

- `persona_journal_nightly.py` — the nightly journal. Recalls real work context from
  `$memory`, has `hemmingway/hemmingway-1.5` write a first-person journal entry and
  `deepseek/deepseek-flash` pick which recalled memories the entry reflects on, then
  writes ONE `persona_memory` document (`record_type=journal_entry`) and
  `persona_memory_edges` docs (`recalls`) linking it into the graph.
- `persona_memory_curate.py` — the curation interface. List / show (with the ToM
  edges and their neighbours) / edit / retract / restore / history / mood, all
  through memory daemon HTTP endpoints. Retraction is reversible and audited; the
  CLI never hard-deletes.

The selection design follows the persona-dream journal R&D (intensity scoring,
seeded dream jitter, per-mode source-role bias, tension left standing, source-bound
named facts) and is implemented locally, so the nightly job has no runtime dependency
on the persona-dream repo.

Plus the mood loop that closes the circuit:

- `persona_mood_events.py` — producers that turn a persona's real friction into
  `emotional_event` rows (`thrash` from ops-magpie's thrash log, `unanswered_ask` from
  pending intercom asks, plus explicit `emit`/`resolve`). Cron every minute.
- `persona_memory.mood()` / `mood_delivery()` — `/persona/mood` label → chatterbox-speak
  `tone` + `intensity`, applied in `audible_exchange.py` as the voice's floor.

## Mood → voice

```mermaid
flowchart LR
  T[thrash-events.jsonl] --> P[persona_mood_events.run]
  A[pending-asks/*.json] --> P
  P --> E[POST /store emotional_event]
  E --> M[POST /persona/mood]
  M --> D[persona_memory.mood_delivery]
  D --> F[delivery_for: mood floor, delivery:* tags override]
  F --> R[render_line -> chatterbox-speak speak --tone --intensity]
```

Mapping (label → tone/intensity, all tone names exist in chatterbox-speak `TONE_AXES`):
`depressed → serious_low_energy/low`, `irritable → firm_boundary/medium`,
`anxious → careful_concerned/medium`, `pensive → calm_precise/low`,
`content → neutral_warm/medium`, `happy|elated → relieved/medium`. `neutral` (or an
unknown label) emits no override.

Measured on jordan, same line, base-affect route (librosa pyin, 2026-12-21):

| delivery | duration | f0 median | rms |
|---|---|---|---|
| none (neutral) | 4.44 s | 171.7 Hz | 0.048 |
| tone serious_low_energy, intensity low | 5.88 s | 188.3 Hz | 0.082 |
| tone grief_safe, intensity low | 5.85 s | 186.7 Hz | 0.077 |
| tone calm_precise, intensity low | 5.38 s | 189.4 Hz | 0.082 |

The delivery knob changes duration by +21–32% and f0 by +15–18 Hz on this voice. It is a
real acoustic change, not a blind-eared "sounds sad" claim: no listener test was run.

## Memory lifecycle: retract → restore

Retirement is a reversible state on the record, not a delete. Memory stamps the
record, removes its incident graph edges and appends an immutable audit row that
carries those edges; `restore` clears the stamps and replays only edges whose other
endpoint is still live.

```mermaid
flowchart LR
  C[persona_memory_curate retract] --> W[POST /persona-memory/retract]
  W --> S[stamp retracted_at / retraction_actor / retraction_reason / retraction_id]
  W --> E[delete incident persona_memory_edges]
  W --> A[insert persona_memory_lifecycle row + edge_snapshots]
  A --> RB1[read-back: lifecycle row, default /list hides the record]
  C2[persona_memory_curate restore] --> W2[POST /persona-memory/restore]
  W2 --> U[clear the four stamps]
  W2 --> R2[re-insert audited edges whose other endpoint is live]
  W2 --> A2[insert fresh lifecycle row, operation=restore]
  A2 --> RB2[read-back: record visible again, stamps null]
  RB1 -. mismatch .-> F[RuntimeError, exit 2]
  RB2 -. mismatch .-> F
```

Observed contract (service sha `910ebfb8`, :8601):

| item | value |
|---|---|
| request | `POST /persona-memory/{retract,restore}` body `{key, actor, reason}` (extra=forbid; blank actor/reason → 422) |
| success | `{ok, operation, committed, already_retracted\|already_active, target_ref, retraction_id, audit_ref, edge_refs_changed, retracted}` |
| typed refusals | 404 `persona_memory_not_found`; 409 `lifecycle_audit_missing`, `retraction_changed_retry`, `edge_key_reused`, `edge_collection_unavailable`, `audited_edge_not_incident_to_target`; 503 `lifecycle_storage_unavailable` |
| record stamps | `retracted_at`, `retraction_reason`, `retraction_actor`, `retraction_id` |
| audit collection | `persona_memory_lifecycle`, schema `memory.persona_memory_lifecycle.v1`, keyed by `target_ref`, carrying `operation`, `reason`, `actor`, `occurred_at`, `retraction_id`, `edge_refs`, `edge_snapshots`, `endpoint_collections`, `skipped_edge_refs` |
| visibility | `/list`, `/recall`, `by-keys` and `/persona/mood` exclude retracted rows; `/list` exposes them only with `include_retracted: true` |

The CLI does not trust the endpoint's own success: `_lifecycle_call` selects the audit
row by `audit_ref`, checks actor/reason/operation and retraction id against it, then
re-reads both the default and `include_retracted` views. It raises unless all reads
agree. `edit` refuses locally while `retracted_at` is set (Memory also refuses `/upsert`
with 422). `history <key>` reads the append-only lifecycle rows; normal `show` remains
usable without the lifecycle collection.

## Runtime flow

```mermaid
flowchart TD
  S[pi-scheduler cron 0 6 * * *] --> M[main]
  M --> J1[journal_one alex]
  M --> J2[journal_one jordan]
  J1 --> R[recall_sources POST /recall]
  R --> SEL[select_ingredients]
  SEL --> WS[write_story -> _ask hemmingway/hemmingway-1.5]
  WS --> BG[build_graph -> _ask deepseek/deepseek-flash]
  BG --> DOC[journal_document strict journal_entry]
  DOC --> DRAFT[write journal_draft.json + dream_journal.md]
  DRAFT --> P[persist_journal]
  P --> ST[POST /store persona_memory]
  ST --> ED[persona_graph.link_nodes -> persona_memory_edges recalls]
  ED --> RB[persona_graph._by_keys read-back]
  BG -. schema/unknown-id error .-> F[failed, no write]
  ST -. HTTP 422 .-> X[receipt error recorded, draft kept, exit 1]
  WS -. balance/rate limit .-> C[CreditsExhausted, stop, exit 3, no fallback]
```

## Walkthrough (file:line | symbol | what it does)

| Location | Symbol | What it does |
|---|---|---|
| `scripts/persona_journal_nightly.py:100` | `JournalStory` (Pydantic, extra=forbid) | strict schema for the story model answer; <60 words or empty field = failed run |
| `scripts/persona_journal_nightly.py:141` | `TomGraph` / `ChosenSource` | strict schema for the graph model answer; 1–6 chosen memory ids |
| `scripts/persona_journal_nightly.py:163` | `recall_sources` | `/recall` over the 10 journal collections, keeps each row's `collection/_key` so edges point at real memories |
| `scripts/persona_journal_nightly.py:187` | `select_ingredients` | 0.72·intensity + 0.28·sha256-seeded jitter, +0.35 role bias for focused modes, limit 8 |
| `scripts/persona_journal_nightly.py:210` | `_ask` | ops-magpie front door; `failure_code: balance` / `insufficient_quota` / `rate_limited` → `CreditsExhausted` (no fallback, no retry) |
| `scripts/persona_journal_nightly.py:224` | `write_story` | Hemingway prompt over the selected memories; strict JSON → `JournalStory` |
| `scripts/persona_journal_nightly.py:245` | `build_graph` | DeepSeek picks 1–4 offered ids + emotion; any id not offered raises |
| `scripts/persona_journal_nightly.py:271` | `journal_document` | the exact strict `journal_entry` field set Memory specified (14 keys) |
| `scripts/persona_journal_nightly.py:293` | `persist_journal` | `/store` → `link_nodes(... "recalls" ...)` → `_by_keys` read-back of `story_text` + `record_type` |
| `scripts/persona_journal_nightly.py:343` | `journal_one` | per-persona orchestration; draft/receipt written before the memory write |
| `scripts/persona_journal_nightly.py:395` | `main` | commas personas, exit 3 when credits exhausted, 1 on failure, 0 on success |
| `scripts/persona_graph.py:32` | `RELATIONSHIPS` | added the 7 agreed edge names (`involves_persona`, `about_project`, `resolves`, `observed`, `recalls`, `mentions_persona`, `mentions_media`) |
| `scripts/persona_memory_curate.py:167` | `list_memories` | `/list` with filters; refuses an unbounded scan; `--include-retracted` is the audit view |
| `scripts/persona_memory_curate.py:189` | `_document_by_key` | single-key read; asserts at most one row, and no row at all when `include_retracted` is false for a retracted record |
| `scripts/persona_memory_curate.py:205` | `lifecycle_for` | `persona_memory_lifecycle` rows for `persona_memory/<key>`, schema-validated and sorted by `occurred_at` |
| `scripts/persona_memory_curate.py:218` | `edges_of` | outgoing (`_from`) and incoming (`_to`) edges from `persona_memory_edges` |
| `scripts/persona_memory_curate.py:230` | `show_memory` | doc + edges + `/recall/by-keys` neighbours; optional `--include-retracted` displays the stamps |
| `scripts/persona_memory_curate.py:254` | `edit_memory` | read-modify-write through `/upsert`; refuses a retracted record locally; `persona_profile` needs `--as-human`; strips non-store fields |
| `scripts/persona_memory_curate.py:290` | `_lifecycle_call` | POST + independent read-back; matches the exact audit_ref and actor/reason, then checks default and `include_retracted` reads |
| `scripts/persona_memory_curate.py:347` | `retract_memory` / `restore_memory` | the two lifecycle operations; no hard-delete fallback exists |
| `scripts/persona_memory_curate.py:205` | `lifecycle_for` | explicit `history <key>` audit read; schema-validates and orders rows |
| `scripts/persona_memory_curate.py:368` | `mood_for` | validates `/persona/mood` through `persona_memory.MoodState` and surfaces non-200 details |
| `scripts/persona_memory.py` | `mood` / `MoodState` / `MoodDriver` | Pydantic-validated `POST /persona/mood` (`memory.persona_mood.v1`); raises on non-200 or schema mismatch |
| `scripts/persona_memory.py` | `mood_delivery` / `MOOD_DELIVERY` | mood label → `tone` + `intensity` from chatterbox-speak's calibrated palette; neutral/unknown → `{}` |
| `scripts/persona_memory.py` | `delivery_for(persona, memories, mood_state=None)` | mood is the floor; first `delivery:*` memory tag per key overrides it |
| `scripts/audible_exchange.py` | turn loop | fetches `pm.mood(target)` each turn; a failure prints `WARN ... persona mood unavailable` and is recorded in the receipt, never treated as neutral; `mood` + `delivery` stored in `receipt_turns` |
| `scripts/persona_memory_curate.py:355` | `mood_for` | `/persona/mood`; non-200 reported with Memory's own reason string |
| `scripts/persona_journal_nightly.py:316` | `persist_draft` | persists an already-paid `journal_draft.json` without calling any model again (used to replay after the daemon allow landed) |
| `scripts/persona_mood_events.py:68` | `ThrashRecord` / `PendingAsk` / `EmotionalEvent` | strict Pydantic shapes for the two local sources and the exact `emotional_event` document |
| `scripts/persona_mood_events.py:121` | `_persona_for_session` / `_persona_for_name` | attribution ONLY on exact persona name or known persona session id; no guessing |
| `scripts/persona_mood_events.py:167` | `thrash_events` | reads `~/.local/state/ops-magpie/thrash-events.jsonl`, windowed, persona-attributed, `source_ref = thrash-event:<ts>:<session>` |
| `scripts/persona_mood_events.py:194` | `pending_ask_events` | reads `~/.pi/agent/intercom/pending-asks/*.json`; emits for the asking persona once `now >= createdAt + ASK_TIMEOUT_S` |
| `scripts/persona_mood_events.py:271` | `emit` | explicit single event (disagreement / resolution / teammate_help / unmet_expectation), dedupe by `source_ref` |
| `scripts/persona_mood_events.py:317` | `resolve` | resolution event + `resolves` edge later → earlier (cuts the earlier driver's mood weight to 0) |

## What changed and why

- Added `scripts/persona_journal_nightly.py`, `scripts/persona_memory_curate.py`.
- `scripts/persona_graph.py`: `RELATIONSHIPS` grew from 8 to 15 names so the agreed
  edge vocabulary passes `link_nodes` validation.

## Verification (actual results, 2026-12-21)

Memory deployed sha `ec0ef6fb2fd1bea878702ed428670d3f597afd7e` at ~15:01Z with
`/persona/mood`, strict `journal_entry` + `emotional_event`, the human-only baseline
rule and the `/list` persona_id bound. After that sha landed:

- Scheduler job registered and confirmed by the daemon:
  `~/.agents/skills/scheduler/run.sh register --name chatterbox-persona-journal-nightly --cron "0 6 * * *" ... --json`
  → `"daemon_scheduled": true`.
- **Journals live**: `--from-draft` persisted both paid drafts without new model spend:
  `alex-pentester-spyke-journal-alex` (4 `recalls` edges) and
  `jordan-compliance-spyke-journal-jordan` (3 `recalls` edges), `record_type=journal_entry`,
  `entry_date=2026-12-21`. `show` lists the outgoing `recalls` edges; `/recall` with
  `persona_id` returns the journal as the top item.
- **Mood live**: `/persona/mood` alex → baseline neutral before events. `emit` a
  `disagreement` event → valence -0.30, mood `pensive`, driver weight 1.0; `resolve`
  (resolution event + `resolves` edge) → the disagreement driver weight 0.0, `resolved=true`,
  mood `content`. (Probe events 38332139607 + 38332157890 flagged to Memory for removal.)
- **Producers**: `run --dry-run` found 0 persona-attributed thrash records in the last 24 h
  and 0 pending persona asks; no unattributed session is guessed.
- **Curation CLI live**: `list --persona alex` (5 of 16 rows), `list --record-type`,
  `show` (document + edges), `edit` round-trip via `/upsert` (updated 1; a no-op edit left
  `text`/`claim`/`retrieval_text`/`tags` unchanged after the round-1 fix).
- **`retract` pre-lifecycle**: `POST /retract` on `persona_memory` → 422 `literal_error` for
  `collection` (the live endpoint accepts `sparta_controls` only). Superseded by the
  keyed `/persona-memory/retract|restore` surface below.
- **Lifecycle CLI live end-to-end (2026-12-21)**: synthetic pair/edge through the real :8601
  daemon and `persona_memory_curate.py`; `retract` committed with audit_ref, repeat retract was
  idempotent, default `show` hid the event, `--include-retracted` returned its stamps, the
  incident edge disappeared, its mood driver disappeared, and `/upsert` returned 422. The
  same CLI then restored it; default `show` found it again, the edge and mood driver returned,
  and `history` read ordered `retract`, `restore` rows. Live summary receipt:
  `/tmp/chatterbox-persona-lifecycle-e2e.json` (synthetic IDs and source refs are kept in a
  separate `/tmp` cleanup-key file, not in this report).
- **Review round 1 (deepseek)**: 3 DEFECTs found and fixed — `journal_document` title used
  `run_dir.name` (NameError), `edit_memory` nulled fields on absent options, edge/neighbour
  reads swallowed non-200. Round 2 found a `run()`/`main()` exit-code DEFECT (refused stores
  exited 0); fixed and round 3 passed. Landed as `18fed8a`.
- **Mood → voice landed** as `d0a34f2` (reviewed: `.review/persona_mood_voice_receipt.json`).
  Live: `pm.mood("alex")` → `memory.persona_mood.v1 neutral 0.0 0.0 drivers 0` → delivery `{}`;
  schema guard rejects a wrong `schema` and a driver without `weight`.
- **Mood-event cron**: `chatterbox-persona-mood-events` registered, interval 1m, daemon
  `/scheduled` lists it (the pending-ask window is < the broker's 600 s expiry, so a daily
  cron could not see an unanswered ask).
- The Memory-side restore `ValidationError` on Arango `_id`/`_rev` was reported and fixed by
  the Memory lane; the live Chatterbox CLI read-back above passed on the corrected service.
- `mood --persona alex` before the sha: HTTP 404 (documented as the expected pre-deploy state).

## Risks / open

- `unmet_expectation` is not produced: it requires `occasion_ref` + `expected_from[]` from a
  persona profile, and no `persona_profile` collection exists on :8601. `disagreement`,
  `resolution`, `teammate_help` are emitted explicitly (`emit`/`resolve`), not inferred.
- The legacy keys `…-journal-alex` / `…-journal-jordan` (from the first draft run, before
  `entry_date` became the key suffix) remain; cleanup is still separate from this lifecycle
  verification. New runs key as `{persona_id}-journal-{entry_date}`.
- The nightly cron uses `--allow-metered`; when the prepaid balance is gone the run
  exits 3 and does not retry or fall back.
- `/persona/mood` label thresholds are Memory's; this repo only displays the returned label
  and drivers and maps the label to delivery knobs.
- The mood → voice mapping was measured for acoustic change, not for perceived emotion; a
  blind listener test has not been run.
