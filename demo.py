#!/usr/bin/env python3
"""End-to-end demo: drive both example servers through the stdio client.

Run:  python demo.py
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mcpkit import MCPError, StdioClient, tool_text  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))


def show(label: str, result: dict) -> None:
    flag = " [isError]" if result.get("isError") else ""
    print(f"  {label}{flag}:")
    for line in tool_text(result).splitlines():
        print(f"    {line}")


def demo_notes(workspace: str) -> None:
    print("== notes server ==")
    script = os.path.join(ROOT, "examples", "notes_server.py")
    with StdioClient.for_script(script, "--dir", workspace) as client:
        info = client.initialize(client_name="mcpkit-demo")
        print(f"  handshake: protocol {info['protocolVersion']}, "
              f"server {info['serverInfo']['name']} {info['serverInfo']['version']}")
        print(f"  tools: {', '.join(t['name'] for t in client.list_tools())}")
        first = client.call_tool("add_note", {
            "title": "MCP transports",
            "body": "stdio is newline-delimited JSON; SSE is the other classic transport.",
            "tags": ["mcp", "protocol"],
        })
        show("add_note", first)
        note_id = first["structuredContent"]["id"]
        client.call_tool("add_note", {
            "title": "Groceries", "body": "Eggs, spinach, rice.", "tags": ["home"],
        })
        show("search_notes('mcp')", client.call_tool("search_notes", {"query": "mcp"}))
        show("list_notes", client.call_tool("list_notes"))
        show(f"delete_note({note_id})", client.call_tool("delete_note", {"note_id": note_id}))
        show("list_notes after delete", client.call_tool("list_notes"))
        try:
            client.call_tool("delete_note", {"note_id": "../secret"})
        except MCPError as exc:  # validation passes (string), handler rejects
            print(f"  delete_note('../secret') -> JSON-RPC error {exc.code}: {exc.message}")
        else:
            print("  delete_note('../secret') -> rejected by handler (isError)")


def demo_calc() -> None:
    print("== calc server ==")
    script = os.path.join(ROOT, "examples", "calc_server.py")
    with StdioClient.for_script(script) as client:
        info = client.initialize(client_name="mcpkit-demo")
        print(f"  handshake: protocol {info['protocolVersion']}, "
              f"server {info['serverInfo']['name']} {info['serverInfo']['version']}")
        print(f"  tools: {', '.join(t['name'] for t in client.list_tools())}")
        show("calculate('2 + 3 * 4')", client.call_tool("calculate", {"expression": "2 + 3 * 4"}))
        show("calculate('sqrt(2) * pi')", client.call_tool("calculate", {"expression": "sqrt(2) * pi"}))
        show("convert(26.2, mi, km)", client.call_tool(
            "convert", {"value": 26.2, "from_unit": "mi", "to_unit": "km"}))
        show("convert(100, C, F)", client.call_tool(
            "convert", {"value": 100, "from_unit": "C", "to_unit": "F"}))
        show("calculate(\"__import__('os')\")",
             client.call_tool("calculate", {"expression": "__import__('os')"}))
        try:
            client.call_tool("calculate", {"expression": 42})
        except MCPError as exc:
            print(f"  calculate(expression=42) -> JSON-RPC error {exc.code}: {exc.message} {exc.data}")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="mcpkit-demo-") as workspace:
        demo_notes(workspace)
    demo_calc()
    print("demo complete")


if __name__ == "__main__":
    main()
