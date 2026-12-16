"""SQLite skills repository with schema versioning.

A newer schema is refused without touching the file; a corrupted database is
reported and kept as-is (never deleted to repair).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path

from greatsage.exceptions import SkillValidationError
from greatsage.skills.models import Skill
from greatsage.skills.repository import SkillRepository, SkillRepositoryHealth

log = logging.getLogger("greatsage.skills.sqlite")

SCHEMA_VERSION = 1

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
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('schema_version', ?)",
                (str(version + 1),),
            )
            conn.commit()

    def _conn_or_raise(self) -> sqlite3.Connection:
        if self._conn is None:
            raise SkillValidationError("skills repository not initialized")
        return self._conn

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
                return cur.rowcount > 0

    def count(self) -> int:
        with self._lock:
            row = self._conn_or_raise().execute("SELECT COUNT(*) AS n FROM skills").fetchone()
        return int(row["n"]) if row else 0

    def health(self) -> SkillRepositoryHealth:
        try:
            with self._lock:
                conn = self._conn_or_raise()
                cur = conn.execute(
                    "SELECT value FROM schema_meta WHERE key='schema_version'"
                ).fetchone()
                version = int(cur["value"]) if cur else 0
                schema_valid = (
                    conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name='skills'"
                    ).fetchone()
                    is not None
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
