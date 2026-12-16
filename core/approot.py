"""Where Javes finds its files - from source **and** from a frozen ``.exe``.

A packaged app has two different kinds of location, and mixing them up is the
classic PyInstaller failure: settings written into the temp folder PyInstaller
extracts to, silently gone on the next start.

* **bundle root** - the read-only code and assets that were packed into the
  executable (``sys._MEIPASS`` for a onefile build, the ``_internal`` folder
  for a onedir build). From source this is simply the project folder.
* **data root** - the writable state: ``config.json``, ``logs/``, ``models/``.
  In a frozen build that is the folder holding ``Javes.exe``, so configuration
  and models persist between runs.

Running from source returns the project folder for both, which is exactly what
Javes did before it was packaged, so nothing changes for development or tests.
"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """True when running from a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def bundle_root() -> Path:
    """Read-only files shipped with the application."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", None) or
                    Path(sys.executable).resolve().parent)
    return Path(__file__).resolve().parent.parent


def data_root() -> Path:
    """Writable files that must survive a restart (config, logs, models)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def default_config_path() -> Path:
    """The ``config.json`` Javes should read, wherever it is running from."""
    return data_root() / "config.json"


def seed_config_if_needed(target: Path) -> None:
    """Copy the bundled default config next to the exe on first frozen run.

    Only ever called for the standard config location, so a genuinely missing
    custom config still raises instead of being papered over with defaults.
    """
    if target.is_file():
        return
    source = bundle_root() / "config.json"
    if not source.is_file() or source.resolve() == target.resolve():
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    except OSError:
        # Read-only install location: fall back to the bundled copy instead.
        pass
