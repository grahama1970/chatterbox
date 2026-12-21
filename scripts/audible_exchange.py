#!/usr/bin/env python3
"""Item 445 + 446: an audible turn loop between agents - speak, listen, transcribe, DIARIZE, route by name, reply.

Each leg is proven: chatterbox-speak renders a line (item 444), the watcher captures and transcribes a voice in the room
from an unwatched speaker (items 443/444), pi-intercom's CLI asks a named session, and the voice registry (item 446,
scripts/voice_registry.py) names the speaker from a resemblyzer embedding of the captured reply.

Wake word: an utterance is addressed to <name> when it starts with a greeting + name ("hey <name>", "hi <name>",
"ok <name>") or the name followed by a comma ("<name>,"). A bare leading name in a sentence ("Jordan is right") is NOT a
wake word. Without one, the conversation stays LOCKED to the current partner until another wake word names someone else.

Fail-closed: every external step (intercom, TTS, ffmpeg, paplay, capture) is checked; a failure stops the loop with a
non-zero exit and prints why. An error payload is never promoted to spoken dialogue. The EXPECTED partner (who we asked)
and the OBSERVED speaker (who the registry heard) are kept separate; an unknown observer is recorded as unknown, never
silently reported as the partner.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import time

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

HERE = pathlib.Path(__file__).resolve().parent
JABRA_IN = "alsa_input.usb-0b0e_Jabra_SPEAK_510_USB_501AA5274B1D022000-00.mono-fallback"
JABRA_OUT = "alsa_output.usb-0b0e_Jabra_SPEAK_510_USB_501AA5274B1D022000-00.analog-stereo"
ANKER_OUT = "alsa_output.usb-ANKER_Anker_PowerConf_S330_ACCUDP1G17302961-00.analog-stereo"
INTERCOM = pathlib.Path.home() / ".pi/agent/git/github.com/nicobailon/pi-intercom/cli.mjs"
SPEAK = pathlib.Path.home() / ".agents/skills/chatterbox-speak/run.sh"
IN_WAV = pathlib.Path("/tmp/audible-in.wav")
ANS_WAV = pathlib.Path("/tmp/audible-out.wav")
HISTORY_CHAR_BUDGET = 4000
# Explicit voice map: an agent speaks with its own registered voice. An agent with no voice here fails loudly rather
# than being silently voiced as someone else.
VOICE_OF = {"alex": "alex", "jordan": "jordan", "sparta": "sparta"}
GREETING = r"(?:hey|hi|hello|ok|okay)"
UNATTRIBUTED_VOICE = "embry"   # a voice that belongs to no registered agent; used when the speaker is unknown
MARKER = ("...", "[earlier turns omitted]")


def compact_history(history: list[tuple[str, str]], budget: int = HISTORY_CHAR_BUDGET) -> list[tuple[str, str]]:
    """Keep the most recent turns within a character budget, dropping the oldest. A marker turn says turns were dropped."""
    kept = list(history)
    dropped = False
    while kept and sum(len(t) for _, t in kept) > budget:
        kept.pop(0)
        dropped = True
    return ([MARKER] + kept) if dropped else kept


def build_context(history: list[tuple[str, str]], budget: int = HISTORY_CHAR_BUDGET,
                  memories: list[dict] | None = None, delivery: dict | None = None) -> str:
    """The conversation so far, compacted, for the addressed agent, plus the speaking agent's recalled persona
    memories (multi-hop ToM/relationship graph) and its delivery knobs. It may use its normal tools."""
    kept = compact_history(history, budget)
    lines = "\n".join(f"  {who}: {text}" for who, text in kept)
    mem_block = ""
    if memories:
        mem_lines = []
        for m in memories:
            txt = str(m.get("text") or "").strip()
            if not txt:
                continue
            metatags = [t for t in (m.get("tags") or [])
                        if str(t).startswith(("tom:", "relates:", "delivery:"))]
            suffix = (" [" + ", ".join(metatags) + "]") if metatags else ""
            mem_lines.append(f"  - {txt}{suffix}")
            for e in m.get("edges") or []:
                if not isinstance(e, dict):
                    continue
                rel = e.get("relationship") or e.get("relationship_type") or e.get("type") or "related"
                target = e.get("target") if isinstance(e.get("target"), dict) else {}
                label = e.get("title") or target.get("title") or e.get("media_kind") or ""
                ident = e.get("identity") or target.get("_key") or target.get("_id") or ""
                snippet = str(e.get("text") or target.get("text") or "").strip()[:200]
                desc = " - ".join(x for x in (str(label), snippet) if x) or str(ident)
                mem_lines.append(f"      linked [{rel}] {desc}")
        if mem_lines:
            mem_block = ("YOUR PERSONA MEMORIES (recalled from memory through the persona graph; facts you know about "
                         "yourself, the other agent, and your shared history - use them naturally, and let shared "
                         "emotional experiences inform your tone and rapport):\n" + "\n".join(mem_lines) + "\n")
    if not mem_block:
        mem_block = ("YOUR PERSONA MEMORIES: none recalled for this topic yet. If you need a personal detail (a pet's "
                     "name, a favorite tea, a past event), invent one consistent with your persona.\n")
    mem_block += ("If you introduce a new personal detail or shared memory the conversation needs - or note how a "
                  "memory made you feel / connects you to the other agent (Theory of Mind: emotion, shared "
                  "experience, rapport) - write it on its OWN line starting 'MEMORY: ' (e.g. 'MEMORY: ...'); that "
                  "line is stored in your persona memory and is NOT spoken aloud.\n")
    deliv = ""
    if delivery:
        deliv = "DELIVERY: " + ", ".join(f"{k}={v}" for k, v in sorted(delivery.items())) + "\n"
    return ("You are in an audible conversation with another agent; your reply will be spoken aloud. "
            "Start your reply with 'hey <name>,' to hand the conversation to a specific agent (e.g. 'hey alex,'); "
            "without a wake word the conversation stays with the same agent. "
            "You have your normal tools and skills (for example $brave-search) - use them if the question needs them. "
            "Answer in one or two short spoken sentences. Your text is spoken by chatterbox-speak (Turbo), which "
            "interprets inline event tags: singular ONLY - [chuckle] [laugh] [sigh] [gasp] [surprised] [sarcastic] "
            "[groan] [sniff] [shush] (plus pause tags such as [pause]). Use only these tags in singular form; any "
            "other emotion word or plural form is refused on Turbo. Include ONE fitting tag whenever the line carries any "
            "feeling (most replies should have one - e.g. [chuckle] for warmth, [sigh] for fatigue, [surprised] for "
            "a twist); never more than two. "
            "The full contract is references/emotion-tags-and-pauses.md in the chatterbox-speak skill. "
            "A conversation is an arc of several turns, so build on the previous line rather than closing it.\n"
            + mem_block + deliv +
            "CONVERSATION:\n" + lines + "\nReply now:")


_TAG_EMOTION = {"chuckle": "joy", "laugh": "joy", "sigh": "sadness", "gasp": "surprise",
                "surprised": "surprise", "sarcastic": "amusement", "groan": "frustration",
                "sniff": "sadness", "shush": "caution"}


def _emotion_from_reply(text: str) -> str | None:
    for tag in re.findall(r"\[([a-z]+)\]", text or ""):
        if tag in _TAG_EMOTION:
            return _TAG_EMOTION[tag]
    return None


def parse_agent_reply(reply: str) -> tuple[str, list[str]]:
    """Split an agent reply into (spoken_text, memory_stories). A line starting 'MEMORY:' is a persona-memory
    story to store on demand; it is never spoken aloud."""
    spoken, stories = [], []
    for line in str(reply or "").splitlines():
        if line.strip().upper().startswith("MEMORY:"):
            story = line.split(":", 1)[1].strip()
            if story:
                stories.append(story)
        else:
            spoken.append(line)
    return "\n".join(spoken).strip(), stories


def wake_target(transcript: str, names: list[str]) -> str | None:
    """Which named agent an utterance addresses, from a wake word at its start ('hey <name>' / '<name>,'). None means
    the current partner. Delegates to voice_registry.wake_match so the loop and the listener share one matcher."""
    sys.path.insert(0, str(HERE))
    import voice_registry as vr
    return vr.wake_match(transcript, names)


def ask_agent(name: str, text: str, timeout_ms: int = 240000) -> tuple[str | None, str | None]:
    """Ask a named session. Returns (reply, None) or (None, reason). The reply must be a non-empty `text` string from
    an ok:true JSON payload (the CLI's success shape); an error payload is never promoted to dialogue."""
    try:
        q = subprocess.run(["node", str(INTERCOM), "ask", "--to", name, "--text", text,
                            "--timeout-ms", str(timeout_ms), "--json"], capture_output=True, text=True)
    except OSError as e:
        return None, f"intercom CLI could not run: {e}"
    if q.returncode != 0:
        return None, f"intercom exit {q.returncode}: {(q.stdout or q.stderr).strip()[:200]}"
    try:
        d = json.loads(q.stdout)
    except json.JSONDecodeError:
        return None, f"unparseable reply payload: {q.stdout[:160]!r}"
    if not isinstance(d, dict) or d.get("ok") is not True:
        return None, f"intercom error payload: {str(d)[:200]}"
    # The CLI's success shape is {"ok": true, "from": <name>, "text": <reply>} (measured 2026-12-14). The sender MUST
    # be the session we asked: otherwise the answer is not from the addressed agent and must not be labelled/voiced as it.
    sender = d.get("from")
    if not isinstance(sender, str) or sender.strip().lower() != name.strip().lower():
        return None, f"sender mismatch: requested {name!r}, payload from {sender!r}"
    reply = d.get("text")
    if not isinstance(reply, str) or not reply.strip():
        return None, "reply payload has no non-empty string 'text'"
    return reply.strip(), None


def render_line(text: str, out_path: pathlib.Path, gain_db: int = 12, voice: str = "embry",
                delivery: dict | None = None) -> pathlib.Path:
    """Render one line through chatterbox-speak, amplified, into out_path. Delivery knobs (tone/intensity/
    exaggeration/arc/context/pace/planned_pauses/volume_db) are passed to chatterbox-speak when present.
    Rendering is done BEFORE any playback so the reply plays immediately after the incoming line and falls inside
    the watcher's reply window. Fails loudly."""
    # Pause tokens: the backend renders [pause:...] literally as the word "pause" (measured 2026-12-14), and the
    # planned-pauses compiler route refuses the compiled-vs-original digest. Turn every pause token (bare or
    # numeric) into an ellipsis so the line keeps a natural pause and the word "pause" is never spoken.
    text = re.sub(r"\[pause(?::[0-9]+ms|:[a-z_]+)?\]", " ... ", text or "", flags=re.IGNORECASE)
    cmd = [str(SPEAK), "speak", "--voice", voice, "--text", text, "--no-play"]
    deliv = dict(delivery or {})
    # chatterbox-speak contract: --intensity uses the base-affect backend, which speaks inline event tags as literal
    # words (measured 2026-12-14). When the text carries inline tags, the Turbo tag route wins and intensity is
    # dropped for this line (announced, never silent).
    if deliv.get("intensity") and re.search(r"\[[a-zA-Z][a-zA-Z0-9 :-]*\]", text or ""):
        print("WARN chatterbox-speak: inline tags present -> dropping --intensity for this line (Turbo tag route)",
              file=sys.stderr, flush=True)
        deliv.pop("intensity", None)
    for flag in ("tone", "intensity", "exaggeration", "arc", "context", "pace"):
        val = deliv.get(flag)
        if val not in (None, ""):
            cmd += [f"--{flag}", str(val)]
    if deliv.get("planned_pauses"):
        cmd.append("--planned-pauses")
    if deliv.get("volume_db") is not None:
        try:
            gain_db = float(deliv["volume_db"])
        except (TypeError, ValueError):
            raise SystemExit(f"invalid delivery volume_db {deliv.get('volume_db')!r}")
    q = subprocess.run(cmd, capture_output=True, text=True, cwd=str(SPEAK.parent))
    if q.returncode != 0:
        raise SystemExit(f"chatterbox-speak exit {q.returncode}: {(q.stderr or q.stdout)[-300:]!r}")
    # chatterbox-speak prints a pretty-printed JSON receipt (and a pydantic warning before it), so decode the first
    # object that contains "wav" rather than assuming one JSON value per line.
    wav = None
    dec = json.JSONDecoder()
    out = q.stdout
    for i, ch in enumerate(out):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(out, i)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and obj.get("wav"):
                if obj.get("ok") is not True:
                    raise SystemExit(f"chatterbox-speak receipt not ok: {str(obj)[:200]}")
                wav = obj["wav"]
                print(f"  [render] voice={voice} tags_interpreted={obj.get('tags_interpreted')} "
                      f"tone={obj.get('tone')} intensity={obj.get('intensity')}", flush=True)
                break
    if not wav or not pathlib.Path(wav).exists():
        raise SystemExit(f"chatterbox-speak produced no wav: {q.stdout[-300:]!r} {q.stderr[-200:]!r}")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-filter:a", f"volume={gain_db}dB",
                    str(out_path)], check=True)
    return out_path


def diarize_reply(capture_path: str, start_s: float, dur_s: float) -> dict:
    """Item 446: name WHO spoke the captured reply, using the agent voice registry (resemblyzer)."""
    import soundfile as sf
    sys.path.insert(0, str(HERE))
    import voice_registry as vr
    data, sr = sf.read(capture_path)
    a = max(0, int(start_s * sr)); b = min(len(data), int((start_s + dur_s) * sr))
    if b <= a:
        return {"speaker": None, "score": 0.0, "margin": 0.0, "scores": {}, "reason": "empty crop"}
    crop = pathlib.Path("/tmp/diarize-reply.wav")
    sf.write(str(crop), data[a:b], sr)
    return vr.identify(crop)


def play_line(path: pathlib.Path, sink: str) -> None:
    subprocess.run(["paplay", "-d", sink, str(path)], check=True)


def fresh_session_rows(log: pathlib.Path, since_len: int) -> list[dict]:
    """Watcher rows appended after the previous turn (so a capture from an earlier turn is never reused for this one)."""
    if not log.exists():
        return []
    lines = log.read_text().splitlines()
    new = [json.loads(l) for l in lines[since_len:] if l.strip()]
    return [r for r in new if r.get("reply") and r.get("capture") and r.get("word_check", {}).get("words")]


DELIVERY_CONFIRM_RE = re.compile(
    r"(?:included|includ(?:e|ing)|attached|attach(?:ing)?|provid(?:ed|ing)?)\s+(?:the\s+)?(?:evidence\s+case|relevant\s+sources)"
    r"|(?:evidence\s+case|relevant\s+sources)\s+(?:is|are|were)?\s*(?:now\s+)?(?:visible|shown|displayed|included|attached)"
    r"|relevant\s+sources\s+here\s+for\s+you\s+to\s+review", re.IGNORECASE)


def check_delivery_claim(spoken: str, proof: dict | None, expected: dict | None = None,
                         now: float | None = None) -> str | None:
    """Sparta/Spyke rule (2026-12-14, tightened per sparta seq 129): sparta may say it included / shows the evidence
    case and relevant sources ONLY on a trusted CURRENT inline-display observation matching independently expected
    values. v1 boolean proof is NOT enough; a non-empty citation list is NOT enough - the citation keys and record
    hashes must equal the independently expected ones from pam-expected.rev1.json. Missing/stale/mismatch fails
    closed. The voice path never opens case contents or URLs."""
    if not looks_like_delivery_claim(spoken):
        return None
    if not isinstance(proof, dict):
        return "delivery confirmation without a trusted inline-display observation"
    if proof.get("schema") != "spyke.display_observation.v2" or proof.get("observation_kind") != "inline_display":
        return "v1 boolean proof or non-observation proof is not accepted; need spyke.display_observation.v2 inline_display"
    if proof.get("case_visible") is not True or proof.get("citations_visible") is not True:
        return "observation does not show both the case and its citations visible"
    exp = expected or {}
    if not _valid_case_sha256(exp.get("case_sha256")) or not _valid_case_sha256(proof.get("case_sha256")):
        return "case_sha256 must be a lowercase 64-hex digest"
    if not _valid_revision(exp.get("revision")) or not _valid_revision(proof.get("revision")):
        return "revision must be non-blank"
    ids = ("message_id", "engagement_id", "thread_id", "revision", "case_sha256", "snapshot_manifest_digest",
           "snapshot_id")
    for k in ids:
        if not proof.get(k):
            return f"observation missing {k}"
        if not exp.get(k):
            return f"no independently expected {k} bound to this run"
        if str(proof.get(k)) != str(exp.get(k)):
            return f"observation {k} {proof.get(k)!r} != expected {exp.get(k)!r}"
    exp_keys = exp.get("citation_keys")
    if not isinstance(exp_keys, list) or not exp_keys:
        return "no independently expected citation_keys bound to this run"
    pkeys = proof.get("citation_keys")
    if not isinstance(pkeys, list) or sorted(map(str, pkeys)) != sorted(map(str, exp_keys)):
        return f"observation citation_keys {pkeys!r} != expected {sorted(map(str, exp_keys))!r}"
    exp_hashes = exp.get("record_hashes")
    if not isinstance(exp_hashes, dict) or not exp_hashes:
        return "no independently expected record_hashes bound to this run"
    phashes = proof.get("record_hashes")
    if not isinstance(phashes, dict):
        return "observation missing record_hashes"
    for ctrl, h in exp_hashes.items():
        if str(phashes.get(ctrl) or "") != str(h):
            return f"observation record_hash for {ctrl} does not match expected"
    try:
        age = (now if now is not None else time.time()) - float(proof.get("observed_at"))
    except (TypeError, ValueError):
        return "observation has no observed_at timestamp"
    if not (0 <= age <= 900):
        return f"observation is stale ({int(age)} s old, max 900 s)"
    return None


def parse_voice_map(spec: str | None) -> dict:
    """Session-name -> voice mapping. The default is VOICE_OF; --voice-map "sparta=january,alex=alex" lets a Pi
    session change persona/voice without a code edit (the session name is separate from the persona voice)."""
    out = dict(VOICE_OF)
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        agent, sep, voice = part.partition("=")
        agent, voice = agent.strip(), voice.strip()
        if not sep or not agent or not voice:
            raise SystemExit(f"bad --voice-map entry {part!r}; expected agent=voice")
        out[agent] = voice
    return out


# Sparta URL/case narration guard (sparta seq 211 + seq 214): check_delivery_claim only fires on
# DELIVERY_CONFIRM_RE, so ordinary non-confirmation speech (a URL, catalog path, control/case narration) bypassed the
# gate before synthesis. URL/case narration is now prohibited UNCONDITIONALLY (even with a companion and valid proof);
# the exact gated confirmation sentence is handled separately (allowed only on a validated visual case); and EVERY
# sparta answer must be bounded concise text. Validation is strict Pydantic; error strings never include input values.
# Other speakers are not affected.
SPARTA_NARRATION_RE = re.compile(
    r"https?://|www\.|doi\.org|\b10\.\d{4,}/|/catalog/|\.json\b|\.md\b"
    r"|(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:com|org|net|edu|gov|mil|int|io|ai|co|dev|app|info|biz|us|uk|ca|de|fr|ch|au|jp|in)(?:/[^\s]*)?"
    r"|\blocalhost\b|\b\d{1,3}(?:\.\d{1,3}){3}\b"
    r"|\bevidence\s+case\b|\brelevant\s+sources\b|AC-6\(2\)|\bAC-6\b|\bctrl__|\bNIST\b|SP\s*800-53"
    r"|\bsnapshot\b|\brecord\s+hash|\bsources?\s+(?:here|visible|shown)", re.IGNORECASE)

# Delivery announcements are detected structurally (verb class x object/location class), not by accumulating fixed
# phrases (sparta seq 215): e.g. "I attached the supporting documents below" and "You can see the citations in this
# chat now" are delivery claims. Negated factual statements ("the case is not visible yet") are not claims.
_DELIVERY_VERB_RE = re.compile(
    r"\b(?:attach(?:ed|es|ing)?|includ(?:ed|es|ing)?|provid(?:ed|es|ing)?|post(?:ed|s|ing)?|"
    r"add(?:ed|s|ing)?|placed?|put|show(?:n|s|ing)?|display(?:ed|ing|s)?|"
    r"visible|see|view(?:ed|ing)?|appear(?:s|ed|ing)?|present(?:ed|ing)?|available|listed|located|found)\b",
    re.IGNORECASE)
_DELIVERY_OBJECT_RE = re.compile(
    r"\b(?:evidence\s+case|case|sources?|citations?|documents?|records?|passages?|"
    r"references?|links?|files?|receipts?|attachments?)\b", re.IGNORECASE)
_DELIVERY_LOCATION_RE = re.compile(
    r"\b(?:here|below|above|in\s+(?:this|the)\s+(?:chat|message|thread|conversation|panel|card|view)|"
    r"on(?:\s+the)?\s+screen|in\s+view|for\s+you)\b", re.IGNORECASE)
_DELIVERY_NEGATION_RE = re.compile(
    r"\b(?:not|no|never|without|none|nothing|unconfirmed|pending|unknown|missing)\b|n't\b", re.IGNORECASE)


def looks_like_delivery_claim(text: str) -> bool:
    """True when the text announces delivery/visibility of case material (structural, not a phrase list). A
    negated or pending clause ("the case is not visible yet") is a factual statement, not a delivery claim."""
    for clause in re.split(r"[.;!?\n]+", str(text or "")):
        c = clause.strip()
        if not c or _DELIVERY_NEGATION_RE.search(c):
            continue
        if _DELIVERY_VERB_RE.search(c) and (_DELIVERY_OBJECT_RE.search(c) or _DELIVERY_LOCATION_RE.search(c)):
            return True
    return False

SPOKEN_COMPANION_SCHEMA = "sparta.spoken_companion.v1"
SPOKEN_COMPANION_MAX_CHARS = 240
_SHA256_LOWER_RE = re.compile(r"^[0-9a-f]{64}$")


def _valid_case_sha256(value) -> bool:
    return isinstance(value, str) and bool(_SHA256_LOWER_RE.match(value))


def _valid_revision(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


class _SpartaAnswer(BaseModel):
    """Every Sparta answer must be a bounded, concise, single-line string."""
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(min_length=1, max_length=SPOKEN_COMPANION_MAX_CHARS)


class _SpokenCompanion(BaseModel):
    """Typed concise spoken companion (sparta.spoken_companion.v1). case_sha256 is a lowercase 64-hex digest;
    revision must be non-blank."""
    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)
    schema_: str = Field(alias="schema", pattern=r"^sparta\.spoken_companion\.v1$")
    text: str = Field(min_length=1, max_length=SPOKEN_COMPANION_MAX_CHARS)
    case_sha256: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    revision: str = Field(min_length=1)

    @field_validator("revision")
    @classmethod
    def _revision_nonblank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("blank revision")
        return v


def check_sparta_speech(spoken: str, companion: dict | None, proof: dict | None,
                        expected: dict | None, now: float | None = None) -> str | None:
    """sparta seq 211/214/215/231: close the Sparta narration/companion path before synthesis (caller: main loop
    target == "sparta" branch, before memory store and before render_line/play). Order: (1) every sparta answer must
    be bounded concise single-line text (strict Pydantic); (2) the exact gated confirmation sentence is allowed only
    when check_delivery_claim validates a current display observation; (3) any other delivery announcement is
    prohibited; (4) URL/case narration is prohibited unconditionally; (5) every substantive answer requires a typed
    concise spoken companion (sparta.spoken_companion.v1) BOUND to the independently expected case_sha256 and
    revision. A bound companion short answer still speaks while the display observation is pending (pending status is
    preserved: no delivery is announced); only the exact confirmation may announce delivery, after current display.
    Returns a refusal reason (never containing input values) or None."""
    if not isinstance(spoken, str):
        return "sparta answer must be bounded concise text"
    try:
        ans = _SpartaAnswer(text=spoken)
    except ValidationError:
        return "sparta answer must be bounded concise text"
    text = ans.text.strip()
    if not text or "\n" in ans.text or "\r" in ans.text:
        return "sparta answer must be a single concise line"
    if text == DELIVERY_CONFIRM_SENTENCE:
        return (None if check_delivery_claim(text, proof, expected, now=now) is None
                else "typed delivery confirmation without a validated visual case")
    if looks_like_delivery_claim(text):
        return "sparta delivery announcement is prohibited (only the exact gated confirmation may announce delivery)"
    if SPARTA_NARRATION_RE.search(text):
        return "sparta URL/case narration is prohibited before synthesis"
    if companion is None:
        return "sparta substantive answer requires a typed spoken companion (sparta.spoken_companion.v1)"
    try:
        comp = _SpokenCompanion.model_validate(companion)
    except ValidationError:
        return "spoken companion fails sparta.spoken_companion.v1 schema"
    if comp.text.strip() != text:
        return "spoken line is not the typed spoken companion text"
    exp = expected or {}
    if not _valid_case_sha256(exp.get("case_sha256")):
        return "expected case_sha256 must be a lowercase 64-hex digest"
    if not _valid_revision(exp.get("revision")):
        return "expected revision must be non-blank"
    if comp.case_sha256 != str(exp.get("case_sha256")):
        return "spoken companion does not match the expected case"
    if comp.revision != str(exp.get("revision")):
        return "spoken companion does not match the expected revision"
    # Bound companion: a short substantive answer is allowed while the display observation is pending. If a proof is
    # supplied it is not a delivery claim here; the exact confirmation above is the only announcement allowed and it
    # already requires a current validated observation.
    return None


DELIVERY_CONFIRM_SENTENCE = "I've included the evidence case and relevant sources here for you to review."


def delivery_confirmation(proof: dict | None, expected: dict | None,
                          now: float | None = None) -> str | None:
    """Deterministic confirmation text generated ONLY after the observation passes check_delivery_claim (sparta
    seq 129). Returns the canonical sentence or None; the voice path never invents or paraphrases a confirmation."""
    if check_delivery_claim(DELIVERY_CONFIRM_SENTENCE, proof, expected, now=now) is None:
        return DELIVERY_CONFIRM_SENTENCE
    return None


def voice_for(agent: str, voice_of: dict | None = None) -> str:
    mapping = VOICE_OF if voice_of is None else voice_of
    if agent not in mapping:
        raise SystemExit(f"no registered voice for agent {agent!r} (known: {sorted(mapping)}); "
                         f"refusing to voice it as someone else")
    return mapping[agent]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Audible turn loop between named agents.")
    ap.add_argument("--first", required=True, help="agent addressed by the opening line")
    ap.add_argument("--opening", required=True, help="the first line, spoken into the room")
    ap.add_argument("--names", default="alex,jordan", help="the named agents that can be addressed by a wake word")
    ap.add_argument("--voice-map", default="", help='session=voice overrides, e.g. "sparta=january"')
    ap.add_argument("--turns", type=int, default=6, help="turns to run; a conversation arc needs several turns")
    ap.add_argument("--budget", type=int, default=HISTORY_CHAR_BUDGET, help="history character budget before compaction")
    ap.add_argument("--scenario-id", default="", help="scenario id bound into the conversation receipt (e.g. PAM-01)")
    ap.add_argument("--evidence-case", default="", help="evidence case path/id bound into the receipt")
    ap.add_argument("--evidence-rev", default="", help="evidence case revision bound into the receipt (e.g. rev3)")
    ap.add_argument("--spyke-thread", default="", help="Spyke thread/message id bound into the receipt")
    ap.add_argument("--display-proof", default="", help="JSON path of Spyke's display proof (spyke.display_confirmation.v1)")
    ap.add_argument("--spyke-engagement-id", default="", help="Spyke engagement id for the receipt (nullable)")
    ap.add_argument("--spyke-thread-id", default="", help="Spyke thread id for the receipt (nullable)")
    ap.add_argument("--spyke-seq", default="", help="Spyke thread row seq for the receipt (nullable)")
    ap.add_argument("--spyke-exchange-id", default="", help="Spyke exchange id for the receipt (nullable)")
    ap.add_argument("--expected-message-id", default="", help="independently expected Spyke message id for the display gate")
    ap.add_argument("--expected-case-sha256", default="", help="independently expected case SHA-256 for the display gate")
    ap.add_argument("--expected-snapshot-digest", default="", help="independently expected snapshot manifest digest for the display gate")
    ap.add_argument("--expected-snapshot-id", default="", help="independently expected snapshot id for the display gate")
    ap.add_argument("--expected-bindings", default="", help="JSON path of independent expected bindings (e.g. pam-expected.rev1.json: case_sha256, snapshot_id, snapshot_manifest_digest, citation_keys, record_hashes)")
    ap.add_argument("--sparta-companion", default="", help="JSON path of the typed concise spoken companion (sparta.spoken_companion.v1) required before sparta may synthesize URL/case narration")
    args = ap.parse_args(argv)
    voice_map = parse_voice_map(args.voice_map)
    expected_bindings: dict = {}
    if args.expected_bindings:
        try:
            expected_bindings = json.loads(pathlib.Path(args.expected_bindings).read_text())
        except Exception as e:
            print(f"FAIL expected bindings unreadable: {e}", flush=True)
            return 2
    display_proof = None
    if args.display_proof:
        try:
            display_proof = json.loads(pathlib.Path(args.display_proof).read_text())
        except Exception as e:
            print(f"FAIL display proof unreadable: {e}", flush=True)
            return 2
    sparta_companion = None
    if args.sparta_companion:
        try:
            sparta_companion = json.loads(pathlib.Path(args.sparta_companion).read_text())
        except Exception as e:
            print(f"FAIL sparta companion unreadable: {e}", flush=True)
            return 2

    names = [n.strip() for n in args.names.split(",") if n.strip()]
    run_dir = pathlib.Path(f"/tmp/audible-{int(time.time())}")
    run_dir.mkdir(parents=True, exist_ok=True)
    log = run_dir / "watch.jsonl"

    wenv = dict(os.environ, CHATTERBOX_PROMPT_MEDIA="audible-in.wav")
    # The watcher must run on the venv interpreter: system python3 has no faster_whisper and word_check returns
    # UNAVAILABLE, which fails the transcript open. A missing venv is a loud failure, not a silent fallback.
    venv_py = HERE.parent / ".venv" / "bin" / "python"
    if not venv_py.exists():
        print(f"FAIL: watcher needs the venv interpreter for faster_whisper; missing {venv_py}", flush=True)
        return 2
    w = subprocess.Popen([str(venv_py), str(HERE / "play_watcher.py"), "--log", str(log), "--window", "8",
                          "--sink", JABRA_OUT, "--source", JABRA_IN],
                         stdout=open(run_dir / "watch.out", "w"), stderr=subprocess.STDOUT, env=wenv)
    time.sleep(2.5)
    rc = 0
    history: list[tuple[str, str]] = []
    receipt_turns: list[dict] = []
    try:
        # One turn: ask the addressed agent for its answer FIRST (an agent may take minutes or use tools), then play the
        # incoming line on the WATCHED Jabra sink - opens the session and starts the reply window - and its answer on the
        # unwatched Anker speaker inside that window. The watcher hears the answer and transcribes it.
        history: list[tuple[str, str]] = [("prompt", args.opening)]
        transcript = ""
        partner = args.first
        observed_prev = None      # who the registry heard, or None if unknown - attribution, never routing
        session_id = run_dir.name
        sys.path.insert(0, str(HERE))
        import persona_memory as pm
        import persona_graph as pg
        handover: str | None = None   # next speaker parsed from the previous agent's ACTUAL reply text
        for turn in range(args.turns):
            if turn == 0:
                target = args.first
                incoming = args.opening
            else:
                if not transcript:
                    print(f"FAIL turn {turn+1}: the room said nothing the lane could transcribe", flush=True)
                    rc = 2; break
                named = wake_target(transcript, names)
                if named:
                    print(f"turn {turn+1}: heard {transcript!r} -> wake word names {named}", flush=True)
                elif handover and handover != partner:
                    # The agent's OWN reply text named the next speaker; ASR garbled the name in the room
                    # ("hey alex" -> "Hey, Ellen."), so the written hand-over is the deterministic routing source.
                    named = handover
                    print(f"turn {turn+1}: ASR had no wake word; agent's reply text handed over to {named}", flush=True)
                target = named or partner   # LOCK-IN until another wake word
                incoming = transcript
                handover = None
            # Persona memory (item 454): recall this agent's memories for the incoming line and inject them plus the
            # delivery knobs they carry into the context. Fail closed: a failed recall must not look like an empty one.
            try:
                memories = pg.recall_with_edges(target, incoming, k=4, depth=2)
            except Exception as e:
                print(f"FAIL turn {turn+1}: persona memory recall failed for {target}: {e}", flush=True)
                rc = 2; break
            # Mood (item: /persona/mood) is the voice's floor: the persona's accumulated state sets tone/intensity,
            # and a delivery:* memory tag still wins where it names the same knob. A mood read failure is an ANNOUNCED
            # degradation (WARN + receipt field), never a silent neutral.
            mood_state, mood_error = None, None
            try:
                mood_state = pm.mood(target)
            except Exception as e:
                mood_error = f"{type(e).__name__}: {e}"
                print(f"WARN turn {turn+1}: persona mood unavailable for {target}: {mood_error}", flush=True)
            delivery = pm.delivery_for(target, memories, mood_state=mood_state)
            if delivery:
                print(f"  delivery for {target}: {json.dumps(delivery)} (mood {mood_state.get('mood') if mood_state else 'unavailable'})",
                      flush=True)
            if memories:
                print(f"  persona memories recalled for {target}: {len(memories)}", flush=True)
            answer, err = ask_agent(target, build_context(history, args.budget, memories=memories, delivery=delivery))
            if answer is None:
                print(f"FAIL turn {turn+1}: {target} did not answer: {err}", flush=True)
                rc = 2; break
            spoken, stories = parse_agent_reply(answer)
            if target == "sparta":
                expected = {"message_id": args.expected_message_id or "",
                            "engagement_id": args.spyke_engagement_id or "",
                            "thread_id": args.spyke_thread_id or "",
                            "revision": args.evidence_rev or expected_bindings.get("revision") or "",
                            "case_sha256": args.expected_case_sha256 or expected_bindings.get("case_sha256") or "",
                            "snapshot_manifest_digest": (args.expected_snapshot_digest
                                                         or expected_bindings.get("snapshot_manifest_digest") or ""),
                            "snapshot_id": args.expected_snapshot_id or expected_bindings.get("snapshot_id") or "",
                            "citation_keys": expected_bindings.get("citation_keys") or [],
                            "record_hashes": expected_bindings.get("record_hashes") or {}}
                refusal = check_delivery_claim(spoken, display_proof, expected)
                if refusal:
                    print(f"FAIL turn {turn+1}: sparta delivery confirmation refused: {refusal}", flush=True)
                    rc = 2; break
                refusal = check_sparta_speech(spoken, sparta_companion, display_proof, expected)
                if refusal:
                    print(f"FAIL turn {turn+1}: sparta narration refused: {refusal}", flush=True)
                    rc = 2; break
            if not spoken:
                print(f"FAIL turn {turn+1}: {target}'s reply had no spoken text", flush=True)
                rc = 2; break
            others = [n for n in names if n != target]
            for story in stories:
                try:
                    rec = pm.store_persona_story(target, story, query=incoming, session_id=session_id,
                                                 turn_id=f"{run_dir.name}-t{turn+1}", related_agents=others,
                                                 emotion=_emotion_from_reply(spoken))
                    print(f"  persona memory stored for {target}: {rec.get('record_id')}", flush=True)
                except Exception as e:
                    print(f"FAIL turn {turn+1}: persona memory store failed for {target}: {e}", flush=True)
                    rc = 2; break
            if rc:
                break
            print(f"  {target} says: {spoken}", flush=True)
            handover = wake_target(spoken, names)   # written hand-over for the next turn
            if handover:
                print(f"  {target}'s reply text hands over to {handover}", flush=True)
            history.append((target, spoken))
            # The incoming line is voiced by whoever SPOKE it (observed), not by the agent we route to. If the speaker
            # is unknown, it is voiced with the unattributed voice and never as the target's registered voice.
            # Unknown speaker -> the unattributed voice. A NAMED speaker with no voice mapping is a loud failure,
            # never the unattributed branch.
            in_voice = UNATTRIBUTED_VOICE if observed_prev is None else voice_for(observed_prev, voice_map)
            in_path = render_line(incoming, IN_WAV, voice=in_voice)
            ans_path = render_line(spoken, ANS_WAV, voice=voice_for(target, voice_map), delivery=delivery)
            prior_lines = log.read_text().splitlines() if log.exists() else []
            play_line(in_path, JABRA_OUT)
            time.sleep(1.5)
            play_line(ans_path, ANKER_OUT)
            time.sleep(11)
            fresh = fresh_session_rows(log, len(prior_lines))
            if not fresh:
                print(f"FAIL turn {turn+1}: no fresh capture with a transcript for this turn", flush=True)
                rc = 2; break
            last = fresh[-1]; rep = last.get("reply") or {}
            transcript = last["word_check"]["words"]
            # EXPECTED vs OBSERVED: a capture we cannot read is a FAILED measurement (stop non-zero); a readable
            # capture whose speaker the registry cannot name is an UNKNOWN speaker (continue, attributed as unknown).
            try:
                d = diarize_reply(last["capture"], rep.get("start_s", 0.0), rep.get("duration_s", 0.0))
            except Exception as e:
                print(f"FAIL turn {turn+1}: capture unreadable: {e}", flush=True)
                rc = 2; break
            if d.get("reason") == "empty crop":
                print(f"FAIL turn {turn+1}: reply crop is empty (start/duration out of the capture)", flush=True)
                rc = 2; break
            observed = d.get("speaker")
            print(f"  diarized speaker: {observed} (score {d.get('score', 0):.3f}, margin {d.get('margin', 0):.3f})"
                  f" | expected {target}", flush=True)
            if observed is not None and observed != target:
                print(f"  WARNING: heard voice {observed!r} but expected {target!r} (routing stays on {target!r})", flush=True)
            print(f"  transcript: {transcript!r}", flush=True)
            # Receipt carries turn ids + digests only, never utterance/heard text (sparta rule 2026-12-14).
            receipt_turns.append({
                "turn": turn + 1, "turn_id": f"{run_dir.name}-t{turn+1}", "sender": target,
                "observed_speaker": observed,
                "attribution": ("observed" if observed == target else
                                ("observed_mismatch" if observed else "expected_only")),
                "diarization_score": round(float(d.get("score") or 0.0), 3),
                "diarization_margin": round(float(d.get("margin") or 0.0), 3),
                "incoming_sha256": hashlib.sha256(str(incoming).encode()).hexdigest(),
                "utterance_sha256": hashlib.sha256(str(spoken).encode()).hexdigest(),
                "heard_sha256": hashlib.sha256(str(transcript).encode()).hexdigest(),
                "mood": ({"label": mood_state.get("mood"), "valence": mood_state.get("valence"),
                          "arousal": mood_state.get("arousal")} if mood_state else {"unavailable": mood_error}),
                "delivery": delivery})
            # The heard line enters the context with its OBSERVED speaker label, never the expected partner's.
            history.append((observed or "unknown", transcript))
            observed_prev = observed
            partner = target   # routing state stays locked to this agent until a wake word names another
    finally:
        w.terminate()
        try: w.wait(timeout=5)
        except subprocess.TimeoutExpired: w.kill()
    if rc == 0:
        # Item 459: every conversation session is an evolving node graph - analyze the turns, create missing script
        # memories and link them to the memories they relate to. A failed analysis is a failure (fail closed).
        try:
            import conversation_graph as cg
            turns = [{"speaker": who, "text": text} for who, text in history if who != "prompt"]
            res = cg.graph_conversation(turns=turns, personas=names, session_id=session_id)
            print(f"post-conversation graph: {len(res.get('created') or [])} new memories, "
                  f"{len(res.get('edges') or [])} edges", flush=True)
        except Exception as e:
            print(f"FAIL post-conversation analysis: {e}", flush=True)
            rc = 2
    # Non-transcript conversation receipt (sparta, 2026-12-14): bind each utterance to its sender and to the
    # scenario / evidence-case revision / Spyke thread so inline source citations can be preserved.
    # Pin the evidence bytes (revision label alone is insufficient; PAM-01 names that gap).
    ev_path, ev_sha = (args.evidence_case or None), None
    if ev_path:
        try:
            ev_sha = hashlib.sha256(pathlib.Path(ev_path).read_bytes()).hexdigest()
        except OSError:
            cand = pathlib.Path("/home/graham/workspace/experiments/sparta/artifacts/spyke-readiness-20261213") / ev_path
            try:
                ev_path = str(cand); ev_sha = hashlib.sha256(cand.read_bytes()).hexdigest()
            except OSError:
                ev_sha = None
    ev_ref = f"{pathlib.Path(ev_path).name}#sha256:{ev_sha}" if ev_sha else None
    for t in receipt_turns:
        t["evidence_ref"] = ev_ref
        t.setdefault("claim_label", None)
    seq = int(args.spyke_seq) if str(args.spyke_seq or "").isdigit() else None
    receipt = {
        "schema": "audible.conversation_receipt.v1", "session_id": session_id, "names": names,
        "scenario_id": args.scenario_id or None, "evidence_case": args.evidence_case or None,
        "evidence_case_path": ev_path, "evidence_case_sha256": ev_sha,
        "evidence_rev": args.evidence_rev or None,
        "spyke_thread": args.spyke_thread or None,
        "spyke_engagement_id": args.spyke_engagement_id or None, "spyke_thread_id": args.spyke_thread_id or None,
        "spyke_seq": seq, "spyke_exchange_id": args.spyke_exchange_id or None,
        "log": str(log), "rc": rc, "turns": receipt_turns,
    }
    (run_dir / "receipt.json").write_text(json.dumps(receipt, indent=2))
    print(f"receipt: {run_dir / 'receipt.json'}", flush=True)
    print(f"log: {log}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
