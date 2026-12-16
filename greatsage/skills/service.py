"""Skills service facade.

Owns the local catalog, compiles parameterized procedures into plans, and
executes them only through TaskService -> ToolService.execute. No tool is
ever called directly here, and no approval is assumed.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from greatsage.configuration.model import SageConfig
from greatsage.core.health import HealthRegistry, HealthStatus
from greatsage.events.models import (
    SKILL_CREATED,
    SKILL_REMOVED,
    SKILL_RUN_COMPLETED,
    SKILL_RUN_FAILED,
    SKILL_RUN_STARTED,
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
from greatsage.skills.repository import SkillRepository
from greatsage.skills.sqlite_repository import SqliteSkillRepository
from greatsage.tools.redaction import redact_secrets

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
