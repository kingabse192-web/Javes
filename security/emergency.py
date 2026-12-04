"""Global Emergency Stop controller for Javes.

One process-wide instance is shared by the assistant, tool router, approval
manager, HUD, voice loop, computer control and Telegram. It is deliberately
**cooperative**: Python cannot forcibly kill arbitrary running threads safely,
so active work must check :meth:`check` / :meth:`stopped` and registered stop
callbacks (audio, automation loops) are given a bounded deadline.

* Activation is idempotent, always audited, and aborts pending approvals.
* Reset requires a process-generated secret plus an explicit confirmation
  phrase -- caller-supplied booleans or identities are never sufficient.
* Callback failures/timeouts are audited, never silently swallowed.
"""

from __future__ import annotations

import hmac
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from security.audit import AuditLog

RESET_PHRASE = "RESET EMERGENCY STOP"


class EmergencyStopError(RuntimeError):
    """Raised when an operation is attempted while Javes is stopped."""


class EmergencyAuthenticationError(EmergencyStopError):
    """Raised when a reset attempt lacks valid human authorisation."""


@dataclass(frozen=True)
class StopRecord:
    id: str
    ts: str
    reason: str
    actor: str
    action: str  # "activated" | "reset"


class EmergencyStop:
    def __init__(self, audit: AuditLog | None = None):
        self._event = threading.Event()
        self._lock = threading.RLock()
        self._callbacks: dict[str, tuple[Callable[[], None], float]] = {}
        self._reset_callbacks: dict[str, Callable[[], None]] = {}
        self._reset_token = secrets.token_urlsafe(32)
        self._audit = audit
        self._records: deque[StopRecord] = deque(maxlen=200)
        self._last_activation: StopRecord | None = None

    # ------------------------------------------------------------------ config
    def set_audit(self, audit: AuditLog | None) -> None:
        self._audit = audit

    def reset_token(self) -> str:
        """Return the reset secret. Only for process startup wiring."""
        return self._reset_token

    # ------------------------------------------------------------------ state
    @property
    def stopped(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        """Raise if Javes has been emergency-stopped."""
        if self._event.is_set():
            raise EmergencyStopError("Emergency Stop is active; all tool execution is blocked")

    @property
    def last_activation(self) -> StopRecord | None:
        return self._last_activation

    # --------------------------------------------------------------- callbacks
    def register_callback(
        self, name: str, callback: Callable[[], None], *, timeout: float = 2.0
    ) -> None:
        with self._lock:
            self._callbacks[str(name)] = (callback, max(0.05, float(timeout)))

    def unregister_callback(self, name: str) -> None:
        with self._lock:
            self._callbacks.pop(str(name), None)

    def register_reset_callback(self, name: str, callback: Callable[[], None]) -> None:
        """Run only after an authenticated reset (e.g. clear abort flags)."""
        with self._lock:
            self._reset_callbacks[str(name)] = callback

    # -------------------------------------------------------------- activation
    def activate(self, reason: str = "human operator", actor: str = "human") -> StopRecord:
        """Stop everything. Idempotent: repeated activations return the first record."""
        with self._lock:
            if self._last_activation is not None and self._event.is_set():
                return self._last_activation
            record = StopRecord(
                id=secrets.token_urlsafe(16),
                ts=datetime.now(timezone.utc).isoformat(),
                reason=str(reason)[:400],
                actor=str(actor)[:120],
                action="activated",
            )
            self._event.set()
            self._last_activation = record
            self._records.append(record)
        self._record_audit("emergency_stop.activate", record, ok=True)
        self._run_callbacks()
        return record

    def _run_callbacks(self) -> list[str]:
        """Dispatch stop callbacks without blocking activation indefinitely."""
        problems: list[str] = []
        with self._lock:
            callbacks = list(self._callbacks.items())
        for name, (callback, timeout) in callbacks:
            box: dict[str, Any] = {}

            def run(cb: Callable[[], None] = callback) -> None:
                try:
                    cb()
                except Exception as exc:  # must be audited, never silent
                    box["error"] = f"{type(exc).__name__}: {exc}"

            worker = threading.Thread(target=run, name=f"javes-stop-{name}", daemon=True)
            worker.start()
            worker.join(timeout=timeout)
            if worker.is_alive():
                problems.append(f"{name}: callback exceeded {timeout}s")
            elif "error" in box:
                problems.append(f"{name}: {box['error']}")
        if problems:
            self._record_audit("emergency_stop.callback_error", None, ok=False,
                               error="; ".join(problems))
        return problems

    # ------------------------------------------------------------------ reset
    def reset(
        self,
        token: str,
        *,
        confirmation: str = "",
        reason: str = "operator authorisation",
        actor: str = "human",
    ) -> bool:
        """Clear the stop state. Requires the process secret AND exact phrase."""
        if not hmac.compare_digest(self._reset_token, str(token or "")):
            self._record_audit("emergency_stop.reset_denied", None, ok=False,
                               error="invalid reset credential")
            return False
        if confirmation.strip().upper() != RESET_PHRASE:
            self._record_audit("emergency_stop.reset_denied", None, ok=False,
                               error="missing confirmation phrase")
            return False
        with self._lock:
            self._event.clear()
            record = StopRecord(
                id=secrets.token_urlsafe(16),
                ts=datetime.now(timezone.utc).isoformat(),
                reason=str(reason)[:400],
                actor=str(actor)[:120],
                action="reset",
            )
            self._last_activation = None
            self._records.append(record)
            reset_callbacks = list(self._reset_callbacks.items())
        for name, callback in reset_callbacks:
            try:
                callback()
            except Exception as exc:
                self._record_audit("emergency_stop.reset_callback_error", None, ok=False,
                                   error=f"{name}: {type(exc).__name__}: {exc}")
        self._record_audit("emergency_stop.reset", record, ok=True)
        return True

    # ------------------------------------------------------------------- views
    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._records)[-max(0, min(int(limit), 200)):]
        return [vars(r) for r in reversed(items)]

    def status(self) -> dict[str, Any]:
        return {
            "stopped": self.stopped,
            "activated_at": self._last_activation.ts if self._last_activation else None,
            "activation_id": self._last_activation.id if self._last_activation else None,
            "reason": self._last_activation.reason if self._last_activation else None,
            "callbacks": len(self._callbacks),
        }

    def _record_audit(self, tool: str, record: StopRecord | None, *, ok: bool,
                      error: str | None = None) -> None:
        if self._audit is None:
            return
        try:
            self._audit.record(
                tool=tool,
                args={"record": vars(record)} if record else {},
                risk="dangerous",
                decision="executed" if ok else "failed",
                approved=ok,
                ok=ok,
                error=error,
            )
        except Exception:
            # Emergency Stop must remain operable even if the log is full; the
            # in-memory record above is the authoritative local trail.
            import sys

            print("[emergency] audit write failed; in-memory record retained", file=sys.stderr)


# Process-wide singleton -----------------------------------------------------
_SINGLETON: EmergencyStop | None = None
_SINGLETON_LOCK = threading.Lock()


def get_emergency_stop(audit: AuditLog | None = None) -> EmergencyStop:
    global _SINGLETON
    with _SINGLETON_LOCK:
        if _SINGLETON is None:
            _SINGLETON = EmergencyStop(audit)
        elif audit is not None:
            _SINGLETON.set_audit(audit)
        return _SINGLETON
