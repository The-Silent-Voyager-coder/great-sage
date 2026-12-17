"""Control-plane HTTP tests (loopback, token-gated, broker-backed)."""

from __future__ import annotations

import copy
import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from greatsage.configuration.defaults import DEFAULTS
from greatsage.configuration.validation import build_config
from greatsage.control.errors import ControlValidationError
from greatsage.control.server import ControlServer
from greatsage.control.state import ControlState
from greatsage.events.bus import EventBus
from greatsage.events.models import (
    AGENT_COMPLETED,
    AGENT_STARTED,
    AGENT_STEP_COMPLETED,
    AGENT_STEP_STARTED,
    AGENT_TOOL_CALL_COMPLETED,
    AGENT_TOOL_CALL_REQUESTED,
    Event,
)
from greatsage.exceptions import (
    DelegationValidationError,
    MemoryNotFoundError,
    MemoryValidationError,
    PlanningValidationError,
    TaskValidationError,
)
from greatsage.memory.models import (
    Memory,
    MemoryRetrieval,
    MemoryType,
    RankedMemory,
)
from greatsage.tools.models import ApprovalOutcome, ToolRequest, ToolRisk


class _FakeTool:
    name = "Execute a shell command"
    risk_level = ToolRisk.HIGH


class _FakeResult:
    def __init__(self, state: str) -> None:
        self._state = state

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": "task_control_1",
            "state": self._state,
            "provider": "fake",
            "model": "fake-model",
            "tool_calls": 1,
            "failed_tool_calls": 0 if self._state == "completed" else 1,
            "duration_ms": 1.0,
            "final_text": "finished" if self._state == "completed" else None,
            "error": None if self._state == "completed" else "approval denied",
        }


class _FakeAgent:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.cancelled = False
        self.history_runs: list[dict[str, Any]] = [
            {
                "task_id": "task_control_0",
                "session_id": "s0",
                "state": "completed",
                "source": "control",
                "steps": 2,
                "tool_calls": 1,
                "failed_tool_calls": 1,
                "duration_ms": 12.0,
                "provider": "fake",
                "model": "fake-model",
                "error": None,
                "reason": None,
                "content_length": 8,
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
                "tool_ids": ["filesystem.read"],
                "started_at": "2026-10-21T00:00:00+00:00",
                "finished_at": "2026-10-21T00:00:01+00:00",
            }
        ]

    def health(self) -> dict[str, Any]:
        return {
            "available": True,
            "status": "healthy",
            "enabled": True,
            "detail": "",
            "current": {},
            "history": {"available": True, "runs": 1},
        }

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.history_runs[:limit]

    def history_get(self, task_id: str) -> dict[str, Any] | None:
        return next(
            (run for run in self.history_runs if run["task_id"] == task_id),
            None,
        )

    def run(
        self,
        prompt: str,
        *,
        session_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        max_steps: int | None = None,
        approval: Any = None,
        source: str = "agent",
    ) -> _FakeResult:
        self.calls.append(
            {
                "prompt": prompt,
                "session_id": session_id,
                "max_steps": max_steps,
                "source": source,
            }
        )
        request = ToolRequest(
            request_id="req_control_1",
            tool_id="shell.execute",
            arguments={"command": ["python", "--version"]},
            source="ai",
            session_id=session_id,
        )
        outcome = approval.request_approval(request, _FakeTool(), "high risk")
        return _FakeResult(
            "completed" if outcome is ApprovalOutcome.APPROVED else "failed"
        )

    def cancel(self) -> None:
        self.cancelled = True


class _FakePlanning:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.plans: dict[str, dict[str, Any]] = {
            "plan_ready": {
                "id": "plan_ready",
                "goal": "inspect the workspace",
                "status": "ready",
                "workspace_root": "C:/GREATSAGE/workspaces/demo",
                "created_at": "2026-10-21T00:00:00+00:00",
                "updated_at": "2026-10-21T00:00:00+00:00",
                "steps": [
                    {
                        "id": "step_1",
                        "sequence": 1,
                        "description": "list files",
                        "tool_id": "filesystem.list",
                        "arguments": {"path": "C:/GREATSAGE/workspaces/demo"},
                        "risk_estimate": "low",
                        "acceptance_criteria": "listing returned",
                        "depends_on": [],
                    }
                ],
            },
            "plan_draft": {
                "id": "plan_draft",
                "goal": "draft plan",
                "status": "draft",
                "workspace_root": None,
                "created_at": "2026-10-21T00:00:00+00:00",
                "updated_at": "2026-10-21T00:00:00+00:00",
                "steps": [],
            },
        }
        self.approved: list[str] = []

    def list(self) -> list[dict[str, Any]]:
        return list(self.plans.values())

    def get(self, plan_id: str) -> dict[str, Any] | None:
        return self.plans.get(plan_id)

    def create_plan(
        self, goal: str, workspace: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        plan_id = f"plan_created_{len(self.created) + 1}"
        plan = {
            "id": plan_id,
            "goal": goal,
            "status": "draft",
            "workspace_id": workspace.get("id") if workspace else None,
            "workspace_root": workspace.get("root") if workspace else None,
            "created_at": "2026-10-21T00:00:00+00:00",
            "updated_at": "2026-10-21T00:00:00+00:00",
            "steps": [
                {
                    "id": "step_1",
                    "sequence": 1,
                    "description": "list files",
                    "tool_id": "filesystem.list",
                    "arguments": {"path": workspace.get("root") if workspace else "."},
                    "risk_estimate": "low",
                    "acceptance_criteria": "listing returned",
                    "depends_on": [],
                }
            ],
        }
        self.created.append({"goal": goal, "workspace": workspace})
        self.plans[plan_id] = plan
        return plan

    def approve(self, plan_id: str) -> dict[str, Any]:
        plan = self.plans.get(plan_id)
        if plan is None:
            raise PlanningValidationError(f"plan not found: {plan_id}")
        if plan["status"] != "draft":
            raise PlanningValidationError("only draft plans can be approved")
        approved = dict(plan, status="ready")
        self.plans[plan_id] = approved
        self.approved.append(plan_id)
        return approved

    def health(self) -> dict[str, Any]:
        return {"available": True, "status": "healthy", "detail": ""}


class _FakeTaskReport:
    def __init__(self, task_id: str, plan_id: str) -> None:
        self.task_id = task_id
        self.plan_id = plan_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "plan_id": self.plan_id,
            "state": "completed",
            "goal": "inspect the workspace",
            "total_steps": 1,
            "completed_steps": 1,
            "failed_steps": 0,
            "duration_ms": 1.0,
            "step_results": [
                {
                    "step_id": "step_1",
                    "sequence": 1,
                    "tool_id": "filesystem.list",
                    "success": True,
                    "output": {"secret": "sk-ABCDEFGHIJKLMNOP"},
                    "error": None,
                    "duration_ms": 0.5,
                    "artifacts": [],
                }
            ],
            "artifacts": [],
            "summary": "task completed: 1/1 steps completed",
        }


class _FakeTask:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.resume_calls: list[dict[str, Any]] = []
        self.cancelled: list[str] = []
        self.tasks: dict[str, dict[str, Any]] = {
            "task_1": {
                "id": "task_1",
                "plan_id": "plan_ready",
                "goal": "inspect the workspace",
                "state": "failed",
                "current_step": 1,
                "total_steps": 1,
                "completed_steps": 0,
                "failed_steps": 1,
                "created_at": "2026-10-21T00:00:00+00:00",
                "updated_at": "2026-10-21T00:00:00+00:00",
                "completed_at": None,
                "error": "step failed",
                "step_results": [
                    {
                        "step_id": "step_1",
                        "sequence": 1,
                        "tool_id": "filesystem.list",
                        "success": False,
                        "error": "step failed",
                        "duration_ms": 3.5,
                        "artifacts": [],
                    }
                ],
            },
            "task_2": {
                "id": "task_2",
                "plan_id": "plan_ready",
                "goal": "retry the workspace read",
                "state": "failed",
                "current_step": 1,
                "total_steps": 1,
                "completed_steps": 0,
                "failed_steps": 1,
                "created_at": "2026-10-21T00:00:00+00:00",
                "updated_at": "2026-10-21T00:00:00+00:00",
                "completed_at": None,
                "error": "step failed",
                "step_results": [],
            },
        }

    def run(
        self, plan: str, task_id: str | None = None, *, approved: bool = False
    ) -> _FakeTaskReport:
        task_id = task_id or "task_default"
        self.calls.append({"plan": plan, "task_id": task_id, "approved": approved})
        self.tasks[task_id] = {
            "id": task_id,
            "plan_id": plan,
            "goal": "inspect the workspace",
            "state": "completed",
            "current_step": 1,
            "total_steps": 1,
            "completed_steps": 1,
            "failed_steps": 0,
            "created_at": "2026-10-21T00:00:00+00:00",
            "updated_at": "2026-10-21T00:00:00+00:00",
            "completed_at": "2026-10-21T00:00:01+00:00",
            "error": None,
            "step_results": [],
        }
        return _FakeTaskReport(task_id, plan)

    def resume(self, task_id: str, *, approved: bool = False) -> _FakeTaskReport:
        if task_id not in self.tasks:
            raise TaskValidationError(f"unknown task: {task_id}")
        self.resume_calls.append({"task_id": task_id, "approved": approved})
        return _FakeTaskReport(task_id, self.tasks[task_id]["plan_id"])

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        return list(self.tasks.values())[:limit]

    def get(self, task_id: str) -> dict[str, Any]:
        task = self.tasks.get(task_id)
        if task is None:
            raise TaskValidationError(f"unknown task: {task_id}")
        return task

    def cancel(self, task_id: str) -> dict[str, Any]:
        if task_id not in self.tasks:
            raise TaskValidationError(f"unknown task: {task_id}")
        self.cancelled.append(task_id)
        return {"task_id": task_id, "cancelling": True}

    def health(self) -> dict[str, Any]:
        return {"available": True, "status": "healthy", "detail": ""}


_FAKE_NOW = datetime(2026, 10, 21, tzinfo=UTC)
_UNSET = object()


def _make_memory(
    memory_id: str,
    content: Any,
    *,
    memory_type: MemoryType = MemoryType.LONG_TERM,
    source: str = "dashboard",
    provenance: str = "user_explicit",
    confidence: float = 0.8,
    session_id: str | None = None,
) -> Memory:
    return Memory(
        id=memory_id,
        memory_type=memory_type,
        content=content,
        source=source,
        provenance=provenance,
        confidence=confidence,
        created_at=_FAKE_NOW,
        updated_at=_FAKE_NOW,
        session_id=session_id,
    )


class _FakeMemory:
    def __init__(self) -> None:
        self.items: dict[str, Memory] = {
            "mem_1": _make_memory(
                "mem_1", "user prefers dark mode", source="user"
            )
        }
        self.added: list[Memory] = []
        self.updated: list[Memory] = []
        self.deleted: list[str] = []
        self.reindex_calls: list[int] = []
        self.reindex_error: Exception | None = None

    def stats(self) -> dict[str, Any]:
        return {
            "total": 3,
            "by_type": {"long_term": 2, "episodic": 1},
            "expired": 0,
            "deleted": 0,
            "fts_enabled": True,
            "schema_version": 4,
        }

    def retrieve(
        self,
        query: str | None = None,
        *,
        memory_type: MemoryType | None = None,
        source: str | None = None,
        provenance: str | None = None,
        minimum_confidence: float | None = None,
        session_id: str | None = None,
        include_expired: bool = False,
        include_deleted: bool = False,
        limit: int | None = None,
        offset: int = 0,
        semantic: bool = False,
    ) -> MemoryRetrieval:
        matches = []
        for memory in self.items.values():
            if memory_type is not None and memory.memory_type is not memory_type:
                continue
            if source and memory.source != source:
                continue
            if provenance and memory.provenance != provenance:
                continue
            if minimum_confidence is not None and memory.confidence < minimum_confidence:
                continue
            if query and str(query).lower() not in str(memory.content).lower():
                continue
            matches.append(memory)
        total = len(matches)
        sliced = matches[offset : offset + limit] if limit is not None else matches[offset:]
        reason = f"query match: {query}" if query else "listed"
        return MemoryRetrieval(
            items=[RankedMemory(memory, 0.9, reason) for memory in sliced],
            total=total,
        )

    def get(
        self,
        memory_id: str,
        *,
        include_expired: bool = False,
        include_deleted: bool = False,
    ) -> Memory | None:
        return self.items.get(memory_id)

    def remember(
        self,
        content: Any,
        *,
        memory_type: MemoryType = MemoryType.LONG_TERM,
        source: str = "dashboard",
        provenance: str = "user_explicit",
        confidence: float | None = None,
        expires_at: Any = None,
        metadata: Any = None,
        session_id: str | None = None,
    ) -> Memory:
        memory = _make_memory(
            f"mem_{len(self.items) + 1}",
            content,
            memory_type=memory_type,
            source=source,
            provenance=provenance,
            confidence=0.8 if confidence is None else confidence,
            session_id=session_id,
        )
        self.items[memory.id] = memory
        self.added.append(memory)
        return memory

    def update(
        self,
        memory_id: str,
        *,
        content: Any = _UNSET,
        confidence: Any = _UNSET,
        expires_at: Any = _UNSET,
        metadata: Any = _UNSET,
    ) -> Memory:
        memory = self.items.get(memory_id)
        if memory is None:
            raise MemoryNotFoundError(f"memory not found: {memory_id}")
        changes: dict[str, Any] = {}
        if content is not _UNSET:
            changes["content"] = content
        if confidence is not _UNSET:
            changes["confidence"] = confidence
        if expires_at is not _UNSET:
            changes["expires_at"] = expires_at
        updated = replace(memory, updated_at=datetime.now(UTC), **changes)
        self.items[memory_id] = updated
        self.updated.append(updated)
        return updated

    def forget(self, memory_id: str) -> None:
        if memory_id not in self.items:
            raise MemoryNotFoundError(f"memory not found: {memory_id}")
        del self.items[memory_id]
        self.deleted.append(memory_id)

    def reindex_embeddings(self, limit: int = 500) -> dict[str, Any]:
        self.reindex_calls.append(limit)
        if self.reindex_error is not None:
            raise self.reindex_error
        return {
            "model": "nomic-embed-text",
            "embedded": 2,
            "failed": 0,
            "skipped": 0,
        }


class _FakeWorkspace:
    def __init__(self) -> None:
        self.scanned: list[str] = []
        self.workspaces: list[dict[str, Any]] = [
            {
                "id": "ws_1",
                "name": "demo",
                "root": "C:/GREATSAGE/workspaces/demo",
                "project_type": "python",
                "entry_points": [{"path": "main.py", "kind": "entry"}],
                "structure": {"total_files": 5, "total_dirs": 2},
                "scanned_at": "2026-10-21T00:00:00+00:00",
            }
        ]

    def list(self) -> list[dict[str, Any]]:
        return list(self.workspaces)

    def info(
        self, workspace_id: str | None = None, root: str | None = None
    ) -> dict[str, Any] | None:
        for item in self.workspaces:
            if workspace_id and item["id"] == workspace_id:
                return item
            if root and item["root"] == root:
                return item
        return None

    def scan(self, path: str) -> dict[str, Any]:
        self.scanned.append(str(path))
        workspace = {
            "id": f"ws_{len(self.workspaces) + 1}",
            "name": str(path).rstrip("/").rsplit("/", 1)[-1],
            "root": str(path),
            "project_type": "generic",
            "entry_points": [],
            "structure": {"total_files": 0, "total_dirs": 0},
            "scanned_at": "2026-10-21T00:00:00+00:00",
        }
        self.workspaces.append(workspace)
        return workspace


class _FakeDelegation:
    def list_tasks(self, limit: int = 5) -> list[dict[str, Any]]:
        return [
            {
                "task_id": "del_1",
                "state": "completed",
                "provider": "opencode",
                "elapsed_ms": 1200.0,
                "files_changed": 2,
            }
        ][:limit]

    def health(self) -> dict[str, Any]:
        return {
            "available": True,
            "status": "healthy",
            "enabled": True,
            "detail": "delegation ready (provider<=opencode)",
        }

    def cancel(self, task_id: str) -> dict[str, Any]:
        if task_id != "del_running":
            raise DelegationValidationError(
                f"unknown delegation task: {task_id}"
            )
        return {"task_id": task_id, "state": "running", "cancelling": True}


class _FakeScheduler:
    def __init__(self) -> None:
        self.tick_calls = 0

    def health(self) -> dict[str, Any]:
        return {
            "available": True,
            "status": "healthy",
            "enabled": True,
            "detail": "scheduler ready (manual ticks, no daemon)",
        }

    def list(self) -> list[dict[str, Any]]:
        return [
            {
                "id": "sch_1",
                "name": "Morning briefing",
                "kind": "briefing",
                "interval_seconds": 3600,
                "next_run_at": "2026-12-11T12:00:00+00:00",
                "last_status": "never",
                "last_summary": "",
            }
        ]

    def tick(self) -> dict[str, Any]:
        self.tick_calls += 1
        return {
            "ran": [{"schedule_id": "sch_1", "name": "Morning briefing", "ok": True}],
            "ran_count": 1,
        }


class _FakeTelegram:
    def health(self) -> dict[str, Any]:
        return {
            "available": False,
            "status": "disabled",
            "enabled": False,
            "detail": "telegram subsystem disabled by configuration",
            "allowed_chats": 0,
        }


class _TimelineResult(_FakeResult):
    def to_dict(self) -> dict[str, Any]:
        data = super().to_dict()
        data["task_id"] = "task_timeline"
        return data


class _PublishingAgent(_FakeAgent):
    """Publishes the same AGENT_* sequence the orchestrator emits."""

    def __init__(self, bus: EventBus) -> None:
        super().__init__()
        self.bus = bus

    def run(self, prompt: str, **kwargs: Any) -> _FakeResult:
        task_id = "task_timeline"
        for event in (
            Event(
                type=AGENT_STARTED,
                source="agent",
                task_id=task_id,
                payload={"provider": "fake", "prompt_chars": len(prompt)},
            ),
            Event(
                type=AGENT_STEP_STARTED,
                source="agent",
                task_id=task_id,
                payload={"step": 1},
            ),
            Event(
                type=AGENT_TOOL_CALL_REQUESTED,
                source="agent",
                task_id=task_id,
                payload={"step": 1, "sequence": 0, "tool_id": "system.info",
                         "request_id": "req_timeline"},
            ),
            Event(
                type=AGENT_TOOL_CALL_COMPLETED,
                source="agent",
                task_id=task_id,
                payload={"step": 1, "sequence": 0, "tool_id": "system.info",
                         "success": True, "duration_ms": 4.0},
            ),
            Event(
                type=AGENT_STEP_COMPLETED,
                source="agent",
                task_id=task_id,
                payload={"step": 1, "state": "processing_result", "tool_calls": 1},
            ),
            Event(
                type=AGENT_COMPLETED,
                source="agent",
                task_id=task_id,
                payload={"steps": 1, "tool_calls": 1, "duration_ms": 9.0,
                         "content_length": 12},
            ),
        ):
            self.bus.publish_nowait(event)
        return _TimelineResult("completed")


class _FloodAgent(_FakeAgent):
    def __init__(self, bus: EventBus) -> None:
        super().__init__()
        self.bus = bus

    def run(self, prompt: str, **kwargs: Any) -> _FakeResult:
        for step in range(1, 251):
            self.bus.publish_nowait(
                Event(
                    type=AGENT_STEP_STARTED,
                    source="agent",
                    task_id="task_timeline",
                    payload={"step": step},
                )
            )
        return _TimelineResult("completed")


class _FakeProviderCapabilities:
    model_ids = ("llama3:8b",)


class _FakeProvider:
    def capabilities(self) -> Any:
        return _FakeProviderCapabilities()


class _FakeProviderRegistry:
    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {
            "local": {
                "class": "OllamaProvider",
                "state": "ready",
                "detail": None,
                "capabilities": ["local", "text_generation"],
            }
        }

    def get(self, provider_id: str) -> Any:
        return _FakeProvider()


class _FakeIntelligence:
    def __init__(self) -> None:
        self.registry = _FakeProviderRegistry()


class _ChatIntelligence(_FakeIntelligence):
    def __init__(self, reply: str = "Hello from Sage.") -> None:
        super().__init__()
        self.reply = reply
        self.error: Exception | None = None
        self.gate: tuple[threading.Event, threading.Event] | None = None
        self.calls: list[Any] = []

    def generate(self, request: Any) -> Any:
        self.calls.append(request)
        if self.gate is not None:
            started, release = self.gate
            started.set()
            release.wait(timeout=5)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(content=self.reply)


class _FakeToolRegistry:
    _TOOLS = {
        "system.info": ("System information", "safe", "system"),
        "filesystem.read": ("Read a text file", "low", "filesystem"),
    }

    def list_ids(self) -> tuple[str, ...]:
        return tuple(self._TOOLS)

    def describe(self, tool_id: str) -> dict[str, Any]:
        name, risk, category = self._TOOLS[tool_id]
        return {
            "id": tool_id,
            "name": name,
            "description": name + ".",
            "risk_level": risk,
            "category": category,
            "capabilities": ["inspect"],
        }


class _FakeTools:
    def registry(self) -> _FakeToolRegistry:
        return _FakeToolRegistry()


class _FakeRuntime:
    def __init__(self) -> None:
        self.agent = _FakeAgent()
        self.planning = _FakePlanning()
        self.task = _FakeTask()
        self.memory = _FakeMemory()
        self.workspace = _FakeWorkspace()
        self.delegation = _FakeDelegation()
        self.tools = _FakeTools()
        self.intelligence = _FakeIntelligence()
        self.scheduler = _FakeScheduler()
        self.telegram = _FakeTelegram()
        self.config = SimpleNamespace(
            agent=SimpleNamespace(max_wall_time_seconds=10.0)
        )

    def health_report(self) -> list[Any]:
        return []

    def overall_health(self) -> Any:
        return SimpleNamespace(value="healthy")


@pytest.fixture()
def control_server() -> Any:
    runtime = _FakeRuntime()
    server = ControlServer(runtime, host="127.0.0.1", port=0, token="test-token")
    thread = threading.Thread(target=server.serve_forever, name="control-test", daemon=True)
    thread.start()
    try:
        yield server, runtime
    finally:
        server.stop()
        thread.join(timeout=2)


def _request(
    server: ControlServer,
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    token: str | None = "test-token",
    host: str | None = None,
) -> tuple[int, bytes]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["X-GreatSage-Token"] = token
    if host is not None:
        headers["Host"] = host
    request = urllib.request.Request(
        server.url.rstrip("/") + path, data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _wait_for(predicate: Any, timeout: float = 5.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("condition did not become true")


def test_live_agent_timeline_records_metadata_only() -> None:
    runtime = _FakeRuntime()
    bus = EventBus()
    runtime.bus = bus
    runtime.agent = _PublishingAgent(bus)
    state = ControlState(runtime, token="test-token")
    try:
        state.start_agent("inspect the machine")
        _wait_for(lambda: not state.run_snapshot()["active"])
        run = state.run_snapshot()
        timeline = run["timeline"]
        assert [entry["event"] for entry in timeline] == [
            AGENT_STARTED,
            AGENT_STEP_STARTED,
            AGENT_TOOL_CALL_REQUESTED,
            AGENT_TOOL_CALL_COMPLETED,
            AGENT_STEP_COMPLETED,
            AGENT_COMPLETED,
        ]
        assert timeline[0]["provider"] == "fake"
        assert timeline[3]["success"] is True
        assert all("prompt" not in entry and "arguments" not in entry for entry in timeline)
        assert all(entry["seq"] == index for index, entry in enumerate(timeline, 1))
        assert bus.subscriber_count == 10
    finally:
        state.close()
    assert bus.subscriber_count == 0


def test_live_agent_timeline_is_bounded() -> None:
    runtime = _FakeRuntime()
    bus = EventBus()
    runtime.bus = bus
    runtime.agent = _FloodAgent(bus)
    state = ControlState(runtime, token="test-token")
    try:
        state.start_agent("flood the timeline")
        _wait_for(lambda: not state.run_snapshot()["active"])
        timeline = state.run_snapshot()["timeline"]
        assert len(timeline) == 200
        assert timeline[0]["seq"] == 51
        assert timeline[-1]["seq"] == 250
        assert timeline[-1]["step"] == 250
    finally:
        state.close()


def test_control_page_and_token_gate(control_server: Any) -> None:
    server, _ = control_server
    status, body = _request(server, "GET", "/", token=None)
    assert status == 200
    assert b"greatsage-token" in body
    assert b"test-token" in body
    assert b"Overview" in body
    assert b"Plans" in body
    assert b"Tasks" in body
    assert b"Memory" in body
    assert b"Recent agent runs" in body
    assert b'id="view-overview"' in body

    status, _ = _request(server, "GET", "/api/state", token=None)
    assert status == 403
    status, _ = _request(server, "GET", "/api/plans", token=None)
    assert status == 403
    status, _ = _request(server, "GET", "/api/runs", token=None)
    assert status == 403
    status, _ = _request(
        server, "GET", "/", token=None, host="attacker.example"
    )
    assert status == 403
    # A non-ASCII header must be a clean 403, never a handler-thread crash.
    status, body = _request(server, "GET", "/api/state", token="café")
    assert status == 403
    assert b"forbidden" in body

    status, body = _request(server, "GET", "/api/state")
    assert status == 200
    state = json.loads(body)
    assert state["status"]["overall"] == "HEALTHY"
    assert state["run"]["active"] is False
    assert {plan["id"] for plan in state["plans"]} == {"plan_ready", "plan_draft"}
    assert state["tasks"][0]["id"] == "task_1"
    assert state["runs"][0]["task_id"] == "task_control_0"
    assert state["planning"]["available"] is True
    assert state["task"]["available"] is True
    hud = state["hud"]["sections"]
    assert hud["memory"]["available"] is True
    assert hud["memory"]["data"]["total"] == 3
    assert hud["workspace"]["available"] is True
    assert hud["workspace"]["data"]["count"] == 1
    assert hud["delegation"]["available"] is True
    assert hud["delegation"]["data"]["count"] == 1


def test_memory_list_hides_content_and_filters(control_server: Any) -> None:
    server, _ = control_server
    status, body = _request(server, "GET", "/api/memories")
    assert status == 200
    data = json.loads(body)
    assert data["total"] == 1
    item = data["items"][0]
    assert item["id"] == "mem_1"
    assert item["type"] == "long_term"
    assert "content" not in item

    status, body = _request(server, "GET", "/api/memories?query=dark")
    assert status == 200
    assert json.loads(body)["total"] == 1

    status, body = _request(server, "GET", "/api/memories?query=absent")
    assert status == 200
    assert json.loads(body)["total"] == 0

    status, body = _request(server, "GET", "/api/memories?type=bogus")
    assert status == 400
    status, body = _request(server, "GET", "/api/memories?limit=0")
    assert status == 400


def test_memory_detail_reveals_content_only_on_request(control_server: Any) -> None:
    server, _ = control_server
    status, body = _request(server, "GET", "/api/memories/mem_1")
    assert status == 200
    memory = json.loads(body)["memory"]
    assert "content" not in memory
    assert memory["source"] == "user"

    status, body = _request(server, "GET", "/api/memories/mem_1?reveal=1")
    assert status == 200
    memory = json.loads(body)["memory"]
    assert memory["content"] == "user prefers dark mode"

    status, _ = _request(server, "GET", "/api/memories/mem_missing")
    assert status == 404


def test_memory_add_update_delete_requires_confirmation(control_server: Any) -> None:
    server, runtime = control_server
    status, body = _request(
        server,
        "POST",
        "/api/memories",
        payload={
            "content": "prefers concise answers",
            "type": "long_term",
            "confidence": 0.9,
        },
    )
    assert status == 201
    created = json.loads(body)["memory"]
    assert "content" not in created
    assert runtime.memory.added[0].content == "prefers concise answers"

    memory_id = created["id"]
    status, _ = _request(
        server,
        "POST",
        f"/api/memories/{memory_id}/update",
        payload={"content": "updated text"},
    )
    assert status == 200
    assert runtime.memory.items[memory_id].content == "updated text"

    status, _ = _request(
        server, "POST", f"/api/memories/{memory_id}/delete", payload={}
    )
    assert status == 400
    assert memory_id in runtime.memory.items

    status, body = _request(
        server,
        "POST",
        f"/api/memories/{memory_id}/delete",
        payload={"confirm": True},
    )
    assert status == 200
    assert json.loads(body)["deleted"] == memory_id
    assert memory_id not in runtime.memory.items

    status, _ = _request(server, "POST", "/api/memories", payload={"content": ""})
    assert status == 400
    status, _ = _request(
        server,
        "POST",
        "/api/memories",
        payload={"content": "x", "expires_at": "not-a-date"},
    )
    assert status == 400


def test_memory_reindex_requires_confirmation_and_reports_counts(
    control_server: Any,
) -> None:
    server, runtime = control_server
    status, _ = _request(server, "POST", "/api/memories/reindex", payload={})
    assert status == 400
    assert runtime.memory.reindex_calls == []

    status, body = _request(
        server,
        "POST",
        "/api/memories/reindex",
        payload={"confirm": True, "limit": 10},
    )
    assert status == 200
    assert json.loads(body) == {
        "model": "nomic-embed-text",
        "embedded": 2,
        "failed": 0,
        "skipped": 0,
    }
    assert runtime.memory.reindex_calls == [10]

    status, _ = _request(
        server,
        "POST",
        "/api/memories/reindex",
        payload={"confirm": True, "limit": 0},
    )
    assert status == 400

    runtime.memory.reindex_error = MemoryValidationError(
        "semantic recall needs memory.embeddings_enabled=true"
    )
    status, body = _request(
        server,
        "POST",
        "/api/memories/reindex",
        payload={"confirm": True},
    )
    assert status == 400
    assert "embeddings_enabled" in json.loads(body)["error"]
    assert runtime.memory.reindex_calls[-1] == 50


def test_overview_sections_degrade_without_crashing() -> None:
    runtime = _FakeRuntime()
    del runtime.memory
    del runtime.workspace
    del runtime.delegation
    state = ControlState(runtime, token="test-token").snapshot()
    sections = state["hud"]["sections"]
    assert sections["memory"]["available"] is False
    assert sections["workspace"]["available"] is False
    assert sections["delegation"]["available"] is False
    assert state["status"]["overall"] == "HEALTHY"


def test_agent_run_history_views(control_server: Any) -> None:
    server, _ = control_server
    status, body = _request(server, "GET", "/api/runs")
    assert status == 200
    runs = json.loads(body)["runs"]
    assert runs[0]["task_id"] == "task_control_0"
    assert runs[0]["source"] == "control"
    assert runs[0]["failed_tool_calls"] == 1
    assert runs[0]["prompt_tokens"] == 10
    assert runs[0]["completion_tokens"] == 5
    assert runs[0]["total_tokens"] == 15
    assert "final_text" not in runs[0]

    status, body = _request(server, "GET", "/api/runs/task_control_0")
    assert status == 200
    run = json.loads(body)["run"]
    assert run["state"] == "completed"
    assert run["content_length"] == 8
    assert run["total_tokens"] == 15
    assert run["tool_ids"] == ["filesystem.read"]
    assert "prompt" not in run

    status, _ = _request(server, "GET", "/api/runs/missing")
    assert status == 404


def test_agent_run_pauses_then_approves(control_server: Any) -> None:
    server, runtime = control_server
    status, body = _request(
        server,
        "POST",
        "/api/agent",
        payload={"prompt": "inspect the workspace", "session_id": "s1"},
    )
    assert status == 202
    assert json.loads(body)["active"] is True

    pending = _wait_for(
        lambda: json.loads(_request(server, "GET", "/api/state")[1])["run"][
            "approvals"
        ]
    )
    assert pending[0]["request_id"] == "req_control_1"
    assert pending[0]["risk_level"] == "high"

    status, _ = _request(
        server, "POST", "/api/approvals/req_control_1/approve", payload={}
    )
    assert status == 200
    result = _wait_for(
        lambda: json.loads(_request(server, "GET", "/api/state")[1])["run"]["result"]
    )
    assert result["state"] == "completed"
    assert runtime.agent.calls[0]["session_id"] == "s1"
    stale, _ = _request(
        server, "POST", "/api/approvals/req_control_1/approve", payload={}
    )
    assert stale == 404


def test_agent_run_rejects_approval(control_server: Any) -> None:
    server, _ = control_server
    status, _ = _request(
        server,
        "POST",
        "/api/agent",
        payload={"prompt": "try a denied action"},
    )
    assert status == 202
    _wait_for(
        lambda: json.loads(_request(server, "GET", "/api/state")[1])["run"][
            "approvals"
        ]
    )
    status, _ = _request(
        server, "POST", "/api/approvals/req_control_1/reject", payload={}
    )
    assert status == 200
    result = _wait_for(
        lambda: json.loads(_request(server, "GET", "/api/state")[1])["run"]["result"]
    )
    assert result["state"] == "failed"


def test_second_run_is_rejected_while_active(control_server: Any) -> None:
    server, _ = control_server
    first, _ = _request(
        server, "POST", "/api/agent", payload={"prompt": "first"}
    )
    assert first == 202
    _wait_for(
        lambda: json.loads(_request(server, "GET", "/api/state")[1])["run"][
            "approvals"
        ]
    )
    second, body = _request(
        server, "POST", "/api/agent", payload={"prompt": "second"}
    )
    assert second == 409
    assert b"already active" in body
    _request(server, "POST", "/api/approvals/req_control_1/approve", payload={})


def test_control_rejects_non_loopback_and_bad_prompt(control_server: Any) -> None:
    server, _ = control_server
    with pytest.raises(ControlValidationError):
        ControlServer(_FakeRuntime(), host="0.0.0.0", port=0)
    status, _ = _request(server, "POST", "/api/agent", payload={"prompt": ""})
    assert status == 400
    status, _ = _request(
        server, "POST", "/api/agent", payload={"prompt": "x", "max_steps": 99}
    )
    assert status == 400
    status, _ = _request(
        server, "POST", "/api/agent", payload={"prompt": "x"}, token="wrong"
    )
    assert status == 403


def test_plan_and_task_read_views(control_server: Any) -> None:
    server, _ = control_server
    status, body = _request(server, "GET", "/api/plans")
    assert status == 200
    plans = json.loads(body)["plans"]
    assert {item["id"] for item in plans} == {"plan_ready", "plan_draft"}

    status, body = _request(server, "GET", "/api/plans/plan_ready")
    assert status == 200
    plan = json.loads(body)["plan"]
    assert plan["status"] == "ready"
    assert plan["steps"][0]["tool_id"] == "filesystem.list"
    assert "arguments_preview" in plan["steps"][0]

    status, body = _request(server, "GET", "/api/tasks")
    assert status == 200
    assert json.loads(body)["tasks"][0]["id"] == "task_1"

    status, body = _request(server, "GET", "/api/tasks/task_1")
    assert status == 200
    task = json.loads(body)["task"]
    assert task["state"] == "failed"
    assert task["error"] == "step failed"

    status, _ = _request(server, "GET", "/api/plans/missing")
    assert status == 404
    status, _ = _request(server, "GET", "/api/tasks/missing")
    assert status == 404


def test_task_detail_merges_plan_steps_into_timeline(control_server: Any) -> None:
    server, _ = control_server
    status, body = _request(server, "GET", "/api/tasks/task_1")
    assert status == 200
    task = json.loads(body)["task"]
    timeline = task["timeline"]
    assert len(timeline) == 1
    step = timeline[0]
    assert step["step_id"] == "step_1"
    assert step["description"] == "list files"
    assert step["tool_id"] == "filesystem.list"
    assert step["status"] == "failed"
    assert step["duration_ms"] == 3.5
    assert step["error"] == "step failed"
    for entry in timeline:
        assert "arguments" not in entry
        assert "output" not in entry


def test_workspace_list_and_scan(control_server: Any) -> None:
    server, runtime = control_server
    status, body = _request(server, "GET", "/api/workspaces")
    assert status == 200
    items = json.loads(body)["workspaces"]
    assert items[0]["id"] == "ws_1"
    assert items[0]["total_files"] == 5

    status, body = _request(
        server,
        "POST",
        "/api/workspaces/scan",
        payload={"root": "C:/GREATSAGE/workspaces/new"},
    )
    assert status == 200
    workspace = json.loads(body)["workspace"]
    assert workspace["root"] == "C:/GREATSAGE/workspaces/new"
    assert workspace["project_type"] == "generic"
    assert runtime.workspace.scanned == ["C:/GREATSAGE/workspaces/new"]

    status, _ = _request(
        server, "POST", "/api/workspaces/scan", payload={"root": ""}
    )
    assert status == 400


def test_workspace_list_dedupes_rescans_by_root() -> None:
    runtime = _FakeRuntime()
    newest = dict(runtime.workspace.workspaces[0], id="ws_new")
    runtime.workspace.workspaces.insert(0, newest)
    state = ControlState(runtime, token="test-token")
    try:
        items = state.list_workspaces()
    finally:
        state.close()
    assert [item["id"] for item in items] == ["ws_new"]


def test_create_plan_is_draft_and_uses_scanned_workspace(
    control_server: Any,
) -> None:
    server, runtime = control_server
    status, body = _request(
        server,
        "POST",
        "/api/plans",
        payload={"goal": "inspect the workspace", "workspace_id": "ws_1"},
    )
    assert status == 201
    plan = json.loads(body)["plan"]
    assert plan["status"] == "draft"
    assert plan["workspace_root"] == "C:/GREATSAGE/workspaces/demo"
    assert plan["step_count"] == 1
    assert runtime.planning.created[0]["workspace"]["id"] == "ws_1"

    status, _ = _request(server, "POST", "/api/plans", payload={"goal": ""})
    assert status == 400
    status, _ = _request(
        server,
        "POST",
        "/api/plans",
        payload={"goal": "x", "workspace_id": "ws_missing"},
    )
    assert status == 404
    status, _ = _request(
        server,
        "POST",
        "/api/plans",
        payload={"goal": "x", "workspace_root": "C:/GREATSAGE/workspaces/none"},
    )
    assert status == 400


def test_ready_plan_requires_explicit_approval_and_runs_through_task_service(
    control_server: Any,
) -> None:
    server, runtime = control_server
    status, _ = _request(
        server,
        "POST",
        "/api/plans/plan_ready/run",
        payload={},
    )
    assert status == 400

    status, _ = _request(
        server,
        "POST",
        "/api/plans/plan_draft/run",
        payload={"approved": True},
    )
    assert status == 400

    status, body = _request(
        server,
        "POST",
        "/api/plans/plan_ready/run",
        payload={"approved": True},
    )
    assert status == 202
    run = json.loads(body)
    assert run["kind"] == "task"
    assert run["plan_id"] == "plan_ready"
    assert run["task_id"].startswith("task_control_")

    result = _wait_for(
        lambda: json.loads(_request(server, "GET", "/api/state")[1])["run"]["result"]
    )
    assert result["state"] == "completed"
    assert result["plan_id"] == "plan_ready"
    assert "output" not in result["step_results"][0]
    assert runtime.task.calls[0]["plan"] == "plan_ready"
    assert runtime.task.calls[0]["approved"] is True


def test_draft_plan_can_be_approved_then_has_ready_status(
    control_server: Any,
) -> None:
    server, runtime = control_server
    status, _ = _request(
        server,
        "POST",
        "/api/plans/plan_draft/approve",
        payload={},
    )
    assert status == 400

    status, body = _request(
        server,
        "POST",
        "/api/plans/plan_draft/approve",
        payload={"approved": True},
    )
    assert status == 200
    assert json.loads(body)["plan"]["status"] == "ready"
    assert runtime.planning.approved == ["plan_draft"]


def test_task_cancel_and_resume_use_task_service(control_server: Any) -> None:
    server, runtime = control_server
    status, _ = _request(
        server, "POST", "/api/tasks/task_1/cancel", payload={}
    )
    assert status == 200
    assert runtime.task.cancelled == ["task_1"]

    status, _ = _request(
        server,
        "POST",
        "/api/tasks/task_2/resume",
        payload={},
    )
    assert status == 400

    status, body = _request(
        server,
        "POST",
        "/api/tasks/task_2/resume",
        payload={"approved": True},
    )
    assert status == 202
    assert json.loads(body)["kind"] == "task"
    _wait_for(lambda: runtime.task.resume_calls)
    assert runtime.task.resume_calls[0] == {
        "task_id": "task_2",
        "approved": True,
    }


def test_plan_run_reports_unavailable_task_service(control_server: Any) -> None:
    server, runtime = control_server
    runtime.task.health = lambda: {  # type: ignore[method-assign]
        "available": False,
        "status": "unavailable",
        "detail": "task subsystem disabled",
    }
    status, body = _request(
        server,
        "POST",
        "/api/plans/plan_ready/run",
        payload={"approved": True},
    )
    assert status == 503
    assert b"task subsystem disabled" in body


def test_agent_and_task_share_one_active_execution_slot(control_server: Any) -> None:
    server, _ = control_server
    status, _ = _request(
        server, "POST", "/api/agent", payload={"prompt": "hold the slot"}
    )
    assert status == 202
    _wait_for(
        lambda: json.loads(_request(server, "GET", "/api/state")[1])["run"][
            "approvals"
        ]
    )
    status, body = _request(
        server,
        "POST",
        "/api/plans/plan_ready/run",
        payload={"approved": True},
    )
    assert status == 409
    assert b"already active" in body
    _request(server, "POST", "/api/approvals/req_control_1/approve", payload={})

def _audit_file(tmp_path: Any, entries: list[dict[str, Any]]) -> Any:
    path = tmp_path / "sage-audit.log"
    path.write_text(
        "\n".join(json.dumps(entry) for entry in entries) + "\n",
        encoding="utf-8",
    )
    return path


def test_activity_feed_reads_audit_and_redacts(
    control_server: Any, tmp_path: Any
) -> None:
    server, runtime = control_server
    audit = _audit_file(
        tmp_path,
        [
            {
                "timestamp": "2026-12-11T10:00:00+00:00",
                "event": "ToolRequested",
                "source": "tools",
                "risk_level": "low",
                "payload": {"tool_id": "filesystem.read"},
            },
            {
                "timestamp": "2026-12-11T10:01:00+00:00",
                "event": "MemoryRetrieved",
                "source": "memory",
                "payload": {},
            },
            {
                "timestamp": "2026-12-11T10:02:00+00:00",
                "event": "ToolDenied",
                "source": "tools",
                "decision": "deny",
                "error": "token sk-abcdefghijklmnopqrstuvwx",
            },
        ],
    )
    runtime.config.security = SimpleNamespace(audit_log=audit)

    status, body = _request(
        server, "GET", "/api/activity?event=tool&source=tools&limit=10"
    )

    assert status == 200
    data = json.loads(body)
    assert data["available"] is True
    assert [entry["event"] for entry in data["entries"]] == [
        "ToolDenied",
        "ToolRequested",
    ]
    assert "sk-abcdefghijklmnopqrstuvwx" not in data["entries"][0]["error"]
    assert "REDACTED" in data["entries"][0]["error"]


def test_activity_reports_missing_audit_log(
    control_server: Any, tmp_path: Any
) -> None:
    server, runtime = control_server
    runtime.config.security = SimpleNamespace(audit_log=tmp_path / "missing.log")
    status, body = _request(server, "GET", "/api/activity")
    assert status == 200
    data = json.loads(body)
    assert data["available"] is False
    assert data["entries"] == []
    assert "not found" in data["detail"]


def test_logs_tail_filters_level_and_reports_raw_lines(
    control_server: Any, tmp_path: Any
) -> None:
    server, runtime = control_server
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    (logs_dir / "sage.log").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "timestamp": "2026-12-11T10:00:00+00:00",
                        "level": "INFO",
                        "logger": "greatsage.core",
                        "message": "started",
                    }
                ),
                "not json",
                json.dumps(
                    {
                        "timestamp": "2026-12-11T10:02:00+00:00",
                        "level": "WARNING",
                        "logger": "greatsage.core",
                        "message": "token sk-abcdefghijklmnopqrstuvwx",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    runtime.config.core = SimpleNamespace(logs_dir=logs_dir)

    status, body = _request(server, "GET", "/api/logs?level=warning&lines=10")
    assert status == 200
    data = json.loads(body)
    assert data["available"] is True
    assert len(data["entries"]) == 1
    assert data["entries"][0]["level"] == "WARNING"
    assert "sk-" not in data["entries"][0]["message"]

    status, body = _request(server, "GET", "/api/logs?lines=10")
    entries = json.loads(body)["entries"]
    assert len(entries) == 3
    assert entries[-1]["level"] == "INFO"
    assert any("raw" in entry for entry in entries)


def test_tools_catalog_and_recent_executions(
    control_server: Any, tmp_path: Any
) -> None:
    server, runtime = control_server
    runtime.config.security = SimpleNamespace(
        audit_log=_audit_file(
            tmp_path,
            [
                {
                    "timestamp": "2026-12-11T10:00:00+00:00",
                    "event": "ToolCompleted",
                    "source": "tools",
                    "tool_id": "system.info",
                    "risk_level": "safe",
                    "duration_ms": 12.0,
                },
                {
                    "timestamp": "2026-12-11T10:01:00+00:00",
                    "event": "MemoryCreated",
                    "source": "memory",
                },
            ],
        )
    )

    status, body = _request(server, "GET", "/api/tools")

    assert status == 200
    data = json.loads(body)
    assert data["available"] is True
    assert [tool["id"] for tool in data["tools"]] == [
        "system.info",
        "filesystem.read",
    ]
    assert [entry["event"] for entry in data["recent"]] == ["ToolCompleted"]
    assert "input_schema" not in data["tools"][0]


def test_system_view_reports_hardware_providers_and_config(
    control_server: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    from greatsage import __version__

    server, runtime = control_server
    runtime.config = build_config(copy.deepcopy(DEFAULTS))
    monkeypatch.setattr("greatsage.control.state.collect_gpu", lambda: [])

    status, body = _request(server, "GET", "/api/system")

    assert status == 200
    data = json.loads(body)
    assert data["sage_version"] == __version__
    assert data["providers"][0]["id"] == "local"
    assert data["providers"][0]["models"] == ["llama3:8b"]
    assert data["config"]["security"]["mode"] == "normal"
    assert data["config"]["memory"]["auto_save_conversations"] is False
    assert data["config"]["skills"]["enabled"] is True
    assert data["config"]["skills"]["max_steps"] == 12
    assert "api_key_env" not in json.dumps(data)

def _service_config(tmp_path: Any) -> Any:
    config = build_config(copy.deepcopy(DEFAULTS))
    return replace(config, core=replace(config.core, data_dir=tmp_path / "data"))


def test_services_view_reports_health_and_metadata(
    control_server: Any, tmp_path: Any
) -> None:
    server, runtime = control_server
    runtime.config = _service_config(tmp_path)

    status, body = _request(server, "GET", "/api/services")

    assert status == 200
    data = json.loads(body)
    assert data["voice"]["health"]["available"] is True
    assert data["voice"]["transcripts"] == []
    assert data["vision"]["health"]["available"] is True
    assert data["vision"]["captures"] == []
    assert data["delegation"]["health"]["available"] is True
    assert data["delegation"]["tasks"][0]["task_id"] == "del_1"
    assert data["scheduler"]["schedules"][0]["name"] == "Morning briefing"
    assert data["telegram"]["health"]["status"] == "disabled"


def test_voice_transcribe_and_speak_are_explicit_local_tests(
    control_server: Any, tmp_path: Any
) -> None:
    server, runtime = control_server
    runtime.config = _service_config(tmp_path)

    status, body = _request(
        server, "POST", "/api/voice/transcribe", payload={"text": "hello sage"}
    )
    assert status == 200
    transcript = json.loads(body)["transcript"]
    assert "hello sage" in transcript["text"]
    assert transcript["text_chars"] == len(transcript["text"])
    assert transcript["backend"]

    status, _ = _request(
        server, "POST", "/api/voice/transcribe", payload={"text": ""}
    )
    assert status == 400

    status, body = _request(
        server, "POST", "/api/voice/speak", payload={"text": "hello sage"}
    )
    assert status == 200
    speech = json.loads(body)["speech"]
    assert speech["size_bytes"] > 0
    assert speech["format"] == "wav"
    assert "audio" not in speech


def test_scheduler_tick_requires_explicit_confirmation(control_server: Any) -> None:
    server, runtime = control_server

    status, _ = _request(server, "POST", "/api/schedules/tick", payload={})
    assert status == 400
    assert runtime.scheduler.tick_calls == 0

    status, body = _request(
        server, "POST", "/api/schedules/tick", payload={"confirm": True}
    )
    assert status == 200
    assert json.loads(body)["ran_count"] == 1
    assert runtime.scheduler.tick_calls == 1


def test_delegation_cancel_success_and_unknown_task(control_server: Any) -> None:
    server, _ = control_server

    status, body = _request(
        server, "POST", "/api/delegation/del_running/cancel", payload={}
    )
    assert status == 200
    assert json.loads(body)["cancelling"] is True

    status, body = _request(
        server, "POST", "/api/delegation/del_missing/cancel", payload={}
    )
    assert status == 400
    assert b"unknown delegation task" in body


def test_chat_endpoints_are_token_gated_and_persist_locally(
    control_server: Any, tmp_path: Any
) -> None:
    server, runtime = control_server
    runtime.config = _service_config(tmp_path)
    intelligence = _ChatIntelligence()
    runtime.intelligence = intelligence
    memory_before = copy.deepcopy(runtime.memory.items)

    status, _ = _request(server, "GET", "/api/chat/sessions", token=None)
    assert status == 403
    status, _ = _request(
        server, "POST", "/api/chat", payload={"message": "hi"}, token=None
    )
    assert status == 403
    status, _ = _request(
        server, "GET", "/api/chat/sessions/chat_missing00001", token="wrong"
    )
    assert status == 403
    status, _ = _request(
        server, "POST", "/api/chat/clear", payload={"confirm": True}, token=None
    )
    assert status == 403
    assert intelligence.calls == []

    status, body = _request(
        server, "POST", "/api/chat", payload={"message": "Hello dashboard"}
    )
    assert status == 200
    data = json.loads(body)
    sid = data["session"]["id"]
    assert sid.startswith("chat_")
    assert data["session"]["title"] == "Hello dashboard"
    assert data["session"]["turns"] == 1
    assert [m["content"] for m in data["messages"]] == [
        "Hello dashboard",
        "Hello from Sage.",
    ]
    assert data["history_available"] is True
    request = intelligence.calls[0]
    assert request.tools is None
    assert request.metadata["source"] == "chat"
    assert request.metadata["session_id"] == sid
    assert runtime.memory.items == memory_before
    assert runtime.agent.calls == []

    status, body = _request(server, "GET", "/api/chat/sessions")
    assert status == 200
    listing = json.loads(body)
    assert listing["history_available"] is True
    assert [item["id"] for item in listing["sessions"]] == [sid]
    assert "messages" not in listing["sessions"][0]

    status, body = _request(server, "GET", f"/api/chat/sessions/{sid}")
    assert status == 200
    transcript = json.loads(body)
    assert transcript["session"]["id"] == sid
    assert [m["role"] for m in transcript["messages"]] == ["user", "assistant"]
    assert transcript["messages"][0]["content"] == "Hello dashboard"

    intelligence.reply = "Second reply."
    status, body = _request(
        server,
        "POST",
        "/api/chat",
        payload={"message": "Follow up", "session_id": sid},
    )
    assert status == 200
    second = json.loads(body)
    assert second["session"]["id"] == sid
    assert second["session"]["turns"] == 2
    assert [m["content"] for m in second["messages"]] == [
        "Hello dashboard",
        "Hello from Sage.",
        "Follow up",
        "Second reply.",
    ]
    assert [m.content for m in intelligence.calls[1].messages][-3:] == [
        "Hello dashboard",
        "Hello from Sage.",
        "Follow up",
    ]

    status, body = _request(server, "GET", "/api/state")
    assert status == 200
    assert b"Hello dashboard" not in body
    assert b"Second reply." not in body
    assert (tmp_path / "data" / "sage-chat.db").is_file()
    assert not (tmp_path / "data" / "sage-memory.db").exists()


def test_chat_validation_delete_and_clear_require_confirmation(
    control_server: Any, tmp_path: Any
) -> None:
    server, runtime = control_server
    runtime.config = _service_config(tmp_path)
    intelligence = _ChatIntelligence()
    runtime.intelligence = intelligence

    status, _ = _request(server, "POST", "/api/chat", payload={})
    assert status == 400
    status, _ = _request(server, "POST", "/api/chat", payload={"message": ""})
    assert status == 400
    status, _ = _request(
        server, "POST", "/api/chat", payload={"message": 5}
    )
    assert status == 400
    status, _ = _request(
        server,
        "POST",
        "/api/chat",
        payload={"message": "hi", "session_id": "../bad"},
    )
    assert status == 400
    status, _ = _request(
        server,
        "POST",
        "/api/chat",
        payload={"message": "hi", "session_id": "chat_missing00001"},
    )
    assert status == 404
    assert intelligence.calls == []

    status, body = _request(
        server, "POST", "/api/chat", payload={"message": "Delete me"}
    )
    assert status == 200
    sid = json.loads(body)["session"]["id"]
    status, _ = _request(server, "GET", "/api/chat/sessions/chat_missing00001")
    assert status == 404

    status, _ = _request(
        server, "POST", f"/api/chat/sessions/{sid}/delete", payload={}
    )
    assert status == 400
    status, _ = _request(
        server,
        "POST",
        f"/api/chat/sessions/{sid}/delete",
        payload={"confirm": False},
    )
    assert status == 400
    status, body = _request(
        server,
        "POST",
        f"/api/chat/sessions/{sid}/delete",
        payload={"confirm": True},
    )
    assert status == 200
    assert json.loads(body)["deleted"] == sid
    assert json.loads(body)["deleted_count"] == 1
    status, _ = _request(server, "GET", f"/api/chat/sessions/{sid}")
    assert status == 404
    status, _ = _request(
        server,
        "POST",
        f"/api/chat/sessions/{sid}/delete",
        payload={"confirm": True},
    )
    assert status == 404

    status, _ = _request(
        server, "POST", "/api/chat", payload={"message": "Another"}
    )
    assert status == 200
    status, _ = _request(server, "POST", "/api/chat/clear", payload={})
    assert status == 400
    status, body = _request(
        server, "POST", "/api/chat/clear", payload={"confirm": True}
    )
    assert status == 200
    assert json.loads(body)["cleared"] == 1
    status, body = _request(server, "GET", "/api/chat/sessions")
    assert status == 200
    assert json.loads(body)["sessions"] == []


def test_chat_busy_maps_to_409_and_unavailable_to_503(
    control_server: Any, tmp_path: Any
) -> None:
    server, runtime = control_server
    runtime.config = _service_config(tmp_path)
    intelligence = _ChatIntelligence()
    runtime.intelligence = intelligence
    status, body = _request(
        server, "POST", "/api/chat", payload={"message": "first"}
    )
    assert status == 200
    sid = json.loads(body)["session"]["id"]

    started = threading.Event()
    release = threading.Event()
    intelligence.gate = (started, release)
    outcome: list[tuple[int, bytes]] = []

    def slow_send() -> None:
        outcome.append(
            _request(
                server,
                "POST",
                "/api/chat",
                payload={"message": "slow", "session_id": sid},
            )
        )

    thread = threading.Thread(target=slow_send)
    thread.start()
    try:
        assert started.wait(timeout=3)
        status, body = _request(
            server, "POST", "/api/chat", payload={"message": "second"}
        )
        assert status == 409
        assert b"already being generated" in body
        status, body = _request(
            server,
            "POST",
            f"/api/chat/sessions/{sid}/delete",
            payload={"confirm": True},
        )
        assert status == 409
        status, body = _request(
            server, "POST", "/api/chat/clear", payload={"confirm": True}
        )
        assert status == 409
    finally:
        release.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert outcome and outcome[0][0] == 200

    runtime.intelligence = None
    status, body = _request(
        server, "POST", "/api/chat", payload={"message": "no provider"}
    )
    assert status == 503
    assert b"intelligence service is not available" in body


def test_chat_corrupt_history_reports_unavailable_without_deleting_file(
    control_server: Any, tmp_path: Any
) -> None:
    server, runtime = control_server
    runtime.config = _service_config(tmp_path)
    runtime.intelligence = _ChatIntelligence()
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    database = data_dir / "sage-chat.db"
    original = b"not sqlite" * 100
    database.write_bytes(original)

    status, body = _request(
        server, "POST", "/api/chat", payload={"message": "still works"}
    )
    assert status == 200
    data = json.loads(body)
    assert data["history_available"] is False
    assert data["history_detail"]
    assert [m["content"] for m in data["messages"]] == [
        "still works",
        "Hello from Sage.",
    ]
    status, body = _request(server, "GET", "/api/chat/sessions")
    assert status == 200
    listing = json.loads(body)
    assert listing["history_available"] is False
    assert len(listing["sessions"]) == 1
    assert database.read_bytes() == original
