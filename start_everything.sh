#!/bin/bash
# start_everything.sh — bring the whole Master AI stack up at login.
#
# Safe to run any time: every step checks first and only starts what is
# missing, so running it twice never doubles anything up. Runs from
# ~/.config/autostart/start-everything.desktop at login; run it by hand
# whenever something looks down.
#
#   start_everything.sh            start everything, then show a summary
#   start_everything.sh --status   only show what is up and what is down
#
# Log: ~/.local/state/start_everything.log
set -u

LOG="$HOME/.local/state/start_everything.log"
mkdir -p "$(dirname "$LOG")"
STATUS_ONLY=0
[ "${1:-}" = "--status" ] && STATUS_ONLY=1

log() { printf '%s %s\n' "$(date '+%F %T')" "$*" >>"$LOG"; }

# Core user services, in start order. systemctl start is a no-op for one
# that is already running. bc-title-relay is left out on purpose: its script
# (~/scripts/bc_title_relay.py) no longer exists and it only crash-loops.
SERVICES=(
  pipewire pulseaudio
  nv-proxy claf claf-agent opencode-go-relay
  sensei-bridge master-ai-ui master-ai-tts master-ai-scheduler
  hermes-gateway telegram-gateway
  agent-command-center ai-controller-goal-runner
  tabby-link tabby-webui-tunnel
  bt-autoconnect gip-audio-watchdog a-button-double-tap-enter
  fairchance-bot session-limits-dashboard nvidia-key-rotate-watcher
  no-mistakes-daemon-46006fdb
)

up=()
down=()

check_service() {
  if systemctl --user is-active --quiet "$1.service"; then up+=("$1"); else down+=("$1"); fi
}

start_services() {
  local s
  for s in "${SERVICES[@]}"; do
    systemctl --user cat "$s.service" >/dev/null 2>&1 || { log "skip $s (no unit)"; continue; }
    if ! systemctl --user is-active --quiet "$s.service"; then
      log "starting $s"
      systemctl --user start "$s.service" >>"$LOG" 2>&1 &
    fi
  done
  wait
}

# Sensei: the tmux session with the master_ai.py supervisor loop.
start_sensei() {
  bash "$HOME/scripts/master_ai_autostart.sh" >>"$LOG" 2>&1
}
sensei_up() {
  tmux list-panes -a -F '#{pane_current_command} #{pane_start_command}' 2>/dev/null | grep -q 'master_ai' \
    || pgrep -f '[m]aster_ai.py' >/dev/null
}

# AI Controller (Tahuti voice + gamepad). Goes through the controller's own
# start-all.sh, never raw systemctl: it starts voice-bridge first and waits
# for :8002 before push-to-talk, or the first recording breaks. (The GTK
# launcher window is only a status panel; closing it is normal.)
CONTROLLER_SERVICES=(antimicrox-autoload voice-bridge ptt-pynput controller-legend ai-slide-keyboard)
controller_up() {
  local s
  for s in "${CONTROLLER_SERVICES[@]}"; do
    systemctl --user is-active --quiet "$s.service" || return 1
  done
}
start_controller() {
  controller_up && return 0
  log "starting ai-controller services (start-all.sh)"
  bash "$HOME/ai-controller/scripts/start-all.sh" >>"$LOG" 2>&1
}

# Chrome: launched BLANK (no URL) so the Sensei extension can bind; work
# tabs are opened later through the MCP group, never from here.
start_chrome() {
  pgrep -x chrome >/dev/null && return 0
  log "starting chrome (blank)"
  setsid nohup google-chrome >/dev/null 2>&1 </dev/null &
}
chrome_up() { pgrep -x chrome >/dev/null; }

# Tabby (tablet) — reachability only; its own boot scripts run its stack.
tabby_up() {
  timeout 10 ssh -o ConnectTimeout=6 -o BatchMode=yes -p 8022 100.116.62.2 \
    'curl -sf -m 4 http://127.0.0.1:9120/ >/dev/null' 2>/dev/null
}

if [ "$STATUS_ONLY" = 0 ]; then
  log "=== start_everything (pid $$) ==="
  # At login the desktop and network are still settling.
  [ -n "${START_EVERYTHING_AUTOSTART:-}" ] && sleep 8
  start_services
  start_sensei
  start_controller
  start_chrome
  sleep 4
fi

for s in "${SERVICES[@]}"; do
  systemctl --user cat "$s.service" >/dev/null 2>&1 && check_service "$s"
done
sensei_up && up+=("sensei") || down+=("sensei")
controller_up && up+=("controller") || down+=("controller")
chrome_up && up+=("chrome") || down+=("chrome")
tabby_up && up+=("tabby") || down+=("tabby")

total=$(( ${#up[@]} + ${#down[@]} ))
if [ ${#down[@]} -eq 0 ]; then
  summary="All ${total} up."
else
  summary="${#up[@]} of ${total} up. Down: ${down[*]}"
fi
log "$summary"
echo "$summary"
if [ "$STATUS_ONLY" = 0 ] && command -v notify-send >/dev/null; then
  notify-send -a "Master AI" "Master AI stack" "$summary" 2>/dev/null || true
fi
[ ${#down[@]} -eq 0 ]
