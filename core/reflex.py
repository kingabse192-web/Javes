"""Reflex layer: deterministic real-work actions.

Small local models (e.g. a 1B GGUF on a 4 GB machine) often *describe* an
action instead of calling a tool. This module recognises clear imperative
commands and turns them into guaranteed tool calls, so Javes can actually get
work done regardless of model quality.

For content-producing tasks (writing a web page, a script...), the plan is:
    reflex detects the target file  ->  the model GENERATES the content
    ->  write_file is called deterministically.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

# ----------------------------------------------------------------------------
# arithmetic ("what is 17 times 23 plus 100")
# ----------------------------------------------------------------------------
_WORD_OPS = [
    (r"\bplus\b|\band\b", "+"),
    (r"\bminus\b", "-"),
    (r"\bto the power of\b|\braised to the power of\b", "**"),
    (r"\btimes\b|\bmultiplied by\b|\bx\b", "*"),
    (r"\bdivided by\b|\bover\b", "/"),
    (r"\bmodulo\b|\bmod\b", "%"),
]
_CALC_HINT = re.compile(r"\b(what is|what's|calculate|compute|solve|evaluate|=)\b", re.I)
_NUMERIC = re.compile(r"^[\d\s+\-*/%().,]+$")


def _to_expr(text: str) -> str | None:
    expr = text.lower()
    expr = re.sub(r"\b(what is|what's|calculate|compute|solve|evaluate|please|the answer to)\b", " ", expr)
    expr = expr.replace("^", "**")
    for pat, op in _WORD_OPS:
        expr = re.sub(pat, f" {op} ", expr)
    expr = expr.replace(",", "")
    expr = re.sub(r"[^0-9+\-*/%().\s]", " ", expr)
    expr = re.sub(r"\s+", " ", expr).strip()
    return expr or None


def _safe_eval(expr: str) -> float | None:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant,
               ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod,
               ast.FloorDiv, ast.USub, ast.UAdd, ast.Load)
    for node in ast.walk(tree):
        if not isinstance(node, allowed):
            return None
    try:
        return eval(compile(tree, "<calc>", "eval"), {"__builtins__": {}}, {})
    except Exception:
        return None


def calc(text: str) -> str | None:
    if not _CALC_HINT.search(text) and not _NUMERIC.match(text.strip()):
        return None
    expr = _to_expr(text)
    if not expr or not re.search(r"\d", expr) or not re.search(r"[+\-*/%]", expr):
        return None
    value = _safe_eval(expr)
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return f"{expr.strip()} = {value}"


# ----------------------------------------------------------------------------
# file intents
# ----------------------------------------------------------------------------
_FILENAME = r"['\"]?([\w][\w./\\-]*\.(?:html?|css|js|py|md|txt|json|csv|sh|bat|ts|tsx|jsx|java|c|cpp|go|rs|rb|php|sql|yml|yaml|xml|ini|cfg|toml))['\"]?"

_WRITE_PATTERNS = [
    re.compile(r"\b(?:write|save|create|make|generate|build)\b.*?\b(?:file|page|website|web page|script|program|document)\b.*?" + _FILENAME, re.I),
    re.compile(r"\b(?:write|save|create|make|generate|build)\b\s+(?:a\s+|an\s+|the\s+)?(?:file\s+(?:called|named)\s+)?" + _FILENAME, re.I),
    re.compile(r"\b(?:write|save)\b.*?\bto\s+(?:the\s+file\s+)?" + _FILENAME, re.I),
]

_READ_PATTERNS = [
    re.compile(r"\b(?:read|open|show|cat|display)\b.*?\bfile\s+(?:called\s+|named\s+)?" + _FILENAME, re.I),
    re.compile(r"\b(?:read|cat)\b\s+" + _FILENAME, re.I),
]

_LIST_PAT = re.compile(r"\blist\b.*\b(?:files|dir|directory|folder)\b", re.I)
_OPEN_APP_PAT = re.compile(r"^\s*(?:open|launch|start)\s+(?:the\s+)?(?:app\s+|application\s+)?([\w .-]{2,40})\s*$", re.I)
_RUN_PAT = re.compile(r"^\s*(?:run|execute)\s+(.+)$", re.I)
_DELETE_PAT = re.compile(
    r"\b(?:delete|remove|trash)\b.*?\bfile\s+(?:called\s+|named\s+)?" + _FILENAME, re.I)
_WEATHER_PAT = re.compile(r"\b(?:weather|temperature|forecast)\b", re.I)
_SEARCH_PAT = re.compile(r"^\s*(?:search(?:\s+the\s+web)?(?:\s+for)?|google|look\s+up)\s+(.+)$", re.I)
_PLAY_PAT = re.compile(r"^\s*play\s+(?:some\s+|the\s+)?(.+)$", re.I)
_SCREENSHOT_PAT = re.compile(r"\b(?:take\s+(?:a\s+)?screenshot|capture\s+(?:the\s+)?screen|screenshot)\b", re.I)
_OCR_PAT = re.compile(r"\b(?:read|ocr|explain|describe)\b.*\b(?:the\s+)?screen\b|\bwhat(?:'s| is) on (?:the )?screen\b", re.I)
_TESTS_PAT = re.compile(r"\b(?:run|execute)\s+(?:the\s+)?(?:project\s+)?tests?\b", re.I)
_GIT_PATS = (
    (re.compile(r"\bgit\s+status\b", re.I), "git_status"),
    (re.compile(r"\bgit\s+log\b|\brecent\s+commits?\b", re.I), "git_log"),
    (re.compile(r"\bgit\s+diff\b", re.I), "git_diff"),
)
_FIND_TASKS_PAT = re.compile(
    r"\b(?:find|scan|list)\b.*\b(?:todos?|fixmes?|unfinished|tasks?)\b", re.I)


def write_intent(text: str) -> dict | None:
    for pat in _WRITE_PATTERNS:
        m = pat.search(text)
        if m:
            return {"path": m.group(1), "instruction": text.strip()}
    return None


def read_intent(text: str) -> dict | None:
    for pat in _READ_PATTERNS:
        m = pat.search(text)
        if m:
            return {"path": m.group(1)}
    return None


def simple_tool(text: str) -> dict | None:
    """Deterministic tool calls for very common commands."""
    t = text.strip()
    low = t.lower()

    if _TESTS_PAT.search(t):
        return {"tool": "run_tests", "args": {"path": "."}}

    for pattern, tool_name in _GIT_PATS:
        if pattern.search(t):
            return {"tool": tool_name, "args": {"repo": "."}}

    if _FIND_TASKS_PAT.search(t):
        return {"tool": "find_tasks", "args": {"directory": "."}}

    if _WEATHER_PAT.search(t):
        m = re.search(r"\bin\s+([A-Za-z][A-Za-z .'-]{1,40})", t)
        city = m.group(1).strip(" ?.!,") if m else "auto"
        return {"tool": "get_weather", "args": {"city": city}}

    if re.search(r"\bwhat time\b|\bcurrent time\b|\bthe time\b|\btime is it\b", low):
        return {"tool": "get_time", "args": {"what": "time"}}
    if re.search(r"\bwhat date\b|\bwhat day\b|\btoday'?s date\b|\bthe date\b", low):
        return {"tool": "get_time", "args": {"what": "date"}}

    if _SCREENSHOT_PAT.search(t):
        return {"tool": "capture_screen", "args": {"path": "logs/screen.png"}}
    if _OCR_PAT.search(t):
        return {"tool": "ocr_screen", "args": {"path": "logs/screen.png"}}

    m = _SEARCH_PAT.match(t)
    if m:
        return {"tool": "search_web", "args": {"query": m.group(1).strip(" ?.!,")}}

    m = _PLAY_PAT.match(t)
    if m:
        return {"tool": "play_media", "args": {"query": m.group(1).strip(" ?.!,")}}

    if _LIST_PAT.search(low):
        return {"tool": "list_dir", "args": {"path": "."}}

    m = _RUN_PAT.match(t)
    if m:
        cmd = m.group(1).strip()
        # "run python x.py" / "run the tests" / "run ls"
        if cmd.lower().startswith("python ") and cmd.split()[1].endswith(".py"):
            return {"tool": "run_terminal", "args": {"command": cmd}}
        if re.match(r"^(python|pip|node|npm|git|pytest|ls|dir|cat|echo|bash|sh)\b", cmd, re.I):
            return {"tool": "run_terminal", "args": {"command": cmd}}

    m = _OPEN_APP_PAT.match(t)
    if m and not re.search(r"\.\w{1,4}$", m.group(1).strip()):
        name = m.group(1).strip().lower()
        if name not in {"a file", "the file", "my file"}:
            return {"tool": "open_app", "args": {"name": name}}
    return None


def classify(text: str) -> dict:
    """Return a plan dict describing what reflex wants to do (or {})."""
    t = text.strip()
    res = calc(t)
    if res:
        return {"kind": "calc", "text": res}

    low = t.lower()
    if any(w in low for w in ("something new", "anything new", "what's new", "whats new",
                              "latest news", "the news", " news", "news ", "current events",
                              "what's happening", "whats happening")):
        return {"kind": "tool", "call": {"tool": "research_web",
                                         "args": {"query": "latest world news today"}}}

    d = _DELETE_PAT.search(t)
    if d:
        return {"kind": "tool", "call": {"tool": "delete_file",
                                         "args": {"path": d.group(1)}}}

    w = write_intent(t)
    if w:
        return {"kind": "write", **w}

    r = read_intent(t)
    if r:
        return {"kind": "tool", "call": {"tool": "read_file", "args": {"path": r["path"]}}}

    st = simple_tool(t)
    if st:
        return {"kind": "tool", "call": st}

    return {}
