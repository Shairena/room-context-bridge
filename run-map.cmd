@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -B -m room_context_bridge.map_editor
if errorlevel 1 pause
