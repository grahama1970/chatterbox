#!/usr/bin/env bash
# Measure this rig's playback->microphone latency, so a room-path gap can be reported as the gap a
# listener actually experienced. Item 344.
#
# Why a click: a click has an instantaneous onset, so the measured delay is the device's, not the
# stimulus's fade-in. Measured 2026-12-12 on Anker mic <- Jabra sink: 0.135 s and 0.180 s (spread
# 0.045 s), which matches the +0.157 s gap error seen when a reply was played through the room.
#
#   scripts/calibrate_latency.sh [--source <mic>] [--sink <sink>] [--clicks N]
set -uo pipefail
SRC=""; SINK=""; N=3
while [[ $# -gt 0 ]]; do
  case "$1" in
    --source) SRC="${2:?}"; shift 2 ;;
    --sink)   SINK="${2:?}"; shift 2 ;;
    --clicks) N="${2:?}"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ -n "$SRC" ]]  || SRC=$(pactl list short sources | awk '$2 ~ /^alsa_input/ {print $2; exit}')
[[ -n "$SINK" ]] || SINK=$(pactl get-default-sink)
[[ "$SRC" == *monitor* ]] && { echo "a monitor cannot measure room latency; pass --source <mic>" >&2; exit 2; }

CLICK=/tmp/latency_click.wav
python3 - "$CLICK" <<'PY'
import array, math, sys, wave
sr = 44100
n = int(0.15 * sr)
samples = [int(23000 * math.sin(2 * math.pi * 1000 * i / sr)) for i in range(n)]
with wave.open(sys.argv[1], "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
    w.writeframes(array.array("h", samples).tobytes())
PY

OUT=$(mktemp /tmp/latency_cap_XXXX.wav)
parec --device="$SRC" --format=s16le --rate=44100 --channels=1 --file-format=wav "$OUT" &
REC=$!
sleep 1.0
python3 - "$SINK" "$CLICK" "$N" <<'PY' > /tmp/latency_marks.json
import json, subprocess, sys, time
sink, click, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
t0 = time.time(); marks = []
for _ in range(n):
    marks.append(time.time() - t0)
    subprocess.run(["paplay", "-d", sink, click], check=True)
    time.sleep(2.0)
print(json.dumps({"marks_s": [round(m, 3) for m in marks]}))
PY
sleep 0.5
kill -INT "$REC" 2>/dev/null || true
wait "$REC" 2>/dev/null || true

python3 - "$OUT" /tmp/latency_marks.json <<'PY'
import array, json, math, statistics, sys, wave
cap, marks_file = sys.argv[1], sys.argv[2]
marks = json.load(open(marks_file))["marks_s"]
w = wave.open(cap); sr = w.getframerate()
a = array.array("h"); a.frombytes(w.readframes(w.getnframes()))
f = int(0.005 * sr)
env = [math.sqrt(sum(v * v for v in a[i * f:(i + 1) * f]) / f) for i in range(len(a) // f)]
floor = sorted(env)[int(len(env) * 0.10)] or 1
peak = max(env)
thr = max(floor * 10, peak * 0.10)     # adapt to the capture: a fixed absolute floor missed a real click
onsets = [i * 0.005 for i in range(1, len(env)) if env[i] >= thr and env[i - 1] < thr]
CAPTURE_LEAD = 1.0     # capture started this long before the first click was fired
lat = []
for m in marks:
    expected = m + CAPTURE_LEAD
    near = [o for o in onsets if expected - 0.1 <= o <= expected + 0.6]   # first onset after the click
    if near:
        lat.append(near[0] - expected)
if not lat:
    print("no click onsets found; check the microphone is hearing the sink", file=sys.stderr)
    raise SystemExit(2)
med = statistics.median(lat)
spread = max(lat) - min(lat)
print(json.dumps({"schema": "chatterbox.rig_latency.v1", "source": "microphone", "clicks_detected": len(lat),
                  "latency_s": round(med, 3), "latency_samples_s": [round(x, 3) for x in lat],
                  "spread_s": round(spread, 3),
                  "usable": spread <= 0.10}, indent=2))
PY
rm -f "$OUT"
