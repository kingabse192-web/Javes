"""Javes - local JARVIS-like assistant. Main entrypoint (Stage 15).

Pipeline:
    Wake Word -> Whisper STT -> GGUF LLM -> Tool Router -> Permission Check
    -> Tool Execution -> Piper TTS -> Speaker

Run modes:
    python main.py              text mode (works everywhere)
    python main.py --voice      full voice loop (needs mic + speaker)
    python main.py --check      print capability report and exit
    python main.py --telegram   start the Telegram remote-control bot
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core.approot import data_root

# Where writable state lives: the project folder from source, the folder
# holding Javes.exe when frozen (so config, logs and models are not written
# into PyInstaller's temporary extraction directory).
ROOT = data_root()

from core.brain import Brain
from core.config import load_config
from core.memory import LongTermMemory, Memory, ShortTermMemory
from core.models import inspect as inspect_model
from core.models import model_budget_bytes, pick_best, rank, scan
from core.platform_detect import detect
from core import reflex
from core.tool_router import ToolRouter
from security.approval import ApprovalManager
from security.audit import AuditLog
from security.emergency import get_emergency_stop
from security.permissions import PermissionManager, PermissionPolicy, Risk
from security.redaction import safe_json
from tools import basic as basic_tools
from tools.base import Tool


def _model_dirs(cfg) -> tuple[Path, list[Path]]:
    models_dir = cfg.abspath(cfg.get("brain.models_dir", "models/llm"))
    extra = [cfg.abspath(p) for p in (cfg.get("brain.extra_model_dirs", []) or [])]
    return models_dir, extra


def resolve_model_path(cfg, override: str | None = None) -> Path | None:
    """Pick the model to load: explicit override, then config, then best-fit."""
    models_dir, extra = _model_dirs(cfg)

    if override:
        p = Path(override)
        if p.exists():
            return p
        cand = models_dir / override
        if cand.exists():
            return cand
        low = override.lower()
        for m in scan(models_dir, extra):
            if low in m.path.name.lower() or low in m.name.lower():
                return m.path
        print(f"[javes] no model matching '{override}'")
        return None

    configured = cfg.abspath(cfg.get("brain.model_path"))
    if configured.exists():
        info = inspect_model(configured)
        if info is not None:
            if info.ram_needed > model_budget_bytes():
                print(f"[javes] configured model {configured.name} may exceed the "
                      f"RAM budget ({info.ram_needed / 1024**3:.1f} GB needed); trying anyway.")
            return configured
        print(f"[javes] configured model is incomplete or invalid: {configured.name}; "
              "looking for another model.")

    if cfg.get("brain.auto_select", True):
        budget = model_budget_bytes()
        best = pick_best(scan(models_dir, extra), budget)
        if best:
            print(f"[javes] auto-selected model: {best.path.name} "
                  f"({best.params_b:.1f}B {best.quant}, {best.size_mb:.0f} MB)")
            return best.path
        print("[javes] no runnable model found; using offline brain.")
    return None


def print_models(cfg) -> None:
    models_dir, extra = _model_dirs(cfg)
    budget = model_budget_bytes()
    models = scan(models_dir, extra)
    search_dirs = ", ".join(str(d) for d in [models_dir, *extra])
    print(f"Model RAM budget: {budget / 1024**3:.1f} GB (searches: {search_dirs})")
    print(f"{'#':>3} {'model':<46}{'params':>8}{'quant':>9}{'sizeMB':>8}{'fits':>6}")
    for i, m in enumerate(rank(models, budget), 1):
        fits = "yes" if m.score(budget) > 0 else "NO"
        print(f"{i:>3} {m.name[:44]:<46}{m.params_b:>8.1f}{m.quant:>9}"
              f"{m.size_mb:>8.0f}{fits:>6}")
    if not models:
        print("  (none found - drop .gguf files into the models folder)")


def build_app(cfg, approver=None, model_path: str | None = None, approvals: ApprovalManager | None = None):
    audit = AuditLog(cfg.abspath(cfg.get("security.audit_db", "logs/audit.sqlite3")))
    approvals = approvals or ApprovalManager(
        audit,
        timeout=float(cfg.get("security.approval_timeout", 120.0)),
        max_pending=int(cfg.get("security.max_pending_approvals", 32)),
        max_history=int(cfg.get("security.approval_history", 200)),
    )
    policy = PermissionPolicy(
        require_confirmation=bool(cfg.get("security.require_confirmation", True)),
        auto_approve=frozenset(cfg.get("security.auto_approve", []) or []),
        deny_tools=frozenset(cfg.get("security.deny_tools", []) or []),
        medium_auto_approve=frozenset(cfg.get("security.medium_auto_approve", []) or []),
        allow_dangerous_auto_approve=bool(cfg.get("security.allow_dangerous_auto_approve", False)),
        unattended_mode=bool(cfg.get("security.unattended_mode", False)),
    )
    emergency = get_emergency_stop(audit)
    emergency.register_callback(
        "approvals",
        lambda: approvals.cancel_all("emergency stop"),
        timeout=2.0,
    )
    permissions = PermissionManager(
        policy, audit, approver=approver,
        auto_approve=cfg.get("security.auto_approve", []) or [],
        sandbox_root=cfg.abspath(cfg.get("security.sandbox_root", ".")),
        approvals=approvals, emergency=emergency,
    )
    permissions.set_denylist(cfg.get("security.denylist_paths", []))
    allowed_apps = cfg.get("security.allowed_apps", {}) or {}
    if allowed_apps:
        permissions.set_allowed_apps(allowed_apps)
        basic_tools.set_app_allowlist(allowed_apps)

    short = ShortTermMemory(cfg.get("memory.short_term_turns", 12))
    long = LongTermMemory(cfg.abspath(cfg.get("memory.database", "logs/memory.sqlite3")))
    memory = Memory(short, long)

    resolved = resolve_model_path(cfg, model_path)
    brain = Brain(
        resolved if resolved else cfg.abspath(cfg.get("brain.model_path")),
        context_size=cfg.get("brain.context_size", 4096),
        max_tokens=cfg.get("brain.max_tokens", 512),
        temperature=cfg.get("brain.temperature", 0.4),
        gpu_layers=cfg.get("brain.gpu_layers", 0),
        threads=cfg.get("brain.threads", 4),
        use_grammar=cfg.get("brain.use_grammar", True),
    )

    router = ToolRouter(permissions, audit, session=str(uuid.uuid4()))
    router.register_all(collect_tools(cfg, brain))

    return App(cfg, brain, memory, router, audit, permissions, approver=approver,
               approvals=approvals, emergency=emergency)


def _workspace_roots(cfg) -> list[str]:
    """Folders the file tools may touch, beyond the project folder itself.

    The user's home directory is included by default because "read my files"
    is the whole point of the feature; ``fs.allow_home: false`` turns that off
    and ``fs.roots`` adds explicit folders (``["C:\\"]`` opts into everything).
    System folders such as ``C:\\Windows`` still escalate to a confirmation
    prompt inside ``security.permissions`` regardless of the root list.
    """
    roots: list[str] = []
    if cfg.get("fs.allow_home", True):
        try:
            home = Path.home()
            if home.is_dir():
                roots.append(str(home))
        except (OSError, RuntimeError):
            pass
    for item in (cfg.get("fs.roots", []) or []):
        try:
            roots.append(str(cfg.abspath(str(item))))
        except (OSError, TypeError, ValueError):
            continue
    return roots


def collect_tools(cfg, brain=None) -> list[Tool]:
    from tools import (basic, computer_control, dev_tools, media, personal,
                       remote, screen_vision, system_access)

    basic.set_sandbox_root(ROOT)
    for extra in _workspace_roots(cfg):
        try:
            basic.add_workspace_root(extra)
        except OSError:
            pass  # an unavailable root (ejected drive) must not stop startup
    dev_tools.set_sandbox_root(ROOT)
    dev_tools.configure(brain)
    from core.vision import build_describer

    screen_vision.configure(build_describer(cfg))
    media.configure(cfg.get("media.youtube_api_key", "") or "")
    calendar_cfg = dict(cfg.get("calendar", {}) or {})
    calendar_cfg["ics_path"] = str(cfg.abspath(calendar_cfg.get("ics_path", "logs/calendar.ics")))
    crm_cfg = dict(cfg.get("crm", {}) or {})
    crm_cfg["database"] = str(cfg.abspath(crm_cfg.get("database", "logs/crm.sqlite3")))
    personal.configure(
        cfg.get("email", {}) or {},
        calendar_cfg,
        crm_cfg,
        cfg.get("ads", {}) or {},
    )

    tools: list[Tool] = []
    tools += basic.build_basic_tools()
    tools += system_access.build_system_access_tools()
    tools += computer_control.build_computer_control_tools()
    tools += screen_vision.build_screen_vision_tools()
    tools += media.build_media_tools()
    tools += dev_tools.build_dev_tools()
    tools += personal.build_personal_tools()
    tools += remote.build_remote_tools()
    return tools


class App:
    def __init__(self, cfg, brain, memory, router, audit, permissions, approver=None,
                 approvals=None, emergency=None):
        self.cfg = cfg
        self.brain = brain
        self.memory = memory
        self.router = router
        self.audit = audit
        self.permissions = permissions
        self.approvals = approvals or permissions.approvals
        self.emergency = emergency or permissions.emergency
        self.hud_csrf = uuid.uuid4().hex
        self.max_steps = int(cfg.get("brain.max_steps", 4))
        self._external_approver = approver
        self._install_approver()

    def _install_approver(self):
        # An injected approver (HUD, Telegram, voice) always wins. Otherwise
        # text mode prompts on the terminal.
        if self._external_approver is not None:
            self.permissions.approver = self._external_approver
        elif self.cfg.get("voice.voice_approval", True):
            self.permissions.approver = self._cli_approver

    def _cli_approver(self, request) -> bool:
        print(f"\n[PERMISSION] Javes wants to: {request.describe()}")
        print(f"  reason: {request.reason}")
        if getattr(request, "args", None):
            print(f"  args:   {safe_json(request.args, limit=1200)}")
        try:
            answer = input("Approve? yes/no: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("(no input available - denying by default)")
            return False
        return any(w in answer for w in ("yes", "y", "yeah", "yep", "approve", "ok"))

    def handle(self, user_text: str) -> str:
        # Explicit "remember ..." is stored directly (clean fact, no prefix).
        # It must run BEFORE _auto_remember, which would otherwise also store
        # the whole sentence including the word "remember".
        if user_text.lower().startswith("remember "):
            fact = user_text[len("remember "):].strip()
            self.memory.long.remember(fact)
            return f"Noted. I'll remember: {fact}"

        self._auto_remember(user_text)
        self.memory.short.add("user", user_text)

        # Deterministic reflex layer: handle clear real-work commands directly so
        # a weak model can still get things done (see core/reflex.py).
        plan = reflex.classify(user_text)
        if plan:
            answer = self._run_reflex(plan, user_text)
            if answer is not None:
                self.memory.short.add("assistant", answer)
                return answer

        context = self.memory.context_block(user_text)
        messages = list(self.memory.short.messages())
        if context:
            messages.insert(0, {"role": "system", "content": context})

        # Multi-step ReAct loop: the brain may call a tool, read its result,
        # and continue reasoning (call another tool or answer) up to max_steps.
        for _step in range(self.max_steps):
            reply = self.brain.chat(messages, tools=self.router.specs())

            if not reply.tool_call:
                self.memory.short.add("assistant", reply.text)
                return reply.text

            call = reply.tool_call
            result = self.router.run_tool_call(call)
            observation = result.as_text()[:2000]
            messages.append({"role": "assistant", "content": reply.text})
            messages.append({
                "role": "user",
                "content": f"Tool '{call.get('tool')}' returned:\n{observation}\n\n"
                           "If you now have enough to answer, reply in plain text. "
                           "Otherwise call another tool.",
            })

        final = "I reached my step limit for that request. Here is what I found so far."
        self.memory.short.add("assistant", final)
        return final

    def _run_reflex(self, plan: dict, user_text: str) -> str | None:
        """Execute a deterministic real-work plan. Returns text, or None to defer."""
        kind = plan.get("kind")

        if kind == "calc":
            return plan.get("text")

        if kind == "tool":
            return self._format_reflex_result(
                plan["call"].get("tool", ""),
                self.router.run_tool_call(plan["call"]),
            )

        if kind == "write":
            path = plan["path"]
            ext = Path(path).suffix.lower()
            lang = {
                ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript",
                ".html": "HTML", ".htm": "HTML", ".css": "CSS", ".md": "Markdown",
                ".json": "JSON", ".sh": "Bash shell", ".bat": "Windows batch",
                ".java": "Java", ".c": "C", ".cpp": "C++", ".go": "Go",
                ".rs": "Rust", ".sql": "SQL", ".yml": "YAML", ".yaml": "YAML",
                ".rb": "Ruby", ".php": "PHP",
            }.get(ext, "plain text")
            content = self.brain.generate(
                f"Write the complete contents of a {lang} file named '{path}' "
                f"that satisfies this request: {user_text}"
            ) if self.brain.loaded else ""
            if not content:
                return (f"I understood you want to write '{path}', but I need a "
                        "language model loaded to generate its contents.")
            result = self.router.run_tool_call(
                {"tool": "write_file", "args": {"path": path, "content": content}})
            return result.as_text()

        return None

    @staticmethod
    def _format_reflex_result(tool: str, result) -> str:
        """Turn a tool result into a concise answer for deterministic commands."""
        if not result.ok:
            return result.as_text()
        out = result.output
        if tool == "get_weather" and isinstance(out, dict):
            return out.get("summary") or result.as_text()
        if tool == "research_web" and isinstance(out, dict):
            parts = [out.get("headline", ""), out.get("snippet", "")]
            article = (out.get("article") or "").strip()
            if article:
                parts.append(article[:700])
            if out.get("source"):
                parts.append(f"Source: {out['source']}")
            return "\n\n".join(p for p in parts if p) or result.as_text()
        if tool == "search_web" and isinstance(out, list):
            lines = []
            for item in out:
                if item.get("error"):
                    lines.append(f"Search error: {item['error']}")
                    continue
                title = item.get("title") or item.get("url") or ""
                url = item.get("url") or ""
                lines.append(f"- {title}" + (f" ({url})" if url else ""))
            return "\n".join(lines) or "No results."
        if tool in {"run_terminal", "run_tests"} and isinstance(out, dict):
            stdout = (out.get("stdout") or "").strip()
            stderr = (out.get("stderr") or "").strip()
            code = out.get("returncode", 0)
            body = stdout or stderr or f"(no output, exit code {code})"
            return body if code == 0 else f"{body}\n(exit code {code})"
        if tool == "list_dir" and isinstance(out, list):
            return "\n".join(out) or "(empty directory)"
        return result.as_text()

    def _auto_remember(self, text: str) -> None:
        """Extract durable personal facts without the user saying 'remember'."""
        import re as _re

        low = text.lower()
        patterns = [
            (r"\bmy name is ([\w .'-]{2,40})", "name"),
            (r"\bi am ([\w .'-]{2,40}) years old", "age"),
            (r"\bi live in ([\w .',-]{2,60})", "location"),
            (r"\bi (?:like|love|prefer) ([\w .',-]{2,60})", "preference"),
            (r"\bmy (?:email|mail) is ([\w.+-]+@[\w.-]+)", "email"),
            (r"\bcall me ([\w .'-]{2,40})", "name"),
        ]
        for pattern, kind in patterns:
            if not _re.search(pattern, low):
                continue
            value = text.strip()
            existing = self.memory.long.lookup_key(kind)
            if not existing or existing[0] != value:
                self.memory.long.remember(value, kind="auto", key=kind)
            return


def print_status(cfg, app: App) -> None:
    caps = detect()
    print("=" * 60)
    print(f" {cfg.get('assistant_name', 'Javes')} status")
    print("=" * 60)
    print(caps.report())
    print(f"  Brain model loaded  : {app.brain.loaded}")
    print(f"  Tools registered    : {len(app.router.tools)}")
    print(f"  Long-term memories  : {app.memory.long.count()}")
    print(f"  Emergency Stop      : {'ACTIVE' if app.emergency.stopped else 'inactive'}")
    chain = app.audit.verify_chain()
    print(f"  Audit integrity     : {'ok' if chain['ok'] else 'FAILED'} "
          f"({chain['checked']} records)")
    print("=" * 60)


def main() -> int:
    parser = argparse.ArgumentParser(description="Javes local assistant")
    parser.add_argument("--voice", action="store_true", help="run the voice loop")
    parser.add_argument("--telegram", action="store_true", help="run the Telegram bot")
    parser.add_argument("--check", action="store_true", help="print capability report and exit")
    parser.add_argument("--say", type=str, default=None, help="send one command and print the reply")
    parser.add_argument("--plan", type=str, default=None,
                        help="decompose a compound request into steps, run them in "
                             "dependency order, and print the combined answer")
    parser.add_argument("--models", action="store_true", help="list local GGUF models and exit")
    parser.add_argument("--model", type=str, default=None, help="use a specific model (name or path)")
    parser.add_argument("--yes", action="store_true",
                        help="EXPLICIT operator choice: auto-approve all actions (fully audited)")
    parser.add_argument("--emergency-stop", action="store_true",
                        help="activate the process-wide Emergency Stop and exit")
    parser.add_argument("--emergency-reset", action="store_true",
                        help="request an authenticated Emergency Stop reset (interactive)")
    parser.add_argument("--reset-token", default="",
                        help="reset credential obtained from the running Javes process")
    args = parser.parse_args()

    cfg = load_config(ROOT / "config.json")

    if args.yes:
        cfg.set("security.unattended_mode", True)
        cfg.set("security.allow_dangerous_auto_approve", True)
        print("[javes] --yes: UNATTENDED MODE - all actions auto-approved by operator "
              "choice; everything is still audited.")

    if args.models:
        print_models(cfg)
        return 0

    app = build_app(cfg, model_path=args.model)

    if args.emergency_stop:
        record = app.emergency.activate("explicit CLI command", actor="local operator")
        print(f"Emergency Stop ACTIVATED: {record.ts} (id={record.id[:12]})")
        return 0

    if args.emergency_reset:
        if app.emergency.reset_token() and args.reset_token:
            try:
                phrase = input('Type "RESET EMERGENCY STOP" to confirm: ')
            except (EOFError, KeyboardInterrupt):
                print("Reset cancelled (no confirmation).")
                return 1
            ok = app.emergency.reset(
                args.reset_token, confirmation=phrase, reason="explicit CLI command",
                actor="local operator",
            )
            print("Emergency Stop reset." if ok else "Reset denied: invalid credential or phrase.")
            return 0 if ok else 1
        print("Reset requires --reset-token from the running Javes process/HUD.")
        print("A caller cannot reset Emergency Stop with a boolean or self-supplied identity.")
        return 1

    if args.check:
        print_status(cfg, app)
        return 0

    if args.say:
        print(app.handle(args.say))
        return 0

    if args.plan:
        from core.planner import TaskPlanner

        planner = TaskPlanner(app.router, app.brain)
        result = planner.run(args.plan)
        print(TaskPlanner.format_report(result))
        if result.source == "fallback":
            # Stage 1 produced no usable plan. Say so, then answer through the
            # normal path instead of pretending a plan ran.
            print("\nNo plan was produced - answering through the normal path:\n")
            print(app.handle(args.plan))
            return 0
        return 0 if result.ok else 1

    if args.telegram:
        from tools import remote

        remote.configure(
            cfg.get("telegram.token", ""),
            cfg.get("telegram.allowed_user_ids", []),
            app.handle,
            approvals=app.approvals,
        )
        if not remote.available():
            print("Telegram not configured. Set telegram.token and install python-telegram-bot.")
            return 1
        print("Starting Telegram bot... (Ctrl+C to stop)")
        app.permissions.approver = remote.request_approval
        try:
            remote.run_bot()
        except KeyboardInterrupt:
            print("\nTelegram bot stopped.")
        return 0

    if args.voice:
        from core.voice_loop import VoiceLoop, available

        if not available():
            print("Voice loop requested but no audio device is available on this platform.")
            print("Run Javes natively on Windows for the full voice experience.")
            return 1
        from core.voice_loop import resolve_wakeword_model

        missing = []
        wake = resolve_wakeword_model(str(cfg.abspath(cfg.get("voice.wakeword_model", ""))))
        if wake is None:
            missing.append("a wake-word model (models/wakeword/*.onnx)")
        piper = cfg.abspath(cfg.get("voice.piper_voice", ""))
        min_voice = int(cfg.get("voice.min_voice_bytes", 20_000_000))
        if not piper.is_file() or piper.stat().st_size < min_voice:
            size = piper.stat().st_size if piper.exists() else 0
            missing.append(f"{piper} (incomplete: {size} bytes; run the downloader)")
        if missing:
            print("Voice loop needs these files before it can start:")
            for m in missing:
                print(f"  missing: {m}")
            print("Run: python scripts/download_models.py --piper")
            print("See README.md for the wake-word model instructions.")
            return 1
        loop = VoiceLoop(cfg, app.handle, app._cli_approver)
        # Let dangerous actions be confirmed by voice, not the keyboard.
        app.permissions.approver = loop.spoken_approval
        loop.run()
        return 0

    print_status(cfg, app)
    print("Text mode. Type 'quit' to exit. Try: what time is it? / remember my name is Sam")
    while True:
        try:
            line = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if line.lower() in {"quit", "exit", ":q"}:
            break
        if not line:
            continue
        print(f"javes> {app.handle(line)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
