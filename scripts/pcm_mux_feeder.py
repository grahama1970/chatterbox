"""Single PCM feeder for :8020: live mic frames, with sender-tagged digital clips substituted in.

The :8020 ingress serves ONE connection, so the mic feed and the digital feed share it. Drop a WAV named
<sender>__<anything>.wav into DIGITAL_DIR; its 16 kHz frames replace the mic frames (at the mic's real-time pace)
with source_node="digital:<sender>", then the mic resumes. The file is renamed *.sent after delivery.
"""
from __future__ import annotations

import pathlib
import socket
import subprocess
import sys
import time
from uuid import uuid4

sys.path.insert(0, str(pathlib.Path.home() / "workspace/experiments/RealtimeSTT"))
from RealtimeSTT_server.embry_pcm import PCM_BYTES  # noqa: E402
from RealtimeSTT_server.embry_pcm_sender import (  # noqa: E402
    ACK_INTERVAL, connect_with_retry, encode_frame, ffmpeg_command, pipewire_command, read_ack)

SOCK = pathlib.Path("/mnt/storage12tb/embry-voice/audio-runtime/realtimestt-pcm.sock")
DIGITAL_DIR = pathlib.Path("/mnt/storage12tb/skills/realtimestt/digital-in")


def digital_frames(path: pathlib.Path) -> list[bytes]:
    raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-f", "s16le",
                          "-ar", "16000", "-ac", "1", "pipe:1"], capture_output=True, check=True).stdout
    raw += b"\0" * ((-len(raw)) % PCM_BYTES)
    raw += b"\0" * PCM_BYTES * 15  # ~0.5 s of silence so the turn can close
    return [raw[i:i + PCM_BYTES] for i in range(0, len(raw), PCM_BYTES)]


def next_clip() -> tuple[str, list[bytes], pathlib.Path] | None:
    for p in sorted(DIGITAL_DIR.glob("*__*.wav")):
        try:
            return p.name.split("__", 1)[0], digital_frames(p), p
        except subprocess.CalledProcessError:
            p.rename(p.with_suffix(".bad"))
    return None


def main() -> int:
    DIGITAL_DIR.mkdir(parents=True, exist_ok=True)
    src = subprocess.check_output(["pactl", "get-default-source"], text=True).strip()
    conn = connect_with_retry(SOCK, timeout_seconds=600)
    cap = subprocess.Popen(pipewire_command(src), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    conv = subprocess.Popen(ffmpeg_command(), stdin=cap.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    cap.stdout.close()
    stream_id, seq, clip = f"mux-{uuid4().hex}", 0, None
    with conn.makefile("rb") as acks:
        while True:
            mic = conv.stdout.read(PCM_BYTES)
            if len(mic) != PCM_BYTES:
                return 1
            node, pcm = src, mic
            if clip is None:
                got = next_clip()
                if got:
                    clip = (got[0], iter(got[1]), got[2])
            if clip is not None:
                node = f"digital:{clip[0]}"
                nxt = next(clip[1], None)
                if nxt is None:
                    clip[2].rename(clip[2].with_suffix(".sent")); clip = None
                else:
                    pcm = nxt
            seq += 1
            conn.sendall(encode_frame(pcm, source_node=node, stream_id=stream_id, frame_sequence=seq))
            if seq % ACK_INTERVAL == 0:
                read_ack(acks, seq)


if __name__ == "__main__":
    sys.exit(main())
