#!/bin/sh
# One supervised UAT cycle. Called by the systemd timer or the launchd job.
# Reads NON-SECRET settings from $UAT_CONFIG (default ~/.config/uat-swarm/env).
# Secrets never go in that file: the local model needs none, and the paid
# provider (explicit opt-in only) reads credentials from its own login.
set -eu
REPO="${UAT_REPO:-__REPO__}"
VENV="${UAT_VENV:-__VENV__}"
CONFIG="${UAT_CONFIG:-$HOME/.config/uat-swarm/env}"
if [ -f "$CONFIG" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$CONFIG"
  set +a
fi
cd "$REPO"
exec "$VENV/bin/python" -m src.swarm.supervisor --once
