"""Chat history store: schema, ordering, bounds, redaction, failure isolation."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from greatsage.chat_history import (
    MAX_TITLE_CHARS,
    ChatHistoryStore,
    ChatMessage,
)
from greatsage.exceptions import ChatHistoryError

SESSION = "chat_abc123def456"


def make_store(tmp_path: Path) -> ChatHistoryStore:
    store = ChatHistoryStore(tmp_path / "data" / "sage-chat.db")
    store.open()
    return store


class TestChatHistoryStore:
    def test_open_creates_parent_and_schema(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            assert store.count() == 0
            path = store.database_path
            assert path.is_file()
            with sqlite3.connect(path) as conn:
                assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        finally:
            store.close()

    def test_append_and_load_in_chronological_order(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            store.start_session(SESSION)
            store.append(SESSION, "user", "first")
            store.append(SESSION, "assistant", "second")
            store.append(SESSION, "user", "third")
            messages = store.load_messages(SESSION)
            assert [m.role for m in messages] == ["user", "assistant", "user"]
            assert [m.content for m in messages] == ["first", "second", "third"]
        finally:
            store.close()

    def test_load_messages_returns_newest_bounded_window(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            store.start_session(SESSION)
            for index in range(6):
                store.append(SESSION, "user", f"m{index}")
            messages = store.load_messages(SESSION, limit=2)
            assert [m.content for m in messages] == ["m4", "m5"]
        finally:
            store.close()

    def test_turns_count_and_first_user_title(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            store.start_session(SESSION)
            store.append(SESSION, "user", "  hello   there  ")
            store.append(SESSION, "assistant", "hi")
            info = store.get_session(SESSION)
            assert info is not None
            assert info.turns == 1
            assert info.title == "hello there"
            assert info.id == SESSION
        finally:
            store.close()

    def test_title_redacts_secret_shapes(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            store.start_session(SESSION)
            store.append(SESSION, "user", "my key is sk-abcdefghijklmnopqrstuvwx")
            info = store.get_session(SESSION)
            assert info is not None
            assert "sk-abcdefghijklmnopqrstuvwx" not in info.title
            assert "[REDACTED" in info.title
        finally:
            store.close()

    def test_title_is_bounded(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            store.start_session(SESSION)
            store.append(SESSION, "user", "x" * (MAX_TITLE_CHARS + 50))
            info = store.get_session(SESSION)
            assert info is not None
            assert len(info.title) <= MAX_TITLE_CHARS
            assert info.title.endswith("…")
        finally:
            store.close()

    def test_long_message_is_truncated(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            store.start_session(SESSION)
            store.append(SESSION, "assistant", "y" * 70000)
            messages = store.messages(SESSION)
            assert len(messages) == 1
            assert messages[0].content.endswith("[truncated]")
            assert len(messages[0].content) < 70000
        finally:
            store.close()

    def test_latest_session_follows_most_recent_update(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            early = datetime(2026, 1, 1, tzinfo=UTC)
            store.start_session("chat_early", started_at=early)
            store.append("chat_early", "user", "early", created_at=early)
            store.start_session("chat_late", started_at=early + timedelta(days=1))
            store.append(
                "chat_late", "user", "late", created_at=early + timedelta(days=1)
            )
            assert store.latest_session() is not None
            assert store.latest_session().id == "chat_late"  # type: ignore[union-attr]
            store.append(
                "chat_early", "assistant", "newer", created_at=early + timedelta(days=2)
            )
            assert store.latest_session() is not None
            assert store.latest_session().id == "chat_early"  # type: ignore[union-attr]
        finally:
            store.close()

    def test_list_sessions_is_bounded(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            for index in range(5):
                session = f"chat_{index:02d}"
                store.start_session(session)
                store.append(session, "user", f"session {index}")
            assert len(store.list_sessions(limit=3)) == 3
            assert len(store.list_sessions(limit=1000)) == 5
        finally:
            store.close()

    def test_delete_session_cascades_messages(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            store.start_session(SESSION)
            store.append(SESSION, "user", "hello")
            assert store.delete_session(SESSION) is True
            assert store.get_session(SESSION) is None
            assert store.messages(SESSION) == []
            assert store.delete_session(SESSION) is False
            with sqlite3.connect(store.database_path) as conn:
                rows = conn.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0]
            assert rows == 0
        finally:
            store.close()

    def test_clear_removes_every_session(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            for index in range(3):
                session = f"chat_{index:02d}"
                store.start_session(session)
                store.append(session, "user", "hello")
            assert store.clear() == 3
            assert store.count() == 0
            assert store.list_sessions() == []
        finally:
            store.close()

    def test_reopen_persists_history(self, tmp_path: Path) -> None:
        path = tmp_path / "chat.db"
        first = ChatHistoryStore(path)
        first.open()
        first.start_session(SESSION)
        first.append(SESSION, "user", "remember me")
        first.close()

        second = ChatHistoryStore(path)
        second.open()
        try:
            messages = second.messages(SESSION)
            assert [m.content for m in messages] == ["remember me"]
        finally:
            second.close()

    def test_invalid_session_id_rejected(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            with pytest.raises(ChatHistoryError):
                store.start_session("../escape")
            with pytest.raises(ChatHistoryError):
                store.append("chat_ok", "user", "x")  # not started
        finally:
            store.close()

    def test_invalid_role_and_empty_content_rejected(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            store.start_session(SESSION)
            with pytest.raises(ChatHistoryError):
                store.append(SESSION, "system", "prompt")
            with pytest.raises(ChatHistoryError):
                store.append(SESSION, "user", "   ")
        finally:
            store.close()

    def test_newer_schema_is_refused_and_file_kept(self, tmp_path: Path) -> None:
        path = tmp_path / "chat.db"
        with sqlite3.connect(path) as conn:
            conn.execute("PRAGMA user_version = 99")
        store = ChatHistoryStore(path)
        with pytest.raises(ChatHistoryError):
            store.open()
        store.close()
        assert path.is_file()
        with sqlite3.connect(path) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 99

    def test_corrupt_database_reports_error_and_keeps_file(self, tmp_path: Path) -> None:
        path = tmp_path / "chat.db"
        path.write_bytes(b"not a sqlite database" * 20)
        store = ChatHistoryStore(path)
        with pytest.raises(ChatHistoryError):
            store.open()
        store.close()
        assert path.is_file()

    def test_session_info_and_message_serialize(self, tmp_path: Path) -> None:
        store = make_store(tmp_path)
        try:
            store.start_session(SESSION)
            store.append(SESSION, "user", "hello")
            info = store.get_session(SESSION)
            assert info is not None
            payload = info.to_dict()
            assert payload["id"] == SESSION
            assert payload["title"] == "hello"
            message = store.messages(SESSION)[0]
            assert isinstance(message, ChatMessage)
            assert message.to_dict()["role"] == "user"
        finally:
            store.close()


class TestInMemoryChatHistory:
    def test_in_memory_store_is_not_persistent(self, tmp_path: Path) -> None:
        store = ChatHistoryStore.in_memory()
        store.open()
        try:
            store.start_session(SESSION)
            store.append(SESSION, "user", "hello")
            store.append(SESSION, "assistant", "hi")
            assert store.count() == 1
            assert [m.content for m in store.messages(SESSION)] == ["hello", "hi"]
        finally:
            store.close()
        assert list(tmp_path.iterdir()) == []

        fresh = ChatHistoryStore.in_memory()
        fresh.open()
        try:
            assert fresh.count() == 0
            assert fresh.list_sessions() == []
        finally:
            fresh.close()

    def test_title_for_normalizes_bounds_and_redacts(self) -> None:
        from greatsage.chat_history import title_for

        assert title_for("  hello   there\nnow  ") == "hello there now"
        secret = "sk-ABCDEFGHIJKLMNOPQRSTUV"
        redacted = title_for("my key " + secret)
        assert secret not in redacted
        assert "[REDACTED" in redacted
        bounded = title_for("x" * (MAX_TITLE_CHARS + 50))
        assert len(bounded) <= MAX_TITLE_CHARS
        assert bounded.endswith("…")
