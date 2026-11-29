@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" main.py
) else (
    py -3 main.py
)

if errorlevel 1 (
    echo.
    echo The Network Monitor could not start. Check Python and the dependencies in requirements.txt.
    pause
)
