"""
State machine for Stacy.

States: OFF → LISTENING → PROCESSING → SPEAKING
Writes current state to /tmp/stacy_state for glow overlay and eww widgets.
"""

import enum
import time

from stacy.log import get_logger

log = get_logger("core.state")


class StacyState(enum.Enum):
    OFF = "OFF"
    LISTENING = "LISTENING"
    PROCESSING = "PROCESSING"
    SPEAKING = "SPEAKING"
    IDLE = "IDLE"


class StateManager:
    def __init__(self, state_file: str):
        self._state = StacyState.OFF
        self._state_file = state_file
        self._idle_start: float | None = None
        self._callbacks: list = []
        log.info("StateManager initialized (state_file=%s)", state_file)

    @property
    def state(self) -> StacyState:
        return self._state

    @property
    def idle_duration(self) -> float:
        """Seconds spent in IDLE state."""
        if self._state == StacyState.IDLE and self._idle_start:
            return time.monotonic() - self._idle_start
        return 0.0

    @property
    def session_active(self) -> bool:
        return self._state != StacyState.OFF

    def on_change(self, callback):
        """Register a callback(old_state, new_state) for state changes."""
        self._callbacks.append(callback)

    def set(self, new_state: StacyState):
        """Transition to a new state. Logs, writes file, fires callbacks."""
        old = self._state
        if old == new_state:
            return

        self._state = new_state

        # Track idle start time
        if new_state == StacyState.IDLE:
            self._idle_start = time.monotonic()
        else:
            self._idle_start = None

        # Log with STATE level (26)
        log.log(26, "%s → %s", old.value, new_state.value)

        # Write to file for glow overlay / eww
        try:
            with open(self._state_file, "w") as f:
                f.write(new_state.value)
            log.debug("State file written: %s → %s", self._state_file, new_state.value)
        except OSError as e:
            log.error("Failed to write state file %s: %s", self._state_file, e)

        # Fire callbacks
        for cb in self._callbacks:
            try:
                cb(old, new_state)
            except Exception as e:
                log.error("State callback error: %s", e)

    def clear(self):
        """Reset to OFF and remove state file."""
        self.set(StacyState.OFF)
        try:
            import os
            os.remove(self._state_file)
        except FileNotFoundError:
            pass
        log.info("State cleared")
