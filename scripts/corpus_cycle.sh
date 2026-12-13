#!/usr/bin/env bash
# The whole reaction pipeline as ONE command: play a clip, capture the room, detect a reply, transcribe it,
# label it, write it to the corpus, and read it back. Item 350.
#
# Each link is proven separately (capture 344, detection 342, transcription 348, labelling 349,
# supervision 346). This runs them in sequence so the INTEGRATION is tested: argument threading, the
# playback clock, which row the label lands on, and whether the read-back actually shows what was written.
#
#   corpus_cycle.sh --render clip.wav [--reference-text "known line"] [--receipt clip.receipt.json] [--reply reply.wav] [--gap 1.5]
#                   [--window 8] [--latency-s 0.218] [--source <mic>] [--sink <sink>]
#
# --reply is for a controlled test without a person: it plays a recording after the render so the chain has
# something to measure. With a person in the room, omit it and speak instead.
#
# Failure policy: the first failing stage stops the run and names itself. No later stage ever invents a
# value for an earlier one (no transcript when detection found no reply, no label when there is no text).
set -uo pipefail

RENDER=""; RECEIPT=""; REPLY=""; GAP=1.5; WINDOW=8; LATENCY=0.218; SRC=""; SINK=""; TURN=""; REFERENCE=""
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
    --reference-text) REFERENCE="${2:?}"; shift 2 ;;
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
python3 -c "import array,math,wave; sr=44100; n=int(2.5*sr); w=wave.open('$TONE','wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(array.array('h',[int(23000*math.sin(2*math.pi*1000*i/sr)) for i in range(n)]).tobytes()); w.close()"

hears() {  # hears <sink> -> success when the microphone registers the probe tone
  local sink="$1" probe dr
  probe=$(mktemp /tmp/cycle_probe_XXXX.wav)
  # --latency-msec=100 matters here for the same reason it matters for the capture: without it PulseAudio
  # hands parec ~2 s fragments and the final partial burst is discarded on shutdown, so a 2.5 s probe can
  # end up containing none of the tone. Measured 2026-12-12: every sink - including the working Jabra pair
  # that scores 0.215 - reported peak 0.011-0.015 and the chain refused to run.
  parec --device="$SRC" --latency-msec=100 --format=s16le --rate=44100 --channels=1 --file-format=wav "$probe" &
  local rec=$!
  # A 150 ms tone was swallowed by the microphone's noise gate and every sink looked inaudible
  # (peaks 0.002-0.005). Measured 2026-12-12: a 1.2 s tone through the working pair reaches 0.215,
  # while every own-device pairing stays near 0.001 because its echo canceller deletes the playback.
  # 1.5 s settle and a 2.5 s tone: measured 2026-12-12, a 1.0 s settle with a 1.2 s tone sometimes captured
  # none of the tone at all (every sink reported dynamic range ~2.5 and the chain refused to start), because the
  # recorder's stream opens late and the tail burst is discarded. Same root cause as the capture clock.
  sleep 1.5
  paplay -d "$sink" "$TONE" >/dev/null 2>&1
  sleep 1.0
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
  LAST_DR="${dr:-0}"; LAST_PEAK="${peak:-0}"
  rm -f "$probe"
  # Ratio alone is not enough: a startup transient gives a high dynamic range on an otherwise
  # inaudible sink (measured 8.12 through the Generic sink with a 0.0022 RMS capture). Require the tone
  # to be actually loud at the microphone.
  # DYNAMIC RANGE is the gate; absolute peak is only a floor. Measured 2026-12-12 on this rig, three runs:
  # the working pair (Jabra -> Anker) shows dynamic range 8.98-9.40, while sinks the microphone cannot hear sit
  # at 2.5-2.8 (and one marginal Generic at 6.88). Absolute peak on the working pair swung 0.0125-0.0220 across
  # runs, so a peak threshold tight enough to exclude the marginal sink also excluded the good one - which is
  # exactly what happened when the gate required peak >= 0.015 and every run refused to start. Peak stays as a
  # low floor to reject a digitally silent sink that happens to show a large ratio.
  if awk -v d="${dr:-0}" 'BEGIN{exit !(d+0 >= 8)}' && awk -v p="${peak:-0}" 'BEGIN{exit !(p+0 >= 0.006)}'; then
    return 0
  fi
  return 1
}

STAMP=$(date +%Y%m%dT%H%M%S)
OUT="/mnt/storage12tb/skills/chatterbox-speak/outputs/cycle-$STAMP"
mkdir -p "$OUT"
CAP="$OUT/capture.wav"
[[ -n "$TURN" ]] || TURN="cycle-$STAMP"

# A run that refuses must still leave a receipt. Before this, today's four exits (no audible sink, unmeasured
# clock, no transcript, quiet reply) left only stage files and a terminal message, so refusal evidence lived in a
# log nobody keeps and refusals could not be counted at all (item 366).
refuse() {  # refuse <stage> <code> <detail>
  local stage="$1" code="$2" detail="$3"
  python3 - "$OUT" "$TURN" "$stage" "$code" "$detail" <<'REFUSEPY'
import hashlib, json, pathlib, sys
out, turn, stage, code, detail = sys.argv[1:6]
p = pathlib.Path(out)
cap = p / "capture.wav"
receipt = {
    "schema": "chatterbox.corpus_cycle.v1",
    "chain_complete": False,
    "turn_id": turn,
    "refused_at_stage": stage,
    "refusal_code": code,
    "detail": detail[:600],
    "stages_run": sorted(x.name for x in p.glob("[0-9]-*.json")),
    "stages_not_run": [n for n in ("1-record.json", "2-capture.json", "3-detect.json",
                                   "4-label.json", "5-readback.json") if not (p / n).exists()],
    "capture": str(cap) if cap.exists() else None,
    "capture_sha256": hashlib.sha256(cap.read_bytes()).hexdigest() if cap.exists() else None,
}
(p / "receipt.json").write_text(json.dumps(receipt, indent=2))
print(f"\nreceipt (refused): {p}/receipt.json")
print(f"  stage : {stage}")
print(f"  code  : {code}")
print(f"  detail: {detail[:180]}")
REFUSEPY
  exit 3
}

if [[ -z "$SINK" ]]; then
  MIC_SINK_ID=${SRC#alsa_}; MIC_SINK_ID=${MIC_SINK_ID#input.}; MIC_SINK_ID=${MIC_SINK_ID%%.*}
  TRIED=""; CAND=""
  # Rank by MEASURED PEAK instead of taking the first that clears the thresholds. Measured 2026-12-12: the first
  # passing sink was a Generic one at peak 0.0125 that could not carry the click train, so the clock correctly
  # refused and the whole run was wasted. The working pair reaches 0.0187-0.0220.
  while read -r cand; do
    [[ "$cand" == *"$MIC_SINK_ID"* ]] && continue     # its own device: the echo canceller deletes it
    # heard: hears() prints its measurement, so test the EXIT STATUS. Capturing its output into a variable and
    # comparing the text silently rejected every sink (measured 2026-12-12: four chain runs refused to start
    # while the same probe passed by hand).
    if hears "$cand"; then
      # Rank by MEASURED PEAK. Taking the first sink that clears the gate selected one at peak 0.0098 while the
      # working pair measured 0.244 in the same sweep (measured 2026-12-12), and the run then captured silence.
      CAND+="${LAST_PEAK} $cand"$'\n'
    fi
    TRIED="$TRIED $cand"
  done < <(pactl list short sinks | awk '{print $2}')
  if [[ -n "$CAND" ]]; then
    SINK=$(printf '%s' "$CAND" | sort -k1,1gr | head -1 | awk '{print $2}')
  fi
  [[ -n "$SINK" ]] || refuse 2_capture no_audible_sink "no sink audible to $SRC (tried:$TRIED)"
  echo "   using audible sink: $SINK"
fi
[[ -n "$SINK" ]] || refuse 2_capture no_sink_available "no sink distinct from the microphone"


echo "== stage 1: log the turn ($TURN)"
python3 "$HERE/reaction_log.py" record --receipt "$RECEIPT" --persona spyke --turn-id "$TURN" \
  > "$OUT/1-record.json" 2> "$OUT/1-record.err" || {
    cat "$OUT/1-record.err" >&2; refuse 1_record log_failed "$(tail -3 "$OUT/1-record.err" 2>/dev/null | tr '\n' ' ')"; }

echo "== stage 2: play and capture (measured clock, item 353/354)"
recover_watcher() { resume_watcher; }
trap recover_watcher EXIT
CLOCK_ARGS=(--clip "$RENDER" --source "$SRC" --sink "$SINK" --out "$CAP" --window "$WINDOW")
[[ -n "$REPLY" ]] && CLOCK_ARGS+=(--reply "$REPLY" --gap "$GAP")
python3 "$HERE/capture_with_clock.py" "${CLOCK_ARGS[@]}" > "$OUT/2-capture.json" 2> "$OUT/2-capture.err"
CAPTURE_RC=$?
# Exit codes from capture_with_clock: 0 measured, 1 capture written but the clock could not be measured,
# 2 the capture itself is unusable (silence). Reporting both as "capture failed" hid which guard fired, which is
# exactly what item 365 fixed for the detector and this item fixes here.
if [[ $CAPTURE_RC -ge 2 ]]; then
  cat "$OUT/2-capture.err" >&2
  refuse 2_capture capture_failed "$(python3 -c "import json;d=json.load(open('$OUT/2-capture.json'));print(d.get('error') or d.get('reason') or 'clocked capture failed')" 2>/dev/null || echo 'clocked capture failed')"
fi
CLOCK_MEASURED=$(python3 -c "import json;d=json.load(open('$OUT/2-capture.json'));print('true' if d.get('clock_measured') else 'false')")
PLAYBACK_END=$(python3 -c "import json;d=json.load(open('$OUT/2-capture.json'));print(d.get('playback_end_in_capture_s'))")
LOST=$(python3 -c "import json;d=json.load(open('$OUT/2-capture.json'));print(d.get('recorder_lost_s'))")
if [[ $CAPTURE_RC -ne 0 || "$CLOCK_MEASURED" != "true" || "$PLAYBACK_END" == "None" ]]; then
  refuse 2_capture clock_unmeasured "clock_measured=$CLOCK_MEASURED playback_end=$PLAYBACK_END clicks=$(python3 -c "import json;print(json.load(open('$OUT/2-capture.json')).get('clicks_detected'))" 2>/dev/null)"
fi

echo "== stage 3: detect + transcribe + file (playback ended at ${PLAYBACK_END}s)"
python3 "$HERE/reaction_capture.py" detect --capture "$CAP" --render "$RENDER" \
        --playback-end-s "$PLAYBACK_END" --latency-s "$LATENCY" --transcribe base.en \
        --clock-measured "$CLOCK_MEASURED" --recorder-lost-s "$LOST" \
        ${REFERENCE:+--reference-text "$REFERENCE"} \
        --turn-id "$TURN" > "$OUT/3-detect.json" 2> "$OUT/3-detect.err"
RC=$?
if [[ $RC -ne 0 ]]; then
  python3 -c "import json,sys;d=json.load(open('$OUT/3-detect.json'));print(json.dumps({'gap_s':d.get('gap_s'),'reason':d.get('reason')},indent=2))" 2>/dev/null || true
  refuse 3_detect "$(python3 -c "import json;print(json.load(open('$OUT/3-detect.json')).get('refusal_code') or 'detect_failed')" 2>/dev/null || echo detect_failed)" "$(python3 -c "import json;print(json.load(open('$OUT/3-detect.json')).get('reason',''))" 2>/dev/null)"
fi

echo "== stage 4: label the reaction"
python3 "$HERE/label_reactions.py" apply > "$OUT/4-label.json" 2> "$OUT/4-label.err" || {
  cat "$OUT/4-label.err" >&2; refuse 4_label label_failed "$(tail -3 "$OUT/4-label.err" 2>/dev/null | tr '\n' ' ')"; }

echo "== stage 5: read back from the corpus"
python3 "$HERE/reaction_log.py" query --reaction-only --k 25 > "$OUT/5-readback.json" 2>&1 || true

python3 - "$OUT" "$TURN" "$RENDER" "$CAP" "$PLAYBACK_END" "$LATENCY" "$SRC" "$SINK" "$LOST" "$CLOCK_MEASURED" <<'PY'
import datetime, hashlib, json, pathlib, sys
out, turn, render, cap, playback_end, latency, src, sink, lost, clock_measured = sys.argv[1:11]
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
                "source": src, "sink": sink, "playback_end_s": float(playback_end),
                "clock_measured": clock_measured == "true",
                "recorder_lost_s": None if lost in ("None", "") else float(lost)},
  "3_detect": {"gap_s": detect.get("gap_s"), "gap_raw_s": detect.get("gap_raw_s"),
               "content_wer": detect.get("content_wer"),
               "reference_sha256": detect.get("reference_sha256"),
               "reply": detect.get("reply"), "transcript": detect.get("transcript"),
               "span_s": detect.get("transcribed_span_s"), "attached": detect.get("attached")},
  "4_label": {"labels_written": label.get("labels_written")},
  "5_readback": {"found_turn": bool(row), "label": reaction.get("label"),
                 "label_rule": reaction.get("label_rule"),
                 "transcript": reaction.get("transcript"),
                 "label_query_matched": readback.get("matched")},
}
ok = bool(row) and bool(reaction.get("transcript"))
# A run that stopped short must say WHY on its receipt. Two measured 2026-12-12 (quiet replies, gap 0.869) wrote
# chain_complete false with no code at all, so "the chain did not finish" was indistinguishable from "a stage blew
# up" - the same ambiguity item 365 removed from the detector's refusals.
refusal_code = None
if not ok:
    if not row:
        refusal_code = "row_not_readable"
    elif not reaction.get("transcript"):
        refusal_code = ("transcript_below_level_gate"
                        if (detect.get("transcript_skipped") or {}).get("reason")
                        else "no_transcript")
    elif not reaction.get("gap_s"):
        refusal_code = "gap_missing"
label_note = None if reaction.get("label") else "no rule matched (unlabelled is a result, not a failure)"
receipt = {"schema": "chatterbox.corpus_cycle.v1", "turn_id": turn,
           "render": render, "render_sha256": hashlib.sha256(pathlib.Path(render).read_bytes()).hexdigest(),
           "rig_latency_s": float(latency), "stages": stages, "chain_complete": ok,
           "refusal_code": refusal_code, "label_note": label_note,
           "created_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds")}
pathlib.Path(out, "receipt.json").write_text(json.dumps(receipt, indent=2))
print(f"\nreceipt: {out}/receipt.json")
print(f"gap      : {stages['3_detect']['gap_s']} s")
print(f"transcript: {(reaction.get('transcript') or (detect.get('transcript') or {}).get('text'))}")
print(f"label    : {reaction.get('label')} ({reaction.get('label_rule')})")
print("chain    : " + ("COMPLETE" if ok else f"INCOMPLETE ({refusal_code}) - see stages above"))
PY
[[ $(python3 -c "import json;print(json.load(open('$OUT/receipt.json'))['chain_complete'])") == True ]] && exit 0 || exit 4
