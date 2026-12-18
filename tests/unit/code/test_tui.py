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
        screen.write("\n  ✦ hello from sage\n  second line")
        rendered = strip_ansi(stream.getvalue())
        assert "GREAT SAGE" in rendered
        assert "CODE OBSERVATORY" in rendered
        assert "workspace C:/work/demo" in rendered
        assert "provider opencode · ready" in rendered
        assert "model opencode/model#medium" in rendered
        assert "session code_abc123" in rendered
        assert "hello from sage" in rendered
        assert "/help commands" in rendered
        screen.write("Leaving the Observatory. Session code_abc123 (saved).")

    output = stream.getvalue()
    assert output.index("\x1b[?1049h") < output.index("\x1b[?1049l")
    assert output.rstrip().endswith("Leaving the Observatory. Session code_abc123 (saved).")
    assert "\x1b[38;5;" in output  # colored chrome present
    assert "\x1b[48;5;" in output  # bars use background fill
    restored = output[output.index("\x1b[?1049l") :]
    assert "hello from sage" in strip_ansi(restored)  # scrollback restored
    assert strip_ansi(restored).rstrip().endswith("(saved).")


def test_screen_ask_echoes_answer_and_switches_approval_hint() -> None:
    stream = io.StringIO()
    calls: list[str] = []

    def fake_input(prompt: str) -> str:
        calls.append(prompt)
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
        assert calls == [""]  # prompt is rendered into the fixed composer
        assert "Approve this action? [y/N]" in chunk
        assert "y/yes allows this one action" in chunk
        assert any("gate › y" in strip_ansi(line) for line in screen.lines)
        assert "\x1b[22;1H" in stream.getvalue()  # input row on a 24-row screen
        assert stream.getvalue().endswith("\x1b[?25h")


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
        tail = strip_ansi(stream.getvalue()[-600:])
        assert "›" in tail
        assert "y/yes allows this one action" not in tail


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
        assert "line-25" in chunk  # newest viewport window kept
        assert "line-24" not in chunk

        update_start = len(stream.getvalue())
        screen.set_context_provider(
            lambda: {"provider": "second", "provider_state": "degraded"}
        )
        chunk = strip_ansi(stream.getvalue()[update_start:])
        assert "provider second · degraded" in chunk
        assert "provider first" not in chunk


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
        screen.ask("sage › ")
    output = stream.getvalue()
    assert "\x1b[38;5;" not in output
    assert "\x1b[48;5;" not in output
    assert "\x1b[?1049h" in output and "\x1b[?1049l" in output
    assert "plain output" in strip_ansi(output)


def test_screen_renders_boxed_composer_and_scroll_indicator() -> None:
    stream = io.StringIO()
    screen = ObservatoryScreen(
        color=False,
        stream=stream,
        input_func=lambda _prompt: "",
        context_provider=_context,
        size_provider=lambda: (80, 12),
    )
    with screen:
        for index in range(30):
            screen.write(f"line-{index:02d}")
        rendered = strip_ansi(stream.getvalue())
        assert "╭─ message" in rendered
        assert "╰" in rendered
        assert "↑" in rendered and "earlier" in rendered
        assert "policy gates active" in rendered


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


def test_screen_echoes_user_prompt_as_a_block() -> None:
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
    assert any("▌ you" in line for line in lines)
    assert any("review hi.py" in line for line in lines)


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
        assert "◇ working" in strip_ansi(stream.getvalue()[before:])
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
