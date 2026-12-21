"""mcpkit: a small, stdlib-only Model Context Protocol toolkit."""

from .client import InMemoryClient, MCPError, StdioClient, tool_text
from .server import (
    LATEST_PROTOCOL_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    MCPServer,
    ToolError,
    validate_arguments,
)

__version__ = "0.1.0"

__all__ = [
    "MCPServer",
    "ToolError",
    "StdioClient",
    "InMemoryClient",
    "MCPError",
    "tool_text",
    "validate_arguments",
    "LATEST_PROTOCOL_VERSION",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "__version__",
]
