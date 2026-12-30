"""Skills service facade.

Owns the local catalog, compiles parameterized procedures into plans, and
executes them only through TaskService -> ToolService.execute. No tool is
ever called directly here, and no approval is assumed.
"""

from __future__ import annotations

import builtins
import dataclasses
import logging
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from greatsage.configuration.model import SageConfig
from greatsage.core.health import HealthRegistry, HealthStatus
from greatsage.events.models import (
    SKILL_CREATED,
    SKILL_EVALUATED,
    SKILL_REMOVED,
    SKILL_ROLLED_BACK,
    SKILL_RUN_COMPLETED,
    SKILL_RUN_FAILED,
    SKILL_RUN_STARTED,
    SKILL_UPDATED,
    Event,
)
from greatsage.exceptions import (
    SageError,
    SkillUnavailableError,
    SkillValidationError,
)
from greatsage.planning.models import Plan
from greatsage.skills.compiler import check_skill_tools, compile_skill
from greatsage.skills.models import Skill
from greatsage.skills.promotion import propose_from_suggestions
from greatsage.skills.repository import SkillRepository
from greatsage.skills.sqlite_repository import SqliteSkillRepository
from greatsage.tools.redaction import redact_secrets

_MAX_EVALUATION_ERROR = 500
_MAX_VERSION_NOTE = 200

log = logging.getLogger("greatsage.skills.service")


class SkillsService:
    """Facade over compiled procedures and bounded task execution."""

    def __init__(self, tools: Any | None = None, task: Any | None = None) -> None:
        self._tools = tools
        self._task = task
        self._config: SageConfig | None = None
        self._repository: SkillRepository | None = None
        self._availability: str = "unavailable"
        self._detail: str = "skills service not started"
        self.publisher: Any = None

    def start(self, config: SageConfig | None = None) -> None:
        self._config = config
        if config is None:
            self._availability = "unavailable"
            self._detail = "no configuration provided"
            return
        if not config.skills.enabled:
            self._availability = "disabled"
            self._detail = "skills subsystem disabled by configuration"
            return
        if self._tools is None or self._task is None:
            self._availability = "unavailable"
            self._detail = "skills service dependencies not wired (tools, task)"
            return
        try:
            from pathlib import Path as _Path

            db_path = config.skills.database_path
            default_path = _Path("C:/GREATSAGE/data/sage-skills.db")
            data_dir = config.core.data_dir
            if db_path == default_path and data_dir != default_path.parent:
                db_path = data_dir / "sage-skills.db"
            repo = SqliteSkillRepository(db_path)
            repo.initialize()
            self._repository = repo
            self._availability = "healthy"
            self._detail = (
                f"skills ready (max_steps<={config.skills.max_steps}, "
                f"max_skills<={config.skills.max_skills})"
            )
            log.info("skills service started", extra={"component": "skills"})
        except Exception as exc:
            self._availability = "unavailable"
            self._detail = f"skills start failed: {exc}"
            log.error(
                "skills start failed", exc_info=exc, extra={"component": "skills"}
            )

    def shutdown(self) -> None:
        if self._repository is not None:
            try:
                self._repository.close()
            except Exception:
                pass
        self._repository = None
        self._availability = "disabled"
        self._detail = "skills service stopped"
        log.info("skills service stopped", extra={"component": "skills"})

    def _require_available(self) -> tuple[SkillRepository, SageConfig]:
        if self._availability != "healthy" or self._repository is None:
            raise SkillUnavailableError(self._detail or "skills service not available")
        if self._config is None:  # pragma: no cover - start sets config
            raise SkillUnavailableError("skills service has no configuration")
        return self._repository, self._config

    def _registry(self) -> Any:
        if self._tools is None:
            raise SkillUnavailableError("tool service not wired")
        try:
            return self._tools.registry()
        except SageError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            raise SkillUnavailableError(f"tool registry unavailable: {exc}") from exc

    def add_skill(self, definition: dict[str, Any] | Skill) -> dict[str, Any]:
        repo, config = self._require_available()
        skill = definition if isinstance(definition, Skill) else Skill.from_dict(definition)
        skill.validate()
        if len(skill.steps) > config.skills.max_steps:
            raise SkillValidationError(
                f"skill {skill.id} has {len(skill.steps)} steps; "
                f"maximum is {config.skills.max_steps}"
            )
        if repo.count() >= config.skills.max_skills:
            raise SkillValidationError(
                f"skill limit reached ({config.skills.max_skills})"
            )
        if repo.get_by_name(skill.name) is not None:
            raise SkillValidationError(f"skill name already exists: {skill.name!r}")
        check_skill_tools(skill, self._registry())
        repo.add(skill)
        self._publish(
            SKILL_CREATED,
            {
                "skill_id": skill.id,
                "name": skill.name,
                "steps": len(skill.steps),
                "max_risk": skill.max_risk.value,
            },
        )
        return skill.to_dict()

    def get(self, skill_id: str) -> dict[str, Any] | None:
        repo, _ = self._require_available()
        skill = repo.get(str(skill_id).strip())
        return skill.to_dict() if skill is not None else None

    def list(self) -> list[dict[str, Any]]:
        repo, _ = self._require_available()
        return [skill.to_dict() for skill in repo.list()]

    def remove(self, skill_id: str) -> dict[str, Any]:
        repo, _ = self._require_available()
        if not str(skill_id).strip():
            raise SkillValidationError("skill id must not be empty")
        removed = repo.remove(str(skill_id).strip())
        if removed:
            self._publish(SKILL_REMOVED, {"skill_id": str(skill_id).strip()})
        return {"removed": removed, "skill_id": str(skill_id).strip()}

    def compile(self, skill_id: str, parameters: dict[str, Any] | None = None) -> Plan:
        repo, config = self._require_available()
        skill = repo.get(str(skill_id).strip())
        if skill is None:
            raise SkillValidationError(f"skill not found: {skill_id}")
        return compile_skill(
            skill,
            parameters,
            self._registry(),
            max_steps=config.skills.max_steps,
        )

    def run(
        self,
        skill_id: str,
        parameters: dict[str, Any] | None = None,
        *,
        approved: bool = False,
    ) -> Any:
        """Compile and execute a skill through the task executor.

        ``approved=True`` installs the task-scoped approval provider only for
        this run (never a global auto-approval); critical tools stay denied.
        """
        plan = self.compile(skill_id, parameters)
        skill_id_clean = skill_id.strip()
        task_id = f"skilltask_{uuid.uuid4().hex}"
        self._publish(
            SKILL_RUN_STARTED,
            {
                "skill_id": skill_id_clean,
                "task_id": task_id,
                "plan_id": plan.id,
                "steps": len(plan.steps),
            },
        )
        if self._task is None:
            self._publish(
                SKILL_RUN_FAILED,
                {"skill_id": skill_id_clean, "task_id": task_id, "error": "task service not wired"},
            )
            raise SkillUnavailableError("task service not wired")
        try:
            report = self._task.run(plan, task_id=task_id, approved=approved)
        except Exception as exc:
            self._publish(
                SKILL_RUN_FAILED,
                {
                    "skill_id": skill_id_clean,
                    "task_id": task_id,
                    "error": (redact_secrets(str(exc)) or "")[:200],
                },
            )
            raise
        state_value = getattr(report.state, "value", str(report.state))
        payload = {
            "skill_id": skill_id_clean,
            "task_id": getattr(report, "task_id", task_id),
            "state": state_value,
            "completed_steps": getattr(report, "completed_steps", 0),
            "failed_steps": getattr(report, "failed_steps", 0),
            "duration_ms": round(float(getattr(report, "duration_ms", 0.0)), 3),
        }
        if state_value == "completed":
            self._publish(SKILL_RUN_COMPLETED, payload)
        else:
            self._publish(SKILL_RUN_FAILED, payload)
        return report

    # --- trace-to-skill promotion (proposer, evaluator, versioned restore) ---

    def propose(self, suggestions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Render draft skill definitions from advisory run-trace hints.

        Read-only: nothing is saved and no tool executes. Draft ids are
        deterministic per tool sequence; the operator fills parameter values
        and creates the skill explicitly.
        """
        _, config = self._require_available()
        registry = self._registry()
        proposals, skipped = propose_from_suggestions(
            suggestions, registry, max_steps=config.skills.max_steps
        )
        return {"proposals": proposals, "skipped": skipped}

    def update_skill(
        self,
        skill_id: str,
        definition: dict[str, Any] | Skill,
        *,
        note: str = "",
    ) -> dict[str, Any]:
        """Replace a skill definition and append a new stored version."""
        repo, config = self._require_available()
        sid = str(skill_id).strip()
        existing = repo.get(sid)
        if existing is None:
            raise SkillValidationError(f"skill not found: {skill_id}")
        data = (
            definition.to_dict()
            if isinstance(definition, Skill)
            else dict(definition)
            if isinstance(definition, Mapping)
            else None
        )
        if data is None:
            raise SkillValidationError("skill definition must be a mapping")
        now = datetime.now(UTC)
        data["id"] = existing.id
        data["created_at"] = existing.created_at.isoformat()
        data["updated_at"] = now.isoformat()
        skill = Skill.from_dict(data)
        skill.validate()
        if len(skill.steps) > config.skills.max_steps:
            raise SkillValidationError(
                f"skill {skill.id} has {len(skill.steps)} steps; "
                f"maximum is {config.skills.max_steps}"
            )
        clash = repo.get_by_name(skill.name)
        if clash is not None and clash.id != existing.id:
            raise SkillValidationError(f"skill name already exists: {skill.name!r}")
        check_skill_tools(skill, self._registry())
        version = repo.update(skill, note=self._clean_note(note))
        self._publish(
            SKILL_UPDATED,
            {
                "skill_id": skill.id,
                "name": skill.name,
                "version": version,
                "steps": len(skill.steps),
                "max_risk": skill.max_risk.value,
            },
        )
        return {**skill.to_dict(), "version": version}

    def rollback(self, skill_id: str, *, to: int) -> dict[str, Any]:
        """Restore an earlier definition version as a new version.

        Restores the stored skill definition only; side effects already
        performed by earlier runs are not reversed.
        """
        repo, config = self._require_available()
        sid = str(skill_id).strip()
        if isinstance(to, bool) or not isinstance(to, int) or to < 1:
            raise SkillValidationError("rollback target version must be a positive integer")
        existing = repo.get(sid)
        if existing is None:
            raise SkillValidationError(f"skill not found: {skill_id}")
        snapshot = repo.get_version(sid, to)
        if snapshot is None:
            raise SkillValidationError(f"skill {sid} has no version {to}")
        now = datetime.now(UTC)
        restored = dataclasses.replace(
            snapshot,
            id=existing.id,
            created_at=existing.created_at,
            updated_at=now,
        )
        restored.validate()
        if len(restored.steps) > config.skills.max_steps:
            raise SkillValidationError(
                f"skill {restored.id} has {len(restored.steps)} steps; "
                f"maximum is {config.skills.max_steps}"
            )
        clash = repo.get_by_name(restored.name)
        if clash is not None and clash.id != existing.id:
            raise SkillValidationError(f"skill name already exists: {restored.name!r}")
        check_skill_tools(restored, self._registry())
        version = repo.update(
            restored, note=self._clean_note(f"rollback to version {to}")
        )
        self._publish(
            SKILL_ROLLED_BACK,
            {
                "skill_id": restored.id,
                "restored_from": to,
                "version": version,
                "steps": len(restored.steps),
                "max_risk": restored.max_risk.value,
            },
        )
        return {**restored.to_dict(), "version": version, "restored_from": to}

    def versions(self, skill_id: str) -> builtins.list[dict[str, Any]]:
        """Return saved definition versions for a skill (metadata only)."""
        repo, _ = self._require_available()
        sid = str(skill_id).strip()
        if repo.get(sid) is None:
            raise SkillValidationError(f"skill not found: {skill_id}")
        return [
            {"version": item.version, "created_at": item.created_at, "note": item.note}
            for item in repo.list_versions(sid)
        ]

    def evaluate(
        self,
        skill_id: str,
        parameters: dict[str, Any] | None = None,
        *,
        approved: bool = False,
    ) -> dict[str, Any]:
        """Run one compiled evaluation and record the TaskReport evidence.

        Execution goes through the same compile -> TaskService ->
        ToolService.execute path as :meth:`run`. Deterministic criteria are
        scored from step success; free-text acceptance criteria are listed as
        display-only and never auto-passed. Parameter values, tool arguments,
        and step outputs are never stored in the evaluation record.
        """
        repo, _ = self._require_available()
        sid = str(skill_id).strip()
        skill = repo.get(sid)
        if skill is None:
            raise SkillValidationError(f"skill not found: {skill_id}")
        versions = repo.list_versions(sid)
        skill_version = versions[-1].version if versions else 1
        report = self.run(sid, parameters, approved=approved)
        state_value = getattr(report.state, "value", str(report.state))
        steps: list[dict[str, Any]] = []
        deterministic: list[dict[str, Any]] = []
        for result in report.step_results:
            error: str | None = None
            if result.error:
                error = (redact_secrets(str(result.error)) or "")[:_MAX_EVALUATION_ERROR]
            steps.append(
                {
                    "sequence": int(result.sequence),
                    "tool_id": str(result.tool_id),
                    "success": bool(result.success),
                    "duration_ms": round(float(result.duration_ms), 3),
                    "error": error,
                }
            )
            deterministic.append(
                {
                    "sequence": int(result.sequence),
                    "criterion": "step_completed",
                    "passed": bool(result.success),
                }
            )
        display_only = [
            {
                "sequence": step.sequence,
                "tool_id": step.tool_id,
                "text": step.acceptance_criteria,
            }
            for step in skill.steps
            if step.acceptance_criteria.strip()
        ]
        total_steps = int(report.total_steps)
        completed_steps = int(report.completed_steps)
        failed_steps = int(report.failed_steps)
        passed = (
            state_value == "completed"
            and failed_steps == 0
            and completed_steps == total_steps
            and total_steps > 0
        )
        now = datetime.now(UTC)
        evaluation: dict[str, Any] = {
            "evaluation_id": f"eval_{uuid.uuid4().hex}",
            "skill_id": sid,
            "skill_version": skill_version,
            "task_id": str(report.task_id),
            "plan_id": str(report.plan_id),
            "created_at": now.isoformat(),
            "state": state_value,
            "passed": passed,
            "total_steps": total_steps,
            "completed_steps": completed_steps,
            "failed_steps": failed_steps,
            "duration_ms": round(float(report.duration_ms), 3),
            "steps": steps,
            "deterministic_criteria": deterministic,
            "display_only_criteria": display_only,
            "notes": [
                "deterministic criteria are scored from TaskReport step success",
                "free-text acceptance criteria are displayed only, never auto-passed",
                "rollback restores the skill definition; side effects are not reversed",
            ],
        }
        repo.save_evaluation(evaluation)
        self._publish(
            SKILL_EVALUATED,
            {
                "skill_id": sid,
                "evaluation_id": evaluation["evaluation_id"],
                "skill_version": skill_version,
                "task_id": evaluation["task_id"],
                "state": state_value,
                "passed": passed,
                "completed_steps": completed_steps,
                "failed_steps": failed_steps,
                "total_steps": total_steps,
                "duration_ms": evaluation["duration_ms"],
            },
        )
        return evaluation

    def evaluations(
        self, skill_id: str, limit: int = 20
    ) -> builtins.list[dict[str, Any]]:
        """Return stored evaluation evidence for a skill, newest first."""
        repo, _ = self._require_available()
        sid = str(skill_id).strip()
        if repo.get(sid) is None:
            raise SkillValidationError(f"skill not found: {skill_id}")
        return repo.list_evaluations(sid, limit=limit)

    def _clean_note(self, note: str) -> str:
        text = (redact_secrets(str(note or "")) or "").strip()
        return text[:_MAX_VERSION_NOTE]

    def allowed_tool_ids(self, skill_id: str) -> tuple[str, ...]:
        """Return the tool ids a skill invokes (for schedule allowlist checks)."""
        repo, _ = self._require_available()
        skill = repo.get(str(skill_id).strip())
        if skill is None:
            raise SkillValidationError(f"skill not found: {skill_id}")
        return tuple(step.tool_id for step in skill.steps)

    def health(self) -> dict[str, Any]:
        base: dict[str, Any] = {
            "available": self._availability == "healthy",
            "status": self._availability,
            "detail": self._detail,
            "enabled": bool(self._config is not None and self._config.skills.enabled),
        }
        repo = self._repository
        if repo is not None:
            h = repo.health()
            base.update(
                {
                    "count": repo.count(),
                    "accessible": h.accessible,
                    "schema_valid": h.schema_valid,
                    "migrations_current": h.migrations_current,
                    "writable": h.writable,
                    "schema_version": h.schema_version,
                    "database_path": h.database_path,
                }
            )
        return base

    def register_health_check(self, registry: HealthRegistry) -> None:
        def checker() -> HealthStatus:
            if self._availability == "disabled":
                return HealthStatus.HEALTHY
            if self._availability == "healthy":
                return HealthStatus.HEALTHY
            return HealthStatus.UNHEALTHY

        registry.register("skills", checker, "skills catalog (compiled procedures)")

    def _publish(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.publisher is None:
            return
        try:
            self.publisher(
                Event(type=event_type, source="skills", payload=payload)
            )
        except Exception as exc:  # pragma: no cover - defensive
            log.warning(
                "skills event publish failed: %s", exc, extra={"component": "skills"}
            )
