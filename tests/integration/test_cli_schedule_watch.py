# ruff: noqa: E501
"""CLI tests for standing-watch schedules (skill/agent kinds, quiet hours)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from greatsage.cli import EXIT_INVALID, EXIT_OK, main


def _config(tmp_path: Path) -> Path:
    d = tmp_path.as_posix()
    path = tmp_path / "watch.yaml"
    path.write_text(
        f"""
core:
  name: "Watch CLI Test"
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
  mode: "normal"
  audit_log: "{d}/data/audit.log"
planning:
  enabled: true
  database_path: "{d}/data/plans.db"
task:
  enabled: true
  max_steps: 25
  database_path: "{d}/data/tasks.db"
scheduler:
  enabled: true
  max_schedules: 50
  database_path: "{d}/data/scheduler.db"
skills:
  enabled: true
  max_steps: 12
  max_skills: 20
  database_path: "{d}/data/skills.db"
""",
        encoding="utf-8",
    )
    (tmp_path / "workspace").mkdir(parents=True, exist_ok=True)
    return path


def test_skill_schedule_runs_through_pipeline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _config(tmp_path)
    skill_file = tmp_path / "list-skill.yaml"
    skill_file.write_text(
        yaml.safe_dump(
            {
                "name": "List workspace",
                "description": "List a directory safely.",
                "parameters": [{"name": "root", "type": "string", "required": True}],
                "steps": [
                    {
                        "sequence": 1,
                        "description": "List root",
                        "tool_id": "filesystem.list",
                        "arguments": {"path": "{{root}}"},
                    }
                ],
                "max_risk": "low",
            }
        ),
        encoding="utf-8",
    )
    code = main(["skills", "create", "--file", str(skill_file), "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    skill_id = json.loads(capsys.readouterr().out)["id"]
    ws = (tmp_path / "workspace").as_posix()
    params = json.dumps({"root": ws})

    code = main(
        [
            "schedule", "add", "--name", "skill-watch", "--kind", "skill",
            "--every", "600", "--skill", skill_id, "--params", params,
            "--allowed-tools", "filesystem.list",
            "--config", str(cfg), "--json",
        ]
    )
    assert code == EXIT_OK
    schedule = json.loads(capsys.readouterr().out)
    assert schedule["kind"] == "skill"
    schedule_id = schedule["id"]

    code = main(["schedule", "tick", "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    tick = json.loads(capsys.readouterr().out)
    assert tick["ran_count"] == 1
    assert tick["ran"][0]["schedule_id"] == schedule_id
    assert tick["ran"][0]["ok"] is True

    code = main(["schedule", "list", "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    listed = json.loads(capsys.readouterr().out)
    entry = [item for item in listed if item["id"] == schedule_id][0]
    assert entry["last_status"] == "ok"
    assert "completed" in entry["last_summary"]

    code = main(["task", "list", "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    tasks = json.loads(capsys.readouterr().out)
    assert any(str(item.get("goal", "")).startswith("skill:") for item in tasks)


def test_standing_approval_and_allowlist_rejections(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _config(tmp_path)
    skill_file = tmp_path / "list-skill.yaml"
    skill_file.write_text(
        yaml.safe_dump(
            {
                "name": "List workspace",
                "description": "List a directory safely.",
                "parameters": [{"name": "root", "type": "string", "required": True}],
                "steps": [
                    {
                        "sequence": 1,
                        "description": "List root",
                        "tool_id": "filesystem.list",
                        "arguments": {"path": "{{root}}"},
                    }
                ],
                "max_risk": "low",
            }
        ),
        encoding="utf-8",
    )
    code = main(["skills", "create", "--file", str(skill_file), "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    skill_id = json.loads(capsys.readouterr().out)["id"]

    code = main(
        [
            "schedule", "add", "--name", "x", "--kind", "skill",
            "--every", "600", "--config", str(cfg),
        ]
    )
    assert code == EXIT_INVALID
    assert "--skill" in capsys.readouterr().err

    code = main(
        [
            "schedule", "add", "--name", "x", "--kind", "skill",
            "--every", "600", "--skill", skill_id,
            "--allowed-tools", "system.info", "--config", str(cfg),
        ]
    )
    assert code == EXIT_INVALID
    assert "outside allowlist" in capsys.readouterr().err

    code = main(
        [
            "schedule", "add", "--name", "x", "--kind", "agent",
            "--every", "600", "--config", str(cfg),
        ]
    )
    assert code == EXIT_INVALID
    assert "--prompt" in capsys.readouterr().err

    code = main(
        [
            "schedule", "add", "--name", "x", "--kind", "agent",
            "--every", "600", "--prompt", "check status",
            "--quiet-hours", "bad", "--config", str(cfg),
        ]
    )
    assert code == EXIT_INVALID
    assert "--quiet-hours" in capsys.readouterr().err

    code = main(
        [
            "schedule", "add", "--name", "watch", "--kind", "agent",
            "--every", "600", "--prompt", "check system health",
            "--allowed-tools", "system.info", "--max-steps", "2",
            "--config", str(cfg), "--json",
        ]
    )
    assert code == EXIT_OK
    added = json.loads(capsys.readouterr().out)
    assert added["kind"] == "agent"
    assert added["payload"]["allowed_tools"] == ["system.info"]
    assert added["payload"]["max_steps"] == 2


def test_quiet_hours_tick_skips_schedule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _config(tmp_path)
    now = datetime.now(UTC)
    start = (now - timedelta(hours=2)).strftime("%H:%M")
    end = (now + timedelta(hours=2)).strftime("%H:%M")
    if start == end:
        end = (now + timedelta(hours=3)).strftime("%H:%M")
    code = main(
        [
            "schedule", "add", "--name", "quiet-brief", "--kind", "briefing",
            "--every", "3600", "--quiet-hours", f"{start}-{end}",
            "--config", str(cfg), "--json",
        ]
    )
    assert code == EXIT_OK
    capsys.readouterr()
    code = main(["schedule", "tick", "--config", str(cfg), "--json"])
    assert code == EXIT_OK
    tick = json.loads(capsys.readouterr().out)
    assert tick["ran_count"] == 0
    assert tick["skipped_count"] == 1
    assert tick["skipped"][0]["reason"] == "quiet_hours"
