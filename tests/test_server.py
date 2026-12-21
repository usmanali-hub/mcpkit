"""Protocol-level tests: handshake, lifecycle, errors, validation."""

import json

import pytest

from mcpkit import InMemoryClient, MCPError, MCPServer, tool_text


def raw(server, message):
    return server.handle_message(message)


def initialize_msg(protocol="2025-03-26", msg_id=1):
    return {
        "jsonrpc": "2.0", "id": msg_id, "method": "initialize",
        "params": {"protocolVersion": protocol, "capabilities": {},
                   "clientInfo": {"name": "pytest", "version": "0"}},
    }


# -- handshake / lifecycle --------------------------------------------------

def test_initialize_handshake(server):
    response = raw(server, initialize_msg())
    result = response["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert result["serverInfo"] == {"name": "test-server", "version": "1.2.3"}
    assert result["capabilities"]["tools"] == {"listChanged": False}
    assert server.client_info["name"] == "pytest"


def test_initialize_accepts_older_supported_version(server):
    response = raw(server, initialize_msg(protocol="2024-11-05"))
    assert response["result"]["protocolVersion"] == "2024-11-05"


def test_initialize_unsupported_version_falls_back_to_latest(server):
    response = raw(server, initialize_msg(protocol="1999-01-01"))
    assert response["result"]["protocolVersion"] == "2025-03-26"


def test_initialize_missing_params_is_invalid_params(server):
    bad = initialize_msg()
    del bad["params"]["protocolVersion"]
    response = raw(server, bad)
    assert response["error"]["code"] == -32602
    assert any("protocolVersion" in p for p in response["error"]["data"])


def test_tools_list_before_initialize_is_rejected(server):
    response = raw(server, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert response["error"]["code"] == -32002


def test_tools_list_before_initialized_notification_is_rejected(server):
    raw(server, initialize_msg())
    response = raw(server, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert response["error"]["code"] == -32002


def test_ping_works_before_initialize(server):
    response = raw(server, {"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert response["result"] == {}


def test_notification_returns_no_response(server):
    assert raw(server, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert raw(server, {"jsonrpc": "2.0", "method": "notifications/unknown"}) is None


# -- tools/list ---------------------------------------------------------------

def test_tools_list_shape(client):
    tools = client.list_tools()
    by_name = {t["name"]: t for t in tools}
    assert set(by_name) == {"add", "greet", "boom", "pick", "expected_failure"}
    add = by_name["add"]
    assert add["description"] == "Add two numbers."
    schema = add["inputSchema"]
    assert schema["type"] == "object"
    assert schema["properties"]["a"] == {"type": "number"}
    assert set(schema["required"]) == {"a", "b"}


def test_derived_schema_marks_defaulted_params_optional(client):
    greet = {t["name"]: t for t in client.list_tools()}["greet"]
    assert greet["inputSchema"]["required"] == ["name"]


# -- tools/call ---------------------------------------------------------------

def test_call_tool_happy_path(client):
    result = client.call_tool("add", {"a": 2, "b": 3})
    assert result["isError"] is False
    assert result["structuredContent"] == {"result": 5}
    assert json.loads(tool_text(result)) == {"result": 5}


def test_call_tool_string_result(client):
    result = client.call_tool("greet", {"name": "Usman"})
    assert tool_text(result) == "Hello, Usman!"


def test_call_unknown_tool_is_invalid_params(client):
    with pytest.raises(MCPError) as excinfo:
        client.call_tool("nope", {})
    assert excinfo.value.code == -32602
    assert "Unknown tool" in excinfo.value.message


def test_call_missing_required_argument(client):
    with pytest.raises(MCPError) as excinfo:
        client.call_tool("add", {"a": 1})
    assert excinfo.value.code == -32602
    assert any("arguments.b" in e for e in excinfo.value.data)


def test_call_wrong_argument_type(client):
    with pytest.raises(MCPError) as excinfo:
        client.call_tool("add", {"a": "one", "b": 2})
    assert excinfo.value.code == -32602
    assert any("expected number" in e for e in excinfo.value.data)


def test_call_unexpected_argument_rejected(client):
    with pytest.raises(MCPError) as excinfo:
        client.call_tool("add", {"a": 1, "b": 2, "c": 3})
    assert excinfo.value.code == -32602
    assert any("unexpected argument" in e for e in excinfo.value.data)


def test_call_enum_violation_rejected(client):
    with pytest.raises(MCPError) as excinfo:
        client.call_tool("pick", {"color": "blue"})
    assert excinfo.value.code == -32602
    assert client.call_tool("pick", {"color": "red"})["isError"] is False


def test_tool_exception_becomes_is_error_not_crash(client):
    result = client.call_tool("boom")
    assert result["isError"] is True
    assert "RuntimeError" in tool_text(result)
    # Server is still alive afterwards.
    assert client.call_tool("add", {"a": 1, "b": 1})["structuredContent"] == {"result": 2}


def test_tool_error_becomes_is_error(client):
    result = client.call_tool("expected_failure")
    assert result["isError"] is True
    assert tool_text(result) == "that input makes no sense"


# -- protocol errors ------------------------------------------------------------

def test_unknown_method_is_method_not_found(client, server):
    response = raw(server, {"jsonrpc": "2.0", "id": 9, "method": "resources/list"})
    assert response["error"]["code"] == -32601


def test_malformed_json_line_returns_parse_error_and_server_survives(server):
    bad = server.handle_line("{not json")
    assert json.loads(bad)["error"]["code"] == -32700
    assert json.loads(bad)["id"] is None
    good = server.handle_line(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}))
    assert json.loads(good)["result"] == {}


def test_batch_request_rejected(server):
    response = raw(server, [{"jsonrpc": "2.0", "id": 1, "method": "ping"}])
    assert response["error"]["code"] == -32600


def test_invalid_request_shape(server):
    assert raw(server, {"id": 1, "method": "ping"})["error"]["code"] == -32600
    assert raw(server, "hello")["error"]["code"] == -32600


def test_duplicate_tool_registration_raises():
    server = MCPServer("dup")

    @server.tool()
    def thing() -> str:
        return "x"

    with pytest.raises(ValueError):
        @server.tool(name="thing")
        def other() -> str:
            return "y"


def test_client_records_negotiated_version(server):
    client = InMemoryClient(server)
    result = client.initialize(protocol_version="2024-11-05")
    assert result["protocolVersion"] == "2024-11-05"
    assert client.negotiated_protocol_version == "2024-11-05"
    assert client.server_info["name"] == "test-server"
