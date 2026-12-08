@echo off
rem Starts the EMPATHY companion in the background (no window). The L4D2 main menus
rem EMPATHY Director screen shows whether it is connected. It exits when the game closes.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo The Python environment .venv is missing. See README.md.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" scripts\director_host.py %*
