"""Local control-plane state.

The control plane is deliberately thin: it starts bounded agent runs through
``AgentService`` and explicitly approved plan/resume runs through
``TaskService``, exposes the pending-approval queue from
``ApprovalBroker``, and reports read-only plan/task state. It never executes
a tool or approves a request itself.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from greatsage.agent.approval_broker import ApprovalBroker
from greatsage.control.chat import ControlChat
from greatsage.control.errors import (
    ControlBusyError,
    ControlNotFoundError,
    ControlUnavailableError,
    ControlValidationError,
)
from greatsage.control.views import (
    agent_run_detail,
    agent_run_summary,
    bounded_entry,
    memory_detail,
    memory_summary,
    plan_detail,
    plan_summary,
    task_detail,
    task_report,
    task_summary,
    tool_view,
    workspace_summary,
)
from greatsage.events.models import (
    AGENT_CANCELLED,
    AGENT_COMPLETED,
    AGENT_FAILED,
    AGENT_LIMIT_REACHED,
    AGENT_STARTED,
    AGENT_STEP_COMPLETED,
    AGENT_STEP_STARTED,
    AGENT_TIMED_OUT,
    AGENT_TOOL_CALL_COMPLETED,
    AGENT_TOOL_CALL_REQUESTED,
    Event,
)
from greatsage.exceptions import (
    DelegationUnavailableError,
    DelegationValidationError,
    MemoryNotFoundError,
    MemoryUnavailableError,
    MemoryValidationError,
    PlanningUnavailableError,
    PlanningValidationError,
    SchedulerUnavailableError,
    SchedulerValidationError,
    TaskUnavailableError,
    TaskValidationError,
    VoiceUnavailableError,
    VoiceValidationError,
    WorkspaceUnavailableError,
    WorkspaceValidationError,
)
from greatsage.intelligence.benchmark import (
    collect_cpu,
    collect_gpu,
    collect_memory,
    collect_platform,
)
from greatsage.interface.service import HudService
from greatsage.memory.models import MemoryType
from greatsage.observability.audit_view import (
    AuditLogError,
    search_audit,
    tail_audit,
)
from greatsage.tools.redaction import redact_secrets
from greatsage.tools.system_tools import storage_summary
from greatsage.vision.capture import build_capture_manager
from greatsage.vision.grounding import build_grounding
from greatsage.vision.service import VisionService
from greatsage.voice.service import VoiceService

if TYPE_CHECKING:
    from greatsage.core.runtime import Runtime

log = logging.getLogger("greatsage.control.state")

_MAX_PROMPT = 8000
_MAX_IDENTIFIER = 128
_MAX_STEPS = 25
_MAX_GOAL = 600
_MAX_PATH = 1000
_MAX_FINAL_TEXT = 20_000
_MAX_ERROR_TEXT = 4_000
_MAX_PLANS = 25
_MAX_TASKS = 25
_MAX_RUNS = 20
_MAX_WORKSPACES = 25
_MAX_MEMORIES = 50
_MAX_MEMORY_CONTENT = 8000
_MAX_MEMORY_REINDEX = 200
_DEFAULT_MEMORY_REINDEX = 50
_UNSET = object()
_MAX_TIMELINE = 200
_MAX_ACTIVITY = 100
_MAX_AUDIT_SCAN = 200
_MAX_LOG_LINES = 200
_MAX_LOG_SCAN_LINES = 1000
_MAX_LOG_BYTES = 512 * 1024
_MAX_TOOL_EXECUTIONS = 40
_MAX_TRANSCRIPTS = 10
_MAX_CAPTURES = 10
_MAX_SERVICE_TASKS = 10
_MAX_SERVICE_TEXT = 1000
_HEALTH_CACHE_SECONDS = 2.0
_OVERVIEW_CACHE_SECONDS = 2.0
_SYSTEM_CACHE_SECONDS = 15.0
_SERVICES_CACHE_SECONDS = 3.0
_OVERVIEW_LIMIT = 5

# Live run timeline: agent-loop events only (metadata, never prompts or
# argument values). Tool arguments stay in the audit log/events, not here.
_TIMELINE_EVENTS = (
    AGENT_STARTED,
    AGENT_STEP_STARTED,
    AGENT_TOOL_CALL_REQUESTED,
    AGENT_TOOL_CALL_COMPLETED,
    AGENT_STEP_COMPLETED,
    AGENT_COMPLETED,
    AGENT_FAILED,
    AGENT_CANCELLED,
    AGENT_TIMED_OUT,
    AGENT_LIMIT_REACHED,
)
_TIMELINE_KEYS = (
    "step",
    "sequence",
    "tool_id",
    "request_id",
    "success",
    "duration_ms",
    "state",
    "tool_calls",
    "steps",
    "provider",
    "content_length",
    "error",
    "reason",
    "limit",
)


class ControlState:
    """Thread-safe, transport-neutral state for one local control server."""

    def __init__(self, runtime: Runtime, *, token: str) -> None:
        self._runtime = runtime
        self._token = token
        self._lock = threading.Lock()
        self._chat = ControlChat(runtime)
        self._broker: ApprovalBroker | None = None
        self._thread: threading.Thread | None = None
        self._kind: str | None = None
        self._plan_id: str | None = None
        self._task_id: str | None = None
        self._started_at: float | None = None
        self._finished_at: float | None = None
        self._last_result: dict[str, Any] | None = None
        self._last_error: str | None = None
        self._health_lock = threading.Lock()
        self._health: dict[str, Any] = {}
        self._health_at = 0.0
        self._overview_lock = threading.Lock()
        self._overview: dict[str, Any] = {}
        self._overview_at = 0.0
        self._system_lock = threading.Lock()
        self._system: dict[str, Any] = {}
        self._system_at = 0.0
        self._services_lock = threading.Lock()
        self._services: dict[str, Any] = {}
        self._services_at = 0.0
        self._timeline_lock = threading.Lock()
        self._timeline: list[dict[str, Any]] = []
        self._timeline_seq = 0
        self._timeline_task_id: str | None = None
        self._subscriptions: list[Any] = []
        bus = getattr(runtime, "bus", None)
        if bus is not None and hasattr(bus, "subscribe"):
            for event_type in _TIMELINE_EVENTS:
                try:
                    self._subscriptions.append(bus.subscribe(self._on_agent_event, event_type))
                except Exception:  # a closed/fake bus must never break the page
                    log.debug(
                        "control-plane event subscription failed",
                        exc_info=True,
                        extra={"component": "control"},
                    )

    @property
    def token(self) -> str:
        return self._token

    def close(self) -> None:
        """Release the event subscriptions owned by this state."""
        bus = getattr(self._runtime, "bus", None)
        if bus is not None and hasattr(bus, "unsubscribe"):
            for sub in self._subscriptions:
                try:
                    bus.unsubscribe(sub)
                except Exception:
                    log.debug(
                        "control-plane event unsubscribe failed",
                        exc_info=True,
                        extra={"component": "control"},
                    )
        self._subscriptions.clear()
        self._chat.close()

    def _on_agent_event(self, event: Event) -> None:
        """Record one bounded, metadata-only live timeline entry."""
        payload = dict(event.payload or {})
        with self._lock:
            if self._kind != "agent":
                return
            thread = self._thread
            if thread is None or not thread.is_alive():
                return
            if self._timeline_task_id is None:
                self._timeline_task_id = event.task_id
            elif event.task_id != self._timeline_task_id:
                return
            entry: dict[str, Any] = {
                "event": event.type,
                "at": event.timestamp.isoformat(),
            }
            for key in _TIMELINE_KEYS:
                if key in payload and payload[key] is not None:
                    entry[key] = payload[key]
            if entry.get("error"):
                error_text = entry["error"]
                redacted = redact_secrets(str(error_text)) or ""
                entry["error"] = redacted[:200]
            with self._timeline_lock:
                self._timeline_seq += 1
                entry["seq"] = self._timeline_seq
                self._timeline.append(entry)
                if len(self._timeline) > _MAX_TIMELINE:
                    del self._timeline[: -_MAX_TIMELINE]

    # --- agent execution ------------------------------------------------

    def start_agent(
        self,
        prompt: Any,
        *,
        session_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        max_steps: int | None = None,
    ) -> dict[str, Any]:
        """Start one bounded agent run; 409-style errors are typed."""
        cleaned_prompt = _text(prompt, "prompt", _MAX_PROMPT)
        if not cleaned_prompt:
            raise ControlValidationError("prompt must not be empty")
        session_id = _optional_text(session_id, "session_id")
        provider = _optional_text(provider, "provider")
        model = _optional_text(model, "model")
        if max_steps is not None:
            if isinstance(max_steps, bool) or not isinstance(max_steps, int):
                raise ControlValidationError("max_steps must be an integer")
            if not 1 <= max_steps <= _MAX_STEPS:
                raise ControlValidationError(f"max_steps must be 1..{_MAX_STEPS}")

        broker = ApprovalBroker(wait_seconds=_approval_wait(self._runtime))
        self._start(
            "agent",
            target=self._agent_worker,
            args=(cleaned_prompt, session_id, provider, model, max_steps, broker),
            broker=broker,
        )
        return self.run_snapshot()

    # --- plan/task execution -------------------------------------------

    def start_task(self, plan_id: Any) -> dict[str, Any]:
        """Run a READY plan through TaskService with explicit approval."""
        identifier = _identifier(plan_id, "plan_id")
        plan = self._get_plan_dict(identifier)
        if plan.get("status") != "ready":
            raise ControlValidationError(
                f"plan {identifier} is {plan.get('status', 'unknown')}; "
                "approve it before execution"
            )
        self._require_task_available()
        task_id = f"task_control_{uuid.uuid4().hex}"
        self._start(
            "task",
            target=self._task_worker,
            args=(identifier, task_id),
            plan_id=identifier,
            task_id=task_id,
        )
        return self.run_snapshot()

    def start_resume(self, task_id: Any) -> dict[str, Any]:
        """Resume a failed/timed-out/paused task with explicit approval."""
        identifier = _identifier(task_id, "task_id")
        task = self._get_task_dict(identifier)
        state = str(task.get("state", ""))
        if state in ("completed", "cancelled", "running"):
            raise ControlValidationError(
                f"task {identifier} is {state}; it cannot be resumed"
            )
        self._require_task_available()
        plan_id = str(task.get("plan_id") or "")
        self._start(
            "task",
            target=self._resume_worker,
            args=(identifier,),
            plan_id=plan_id,
            task_id=identifier,
        )
        return self.run_snapshot()

    def cancel(self) -> bool:
        """Reject outstanding approvals and request cancellation (best-effort)."""
        with self._lock:
            broker = self._broker
            kind = self._kind
            task_id = self._task_id
        if broker is not None:
            broker.reject_all()
        try:
            if kind == "task" and task_id:
                self._runtime.task.cancel(task_id)
            else:
                self._runtime.agent.cancel()
        except Exception as exc:  # cancellation is best effort at this boundary
            log.warning(
                "control-plane cancellation failed: %s",
                exc,
                extra={"component": "control"},
            )
            return False
        return True

    def decide(self, request_id: str, *, approve: bool) -> bool:
        """Answer one pending approval; false when it is no longer pending."""
        with self._lock:
            broker = self._broker
        if broker is None:
            return False
        if approve:
            return broker.approve(request_id)
        return broker.reject(request_id)

    def run_snapshot(self) -> dict[str, Any]:
        """Return the current/last execution without probing subsystem health."""
        with self._lock:
            thread = self._thread
            active = thread is not None and thread.is_alive()
            broker = self._broker
            kind = self._kind
            started_at = self._started_at
            finished_at = self._finished_at
            plan_id = self._plan_id
            task_id = self._task_id
            result = dict(self._last_result) if self._last_result is not None else None
            error = self._last_error
            with self._timeline_lock:
                timeline = list(self._timeline)
        pending = [item.to_dict() for item in broker.pending()] if broker else []
        if result:
            task_id = result.get("task_id") or result.get("id") or task_id
            plan_id = result.get("plan_id") or plan_id
        return {
            "active": active,
            "kind": kind,
            "task_id": task_id,
            "plan_id": plan_id,
            "started_at": started_at,
            "finished_at": finished_at,
            "result": result,
            "error": error,
            "timeline": timeline,
            "approvals": pending,
        }

    def snapshot(self) -> dict[str, Any]:
        """One JSON-safe snapshot for the dashboard/API."""
        agent_health = self._safe_health(lambda: self._runtime.agent.health())
        planning_health = self._safe_health(lambda: self._runtime.planning.health())
        task_health = self._safe_health(lambda: self._runtime.task.health())
        try:
            plans = self.list_plans()
        except Exception:
            plans = []
        try:
            tasks = self.list_tasks()
        except Exception:
            tasks = []
        try:
            runs = self.list_agent_runs()
        except Exception:
            runs = []
        return {
            "status": self._health_snapshot(),
            "hud": self._hud_snapshot(),
            "agent": agent_health,
            "planning": planning_health,
            "task": task_health,
            "run": self.run_snapshot(),
            "runs": runs,
            "plans": plans,
            "tasks": tasks,
        }

    # --- memory --------------------------------------------------------

    def list_memories(
        self,
        *,
        query: Any = None,
        memory_type: Any = None,
        source: Any = None,
        provenance: Any = None,
        minimum_confidence: Any = None,
        semantic: Any = None,
        limit: Any = None,
        offset: Any = None,
    ) -> dict[str, Any]:
        """Bounded metadata-only search/list; content is never returned here."""
        cleaned_query = _optional_text(query, "query")
        parsed_type = _memory_type_arg(memory_type)
        cleaned_source = _optional_text(source, "source")
        cleaned_provenance = _optional_text(provenance, "provenance")
        parsed_confidence = _confidence_arg(minimum_confidence, "minimum_confidence")
        parsed_semantic = _bool_arg(semantic, "semantic", default=False)
        parsed_limit = _int_arg(limit, "limit", 1, _MAX_MEMORIES, _MAX_MEMORIES)
        parsed_offset = _int_arg(offset, "offset", 0, 1_000_000, 0)
        try:
            result = self._runtime.memory.retrieve(
                query=cleaned_query or None,
                memory_type=parsed_type,
                source=cleaned_source,
                provenance=cleaned_provenance,
                minimum_confidence=parsed_confidence,
                semantic=parsed_semantic,
                limit=parsed_limit,
                offset=parsed_offset,
            )
        except Exception as exc:
            raise _memory_error(exc) from exc
        return {
            "items": [
                memory_summary(item.to_dict(include_content=False))
                for item in result.items
            ],
            "total": int(result.total),
            "query": cleaned_query or None,
            "semantic": parsed_semantic,
        }

    def get_memory(
        self,
        memory_id: Any,
        *,
        reveal: Any = None,
        include_expired: Any = None,
        include_deleted: Any = None,
    ) -> dict[str, Any]:
        identifier = _identifier(memory_id, "memory_id")
        show_content = _bool_arg(reveal, "reveal", default=False)
        include_expired_bool = _bool_arg(
            include_expired, "include_expired", default=False
        )
        include_deleted_bool = _bool_arg(
            include_deleted, "include_deleted", default=False
        )
        try:
            memory = self._runtime.memory.get(
                identifier,
                include_expired=include_expired_bool,
                include_deleted=include_deleted_bool,
            )
        except Exception as exc:
            raise _memory_error(exc) from exc
        if memory is None:
            raise ControlNotFoundError(f"memory not found: {identifier}")
        data = memory.to_dict(include_content=show_content)
        return memory_detail(data, include_content=show_content)

    def add_memory(
        self,
        content: Any,
        *,
        memory_type: Any = None,
        source: Any = None,
        provenance: Any = None,
        confidence: Any = None,
        expires_at: Any = None,
        session_id: Any = None,
    ) -> dict[str, Any]:
        """Deliberate save through MemoryService.remember (never automatic)."""
        cleaned_content = _text(content, "content", _MAX_MEMORY_CONTENT)
        if not cleaned_content:
            raise ControlValidationError("content must not be empty")
        parsed_type = _memory_type_arg(memory_type) or MemoryType.LONG_TERM
        cleaned_source = _optional_text(source, "source") or "dashboard"
        cleaned_provenance = (
            _optional_text(provenance, "provenance") or "user_explicit"
        )
        parsed_confidence = _confidence_arg(confidence, "confidence")
        expiry = _future_timestamp(expires_at)
        cleaned_session = _optional_text(session_id, "session_id")
        try:
            memory = self._runtime.memory.remember(
                cleaned_content,
                memory_type=parsed_type,
                source=cleaned_source,
                provenance=cleaned_provenance,
                confidence=parsed_confidence,
                expires_at=expiry,
                session_id=cleaned_session,
            )
        except Exception as exc:
            raise _memory_error(exc) from exc
        return memory_detail(
            memory.to_dict(include_content=False), include_content=False
        )

    def update_memory(
        self,
        memory_id: Any,
        *,
        content: Any = _UNSET,
        confidence: Any = _UNSET,
        expires_at: Any = _UNSET,
    ) -> dict[str, Any]:
        """Edit content/confidence/expiry; metadata and provenance are kept."""
        identifier = _identifier(memory_id, "memory_id")
        changes: dict[str, Any] = {}
        if content is not _UNSET:
            cleaned = _text(content, "content", _MAX_MEMORY_CONTENT)
            if not cleaned:
                raise ControlValidationError("content must not be empty")
            changes["content"] = cleaned
        if confidence is not _UNSET:
            parsed = _confidence_arg(confidence, "confidence")
            if parsed is None:
                raise ControlValidationError("confidence must be between 0.0 and 1.0")
            changes["confidence"] = parsed
        if expires_at is not _UNSET:
            changes["expires_at"] = _future_timestamp(expires_at)
        if not changes:
            raise ControlValidationError("no changes supplied")
        try:
            memory = self._runtime.memory.update(identifier, **changes)
        except Exception as exc:
            raise _memory_error(exc) from exc
        return memory_detail(
            memory.to_dict(include_content=False), include_content=False
        )

    def delete_memory(self, memory_id: Any) -> dict[str, Any]:
        """Auditable soft delete; the server requires an explicit confirmation."""
        identifier = _identifier(memory_id, "memory_id")
        try:
            self._runtime.memory.forget(identifier)
        except Exception as exc:
            raise _memory_error(exc) from exc
        return {"deleted": identifier, "deleted_count": 1}

    # --- dashboard chat (tool-free) ------------------------------------

    def chat_sessions(self) -> dict[str, Any]:
        """Saved conversation metadata for the local Chat view."""
        return self._chat.sessions()

    def get_chat(self, session_id: Any) -> dict[str, Any]:
        """One saved conversation transcript (loopback + token gated)."""
        return self._chat.get(session_id)

    def send_chat(
        self, message: Any, *, session_id: Any = None
    ) -> dict[str, Any]:
        """Generate one tool-free reply through IntelligenceService."""
        return self._chat.send(message, session_id=session_id)

    def delete_chat(self, session_id: Any) -> dict[str, Any]:
        """Delete one saved conversation; the server checks confirmation."""
        return self._chat.delete(session_id)

    def clear_chat(self) -> dict[str, Any]:
        """Clear every saved conversation; the server checks confirmation."""
        return self._chat.clear()

    def reindex_memory(self, *, limit: Any = None) -> dict[str, Any]:
        """Explicit embedding backfill (metadata-only result, no content)."""
        parsed_limit = _int_arg(
            limit,
            "limit",
            1,
            _MAX_MEMORY_REINDEX,
            _DEFAULT_MEMORY_REINDEX,
        )
        try:
            result = self._runtime.memory.reindex_embeddings(limit=parsed_limit)
        except Exception as exc:
            raise _memory_error(exc) from exc
        return {
            "model": _safe_text(result.get("model", "") or "")[:120],
            "embedded": _nonneg_int(result.get("embedded")),
            "failed": _nonneg_int(result.get("failed")),
            "skipped": _nonneg_int(result.get("skipped")),
        }

    # --- activity / logs / tools / system -------------------------------

    def activity(
        self,
        *,
        query: Any = None,
        event: Any = None,
        source: Any = None,
        limit: Any = None,
    ) -> dict[str, Any]:
        """Read-only audit feed; every field is already redacted on disk."""
        cleaned_query = _optional_query(query, "query")
        cleaned_event = _optional_filter(event, "event")
        cleaned_source = _optional_filter(source, "source")
        parsed_limit = _int_arg(limit, "limit", 1, _MAX_ACTIVITY, 50)
        path = _audit_path(self._runtime)
        if path is None:
            return {
                "entries": [],
                "total": 0,
                "available": False,
                "detail": "no audit log configured",
            }
        try:
            if cleaned_query:
                entries = search_audit(path, cleaned_query, limit=_MAX_AUDIT_SCAN)
            else:
                entries = list(reversed(tail_audit(path, lines=_MAX_AUDIT_SCAN)))
        except AuditLogError as exc:
            return {
                "entries": [],
                "total": 0,
                "available": False,
                "detail": _safe_text(str(exc)),
            }
        matches: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            event_name = str(entry.get("event") or entry.get("action") or "")
            if cleaned_event and cleaned_event.casefold() not in event_name.casefold():
                continue
            if (
                cleaned_source
                and cleaned_source.casefold() != str(entry.get("source") or "").casefold()
            ):
                continue
            matches.append(bounded_entry(entry))
            if len(matches) >= parsed_limit:
                break
        return {
            "entries": matches,
            "total": len(matches),
            "available": True,
            "detail": None,
        }

    def logs(self, *, lines: Any = None, level: Any = None) -> dict[str, Any]:
        """Bounded tail of the structured runtime log (newest first)."""
        parsed_lines = _int_arg(lines, "lines", 1, _MAX_LOG_LINES, 100)
        cleaned_level = _optional_filter(level, "level")
        config = getattr(self._runtime, "config", None)
        logs_dir = getattr(getattr(config, "core", None), "logs_dir", None)
        path = Path(logs_dir) / "sage.log" if logs_dir else None
        if path is None or not path.is_file():
            return {
                "entries": [],
                "available": False,
                "detail": "log file not found",
            }
        try:
            entries = _read_log_tail(path)
        except OSError as exc:
            return {
                "entries": [],
                "available": False,
                "detail": _safe_text(str(exc)),
            }
        if cleaned_level:
            expected = cleaned_level.upper()
            entries = [
                entry
                for entry in entries
                if str(entry.get("level", "")).upper() == expected
            ]
        return {
            "entries": entries[:parsed_lines],
            "available": True,
            "detail": None,
        }

    def tools(self) -> dict[str, Any]:
        """Registered tool declarations plus recent redacted executions."""
        catalog: list[dict[str, Any]] = []
        available = False
        detail: str | None = None
        registry = None
        tools_service = getattr(self._runtime, "tools", None)
        if tools_service is not None:
            try:
                registry = tools_service.registry()
            except Exception as exc:
                detail = _safe_text(str(exc))
        if registry is not None:
            try:
                for tool_id in registry.list_ids():
                    try:
                        catalog.append(tool_view(registry.describe(tool_id)))
                    except Exception:  # one bad declaration never hides the rest
                        continue
                available = True
            except Exception as exc:
                detail = _safe_text(str(exc))
        return {
            "tools": catalog,
            "recent": self._recent_tool_events(),
            "available": available,
            "detail": detail,
        }

    def _recent_tool_events(self) -> list[dict[str, Any]]:
        path = _audit_path(self._runtime)
        if path is None:
            return []
        try:
            entries = reversed(tail_audit(path, lines=_MAX_AUDIT_SCAN))
        except AuditLogError:
            return []
        recent: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if not str(entry.get("event") or "").startswith("Tool"):
                continue
            recent.append(bounded_entry(entry))
            if len(recent) >= _MAX_TOOL_EXECUTIONS:
                break
        return recent

    def system(self) -> dict[str, Any]:
        """Read-only hardware, provider, and configuration summary."""
        now = time.monotonic()
        with self._system_lock:
            if self._system and now - self._system_at < _SYSTEM_CACHE_SECONDS:
                return dict(self._system)
        data = {
            "sage_version": _sage_version(),
            "platform": collect_platform(),
            "cpu": collect_cpu(),
            "memory": collect_memory(),
            "gpu": collect_gpu(),
            "storage": storage_summary(),
            "providers": self._provider_views(),
            "config": self._config_summary(),
        }
        with self._system_lock:
            self._system = data
            self._system_at = now
        return dict(data)

    # --- services (Phase 6) ---------------------------------------------

    def services(self) -> dict[str, Any]:
        """Read-only voice/vision/delegation/scheduler/telegram snapshot."""
        now = time.monotonic()
        with self._services_lock:
            if self._services and now - self._services_at < _SERVICES_CACHE_SECONDS:
                return dict(self._services)
        data = {
            "voice": self._voice_snapshot(),
            "vision": self._vision_snapshot(),
            "delegation": self._delegation_snapshot(),
            "scheduler": self._scheduler_snapshot(),
            "telegram": self._telegram_snapshot(),
        }
        with self._services_lock:
            self._services = data
            self._services_at = now
        return dict(data)

    def _config(self) -> Any:
        config = getattr(self._runtime, "config", None)
        if config is None:
            raise ControlUnavailableError("runtime configuration is not available")
        return config

    def _invalidate_services(self) -> None:
        with self._services_lock:
            self._services = {}
            self._services_at = 0.0

    def _voice_service(self) -> VoiceService:
        service = VoiceService()
        service.start(self._config())
        return service

    def _vision_service(self) -> VisionService:
        config = self._config()
        service = VisionService(
            capture=build_capture_manager(),
            grounding=build_grounding(base_url=config.ai.local.base_url),
        )
        service.start(config)
        return service

    def _voice_snapshot(self) -> dict[str, Any]:
        service: VoiceService | None = None
        try:
            service = self._voice_service()
            health = service.health()
            transcripts = [
                _transcript_view(record)
                for record in service.list_transcripts(limit=_MAX_TRANSCRIPTS)
            ]
            return {
                "health": bounded_entry(dict(health)),
                "transcripts": transcripts,
            }
        except Exception as exc:
            return {
                "health": _service_unavailable("voice", exc),
                "transcripts": [],
            }
        finally:
            if service is not None:
                _shutdown(service)

    def _vision_snapshot(self) -> dict[str, Any]:
        service: VisionService | None = None
        try:
            service = self._vision_service()
            health = service.health()
            captures = [
                _capture_view(record)
                for record in service.list(limit=_MAX_CAPTURES)
            ]
            return {
                "health": bounded_entry(dict(health)),
                "captures": captures,
            }
        except Exception as exc:
            return {
                "health": _service_unavailable("vision", exc),
                "captures": [],
            }
        finally:
            if service is not None:
                _shutdown(service)

    def _delegation_snapshot(self) -> dict[str, Any]:
        service = getattr(self._runtime, "delegation", None)
        if service is None:
            return {
                "health": _service_unavailable(
                    "delegation", RuntimeError("not initialized")
                ),
                "tasks": [],
            }
        try:
            health = bounded_entry(dict(service.health()))
        except Exception as exc:
            health = _service_unavailable("delegation", exc)
        tasks: list[dict[str, Any]] = []
        try:
            tasks = [
                bounded_entry(task)
                for task in service.list_tasks(limit=_MAX_SERVICE_TASKS)
            ]
        except Exception:
            tasks = []
        return {"health": health, "tasks": tasks}

    def _scheduler_snapshot(self) -> dict[str, Any]:
        service = getattr(self._runtime, "scheduler", None)
        if service is None:
            return {
                "health": _service_unavailable(
                    "scheduler", RuntimeError("not initialized")
                ),
                "schedules": [],
            }
        try:
            health = bounded_entry(dict(service.health()))
        except Exception as exc:
            health = _service_unavailable("scheduler", exc)
        schedules: list[dict[str, Any]] = []
        try:
            schedules = [
                bounded_entry(item)
                for item in service.list()[:_MAX_SERVICE_TASKS]
            ]
        except Exception:
            schedules = []
        return {"health": health, "schedules": schedules}

    def _telegram_snapshot(self) -> dict[str, Any]:
        service = getattr(self._runtime, "telegram", None)
        if service is None:
            return {
                "health": _service_unavailable(
                    "telegram", RuntimeError("not initialized")
                )
            }
        try:
            return {"health": bounded_entry(dict(service.health()))}
        except Exception as exc:
            return {"health": _service_unavailable("telegram", exc)}

    def voice_transcribe(self, text: Any) -> dict[str, Any]:
        """Explicit text transcription test; never captures the microphone."""
        cleaned = _text(text, "text", _MAX_SERVICE_TEXT)
        if not cleaned:
            raise ControlValidationError("text must not be empty")
        service: VoiceService | None = None
        self._invalidate_services()
        try:
            service = self._voice_service()
            transcript = service.listen(cleaned, session_id="dashboard")
        except VoiceValidationError as exc:
            raise ControlValidationError(str(exc)) from exc
        except VoiceUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(
                f"voice unavailable: {_safe_text(str(exc))}"
            ) from exc
        finally:
            if service is not None:
                _shutdown(service)
        view = _transcript_view(transcript)
        view["text"] = (redact_secrets(transcript.text) or "")[:_MAX_SERVICE_TEXT]
        self._invalidate_services()
        return view

    def voice_speak(self, text: Any) -> dict[str, Any]:
        """Explicit local TTS test; audio is stored, never played or returned."""
        cleaned = _text(text, "text", _MAX_SERVICE_TEXT)
        if not cleaned:
            raise ControlValidationError("text must not be empty")
        service: VoiceService | None = None
        self._invalidate_services()
        try:
            service = self._voice_service()
            result = service.speak(cleaned, session_id="dashboard")
        except VoiceValidationError as exc:
            raise ControlValidationError(str(exc)) from exc
        except VoiceUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(
                f"voice unavailable: {_safe_text(str(exc))}"
            ) from exc
        finally:
            if service is not None:
                _shutdown(service)
        self._invalidate_services()
        return _speech_view(result)

    def scheduler_tick(self) -> dict[str, Any]:
        """Run one bounded schedule pass; every tool still passes policy."""
        service = getattr(self._runtime, "scheduler", None)
        if service is None:
            raise ControlUnavailableError("scheduler is not initialized")
        try:
            result = service.tick()
        except SchedulerValidationError as exc:
            raise ControlValidationError(str(exc)) from exc
        except SchedulerUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(
                f"scheduler unavailable: {_safe_text(str(exc))}"
            ) from exc
        self._invalidate_services()
        return bounded_entry(dict(result))

    def cancel_delegation(self, task_id: Any) -> dict[str, Any]:
        identifier = _identifier(task_id, "task_id")
        service = getattr(self._runtime, "delegation", None)
        if service is None:
            raise ControlUnavailableError("delegation is not initialized")
        try:
            result = service.cancel(identifier)
        except DelegationValidationError as exc:
            raise ControlValidationError(str(exc)) from exc
        except DelegationUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(
                f"delegation unavailable: {_safe_text(str(exc))}"
            ) from exc
        self._invalidate_services()
        return bounded_entry(dict(result))

    def _provider_views(self) -> list[dict[str, Any]]:
        intelligence = getattr(self._runtime, "intelligence", None)
        registry = getattr(intelligence, "registry", None)
        if registry is None:
            return []
        try:
            snapshot = registry.snapshot()
        except Exception:
            return []
        views: list[dict[str, Any]] = []
        for provider_id, info in sorted(snapshot.items()):
            models: list[str] = []
            try:
                models = [
                    str(item) for item in registry.get(provider_id).capabilities().model_ids
                ][:20]
            except Exception:
                models = []
            detail = info.get("detail")
            views.append(
                {
                    "id": str(provider_id),
                    "class": str(info.get("class", "")),
                    "state": str(info.get("state", "")),
                    "detail": _safe_text(detail) if detail else None,
                    "capabilities": [
                        str(item) for item in (info.get("capabilities") or [])
                    ],
                    "models": models,
                }
            )
        return views

    def _config_summary(self) -> dict[str, Any]:
        """The operator-facing configuration surface, never secret values."""
        config = getattr(self._runtime, "config", None)
        if config is None:
            return {}
        core = getattr(config, "core", None)
        ai = getattr(config, "ai", None)
        memory = getattr(config, "memory", None)
        security = getattr(config, "security", None)
        tools = getattr(config, "tools", None)
        agent = getattr(config, "agent", None)
        voice = getattr(config, "voice", None)
        scheduler = getattr(config, "scheduler", None)
        skills = getattr(config, "skills", None)
        telegram = getattr(config, "telegram", None)
        mcp = getattr(config, "mcp", None)
        providers: list[dict[str, Any]] = []
        for name in ("local", "opencode", "nim"):
            provider = getattr(ai, name, None)
            if provider is None:
                continue
            providers.append(
                {
                    "name": name,
                    "type": str(getattr(provider, "type", "") or ""),
                    "enabled": bool(getattr(provider, "enabled", False)),
                    "base_url": str(getattr(provider, "base_url", "") or ""),
                    "model": str(getattr(provider, "model", "") or ""),
                }
            )
        chat_ids = getattr(telegram, "allowed_chat_ids", ()) or ()
        return {
            "core": {
                "name": str(getattr(core, "name", "") or ""),
                "timezone": str(getattr(core, "timezone", "") or ""),
                "data_dir": str(getattr(core, "data_dir", "") or ""),
                "logs_dir": str(getattr(core, "logs_dir", "") or ""),
            },
            "ai": {
                "default_provider": str(getattr(ai, "default_provider", "") or ""),
                "fallback_provider": str(getattr(ai, "fallback_provider", "") or ""),
                "providers": providers,
            },
            "memory": {
                "enabled": bool(getattr(memory, "enabled", False)),
                "database_path": str(getattr(memory, "database_path", "") or ""),
                "embeddings_enabled": bool(
                    getattr(memory, "embeddings_enabled", False)
                ),
                "embedding_model": str(getattr(memory, "embedding_model", "") or ""),
                "auto_save_conversations": bool(
                    getattr(memory, "auto_save_conversations", False)
                ),
            },
            "security": {
                "mode": str(getattr(security, "mode", "") or ""),
                "auto_approve_read": bool(
                    getattr(security, "allow_auto_approve_read", False)
                ),
                "audit_log": str(getattr(security, "audit_log", "") or ""),
            },
            "tools": {
                "working_directory": str(
                    getattr(tools, "working_directory", "") or ""
                ),
                "allowed_roots": [
                    str(item) for item in (getattr(tools, "allowed_roots", ()) or ())
                ],
                "denied_roots": [
                    str(item) for item in (getattr(tools, "denied_roots", ()) or ())
                ],
                "execution_timeout_seconds": getattr(
                    tools, "execution_timeout_seconds", None
                ),
                "max_output_bytes": getattr(tools, "max_output_bytes", None),
            },
            "agent": {
                "enabled": bool(getattr(agent, "enabled", False)),
                "max_steps": getattr(agent, "max_steps", None),
                "max_tool_calls": getattr(agent, "max_tool_calls", None),
                "max_wall_time_seconds": getattr(
                    agent, "max_wall_time_seconds", None
                ),
            },
            "voice": {
                "wake_word": {
                    "enabled": bool(
                        getattr(getattr(voice, "wake_word", None), "enabled", False)
                    ),
                    "model": str(
                        getattr(getattr(voice, "wake_word", None), "model", "") or ""
                    ),
                },
                "stt": {
                    "engine": str(
                        getattr(getattr(voice, "stt", None), "engine", "") or ""
                    ),
                    "model": str(
                        getattr(getattr(voice, "stt", None), "model", "") or ""
                    ),
                },
                "tts": {
                    "engine": str(
                        getattr(getattr(voice, "tts", None), "engine", "") or ""
                    ),
                    "voice": str(
                        getattr(getattr(voice, "tts", None), "voice", "") or ""
                    ),
                },
            },
            "scheduler": {
                "enabled": bool(getattr(scheduler, "enabled", False)),
            },
            "skills": {
                "enabled": bool(getattr(skills, "enabled", False)),
                "max_steps": getattr(skills, "max_steps", None),
                "max_skills": getattr(skills, "max_skills", None),
            },
            "telegram": {
                "enabled": bool(getattr(telegram, "enabled", False)),
                "allowed_chat_count": len(chat_ids),
            },
            "mcp": {
                "enabled": bool(getattr(mcp, "enabled", False)),
                "allowed_tools": [
                    str(item) for item in (getattr(mcp, "allowed_tools", ()) or ())
                ],
            },
        }

    # --- agent history -------------------------------------------------

    def list_agent_runs(self) -> list[dict[str, Any]]:
        history = getattr(self._runtime.agent, "history", None)
        if history is None:
            return []
        try:
            entries = history(limit=_MAX_RUNS)
        except Exception as exc:
            log.warning(
                "control-plane agent history failed: %s",
                exc,
                extra={"component": "control"},
            )
            return []
        return [
            agent_run_summary(entry)
            for entry in entries[:_MAX_RUNS]
            if isinstance(entry, dict)
        ]

    def get_agent_run(self, task_id: Any) -> dict[str, Any]:
        identifier = _identifier(task_id, "task_id")
        getter = getattr(self._runtime.agent, "history_get", None)
        if getter is None:
            raise ControlNotFoundError(f"agent run not found: {identifier}")
        try:
            entry = getter(identifier)
        except Exception as exc:
            raise ControlUnavailableError(f"agent history unavailable: {exc}") from exc
        if not entry:
            raise ControlNotFoundError(f"agent run not found: {identifier}")
        return agent_run_detail(entry)

    # --- plan/task read paths ------------------------------------------

    def list_plans(self) -> list[dict[str, Any]]:
        try:
            plans = self._runtime.planning.list()
        except PlanningUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(f"planning unavailable: {exc}") from exc
        return [
            plan_summary(plan)
            for plan in plans[:_MAX_PLANS]
            if isinstance(plan, dict)
        ]

    def get_plan(self, plan_id: Any) -> dict[str, Any]:
        identifier = _identifier(plan_id, "plan_id")
        return plan_detail(self._get_plan_dict(identifier))

    def approve_plan(self, plan_id: Any) -> dict[str, Any]:
        """Run the human gate for a DRAFT plan; verification happens inside."""
        identifier = _identifier(plan_id, "plan_id")
        self._get_plan_dict(identifier)
        try:
            plan = self._runtime.planning.approve(identifier)
        except PlanningValidationError as exc:
            raise ControlValidationError(str(exc)) from exc
        except PlanningUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(f"planning unavailable: {exc}") from exc
        return plan_detail(plan)

    def list_tasks(self) -> list[dict[str, Any]]:
        try:
            tasks = self._runtime.task.list(limit=_MAX_TASKS)
        except TaskUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(f"task subsystem unavailable: {exc}") from exc
        return [
            task_summary(task)
            for task in tasks[:_MAX_TASKS]
            if isinstance(task, dict)
        ]

    def get_task(self, task_id: Any) -> dict[str, Any]:
        identifier = _identifier(task_id, "task_id")
        task = self._get_task_dict(identifier)
        plan = self._plan_for_task(task)
        return task_detail(task, plan)

    def cancel_task(self, task_id: Any) -> dict[str, Any]:
        identifier = _identifier(task_id, "task_id")
        self._get_task_dict(identifier)
        try:
            return self._runtime.task.cancel(identifier)
        except TaskValidationError as exc:
            raise ControlValidationError(str(exc)) from exc
        except TaskUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc

    # --- workspace -----------------------------------------------------

    def list_workspaces(self) -> list[dict[str, Any]]:
        try:
            items = self._runtime.workspace.list()
        except WorkspaceUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(f"workspace unavailable: {exc}") from exc
        # A rescan stores a new row per run; keep only the newest entry per
        # root so the browser list stays about workspaces, not scan history.
        views: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in items[: _MAX_WORKSPACES * 4]:
            if not isinstance(item, dict):
                continue
            view = workspace_summary(item)
            key = view.get("root") or view["id"]
            if key in seen:
                continue
            seen.add(key)
            views.append(view)
            if len(views) >= _MAX_WORKSPACES:
                break
        return views

    def scan_workspace(self, root: Any) -> dict[str, Any]:
        """Run one bounded scan for an explicit path (already-root-checked)."""
        path = _text(root, "root", _MAX_PATH)
        if not path:
            raise ControlValidationError("root must not be empty")
        try:
            info = self._runtime.workspace.scan(path)
        except WorkspaceValidationError as exc:
            raise ControlValidationError(str(exc)) from exc
        except WorkspaceUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(f"workspace unavailable: {exc}") from exc
        return workspace_summary(info)

    # --- plan creation -------------------------------------------------

    def create_plan(
        self,
        goal: Any,
        *,
        workspace_id: Any = None,
        workspace_root: Any = None,
    ) -> dict[str, Any]:
        """Create a deterministic draft plan (no AI call, no execution)."""
        cleaned_goal = _text(goal, "goal", _MAX_GOAL)
        if not cleaned_goal:
            raise ControlValidationError("goal must not be empty")
        workspace: dict[str, Any] | None = None
        if workspace_id is not None:
            identifier = _identifier(workspace_id, "workspace_id")
            workspace = self._get_workspace(identifier)
        elif workspace_root is not None:
            root = _text(workspace_root, "workspace_root", _MAX_PATH)
            if root:
                workspace = self._get_workspace_by_root(root)
        try:
            plan = self._runtime.planning.create_plan(cleaned_goal, workspace=workspace)
        except PlanningValidationError as exc:
            raise ControlValidationError(str(exc)) from exc
        except PlanningUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(f"planning unavailable: {exc}") from exc
        return plan_detail(plan)

    # --- internals -----------------------------------------------------

    def _start(
        self,
        kind: str,
        *,
        target: Any,
        args: tuple[Any, ...],
        plan_id: str | None = None,
        task_id: str | None = None,
        broker: ApprovalBroker | None = None,
    ) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise ControlBusyError("an execution is already active")
            self._kind = kind
            self._plan_id = plan_id
            self._task_id = task_id
            self._broker = broker
            self._started_at = time.time()
            self._finished_at = None
            self._last_result = None
            self._timeline_seq = 0
            self._timeline_task_id = None
            with self._timeline_lock:
                self._timeline.clear()
            self._last_error = None
            thread = threading.Thread(
                target=target,
                args=args,
                name=f"greatsage-control-{kind}",
                daemon=True,
            )
            self._thread = thread
            thread.start()

    def _agent_worker(
        self,
        prompt: str,
        session_id: str | None,
        provider: str | None,
        model: str | None,
        max_steps: int | None,
        broker: ApprovalBroker,
    ) -> None:
        try:
            result = self._runtime.agent.run(
                prompt=prompt,
                session_id=session_id,
                provider=provider,
                model=model,
                max_steps=max_steps,
                approval=broker,
                source="control",
            )
            data = result.to_dict()
            text = data.get("final_text")
            if isinstance(text, str) and len(text) > _MAX_FINAL_TEXT:
                data["final_text"] = text[:_MAX_FINAL_TEXT] + "... [truncated]"
            error = data.get("error")
            with self._lock:
                self._last_result = data
                self._last_error = _safe_text(error) if error else None
        except Exception as exc:
            log.warning(
                "control-plane agent run failed: %s",
                exc,
                extra={"component": "control"},
            )
            with self._lock:
                self._last_error = _safe_text(str(exc)) or type(exc).__name__
        finally:
            with self._lock:
                self._finished_at = time.time()

    def _task_worker(self, plan_id: str, task_id: str) -> None:
        try:
            report = self._runtime.task.run(plan_id, task_id=task_id, approved=True)
            data = task_report(report.to_dict())
            with self._lock:
                self._last_result = data
                self._last_error = None
        except Exception as exc:
            log.warning(
                "control-plane task run failed: %s",
                exc,
                extra={"component": "control"},
            )
            with self._lock:
                self._last_error = _safe_text(str(exc)) or type(exc).__name__
        finally:
            with self._lock:
                self._finished_at = time.time()

    def _resume_worker(self, task_id: str) -> None:
        try:
            report = self._runtime.task.resume(task_id, approved=True)
            data = task_report(report.to_dict())
            with self._lock:
                self._last_result = data
                self._last_error = None
        except Exception as exc:
            log.warning(
                "control-plane task resume failed: %s",
                exc,
                extra={"component": "control"},
            )
            with self._lock:
                self._last_error = _safe_text(str(exc)) or type(exc).__name__
        finally:
            with self._lock:
                self._finished_at = time.time()

    def _get_plan_dict(self, plan_id: str) -> dict[str, Any]:
        try:
            plan = self._runtime.planning.get(plan_id)
        except PlanningValidationError as exc:
            raise ControlValidationError(str(exc)) from exc
        except PlanningUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(f"planning unavailable: {exc}") from exc
        if plan is None:
            raise ControlNotFoundError(f"plan not found: {plan_id}")
        return plan

    def _plan_for_task(self, task: dict[str, Any]) -> dict[str, Any] | None:
        """Best-effort plan lookup for the merged task timeline."""
        plan_id = str(task.get("plan_id") or "")
        if not plan_id:
            return None
        try:
            plan = self._runtime.planning.get(plan_id)
        except Exception:
            return None
        return plan if isinstance(plan, dict) else None

    def _get_workspace(self, workspace_id: str) -> dict[str, Any]:
        try:
            info = self._runtime.workspace.info(workspace_id=workspace_id)
        except WorkspaceUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(f"workspace unavailable: {exc}") from exc
        if not info:
            raise ControlNotFoundError(f"workspace not found: {workspace_id}")
        return info

    def _get_workspace_by_root(self, root: str) -> dict[str, Any]:
        try:
            info = self._runtime.workspace.info(root=root)
        except WorkspaceValidationError as exc:
            raise ControlValidationError(str(exc)) from exc
        except WorkspaceUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(f"workspace unavailable: {exc}") from exc
        if not info:
            raise ControlValidationError(
                f"workspace not scanned yet: {root}; scan it before creating a plan"
            )
        return info

    def _get_task_dict(self, task_id: str) -> dict[str, Any]:
        try:
            task = self._runtime.task.get(task_id)
        except TaskValidationError as exc:
            message = str(exc)
            if "unknown task" in message.lower() or "not found" in message.lower():
                raise ControlNotFoundError(f"task not found: {task_id}") from exc
            raise ControlValidationError(message) from exc
        except TaskUnavailableError as exc:
            raise ControlUnavailableError(str(exc)) from exc
        except Exception as exc:
            raise ControlUnavailableError(f"task subsystem unavailable: {exc}") from exc
        if not task:
            raise ControlNotFoundError(f"task not found: {task_id}")
        return task

    def _require_task_available(self) -> None:
        health = self._safe_health(lambda: self._runtime.task.health())
        if not health.get("available"):
            detail = str(health.get("detail") or "task subsystem unavailable")
            raise ControlUnavailableError(detail)

    def _safe_health(self, provider: Any) -> dict[str, Any]:
        try:
            return dict(provider())
        except Exception as exc:
            return {
                "available": False,
                "status": "unavailable",
                "detail": _safe_text(str(exc)),
            }

    def _health_snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._health_lock:
            if self._health and now - self._health_at < _HEALTH_CACHE_SECONDS:
                return dict(self._health)
        try:
            data = HudService().status(self._runtime)
        except Exception as exc:  # health is a report, never a crash
            data = {
                "overall": "UNKNOWN",
                "components": [],
                "health_available": False,
                "health_error": _safe_text(str(exc)),
            }
        with self._health_lock:
            self._health = data
            self._health_at = now
        return dict(data)

    def _hud_snapshot(self) -> dict[str, Any]:
        """Bounded read-only overview data; cache it to keep polling cheap."""
        now = time.monotonic()
        with self._overview_lock:
            if self._overview and now - self._overview_at < _OVERVIEW_CACHE_SECONDS:
                return dict(self._overview)
        try:
            snapshot = HudService().snapshot(
                self._runtime,
                sections=("memory", "workspace", "delegation"),
                limit=_OVERVIEW_LIMIT,
            )
            data = {
                "overall": snapshot.overall,
                "sections": {
                    name: section.to_dict() for name, section in snapshot.sections.items()
                },
            }
        except Exception as exc:  # overview is a report, never a crash
            data = {
                "overall": "UNKNOWN",
                "sections": {},
                "error": _safe_text(str(exc)),
            }
        with self._overview_lock:
            self._overview = data
            self._overview_at = now
        return dict(data)


def _approval_wait(runtime: Runtime) -> float:
    try:
        configured = float(runtime.config.agent.max_wall_time_seconds)
    except Exception:
        configured = 300.0
    return max(1.0, min(300.0, configured))


def _text(value: Any, name: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ControlValidationError(f"{name} must be a string")
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise ControlValidationError(f"{name} must be at most {limit} characters")
    return cleaned


def _identifier(value: Any, name: str) -> str:
    cleaned = _text(value, name, _MAX_IDENTIFIER)
    if not cleaned:
        raise ControlValidationError(f"{name} must not be empty")
    return cleaned


def _optional_text(value: Any, name: str) -> str | None:
    if value is None:
        return None
    cleaned = _text(value, name, _MAX_IDENTIFIER)
    return cleaned or None


def _safe_text(value: Any) -> str:
    text = redact_secrets(str(value)) or ""
    if len(text) > _MAX_ERROR_TEXT:
        return text[:_MAX_ERROR_TEXT] + "... [truncated]"
    return text


def _nonneg_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _audit_path(runtime: Runtime) -> Path | None:
    config = getattr(runtime, "config", None)
    audit_log = getattr(getattr(config, "security", None), "audit_log", None)
    if not audit_log:
        return None
    return Path(audit_log)


def _sage_version() -> str:
    from greatsage import __version__

    return __version__


def _optional_query(value: Any, name: str) -> str | None:
    if value in (None, ""):
        return None
    cleaned = _text(value, name, 200).strip()
    return cleaned or None


def _optional_filter(value: Any, name: str) -> str | None:
    if value in (None, ""):
        return None
    cleaned = _text(value, name, 80).strip()
    return cleaned or None


def _read_log_tail(path: Path) -> list[dict[str, Any]]:
    """Newest-first bounded tail of the JSON log, parsed defensively."""
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        start = max(0, size - _MAX_LOG_BYTES)
        handle.seek(start)
        data = handle.read()
    lines = data.decode("utf-8", errors="replace").splitlines()
    if start > 0 and lines:
        lines = lines[1:]
    entries: list[dict[str, Any]] = []
    for line in lines[-_MAX_LOG_SCAN_LINES:]:
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            entries.append({"raw": _safe_text(line)})
            continue
        if isinstance(parsed, dict):
            entries.append(bounded_entry(parsed))
        else:
            entries.append({"raw": _safe_text(line)})
    entries.reverse()
    return entries


def _memory_error(exc: Exception) -> Exception:
    """Map memory exceptions onto control-plane status classes."""
    if isinstance(exc, MemoryNotFoundError):
        return ControlNotFoundError(str(exc))
    if isinstance(exc, MemoryValidationError):
        return ControlValidationError(str(exc))
    if isinstance(exc, MemoryUnavailableError):
        return ControlUnavailableError(str(exc))
    return ControlUnavailableError(f"memory unavailable: {exc}")


def _service_unavailable(name: str, exc: Exception) -> dict[str, Any]:
    return {
        "available": False,
        "status": "unavailable",
        "detail": _safe_text(f"{name} unavailable: {exc}"),
    }


def _shutdown(service: Any) -> None:
    try:
        service.shutdown()
    except Exception:  # a failed shutdown must not fail the request
        log.debug("control-plane service shutdown failed", exc_info=True)


def _enum_value(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def _created_at(record: Any) -> str | None:
    created = getattr(record, "created_at", None)
    if created is None or not hasattr(created, "isoformat"):
        return None
    return str(created.isoformat())


def _transcript_view(record: Any) -> dict[str, Any]:
    """Metadata only; transcript text is never returned by listings."""
    return {
        "id": str(getattr(record, "id", "")),
        "backend": _enum_value(getattr(record, "backend", "")),
        "text_chars": getattr(record, "text_chars", None),
        "duration_ms": getattr(record, "duration_ms", None),
        "created_at": _created_at(record),
    }


def _speech_view(record: Any) -> dict[str, Any]:
    return {
        "id": str(getattr(record, "id", "")),
        "backend": _enum_value(getattr(record, "backend", "")),
        "text_chars": getattr(record, "text_chars", None),
        "size_bytes": getattr(record, "size_bytes", None),
        "format": str(getattr(record, "format", "") or ""),
        "duration_ms": getattr(record, "duration_ms", None),
        "created_at": _created_at(record),
    }


def _capture_view(record: Any) -> dict[str, Any]:
    return {
        "id": str(getattr(record, "id", "")),
        "backend": _enum_value(getattr(record, "backend", "")),
        "width": getattr(record, "width", None),
        "height": getattr(record, "height", None),
        "size_bytes": getattr(record, "size_bytes", None),
        "created_at": _created_at(record),
    }


def _memory_type_arg(value: Any) -> MemoryType | None:
    if value is None or value == "" or value == "all":
        return None
    if not isinstance(value, str):
        raise ControlValidationError("memory_type must be a string")
    try:
        return MemoryType(value.strip().lower())
    except ValueError as exc:
        allowed = ", ".join(item.value for item in MemoryType)
        raise ControlValidationError(
            f"memory_type must be one of: {allowed}"
        ) from exc


def _confidence_arg(value: Any, name: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ControlValidationError(f"{name} must be a number between 0.0 and 1.0")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ControlValidationError(
            f"{name} must be a number between 0.0 and 1.0"
        ) from exc
    if not 0.0 <= parsed <= 1.0:
        raise ControlValidationError(f"{name} must be between 0.0 and 1.0")
    return parsed


def _bool_arg(value: Any, name: str, *, default: bool) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    raise ControlValidationError(f"{name} must be a boolean")


def _int_arg(
    value: Any, name: str, minimum: int, maximum: int, default: int
) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ControlValidationError(f"{name} must be an integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ControlValidationError(f"{name} must be an integer") from exc
    if not minimum <= parsed <= maximum:
        raise ControlValidationError(
            f"{name} must be between {minimum} and {maximum}"
        )
    return parsed


def _future_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ControlValidationError("expires_at must be an ISO-8601 string")
    text = value.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ControlValidationError(
            "expires_at must be ISO-8601 "
            "(e.g. 2027-01-01T00:00:00+00:00)"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ControlValidationError("expires_at must include a timezone offset")
    parsed = parsed.astimezone(UTC)
    if parsed <= datetime.now(UTC):
        raise ControlValidationError("expires_at must be in the future")
    return parsed
