"""
Structured logging for Stacy.

- File handler: ALWAYS active → stacy.log (rotating, 5MB, 3 backups)
- Console handler: ONLY with --debug flag
- Chat handler: ALWAYS active on console — shows clean conversation transcript

Every module does: log = get_logger(__name__)
"""

import logging
import os
from logging.handlers import RotatingFileHandler


# ── Custom log levels ────────────────────────────────────
CHAT = 35           # Always shown on console (conversation transcript)
AGENT = 25
STATE = 26
logging.addLevelName(CHAT, "CHAT")
logging.addLevelName(AGENT, "AGENT")
logging.addLevelName(STATE, "STATE")

# ── ANSI colors ──────────────────────────────────────────
RESET = "\033[0m"
COLORS = {
    logging.DEBUG:    "\033[2;36m",    # dim cyan
    logging.INFO:     "\033[36m",      # cyan
    AGENT:            "\033[35m",      # magenta
    STATE:            "\033[1;33m",    # bold yellow
    CHAT:             "\033[1;97m",    # bold white
    logging.WARNING:  "\033[33m",      # yellow
    logging.ERROR:    "\033[31m",      # red
    logging.CRITICAL: "\033[1;31m",    # bold red
}


class ColorFormatter(logging.Formatter):
    """Formatter that adds ANSI color codes based on log level."""

    def format(self, record):
        color = COLORS.get(record.levelno, "")
        return f"{color}{super().format(record)}{RESET}"


class ChatFormatter(logging.Formatter):
    """Minimal formatter for chat messages — just the message, no timestamps."""

    def format(self, record):
        color = "\033[1;97m"  # bold white
        return f"{color}{record.getMessage()}{RESET}"


class NormalFormatter(logging.Formatter):
    """Pretty compact formatter for normal (non-debug) console output."""

    STYLES = {
        logging.INFO:     ("\033[36m",    "   "),      # cyan   nf-fa-arrow_right
        AGENT:            ("\033[35m",    "   "),      # magenta nf-fa-bolt
        STATE:            ("\033[1;33m",  "   "),      # bold yellow nf-fa-circle
        logging.WARNING:  ("\033[33m",    "   "),      # yellow  nf-fa-warning
        logging.ERROR:    ("\033[31m",    "   "),      # red     nf-fa-times
        logging.CRITICAL: ("\033[1;31m",  "   "),      # bold red nf-fa-times
    }

    def format(self, record):
        color, prefix = self.STYLES.get(record.levelno, ("\033[0m", "    "))
        return f"{color}{prefix}{record.getMessage()}{RESET}"


_initialized = False


def setup_logging(debug: bool = False):
    """
    Initialize logging. Call ONCE at startup.

    Args:
        debug: If True, also emit ALL logs to console (colored).
               File logging is always active regardless of this flag.
               Chat messages (conversation transcript) are ALWAYS shown on console.
    """
    global _initialized
    if _initialized:
        return
    _initialized = True

    # Log file lives next to main.py (project root)
    log_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    log_file = os.path.join(log_dir, "stacy.log")

    root = logging.getLogger("stacy")
    root.setLevel(logging.DEBUG)
    root.propagate = False

    # ── File handler — always active, all levels ─────────
    fh = RotatingFileHandler(log_file, maxBytes=10_000_000, backupCount=5)
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d [%(name)s] %(levelname)-5s [%(threadName)s] — %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    root.addHandler(fh)

    # ── Chat handler — ALWAYS active, only CHAT level ────
    # Shows clean conversation transcript even without --debug
    chat_handler = logging.StreamHandler()
    chat_handler.setLevel(CHAT)
    chat_handler.addFilter(lambda record: record.levelno == CHAT)
    chat_handler.setFormatter(ChatFormatter())
    root.addHandler(chat_handler)

    # ── Normal console handler — pretty, compact (when not --debug) ──
    if not debug:
        nh = logging.StreamHandler()
        nh.setLevel(logging.INFO)
        nh.addFilter(lambda record: record.levelno != CHAT)
        nh.setFormatter(NormalFormatter())
        root.addHandler(nh)

    # ── Console handler — only with --debug ──────────────
    if debug:
        ch = logging.StreamHandler()
        ch.setLevel(logging.DEBUG)
        # Filter out CHAT messages (already handled above)
        ch.addFilter(lambda record: record.levelno != CHAT)
        ch.setFormatter(ColorFormatter(
            "[%(asctime)s.%(msecs)03d] %(name)-25s %(levelname)-5s [%(threadName)s] — %(message)s",
            datefmt="%H:%M:%S",
        ))
        root.addHandler(ch)


def get_logger(name: str) -> logging.Logger:
    """
    Get a logger under the 'stacy' namespace.

    Usage:
        from stacy.log import get_logger
        log = get_logger(__name__)   # e.g. stacy.core.session
    """
    # Strip 'stacy.' prefix if already present (when __name__ is used)
    if name.startswith("stacy."):
        return logging.getLogger(name)
    return logging.getLogger(f"stacy.{name}")
