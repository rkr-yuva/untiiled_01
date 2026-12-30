"""Settings modal for configuring Gemini Live API key, model, streaming, and safety."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
)

from glide.config import GlideConfig, update_env_file
from glide.screen import MonitorBounds


class SettingsDialog(QDialog):
    """Dark-themed settings dialog returning an updated `GlideConfig`."""

    def __init__(
        self,
        config: GlideConfig,
        monitors: list[MonitorBounds],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Glide Settings")
        self.setMinimumWidth(460)
        self._base_config = config
        self._monitors = monitors
        self.result_config: GlideConfig | None = None

        self.setStyleSheet(
            """
            QDialog { background-color: #0F141F; color: #E2E8F0; font-family: 'Segoe UI'; }
            QLabel { color: #CBD5E1; font-size: 12px; }
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit {
                background-color: #1A2233;
                color: #F8FAFC;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 5px 8px;
                font-size: 12px;
            }
            QCheckBox { color: #E2E8F0; font-size: 12px; spacing: 8px; }
            QPushButton {
                background-color: #1E293B; color: #F8FAFC;
                border: 1px solid #334155; border-radius: 6px; padding: 6px 14px;
            }
            QPushButton:hover { background-color: #2D3B54; }
            """
        )

        root = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)

        self.api_key_edit = QLineEdit(config.api_key)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("AIza... (from Google AI Studio)")
        form.addRow("Gemini API Key:", self.api_key_edit)

        self.model_combo = QComboBox()
        self.model_combo.addItem("gemini-live-1 (Stable — Voice + Text Barge-in)", "gemini-live-1")
        self.model_combo.addItem(
            "gemini-live-duplex-1 (Preview — Full-Duplex Voice/Video)", "gemini-live-duplex-1"
        )
        idx = self.model_combo.findData(config.model)
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)
        form.addRow("Live Model:", self.model_combo)

        self.voice_edit = QLineEdit(config.voice)
        form.addRow("Voice Preset:", self.voice_edit)

        self.lang_edit = QLineEdit(config.language)
        form.addRow("Language:", self.lang_edit)

        self.thinking_combo = QComboBox()
        for level in ("minimal", "low", "medium", "high"):
            self.thinking_combo.addItem(level, level)
        tidx = self.thinking_combo.findData(config.thinking_level)
        if tidx >= 0:
            self.thinking_combo.setCurrentIndex(tidx)
        form.addRow("Thinking Level:", self.thinking_combo)

        self.monitor_combo = QComboBox()
        for m in monitors:
            self.monitor_combo.addItem(
                f"Display {m.index}: {m.width}×{m.height} ({m.left}, {m.top})", m.index
            )
        midx = self.monitor_combo.findData(config.monitor_index)
        if midx >= 0:
            self.monitor_combo.setCurrentIndex(midx)
        form.addRow("Active Monitor:", self.monitor_combo)

        self.fps_spin = QDoubleSpinBox()
        self.fps_spin.setRange(0.2, 1.0)
        self.fps_spin.setSingleStep(0.2)
        self.fps_spin.setValue(config.fps)
        form.addRow("Screen FPS (max 1.0):", self.fps_spin)

        self.width_spin = QSpinBox()
        self.width_spin.setRange(480, 2560)
        self.width_spin.setSingleStep(160)
        self.width_spin.setValue(config.jpeg_max_width)
        form.addRow("Frame Max Width:", self.width_spin)

        self.quality_spin = QSpinBox()
        self.quality_spin.setRange(35, 95)
        self.quality_spin.setValue(config.jpeg_quality)
        form.addRow("JPEG Quality:", self.quality_spin)

        self.safety_combo = QComboBox()
        self.safety_combo.addItem("Balanced (confirm risky shortcuts/shells)", "balanced")
        self.safety_combo.addItem("Strict (confirm clicks, typing & hotkeys)", "strict")
        self.safety_combo.addItem("Fast (minimal prompts; critical combos still blocked)", "fast")
        sidx = self.safety_combo.findData(config.safety_mode)
        if sidx >= 0:
            self.safety_combo.setCurrentIndex(sidx)
        form.addRow("Safety Mode:", self.safety_combo)

        self.speed_combo = QComboBox()
        for speed in ("slow", "normal", "fast"):
            self.speed_combo.addItem(speed.title(), speed)
        spidx = self.speed_combo.findData(config.mouse_speed)
        if spidx >= 0:
            self.speed_combo.setCurrentIndex(spidx)
        form.addRow("Mouse Speed:", self.speed_combo)

        self.takeover_check = QCheckBox("Auto-pause when I move the mouse")
        self.takeover_check.setChecked(config.takeover_pause_enabled)
        form.addRow("", self.takeover_check)

        self.overlay_check = QCheckBox("Show transparent cursor ripples & highlights")
        self.overlay_check.setChecked(config.show_overlay)
        form.addRow("", self.overlay_check)

        self.border_check = QCheckBox("Show glowing screen border while streaming")
        self.border_check.setChecked(config.show_screen_border)
        form.addRow("", self.border_check)

        self.exclude_check = QCheckBox("Hide Glide UI from screen captures (Win10 2004+ / Win11)")
        self.exclude_check.setChecked(config.exclude_overlay_from_capture)
        form.addRow("", self.exclude_check)

        self.dry_run_check = QCheckBox("Dry-run preview (draw overlays without clicking/typing)")
        self.dry_run_check.setChecked(config.dry_run)
        form.addRow("", self.dry_run_check)

        self.instructions_edit = QTextEdit(config.custom_instructions)
        self.instructions_edit.setMaximumHeight(68)
        self.instructions_edit.setPlaceholderText("Optional custom rules (e.g. 'Prefer Chrome over Edge')")
        form.addRow("Custom Rules:", self.instructions_edit)

        self.persist_env_check = QCheckBox("Save settings (and API key) to local .env file")
        self.persist_env_check.setChecked(False)
        form.addRow("", self.persist_env_check)

        note = QLabel(
            "Note: gemini-live-duplex-1 rejects thinking_level='minimal' (auto-switched to 'low')."
        )
        note.setStyleSheet("color: #94A3B8; font-size: 11px;")
        root.addLayout(form)
        root.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _on_save(self) -> None:
        model = str(self.model_combo.currentData())
        thinking = str(self.thinking_combo.currentData())
        if model == "gemini-live-duplex-1" and thinking == "minimal":
            thinking = "low"

        updated = self._base_config.model_copy(
            update={
                "api_key": self.api_key_edit.text().strip(),
                "model": model,
                "voice": self.voice_edit.text().strip() or "Fola",
                "language": self.lang_edit.text().strip() or "en-US",
                "thinking_level": thinking,
                "monitor_index": int(self.monitor_combo.currentData() or 1),
                "fps": float(self.fps_spin.value()),
                "jpeg_max_width": int(self.width_spin.value()),
                "jpeg_quality": int(self.quality_spin.value()),
                "safety_mode": str(self.safety_combo.currentData()),
                "mouse_speed": str(self.speed_combo.currentData()),
                "takeover_pause_enabled": self.takeover_check.isChecked(),
                "show_overlay": self.overlay_check.isChecked(),
                "show_screen_border": self.border_check.isChecked(),
                "exclude_overlay_from_capture": self.exclude_check.isChecked(),
                "dry_run": self.dry_run_check.isChecked(),
                "custom_instructions": self.instructions_edit.toPlainText().strip(),
            }
        )
        if self.persist_env_check.isChecked():
            update_env_file(updated.to_env_dict(include_api_key=True))
        self.result_config = updated
        self.accept()
