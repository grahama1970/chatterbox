#!/usr/bin/env bash
# The day's evidence for the play watcher, in one readout: what it captured, what it heard, how long
# it has been up, and whether it restarted. Item 347.
#   scripts/watch_report.sh
# Prints "not exercised" rather than 0 % when no playback has occurred - an unexercised unit is not a
# zero rate, and the difference decides whether automatic supply is achievable here.
set -uo pipefail
UNIT=chatterbox-play-watcher.service
LOG=/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl
HERE=$(dirname "$0")

echo "== unit =="
systemctl --user is-enabled "$UNIT" 2>/dev/null | sed 's/^/enabled: /'
systemctl --user is-active  "$UNIT" 2>/dev/null | sed 's/^/active : /'
systemctl --user show "$UNIT" -p NRestarts --value 2>/dev/null | sed 's/^/restarts: /'
systemctl --user show "$UNIT" -p ActiveEnterTimestamp --value 2>/dev/null | sed 's/^/since  : /'
systemctl --user show "$UNIT" -p MainPID --value 2>/dev/null | sed 's/^/pid    : /'
echo "linger : $(loginctl show-user "$USER" -p Linger --value 2>/dev/null)"
# "Process alive but not subscribed" is a failure mode the unit cannot show on its own: systemd reports
# active while the watcher is deaf. Check for the pactl child, and say DEAF rather than healthy.
PID=$(systemctl --user show "$UNIT" -p MainPID --value 2>/dev/null)
SUB=$(pgrep -P "$PID" -a 2>/dev/null | grep -c "pactl subscribe" || true)
if [[ "$(systemctl --user is-active "$UNIT" 2>/dev/null)" == active && "${SUB:-0}" -ge 1 ]]; then
  echo "health : HEALTHY (subscribed, ${SUB} pactl child)"
elif [[ "${SUB:-0}" -ge 1 ]]; then
  echo "health : running-but-not-a-unit"
else
  echo "health : DEAF - active but no pactl subscription; it is not noticing playbacks"
fi
echo
echo "== captured =="
python3 "$HERE/play_watcher.py" --report --log "$LOG"
echo
echo "== restarts in the log =="
if [[ -f /mnt/storage12tb/skills/chatterbox-speak/outputs/play-watcher.log ]]; then
  grep -c "microphone .*reply window" /mnt/storage12tb/skills/chatterbox-speak/outputs/play-watcher.log \
    | sed 's/^/watcher starts recorded: /'
  grep -E "Traceback|Error|refused" /mnt/storage12tb/skills/chatterbox-speak/outputs/play-watcher.log | tail -3
fi
