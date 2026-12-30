"""Background asyncio + hardware orchestrator bridging Glide core to UI or CLI."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Callable

from glide.actions import ActionExecutor, OverlayEvent
from glide.audio import AudioInputCapture, AudioOutputPlayer, audio_available
from glide.config import GlideConfig
from glide.live_client import GlideLiveClient, TranscriptRow
from glide.safety import (
    ConfirmationBroker,
    DoubleEscTracker,
    HumanTakeoverDetector,
    PendingConfirmation,
    PrivacyAuditLog,
)
from glide.screen import MonitorBounds, ScreenCapturer, list_monitors
from glide.tools import ToolDispatcher


class GlideController:
    """Thread-safe controller invoked by the PySide6 UI or CLI runner."""

    def __init__(
        self,
        config: GlideConfig,
        *,
        on_status: Callable[[str], None] | None = None,
        on_state: Callable[[bool, bool, bool], None] | None = None,  # (running, paused, mic_on)
        on_transcript: Callable[[list[TranscriptRow]], None] | None = None,
        on_overlay: Callable[[OverlayEvent], None] | None = None,
        on_confirm_needed: Callable[[PendingConfirmation], None] | None = None,
        on_confirm_cleared: Callable[[str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config
        self._on_status = on_status
        self._on_state = on_state
        self._on_transcript = on_transcript
        self._on_overlay = on_overlay
        self._on_confirm_needed = on_confirm_needed
        self._on_confirm_cleared = on_confirm_cleared
        self._on_error = on_error

        self.monitors: list[MonitorBounds] = list_monitors()
        active_mon = self._find_monitor(config.monitor_index)

        self.audit = PrivacyAuditLog()
        self.broker = ConfirmationBroker()
        self.esc_tracker = DoubleEscTracker(window_seconds=1.0)
        self.takeover = HumanTakeoverDetector(threshold_px=config.takeover_threshold_px)
        self.capturer = ScreenCapturer(monitor_index=active_mon.index)
        self.executor = ActionExecutor(
            monitor=active_mon,
            move_duration=config.move_duration,
            use_clipboard_for_typing=config.use_clipboard_for_typing,
            dry_run=config.dry_run,
            on_overlay=on_overlay,
            takeover=self.takeover,
        )
        self.audio_out = AudioOutputPlayer(enabled=config.speaker_enabled)
        self.audio_in = AudioInputCapture(on_chunk=self._handle_mic_chunk)

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._takeover_thread: threading.Thread | None = None
        self._client: GlideLiveClient | None = None
        self._running = False
        self._paused = False
        self._mic_on = False
        self._lock = threading.Lock()

    def _find_monitor(self, index: int) -> MonitorBounds:
        for m in self.monitors:
            if m.index == index:
                return m
        return self.monitors[0]

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def is_mic_on(self) -> bool:
        return self._mic_on

    @property
    def active_monitor(self) -> MonitorBounds:
        return self.executor.mapper.monitor

    def _notify_state(self) -> None:
        if self._on_state is not None:
            self._on_state(self._running, self._paused, self._mic_on)

    def _notify_status(self, msg: str) -> None:
        if self._on_status is not None:
            self._on_status(msg)

    def _notify_error(self, msg: str) -> None:
        if self._on_error is not None:
            self._on_error(msg)

    def _handle_mic_chunk(self, pcm: bytes) -> None:
        client = self._client
        if client is not None and self._loop is not None and self._mic_on:
            self._loop.call_soon_threadsafe(client.push_audio_chunk, pcm)

    def update_config(self, new_config: GlideConfig) -> None:
        self.config = new_config
        mon = self._find_monitor(new_config.monitor_index)
        self.capturer.set_monitor(mon.index)
        self.executor.update_monitor(mon)
        self.executor.move_duration = new_config.move_duration
        self.executor.dry_run = new_config.dry_run
        self.executor.use_clipboard_for_typing = new_config.use_clipboard_for_typing
        self.takeover.threshold_px = new_config.takeover_threshold_px
        self.audio_out.enabled = new_config.speaker_enabled

    def start_session(self) -> bool:
        with self._lock:
            if self._running:
                return True
            if not self.config.api_key:
                self._notify_error("Add your GEMINI_API_KEY in Settings (or .env) first.")
                return False
            self._running = True
            self._paused = False
            self.esc_tracker.reset()
            self.takeover.reset(self.executor.get_cursor_position())

        self._notify_state()
        self.audio_out.start()

        if self.config.mic_enabled_on_start:
            self.set_mic_enabled(True)
        else:
            self._mic_on = False
            self._notify_state()

        self._thread = threading.Thread(target=self._run_loop, name="glide-live-loop", daemon=True)
        self._thread.start()
        self._takeover_thread = threading.Thread(
            target=self._watch_human_takeover, name="glide-takeover-watch", daemon=True
        )
        self._takeover_thread.start()
        return True

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop

        def _capture_frame(force: bool) -> str | None:
            return self.capturer.capture_frame_if_needed(
                max_width=self.config.jpeg_max_width,
                quality=self.config.jpeg_quality,
                max_bytes=self.config.jpeg_max_bytes,
                skip_unchanged=self.config.skip_unchanged_frames,
                heartbeat_seconds=self.config.heartbeat_frame_seconds,
                force=force,
            )

        async def _request_fresh() -> bool:
            return await client.send_fresh_frame()

        dispatcher = ToolDispatcher(
            self.executor,
            safety_mode=self.config.safety_mode,
            confirmation_broker=self.broker,
            confirmation_timeout=self.config.confirmation_timeout_seconds,
            audit_log=self.audit,
            on_confirmation_needed=self._on_confirm_needed,
            on_confirmation_cleared=self._on_confirm_cleared,
            on_request_fresh_frame=_request_fresh,
            is_paused=lambda: self._paused,
        )

        client = GlideLiveClient(
            self.config,
            dispatcher,
            capture_frame=_capture_frame,
            audio_player=self.audio_out,
            on_status=self._notify_status,
            on_transcript=self._on_transcript,
            on_error=self._notify_error,
        )
        client.set_mic_active(self._mic_on)
        self._client = client

        try:
            loop.run_until_complete(client.run())
        except Exception:
            pass
        finally:
            self._client = None
            self.broker.cancel_all()
            self.audio_in.stop()
            self.audio_out.stop()
            self.capturer.close()
            self._running = False
            self._paused = False
            self._mic_on = False
            self._loop = None
            self._notify_state()
            loop.close()

    def _watch_human_takeover(self) -> None:
        while self._running:
            time.sleep(0.15)
            if not self._running or self._paused or not self.config.takeover_pause_enabled:
                continue
            if self.executor.dry_run:
                continue
            pos = self.executor.get_cursor_position()
            if self.takeover.check_user_moved(pos):
                self._paused = True
                self._notify_status("Paused — you took control")
                self._notify_state()

    def stop_session(self, reason: str = "Stopped") -> None:
        self._paused = False
        self.broker.cancel_all()
        client = self._client
        loop = self._loop
        if client is not None and loop is not None:
            loop.call_soon_threadsafe(client.request_stop)
        self.audio_in.set_muted(True)
        self.audio_in.stop()
        self.audio_out.flush()
        self._mic_on = False
        self._notify_status(reason)
        self._notify_state()

    def emergency_abort(self) -> None:
        """Immediate kill-switch invoked by double-Esc."""
        self.stop_session("Aborted (Esc ×2)")

    def handle_global_escape(self) -> bool:
        if self._running and self.esc_tracker.register_escape():
            self.emergency_abort()
            return True
        return False

    def set_paused(self, paused: bool) -> None:
        if not self._running:
            return
        self._paused = bool(paused)
        if not self._paused:
            self.takeover.reset(self.executor.get_cursor_position())
            self._notify_status("Resumed")
        else:
            self.audio_out.flush()
            self._notify_status("Paused")
        self._notify_state()

    def set_mic_enabled(self, enabled: bool) -> bool:
        if enabled and not audio_available():
            self._notify_error(
                "Microphone audio requires `sounddevice` and `numpy` (and a connected mic)."
            )
            return False
        if enabled:
            started = self.audio_in.start()
            if not started:
                self._notify_error("Could not open microphone input device.")
                return False
            self.audio_in.set_muted(False)
            self._mic_on = True
        else:
            self.audio_in.set_muted(True)
            self._mic_on = False

        if self._client is not None:
            self._client.set_mic_active(self._mic_on)
        self._notify_state()
        return True

    def set_speaker_enabled(self, enabled: bool) -> None:
        self.config = self.config.model_copy(update={"speaker_enabled": bool(enabled)})
        self.audio_out.enabled = bool(enabled)
        if not enabled:
            self.audio_out.flush()

    def send_text_command(self, text: str, immediate: bool = True) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        if not self._running:
            if not self.start_session():
                return
            # Wait briefly on a tiny thread for the WebSocket to connect, then send
            def _send_after_connect() -> None:
                deadline = time.monotonic() + 12.0
                while time.monotonic() < deadline and self._running:
                    c = self._client
                    l = self._loop
                    if c is not None and l is not None and c.is_connected:
                        asyncio.run_coroutine_threadsafe(c.send_text(cleaned, immediate=immediate), l)
                        return
                    time.sleep(0.15)
                self._notify_error("Timed out waiting for Gemini Live session to connect.")

            threading.Thread(target=_send_after_connect, daemon=True).start()
            return

        client = self._client
        loop = self._loop
        if client is not None and loop is not None:
            asyncio.run_coroutine_threadsafe(client.send_text(cleaned, immediate=immediate), loop)

    def resolve_confirmation(self, request_id: str, approved: bool) -> None:
        self.broker.resolve(request_id, approved)

    def shutdown(self) -> None:
        self.stop_session("Closing")
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
