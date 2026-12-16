"""Compiled procedure catalog tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from greatsage.exceptions import SkillValidationError
from greatsage.skills.models import ParameterType, Skill, SkillParameter, SkillStep
from greatsage.skills.sqlite_repository import SCHEMA_VERSION, SqliteSkillRepository
from greatsage.tools.models import ToolRisk


def _skill(name: str = "List files", **overrides: object) -> Skill:
    base: dict[str, object] = {
        "name": name,
        "description": "List a directory safely.",
        "parameters": (SkillParameter(name="root", type=ParameterType.STRING),),
        "steps": (
            SkillStep(
                sequence=1,
                description="list root",
                tool_id="filesystem.list",
                arguments={"path": "{{root}}"},
            ),
        ),
        "max_risk": ToolRisk.LOW,
    }
    base.update(overrides)
    return Skill(**base)  # type: ignore[arg-type]


def test_repository_crud_round_trip(tmp_path: Path) -> None:
    repo = SqliteSkillRepository(tmp_path / "skills.db")
    repo.initialize()
    try:
        skill = _skill()
        repo.add(skill)
        assert repo.count() == 1
        got = repo.get(skill.id)
        assert got is not None and got.name == skill.name
        assert got.steps[0].arguments == {"path": "{{root}}"}
        by_name = repo.get_by_name("list files")
        assert by_name is not None and by_name.id == skill.id
        repo.add(_skill("System info", steps=(
            SkillStep(
                sequence=1,
                description="info",
                tool_id="system.info",
                arguments={},
            ),
        )))
        assert [s.name for s in repo.list()] == ["List files", "System info"]
        assert repo.remove(skill.id) is True
        assert repo.remove(skill.id) is False
        assert repo.count() == 1
        health = repo.health()
        assert health.accessible and health.schema_valid and health.writable
        assert health.migrations_current and health.schema_version == SCHEMA_VERSION
    finally:
        repo.close()


def test_duplicate_name_rejected(tmp_path: Path) -> None:
    repo = SqliteSkillRepository(tmp_path / "skills.db")
    repo.initialize()
    try:
        repo.add(_skill())
        with pytest.raises(SkillValidationError, match="already exists"):
            repo.add(_skill())
    finally:
        repo.close()


def test_newer_schema_refused_without_touching_file(tmp_path: Path) -> None:
    path = tmp_path / "skills.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        "INSERT INTO schema_meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION + 1),),
    )
    conn.commit()
    conn.close()
    before = path.read_bytes()
    repo = SqliteSkillRepository(path)
    with pytest.raises(SkillValidationError, match="newer database refused"):
        repo.initialize()
    assert path.read_bytes() == before


def test_corrupted_database_kept_as_is(tmp_path: Path) -> None:
    path = tmp_path / "skills.db"
    payload = b"not a sqlite database at all"
    path.write_bytes(payload)
    repo = SqliteSkillRepository(path)
    with pytest.raises(SkillValidationError, match="file kept as-is"):
        repo.initialize()
    assert path.read_bytes() == payload


def test_uninitialized_repository_fails_cleanly(tmp_path: Path) -> None:
    repo = SqliteSkillRepository(tmp_path / "skills.db")
    with pytest.raises(SkillValidationError, match="not initialized"):
        repo.list()
    health = repo.health()
    assert health.accessible is False


def test_stored_json_is_utf8_safe(tmp_path: Path) -> None:
    repo = SqliteSkillRepository(tmp_path / "skills.db")
    repo.initialize()
    try:
        skill = _skill(description="List ścieżki safely.")
        repo.add(skill)
        conn = sqlite3.connect(str(tmp_path / "skills.db"))
        row = conn.execute("SELECT description FROM skills").fetchone()
        conn.close()
        assert row is not None and "ścieżki" in row[0]
        got = repo.get(skill.id)
        assert got is not None and got.description == skill.description
    finally:
        repo.close()
