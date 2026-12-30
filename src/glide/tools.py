"""Gemini Live Interactions API tool declarations and safety-gated dispatcher."""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from glide.actions import ActionExecutor
from glide.config import SafetyMode
from glide.safety import (
    ConfirmationBroker,
    PendingConfirmation,
    PrivacyAuditLog,
    evaluate_action_safety,
)

# Normalized coordinate explanation baked into system prompt and tool descriptions
_COORD_NOTE = (
    "Coordinates use normalized integers 0..1000 across the active monitor "
    "(0,0 is top-left; 1000,1000 is bottom-right)."
)


def build_tool_declarations() -> list[dict[str, Any]]:
    """Return Live Interactions API `tools` declarations (type='function')."""
    return [
        {
            "type": "function",
            "name": "click",
            "description": f"Move the mouse to (x, y) and click. {_COORD_NOTE}",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number", "description": "Horizontal coordinate (0..1000)."},
                    "y": {"type": "number", "description": "Vertical coordinate (0..1000)."},
                    "button": {
                        "type": "string",
                        "enum": ["left", "right", "middle"],
                        "description": "Mouse button (default left).",
                    },
                },
                "required": ["x", "y"],
            },
        },
        {
            "type": "function",
            "name": "double_click",
            "description": f"Double-click at (x, y) to open files, icons, or select words. {_COORD_NOTE}",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number", "description": "Horizontal coordinate (0..1000)."},
                    "y": {"type": "number", "description": "Vertical coordinate (0..1000)."},
                },
                "required": ["x", "y"],
            },
        },
        {
            "type": "function",
            "name": "right_click",
            "description": f"Open the context menu at (x, y). {_COORD_NOTE}",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number", "description": "Horizontal coordinate (0..1000)."},
                    "y": {"type": "number", "description": "Vertical coordinate (0..1000)."},
                },
                "required": ["x", "y"],
            },
        },
        {
            "type": "function",
            "name": "move_mouse",
            "description": f"Hover or move the cursor to (x, y) without clicking. {_COORD_NOTE}",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                },
                "required": ["x", "y"],
            },
        },
        {
            "type": "function",
            "name": "drag",
            "description": f"Click and drag from (start_x, start_y) to (end_x, end_y). {_COORD_NOTE}",
            "parameters": {
                "type": "object",
                "properties": {
                    "start_x": {"type": "number"},
                    "start_y": {"type": "number"},
                    "end_x": {"type": "number"},
                    "end_y": {"type": "number"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                },
                "required": ["start_x", "start_y", "end_x", "end_y"],
            },
        },
        {
            "type": "function",
            "name": "scroll",
            "description": (
                "Scroll vertically or horizontally. Positive amount scrolls up/right; "
                f"negative amount scrolls down/left (e.g. -500). {_COORD_NOTE}"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "amount": {"type": "integer", "description": "Scroll wheel ticks (e.g. -400 or 400)."},
                    "x": {"type": "number", "description": "Optional cursor x before scrolling."},
                    "y": {"type": "number", "description": "Optional cursor y before scrolling."},
                    "direction": {"type": "string", "enum": ["vertical", "horizontal"]},
                },
                "required": ["amount"],
            },
        },
        {
            "type": "function",
            "name": "type_text",
            "description": (
                "Type text into the currently focused field or window. Supports Unicode "
                "via clipboard paste on Windows. Set press_enter=true to submit."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Exact text to type."},
                    "press_enter": {"type": "boolean", "description": "Press Enter after typing."},
                },
                "required": ["text"],
            },
        },
        {
            "type": "function",
            "name": "press_key",
            "description": (
                "Press a single keyboard key such as enter, tab, esc, backspace, delete, "
                "space, up, down, left, right, home, end, pageup, pagedown, f1..f12."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "presses": {"type": "integer", "description": "Repeat count (1..10)."},
                },
                "required": ["key"],
            },
        },
        {
            "type": "function",
            "name": "hotkey",
            "description": (
                "Press a keyboard shortcut chord, e.g. ['ctrl', 'c'], ['ctrl', 'l'], "
                "['alt', 'tab'], ['win', 's'], ['ctrl', 'shift', 'n']."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keys": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Ordered modifier and key names.",
                    },
                },
                "required": ["keys"],
            },
        },
        {
            "type": "function",
            "name": "launch_app",
            "description": (
                "Launch a known Windows application safely (e.g. notepad, calc, explorer, "
                "settings, edge, chrome, vscode, paint, taskmgr, cmd, powershell, terminal)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {"type": "string"},
                },
                "required": ["app_name"],
            },
        },
        {
            "type": "function",
            "name": "wait",
            "description": "Pause briefly (0.1..10 seconds) for an app or webpage to finish loading.",
            "parameters": {
                "type": "object",
                "properties": {
                    "seconds": {"type": "number"},
                },
                "required": ["seconds"],
            },
        },
        {
            "type": "function",
            "name": "get_active_window",
            "description": "Return the title of the currently focused foreground window.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "take_fresh_screenshot",
            "description": "Request an immediate fresh screen frame right now to inspect UI changes.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "highlight_region",
            "description": (
                "Draw a temporary transparent overlay annotation on the user's screen "
                "(box, circle, or arrow with optional label) to explain or show where "
                f"something is without blocking clicks. {_COORD_NOTE}"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "x1": {"type": "number"},
                    "y1": {"type": "number"},
                    "x2": {"type": "number"},
                    "y2": {"type": "number"},
                    "label": {"type": "string"},
                    "shape": {"type": "string", "enum": ["box", "circle", "arrow"]},
                    "color": {"type": "string", "description": "Hex color like #00D4FF or #FFB020."},
                    "duration_ms": {"type": "integer", "description": "Display duration in milliseconds."},
                },
                "required": ["x1", "y1", "x2", "y2"],
            },
        },
        {
            "type": "function",
            "name": "clear_overlays",
            "description": "Clear all active screen annotation highlights.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "show_message",
            "description": "Display a brief on-screen toast message in the overlay HUD.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "duration_ms": {"type": "integer"},
                },
                "required": ["text"],
            },
        },
    ]


ConfirmCallback = Callable[[PendingConfirmation], None]
FreshFrameCallback = Callable[[], Awaitable[bool]]


class ToolDispatcher:
    """Executes tool calls from Gemini Live with safety policy and pause/abort gating."""

    def __init__(
        self,
        executor: ActionExecutor,
        *,
        safety_mode: SafetyMode = "balanced",
        confirmation_broker: ConfirmationBroker | None = None,
        confirmation_timeout: float = 45.0,
        audit_log: PrivacyAuditLog | None = None,
        on_confirmation_needed: ConfirmCallback | None = None,
        on_confirmation_cleared: Callable[[str], None] | None = None,
        on_request_fresh_frame: FreshFrameCallback | None = None,
        is_paused: Callable[[], bool] | None = None,
    ) -> None:
        self.executor = executor
        self.safety_mode = safety_mode
        self.broker = confirmation_broker or ConfirmationBroker()
        self.confirmation_timeout = confirmation_timeout
        self.audit = audit_log or PrivacyAuditLog()
        self._on_confirm_needed = on_confirmation_needed
        self._on_confirm_cleared = on_confirmation_cleared
        self._on_fresh_frame = on_request_fresh_frame
        self._is_paused = is_paused

    async def dispatch(self, name: str, args: dict[str, Any] | None) -> tuple[dict[str, Any], bool]:
        """Run a tool call. Returns `(result_dict, is_error)`."""
        payload = dict(args or {})

        # Never execute mutating actions while paused (e.g., user grabbed the mouse)
        read_only = name in {"get_active_window", "clear_overlays", "show_message", "highlight_region"}
        if self._is_paused and self._is_paused() and not read_only:
            msg = "Paused by user. Wait for resume before taking further desktop actions."
            self.audit.record(name, "block", f"paused: {name}", ok=False)
            return {"ok": False, "error": msg}, True

        decision = evaluate_action_safety(name, payload, mode=self.safety_mode)
        if decision.level == "block":
            self.audit.record(name, "block", decision.summary, ok=False)
            return {"ok": False, "error": decision.reason}, True

        if decision.level == "confirm":
            req, fut = self.broker.create_request(name, decision.summary, decision.reason)
            if self._on_confirm_needed is not None:
                self._on_confirm_needed(req)
            try:
                approved = await asyncio.wait_for(fut, timeout=self.confirmation_timeout)
            except asyncio.TimeoutError:
                self.broker.resolve(req.request_id, False)
                approved = False
            finally:
                if self._on_confirm_cleared is not None:
                    self._on_confirm_cleared(req.request_id)

            if not approved:
                self.audit.record(name, "confirm", f"denied: {decision.summary}", ok=False)
                return {
                    "ok": False,
                    "error": f"User denied or timed out confirming action: {decision.summary}",
                }, True

        try:
            result = await self._execute(name, payload)
            ok = bool(result.get("ok", True))
            self.audit.record(name, decision.level, decision.summary, ok=ok)
            # Trigger a fresh frame after UI-mutating actions so the model sees results faster
            if ok and self._on_fresh_frame is not None and name in {
                "click",
                "double_click",
                "right_click",
                "drag",
                "scroll",
                "type_text",
                "press_key",
                "hotkey",
                "launch_app",
            }:
                await asyncio.sleep(0.18)
                await self._on_fresh_frame()
            return result, not ok
        except Exception as exc:
            self.audit.record(name, decision.level, f"error: {decision.summary}", ok=False)
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}, True

    async def _execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "take_fresh_screenshot":
            if self._on_fresh_frame is None:
                return {"ok": False, "error": "Screen streaming callback unavailable."}
            sent = await self._on_fresh_frame()
            return {"ok": True, "frame_sent": sent}

        # Run blocking GUI calls in a worker thread so asyncio audio/video loops stay responsive
        def _run_sync() -> dict[str, Any]:
            if name == "click":
                return self.executor.click(
                    args["x"],
                    args["y"],
                    button=args.get("button", "left"),
                    clicks=1,
                )
            if name == "double_click":
                return self.executor.click(args["x"], args["y"], button="left", clicks=2)
            if name == "right_click":
                return self.executor.click(args["x"], args["y"], button="right", clicks=1)
            if name == "move_mouse":
                return self.executor.move_mouse(args["x"], args["y"])
            if name == "drag":
                return self.executor.drag(
                    args["start_x"],
                    args["start_y"],
                    args["end_x"],
                    args["end_y"],
                    button=args.get("button", "left"),
                )
            if name == "scroll":
                return self.executor.scroll(
                    int(args["amount"]),
                    x=args.get("x"),
                    y=args.get("y"),
                    direction=args.get("direction", "vertical"),
                )
            if name == "type_text":
                return self.executor.type_text(
                    str(args["text"]),
                    press_enter=bool(args.get("press_enter", False)),
                )
            if name == "press_key":
                return self.executor.press_key(str(args["key"]), presses=int(args.get("presses", 1)))
            if name == "hotkey":
                return self.executor.hotkey(list(args.get("keys") or []))
            if name == "launch_app":
                return self.executor.launch_app(str(args["app_name"]))
            if name == "wait":
                return self.executor.wait(float(args["seconds"]))
            if name == "get_active_window":
                return self.executor.get_active_window()
            if name == "highlight_region":
                return self.executor.highlight_region(
                    args["x1"],
                    args["y1"],
                    args["x2"],
                    args["y2"],
                    label=str(args.get("label", "")),
                    shape=args.get("shape", "box"),
                    color=str(args.get("color", "#00D4FF")),
                    duration_ms=int(args.get("duration_ms", 4500)),
                )
            if name == "clear_overlays":
                return self.executor.clear_overlays()
            if name == "show_message":
                return self.executor.show_message(
                    str(args["text"]),
                    duration_ms=int(args.get("duration_ms", 4000)),
                )
            return {"ok": False, "error": f"Unsupported tool: {name}"}

        return await asyncio.to_thread(_run_sync)
