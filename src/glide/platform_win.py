"""Windows-first OS helpers with safe no-op fallbacks on Linux/macOS.

Provides:
- Per-Monitor V2 DPI awareness so screen capture & mouse coordinates stay aligned
  on 125% / 150% / 200% Windows scaling.
- Click-through, topmost, non-activating Win32 extended styles for the overlay HUD.
- ``WDA_EXCLUDEFROMCAPTURE`` (Windows 10 2004+ / Windows 11) so Glide's own overlay
  and control pill do not pollute screenshots sent to Gemini Live.
- Safe allowlisted Windows app launching (no ``shell=True``).
- Active foreground window title inspection.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Any

IS_WINDOWS = sys.platform == "win32"

# Win32 constants
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4

# Safe allowlisted app launch map for Windows
WINDOWS_APP_MAP: dict[str, tuple[str, list[str]]] = {
    "notepad": ("exe", ["notepad.exe"]),
    "calc": ("exe", ["calc.exe"]),
    "calculator": ("exe", ["calc.exe"]),
    "explorer": ("exe", ["explorer.exe"]),
    "file explorer": ("exe", ["explorer.exe"]),
    "paint": ("exe", ["mspaint.exe"]),
    "mspaint": ("exe", ["mspaint.exe"]),
    "taskmgr": ("exe", ["taskmgr.exe"]),
    "task manager": ("exe", ["taskmgr.exe"]),
    "settings": ("uri", ["ms-settings:"]),
    "edge": ("exe", ["msedge.exe"]),
    "msedge": ("exe", ["msedge.exe"]),
    "chrome": ("exe", ["chrome.exe"]),
    "vscode": ("exe", ["code"]),
    "code": ("exe", ["code"]),
    "cmd": ("exe", ["cmd.exe"]),
    "powershell": ("exe", ["powershell.exe"]),
    "terminal": ("exe", ["wt.exe"]),
    "wt": ("exe", ["wt.exe"]),
    "windows terminal": ("exe", ["wt.exe"]),
}

# Apps considered elevated/shell-capable so balanced/strict safety asks before launching
SHELL_APPS = frozenset({"cmd", "powershell", "terminal", "wt", "windows terminal"})


@dataclass(frozen=True)
class ActiveWindowInfo:
    title: str
    hwnd: int = 0
    platform: str = sys.platform


def enable_dpi_awareness() -> bool:
    """Enable Per-Monitor V2 DPI awareness on Windows. Returns True if applied."""
    if not IS_WINDOWS:
        return False
    import ctypes

    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        res = user32.SetProcessDpiAwarenessContext(
            ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        )
        if res:
            return True
    except Exception:
        pass

    try:
        shcore = ctypes.windll.shcore  # type: ignore[attr-defined]
        if shcore.SetProcessDpiAwareness(2) == 0:
            return True
    except Exception:
        pass

    try:
        ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
        return True
    except Exception:
        return False


def exclude_window_from_capture(hwnd: int) -> bool:
    """Hide a window from screen capture (Windows 10 2004+ / Windows 11)."""
    if not IS_WINDOWS or not hwnd:
        return False
    import ctypes

    try:
        res = ctypes.windll.user32.SetWindowDisplayAffinity(  # type: ignore[attr-defined]
            int(hwnd), WDA_EXCLUDEFROMCAPTURE
        )
        return bool(res)
    except Exception:
        return False


def apply_click_through_overlay(hwnd: int, exclude_from_capture: bool = True) -> bool:
    """Make a Win32 window click-through, topmost, non-activating, and optionally capture-hidden."""
    if not IS_WINDOWS or not hwnd:
        return False
    import ctypes

    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        style = user32.GetWindowLongW(int(hwnd), GWL_EXSTYLE)
        style |= (
            WS_EX_LAYERED
            | WS_EX_TRANSPARENT
            | WS_EX_TOOLWINDOW
            | WS_EX_TOPMOST
            | WS_EX_NOACTIVATE
        )
        user32.SetWindowLongW(int(hwnd), GWL_EXSTYLE, style)
        if exclude_from_capture:
            exclude_window_from_capture(hwnd)
        return True
    except Exception:
        return False


def get_active_window_info() -> ActiveWindowInfo:
    """Return the active foreground window title (Windows Win32 API)."""
    if not IS_WINDOWS:
        return ActiveWindowInfo(title="", hwnd=0, platform=sys.platform)
    import ctypes

    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnd = int(user32.GetForegroundWindow())
        if not hwnd:
            return ActiveWindowInfo(title="", hwnd=0, platform="win32")
        length = int(user32.GetWindowTextLengthW(hwnd))
        if length <= 0:
            return ActiveWindowInfo(title="", hwnd=hwnd, platform="win32")
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return ActiveWindowInfo(title=buf.value, hwnd=hwnd, platform="win32")
    except Exception:
        return ActiveWindowInfo(title="", hwnd=0, platform="win32")


def normalize_app_key(app_name: str) -> str:
    return " ".join(app_name.strip().lower().split())


def is_shell_app(app_name: str) -> bool:
    return normalize_app_key(app_name) in SHELL_APPS


def launch_known_app(app_name: str, dry_run: bool = False) -> dict[str, Any]:
    """Safely launch an allowlisted desktop application without invoking a shell."""
    key = normalize_app_key(app_name)
    entry = WINDOWS_APP_MAP.get(key)
    if entry is None:
        return {
            "ok": False,
            "error": (
                f"App '{app_name}' is not in the safe allowlist. "
                f"Open it via the Start menu/taskbar or use one of: "
                f"{', '.join(sorted(WINDOWS_APP_MAP.keys()))}"
            ),
        }

    kind, target = entry
    if dry_run:
        return {"ok": True, "dry_run": True, "app": key, "target": target}

    if not IS_WINDOWS:
        # Best-effort fallback only for known CLI/desktop executables on non-Windows hosts
        exe = target[0]
        resolved = shutil.which(exe) or (shutil.which("code") if key in {"code", "vscode"} else None)
        if not resolved:
            return {
                "ok": False,
                "error": f"Launching '{key}' is Windows-only and '{exe}' was not found on {sys.platform}.",
            }
        subprocess.Popen([resolved], start_new_session=True)
        return {"ok": True, "app": key, "launched": resolved}

    try:
        if kind == "uri":
            os.startfile(target[0])  # type: ignore[attr-defined]
        else:
            exe = target[0]
            resolved = shutil.which(exe)
            if resolved:
                subprocess.Popen([resolved], creationflags=subprocess.DETACHED_PROCESS)
            else:
                os.startfile(exe)  # type: ignore[attr-defined]
        return {"ok": True, "app": key, "target": target[0]}
    except Exception as exc:
        return {"ok": False, "error": f"Failed to launch '{key}': {exc}"}
