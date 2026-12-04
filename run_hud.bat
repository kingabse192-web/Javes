@echo off
REM Javes HUD launcher for Windows.
setlocal
cd /d "%~dp0"
.venv\Scripts\python hud.py %*
endlocal
