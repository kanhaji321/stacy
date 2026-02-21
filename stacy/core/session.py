"""
Session — manages a single Gemini Live conversation with anti-1008 hardening.

Key anti-1008 measures:
  1. context_window_compression (SlidingWindow) — prevents token overflow
  2. session_resumption — seamless reconnect across server disconnects
  3. _tools_pending flag — COMPLETELY stops audio packets during tool processing
  4. Tool result truncation — capped at TOOL_RESULT_MAX_LENGTH chars
  5. Exponential backoff — 0.3s → 5.0s cap on reconnect delay
  6. GoAway handling — graceful pre-disconnect from server
  7. FunctionResponse.id matching — exact id from tool_call
  8. Transcription logging — input/output audio transcription enabled
"""

import asyncio
import time

from stacy.core.state import StacyState
from stacy.log import get_logger
import config as cfg

log = get_logger("core.session")


def _ms_since(t0: float) -> float:
    """Milliseconds since t0."""
    return (time.monotonic() - t0) * 1000


class Session:
    """
    Manages one conversation lifecycle.

    Gemini Live closes the WebSocket after each model turn, so we run a
    connection loop that auto-reconnects using session_resumption handles.
    The session stays alive until explicitly stopped via end_session tool
    or max reconnects exceeded. Wake word is handled by Picovoice.
    """

    def __init__(self, state_manager, gemini_client, audio_service, context=None):
        self.state = state_manager
        self.gemini = gemini_client
        self.audio = audio_service
        self._context = context  # DaemonContext (cross-session)

        self._active = False
        self._stop_event = asyncio.Event()
        self._graceful_stop = False  # True = finish current turn then stop
        self._tools_pending = False  # Anti-1008: pause audio during tool calls
        self._turn_count = 0
        self._connect_count = 0
        self._backoff_delay = cfg.RECONNECT_BASE_DELAY
        self._session_start: float = 0.0  # monotonic clock
        self._turn_start: float = 0.0
        self._silent_retries = 0          # consecutive silent-turn reconnects
        self._force_fast_reconnect = False # skip backoff on silent turn
        self._reconnect_reason = "startup"

        log.info("Session instance created")
        log.debug("  state_mgr=%s, gemini=%s, audio=%s, context=%s",
                  type(state_manager).__name__, type(gemini_client).__name__,
                  type(audio_service).__name__, type(context).__name__ if context else None)

    @property
    def active(self) -> bool:
        return self._active

    def _touch(self):
        """Mark activity (kept for logging, no idle logic)."""
        pass

    # ── Main Entry ───────────────────────────────────────

    async def start(self):
        """Start the session — blocks until session ends."""
        if self._active:
            log.warning("Session already active, ignoring start()")
            return

        self._active = True
        self._stop_event.clear()
        self._graceful_stop = False
        self._tools_pending = False
        self._turn_count = 0
        self._connect_count = 0
        self._backoff_delay = cfg.RECONNECT_BASE_DELAY
        self._silent_retries = 0
        self._force_fast_reconnect = False
        self._reconnect_reason = "startup"
        self._session_start = time.monotonic()
        self._touch()

        # Reset refusal mode at session start so it doesn't persist
        from stacy.agents.graph import _refusal_active
        import stacy.agents.graph as _graph_mod
        if _graph_mod._refusal_active:
            _graph_mod._refusal_active = False
            log.info("Refusal mode reset for new session")

        log.info("═══ Session starting ═══")
        log.debug("  model=%s, max_reconnects=%d, base_delay=%.2fs",
                  self.gemini.model_id, cfg.MAX_RECONNECTS, cfg.RECONNECT_BASE_DELAY)

        # Clear resumption handle for a fresh session
        self.gemini.clear_resume_handle()

        # Play activation chime
        self.audio.play_sound(cfg.ACTIVATION_SOUND)

        # Ensure mic is unmuted for new session
        self.audio.unmute_mic()

        try:
            loop = asyncio.get_running_loop()
            self.audio.start_input(loop)
            log.debug("Mic input started for session")

            await self._connection_loop()

        except Exception as e:
            log.error("Session fatal error: %s", e, exc_info=True)
        finally:
            await self._cleanup()

    # ── Connection Loop ──────────────────────────────────

    async def _connection_loop(self):
        """Connect → stream → reconnect when server closes. Loop until stopped."""
        while not self._stop_event.is_set():
            self._connect_count += 1
            if self._connect_count > cfg.MAX_RECONNECTS:
                log.warning("Max reconnects (%d) reached, ending session",
                            cfg.MAX_RECONNECTS)
                break

            try:
                t_conn = time.monotonic()
                if self._connect_count == 1:
                    log.info("Connecting to Gemini\u2026")
                else:
                    log.info("[conn#%d] Reconnecting\u2026 (reason=%s)",
                             self._connect_count, self._reconnect_reason)
                ctx = await self.gemini.connect()
                log.debug("[conn#%d] connect() returned context in %.0fms",
                          self._connect_count, _ms_since(t_conn))

                async with ctx as ws:
                    # Reset backoff on successful connection
                    self._backoff_delay = cfg.RECONNECT_BASE_DELAY
                    log.debug("[conn#%d] WebSocket opened (handshake %.0fms)",
                              self._connect_count, _ms_since(t_conn))

                    if self._connect_count == 1:
                        log.info("Connected")
                    else:
                        log.info("[conn#%d] Reconnected (reason=%s, resume=%s)",
                                 self._connect_count,
                                 self._reconnect_reason,
                                 "yes" if self.gemini._resume_handle else "no")
                        if (self._reconnect_reason == "silent_turn"
                                and not self.gemini._resume_handle):
                            log.warning("[conn#%d] Silent-turn reconnect has no resume handle; "
                                        "previous user utterance may need to be repeated",
                                        self._connect_count)

                    self._force_fast_reconnect = False
                    self.state.set(StacyState.LISTENING)
                    self._touch()

                    # Run sender + receiver concurrently
                    sender = asyncio.create_task(
                        self._audio_sender(ws), name="sender")
                    receiver = asyncio.create_task(
                        self._response_receiver(ws), name="receiver")
                    stop_waiter = asyncio.create_task(
                        self._stop_event.wait(), name="stop")

                    done, _ = await asyncio.wait(
                        [receiver, stop_waiter],
                        return_when=asyncio.FIRST_COMPLETED,
                    )

                    # Clean up tasks
                    for task in [sender, receiver, stop_waiter]:
                        if not task.done():
                            task.cancel()
                            try:
                                await task
                            except asyncio.CancelledError:
                                pass
                        elif task.get_name() != "stop":
                            try:
                                exc = task.exception()
                                if exc:
                                    log.debug("[conn#%d] %s exception: %s",
                                              self._connect_count,
                                              task.get_name(), exc)
                            except (asyncio.CancelledError,
                                    asyncio.InvalidStateError):
                                pass

                    if self._stop_event.is_set():
                        log.debug("Stop event set \u2014 exiting connection loop")
                        break

                    log.debug("[conn#%d] Server disconnected after %d turns",
                              self._connect_count, self._turn_count)
                    if self._reconnect_reason != "silent_turn":
                        self._reconnect_reason = "server_disconnect"

            except Exception as e:
                close_code = getattr(e, 'code', None) or getattr(e, 'rcvd', None)
                is_1008 = '1008' in str(e)
                if is_1008:
                    log.warning("[conn#%d] 1008 policy violation (known server bug, "
                                "reconnecting immediately)", self._connect_count)
                    self._reconnect_reason = "policy_1008"
                elif close_code:
                    log.error("[conn#%d] WebSocket closed: code=%s, reason=%s",
                              self._connect_count, close_code, e)
                    self._reconnect_reason = f"close_{close_code}"
                else:
                    log.error("[conn#%d] Connection error: %s",
                              self._connect_count, e)
                    self._reconnect_reason = "connection_error"

                if self._stop_event.is_set():
                    break

                # Skip backoff for 1008 — it's a transient server bug,
                # reconnecting immediately is safe and faster.
                if is_1008:
                    continue

            # Fast reconnect for silent turns, normal backoff otherwise
            if self._force_fast_reconnect:
                delay = cfg.SILENT_RETRY_DELAY
                log.warning("Silent-turn fast reconnect in %.2fs (retry %d/%d)",
                            delay, self._silent_retries, cfg.MAX_SILENT_RETRIES)
                self._force_fast_reconnect = False
            else:
                delay = self._backoff_delay
                log.debug("Backoff %.2fs before reconnect...", delay)
                self._backoff_delay = min(
                    self._backoff_delay * 2, cfg.RECONNECT_MAX_DELAY)
            await asyncio.sleep(delay)

    # ── Stop / Cleanup ───────────────────────────────────

    async def stop(self, reason: str = "user requested"):
        """Signal session to stop gracefully — lets current turn finish playing."""
        if not self._active:
            return
        log.info("Stopping session (%s)", reason)
        self._graceful_stop = True
        # Don't set _stop_event yet \u2014 the receiver will set it after
        # the current turn completes and audio finishes playing.
        # If we're not currently speaking, stop immediately.
        if not self.audio.is_speaking and self.state.state != StacyState.SPEAKING:
            log.debug("Not speaking \u2014 stopping immediately")
            self._stop_event.set()

    async def _cleanup(self):
        """Release all resources."""
        dur = _ms_since(self._session_start) / 1000 if self._session_start else 0
        log.debug("Session cleanup: turns=%d, connections=%d, %.1fs",
                  self._turn_count, self._connect_count, dur)
        self._active = False
        self._tools_pending = False
        self.audio.stop_input()
        self.audio.stop_playback()
        self.state.set(StacyState.OFF)
        if self._context:
            self._context.end_session(reason="cleanup")
        log.info("Session closed \u2014 %d turns, %.0fs", self._turn_count, dur)

    # ── Audio Sender ─────────────────────────────────────

    async def _audio_sender(self, session):
        """Read mic chunks from queue → send to Gemini."""
        log.debug("Audio sender started")
        chunk_count = 0
        sent_count = 0
        skipped_tools = 0
        skipped_muted = 0
        skipped_graceful = 0
        bytes_sent = 0
        t_start = time.monotonic()
        try:
            while not self._stop_event.is_set():
                try:
                    chunk = await asyncio.wait_for(
                        self.audio.input_queue.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue

                chunk_count += 1

                # Anti-1008: COMPLETELY stop sending audio during tool processing.
                if self._tools_pending:
                    skipped_tools += 1
                    continue

                # Don't send audio while model is speaking (feedback prevention)
                if self.audio.mic_muted:
                    skipped_muted += 1
                    continue

                # Don't send audio if we're gracefully stopping
                if self._graceful_stop:
                    skipped_graceful += 1
                    continue

                try:
                    await self.gemini.send_audio(session, chunk)
                    sent_count += 1
                    bytes_sent += len(chunk)
                except Exception:
                    log.debug("Sender: WebSocket closed at chunk#%d (sent=%d)",
                              chunk_count, sent_count)
                    return

                # Periodic sender stats every 200 sent chunks
                if sent_count % 200 == 0 and sent_count > 0:
                    elapsed = time.monotonic() - t_start
                    log.debug("Sender stats: %d sent, %d total, %.1f chunks/s, "
                              "%.1f KB, skipped(tools=%d muted=%d graceful=%d), "
                              "queue_depth=%d",
                              sent_count, chunk_count, sent_count / elapsed,
                              bytes_sent / 1024, skipped_tools, skipped_muted,
                              skipped_graceful,
                              self.audio.input_queue.qsize() if self.audio.input_queue else 0)

        except asyncio.CancelledError:
            elapsed = time.monotonic() - t_start
            log.debug("Sender cancelled: %d sent / %d total in %.1fs "
                      "(skipped: tools=%d muted=%d graceful=%d), %.1f KB",
                      sent_count, chunk_count, elapsed,
                      skipped_tools, skipped_muted, skipped_graceful,
                      bytes_sent / 1024)

    def _flush_transcripts(self, reason: str = ""):
        """Save any buffered transcripts to DaemonContext before they're lost."""
        if self._user_buffer.strip() and self._context:
            self._context.add_user(self._user_buffer.strip())
            log.debug("Flushed user transcript on %s: %s",
                      reason, self._user_buffer.strip()[:60])
        if self._stacy_buffer.strip() and self._context:
            self._context.add_stacy(self._stacy_buffer.strip())
            log.debug("Flushed stacy transcript on %s: %s",
                      reason, self._stacy_buffer.strip()[:60])
        self._user_buffer = ""
        self._stacy_buffer = ""

    # ── Response Receiver ────────────────────────────────

    async def _response_receiver(self, session):
        """Receive responses from Gemini — audio, tool calls, metadata."""
        log.debug("Receiver started")
        msg_count = 0
        audio_bytes = 0
        audio_chunks = 0
        tool_call_count = 0
        turn_had_tool_call = False
        t_first_audio: float | None = None
        # Buffer transcription fragments across the turn (instance vars
        # so we can flush them on 1008 crash before they're lost)
        self._user_buffer = ""
        self._stacy_buffer = ""

        try:
            async for response in session.receive():
                if self._stop_event.is_set():
                    log.debug("Receiver: stop event set, breaking")
                    break

                msg_count += 1

                # ── Session resumption update ────
                sr = getattr(response, 'session_resumption_update', None)
                if sr and sr.resumable and sr.new_handle:
                    self.gemini.update_resume_handle(sr.new_handle)
                    log.debug("Received new resumption handle")

                # ── GoAway (server pre-disconnect warning) ────
                ga = getattr(response, 'go_away', None)
                if ga:
                    log.warning("GoAway received: %s remaining",
                                getattr(ga, 'time_left', '?'))

                # ── Server content (audio / text / transcriptions) ────
                sc = response.server_content
                if sc:
                    model_turn = sc.model_turn
                    if model_turn:
                        for part in model_turn.parts:
                            # Audio data
                            if part.inline_data:
                                nb = len(part.inline_data.data)
                                audio_bytes += nb
                                audio_chunks += 1
                                if self.state.state != StacyState.SPEAKING:
                                    t_first_audio = time.monotonic()
                                    self._turn_start = t_first_audio
                                    log.debug("First audio chunk (%dB, mime=%s) → SPEAKING",
                                              nb, getattr(part.inline_data, 'mime_type', '?'))
                                    self.state.set(StacyState.SPEAKING)
                                    self.audio.mute_mic()
                                self._touch()
                                self.audio.queue_audio(part.inline_data.data)

                                # Log every 50th audio chunk for rate tracking
                                if audio_chunks % 50 == 0:
                                    log.debug("Audio: %d chunks, %.1f KB total so far",
                                              audio_chunks, audio_bytes / 1024)

                            # Text content (rare with audio modality)
                            if part.text:
                                log.info("Model text: %s", part.text[:200])

                    # Input transcription (what user said) — buffer fragments
                    it = getattr(sc, 'input_transcription', None)
                    if it and getattr(it, 'text', None) and it.text.strip():
                        self._user_buffer += it.text
                        log.debug("User transcript fragment: %s", it.text.strip())

                    # Output transcription (what Stacy said) — buffer fragments
                    ot = getattr(sc, 'output_transcription', None)
                    if ot and getattr(ot, 'text', None) and ot.text.strip():
                        self._stacy_buffer += ot.text
                        log.debug("Stacy transcript fragment: %s", ot.text.strip())

                    # Turn complete — WebSocket may close after this
                    if sc.turn_complete:
                        self._turn_count += 1
                        self._touch()
                        t_turn_end = time.monotonic()

                        # ── Silent turn detection ────
                        # Model sent turn_complete with 0 audio and no tool
                        # calls — this is a "ghost turn". Force a fast
                        # reconnect so the user isn't left hanging.
                        is_silent_turn = (audio_chunks == 0
                                          and not turn_had_tool_call)
                        user_txt_len = len(self._user_buffer)
                        stacy_txt_len = len(self._stacy_buffer)

                        # Log buffered transcriptions as complete lines
                        if self._user_buffer.strip():
                            log.log(35, "👤 You: %s", self._user_buffer.strip())
                            if self._context:
                                self._context.add_user(self._user_buffer.strip())
                        if self._stacy_buffer.strip():
                            log.log(35, "🤖 Stacy: %s", self._stacy_buffer.strip())
                            if self._context:
                                self._context.add_stacy(self._stacy_buffer.strip())
                        self._user_buffer = ""
                        self._stacy_buffer = ""

                        turn_dur = _ms_since(self._turn_start) if self._turn_start else 0
                        log.info("Turn #%d complete", self._turn_count)
                        log.debug("  audio: %d chunks, %.1f KB, %.0fms",
                                  audio_chunks, audio_bytes / 1024, turn_dur)

                        if is_silent_turn:
                            self._silent_retries += 1
                            log.warning(
                                "Silent turn detected (0 audio, 0 tools) — "
                                "retry %d/%d, forcing fast reconnect",
                                self._silent_retries, cfg.MAX_SILENT_RETRIES)
                            if self._silent_retries > cfg.MAX_SILENT_RETRIES:
                                log.error(
                                    "Too many consecutive silent turns (%d), "
                                    "giving up — server may be degraded",
                                    self._silent_retries)
                                self._silent_retries = 0
                                # Fall through to normal LISTENING state
                            else:
                                self._reconnect_reason = "silent_turn"
                                self._force_fast_reconnect = True
                                log.info(
                                    "Triggering reconnect for silent turn "
                                    "(turn=%d, audio_chunks=%d, user_txt=%d, stacy_txt=%d)",
                                    self._turn_count,
                                    audio_chunks,
                                    user_txt_len,
                                    stacy_txt_len)
                                self.audio.unmute_mic()
                                audio_bytes = 0
                                audio_chunks = 0
                                turn_had_tool_call = False
                                t_first_audio = None
                                # Break receiver to trigger reconnect
                                return
                        else:
                            # Got a real response — reset silent counter
                            if self._silent_retries > 0:
                                log.info("Silent-turn recovery confirmed after %d retry(s)",
                                         self._silent_retries)
                            self._silent_retries = 0

                        t_drain = time.monotonic()
                        self.audio.finish_turn()
                        await self.audio.wait_until_done()
                        log.debug("Audio drain complete (%.0fms)", _ms_since(t_drain))
                        self.audio.unmute_mic()
                        audio_bytes = 0
                        audio_chunks = 0
                        turn_had_tool_call = False
                        t_first_audio = None
                        self._touch()

                        # Graceful stop: now that audio is done, actually stop
                        if self._graceful_stop:
                            log.debug("Graceful stop: audio finished, ending session")
                            self._stop_event.set()
                            return

                        log.debug("Playback done → LISTENING")
                        self.state.set(StacyState.LISTENING)

                    # User interrupted model speech
                    interrupted = getattr(sc, 'interrupted', False)
                    if interrupted:
                        log.info("User interrupted model speech")
                        self.audio.stop_playback()
                        self.audio.unmute_mic()
                        audio_bytes = 0
                        self.state.set(StacyState.LISTENING)

                # ── Tool calls ────
                if response.tool_call:
                    n_calls = len(response.tool_call.function_calls)
                    tool_call_count += n_calls
                    turn_had_tool_call = turn_had_tool_call or (n_calls > 0)
                    log.debug("Received %d tool call(s) (total so far: %d)",
                              n_calls, tool_call_count)
                    self.state.set(StacyState.PROCESSING)
                    self._tools_pending = True  # Anti-1008: pause audio sender
                    self._touch()

                    for i, call in enumerate(response.tool_call.function_calls):
                        args_dict = dict(call.args)
                        args_short = ", ".join(
                            f"{k}={v!r}" for k, v in args_dict.items())
                        log.log(25, "%s(%s)", call.name, args_short[:120])
                        log.debug("Tool call [%d/%d] id=%s full_args=%s",
                                  i + 1, n_calls, getattr(call, 'id', '?'),
                                  str(args_dict)[:500])

                        try:
                            from stacy.agents.graph import execute_tool
                            t_tool = time.monotonic()
                            result = await execute_tool(call.name, args_dict)
                            status = result.get('status', '?')
                            log.log(25, "%s \u2192 %s (%.0fms)",
                                    call.name, status, _ms_since(t_tool))
                            log.debug("Tool result [%s]: %s",
                                      call.name, str(result.get('result', ''))[:500])
                        except Exception as tool_err:
                            log.error("Tool %s execution crashed: %s",
                                      call.name, tool_err, exc_info=True)
                            result = {"result": f"Error: {tool_err}",
                                      "status": "error"}

                        # Record in cross-session context
                        if self._context:
                            args_summary = ", ".join(
                                f"{k}={v}" for k, v in args_dict.items())
                            self._context.add_tool(
                                call.name, args_summary,
                                str(result.get("result", ""))[:80])

                        try:
                            t_send = time.monotonic()
                            await self.gemini.send_tool_result(session, call, result)
                            log.debug("Tool response sent for %s in %.0fms",
                                      call.name, _ms_since(t_send))
                        except Exception as send_err:
                            log.error("Failed to send tool result for %s: %s",
                                      call.name, send_err)
                            # Connection likely dead — break out and let
                            # reconnect handle it
                            self._tools_pending = False
                            return
                        self._touch()

                        # Check if the tool requested a session end
                        result_str = str(result.get("result", ""))
                        if "SESSION_END_REQUESTED" in result_str:
                            log.info("Tool %s requested session end — stopping", call.name)
                            self._tools_pending = False
                            self._graceful_stop = True
                            self._stop_event.set()
                            return

                    self._tools_pending = False  # Resume audio sender
                    log.debug("All %d tool responses sent, audio sender resumed", n_calls)

                # ── Tool call cancellation ────
                tcc = getattr(response, 'tool_call_cancellation', None)
                if tcc:
                    log.warning("Tool calls cancelled: %s",
                                getattr(tcc, 'ids', '?'))
                    self._tools_pending = False

            # Iterator exhausted — server closed WebSocket (normal behavior)
            session_dur = _ms_since(self._session_start) if self._session_start else 0
            log.debug("Receiver: stream closed (%d msgs, %d turns, %d tool calls, "
                      "session %.1fs)",
                      msg_count, self._turn_count, tool_call_count,
                      session_dur / 1000)

        except asyncio.CancelledError:
            log.debug("Receiver cancelled after %d msgs (%d turns, %d tool calls)",
                      msg_count, self._turn_count, tool_call_count)
            self._flush_transcripts("cancelled")

        except Exception as e:
            close_code = getattr(e, 'code', None)
            is_1008 = '1008' in str(e)
            if is_1008:
                log.warning("Receiver 1008 (known server bug during tool call "
                            "generation) — will reconnect")
            else:
                log.error("Receiver error (code=%s): %s", close_code, e,
                          exc_info=True)

            # Save whatever transcripts we have before they're lost
            self._flush_transcripts("1008" if is_1008 else "error")

            # If we were receiving audio, drain remaining playback
            if audio_bytes > 0 and self.audio.is_speaking:
                log.info("Draining remaining audio after disconnect...")
                self.audio.finish_turn()
                await self.audio.wait_until_done()
                self.audio.unmute_mic()
                self.state.set(StacyState.LISTENING)

            self._tools_pending = False
