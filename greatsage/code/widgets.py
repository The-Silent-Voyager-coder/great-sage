"""Native Textual widgets for the Great Sage code TUI (v3 — OpenCode v2.6.7 parity).

Presentation only: widgets display already-redacted/bounded text and collect
one-shot approval decisions. They hold no authority and never call a tool,
provider, or delegation method directly.
"""

from __future__ import annotations

import time
from typing import Any

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Markdown, Static

from greatsage.agent.approval_broker import PendingApproval
from greatsage.code.theme import clean_terminal_text

# Exact OpenCode v2.6.7 Nord palette (default) + Great Sage Observatory Night.
THEME_TOKENS: dict[str, dict[str, str]] = {
    "nord": {
        "label": "Nord (OpenCode)",
        "bg": "#2E3440",
        "surface": "#333A47",
        "panel": "#3A4250",
        "panel_max": "#474E5E",
        "border": "#434C5E",
        "scrollbar": "#4C566A",
        "text": "#ECEFF4",
        "muted": "#B2B6BE",
        "faint": "#8B95A7",
        "accent": "#88C0D0",
        "marker": "#A5B1B5",
        "build": "#88C0D0",
        "plan": "#D08770",
        "variant": "#D08770",
        "ok": "#A3BE8C",
        "warn": "#D08770",
        "danger": "#BF616A",
        "logo_left": "#9AA4B4",
        "logo_left_shade": "#6B7485",
        "logo_right": "#ECEFF4",
        "logo_right_shade": "#C3CAD6",
    },
    "observatory-night": {
        "label": "Observatory Night",
        "bg": "#0B1118",
        "surface": "#0F1720",
        "panel": "#141D27",
        "panel_max": "#1A2633",
        "border": "#2A3A4B",
        "scrollbar": "#34475B",
        "text": "#DCE7F2",
        "muted": "#91A6BB",
        "faint": "#5E7388",
        "accent": "#64D2A4",
        "marker": "#64D2A4",
        "build": "#64D2A4",
        "plan": "#F0B35B",
        "variant": "#F0B35B",
        "ok": "#64D2A4",
        "warn": "#F0B35B",
        "danger": "#F06A6A",
        "logo_left": "#64D2A4",
        "logo_left_shade": "#3E8D6D",
        "logo_right": "#DCE7F2",
        "logo_right_shade": "#A8BBD0",
    },
}

DEFAULT_THEME_ID = "nord"
DEFAULT_VARIANTS: tuple[str, ...] = ("default", "low", "high", "max")

# Backwards-compatible default palette constants (mirror Nord).
BG = THEME_TOKENS[DEFAULT_THEME_ID]["bg"]
SURFACE = THEME_TOKENS[DEFAULT_THEME_ID]["surface"]
RAISED = THEME_TOKENS[DEFAULT_THEME_ID]["panel"]
BORDER = THEME_TOKENS[DEFAULT_THEME_ID]["border"]
TEXT = THEME_TOKENS[DEFAULT_THEME_ID]["text"]
MUTED = THEME_TOKENS[DEFAULT_THEME_ID]["muted"]
FAINT = THEME_TOKENS[DEFAULT_THEME_ID]["faint"]
SAGE = THEME_TOKENS[DEFAULT_THEME_ID]["ok"]
GOLD = THEME_TOKENS[DEFAULT_THEME_ID]["plan"]
AMBER = THEME_TOKENS[DEFAULT_THEME_ID]["warn"]
DANGER = THEME_TOKENS[DEFAULT_THEME_ID]["danger"]

HOME_EXAMPLES: tuple[str, ...] = (
    "Explain this codebase",
    "Fix the failing tests",
    "Review my latest changes",
    "Add a small feature",
)

_LETTERS: dict[str, tuple[str, str, str]] = {
    "G": ("█▀▀▀", "█ ▀█", "▀▀▀▀"),
    "R": ("█▀▀▄", "█▀▀▄", "▀  ▀"),
    "E": ("█▀▀▀", "█▀▀ ", "▀▀▀▀"),
    "A": ("▄▀▀▄", "█▀▀█", "▀  ▀"),
    "T": ("▀▀█▀▀", "  █  ", "  ▀  "),
    "S": ("█▀▀▀", "▀▀▀█", "▀▀▀▀"),
}

_LEFT_WORD = "GREAT"
_RIGHT_WORD = "SAGE"
_WORD_GAP = "  "


def theme_palette(theme_id: str | None = None) -> dict[str, str]:
    """Return color token dict for ``theme_id``, falling back to Nord."""
    return THEME_TOKENS.get(theme_id or DEFAULT_THEME_ID, THEME_TOKENS[DEFAULT_THEME_ID])


def compact_tokens(count: int) -> str:
    """Format token count compactly like OpenCode (``800``, ``4.5k``, ``429k``, ``1.2M``)."""
    n = max(0, int(count))
    if n < 1000:
        return str(n)
    if n < 10_000:
        return f"{n / 1000:.1f}k"
    if n < 1_000_000:
        return f"{round(n / 1000)}k"
    return f"{n / 1_000_000:.1f}M"


def context_ring(pct: int) -> str:
    """Return OpenCode's quarter-filled context utilization glyph."""
    if pct >= 90:
        return "●"
    if pct >= 65:
        return "◕"
    if pct >= 40:
        return "◑"
    if pct >= 15:
        return "◔"
    return "○"


def _render_word_rows(word: str) -> tuple[str, str, str]:
    return (
        " ".join(_LETTERS[ch][0] for ch in word),
        " ".join(_LETTERS[ch][1] for ch in word),
        " ".join(_LETTERS[ch][2] for ch in word),
    )


_LEFT_ROWS = _render_word_rows(_LEFT_WORD)
_RIGHT_ROWS = _render_word_rows(_RIGHT_WORD)


def logo_text(wide: bool = True, theme_id: str = DEFAULT_THEME_ID) -> Text:
    """Render the crisp two-tone ``GREAT SAGE`` block wordmark."""
    pal = theme_palette(theme_id)
    text = Text()
    if not wide:
        text.append("GREAT ", style=f"bold {pal['logo_left']}")
        text.append("SAGE", style=f"bold {pal['logo_right']}")
        return text
    for row_index in range(3):
        if row_index:
            text.append("\n")
        for char in _LEFT_ROWS[row_index]:
            if char == " ":
                text.append(" ")
            else:
                color = pal["logo_left_shade"] if char in "▀▄" else pal["logo_left"]
                text.append(char, style=f"bold {color}")
        text.append(_WORD_GAP)
        for char in _RIGHT_ROWS[row_index]:
            if char == " ":
                text.append(" ")
            else:
                color = pal["logo_right_shade"] if char in "▀▄" else pal["logo_right"]
                text.append(char, style=f"bold {color}")
    return text


class UserMessage(Static):
    """Flat raised prompt block with left accent bar colored by mode."""

    def __init__(self, content: str, *, mode: str = "build") -> None:
        normalized_mode = "plan" if mode == "plan" else "build"
        super().__init__(
            Text(clean_terminal_text(content)),
            markup=False,
            classes=f"transcript-item user-message mode-{normalized_mode}",
        )


class AssistantMessage(Markdown):
    """Rendered Markdown reply. Links are display-only (never auto-opened)."""

    def __init__(self, content: str) -> None:
        super().__init__(
            clean_terminal_text(content),
            open_links=False,
            classes="transcript-item assistant-message",
        )

    def on_resize(self, event: events.Resize) -> None:
        callback = getattr(self.app, "scroll_to_end", None)
        if callable(callback):
            self.call_after_refresh(callback)


class NoticeLine(Static):
    """One status/notice line in the transcript."""

    def __init__(
        self,
        text: str,
        tone: str = "muted",
        *,
        theme_id: str = DEFAULT_THEME_ID,
    ) -> None:
        pal = theme_palette(theme_id)
        colors = {
            "warn": pal["warn"],
            "danger": pal["danger"],
            "sage": pal["ok"],
            "gold": pal["plan"],
            "build": pal["build"],
        }
        color = colors.get(tone, pal["muted"])
        glyph = "!" if tone in ("warn", "danger") else "·"
        rich = Text()
        rich.append(f"{glyph} ", style=f"bold {color}")
        rich.append(
            clean_terminal_text(text),
            style=color if tone in colors else pal["muted"],
        )
        super().__init__(rich, markup=False, classes="transcript-item notice")


class ProgressLine(Static):
    """One bounded, redacted progress line from the delegation event stream."""

    def __init__(self, text: str, *, theme_id: str = DEFAULT_THEME_ID) -> None:
        pal = theme_palette(theme_id)
        cleaned = " ".join(clean_terminal_text(text).split())
        if len(cleaned) > 1000:
            cleaned = cleaned[:1000] + "... [truncated]"
        rich = Text()
        rich.append("↳ ", style=f"bold {pal['accent']}")
        rich.append(cleaned, style=pal["muted"])
        super().__init__(rich, markup=False, classes="transcript-item progress")


class ActivityToggle(Static):
    """Clickable header row that expands or folds an ``ActivityGroup``."""

    class Toggled(Message):
        """Posted when the operator clicks the activity summary line."""

    def on_click(self, event: events.Click) -> None:
        event.stop()
        self.post_message(self.Toggled())


class ActivityGroup(Vertical):
    """Collapsible turn activity trace (OpenCode ``+ Thought`` style)."""

    def __init__(
        self,
        *,
        start_expanded: bool = False,
        theme_id: str = DEFAULT_THEME_ID,
        mode: str = "build",
    ) -> None:
        super().__init__(classes="transcript-item activity-group")
        self._theme_id = theme_id
        self._mode = "plan" if mode == "plan" else "build"
        self._started = time.monotonic()
        self._finished_ms: int | None = None
        self._expanded = start_expanded
        self._steps: list[str] = []
        self._pending_steps: list[str] = []
        self._latest = ""
        self._header = ActivityToggle(classes="activity-header", markup=False)
        self._body = Vertical(classes="activity-body")

    def compose(self) -> ComposeResult:
        yield self._header
        yield self._body

    def on_mount(self) -> None:
        if self._pending_steps:
            queued = self._pending_steps
            self._pending_steps = []
            for step in queued:
                self._body.mount(ProgressLine(step, theme_id=self._theme_id))
        self._sync_visibility()
        self._render_header()

    def on_activity_toggle_toggled(self, message: ActivityToggle.Toggled) -> None:
        message.stop()
        self._expanded = not self._expanded
        self._sync_visibility()
        self._render_header()

    def add_step(self, text: str) -> None:
        cleaned = " ".join(clean_terminal_text(text).split())
        if not cleaned:
            return
        self._steps.append(cleaned)
        self._latest = cleaned if len(cleaned) <= 72 else cleaned[:71] + "…"
        if self._body.is_mounted:
            self._body.mount(ProgressLine(cleaned, theme_id=self._theme_id))
        else:
            self._pending_steps.append(cleaned)
        self._render_header()

    def finalize(self, elapsed_ms: int | None = None) -> None:
        if self._finished_ms is None:
            if elapsed_ms is not None:
                self._finished_ms = max(0, int(elapsed_ms))
            else:
                self._finished_ms = round(max(0.0, time.monotonic() - self._started) * 1000)
        self._expanded = False
        self._sync_visibility()
        self._render_header()

    def _sync_visibility(self) -> None:
        if self._expanded:
            self._body.remove_class("collapsed")
            self.add_class("expanded")
        else:
            self._body.add_class("collapsed")
            self.remove_class("expanded")

    def _render_header(self) -> None:
        pal = theme_palette(self._theme_id)
        accent = pal["plan"] if self._mode == "plan" else pal["accent"]
        glyph = "▾" if self._expanded else "+"
        count = len(self._steps)
        noun = "step" if count == 1 else "steps"
        rich = Text()
        rich.append(f"{glyph} ", style=f"bold {accent}")
        rich.append("Thought / Activity", style=accent)
        rich.append(f" · {count} {noun}", style=pal["faint"])
        if self._finished_ms is not None:
            if self._finished_ms < 1000:
                rich.append(f" · {self._finished_ms}ms", style=pal["faint"])
            else:
                rich.append(f" · {self._finished_ms / 1000.0:.1f}s", style=pal["faint"])
        elif self._latest:
            rich.append(f" · {self._latest}", style=pal["muted"])
        self._header.update(rich)


class ResultLine(Static):
    """OpenCode v2.6.7 assistant message footer (mode, model, duration, tok/s)."""

    def __init__(
        self,
        result: Any,
        *,
        provider: str = "",
        model: str = "",
        mode: str = "build",
        variant: str = "default",
        reply_chars: int = 0,
        theme_id: str = DEFAULT_THEME_ID,
    ) -> None:
        pal = theme_palette(theme_id)
        state = getattr(getattr(result, "state", None), "value", "unknown")
        glyph, color = {
            "completed": ("✓", pal["ok"]),
            "failed": ("✕", pal["danger"]),
            "cancelled": ("⊘", pal["warn"]),
            "timed_out": ("◷", pal["warn"]),
            "limit_reached": ("!", pal["warn"]),
        }.get(state, ("·", pal["muted"]))
        files_changed = int(getattr(result, "files_changed", 0) or 0)
        permissions = int(getattr(result, "permission_requests", 0) or 0)
        duration_ms = float(getattr(result, "duration_ms", 0.0) or 0.0)
        duration_s = duration_ms / 1000.0
        mode_label = "Plan" if mode == "plan" else "Build"
        mode_color = pal["plan"] if mode == "plan" else pal["build"]

        rich = Text()
        rich.append(mode_label, style=f"bold {mode_color}")
        if model and model != "(provider default)":
            short_model = clean_terminal_text(model)
            if len(short_model) > 40:
                short_model = short_model[:39] + "…"
            rich.append(" · ", style=pal["faint"])
            rich.append(short_model, style=pal["text"])
        elif provider:
            rich.append(" · ", style=pal["faint"])
            rich.append(clean_terminal_text(provider), style=pal["muted"])
        if variant and variant != "default":
            rich.append(f" ({variant})", style=pal["variant"])
        rich.append(f" · {duration_s:.1f}s", style=pal["muted"])
        if reply_chars > 0 and duration_s >= 0.1:
            est_toks = max(1, round(reply_chars / 4))
            rich.append(f" · ~{est_toks / duration_s:.1f} tok/s", style=pal["faint"])
        if files_changed:
            rich.append(f" · {files_changed} file(s)", style=pal["muted"])
        if permissions:
            rich.append(f" · {permissions} perm", style=pal["faint"])
        if state != "completed":
            rich.append(f" · {glyph} {state}", style=f"bold {color}")
        super().__init__(rich, markup=False, classes="transcript-item result")


class PanelBlock(Static):
    """Native bordered panel with a title in the border."""

    def __init__(
        self,
        title: str,
        lines: list[str],
        tone: str = "gold",
        *,
        theme_id: str = DEFAULT_THEME_ID,
    ) -> None:
        pal = theme_palette(theme_id)
        cleaned = [clean_terminal_text(line) for line in lines] or [""]
        body = Text("\n".join(cleaned), style=pal["text"])
        super().__init__(
            body,
            markup=False,
            classes=f"transcript-item panel tone-{tone}",
        )
        self.border_title = clean_terminal_text(title)


class RawBlock(Static):
    """Fallback for pre-rendered ANSI output (kept for defensive isolation)."""

    def __init__(self, ansi: str) -> None:
        try:
            rich = Text.from_ansi(ansi)
        except Exception:
            rich = Text(clean_terminal_text(ansi))
        super().__init__(rich, markup=False, classes="transcript-item raw-line")


class WorkingLine(Static):
    """Animated spinner shown while OpenCode is working on a delegated task."""

    FRAMES: tuple[str, ...] = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    def __init__(
        self,
        *,
        mode: str = "build",
        theme_id: str = DEFAULT_THEME_ID,
    ) -> None:
        super().__init__(Text(), markup=False, classes="transcript-item working-line")
        self._mode = "plan" if mode == "plan" else "build"
        self._theme_id = theme_id
        self._started = time.monotonic()
        self._frame = 0
        self._timer: Any = None

    def on_mount(self) -> None:
        self._render_frame()
        self._timer = self.set_interval(0.12, self._advance)

    def _advance(self) -> None:
        self._frame += 1
        self._render_frame()

    def _render_frame(self) -> None:
        pal = theme_palette(self._theme_id)
        elapsed = time.monotonic() - self._started
        verb = "planning" if self._mode == "plan" else "working"
        accent = pal["plan"] if self._mode == "plan" else pal["accent"]
        rich = Text()
        rich.append(f"{self.FRAMES[self._frame % len(self.FRAMES)]} ", style=accent)
        rich.append(f"Sage is {verb}", style=pal["text"])
        rich.append(f"  {elapsed:.0f}s", style=pal["faint"])
        rich.append("  ·  Esc / Ctrl+C to stop", style=pal["faint"])
        self.update(rich)

    def stop(self) -> None:
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None


class ExamplePrompt(Static):
    """Whisper-quiet clickable home prompt (fills composer only)."""

    class Selected(Message):
        """Posted when the operator clicks an example prompt."""

        def __init__(self, prompt: str) -> None:
            super().__init__()
            self.prompt = prompt

    def __init__(self, prompt: str, *, theme_id: str = DEFAULT_THEME_ID) -> None:
        pal = theme_palette(theme_id)
        super().__init__(
            Text(prompt, style=pal["faint"]),
            markup=False,
            classes="example",
        )
        self._prompt = prompt

    def on_click(self, event: events.Click) -> None:
        event.stop()
        self.post_message(self.Selected(self._prompt))


class SessionTabButton(Static):
    """One open session tab in the top strip (click to switch)."""

    class Selected(Message):
        """Posted with the selected ``tab_id``."""

        def __init__(self, tab_id: str) -> None:
            super().__init__()
            self.tab_id = tab_id

    def __init__(
        self,
        tab_id: str,
        label: str,
        *,
        active: bool = False,
        busy: bool = False,
        unread: bool = False,
        attention: bool = False,
        mode: str = "build",
        theme_id: str = DEFAULT_THEME_ID,
    ) -> None:
        pal = theme_palette(theme_id)
        short_label = clean_terminal_text(label)
        if len(short_label) > 24:
            short_label = short_label[:23] + "…"
        rich = Text()
        if busy:
            rich.append("◇ ", style=f"bold {pal['warn']}")
        elif attention:
            rich.append("! ", style=f"bold {pal['danger']}")
        elif unread:
            rich.append("● ", style=pal["marker"])
        elif active:
            dot = pal["plan"] if mode == "plan" else pal["accent"]
            rich.append("● ", style=f"bold {dot}")
        rich.append(
            short_label,
            style=f"bold {pal['text']}" if active else (pal["text"] if unread else pal["muted"]),
        )
        super().__init__(
            rich,
            markup=False,
            classes="session-tab active" if active else "session-tab",
        )
        self._tab_id = tab_id

    def on_click(self, event: events.Click) -> None:
        event.stop()
        self.post_message(self.Selected(self._tab_id))


class SessionTabClose(Static):
    """Small close button paired with an open session tab."""

    class Closed(Message):
        """Posted with the ``tab_id`` to close."""

        def __init__(self, tab_id: str) -> None:
            super().__init__()
            self.tab_id = tab_id

    def __init__(
        self,
        tab_id: str,
        *,
        active: bool = False,
        theme_id: str = DEFAULT_THEME_ID,
    ) -> None:
        pal = theme_palette(theme_id)
        super().__init__(
            Text("×", style=pal["muted"] if active else pal["faint"]),
            markup=False,
            classes="session-tab-close active" if active else "session-tab-close",
        )
        self._tab_id = tab_id

    def on_click(self, event: events.Click) -> None:
        event.stop()
        self.post_message(self.Closed(self._tab_id))


class SessionTabAction(Static):
    """Clickable action item inside the top session tab bar."""

    class Clicked(Message):
        """Posted with the configured action id."""

        def __init__(self, action_id: str) -> None:
            super().__init__()
            self.action_id = action_id

    def __init__(
        self,
        label: str,
        action_id: str,
        *,
        id: str | None = None,
        classes: str = "",
    ) -> None:
        super().__init__(Text(label), id=id, markup=False, classes=classes)
        self._action_id = action_id

    def on_click(self, event: events.Click) -> None:
        event.stop()
        self.post_message(self.Clicked(self._action_id))


class ComposerMetaBar(Static):
    """Inline metadata strip inside the composer (click to toggle Build/Plan)."""

    class ModeClicked(Message):
        """Posted when the operator clicks the metadata row to toggle mode."""

    def on_click(self, event: events.Click) -> None:
        event.stop()
        self.post_message(self.ModeClicked())


class SlashCommandItem(Static):
    """Selectable slash command suggestion shown above the composer."""

    class Picked(Message):
        """Posted when the operator clicks a slash command row."""

        def __init__(self, command: str) -> None:
            super().__init__()
            self.command = command

    def __init__(
        self,
        command: str,
        description: str,
        *,
        active: bool = False,
        theme_id: str = DEFAULT_THEME_ID,
    ) -> None:
        pal = theme_palette(theme_id)
        rich = Text()
        rich.append(
            f"{command.ljust(14)}",
            style=f"bold {pal['accent']}" if active else pal["text"],
        )
        rich.append(description, style=pal["text"] if active else pal["muted"])
        super().__init__(
            rich,
            markup=False,
            classes="slash-item active" if active else "slash-item",
        )
        self._command = command

    def on_click(self, event: events.Click) -> None:
        event.stop()
        self.post_message(self.Picked(self._command))


class ContextSidebar(Vertical):
    """OpenCode v2.6.7 right sidebar (width 42, Context / Connections / Diff)."""

    def __init__(self) -> None:
        super().__init__(id="context-sidebar")

    def compose(self) -> ComposeResult:
        yield Static(id="sb-session", markup=False)
        yield Static(id="sb-context", markup=False, classes="sb-section")
        yield Static(id="sb-connections", markup=False, classes="sb-section")
        yield Static(id="sb-diff", markup=False, classes="sb-section")
        yield Static("", id="sb-spacer", markup=False)
        yield Static(id="sb-footer", markup=False)

    def update_state(
        self,
        *,
        title: str,
        session_id: str,
        mode: str,
        variant: str,
        workspace_path: str,
        provider: str,
        provider_state: str,
        model: str,
        turns: int,
        approx_tokens: int,
        context_limit: int,
        messages_count: int,
        diff_available: bool,
        history_mode: str,
        theme_id: str = DEFAULT_THEME_ID,
    ) -> None:
        pal = theme_palette(theme_id)
        head_label = title or session_id
        if len(head_label) > 36:
            head_label = head_label[:35] + "…"
        head = Text()
        head.append(clean_terminal_text(head_label), style=f"bold {pal['text']}")
        mode_color = pal["plan"] if mode == "plan" else pal["build"]
        head.append(f"\n{'Plan' if mode == 'plan' else 'Build'}", style=f"bold {mode_color}")
        if variant and variant != "default":
            head.append(f" · {variant}", style=pal["variant"])
        head.append(f" · {turns} turn(s)", style=pal["faint"])
        self.query_one("#sb-session", Static).update(head)

        ctx_widget = self.query_one("#sb-context", Static)
        if approx_tokens > 0 or messages_count > 0:
            pct = min(100, round((approx_tokens / max(1, context_limit)) * 100))
            pct_color = (
                pal["danger"] if pct >= 95 else pal["warn"] if pct >= 80 else pal["muted"]
            )
            ctx = Text()
            ctx.append("Context\n", style=f"bold {pal['text']}")
            ctx.append(f"{approx_tokens:,} tokens", style=pal["muted"])
            ctx.append(f" (est.)\n", style=pal["faint"])
            ctx.append(f"{pct}% used", style=pct_color)
            ctx.append(f" · {compact_tokens(context_limit)} cap\n", style=pal["faint"])
            if model and model != "(provider default)":
                ml = model if len(model) <= 36 else model[:35] + "…"
                ctx.append(clean_terminal_text(ml), style=pal["text"])
            else:
                ctx.append("provider default", style=pal["faint"])
            ctx_widget.update(ctx)
            ctx_widget.remove_class("hidden")
        else:
            ctx_widget.add_class("hidden")

        conn = Text()
        conn.append("Connections\n", style=f"bold {pal['text']}")
        dot_color = pal["ok"] if provider_state == "ready" else pal["warn"]
        conn.append("● ", style=f"bold {dot_color}")
        prov_label = provider if len(provider) <= 20 else provider[:19] + "…"
        conn.append(f"{clean_terminal_text(prov_label).ljust(22)}", style=pal["text"])
        conn.append(f"{clean_terminal_text(provider_state)}\n", style=dot_color)
        conn.append("● ", style=f"bold {pal['ok']}")
        conn.append("policy gates          ", style=pal["text"])
        conn.append("active\n", style=pal["ok"])
        conn.append("● ", style=f"bold {pal['ok'] if history_mode == 'sqlite' else pal['warn']}")
        conn.append("history               ", style=pal["text"])
        conn.append(history_mode, style=pal["muted"])
        self.query_one("#sb-connections", Static).update(conn)

        diff = Text()
        diff.append("Diff\n", style=f"bold {pal['text']}")
        if diff_available:
            diff.append("● ", style=f"bold {pal['plan']}")
            diff.append("ready — type /diff", style=pal["plan"])
        else:
            diff.append("none in this session", style=pal["faint"])
        self.query_one("#sb-diff", Static).update(diff)

        foot_path = workspace_path or "~"
        if len(foot_path) > 38:
            foot_path = "…" + foot_path[-37:]
        self.query_one("#sb-footer", Static).update(
            Text(clean_terminal_text(foot_path), style=pal["faint"])
        )


class SageInput(Input):
    """Prompt input with OpenCode-style history, slash popup, and Shift+Tab."""

    BINDINGS = [
        Binding("up", "history_previous", "Previous prompt", show=False),
        Binding("down", "history_next", "Next prompt", show=False),
        Binding("tab", "complete_slash", "Complete command", show=False),
        Binding("shift+tab", "toggle_mode", "Build / Plan mode", show=False, priority=True),
        Binding("escape", "handle_escape", "Dismiss / interrupt", show=False),
    ]

    def action_history_previous(self) -> None:
        handler = getattr(self.app, "handle_input_up", None)
        if callable(handler) and handler(self):
            return
        callback = getattr(self.app, "history_previous", None)
        if callable(callback):
            callback(self)

    def action_history_next(self) -> None:
        handler = getattr(self.app, "handle_input_down", None)
        if callable(handler) and handler(self):
            return
        callback = getattr(self.app, "history_next", None)
        if callable(callback):
            callback(self)

    def action_complete_slash(self) -> None:
        callback = getattr(self.app, "complete_slash_suggestion", None)
        if callable(callback):
            callback(self)

    def action_toggle_mode(self) -> None:
        callback = getattr(self.app, "action_toggle_mode", None)
        if callable(callback):
            callback()

    def action_handle_escape(self) -> None:
        callback = getattr(self.app, "action_escape", None)
        if callable(callback):
            callback()


class ApprovalScreen(ModalScreen[bool]):
    """One-shot permission gate. Approve once or reject; nothing is remembered."""

    BINDINGS = [
        Binding("y", "approve", "Approve once", show=False),
        Binding("n", "reject", "Reject", show=False),
        Binding("escape", "reject", "Reject", show=False),
    ]

    def __init__(
        self,
        pending: PendingApproval,
        *,
        plan_mode: bool = False,
        theme_id: str = DEFAULT_THEME_ID,
    ) -> None:
        super().__init__()
        self._pending = pending
        self._plan_mode = plan_mode
        self._theme_id = theme_id

    def compose(self) -> ComposeResult:
        pal = theme_palette(self._theme_id)
        pending = self._pending
        risk = clean_terminal_text(pending.risk_level).lower() or "unknown"
        risk_color = (
            pal["danger"]
            if risk in ("high", "critical")
            else pal["warn"]
            if risk == "medium"
            else pal["ok"]
        )
        high_risk = "risk-high" if risk in ("high", "critical") else "risk-normal"
        tool_name = clean_terminal_text(pending.tool_name) or pending.tool_id
        tool_id = clean_terminal_text(pending.tool_id)
        description = clean_terminal_text(getattr(pending, "description", "") or "")
        reason = clean_terminal_text(pending.reason) or "(policy requires approval)"
        preview = clean_terminal_text(pending.arguments_preview)
        with VerticalScroll(id="approval-card", classes=high_risk):
            yield Static(
                Text("PERMISSION GATE", style=f"bold {pal['plan']}"),
                id="approval-title",
                markup=False,
            )
            if self._plan_mode:
                yield Static(
                    Text(
                        "⚠ Requested while in PLAN mode — inspect carefully before approving.",
                        style=f"bold {pal['warn']}",
                    ),
                    classes="approval-plan-warn",
                    markup=False,
                )
            yield Static(
                Text(
                    "Sage wants to run an action. Review it before deciding.",
                    style=pal["muted"],
                ),
                classes="approval-sub",
                markup=False,
            )
            with Horizontal(classes="approval-row"):
                yield Static(
                    Text("action", style=pal["faint"]),
                    classes="approval-label",
                    markup=False,
                )
                action = Text(tool_name, style=f"bold {pal['text']}")
                action.append(f"  ({tool_id})", style=pal["muted"])
                yield Static(action, classes="approval-value", markup=False)
            if description:
                with Horizontal(classes="approval-row"):
                    yield Static(
                        Text("request", style=pal["faint"]),
                        classes="approval-label",
                        markup=False,
                    )
                    yield Static(
                        Text(description, style=pal["text"]),
                        classes="approval-value",
                        markup=False,
                    )
            with Horizontal(classes="approval-row"):
                yield Static(
                    Text("risk", style=pal["faint"]),
                    classes="approval-label",
                    markup=False,
                )
                yield Static(
                    Text(risk, style=f"bold {risk_color}"),
                    classes="approval-value",
                    markup=False,
                )
            with Horizontal(classes="approval-row"):
                yield Static(
                    Text("reason", style=pal["faint"]),
                    classes="approval-label",
                    markup=False,
                )
                yield Static(
                    Text(reason, style=pal["text"]),
                    classes="approval-value",
                    markup=False,
                )
            if preview:
                with Horizontal(classes="approval-row"):
                    yield Static(
                        Text("details", style=pal["faint"]),
                        classes="approval-label",
                        markup=False,
                    )
                    yield Static(
                        Text(preview, style=pal["muted"]),
                        classes="approval-value",
                        markup=False,
                    )
            yield Static(
                Text(
                    "Only approve an action you expected Sage to take. "
                    "This decision applies to this request once and is not remembered.",
                    style=pal["muted"],
                ),
                classes="approval-warning",
                markup=False,
            )
            with Horizontal(id="approval-buttons"):
                yield Button("Reject", id="approval-reject")
                yield Button("Approve once", id="approval-approve", variant="primary")
            yield Static(
                Text("y approve once  ·  n / Esc reject", style=pal["faint"]),
                classes="approval-hint",
                markup=False,
            )

    def on_mount(self) -> None:
        if self._theme_id == "observatory-night":
            self.add_class("theme-observatory")
        # Default focus on the safe choice; Enter rejects unless the operator
        # explicitly moves to "Approve once" or presses y.
        self.query_one("#approval-reject", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "approval-approve")

    def action_approve(self) -> None:
        self.dismiss(True)

    def action_reject(self) -> None:
        self.dismiss(False)
