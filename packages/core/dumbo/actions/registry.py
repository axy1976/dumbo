"""Tool registry — the closed set of things Dumbo can *do*.

A tool's **risk is declared here, in code**. The model chooses *which* tool and with what
arguments; it never gets to say how risky that is (the old planner shipped a ``risk_level``
alongside each step, and the request body could override approvals — see ``approvals.py``).

Arguments are validated against the tool's JSON Schema before anything else happens, then
passed through the tool's ``normalize`` hook (resolve a path, canonicalise a name). Policy
and approvals both operate on the *normalised* arguments, so what the human approves is
exactly what runs.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from jsonschema import Draft202012Validator

MAX_OUTPUT_CHARS = 6000
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.\-]{0,63}$")
RISKS = ("low", "medium", "high", "critical")


class ToolInputError(ValueError):
    """The arguments are invalid or not allowed for this tool (message is safe to show)."""


@dataclass
class ToolResult:
    ok: bool
    output: str = ""
    error: str | None = None
    truncated: bool = False

    @classmethod
    def success(cls, output: str) -> "ToolResult":
        truncated = len(output) > MAX_OUTPUT_CHARS
        return cls(True, output[:MAX_OUTPUT_CHARS], None, truncated)

    @classmethod
    def failure(cls, error: str) -> "ToolResult":
        return cls(False, "", error[:500])


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    risk: str
    handler: Callable[[dict[str, Any]], "ToolResult | str"]
    domain: str = "general"
    describe: Callable[[dict[str, Any]], str] | None = None
    normalize: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    untrusted_output: bool = False  # its result is outside content -> taints the run
    server: str = ""  # MCP server name for tools that come from one
    planner: bool = True  # False: never shown to the model; only a code-side router may call it
    # (goal, args) pairs shown to the planner as worked examples; small models need them
    examples: tuple[tuple[str, dict[str, Any]], ...] = ()
    _validator: Any = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not _NAME_RE.match(self.name):
            raise ValueError(f"invalid tool name '{self.name}'")
        if self.risk not in RISKS:
            raise ValueError(f"invalid risk '{self.risk}' for tool '{self.name}'")
        Draft202012Validator.check_schema(self.schema)
        object.__setattr__(self, "_validator", Draft202012Validator(self.schema))

    def prepare(self, params: Any) -> dict[str, Any]:
        """Validate + normalise raw arguments. Raises :class:`ToolInputError`."""
        if not isinstance(params, dict):
            raise ToolInputError("arguments must be an object")
        errors = sorted(self._validator.iter_errors(params), key=lambda e: list(e.path))
        if errors:
            e = errors[0]
            where = ".".join(str(p) for p in e.path) or "arguments"
            raise ToolInputError(f"{where}: {e.message[:200]}")
        out = dict(params)
        if self.normalize is not None:
            out = self.normalize(out)
        return out

    def summarize(self, params: dict[str, Any]) -> str:
        """Human-facing one-liner, built by code from validated params."""
        if self.describe is not None:
            try:
                return self.describe(params)[:300]
            except Exception:  # noqa: BLE001
                pass
        shown = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in params.items())
        return f"{self.name}({shown})"[:300]


class ToolRegistry:
    """Thread-safe: MCP servers register their tools from a background thread while requests read."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._lock = threading.RLock()

    def register(self, tool: Tool) -> Tool:
        with self._lock:
            if tool.name in self._tools:
                raise ValueError(f"tool '{tool.name}' is already registered")
            self._tools[tool.name] = tool
        return tool

    def unregister_server(self, server: str) -> int:
        with self._lock:
            gone = [n for n, t in self._tools.items() if t.server == server]
            for n in gone:
                del self._tools[n]
        return len(gone)

    def get(self, name: str) -> Tool | None:
        with self._lock:
            return self._tools.get(name)

    def all(self) -> list[Tool]:
        with self._lock:
            return sorted(self._tools.values(), key=lambda t: t.name)

    def __len__(self) -> int:
        with self._lock:
            return len(self._tools)

    def catalog(self) -> list[dict[str, Any]]:
        return [{"name": t.name, "description": t.description, "risk": t.risk, "domain": t.domain,
                 "server": t.server or None, "untrusted_output": t.untrusted_output,
                 "schema": t.schema} for t in self.all()]
