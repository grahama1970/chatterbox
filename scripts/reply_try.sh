#!/usr/bin/env bash
# Item 433: THE one command for a human reply attempt. No flags. It says what would count BEFORE it runs, checks the
# window, plays the prompt, measures, prints the lane's own vocabulary, asks the presence question, and writes a receipt
# either way. It never claims a reply; it reports which bucket the run landed in and why.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG="${CHATTERBOX_LOG:-/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RECEIPT_DIR="${CHATTERBOX_RECEIPT_DIR:-/tmp}"
mkdir -p "$RECEIPT_DIR"
RECEIPT="$RECEIPT_DIR/reply-try-$STAMP.json"

echo "=============================================================="
echo " ONE HUMAN REPLY ATTEMPT"
echo "=============================================================="
echo "WHAT WOULD COUNT AS PROOF, before anything runs:"
echo "  * a session row classified reply_measured, ended by counted_stream_end"
echo "    (a session that ended at the 120 s bound cannot count), and"
echo "  * playbacks_in_session == 1 (a merged session cannot count), and"
echo "  * YOUR OWN confirmation that you spoke, recorded against that row."
echo "WHAT WOULD NOT COUNT:"
echo "  * any capture in an empty room, however much the recogniser 'hears'"
echo "  * a played recording, a test run, or a session you did not speak in"
echo "  * a row without your confirmation - it stays awaiting, not usable"
echo
echo "WHAT YOU DO: when you hear the prompt play, say ONE short line out loud"
echo "  (\"I don't know, what do you think?\") and then wait. About 20 seconds."
echo

# Before-figures, so the receipt can show a delta rather than a claim.
# The figures come from day_readout.py, which OWNS measurability. Reading them from play_watcher --report produced a
# receipt full of nulls (that key does not exist there), and a receipt that reports nulls is worse than no receipt.
rows_figures() {
  python3 "${CHATTERBOX_DAY_READOUT:-$HERE/day_readout.py}" --log "$LOG" --json --out-dir "${CHATTERBOX_RECEIPT_DIR:-/tmp}/reply-try-readout" 2>/dev/null | python3 -c "
import json,sys
try: d=json.load(sys.stdin)
except Exception:
    print('{}'); raise SystemExit
m=d.get('measurability') or {}; h=d.get('human_replies') or {}
print(json.dumps({'could_measure':m.get('could_measure'),'could_not':m.get('could_not_measure'),
                  'not_a_prompt':m.get('not_a_prompt'),'usable':d.get('usable_replies') if d.get('usable_replies') is not None else h.get('attributed_to_a_known_playback'),
                  'awaiting':h.get('awaiting_presence_confirmation'),
                  'confirmed':(h.get('presence_signal') or {}).get('confirmed')}))"
}
BEFORE="$(rows_figures)"

echo "--- window check ---"
python3 "$HERE/clean_window.py" --log "$LOG"; WIN_RC=$?
if [ "$WIN_RC" -ne 0 ]; then
  echo "BUSY - the window is not clean (rc $WIN_RC). Nothing was played. Wait a moment and run this again."
  python3 - "$RECEIPT" "$BEFORE" "$WIN_RC" <<'PY'
import json,sys,datetime
receipt,before,rc=sys.argv[1],json.loads(sys.argv[2]),int(sys.argv[3])
json.dump({"schema":"chatterbox.reply_try.v1","ts":datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00","Z"),
           "outcome":"BUSY","window_rc":rc,"before":before,
           "proves_reply_path":False,
           "why":"the window was not clean, so no playback was made and nothing about the reply path was tested"},
          open(receipt,"w"),indent=2)
print(f"receipt : {receipt}")
PY
  exit 8
fi

echo "--- playing the prompt and measuring (about 20 s) ---"
OUT="$(bash "$HERE/listen_once.sh" 2>&1)"; ENTRY_RC=$?
printf '%s\n' "$OUT"

ROW="$(printf '%s\n' "$OUT" | awk '/row *:/{print $3}' | tail -1)"
AFTER="$(rows_figures)"

echo
echo "--- what the lane recorded ---"
python3 - "$LOG" "$ROW" <<'PY'
import json,sys,pathlib
log,row_at=sys.argv[1],sys.argv[2]
row=None
for line in pathlib.Path(log).read_text().splitlines():
    line=line.strip()
    if not line: continue
    try: r=json.loads(line)
    except json.JSONDecodeError: continue
    if str(r.get("at"))==row_at and r.get("reply_classification"): row=r
if row is None:
    print(f"  no row found for {row_at or '(none printed)'}"); raise SystemExit
cls=row.get("reply_classification")
print(f"  row        : {row_at}")
print(f"  outcome    : {cls}")
print(f"  ended_by   : {row.get('ended_by')}   span {row.get('playback_end_s')}s   "
      f"playbacks_in_session {row.get('playbacks_in_session')}")
rep=row.get("reply") or {}
if rep: print(f"  reply block: peak {rep.get('peak')} rms {rep.get('rms')} dur {rep.get('duration_s')}s")
wc=row.get("word_check") or {}
if wc: print(f"  word check : {wc.get('verdict')} words {str(wc.get('words'))[:40]!r} "
             f"bleed_ratio {wc.get('bleed_ratio')} (recorded, not enforced)")
print()
if cls=="reply_measured":
    print("  THIS IS A REPLY CANDIDATE. It becomes corpus material only after you confirm you spoke:")
    print(f"    python3 scripts/confirm_reply.py --at {row_at} --spoke yes --reason 'I said that line'")
else:
    print(f"  No reply was measured ({cls}). Nothing is broken: this is the lane reporting that the capture")
    print("  contained no reply, which is the honest outcome when nobody speaks into the mic.")
PY

python3 - "$RECEIPT" "$BEFORE" "$AFTER" "$ROW" "$ENTRY_RC" <<'PY'
import json,sys,datetime
receipt,before,after,row,rc=sys.argv[1],json.loads(sys.argv[2]),json.loads(sys.argv[3]),sys.argv[4],int(sys.argv[5])
word={0:"PASS",1:"UNMEASURED",6:"RIG_FAILURE",8:"BUSY"}.get(rc,f"rc {rc}")
json.dump({"schema":"chatterbox.reply_try.v1",
           "ts":datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00","Z"),
           "outcome":word,"entry_rc":rc,"row":row,"before":before,"after":after,
           "usable_after":after.get("usable"),
           "proves_reply_path":bool(after.get("usable",0) > before.get("usable",0)),
           "proves_no_speaker_path":(None if (before.get("could_measure") is None or after.get("could_measure") is None)
                                     else bool(after["could_measure"] == before["could_measure"]+1)),
           "why":("a reply is usable only with the operator's confirmation against its own row; a merged session or a "
                  "bound-ended session cannot count")}, open(receipt,"w"),indent=2)
print(f"\n  receipt    : {receipt}")
bm, am = before.get('could_measure'), after.get('could_measure')
if bm is None or am is None:
    print("  proves     : CANNOT SAY - the measurability figures could not be read; the receipt records that")
else:
    print(f"  proves     : reply path {'YES' if after.get('usable',0)>before.get('usable',0) else 'NO (no usable reply yet)'}"
          f" | no-speaker path {'yes' if am == bm+1 else 'no'}")
PY
exit "$ENTRY_RC"
