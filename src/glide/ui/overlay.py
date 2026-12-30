"""Full-screen transparent click-through overlay HUD for live agent cursor & annotations."""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from glide.actions import OverlayEvent
from glide.platform_win import apply_click_through_overlay
from glide.screen import MonitorBounds


@dataclass
class _Ripple:
    x: float
    y: float
    color: str
    created_at: float
    duration_s: float = 0.75
    double: bool = False


@dataclass
class _Highlight:
    x: float
    y: float
    width: float
    height: float
    label: str
    color: str
    shape: str
    expires_at: float
    sx: float = 0.0
    sy: float = 0.0
    ex: float = 0.0
    ey: float = 0.0


class ScreenOverlayHUD(QWidget):
    """Click-through topmost canvas drawn across the active monitor.

    On Windows 10 2004+ / Windows 11, ``WDA_EXCLUDEFROMCAPTURE`` prevents the
    overlay itself from appearing inside screenshots streamed to Gemini Live.
    """

    def __init__(
        self,
        monitor: MonitorBounds,
        *,
        show_border: bool = True,
        exclude_from_capture: bool = True,
    ) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.monitor = monitor
        self.show_border = show_border
        self.exclude_from_capture = exclude_from_capture

        self._active = False
        self._paused = False
        self._cursor_pos: tuple[float, float] | None = None
        self._cursor_updated_at = 0.0
        self._trail: deque[tuple[float, float, float]] = deque(maxlen=18)
        self._ripples: list[_Ripple] = []
        self._highlights: list[_Highlight] = []
        self._toast_text = ""
        self._toast_expires_at = 0.0

        self.setGeometry(monitor.left, monitor.top, monitor.width, monitor.height)

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 FPS smooth cursor ripples & border glow
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        apply_click_through_overlay(int(self.winId()), self.exclude_from_capture)

    def set_monitor(self, monitor: MonitorBounds) -> None:
        self.monitor = monitor
        self.setGeometry(monitor.left, monitor.top, monitor.width, monitor.height)
        self.update()

    def set_session_state(self, active: bool, paused: bool) -> None:
        self._active = active
        self._paused = paused
        if active and not self._timer.isActive():
            self._timer.start()
        elif not active and not self._ripples and not self._highlights and not self._toast_text:
            self._timer.stop()
        self.update()

    def handle_overlay_event(self, ev: OverlayEvent) -> None:
        now = time.monotonic()
        if ev.kind == "cursor_move":
            self._cursor_pos = (float(ev.x), float(ev.y))
            self._cursor_updated_at = now
            self._trail.append((float(ev.x), float(ev.y), now))
        elif ev.kind == "click_ripple":
            self._ripples.append(
                _Ripple(
                    x=float(ev.x),
                    y=float(ev.y),
                    color=ev.color,
                    created_at=now,
                    double=int(ev.extra.get("clicks", 1)) >= 2,
                )
            )
        elif ev.kind == "highlight":
            self._highlights.append(
                _Highlight(
                    x=float(ev.x),
                    y=float(ev.y),
                    width=float(ev.width),
                    height=float(ev.height),
                    label=ev.label,
                    color=ev.color,
                    shape=ev.shape,
                    expires_at=now + ev.duration_ms / 1000.0,
                    sx=float(ev.extra.get("sx", ev.x)),
                    sy=float(ev.extra.get("sy", ev.y)),
                    ex=float(ev.extra.get("ex", ev.x + ev.width)),
                    ey=float(ev.extra.get("ey", ev.y + ev.height)),
                )
            )
        elif ev.kind == "clear_highlights":
            self._highlights.clear()
        elif ev.kind == "toast":
            self._toast_text = ev.label
            self._toast_expires_at = now + ev.duration_ms / 1000.0

        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def _tick(self) -> None:
        now = time.monotonic()
        self._ripples = [r for r in self._ripples if (now - r.created_at) < r.duration_s]
        self._highlights = [h for h in self._highlights if h.expires_at > now]
        while self._trail and (now - self._trail[0][2]) > 0.65:
            self._trail.popleft()
        if self._toast_text and now >= self._toast_expires_at:
            self._toast_text = ""

        if (
            not self._active
            and not self._ripples
            and not self._highlights
            and not self._trail
            and not self._toast_text
        ):
            self._timer.stop()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802, ARG002
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        now = time.monotonic()

        # Subtle privacy border while live capture is running
        if self._active and self.show_border:
            pulse = 0.45 + 0.30 * math.sin(now * 3.0)
            base_color = QColor("#F59E0B" if self._paused else "#22D3EE")
            base_color.setAlphaF(pulse)
            pen = QPen(base_color, 4)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.rect().adjusted(2, 2, -2, -2))

        # AI-drawn region annotations (box, circle, arrow)
        for h in self._highlights:
            c = QColor(h.color)
            fill = QColor(c)
            fill.setAlpha(28)
            pen = QPen(c, 3)
            painter.setPen(pen)
            painter.setBrush(fill if h.shape != "arrow" else Qt.BrushStyle.NoBrush)

            if h.shape == "circle":
                painter.drawEllipse(QRectF(h.x, h.y, h.width, h.height))
            elif h.shape == "arrow":
                self._draw_arrow(painter, QPointF(h.sx, h.sy), QPointF(h.ex, h.ey), c)
            else:
                painter.drawRoundedRect(QRectF(h.x, h.y, h.width, h.height), 10, 10)

            if h.label:
                self._draw_label_pill(painter, h.x, max(12.0, h.y - 30.0), h.label, c)

        # Agent cursor trail
        if len(self._trail) >= 2:
            pts = list(self._trail)
            for idx in range(1, len(pts)):
                x1, y1, _ = pts[idx - 1]
                x2, y2, ts = pts[idx]
                age = max(0.0, 1.0 - (now - ts) / 0.65)
                col = QColor("#22D3EE")
                col.setAlphaF(0.45 * age)
                painter.setPen(QPen(col, 3.0 * age + 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        # Agent cursor halo
        if self._cursor_pos is not None and (now - self._cursor_updated_at) < 2.2:
            cx, cy = self._cursor_pos
            fade = max(0.0, min(1.0, 1.0 - (now - self._cursor_updated_at) / 2.2))
            halo = QColor("#22D3EE")
            halo.setAlphaF(0.85 * fade)
            painter.setPen(QPen(halo, 2.5))
            fill = QColor("#22D3EE")
            fill.setAlphaF(0.18 * fade)
            painter.setBrush(fill)
            painter.drawEllipse(QPointF(cx, cy), 12, 12)

        # Click ripples
        for r in self._ripples:
            t = (now - r.created_at) / r.duration_s
            radius = 8.0 + 46.0 * (1.0 - (1.0 - t) ** 2)
            col = QColor(r.color)
            col.setAlphaF(max(0.0, 0.9 * (1.0 - t)))
            painter.setPen(QPen(col, 3.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(r.x, r.y), radius, radius)
            if r.double and t > 0.15:
                r2 = 4.0 + 30.0 * t
                col2 = QColor(r.color)
                col2.setAlphaF(max(0.0, 0.75 * (1.0 - t)))
                painter.setPen(QPen(col2, 2.0))
                painter.drawEllipse(QPointF(r.x, r.y), r2, r2)

        # Bottom-center toast banner
        if self._toast_text:
            self._draw_toast(painter, self._toast_text)

    @staticmethod
    def _draw_arrow(painter: QPainter, start: QPointF, end: QPointF, color: QColor) -> None:
        painter.setPen(QPen(color, 3.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(start, end)
        angle = math.atan2(end.y() - start.y(), end.x() - start.x())
        head_len = 14.0
        p1 = QPointF(
            end.x() - head_len * math.cos(angle - math.pi / 6),
            end.y() - head_len * math.sin(angle - math.pi / 6),
        )
        p2 = QPointF(
            end.x() - head_len * math.cos(angle + math.pi / 6),
            end.y() - head_len * math.sin(angle + math.pi / 6),
        )
        path = QPainterPath()
        path.moveTo(end)
        path.lineTo(p1)
        path.lineTo(p2)
        path.closeSubpath()
        painter.setBrush(color)
        painter.drawPath(path)

    @staticmethod
    def _draw_label_pill(painter: QPainter, x: float, y: float, label: str, accent: QColor) -> None:
        font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(label)
        th = fm.height()
        rect = QRectF(x, y, tw + 20, th + 10)
        bg = QColor(14, 18, 28, 225)
        painter.setBrush(bg)
        painter.setPen(QPen(accent, 1.5))
        painter.drawRoundedRect(rect, 8, 8)
        painter.setPen(QColor("#F8FAFC"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)

    def _draw_toast(self, painter: QPainter, text: str) -> None:
        font = QFont("Segoe UI", 11, QFont.Weight.Medium)
        painter.setFont(font)
        fm = painter.fontMetrics()
        max_w = min(680, self.width() - 80)
        tw = min(max_w, fm.horizontalAdvance(text) + 34)
        rect = QRectF((self.width() - tw) / 2.0, self.height() - 92.0, tw, 44.0)
        painter.setBrush(QColor(15, 20, 32, 232))
        painter.setPen(QPen(QColor("#22D3EE"), 1.2))
        painter.drawRoundedRect(rect, 12, 12)
        painter.setPen(QColor("#F1F5F9"))
        painter.drawText(rect.adjusted(14, 0, -14, 0), Qt.AlignmentFlag.AlignCenter, text)
