# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec building Glide as a fast-starting Windows desktop app bundle."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH)

datas = [
    (str(ROOT / "assets" / "glide.ico"), "assets"),
    (str(ROOT / ".env.example"), "."),
]
binaries = []
hiddenimports = [
    "glide",
    "glide.config",
    "glide.platform_win",
    "glide.screen",
    "glide.audio",
    "glide.safety",
    "glide.actions",
    "glide.tools",
    "glide.live_client",
    "glide.controller",
    "glide.ui.overlay",
    "glide.ui.control_bar",
    "glide.ui.settings_dialog",
    "mss.windows",
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "pyperclip",
    "dotenv",
    "pydantic",
]

for pkg in ("certifi", "_sounddevice_data"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass

for mod_pkg in ("google.genai", "websockets"):
    try:
        hiddenimports += collect_submodules(mod_pkg)
    except Exception:
        pass

excludes = [
    "tkinter",
    "matplotlib",
    "scipy",
    "pytest",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtCharts",
    "PySide6.QtPdf",
    "PySide6.QtDesigner",
]

a = Analysis(
    [str(ROOT / "src" / "glide" / "__main__.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Glide",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "assets" / "glide.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Glide",
)
