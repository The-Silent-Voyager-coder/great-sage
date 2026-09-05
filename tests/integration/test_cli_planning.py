# ruff: noqa: E501
"""CLI tests for planning (Phase 6 integration wiring)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jarvis.cli import EXIT_FAILURE, EXIT_INVALID, EXIT_OK, main
from tests.integration.test_cli_workspace_task import write_cli_config


def test_planning_create_get_list_health(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = write_cli_config(tmp_path)
    code = main(["planning", "create", "list files and read file", "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["goal"] == "list files and read file"
    assert len(data["steps"]) >= 1
    plan_id = data["id"]

    code = main(["planning", "get", plan_id, "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["id"] == plan_id

    code = main(["planning", "list", "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    items = json.loads(capsys.readouterr().out)
    assert any(it["id"] == plan_id for it in items)

    code = main(["planning", "health", "--config", str(cfg)])
    assert code == EXIT_OK
    assert "Planning Health" in capsys.readouterr().out


def test_planning_create_text_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = write_cli_config(tmp_path)
    code = main(["planning", "create", "list files", "--config", str(cfg)])
    assert code == EXIT_OK
    assert "J.A.R.V.I.S. Plan" in capsys.readouterr().out


def test_planning_create_empty_goal_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = write_cli_config(tmp_path)
    code = main(["planning", "create", "   ", "--config", str(cfg)])
    assert code == EXIT_INVALID


def test_planning_get_unknown_id_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = write_cli_config(tmp_path)
    code = main(["planning", "get", "plan_nope", "--config", str(cfg)])
    assert code == EXIT_FAILURE


def test_planning_get_empty_id_invalid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = write_cli_config(tmp_path)
    code = main(["planning", "get", "   ", "--config", str(cfg)])
    assert code == EXIT_INVALID


def test_planning_with_workspace_context(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = write_cli_config(tmp_path)
    ws = tmp_path / "workspace"
    code = main(
        [
            "planning", "create", "list files",
            "--workspace-id", "ws1",
            "--workspace-root", str(ws),
            "--plan-id", "plan_ctx",
            "--config", str(cfg), "--json",
        ]
    )
    assert code == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["id"] == "plan_ctx"
    assert data["workspace_id"] == "ws1"


def test_planning_invalid_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["planning", "health", "--config", str(tmp_path / "missing.yaml")])
    assert code == EXIT_INVALID
