#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────
# stacy.sh — Control Stacy daemon via systemd
#
#   ./stacy.sh on    — start Stacy in background (systemd)
#   ./stacy.sh off   — stop Stacy
#   ./stacy.sh logs  — open a floating kitty tailing stacy.log
# ──────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
LOG_FILE="$SCRIPT_DIR/stacy.log"
SERVICE="stacy.service"

_ok()   { echo -e "\033[1;32m✔\033[0m $*"; }
_err()  { echo -e "\033[1;31m✘\033[0m $*" >&2; }
_info() { echo -e "\033[1;34mℹ\033[0m $*"; }

case "${1:-}" in

  on)
    if systemctl --user is-active --quiet "$SERVICE"; then
      _info "Stacy is already running."
    else
      systemctl --user start "$SERVICE"
      _ok "Stacy started."
    fi
    ;;

  off)
    if systemctl --user is-active --quiet "$SERVICE"; then
      systemctl --user stop "$SERVICE"
      _ok "Stacy stopped."
    else
      _info "Stacy is not running."
    fi
    ;;

  restart)
    systemctl --user restart "$SERVICE"
    _ok "Stacy restarted."
    ;;

  logs)
    if [ ! -f "$LOG_FILE" ]; then
      _err "Log file not found: $LOG_FILE"
      exit 1
    fi
    # Open a floating kitty window tailing the log (same style as run.sh)
    bspc rule -a "stacy-logs" state=floating center=true rectangle=1100x500+0+0 2>/dev/null || true
    kitty \
      --title "Stacy Logs" \
      --class "stacy-logs" \
      --app-id "stacy-logs" \
      -o remember_window_size=no \
      -o initial_window_width=1100 \
      -o initial_window_height=500 \
      tail -f "$LOG_FILE" &
    disown
    ;;

  status)
    systemctl --user status "$SERVICE"
    ;;

  *)
    echo "Usage: $(basename "$0") {on|off|restart|logs|status}"
    exit 1
    ;;

esac
