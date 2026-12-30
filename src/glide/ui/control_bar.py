"""Skydive-style floating top-center command pill with global hotkeys and consent prompt."""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from glide.actions import OverlayEvent
from glide.config import GlideConfig
from glide.controller import GlideController
from glide.live_client import TranscriptRow
from glide.platform_win import exclude_window_from_capture
from glide.safety import PendingConfirmation
from glide.ui.overlay import ScreenOverlayHUD
from glide.ui.settings_dialog import SettingsDialog

try:
    from pynput import keyboard as pynput_kb
except ImportError:  # pragma: no cover - optional on headless systems
    pynput_kb = None  # type: ignore[assignment]


class _UISignals(QObject):
    status = Signal(str)
    state = Signal(bool, bool, bool)  # running, paused, mic_on
    transcript = Signal(object)
    overlay = Signal(object)
    confirm_needed = Signal(object)
    confirm_cleared = Signal(str)
    error = Signal(str)
    hotkey_toggle = Signal()


class GlideControlBar(QWidget):
    """Compact translucent floating bar anchored at top-center of the screen."""

    def __init__(self, config: GlideConfig) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(560)

        self.signals = _UISignals()
        self._drag_offset: QPoint | None = None
        self._consent_accepted = False
        self._active_confirm_id: str | None = None
        self._kb_listener: Any = None
        self._hotkey_listener: Any = None

        self.controller = GlideController(
            config,
            on_status=self.signals.status.emit,
            on_state=self.signals.state.emit,
            on_transcript=self.signals.transcript.emit,
            on_overlay=self.signals.overlay.emit,
            on_confirm_needed=self.signals.confirm_needed.emit,
            on_confirm_cleared=self.signals.confirm_cleared.emit,
            on_error=self.signals.error.emit,
        )

        self.overlay = ScreenOverlayHUD(
            self.controller.active_monitor,
            show_border=config.show_screen_border,
            exclude_from_capture=config.exclude_overlay_from_capture,
        )
        if config.show_overlay:
            self.overlay.show()

        self._build_ui()
        self._connect_signals()
        self._position_top_center()
        self._sync_model_ui()
        self._start_global_hotkeys()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setStyleSheet(
            """
            #card {
                background-color: rgba(15, 20, 32, 238);
                border: 1px solid rgba(56, 189, 248, 0.35);
                border-radius: 16px;
            }
            QLabel { color: #E2E8F0; font-family: 'Segoe UI'; font-size: 12px; }
            QLineEdit {
                background-color: rgba(30, 41, 59, 220);
                color: #F8FAFC;
                border: 1px solid #334155;
                border-radius: 10px;
                padding: 7px 11px;
                font-size: 13px;
                font-family: 'Segoe UI';
            }
            QLineEdit:focus { border: 1px solid #22D3EE; }
            QPushButton {
                background-color: rgba(30, 41, 59, 220);
                color: #E2E8F0;
                border: 1px solid #334155;
                border-radius: 9px;
                padding: 5px 10px;
                font-size: 12px;
                font-family: 'Segoe UI';
            }
            QPushButton:hover { background-color: rgba(51, 65, 85, 240); }
            QPushButton#startBtn {
                background-color: #0891B2;
                border: 1px solid #22D3EE;
                color: #FFFFFF;
                font-weight: 600;
            }
            QPushButton#startBtn:hover { background-color: #06B6D4; }
            QPushButton#stopBtn {
                background-color: #DC2626;
                border: 1px solid #F87171;
                color: #FFFFFF;
                font-weight: 600;
            }
            QPushButton#approveBtn { background-color: #059669; border-color: #34D399; color: #FFF; }
            QPushButton#denyBtn { background-color: #B91C1C; border-color: #F87171; color: #FFF; }
            """
        )
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(14, 10, 14, 10)
        card_layout.setSpacing(8)

        # Top control row
        top = QHBoxLayout()
        top.setSpacing(6)

        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #64748B; font-size: 13px;")
        top.addWidget(self.status_dot)

        self.title_label = QLabel("Glide")
        self.title_label.setStyleSheet("font-weight: 700; font-size: 13px; color: #F8FAFC;")
        top.addWidget(self.title_label)

        self.status_label = QLabel("Ready  •  Esc×2 stop")
        self.status_label.setStyleSheet("color: #94A3B8; font-size: 11px;")
        top.addWidget(self.status_label, 1)

        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("startBtn")
        self.start_btn.clicked.connect(self._toggle_session)
        top.addWidget(self.start_btn)

        self.mic_btn = QPushButton("Mic Off")
        self.mic_btn.setCheckable(True)
        self.mic_btn.clicked.connect(self._toggle_mic)
        top.addWidget(self.mic_btn)

        self.spk_btn = QPushButton("Voice On")
        self.spk_btn.setCheckable(True)
        self.spk_btn.setChecked(self.controller.config.speaker_enabled)
        self.spk_btn.clicked.connect(self._toggle_speaker)
        top.addWidget(self.spk_btn)

        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self._toggle_pause)
        top.addWidget(self.pause_btn)

        self.settings_btn = QPushButton("⚙")
        self.settings_btn.setFixedWidth(30)
        self.settings_btn.clicked.connect(self._open_settings)
        top.addWidget(self.settings_btn)

        self.close_btn = QPushButton("×")
        self.close_btn.setFixedWidth(28)
        self.close_btn.clicked.connect(self.close)
        top.addWidget(self.close_btn)

        card_layout.addLayout(top)

        # Command text input row (for gemini-live-1 instant barge-in typing)
        input_row = QHBoxLayout()
        input_row.setSpacing(6)
        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText("Tell Glide what to do… (Enter sends live barge-in)")
        self.command_input.returnPressed.connect(self._send_command)
        input_row.addWidget(self.command_input, 1)

        self.send_btn = QPushButton("Send")
        self.send_btn.clicked.connect(self._send_command)
        input_row.addWidget(self.send_btn)
        card_layout.addLayout(input_row)

        # Rolling 3-line caption display
        self.transcript_label = QLabel("")
        self.transcript_label.setWordWrap(True)
        self.transcript_label.setStyleSheet(
            "color: #CBD5E1; font-size: 11px; padding: 2px 4px; background: transparent;"
        )
        self.transcript_label.setVisible(False)
        card_layout.addWidget(self.transcript_label)

        # Inline risky-action confirmation banner
        self.confirm_frame = QFrame()
        self.confirm_frame.setStyleSheet(
            "background-color: rgba(120, 53, 15, 190); border: 1px solid #F59E0B; border-radius: 10px;"
        )
        confirm_layout = QHBoxLayout(self.confirm_frame)
        confirm_layout.setContentsMargins(10, 6, 10, 6)
        self.confirm_text = QLabel("")
        self.confirm_text.setWordWrap(True)
        confirm_layout.addWidget(self.confirm_text, 1)
        approve_btn = QPushButton("Approve")
        approve_btn.setObjectName("approveBtn")
        approve_btn.clicked.connect(lambda: self._resolve_confirm(True))
        confirm_layout.addWidget(approve_btn)
        deny_btn = QPushButton("Deny")
        deny_btn.setObjectName("denyBtn")
        deny_btn.clicked.connect(lambda: self._resolve_confirm(False))
        confirm_layout.addWidget(deny_btn)
        self.confirm_frame.setVisible(False)
        card_layout.addWidget(self.confirm_frame)

        outer.addWidget(self.card)

    def _connect_signals(self) -> None:
        self.signals.status.connect(self._on_status)
        self.signals.state.connect(self._on_state)
        self.signals.transcript.connect(self._on_transcript)
        self.signals.overlay.connect(self.overlay.handle_overlay_event)
        self.signals.confirm_needed.connect(self._on_confirm_needed)
        self.signals.confirm_cleared.connect(self._on_confirm_cleared)
        self.signals.error.connect(self._on_error)
        self.signals.hotkey_toggle.connect(self._on_global_toggle)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.controller.config.exclude_overlay_from_capture:
            exclude_window_from_capture(int(self.winId()))

    def _position_top_center(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.move(geo.center().x() - self.width() // 2, geo.top() + 18)

    def _sync_model_ui(self) -> None:
        cfg = self.controller.config
        supports_text = cfg.supports_text_turns
        self.command_input.setEnabled(supports_text)
        self.send_btn.setEnabled(supports_text)
        if supports_text:
            suffix = " [DRY RUN]" if cfg.dry_run else ""
            self.command_input.setPlaceholderText(
                f"Tell Glide what to do… ({cfg.model}{suffix})"
            )
        else:
            self.command_input.setPlaceholderText(
                "gemini-live-duplex-1 is voice-driven (toggle Mic to talk)"
            )

    def _ensure_consent(self) -> bool:
        if self._consent_accepted:
            return True
        answer = QMessageBox.question(
            self,
            "Before starting live screen capture",
            "While a session is active, Glide streams screenshots (up to 1 FPS) of the selected "
            "monitor — and microphone audio only when you turn Mic On — to Google's Gemini Live API "
            "(store=false). Glide does not save audio or video to disk.\n\n"
            "Press Esc twice at any time (or move your mouse) to stop or pause.\n\n"
            "Start sharing now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._consent_accepted = True
            return True
        return False

    def _toggle_session(self) -> None:
        if self.controller.is_running:
            self.controller.stop_session("Stopped")
            return
        if not self._ensure_consent():
            return
        self.controller.start_session()

    def _toggle_mic(self) -> None:
        want = self.mic_btn.isChecked()
        ok = self.controller.set_mic_enabled(want)
        if not ok:
            self.mic_btn.setChecked(False)

    def _toggle_speaker(self) -> None:
        enabled = self.spk_btn.isChecked()
        self.controller.set_speaker_enabled(enabled)
        self.spk_btn.setText("Voice On" if enabled else "Muted")

    def _toggle_pause(self) -> None:
        self.controller.set_paused(not self.controller.is_paused)

    def _send_command(self) -> None:
        text = self.command_input.text().strip()
        if not text:
            return
        if not self.controller.is_running and not self._ensure_consent():
            return
        self.command_input.clear()
        self.controller.send_text_command(text, immediate=True)

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.controller.config, self.controller.monitors, parent=self)
        if dlg.exec() and dlg.result_config is not None:
            self.controller.update_config(dlg.result_config)
            self.overlay.show_border = dlg.result_config.show_screen_border
            self.overlay.exclude_from_capture = dlg.result_config.exclude_overlay_from_capture
            self.overlay.set_monitor(self.controller.active_monitor)
            self.overlay.setVisible(dlg.result_config.show_overlay)
            self._sync_model_ui()
            self.status_label.setText("Settings updated")

    def _on_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _on_state(self, running: bool, paused: bool, mic_on: bool) -> None:
        self.start_btn.setText("Stop" if running else "Start")
        self.start_btn.setObjectName("stopBtn" if running else "startBtn")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)

        self.pause_btn.setEnabled(running)
        self.pause_btn.setText("Resume" if paused else "Pause")

        self.mic_btn.setChecked(mic_on)
        self.mic_btn.setText("Mic Live" if mic_on else "Mic Off")

        if running and paused:
            self.status_dot.setStyleSheet("color: #F59E0B; font-size: 13px;")
        elif running:
            self.status_dot.setStyleSheet("color: #22D3EE; font-size: 13px;")
        else:
            self.status_dot.setStyleSheet("color: #64748B; font-size: 13px;")

        self.overlay.set_session_state(running, paused)

    def _on_transcript(self, rows: list[TranscriptRow]) -> None:
        if not rows:
            self.transcript_label.setVisible(False)
            self.adjustSize()
            return
        lines = []
        for r in rows[-3:]:
            who = "You" if r.source == "user" else "Glide"
            color = "#7DD3FC" if r.source == "user" else "#E2E8F0"
            lines.append(
                f'<span style="color:{color};"><b>{who}:</b> {html.escape(r.text)}</span>'
            )
        self.transcript_label.setText("<br>".join(lines))
        self.transcript_label.setVisible(True)
        self.adjustSize()

    def _on_confirm_needed(self, req: PendingConfirmation) -> None:
        self._active_confirm_id = req.request_id
        self.confirm_text.setText(f"Confirm: {req.summary}\n{req.reason}")
        self.confirm_frame.setVisible(True)
        self.show()
        self.raise_()
        self.adjustSize()

    def _on_confirm_cleared(self, request_id: str) -> None:
        if self._active_confirm_id == request_id:
            self._active_confirm_id = None
            self.confirm_frame.setVisible(False)
            self.adjustSize()

    def _resolve_confirm(self, approved: bool) -> None:
        if self._active_confirm_id is not None:
            self.controller.resolve_confirmation(self._active_confirm_id, approved)

    def _on_error(self, msg: str) -> None:
        self.status_label.setText("Error — check notice")
        self.overlay.handle_overlay_event(OverlayEvent(kind="toast", label=msg, duration_ms=5000))

    def _on_global_toggle(self) -> None:
        if self.isVisible():
            if self.controller.is_running:
                self.controller.stop_session("Stopped (hotkey)")
            else:
                self.command_input.setFocus()
                self.raise_()
                self.activateWindow()
        else:
            self.show()
            self.raise_()
            self.activateWindow()

    def _start_global_hotkeys(self) -> None:
        if pynput_kb is None:
            return

        def _on_press(key) -> None:
            if key == pynput_kb.Key.esc:
                self.controller.handle_global_escape()

        try:
            self._kb_listener = pynput_kb.Listener(on_press=_on_press)
            self._kb_listener.daemon = True
            self._kb_listener.start()
        except Exception:
            self._kb_listener = None

        try:
            hotkey = self.controller.config.hotkey_toggle
            self._hotkey_listener = pynput_kb.GlobalHotKeys(
                {hotkey: lambda: self.signals.hotkey_toggle.emit()}
            )
            self._hotkey_listener.daemon = True
            self._hotkey_listener.start()
        except Exception:
            self._hotkey_listener = None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802, ARG002
        self._drag_offset = None

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._kb_listener is not None:
            self._kb_listener.stop()
        if self._hotkey_listener is not None:
            self._hotkey_listener.stop()
        self.controller.shutdown()
        self.overlay.close()
        super().closeEvent(event)
