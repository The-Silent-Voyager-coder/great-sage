"""CLI validation for hands-free action mode (no runtime or microphone)."""

from __future__ import annotations

import pytest

from greatsage.cli import EXIT_INVALID, main


def test_chat_act_requires_always_on(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["chat", "--act"])

    assert code == EXIT_INVALID
    assert "--act requires --always-on" in capsys.readouterr().err


def test_chat_act_refuses_text_mode(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["chat", "--act", "--text"])

    assert code == EXIT_INVALID
    assert "voice-only" in capsys.readouterr().err


def test_chat_act_refuses_resume(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["chat", "--act", "--always-on", "--resume"])

    assert code == EXIT_INVALID
    assert "--resume is not supported" in capsys.readouterr().err
