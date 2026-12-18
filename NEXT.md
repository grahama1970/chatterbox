456. [x] 10+ TURN COGENT EMOTIONAL ARC CONVERSATION BETWEEN ALEX AND JORDAN
   GOAL (Graham 2026-12-14): a 10+ turn conversation that can hold an emotional arc and stays cogent between alex
   and jordan (not one-voice, not repetitive, tags + persona memories + recall edges carrying the feeling and facts).
   LIVE 2026-12-14 (/tmp/p456_arc.out, rc 0): 12 turns, jordan<->alex every turn (12 written handovers, 2 used the
   reply-text fallback when ASR heard only 'Hey Alex'); 12/12 reply renders tags_interpreted=True ([chuckle],
   [sigh], [laugh]); 10 persona recall turns, 3 new MEMORY stories stored on demand; the exchange caught its own ASR
   garble ('purr' heard as 'bat') and recovered. POST-CONVERSATION ANALYSIS: the arc surfaced facts that were NOT in
   memory - the car (Jordan's dark green Subaru Outback, Jordan driving), the drive home (Miso out of the carrier,
   purring in Jordan's lap), and the night weather (cold ~2C, wind gusting from the river, no rain, damp streets).
   Created as script memories with senses: car 37519085239, drive home 37519085241, weather 37519085243, linked by
   edges to the vet script 37519021716 and each other (5 edges); sound memory from $ops-elevenlabs (sfx, mp3,
   81 KB) stored as persona_memory_media/alex-sound-vet-night-wind, linked sounds_like to weather + vet script.
   Recall latency measured: /recall only 264-297 ms, recall_with_edges 596 ms for 4 memories + 34 edges.

459. [x] CONVERSATION-END ANALYZE -> NODE GRAPH PASS (every session leaves memories to relate)
   REQUIREMENT (Graham 2026-12-14): every conversation session is an evolving node graph; when a conversation ends
   it must be analyzed and node-graphed so new facts the speakers raised (car, weather, who did what) become persona
   memories linked into the graph. DONE 2026-12-14: scripts/conversation_graph.py (new) + tests/test_conversation_graph.py.
   - extract_new_facts: model (DeepSeek via Magpie, injectable) gets existing recalled memories + the transcript and
     returns JSON {"facts":[...]} (persona/title/setting/elements with interaction+senses/outcome/emotion/
     shared_experience/related_agents/links_to/relationship); validated fail-closed.
   - graph_conversation: recalls existing memories per persona, stores each new fact as a script memory via
     persona_graph.store_memory_script, links it to matched existing memories (by record id/title; else the top
     recalled memory) as a ToM edge via persona_graph.link_nodes.
   - wired at the end of audible_exchange.main(): after a finished arc the turns go through graph_conversation; a
     failed analysis prints FAIL and returns 2 (fail closed). CLI: conversation_graph.py analyze --session-id/--turns-json.
   LIVE 2026-12-14: on the 12-turn 456 transcript -> facts 0 (car/drive/weather were already in memory: no duplicate
   creation); on a 2-turn transcript raising a new fact (the neighbour's dog Biscuit stole the newspaper) -> created
   'Biscuit steals the newspaper' memory 37519092106 and linked an edge to an existing persona memory. 92 tests passed.

460. [x] CHARACTER VISUAL IDENTITY + IMAGES (alex, jordan, sparta, miso, the car, ...)
   REQUIREMENT (Graham 2026-12-14): decide in detail what each character/object looks like and generate pictures via
   the relevant image model (like gpt-image), the way embry and horus have detailed visual identities (see
   $persona-dream .ask). Link the images as image media nodes (persona_memory_media, media_kind image) to the
   persona memories. DONE 2026-12-14: detailed visual identities written as script memories and rendered with Fal.ai
   (flux) via $create-image, saved in assets/characters/{alex,jordan,sparta,miso,car}.jpg (768x768).
   - alex: 33, lean, dark brown hair, stubble, hazel-green eyes, thin black rectangular glasses, scar through left
     eyebrow, charcoal quarter-zip, olive utility jacket -> memory 37519097051 + image persona_memory_media/
     alex-image-alex-image (depicts edge).
   - jordan: 31, 5'6", warm brown skin, black hair in low bun, dark brown eyes, round gold glasses, cream cable-knit
     under navy wool coat -> memory 37519097321 + image persona_memory_media/jordan-image-jordan-image (depicts edge).
   - miso: small slender short-haired grey cat, white chin/chest, amber-green eyes, ear notch, bandaged front right
     paw -> memory 37519097839 (owner alex) + image persona_memory_media/alex-image-miso-image.
   - car: dark green 2016 Subaru Outback wagon, frost on windshield, winter night -> memory 37519097853 (owner
     jordan) + image persona_memory_media/jordan-image-car-image.
   - sparta: late 30s, medium-brown skin, cropped black curls with silver streak, silver studs, charcoal blazer over
     slate turtleneck, shield pin -> image assets/characters/sparta.jpg and assets/characters/sparta.md. Memory store
     rejected persona_id "sparta" (HTTP 422) so its script memory + image media node land with item 457 (register
     sparta persona id).
   LIVE READ-BACK: /recall persona_memory_media returns image items [Alex image, Jordan image, car image, miso image];
   persona recall returns each identity script with its depicts edge. 27 tests passed after revert of the temporary
   sparta persona id.

457. [x] REGISTER SPARTA AS THE THIRD AUDIBLE AGENT + CYBERSECURITY SCENARIO -> EVIDENCE CASE DRAFT + QRA CANDIDATES
   (canonical QRA creation/blessing is split to 461: blocked on Spyke + Graham).
   GOAL (Graham 2026-12-14): add sparta to the voice registry (enroll voice + wake word 'hey sparta') so alex,
   jordan and sparta can hold a cybersecurity-related conversation with a friendly emotional arc that does NOT
   change the answer. Collaborate with the spyke and sparta Pi sessions on a cybersecurity scenario previously
   created by WebGPT-Pro that eventually leads to a complete evidence case and QRAs added to the sparta corpora,
   blessed by spyke and WebGPT-Pro.
   DONE 2026-12-14 (registration + live 3-agent run):
   - voice: bound sparta to the January LaVoy audiobook narrator clip (voices/january_lavoy.wav) in
     voice_registry.AGENTS (wake ['sparta'], voice_ref), audible_exchange.VOICE_OF and chatterbox-speak
     speak_core.VOICES ('sparta': /work/voices/january_lavoy.wav). Re-enrolled the registry: agents alex, jordan,
     sparta; wake_match('hey sparta, ...')=sparta; sparta ref cosine vs others alex .574 / jordan .688; live render
     via chatterbox-speak --voice sparta succeeded (10.84 s, chatterbox_turbo, tags_interpreted=True).
   - persona: /mnt/storage12tb/spyke-personas/persona-fill-sparta-v1.json ([SIMULATED] Sparta, calm evidence librarian,
     voice January LaVoy, wake 'hey sparta', visual_identity sparta.md). Memory persona id 'sparta' added to the memory
     persona_registry (deployed config /mnt/storage12tb/memory-deploy/9dadc896.../config/persona_registry.json, 66 ids,
     reloaded); PERSONA_ID now maps sparta->sparta in persona_memory/persona_graph. Visual identity memory
     37519107669 + image media node persona_memory_media/sparta-image-sparta-image + depicts edge stored.
   - live 3-agent arc (/tmp/p457_arc.out, rc 0): 6 turns alex<->sparta on PAM-01/AC-6(2), sparta diarized at 0.732
     and 0.688 (margins .109/.149, expected sparta), 6/6 renders, post-conversation graph: 1 new memory + 1 edge.
     Answer unchanged by emotion: the finding stayed "least privilege either way; AC-6(2) waits on the plan's
     assignment and the job's actual role".
   - pause bug fixed: [pause]/[pause:NNNms] rendered literally as the word "pause"; render_line now turns pause
     tokens into " ... " (ellipsis) before rendering.
   - receipt (sparta 2026-12-14): the 11:43 arc had only the transcript log; audible_exchange.py now writes
     <run_dir>/receipt.json (audible.conversation_receipt.v1) with per-turn sender, observed speaker, diarization
     score/margin, incoming, utterance, heard transcript, and run-level --scenario-id / --evidence-case /
     --evidence-rev / --spyke-thread so inline source citations keep their identity. 61 tests passed. Spyke asked
     for the exact thread/message id and PAM-01 revision to bind.
   - delivery gate (sparta/spyke 2026-12-14, strict): check_delivery_claim refuses any sparta delivery confirmation
     unless a trusted CURRENT inline-display observation (schema spyke.display_observation.v2, kind inline_display,
     citations_visible + citation_keys, case_visible, observed_at <= 900 s) matches independently expected
     message_id/engagement_id/thread_id/evidence_rev/case_sha256/snapshot_manifest_digest bound on the run
     (--expected-message-id --expected-case-sha256 --expected-snapshot-digest --spyke-engagement-id
     --spyke-thread-id). v1 boolean proof is refused; missing/stale/mismatch fails closed before render/play.
     Spyke has produced no observation -> confirmation unavailable. Negative tests in test_audible_exchange.py.
   - receipt fields (spyke-persona 2026-12-14): evidence_case_path + evidence_case_sha256 (pinned bytes),
     spyke_engagement_id/thread_id/seq/exchange_id (null when no row), per-turn evidence_ref + claim_label, turn ids
     and digests only (sparta rule: no utterance/heard text). Fresh 2-turn PAM-01.rev3 arc receipt
     /tmp/audible-1797267035/receipt.json: case sha256 9161044bc68e4db4ab5a4025eb8e95b3498c412daa37b143155ff98d766c3590,
     spyke_thread null, rc 0. No prior arc retroactively bound.
   - attribution caveat (spyke-persona 2026-12-14 on /tmp/audible-1797267035/receipt.json): turn 1 sparta had
     observed_speaker null (0.526, margin .053) -> expected-only, not diarized; turn 2 alex observed (0.751/.225);
     claim_label null both. Receipt turns now carry attribution = observed | observed_mismatch | expected_only so a
     null observed_speaker can never read as a confirmed diarized utterance.
   - evidence case draft (2026-12-14): receipts/p457-pam01-evidence-case-draft.md (sha256 45af02af8f8dc8c7...)
     for Sparta/Spyke review: 4 claims with evidence + limits pinned to PAM-01.rev3.md
     (9161044b...3590) and pam-snapshot.rev1.json (sc_ab3496b5cc5841734b1244a6e00c9eb0, manifest
     0e045ce5...14af3f0), audible arc receipts digest-only, turn-1 sparta attribution expected-only. Sent to both.
     NOT a compliance verdict or canonical QRA.
   - evidence-case rev2 (sparta review seq 119): receipts/p457-pam01-evidence-case-draft.rev2.md (sha256 caa44e96...),
     original 45af02af kept; A adds "or security-relevant information", B adds item 3 (nonsecurity task), D rewritten
     factually (separate runs, no unchanged-meaning claim, text-bearing record private). Added DOI, local 5.2.0
     locator, verifier path. Draft QRA candidates: receipts/p457-pam01-qra-candidates.rev1.json (3 candidates,
     candidate_unblessed_not_canonical, signed_by null) sent to spyke + sparta.
   - three-agent arc: jordan->sparta wake handover routed (run 1797267495) but sparta reply timed out at 240 s; alex
     <->sparta 6-turn arc rc 0; jordan<->alex 4-turn arc rc 0. Single 3-speaker arc not yet completed.
   SPLIT TO 461 (blocked): canonical QRA creation + Spyke/WebGPT-Pro blessing. Neither sparta nor spyke holds or can
   verify a WebGPT-Pro coauthored scenario (sparta: only the documented PAM-01 example; spyke: 16 synthetic briefs,
   none with sparta, none WebGPT-Pro). Spyke alone creates canonical QRAs after explicit human approval of the exact
   answer and displayed evidence; the blessing is Graham's; no spyke.display_observation.v2 observation exists.
   sparta review of draft (seq 119) and rev2 issued (caa44e96...). QRA candidates rev1 (619b2339...) await review.
   ask timeout on the jordan->sparta handover: pi-intercom allows one ask at a time and a busy session queues
   messages (search mxniv3ie74nv9k), so 240 s timed out; the wake handover routed sparta correctly.

461. DEFERRED (not a chatterbox checkbox item) — SPARTA CANONICAL QRAs + BLESSING (owned by the Sparta Pi session + Spyke + Graham; Sparta accepted the boundary seq 236: Sparta owns speech/evidence policy, Spyke retains canonical QRA creation, Graham signoff; chatterbox keeps only the transport and the unchanged check_sparta_speech adapter; round 5 held)
   OWNERSHIP (Graham 2026-12-14): the Sparta Pi session is in charge of Sparta — Sparta owns its speech/answer
   policy, evidence-case review rules, and canonical-QRA decisions; chatterbox is only the audible transport/adapter.
   No further sparta-rule authoring/iteration in chatterbox code on its own; sparta's existing gate in
   audible_exchange.py stays at its last tested state (46 tests passing) until sparta asks to replace it with a
   Sparta-owned spec/validator. 461 remains blocked on Graham's approval (receipts/p461-approval-request.md) and
   Spyke's thread row + spyke.display_observation.v2; round-5 review held on ops-magpie native image delivery.
   Follow-up of 457. Needs: Graham's explicit approval of the exact answer and displayed evidence; a Spyke thread row
   (engagement/thread/seq/exchange id) and a trusted current inline display observation (spyke.display_observation.v2)
   for the case + citations; then Spyke creates canonical QRAs in sparta_qra from the reviewed candidates
   (receipts/p457-pam01-qra-candidates.rev1.json) and binds the receipt. Also design item: separate the Pi session name
   from the persona/voice so a session (e.g. sparta, voice January LaVoy) can switch personas.
   - spyke seq 1048 review (review only): candidate 2 matches PAM-01.rev3.md:17; candidates 1 and 3 preserve limits
     at lines 5-11; asked for the full draft SHA-256. Issued receipts/p457-pam01-qra-candidates.rev2.json (rev1
     preserved) with full evidence_case_sha256 caa44e96... (filled) - still candidate_unblessed_not_canonical.
   - wake alias (2026-12-14): sparta wake = ["sparta", "january"]; "hey january" routes to sparta (voice ref
     january_lavoy.wav); "jan" deliberately not registered (short, ASR-prone); "hey sparta" stays the session call.
     Tests test_voice_registry.py::test_january_wake_alias_routes_to_sparta_but_jan_does_not; 36 passed in 2 suites.
   - gate loop test + persona separation (2026-12-14): tests/test_audible_exchange.py::
     test_delivery_confirmation_from_sparta_without_observation_fails_closed (sparta delivery claim with no
     spyke.display_observation.v2 -> rc=2, nothing rendered); audible_exchange --voice-map "sparta=january" lets a
     session use another voice without a code edit (parse_voice_map / voice_for). 38 passed in 2 suites.
   - 2026-12-14: WebGPT-Pro review requested via the surf session (01a07bbf): bounded read-only review of evidence-case
     rev2 (caa44e96...) + QRA candidates rev2; no posting/QRA/signoff. Awaiting direct reply.
   - WebGPT-Pro review (2026-12-14, via ops-magpie consult --model webgpt/webgpt-pro, receipt
     ~/.local/state/ops-magpie/receipts/ops-magpie-71e2b4c62d36.json, served_model webgpt/webgpt-pro): verdict
     BLESS-WITH-CORRECTIONS (editorial review only, not signoff/human approval). Claims A-C consistent; QRA 1/3
     sound with scope/identity clarifications (distinguish human operator, PAM role, target service identity; keep
     "in the cited passages"; attribute least-privilege to AC-6 guidance); QRA 2 sound as written; Claim D needs
     traceable support/label scores; provenance limits (Memory not tied to frozen snapshot, signed precedent lookup
     unavailable); scope display claim to "no display observation present in supplied evidence". No approval.
   - voice-side PAM-01 gate fix (sparta seq 129/131): DELIVERY_CONFIRM_RE now catches "evidence case is visible in
     this chat"; check_delivery_claim requires observation citation_keys == pam-expected.rev1.json citation_keys and
     record_hashes match each control hash (nonempty no longer enough); missing/stale/wrong-thread/wrong-revision/
     v1/unrelated-citation/wrong-record-hash/visible-chat-no-proof all WITHHOLD via scripts/display_gate_check.py
     (evidence run receipts/p461/obs_*.json + expected.json). Shared interface + evidence with Spyke and Sparta.
     tests/test_audible_exchange.py 28 passed (full five suites 65). No live posting/enrollment/scenario/backfill.
   - rev3 (2026-12-14): WebGPT-Pro corrections applied -> receipts/p457-pam01-evidence-case-draft.rev3.md
     (sha256 e01f1d8b...2eba30a) and receipts/p457-pam01-qra-candidates.rev3.json (sha256 91cdb80d..., rev2/rev1
     preserved). Sent to Spyke + Sparta. Still candidate_unblessed_not_canonical; awaiting review + Graham approval.
   - deterministic confirmation (sparta seq 129): audible_exchange.delivery_confirmation returns the canonical sentence
     only when check_delivery_claim passes, else None; test added; five suites 66 passed.
   - sparta seq 133 fixes (2026-12-14): snapshot_id compared in check_delivery_claim; loop wired to
     --expected-bindings (pam-expected.rev1.json: citation_keys, record_hashes, snapshot_id, case_sha256,
     snapshot_manifest_digest) + --expected-snapshot-id; positive loop test added, negative loop test still fails
     closed; 67 tests passed. rev4 evidence case 81634e6f... (line 16 provenance corrected) + QRA candidates rev4
     (note scoped to supplied display evidence) sent to Spyke + Sparta. Still awaiting Spyke observation + Graham.
   - spyke seq 1054: local transport interface src/spyke/pi_reply.py Request.ask/accept correlates engagement_id, thread_id,
     parent_seq, participant_id, session_id with broker sender, epoch, reply_to; transport evidence is never display
     evidence. Display v2 needs independent snapshot_id, manifest digest, case digest, five keys+hashes, message,
     engagement, thread, revision, visibility, freshness. Chatterbox gate matches; WITHHOLD kept; spyke issued no
     observation; no live action.
   - sparta seq 135 independent loop replay: real pam-expected.rev1.json + --evidence-rev rev3 -> valid rc0 rendered,
     wrong snapshot / wrong citation / missing hashes / stale each rc2 withheld. Companion heading fixed in rev5:
     receipts/p457-pam01-evidence-case-draft.rev5.md sha256 537e40cdc90237d8a2eebf0ca2027bc7f32ac1cfd5048efdf03f9cfb827bd7f4 (DRAFT rev4; companion to Sparta source PAM-01.rev3;
     rev4 81634e6f/rev3/rev2 preserved), candidates rev5 072ca56989fa5f451dde7f6027432b2924dbfa0fb637d1887b43d26a02979703 (answers unchanged, candidate_unblessed_not_canonical).
     PAM-01.rev3 (9161044b) stays distinct from companion revisions.
   - DESIGN REVIEW ITERATIONS (2026-12-14, WebGPT-Pro via ops-magpie consult, editorial only): round 1
     ops-magpie-90303fd53387 (receipts/p461/webgpt_pro_design_review_round1.answer.md): prepared rev3 fixture content/
     structure FAIL (record-index table instead of claim/source/limit; 0 details/aria-expanded -> no progressive
     disclosure; 0 of five record digests rendered; duplicated quotes; local relative links; 5.1.1 vs 5.2.0); companion
     rev5 WITH CORRECTIONS (heading says DRAFT rev4; answer-first; AC-6(5)/AC-2/AC-2(7) coverage; acronyms; provenance;
     result semantics); visual/host UNTESTED. Round 2 ops-magpie-3601797420ee
     (receipts/p461/webgpt_pro_design_review_round2.answer.md): findings stand on framed SSR controls (4 links, 1 Copy
     button, no details/summary/aria-expanded; ChatAtom.tsx:338 excludes this atom); no verified host binding
     (synthetic seq 19, offline parent 18, no companion, no display observation); companion eligible for content PASS
     after listed corrections; fixture needs captures/DOM. Sparta's own Magpie review ops-magpie-e146f61e3c89: 8/10
     info, 8/10 text, no visual score. Sparta source PAM-01.rev4.md + pam-snapshot.rev4.json are separate/unapproved;
     review stays on PAM-01.rev3 + companion rev5; no revision transfer.
   - round 3 full-artifact review completed via webgpt-pro seat :3435 (MAGPIE_GATEWAY=http://127.0.0.1:3435;
     :3431 was 503 tab_not_ready; :3435 served): ops-magpie-8bdd33de8ff4, receipts/p461/
     webgpt_pro_design_review_round3.answer.md (with line-numbered DESIGN.md + rev3 + rev5 + five-record map +
     verifiers). Verdict: companion rev5 WITH CORRECTIONS for content (answer-first wording supplied; AC-6(5)/AC-2/
     AC-2(7) passages incomplete as anchored; source rev3 'switch to' should be 'use' for AC-6(2); line-31 provenance and
     script description need source-level corrections); fixture content/structure FAIL on supplied inventory; hashing
     recipe validated (canonical compact UTF-8, sorted keys, array order preserved, omit _id/_key/_rev; catalog entry order
     preserved; frozen_at/trust_mode copied not authenticated); verifier checks one doc per key but not exactly five.
   - round 4 visual reviews completed one screenshot per turn via :3435 (seat gateway rejects multi-image/over-size
     bodies with HTTP 400 and accepts single images; contact sheet tripped secret-guard context false-positive on JPEG
     bytes, so 4 single-image consults): 900 ops-magpie-77e8e5911707, 390 ops-magpie-f119086e8953, 320
     ops-magpie-b5bcfe027390, zoom200 ops-magpie-8f07a277477d; answers saved receipts/p461/
     webgpt_pro_design_review_round4_{900,390,320,zoom200}.answer.md. Common findings: question + conditional finding do
     lead (not record-index-first); first view lacks source count + revision + author/timestamp/session metadata;
     finding/unknowns merge into dense prose; record index not claim/source/limit; no disclosure controls; duplicated
     quotes; body looks ~13-14 px vs 16 px min; small packed link targets; apply Lucide map + non-color status; P0 first-view
     summary + verification boundaries, P1 claim/source/limit + 5 disclosure levels + COTS, P2 visual consistency.
     Interaction/keyboard/screen-reader/live-host remain UNTESTED.
   - sparta seq 192 verified the 4 image hashes map to rev3 baseline viewports and all 5 response hashes match the
     saved answers (direct :3435, no Magpie route record); sparta confirmed the verifier does not require exactly five
     response documents; hold kept for round 5; Spyke coordination sent (01a2086c) so the round-5 review is not
     duplicated. No score/binding transfer from rev3 to rev4.
   - round 5 preparation (2026-12-14): Spyke seq 1103 says Chatterbox owns round 5 coordination; Spyke will not submit;
     keep Sparta hold; rev4 candidates in spyke/.proof/task-73/pam-rev4.2syx/{magpie-qid3,magpie-qid3-mobile} each have
     review.txt + 01-inline.png + 02-pane.png; confirm source/capture hashes with Sparta before any release. Sparta seq
     192/206: confirmed source hashes PAM-01.rev4.md f4cd0576...a351 and pam-snapshot.rev4.json faf47240...50eb, and all four
     PNG hashes matched Sparta qid3/surf captures; NO release, model hold remains; expanded images visibly include internal
     ctrl__ record keys -> sanitize in separate derivatives and rehash; keep both pairs in one review (A desktop inline
     900: A1 expanded / A2 collapsed; B phone artifact 390: B1 collapsed / B2 expanded); prompts must add separate visual
     design and information clarity scores /10 + unverified scope, no compliance/host inference. Prepared in
     receipts/p461/round5-rev4/: two expanded images redacted (A1 614b1d84...a40c, B2 6da2acc3...2a95; OCR 0 ctrl hits),
     A2 d0f3a7d5...0f93 and B1 5f16d2f5...1a3c unchanged originals (OCR 0 ctrl hits), four per-image prompts with scores,
     PACKET.json manifest. Status PREPARED_NOT_RELEASED; nothing sent to WebGPT-Pro; hold stays.
   - round 5 rev2 (sparta seq 195): visual check found A1 rev1 had orphaned wrapped suffixes 6(2)/6 below
     "Memory description" plus a trailing separator. Prepared A1 rev2 magpie-qid3__01-inline.rev2.png sha256
     8df9c534...20af28 (masks key + suffixes + separator; crop OCR clean); rev1 preserved as
     magpie-qid3__01-inline.rev1.png (614b1d84...), PACKET.rev1.json preserved, manifest updated in PACKET.rev2.json/
     PACKET.json (revision 2). B2/A2/B1 unchanged. Status PREPARED_NOT_RELEASED r2; sparta: no direct :3435, no model
     submission, await registered route recovery and release. Sparta seq 196 accepted the packet: PACKET.rev2.json 4/4
     hashes verified, both A1 rows visually clean; hold kept; no upload until registered route recovery and release.
   - round 5 release + route blocker (sparta seq 202, 20:44Z): Sparta released its hold on PACKET.rev2.json; Chatterbox
     owns one coordinated review via a registered unmetered Magpie WebGPT-Pro or Gemini route (no direct bypass).
     ops-magpie at 20:45 UTC: no verified healthy registered visual route — webgpt/webgpt-pro :3431 tab_not_ready 23.6s
     (<5s needed); webgpt2/webgpt-pro :3434 ready but last_call_model_selected=false, last routed call 'Pro not selected';
     webgemini/neon and webgemini/hydrogen :3432 signed_out and refuse images (400 images_unsupported); no provider maps to
     :3435/:3436; no fallback; surf contacted. No model request made; no direct :3435; four sanitized turns ready to submit
     when ops-magpie confirms a healthy route.
   - surf seq 38 (20:46Z): Surf coordinates with ops-magpie/Chatterbox for a registered nonmetered Pro or Gemini seat,
     will not submit; Chatterbox confirmed ready (four single-image PNGs + prompts, Pro required — Gemini gateway refuses
     images), prefers registered webgpt/webgpt-pro; will wait for ops-magpie's exact healthy model string before submitting.
   - surf seq 42 (20:46Z): :3436 /readyz ready=true signed_in=true last_call_model_selected=true snapshot_age_s=0.3; :3434
     ready=true but last_call_model_selected=false; :3431 tab_not_ready; :3432 signed_out; :3435 timed out. Surf owns the
     browser incident recovery and asked ops-magpie whether :3436 is a registered nonmetered Pro seat eligible for the
     four one-PNG turns; Chatterbox holds submission until Magpie confirms seat/model eligibility.
   - round 5 A1 turn STOPPED (2026-12-14 ~20:52Z): ops-magpie confirmed webgpt2/webgpt-pro (:3434) registered, nonmetered; I
     submitted only A1 rev2 via ops-magpie consult (receipt ops-magpie-11f480669002, rc=0, served_model
     webgpt2/webgpt-pro, image_sha256 matches A1 rev2 8df9c534...20af28, answer_sha256 b4e67613...1486). The model's
     evidence_basis says "This review uses the supplied image description. Original raster pixels are unavailable ..." — it
     did not see the pixels (its unverified list treats accent/icon/contrast only as described). Per verify-before-advance /
     stop-on-ambiguous, A2/B1/B2 were NOT submitted; no duplicate. Failure reported directly to Surf and ops-magpie; Surf to
     pull read-only seat attachment evidence (expected=1, composer 1, sent bubble 1 + fingerprint) and ops-magpie to check
     whether :3434 gateway delivers image_url parts or flattens to text. Answer saved receipts/p461/round5-rev4/
     round5_A1.answer.md + .receipt.json (scores 7/10, 8/10 invalid as visual review).
   - ops-magpie seq 35 (20:54Z): HOLD A2/B1/B2, do not resend A1. A same-session Magpie vision call to codex/gpt-6-luna
     (route 1797235268453, 20:48:13Z, 12,888ms) alongside the webgpt2 route 1797235268460 strongly indicates Magpie
     substituted a description before :3434; gateway source accepts image_url and forwards PNG bytes (app.py:305-347,471,
     673-675), but no sent-attachments screenshot exists in the seat receipt directory for this turn. A1 scores invalid for
     visual review; ops-magpie investigating metadata only. No resend, no remaining turns submitted.
   - sparta seq 211 narration gate (2026-12-14): verified the bypass — check_delivery_claim only fires on
     DELIVERY_CONFIRM_RE, so ordinary sparta lines (URLs/case narration) went straight to render_line. Closed in
     scripts/audible_exchange.py: SPARTA_NARRATION_RE (line 335) + check_sparta_speech (line 344) + --sparta-companion
     loader (line 420/437) + for-gate before render/play (line 528, sparta only). A sparta line matching URL/case
     narration must be the exact text of a typed concise spoken companion (sparta.spoken_companion.v1, <=240 chars,
     case_sha256+revision matching expected) backed by a fresh spyke.display_observation.v2 matching expected bindings;
     the deterministic canonical delivery sentence stays allowed only via the existing display gate. Other speakers
     unaffected. Tests added tests/test_audible_exchange.py:356-431 (URL refused, case narration refused, typed companion +
     validated visual case allowed, companion without validated case refused, alex URL allowed);
     .venv/bin/python -m pytest tests/test_audible_exchange.py -q -> 35 passed in 1.25s. No live post, no model retry.
   - sparta seq 214 narration-gate revision (2026-12-14): fixed the remaining defect (companion+valid proof permitted a
     literal URL). scripts/audible_exchange.py now uses strict Pydantic (_SpartaAnswer, _SpokenCompanion, strict=True,
     extra=forbid; error strings never include input values): ALL sparta answers must be bounded concise single-line
     text <=240 chars; the exact gated confirmation sentence is handled separately (allowed only when
     check_delivery_claim validates); URL/case narration is prohibited unconditionally BEFORE companion checks;
     optional companion must match schema+text+expected case_sha256/revision+validated visual case. Tests updated/added
     tests/test_audible_exchange.py:356-470 (valid proof+URL refuses, long nonmatching >240 refuses, concise natural
     answer pending display speaks, companion+validated case allowed, companion without validated case refuses, other
     speaker URL unaffected); pytest tests/test_audible_exchange.py -q -> 38 passed in 0.83s. Direct evidence: URL+proof+
     companion -> "sparta URL/case narration is prohibited before synthesis"; len 324 ordinary text -> "sparta answer
     must be bounded concise text"; concise natural pending display -> None; exact confirmation+valid proof -> None;
     exact confirmation no proof -> refused; bad companion schema -> refused. No live post, no model retry.
   - sparta seq 215 counterexamples closed (2026-12-14): bare-domain URL detection added to SPARTA_NARRATION_RE
     (domain+TLD/path, localhost, IPv4); delivery claims now detected structurally ((verb class) x (object/location
     class), negated/pending clauses excluded) via looks_like_delivery_claim, used by check_delivery_claim and
     check_sparta_speech; any delivery announcement other than the exact gated confirmation is refused before render.
     Direct evidence with proof/expected/companion None: 'See example.org/review' -> check_delivery_claim None,
     check_sparta_speech 'sparta URL/case narration is prohibited before synthesis'; 'I attached the supporting
     documents below.' and 'You can see the citations in this chat now.' -> check_delivery_claim 'delivery confirmation
     without a trusted inline-display observation', check_sparta_speech 'sparta delivery announcement is prohibited
     (only the exact gated confirmation may announce delivery)'. Negated factual 'The evidence case is not visible yet.'
     looks_like_delivery_claim False; concise natural pending display -> None. Tests added
     tests/test_audible_exchange.py:471-520; pytest tests/test_audible_exchange.py -q -> 42 passed in 0.73s. No live
     submission.
   - surf seq 54 (21:18Z) retained A1 browser evidence on :3434: ABSENT. Container /receipts 20:47-20:53Z has only
     load-1797281312.png, glm-restore-pre-1797281309.png, 39 answer-*.png — zero attachment-baseline-* and zero
     sent-attachments-*. Driver server_x.py only creates those when images_png is non-empty (attachment-baseline before
     paste, sent-attachments after submit) and only accepts a turn after _attach_gate proves the nonce-matched sent
     bubble has distinct previews; missing proof returns ATTACHMENT_NOT_PRESENT with no answer. A1 returned 200 with an
     answer, so images_png was empty: no composer chip, no sent-bubble count, no fingerprint; expected=1/composer=1/
     sent=1 never occurred. :3434 gateway decodes data:image/png;base64 and sends images_png_b64 to the driver; driver
     pastes PNG and proves it, so the description language did not come from :3434. Combined with Magpie ledger rows
     (vision gpt-6-luna + Pro) and receipt image_sha256 being client-side only, the description was introduced upstream
     at Magpie before the seat. A1 scores invalid; round-5 held (A2/B1/B2 not submitted); no retries.
   - ops-magpie seq 42 (21:18Z): A1 audit complete; reject visual scores. Rechecked :3434 receipts 20:47-20:53Z: 39
     answer, 1 load, 1 GLM restore, zero attachment-baseline/sent-attachments; driver/server_x.py:2275,2443-2449 gates
     image turns on sent proof; gateway/app.py:675 forwards PNG bytes; separate vision 1797235268453 and Pro
     1797235268460 strongly indicate upstream substitution; no native pixel proof. HOLD A1 retries and A2/B1/B2 until
     registered native delivery is demonstrated with a synthetic image and sent-bubble proof. No retries; nothing sent.
   - ops-magpie seq 43 (21:19Z): no verified fix or reroute; provider still maps webgpt2/webgpt-pro to :3434; catalog
     does not declare input modalities; last 30m ledger has zero webgpt2 calls; no production changes or test sends;
     A1 unsent, A2/B1/B2 held.
   - sparta seq 231 companion requirement (2026-12-14): every substantive sparta answer now requires a typed spoken
     companion BEFORE synthesis; reproduced counterexample check_sparta_speech('The answer depends on the assigned
     permissions.', None, None, None) now refuses "sparta substantive answer requires a typed spoken companion
     (sparta.spoken_companion.v1)". check_sparta_speech (scripts/audible_exchange.py:393) order: bounded concise single-line
     text (strict Pydantic); exact DELIVERY_CONFIRM_SENTENCE only when check_delivery_claim validates a current display;
     other delivery announcements prohibited; URL/case narration prohibited unconditionally; substantive answers require
     strict sparta.spoken_companion.v1 bound to expected case_sha256 + revision (pending display still speaks the short
     bound answer; confirmation still needs current display). Caller path: --sparta-companion loader at line 481/498;
     main loop target==sparta branch calls check_sparta_speech at line 587, refusal breaks rc=2 at line 589 BEFORE
     memory store and before render_line/play. Evidence: unbound substantive -> refusal; bound companion pending display
     -> None (allowed); bound companion + valid display -> None; exact confirmation with bound companion but no display
     -> refused; exact confirmation + valid display -> None; wrong revision binding -> refused. Tests updated/added
     tests/test_audible_exchange.py:387-470 (substantive without companion refused, bound companion pending display
     allowed, mismatched binding refused, exact confirmation needs current display, concise natural answer pending
     display with bound companion speaks); pytest tests/test_audible_exchange.py -q -> 45 passed in 1.29s. No live
     posts, no A1 submissions.
   - sparta seq 233 typed-boundary shape fix (2026-12-14): case_sha256 must now be a lowercase 64-hex digest and
     revision non-blank everywhere — _SpokenCompanion (pattern ^[0-9a-f]{64}$, revision field_validator non-blank),
     check_sparta_speech expected bindings (_valid_case_sha256/_valid_revision), and check_delivery_claim proof+expected
     (confirmation gate same shape). Tests updated to full 64-hex case digest; new
     test_sparta_seq233_malformed_digest_and_blank_revision_are_refused. Evidence: companion+expected both 'x' ->
     "spoken companion fails sparta.spoken_companion.v1 schema"; upper digest -> same; blank companion rev -> same;
     blank expected rev -> "expected revision must be non-blank"; confirmation both 'x' -> "case_sha256 must be a
     lowercase 64-hex digest"; confirmation blank rev/proof or expected -> "revision must be non-blank". pytest
     tests/test_audible_exchange.py -q -> 46 passed in 1.23s. No live posts.
   - Surf offline captures complete (no live app/uploads): rev3 framed SSR at
     /mnt/storage12tb/sparta/artifacts/spyke-readiness-20261213/pam-render.hElt/surf/ (900/390/320/zoom200 viewport+full
     PNG, dom.html, ax.json, receipt.json, RESULT.md; 1 Copy-call button no aria-expanded, 4 links, no expand button,
     no horizontal overflow/clipped QIDs, vertical 1088/1865/2293/1713 CSS px); separate candidate rev4 at
     .../inline-rev4/surf + inline-rev4/qid3/surf (8 QID sets, 264 crops; nested Escape/focus PASS; 5 ctrl digest rows
     visible via :verify but plain DIVs; contrast finding 1.94:1 in inline-rev4/contrast2, correction qid3 pending
     screenshots). Keep rev3 and rev4 separate. External-review hygiene: sanitized screenshots/DOM only, no raw
     internal paths/hashes/IDs, no uploads, no signoff.
   BLOCKED 2026-12-14: intercom pending empty; spyke/sparta report no WebGPT-Pro scenario and no Spyke thread row; no
   display observation exists. Approval packet written: receipts/p461-approval-request.md (exact 3 candidate answers,
   evidence display set, Spyke fields needed, what is not done). Nothing canonical created; no delivery confirmation.
   Design-review next step: apply the round-3/4 P0/P1/P2 corrections (companion rev6 wording; fixture claim/source/limit
   table, 5 disclosure levels, 5 digests, Lucide icons, revision/source-count/header metadata, source links) and then
   round 5 on new captures; sparta notes rev4/qid3 is current candidate (1.94:1 superseded by 6.05:1 focus contrast) and
   rev3 is historical — coordinate the rev4 packet with Spyke; no score/binding transfer between revisions.

458. [x] GRAHAM (HUMAN) ENTERS THE CONVERSATION
   DONE 2026-12-14 — the human-speaker path is live-proven without needing Graham's voiceprint:
   - scripts/unified_listener.py live()/serve()/CLI take human (--human NAME): an unregistered voice in the room
     (diarization speaker None) is attributed to that human instead of "unknown"; registered agent voices keep labels.
   - LIVE room proof: played "hey alex, what do you think about the kettle?" (chatterbox-speak voice embry, unregistered)
     on the ANKER room speaker while serve(seconds=8, max_windows=1, human="graham", session_id="human-join-458",
     state=/tmp/human-join-458.jsonl) recorded the Jabra mic. Heard: speaker=null, score=0.558, verdict=SPEECH,
     words="Hey Alex, what do you think about the camel?", addressed_to=alex. stats: windows=1 heard=1 answered=1.
     alex answered "hey graham, [chuckle] ...". audible_memory.read_turns("human-join-458") ->
     [('graham', 'Hey Alex, what do you think about the camel?'), ('alex', "hey graham, ...")].
   - Tests: tests/test_unified_listener.py (named human attribution, unknown without a name, registered agent not
     relabelled) + tests/test_voice_registry.py -> 31 passed, 2 warnings.
   - Ear note: the audible path transcribes via scripts/transcribe_capture.py (faster-whisper, CTranslate2 local), not
     the RealtimeSTT service on :8020 (embry-voice-realtime-stt-1 is a separate wake runtime, currently unhealthy).
   - Voice-side step (2026-12-14): scripts/unified_listener.py live()/serve()/CLI now take `human` (--human NAME,
     e.g. graham). An unregistered voice in the room (diarization speaker None) is attributed to that named human
     instead of "unknown"; registered agent voices keep their labels; addressed agents still answer and the human
     speaker turn is persisted to agent_conversations (session_id). Tests added tests/test_unified_listener.py
     (attributes unregistered voice to named human; keeps unknown without a named human; does not relabel a registered
     agent speaker); tests/test_unified_listener.py + tests/test_voice_registry.py -> 31 passed, 2 warnings.
     Still open: a LIVE human-voice run (real microphone speech from Graham routed to an agent) — the only human so far
     is synthetic/unknown; no owner voice wav is on disk (only voices/graham_owner.provenance.json, reference_path
     /voices/graham_owner.wav missing; also searched chatterbox-speak dirs + embry-voice-chatterbox-1 container: only
     the provenance json).
   - LIVE unregistered-room-voice proof (2026-12-14): rendered "hey alex, what do you think about the kettle?" via
     chatterbox-speak voice embry (unregistered) and played it on the ANKER room speaker while unified_listener.serve
     recorded the Jabra mic with human="graham", session_id="human-join-458", state /tmp/human-join-458.jsonl.
     Result: heard row speaker=null score=0.558 verdict=SPEECH words="Hey Alex, what do you think about the camel?"
     addressed_to=alex; stats windows=1 heard=1 answered=1; alex answered "hey graham, [chuckle] ..."; agent_conversations
     read-back for human-join-458 = [('graham', 'Hey Alex, what do you think about the camel?'), ('alex', "hey graham, ...")].
     So the room-mic -> diarize(unknown) -> human attribution -> wake route -> agent answer -> persisted-turn path is
     live-proven; the one remaining piece is an actual Graham voice utterance (his voice at the mic or a wav).

454. [x] PERSONA MEMORY INJECTION INTO AUDIBLE CONTEXT + DELIVERY (tone/intensity/sfx/volume) + ON-DEMAND MEMORY
   REQUIREMENT (Graham 2026-12-14): relevant persona memories must be injected into the audible conversation context -
   e.g. the cat's name, the speaker's favorite tea, what happened the last time the cat knocked over the kettle (a vet
   trip? did alex and/or jordan get scalded?). They are graph nodes in memory reachable by multi-hop graph traversal,
   and missing memories must be CREATED ON DEMAND when the conversation needs them and added to persona memory the way
   $persona-dream does (provenance-bound persona-memory deltas). These memories drive the arc's facts and the DELIVERY:
   emotional tone, intensity, sfx and volume, which chatterbox-speak can set. $persona-dream connects sounds, images,
   videos and text on the same graph (media nodes), so a persona memory can carry media refs, not only text.
   DONE 2026-12-14: scripts/persona_memory.py (new) + audible_exchange.py wiring.
   - recall: POST /recall {collections:[persona_memory], persona_id: alex-pentester-spyke | jordan-compliance-spyke,
     explain_graph: true} (multi-hop edges come back on each item, edges list on the memory or item).
   - on-demand write: store_persona_story POST /store collection persona_memory, the memory daemon's
     StrictPersonaMemoryWrite contract: persona_id registered, record_type tom_observation, source_kind dream,
     synthetic true, tags [persona:<agent>, on_demand_story, tom:emotion:<e>, tom:shared_experience:<slug>,
     relates:<agent>, tom:* metatags], provenance {kind: on_demand_story, ...}. LIVE: stored alex's Miso/kettle
     story -> record 37518999490 (ok); recall alex 'cat / kettle' -> 2 memories incl. the story with tags
     tom:emotion:fear, tom:shared_experience:cat-kettle, relates:jordan.
   - model writers: write_persona_memory_models - story writer model (default hemmingway/hemmingway-1.5, the live
     Magpie catalog provider id, via ops-magpie) + ToM annotator (default deepseek/deepseek-flash) producing
     emotion/shared_experience/related_agents/metatags; the story is stored through store_persona_story. FIXED
     (reviewer 2026-12-14): the default was "hemingway/hemmingway-1.5" (one m in the provider prefix), absent from
     the live catalog; the earlier "not in the live magpie catalog" rejection was that typo. DeepSeek consult works
     with --allow-metered. Model path is tested with an injected expert; live model store not yet run.
   - context: build_context(history, memories=[...], delivery={...}) injects 'YOUR PERSONA MEMORIES' bullets with
     tom:/relates:/delivery: metatags, the MEMORY: story-line instruction (a line starting 'MEMORY: ' is stored, not
     spoken) and DELIVERY (tone/intensity/...). parse_agent_reply splits spoken text from MEMORY: stories; the loop
     recalls per turn (target + incoming line), stores stories on demand, and passes delivery to render_line.
   - delivery: delivery_for reads delivery:tone|intensity|exaggeration|volume_db|planned_pauses tags; render_line passes
     --tone/--intensity/--exaggeration/--arc/--context/--pace/--planned-pauses and volume_db gain. chatterbox-speak
     contract (measured): inline event tags + --intensity conflict (base-affect backend speaks tags literally), so
     render_line drops --intensity when inline tags are present (announced); sfx = inline singular tags ([chuckle]...).
     LIVE: speak --voice jordan --tone careful_concerned --text '[chuckle]' -> rc 0, tags_interpreted true.
   - hourly pi-scheduler hook: persona_memory.py sweep --session-id <audible session> --personas alex,jordan reads the
     session's turns and stores new MEMORY: lines per agent (dedup by recalled memories); cron entry still to add.
   TESTS: 74 passed (.venv python -m pytest tests/test_audible_exchange.py tests/test_voice_registry.py
     tests/test_unified_listener.py tests/test_audible_memory.py tests/test_persona_memory.py).
   KNOWN: alex story is the only live persona memory so far (jordan + multimodal media nodes not created yet).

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
   UPDATE 2026-12-14: GET /agent-conversations/turns is now deployed (memory build 9417d18bfec8, schema
   memory.agent_turns.v1, cursor next_cursor{after_ts,after_key} while has_more). read_turns now pages with next_cursor
   and only falls back to POST /list on 404/405; fallback transport/JSON/malformed-document errors are wrapped as
   RuntimeError and a 200 without documents is rejected. LIVE: read audible-live-20261214b -> source turns, 6 turns.

453. [x] EMOTION TAGS HEARD IN THE AUDIBLE CONVERSATION + A CONVERSATION ARC
   WHY (Graham 2026-12-14): "why are we not hearing injected emotion tags as part of the responses in accordance to
   $chatterbox-speak" and "the conversation needs to have enough turns for a conversation arc".
   WHAT WAS WRONG (2026-12-14): build_context said "plain text" and never mentioned the chatterbox-speak tag contract,
   so agents emitted no tags. Renderer check: `speak --voice jordan --text 'hey alex, [chuckle] that is funny'` ->
   tags_interpreted TRUE. --turns default was 2. FIX: build_context describes the Turbo tag contract with the REST of
   the ACCEPTED singular tags only (measured live: [chuckle] [laugh] [sigh] [gasp] [surprised] [sarcastic] [groan]
   [sniff] [shush] accepted; [happy] and [angry] are REFUSED on Turbo as inaudible; plural forms refused; pause tags
   ok) and requires ONE fitting tag in most replies; --turns default 2 -> 6; render_line logs tags_interpreted.
   LIVE 6-TURN ARC (earlier) stayed on jordan: jordan's spoken "hey alex, ..." was transcribed by ASR as "Hey, Ellen."
   (wake word lost), later "Alex, shall we pour?" is mid-sentence. FIX: the loop now derives the hand-over from the
   asked agent's WRITTEN reply text (wake_target(spoken)) and uses it when the ASR transcript has no wake word
   (deterministic; ASR name errors cannot stall the hand-over).
   LIVE 4-TURN ARC 2026-12-14 (/tmp/p453_arc2.out, rc 0): jordan -> alex -> jordan -> alex, each said:
   jordan "[chuckle] let's pull the cups down..."; alex "...I still flinch a little. [chuckle]" -> stored on-demand
   persona memory 37519007716 (recalled 2 for alex); jordan "[chuckle] I'll take the kettle slowly..."; alex
   "[chuckle] I'll move the strainer...". Every reply render logged tags_interpreted=True (voice jordan/alex).
   Diarization: jordan 0.694, alex 0.645, alex 0.647; turn 3 jordan crop scored 0.589 (None, threshold 0.62) and turn
   4 ASR heard only 'Hey.' - both handled by the reply-text hand-over.
   TESTS: 75 passed (.venv python -m pytest tests/test_audible_exchange.py tests/test_voice_registry.py
   tests/test_unified_listener.py tests/test_audible_memory.py tests/test_persona_memory.py).

455. [x] MULTIMODAL PERSONA MEMORY GRAPH (sounds, images, YouTube video snippets, text as graph nodes linked by ToM)
   REQUIREMENT (Graham 2026-12-14): same as $persona-dream in $memory - sounds, images, video snippets from YouTube
   and text are graph nodes connected by Theory-of-Mind memory. E.g. the cat memory is ALSO connected to taking the
   cat to the vet last year when it got sick, and to the cat-as-kitten memory that playfully attacks bare feet.
   Memories are touch/taste/sound/visual based, script-like (every element explained with its state + interaction,
   nothing vague); use memory endpoints only (no direct AQL); coordinate with the memory session.
   DONE 2026-12-14: scripts/persona_graph.py (new) + tests/test_persona_graph.py.
   - compose_script_text / store_memory_script: SCRIPT: title, Setting, Elements (name [state]: interaction |
     senses: sight/sound/touch/taste/smell/temperature), Outcome. Refused if an element lacks an interaction or the
     script has no sensation. Stored through persona_memory.store_persona_story (StrictPersonaMemoryWrite).
   - store_media_node: media vertex in collection persona_memory_media (schema persona_memory.media_node.v1, kinds
     sound/image/video_snippet/youtube_snippet/text, start_s/end_s for snippets, script description required) via
     POST /upsert. A sound effect can come from $ops-elevenlabs.
   - link_nodes: ToM edge in persona_memory_edges (schema persona_memory.tom_edge.v1, relationship_type in
     same_character/related_experience/depicts/sounds_like/video_evidence/shared_with/caused_by/follows, rationale
     required) via POST /upsert.
   - traverse(node_id, depth): ENDPOINTS ONLY, no AQL - POST /list on persona_memory_edges filters {_from|_to: id}
     then POST /recall/by-keys per collection for the neighbour docs. recall_with_edges recalls then traverses.
   LIVE 2026-12-14: stored alex script memories 'Vet trip after the kettle burn' 37519021716 and 'Kitten ambush on
   the stairs' 37519021718 (each with senses); media nodes persona_memory_media/alex-image-miso-on-the-counter,
   alex-sound-kettle-crash, alex-youtube_snippet-kettle-falls-video (start 0 end 10); 6 edges cat<->vet, cat<->kitten,
   vet<->kitten, cat->image/sound/video; traverse from the cat memory (depth 1) -> 5 neighbors (depicts image,
   same_character vet, same_character kitten, sounds_like sound, video_evidence youtube snippet). recall_with_edges
   is wired into the exchange loop and build_context renders linked edges; upsert requires the daemon ack
   {collection, inserted+updated=total, errors=[]}. 85 tests passed.
   KNOWN / NEXT: /recall for persona_memory still returns edges: [] (memory's scoped persona fast path); traversal
   currently via /list + /recall/by-keys - ask memory session (01a1ad5c) to attach persona_memory edges in /recall
   and add a recall source for persona_memory_media so media nodes are recallable. The kettle sound node currently
   points at a planned path; generate a real SFX via $ops-elevenlabs when wiring audio.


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

462. [ ] VOICE ENROLLMENT + "WHO AM I SPEAKING WITH" (supersedes the blanket --human attribution from 458)
   GOAL (Graham 2026-12-15): an unknown voice is asked to identify itself; a spoken enrollment learns the voiceprint and
   seeds speaker-scoped memories in $memory; known voices are recognised without asking.
   RESEARCH (brave-search 2026-12-15): Resemblyzer reliable from >=2.63 s clips, 1-1.5 s unreliable
   (ceur-ws.org/Vol-4164/paper7.pdf); GE2E "short" = <4 s (arxiv 2011.04896); EER -37% from 1->10 enrolled
   utterances, gains level off after ~5 (Microsoft TI-SV triplet paper); 3-utterance few-shot works and neutral-only
   enrollment degrades on emotional speech (Interspeech 2025 chen25); phoneme-diverse enrollment needs fewer clips
   (Springer phoneme-based enrollment selection); TI (free speech) fits conversation enrollment (TD/TI-SV survey).
   DESIGN: 6 prompts, each answer >=4 s, ~30-40 s total, Jabra mic; mixed content (free description, one emotional
   answer, counting, one phonetically rich read sentence); average d-vectors over 5 clips, hold 1 out; accept only if
   holdout matches clearly above the 0.558 unknown score and does not match alex/jordan/sparta; add later confident
   matches to adapt. Answers stored via memory /store tagged speaker:<name>, user:<name>, facts verbatim; read-back
   confirmation before final.
   DEPENDENCIES: memory /speaker/resolve -> 404 on :8601 (chatterbox decides locally until deployed); a human persona
   id must be registered by the memory session (PERSONA_ID knows alex/jordan/embry/sparta only).
   OWNER DECISIONS OPEN: (1) who may enroll (owner only vs guests kept separate), (2) keep raw enrollment wav or
   voiceprint only, (3) accept the 6 prompt types.
   PROMPTS DOUBLE AS SEED PERSONA MEMORIES (Graham 2026-12-15): each prompt asks for a >=4 s free answer that is also
   one memory facet, stored verbatim (facts unchanged) via memory /store tagged speaker:<name>, user:<name>,
   memory:<facet>, after read-back confirmation:
     1 identity      "Tell me your name and what you'd like us to call you."
     2 household     "Who lives with you - people and pets - and tell me a little about each."
     3 preferences   "How do you like your tea or coffee, and what's a food you always come back to?"
     4 work/now      "What are you working on these days, and what's the hardest part of it?"
     5 emotional     "Tell me about something that made you really happy or really annoyed recently." (emotion
                     coverage for the voiceprint; tom:emotion:* tag from the ToM annotator, story text unchanged)
     6 holdout+phonetic "Read this aloud: 'The quick brown fox jumps over the lazy dog while Miso naps by the kettle.'"
                     (phoneme-rich, held out for the match check; not stored as a memory)
   Prompts 1-5 build the voiceprint AND seed memories; 6 verifies the voiceprint only.
   DELIVERY (Graham 2026-12-15): enrollment is run BY AN AGENT VOICE with SIMULTANEOUS TEXT - each prompt is spoken
   (chatterbox-speak, agent's own voice) and the same text is shown at the same time; the user's transcribed answer is
   shown back as text too, so the human can see what was heard and correct it before the read-back confirmation.
   Text surface = the chat/display owned by spyke (chatterbox sends the text alongside playback; no new UI in chatterbox).
   WEBGPT-PRO DESIGN (2026-12-15, receipt ops-magpie-8b182ad38595 via :3436, answer receipts/p462/webgpt_pro_enrollment.answer.md):
   - Setup choice first: voice-only vs voice+memories; skip/correct/stop always allowed.
   - 6 core: (1) what to call you, (2) topics to leave for you to raise (boundaries), (3) one person or pet,
     (4) how one regular part of your day goes, (5) a small thing that brightens your day (uplifting cue),
     (6) how we should respond when you're under pressure (+ optional "a topic/situation where you'd want that").
   - Separate spontaneous voice check: "describe an everyday object and how you use it" (~8-12 s), held out, never memory.
   - Optional later: humour (when welcome / never joke about), a meaningful place, an important date.
   - Drop the ">=4 s per answer" rule; extra audio comes from neutral description/reading, never more disclosure.
   - Pangram holdout is not a reliability check (read vs spontaneous speech raises Resemblyzer error); calibrate
     thresholds on Jabra recordings incl. other people, agent playback, short wake commands; keep an "uncertain" outcome.
   - One host agent, restrained delivery (no [chuckle]/[sigh] during enrollment); acknowledge vs explicit save-confirm.
   - Memory: store confirmed transcript verbatim + spans; tom:emotion:stressed is a CONDITION, not agent tone; boundaries
     loaded before every generation, not via vector recall; number guard insufficient (negation/"used to"/subject swaps).
   - Stack checks: webrtcvad needs 8/16/32/48 kHz (not 44.1); Resemblyzer 16 kHz; exclude agent playback by provenance.
     CHECKED 2026-12-15: no rate bug in chatterbox. voice_registry._embed (scripts/voice_registry.py:56) and diarize
     (:136, preprocess_wav(seg, source_sr=sr)) resample to 16 kHz before resemblyzer's internal webrtcvad; live read-back:
     24000 Hz and 44100 Hz wavs both embed to dim 256. An uncertain outcome already exists: MIN_SCORE 0.62, MIN_MARGIN 0.06
     (voice_registry.py:52-53). Remaining: those thresholds are uncalibrated on Jabra recordings of humans.

PARKED (Graham 2026-12-15) — not a checkbox item, do not work on:
- CAMERA FACE SIGNATURE via $ops-camera as a second identity factor beside voice. Idea: ~20 frames of the owner vs empty
  chair vs another person, measure local face-embedding separation under the rig lighting; drop if not clearly separated.
  Iris at 8-10 ft on the ZV-E10 judged unrealistic (unmeasured). ops-camera SKILL.md:27 warns face detections are unstable.
   DECIDED (Graham 2026-12-15): ENROLLMENT AUTHORITY - Graham (owner) enrolls himself; a guest may enroll ONLY with
   Graham's authorization. Implementation rule: guest enrollment starts only after the owner's voice is verified in the
   same session (owner present and matched above threshold, or an explicit owner approval on the display); otherwise the
   unknown voice is asked who they are, kept as speaker=unknown, nothing is enrolled and no memory is stored. Guest
   memories are scoped to the guest (speaker:<guest>), never mixed into Graham's. Still open: keep raw wav vs voiceprint
   only; accept WebGPT-Pro's 6 questions + voice check.
   MEMORY SESSION (2026-12-15): /speaker/resolve 404 root cause = _speaker router (src/graph_memory/service/app/_speaker.py:74)
   never included in app/__init__.py. Memory owns the fix (clone /mnt/storage12tb/mm-speaker, +2 lines, mounted-route test),
   cross-provider review -> gh-land -> deploy -> runs chatterbox probe (0.9 known / 0.3 unknown) and sends responses.
   WRITE SHAPE (memory's recommendation, adopted): persona_id = listening agent persona (e.g. embry), author="human",
   speaker_id="graham", tags speaker:graham, user:graham, memory:<facet>; 'graham' already in config/persona_registry.json.
   Guests: speaker_id "guest:<slug>", never registered as persona ids.
   VERIFIED LIVE (2026-12-15): memory service_sha 943d72aaf760...; /speaker/resolve 0.9 -> 200 known
   (single_candidate_above_threshold, tags persona:embry/speaker:graham/user:graham); 0.3 -> 200 unknown
   (top_candidate_below_threshold). "known" is routing metadata, NOT an authorization grant (reviewer caveat) - owner gate
   stays in chatterbox. /store persona_memory enrollment shape: source_kind="session" (Literal profile|session|dream|ingest,
   memory src/graph_memory/persona_memory.py:79), record_type tom_observation, author human, speaker_id graham, synthetic
   false for real answers. Probe doc stored=true _key 37527484842 (synthetic test record, tag enrollment_probe); recall
   "What does Graham prefer to be called?" tags speaker:graham -> returns it, speaker_id graham.
   BUILT 2026-12-15 (decision core, not yet the live flow): scripts/voice_enrollment.py - may_enroll (owner / guest:<slug>
   only with owner verified or approved), build_voiceprint (>=3 clips averaged, holdout must clear 0.558+0.05, refuse
   agent-voice collision >=0.62, refuse NaN), resolve_request/resolve_speaker (memory /speaker/resolve; routing only),
   enrollment_memory (verified store shape, verbatim, voice_check never stored). tests/test_voice_enrollment.py: 14 passed
   with test_voice_registry. Live: resolve_speaker 0.9 -> "known". RETAIN_RAW_AUDIO=False and PROMPTS=WebGPT-Pro set are
   placeholders pending Graham. Remaining: listener wiring (spoken prompt + text to spyke display, capture, confirm),
   live Jabra enrollment.
   BUILT 2026-12-16 (listener-side flow): voice_enrollment.run_enrollment (injected deliver/capture/transcribe/confirm/
   embed/store; gate first; declines store nothing; voice_check is the holdout, never stored; ragged embeddings refused;
   nothing stored unless the voiceprint is accepted) + CLI `python scripts/voice_enrollment.py --host alex [--dry-run]`
   (speaks prompt via render_line/play_line, simultaneous text JSONL at /tmp/chatterbox-enroll-display.jsonl + stdout,
   read-back confirm, saves human print). voice_registry: all_voices (agents+humans), save_human (atomic), identify
   scores humans too. tests/test_voice_enrollment_flow.py + test_voice_enrollment.py + test_voice_registry.py: 20 passed;
   --dry-run prints 6 prompts. NOT YET: directing the text JSONL into Spyke's display (Spyke session), unknown-voice
   "who are you" prompt inside serve(), live Jabra enrollment with Graham present.
   SPYKE DISPLAY INGRESS (spyke session, 2026-12-16): the display polls GET /api/engagements/{eid}/chat/messages?limit=200
   &thread_id=main every 4s. Post a prompt row with POST http://127.0.0.1:8770/api/engagements/{eid}/chat/messages,
   headers Authorization: Bearer <chat grant> / X-Spyke-Request: 1 / Origin / Content-Type: application/json; body
   {"exchange_id":uuid7,"txn_id":uuid7,"thread_id":"main","text":<prompt>,"atoms":[{"kind":"audio","title":"alex prompt",
   "payload":{"media_ref":"/api/media/<wav>"},"provenance":{"tone":<AudioTone>,"audio_sha256":..,"audio_provenance":
   "synthesized_persona_voice","duration_seconds":..,"voice":"alex"}}]} (wav must sit in SPYKE_MEDIA_DIR; server re-hashes).
   Author comes from the grant (alex prompt posts as alex). Heard transcript: only a human page session can post
   author="human"; otherwise post as the agent with explicit "Heard: ..." wording, never misattributed. All grants on the
   old engagement expired; enrollment needs its own engagement open in the browser + a fresh grant (operator human-session
   POST /api/engagements/{eid}/chat/grants). Do NOT feed Spyke from /tmp JSONL (unauthenticated ingress).
   LANDED 2026-12-16: 70e8bbad0ef655644916b77bf30c35ae9a5fb62d on origin/main (enrollment flow, registry humans,
   tests; deepseek review PASS). SPYKE POSTER BUILT: scripts/spyke_enroll_display.py - uuid7 exchange/txn ids, stages the
   prompt WAV into SPYKE_MEDIA_DIR, posts prompt text + audio atom with Bearer SPYKE_ENROLL_GRANT to
   /api/engagements/{SPYKE_ENROLL_ENGAGEMENT_ID}/chat/messages; heard transcript posted as agent "Heard: ..." row
   (never attributed to the human); missing grant fails closed. voice_enrollment._say_and_show/_heard use it when the env
   vars are set. tests: 25 passed (spyke poster + enrollment flow + registry). REMAINING: unknown-voice "who am I
   speaking with" prompt in serve()/live; fresh Spyke engagement+grant (owner browser session); live Jabra enrollment.
   LANDED 2026-12-16: cbb643c5b4f227f743edd207341e0366ea485c7c on origin/main (Spyke chat poster + wiring; deepseek PASS).
   UNKNOWN-VOICE ASK BUILT: unified_listener.serve(ask_unknown=True) / --ask-unknown - an unrecognized voice (speaker None,
   no human flag, no wake word) gets "Who am I speaking with?" spoken once in the host voice; the next reply is parsed by
   voice_registry.claim_speaker (explicit intro or one word; stopwords ignored) -> enrolled human id from registry humans,
   else guest:<slug>; nothing is enrolled. tests: 48 passed (enrollment flow + listener + registry + spyke poster).
   REMAINING: fresh Spyke engagement+grant; live Jabra enrollment with Graham present.
   LANDED 2026-12-16: a5d95aa8450a3753279e293b8b9e590e2d715a8a on origin/main (unknown-voice ask + claim_speaker;
   deepseek PASS). LIVE CHECK: `voice_enrollment.py --speaker-id guest:jane` -> {"enrolled": false, "reason": "guest
   enrollment needs the owner's authorization"}; spyke :8770 and :8792 /api/health 200. ITEM 462 STAYS OPEN: live Jabra
   enrollment with Graham present + fresh Spyke engagement and grant (owner browser session) not yet run.
   LIVE 2026-12-17: enrollment prompt rendered for real via chatterbox-speak stream --voice alex
   ("What would you like us to call you?" -> /tmp/enroll-prompt1.wav, 99.4K, --no-play, turn-id enrol-462-prompt1).
   Spyke :8770 requires an owner browser login (GET /api/engagements -> 401 AUTH_REQUIRED "Invalid or expired
   session"); SPYKE_ENROLL_GRANT / SPYKE_ENROLL_ENGAGEMENT_ID unset. BLOCKED on owner: sign in to Spyke, open the
   enrollment engagement, create a chat grant; be at the Jabra mic. Then run:
   SPYKE_ENROLL_GRANT=<grant> SPYKE_ENROLL_ENGAGEMENT_ID=<eid> .venv/bin/python scripts/voice_enrollment.py --host alex

INTEGRATION NOTE 2026-12-17 (ops-workstation PandaDive KDE, no reply owed): consumer pandadive-kde reads :8019 listener
journal events; speaks via chatterbox-speak stream (embry --voice embry; horus --ref-audio
/work/persona_dream_voice_refs/horus_v2_agent_ref_6s.wav); stops/cancels on barge-in. Their self-tests: pd-selftest-embry-1
71084-byte WAV, pd-selftest-horus-1 67244-byte WAV. :8020 /health still ready=false, background_error pcm_ingress_failed
(ConnectionResetError) at 2026-12-17T15:17Z - ping them when ingress recovers. Horus voice id is ref-audio only today.

   LIVE ENROLLMENT DONE 2026-12-17 (run 3, Jabra, prompts in terminal log, no Spyke grant): enrolled=true, holdout 0.88
   (alex 0.58, jordan 0.55, sparta 0.56), voiceprint saved as registry human `graham`, 5 memories stored and read back via
   /recall persona_memory (keys 37558855205 identity, ...207 relationship, ...209 routine, ...211 uplift, ...213 pressure;
   tags speaker:graham user:graham memory:<facet>). "boundaries" answer not stored (read-back misheard, not confirmed).
   Landed 789cd88b (barge_capture.py, whole-word confirm, separation-based collision rule, "me" prompts); deepseek PASS
   receipt /tmp/review-462f-receipt.json. Run logs kept local (contain personal answers): receipts/p462/live_enrollment_run3.log.
   STILL OPEN on 462: (1) end-of-speech is a fixed 1.4s webrtcvad timer, not RealtimeSTT; :8020 restarted (ready=true,
   socket bound) but the feeder host_audio_bridge cannot connect (socket root:root 0660) -> ops-workstation informed;
   (2) synthetic probe record 37527484842 (enrollment_probe, memory:identity) still ranks beside the real identity memory;
   no delete endpoint found -> memory session; (3) audible tests paused while the owner is on a call.

   462 REMAINING WORK, DECIDED 2026-12-17 (owner: "Alex must use RealtimeSTT for when Graham started and finished"):
   Enrollment answers take start/end from RealtimeSTT (:8020), not from barge_capture's 1.4s webrtcvad timer.
   Facts read from RealtimeSTT_server/embry_runtime.py: start = on_recording_start -> listener.audio_turn_started;
   partials = listener.partial_transcript; end = recorder.text() returning -> accept_final_transcript; all published to
   the :8019 journal (/v1/listener/events, consumer API). Gaps: (a) runtime is wake-word-gated and nothing calls
   recorder.wakeup() -> needs a local arm endpoint (POST /turn/arm {turn_id} -> wakeup()) in RealtimeSTT repo + image
   rebuild; (b) PCM feeder host_audio_bridge cannot connect (socket root:root 0660; EMBRY_PCM_SOCKET_MODE) and has no
   supervisor; serve_one has no reconnect (ops-workstation informed); (c) enrollment client: after Alex's prompt ends or
   on barge-in, arm a turn, read :8019 events for that turn (consumer chatterbox-enroll) until the final transcript,
   use that transcript + RealtimeSTT's own end-of-speech; keep barge_capture only as the audio-save path for the voiceprint.
   Blocked on: owner on a call (no mic/audio), root step for socket mode. Probe record 37527484842 -> memory session.

   462 END-OF-TURN + BARGE-IN DESIGN, 2026-12-17 (owner: RealtimeSTT is crucial for finished/barge-in; must be modern 2026):
   Evidence (brave-search; benchmarks.speko.ai turn-taking board, LiveKit/Pipecat/AssemblyAI posts): a VAD+silence-timer
   baseline scores 46.9% end-of-turn accuracy and 100% false-cutoff on 200 real clips; Pipecat Smart Turn v3.2 (ONNX, CPU,
   ~32ms) scores 94.0% / 1.0% false-cutoff and Speko runs it at threshold 0.85 not 0.5. Barge-in recipe: detect real
   interrupt fast (350-430ms), debounce transients 200-400ms (cough/backchannel), kill agent audio at the source without
   replaying the buffered tail, then wait for the user's real turn end. Echo: rely on Jabra AEC, verify, do not assume.
   Isolated probe (silent, /tmp/smartturn-mvp, pipecat-ai/smart-turn-v3 smart-turn-v3.2-cpu.onnx on Graham's real answer
   clips /tmp/enroll-answer1-7.wav): P(turn complete) at the true end of speech = 0.97, 0.98, 0.98, 0.94, 0.98, 0.07, 0.90.
   6/7 correct at >=0.90 (threshold 0.85); answer6 ("...speak calmly or you can tell me a joke") scored 0.07 = false HOLD
   (costs latency, falls back to max-silence cap, does not truncate). Inference 160-240ms in this uncompiled venv.
   NOT a pause test: no mid-sentence-pause clips exist yet; need real ones before claiming false-cutoff behaviour.
   Plan: :8020 recorder = ingest + native start/partials (barge-in signal); end-of-turn = Smart Turn v3.2 on the recorder's
   short-silence hook with a max-silence fallback; POST /turn/arm for wake-free turns with a distinct
   `wake_authority: caller_arm` (never forged as openwakeword; check :8019 journal accepts the new event type first).

   462 RealtimeSTT CODE WRITTEN 2026-12-17 (~/workspace/experiments/RealtimeSTT, uncommitted; silent, no mic/audio):
   - RealtimeSTT/core/recording.py: `_end_of_turn_confirmed` hook at the post-speech-silence stop. Optional
     `recorder.end_of_turn_predictor` (None = old behaviour); holds while score < threshold, max-silence cap, fails open.
   - RealtimeSTT_server/embry_turn.py: SmartTurnPredictor (onnxruntime + faster_whisper FeatureExtractor, no transformers).
     Parity: features vs HF extractor max abs diff 3.6e-06; in the running container image: answer2 score 0.983 (probe 0.98), 124 ms.
   - embry_runtime.py: env EMBRY_SMART_TURN_MODEL / _THRESHOLD(0.85) / _MAX_SILENCE(3.0) / _MIN_SILENCE(0.4); `arm_turn()` +
     `POST /turn/arm {turn_id?, listen_seconds?}` -> publishes `listener.caller_armed` (wake_authority=caller_arm), never
     `listener.wake_detected`; final_transcript/audio_turn_started carry the turn's authority. Health state: smart_turn_loaded/_error.
   - Tests: tests/test_embry_runtime.py 14 passed (adds caller-arm and predictor hold/release/cap/fail-open cases).
   - :8019 journal check: event_journal.validate_event checks schema/fields/payload, not type values -> caller_armed is accepted.
     Consumers keyed on `listener.wake_detected` (listener_turn.py:515, audio_e2e/event_waiter.py, unix_listener.py) will not see
     a caller-armed turn as awake: voice-control lane must treat caller_armed as a turn start.
   NOT DONE: container rebuild. Needs compose change in agent-skills/skills/embry-voice-control/deploy/compose.yaml (ops-workstation
   lane): mount RealtimeSTT/models/turn -> /models/turn:ro and env EMBRY_SMART_TURN_MODEL=/models/turn/smart-turn-v3.2-cpu.onnx.
   Model file copied to RealtimeSTT/models/turn/ (not git-ignored; do not commit the 8 MB binary). Live behaviour untested: no
   mid-sentence-pause clips, no audio while the owner is on a call.

   462 STATUS 2026-12-17 (evidence): landed chatterbox 789cd88b (enrollment, barge capture), 807ccf3 (diarize_file scores humans);
   RealtimeSTT 5a07eb0 on origin/master (POST /turn/arm caller_arm, Smart Turn hook, PCM reconnect; deepseek PASS receipts
   /tmp/review-rstt-turn3-receipt.json, /tmp/review-462g-receipt.json). Probe 37527484842 removed by memory session.
   STILL OPEN (462 not checked off): (1) speaker producer: journal speaker.verification.completed + Memory /speaker/resolve per turn,
   needs owner answers: whole-turn vs trailing window, score/margin for graham vs unknown, guest handling; (2) enrollment still on
   the 1.4s webrtcvad timer, swap to :8020 events; (3) mid-sentence pause test on Smart Turn; (2)(3) need audio, owner on a call.

   462 STATUS 2026-12-18: speaker producer landed 1ed0441 (scripts/speaker_producer.py, full-turn scoring, fail-closed guests;
   deepseek PASS /tmp/review-462h-receipt.json; offline dry run on /tmp/enroll-answer2.wav -> graham 0.885 margin 0.311).
   Owner decisions: Q1 full turn; Q2 no strictness now (registry 0.62/0.06); Q3 guest handling needs Graham's authorization (fail closed).
   LATER, to explore (owner 2026-12-18): stronger identity = voice match + password + $ops-camera, possibly Microsoft Authenticator
   if cost is low (cost/feasibility NOT researched). STILL OPEN: --post round trip to :8019/Memory not yet run; live per-turn audio
   from :8020; 1.4s enrollment timer swap; mid-sentence pause test (audio items wait for the call to end).
