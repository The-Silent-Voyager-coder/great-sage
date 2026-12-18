"""Shared offline fakes for interactive code-terminal tests."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from greatsage.code.terminal import CodeTerminal
from greatsage.configuration.loader import load_config
from greatsage.delegation.models import DelegationEvent, DelegationEventKind
from greatsage.delegation.service import DelegationService
from greatsage.events.bus import EventBus
from greatsage.intelligence.models import AIRequest, AIResponse
from greatsage.intelligence.provider import (
    AIProvider,
    Capability,
    ProviderCapabilities,
    ProviderHealth,
    ProviderState,
)
from greatsage.intelligence.registry import ProviderRegistry


def write_code_config(
    tmp_path: Path,
    *,
    enabled: bool = True,
    default_provider: str = "opencode",
    allowed_roots: Sequence[str] | None = None,
) -> Path:
    """Write a complete, isolated config for code-terminal runtime fakes."""
    d = str(tmp_path).replace("\\", "/")
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    roots = list(allowed_roots) if allowed_roots is not None else [d]
    roots_yaml = "[" + ", ".join(f'"{root}"' for root in roots) + "]"
    path = tmp_path / "sage.yaml"
    path.write_text(
        f"""
core:
  name: "Great Sage Code Test"
  data_dir: "{d}/data"
  cache_dir: "{d}/cache"
  logs_dir: "{d}/logs"
  runtime_dir: "{d}/runtime"
  workspaces_dir: "{d}/workspaces"
  models_dir: "{d}/models"
  backups_dir: "{d}/backups"
  timezone: "UTC"
logging:
  level: "ERROR"
  retention_days: 7
memory:
  enabled: false
  database_path: "{d}/data/sage-memory.db"
  auto_save_conversations: false
  default_confidence: 0.8
  retention_days: 365
security:
  mode: "normal"
  default_mode: "ask"
  allow_auto_approve_read: true
  destructive_confirm: true
  audit_log: "{d}/data/sage-audit.log"
tools:
  working_directory: "{d}/workspace"
  allowed_roots: {roots_yaml}
  denied_roots: []
  terminal:
    default_risk: "LOW_WRITE"
  browser:
    default_risk: "READ"
delegation:
  enabled: {str(enabled).lower()}
  default_provider: "{default_provider}"
  max_wall_time_seconds: 30.0
  max_output_bytes: 100000
  max_permission_requests: 50
  max_session_count: 3
  max_delegation_depth: 1
""",
        encoding="utf-8",
    )
    return path


class ScriptedProvider(AIProvider):
    """In-process delegation provider with scripted event streams."""

    def __init__(
        self,
        provider_id: str = "opencode",
        *,
        scripts: list[list[DelegationEvent]] | None = None,
        state: ProviderState = ProviderState.READY,
        delegation: bool = True,
        diff: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(provider_id)
        self._set_state(state)
        self._delegation = delegation
        self.scripts = list(scripts or [])
        self.created: list[str] = []
        self.created_models: list[str | None] = []
        self.created_working_dirs: list[str | None] = []
        self.prompted: list[tuple[str, str, str | None]] = []
        self.responded: list[tuple[str, str, bool]] = []
        self.aborted: list[str] = []
        self.disposed: list[str] = []
        self.diff = diff
        self._session_events: dict[str, list[DelegationEvent]] = {}
        self._session_counter = 0

    def capabilities(self) -> ProviderCapabilities:
        caps = {Capability.TEXT_GENERATION}
        if self._delegation:
            caps.add(Capability.DELEGATION)
        return ProviderCapabilities(capabilities=frozenset(caps), model_ids=())

    def _probe_health(self) -> ProviderHealth:
        return ProviderHealth(
            provider_id=self.provider_id(), ok=True, state=ProviderState.READY
        )

    def generate(self, request: AIRequest) -> AIResponse:
        raise AssertionError("scripted provider is not used for generation")

    # --- DelegationProvider surface ---

    def create_session(
        self, *, model: str | None = None, working_directory: str | None = None
    ) -> str:
        self._session_counter += 1
        session_id = f"sess-{self.provider_id()}-{self._session_counter}"
        self.created.append(session_id)
        self.created_models.append(model)
        self.created_working_dirs.append(working_directory)
        if self.scripts:
            self._session_events[session_id] = self.scripts.pop(0)
        else:
            self._session_events[session_id] = [
                DelegationEvent(
                    kind=DelegationEventKind.COMPLETED, message="done"
                )
            ]
        return session_id

    def send_delegation_prompt(
        self, session_id: str, prompt: str, working_directory: str | None = None
    ) -> None:
        self.prompted.append((session_id, prompt, working_directory))

    def iter_session_events(self, session_id: str) -> Iterator[DelegationEvent]:
        return iter(list(self._session_events.get(session_id, [])))

    def respond_permission(
        self,
        session_id: str,
        permission_id: str,
        approved: bool,
        remember: bool | None = None,
    ) -> None:
        self.responded.append((session_id, permission_id, approved))

    def abort_session(self, session_id: str) -> None:
        self.aborted.append(session_id)

    def get_session_diff(self, session_id: str) -> dict[str, Any] | None:
        return self.diff

    def dispose_session(self, session_id: str) -> None:
        self.disposed.append(session_id)


@contextmanager
def code_runtime(
    tmp_path: Path,
    *,
    enabled: bool = True,
    default_provider: str = "opencode",
    provider: ScriptedProvider | None = None,
    extra_providers: Sequence[ScriptedProvider] = (),
) -> Iterator[tuple[Any, ScriptedProvider, EventBus]]:
    """Build a fake runtime around the real DelegationService + manager."""
    config = load_config(
        write_code_config(
            tmp_path, enabled=enabled, default_provider=default_provider
        )
    ).config
    primary = provider or ScriptedProvider(default_provider)
    registry = ProviderRegistry()
    registry.register(primary)
    for extra in extra_providers:
        registry.register(extra)
    bus = EventBus()
    tools = SimpleNamespace(approval=None)
    intelligence = SimpleNamespace(registry=registry)
    service = DelegationService(intelligence=intelligence, tools=tools)
    service.publisher = bus.publish_nowait
    service.start(config)
    runtime = SimpleNamespace(
        config=config,
        delegation=service,
        tools=tools,
        intelligence=intelligence,
        bus=bus,
    )
    try:
        yield runtime, primary, bus
    finally:
        service.shutdown()
        asyncio.run(bus.close())


class InputFeeder:
    """Deterministic input() substitute that records every prompt."""

    def __init__(self, answers: Sequence[str]) -> None:
        self._answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self._answers:
            raise EOFError
        return self._answers.pop(0)


def run_terminal(
    runtime: Any,
    answers: Sequence[str],
    **kwargs: Any,
) -> tuple[int, str, InputFeeder, CodeTerminal]:
    feeder = InputFeeder(answers)
    output: list[str] = []
    terminal = CodeTerminal(
        runtime,
        input_func=feeder,
        output_func=output.append,
        **kwargs,
    )
    code = terminal.run()
    return code, "\n".join(output), feeder, terminal


def completed(message: str = "done") -> DelegationEvent:
    return DelegationEvent(kind=DelegationEventKind.COMPLETED, message=message)


def permission(
    *,
    action: str = "edit",
    permission_id: str = "perm-1",
    path: str | None = None,
    description: str = "edit a file",
) -> DelegationEvent:
    metadata: dict[str, Any] = {
        "permission_id": permission_id,
        "action": action,
        "path": path or "",
    }
    return DelegationEvent(
        kind=DelegationEventKind.PERMISSION_REQUESTED,
        message=description,
        metadata=metadata,
    )
