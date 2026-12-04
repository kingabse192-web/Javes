@echo off
REM ============================================================
REM  Javes installer - fast install + model download
REM  Just double-click this file.
REM ============================================================
setlocal
cd /d "%~dp0"

REM Fast mirrors. Set to empty to use the default servers instead.
set PIP_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple
set HF_ENDPOINT=https://hf-mirror.com

echo.
echo ==^> Step 0: virtual environment
if not exist ".venv\Scripts\python.exe" (
  echo     Creating virtual environment...
  python -m venv .venv
)

echo.
echo ==^> Step 1: AI brain library llama-cpp-python (prebuilt wheel, no compile)
.venv\Scripts\python -m pip install --upgrade pip -i %PIP_INDEX%
.venv\Scripts\python -m pip install --only-binary=:all: --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu llama-cpp-python -i %PIP_INDEX%

echo.
echo ==^> Step 2: requirements (fast mirror, falls back to default if it fails)
.venv\Scripts\python -m pip install -r requirements.txt -i %PIP_INDEX%
if errorlevel 1 (
  echo     Mirror failed, retrying with default PyPI...
  .venv\Scripts\python -m pip install -r requirements.txt
)

echo.
echo ==^> Step 3: download models (fast mirror, falls back to default)
.venv\Scripts\python scripts\download_models.py

echo.
echo ============================================================
echo  Done. Run Javes with:
echo    run.bat            text chat
echo    run.bat --voice    voice (needs mic)
echo    run_hud.bat        web dashboard
echo ============================================================
pause
endlocal
