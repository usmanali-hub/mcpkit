# mcpkit

A small, stdlib-only Model Context Protocol (MCP) toolkit in Python: a JSON-RPC 2.0 server over stdio, a matching client, and two working example servers (notes with file persistence, safe calculator) — with tests and measured latency.

## What is in here

- `mcpkit/server.py` — MCP server. Newline-delimited JSON-RPC 2.0 on stdio, plus an in-memory path for tests. Tool registration via decorator, with input schemas either written explicitly or derived from type annotations. Arguments are validated before the handler runs (required fields, types, enums, string/number bounds, array item types, unexpected arguments).
- `mcpkit/client.py` — minimal clients: `StdioClient` (spawns a server subprocess) and `InMemoryClient` (same interface, JSON round trip in-process).
- `examples/notes_server.py` — notes CRUD persisted as one JSON file per note in a workspace directory. Note ids are server-generated, strictly validated, and every resolved path is checked to stay inside the workspace, so `../secret` cannot reach a file outside it.
- `examples/calc_server.py` — arithmetic via an AST whitelist walker (no `eval`/`exec` anywhere) and unit conversion for length, mass, time, volume, and temperature.
- `demo.py` — drives both example servers through the stdio client and prints the transcript.
- `bench.py` — measures `tools/call` round-trip latency three ways (direct function call baseline, in-memory JSON-RPC, subprocess stdio) and writes `bench_results.json`.
- `tests/` — 91 pytest tests covering the protocol lifecycle, error codes, validation, both example servers, path confinement, unsafe-expression rejection, and a real subprocess end-to-end path.

## Protocol coverage

Target revision: MCP 2025-03-26; 2024-11-05 clients are also accepted during version negotiation.

| Method | Status |
|---|---|
| `initialize` | Supported — validates params, negotiates protocol version (echoes a supported client version, otherwise returns the latest supported) |
| `notifications/initialized` | Supported — completes the lifecycle; `tools/*` before it returns `-32002` |
| `ping` | Supported (also before initialize) |
| `tools/list` | Supported — name, description, inputSchema; single page (tool sets here are small and static) |
| `tools/call` | Supported — text content blocks, `structuredContent` for dict results, `isError` for tool-level failures |
| `resources/*`, `prompts/*`, sampling, roots | Not implemented — return `-32601` Method not found |
| Transports | stdio and in-memory only. No SSE or Streamable HTTP transport |

Error mapping, per JSON-RPC 2.0 and MCP conventions:

- Malformed JSON line → `-32700` Parse error, server keeps running
- Batch (array) requests and malformed request objects → `-32600`
- Unknown method → `-32601`
- Unknown tool, missing/wrong-typed/unexpected arguments, bad `initialize` params → `-32602` with per-field details in `data`
- Tool handler raising `ToolError` or any other exception → tool result with `isError: true`, never a crash

## Results

Tests: **91 passed** (`python -m pytest tests`, ~1 s, Python 3.12.3). Coverage includes the handshake and lifecycle gating, every error code above, each tool's happy path, notes persistence across server restarts, nine invalid or escaping note-id attempts against the notes workspace (`../secret`, absolute paths, embedded separators, …), and fourteen unsafe calculator expressions (`__import__`, attribute access, subscripts, comprehensions, lambdas, …) all rejected.

Benchmark (`python bench.py --n 3000`, 2026-12-20, Python 3.12.3, Linux x86_64; full data in `bench_results.json`):

| Path | Mean ms | p50 ms | p95 ms | Calls/sec |
|---|---|---|---|---|
| Direct function call (baseline) | 0.0002 | 0.0002 | 0.0002 | 2,664,088 |
| In-memory JSON-RPC (`tools/call`) | 0.0404 | 0.0258 | 0.0389 | 24,652 |
| Subprocess stdio (`tools/call`, calc server) | 0.1401 | 0.0488 | 0.1748 | 7,126 |

Reading the numbers honestly: the direct baseline is a trivial `a + b` function, so it mostly shows how cheap a plain Python call is. The in-memory path adds JSON serialization, dispatch, and argument validation (~0.04 ms). The stdio path adds pipe IPC plus a real AST evaluation of `123 + 456` in the calc server. Run-to-run variance on this machine is real: across three runs the stdio mean ranged from 0.056 ms to 0.140 ms. Either way, protocol overhead is far below the latency of any model call that would drive these tools — which is the point: MCP plumbing is not the bottleneck.

## Failure modes and limits

- **stdio only.** No SSE/HTTP transport, so this serves local hosts (desktop apps, local agents), not remote multi-client deployments.
- **Tools only.** No resources, prompts, sampling, roots, or progress/cancellation handling beyond ignoring `notifications/cancelled`.
- **Synchronous, sequential.** The server handles one message at a time; the client keeps one request in flight. A slow tool blocks later requests. There is no request timeout in the client — a hung server hangs the client.
- **Validation is a JSON Schema subset.** Required fields, types, enums, `minLength`/`maxLength`/`pattern`, `minimum`/`maximum`, array item types, and nested objects. No `$ref`, `oneOf`, or format checks.
- **Calculator limits.** Expressions capped at 200 characters, exponents at 1000, finite results only; no variables, no user-defined functions.
- **Notes store is single-process.** One JSON file per note, no locking; two servers writing the same workspace concurrently can race. Corrupt note files are skipped on read rather than failing every call.
- **stdout is the protocol channel.** Server code must never print to stdout; diagnostics go to stderr behind `MCPKIT_DEBUG=1`. A tool handler that prints will corrupt the stream.

## Design decisions

- **Stdlib only.** No dependencies at runtime; the whole toolkit is `json`, `subprocess`, `ast`, and friends. pytest is the only dev dependency.
- **Errors split by layer.** Protocol problems (bad params, unknown tool) are JSON-RPC errors; tool problems (note not found, division by zero) are `isError` results. That matches how MCP hosts surface failures to a model: the model sees tool errors and can react, while protocol errors are for the host.
- **Lifecycle enforced.** `tools/*` before the `initialize` + `notifications/initialized` handshake returns `-32002`, instead of silently working. `ping` is exempt, as in the spec's liveness role.
- **Schemas derived or explicit.** `@server.tool()` derives an object schema from annotations (defaults become optional); pass `input_schema=` when you need enums or bounds. Derived schemas set `additionalProperties: false` so typo'd argument names fail loudly instead of being ignored.
- **Path confinement in two layers.** The notes store rejects ids outside `^[a-z0-9][a-z0-9-]{0,63}$` and then verifies the resolved path's parent is the workspace directory. Either layer alone would stop `../` escapes; both together survive a future change to id generation.
- **AST whitelist, not a blacklist.** The calculator enumerates allowed node types and functions; anything unlisted (attributes, subscripts, comprehensions, names) is rejected by construction rather than by pattern-matching dangerous strings.

## How to run

Requires Python 3.10+. No install step needed to run from the repo root; `pip install -e .` also works.

```bash
python demo.py                    # end-to-end transcript against both example servers
python -m pytest tests -q         # 91 tests
python bench.py --n 3000          # latency table + bench_results.json
```

Run an example server directly (it speaks JSON-RPC on stdio, so it will sit waiting for input):

```bash
python examples/notes_server.py --dir ./notes_workspace
python examples/calc_server.py
```

### Point an MCP host at the examples

For a host that takes a JSON server config (Claude Desktop style), add:

```json
{
  "mcpServers": {
    "mcpkit-notes": {
      "command": "python",
      "args": ["/absolute/path/to/mcpkit/examples/notes_server.py", "--dir", "/absolute/path/to/notes_workspace"]
    },
    "mcpkit-calc": {
      "command": "python",
      "args": ["/absolute/path/to/mcpkit/examples/calc_server.py"]
    }
  }
}
```

### Write your own server

```python
from mcpkit import MCPServer

server = MCPServer("my-server", version="0.1.0")

@server.tool()
def add(a: float, b: float) -> dict:
    """Add two numbers."""
    return {"result": a + b}

server.run_stdio()
```

## License

MIT — see `LICENSE`.
