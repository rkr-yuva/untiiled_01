"""Desktop input executor with overlay feedback, Unicode clipboard typing, and dry-run mode."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from glide.platform_win import get_active_window_info, launch_known_app
from glide.safety import HumanTakeoverDetector, normalize_key_name
from glide.screen import CoordinateMapper, MonitorBounds

try:
    import pyautogui
except ImportError:  # pragma: no cover - optional in headless environments
    pyautogui = None  # type: ignore[assignment]

try:
    import pyperclip
except ImportError:  # pragma: no cover - optional in headless environments
    pyperclip = None  # type: ignore[assignment]


OverlayEventKind = Literal[
    "cursor_move",
    "click_ripple",
    "highlight",
    "clear_highlights",
    "toast",
]


@dataclass(frozen=True)
class OverlayEvent:
    kind: OverlayEventKind
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    label: str = ""
    color: str = "#00D4FF"
    shape: str = "box"
    duration_ms: int = 4000
    button: str = "left"
    extra: dict[str, Any] = field(default_factory=dict)


OverlayCallback = Callable[[OverlayEvent], None]


def _clamp_norm(value: Any) -> float:
    return max(0.0, min(1000.0, float(value)))


def _prepare_pyautogui() -> None:
    if pyautogui is None:
        raise RuntimeError(
            "`pyautogui` is required for real mouse/keyboard control. "
            "Install with `pip install pyautogui`."
        )
    # Keep corner failsafe off because legitimate Start-menu clicks live at (0, 0);
    # safety is enforced by Double-Esc abort + HumanTakeoverDetector instead.
    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.02


class ActionExecutor:
    """Executes GUI actions on Windows (or logs/overlays them in dry-run mode)."""

    def __init__(
        self,
        monitor: MonitorBounds,
        *,
        move_duration: float = 0.18,
        use_clipboard_for_typing: bool = True,
        dry_run: bool = False,
        on_overlay: OverlayCallback | None = None,
        takeover: HumanTakeoverDetector | None = None,
    ) -> None:
        self.mapper = CoordinateMapper(monitor)
        self.move_duration = move_duration
        self.use_clipboard_for_typing = use_clipboard_for_typing
        self.dry_run = dry_run
        self._on_overlay = on_overlay
        self.takeover = takeover
        self.executed_actions: list[tuple[str, dict[str, Any]]] = []

    def update_monitor(self, monitor: MonitorBounds) -> None:
        self.mapper = CoordinateMapper(monitor)

    def _emit_overlay(self, event: OverlayEvent) -> None:
        if self._on_overlay is not None:
            try:
                self._on_overlay(event)
            except Exception:
                pass

    def _local_xy(self, px: int, py: int) -> tuple[int, int]:
        return px - self.mapper.monitor.left, py - self.mapper.monitor.top

    def get_cursor_position(self) -> tuple[int, int]:
        if pyautogui is None or self.dry_run:
            return (self.mapper.monitor.left, self.mapper.monitor.top)
        pos = pyautogui.position()
        return int(pos.x), int(pos.y)

    def _wrap_agent_motion(self, fn: Callable[[], None]) -> None:
        if self.takeover is not None:
            self.takeover.begin_agent_action()
        try:
            fn()
        finally:
            if self.takeover is not None:
                self.takeover.end_agent_action(self.get_cursor_position())

    def move_mouse(self, x: float, y: float) -> dict[str, Any]:
        px, py = self.mapper.norm_to_pixels(x, y)
        lx, ly = self._local_xy(px, py)
        self._emit_overlay(OverlayEvent(kind="cursor_move", x=lx, y=ly))
        self.executed_actions.append(("move_mouse", {"x": px, "y": py}))

        if self.dry_run:
            return {"ok": True, "dry_run": True, "x": px, "y": py}

        _prepare_pyautogui()
        self._wrap_agent_motion(lambda: pyautogui.moveTo(px, py, duration=self.move_duration))
        return {"ok": True, "x": px, "y": py}

    def click(
        self,
        x: float,
        y: float,
        button: Literal["left", "right", "middle"] = "left",
        clicks: int = 1,
    ) -> dict[str, Any]:
        px, py = self.mapper.norm_to_pixels(x, y)
        lx, ly = self._local_xy(px, py)
        color_map = {"left": "#00D4FF", "right": "#FFB020", "middle": "#B27DFF"}
        ripple_color = "#B27DFF" if clicks >= 2 else color_map.get(button, "#00D4FF")

        self._emit_overlay(OverlayEvent(kind="cursor_move", x=lx, y=ly))
        self._emit_overlay(
            OverlayEvent(
                kind="click_ripple",
                x=lx,
                y=ly,
                button=button,
                color=ripple_color,
                extra={"clicks": clicks},
            )
        )
        self.executed_actions.append(
            ("click", {"x": px, "y": py, "button": button, "clicks": clicks})
        )

        if self.dry_run:
            return {"ok": True, "dry_run": True, "x": px, "y": py, "button": button, "clicks": clicks}

        _prepare_pyautogui()

        def _do() -> None:
            pyautogui.moveTo(px, py, duration=self.move_duration)
            pyautogui.click(x=px, y=py, button=button, clicks=clicks, interval=0.06)

        self._wrap_agent_motion(_do)
        return {"ok": True, "x": px, "y": py, "button": button, "clicks": clicks}

    def drag(
        self,
        start_x: float,
        start_y: float,
        end_x: float,
        end_y: float,
        button: Literal["left", "right", "middle"] = "left",
        duration: float | None = None,
    ) -> dict[str, Any]:
        sx, sy = self.mapper.norm_to_pixels(start_x, start_y)
        ex, ey = self.mapper.norm_to_pixels(end_x, end_y)
        lsx, lsy = self._local_xy(sx, sy)
        lex, ley = self._local_xy(ex, ey)
        drag_dur = max(0.15, self.move_duration * 2 if duration is None else float(duration))

        self._emit_overlay(OverlayEvent(kind="cursor_move", x=lsx, y=lsy))
        self._emit_overlay(
            OverlayEvent(
                kind="highlight",
                x=min(lsx, lex),
                y=min(lsy, ley),
                width=max(8, abs(lex - lsx)),
                height=max(8, abs(ley - lsy)),
                shape="arrow",
                color="#00D4FF",
                duration_ms=1400,
                extra={"sx": lsx, "sy": lsy, "ex": lex, "ey": ley},
            )
        )
        self.executed_actions.append(
            ("drag", {"sx": sx, "sy": sy, "ex": ex, "ey": ey, "button": button})
        )

        if self.dry_run:
            return {"ok": True, "dry_run": True, "from": [sx, sy], "to": [ex, ey]}

        _prepare_pyautogui()

        def _do() -> None:
            pyautogui.moveTo(sx, sy, duration=self.move_duration)
            pyautogui.dragTo(ex, ey, duration=drag_dur, button=button)

        self._wrap_agent_motion(_do)
        return {"ok": True, "from": [sx, sy], "to": [ex, ey]}

    def scroll(
        self,
        amount: int,
        x: float | None = None,
        y: float | None = None,
        direction: Literal["vertical", "horizontal"] = "vertical",
    ) -> dict[str, Any]:
        px = py = None
        if x is not None and y is not None:
            px, py = self.mapper.norm_to_pixels(x, y)
            lx, ly = self._local_xy(px, py)
            self._emit_overlay(OverlayEvent(kind="cursor_move", x=lx, y=ly))

        self.executed_actions.append(
            ("scroll", {"amount": int(amount), "x": px, "y": py, "direction": direction})
        )
        if self.dry_run:
            return {"ok": True, "dry_run": True, "amount": int(amount), "direction": direction}

        _prepare_pyautogui()

        def _do() -> None:
            if px is not None and py is not None:
                pyautogui.moveTo(px, py, duration=min(self.move_duration, 0.12))
            if direction == "horizontal":
                pyautogui.hscroll(int(amount))
            else:
                pyautogui.scroll(int(amount))

        self._wrap_agent_motion(_do)
        return {"ok": True, "amount": int(amount), "direction": direction}

    def type_text(
        self,
        text: str,
        press_enter: bool = False,
        use_clipboard: bool | None = None,
    ) -> dict[str, Any]:
        should_paste = (
            self.use_clipboard_for_typing if use_clipboard is None else bool(use_clipboard)
        )
        needs_unicode = not text.isascii() or "\n" in text or len(text) > 24
        use_clip = should_paste and needs_unicode and pyperclip is not None

        self.executed_actions.append(
            ("type_text", {"length": len(text), "press_enter": press_enter, "clipboard": use_clip})
        )
        if self.dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "length": len(text),
                "press_enter": press_enter,
                "method": "clipboard" if use_clip else "keystrokes",
            }

        _prepare_pyautogui()

        if use_clip:
            previous: str | None = None
            try:
                previous = pyperclip.paste()
            except Exception:
                previous = None
            try:
                pyperclip.copy(text)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.06)
            finally:
                if previous is not None:
                    try:
                        time.sleep(0.05)
                        pyperclip.copy(previous)
                    except Exception:
                        pass
        else:
            pyautogui.write(text, interval=0.012)

        if press_enter:
            pyautogui.press("enter")

        return {
            "ok": True,
            "length": len(text),
            "press_enter": press_enter,
            "method": "clipboard" if use_clip else "keystrokes",
        }

    def press_key(self, key: str, presses: int = 1) -> dict[str, Any]:
        norm = normalize_key_name(key)
        count = max(1, min(10, int(presses)))
        self.executed_actions.append(("press_key", {"key": norm, "presses": count}))
        if self.dry_run:
            return {"ok": True, "dry_run": True, "key": norm, "presses": count}

        _prepare_pyautogui()
        pyautogui.press(norm, presses=count, interval=0.04)
        return {"ok": True, "key": norm, "presses": count}

    def hotkey(self, keys: list[str]) -> dict[str, Any]:
        norm_keys = [normalize_key_name(k) for k in keys if str(k).strip()]
        if not norm_keys:
            return {"ok": False, "error": "hotkey requires at least one key"}
        self.executed_actions.append(("hotkey", {"keys": norm_keys}))
        if self.dry_run:
            return {"ok": True, "dry_run": True, "keys": norm_keys}

        _prepare_pyautogui()
        pyautogui.hotkey(*norm_keys)
        return {"ok": True, "keys": norm_keys}

    def wait(self, seconds: float) -> dict[str, Any]:
        clamped = max(0.05, min(10.0, float(seconds)))
        self.executed_actions.append(("wait", {"seconds": clamped}))
        if not self.dry_run:
            time.sleep(clamped)
        return {"ok": True, "waited_seconds": clamped}

    def get_active_window(self) -> dict[str, Any]:
        info = get_active_window_info()
        return {"ok": True, "title": info.title, "hwnd": info.hwnd, "platform": info.platform}

    def launch_app(self, app_name: str) -> dict[str, Any]:
        self.executed_actions.append(("launch_app", {"app_name": app_name}))
        return launch_known_app(app_name, dry_run=self.dry_run)

    def highlight_region(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        label: str = "",
        shape: Literal["box", "circle", "arrow"] = "box",
        color: str = "#00D4FF",
        duration_ms: int = 4500,
    ) -> dict[str, Any]:
        lx, ly, w, h = self.mapper.norm_rect_to_local_pixels(
            _clamp_norm(x1), _clamp_norm(y1), _clamp_norm(x2), _clamp_norm(y2)
        )
        sx, sy = self.mapper.norm_to_pixels(_clamp_norm(x1), _clamp_norm(y1))
        ex, ey = self.mapper.norm_to_pixels(_clamp_norm(x2), _clamp_norm(y2))
        lsx, lsy = self._local_xy(sx, sy)
        lex, ley = self._local_xy(ex, ey)
        self._emit_overlay(
            OverlayEvent(
                kind="highlight",
                x=lx,
                y=ly,
                width=w,
                height=h,
                label=label,
                color=color,
                shape=shape,
                duration_ms=max(500, min(30_000, int(duration_ms))),
                extra={"sx": lsx, "sy": lsy, "ex": lex, "ey": ley},
            )
        )
        self.executed_actions.append(
            ("highlight_region", {"x": lx, "y": ly, "w": w, "h": h, "label": label, "shape": shape})
        )
        return {"ok": True, "shape": shape, "label": label}

    def clear_overlays(self) -> dict[str, Any]:
        self._emit_overlay(OverlayEvent(kind="clear_highlights"))
        self.executed_actions.append(("clear_overlays", {}))
        return {"ok": True}

    def show_message(self, text: str, duration_ms: int = 4000) -> dict[str, Any]:
        self._emit_overlay(
            OverlayEvent(
                kind="toast",
                label=str(text)[:240],
                duration_ms=max(1000, min(20_000, int(duration_ms))),
            )
        )
        self.executed_actions.append(("show_message", {"text": str(text)[:240]}))
        return {"ok": True}
