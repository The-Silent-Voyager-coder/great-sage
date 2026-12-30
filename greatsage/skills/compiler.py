"""Compile skills into read-only plans for the standard task executor."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from greatsage.exceptions import SkillValidationError
from greatsage.planning.models import Plan, PlanStatus, Step
from greatsage.skills.models import (
    Skill,
    render_arguments,
    resolve_parameters,
)
from greatsage.tools.models import ToolRisk
from greatsage.tools.registry import ToolRegistry


def check_skill_tools(skill: Skill, registry: ToolRegistry) -> None:
    """Refuse unregistered tools or tools above the skill's declared risk cap."""
    for step in skill.steps:
        try:
            tool = registry.get(step.tool_id)
        except Exception as exc:
            raise SkillValidationError(
                f"skill {skill.id} step {step.sequence} uses unknown tool: {step.tool_id}"
            ) from exc
        if tool.risk_level is ToolRisk.CRITICAL:
            raise SkillValidationError(
                f"skill {skill.id} cannot use critical tool {step.tool_id}"
            )
        if _risk_rank(tool.risk_level) > _risk_rank(skill.max_risk):
            raise SkillValidationError(
                f"skill {skill.id} step {step.sequence} tool {step.tool_id} "
                f"risk {tool.risk_level.value} exceeds skill max_risk "
                f"{skill.max_risk.value}"
            )


def _risk_rank(risk: ToolRisk) -> int:
    order = {
        ToolRisk.SAFE: 0,
        ToolRisk.LOW: 1,
        ToolRisk.MEDIUM: 2,
        ToolRisk.HIGH: 3,
        ToolRisk.CRITICAL: 4,
    }
    return order[risk]


def compile_skill(
    skill: Skill,
    parameters: dict[str, Any] | None,
    registry: ToolRegistry,
    *,
    max_steps: int,
) -> Plan:
    """Render a skill into a READY plan; no tool executes here."""
    skill.validate()
    if len(skill.steps) > max_steps:
        raise SkillValidationError(
            f"skill {skill.id} has {len(skill.steps)} steps; maximum is {max_steps}"
        )
    check_skill_tools(skill, registry)
    values = resolve_parameters(skill, parameters)
    steps: list[Step] = []
    for step in skill.steps:
        tool = registry.get(step.tool_id)
        rendered = render_arguments(step.arguments, values)
        if not isinstance(rendered, dict):
            raise SkillValidationError(
                f"step {step.sequence} arguments must render to an object"
            )
        steps.append(
            Step(
                id=f"step_{uuid.uuid4().hex[:12]}",
                sequence=step.sequence,
                description=step.description,
                tool_id=step.tool_id,
                arguments=rendered,
                risk_estimate=tool.risk_level.value,
                acceptance_criteria=step.acceptance_criteria,
                rollback_hint=step.rollback_hint,
            )
        )
    now = datetime.now(UTC)
    plan = Plan(
        id=f"plan_skill_{uuid.uuid4().hex}",
        goal=f"skill: {skill.name}",
        steps=tuple(steps),
        status=PlanStatus.READY,
        created_at=now,
        updated_at=now,
        metadata={
            "skill_id": skill.id,
            "skill_name": skill.name,
            "max_risk": skill.max_risk.value,
            "parameters_supplied": sorted(str(k) for k in (parameters or {})),
        },
    )
    plan.validate()
    return plan
