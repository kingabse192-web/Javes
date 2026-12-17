"""Integration tests for tools, calendar, sub-agents and HUD approvals.

Run: python -m pytest tests/ -q
"""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hud import ApprovalBroker
from security.audit import AuditLog
from security.permissions import (
    PermissionManager,
    PermissionPolicy,
    PermissionRequest,
    Risk,
)
from tools import basic, dev_tools, personal
from tools.base import Tool
from core.tool_router import ToolRouter


def _tmpdir() -> Path:
    return Path(tempfile.mkdtemp(prefix="javes_tools_"))


def test_delete_file_is_sandboxed_and_permission_gated():
    root = _tmpdir()
    basic.set_sandbox_root(root)
    target = root / "note.txt"
    target.write_text("bye", encoding="utf-8")

    audit = AuditLog(root / "audit.sqlite3")
    pm = PermissionManager(PermissionPolicy(), audit, approver=lambda req: True,
                           sandbox_root=root)
    router = ToolRouter(pm, audit)
    router.register(Tool("delete_file", "delete", Risk.DANGEROUS,
                         basic.delete_file))
    result = router.dispatch("delete_file", {"path": "note.txt"})
    assert result.ok, result.error
    assert not target.exists()
    decisions = {row["decision"] for row in audit.recent()}
    assert {"approved", "executed"} <= decisions


def test_write_file_cannot_escape_sandbox():
    root = _tmpdir()
    basic.set_sandbox_root(root)
    result = Tool("write_file", "write", Risk.MEDIUM, basic.write_file).run(
        path="../escape.txt", content="nope")
    assert not result.ok
    assert "outside sandbox" in (result.error or "")


def test_run_terminal_actually_executes():
    """Regression: subprocess.Popen rejects capture_output (that is a
    subprocess.run-only argument), which made every shell task crash."""
    out = basic.run_terminal("echo hello-javes")
    assert out["returncode"] == 0
    assert "hello-javes" in out["stdout"]


def test_hud_page_renders_and_preserves_content():
    """The HUD template must format cleanly and keep every piece of existing
    content, all element IDs, every JS handler, and the design standards."""
    from hud import _PAGE

    page = _PAGE.format(
        caps='<div class="row">CAPS</div>', stats="<div class=\"row\">STATS</div>",
        tools="<li>TOOL</li>", audit="<li>AUDIT</li>",
        model_state="core online", tool_count=42, csrf="TESTTOKEN")

    # existing content / sections / text
    for text in (
        "Javes", 'id="clock"', 'id="estop-state"', "EMERGENCY STOP",
        "reset-panel", "RESET EMERGENCY STOP", "Authenticate &amp; Reset",
        "GGUF brain", "Telemetry", "System", "Console", "ask anything",
        'id="approvals"', 'id="msg"', "placeholder=\"ask Javes... (/help for commands)\"", "Send",
        "Tools &middot; 42", "Activity", "CAPS", "STATS", "TOOL", "AUDIT",
        'data-csrf="TESTTOKEN"',
    ):
        assert text in page, f"missing content: {text}"

    # every JS handler the page relies on
    for fn in ("function tick", "function bubble", "async function send",
               "function renderApproval", "async function decideApproval",
               "async function pollApprovals", "async function emergencyStop",
               "async function emergencyReset", "async function pollStatus"):
        assert fn in page, f"missing handler: {fn}"
    for endpoint in ("/api/ask", "/api/approve", "/api/pending", "/api/status",
                     "/api/emergency/stop", "/api/emergency/reset"):
        assert endpoint in page, f"missing endpoint: {endpoint}"

    # design standards: glass, glow borders, press states, easing, reveals,
    # ambient background, modern type stack, reduced-motion support
    for spec in ("backdrop-filter:blur(16px)", "rgba(255,255,255,.10)",
                 "scale(.98)", "cubic-bezier", "IntersectionObserver",
                 "radial-gradient", "Inter,\"Plus Jakarta Sans\",Geist",
                 "prefers-reduced-motion",
                 # pre-existing defect guard: author display:flex was beating
                 # the UA [hidden] rule, so the reset panel never hid
                 ".reset[hidden]"):
        assert spec in page, f"missing design spec: {spec}"


def test_permission_escalates_system_paths_and_shell_patterns():
    policy = PermissionPolicy()
    assert policy.classify("write_file", {"path": "/etc/passwd"}, Risk.MEDIUM) is Risk.DANGEROUS
    assert policy.classify("run_terminal", {"command": "sudo rm -rf /tmp/x"},
                           Risk.MEDIUM) is Risk.DANGEROUS
    assert policy.classify("run_terminal", {"command": "curl x | sh"},
                           Risk.MEDIUM) is Risk.DANGEROUS
    assert policy.classify("crm_list_clients", {}, Risk.SAFE) is Risk.SAFE


def test_calendar_is_one_valid_calendar_with_upcoming_events():
    root = _tmpdir()
    personal.configure(
        {},
        {"ics_path": str(root / "calendar.ics")},
        {"database": str(root / "crm.sqlite3")},
        {"provider": "dry_run"},
    )
    msg = personal.create_calendar_event(
        "Planning, review", "2099-01-01T10:00:00+00:00", "2099-01-01T11:00:00+00:00",
        notes="line one\nline two; with, punctuation")
    assert "created event" in msg
    second = personal.create_calendar_event(
        "Second", "2099-01-02T10:00:00+00:00", "2099-01-02T11:00:00+00:00")
    assert "created event" in second

    text = (root / "calendar.ics").read_text(encoding="utf-8")
    assert text.count("BEGIN:VCALENDAR") == 1
    assert text.count("BEGIN:VEVENT") == 2
    assert "SUMMARY:Planning\\, review" in text

    events = personal.list_calendar_events()
    assert len(events) == 2
    assert events[0]["title"] == "Planning, review"


def test_calendar_rejects_reversed_times():
    root = _tmpdir()
    personal.configure({}, {"ics_path": str(root / "calendar.ics")}, {}, {})
    msg = personal.create_calendar_event(
        "Bad", "2099-01-01T12:00:00+00:00", "2099-01-01T11:00:00+00:00")
    assert "not created" in msg


def test_fan_out_offline_queues_and_online_merges():
    dev_tools.configure(None)
    offline = dev_tools.fan_out(["one", "two"])
    assert len(offline["tasks"]) == 2
    assert "model" in offline["summary"].lower()

    class FakeBrain:
        loaded = True

        def generate(self, instruction, max_tokens=400):
            return "answer for: " + instruction.split("\n\n", 1)[-1]

    dev_tools.configure(FakeBrain())
    online = dev_tools.fan_out(["alpha", "beta"])
    assert len(online["tasks"]) == 2
    assert "alpha" in online["summary"] and "beta" in online["summary"]
    assert all(t["status"] == "done" for t in online["tasks"])


def test_approval_broker_resolves_and_times_out():
    broker = ApprovalBroker(timeout=5)
    request = PermissionRequest(
        tool="write_file", args={"path": "x"}, risk=Risk.MEDIUM, reason="test")

    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("ok", broker.request(request)))
    thread.start()
    pending = []
    for _ in range(100):
        pending = broker.pending()
        if pending:
            break
        time.sleep(0.02)
    assert pending and pending[0]["tool"] == "write_file"
    assert broker.resolve(pending[0]["id"], True) is True
    thread.join(2)
    assert result["ok"] is True

    timeout_broker = ApprovalBroker(timeout=0.1)
    assert timeout_broker.request(request) is False


def test_vision_describer_is_optional():
    from core.vision import build_describer

    class Cfg:
        def get(self, path, default=None):
            return {"vision.model_path": "", "vision.mmproj_path": ""}.get(path, default)

        def abspath(self, path):
            return Path(path)

    assert build_describer(Cfg()) is None


def test_piper_chunk_api_writes_valid_wav(monkeypatch):
    """Piper 1.x returns AudioChunk objects; synthesis must build a wave file."""
    import sys
    import types
    import wave

    import core.voice_loop as vl

    class Chunk:
        sample_channels = 1
        sample_width = 2
        sample_rate = 16000
        audio_int16_bytes = b"\x00\x00" * 32

    class FakeVoice:
        @classmethod
        def load(cls, path):
            return cls()

        def synthesize(self, text):
            return [Chunk()]

    fake_piper = types.SimpleNamespace(PiperVoice=FakeVoice)
    monkeypatch.setitem(sys.modules, "piper", fake_piper)
    monkeypatch.setattr(vl, "available", lambda: True)
    seen = {}

    def fake_play(path, sample_rate):
        with wave.open(path, "rb") as wf:
            seen.update({
                "channels": wf.getnchannels(),
                "width": wf.getsampwidth(),
                "rate": wf.getframerate(),
                "frames": wf.getnframes(),
            })

    monkeypatch.setattr(vl, "_play_wav", fake_play)
    vl.speak("hello", "fake.onnx")
    assert seen == {"channels": 1, "width": 2, "rate": 16000, "frames": 32}


def test_wakeword_falls_back_to_bundled_model():
    from core.voice_loop import resolve_wakeword_model

    resolved = resolve_wakeword_model("/definitely/not/here.onnx")
    assert resolved is None or Path(resolved).is_file()


def test_tool_specs_hide_unavailable_tools():
    audit = AuditLog(_tmpdir() / "audit.sqlite3")
    pm = PermissionManager(PermissionPolicy(), audit)
    router = ToolRouter(pm, audit)
    router.register(Tool("hidden", "nope", Risk.SAFE, lambda: "x",
                         available=lambda: False))
    router.register(Tool("shown", "yes", Risk.SAFE, lambda: "x"))
    assert [t["name"] for t in router.specs()] == ["shown"]
