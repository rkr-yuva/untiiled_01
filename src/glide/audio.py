"""Optional real-time 16 kHz PCM mic input and 24 kHz PCM audio playback.

Follows Gemini Live API requirements:
- Input audio: 16 kHz, 16-bit little-endian mono PCM.
- Output audio: 24 kHz, 16-bit little-endian mono PCM.
- Leading <=4-byte all-zero PCM chunks are filtered before playback/metrics.
- Zero-PCM helper provided for `gemini-live-duplex-1` WebSocket keepalive.
"""

from __future__ import annotations

import base64
import collections
import threading
from typing import Callable

try:
    import numpy as np
    import sounddevice as sd
except ImportError:  # pragma: no cover - optional in headless environments
    np = None  # type: ignore[assignment]
    sd = None  # type: ignore[assignment]

INPUT_SAMPLE_RATE = 16_000
OUTPUT_SAMPLE_RATE = 24_000
SAMPLE_WIDTH_BYTES = 2


def is_leading_tiny_zero_pcm(chunk: bytes) -> bool:
    """Return True for empty or <=4-byte all-zero leading PCM chunks."""
    if not chunk:
        return True
    return len(chunk) <= 4 and all(b == 0 for b in chunk)


def make_silence_pcm_16k(duration_ms: int = 200) -> bytes:
    """Return zero-filled 16 kHz 16-bit LE mono PCM bytes for Duplex keepalive."""
    num_samples = max(1, int(INPUT_SAMPLE_RATE * (duration_ms / 1000.0)))
    return b"\x00\x00" * num_samples


def make_silence_pcm_16k_b64(duration_ms: int = 200) -> str:
    return base64.b64encode(make_silence_pcm_16k(duration_ms)).decode("ascii")


def audio_available() -> bool:
    return sd is not None and np is not None


class AudioInputCapture:
    """Callback-driven 16 kHz mono PCM microphone capture (off until explicitly enabled)."""

    def __init__(
        self,
        on_chunk: Callable[[bytes], None],
        block_ms: int = 100,
    ) -> None:
        self._on_chunk = on_chunk
        self._block_frames = int(INPUT_SAMPLE_RATE * (block_ms / 1000.0))
        self._stream = None
        self._muted = True
        self._lock = threading.Lock()

    @property
    def is_muted(self) -> bool:
        return self._muted

    @property
    def is_running(self) -> bool:
        return self._stream is not None

    def set_muted(self, muted: bool) -> None:
        self._muted = muted

    def start(self) -> bool:
        if not audio_available():
            return False
        with self._lock:
            if self._stream is not None:
                return True

            def _callback(indata, frames, time_info, status) -> None:  # noqa: ARG001
                if self._muted:
                    return
                pcm = bytes(indata)
                if pcm:
                    self._on_chunk(pcm)

            try:
                self._stream = sd.RawInputStream(
                    samplerate=INPUT_SAMPLE_RATE,
                    blocksize=self._block_frames,
                    dtype="int16",
                    channels=1,
                    callback=_callback,
                )
                self._stream.start()
                return True
            except Exception:
                self._stream = None
                return False

    def stop(self) -> None:
        with self._lock:
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None


class AudioOutputPlayer:
    """Thread-safe 24 kHz mono PCM playback buffer with instant barge-in flush."""

    def __init__(self, enabled: bool = True, max_buffer_seconds: float = 4.0) -> None:
        self.enabled = enabled
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._stream = None
        self._awaiting_first_nonzero = True
        self._max_bytes = int(OUTPUT_SAMPLE_RATE * SAMPLE_WIDTH_BYTES * max_buffer_seconds)
        self.stats = collections.Counter()

    def start(self) -> bool:
        if not audio_available():
            return False
        with self._lock:
            if self._stream is not None:
                return True

            def _callback(outdata, frames, time_info, status) -> None:  # noqa: ARG001
                needed = frames * SAMPLE_WIDTH_BYTES
                with self._lock:
                    if not self.enabled or not self._buf:
                        outdata[:] = b"\x00" * needed
                        return
                    available = min(needed, len(self._buf))
                    outdata[:available] = self._buf[:available]
                    del self._buf[:available]
                    if available < needed:
                        outdata[available:] = b"\x00" * (needed - available)

            try:
                self._stream = sd.RawOutputStream(
                    samplerate=OUTPUT_SAMPLE_RATE,
                    dtype="int16",
                    channels=1,
                    blocksize=1200,  # ~50 ms low-latency chunks
                    callback=_callback,
                )
                self._stream.start()
                return True
            except Exception:
                self._stream = None
                return False

    def enqueue(self, pcm_24k: bytes) -> bool:
        """Append 24 kHz PCM bytes; drops tiny leading zero chunks. Returns True if queued."""
        if not pcm_24k:
            return False
        if self._awaiting_first_nonzero and is_leading_tiny_zero_pcm(pcm_24k):
            self.stats["dropped_leading_zero"] += 1
            return False
        self._awaiting_first_nonzero = False
        if not self.enabled:
            return False

        with self._lock:
            self._buf.extend(pcm_24k)
            if len(self._buf) > self._max_bytes:
                overflow = len(self._buf) - self._max_bytes
                del self._buf[:overflow]
        self.stats["enqueued_chunks"] += 1
        return True

    def reset_turn(self) -> None:
        self._awaiting_first_nonzero = True

    def flush(self) -> None:
        """Immediately clear queued audio (called on `output.interrupted` or stop)."""
        with self._lock:
            self._buf.clear()
        self._awaiting_first_nonzero = True
        self.stats["flushes"] += 1

    def stop(self) -> None:
        self.flush()
        with self._lock:
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
