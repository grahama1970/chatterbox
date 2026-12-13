#!/usr/bin/env bash
# The lane's one human step, as a single command (item 414).
#
#   bash scripts/listen_once.sh
#
# No flags to remember. It checks the rig, waits for a clean capture window (or refuses in one sentence), plays the
# prompt, tells you exactly when to speak and for how long, and ends with ONE plain word plus the receipt path:
#
#   PASS         a reply was measured AND its words could be read
#   UNMEASURED   nothing was measured, or the reply's words could not be read - NOT a pass
#   RIG_FAILURE  the microphone was not hearing the room; nothing was recorded
#   BUSY         a playback was inside the capture window; nothing was played and nothing was wasted
#
# The vocabulary is the instrument: PASS is printed only when a reply was measured and transcribed, because a cheerful
# word over an unmeasured run is the same defect as a false reply row.
#
# Testing without the device: CHATTERBOX_LOG points at a scratch log, CHATTERBOX_WINDOW_S / CHATTERBOX_MAX_WAIT_S
# override the guard, and CHATTERBOX_TURN_ID supplies a turn id.
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
LOG=${CHATTERBOX_LOG:-/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl}
WINDOW_S=${CHATTERBOX_WINDOW_S:-20}
MAX_WAIT_S=${CHATTERBOX_MAX_WAIT_S:-20}

# A turn id by DEFAULT: a reply nobody can attribute is not corpus material (item 408), and asking a person to invent
# one is how that rule silently stops being applied.
TURN_ID=${CHATTERBOX_TURN_ID:-}
if [[ -z "$TURN_ID" ]]; then
  TURN_ID="turn-$(date +%Y%m%dT%H%M%S)"
fi
if [[ -z "$TURN_ID" ]]; then
  echo "BUSY" >&2
  echo "  could not derive a turn id, and a reply without one cannot enter the corpus (item 408). Nothing was played." >&2
  exit 8
fi

echo "listen once - turn $TURN_ID"
echo "  this takes about 20 seconds: a short prompt plays, then you say one line out loud."
echo

OUT=$(mktemp /tmp/listen-once-XXXXXX)
trap 'rm -f "$OUT"' EXIT
# Item 416, measured: letting the drill synthesize with espeak-ng put a SECOND audio stream on the machine (espeak opens
# its own sink-input even with -w/--stdout/-q, and no AUDIODEV/ALSOFT variable suppresses it). The watcher counted that
# stream, so every synthesized run was playbacks_in_session 2 and could never be a measurable session. A stored clip
# means the run makes exactly ONE sound: the prompt.
PROMPT_CLIP=${CHATTERBOX_PROMPT_CLIP:-$HERE/assets/prompt.wav}
RENDER_ARG=()
if [[ -f "$PROMPT_CLIP" ]]; then
  RENDER_ARG=(--render "$PROMPT_CLIP")
  echo "  prompt: $(basename "$PROMPT_CLIP") in this checkout (nothing is synthesized, so only one sound plays)."
else
  echo "  prompt: no stored clip at $PROMPT_CLIP, so the drill will synthesize one with espeak-ng - that opens a second"
  echo "          audio stream and the run may merge into an unmeasurable session. Nothing is lost if it does."
fi
bash "$HERE/human_reply_drill.sh" --turn-id "$TURN_ID" --log "$LOG" \
     --window-s "$WINDOW_S" --max-wait-s "$MAX_WAIT_S" "${RENDER_ARG[@]}" >"$OUT" 2>&1
RC=$?

# Map the drill's verdict onto the four words a person needs, and be strict: PASS requires a measured reply AND words.
python3 - "$OUT" "$RC" "$LOG" "$TURN_ID" "$HERE" <<'PY'
import json, pathlib, subprocess, sys

out_path, rc, log, turn = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
# Item 415b, found live: inside a stdin heredoc __file__ is not the script, so this resolved to the CALLER's cwd,
# the chain receipt never ran, and every outcome printed "the chain receipt DISAGREES" because the receipt file
# contained a "can't open file" error instead of a verdict. The directory is passed in explicitly.
scripts_dir = pathlib.Path(sys.argv[5])
raw = pathlib.Path(out_path).read_text()

def payloads(text):
    dec = json.JSONDecoder()
    i = 0
    while True:
        i = text.find("{", i)
        if i < 0:
            return
        try:
            obj, _ = dec.raw_decode(text[i:])
        except json.JSONDecodeError:
            i += 1
            continue
        yield obj
        i += 1

payload = None
for obj in payloads(raw):
    # Item 414: a RIG_FAILURE payload carries no "row" (nothing was captured), so requiring one here dropped the rig
    # verdict and the front door then told the person "nobody's voice was captured" for a MUTED MICROPHONE. The payload
    # is any object with a verdict and the drill's scripted_line marker.
    if isinstance(obj, dict) and "verdict" in obj and ("row" in obj or "scripted_line" in obj or "why" in obj):
        payload = obj

verdict = (payload or {}).get("verdict")
cls = ((payload or {}).get("row") or {}).get("reply_classification")
transcript = (payload or {}).get("transcript")

if rc == 8 or "refusing before playing anything: a playback is still inside" in raw:
    word, why = "BUSY", "a playback was inside the capture window, so nothing was played - re-run in a few seconds"
elif rc == 3:
    word, why = "BUSY", "the play-watch log could not be read, so I could not tell whether the window was clean"
elif rc == 6 or verdict == "RIG_FAILURE" or cls == "input_dead_or_muted" or (payload or {}).get("refusal_code") == "input_dead_or_muted":
    word, why = "RIG_FAILURE", "the microphone was not hearing the room; this is not a failed attempt by you"
elif cls == "reply_measured" and transcript:
    word, why = "PASS", f"a reply was measured and its words were read: {transcript!r}"
elif cls == "reply_measured":
    word, why = "UNMEASURED", "a reply was measured, but its words could not be read - so nothing can be said about what was said"
else:
    word, why = "UNMEASURED", f"nothing was measured ({cls or 'no row'}); nobody's voice was captured in the window"

print()
print(f"RESULT: {word}")
print(f"  {why}")
row_at = ((payload or {}).get("row") or {}).get("at")
if row_at:
    q = subprocess.run([sys.executable, str(scripts_dir / "chain_receipt.py"),
                        "--at", row_at, "--json"], capture_output=True, text=True)
    print(f"  row     : {row_at}")
    rec = pathlib.Path(f"/tmp/listen-once-{turn}.chain.json")
    if q.returncode == 0:
        rec.write_text(q.stdout)
        d = json.loads(q.stdout)
        print(f"  corpus  : eligible={d['corpus_decision']['corpus_eligible']} - {d['corpus_decision']['why']}")
        print(f"  receipt : {rec}")
    else:
        # Item 415(b): the person's word and the instrument's evidence must agree. If the chain receipt disagrees, say
        # so here rather than printing an outcome with no backing - silence would read as agreement.
        rec.write_text(q.stdout + "\n--- stderr ---\n" + q.stderr)
        print(f"  receipt : {rec} (the chain receipt DISAGREES with this outcome - read it before trusting the word)")
print(f"  turn    : {turn}")

# Item 432: the presence signal. No audio feature separates a bleed from a soft human voice on this mic, so a measured
# reply is usable only when the person says they spoke. Asked only for a measured reply, only on a terminal, and the
# answer is recorded against THIS row - a decline is written as a denial so the evidence survives either way.
if word == "PASS" and sys.stdin.isatty():
    try:
        ans = input("  did you actually speak during that reply window? [y/N] ").strip().lower()
    except EOFError:
        ans = ""
    spoke = "yes" if ans.startswith("y") else "no"
    c = subprocess.run([sys.executable, str(scripts_dir / "confirm_reply.py"), "--at", row_at,
                        "--spoke", spoke, "--reason", "answered by the operator at the entry command"],
                       capture_output=True, text=True)
    print(f"  presence: {spoke} - {'recorded' if c.returncode == 0 else 'REFUSED: ' + (c.stderr or '').strip()[:120]}")
elif word == "PASS":
    print("  presence: NOT RECORDED (no terminal to ask on) - this reply is not usable until "
          f"`scripts/confirm_reply.py --at {row_at} --spoke yes` is run")

sys.exit(0 if word == "PASS" else (1 if word == "UNMEASURED" else (6 if word == "RIG_FAILURE" else 8)))
PY
exit $?
