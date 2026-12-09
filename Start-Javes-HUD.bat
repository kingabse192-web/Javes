@echo off
title Javes HUD
curl -s -m 1 http://127.0.0.1:8765/ >nul 2>&1
if errorlevel 1 goto :start
echo HUD already running - opening browser.
start http://127.0.0.1:8765
exit /b 0
:start
echo Starting Javes HUD (browser opens in ~6 seconds)...
start "" /min cmd /c "timeout /t 6 /nobreak >nul & start http://127.0.0.1:8765"
wsl -d Ubuntu -- bash -c "cd '/mnt/c/Users/aho ami/Desktop/Javes' && .venv/bin/python hud.py --host 0.0.0.0"
pause
