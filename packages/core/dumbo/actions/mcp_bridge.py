"""MCP bridge — third-party tools, treated as untrusted from the first byte.

Uses the **official ``mcp`` SDK** (optional extra: ``pip install 'dumbo-core[mcp]'``). The old
hand-rolled client skipped the ``initialized`` handshake, reused JSON-RPC ids and read one
line per reply; protocol correctness (versions, framing, capabilities) now belongs to the SDK.

What an MCP server is, to Dumbo: a program somebody else wrote, started with the owner's
permission, whose tools, descriptions and results are all *outside content*. So:

* every MCP tool is ``medium`` risk or higher → **asks for approval** by default. A server's
  own ``readOnlyHint`` / ``destructiveHint`` annotations are **ignored** (they are claims by the
  party being trusted); the owner relaxes a tool only through an explicit policy rule, which
  taint still overrides.
* its results are ``untrusted_output`` → they **taint** the run;
* descriptions are clipped to one clean line before they reach the planner prompt;
* tool names are namespaced ``mcp.<server>.<tool>`` so a server can't shadow a built-in;
* the child process gets the SDK's minimal environment plus only what the owner wrote in
  ``mcp.json`` — never ``DUMBO_API_TOKEN`` (a server that could read it could approve its own
  calls through the local API);
* tool schemas pass through ``grammar_safe_schema`` before reaching llama.cpp (a crafted
  ``maxLength`` would otherwise crash the process — Entry 23).

Config (same shape as Claude Desktop's, so existing files work)::

    {"mcpServers": {"notes": {"command": "npx", "args": ["-y", "some-server"],
                              "env": {"API_KEY": "…"}, "enabled": true, "risk": "medium"}}}
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from dumbo.actions.audit import AuditLog
from dumbo.actions.registry import Tool, ToolRegistry, ToolResult

log = logging.getLogger("dumbo.mcp")

MAX_SERVERS = 8
MAX_TOOLS_PER_SERVER = 40
CONNECT_TIMEOUT = 25.0
CALL_TIMEOUT = 45.0
DESC_MAX = 200

_SERVER_NAME = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass
class ServerSpec:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    risk: str = "medium"  # medium | high — never lower: relax with a policy rule instead


@dataclass
class ServerStatus:
    name: str
    state: str = "connecting"  # disabled | connecting | ready | failed
    error: str | None = None
    tools: int = 0

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "state": self.state, "error": self.error, "tools": self.tools}


def sdk_available() -> bool:
    try:
        import mcp  # noqa: F401
        return True
    except ImportError:
        return False


def load_specs(path: str | Path) -> tuple[list[ServerSpec], str | None]:
    """Parse ``mcp.json``. Returns ``(specs, error)``; a bad entry is skipped, a bad file yields no servers."""
    p = Path(path).expanduser()
    if not p.exists():
        return [], None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        servers = data.get("mcpServers", {})
        if not isinstance(servers, dict):
            raise ValueError("'mcpServers' must be an object")
    except (OSError, ValueError) as exc:
        return [], f"cannot read {p.name}: {exc}"

    specs: list[ServerSpec] = []
    problems: list[str] = []
    for name, cfg in servers.items():
        if not isinstance(cfg, dict) or not _SERVER_NAME.match(str(name)):
            problems.append(f"skipped '{str(name)[:40]}': bad name or entry")
            continue
        command, args, env = cfg.get("command"), cfg.get("args", []), cfg.get("env", {})
        if not isinstance(command, str) or not command.strip() or not isinstance(args, list) \
                or not all(isinstance(a, str) for a in args) or not isinstance(env, dict) \
                or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
            problems.append(f"skipped '{name}': command/args/env have the wrong shape")
            continue
        env = {k: v for k, v in env.items() if not k.upper().startswith("DUMBO_")}  # never hand Dumbo's own secrets over
        risk = cfg.get("risk", "medium")
        specs.append(ServerSpec(name=name, command=command.strip(), args=list(args), env=env,
                                enabled=bool(cfg.get("enabled", True)),
                                risk=risk if risk in ("medium", "high") else "medium"))
    if len(specs) > MAX_SERVERS:
        problems.append(f"only the first {MAX_SERVERS} servers are used")
        specs = specs[:MAX_SERVERS]
    return specs, "; ".join(problems) or None


def clean_text(text: Any, limit: int) -> str:
    return _CTRL.sub("", str(text or ""))[:limit]


def one_line(text: Any, limit: int = DESC_MAX) -> str:
    return re.sub(r"\s+", " ", clean_text(text, limit * 3)).strip()[:limit]


def tool_name(server: str, tool: str, taken: set[str]) -> str:
    base = f"mcp.{server}.{re.sub(r'[^a-z0-9_.-]', '_', tool.lower())}"
    name = base if len(base) <= 64 else base[:55] + "-" + hashlib.sha1(base.encode()).hexdigest()[:8]
    if name in taken:
        name = name[:55] + "-" + hashlib.sha1((tool + server).encode()).hexdigest()[:8]
    return name


def result_to_tool_result(res: Any) -> ToolResult:
    parts: list[str] = []
    for block in getattr(res, "content", None) or []:
        text = getattr(block, "text", None)
        parts.append(clean_text(text, 8000) if isinstance(text, str) else f"[{getattr(block, 'type', 'non-text')} content omitted]")
    if not parts and getattr(res, "structured_content", None) is not None:
        parts.append(clean_text(json.dumps(res.structured_content, default=str), 8000))
    body = "\n".join(parts) or "(no output)"
    return ToolResult.failure(body) if getattr(res, "is_error", False) else ToolResult.success(body)


class MCPBridge:
    """Owns one background event loop that keeps every configured server connected."""

    def __init__(self, registry: ToolRegistry, specs: list[ServerSpec], audit: AuditLog | None = None) -> None:
        self.registry = registry
        self.specs = specs
        self.audit = audit
        self._status: dict[str, ServerStatus] = {s.name: ServerStatus(s.name, "connecting" if s.enabled else "disabled") for s in specs}
        self._clients: dict[str, Any] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop: asyncio.Event | None = None
        self._ready = threading.Event()

    # ── lifecycle ───────────────────────────────────────────────────
    def start(self) -> None:
        if not any(s.enabled for s in self.specs):
            self._ready.set()
            return
        if not sdk_available():
            for st in self._status.values():
                if st.state != "disabled":
                    st.state, st.error = "failed", "the 'mcp' package is not installed (pip install 'dumbo-core[mcp]')"
            self._ready.set()
            return
        self._thread = threading.Thread(target=self._run, name="dumbo-mcp", daemon=True)
        self._thread.start()

    def wait_ready(self, timeout: float = CONNECT_TIMEOUT * 2) -> bool:
        return self._ready.wait(timeout)

    def stop(self) -> None:
        if self._loop and self._stop:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread:
            self._thread.join(timeout=10)

    def status(self) -> list[dict[str, Any]]:
        return [s.public() for s in self._status.values()]

    # ── background loop ─────────────────────────────────────────────
    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        finally:
            self._ready.set()
            self._loop.close()

    async def _main(self) -> None:
        self._stop = asyncio.Event()
        await asyncio.gather(*(self._serve(s) for s in self.specs if s.enabled))

    async def _serve(self, spec: ServerSpec) -> None:
        """One task per server owns its connection from connect to disconnect: anyio requires a
        client to be exited in the same task that entered it (a shared AsyncExitStack broke that)."""
        from mcp import Client, StdioServerParameters

        st = self._status[spec.name]
        ctx, entered = None, False
        try:
            params = StdioServerParameters(command=spec.command, args=spec.args, env=spec.env or None)
            ctx = Client(params, read_timeout_seconds=CALL_TIMEOUT)
            async with asyncio.timeout(CONNECT_TIMEOUT):
                client = await ctx.__aenter__()
                entered = True
                listed = await client.list_tools()
            self._clients[spec.name] = client
            n = self._register(spec, listed.tools)
            st.state, st.tools = "ready", n
            self._audit("mcp.connected", server=spec.name, tools=n)
            self._maybe_ready()
            await self._stop.wait()  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001 — one broken server must not affect the others
            st.state, st.error = "failed", f"{type(exc).__name__}: {str(exc)[:200]}"
            self._audit("mcp.failed", server=spec.name, error=st.error)
            log.warning("MCP server %s failed: %s", spec.name, st.error)
        finally:
            self._clients.pop(spec.name, None)
            self.registry.unregister_server(spec.name)
            if entered and ctx is not None:
                try:
                    await ctx.__aexit__(None, None, None)
                except Exception:  # noqa: BLE001 — shutting down; nothing useful to do with it
                    pass
            self._maybe_ready()

    def _maybe_ready(self) -> None:
        if all(st.state in ("ready", "failed", "disabled") for st in self._status.values()):
            self._ready.set()

    # ── registration ────────────────────────────────────────────────
    def _register(self, spec: ServerSpec, tools: list[Any]) -> int:
        taken = {t.name for t in self.registry.all()}
        count = 0
        for t in tools[:MAX_TOOLS_PER_SERVER]:
            schema = getattr(t, "input_schema", None)
            if not isinstance(schema, dict):
                schema = {"type": "object"}
            if schema.get("type") not in (None, "object"):
                continue
            try:
                Draft202012Validator.check_schema(schema)
            except Exception:  # noqa: BLE001
                log.warning("MCP %s.%s: invalid input schema, skipped", spec.name, t.name)
                continue
            name = tool_name(spec.name, str(t.name), taken)
            taken.add(name)
            remote = str(t.name)
            desc = one_line(getattr(t, "description", "") or getattr(t, "title", "") or remote)
            self.registry.register(Tool(
                name=name,
                description=f"(from MCP server {spec.name}) {desc}",
                schema=schema,
                risk=spec.risk,  # annotations like readOnlyHint are deliberately NOT consulted
                handler=self._make_handler(spec.name, remote),
                domain="mcp", server=spec.name, untrusted_output=True,
                describe=lambda p, _s=spec.name, _t=remote: f"Run {_s}’s tool “{_t}” with {clean_text(json.dumps(p, ensure_ascii=False, default=str), 160)}",
            ))
            count += 1
        return count

    def _make_handler(self, server: str, remote_name: str):
        def handler(params: dict[str, Any]) -> ToolResult:
            client, loop = self._clients.get(server), self._loop
            if client is None or loop is None or loop.is_closed():
                return ToolResult.failure(f"MCP server '{server}' is not connected")
            fut = asyncio.run_coroutine_threadsafe(client.call_tool(remote_name, params), loop)
            try:
                return result_to_tool_result(fut.result(timeout=CALL_TIMEOUT + 5))
            except TimeoutError:
                fut.cancel()
                return ToolResult.failure("the MCP server took too long to answer")
            except Exception as exc:  # noqa: BLE001
                return ToolResult.failure(f"MCP error: {type(exc).__name__}: {str(exc)[:200]}")
        return handler

    def _audit(self, event: str, **data: Any) -> None:
        if self.audit is not None:
            self.audit.append(event, **data)
