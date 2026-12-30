"""CLI wiring for stored chat history (list, show, forget, clear)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from greatsage.chat_history import ChatHistoryStore
from greatsage.cli import EXIT_FAILURE, EXIT_INVALID, EXIT_OK, main

SESSION = "chat_cli000000001"


def _seed(config_path: Path) -> ChatHistoryStore:
    store = ChatHistoryStore(config_path.parent / "data" / "sage-chat.db")
    store.open()
    store.start_session(SESSION)
    store.append(SESSION, "user", "what is the plan")
    store.append(SESSION, "assistant", "ship the dashboard")
    return store


def test_history_lists_sessions_as_json(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _seed(valid_config_yaml)
    store.close()

    code = main(["chat", "--history", "--config", str(valid_config_yaml), "--json"])
    captured = capsys.readouterr()
    sessions = json.loads(captured.out)

    assert code == EXIT_OK
    assert len(sessions) == 1
    assert sessions[0]["id"] == SESSION
    assert sessions[0]["turns"] == 1
    assert sessions[0]["title"] == "what is the plan"
    assert "ship the dashboard" not in captured.out


def test_history_text_output_is_operational(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _seed(valid_config_yaml)
    store.close()

    code = main(["chat", "--history", "--config", str(valid_config_yaml)])
    captured = capsys.readouterr()

    assert code == EXIT_OK
    assert SESSION in captured.out
    assert "1 turn" in captured.out
    assert "greatsage chat --resume" in captured.out


def test_show_prints_the_full_transcript(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _seed(valid_config_yaml)
    store.close()

    code = main(
        ["chat", "--show", SESSION, "--config", str(valid_config_yaml)]
    )
    captured = capsys.readouterr()

    assert code == EXIT_OK
    assert f"Session {SESSION}" in captured.out
    assert "you: what is the plan" in captured.out
    assert "great sage: ship the dashboard" in captured.out


def test_show_json_is_machine_readable(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _seed(valid_config_yaml)
    store.close()

    code = main(
        ["chat", "--show", SESSION, "--config", str(valid_config_yaml), "--json"]
    )
    payload = json.loads(capsys.readouterr().out)

    assert code == EXIT_OK
    assert payload["session"]["id"] == SESSION
    assert [m["role"] for m in payload["messages"]] == ["user", "assistant"]


def test_show_unknown_session_fails(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        ["chat", "--show", "chat_missing00001", "--config", str(valid_config_yaml)]
    )
    captured = capsys.readouterr()

    assert code == EXIT_FAILURE
    assert "session not found" in captured.err


def test_forget_deletes_one_session(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _seed(valid_config_yaml)
    store.close()

    code = main(
        ["chat", "--forget", SESSION, "--config", str(valid_config_yaml)]
    )
    captured = capsys.readouterr()

    assert code == EXIT_OK
    assert "Forgot chat session" in captured.out

    code = main(
        ["chat", "--show", SESSION, "--config", str(valid_config_yaml)]
    )
    assert code == EXIT_FAILURE


def test_clear_requires_explicit_confirmation(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _seed(valid_config_yaml)
    store.close()

    code = main(
        ["chat", "--clear-history", "--config", str(valid_config_yaml)]
    )
    captured = capsys.readouterr()

    assert code == EXIT_INVALID
    assert "--yes" in captured.err


def test_clear_with_yes_removes_every_session(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _seed(valid_config_yaml)
    store.close()

    code = main(
        [
            "chat",
            "--clear-history",
            "--yes",
            "--config",
            str(valid_config_yaml),
        ]
    )
    captured = capsys.readouterr()
    assert code == EXIT_OK
    assert "Cleared 1 chat session(s)." in captured.out

    store = ChatHistoryStore(valid_config_yaml.parent / "data" / "sage-chat.db")
    store.open()
    try:
        assert store.count() == 0
    finally:
        store.close()


def test_mutually_exclusive_history_actions_are_rejected(
    valid_config_yaml: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        [
            "chat",
            "--history",
            "--clear-history",
            "--config",
            str(valid_config_yaml),
        ]
    )
    captured = capsys.readouterr()

    assert code == EXIT_INVALID
    assert "choose one of" in captured.err
