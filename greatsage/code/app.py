"""Full-screen Textual UI for the interactive code terminal.

The app is a presentation layer over the existing :class:`CodeTerminal`
(delegation, security policy, approvals, and local session history already live
there). A worker thread runs the terminal loop; this app marshals its
structured view events into native widgets, shows one-shot permission gates as
modals, and sends submitted lines back to the terminal. It adds no input
parser, tool path, or approval authority of its own.

Interactive terminals get this UI by default. ``--plain``, ``--no-color``,
``NO_COLOR``, ``TERM=dumb``, and non-TTY streams keep the line-oriented mode;
``greatsage code`` falls back to plain mode if Textual is unavailable.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from rich.text import Text
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.theme import Theme
from textual.timer import Timer
from textual.widgets import ContentSwitcher, Input, Static

from greatsage.agent.approval_broker import PendingApproval
from greatsage.code.terminal import CodeTerminal
from greatsage.code.theme import clean_terminal_text
from greatsage.code.widgets import (
    AMBER,
    FAINT,
    GOLD,
    HOME_EXAMPLES,
    MUTED,
    SAGE,
    TEXT,
    ApprovalScreen,
    AssistantMessage,
    ExamplePrompt,
    NoticeLine,
    PanelBlock,
    ProgressLine,
    RawBlock,
    ResultLine,
    SageInput,
    UserMessage,
    WorkingLine,
    logo_text,
)
from greatsage.delegation.models import DelegationResult

log = logging.getLogger("greatsage.code.app")

SAGE_THEME = Theme(
    name="sage-observatory",
    primary="#8fce9a",
    secondary="#e6b566",
    accent="#e6b566",
    foreground="#e8ece7",
    background="#0a0c0a",
    surface="#111511",
    panel="#141814",
    success="#8fce9a",
    warning="#f5a742",
    error="#ef6c6c",
    dark=True,
)

_PALETTE_COMMANDS: tuple[tuple[str, str, str], ...] = (
    ("Code: help", "List the code-terminal slash commands", "/help"),
    ("Code: status", "Show session, provider, model, limits, and history state", "/status"),
    ("Code: new session", "Start a new local coding session", "/new"),
    ("Code: saved sessions", "List local saved sessions", "/sessions"),
    ("Code: last diff", "Show the last delegated diff", "/diff"),
    ("Code: providers", "Show delegation providers", "/provider"),
    ("Code: model", "Show or switch the model selector", "/model"),
    ("Code: workspace", "Show the workspace and path limits", "/workspace"),
)

APP_CSS = """
Screen {
    background: #0a0c0a;
    color: #e8ece7;
}
#topbar {
    height: 1;
    background: #101410;
    padding: 0 1;
}
#brand {
    width: 1fr;
    height: 1;
    content-align: left middle;
}
#status {
    width: auto;
    height: 1;
    content-align: right middle;
}
#switcher {
    height: 1fr;
}
#home {
    height: 1fr;
    align: center middle;
    padding: 1 2;
}
#home-inner {
    width: 100%;
    max-width: 100%;
    height: auto;
    align-horizontal: center;
}
#logo {
    width: 100%;
    height: auto;
    text-align: center;
}
#subtitle {
    width: 100%;
    height: auto;
    text-align: center;
    margin-top: 1;
}
#tagline {
    width: 100%;
    height: auto;
    text-align: center;
    margin-top: 1;
}
#try-label {
    width: 100%;
    height: auto;
    text-align: center;
    margin-top: 2;
}
#examples {
    width: 100%;
    height: auto;
    align-horizontal: center;
}
.example {
    width: auto;
    max-width: 100%;
    height: 1;
    padding: 0 1;
    background: transparent;
    color: #cfd6cf;
}
.example:hover {
    background: #141814;
    color: #e8ece7;
}
#transcript {
    height: 1fr;
    padding: 1 3;
    background: #0a0c0a;
    align-horizontal: center;
}
.transcript-item {
    width: 100%;
    max-width: 112;
    height: auto;
}
.user-message {
    width: auto;
    max-width: 92%;
    background: #141814;
    border-left: thick #e6b566;
    padding: 0 2;
    margin: 1 0 0 0;
    color: #e8ece7;
}
.assistant-message {
    margin: 1 0 0 0;
    padding: 0 1;
    background: transparent;
    color: #e8ece7;
}
.notice, .progress, .result, .raw-line {
    margin: 0;
    padding: 0 1;
}
.result {
    margin-top: 1;
}
.working-line {
    height: 1;
    margin: 1 0 0 0;
    padding: 0 1;
}
.panel {
    margin: 1 0 0 0;
    padding: 0 1;
    background: #0d110d;
    border: round #2a332a;
}
.panel.tone-gold {
    border: round #e6b566;
}
.panel.tone-sage {
    border: round #8fce9a;
}
.panel.tone-warn {
    border: round #f5a742;
}
.panel.tone-danger {
    border: round #ef6c6c;
}
#composer {
    height: auto;
    min-height: 3;
    background: #111511;
    border-left: thick #8fce9a;
    padding: 0 1;
}
#composer.busy {
    border-left: thick #e6b566;
}
#prompt {
    height: 1;
    background: #111511;
    border: none;
    padding: 0 1;
    color: #e8ece7;
}
#prompt:focus {
    background: #111511;
    border: none;
}
#prompt-meta {
    height: 1;
    background: #111511;
    padding: 0 1;
    color: #8a948a;
}
#bottom {
    height: 1;
    background: #0d100d;
    padding: 0 1;
}
#hint {
    width: 1fr;
    height: 1;
}
#gate {
    width: auto;
    height: 1;
}
ApprovalScreen {
    align: center middle;
    background: #000000 72%;
}
#approval-card {
    width: 72;
    max-width: 94%;
    height: auto;
    max-height: 90%;
    background: #141814;
    border: round #e6b566;
    padding: 1 2;
}
#approval-card.risk-high {
    border: round #ef6c6c;
}
#approval-title {
    height: auto;
    color: #e6b566;
}
#approval-card.risk-high #approval-title {
    color: #ef6c6c;
}
.approval-sub {
    height: auto;
    margin-bottom: 1;
}
.approval-row {
    height: auto;
}
.approval-label {
    width: 10;
    height: auto;
    color: #6f7a6f;
}
.approval-value {
    width: 1fr;
    height: auto;
}
.approval-warning {
    height: auto;
    margin-top: 1;
}
#approval-buttons {
    height: auto;
    margin-top: 1;
    align-horizontal: right;
}
#approval-buttons Button {
    min-width: 0;
    height: 1;
    margin-left: 1;
    padding: 0 1;
    border: none;
    background: #1c241c;
    color: #e8ece7;
}
#approval-buttons Button:hover {
    background: #263126;
}
#approval-approve {
    background: #e6b566;
    color: #141814;
    text-style: bold;
}
#approval-approve:hover {
    background: #f0c67a;
}
.approval-hint {
    height: auto;
    margin-top: 1;
}
"""

_PLACEHOLDER_READY = "Ask Sage to build, fix, or explain…"
_PLACEHOLDER_BUSY = "Sage is working — Ctrl+C to cancel"


def _display_path(value: str) -> str:
    """Abbreviate the user's home directory in a workspace path."""
    try:
        home = str(Path.home())
    except Exception:  # pragma: no cover - defensive for exotic platforms
        return value
    if home and value.lower().startswith(home.lower()):
        return "~" + value[len(home) :]
    return value


def _shorten_plain(text: str, width: int) -> str:
    if width <= 0:
        return ""
    cleaned = clean_terminal_text(text).replace("\n", " ").replace("\r", " ")
    if len(cleaned) <= width:
        return cleaned
    if width == 1:
        return cleaned[:1]
    return cleaned[: width - 1] + "…"


class TextualCodeView:
    """Thread-safe ``CodeView`` that marshals terminal events onto the UI."""

    def __init__(self, app: SageCodeApp) -> None:
        self._app = app

    def _call(self, method: Callable[..., None], *args: Any) -> None:
        if self._app.quitting:
            return
        try:
            self._app.call_from_thread(method, *args)
        except Exception:
            log.debug("code TUI dropped a late UI update", exc_info=True)

    def message(self, role: str, content: str) -> None:
        self._call(self._app.ui_message, role, content)

    def clear(self) -> None:
        self._call(self._app.ui_clear)

    def notice(self, text: str, tone: str = "muted") -> None:
        self._call(self._app.ui_notice, text, tone)

    def panel(self, title: str, lines: list[str], tone: str = "gold") -> None:
        self._call(self._app.ui_panel, title, list(lines), tone)

    def error(self, title: str, text: str) -> None:
        self._call(self._app.ui_error, title, text)

    def working(self) -> None:
        self._call(self._app.ui_working)

    def progress(self, text: str) -> None:
        self._call(self._app.ui_progress, text)

    def result(self, result: DelegationResult) -> None:
        self._call(self._app.ui_result, result)

    def approval(self, pending: PendingApproval) -> str:
        app = self._app
        if app.quitting:
            raise KeyboardInterrupt
        outcome: dict[str, bool] = {"approved": False}
        done = threading.Event()

        def on_dismiss(value: bool | None) -> None:
            outcome["approved"] = bool(value)
            done.set()

        def show() -> None:
            app.push_screen(ApprovalScreen(pending), on_dismiss)

        try:
            app.call_from_thread(show)
        except Exception as exc:
            raise KeyboardInterrupt from exc
        while not done.wait(0.1):
            if app.quitting or not app.is_running:
                raise KeyboardInterrupt
        return "y" if outcome["approved"] else "n"


class SageCodeApp(App[int]):
    """Full-screen Observatory coding terminal over ``CodeTerminal``."""

    TITLE = "Great Sage · Code Observatory"
    CSS = APP_CSS
    BINDINGS = [
        Binding("ctrl+c", "cancel_or_quit", "Cancel / quit", show=False, priority=True),
    ]

    def __init__(
        self,
        runtime: Any,
        *,
        workspace: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        resume: str | None = None,
        color: bool = True,
    ) -> None:
        super().__init__()
        self.register_theme(SAGE_THEME)
        self.theme = SAGE_THEME.name
        self._runtime = runtime
        self._busy = False
        self._busy_since: float | None = None
        self._cancelling = False
        self._quitting = False
        self._fresh_home = False
        self._follow = True
        self._wide_logo: bool | None = None
        self._working: WorkingLine | None = None
        self._history: list[str] = []
        self._history_index = 0
        self._input_queue: queue.Queue[str | None] = queue.Queue()
        self._terminal_thread: threading.Thread | None = None
        self._terminal_error: BaseException | None = None
        self._snapshot: dict[str, str] = {}
        self._timer: Timer | None = None
        self._force_timer: Timer | None = None
        self._view = TextualCodeView(self)
        self._terminal = CodeTerminal(
            runtime,
            workspace=workspace,
            provider=provider,
            model=model,
            resume=resume,
            color=color,
            input_func=self._ask_from_worker,
            output_func=self._fallback_output,
            store=None,
            view=self._view,
        )

    # --- public surface for the CLI/tests --------------------------------

    @property
    def terminal(self) -> CodeTerminal:
        return self._terminal

    @property
    def terminal_error(self) -> BaseException | None:
        return self._terminal_error

    @property
    def quitting(self) -> bool:
        return self._quitting

    def shutdown_worker(self) -> None:
        """Ensure the terminal worker stops and its session store closes."""
        self._quitting = True
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
        self._input_queue.put(None)
        self._terminal.request_cancel()
        thread = self._terminal_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)

    # --- layout ----------------------------------------------------------

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static(id="brand", markup=False)
            yield Static(id="status", markup=False)
        with ContentSwitcher(initial="home", id="switcher"):
            with Vertical(id="home"):
                with Vertical(id="home-inner"):
                    yield Static(logo_text(True), id="logo", markup=False)
                    yield Static(
                        Text("C O D E   O B S E R V A T O R Y", style=f"bold {GOLD}"),
                        id="subtitle",
                        markup=False,
                    )
                    yield Static(
                        Text(
                            "Local-first coding. Every action is checked by policy before it runs.",
                            style=MUTED,
                        ),
                        id="tagline",
                        markup=False,
                    )
                    yield Static(
                        Text("Try asking", style=FAINT),
                        id="try-label",
                        markup=False,
                    )
                    with Vertical(id="examples"):
                        for example in HOME_EXAMPLES:
                            yield ExamplePrompt(example)
            with VerticalScroll(id="transcript"):
                pass
        with Vertical(id="composer"):
            yield SageInput(placeholder=_PLACEHOLDER_READY, id="prompt")
            yield Static(id="prompt-meta", markup=False)
        with Horizontal(id="bottom"):
            yield Static(id="hint", markup=False)
            yield Static(Text("policy gates active", style=FAINT), id="gate", markup=False)

    def on_mount(self) -> None:
        self._snapshot = self._terminal.status_snapshot()
        self._update_logo()
        self._update_header()
        self._update_composer_meta()
        self._update_hint()
        self._set_input_enabled(False)
        self._timer = self.set_interval(0.5, self._tick)
        self._terminal_thread = threading.Thread(
            target=self._run_terminal,
            name="greatsage-code-terminal",
            daemon=True,
        )
        self._terminal_thread.start()

    # --- worker bridge ---------------------------------------------------

    def _run_terminal(self) -> None:
        try:
            self._terminal.run()
        except BaseException as exc:
            self._terminal_error = exc
        finally:
            try:
                self.call_from_thread(self._terminal_finished)
            except Exception:
                pass

    def _terminal_finished(self) -> None:
        self._quitting = True
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
        self._stop_working()
        self.exit()

    def _ask_from_worker(self, prompt: str) -> str:
        if self._quitting:
            raise EOFError
        try:
            self.call_from_thread(self._prompt_ready)
        except Exception as exc:
            raise EOFError from exc
        line = self._input_queue.get()
        if line is None:
            raise EOFError
        return line

    def _fallback_output(self, text: str) -> None:
        if not self._quitting:
            self._view._call(self._fallback_ui, text)

    def _fallback_ui(self, text: str) -> None:
        if self._quitting:
            return
        self._fresh_home = False
        self._switch_chat()
        self._mount_widget(RawBlock(text))

    # --- structured view methods (UI thread) -----------------------------

    def ui_message(self, role: str, content: str) -> None:
        if self._quitting:
            return
        self._fresh_home = False
        self._switch_chat()
        widget: Any
        if role == "assistant":
            widget = AssistantMessage(content)
        elif role == "user":
            widget = UserMessage(content)
        else:
            widget = NoticeLine(content, "warn" if role == "notice" else "muted")
        self._mount_widget(widget)

    def ui_clear(self) -> None:
        if self._quitting:
            return
        self._stop_working()
        transcript = self.query_one("#transcript", VerticalScroll)
        for child in list(transcript.children):
            child.remove()
        self._follow = True
        self._fresh_home = True
        self._switch_home()

    def ui_notice(self, text: str, tone: str = "muted") -> None:
        if self._quitting:
            return
        if self._fresh_home:
            self._fresh_home = False
            severity: Any = "information"
            if tone in ("warn", "gold"):
                severity = "warning"
            elif tone == "danger":
                severity = "error"
            self.notify(
                clean_terminal_text(text),
                timeout=4,
                severity=severity,
                markup=False,
            )
            return
        self._switch_chat()
        self._mount_widget(NoticeLine(text, tone))

    def ui_panel(self, title: str, lines: list[str], tone: str = "gold") -> None:
        if self._quitting:
            return
        self._fresh_home = False
        self._switch_chat()
        self._mount_widget(PanelBlock(title, lines, tone))

    def ui_error(self, title: str, text: str) -> None:
        if self._quitting:
            return
        self._fresh_home = False
        self._switch_chat()
        self._mount_widget(PanelBlock(title, text.splitlines() or [text], "danger"))

    def ui_working(self) -> None:
        if self._quitting:
            return
        self._fresh_home = False
        self._switch_chat()
        self._stop_working()
        working = WorkingLine()
        self._working = working
        self._mount_widget(working)

    def ui_progress(self, text: str) -> None:
        if self._quitting:
            return
        cleaned = " ".join(clean_terminal_text(text).split())
        if not cleaned:
            return
        self._switch_chat()
        self._mount_widget(ProgressLine(cleaned))

    def ui_result(self, result: DelegationResult) -> None:
        if self._quitting:
            return
        self._stop_working()
        self._switch_chat()
        self._mount_widget(ResultLine(result))

    # --- transcript plumbing ---------------------------------------------

    def _switch_chat(self) -> bool:
        switcher = self.query_one("#switcher", ContentSwitcher)
        if switcher.current == "transcript":
            return False
        switcher.current = "transcript"
        return True

    def _switch_home(self) -> None:
        switcher = self.query_one("#switcher", ContentSwitcher)
        switcher.current = "home"

    def _mount_widget(self, widget: Any, *, force_scroll: bool = False) -> None:
        transcript = self.query_one("#transcript", VerticalScroll)
        switched = self._switch_chat()
        follow = (
            force_scroll
            or switched
            or transcript.is_vertical_scroll_end
            or transcript.max_scroll_y <= 0
        )
        transcript.mount(widget)
        self._follow = follow
        if follow:
            self.call_after_refresh(self.scroll_to_end)
            self.set_timer(0.06, self.scroll_to_end)

    def scroll_to_end(self) -> None:
        if self._quitting or not self._follow:
            return
        try:
            transcript = self.query_one("#transcript", VerticalScroll)
            transcript.scroll_end(animate=False)
        except Exception:
            return

    def _stop_working(self) -> None:
        working = self._working
        self._working = None
        if working is None:
            return
        working.stop()
        try:
            working.remove()
        except Exception:
            pass

    # --- submission / history --------------------------------------------

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        if self._busy or self._quitting:
            return
        line = event.value.strip()
        if not line:
            return
        prompt = self.query_one("#prompt", SageInput)
        prompt.value = ""
        self._submit_line(line)

    def _submit_line(self, line: str) -> None:
        if self._busy or self._quitting:
            return
        self._history.append(line)
        self._history_index = len(self._history)
        if not line.startswith("/"):
            self._fresh_home = False
            self._switch_chat()
            self._mount_widget(UserMessage(line), force_scroll=True)
        self._busy = True
        self._busy_since = time.monotonic()
        self._cancelling = False
        self._set_input_enabled(False)
        self._update_header()
        self._update_hint()
        self._input_queue.put(line)

    def history_previous(self, widget: Any) -> None:
        if not self._history:
            return
        if self._history_index > len(self._history):
            self._history_index = len(self._history)
        self._history_index = max(0, self._history_index - 1)
        widget.value = self._history[self._history_index]
        widget.cursor_position = len(widget.value)

    def history_next(self, widget: Any) -> None:
        if not self._history:
            return
        if self._history_index < len(self._history) - 1:
            self._history_index += 1
            widget.value = self._history[self._history_index]
            widget.cursor_position = len(widget.value)
        else:
            self._history_index = len(self._history)
            widget.value = ""

    def on_example_prompt_selected(self, message: ExamplePrompt.Selected) -> None:
        if self._busy or self._quitting:
            return
        prompt = self.query_one("#prompt", SageInput)
        prompt.value = message.prompt
        prompt.cursor_position = len(message.prompt)
        prompt.focus()

    # --- prompt-ready / status -------------------------------------------

    def _prompt_ready(self) -> None:
        if self._quitting:
            return
        self._busy = False
        self._busy_since = None
        self._cancelling = False
        self._stop_working()
        self._refresh_ui()
        self._set_input_enabled(True)

    def _refresh_ui(self) -> None:
        self._snapshot = self._terminal.status_snapshot()
        self._update_header()
        self._update_composer_meta()
        self._update_hint()

    def _tick(self) -> None:
        if self._quitting:
            return
        self._update_logo()
        self._refresh_ui()

    def _update_logo(self) -> None:
        wide = int(self.size.width or 80) >= 62
        if wide == self._wide_logo:
            return
        self._wide_logo = wide
        self.query_one("#logo", Static).update(logo_text(wide))

    def _update_header(self) -> None:
        snapshot = self._snapshot or self._terminal.status_snapshot()
        width = max(40, int(self.size.width or 80))
        status = Text()
        if self._quitting:
            status.append("○ closing", style=f"bold {FAINT}")
        elif self._busy:
            elapsed = int(
                max(0.0, time.monotonic() - (self._busy_since or time.monotonic()))
            )
            if self._cancelling:
                status.append("◇ cancelling…", style=f"bold {AMBER}")
            else:
                status.append(f"◇ working {elapsed}s", style=f"bold {AMBER}")
        else:
            state = snapshot.get("provider_state") or "unknown"
            color = SAGE if state == "ready" else AMBER
            status.append(f"● {state}", style=f"bold {color}")
        if width >= 64:
            status.append(f"  {snapshot.get('session', '')}", style=FAINT)

        brand = Text()
        brand.append("✦ ", style=f"bold {GOLD}")
        brand.append("GREAT SAGE", style=f"bold {SAGE}")
        brand.append("  # ", style=f"bold {SAGE}")
        workspace = snapshot.get("workspace", "")
        name = (
            (Path(workspace).name or workspace) if workspace else "(no workspace)"
        )
        display = _display_path(workspace) if workspace else ""
        available = max(12, width - len(status.plain) - 2)
        base_len = len(brand.plain)
        full_len = base_len + len(name)
        if display and display != name:
            full_len += len(display) + 2
        if full_len <= available:
            brand.append(name, style=f"bold {TEXT}")
            if display and display != name:
                brand.append("  " + display, style=FAINT)
        elif base_len + len(name) <= available:
            brand.append(name, style=f"bold {TEXT}")
        else:
            brand.append(
                _shorten_plain(name, max(4, available - base_len)),
                style=f"bold {TEXT}",
            )
        self.query_one("#brand", Static).update(brand)
        self.query_one("#status", Static).update(status)

    def _update_composer_meta(self) -> None:
        snapshot = self._snapshot or self._terminal.status_snapshot()
        width = max(40, int(self.size.width or 80))
        provider = snapshot.get("provider", "provider")
        state = snapshot.get("provider_state", "unknown")
        model = snapshot.get("model", "(provider default)")
        prefix_len = len("Sage") + 2 + len(provider) + 3 + len(state) + 8
        allowed = max(8, width - 4 - prefix_len)
        meta = Text()
        meta.append("Sage", style=f"bold {SAGE}")
        meta.append(f"  {provider} · {state}", style=MUTED)
        meta.append("   model ", style=FAINT)
        meta.append(
            _shorten_plain(model, allowed),
            style=TEXT if model != "(provider default)" else MUTED,
        )
        self.query_one("#prompt-meta", Static).update(meta)

    def _update_hint(self) -> None:
        hint = Text()
        if self._busy:
            if self._cancelling:
                hint.append("Cancelling — waiting for OpenCode…", style=AMBER)
            else:
                hint.append("Sage is working", style=AMBER)
                hint.append("  ·  Ctrl+C cancel", style=MUTED)
        else:
            hint.append("/help", style=TEXT)
            hint.append(" commands  ·  ", style=FAINT)
            hint.append("Ctrl+P", style=TEXT)
            hint.append(" palette  ·  ", style=FAINT)
            hint.append("Enter", style=TEXT)
            hint.append(" send", style=FAINT)
        self.query_one("#hint", Static).update(hint)

    def _set_input_enabled(self, enabled: bool) -> None:
        prompt = self.query_one("#prompt", SageInput)
        composer = self.query_one("#composer", Vertical)
        prompt.disabled = not enabled
        prompt.placeholder = _PLACEHOLDER_READY if enabled else _PLACEHOLDER_BUSY
        if enabled:
            composer.remove_class("busy")
            prompt.focus()
        else:
            composer.add_class("busy")

    # --- cancellation / quit ---------------------------------------------

    def action_cancel_or_quit(self) -> None:
        screen = self.screen
        if isinstance(screen, ApprovalScreen):
            self._cancelling = True
            self._terminal.request_cancel()
            screen.dismiss(False)
            return
        if self._copy_selection(screen):
            return
        if self._busy:
            self._cancelling = True
            self._terminal.request_cancel()
            self._update_header()
            self._update_hint()
            return
        self._begin_quit()

    def _copy_selection(self, screen: Screen) -> int:
        """Copy selected transcript or prompt text; return characters copied."""
        selected = ""
        try:
            selected = screen.get_selected_text() or ""
        except Exception:
            selected = ""
        if selected:
            # Clear the highlight so the next Ctrl+C cancels or quits.
            try:
                screen.clear_selection()
            except Exception:
                pass
        else:
            candidate = getattr(self.focused, "selected_text", None)
            if isinstance(candidate, str):
                selected = candidate
        if not selected:
            return 0
        self.copy_to_clipboard(selected)
        message = f"Copied {len(selected)} character(s)"
        if self._busy:
            message += " · Ctrl+C again to cancel"
        self.notify(message, timeout=2, markup=False)
        return len(selected)

    async def action_quit(self) -> None:
        self._begin_quit()

    def _begin_quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._terminal.request_cancel()
        self._input_queue.put(None)
        screen = self.screen
        if isinstance(screen, ApprovalScreen):
            screen.dismiss(False)
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
        thread = self._terminal_thread
        if thread is None or not thread.is_alive():
            self.exit()
            return
        self._force_timer = self.set_timer(3.0, self._force_exit)

    def _force_exit(self) -> None:
        self.exit()

    # --- command palette -------------------------------------------------

    def get_system_commands(self, screen: Screen) -> Iterable[SystemCommand]:
        yield from super().get_system_commands(screen)
        for title, help_text, command in _PALETTE_COMMANDS:
            yield SystemCommand(
                title,
                help_text,
                lambda command=command: self._run_palette_command(command),
            )

    def _run_palette_command(self, command: str) -> None:
        if self._busy or self._quitting:
            return
        self._submit_line(command)


def run_code_tui(
    runtime: Any,
    *,
    workspace: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    resume: str | None = None,
    color: bool = True,
) -> int:
    """Run the full-screen Textual code UI and restore the terminal after."""
    app = SageCodeApp(
        runtime,
        workspace=workspace,
        provider=provider,
        model=model,
        resume=resume,
        color=color,
    )
    try:
        app.run()
    finally:
        app.shutdown_worker()
    if app.terminal_error is not None:
        raise app.terminal_error
    print(app.terminal.farewell_text())
    return 0
