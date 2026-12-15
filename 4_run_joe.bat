@echo off
title Joe - Launch
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [ERROR] Virtual environment not found. Please double-click 2_install_requirements.bat first.
    pause
    exit /b 1
)

if not exist ".env" (
    echo [WARN] No .env file found. Online services may still use system settings or existing credentials.
    timeout /t 3 >nul
)

start "" ".venv\Scripts\pythonw.exe" main.py
