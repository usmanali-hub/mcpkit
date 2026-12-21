"""End-to-end tests over a real subprocess stdio transport."""

import json
import os
import subprocess
import sys

import pytest

from mcpkit import MCPError, StdioClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CALC = os.path.join(ROOT, "examples", "calc_server.py")
NOTES = os.path.join(ROOT, "examples", "notes_server.py")


def test_stdio_client_against_calc_server():
    with StdioClient.for_script(CALC) as client:
        info = client.initialize(client_name="pytest")
        assert info["serverInfo"]["name"] == "mcpkit-calc"
        assert {t["name"] for t in client.list_tools()} == {"calculate", "convert"}
        result = client.call_tool("calculate", {"expression": "6 * 7"})
        assert result["structuredContent"]["result"] == 42
        assert client.ping() == {}


def test_stdio_client_unknown_tool_raises_mcp_error():
    with StdioClient.for_script(CALC) as client:
        client.initialize()
        with pytest.raises(MCPError) as excinfo:
            client.call_tool("teleport", {})
        assert excinfo.value.code == -32602


def test_stdio_notes_server_persists_between_processes(tmp_path):
    workspace = str(tmp_path / "ws")
    with StdioClient.for_script(NOTES, "--dir", workspace) as client:
        client.initialize()
        client.call_tool("add_note", {"title": "First process", "body": "hello"})
    with StdioClient.for_script(NOTES, "--dir", workspace) as client:
        client.initialize()
        notes = client.call_tool("list_notes")["structuredContent"]["notes"]
        assert [n["title"] for n in notes] == ["First process"]


def test_malformed_line_does_not_kill_server_process():
    proc = subprocess.Popen(
        [sys.executable, "-u", CALC],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, bufsize=1)
    try:
        proc.stdin.write("this is not json\n")
        proc.stdin.flush()
        parse_error = json.loads(proc.stdout.readline())
        assert parse_error["error"]["code"] == -32700
        assert proc.poll() is None, "server must survive a malformed line"

        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n")
        proc.stdin.flush()
        assert json.loads(proc.stdout.readline())["result"] == {}
    finally:
        proc.stdin.close()
        proc.wait(timeout=5)
