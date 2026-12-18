"""Full-screen Observatory TUI for the interactive code terminal.

The screen is a pure presentation layer over the existing line-oriented
``CodeTerminal``. It renders a centered content column on the alternate
screen: a slim session header, a chat transcript (with raised user message
panels and plain assistant text), a centered welcome screen when empty, a
filled composer panel with an inline metadata row, and a muted key-hint
footer. The normal terminal is restored on exit and the last transcript
lines are handed back to scrollback.

No security, delegation, or session-store decisions live here. Only stdlib
ANSI/VT sequences are used; when the process is not attached to an
interactive terminal, ``run_code_command`` keeps the plain line-oriented
mode. The visual language (filled surfaces, accent bar, composer metadata)
is inspired by terminal-agent conventions; OpenCode's TUI itself is a
separate Bun/SolidJS application and is not embedded.
"""

from __future__ import annotations

import builtins
import re
import shutil
import sys
import textwrap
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

_BG_PANEL = "48;5;234"
_FG_TEXT = "38;5;255"
_FG_MUTED = "38;5;245"
_FG_FAINT = "38;5;240"
_FG_SAGE = "38;5;114"
_FG_GOLD = "38;5;180"
_FG_WARN = "38;5;215"
_FG_DANGER = "38;5;210"
_BOLD = "1"

_PANEL_TEXT = (_BG_PANEL, _FG_TEXT)
_PANEL_MUTED = (_BG_PANEL, _FG_MUTED)


def strip_ansi(text: str) -> str:
    """Remove CSI styling sequences from rendered text (for tests/logging)."""
    return _ANSI_RE.sub("", text)


def visible_width(text: str) -> int:
    """Display width ignoring ANSI CSI sequences (single-cell approximation)."""
    return len(strip_ansi(text))


def _shorten_plain(text: str, width: int) -> str:
    """Truncate plain text to width columns with an ellipsis when needed."""
    if width <= 0:
        return ""
    cleaned = clean_terminal_text(text).replace("\n", " ").replace("\r", " ")
    if len(cleaned) <= width:
        return cleaned
    if width == 1:
        return cleaned[:1]
    return cleaned[: width - 1] + "…"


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
        max_lines: int = 600,
    ) -> None:
        self.color = color
        self._stream = stream if stream is not None else sys.stdout
        self._input_func = input_func if input_func is not None else builtins.input
        self.context_provider = context_provider
        self._size_provider = size_provider
        self._theme = theme if theme is not None else ObservatoryTheme(color=color)
        self._max_items = max(80, int(max_lines))
        self._items: list[tuple[str, str, str]] = []
        self._active = False
        self._input_prompt: str | None = None
        self._busy_since: float | None = None
        self._farewell: str | None = None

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
        # Hand the last lines back to the normal screen so earlier output
        # stays readable in scrollback after the alternate screen closes.
        cols, _rows = self._size()
        width, _left = self._geometry(cols)
        for line in self._transcript_lines(width)[-200:]:
            if line.strip():
                self._stream.write(line + "\n")
        if self._farewell:
            self._stream.write(self._farewell + "\n")
        try:
            self._stream.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass

    # --- CodeTerminal I/O contract --------------------------------------

    def write(self, text: Any) -> None:
        """Append pre-rendered output (possibly multi-line) and repaint."""
        rendered = "" if text is None else str(text)
        plain = strip_ansi(rendered)
        if "Sage is working" in plain:
            self._busy_since = time.monotonic()
        for line in plain.splitlines():
            if "Leaving the Observatory" in line:
                self._farewell = line.strip()
        self._append_item("raw", rendered, "")
        if self._active:
            self.render()

    def add_message(self, role: str, content: str) -> None:
        """Append a semantic transcript message (user/assistant/notice)."""
        normalized = role if role in ("user", "assistant", "notice") else "notice"
        self._append_item("message", normalized, clean_terminal_text(content))
        if self._active:
            self.render()

    def ask(self, prompt: str) -> str:
        """Render the composer, read one line, and echo the answer."""
        if not self._active:
            return self._input_func(prompt)
        if "approve" not in strip_ansi(prompt).lower():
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
        self._input_prompt = None
        safe = clean_terminal_text(answer).replace("\n", " ").replace("\r", " ")
        stripped = safe.strip()
        if "approve" in strip_ansi(prompt).lower():
            label = stripped or "(no answer — denied)"
            self._append_item("raw", self._paint("  gate › " + label, _FG_WARN), "")
        elif stripped:
            if stripped.startswith("/"):
                self._append_item(
                    "raw", self._paint("  › " + stripped, _FG_GOLD), ""
                )
            else:
                self._append_item("message", "user", safe)
        if self._active:
            self.render()
        return answer

    # --- back-compat helpers -------------------------------------------

    @property
    def lines(self) -> tuple[str, ...]:
        cols, _rows = self._size()
        width, _left = self._geometry(cols)
        return tuple(self._transcript_lines(width))

    def set_context_provider(
        self, provider: Callable[[], dict[str, Any]] | None
    ) -> None:
        self.context_provider = provider
        if self._active:
            self.render()

    # --- low-level helpers ----------------------------------------------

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

    def _geometry(self, cols: int) -> tuple[int, int]:
        width = max(40, min(cols - 4, 112))
        left = max(1, (cols - width) // 2)
        return width, left

    def _append_item(self, kind: str, first: str, second: str) -> None:
        self._items.append((kind, first, second))
        if len(self._items) > self._max_items:
            del self._items[: len(self._items) - self._max_items]

    def _context_data(self) -> dict[str, Any]:
        if self.context_provider is None:
            return {}
        try:
            raw = self.context_provider() or {}
        except Exception:
            return {}
        return raw if isinstance(raw, dict) else {}

    # --- semantic transcript rendering ----------------------------------

    def _panel_row(
        self,
        width: int,
        segments: list[tuple[str, tuple[str, ...]]],
        *,
        bar_code: str = _FG_GOLD,
    ) -> str:
        pieces: list[str] = [
            self._paint("▌", _BG_PANEL, bar_code),
            self._paint(" ", _BG_PANEL),
        ]
        used = 2
        for text, codes in segments:
            if not text:
                continue
            pieces.append(self._paint(text, *codes))
            used += len(text)
        if used < width:
            pieces.append(self._paint(" " * (width - used), _BG_PANEL))
        return "".join(pieces)

    def _user_panel(self, content: str, width: int) -> list[str]:
        inner = max(16, width - 4)
        text = clean_terminal_text(content).replace("\t", "    ")
        rows: list[list[str]] = []
        for raw in text.splitlines() or [""]:
            if not raw.strip():
                rows.append([""])
                continue
            rows.append(
                textwrap.wrap(
                    raw,
                    width=inner,
                    replace_whitespace=False,
                    drop_whitespace=False,
                    break_long_words=True,
                    break_on_hyphens=False,
                )
                or [""]
            )
        lines = [self._panel_row(width, [])]
        for chunks in rows:
            for chunk in chunks:
                lines.append(self._panel_row(width, [(chunk, _PANEL_TEXT)]))
        lines.append(self._panel_row(width, []))
        return lines

    def _assistant_lines(self, content: str, width: int) -> list[str]:
        inner = max(16, min(width - 2, 92))
        text = clean_terminal_text(content).replace("\t", "    ")
        out: list[str] = []
        for raw in text.splitlines() or [""]:
            if not raw.strip():
                out.append("")
                continue
            chunks = (
                textwrap.wrap(
                    raw,
                    width=inner,
                    replace_whitespace=False,
                    drop_whitespace=False,
                    break_long_words=True,
                    break_on_hyphens=False,
                )
                or [""]
            )
            for chunk in chunks:
                out.append(self._paint("  " + chunk, _FG_TEXT))
        return out

    def _notice_lines(self, content: str, width: int) -> list[str]:
        inner = max(16, min(width - 4, 92))
        text = clean_terminal_text(content).replace("\t", "    ")
        out: list[str] = []
        for raw in text.splitlines() or [""]:
            if not raw.strip():
                out.append("")
                continue
            chunks = (
                textwrap.wrap(
                    raw,
                    width=inner,
                    replace_whitespace=False,
                    drop_whitespace=True,
                    break_long_words=True,
                    break_on_hyphens=False,
                )
                or [""]
            )
            for chunk in chunks:
                out.append(self._paint("  ! " + chunk, _FG_WARN))
        return out

    def _raw_lines(self, text: str, width: int) -> list[str]:
        out: list[str] = []
        for raw in text.splitlines() or [""]:
            if visible_width(raw) > width:
                out.extend(wrap_ansi(raw, width))
            else:
                out.append(raw)
        return out

    def _transcript_lines(self, width: int) -> list[str]:
        lines: list[str] = []
        for kind, first, second in self._items:
            if kind == "raw":
                lines.extend(self._raw_lines(first, width))
                continue
            role = first
            content = second
            if lines and lines[-1] != "":
                lines.append("")
            if role == "user":
                lines.extend(self._user_panel(content, width))
            elif role == "assistant":
                lines.extend(self._assistant_lines(content, width))
            else:
                lines.extend(self._notice_lines(content, width))
        return lines

    # --- chrome ---------------------------------------------------------

    def _status_parts(self, data: dict[str, Any]) -> tuple[str, str]:
        if self._input_prompt is not None and (
            "approve" in strip_ansi(self._input_prompt).lower()
        ):
            return "! approval", _FG_WARN
        if self._busy_since is not None:
            elapsed = int(max(0.0, time.monotonic() - self._busy_since))
            return f"◇ working {elapsed}s", _FG_WARN
        state = str(data.get("provider_state") or "").lower()
        if not state:
            return "● ready", _FG_MUTED
        if state == "ready":
            return "● ready", _FG_SAGE
        if state in ("degraded", "initializing", "uninitialized"):
            return f"● {state}", _FG_WARN
        return f"● {state}", _FG_DANGER

    def _header_row(self, width: int, data: dict[str, Any]) -> str:
        workspace = str(data.get("workspace") or "")
        title = _display_path(workspace) if workspace else ""
        title = title or "session"
        status_text, status_code = self._status_parts(data)
        session = str(data.get("session") or "")
        if session and len(status_text) + len(session) + 14 >= width:
            session = ""
        session_width = (2 + len(session)) if session else 0
        max_title = max(2, width - 4 - len(status_text) - session_width)
        title = _shorten_plain(title, max_title)
        gap = max(1, width - 4 - len(title) - len(status_text) - session_width)
        pieces = [
            self._paint(" ", _BG_PANEL),
            self._paint("#", _BG_PANEL, _FG_SAGE),
            self._paint(" " + title, _BG_PANEL, _FG_TEXT, _BOLD),
            self._paint(" " * gap, _BG_PANEL),
            self._paint(status_text, _BG_PANEL, status_code),
        ]
        if session:
            pieces.append(self._paint("  " + session, _BG_PANEL, _FG_MUTED))
        pieces.append(self._paint(" ", _BG_PANEL))
        return "".join(pieces)

    def _composer_pad_row(self, width: int, bar_code: str) -> str:
        return self._paint("▌", _BG_PANEL, bar_code) + self._paint(
            " " * max(0, width - 1), _BG_PANEL
        )

    def _composer_input_row(
        self, width: int, prompt: str | None
    ) -> tuple[str, int]:
        approval = prompt is not None and "approve" in strip_ansi(prompt).lower()
        if approval:
            text = strip_ansi(prompt or "").strip()
            pieces = [
                self._paint("▌", _BG_PANEL, _FG_WARN),
                self._paint(" ", _BG_PANEL),
                self._paint("! " + text, _BG_PANEL, _FG_WARN),
            ]
            used = 4 + len(text)
            if used < width:
                pieces.append(self._paint(" " * (width - used), _BG_PANEL))
            return "".join(pieces), 4 + len(text)
        pieces = [
            self._paint("▌", _BG_PANEL, _FG_SAGE),
            self._paint(" ", _BG_PANEL),
            self._paint("›", _BG_PANEL, _FG_GOLD),
            self._paint(" ", _BG_PANEL),
        ]
        used = 4
        if used < width:
            pieces.append(self._paint(" " * (width - used), _BG_PANEL))
        return "".join(pieces), used

    def _composer_meta_row(self, width: int, data: dict[str, Any]) -> str:
        provider = _shorten_plain(
            str(data.get("provider") or "provider"),
            max(4, min(24, width // 4)),
        )
        state = _shorten_plain(
            str(data.get("provider_state") or ""),
            max(4, min(16, width // 5)),
        )
        model = _shorten_plain(
            str(data.get("model") or "(provider default)"), 60
        )
        state_code = _FG_SAGE
        lowered = state.lower()
        if lowered == "ready":
            state_code = _FG_SAGE
        elif lowered in ("degraded", "initializing", "uninitialized"):
            state_code = _FG_WARN
        elif lowered:
            state_code = _FG_DANGER
        fixed = 2 + 4 + 2 + len(provider) + (3 + len(state) if state else 0) + 3 + 6
        room = max(4, width - fixed - 1)
        model = _shorten_plain(model, room)
        pieces = [
            self._paint("▌", _BG_PANEL, _FG_SAGE),
            self._paint(" ", _BG_PANEL),
            self._paint("Sage", _BG_PANEL, _FG_SAGE, _BOLD),
            self._paint("  " + provider, _BG_PANEL, _FG_TEXT),
        ]
        used = 2 + 4 + 2 + len(provider)
        if state:
            pieces.append(self._paint(" · ", _BG_PANEL, _FG_MUTED))
            pieces.append(self._paint(state, _BG_PANEL, state_code))
            used += 3 + len(state)
        pieces.append(self._paint("   model ", _BG_PANEL, _FG_MUTED))
        pieces.append(self._paint(model, _BG_PANEL, _FG_TEXT))
        used += 9 + len(model)
        if used < width:
            pieces.append(self._paint(" " * (width - used), _BG_PANEL))
        return "".join(pieces)

    def _footer_row(
        self, width: int, approval: bool, busy: bool
    ) -> str:
        if approval:
            left = "! approval pending · y/yes allows this one action · Enter denies"
            left_code = _FG_WARN
        elif busy:
            left = "Sage is working   ·   Ctrl+C cancel"
            left_code = _FG_WARN
        else:
            left = "/help commands   ·   Enter send   ·   Ctrl+C cancel"
            left_code = _FG_MUTED
        right = "policy gates active"
        right_code = _FG_FAINT
        if right and len(left) + 1 + len(right) <= width:
            left = _shorten_plain(left, max(1, width - len(right) - 1))
            fill = max(1, width - len(left) - len(right))
            return (
                self._paint(left, left_code)
                + (" " * fill)
                + self._paint(right, right_code)
            )
        return self._paint(_shorten_plain(left, width), left_code)

    def _home_lines(self, width: int) -> list[str]:
        def centered(text: str, codes: tuple[str, ...]) -> str:
            pad = max(0, (width - len(text)) // 2)
            return " " * pad + self._paint(text, *codes)

        tagline = "Ask for a change — Sage delegates it to OpenCode under your policy."
        if len(tagline) > width - 4:
            tagline = "Ask for a change. Sage delegates it safely."
        lines = [
            centered("✦", (_FG_GOLD, _BOLD)),
            "",
            centered("G R E A T   S A G E", (_FG_SAGE, _BOLD)),
            centered("C O D E   O B S E R V A T O R Y", (_FG_GOLD, _BOLD)),
            "",
            centered(tagline, (_FG_MUTED,)),
            "",
            centered("Try asking", (_FG_FAINT,)),
        ]
        examples = [
            "review this file and explain what it does",
            "fix the failing tests",
            "add a small feature or refactor",
        ]
        block = max(len("›  " + example) for example in examples)
        pad = max(0, (width - block) // 2)
        for example in examples:
            lines.append(
                " " * pad
                + self._paint("›", _FG_SAGE, _BOLD)
                + self._paint("  " + example, _FG_TEXT)
            )
        lines.extend(
            [
                "",
                centered(
                    "/help commands   ·   /status session   ·   /model switch model",
                    (_FG_FAINT,),
                ),
            ]
        )
        return lines

    # --- rendering -------------------------------------------------------

    def render(self) -> None:
        """Repaint the whole screen."""
        if not self._active:
            return
        cols, rows = self._size()
        width, left = self._geometry(cols)
        data = self._context_data()
        transcript_top = 3
        transcript_bottom = rows - 5
        area = max(1, transcript_bottom - transcript_top + 1)

        if self._items:
            lines = self._transcript_lines(width)
            if len(lines) <= area:
                visible = lines + [""] * (area - len(lines))
            else:
                visible = lines[-area:]
        else:
            home = self._home_lines(width)
            pad = max(0, (area - len(home)) // 2)
            visible = ([""] * pad + home)[:area]

        approval = self._input_prompt is not None and (
            "approve" in strip_ansi(self._input_prompt).lower()
        )
        busy = self._busy_since is not None and self._input_prompt is None
        editing = self._input_prompt is not None

        chunks: list[str] = ["\x1b[0m" + _HIDE_CURSOR]

        def put(row: int, line: str) -> None:
            chunks.append(f"\x1b[{row};1H\x1b[2K\x1b[{row};{left + 1}H{line}")

        put(1, self._header_row(width, data))
        chunks.append("\x1b[2;1H\x1b[2K")
        for offset, line in enumerate(visible):
            row = transcript_top + offset
            if line:
                put(row, line)
            else:
                chunks.append(f"\x1b[{row};1H\x1b[2K")

        pad_row = rows - 3
        input_row = rows - 2
        meta_row = rows - 1
        footer_row = rows
        bar_code = _FG_WARN if approval else _FG_SAGE
        chunks.append(f"\x1b[{rows - 4};1H\x1b[2K")
        put(pad_row, self._composer_pad_row(width, bar_code))
        input_line, cursor_offset = self._composer_input_row(
            width, self._input_prompt
        )
        put(input_row, input_line)
        put(meta_row, self._composer_meta_row(width, data))
        put(
            footer_row,
            self._footer_row(width, approval=approval, busy=busy),
        )
        if editing:
            cursor_col = left + 1 + cursor_offset
            sgr = "\x1b[48;5;234;38;5;255m" if self.color else ""
            chunks.append(
                f"\x1b[{input_row};{cursor_col}H{sgr}{_SHOW_CURSOR}"
            )
        else:
            chunks.append(_HIDE_CURSOR)
        self._write_raw("".join(chunks))

    # --- raw output ------------------------------------------------------

    def _write_raw(self, text: str) -> None:
        try:
            self._stream.write(text)
            self._stream.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
