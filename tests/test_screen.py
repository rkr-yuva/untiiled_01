"""Tests for screen coordinate mapping, JPEG encoding budget, and frame diffing."""

from __future__ import annotations

from PIL import Image, ImageDraw

from glide.screen import (
    CoordinateMapper,
    MonitorBounds,
    encode_jpeg_bytes,
    has_frame_changed,
    make_frame_signature,
)


def test_coordinate_mapper_with_multi_monitor_offset() -> None:
    mon = MonitorBounds(left=1920, top=-100, width=2560, height=1440, index=2)
    mapper = CoordinateMapper(mon)

    assert mapper.norm_to_pixels(0, 0) == (1920, -100)
    assert mapper.norm_to_pixels(1000, 1000) == (1920 + 2559, -100 + 1439)
    # Out-of-range coordinates clamp safely
    assert mapper.norm_to_pixels(-50, 2000) == (1920, -100 + 1439)

    px, py = mapper.norm_to_pixels(500, 250)
    nx, ny = mapper.pixels_to_norm(px, py)
    assert abs(nx - 500) <= 1
    assert abs(ny - 250) <= 1


def test_norm_rect_to_local_pixels_handles_reversed_corners() -> None:
    mon = MonitorBounds(left=100, top=200, width=1001, height=501)
    mapper = CoordinateMapper(mon)
    lx, ly, w, h = mapper.norm_rect_to_local_pixels(500, 800, 200, 200)
    assert (lx, ly, w, h) == (200, 100, 300, 300)


def test_encode_jpeg_respects_max_width_and_byte_budget() -> None:
    img = Image.new("RGB", (2400, 1350), color=(20, 40, 80))
    draw = ImageDraw.Draw(img)
    for i in range(0, 2400, 40):
        draw.line((i, 0, i, 1350), fill=(i % 255, 180, 220), width=4)

    data = encode_jpeg_bytes(img, max_width=1280, quality=85, max_bytes=48_000)
    assert data.startswith(b"\xff\xd8")
    assert len(data) <= 48_000


def test_frame_change_detection() -> None:
    img1 = Image.new("RGB", (640, 360), color=(10, 10, 10))
    img2 = Image.new("RGB", (640, 360), color=(10, 10, 10))
    img3 = Image.new("RGB", (640, 360), color=(10, 10, 10))
    ImageDraw.Draw(img3).rectangle((50, 50, 400, 280), fill=(240, 240, 240))

    sig1 = make_frame_signature(img1)
    sig2 = make_frame_signature(img2)
    sig3 = make_frame_signature(img3)

    assert has_frame_changed(None, sig1) is True
    assert has_frame_changed(sig1, sig2) is False
    assert has_frame_changed(sig1, sig3) is True
