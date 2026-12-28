@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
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

rem Launch with pythonw so no console window stays open alongside the app.
start "" ".venv\Scripts\pythonw.exe" "%~dp0main.py"
exit /b 0
