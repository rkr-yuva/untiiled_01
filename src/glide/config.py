"""Configuration management for Glide (Pydantic model + .env loading)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


def get_app_data_dir() -> Path:
    """Return a writable per-user data directory for frozen/installed builds."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "Glide"
    return Path.home() / ".config" / "glide"


def default_env_path(for_write: bool = False) -> Path:
    """Resolve the default `.env` path for source runs and frozen Windows EXEs."""
    if getattr(sys, "frozen", False):
        exe_env = Path(sys.executable).resolve().parent / ".env"
        if not for_write and exe_env.exists():
            return exe_env
        return get_app_data_dir() / ".env"
    return Path(".env")

try:
    from dotenv import dotenv_values, load_dotenv
except ImportError:  # pragma: no cover - optional fallback for minimal environments
    dotenv_values = None  # type: ignore[assignment]
    load_dotenv = None  # type: ignore[assignment]

LiveModel = Literal["gemini-live-1", "gemini-live-duplex-1"]
ThinkingLevel = Literal["minimal", "low", "medium", "high"]
SafetyMode = Literal["strict", "balanced", "fast"]
MouseSpeed = Literal["slow", "normal", "fast"]

SUPPORTED_MODELS: tuple[str, ...] = ("gemini-live-1", "gemini-live-duplex-1")

MOUSE_SPEED_DURATION: dict[str, float] = {
    "slow": 0.45,
    "normal": 0.18,
    "fast": 0.05,
}


def _parse_bool(value: str | bool | None, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _fallback_parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


class GlideConfig(BaseModel):
    """Runtime settings for Glide.

    Note: ``gemini-live-1`` supports both voice and mid-session typed barge-in
    turns (``mode="immediate"``). ``gemini-live-duplex-1`` is full-duplex
    overlapping audio/video and does not accept discrete mid-session text turns
    or ``thinking_level="minimal"``.
    """

    api_key: str = Field(default="")
    model: LiveModel = Field(default="gemini-live-1")
    voice: str = Field(default="Fola")
    language: str = Field(default="en-US")
    thinking_level: ThinkingLevel = Field(default="low")

    # Screen streaming parameters (Gemini Live API caps video at 1 FPS)
    fps: float = Field(default=1.0, gt=0.0, le=1.0)
    jpeg_max_width: int = Field(default=1280, ge=320, le=2560)
    jpeg_quality: int = Field(default=72, ge=30, le=95)
    jpeg_max_bytes: int | None = Field(default=None, ge=4096)
    monitor_index: int = Field(default=1, ge=1)
    skip_unchanged_frames: bool = Field(default=True)
    heartbeat_frame_seconds: float = Field(default=5.0, ge=1.0, le=30.0)

    # Audio options (explicitly user-controlled; never always-on)
    mic_enabled_on_start: bool = Field(default=False)
    speaker_enabled: bool = Field(default=True)

    # Control, overlay, and safety
    safety_mode: SafetyMode = Field(default="balanced")
    mouse_speed: MouseSpeed = Field(default="normal")
    takeover_pause_enabled: bool = Field(default=True)
    takeover_threshold_px: int = Field(default=28, ge=8, le=300)
    confirmation_timeout_seconds: float = Field(default=45.0, ge=5.0, le=300.0)
    hotkey_toggle: str = Field(default="<ctrl>+<shift>+<space>")
    show_overlay: bool = Field(default=True)
    show_screen_border: bool = Field(default=True)
    exclude_overlay_from_capture: bool = Field(default=True)
    use_clipboard_for_typing: bool = Field(default=True)
    dry_run: bool = Field(default=False)

    # Consent acknowledgment (persisted locally if user accepts in UI)
    custom_instructions: str = Field(default="")

    @field_validator("voice", "language")
    @classmethod
    def _strip_non_empty(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Value must not be empty")
        return cleaned

    @model_validator(mode="after")
    def _validate_model_constraints(self) -> "GlideConfig":
        if self.model == "gemini-live-duplex-1" and self.thinking_level == "minimal":
            raise ValueError(
                'thinking_level="minimal" is rejected by gemini-live-duplex-1; '
                'use "low", "medium", or "high".'
            )
        return self

    @property
    def move_duration(self) -> float:
        return MOUSE_SPEED_DURATION[self.mouse_speed]

    @property
    def supports_text_turns(self) -> bool:
        """Live Interactions discrete mid-session `input` turns are gemini-live-1 only."""
        return self.model == "gemini-live-1"

    def to_env_dict(self, include_api_key: bool = False) -> dict[str, str]:
        data = {
            "GLIDE_MODEL": self.model,
            "GLIDE_VOICE": self.voice,
            "GLIDE_LANGUAGE": self.language,
            "GLIDE_THINKING_LEVEL": self.thinking_level,
            "GLIDE_FPS": str(self.fps),
            "GLIDE_JPEG_MAX_WIDTH": str(self.jpeg_max_width),
            "GLIDE_JPEG_QUALITY": str(self.jpeg_quality),
            "GLIDE_MONITOR_INDEX": str(self.monitor_index),
            "GLIDE_SAFETY_MODE": self.safety_mode,
            "GLIDE_MOUSE_SPEED": self.mouse_speed,
            "GLIDE_TAKEOVER_PAUSE": str(self.takeover_pause_enabled).lower(),
            "GLIDE_SHOW_OVERLAY": str(self.show_overlay).lower(),
            "GLIDE_SHOW_SCREEN_BORDER": str(self.show_screen_border).lower(),
            "GLIDE_EXCLUDE_CAPTURE": str(self.exclude_overlay_from_capture).lower(),
            "GLIDE_DRY_RUN": str(self.dry_run).lower(),
        }
        if include_api_key and self.api_key:
            data["GEMINI_API_KEY"] = self.api_key
        return data


def load_config(env_path: Path | None = None) -> GlideConfig:
    """Load configuration from `.env` (if present) and process environment variables."""
    target = env_path or default_env_path(for_write=False)
    file_vars: dict[str, str] = {}
    if target.exists():
        if load_dotenv is not None and dotenv_values is not None:
            raw = dotenv_values(target)
            file_vars = {k: v for k, v in raw.items() if v is not None}
            # Populate process env only for missing keys without overwriting explicit overrides
            load_dotenv(dotenv_path=target, override=False)
        else:
            file_vars = _fallback_parse_env(target)

    def get(name: str, default: str | None = None) -> str | None:
        return os.environ.get(name, file_vars.get(name, default))

    fps_raw = get("GLIDE_FPS", "1.0")
    try:
        fps_val = min(1.0, max(0.1, float(fps_raw or "1.0")))
    except ValueError:
        fps_val = 1.0

    model_raw = (get("GLIDE_MODEL", "gemini-live-1") or "gemini-live-1").strip()
    thinking_raw = (get("GLIDE_THINKING_LEVEL", "low") or "low").strip().lower()
    if model_raw == "gemini-live-duplex-1" and thinking_raw == "minimal":
        thinking_raw = "low"

    return GlideConfig(
        api_key=(get("GEMINI_API_KEY", "") or "").strip(),
        model=model_raw,  # type: ignore[arg-type]
        voice=(get("GLIDE_VOICE", "Fola") or "Fola").strip(),
        language=(get("GLIDE_LANGUAGE", "en-US") or "en-US").strip(),
        thinking_level=thinking_raw,  # type: ignore[arg-type]
        fps=fps_val,
        jpeg_max_width=int(get("GLIDE_JPEG_MAX_WIDTH", "1280") or 1280),
        jpeg_quality=int(get("GLIDE_JPEG_QUALITY", "72") or 72),
        monitor_index=int(get("GLIDE_MONITOR_INDEX", "1") or 1),
        safety_mode=(get("GLIDE_SAFETY_MODE", "balanced") or "balanced").strip().lower(),  # type: ignore[arg-type]
        mouse_speed=(get("GLIDE_MOUSE_SPEED", "normal") or "normal").strip().lower(),  # type: ignore[arg-type]
        takeover_pause_enabled=_parse_bool(get("GLIDE_TAKEOVER_PAUSE"), True),
        show_overlay=_parse_bool(get("GLIDE_SHOW_OVERLAY"), True),
        show_screen_border=_parse_bool(get("GLIDE_SHOW_SCREEN_BORDER"), True),
        exclude_overlay_from_capture=_parse_bool(get("GLIDE_EXCLUDE_CAPTURE"), True),
        dry_run=_parse_bool(get("GLIDE_DRY_RUN"), False),
        custom_instructions=(get("GLIDE_CUSTOM_INSTRUCTIONS", "") or "").strip(),
    )


def update_env_file(updates: dict[str, str], env_path: Path | None = None) -> Path:
    """Safely update key-value pairs in `.env` while preserving comments and other keys."""
    target = env_path or default_env_path(for_write=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    existing_lines: list[str] = []
    if target.exists():
        existing_lines = target.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                new_lines.append(f"{key}={remaining.pop(key)}")
                continue
        new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")

    target.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    return target
