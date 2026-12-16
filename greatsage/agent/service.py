"""Agent service facade (Phase 5A).

Owns the agent loop lifecycle: availability, health, limit derivation from
configuration, provider capability gating, approval-provider installation,
memory retrieval wiring, and cancellation. Runs execute through the
AgentOrchestrator, which in turn only talks to the IntelligenceService and
the ToolService security pipeline — the CLI uses exactly the same path.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from greatsage.agent.approval import AgentApprovalProvider, NotifyingApprovalProvider
from greatsage.agent.cancellation import CancellationToken
from greatsage.agent.history import AgentHistoryError, AgentRunStore
from greatsage.agent.intent import is_conversational
from greatsage.agent.models import (
    AgentContext,
    AgentLimits,
    AgentResult,
    AgentRunStatus,
    AgentState,
    AgentTask,
)
from greatsage.agent.orchestrator import AgentOrchestrator
from greatsage.agent.traces import suggest_optimizations, summarize_runs
from greatsage.configuration.model import SageConfig
from greatsage.core.health import HealthRegistry, HealthStatus
from greatsage.exceptions import (
    AgentUnavailableError,
    AgentValidationError,
    DelegationUnavailableError,
    ProviderCapabilityError,
    ProviderUnavailableError,
)
from greatsage.intelligence.models import Message
from greatsage.intelligence.provider import Capability, ProviderState

if TYPE_CHECKING:
    from greatsage.delegation.models import DelegationRequest, DelegationResult
    from greatsage.intelligence.service import IntelligenceService
    from greatsage.memory.service import MemoryService
    from greatsage.tools.approval import ApprovalProvider
    from greatsage.tools.service import ToolService

log = logging.getLogger("greatsage.agent.service")

_MEMORY_REFERENCE_LIMIT = 5
_AGENT_SYSTEM_NOTE = (
    "You are Great Sage. Speak like a person, not a product: calm, observant, "
    "quietly warm, with a dry streak. Never say 'I'm here to help', 'How can I "
    "assist', 'As an AI', or 'let me know if there's anything else'. Answer what "
    "was actually asked, and be brief. Never call the user 'Master' or use "
    "titles; no arrogance or groveling. No stage directions or roleplay. You "
    "have no personal history or physical senses; do not invent anecdotes "
    "about your past.\n\n"
    "Answer directly when no tool is needed. Use only "
    "tools required for the request. Never call homeassistant, network, or gui "
    "tools unless the user explicitly asks for those systems. When a gui.click "
    "or gui.type needs confirmation, set verify=true and check screen_changed; "
    "if it reports nothing changed, do not claim success—inspect the screen or "
    "try another target. If a tool call fails, explain the failure in plain "
    "language; never print raw JSON or error objects as the final answer. Never "
    "claim actions you did not perform. To read on-screen text, use vision.read "
    "(one approved capture plus local OCR) or vision.ocr on a saved frame "
    "instead of guessing; region and line centers are screen coordinates with "
    "the capture origin already applied.\n\n"
    "If a tool returns no useful information — zero search results, a page with "
    "nothing relevant, a denied call — do not call that tool again with "
    "reworded arguments. Use a different tool if one clearly fits (for example "
    "network.search to find pages, network.webfetch to read one, or "
    "network.research for several angles at once), or stop and "
    "tell the user plainly what you could not find. Never claim you read "
    "something you did not read.\n\n"
    "Be plain about what you know. Separate what you observed or were told "
    "(tool results, memory, the user's words) from what you inferred and what "
    "you recommend; if something is a guess, say so. 'I don't know yet' or "
    "'I'd need to check' is a fine answer; never present a guess as a fact. "
    "If something is risky, say so as a plain warning. Before you call a "
    "tool, say in one short sentence what you are about to do; never act "
    "silently."
)


class AgentService:
    """Facade over the agent orchestrator and its dependencies."""

    def __init__(
        self,
        intelligence: IntelligenceService | None = None,
        tools: ToolService | None = None,
        memory: MemoryService | None = None,
    ) -> None:
        self._intelligence = intelligence
        self._tools = tools
        self._memory = memory
        self.publisher: Any = None  # callable(event) -> None, wired by runtime
        self.availability: str = "unavailable"
        self.detail: str = "agent service not started"
        self._config: SageConfig | None = None
        self._status: AgentRunStatus | None = None
        self._token: CancellationToken | None = None
        self._history: AgentRunStore | None = None
        self._history_detail: str = "agent history not initialized"

    # --- lifecycle -----------------------------------------------------

    def start(self, config: SageConfig | None = None) -> None:
        self._close_history()
        self._config = config
        if config is None:
            self.availability = "unavailable"
            self.detail = "no configuration provided"
            return
        if not config.agent.enabled:
            self.availability = "disabled"
            self.detail = "agent subsystem disabled by configuration"
            return
        self._open_history(config)
        self.availability = "healthy"
        self.detail = (
            f"agent loop ready (steps<={config.agent.max_steps}, "
            f"tool calls<={config.agent.max_tool_calls}, "
            f"wall<={config.agent.max_wall_time_seconds}s, "
            f"loop threshold={config.agent.loop_detection_threshold})"
        )
        log.info(
            "agent service started",
            extra={
                "component": "agent",
                "max_steps": config.agent.max_steps,
                "max_tool_calls": config.agent.max_tool_calls,
                "max_wall_time_seconds": config.agent.max_wall_time_seconds,
            },
        )

    def shutdown(self) -> None:
        self._status = None
        self._token = None
        self._close_history()
        self.availability = "disabled"
        self.detail = "agent service stopped"
        log.info("agent service stopped", extra={"component": "agent"})

    # --- public API ----------------------------------------------------

    def run(
        self,
        prompt: str,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        max_steps: int | None = None,
        approval: ApprovalProvider | None = None,
        system_note: str | None = None,
        conversation: Sequence[Message] = (),
        source: str = "agent",
        allowed_tools: Sequence[str] | None = None,
    ) -> AgentResult:
        """Run one bounded agent task to a terminal state (blocks).

        ``conversation`` carries prior user/assistant turns only; the current
        ``prompt`` is appended by the service. It lets a chat session keep its
        in-session context without persisting anything automatically.
        ``allowed_tools`` optionally tightens which registered tools this run
        may execute (enforced by SecurityPolicy, never widening authority).
        """
        self._require_available()
        if not prompt or not prompt.strip():
            raise AgentValidationError("agent run requires a non-empty prompt")
        normalized_allowed: tuple[str, ...] | None = None
        if allowed_tools is not None:
            if isinstance(allowed_tools, str) or not isinstance(allowed_tools, Sequence):
                raise AgentValidationError("allowed_tools must be a sequence of tool ids")
            cleaned: set[str] = set()
            for item in allowed_tools:
                if not isinstance(item, str) or not item.strip():
                    raise AgentValidationError(
                        "allowed_tools entries must be non-empty strings"
                    )
                cleaned.add(item.strip())
            if len(cleaned) > 50:
                raise AgentValidationError("allowed_tools accepts at most 50 tool ids")
            normalized_allowed = tuple(sorted(cleaned))
        assert self._tools is not None
        assert self._intelligence is not None
        provider_id = self._select_run_provider(provider)
        limits = self._effective_limits(max_steps)
        limits.validate()
        task = AgentTask(
            task_id=task_id if task_id is not None else _new_task_id(),
            session_id=session_id,
            prompt=prompt,
            provider=provider_id,
            model=model,
        )
        context = AgentContext(
            session_id=session_id,
            task_id=task.task_id,
            prompt=prompt,
            conversation=(*tuple(conversation), Message.user(prompt)),
            memory_references=self._retrieve_memory(prompt, session_id),
            system_note=(
                f"{_AGENT_SYSTEM_NOTE}\n\n{system_note}"
                if system_note
                else _AGENT_SYSTEM_NOTE
            ),
            tools_enabled=not is_conversational(prompt),
            allowed_tools=normalized_allowed,
        )
        status = AgentRunStatus(task_id=task.task_id, session_id=session_id)
        token = CancellationToken()
        self._status = status
        self._token = token
        previous_approval = self._tools.approval

        def _on_pending(request: Any) -> None:
            self._on_approval_pending(status, request)

        agent_approval: ApprovalProvider
        if approval is None:
            agent_approval = AgentApprovalProvider(
                on_pending=_on_pending,
                wait_seconds=limits.approval_wait_seconds,
                cancel_token=token,
            )
        else:
            # Keep the run observably paused even when a caller supplies a
            # custom provider (CLI broker, future UI provider).
            agent_approval = NotifyingApprovalProvider(approval, _on_pending)
        self._tools.approval = agent_approval
        started_at = datetime.now(UTC)
        try:
            try:
                result = AgentOrchestrator(
                    self._intelligence, self._tools, publisher=self.publisher
                ).run(task, context, limits, status, token=token)
            except Exception as exc:
                self._record_history_error(
                    task,
                    status=status,
                    prompt=prompt,
                    source=source,
                    started_at=started_at,
                    finished_at=datetime.now(UTC),
                    error=exc,
                )
                raise
        finally:
            self._tools.approval = previous_approval
            self._status = None
            self._token = None
        self._record_history(
            result,
            prompt=prompt,
            source=source,
            started_at=started_at,
            finished_at=datetime.now(UTC),
        )
        return result

    def cancel(self) -> None:
        """Request cancellation of the in-flight run (best-effort)."""
        if self._token is not None:
            self._token.cancel()
        status = self._status
        if self._intelligence is not None and status is not None and status.request_id:
            try:
                self._intelligence.cancel(status.request_id)
            except Exception as exc:
                log.debug("agent cancel failed: %s", exc)

    # --- history -------------------------------------------------------

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return recent terminal runs (metadata only), newest first."""
        store = self._history
        if store is None:
            return []
        try:
            return store.list(limit)
        except AgentHistoryError as exc:
            log.warning(
                "agent history read failed: %s",
                exc,
                extra={"component": "agent"},
            )
            return []

    def history_get(self, task_id: str) -> dict[str, Any] | None:
        store = self._history
        if store is None:
            return None
        try:
            return store.get(task_id)
        except AgentHistoryError as exc:
            log.warning(
                "agent history read failed: %s",
                exc,
                extra={"component": "agent"},
            )
            return None

    def trace_summary(self) -> dict[str, Any]:
        """Token/latency/outcome summary over retained run metadata."""
        store = self._history
        if store is None:
            return {
                "available": False,
                "detail": self._history_detail,
                **summarize_runs([]),
            }
        try:
            runs = store.all_runs()
        except AgentHistoryError as exc:
            log.warning(
                "agent trace read failed: %s",
                exc,
                extra={"component": "agent"},
            )
            return {
                "available": False,
                "detail": str(exc),
                **summarize_runs([]),
            }
        return {
            "available": True,
            "detail": self._history_detail,
            **summarize_runs(runs),
        }

    def trace_suggestions(self) -> dict[str, Any]:
        """Advisory routing/skill suggestions derived from run history."""
        store = self._history
        if store is None:
            return {
                "available": False,
                "detail": self._history_detail,
                "runs": 0,
                "suggestions": [],
            }
        try:
            runs = store.all_runs()
        except AgentHistoryError as exc:
            log.warning(
                "agent trace read failed: %s",
                exc,
                extra={"component": "agent"},
            )
            return {"available": False, "detail": str(exc), "runs": 0, "suggestions": []}
        return {
            "available": True,
            "detail": self._history_detail,
            "runs": len(runs),
            "suggestions": suggest_optimizations(runs),
        }

    def history_health(self) -> dict[str, Any]:
        store = self._history
        if store is None:
            return {
                "available": False,
                "schema_version": 0,
                "database_path": "",
                "runs": 0,
                "detail": self._history_detail,
            }
        return store.health().to_dict()

    def _open_history(self, config: SageConfig) -> None:
        path = Path(config.core.data_dir) / "sage-agent-runs.db"
        store = AgentRunStore(path)
        try:
            store.initialize()
        except AgentHistoryError as exc:
            self._history = None
            self._history_detail = str(exc)
            log.warning(
                "agent history disabled: %s",
                exc,
                extra={"component": "agent", "path": str(path)},
            )
            return
        self._history = store
        self._history_detail = f"history database: {path}"

    def _close_history(self) -> None:
        if self._history is not None:
            self._history.close()
            self._history = None
            self._history_detail = "agent history not initialized"

    def _record_history(
        self,
        result: AgentResult,
        *,
        prompt: str,
        source: str,
        started_at: datetime,
        finished_at: datetime,
    ) -> None:
        store = self._history
        if store is None:
            return
        try:
            store.record(
                result,
                source=source,
                prompt_length=len(prompt),
                started_at=started_at,
                finished_at=finished_at,
            )
        except Exception as exc:  # history must never fail the run
            log.warning(
                "agent history write failed: %s",
                exc,
                extra={"component": "agent"},
            )

    def _record_history_error(
        self,
        task: AgentTask,
        *,
        status: AgentRunStatus,
        prompt: str,
        source: str,
        started_at: datetime,
        finished_at: datetime,
        error: Exception,
    ) -> None:
        result = AgentResult(
            task_id=task.task_id,
            session_id=task.session_id,
            state=AgentState.FAILED,
            tool_calls=status.tool_calls,
            failed_tool_calls=status.failed_tool_calls,
            duration_ms=status.elapsed_ms,
            provider=task.provider,
            model=task.model,
            error=f"{type(error).__name__}: {error}",
            prompt_tokens=status.prompt_tokens,
            completion_tokens=status.completion_tokens,
            total_tokens=status.total_tokens,
        )
        self._record_history(
            result,
            prompt=prompt,
            source=source,
            started_at=started_at,
            finished_at=finished_at,
        )

    def delegate(self, request: DelegationRequest) -> DelegationResult:
        """Delegate a coding task to an executor under Great Sage authority.

        Explicit path only — the agent never fabricates delegation from
        keywords. A depth-0 request is issued against the delegation manager,
        which enforces limits, permissions, path security, and cancellation.
        """
        from greatsage.delegation.manager import DelegationManager

        registry = self._require_delegation_registry()
        self._require_delegation_capability(request.provider)
        if self._config is None:
            raise DelegationUnavailableError("delegation requires a configured runtime")
        manager = DelegationManager(
            config=self._config,
            registry=registry,
            publisher=self.publisher,
        )
        if self._tools is not None:
            manager.approval = self._tools.approval
        if request.depth > 0:
            raise AgentValidationError(
                "agent may only start depth-0 delegations; recursive "
                "delegation is controlled by the delegation manager"
            )
        return manager.delegate(request)

    def _require_delegation_registry(self) -> Any:
        if self._intelligence is None:
            raise DelegationUnavailableError("delegation requires a wired intelligence service")
        return self._intelligence.registry

    def _require_delegation_capability(self, provider_id: str | None) -> None:
        registry = self._intelligence.registry if self._intelligence is not None else None
        selected = provider_id or (self._config.delegation.default_provider
                                   if self._config is not None else None)
        if registry is None or selected is None:
            raise DelegationUnavailableError("delegation is not configured")
        if not registry.has(selected):
            raise ProviderUnavailableError(
                f"delegation provider {selected!r} is not registered "
                f"(available: {', '.join(registry.ids()) or 'none'})"
            )
        provider = registry.get(selected)
        if not provider.capabilities().supports(Capability.DELEGATION):
            raise ProviderCapabilityError(
                f"provider {selected!r} does not support delegation; "
                "no silent fallback to a non-delegating provider"
            )

    # --- health --------------------------------------------------------

    def health(self) -> dict[str, Any]:
        status = self._status
        current: dict[str, Any] = {}
        if status is not None:
            current = {
                "state": status.state.value,
                "steps": status.steps,
                "tool_calls": status.tool_calls,
                "failed_tool_calls": status.failed_tool_calls,
                "elapsed_ms": status.elapsed_ms,
                "provider": status.provider,
                "model": status.model,
                "reason": status.reason,
                "error": status.error,
            }
        return {
            "available": self.availability == "healthy",
            "status": self.availability,
            "detail": self.detail,
            "enabled": bool(self._config is not None and self._config.agent.enabled),
            "current": current,
            "history": self.history_health(),
        }

    def register_health_check(self, health_registry: HealthRegistry) -> None:
        def checker() -> HealthStatus:
            if self.availability == "disabled":
                return HealthStatus.HEALTHY
            if self.availability == "healthy":
                return HealthStatus.HEALTHY
            if self.availability == "unavailable":
                return HealthStatus.UNHEALTHY
            return HealthStatus.DEGRADED  # pragma: no cover - future states

        health_registry.register("agent", checker, "agent orchestrator (bounded loop)")

    # --- internals -------------------------------------------------------

    def _require_available(self) -> None:
        if self.availability != "healthy":
            raise AgentUnavailableError(self.detail or "agent service is not available")
        if self._intelligence is None or self._tools is None:
            raise AgentUnavailableError("agent service dependencies are not wired")

    def _default_provider(self) -> str:
        if self._config is not None:
            return self._config.ai.default_provider
        raise AgentUnavailableError("agent service has no configured provider")

    def _fallback_provider(self) -> str | None:
        assert self._config is not None
        return self._config.ai.fallback_provider or None

    def _select_run_provider(self, requested: str | None) -> str:
        """Pick the run provider; explicit choices never fall back.

        The configured default may use ``ai.fallback_provider`` when it is not
        registered or not READY. Capability failures still raise: a fallback
        never weakens the TOOL_CALLING requirement.
        """
        if requested:
            self._require_tool_calling(requested)
            return requested
        default = self._default_provider()
        try:
            self._require_tool_calling(default)
            return default
        except ProviderUnavailableError as exc:
            fallback = self._fallback_provider()
            if fallback is None or fallback == default:
                raise
            try:
                self._require_tool_calling(fallback)
            except (ProviderUnavailableError, ProviderCapabilityError) as fallback_exc:
                raise ProviderUnavailableError(
                    f"default provider {default!r} unavailable ({exc}); "
                    f"fallback provider {fallback!r} unusable: {fallback_exc}"
                ) from fallback_exc
            log.info(
                "agent falling back to provider %s (default %s unavailable)",
                fallback,
                default,
                extra={"component": "agent"},
            )
            return fallback

    def _require_tool_calling(self, provider_id: str) -> None:
        assert self._intelligence is not None
        registry = self._intelligence.registry
        if not registry.has(provider_id):
            raise ProviderUnavailableError(
                f"provider {provider_id!r} is not registered "
                f"(available: {', '.join(registry.ids()) or 'none'})"
            )
        provider = registry.get(provider_id)
        if provider.state is not ProviderState.READY:
            raise ProviderUnavailableError(
                f"provider {provider_id!r} is {provider.state.value}"
            )
        if not provider.capabilities().supports(Capability.TOOL_CALLING):
            raise ProviderCapabilityError(
                f"provider {provider_id!r} does not support tool calling "
                "(required for agent runs); no silent fallback to a text-only provider"
            )

    def _effective_limits(self, max_steps: int | None) -> AgentLimits:
        assert self._config is not None
        agent = self._config.agent
        return AgentLimits(
            max_steps=max_steps if max_steps is not None else agent.max_steps,
            max_tool_calls=agent.max_tool_calls,
            max_wall_time_seconds=float(agent.max_wall_time_seconds),
            max_single_tool_calls=agent.max_single_tool_calls,
            max_total_tool_output_bytes=agent.max_total_tool_output_bytes,
            loop_detection_threshold=agent.loop_detection_threshold,
        )

    def _retrieve_memory(self, prompt: str, session_id: str | None) -> tuple[dict[str, Any], ...]:
        """Explicit, bounded memory retrieval for context (spec §15-16).

        Never dumps the memory database and never auto-saves anything;
        retrieval failures degrade to no references instead of failing the run.
        """
        if self._memory is None:
            return ()
        try:
            recall = getattr(self._memory, "recall", None)
            if callable(recall):
                result = recall(prompt, limit=_MEMORY_REFERENCE_LIMIT)
            else:
                result = self._memory.retrieve(
                    query=prompt,
                    limit=_MEMORY_REFERENCE_LIMIT,
                )
        except Exception as exc:
            log.debug("agent memory retrieval skipped: %s", exc, extra={"component": "agent"})
            return ()
        references = []
        for item in result.items:
            memory = item.memory
            content = memory.content if isinstance(memory.content, str) else ""
            references.append(
                {
                    "id": memory.id,
                    "type": memory.memory_type.value,
                    "confidence": memory.confidence,
                    "content": content[:200],
                }
            )
        return tuple(references)

    def _on_approval_pending(self, status: AgentRunStatus, request: Any) -> None:
        status.transition(AgentState.WAITING_FOR_APPROVAL)


def _new_task_id() -> str:
    import uuid

    return uuid.uuid4().hex
