"""A small Model Context Protocol (MCP) server over JSON-RPC 2.0.

Transport: newline-delimited JSON on stdio (one JSON-RPC message per line),
plus an in-memory path used by tests and benchmarks.

Stdout is the protocol channel, so this module never prints to stdout;
optional diagnostics go to stderr when MCPKIT_DEBUG=1.

Protocol coverage (MCP revision 2025-03-26, also accepting 2024-11-05):
  - initialize / notifications/initialized lifecycle
  - ping
  - tools/list, tools/call
Resources, prompts, sampling, and the SSE/HTTP transports are not
implemented; unknown methods return JSON-RPC -32601.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import sys
import typing

LATEST_PROTOCOL_VERSION = "2025-03-26"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

# JSON-RPC 2.0 error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
# Implementation-defined server error (JSON-RPC reserves -32099..-32000)
NOT_INITIALIZED = -32002


class ToolError(Exception):
    """Raise inside a tool handler for an expected, user-facing failure.

    The server converts it into a tool result with ``isError: true``
    instead of a JSON-RPC protocol error.
    """


def _debug(message: str) -> None:
    if os.environ.get("MCPKIT_DEBUG"):
        print(f"[mcpkit] {message}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------
# Argument validation (a small, honest subset of JSON Schema)
# --------------------------------------------------------------------------

_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def _validate_value(schema: dict, value, path: str, errors: list[str]) -> None:
    expected = schema.get("type")
    if expected is not None:
        check = _TYPE_CHECKS.get(expected)
        if check is not None and not check(value):
            errors.append(f"{path}: expected {expected}, got {type(value).__name__}")
            return
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} is not one of {schema['enum']!r}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than maxLength {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: does not match pattern {schema['pattern']!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            _validate_value(schema["items"], item, f"{path}[{i}]", errors)
    if isinstance(value, dict) and schema.get("type") == "object":
        _validate_object(schema, value, path, errors)


def _validate_object(schema: dict, args: dict, path: str, errors: list[str]) -> None:
    properties = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in args:
            errors.append(f"{path}.{name}: required argument missing")
    if schema.get("additionalProperties") is False:
        for name in args:
            if name not in properties:
                errors.append(f"{path}.{name}: unexpected argument")
    for name, value in args.items():
        if name in properties:
            _validate_value(properties[name], value, f"{path}.{name}", errors)


def validate_arguments(schema: dict, args) -> list[str]:
    """Validate tool arguments against an inputSchema. Returns error strings."""
    errors: list[str] = []
    if not isinstance(args, dict):
        return [f"arguments: expected object, got {type(args).__name__}"]
    _validate_object(schema, args, "arguments", errors)
    return errors


# --------------------------------------------------------------------------
# Tool registration
# --------------------------------------------------------------------------

_ANNOTATION_TYPES = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}


def _schema_from_signature(fn) -> dict:
    """Derive a simple object inputSchema from a function's annotations."""
    hints = typing.get_type_hints(fn)
    properties: dict[str, dict] = {}
    required: list[str] = []
    for name, param in inspect.signature(fn).parameters.items():
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        annotation = hints.get(name, str)
        json_type = _ANNOTATION_TYPES.get(annotation, "string")
        properties[name] = {"type": json_type}
        if param.default is inspect.Parameter.empty:
            required.append(name)
    schema: dict = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


class Tool:
    def __init__(self, name: str, description: str, input_schema: dict, handler):
        self.name = name
        self.description = description
        self.input_schema = input_schema
        self.handler = handler

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


# --------------------------------------------------------------------------
# Server
# --------------------------------------------------------------------------


class MCPServer:
    """MCP server speaking JSON-RPC 2.0, one message per line."""

    def __init__(self, name: str, version: str = "0.1.0", instructions: str | None = None):
        self.name = name
        self.version = version
        self.instructions = instructions
        self._tools: dict[str, Tool] = {}
        # Lifecycle: "new" -> initialize -> "awaiting_initialized"
        #            -> notifications/initialized -> "ready"
        self._state = "new"
        self.negotiated_protocol_version: str | None = None
        self.client_info: dict | None = None

    # -- registration ------------------------------------------------------

    def tool(self, name: str | None = None, description: str | None = None,
             input_schema: dict | None = None):
        """Decorator registering a function as an MCP tool.

        Without an explicit input_schema, one is derived from the
        function's type annotations (parameters without defaults are
        required). Without a description, the docstring's first line is used.
        """
        def decorator(fn):
            tool_name = name or fn.__name__
            if tool_name in self._tools:
                raise ValueError(f"duplicate tool name: {tool_name}")
            tool_description = description
            if tool_description is None:
                doc = (fn.__doc__ or "").strip()
                tool_description = doc.splitlines()[0] if doc else tool_name
            schema = input_schema if input_schema is not None else _schema_from_signature(fn)
            self._tools[tool_name] = Tool(tool_name, tool_description, schema, fn)
            return fn
        return decorator

    @property
    def tool_names(self) -> list[str]:
        return list(self._tools)

    def get_tool(self, name: str) -> Tool | None:
        return self._tools.get(name)

    # -- JSON-RPC plumbing -------------------------------------------------

    @staticmethod
    def _result(msg_id, result) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _error(msg_id, code: int, message: str, data=None) -> dict:
        error: dict = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        return {"jsonrpc": "2.0", "id": msg_id, "error": error}

    def handle_line(self, line: str) -> str | None:
        """Handle one raw input line. Returns a response line or None.

        A malformed JSON line yields a -32700 parse error response and
        never kills the server.
        """
        try:
            message = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            return json.dumps(self._error(None, PARSE_ERROR, "Parse error"))
        response = self.handle_message(message)
        return None if response is None else json.dumps(response)

    def handle_message(self, message) -> dict | None:
        """Handle one parsed JSON-RPC message. Returns a response or None."""
        if isinstance(message, list):
            return self._error(None, INVALID_REQUEST,
                               "Batch requests are not supported")
        if not isinstance(message, dict):
            return self._error(None, INVALID_REQUEST, "Invalid Request")
        msg_id = message.get("id")
        method = message.get("method")
        if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
            return self._error(msg_id, INVALID_REQUEST, "Invalid Request")
        params = message.get("params", {})
        if params is None:
            params = {}
        if "id" not in message:
            self._handle_notification(method, params)
            return None
        return self._handle_request(msg_id, method, params)

    def _handle_notification(self, method: str, params) -> None:
        if method == "notifications/initialized":
            if self._state == "awaiting_initialized":
                self._state = "ready"
                _debug("client initialized; server ready")
        elif method == "notifications/cancelled":
            _debug(f"cancelled: {params!r}")
        else:
            _debug(f"ignoring unknown notification: {method}")

    def _handle_request(self, msg_id, method: str, params) -> dict:
        if method == "initialize":
            return self._on_initialize(msg_id, params)
        if method == "ping":
            return self._result(msg_id, {})
        if self._state != "ready":
            return self._error(
                msg_id, NOT_INITIALIZED,
                "Server not initialized: complete the initialize handshake first")
        if method == "tools/list":
            return self._on_tools_list(msg_id, params)
        if method == "tools/call":
            return self._on_tools_call(msg_id, params)
        return self._error(msg_id, METHOD_NOT_FOUND, f"Method not found: {method}")

    # -- methods -----------------------------------------------------------

    def _on_initialize(self, msg_id, params) -> dict:
        if not isinstance(params, dict):
            return self._error(msg_id, INVALID_PARAMS, "initialize params must be an object")
        problems: list[str] = []
        requested = params.get("protocolVersion")
        if not isinstance(requested, str):
            problems.append("protocolVersion: required string")
        if not isinstance(params.get("capabilities"), dict):
            problems.append("capabilities: required object")
        client_info = params.get("clientInfo")
        if not isinstance(client_info, dict) or not isinstance(client_info.get("name"), str) \
                or not isinstance(client_info.get("version"), str):
            problems.append("clientInfo: required object with name and version strings")
        if problems:
            return self._error(msg_id, INVALID_PARAMS,
                               "Invalid initialize params", data=problems)
        if requested in SUPPORTED_PROTOCOL_VERSIONS:
            negotiated = requested
        else:
            negotiated = LATEST_PROTOCOL_VERSION
        self.negotiated_protocol_version = negotiated
        self.client_info = client_info
        self._state = "awaiting_initialized"
        result: dict = {
            "protocolVersion": negotiated,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": self.name, "version": self.version},
        }
        if self.instructions:
            result["instructions"] = self.instructions
        return self._result(msg_id, result)

    def _on_tools_list(self, msg_id, params) -> dict:
        if not isinstance(params, dict):
            return self._error(msg_id, INVALID_PARAMS, "tools/list params must be an object")
        cursor = params.get("cursor")
        if cursor is not None and not isinstance(cursor, str):
            return self._error(msg_id, INVALID_PARAMS, "cursor must be a string")
        # The tool set is small and static, so everything fits on one page.
        return self._result(msg_id, {"tools": [t.to_dict() for t in self._tools.values()]})

    def _on_tools_call(self, msg_id, params) -> dict:
        if not isinstance(params, dict):
            return self._error(msg_id, INVALID_PARAMS, "tools/call params must be an object")
        name = params.get("name")
        if not isinstance(name, str):
            return self._error(msg_id, INVALID_PARAMS, "name: required string")
        tool = self._tools.get(name)
        if tool is None:
            return self._error(msg_id, INVALID_PARAMS, f"Unknown tool: {name}")
        arguments = params.get("arguments", {})
        errors = validate_arguments(tool.input_schema, arguments)
        if errors:
            return self._error(msg_id, INVALID_PARAMS,
                               f"Invalid arguments for tool {name}", data=errors)
        try:
            output = tool.handler(**arguments)
        except ToolError as exc:
            return self._result(msg_id, self._tool_result(str(exc), is_error=True))
        except Exception as exc:  # tool bugs must not crash the server
            _debug(f"tool {name} raised {type(exc).__name__}: {exc}")
            return self._result(msg_id, self._tool_result(
                f"{type(exc).__name__}: {exc}", is_error=True))
        return self._result(msg_id, self._normalize_output(output))

    @staticmethod
    def _tool_result(text: str, is_error: bool) -> dict:
        return {"content": [{"type": "text", "text": text}], "isError": is_error}

    @classmethod
    def _normalize_output(cls, output) -> dict:
        if output is None:
            return cls._tool_result("", is_error=False)
        if isinstance(output, str):
            return cls._tool_result(output, is_error=False)
        if isinstance(output, list) and output and all(
                isinstance(b, dict) and "type" in b for b in output):
            return {"content": output, "isError": False}
        text = json.dumps(output, indent=2, default=str)
        result = cls._tool_result(text, is_error=False)
        if isinstance(output, dict):
            result["structuredContent"] = output
        return result

    # -- transports ----------------------------------------------------------

    def run_stdio(self, stdin=None, stdout=None) -> None:
        """Serve newline-delimited JSON-RPC on stdio until EOF."""
        stdin = stdin if stdin is not None else sys.stdin
        stdout = stdout if stdout is not None else sys.stdout
        _debug(f"{self.name} {self.version} serving on stdio")
        for line in stdin:
            if not line.strip():
                continue
            response = self.handle_line(line)
            if response is not None:
                stdout.write(response + "\n")
                stdout.flush()
