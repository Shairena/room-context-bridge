@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" -B -m room_context_bridge.phone_viewer
if errorlevel 1 pause
