#!/usr/bin/env python3
"""Rehearse the capture -> detect -> row chain with a SYNTHETIC reply, and say honestly what came back (item 400).

Why this exists: every other item made the lane report better, but nothing had ever shown the chain measuring a reply
end to end. The one reply_measured row in the log predates the drill and is not attributed to it, so a break between
capture and classification would look exactly like the present state: zero measured replies.

How it works, and why it is built this way (all measured on this workstation 2026-12-13):
  * the watcher treats ANY pactl sink-input event as "a playback". Publishing a synthetic reply to a sink therefore
    makes it indistinguishable from the render - the first two rehearsal attempts were merged into one playback
    ("playback ended at 7.91s" while the reply was still playing).
  * so the prompt is played to a null sink (that is what the watcher needs to see) while the reply is fed as raw PCM
    into a module-pipe-source, which arrives as microphone audio with no sink-input event.

Verdicts, and the rule that keeps this from faking evidence:
  MEASURED      the detector reported a voiced run after playback, inside the gap tolerance.
  REFUSED       the detector refused, and the capture nonetheless contained speech above the bar after playback end.
                That is a real finding about the detector, not about the speaker.
  INCONCLUSIVE  the capture held no speech after playback, so nothing was tested (rig problem, not a result).
Every row written during a rehearsal carries rehearsal=true and is excluded from every rate (item 400b), so a
synthetic success can never be read as a human reply.

    python3 scripts/rehearsal.py [--line "..."] [--reply "..."] [--json] [--keep-modules]
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave

HERE = pathlib.Path(__file__).resolve().parent
PY = sys.executable
BAR = 0.003          # reaction_capture.ABS_FLOOR_RMS: the bar the detector used on every live capture tonight


def sh(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def load_module(module: str, *args: str) -> str | None:
    r = sh(["pactl", "load-module", module, *args])
    return r.stdout.strip() if r.returncode == 0 else None


def speak(text: str, path: pathlib.Path) -> bool:
    return sh(["espeak-ng", "-w", str(path), text]).returncode == 0


def runs_above(path: pathlib.Path, bar: float = BAR) -> list[dict]:
    """The capture's own answer to 'was there speech, and when' - independent of the detector's bookkeeping."""
    with wave.open(str(path)) as w:
        n, sr = w.getnframes(), w.getframerate()
        raw = w.readframes(n)
    frames = struct.unpack("<%dh" % (len(raw) // 2), raw)
    step = max(1, sr // 100)
    levels = [math.sqrt(sum(v * v for v in frames[i:i + step]) / step) / 32768.0
              for i in range(0, len(frames) - step, step)]
    out, start = [], None
    for i, level in enumerate(levels):
        if level >= bar and start is None:
            start = i / 100.0
        elif level < bar and start is not None:
            out.append({"start_s": round(start, 2), "end_s": round(i / 100.0, 2),
                        "peak": round(max(levels[int(start * 100):i] or [0.0]), 4)})
            start = None
    if start is not None:
        out.append({"start_s": round(start, 2), "end_s": round(len(levels) / 100.0, 2),
                    "peak": round(max(levels[int(start * 100):] or [0.0]), 4)})
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--line", default="The kettle is on the counter and the tea is ready")
    ap.add_argument("--reply", default="Yes it is, I just put it on")
    ap.add_argument("--keep-modules", action="store_true", help="leave the virtual devices loaded (for debugging)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    for tool in ("pactl", "paplay", "espeak-ng"):
        if shutil.which(tool) is None:
            raise SystemExit(f"{tool} is required for a rehearsal and is not installed")
    ffmpeg = shutil.which("ffmpeg")

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="cbx-rehearsal-"))
    log = tmp / "rehearsal.jsonl"
    prompt_wav, reply_wav = tmp / "prompt.wav", tmp / "reply.wav"
    if not speak(args.line, prompt_wav) or not speak(args.reply, reply_wav):
        raise SystemExit("espeak-ng could not write the rehearsal clips")

    sink_mod = load_module("module-null-sink", "sink_name=cbx_rehearsal")
    pipe_path = tmp / "reply.pipe"
    pipe_mod = load_module("module-pipe-source", f"source_name=cbx_pipe_mic", f"file={pipe_path}",
                           "format=s16le", "rate=48000", "channels=1")
    if not sink_mod or not pipe_mod:
        raise SystemExit("could not create the virtual devices (pactl load-module failed)")
    modules = [m for m in (pipe_mod, sink_mod) if m]

    watcher = None
    try:
        reply_raw = tmp / "reply.raw"
        if ffmpeg:
            sh([ffmpeg, "-y", "-loglevel", "error", "-i", str(reply_wav), "-ar", "48000", "-ac", "1",
                "-f", "s16le", str(reply_raw)])
        if not reply_raw.exists() or reply_raw.stat().st_size == 0:
            raise SystemExit("could not convert the reply clip to the pipe's PCM format")

        env = {**subprocess.os.environ, "CHATTERBOX_REHEARSAL": "1"}
        watcher = subprocess.Popen([PY, str(HERE / "play_watcher.py"), "--once", "--source", "cbx_pipe_mic",
                                    "--log", str(log)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   env=env)
        time.sleep(5)
        sh(["paplay", "-d", "cbx_rehearsal", str(prompt_wav)])

        # Answer only once the watcher has DECLARED the playback over: that declaration defines the window the detector
        # judges, so answering before it merges the reply into the render (measured: two earlier attempts were folded
        # into one playback, "playback ended at 7.91s", while the reply was still playing).
        said = []
        deadline = time.time() + 20
        while time.time() < deadline:
            line = watcher.stdout.readline() if watcher.stdout else ""
            if not line:
                break
            said.append(line.rstrip())
            if "playback ended at" in line:
                break
        time.sleep(0.8)                       # inside the 0.4s tail guard, well inside the 4s window
        with pipe_path.open("wb", buffering=0) as fh:
            fh.write(reply_raw.read_bytes())
        try:
            watcher.wait(timeout=45)
        except subprocess.TimeoutExpired:
            watcher.terminate()
        said += (watcher.stdout.read().splitlines() if watcher.stdout else [])
    finally:
        if watcher is not None and watcher.poll() is None:
            watcher.terminate()
        if not args.keep_modules:
            for mod in modules:
                sh(["pactl", "unload-module", mod])

    rows = [json.loads(l) for l in log.read_text().splitlines() if l.strip()] if log.exists() else []
    session = [r for r in rows if r.get("attempt") is not None]
    capture = next((r.get("capture") for r in session if r.get("capture")), None)
    measured = [r for r in session if r.get("reply_classification") == "reply_measured"]
    speech = runs_above(pathlib.Path(capture)) if capture and pathlib.Path(capture).exists() else []
    after = [r for r in speech if r["start_s"] >= 3.0]

    if measured:
        verdict = "MEASURED"
        detail = (f"the detector measured a reply at gap {measured[0].get('gap_s')}s")
    elif after:
        verdict = "REFUSED"
        detail = (f"the capture DID contain speech above the {BAR} bar after playback (first run at "
                  f"{after[0]['start_s']}s, peak {after[0]['peak']}), and the detector refused it: "
                  f"{(session[0].get('reason') if session else 'no row')[:200]}")
    else:
        verdict = "INCONCLUSIVE"
        detail = "the capture held no speech above the bar after playback, so nothing was tested"

    out = {"verdict": verdict, "detail": detail, "rehearsal": True,
           "line": args.line, "reply": args.reply,
           "rows": [{"reply_classification": r.get("reply_classification"), "gap_s": r.get("gap_s"),
                     "rehearsal": r.get("rehearsal")} for r in rows],
           "capture": capture, "speech_runs_after_playback": after, "bar": BAR,
           "modules_loaded": modules, "modules_left_loaded": bool(args.keep_modules),
           "watcher_said": said[-6:],
           "note": ("rehearsal rows carry rehearsal=true and are excluded from every rate: a synthetic success is "
                    "never evidence of a human reply")}
    print(json.dumps(out, indent=2) if args.json else
          f"rehearsal: {verdict}\n  {detail}\n  rows: {len(rows)} "
          f"({', '.join(r.get('reply_classification') or '?' for r in rows)})\n"
          f"  note: {out['note']}")
    return 0 if verdict == "MEASURED" else (2 if verdict == "REFUSED" else 3)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
