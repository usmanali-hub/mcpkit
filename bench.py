#!/usr/bin/env python3
"""Benchmark tools/call round-trip latency three ways.

  1. direct      - call the Python handler function directly (baseline)
  2. in-memory   - JSON-RPC through InMemoryClient (serialize/parse, no IPC)
  3. stdio       - JSON-RPC to the calc example server subprocess over pipes

Run:  python bench.py [--n 1000]
Writes bench_results.json next to this file and prints a table.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mcpkit import InMemoryClient, MCPServer, StdioClient  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))


def _add(a: float, b: float) -> dict:
    """Add two numbers."""
    return {"result": a + b}


def _build_add_server() -> MCPServer:
    server = MCPServer("bench-add")
    server.tool()(_add)
    return server


def _measure(fn, n: int, warmup: int = 50) -> dict:
    for _ in range(warmup):
        fn()
    samples_ms: list[float] = []
    start = time.perf_counter()
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        samples_ms.append((time.perf_counter() - t0) * 1000.0)
    total_s = time.perf_counter() - start
    ordered = sorted(samples_ms)
    return {
        "calls": n,
        "mean_ms": statistics.mean(samples_ms),
        "p50_ms": ordered[len(ordered) // 2],
        "p95_ms": ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))],
        "calls_per_sec": n / total_s,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="mcpkit latency benchmark")
    parser.add_argument("--n", type=int, default=1000, help="calls per path")
    args = parser.parse_args()
    n = args.n

    server = _build_add_server()
    direct = _measure(lambda: _add(123.0, 456.0), n)

    memory_client = InMemoryClient(server)
    memory_client.initialize(client_name="bench")
    in_memory = _measure(lambda: memory_client.call_tool("_add", {"a": 123.0, "b": 456.0}), n)

    calc_script = os.path.join(ROOT, "examples", "calc_server.py")
    with StdioClient.for_script(calc_script) as stdio_client:
        stdio_client.initialize(client_name="bench")
        stdio = _measure(
            lambda: stdio_client.call_tool("calculate", {"expression": "123 + 456"}), n)

    results = {
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "calls_per_path": n,
        "direct": direct,
        "in_memory": in_memory,
        "stdio_subprocess": stdio,
    }
    out_path = os.path.join(ROOT, "bench_results.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=2)

    print(f"{'path':<18}{'mean ms':>10}{'p50 ms':>10}{'p95 ms':>10}{'calls/sec':>12}")
    for label, stats in (("direct", direct), ("in-memory", in_memory),
                         ("stdio subprocess", stdio)):
        print(f"{label:<18}{stats['mean_ms']:>10.4f}{stats['p50_ms']:>10.4f}"
              f"{stats['p95_ms']:>10.4f}{stats['calls_per_sec']:>12.0f}")
    print(f"\nwrote {out_path}")


if __name__ == "__main__":
    main()
