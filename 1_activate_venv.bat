@echo off
title Joe - Activate Virtual Environment
cd /d "%~dp0"

if not exist ".venv\Scripts\activate.bat" (
    echo [INFO] No .venv found. Creating virtual environment...
    where py >nul 2>&1
    if %errorlevel%==0 (
        py -3.12 -m venv .venv 2>nul || py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )
    if not exist ".venv\Scripts\activate.bat" (
        echo [ERROR] Could not create .venv. Make sure Python 3.12+ is installed and on PATH.
        pause
        exit /b 1
    )
    echo [OK] Virtual environment created.
)

echo [OK] Activating .venv in "%cd%"...
echo Type "python main.py" to start Joe, or run 2_install_requirements.bat if packages are not installed yet.
echo.
cmd /k ".venv\Scripts\activate.bat"
