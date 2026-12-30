@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [Glide] Virtual environment not found. Running setup.bat first...
    call setup.bat
    if errorlevel 1 exit /b 1
)

".venv\Scripts\python.exe" -m glide %*
if errorlevel 1 (
    echo.
    echo [Glide] Exited with an error. Check the message above.
    pause
)
