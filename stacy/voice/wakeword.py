"""
Wake word detection using Picovoice Porcupine.

Runs in a background thread with its own PvRecorder instance.
When detected, calls the on_detected callback.
Gracefully degrades if dependencies are missing.
"""

import os
import threading
import time
from typing import Callable

from stacy.log import get_logger

log = get_logger("voice.wakeword")


class WakeWordService:
    def __init__(self, model_path: str, sensitivity: float, on_detected: Callable):
        """
        Args:
            model_path: Path to the .ppn wake word model file.
            sensitivity: Detection sensitivity (0.0 - 1.0).
            on_detected: Callback fired when wake word is detected (called from bg thread).
        """
        self._model_path = model_path
        self._sensitivity = sensitivity
        self._on_detected = on_detected
        self._thread: threading.Thread | None = None
        self._running = False
        self._available = True

        # Pre-check requirements
        access_key = os.environ.get("PICOVOICE_ACCESS_KEY")
        if not access_key:
            log.warning("PICOVOICE_ACCESS_KEY not set — wake word disabled")
            self._available = False
            return

        if not os.path.exists(model_path):
            log.warning("Wake word model not found: %s — disabled", model_path)
            self._available = False
            return

        try:
            import pvporcupine
            self._pvporcupine = pvporcupine
        except ImportError:
            log.warning("pvporcupine not installed — wake word disabled")
            self._available = False
            return

        self._access_key = access_key
        log.debug("WakeWordService ready (model=%s, sensitivity=%.2f)",
                 os.path.basename(model_path), sensitivity)

    @property
    def available(self) -> bool:
        return self._available

    def start(self):
        """Start listening for wake word in background thread."""
        if not self._available:
            log.warning("Wake word not available, cannot start")
            return
        if self._running:
            log.warning("Wake word already running")
            return

        self._running = True
        self._thread = threading.Thread(target=self._listen_loop, daemon=True)
        self._thread.start()
        log.debug("Wake word listener started")

    def stop(self):
        """Stop listening and clean up resources."""
        if not self._running:
            return
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)
        self._thread = None
        log.debug("Wake word listener stopped")

    def _listen_loop(self):
        """Background thread: listen for wake word using Porcupine."""
        porcupine = None
        recorder = None

        try:
            t0 = time.monotonic()
            porcupine = self._pvporcupine.create(
                access_key=self._access_key,
                keyword_paths=[self._model_path],
                sensitivities=[self._sensitivity],
            )
            log.debug("Porcupine created in %.0fms (version=%s)",
                      (time.monotonic() - t0) * 1000,
                      getattr(porcupine, 'version', '?'))

            from pvrecorder import PvRecorder
            recorder = PvRecorder(frame_length=porcupine.frame_length, device_index=-1)
            recorder.start()

            log.debug("Porcupine active (frame_length=%d, sample_rate=%d, thread=%s)",
                      porcupine.frame_length,
                      getattr(porcupine, 'sample_rate', '?'),
                      threading.current_thread().name)

            frames_processed = 0
            t_listen_start = time.monotonic()
            while self._running:
                pcm = recorder.read()
                result = porcupine.process(pcm)
                frames_processed += 1
                if result >= 0:
                    listen_dur = time.monotonic() - t_listen_start
                    log.info("*** Wake word detected! (after %d frames, %.1fs listening) ***",
                             frames_processed, listen_dur)
                    self._on_detected()
                    # Wait until stopped (session will stop us to release the mic)
                    while self._running:
                        time.sleep(0.1)
                    log.debug("Wake word wait-loop exited, frames_processed=%d",
                              frames_processed)

        except Exception as e:
            if self._running:
                log.error("Wake word loop error: %s", e)
        finally:
            if recorder:
                try:
                    recorder.stop()
                    recorder.delete()
                except Exception:
                    pass
            if porcupine:
                try:
                    porcupine.delete()
                except Exception:
                    pass
            log.debug("Wake word loop exited")
