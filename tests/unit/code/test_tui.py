"""Full-screen Observatory TUI tests (pure rendering, StringIO streams)."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest

from greatsage.code.cli import _use_fullscreen
from greatsage.code.tui import (
    ObservatoryScreen,
    strip_ansi,
    visible_width,
    wrap_ansi,
)


def _context() -> dict[str, str]:
    return {
        "workspace": "C:/work/demo",
        "provider": "opencode",
        "provider_state": "ready",
        "model": "opencode/model#medium",
        "session": "code_abc123",
    }


def test_wrap_ansi_preserves_sgr_state_and_width() -> None:
    line = "\x1b[38;5;79m" + "abcdefghij" + "\x1b[0m"
    rows = wrap_ansi(line, 8)
    assert [strip_ansi(row) for row in rows] == ["abcdefgh", "ij"]
    assert all(visible_width(row) <= 8 for row in rows)
    assert rows[1].startswith("\x1b[38;5;79m")
    assert rows[1].endswith("\x1b[0m")


def test_screen_lifecycle_renders_chrome_and_restores_terminal() -> None:
    stream = io.StringIO()

    def fake_input(_prompt: str) -> str:
        raise EOFError

    screen = ObservatoryScreen(
        color=True,
        stream=stream,
        input_func=fake_input,
        context_provider=_context,
        size_provider=lambda: (90, 24),
    )
    with screen:
        assert "\x1b[?1049h" in stream.getvalue()
        home = strip_ansi(stream.getvalue())
        assert "G R E A T   S A G E" in home
        assert "C O D E   O B S E R V A T O R Y" in home
        assert "review this file" in home
        screen.write("\n  hello from sage\n  second line")
        rendered = strip_ansi(stream.getvalue())
        assert "# C:/work/demo" in rendered
        assert "● ready" in rendered
        assert "code_abc123" in rendered
        assert "Sage  opencode · ready" in rendered
        assert "model opencode/model#medium" in rendered
        assert "hello from sage" in rendered
        assert "/help commands" in rendered
        assert "policy gates active" in rendered
        screen.write("Leaving the Observatory. Session code_abc123 (saved).")

    output = stream.getvalue()
    assert output.index("\x1b[?1049h") < output.index("\x1b[?1049l")
    assert output.rstrip().endswith("Leaving the Observatory. Session code_abc123 (saved).")
    assert "\x1b[38;5;" in output  # colored chrome present
    assert "\x1b[48;5;234m" in output  # raised panels use a dark surface
    restored = output[output.index("\x1b[?1049l") :]
    assert "hello from sage" in strip_ansi(restored)  # scrollback restored
    assert strip_ansi(restored).rstrip().endswith("(saved).")


def test_screen_renders_home_welcome_when_empty() -> None:
    stream = io.StringIO()
    screen = ObservatoryScreen(
        color=False,
        stream=stream,
        input_func=lambda _prompt: "",
        context_provider=_context,
        size_provider=lambda: (100, 30),
    )
    with screen:
        rendered = strip_ansi(stream.getvalue())
        assert "G R E A T   S A G E" in rendered
        assert "C O D E   O B S E R V A T O R Y" in rendered
        assert "Ask for a change" in rendered
        assert "Try asking" in rendered
        assert "fix the failing tests" in rendered
        assert "/help commands" in rendered


def test_screen_ask_echoes_answer_and_switches_approval_hint() -> None:
    stream = io.StringIO()
    calls: list[str] = []
    seen: list[tuple[str, bool, bool]] = []

    def fake_input(prompt: str) -> str:
        calls.append(prompt)
        seen.append(
            (
                prompt,
                "\x1b[?25h" in stream.getvalue(),
                "! Approve this action? [y/N]" in strip_ansi(stream.getvalue()),
            )
        )
        return "y"

    screen = ObservatoryScreen(
        color=False,
        stream=stream,
        input_func=fake_input,
        context_provider=_context,
        size_provider=lambda: (80, 24),
    )
    with screen:
        before = len(stream.getvalue())
        prompt = "  Approve this action? [y/N] "
        answer = screen.ask(prompt)
        chunk = strip_ansi(stream.getvalue()[before:])
        assert answer == "y"
        assert calls == [""]  # prompt is rendered into the composer panel
        assert seen and seen[0][0] == ""
        assert seen[0][1] is True  # cursor shown while editing
        assert seen[0][2] is True  # approval question inside the composer
        assert "Approve this action? [y/N]" in chunk
        assert "y/yes allows this one action" in chunk
        assert any("gate › y" in strip_ansi(line) for line in screen.lines)
        assert "\x1b[22;" in stream.getvalue()  # input row on a 24-row screen


def test_screen_ask_keyboard_interrupt_clears_prompt_and_reraises() -> None:
    stream = io.StringIO()

    def interrupt(_prompt: str) -> str:
        raise KeyboardInterrupt

    screen = ObservatoryScreen(
        color=False,
        stream=stream,
        input_func=interrupt,
        context_provider=_context,
        size_provider=lambda: (80, 24),
    )
    with screen:
        with pytest.raises(KeyboardInterrupt):
            screen.ask("  Approve this action? [y/N] ")
        tail = strip_ansi(stream.getvalue()[-1200:])
        assert "›" in tail
        assert "y/yes allows this one action" not in tail
        assert "policy gates active" in tail


def test_screen_viewport_keeps_latest_lines_and_updates_context() -> None:
    stream = io.StringIO()
    screen = ObservatoryScreen(
        color=False,
        stream=stream,
        input_func=lambda _prompt: "",
        context_provider=lambda: {"provider": "first", "provider_state": "ready"},
        size_provider=lambda: (80, 14),
    )
    with screen:
        for index in range(30):
            screen.write(f"line-{index:02d}")
        start = len(stream.getvalue())
        screen.write("final-line")
        chunk = strip_ansi(stream.getvalue()[start:])
        assert "final-line" in chunk
        assert "line-00" not in chunk  # oldest scrolled out of the viewport
        assert "line-24" in chunk  # newest viewport window kept
        assert "line-23" not in chunk

        update_start = len(stream.getvalue())
        screen.set_context_provider(
            lambda: {"provider": "second", "provider_state": "degraded"}
        )
        chunk = strip_ansi(stream.getvalue()[update_start:])
        assert "second" in chunk
        assert "degraded" in chunk
        assert "first" not in chunk


def test_screen_plain_mode_has_no_color_sequences() -> None:
    stream = io.StringIO()
    screen = ObservatoryScreen(
        color=False,
        stream=stream,
        input_func=lambda _prompt: "",
        context_provider=_context,
        size_provider=lambda: (80, 24),
    )
    with screen:
        screen.write("plain output")
        screen.ask("you › ")
    output = stream.getvalue()
    assert "\x1b[38;5;" not in output
    assert "\x1b[48;5;" not in output
    assert "\x1b[?1049h" in output and "\x1b[?1049l" in output
    assert "plain output" in strip_ansi(output)


def test_screen_renders_raised_panels_and_metadata_in_color() -> None:
    stream = io.StringIO()
    screen = ObservatoryScreen(
        color=True,
        stream=stream,
        input_func=lambda _prompt: "",
        context_provider=_context,
        size_provider=lambda: (100, 24),
    )
    with screen:
        screen.add_message("user", "please fix the tests")
        screen.add_message("assistant", "All tests pass.")
        rendered = strip_ansi(stream.getvalue())
        assert "# C:/work/demo" in rendered
        assert "● ready" in rendered
        assert "Sage  opencode · ready" in rendered
        assert "model opencode/model#medium" in rendered
        assert "please fix the tests" in rendered
        assert "All tests pass." in rendered
        output = stream.getvalue()
        assert "\x1b[48;5;234;38;5;180m▌" in output  # user panel gold bar
        assert "\x1b[48;5;234;38;5;114m▌" in output  # composer sage bar
        assert "\x1b[38;5;255m  All tests pass." in output


def test_screen_echoes_denied_approval_without_answer() -> None:
    stream = io.StringIO()
    screen = ObservatoryScreen(
        color=False,
        stream=stream,
        input_func=lambda _prompt: "",
        context_provider=_context,
        size_provider=lambda: (80, 24),
    )
    with screen:
        screen.ask("  Approve this action? [y/N] ")
    lines = [strip_ansi(line) for line in screen.lines]
    assert any("gate › (no answer — denied)" in line for line in lines)


def test_screen_echoes_user_prompt_as_a_panel() -> None:
    stream = io.StringIO()
    screen = ObservatoryScreen(
        color=False,
        stream=stream,
        input_func=lambda _prompt: "review hi.py",
        context_provider=_context,
        size_provider=lambda: (80, 24),
    )
    with screen:
        screen.ask("you › ")
    lines = [strip_ansi(line) for line in screen.lines]
    assert any(line.startswith("▌") for line in lines)
    assert any("▌" in line and "review hi.py" in line for line in lines)


def test_screen_echoes_slash_commands_without_user_panel() -> None:
    stream = io.StringIO()
    screen = ObservatoryScreen(
        color=False,
        stream=stream,
        input_func=lambda _prompt: "/help",
        context_provider=_context,
        size_provider=lambda: (80, 24),
    )
    with screen:
        screen.ask("you › ")
    lines = [strip_ansi(line) for line in screen.lines]
    assert any("› /help" in line for line in lines)
    assert not any("▌" in line and "/help" in line for line in lines)


def test_screen_busy_status_appears_and_clears_on_input() -> None:
    stream = io.StringIO()
    screen = ObservatoryScreen(
        color=False,
        stream=stream,
        input_func=lambda _prompt: "",
        context_provider=_context,
        size_provider=lambda: (80, 24),
    )
    with screen:
        before = len(stream.getvalue())
        screen.write("  ◇ Sage is working with OpenCode…")
        rendered = strip_ansi(stream.getvalue()[before:])
        assert "◇ working" in rendered
        assert "Ctrl+C cancel" in rendered
        before = len(stream.getvalue())
        screen.ask("you › ")
        rendered = strip_ansi(stream.getvalue()[before:])
        assert "◇ working" not in rendered
        assert "● ready" in rendered


def test_use_fullscreen_requires_tty_and_respects_plain_and_dumb_term(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeTTY(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr("greatsage.code.cli.sys.stdin", FakeTTY())
    monkeypatch.setattr("greatsage.code.cli.sys.stdout", FakeTTY())
    monkeypatch.delenv("TERM", raising=False)
    assert _use_fullscreen(SimpleNamespace(plain=False)) is True
    assert _use_fullscreen(SimpleNamespace(plain=True)) is False

    monkeypatch.setattr("greatsage.code.cli.sys.stdout", io.StringIO())
    assert _use_fullscreen(SimpleNamespace(plain=False)) is False

    monkeypatch.setattr("greatsage.code.cli.sys.stdout", FakeTTY())
    monkeypatch.setenv("TERM", "dumb")
    assert _use_fullscreen(SimpleNamespace(plain=False)) is False
