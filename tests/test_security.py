"""Stage 3 security-hardening regression tests.

These tests target the exact weaknesses identified during independent review:
permission engine, tool router, approval manager, emergency stop and audit log.
They are real unit/integration tests (no mocks of the security components
themselves, except where a failing dependency is deliberately simulated).
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
import sys

sys.path.insert(0, str(ROOT))

from core.tool_router import ToolRegistrationError, ToolRouter
from hud import ApprovalBroker
from security.approval import (
    ApprovalCapacityError,
    ApprovalDecision,
    ApprovalManager,
    canonical_args_hash,
    coerce_decision,
)
from security.audit import AuditLog
from security.emergency import EmergencyStop
from security.permissions import (
    Decision,
    PermissionManager,
    PermissionPolicy,
    PermissionRequest,
    Risk,
)
from tools.base import Tool


@pytest.fixture(autouse=True)
def _isolated_emergency():
    """Keep the process-wide singleton from leaking between tests."""
    from security import emergency as mod

    with mod._SINGLETON_LOCK:
        mod._SINGLETON = None
    yield
    with mod._SINGLETON_LOCK:
        mod._SINGLETON = None


def _audit(tmp_path: Path) -> AuditLog:
    return AuditLog(tmp_path / "audit.sqlite3")


# ------------------------------------------------------------- Permission engine
def test_policy_is_immutable():
    policy = PermissionPolicy()
    with pytest.raises(FrozenInstanceError):
        policy.require_confirmation = False
    with pytest.raises(AttributeError):
        policy.auto_approve.add("send_email")


def test_medium_always_requires_confirmation_unless_explicitly_allowed():
    request = PermissionRequest("write_file", {}, Risk.MEDIUM, "x")
    assert PermissionPolicy(require_confirmation=False).decide(request) is Decision.CONFIRM
    allowed = PermissionPolicy(require_confirmation=False,
                               medium_auto_approve=frozenset({"write_file"}))
    assert allowed.decide(request) is Decision.ALLOW


def test_safe_tools_never_invoke_approver(tmp_path: Path):
    calls: list[object] = []
    log = _audit(tmp_path)
    pm = PermissionManager(PermissionPolicy(), log, approver=lambda r: calls.append(r) or True)
    router = ToolRouter(pm, log)
    router.register(Tool("get_time", "time", Risk.SAFE, lambda: "12:00"))
    assert router.dispatch("get_time").ok
    assert calls == []


def test_safe_and_dangerous_paths(tmp_path: Path):
    calls: list[object] = []
    log = _audit(tmp_path)
    pm = PermissionManager(PermissionPolicy(), log, approver=lambda r: calls.append(r) or True)
    router = ToolRouter(pm, log)
    router.register(Tool("get_time", "time", Risk.SAFE, lambda: "12:00"))
    router.register(Tool("send_email", "mail", Risk.DANGEROUS, lambda: "sent"))
    assert router.dispatch("get_time").ok
    assert calls == []
    assert router.dispatch("send_email").ok
    assert len(calls) == 1


def test_dangerous_auto_approve_requires_explicit_operator_flag(tmp_path: Path):
    log = _audit(tmp_path)
    req = PermissionRequest("delete_file", {"path": "x"}, Risk.DANGEROUS, "x")
    policy = PermissionPolicy(auto_approve=frozenset({"delete_file"}))
    assert policy.decide(req) is Decision.CONFIRM
    explicit = PermissionPolicy(auto_approve=frozenset({"delete_file"}),
                                allow_dangerous_auto_approve=True)
    assert explicit.decide(req) is Decision.ALLOW


def test_command_structure_escalates_and_no_prefix_allowlisting(tmp_path: Path):
    policy = PermissionPolicy()
    assert policy.classify("run_terminal", {"command": "echo hi"}, Risk.MEDIUM) is Risk.MEDIUM
    for command in ("echo hi && rm -rf /tmp/x", "echo hi; whoami", "echo `id`",
                    "echo $(whoami)", "echo 'unbalanced"):
        assert policy.classify("run_terminal", {"command": command},
                               Risk.MEDIUM) is Risk.DANGEROUS


def test_app_allowlist_is_exact_not_substring(tmp_path: Path):
    pm = PermissionManager(PermissionPolicy(), _audit(tmp_path))
    assert pm.check_app("whatever") is True  # no allowlist configured
    pm.set_allowed_apps({"notepad": "", "code": ""})
    assert pm.check_app("Notepad") is True
    assert pm.check_app("notepad.exe") is False
    assert pm.check_app("notepad ++") is False


def test_symlink_escape_blocked(tmp_path: Path):
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    os.symlink(outside, sandbox / "link")
    pm = PermissionManager(PermissionPolicy(), _audit(tmp_path), sandbox_root=sandbox)
    assert pm.check_path(str(sandbox / "link")) is False
    assert pm.check_path(str(sandbox / "ok.txt")) is True


# --------------------------------------------------------------- Approval manager
def test_request_ids_are_long_and_unique(tmp_path: Path):
    mgr = ApprovalManager(_audit(tmp_path))
    a = mgr.create("send_email", "dangerous", "test", {})
    b = mgr.create("send_email", "dangerous", "test", {})
    assert a.id != b.id
    assert len(a.id) >= 20
    assert all(c.isalnum() or c in "-_" for c in a.id)


def test_request_bound_to_exact_arguments(tmp_path: Path):
    mgr = ApprovalManager(_audit(tmp_path))
    item = mgr.create("send_email", "dangerous", "test", {"to": "a@b.c", "amount": 10})
    assert item.matches_args({"amount": 10, "to": "a@b.c"})
    assert not item.matches_args({"to": "a@b.c", "amount": 11})
    assert not item.matches_args({"to": "a@b.c"})
    assert canonical_args_hash({"a": 1}) != canonical_args_hash({"a": 2})


def test_arbitrary_truthy_handler_response_is_denied(tmp_path: Path):
    log = _audit(tmp_path)
    mgr = ApprovalManager(log)
    item = mgr.create("send_email", "dangerous", "test", {})
    decision = mgr.request(item, lambda req: object())
    assert decision is ApprovalDecision.DENY
    rows = log.recent(50)
    assert any(r["decision"] == "approval_invalid_response" for r in rows)


def test_strict_decision_coercion():
    assert coerce_decision(True) is ApprovalDecision.APPROVE
    assert coerce_decision(False) is ApprovalDecision.DENY
    assert coerce_decision("approve") is ApprovalDecision.APPROVE
    assert coerce_decision("no") is ApprovalDecision.DENY
    for bogus in (object(), 1, [], {}, "maybe", None):
        assert coerce_decision(bogus) is None


def test_resolve_requires_authenticated_credential(tmp_path: Path):
    log = _audit(tmp_path)
    mgr = ApprovalManager(log)
    creds = mgr.register_approver("test-ui")
    item = mgr.create("send_email", "dangerous", "test", {})
    assert mgr.resolve(item.id, ApprovalDecision.APPROVE, "forged") is False
    assert mgr.is_pending(item.id)
    assert mgr.resolve(item.id, ApprovalDecision.APPROVE, creds.secret) is True
    assert not mgr.is_pending(item.id)
    assert any(r["decision"] == "approval_auth_failed" for r in log.recent(50))


def test_first_resolution_wins_race(tmp_path: Path):
    mgr = ApprovalManager(_audit(tmp_path))
    creds = mgr.internal_credentials()
    item = mgr.create("send_email", "dangerous", "test", {})
    assert mgr.resolve(item.id, ApprovalDecision.APPROVE, creds.secret) is True
    assert mgr.resolve(item.id, ApprovalDecision.DENY, creds.secret) is False
    assert mgr.request(item, None) is ApprovalDecision.APPROVE


def test_approval_timeout_denies(tmp_path: Path):
    log = _audit(tmp_path)
    mgr = ApprovalManager(log, timeout=0.1)
    item = mgr.create("send_email", "dangerous", "test", {})
    assert mgr.request(item, None) is ApprovalDecision.DENY
    assert any(r["decision"] == "approval_timeout" for r in log.recent(50))


def test_pending_and_history_are_bounded(tmp_path: Path):
    mgr = ApprovalManager(_audit(tmp_path), max_pending=2, max_history=3)
    mgr.create("x", "dangerous", "a", {})
    mgr.create("x", "dangerous", "b", {})
    with pytest.raises(ApprovalCapacityError):
        mgr.create("x", "dangerous", "c", {})
    creds = mgr.internal_credentials()
    for item in list(mgr.pending()):
        mgr.resolve(item["id"], ApprovalDecision.APPROVE, creds.secret)
    assert len(mgr.history()) <= 3


def test_hud_broker_shares_manager_and_rejects_invalid_decision(tmp_path: Path):
    mgr = ApprovalManager(_audit(tmp_path), timeout=5)
    broker = ApprovalBroker(manager=mgr)
    item = mgr.create("write_file", "medium", "test", {"path": "x"})
    box: list[object] = []

    def wait():
        box.append(mgr.request(item, broker.request))

    thread = threading.Thread(target=wait)
    thread.start()
    for _ in range(100):
        if broker.pending():
            break
        time.sleep(0.02)
    assert broker.pending()[0]["id"] == item.id
    assert broker.resolve(item.id, "maybe") is False
    assert broker.resolve(item.id, True) is True
    thread.join(3)
    assert box == [ApprovalDecision.APPROVE]


# ---------------------------------------------------------------- Emergency Stop
def test_emergency_stop_blocks_execution_and_is_audited(tmp_path: Path):
    log = _audit(tmp_path)
    stop = EmergencyStop(log)
    pm = PermissionManager(PermissionPolicy(), log, approver=lambda r: True, emergency=stop)
    router = ToolRouter(pm, log)
    router.register(Tool("get_time", "time", Risk.SAFE, lambda: "12:00"))
    assert router.dispatch("get_time").ok
    stop.activate("test")
    result = router.dispatch("get_time")
    assert not result.ok and "Emergency Stop" in result.error
    assert stop.last_activation is not None
    assert any(r["tool"] == "emergency_stop.activate" for r in log.recent(50))


def test_emergency_stop_cancels_pending_approvals(tmp_path: Path):
    log = _audit(tmp_path)
    mgr = ApprovalManager(log, timeout=30)
    stop = EmergencyStop(log)
    stop.register_callback("approvals", lambda: mgr.cancel_all("emergency stop"), timeout=2)
    mgr.create("send_email", "dangerous", "test", {})
    assert len(mgr.pending()) == 1
    stop.activate("test")
    assert mgr.pending() == []


def test_emergency_reset_requires_token_and_exact_phrase(tmp_path: Path):
    log = _audit(tmp_path)
    stop = EmergencyStop(log)
    stop.activate("test")
    assert stop.reset("forged", confirmation="RESET EMERGENCY STOP") is False
    assert stop.reset(stop.reset_token(), confirmation="yes") is False
    assert stop.reset(stop.reset_token(), confirmation="RESET EMERGENCY STOP") is True
    assert stop.stopped is False
    assert any(r["tool"] == "emergency_stop.reset_denied" for r in log.recent(50))


def test_callback_errors_are_audited_not_silent(tmp_path: Path):
    log = _audit(tmp_path)
    stop = EmergencyStop(log)

    def broken():
        raise ValueError("boom")

    stop.register_callback("broken", broken, timeout=1)
    stop.activate("test")
    rows = log.recent(50)
    assert any(r["tool"] == "emergency_stop.callback_error" and "boom" in (r["error"] or "")
               for r in rows)


def test_slow_callback_does_not_block_activation(tmp_path: Path):
    stop = EmergencyStop(_audit(tmp_path))
    release = threading.Event()

    def slow():
        release.wait(10)

    stop.register_callback("slow", slow, timeout=0.05)
    started = time.monotonic()
    stop.activate("test")
    assert time.monotonic() - started < 1.0
    release.set()


def test_reset_callbacks_run_only_after_authentication(tmp_path: Path):
    stop = EmergencyStop(_audit(tmp_path))
    state = {"n": 0}
    stop.register_reset_callback("counter", lambda: state.update(n=state["n"] + 1))
    stop.activate("test")
    assert state["n"] == 0
    stop.reset(stop.reset_token(), confirmation="RESET EMERGENCY STOP")
    assert state["n"] == 1


# ------------------------------------------------------------------- Audit logger
def test_secrets_redacted_at_rest(tmp_path: Path):
    db = tmp_path / "audit.sqlite3"
    log = AuditLog(db)
    log.record("send_email", {"password": "hunter2", "nested": [{"api_key": "sk-abcdefghijklmnop"}]},
               "dangerous", "approved", True)
    raw = sqlite3.connect(db).execute("SELECT args FROM actions").fetchone()[0]
    assert "hunter2" not in raw and "abcdefghijklmnop" not in raw
    assert raw.count("[REDACTED]") == 2


def test_integrity_chain_detects_tampering(tmp_path: Path):
    db = tmp_path / "audit.sqlite3"
    log = AuditLog(db)
    log.record("get_time", {}, "safe", "allow", True)
    log.record("write_file", {"path": "x"}, "medium", "approved", True)
    assert log.verify_chain()["ok"]
    conn = sqlite3.connect(db)
    conn.execute("DROP TRIGGER actions_no_update")
    conn.execute("UPDATE actions SET tool='tampered' WHERE id=1")
    conn.commit()
    conn.close()
    report = AuditLog(db).verify_chain()
    assert not report["ok"]
    assert any("mismatch" in e for e in report["errors"])


def test_append_only_triggers(tmp_path: Path):
    db = tmp_path / "audit.sqlite3"
    log = AuditLog(db)
    log.record("get_time", {}, "safe", "allow", True)
    conn = sqlite3.connect(db)
    with pytest.raises((sqlite3.IntegrityError, sqlite3.OperationalError)):
        conn.execute("UPDATE actions SET tool='x' WHERE id=1")
    with pytest.raises((sqlite3.IntegrityError, sqlite3.OperationalError)):
        conn.execute("DELETE FROM actions WHERE id=1")
    conn.close()


def test_recent_reads_are_bounded(tmp_path: Path):
    log = _audit(tmp_path)
    for i in range(10):
        log.record("x", {"i": i}, "safe", "allow", True)
    assert len(log.recent(10_000_000)) <= 500
    assert log.recent(0) == []


def test_rotation_preserves_hash_chain(tmp_path: Path):
    log = AuditLog(tmp_path / "audit.sqlite3", max_bytes=64 * 1024, max_backups=3)
    for i in range(120):
        log.record("x", {"i": i}, "safe", "allow", True, result="y" * 300)
    report = log.verify_chain()
    assert report["ok"], report
    # Rotation keeps a bounded number of recent files; the active DB holds the
    # newest records and its own chain must verify end-to-end.
    assert 1 <= report["checked"] <= 120
    assert list(tmp_path.glob("audit.sqlite3.*"))
    conn = sqlite3.connect(tmp_path / "audit.sqlite3")
    newest = conn.execute("SELECT MAX(id) FROM actions").fetchone()[0]
    last_args = conn.execute("SELECT args FROM actions ORDER BY id DESC LIMIT 1").fetchone()[0]
    conn.close()
    assert report["checked"] == newest  # every row in the active DB was verified
    assert '"i": 119' in last_args  # the newest write survived rotation


def test_concurrent_instances_keep_one_chain(tmp_path: Path):
    db = tmp_path / "audit.sqlite3"
    a, b = AuditLog(db), AuditLog(db)
    for i in range(20):
        a.record("a", {"i": i}, "safe", "allow", True)
        b.record("b", {"i": i}, "safe", "allow", True)
    a.close()
    b.close()
    report = AuditLog(db).verify_chain()
    assert report["ok"], report
    assert report["checked"] == 40


# -------------------------------------------------------------------- Tool router
def test_duplicate_registration_is_rejected(tmp_path: Path):
    log = _audit(tmp_path)
    router = ToolRouter(PermissionManager(PermissionPolicy(), log), log)
    router.register(Tool("get_time", "a", Risk.SAFE, lambda: "x"))
    with pytest.raises(ToolRegistrationError):
        router.register(Tool("get_time", "b", Risk.SAFE, lambda: "y"))


def test_specs_are_detached_copies(tmp_path: Path):
    log = _audit(tmp_path)
    router = ToolRouter(PermissionManager(PermissionPolicy(), log), log)
    router.register(Tool("get_time", "a", Risk.SAFE, lambda: "x"))
    specs = router.specs()
    specs[0]["name"] = "hacked"
    specs[0]["params"].append({"name": "evil"})
    assert router.specs()[0]["name"] == "get_time"
    assert router.specs()[0]["params"] == []  # lambda with no declared params


def test_strict_argument_validation(tmp_path: Path):
    log = _audit(tmp_path)
    router = ToolRouter(PermissionManager(PermissionPolicy(), log), log)
    router.register(Tool("get_weather", "w", Risk.SAFE, lambda city="": city))
    assert "unknown argument" in router.dispatch("get_weather", {"bogus": 1}).error
    router.register(Tool("write_file", "w", Risk.MEDIUM, lambda path, content: "ok"))
    assert "missing required" in router.dispatch("write_file", {"path": "x"}).error


def test_unknown_tool_default_deny_is_audited(tmp_path: Path):
    log = _audit(tmp_path)
    router = ToolRouter(PermissionManager(PermissionPolicy(), log), log)
    result = router.dispatch("rm_everything", {})
    assert not result.ok and "default-deny" in result.error
    assert any(r["decision"] == "unknown_tool" for r in log.recent(50))


def test_audit_failure_blocks_execution(tmp_path: Path):
    log = _audit(tmp_path)
    called: list[int] = []
    router = ToolRouter(PermissionManager(PermissionPolicy(), log), log)
    router.register(Tool("get_time", "t", Risk.SAFE, lambda: called.append(1) or "12:00"))

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    log.record = fail
    result = router.dispatch("get_time")
    assert not result.ok
    assert "authorization failed" in result.error
    assert called == []


def test_execution_outcome_is_audited_separately(tmp_path: Path):
    log = _audit(tmp_path)
    router = ToolRouter(PermissionManager(PermissionPolicy(), log,
                                          approver=lambda r: True), log)
    router.register(Tool("boom", "b", Risk.DANGEROUS,
                         lambda: (_ for _ in ()).throw(ValueError("boom"))))
    result = router.dispatch("boom")
    assert not result.ok and "boom" in result.error
    rows = log.recent(50)
    assert any(r["decision"] == "approved" for r in rows)
    assert any(r["decision"] == "executed" and r["ok"] == 0 for r in rows)


def test_dispatch_timeout_does_not_block_caller(tmp_path: Path):
    log = _audit(tmp_path)
    router = ToolRouter(PermissionManager(PermissionPolicy(), log), log)
    router.register(Tool("slow", "s", Risk.SAFE, lambda: time.sleep(1)))
    started = time.monotonic()
    result = router.dispatch_with_timeout("slow", {}, timeout=0.05)
    assert time.monotonic() - started < 0.5
    assert "timed out" in result.error
