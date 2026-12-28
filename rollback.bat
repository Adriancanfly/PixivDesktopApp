@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PY=.venv\Scripts\python.exe"
set "PYARGS="
if not exist "%PY%" (
    where py >nul 2>nul
    if not errorlevel 1 (
        set "PY=py"
        set "PYARGS=-3"
    ) else (
        set "PY=python"
    )
)

"%PY%" %PYARGS% rollback_tool.py %*
if errorlevel 1 pause
