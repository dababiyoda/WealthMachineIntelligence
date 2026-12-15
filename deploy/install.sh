#!/bin/sh
# Install the UAT swarm supervisor on this computer (macOS launchd or Linux systemd --user).
#
#   deploy/install.sh            # install files only; nothing is enabled or started
#   deploy/install.sh --enable   # also load the weekly schedule (Monday 08:41 New York)
#   deploy/install.sh --dry-run  # print what would be done
#
# Idempotent: re-running changes only what differs. Never stores secrets: the config
# file it writes holds non-secret settings, and it refuses to proceed if that file
# contains anything that looks like a key or token. Prints every action it takes.
set -eu

ENABLE=0
DRY=0
REPO="$(cd "$(dirname "$0")/.." && pwd)"
VENV="${UAT_VENV:-$REPO/.venv-uat}"
STATE="${UAT_STATE_DIR:-$HOME/.local/share/uat-swarm}"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/uat-swarm"
PYTHON="${PYTHON:-python3}"

for arg in "$@"; do
  case "$arg" in
    --enable) ENABLE=1 ;;
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 64 ;;
  esac
done

say() { echo "install: $*"; }
run() { say "$*"; [ "$DRY" -eq 1 ] || "$@"; }

# write $2 (content on stdin) to $1 only if it differs
put() {
  tmp="$(mktemp)"; cat > "$tmp"
  if [ -f "$1" ] && cmp -s "$tmp" "$1"; then
    say "unchanged $1"; rm -f "$tmp"; return 0
  fi
  if [ "$DRY" -eq 1 ]; then say "would write $1"; rm -f "$tmp"; return 0; fi
  mkdir -p "$(dirname "$1")"; mv "$tmp" "$1"; chmod "${2:-644}" "$1"; say "wrote $1"
}

OS="$(uname -s)"
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || { echo "install: Python >= 3.11 required ($PYTHON)" >&2; exit 1; }

# 1. virtual environment with only what the swarm needs
# UAT_VENV_SYSTEM_SITE=1 lets the venv see a kernel package already installed system-wide
# (for hosts that cannot fetch the private Kernel archive themselves).
if [ ! -x "$VENV/bin/python" ]; then
  if [ "${UAT_VENV_SYSTEM_SITE:-0}" = "1" ]; then
    run "$PYTHON" -m venv --system-site-packages "$VENV"
  else
    run "$PYTHON" -m venv "$VENV"
  fi
else
  say "venv exists at $VENV"
fi
KERNEL="$(sed -n 's/.*"\(uniimente-kernel-boundaries @ [^"]*\)".*/\1/p' "$REPO/pyproject.toml" | head -1)"
if [ "$DRY" -eq 0 ] && "$VENV/bin/python" -c 'import adapters.contract_validation' 2>/dev/null; then
  say "kernel boundaries package already installed"
else
  run "$VENV/bin/python" -m pip install --quiet "$KERNEL" || {
    echo "install: could not fetch the Kernel boundaries package ($KERNEL)." >&2
    echo "install: give this host GitHub access to it, or set UAT_VENV_SYSTEM_SITE=1 where it is installed." >&2
    exit 1; }
fi

# 2. state directory (ledger, artifacts, supervisor state) and non-secret config
run mkdir -p "$STATE"
CONF="$CONF_DIR/env"
if [ -f "$CONF" ]; then
  say "config exists at $CONF (left as is)"
else
  put "$CONF" 600 <<EOF
# UAT swarm settings (NON-SECRET). Never put API keys or tokens in this file.
UAT_LEDGER_PATH=$STATE/ledger.jsonl
UAT_OUT_DIR=$STATE
UAT_FOCUS="capital-light digital businesses an agent-only team can deliver"
UAT_MODEL_PROVIDER=local
LLM_BASE_URL=http://127.0.0.1:11434/v1
LLM_MODEL=qwen3.5:4b
LLM_TIMEOUT_SECONDS=300
UAT_MAX_MODEL_CALLS=60
UAT_CYCLE_BUDGET_USD=25
UAT_MIN_FREE_MB=1024
# Optional failover chain (explicit; a paid entry only if you write it here):
# UAT_MODEL_CHAIN="local:qwen3.5:4b, local:qwen2.5:1.5b@http://127.0.0.1:8080/v1"
EOF
fi
if [ -f "$CONF" ] && grep -v '^[[:space:]]*#' "$CONF" | grep -Eiq '(api_key|apikey|secret|token|password|sk-)[^#]*='; then
  echo "install: $CONF looks like it contains a secret; remove it (secrets never go in this file)" >&2
  exit 1
fi

# 3. the cycle wrapper with this checkout's paths
RUN="$CONF_DIR/run-cycle.sh"
sed -e "s#__REPO__#$REPO#g" -e "s#__VENV__#$VENV#g" "$REPO/deploy/run-cycle.sh" | put "$RUN" 755

# 4. the schedule (written, not enabled, unless --enable)
if [ "$OS" = "Darwin" ]; then
  PLIST="$HOME/Library/LaunchAgents/com.uniimente.uat.plist"
  run mkdir -p "$STATE/logs"
  sed -e "s#__RUN__#$RUN#g" -e "s#__LOGDIR__#$STATE/logs#g" \
    "$REPO/deploy/launchd/com.uniimente.uat.plist" | put "$PLIST" 644
  if [ "$ENABLE" -eq 1 ]; then
    run launchctl bootout "gui/$(id -u)/com.uniimente.uat" 2>/dev/null || true
    run launchctl bootstrap "gui/$(id -u)" "$PLIST"
    say "enabled: launchd job com.uniimente.uat (Mondays 08:41 local time)"
  else
    say "not enabled (pass --enable to load the launchd job)"
  fi
else
  UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  sed -e "s#__RUN__#$RUN#g" "$REPO/deploy/systemd/uat-swarm.service" | put "$UNIT_DIR/uat-swarm.service" 644
  put "$UNIT_DIR/uat-swarm.timer" 644 < "$REPO/deploy/systemd/uat-swarm.timer"
  if [ "$ENABLE" -eq 1 ]; then
    run systemctl --user daemon-reload
    run systemctl --user enable --now uat-swarm.timer
    say "enabled: uat-swarm.timer (Mondays 08:41 America/New_York)."
    say "for runs while logged out: loginctl enable-linger $(id -un)"
  else
    say "not enabled (pass --enable to start the weekly timer)"
  fi
fi

say "done. Run one cycle by hand: $RUN"
say "kill switch: set UAT_SWARM_PAUSED=1 in $CONF"
