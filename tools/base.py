"""Tool base classes (Stage 6).

A tool is a small, self-describing unit of capability. Each tool declares its
name, description and risk level, and implements ``run(**args)``. The router
calls tools only after the permission layer approves.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Callable

from security.permissions import Risk


@dataclass
class ToolResult:
    ok: bool
    output: Any = None
    error: str | None = None

    def as_text(self) -> str:
        if self.ok:
            if isinstance(self.output, str):
                return self.output
            import json

            return json.dumps(self.output, default=str, indent=2)
        return f"Error: {self.error}"


@dataclass
class Tool:
    name: str
    description: str
    risk: Risk
    func: Callable[..., Any]
    available: Callable[[], bool] | None = None

    def is_available(self) -> bool:
        return True if self.available is None else bool(self.available())

    def parameters(self) -> list[dict[str, Any]]:
        """Derive the tool's parameters from the function signature."""
        try:
            sig = inspect.signature(self.func)
        except (TypeError, ValueError):
            return []
        out: list[dict[str, Any]] = []
        for name, p in sig.parameters.items():
            if name in ("self", "cls"):
                continue
            if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                continue
            ann = ""
            if p.annotation is not inspect.Parameter.empty:
                ann = getattr(p.annotation, "__name__", str(p.annotation))
            out.append({
                "name": name,
                "type": ann,
                "required": p.default is inspect.Parameter.empty,
                "default": None if p.default is inspect.Parameter.empty else p.default,
            })
        return out

    def run(self, **kwargs: Any) -> ToolResult:
        # Drop argument names the function does not accept (small models
        # sometimes invent them), so a near-miss call still works.
        allowed = {p["name"] for p in self.parameters()}
        if allowed:
            kwargs = {k: v for k, v in kwargs.items() if k in allowed}
        try:
            return ToolResult(ok=True, output=self.func(**kwargs))
        except Exception as exc:
            return ToolResult(ok=False, error=f"{type(exc).__name__}: {exc}")

    def spec(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "risk": self.risk.value,
            "available": self.is_available(),
            "params": self.parameters(),
        }
