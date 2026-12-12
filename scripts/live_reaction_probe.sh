#!/usr/bin/env bash
# One live measurement: play a render, listen on the MICROPHONE, and record whether a person replied
# and how long the gap was. Item 344.
#
# Why the microphone and not the monitor: the monitor only carries what the system plays, so a human
# replying out loud is invisible to it. Measured 2026-12-12: monitor capture found the render at
# envelope correlation 0.9962 but could never contain a person; the microphone hears the render
# through the room at 0.6581 through the speakerphone's echo canceller, which is enough to derive
# playback_end and to hear someone answer.
#
#   scripts/live_reaction_probe.sh <render.wav> [reply-window-seconds] [--source <pulse-source>]
# Nobody speaks -> absence is recorded, and the receipt says so. Nothing is fabricated.
set -uo pipefail

RENDER="${1:?usage: live_reaction_probe.sh <render.wav> [reply-window-seconds] [--source <src>] [--latency-s <s>]}"
shift
WINDOW=12
if [[ $# -gt 0 && "$1" != --* ]]; then WINDOW="$1"; shift; fi
SRC=""; SINK=""; LATENCY=0; TURN_ID=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --source) SRC="${2:?--source needs a value}"; shift 2 ;;
    --latency-s) LATENCY="${2:?--latency-s needs a value}"; shift 2 ;;
    --sink) SINK="${2:?--sink needs a value}"; shift 2 ;;
    --turn-id) TURN_ID="${2:?--turn-id needs a value}"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ -f "$RENDER" ]] || { echo "render not found: $RENDER" >&2; exit 2; }

# Default to a real microphone, never a monitor: a monitor cannot hear a person.
if [[ -z "$SRC" ]]; then
  SRC=$(pactl list short sources | awk '$2 ~ /^alsa_input/ {print $2; exit}')
fi
[[ -n "$SRC" ]] || { echo "no microphone source found (pass --source)" >&2; exit 2; }
if [[ "$SRC" == *monitor* ]]; then
  echo "refusing a monitor source: it cannot hear a human replying" >&2; exit 2
fi

# Play through a DIFFERENT device than the microphone. Measured 2026-12-12: playing through the
# speakerphone that owns the microphone makes its echo canceller delete the playback and the capture
# comes out flat (0.0025 RMS for 12 s); through a separate sink the same microphone hears the room at
# 0.175 RMS against a 0.0007 floor. MIC_SINK_ID names an ALSA device id, not a credential (renamed
# from MIC_KEY per the secret-guard owner: a name ending in the credential family word fired the
# env-dump backstop on a 6-character device id).
if [[ -z "$SINK" ]]; then
  MIC_SINK_ID=${SRC#alsa_}; MIC_SINK_ID=${MIC_SINK_ID#input.}
  MIC_SINK_ID=${MIC_SINK_ID%%.*}
  SINK=$(pactl list short sinks | awk -v d="$MIC_SINK_ID" '$2 !~ d {print $2; exit}')
fi
[[ -n "$SINK" ]] || { echo "no sink distinct from the microphone device; pass --sink" >&2; exit 2; }
echo "sink   : $SINK"

STAMP=$(date +%Y%m%dT%H%M%S)
OUT="/mnt/storage12tb/skills/chatterbox-speak/outputs/live-probe-$STAMP"
mkdir -p "$OUT"
CAP="$OUT/capture.wav"

echo "source : $SRC"
echo "render : $RENDER"
echo "output : $OUT"
echo

REC=""
cleanup() { [[ -n "$REC" ]] && kill -INT "$REC" 2>/dev/null; }
# An interrupted run must not look like an ordinary absence: say so and exit non-zero.
interrupted() { echo "interrupted before the measurement finished; no receipt written" >&2; exit 130; }
trap cleanup EXIT
trap interrupted INT TERM
parec --device="$SRC" --format=s16le --rate=44100 --channels=1 --file-format=wav "$CAP" &
REC=$!
# Take the clock once the recorder has actually opened its file. A fixed sleep charged parec's
# startup to the listener's gap, which is exactly the number this probe exists to measure.
for _ in $(seq 1 100); do [[ -s "$CAP" ]] && break; sleep 0.05; done
[[ -s "$CAP" ]] || { echo "recorder produced nothing" >&2; exit 2; }
CAP_T0=$(python3 -c 'import time; print(time.time())')

paplay -d "$SINK" "$RENDER"
CAP_T1=$(python3 -c 'import time; print(time.time())')
# The probe timed the playback itself, so it knows when playback ended relative to capture start.
# Through a microphone the render arrives distorted, and correlation is ~0.47 - below the gate that
# requires a match to DERIVE playback_end. Timing is the better witness here, so pass it explicitly.
PLAYBACK_END=$(python3 -c "print(round($CAP_T1 - $CAP_T0, 3))")
echo ">>> CLIP FINISHED (playback ended at ${PLAYBACK_END}s in the capture) - SPEAK NOW, in your"
echo "    normal voice. Recording for ${WINDOW}s."
sleep "$WINDOW"
kill -INT "$REC" 2>/dev/null || true
wait "$REC" 2>/dev/null || true

echo
python3 "$(dirname "$0")/reaction_capture.py" detect --capture "$CAP" --render "$RENDER" \
        --playback-end-s "$PLAYBACK_END" --latency-s "$LATENCY" --json \
        > "$OUT/detection.json" 2> "$OUT/detector-stderr.txt"
RC=$?

if [[ -n "${TURN_ID:-}" && $RC -eq 0 ]]; then
  python3 "$(dirname "$0")/reaction_capture.py" detect --capture "$CAP" --render "$RENDER" \
          --playback-end-s "$PLAYBACK_END" --latency-s "$LATENCY" --turn-id "$TURN_ID" \
          --channel voice > "$OUT/filed.json" 2>&1 && \
    echo "filed : reaction attached to turn $TURN_ID" || \
    echo "filed : NOT attached (see $OUT/filed.json)"
fi
cat "$OUT/detection.json"

PROBE_SOURCE="$SRC" PROBE_SINK="$SINK" PROBE_PLAYBACK_END="$PLAYBACK_END" \
PROBE_WINDOW="$WINDOW" PROBE_LATENCY="$LATENCY" \
python3 - "$OUT" "$RENDER" "$CAP" "$RC" <<'PY'
import datetime, hashlib, json, pathlib, sys
out, render, cap, rc = sys.argv[1:5]
raw = pathlib.Path(out, "detection.json").read_text().strip()
if raw:
    d = json.loads(raw)
else:
    stderr = ""
    err_path = pathlib.Path(out, "detector-stderr.txt")
    if err_path.exists():
        stderr = err_path.read_text().strip()[:400]
    d = {"reaction_present": False, "reason": "detector refused; nothing was measured",
         "detector_refused": True, "detector_stderr": stderr}
import os
receipt = {"schema": "chatterbox.live_reaction_probe.v1",
           "source_kind": "microphone",
           # Provenance of the number: without these the gap cannot be audited from the receipt.
           "source": os.environ.get("PROBE_SOURCE", ""),
           "sink": os.environ.get("PROBE_SINK", ""),
           "playback_end_s": os.environ.get("PROBE_PLAYBACK_END", ""),
           "reply_window_s": os.environ.get("PROBE_WINDOW", ""),
           "rig_latency_s": os.environ.get("PROBE_LATENCY", ""),
           "render": render, "render_sha256": hashlib.sha256(pathlib.Path(render).read_bytes()).hexdigest(),
           "capture": cap, "capture_sha256": hashlib.sha256(pathlib.Path(cap).read_bytes()).hexdigest(),
           "detection": d, "detector_exit": int(rc),
           "created_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds")}
pathlib.Path(out, "receipt.json").write_text(json.dumps(receipt, indent=2))
print(f"\nreceipt: {out}/receipt.json")
align = (d.get("render_alignment") or {}).get("correlation")
if d.get("reaction_present"):
    print(f"RESULT  : reply measured, gap {d['gap_s']} s (alignment correlation {align})")
else:
    print(f"RESULT  : no reply measured - {d.get('reason')} (alignment correlation {align})")
PY
# Exit codes are the machine-readable answer: 0 replied, 1 measured absence, 3 detector refused.
if grep -q '"detector_refused": true' "$OUT/detection.json" 2>/dev/null; then exit 3; fi
if grep -q '"reaction_present": true' "$OUT/detection.json" 2>/dev/null; then exit 0; fi
exit 1
