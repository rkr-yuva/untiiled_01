"""Screen capture, JPEG encoding, diff gating, and normalized coordinate mapping."""

from __future__ import annotations

import base64
import io
import time
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageStat

try:
    import mss
except ImportError:  # pragma: no cover - optional on headless test environments
    mss = None  # type: ignore[assignment]


NORM_MAX = 1000


@dataclass(frozen=True)
class MonitorBounds:
    """Physical screen rectangle for the active monitor (supports multi-monitor offsets)."""

    left: int
    top: int
    width: int
    height: int
    index: int = 1

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Monitor width and height must be positive")


class CoordinateMapper:
    """Converts normalized [0, 1000] Gemini coordinates to/from monitor pixel coordinates."""

    def __init__(self, monitor: MonitorBounds) -> None:
        self.monitor = monitor

    def norm_to_pixels(self, x: float, y: float) -> tuple[int, int]:
        """Map normalized (0..1000, 0..1000) into clamped physical pixel coordinates."""
        cx = max(0.0, min(float(NORM_MAX), float(x)))
        cy = max(0.0, min(float(NORM_MAX), float(y)))
        px = self.monitor.left + round((cx / NORM_MAX) * max(1, self.monitor.width - 1))
        py = self.monitor.top + round((cy / NORM_MAX) * max(1, self.monitor.height - 1))
        return int(px), int(py)

    def pixels_to_norm(self, px: float, py: float) -> tuple[int, int]:
        """Map physical pixel coordinates into clamped normalized (0..1000, 0..1000)."""
        rx = (float(px) - self.monitor.left) / max(1, self.monitor.width - 1)
        ry = (float(py) - self.monitor.top) / max(1, self.monitor.height - 1)
        nx = max(0, min(NORM_MAX, round(rx * NORM_MAX)))
        ny = max(0, min(NORM_MAX, round(ry * NORM_MAX)))
        return int(nx), int(ny)

    def norm_rect_to_local_pixels(
        self, x1: float, y1: float, x2: float, y2: float
    ) -> tuple[int, int, int, int]:
        """Return (left, top, width, height) relative to the overlay widget origin."""
        px1, py1 = self.norm_to_pixels(min(x1, x2), min(y1, y2))
        px2, py2 = self.norm_to_pixels(max(x1, x2), max(y1, y2))
        lx1 = px1 - self.monitor.left
        ly1 = py1 - self.monitor.top
        return lx1, ly1, max(1, px2 - px1), max(1, py2 - py1)


def resize_for_stream(image: Image.Image, max_width: int = 1280) -> Image.Image:
    """Downscale an image preserving aspect ratio if wider than `max_width`."""
    rgb = image.convert("RGB") if image.mode != "RGB" else image
    if rgb.width <= max_width:
        return rgb
    scale = max_width / float(rgb.width)
    new_size = (max(1, int(round(rgb.width * scale))), max(1, int(round(rgb.height * scale))))
    return rgb.resize(new_size, Image.Resampling.LANCZOS)


def encode_jpeg_bytes(
    image: Image.Image,
    max_width: int = 1280,
    quality: int = 72,
    max_bytes: int | None = None,
) -> bytes:
    """Encode a PIL Image as JPEG bytes, optionally stepping quality down under `max_bytes`."""
    prepared = resize_for_stream(image, max_width=max_width)
    q = max(30, min(95, quality))

    while True:
        buf = io.BytesIO()
        prepared.save(buf, format="JPEG", quality=q, optimize=True)
        payload = buf.getvalue()
        if max_bytes is None or len(payload) <= max_bytes:
            return payload
        if q > 35:
            q = max(30, q - 10)
            continue
        if prepared.width > 480:
            prepared = resize_for_stream(prepared, max_width=max(480, int(prepared.width * 0.8)))
            q = min(65, quality)
            continue
        return payload


def encode_jpeg_b64(
    image: Image.Image,
    max_width: int = 1280,
    quality: int = 72,
    max_bytes: int | None = None,
) -> str:
    return base64.b64encode(
        encode_jpeg_bytes(image, max_width=max_width, quality=quality, max_bytes=max_bytes)
    ).decode("ascii")


def make_frame_signature(image: Image.Image) -> Image.Image:
    """Create a tiny grayscale thumbnail used for fast frame-change detection."""
    return image.convert("L").resize((64, 36), Image.Resampling.BILINEAR)


def has_frame_changed(
    prev_sig: Image.Image | None,
    curr_sig: Image.Image,
    threshold: float = 0.004,
) -> bool:
    """Return True if mean normalized pixel difference exceeds `threshold` (0..1)."""
    if prev_sig is None or prev_sig.size != curr_sig.size:
        return True
    diff = ImageChops.difference(prev_sig, curr_sig)
    mean_abs = ImageStat.Stat(diff).mean[0] / 255.0
    return mean_abs >= threshold


def list_monitors() -> list[MonitorBounds]:
    """List physical displays via `mss` (1-indexed like `mss.monitors[1:]`)."""
    if mss is None:
        return [MonitorBounds(left=0, top=0, width=1920, height=1080, index=1)]
    with mss.mss() as sct:
        result: list[MonitorBounds] = []
        for idx, mon in enumerate(sct.monitors[1:], start=1):
            result.append(
                MonitorBounds(
                    left=int(mon["left"]),
                    top=int(mon["top"]),
                    width=int(mon["width"]),
                    height=int(mon["height"]),
                    index=idx,
                )
            )
        return result or [MonitorBounds(left=0, top=0, width=1920, height=1080, index=1)]


class ScreenCapturer:
    """Thread-local fast screen capturer backed by `mss`."""

    def __init__(self, monitor_index: int = 1) -> None:
        self.monitor_index = max(1, monitor_index)
        self._sct = None
        self._prev_sig: Image.Image | None = None
        self._last_sent_at: float = 0.0
        self.bounds = self._resolve_bounds()

    def _ensure_sct(self):
        if mss is None:
            raise RuntimeError("`mss` is required for screen capture. Install with `pip install mss`.")
        if self._sct is None:
            self._sct = mss.mss()
        return self._sct

    def _resolve_bounds(self) -> MonitorBounds:
        monitors = list_monitors()
        for mon in monitors:
            if mon.index == self.monitor_index:
                return mon
        return monitors[0]

    def set_monitor(self, monitor_index: int) -> MonitorBounds:
        self.monitor_index = max(1, monitor_index)
        self.bounds = self._resolve_bounds()
        self._prev_sig = None
        return self.bounds

    def capture_image(self) -> Image.Image:
        sct = self._ensure_sct()
        idx = self.monitor_index if self.monitor_index < len(sct.monitors) else 1
        mon = sct.monitors[idx]
        self.bounds = MonitorBounds(
            left=int(mon["left"]),
            top=int(mon["top"]),
            width=int(mon["width"]),
            height=int(mon["height"]),
            index=idx,
        )
        raw = sct.grab(mon)
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    def capture_frame_if_needed(
        self,
        *,
        max_width: int = 1280,
        quality: int = 72,
        max_bytes: int | None = None,
        skip_unchanged: bool = True,
        heartbeat_seconds: float = 5.0,
        force: bool = False,
    ) -> str | None:
        """Capture and base64-encode a JPEG frame if changed or heartbeat interval elapsed."""
        img = self.capture_image()
        now = time.monotonic()
        sig = make_frame_signature(img)
        changed = has_frame_changed(self._prev_sig, sig)
        heartbeat_due = (now - self._last_sent_at) >= heartbeat_seconds

        if not force and skip_unchanged and not changed and not heartbeat_due:
            return None

        self._prev_sig = sig
        self._last_sent_at = now
        return encode_jpeg_b64(img, max_width=max_width, quality=quality, max_bytes=max_bytes)

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None
