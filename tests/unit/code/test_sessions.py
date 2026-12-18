"""Code session store tests: schema, redaction, bounds, corruption isolation."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from greatsage.code.sessions import CodeSessionStore
from greatsage.exceptions import CodeSessionError

SESSION = "code_abc123"


def _store(path: Path) -> CodeSessionStore:
    store = CodeSessionStore(path)
    store.open()
    return store


def test_session_round_trip_and_metadata_updates(tmp_path: Path) -> None:
    db = tmp_path / "sage-code.db"
    store = _store(db)
    try:
        store.start_session(
            SESSION,
            workspace="C:/work/project",
            provider="opencode",
            model="",
        )
        info = store.get_session(SESSION)
        assert info is not None
        assert info.title == ""
        assert info.workspace == "C:/work/project"
        assert info.provider == "opencode"
        assert info.model == ""
        assert info.turns == 0

        store.append(SESSION, "user", "fix the failing tests")
        store.append(SESSION, "notice", "workspace approved")
        store.append(SESSION, "assistant", "All tests pass.")
        info = store.get_session(SESSION)
        assert info is not None
        assert info.title == "fix the failing tests"
        assert info.turns == 1

        store.update_session(
            SESSION,
            workspace="C:/work/other",
            provider="alt",
            model="opencode/muse#high",
        )
        info = store.get_session(SESSION)
        assert info is not None
        assert info.workspace == "C:/work/other"
        assert info.provider == "alt"
        assert info.model == "opencode/muse#high"
        messages = store.messages(SESSION)
        assert [(m.role, m.content) for m in messages] == [
            ("user", "fix the failing tests"),
            ("notice", "workspace approved"),
            ("assistant", "All tests pass."),
        ]
        assert store.count() == 1
        assert store.latest_session() is not None
        assert [item.id for item in store.list_sessions()] == [SESSION]
    finally:
        store.close()


def test_title_is_secret_redacted_and_bounded(tmp_path: Path) -> None:
    store = _store(tmp_path / "sage-code.db")
    try:
        store.start_session(
            SESSION, workspace="C:/w", provider="opencode", model=""
        )
        store.append(
            SESSION,
            "user",
            "use token sk-ABCDEFGHIJKLMNOPQRSTUVWX123456 please",
        )
        info = store.get_session(SESSION)
        assert info is not None
        assert "sk-ABCDEFGHIJKLMNOPQRSTUVWX123456" not in info.title
        assert "[REDACTED:api_key]" in info.title
        assert "sk-" not in str(info.to_dict())
        assert len(info.title) <= 80
    finally:
        store.close()


def test_load_messages_limit_returns_newest_in_order(tmp_path: Path) -> None:
    store = _store(tmp_path / "sage-code.db")
    try:
        store.start_session(
            SESSION, workspace="C:/w", provider="opencode", model=""
        )
        for index in range(5):
            store.append(SESSION, "user" if index % 2 == 0 else "assistant", f"m{index}")
        newest = store.load_messages(SESSION, limit=3)
        assert [m.content for m in newest] == ["m2", "m3", "m4"]
    finally:
        store.close()


def test_newer_schema_is_refused_without_touching_file(tmp_path: Path) -> None:
    db = tmp_path / "sage-code.db"
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version = 99")
    conn.commit()
    conn.close()
    before = db.read_bytes()

    store = CodeSessionStore(db)
    with pytest.raises(CodeSessionError, match="newer"):
        store.open()
    store.close()
    assert db.read_bytes() == before


def test_corrupt_database_is_kept_as_is(tmp_path: Path) -> None:
    db = tmp_path / "sage-code.db"
    payload = b"this is not a sqlite database"
    db.write_bytes(payload)
    store = CodeSessionStore(db)
    with pytest.raises(CodeSessionError):
        store.open()
    store.close()
    assert db.exists()
    assert db.read_bytes() == payload


def test_in_memory_store_writes_no_file_and_validates_inputs(tmp_path: Path) -> None:
    store = CodeSessionStore.in_memory()
    store.open()
    try:
        store.start_session(
            SESSION, workspace="C:/w", provider="opencode", model=""
        )
        store.append(SESSION, "user", "hello")
        assert store.get_session(SESSION) is not None
        assert store.count() == 1
        with pytest.raises(CodeSessionError, match="invalid code session id"):
            store.start_session("bad", workspace="C:/w", provider="p")
        with pytest.raises(CodeSessionError, match="role"):
            store.append(SESSION, "system", "nope")
        with pytest.raises(CodeSessionError, match="empty"):
            store.append(SESSION, "user", "  ")
        with pytest.raises(CodeSessionError, match="not found"):
            store.append("code_missing", "user", "x")
    finally:
        store.close()
    assert list(tmp_path.iterdir()) == []


def test_delete_and_clear_sessions(tmp_path: Path) -> None:
    store = _store(tmp_path / "sage-code.db")
    try:
        for sid in ("code_one", "code_two"):
            store.start_session(
                sid, workspace="C:/w", provider="opencode", model=""
            )
            store.append(sid, "user", f"task {sid}")
        assert store.delete_session("code_one") is True
        assert store.delete_session("code_one") is False
        assert store.get_session("code_one") is None
        assert store.clear() == 1
        assert store.count() == 0
    finally:
        store.close()
