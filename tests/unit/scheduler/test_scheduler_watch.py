"""Scheduler standing-watch tests: quiet hours, skill + agent handlers."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from greatsage.agent.models import AgentState
from greatsage.configuration.loader import load_config
from greatsage.scheduler.handlers import make_agent_handler, make_skill_handler
from greatsage.scheduler.models import Schedule, ScheduleKind
from greatsage.scheduler.service import SchedulerService
from greatsage.task.models import TaskState
from greatsage.tools.approval import DeterministicApprovalProvider
from greatsage.tools.models import ApprovalOutcome


def _service(tmp_path: Path) -> SchedulerService:
    d = tmp_path.as_posix()
    cfg = tmp_path / "sched.yaml"
    cfg.write_text(
        f"""
core:
  timezone: "UTC"
scheduler:
  enabled: true
  max_schedules: 50
  database_path: "{d}/sched.db"
""",
        encoding="utf-8",
    )
    service = SchedulerService()
    service.start(load_config(cfg).config)
    return service


def _force_due(service: SchedulerService, schedule_id: str, at: datetime) -> None:
    repo = service._repository
    assert repo is not None
    item = repo.get(schedule_id)
    assert item is not None
    repo.save(
        Schedule(
            id=item.id,
            name=item.name,
            kind=item.kind,
            interval_seconds=item.interval_seconds,
            payload=item.payload,
            enabled=item.enabled,
            created_at=item.created_at,
            last_run_at=item.last_run_at,
            next_run_at=at,
            last_status=item.last_status,
            last_summary=item.last_summary,
        )
    )


def test_quiet_hours_skip_and_resume(tmp_path: Path) -> None:
    service = _service(tmp_path)
    calls: list[str] = []
    try:
        service.register_handler(
            "briefing", lambda schedule: (calls.append(schedule.id) or True, "ok")
        )
        data = service.add(
            name="nightly",
            kind="briefing",
            interval_seconds=3600,
            payload={"quiet_hours": {"start": "22:00", "end": "07:00"}},
        )
        _force_due(service, data["id"], datetime(2026, 1, 1, 0, 0, tzinfo=UTC))

        out = service.tick(now=datetime(2026, 1, 1, 23, 0, tzinfo=UTC))
        assert out["ran_count"] == 0
        assert out["skipped_count"] == 1
        assert out["skipped"][0]["reason"] == "quiet_hours"
        assert calls == []
        repo = service._repository
        assert repo is not None
        stored = repo.get(data["id"])
        assert stored is not None and stored.last_status == "never"

        out = service.tick(now=datetime(2026, 1, 2, 6, 59, tzinfo=UTC))
        assert out["ran_count"] == 0 and out["skipped_count"] == 1
        assert calls == []

        out = service.tick(now=datetime(2026, 1, 2, 7, 0, tzinfo=UTC))
        assert out["ran_count"] == 1 and out["skipped_count"] == 0
        assert calls == [data["id"]]
    finally:
        service.shutdown()


def test_quiet_hours_non_wrapping_window(tmp_path: Path) -> None:
    service = _service(tmp_path)
    calls: list[str] = []
    try:
        service.register_handler(
            "briefing", lambda schedule: (calls.append(schedule.id) or True, "ok")
        )
        data = service.add(
            name="lunch",
            kind="briefing",
            interval_seconds=3600,
            payload={"quiet_hours": {"start": "12:00", "end": "14:00"}},
        )
        _force_due(service, data["id"], datetime(2026, 1, 1, 0, 0, tzinfo=UTC))
        assert service.tick(now=datetime(2026, 1, 1, 12, 0, tzinfo=UTC))["skipped_count"] == 1
        assert service.tick(now=datetime(2026, 1, 1, 13, 59, tzinfo=UTC))["skipped_count"] == 1
        out = service.tick(now=datetime(2026, 1, 1, 14, 0, tzinfo=UTC))
        assert out["ran_count"] == 1 and calls == [data["id"]]
    finally:
        service.shutdown()


class _FakeSkills:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], bool]] = []
        self.needed: tuple[str, ...] = ("filesystem.list",)
        self.report: Any = SimpleNamespace(
            state=TaskState.COMPLETED,
            completed_steps=1,
            total_steps=1,
            task_id="skilltask_1",
        )
        self.raise_exc: Exception | None = None

    def allowed_tool_ids(self, skill_id: str) -> tuple[str, ...]:
        return self.needed

    def run(self, skill_id: str, params: dict[str, Any], *, approved: bool = False) -> Any:
        self.calls.append((skill_id, dict(params), approved))
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.report


def test_skill_handler_runs_through_service_without_approval() -> None:
    skills = _FakeSkills()
    handler = make_skill_handler(skills)
    schedule = Schedule(
        name="skill watch",
        kind=ScheduleKind.SKILL,
        interval_seconds=600,
        payload={
            "skill_id": "skill_watch",
            "params": {"root": "C:/GREATSAGE/workspaces"},
            "allowed_tools": ["filesystem.list"],
        },
    )
    ok, summary = handler(schedule)
    assert ok is True
    assert skills.calls == [
        ("skill_watch", {"root": "C:/GREATSAGE/workspaces"}, False)
    ]
    assert "completed" in summary and "skilltask_1" in summary
    assert "C:/GREATSAGE/workspaces" not in summary


def test_skill_handler_enforces_schedule_allowlist() -> None:
    skills = _FakeSkills()
    handler = make_skill_handler(skills)
    schedule = Schedule(
        name="skill watch",
        kind=ScheduleKind.SKILL,
        interval_seconds=600,
        payload={"skill_id": "skill_watch", "allowed_tools": ["system.info"]},
    )
    ok, summary = handler(schedule)
    assert ok is False
    assert "outside schedule allowlist" in summary
    assert "filesystem.list" in summary
    assert skills.calls == []


def test_skill_handler_failure_paths() -> None:
    skills = _FakeSkills()
    skills.report = SimpleNamespace(
        state=TaskState.FAILED, completed_steps=0, total_steps=1, task_id="t2"
    )
    handler = make_skill_handler(skills)
    schedule = Schedule(
        name="skill watch",
        kind=ScheduleKind.SKILL,
        interval_seconds=600,
        payload={"skill_id": "skill_watch"},
    )
    ok, summary = handler(schedule)
    assert ok is False and "failed" in summary
    skills.raise_exc = RuntimeError("boom")
    ok, summary = handler(schedule)
    assert ok is False and "skill run error" in summary
    bad = Schedule(
        name="skill watch",
        kind=ScheduleKind.SKILL,
        interval_seconds=600,
        payload={"skill_id": "skill_watch"},
    )
    object.__setattr__(bad, "payload", {"skill_id": "skill_watch", "params": []})
    ok, summary = handler(bad)
    assert ok is False and "params" in summary


class _FakeAgent:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.result: Any = SimpleNamespace(
            state=AgentState.COMPLETED,
            task_id="agenttask_1",
            tool_calls=2,
            failed_tool_calls=0,
        )
        self.raise_exc: Exception | None = None

    def run(self, prompt: str, **kwargs: Any) -> Any:
        self.calls.append({"prompt": prompt, **kwargs})
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.result


def test_agent_handler_fails_closed_and_passes_allowlist() -> None:
    agent = _FakeAgent()
    handler = make_agent_handler(agent)
    schedule = Schedule(
        name="agent watch",
        kind=ScheduleKind.AGENT,
        interval_seconds=600,
        payload={
            "prompt": "SECRET PROMPT TEXT check system health",
            "allowed_tools": ["system.info"],
            "max_steps": 3,
            "provider": "local",
            "model": "m",
        },
    )
    ok, summary = handler(schedule)
    assert ok is True
    assert len(agent.calls) == 1
    call = agent.calls[0]
    assert call["prompt"] == "SECRET PROMPT TEXT check system health"
    assert call["allowed_tools"] == ("system.info",)
    assert call["max_steps"] == 3
    assert call["provider"] == "local" and call["model"] == "m"
    assert call["source"] == "scheduler"
    approval = call["approval"]
    assert isinstance(approval, DeterministicApprovalProvider)
    assert approval._outcome is ApprovalOutcome.DENIED
    assert "SECRET PROMPT TEXT" not in summary
    assert "completed" in summary and "agenttask_1" in summary


def test_agent_handler_without_allowlist_and_failures() -> None:
    agent = _FakeAgent()
    handler = make_agent_handler(agent)
    schedule = Schedule(
        name="agent watch",
        kind=ScheduleKind.AGENT,
        interval_seconds=600,
        payload={"prompt": "check"},
    )
    ok, _ = handler(schedule)
    assert ok is True and agent.calls[0]["allowed_tools"] is None
    agent.result = SimpleNamespace(
        state=AgentState.FAILED, task_id="a2", tool_calls=0, failed_tool_calls=0
    )
    ok, summary = handler(schedule)
    assert ok is False and "failed" in summary
    agent.raise_exc = RuntimeError("kaput")
    ok, summary = handler(schedule)
    assert ok is False and "agent run error" in summary
