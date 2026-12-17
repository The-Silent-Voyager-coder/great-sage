"""Dashboard chat controller: tool-free, local history, bounded, fail-safe."""

from __future__ import annotations

import copy
import threading
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from greatsage.chat import MAX_HISTORY_TURNS, SYSTEM_PROMPT
from greatsage.chat_history import ChatHistoryStore
from greatsage.configuration.defaults import DEFAULTS
from greatsage.configuration.validation import build_config
from greatsage.control.chat import ControlChat
from greatsage.control.errors import (
    ControlBusyError,
    ControlNotFoundError,
    ControlUnavailableError,
    ControlValidationError,
)
from greatsage.exceptions import ChatHistoryError, SageError
from greatsage.intelligence.models import AIRequest


class _RecordingIntelligence:
    def __init__(self, reply: str = "Hello back.") -> None:
        self.reply = reply
        self.error: Exception | None = None
        self.gate: tuple[threading.Event, threading.Event] | None = None
        self.calls: list[AIRequest] = []

    def generate(self, request: AIRequest) -> Any:
        self.calls.append(request)
        if self.gate is not None:
            started, release = self.gate
            started.set()
            release.wait(timeout=5)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(content=self.reply)


class _Forbidden:
    """Any access means chat crossed a boundary it must never touch."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"chat must not use this service ({name})")


class _FakeRuntime:
    def __init__(self, tmp_path: Any, *, reply: str = "Hello back.") -> None:
        config = build_config(copy.deepcopy(DEFAULTS))
        self.config = replace(
            config, core=replace(config.core, data_dir=tmp_path / "data")
        )
        self.intelligence = _RecordingIntelligence(reply)
        self.memory = _Forbidden()
        self.tools = _Forbidden()


def test_send_persists_tool_free_exchange_and_reuses_history(
    tmp_path: Any,
) -> None:
    runtime = _FakeRuntime(tmp_path)
    chat = ControlChat(runtime)
    try:
        first = chat.send("Hello there")
        session_id = first["session"]["id"]
        assert session_id.startswith("chat_")
        assert first["session"]["title"] == "Hello there"
        assert first["session"]["turns"] == 1
        assert first["history_available"] is True
        assert [(m["role"], m["content"]) for m in first["messages"]] == [
            ("user", "Hello there"),
            ("assistant", "Hello back."),
        ]

        request = runtime.intelligence.calls[0]
        assert isinstance(request, AIRequest)
        assert request.tools is None
        assert request.system_prompt is None
        assert request.metadata["source"] == "chat"
        assert request.metadata["session_id"] == session_id
        assert request.metadata["channel"] == "dashboard"
        assert request.metadata["think"] is False
        assert [m.content for m in request.messages] == [
            SYSTEM_PROMPT,
            "Hello there",
        ]
        assert request.messages[0].role.value == "system"

        runtime.intelligence.reply = "Second reply."
        second = chat.send("Second question", session_id=session_id)
        assert second["session"]["id"] == session_id
        assert second["session"]["turns"] == 2
        assert [m["role"] for m in second["messages"]] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]
        assert [m["content"] for m in second["messages"]] == [
            "Hello there",
            "Hello back.",
            "Second question",
            "Second reply.",
        ]
        second_request = runtime.intelligence.calls[1]
        assert second_request.tools is None
        assert [m.content for m in second_request.messages] == [
            SYSTEM_PROMPT,
            "Hello there",
            "Hello back.",
            "Second question",
        ]
        assert second_request.metadata["session_id"] == session_id

        data_dir = tmp_path / "data"
        assert (data_dir / "sage-chat.db").is_file()
        assert not (data_dir / "sage-memory.db").exists()
    finally:
        chat.close()


def test_new_controller_reloads_saved_conversations(tmp_path: Any) -> None:
    runtime = _FakeRuntime(tmp_path)
    chat = ControlChat(runtime)
    try:
        created = chat.send("Remember this locally")
        sid = created["session"]["id"]
    finally:
        chat.close()

    reloaded_runtime = _FakeRuntime(tmp_path)
    reloaded = ControlChat(reloaded_runtime)
    try:
        listing = reloaded.sessions()
        assert listing["history_available"] is True
        assert [item["id"] for item in listing["sessions"]] == [sid]
        detail = reloaded.get(sid)
        assert [m["content"] for m in detail["messages"]] == [
            "Remember this locally",
            "Hello back.",
        ]
    finally:
        reloaded.close()


def test_missing_intelligence_does_not_write_history(tmp_path: Any) -> None:
    runtime = _FakeRuntime(tmp_path)
    runtime.intelligence = None  # type: ignore[assignment]
    chat = ControlChat(runtime)
    try:
        with pytest.raises(ControlUnavailableError) as caught:
            chat.send("hello")
        assert "intelligence service is not available" in str(caught.value)
        assert chat.sessions()["sessions"] == []
    finally:
        chat.close()


def test_validation_and_unknown_session_errors(tmp_path: Any) -> None:
    runtime = _FakeRuntime(tmp_path)
    chat = ControlChat(runtime)
    try:
        for bad in (None, 5, "", "   ", "x" * 8001):
            with pytest.raises(ControlValidationError):
                chat.send(bad)
        for bad_session in (5, ["chat_x"], "../escape", "chat_", "chat_bad!"):
            with pytest.raises(ControlValidationError):
                chat.send("hello", session_id=bad_session)
            with pytest.raises(ControlValidationError):
                chat.get(bad_session)
            with pytest.raises(ControlValidationError):
                chat.delete(bad_session)
        with pytest.raises(ControlNotFoundError):
            chat.get("chat_missing00001")
        with pytest.raises(ControlNotFoundError):
            chat.send("hello", session_id="chat_missing00001")
        with pytest.raises(ControlNotFoundError):
            chat.delete("chat_missing00001")
        assert runtime.intelligence.calls == []
        assert chat.sessions()["sessions"] == []
    finally:
        chat.close()


def test_generation_failure_keeps_user_turn_and_can_continue(
    tmp_path: Any,
) -> None:
    runtime = _FakeRuntime(tmp_path)
    chat = ControlChat(runtime)
    try:
        runtime.intelligence.error = SageError("provider offline")
        with pytest.raises(ControlUnavailableError) as caught:
            chat.send("still here")
        assert "generation failed" in str(caught.value)
        assert "provider offline" in str(caught.value)

        listing = chat.sessions()
        assert len(listing["sessions"]) == 1
        sid = listing["sessions"][0]["id"]
        failed = chat.get(sid)
        assert [(m["role"], m["content"]) for m in failed["messages"]] == [
            ("user", "still here")
        ]

        runtime.intelligence.error = None
        runtime.intelligence.reply = "Recovered."
        recovered = chat.send("try again", session_id=sid)
        assert [m["content"] for m in recovered["messages"]] == [
            "still here",
            "try again",
            "Recovered.",
        ]
        recovered_request = runtime.intelligence.calls[-1]
        assert [m.content for m in recovered_request.messages][-2:] == [
            "still here",
            "try again",
        ]
    finally:
        chat.close()


def test_empty_reply_is_unavailable_and_keeps_user_turn(tmp_path: Any) -> None:
    runtime = _FakeRuntime(tmp_path, reply="   ")
    chat = ControlChat(runtime)
    try:
        with pytest.raises(ControlUnavailableError) as caught:
            chat.send("hello")
        assert "empty reply" in str(caught.value)
        listing = chat.sessions()
        assert len(listing["sessions"]) == 1
        sid = listing["sessions"][0]["id"]
        assert [m["role"] for m in chat.get(sid)["messages"]] == ["user"]
    finally:
        chat.close()


def test_generation_error_redacts_secret_shaped_details(
    tmp_path: Any, caplog: Any
) -> None:
    secret = "sk-ABCDEFGHIJKLMNOPQRSTUV"
    runtime = _FakeRuntime(tmp_path)
    runtime.intelligence.error = RuntimeError(f"upstream echoed {secret}")
    chat = ControlChat(runtime)
    try:
        with pytest.raises(ControlUnavailableError) as caught:
            chat.send("hello")
        assert secret not in str(caught.value)
        assert str(caught.value) == "generation failed"
        assert secret not in caplog.text
        assert "REDACTED" in caplog.text
    finally:
        chat.close()


def test_sage_error_detail_is_bounded_and_redacted(tmp_path: Any) -> None:
    secret = "sk-ABCDEFGHIJKLMNOPQRSTUV"
    runtime = _FakeRuntime(tmp_path)
    runtime.intelligence.error = SageError("bad " + secret + " " + "x" * 1000)
    chat = ControlChat(runtime)
    try:
        with pytest.raises(ControlUnavailableError) as caught:
            chat.send("hello")
        message = str(caught.value)
        assert secret not in message
        assert len(message) < 600
    finally:
        chat.close()


def test_busy_rejects_concurrent_send_delete_and_clear(tmp_path: Any) -> None:
    runtime = _FakeRuntime(tmp_path)
    chat = ControlChat(runtime)
    try:
        sid = chat.send("first")["session"]["id"]
        started = threading.Event()
        release = threading.Event()
        runtime.intelligence.gate = (started, release)
        results: list[dict[str, Any]] = []
        errors: list[BaseException] = []

        def worker() -> None:
            try:
                results.append(chat.send("slow", session_id=sid))
            except BaseException as exc:  # pragma: no cover - asserted below
                errors.append(exc)

        thread = threading.Thread(target=worker)
        thread.start()
        assert started.wait(timeout=3)
        with pytest.raises(ControlBusyError):
            chat.send("other", session_id=sid)
        with pytest.raises(ControlBusyError):
            chat.delete(sid)
        with pytest.raises(ControlBusyError):
            chat.clear()
        release.set()
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert errors == []
        assert [m["content"] for m in results[0]["messages"]][-2:] == [
            "slow",
            "Hello back.",
        ]
        assert results[0]["history_available"] is True
    finally:
        release.set()
        chat.close()


def test_delete_and_clear_remove_saved_conversations(tmp_path: Any) -> None:
    runtime = _FakeRuntime(tmp_path)
    chat = ControlChat(runtime)
    try:
        first = chat.send("first conversation")["session"]["id"]
        second = chat.send("second conversation")["session"]["id"]
        assert len(chat.sessions()["sessions"]) == 2

        deleted = chat.delete(first)
        assert deleted == {
            "deleted": first,
            "deleted_count": 1,
            "history_available": True,
            "history_detail": None,
        }
        with pytest.raises(ControlNotFoundError):
            chat.get(first)
        with pytest.raises(ControlNotFoundError):
            chat.delete(first)
        assert [item["id"] for item in chat.sessions()["sessions"]] == [second]

        cleared = chat.clear()
        assert cleared["cleared"] == 1
        assert cleared["history_available"] is True
        assert chat.sessions()["sessions"] == []
        with pytest.raises(ControlNotFoundError):
            chat.get(second)
    finally:
        chat.close()


def test_corrupt_history_degrades_to_ram_and_preserves_file(
    tmp_path: Any,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    database = data_dir / "sage-chat.db"
    original = b"not a sqlite database" * 40
    database.write_bytes(original)

    runtime = _FakeRuntime(tmp_path)
    chat = ControlChat(runtime)
    try:
        sent = chat.send("hello without a database")
        assert sent["history_available"] is False
        assert sent["history_detail"]
        sid = sent["session"]["id"]
        assert [m["content"] for m in sent["messages"]] == [
            "hello without a database",
            "Hello back.",
        ]
        assert database.read_bytes() == original

        listing = chat.sessions()
        assert listing["history_available"] is False
        assert [item["id"] for item in listing["sessions"]] == [sid]
        assert len(chat.get(sid)["messages"]) == 2

        runtime.intelligence.reply = "Still talking."
        second = chat.send("second", session_id=sid)
        assert second["history_available"] is False
        assert [m["content"] for m in second["messages"]][-2:] == [
            "second",
            "Still talking.",
        ]

        assert chat.delete(sid)["deleted_count"] == 1
        assert chat.sessions()["sessions"] == []
        assert database.read_bytes() == original
    finally:
        chat.close()
    assert database.read_bytes() == original


def test_missing_config_path_degrades_to_ram(tmp_path: Any) -> None:
    runtime = SimpleNamespace(
        config=SimpleNamespace(core=SimpleNamespace(data_dir=None)),
        intelligence=_RecordingIntelligence("ok"),
    )
    chat = ControlChat(runtime)
    try:
        sent = chat.send("hello")
        assert sent["history_available"] is False
        assert sent["history_detail"] == "chat history path unavailable"
        assert [m["content"] for m in sent["messages"]] == ["hello", "ok"]
        assert len(chat.sessions()["sessions"]) == 1
    finally:
        chat.close()

    bad_runtime = SimpleNamespace(
        config=SimpleNamespace(core=SimpleNamespace(data_dir=123)),
        intelligence=_RecordingIntelligence("ok"),
    )
    bad_chat = ControlChat(bad_runtime)
    try:
        sent = bad_chat.send("hello")
        assert sent["history_available"] is False
        assert "chat history path unavailable" in sent["history_detail"]
    finally:
        bad_chat.close()


def test_mid_exchange_database_failure_reseeds_ram_fallback(
    tmp_path: Any, monkeypatch: Any
) -> None:
    runtime = _FakeRuntime(tmp_path)
    chat = ControlChat(runtime)
    original_append = ChatHistoryStore.append
    failed = {"done": False}

    def flaky_append(
        self: ChatHistoryStore,
        session_id: str,
        role: str,
        content: str,
        *,
        created_at: Any = None,
    ) -> None:
        if (
            role == "assistant"
            and str(self.database_path) != ":memory:"
            and not failed["done"]
        ):
            failed["done"] = True
            raise ChatHistoryError("disk full")
        original_append(
            self, session_id, role, content, created_at=created_at
        )

    monkeypatch.setattr(ChatHistoryStore, "append", flaky_append)
    try:
        sent = chat.send("hello")
        assert failed["done"] is True
        assert sent["history_available"] is False
        assert [m["content"] for m in sent["messages"]] == [
            "hello",
            "Hello back.",
        ]
        listing = chat.sessions()
        assert listing["history_available"] is False
        assert len(listing["sessions"]) == 1
        assert listing["sessions"][0]["turns"] == 1
        sid = listing["sessions"][0]["id"]
        assert [m["content"] for m in chat.get(sid)["messages"]] == [
            "hello",
            "Hello back.",
        ]
    finally:
        chat.close()


def test_bounded_session_list_display_and_context(tmp_path: Any) -> None:
    config = build_config(copy.deepcopy(DEFAULTS))
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    database = data_dir / "sage-chat.db"
    store = ChatHistoryStore(database)
    store.open()
    try:
        for index in range(55):
            sid = f"chat_seed{index:03d}"
            store.start_session(sid)
            store.append(sid, "user", f"seed {index}")
        long_sid = "chat_long000001"
        store.start_session(long_sid)
        for index in range(101):
            store.append(long_sid, "user", f"u{index}")
            store.append(long_sid, "assistant", f"a{index}")
    finally:
        store.close()

    runtime = SimpleNamespace(
        config=replace(
            config, core=replace(config.core, data_dir=data_dir)
        ),
        intelligence=_RecordingIntelligence("latest"),
    )
    chat = ControlChat(runtime)
    try:
        listing = chat.sessions()
        assert len(listing["sessions"]) == 50
        listed_ids = {item["id"] for item in listing["sessions"]}
        assert long_sid in listed_ids
        assert "chat_seed000" not in listed_ids
        assert "chat_seed006" in listed_ids
        detail = chat.get(long_sid)
        assert len(detail["messages"]) == 100
        assert detail["messages"][-1]["content"] == "a100"

        sent = chat.send("next", session_id=long_sid)
        request = runtime.intelligence.calls[0]
        assert len(request.messages) == 1 + MAX_HISTORY_TURNS * 2 + 1
        assert request.messages[-1].content == "next"
        assert len(sent["messages"]) == 100
        assert sent["messages"][-1]["content"] == "latest"
    finally:
        chat.close()


def test_close_releases_database_handle(tmp_path: Any) -> None:
    runtime = _FakeRuntime(tmp_path)
    chat = ControlChat(runtime)
    chat.send("hello")
    database = tmp_path / "data" / "sage-chat.db"
    assert database.is_file()
    chat.close()
    chat.close()
    database.unlink()
    assert not database.exists()
