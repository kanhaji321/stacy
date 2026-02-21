"""
Audio service — mic input via PvRecorder + TTS playback via mpv pipe.

Mic input runs in a background thread, pushes PCM chunks to an asyncio queue.
TTS playback pipes raw PCM to mpv's stdin.
"""

import asyncio
import math
import os
import queue
import struct
import subprocess
import threading
import time

import numpy as np

from stacy.log import get_logger

log = get_logger("voice.audio")


class AudioService:
    def __init__(self, sample_rate: int, tts_sample_rate: int, frame_length: int):
        self._sample_rate = sample_rate
        self._tts_sample_rate = tts_sample_rate
        self._frame_length = frame_length

        # Mic input
        self._recorder = None
        self._read_thread: threading.Thread | None = None
        self._running = False
        self.input_queue: asyncio.Queue | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

        # TTS playback
        self._play_queue: queue.Queue = queue.Queue()
        self._play_thread: threading.Thread | None = None
        self._mpv_proc: subprocess.Popen | None = None
        self._mpv_done = threading.Event()
        self._mpv_done.set()

        # Mic gate
        self.mic_muted = False

        log.debug("AudioService initialized (mic=%dHz, tts=%dHz, frame=%d)",
                 sample_rate, tts_sample_rate, frame_length)

    # ── Mic Input ────────────────────────────────────────

    def start_input(self, loop: asyncio.AbstractEventLoop):
        """Start mic recording in a background thread."""
        if self._running:
            log.warning("Mic input already running")
            return

        from pvrecorder import PvRecorder

        self._loop = loop
        self.input_queue = asyncio.Queue()
        self._running = True
        self.mic_muted = False  # Reset mic gate for new session
        self._recorder = PvRecorder(frame_length=self._frame_length, device_index=-1)
        self._recorder.start()
        self._read_thread = threading.Thread(target=self._read_loop, daemon=True)
        self._read_thread.start()
        log.debug("Mic input started (frame_length=%d, device=%s)",
                 self._frame_length,
                 getattr(self._recorder, 'selected_device', 'default'))

    def stop_input(self):
        """Stop mic recording and clean up."""
        self._running = False
        if self._read_thread and self._read_thread.is_alive():
            self._read_thread.join(timeout=2)
        if self._recorder:
            try:
                self._recorder.stop()
                self._recorder.delete()
            except Exception as e:
                log.warning("Recorder cleanup error: %s", e)
            self._recorder = None
        log.debug("Mic input stopped")

    def _read_loop(self):
        """Background thread: read PCM from PvRecorder, push to async queue."""
        import config as cfg

        # Lazy-import noisereduce — only if enabled, avoid startup cost otherwise
        _nr = None
        if cfg.NOISE_REDUCTION_ENABLED and cfg.NOISE_REDUCTION_STRENGTH > 0:
            try:
                import noisereduce as _nr
                log.info("Noise reduction enabled (strength=%.2f)", cfg.NOISE_REDUCTION_STRENGTH)
            except ImportError:
                log.warning("noisereduce not installed — noise reduction disabled")

        log.debug("Mic read loop started (thread=%s)", threading.current_thread().name)
        chunk_count = 0
        total_bytes = 0
        t_start = time.monotonic()
        try:
            while self._running:
                pcm = self._recorder.read()

                # ── Mild noise reduction (optional) ──────────────
                if _nr is not None:
                    arr = np.array(pcm, dtype=np.float32)
                    arr = _nr.reduce_noise(
                        y=arr,
                        sr=cfg.SAMPLE_RATE,
                        stationary=True,
                        prop_decrease=cfg.NOISE_REDUCTION_STRENGTH,
                        n_fft=256,          # small FFT = low latency
                        n_jobs=1,
                    )
                    pcm = arr.astype(np.int16).tolist()

                chunk = struct.pack(f"{len(pcm)}h", *pcm)
                chunk_count += 1
                total_bytes += len(chunk)
                if self._loop and self.input_queue is not None:
                    self._loop.call_soon_threadsafe(self.input_queue.put_nowait, chunk)
                # Log mic stats every 500 chunks (~16s at 512 frames / 16kHz)
                if chunk_count % 500 == 0:
                    elapsed = time.monotonic() - t_start
                    qsz = self.input_queue.qsize() if self.input_queue else 0
                    log.debug("Mic: %d chunks, %.1f KB, %.1f chunks/s, queue=%d",
                              chunk_count, total_bytes / 1024,
                              chunk_count / elapsed, qsz)
        except Exception as e:
            if self._running:
                log.error("Mic read loop error: %s", e, exc_info=True)
        elapsed = time.monotonic() - t_start
        log.debug("Mic read loop ended: %d chunks, %.1f KB in %.1fs",
                  chunk_count, total_bytes / 1024, elapsed)

    # ── Mic Gate ─────────────────────────────────────────

    def mute_mic(self):
        """Mute mic — sender will skip chunks."""
        if not self.mic_muted:
            self.mic_muted = True
            log.debug("Mic muted")

    def unmute_mic(self):
        """Unmute mic — sender resumes sending."""
        if self.mic_muted:
            self.mic_muted = False
            log.debug("Mic unmuted")

    # ── TTS Playback ─────────────────────────────────────

    def queue_audio(self, data: bytes):
        """Queue audio data for playback. Auto-starts play thread if needed."""
        self._play_queue.put(data)
        if self._play_thread is None or not self._play_thread.is_alive():
            self._mpv_done.clear()
            self._play_thread = threading.Thread(target=self._play_loop, daemon=True)
            self._play_thread.start()
            log.debug("Playback thread started (thread=%s)",
                      self._play_thread.name)

    def _play_loop(self):
        """Background thread: pipe audio data to mpv."""
        log.debug("Play loop started")
        bytes_written = 0
        chunks_written = 0
        t_start = time.monotonic()
        try:
            while True:
                try:
                    data = self._play_queue.get(timeout=0.5)
                except queue.Empty:
                    continue

                if data is None:  # Sentinel → end of turn
                    log.debug("Play loop: sentinel received (wrote %d chunks, %.1f KB)",
                              chunks_written, bytes_written / 1024)
                    break

                if self._mpv_proc is None or self._mpv_proc.poll() is not None:
                    self._spawn_mpv()

                if self._mpv_proc and self._mpv_proc.stdin:
                    self._mpv_proc.stdin.write(data)
                    bytes_written += len(data)
                    chunks_written += 1
        except Exception as e:
            log.error("Play loop error: %s", e, exc_info=True)
        finally:
            self._finish_mpv()
            elapsed = time.monotonic() - t_start
            duration_est = bytes_written / (self._tts_sample_rate * 2) if bytes_written else 0
            log.debug("Play loop ended: %d chunks, %.1f KB, ~%.1fs audio, wall=%.1fs",
                      chunks_written, bytes_written / 1024, duration_est, elapsed)

    def _spawn_mpv(self):
        """Start mpv process reading raw PCM from stdin."""
        cmd = [
            "mpv", "--no-terminal",
            "--demuxer=rawaudio",
            "--demuxer-rawaudio-channels=1",
            f"--demuxer-rawaudio-rate={self._tts_sample_rate}",
            "--demuxer-rawaudio-format=s16le",
            # Reduce playback start latency without glitching
            "--audio-buffer=0.15",          # 150ms buffer (absorbs network jitter)
            "--demuxer-readahead-secs=0",   # no readahead for stdin pipe
            "--cache=no",                   # disable cache for realtime
            "-",
        ]
        log.debug("Spawning mpv: %s", ' '.join(cmd))
        self._mpv_proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        log.debug("mpv spawned (pid=%d)", self._mpv_proc.pid)

    def _finish_mpv(self):
        """Close mpv stdin (it plays remaining buffer then exits)."""
        if self._mpv_proc:
            pid = self._mpv_proc.pid
            t0 = time.monotonic()
            try:
                if self._mpv_proc.stdin:
                    self._mpv_proc.stdin.close()
                self._mpv_proc.wait(timeout=10)
                log.debug("mpv pid=%d exited (rc=%d, %.0fms)",
                          pid, self._mpv_proc.returncode,
                          (time.monotonic() - t0) * 1000)
            except Exception as e:
                log.warning("mpv pid=%d finish error: %s (%.0fms)",
                            pid, e, (time.monotonic() - t0) * 1000)
                try:
                    self._mpv_proc.kill()
                except Exception:
                    pass
            self._mpv_proc = None
        self._mpv_done.set()

    def finish_turn(self):
        """Signal end of audio for this turn. mpv will play remaining buffer then exit."""
        self._play_queue.put(None)
        log.debug("Turn finish sentinel sent")

    async def wait_until_done(self):
        """Async-wait for mpv to finish playing all queued audio."""
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._mpv_done.wait)

    @property
    def is_speaking(self) -> bool:
        """True if mpv is currently playing audio."""
        return not self._mpv_done.is_set()

    def stop_playback(self):
        """Force-stop any active playback immediately."""
        drained = 0
        while not self._play_queue.empty():
            try:
                self._play_queue.get_nowait()
                drained += 1
            except queue.Empty:
                break
        # Send sentinel to end play loop
        self._play_queue.put(None)
        # Kill mpv if alive
        if self._mpv_proc:
            pid = self._mpv_proc.pid
            try:
                self._mpv_proc.kill()
            except Exception:
                pass
            log.info("Playback force-stopped (drained %d queued chunks, killed mpv pid=%d)",
                     drained, pid)
        else:
            log.info("Playback force-stopped (drained %d queued chunks, no mpv)", drained)

    # ── Utilities ────────────────────────────────────────

    @staticmethod
    def calculate_rms(chunk: bytes) -> float:
        """Calculate RMS of int16 PCM audio data."""
        count = len(chunk) // 2
        if count == 0:
            return 0.0
        samples = struct.unpack(f"{count}h", chunk)
        sum_sq = sum(s * s for s in samples)
        return math.sqrt(sum_sq / count)

    @staticmethod
    def play_sound(path: str):
        """Fire-and-forget sound effect via mpv."""
        if not os.path.exists(path):
            log.warning("Sound file not found: %s", path)
            return
        log.debug("Playing sound: %s", path)
        subprocess.Popen(
            ["mpv", "--no-terminal", "--no-video", path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
