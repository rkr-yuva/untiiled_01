"""Gemini Live Interactions API (v1beta) real-time desktop agent client."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from glide.audio import AudioOutputPlayer, make_silence_pcm_16k_b64
from glide.config import GlideConfig
from glide.tools import ToolDispatcher, build_tool_declarations

try:
    from google import genai
except ImportError:  # pragma: no cover - optional in headless test environments
    genai = None  # type: ignore[assignment]


BASE_SYSTEM_INSTRUCTION = """\
You are Glide, a fast, helpful Windows desktop computer-use assistant.
You can continuously see the user's screen as a live stream of frames and act on it using your tools.

Key rules:
1. Coordinates are normalized integers from 0 to 1000 on both axes:
   - (0, 0) is the top-left corner of the active monitor.
   - (1000, 1000) is the bottom-right corner.
2. Act step-by-step and verify visually after clicking, typing, or launching apps.
   If you are unsure what changed, call take_fresh_screenshot or wait briefly.
3. Keep spoken and text updates very concise (1-2 short sentences), telling the user what you are doing.
4. When explaining or teaching, use highlight_region (circle, box, or arrow with a short label)
   and clear_overlays when done.
5. Prefer keyboard shortcuts (e.g. ctrl+l in browsers, win+s for search) and launch_app when faster
   and more reliable than hunting tiny icons.
6. Never try to bypass security prompts, UAC dialogs, CAPTCHAs, or payment confirmations.
   Pause and ask the user to handle passwords, banking, or sensitive approvals directly.
7. If the user interrupts or changes direction, stop the old plan immediately and follow their new instruction.
"""


def build_system_instruction(custom_instructions: str = "") -> str:
    extra = custom_instructions.strip()
    if not extra:
        return BASE_SYSTEM_INSTRUCTION
    return f"{BASE_SYSTEM_INSTRUCTION}\n\nUser preferences:\n{extra}"


def event_to_dict(event: Any) -> dict[str, Any]:
    """Normalize dict or typed Pydantic SDK events into plain dictionaries."""
    if isinstance(event, dict):
        return event
    if hasattr(event, "model_dump"):
        return event.model_dump(exclude_none=False)
    if hasattr(event, "__dict__"):
        return dict(vars(event))
    return {}


@dataclass
class TranscriptRow:
    transcript_id: str
    source: str  # "user" | "model"
    text: str
    is_final: bool = False


class RollingTranscript:
    """3-row rolling captions buffer keyed by `(transcript_id, source)`.

    Works cleanly for both turn-based `gemini-live-1` and overlapping speech in
    `gemini-live-duplex-1`.
    """

    def __init__(self, max_rows: int = 3) -> None:
        self.max_rows = max(1, max_rows)
        self._rows: OrderedDict[str, TranscriptRow] = OrderedDict()

    def apply_event(self, event: dict[str, Any]) -> list[TranscriptRow]:
        etype = str(event.get("event_type", ""))
        tid = str(event.get("transcript_id") or "")
        source = str(event.get("source") or "model")
        key = f"{source}:{tid or 'default'}"
        text = event.get("text")
        is_final = event.get("transcription_type") == "final" or etype == "output.transcript.stop"

        if etype == "output.transcript.start":
            row = TranscriptRow(transcript_id=tid or key, source=source, text=str(text or ""), is_final=False)
            self._rows[key] = row
            self._rows.move_to_end(key)
        elif etype == "output.transcript.delta":
            existing = self._rows.get(key)
            if existing is None:
                self._rows[key] = TranscriptRow(
                    transcript_id=tid or key,
                    source=source,
                    text=str(text or ""),
                    is_final=is_final,
                )
            else:
                if text:
                    # Interim replacement or incremental delta handling
                    if is_final:
                        existing.text = str(text)
                    else:
                        existing.text += str(text)
                existing.is_final = existing.is_final or is_final
                self._rows.move_to_end(key)
        elif etype == "output.transcript.stop":
            existing = self._rows.get(key)
            if existing is None:
                self._rows[key] = TranscriptRow(
                    transcript_id=tid or key,
                    source=source,
                    text=str(text or ""),
                    is_final=True,
                )
            else:
                if text:
                    existing.text = str(text)
                existing.is_final = True
                self._rows.move_to_end(key)

        while len(self._rows) > self.max_rows:
            self._rows.popitem(last=False)
        return self.snapshot()

    def snapshot(self) -> list[TranscriptRow]:
        return list(self._rows.values())

    def clear(self) -> None:
        self._rows.clear()


FrameCaptureFn = Callable[[bool], str | None]  # arg: force=True/False -> JPEG base64 or None
StatusCallback = Callable[[str], None]
TranscriptCallback = Callable[[list[TranscriptRow]], None]
ErrorCallback = Callable[[str], None]
SessionFactory = Callable[[GlideConfig], Any]


def build_interaction_create_kwargs(config: GlideConfig) -> dict[str, Any]:
    """Build exact `client.interactions.create(...)` arguments pinned to v1beta."""
    return {
        "model": config.model,
        "store": False,
        "system_instruction": build_system_instruction(config.custom_instructions),
        "tools": build_tool_declarations(),
        "generation_config": {
            "thinking_level": config.thinking_level,  # lowercase on Live Interactions!
            "speech_config": [{"voice": config.voice, "language": config.language}],
        },
        "api_version": "v1beta",
    }


def _default_genai_client(config: GlideConfig) -> Any:
    if genai is None:
        raise RuntimeError(
            "`google-genai` (>=3.11.0) is not installed. Run `pip install -U google-genai`."
        )
    if not config.api_key:
        raise RuntimeError("Missing GEMINI_API_KEY. Open Settings or add it to your .env file.")
    return genai.Client(api_key=config.api_key, http_options={"api_version": "v1beta"})


class GlideLiveClient:
    """Manages one active Gemini Live Interactions streaming session."""

    def __init__(
        self,
        config: GlideConfig,
        dispatcher: ToolDispatcher,
        *,
        capture_frame: FrameCaptureFn,
        audio_player: AudioOutputPlayer | None = None,
        on_status: StatusCallback | None = None,
        on_transcript: TranscriptCallback | None = None,
        on_error: ErrorCallback | None = None,
        client_factory: SessionFactory | None = None,
        keepalive_interval_s: float = 0.2,
    ) -> None:
        self.config = config
        self.dispatcher = dispatcher
        self._capture_frame = capture_frame
        self._audio_player = audio_player
        self._on_status = on_status
        self._on_transcript = on_transcript
        self._on_error = on_error
        self._client_factory = client_factory or _default_genai_client
        self._keepalive_interval_s = max(0.1, min(0.5, keepalive_interval_s))

        self.transcript = RollingTranscript(max_rows=3)
        self.interaction_id: str | None = None
        self.model_status: str = "idle"
        self.frames_sent: int = 0

        self._session: Any = None
        self._send_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._audio_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=64)
        self._last_real_audio_sent_at: float = 0.0
        self._mic_active: bool = False
        self._send_error: BaseException | None = None
        self._tool_tasks: set[asyncio.Task[None]] = set()
        self._silence_b64 = make_silence_pcm_16k_b64(int(self._keepalive_interval_s * 1000))

    @property
    def is_connected(self) -> bool:
        return self._session is not None and not self._stop_event.is_set()

    def set_mic_active(self, active: bool) -> None:
        self._mic_active = bool(active)

    def push_audio_chunk(self, pcm_16k: bytes) -> None:
        """Thread-safe/loop-safe non-blocking enqueue of mic PCM (drops oldest if backed up)."""
        if self._stop_event.is_set() or not pcm_16k:
            return
        if self._audio_queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self._audio_queue.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            self._audio_queue.put_nowait(pcm_16k)

    def _emit_status(self, text: str) -> None:
        if self._on_status is not None:
            self._on_status(text)

    def _emit_error(self, text: str) -> None:
        if self._on_error is not None:
            self._on_error(text)

    async def _send_event(self, payload: dict[str, Any]) -> None:
        session = self._session
        if session is None:
            raise RuntimeError("No active Gemini Live session.")
        async with self._send_lock:
            await session.send(payload)

    async def send_text(self, text: str, immediate: bool = True) -> bool:
        """Send a discrete mid-session text command (`gemini-live-1` only)."""
        cleaned = text.strip()
        if not cleaned:
            return False
        if not self.config.supports_text_turns:
            self._emit_error(
                "gemini-live-duplex-1 is voice-only mid-session (discrete text turns are "
                "supported on gemini-live-1)."
            )
            return False
        if not self.is_connected:
            self._emit_error("Start a session before sending a command.")
            return False

        # Send a fresh frame right before text so the model grounds on the latest screen
        await self.send_fresh_frame()
        mode = "immediate" if immediate else "queue"
        await self._send_event(
            {
                "event_type": "input",
                "content": [{"type": "text", "text": cleaned}],
                "mode": mode,
            }
        )
        # Mirror user typed text in the rolling caption bar
        rows = self.transcript.apply_event(
            {
                "event_type": "output.transcript.stop",
                "transcript_id": f"typed-{time.monotonic_ns()}",
                "source": "user",
                "transcription_type": "final",
                "text": cleaned,
            }
        )
        if self._on_transcript is not None:
            self._on_transcript(rows)
        return True

    async def send_fresh_frame(self) -> bool:
        """Force-capture and stream the current desktop frame right away."""
        if not self.is_connected:
            return False
        b64 = await asyncio.to_thread(self._capture_frame, True)
        if not b64:
            return False
        await self._send_event(
            {
                "event_type": "input.video.append",
                "mime_type": "image/jpeg",
                "data": b64,
            }
        )
        self.frames_sent += 1
        return True

    def request_stop(self) -> None:
        self._stop_event.set()

    async def run(self) -> None:
        """Create a Live Interaction, connect over v1beta WebSocket, and run until stopped."""
        self._stop_event.clear()
        self._send_error = None
        client = self._client_factory(self.config)
        create_kwargs = build_interaction_create_kwargs(self.config)
        self._emit_status("Creating Gemini Live session…")
        interaction = await asyncio.to_thread(client.interactions.create, **create_kwargs)
        self.interaction_id = str(interaction.id)

        reconnect_attempts = 0
        max_reconnects = 3

        try:
            while not self._stop_event.is_set():
                should_reconnect = False
                self._emit_status(f"Connecting ({self.config.model})…")
                async with client.aio.interactions.connect(
                    self.interaction_id,
                    api_version="v1beta",
                ) as session:
                    self._session = session
                    connected_at = time.monotonic()
                    self._emit_status("Live — watching screen")

                    # Push an initial screen frame immediately upon connect
                    with contextlib.suppress(Exception):
                        await self.send_fresh_frame()

                    video_task = asyncio.create_task(self._video_loop())
                    audio_task = asyncio.create_task(self._audio_loop())
                    recv_task = asyncio.create_task(self._receive_loop())
                    stop_task = asyncio.create_task(self._stop_event.wait())

                    tasks = {video_task, audio_task, recv_task, stop_task}
                    try:
                        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                        for task in pending:
                            task.cancel()
                        for task in pending:
                            with contextlib.suppress(asyncio.CancelledError):
                                await task

                        if recv_task in done and not self._stop_event.is_set():
                            exc = recv_task.exception()
                            if isinstance(exc, _ReconnectSignal):
                                should_reconnect = True
                            elif exc is not None:
                                raise exc
                        if self._send_error is not None:
                            raise self._send_error
                        # Clean session completion when user explicitly stopped
                        if self._stop_event.is_set() and self._send_error is None:
                            with contextlib.suppress(Exception):
                                await session.complete()
                    finally:
                        self._session = None
                        await self._cancel_tool_tasks()

                if not should_reconnect:
                    break
                if time.monotonic() - connected_at >= 10.0:
                    reconnect_attempts = 0
                reconnect_attempts += 1
                if reconnect_attempts > max_reconnects:
                    raise RuntimeError("Exceeded maximum Gemini Live reconnection attempts.")
                self._emit_status(f"Reconnecting ({reconnect_attempts}/{max_reconnects})…")
                await asyncio.sleep(0.35)
        except Exception as exc:
            if not self._stop_event.is_set() or self._send_error is not None:
                self._emit_error(str(exc))
                raise
        finally:
            self._session = None
            await self._cancel_tool_tasks()
            self._emit_status("Disconnected")

    async def _cancel_tool_tasks(self) -> None:
        if not self._tool_tasks:
            return
        tasks = list(self._tool_tasks)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tool_tasks.clear()

    async def _video_loop(self) -> None:
        interval = 1.0 / max(0.1, min(1.0, self.config.fps))
        while not self._stop_event.is_set():
            await asyncio.sleep(interval)
            if self._stop_event.is_set():
                break
            try:
                b64 = await asyncio.to_thread(self._capture_frame, False)
                if b64:
                    await self._send_event(
                        {
                            "event_type": "input.video.append",
                            "mime_type": "image/jpeg",
                            "data": b64,
                        }
                    )
                    self.frames_sent += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._send_error = exc
                self._stop_event.set()
                return

    async def _audio_loop(self) -> None:
        """Stream mic PCM chunks, plus zero-PCM keepalive on `gemini-live-duplex-1`."""
        is_duplex = self.config.model == "gemini-live-duplex-1"
        try:
            while not self._stop_event.is_set():
                timeout = self._keepalive_interval_s if is_duplex else 0.25
                try:
                    pcm = await asyncio.wait_for(self._audio_queue.get(), timeout=timeout)
                except asyncio.TimeoutError:
                    if is_duplex and (
                        time.monotonic() - self._last_real_audio_sent_at >= self._keepalive_interval_s
                    ):
                        await self._send_event(
                            {"event_type": "input.audio.append", "data": self._silence_b64}
                        )
                        self._last_real_audio_sent_at = time.monotonic()
                    continue

                if self._mic_active:
                    await self._send_event(
                        {
                            "event_type": "input.audio.append",
                            "data": base64.b64encode(pcm).decode("ascii"),
                        }
                    )
                    self._last_real_audio_sent_at = time.monotonic()
                elif is_duplex:
                    # Keep Duplex 1 full-duplex inference alive during mute without input.audio.stop
                    await self._send_event(
                        {"event_type": "input.audio.append", "data": self._silence_b64}
                    )
                    self._last_real_audio_sent_at = time.monotonic()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._send_error = exc
            self._stop_event.set()

    async def _receive_loop(self) -> None:
        assert self._session is not None
        async for raw_event in self._session.receive():
            if self._stop_event.is_set():
                return
            event = event_to_dict(raw_event)
            etype = str(event.get("event_type", ""))

            if etype == "interaction.requires_reconnection":
                raise _ReconnectSignal()

            if etype == "interaction.status_update":
                status = str(event.get("status") or "")
                self.model_status = status
                if status == "idle":
                    if self._audio_player is not None:
                        self._audio_player.reset_turn()
                    self._emit_status("Live — ready")
                elif status == "in_progress":
                    self._emit_status("Working…")
                elif status == "requires_action":
                    self._emit_status("Executing action…")
                elif status in {"completed", "cancelled", "failed"}:
                    self._emit_status(f"Session {status}")
                    if status == "failed":
                        err = event.get("error") or {}
                        self._emit_error(str(err.get("message") or "Session failed."))
                    self._stop_event.set()
                    return
                continue

            if etype == "output.audio.append":
                data_b64 = event.get("data")
                if data_b64 and self._audio_player is not None:
                    try:
                        pcm_24k = base64.b64decode(data_b64)
                        self._audio_player.enqueue(pcm_24k)
                    except Exception:
                        pass
                continue

            if etype == "output.audio.stop":
                # Do not declare turn complete here when thinking is enabled; wait for status='idle'
                continue

            if etype == "output.interrupted":
                if self._audio_player is not None:
                    self._audio_player.flush()
                self._emit_status("Interrupted")
                continue

            if etype in {
                "output.transcript.start",
                "output.transcript.delta",
                "output.transcript.stop",
            }:
                rows = self.transcript.apply_event(event)
                if self._on_transcript is not None:
                    self._on_transcript(rows)
                continue

            if etype == "function_call":
                task = asyncio.create_task(self._handle_function_call(event))
                self._tool_tasks.add(task)
                task.add_done_callback(self._tool_tasks.discard)
                continue

            if etype == "error":
                err = event.get("error") or event
                code = err.get("code", "")
                msg = err.get("message", str(err))
                self._emit_error(f"{code}: {msg}" if code else str(msg))
                continue

            if etype in {"interaction.completed", "interaction.cancelled"}:
                self._stop_event.set()
                return

    async def _handle_function_call(self, event: dict[str, Any]) -> None:
        call_id = str(event.get("call_id") or "")
        name = str(event.get("name") or "")
        raw_args = event.get("arguments")
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                args = {}
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            args = {}

        self._emit_status(f"Action: {name}")
        result, is_error = await self.dispatcher.dispatch(name, args)
        if not self.is_connected:
            return
        try:
            await self._send_event(
                {
                    "event_type": "function_result",
                    "call_id": call_id,
                    "name": name,
                    "is_error": is_error,
                    "result": result,
                }
            )
        except Exception as exc:
            self._send_error = exc
            self._stop_event.set()


class _ReconnectSignal(Exception):
    """Internal sentinel raised when the server requests WebSocket reconnection."""
