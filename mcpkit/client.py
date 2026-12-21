"""Minimal MCP clients: subprocess-over-stdio and in-memory.

Both expose the same small interface: initialize(), ping(), list_tools(),
call_tool(), close(). Requests are synchronous and sequential (one in
flight at a time), which is all the demo, tests, and benchmark need.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

from .server import LATEST_PROTOCOL_VERSION, MCPServer


class MCPError(Exception):
    """A JSON-RPC error response from the server."""

    def __init__(self, code: int, message: str, data=None):
        super().__init__(f"JSON-RPC error {code}: {message}")
        self.code = code
        self.message = message
        self.data = data


def tool_text(result: dict) -> str:
    """Concatenate the text content blocks of a tools/call result."""
    parts = [block.get("text", "") for block in result.get("content", [])
             if block.get("type") == "text"]
    return "\n".join(parts)


class _BaseClient:
    def __init__(self):
        self._next_id = 0
        self.server_info: dict | None = None
        self.negotiated_protocol_version: str | None = None
        self.server_capabilities: dict | None = None

    # Implemented by subclasses: _send(message: dict) -> response dict | None
    def _send(self, message: dict):  # pragma: no cover - interface
        raise NotImplementedError

    def _request(self, method: str, params: dict | None = None):
        self._next_id += 1
        message = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        response = self._send(message)
        if response is None:
            raise MCPError(-32603, f"no response to {method}")
        if "error" in response:
            error = response["error"]
            raise MCPError(error.get("code", -32603), error.get("message", ""),
                           error.get("data"))
        return response.get("result", {})

    def _notify(self, method: str, params: dict | None = None) -> None:
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._send(message)

    def initialize(self, client_name: str = "mcpkit-client",
                   client_version: str = "0.1.0",
                   protocol_version: str = LATEST_PROTOCOL_VERSION) -> dict:
        """Run the MCP handshake: initialize, then notifications/initialized."""
        result = self._request("initialize", {
            "protocolVersion": protocol_version,
            "capabilities": {},
            "clientInfo": {"name": client_name, "version": client_version},
        })
        self.negotiated_protocol_version = result.get("protocolVersion")
        self.server_info = result.get("serverInfo")
        self.server_capabilities = result.get("capabilities")
        self._notify("notifications/initialized")
        return result

    def ping(self) -> dict:
        return self._request("ping")

    def list_tools(self) -> list[dict]:
        return self._request("tools/list").get("tools", [])

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        """Call a tool. Returns the raw result dict (content, isError).

        JSON-RPC level failures (unknown tool, invalid arguments) raise
        MCPError; tool-level failures come back with isError true.
        """
        return self._request("tools/call",
                             {"name": name, "arguments": arguments or {}})

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class InMemoryClient(_BaseClient):
    """Client wired straight to an MCPServer in the same process.

    Messages still go through a JSON serialize/parse round trip so tests
    exercise the same wire format as the stdio transport.
    """

    def __init__(self, server: MCPServer):
        super().__init__()
        self.server = server

    def _send(self, message: dict):
        line = json.dumps(message)
        response_line = self.server.handle_line(line)
        return None if response_line is None else json.loads(response_line)


class StdioClient(_BaseClient):
    """Client that spawns an MCP server subprocess and talks over stdio."""

    def __init__(self, command: list[str], env: dict | None = None,
                 cwd: str | None = None):
        super().__init__()
        child_env = dict(os.environ)
        if env:
            child_env.update(env)
        self._proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=child_env,
            cwd=cwd,
        )

    @classmethod
    def for_script(cls, script_path: str, *args: str, **kwargs) -> "StdioClient":
        """Spawn ``python -u <script> [args...]`` as the server."""
        return cls([sys.executable, "-u", script_path, *args], **kwargs)

    def _send(self, message: dict):
        if self._proc.stdin is None or self._proc.stdout is None:
            raise MCPError(-32603, "server pipes are closed")
        self._proc.stdin.write(json.dumps(message) + "\n")
        self._proc.stdin.flush()
        if "id" not in message:
            return None
        line = self._proc.stdout.readline()
        if not line:
            stderr = ""
            if self._proc.stderr is not None:
                try:
                    stderr = self._proc.stderr.read() or ""
                except Exception:
                    stderr = ""
            raise MCPError(-32603,
                           f"server closed stdout (exit {self._proc.poll()}); "
                           f"stderr: {stderr.strip()[:500]}")
        return json.loads(line)

    def close(self) -> None:
        proc = self._proc
        if proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
                proc.wait(timeout=5)
