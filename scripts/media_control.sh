#!/usr/bin/env bash
# Media control script for Stacy's mpv player and any MPRIS player
# Usage: media_control.sh [play|pause|toggle|next|prev|stop]

ACTION="${1:-toggle}"

case "$ACTION" in
    play)       playerctl play 2>/dev/null ;;
    pause)      playerctl pause 2>/dev/null ;;
    toggle)     playerctl play-pause 2>/dev/null ;;
    next|skip)  playerctl next 2>/dev/null ;;
    prev|back)  playerctl previous 2>/dev/null ;;
    stop)
        playerctl stop 2>/dev/null || true
        pkill -f "input-ipc-server=/tmp/stacy-mpv.sock" 2>/dev/null || true
        ;;
    status)     playerctl metadata --format "{{status}}: {{artist}} - {{title}}" 2>/dev/null ;;
    *)          echo "Usage: $0 [play|pause|toggle|next|prev|stop|status]" ;;
esac
