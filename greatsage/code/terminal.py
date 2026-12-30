"""Interactive code terminal (``greatsage code``).

A local coding front door that delegates every coding request through the
existing controlled delegation layer to OpenCode. The terminal owns only
presentation, local saved-session history, and inline approval prompts:
permissions are still evaluated by Great Sage's SecurityPolicy, critical
actions remain denied, and no approval is ever remembered across requests.

Conversation input is never sent to a model directly: plain prompts become
``DelegationRequest`` values and every coding action still crosses
``DelegationManager`` and its bounded polling/approval/audit pipeline.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from greatsage.code.interaction import run_delegation
from greatsage.code.sessions import (
    DATABASE_NAME,
    CodeMessage,
    CodeSessionInfo,
    CodeSessionStore,
)
from greatsage.code.theme import ObservatoryTheme
from greatsage.code.validation import (
    normalize_model_selector,
    normalize_prompt,
    normalize_provider_name,
    normalize_session_id,
    resolve_workspace,
)
from greatsage.code.view import CodeView
from greatsage.delegation.models import DelegationRequest, DelegationResult, DelegationState
from greatsage.exceptions import (
    CodeSessionError,
    CodeValidationError,
    DelegationUnavailableError,
    DelegationValidationError,
    ProviderCapabilityError,
    ProviderUnavailableError,
    SageError,
)
from greatsage.intelligence.provider import Capability
from greatsage.tools.redaction import safe_text

log = logging.getLogger("greatsage.code.terminal")

_HELP_ENTRIES: list[tuple[str, str]] = [
    ("/help", "show this command palette"),
    ("/status", "session, provider, model, limits, and history state"),
    ("/new", "start a new local session"),
    ("/sessions", "list saved sessions"),
    ("/resume [ID]", "resume a saved session (latest when ID is omitted)"),
    ("/provider [NAME]", "show or switch the delegation provider"),
    ("/model [SELECTOR]", "show or switch the model ('default' resets)"),
    ("/workspace [PATH]", "show or change the workspace directory"),
    ("/diff", "show the last delegated diff"),
    ("/quit", "leave the Observatory (also /exit)"),
]

_DISABLED_HINT = (
    "Enable `delegation.enabled` in config/sage.yaml, enable the "
    "`opencode` provider, and start `opencode serve`."
)
_READY_HINT = (
    "Start `opencode serve` (default http://127.0.0.1:4096), check "
    "`OPENCODE_API_KEY` if the server uses a password, then try again. "
    "Use /status for details."
)


class CodeTerminal:
    """Interactive Observatory terminal over controlled delegation."""

    def __init__(
        self,
        runtime: Any,
        *,
        workspace: Path | str | None = None,
        provider: str | None = None,
        model: str | None = None,
        resume: str | None = None,
        color: bool = False,
        input_func: Callable[[str], str] | None = None,
        output_func: Callable[[str], None] | None = None,
        store: CodeSessionStore | None = None,
        view: CodeView | None = None,
    ) -> None:
        self._runtime = runtime
        self._write = output_func if output_func is not None else print
        self._input_func = input_func
        self._theme = ObservatoryTheme(color=color)
        self._view = view
        self._cancel_event = threading.Event()
        self._farewell: str | None = None
        self._closing = False
        self._last_diff: str | None = None
        self._last_files_changed = 0
        self._resume_messages: list[CodeMessage] = []
        self._resume_warnings: list[str] = []

        workspace_explicit = workspace is not None and str(workspace).strip() != ""
        base_workspace = resolve_workspace(workspace)

        explicit_provider: str | None = None
        if provider is not None and str(provider).strip():
            explicit_provider = normalize_provider_name(provider)
            entry = self._provider_entry(explicit_provider)
            if entry is None:
                raise CodeValidationError(
                    f"provider {explicit_provider!r} is not registered "
                    f"(available: {', '.join(self._all_provider_names()) or 'none'})"
                )
            if not self._supports_delegation(entry):
                raise CodeValidationError(
                    f"provider {explicit_provider!r} does not support delegation"
                )

        explicit_model = normalize_model_selector(model)

        self._session_id = f"code_{uuid.uuid4().hex[:16]}"
        self._workspace = base_workspace
        self._provider = explicit_provider or self._config().delegation.default_provider
        self._model = explicit_model

        self._store: CodeSessionStore | None = None
        self._persistent = False
        self._history_error: str | None = None
        self._open_store(store)

        resume_id: str | None = None
        if resume is not None and str(resume).strip():
            resume_id = normalize_session_id(resume)
        try:
            if resume_id is not None:
                self._restore_session(
                    resume_id,
                    explicit_workspace=workspace_explicit,
                    explicit_provider=explicit_provider,
                    explicit_model=explicit_model,
                    base_workspace=base_workspace,
                )
            self._persist_metadata()
        except Exception:
            self._close_store()
            raise

    # --- lifecycle -------------------------------------------------------

    def run(self) -> int:
        """Run the interactive loop until /quit, EOF, or Ctrl+C."""
        if self._view is None:
            self._write(
                self._theme.banner(
                    workspace=str(self._workspace),
                    provider=self._provider,
                    provider_state=self._provider_state_label(self._provider),
                    model=self._model,
                    session_id=self._session_id,
                )
            )
        blocker = self._delegation_blocker()
        if not self._persistent and self._history_error:
            self._emit_notice(
                f"Local session history unavailable ({self._history_error}); "
                "continuing in memory.",
                tone="warn",
            )
        if blocker is not None:
            guidance = (
                _DISABLED_HINT
                if self._delegation_health().get("status") == "disabled"
                else _READY_HINT
            )
            self._emit_error("DELEGATION NOT READY", f"{blocker}\n{guidance}")
        for warning in self._resume_warnings:
            self._emit_notice(warning, tone="warn")
        if self._resume_messages:
            self._emit_notice(
                f"Resumed {self._session_id} · "
                f"{len(self._resume_messages)} message(s)",
                tone="sage",
            )
            for message in self._resume_messages:
                self._emit_message(message.role, message.content)
        if self._view is None:
            self._write(
                self._theme.paint(
                    "  Type a coding request, or /help for commands.\n"
                    "  Try: review this file · fix the failing tests · add a small feature",
                    "muted",
                )
            )
        try:
            while not self._closing:
                try:
                    raw = self._ask(self._theme.prompt())
                except EOFError:
                    if self._view is None:
                        self._write("")
                    self._say_leaving()
                    break
                except KeyboardInterrupt:
                    if self._view is None:
                        self._write("")
                    self._say_leaving()
                    break
                line = raw.strip()
                if not line:
                    continue
                if line.startswith("/"):
                    self._handle_command(line)
                    continue
                self._handle_prompt(line)
        finally:
            self._close_store()
        return 0

    def _say_leaving(self) -> None:
        state = "saved" if self._persistent else "memory-only"
        message = f"Leaving the Observatory. Session {self._session_id} ({state})."
        self._farewell = self._theme.notice(message, tone="sage")
        if self._view is None:
            self._write(self._farewell)

    def farewell_text(self) -> str:
        """Rendered farewell line for the full-screen host after TUI exit."""
        if self._farewell is not None:
            return self._farewell
        state = "saved" if self._persistent else "memory-only"
        return self._theme.notice(
            f"Leaving the Observatory. Session {self._session_id} ({state}).",
            tone="sage",
        )

    # --- presentation sink (view or plain theme) -------------------------

    def clear_view(self) -> None:
        if self._view is not None:
            self._view.clear()

    def _emit_message(self, role: str, content: str) -> None:
        if self._view is not None:
            self._view.message(role, content)
            return
        if role == "assistant":
            self._write(self._theme.sage_message(content))
        else:
            self._write(self._theme.transcript_entry(role, content))

    def _emit_notice(self, text: str, *, tone: str = "muted") -> None:
        if self._view is not None:
            self._view.notice(text, tone)
            return
        self._write(self._theme.notice(text, tone=tone))

    def _emit_panel(self, title: str, lines: list[str], *, tone: str = "gold") -> None:
        if self._view is not None:
            self._view.panel(title, lines, tone)
            return
        self._write(self._theme.panel(title, lines, tone=tone))

    def _emit_error(self, title: str, text: str) -> None:
        if self._view is not None:
            self._view.error(title, text)
            return
        self._write(self._theme.error_card(title, text))

    def _emit_working(self) -> None:
        if self._view is not None:
            self._view.working()
            return
        self._write(self._theme.working())

    def _emit_progress(self, text: str) -> None:
        if self._view is not None:
            self._view.progress(text)
            return
        rendered = self._theme.progress_line(text)
        if rendered:
            self._write(rendered)

    def _emit_result(self, result: DelegationResult) -> None:
        if self._view is not None:
            self._view.result(result)
            return
        self._write(self._theme.result_line(result))

    def _emit_approval(self, pending: Any) -> str:
        if self._view is not None:
            return self._view.approval(pending)
        self._write(self._theme.approval_card(pending))
        return self._ask("  Approve this action? [y/N] ")

    # ``DelegationHooks`` surface passed to ``run_delegation``.

    def working(self) -> None:
        self._emit_working()

    def progress(self, text: str) -> None:
        self._emit_progress(text)

    def approval(self, pending: Any) -> str:
        return self._emit_approval(pending)

    def notice(self, text: str, tone: str = "muted") -> None:
        self._emit_notice(text, tone=tone)

    def request_cancel(self) -> None:
        """Ask the active delegation (if any) to cancel on its next check."""
        self._cancel_event.set()

    # --- I/O helpers -----------------------------------------------------

    def _ask(self, prompt: str) -> str:
        if self._input_func is None:
            return input(prompt)
        return self._input_func(prompt)

    def _config(self) -> Any:
        return self._runtime.config

    def _close_store(self) -> None:
        if self._store is not None:
            try:
                self._store.close()
            except Exception:
                pass

    # --- store with fail-safe RAM fallback ------------------------------

    def _open_store(self, injected: CodeSessionStore | None) -> None:
        if injected is not None:
            store = injected
        else:
            store = CodeSessionStore(
                self._config().core.data_dir / DATABASE_NAME
            )
        try:
            store.open()
        except CodeSessionError as exc:
            try:
                store.close()
            except Exception:
                pass
            self._switch_to_memory(str(exc), announce=False)
            return
        self._store = store
        self._persistent = store.database_path != Path(":memory:")
        self._history_error = None

    def _switch_to_memory(self, detail: str, *, announce: bool = True) -> None:
        cleaned = safe_text(detail, 400) or "session history unavailable"
        previous = self._store
        if previous is not None:
            try:
                previous.close()
            except Exception:
                pass
        store = CodeSessionStore.in_memory()
        store.open()
        self._store = store
        self._persistent = False
        self._history_error = cleaned
        if announce:
            self._emit_notice(
                f"Local session history unavailable ({cleaned}); "
                "continuing in memory.",
                tone="warn",
            )

    def _store_call(self, operation: Callable[[CodeSessionStore], Any]) -> Any:
        store = self._store
        if store is None:
            raise CodeSessionError("code session store is not open")
        try:
            return operation(store)
        except CodeSessionError as exc:
            self._switch_to_memory(str(exc))
            return operation(self._store)  # type: ignore[arg-type]

    def _ensure_row(self, store: CodeSessionStore) -> None:
        if store.get_session(self._session_id) is None:
            store.start_session(
                self._session_id,
                workspace=str(self._workspace),
                provider=self._provider,
                model=self._model or "",
            )

    def _persist_metadata(self) -> None:
        # Never create an empty saved session just by launching the terminal
        # or changing a setting: rows are created with the first transcript
        # entry, and existing rows are updated in place.
        def operation(store: CodeSessionStore) -> None:
            if store.get_session(self._session_id) is None:
                return
            store.update_session(
                self._session_id,
                workspace=str(self._workspace),
                provider=self._provider,
                model=self._model or "",
            )

        try:
            self._store_call(operation)
        except CodeSessionError as exc:
            self._emit_notice(
                "Could not save session metadata: "
                + (safe_text(str(exc), 200) or "storage error"),
                tone="warn",
            )

    def _append_message(self, role: str, content: str) -> None:
        def operation(store: CodeSessionStore) -> None:
            self._ensure_row(store)
            store.append(self._session_id, role, content)

        try:
            self._store_call(operation)
        except CodeSessionError as exc:
            self._emit_notice(
                "Could not save transcript: "
                + (safe_text(str(exc), 200) or "storage error"),
                tone="warn",
            )

    def _restore_session(
        self,
        session_id: str,
        *,
        explicit_workspace: bool,
        explicit_provider: str | None,
        explicit_model: str | None,
        base_workspace: Path,
    ) -> None:
        info: CodeSessionInfo | None = self._store_call(
            lambda store: store.get_session(session_id)
        )
        if info is None:
            raise CodeSessionError(f"code session not found: {session_id}")
        self._session_id = info.id
        if not explicit_workspace and info.workspace:
            try:
                self._workspace = resolve_workspace(info.workspace)
            except CodeValidationError as exc:
                self._workspace = base_workspace
                self._resume_warnings.append(
                    f"Saved workspace unavailable ({safe_text(str(exc), 200)}); "
                    f"using {base_workspace}."
                )
        if explicit_provider is None and info.provider:
            entry = self._provider_entry(info.provider)
            if entry is not None and self._supports_delegation(entry):
                self._provider = info.provider
            else:
                self._resume_warnings.append(
                    f"Saved provider {info.provider!r} is not a registered "
                    f"delegation provider; keeping {self._provider!r}."
                )
        if explicit_model is None and info.model:
            try:
                self._model = normalize_model_selector(info.model)
            except CodeValidationError:
                self._resume_warnings.append(
                    f"Saved model selector {info.model!r} is invalid; using default."
                )
                self._model = None
        try:
            self._resume_messages = self._store_call(
                lambda store: store.load_messages(session_id, limit=20)
            )
        except CodeSessionError:
            self._resume_messages = []

    # --- prompt handling -------------------------------------------------

    def _handle_prompt(self, line: str) -> None:
        try:
            prompt = normalize_prompt(line)
        except CodeValidationError as exc:
            self._emit_error("INPUT", str(exc))
            return
        blocker = self._delegation_blocker()
        if blocker is not None:
            guidance = (
                _DISABLED_HINT
                if self._delegation_health().get("status") == "disabled"
                else _READY_HINT
            )
            self._emit_error("DELEGATION NOT READY", f"{blocker}\n{guidance}")
            return

        self._append_message("user", prompt)
        task_id = f"code_task_{uuid.uuid4().hex[:16]}"
        request = DelegationRequest(
            prompt=prompt,
            working_directory=self._workspace,
            task_id=task_id,
            session_id=self._session_id,
            provider=self._provider,
            model=self._model,
        )
        self._cancel_event.clear()
        try:
            result = run_delegation(
                self._runtime,
                request,
                theme=self._theme,
                write=self._write,
                ask=self._ask,
                hooks=self,
                cancel_event=self._cancel_event,
            )
        except DelegationValidationError as exc:
            message = safe_text(str(exc), 600) or "delegation rejected the request"
            self._emit_error("DELEGATION BLOCKED", message)
            self._append_message("notice", f"Blocked: {message}")
            return
        except DelegationUnavailableError as exc:
            message = safe_text(str(exc), 600) or "delegation is unavailable"
            self._emit_error("DELEGATION UNAVAILABLE", message)
            self._append_message("notice", f"Unavailable: {message}")
            return
        except (ProviderUnavailableError, ProviderCapabilityError, SageError) as exc:
            message = safe_text(str(exc), 600) or "delegated task failed"
            self._emit_error("DELEGATION FAILED", message)
            self._append_message("notice", f"Failed: {message}")
            return
        except KeyboardInterrupt:
            self._emit_notice(
                "Cancelled. Your prompt is saved in this session.", tone="warn"
            )
            self._append_message("notice", "Cancelled by user.")
            return
        except Exception as exc:
            message = safe_text(f"{type(exc).__name__}: {exc}", 400)
            log.warning(
                "code terminal delegation error: %s",
                message,
                extra={"component": "code", "session_id": self._session_id},
            )
            self._emit_error("DELEGATION FAILED", message or "unknown error")
            self._append_message("notice", f"Failed: {message or 'unknown error'}")
            return

        if result is None:
            self._emit_notice(
                "Cancelled. Your prompt is saved in this session.", tone="warn"
            )
            self._append_message("notice", "Cancelled by user.")
            return
        self._show_result(result)

    def _show_result(self, result: DelegationResult) -> None:
        if result.state is DelegationState.COMPLETED:
            summary = (result.summary or "").strip()
            if not summary:
                summary = "(executor finished without a summary)"
            summary = safe_text(summary, 4000) or summary
            self._emit_message("assistant", summary)
            self._emit_result(result)
            self._append_message("assistant", summary)
            if result.diff_available and result.diff:
                self._last_diff = result.diff
                self._last_files_changed = result.files_changed
                self._emit_notice(
                    "Diff available — type /diff to review.", tone="muted"
                )
            else:
                self._last_diff = None
                self._last_files_changed = 0
            return
        error = result.error or result.reason or result.state.value
        message = safe_text(error, 800) or "delegated task did not complete"
        title = f"DELEGATION {result.state.value.upper()}"
        self._emit_error(title, message)
        self._emit_notice(
            f"state: {result.state.value} · reason: {result.reason or 'unknown'}",
            tone="warn",
        )
        self._append_message("notice", f"{result.state.value}: {message}")
        self._last_diff = None
        self._last_files_changed = 0

    # --- slash commands --------------------------------------------------

    def _handle_command(self, line: str) -> None:
        parts = line.split(maxsplit=1)
        command = parts[0].lower()
        argument = parts[1].strip() if len(parts) > 1 else ""
        handlers: dict[str, Callable[[str], None]] = {
            "/help": self._cmd_help,
            "/status": self._cmd_status,
            "/new": self._cmd_new,
            "/sessions": self._cmd_sessions,
            "/resume": self._cmd_resume,
            "/provider": self._cmd_provider,
            "/model": self._cmd_model,
            "/workspace": self._cmd_workspace,
            "/diff": self._cmd_diff,
            "/quit": self._cmd_quit,
            "/exit": self._cmd_quit,
        }
        handler = handlers.get(command)
        if handler is None:
            self._emit_notice(
                f"Unknown command {command}; type /help for commands.",
                tone="warn",
            )
            return
        handler(argument)

    def _cmd_help(self, _argument: str) -> None:
        width = max(len(command) for command, _ in _HELP_ENTRIES)
        lines = [
            f"{command.ljust(width)}  {description}"
            for command, description in _HELP_ENTRIES
        ]
        self._emit_panel("COMMAND PALETTE", lines, tone="gold")

    def _cmd_quit(self, _argument: str) -> None:
        self._closing = True
        self._say_leaving()

    def _cmd_status(self, _argument: str) -> None:
        health = self._delegation_health()
        limits = health.get("limits")
        if not isinstance(limits, dict):
            delegation = self._config().delegation
            limits = {
                "max_wall_time_seconds": delegation.max_wall_time_seconds,
                "max_output_bytes": delegation.max_output_bytes,
                "max_permission_requests": delegation.max_permission_requests,
                "max_session_count": delegation.max_session_count,
            }
        limit_line = (
            f"wall {limits.get('max_wall_time_seconds')}s · "
            f"output {limits.get('max_output_bytes')} bytes · "
            f"permissions {limits.get('max_permission_requests')} · "
            f"sessions {limits.get('max_session_count')}"
        )
        if self._persistent and self._store is not None:
            history = f"saved to {self._store.database_path}"
        elif self._history_error:
            history = f"memory only ({self._history_error})"
        else:
            history = "memory only"
        lines = [
            f"session     {self._session_id}",
            f"workspace   {self._workspace}",
            f"provider    {self._provider} · {self._provider_state_label(self._provider)}",
            f"model       {self._model or '(provider default)'}",
            f"delegation  {health.get('status', 'unknown')} · "
            f"{safe_text(health.get('detail') or '', 200)}",
            f"limits      {limit_line}",
            f"history     {history}",
            f"last diff   {'available' if self._last_diff else 'none'}",
            "gates       standard security policy · critical denied · "
            "no standing approval",
        ]
        self._emit_panel("OBSERVATORY STATUS", lines, tone="sage")

    def _cmd_new(self, _argument: str) -> None:
        self._session_id = f"code_{uuid.uuid4().hex[:16]}"
        self._last_diff = None
        self._last_files_changed = 0
        self._persist_metadata()
        self.clear_view()
        self._emit_notice(f"Started new session {self._session_id}.", tone="sage")

    def _cmd_sessions(self, _argument: str) -> None:
        try:
            sessions = self._store_call(
                lambda store: store.list_sessions(limit=20)
            )
        except CodeSessionError as exc:
            self._emit_error("SESSIONS UNAVAILABLE", safe_text(str(exc), 300))
            return
        lines: list[str] = []
        if not sessions:
            lines.append("(no saved sessions yet)")
        for info in sessions:
            marker = "*" if info.id == self._session_id else " "
            title = safe_text(info.title, 80) or "(untitled)"
            workspace_name = Path(info.workspace).name or info.workspace
            lines.append(
                f"{marker} {info.id}  {info.turns} turn(s)  "
                f"{info.provider or '-'}  {workspace_name}  {title}  "
                f"[{info.updated_at[:19]}]"
            )
        if not self._persistent:
            lines.append("(history is in memory only for this run)")
        self._emit_panel("SAVED SESSIONS", lines, tone="sage")

    def _cmd_resume(self, argument: str) -> None:
        session_id = argument.strip()
        if not session_id:
            try:
                latest = self._store_call(
                    lambda store: store.latest_session()
                )
            except CodeSessionError as exc:
                self._emit_error("RESUME UNAVAILABLE", safe_text(str(exc), 300))
                return
            if latest is None:
                self._emit_notice("No saved sessions to resume.", tone="warn")
                return
            session_id = latest.id
        try:
            self._restore_for_command(session_id)
        except CodeValidationError as exc:
            self._emit_error("RESUME", str(exc))
        except CodeSessionError as exc:
            self._emit_error("RESUME", safe_text(str(exc), 300))

    def _restore_for_command(self, session_id: str) -> None:
        sid = normalize_session_id(session_id)
        info: CodeSessionInfo | None = self._store_call(
            lambda store: store.get_session(sid)
        )
        if info is None:
            raise CodeSessionError(f"code session not found: {sid}")
        self._session_id = sid
        self._last_diff = None
        self._last_files_changed = 0
        warnings: list[str] = []
        if info.workspace:
            try:
                self._workspace = resolve_workspace(info.workspace)
            except CodeValidationError as exc:
                warnings.append(
                    f"Saved workspace unavailable ({safe_text(str(exc), 160)}); "
                    f"keeping {self._workspace}."
                )
        if info.provider:
            entry = self._provider_entry(info.provider)
            if entry is not None and self._supports_delegation(entry):
                self._provider = info.provider
            else:
                warnings.append(
                    f"Saved provider {info.provider!r} is not registered; "
                    f"keeping {self._provider!r}."
                )
        if info.model:
            try:
                self._model = normalize_model_selector(info.model)
            except CodeValidationError:
                warnings.append("Saved model selector is invalid; using default.")
                self._model = None
        else:
            self._model = None
        messages = self._store_call(
            lambda store: store.load_messages(sid, limit=20)
        )
        self._persist_metadata()
        self.clear_view()
        self._emit_notice(
            f"Resumed {sid} · workspace {self._workspace} · provider "
            f"{self._provider} · model {self._model or '(provider default)'}",
            tone="sage",
        )
        for warning in warnings:
            self._emit_notice(warning, tone="warn")
        if not messages:
            self._emit_notice("(no messages in this session)")
        for message in messages:
            self._emit_message(message.role, message.content)

    def _cmd_provider(self, argument: str) -> None:
        if not argument:
            names = self._delegation_provider_names()
            lines = [f"current     {self._provider}"]
            if not names:
                lines.append("available   (none registered with delegation capability)")
            for name in names:
                marker = "*" if name == self._provider else " "
                entry = self._provider_entry(name)
                state = self._provider_state_label(name)
                detail = ""
                if entry is not None:
                    detail = safe_text(getattr(entry, "detail", "") or "", 120)
                lines.append(
                    f"{marker} {name} · {state}"
                    + (f" · {detail}" if detail else "")
                )
            self._emit_panel("PROVIDERS", lines, tone="sage")
            return
        try:
            name = normalize_provider_name(argument)
        except CodeValidationError as exc:
            self._emit_notice(str(exc), tone="warn")
            return
        entry = self._provider_entry(name)
        if entry is None:
            self._emit_notice(
                f"Provider {name!r} is not registered "
                f"(available: {', '.join(self._all_provider_names()) or 'none'}).",
                tone="warn",
            )
            return
        if not self._supports_delegation(entry):
            self._emit_notice(
                f"Provider {name!r} does not support delegation.", tone="warn"
            )
            return
        self._provider = name
        self._persist_metadata()
        state = self._provider_state_label(name)
        self._emit_notice(
            f"Provider set to {name} · {state}. Applies to the next task.",
            tone="sage",
        )
        if state != "ready":
            self._emit_notice(_READY_HINT, tone="warn")

    def _cmd_model(self, argument: str) -> None:
        if not argument:
            lines = [f"current     {self._model or '(provider default)'}"]
            if self._provider == "opencode":
                configured = getattr(
                    getattr(self._config().ai, "opencode", None), "model", ""
                )
                lines.append(
                    "configured  " + (configured or "(OpenCode server default)")
                )
            lines.append(
                "selector    provider/model#variant (example: "
                "opencode/model-name#medium)"
            )
            lines.append("reset       /model default")
            self._emit_panel("MODEL", lines, tone="sage")
            return
        if argument.strip().lower() in ("default", "reset", "-"):
            self._model = None
        else:
            try:
                self._model = normalize_model_selector(argument)
            except CodeValidationError as exc:
                self._emit_notice(str(exc), tone="warn")
                return
        self._persist_metadata()
        self._emit_notice(
            f"Model set to {self._model or '(provider default)'}. "
            "Applies to the next task.",
            tone="sage",
        )

    def _cmd_workspace(self, argument: str) -> None:
        if not argument:
            tools = self._config().tools
            lines = [
                f"current     {self._workspace}",
                f"base        {tools.working_directory}",
                "allowed     "
                + (", ".join(str(root) for root in tools.allowed_roots) or "(none)"),
                "denied      "
                + (", ".join(str(root) for root in tools.denied_roots) or "(none)"),
                "Each task still passes Great Sage path policy; a workspace "
                "outside approved roots asks for approval.",
            ]
            self._emit_panel("WORKSPACE", lines, tone="sage")
            return
        try:
            workspace = resolve_workspace(argument)
        except CodeValidationError as exc:
            self._emit_notice(str(exc), tone="warn")
            return
        self._workspace = workspace
        self._persist_metadata()
        self._emit_notice(
            f"Workspace set to {workspace}. Path policy still applies "
            "to every task.",
            tone="sage",
        )

    def _cmd_diff(self, _argument: str) -> None:
        if not self._last_diff:
            self._emit_notice(
                "No diff available in this session yet.", tone="muted"
            )
            return
        text = safe_text(self._last_diff, 12000)
        self._emit_panel(
            f"LAST DIFF · {self._last_files_changed} file(s) changed",
            text.splitlines() or [text],
            tone="sage",
        )

    # --- presentation status --------------------------------------------

    def status_snapshot(self) -> dict[str, str]:
        """Safe current context for the full-screen header (no secrets)."""
        return {
            "workspace": str(self._workspace),
            "provider": self._provider,
            "provider_state": self._provider_state_label(self._provider),
            "model": self._model or "(provider default)",
            "session": self._session_id,
        }

    # --- delegation/provider helpers ------------------------------------

    def _registry(self) -> Any:
        try:
            return self._runtime.intelligence.registry
        except Exception:
            return None

    def _provider_entry(self, name: str) -> Any | None:
        registry = self._registry()
        if registry is None or not name:
            return None
        try:
            if not registry.has(name):
                return None
            return registry.get(name)
        except Exception:
            return None

    def _all_provider_names(self) -> list[str]:
        registry = self._registry()
        if registry is None:
            return []
        try:
            return list(registry.ids())
        except Exception:
            return []

    def _delegation_provider_names(self) -> list[str]:
        names: list[str] = []
        for name in self._all_provider_names():
            entry = self._provider_entry(name)
            if entry is not None and self._supports_delegation(entry):
                names.append(name)
        return names

    @staticmethod
    def _supports_delegation(provider: Any) -> bool:
        try:
            return bool(
                provider.capabilities().supports(Capability.DELEGATION)
            )
        except Exception:
            return False

    def _provider_state_label(self, name: str) -> str:
        entry = self._provider_entry(name)
        if entry is None:
            return "not registered"
        if not self._supports_delegation(entry):
            return "no delegation capability"
        try:
            state = getattr(entry.state, "value", str(entry.state))
            return str(state)
        except Exception:
            return "unknown"

    def _delegation_health(self) -> dict[str, Any]:
        try:
            health = self._runtime.delegation.health()
            return health if isinstance(health, dict) else {}
        except Exception as exc:
            return {
                "status": "unavailable",
                "available": False,
                "detail": safe_text(str(exc), 240),
            }

    def _delegation_blocker(self) -> str | None:
        health = self._delegation_health()
        status = health.get("status")
        if status == "disabled":
            return "delegation is disabled by configuration"
        if status != "healthy" or not health.get("available", False):
            detail = safe_text(health.get("detail") or f"status {status}", 300)
            return detail or "delegation is not available"
        entry = self._provider_entry(self._provider)
        if entry is None:
            available = ", ".join(self._delegation_provider_names()) or "none"
            return (
                f"provider {self._provider!r} is not registered "
                f"(delegation providers: {available})"
            )
        if not self._supports_delegation(entry):
            return f"provider {self._provider!r} does not support delegation"
        state = self._provider_state_label(self._provider)
        if state != "ready":
            detail = safe_text(getattr(entry, "detail", "") or "", 200)
            suffix = f" ({detail})" if detail else ""
            return f"provider {self._provider!r} is {state}{suffix}"
        return None
