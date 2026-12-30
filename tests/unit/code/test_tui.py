"""Textual full-screen code TUI tests (offline pilot + widget checks)."""

from __future__ import annotations

import asyncio
import io
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from textual.widgets import ContentSwitcher

from greatsage.code.app import (
    SageCodeApp,
    run_code_tui,
)
from greatsage.code.cli import _use_fullscreen
from greatsage.code.sessions import DATABASE_NAME, CodeSessionStore
from greatsage.code.widgets import (
    HOME_EXAMPLES,
    ApprovalScreen,
    AssistantMessage,
    ExamplePrompt,
    NoticeLine,
    PanelBlock,
    ResultLine,
    SageInput,
    UserMessage,
    WorkingLine,
    logo_text,
)
from tests.unit.code.support import (
    ScriptedProvider,
    code_runtime,
    completed,
    permission,
)


def _render_text(widget: Any) -> str:
    renderable = widget.render()
    plain = getattr(renderable, "plain", None)
    return str(plain if plain is not None else renderable)


async def _wait_for(pilot: Any, predicate: Any, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await pilot.pause(0.05)
    raise AssertionError("condition was not met before timeout")


async def _wait_ready(pilot: Any, app: SageCodeApp) -> None:
    await _wait_for(
        pilot,
        lambda: not app._busy
        and not app.query_one("#prompt", SageInput).disabled
        and app.focused is app.query_one("#prompt", SageInput),
    )


async def _submit(pilot: Any, app: SageCodeApp, text: str) -> None:
    await _wait_ready(pilot, app)
    keys: list[str] = []
    for char in text:
        if char == " ":
            keys.append("space")
        elif char == "/":
            keys.append("slash")
        elif char == ".":
            keys.append("full_stop")
        elif char == "-":
            keys.append("minus")
        else:
            keys.append(char)
    await pilot.press(*keys, "enter")


async def _close_app(pilot: Any, app: SageCodeApp) -> None:
    """Quit an idle app so Textual's test context tears down promptly."""
    if app.is_running and not app.quitting:
        # Ctrl+C clears a non-empty composer first; clear it for teardown so
        # the next Ctrl+C exits immediately.
        try:
            prompt = app.query_one("#prompt", SageInput)
            if prompt.value:
                prompt.value = ""
        except Exception:
            pass
        await pilot.press("ctrl+c")
        await _wait_for(pilot, lambda: not app.is_running, timeout=5.0)


def _transcript_types(app: SageCodeApp) -> list[type]:
    return [type(child) for child in app.query_one("#transcript").children]


def _panel(app: SageCodeApp, title: str) -> PanelBlock | None:
    for child in app.query_one("#transcript").children:
        if isinstance(child, PanelBlock) and child.border_title == title:
            return child
    return None


def _screen_text(app: SageCodeApp, selector: str) -> str:
    return _render_text(app.query_one(selector))


# --- option gating ------------------------------------------------------------


def test_use_fullscreen_requires_tty_and_respects_plain_color_and_dumb_term(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeTTY(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr("greatsage.code.cli.sys.stdin", FakeTTY())
    monkeypatch.setattr("greatsage.code.cli.sys.stdout", FakeTTY())
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("TERM", raising=False)
    assert _use_fullscreen(SimpleNamespace(plain=False)) is True
    assert _use_fullscreen(SimpleNamespace(plain=True)) is False
    assert _use_fullscreen(SimpleNamespace(plain=False, no_color=True)) is False

    monkeypatch.setenv("NO_COLOR", "1")
    assert _use_fullscreen(SimpleNamespace(plain=False)) is False
    monkeypatch.delenv("NO_COLOR", raising=False)

    monkeypatch.setattr("greatsage.code.cli.sys.stdout", io.StringIO())
    assert _use_fullscreen(SimpleNamespace(plain=False)) is False

    monkeypatch.setattr("greatsage.code.cli.sys.stdout", FakeTTY())
    monkeypatch.setenv("TERM", "dumb")
    assert _use_fullscreen(SimpleNamespace(plain=False)) is False


# --- widgets ------------------------------------------------------------------


def test_logo_text_wide_and_compact() -> None:
    wide = logo_text(True).plain
    assert "█" in wide
    assert wide.count("\n") == 2
    assert logo_text(False).plain == "GREAT SAGE"


# --- app flows ----------------------------------------------------------------


def test_home_screen_examples_meta_and_click_fill(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _wait_ready(pilot, app)
                    switcher = app.query_one("#switcher", ContentSwitcher)
                    assert switcher.current == "home"
                    assert "GREAT SAGE" in _screen_text(app, "#brand")
                    assert "workspace" in _screen_text(app, "#home-cwd")
                    assert "● ready" in _screen_text(app, "#status")
                    assert "█" in _render_text(app.query_one("#logo"))
                    home_keys = _screen_text(app, "#home-keys")
                    assert "shift+tab" in home_keys and "mode" in home_keys
                    assert "ctrl+t" in home_keys and "variant" in home_keys
                    assert "ctrl+p" in home_keys and "commands" in home_keys
                    examples = list(app.query(ExamplePrompt))
                    assert len(examples) == len(HOME_EXAMPLES)
                    meta = _screen_text(app, "#prompt-meta")
                    assert "Build" in meta
                    assert "opencode" in meta
                    assert "(provider default)" in meta
                    hint = _screen_text(app, "#hint")
                    assert "/status" in hint
                    assert "opencode" in hint and "ready" in hint
                    gate = _screen_text(app, "#gate")
                    assert "policy gates" in gate
                    prompt = app.query_one("#prompt", SageInput)
                    assert "Ask anything" in prompt.placeholder
                    assert app.focused is prompt

                    assert await pilot.click(examples[1]) is True
                    await pilot.pause()
                    assert prompt.value == HOME_EXAMPLES[1]
                    assert app.focused is prompt
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_small_terminal_uses_compact_logo(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(52, 22)) as pilot:
                    await _wait_ready(pilot, app)
                    assert "GREAT SAGE" in _render_text(app.query_one("#logo"))
                    assert "● ready" in _screen_text(app, "#status")
                    # Session id is omitted in narrow headers.
                    header = _screen_text(app, "#status")
                    assert app.terminal._session_id not in header
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_prompt_delegates_renders_markdown_result_and_history(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                completed(
                    "Here is **bold** text and a list:\n\n"
                    "- one\n- two\n\n"
                    "```python\nprint('hi')\n```"
                )
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _submit(pilot, app, "fix tests")
                    await _wait_for(
                        pilot,
                        lambda: any(
                            isinstance(child, ResultLine)
                            for child in app.query_one("#transcript").children
                        ),
                    )
                    await _wait_ready(pilot, app)
                    assert app.query_one(
                        "#switcher", ContentSwitcher
                    ).current == "workspace-pane"
                    types = _transcript_types(app)
                    assert UserMessage in types
                    assert AssistantMessage in types
                    assert ResultLine in types
                    user = app.query_one(UserMessage)
                    assistant = app.query_one(AssistantMessage)
                    result = app.query_one(ResultLine)
                    assert "fix tests" in _render_text(user)
                    assert "bold" in str(assistant.source)
                    assert "print('hi')" in str(assistant.source)
                    result_text = _render_text(result)
                    assert "Build" in result_text
                    assert "opencode" in result_text
                    assert "failed" not in result_text
                    assert primary.prompted == [
                        ("sess-opencode-1", "fix tests", str(Path(tmp_path) / "workspace"))
                    ]
                    assert _screen_text(app, "#status").startswith("● ready")
                    hint = _screen_text(app, "#hint")
                    assert "/status" in hint
                    assert "Sage is working" not in hint

                    prompt = app.query_one("#prompt", SageInput)
                    await pilot.press("up")
                    assert prompt.value == "fix tests"
                    await pilot.press("down")
                    assert prompt.value == ""
                    await pilot.press("up")
                    await pilot.press("up")
                    assert prompt.value == "fix tests"
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_slash_commands_panels_home_reset_and_palette(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[[completed("Done with **markdown**.\n\n- item")]]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _submit(pilot, app, "first task")
                    await _wait_for(
                        pilot,
                        lambda: any(
                            isinstance(child, ResultLine)
                            for child in app.query_one("#transcript").children
                        ),
                    )
                    await _wait_ready(pilot, app)

                    await _submit(pilot, app, "/status")
                    await _wait_for(
                        pilot, lambda: _panel(app, "OBSERVATORY STATUS") is not None
                    )
                    await _wait_ready(pilot, app)
                    status = _panel(app, "OBSERVATORY STATUS")
                    assert status is not None
                    status_text = _render_text(status)
                    assert "session" in status_text
                    assert "critical denied" in status_text
                    assert "no standing approval" in status_text
                    assert "first task" not in status_text

                    await _submit(pilot, app, "/unknown")
                    await _wait_for(
                        pilot,
                        lambda: any(
                            "Unknown command" in _render_text(child)
                            for child in app.query(NoticeLine)
                        ),
                    )
                    await _wait_ready(pilot, app)

                    await _submit(pilot, app, "/help")
                    await _wait_for(pilot, lambda: _panel(app, "COMMAND PALETTE") is not None)
                    await _wait_ready(pilot, app)
                    help_text = _render_text(_panel(app, "COMMAND PALETTE"))
                    assert "/status" in help_text
                    assert "/quit" in help_text

                    await _submit(pilot, app, "/new")
                    await _wait_for(
                        pilot,
                        lambda: app.query_one("#switcher", ContentSwitcher).current
                        == "home",
                    )
                    await _wait_ready(pilot, app)
                    # /new clears the transcript back to the welcome screen; the
                    # "started" notice went to a toast instead of reviving chat.
                    assert len(app.query_one("#transcript").children) == 0
                    assert app.query_one(
                        "#switcher", ContentSwitcher
                    ).current == "home"
                    assert app.terminal._session_id != "code_cli_seed1"

                    commands = [
                        command
                        for command in app.get_system_commands(app.screen)
                        if command.title.startswith("Code:")
                    ]
                    titles = {command.title for command in commands}
                    assert "Code: status" in titles
                    assert "Code: help" in titles
                    assert "Code: new session" in titles
                    status_command = next(
                        command for command in commands if command.title == "Code: status"
                    )
                    status_command.callback()
                    await _wait_for(
                        pilot, lambda: _panel(app, "OBSERVATORY STATUS") is not None
                    )
                    await _wait_ready(pilot, app)
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_approval_modal_y_approves_once_and_closes(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                permission(
                    action="bash",
                    permission_id="perm-y",
                    description="run the test suite",
                ),
                completed("Fixed the bug."),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _submit(pilot, app, "fix the bug")
                    await _wait_for(
                        pilot, lambda: isinstance(app.screen, ApprovalScreen)
                    )
                    await pilot.pause(0.1)
                    modal = app.screen
                    assert isinstance(modal, ApprovalScreen)
                    assert app.focused is modal.query_one("#approval-reject")
                    card_text = "\n".join(
                        _render_text(child)
                        for child in modal.query(".approval-value")
                    )
                    assert "delegated bash" in card_text
                    assert "permission.bash" in card_text
                    assert "run the test suite" in card_text
                    assert "high" in card_text
                    assert "requires approval" in card_text
                    warning_text = _render_text(
                        modal.query_one(".approval-warning")
                    ).lower()
                    assert "once" in warning_text
                    assert "not remembered" in warning_text
                    assert modal.query_one("#approval-card").has_class("risk-high")
                    assert app.query_one("#prompt", SageInput).disabled is True
                    composer = app.query_one("#composer")
                    assert composer.has_class("busy")
                    assert "working" in _screen_text(app, "#status")
                    assert "Ctrl+C" in _screen_text(app, "#hint")
                    assert len(list(app.query(WorkingLine))) == 1

                    await pilot.press("y")
                    await _wait_for(
                        pilot,
                        lambda: not isinstance(app.screen, ApprovalScreen)
                        and any(
                            isinstance(child, ResultLine)
                            for child in app.query_one("#transcript").children
                        ),
                    )
                    await _wait_ready(pilot, app)
                    assert primary.responded == [
                        ("sess-opencode-1", "perm-y", True)
                    ]
                    assert len(list(app.query(ApprovalScreen))) == 0
                    assert len(list(app.query(WorkingLine))) == 0
                    assert app.query_one("#prompt", SageInput).disabled is False
                    assert not composer.has_class("busy")
                    assert "● ready" in _screen_text(app, "#status")
                    assert "Fixed the bug." in str(
                        app.query_one(AssistantMessage).source
                    )
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_approval_modal_default_enter_and_escape_deny(tmp_path: Path) -> None:
    for key, expected_approval in (("enter", False), ("escape", False), ("n", False)):
        provider = ScriptedProvider(
            scripts=[
                [
                    permission(
                        action="edit",
                        permission_id="perm-deny",
                        description="edit hi.py",
                    ),
                    completed("Denied but continued."),
                ]
            ]
        )
        with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
            app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

            async def scenario() -> None:
                try:
                    async with app.run_test(size=(120, 36)) as pilot:
                        await _submit(pilot, app, "edit the file")
                        await _wait_for(
                            pilot, lambda: isinstance(app.screen, ApprovalScreen)
                        )
                        await pilot.pause(0.05)
                        await pilot.press(key)
                        await _wait_for(
                            pilot,
                            lambda: not isinstance(app.screen, ApprovalScreen)
                            and any(
                                isinstance(child, ResultLine)
                                for child in app.query_one("#transcript").children
                            ),
                        )
                        await _wait_ready(pilot, app)
                        assert primary.responded == [
                            ("sess-opencode-1", "perm-deny", expected_approval)
                        ]
                        await _close_app(pilot, app)
                finally:
                    app.shutdown_worker()

            asyncio.run(scenario())


def test_approval_modal_buttons_and_independent_permissions(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                permission(
                    action="bash",
                    permission_id="perm-one",
                    description="run tests",
                ),
                permission(
                    action="edit",
                    permission_id="perm-two",
                    path=str(Path(tmp_path) / "workspace" / "hi.py"),
                    description="edit hi.py",
                ),
                completed("Both decided."),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _submit(pilot, app, "do both")
                    await _wait_for(
                        pilot, lambda: isinstance(app.screen, ApprovalScreen)
                    )
                    await pilot.pause(0.05)
                    modal = app.screen
                    assert isinstance(modal, ApprovalScreen)
                    assert await pilot.click("#approval-approve") is True
                    await _wait_for(
                        pilot,
                        lambda: isinstance(app.screen, ApprovalScreen)
                        and "permission.edit"
                        in "\n".join(
                            _render_text(child)
                            for child in app.screen.query(".approval-value")
                        ),
                    )
                    await pilot.pause(0.05)
                    modal2 = app.screen
                    assert isinstance(modal2, ApprovalScreen)
                    second_values = "\n".join(
                        _render_text(child)
                        for child in modal2.query(".approval-value")
                    )
                    assert "permission.edit" in second_values
                    assert "hi.py" in second_values
                    assert modal2.query_one("#approval-card").has_class("risk-normal")
                    assert await pilot.click("#approval-reject") is True
                    await _wait_for(
                        pilot,
                        lambda: not isinstance(app.screen, ApprovalScreen)
                        and any(
                            isinstance(child, ResultLine)
                            for child in app.query_one("#transcript").children
                        ),
                    )
                    await _wait_ready(pilot, app)
                    assert primary.responded == [
                        ("sess-opencode-1", "perm-one", True),
                        ("sess-opencode-1", "perm-two", False),
                    ]
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_approval_modal_unknown_key_keeps_gate_open(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                permission(
                    action="edit",
                    permission_id="perm-wait",
                    description="edit hi.py",
                ),
                completed("Done."),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _submit(pilot, app, "edit")
                    await _wait_for(
                        pilot, lambda: isinstance(app.screen, ApprovalScreen)
                    )
                    await pilot.pause(0.05)
                    await pilot.press("a")
                    await pilot.pause(0.1)
                    assert isinstance(app.screen, ApprovalScreen)
                    assert primary.responded == []
                    await pilot.press("escape")
                    await _wait_for(
                        pilot,
                        lambda: not isinstance(app.screen, ApprovalScreen)
                        and any(
                            isinstance(child, ResultLine)
                            for child in app.query_one("#transcript").children
                        ),
                    )
                    await _wait_ready(pilot, app)
                    assert primary.responded == [
                        ("sess-opencode-1", "perm-wait", False)
                    ]
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_ctrl_c_on_approval_cancels_delegation_and_recovers(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        scripts=[
            [
                permission(
                    action="bash",
                    permission_id="perm-cancel",
                    description="run something long",
                ),
                completed("should not finish"),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _submit(pilot, app, "long task")
                    await _wait_for(
                        pilot, lambda: isinstance(app.screen, ApprovalScreen)
                    )
                    await pilot.pause(0.05)
                    await pilot.press("ctrl+c")
                    await _wait_for(
                        pilot,
                        lambda: not isinstance(app.screen, ApprovalScreen)
                        and not app._busy
                        and not app.query_one("#prompt", SageInput).disabled,
                        timeout=8.0,
                    )
                    notices = [
                        _render_text(child) for child in app.query(NoticeLine)
                    ]
                    assert any("Cancelled" in text for text in notices)
                    assert app._cancelling is False
                    assert "● ready" in _screen_text(app, "#status")

                    # The session recovers: the next delegated prompt works.
                    await _submit(pilot, app, "next task")
                    await _wait_for(
                        pilot,
                        lambda: any(
                            isinstance(child, ResultLine)
                            for child in app.query_one("#transcript").children
                        ),
                    )
                    await _wait_ready(pilot, app)
                    assert len(provider.prompted) == 2
                    assert provider.prompted[1][1] == "next task"
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_notice_and_error_panels_render_through_view(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(100, 30)) as pilot:
                    await _wait_ready(pilot, app)
                    app.ui_notice("heads up", "warn")
                    app.ui_error("BLOCKED", "path outside allowed roots")
                    await pilot.pause(0.1)
                    assert app.query_one(
                        "#switcher", ContentSwitcher
                    ).current == "workspace-pane"
                    notice = app.query_one(NoticeLine)
                    assert "heads up" in _render_text(notice)
                    panel = app.query_one(PanelBlock)
                    assert panel.border_title == "BLOCKED"
                    assert "path outside allowed roots" in _render_text(panel)
                    assert panel.has_class("tone-danger")
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_resume_renders_saved_messages_and_warnings(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        db = runtime.config.core.data_dir / DATABASE_NAME
        store = CodeSessionStore(db)
        store.open()
        try:
            store.start_session(
                "code_cli_seed1",
                workspace=str(Path(tmp_path) / "workspace"),
                provider="opencode",
                model="opencode/muse#high",
            )
            store.append("code_cli_seed1", "user", "seeded question")
            store.append("code_cli_seed1", "assistant", "seeded answer")
        finally:
            store.close()
        app = SageCodeApp(
            runtime,
            workspace=str(Path(tmp_path) / "workspace"),
            resume="code_cli_seed1",
        )

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _wait_for(
                        pilot,
                        lambda: len(app.query_one("#transcript").children) >= 3,
                    )
                    await _wait_ready(pilot, app)
                    assert app.query_one(
                        "#switcher", ContentSwitcher
                    ).current == "workspace-pane"
                    types = _transcript_types(app)
                    assert UserMessage in types
                    assert AssistantMessage in types
                    assert any(
                        "seeded question" in _render_text(child)
                        for child in app.query(UserMessage)
                    )
                    assert any(
                        "seeded answer" in str(child.source)
                        for child in app.query(AssistantMessage)
                    )
                    notices = [
                        _render_text(child) for child in app.query(NoticeLine)
                    ]
                    assert any(
                        "Resumed code_cli_seed1 · 2 message(s)" in text
                        for text in notices
                    )
                    meta = _screen_text(app, "#prompt-meta")
                    assert "opencode/muse#high" in meta
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_ctrl_c_when_idle_quits_app(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(100, 30)) as pilot:
                    await _wait_ready(pilot, app)
                    await pilot.press("ctrl+c")
                    await _wait_for(pilot, lambda: not app.is_running, timeout=5.0)
                    assert app.quitting is True
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())
        assert app.terminal_error is None


def test_ctrl_c_copies_selected_text_then_next_ctrl_c_quits(tmp_path: Path) -> None:
    provider = ScriptedProvider(scripts=[[completed("All good.")]])
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _submit(pilot, app, "fix tests")
                    await _wait_for(
                        pilot,
                        lambda: any(
                            isinstance(child, ResultLine)
                            for child in app.query_one("#transcript").children
                        ),
                    )
                    await _wait_ready(pilot, app)
                    user = app.query_one(UserMessage)
                    app.screen._select_all_in_widget(user)
                    assert app.screen.get_selected_text() == "fix tests"

                    await pilot.press("ctrl+c")
                    await pilot.pause(0.2)
                    assert app.is_running is True
                    assert app.clipboard == "fix tests"
                    assert app.screen.selections == {}

                    await pilot.press("ctrl+c")
                    await _wait_for(pilot, lambda: not app.is_running, timeout=5.0)
                    assert app.quitting is True
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())
        assert app.terminal_error is None


def test_ctrl_c_copies_selected_input_text_instead_of_quitting(
    tmp_path: Path,
) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _wait_ready(pilot, app)
                    prompt = app.query_one("#prompt", SageInput)
                    prompt.value = "copy this prompt"
                    prompt.selection = (0, 4)
                    await pilot.pause(0.05)
                    await pilot.press("ctrl+c")
                    await pilot.pause(0.2)
                    assert app.is_running is True
                    assert app.clipboard == "copy"
                    assert app.quitting is False
                    prompt.selection = (4, 4)
                    # With no selection left, Ctrl+C clears a non-empty prompt
                    # before a subsequent Ctrl+C quits.
                    await pilot.press("ctrl+c")
                    await pilot.pause(0.2)
                    assert app.is_running is True
                    assert app.quitting is False
                    assert prompt.value == ""
                    await pilot.press("ctrl+c")
                    await _wait_for(pilot, lambda: not app.is_running, timeout=5.0)
                    assert app.quitting is True
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_ctrl_c_copies_selection_while_busy_without_cancelling(
    tmp_path: Path,
) -> None:
    provider = ScriptedProvider(scripts=[[completed("Done after release.")]])
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        original = runtime.delegation.delegate
        started = threading.Event()
        release = threading.Event()

        def stalled_delegate(request: Any) -> Any:
            started.set()
            release.wait(5.0)
            return original(request)

        runtime.delegation.delegate = stalled_delegate  # type: ignore[method-assign]
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _submit(pilot, app, "held task")
                    await _wait_for(pilot, lambda: started.is_set() and app._busy)
                    assert app.query_one("#prompt", SageInput).disabled is True
                    user = app.query_one(UserMessage)
                    app.screen._select_all_in_widget(user)

                    await pilot.press("ctrl+c")
                    await pilot.pause(0.2)
                    assert app.is_running is True
                    assert app._busy is True
                    assert app._cancelling is False
                    assert app.terminal._cancel_event.is_set() is False
                    assert app.clipboard == "held task"
                    assert app.screen.selections == {}

                    release.set()
                    await _wait_for(
                        pilot,
                        lambda: not app._busy
                        and any(
                            isinstance(child, ResultLine)
                            for child in app.query_one("#transcript").children
                        ),
                    )
                    await _wait_ready(pilot, app)
                    await _close_app(pilot, app)
            finally:
                release.set()
                app.shutdown_worker()

        asyncio.run(scenario())


def test_approval_modal_shows_redacted_request_description(tmp_path: Path) -> None:
    secret = "sk-" + "e" * 24
    provider = ScriptedProvider(
        scripts=[
            [
                permission(
                    action="bash",
                    permission_id="perm-desc",
                    description=f"run pytest\nwith token {secret}",
                ),
                completed("Denied."),
            ]
        ]
    )
    with code_runtime(tmp_path, provider=provider) as (runtime, primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            try:
                async with app.run_test(size=(120, 36)) as pilot:
                    await _submit(pilot, app, "test")
                    await _wait_for(
                        pilot, lambda: isinstance(app.screen, ApprovalScreen)
                    )
                    await pilot.pause(0.05)
                    modal = app.screen
                    assert isinstance(modal, ApprovalScreen)
                    card_text = "\n".join(
                        _render_text(child)
                        for child in modal.query(".approval-value")
                    )
                    assert "run pytest with token" in card_text
                    assert secret not in card_text
                    assert "\nwith token" not in card_text
                    await pilot.press("n")
                    await _wait_for(
                        pilot,
                        lambda: not isinstance(app.screen, ApprovalScreen)
                        and any(
                            isinstance(child, ResultLine)
                            for child in app.query_one("#transcript").children
                        ),
                    )
                    await _wait_ready(pilot, app)
                    assert primary.responded == [
                        ("sess-opencode-1", "perm-desc", False)
                    ]
                    await _close_app(pilot, app)
            finally:
                app.shutdown_worker()

        asyncio.run(scenario())


def test_late_view_updates_are_ignored_after_quit(tmp_path: Path) -> None:
    provider = ScriptedProvider()
    with code_runtime(tmp_path, provider=provider) as (runtime, _primary, _bus):
        app = SageCodeApp(runtime, workspace=str(Path(tmp_path) / "workspace"))

        async def scenario() -> None:
            async with app.run_test(size=(90, 28)) as pilot:
                await _wait_ready(pilot, app)
                await _close_app(pilot, app)
            app.shutdown_worker()
            app._view.message("assistant", "late message")
            app._view.notice("late notice")
            app._view.progress("late progress")

        asyncio.run(scenario())
        assert app.quitting is True


def test_run_code_tui_prints_farewell_and_propagates_worker_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    shutdown_calls: list[bool] = []
    created: list[dict[str, Any]] = []

    class FakeApp:
        def __init__(self, runtime: Any, **kwargs: Any) -> None:
            created.append({"runtime": runtime, **kwargs})
            self.terminal = SimpleNamespace(
                farewell_text=lambda: "Leaving the Observatory. Session x (saved)."
            )
            self.terminal_error: BaseException | None = None

        def run(self) -> None:
            return None

        def shutdown_worker(self) -> None:
            shutdown_calls.append(True)

    runtime = object()
    monkeypatch.setattr("greatsage.code.app.SageCodeApp", FakeApp)
    code = run_code_tui(
        runtime,
        workspace="C:/work/demo",
        provider="opencode",
        model="opencode/muse#high",
        resume="code_x",
        color=True,
    )
    captured = capsys.readouterr()
    assert code == 0
    assert shutdown_calls == [True]
    assert "Leaving the Observatory." in captured.out
    assert created == [
        {
            "runtime": runtime,
            "workspace": "C:/work/demo",
            "provider": "opencode",
            "model": "opencode/muse#high",
            "resume": "code_x",
            "color": True,
        }
    ]

    class FailingApp(FakeApp):
        def __init__(self, runtime: Any, **kwargs: Any) -> None:
            super().__init__(runtime, **kwargs)
            self.terminal_error = ValueError("delegation blew up")

    monkeypatch.setattr("greatsage.code.app.SageCodeApp", FailingApp)
    with pytest.raises(ValueError, match="delegation blew up"):
        run_code_tui(runtime, workspace="C:/work/demo")
    assert shutdown_calls == [True, True]
