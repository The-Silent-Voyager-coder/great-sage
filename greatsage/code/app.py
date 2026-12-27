"""Full-screen Textual UI for the interactive code terminal (v3 — OpenCode v2.6.7 parity).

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
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rich.text import Text
from textual import events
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
    DEFAULT_THEME_ID,
    DEFAULT_VARIANTS,
    HOME_EXAMPLES,
    ActivityGroup,
    ApprovalScreen,
    AssistantMessage,
    ComposerMetaBar,
    ContextSidebar,
    ExamplePrompt,
    NoticeLine,
    PanelBlock,
    RawBlock,
    ResultLine,
    SageInput,
    SessionTabAction,
    SessionTabButton,
    SessionTabClose,
    SlashCommandItem,
    UserMessage,
    WorkingLine,
    compact_tokens,
    context_ring,
    logo_text,
    theme_palette,
)
from greatsage.delegation.models import DelegationResult

log = logging.getLogger("greatsage.code.app")

SAGE_VERSION = "0.8.0"
_DEFAULT_CONTEXT_LIMIT = 200_000
_CLOSED_TAB_STACK_MAX = 25
_SIDEBAR_AUTO_DOCK_WIDTH = 120
_LEADER_TIMEOUT_S = 2.0

NORD_THEME = Theme(
    name="nord",
    primary="#88C0D0",
    secondary="#D08770",
    accent="#88C0D0",
    foreground="#ECEFF4",
    background="#2E3440",
    surface="#333A47",
    panel="#3A4250",
    success="#A3BE8C",
    warning="#D08770",
    error="#BF616A",
    dark=True,
)

OBSERVATORY_THEME = Theme(
    name="observatory-night",
    primary="#64D2A4",
    secondary="#F0B35B",
    accent="#F0B35B",
    foreground="#DCE7F2",
    background="#0B1118",
    surface="#0F1720",
    panel="#141D27",
    success="#64D2A4",
    warning="#F0B35B",
    error="#F06A6A",
    dark=True,
)

# Backwards-compatible aliases kept for any external import/test.
OPENCODE_THEME = NORD_THEME
SAGE_THEME = NORD_THEME

_THEME_ORDER: tuple[str, ...] = ("nord", "observatory-night")

_PLAN_ENVELOPE = (
    "[PLAN MODE — read-only planning only. Do not edit files, create files, "
    "or execute destructive commands. Inspect the workspace if needed and "
    "return a clear step-by-step plan. If asked to implement changes, tell "
    "the user to press Shift+Tab to switch back to Build mode.]\n\n"
)

_PALETTE_COMMANDS: tuple[tuple[str, str, str], ...] = (
    ("Code: help", "List the code-terminal slash commands", "/help"),
    ("Code: status", "Show session, provider, model, limits, and history state", "/status"),
    ("Code: new session", "Start a new local coding session in this tab", "/new"),
    ("Code: saved sessions", "List local saved sessions", "/sessions"),
    ("Code: resume latest", "Resume the most recent saved session", "/resume"),
    ("Code: last diff", "Show the last delegated diff", "/diff"),
    ("Code: providers", "Show delegation providers", "/provider"),
    ("Code: model", "Show or switch the model selector", "/model"),
    ("Code: workspace", "Show the workspace and path limits", "/workspace"),
)

_SLASH_SUGGESTIONS: tuple[tuple[str, str], ...] = (
    ("/help", "List slash commands"),
    ("/status", "Session, provider, model, and policy limits"),
    ("/new", "Reset this tab to a new session"),
    ("/sessions", "List saved sessions"),
    ("/resume", "Resume a saved session (latest if ID omitted)"),
    ("/provider", "Show or switch delegation provider"),
    ("/model", "Show or switch model selector"),
    ("/variants", "Cycle effort / variant (default, low, high, max)"),
    ("/workspace", "Show or change workspace directory"),
    ("/diff", "Show the last delegated diff"),
    ("/quit", "Exit the Observatory"),
)

_PLACEHOLDER_READY = 'Ask anything… "Fix a TODO in the codebase"'
_PLACEHOLDER_PLAN = 'Describe what to plan… "Outline a safe refactor"'
_PLACEHOLDER_BUSY = "Working — Esc or Ctrl+C to cancel"

APP_CSS = """
/* === OpenCode v2.6.7 Nord Theme (Default) === */
Screen {
    background: #2E3440;
    color: #ECEFF4;
}
#topbar {
    display: none;
    height: 1;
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
#session-tabs {
    height: 1;
    background: #292E39;
    padding: 0 2;
}
#tabs-scroll {
    layout: horizontal;
    width: auto;
    max-width: 72%;
    height: 1;
    overflow-x: hidden;
}
.session-tab {
    width: auto;
    height: 1;
    padding: 0 1 0 2;
    background: transparent;
    color: #B2B6BE;
}
.session-tab:hover {
    background: #333A47;
    color: #ECEFF4;
}
.session-tab.active {
    background: #3A4250;
    color: #ECEFF4;
}
.session-tab-close {
    width: auto;
    height: 1;
    padding: 0 1 0 0;
    margin-right: 1;
    background: transparent;
    color: #8B95A7;
}
.session-tab-close:hover {
    color: #BF616A;
    background: #333A47;
}
.session-tab-close.active {
    background: #3A4250;
    color: #B2B6BE;
}
.session-tab-close.active:hover {
    color: #BF616A;
}
#tab-new {
    width: auto;
    height: 1;
    background: transparent;
    color: #B2B6BE;
    padding: 0 2;
}
#tab-new:hover {
    background: #3A4250;
    color: #ECEFF4;
}
#tab-spacer {
    width: 1fr;
    height: 1;
}
#tab-theme, #tab-sidebar-toggle {
    width: auto;
    height: 1;
    background: transparent;
    color: #8B95A7;
    padding: 0 1;
}
#tab-theme:hover, #tab-sidebar-toggle:hover {
    background: #333A47;
    color: #ECEFF4;
}
#main-stage {
    height: 1fr;
    background: #2E3440;
}
#switcher {
    height: 1fr;
}
#home {
    height: 1fr;
    align: center bottom;
    padding: 1 3 1 3;
    background: #2E3440;
}
#home-inner {
    width: 100%;
    max-width: 82;
    height: auto;
    align-horizontal: center;
}
#logo {
    width: 100%;
    height: auto;
    text-align: center;
    margin-bottom: 1;
}
#examples {
    display: none;
    height: auto;
    width: auto;
    align-horizontal: center;
}
.example {
    width: auto;
    height: 1;
    padding: 0 1;
    color: #8B95A7;
}
.example:hover {
    color: #ECEFF4;
    background: #333A47;
}
#workspace-pane {
    height: 1fr;
    background: #2E3440;
}
#transcript {
    width: 1fr;
    height: 1fr;
    padding: 1 3;
    background: #2E3440;
    align-horizontal: center;
}
.transcript-item {
    width: 100%;
    max-width: 104;
    height: auto;
}
.user-message {
    width: 100%;
    max-width: 104;
    background: #333A47;
    border-left: thick #88C0D0;
    padding: 1 2;
    margin: 1 0 0 0;
    color: #ECEFF4;
}
.user-message.mode-plan {
    border-left: thick #D08770;
}
.assistant-message {
    margin: 1 0 0 0;
    padding: 0 1;
    background: transparent;
    color: #ECEFF4;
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
.activity-group {
    margin: 1 0 0 0;
    padding: 0 1;
}
.activity-header {
    height: 1;
    padding: 0 1;
    background: transparent;
}
.activity-header:hover {
    background: #333A47;
}
.activity-body {
    height: auto;
    padding: 0 0 0 2;
    border-left: tall #434C5E;
}
.activity-body.collapsed {
    display: none;
}
.panel {
    margin: 1 0 0 0;
    padding: 0 2;
    background: #333A47;
    border: round #434C5E;
}
.panel.tone-gold {
    border: round #D08770;
}
.panel.tone-sage {
    border: round #A3BE8C;
}
.panel.tone-warn {
    border: round #D08770;
}
.panel.tone-danger {
    border: round #BF616A;
}
#context-sidebar {
    width: 42;
    height: 1fr;
    background: #333A47;
    border-left: solid #434C5E;
    padding: 1 2;
}
#context-sidebar.hidden {
    display: none;
}
#sb-session {
    height: auto;
    margin-bottom: 1;
}
.sb-section {
    height: auto;
    margin-top: 1;
    padding-top: 1;
    border-top: solid #434C5E;
}
.sb-section.hidden {
    display: none;
}
#sb-spacer {
    height: 1fr;
}
#sb-footer {
    height: 1;
}
#slash-popup {
    height: auto;
    max-height: 11;
    background: #333A47;
    border: solid #434C5E;
    margin: 0 3;
    padding: 0 1;
}
#slash-popup.hidden {
    display: none;
}
.slash-item {
    height: 1;
    padding: 0 1;
    color: #B2B6BE;
}
.slash-item:hover {
    background: #3A4250;
    color: #ECEFF4;
}
.slash-item.active {
    background: #474E5E;
    color: #ECEFF4;
}
#composer-wrap {
    height: auto;
    background: #2E3440;
    padding: 0 3 1 3;
    align-horizontal: center;
}
#composer-wrap.home-mode {
    padding: 0 3;
}
#composer {
    width: 100%;
    max-width: 104;
    height: auto;
    min-height: 4;
    background: #3A4250;
    border-left: thick #88C0D0;
    padding: 0 1;
}
#composer-wrap.home-mode #composer {
    max-width: 78;
}
#composer.mode-plan {
    border-left: thick #D08770;
}
#composer.busy {
    border-left: thick #D08770;
}
#prompt {
    height: 1;
    margin-top: 1;
    background: #3A4250;
    border: none;
    padding: 0 1;
    color: #ECEFF4;
}
#prompt:focus {
    background: #3A4250;
    border: none;
}
#composer-footer {
    layout: horizontal;
    height: 1;
    background: #3A4250;
    padding: 0 1;
}
#prompt-meta {
    width: 1fr;
    height: 1;
    background: #3A4250;
    color: #B2B6BE;
}
#context-ring {
    width: auto;
    height: 1;
    background: #3A4250;
}
#home-hints {
    display: none;
    width: 100%;
    max-width: 78;
    height: 1;
    margin-top: 1;
    padding: 0 1;
}
#composer-wrap.home-mode #home-hints {
    display: block;
    layout: horizontal;
}
#home-cwd {
    width: auto;
    height: 1;
}
#home-keys-spacer {
    width: 1fr;
    height: 1;
}
#home-keys {
    width: auto;
    height: 1;
}
#home-spacer {
    height: 1fr;
    background: #2E3440;
}
#home-spacer.hidden {
    display: none;
}
#bottom {
    height: 1;
    background: #292E39;
    padding: 0 2;
}
#hint {
    width: 1fr;
    height: 1;
}
#gate {
    width: auto;
    height: 1;
}

/* === Theme 2: Observatory Night (Great Sage Web Control Plane) === */
Screen.theme-observatory {
    background: #0B1118;
    color: #DCE7F2;
}
Screen.theme-observatory #session-tabs,
Screen.theme-observatory #bottom {
    background: #0F1923;
}
Screen.theme-observatory .session-tab {
    color: #91A6BB;
}
Screen.theme-observatory .session-tab:hover,
Screen.theme-observatory #tab-new:hover,
Screen.theme-observatory #tab-theme:hover,
Screen.theme-observatory #tab-sidebar-toggle:hover {
    background: #141D27;
    color: #DCE7F2;
}
Screen.theme-observatory .session-tab.active,
Screen.theme-observatory .session-tab-close.active {
    background: #1A2633;
    color: #DCE7F2;
}
Screen.theme-observatory #tab-theme,
Screen.theme-observatory #tab-sidebar-toggle {
    color: #5E7388;
}
Screen.theme-observatory #main-stage,
Screen.theme-observatory #home,
Screen.theme-observatory #workspace-pane,
Screen.theme-observatory #transcript,
Screen.theme-observatory #composer-wrap,
Screen.theme-observatory #home-spacer {
    background: #0B1118;
}
Screen.theme-observatory .user-message {
    background: #141D27;
    border-left: thick #64D2A4;
    color: #DCE7F2;
}
Screen.theme-observatory .user-message.mode-plan {
    border-left: thick #F0B35B;
}
Screen.theme-observatory .assistant-message {
    color: #DCE7F2;
}
Screen.theme-observatory .activity-header:hover {
    background: #141D27;
}
Screen.theme-observatory .activity-body {
    border-left: tall #2A3A4B;
}
Screen.theme-observatory .panel {
    background: #0F1720;
    border: round #2A3A4B;
}
Screen.theme-observatory .panel.tone-gold {
    border: round #F0B35B;
}
Screen.theme-observatory .panel.tone-sage {
    border: round #64D2A4;
}
Screen.theme-observatory .panel.tone-warn {
    border: round #F0B35B;
}
Screen.theme-observatory .panel.tone-danger {
    border: round #F06A6A;
}
Screen.theme-observatory #context-sidebar {
    background: #0F1720;
    border-left: solid #2A3A4B;
}
Screen.theme-observatory .sb-section {
    border-top: solid #2A3A4B;
}
Screen.theme-observatory #slash-popup {
    background: #141D27;
    border: solid #2A3A4B;
}
Screen.theme-observatory .slash-item {
    color: #91A6BB;
}
Screen.theme-observatory .slash-item:hover {
    background: #1A2633;
    color: #DCE7F2;
}
Screen.theme-observatory .slash-item.active {
    background: #223041;
    color: #DCE7F2;
}
Screen.theme-observatory #composer {
    background: #141D27;
    border-left: thick #64D2A4;
}
Screen.theme-observatory #composer.mode-plan,
Screen.theme-observatory #composer.busy {
    border-left: thick #F0B35B;
}
Screen.theme-observatory #prompt,
Screen.theme-observatory #prompt:focus,
Screen.theme-observatory #composer-footer,
Screen.theme-observatory #prompt-meta,
Screen.theme-observatory #context-ring {
    background: #141D27;
    color: #DCE7F2;
}

/* === Approval Modal === */
ApprovalScreen {
    align: center middle;
    background: #000000 72%;
}
#approval-card {
    width: 72;
    max-width: 94%;
    height: auto;
    max-height: 90%;
    background: #333A47;
    border: round #D08770;
    padding: 1 2;
}
#approval-card.risk-high {
    border: round #BF616A;
}
ApprovalScreen.theme-observatory #approval-card {
    background: #141D27;
    border: round #F0B35B;
}
ApprovalScreen.theme-observatory #approval-card.risk-high {
    border: round #F06A6A;
}
ApprovalScreen.theme-observatory #approval-buttons Button {
    background: #1A2633;
    color: #DCE7F2;
}
ApprovalScreen.theme-observatory #approval-approve {
    background: #F0B35B;
    color: #0B1118;
}
#approval-title {
    height: auto;
}
.approval-plan-warn {
    height: auto;
    margin-bottom: 1;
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
    background: #434C5E;
    color: #ECEFF4;
}
#approval-buttons Button:hover {
    background: #4C566A;
}
#approval-approve {
    background: #88C0D0;
    color: #2E3440;
    text-style: bold;
}
#approval-approve:hover {
    background: #9CCBD8;
}
.approval-hint {
    height: auto;
    margin-top: 1;
}
"""


@dataclass
class _TranscriptRecord:
    """Replayable presentation record so tab switches restore exact widgets."""

    kind: str
    payload: dict[str, Any]


@dataclass
class _SessionTab:
    """Per-tab UI state kept alive in memory across multi-tab switching."""

    tab_id: str
    session_id: str
    title: str = "New session"
    mode: str = "build"
    variant: str = "default"
    draft_text: str = ""
    workspace: str = ""
    provider: str = ""
    model: str = ""
    has_messages: bool = False
    turn_count: int = 0
    message_count: int = 0
    approx_chars: int = 0
    last_reply_chars: int = 0
    diff_available: bool = False
    unread: bool = False
    attention: bool = False
    records: list[_TranscriptRecord] = field(default_factory=list)


@dataclass
class _ClosedTabEntry:
    """Entry inside the 25-item closed-tab reopen stack (``Ctrl+Shift+T``)."""

    tab: _SessionTab
    index: int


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


def _tab_title_from_prompt(prompt: str) -> str:
    cleaned = " ".join(clean_terminal_text(prompt).split())
    if not cleaned:
        return "New session"
    return cleaned if len(cleaned) <= 24 else cleaned[:23] + "…"


def _estimate_tokens(chars: int) -> int:
    return max(0, round(chars / 4))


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
            app.push_screen(
                ApprovalScreen(
                    pending,
                    plan_mode=(app.active_mode == "plan"),
                    theme_id=app.active_theme_id,
                ),
                on_dismiss,
            )

        try:
            app.call_from_thread(show)
        except Exception as exc:
            raise KeyboardInterrupt from exc
        while not done.wait(0.1):
            if app.quitting or not app.is_running:
                raise KeyboardInterrupt
        return "y" if outcome["approved"] else "n"


class SageCodeApp(App[int]):
    """OpenCode v2.6.7-faithful coding terminal over ``CodeTerminal``."""

    TITLE = "Great Sage · Code"
    CSS = APP_CSS
    BINDINGS = [
        Binding("ctrl+c", "cancel_or_quit", "Cancel / quit", show=False, priority=True),
        Binding("ctrl+x", "arm_leader", "Leader key", show=False, priority=True),
        Binding("ctrl+t", "cycle_variant", "Cycle variant", show=False, priority=True),
        Binding("ctrl+n", "new_tab", "New session tab", show=False),
        Binding("ctrl+shift+t", "reopen_closed_tab", "Reopen closed tab", show=False),
        Binding("ctrl+b", "toggle_sidebar", "Toggle sidebar", show=False),
        Binding("ctrl+tab", "next_tab", "Next tab", show=False),
        Binding("ctrl+shift+tab", "prev_tab", "Previous tab", show=False),
        Binding("alt+down", "next_tab", "Next tab", show=False),
        Binding("alt+up", "prev_tab", "Previous tab", show=False),
        Binding("ctrl+1", "select_tab_index(0)", "Tab 1", show=False),
        Binding("ctrl+2", "select_tab_index(1)", "Tab 2", show=False),
        Binding("ctrl+3", "select_tab_index(2)", "Tab 3", show=False),
        Binding("ctrl+4", "select_tab_index(3)", "Tab 4", show=False),
        Binding("ctrl+5", "select_tab_index(4)", "Tab 5", show=False),
        Binding("ctrl+6", "select_tab_index(5)", "Tab 6", show=False),
        Binding("ctrl+7", "select_tab_index(6)", "Tab 7", show=False),
        Binding("ctrl+8", "select_tab_index(7)", "Tab 8", show=False),
        Binding("ctrl+9", "select_tab_index(8)", "Tab 9", show=False),
        Binding("ctrl+0", "select_tab_index(9)", "Tab 10", show=False),
        Binding("shift+tab", "toggle_mode", "Build / Plan mode", show=False),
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
        self.register_theme(NORD_THEME)
        self.register_theme(OBSERVATORY_THEME)
        self._theme_id = DEFAULT_THEME_ID
        self.theme = self._theme_id
        self._runtime = runtime
        self._busy = False
        self._busy_since: float | None = None
        self._cancelling = False
        self._quitting = False
        self._fresh_home = False
        self._follow = True
        self._wide_logo: bool | None = None
        self._sidebar_mode = "auto"  # auto | show | hide
        self._leader_armed = False
        self._leader_timer: Timer | None = None
        self._working: WorkingLine | None = None
        self._active_activity: ActivityGroup | None = None
        self._active_activity_record: _TranscriptRecord | None = None
        self._history: list[str] = []
        self._history_index = 0
        self._slash_matches: list[tuple[str, str]] = []
        self._slash_index = 0
        self._input_queue: queue.Queue[str | None] = queue.Queue()
        self._terminal_thread: threading.Thread | None = None
        self._terminal_error: BaseException | None = None
        self._snapshot: dict[str, str] = {}
        self._timer: Timer | None = None
        self._force_timer: Timer | None = None
        self._tabs: list[_SessionTab] = []
        self._tab_history: list[str] = []
        self._closed_tabs: list[_ClosedTabEntry] = []
        self._active_tab_id = ""
        self._suppress_input_draft = False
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

    @property
    def active_theme_id(self) -> str:
        return self._theme_id

    @property
    def active_mode(self) -> str:
        tab = self._current_tab()
        return tab.mode if tab is not None else "build"

    @property
    def active_variant(self) -> str:
        tab = self._current_tab()
        return tab.variant if tab is not None else "default"

    def shutdown_worker(self) -> None:
        """Ensure the terminal worker stops and its session store closes."""
        self._quitting = True
        self._clear_leader()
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

    # --- leader chord handling (Ctrl+X, 2,000 ms timeout) ----------------

    def action_arm_leader(self) -> None:
        self._clear_leader()
        self._leader_armed = True
        self._leader_timer = self.set_timer(_LEADER_TIMEOUT_S, self._clear_leader)
        self._update_hint()

    def _clear_leader(self) -> None:
        self._leader_armed = False
        if self._leader_timer is not None:
            try:
                self._leader_timer.stop()
            except Exception:
                pass
            self._leader_timer = None
        if self.is_mounted:
            try:
                self._update_hint()
            except Exception:
                pass

    def on_key(self, event: events.Key) -> None:
        if not self._leader_armed:
            return
        key = event.key.lower()
        if key in ("ctrl+x",):
            return
        event.stop()
        event.prevent_default()
        self._clear_leader()
        if key == "n":
            self.action_new_tab()
        elif key == "w":
            self.action_close_active_tab()
        elif key == "b":
            self.action_toggle_sidebar()
        elif key == "l":
            self._run_palette_command("/sessions")
        elif key == "m":
            self._run_palette_command("/model")
        elif key == "s":
            self._run_palette_command("/status")
        elif key == "t":
            self.action_toggle_theme()
        elif key == "q":
            self._begin_quit()
        elif key in "123456789":
            self.action_select_tab_index(int(key) - 1)
        elif key == "0":
            self.action_select_tab_index(9)

    # --- tab state helpers -----------------------------------------------

    def _current_tab(self) -> _SessionTab | None:
        for tab in self._tabs:
            if tab.tab_id == self._active_tab_id:
                return tab
        return self._tabs[0] if self._tabs else None

    def _find_tab(self, tab_id: str) -> _SessionTab | None:
        for tab in self._tabs:
            if tab.tab_id == tab_id:
                return tab
        return None

    def _make_tab(
        self,
        *,
        session_id: str,
        workspace: str,
        provider: str,
        model: str,
        mode: str = "build",
        variant: str = "default",
    ) -> _SessionTab:
        return _SessionTab(
            tab_id=f"tab_{uuid.uuid4().hex[:8]}",
            session_id=session_id,
            title="New session",
            mode=mode,
            variant=variant,
            workspace=workspace,
            provider=provider,
            model=model,
        )

    def _record_tab_visit(self, tab_id: str) -> None:
        self._tab_history = [tid for tid in self._tab_history if tid != tab_id]
        self._tab_history.append(tab_id)
        if len(self._tab_history) > 100:
            self._tab_history = self._tab_history[-100:]

    def _sync_current_tab_from_terminal(self) -> None:
        tab = self._current_tab()
        if tab is None:
            return
        snap = self._terminal.status_snapshot()
        tab.session_id = snap.get("session", tab.session_id)
        tab.workspace = snap.get("workspace", tab.workspace)
        tab.provider = snap.get("provider", tab.provider)
        tab.model = snap.get("model", tab.model)
        tab.diff_available = bool(getattr(self._terminal, "_last_diff", None))

    def _apply_tab_to_terminal(self, tab: _SessionTab) -> None:
        """Align the single ``CodeTerminal`` instance with the selected tab."""
        self._terminal._session_id = tab.session_id  # noqa: SLF001
        if tab.workspace:
            try:
                self._terminal._workspace = Path(tab.workspace)  # noqa: SLF001
            except Exception:
                pass
        if tab.provider:
            self._terminal._provider = tab.provider  # noqa: SLF001
        raw_model = tab.model if tab.model and tab.model != "(provider default)" else None
        if raw_model:
            base = raw_model.split("#", 1)[0]
            self._terminal._model = (  # noqa: SLF001
                f"{base}#{tab.variant}" if tab.variant and tab.variant != "default" else base
            )
        else:
            self._terminal._model = None  # noqa: SLF001
        self._terminal._persist_metadata()  # noqa: SLF001

    def _sidebar_is_visible(self) -> bool:
        if self._sidebar_mode == "show":
            return True
        if self._sidebar_mode == "hide":
            return False
        return int(self.size.width or 80) >= _SIDEBAR_AUTO_DOCK_WIDTH

    # --- layout ----------------------------------------------------------

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static(id="brand", markup=False)
            yield Static(id="status", markup=False)
        with Horizontal(id="session-tabs"):
            yield Horizontal(id="tabs-scroll")
            yield SessionTabAction("+ New session", "new", id="tab-new", classes="tab-action")
            yield Static("", id="tab-spacer", markup=False)
            yield SessionTabAction("Theme", "theme", id="tab-theme", classes="tab-action")
            yield SessionTabAction(
                "Sidebar",
                "sidebar",
                id="tab-sidebar-toggle",
                classes="tab-action",
            )
        with Vertical(id="main-stage"):
            with ContentSwitcher(initial="home", id="switcher"):
                with Vertical(id="home"):
                    with Vertical(id="home-inner"):
                        yield Static(logo_text(True, self._theme_id), id="logo", markup=False)
                        with Horizontal(id="examples"):
                            for example in HOME_EXAMPLES:
                                yield ExamplePrompt(example, theme_id=self._theme_id)
                with Horizontal(id="workspace-pane"):
                    yield VerticalScroll(id="transcript")
                    yield ContextSidebar()
            yield Vertical(id="slash-popup", classes="hidden")
            with Vertical(id="composer-wrap", classes="home-mode"):
                with Vertical(id="composer"):
                    yield SageInput(placeholder=_PLACEHOLDER_READY, id="prompt")
                    with Horizontal(id="composer-footer"):
                        yield ComposerMetaBar(id="prompt-meta", markup=False)
                        yield Static(id="context-ring", markup=False)
                with Horizontal(id="home-hints"):
                    yield Static(id="home-cwd", markup=False)
                    yield Static("", id="home-keys-spacer", markup=False)
                    yield Static(id="home-keys", markup=False)
            yield Static("", id="home-spacer", markup=False)
        with Horizontal(id="bottom"):
            yield Static(id="hint", markup=False)
            yield Static(id="gate", markup=False)

    def on_mount(self) -> None:
        self._snapshot = self._terminal.status_snapshot()
        first_tab = self._make_tab(
            session_id=self._snapshot.get("session", f"code_{uuid.uuid4().hex[:16]}"),
            workspace=self._snapshot.get("workspace", ""),
            provider=self._snapshot.get("provider", ""),
            model=self._snapshot.get("model", ""),
        )
        self._tabs = [first_tab]
        self._active_tab_id = first_tab.tab_id
        self._record_tab_visit(first_tab.tab_id)
        self._apply_theme_class()
        self._update_logo(force=True)
        self._render_session_tabs()
        self._update_header()
        self._update_composer_appearance()
        self._update_composer_meta()
        self._update_home_hints()
        self._update_hint()
        self._update_gate()
        self._update_sidebar()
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
        self._clear_leader()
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
        tab = self._current_tab()
        if tab is not None:
            tab.has_messages = True
            tab.records.append(_TranscriptRecord("raw", {"text": text}))
        self._mount_widget(RawBlock(text))

    # --- structured view methods (UI thread) -----------------------------

    def ui_message(self, role: str, content: str) -> None:
        if self._quitting:
            return
        tab = self._current_tab()
        if role == "user" and content.startswith(_PLAN_ENVELOPE):
            content = content[len(_PLAN_ENVELOPE) :]
        self._fresh_home = False
        self._switch_chat()
        mode = tab.mode if tab is not None else "build"
        if tab is not None:
            tab.has_messages = True
            tab.message_count += 1
            tab.approx_chars += len(content or "")
            if role == "assistant":
                tab.turn_count += 1
                tab.last_reply_chars = len(content or "")
            if role == "user" and tab.title == "New session":
                tab.title = _tab_title_from_prompt(content)
                self._render_session_tabs()
            tab.records.append(
                _TranscriptRecord("message", {"role": role, "content": content, "mode": mode})
            )
        if role == "assistant":
            self._finalize_activity()
            widget: Any = AssistantMessage(content)
        elif role == "user":
            widget = UserMessage(content, mode=mode)
        else:
            widget = NoticeLine(
                content,
                "warn" if role == "notice" else "muted",
                theme_id=self._theme_id,
            )
        self._mount_widget(widget)
        self._update_composer_meta()
        self._update_sidebar()

    def ui_clear(self) -> None:
        if self._quitting:
            return
        self._stop_working()
        self._active_activity = None
        self._active_activity_record = None
        tab = self._current_tab()
        if tab is not None:
            tab.has_messages = False
            tab.title = "New session"
            tab.turn_count = 0
            tab.message_count = 0
            tab.approx_chars = 0
            tab.last_reply_chars = 0
            tab.diff_available = False
            tab.records.clear()
        self._sync_current_tab_from_terminal()
        self._clear_transcript_widgets()
        self._follow = True
        self._fresh_home = True
        self._switch_home()
        self._render_session_tabs()
        self._update_composer_meta()
        self._update_sidebar()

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
        tab = self._current_tab()
        if tab is not None:
            tab.has_messages = True
            tab.records.append(_TranscriptRecord("notice", {"text": text, "tone": tone}))
        self._mount_widget(NoticeLine(text, tone, theme_id=self._theme_id))

    def ui_panel(self, title: str, lines: list[str], tone: str = "gold") -> None:
        if self._quitting:
            return
        self._fresh_home = False
        self._switch_chat()
        tab = self._current_tab()
        if tab is not None:
            tab.has_messages = True
            tab.records.append(
                _TranscriptRecord("panel", {"title": title, "lines": list(lines), "tone": tone})
            )
        self._mount_widget(PanelBlock(title, lines, tone, theme_id=self._theme_id))

    def ui_error(self, title: str, text: str) -> None:
        if self._quitting:
            return
        self._finalize_activity()
        self._fresh_home = False
        self._switch_chat()
        lines = text.splitlines() or [text]
        tab = self._current_tab()
        if tab is not None:
            tab.has_messages = True
            tab.records.append(
                _TranscriptRecord("panel", {"title": title, "lines": lines, "tone": "danger"})
            )
        self._mount_widget(PanelBlock(title, lines, "danger", theme_id=self._theme_id))

    def ui_working(self) -> None:
        if self._quitting:
            return
        self._fresh_home = False
        self._switch_chat()
        self._stop_working()
        self._active_activity = None
        self._active_activity_record = None
        working = WorkingLine(mode=self.active_mode, theme_id=self._theme_id)
        self._working = working
        self._mount_widget(working)

    def ui_progress(self, text: str) -> None:
        if self._quitting:
            return
        cleaned = " ".join(clean_terminal_text(text).split())
        if not cleaned:
            return
        self._switch_chat()
        tab = self._current_tab()
        group = self._active_activity
        if group is None:
            group = ActivityGroup(
                start_expanded=False,
                theme_id=self._theme_id,
                mode=self.active_mode,
            )
            self._active_activity = group
            rec = _TranscriptRecord(
                "activity",
                {"steps": [], "mode": self.active_mode, "elapsed_ms": None},
            )
            self._active_activity_record = rec
            if tab is not None:
                tab.has_messages = True
                tab.records.append(rec)
            self._mount_widget(group)
        group.add_step(cleaned)
        if self._active_activity_record is not None:
            self._active_activity_record.payload["steps"].append(cleaned)
        if self._follow:
            self.call_after_refresh(self.scroll_to_end)

    def ui_result(self, result: DelegationResult) -> None:
        if self._quitting:
            return
        self._stop_working()
        elapsed_ms = int(float(getattr(result, "duration_ms", 0.0) or 0.0))
        self._finalize_activity(elapsed_ms=elapsed_ms)
        self._switch_chat()
        self._sync_current_tab_from_terminal()
        snapshot = self._snapshot or self._terminal.status_snapshot()
        mode = self.active_mode
        variant = self.active_variant
        tab = self._current_tab()
        reply_chars = tab.last_reply_chars if tab is not None else 0
        if tab is not None:
            tab.has_messages = True
            tab.records.append(
                _TranscriptRecord(
                    "result",
                    {
                        "state": getattr(getattr(result, "state", None), "value", "unknown"),
                        "files_changed": int(getattr(result, "files_changed", 0) or 0),
                        "permission_requests": int(
                            getattr(result, "permission_requests", 0) or 0
                        ),
                        "duration_ms": float(getattr(result, "duration_ms", 0.0) or 0.0),
                        "provider": snapshot.get("provider", ""),
                        "model": snapshot.get("model", ""),
                        "mode": mode,
                        "variant": variant,
                        "reply_chars": reply_chars,
                    },
                )
            )
        self._mount_widget(
            ResultLine(
                result,
                provider=snapshot.get("provider", ""),
                model=snapshot.get("model", ""),
                mode=mode,
                variant=variant,
                reply_chars=reply_chars,
                theme_id=self._theme_id,
            )
        )
        self._update_composer_meta()
        self._update_sidebar()

    def _finalize_activity(self, *, elapsed_ms: int | None = None) -> None:
        group = self._active_activity
        rec = self._active_activity_record
        self._active_activity = None
        self._active_activity_record = None
        if group is not None:
            group.finalize(elapsed_ms=elapsed_ms)
        if rec is not None and rec.payload.get("elapsed_ms") is None:
            rec.payload["elapsed_ms"] = elapsed_ms if elapsed_ms is not None else 0

    # --- transcript plumbing ---------------------------------------------

    def _clear_transcript_widgets(self) -> None:
        transcript = self.query_one("#transcript", VerticalScroll)
        for child in list(transcript.children):
            child.remove()

    def _replay_tab_records(self, tab: _SessionTab) -> None:
        self._clear_transcript_widgets()
        if not tab.has_messages and not tab.records:
            self._switch_home()
            return
        self._switch_chat()
        transcript = self.query_one("#transcript", VerticalScroll)
        for rec in tab.records:
            kind = rec.kind
            p = rec.payload
            if kind == "message":
                role = p.get("role", "notice")
                content = p.get("content", "")
                mode = p.get("mode", "build")
                if role == "assistant":
                    transcript.mount(AssistantMessage(content))
                elif role == "user":
                    transcript.mount(UserMessage(content, mode=mode))
                else:
                    transcript.mount(
                        NoticeLine(
                            content,
                            "warn" if role == "notice" else "muted",
                            theme_id=self._theme_id,
                        )
                    )
            elif kind == "notice":
                transcript.mount(
                    NoticeLine(
                        p.get("text", ""),
                        p.get("tone", "muted"),
                        theme_id=self._theme_id,
                    )
                )
            elif kind == "panel":
                transcript.mount(
                    PanelBlock(
                        p.get("title", ""),
                        list(p.get("lines", [])),
                        p.get("tone", "gold"),
                        theme_id=self._theme_id,
                    )
                )
            elif kind == "activity":
                grp = ActivityGroup(
                    start_expanded=False,
                    theme_id=self._theme_id,
                    mode=p.get("mode", "build"),
                )
                for step in p.get("steps", []):
                    grp.add_step(step)
                grp.finalize(elapsed_ms=p.get("elapsed_ms", 0))
                transcript.mount(grp)
            elif kind == "result":
                transcript.mount(
                    ResultLine(
                        _ReplayResult(
                            state=p.get("state", "completed"),
                            files_changed=p.get("files_changed", 0),
                            permission_requests=p.get("permission_requests", 0),
                            duration_ms=p.get("duration_ms", 0.0),
                        ),
                        provider=p.get("provider", ""),
                        model=p.get("model", ""),
                        mode=p.get("mode", "build"),
                        variant=p.get("variant", "default"),
                        reply_chars=p.get("reply_chars", 0),
                        theme_id=self._theme_id,
                    )
                )
            elif kind == "raw":
                transcript.mount(RawBlock(p.get("text", "")))
        self.call_after_refresh(self.scroll_to_end)

    def _switch_chat(self) -> bool:
        switcher = self.query_one("#switcher", ContentSwitcher)
        wrap = self.query_one("#composer-wrap", Vertical)
        spacer = self.query_one("#home-spacer", Static)
        wrap.remove_class("home-mode")
        spacer.add_class("hidden")
        if switcher.current == "workspace-pane":
            return False
        switcher.current = "workspace-pane"
        self._update_sidebar_visibility()
        return True

    def _switch_home(self) -> None:
        switcher = self.query_one("#switcher", ContentSwitcher)
        wrap = self.query_one("#composer-wrap", Vertical)
        spacer = self.query_one("#home-spacer", Static)
        wrap.add_class("home-mode")
        spacer.remove_class("hidden")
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

    # --- submission / history / slash autocomplete -----------------------

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "prompt":
            return
        value = event.value
        if not self._suppress_input_draft:
            tab = self._current_tab()
            if tab is not None:
                tab.draft_text = value
        if value.startswith("/") and " " not in value and not self._busy:
            self._show_slash_popup(value.lower())
        else:
            self.hide_slash_popup()

    def _show_slash_popup(self, prefix: str) -> None:
        matches = [(cmd, desc) for cmd, desc in _SLASH_SUGGESTIONS if cmd.startswith(prefix)]
        popup = self.query_one("#slash-popup", Vertical)
        self._slash_matches = matches
        if not matches:
            self.hide_slash_popup()
            return
        self._slash_index = max(0, min(self._slash_index, len(matches) - 1))
        for child in list(popup.children):
            child.remove()
        for idx, (cmd, desc) in enumerate(matches):
            popup.mount(
                SlashCommandItem(
                    cmd,
                    desc,
                    active=(idx == self._slash_index),
                    theme_id=self._theme_id,
                )
            )
        popup.remove_class("hidden")

    def hide_slash_popup(self) -> None:
        self._slash_matches = []
        self._slash_index = 0
        try:
            popup = self.query_one("#slash-popup", Vertical)
            popup.add_class("hidden")
        except Exception:
            pass

    def handle_input_up(self, _widget: Any) -> bool:
        if not self._slash_matches:
            return False
        self._slash_index = (self._slash_index - 1) % len(self._slash_matches)
        self._refresh_slash_highlight()
        return True

    def handle_input_down(self, _widget: Any) -> bool:
        if not self._slash_matches:
            return False
        self._slash_index = (self._slash_index + 1) % len(self._slash_matches)
        self._refresh_slash_highlight()
        return True

    def _refresh_slash_highlight(self) -> None:
        popup = self.query_one("#slash-popup", Vertical)
        for idx, child in enumerate(popup.children):
            if idx == self._slash_index:
                child.add_class("active")
            else:
                child.remove_class("active")

    def complete_slash_suggestion(self, widget: Any) -> None:
        if not self._slash_matches:
            return
        cmd, _ = self._slash_matches[self._slash_index]
        widget.value = cmd
        widget.cursor_position = len(cmd)
        self.hide_slash_popup()

    def on_slash_command_item_picked(self, message: SlashCommandItem.Picked) -> None:
        message.stop()
        if self._busy or self._quitting:
            return
        prompt = self.query_one("#prompt", SageInput)
        prompt.value = ""
        self.hide_slash_popup()
        self._submit_line(message.command)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        if self._busy or self._quitting:
            return
        line = event.value.strip()
        self.hide_slash_popup()
        if not line:
            return
        prompt = self.query_one("#prompt", SageInput)
        prompt.value = ""
        self._submit_line(line)

    def _handle_local_command(self, line: str) -> bool:
        parts = line.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip().lower() if len(parts) > 1 else ""
        if cmd in ("/variants", "/variant", "/thinking", "/effort"):
            if not arg:
                self.action_cycle_variant()
            elif arg in DEFAULT_VARIANTS:
                tab = self._current_tab()
                if tab is not None:
                    tab.variant = arg
                    self._apply_tab_to_terminal(tab)
                    self._update_composer_meta()
                    self._update_sidebar()
                    self.notify(f"Variant: {arg}", timeout=2, markup=False)
            else:
                self.notify(
                    f"Variants: {', '.join(DEFAULT_VARIANTS)}",
                    timeout=3,
                    severity="warning",
                    markup=False,
                )
            return True
        if cmd == "/clear":
            self.action_close_active_tab()
            return True
        if cmd == "/theme":
            self.action_toggle_theme()
            return True
        return False

    def _submit_line(self, line: str) -> None:
        if self._busy or self._quitting:
            return
        if line.startswith("/") and self._handle_local_command(line):
            return
        self._history.append(line)
        self._history_index = len(self._history)
        tab = self._current_tab()
        if tab is not None:
            tab.draft_text = ""
        outbound = line
        if not line.startswith("/"):
            mode = tab.mode if tab is not None else "build"
            self._fresh_home = False
            self._switch_chat()
            if tab is not None:
                tab.has_messages = True
                tab.message_count += 1
                tab.approx_chars += len(line)
                if tab.title == "New session":
                    tab.title = _tab_title_from_prompt(line)
                    self._render_session_tabs()
                tab.records.append(
                    _TranscriptRecord("message", {"role": "user", "content": line, "mode": mode})
                )
            self._mount_widget(UserMessage(line, mode=mode), force_scroll=True)
            self._update_composer_meta()
            self._update_sidebar()
            if mode == "plan":
                outbound = _PLAN_ENVELOPE + line
        self._busy = True
        self._busy_since = time.monotonic()
        self._cancelling = False
        self._set_input_enabled(False)
        self._render_session_tabs()
        self._update_header()
        self._update_hint()
        self._input_queue.put(outbound)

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

    def on_composer_meta_bar_mode_clicked(self, message: ComposerMetaBar.ModeClicked) -> None:
        message.stop()
        self.action_toggle_mode()

    def on_session_tab_button_selected(self, message: SessionTabButton.Selected) -> None:
        message.stop()
        self._switch_to_tab(message.tab_id)

    def on_session_tab_close_closed(self, message: SessionTabClose.Closed) -> None:
        message.stop()
        self._close_tab(message.tab_id)

    def on_session_tab_action_clicked(self, message: SessionTabAction.Clicked) -> None:
        message.stop()
        if message.action_id == "new":
            self.action_new_tab()
        elif message.action_id == "sidebar":
            self.action_toggle_sidebar()
        elif message.action_id == "theme":
            self.action_toggle_theme()

    # --- OpenCode v2.6.7 multi-session tabs + 25-entry reopen stack ------

    def action_new_tab(self) -> None:
        if self._quitting:
            return
        if self._busy:
            self.notify(
                "Wait for the active run to finish or press Esc/Ctrl+C first.",
                timeout=3,
                severity="warning",
                markup=False,
            )
            return
        self._sync_current_tab_from_terminal()
        snap = self._terminal.status_snapshot()
        new_tab = self._make_tab(
            session_id=f"code_{uuid.uuid4().hex[:16]}",
            workspace=snap.get("workspace", ""),
            provider=snap.get("provider", ""),
            model=snap.get("model", ""),
            mode=self.active_mode,
            variant=self.active_variant,
        )
        self._tabs.append(new_tab)
        self._active_tab_id = new_tab.tab_id
        self._record_tab_visit(new_tab.tab_id)
        self._apply_tab_to_terminal(new_tab)
        self._load_tab_into_ui(new_tab)

    def _switch_to_tab(self, tab_id: str) -> None:
        if tab_id == self._active_tab_id or self._quitting:
            return
        if self._busy:
            self.notify(
                "Wait for the active run to finish or press Esc/Ctrl+C first.",
                timeout=3,
                severity="warning",
                markup=False,
            )
            return
        target = self._find_tab(tab_id)
        if target is None:
            return
        self._sync_current_tab_from_terminal()
        target.unread = False
        target.attention = False
        self._active_tab_id = target.tab_id
        self._record_tab_visit(target.tab_id)
        self._apply_tab_to_terminal(target)
        self._load_tab_into_ui(target)

    def action_select_tab_index(self, index: int) -> None:
        if 0 <= index < len(self._tabs):
            self._switch_to_tab(self._tabs[index].tab_id)

    def action_next_tab(self) -> None:
        if len(self._tabs) <= 1:
            return
        idx = next((i for i, t in enumerate(self._tabs) if t.tab_id == self._active_tab_id), 0)
        self._switch_to_tab(self._tabs[(idx + 1) % len(self._tabs)].tab_id)

    def action_prev_tab(self) -> None:
        if len(self._tabs) <= 1:
            return
        idx = next((i for i, t in enumerate(self._tabs) if t.tab_id == self._active_tab_id), 0)
        self._switch_to_tab(self._tabs[(idx - 1) % len(self._tabs)].tab_id)

    def _close_tab(self, tab_id: str) -> None:
        if self._quitting:
            return
        if self._busy and tab_id == self._active_tab_id:
            self.notify(
                "Cannot close a tab while it is working — press Esc/Ctrl+C first.",
                timeout=3,
                severity="warning",
                markup=False,
            )
            return
        if len(self._tabs) <= 1:
            self._submit_line("/new")
            return
        idx = next((i for i, t in enumerate(self._tabs) if t.tab_id == tab_id), -1)
        if idx < 0:
            return
        closing_active = tab_id == self._active_tab_id
        closed = self._tabs.pop(idx)
        # Preserve closed tab (including unsent draft) in the 25-entry stack.
        self._closed_tabs.append(_ClosedTabEntry(tab=closed, index=idx))
        if len(self._closed_tabs) > _CLOSED_TAB_STACK_MAX:
            self._closed_tabs.pop(0)
        self._tab_history = [tid for tid in self._tab_history if tid != tab_id]
        if closing_active:
            next_tab: _SessionTab | None = None
            for prev_id in reversed(self._tab_history):
                cand = self._find_tab(prev_id)
                if cand is not None:
                    next_tab = cand
                    break
            if next_tab is None:
                next_tab = self._tabs[min(idx, len(self._tabs) - 1)]
            self._active_tab_id = next_tab.tab_id
            self._record_tab_visit(next_tab.tab_id)
            self._apply_tab_to_terminal(next_tab)
            self._load_tab_into_ui(next_tab)
        else:
            self._render_session_tabs()

    def action_close_active_tab(self) -> None:
        if self._active_tab_id:
            self._close_tab(self._active_tab_id)

    def action_reopen_closed_tab(self) -> None:
        if self._quitting or self._busy:
            return
        while self._closed_tabs:
            entry = self._closed_tabs.pop()
            if self._find_tab(entry.tab.tab_id) is not None:
                continue
            insert_at = max(0, min(entry.index, len(self._tabs)))
            self._tabs.insert(insert_at, entry.tab)
            self._active_tab_id = entry.tab.tab_id
            self._record_tab_visit(entry.tab.tab_id)
            self._apply_tab_to_terminal(entry.tab)
            self._load_tab_into_ui(entry.tab)
            self.notify(f"Reopened: {entry.tab.title}", timeout=2, markup=False)
            return
        self.notify("No closed tabs to reopen.", timeout=2, markup=False)

    def _load_tab_into_ui(self, tab: _SessionTab) -> None:
        self._stop_working()
        self._active_activity = None
        self._active_activity_record = None
        self._snapshot = self._terminal.status_snapshot()
        self._suppress_input_draft = True
        try:
            prompt = self.query_one("#prompt", SageInput)
            prompt.value = tab.draft_text
            prompt.cursor_position = len(tab.draft_text)
        finally:
            self._suppress_input_draft = False
        self._replay_tab_records(tab)
        self._render_session_tabs()
        self._update_composer_appearance()
        self._update_composer_meta()
        self._update_home_hints()
        self._update_header()
        self._update_sidebar()
        self._update_gate()
        self._set_input_enabled(not self._busy)

    # --- theme, mode & effort/variant toggles ----------------------------

    def action_toggle_theme(self) -> None:
        idx = _THEME_ORDER.index(self._theme_id) if self._theme_id in _THEME_ORDER else 0
        self._theme_id = _THEME_ORDER[(idx + 1) % len(_THEME_ORDER)]
        self.theme = self._theme_id
        self._apply_theme_class()
        self._update_logo(force=True)
        tab = self._current_tab()
        if tab is not None and (tab.has_messages or tab.records):
            self._replay_tab_records(tab)
        self._render_session_tabs()
        self._update_composer_appearance()
        self._update_composer_meta()
        self._update_home_hints()
        self._update_hint()
        self._update_gate()
        self._update_sidebar()
        self.notify(f"Theme: {theme_palette(self._theme_id)['label']}", timeout=2, markup=False)

    def _apply_theme_class(self) -> None:
        if self._theme_id == "observatory-night":
            self.screen.add_class("theme-observatory")
        else:
            self.screen.remove_class("theme-observatory")

    def action_toggle_mode(self) -> None:
        if self._quitting:
            return
        tab = self._current_tab()
        if tab is None:
            return
        tab.mode = "plan" if tab.mode == "build" else "build"
        self._update_composer_appearance()
        self._update_composer_meta()
        self._render_session_tabs()
        self._update_sidebar()
        if not self._busy:
            prompt = self.query_one("#prompt", SageInput)
            prompt.placeholder = _PLACEHOLDER_PLAN if tab.mode == "plan" else _PLACEHOLDER_READY
        label = "Plan (read-only)" if tab.mode == "plan" else "Build"
        self.notify(f"Mode: {label}", timeout=2, markup=False)

    def action_cycle_variant(self) -> None:
        if self._quitting:
            return
        tab = self._current_tab()
        if tab is None:
            return
        cur = tab.variant if tab.variant in DEFAULT_VARIANTS else "default"
        nxt = DEFAULT_VARIANTS[(DEFAULT_VARIANTS.index(cur) + 1) % len(DEFAULT_VARIANTS)]
        tab.variant = nxt
        self._apply_tab_to_terminal(tab)
        self._update_composer_meta()
        self._update_sidebar()
        self.notify(f"Effort / variant: {nxt}", timeout=2, markup=False)

    # --- prompt-ready / status -------------------------------------------

    def _prompt_ready(self) -> None:
        if self._quitting:
            return
        self._busy = False
        self._busy_since = None
        self._cancelling = False
        self._stop_working()
        self._sync_current_tab_from_terminal()
        self._refresh_ui()
        self._set_input_enabled(True)

    def _refresh_ui(self) -> None:
        self._snapshot = self._terminal.status_snapshot()
        self._render_session_tabs()
        self._update_header()
        self._update_composer_appearance()
        self._update_composer_meta()
        self._update_home_hints()
        self._update_hint()
        self._update_gate()
        self._update_sidebar()

    def _tick(self) -> None:
        if self._quitting:
            return
        self._update_logo()
        self._refresh_ui()

    def _update_logo(self, *, force: bool = False) -> None:
        wide = int(self.size.width or 80) >= 64
        if not force and wide == self._wide_logo:
            return
        self._wide_logo = wide
        self.query_one("#logo", Static).update(logo_text(wide, self._theme_id))

    def _render_session_tabs(self) -> None:
        strip = self.query_one("#tabs-scroll", Horizontal)
        for child in list(strip.children):
            child.remove()
        for tab in self._tabs:
            active = tab.tab_id == self._active_tab_id
            strip.mount(
                SessionTabButton(
                    tab.tab_id,
                    tab.title,
                    active=active,
                    busy=(active and self._busy),
                    unread=tab.unread,
                    attention=tab.attention,
                    mode=tab.mode,
                    theme_id=self._theme_id,
                )
            )
            strip.mount(
                SessionTabClose(tab.tab_id, active=active, theme_id=self._theme_id)
            )

    def _update_header(self) -> None:
        pal = theme_palette(self._theme_id)
        snapshot = self._snapshot or self._terminal.status_snapshot()
        status = Text()
        if self._busy:
            elapsed = int(max(0.0, time.monotonic() - (self._busy_since or time.monotonic())))
            status.append(
                "◇ cancelling…" if self._cancelling else f"◇ working {elapsed}s",
                style=f"bold {pal['warn']}",
            )
        else:
            state = snapshot.get("provider_state") or "unknown"
            color = pal["ok"] if state == "ready" else pal["warn"]
            status.append(f"● {state}", style=f"bold {color}")
        self.query_one("#brand", Static).update(
            Text("GREAT SAGE", style=f"bold {pal['text']}")
        )
        self.query_one("#status", Static).update(status)

    def _update_composer_appearance(self) -> None:
        composer = self.query_one("#composer", Vertical)
        if self.active_mode == "plan":
            composer.add_class("mode-plan")
        else:
            composer.remove_class("mode-plan")

    def _update_composer_meta(self) -> None:
        pal = theme_palette(self._theme_id)
        snapshot = self._snapshot or self._terminal.status_snapshot()
        width = max(40, int(self.size.width or 80))
        provider = snapshot.get("provider", "provider")
        model = snapshot.get("model", "(provider default)")
        mode = self.active_mode
        variant = self.active_variant
        mode_label = "Plan" if mode == "plan" else "Build"
        mode_color = pal["plan"] if mode == "plan" else pal["build"]

        prefix_len = len(mode_label) + 12 + len(provider) + len(variant)
        allowed = max(10, width - 22 - prefix_len)
        meta = Text()
        meta.append(mode_label, style=f"bold {mode_color}")
        meta.append("  ·  ", style=pal["faint"])
        meta.append(
            _shorten_plain(model, allowed),
            style=f"bold {pal['text']}" if model != "(provider default)" else pal["muted"],
        )
        meta.append(f"  {clean_terminal_text(provider)}", style=pal["muted"])
        if variant and variant != "default":
            meta.append("  ·  ", style=pal["faint"])
            meta.append(variant, style=f"bold {pal['variant']}")
        if mode == "plan":
            meta.append("  ·  read-only", style=pal["plan"])
        self.query_one("#prompt-meta", ComposerMetaBar).update(meta)

        # OpenCode v2.6.7 quarter-filled context utilization ring.
        tab = self._current_tab()
        tokens = _estimate_tokens(tab.approx_chars if tab is not None else 0)
        pct = min(100, round((tokens / max(1, _DEFAULT_CONTEXT_LIMIT)) * 100))
        ring_color = pal["danger"] if pct >= 95 else pal["warn"] if pct >= 80 else pal["faint"]
        ring = Text()
        ring.append(context_ring(pct), style=ring_color)
        if not self._sidebar_is_visible() and tokens > 0:
            if pct >= 80:
                ring.append(f" {pct}%", style=ring_color)
            ring.append(f" {compact_tokens(tokens)}", style=pal["faint"])
        self.query_one("#context-ring", Static).update(ring)

    def _update_home_hints(self) -> None:
        pal = theme_palette(self._theme_id)
        snapshot = self._snapshot or self._terminal.status_snapshot()
        workspace = snapshot.get("workspace", "")
        display = _display_path(workspace) if workspace else "~"
        if len(display) > 28:
            display = "…" + display[-27:]
        self.query_one("#home-cwd", Static).update(
            Text(clean_terminal_text(display), style=pal["faint"])
        )
        keys = Text()
        keys.append("shift+tab ", style=f"bold {pal['text']}")
        keys.append("mode   ", style=pal["muted"])
        keys.append("ctrl+t ", style=f"bold {pal['text']}")
        keys.append("variant   ", style=pal["muted"])
        keys.append("ctrl+p ", style=f"bold {pal['text']}")
        keys.append("commands", style=pal["muted"])
        self.query_one("#home-keys", Static).update(keys)

    def _update_sidebar_visibility(self) -> None:
        sidebar = self.query_one("#context-sidebar", ContextSidebar)
        if self._sidebar_is_visible():
            sidebar.remove_class("hidden")
        else:
            sidebar.add_class("hidden")

    def _update_sidebar(self) -> None:
        self._update_sidebar_visibility()
        snapshot = self._snapshot or self._terminal.status_snapshot()
        tab = self._current_tab()
        workspace = snapshot.get("workspace", "")
        ws_display = _display_path(workspace) if workspace else "~"
        diff_available = bool(getattr(self._terminal, "_last_diff", None))
        persistent = bool(getattr(self._terminal, "_persistent", False))
        sidebar = self.query_one("#context-sidebar", ContextSidebar)
        sidebar.update_state(
            title=tab.title if tab is not None else "New session",
            session_id=snapshot.get("session", ""),
            mode=tab.mode if tab is not None else "build",
            variant=tab.variant if tab is not None else "default",
            workspace_path=ws_display,
            provider=snapshot.get("provider", "provider"),
            provider_state=snapshot.get("provider_state", "unknown"),
            model=snapshot.get("model", "(provider default)"),
            turns=tab.turn_count if tab is not None else 0,
            approx_tokens=_estimate_tokens(tab.approx_chars if tab is not None else 0),
            context_limit=_DEFAULT_CONTEXT_LIMIT,
            messages_count=tab.message_count if tab is not None else 0,
            diff_available=diff_available,
            history_mode="sqlite" if persistent else "memory",
            theme_id=self._theme_id,
        )

    def _update_hint(self) -> None:
        pal = theme_palette(self._theme_id)
        snapshot = self._snapshot or self._terminal.status_snapshot()
        hint = Text()
        if self._leader_armed:
            hint.append("^X ", style=f"bold {pal['accent']}")
            hint.append(
                "n new · w close · b sidebar · t theme · l sessions · m model · s status · q quit",
                style=pal["muted"],
            )
        elif self._busy:
            if self._cancelling:
                hint.append("Cancelling — waiting for OpenCode…", style=pal["warn"])
            else:
                hint.append("Working", style=pal["warn"])
                hint.append("  ·  Esc / Ctrl+C cancel", style=pal["muted"])
        else:
            state = snapshot.get("provider_state") or "unknown"
            provider = snapshot.get("provider", "provider")
            dot_color = pal["ok"] if state == "ready" else pal["warn"]
            hint.append("● ", style=f"bold {dot_color}")
            hint.append(
                f"{clean_terminal_text(provider)} · {clean_terminal_text(state)}",
                style=pal["text"],
            )
            hint.append("  /status  ·  ctrl+x leader", style=pal["faint"])
        self.query_one("#hint", Static).update(hint)

    def _update_gate(self) -> None:
        pal = theme_palette(self._theme_id)
        gate = Text()
        gate.append("policy gates  ·  ", style=pal["faint"])
        gate.append(SAGE_VERSION, style=pal["muted"])
        self.query_one("#gate", Static).update(gate)

    def _set_input_enabled(self, enabled: bool) -> None:
        prompt = self.query_one("#prompt", SageInput)
        composer = self.query_one("#composer", Vertical)
        prompt.disabled = not enabled
        if enabled:
            prompt.placeholder = (
                _PLACEHOLDER_PLAN if self.active_mode == "plan" else _PLACEHOLDER_READY
            )
            composer.remove_class("busy")
            prompt.focus()
        else:
            prompt.placeholder = _PLACEHOLDER_BUSY
            composer.add_class("busy")
            self.hide_slash_popup()

    def on_resize(self) -> None:
        self._update_logo()
        self._update_sidebar_visibility()
        self._update_composer_meta()

    # --- sidebar action --------------------------------------------------

    def action_toggle_sidebar(self) -> None:
        self._sidebar_mode = "hide" if self._sidebar_is_visible() else "show"
        self._update_sidebar_visibility()
        self._update_composer_meta()

    # --- escape / cancellation / quit ------------------------------------

    def action_escape(self) -> None:
        if self._slash_matches:
            self.hide_slash_popup()
            return
        if self._busy:
            self._cancelling = True
            self._terminal.request_cancel()
            self._update_header()
            self._update_hint()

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
        prompt = self.query_one("#prompt", SageInput)
        if prompt.value:
            prompt.value = ""
            self.hide_slash_popup()
            self.notify("Cleared input · Ctrl+C again to exit", timeout=2, markup=False)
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
        self._clear_leader()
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
        yield SystemCommand(
            "Code: toggle Build / Plan mode",
            "Switch between Build delegation and read-only Plan mode (Shift+Tab)",
            self.action_toggle_mode,
        )
        yield SystemCommand(
            "Code: cycle effort / variant",
            "Cycle default, low, high, max (Ctrl+T)",
            self.action_cycle_variant,
        )
        yield SystemCommand(
            "Code: switch theme",
            "Toggle between Nord (OpenCode) and Observatory Night (<leader>t)",
            self.action_toggle_theme,
        )
        yield SystemCommand(
            "Code: new session tab",
            "Open a fresh session tab while keeping existing tabs open (Ctrl+N / <leader>n)",
            self.action_new_tab,
        )
        yield SystemCommand(
            "Code: reopen closed tab",
            "Reopen the last closed tab with its draft intact (Ctrl+Shift+T)",
            self.action_reopen_closed_tab,
        )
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


class _ReplayState:
    def __init__(self, value: str) -> None:
        self.value = value


class _ReplayResult:
    """Lightweight duck-typed result object for replaying tab footers."""

    def __init__(
        self,
        *,
        state: str,
        files_changed: int,
        permission_requests: int,
        duration_ms: float,
    ) -> None:
        self.state = _ReplayState(state)
        self.files_changed = files_changed
        self.permission_requests = permission_requests
        self.duration_ms = duration_ms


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
