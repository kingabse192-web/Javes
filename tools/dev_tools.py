"""Developer and automation tools (Stage 9).

Git inspection, test running, log reading, task scanning and a lightweight
sub-agent fan-out. These are the pieces that let Javes act as a coding and
ops assistant.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

from security.permissions import Risk
from tools.base import Tool

_SANDBOX_ROOT = Path(".").resolve()
_BRAIN = None
_BRAIN_LOCK = threading.Lock()


def set_sandbox_root(path: Path) -> None:
    global _SANDBOX_ROOT
    _SANDBOX_ROOT = Path(path).resolve()


def configure(brain) -> None:
    """Give the dev tools access to the loaded brain for sub-agent work."""
    global _BRAIN
    _BRAIN = brain


def _run(cmd: list[str], cwd: str | None = None, timeout: int = 120) -> dict:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return {"cmd": " ".join(cmd), "returncode": proc.returncode,
            "stdout": proc.stdout[-4000:], "stderr": proc.stderr[-2000:]}


def git_status(repo: str = ".") -> dict:
    return _run(["git", "status", "--short", "--branch"], cwd=str(_inside_sandbox(repo)))


def git_log(repo: str = ".", count: int = 10) -> dict:
    return _run(["git", "log", f"-{count}", "--oneline", "--decorate"],
                cwd=str(_inside_sandbox(repo)))


def git_diff(repo: str = ".", staged: bool = False) -> dict:
    cmd = ["git", "diff"]
    if staged:
        cmd.append("--staged")
    return _run(cmd, cwd=str(_inside_sandbox(repo)))


def _inside_sandbox(path: str) -> Path:
    p = Path(path).expanduser()
    p = (p if p.is_absolute() else _SANDBOX_ROOT / p).resolve()
    try:
        p.relative_to(_SANDBOX_ROOT)
    except ValueError:
        raise PermissionError(f"path outside sandbox: {p}")
    return p


def run_tests(path: str = ".", args: str = "") -> dict:
    # Use the interpreter running Javes so the project venv's pytest is found.
    cmd = [sys.executable, "-m", "pytest", "-q"]
    if args:
        cmd += args.split()
    cmd.append(str(_inside_sandbox(path)))
    return _run(cmd, cwd=str(_SANDBOX_ROOT), timeout=600)


def read_log(path: str, lines: int = 100) -> str:
    p = _inside_sandbox(path)
    if not p.exists():
        return f"log not found: {p}"
    content = p.read_text(encoding="utf-8", errors="ignore").splitlines()
    return "\n".join(content[-lines:])


def find_tasks(directory: str = ".") -> list[dict]:
    """Scan source files for TODO/FIXME/XXX markers (unfinished tasks)."""
    root = _inside_sandbox(directory)
    markers = ("TODO", "FIXME", "XXX", "HACK")
    skip = {".venv", ".git", "__pycache__", "node_modules", ".build",
            ".pytest_cache", "models", "logs"}
    found: list[dict] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix not in {".py", ".js", ".ts", ".go", ".rs", ".md", ".c", ".cpp"}:
            continue
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        if any(part in skip for part in rel.parts):
            continue
        try:
            for i, line in enumerate(path.read_text("utf-8", "ignore").splitlines(), 1):
                if any(m in line for m in markers):
                    found.append({"file": str(rel), "line": i, "text": line.strip()[:200]})
        except OSError:
            continue
    return found[:200]


def service_health(url: str, timeout: int = 10) -> dict:
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return {"url": url, "status": r.status, "ok": r.status < 400}
    except Exception as exc:
        return {"url": url, "ok": False, "error": str(exc)}


def fan_out(tasks: list[str], max_tokens: int = 400) -> dict:
    """Split a complex request across focused sub-agents and merge the answers.

    Each task is handled by the local GGUF model with a narrow "worker" system
    prompt, then the results are merged into one readable answer. The model is
    shared and single-threaded, so calls are serialized with a lock; the value
    here is decomposition and independent focus, not GPU parallelism.
    """
    if isinstance(tasks, str):
        tasks = [tasks]
    cleaned = [str(t).strip() for t in (tasks or []) if str(t).strip()][:8]
    if not cleaned:
        return {"tasks": [], "summary": "No tasks were given."}

    brain = _BRAIN
    if brain is None or not getattr(brain, "loaded", False):
        return {
            "tasks": [
                {"task": t, "agent": f"worker-{i}", "status": "queued",
                 "result": "No language model is loaded, so the worker could not run."}
                for i, t in enumerate(cleaned, 1)
            ],
            "summary": "Tasks were queued, but sub-agents need a loaded GGUF model.",
        }

    workers = []
    for i, task in enumerate(cleaned, 1):
        instruction = (
            "You are worker-%d, a focused sub-agent. Answer only this sub-task as "
            "concisely and concretely as possible. Do not ask questions.\n\n%s" % (i, task)
        )
        try:
            with _BRAIN_LOCK:
                result = brain.generate(instruction, max_tokens=max_tokens)
        except Exception as exc:
            result = f"worker failed: {type(exc).__name__}: {exc}"
        workers.append({
            "task": task,
            "agent": f"worker-{i}",
            "status": "done" if result else "empty",
            "result": (result or "(no answer)").strip()[:4000],
        })

    merged = "\n\n".join(
        f"### {w['task']}\n{w['result']}" for w in workers if w["result"]
    )
    return {"tasks": workers, "summary": merged[:8000]}


def build_dev_tools() -> list[Tool]:
    return [
        Tool("git_status", "Show git status for a repo.", Risk.SAFE, git_status),
        Tool("git_log", "Show recent commits.", Risk.SAFE, git_log),
        Tool("git_diff", "Show uncommitted changes.", Risk.SAFE, git_diff),
        Tool("run_tests", "Run the project test suite with pytest.", Risk.MEDIUM, run_tests),
        Tool("read_log", "Read the tail of a log file.", Risk.SAFE, read_log),
        Tool("find_tasks", "Find TODO/FIXME markers in a codebase.", Risk.SAFE, find_tasks),
        Tool("service_health", "Check whether a service URL is healthy.", Risk.SAFE, service_health),
        Tool("fan_out", "Split a complex request across focused sub-agents and merge their answers.",
             Risk.MEDIUM, fan_out),
    ]
