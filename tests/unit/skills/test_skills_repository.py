"""Compiled procedure catalog tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from greatsage.exceptions import SkillValidationError
from greatsage.skills.models import ParameterType, Skill, SkillParameter, SkillStep
from greatsage.skills.sqlite_repository import (
    MIGRATIONS,
    SCHEMA_VERSION,
    SqliteSkillRepository,
)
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


def test_versions_recorded_and_old_definition_restorable(tmp_path: Path) -> None:
    repo = SqliteSkillRepository(tmp_path / "skills.db")
    repo.initialize()
    try:
        skill = _skill()
        repo.add(skill)
        versions = repo.list_versions(skill.id)
        assert [(v.version, v.note) for v in versions] == [(1, "created")]

        changed = _skill(
            id=skill.id,
            description="Changed description.",
            created_at=skill.created_at,
        )
        assert repo.update(changed, note="second definition") == 2
        stored = repo.get(skill.id)
        assert stored is not None and stored.description == "Changed description."
        assert [v.version for v in repo.list_versions(skill.id)] == [1, 2]

        original = repo.get_version(skill.id, 1)
        assert original is not None
        assert original.description == "List a directory safely."
        assert original.steps[0].arguments == {"path": "{{root}}"}
        assert repo.get_version(skill.id, 99) is None

        with pytest.raises(SkillValidationError, match="not found"):
            repo.update(_skill(id="skill_missing", description="x"))
    finally:
        repo.close()


def test_update_name_conflict_and_cascade_on_remove(tmp_path: Path) -> None:
    repo = SqliteSkillRepository(tmp_path / "skills.db")
    repo.initialize()
    try:
        first = _skill("First")
        second = _skill("Second")
        repo.add(first)
        repo.add(second)
        with pytest.raises(SkillValidationError, match="already exists"):
            repo.update(_skill(id=first.id, name="Second"))

        report = {
            "evaluation_id": "eval_1",
            "skill_id": first.id,
            "skill_version": 1,
            "created_at": "2026-12-16T00:00:00+00:00",
        }
        repo.save_evaluation(report)
        assert repo.remove(first.id) is True
        assert repo.list_versions(first.id) == []
        assert repo.list_evaluations(first.id) == []
        assert repo.get_version(first.id, 1) is None
    finally:
        repo.close()


def test_evaluations_saved_and_listed_newest_first(tmp_path: Path) -> None:
    repo = SqliteSkillRepository(tmp_path / "skills.db")
    repo.initialize()
    try:
        skill = _skill()
        repo.add(skill)
        for index in range(3):
            repo.save_evaluation(
                {
                    "evaluation_id": f"eval_{index}",
                    "skill_id": skill.id,
                    "skill_version": 1,
                    "created_at": f"2026-12-16T00:00:0{index}+00:00",
                    "passed": index == 2,
                }
            )
        listed = repo.list_evaluations(skill.id)
        assert [item["evaluation_id"] for item in listed] == [
            "eval_2",
            "eval_1",
            "eval_0",
        ]
        assert [item["evaluation_id"] for item in repo.list_evaluations(skill.id, limit=2)] == [
            "eval_2",
            "eval_1",
        ]
        with pytest.raises(SkillValidationError, match="missing required ids"):
            repo.save_evaluation({"skill_id": skill.id})
    finally:
        repo.close()


def test_v1_database_migrates_and_backfills_version_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "skills.db"
    skill = _skill()
    conn = sqlite3.connect(str(path))
    for statement in MIGRATIONS[0]:
        conn.execute(statement)
    conn.execute(
        "INSERT INTO schema_meta(key, value) VALUES ('schema_version', '1')"
    )
    conn.execute(
        """
        INSERT INTO skills
        (id, name, description, parameters, steps, max_risk,
         created_at, updated_at, metadata)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            skill.id,
            skill.name,
            skill.description,
            '[{"name": "root", "type": "string", "required": true, '
            '"default": null, "description": "", "choices": []}]',
            '[{"sequence": 1, "description": "list root", '
            '"tool_id": "filesystem.list", "arguments": {"path": "{{root}}"}, '
            '"acceptance_criteria": "", "rollback_hint": null}]',
            "low",
            skill.created_at.isoformat(),
            skill.updated_at.isoformat(),
            "{}",
        ),
    )
    conn.commit()
    conn.close()

    repo = SqliteSkillRepository(path)
    repo.initialize()
    try:
        health = repo.health()
        assert health.schema_version == SCHEMA_VERSION == 2
        assert health.migrations_current and health.schema_valid
        versions = repo.list_versions(skill.id)
        assert [(v.version, v.note) for v in versions] == [(1, "migrated")]
        backfilled = repo.get_version(skill.id, 1)
        assert backfilled is not None and backfilled.description == skill.description
        repo.add(_skill("After migration"))
        assert repo.count() == 2
    finally:
        repo.close()
