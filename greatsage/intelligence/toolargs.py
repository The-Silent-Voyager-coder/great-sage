"""Schema-aware repair of small-model tool arguments.

Local models (Ollama) and some hosted OpenAI-compatible endpoints emit tool
arguments with predictable malformations: the schema itself, a
`parameters`/`properties` wrapper, or `"true"`/`"1024"` strings for declared
boolean/integer fields. These helpers reshape only the payload; the tool layer
still validates it and applies the full security policy, so normalization can
never grant an action.
"""

from __future__ import annotations

import json
import re
from typing import Any

_INTEGER_LITERAL = re.compile(r"[+-]?\d+")
_NUMBER_LITERAL = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")

_SCHEMA_KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "description",
        "title",
        "default",
        "enum",
        "items",
        "oneOf",
        "anyOf",
        "allOf",
    }
)


def schema_accepts(arguments: dict[str, Any], schema: dict[str, Any] | None) -> bool:
    """Cheap check that arguments look like an instance, not the schema itself."""
    if not isinstance(schema, dict):
        return bool(arguments)
    properties = schema.get("properties")
    required = schema.get("required")
    if isinstance(required, list):
        names = [name for name in required if isinstance(name, str)]
        if names:
            return all(name in arguments for name in names)
    if isinstance(properties, dict):
        return any(name in arguments for name in properties)
    return bool(arguments)


def coerce_boolean_strings(
    arguments: dict[str, Any], schema: dict[str, Any] | None
) -> dict[str, Any]:
    """Repair the common `"true"`/`"false"` model output for boolean fields.

    Only values whose schema explicitly declares `type: boolean` are touched;
    every other string stays untouched. Argument validation still runs.
    """
    if not isinstance(schema, dict):
        return arguments
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return arguments
    result = dict(arguments)
    for name, spec in properties.items():
        if name not in result or not isinstance(spec, dict):
            continue
        if spec.get("type") != "boolean" or not isinstance(result[name], str):
            continue
        value = result[name].strip().lower()
        if value == "true":
            result[name] = True
        elif value == "false":
            result[name] = False
    return result


def coerce_numeric_strings(
    arguments: dict[str, Any], schema: dict[str, Any] | None
) -> dict[str, Any]:
    """Repair the common `"1000"`/`"1.5"` model output for numeric fields.

    Only values whose schema explicitly declares `type: integer`/`number` are
    touched, and only plain numeric literals are converted. Bounds, enums, and
    every other rule stay with the tool layer.
    """
    if not isinstance(schema, dict):
        return arguments
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return arguments
    result = dict(arguments)
    for name, spec in properties.items():
        if name not in result or not isinstance(spec, dict):
            continue
        value = result[name]
        if not isinstance(value, str):
            continue
        text = value.strip()
        if spec.get("type") == "integer" and _INTEGER_LITERAL.fullmatch(text):
            result[name] = int(text)
        elif spec.get("type") == "number" and _NUMBER_LITERAL.fullmatch(text):
            result[name] = float(text)
    return result


def normalise_tool_arguments(
    arguments: Any, schema: dict[str, Any] | None
) -> dict[str, Any]:
    """Turn common model argument malformations into a flat instance object.

    Accepts JSON text (the OpenAI/Ollama wire format), unwraps
    `parameters`/`properties`/`arguments` wrappers and schema-shaped payloads,
    then repairs boolean and numeric strings.
    """
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return {}
    if not isinstance(arguments, dict):
        return {}

    # Explicit function-call wrapper: {type, function, parameters: {...}}.
    parameters = arguments.get("parameters")
    if (
        isinstance(parameters, dict)
        and "function" in arguments
        and isinstance(arguments.get("function"), str)
    ):
        arguments = parameters

    # Schema-shaped payload: {type: "object", properties: {...}, required: [...]}.
    if not schema_accepts(arguments, schema):
        properties = schema.get("properties") if isinstance(schema, dict) else None
        for key in ("parameters", "properties", "arguments"):
            candidate = arguments.get(key)
            if not isinstance(candidate, dict) or not schema_accepts(candidate, schema):
                continue
            merged = dict(candidate)
            if isinstance(properties, dict):
                for name, value in arguments.items():
                    if (
                        name in properties
                        and name not in merged
                        and name not in _SCHEMA_KEYWORDS
                    ):
                        merged[name] = value
            arguments = merged
            break

    return coerce_numeric_strings(coerce_boolean_strings(arguments, schema), schema)


__all__ = [
    "coerce_boolean_strings",
    "coerce_numeric_strings",
    "normalise_tool_arguments",
    "schema_accepts",
]
