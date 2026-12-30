"""Deterministic draft skill proposals from recorded agent-run traces.

Reads only advisory ``save_skill`` suggestions produced by
``greatsage.agent.traces`` (metadata-only: ordered tool ids and run counts).
History never stores tool arguments, so a draft declares one typed parameter
per required tool argument and leaves the values to the operator at
evaluation time. Nothing here saves a skill or executes a tool.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import Any

from greatsage.exceptions import SkillValidationError
from greatsage.skills.models import ParameterType, Skill
from greatsage.tools.models import ToolRisk
from greatsage.tools.registry import ToolRegistry

_RISK_ORDER = {
    ToolRisk.SAFE: 0,
    ToolRisk.LOW: 1,
    ToolRisk.MEDIUM: 2,
    ToolRisk.HIGH: 3,
    ToolRisk.CRITICAL: 4,
}
_TYPE_MAP = {
    "string": ParameterType.STRING,
    "integer": ParameterType.INTEGER,
    "number": ParameterType.NUMBER,
    "boolean": ParameterType.BOOLEAN,
}
_SANITIZE = re.compile(r"[^a-z0-9_]+")
_MAX_PARAM_NAME = 32
_MAX_SKILL_NAME = 80
_MAX_DESCRIPTION = 1000


def _parameter_name(sequence: int, prop: str) -> str:
    cleaned = _SANITIZE.sub("_", str(prop).strip().lower()).strip("_") or "arg"
    prefix = f"s{sequence}_"
    return prefix + cleaned[: _MAX_PARAM_NAME - len(prefix)]


def _single_line(text: str) -> str:
    return " ".join(str(text).split())


def draft_from_sequence(
    sequence: Sequence[str],
    support: int,
    registry: ToolRegistry,
) -> tuple[dict[str, Any] | None, str | None]:
    """Render one draft skill definition or return a skip reason."""
    if len(sequence) < 2:
        return None, "sequence must contain at least 2 steps"
    parameters: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    highest = ToolRisk.SAFE
    for index, tool_id in enumerate(sequence, start=1):
        try:
            tool = registry.get(tool_id)
        except Exception:
            return None, f"unknown tool: {tool_id}"
        if tool.risk_level is ToolRisk.CRITICAL:
            return None, f"critical tool refused: {tool_id}"
        if _RISK_ORDER[tool.risk_level] > _RISK_ORDER[highest]:
            highest = tool.risk_level
        schema = tool.input_schema if isinstance(tool.input_schema, Mapping) else {}
        required = schema.get("required", ())
        properties = schema.get("properties", {})
        if not isinstance(required, (list, tuple)) or not isinstance(properties, Mapping):
            return None, f"tool {tool_id} has an unreadable input schema"
        arguments: dict[str, Any] = {}
        for prop in required:
            if not isinstance(prop, str) or not prop:
                return None, f"tool {tool_id} has an invalid required argument name"
            spec = properties.get(prop, {})
            if not isinstance(spec, Mapping):
                return None, f"tool {tool_id} argument {prop} has an unreadable schema"
            raw_type = str(spec.get("type", "string")).strip().lower()
            param_type = _TYPE_MAP.get(raw_type)
            if param_type is None:
                return None, (
                    f"tool {tool_id} argument {prop} has type {raw_type!r}, "
                    "which typed skill parameters cannot represent"
                )
            name = _parameter_name(index, prop)
            arguments[prop] = "{{" + name + "}}"
            parameters.append(
                {
                    "name": name,
                    "type": param_type.value,
                    "required": True,
                    "default": None,
                    "description": (
                        f"Required argument {prop!r} for step {index} ({tool_id}); "
                        "supply the real value when evaluating."
                    ),
                    "choices": [],
                }
            )
        steps.append(
            {
                "sequence": index,
                "description": _single_line(f"Invoke {tool_id}")[:300],
                "tool_id": tool_id,
                "arguments": arguments,
                "acceptance_criteria": "",
                "rollback_hint": None,
            }
        )
    joined = " -> ".join(sequence)
    digest = hashlib.sha256("\x1f".join(sequence).encode("utf-8")).hexdigest()[:16]
    definition: dict[str, Any] = {
        "id": f"skill_{digest}",
        "name": _single_line(f"Draft: {joined}")[:_MAX_SKILL_NAME],
        "description": (
            f"Draft procedure proposed from {support} completed runs sharing the "
            f"tool sequence: {joined}. Fill parameter values at evaluation; "
            "saving and promotion stay manual."
        )[:_MAX_DESCRIPTION],
        "parameters": parameters,
        "steps": steps,
        "max_risk": highest.value,
        "metadata": {
            "draft": True,
            "source": "agent_run_traces",
            "supporting_runs": support,
            "tool_ids": list(sequence),
            "generator": "skills_propose_v1",
        },
    }
    try:
        Skill.from_dict(definition).validate()
    except SkillValidationError as exc:
        return None, f"draft failed validation: {exc}"
    return definition, None


def propose_from_suggestions(
    suggestions: Sequence[Mapping[str, Any]],
    registry: ToolRegistry,
    *,
    max_steps: int = 12,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Turn advisory save_skill hints into validated draft definitions.

    Returns ``(proposals, skipped)``. No skill is saved and no tool runs.
    """
    proposals: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    proposed: set[tuple[str, ...]] = set()
    for item in suggestions:
        if not isinstance(item, Mapping):
            continue
        if item.get("kind") != "skill" or item.get("action") != "save_skill":
            continue
        raw_tools = item.get("tool_ids")
        if not isinstance(raw_tools, (list, tuple)):
            continue
        sequence = tuple(
            tool_id.strip()
            for tool_id in raw_tools
            if isinstance(tool_id, str) and tool_id.strip()
        )
        if sequence in proposed:
            continue
        raw_support = item.get("runs")
        if isinstance(raw_support, bool) or not isinstance(raw_support, int) or raw_support < 2:
            skipped.append(
                {
                    "tool_ids": list(sequence),
                    "reason": "suggestion has fewer than 2 supporting runs",
                }
            )
            continue
        definition, reason = draft_from_sequence(sequence, raw_support, registry)
        if definition is None:
            skipped.append({"tool_ids": list(sequence), "reason": reason or "skipped"})
            continue
        if len(sequence) > max_steps:
            skipped.append(
                {
                    "tool_ids": list(sequence),
                    "reason": f"sequence exceeds configured max_steps ({max_steps})",
                }
            )
            continue
        proposals.append(definition)
        proposed.add(sequence)
    return proposals, skipped
