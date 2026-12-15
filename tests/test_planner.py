"""Tests for the four-stage task planner (core/planner.py).

Run: python -m pytest tests/test_planner.py -q
"""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.planner import (
    MAX_STEPS,
    Step,
    TaskPlanner,
    _digest,
    extract_json,
    normalize_plan,
    topo_levels,
)
from core.tool_router import ToolRouter
from security.audit import AuditLog
from security.permissions import PermissionManager, PermissionPolicy, Risk
from tools.base import Tool


def _tmp(name: str) -> Path:
    return Path(tempfile.mkdtemp(prefix="javes_plan_")) / name


class FakeBrain:
    """Returns scripted replies so tests never need the real GGUF model."""

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    def chat(self, messages, tools=None):  # noqa: ANN001 - mirrors Brain.chat
        self.calls.append(list(messages))
        text = self.replies.pop(0) if self.replies else ""
        return SimpleNamespace(text=text, tool_call=None)


def _router(*tools: Tool) -> ToolRouter:
    audit = AuditLog(_tmp("audit.sqlite3"))
    pm = PermissionManager(PermissionPolicy(), audit)
    router = ToolRouter(pm, audit)
    router.register_all(list(tools))
    return router


def _tool(name: str, func, risk: Risk = Risk.SAFE, description: str = "demo"):
    return Tool(name, description, risk, func)


# --------------------------------------------------------------- extract_json
def test_extract_json_plain_array():
    assert extract_json('[{"id":0,"task":"x"}]') == [{"id": 0, "task": "x"}]


def test_extract_json_fenced_block():
    text = 'Sure!\n```json\n[{"id":0,"task":"x"}]\n```\nhope that helps'
    assert extract_json(text) == [{"id": 0, "task": "x"}]


def test_extract_json_wrapped_in_prose():
    text = 'Here is the plan: [{"id":1,"task":"y"}] and that is all.'
    assert extract_json(text) == [{"id": 1, "task": "y"}]


def test_extract_json_garbage_returns_none():
    assert extract_json("I cannot do that.") is None
    assert extract_json("") is None
    assert extract_json(None) is None  # type: ignore[arg-type]


def test_extract_json_bare_object_becomes_list_later():
    assert extract_json('{"id":0,"task":"x"}') == {"id": 0, "task": "x"}


def test_extract_json_merges_arrays_emitted_on_separate_lines():
    """Regression: the real model wrote one array per line, and taking only
    the first silently dropped the second half of the request."""
    text = ('[{"id":0,"task":"get_time","tool":"get_time","args":{}}]\n'
            '[{"id":1,"task":"git_status","tool":"git_status","args":{}}]')
    got = extract_json(text)
    assert isinstance(got, list) and len(got) == 2, got
    assert got[0]["task"] == "get_time"
    assert got[1]["task"] == "git_status"


def test_extract_json_merges_objects_emitted_on_separate_lines():
    got = extract_json('{"id":0,"task":"a"}\n{"id":1,"task":"b"}')
    assert isinstance(got, list) and len(got) == 2, got
    assert [g["id"] for g in got] == [0, 1]


def test_digest_unwraps_stdout_from_json_result():
    """Tools return JSON with escaped newlines; a small model reads that as
    "nothing there" and calls the result clean. Unwrap it first."""
    raw = ('{"cmd":"git status","returncode":0,'
           '"stdout":"## main\\n M main.py\\n?? core/planner.py\\n","stderr":""}')
    assert "\n M main.py" in _digest(raw), _digest(raw)
    assert "\\n" not in _digest(raw)


def test_digest_passes_plain_results_through():
    assert _digest("just text") == "just text"
    assert _digest("") == ""


# ------------------------------------------------------------ normalize_plan
def test_normalize_accepts_valid_plan():
    steps, err = normalize_plan([
        {"id": 0, "task": "get time", "dep": [], "tool": "get_time", "args": {}},
        {"id": 1, "task": "weather", "dep": [0], "tool": "get_weather"},
    ])
    assert err is None
    assert len(steps) == 2
    assert steps[1].dep == [0]
    assert steps[0].tool == "get_time"


def test_normalize_rejects_duplicate_ids():
    steps, err = normalize_plan([
        {"id": 0, "task": "a"},
        {"id": 0, "task": "b"},
    ])
    assert steps == []
    assert "duplicate" in (err or "")


def test_normalize_rejects_unknown_dependency():
    steps, err = normalize_plan([{"id": 0, "task": "a", "dep": [9]}])
    assert steps == []
    assert "unknown step 9" in (err or "")


def test_normalize_rejects_cycle():
    steps, err = normalize_plan([
        {"id": 0, "task": "a", "dep": [1]},
        {"id": 1, "task": "b", "dep": [0]},
    ])
    assert steps == []
    assert "cycle" in (err or "")


def test_normalize_rejects_too_many_steps():
    raw = [{"id": i, "task": f"s{i}"} for i in range(MAX_STEPS + 1)]
    steps, err = normalize_plan(raw)
    assert steps == []
    assert "limit" in (err or "")


def test_normalize_empty_plan_is_legitimate():
    steps, err = normalize_plan([])
    assert err is None and steps == []


def test_normalize_rejects_non_list():
    steps, err = normalize_plan("just words")
    assert steps == []
    assert "array" in (err or "")


def test_normalize_drops_self_dependency_and_bools():
    steps, err = normalize_plan([{"id": 3, "task": "a", "dep": [3, True, "x"]}])
    assert err is None
    assert steps[0].dep == []


def test_normalize_coerces_string_id():
    steps, err = normalize_plan([{"id": "7", "task": "a"}])
    assert err is None
    assert steps[0].id == 7


# ------------------------------------------------------------- topo_levels
def test_topo_levels_groups_independent_steps():
    steps = [
        Step(id=0, task="a"),
        Step(id=1, task="b"),
        Step(id=2, task="c", dep=[0, 1]),
    ]
    levels = topo_levels(steps)
    assert levels is not None
    assert [s.id for s in levels[0]] == [0, 1]
    assert [s.id for s in levels[1]] == [2]


def test_topo_levels_returns_none_on_cycle():
    steps = [Step(id=0, task="a", dep=[1]), Step(id=1, task="b", dep=[0])]
    assert topo_levels(steps) is None


# ------------------------------------------------------------- select_tool
def test_select_tool_exact_match():
    router = _router(_tool("get_time", lambda: "12:00"))
    planner = TaskPlanner(router, None)
    assert planner.select_tool(Step(id=0, task="t", tool="get_time")) == "get_time"


def test_select_tool_normalises_punctuation():
    router = _router(_tool("get_weather", lambda: "sun"))
    planner = TaskPlanner(router, None)
    # model emits a name with a dash/case difference
    assert planner.select_tool(Step(id=0, task="t", tool="Get-Weather")) == "get_weather"


def test_select_tool_falls_back_to_substring():
    router = _router(_tool("get_weather", lambda: "sun"))
    planner = TaskPlanner(router, None)
    # The model says just "weather", which is a substring of the real name.
    assert planner.select_tool(Step(id=0, task="t", tool="weather")) == "get_weather"


def test_select_tool_unknown_returns_none():
    router = _router(_tool("get_time", lambda: "12:00"))
    planner = TaskPlanner(router, None)
    # Two tokens, only one of which is shared: below the majority threshold.
    assert planner.select_tool(Step(id=0, task="t", tool="time_machine")) is None
    assert planner.select_tool(Step(id=0, task="t", tool="banana")) is None


def test_select_tool_without_requested_tool_is_none():
    router = _router(_tool("get_time", lambda: "12:00"))
    planner = TaskPlanner(router, None)
    assert planner.select_tool(Step(id=0, task="t")) is None


def test_select_tool_falls_back_to_task_text():
    """The 1B model puts the tool name in ``task`` and leaves ``tool`` null.

    Observed for real with ``main.py --plan``; Stage 2 must still resolve it.
    """
    router = _router(_tool("get_time", lambda: "12:00"),
                     _tool("git_status", lambda: "clean"))
    planner = TaskPlanner(router, None)
    assert planner.select_tool(Step(id=0, task="get_time", tool=None)) == "get_time"
    assert planner.select_tool(Step(id=1, task="git_status", tool=None)) == "git_status"


def test_decompose_prompt_lists_every_part_of_a_request():
    """Stage 1 is handed the clause split we computed, so a 1B model does not
    have to notice on its own that the request has two halves."""
    brain = FakeBrain('[{"id":0,"task":"get_time","tool":"get_time","dep":[],"args":{}}]')
    router = _router(_tool("get_time", lambda: "12:00"),
                     _tool("git_status", lambda: "clean"))
    planner = TaskPlanner(router, brain)

    steps, err = planner.decompose(
        "what time is it right now, and what is the git status of this project?")

    assert err is None
    prompt = brain.calls[0][0]["content"]
    assert "2 separate parts" in prompt, prompt
    assert "git status of this project" in prompt, prompt


# ------------------------------------------------------------------ run()
def test_run_executes_each_step_through_the_router():
    calls: list[str] = []

    def get_time():
        calls.append("get_time")
        return "14:32"

    def get_weather(city: str = ""):
        calls.append(f"get_weather:{city}")
        return f"sunny in {city}"

    brain = FakeBrain(
        '[{"id":0,"task":"time","dep":[],"tool":"get_time","args":{}},'
        '{"id":1,"task":"weather","dep":[],"tool":"get_weather","args":{"city":"Paris"}}]'
    )
    planner = TaskPlanner(_router(_tool("get_time", get_time),
                                  _tool("get_weather", get_weather)), brain)
    result = planner.run("what time is it and is it raining in Paris?")

    assert result.source == "model"
    assert result.ok, result.as_dict()
    assert len(result.steps) == 2
    assert sorted(calls) == ["get_time", "get_weather:Paris"]
    assert all(s.status == "done" for s in result.steps)


def test_run_independent_steps_really_run_in_parallel():
    """Prove the decoupler: two independent steps must overlap in time.

    Both tools wait on a barrier; if the planner serialised them the barrier
    would break and the tools would report SERIALIZED.
    """
    barrier = threading.Barrier(2, timeout=8)

    def make(name: str):
        def fn():
            try:
                barrier.wait()
                return f"{name}-ok"
            except threading.BrokenBarrierError:
                return f"{name}-SERIALIZED"
        return fn

    brain = FakeBrain(
        '[{"id":0,"task":"a","dep":[],"tool":"alpha","args":{}},'
        '{"id":1,"task":"b","dep":[],"tool":"beta","args":{}}]'
    )
    router = _router(_tool("alpha", make("alpha")), _tool("beta", make("beta")))
    planner = TaskPlanner(router, brain, max_workers=2)
    result = planner.run("do two independent things")

    assert result.ok, result.as_dict()
    outputs = [s.output for s in result.steps]
    assert all("SERIALIZED" not in o for o in outputs), outputs
    assert sorted(outputs) == ["alpha-ok", "beta-ok"]


def test_run_respects_dependency_order():
    state: dict[str, int] = {}

    def first():
        time.sleep(0.2)
        state["a"] = 1
        return "first done"

    def second():
        return f"second saw {state.get('a', 'NOTHING')}"

    brain = FakeBrain(
        '[{"id":0,"task":"first","dep":[],"tool":"first","args":{}},'
        '{"id":1,"task":"second","dep":[0],"tool":"second","args":{}}]'
    )
    router = _router(_tool("first", first), _tool("second", second))
    result = TaskPlanner(router, brain).run("do it in order")

    assert result.ok, result.as_dict()
    assert result.steps[1].output == "second saw 1"


def test_run_skips_downstream_when_dependency_fails():
    def boom():
        raise RuntimeError("kaput")

    brain = FakeBrain(
        '[{"id":0,"task":"first","dep":[],"tool":"boom","args":{}},'
        '{"id":1,"task":"second","dep":[0],"tool":"echo","args":{}}]'
    )
    router = _router(_tool("boom", boom), _tool("echo", lambda: "hi"))
    result = TaskPlanner(router, brain).run("fail then continue")

    assert not result.ok
    assert result.steps[0].status == "failed"
    assert "kaput" in (result.steps[0].error or "")
    assert result.steps[1].status == "skipped"
    assert "did not succeed" in (result.steps[1].error or "")
    assert result.failed == 2


def test_run_substitutes_generated_slot_from_dependency():
    def produce():
        return "the answer is42"

    def consume(text: str = ""):
        return f"received: {text}"

    brain = FakeBrain(
        '[{"id":0,"task":"produce","dep":[],"tool":"produce","args":{}},'
        '{"id":1,"task":"consume","dep":[0],"tool":"consume",'
        '"args":{"text":"<GENERATED>-0"}}]'
    )
    router = _router(_tool("produce", produce), _tool("consume", consume))
    result = TaskPlanner(router, brain).run("pass data along")

    assert result.ok, result.as_dict()
    assert result.steps[1].output == "received: the answer is42"


def test_security_gate_still_blocks_dangerous_tools():
    """The planner must not be able to route around Stage 3 approval."""
    audit = AuditLog(_tmp("audit.sqlite3"))
    # DANGEROUS routes through CONFIRM. An explicit approver that refuses gives
    # an immediate "rejected"; passing no approver would make the approval
    # channel wait for a decision that never arrives (and hit the timeout).
    pm = PermissionManager(PermissionPolicy(), audit, approver=lambda req: False)
    router = ToolRouter(pm, audit)
    ran = {"n": 0}

    def send_email():
        ran["n"] += 1
        return "sent"

    router.register(_tool("send_email", send_email, Risk.DANGEROUS))

    brain = FakeBrain('[{"id":0,"task":"mail","dep":[],"tool":"send_email","args":{}}]')
    result = TaskPlanner(router, brain).run("email everyone")

    assert not result.ok
    assert result.steps[0].status == "failed"
    assert "reject" in (result.steps[0].error or "").lower()
    assert ran["n"] == 0, "dangerous tool ran without approval"
    rows = audit.recent()
    assert rows and rows[0]["decision"] == "rejected"


def test_run_falls_back_when_the_model_returns_garbage():
    brain = FakeBrain("I am not going to give you JSON.")
    router = _router(_tool("get_time", lambda: "12:00"))
    result = TaskPlanner(router, brain).run("do everything")

    assert result.source == "fallback"
    assert not result.ok
    assert result.steps == []
    assert result.error and "JSON" in result.error
    assert "could not break that down" in result.answer


def test_run_falls_back_when_no_model_is_loaded():
    router = _router(_tool("get_time", lambda: "12:00"))
    result = TaskPlanner(router, None).run("do everything")

    assert result.source == "fallback"
    assert "no language model" in (result.error or "")


def test_run_turns_invented_tool_into_visible_warning():
    brain = FakeBrain('[{"id":0,"task":"fly","dep":[],"tool":"time_machine","args":{}}]')
    router = _router(_tool("get_time", lambda: "12:00"))
    result = TaskPlanner(router, brain).run("go back in time")

    assert result.source == "model"
    assert result.steps[0].status == "noop"
    assert result.steps[0].tool is None
    assert any("time_machine" in w for w in result.warnings), result.warnings


def test_run_recovers_real_model_shape_task_name_tool_null():
    """Replay the exact shape the real model emitted on the first --plan run.

    It filled ``task`` with the tool name and left ``tool`` null, which made
    both steps no-ops. Stage 2 must recover the tool from ``task``.
    """
    brain = FakeBrain(
        '[{"id":0,"task":"get_time","tool":null,"dep":[],"args":{}},'
        '{"id":1,"task":"git_status","tool":null,"dep":[0],"args":{}}]'
    )
    ran: list[str] = []

    def get_time():
        ran.append("get_time")
        return "12:05"

    def git_status():
        ran.append("git_status")
        return "nothing to commit"

    router = _router(_tool("get_time", get_time), _tool("git_status", git_status))
    result = TaskPlanner(router, brain).run(
        "what time is it right now, and what is the git status of this project?")

    assert result.ok, result.as_dict()
    assert sorted(ran) == ["get_time", "git_status"], "tools never executed"
    assert all(s.status == "done" for s in result.steps), result.as_dict()
    assert not result.warnings, result.warnings


def test_run_keeps_both_steps_when_the_model_emits_two_arrays():
    """Regression replaying the exact second real --plan failure: the model
    wrote the two steps as two separate arrays, the old parser kept only the
    first, and Stage 4 then invented an answer for the lost half."""
    brain = FakeBrain(
        '[{"id":0,"task":"get_time","tool":"get_time","dep":[],"args":{}}]\n'
        '[{"id":1,"task":"git_status","tool":"git_status","dep":[],"args":{}}]',
        "It is 05:08 PM and the working tree is clean.",
    )
    ran: list[str] = []

    router = _router(_tool("get_time", lambda: (ran.append("get_time"), "05:08 PM")[1]),
                     _tool("git_status", lambda: (ran.append("git_status"), "clean")[1]))
    result = TaskPlanner(router, brain).run(
        "what time is it right now, and what is the git status of this project?")

    assert len(result.steps) == 2, result.as_dict()
    assert sorted(ran) == ["get_time", "git_status"], "a step was lost"
    assert all(s.status == "done" for s in result.steps), result.as_dict()
    assert not result.warnings, result.warnings
    assert result.ok


def test_synthesize_never_invents_results_when_nothing_ran():
    """Regression: on the first real run no tool executed, yet the model still
    answered with a time and a git status it had never been given.

    With zero executed steps Stage 4 must not call the model at all.
    """
    brain = FakeBrain(
        '[{"id":0,"task":"just think about the time","tool":null,"dep":[],"args":{}}]',
        "The time is 12:05 and the repository is clean.",  # must never be used
    )
    router = _router(_tool("get_time", lambda: "12:00"))
    planner = TaskPlanner(router, brain)
    result = planner.run("what time is it")

    assert result.steps[0].status == "noop", result.as_dict()
    assert len(brain.calls) == 1, "Stage 4 called the model with no results"
    assert "12:05" not in result.answer, result.answer
    assert "No tools ran" in result.answer, result.answer


def test_synthesize_only_passes_real_results_to_the_model():
    """Unit test of Stage 4: executed steps are passed as RESULT, unrun ones
    are flagged so the model cannot quote a result that does not exist."""
    brain = FakeBrain("It is 12:05.")
    router = _router(_tool("get_time", lambda: "12:05"))
    planner = TaskPlanner(router, brain)
    steps = [
        Step(id=0, task="get_time", tool="get_time", status="done", output="12:05"),
        Step(id=1, task="time_machine", tool=None, status="noop", output=""),
    ]

    answer = planner.synthesize("what time is it", steps, [])

    prompt = brain.calls[-1][0]["content"]
    assert "RESULT: 12:05" in prompt, prompt
    assert "DID NOT RUN" in prompt, prompt
    assert answer == "It is 12:05."


def test_run_flags_request_parts_that_were_never_planned():
    """Two-part request, one step: the missing part must be reported, not
    answered from the model's imagination."""
    fabricated = "the git status is clean with no changes"
    brain = FakeBrain(
        '[{"id":0,"task":"get_time","tool":"get_time","dep":[],"args":{}}]',
        fabricated,
    )
    router = _router(_tool("get_time", lambda: "04:59 PM"))
    result = TaskPlanner(router, brain).run(
        "what time is it right now, and what is the git status of this project?")

    assert len(brain.calls) == 1, "model was asked to answer an unplanned part"
    assert fabricated not in result.answer, result.answer
    assert "04:59 PM" in result.answer, result.answer
    assert any("no step was planned for" in w for w in result.warnings), \
        result.warnings


def test_run_lets_the_model_narrate_when_everything_ran():
    """Stage 4 is still used - but only when the plan covers the request and
    every step produced a real result."""
    brain = FakeBrain(
        '[{"id":0,"task":"get_time","tool":"get_time","dep":[],"args":{}}]',
        "It is 04:59 PM.",
    )
    router = _router(_tool("get_time", lambda: "04:59 PM"))
    result = TaskPlanner(router, brain).run("what time is it")

    assert result.ok, result.as_dict()
    assert len(brain.calls) == 2, "Stage 4 did not run"
    assert result.answer == "It is 04:59 PM."


def test_run_replaces_an_answer_that_does_not_reflect_the_results():
    """Regression replaying the third real --plan failure.

    The tool returned three changed files; the model answered that the tree
    was "clean, with no untracked files". That answer must be discarded.
    """
    fabricated = "The project's git status is clean, with no untracked files."
    git_output = ('{"cmd":"git status --short --branch","returncode":0,'
                  '"stdout":"## main...origin/main\\n M main.py\\n'
                  '?? core/planner.py\\n?? tests/test_planner.py\\n",'
                  '"stderr":""}')
    brain = FakeBrain(
        '[{"id":0,"task":"get_time","tool":"get_time","dep":[],"args":{}}]\n'
        '[{"id":1,"task":"git_status","tool":"git_status","dep":[],"args":{}}]',
        fabricated,
    )
    router = _router(_tool("get_time", lambda: "05:14 PM EAT"),
                     _tool("git_status", lambda: git_output))
    result = TaskPlanner(router, brain).run(
        "what time is it right now, and what is the git status of this project?")

    assert fabricated not in result.answer, "a contradicting answer was shipped"
    assert "main.py" in result.answer, result.answer
    assert any("did not reflect" in w for w in result.warnings), result.warnings
    # The machine summary must still carry the real numbers.
    assert "05:14 PM EAT" in result.answer, result.answer


def test_run_keeps_an_answer_that_does_reflect_the_results():
    """The grounding check must not throw away good answers."""
    good = ("It is 05:12 PM EAT. The git status shows main.py, core/planner.py "
            "and tests/test_planner.py changed.")
    git_output = ('{"cmd":"git status --short --branch","returncode":0,'
                  '"stdout":"## main...origin/main\\n M main.py\\n'
                  '?? core/planner.py\\n?? tests/test_planner.py\\n",'
                  '"stderr":""}')
    brain = FakeBrain(
        '[{"id":0,"task":"get_time","tool":"get_time","dep":[],"args":{}}]\n'
        '[{"id":1,"task":"git_status","tool":"git_status","dep":[],"args":{}}]',
        good,
    )
    router = _router(_tool("get_time", lambda: "05:12 PM EAT"),
                     _tool("git_status", lambda: git_output))
    result = TaskPlanner(router, brain).run(
        "what time is it right now, and what is the git status of this project?")

    assert result.answer == good, result.answer
    assert not result.warnings, result.warnings


def test_run_handles_empty_plan_from_model():
    brain = FakeBrain("[]")
    router = _router(_tool("get_time", lambda: "12:00"))
    result = TaskPlanner(router, brain).run("just chat with me")

    assert result.source == "model"
    assert result.steps == []
    assert result.ok
    assert result.answer.strip()


def test_run_empty_request_short_circuits():
    result = TaskPlanner(_router(), None).run("   ")
    assert result.source == "fallback"
    assert result.error == "empty request"


def test_run_never_raises_on_broken_router():
    class BrokenRouter:
        tools = {}

        def dispatch_with_timeout(self, *a, **k):
            raise RuntimeError("router exploded")

    brain = FakeBrain('[{"id":0,"task":"x","dep":[],"tool":"whatever","args":{}}]')
    planner = TaskPlanner(BrokenRouter(), brain)
    planner.select_tool = lambda step: "whatever"  # force a tool through
    result = planner.run("explode please")

    assert not result.ok
    assert result.steps[0].status == "failed"
    assert "exploded" in (result.steps[0].error or "")


# ------------------------------------------------------------------ report
def test_format_report_shows_status_and_answer():
    brain = FakeBrain('[{"id":0,"task":"time","dep":[],"tool":"get_time","args":{}}]')
    router = _router(_tool("get_time", lambda: "14:32"))
    result = TaskPlanner(router, brain).run("what time is it")
    report = TaskPlanner.format_report(result)

    assert "PLAN (1 step(s), source=model" in report
    assert "get_time" in report
    assert "14:32" in report
    assert result.answer in report


def test_plan_result_serialises_to_dict():
    brain = FakeBrain('[{"id":0,"task":"time","dep":[],"tool":"get_time","args":{}}]')
    router = _router(_tool("get_time", lambda: "14:32"))
    result = TaskPlanner(router, brain).run("time please")
    blob = result.as_dict()

    assert blob["ok"] is True
    assert blob["steps"][0]["status"] == "done"
    assert blob["source"] == "model"


def test_planner_respects_worker_cap():
    """max_workers=1 must serialise - a guard against runaway threads."""
    active = {"now": 0, "peak": 0}
    lock = threading.Lock()

    def make(name):
        def fn():
            with lock:
                active["now"] += 1
                active["peak"] = max(active["peak"], active["now"])
            time.sleep(0.15)
            with lock:
                active["now"] -= 1
            return name
        return fn

    brain = FakeBrain(
        '[{"id":0,"task":"a","dep":[],"tool":"one","args":{}},'
        '{"id":1,"task":"b","dep":[],"tool":"two","args":{}},'
        '{"id":2,"task":"c","dep":[],"tool":"three","args":{}}]'
    )
    router = _router(_tool("one", make("1")), _tool("two", make("2")),
                     _tool("three", make("3")))
    TaskPlanner(router, brain, max_workers=1).run("three things")
    assert active["peak"] == 1, f"expected serial execution, peak={active['peak']}"


if __name__ == "__main__":
    raise SystemExit(__import__("pytest").main([__file__, "-q"]))
