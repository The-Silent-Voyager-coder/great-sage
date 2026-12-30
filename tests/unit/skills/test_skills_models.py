"""Compiled procedure (skill) model tests."""

from __future__ import annotations

import pytest

from greatsage.exceptions import SkillValidationError
from greatsage.skills.models import (
    ParameterType,
    Skill,
    SkillParameter,
    SkillStep,
    iter_placeholders,
    render_arguments,
    resolve_parameters,
)
from greatsage.tools.models import ToolRisk


def _skill(**overrides: object) -> Skill:
    base: dict[str, object] = {
        "name": "Read note",
        "description": "List and read a note inside a workspace.",
        "parameters": (
            SkillParameter(name="root", type=ParameterType.STRING, required=True),
            SkillParameter(
                name="max_entries", type=ParameterType.INTEGER, required=False, default=5
            ),
        ),
        "steps": (
            SkillStep(
                sequence=1,
                description="list root",
                tool_id="filesystem.list",
                arguments={"path": "{{root}}", "max_entries": "{{max_entries}}"},
            ),
            SkillStep(
                sequence=2,
                description="read readme",
                tool_id="filesystem.read",
                arguments={"path": "{{root}}/README.md"},
            ),
        ),
        "max_risk": ToolRisk.LOW,
    }
    base.update(overrides)
    return Skill(**base)  # type: ignore[arg-type]


def test_skill_validates_and_round_trips() -> None:
    skill = _skill()
    skill.validate()
    data = skill.to_dict()
    assert data["max_risk"] == "low"
    assert data["parameters"][1]["default"] == 5
    again = Skill.from_dict(data)
    assert again.id == skill.id
    assert again.name == skill.name
    assert again.steps[0].arguments == skill.steps[0].arguments


def test_placeholders_exact_keep_type_and_embedded_use_text() -> None:
    template = {
        "count": "{{max_entries}}",
        "label": "top {{max_entries}} entries under {{root}}",
        "nested": ["{{flag}}", {"p": "{{root}}" }],
    }
    assert iter_placeholders(template) == {"max_entries", "root", "flag"}
    rendered = render_arguments(
        template, {"max_entries": 3, "root": "C:/ws", "flag": True}
    )
    assert rendered == {
        "count": 3,
        "label": "top 3 entries under C:/ws",
        "nested": [True, {"p": "C:/ws"}],
    }
    assert render_arguments({"b": "{{flag}}"}, {"flag": False})["b"] is False


def test_render_arguments_missing_placeholder_fails() -> None:
    with pytest.raises(SkillValidationError, match="has no value"):
        render_arguments({"path": "{{root}}"}, {})


@pytest.mark.parametrize(
    "parameter",
    [
        SkillParameter(name="Bad-Name"),
        SkillParameter(name="x", type=ParameterType.STRING, required=True, default="v"),
        SkillParameter(name="x", type=ParameterType.INTEGER, default="5"),
        SkillParameter(name="x", type=ParameterType.INTEGER, default=True, required=False),
        SkillParameter(name="x", type=ParameterType.NUMBER, default=False, required=False),
        SkillParameter(name="x", type=ParameterType.BOOLEAN, default="true", required=False),
        SkillParameter(
            name="x", type=ParameterType.STRING, choices=("a", "a"), required=False
        ),
        SkillParameter(name="x", type=ParameterType.INTEGER, choices=("1",), required=False),  # type: ignore[arg-type]
        SkillParameter(name="x", required=False, description="d" * 301),
    ],
)
def test_parameter_validation_rejects_invalid(parameter: SkillParameter) -> None:
    with pytest.raises(SkillValidationError):
        parameter.validate()


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"description": ""},
        {"max_risk": ToolRisk.CRITICAL},
        {"parameters": (SkillParameter(name="a"), SkillParameter(name="a"))},
        {"steps": ()},
        {
            "steps": (
                SkillStep(sequence=2, description="d", tool_id="filesystem.list", arguments={}),
            )
        },
        {
            "steps": (
                SkillStep(
                    sequence=1,
                    description="d",
                    tool_id="filesystem.list",
                    arguments={"path": "{{missing}}"},
                ),
            )
        },
        {
            "steps": (
                SkillStep(
                    sequence=1,
                    description="d",
                    tool_id="filesystem.list",
                    arguments={"path": "C:/x"},
                ),
                SkillStep(
                    sequence=3,
                    description="d",
                    tool_id="filesystem.list",
                    arguments={"path": "C:/x"},
                ),
            )
        },
        {"id": "not-a-skill-id"},
    ],
)
def test_skill_validation_rejects_invalid(overrides: dict[str, object]) -> None:
    with pytest.raises(SkillValidationError):
        _skill(**overrides).validate()


def test_from_dict_rejects_unknown_fields() -> None:
    data = _skill().to_dict()
    data["shell"] = "rm -rf /"
    with pytest.raises(SkillValidationError, match="unknown skill fields"):
        Skill.from_dict(data)


def test_from_dict_generates_id_when_missing() -> None:
    data = _skill().to_dict()
    data.pop("id")
    skill = Skill.from_dict(data)
    assert skill.id.startswith("skill_")


def test_resolve_parameters_defaults_and_errors() -> None:
    skill = _skill()
    assert resolve_parameters(skill, {"root": "C:/ws"}) == {
        "root": "C:/ws",
        "max_entries": 5,
    }
    with pytest.raises(SkillValidationError, match="missing required"):
        resolve_parameters(skill, {})
    with pytest.raises(SkillValidationError, match="unknown skill parameters"):
        resolve_parameters(skill, {"root": "x", "extra": 1})
    with pytest.raises(SkillValidationError, match="must be an integer"):
        resolve_parameters(skill, {"root": "x", "max_entries": "3"})
    with pytest.raises(SkillValidationError, match="must be an integer"):
        resolve_parameters(skill, {"root": "x", "max_entries": True})
    with pytest.raises(SkillValidationError, match="must be a string"):
        resolve_parameters(skill, {"root": 7})


def test_choices_and_optional_without_default() -> None:
    skill = _skill(
        parameters=(
            SkillParameter(
                name="mode",
                required=False,
                choices=("fast", "full"),
            ),
        ),
        steps=(
            SkillStep(
                sequence=1,
                description="list",
                tool_id="filesystem.list",
                arguments={"path": "C:/ws"},
            ),
        ),
    )
    assert resolve_parameters(skill, {"mode": "fast"}) == {"mode": "fast"}
    assert resolve_parameters(skill, {}) == {}
    with pytest.raises(SkillValidationError, match="must be one of"):
        resolve_parameters(skill, {"mode": "turbo"})
