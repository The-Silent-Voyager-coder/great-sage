"""Scheduler model + limit tests (roadmap Phase C)."""

from __future__ import annotations

import pytest

from greatsage.exceptions import SchedulerValidationError
from greatsage.scheduler import limits
from greatsage.scheduler.models import Schedule, ScheduleKind


def test_kinds_closed_set() -> None:
    assert {k.value for k in ScheduleKind} == {"briefing", "tool", "skill", "agent"}


def test_valid_schedule() -> None:
    s = Schedule(name="morning", kind=ScheduleKind.BRIEFING, interval_seconds=3600)
    s.validate()
    assert s.id.startswith("sch_")
    assert s.enabled is True
    assert s.last_status == "never"
    d = s.to_dict()
    assert d["kind"] == "briefing" and d["interval_seconds"] == 3600
    assert Schedule.from_dict(d).id == s.id


def test_empty_name_rejected() -> None:
    with pytest.raises(SchedulerValidationError):
        Schedule(name="  ", kind=ScheduleKind.BRIEFING, interval_seconds=3600).validate()


def test_interval_floor_and_ceiling() -> None:
    with pytest.raises(SchedulerValidationError):
        Schedule(name="x", kind=ScheduleKind.BRIEFING, interval_seconds=59).validate()
    with pytest.raises(SchedulerValidationError):
        Schedule(
            name="x",
            kind=ScheduleKind.BRIEFING,
            interval_seconds=limits.MAX_INTERVAL_SECONDS_CEILING + 1,
        ).validate()


def test_tool_kind_requires_tool_id() -> None:
    with pytest.raises(SchedulerValidationError):
        Schedule(name="x", kind=ScheduleKind.TOOL, interval_seconds=3600, payload={}).validate()
    Schedule(
        name="x", kind=ScheduleKind.TOOL, interval_seconds=3600,
        payload={"tool_id": "system.info"},
    ).validate()


def test_unknown_kind_rejected() -> None:
    with pytest.raises(SchedulerValidationError):
        Schedule.from_dict({"name": "x", "kind": "nuke", "interval_seconds": 3600})


def test_skill_and_agent_payloads_validate() -> None:
    Schedule(
        name="skill watch",
        kind=ScheduleKind.SKILL,
        interval_seconds=600,
        payload={
            "skill_id": "skill_abcd",
            "params": {"root": "C:/GREATSAGE/workspaces"},
            "allowed_tools": ["filesystem.list"],
            "quiet_hours": {"start": "22:00", "end": "07:00"},
        },
    ).validate()
    Schedule(
        name="agent watch",
        kind=ScheduleKind.AGENT,
        interval_seconds=600,
        payload={
            "prompt": "check system health",
            "provider": "local",
            "model": "m",
            "max_steps": 4,
            "allowed_tools": ["system.info"],
        },
    ).validate()


@pytest.mark.parametrize(
    "kind,payload",
    [
        (ScheduleKind.AGENT, {}),
        (ScheduleKind.AGENT, {"prompt": "   "}),
        (ScheduleKind.AGENT, {"prompt": "x" * 2001}),
        (ScheduleKind.AGENT, {"prompt": "ok", "max_steps": 0}),
        (ScheduleKind.AGENT, {"prompt": "ok", "max_steps": 26}),
        (ScheduleKind.AGENT, {"prompt": "ok", "max_steps": True}),
        (ScheduleKind.AGENT, {"prompt": "ok", "allowed_tools": []}),
        (ScheduleKind.AGENT, {"prompt": "ok", "allowed_tools": ["x"] * 51}),
        (ScheduleKind.AGENT, {"prompt": "ok", "allowed_tools": "system.info"}),
        (ScheduleKind.AGENT, {"prompt": "ok", "approved": True}),
        (ScheduleKind.SKILL, {}),
        (ScheduleKind.SKILL, {"skill_id": "  "}),
        (ScheduleKind.SKILL, {"skill_id": "skill_abcd", "params": []}),
        (ScheduleKind.SKILL, {"skill_id": "skill_abcd", "approval": "standing"}),
        (ScheduleKind.SKILL, {"skill_id": "skill_abcd", "allowed_tools": [""]}),
        (ScheduleKind.BRIEFING, {"quiet_hours": {"start": "25:00", "end": "07:00"}}),
        (ScheduleKind.BRIEFING, {"quiet_hours": {"start": "07:00", "end": "07:00"}}),
        (ScheduleKind.BRIEFING, {"quiet_hours": {"start": "22:00"}}),
        (ScheduleKind.BRIEFING, {"quiet_hours": "22:00-07:00"}),
        (ScheduleKind.BRIEFING, {"unserializable": {1, 2}}),
    ],
)
def test_watch_payload_validation_rejects_invalid(
    kind: ScheduleKind, payload: dict
) -> None:
    with pytest.raises(SchedulerValidationError):
        Schedule(name="bad", kind=kind, interval_seconds=600, payload=payload).validate()


def test_limits_defaults_and_ceilings() -> None:
    assert limits.MAX_SCHEDULES_DEFAULT == 50
    assert limits.MAX_SCHEDULES_CEILING == 200
    assert limits.MIN_INTERVAL_SECONDS == 60
    with pytest.raises(ValueError):
        limits.check_bounded("scheduler.max_schedules", 201, limits.MAX_SCHEDULES_CEILING)
