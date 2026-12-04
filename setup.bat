@echo off
REM Javes setup for Windows.
setlocal
cd /d "%~dp0"

echo ==^> Javes setup (Windows)

where python >nul 2>nul
if errorlevel 1 (
  echo Python 3 is required. Install from https://www.python.org/downloads/
  echo Make sure "Add Python to PATH" is ticked.
  exit /b 1
)

if exist .venv (
  echo ==^> Reusing existing .venv
) else (
  echo ==^> Creating virtual environment
  python -m venv .venv
)

call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
echo ==^> Installing llama-cpp-python (prebuilt CPU wheel)
python -m pip install --only-binary=:all: --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu llama-cpp-python
if defined JAVES_PIP_INDEX (
  python -m pip install -r requirements.txt -i %JAVES_PIP_INDEX%
) else (
  python -m pip install -r requirements.txt
)

echo ==^> Downloading models (you can re-run anytime)
python scripts\download_models.py

echo.
echo ==^> Setup complete.
echo     Run text mode :  .venv\Scripts\python main.py
echo     Run voice     :  .venv\Scripts\python main.py --voice
echo     Run HUD       :  .venv\Scripts\python hud.py
echo     Capabilities  :  .venv\Scripts\python main.py --check
endlocal
