"""CLI doctor integration: text/JSON reports and exit codes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from greatsage.cli import EXIT_FAILURE, EXIT_OK, main


def _mock_voice_config(path: Path, base: Path) -> Path:
    d = str(base).replace("\\", "/")
    path.write_text(
        f"""
core:
  name: "Great Sage Doctor CLI Test"
  data_dir: "{d}/data"
  cache_dir: "{d}/cache"
  logs_dir: "{d}/logs"
  runtime_dir: "{d}/runtime"
  workspaces_dir: "{d}/workspaces"
  models_dir: "{d}/models"
  backups_dir: "{d}/backups"
  timezone: "UTC"
logging:
  level: "INFO"
  retention_days: 7
memory:
  enabled: false
  database_path: "{d}/data/sage-memory.db"
  auto_save_conversations: false
  default_confidence: 0.8
  retention_days: 365
tools:
  working_directory: "{d}/workspaces"
  allowed_roots: ["{d}"]
  denied_roots: []
  terminal:
    default_risk: "LOW_WRITE"
  browser:
    default_risk: "READ"
security:
  mode: "normal"
  default_mode: "ask"
  allow_auto_approve_read: true
  destructive_confirm: true
  audit_log: "{d}/data/sage-audit.log"
voice:
  wake_word:
    enabled: true
    model: "mock"
  stt:
    engine: "mock"
    model: "base.en"
    language: "en"
  tts:
    engine: "mock"
    voice: "af_heart"
""",
        encoding="utf-8",
    )
    return path


def test_doctor_cli_json_and_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _mock_voice_config(tmp_path / "sage.yaml", tmp_path)
    code = main(["doctor", "--config", str(config), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert code == EXIT_OK
    assert data["ok"] is True
    assert data["source"] == str(config)
    ids = [item["id"] for item in data["checks"]]
    assert "python" in ids and "config" in ids and "vision" in ids
    assert "result:" not in json.dumps(data)

    code = main(["doctor", "--config", str(config)])
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "Great Sage Doctor" in out
    assert "healthy" in out


def test_doctor_cli_invalid_config_exits_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("logging: [unclosed\n", encoding="utf-8")
    code = main(["doctor", "--config", str(bad)])
    out = capsys.readouterr().out
    assert code == EXIT_FAILURE
    assert "[FAIL] config" in out


def test_doctor_no_files_created(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _mock_voice_config(tmp_path / "sage.yaml", tmp_path)
    assert main(["doctor", "--config", str(config), "--json"]) == EXIT_OK
    capsys.readouterr()
    assert not (tmp_path / "data").exists()
    assert not (tmp_path / "logs").exists()
