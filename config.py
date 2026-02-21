"""
Stacy configuration — single source of truth for all settings.
"""

import os

# ── Paths ────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WAKE_WORD_MODEL = os.path.join(BASE_DIR, "Stacy_en_linux_v4_0_0.ppn")
ACTIVATION_SOUND = os.path.join(BASE_DIR, "sounds", "stacy-activated.mp3")

# ── Gemini ───────────────────────────────────────────────
LIVE_MODEL = "gemini-2.5-flash-native-audio-latest"

# ── Audio ────────────────────────────────────────────────
SAMPLE_RATE = 16000           # Mic input (PvRecorder default)
TTS_SAMPLE_RATE = 24000       # Gemini native audio output
FRAME_LENGTH = 512            # PvRecorder frame size
SILENCE_RMS_THRESHOLD = 150   # RMS below this = silence (lowered to catch soft speech)
SILENCE_FRAMES_NEEDED = 60    # ~2s of silence

# ── Noise Reduction ──────────────────────────────────────
NOISE_REDUCTION_ENABLED = True  # Apply mild in-process noise suppression to mic input
NOISE_REDUCTION_STRENGTH = 0.5  # 0.0 = off, 1.0 = max. 0.5 = mild, non-aggressive

# ── Timing ───────────────────────────────────────────────
COMMAND_TIMEOUT = 30          # Shell command timeout (seconds)

# ── Wake Word ────────────────────────────────────────────
WAKE_WORD_SENSITIVITY = 0.5

# ── IPC / State ──────────────────────────────────────────
SOCKET_PATH = "/tmp/stacy.sock"
STATE_FILE = "/tmp/stacy_state"
PID_FILE = "/tmp/stacy.pid"

# ── Kitty Terminal ───────────────────────────────────────
KITTY_CLASS = "stacy-terminal"
KITTY_FONT_SIZE = 12

# ── Reconnection (anti-1008) ────────────────────────────
MAX_RECONNECTS = 50
RECONNECT_BASE_DELAY = 0.3    # Initial delay (seconds)
RECONNECT_MAX_DELAY = 5.0     # Max backoff cap (seconds)
TOOL_RESULT_MAX_LENGTH = 4000  # Truncate tool results to prevent 1008

# ── Silent turn recovery ────────────────────────────────
MAX_SILENT_RETRIES = 3        # Reconnects allowed for consecutive silent turns
SILENT_RETRY_DELAY = 0.15     # Short delay before silent-turn reconnect (seconds)

# ── Cross-session context memory ────────────────────────
CONTEXT_MAX_CHARS = 32000     # Max chars injected into persona as previous context
CONTEXT_MAX_ENTRIES = 500     # Stored context events before oldest are dropped
CONTEXT_ENTRY_MAX_CHARS = 1200 # Per-user/per-stacy entry trim length

 # ── Glow ─────────────────────────────────────────────────
GLOW_BACKEND = "gtk"          # "gtk", "eww", "both", or "none"
GLOW_GTK_SCRIPT = os.path.join(BASE_DIR, "stacy_glow_overlay.py")
GLOW_EWW_SCRIPT = os.path.join(BASE_DIR, "eww", "stacy_glow.sh")

# ── Vision ───────────────────────────────────────────
SCREENSHOTS_DIR = "/tmp/stacy_screenshots"
VISION_MODEL = "gemini-2.5-flash"  # Used for look_at_screen / read_text_on_screen