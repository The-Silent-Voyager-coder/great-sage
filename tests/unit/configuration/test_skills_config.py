"""Skills configuration section validation tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from greatsage.configuration.loader import load_config
from greatsage.configuration.validation import validate
from greatsage.exceptions import ConfigurationError


def test_skills_defaults_and_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "greatsage.configuration.loader.DEFAULT_CONFIG_PATH", tmp_path / "absent.yaml"
    )
    loaded = load_config()
    assert loaded.config.skills.enabled is True
    assert loaded.config.skills.max_steps == 12
    assert loaded.config.skills.max_skills == 200

    monkeypatch.setenv("GREATSAGE_SKILLS__MAX_STEPS", "7")
    loaded = load_config()
    assert loaded.config.skills.max_steps == 7


def test_skills_ceiling_refused() -> None:
    raw = {
        "skills": {
            "enabled": True,
            "max_steps": 26,
            "max_skills": 501,
            "database_path": "/tmp/s.db",
        }
    }
    problems = validate(raw)
    fields = {p.field for p in problems}
    assert "max_steps" in fields
    assert "max_skills" in fields


def test_skills_unknown_field_refused(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("skills:\n  enabled: true\n  shell: true\n", encoding="utf-8")
    with pytest.raises(ConfigurationError) as exc:
        load_config(path)
    assert "shell" in str(exc.value)
