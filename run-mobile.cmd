@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" -X utf8 -B -m room_context_bridge.mobile
if errorlevel 1 pause
