#!/usr/bin/env bash
# Human-reply drill: the only step in this lane that cannot be automated, made one command.
#
# WHY THIS EXISTS (NEXT item 359). Every measurement in this ledger describes our own machinery. A reply has
# never been measured from a real person, and it cannot be faked: any sound this computer makes is a PulseAudio
# stream, and the watcher must classify a second stream as rig audio (item 357, drill D2 - aplay cannot even open
# the ALSA device because PulseAudio holds it). A human voice is the one acoustic source that is not a stream.
#
# WHAT IT DOES
#   1. checks the watcher is running and takes the day report BEFORE
#   2. plays a known render through the sink
#   3. tells the person exactly what to say, with a countdown, and waits
#   4. reads the row the watcher wrote for this session
#   5. scores the stored transcript against the scripted line (WER), so "measured" means "measured correctly"
#   6. takes the report AFTER and prints the count delta
#
# EXIT 0 only when the row says reply_measured AND the transcript scores at or under the WER bar.
#
#   scripts/human_reply_drill.sh [--sink S] [--source M] [--render f.wav] [--wait 6] [--wer-max 0.30]
#
# The default line is short, concrete and easy to say - a long sentence makes a low WER a speech rate test
# rather than a measurement of the path.
set -uo pipefail

HERE=$(dirname "$0")
RENDER=""            # resolved below: explicit, env, canonical path, or synthesized from the line (item 397)
PLAN_ONLY=0
SINK=""; SOURCE=""; WAIT=6; WER_MAX=0.30
LINE="The kettle is on the counter and the tea is ready"
TURN_ID=""           # item 408: the turn this run answers; without it a measured reply cannot enter the corpus
FROM_ROW=""          # item 409: score a row that was already measured, without playing anything
WINDOW_S=12          # item 413: how long a capture window lasts after a playback (the watcher records 10 s)
MAX_WAIT_S=20        # item 413: the longest wait this drill will impose on a person before refusing instead
NO_WINDOW_GUARD=0
LOG=/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl

while [[ $# -gt 0 ]]; do
  case "$1" in
    --sink) SINK="${2:?}"; shift 2 ;;
    --source) SOURCE="${2:?}"; shift 2 ;;
    --render) RENDER="${2:?}"; shift 2 ;;
    --wait) WAIT="${2:?}"; shift 2 ;;
    --line) LINE="${2:?}"; shift 2 ;;
    --turn-id) TURN_ID="${2:?}"; shift 2 ;;
    --from-row) FROM_ROW="${2:?}"; shift 2 ;;
    --window-s) WINDOW_S="${2:?}"; shift 2 ;;
    --max-wait-s) MAX_WAIT_S="${2:?}"; shift 2 ;;
    --no-window-guard) NO_WINDOW_GUARD=1; shift ;;
    --log) LOG="${2:?}"; shift 2 ;;
    --wer-max) WER_MAX="${2:?}"; shift 2 ;;
    --plan) PLAN_ONLY=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

# Item 397: this drill is the lane's only human step, so a no-argument run must work. The render is resolved with a
# STATED provenance, because a default that silently measures the wrong clip would invalidate the one measurement this
# lane can get. Order: explicit --render, $CHATTERBOX_DRILL_RENDER, the canonical clip if present, else synthesize the
# line locally with espeak-ng (never a network call).
RENDER_SOURCE="explicit"
if [[ -z "$RENDER" && -n "${CHATTERBOX_DRILL_RENDER:-}" ]]; then
  RENDER="$CHATTERBOX_DRILL_RENDER"; RENDER_SOURCE="env CHATTERBOX_DRILL_RENDER"
fi
CANONICAL_RENDER=/mnt/storage12tb/embry-voice/turns/listener_real.wav
if [[ -z "$RENDER" && -f "$CANONICAL_RENDER" ]]; then
  RENDER="$CANONICAL_RENDER"; RENDER_SOURCE="canonical clip"
fi
if [[ -z "$RENDER" ]]; then
  if command -v espeak-ng >/dev/null; then
    RENDER=$(mktemp /tmp/hrd-render-XXXXXX.wav)
    espeak-ng -w "$RENDER" "$LINE" 2>/dev/null || { echo "espeak-ng could not write a prompt clip" >&2; exit 3; }
    RENDER_SOURCE="synthesized locally from the line with espeak-ng (NOT a real recording)"
  else
    echo "no prompt clip available: pass --render <file.wav>, or install espeak-ng so one can be synthesized." >&2
    echo "one command that works on a workstation with espeak-ng:" >&2
    echo "  bash $HERE/human_reply_drill.sh --render \"\$(mktemp -u /tmp/prompt-XXXX.wav)\"   # needs a clip at that path" >&2
    exit 2
  fi
fi
if [[ ! -f "$RENDER" ]]; then
  echo "render not found: $RENDER (source: $RENDER_SOURCE)" >&2
  echo "next: pass --render <a real wav>, or omit --render so espeak-ng synthesizes the line" >&2
  exit 2
fi
if [[ -z "$SINK" ]]; then
  SINK=$(pactl list short sinks | awk '$2 ~ /Jabra/ {print $2; exit}')
  [[ -n "$SINK" ]] || { echo "no Jabra sink found; pass --sink" >&2; exit 2; }
fi
if [[ -z "$SOURCE" ]]; then
  SOURCE=$(pactl list short sources | awk '$2 ~ /alsa_input/ {print $2; exit}')
  [[ -n "$SOURCE" ]] || { echo "no microphone source found; pass --source" >&2; exit 2; }
fi

UNIT=chatterbox-play-watcher.service
if [[ "$(systemctl --user is-active "$UNIT" 2>/dev/null)" != "active" ]]; then
  echo "watcher is not active; starting it" >&2
  systemctl --user start "$UNIT" || { echo "could not start $UNIT" >&2; exit 3; }
  sleep 3
fi

BEFORE=$(mktemp /tmp/hrd-before-XXXX.json)
python3 "$HERE/play_watcher.py" --report --log "$LOG" > "$BEFORE" 2>/dev/null || true
TMP_CW=$(mktemp /tmp/hrd-cw-XXXXXX)
trap 'rm -f "$TMP_CW"' EXIT
if [[ -n "$FROM_ROW" ]]; then
  # Score that row and everything after it, and play nothing: the point is to judge a measurement that already
  # happened (and it is the only way the scoring path can be tested without making noise in a test run).
  ROWS_BEFORE=$(python3 - "$LOG" "$FROM_ROW" <<'PYROW'
import json, sys
log, at = sys.argv[1], sys.argv[2]
rows = [json.loads(l) for l in open(log) if l.strip()]
idx = next((i for i, r in enumerate(rows) if str(r.get("at", "")) >= at), max(0, len(rows) - 1))
print(idx)
PYROW
)
else
  ROWS_BEFORE=$(wc -l < "$LOG" 2>/dev/null || echo 0)
fi

# The scripted line becomes the reference for the score stored on the row (item 363).
export CHATTERBOX_REFERENCE_TEXT="$LINE"
pactl suspend-sink "$SINK" 0 2>/dev/null || true
echo
echo "plan (nothing has been played yet):"
echo "  render : $RENDER"
echo "           from $RENDER_SOURCE"
echo "  sink   : $SINK"
echo "  mic    : $SOURCE"
echo "  speak  : ${WAIT}s after the clip"
echo "  line   : \"$LINE\""
if [[ "$PLAN_ONLY" -eq 1 ]]; then
  echo "  (--plan: stopping here; drop --plan to run it)"
  exit 0
fi

if [[ -n "$FROM_ROW" ]]; then
  echo "  (--from-row: scoring the row at $FROM_ROW; nothing is played and the pre-flight is skipped)"
else
# Item 393: verify the microphone from the unit's OWN last capture before spending a human run. This never opens a
# second stream (a second parec beside the unit gets near-silence), and it refuses before the prompt appears.
python3 "$HERE/drill_preflight.py" --log "$LOG"
PREFlight_RC=$?
if [[ "$PREFlight_RC" -eq 6 ]]; then
  echo >&2
  echo "refusing before asking you to speak: the input is dead (see the pre-flight above)." >&2
  echo "Fix the microphone, then re-run - your voice cannot fix a muted input." >&2
  exit 6
fi
if [[ "$PREFlight_RC" -eq 4 ]]; then
  echo "  (proceeding without a rig check: no earlier capture to judge)" >&2
fi
if [[ "$PREFlight_RC" -eq 7 ]]; then
  # Item 394: a STALE capture is the normal pre-run state (the watcher only captures around playbacks). It is not an
  # error and it is not a check of the microphone now - so the drill proceeds and says which capture will verify it.
  echo "  (proceeding: the pre-flight evidence is STALE - the microphone will be verified by the capture this run" >&2
  echo "   produces, and a dead input will be reported as RIG_FAILURE rather than as a failed attempt by you)" >&2
fi

# Item 413: never spend a human run inside a capture window that already has a playback in it. Item 412's real run
# merged with a playback moments earlier and produced unmeasurable_rig_audio_joined - nobody had spoken yet, and the
# person was still asked to speak. The guard runs BEFORE anything plays, and always states the wait it will impose.
if [[ "$NO_WINDOW_GUARD" -eq 0 ]]; then
  CW_ARGS=(--log "$LOG" --window-s "$WINDOW_S" --max-wait-s "$MAX_WAIT_S")
  python3 "$HERE/clean_window.py" "${CW_ARGS[@]}" > "$TMP_CW" 2>&1
  CW_RC=$?
  sed 's/^/  /' "$TMP_CW" >&2
  if [[ "$CW_RC" -eq 8 ]]; then
    if grep -q '"refuse": true' <(python3 "$HERE/clean_window.py" "${CW_ARGS[@]}" --json); then
      echo >&2
      echo "refusing before playing anything: a playback is still inside the capture window (see above)." >&2
      echo "Nothing was played and your voice was not wasted - re-run when the window has cleared." >&2
      exit 8
    fi
    # Item 415b, found live by bash -x: this line used to be `... | python3 -c ... || echo 0`, which appended a SECOND
    # value on failure, so WAIT_S became "20\n0" and `sleep` rejected it instantly ("invalid time interval"). The run
    # then re-checked immediately, still found the window busy, and refused - telling the person the window was busy
    # when in fact the drill had never waited at all. One value or a clean failure, never two.
    WAIT_S=$(python3 "$HERE/clean_window.py" "${CW_ARGS[@]}" --json 2>/dev/null \
             | python3 -c "import json,sys; d=json.load(sys.stdin); print(max(1,int(d.get('wait_s',0)+0.999)))" 2>/dev/null \
             | head -1)
    [[ "$WAIT_S" =~ ^[0-9]+$ ]] || WAIT_S=1
    echo "  waiting ${WAIT_S}s for the capture window to clear (stated deliberately: a hidden wait is not a kindness)" >&2
    sleep "$WAIT_S"
    # Review finding (item 413): warning and continuing after the wait recreated the very defect this item exists to
    # prevent - a delayed row or a race put the run straight back into a merged session. After the wait the window must
    # be CLEAN or the run refuses; there is no "probably fine".
    if ! python3 "$HERE/clean_window.py" "${CW_ARGS[@]}" > "$TMP_CW" 2>&1; then
      sed 's/^/  /' "$TMP_CW" >&2
      echo >&2
      echo "refusing before playing anything: the capture window is STILL busy after the ${WAIT_S}s wait (see above)." >&2
      echo "Nothing was played and your voice was not wasted - re-run in a few seconds." >&2
      exit 8
    fi
    sed 's/^/  /' "$TMP_CW" >&2
  elif [[ "$CW_RC" -eq 3 ]]; then
    # Review finding (item 413): an unreadable log means cleanliness CANNOT be claimed, so playing would be a guess.
    echo >&2
    echo "refusing before playing anything: the play-watch log could not be read, so I cannot tell whether the capture" >&2
    echo "window is clean. Nothing was played. Fix the log path (--log) or re-run once it is readable." >&2
    exit 3
  fi
fi

# Item 398: record WHICH clip prompts this run, with text provenance, before anything plays - so a reply measured a
# few seconds later can be tied to its prompt even after the clip itself is cleaned up.
python3 "$HERE/drill_provenance.py" --log "$LOG" --render "$RENDER" --provenance "$RENDER_SOURCE" \
  --line "$LINE" --sink "$SINK" --mic "$SOURCE" --wait "$WAIT" >/dev/null \
  || echo "  (warning: could not record the prompt provenance; the run continues but this reply will not name its clip)" >&2

echo "=== playing the render ($(basename "$RENDER")) through $SINK"
# Mark the prompt stream (item 416): anything else on this machine that opens a stream - including the espeak-ng
# synthesizer that wrote this clip - must be attributable and separable from the prompt.
# `PULSE_PROP_application.name=x paplay ...` is NOT an assignment prefix in bash - the dot makes it a command name, so
# the shell tried to run "PULSE_PROP_application.name=chatterbox-drill" and died with "command not found" (bash -x
# caught it live: playback failed, exit 3). env sets the property properly.
env 'PULSE_PROP_application.name=chatterbox-drill' 'PULSE_PROP_application.process.binary=chatterbox-drill' \
  paplay -d "$SINK" "$RENDER" || { echo "playback failed" >&2; exit 3; }

echo
echo "================================================================"
echo "  SPEAK NOW - say exactly this line, in your normal voice:"
echo
echo "      \"$LINE\""
echo
echo "  You have ${WAIT}s. Speak toward the microphone."
echo "================================================================"
for i in $(seq "$WAIT" -1 1); do printf '\r  ...%2ds ' "$i"; sleep 1; done
printf '\r  listening window closed   \n'

fi
# WAIT FOR THE ROW, do not guess how long the watcher needs. A fixed 14 s sleep read the log before the row
# existed (measured 2026-12-12: the drill reported "the watcher wrote no row" while the very next report showed
# it). Poll for growth, with a bounded ceiling so a broken watcher still ends the drill.
if [[ -n "$FROM_ROW" ]]; then
  echo "  (--from-row: the row already exists; not waiting for the watcher)"
else
echo "waiting for the watcher to write its row (up to 70s)..."
# Item 415: wait for a MEASUREMENT, not merely for the log to grow. This drill writes its own drill_invoked provenance
# row first, so `wc -l` grew immediately and the loop broke before the session row existed - the entry then reported
# "no row" for a run that had in fact measured one 13 s later. Only a row that records a session counts.
for _ in $(seq 1 70); do
  if python3 - "$LOG" "$ROWS_BEFORE" <<'PYWAIT'
import json, sys
log, before = sys.argv[1], int(sys.argv[2] or 0)
skip = {"heartbeat", "mechanism_started", "drill_invoked", "drill_refused_rig", "playback_ignored",
        "annotation", "retraction"}
rows = [json.loads(l) for l in open(log) if l.strip()] if log else []
measured = [r for r in rows[before:] if r.get("reply_classification") not in skip and not r.get("heartbeat")]
sys.exit(0 if measured else 1)
PYWAIT
  then break; fi
  sleep 1
done
fi

python3 - "$LOG" "$ROWS_BEFORE" "$LINE" "$WER_MAX" "$BEFORE" "$HERE" "$TURN_ID" "$RENDER" <<'PY'
import json, sys, pathlib, subprocess, re

log, rows_before, line, wer_max, before_path, here = sys.argv[1:7]
turn_id = (sys.argv[7] if len(sys.argv) > 7 else "") or ""
render_path = (sys.argv[8] if len(sys.argv) > 8 else "") or ""
rows_before = int(rows_before or 0)
wer_max = float(wer_max)

# $HERE, not __file__: this body arrives on stdin, so __file__ is '<stdin>' and its parent is the CWD. The drill
# is documented as `bash scripts/human_reply_drill.sh` from the repo root, where that resolved to a nonexistent
# module and the drill died at import in the documented invocation (independent review, 2026-12-12).
sys.path.insert(0, here)
from wer import wer  # single implementation (item 363); this drill used to inline a third copy


rows = [json.loads(x) for x in pathlib.Path(log).read_text().splitlines() if x.strip()]
# Heartbeat rows prove the watcher is alive; they are not sessions. Without this filter the drill picked the
# heartbeat as its measured row and reported a verdict about classification "heartbeat" (measured 2026-12-12).
# Neither a beat nor a mechanism-start marker is a session (item 380): both must be ignored here.
# Item 412: this drill's OWN provenance row is not a measurement. Playing a clip writes a drill_invoked row first, and
# without this filter the drill read that row as "the row" and reported "classification is 'drill_invoked'" - a verdict
# about the drill itself instead of about the room. Refused pre-flights are not measurements either.
new = [r for r in rows[rows_before:]
       if not r.get("heartbeat") and not r.get("mechanism_started")
       and r.get("reply_classification") not in ("drill_invoked", "drill_refused_rig", "playback_ignored", "annotation")]
beats = len(rows[rows_before:]) - len(new)
if beats:
    print(f"({beats} heartbeat row(s) ignored while waiting)", flush=True)
print(f"new watcher rows for this drill: {len(new)}")
if not new:
    print(json.dumps({"verdict": "FAIL", "why": "the watcher wrote no row; nothing was measured"}, indent=2))
    sys.exit(4)

row = new[-1]
cls = row.get("reply_classification")
gap = row.get("gap_s")

# The transcript is stored on the CORPUS row (the reaction), not in the watch log. Read it back by turn id
# instead of inferring it: a watch row that says "reply measured" without a stored transcript behind it is
# exactly the kind of claim this drill exists to catch.
transcript = None
tid = row.get("turn_id") or row.get("filed_turn_id") or ""
if tid:
    # $here, not __file__: this body is stdin, so __file__ is '<stdin>' and the sibling path became
    # "reaction_log.py" relative to the CWD - from the repo root (the documented invocation) the transcript
    # readback could not run at all (same defect class as the import above; independent review, 2026-12-12).
    q = subprocess.run([sys.executable, str(pathlib.Path(here, "reaction_log.py")),
                        "query", "--reaction-only", "--k", "40"], capture_output=True, text=True)
    if q.returncode == 0 and q.stdout.strip():
        try:
            data = json.loads(q.stdout)
        except json.JSONDecodeError:
            data = {}
        for r in data.get("rows", []):
            if r.get("turn_id") == tid:
                transcript = (r.get("next_turn") or {}).get("transcript")
                break
# Item 409: the reaction_log lookup above only answers for a corpus row. A watcher-captured reply is not stored there, so
# this drill used to score transcript=None - WER None - and read PASS purely because *a* reply existed, without ever
# knowing what was said. The word check added in item 405 already holds the words on the row itself.
transcript_source = "reaction_log (corpus row)" if transcript else None
wc = row.get("word_check") or {}
if transcript is None:
    # The refusal is checked FIRST: a row the word check rejected must never lend its words as a reply transcript,
    # whatever its classification field says afterwards (review finding: a row carrying both downgraded_from and
    # reply_measured used to take the branch below and hand over the rejected words).
    if row.get("downgraded_from"):
        transcript_source = None
    elif cls == "reply_measured" and wc.get("verdict") == "SPEECH" and (wc.get("words") or "").strip():
        transcript = wc["words"].strip()
        transcript_source = "row word_check (item 405 transcription of the reply window)"
    elif False:
        # Refute condition (item 409): words produced while REJECTING a candidate must never be offered as a reply
        # transcript - that would reuse the same evidence for the opposite claim.
        transcript_source = None
        wc_refused_words = (wc.get("words") or "").strip()
    else:
        wc_refused_words = None
score = round(wer(line, transcript), 3) if transcript else None

payload = {"row": {"at": row.get("at"), "reply_classification": cls, "gap_s": gap,
                   "playbacks_in_session": row.get("playbacks_in_session"),
                   "clock_measured": row.get("clock_measured"),
                   "recorder_lost_s": row.get("recorder_lost_s")},
           "scripted_line": line, "transcript": transcript, "transcript_source": transcript_source,
           "wer": score, "wer_max": wer_max}
# Item 392: item 391 can report a dead input (input_dead_or_muted / rig_problem). The drill predates it and used to
# report that as "the watcher did not measure a reply", which blames the speaker for a muted microphone. This verdict
# is only ever reached when there is NO measured reply, so it cannot hide a pass.
newest = new[-1] if new else {}
rig = (newest.get("refusal_code") == "input_dead_or_muted") or bool(newest.get("rig_problem"))
if rig and cls != "reply_measured":
    payload["verdict"] = "RIG_FAILURE"
    # the measurement travels with the verdict (item 392b), not only inside the sentence
    payload["capture_peak"] = newest.get("capture_peak")
    payload["dead_input_bound"] = newest.get("dead_input_bound")
    payload["refusal_code"] = newest.get("refusal_code")
    payload["why"] = (f"the microphone was not hearing the room: {newest.get('refusal_code')!r} with a loudest "
                      f"frame of {newest.get('capture_peak')} against the {newest.get('dead_input_bound')} bound. "
                      f"This is NOT a judgement of the speaker - nothing was recorded, so speaking again before the "
                      f"input is fixed would fail the same way. Check the source device, its mute state and its "
                      f"level, then re-run this drill.")
    print(json.dumps(payload, indent=2))
    before = json.loads(pathlib.Path(before_path).read_text()) if pathlib.Path(before_path).is_file() else {}
    print("counts before:", json.dumps(before.get("counts", {})))
    sys.exit(6)
ok = cls == "reply_measured"
if score is not None:
    ok = ok and score <= wer_max
if ok and transcript is None:
    # Item 409(b): a reply whose words could not be read is NOT a pass - and that includes its EXIT CODE, or a caller
    # reading rc would be told this run succeeded (review finding: the payload said UNVERIFIED_TEXT while the drill
    # still exited 0).
    ok = False
    payload["verdict"] = "UNVERIFIED_TEXT"
    payload["why"] = ("a reply was measured but its words could not be read, so nothing can be said about WHAT was "
                      "said - this run is recorded, and it is not a pass")
elif ok:
    payload["verdict"] = "PASS"
else:
    payload["verdict"] = "FAIL"
if cls != "reply_measured":
    payload["why"] = (f"classification is {cls!r}: the watcher did not measure a reply "
                      f"(see every row it wrote above for the reason it gave)")
# Item 408: a measured reply that nobody can attribute is not corpus material. When the operator names the turn this
# run answers, append an annotation carrying that turn - never edit the row, and never invent a turn.
if turn_id and cls == "reply_measured" and row.get("at"):
    q = subprocess.run([sys.executable, str(pathlib.Path(here, "annotate_row.py")),
                        "--log", log, "--at", row["at"], "--verdict", "HUMAN_REPLY", "--turn-id", turn_id,
                        "--evidence", json.dumps({"drill": True, "scripted_line": line, "render": render_path,
                                                  "gap_s": gap, "wer": score}),
                        "--reason", f"the drill played turn {turn_id}'s prompt and this reply follows it in the same capture",
                        "--execute"], capture_output=True, text=True)
    payload["attribution"] = ({"turn_id": turn_id, "annotated": q.returncode == 0,
                               "detail": (q.stderr or "").strip()[-200:]})
elif cls == "reply_measured":
    payload["attribution"] = {"turn_id": None, "annotated": False,
                              "detail": "no --turn-id given: this reply is reported but is NOT corpus material (item 408)"}

print(json.dumps(payload, indent=2))
print(json.dumps(payload, indent=2))

before = json.loads(pathlib.Path(before_path).read_text()) if pathlib.Path(before_path).is_file() else {}
print("counts before:", json.dumps(before.get("counts", {})))
sys.exit(0 if ok else 5)
PY
RC=$?
echo
echo "day report AFTER:"
python3 "$HERE/play_watcher.py" --report --log "$LOG" | python3 -c "
import json,sys
d=json.load(sys.stdin); print(json.dumps({'counts': d.get('counts'), 'reply_rate': d.get('rates',{}).get('reply_rate')}, indent=2))"
rm -f "$BEFORE"
exit $RC
