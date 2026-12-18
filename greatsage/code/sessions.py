"""Local SQLite session history for the interactive code terminal.

Code sessions are an operator convenience, not memory:

- they live in ``core.data_dir/sage-code.db`` and are written only while the
  interactive ``greatsage code`` terminal runs,
- each session records its workspace, provider, model, title, and bounded
  user/assistant/notice transcript so it can be resumed,
- prompts, replies, and diffs are never published in events or written to
  logs,
- a newer schema is refused without touching the file, and a corrupt or
  unavailable database is kept as-is (the terminal continues in memory).
"""

from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from greatsage.chat_history import title_for
from greatsage.exceptions import CodeSessionError
from greatsage.tools.redaction import redact_secrets

DATABASE_NAME = "sage-code.db"
SCHEMA_VERSION = 1

MAX_MESSAGE_CHARS = 65536
MAX_TITLE_CHARS = 80
MAX_LIST_LIMIT = 50
MAX_TRANSCRIPT_MESSAGES = 2000
MAX_LOAD_LIMIT = 200

SESSION_ID_PATTERN = re.compile(r"^code_[A-Za-z0-9_-]{1,64}$")
_VALID_ROLES = frozenset({"user", "assistant", "notice"})
_MISSING = object()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS code_sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    workspace TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    turns INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS code_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES code_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_code_messages_session
    ON code_messages(session_id, id);
"""


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _bounded_title(text: str) -> str:
    cleaned = title_for(text)
    if len(cleaned) > MAX_TITLE_CHARS:
        cleaned = cleaned[: MAX_TITLE_CHARS - 1].rstrip() + "…"
    return cleaned


@dataclass(frozen=True)
class CodeSessionInfo:
    """Metadata for one stored code session (never the full transcript)."""

    id: str
    title: str
    workspace: str
    provider: str
    model: str
    started_at: str
    updated_at: str
    turns: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": redact_secrets(self.title) or "",
            "workspace": self.workspace,
            "provider": self.provider,
            "model": self.model,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "turns": self.turns,
        }


@dataclass(frozen=True)
class CodeMessage:
    """One stored transcript entry (user, assistant, or notice)."""

    role: str
    content: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "content": self.content,
            "created_at": self.created_at,
        }


class CodeSessionStore:
    """SQLite-backed code-session store with failure isolation."""

    def __init__(self, database_path: str | Path) -> None:
        self._path = Path(database_path)
        self._in_memory = str(database_path) == ":memory:"
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    @classmethod
    def in_memory(cls) -> CodeSessionStore:
        """An in-process store used only as the failure fallback."""
        return cls(":memory:")

    @property
    def database_path(self) -> Path:
        return self._path

    def open(self) -> None:
        """Create the parent directory, open the database, and migrate."""
        if self._conn is not None:
            return
        conn: sqlite3.Connection | None = None
        try:
            target = ":memory:" if self._in_memory else str(self._path)
            if not self._in_memory:
                self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(target, timeout=5.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise CodeSessionError(
                    f"code session schema v{version} is newer than supported "
                    f"v{SCHEMA_VERSION}: {self._path}"
                )
            with conn:
                conn.executescript(_SCHEMA)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except CodeSessionError:
            if conn is not None:
                conn.close()
            raise
        except (OSError, sqlite3.Error) as exc:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            raise CodeSessionError(f"code session history unavailable: {exc}") from exc
        assert conn is not None
        self._conn = conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None

    def __enter__(self) -> CodeSessionStore:
        self.open()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            self.open()
        assert self._conn is not None
        return self._conn

    @staticmethod
    def _validate_session_id(session_id: str) -> None:
        if not SESSION_ID_PATTERN.fullmatch(session_id or ""):
            raise CodeSessionError(f"invalid code session id: {session_id!r}")

    def _query(self, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            try:
                return list(self._connection().execute(sql, params))
            except sqlite3.Error as exc:
                raise CodeSessionError(f"code session database error: {exc}") from exc

    def _write(self, sql: str, params: tuple[object, ...] = ()) -> int:
        with self._lock:
            try:
                conn = self._connection()
                with conn:
                    cursor = conn.execute(sql, params)
                return int(cursor.rowcount)
            except sqlite3.Error as exc:
                raise CodeSessionError(f"code session database error: {exc}") from exc

    def start_session(
        self,
        session_id: str,
        *,
        workspace: str,
        provider: str,
        model: str = "",
        title: str = "",
        started_at: datetime | None = None,
    ) -> None:
        """Insert a new session row (idempotent for an existing id)."""
        self._validate_session_id(session_id)
        stamp = _iso(started_at or _utc_now())
        self._write(
            "INSERT OR IGNORE INTO code_sessions "
            "(id, title, workspace, provider, model, started_at, updated_at, turns) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
            (
                session_id,
                _bounded_title(title) if title else "",
                workspace or "",
                provider or "",
                model or "",
                stamp,
                stamp,
            ),
        )

    def update_session(
        self,
        session_id: str,
        *,
        workspace: object = _MISSING,
        provider: object = _MISSING,
        model: object = _MISSING,
        title: object = _MISSING,
    ) -> None:
        """Update session metadata fields; unknown ids raise."""
        self._validate_session_id(session_id)
        fields: list[str] = []
        values: list[object] = []
        if workspace is not _MISSING:
            fields.append("workspace = ?")
            values.append(str(workspace))
        if provider is not _MISSING:
            fields.append("provider = ?")
            values.append(str(provider))
        if model is not _MISSING:
            fields.append("model = ?")
            values.append("" if model is None else str(model))
        if title is not _MISSING:
            fields.append("title = ?")
            values.append(_bounded_title(str(title)))
        fields.append("updated_at = ?")
        values.append(_iso(_utc_now()))
        values.append(session_id)
        changed = self._write(
            f"UPDATE code_sessions SET {', '.join(fields)} WHERE id = ?",
            tuple(values),
        )
        if changed == 0:
            raise CodeSessionError(f"code session not found: {session_id}")

    def append(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        created_at: datetime | None = None,
    ) -> None:
        """Append one transcript entry and refresh metadata."""
        self._validate_session_id(session_id)
        if role not in _VALID_ROLES:
            raise CodeSessionError(f"invalid code message role: {role!r}")
        text = content or ""
        if not text.strip():
            raise CodeSessionError("code message content is empty")
        if len(text) > MAX_MESSAGE_CHARS:
            text = text[:MAX_MESSAGE_CHARS] + "\n[truncated]"
        stamp = _iso(created_at or _utc_now())
        with self._lock:
            try:
                conn = self._connection()
                with conn:
                    exists = conn.execute(
                        "SELECT title FROM code_sessions WHERE id = ?",
                        (session_id,),
                    ).fetchone()
                    if exists is None:
                        raise CodeSessionError(f"code session not found: {session_id}")
                    conn.execute(
                        "INSERT INTO code_messages "
                        "(session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                        (session_id, role, text, stamp),
                    )
                    if role == "assistant":
                        conn.execute(
                            "UPDATE code_sessions SET updated_at = ?, "
                            "turns = turns + 1 WHERE id = ?",
                            (stamp, session_id),
                        )
                    elif role == "user" and not exists["title"]:
                        conn.execute(
                            "UPDATE code_sessions SET updated_at = ?, title = ? "
                            "WHERE id = ?",
                            (stamp, _bounded_title(text), session_id),
                        )
                    else:
                        conn.execute(
                            "UPDATE code_sessions SET updated_at = ? WHERE id = ?",
                            (stamp, session_id),
                        )
            except CodeSessionError:
                raise
            except sqlite3.Error as exc:
                raise CodeSessionError(
                    f"code session database error: {exc}"
                ) from exc

    def get_session(self, session_id: str) -> CodeSessionInfo | None:
        self._validate_session_id(session_id)
        rows = self._query(
            "SELECT id, title, workspace, provider, model, started_at, "
            "updated_at, turns FROM code_sessions WHERE id = ?",
            (session_id,),
        )
        return _session_info(rows[0]) if rows else None

    def latest_session(self) -> CodeSessionInfo | None:
        rows = self._query(
            "SELECT id, title, workspace, provider, model, started_at, "
            "updated_at, turns FROM code_sessions "
            "ORDER BY updated_at DESC, id DESC LIMIT 1"
        )
        return _session_info(rows[0]) if rows else None

    def list_sessions(self, limit: int = MAX_LIST_LIMIT) -> list[CodeSessionInfo]:
        bounded = max(1, min(int(limit), MAX_LIST_LIMIT))
        rows = self._query(
            "SELECT id, title, workspace, provider, model, started_at, "
            "updated_at, turns FROM code_sessions "
            "ORDER BY updated_at DESC, id DESC LIMIT ?",
            (bounded,),
        )
        return [_session_info(row) for row in rows]

    def load_messages(
        self, session_id: str, *, limit: int = 40
    ) -> list[CodeMessage]:
        """Return the newest ``limit`` messages in chronological order."""
        self._validate_session_id(session_id)
        bounded = max(1, min(int(limit), MAX_LOAD_LIMIT))
        rows = self._query(
            "SELECT role, content, created_at FROM code_messages "
            "WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, bounded),
        )
        return [_message(row) for row in reversed(rows)]

    def messages(self, session_id: str) -> list[CodeMessage]:
        """Return the full (bounded) transcript in chronological order."""
        self._validate_session_id(session_id)
        rows = self._query(
            "SELECT role, content, created_at FROM code_messages "
            "WHERE session_id = ? ORDER BY id ASC LIMIT ?",
            (session_id, MAX_TRANSCRIPT_MESSAGES),
        )
        return [_message(row) for row in rows]

    def delete_session(self, session_id: str) -> bool:
        self._validate_session_id(session_id)
        return self._write("DELETE FROM code_sessions WHERE id = ?", (session_id,)) > 0

    def clear(self) -> int:
        """Delete every stored code session; return how many were removed."""
        count = self.count()
        self._write("DELETE FROM code_sessions")
        return count

    def count(self) -> int:
        rows = self._query("SELECT COUNT(*) FROM code_sessions")
        return int(rows[0][0]) if rows else 0


def _session_info(row: sqlite3.Row) -> CodeSessionInfo:
    return CodeSessionInfo(
        id=str(row["id"]),
        title=redact_secrets(str(row["title"])) or "",
        workspace=str(row["workspace"]),
        provider=str(row["provider"]),
        model=str(row["model"]),
        started_at=str(row["started_at"]),
        updated_at=str(row["updated_at"]),
        turns=int(row["turns"]),
    )


def _message(row: sqlite3.Row) -> CodeMessage:
    return CodeMessage(
        role=str(row["role"]),
        content=str(row["content"]),
        created_at=str(row["created_at"]),
    )
