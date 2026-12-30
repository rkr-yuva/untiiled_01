"""Safety guardrails, kill switch, human takeover detection, and action risk policy."""

from __future__ import annotations

import asyncio
import math
import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

from glide.config import SafetyMode
from glide.platform_win import is_shell_app

RiskLevel = Literal["allow", "confirm", "block"]

# Hotkeys that are always blocked because they can lock out or destabilize Windows
BLOCKED_HOTKEYS: frozenset[tuple[str, ...]] = frozenset(
    {
        ("ctrl", "alt", "delete"),
        ("ctrl", "alt", "del"),
        ("win", "l"),
    }
)

# Hotkeys that pause for user confirmation in balanced & strict modes
RISKY_HOTKEYS: frozenset[tuple[str, ...]] = frozenset(
    {
        ("alt", "f4"),
        ("shift", "delete"),
        ("shift", "del"),
        ("ctrl", "shift", "delete"),
        ("win", "r"),
        ("win", "x"),
        ("ctrl", "w"),
        ("ctrl", "q"),
        ("ctrl", "shift", "esc"),
    }
)

# Destructive command patterns detected when typing text
DANGEROUS_TEXT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\brm\s+-[a-z]*r[a-z]*f\b", re.IGNORECASE),
    re.compile(r"\bdel\s+/[sqf]", re.IGNORECASE),
    re.compile(r"\brmdir\s+/[sq]", re.IGNORECASE),
    re.compile(r"\bremove-item\b.*-recurse", re.IGNORECASE),
    re.compile(r"\bformat\s+[a-z]:", re.IGNORECASE),
    re.compile(r"\bdiskpart\b", re.IGNORECASE),
    re.compile(r"\breg\s+(delete|add)\b", re.IGNORECASE),
    re.compile(r"\bshutdown\b\s+(/s|/r|-s|-r|/p)", re.IGNORECASE),
    re.compile(r"\bbcdedit\b", re.IGNORECASE),
    re.compile(r"\bcipher\s+/w", re.IGNORECASE),
    re.compile(r"powershell.*-enc(odedcommand)?\b", re.IGNORECASE),
)

KEY_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "ctl": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "ctrl",
    "return": "enter",
    "escape": "esc",
    "del": "delete",
    "meta": "win",
    "super": "win",
    "cmd": "win",
    "command": "win",
    "windows": "win",
    "winleft": "win",
    "option": "alt",
    "lalt": "alt",
    "ralt": "alt",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "spacebar": "space",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
}


def normalize_key_name(key: str) -> str:
    cleaned = key.strip().lower().replace(" ", "").replace("-", "_")
    return KEY_ALIASES.get(cleaned, cleaned)


def canonical_hotkey(keys: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    norm = [normalize_key_name(k) for k in keys if str(k).strip()]
    modifiers = [k for k in norm if k in {"ctrl", "alt", "shift", "win"}]
    others = [k for k in norm if k not in {"ctrl", "alt", "shift", "win"}]
    # Preserve deterministic modifier order for risk matching
    mod_order = {"ctrl": 0, "alt": 1, "shift": 2, "win": 3}
    modifiers_sorted = sorted(set(modifiers), key=lambda m: mod_order[m])
    return tuple(modifiers_sorted + others)


def summarize_text_for_log(text: str, max_len: int = 36) -> str:
    """Avoid storing potentially sensitive typed secrets verbatim in logs."""
    if not text:
        return ""
    if any(p.search(text) for p in DANGEROUS_TEXT_PATTERNS):
        return f"<flagged command, {len(text)} chars>"
    if len(text) <= max_len:
        return text if "\n" not in text else f"<{len(text)} chars multiline>"
    return f"{text[:max_len]}… ({len(text)} chars)"


@dataclass(frozen=True)
class SafetyDecision:
    level: RiskLevel
    reason: str = ""
    summary: str = ""


def evaluate_action_safety(
    tool_name: str,
    args: dict[str, Any],
    mode: SafetyMode = "balanced",
) -> SafetyDecision:
    """Classify a tool call into allow / confirm / block under the chosen safety mode."""
    # Overlay/read-only helpers are always allowed
    if tool_name in {
        "highlight_region",
        "clear_overlays",
        "show_message",
        "get_active_window",
        "take_fresh_screenshot",
        "wait",
        "move_mouse",
    }:
        return SafetyDecision(level="allow", summary=tool_name)

    if tool_name == "hotkey":
        raw_keys = args.get("keys") or []
        combo = canonical_hotkey(raw_keys)
        combo_label = "+".join(combo)
        if combo in BLOCKED_HOTKEYS:
            return SafetyDecision(
                level="block",
                reason=f"Blocked critical system shortcut: {combo_label}",
                summary=f"hotkey {combo_label}",
            )
        if combo in RISKY_HOTKEYS and mode != "fast":
            return SafetyDecision(
                level="confirm",
                reason=f"Shortcut '{combo_label}' can close windows, delete items, or open system dialogs.",
                summary=f"Press {combo_label.upper()}",
            )
        if mode == "strict":
            return SafetyDecision(
                level="confirm",
                reason="Strict mode confirms keyboard shortcuts.",
                summary=f"Press {combo_label.upper()}",
            )
        return SafetyDecision(level="allow", summary=f"hotkey {combo_label}")

    if tool_name == "type_text":
        text = str(args.get("text", ""))
        for pattern in DANGEROUS_TEXT_PATTERNS:
            if pattern.search(text):
                return SafetyDecision(
                    level="confirm",
                    reason="Text contains a potentially destructive command pattern.",
                    summary=f"Type: {text[:80]}",
                )
        if args.get("press_enter") and mode == "strict":
            return SafetyDecision(
                level="confirm",
                reason="Strict mode confirms typing followed by Enter.",
                summary=f"Type & Enter: {summarize_text_for_log(text, 60)}",
            )
        if mode == "strict":
            return SafetyDecision(
                level="confirm",
                reason="Strict mode confirms text entry.",
                summary=f"Type: {summarize_text_for_log(text, 60)}",
            )
        return SafetyDecision(level="allow", summary=f"type_text ({len(text)} chars)")

    if tool_name == "launch_app":
        app = str(args.get("app_name", ""))
        if is_shell_app(app) and mode in {"balanced", "strict"}:
            return SafetyDecision(
                level="confirm",
                reason=f"Launching '{app}' opens a command shell.",
                summary=f"Open {app}",
            )
        if mode == "strict":
            return SafetyDecision(
                level="confirm",
                reason="Strict mode confirms launching applications.",
                summary=f"Open {app}",
            )
        return SafetyDecision(level="allow", summary=f"launch_app {app}")

    if tool_name in {"click", "double_click", "right_click", "middle_click", "drag", "press_key", "scroll"}:
        if mode == "strict" and tool_name != "scroll":
            return SafetyDecision(
                level="confirm",
                reason=f"Strict mode confirms '{tool_name}'.",
                summary=f"{tool_name} {args}",
            )
        return SafetyDecision(level="allow", summary=tool_name)

    return SafetyDecision(level="confirm", reason=f"Unknown tool '{tool_name}'.", summary=tool_name)


class DoubleEscTracker:
    """Detects pressing Escape twice within `window_seconds` for emergency abort."""

    def __init__(self, window_seconds: float = 1.0) -> None:
        self.window_seconds = window_seconds
        self._last_press: float | None = None
        self._lock = threading.Lock()

    def register_escape(self, now: float | None = None) -> bool:
        """Record an Esc press. Returns True when double-Esc emergency abort triggers."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            if self._last_press is not None and (ts - self._last_press) <= self.window_seconds:
                self._last_press = None
                return True
            self._last_press = ts
            return False

    def reset(self) -> None:
        with self._lock:
            self._last_press = None


class HumanTakeoverDetector:
    """Auto-pauses the agent if the user moves the physical mouse unexpectedly."""

    def __init__(
        self,
        threshold_px: int = 28,
        grace_seconds: float = 0.35,
    ) -> None:
        self.threshold_px = threshold_px
        self.grace_seconds = grace_seconds
        self._last_agent_pos: tuple[int, int] | None = None
        self._agent_busy = False
        self._agent_finished_at = 0.0
        self._lock = threading.Lock()

    def begin_agent_action(self) -> None:
        with self._lock:
            self._agent_busy = True

    def end_agent_action(self, current_pos: tuple[int, int], now: float | None = None) -> None:
        with self._lock:
            self._last_agent_pos = (int(current_pos[0]), int(current_pos[1]))
            self._agent_busy = False
            self._agent_finished_at = time.monotonic() if now is None else now

    def reset(self, current_pos: tuple[int, int] | None = None) -> None:
        with self._lock:
            self._last_agent_pos = current_pos
            self._agent_busy = False
            self._agent_finished_at = 0.0

    def check_user_moved(self, current_pos: tuple[int, int], now: float | None = None) -> bool:
        """Return True if cursor drifted farther than `threshold_px` outside agent control."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            if self._agent_busy or self._last_agent_pos is None:
                return False
            if (ts - self._agent_finished_at) < self.grace_seconds:
                return False
            dx = current_pos[0] - self._last_agent_pos[0]
            dy = current_pos[1] - self._last_agent_pos[1]
            return math.hypot(dx, dy) > self.threshold_px


@dataclass
class PendingConfirmation:
    request_id: str
    tool_name: str
    summary: str
    reason: str
    created_at: float = field(default_factory=time.monotonic)


class ConfirmationBroker:
    """Async approval broker connecting the agent loop to the floating UI pill."""

    def __init__(self) -> None:
        self._futures: dict[str, asyncio.Future[bool]] = {}
        self._loops: dict[str, asyncio.AbstractEventLoop] = {}
        self._lock = threading.Lock()

    def create_request(
        self,
        tool_name: str,
        summary: str,
        reason: str,
    ) -> tuple[PendingConfirmation, asyncio.Future[bool]]:
        loop = asyncio.get_running_loop()
        req_id = uuid.uuid4().hex[:10]
        fut: asyncio.Future[bool] = loop.create_future()
        req = PendingConfirmation(
            request_id=req_id,
            tool_name=tool_name,
            summary=summary,
            reason=reason,
        )
        with self._lock:
            self._futures[req_id] = fut
            self._loops[req_id] = loop
        return req, fut

    def resolve(self, request_id: str, approved: bool) -> bool:
        with self._lock:
            fut = self._futures.pop(request_id, None)
            loop = self._loops.pop(request_id, None)
        if fut is None or loop is None:
            return False

        def _set() -> None:
            if not fut.done():
                fut.set_result(approved)

        loop.call_soon_threadsafe(_set)
        return True

    def cancel_all(self) -> None:
        with self._lock:
            items = list(self._futures.items())
            loops = dict(self._loops)
            self._futures.clear()
            self._loops.clear()

        for req_id, fut in items:
            loop = loops.get(req_id)
            if loop is None:
                continue

            def _deny(f: asyncio.Future[bool] = fut) -> None:
                if not f.done():
                    f.set_result(False)

            try:
                loop.call_soon_threadsafe(_deny)
            except RuntimeError:
                pass


@dataclass(frozen=True)
class AuditEntry:
    timestamp: float
    tool_name: str
    decision: RiskLevel
    summary: str
    ok: bool


class PrivacyAuditLog:
    """In-memory ring buffer storing action metadata only (never audio or screen images)."""

    def __init__(self, maxlen: int = 200) -> None:
        self._entries: deque[AuditEntry] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def record(
        self,
        tool_name: str,
        decision: RiskLevel,
        summary: str,
        ok: bool = True,
    ) -> None:
        with self._lock:
            self._entries.append(
                AuditEntry(
                    timestamp=time.time(),
                    tool_name=tool_name,
                    decision=decision,
                    summary=summary,
                    ok=ok,
                )
            )

    def recent(self, limit: int = 30) -> list[AuditEntry]:
        with self._lock:
            return list(self._entries)[-limit:]
