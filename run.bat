@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo Failed to create venv. Please install Python 3.9+ and check Add Python to PATH.
        pause
        exit /b 1
    )
    echo [2/2] Installing dependencies...
    ".venv\Scripts\pip.exe" install -r requirements.txt
    if errorlevel 1 (
        echo Failed to install dependencies. Please check your network.
        pause
        exit /b 1
    )
)

echo Starting Pixiv Gallery App...
".venv\Scripts\python.exe" main.py
if errorlevel 1 (
    echo App exited with an error.
    pause
)
