"""Direct tests for the shared tool-argument repair helpers."""

from __future__ import annotations

from greatsage.intelligence.toolargs import (
    coerce_boolean_strings,
    coerce_numeric_strings,
    normalise_tool_arguments,
    schema_accepts,
)

SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string"},
        "recursive": {"type": "boolean"},
        "start_line": {"type": "integer"},
        "ratio": {"type": "number"},
    },
    "required": ["path"],
}


def test_normalise_parses_json_text() -> None:
    assert normalise_tool_arguments('{"path": "a.txt"}', SCHEMA) == {"path": "a.txt"}


def test_normalise_rejects_broken_json() -> None:
    assert normalise_tool_arguments("{not json", SCHEMA) == {}


def test_normalise_unwraps_parameters_wrapper() -> None:
    wrapped = {
        "type": "function",
        "function": "filesystem.read",
        "parameters": {"path": "a.txt", "start_line": "7"},
    }
    assert normalise_tool_arguments(wrapped, SCHEMA) == {"path": "a.txt", "start_line": 7}


def test_normalise_flattens_schema_shaped_payload() -> None:
    payload = {
        "type": "object",
        "required": ["path"],
        "properties": {"path": "a.txt", "recursive": "true"},
    }
    assert normalise_tool_arguments(payload, SCHEMA) == {"path": "a.txt", "recursive": True}


def test_numeric_coercion_only_touches_declared_fields() -> None:
    arguments = {"path": "12345", "start_line": "3", "ratio": "0.5", "other": "9"}
    assert coerce_numeric_strings(arguments, SCHEMA) == {
        "path": "12345",
        "start_line": 3,
        "ratio": 0.5,
        "other": "9",
    }


def test_boolean_coercion_ignores_non_boolean_fields() -> None:
    arguments = {"path": "true", "recursive": "FALSE"}
    assert coerce_boolean_strings(arguments, SCHEMA) == {
        "path": "true",
        "recursive": False,
    }


def test_schema_accepts_requires_required_keys() -> None:
    assert schema_accepts({"path": "a"}, SCHEMA) is True
    assert schema_accepts({"recursive": True}, SCHEMA) is False
    assert schema_accepts({"anything": 1}, None) is True
