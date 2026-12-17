"""Local chat transcript storage for the conversation loop.

Chat history is an operator convenience, not memory:

- it lives in a local SQLite file under ``core.data_dir`` (``sage-chat.db``),
- it is never read by the memory subsystem or the agent loop,
- it is written only by ``greatsage chat`` (deliberate use of the chat
  command), and the ``--no-history`` flag disables it for a run,
- it can be listed, shown, forgotten, or cleared from the CLI.

Events and logs never carry transcript content; the store is local-only.
Database failures degrade the chat session to RAM-only history instead of
crashing the conversation.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from greatsage.exceptions import ChatHistoryError
from greatsage.tools.redaction import redact_secrets

DATABASE_NAME = "sage-chat.db"
SCHEMA_VERSION = 1

MAX_MESSAGE_CHARS = 65536
MAX_TITLE_CHARS = 80
MAX_LIST_LIMIT = 200
MAX_TRANSCRIPT_MESSAGES = 2000

SESSION_ID_PATTERN = re.compile(r"^chat_[A-Za-z0-9_-]{1,64}$")
_VALID_ROLES = frozenset({"user", "assistant"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_sessions (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    turns INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_session
    ON chat_messages(session_id, id);
"""


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def title_for(content: str) -> str:
    """One-line, secret-redacted preview used as a session title."""
    summary = " ".join(content.split())
    summary = redact_secrets(summary) or ""
    if len(summary) > MAX_TITLE_CHARS:
        summary = summary[: MAX_TITLE_CHARS - 1].rstrip() + "…"
    return summary


@dataclass(frozen=True)
class ChatSessionInfo:
    """Metadata for one stored chat session (never a full transcript)."""

    id: str
    started_at: str
    updated_at: str
    turns: int
    title: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "turns": self.turns,
            "title": redact_secrets(self.title) or "",
        }


@dataclass(frozen=True)
class ChatMessage:
    """One stored message row."""

    role: str
    content: str
    created_at: str

    def to_dict(self) -> dict:
        return {
            "role": self.role,
            "content": self.content,
            "created_at": self.created_at,
        }


class ChatHistoryStore:
    """SQLite-backed chat transcript store with failure isolation.

    The store raises :class:`ChatHistoryError` for every database problem;
    callers (the chat loop) catch it, warn once, and continue without
    persistence. A newer schema version is refused rather than migrated
    implicitly, and a corrupt file is never deleted to repair it.
    """

    def __init__(self, database_path: str | Path) -> None:
        self._path = Path(database_path)
        self._in_memory = str(database_path) == ":memory:"
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    @classmethod
    def in_memory(cls) -> ChatHistoryStore:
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
            conn = sqlite3.connect(
                target, timeout=5.0, check_same_thread=False
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise ChatHistoryError(
                    f"chat history schema v{version} is newer than supported "
                    f"v{SCHEMA_VERSION}: {self._path}"
                )
            with conn:
                conn.executescript(_SCHEMA)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except ChatHistoryError:
            if conn is not None:
                conn.close()
            raise
        except (OSError, sqlite3.Error) as exc:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            raise ChatHistoryError(f"chat history unavailable: {exc}") from exc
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

    def __enter__(self) -> ChatHistoryStore:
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
            raise ChatHistoryError(f"invalid chat session id: {session_id!r}")

    def _query(self, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            try:
                return list(self._connection().execute(sql, params))
            except sqlite3.Error as exc:
                raise ChatHistoryError(f"chat history database error: {exc}") from exc

    def _write(self, sql: str, params: tuple[object, ...] = ()) -> int:
        with self._lock:
            try:
                conn = self._connection()
                with conn:
                    cursor = conn.execute(sql, params)
                return int(cursor.rowcount)
            except sqlite3.Error as exc:
                raise ChatHistoryError(f"chat history database error: {exc}") from exc

    def start_session(
        self, session_id: str, *, started_at: datetime | None = None
    ) -> None:
        """Insert a new session row (idempotent for a resumed id)."""
        self._validate_session_id(session_id)
        stamp = _iso(started_at or _utc_now())
        self._write(
            "INSERT OR IGNORE INTO chat_sessions "
            "(id, started_at, updated_at, turns, title) VALUES (?, ?, ?, 0, '')",
            (session_id, stamp, stamp),
        )

    def append(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        created_at: datetime | None = None,
    ) -> None:
        """Append one user/assistant message and refresh session metadata."""
        self._validate_session_id(session_id)
        if role not in _VALID_ROLES:
            raise ChatHistoryError(f"invalid chat message role: {role!r}")
        text = content or ""
        if not text.strip():
            raise ChatHistoryError("chat message content is empty")
        if len(text) > MAX_MESSAGE_CHARS:
            text = text[:MAX_MESSAGE_CHARS] + "\n[truncated]"
        stamp = _iso(created_at or _utc_now())
        with self._lock:
            try:
                conn = self._connection()
                with conn:
                    exists = conn.execute(
                        "SELECT 1 FROM chat_sessions WHERE id = ?", (session_id,)
                    ).fetchone()
                    if exists is None:
                        raise ChatHistoryError(
                            f"chat session not found: {session_id}"
                        )
                    conn.execute(
                        "INSERT INTO chat_messages "
                        "(session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                        (session_id, role, text, stamp),
                    )
                    if role == "assistant":
                        conn.execute(
                            "UPDATE chat_sessions SET updated_at = ?, "
                            "turns = turns + 1 WHERE id = ?",
                            (stamp, session_id),
                        )
                    elif not conn.execute(
                        "SELECT title FROM chat_sessions WHERE id = ?",
                        (session_id,),
                    ).fetchone()[0]:
                        conn.execute(
                            "UPDATE chat_sessions SET updated_at = ?, title = ? "
                            "WHERE id = ?",
                            (stamp, title_for(text), session_id),
                        )
                    else:
                        conn.execute(
                            "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
                            (stamp, session_id),
                        )
            except ChatHistoryError:
                raise
            except sqlite3.Error as exc:
                raise ChatHistoryError(
                    f"chat history database error: {exc}"
                ) from exc

    def get_session(self, session_id: str) -> ChatSessionInfo | None:
        self._validate_session_id(session_id)
        rows = self._query(
            "SELECT id, started_at, updated_at, turns, title "
            "FROM chat_sessions WHERE id = ?",
            (session_id,),
        )
        return _session_info(rows[0]) if rows else None

    def latest_session(self) -> ChatSessionInfo | None:
        rows = self._query(
            "SELECT id, started_at, updated_at, turns, title "
            "FROM chat_sessions ORDER BY updated_at DESC, id DESC LIMIT 1"
        )
        return _session_info(rows[0]) if rows else None

    def list_sessions(self, limit: int = 50) -> list[ChatSessionInfo]:
        limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        rows = self._query(
            "SELECT id, started_at, updated_at, turns, title "
            "FROM chat_sessions ORDER BY updated_at DESC, id DESC LIMIT ?",
            (limit,),
        )
        return [_session_info(row) for row in rows]

    def load_messages(
        self, session_id: str, *, limit: int = 40
    ) -> list[ChatMessage]:
        """Return the newest ``limit`` messages in chronological order."""
        self._validate_session_id(session_id)
        limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        rows = self._query(
            "SELECT role, content, created_at FROM chat_messages "
            "WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        )
        return [_message(row) for row in reversed(rows)]

    def messages(self, session_id: str) -> list[ChatMessage]:
        """Return a full transcript, bounded for display."""
        self._validate_session_id(session_id)
        rows = self._query(
            "SELECT role, content, created_at FROM chat_messages "
            "WHERE session_id = ? ORDER BY id ASC LIMIT ?",
            (session_id, MAX_TRANSCRIPT_MESSAGES),
        )
        return [_message(row) for row in rows]

    def delete_session(self, session_id: str) -> bool:
        self._validate_session_id(session_id)
        return self._write(
            "DELETE FROM chat_sessions WHERE id = ?", (session_id,)
        ) > 0

    def clear(self) -> int:
        """Delete every stored session and transcript; return sessions removed."""
        count = self.count()
        self._write("DELETE FROM chat_sessions")
        return count

    def count(self) -> int:
        rows = self._query("SELECT COUNT(*) FROM chat_sessions")
        return int(rows[0][0]) if rows else 0


def _session_info(row: sqlite3.Row) -> ChatSessionInfo:
    return ChatSessionInfo(
        id=str(row["id"]),
        started_at=str(row["started_at"]),
        updated_at=str(row["updated_at"]),
        turns=int(row["turns"]),
        title=redact_secrets(str(row["title"])) or "",
    )


def _message(row: sqlite3.Row) -> ChatMessage:
    return ChatMessage(
        role=str(row["role"]),
        content=str(row["content"]),
        created_at=str(row["created_at"]),
    )
