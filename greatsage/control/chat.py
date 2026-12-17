"""Tool-free conversational chat for the local control plane.

The dashboard Chat view is a presentation surface over the same local chat
contract as ``greatsage chat``:

- requests are built with ``tools=None`` and metadata ``source="chat"`` so
  even a provider with its own agent loop (OpenCode) receives a deny-all
  ruleset;
- transcripts use the local ``sage-chat.db`` store in ``core.data_dir``,
  never the memory subsystem;
- history failures degrade to a bounded in-memory store instead of breaking
  chat;
- prompts and replies are never logged, audited, or published in events.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from greatsage.chat import MAX_HISTORY_TURNS, SYSTEM_PROMPT
from greatsage.chat_history import (
    DATABASE_NAME,
    SESSION_ID_PATTERN,
    ChatHistoryStore,
    ChatMessage,
)
from greatsage.control.errors import (
    ControlBusyError,
    ControlNotFoundError,
    ControlUnavailableError,
    ControlValidationError,
)
from greatsage.control.views import safe_text
from greatsage.exceptions import ChatHistoryError, SageError
from greatsage.intelligence.models import AIRequest, Message

log = logging.getLogger("greatsage.control.chat")

_MAX_MESSAGE_CHARS = 8000
_MAX_SESSIONS = 50
_MAX_DISPLAY_MESSAGES = 100
_MAX_ERROR_CHARS = 500

_T = TypeVar("_T")


def _chat_message(value: Any) -> str:
    if not isinstance(value, str):
        raise ControlValidationError("message must be a string")
    cleaned = value.strip()
    if not cleaned:
        raise ControlValidationError("message must not be empty")
    if len(cleaned) > _MAX_MESSAGE_CHARS:
        raise ControlValidationError(
            f"message must be at most {_MAX_MESSAGE_CHARS} characters"
        )
    return cleaned


def _chat_session_id(value: Any) -> str:
    if not isinstance(value, str):
        raise ControlValidationError("session_id must be a string")
    cleaned = value.strip()
    if not cleaned:
        raise ControlValidationError("session_id must not be empty")
    if not SESSION_ID_PATTERN.fullmatch(cleaned):
        raise ControlValidationError("invalid chat session id")
    return cleaned


class ControlChat:
    """Thread-safe, tool-free chat controller for the local dashboard."""

    def __init__(self, runtime: Any) -> None:
        self._runtime = runtime
        self._lock = threading.RLock()
        self._generation_lock = threading.Lock()
        self._store: ChatHistoryStore | None = None
        self._persistent = False
        self._history_error: str | None = None

    # --- status / lifecycle ---------------------------------------------

    def _database_path(self) -> Path | None:
        config = getattr(self._runtime, "config", None)
        data_dir = getattr(getattr(config, "core", None), "data_dir", None)
        if not data_dir:
            return None
        try:
            return Path(data_dir) / DATABASE_NAME
        except TypeError:
            return None

    def _history_status_locked(self) -> dict[str, Any]:
        return {
            "history_available": bool(self._persistent),
            "history_detail": self._history_error,
        }

    def _use_ram_locked(self, reason: str) -> ChatHistoryStore:
        detail = safe_text(reason, _MAX_ERROR_CHARS) or "chat history unavailable"
        previous = self._store
        if previous is not None:
            try:
                previous.close()
            except Exception:
                pass
        try:
            store = ChatHistoryStore.in_memory()
            store.open()
        except ChatHistoryError as exc:
            self._store = None
            self._persistent = False
            self._history_error = detail
            raise ControlUnavailableError("chat history unavailable") from exc
        self._store = store
        self._persistent = False
        self._history_error = detail
        log.warning(
            "dashboard chat history unavailable; continuing RAM-only: %s",
            detail,
            extra={"component": "control"},
        )
        return store

    def _ensure_store_locked(self) -> ChatHistoryStore:
        if self._store is not None:
            return self._store
        path = self._database_path()
        if path is None:
            return self._use_ram_locked("chat history path unavailable")
        store = ChatHistoryStore(path)
        try:
            store.open()
        except ChatHistoryError as exc:
            store.close()
            return self._use_ram_locked(str(exc))
        self._store = store
        self._persistent = True
        self._history_error = None
        return store

    def _store_call(self, operation: Callable[[ChatHistoryStore], _T]) -> _T:
        with self._lock:
            store = self._ensure_store_locked()
            try:
                return operation(store)
            except ChatHistoryError as exc:
                fallback = self._use_ram_locked(str(exc))
                try:
                    return operation(fallback)
                except ChatHistoryError as retry_exc:
                    raise ControlUnavailableError(
                        "chat history unavailable: "
                        + safe_text(str(retry_exc), _MAX_ERROR_CHARS)
                    ) from retry_exc

    def close(self) -> None:
        """Close the chat history store; safe to call repeatedly."""
        with self._lock:
            if self._store is not None:
                try:
                    self._store.close()
                except Exception:
                    pass
            self._store = None
            self._persistent = False
            self._history_error = None

    # --- public operations ----------------------------------------------

    def sessions(self) -> dict[str, Any]:
        """List bounded saved-conversation metadata (no transcripts)."""
        items = self._store_call(
            lambda store: [
                info.to_dict()
                for info in store.list_sessions(limit=_MAX_SESSIONS)
            ]
        )
        with self._lock:
            return {"sessions": items, **self._history_status_locked()}

    def get(self, session_id: Any) -> dict[str, Any]:
        """Return one saved conversation transcript."""
        sid = _chat_session_id(session_id)

        def read(
            store: ChatHistoryStore,
        ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
            info = store.get_session(sid)
            if info is None:
                raise ControlNotFoundError(f"chat session not found: {sid}")
            messages = store.load_messages(sid, limit=_MAX_DISPLAY_MESSAGES)
            return info.to_dict(), [message.to_dict() for message in messages]

        info, messages = self._store_call(read)
        with self._lock:
            return {
                "session": info,
                "messages": messages,
                **self._history_status_locked(),
            }

    def send(self, message: Any, *, session_id: Any = None) -> dict[str, Any]:
        """Generate one tool-free reply and persist the exchange."""
        cleaned = _chat_message(message)
        explicit_sid: str | None = None
        if session_id not in (None, ""):
            explicit_sid = _chat_session_id(session_id)
        if not self._generation_lock.acquire(blocking=False):
            raise ControlBusyError("a chat reply is already being generated")
        try:
            intelligence = getattr(self._runtime, "intelligence", None)
            if intelligence is None or not hasattr(intelligence, "generate"):
                raise ControlUnavailableError(
                    "intelligence service is not available"
                )
            is_new = explicit_sid is None
            sid = explicit_sid or f"chat_{uuid.uuid4().hex[:12]}"

            def prepare(store: ChatHistoryStore) -> list[ChatMessage]:
                if is_new:
                    store.start_session(sid)
                    prior: list[ChatMessage] = []
                else:
                    if store.get_session(sid) is None:
                        raise ControlNotFoundError(
                            f"chat session not found: {sid}"
                        )
                    prior = store.load_messages(
                        sid, limit=MAX_HISTORY_TURNS * 2
                    )
                # Like the CLI chat, a failed generation still keeps the
                # user's turn in local history instead of losing it.
                store.append(sid, "user", cleaned)
                return prior

            prior = self._store_call(prepare)
            messages: list[Message] = [Message.system(SYSTEM_PROMPT)]
            for item in prior[-MAX_HISTORY_TURNS * 2 :]:
                if item.role == "assistant":
                    messages.append(Message.assistant(item.content))
                else:
                    messages.append(Message.user(item.content))
            messages.append(Message.user(cleaned))

            request = AIRequest(
                request_id=f"chat_{uuid.uuid4().hex[:8]}",
                messages=messages,
                # Conversation is tool-free by contract, including the
                # OpenCode adapter's deny-all session ruleset for source=chat.
                tools=None,
                metadata={
                    "source": "chat",
                    "session_id": sid,
                    "think": False,
                    "channel": "dashboard",
                },
            )
            try:
                response = intelligence.generate(request)
            except SageError as exc:
                raise ControlUnavailableError(
                    "generation failed: "
                    + safe_text(str(exc), _MAX_ERROR_CHARS)
                ) from exc
            except Exception as exc:
                log.warning(
                    "dashboard chat generation failed: %s",
                    safe_text(str(exc), _MAX_ERROR_CHARS),
                    extra={"component": "control"},
                )
                raise ControlUnavailableError("generation failed") from exc

            reply = (response.content or "").strip()
            if not reply:
                raise ControlUnavailableError(
                    "the model returned an empty reply"
                )

            def save_reply(
                store: ChatHistoryStore,
            ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
                if store.get_session(sid) is None:
                    # The persistent database failed after the prior read or
                    # while writing; reseed the RAM fallback with the visible
                    # transcript so the conversation stays coherent.
                    store.start_session(sid)
                    for item in prior:
                        store.append(sid, item.role, item.content)
                    store.append(sid, "user", cleaned)
                store.append(sid, "assistant", reply)
                info = store.get_session(sid)
                if info is None:
                    raise ControlUnavailableError(
                        "chat history was unavailable while saving the reply"
                    )
                saved = store.load_messages(sid, limit=_MAX_DISPLAY_MESSAGES)
                return info.to_dict(), [item.to_dict() for item in saved]

            info_view, message_views = self._store_call(save_reply)
            with self._lock:
                return {
                    "session": info_view,
                    "messages": message_views,
                    **self._history_status_locked(),
                }
        finally:
            self._generation_lock.release()

    def delete(self, session_id: Any) -> dict[str, Any]:
        """Delete one saved conversation (the server requires confirmation)."""
        sid = _chat_session_id(session_id)
        if not self._generation_lock.acquire(blocking=False):
            raise ControlBusyError(
                "chat history cannot change while a reply is being generated"
            )
        try:
            def remove(store: ChatHistoryStore) -> int:
                if store.get_session(sid) is None:
                    raise ControlNotFoundError(f"chat session not found: {sid}")
                return 1 if store.delete_session(sid) else 0

            deleted = self._store_call(remove)
            with self._lock:
                return {
                    "deleted": sid,
                    "deleted_count": deleted,
                    **self._history_status_locked(),
                }
        finally:
            self._generation_lock.release()

    def clear(self) -> dict[str, Any]:
        """Delete every saved conversation (the server requires confirmation)."""
        if not self._generation_lock.acquire(blocking=False):
            raise ControlBusyError(
                "chat history cannot change while a reply is being generated"
            )
        try:
            cleared = self._store_call(lambda store: store.clear())
            with self._lock:
                return {
                    "cleared": int(cleared),
                    **self._history_status_locked(),
                }
        finally:
            self._generation_lock.release()
