#!/bin/bash
# ─────────────────────────────────────────────────────────
# Emit JSON state for eww whenever /tmp/stacy_state changes.
# Used as a deflisten source in eww.yuck
# ─────────────────────────────────────────────────────────

STATE_FILE="/tmp/stacy_state"

emit_state() {
    if [ ! -f "$STATE_FILE" ]; then
        echo '{"visible": true, "icon": "󰍮", "class": "stacy-off", "state": "OFF"}'
        return
    fi

    STATE=$(cat "$STATE_FILE" 2>/dev/null)
    case "$STATE" in
        LISTENING)
            echo '{"visible": true, "icon": "󰍬", "class": "stacy-listening", "state": "LISTENING"}'
            ;;
        PROCESSING)
            echo '{"visible": true, "icon": "󰑮", "class": "stacy-processing", "state": "PROCESSING"}'
            ;;
        SPEAKING)
            echo '{"visible": true, "icon": "󰔊", "class": "stacy-speaking", "state": "SPEAKING"}'
            ;;
        IDLE)
            echo '{"visible": true, "icon": "󰍭", "class": "stacy-idle", "state": "IDLE"}'
            ;;
        *)
            echo '{"visible": true, "icon": "󰍮", "class": "stacy-off", "state": "OFF"}'
            ;;
    esac
}

# Initial state
emit_state

# Watch for changes — event-driven if inotifywait available, else polling
if command -v inotifywait &>/dev/null; then
    while true; do
        inotifywait -qq -e modify -e create -e delete "$STATE_FILE" 2>/dev/null
        emit_state
    done
else
    LAST=""
    while true; do
        CURRENT=$(cat "$STATE_FILE" 2>/dev/null || echo "OFF")
        if [ "$CURRENT" != "$LAST" ]; then
            LAST="$CURRENT"
            emit_state
        fi
        sleep 0.3
    done
fi
