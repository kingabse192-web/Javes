"""Task planner: HuggingGPT-style decomposition on top of Javes' own tools.

Two of the five reference projects feed this module (see
``docs/UPSTREAM_STUDY.md`` for the full breakdown):

* **microsoft/JARVIS (HuggingGPT)** - the four-stage pipeline:

  1. **Task Planning** - break the request into steps with ids + dependencies
  2. **Tool Selection** - map each step onto a registered tool
  3. **Task Execution** - run the steps in dependency order
  4. **Response Generation** - turn the results into one answer

  HuggingGPT picks HuggingFace expert *models*; Javes picks its own registered
  *tools*. ``_PLAN_PROMPT`` is a rewrite of
  ``hugginggpt/server/configs/config.default.yaml`` (``tprompt.parse_task``),
  which listed HF pipelines instead of tool names.

* **AbuZar-Ansarii/Jarvis** - the "multi-task decoupler": independent steps
  run concurrently and are reported as one consolidated briefing. Here that is
  the per-level ``ThreadPoolExecutor`` in :meth:`TaskPlanner.execute`.

Safety: every step goes through ``ToolRouter.dispatch()``, so the Stage-3
security gate (permissions, approval, audit, Emergency Stop) is untouched.
The planner can only *ask* for a tool; it can never route around one.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

MAX_STEPS = 12
MAX_DEPS = 6
MAX_OUTPUT = 4000
DEFAULT_TIMEOUT = 30.0

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)
_GENERATED = re.compile(r"<GENERATED>-(\d+)")

# Splitting the request into clauses, and the words that carry no meaning of
# their own. Used only to spot request parts no step was planned for - a false
# positive costs a plainer answer, a false negative would let the model answer
# a question it has no result for.
_CLAUSE_SPLIT = re.compile(
    r"\s*(?:,|;|\band\b|\balso\b|\bas well as\b|\bplus\b)\s*", re.I)
_STOPWORDS = frozenset(
    "a an the and or but if then else of in on at to as by for with from into "
    "is are was were be been being am do does did done have has had this that "
    "these those it its this there here what which who whom whose when where "
    "why how not no yes you your yours me my mine our ours i we us they them "
    "he she his her can could would should will shall may might must just "
    "about please tell give show make get take let s".split()
)
_WORD = re.compile(r"[a-z]+")
_MIN_TOKEN = 4


def _digest(output: str) -> str:
    """Show a result the way a small model can actually read it.

    Tools often return JSON whose ``stdout`` has escaped newlines (``\\n``);
    a 1B model reads that wall of text as "nothing there" and reports the
    result as clean. Unwrap it so the real lines are visible.
    """
    try:
        data = json.loads(output)
    except (ValueError, TypeError):
        return output
    if isinstance(data, dict):
        for key in ("stdout", "output", "text", "result", "content"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                head = value.strip()
                extra = data.get("stderr")
                if isinstance(extra, str) and extra.strip():
                    head += f"\n[stderr] {extra.strip()}"
                return head
    return output

# Few-shot and short on purpose: the local brain is a 1B model, so the prompt
# must show the exact shape it has to emit rather than describe it.
_PLAN_PROMPT = """#1 Task Planning Stage: split the request into steps. Reply with ONLY a JSON array, no prose:
[{{"id":0,"task":"short label","dep":[],"tool":"tool_name","args":{{}}}}]
- "tool" is REQUIRED. Copy a name from the tool list below into "tool" (put the name in "task" too if you like, but never leave "tool" null when a tool is needed).
- "task" is only a short label for the step; the real work happens in "tool".
- "tool" is null ONLY when the step needs no tool at all (e.g. it is just a question you can answer).
- "dep" lists the ids that must finish first; use [] for independent steps so they can run in parallel.
- Plan ONE step for EACH separate part of the request. Never skip a part. Only then keep the step count low.
Tools: {tools}{coverage}
Example: for "what time is it and is it raining in Paris?"
[{{"id":0,"task":"get_time","dep":[],"tool":"get_time","args":{{}}}},{{"id":1,"task":"get_weather Paris","dep":[],"tool":"get_weather","args":{{"city":"Paris"}}}}]
Request: {request}
JSON:"""

_SYNTH_PROMPT = """#4 Response Generation Stage: using the task results below, answer the request
in one friendly paragraph.

Rules:
- Only state facts that appear on a RESULT line.
- Copy numbers, counts and statuses exactly as written: never recount,
  round, merge or rename them (e.g. "untracked" is not "modified").
- A step marked DID NOT RUN produced nothing: never give a time, value, status
  or file for it - say plainly that it did not run.
- If no line says RESULT, say plainly that no tools ran and report no results.

Request: {request}

Results:
{results}

Answer:"""


@dataclass
class Step:
    """One planned unit of work (HuggingGPT's task, with tools instead of models)."""

    id: int
    task: str
    dep: list[int] = field(default_factory=list)
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    status: str = "pending"  # pending | running | done | failed | skipped | noop
    output: str = ""
    error: str | None = None

    @property
    def ok(self) -> bool:
        """A step counts as successful when it ran, or was a no-op note."""
        return self.status in ("done", "noop")

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task": self.task,
            "dep": list(self.dep),
            "tool": self.tool,
            "args": dict(self.args),
            "status": self.status,
            "output": self.output,
            "error": self.error,
        }


@dataclass
class PlanResult:
    """Outcome of one planning run (Stage 1-4)."""

    request: str
    steps: list[Step]
    answer: str
    source: str = "model"  # "model" (the brain produced a plan) | "fallback"
    warnings: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        """True only when every step succeeded and nothing went wrong."""
        if self.error is not None:
            return False
        return all(s.ok for s in self.steps)

    @property
    def done(self) -> int:
        return sum(1 for s in self.steps if s.status == "done")

    @property
    def failed(self) -> int:
        return sum(1 for s in self.steps if s.status in ("failed", "skipped"))

    def as_dict(self) -> dict[str, Any]:
        return {
            "request": self.request,
            "source": self.source,
            "ok": self.ok,
            "error": self.error,
            "warnings": list(self.warnings),
            "answer": self.answer,
            "steps": [s.as_dict() for s in self.steps],
        }


def extract_json(text: str) -> Any:
    """Pull the first JSON value out of a model reply (fences, prose and all).

    Returns ``None`` when nothing parses. Tries, in order: the whole string, a
    fenced code block, then every top-level ``[...]``/``{...}`` span.

    The scan-and-merge step matters: a small model often emits one array per
    line instead of a single array (observed for real - it wrote the two steps
    of a request on two lines), and taking only the first would silently drop
    the rest of the plan.
    """
    if not text or not text.strip():
        return None
    for candidate in (text, *(m.group(1) for m in _FENCE.finditer(text))):
        try:
            return json.loads(candidate)
        except (ValueError, TypeError):
            pass

    decoder = json.JSONDecoder()
    values: list[Any] = []
    pos = 0
    while pos < len(text):
        start = min((i for i in (text.find("[", pos), text.find("{", pos))
                     if i != -1), default=-1)
        if start == -1:
            break
        try:
            value, end = decoder.raw_decode(text[start:])
        except (ValueError, TypeError):
            pos = start + 1
            continue
        values.append(value)
        pos = start + max(end, 1)

    if not values:
        return None
    if len(values) == 1:
        return values[0]
    merged: list[Any] = []
    for value in values:
        if isinstance(value, list):
            merged.extend(value)
        else:
            merged.append(value)
    return merged


def normalize_plan(raw: Any, *, max_steps: int = MAX_STEPS) -> tuple[list[Step], str | None]:
    """Validate model output into steps.

    Returns ``(steps, error)``. A non-``None`` *error* means the plan cannot be
    trusted and the caller must fall back - it is never silently "fixed up"
    into something that pretends to have worked.
    """
    if raw is None:
        return [], "no JSON plan in the reply"
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return [], "plan is not a JSON array"
    if len(raw) > max_steps:
        return [], f"plan has {len(raw)} steps (limit {max_steps})"
    if not raw:
        return [], None  # "no steps needed" is a legitimate plan

    steps: list[Step] = []
    seen: set[int] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            return [], f"step {index} is not a JSON object"

        task = item.get("task") or item.get("description") or item.get("name")
        if not isinstance(task, str) or not task.strip():
            return [], f"step {index} has no task text"

        sid = item.get("id", index)
        if isinstance(sid, bool):
            return [], f"step {index} has a non-integer id"
        try:
            sid = int(sid)
        except (TypeError, ValueError):
            return [], f"step {index} has a non-integer id"
        if sid in seen:
            return [], f"duplicate step id {sid}"
        seen.add(sid)

        dep_raw = item.get("dep", item.get("deps", []))
        if isinstance(dep_raw, (str, int)) and not isinstance(dep_raw, bool):
            dep_raw = [dep_raw]
        if not isinstance(dep_raw, list):
            return [], f"step {sid} has a non-list 'dep'"
        dep: list[int] = []
        for value in dep_raw[:MAX_DEPS]:
            if isinstance(value, bool):
                continue
            try:
                dep_id = int(value)
            except (TypeError, ValueError):
                continue
            if dep_id == sid or dep_id in dep:
                continue
            dep.append(dep_id)

        tool = item.get("tool")
        if tool is None or tool is False:
            tool = None
        elif isinstance(tool, str):
            tool = tool.strip() or None
        else:
            tool = None

        args = item.get("args", item.get("arguments", {}))
        if not isinstance(args, dict):
            args = {}

        steps.append(Step(id=sid, task=task.strip(), dep=dep, tool=tool, args=args))

    ids = {s.id for s in steps}
    for step in steps:
        for dep_id in step.dep:
            if dep_id not in ids:
                return [], f"step {step.id} depends on unknown step {dep_id}"
    if topo_levels(steps) is None:
        return [], "plan has a dependency cycle"
    return steps, None


def topo_levels(steps: list[Step]) -> list[list[Step]] | None:
    """Group steps into levels that can each run in parallel.

    Returns ``None`` when the dependencies contain a cycle.
    """
    by_id = {s.id: s for s in steps}
    deps = {s.id: set(s.dep) for s in steps}
    done: set[int] = set()
    remaining = set(by_id)
    levels: list[list[Step]] = []
    while remaining:
        level = [by_id[sid] for sid in sorted(remaining) if deps[sid] <= done]
        if not level:
            return None
        levels.append(level)
        for step in level:
            done.add(step.id)
            remaining.discard(step.id)
    return levels


class TaskPlanner:
    """Runs the four-stage pipeline against a live :class:`ToolRouter`."""

    def __init__(self, router, brain=None, *, max_workers: int = 4,
                 timeout: float = DEFAULT_TIMEOUT) -> None:
        self.router = router
        self.brain = brain
        self.max_workers = max(1, int(max_workers))
        self.timeout = float(timeout)
        self._index: dict[int, Step] = {}

    # ------------------------------------------------------------ stage 1
    def decompose(self, request: str) -> tuple[list[Step], str | None]:
        """Stage 1 - ask the brain to split *request* into steps."""
        if self.brain is None:
            return [], "no language model available"
        clauses = [c.strip() for c in _CLAUSE_SPLIT.split(request)
                   if c and c.strip()]
        # Hand the model the split we already computed instead of asking a 1B
        # model to notice on its own that the request has two halves.
        coverage = ""
        if len(clauses) > 1:
            listed = "; ".join(f'"{c}"' for c in clauses)
            coverage = (f"\n- The request has {len(clauses)} separate parts - "
                        f"plan one step for each: {listed}")
        prompt = _PLAN_PROMPT.format(
            tools=", ".join(self._tool_names()) or "(none)",
            coverage=coverage,
            request=request.strip() or "(empty)",
        )
        try:
            reply = self.brain.chat([{"role": "user", "content": prompt}])
        except Exception as exc:  # pragma: no cover - model-level failure
            return [], f"model call failed: {type(exc).__name__}: {exc}"
        raw = extract_json(getattr(reply, "text", "") or "")
        return normalize_plan(raw)

    def _tool_names(self) -> list[str]:
        try:
            return sorted(self.router.tools.keys())
        except Exception:  # pragma: no cover - defensive
            return []

    # ------------------------------------------------------------ stage 2
    def select_tool(self, step: Step) -> str | None:
        """Stage 2 - map the step onto a registered tool.

        Small models often fill ``task`` with the tool name and leave ``tool``
        null, so both fields are tried (declared tool first, then the task
        label). Returns ``None`` when nothing matches; the caller records that
        as a visible warning rather than pretending the tool ran.
        """
        for candidate in (step.tool, step.task):
            if candidate:
                found = self._match_tool(str(candidate))
                if found is not None:
                    return found
        return None

    def _match_tool(self, wanted: str) -> str | None:
        tools = self.router.tools
        wanted = wanted.strip()
        if not wanted:
            return None
        if wanted in tools:
            return wanted

        def norm(name: str) -> str:
            return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")

        table = {norm(name): name for name in tools}
        key = norm(wanted)
        if key in table:
            return table[key]
        # Substring matching only for tokens long enough to be meaningful:
        # otherwise a stray short label ("t") would match "get_time".
        if len(key) >= 3:
            for candidate, original in table.items():
                if len(candidate) >= 3 and (candidate in key or key in candidate):
                    return original
        # Last resort: token overlap against the tool descriptions.
        tokens = {t for t in key.split("_") if len(t) > 2}
        if tokens:
            best, best_hits = None, 0
            for tool in tools.values():
                haystack = norm(f"{tool.name} {tool.description}")
                hits = sum(1 for t in tokens if t in haystack.split("_"))
                if hits > best_hits:
                    best, best_hits = tool.name, hits
            # Strict majority: sharing one word out of several is not a match,
            # otherwise "time_machine" would resolve to "get_time".
            if best is not None and best_hits > len(tokens) // 2:
                return best
        return None

    # ------------------------------------------------------------ stage 3
    def execute(self, steps: list[Step]) -> None:
        """Stage 3 - run steps in dependency order, parallel where independent."""
        self._index = {s.id: s for s in steps}
        levels = topo_levels(steps)
        if levels is None:  # pragma: no cover - normalize_plan rejects cycles
            for step in steps:
                step.status = "failed"
                step.error = "dependency cycle"
            return

        failed: set[int] = set()
        for level in levels:
            runnable: list[Step] = []
            for step in level:
                blocked = [d for d in step.dep if d in failed or not self._index[d].ok]
                if blocked:
                    step.status = "skipped"
                    step.error = f"dependency step(s) {blocked} did not succeed"
                else:
                    runnable.append(step)
            if not runnable:
                continue
            if len(runnable) == 1 or self.max_workers == 1:
                results = [self._run_step(s) for s in runnable]
            else:
                workers = min(self.max_workers, len(runnable))
                with ThreadPoolExecutor(max_workers=workers,
                                        thread_name_prefix="javes-plan") as pool:
                    results = list(pool.map(self._run_step, runnable))
            for step_id, ok in results:
                if not ok:
                    failed.add(step_id)

    def _run_step(self, step: Step) -> tuple[int, bool]:
        """Execute one step. Returns ``(id, succeeded)``."""
        if not step.tool:
            # Stage 2 found nothing to call: keep the step as an honest no-op
            # note instead of inventing a result.
            step.status = "noop"
            step.output = step.task
            return step.id, True

        step.status = "running"
        args = self._resolve_args(step)
        try:
            result = self.router.dispatch_with_timeout(
                step.tool, args, timeout=self.timeout)
        except Exception as exc:
            step.status = "failed"
            step.error = f"{type(exc).__name__}: {exc}"
            return step.id, False

        if result.ok:
            step.status = "done"
            step.output = (result.as_text() or "")[:MAX_OUTPUT]
        else:
            step.status = "failed"
            step.error = result.error or "tool reported failure"
        return step.id, step.ok

    def _resolve_args(self, step: Step) -> dict[str, Any]:
        """Substitute ``<GENERATED>-<id>`` with a dependency's real output.

        This is Javes' version of HuggingGPT's ``<GENERATED>-dep_id`` slot: a
        later step can consume what an earlier step produced.
        """
        outputs = {
            dep_id: self._index[dep_id].output
            for dep_id in step.dep
            if dep_id in self._index and self._index[dep_id].output
        }
        if not outputs:
            return dict(step.args)

        def replace(match: re.Match[str]) -> str:
            return outputs.get(int(match.group(1)), match.group(0))

        def walk(value: Any) -> Any:
            if isinstance(value, str):
                return _GENERATED.sub(replace, value)
            if isinstance(value, dict):
                return {k: walk(v) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v) for v in value]
            return value

        return walk(dict(step.args))

    # ------------------------------------------------------------ stage 4
    def synthesize(self, request: str, steps: list[Step], warnings: list[str]) -> str:
        """Stage 4 - one answer built from the step results.

        The model is only ever shown results that actually exist. When no step
        executed there is nothing to report, and narrating one would mean
        inventing tool output, so that case never reaches the model at all.
        """
        ran = [s for s in steps if s.status == "done"]

        if not steps:
            # "No tools needed" - answering from knowledge is not fabrication.
            if self.brain is not None:
                try:
                    reply = self.brain.chat([{
                        "role": "user",
                        "content": (f"Answer this request directly and briefly. "
                                    f"You have no tools available for it.\n\n"
                                    f"Request: {request}\n\nAnswer:"),
                    }])
                    text = (getattr(reply, "text", "") or "").strip()
                    if text:
                        return text
                except Exception:  # pragma: no cover
                    pass
            return "No steps were needed for that request."

        if not ran:
            # Nothing executed: report that plainly rather than let the model
            # fill the gap with plausible-sounding results.
            return self._deterministic_answer(steps, warnings)

        if self.brain is not None:
            try:
                lines = []
                for step in steps:
                    if step.status == "done":
                        lines.append(f"- step {step.id} RESULT: "
                                     f"{_digest(step.output)[:600]}")
                    else:
                        detail = f": {step.error}" if step.error else ""
                        lines.append(f"- step {step.id} DID NOT RUN "
                                     f"({step.status}{detail}) - no result exists")
                reply = self.brain.chat([{
                    "role": "user",
                    "content": _SYNTH_PROMPT.format(
                        request=request, results="\n".join(lines)),
                }])
                text = (getattr(reply, "text", "") or "").strip()
                if text:
                    if self._grounded(request, steps, text):
                        return text
                    # The model wrote an answer that does not reflect the
                    # results it was given (observed: it called a working tree
                    # with three changed files "clean"). Never ship it.
                    warnings.append(
                        "the written answer did not reflect the tool results, "
                        "so a machine-generated summary was used instead")
            except Exception:  # pragma: no cover - fall through to deterministic
                pass
        return self._deterministic_answer(steps, warnings)

    @staticmethod
    def _grounded(request: str, steps: list[Step], answer: str) -> bool:
        """True when the answer actually reflects the results it came from.

        Every result with enough content to check against must show up in the
        answer. A 1B model will otherwise write "the working tree is clean"
        directly over a result listing three changed files - and words it
        merely repeated from the request ("status") do not count as evidence
        that it read the result.
        """
        if not answer:
            return False
        answer_words = set(_WORD.findall(answer.lower()))
        request_words = {w for w in _WORD.findall(request.lower())
                         if len(w) >= _MIN_TOKEN}
        for step in steps:
            if step.status != "done" or not step.output:
                continue
            salient = {w for w in _WORD.findall(_digest(step.output).lower())
                       if len(w) >= _MIN_TOKEN and w not in _STOPWORDS
                       and w not in request_words}
            if len(salient) < 2:
                continue  # too little content to check against
            if not (salient & answer_words):
                return False
        return True

    @staticmethod
    def _deterministic_answer(steps: list[Step], warnings: list[str]) -> str:
        if not steps:
            return "No steps were needed for that request."
        mark = {"done": "+", "noop": "~", "failed": "x", "skipped": "-",
                "pending": "?"}
        lines = []
        if not any(s.status == "done" for s in steps):
            lines.append("No tools ran for that request, so there are no results "
                         "to report.")
        for step in steps:
            head = f"[{mark.get(step.status, '?')}] {step.task}"
            if step.status == "done":
                # The readable form of the result; the raw output is still
                # shown verbatim in the plan report above.
                head += f" -> {_digest(step.output)[:300]}"
            elif step.error:
                head += f" -> {step.error}"
            lines.append(head)
        if warnings:
            lines.append("Notes: " + "; ".join(warnings))
        return "\n".join(lines)

    # ---------------------------------------------------------- coverage
    @staticmethod
    def uncovered_clauses(request: str, steps: list[Step]) -> list[str]:
        """Request parts that no planned step addresses.

        Splitting is deliberately crude (connectors + stopwords). It only has
        to flag *possible* gaps: a false flag costs a plainer answer, while a
        missed flag would leave the model free to answer a question it has no
        result for - which is exactly what happened on the first real run.
        """
        clauses = [c.strip() for c in _CLAUSE_SPLIT.split(request)
                   if c and c.strip()]
        if len(clauses) < 2 or not steps:
            return []
        planned = " ".join(
            f"{s.task} {s.tool or ''} {json.dumps(s.args, default=str)}"
            for s in steps
        ).lower()
        planned_words = set(_WORD.findall(planned))
        uncovered: list[str] = []
        for clause in clauses:
            words = {w for w in _WORD.findall(clause.lower())
                     if len(w) >= 3 and w not in _STOPWORDS}
            if words and not (words & planned_words):
                uncovered.append(clause)
        return uncovered

    # ------------------------------------------------------------- driver
    def run(self, request: str) -> PlanResult:
        """Run all four stages. Never raises; failures are reported honestly."""
        request = (request or "").strip()
        if not request:
            return PlanResult(request="", steps=[], answer="Nothing to plan.",
                              source="fallback", error="empty request")

        warnings: list[str] = []
        steps, plan_error = self.decompose(request)
        if plan_error is not None:
            # Stage 1 failed: do not fake a plan. Report the reason and let the
            # caller fall back to the normal single-request path.
            return PlanResult(
                request=request,
                steps=[],
                answer=(f"I could not break that down into steps "
                        f"({plan_error})."),
                source="fallback",
                warnings=warnings,
                error=plan_error,
            )

        # Stage 2 - tool selection, with visible warnings for invented names.
        for step in steps:
            chosen = self.select_tool(step)
            if step.tool and chosen is None:
                warnings.append(
                    f"step {step.id}: no tool named '{step.tool}' - kept as a note")
                step.tool = None
            else:
                step.tool = chosen

        # Stage 3 - execution (security gate still applies to every call).
        self.execute(steps)

        # Stage 4 - response generation.
        #
        # The model is only allowed to write the final answer when every part
        # of the request has a planned step AND every step actually ran. In
        # any other case it would be asked about something it has no result
        # for, and a small model invents one (observed on a real --plan run:
        # it reported a git status that no tool had produced). Those answers
        # are built deterministically from real outputs instead.
        uncovered = self.uncovered_clauses(request, steps)
        for clause in uncovered:
            warnings.append(f"no step was planned for: {clause}")

        incomplete = bool(steps) and (
            bool(uncovered) or any(s.status != "done" for s in steps))
        answer = (self._deterministic_answer(steps, warnings) if incomplete
                  else self.synthesize(request, steps, warnings))

        return PlanResult(request=request, steps=steps, answer=answer,
                          source="model", warnings=warnings)

    # -------------------------------------------------------------- report
    @staticmethod
    def format_report(result: PlanResult) -> str:
        """Human-readable plan dump (used by ``main.py --plan``)."""
        lines = [
            f"PLAN ({len(result.steps)} step(s), source={result.source}, "
            f"ok={'yes' if result.ok else 'no'})"
        ]
        marks = {"done": "done", "noop": "note", "failed": "FAILED",
                 "skipped": "skipped", "pending": "pending",
                 "running": "running"}
        for step in result.steps:
            head = f"  [{step.id}] {marks.get(step.status, step.status):8s} " \
                   f"{step.task}"
            if step.tool:
                head += f"  (tool: {step.tool})"
            lines.append(head)
            if step.status == "done" and step.output:
                lines.append(f"         -> {step.output[:400]}")
            elif step.error:
                lines.append(f"         !! {step.error}")
        for warning in result.warnings:
            lines.append(f"  warning: {warning}")
        if result.error:
            lines.append(f"  error: {result.error}")
        lines.append("")
        lines.append(result.answer)
        return "\n".join(lines)
