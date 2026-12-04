@echo off
REM Javes launcher for Windows.
setlocal
cd /d "%~dp0"
.venv\Scripts\python main.py %*
endlocal
