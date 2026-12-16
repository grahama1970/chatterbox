#!/usr/bin/env python3
"""Item 447: the unified listener - one process that hears a recording and says who spoke and who is addressed.

Today the ear is spread over play_watcher.py (transcribe), voice_registry.py (who spoke) and audible_exchange.py (route
by wake word). This puts them behind one command: segment by speaker, transcribe each turn, and route a wake word
("hey alex" / "jordan,") to the agent it names. It is the file-mode core; a live-mic daemon that keeps the conversation
state across turns is the next step.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def listen_file(wav_path: str | pathlib.Path, registry: dict | None = None) -> list[dict]:
    """Speaker-segmented transcript of a wav: [{start_s, end_s, speaker, score, words, addressed_to}]."""
    import play_watcher as pw
    import voice_registry as vr
    reg = registry if registry is not None else vr.load_or_enroll()
    out = []
    for seg in vr.diarize_file(wav_path, reg):
        dur = max(0.1, seg["end_s"] - seg["start_s"])
        wc = pw.word_check(str(wav_path), seg["start_s"], dur)
        verdict = wc.get("verdict")
        # fail closed: an ASR step that could not run (UNAVAILABLE) must stop the listener, even if another segment
        # transcribed fine. NO_SPEECH is a valid result (silence in that segment) and is kept with empty words.
        if verdict not in ("SPEECH", "NO_SPEECH"):
            raise SystemExit(f"FAIL: ASR {verdict} for {seg.get('start_s')}-{seg.get('end_s')} s: {wc.get('error') or wc}")
        words = wc.get("words") or ""
        out.append({**seg, "verdict": verdict, "words": words, "addressed_to": vr.wake_routes(words, reg)})
    return out


def record(source: str, seconds: int, out_wav: pathlib.Path) -> pathlib.Path:
    """Capture `seconds` of 44.1 kHz mono audio from the source into out_wav. Fails loudly on a recorder error."""
    if out_wav.exists():
        out_wav.unlink()
    # 44100 Hz like the watcher's captures: faster-whisper's PyAV decode fails on the 16 kHz parec wav here
    # (PatchWelcomeError, measured 2026-12-14); 44.1 kHz transcribes cleanly.
    q = subprocess.run(["timeout", str(seconds), "parec", "--device", source, "--format=s16le", "--rate=44100",
                        "--channels=1", "--file-format=wav", str(out_wav)], capture_output=True, text=True)
    # `timeout` returns 124 when the window ends normally; any other non-zero is a recorder failure and must stop us.
    if q.returncode not in (0, 124):
        raise SystemExit(f"capture from {source} failed: exit {q.returncode} {q.stderr[-200:]!r}")
    if not out_wav.exists() or out_wav.stat().st_size < 1000:
        raise SystemExit(f"capture from {source} produced no audio at {out_wav}")
    return out_wav


def live(source: str = "", seconds: int = 8, turns: int = 1, budget: int = 4000, speak_replies: bool = True,
         human: str = "") -> list[dict]:
    """Item 447: the listener as ONE process. Record a window, split it by speaker, transcribe, route a wake word to
    the named agent via intercom, speak its answer in its own voice, and keep the conversation history. Item 458:
    when `human` is named, an unregistered voice in the room (diarization speaker None) is attributed to that human
    speaker instead of 'unknown'; registered agent voices keep their labels."""
    import audible_exchange as ax
    import voice_registry as vr
    source = source or ax.JABRA_IN
    reg = vr.load_or_enroll()
    history: list[tuple[str, str]] = []
    out: list[dict] = []
    heard_any = False
    for i in range(turns):
        wav = pathlib.Path(f"/tmp/unified-listen-{i}.wav")
        record(source, seconds, wav)
        for r in listen_file(wav, reg):
            if not r.get("words"):
                continue
            out.append(r); heard_any = True
            print(json.dumps({"heard": r}), flush=True)
            history.append((r["speaker"] or (human or "unknown"), r["words"]))
            target = r.get("addressed_to")
            if not target:
                continue
            ans, err = ax.ask_agent(target, ax.build_context(history, budget))
            if ans is None:
                # fail closed: an addressed agent that did not answer (or a mismatched sender) stops the listener.
                raise SystemExit(f"FAIL: addressed agent {target!r} did not answer: {err}")
            spoken, stories = ax.parse_agent_reply(ans)
            if not spoken:
                raise SystemExit(f"FAIL: addressed agent {target!r} returned no spoken text")
            if stories:
                import persona_memory as pm
                for story in stories:
                    pm.store_persona_story(target, story, query=r.get("words") or "", session_id="unified-listen",
                                           turn_id=f"unified-listen-{i}")
            rec = {"answer_from": target, "text": spoken}
            out.append(rec); print(json.dumps({"answer": rec}), flush=True)
            history.append((target, spoken))
            if speak_replies:
                # A render/play failure is a failure: let SystemExit propagate (non-zero exit), never a logged no-op.
                p = ax.render_line(spoken, ax.ANS_WAV, voice=ax.voice_for(target))
                ax.play_line(p, ax.ANKER_OUT)
    if not heard_any:
        raise SystemExit("FAIL: the listener heard no transcribable speech in the recording window")
    return out


def _norm_words(text: str) -> list[str]:
    import re
    return re.sub(r"[^a-z0-9 ]", " ", (text or "").lower()).split()


def is_echo(words: str, answer: str) -> bool:
    """True when `words` is a contiguous fragment of our own last spoken answer (the room mic hearing our TTS)."""
    w, a = _norm_words(words), _norm_words(answer)
    if not w or not a:
        return False
    n = len(w)
    return any(a[i:i + n] == w for i in range(len(a) - n + 1))


def collapse_overlapping(rows: list[dict]) -> list[dict]:
    """Drop the double-representation of one utterance when adjacent diarization windows disagree on the speaker and
    overlap in time (measured 2026-12-14: 'Hey Jordan.' 0.0-1.5 speaker None and 'Hey Jordan, what do you think
    about the kettle?' 0.75-3.0 speaker alex were both routed to jordan). Where two rows overlap, keep the one with
    more words (the fuller sentence)."""
    out: list[dict] = []
    for r in sorted([x for x in rows if x.get("words")], key=lambda x: x.get("start_s", 0.0)):
        if out and r.get("start_s", 0.0) < out[-1].get("end_s", 0.0):
            # Overlap alone is NOT duplication: two different utterances can overlap in time. Collapse only when one
            # row's words are a fragment of the other's (the same spoken line represented twice).
            prev = out[-1]
            if is_echo(prev["words"], r["words"]) or is_echo(r["words"], prev["words"]):
                if len(_norm_words(r["words"])) >= len(_norm_words(prev["words"])):
                    out[-1] = r
                continue
            # distinct utterances that merely overlap: keep both
        out.append(r)
    return out


def serve(source: str = "", seconds: int = 8, max_windows: int | None = None, budget: int = 4000,
          speak_replies: bool = True, partner: str | None = None, state_path: str | None = None,
          session_id: str | None = None, human: str = "", ask_unknown: bool = False) -> dict:
    """Item 451: the unified listener as a background daemon. Window after window: record from the mic, diarize +
    transcribe, route a wake word (or the locked partner) to that agent, speak the answer in its own voice, and keep
    the conversation state across windows. Skips duplicate utterances and echoes of its own last answer. Item 458:
    when `human` is named, an unregistered voice in the room is attributed to that human speaker (not 'unknown')."""
    import audible_exchange as ax
    import voice_registry as vr
    source = source or ax.JABRA_IN
    reg = vr.load_or_enroll()
    history: list[tuple[str, str]] = []
    am = None
    if session_id:
        # Item 452: seed the conversation from memory's agent_conversations (durable across daemon restarts).
        import audible_memory as am
        prior = am.read_turns(session_id).get("turns") or []
        history = [(t.get("speaker") or "unknown", t.get("text") or "") for t in prior if t.get("text")]
    import uuid
    run_tag = uuid.uuid4().hex[:12]   # per-run unique: epoch seconds can collide across two runs in the same second
    seen: set[str] = set()
    stats = {"windows": 0, "heard": 0, "answered": 0, "skipped_duplicate": 0, "skipped_echo": 0}
    last_answer = ""
    prompted_unknown = False       # item 462: ask "who am I speaking with?" once for an unrecognized voice
    await_identify = False
    w = 0

    def log(rec: dict) -> None:
        print(json.dumps(rec), flush=True)
        if state_path:
            with open(state_path, "a") as f:
                f.write(json.dumps(rec) + "\n")

    while max_windows is None or w < max_windows:
        wav = pathlib.Path(f"/tmp/unified-daemon-{w}.wav")
        record(source, seconds, wav)
        stats["windows"] += 1
        try:
            rows = collapse_overlapping(listen_file(wav, reg))
        finally:
            # A window WAV is ~318 MB/hour of recording; never leave it behind on success or failure.
            try:
                wav.unlink()
            except FileNotFoundError:
                pass
        for r in rows:
            words = (r.get("words") or "").strip()
            if not words:
                continue
            key = " ".join(_norm_words(words))
            if key in seen:
                stats["skipped_duplicate"] += 1
                continue
            seen.add(key)
            if len(seen) > 2000:            # bounded memory for a long-running daemon
                seen.pop(next(iter(seen)))
            if last_answer and is_echo(words, last_answer):
                stats["skipped_echo"] += 1
                log({"echo_skipped": words})
                continue
            stats["heard"] += 1
            log({"heard": r})
            speaker_lbl = r.get("speaker") or (human or "unknown")
            if r.get("speaker") is None and not human and await_identify:
                claimed = vr.claim_speaker(words, reg)
                await_identify = False
                if claimed:
                    speaker_lbl = claimed
                    stats["identified"] = stats.get("identified", 0) + 1
                    log({"identified": {"speaker": claimed, "from": words}})
            elif (ask_unknown and r.get("speaker") is None and not human and not prompted_unknown
                  and not r.get("addressed_to")):
                prompted_unknown = True
                await_identify = True
                who = partner or "alex"
                q = "Who am I speaking with?"
                stats["asked_who"] = stats.get("asked_who", 0) + 1
                log({"ask": {"from": who, "text": q}})
                history.append((who, q))
                if speak_replies:
                    p = ax.render_line(q, ax.ANS_WAV, voice=ax.voice_for(who))
                    ax.play_line(p, ax.ANKER_OUT)
                    last_answer = q
                continue
            history.append((speaker_lbl, words))
            if am is not None:
                am.append_turn(session_id, speaker_lbl, words, turn_id=f"{run_tag}-w{w}-h{len(history)}")
            named = r.get("addressed_to")
            if named:
                partner = named            # wake word switches AND locks the partner
            target = named or partner
            if not target:
                continue                   # nobody addressed yet: keep listening
            ans, err = ax.ask_agent(target, ax.build_context(history, budget))
            if ans is None:
                raise SystemExit(f"FAIL: addressed agent {target!r} did not answer: {err}")
            spoken, stories = ax.parse_agent_reply(ans)
            if not spoken:
                raise SystemExit(f"FAIL: addressed agent {target!r} returned no spoken text")
            if stories:
                import persona_memory as pm
                for story in stories:
                    pm.store_persona_story(target, story, query=words, session_id=session_id,
                                           turn_id=f"{run_tag}-w{w}-m{len(history)}")
            stats["answered"] += 1
            history.append((target, spoken))
            log({"answer_from": target, "text": spoken})
            if am is not None:
                am.append_turn(session_id, target, spoken, turn_id=f"{run_tag}-w{w}-a{len(history)}")
            if speak_replies:
                p = ax.render_line(spoken, ax.ANS_WAV, voice=ax.voice_for(target))
                ax.play_line(p, ax.ANKER_OUT)
                # only a reply that actually played can be echoed back by the room; a text-only reply is not "heard"
                last_answer = spoken
        w += 1
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Unified listener: speaker-segmented transcript with wake-word routing.")
    ap.add_argument("--wav", help="file mode: a recording to diarize/transcribe")
    ap.add_argument("--live", action="store_true", help="live mode: record from the mic and route wake words")
    ap.add_argument("--daemon", action="store_true", help="daemon mode: continuous windows with conversation state")
    ap.add_argument("--max-windows", type=int, default=0, help="daemon: stop after N windows (0 = run until killed)")
    ap.add_argument("--state", default=None, help="daemon: JSONL ledger path")
    ap.add_argument("--session-id", default=None, help="daemon: memory conversation session id (seed + persist turns)")
    ap.add_argument("--source", default="", help="capture source (default: the Jabra mic)")
    ap.add_argument("--seconds", type=int, default=8)
    ap.add_argument("--turns", type=int, default=1)
    ap.add_argument("--registry", default=None)
    ap.add_argument("--human", default="", help="item 458: name for an unregistered human voice in the room (e.g. graham); default keeps 'unknown'")
    ap.add_argument("--ask-unknown", action="store_true", help="item 462: daemon asks an unrecognized voice 'Who am I speaking with?' once")
    a = ap.parse_args(argv)
    import voice_registry as vr
    if a.daemon:
        stats = serve(source=a.source, seconds=a.seconds,
                      max_windows=(a.max_windows or None), state_path=a.state, session_id=a.session_id,
                      human=a.human, ask_unknown=a.ask_unknown)
        print(json.dumps({"stats": stats}), flush=True)
        return 0
    if a.live:
        live(source=a.source, seconds=a.seconds, turns=a.turns, human=a.human)
        return 0
    if not a.wav:
        ap.error("give --wav or --live")
    reg = vr.load_or_enroll(pathlib.Path(a.registry)) if a.registry else vr.load_or_enroll()
    for row in listen_file(a.wav, reg):
        print(json.dumps(row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
