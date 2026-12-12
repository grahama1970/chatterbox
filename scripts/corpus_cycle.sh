#!/usr/bin/env bash
# The whole reaction pipeline as ONE command: play a clip, capture the room, detect a reply, transcribe it,
# label it, write it to the corpus, and read it back. Item 350.
#
# Each link is proven separately (capture 344, detection 342, transcription 348, labelling 349,
# supervision 346). This runs them in sequence so the INTEGRATION is tested: argument threading, the
# playback clock, which row the label lands on, and whether the read-back actually shows what was written.
#
#   corpus_cycle.sh --render clip.wav [--receipt clip.receipt.json] [--reply reply.wav] [--gap 1.5]
#                   [--window 8] [--latency-s 0.218] [--source <mic>] [--sink <sink>]
#
# --reply is for a controlled test without a person: it plays a recording after the render so the chain has
# something to measure. With a person in the room, omit it and speak instead.
#
# Failure policy: the first failing stage stops the run and names itself. No later stage ever invents a
# value for an earlier one (no transcript when detection found no reply, no label when there is no text).
set -uo pipefail

RENDER=""; RECEIPT=""; REPLY=""; GAP=1.5; WINDOW=8; LATENCY=0.218; SRC=""; SINK=""; TURN=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --render) RENDER="${2:?}"; shift 2 ;;
    --receipt) RECEIPT="${2:?}"; shift 2 ;;
    --reply) REPLY="${2:?}"; shift 2 ;;
    --gap) GAP="${2:?}"; shift 2 ;;
    --window) WINDOW="${2:?}"; shift 2 ;;
    --latency-s) LATENCY="${2:?}"; shift 2 ;;
    --source) SRC="${2:?}"; shift 2 ;;
    --sink) SINK="${2:?}"; shift 2 ;;
    --turn-id) TURN="${2:?}"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
HERE=$(dirname "$0")
[[ -n "$RENDER" && -f "$RENDER" ]] || { echo "stage log: --render must name an existing wav" >&2; exit 2; }
[[ -n "$RECEIPT" ]] || RECEIPT="${RENDER%.wav}.receipt.json"
[[ -f "$RECEIPT" ]] || { echo "stage log: no render receipt at $RECEIPT (needed to log the turn)" >&2; exit 2; }

# Microphone, never a monitor: a monitor cannot hear a person replying.
[[ -n "$SRC" ]] || SRC=$(pactl list short sources | awk '$2 ~ /^alsa_input/ {print $2; exit}')
[[ -n "$SRC" ]] || { echo "stage capture: no microphone source" >&2; exit 2; }
case "$SRC" in *monitor*) echo "stage capture: refusing a monitor source" >&2; exit 2;; esac

# A sink the microphone can actually HEAR. Being merely 'not the microphone's own device' is not enough:
# measured 2026-12-12, the Generic USB sink is inaudible to this microphone (flat 0.0022 RMS capture, which the
# detector rightly refused) while the Jabra sink reaches it at ~0.18 RMS. Probe each candidate with a tone and
# keep the first the microphone hears; if none works, fail naming them rather than recording silence.
# The supervised watcher also records the microphone. On this speakerphone only one recorder gets audio;
# the second receives silence (measured 2026-12-12: peaks of 0.005 while the service was running, 0.175
# with it stopped). So the chain owns the microphone for its run and hands it back afterwards - which also
# keeps the cycle's own playback out of the day log.
WATCHER=chatterbox-play-watcher.service
WATCHER_WAS_ACTIVE=no
if systemctl --user is-active --quiet "$WATCHER" 2>/dev/null; then
  WATCHER_WAS_ACTIVE=yes
  echo "== pausing $WATCHER so this run owns the microphone"
  systemctl --user stop "$WATCHER"
  for _ in $(seq 1 40); do systemctl --user is-active --quiet "$WATCHER" || break; sleep 0.25; done
fi
resume_watcher() {
  if [[ "$WATCHER_WAS_ACTIVE" == yes ]]; then
    systemctl --user start "$WATCHER" && echo "== resumed $WATCHER"
  fi
}
trap resume_watcher EXIT

# Regenerate the probe tone EVERY run. A cached file survived a change to its duration and kept the old
# 150 ms body, which the microphone's noise gate swallows - every sink then looked inaudible even though
# the working pair measures 0.215 peak.
TONE=/tmp/cycle_tone.wav
python3 -c "import array,math,wave; sr=44100; n=int(1.2*sr); w=wave.open('$TONE','wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(array.array('h',[int(23000*math.sin(2*math.pi*1000*i/sr)) for i in range(n)]).tobytes()); w.close()"

hears() {  # hears <sink> -> success when the microphone registers the probe tone
  local sink="$1" probe dr
  probe=$(mktemp /tmp/cycle_probe_XXXX.wav)
  parec --device="$SRC" --format=s16le --rate=44100 --channels=1 --file-format=wav "$probe" &
  local rec=$!
  # A 150 ms tone was swallowed by the microphone's noise gate and every sink looked inaudible
  # (peaks 0.002-0.005). Measured 2026-12-12: a 1.2 s tone through the working pair reaches 0.215,
  # while every own-device pairing stays near 0.001 because its echo canceller deletes the playback.
  sleep 1.0
  paplay -d "$sink" "$TONE" >/dev/null 2>&1
  sleep 1.5
  kill -INT "$rec" 2>/dev/null; wait "$rec" 2>/dev/null
  dr=$(python3 -c "import array,math,wave
w=wave.open('$probe'); sr=w.getframerate()
a=array.array('h'); a.frombytes(w.readframes(w.getnframes()))
f=max(1,sr//50)
env=[math.sqrt(sum(v*v for v in a[i*f:(i+1)*f])/f) for i in range(len(a)//f)]
if not env:
    print(0)
else:
    o=sorted(env); fl=o[max(0,int(len(o)*0.10))] or 1e-9
    print(round(max(env)/fl,2))" 2>/dev/null)
  peak=$(python3 -c "import array,math,wave
w=wave.open('$probe'); sr=w.getframerate()
a=array.array('h'); a.frombytes(w.readframes(w.getnframes()))
f=max(1,sr//50)
env=[math.sqrt(sum(v*v for v in a[i*f:(i+1)*f])/f) for i in range(len(a)//f)]
print(round(max(env)/32768,4) if env else 0)" 2>/dev/null)
  echo "   sink $sink -> mic dynamic range ${dr:-0}, peak ${peak:-0}"
  rm -f "$probe"
  # Ratio alone is not enough: a startup transient gives a high dynamic range on an otherwise
  # inaudible sink (measured 8.12 through the Generic sink with a 0.0022 RMS capture). Require the tone
  # to be actually loud at the microphone.
  if awk -v d="${dr:-0}" 'BEGIN{exit !(d+0 >= 4)}' && awk -v p="${peak:-0}" 'BEGIN{exit !(p+0 >= 0.02)}'; then
    return 0
  fi
  return 1
}

if [[ -z "$SINK" ]]; then
  MIC_SINK_ID=${SRC#alsa_}; MIC_SINK_ID=${MIC_SINK_ID#input.}; MIC_SINK_ID=${MIC_SINK_ID%%.*}
  TRIED=""
  while read -r cand; do
    [[ "$cand" == *"$MIC_SINK_ID"* ]] && continue     # its own device: the echo canceller deletes it
    if hears "$cand"; then SINK="$cand"; break; fi
    TRIED="$TRIED $cand"
  done < <(pactl list short sinks | awk '{print $2}')
  [[ -n "$SINK" ]] || { echo "stage capture: no sink audible to $SRC (tried:$TRIED)" >&2; exit 2; }
  echo "   using audible sink: $SINK"
fi
[[ -n "$SINK" ]] || { echo "stage capture: no sink distinct from the microphone" >&2; exit 2; }

STAMP=$(date +%Y%m%dT%H%M%S)
OUT="/mnt/storage12tb/skills/chatterbox-speak/outputs/cycle-$STAMP"
mkdir -p "$OUT"
CAP="$OUT/capture.wav"
[[ -n "$TURN" ]] || TURN="cycle-$STAMP"

echo "== stage 1: log the turn ($TURN)"
python3 "$HERE/reaction_log.py" record --receipt "$RECEIPT" --persona spyke --turn-id "$TURN" \
  > "$OUT/1-record.json" 2> "$OUT/1-record.err" || {
    echo "stage log: reaction_log record failed" >&2; cat "$OUT/1-record.err" >&2; exit 3; }

echo "== stage 2: play and capture"
REC=""
cleanup() { [[ -n "$REC" ]] && kill -INT "$REC" 2>/dev/null; resume_watcher; }
trap cleanup EXIT
parec --device="$SRC" --format=s16le --rate=44100 --channels=1 --file-format=wav "$CAP" &
REC=$!
for _ in $(seq 1 200); do [[ -s "$CAP" ]] && break; sleep 0.05; done
[[ -s "$CAP" ]] || { echo "stage capture: recorder produced nothing" >&2; exit 3; }
T0=$(python3 -c 'import time; print(time.time())')
paplay -d "$SINK" "$RENDER" || { echo "stage playback: paplay failed on the render" >&2; exit 3; }
TEND=$(python3 -c 'import time; print(time.time())')
PLAYBACK_END=$(python3 -c "print(round($TEND - $T0, 3))")
if [[ -n "$REPLY" ]]; then
  [[ -f "$REPLY" ]] || { echo "stage playback: --reply not found" >&2; exit 3; }
  sleep "$GAP"
  paplay -d "$SINK" "$REPLY" || { echo "stage playback: paplay failed on the reply" >&2; exit 3; }
fi
sleep "$WINDOW"
kill -INT "$REC" 2>/dev/null; wait "$REC" 2>/dev/null; REC=""

echo "== stage 3: detect + transcribe + file (playback ended at ${PLAYBACK_END}s)"
python3 "$HERE/reaction_capture.py" detect --capture "$CAP" --render "$RENDER" \
        --playback-end-s "$PLAYBACK_END" --latency-s "$LATENCY" --transcribe base.en \
        --turn-id "$TURN" > "$OUT/3-detect.json" 2> "$OUT/3-detect.err"
RC=$?
if [[ $RC -ne 0 ]]; then
  echo "stage detect: no reaction measured (exit $RC)" >&2
  python3 -c "import json,sys;d=json.load(open('$OUT/3-detect.json'));print(json.dumps({'gap_s':d.get('gap_s'),'reason':d.get('reason')},indent=2))" 2>/dev/null || true
  exit 3
fi

echo "== stage 4: label the reaction"
python3 "$HERE/label_reactions.py" apply > "$OUT/4-label.json" 2> "$OUT/4-label.err" || {
  echo "stage label: labelling failed" >&2; cat "$OUT/4-label.err" >&2; exit 3; }

echo "== stage 5: read back from the corpus"
python3 "$HERE/reaction_log.py" query --reaction-only --k 25 > "$OUT/5-readback.json" 2>&1 || true

python3 - "$OUT" "$TURN" "$RENDER" "$CAP" "$PLAYBACK_END" "$LATENCY" "$SRC" "$SINK" <<'PY'
import datetime, hashlib, json, pathlib, sys
out, turn, render, cap, playback_end, latency, src, sink = sys.argv[1:9]
def load(name):
    p = pathlib.Path(out, name)
    return json.loads(p.read_text()) if p.exists() and p.read_text().strip() else None
detect = load("3-detect.json") or {}
label = load("4-label.json") or {}
readback = load("5-readback.json") or {}
row = next((r for r in (readback.get("rows") or []) if r.get("turn_id") == turn), None)
reaction = (row or {}).get("next_turn") or {}
stages = {
  "1_log": {"turn_id": turn, "receipt": str(pathlib.Path(out, "1-record.json"))},
  "2_capture": {"capture": cap,
                "capture_sha256": hashlib.sha256(pathlib.Path(cap).read_bytes()).hexdigest(),
                "source": src, "sink": sink, "playback_end_s": float(playback_end)},
  "3_detect": {"gap_s": detect.get("gap_s"), "gap_raw_s": detect.get("gap_raw_s"),
               "reply": detect.get("reply"), "transcript": detect.get("transcript"),
               "span_s": detect.get("transcribed_span_s"), "attached": detect.get("attached")},
  "4_label": {"labels_written": label.get("labels_written")},
  "5_readback": {"found_turn": bool(row), "label": reaction.get("label"),
                 "label_rule": reaction.get("label_rule"),
                 "transcript": reaction.get("transcript"),
                 "label_query_matched": readback.get("matched")},
}
ok = bool(row) and bool(reaction.get("transcript"))
label_note = None if reaction.get("label") else "no rule matched (unlabelled is a result, not a failure)"
receipt = {"schema": "chatterbox.corpus_cycle.v1", "turn_id": turn,
           "render": render, "render_sha256": hashlib.sha256(pathlib.Path(render).read_bytes()).hexdigest(),
           "rig_latency_s": float(latency), "stages": stages, "chain_complete": ok, "label_note": label_note,
           "created_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds")}
pathlib.Path(out, "receipt.json").write_text(json.dumps(receipt, indent=2))
print(f"\nreceipt: {out}/receipt.json")
print(f"gap      : {stages['3_detect']['gap_s']} s")
print(f"transcript: {(reaction.get('transcript') or (detect.get('transcript') or {}).get('text'))}")
print(f"label    : {reaction.get('label')} ({reaction.get('label_rule')})")
print("chain    : " + ("COMPLETE" if ok else "INCOMPLETE - see stages above"))
PY
[[ $(python3 -c "import json;print(json.load(open('$OUT/receipt.json'))['chain_complete'])") == True ]] && exit 0 || exit 4
