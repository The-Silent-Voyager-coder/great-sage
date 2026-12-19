"""Native Textual widgets for the Great Sage code TUI.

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
from textual.containers import Horizontal, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Markdown, Static

from greatsage.agent.approval_broker import PendingApproval
from greatsage.code.theme import clean_terminal_text

# Observatory palette (also referenced by ``app.APP_CSS``).
BG = "#0a0c0a"
SURFACE = "#101410"
RAISED = "#141814"
BORDER = "#2a332a"
TEXT = "#e8ece7"
MUTED = "#8a948a"
FAINT = "#5c665c"
SAGE = "#8fce9a"
GOLD = "#e6b566"
AMBER = "#f5a742"
DANGER = "#ef6c6c"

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
    " ": (" ", " ", " "),
}
_LOGO_WORD = "GREAT SAGE"
_LOGO_LINES: tuple[str, ...] = tuple(
    " ".join(_LETTERS[char][row] for char in _LOGO_WORD) for row in range(3)
)


def _rgb(value: str) -> tuple[int, int, int]:
    raw = value.lstrip("#")
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def _hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def _mix(
    start: tuple[int, int, int], end: tuple[int, int, int], ratio: float
) -> tuple[int, int, int]:
    ratio = max(0.0, min(1.0, ratio))
    return (
        round(start[0] + (end[0] - start[0]) * ratio),
        round(start[1] + (end[1] - start[1]) * ratio),
        round(start[2] + (end[2] - start[2]) * ratio),
    )


def _append_gradient(
    target: Text, word: str, start_hex: str, end_hex: str, *, bold: bool = True
) -> None:
    start, end = _rgb(start_hex), _rgb(end_hex)
    for index, char in enumerate(word):
        ratio = index / max(1, len(word) - 1)
        weight = "bold " if bold else ""
        target.append(char, style=f"{weight}{_hex(_mix(start, end, ratio))}")


def logo_text(wide: bool = True) -> Text:
    """Render the Great Sage block wordmark with a sage-to-gold gradient."""
    text = Text()
    if not wide:
        text.append("✦ ", style=f"bold {GOLD}")
        _append_gradient(text, "GREAT SAGE", SAGE, GOLD)
        return text
    start, end = _rgb(SAGE), _rgb(GOLD)
    width = max(len(line) for line in _LOGO_LINES)
    for row_index, line in enumerate(_LOGO_LINES):
        if row_index:
            text.append("\n")
        for column, char in enumerate(line):
            if char == " ":
                text.append(" ")
                continue
            ratio = column / max(1, width - 1)
            rgb = _mix(start, end, ratio)
            if char in "▀▄":
                rgb = (
                    round(rgb[0] * 0.8),
                    round(rgb[1] * 0.8),
                    round(rgb[2] * 0.8),
                )
            text.append(char, style=f"bold {_hex(rgb)}")
    return text


class UserMessage(Static):
    """Raised dark panel with a gold accent bar for one user prompt."""

    def __init__(self, content: str) -> None:
        super().__init__(
            Text(clean_terminal_text(content)),
            markup=False,
            classes="transcript-item user-message",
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

    def __init__(self, text: str, tone: str = "muted") -> None:
        colors = {"warn": AMBER, "danger": DANGER, "sage": SAGE, "gold": GOLD}
        color = colors.get(tone, MUTED)
        glyph = "!" if tone in ("warn", "danger") else "·"
        rich = Text()
        rich.append(f"{glyph} ", style=f"bold {color}")
        rich.append(
            clean_terminal_text(text),
            style=color if tone in ("warn", "danger", "sage", "gold") else MUTED,
        )
        super().__init__(rich, markup=False, classes="transcript-item notice")


class ProgressLine(Static):
    """One bounded, redacted progress line from the delegation event stream."""

    def __init__(self, text: str) -> None:
        cleaned = " ".join(clean_terminal_text(text).split())
        if len(cleaned) > 1000:
            cleaned = cleaned[:1000] + "... [truncated]"
        rich = Text()
        rich.append("↳ ", style=f"bold {SAGE}")
        rich.append(cleaned, style=MUTED)
        super().__init__(rich, markup=False, classes="transcript-item progress")


class ResultLine(Static):
    """Terminal delegation summary (state, files, permissions, duration)."""

    def __init__(self, result: Any) -> None:
        state = getattr(getattr(result, "state", None), "value", "unknown")
        glyph, color = {
            "completed": ("✓", SAGE),
            "failed": ("✕", DANGER),
            "cancelled": ("⊘", AMBER),
            "timed_out": ("◷", AMBER),
            "limit_reached": ("!", AMBER),
        }.get(state, ("·", MUTED))
        parts = [
            f"{int(getattr(result, 'files_changed', 0) or 0)} file(s) changed",
            f"{int(getattr(result, 'permission_requests', 0) or 0)} permission(s)",
            f"{float(getattr(result, 'duration_ms', 0.0) or 0.0) / 1000.0:.1f}s",
        ]
        rich = Text()
        rich.append(f"{glyph} ", style=f"bold {color}")
        rich.append(state, style=f"bold {color}")
        rich.append("  " + " · ".join(parts), style=MUTED)
        super().__init__(rich, markup=False, classes="transcript-item result")


class PanelBlock(Static):
    """Native bordered panel with a title in the border."""

    def __init__(self, title: str, lines: list[str], tone: str = "gold") -> None:
        cleaned = [clean_terminal_text(line) for line in lines] or [""]
        body = Text("\n".join(cleaned), style=TEXT)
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

    def __init__(self) -> None:
        super().__init__(Text(), markup=False, classes="transcript-item working-line")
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
        elapsed = time.monotonic() - self._started
        rich = Text()
        rich.append(f"{self.FRAMES[self._frame % len(self.FRAMES)]} ", style=AMBER)
        rich.append("Sage is working with OpenCode", style=TEXT)
        rich.append(f"  {elapsed:.0f}s", style=FAINT)
        rich.append("   Ctrl+C to stop", style=FAINT)
        self.update(rich)

    def stop(self) -> None:
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None


class ExamplePrompt(Static):
    """Clickable home-screen example prompt."""

    class Selected(Message):
        """Posted when the operator clicks an example prompt."""

        def __init__(self, prompt: str) -> None:
            super().__init__()
            self.prompt = prompt

    def __init__(self, prompt: str) -> None:
        rich = Text()
        rich.append("› ", style=f"bold {GOLD}")
        rich.append(prompt, style="#cfd6cf")
        super().__init__(rich, markup=False, classes="example")
        self._prompt = prompt

    def on_click(self, event: events.Click) -> None:
        event.stop()
        self.post_message(self.Selected(self._prompt))


class SageInput(Input):
    """Prompt input with Up/Down history recall."""

    BINDINGS = [
        Binding("up", "history_previous", "Previous prompt", show=False),
        Binding("down", "history_next", "Next prompt", show=False),
    ]

    def action_history_previous(self) -> None:
        callback = getattr(self.app, "history_previous", None)
        if callable(callback):
            callback(self)

    def action_history_next(self) -> None:
        callback = getattr(self.app, "history_next", None)
        if callable(callback):
            callback(self)


class ApprovalScreen(ModalScreen[bool]):
    """One-shot permission gate. Approve once or reject; nothing is remembered."""

    BINDINGS = [
        Binding("y", "approve", "Approve once", show=False),
        Binding("n", "reject", "Reject", show=False),
        Binding("escape", "reject", "Reject", show=False),
    ]

    def __init__(self, pending: PendingApproval) -> None:
        super().__init__()
        self._pending = pending

    def compose(self) -> ComposeResult:
        pending = self._pending
        risk = clean_terminal_text(pending.risk_level).lower() or "unknown"
        risk_color = (
            DANGER if risk in ("high", "critical") else AMBER if risk == "medium" else SAGE
        )
        high_risk = "risk-high" if risk in ("high", "critical") else "risk-normal"
        tool_name = clean_terminal_text(pending.tool_name) or pending.tool_id
        tool_id = clean_terminal_text(pending.tool_id)
        description = clean_terminal_text(
            getattr(pending, "description", "") or ""
        )
        reason = clean_terminal_text(pending.reason) or "(policy requires approval)"
        preview = clean_terminal_text(pending.arguments_preview)
        with VerticalScroll(id="approval-card", classes=high_risk):
            yield Static(
                Text("PERMISSION GATE", style=f"bold {GOLD}"),
                id="approval-title",
                markup=False,
            )
            yield Static(
                Text("Sage wants to run an action. Review it before deciding.", style=MUTED),
                classes="approval-sub",
                markup=False,
            )
            with Horizontal(classes="approval-row"):
                yield Static(
                    Text("action", style=FAINT), classes="approval-label", markup=False
                )
                action = Text(tool_name, style=f"bold {TEXT}")
                action.append(f"  ({tool_id})", style=MUTED)
                yield Static(action, classes="approval-value", markup=False)
            if description:
                with Horizontal(classes="approval-row"):
                    yield Static(
                        Text("request", style=FAINT),
                        classes="approval-label",
                        markup=False,
                    )
                    yield Static(
                        Text(description, style=TEXT),
                        classes="approval-value",
                        markup=False,
                    )
            with Horizontal(classes="approval-row"):
                yield Static(Text("risk", style=FAINT), classes="approval-label", markup=False)
                yield Static(
                    Text(risk, style=f"bold {risk_color}"),
                    classes="approval-value",
                    markup=False,
                )
            with Horizontal(classes="approval-row"):
                yield Static(Text("reason", style=FAINT), classes="approval-label", markup=False)
                yield Static(
                    Text(reason, style=TEXT), classes="approval-value", markup=False
                )
            if preview:
                with Horizontal(classes="approval-row"):
                    yield Static(
                        Text("details", style=FAINT), classes="approval-label", markup=False
                    )
                    yield Static(
                        Text(preview, style=MUTED), classes="approval-value", markup=False
                    )
            yield Static(
                Text(
                    "Only approve an action you expected Sage to take. "
                    "This decision applies to this request once and is not remembered.",
                    style=MUTED,
                ),
                classes="approval-warning",
                markup=False,
            )
            with Horizontal(id="approval-buttons"):
                yield Button("Reject", id="approval-reject")
                yield Button("Approve once", id="approval-approve", variant="primary")
            yield Static(
                Text("y approve once  ·  n / Esc reject", style=FAINT),
                classes="approval-hint",
                markup=False,
            )

    def on_mount(self) -> None:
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
