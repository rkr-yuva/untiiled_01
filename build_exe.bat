@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [Glide] Running setup.bat first...
    call setup.bat
    if errorlevel 1 exit /b 1
)

echo [Glide] Installing PyInstaller...
".venv\Scripts\python.exe" -m pip install --upgrade pyinstaller
if errorlevel 1 exit /b 1

echo [Glide] Building dist\Glide\Glide.exe...
".venv\Scripts\pyinstaller.exe" --noconfirm glide.spec
if errorlevel 1 exit /b 1

echo [Glide] Smoke-testing dist\Glide\Glide.exe --check...
"dist\Glide\Glide.exe" --check
if errorlevel 1 exit /b 1

where iscc >nul 2>nul
if %errorlevel%==0 (
    echo [Glide] Building installer dist\installer\GlideSetup-v0.1.0.exe...
    iscc "installer\glide.iss"
) else if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" (
    echo [Glide] Building installer dist\installer\GlideSetup-v0.1.0.exe...
    "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "installer\glide.iss"
) else (
    echo.
    echo [Glide] Portable EXE built at: dist\Glide\Glide.exe
    echo [Glide] (Install Inno Setup 6 to also produce dist\installer\GlideSetup-v0.1.0.exe.)
)

echo.
echo [Glide] Build complete!
pause
