@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Simulator environment not found. See README.md for installation.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m room_context_bridge.full_simulator
set "result=%errorlevel%"
pause
exit /b %result%
