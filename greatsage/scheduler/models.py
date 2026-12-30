"""Scheduler models (roadmap Phase C).

A schedule is a named recurring job: `briefing` (daily-brief snapshot),
`tool` (one permissioned tool call through the Phase 4 pipeline), `skill`
(one saved compiled procedure run through the task executor), or `agent`
(a bounded agent run with fail-closed approvals and an optional tool
allowlist). Standing watch jobs never carry standing approval.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from greatsage.exceptions import SchedulerValidationError
from greatsage.scheduler.limits import MAX_INTERVAL_SECONDS_CEILING, MIN_INTERVAL_SECONDS

_QUIET_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class ScheduleKind(StrEnum):
    """Supported job kinds (closed set — the tick executor rejects others)."""

    BRIEFING = "briefing"
    TOOL = "tool"
    SKILL = "skill"
    AGENT = "agent"


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Schedule:
    """One recurring job."""

    id: str = field(default_factory=lambda: f"sch_{uuid.uuid4().hex}")
    name: str = ""
    kind: ScheduleKind = ScheduleKind.BRIEFING
    interval_seconds: int = 3600
    payload: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    created_at: datetime = field(default_factory=_utcnow)
    last_run_at: datetime | None = None
    next_run_at: datetime = field(default_factory=_utcnow)
    last_status: str = "never"
    last_summary: str = ""

    def validate(self) -> None:
        if not self.id.strip():
            raise SchedulerValidationError("schedule id must not be empty")
        if not self.name.strip():
            raise SchedulerValidationError("schedule name must not be empty")
        if not isinstance(self.kind, ScheduleKind):
            raise SchedulerValidationError(f"unknown schedule kind: {self.kind!r}")
        if self.interval_seconds < MIN_INTERVAL_SECONDS:
            raise SchedulerValidationError(
                f"interval {self.interval_seconds}s below minimum {MIN_INTERVAL_SECONDS}s"
            )
        if self.interval_seconds > MAX_INTERVAL_SECONDS_CEILING:
            raise SchedulerValidationError(
                f"interval {self.interval_seconds}s exceeds ceiling "
                f"{MAX_INTERVAL_SECONDS_CEILING}s"
            )
        if self.kind is ScheduleKind.TOOL and not str(self.payload.get("tool_id", "")).strip():
            raise SchedulerValidationError("tool schedules require payload.tool_id")
        if "approved" in self.payload or "approval" in self.payload:
            raise SchedulerValidationError(
                "schedules cannot carry standing approval; ASK tools fail closed"
            )
        if self.kind is ScheduleKind.AGENT:
            self._validate_agent_payload()
        if self.kind is ScheduleKind.SKILL:
            self._validate_skill_payload()
        self._validate_allowed_tools()
        self._validate_quiet_hours()
        try:
            json.dumps(self.payload, ensure_ascii=True)
        except (TypeError, ValueError) as exc:
            raise SchedulerValidationError(
                f"schedule payload must be JSON-serializable: {exc}"
            ) from exc

    def _validate_agent_payload(self) -> None:
        prompt = self.payload.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise SchedulerValidationError("agent schedules require payload.prompt")
        if len(prompt) > 2000:
            raise SchedulerValidationError("agent schedule prompt is capped at 2000 characters")
        max_steps = self.payload.get("max_steps")
        if max_steps is not None:
            if isinstance(max_steps, bool) or not isinstance(max_steps, int):
                raise SchedulerValidationError("agent schedule max_steps must be an integer")
            if not 1 <= max_steps <= 25:
                raise SchedulerValidationError("agent schedule max_steps must be 1..25")
        for key in ("provider", "model"):
            value = self.payload.get(key)
            if value is not None and (not isinstance(value, str) or len(value) > 120):
                raise SchedulerValidationError(
                    f"agent schedule {key} must be a short string"
                )
        self._validate_allowed_tools()

    def _validate_skill_payload(self) -> None:
        skill_id = self.payload.get("skill_id")
        if not isinstance(skill_id, str) or not skill_id.strip():
            raise SchedulerValidationError("skill schedules require payload.skill_id")
        params = self.payload.get("params")
        if params is not None and not isinstance(params, dict):
            raise SchedulerValidationError("skill schedule params must be an object")
        self._validate_allowed_tools()

    def _validate_allowed_tools(self) -> None:
        raw = self.payload.get("allowed_tools")
        if raw is None:
            return
        if not isinstance(raw, list) or not raw:
            raise SchedulerValidationError(
                "allowed_tools must be a non-empty list of tool ids"
            )
        if len(raw) > 50:
            raise SchedulerValidationError("allowed_tools accepts at most 50 tool ids")
        for item in raw:
            if not isinstance(item, str) or not item.strip() or len(item) > 120:
                raise SchedulerValidationError(
                    "allowed_tools entries must be non-empty tool id strings"
                )

    def _validate_quiet_hours(self) -> None:
        quiet = self.payload.get("quiet_hours")
        if quiet is None:
            return
        if not isinstance(quiet, dict) or set(quiet) != {"start", "end"}:
            raise SchedulerValidationError(
                "quiet_hours must be an object with start and end HH:MM"
            )
        start = quiet.get("start")
        end = quiet.get("end")
        if (
            not isinstance(start, str)
            or not isinstance(end, str)
            or not _QUIET_TIME.match(start)
            or not _QUIET_TIME.match(end)
        ):
            raise SchedulerValidationError(
                "quiet_hours start/end must be HH:MM (24-hour)"
            )
        if start == end:
            raise SchedulerValidationError("quiet_hours start and end must differ")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind.value,
            "interval_seconds": self.interval_seconds,
            "payload": self.payload,
            "enabled": self.enabled,
            "created_at": self.created_at.isoformat(),
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
            "next_run_at": self.next_run_at.isoformat(),
            "last_status": self.last_status,
            "last_summary": self.last_summary,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Schedule:
        try:
            kind = ScheduleKind(str(data.get("kind", "briefing")))
        except ValueError as exc:
            raise SchedulerValidationError(
                f"unknown schedule kind: {data.get('kind')!r}"
            ) from exc
        last_run = data.get("last_run_at")
        return cls(
            id=str(data.get("id", f"sch_{uuid.uuid4().hex}")),
            name=str(data.get("name", "")),
            kind=kind,
            interval_seconds=int(data.get("interval_seconds", 3600)),
            payload=dict(data.get("payload", {})),
            enabled=bool(data.get("enabled", True)),
            created_at=_parse_dt(data.get("created_at")) or _utcnow(),
            last_run_at=_parse_dt(last_run),
            next_run_at=_parse_dt(data.get("next_run_at")) or _utcnow(),
            last_status=str(data.get("last_status", "never")),
            last_summary=str(data.get("last_summary", "")),
        )


def _parse_dt(raw: Any) -> datetime | None:
    if raw is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def encode_payload(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=True, sort_keys=True)
