"""Tests for configuration loading, validation, and .env persistence."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from glide.config import GlideConfig, default_env_path, load_config, update_env_file


def test_default_config_matches_live_api_constraints() -> None:
    cfg = GlideConfig()
    assert cfg.model == "gemini-live-1"
    assert cfg.voice == "Fola"
    assert cfg.thinking_level == "low"
    assert 0 < cfg.fps <= 1.0
    assert cfg.supports_text_turns is True


def test_duplex_rejects_minimal_thinking() -> None:
    with pytest.raises(ValidationError):
        GlideConfig(model="gemini-live-duplex-1", thinking_level="minimal")

    duplex = GlideConfig(model="gemini-live-duplex-1", thinking_level="low")
    assert duplex.supports_text_turns is False


def test_fps_capped_at_one() -> None:
    with pytest.raises(ValidationError):
        GlideConfig(fps=2.0)


def test_load_config_from_env_file_clamps_fps_and_thinking(tmp_path: Path, monkeypatch) -> None:
    for key in ("GEMINI_API_KEY", "GLIDE_MODEL", "GLIDE_THINKING_LEVEL", "GLIDE_FPS"):
        monkeypatch.delenv(key, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "GEMINI_API_KEY=test-key-123\n"
        "GLIDE_MODEL=gemini-live-duplex-1\n"
        "GLIDE_THINKING_LEVEL=minimal\n"
        "GLIDE_FPS=5.0\n",
        encoding="utf-8",
    )
    cfg = load_config(env_file)
    assert cfg.api_key == "test-key-123"
    assert cfg.model == "gemini-live-duplex-1"
    assert cfg.thinking_level == "low"
    assert cfg.fps == 1.0


def test_update_env_file_preserves_comments_and_other_keys(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("# Keep comment\nEXISTING=abc\nGLIDE_MODEL=gemini-live-1\n", encoding="utf-8")
    update_env_file({"GLIDE_MODEL": "gemini-live-duplex-1", "GLIDE_VOICE": "Fola"}, env_file)
    content = env_file.read_text(encoding="utf-8")
    assert "# Keep comment" in content
    assert "EXISTING=abc" in content
    assert "GLIDE_MODEL=gemini-live-duplex-1" in content
    assert "GLIDE_VOICE=Fola" in content


def test_frozen_default_env_path_uses_writable_user_dir(tmp_path: Path, monkeypatch) -> None:
    import sys

    fake_exe = tmp_path / "ProgramFiles" / "Glide" / "Glide.exe"
    fake_exe.parent.mkdir(parents=True)
    fake_exe.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    monkeypatch.setattr("glide.config.get_app_data_dir", lambda: tmp_path / "AppData" / "Glide")

    # No .env beside exe -> falls back to AppData\Glide\.env
    assert default_env_path(for_write=False) == tmp_path / "AppData" / "Glide" / ".env"
    # Writing creates parent folder cleanly
    written = update_env_file({"GLIDE_VOICE": "Fola"})
    assert written == tmp_path / "AppData" / "Glide" / ".env"
    assert written.exists()
    assert "GLIDE_VOICE=Fola" in written.read_text(encoding="utf-8")

    # If a portable .env sits beside Glide.exe, reading prefers it
    portable_env = fake_exe.parent / ".env"
    portable_env.write_text("GLIDE_VOICE=Custom\n", encoding="utf-8")
    assert default_env_path(for_write=False) == portable_env

