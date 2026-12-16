"""Javes configuration loader.

Reads config.json from the project root, applies environment overrides, and
exposes a single immutable-ish settings object. Works on Windows and Linux.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from core.approot import data_root, seed_config_if_needed

# From source this is the project folder; from a frozen .exe it is the folder
# holding Javes.exe, so settings are written next to the app instead of into
# PyInstaller's temporary extraction directory.
ROOT = data_root()
CONFIG_PATH = ROOT / "config.json"


class Config:
    def __init__(self, data: dict[str, Any], root: Path):
        self._data = data
        self.root = root

    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in path.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node

    def set(self, path: str, value: Any) -> None:
        parts = path.split(".")
        node = self._data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def abspath(self, path: str) -> Path:
        p = Path(path)
        return p if p.is_absolute() else (self.root / p)

    def save(self) -> None:
        CONFIG_PATH.write_text(json.dumps(self._data, indent=2), encoding="utf-8")

    def as_dict(self) -> dict[str, Any]:
        return self._data


_ENV_OVERRIDES = {
    "JAVES_MODEL_PATH": "brain.model_path",
    "JAVES_TELEGRAM_TOKEN": "telegram.token",
    "JAVES_EMAIL_PASSWORD": "email.password",
    "JAVES_META_TOKEN": "ads.meta_access_token",
}


def load_config(path: Path | str | None = None) -> Config:
    cfg_path = Path(path) if path else CONFIG_PATH
    if not cfg_path.is_file() and (path is None or Path(path) == CONFIG_PATH):
        # First run of a frozen .exe: put the bundled default config next to
        # Javes.exe. Only the standard location is seeded, so a genuinely
        # missing custom config still raises instead of being hidden.
        seed_config_if_needed(cfg_path)
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    for env_key, cfg_path_key in _ENV_OVERRIDES.items():
        if os.environ.get(env_key):
            parts = cfg_path_key.split(".")
            node = data
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = os.environ[env_key]
    return Config(data, ROOT)
