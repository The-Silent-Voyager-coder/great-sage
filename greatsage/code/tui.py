"""Full-screen Observatory TUI for the interactive code terminal.

The screen is a pure presentation layer over the existing line-oriented
``CodeTerminal``: it keeps the transcript in memory, renders a fixed brand bar,
metadata chips, a scrolling conversation viewport, a boxed composer, and a
status hint bar inside the terminal's alternate screen buffer, then restores
the normal terminal on exit. No security, delegation, or session-store
decisions live here.

The layout borrows common terminal-agent conventions (a boxed composer and
muted metadata rows) while keeping the Great Sage sage/gold identity. Only
stdlib ANSI/VT sequences are used; when the process is not attached to an
interactive terminal, ``run_code_command`` keeps the plain line-oriented mode.
"""

from __future__ import annotations

import builtins
import re
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from greatsage.code.theme import ObservatoryTheme, clean_terminal_text

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_RESET = "\x1b[0m"
_ENTER_ALT = "\x1b[?1049h\x1b[2J\x1b[H"
_LEAVE_ALT = "\x1b[0m\x1b[?25h\x1b[?1049l"
_HIDE_CURSOR = "\x1b[?25l"
_SHOW_CURSOR = "\x1b[?25h"

_STYLE_BAR_BRAND = ("48;5;22", "38;5;223", "1")
_STYLE_BAR_ACCENT = ("48;5;236", "38;5;180", "1")
_STYLE_BAR = ("48;5;236", "38;5;250")
_STYLE_HINT_WARN = ("48;5;236", "38;5;215")
_STYLE_CONTEXT = ("38;5;109",)
_STYLE_VALUE = ("38;5;252",)
_STYLE_RULE = ("38;5;240",)
_STYLE_GOLD = ("38;5;180",)
_STYLE_OK = ("38;5;114",)
_STYLE_WARN = ("38;5;215",)
_STYLE_DANGER = ("38;5;210",)


def strip_ansi(text: str) -> str:
    """Remove CSI styling sequences from rendered text (for tests/logging)."""
    return _ANSI_RE.sub("", text)


def visible_width(text: str) -> int:
    """Display width ignoring ANSI CSI sequences (single-cell approximation)."""
    return len(strip_ansi(text))


def _fit_plain(text: str, width: int) -> str:
    """Truncate or pad a plain (unstyled) line to exactly width columns."""
    if width <= 0:
        return ""
    cleaned = clean_terminal_text(text).replace("\n", " ").replace("\r", " ")
    if len(cleaned) > width:
        if width == 1:
            return cleaned[:1]
        return cleaned[: width - 1] + "…"
    return cleaned.ljust(width)


def _display_path(value: str) -> str:
    """Abbreviate the user's home directory in a workspace label."""
    try:
        home = str(Path.home())
    except Exception:  # pragma: no cover - defensive for exotic platforms
        return value
    if home and value.lower().startswith(home.lower()):
        return "~" + value[len(home) :]
    return value


def wrap_ansi(line: str, width: int) -> list[str]:
    """Wrap one styled line to width visible columns, preserving SGR state."""
    width = max(8, width)
    if visible_width(line) <= width:
        return [line]
    tokens: list[tuple[str, bool]] = []
    position = 0
    for match in _ANSI_RE.finditer(line):
        if match.start() > position:
            tokens.extend((char, False) for char in line[position : match.start()])
        tokens.append((match.group(0), True))
        position = match.end()
    if position < len(line):
        tokens.extend((char, False) for char in line[position:])

    rows: list[str] = []
    current: list[str] = []
    active_sgr = ""
    count = 0
    for token, is_ansi in tokens:
        if is_ansi:
            current.append(token)
            if token in ("\x1b[0m", "\x1b[m"):
                active_sgr = ""
            elif token.startswith("\x1b[") and token.endswith("m"):
                active_sgr = token
            continue
        if count >= width:
            if active_sgr:
                current.append(_RESET)
            rows.append("".join(current))
            current = [active_sgr] if active_sgr else []
            count = 0
        current.append(token)
        count += 1
    if current or not rows:
        rows.append("".join(current))
    return rows


class ObservatoryScreen:
    """Alternate-screen terminal chrome around ``CodeTerminal`` writes/asks."""

    def __init__(
        self,
        *,
        color: bool = False,
        stream: TextIO | None = None,
        input_func: Callable[[str], str] | None = None,
        context_provider: Callable[[], dict[str, Any]] | None = None,
        size_provider: Callable[[], tuple[int, int]] | None = None,
        theme: ObservatoryTheme | None = None,
        max_lines: int = 2000,
    ) -> None:
        self.color = color
        self._stream = stream if stream is not None else sys.stdout
        self._input_func = input_func if input_func is not None else builtins.input
        self.context_provider = context_provider
        self._size_provider = size_provider
        self._theme = theme if theme is not None else ObservatoryTheme(color=color)
        self._max_lines = max(80, int(max_lines))
        self._lines: list[str] = []
        self._active = False
        self._input_prompt: str | None = None
        self._busy_since: float | None = None

    # --- lifecycle -------------------------------------------------------

    def __enter__(self) -> ObservatoryScreen:
        self._active = True
        self._write_raw(_ENTER_ALT)
        self.render()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._active = False
        self._input_prompt = None
        self._busy_since = None
        self._write_raw(_LEAVE_ALT)
        farewell = ""
        for line in reversed(self._lines):
            plain = strip_ansi(line).strip()
            if "Leaving the Observatory" in plain:
                farewell = plain
                break
        # Hand the last lines back to normal scrollback so earlier output
        # stays readable after the alternate screen is restored.
        for line in self._lines[-200:]:
            if line.strip():
                self._stream.write(line + "\n")
        if farewell:
            self._stream.write(farewell + "\n")
        try:
            self._stream.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass

    # --- CodeTerminal I/O contract --------------------------------------

    def write(self, text: Any) -> None:
        """Append themed output (possibly multi-line) and repaint the screen."""
        rendered = "" if text is None else str(text)
        if "Sage is working" in strip_ansi(rendered):
            self._busy_since = time.monotonic()
        self._append(rendered)
        if self._active:
            self.render()

    def ask(self, prompt: str) -> str:
        """Render the prompt in the composer, read one line, and echo it."""
        if not self._active:
            return self._input_func(prompt)
        self._busy_since = None
        self._input_prompt = prompt
        self.render()
        try:
            answer = self._input_func("")
        except (EOFError, KeyboardInterrupt):
            self._input_prompt = None
            if self._active:
                self.render()
            raise
        safe = clean_terminal_text(answer).replace("\n", " ").replace("\r", " ")
        if "approve" in strip_ansi(prompt).lower():
            label = safe.strip() or "(no answer — denied)"
            self._append(self._paint("  gate › " + label, *_STYLE_WARN))
        elif safe.strip():
            self._append(self._theme.transcript_entry("user", safe))
        self._input_prompt = None
        if self._active:
            self.render()
        return answer

    # --- back-compat helpers -------------------------------------------

    @property
    def lines(self) -> tuple[str, ...]:
        return tuple(self._lines)

    def set_context_provider(
        self, provider: Callable[[], dict[str, Any]] | None
    ) -> None:
        self.context_provider = provider
        if self._active:
            self.render()

    # --- rendering -------------------------------------------------------

    def _paint(self, text: str, *codes: str) -> str:
        if not self.color or not codes:
            return text
        return f"\x1b[{';'.join(codes)}m{text}{_RESET}"

    def _size(self) -> tuple[int, int]:
        if self._size_provider is not None:
            columns, rows = self._size_provider()
        else:
            size = shutil.get_terminal_size(fallback=(100, 30))
            columns, rows = size.columns, size.lines
        return max(52, int(columns)), max(12, int(rows))

    def _append(self, text: str) -> None:
        for line in text.splitlines() or [""]:
            self._lines.append(line)
        self._trim()

    def _trim(self) -> None:
        if len(self._lines) > self._max_lines:
            del self._lines[: len(self._lines) - self._max_lines]

    def _context_data(self) -> dict[str, Any]:
        if self.context_provider is None:
            return {}
        try:
            raw = self.context_provider() or {}
        except Exception:
            return {}
        return raw if isinstance(raw, dict) else {}

    def _chip(self, label: str, value: str, *value_codes: str) -> str:
        return (
            self._paint(label, *_STYLE_CONTEXT)
            + " "
            + self._paint(value, *(value_codes or _STYLE_VALUE))
        )

    def _state_style(self, state: str) -> tuple[str, ...]:
        normalized = state.lower()
        if normalized == "ready":
            return _STYLE_OK
        if normalized in ("degraded", "initializing", "uninitialized"):
            return _STYLE_WARN
        if normalized:
            return _STYLE_DANGER
        return _STYLE_VALUE

    def _status_chip(self, data: dict[str, Any]) -> str:
        if self._busy_since is not None:
            elapsed = int(max(0.0, time.monotonic() - self._busy_since))
            return self._paint(f"◇ working {elapsed}s", *_STYLE_WARN)
        state = str(data.get("provider_state") or "").lower()
        if state == "ready":
            return self._paint("● ready", *_STYLE_OK)
        if state:
            return self._paint(f"● {state}", *self._state_style(state))
        return ""

    def _context_lines(self, cols: int, data: dict[str, Any]) -> list[str]:
        first: list[str] = []
        second: list[str] = []
        if data.get("workspace"):
            first.append(
                self._chip("workspace", _display_path(str(data["workspace"])))
            )
        if data.get("provider"):
            state = str(data.get("provider_state") or "")
            value = f"{data['provider']} · {state}" if state else str(data["provider"])
            first.append(
                self._chip("provider", value, *self._state_style(state))
            )
        if data.get("model"):
            second.append(self._chip("model", str(data["model"])))
        if data.get("session"):
            second.append(
                self._chip("session", str(data["session"]), *_STYLE_CONTEXT)
            )
        if not first and not second:
            first.append(
                self._paint("Great Sage policy · permissions in place", *_STYLE_CONTEXT)
            )
        separator = self._paint("   │   ", *_STYLE_RULE)
        line1 = "  " + separator.join(first)
        line2 = "  " + separator.join(second)
        status = self._status_chip(data)
        if status:
            room = cols - visible_width(line2) - visible_width(status) - 2
            if room >= 1:
                line2 += " " * room + status
        return [wrap_ansi(line1, cols)[0], wrap_ansi(line2, cols)[0]]

    def _top_bar(self, cols: int) -> str:
        left = " ✦ GREAT SAGE "
        middle = " CODE OBSERVATORY "
        right = "policy gates active "
        if cols < 34:
            middle = ""
        if cols < len(left) + len(middle) + len(right):
            right = ""
        gap = max(1, cols - len(left) - len(middle) - len(right))
        return (
            self._paint(left, *_STYLE_BAR_BRAND)
            + self._paint(middle, *_STYLE_BAR_ACCENT)
            + self._paint(" " * gap + right, *_STYLE_BAR)
        )

    def _rule(self, cols: int, hidden: int) -> str:
        tag = f"↑ {hidden} earlier" if hidden else ""
        if tag and len(tag) + 4 < cols:
            lead = "─" * (cols - len(tag) - 2)
            return self._paint(lead, *_STYLE_RULE) + self._paint(
                " " + tag + " ", *_STYLE_CONTEXT
            )
        return self._paint("─" * cols, *_STYLE_RULE)

    def _composer(
        self, cols: int, data: dict[str, Any]
    ) -> tuple[str, str, str, int]:
        box_width = max(20, cols - 2)
        model = str(data.get("model") or "")
        tag = model if model else "provider default"
        fill = box_width - 18 - len(tag)
        if fill < 3:
            tag = ""
            fill = box_width - 18
        if fill < 1:
            fill = 1
        top = (
            " "
            + self._paint("╭─ ", *_STYLE_RULE)
            + self._paint("message", *_STYLE_CONTEXT)
            + self._paint(" " + "─" * fill + " ", *_STYLE_RULE)
            + (self._paint(tag, *_STYLE_GOLD) if tag else "")
            + self._paint(" ─╮", *_STYLE_RULE)
            + " "
        )

        prompt = self._input_prompt
        approval = prompt is not None and "approve" in strip_ansi(prompt).lower()
        if approval:
            text = "! " + strip_ansi(prompt or "").strip()
            styled = self._paint(text, *_STYLE_WARN)
        else:
            text = "› "
            styled = self._paint("›", *_STYLE_GOLD) + " "
        pad = max(0, box_width - 3 - len(text))
        row = (
            " "
            + self._paint("│", *_STYLE_RULE)
            + " "
            + styled
            + " " * pad
            + self._paint("│", *_STYLE_RULE)
            + " "
        )
        bottom = (
            " "
            + self._paint("╰" + "─" * (box_width - 2) + "╯", *_STYLE_RULE)
            + " "
        )
        cursor_col = 4 + len(text)
        return top, row, bottom, cursor_col

    def _hint_bar(self, cols: int, approval: bool) -> str:
        if approval:
            text = " ! approval pending · y/yes allows this one action · Enter denies"
            text = _fit_plain(text, cols)
            return self._paint(text, *_STYLE_HINT_WARN)
        left = " /help commands · Enter send · Ctrl+C cancel"
        right = "policy gates active "
        if len(left) + len(right) < cols:
            left = left + " " * (cols - len(left) - len(right)) + right
        return self._paint(_fit_plain(left, cols), *_STYLE_BAR)

    def render(self) -> None:
        """Repaint the full screen and place the cursor in the composer."""
        if not self._active:
            return
        cols, rows = self._size()
        data = self._context_data()
        context_lines = self._context_lines(cols, data)
        composer_top = rows - 3
        transcript_top = 5
        transcript_height = max(1, composer_top - transcript_top)
        wrapped: list[str] = []
        wrap_width = max(20, cols - 1)
        for line in self._lines:
            wrapped.extend(wrap_ansi(line, wrap_width))
        hidden = max(0, len(wrapped) - transcript_height)
        visible = wrapped[-transcript_height:]
        pad = max(0, transcript_height - len(visible))
        visible = [""] * pad + visible

        top, input_row, bottom, cursor_col = self._composer(cols, data)
        approval = self._input_prompt is not None and (
            "approve" in strip_ansi(self._input_prompt).lower()
        )

        chunks: list[str] = [_HIDE_CURSOR]
        chunks.append(f"\x1b[1;1H{self._top_bar(cols)}")
        chunks.append(f"\x1b[2;1H{context_lines[0]}\x1b[K")
        chunks.append(f"\x1b[3;1H{context_lines[1]}\x1b[K")
        chunks.append(f"\x1b[4;1H{self._rule(cols, hidden)}\x1b[K")
        for offset, line in enumerate(visible):
            row = transcript_top + offset
            chunks.append(f"\x1b[{row};1H{line}{_RESET}\x1b[K")
        chunks.append(f"\x1b[{composer_top};1H{top}\x1b[K")
        chunks.append(f"\x1b[{composer_top + 1};1H{input_row}\x1b[K")
        chunks.append(f"\x1b[{composer_top + 2};1H{bottom}\x1b[K")
        chunks.append(f"\x1b[{rows};1H{self._hint_bar(cols, approval)}\x1b[K")
        chunks.append(f"\x1b[{composer_top + 1};{cursor_col}H{_SHOW_CURSOR}")
        self._write_raw("".join(chunks))

    # --- raw output ------------------------------------------------------

    def _write_raw(self, text: str) -> None:
        try:
            self._stream.write(text)
            self._stream.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
