"""Compiled procedure models: parameterized, ordered tool steps.

A skill is a named procedure saved locally. It declares typed parameters,
ordered steps (tool id + argument templates), and a maximum tool risk. It
contains no execution authority: compiling renders a Plan and running goes
through TaskService.ToolService (the standard security pipeline).
"""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from greatsage.exceptions import SkillValidationError
from greatsage.skills.limits import MAX_SKILL_STEPS_CEILING
from greatsage.tools.models import ToolRisk

_PARAM_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_FULL_PLACEHOLDER = re.compile(r"^\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}$")
_SKILL_ID = re.compile(r"^skill_[A-Za-z0-9_-]{4,64}$")
_MAX_PARAM_STRING = 4096


class ParameterType(StrEnum):
    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"


@dataclass(frozen=True)
class SkillParameter:
    """One declared typed parameter for a skill."""

    name: str
    type: ParameterType = ParameterType.STRING
    required: bool = True
    default: Any = None
    description: str = ""
    choices: tuple[str, ...] = ()

    def validate(self) -> None:
        if not isinstance(self.name, str) or not _PARAM_NAME.match(self.name):
            raise SkillValidationError(
                f"invalid skill parameter name {self.name!r} "
                "(lowercase letters, digits, underscore; start with a letter)"
            )
        if not isinstance(self.type, ParameterType):
            raise SkillValidationError(f"unknown parameter type for {self.name!r}")
        if not isinstance(self.required, bool):
            raise SkillValidationError(f"parameter {self.name!r} required must be boolean")
        if not isinstance(self.description, str) or len(self.description) > 300:
            raise SkillValidationError(
                f"parameter {self.name!r} description must be <= 300 characters"
            )
        if self.required and self.default is not None:
            raise SkillValidationError(
                f"required parameter {self.name!r} must not declare a default"
            )
        if self.choices:
            if self.type is not ParameterType.STRING:
                raise SkillValidationError(
                    f"parameter {self.name!r}: choices are only supported for string"
                )
            if not all(isinstance(c, str) and c for c in self.choices):
                raise SkillValidationError(
                    f"parameter {self.name!r}: choices must be non-empty strings"
                )
            if len(set(self.choices)) != len(self.choices):
                raise SkillValidationError(f"parameter {self.name!r}: duplicate choices")
        if self.default is not None:
            check_parameter_value(self, self.default)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type.value,
            "required": self.required,
            "default": self.default,
            "description": self.description,
            "choices": list(self.choices),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SkillParameter:
        if not isinstance(data, dict):
            raise SkillValidationError("skill parameter must be a mapping")
        raw_type = str(data.get("type", "string")).strip().lower()
        try:
            param_type = ParameterType(raw_type)
        except ValueError as exc:
            raise SkillValidationError(f"unknown parameter type: {raw_type!r}") from exc
        raw_choices = data.get("choices", ())
        if not isinstance(raw_choices, (list, tuple)):
            raise SkillValidationError("parameter choices must be a list")
        return cls(
            name=str(data.get("name", "")),
            type=param_type,
            required=bool(data.get("required", True)),
            default=data.get("default"),
            description=str(data.get("description", "")),
            choices=tuple(str(c) for c in raw_choices),
        )


def check_parameter_value(parameter: SkillParameter, value: Any) -> Any:
    """Validate one value against a parameter declaration; return cleaned value."""
    if parameter.type is ParameterType.STRING:
        if not isinstance(value, str):
            raise SkillValidationError(
                f"parameter {parameter.name!r} must be a string"
            )
        if len(value) > _MAX_PARAM_STRING:
            raise SkillValidationError(
                f"parameter {parameter.name!r} exceeds {_MAX_PARAM_STRING} characters"
            )
        if parameter.choices and value not in parameter.choices:
            raise SkillValidationError(
                f"parameter {parameter.name!r} must be one of {list(parameter.choices)}"
            )
        return value
    if parameter.type is ParameterType.INTEGER:
        if isinstance(value, bool) or not isinstance(value, int):
            raise SkillValidationError(
                f"parameter {parameter.name!r} must be an integer"
            )
        return value
    if parameter.type is ParameterType.NUMBER:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise SkillValidationError(
                f"parameter {parameter.name!r} must be a finite number"
            )
        return float(value)
    if parameter.type is ParameterType.BOOLEAN:
        if not isinstance(value, bool):
            raise SkillValidationError(
                f"parameter {parameter.name!r} must be a boolean"
            )
        return value
    raise SkillValidationError(f"unsupported parameter type for {parameter.name!r}")


def _stringify_parameter(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def iter_placeholders(template: Any) -> set[str]:
    """Return every placeholder name referenced in an argument template."""
    names: set[str] = set()
    if isinstance(template, str):
        for match in _PLACEHOLDER.finditer(template):
            names.add(match.group(1))
    elif isinstance(template, dict):
        for value in template.values():
            names.update(iter_placeholders(value))
    elif isinstance(template, (list, tuple)):
        for item in template:
            names.update(iter_placeholders(item))
    return names


def render_arguments(template: Any, values: dict[str, Any]) -> Any:
    """Render placeholders: exact-match keeps type, embedded uses strings."""
    if isinstance(template, str):
        full = _FULL_PLACEHOLDER.match(template)
        if full is not None:
            name = full.group(1)
            if name not in values:
                raise SkillValidationError(f"parameter {name!r} has no value")
            return values[name]

        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in values:
                raise SkillValidationError(f"parameter {name!r} has no value")
            return _stringify_parameter(values[name])

        return _PLACEHOLDER.sub(replace, template)
    if isinstance(template, dict):
        return {str(key): render_arguments(value, values) for key, value in template.items()}
    if isinstance(template, (list, tuple)):
        return [render_arguments(item, values) for item in template]
    return template


def _ensure_json_safe(value: Any, label: str) -> None:
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise SkillValidationError(f"{label} must be JSON-serializable: {exc}") from exc


@dataclass(frozen=True)
class SkillStep:
    """One ordered step in a compiled procedure."""

    sequence: int
    description: str
    tool_id: str
    arguments: dict[str, Any] = field(default_factory=dict)
    acceptance_criteria: str = ""
    rollback_hint: str | None = None

    def validate(self) -> None:
        if isinstance(self.sequence, bool) or not isinstance(self.sequence, int):
            raise SkillValidationError("skill step sequence must be an integer")
        if self.sequence < 1:
            raise SkillValidationError("skill step sequence must be >= 1")
        if not isinstance(self.description, str) or not self.description.strip():
            raise SkillValidationError("skill step description must not be empty")
        if len(self.description) > 300:
            raise SkillValidationError("skill step description must be <= 300 characters")
        if not isinstance(self.tool_id, str) or not self.tool_id.strip():
            raise SkillValidationError("skill step tool_id must not be empty")
        if not isinstance(self.arguments, dict):
            raise SkillValidationError("skill step arguments must be an object")
        _ensure_json_safe(self.arguments, "skill step arguments")
        if not isinstance(self.acceptance_criteria, str) or len(self.acceptance_criteria) > 500:
            raise SkillValidationError(
                "skill step acceptance_criteria must be <= 500 characters"
            )
        if self.rollback_hint is not None and not isinstance(self.rollback_hint, str):
            raise SkillValidationError("skill step rollback_hint must be a string")

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "description": self.description,
            "tool_id": self.tool_id,
            "arguments": self.arguments,
            "acceptance_criteria": self.acceptance_criteria,
            "rollback_hint": self.rollback_hint,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SkillStep:
        if not isinstance(data, dict):
            raise SkillValidationError("skill step must be a mapping")
        args = data.get("arguments", {})
        if not isinstance(args, dict):
            raise SkillValidationError("skill step arguments must be an object")
        raw_seq = data.get("sequence")
        if raw_seq is None or isinstance(raw_seq, bool):
            raise SkillValidationError("skill step sequence must be an integer")
        try:
            sequence = int(raw_seq)
        except (TypeError, ValueError) as exc:
            raise SkillValidationError("skill step sequence must be an integer") from exc
        hint = data.get("rollback_hint")
        return cls(
            sequence=sequence,
            description=str(data.get("description", "")),
            tool_id=str(data.get("tool_id", "")),
            arguments=dict(args),
            acceptance_criteria=str(data.get("acceptance_criteria", "")),
            rollback_hint=str(hint) if hint is not None else None,
        )


@dataclass(frozen=True)
class Skill:
    """A named compiled procedure with typed parameters and ordered steps."""

    id: str = field(default_factory=lambda: f"skill_{uuid.uuid4().hex}")
    name: str = ""
    description: str = ""
    parameters: tuple[SkillParameter, ...] = ()
    steps: tuple[SkillStep, ...] = ()
    max_risk: ToolRisk = ToolRisk.LOW
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def validate(self) -> None:
        if not isinstance(self.id, str) or not _SKILL_ID.match(self.id):
            raise SkillValidationError(
                f"invalid skill id {self.id!r} (expected skill_<alnum/underscore>)"
            )
        if not isinstance(self.name, str) or not self.name.strip():
            raise SkillValidationError("skill name must not be empty")
        if len(self.name) > 80 or "\n" in self.name:
            raise SkillValidationError("skill name must be <= 80 characters, single line")
        if not isinstance(self.description, str) or not self.description.strip():
            raise SkillValidationError("skill description must not be empty")
        if len(self.description) > 1000:
            raise SkillValidationError("skill description must be <= 1000 characters")
        if not isinstance(self.max_risk, ToolRisk):
            raise SkillValidationError("skill max_risk must be a ToolRisk")
        if self.max_risk is ToolRisk.CRITICAL:
            raise SkillValidationError("skill max_risk must not be critical")
        if not isinstance(self.parameters, tuple):
            raise SkillValidationError("skill parameters must be a tuple")
        param_names: set[str] = set()
        for parameter in self.parameters:
            parameter.validate()
            if parameter.name in param_names:
                raise SkillValidationError(
                    f"duplicate skill parameter: {parameter.name!r}"
                )
            param_names.add(parameter.name)
        if not isinstance(self.steps, tuple) or not self.steps:
            raise SkillValidationError("skill must declare at least one step")
        if len(self.steps) > MAX_SKILL_STEPS_CEILING:
            raise SkillValidationError(
                f"skill exceeds maximum {MAX_SKILL_STEPS_CEILING} steps"
            )
        for step in self.steps:
            step.validate()
            referenced = iter_placeholders(step.arguments)
            unknown = referenced - param_names
            if unknown:
                raise SkillValidationError(
                    f"step {step.sequence} references undeclared parameters: "
                    + ", ".join(sorted(unknown))
                )
        sequences = [step.sequence for step in self.steps]
        if sequences != list(range(1, len(sequences) + 1)):
            raise SkillValidationError("skill step sequences must be 1..n contiguous")
        if not isinstance(self.metadata, dict):
            raise SkillValidationError("skill metadata must be a mapping")
        _ensure_json_safe(self.metadata, "skill metadata")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "parameters": [p.to_dict() for p in self.parameters],
            "steps": [s.to_dict() for s in self.steps],
            "max_risk": self.max_risk.value,
            "metadata": self.metadata,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Skill:
        if not isinstance(data, dict):
            raise SkillValidationError("skill definition must be a mapping")
        allowed = {
            "id",
            "name",
            "description",
            "parameters",
            "steps",
            "max_risk",
            "metadata",
            "created_at",
            "updated_at",
        }
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise SkillValidationError(
                "unknown skill fields: " + ", ".join(unknown)
            )
        raw_params = data.get("parameters", ())
        if not isinstance(raw_params, (list, tuple)):
            raise SkillValidationError("skill parameters must be a list")
        raw_steps = data.get("steps", ())
        if not isinstance(raw_steps, (list, tuple)):
            raise SkillValidationError("skill steps must be a list")
        raw_risk = str(data.get("max_risk", ToolRisk.LOW.value)).strip().lower()
        try:
            max_risk = ToolRisk(raw_risk)
        except ValueError as exc:
            raise SkillValidationError(f"unknown max_risk: {raw_risk!r}") from exc
        metadata = data.get("metadata", {})
        if not isinstance(metadata, dict):
            raise SkillValidationError("skill metadata must be a mapping")
        created = _parse_dt(data.get("created_at")) or datetime.now(UTC)
        updated = _parse_dt(data.get("updated_at")) or created
        skill = cls(
            id=str(data.get("id") or f"skill_{uuid.uuid4().hex}"),
            name=str(data.get("name", "")).strip(),
            description=str(data.get("description", "")).strip(),
            parameters=tuple(SkillParameter.from_dict(p) for p in raw_params),
            steps=tuple(SkillStep.from_dict(s) for s in raw_steps),
            max_risk=max_risk,
            metadata=dict(metadata),
            created_at=created,
            updated_at=updated,
        )
        skill.validate()
        return skill


def _parse_dt(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise SkillValidationError(f"invalid timestamp: {raw!r}") from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def resolve_parameters(
    skill: Skill, supplied: dict[str, Any] | None
) -> dict[str, Any]:
    """Validate supplied values and apply defaults; never accept unknown keys."""
    if supplied is None:
        supplied = {}
    if not isinstance(supplied, dict):
        raise SkillValidationError("skill parameters must be an object")
    known = {p.name for p in skill.parameters}
    unknown = sorted(set(supplied) - known)
    if unknown:
        raise SkillValidationError(
            "unknown skill parameters: " + ", ".join(str(k) for k in unknown)
        )
    resolved: dict[str, Any] = {}
    for parameter in skill.parameters:
        if parameter.name in supplied:
            value = supplied[parameter.name]
            resolved[parameter.name] = check_parameter_value(parameter, value)
        elif parameter.default is not None:
            resolved[parameter.name] = check_parameter_value(parameter, parameter.default)
        elif parameter.required:
            raise SkillValidationError(
                f"missing required skill parameter: {parameter.name!r}"
            )
    return resolved
