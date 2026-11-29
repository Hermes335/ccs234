@echo off
setlocal
cd /d "%~dp0"

rem Administrator rights are needed only to add or remove Windows Firewall block rules.
rem The file name contains parentheses, so %~f0 must not be expanded inside an if (...) block.
net session >nul 2>&1
if not errorlevel 1 goto run
echo Requesting administrator rights for Windows Firewall changes...
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
exit /b

:run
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
