"""CLI wiring for the interactive code terminal (``greatsage code``)."""

from __future__ import annotations

import builtins
import io
import sys
from pathlib import Path

import pytest

from greatsage.cli import EXIT_FAILURE, EXIT_INVALID, EXIT_OK, main
from greatsage.code.sessions import DATABASE_NAME, CodeSessionStore
from greatsage.code.tui import strip_ansi

SESSION = "code_cli_seed1"


def _feed(monkeypatch: pytest.MonkeyPatch, answers: list[str]) -> None:
    remaining = list(answers)

    def fake_input(_prompt: str = "") -> str:
        if not remaining:
            raise EOFError
        return remaining.pop(0)

    monkeypatch.setattr(builtins, "input", fake_input)


def test_help_lists_code_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "code" in out
    assert "interactive coding terminal" in out


def test_code_subcommand_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["code", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--workspace" in out
    assert "--provider" in out
    assert "--model" in out
    assert "--resume" in out
    assert "--no-color" in out
    assert "--plain" in out


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--workspace", "MISSING_DIR"], "workspace does not exist"),
        (["--model", "bad model"], "model selector must not contain spaces"),
        (["--resume", "not-a-code-session"], "invalid code session id"),
        (["--provider", "bad name"], "provider name must be 1-64 letters"),
    ],
)
def test_invalid_arguments_exit_before_runtime(
    valid_config_yaml: Path,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    message: str,
) -> None:
    resolved: list[str] = []
    for item in args:
        resolved.append(
            str(valid_config_yaml.parent / "missing-dir")
            if item == "MISSING_DIR"
            else item
        )
    code = main(["code", *resolved, "--config", str(valid_config_yaml)])
    captured = capsys.readouterr()
    assert code == EXIT_INVALID
    assert "greatsage code:" in captured.err
    assert message in captured.err
    assert not (valid_config_yaml.parent / "data").exists()


def test_code_unknown_provider_exits_invalid(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        [
            "code",
            "--provider",
            "ghost",
            "--workspace",
            str(valid_config_yaml.parent),
            "--config",
            str(valid_config_yaml),
        ]
    )
    captured = capsys.readouterr()
    assert code == EXIT_INVALID
    assert "greatsage code: provider 'ghost' is not registered" in captured.err


def test_code_unknown_resume_session_exits_failure(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        [
            "code",
            "--resume",
            "code_missing",
            "--workspace",
            str(valid_config_yaml.parent),
            "--config",
            str(valid_config_yaml),
        ]
    )
    captured = capsys.readouterr()
    assert code == EXIT_FAILURE
    assert "greatsage code: code session not found: code_missing" in captured.err


def test_code_interactive_terminal_shows_banner_and_status(
    valid_config_yaml: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _feed(monkeypatch, ["/status", "/quit"])
    code = main(
        [
            "code",
            "--workspace",
            str(valid_config_yaml.parent),
            "--config",
            str(valid_config_yaml),
        ]
    )
    captured = capsys.readouterr()
    assert code == EXIT_OK
    assert "GREAT SAGE" in captured.out
    assert "CODE OBSERVATORY" in captured.out
    assert "DELEGATION NOT READY" in captured.out
    assert "OBSERVATORY STATUS" in captured.out
    assert "Leaving the Observatory." in captured.out
    assert "\x1b[" not in captured.out


def test_code_resume_prints_saved_transcript(
    valid_config_yaml: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = valid_config_yaml.parent / "data" / DATABASE_NAME
    store = CodeSessionStore(db)
    store.open()
    try:
        store.start_session(
            SESSION,
            workspace=str(valid_config_yaml.parent),
            provider="opencode",
            model="opencode/muse#high",
        )
        store.append(SESSION, "user", "seeded question")
        store.append(SESSION, "assistant", "seeded answer")
    finally:
        store.close()

    _feed(monkeypatch, ["/quit"])
    code = main(
        [
            "code",
            "--resume",
            SESSION,
            "--workspace",
            str(valid_config_yaml.parent),
            "--config",
            str(valid_config_yaml),
        ]
    )
    captured = capsys.readouterr()
    assert code == EXIT_OK
    assert f"Resumed {SESSION} · 2 message(s)" in captured.out
    assert "seeded question" in captured.out
    assert "seeded answer" in captured.out
    assert "opencode/muse#high" in captured.out


def test_code_eof_exits_cleanly(
    valid_config_yaml: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _feed(monkeypatch, [])
    code = main(
        [
            "code",
            "--workspace",
            str(valid_config_yaml.parent),
            "--config",
            str(valid_config_yaml),
        ]
    )
    captured = capsys.readouterr()
    assert code == EXIT_OK
    assert "Leaving the Observatory." in captured.out


def test_code_uses_fullscreen_tui_in_interactive_terminal(
    valid_config_yaml: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeTTY(io.StringIO):
        def isatty(self) -> bool:
            return True

    fake_stdin = FakeTTY()
    fake_stdout = FakeTTY()
    monkeypatch.setattr(sys, "stdin", fake_stdin)
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("TERM", raising=False)
    _feed(monkeypatch, ["/quit"])
    code = main(
        [
            "code",
            "--workspace",
            str(valid_config_yaml.parent),
            "--config",
            str(valid_config_yaml),
        ]
    )
    assert code == EXIT_OK
    output = fake_stdout.getvalue()
    assert "\x1b[?1049h" in output  # alternate screen entered
    assert "\x1b[?1049l" in output  # normal terminal restored
    rendered = strip_ansi(output)
    assert "G R E A T   S A G E" in rendered
    assert "C O D E   O B S E R V A T O R Y" in rendered
    assert "Leaving the Observatory." in output
    assert rendered.rstrip().endswith("(saved).")
