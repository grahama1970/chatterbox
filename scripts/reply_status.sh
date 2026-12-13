#!/usr/bin/env bash
# Item 434(c): ONE line that answers only the question a person asks - has this lane ever recorded a usable human reply,
# and if not, what is it waiting for. No rates, no buckets, no instrument talk, no unsolicited advice.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG="${CHATTERBOX_LOG:-/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl}"

python3 - "$HERE" "$LOG" <<'PY'
import json, pathlib, subprocess, sys
here, log = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
q = subprocess.run([sys.executable, str(here / "day_readout.py"), "--log", str(log), "--json",
                    "--out-dir", "/tmp/reply-status-readout"], capture_output=True, text=True)
if q.returncode != 0 or not q.stdout.strip():
    print(f"cannot answer: the readout did not run ({q.returncode}). Nothing is being claimed either way.")
    raise SystemExit(1)
d = json.loads(q.stdout)
h = d.get("human_replies") or {}
usable = d.get("usable_replies")
if usable is None:
    usable = h.get("attributed_to_a_known_playback")
awaiting = h.get("awaiting_presence_confirmation") or []
denied = h.get("denied_by_the_operator") or []
if usable:
    print(f"YES - {usable} usable human reply row(s) on record.")
else:
    if awaiting:
        waiting = (f"your confirmation on {len(awaiting)} measured reply row(s), "
                   f"e.g. `python3 scripts/confirm_reply.py --at {awaiting[0]} --spoke yes`")
    elif denied:
        waiting = "a reply you speak and confirm (the row(s) on record are ones you said were not you)"
    else:
        waiting = "one reply that you speak and confirm - run `bash scripts/reply_try.sh`"
    print(f"NO - no usable human reply has ever been recorded. Waiting for: {waiting}.")
PY
