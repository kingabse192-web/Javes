"""Tool router (Stage 6, hardened in Stage 3).

The LLM never touches the computer directly. It emits a JSON object like
``{"tool": "open_app", "args": {"name": "notepad"}}``. The router:

  1. validates tool name and arguments against the tool's declared schema,
  2. asks the permission layer for a decision (default-deny for unknown tools),
  3. runs the tool only if authorised *and* the audit record succeeded,
  4. records the real execution outcome separately from the authorisation,
  5. returns a natural-language summary for the model to speak.

Hardening: duplicate registrations are rejected, registered definitions are
immutable to callers, execution is emergency-stop aware, and timed-out calls
never block the caller waiting on an executor shutdown.
"""

from __future__ import annotations

import threading
from types import MappingProxyType
from typing import Any

from security.audit import AuditLog
from security.emergency import EmergencyStopError, get_emergency_stop
from security.permissions import PermissionManager
from tools.base import Tool, ToolResult


class ToolRegistrationError(ValueError):
    """Raised when a tool name is registered twice or is invalid."""


class ToolRouter:
    def __init__(self, permissions: PermissionManager, audit: AuditLog,
                 session: str | None = None, *, default_timeout: float = 120.0):
        self.permissions = permissions
        self.audit = audit
        self.session = session
        self.default_timeout = float(default_timeout)
        self._tools: dict[str, Tool] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------ registration
    def register(self, tool: Tool) -> None:
        name = str(tool.name or "").strip()
        if not name:
            raise ToolRegistrationError("tool name must not be empty")
        with self._lock:
            if name in self._tools:
                raise ToolRegistrationError(f"duplicate tool registration: '{name}'")
            self._tools[name] = tool  # store the definition; never mutate it

    def register_all(self, tools: list[Tool]) -> None:
        for tool in tools:
            self.register(tool)

    @property
    def tools(self) -> MappingProxyType[str, Tool]:
        """Read-only view; callers cannot replace or mutate registrations."""
        with self._lock:
            return MappingProxyType(dict(self._tools))

    def specs(self) -> list[dict[str, Any]]:
        """Return detached copies (changing them cannot affect a real tool)."""
        with self._lock:
            tools = list(self._tools.values())
        return [
            {
                "name": t.name,
                "description": t.description,
                "risk": t.risk.value,
                "available": t.is_available(),
                "params": [dict(p) for p in t.parameters()],
            }
            for t in tools if t.is_available()
        ]

    # -------------------------------------------------------------- validation
    @staticmethod
    def validate_args(tool: Tool, args: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
        """Strictly validate/coerce arguments against the tool's signature."""
        params = tool.parameters()
        if not params:
            return dict(args), None  # no declared schema (e.g. **kwargs tool)
        allowed = {p["name"] for p in params}
        required = {p["name"] for p in params if p["required"]}
        unknown = set(args) - allowed
        if unknown:
            return args, f"unknown argument(s): {', '.join(sorted(unknown))}"
        missing = required - set(args)
        if missing:
            return args, f"missing required argument(s): {', '.join(sorted(missing))}"
        coerced = dict(args)
        for p in params:
            name, ann, value = p["name"], p.get("type", ""), coerced.get(p["name"])
            if value is None:
                continue
            if ann == "int":
                try:
                    coerced[name] = int(value)
                except (TypeError, ValueError):
                    return args, f"argument '{name}' must be an integer"
            elif ann == "float":
                try:
                    coerced[name] = float(value)
                except (TypeError, ValueError):
                    return args, f"argument '{name}' must be a number"
            elif ann == "str" and not isinstance(value, str):
                coerced[name] = str(value)
        return coerced, None

    # ---------------------------------------------------------------- dispatch
    def dispatch(self, tool_name: str, args: dict[str, Any] | None = None) -> ToolResult:
        args = args or {}
        name = str(tool_name or "")
        with self._lock:
            tool = self._tools.get(name)

        # Default-deny: unknown tools and unavailable tools never reach the
        # permission layer, and the denial is audited.
        if tool is None:
            self._audit_denial(name, args, "unknown_tool")
            return ToolResult(ok=False, error=f"unknown tool '{name}' (default-deny)")
        if not tool.is_available():
            self._audit_denial(name, args, "unavailable_tool")
            return ToolResult(ok=False, error=f"tool '{name}' is not available on this platform")

        validated, error = self.validate_args(tool, args)
        if error:
            self._audit_denial(name, args, "invalid_arguments", tool.risk.value, error)
            return ToolResult(ok=False, error=f"invalid arguments: {error}")

        try:
            approved, decision = self.permissions.authorize(
                tool.name, validated, tool.risk, session=self.session
            )
        except Exception as exc:
            # Fail closed: no execution without a durable authorisation record.
            return ToolResult(ok=False, error=f"authorization failed: "
                                              f"{type(exc).__name__}: {exc}")
        if not approved:
            return ToolResult(ok=False, error=f"permission {decision} for '{name}'")

        # Re-check the global stop: approval may have taken time.
        try:
            self._check_emergency()
        except EmergencyStopError as exc:
            self._audit_denial(name, validated, "emergency_stop", tool.risk.value, str(exc))
            return ToolResult(ok=False, error=str(exc))

        try:
            result = tool.run(**validated)
        except Exception as exc:  # normal Tool.run already catches, belt-and-braces
            result = ToolResult(ok=False, error=f"{type(exc).__name__}: {exc}")

        # Authorisation and execution are separate audit events with the real
        # execution outcome -- never inferred from the authorisation decision.
        try:
            self.audit.record(
                tool.name, validated, tool.risk.value, "executed",
                True, result=result.output if result.ok else result.error,
                ok=result.ok, session=self.session,
                error=None if result.ok else result.error,
            )
        except Exception as exc:
            # The operation already ran: report the audit failure honestly.
            return ToolResult(ok=False, error=f"tool ran but audit failed: "
                                              f"{type(exc).__name__}: {exc}")
        return result

    def _check_emergency(self) -> None:
        stop = get_emergency_stop()
        if stop is not None:
            stop.check()

    def _audit_denial(self, tool: str, args: dict[str, Any], decision: str,
                      risk: str = "unknown", error: str | None = None) -> None:
        try:
            self.audit.record(tool, args, risk, decision, False, session=self.session,
                              error=error)
        except Exception:
            pass  # a denial is already fail-safe; do not leak a secondary error

    def dispatch_with_timeout(self, tool_name: str, args: dict[str, Any] | None = None,
                              timeout: float | None = None) -> ToolResult:
        """Run a tool with a bounded wait.

        Python cannot forcibly terminate a thread, so a timed-out handler keeps
        running in a daemon thread; the caller is released immediately and the
        timeout is recorded honestly as a timeout (never as success or denial).
        """
        limit = float(timeout or self.default_timeout)
        box: dict[str, ToolResult] = {}
        finished = threading.Event()

        def run() -> None:
            try:
                box["result"] = self.dispatch(tool_name, args)
            finally:
                finished.set()

        worker = threading.Thread(target=run, name="javes-tool", daemon=True)
        worker.start()
        if finished.wait(timeout=limit):
            return box["result"]
        self._audit_denial(tool_name, args or {}, "execution_timeout", error=f">{limit}s")
        return ToolResult(ok=False, error=f"tool '{tool_name}' timed out after {limit}s")

    def run_tool_call(self, call: dict[str, Any]) -> ToolResult:
        name = call.get("tool", "")
        args = call.get("args", {}) or {}
        if not isinstance(args, dict):
            return ToolResult(ok=False, error="tool call 'args' must be an object")
        return self.dispatch(name, args)
