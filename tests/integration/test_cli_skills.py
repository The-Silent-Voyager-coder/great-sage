# ruff: noqa: E501
"""CLI tests for compiled procedures (skills)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from greatsage.agent.history import AgentRunStore
from greatsage.agent.models import AgentResult, AgentState, AgentStep, ToolCall
from greatsage.cli import EXIT_FAILURE, EXIT_INVALID, EXIT_OK, main


def _write_config(tmp_path: Path, *, security_mode: str = "normal", skills_enabled: bool = True) -> Path:
    d = tmp_path.as_posix()
    path = tmp_path / "sage.yaml"
    path.write_text(
        f"""
core:
  name: "Skills CLI Test"
  data_dir: "{d}/data"
  cache_dir: "{d}/cache"
  logs_dir: "{d}/logs"
  runtime_dir: "{d}/runtime"
  workspaces_dir: "{d}/workspace"
  models_dir: "{d}/models"
  backups_dir: "{d}/backups"
  timezone: "UTC"
memory:
  enabled: false
  database_path: "{d}/data/memory.db"
tools:
  working_directory: "{d}/workspace"
  allowed_roots: ["{d}"]
  denied_roots: []
security:
  mode: "{security_mode}"
  audit_log: "{d}/data/audit.log"
planning:
  enabled: true
  database_path: "{d}/data/plans.db"
task:
  enabled: true
  max_steps: 25
  database_path: "{d}/data/tasks.db"
skills:
  enabled: {str(skills_enabled).lower()}
  max_steps: 12
  max_skills: 20
  database_path: "{d}/data/skills.db"
""",
        encoding="utf-8",
    )
    (tmp_path / "workspace").mkdir(parents=True, exist_ok=True)
    return path


def _skill_file(tmp_path: Path, *, write_step: bool = False) -> Path:
    steps = [
        {
            "sequence": 1,
            "description": "List the workspace",
            "tool_id": "filesystem.list",
            "arguments": {"path": "{{root}}"},
        }
    ]
    max_risk = "low"
    parameters = [{"name": "root", "type": "string", "required": True}]
    if write_step:
        steps.append(
            {
                "sequence": 2,
                "description": "Write the note",
                "tool_id": "filesystem.write",
                "arguments": {"path": "{{root}}/note.txt", "content": "{{text}}"},
            }
        )
        max_risk = "medium"
        parameters.append({"name": "text", "type": "string", "required": True})
    data = {
        "name": "Workspace note" if write_step else "List workspace",
        "description": "CLI test procedure.",
        "parameters": parameters,
        "steps": steps,
        "max_risk": max_risk,
    }
    path = tmp_path / ("write_skill.yaml" if write_step else "list_skill.yaml")
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _seed_runs(tmp_path: Path, tool_ids: list[str], count: int = 2) -> None:
    """Write completed metadata-only agent runs with an ordered tool sequence."""
    store = AgentRunStore(tmp_path / "data" / "sage-agent-runs.db")
    store.initialize()
    try:
        for index in range(count):
            started = datetime(2026, 12, 16, 0, index, tzinfo=UTC)
            step = AgentStep(
                sequence=1,
                state=AgentState.COMPLETED,
                started_at=started,
                tool_calls=tuple(
                    ToolCall(
                        id=f"call_{index}_{position}",
                        tool_id=tool_id,
                        sequence=position,
                    )
                    for position, tool_id in enumerate(tool_ids, start=1)
                ),
            )
            result = AgentResult(
                task_id=f"task_promote_{index}",
                session_id=None,
                state=AgentState.COMPLETED,
                steps=(step,),
                tool_calls=len(tool_ids),
                provider="local",
                model="test-model",
            )
            store.record(
                result,
                source="cli",
                prompt_length=10,
                started_at=started,
                finished_at=started,
            )
    finally:
        store.close()


def test_skills_cli_create_list_get_run_remove(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _write_config(tmp_path)
    skill_file = _skill_file(tmp_path)
    ws = (tmp_path / "workspace").as_posix()

    code = main(["skills", "create", "--file", str(skill_file), "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    created = json.loads(capsys.readouterr().out)
    skill_id = created["id"]
    assert created["name"] == "List workspace"
    assert created["max_risk"] == "low"

    code = main(["skills", "list", "--config", str(cfg)])
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "Great Sage Skills" in out
    assert "List workspace" in out and skill_id in out

    code = main(["skills", "get", "list workspace", "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    got = json.loads(capsys.readouterr().out)
    assert got["id"] == skill_id

    code = main(["skills", "get", skill_id, "--config", str(cfg)])
    assert code == EXIT_OK
    assert "List workspace" in capsys.readouterr().out

    code = main(
        [
            "skills",
            "run",
            skill_id,
            "--param",
            f"root={ws}",
            "--config",
            str(cfg),
            "--json",
        ]
    )
    assert code == EXIT_OK
    report = json.loads(capsys.readouterr().out)
    assert report["state"] == "completed"
    assert report["completed_steps"] == 1
    assert report["step_results"][0]["tool_id"] == "filesystem.list"

    code = main(["skills", "run", skill_id, "--config", str(cfg)])
    assert code == EXIT_INVALID
    assert "missing required skill parameter" in capsys.readouterr().err

    code = main(["skills", "health", "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    health = json.loads(capsys.readouterr().out)
    assert health["available"] is True
    assert health["count"] == 1

    code = main(["skills", "remove", skill_id, "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    assert json.loads(capsys.readouterr().out)["removed"] is True

    code = main(["skills", "get", skill_id, "--config", str(cfg)])
    assert code == EXIT_FAILURE
    assert "unknown skill" in capsys.readouterr().err

    code = main(["skills", "run", skill_id, "--config", str(cfg)])
    assert code == EXIT_FAILURE
    assert "unknown skill" in capsys.readouterr().err


def test_skills_cli_run_requires_approval_for_medium_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _write_config(tmp_path)
    skill_file = _skill_file(tmp_path, write_step=True)
    ws = (tmp_path / "workspace").as_posix()
    code = main(["skills", "create", "--file", str(skill_file), "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    skill_id = json.loads(capsys.readouterr().out)["id"]

    params = ["--param", f"root={ws}", "--param", "text=hello"]
    code = main(["skills", "run", skill_id, *params, "--config", str(cfg)])
    assert code == EXIT_FAILURE
    assert "failed" in capsys.readouterr().out
    assert not (tmp_path / "workspace" / "note.txt").exists()

    code = main(
        ["skills", "run", skill_id, *params, "--approve", "--config", str(cfg), "--json"]
    )
    assert code == EXIT_OK
    report = json.loads(capsys.readouterr().out)
    assert report["state"] == "completed"
    assert (tmp_path / "workspace" / "note.txt").read_text(encoding="utf-8") == "hello"


def test_skills_cli_invalid_definitions_and_disabled(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _write_config(tmp_path)
    bad = tmp_path / "bad.yaml"
    bad.write_text("[not, a, mapping]", encoding="utf-8")
    code = main(["skills", "create", "--file", str(bad), "--config", str(cfg)])
    assert code == EXIT_INVALID
    assert "mapping" in capsys.readouterr().err

    missing = tmp_path / "missing.yaml"
    code = main(["skills", "create", "--file", str(missing), "--config", str(cfg)])
    assert code == EXIT_INVALID
    assert "cannot read" in capsys.readouterr().err

    invalid = tmp_path / "invalid.yaml"
    invalid.write_text(
        yaml.safe_dump(
            {
                "name": "Critical",
                "description": "not allowed",
                "steps": [
                    {
                        "sequence": 1,
                        "description": "x",
                        "tool_id": "system.info",
                        "arguments": {},
                    }
                ],
                "max_risk": "critical",
            }
        ),
        encoding="utf-8",
    )
    code = main(["skills", "create", "--file", str(invalid), "--config", str(cfg)])
    assert code == EXIT_INVALID
    assert "max_risk" in capsys.readouterr().err

    # Disabled config lives in its own directory to avoid replacing the DB path above.
    disabled_dir = tmp_path / "disabled"
    disabled_dir.mkdir()
    disabled_cfg = _write_config(disabled_dir, skills_enabled=False)
    code = main(["skills", "health", "--config", str(disabled_cfg)])
    assert code == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "disabled" in out


def test_skills_cli_propose_without_history_is_empty_and_read_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _write_config(tmp_path)
    code = main(["skills", "propose", "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["proposals"] == []
    assert data["skipped"] == []

    code = main(["skills", "list", "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    assert json.loads(capsys.readouterr().out) == []


def test_skills_cli_propose_evaluate_versions_and_rollback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _write_config(tmp_path)
    ws = (tmp_path / "workspace").as_posix()
    _seed_runs(tmp_path, ["filesystem.list", "system.info"], count=2)
    drafts = tmp_path / "drafts"

    code = main(
        ["skills", "propose", "--out", str(drafts), "--config", str(cfg), "--json"]
    )
    assert code == EXIT_OK
    proposed = json.loads(capsys.readouterr().out)
    assert len(proposed["proposals"]) == 1
    assert proposed["skipped"] == []
    draft = proposed["proposals"][0]
    assert draft["metadata"]["supporting_runs"] == 2
    assert [step["tool_id"] for step in draft["steps"]] == [
        "filesystem.list",
        "system.info",
    ]
    assert {p["name"] for p in draft["parameters"]} == {"s1_path"}
    draft_path = Path(proposed["written"][0])
    assert draft_path.exists()

    # A second run never overwrites an existing draft file.
    code = main(
        ["skills", "propose", "--out", str(drafts), "--config", str(cfg), "--json"]
    )
    assert code == EXIT_OK
    again = json.loads(capsys.readouterr().out)
    assert again["written"] == []
    assert again["existing"] == [str(draft_path)]

    code = main(
        ["skills", "create", "--file", str(draft_path), "--config", str(cfg), "--json"]
    )
    assert code == EXIT_OK
    created = json.loads(capsys.readouterr().out)
    skill_id = created["id"]
    assert skill_id == draft["id"]

    code = main(
        [
            "skills",
            "evaluate",
            skill_id,
            "--param",
            f"s1_path={ws}",
            "--config",
            str(cfg),
            "--json",
        ]
    )
    assert code == EXIT_OK
    evaluation = json.loads(capsys.readouterr().out)
    assert evaluation["passed"] is True
    assert evaluation["state"] == "completed"
    assert evaluation["skill_version"] == 1
    assert evaluation["completed_steps"] == 2
    assert all("output" not in step for step in evaluation["steps"])
    assert ws not in json.dumps(evaluation)

    code = main(
        ["skills", "evaluations", skill_id, "--config", str(cfg), "--json"]
    )
    assert code == EXIT_OK
    stored = json.loads(capsys.readouterr().out)
    assert len(stored) == 1
    assert stored[0]["evaluation_id"] == evaluation["evaluation_id"]

    code = main(["skills", "versions", skill_id, "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    assert [item["version"] for item in json.loads(capsys.readouterr().out)] == [1]

    updated = yaml.safe_load(draft_path.read_text(encoding="utf-8"))
    updated["description"] = "Updated by the CLI test."
    updated_path = tmp_path / "updated.yaml"
    updated_path.write_text(yaml.safe_dump(updated), encoding="utf-8")
    code = main(
        [
            "skills",
            "update",
            skill_id,
            "--file",
            str(updated_path),
            "--note",
            "second definition",
            "--config",
            str(cfg),
            "--json",
        ]
    )
    assert code == EXIT_OK
    changed = json.loads(capsys.readouterr().out)
    assert changed["version"] == 2
    assert changed["description"] == "Updated by the CLI test."

    code = main(["skills", "versions", skill_id, "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    versions = json.loads(capsys.readouterr().out)
    assert [item["version"] for item in versions] == [1, 2]
    assert versions[1]["note"] == "second definition"

    code = main(
        ["skills", "rollback", skill_id, "--to", "1", "--config", str(cfg), "--json"]
    )
    assert code == EXIT_OK
    rolled = json.loads(capsys.readouterr().out)
    assert rolled["version"] == 3
    assert rolled["restored_from"] == 1
    assert rolled["description"] == draft["description"]

    code = main(["skills", "get", skill_id, "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    assert json.loads(capsys.readouterr().out)["description"] == draft["description"]

    code = main(
        ["skills", "rollback", skill_id, "--to", "99", "--config", str(cfg)]
    )
    assert code == EXIT_INVALID
    assert "no version 99" in capsys.readouterr().err


def test_skills_cli_evaluate_requires_approval_for_medium_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _write_config(tmp_path)
    skill_file = _skill_file(tmp_path, write_step=True)
    ws = (tmp_path / "workspace").as_posix()
    code = main(["skills", "create", "--file", str(skill_file), "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    skill_id = json.loads(capsys.readouterr().out)["id"]

    params = ["--param", f"root={ws}", "--param", "text=hello"]
    code = main(
        ["skills", "evaluate", skill_id, *params, "--config", str(cfg), "--json"]
    )
    assert code == EXIT_FAILURE
    denied = json.loads(capsys.readouterr().out)
    assert denied["passed"] is False
    assert denied["state"] == "failed"
    assert not (tmp_path / "workspace" / "note.txt").exists()

    code = main(
        [
            "skills",
            "evaluate",
            skill_id,
            *params,
            "--approve",
            "--config",
            str(cfg),
            "--json",
        ]
    )
    assert code == EXIT_OK
    approved = json.loads(capsys.readouterr().out)
    assert approved["passed"] is True
    assert (tmp_path / "workspace" / "note.txt").read_text(encoding="utf-8") == "hello"


def test_skills_cli_bad_params(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = _write_config(tmp_path)
    skill_file = _skill_file(tmp_path)
    code = main(["skills", "create", "--file", str(skill_file), "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    skill_id = json.loads(capsys.readouterr().out)["id"]

    code = main(["skills", "run", skill_id, "--params", "{bad", "--config", str(cfg)])
    assert code == EXIT_INVALID
    assert "not valid JSON" in capsys.readouterr().err

    code = main(["skills", "run", skill_id, "--params", "[]", "--config", str(cfg)])
    assert code == EXIT_INVALID
    assert "JSON object" in capsys.readouterr().err

    code = main(["skills", "run", skill_id, "--param", "nope", "--config", str(cfg)])
    assert code == EXIT_INVALID
    assert "KEY=VALUE" in capsys.readouterr().err

    code = main(["skills", "run", skill_id, "--param", "other=1", "--config", str(cfg)])
    assert code == EXIT_INVALID
    assert "unknown skill parameter" in capsys.readouterr().err
