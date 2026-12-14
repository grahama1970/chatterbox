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
import json
import os
import pathlib
import re
import subprocess
import sys
import time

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
VOICE_OF = {"alex": "alex", "jordan": "jordan"}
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


def build_context(history: list[tuple[str, str]], budget: int = HISTORY_CHAR_BUDGET) -> str:
    """The conversation so far, compacted, for the addressed agent. It may use its normal tools."""
    kept = compact_history(history, budget)
    lines = "\n".join(f"  {who}: {text}" for who, text in kept)
    return ("You are in an audible conversation with another agent; your reply will be spoken aloud. "
            "Start your reply with 'hey <name>,' to hand the conversation to a specific agent (e.g. 'hey alex,'); "
            "without a wake word the conversation stays with the same agent. "
            "You have your normal tools and skills (for example $brave-search) - use them if the question needs them. "
            "Answer in one or two short spoken sentences, plain text.\nCONVERSATION:\n" + lines + "\nReply now:")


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


def render_line(text: str, out_path: pathlib.Path, gain_db: int = 12, voice: str = "embry") -> pathlib.Path:
    """Render one line through chatterbox-speak, amplified, into out_path. Rendering is done BEFORE any playback so the
    reply plays immediately after the incoming line and falls inside the watcher's reply window. Fails loudly."""
    q = subprocess.run([str(SPEAK), "speak", "--voice", voice, "--text", text, "--no-play"],
                       capture_output=True, text=True, cwd=str(SPEAK.parent))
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
                wav = obj["wav"]; break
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


def voice_for(agent: str) -> str:
    if agent not in VOICE_OF:
        raise SystemExit(f"no registered voice for agent {agent!r} (known: {sorted(VOICE_OF)}); "
                         f"refusing to voice it as someone else")
    return VOICE_OF[agent]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Audible turn loop between named agents.")
    ap.add_argument("--first", required=True, help="agent addressed by the opening line")
    ap.add_argument("--opening", required=True, help="the first line, spoken into the room")
    ap.add_argument("--names", default="alex,jordan", help="the named agents that can be addressed by a wake word")
    ap.add_argument("--turns", type=int, default=2)
    ap.add_argument("--budget", type=int, default=HISTORY_CHAR_BUDGET, help="history character budget before compaction")
    args = ap.parse_args(argv)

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
    try:
        # One turn: ask the addressed agent for its answer FIRST (an agent may take minutes or use tools), then play the
        # incoming line on the WATCHED Jabra sink - opens the session and starts the reply window - and its answer on the
        # unwatched Anker speaker inside that window. The watcher hears the answer and transcribes it.
        history: list[tuple[str, str]] = [("prompt", args.opening)]
        transcript = ""
        partner = args.first
        observed_prev = None      # who the registry heard, or None if unknown - attribution, never routing
        incoming_voice = voice_for(args.first)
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
                target = named or partner   # LOCK-IN until another wake word
                incoming = transcript
            answer, err = ask_agent(target, build_context(history, args.budget))
            if answer is None:
                print(f"FAIL turn {turn+1}: {target} did not answer: {err}", flush=True)
                rc = 2; break
            print(f"  {target} says: {answer}", flush=True)
            history.append((target, answer))
            # The incoming line is voiced by whoever SPOKE it (observed), not by the agent we route to. If the speaker
            # is unknown, it is voiced with the unattributed voice and never as the target's registered voice.
            # Unknown speaker -> the unattributed voice. A NAMED speaker with no voice mapping is a loud failure,
            # never the unattributed branch.
            in_voice = UNATTRIBUTED_VOICE if observed_prev is None else voice_for(observed_prev)
            in_path = render_line(incoming, IN_WAV, voice=in_voice)
            ans_path = render_line(answer, ANS_WAV, voice=voice_for(target))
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
            # The heard line enters the context with its OBSERVED speaker label, never the expected partner's.
            history.append((observed or "unknown", transcript))
            observed_prev = observed
            partner = target   # routing state stays locked to this agent until a wake word names another
    finally:
        w.terminate()
        try: w.wait(timeout=5)
        except subprocess.TimeoutExpired: w.kill()
    print(f"log: {log}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
