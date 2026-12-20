"""MCP (Model Context Protocol) config reader — LEGACY, listing only.

Superseded by ``dumbo.actions.mcp_bridge`` (official SDK, approvals, untrusted-output tagging).
This hand-rolled client skipped the ``initialized`` handshake and is no longer used to run tools.

Connects Dumbo to any MCP server — filesystem, GitHub, Slack, Linear, Notion,
Home Assistant, and more. All MCP servers run locally or on your own infrastructure.

See: https://modelcontextprotocol.io
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class MCPTool:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class MCPServer:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    tools: list[MCPTool] = field(default_factory=list)
    _process: subprocess.Popen | None = None


class MCPClient:
    """Client for managing MCP server connections."""

    def __init__(self, config_path: str | None = None) -> None:
        self.config_path = Path(config_path).expanduser() if config_path else None
        self.servers: dict[str, MCPServer] = {}
        self._load_config()

    def _load_config(self) -> None:
        """Load MCP server configuration from ~/.dumbo/mcp.json."""
        path = self.config_path or Path("~/.dumbo/mcp.json").expanduser()
        if not path.exists():
            return
        try:
            with open(path, encoding="utf-8") as f:
                config = json.load(f)
            for name, server_cfg in config.get("mcpServers", {}).items():
                self.servers[name] = MCPServer(
                    name=name,
                    command=server_cfg.get("command", ""),
                    args=server_cfg.get("args", []),
                    env=server_cfg.get("env", {}),
                    enabled=server_cfg.get("enabled", True),
                )
        except (json.JSONDecodeError, OSError):
            pass

    def list_servers(self) -> list[str]:
        """Return names of all configured MCP servers."""
        return list(self.servers.keys())

    def list_tools(self, server_name: str) -> list[MCPTool]:
        """List tools available on an MCP server."""
        server = self.servers.get(server_name)
        if not server or not server.enabled:
            return []
        return server.tools

    def start_server(self, server_name: str) -> bool:
        """Start an MCP server subprocess (stdio transport)."""
        server = self.servers.get(server_name)
        if not server or not server.enabled:
            return False
        if server._process is not None:
            return True  # already running

        env = {**{k: v for k, v in subprocess.os.environ.items() if k != "DUMBO_API_TOKEN"}, **server.env}
        try:
            server._process = subprocess.Popen(
                [server.command, *server.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                text=True,
            )
            # Introspect tools via MCP initialize + tools/list
            self._introspect_tools(server)
            return True
        except Exception:
            return False

    def stop_server(self, server_name: str) -> None:
        """Stop an MCP server subprocess."""
        server = self.servers.get(server_name)
        if server and server._process:
            server._process.terminate()
            server._process = None
            server.tools = []

    def _introspect_tools(self, server: MCPServer) -> None:
        """Query the MCP server for its available tools."""
        if not server._process or not server._process.stdin:
            return

        # MCP initialize request
        init_msg = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "dumbo", "version": "0.1.0"},
            },
        }
        try:
            server._process.stdin.write(json.dumps(init_msg) + "\n")
            server._process.stdin.flush()
            init_response = server._process.stdout.readline()
            _ = json.loads(init_response) if init_response else {}

            # tools/list request
            tools_msg = {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/list",
                "params": {},
            }
            server._process.stdin.write(json.dumps(tools_msg) + "\n")
            server._process.stdin.flush()
            tools_response = server._process.stdout.readline()
            if tools_response:
                data = json.loads(tools_response)
                for tool in data.get("result", {}).get("tools", []):
                    server.tools.append(
                        MCPTool(
                            name=tool.get("name", ""),
                            description=tool.get("description", ""),
                            input_schema=tool.get("inputSchema", {}),
                        )
                    )
        except Exception:
            pass

    def call_tool(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Call a tool on an MCP server and return the result."""
        server = self.servers.get(server_name)
        if not server or not server._process:
            return {"error": f"MCP server '{server_name}' not running"}

        msg = {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        try:
            server._process.stdin.write(json.dumps(msg) + "\n")
            server._process.stdin.flush()
            response = server._process.stdout.readline()
            if response:
                return json.loads(response)
        except Exception as exc:
            return {"error": str(exc)}
        return {"error": "No response from MCP server"}

    def close(self) -> None:
        """Stop all MCP servers."""
        for name in list(self.servers.keys()):
            self.stop_server(name)
