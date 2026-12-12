#!/usr/bin/env bash
# One live measurement: play a render, capture the room, record whether a human replied and how long
# the gap was. Item 343. Nothing here fabricates a reaction - if nobody speaks, the detector reports
# absence and the receipt says so.
#
#   sudo is NOT needed. Usage:  scripts/live_reaction_probe.sh <render.wav> [capture-seconds]
set -euo pipefail

RENDER="${1:?usage: live_reaction_probe.sh <render.wav> [capture-seconds]}"
SECS="${2:-12}"
[[ -f "$RENDER" ]] || { echo "render not found: $RENDER" >&2; exit 2; }

MON=$(pactl list short sources | awk '$2 ~ /monitor/ {print $2; exit}')
[[ -n "$MON" ]] || { echo "no monitor source found; cannot capture playback" >&2; exit 2; }

STAMP=$(date +%Y%m%dT%H%M%S)
OUT="/mnt/storage12tb/skills/chatterbox-speak/outputs/live-probe-$STAMP"
mkdir -p "$OUT"
CAP="$OUT/capture.wav"

echo "source : $MON"
echo "render : $RENDER"
echo "output : $OUT"
echo
parec --device="$MON" --format=s16le --rate=44100 --channels=1 --file-format=wav "$CAP" &
REC=$!
sleep 0.8

paplay "$RENDER"
echo ">>> CLIP FINISHED - SPEAK NOW, in your normal voice (${SECS}s of capture remains)"
sleep "$SECS"
kill -INT "$REC" 2>/dev/null || true
wait "$REC" 2>/dev/null || true

echo
python3 "$(dirname "$0")/reaction_capture.py" detect --capture "$CAP" --render "$RENDER" \
        --json | tee "$OUT/detection.json"
RC=${PIPESTATUS[0]}

python3 - "$OUT" "$RENDER" "$CAP" "$RC" <<'PY'
import hashlib, json, sys, datetime, pathlib
out, render, cap, rc = sys.argv[1:5]
d = json.loads(pathlib.Path(out, "detection.json").read_text())
receipt = {"schema": "chatterbox.live_reaction_probe.v1",
           "render": render, "render_sha256": hashlib.sha256(pathlib.Path(render).read_bytes()).hexdigest(),
           "capture": cap, "capture_sha256": hashlib.sha256(pathlib.Path(cap).read_bytes()).hexdigest(),
           "detection": d, "detector_exit": int(rc),
           "created_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds")}
pathlib.Path(out, "receipt.json").write_text(json.dumps(receipt, indent=2))
print(f"\nreceipt: {out}/receipt.json")
if d.get("reaction_present"):
    print(f"RESULT  : a reply was measured, gap {d['gap_s']} s "
          f"(alignment correlation {(d.get('render_alignment') or {}).get('correlation')})")
else:
    print(f"RESULT  : no reply measured - {d.get('reason')}")
PY
exit 0
