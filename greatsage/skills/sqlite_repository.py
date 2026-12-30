"""SQLite skills repository with schema versioning.

A newer schema is refused without touching the file; a corrupted database is
reported and kept as-is (never deleted to repair). Every skill write records
an immutable definition version (``skill_versions``); evaluations are stored
as evidence rows (``skill_evaluations``).
"""

from __future__ import annotations

import builtins
import json
import logging
import sqlite3
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from greatsage.exceptions import SkillValidationError
from greatsage.skills.models import Skill
from greatsage.skills.repository import (
    SkillRepository,
    SkillRepositoryHealth,
    SkillVersion,
)

log = logging.getLogger("greatsage.skills.sqlite")

SCHEMA_VERSION = 2

MIGRATIONS: dict[int, list[str]] = {
    0: [
        """
        CREATE TABLE IF NOT EXISTS schema_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS skills (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            parameters TEXT NOT NULL,
            steps TEXT NOT NULL,
            max_risk TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            metadata TEXT NOT NULL DEFAULT '{}'
        )
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_skills_name ON skills(name COLLATE NOCASE)",
    ],
    1: [
        """
        CREATE TABLE IF NOT EXISTS skill_versions (
            skill_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            definition TEXT NOT NULL,
            created_at TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (skill_id, version)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS skill_evaluations (
            id TEXT PRIMARY KEY,
            skill_id TEXT NOT NULL,
            skill_version INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            report TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_skill_evaluations_skill "
        "ON skill_evaluations(skill_id, created_at)",
    ],
}


def _row_to_skill(row: sqlite3.Row) -> Skill:
    return Skill.from_dict(
        {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "description": str(row["description"]),
            "parameters": json.loads(str(row["parameters"])),
            "steps": json.loads(str(row["steps"])),
            "max_risk": str(row["max_risk"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "metadata": json.loads(str(row["metadata"] or "{}")),
        }
    )


def _snapshot(skill: Skill) -> str:
    return json.dumps(skill.to_dict(), ensure_ascii=False)


class SqliteSkillRepository(SkillRepository):
    def __init__(self, database_path: str | Path) -> None:
        self._path = Path(database_path)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def initialize(self) -> None:
        with self._lock:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(self._path), timeout=5.0, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA busy_timeout=5000")
                self._conn = conn
                # Refuse a newer schema before any pragma can touch the file.
                self._check_schema_version(conn)
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA foreign_keys=ON")
                self._migrate(conn)
            except sqlite3.DatabaseError as exc:
                self._close()
                raise SkillValidationError(
                    f"skills db corrupted (file kept as-is): {self._path} ({exc})"
                ) from exc
            except OSError as exc:
                self._close()
                raise SkillValidationError(
                    f"skills db not accessible: {self._path} ({exc})"
                ) from exc

    def close(self) -> None:
        with self._lock:
            self._close()

    def _close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except sqlite3.DatabaseError:
                pass
            self._conn = None

    def _check_schema_version(self, conn: sqlite3.Connection) -> int:
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_meta'"
        ).fetchone()
        current = 0
        if cur is not None:
            row = conn.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()
            current = int(row["value"]) if row else 0
        if current > SCHEMA_VERSION:
            raise SkillValidationError(
                f"skills db schema {current} > {SCHEMA_VERSION} (newer database refused)"
            )
        return current

    def _migrate(self, conn: sqlite3.Connection) -> None:
        current = self._check_schema_version(conn)
        for version in range(current, SCHEMA_VERSION):
            for statement in MIGRATIONS.get(version, []):
                conn.execute(statement)
            if version == 1:
                self._backfill_versions(conn)
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('schema_version', ?)",
                (str(version + 1),),
            )
            conn.commit()

    def _backfill_versions(self, conn: sqlite3.Connection) -> None:
        """Record a v1 snapshot for skills that predate the versions table."""
        rows = conn.execute("SELECT * FROM skills").fetchall()
        for row in rows:
            skill = _row_to_skill(row)
            conn.execute(
                """
                INSERT OR IGNORE INTO skill_versions
                (skill_id, version, definition, created_at, note)
                VALUES (?, 1, ?, ?, 'migrated')
                """,
                (skill.id, _snapshot(skill), skill.created_at.isoformat()),
            )

    def _conn_or_raise(self) -> sqlite3.Connection:
        if self._conn is None:
            raise SkillValidationError("skills repository not initialized")
        return self._conn

    def _insert_version(
        self, conn: sqlite3.Connection, skill: Skill, version: int, note: str
    ) -> None:
        conn.execute(
            """
            INSERT INTO skill_versions
            (skill_id, version, definition, created_at, note)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                skill.id,
                version,
                _snapshot(skill),
                skill.updated_at.isoformat(),
                note[:200],
            ),
        )

    def add(self, skill: Skill) -> None:
        skill.validate()
        with self._lock:
            conn = self._conn_or_raise()
            try:
                with conn:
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
                            json.dumps([p.to_dict() for p in skill.parameters]),
                            json.dumps([s.to_dict() for s in skill.steps]),
                            skill.max_risk.value,
                            skill.created_at.isoformat(),
                            skill.updated_at.isoformat(),
                            json.dumps(skill.metadata),
                        ),
                    )
                    self._insert_version(conn, skill, 1, "created")
            except sqlite3.IntegrityError as exc:
                raise SkillValidationError(
                    f"skill name or id already exists: {skill.name!r}"
                ) from exc

    def update(self, skill: Skill, *, note: str = "") -> int:
        skill.validate()
        with self._lock:
            conn = self._conn_or_raise()
            try:
                with conn:
                    existing = conn.execute(
                        "SELECT id FROM skills WHERE id = ?", (skill.id,)
                    ).fetchone()
                    if existing is None:
                        raise SkillValidationError(f"skill not found: {skill.id}")
                    clash = conn.execute(
                        "SELECT id FROM skills WHERE name = ? COLLATE NOCASE AND id != ?",
                        (skill.name, skill.id),
                    ).fetchone()
                    if clash is not None:
                        raise SkillValidationError(
                            f"skill name already exists: {skill.name!r}"
                        )
                    conn.execute(
                        """
                        UPDATE skills
                        SET name = ?, description = ?, parameters = ?, steps = ?,
                            max_risk = ?, updated_at = ?, metadata = ?
                        WHERE id = ?
                        """,
                        (
                            skill.name,
                            skill.description,
                            json.dumps([p.to_dict() for p in skill.parameters]),
                            json.dumps([s.to_dict() for s in skill.steps]),
                            skill.max_risk.value,
                            skill.updated_at.isoformat(),
                            json.dumps(skill.metadata),
                            skill.id,
                        ),
                    )
                    row = conn.execute(
                        "SELECT COALESCE(MAX(version), 0) AS v "
                        "FROM skill_versions WHERE skill_id = ?",
                        (skill.id,),
                    ).fetchone()
                    version = int(row["v"]) + 1 if row else 1
                    self._insert_version(conn, skill, version, note)
                    return version
            except sqlite3.IntegrityError as exc:
                raise SkillValidationError(
                    f"skill name or id already exists: {skill.name!r}"
                ) from exc

    def get(self, skill_id: str) -> Skill | None:
        with self._lock:
            row = (
                self._conn_or_raise()
                .execute("SELECT * FROM skills WHERE id = ?", (skill_id,))
                .fetchone()
            )
        return _row_to_skill(row) if row else None

    def get_by_name(self, name: str) -> Skill | None:
        with self._lock:
            row = (
                self._conn_or_raise()
                .execute(
                    "SELECT * FROM skills WHERE name = ? COLLATE NOCASE", (name,)
                )
                .fetchone()
            )
        return _row_to_skill(row) if row else None

    def list(self) -> list[Skill]:
        with self._lock:
            rows = (
                self._conn_or_raise()
                .execute("SELECT * FROM skills ORDER BY name COLLATE NOCASE ASC")
                .fetchall()
            )
        return [_row_to_skill(row) for row in rows]

    def remove(self, skill_id: str) -> bool:
        with self._lock:
            conn = self._conn_or_raise()
            with conn:
                cur = conn.execute("DELETE FROM skills WHERE id = ?", (skill_id,))
                conn.execute("DELETE FROM skill_versions WHERE skill_id = ?", (skill_id,))
                conn.execute(
                    "DELETE FROM skill_evaluations WHERE skill_id = ?", (skill_id,)
                )
                return cur.rowcount > 0

    def count(self) -> int:
        with self._lock:
            row = self._conn_or_raise().execute("SELECT COUNT(*) AS n FROM skills").fetchone()
        return int(row["n"]) if row else 0

    def list_versions(self, skill_id: str) -> builtins.list[SkillVersion]:
        with self._lock:
            rows = (
                self._conn_or_raise()
                .execute(
                    "SELECT version, created_at, note FROM skill_versions "
                    "WHERE skill_id = ? ORDER BY version ASC",
                    (skill_id,),
                )
                .fetchall()
            )
        return [
            SkillVersion(
                version=int(row["version"]),
                created_at=str(row["created_at"]),
                note=str(row["note"] or ""),
            )
            for row in rows
        ]

    def get_version(self, skill_id: str, version: int) -> Skill | None:
        with self._lock:
            row = (
                self._conn_or_raise()
                .execute(
                    "SELECT definition FROM skill_versions "
                    "WHERE skill_id = ? AND version = ?",
                    (skill_id, int(version)),
                )
                .fetchone()
            )
        if row is None:
            return None
        return Skill.from_dict(json.loads(str(row["definition"])))

    def save_evaluation(self, report: Mapping[str, Any]) -> None:
        evaluation_id = str(report.get("evaluation_id") or "").strip()
        skill_id = str(report.get("skill_id") or "").strip()
        created_at = str(report.get("created_at") or "").strip()
        if not evaluation_id or not skill_id or not created_at:
            raise SkillValidationError("evaluation report is missing required ids")
        version = int(report.get("skill_version") or 0)
        with self._lock:
            conn = self._conn_or_raise()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO skill_evaluations
                        (id, skill_id, skill_version, created_at, report)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            evaluation_id,
                            skill_id,
                            version,
                            created_at,
                            json.dumps(dict(report), ensure_ascii=False),
                        ),
                    )
            except sqlite3.IntegrityError as exc:
                raise SkillValidationError(
                    f"evaluation already exists: {evaluation_id}"
                ) from exc

    def list_evaluations(
        self, skill_id: str, limit: int = 20
    ) -> builtins.list[dict[str, Any]]:
        capped = max(1, min(int(limit), 100))
        with self._lock:
            rows = (
                self._conn_or_raise()
                .execute(
                    "SELECT report FROM skill_evaluations WHERE skill_id = ? "
                    "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (skill_id, capped),
                )
                .fetchall()
            )
        return [json.loads(str(row["report"])) for row in rows]

    def health(self) -> SkillRepositoryHealth:
        try:
            with self._lock:
                conn = self._conn_or_raise()
                cur = conn.execute(
                    "SELECT value FROM schema_meta WHERE key='schema_version'"
                ).fetchone()
                version = int(cur["value"]) if cur else 0
                schema_valid = all(
                    conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                        (name,),
                    ).fetchone()
                    is not None
                    for name in ("skills", "skill_versions", "skill_evaluations")
                )
                writable = True
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("ROLLBACK")
                except sqlite3.DatabaseError:
                    writable = False
                return SkillRepositoryHealth(
                    True,
                    schema_valid,
                    version == SCHEMA_VERSION,
                    writable,
                    version,
                    "",
                    str(self._path),
                )
        except Exception as exc:  # pragma: no cover - defensive
            return SkillRepositoryHealth(
                False, False, False, False, 0, str(exc)[:200], str(self._path)
            )
