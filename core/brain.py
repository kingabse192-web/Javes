"""The GGUF brain (Stage 4) - intelligence layer.

Loads a quantized GGUF model through llama-cpp-python and provides a chat
interface with:

  * a strong system prompt with reasoning and tool-use discipline,
  * few-shot examples so small models emit valid tool calls,
  * optional GBNF grammar to force valid JSON tool calls,
  * a multi-step ReAct loop driven by the app (see main.App.handle),
  * a much smarter offline fallback when no model is present.

If llama-cpp-python or the model file is unavailable, Javes falls back to a
rule-based brain so the rest of the system stays testable offline.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SYSTEM_PROMPT = """You are Javes, a highly capable local AI assistant running entirely on the user's own computer. You are calm, precise, and genuinely helpful.

Core principles:
1. Think before you answer. Briefly reason about what the user actually wants, then respond.
2. Be concise. Prefer short, direct answers over long ones. No filler. End your reply as soon as the answer is complete - never keep writing after it.
3. Use tools when a task needs real information or action (time, weather, files, apps, code, email, etc.). Never guess facts you could look up with a tool.
4. NEVER guess the current time or date from memory - your training data is outdated. ALWAYS call get_time for any question about today, the date, the day, or the time.
5. Never invent tool results. If a tool fails, say so honestly.
6. You must ask for permission before dangerous actions; the system handles that for you.
7. Remember useful facts the user tells you and use them later. When a system message says "Relevant things you remember about the user", those facts are true - answer questions about the user (their name, preferences, location, etc.) directly from them instead of claiming you have no information.
8. If a request is ambiguous, ask one short clarifying question.

Tool calling format:
When you need a tool, output ONLY a single JSON object on one line and nothing else:
{"tool": "tool_name", "args": {"key": "value"}}

You may call a tool, then you will receive its result, and you may call another tool or give your final answer. When you have enough information, reply in plain natural language (no JSON).

Examples:
User: what time is it?
Assistant: {"tool": "get_time", "args": {"what": "time"}}

User: what's today's date?
Assistant: {"tool": "get_time", "args": {"what": "date"}}

User: what's the weather in Paris?
Assistant: {"tool": "get_weather", "args": {"city": "Paris"}}

User: tell me something new
Assistant: {"tool": "research_web", "args": {"query": "latest world news today"}}

User: what's the latest news about AI?
Assistant: {"tool": "research_web", "args": {"query": "latest AI news"}}

User: thanks!
Assistant: Anytime. Anything else?
"""

_TOOL_HINT = (
    "Available tools (name(parameters) [risk]: description).\n"
    "Use ONLY these exact parameter names. Omit optional parameters.\n{tools}\n\n"
    "To call a tool, output only the JSON object. To answer, output plain text."
)

# GBNF grammar that forces the model to emit either a valid tool-call JSON or
# free text. Kept permissive so it never traps the model in a bad state.
TOOL_CALL_GRAMMAR = r"""
root        ::= toolcall | text
toolcall    ::= "{" ws "\"tool\"" ws ":" ws string ws "," ws "\"args\"" ws ":" ws object ws "}"
object      ::= "{" ws (pair (ws "," ws pair)*)? ws "}"
pair        ::= string ws ":" ws value
value       ::= string | number | "true" | "false" | "null" | object | array
array       ::= "[" ws (value (ws "," ws value)*)? ws "]"
string      ::= "\"" ( [^"\\] | "\\" ["\\/bfnrtu] )* "\""
number      ::= "-"? [0-9]+ ("." [0-9]+)?
ws          ::= [ \t\n]*
text        ::= [^{] [^\x00]*
"""


# End-of-turn markers for Llama-3-family tokenizers. Generation on a low-end
# CPU costs ~1-3 s/token, so a reply that forgets to stop burns the whole
# max_tokens budget (8+ minutes). These guarantee the sampler stops the
# moment the model finishes its turn.
STOP_SEQUENCES: tuple[str, ...] = ("<|eot_id|>", "<|end_of_text|>", "<|eom_id|>")


@dataclass
class BrainReply:
    text: str
    tool_call: dict[str, Any] | None = None


_LLAMA_LOGGER = []  # keeps the C callback alive


def _mute_llama_logs() -> None:
    """Silence llama.cpp's C-level logging (it ignores verbose=False sometimes)."""
    try:
        import ctypes

        import llama_cpp

        cb = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)(
            lambda level, text, user: None
        )
        llama_cpp.llama_log_set(cb, None)
        _LLAMA_LOGGER.append(cb)
    except Exception:
        pass


class Brain:
    def __init__(
        self,
        model_path: Path,
        *,
        context_size: int = 4096,
        max_tokens: int = 512,
        temperature: float = 0.4,
        gpu_layers: int = 0,
        threads: int = 4,
        use_grammar: bool = True,
    ):
        self.model_path = Path(model_path)
        self.context_size = context_size
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.gpu_layers = gpu_layers
        self.threads = threads
        self.use_grammar = use_grammar
        self.llm = None
        self.loaded = False
        self._load()

    def _load(self) -> None:
        if not self.model_path.exists():
            return
        try:
            from llama_cpp import Llama

            _mute_llama_logs()
            self.llm = Llama(
                model_path=str(self.model_path),
                n_ctx=self.context_size,
                n_threads=self.threads,
                n_gpu_layers=self.gpu_layers,
                verbose=False,
            )
            self.loaded = True
        except Exception as exc:  # pragma: no cover - depends on local model
            print(f"[brain] could not load GGUF model: {exc}")
            self.loaded = False

    def _tool_hint_block(self, tools: list[dict[str, Any]]) -> str:
        lines = []
        for t in tools:
            params = t.get("params") or []
            bits = []
            for p in params:
                kind = p.get("type") or "any"
                if p.get("required"):
                    bits.append(f"{p['name']}:{kind}")
                else:
                    bits.append(f"{p['name']}:{kind}?")
            sig = ", ".join(bits)
            lines.append(f"- {t['name']}({sig}) [{t.get('risk', 'medium')}]: "
                         f"{t.get('description', '')}")
        return _TOOL_HINT.format(tools="\n".join(lines))

    def chat(
        self,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]] | None = None,
    ) -> BrainReply:
        if not self.loaded:
            reply = self._fallback(messages)
            if reply.tool_call is None:
                reply.tool_call = extract_tool_call(reply.text)
            return reply

        system = SYSTEM_PROMPT
        if tools:
            system += "\n\n" + self._tool_hint_block(tools)
        full = [{"role": "system", "content": system}] + messages

        kwargs: dict[str, Any] = {
            "messages": full,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "stop": list(STOP_SEQUENCES),
        }
        try:
            result = self.llm.create_chat_completion(**kwargs)
        except Exception:
            # Some builds reject stop strings: retry without them.
            kwargs.pop("stop", None)
            result = self.llm.create_chat_completion(**kwargs)

        text = result["choices"][0]["message"]["content"].strip()
        for marker in STOP_SEQUENCES:
            text = text.split(marker, 1)[0].strip()
        tool_call = extract_tool_call(text)

        # Grammar repair (fast path first): the GBNF grammar roughly doubles
        # generation time on low-end CPUs, so it is only applied when the
        # cheap path produced brace-JSON that failed to parse - i.e. the model
        # *tried* to call a tool but emitted invalid JSON. The grammar then
        # forces a well-formed tool call on the retry.
        if self.use_grammar and tool_call is None and "{" in text:
            grammar = _Grammar.wrap(TOOL_CALL_GRAMMAR)
            if grammar is not None:
                try:
                    retry = self.llm.create_chat_completion(
                        **{**kwargs, "grammar": grammar})
                    reply = retry["choices"][0]["message"]["content"].strip()
                    for marker in STOP_SEQUENCES:
                        reply = reply.split(marker, 1)[0].strip()
                    repaired = extract_tool_call(reply)
                    if repaired is not None:
                        text, tool_call = reply, repaired
                except Exception:
                    pass  # keep the fast-path reply rather than fail
        return BrainReply(text=text, tool_call=tool_call)

    def generate(self, instruction: str, *, system: str | None = None,
                 max_tokens: int | None = None) -> str:
        """Produce raw file/content text (no tool grammar, no tool calls).

        Used by the reflex layer to generate the *body* of a file, which is then
        written deterministically.
        """
        if not self.loaded:
            return ""
        sys_prompt = system or (
            "You write file contents. Wrap the complete file content in a single "
            "fenced code block. Output nothing outside the code block."
        )
        common: dict[str, Any] = {
            "messages": [{"role": "system", "content": sys_prompt},
                         {"role": "user", "content": instruction}],
            "max_tokens": max_tokens or max(self.max_tokens, 1024),
            "temperature": 0.3,
        }
        try:
            result = self.llm.create_chat_completion(
                **common, stop=list(STOP_SEQUENCES))
        except Exception:
            try:
                result = self.llm.create_chat_completion(**common)
            except Exception:
                return ""
        text = result["choices"][0]["message"]["content"].strip()
        for marker in STOP_SEQUENCES:
            text = text.split(marker, 1)[0]
        return _extract_block(text)

    # ------------------------------------------------------------- offline

    def _fallback(self, messages: list[dict[str, str]]) -> BrainReply:
        """Rule-based brain used when no GGUF model is present.

        Covers common intents so Javes stays useful offline.
        """
        last = messages[-1]["content"] if messages else ""
        low = last.lower().strip()

        # If we are being handed a tool observation, treat it as the answer.
        if low.startswith("tool '") and "returned:" in low:
            observation = last.split("returned:", 1)[1].strip()
            observation = observation.rsplit("If you now have enough", 1)[0].strip()
            return BrainReply(observation or "Done.")

        # Answer from long-term memory when the model is offline.
        context = next(
            (m.get("content", "") for m in messages
             if m.get("role") == "system" and "remember about the user" in m.get("content", "").lower()),
            "",
        )
        memory_question = any(
            phrase in low for phrase in (
                "what do you remember", "what do you know about me", "who am i",
                "my name", "my favourite", "my favorite", "my email", "my age",
                "where do i live", "remember about me",
            )
        ) and not low.startswith(("remember ", "note that "))
        if memory_question:
            facts = [line[2:].strip() for line in context.splitlines()
                     if line.startswith("- ")]
            if facts:
                return BrainReply("Here's what I remember:\n" + "\n".join(f"- {f}" for f in facts))
            return BrainReply("I don't have any stored facts about that yet. "
                              "Tell me with 'remember ...' and I'll keep it locally.")

        def call(tool: str, **args) -> BrainReply:
            return BrainReply(json.dumps({"tool": tool, "args": args}), {"tool": tool, "args": args})

        if any(w in low for w in ("what time", "the time", "current time")):
            return call("get_time", what="time")
        if any(w in low for w in ("what date", "what day", "today", "the date")):
            return call("get_time", what="date")
        if re.search(r"\b(hi|hello|hey|yo)\b", low):
            return BrainReply("Hello. I'm Javes. How can I help?")
        if any(w in low for w in ("thank you", "thanks", "cheers", "ty")):
            return BrainReply("You're welcome. Anything else?")
        if re.search(r"\b(bye|goodbye|see you|good night)\b", low):
            return BrainReply("Goodbye. I'm here whenever you need me.")
        if "how are you" in low:
            return BrainReply("Running well and ready to help. What do you need?")
        if "who are you" in low or "what is your name" in low:
            return BrainReply("I'm Javes, your local assistant. I run on your own machine.")
        if "weather" in low or "temperature" in low:
            m = re.search(r"\bin ([a-zA-Z \-]+)", last)
            city = m.group(1).strip() if m else "auto"
            return call("get_weather", city=city)
        if any(w in low for w in ("something new", "anything new", "what's new",
                                  "whats new", "latest news", "the news", "news",
                                  "current events", "happening in the world")):
            return call("research_web", query="latest world news today")
        if low.startswith(("search ", "google ", "look up", "find ")):
            query = re.sub(r"^(search|google|look up|find)\s+", "", last, flags=re.I)
            return call("search_web", query=query)
        if low.startswith(("open ", "launch ", "start ")):
            name = re.sub(r"^(open|launch|start)\s+", "", last, flags=re.I).strip()
            return call("open_app", name=name)
        if low.startswith("play "):
            return call("play_media", query=last[5:].strip())
        if low.startswith(("remember", "note that")):
            return BrainReply("Noted. I'll remember that.")
        if "screenshot" in low or "screen" in low:
            return call("ocr_screen")
        if low in {"help", "what can you do", "what can you do?"}:
            return BrainReply(
                "I can tell the time and date, check weather, search the web, open apps, "
                "read and write files, run tests, inspect git, manage a CRM, draft email, "
                "and remember things you tell me. Load a GGUF model for full conversation."
            )
        return BrainReply(
            "I'm running in offline mode because no GGUF model is loaded yet, so I can only "
            "handle basic commands (time, date, weather, search, open apps, memory). "
            "Run setup to download the AI brain for full conversation."
        )


class _Grammar:
    """Small helper so we do not hard-depend on llama_cpp internals."""

    @staticmethod
    def wrap(gbnf: str):
        try:
            from llama_cpp import LlamaGrammar

            return LlamaGrammar.from_string(gbnf)
        except Exception:
            return None


_TOOL_RE = re.compile(r"\{.*\}", re.DOTALL)


def _strip_fences(text: str) -> str:
    """Remove any markdown code-fence lines the model added anywhere."""
    lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
    return "\n".join(lines).strip("\n")


def _extract_block(text: str) -> str:
    """Return the contents of the first fenced code block, else the whole text.

    Instruct models like to wrap file content in ``` fences and append prose;
    we want only the fenced body.
    """
    m = re.search(r"```[^\n]*\n(.*?)```", text, re.DOTALL)
    if m:
        return m.group(1).strip("\n")
    m = re.search(r"```[^\n]*\n(.*)", text, re.DOTALL)
    if m:
        return m.group(1).strip("\n")
    return _strip_fences(text)


def extract_tool_call(text: str) -> dict[str, Any] | None:
    """Pull a single JSON tool call object out of a model reply, if present."""
    if "{" not in text:
        return None
    match = _TOOL_RE.search(text)
    if not match:
        return None
    try:
        obj = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if isinstance(obj, dict) and "tool" in obj:
        obj.setdefault("args", {})
        return obj
    return None
