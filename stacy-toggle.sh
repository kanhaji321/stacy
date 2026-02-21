#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────
# Toggle Stacy session — bind to Super+A in sxhkd.
# If daemon running → send TOGGLE via IPC.
# If daemon not running → start it, then toggle.
# ──────────────────────────────────────────────────────────

SOCKET="/tmp/stacy.sock"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

send_toggle() {
    python3 -c "
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
try:
    s.settimeout(2)
    s.connect('$SOCKET')
    s.sendall(b'TOGGLE')
    print(s.recv(1024).decode())
except Exception as e:
    print(f'Error: {e}', file=sys.stderr)
    sys.exit(1)
finally:
    s.close()
"
}

if [ -S "$SOCKET" ]; then
    send_toggle
else
    echo "Starting Stacy daemon..."
    nohup bash "$SCRIPT_DIR/run.sh" > /dev/null 2>&1 &
    sleep 1.5
    send_toggle
fi
