"""Calc example server: safe evaluation and unit conversion."""

import math

import pytest

from calc_server import convert_units, safe_eval
from mcpkit import InMemoryClient, ToolError, tool_text
from calc_server import build_server


@pytest.fixture()
def calc_client():
    client = InMemoryClient(build_server())
    client.initialize(client_name="pytest")
    return client


# -- arithmetic ---------------------------------------------------------------

@pytest.mark.parametrize("expression,expected", [
    ("2 + 3 * 4", 14),
    ("(2 + 3) * 4", 20),
    ("2 ** 10", 1024),
    ("7 // 2", 3),
    ("7 % 3", 1),
    ("-5 + 3", -2),
    ("10 / 4", 2.5),
    ("sqrt(16)", 4.0),
    ("min(3, 1, 2)", 1),
    ("max(3, 1, 2)", 3),
    ("abs(-7)", 7),
    ("round(2.567, 2)", 2.57),
    ("floor(2.9)", 2),
    ("log10(1000)", 3.0),
])
def test_safe_eval_arithmetic(expression, expected):
    assert safe_eval(expression) == expected


def test_safe_eval_constants():
    assert safe_eval("pi") == math.pi
    assert safe_eval("2 * pi") == 2 * math.pi
    assert safe_eval("e") == math.e


@pytest.mark.parametrize("expression", [
    "__import__('os')",
    "__import__('os').system('echo hi')",
    "open('/etc/passwd')",
    "().__class__",
    "[1, 2][0]",
    "{'a': 1}",
    "'a string'",
    "x + 1",
    "eval('1')",
    "1 if True else 2",
    "[i for i in range(3)]",
    "lambda: 1",
    "True",
    "sqrt(x=4)",
])
def test_safe_eval_rejects_unsafe_expressions(expression):
    with pytest.raises(ToolError):
        safe_eval(expression)


def test_safe_eval_guards():
    with pytest.raises(ToolError):
        safe_eval("1 / 0")
    with pytest.raises(ToolError):
        safe_eval("10 ** 100000")
    with pytest.raises(ToolError):
        safe_eval("9" * 201)
    with pytest.raises(ToolError):
        safe_eval("1 +")
    with pytest.raises(ToolError):
        safe_eval("sqrt(-1)")


def test_calculate_tool_end_to_end(calc_client):
    result = calc_client.call_tool("calculate", {"expression": "2 + 3 * 4"})
    assert result["structuredContent"] == {"expression": "2 + 3 * 4", "result": 14}


def test_calculate_rejection_is_tool_error(calc_client):
    result = calc_client.call_tool("calculate", {"expression": "__import__('os')"})
    assert result["isError"] is True
    assert "only these functions" in tool_text(result) or "unknown name" in tool_text(result)


# -- conversion -----------------------------------------------------------------

@pytest.mark.parametrize("value,src,dst,expected", [
    (1, "mi", "km", 1.609344),
    (100, "cm", "m", 1.0),
    (1, "ft", "in", 12.0),
    (1, "lb", "kg", 0.45359237),
    (2, "h", "min", 120.0),
    (1, "gal", "l", 3.785411784),
    (100, "C", "F", 212.0),
    (32, "F", "C", 0.0),
    (0, "C", "K", 273.15),
    (5, "kilometers", "meters", 5000.0),
    (3, "feet", "yards", 1.0),
])
def test_convert_units(value, src, dst, expected):
    assert convert_units(value, src, dst)["result"] == pytest.approx(expected)


def test_convert_cross_dimension_rejected():
    with pytest.raises(ToolError):
        convert_units(1, "kg", "km")


def test_convert_unknown_unit_rejected():
    with pytest.raises(ToolError):
        convert_units(1, "furlong", "m")
    with pytest.raises(ToolError):
        convert_units(1, "m", "parsec")


def test_convert_tool_end_to_end(calc_client):
    result = calc_client.call_tool(
        "convert", {"value": 26.2, "from_unit": "mi", "to_unit": "km"})
    assert result["structuredContent"]["result"] == pytest.approx(42.1648128)
    assert result["structuredContent"]["dimension"] == "length"
