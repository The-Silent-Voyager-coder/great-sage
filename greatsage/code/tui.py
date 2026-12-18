"""Full-screen Observatory TUI for the interactive code terminal.

The screen is a pure presentation layer over the existing line-oriented
``CodeTerminal``: it keeps the transcript in memory, renders a fixed header,
scrollable conversation viewport, input row, and status bar inside the
terminal's alternate screen buffer, and restores the normal terminal on exit.
No security, delegation, or session-store decisions live here.

Only stdlib ANSI/VT sequences are used; when the process is not attached to an
interactive terminal, ``run_code_command`` keeps the plain line-oriented mode.
"""

from __future__ import annotations

import builtins
import re
import shutil
import sys
from collections.abc import Callable
from typing import Any, TextIO

from greatsage.code.theme import ObservatoryTheme, clean_terminal_text

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_RESET = "\x1b[0m"
_ENTER_ALT = "\x1b[?1049h\x1b[2J\x1b[H"
_LEAVE_ALT = "\x1b[0m\x1b[?25h\x1b[?1049l"
_HIDE_CURSOR = "\x1b[?25l"
_SHOW_CURSOR = "\x1b[?25h"

_STYLE_BAR = ("48;5;22", "38;5;223", "1")
_STYLE_HINT = ("48;5;236", "38;5;250")
_STYLE_CONTEXT = ("38;5;109",)
_STYLE_PROMPT_HINT = ("38;5;109",)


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

    # --- lifecycle -------------------------------------------------------

    def __enter__(self) -> ObservatoryScreen:
        self._active = True
        self._write_raw(_ENTER_ALT)
        self.render()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._active = False
        self._input_prompt = None
        self._write_raw(_LEAVE_ALT)
        farewell = ""
        for line in reversed(self._lines):
            plain = strip_ansi(line).strip()
            if "Leaving the Observatory" in plain:
                farewell = plain
                break
        if farewell:
            self._stream.write(farewell + "\n")
            self._stream.flush()

    # --- CodeTerminal I/O contract --------------------------------------

    def write(self, text: Any) -> None:
        """Append themed output (possibly multi-line) and repaint the screen."""
        rendered = "" if text is None else str(text)
        for line in rendered.splitlines() or [""]:
            self._lines.append(line)
        self._trim()
        if self._active:
            self.render()

    def ask(self, prompt: str) -> str:
        """Render the prompt on the input row, read one line, and echo it."""
        if not self._active:
            return self._input_func(prompt)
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
        if safe.strip():
            self._lines.append(prompt + safe)
            self._trim()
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

    def _trim(self) -> None:
        if len(self._lines) > self._max_lines:
            del self._lines[: len(self._lines) - self._max_lines]

    def _context_lines(self, cols: int) -> list[str]:
        data: dict[str, Any] = {}
        if self.context_provider is not None:
            try:
                raw = self.context_provider() or {}
                if isinstance(raw, dict):
                    data = raw
            except Exception:
                data = {}
        first: list[str] = []
        second: list[str] = []
        if data.get("workspace"):
            first.append(f"workspace {data['workspace']}")
        if data.get("provider"):
            state = data.get("provider_state") or ""
            provider = f"{data['provider']} · {state}" if state else str(data["provider"])
            first.append(f"provider {provider}")
        if data.get("model"):
            second.append(f"model {data['model']}")
        if data.get("session"):
            second.append(f"session {data['session']}")
        if not first and not second:
            first.append("Great Sage policy · permissions in place")
        line1 = "  " + "  │  ".join(first)
        line2 = "  " + "  │  ".join(second)
        return [_fit_plain(line1, cols), _fit_plain(line2, cols)]

    def _top_bar(self, cols: int) -> str:
        left = " ✦ GREAT SAGE  ·  CODE OBSERVATORY"
        right = "alternate-screen terminal"
        gap = max(1, cols - len(left) - len(right) - 1)
        bar = (left + (" " * gap) + right + " ")[:cols].ljust(cols)
        return self._paint(bar, *_STYLE_BAR)

    def _hint_bar(self, cols: int) -> str:
        if self._input_prompt and "approve" in strip_ansi(self._input_prompt).lower():
            hint = (
                "  Approval needed · y/yes allows this one action · "
                "Enter or anything else denies"
            )
        else:
            hint = (
                "  /help commands  ·  Enter send  ·  Ctrl+C cancel  ·  "
                "policy gates stay active"
            )
        return self._paint(_fit_plain(hint, cols), *_STYLE_HINT)

    def render(self) -> None:
        """Repaint the full screen and place the cursor on the input row."""
        if not self._active:
            return
        cols, rows = self._size()
        transcript_height = max(1, rows - 5)
        wrapped: list[str] = []
        wrap_width = max(20, cols - 1)
        for line in self._lines:
            wrapped.extend(wrap_ansi(line, wrap_width))
        visible = wrapped[-transcript_height:]
        pad = max(0, transcript_height - len(visible))
        visible = [""] * pad + visible

        context_lines = self._context_lines(cols)
        chunks: list[str] = [_HIDE_CURSOR]
        chunks.append(f"\x1b[1;1H{self._top_bar(cols)}")
        chunks.append(f"\x1b[2;1H{self._paint(context_lines[0], *_STYLE_CONTEXT)}\x1b[K")
        chunks.append(f"\x1b[3;1H{self._paint(context_lines[1], *_STYLE_CONTEXT)}\x1b[K")
        for offset, line in enumerate(visible):
            row = 4 + offset
            chunks.append(f"\x1b[{row};1H{line}{_RESET}\x1b[K")
        chunks.append(f"\x1b[{rows};1H{self._hint_bar(cols)}")
        prompt = self._input_prompt
        if prompt is None:
            prompt = self._paint(self._theme.prompt(), *_STYLE_PROMPT_HINT)
        chunks.append(f"\x1b[{rows - 1};1H{prompt}\x1b[K{_SHOW_CURSOR}")
        self._write_raw("".join(chunks))

    # --- raw output ------------------------------------------------------

    def _write_raw(self, text: str) -> None:
        try:
            self._stream.write(text)
            self._stream.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
