"""Scoped desktop-control session tests (offline, no real input)."""

from __future__ import annotations

from typing import Any

import pytest

from greatsage.exceptions import ToolValidationError
from greatsage.tools.approval import ApprovalProvider
from greatsage.tools.control_session import (
    ControlSession,
    ScopedControlApprovalProvider,
)
from greatsage.tools.gui_tools import GuiClickTool, GuiScreenshotTool
from greatsage.tools.models import (
    ApprovalOutcome,
    BaseTool,
    ToolCategory,
    ToolRequest,
    ToolResult,
    ToolRisk,
)
from greatsage.vision.tools import VisionCaptureTool


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _request(tool_id: str, **arguments: Any) -> ToolRequest:
    return ToolRequest(request_id="req-1", tool_id=tool_id, arguments=arguments)


def _click_request(window: str = "Chrome") -> ToolRequest:
    return _request("gui.click", x=10, y=20, window=window)


def _session(
    *, window: str = "Chrome", minutes: float = 5.0, max_actions: int = 3
) -> tuple[ControlSession, _Clock]:
    clock = _Clock()
    return (
        ControlSession(
            window=window,
            minutes=minutes,
            max_actions=max_actions,
            clock=clock,
        ),
        clock,
    )


def test_session_validates_bounds() -> None:
    with pytest.raises(ToolValidationError):
        ControlSession(window="")
    with pytest.raises(ToolValidationError):
        ControlSession(window="x" * 201)
    with pytest.raises(ToolValidationError):
        ControlSession(window="Chrome", minutes=0)
    with pytest.raises(ToolValidationError):
        ControlSession(window="Chrome", minutes=16)
    with pytest.raises(ToolValidationError):
        ControlSession(window="Chrome", max_actions=0)
    with pytest.raises(ToolValidationError):
        ControlSession(window="Chrome", max_actions=101)


def test_session_approves_matching_clicks_until_the_cap() -> None:
    session, _clock = _session(max_actions=2)
    provider = ScopedControlApprovalProvider(session)
    tool = GuiClickTool()

    assert provider.request_approval(_click_request(), tool, "ask") is ApprovalOutcome.APPROVED
    assert provider.request_approval(_click_request(), tool, "ask") is ApprovalOutcome.APPROVED
    assert provider.request_approval(_click_request(), tool, "ask") is ApprovalOutcome.DENIED
    assert session.actions_used() == 2
    assert session.actions_remaining() == 0


def test_session_is_case_insensitive_but_requires_the_same_window() -> None:
    session, _clock = _session(window="Chrome")
    provider = ScopedControlApprovalProvider(session)
    tool = GuiClickTool()

    assert (
        provider.request_approval(_click_request("chrome"), tool, "ask")
        is ApprovalOutcome.APPROVED
    )
    assert (
        provider.request_approval(
            _click_request("Google Chrome"), tool, "ask"
        )
        is ApprovalOutcome.DENIED
    )
    assert (
        provider.request_approval(_request("gui.click", x=1, y=1), tool, "ask")
        is ApprovalOutcome.DENIED
    )


def test_session_expires_on_the_monotonic_clock() -> None:
    session, clock = _session(minutes=1)
    provider = ScopedControlApprovalProvider(session)
    tool = GuiClickTool()

    clock.now += 59.0
    assert provider.request_approval(_click_request(), tool, "ask") is ApprovalOutcome.APPROVED
    clock.now += 2.0
    assert provider.request_approval(_click_request(), tool, "ask") is ApprovalOutcome.DENIED


def test_session_approves_metadata_only_screen_reads() -> None:
    session, _clock = _session()
    provider = ScopedControlApprovalProvider(session)

    assert (
        provider.request_approval(_request("gui.screenshot"), GuiScreenshotTool(), "ask")
        is ApprovalOutcome.APPROVED
    )
    assert (
        provider.request_approval(
            _request("gui.screenshot", out="C:/GREATSAGE/workspaces/shot.bmp"),
            GuiScreenshotTool(),
            "ask",
        )
        is ApprovalOutcome.DENIED
    )
    assert (
        provider.request_approval(
            _request("vision.capture", output_path="C:/GREATSAGE/workspaces/frame.bmp"),
            VisionCaptureTool(),
            "ask",
        )
        is ApprovalOutcome.DENIED
    )


def test_session_rejects_tools_outside_the_grant() -> None:
    session, _clock = _session()
    provider = ScopedControlApprovalProvider(session)

    class OtherTool(BaseTool):
        id = "filesystem.write"
        name = "Other"
        description = "Other"
        version = "1.0.0"
        category = ToolCategory.FILESYSTEM
        risk_level = ToolRisk.MEDIUM
        input_schema = {"type": "object"}
        output_schema = {"type": "object"}

        def execute(self, arguments: dict[str, Any], context: Any) -> ToolResult:
            return ToolResult(request_id="", tool_id=self.id, success=True)

    assert (
        provider.request_approval(
            _request("filesystem.write", path="x", content="y"),
            OtherTool(),
            "ask",
        )
        is ApprovalOutcome.DENIED
    )
    assert session.actions_used() == 0


class _Fallback(ApprovalProvider):
    def __init__(self) -> None:
        self.requests: list[str] = []

    def request_approval(
        self, request: ToolRequest, tool: BaseTool, reason: str
    ) -> ApprovalOutcome:
        self.requests.append(tool.id)
        return ApprovalOutcome.DENIED


def test_session_delegates_out_of_scope_requests_to_fallback() -> None:
    session, _clock = _session()
    fallback = _Fallback()
    provider = ScopedControlApprovalProvider(session, fallback=fallback)

    result = provider.request_approval(_click_request("Notepad"), GuiClickTool(), "ask")

    assert result is ApprovalOutcome.DENIED
    assert fallback.requests == ["gui.click"]


def test_session_snapshot_reports_remaining_state() -> None:
    session, clock = _session(minutes=2, max_actions=5)
    provider = ScopedControlApprovalProvider(session)
    provider.request_approval(_click_request(), GuiClickTool(), "ask")

    snapshot = session.snapshot()

    assert snapshot["window"] == "Chrome"
    assert snapshot["actions_used"] == 1
    assert snapshot["actions_remaining"] == 4
    assert snapshot["max_actions"] == 5
    assert 0 < snapshot["remaining_seconds"] <= 120
