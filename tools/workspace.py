"""Allowed filesystem roots for the file and terminal tools.

Javes used to have exactly one sandbox root - the project folder - so every
file tool refused to touch anything the user actually cared about. The file
tools now work across *several* roots, which is what "full access to my
files" means in practice, while still refusing everything outside them.

Two rules keep this honest:

* **Every path is validated before it is touched**, by
  ``security.paths.is_within``, which is the same race-resistant check the
  original single-root sandbox used. This module never opens a file itself;
  it only decides *which root* a path belongs to.
* **Setting the primary root replaces the whole list.** Relative paths
  resolve against the primary root, and ``set_primary`` is what the sandbox
  tests call - so a test that points the sandbox at a temp folder still gets
  exactly one root and an escape is still an escape.

System directories are not roots by default. ``C:\\Windows``,
``C:\\Program Files``, ``/etc`` and friends are additionally escalated to a
confirmation prompt by ``security.permissions.PermissionPolicy.classify`` if
a caller ever asks for them.
"""

from __future__ import annotations

import os
from pathlib import Path

from security.paths import is_within

_PRIMARY: Path = Path(".").resolve()
_ROOTS: list[Path] = [_PRIMARY]


def _norm(path: str | Path) -> Path:
    """Expand ``~`` and resolve symlinks without requiring existence."""
    return Path(os.path.abspath(str(Path(path).expanduser())))


def set_primary(path: str | Path) -> Path:
    """Set the primary root **and** make it the only root.

    Returns the resolved root. Callers rely on this clearing any previously
    added roots: a single-root sandbox must stay a single-root sandbox.
    """
    global _PRIMARY, _ROOTS
    resolved = _norm(path)
    _PRIMARY = resolved
    _ROOTS = [resolved]
    return resolved


def add_root(path: str | Path) -> Path:
    """Allow one more root. Returns it resolved. Duplicate adds are no-ops."""
    global _ROOTS
    resolved = _norm(path)
    if resolved not in _ROOTS:
        _ROOTS.append(resolved)
    return resolved


def set_roots(paths: list[str | Path]) -> list[Path]:
    """Replace the root list wholesale. Empty input keeps the primary root."""
    global _ROOTS
    if not paths:
        _ROOTS = [_PRIMARY]
        return list(_ROOTS)
    _ROOTS = [_norm(p) for p in paths]
    if _PRIMARY not in _ROOTS:
        _ROOTS.insert(0, _PRIMARY)
    return list(_ROOTS)


def primary() -> Path:
    return _PRIMARY


def roots() -> list[Path]:
    """A copy, so callers cannot mutate the live list."""
    return list(_ROOTS)


def pick(path: str | Path) -> Path | None:
    """Return the root containing ``path``, or ``None`` if no root does."""
    resolved = _norm(path)
    for root in _ROOTS:
        if is_within(resolved, root):
            return root
    return None


def resolve(path: str | Path) -> Path:
    """Resolve ``path`` and require it to sit inside an allowed root.

    Relative paths resolve against the primary root, which is the behaviour
    every file tool had when there was only one root.

    Raises:
        PermissionError: the path (or the symlink it follows) escapes every
            allowed root. The message keeps the ``outside sandbox`` wording
            the existing tests assert on.
    """
    requested = Path(path).expanduser()
    if not requested.is_absolute():
        requested = _PRIMARY / requested
    resolved = _norm(requested)
    if pick(resolved) is None:
        raise PermissionError(f"path outside sandbox: {resolved}")
    # A symlink may sit inside a root while pointing out of all of them.
    try:
        real = Path(os.path.realpath(str(resolved)))
    except OSError:  # pragma: no cover - realpath rarely fails
        real = resolved
    if real != resolved and pick(real) is None:
        raise PermissionError(f"symlink escapes sandbox: {resolved} -> {real}")
    return resolved


def os_error(exc: OSError, path: str | Path) -> OSError:
    """Turn a raw ``OSError`` into a message a person can act on.

    Every file tool reports the same failures the same way, so a missing file
    reads ``no such file or directory: <path>`` whether it was reached through
    ``read_file``, ``edit_file`` or ``delete_dir`` - instead of leaking a raw
    ``FileNotFoundError: [Errno 2] ...`` from one code path and a friendly
    message from another.
    """
    import errno

    where = str(path)
    code = getattr(exc, "errno", None)
    if code == errno.ENOENT:
        return FileNotFoundError(f"no such file or directory: {where}")
    if code in (errno.EACCES, errno.EPERM):
        return PermissionError(f"permission denied: {where}")
    if code == errno.ENOTDIR:
        return NotADirectoryError(f"not a directory: {where}")
    if code == errno.EISDIR:
        return IsADirectoryError(f"is a directory: {where}")
    if code == errno.ENOTEMPTY:
        return OSError(f"directory not empty: {where}")
    if code == errno.EXDEV:
        return OSError(f"cross-device move not supported: {where}")
    detail = getattr(exc, "strerror", None) or str(exc)
    return OSError(f"{detail}: {where}")


def describe() -> dict:
    """Where the roots currently are, for ``--check`` and the HUD."""
    return {"primary": str(_PRIMARY), "roots": [str(r) for r in _ROOTS]}
