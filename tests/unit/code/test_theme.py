"""Observatory terminal theme tests (pure rendering, no runtime)."""

from __future__ import annotations

import io
from types import SimpleNamespace

from greatsage.code.theme import (
    ObservatoryTheme,
    clean_terminal_text,
    enable_virtual_terminal,
    should_use_color,
)


def test_plain_theme_uses_no_ansi_codes() -> None:
    theme = ObservatoryTheme(color=False, width=72)
    banner = theme.banner(
        workspace="C:/work",
        provider="opencode",
        provider_state="ready",
        model="opencode/muse#high",
        session_id="code_abc",
    )
    text = "\n".join(
        [
            banner,
            theme.sage_message("All tests pass."),
            theme.approval_card(
                SimpleNamespace(
                    tool_name="delegated edit",
                    tool_id="permission.edit",
                    description="edit C:/work/a.py",
                    risk_level="medium",
                    reason="requires approval",
                    arguments_preview='{"path": "C:/work/a.py"}',
                )
            ),
            theme.help_panel([("/help", "show commands"), ("/quit", "leave")]),
            theme.progress_line("working"),
            theme.notice("saved", tone="sage"),
        ]
    )
    assert "\x1b[" not in text
    assert "GREAT SAGE · CODE OBSERVATORY" in banner
    assert "C:/work" in banner
    assert "opencode/muse#high" in banner
    assert "PERMISSION GATE" in text
    assert "delegated edit" in text
    assert "request  edit C:/work/a.py" in text
    assert "COMMAND PALETTE" in text


def test_colored_theme_paints_chrome_but_not_untrusted_content() -> None:
    theme = ObservatoryTheme(color=True, width=72)
    painted = theme.sage_message("model output \x1b[31mred\x1b[0m")
    assert "\x1b[38;5;" in painted  # chrome color present
    assert "\x1b[31m" not in painted  # model escape sequence neutralized
    assert "model output" in painted


def test_control_characters_are_removed_from_untrusted_text() -> None:
    cleaned = clean_terminal_text("hello\x1b[2J\x07 world\nnext\tcol")
    assert cleaned == "hello[2J world\nnext\tcol"


def test_progress_line_truncates_and_collapses_whitespace() -> None:
    theme = ObservatoryTheme(color=False, width=72)
    line = theme.progress_line("a" * 1200 + "\n b")
    assert len(line) < 1100
    assert "[truncated]" in line
    assert "\n" not in line
    assert theme.progress_line("   ") == ""


def test_panel_wraps_long_lines_to_width() -> None:
    theme = ObservatoryTheme(color=False, width=60)
    panel = theme.panel("TEST", ["word " * 40])
    assert "TEST" in panel
    lines = panel.splitlines()
    assert len(lines) > 4
    assert all(len(line) <= 60 for line in lines)


def test_should_use_color_requires_tty_and_respects_opt_out(
    monkeypatch,
) -> None:
    tty = SimpleNamespace(isatty=lambda: True)
    non_tty = io.StringIO()
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    assert should_use_color(tty) is True
    assert should_use_color(non_tty) is False
    assert should_use_color(tty, no_color=True) is False
    monkeypatch.setenv("NO_COLOR", "1")
    assert should_use_color(tty) is False
    monkeypatch.setenv("TERM", "dumb")
    monkeypatch.delenv("NO_COLOR")
    assert should_use_color(tty) is False


def test_enable_virtual_terminal_is_safe_for_non_tty() -> None:
    enable_virtual_terminal(io.StringIO())  # must never raise in tests
