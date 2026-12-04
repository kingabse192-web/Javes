#!/usr/bin/env bash
# Javes setup for Linux / macOS / WSL.
set -euo pipefail
cd "$(dirname "$0")"

echo "==> Javes setup (Linux/macOS)"

if ! command -v python3 >/dev/null; then
  echo "Python 3 is required. Install it first."; exit 1
fi

PY=python3
if command -v uv >/dev/null; then
  echo "==> Using uv"
  uv venv --python 3.12 .venv 2>/dev/null || uv venv .venv
  echo "==> Installing llama-cpp-python (prebuilt CPU wheel)"
  uv pip install --python .venv/bin/python --only-binary=:all: \
    --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu \
    llama-cpp-python || echo "    (prebuilt wheel unavailable; requirements will build it)"
  if [ -n "${JAVES_PIP_INDEX:-}" ]; then
    uv pip install --python .venv/bin/python --index-url "$JAVES_PIP_INDEX" -r requirements.txt
  else
    uv pip install --python .venv/bin/python -r requirements.txt
  fi
  # Some published Linux wheels are musl/Alpine builds. If it cannot import on
  # this glibc system, rebuild it locally (CMake + a C++ compiler required).
  if ! ./.venv/bin/python -c "import llama_cpp" >/dev/null 2>&1; then
    echo "==> Prebuilt llama-cpp-python is incompatible; rebuilding from source"
    uv pip install --python .venv/bin/python cmake ninja || true
    CMAKE_ARGS="-DGGML_NATIVE=OFF -DLLAMA_CURL=OFF" \
      uv pip install --python .venv/bin/python --no-build-isolation \
      --reinstall llama-cpp-python || echo "    (source build failed; text/HUD still work offline)"
  fi
else
  echo "==> Using python venv (uv not found, pip fallback)"
  $PY -m venv .venv
  ./.venv/bin/python -m pip install --upgrade pip
  echo "==> Installing llama-cpp-python (prebuilt CPU wheel)"
  ./.venv/bin/python -m pip install --only-binary=:all: \
    --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu \
    llama-cpp-python || echo "    (prebuilt wheel unavailable; requirements will build it)"
  ./.venv/bin/python -m pip install -r requirements.txt
  if ! ./.venv/bin/python -c "import llama_cpp" >/dev/null 2>&1; then
    echo "==> Prebuilt llama-cpp-python is incompatible; rebuilding from source"
    ./.venv/bin/python -m pip install cmake ninja || true
    CMAKE_ARGS="-DGGML_NATIVE=OFF -DLLAMA_CURL=OFF" \
      ./.venv/bin/python -m pip install --no-build-isolation \
      --force-reinstall llama-cpp-python || echo "    (source build failed; text/HUD still work offline)"
  fi
fi

echo "==> Downloading models (you can re-run anytime)"
./.venv/bin/python scripts/download_models.py || true

echo
echo "==> Setup complete."
echo "    Run text mode :  ./.venv/bin/python main.py"
echo "    Run voice     :  ./.venv/bin/python main.py --voice   (needs mic)"
echo "    Run HUD       :  ./.venv/bin/python hud.py"
echo "    Capabilities  :  ./.venv/bin/python main.py --check"
