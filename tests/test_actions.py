"""Tests for ActionExecutor dry-run execution, overlay events, and safe app allowlist."""

from __future__ import annotations

from glide.actions import ActionExecutor, OverlayEvent
from glide.platform_win import launch_known_app
from glide.screen import MonitorBounds


def test_action_executor_dry_run_emits_overlay_events() -> None:
    events: list[OverlayEvent] = []
    mon = MonitorBounds(left=0, top=0, width=1001, height=1001)
    exe = ActionExecutor(mon, dry_run=True, on_overlay=events.append)

    res_click = exe.click(500, 250, button="right", clicks=1)
    assert res_click["ok"] is True
    assert res_click["dry_run"] is True
    assert (res_click["x"], res_click["y"]) == (500, 250)
    assert any(e.kind == "click_ripple" and e.button == "right" for e in events)

    res_dbl = exe.click(100, 200, button="left", clicks=2)
    assert res_dbl["clicks"] == 2
    assert any(e.kind == "click_ripple" and e.color == "#B27DFF" for e in events)

    res_drag = exe.drag(100, 100, 400, 300)
    assert res_drag["ok"] is True
    assert any(e.kind == "highlight" and e.shape == "arrow" for e in events)

    res_type = exe.type_text("Hello Café", press_enter=True)
    assert res_type["ok"] is True
    assert res_type["press_enter"] is True

    res_hk = exe.hotkey(["Control", "Shift", "N"])
    assert res_hk["keys"] == ["ctrl", "shift", "n"]

    res_hl = exe.highlight_region(100, 100, 300, 200, label="Click here", shape="circle")
    assert res_hl["ok"] is True
    assert any(e.kind == "highlight" and e.shape == "circle" and e.label == "Click here" for e in events)

    assert exe.clear_overlays()["ok"] is True
    assert any(e.kind == "clear_highlights" for e in events)

    assert exe.show_message("Done!")["ok"] is True
    assert any(e.kind == "toast" and e.label == "Done!" for e in events)


def test_launch_known_app_allowlist() -> None:
    ok = launch_known_app("Notepad", dry_run=True)
    assert ok["ok"] is True
    assert ok["app"] == "notepad"

    denied = launch_known_app("evil_unknown_binary.exe", dry_run=True)
    assert denied["ok"] is False
    assert "allowlist" in denied["error"]
