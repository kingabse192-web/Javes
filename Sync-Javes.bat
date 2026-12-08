@echo off
title Javes - sync with GitHub
echo Syncing the Javes folder on your Desktop with GitHub...
wsl -d Ubuntu -- bash "/mnt/c/Users/aho ami/Desktop/Javes/javes_sync.sh"
echo.
echo Done. Press any key to close.
pause > nul
