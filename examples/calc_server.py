#!/usr/bin/env python3
"""Example MCP server: safe arithmetic and unit conversion.

The calculator walks a parsed AST with a strict whitelist (numbers,
+ - * / // % **, parentheses, a few math functions, pi/e/tau). It never
calls eval/exec, so expressions like __import__('os') or ().__class__
are rejected before anything runs.

Run:
    python examples/calc_server.py

Tools: calculate, convert
"""

from __future__ import annotations

import ast
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mcpkit import MCPServer, ToolError  # noqa: E402

# --------------------------------------------------------------------------
# Safe arithmetic
# --------------------------------------------------------------------------

_MAX_EXPR_LEN = 200
_MAX_EXPONENT = 1000

_FUNCTIONS = {
    "sqrt": math.sqrt,
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "floor": math.floor,
    "ceil": math.ceil,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
}

_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}

_BIN_OPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a ** b,
}


def _eval_node(node: ast.AST):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ToolError(f"unsupported literal: {node.value!r}")
        return node.value
    if isinstance(node, ast.Name):
        if node.id in _CONSTANTS:
            return _CONSTANTS[node.id]
        raise ToolError(f"unknown name: {node.id!r} (allowed: {', '.join(sorted(_CONSTANTS))})")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _eval_node(node.operand)
        return +value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, ast.BinOp):
        op = _BIN_OPS.get(type(node.op))
        if op is None:
            raise ToolError(f"unsupported operator: {type(node.op).__name__}")
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > _MAX_EXPONENT:
            raise ToolError(f"exponent too large (max {_MAX_EXPONENT})")
        try:
            return op(left, right)
        except ZeroDivisionError:
            raise ToolError("division by zero") from None
        except OverflowError:
            raise ToolError("result overflowed") from None
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCTIONS:
            raise ToolError("only these functions are allowed: "
                            + ", ".join(sorted(_FUNCTIONS)))
        if node.keywords:
            raise ToolError("keyword arguments are not allowed")
        args = [_eval_node(arg) for arg in node.args]
        try:
            return _FUNCTIONS[node.func.id](*args)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ToolError(f"{node.func.id}(): {exc}") from None
    raise ToolError(f"unsupported expression element: {type(node).__name__}")


def safe_eval(expression: str):
    """Evaluate an arithmetic expression without eval/exec."""
    if len(expression) > _MAX_EXPR_LEN:
        raise ToolError(f"expression too long (max {_MAX_EXPR_LEN} characters)")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ToolError(f"syntax error: {exc.msg}") from None
    result = _eval_node(tree)
    if isinstance(result, float) and not math.isfinite(result):
        raise ToolError("result is not finite")
    return result


# --------------------------------------------------------------------------
# Unit conversion
# --------------------------------------------------------------------------

# dimension -> {unit: factor to the dimension's base unit}
_LINEAR_UNITS = {
    "length": {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0,
               "in": 0.0254, "ft": 0.3048, "yd": 0.9144, "mi": 1609.344},
    "mass": {"g": 0.001, "kg": 1.0, "t": 1000.0,
             "lb": 0.45359237, "oz": 0.028349523125},
    "time": {"s": 1.0, "min": 60.0, "h": 3600.0, "day": 86400.0},
    "volume": {"ml": 0.001, "l": 1.0, "gal": 3.785411784},
}

_ALIASES = {
    "meter": "m", "meters": "m", "metre": "m", "metres": "m",
    "kilometer": "km", "kilometers": "km", "centimeter": "cm",
    "centimeters": "cm", "millimeter": "mm", "millimeters": "mm",
    "inch": "in", "inches": "in", "foot": "ft", "feet": "ft",
    "yard": "yd", "yards": "yd", "mile": "mi", "miles": "mi",
    "gram": "g", "grams": "g", "kilogram": "kg", "kilograms": "kg",
    "tonne": "t", "tonnes": "t", "pound": "lb", "pounds": "lb",
    "lbs": "lb", "ounce": "oz", "ounces": "oz",
    "second": "s", "seconds": "s", "sec": "s", "minute": "min",
    "minutes": "min", "hour": "h", "hours": "h", "hr": "h", "hrs": "h",
    "days": "day", "milliliter": "ml", "milliliters": "ml",
    "liter": "l", "liters": "l", "litre": "l", "litres": "l",
    "gallon": "gal", "gallons": "gal",
    "celsius": "c", "fahrenheit": "f", "kelvin": "k",
}


def _normalize_unit(unit: str) -> str:
    key = unit.strip().lower().replace("°", "")
    return _ALIASES.get(key, key)


def _dimension_of(unit: str) -> str | None:
    if unit in ("c", "f", "k"):
        return "temperature"
    for dimension, table in _LINEAR_UNITS.items():
        if unit in table:
            return dimension
    return None


def _convert_temperature(value: float, from_unit: str, to_unit: str) -> float:
    celsius = {"c": value, "f": (value - 32) * 5 / 9, "k": value - 273.15}[from_unit]
    return {"c": celsius, "f": celsius * 9 / 5 + 32, "k": celsius + 273.15}[to_unit]


def convert_units(value: float, from_unit: str, to_unit: str) -> dict:
    src = _normalize_unit(from_unit)
    dst = _normalize_unit(to_unit)
    src_dim = _dimension_of(src)
    dst_dim = _dimension_of(dst)
    if src_dim is None:
        raise ToolError(f"unknown unit: {from_unit!r}")
    if dst_dim is None:
        raise ToolError(f"unknown unit: {to_unit!r}")
    if src_dim != dst_dim:
        raise ToolError(f"cannot convert {src_dim} ({src}) to {dst_dim} ({dst})")
    if src_dim == "temperature":
        result = _convert_temperature(float(value), src, dst)
    else:
        table = _LINEAR_UNITS[src_dim]
        result = float(value) * table[src] / table[dst]
    return {"value": value, "from_unit": src, "to_unit": dst,
            "result": result, "dimension": src_dim}


# --------------------------------------------------------------------------
# Server
# --------------------------------------------------------------------------


def build_server() -> MCPServer:
    server = MCPServer("mcpkit-calc", version="0.1.0",
                       instructions="Safe arithmetic and unit conversion. No variables, no eval.")

    @server.tool(
        description="Evaluate an arithmetic expression safely (no eval). Supports + - * / // % **, parentheses, sqrt/abs/min/max/round/floor/ceil/log/log10/exp, and constants pi, e, tau.",
        input_schema={
            "type": "object",
            "properties": {"expression": {"type": "string", "minLength": 1,
                                           "maxLength": _MAX_EXPR_LEN}},
            "required": ["expression"],
            "additionalProperties": False,
        },
    )
    def calculate(expression: str) -> dict:
        return {"expression": expression, "result": safe_eval(expression)}

    @server.tool(
        description="Convert between units of length, mass, time, volume, or temperature (e.g. mi->km, C->F, lb->kg).",
        input_schema={
            "type": "object",
            "properties": {
                "value": {"type": "number"},
                "from_unit": {"type": "string", "minLength": 1},
                "to_unit": {"type": "string", "minLength": 1},
            },
            "required": ["value", "from_unit", "to_unit"],
            "additionalProperties": False,
        },
    )
    def convert(value: float, from_unit: str, to_unit: str) -> dict:
        return convert_units(value, from_unit, to_unit)

    return server


def main() -> None:
    build_server().run_stdio()


if __name__ == "__main__":
    main()
