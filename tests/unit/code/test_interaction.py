"""Inline delegation runner tests: progress, approvals, cancellation, cleanup."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from greatsage.code.interaction import run_delegation
from greatsage.code.theme import ObservatoryTheme
from greatsage.delegation.models import (
    DelegationEvent,
    DelegationEventKind,
    DelegationRequest,
    DelegationState,
)
from greatsage.exceptions import (
    DelegationValidationError,
    ProviderUnavailableError,
)
from greatsage.intelligence.provider import ProviderState
from tests.unit.code.support import (
    ScriptedProvider,
    code_runtime,
    completed,
    permission,
)


def _request(
    tmp_path: Path, *, task_id: str = "code_task_1", **overrides: Any
) -> DelegationRequest:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    fields: dict[str, Any] = {
        "prompt": "fix the failing tests",
        "working_directory": workspace.resolve(),
        "task_id": task_id,
        "session_id": "code_abc123",
        "provider": "opencode",
    }
    fields.update(overrides)
    return DelegationRequest(**fields)


def _run(runtime: Any, request: DelegationRequest, ask: Any) -> tuple[Any, str, list[str]]:
    output: list[str] = []

    def write(text: str) -> None:
        output.append(text)

    result = run_delegation(
        runtime,
        request,
        theme=ObservatoryTheme(color=False),
        write=write,
        ask=ask,
        wait_seconds=5.0,
    )
    return result, "\n".join(output), output


def test_run_delegation_completes_and_restores_approval(tmp_path: Path) -> None:
    provider = ScriptedProvider(scripts=[[completed("All tests pass.")]])
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        sentinel = object()
        runtime.tools.approval = sentinel
        request = _request(tmp_path)

        result, text, _output = _run(
            runtime, request, lambda _prompt: (_ for _ in ()).throw(AssertionError)
        )

        assert result is not None
        assert result.state is DelegationState.COMPLETED
        assert result.summary == "All tests pass."
        assert "Sage is working with OpenCode" in text
        assert runtime.tools.approval is sentinel
        assert primary.created_models == [None]
        assert primary.prompted[0][2] == str((tmp_path / "workspace").resolve())


def test_model_selector_reaches_provider(tmp_path: Path) -> None:
    provider = ScriptedProvider(scripts=[[completed("ok")]])
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        request = _request(
            tmp_path,
            task_id="code_task_model",
            model="opencode/muse#high",
        )
        result, _text, _output = _run(runtime, request, lambda _p: "n")
        assert result is not None
        assert result.state is DelegationState.COMPLETED
        assert primary.created_models == ["opencode/muse#high"]


def test_progress_events_are_rendered(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                DelegationEvent(
                    kind=DelegationEventKind.PROGRESS, message="reading app/main.py"
                ),
                DelegationEvent(kind=DelegationEventKind.COMPLETED, message="done"),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        result, text, _output = _run(runtime, _request(tmp_path), lambda _p: "n")
        assert result is not None
        assert result.state is DelegationState.COMPLETED
        assert "reading app/main.py" in text


def test_inline_approval_yes_approves_once(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                permission(
                    action="bash",
                    permission_id="perm-yes",
                    description="run tests",
                ),
                completed("Fixed."),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        asks: list[str] = []

        def ask(prompt: str) -> str:
            asks.append(prompt)
            return "y"

        result, text, _output = _run(runtime, _request(tmp_path), ask)

        assert result is not None
        assert result.state is DelegationState.COMPLETED
        assert result.permission_requests == 1
        assert primary.responded == [("sess-opencode-1", "perm-yes", True)]
        assert "PERMISSION GATE" in text
        assert "delegated bash" in text
        assert "request  run tests" in text
        assert "requires approval" in text
        assert "Approve this action?" in asks[0]


def test_two_permissions_are_each_asked_and_decided_independently(
    tmp_path: Path,
) -> None:
    edit_path = str((tmp_path / "workspace" / "app.py").resolve())
    provider = ScriptedProvider(
        scripts=[
            [
                permission(action="bash", permission_id="perm-a"),
                permission(
                    action="edit",
                    permission_id="perm-b",
                    path=edit_path,
                ),
                completed("Done."),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        answers = iter(["y", "n"])
        asked: list[str] = []

        def ask(prompt: str) -> str:
            asked.append(prompt)
            return next(answers)

        result, text, _output = _run(runtime, _request(tmp_path), ask)
        assert result is not None
        assert result.state is DelegationState.COMPLETED
        assert result.permission_requests == 2
        assert primary.responded == [
            ("sess-opencode-1", "perm-a", True),
            ("sess-opencode-1", "perm-b", False),
        ]
        assert len(asked) == 2
        assert text.count("PERMISSION GATE") == 2


def test_inline_approval_no_denies(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                permission(action="bash", permission_id="perm-no"),
                completed("Fixed without running commands."),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        result, text, _output = _run(runtime, _request(tmp_path), lambda _p: "no")
        assert result is not None
        assert result.state is DelegationState.COMPLETED
        assert primary.responded == [("sess-opencode-1", "perm-no", False)]
        assert "PERMISSION GATE" in text


@pytest.mark.parametrize("answer", ["", "yes please", "yep", "maybe"])
def test_only_explicit_yes_approves(tmp_path: Path, answer: str) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                permission(action="bash", permission_id="perm-strict"),
                completed("done"),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        result, text, _output = _run(runtime, _request(tmp_path), lambda _p: answer)
        assert result is not None
        assert primary.responded == [("sess-opencode-1", "perm-strict", False)]
        assert "PERMISSION GATE" in text


def test_approval_eof_denies_and_continues(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                permission(action="bash", permission_id="perm-eof"),
                completed("done"),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        calls = 0

        def ask(_prompt: str) -> str:
            nonlocal calls
            calls += 1
            raise EOFError

        result, text, _output = _run(runtime, _request(tmp_path), ask)
        assert result is not None
        assert result.state is DelegationState.COMPLETED
        assert primary.responded == [("sess-opencode-1", "perm-eof", False)]
        assert "no input for approval; denied" in text
        assert calls == 1


def test_keyboard_interrupt_cancels_and_returns_none(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                permission(action="bash", permission_id="perm-cancel"),
                completed("should not be reached"),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        sentinel = object()
        runtime.tools.approval = sentinel

        def ask(_prompt: str) -> str:
            raise KeyboardInterrupt

        result, _text, _output = _run(runtime, _request(tmp_path), ask)

        assert result is None
        assert primary.aborted  # cancellation reached the executor session
        assert primary.responded == [("sess-opencode-1", "perm-cancel", False)]
        assert runtime.tools.approval is sentinel


def test_validation_failure_propagates_and_restores_approval(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        sentinel = object()
        runtime.tools.approval = sentinel
        with pytest.raises(DelegationValidationError):
            _run(runtime, _request(tmp_path, depth=1), lambda _p: "n")
        assert runtime.tools.approval is sentinel
        assert primary.created == []


def test_provider_failure_propagates_and_restores_approval(tmp_path: Path) -> None:
    provider = ScriptedProvider(scripts=[[completed()]])
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        primary._set_state(ProviderState.UNAVAILABLE, "offline")
        sentinel = object()
        runtime.tools.approval = sentinel
        with pytest.raises(ProviderUnavailableError):
            _run(runtime, _request(tmp_path), lambda _p: "n")
        assert runtime.tools.approval is sentinel


class _ExplodingProvider(ScriptedProvider):
    def iter_session_events(self, session_id: str) -> Iterator[DelegationEvent]:
        raise RuntimeError("stream broke")


def test_stream_failure_ends_failed_not_cancelled(tmp_path: Path) -> None:
    provider = _ExplodingProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        manager = runtime.delegation._manager
        assert manager is not None
        manager.poll_interval_seconds = 0.0
        result, _text, _output = _run(runtime, _request(tmp_path), lambda _p: "n")
        assert result is not None
        assert result.state is DelegationState.FAILED
        assert result.reason == "event_connection_lost"
