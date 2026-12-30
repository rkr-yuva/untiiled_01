@echo off
setlocal
cd /d "%~dp0"

echo [Glide] Checking Python 3.11+...
where py >nul 2>nul
if %errorlevel%==0 (
    set "PY_CMD=py -3"
) else (
    set "PY_CMD=python"
)

%PY_CMD% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
    echo [Glide] ERROR: Python 3.11 or newer is required. Install from https://www.python.org/downloads/
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [Glide] Creating virtual environment (.venv)...
    %PY_CMD% -m venv .venv
)

echo [Glide] Installing dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
".venv\Scripts\python.exe" -m pip install -e . --no-deps

if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo.
    echo [Glide] Created .env from .env.example.
    echo [Glide] Open .env and paste your GEMINI_API_KEY, OR enter it in Settings after launching run.bat.
)

echo.
echo [Glide] Setup complete! Double-click run.bat to start Glide.
pause
