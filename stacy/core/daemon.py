"""
StacyDaemon — top-level orchestrator.

Lifecycle:
  1. Initialize all subsystems (audio, tools, gemini, wake word)
  2. Start IPC server for keybinding / toggle commands
  3. Wait for wake word or IPC toggle
  4. Start/stop sessions as needed
  5. Restart wake word after each session ends
"""

import asyncio
import json
import os
import shutil
import signal
import subprocess
import time

from stacy.core.state import StateManager, StacyState
from stacy.core.ipc import IPCServer
from stacy.core.session import Session
from stacy.core.context import DaemonContext
from stacy.voice.audio import AudioService
from stacy.voice.wakeword import WakeWordService
from stacy.voice.gemini_live import GeminiLiveClient
from stacy.log import get_logger
import config as cfg

log = get_logger("core.daemon")


class StacyDaemon:
    def __init__(self):
        t0 = time.monotonic()
        log.info("═══ Initializing StacyDaemon ═══")

        # State manager
        self.state = StateManager(cfg.STATE_FILE)
        log.info("StateManager ready")

        # Clean up screenshots from previous run (they belong to the dead process)
        if os.path.isdir(cfg.SCREENSHOTS_DIR):
            files = [f for f in os.listdir(cfg.SCREENSHOTS_DIR) if f.endswith(".png")]
            if files:
                shutil.rmtree(cfg.SCREENSHOTS_DIR)
                log.info("Cleared %d screenshot(s) from previous run", len(files))
        os.makedirs(cfg.SCREENSHOTS_DIR, exist_ok=True)
        log.debug("Screenshots dir ready: %s", cfg.SCREENSHOTS_DIR)

        # Audio service
        self.audio = AudioService(
            cfg.SAMPLE_RATE, cfg.TTS_SAMPLE_RATE, cfg.FRAME_LENGTH)
        log.debug("AudioService ready")

        # Cross-session context (lives in process memory, dies on kill)
        self.context = DaemonContext()
        log.debug("DaemonContext ready")

        # Discover and register all tools
        from stacy.agents import get_all_tools
        all_tools, gemini_tools = get_all_tools()
        n_decls = len(gemini_tools[0]["function_declarations"])
        log.info("Loaded %d tools", len(all_tools))
        for t in all_tools:
            log.debug("  tool: %-30s — %s", t.name,
                      (t.description or "")[:80])

        # Gemini Live client (context_provider injects cross-session context
        # into the persona on each reconnect — size-capped to prevent 1008)
        from stacy.persona import STACY_PERSONA
        self.gemini = GeminiLiveClient(
            cfg.LIVE_MODEL, gemini_tools, STACY_PERSONA,
            context_provider=self.context.format_block)
        log.debug("GeminiLiveClient ready")

        # Wake word service
        self.wakeword = WakeWordService(
            cfg.WAKE_WORD_MODEL, cfg.WAKE_WORD_SENSITIVITY,
            on_detected=self._on_wake_word,
        )
        log.debug("WakeWordService ready (available=%s)", self.wakeword.available)

        # Session state
        self._session: Session | None = None
        self._shutdown = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None

        # Glow overlay process(es)
        self._glow_procs: list[subprocess.Popen] = []

        init_ms = (time.monotonic() - t0) * 1000
        log.info("═══ StacyDaemon initialization complete (%.0fms) ═══", init_ms)

    # ── Main Run Loop ────────────────────────────────────

    async def run(self):
        """Start all subsystems and block until shutdown."""
        self._loop = asyncio.get_running_loop()
        log.debug("StacyDaemon event loop started")

        # Start glow overlay
        self._start_glow()

        # IPC server
        ipc = IPCServer(cfg.SOCKET_PATH, {
            "TOGGLE": self._handle_toggle,
            "END_SESSION": self._handle_end_session,
            "STATUS": self._handle_status,
            "QUIT": self._handle_quit,
        })
        await ipc.start()

        # Signal handlers for graceful shutdown
        for sig in (signal.SIGTERM, signal.SIGINT):
            self._loop.add_signal_handler(
                sig, lambda s=sig: asyncio.create_task(self._handle_quit()))
            log.debug("Signal handler installed: %s", sig.name)

        # Start wake word listener
        self.wakeword.start()

        log.info("Awaiting wake word\u2026")
        await self._shutdown.wait()

        # Shutdown sequence
        log.info("Shutting down\u2026")
        await ipc.stop()
        self.audio.stop_playback()
        self._stop_glow()
        from stacy.core.singleton import cleanup_singleton
        cleanup_singleton(cfg.SOCKET_PATH, cfg.PID_FILE, cfg.STATE_FILE)
        log.info("═══ StacyDaemon shutdown complete ═══")

    # ── Glow Overlay Management ───────────────────────

    def _start_glow(self):
        """Spawn glow overlay process(es) based on config."""
        backend = cfg.GLOW_BACKEND.lower()
        if backend == "none":
            log.debug("Glow disabled (GLOW_BACKEND=none)")
            return

        # Ensure DISPLAY is set correctly (auto-detect from Xorg if needed)
        if not os.environ.get("DISPLAY"):
            try:
                out = subprocess.check_output(
                    ["pgrep", "-a", "Xorg"], text=True, timeout=2)
                for token in out.split():
                    if token.startswith(":"):
                        os.environ["DISPLAY"] = token
                        log.info("Auto-detected DISPLAY=%s", token)
                        break
            except Exception:
                os.environ.setdefault("DISPLAY", ":0")
                log.warning("Could not detect DISPLAY, defaulting to :0")

        if backend in ("gtk", "both"):
            script = cfg.GLOW_GTK_SCRIPT
            if os.path.isfile(script):
                try:
                    proc = subprocess.Popen(
                        ["/usr/bin/python3", script],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                    )
                    self._glow_procs.append(proc)
                    log.info("GTK glow overlay started (pid=%d)", proc.pid)
                except Exception as e:
                    log.warning("Failed to start GTK glow overlay: %s", e)
            else:
                log.warning("GTK glow script not found: %s", script)

        if backend in ("eww", "both"):
            script = cfg.GLOW_EWW_SCRIPT
            if os.path.isfile(script) and shutil.which("eww"):
                try:
                    proc = subprocess.Popen(
                        ["bash", script],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                    )
                    self._glow_procs.append(proc)
                    log.info("EWW glow overlay started (pid=%d)", proc.pid)
                except Exception as e:
                    log.warning("Failed to start EWW glow overlay: %s", e)
            else:
                log.debug("EWW glow script not found or eww not installed")

        # Check if any just-spawned processes crashed immediately
        if self._glow_procs:
            import time as _t
            _t.sleep(0.5)
            for proc in list(self._glow_procs):
                rc = proc.poll()
                if rc is not None:
                    stderr = ""
                    if proc.stderr:
                        stderr = proc.stderr.read().decode(errors="replace")[:500]
                    log.error("Glow process pid=%d exited immediately (rc=%d): %s",
                              proc.pid, rc, stderr)
                    self._glow_procs.remove(proc)

    def _stop_glow(self):
        """Kill glow overlay processes."""
        for proc in self._glow_procs:
            try:
                proc.terminate()
                proc.wait(timeout=3)
                log.debug("Glow process pid=%d terminated", proc.pid)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._glow_procs.clear()
        log.debug("Glow overlays stopped")

    # ── Wake Word Callback ───────────────────────────────

    def _on_wake_word(self):
        """Called from wake word thread — bridge to async event loop."""
        log.info("Wake word detected!")
        if self._loop:
            asyncio.run_coroutine_threadsafe(
                self._start_session(), self._loop)

    # ── IPC Handlers ─────────────────────────────────────

    async def _handle_toggle(self) -> str:
        """Toggle session on/off."""
        if self._session and self._session.active:
            log.debug("IPC TOGGLE: stopping active session (state=%s, turns=%d)",
                     self.state.state.value,
                     self._session._turn_count if self._session else 0)
            await self._session.stop(reason="toggle")
            return "SESSION_STOPPED"
        else:
            log.debug("IPC TOGGLE: starting new session (current_state=%s)",
                     self.state.state.value)
            asyncio.create_task(self._start_session())
            return "SESSION_STARTED"

    async def _handle_end_session(self) -> str:
        """End current session without killing daemon."""
        if self._session and self._session.active:
            await self._session.stop(reason="end_session IPC")
            return "SESSION_ENDED"
        return "NO_ACTIVE_SESSION"

    async def _handle_status(self) -> str:
        """Return JSON status."""
        return json.dumps({
            "state": self.state.state.value,
            "session_active": self._session.active if self._session else False,
            "wake_word_available": self.wakeword.available,
        })

    async def _handle_quit(self) -> str:
        """Full daemon shutdown."""
        log.info("Quit requested")
        if self._session and self._session.active:
            await self._session.stop(reason="daemon quit")
        self.wakeword.stop()
        self._shutdown.set()
        return "SHUTTING_DOWN"

    # ── Session Management ───────────────────────────────

    async def _start_session(self):
        """Create and run a new session."""
        if self._session and self._session.active:
            log.warning("Session already active, ignoring start request")
            return

        t0 = time.monotonic()

        # Stop wake word to release the mic
        self.wakeword.stop()
        log.debug("Wake word stopped for session")

        # Wire up end_session tool callback
        from stacy.agents.graph import set_end_session_callback

        async def _on_end_session(reason):
            if self._session:
                await self._session.stop(reason=f"end_session tool: {reason}")

        set_end_session_callback(_on_end_session)

        # Mark new session in context
        self.context.new_session()
        log.debug("Context new_session: #%d (%d entries)",
                  self.context.session_count, self.context.entry_count)

        # Create and run session
        self._session = Session(self.state, self.gemini, self.audio, self.context)
        log.debug("Session created in %.0fms, starting...",
                  (time.monotonic() - t0) * 1000)
        try:
            await self._session.start()
        except Exception as e:
            log.error("Session crashed: %s", e, exc_info=True)
        finally:
            session_dur = (time.monotonic() - t0)
            log.info("Session ended \u2014 %.0fs", session_dur)
            self.wakeword.start()
            log.info("Awaiting wake word\u2026")
