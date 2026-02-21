#!/bin/bash
# ─────────────────────────────────────────────────────────
# Stacy Edge Glow Controller (eww)
# Manages screen edge glow windows and pulse animation.
# Used as a deflisten source in eww.yuck → outputs pulse opacity values.
# Opens/closes glow windows as side effects via eww IPC.
# ─────────────────────────────────────────────────────────

STATE_FILE="/tmp/stacy_state"
GLOW_WINDOWS="glow_top glow_bottom glow_left glow_right"
ACTIVE=false

# Initial: no glow
echo "0"

open_glow() {
    sleep 0.15  # let stacy_state deflisten catch up first
    for w in $GLOW_WINDOWS; do
        eww open "$w" 2>/dev/null &
    done
    wait
}

close_glow() {
    for w in $GLOW_WINDOWS; do
        eww close "$w" 2>/dev/null &
    done
    wait
}

# ── Main loop ──────────────────────────────────────────
while true; do
    STATE=$(cat "$STATE_FILE" 2>/dev/null || echo "OFF")

    # ── Glow window lifecycle ──
    if [[ "$STATE" != "OFF" && "$ACTIVE" == "false" ]]; then
        open_glow
        ACTIVE=true
    elif [[ "$STATE" == "OFF" && "$ACTIVE" == "true" ]]; then
        close_glow
        ACTIVE=false
        echo "0"
    fi

    # ── Pulse animation when active ──
    if [[ "$ACTIVE" == "true" ]]; then
        case "$STATE" in
            LISTENING)   hi=0.65; lo=0.30; delay=1.0  ;;
            PROCESSING)  hi=0.80; lo=0.25; delay=0.35 ;;
            SPEAKING)    hi=0.70; lo=0.30; delay=0.70 ;;
            IDLE)        hi=0.30; lo=0.10; delay=1.5  ;;
            *)           hi=0.50; lo=0.20; delay=1.0  ;;
        esac
        echo "$hi"
        sleep "$delay"
        echo "$lo"
        sleep "$delay"
    else
        sleep 0.3  # idle polling
    fi
done
