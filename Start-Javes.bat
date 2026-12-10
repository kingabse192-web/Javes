@echo off
setlocal EnableExtensions
title Javes

rem Javes one-click launcher.
rem Checks what is needed, installs anything missing, then starts the JAVES HUD.
rem Portable: it finds this folder with %~dp0, so no hardcoded username or path.
rem Runs the real environment inside WSL2 + Ubuntu.

rem ---------------------------------------------------------- already running?
curl -s -m 1 http://127.0.0.1:8765/ >nul 2>&1
if not errorlevel 1 (
  echo Javes is already running - opening the HUD.
  start "" http://127.0.0.1:8765
  exit /b 0
)

rem ------------------------------------------------------- WSL2 + Ubuntu check
where wsl >nul 2>&1
if errorlevel 1 goto :no_wsl
wsl -d Ubuntu -- true >nul 2>&1
if errorlevel 1 goto :no_wsl

rem -------------------------------------------------- map this folder into WSL
set "WIN_DIR=%~dp0"
if "%WIN_DIR:~-1%"=="\" set "WIN_DIR=%WIN_DIR:~0,-1%"
set "WSL_DIR="
for /f "delims=" %%I in ('wsl -d Ubuntu wslpath -a "%WIN_DIR%"') do set "WSL_DIR=%%I"
if "%WSL_DIR%"=="" (
  echo Could not map this folder into WSL: "%WIN_DIR%"
  echo Make sure this file sits inside the Javes project folder.
  pause
  exit /b 1
)

rem ------------------------------- check, install what is missing, then run it
echo Checking what Javes needs and installing anything missing...
wsl -d Ubuntu -- bash -c "cd '%WSL_DIR%' && exec bash ./javes_bootstrap.sh %*"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo.
if not "%RC%"=="0" echo Javes stopped with an error (code %RC%). See the messages above.
pause
exit /b %RC%

:no_wsl
echo.
echo WSL2 and the Ubuntu distro are required to run JAVES.
echo.
echo Do this once, in an ADMIN PowerShell:
echo     wsl --install -d Ubuntu
echo.
echo Then restart Windows, open Ubuntu once to create your Linux user,
echo and run this file again.
echo.
pause
exit /b 1
