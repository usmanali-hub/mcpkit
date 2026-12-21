"""Shared fixtures: a ready in-memory client and example-server builders."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "examples"))

from mcpkit import InMemoryClient, MCPServer, ToolError  # noqa: E402


def build_echo_server() -> MCPServer:
    server = MCPServer("test-server", version="1.2.3")

    @server.tool()
    def add(a: float, b: float) -> dict:
        """Add two numbers."""
        return {"result": a + b}

    @server.tool()
    def greet(name: str, punctuation: str = "!") -> str:
        """Greet someone."""
        return f"Hello, {name}{punctuation}"

    @server.tool()
    def boom() -> str:
        """Always raise an unexpected error."""
        raise RuntimeError("kaboom")

    @server.tool()
    def pick(color: str) -> str:
        """Pick a color (enum-validated via explicit schema below)."""
        return color

    # Replace pick's derived schema with an enum schema.
    server.get_tool("pick").input_schema = {
        "type": "object",
        "properties": {"color": {"type": "string", "enum": ["red", "green"]}},
        "required": ["color"],
        "additionalProperties": False,
    }

    @server.tool()
    def expected_failure() -> str:
        """Raise a ToolError."""
        raise ToolError("that input makes no sense")

    return server


@pytest.fixture()
def server() -> MCPServer:
    return build_echo_server()


@pytest.fixture()
def client(server) -> InMemoryClient:
    c = InMemoryClient(server)
    c.initialize(client_name="pytest")
    return c
