"""Full local file-system and shell access for the assistant.

What this adds on top of the original sandbox tools:

======================  ==================================================
operation               tool
======================  ==================================================
create folder           ``create_folder``
read / write            ``read_file`` / ``write_file`` (now multi-root)
edit in place           ``edit_file``
rename / move / copy    ``rename_path`` / ``move_path`` / ``copy_path``
search                  ``search_files``
open in default app     ``open_path``
delete folder           ``delete_dir``  (files stay on ``delete_file``)
run a shell command     ``run_shell``  (cmd / powershell / bash)
widen the workspace     ``allow_root``
======================  ==================================================

Safety model - none of this bypasses anything that was already there:

* **Every path** goes through ``tools.workspace.resolve``, which is built on
  ``security.paths.is_within`` and additionally rejects a symlink whose target
  leaves the workspace. Nothing here opens a path directly.
* **Destructive operations are declared dangerous** - ``delete_dir``,
  ``move_path``, ``rename_path`` and ``allow_root`` are ``Risk.DANGEROUS``,
  so ``security.permissions`` asks a human before they run.
* **Dangerous shell commands escalate by content**: ``run_shell`` passes its
  argument as ``command``, and ``PermissionPolicy.classify`` already inspects
  that field - ``rm -rf``, ``dd``, ``sudo``, ``shutdown``, shell
  metacharacters such as ``;`` and ``|``, and ``C:\\Windows`` paths all
  escalate to a confirmation prompt on their own.
* **Failures are reported as failures**: ``ENOENT`` becomes
  "no such file or directory", ``EACCES`` becomes "permission denied", a
  non-directory becomes "not a directory". The tool returns ``ok=False`` with
  that message rather than raising through the router or inventing a result.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from security.permissions import Risk
from tools import basic, workspace
from tools.base import Tool

# Directories that make a recursive walk pointless or expensive.
_SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv",
              "venv", ".tox", ".mypy_cache", ".pytest_cache", ".cache",
              "dist", "build", ".uv-cache"}

# Windows destruction that security/permissions.py does not classify (no
# `del` keyword in its frozen DANGEROUS_KEYWORDS set). See _guard_destructive.
_WINDOWS_DESTRUCTIVE = (
    re.compile(r"(^|[\s;&|])(del|erase|rd|rmdir)\s", re.I),
    re.compile(r"\bRemove-Item\b", re.I),
    re.compile(r"\b(Stop-Computer|Restart-Computer)\b", re.I),
    re.compile(r"\bdiskpart\b", re.I),
    re.compile(r"\breg(\.exe)?\s+delete\b", re.I),
    re.compile(r"\bRemove-ItemProperty\b", re.I),
)


def _os_error(exc: OSError, path: str) -> OSError:
    """Turn a raw OSError into a message a person can act on.

    Delegates to ``tools.workspace.os_error`` so every file tool - including
    ``read_file`` in ``tools/basic.py`` - reports ENOENT, EACCES, ENOTDIR and
    friends with exactly the same wording.
    """
    return workspace.os_error(exc, path)


def _require_dir(path: str) -> Path:
    target = workspace.resolve(path)
    if not target.exists():
        raise FileNotFoundError(f"no such file or directory: {target}")
    if not target.is_dir():
        raise NotADirectoryError(f"not a directory: {target}")
    return target


def _require_file(path: str) -> Path:
    target = workspace.resolve(path)
    if not target.exists():
        raise FileNotFoundError(f"no such file or directory: {target}")
    if target.is_dir():
        raise IsADirectoryError(f"is a directory: {target} (use delete_dir or list_dir)")
    return target


# --------------------------------------------------------------------- files


def create_folder(path: str) -> str:
    """Create a folder and any missing parents."""
    target = workspace.resolve(path)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise _os_error(exc, str(target)) from exc
    if not target.is_dir():
        raise NotADirectoryError(f"not a directory: {target}")
    return f"created folder {target}"


def edit_file(path: str, old_text: str, new_text: str,
              replace_all: bool = False) -> str:
    """Replace ``old_text`` with ``new_text`` inside an existing text file.

    Refuses to guess: if the text is missing, or appears more than once when
    ``replace_all`` is false, nothing is written and the message says why.
    """
    if not old_text:
        raise ValueError("old_text must not be empty (that would overwrite the file)")
    target = _require_file(path)
    try:
        original = target.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"not a UTF-8 text file: {target}") from exc
    except OSError as exc:
        raise _os_error(exc, str(target)) from exc

    count = original.count(old_text)
    if count == 0:
        raise ValueError(f"old_text not found in {target}; nothing changed")
    if count > 1 and not replace_all:
        raise ValueError(
            f"old_text occurs {count} times in {target}; pass replace_all=true "
            f"or include more surrounding text to make it unique")
    updated = (original.replace(old_text, new_text) if replace_all
               else original.replace(old_text, new_text, 1))
    try:
        target.write_text(updated, encoding="utf-8")
    except OSError as exc:
        raise _os_error(exc, str(target)) from exc
    made = count if replace_all else 1
    return f"edited {target} ({made} replacement{'s' if made != 1 else ''})"


def rename_path(path: str, new_name: str) -> str:
    """Rename a file or folder, staying inside the same parent directory."""
    src = workspace.resolve(path)
    if not src.exists():
        raise FileNotFoundError(f"no such file or directory: {src}")
    # A bare name renames in place; anything else is treated as a destination
    # and must still land inside an allowed root.
    dest = (src.parent / new_name) if not os.path.isabs(str(new_name)) \
        else workspace.resolve(new_name)
    dest = workspace.resolve(dest)
    if dest == src:
        return f"unchanged: {src} (new name is identical)"
    if dest.exists():
        raise FileExistsError(f"destination already exists: {dest}")
    try:
        src.rename(dest)
    except OSError as exc:
        raise _os_error(exc, str(src)) from exc
    return f"renamed {src} -> {dest}"


def move_path(src_path: str, dst_path: str) -> str:
    """Move a file or folder to a new location (both ends must be allowed)."""
    src = workspace.resolve(src_path)
    if not src.exists():
        raise FileNotFoundError(f"no such file or directory: {src}")
    dest = workspace.resolve(dst_path)
    if dest == src:
        return f"unchanged: {src} (source and destination are the same)"
    if dest.exists() and dest.is_dir() and src.is_dir():
        dest = dest / src.name
        dest = workspace.resolve(dest)
    if dest.exists():
        raise FileExistsError(f"destination already exists: {dest}")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise _os_error(exc, str(dest.parent)) from exc
    try:
        shutil.move(str(src), str(dest))
    except OSError as exc:
        raise _os_error(exc, str(src)) from exc
    return f"moved {src} -> {dest}"


def copy_path(src_path: str, dst_path: str, recursive: bool = False) -> str:
    """Copy a file, or a folder when ``recursive`` is true."""
    src = workspace.resolve(src_path)
    if not src.exists():
        raise FileNotFoundError(f"no such file or directory: {src}")
    dest = workspace.resolve(dst_path)
    if dest.exists() and dest.is_dir() and src.is_dir():
        dest = workspace.resolve(dest / src.name)
    # Raised before the try: IsADirectoryError *is* an OSError, so raising it
    # inside would be caught by the handler below and re-wrapped as a raw
    # OSError, losing the actionable message.
    if src.is_dir() and not recursive:
        raise IsADirectoryError(
            f"{src} is a folder; pass recursive=true to copy it")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dest, dirs_exist_ok=False)
        else:
            shutil.copy2(src, dest)
    except OSError as exc:
        raise _os_error(exc, str(src)) from exc
    return f"copied {src} -> {dest}"


def delete_dir(path: str, recursive: bool = True) -> str:
    """Delete a folder. DANGEROUS - always asks a human first.

    Refuses to remove a workspace root, so the assistant cannot delete the
    very directory it is allowed to work in.
    """
    target = workspace.resolve(path)
    if not target.exists():
        raise FileNotFoundError(f"no such file or directory: {target}")
    if not target.is_dir():
        raise NotADirectoryError(
            f"not a directory: {target} (use delete_file for a single file)")
    if target in workspace.roots():
        raise PermissionError(f"refusing to delete a workspace root: {target}")
    try:
        if recursive:
            shutil.rmtree(target)
        else:
            target.rmdir()
    except OSError as exc:
        raise _os_error(exc, str(target)) from exc
    return f"deleted folder {target}"


def search_files(pattern: str, root: str = ".", max_results: int = 50) -> list[str]:
    """Find files whose name matches a glob pattern (e.g. ``*.py``)."""
    if not pattern or not str(pattern).strip():
        raise ValueError("pattern is required, e.g. '*.py' or 'README*'")
    base = _require_dir(root)
    limit = max(1, min(int(max_results or 50), 500))
    hits: list[str] = []
    try:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            rel_dir = Path(dirpath).relative_to(base)
            for name in filenames:
                if Path(name).match(pattern):
                    hits.append(str(rel_dir / name) if str(rel_dir) != "."
                                else name)
                    if len(hits) >= limit:
                        return sorted(hits)
    except PermissionError as exc:
        if not hits:
            raise PermissionError(f"permission denied: {base}") from exc
    return sorted(hits)


def open_path(path: str) -> str:
    """Open a file or folder with the operating system's default application."""
    target = workspace.resolve(path)
    if not target.exists():
        raise FileNotFoundError(f"no such file or directory: {target}")
    system = platform.system()
    try:
        if system == "Windows":
            os.startfile(str(target))  # type: ignore[attr-defined]  # noqa: S606
        elif system == "Darwin":
            subprocess.Popen(["open", str(target)])
        else:
            opener = shutil.which("xdg-open")
            if not opener:
                raise OSError("xdg-open is not installed")
            subprocess.Popen([opener, str(target)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise _os_error(exc, str(target)) from exc
    return f"opened {target}"


def allow_root(path: str) -> str:
    """Allow Javes to work in another folder (e.g. your Documents). DANGEROUS."""
    target = workspace.resolve(path)
    if not target.exists():
        raise FileNotFoundError(f"no such file or directory: {target}")
    if not target.is_dir():
        raise NotADirectoryError(f"not a directory: {target}")
    basic.add_workspace_root(str(target))
    return f"allowed root {target}; roots now: " + ", ".join(
        str(r) for r in workspace.roots())


# --------------------------------------------------------------------- shell

_SHELL_ALIASES = {
    "cmd": "cmd", "cmd.exe": "cmd", "command": "cmd", "dos": "cmd",
    "powershell": "powershell", "powershell.exe": "powershell", "ps": "powershell",
    "pwsh": "powershell", "pwsh.exe": "powershell",
    "bash": "bash", "sh": "sh", "zsh": "zsh", "shell": "bash",
    "auto": "auto", "": "auto",
}


def _shell_invocation(shell: str) -> tuple[str, list[str]]:
    """Pick the executable and its flag prefix for the requested shell."""
    system = platform.system()
    key = _SHELL_ALIASES.get(str(shell or "auto").strip().lower())
    if key is None:
        raise ValueError(
            f"unknown shell '{shell}' (use auto, cmd, powershell or bash)")
    if key == "auto":
        key = "cmd" if system == "Windows" else "bash"

    if key == "cmd":
        if system != "Windows":
            raise ValueError("cmd is only available on Windows")
        return "cmd.exe", ["/d", "/s", "/c"]
    if key == "powershell":
        if system != "Windows":
            raise ValueError("powershell is only available on Windows")
        return "powershell.exe", ["-NoProfile", "-NonInteractive",
                                 "-ExecutionPolicy", "Bypass", "-Command"]
    if system == "Windows" and key in ("bash", "sh", "zsh"):
        found = shutil.which(key) or shutil.which(f"{key}.exe")
        if not found:
            raise ValueError(
                f"{key} is not installed on this machine; use shell='cmd' "
                f"or shell='powershell'")
        return found, ["-c"]
    found = shutil.which(key) or ("/bin/sh" if key == "sh" else None)
    if not found:
        raise ValueError(f"{key} was not found on PATH")
    return found, ["-c"]


def _kill(proc: subprocess.Popen) -> None:
    try:
        if platform.system() == "Windows":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=5)
        else:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
    except Exception:
        pass


def run_shell(command: str, shell: str = "auto", timeout: int = 120,
              cwd: str = "", on_line=None) -> dict:
    """Run a real shell command and capture stdout and stderr separately.

    ``on_line(stream, text)``, when given, is called for every line as it is
    produced - that is what feeds live output to the HUD. The returned dict
    always carries the complete ``stdout`` and ``stderr`` regardless.
    """
    if not str(command or "").strip():
        raise ValueError("command must not be empty")
    _guard_destructive(command)
    return _execute(command, shell=shell, timeout=timeout, cwd=cwd,
                    on_line=on_line)


def run_dangerous_shell(command: str, shell: str = "auto", timeout: int = 120,
                        cwd: str = "") -> dict:
    """Same as ``run_shell`` but always confirmation-gated (Risk.DANGEROUS).

    This is the escape hatch for commands the shared keyword policy does not
    recognise: because ``security/permissions.py`` is frozen for review, a
    Windows-only destructive command such as ``del`` cannot be added to its
    keyword list, so ``run_shell`` refuses it and this tool runs it after a
    human has explicitly approved the call.
    """
    if not str(command or "").strip():
        raise ValueError("command must not be empty")
    return _execute(command, shell=shell, timeout=timeout, cwd=cwd)


def stream_shell(command: str, shell: str = "auto", timeout: int = 120,
                 cwd: str = "", on_line=None) -> dict:
    """Live-output variant used by the HUD. Same guard as ``run_shell``."""
    if not str(command or "").strip():
        raise ValueError("command must not be empty")
    _guard_destructive(command)
    return _execute(command, shell=shell, timeout=timeout, cwd=cwd,
                    on_line=on_line)


def _guard_destructive(command: str) -> None:
    """Refuse destructive commands the shared policy does not cover.

    ``security/permissions.py`` already escalates ``rm -rf``, ``sudo``,
    ``shutdown``, ``format``, ``dd`` and shell metacharacters - those reach
    its confirmation prompt and need no help here. What it does *not* know
    about is Windows-specific destruction (``del``, ``rd``, ``Remove-Item``,
    ``diskpart``, ``reg delete``) because its keyword set has no ``del`` and
    the file is held for review. Rather than run them silently, refuse and
    point at the tool that does ask.
    """
    if platform.system() != "Windows":
        return
    for pattern in _WINDOWS_DESTRUCTIVE:
        if pattern.search(command):
            raise PermissionError(
                f"refusing to run a destructive command via run_shell: "
                f"{command.strip()!r}. Use run_dangerous_shell (which asks "
                f"for confirmation first), or delete_file/delete_dir.")


def _execute(command: str, *, shell: str = "auto", timeout: int = 120,
             cwd: str = "", on_line=None) -> dict:
    if not str(command or "").strip():
        raise ValueError("command must not be empty")
    exe, prefix = _shell_invocation(shell)
    resolved_exe = shutil.which(exe) or exe
    if not shutil.which(exe) and not Path(resolved_exe).exists():
        raise ValueError(f"shell executable not found: {exe}")

    workdir = workspace.resolve(cwd) if str(cwd or "").strip() \
        else workspace.primary()
    if not workdir.exists():
        raise FileNotFoundError(f"no such file or directory: {workdir}")
    if not workdir.is_dir():
        raise NotADirectoryError(f"not a directory: {workdir}")

    basic._register_stop()
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            [resolved_exe, *prefix, command],
            cwd=str(workdir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        raise _os_error(exc, resolved_exe) from exc

    basic.register_process(proc)
    out_lines: list[str] = []
    err_lines: list[str] = []

    def pump(stream, tag: str, sink: list[str]) -> None:
        try:
            for line in iter(stream.readline, ""):
                sink.append(line)
                if on_line is not None:
                    try:
                        on_line(tag, line)
                    except Exception:
                        pass  # a broken UI callback must not kill the command
        finally:
            try:
                stream.close()
            except Exception:
                pass

    readers = [
        threading.Thread(target=pump, args=(proc.stdout, "stdout", out_lines),
                         daemon=True),
        threading.Thread(target=pump, args=(proc.stderr, "stderr", err_lines),
                         daemon=True),
    ]
    for thread in readers:
        thread.start()

    timed_out = False
    try:
        proc.wait(timeout=max(1, int(timeout)))
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill(proc)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    finally:
        basic.unregister_process(proc)
    for thread in readers:
        thread.join(timeout=5)

    stdout = "".join(out_lines)
    stderr = "".join(err_lines)
    if timed_out:
        stderr = (stderr + f"\n(command timed out after {timeout}s)").strip() + "\n"

    return {
        "command": command,
        "shell": exe,
        "cwd": str(workdir),
        "returncode": proc.returncode,
        "timed_out": timed_out,
        "duration_s": round(time.monotonic() - started, 3),
        "stdout": stdout[-8000:],
        "stderr": stderr[-4000:],
        "stdout_lines": len(out_lines),
        "stderr_lines": len(err_lines),
    }


# --------------------------------------------------------------- registration


def build_system_access_tools() -> list[Tool]:
    return [
        Tool("create_folder", "Create a folder (and missing parents) in an "
             "allowed location.", Risk.MEDIUM, create_folder),
        Tool("edit_file", "Replace text inside an existing file. Fails "
             "loudly if the text is missing or ambiguous.",
             Risk.MEDIUM, edit_file),
        Tool("rename_path", "Rename a file or folder. DANGEROUS - asks for "
             "confirmation.", Risk.DANGEROUS, rename_path),
        Tool("move_path", "Move a file or folder elsewhere. DANGEROUS - asks "
             "for confirmation.", Risk.DANGEROUS, move_path),
        Tool("copy_path", "Copy a file, or a folder when recursive is true.",
             Risk.MEDIUM, copy_path),
        Tool("delete_dir", "Delete a folder. DANGEROUS - always asks for "
             "confirmation first.", Risk.DANGEROUS, delete_dir),
        Tool("search_files", "Find files by name pattern (e.g. '*.py') inside "
             "an allowed folder.", Risk.SAFE, search_files),
        Tool("open_path", "Open a file or folder with the default "
             "application.", Risk.MEDIUM, open_path),
        Tool("allow_root", "Allow Javes to work in another folder. DANGEROUS "
             "- asks for confirmation.", Risk.DANGEROUS, allow_root),
        Tool("run_shell", "Run a real shell command (auto, cmd, powershell or "
             "bash) and return stdout, stderr and the exit code. Dangerous "
             "commands require confirmation.", Risk.MEDIUM, run_shell),
        Tool("run_dangerous_shell", "Run a shell command that is known to be "
             "destructive. DANGEROUS - always asks for confirmation first.",
             Risk.DANGEROUS, run_dangerous_shell),
    ]
