"""Self-test for Javes core: permissions, audit, memory, router, brain parsing.

Run: python -m pytest tests/ -q   (or)   python tests/test_core.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.brain import STOP_SEQUENCES, extract_tool_call
from core.memory import LongTermMemory, ShortTermMemory
from core.tool_router import ToolRouter
from core import reflex
from security.audit import AuditLog
from security.permissions import (
    Decision,
    PermissionManager,
    PermissionPolicy,
    PermissionRequest,
    Risk,
)
from tools.base import Tool


def _tmp(name: str) -> Path:
    d = Path(tempfile.mkdtemp(prefix="javes_test_"))
    return d / name


def test_risk_classification_escalates():
    policy = PermissionPolicy()
    assert policy.classify("write_file", {"content": "hi"}, Risk.MEDIUM) == Risk.MEDIUM
    assert policy.classify("run_terminal", {"command": "rm -rf /"}, Risk.MEDIUM) == Risk.DANGEROUS
    assert policy.classify("run_terminal", {"command": "deploy live"}, Risk.SAFE) == Risk.DANGEROUS


def test_short_keywords_do_not_false_positive():
    """Regression: 'rm' must not match 'crm', 'form', 'confirm', etc."""
    policy = PermissionPolicy()
    assert policy.classify("crm_list_clients", {}, Risk.SAFE) == Risk.SAFE
    assert policy.classify("crm_add_client", {"name": "Globex"}, Risk.MEDIUM) == Risk.MEDIUM
    assert policy.classify("run_terminal", {"command": "echo confirm"}, Risk.MEDIUM) == Risk.MEDIUM


def test_dangerous_requires_confirmation_and_can_be_denied():
    audit = AuditLog(_tmp("audit.sqlite3"))
    policy = PermissionPolicy()
    pm = PermissionManager(policy, audit, approver=lambda req: False)
    tool = Tool("send_email", "send", Risk.DANGEROUS, lambda **k: "sent")
    router = ToolRouter(pm, audit)
    router.register(tool)
    result = router.dispatch("send_email", {"to": "a@b.c"})
    assert not result.ok
    assert "rejected" in (result.error or "")
    rows = audit.recent()
    assert rows and rows[0]["decision"] == "rejected"


def test_dangerous_approved_runs():
    audit = AuditLog(_tmp("audit.sqlite3"))
    pm = PermissionManager(PermissionPolicy(), audit, approver=lambda req: True)
    tool = Tool("send_email", "send", Risk.DANGEROUS, lambda **k: "sent")
    router = ToolRouter(pm, audit)
    router.register(tool)
    result = router.dispatch("send_email", {"to": "a@b.c"})
    assert result.ok and result.output == "sent"


def test_safe_tool_auto_allowed_no_prompt():
    audit = AuditLog(_tmp("audit.sqlite3"))
    calls = {"n": 0}

    def approver(req):
        calls["n"] += 1
        return True

    pm = PermissionManager(PermissionPolicy(), audit, approver=approver)
    tool = Tool("get_time", "time", Risk.SAFE, lambda **k: "12:00")
    router = ToolRouter(pm, audit)
    router.register(tool)
    result = router.dispatch("get_time", {})
    assert result.ok and calls["n"] == 0


def test_sandbox_path_escape_blocked():
    audit = AuditLog(_tmp("audit.sqlite3"))
    pm = PermissionManager(PermissionPolicy(), audit)
    pm.set_denylist(["/etc"])
    assert pm.check_path("/etc/passwd") is False
    assert pm.check_path(str(ROOT / "main.py")) is True


def test_memory_roundtrip_and_search():
    ltm = LongTermMemory(_tmp("memory.sqlite3"))
    ltm.remember("my favourite language is Python", key="lang")
    ltm.remember("I live in Nairobi")
    assert ltm.count() == 2
    assert ltm.lookup_key("lang") == ["my favourite language is Python"]
    hits = ltm.search("what programming language do I like", limit=2)
    assert any("Python" in h for h in hits), hits
    ltm.close()


def test_short_term_memory_bounded():
    stm = ShortTermMemory(max_turns=2)
    for i in range(10):
        stm.add("user", f"msg {i}")
    assert len(stm.messages()) <= 4


def test_tool_call_extraction():
    assert extract_tool_call('{"tool": "get_time", "args": {}}')["tool"] == "get_time"
    assert extract_tool_call('sure! {"tool":"get_weather","args":{"city":"Paris"}}')["args"] == {"city": "Paris"}
    assert extract_tool_call("just talking, no tools") is None
    assert extract_tool_call("{not valid json") is None


class _FakeLLM:
    """Records chat-completion calls and returns scripted replies."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def create_chat_completion(self, **kwargs):
        self.calls.append(kwargs)
        content = self.replies.pop(0)
        return {"choices": [{"message": {"content": content, "role": "assistant"}}],
                "usage": {}}


def _fake_brain(replies, use_grammar=True):
    from core.brain import Brain

    b = Brain.__new__(Brain)  # skip model loading entirely
    b.loaded = True
    b.max_tokens = 64
    b.temperature = 0.4
    b.use_grammar = use_grammar
    b.llm = _FakeLLM(replies)
    return b


def test_brain_chat_uses_stop_sequences_and_fast_path():
    """A clean reply must terminate on the end-of-turn marker, single pass,
    without paying the (2x slower) GBNF grammar cost."""
    b = _fake_brain(["Hello. I am Javes.<|eot_id|>and then I kept rambling"])
    reply = b.chat([{"role": "user", "content": "hi"}])
    assert reply.tool_call is None
    assert "<|eot_id|>" not in reply.text
    assert "rambling" not in reply.text
    assert len(b.llm.calls) == 1
    assert b.llm.calls[0].get("stop") == list(STOP_SEQUENCES)
    assert "grammar" not in b.llm.calls[0]


def test_brain_chat_grammar_repairs_invalid_tool_json():
    """If the model *attempts* a tool call but emits broken JSON, the grammar
    retry must produce a parseable tool call."""
    b = _fake_brain([
        '{"tool": "get_time", "args": {',  # broken first attempt
        '{"tool": "get_time", "args": {"what": "time"}}<|eot_id|>',
    ])
    reply = b.chat([{"role": "user", "content": "what time is it?"}])
    assert reply.tool_call == {"tool": "get_time", "args": {"what": "time"}}
    assert len(b.llm.calls) == 2
    assert "grammar" in b.llm.calls[1]


def test_brain_chat_valid_tool_json_skips_grammar():
    """A valid tool call on the first pass must NOT trigger a grammar retry."""
    b = _fake_brain(['{"tool": "get_time", "args": {"what": "time"}}'])
    reply = b.chat([{"role": "user", "content": "time?"}])
    assert reply.tool_call is not None
    assert len(b.llm.calls) == 1
    assert "grammar" not in b.llm.calls[0]


def test_router_unknown_tool():
    audit = AuditLog(_tmp("audit.sqlite3"))
    pm = PermissionManager(PermissionPolicy(), audit)
    router = ToolRouter(pm, audit)
    result = router.dispatch("does_not_exist", {})
    assert not result.ok


def test_reflex_calc():
    assert reflex.classify("what is 17 times 23 plus 100")["text"].endswith("= 491")
    assert reflex.classify("what is 2 to the power of 10")["text"].endswith("= 1024")
    assert reflex.classify("what is today") == {}


def test_reflex_write_read_run():
    w = reflex.classify("create a python script hello.py that prints hi")
    assert w["kind"] == "write" and w["path"] == "hello.py"
    r = reflex.classify("read the file note.txt")
    assert r["kind"] == "tool" and r["call"]["args"]["path"] == "note.txt"
    run = reflex.classify("run python hello.py")
    assert run["kind"] == "tool" and run["call"]["tool"] == "run_terminal"
    assert reflex.classify("how are you?") == {}


def test_reflex_research_intent():
    plan = reflex.classify("tell me something new")
    assert plan["kind"] == "tool" and plan["call"]["tool"] == "research_web"


def test_reflex_common_real_work_tools():
    weather = reflex.classify("what's the weather in Paris?")
    assert weather["call"] == {"tool": "get_weather", "args": {"city": "Paris"}}

    time_plan = reflex.classify("what time is it?")
    assert time_plan["call"]["tool"] == "get_time"

    date_plan = reflex.classify("what day is it today?")
    assert date_plan["call"]["args"]["what"] == "date"

    search = reflex.classify("search for python 3.13 release notes")
    assert search["call"]["tool"] == "search_web"
    assert "python 3.13" in search["call"]["args"]["query"]

    play = reflex.classify("play some jazz")
    assert play["call"]["tool"] == "play_media"

    shot = reflex.classify("take a screenshot")
    assert shot["call"]["tool"] == "capture_screen"

    tests = reflex.classify("run the project tests")
    assert tests["call"]["tool"] == "run_tests"


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = failed = 0
    for fn in fns:
        try:
            fn()
            print(f"  PASS  {fn.__name__}")
            passed += 1
        except Exception as exc:
            print(f"  FAIL  {fn.__name__}: {type(exc).__name__}: {exc}")
            failed += 1
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_run_all())
