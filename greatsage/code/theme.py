"""Line-oriented Observatory theme for the Great Sage code CLI.

Used by ``greatsage code --plain`` and the non-TTY/colorless fallback, and
shared for control-character sanitization by the full-screen Textual app: a
local, stdlib-only presentation layer — sage/green + gold on a dark
terminal, ledger-style panels, and plain text fallback when color is
disabled or stdout is not a TTY. It never performs I/O on its own; callers
print the rendered strings. No ANSI styling is applied to untrusted text
content (lines are only wrapped); color wraps fixed chrome/labels.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import textwrap
from typing import Any, TextIO

ANSI_RESET = "\x1b[0m"
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean_terminal_text(text: Any) -> str:
    """Strip terminal control characters from untrusted content.

    Model summaries, progress lines, diffs, and executor descriptions are
    untrusted text: an embedded escape sequence could otherwise clear the
    screen, recolor prompts, or write to the clipboard. Newlines and tabs
    survive; every other C0/C1 control character is removed.
    """
    return _CONTROL_CHARS.sub("", "" if text is None else str(text))

_STYLES: dict[str, str] = {
    "bold": "1",
    "dim": "2",
    "sage": "38;5;79",
    "gold": "38;5;180",
    "muted": "38;5;109",
    "text": "38;5;252",
    "warn": "38;5;215",
    "danger": "38;5;210",
    "ok": "38;5;114",
}

_MIN_WIDTH = 56
_MAX_WIDTH = 84


def _terminal_width() -> int:
    try:
        columns = shutil.get_terminal_size((88, 24)).columns
    except OSError:  # pragma: no cover - defensive for exotic terminals
        columns = 88
    return max(_MIN_WIDTH, min(_MAX_WIDTH, columns - 4))


def should_use_color(stream: TextIO | None = None, *, no_color: bool = False) -> bool:
    """True only for an interactive TTY without an explicit color opt-out."""
    target = stream if stream is not None else sys.stdout
    if no_color or os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    isatty = getattr(target, "isatty", None)
    try:
        return bool(isatty and isatty())
    except Exception:
        return False


def enable_virtual_terminal(stream: TextIO | None = None) -> None:
    """Enable ANSI processing on a Windows console (best-effort)."""
    target = stream if stream is not None else sys.stdout
    if os.name != "nt":
        return
    try:
        if not target.isatty():
            return
    except Exception:
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-12 if target is sys.stderr else -11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        # Colors may degrade to raw codes on very old consoles; the caller
        # only reaches here for TTYs and Windows 10+ supports ANSI.
        return


class ObservatoryTheme:
    """Renders the code terminal's chrome with optional ANSI colors."""

    def __init__(self, *, color: bool = False, width: int | None = None) -> None:
        self.color = color
        self.width = width if width is not None else _terminal_width()

    # --- basic styling --------------------------------------------------

    def paint(self, text: str, *styles: str) -> str:
        if not self.color or not styles:
            return text
        codes = [_STYLES[style] for style in styles if style in _STYLES]
        if not codes:
            return text
        return f"\x1b[{';'.join(codes)}m{text}{ANSI_RESET}"

    def prompt(self) -> str:
        return self.paint("you › ", "bold", "gold")

    def _wrap(self, text: str, width: int | None = None) -> list[str]:
        target = max(20, width if width is not None else self.width - 6)
        lines: list[str] = []
        for raw in clean_terminal_text(text).splitlines() or [""]:
            if not raw.strip():
                lines.append("")
                continue
            wrapped = textwrap.wrap(
                raw,
                width=target,
                replace_whitespace=False,
                drop_whitespace=True,
                break_long_words=True,
                break_on_hyphens=False,
            )
            lines.extend(wrapped or [""])
        return lines

    # --- chrome ---------------------------------------------------------

    def rule(self, label: str = "") -> str:
        if label:
            head = f"── {label} "
            body = "─" * max(0, self.width - len(head) - 2)
            return self.paint(f"  {head}{body}", "gold")
        return self.paint(f"  {'─' * (self.width - 2)}", "gold")

    def banner(
        self,
        *,
        workspace: str,
        provider: str,
        provider_state: str,
        model: str | None,
        session_id: str,
    ) -> str:
        model_label = clean_terminal_text(model) or "(provider default)"
        lines = [
            f"workspace   {clean_terminal_text(workspace)}",
            f"provider    {clean_terminal_text(provider)} · "
            f"{clean_terminal_text(provider_state)}",
            f"model       {model_label}",
            f"session     {clean_terminal_text(session_id)}",
            "gate        Great Sage policy · approvals in place",
        ]
        return "\n".join(
            [
                "",
                "  "
                + self.paint("✦", "gold")
                + " "
                + self.paint("GREAT SAGE", "bold", "sage")
                + self.paint(" · CODE OBSERVATORY", "bold", "gold"),
                self.rule(),
                *[f"    {line}" for line in lines],
                self.rule(),
            ]
        )

    def status_card(self, lines: list[str]) -> str:
        return self.panel("OBSERVATORY STATUS", lines, tone="sage")

    def sessions_card(self, lines: list[str]) -> str:
        return self.panel("SAVED SESSIONS", lines, tone="sage")

    def help_panel(self, commands: list[tuple[str, str]]) -> str:
        width = max(len(command) for command, _ in commands) if commands else 0
        lines = [f"{command.ljust(width)}  {description}" for command, description in commands]
        return self.panel("COMMAND PALETTE", lines, tone="gold")

    def panel(self, title: str, lines: list[str], *, tone: str = "gold") -> str:
        width = self.width
        label = f"─ {title} "
        top = "  ╭" + label + "─" * max(0, width - 4 - len(label)) + "╮"
        body: list[str] = []
        for raw in lines:
            for line in self._wrap(raw, width - 8):
                body.append(
                    "  "
                    + self.paint("│", tone)
                    + " "
                    + (self.paint(line, "muted") if not line.strip() else line)
                )
        bottom = "  ╰" + "─" * max(0, width - 4) + "╯"
        return "\n".join(
            [self.paint(top, tone), *body, self.paint(bottom, tone)]
        )

    def notice(self, text: str, *, tone: str = "muted") -> str:
        glyph = "!" if tone in ("warn", "danger") else "·"
        return "  " + self.paint(glyph, tone) + " " + self.paint(text, tone)

    def error_card(self, title: str, text: str) -> str:
        return self.panel(title, [text], tone="danger")

    # --- conversation ---------------------------------------------------

    def working(self) -> str:
        return (
            "  "
            + self.paint("◇", "gold")
            + " "
            + self.paint("Sage is working with OpenCode… (Ctrl+C to stop)", "muted")
        )

    def progress_line(self, text: str) -> str:
        cleaned = " ".join(clean_terminal_text(text).split())
        if not cleaned:
            return ""
        if len(cleaned) > 1000:
            cleaned = cleaned[:1000] + "... [truncated]"
        return (
            "  "
            + self.paint("↳", "sage")
            + " "
            + self.paint(cleaned, "muted")
        )

    def _block(self, label: str, text: str, style: str) -> str:
        lines = self._wrap(text, self.width - 6)
        gutter = self.paint("▌", style)
        body = [
            "  " + gutter + " " + line if line else "  " + gutter
            for line in lines
        ]
        return "\n".join(
            [
                "  " + gutter + " " + self.paint(label, "bold", style),
                *body,
            ]
        )

    def sage_message(self, text: str) -> str:
        return self._block("sage", text, "sage")

    def result_line(self, result: Any) -> str:
        state = getattr(getattr(result, "state", None), "value", "unknown")
        glyph, style = {
            "completed": ("✓", "ok"),
            "failed": ("✕", "danger"),
            "cancelled": ("⊘", "warn"),
            "timed_out": ("◷", "warn"),
            "limit_reached": ("!", "warn"),
        }.get(state, ("·", "muted"))
        parts = [
            f"{int(getattr(result, 'files_changed', 0) or 0)} file(s) changed",
            f"{int(getattr(result, 'permission_requests', 0) or 0)} permission(s)",
            f"{float(getattr(result, 'duration_ms', 0.0) or 0.0) / 1000.0:.1f}s",
        ]
        return (
            "  "
            + self.paint(glyph, style)
            + " "
            + self.paint(state, style)
            + " "
            + self.paint(" · ".join(parts), "muted")
        )

    def transcript_entry(self, role: str, content: str) -> str:
        style = {"user": "gold", "assistant": "sage"}.get(role, "warn")
        label = {"user": "you", "assistant": "sage", "notice": "note"}.get(role, role)
        return self._block(label, content, style)

    def approval_card(self, pending: Any) -> str:
        lines = [
            f"action   {clean_terminal_text(pending.tool_name)} "
            f"({clean_terminal_text(pending.tool_id)})",
        ]
        description = clean_terminal_text(getattr(pending, "description", "") or "")
        if description:
            lines.append(f"request  {description}")
        lines.extend(
            [
                f"risk     {clean_terminal_text(pending.risk_level)}",
                f"reason   {clean_terminal_text(pending.reason) or '(policy requires approval)'}",
            ]
        )
        if pending.arguments_preview:
            lines.append(
                f"details  {clean_terminal_text(pending.arguments_preview)}"
            )
        lines.append("Only approve an action you expected Sage to take.")
        tone = "warn" if str(pending.risk_level) in ("high", "critical") else "gold"
        return self.panel("PERMISSION GATE", lines, tone=tone)
