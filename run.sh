#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────
# Stacy launcher — activates venv, starts glow overlay, runs daemon.
# ──────────────────────────────────────────────────────────
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# ── Activate virtual environment ─────────────────────────
if [ -f ".venv/bin/activate" ]; then
    source .venv/bin/activate
fi

# ── BSPWM rule for kitty floating terminals ──────────────
bspc rule -a stacy-terminal state=floating center=true rectangle=900x500+0+0 2>/dev/null || true

# ── Run the daemon (glow overlay is managed by the daemon) ──
exec python3 "$SCRIPT_DIR/main.py" "$@"
