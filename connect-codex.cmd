@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" exit /b 1
".venv\Scripts\python.exe" -I -B -c "import room_context_bridge.agent_tools" || exit /b 1
call codex.cmd mcp get room_context >nul 2>nul
if not errorlevel 1 (
    echo room_context already configured. No changes made.
    exit /b 1
)
call codex.cmd mcp add room_context -- "%~dp0.venv\Scripts\python.exe" -I -B -m room_context_bridge.agent_tools
if errorlevel 1 exit /b 1
echo Restart Codex to load Room Context.
