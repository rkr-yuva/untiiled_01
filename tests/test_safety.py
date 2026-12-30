"""Tests for safety policy, double-Esc kill switch, mouse takeover detector, and audit log."""

from __future__ import annotations

from glide.safety import (
    DoubleEscTracker,
    HumanTakeoverDetector,
    PrivacyAuditLog,
    canonical_hotkey,
    evaluate_action_safety,
    summarize_text_for_log,
)


def test_canonical_hotkey_normalizes_aliases_and_order() -> None:
    assert canonical_hotkey(["Control", "Alt", "Del"]) == ("ctrl", "alt", "delete")
    assert canonical_hotkey(["meta", "l"]) == ("win", "l")
    assert canonical_hotkey(["Shift", "Escape"]) == ("shift", "esc")


def test_safety_policy_blocks_and_confirms() -> None:
    assert evaluate_action_safety("hotkey", {"keys": ["ctrl", "alt", "del"]}, "fast").level == "block"
    assert evaluate_action_safety("hotkey", {"keys": ["win", "l"]}, "balanced").level == "block"
    assert evaluate_action_safety("hotkey", {"keys": ["alt", "f4"]}, "balanced").level == "confirm"
    assert evaluate_action_safety("hotkey", {"keys": ["alt", "f4"]}, "fast").level == "allow"
    assert evaluate_action_safety("hotkey", {"keys": ["ctrl", "c"]}, "balanced").level == "allow"
    assert evaluate_action_safety("hotkey", {"keys": ["ctrl", "c"]}, "strict").level == "confirm"

    assert evaluate_action_safety("type_text", {"text": "rm -rf /tmp/foo"}, "balanced").level == "confirm"
    assert evaluate_action_safety("type_text", {"text": "hello world"}, "balanced").level == "allow"
    assert evaluate_action_safety("type_text", {"text": "hello world"}, "strict").level == "confirm"

    assert evaluate_action_safety("launch_app", {"app_name": "powershell"}, "balanced").level == "confirm"
    assert evaluate_action_safety("launch_app", {"app_name": "notepad"}, "balanced").level == "allow"
    assert evaluate_action_safety("highlight_region", {"x1": 0, "y1": 0, "x2": 100, "y2": 100}, "strict").level == "allow"


def test_double_esc_tracker_window() -> None:
    tracker = DoubleEscTracker(window_seconds=1.0)
    assert tracker.register_escape(now=10.0) is False
    assert tracker.register_escape(now=10.7) is True
    # Resets after firing so a 3rd press starts a new pair
    assert tracker.register_escape(now=10.9) is False
    assert tracker.register_escape(now=12.5) is False


def test_human_takeover_detector_ignores_agent_moves_and_grace_period() -> None:
    det = HumanTakeoverDetector(threshold_px=25, grace_seconds=0.35)
    det.begin_agent_action()
    assert det.check_user_moved((900, 900), now=1.0) is False
    det.end_agent_action((500, 500), now=1.0)

    # Inside grace window
    assert det.check_user_moved((600, 500), now=1.2) is False
    # Tiny jitter after grace window
    assert det.check_user_moved((510, 510), now=2.0) is False
    # Real user mouse grab
    assert det.check_user_moved((560, 500), now=2.0) is True


def test_audit_log_redacts_flagged_commands() -> None:
    summary = summarize_text_for_log("format c: /q")
    assert "format" not in summary
    assert "flagged command" in summary

    log = PrivacyAuditLog(maxlen=2)
    log.record("click", "allow", "click 1", True)
    log.record("hotkey", "confirm", "alt+f4", False)
    log.record("scroll", "allow", "scroll", True)
    entries = log.recent()
    assert len(entries) == 2
    assert [e.tool_name for e in entries] == ["hotkey", "scroll"]
