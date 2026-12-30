"""Tests for GlideLiveClient (Live Interactions v1beta wire protocol, Duplex keepalive, reconnect)."""

from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace
from typing import Any

from glide.actions import ActionExecutor
from glide.audio import AudioOutputPlayer, is_leading_tiny_zero_pcm
from glide.config import GlideConfig
from glide.live_client import (
    GlideLiveClient,
    RollingTranscript,
    build_interaction_create_kwargs,
)
from glide.screen import MonitorBounds
from glide.tools import ToolDispatcher


class _FakeSession:
    def __init__(self, script: list[dict[str, Any]], fail_send_after: int | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.completed = False
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        for item in script:
            self._queue.put_nowait(item)
        self._fail_send_after = fail_send_after

    def push_server_event(self, event: dict[str, Any] | None) -> None:
        self._queue.put_nowait(event)

    async def send(self, event: dict[str, Any]) -> None:
        if self._fail_send_after is not None and len(self.sent) >= self._fail_send_after:
            raise RuntimeError("simulated websocket send error")
        self.sent.append(event)

    async def receive(self):
        while True:
            item = await self._queue.get()
            if item is None:
                return
            yield item

    async def complete(self) -> None:
        self.completed = True


class _FakeClient:
    def __init__(self, sessions: list[_FakeSession]) -> None:
        self.created_kwargs: dict[str, Any] | None = None
        self.connect_calls: list[tuple[str, str]] = []
        self._sessions = list(sessions)
        self.interactions = SimpleNamespace(create=self._create)
        self.aio = SimpleNamespace(interactions=SimpleNamespace(connect=self._connect))

    def _create(self, **kwargs):
        self.created_kwargs = kwargs
        return SimpleNamespace(id="inter_test_123")

    def _connect(self, interaction_id: str, api_version: str):
        self.connect_calls.append((interaction_id, api_version))
        session = self._sessions.pop(0)

        class _Ctx:
            async def __aenter__(self_inner):
                return session

            async def __aexit__(self_inner, exc_type, exc, tb):
                return False

        return _Ctx()


def test_create_kwargs_pin_v1beta_store_false_and_array_speech_config() -> None:
    cfg = GlideConfig(api_key="k", model="gemini-live-1", thinking_level="low", voice="Fola")
    kwargs = build_interaction_create_kwargs(cfg)
    assert kwargs["api_version"] == "v1beta"
    assert kwargs["store"] is False
    assert kwargs["generation_config"]["thinking_level"] == "low"
    assert kwargs["generation_config"]["speech_config"] == [{"voice": "Fola", "language": "en-US"}]
    assert len(kwargs["tools"]) > 5


def test_leading_tiny_zero_pcm_filter() -> None:
    assert is_leading_tiny_zero_pcm(b"") is True
    assert is_leading_tiny_zero_pcm(b"\x00\x00") is True
    assert is_leading_tiny_zero_pcm(b"\x00\x00\x00\x00") is True
    assert is_leading_tiny_zero_pcm(b"\x00\x01") is False
    assert is_leading_tiny_zero_pcm(b"\x00" * 6) is False

    player = AudioOutputPlayer(enabled=True)
    assert player.enqueue(b"\x00\x00\x00\x00") is False
    assert player.stats["dropped_leading_zero"] == 1
    assert player.enqueue(b"\x01\x00\x02\x00") is True
    assert player.stats["enqueued_chunks"] == 1
    player.flush()
    assert player.stats["flushes"] == 1


def test_rolling_transcript_keeps_max_three_rows() -> None:
    rt = RollingTranscript(max_rows=3)
    rt.apply_event({"event_type": "output.transcript.start", "transcript_id": "1", "source": "user", "text": "Hi"})
    rt.apply_event({"event_type": "output.transcript.start", "transcript_id": "2", "source": "model", "text": "Hey"})
    rt.apply_event({"event_type": "output.transcript.delta", "transcript_id": "2", "source": "model", "text": " there"})
    rt.apply_event({"event_type": "output.transcript.stop", "transcript_id": "3", "source": "user", "text": "Open calc"})
    rt.apply_event({"event_type": "output.transcript.stop", "transcript_id": "4", "source": "model", "text": "Opening"})
    rows = rt.snapshot()
    assert len(rows) == 3
    assert [(r.source, r.text) for r in rows] == [
        ("model", "Hey there"),
        ("user", "Open calc"),
        ("model", "Opening"),
    ]


def test_live_1_barge_in_tool_call_and_interrupted_flush() -> None:
    async def _run() -> None:
        cfg = GlideConfig(api_key="k", model="gemini-live-1", fps=1.0)
        session = _FakeSession(
            [
                {
                    "event_type": "function_call",
                    "call_id": "call_1",
                    "name": "click",
                    "arguments": {"x": 500, "y": 500},
                },
                {
                    "event_type": "output.audio.append",
                    "data": base64.b64encode(b"\x00\x00\x00\x00").decode("ascii"),
                },
                {
                    "event_type": "output.audio.append",
                    "data": base64.b64encode(b"\x05\x00\x06\x00").decode("ascii"),
                },
                {"event_type": "output.interrupted"},
            ]
        )
        fake_client = _FakeClient([session])
        exe = ActionExecutor(MonitorBounds(left=0, top=0, width=1001, height=1001), dry_run=True)
        player = AudioOutputPlayer(enabled=True)
        statuses: list[str] = []
        client_holder: list[GlideLiveClient] = []

        disp = ToolDispatcher(exe, safety_mode="balanced")
        live = GlideLiveClient(
            cfg,
            disp,
            capture_frame=lambda force: base64.b64encode(b"\xff\xd8fakejpeg").decode("ascii"),
            audio_player=player,
            on_status=statuses.append,
            client_factory=lambda _c: fake_client,
        )
        client_holder.append(live)

        run_task = asyncio.create_task(live.run())
        await asyncio.sleep(0.35)

        assert await live.send_text("Stop and open Notepad", immediate=True) is True
        await asyncio.sleep(0.1)
        live.request_stop()
        await run_task

        assert fake_client.connect_calls == [("inter_test_123", "v1beta")]
        assert session.completed is True
        assert player.stats["dropped_leading_zero"] == 1
        assert player.stats["flushes"] >= 1

        event_types = [e["event_type"] for e in session.sent]
        assert "input.video.append" in event_types
        assert "function_result" in event_types
        assert "input" in event_types

        fn_res = next(e for e in session.sent if e["event_type"] == "function_result")
        assert fn_res["call_id"] == "call_1"
        assert fn_res["name"] == "click"
        assert fn_res["is_error"] is False

        text_ev = next(e for e in session.sent if e["event_type"] == "input")
        assert text_ev["mode"] == "immediate"
        assert text_ev["content"] == [{"type": "text", "text": "Stop and open Notepad"}]

    asyncio.run(_run())


def test_duplex_1_zero_pcm_keepalive_and_reconnect_and_send_error() -> None:
    async def _run() -> None:
        # Part 1: reconnection + zero-PCM keepalive + rejects discrete text input
        cfg = GlideConfig(api_key="k", model="gemini-live-duplex-1", thinking_level="low")
        s1 = _FakeSession([{"event_type": "interaction.requires_reconnection"}])
        s2 = _FakeSession([])
        fake_client = _FakeClient([s1, s2])
        errors: list[str] = []

        live = GlideLiveClient(
            cfg,
            ToolDispatcher(ActionExecutor(MonitorBounds(0, 0, 1000, 1000), dry_run=True)),
            capture_frame=lambda force: base64.b64encode(b"\xff\xd8frame").decode("ascii"),
            on_error=errors.append,
            client_factory=lambda _c: fake_client,
            keepalive_interval_s=0.1,
        )
        task = asyncio.create_task(live.run())
        deadline = asyncio.get_running_loop().time() + 1.5
        while asyncio.get_running_loop().time() < deadline:
            if len(fake_client.connect_calls) == 2 and any(
                e["event_type"] == "input.audio.append" for e in s2.sent
            ):
                break
            await asyncio.sleep(0.05)

        assert await live.send_text("hello") is False
        assert any("duplex" in e.lower() for e in errors)
        live.request_stop()
        await task

        assert len(fake_client.connect_calls) == 2
        assert fake_client.connect_calls[0][0] == fake_client.connect_calls[1][0]
        assert any(e["event_type"] == "input.audio.append" for e in s2.sent)

        # Part 2: send_error stops keepalive loop and skips session.complete()
        s_err = _FakeSession([], fail_send_after=0)
        fake_err_client = _FakeClient([s_err])
        live_err = GlideLiveClient(
            cfg,
            ToolDispatcher(ActionExecutor(MonitorBounds(0, 0, 1000, 1000), dry_run=True)),
            capture_frame=lambda force: base64.b64encode(b"\xff\xd8frame").decode("ascii"),
            client_factory=lambda _c: fake_err_client,
            keepalive_interval_s=0.1,
        )
        try:
            await live_err.run()
            raised = False
        except RuntimeError as exc:
            raised = "simulated websocket send error" in str(exc)
        assert raised is True
        assert s_err.completed is False

    asyncio.run(_run())
