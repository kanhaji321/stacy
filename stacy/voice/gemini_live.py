"""
Gemini Live API client with anti-1008 hardening.

Features:
- Context window compression (prevents token overflow → 1008)
- Session resumption (handles server-initiated disconnects gracefully)
- Input/output transcription (for logging what user/Stacy said)
- Tool result sanitization (truncation, JSON safety)
"""

import os
import time

from stacy.log import get_logger

log = get_logger("voice.gemini")


class GeminiLiveClient:
    """Manages Gemini Live WebSocket sessions."""

    def __init__(self, model_id: str, tools: list[dict], persona: str,
                 context_provider=None):
        from dotenv import load_dotenv
        load_dotenv()

        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise EnvironmentError("GEMINI_API_KEY not set in .env")

        from google import genai
        from google.genai import types

        self._genai = genai
        self._types = types
        self.model_id = model_id
        self.tools = tools
        self._base_persona = persona
        self._context_provider = context_provider  # callable → str
        self._resume_handle: str | None = None

        self.client = genai.Client(
            api_key=api_key,
            http_options={"api_version": "v1beta"},
        )

        self._audio_sends = 0
        self._audio_bytes_sent = 0

        log.debug("GeminiLiveClient initialized (model=%s, %d tool groups)",
                 model_id, len(tools))
        log.debug("  api_key=%s...%s, context_provider=%s",
                  api_key[:8], api_key[-4:],
                  "yes" if context_provider else "no")

    def _build_config(self):
        """Build LiveConnectConfig with all anti-1008 protections."""
        types = self._types

        # Build persona with current context block
        if self._context_provider:
            context_block = self._context_provider()
            from stacy.persona import build_persona
            persona = build_persona(context_block)
            log.debug("Persona with context: %d chars (+%d context)",
                      len(persona), len(context_block))
        else:
            persona = self._base_persona

        config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=persona,
            tools=self.tools,

            # Anti-1008 #1: Context window compression
            # Prevents token overflow by sliding-window compression
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),

            # Anti-1008 #2: Session resumption
            # Recovers from server-initiated disconnects without losing context
            session_resumption=types.SessionResumptionConfig(
                handle=self._resume_handle,
            ),

            # Transcriptions for logging
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
        )

        log.debug("Config built: resume_handle=%s, compression=enabled",
                  "set" if self._resume_handle else "none")
        return config

    def update_persona(self, persona: str):
        """Update the base system instruction for subsequent connections."""
        self._base_persona = persona
        log.debug("Base persona updated (%d chars)", len(persona))

    def update_resume_handle(self, handle: str):
        """Store the latest session resumption handle from server."""
        self._resume_handle = handle
        log.debug("Resume handle updated")

    def clear_resume_handle(self):
        """Clear resumption handle (for fresh sessions)."""
        self._resume_handle = None
        log.debug("Resume handle cleared")

    async def connect(self):
        """Return async context manager for a Gemini Live session."""
        config = self._build_config()
        # Reset per-connection counters
        self._audio_sends = 0
        self._audio_bytes_sent = 0
        log.debug("Connecting to Gemini Live (%s)...", self.model_id)
        t0 = time.monotonic()
        ctx = self.client.aio.live.connect(model=self.model_id, config=config)
        log.debug("connect() call returned in %.0fms",
                  (time.monotonic() - t0) * 1000)
        return ctx

    async def send_audio(self, session, chunk: bytes):
        """Send a PCM audio chunk to Gemini via realtime input."""
        try:
            await session.send_realtime_input(
                audio=self._types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
            )
            self._audio_sends += 1
            self._audio_bytes_sent += len(chunk)
        except Exception as e:
            log.error("Audio send error after %d sends (%.1f KB total): %s",
                      self._audio_sends, self._audio_bytes_sent / 1024, e)
            raise

    async def send_tool_result(self, session, tool_call, result: dict):
        """
        Send tool execution result back to Gemini.

        Anti-1008 measures:
        - Truncates values to TOOL_RESULT_MAX_LENGTH chars
        - Ensures all values are JSON-serializable strings
        - Matches FunctionResponse.id exactly to FunctionCall.id
        """
        import config as cfg

        try:
            # Sanitize: ensure all values are safe strings
            safe_result = {}
            for key, val in result.items():
                s = str(val)
                if len(s) > cfg.TOOL_RESULT_MAX_LENGTH:
                    orig_len = len(s)
                    s = s[:cfg.TOOL_RESULT_MAX_LENGTH - 15] + "...(truncated)"
                    log.warning("Truncated tool result key '%s' (%d → %d chars)",
                                key, orig_len, len(s))
                safe_result[key] = s
            # Anti-1008: tell the model to wait until it's idle before
            # reacting to this result — prevents audio+tool_call collision
            # where the server drops the connection with 1008.
            safe_result["scheduling"] = "WHEN_IDLE"
            log.debug("Sending tool response: id=%s, name=%s, keys=%s, total=%d chars",
                      tool_call.id, tool_call.name, list(safe_result.keys()),
                      sum(len(v) for v in safe_result.values()))

            t0 = time.monotonic()
            await session.send_tool_response(
                function_responses=[self._types.FunctionResponse(
                    id=tool_call.id,
                    name=tool_call.name,
                    response=safe_result,
                )]
            )
            log.debug("Tool response sent: %s (%.0fms)",
                     tool_call.name, (time.monotonic() - t0) * 1000)

        except Exception as e:
            log.error("Tool result send error (id=%s, name=%s): %s",
                      tool_call.id, tool_call.name, e)
            raise
