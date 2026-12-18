#!/usr/bin/env bash
# Feed the default PipeWire mic into :8020's PCM socket. Stop: systemctl --user stop embry-pcm-feeder
set -euo pipefail
SRC="$(pactl get-default-source)"
cd "$HOME/workspace/experiments/RealtimeSTT"
exec "$HOME/workspace/experiments/RealtimeSTT/.venv/bin/python" "$HOME/workspace/experiments/chatterbox/scripts/pcm_mux_feeder.py"
