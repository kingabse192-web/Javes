#!/usr/bin/env bash
# Javes bootstrap - ONE script that checks what Javes needs, installs only what
# is missing, then starts the JAVES HUD.
#
#   ./javes_bootstrap.sh            check -> install what is missing -> run JAVES
#   ./javes_bootstrap.sh --check    check only: print OK / MISSING, install nothing
#   ./javes_bootstrap.sh --voice    also fetch the Piper voice + wake-word models
#   ./javes_bootstrap.sh --help     this help
#
# Safe to re-run: it only touches things that are absent or broken, and it
# prints an [ok] / [MISSING] line for every single requirement so you can see
# exactly what was already there and what it had to add.
#
# Normally started by Start-Javes.bat (Windows). It can also be run by hand
# from the project folder inside WSL.
set -uo pipefail
cd "$(dirname "$0")" || exit 1

export UV_HTTP_RETRIES=5

CHECK_ONLY=0
WANT_VOICE=0
NO_BROWSER="${JAVES_NO_BROWSER:-0}"

usage() {
  cat <<'EOF'
Javes bootstrap
  (no args)    check everything, install what is missing, start the JAVES HUD
  --check      check only: print OK/MISSING for every requirement, install nothing
  --voice      also download the Piper voice + wake-word models
  -h, --help   this help
EOF
}

for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=1 ;;
    --voice) WANT_VOICE=1 ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'unknown option: %s\n' "$arg"; usage; exit 2 ;;
  esac
done

NMISSED=0
say()   { printf '\n== %s ==\n' "$*"; }
ok()    { printf '   [ok]      %s\n' "$*"; }
miss()  { NMISSED=$((NMISSED + 1)); printf '   [MISSING] %s\n' "$*"; }
doing() { printf '   -> %s\n' "$*"; }
warn()  { printf '   [warn]    %s\n' "$*"; }

have() { command -v "$1" >/dev/null 2>&1; }
have_dpkg() { dpkg -s "$1" >/dev/null 2>&1; }

printf 'Javes bootstrap - checking what is needed\n'
printf 'project folder: %s\n' "$(pwd)"

# ------------------------------------------------------------- 1) system pkgs
say "System packages (Linux side)"
MISSING_APT=()
sys_check() {
  local pkg="$1" probe="${2:-$1}"
  if have "$probe" || have_dpkg "$pkg"; then ok "system: $pkg"
  else miss "system: $pkg"; MISSING_APT+=("$pkg"); fi
}
sys_check git git
sys_check curl curl
sys_check ffmpeg ffmpeg
sys_check tesseract-ocr tesseract
sys_check portaudio19-dev
# build-essential / cmake / ninja-build are NOT checked here on purpose: they
# are only needed if llama-cpp-python has to be rebuilt from source, and that
# path installs them itself (pip cmake + ninja).

if ((${#MISSING_APT[@]})) && [ "$CHECK_ONLY" -eq 0 ]; then
  say "Installing system packages: ${MISSING_APT[*]}"
  if have sudo && { sudo -n true 2>/dev/null || [ -t 0 ]; }; then
    doing "sudo apt-get update"
    sudo apt-get update -qq || warn "apt-get update failed (network?) - continuing"
    doing "sudo apt-get install -y ${MISSING_APT[*]}"
    sudo apt-get install -y "${MISSING_APT[@]}" ||
      warn "apt install failed - run once by hand: sudo apt-get install -y ${MISSING_APT[*]}"
  else
    warn "sudo needs a password here. Run once by hand:"
    warn "  sudo apt-get install -y ${MISSING_APT[*]}"
  fi
fi

# ------------------------------------------------- 2) uv + Python venv (3.12)
say "Python 3.12 + virtual environment"
UV="$(command -v uv 2>/dev/null || true)"
if [ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ]; then UV="$HOME/.local/bin/uv"; fi

if [ -z "$UV" ]; then
  miss "uv (Python package manager)"
  if [ "$CHECK_ONLY" -eq 0 ]; then
    if have curl; then
      say "Installing uv"
      curl -LsSf https://astral.sh/uv/install.sh | sh || warn "uv install failed"
      UV="$HOME/.local/bin/uv"
      [ -x "$UV" ] || UV=""
    else
      warn "curl is missing, so uv cannot be installed automatically."
      warn "Install Python 3.10-3.12 yourself, then run:  python3 -m venv .venv"
    fi
  fi
fi
[ -n "$UV" ] && ok "uv: $("$UV" --version 2>/dev/null)"

PY=.venv/bin/python
PY_OK=0
if [ -x "$PY" ]; then
  if "$PY" -c 'import sys; raise SystemExit(0 if (3,10) <= sys.version_info[:2] <= (3,12) else 1)' 2>/dev/null; then
    PY_OK=1
    ok "virtualenv: $($PY -V 2>&1) in .venv/"
  else
    miss "virtualenv: wrong Python $($PY -V 2>&1) - Javes needs 3.10-3.12"
  fi
else
  miss "virtualenv: .venv/ is missing"
fi

if [ "$PY_OK" -eq 0 ] && [ "$CHECK_ONLY" -eq 0 ]; then
  if [ -z "$UV" ]; then
    warn "Cannot create .venv without uv or a Python 3.10-3.12 interpreter."
    warn "Fix the [MISSING] items above, then run this script again."
    exit 1
  fi
  say "Creating .venv with Python 3.12"
  if [ -d .venv ]; then
    doing "uv venv --clear --python 3.12 .venv"
    "$UV" venv --clear --python 3.12 .venv || { warn "venv creation failed"; exit 1; }
  else
    doing "uv venv --python 3.12 .venv"
    "$UV" venv --python 3.12 .venv || { warn "venv creation failed"; exit 1; }
  fi
  if [ -x "$PY" ]; then PY_OK=1; ok "virtualenv: $($PY -V 2>&1) in .venv/"; fi
fi

pip_install() {
  if [ -n "$UV" ]; then "$UV" pip install --python "$PY" "$@"
  else "$PY" -m pip install "$@"; fi
}

# --------------------------------------- 3) llama-cpp-python (special-cased)
# It must be installed BEFORE requirements.txt, otherwise uv would try to build
# it from source (slow, needs CMake) instead of using the prebuilt CPU wheel.
if [ -x "$PY" ]; then
  if "$PY" -c 'import llama_cpp' >/dev/null 2>&1; then
    ok "python: llama-cpp-python"
  else
    miss "python: llama-cpp-python"
    if [ "$CHECK_ONLY" -eq 0 ]; then
      say "Installing llama-cpp-python (prebuilt CPU wheel)"
      pip_install --only-binary=:all: \
        --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu \
        llama-cpp-python || warn "prebuilt wheel unavailable; requirements will build it"
      if ! "$PY" -c 'import llama_cpp' >/dev/null 2>&1; then
        say "Rebuilding llama-cpp-python from source (CMake + C++)"
        pip_install cmake ninja || true
        CMAKE_ARGS="-DGGML_NATIVE=OFF -DLLAMA_CURL=OFF" \
          pip_install --no-build-isolation --reinstall llama-cpp-python ||
          warn "source build failed; text/HUD still work without the local LLM"
      fi
      "$PY" -c 'import llama_cpp' >/dev/null 2>&1 && ok "python: llama-cpp-python"
    fi
  fi
fi

# --------------------------------------------------- 4) other Python packages
if [ -x "$PY" ]; then
  say "Python packages (requirements.txt)"
  if [ "$CHECK_ONLY" -eq 1 ]; then
    # llama-cpp-python is reported by its own import check above.
    REPORT="$("$PY" - <<'PYEOF'
import importlib.metadata as md
from pathlib import Path
for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines():
    pkg = line.strip()
    if not pkg or pkg.startswith("#") or pkg == "llama-cpp-python":
        continue
    try:
        md.version(pkg)
        print(f"   [ok]      python: {pkg}")
    except Exception:
        print(f"   [MISSING] python: {pkg}")
PYEOF
)"
    printf '%s\n' "$REPORT"
    N="$(printf '%s\n' "$REPORT" | grep -c '\[MISSING\]' || true)"
    NMISSED=$((NMISSED + N))
  else
    doing "uv pip install -r requirements.txt (installs only what is missing)"
    if [ -n "${JAVES_PIP_INDEX:-}" ]; then
      pip_install --index-url "$JAVES_PIP_INDEX" -r requirements.txt ||
        pip_install --index-url "$JAVES_PIP_INDEX" -r requirements.txt ||
        warn "pip install failed (network?) - re-run this script"
    else
      pip_install -r requirements.txt ||
        pip_install -r requirements.txt ||
        warn "pip install failed (network?) - re-run this script"
    fi
  fi
fi

# ----------------------------------------------------------------- 5) models
say "Models"
BRAIN="models/llm/Llama-3.2-1B-Instruct-Q4_K_M.gguf"
BRAIN_MIN=760000000
brain_ok() {
  [ -f "$BRAIN" ] || return 1
  [ "$(stat -c%s "$BRAIN" 2>/dev/null || echo 0)" -ge "$BRAIN_MIN" ] || return 1
  [ "$(head -c 4 "$BRAIN" 2>/dev/null | tr -d '\0')" = "GGUF" ] || return 1
  return 0
}
if brain_ok; then
  ok "brain: $BRAIN ($(stat -c%s "$BRAIN") bytes)"
else
  miss "brain: $BRAIN (needs ~770 MB, GGUF)"
  if [ "$CHECK_ONLY" -eq 0 ] && [ -x "$PY" ]; then
    say "Downloading brain model (~770 MB) - resumes and retries by itself"
    "$PY" scripts/download_models.py --brain || warn "model download failed - re-run this script"
    brain_ok && ok "brain: $BRAIN ($(stat -c%s "$BRAIN") bytes)"
  fi
fi

if [ "$WANT_VOICE" -eq 1 ]; then
  PIPER_ONNX="models/piper/en_US-amy-medium.onnx"
  PIPER_JSON="models/piper/en_US-amy-medium.onnx.json"
  WAKE="models/wakeword/hey_jarvis_v0.1.onnx"
  VOICE_OK=1
  [ -s "$PIPER_ONNX" ] && [ -s "$PIPER_JSON" ] || { VOICE_OK=0; miss "voice: Piper (Amy, medium)"; }
  [ -s "$WAKE" ] || { VOICE_OK=0; miss "wake word: $WAKE"; }
  [ "$VOICE_OK" -eq 1 ] && { ok "voice: Piper (Amy, medium)"; ok "wake word: $WAKE"; }
  if [ "$VOICE_OK" -eq 0 ] && [ "$CHECK_ONLY" -eq 0 ] && [ -x "$PY" ]; then
    say "Downloading voice models"
    "$PY" scripts/download_models.py --piper --wakeword ||
      warn "voice model download failed - re-run this script with --voice"
  fi
fi

# ------------------------------------------------------------- 6) config file
if [ -f config.json ]; then
  ok "config.json present"
else
  miss "config.json missing (restore it with:  git checkout config.json)"
fi

# ----------------------------------------------------------------- summary
if [ "$CHECK_ONLY" -eq 1 ]; then
  say "Check complete"
  if [ "$NMISSED" -eq 0 ]; then
    printf '   Everything Javes needs is present - it would start now.\n'
    exit 0
  fi
  printf '   %d item(s) missing (see [MISSING] above).\n' "$NMISSED"
  printf '   Re-run WITHOUT --check to install them and start JAVES.\n'
  exit 1
fi

if [ ! -x "$PY" ]; then
  warn "No Python virtual environment (.venv/bin/python)."
  warn "Fix the [MISSING] items above, then run this script again."
  exit 1
fi

# ---------------------------------------------------------------- 7) the port
PORT=8765
if have ss && ss -ltn 2>/dev/null | grep -q ":${PORT} "; then
  if have curl && curl -s -m 1 "http://127.0.0.1:$PORT/" >/dev/null 2>&1; then
    say "JAVES is already running"
    printf '   Opening http://127.0.0.1:%s in your browser.\n' "$PORT"
    if [ "$NO_BROWSER" != "1" ] && have powershell.exe; then
      powershell.exe -NoProfile -Command "Start-Process 'http://127.0.0.1:$PORT'" >/dev/null 2>&1
    fi
    exit 0
  fi
  warn "Port $PORT is in use by another program. Stop it, then run this again."
  exit 1
fi

# ------------------------------------------------------------------- 8) run it
say "Starting JAVES HUD  ->  http://127.0.0.1:$PORT"
printf '   (close the HUD with Ctrl+C in this window)\n'

# Open your Windows browser as soon as the HUD answers.
if [ "$NO_BROWSER" != "1" ]; then
  (
    # 1) wait for the HUD socket to be listening (the model loads first),
    # 2) make ONE patient request, so we never abort mid-response and fill
    #    the console with broken-pipe tracebacks,
    # 3) only then hand the URL to the Windows browser.
    for _ in $(seq 1 300); do
      if have ss; then
        ss -ltn 2>/dev/null | grep -q ":${PORT} " && break
      else
        curl -s -m 1 "http://127.0.0.1:$PORT/" >/dev/null 2>&1 && break
      fi
      sleep 1
    done
    if curl -s -m 60 "http://127.0.0.1:$PORT/" >/dev/null 2>&1; then
      if have powershell.exe; then
        powershell.exe -NoProfile -Command "Start-Process 'http://127.0.0.1:$PORT'" >/dev/null 2>&1
      else
        printf '   Open this in your browser:  http://127.0.0.1:%s\n' "$PORT"
      fi
    fi
  ) >/dev/null 2>&1 &
fi

exec "$PY" hud.py --host 0.0.0.0 --port "$PORT"
