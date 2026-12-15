@echo off
title Joe - Install Requirements
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [INFO] Creating virtual environment .venv...
    where py >nul 2>&1
    if %errorlevel%==0 (
        py -3.12 -m venv .venv 2>nul || py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )
    if not exist ".venv\Scripts\python.exe" (
        echo [ERROR] Failed to create .venv. Please install Python 3.12+ from python.org and check "Add Python to PATH".
        pause
        exit /b 1
    )
)

echo [1/3] Upgrading pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if %errorlevel% neq 0 (
    echo [ERROR] Could not upgrade pip.
    pause
    exit /b 1
)

echo.
echo [2/3] Installing requirements from requirements.txt...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo [ERROR] Package installation failed. Check your internet connection and try again.
    pause
    exit /b 1
)

echo.
echo [3/3] Verifying core packages...
".venv\Scripts\python.exe" -c "import PyQt6, google.genai, vosk, sounddevice, edge_tts, rapidfuzz, requests, dotenv; print('[OK] All core packages imported successfully!')"
if %errorlevel% neq 0 (
    echo [ERROR] Some packages failed to import.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo  Setup complete! Next step: double-click 3_setup_api_keys.bat
echo ============================================================
pause
