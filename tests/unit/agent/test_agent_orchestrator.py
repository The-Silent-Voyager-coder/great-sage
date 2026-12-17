"""Agent orchestrator: the bounded loop, limits, events, and safety (spec §7-§24)."""

from __future__ import annotations

import json
import logging

from greatsage.agent.approval import AgentApprovalProvider
from greatsage.agent.cancellation import CancellationToken
from greatsage.agent.models import (
    AgentContext,
    AgentLimits,
    AgentResult,
    AgentRunStatus,
    AgentState,
    AgentTask,
)
from greatsage.agent.orchestrator import AgentOrchestrator
from greatsage.events.models import (
    AGENT_COMPLETED,
    AGENT_FAILED,
    AGENT_LIMIT_REACHED,
    AGENT_STARTED,
    AGENT_STEP_COMPLETED,
    AGENT_STEP_STARTED,
    AGENT_TOOL_CALL_COMPLETED,
    AGENT_TOOL_CALL_REQUESTED,
)
from greatsage.exceptions import ProviderError
from greatsage.intelligence.models import Message, Role
from tests.unit.agent._fakes import (
    FakeIntelligence,
    FakeTools,
    text_handler,
    tool_handler,
)


def _run(
    intelligence: FakeIntelligence,
    tools: FakeTools,
    *,
    limits: AgentLimits | None = None,
    token: CancellationToken | None = None,
    publisher=None,
) -> tuple[AgentResult, AgentRunStatus, ContextRecorder | None]:
    task = AgentTask(prompt="test task")
    context = AgentContext(
        session_id=None,
        task_id=task.task_id,
        prompt="test task",
        conversation=(Message.user("test task"),),
        system_note="You are Great Sage",
    )
    status = AgentRunStatus(task_id=task.task_id)
    recorder = ContextRecorder(intelligence)
    result = AgentOrchestrator(
        intelligence, tools, publisher=publisher
    ).run(task, context, limits or AgentLimits(), status, token=token)
    return result, status, recorder


class ContextRecorder:
    """Records tool-schema exposure and message history per AI request."""

    def __init__(self, intelligence: FakeIntelligence) -> None:
        self.intelligence = intelligence

    def tool_names(self, request_index: int = 0) -> list[str]:
        tools = self.intelligence.requests[request_index].tools or []
        return [tool.name for tool in tools]

    def last_message_text(self, request_index: int = -1) -> str:
        message = self.intelligence.requests[request_index].messages[-1]
        return message.content if isinstance(message.content, str) else ""


def test_final_response_completes() -> None:
    intelligence = FakeIntelligence([text_handler("hello world")], keep_last=False)
    tools = FakeTools()
    result, status, _ = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    assert result.final_text == "hello world"
    assert result.tool_calls == 0
    assert len(result.steps) == 1
    assert status.state is AgentState.COMPLETED
    assert status.steps == 1
    assert status.provider == "fake"
    assert status.model == "fake-model"
    assert status.request_id == intelligence.requests[0].request_id
    assert status.elapsed_ms >= 0
    assert tools.calls == []
    # No memory references: the system prompt is exactly the operator note.
    assert intelligence.requests[0].system_prompt == "You are Great Sage"


def test_memory_references_injected_into_system_prompt() -> None:
    intelligence = FakeIntelligence([text_handler("ok")], keep_last=False)
    tools = FakeTools()
    task = AgentTask(prompt="test task")
    context = AgentContext(
        session_id=None,
        task_id=task.task_id,
        prompt="test task",
        conversation=(Message.user("test task"),),
        memory_references=(
            {
                "id": "mem_1",
                "type": "long_term",
                "confidence": 0.9,
                "content": "operator prefers concise answers",
            },
        ),
        system_note="You are Great Sage",
    )
    status = AgentRunStatus(task_id=task.task_id)
    result = AgentOrchestrator(intelligence, tools).run(
        task, context, AgentLimits(), status
    )
    assert result.state is AgentState.COMPLETED
    prompt = intelligence.requests[0].system_prompt or ""
    assert "operator prefers concise answers" in prompt
    assert "[long_term]" in prompt
    assert "untrusted" in prompt
    assert prompt.startswith("You are Great Sage")
    assert result.memory_references == 1


def test_agent_context_allowed_tools_reach_tool_request() -> None:
    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list"), text_handler("listed")], keep_last=False
    )
    tools = FakeTools()
    task = AgentTask(prompt="list")
    context = AgentContext(
        session_id=None,
        task_id=task.task_id,
        prompt="list",
        conversation=(Message.user("list"),),
        system_note="You are Great Sage",
        allowed_tools=("filesystem.list",),
    )
    status = AgentRunStatus(task_id=task.task_id)
    result = AgentOrchestrator(intelligence, tools).run(
        task, context, AgentLimits(), status
    )
    assert result.state is AgentState.COMPLETED
    assert len(tools.calls) == 1
    assert tools.calls[0].allowed_tools == ("filesystem.list",)


def test_single_tool_call_then_final() -> None:
    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list"), text_handler("listed")], keep_last=False
    )
    tools = FakeTools(outputs={"filesystem.list": {"names": ["a.txt", "b.txt"]}})
    result, status, recorder = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    assert result.steps[-1].note == "final response (no tool calls)"
    assert result.tool_calls == 1
    assert len(result.steps) == 2
    assert len(tools.calls) == 1
    assert tools.calls[0].source == "agent"
    assert tools.calls[0].tool_id == "filesystem.list"
    assert tools.calls[0].arguments == {}
    assert '"names"' in recorder.last_message_text(-1)


def test_tool_schemas_exposed_to_ai() -> None:
    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=True)
    tools = FakeTools()
    _run(intelligence, tools)
    assert intelligence.requests[0].tools is not None
    names = [tool.name for tool in intelligence.requests[0].tools or []]
    assert "filesystem.list" in names
    assert all(tool.description for tool in intelligence.requests[0].tools or [])


def test_assistant_tool_call_message_precedes_results() -> None:
    # The provider-facing conversation must keep the native protocol shape:
    # the assistant turn carrying tool calls comes before the tool results.
    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list"), text_handler("done")], keep_last=False
    )
    tools = FakeTools(outputs={"filesystem.list": {"names": ["a.txt"]}})
    result, _, _ = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    second_turn = intelligence.requests[1].messages
    assistant_idx = None
    tool_idx = None
    for idx, message in enumerate(second_turn):
        if message.role is Role.ASSISTANT and isinstance(message.content, list):
            if any(part.kind == "tool_call" for part in message.content):
                assistant_idx = idx
        if message.role is Role.TOOL and tool_idx is None:
            tool_idx = idx
    assert assistant_idx is not None
    assert tool_idx is not None
    assert assistant_idx < tool_idx
    parts = second_turn[assistant_idx].content
    assert isinstance(parts, list)
    call_part = next(part for part in parts if part.kind == "tool_call")
    assert call_part.name == "filesystem.list"


def test_multiple_tool_calls_in_one_response_execute_in_order() -> None:
    intelligence = FakeIntelligence(
        [tool_handler(count=2), text_handler("done")], keep_last=False
    )
    tools = FakeTools()
    result, status, _ = _run(intelligence, tools, limits=AgentLimits(max_single_tool_calls=2))
    assert result.state is AgentState.COMPLETED
    assert result.tool_calls == 2
    assert result.failed_tool_calls == 0
    assert [call.tool_id for call in tools.calls] == ["filesystem.list"] * 2
    assert len(result.steps) == 2
    assert status.steps == 2


def test_tool_failure_is_returned_to_ai_once() -> None:
    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list"), text_handler("recovered")], keep_last=False
    )
    tools = FakeTools()
    tools.mark_failure("filesystem.list", error="boom")
    result, _, recorder = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    assert result.tool_calls == 1
    assert result.failed_tool_calls == 1
    assert "error: boom" in recorder.last_message_text(-1)


def test_unknown_tool_failure_fed_to_ai() -> None:
    intelligence = FakeIntelligence(
        [tool_handler("no.such.tool"), text_handler("done")], keep_last=False
    )
    tools = FakeTools()
    tools.mark_unknown("no.such.tool")
    result, _, recorder = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    assert result.tool_calls == 1
    assert result.failed_tool_calls == 1
    assert "unknown tool" in recorder.last_message_text(-1)


def test_invalid_arguments_failure_fed_to_ai() -> None:
    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list"), text_handler("done")], keep_last=False
    )
    tools = FakeTools()
    tools.mark_invalid("filesystem.list")
    result, _, recorder = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    assert result.tool_calls == 1
    assert result.failed_tool_calls == 1
    assert "invalid arguments" in recorder.last_message_text(-1)


def test_security_denial_fed_to_ai() -> None:
    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list"), text_handler("done")], keep_last=False
    )
    tools = FakeTools(approval=None)
    tools.mark_requires_approval("filesystem.list")
    result, _, recorder = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    assert result.tool_calls == 1
    assert result.failed_tool_calls == 1
    assert "denied" in recorder.last_message_text(-1)


def test_approval_pause_approve_and_executes() -> None:
    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list"), text_handler("done")], keep_last=False
    )
    tools = FakeTools(approval=AgentApprovalProvider())
    tools.mark_requires_approval("filesystem.list")
    tools.approval.approve("call_1")
    result, status, _ = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    assert result.tool_calls == 1
    assert len(tools.calls) == 1
    assert status.state is AgentState.COMPLETED


def test_approval_rejection_fed_to_ai() -> None:
    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list"), text_handler("done")], keep_last=False
    )
    tools = FakeTools(approval=AgentApprovalProvider())
    tools.mark_requires_approval("filesystem.list")
    tools.approval.reject("call_1")
    result, _, recorder = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    assert result.tool_calls == 1
    assert "approval denied" in recorder.last_message_text(-1)


def test_approval_wait_expiry_denies_gracefully() -> None:
    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list"), text_handler("done")], keep_last=False
    )
    tools = FakeTools(approval=AgentApprovalProvider(wait_seconds=0.05))
    tools.mark_requires_approval("filesystem.list")
    result, _, recorder = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    assert result.tool_calls == 1
    assert "approval denied" in recorder.last_message_text(-1)


def test_provider_error_fails_run() -> None:
    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=False)
    intelligence.raise_exc = ProviderError("forced provider error")
    tools = FakeTools()
    result, status, _ = _run(intelligence, tools)
    assert result.state is AgentState.FAILED
    assert "forced provider error" in (result.error or "")
    assert status.state is AgentState.FAILED


def test_unexpected_exception_fails_run_safely() -> None:
    intelligence = FakeIntelligence([text_handler("x")], keep_last=False)
    intelligence.raise_exc = RuntimeError("boom")
    tools = FakeTools()
    result, status, _ = _run(intelligence, tools)
    assert result.state is AgentState.FAILED
    assert "unexpected agent failure" in (result.error or "")
    assert status.reason == "failure"


def test_tool_crash_fails_run() -> None:
    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=True)
    tools = FakeTools()
    tools.mark_crash("filesystem.list")
    result, _, _ = _run(intelligence, tools)
    assert result.state is AgentState.FAILED
    assert "crashed" in (result.error or "")


def test_validation_error_fails_run() -> None:
    intelligence = FakeIntelligence([tool_handler("", allow_empty=True)], keep_last=False)
    tools = FakeTools()
    result, _, _ = _run(intelligence, tools)
    assert result.state is AgentState.FAILED
    assert result.reason == "validation"


def test_cancelled_before_start() -> None:
    token = CancellationToken()
    token.cancel()
    intelligence = FakeIntelligence([text_handler("x")], keep_last=False)
    tools = FakeTools()
    result, status, _ = _run(intelligence, tools, token=token)
    assert result.state is AgentState.CANCELLED
    assert result.reason == "cancelled"
    assert status.state is AgentState.CANCELLED
    assert tools.calls == []


def test_cancelled_during_tool_loop() -> None:
    token = CancellationToken()
    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=True)
    tools = FakeTools()

    def cancel_next(request):  # noqa: ANN001
        response = tool_handler("filesystem.list")(request)
        token.cancel()
        return response

    intelligence._queue = type(intelligence._queue)([cancel_next])
    result, status, _ = _run(intelligence, tools, token=token)
    assert result.state is AgentState.CANCELLED
    assert status.reason == "cancelled"


def test_cancelled_during_final_generation() -> None:
    token = CancellationToken()
    intelligence = FakeIntelligence([text_handler("final answer")], keep_last=False)
    tools = FakeTools()

    def cancel_next(request):  # noqa: ANN001
        response = text_handler("final answer")(request)
        token.cancel()
        return response

    intelligence._queue = type(intelligence._queue)([cancel_next])
    result, status, _ = _run(intelligence, tools, token=token)
    assert result.state is AgentState.CANCELLED
    assert result.reason == "cancelled"
    assert result.final_text is None
    assert status.state is AgentState.CANCELLED
    assert tools.calls == []


def test_wall_clock_timeout(monkeypatch) -> None:
    # Scripted clock so expiry is deterministic on any machine speed: the
    # run starts at t0 and every later read is past the budget, so the
    # pre-step check fires before any provider step (no race with loop
    # detection or step limits, regardless of how fast the machine is).
    ticks = {"n": 0}

    def fake_monotonic() -> float:
        ticks["n"] += 1
        return 1000.0 if ticks["n"] == 1 else 1000.0 + 3600.0

    monkeypatch.setattr(
        "greatsage.agent.orchestrator.time.monotonic", fake_monotonic
    )
    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=True)
    tools = FakeTools()
    result, status, _ = _run(
        intelligence, tools, limits=AgentLimits(max_wall_time_seconds=0.0001)
    )
    assert result.state is AgentState.TIMED_OUT
    assert result.reason == "wall_clock"
    assert status.state is AgentState.TIMED_OUT


def test_wall_clock_checked_after_generation(monkeypatch) -> None:
    # A slow provider call must not slip past the wall-clock budget just
    # because the loop's pre-step check already passed.
    clock = {"now": 0.0}

    def slow_handler(request):  # noqa: ANN001
        response = text_handler("done")(request)
        clock["now"] = 100.0
        return response

    monkeypatch.setattr(
        "greatsage.agent.orchestrator.time.monotonic", lambda: clock["now"]
    )
    intelligence = FakeIntelligence([slow_handler], keep_last=False)
    tools = FakeTools()
    result, status, _ = _run(
        intelligence, tools, limits=AgentLimits(max_wall_time_seconds=1.0)
    )
    assert result.state is AgentState.TIMED_OUT
    assert result.reason == "wall_clock"
    assert status.state is AgentState.TIMED_OUT
    assert tools.calls == []


def test_max_steps_limit() -> None:
    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=True)
    tools = FakeTools()
    result, status, _ = _run(intelligence, tools, limits=AgentLimits(max_steps=2))
    assert result.state is AgentState.LIMIT_REACHED
    assert result.reason == "max_steps"
    assert result.steps
    assert status.steps == len(result.steps) and result.tool_calls >= 1


def test_max_tool_calls_limit() -> None:
    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=True)
    tools = FakeTools()
    result, _, _ = _run(intelligence, tools, limits=AgentLimits(max_tool_calls=1))
    assert result.state is AgentState.LIMIT_REACHED
    assert result.reason == "max_tool_calls"
    assert result.tool_calls == 1


def test_max_single_tool_calls_limit() -> None:
    intelligence = FakeIntelligence([tool_handler(count=2)], keep_last=False)
    tools = FakeTools()
    result, _, _ = _run(intelligence, tools, limits=AgentLimits(max_single_tool_calls=1))
    assert result.state is AgentState.LIMIT_REACHED
    assert result.reason == "single_tool_calls"
    assert result.tool_calls == 0


def test_output_bytes_limit() -> None:
    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=True)
    tools = FakeTools(outputs={"filesystem.list": {"data": "x" * 5000}})
    result, _, _ = _run(
        intelligence, tools, limits=AgentLimits(max_total_tool_output_bytes=100)
    )
    assert result.state is AgentState.LIMIT_REACHED
    assert result.reason == "output_bytes"


def test_loop_detection_limit() -> None:
    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=True)
    tools = FakeTools()
    result, _, _ = _run(
        intelligence, tools, limits=AgentLimits(loop_detection_threshold=2)
    )
    assert result.state is AgentState.LIMIT_REACHED
    assert result.reason == "loop_detection"


def test_repeated_tool_with_reworded_arguments_stops_run() -> None:
    """A weak model rewording the same tool forever is stopped structurally."""
    recorded: list[tuple[str, dict]] = []

    def publisher(event):  # noqa: ANN001
        recorded.append((event.type, event.payload))

    intelligence = FakeIntelligence(
        [
            tool_handler("browser.search", {"query": "Chinmaya Vidyalaya ERP login"}),
            tool_handler("browser.search", {"query": "Chinmaya Vidyalaya ERP login page"}),
            tool_handler("browser.search", {"query": "Chinmaya Vidyalaya ERP login URL"}),
            tool_handler("browser.search", {"query": "Chinmaya Vidyalaya ERP site"}),
        ],
        keep_last=True,
    )
    tools = FakeTools()
    result, _, _ = _run(intelligence, tools, publisher=publisher)
    assert result.state is AgentState.LIMIT_REACHED
    assert result.reason == "repeated_tool"
    assert result.tool_calls == 3  # the 4th consecutive call is never executed
    terminal = [payload for kind, payload in recorded if kind == AGENT_LIMIT_REACHED]
    assert terminal and terminal[0]["limit"] == "repeated_tool"


def test_alternating_tools_do_not_trigger_repeated_tool_guard() -> None:
    intelligence = FakeIntelligence(
        [
            tool_handler("browser.search", {"query": "one"}),
            tool_handler("filesystem.list", {"path": "."}),
            tool_handler("browser.search", {"query": "two"}),
            tool_handler("filesystem.list", {"path": "."}),
            tool_handler("browser.search", {"query": "three"}),
            text_handler("here is what I found"),
        ],
        keep_last=False,
    )
    tools = FakeTools()
    result, _, _ = _run(intelligence, tools)
    assert result.state is AgentState.COMPLETED
    assert result.tool_calls == 5


def test_publisher_failure_does_not_break_run() -> None:
    def broken_publisher(_event):  # noqa: ANN001
        raise RuntimeError("bus is down")

    intelligence = FakeIntelligence([text_handler("done")], keep_last=False)
    tools = FakeTools()
    result, _, _ = _run(intelligence, tools, publisher=broken_publisher)
    assert result.state is AgentState.COMPLETED


def test_events_ordered_and_serializable() -> None:
    recorded: list[tuple[str, dict]] = []
    events = [AGENT_STARTED, AGENT_STEP_STARTED, AGENT_TOOL_CALL_REQUESTED,
              AGENT_TOOL_CALL_COMPLETED, AGENT_STEP_COMPLETED, AGENT_STEP_STARTED,
              AGENT_STEP_COMPLETED, AGENT_COMPLETED]

    def publisher(event):  # noqa: ANN001
        recorded.append((event.type, event.payload))
        json.dumps(event.payload, default=str)

    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list"), text_handler("done")], keep_last=False
    )
    tools = FakeTools()
    _run(intelligence, tools, publisher=publisher)
    assert [t for t, _ in recorded] == events
    assert recorded[0][1]["task_id"]
    assert recorded[1][1]["step"] == 1


def test_terminal_event_payload_shape() -> None:
    recorded: list[tuple[str, dict]] = []

    def publisher(event):  # noqa: ANN001
        recorded.append((event.type, event.payload))
        json.dumps(event.payload, default=str)

    intelligence = FakeIntelligence([text_handler("bye")], keep_last=False)
    tools = FakeTools()
    result, status, _ = _run(intelligence, tools, publisher=publisher)
    assert result.state is AgentState.COMPLETED
    assert recorded[-1][0] == AGENT_COMPLETED
    assert recorded[-1][1]["content_length"] == 3
    assert "final_text" not in recorded[-1][1]
    assert status.reason is None


def test_agent_limit_reached_event_payload_has_limit() -> None:
    recorded: list[tuple[str, dict]] = []

    def publisher(event):  # noqa: ANN001
        recorded.append((event.type, event.payload))

    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=True)
    tools = FakeTools()
    _run(
        intelligence,
        tools,
        limits=AgentLimits(loop_detection_threshold=2),
        publisher=publisher,
    )
    terminal = [p for t, p in recorded if t == AGENT_LIMIT_REACHED]
    assert terminal and terminal[0]["limit"] == "loop_detection"


def test_agent_failed_event_payload_has_error() -> None:
    recorded: list[tuple[str, dict]] = []

    def publisher(event):  # noqa: ANN001
        recorded.append((event.type, event.payload))

    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=False)
    intelligence.raise_exc = RuntimeError("boom")
    tools = FakeTools()
    _run(intelligence, tools, publisher=publisher)
    failed = [p for t, p in recorded if t == AGENT_FAILED]
    assert failed and "error" in failed[0]


def test_tool_calls_always_flow_through_execute_path() -> None:
    intelligence = FakeIntelligence([tool_handler("filesystem.list")], keep_last=True)
    tools = FakeTools()
    _run(intelligence, tools, limits=AgentLimits(max_steps=2))
    assert tools.calls
    assert all(call.source == "agent" for call in tools.calls)


def test_never_leaves_running_when_completed() -> None:
    intelligence = FakeIntelligence([text_handler("done")], keep_last=False)
    tools = FakeTools()
    result, status, _ = _run(intelligence, tools)
    assert result.state is not AgentState.RUNNING
    assert status.state.is_terminal


def test_intentions_logged_before_tool_execution(caplog) -> None:
    intelligence = FakeIntelligence(
        [
            tool_handler(
                "filesystem.list",
                {
                    "path": "C:/GREATSAGE/workspaces",
                    "api_key": "sk-secret-value-1234567890",
                },
            ),
            text_handler("done"),
        ],
        keep_last=False,
    )
    tools = FakeTools()
    # Runtime startup configures the package logger with propagate=False; attach
    # the capture handler directly so this check is independent of that state.
    greatsage_logger = logging.getLogger("greatsage")
    agent_logger = logging.getLogger("greatsage.agent.orchestrator")
    saved_propagate = (greatsage_logger.propagate, agent_logger.propagate)
    greatsage_logger.propagate = False
    agent_logger.propagate = False
    added = caplog.handler not in agent_logger.handlers
    if added:
        agent_logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger="greatsage.agent.orchestrator"):
            result, _, _ = _run(intelligence, tools)
    finally:
        if added:
            agent_logger.removeHandler(caplog.handler)
        greatsage_logger.propagate, agent_logger.propagate = saved_propagate
    assert result.state is AgentState.COMPLETED
    planned = [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "agent.intention.planned"
    ]
    intentions = [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "agent.intention.tool_call"
    ]
    assert len(planned) == 1
    assert planned[0].tool_ids == ["filesystem.list"]
    assert planned[0].step == 1
    assert len(intentions) == 1
    assert intentions[0].tool_id == "filesystem.list"
    assert intentions[0].request_id == "call_1"
    assert intentions[0].step == 1
    assert intentions[0].sequence == 1
    # Secret-shaped argument names are omitted; values are never logged.
    assert intentions[0].argument_keys == ["path"]
    assert caplog.records.index(planned[0]) < caplog.records.index(intentions[0])
    assert "sk-secret-value" not in caplog.text
    assert "C:/GREATSAGE/workspaces" not in caplog.text


def test_status_observability_tracked() -> None:
    intelligence = FakeIntelligence(
        [tool_handler("filesystem.list", count=2), text_handler("done")], keep_last=False
    )
    tools = FakeTools()
    result, status, _ = _run(intelligence, tools, limits=AgentLimits(max_single_tool_calls=2))
    assert status.tool_calls == 2
    assert status.steps == 2
    assert status.model == "fake-model"
    assert result.provider == "fake"
