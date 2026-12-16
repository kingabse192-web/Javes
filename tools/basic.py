"""Basic tools (Stage 7): time, weather, web search, apps, terminal, files."""

from __future__ import annotations

import json
import platform
import subprocess
import threading
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from security.permissions import Risk
from security.paths import (
    SandboxEscape,
    is_within,
    mkdirs_under,
    open_under,
    unlink_under,
)
from tools import workspace
from tools.base import Tool

# The primary root lives in ``tools.workspace`` so every file tool can share
# one validated root list. This module keeps the old name as a property for
# readability at the call sites below.
def _sandbox_root() -> Path:
    return workspace.primary()


# None = no allowlist configured (documented permissive mode). When set, only
# these exact application names may be launched.
_ALLOWED_APPS: dict[str, str] | None = None


def set_sandbox_root(path: Path) -> None:
    """Set the sandbox root. Also *replaces* the root list (single root)."""
    workspace.set_primary(path)


def add_workspace_root(path: str) -> str:
    """Allow one more filesystem root (the user's own folders)."""
    resolved = workspace.add_root(path)
    return f"allowed root: {resolved}"


def set_app_allowlist(apps: dict[str, str] | None) -> None:
    global _ALLOWED_APPS
    _ALLOWED_APPS = ({str(k).strip().lower(): str(v) for k, v in apps.items()}
                     if apps else None)


def get_time(what: str = "time") -> str:
    now = datetime.now().astimezone()
    if what == "date":
        return now.strftime("%A, %d %B %Y")
    if what == "datetime":
        return now.strftime("%A, %d %B %Y, %I:%M %p %Z")
    return now.strftime("%I:%M %p %Z")


def get_weather(city: str = "") -> dict:
    """Weather via Open-Meteo (no API key). Geocodes the city first."""
    if not city:
        city = "auto"
    if city and city != "auto":
        geo_url = (
            "https://geocoding-api.open-meteo.com/v1/search?"
            + urllib.parse.urlencode({"name": city, "count": 1})
        )
        with urllib.request.urlopen(geo_url, timeout=15) as r:
            geo = json.load(r)
        results = geo.get("results") or []
        if not results:
            return {"error": f"could not find city '{city}'"}
        place = results[0]
        lat, lon = place["latitude"], place["longitude"]
        label = f"{place['name']}, {place.get('country', '')}".strip(", ")
    else:
        try:
            with urllib.request.urlopen("https://ipapi.co/json/", timeout=10) as r:
                info = json.load(r)
            lat, lon = info["latitude"], info["longitude"]
            label = info.get("city", "your location")
        except Exception:
            lat, lon, label = 51.5074, -0.1278, "London (default)"

    url = (
        "https://api.open-meteo.com/v1/forecast?"
        + urllib.parse.urlencode(
            {"latitude": lat, "longitude": lon, "current_weather": "true"}
        )
    )
    with urllib.request.urlopen(url, timeout=15) as r:
        data = json.load(r)
    cw = data.get("current_weather", {})
    return {
        "location": label,
        "temperature_c": cw.get("temperature"),
        "windspeed_kmh": cw.get("windspeed"),
        "summary": f"{cw.get('temperature')}°C with wind {cw.get('windspeed')} km/h in {label}",
    }


def search_web(query: str, max_results: int = 5) -> list[dict]:
    """DuckDuckGo Instant Answer + HTML fallback, no API key required."""
    out: list[dict] = []
    api_error: Exception | None = None
    try:
        api = (
            "https://api.duckduckgo.com/?"
            + urllib.parse.urlencode({"q": query, "format": "json", "no_html": 1})
        )
        with urllib.request.urlopen(api, timeout=15) as r:
            data = json.load(r)
        if data.get("AbstractText"):
            out.append({"title": data.get("Heading", query), "snippet": data["AbstractText"],
                        "url": data.get("AbstractURL", "")})
        for topic in data.get("RelatedTopics", [])[: max(0, max_results - len(out))]:
            if isinstance(topic, dict) and topic.get("Text"):
                out.append({"title": topic["Text"][:60], "snippet": topic["Text"],
                            "url": topic.get("FirstURL", "")})
    except Exception as exc:
        api_error = exc

    if not out:
        try:
            html_url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
            req = urllib.request.Request(html_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                html = r.read().decode("utf-8", "ignore")
            import html as _html
            import re

            for m in re.finditer(r'result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html):
                title = _html.unescape(re.sub("<.*?>", "", m.group(2))).strip()
                if title:
                    out.append({"title": title, "url": m.group(1), "snippet": ""})
                if len(out) >= max_results:
                    break
        except Exception as exc:
            if api_error is None:
                api_error = exc

    if not out and api_error is not None:
        out.append({"error": str(api_error)})
    return out[:max_results]


def has_internet(timeout: int = 6) -> bool:
    """Quick reachability check before doing network work."""
    for probe in ("https://api.duckduckgo.com/?q=test&format=json",
                  "https://api.open-meteo.com/v1/forecast?latitude=0&longitude=0&current_weather=true"):
        try:
            with urllib.request.urlopen(probe, timeout=timeout) as r:
                if r.status == 200:
                    return True
        except Exception:
            continue
    return False


def fetch_url_text(url: str, max_chars: int = 3000) -> str:
    """Download a page and return readable text (tags stripped)."""
    import re

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read(400_000).decode("utf-8", "ignore")
    except Exception as exc:
        return f"(could not load page: {exc})"
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", raw)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


def research_web(query: str, max_results: int = 5) -> dict:
    """Go online, search, and pull the top article's text. Needs permission.

    Returns a structured payload the brain can summarise into "something new".
    """
    if not has_internet():
        return {"online": False, "error": "no internet connection right now"}
    results = [r for r in search_web(query, max_results=max_results) if not r.get("error")]
    if not results:
        return {"online": True, "query": query, "error": "no results found"}
    top = results[0]
    body = fetch_url_text(top.get("url", "")) if top.get("url") else ""
    return {
        "online": True,
        "query": query,
        "headline": top.get("title", ""),
        "snippet": top.get("snippet", ""),
        "source": top.get("url", ""),
        "article": body,
        "other": [{"title": r.get("title", ""), "url": r.get("url", "")} for r in results[1:4]],
    }


_APP_MAP = {
    "notepad": {"windows": "notepad.exe", "linux": "gedit"},
    "calculator": {"windows": "calc.exe", "linux": "gnome-calculator"},
    "browser": {"windows": "start chrome", "linux": "xdg-open https://www.google.com"},
    "explorer": {"windows": "explorer.exe", "linux": "xdg-open ."},
    "terminal": {"windows": "cmd.exe", "linux": "x-terminal-emulator"},
    "code": {"windows": "code", "linux": "code"},
}


def open_app(name: str) -> str:
    key = name.strip().lower()
    if not key:
        return "no application name given"
    if _ALLOWED_APPS is not None and key not in _ALLOWED_APPS:
        raise PermissionError(f"application '{key}' is not allowlisted")
    entry = _APP_MAP.get(key)
    if platform.system() == "Windows":
        if entry:
            subprocess.Popen(entry["windows"], shell=False)
        elif _ALLOWED_APPS is not None:
            subprocess.Popen([_ALLOWED_APPS[key]], shell=False)
        else:
            raise PermissionError(f"application '{key}' has no registered executable")
    else:
        if entry:
            subprocess.Popen(entry["linux"].split(), shell=False)
        elif _ALLOWED_APPS is not None and _ALLOWED_APPS[key]:
            subprocess.Popen([_ALLOWED_APPS[key]], shell=False)
        else:
            raise PermissionError(f"application '{key}' has no registered executable")
    return f"opened {key}"


_PROTECTED_APPS = {"python", "python3", "bash", "sh", "zsh", "javes", "explorer.exe"}


def close_app(name: str) -> str:
    key = name.strip().lower()
    if not key:
        return "no application name given"
    if key in _PROTECTED_APPS:
        return f"refusing to close '{key}' (it could stop Javes or the desktop)"
    if platform.system() == "Windows":
        subprocess.run(["taskkill", "/IM", f"{key}.exe", "/F"], capture_output=True)
    else:
        # Match the exact process name only; never a broad -f pattern that
        # could kill unrelated processes.
        proc = subprocess.run(["pkill", "-x", key], capture_output=True)
        if proc.returncode != 0:
            proc = subprocess.run(["pkill", "-x", f"{key}.exe"], capture_output=True)
    return f"attempted to close {key}"


_ACTIVE_PROCS: set[subprocess.Popen] = set()
_PROC_LOCK = threading.Lock()


def terminate_active_processes() -> int:
    """Kill shell processes started by Javes (Emergency Stop callback)."""
    with _PROC_LOCK:
        procs = list(_ACTIVE_PROCS)
    count = 0
    for proc in procs:
        if proc.poll() is not None:
            continue
        try:
            if platform.system() == "Windows":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                               capture_output=True, timeout=5)
            else:
                proc.terminate()
            count += 1
        except Exception:
            continue
    return count


def _register_stop() -> None:
    from security.emergency import get_emergency_stop

    stop = get_emergency_stop()
    stop.register_callback("shell_processes", terminate_active_processes, timeout=5.0)


def register_process(proc: subprocess.Popen) -> None:
    """Track a shell process so Emergency Stop can kill it."""
    with _PROC_LOCK:
        _ACTIVE_PROCS.add(proc)


def unregister_process(proc: subprocess.Popen) -> None:
    with _PROC_LOCK:
        _ACTIVE_PROCS.discard(proc)


def run_terminal(command: str, timeout: int = 60) -> dict:
    """Run a shell command. Treated as at least medium risk by the policy."""
    _register_stop()
    proc = subprocess.Popen(command, shell=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)
    with _PROC_LOCK:
        _ACTIVE_PROCS.add(proc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        terminate_active_processes()
        stdout, stderr = proc.communicate(timeout=5)
        stderr = (stderr or "") + "\n(command timed out)"
    finally:
        with _PROC_LOCK:
            _ACTIVE_PROCS.discard(proc)
    return {
        "command": command,
        "returncode": proc.returncode,
        "stdout": (stdout or "")[-4000:],
        "stderr": (stderr or "")[-2000:],
    }


def _safe_path(path: str) -> Path:
    """Resolve a path inside the workspace (no symlink escape)."""
    return workspace.resolve(path)


def _root_for(path: Path) -> Path:
    """Which allowed root owns this already-validated path."""
    root = workspace.pick(path)
    if root is None:
        raise PermissionError(f"path outside sandbox: {path}")
    return root


def read_file(path: str, max_bytes: int = 200_000) -> str:
    """Read through a race-resistant, no-follow open inside the workspace."""
    target = _safe_path(path)
    try:
        with open_under(_root_for(target), target, "rb") as f:
            data = f.read(max_bytes)
    except SandboxEscape as exc:
        raise PermissionError(str(exc)) from exc
    except OSError as exc:
        # Same friendly wording as tools/system_access.py, so a missing file
        # reads "no such file or directory: <path>" rather than leaking a raw
        # FileNotFoundError with an errno in it.
        raise workspace.os_error(exc, target) from exc
    return data.decode("utf-8", "ignore")


def write_file(path: str, content: str, append: bool = False) -> str:
    # Validate first: a path outside every root must fail before anything on
    # disk is created, and the message must keep saying "outside sandbox".
    target = _safe_path(path)
    root = _root_for(target)
    try:
        mkdirs_under(root, target)
        mode = "ab" if append else "wb"
        with open_under(root, target, mode) as f:
            f.write(content.encode("utf-8"))
    except SandboxEscape as exc:
        raise PermissionError(str(exc)) from exc
    return f"{'appended to' if append else 'wrote'} {target} ({len(content)} chars)"


def list_dir(path: str = ".") -> list[str]:
    p = _safe_path(path)
    return sorted(str(x.relative_to(p)) for x in p.iterdir())


def delete_file(path: str) -> str:
    """Delete one regular file inside the workspace. Directories are refused."""
    p = _safe_path(path)
    if not p.exists():
        return f"file not found: {p}"
    if p.is_dir():
        return f"refusing to delete directory: {p} (delete files individually)"
    try:
        return f"deleted {unlink_under(_root_for(p), p)}"
    except SandboxEscape as exc:
        raise PermissionError(str(exc)) from exc


def build_basic_tools() -> list[Tool]:
    return [
        Tool("get_time", "Get the current time, date or both.", Risk.SAFE, get_time),
        Tool("get_weather", "Get current weather for a city or your location.", Risk.SAFE, get_weather),
        Tool("search_web", "Search the web and return top results.", Risk.SAFE, search_web),
        Tool("research_web", "Go online to research a topic or find something new "
             "(news, latest facts). Needs internet permission.", Risk.MEDIUM, research_web),
        Tool("open_app", "Open a desktop application by name.", Risk.SAFE, open_app),
        Tool("close_app", "Close a running application by name.", Risk.MEDIUM, close_app),
        Tool("run_terminal", "Run a shell command and capture output.", Risk.MEDIUM, run_terminal),
        Tool("read_file", "Read a text file inside the sandbox.", Risk.SAFE, read_file),
        Tool("write_file", "Write or append to a file inside the sandbox.", Risk.MEDIUM, write_file),
        Tool("list_dir", "List files in a sandbox directory.", Risk.SAFE, list_dir),
        Tool("delete_file", "Delete a file inside the sandbox (needs approval).",
             Risk.DANGEROUS, delete_file),
    ]
