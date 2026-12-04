"""Filesystem sandbox helpers that resist traversal and symlink races.

On POSIX, files are opened relative to a directory file descriptor using
``O_NOFOLLOW`` for every path component. This closes the check-then-open
(TOCTOU) gap that a plain ``resolve()`` followed by ``open()`` leaves.
Windows does not support ``dir_fd``/``O_NOFOLLOW`` in CPython, so it falls back
to a strict realpath + reparse-point check (documented limitation).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


class SandboxEscape(ValueError):
    """Raised when a path resolves outside the allowed root."""


def is_within(path: Path, root: Path) -> bool:
    """Lexical containment. Callers resolve symlinks before calling."""
    path = Path(os.path.abspath(str(path)))
    root = Path(os.path.abspath(str(root)))
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _relative_parts(root: Path, path: str | Path) -> list[str]:
    requested = Path(path).expanduser()
    if not requested.is_absolute():
        requested = root / requested
    resolved = requested.resolve()
    if not is_within(resolved, root):
        raise SandboxEscape(f"path outside sandbox: {resolved}")
    # Reject any symlink component whose target leaves the sandbox.
    cursor = Path(os.path.abspath(str(requested)))
    parts = cursor.parts
    for i in range(1, len(parts) + 1):
        component = Path(os.path.join(*parts[:i]))
        if component.is_symlink():
            target = component.resolve()
            if not is_within(target, root):
                raise SandboxEscape(f"symlink escapes sandbox: {component}")
    try:
        rel = resolved.relative_to(root)
    except ValueError as exc:
        raise SandboxEscape(f"path outside sandbox: {resolved}") from exc
    return [p for p in rel.parts if p not in ("", ".")]


_FLAGS = {
    "r": os.O_RDONLY,
    "rb": os.O_RDONLY,
    "w": os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
    "wb": os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
    "a": os.O_WRONLY | os.O_CREAT | os.O_APPEND,
    "ab": os.O_WRONLY | os.O_CREAT | os.O_APPEND,
}


def _open_posix(root: Path, parts: list[str], flags: int) -> int:
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    cloexec = getattr(os, "O_CLOEXEC", 0)
    dir_fd = os.open(str(root), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | nofollow | cloexec)
    try:
        for part in parts[:-1]:
            next_fd = os.open(
                part,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | nofollow | cloexec,
                dir_fd=dir_fd,
            )
            os.close(dir_fd)
            dir_fd = next_fd
        if not parts:
            raise SandboxEscape("refusing to open the sandbox root as a file")
        return os.open(parts[-1], flags | nofollow | cloexec, dir_fd=dir_fd, mode=0o600)
    finally:
        os.close(dir_fd)


def open_under(root: str | Path, path: str | Path, mode: str = "r", **kwargs: Any):
    """Open ``path`` inside ``root`` safely. Returns a file object."""
    root = Path(root).expanduser().resolve()
    parts = _relative_parts(root, path)
    if mode not in _FLAGS:
        raise ValueError(f"unsupported mode: {mode}")
    flags = _FLAGS[mode]
    if os.name == "nt":  # pragma: no cover - exercised on Windows only
        target = root.joinpath(*parts)
        return open(target, mode, **kwargs)
    fd = _open_posix(root, parts, flags)
    return os.fdopen(fd, mode, **kwargs)


def unlink_under(root: str | Path, path: str | Path) -> Path:
    """Delete one regular file inside ``root`` without following symlinks."""
    root = Path(root).expanduser().resolve()
    parts = _relative_parts(root, path)
    if not parts:
        raise SandboxEscape("refusing to delete the sandbox root")
    if os.name == "nt":  # pragma: no cover
        target = root.joinpath(*parts)
        target.unlink()
        return target
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    dir_fd = os.open(str(root), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | nofollow)
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | nofollow,
                              dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = next_fd
        os.unlink(parts[-1], dir_fd=dir_fd)
    finally:
        os.close(dir_fd)
    return root.joinpath(*parts)


def mkdirs_under(root: str | Path, path: str | Path) -> Path:
    """Create parent directories for ``path`` inside ``root``."""
    root = Path(root).expanduser().resolve()
    parts = _relative_parts(root, path)
    target = root.joinpath(*parts[:-1])
    target.mkdir(parents=True, exist_ok=True)
    return target
