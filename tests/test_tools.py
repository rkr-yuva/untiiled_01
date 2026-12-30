"""Tests for Gemini Live tool declarations and safety-gated ToolDispatcher."""

from __future__ import annotations

import asyncio

from glide.actions import ActionExecutor
from glide.safety import PendingConfirmation
from glide.screen import MonitorBounds
from glide.tools import ToolDispatcher, build_tool_declarations


def test_tool_declarations_schema_shape() -> None:
    decls = build_tool_declarations()
    names = {d["name"] for d in decls}
    assert {"click", "double_click", "right_click", "drag", "scroll", "type_text", "hotkey", "highlight_region"}.issubset(names)
    for d in decls:
        assert d["type"] == "function"
        assert isinstance(d["name"], str) and d["name"]
        assert isinstance(d["description"], str) and d["description"]
        assert d["parameters"]["type"] == "object"


def test_dispatcher_gates_blocked_confirmed_and_paused_actions() -> None:
    async def _run() -> None:
        fresh_calls = 0
        paused = False
        pending: list[PendingConfirmation] = []

        async def _fresh() -> bool:
            nonlocal fresh_calls
            fresh_calls += 1
            return True

        exe = ActionExecutor(MonitorBounds(left=0, top=0, width=1001, height=1001), dry_run=True)
        disp = ToolDispatcher(
            exe,
            safety_mode="balanced",
            on_confirmation_needed=pending.append,
            on_request_fresh_frame=_fresh,
            is_paused=lambda: paused,
        )

        # Blocked shortcut
        res, is_err = await disp.dispatch("hotkey", {"keys": ["ctrl", "alt", "del"]})
        assert is_err is True
        assert "Blocked" in res["error"]

        # Normal click succeeds and triggers fresh frame
        res, is_err = await disp.dispatch("click", {"x": 500, "y": 500})
        assert is_err is False
        assert res["ok"] is True
        assert fresh_calls == 1

        # Risky hotkey waits for approval -> approve it
        task = asyncio.create_task(disp.dispatch("hotkey", {"keys": ["alt", "f4"]}))
        await asyncio.sleep(0.05)
        assert len(pending) == 1
        disp.broker.resolve(pending[0].request_id, True)
        res, is_err = await task
        assert is_err is False
        assert res["ok"] is True

        # Risky hotkey denied
        task2 = asyncio.create_task(disp.dispatch("hotkey", {"keys": ["win", "r"]}))
        await asyncio.sleep(0.05)
        disp.broker.resolve(pending[1].request_id, False)
        res2, is_err2 = await task2
        assert is_err2 is True
        assert "denied" in res2["error"].lower()

        # Paused blocks mutating actions but allows overlay helpers
        paused = True
        res_p, err_p = await disp.dispatch("click", {"x": 100, "y": 100})
        assert err_p is True
        assert "Paused" in res_p["error"]
        res_hl, err_hl = await disp.dispatch(
            "highlight_region", {"x1": 10, "y1": 10, "x2": 100, "y2": 100, "label": "Look"}
        )
        assert err_hl is False
        assert res_hl["ok"] is True

    asyncio.run(_run())
