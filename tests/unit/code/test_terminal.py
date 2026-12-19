"""Interactive code terminal tests (scripted I/O, offline runtime fakes)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from greatsage.code.sessions import DATABASE_NAME, CodeSessionStore
from greatsage.code.terminal import CodeTerminal
from greatsage.delegation.models import DelegationEvent, DelegationEventKind
from greatsage.exceptions import (
    CodeSessionError,
    CodeValidationError,
    DelegationUnavailableError,
    DelegationValidationError,
    ProviderUnavailableError,
)
from greatsage.intelligence.provider import ProviderState
from tests.unit.code.support import (
    ScriptedProvider,
    code_runtime,
    completed,
    permission,
    run_terminal,
)

SECRET = "sk-ABCDEFGHIJKLMNOPQRSTUVWX123456"


def _reopen_store(runtime: Any) -> CodeSessionStore:
    store = CodeSessionStore(runtime.config.core.data_dir / DATABASE_NAME)
    store.open()
    return store


def _run(runtime: Any, answers: Any, **kwargs: Any) -> tuple[int, str, Any, CodeTerminal]:
    """Run the terminal inside the configured workspace (allowed root)."""
    kwargs.setdefault("workspace", runtime.config.tools.working_directory)
    return run_terminal(runtime, answers, **kwargs)


def _seed_session(
    runtime: Any,
    session_id: str,
    *,
    workspace: str | None = None,
    provider: str = "opencode",
    model: str = "",
    messages: list[tuple[str, str]] | None = None,
) -> None:
    store = _reopen_store(runtime)
    try:
        store.start_session(
            session_id,
            workspace=workspace or str(Path(runtime.config.tools.working_directory)),
            provider=provider,
            model=model,
        )
        for role, content in messages or []:
            store.append(session_id, role, content)
    finally:
        store.close()


def test_prompt_delegates_and_saves_transcript(tmp_path: Path) -> None:
    provider = ScriptedProvider(scripts=[[completed("All tests pass.")]])
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        code, out, feeder, terminal = _run(
            runtime, ["  fix the failing tests  ", "/status", "/quit"]
        )

        assert code == 0
        assert "GREAT SAGE" in out
        assert "CODE OBSERVATORY" in out
        assert "All tests pass." in out
        assert "OBSERVATORY STATUS" in out
        assert "gates       standard security policy" in out
        assert "critical denied" in out
        assert "approval" in out
        assert primary.created_models == [None]
        assert primary.created_working_dirs == [
            str((tmp_path / "workspace").resolve())
        ]
        assert primary.prompted[0][1] == "fix the failing tests"
        assert "you" in feeder.prompts[0]

        store = _reopen_store(runtime)
        try:
            sessions = store.list_sessions()
            assert len(sessions) == 1
            info = sessions[0]
            assert info.id == terminal._session_id
            assert info.title == "fix the failing tests"
            assert info.turns == 1
            assert info.workspace == str((tmp_path / "workspace").resolve())
            assert info.provider == "opencode"
            assert info.model == ""
            messages = store.messages(info.id)
            assert [(m.role, m.content) for m in messages] == [
                ("user", "fix the failing tests"),
                ("assistant", "All tests pass."),
            ]
        finally:
            store.close()


def test_view_receives_structured_updates_and_resumes(tmp_path: Path) -> None:
    class FakeView:
        def __init__(self, *, answer: str = "y") -> None:
            self.answer = answer
            self.messages: list[tuple[str, str]] = []
            self.panels: list[tuple[str, list[str], str]] = []
            self.errors: list[tuple[str, str]] = []
            self.notices: list[tuple[str, str]] = []
            self.approvals: list[Any] = []
            self.results: list[Any] = []
            self.progress_lines: list[str] = []
            self.working_calls = 0
            self.clear_calls = 0

        def message(self, role: str, content: str) -> None:
            self.messages.append((role, content))

        def clear(self) -> None:
            self.clear_calls += 1

        def notice(self, text: str, tone: str = "muted") -> None:
            self.notices.append((text, tone))

        def panel(self, title: str, lines: list[str], tone: str = "gold") -> None:
            self.panels.append((title, list(lines), tone))

        def error(self, title: str, text: str) -> None:
            self.errors.append((title, text))

        def working(self) -> None:
            self.working_calls += 1

        def progress(self, text: str) -> None:
            self.progress_lines.append(text)

        def approval(self, pending: Any) -> str:
            self.approvals.append(pending)
            return self.answer

        def result(self, result: Any) -> None:
            self.results.append(result)

    provider = ScriptedProvider(
        scripts=[
            [
                permission(
                    action="bash",
                    permission_id="perm-view",
                    description="run the test suite",
                ),
                completed("All tests pass."),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        view = FakeView()
        code, out, _feeder, terminal = _run(
            runtime,
            ["fix the failing tests", "/quit"],
            view=view,
        )
        assert code == 0
        assert out == ""  # structured view bypasses pre-rendered string output
        assert view.messages == [("assistant", "All tests pass.")]
        assert view.working_calls == 1
        assert len(view.approvals) == 1
        assert view.approvals[0].tool_id == "permission.bash"
        assert view.approvals[0].description == "run the test suite"
        assert view.approvals[0].risk_level == "high"
        assert "permission.bash" in view.approvals[0].reason
        assert "requires approval" in view.approvals[0].reason
        assert view.results and view.results[0].state.value == "completed"
        assert primary.responded == [("sess-opencode-1", "perm-view", True)]
        assert view.errors == []

        resumed_view = FakeView()
        code, resumed_out, _feeder, _terminal = _run(
            runtime,
            ["/quit"],
            resume=terminal._session_id,
            view=resumed_view,
        )
        assert code == 0
        assert resumed_out == ""
        assert resumed_view.messages == [
            ("user", "fix the failing tests"),
            ("assistant", "All tests pass."),
        ]
        assert any(
            "Resumed" in text and tone == "sage"
            for text, tone in resumed_view.notices
        )
        assert "GREAT SAGE" not in resumed_out
        assert "Type a coding request" not in resumed_out


def test_explicit_provider_and_model_are_forwarded(tmp_path: Path) -> None:
    alt = ScriptedProvider("alt", scripts=[[completed("alt done")]])
    with code_runtime(tmp_path, extra_providers=[alt]) as (runtime, primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime,
            ["work on it", "/quit"],
            provider="alt",
            model="alt/model#high",
        )
        assert code == 0
        assert "alt done" in out
        assert alt.created_models == ["alt/model#high"]
        assert primary.created == []


def test_unknown_or_non_delegation_provider_rejected(tmp_path: Path) -> None:
    plain = ScriptedProvider("plain", delegation=False)
    with code_runtime(tmp_path, extra_providers=[plain]) as (runtime, _primary, _bus):
        with pytest.raises(CodeValidationError, match="not registered"):
            CodeTerminal(runtime, provider="ghost")
        with pytest.raises(CodeValidationError, match="does not support delegation"):
            CodeTerminal(runtime, provider="plain")


def test_default_provider_can_be_missing_from_registry(tmp_path: Path) -> None:
    provider = ScriptedProvider("other")
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime, ["do something", "/quit"]
        )
        assert code == 0
        assert "DELEGATION NOT READY" in out
        assert "provider 'opencode' is not registered" in out
        assert "Start `opencode serve`" in out
        assert provider.created == []


def test_disabled_delegation_shows_guidance_without_delegating(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, enabled=False, provider=provider) as (
        runtime,
        primary,
        _bus,
    ):
        code, out, _feeder, terminal = _run(
            runtime, ["fix the tests", "/quit"]
        )
        assert code == 0
        assert "DELEGATION NOT READY" in out
        assert "delegation is disabled by configuration" in out
        assert "Enable `delegation.enabled` in config/sage.yaml" in out
        assert primary.created == []
        assert primary.prompted == []
        store = _reopen_store(runtime)
        try:
            assert store.count() == 0
            assert store.get_session(terminal._session_id) is None
        finally:
            store.close()


def test_unavailable_provider_shows_ready_hint(tmp_path: Path) -> None:
    provider = ScriptedProvider(state=ProviderState.UNAVAILABLE)
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime, ["do work", "/quit"]
        )
        assert code == 0
        assert "DELEGATION NOT READY" in out
        assert "provider 'opencode' is unavailable" in out
        assert "Start `opencode serve`" in out
        assert primary.created == []


def test_provider_without_delegation_capability_is_blocked(tmp_path: Path) -> None:
    provider = ScriptedProvider(delegation=False)
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime, ["do work", "/quit"]
        )
        assert code == 0
        assert "provider 'opencode' does not support delegation" in out
        assert primary.created == []


def test_help_and_unknown_command(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime, ["/help", "/bogus", "/quit"]
        )
        assert code == 0
        assert "COMMAND PALETTE" in out
        assert "/resume [ID]" in out
        assert "Unknown command /bogus; type /help for commands." in out
        assert "Leaving the Observatory. Session code_" in out
        assert "(saved)." in out


def test_model_command_set_view_reset_and_invalid(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime,
            [
                "/model",
                "/model opencode/muse#high",
                "/model",
                "/model bad model",
                "/model default",
                "/model",
                "/quit",
            ],
        )
        assert code == 0
        assert "MODEL" in out
        assert "(OpenCode server default)" in out
        assert "Model set to opencode/muse#high. Applies to the next task." in out
        assert "current     opencode/muse#high" in out
        assert "model selector must not contain spaces" in out
        assert "Model set to (provider default). Applies to the next task." in out
        assert out.count("current     (provider default)") >= 2


def test_provider_command_lists_switches_and_rejects(tmp_path: Path) -> None:
    alt = ScriptedProvider("alt", scripts=[[completed("alt finished")]])
    plain = ScriptedProvider("plain", delegation=False)
    with code_runtime(tmp_path, extra_providers=[alt, plain]) as (
        runtime,
        primary,
        _bus,
    ):
        code, out, _feeder, _terminal = _run(
            runtime,
            [
                "/provider",
                "/provider alt",
                "/provider",
                "delegate this",
                "/provider ghost",
                "/provider plain",
                "/provider bad name",
                "/quit",
            ],
        )
        assert code == 0
        assert "PROVIDERS" in out
        assert "* opencode · ready" in out
        assert "  alt · ready" in out
        assert "Provider set to alt · ready. Applies to the next task." in out
        assert "alt finished" in out
        assert alt.created_models == [None]
        assert primary.created == []
        assert "Provider 'ghost' is not registered" in out
        assert "Provider 'plain' does not support delegation." in out
        assert "provider name must be 1-64 letters" in out


def test_workspace_command_switches_and_persists(tmp_path: Path) -> None:
    provider = ScriptedProvider(scripts=[[completed("worked here")]])
    other = tmp_path / "project2"
    other.mkdir()
    missing = tmp_path / "missing-project"
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, terminal = _run(
            runtime,
            [
                "/workspace",
                f"/workspace {missing}",
                f"/workspace {other}",
                "/workspace",
                "work here",
                "/quit",
            ],
        )
        assert code == 0
        assert "WORKSPACE" in out
        assert "allowed     " in out
        assert "denied      (none)" in out
        assert "workspace does not exist" in out
        workspace = str(other.resolve())
        assert f"Workspace set to {workspace}. Path policy still applies" in out
        assert terminal._workspace == other.resolve()
        assert "worked here" in out
        assert provider.prompted[0][2] == workspace
        store = _reopen_store(runtime)
        try:
            info = store.get_session(terminal._session_id)
            assert info is not None
            assert info.workspace == workspace
        finally:
            store.close()


def test_new_and_sessions_commands(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [completed("first answer")],
            [completed("second answer")],
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        code, out, _feeder, terminal = _run(
            runtime,
            ["first task", "/new", "second task", "/sessions", "/quit"],
        )
        assert code == 0
        assert "Started new session code_" in out
        assert "SAVED SESSIONS" in out
        assert "first task" in out
        assert "second task" in out
        assert len(primary.prompted) == 2
        store = _reopen_store(runtime)
        try:
            sessions = store.list_sessions()
            assert len(sessions) == 2
            by_title = {info.title: info for info in sessions}
            assert set(by_title) == {"first task", "second task"}
            assert by_title["first task"].turns == 1
            assert by_title["second task"].turns == 1
            assert terminal._session_id == by_title["second task"].id
        finally:
            store.close()


def test_sessions_command_when_empty(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime, ["/sessions", "/quit"]
        )
        assert code == 0
        assert "(no saved sessions yet)" in out


def test_resume_command_restores_saved_session(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        _seed_session(
            runtime,
            "code_seed1",
            provider="opencode",
            model="opencode/muse#high",
            messages=[("user", "earlier ask"), ("assistant", "earlier answer")],
        )
        code, out, _feeder, terminal = _run(
            runtime, ["/resume code_seed1", "/quit"]
        )
        assert code == 0
        assert "Resumed code_seed1" in out
        assert "opencode/muse#high" in out
        assert "earlier ask" in out
        assert "earlier answer" in out
        assert terminal._session_id == "code_seed1"
        assert terminal._model == "opencode/muse#high"


def test_resume_command_errors_and_latest(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime,
            [
                "/resume",
                "/resume bad",
                "/resume code_missing",
                "/quit",
            ],
        )
        assert code == 0
        assert "No saved sessions to resume." in out
        assert "RESUME" in out
        assert "invalid code session id" in out
        assert "code session not found: code_missing" in out


def test_resume_cli_flag_loads_transcript_and_metadata(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        _seed_session(
            runtime,
            "code_seed1",
            provider="opencode",
            model="opencode/muse#high",
            messages=[("user", "earlier ask"), ("assistant", "earlier answer")],
        )
        code, out, _feeder, terminal = _run(
            runtime, ["/quit"], resume="code_seed1"
        )
        assert code == 0
        assert "Resumed code_seed1 · 2 message(s)" in out
        assert "earlier ask" in out
        assert "earlier answer" in out
        assert "opencode/muse#high" in out
        assert terminal._session_id == "code_seed1"
        assert terminal._model == "opencode/muse#high"
        assert provider.created == []


def test_resume_cli_flag_unknown_or_invalid_session(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        with pytest.raises(CodeSessionError, match="not found"):
            CodeTerminal(runtime, resume="code_missing")
        with pytest.raises(CodeValidationError, match="invalid code session id"):
            CodeTerminal(runtime, resume="not-a-code-session")


def test_resume_cli_flag_warns_about_stale_saved_metadata(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    gone = tmp_path / "gone-project"
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        _seed_session(
            runtime,
            "code_stale",
            workspace=str(gone),
            provider="ghost",
            model="bad model",
            messages=[("user", "old ask")],
        )
        code, out, _feeder, terminal = run_terminal(
            runtime, ["/quit"], resume="code_stale"
        )
        assert code == 0
        assert "Saved workspace unavailable" in out
        assert "using " in out
        assert "Saved provider 'ghost' is not a registered" in out
        assert "keeping 'opencode'" in out
        assert "Saved model selector 'bad model' is invalid; using default." in out
        assert terminal._session_id == "code_stale"
        assert terminal._workspace == Path.cwd().resolve()
        assert terminal._provider == "opencode"
        assert terminal._model is None


def test_resume_cli_flag_explicit_overrides_win(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    other = tmp_path / "project2"
    other.mkdir()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        _seed_session(
            runtime,
            "code_seed2",
            workspace=str(tmp_path / "gone"),
            provider="ghost",
            model="bad model",
            messages=[("user", "old ask")],
        )
        code, out, _feeder, terminal = _run(
            runtime,
            ["/quit"],
            resume="code_seed2",
            workspace=other,
            provider="opencode",
            model="opencode/muse#low",
        )
        assert code == 0
        assert "Saved workspace unavailable" not in out
        assert "Saved provider" not in out
        assert "Saved model selector" not in out
        assert terminal._workspace == other.resolve()
        assert terminal._provider == "opencode"
        assert terminal._model == "opencode/muse#low"


def test_diff_command_before_and_after_result(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[[completed("Changed the app.")]],
        diff={"files": [{"path": "app.py", "content": SECRET}]},
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime, ["/diff", "update app.py", "/diff", "/quit"]
        )
        assert code == 0
        assert "No diff available in this session yet." in out
        assert "Diff available — type /diff to review." in out
        assert "LAST DIFF · 1 file(s) changed" in out
        assert "app.py" in out
        assert SECRET not in out
        assert "[REDACTED:api_key]" in out


def test_truncated_or_missing_summary_is_handled(tmp_path: Path) -> None:
    provider = ScriptedProvider(scripts=[[completed("")]])
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime, ["do it", "/quit"]
        )
        assert code == 0
        assert "(executor finished without a summary)" in out


def test_untrusted_summary_control_characters_are_stripped(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[[completed("hello \x1b[31mred\x1b[0m world")]]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime, ["do it", "/quit"]
        )
        assert code == 0
        assert "\x1b" not in out
        assert "red" in out


def test_failed_delegation_renders_error_and_saves_notice(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                DelegationEvent(
                    kind=DelegationEventKind.FAILED,
                    message=f"executor exploded with {SECRET}",
                )
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, terminal = _run(
            runtime, ["break it", "/quit"]
        )
        assert code == 0
        assert "DELEGATION FAILED" in out
        assert "executor exploded" in out
        assert SECRET not in out
        assert "[REDACTED:api_key]" in out
        assert "state: failed" in out
        store = _reopen_store(runtime)
        try:
            messages = store.messages(terminal._session_id)
            assert [m.role for m in messages] == ["user", "notice"]
            assert messages[1].content.startswith("failed: executor exploded")
            assert SECRET not in messages[1].content
        finally:
            store.close()


@pytest.mark.parametrize(
    ("exc", "title", "notice_prefix"),
    [
        (DelegationValidationError("bad request"), "DELEGATION BLOCKED", "Blocked:"),
        (
            DelegationUnavailableError("delegation off"),
            "DELEGATION UNAVAILABLE",
            "Unavailable:",
        ),
        (
            ProviderUnavailableError("provider offline"),
            "DELEGATION FAILED",
            "Failed:",
        ),
        (
            RuntimeError(f"boom {SECRET}"),
            "DELEGATION FAILED",
            "Failed:",
        ),
    ],
)
def test_delegation_exception_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
    title: str,
    notice_prefix: str,
) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):

        def boom(_request: Any) -> Any:
            raise exc

        monkeypatch.setattr(runtime.delegation, "delegate", boom)
        code, out, _feeder, terminal = _run(
            runtime, ["do work", "/quit"]
        )
        assert code == 0
        assert title in out
        assert SECRET not in out
        store = _reopen_store(runtime)
        try:
            messages = store.messages(terminal._session_id)
            assert [m.role for m in messages] == ["user", "notice"]
            assert messages[1].content.startswith(notice_prefix)
            assert SECRET not in messages[1].content
        finally:
            store.close()


def test_cancelled_prompt_returns_to_prompt_and_saves_notice(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                permission(action="bash", permission_id="perm-cancel"),
                completed("never reached"),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        output: list[str] = []
        replies = iter(["do work", "/quit"])
        terminal = CodeTerminal(
            runtime,
            input_func=lambda _prompt: next(replies),
            output_func=output.append,
        )
        original_ask = terminal._ask
        calls = 0

        def ask(prompt: str) -> str:
            nonlocal calls
            calls += 1
            if calls == 2:
                assert "Approve this action?" in prompt
                raise KeyboardInterrupt  # interrupt the inline approval prompt
            return original_ask(prompt)

        terminal._ask = ask  # type: ignore[method-assign]
        code = terminal.run()
        out = "\n".join(output)
        assert code == 0
        assert "Cancelled. Your prompt is saved in this session." in out
        assert "Leaving the Observatory." in out
        store = _reopen_store(runtime)
        try:
            messages = store.messages(terminal._session_id)
            assert [(m.role, m.content) for m in messages] == [
                ("user", "do work"),
                ("notice", "Cancelled by user."),
            ]
        finally:
            store.close()


def test_corrupt_history_database_falls_back_to_memory(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        db = runtime.config.core.data_dir / DATABASE_NAME
        db.parent.mkdir(parents=True, exist_ok=True)
        payload = b"this is not a sqlite database"
        db.write_bytes(payload)

        code, out, _feeder, terminal = _run(
            runtime, ["/status", "/sessions", "/quit"]
        )
        assert code == 0
        assert "Local session history unavailable" in out
        assert "continuing in memory." in out
        assert "history     memory only" in out
        assert "(history is in memory only for this run)" in out
        assert "memory-only)." in out
        assert terminal._persistent is False
        assert db.read_bytes() == payload


def test_runtime_store_failure_switches_to_memory_mid_run(tmp_path: Path) -> None:
    provider = ScriptedProvider(scripts=[[completed("All tests pass.")]])

    class FailingAppendStore(CodeSessionStore):
        def append(self, *args: Any, **kwargs: Any) -> None:
            raise CodeSessionError("disk full")

    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        failing = FailingAppendStore(runtime.config.core.data_dir / DATABASE_NAME)
        output: list[str] = []
        feeder_answers = ["fix it", "/quit"]
        prompts: list[str] = []

        def fake_input(prompt: str) -> str:
            prompts.append(prompt)
            return feeder_answers.pop(0)

        terminal = CodeTerminal(
            runtime,
            workspace=runtime.config.tools.working_directory,
            input_func=fake_input,
            output_func=output.append,
            store=failing,
        )
        code = terminal.run()
        out = "\n".join(output)
        assert code == 0
        assert "Local session history unavailable (disk full)" in out
        assert "continuing in memory." in out
        assert "All tests pass." in out
        assert terminal._persistent is False


def test_eof_and_ctrl_c_exit_cleanly(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, _terminal = _run(runtime, [])
        assert code == 0
        assert "Leaving the Observatory." in out
        assert "(saved)." in out

        output: list[str] = []

        def interrupt(_prompt: str) -> str:
            raise KeyboardInterrupt

        terminal = CodeTerminal(
            runtime, input_func=interrupt, output_func=output.append
        )
        assert terminal.run() == 0
        assert "Leaving the Observatory." in "\n".join(output)


def test_colored_terminal_renders_banner(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        code, out, _feeder, _terminal = _run(
            runtime, ["/quit"], color=True
        )
        assert code == 0
        assert "\x1b[38;5;" in out
        assert "CODE OBSERVATORY" in out
