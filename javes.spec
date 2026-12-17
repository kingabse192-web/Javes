# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Javes.exe.

Build (from the project folder, using the Windows venv)::

    .venv_win\\Scripts\\pyinstaller.exe javes.spec --noconfirm --clean

The result is a single console executable. Console mode is deliberate: the
same binary serves the HUD on double-click and the command line
(``Javes.exe --check``, ``--plan "..."``, ``--say "..."``), and a local
assistant that cannot show its own log output is much harder to debug.

``config.json`` is packed in as a *default* only. The real one is read from
and written to the folder holding the exe (see ``core/approot.py``), so
settings, ``logs/`` and ``models/`` survive a restart instead of landing in
PyInstaller's temporary extraction folder.
"""

from pathlib import Path

import llama_cpp

ROOT = Path(SPECPATH)

# llama_cpp loads ggml/llama DLLs out of its own ``lib`` folder with ctypes at
# runtime, so the package's Python modules alone are not enough - without
# these the brain fails with "[WinError3] cannot find ... llama_cpp\\lib".
_LLAMA_PKG = Path(llama_cpp.__file__).resolve().parent
LLAMA_BINARIES = [(str(_LLAMA_PKG / "lib" / "*.dll"), "llama_cpp/lib")]

# Optional, hardware-bound extras. They are imported lazily inside functions,
# so if they are not installed the feature simply reports itself unavailable
# at runtime instead of the whole executable failing to start.
EXCLUDES = [
    "tkinter",
    "pytest",
    "pydoc",
    "unittest",
    "setuptools",
    "pip",
    "_pytest",
]

a = Analysis(
    [str(ROOT / "javes_app.py")],
    pathex=[str(ROOT)],
    binaries=LLAMA_BINARIES,
    datas=[(str(ROOT / "config.json"), ".")],
    # llama_cpp is only imported inside Brain._load(), so the static analysis
    # would otherwise miss the package and its ggml/llama DLLs.
    hiddenimports=[
        "llama_cpp",
        # Screen control / vision (lazy-imported inside tools).
        "mss",
        "mss.tools",
        "pyautogui",
        "pyscreeze",
        "mouseinfo",
        "pygetwindow",
        "pymsgbox",
        "pyrect",
        "pytweening",
        "pyperclip",
        "PIL",
        "PIL.Image",
        "PIL.ImageGrab",
        "pytesseract",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Javes",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
