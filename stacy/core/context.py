"""
DaemonContext — lightweight cross-session context that lives in process memory.

Resets ONLY when daemon process is killed. Survives session end/restart.

Anti-1008 safety:
  - Hard character cap (CONTEXT_MAX_CHARS) on the injected block
  - Rolling window: oldest entries drop when cap is exceeded
  - Stores compact summaries, NOT full transcripts
  - In-session context is handled by Gemini's context_window_compression
    and session_resumption — this is ONLY for cross-session awareness
"""

import time
from collections import deque

from stacy.log import get_logger
import config as cfg

log = get_logger("core.context")

# Hard cap — the context block injected into persona will NEVER exceed this.
# This is intentionally conservative to avoid 1008.
CONTEXT_MAX_CHARS = cfg.CONTEXT_MAX_CHARS

# Max entries to store before oldest drop off regardless of size
MAX_ENTRIES = cfg.CONTEXT_MAX_ENTRIES

# Max chars per saved user/stacy utterance before compact trimming
ENTRY_MAX_CHARS = cfg.CONTEXT_ENTRY_MAX_CHARS


class DaemonContext:
    """
    In-memory context store. Lives on the daemon object.
    Tracks: user utterances, stacy responses, tool usage.
    """

    def __init__(self):
        self._entries: deque[str] = deque(maxlen=MAX_ENTRIES)
        self._session_count = 0
        self._tool_counts: dict[str, int] = {}
        self._created_at = time.time()
        log.info("DaemonContext initialized (max_chars=%d, max_entries=%d)",
                 CONTEXT_MAX_CHARS, MAX_ENTRIES)

    def new_session(self):
        """Called when a new session starts."""
        self._session_count += 1
        self._entries.append(f"[Session #{self._session_count} started]")
        log.info("Context: session #%d started (%d entries)",
                 self._session_count, len(self._entries))

    def end_session(self, reason: str = ""):
        """Called when a session ends."""
        tag = f" ({reason})" if reason else ""
        self._entries.append(f"[Session #{self._session_count} ended{tag}]")
        log.debug("Context: session #%d ended", self._session_count)

    def add_user(self, text: str):
        """Record what the user said (compact)."""
        text = text.strip()
        if not text or text == "<noise>":
            return
        compact = text[:ENTRY_MAX_CHARS] + "..." if len(text) > ENTRY_MAX_CHARS else text
        self._entries.append(f"User: {compact}")
        log.debug("Context +user: %s", compact[:60])

    def add_stacy(self, text: str):
        """Record what Stacy said (compact)."""
        text = text.strip()
        if not text:
            return
        compact = text[:ENTRY_MAX_CHARS] + "..." if len(text) > ENTRY_MAX_CHARS else text
        self._entries.append(f"Stacy: {compact}")
        log.debug("Context +stacy: %s", compact[:60])

    def add_tool(self, name: str, args_summary: str, result_summary: str):
        """Record a tool invocation (very compact)."""
        self._tool_counts[name] = self._tool_counts.get(name, 0) + 1
        entry = f"[Tool: {name}({args_summary[:60]})"
        if result_summary:
            entry += f" → {result_summary[:80]}"
        entry += "]"
        self._entries.append(entry)
        log.debug("Context +tool: %s", name)

    def format_block(self) -> str:
        """
        Build the context block for injection into the system instruction.
        Guaranteed to be <= CONTEXT_MAX_CHARS.
        """
        if not self._entries:
            return ""

        header = f"PREVIOUS CONTEXT (session #{self._session_count}, {len(self._entries)} events):\n"
        lines = []
        total = len(header)

        # Build from newest to oldest, then reverse
        for entry in reversed(self._entries):
            line = f"- {entry}\n"
            if total + len(line) > CONTEXT_MAX_CHARS:
                lines.append("- ...(older context trimmed)\n")
                break
            lines.append(line)
            total += len(line)

        lines.reverse()
        block = header + "".join(lines)
        log.debug("Context block: %d chars, %d/%d entries included",
                  len(block), len(lines), len(self._entries))
        return block

    @property
    def session_count(self) -> int:
        return self._session_count

    @property
    def entry_count(self) -> int:
        return len(self._entries)
