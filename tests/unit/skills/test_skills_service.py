"""Skills service tests: compile + bounded execution through ToolService."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from greatsage.configuration.loader import load_config
from greatsage.core.health import HealthRegistry, HealthStatus
from greatsage.events.models import (
    SKILL_CREATED,
    SKILL_REMOVED,
    SKILL_RUN_COMPLETED,
    SKILL_RUN_FAILED,
    SKILL_RUN_STARTED,
)
from greatsage.exceptions import SkillUnavailableError, SkillValidationError
from greatsage.skills.service import SkillsService
from greatsage.task.models import TaskState
from greatsage.task.service import TaskService
from greatsage.tools.service import ToolService


def _write_config(tmp_path: Path, *, skills_enabled: bool = True, max_steps: int = 12) -> Path:
    d = tmp_path.as_posix()
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "sage.yaml"
    path.write_text(
        f"""
core:
  name: "Skills Test"
  data_dir: "{d}/data"
  cache_dir: "{d}/cache"
  logs_dir: "{d}/logs"
  runtime_dir: "{d}/runtime"
  workspaces_dir: "{ws.as_posix()}"
  models_dir: "{d}/models"
  backups_dir: "{d}/backups"
  timezone: "UTC"
memory:
  enabled: false
  database_path: "{d}/data/memory.db"
tools:
  working_directory: "{ws.as_posix()}"
  allowed_roots: ["{d}"]
  denied_roots: []
  execution_timeout_seconds: 10
security:
  mode: "normal"
  audit_log: "{d}/data/audit.log"
planning:
  enabled: true
  database_path: "{d}/data/plans.db"
task:
  enabled: true
  max_steps: 25
  database_path: "{d}/data/tasks.db"
skills:
  enabled: {str(skills_enabled).lower()}
  max_steps: {max_steps}
  max_skills: 10
  database_path: "{d}/data/skills.db"
""",
        encoding="utf-8",
    )
    return path


def _services(
    tmp_path: Path, *, skills_enabled: bool = True, max_steps: int = 12
) -> tuple[ToolService, TaskService, SkillsService, list[Any]]:
    cfg_path = _write_config(tmp_path, skills_enabled=skills_enabled, max_steps=max_steps)
    config = load_config(cfg_path).config
    tools = ToolService()
    tools.start(config)
    task = TaskService(tools=tools)
    task.start(config)
    skills = SkillsService(tools=tools, task=task)
    events: list[Any] = []
    skills.publisher = events.append
    skills.start(config)
    return tools, task, skills, events


def _list_skill(definition_overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": "List workspace",
        "description": "List a directory through the secure tool pipeline.",
        "parameters": [
            {"name": "root", "type": "string", "required": True},
            {"name": "recursive", "type": "boolean", "required": False, "default": False},
        ],
        "steps": [
            {
                "sequence": 1,
                "description": "List the root",
                "tool_id": "filesystem.list",
                "arguments": {"path": "{{root}}", "recursive": "{{recursive}}"},
            }
        ],
        "max_risk": "low",
    }
    if definition_overrides:
        data.update(definition_overrides)
    return data


def test_skill_lifecycle_and_events(tmp_path: Path) -> None:
    tools, task, skills, events = _services(tmp_path)
    try:
        created = skills.add_skill(_list_skill())
        assert created["name"] == "List workspace"
        assert skills.get(created["id"]) is not None
        assert len(skills.list()) == 1
        assert [e.type for e in events] == [SKILL_CREATED]
        assert "arguments" not in events[-1].payload

        health_registry = HealthRegistry()
        skills.register_health_check(health_registry)
        assert health_registry.check("skills").status is HealthStatus.HEALTHY

        result = skills.remove(created["id"])
        assert result["removed"] is True
        assert skills.get(created["id"]) is None
        assert [e.type for e in events] == [SKILL_CREATED, SKILL_REMOVED]
        assert "secret" not in str(events[-1].payload).lower()
    finally:
        skills.shutdown()
        task.shutdown()
        tools.shutdown()


def test_compile_renders_typed_arguments_without_leaking_values(tmp_path: Path) -> None:
    tools, task, skills, _ = _services(tmp_path)
    try:
        created = skills.add_skill(_list_skill())
        root = str(tmp_path / "workspace")
        plan = skills.compile(
            created["id"], {"root": root, "recursive": True}
        )
        assert plan.status.value == "ready"
        assert plan.steps[0].arguments == {"path": root, "recursive": True}
        assert plan.steps[0].tool_id == "filesystem.list"
        assert plan.metadata["skill_id"] == created["id"]
        assert "parameters_supplied" in plan.metadata
        assert root not in str(plan.metadata)
        with pytest.raises(SkillValidationError, match="missing required"):
            skills.compile(created["id"], {})
    finally:
        skills.shutdown()
        task.shutdown()
        tools.shutdown()


def test_run_executes_through_task_and_tool_pipeline(tmp_path: Path) -> None:
    tools, task, skills, events = _services(tmp_path)
    try:
        created = skills.add_skill(_list_skill())
        root = str(tmp_path / "workspace")
        report = skills.run(created["id"], {"root": root})
        assert report.state is TaskState.COMPLETED
        assert report.completed_steps == 1
        assert report.failed_steps == 0
        assert report.plan_id.startswith("plan_skill_")
        task_records = task.list()
        assert any(record["id"] == report.task_id for record in task_records)
        step = report.step_results[0]
        assert step.success is True
        assert step.tool_id == "filesystem.list"
        types = [e.type for e in events]
        assert types == [
            SKILL_CREATED,
            SKILL_RUN_STARTED,
            SKILL_RUN_COMPLETED,
        ]
        started = events[1].payload
        assert started["skill_id"] == created["id"]
        assert started["steps"] == 1
        assert root not in str(started)
        assert "entries" not in str(events[-1].payload)
    finally:
        skills.shutdown()
        task.shutdown()
        tools.shutdown()


def test_risk_limit_refuses_medium_tool_in_low_skill(tmp_path: Path) -> None:
    tools, task, skills, _ = _services(tmp_path)
    try:
        data = _list_skill(
            {
                "name": "Write file",
                "steps": [
                    {
                        "sequence": 1,
                        "description": "write",
                        "tool_id": "filesystem.write",
                        "arguments": {
                            "path": "{{root}}/out.txt",
                            "content": "hello",
                        },
                    }
                ],
            }
        )
        with pytest.raises(SkillValidationError, match="exceeds skill max_risk"):
            skills.add_skill(data)
    finally:
        skills.shutdown()
        task.shutdown()
        tools.shutdown()


def test_unknown_tool_and_step_cap_refused(tmp_path: Path) -> None:
    tools, task, skills, _ = _services(tmp_path, max_steps=1)
    try:
        unknown = _list_skill(
            {
                "name": "Unknown tool",
                "steps": [
                    {
                        "sequence": 1,
                        "description": "nope",
                        "tool_id": "filesystem.delete",
                        "arguments": {},
                    }
                ],
            }
        )
        with pytest.raises(SkillValidationError, match="unknown tool"):
            skills.add_skill(unknown)
        too_many = _list_skill(
            {
                "name": "Too many",
                "steps": [
                    {
                        "sequence": 1,
                        "description": "one",
                        "tool_id": "filesystem.list",
                        "arguments": {"path": "{{root}}"},
                    },
                    {
                        "sequence": 2,
                        "description": "two",
                        "tool_id": "system.info",
                        "arguments": {},
                    },
                ],
            }
        )
        with pytest.raises(SkillValidationError, match="maximum is 1"):
            skills.add_skill(too_many)
    finally:
        skills.shutdown()
        task.shutdown()
        tools.shutdown()


def test_duplicate_name_refused(tmp_path: Path) -> None:
    tools, task, skills, _ = _services(tmp_path)
    try:
        skills.add_skill(_list_skill())
        with pytest.raises(SkillValidationError, match="already exists"):
            skills.add_skill(_list_skill())
    finally:
        skills.shutdown()
        task.shutdown()
        tools.shutdown()


def test_medium_step_requires_explicit_run_approval(tmp_path: Path) -> None:
    tools, task, skills, events = _services(tmp_path)
    try:
        data = {
            "name": "Write note",
            "description": "Write a note inside the workspace.",
            "parameters": [{"name": "root", "type": "string", "required": True}],
            "steps": [
                {
                    "sequence": 1,
                    "description": "write the note",
                    "tool_id": "filesystem.write",
                    "arguments": {"path": "{{root}}/note.txt", "content": "saved"},
                }
            ],
            "max_risk": "medium",
        }
        created = skills.add_skill(data)
        root = tmp_path / "workspace"
        target = root / "note.txt"

        report = skills.run(created["id"], {"root": str(root)})
        assert report.state is TaskState.FAILED
        assert report.failed_steps == 1
        assert target.exists() is False
        assert tools.approval is None
        types = [e.type for e in events]
        assert types[-2:] == [SKILL_RUN_STARTED, SKILL_RUN_FAILED]
        assert SKILL_RUN_COMPLETED not in types

        report = skills.run(created["id"], {"root": str(root)}, approved=True)
        assert report.state is TaskState.COMPLETED
        assert target.read_text(encoding="utf-8") == "saved"
        assert tools.approval is None  # task-scoped provider restored
        assert events[-1].type == SKILL_RUN_COMPLETED
    finally:
        skills.shutdown()
        task.shutdown()
        tools.shutdown()


def test_disabled_service_reports_disabled_and_refuses_work(tmp_path: Path) -> None:
    tools, task, skills, _ = _services(tmp_path, skills_enabled=False)
    try:
        health = skills.health()
        assert health["status"] == "disabled"
        assert health["available"] is False
        registry = HealthRegistry()
        skills.register_health_check(registry)
        assert registry.check("skills").status is HealthStatus.HEALTHY
        with pytest.raises(SkillUnavailableError):
            skills.list()
        with pytest.raises(SkillUnavailableError):
            skills.add_skill(_list_skill())
    finally:
        skills.shutdown()
        task.shutdown()
        tools.shutdown()


def test_start_without_dependencies_is_unavailable(tmp_path: Path) -> None:
    cfg_path = _write_config(tmp_path)
    config = load_config(cfg_path).config
    service = SkillsService()
    service.start(config)
    assert service.health()["status"] == "unavailable"
    assert service.health()["available"] is False
    service.shutdown()
