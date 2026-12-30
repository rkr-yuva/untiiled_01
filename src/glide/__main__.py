"""CLI and GUI entry point for Glide (`python -m glide`)."""

from __future__ import annotations

import argparse
import sys
import time

from glide.config import load_config
from glide.controller import GlideController
from glide.platform_win import enable_dpi_awareness
from glide.safety import PendingConfirmation


def _run_cli(dry_run: bool = False) -> int:
    cfg = load_config()
    if dry_run:
        cfg = cfg.model_copy(update={"dry_run": True})
    if not cfg.api_key:
        print("Error: GEMINI_API_KEY is missing. Copy .env.example to .env and set your key.")
        return 1

    print(
        f"Glide CLI ({cfg.model}, safety={cfg.safety_mode}, dry_run={cfg.dry_run}).\n"
        "NOTICE: While running, screenshots (<=1 FPS) stream to Google Gemini Live API (store=false).\n"
        "Commands: type any instruction and press Enter, or 'pause', 'resume', 'mic on', 'mic off', 'quit'."
    )

    pending_id: list[str] = []

    def _track_confirm(req: PendingConfirmation) -> None:
        pending_id.clear()
        pending_id.append(req.request_id)
        print(f"\n[CONFIRM {req.request_id}] {req.summary} — {req.reason}")
        print("Type 'approve' or 'deny': ", end="", flush=True)

    controller = GlideController(
        cfg,
        on_status=lambda s: print(f"[status] {s}"),
        on_transcript=lambda rows: print(
            " | ".join(f"{'You' if r.source == 'user' else 'Glide'}: {r.text}" for r in rows[-2:])
        ),
        on_confirm_needed=_track_confirm,
        on_error=lambda e: print(f"[error] {e}", file=sys.stderr),
    )

    if not controller.start_session():
        return 1

    try:
        while True:
            try:
                line = input("> ").strip()
            except EOFError:
                break
            low = line.lower()
            if low in {"quit", "exit", "stop"}:
                break
            if low == "approve" and pending_id:
                controller.resolve_confirmation(pending_id.pop(), True)
                continue
            if low == "deny" and pending_id:
                controller.resolve_confirmation(pending_id.pop(), False)
                continue
            if low == "pause":
                controller.set_paused(True)
                continue
            if low == "resume":
                controller.set_paused(False)
                continue
            if low == "mic on":
                controller.set_mic_enabled(True)
                continue
            if low == "mic off":
                controller.set_mic_enabled(False)
                continue
            if line:
                controller.send_text_command(line, immediate=True)
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    finally:
        controller.shutdown()
    return 0


def _show_fatal_error(exc: BaseException) -> None:
    import traceback

    from glide.config import get_app_data_dir

    text = traceback.format_exc()
    log_path = get_app_data_dir() / "glide-error.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(text, encoding="utf-8")
    except Exception:
        pass

    msg = f"Glide failed to start:\n{exc}\n\nDetails written to:\n{log_path}"
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, msg, "Glide Error", 0x10)  # type: ignore[attr-defined]
            return
        except Exception:
            pass
    if sys.stderr is not None:
        print(msg, file=sys.stderr)


def _find_bundled_icon():
    from pathlib import Path

    candidates = [
        Path(getattr(sys, "_MEIPASS", "")) / "assets" / "glide.ico",
        Path(sys.executable).resolve().parent / "assets" / "glide.ico",
        Path(__file__).resolve().parents[2] / "assets" / "glide.ico",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _run_gui(dry_run: bool = False) -> int:
    enable_dpi_awareness()
    try:
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication
    except ImportError:
        if sys.stdout is not None:
            print(
                "PySide6 is not installed in this environment. "
                "Run `pip install -r requirements.txt` on Windows, or pass `--cli`."
            )
        return 1

    from glide.ui.control_bar import GlideControlBar

    cfg = load_config()
    if dry_run:
        cfg = cfg.model_copy(update={"dry_run": True})

    app = QApplication(sys.argv)
    app.setApplicationName("Glide")
    icon_path = _find_bundled_icon()
    if icon_path is not None:
        app.setWindowIcon(QIcon(str(icon_path)))
    bar = GlideControlBar(cfg)
    bar.show()
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Glide — Skydive-style Windows desktop assistant")
    parser.add_argument("--cli", action="store_true", help="Run interactive terminal mode without Qt UI")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview actions and overlays without clicking or typing on the desktop",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify configuration and available runtime dependencies, then exit",
    )
    args = parser.parse_args(argv)

    if args.check:
        cfg = load_config()
        summary = (
            f"Glide config OK: model={cfg.model}, voice={cfg.voice}, fps={cfg.fps}, "
            f"safety={cfg.safety_mode}, api_key_set={bool(cfg.api_key)}"
        )
        if sys.stdout is not None:
            print(summary)
        return 0

    try:
        if args.cli:
            return _run_cli(dry_run=args.dry_run)
        return _run_gui(dry_run=args.dry_run)
    except Exception as exc:
        if getattr(sys, "frozen", False):
            _show_fatal_error(exc)
            return 1
        raise


if __name__ == "__main__":
    raise SystemExit(main())
