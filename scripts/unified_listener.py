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


def live(source: str = "", seconds: int = 8, turns: int = 1, budget: int = 4000, speak_replies: bool = True) -> list[dict]:
    """Item 447: the listener as ONE process. Record a window, split it by speaker, transcribe, route a wake word to
    the named agent via intercom, speak its answer in its own voice, and keep the conversation history."""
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
            history.append((r["speaker"] or "unknown", r["words"]))
            target = r.get("addressed_to")
            if not target:
                continue
            ans, err = ax.ask_agent(target, ax.build_context(history, budget))
            if ans is None:
                # fail closed: an addressed agent that did not answer (or a mismatched sender) stops the listener.
                raise SystemExit(f"FAIL: addressed agent {target!r} did not answer: {err}")
            rec = {"answer_from": target, "text": ans}
            out.append(rec); print(json.dumps({"answer": rec}), flush=True)
            history.append((target, ans))
            if speak_replies:
                # A render/play failure is a failure: let SystemExit propagate (non-zero exit), never a logged no-op.
                p = ax.render_line(ans, ax.ANS_WAV, voice=ax.voice_for(target))
                ax.play_line(p, ax.ANKER_OUT)
    if not heard_any:
        raise SystemExit("FAIL: the listener heard no transcribable speech in the recording window")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Unified listener: speaker-segmented transcript with wake-word routing.")
    ap.add_argument("--wav", help="file mode: a recording to diarize/transcribe")
    ap.add_argument("--live", action="store_true", help="live mode: record from the mic and route wake words")
    ap.add_argument("--source", default="", help="capture source (default: the Jabra mic)")
    ap.add_argument("--seconds", type=int, default=8)
    ap.add_argument("--turns", type=int, default=1)
    ap.add_argument("--registry", default=None)
    a = ap.parse_args(argv)
    import voice_registry as vr
    if a.live:
        live(source=a.source, seconds=a.seconds, turns=a.turns)
        return 0
    if not a.wav:
        ap.error("give --wav or --live")
    reg = vr.load_or_enroll(pathlib.Path(a.registry)) if a.registry else vr.load_or_enroll()
    for row in listen_file(a.wav, reg):
        print(json.dumps(row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
