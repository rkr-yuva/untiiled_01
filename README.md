# Glide — Skydive-Style Windows Desktop Assistant

**Glide** is a Windows-first, real-time desktop computer-use assistant powered by the **Gemini Live Interactions API (`v1beta`)** — supporting **`gemini-live-1`** (stable default, with voice + live screen streaming + instant typed barge-in) and **`gemini-live-duplex-1`** (preview full-duplex overlapping voice/vision).

---

## Features

- **Live screen streaming (up to 1 FPS):** Fast `mss` capture with normalized `0–1000` coordinate mapping (handles Windows DPI scaling & multi-monitor setups cleanly), smart unchanged-frame skipping, and periodic heartbeats.
- **Real Windows mouse & keyboard control:** Click, double-click, right-click, drag, hover, vertical/horizontal scroll, Unicode-safe clipboard typing (restores your previous clipboard), single keys, keyboard shortcuts, and allowlisted safe app launching (`notepad`, `calc`, `explorer`, `settings`, `edge`, `chrome`, `vscode`, `paint`, `taskmgr`, `cmd`, `powershell`, `terminal`).
- **Transparent click-through overlay HUD:** Draws an animated glowing cursor halo, click ripples (cyan = left, amber = right, violet = double), boxes/circles/arrows with labels, bottom toast messages, and a subtle pulsing privacy border while streaming. On Windows 10 (2004+) and Windows 11, Glide uses `WDA_EXCLUDEFROMCAPTURE` so its own overlay and command pill stay invisible to screen captures sent to Gemini.
- **Floating Skydive-style command pill:** Compact top-center draggable bar with Start/Stop, Mic toggle, Voice mute, Pause/Resume, rolling 3-line captions, live text barge-in (`mode: "immediate"` on `gemini-live-1`), Settings modal, and inline risky-action Approve/Deny banners.
- **Safety & privacy built in:**
  - Explicit **Start** button + first-run consent notice (never always-on).
  - Global **`Esc × 2`** (within 1 second) emergency kill switch.
  - Global **`Ctrl + Shift + Space`** hotkey to summon Glide or stop an active run.
  - **Human takeover detection:** moving your physical mouse pauses Glide automatically until you click **Resume**.
  - Risky shortcuts (`Alt+F4`, `Shift+Del`, `Win+R`, `Ctrl+W`, etc.), destructive command patterns (`rm -rf`, `del /s`, `format`, `reg delete`, etc.), and shell launches pause for inline confirmation in `balanced` mode (`strict` confirms most actions; critical combos like `Ctrl+Alt+Del` and `Win+L` are always blocked).
  - `store=False` is set on every Live Interactions session. Audio and video frames are never saved to disk or logged.
  - **Dry-run preview mode (`--dry-run`):** see cursor trails, click ripples, and highlights without actually clicking or typing.

---

## Quick Start on Windows 10 / 11

1. **Install Python 3.11+** from [python.org](https://www.python.org/downloads/) (check **"Add python.exe to PATH"**).
2. **Get a Gemini API key** from [Google AI Studio](https://aistudio.google.com/apikey) (free tier supported for both `gemini-live-1` and `gemini-live-duplex-1`).
3. **Double-click `setup.bat`** to create `.venv`, install dependencies, and generate `.env`.
4. **Add your key** either by editing `.env` (`GEMINI_API_KEY=...`) or clicking the **⚙ Settings** button inside Glide.
5. **Double-click `run.bat`** (or run `run.bat --dry-run` first to safely test overlays!).

### Useful Commands

```powershell
# Launch desktop UI
.venv\Scripts\python.exe -m glide

# Preview actions & overlays without actually clicking/typing
.venv\Scripts\python.exe -m glide --dry-run

# Interactive terminal mode (no Qt UI required)
.venv\Scripts\python.exe -m glide --cli

# Verify config loading
.venv\Scripts\python.exe -m glide --check
```

---

## Controls & Shortcuts

| Shortcut / Action | Behavior |
|---|---|
| `Ctrl + Shift + Space` | Focus Glide command bar (or stop if currently running) |
| `Esc` twice (within 1 s) | Immediate emergency abort (`Aborted (Esc ×2)`) |
| Move your mouse | Auto-pauses Glide so you stay in control (click **Resume** to continue) |
| Type + `Enter` | Instant mid-action barge-in on `gemini-live-1` (`mode: "immediate"`) |
| **Mic Live / Off** | Explicitly stream 16 kHz PCM microphone audio (off by default) |
| **Voice On / Muted** | Toggle 24 kHz PCM spoken replies (captions always display) |

---

## Model Notes

| Model | Best For | Key Behavior |
|---|---|---|
| **`gemini-live-1`** *(default)* | Everyday desktop control | Supports voice **and** typed mid-session barge-in, `minimal`/`low`/`medium`/`high` thinking, 70+ languages. |
| **`gemini-live-duplex-1`** *(preview)* | Hands-free voice + vision collaboration | Full-duplex overlapping audio on a continuous timeline. Mid-session discrete text input is disabled; Glide sends 200 ms zero-PCM keepalives while muted and enforces `thinking_level >= "low"`. |

> **Important:** Because `gemini-live-duplex-1` captures continuous audio/video while active, do not leave it running unattended — notify anyone nearby before enabling the microphone or screen stream.

---

## Architecture

```text
src/glide/
├── config.py           # Pydantic settings, .env loader, model constraint checks
├── platform_win.py     # Win32 Per-Monitor V2 DPI, click-through & capture exclusion, safe app launcher
├── screen.py           # mss capture, [0,1000] coordinate mapper, JPEG sizing, frame-diff gate
├── audio.py            # Optional 16 kHz mic / 24 kHz speaker, zero-PCM keepalive, leading-zero filter
├── safety.py           # Risk classifier, Double-Esc abort, mouse takeover detector, confirmation broker
├── actions.py          # Desktop executor (mouse/drag/scroll/Unicode typing/hotkeys/overlays/dry-run)
├── tools.py            # Gemini Live Interactions function schemas + async safety-gated dispatcher
├── live_client.py      # google-genai v1beta Live Interactions WebSocket client + rolling captions
├── controller.py       # Thread-safe background asyncio loop + hardware orchestrator
├── ui/
│   ├── overlay.py      # Transparent click-through HUD (cursor trail, ripples, boxes/circles/arrows)
│   ├── control_bar.py  # Floating Skydive-style pill, consent notice, hotkeys, confirmations
│   └── settings_dialog.py
└── __main__.py         # GUI / --cli / --dry-run / --check entry point
```

---

## Troubleshooting

- **Clicks land slightly off on high-DPI laptops (125% / 150% / 200%):** Launch through `run.bat` / `python -m glide` (not via a script that skips `enable_dpi_awareness()`). Glide sets Per-Monitor V2 DPI awareness before initializing Qt and `mss`.
- **No microphone or speaker works:** Confirm `sounddevice` installed cleanly and check Windows **Settings → Privacy & security → Microphone**. You can always use text commands on `gemini-live-1` with **Mic Off**.
- **Apps running as Administrator don't respond to clicks:** Windows UIPI blocks standard apps from sending input to elevated windows. Run `run.bat` as Administrator only when you explicitly need to automate an elevated window.
- **Overlays appear inside screenshots:** Requires Windows 10 version 2004+ or Windows 11 for `WDA_EXCLUDEFROMCAPTURE`. You can also temporarily turn off **Show transparent cursor ripples & highlights** in Settings.

---

## Running Tests

```bash
pytest
```

All unit tests run headlessly (mocking the Gemini Live `v1beta` WebSocket and GUI executor) and verify coordinate mapping, frame diffing, safety classification, double-Esc abort, mouse takeover detection, Unicode typing fallback, tool dispatch, `gemini-live-1` barge-in, `gemini-live-duplex-1` keepalive + `send_error` handling, reconnection, and leading zero PCM filtering.
