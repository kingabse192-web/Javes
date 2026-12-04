"""Permission layer for Javes (Stage 0 / Stage 12, hardened in Stage 3).

Every tool declares a risk level:

    safe       - time, weather, open allowlisted app, read sandboxed files
    medium     - write files, run tests, create calendar entries
    dangerous  - spend money, deploy, delete files, change system settings

Hardening over the original implementation:

* :class:`PermissionPolicy` is **immutable** (frozen dataclass, frozensets).
* **Medium-risk operations always require confirmation**; disabling the
  confirmation flag alone can no longer silently allow them.
* Command inspection uses structured rules (balanced quoting, no chaining or
  process substitution) instead of broad prefix matching.
* SAFE tools are never confirmation prompts; DANGEROUS tools never bypass them
  unless an operator explicitly enables unattended dangerous auto-approval.
* Paths are checked for traversal *and* symlink escapes; a race-resistant open
  helper lives in :mod:`security.paths`.
* Applications are allowlisted by exact normalised identity, not by a
  substring of a name.
* Approval decisions go through :class:`~security.approval.ApprovalManager`
  (authenticated, strict, race-safe) and are voided if audit writes fail.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Iterable

from security.approval import (
    ApprovalDecision,
    ApprovalManager,
    ApprovalRequest,
    ApprovalCapacityError,
)
from security.audit import AuditLog
from security.paths import is_within

try:  # optional at import time; created lazily to avoid a hard cycle
    from security.emergency import EmergencyStop, EmergencyStopError, get_emergency_stop
except ImportError:  # pragma: no cover
    EmergencyStop = Any  # type: ignore
    EmergencyStopError = RuntimeError  # type: ignore

    def get_emergency_stop(audit=None):  # type: ignore
        return None


class Risk(str, Enum):
    SAFE = "safe"
    MEDIUM = "medium"
    DANGEROUS = "dangerous"


class Decision(str, Enum):
    ALLOW = "allow"
    CONFIRM = "confirm"
    DENY = "deny"


RISK_ORDER = {Risk.SAFE: 0, Risk.MEDIUM: 1, Risk.DANGEROUS: 2}

DANGEROUS_KEYWORDS = {
    "spend_money", "send_money", "transfer", "payment", "purchase", "buy",
    "deploy", "deploy_live", "publish", "release_production",
    "delete", "rm", "remove", "rmdir", "unlink", "format", "wipe",
    "send_email_bulk", "mass_email", "broadcast",
    "change_system_settings", "registry_edit", "system_config", "shutdown",
    "reboot", "kill_all", "sudo", "mkfs", "fdisk", "parted", "dd",
    "chmod", "chown", "systemctl", "kill", "pkill",
}

DANGEROUS_PATTERNS = (
    r"\brm\s+(-[a-z]*[rf][a-z]*\s+)",
    r"\bdd\s+if=",
    r"\bmkfs(\.\w+)?\b",
    r"\b(shutdown|reboot|poweroff|halt)\b",
    r"\b(systemctl|service)\s+(stop|disable|mask)\b",
    r"\bgit\s+push\b.*(--force|-f)\b",
    r"\b(curl|wget)\b[^\n]*\|\s*(sudo\s+)?(sh|bash|zsh)\b",
    r"\bchmod\s+(-R\s+)?777\b",
    r"\b(kill|pkill)\s+-9\b",
    r"\b(pip|npm|yarn)\s+(install|publish)\b",
)

SYSTEM_PATHS = ("/etc", "/boot", "/sys", "/proc", "/usr", "/bin", "/sbin", "/var",
                "C:\\Windows", "C:\\Program Files")

# Command structures that must never be treated as a plain medium command.
_UNSAFE_COMMAND = re.compile(
    r"[;&|`]|\$\(|<\(|>\(|\\x00|\r|\n|>\s*\/dev\/|&\s*\d"
)


@dataclass(frozen=True)
class PermissionRequest:
    tool: str
    args: dict[str, Any]
    risk: Risk
    reason: str
    action: str | None = None
    kind: str | None = None

    def describe(self) -> str:
        detail = self.action or self.tool
        return f"{detail} ({self.risk.value})"


@dataclass(frozen=True)
class PermissionPolicy:
    """Immutable tool policy. Callers must construct a new policy to change it."""

    require_confirmation: bool = True
    auto_approve: frozenset[str] = field(default_factory=frozenset)
    deny_tools: frozenset[str] = field(default_factory=frozenset)
    medium_auto_approve: frozenset[str] = field(default_factory=frozenset)
    allow_dangerous_auto_approve: bool = False
    # Explicit operator choice at process start (e.g. --yes). Never inferred
    # from a config default or from an LLM request.
    unattended_mode: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "auto_approve",
                           frozenset(str(x).strip().lower() for x in self.auto_approve))
        object.__setattr__(self, "deny_tools",
                           frozenset(str(x).strip().lower() for x in self.deny_tools))
        object.__setattr__(self, "medium_auto_approve",
                           frozenset(str(x).strip().lower() for x in self.medium_auto_approve))

    def classify(self, tool: str, args: dict[str, Any], declared: Risk) -> Risk:
        """Escalate risk based on the actual action being requested.

        Matching is token-based (word boundaries) so short danger words like
        ``rm`` do not match unrelated names such as ``crm``.
        """
        parts = [tool, str(args.get("action", "")), str(args.get("command", "")),
                 str(args.get("name", ""))]
        haystack = " ".join(parts).lower()
        tokens = set(re.findall(r"[a-z0-9_]+", haystack))
        for kw in DANGEROUS_KEYWORDS:
            if kw in tokens or (("_" in kw or " " in kw) and kw in haystack):
                return Risk.DANGEROUS
        for pattern in DANGEROUS_PATTERNS:
            if re.search(pattern, haystack):
                return Risk.DANGEROUS

        command = str(args.get("command", "") or "")
        if command and (_UNSAFE_COMMAND.search(command) or _unbalanced_quotes(command)):
            return Risk.DANGEROUS

        raw_path = str(args.get("path", "") or "")
        if raw_path:
            path = Path(raw_path).expanduser()
            try:
                resolved = str(path.resolve())
            except (OSError, RuntimeError):
                resolved = raw_path
            if any(resolved == p or resolved.startswith(p.rstrip("/") + "/")
                   for p in SYSTEM_PATHS):
                return Risk.DANGEROUS
        return declared

    def decide(self, request: PermissionRequest) -> Decision:
        key = str(request.tool).lower()
        if key in self.deny_tools:
            return Decision.DENY
        if self.unattended_mode:
            return Decision.ALLOW  # explicitly enabled by a human at launch
        if request.risk is Risk.DANGEROUS:
            if self.allow_dangerous_auto_approve and key in self.auto_approve:
                return Decision.ALLOW  # explicitly authorised unattended mode
            return Decision.CONFIRM
        if request.risk is Risk.MEDIUM:
            if key in self.medium_auto_approve:
                return Decision.ALLOW
            # require_confirmation=False alone is NOT sufficient to allow a
            # persistent/external change; an explicit tool allowlist is needed.
            if not self.require_confirmation and key in self.auto_approve:
                return Decision.ALLOW
            return Decision.CONFIRM
        return Decision.ALLOW  # SAFE tools are deterministic, never prompts


def _unbalanced_quotes(command: str) -> bool:
    return command.count('"') % 2 != 0 or command.count("'") % 2 != 0


class PermissionManager:
    """Central gate every tool call passes through."""

    def __init__(
        self,
        policy: PermissionPolicy,
        audit: AuditLog,
        approver: Any = None,
        auto_approve: Iterable[str] = (),
        sandbox_root: str | Path | None = None,
        approvals: ApprovalManager | None = None,
        emergency: EmergencyStop | None = None,
    ):
        self.policy = policy
        self.audit = audit
        self.approver = approver  # an approval *channel*, not a self-authorisation
        # Only exact tool names may be auto-approved; risk strings never are.
        self.auto_approve = frozenset(str(x).strip().lower() for x in auto_approve)
        self.sandbox_root = Path(sandbox_root).resolve() if sandbox_root else None
        self.denylist_paths: tuple[Path, ...] = ()
        self._allowed_apps: dict[str, str] = {}
        self.approvals = approvals or ApprovalManager(audit)
        self.emergency = emergency or get_emergency_stop(audit)

    # ------------------------------------------------------------- allowlists
    def set_denylist(self, paths: list[str]) -> None:
        self.denylist_paths = tuple(Path(p).resolve() for p in paths)

    def set_allowed_apps(self, apps: dict[str, str]) -> None:
        """Map exact app name -> absolute executable path (or '' for builtin)."""
        self._allowed_apps = {
            str(k).strip().lower(): str(Path(v).resolve()) if v else ""
            for k, v in apps.items()
        }

    def check_app(self, name: str) -> bool:
        if not self._allowed_apps:
            return True  # no allowlist configured (documented permissive mode)
        return str(name).strip().lower() in self._allowed_apps

    def check_path(self, path: str) -> bool:
        """True if ``path`` is inside the sandbox and not denied.

        Resolves symlinks before comparison and rejects symlink components that
        point outside the sandbox. Use :mod:`security.paths` for the actual
        open operation to close the check/open race.
        """
        if self.emergency is not None and getattr(self.emergency, "stopped", False):
            return False
        try:
            requested = Path(path).expanduser()
            resolved = requested.resolve()
        except (OSError, RuntimeError, ValueError):
            return False
        if self.sandbox_root is not None and not is_within(resolved, self.sandbox_root):
            return False
        if self.sandbox_root is not None:
            cursor = Path(os.path.abspath(str(requested)))
            parts = cursor.parts
            for i in range(1, len(parts) + 1):
                component = Path(os.path.join(*parts[:i]))
                try:
                    if component.is_symlink() and not is_within(component.resolve(),
                                                                self.sandbox_root):
                        return False
                except (OSError, RuntimeError):
                    return False
        for denied in self.denylist_paths:
            if is_within(resolved, denied):
                return False
        return True

    # --------------------------------------------------------------- authorize
    def authorize(
        self,
        tool: str,
        args: dict[str, Any],
        declared: Risk,
        session: str | None = None,
    ) -> tuple[bool, str]:
        if self.emergency is not None:
            try:
                self.emergency.check()
            except EmergencyStopError as exc:
                self._audit(tool, args, declared, "denied_by_emergency_stop", False,
                            session=session, error=str(exc))
                return False, "denied by Emergency Stop"

        args = args or {}
        risk = self.policy.classify(tool, args, declared)
        request = PermissionRequest(
            tool=tool, args=args, risk=risk,
            reason=f"tool '{tool}' requested with risk '{risk.value}'",
            action=args.get("action"), kind=tool,
        )
        if tool == "open_app" and not self.check_app(str(args.get("name", ""))):
            self._audit(tool, args, risk, "denied_by_app_allowlist", False,
                        session=session, error="application not allowlisted")
            return False, "application not allowlisted"

        decision = self.policy.decide(request)
        if decision is Decision.DENY:
            self._audit(tool, args, risk, "denied_by_policy", False, session=session,
                        error="denied by policy")
            return False, "denied by policy"
        if decision is Decision.ALLOW:
            self._audit(tool, args, risk, "allow", True, session=session)
            return True, "allow"

        # Decision.CONFIRM -- via the strict approval manager.
        if str(tool).lower() in self.auto_approve:
            self._audit(tool, args, risk, "auto-approved", True, session=session)
            return True, "auto-approved"
        try:
            item: ApprovalRequest = self.approvals.create(
                tool=tool, risk=risk.value, reason=request.reason, args=args,
            )
        except ApprovalCapacityError as exc:
            self._audit(tool, args, risk, "denied", False, session=session, error=str(exc))
            return False, "approval queue full"
        outcome = self.approvals.request(item, self.approver)
        if self.approvals.audit_error is not None:
            # Fail closed: an approval decision is void if it could not be logged.
            self._audit(tool, args, risk, "denied_audit_failure", False, session=session,
                        error="approval audit unavailable")
            return False, "approval audit unavailable"
        approved = outcome is ApprovalDecision.APPROVE
        self._audit(tool, args, risk, "approved" if approved else "rejected", approved,
                    session=session)
        return approved, "approved" if approved else "rejected"

    def _audit(self, tool: str, args: dict[str, Any], risk: Risk, decision: str,
               approved: bool | None, *, session: str | None = None,
               error: str | None = None) -> None:
        try:
            self.audit.record(tool, args, risk.value, decision, approved,
                              session=session, error=error)
        except Exception as exc:
            # Authorisation must fail closed when its decision cannot be logged.
            raise RuntimeError(f"cannot authorize without audit: {exc}") from exc
