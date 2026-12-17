"""Barge-in capture for spoken enrollment (item 462).

speak_and_capture() plays a prompt WAV while the mic is already open. If the user speaks over it (sustained voiced
frames), playback is killed and what they said is kept, pre-roll included. The recording ends after `silence_s` of
quiet once speech started, so there is no fixed capture window. Returns the wav path and what happened.
"""
from __future__ import annotations

import collections
import os
import select
import pathlib
import subprocess
import time
import wave

RATE = 48000                       # webrtcvad accepts 8/16/32/48 kHz
FRAME_MS = 30
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2
PREROLL_FRAMES = 20                # 0.6 s kept before the detected start


def _write_wav(path: pathlib.Path, frames: list[bytes]) -> pathlib.Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(frames))
    return path


def _read_frame(fd: int, deadline: float) -> bytes:
    """Read exactly one frame from the pipe; fail loudly instead of blocking forever on a stalled recorder."""
    buf = b""
    while len(buf) < FRAME_BYTES:
        left = deadline - time.time()
        if left <= 0 or not select.select([fd], [], [], min(left, 3.0))[0]:
            raise RuntimeError("capture stalled: no audio from the recorder for 3s")
        chunk = os.read(fd, FRAME_BYTES - len(buf))
        if not chunk:
            raise RuntimeError("capture ended early: recorder closed the pipe")
        buf += chunk
    return buf


def speak_and_capture(play_wav: pathlib.Path | None, sink: str, source: str, out_wav: pathlib.Path, *,
                      max_s: float = 30.0, silence_s: float = 1.4, start_timeout_s: float = 10.0,
                      barge_frames: int = 14, aggressiveness: int = 3, hard_cap_s: float = 120.0) -> dict:
    """Play play_wav on `sink` (if given) while listening on `source`. barge_frames voiced frames out of the last
    20 during playback stop the prompt. Returns {"wav", "barged", "heard_speech", "seconds"}."""
    import webrtcvad
    vad = webrtcvad.Vad(aggressiveness)
    rec = subprocess.Popen(["parec", "--device", source, "--format=s16le", f"--rate={RATE}", "--channels=1", "--raw"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    player = subprocess.Popen(["paplay", "-d", sink, str(play_wav)]) if play_wav else None
    pre: collections.deque[bytes] = collections.deque(maxlen=PREROLL_FRAMES)
    recent: collections.deque[bool] = collections.deque(maxlen=20)
    kept: list[bytes] = []
    started = barged = False
    quiet = 0
    need_quiet = int(silence_s * 1000 / FRAME_MS)
    t0 = time.time()
    play_ended_at: float | None = None
    speech_t0 = 0.0
    try:
        while True:
            buf = _read_frame(rec.stdout.fileno(), time.time() + 3.0)
            if time.time() - t0 > hard_cap_s:
                break
            voiced = vad.is_speech(buf, RATE)
            recent.append(voiced)
            playing = player is not None and player.poll() is None
            if player is not None and not playing and play_ended_at is None:
                play_ended_at = time.time()
            if not started:
                pre.append(buf)
                if playing:
                    # echo of our own prompt must not count as the user: need a sustained run of voiced frames
                    if sum(recent) >= barge_frames:
                        player.terminate()
                        barged = started = True
                elif play_ended_at is None or time.time() - play_ended_at > 0.25:
                    if sum(list(recent)[-10:]) >= 6:
                        started = True
                if started:
                    kept = list(pre)
                    quiet = 0
                    speech_t0 = time.time()
                elif time.time() - (play_ended_at or t0) > start_timeout_s and not playing:
                    break
                continue
            kept.append(buf)
            quiet = 0 if voiced else quiet + 1
            if (quiet >= need_quiet and not (player is not None and player.poll() is None)) \
                    or time.time() - speech_t0 > max_s:
                break
    finally:
        rec.terminate()
        if player is not None and player.poll() is None:
            player.terminate()
        for p in (rec, player):
            if p is not None:
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    p.kill()
    path = _write_wav(out_wav, kept if started else list(pre))
    return {"wav": path, "barged": barged, "heard_speech": started, "seconds": round(time.time() - t0, 2)}
