"""Stdlib port of OpenCode's HTML -> Markdown webfetch converter.

Behaviour and output formatting mirror the ``html-markdown.ts`` and
``extractTextFromHTML`` helpers shipped with OpenCode v2.5.1 (MIT), translated
to Python's standard library so Great Sage keeps its zero-new-dependency
policy. The converter is deliberately bounded: it caps output bytes, falls
back safely on pathological nesting, omits active/hidden content, and never
raises on malformed HTML.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Protocol

MAX_MARKDOWN_BYTES = 5 * 1024 * 1024
_CONTENT_BYTES = MAX_MARKDOWN_BYTES - 64 * 1024
_MAX_DEPTH = 10_000

_OMITTED = frozenset(
    {"script", "style", "noscript", "iframe", "object", "embed", "meta", "link", "template"}
)
_BLOCKS = frozenset(
    {
        "address",
        "article",
        "aside",
        "details",
        "dialog",
        "div",
        "dl",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "header",
        "main",
        "nav",
        "p",
        "section",
        "summary",
    }
)
_HEADINGS = frozenset({f"h{level}" for level in range(1, 7)})
_TEXT_SKIP_TAGS = frozenset({"script", "style", "noscript", "iframe", "object", "embed"})

# htmlparser2 parser tables (HTML mode).
_OPEN_IMPLIES_CLOSE: dict[str, frozenset[str]] = {
    "tr": frozenset({"tr", "th", "td"}),
    "th": frozenset({"th"}),
    "td": frozenset({"thead", "th", "td"}),
    "body": frozenset({"head", "link", "script"}),
    "li": frozenset({"li"}),
    "p": frozenset({"p"}),
    "h1": frozenset({"p"}),
    "h2": frozenset({"p"}),
    "h3": frozenset({"p"}),
    "h4": frozenset({"p"}),
    "h5": frozenset({"p"}),
    "h6": frozenset({"p"}),
    "select": frozenset(
        {"input", "option", "optgroup", "select", "button", "datalist", "textarea"}
    ),
    "input": frozenset(
        {"input", "option", "optgroup", "select", "button", "datalist", "textarea"}
    ),
    "output": frozenset(
        {"input", "option", "optgroup", "select", "button", "datalist", "textarea"}
    ),
    "button": frozenset(
        {"input", "option", "optgroup", "select", "button", "datalist", "textarea"}
    ),
    "datalist": frozenset(
        {"input", "option", "optgroup", "select", "button", "datalist", "textarea"}
    ),
    "textarea": frozenset(
        {"input", "option", "optgroup", "select", "button", "datalist", "textarea"}
    ),
    "option": frozenset({"option"}),
    "optgroup": frozenset({"optgroup", "option"}),
    "dd": frozenset({"dd", "dt"}),
    "dt": frozenset({"dd", "dt"}),
    **{tag: frozenset({"p"}) for tag in (
        "address",
        "article",
        "aside",
        "blockquote",
        "details",
        "div",
        "dl",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "header",
        "hr",
        "main",
        "nav",
        "ol",
        "pre",
        "section",
        "table",
        "ul",
    )},
    "rt": frozenset({"rt", "rp"}),
    "rp": frozenset({"rt", "rp"}),
    "tbody": frozenset({"thead", "tbody"}),
    "tfoot": frozenset({"thead", "tbody"}),
}
_VOID_ELEMENTS = frozenset(
    {
        "area",
        "base",
        "basefont",
        "br",
        "col",
        "command",
        "embed",
        "frame",
        "hr",
        "img",
        "input",
        "isindex",
        "keygen",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_FOREIGN_CONTEXT = frozenset({"math", "svg"})
_HTML_INTEGRATION = frozenset(
    {"mi", "mo", "mn", "ms", "mtext", "annotation-xml", "foreignobject", "desc", "title"}
)


def _byte_length(value: str) -> int:
    return len(value.encode("utf-8"))


def _slice_bytes(value: str, limit: int) -> str:
    """Longest prefix of ``value`` whose UTF-8 encoding fits in ``limit`` bytes."""
    if limit <= 0:
        return ""
    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return value
    return encoded[:limit].decode("utf-8", errors="ignore")


def _parse_int(value: str | None, default: int) -> int:
    """Emulate JavaScript ``Number.parseInt(value)`` for simple integers."""
    if value is None:
        return default
    match = re.match(r"^[\t\n\r ]*([+-]?\d+)", value)
    if not match:
        return default
    return int(match.group(1))


def _parse_int_optional(value: str | None) -> int | None:
    if value is None:
        return None
    match = re.match(r"^[\t\n\r ]*([+-]?\d+)", value)
    if not match:
        return None
    return int(match.group(1))


@dataclass
class _Link:
    href: str
    title: str | None = None


@dataclass
class _Marker:
    index: int
    block: int
    leading_space: bool = False
    previous: _Marker | None = None


@dataclass
class _Code:
    inline: bool
    text: str = ""
    language: str | None = None


@dataclass
class _ListState:
    ordered: bool
    next: int
    previous: _ListState | None = None


@dataclass
class _Item:
    indent: str
    previous: _Item | None = None


@dataclass
class _Table:
    start: int
    rows: list[list[str]]
    row: list[str] | None = None
    caption: str = ""
    fallback: bool = False
    previous: _Table | None = None


@dataclass
class _Cell:
    start: int


@dataclass
class _Caption:
    start: int


@dataclass
class _Details:
    open: bool
    summary: bool = False
    previous: _Details | None = None


@dataclass
class _Frame:
    suppressed: bool
    link: _Link | None = None
    suspended_link: _Link | None = None
    marker: _Marker | None = None
    code: _Code | None = None
    link_code: _Code | None = None
    resumed_code: _Code | None = None
    list: _ListState | None = None
    item: _Item | None = None
    table: _Table | None = None
    cell: _Cell | None = None
    caption: _Caption | None = None
    details: _Details | None = None


class _RawChunk:
    __slots__ = ("raw",)

    def __init__(self, raw: str) -> None:
        self.raw = raw


class _MarkdownConverter:
    def __init__(self) -> None:
        self.output: list[str | _RawChunk] = []
        self.stack: list[_Frame] = []
        self.pending_space = False
        self.pending_indent = ""
        self.last = ""
        self.quote_depth = 0
        self.needs_quote_prefix = False
        self.block_count = 0
        self.depth = 0
        self.stopped = False
        self.output_bytes = 0
        self.active_code: _Code | None = None
        self.active_link: _Link | None = None
        self.link_open = False
        self.active_marker: _Marker | None = None
        self.active_list: _ListState | None = None
        self.active_item: _Item | None = None
        self.active_table: _Table | None = None
        self.active_cell: _Cell | None = None
        self.table_depth = 0
        self.fallback_suppressed_depth = 0
        self.fallback_omitted_depth = 0
        self.active_details: _Details | None = None

    # --- output buffer ---------------------------------------------------

    def _append(self, value: str, content: bool = False) -> None:
        limit = _CONTENT_BYTES if content else MAX_MARKDOWN_BYTES
        if not value or self.output_bytes >= limit:
            return
        size = _byte_length(value)
        remaining = limit - self.output_bytes
        if size <= remaining:
            self.output.append(value)
            self.output_bytes += size
            self.last = value[-1] if value else self.last
            return
        next_value = _slice_bytes(value, remaining)
        self.output.append(next_value)
        self.output_bytes += _byte_length(next_value)
        if next_value:
            self.last = next_value[-1]

    def _append_raw(self, value: str) -> None:
        before = len(self.output)
        self._append(value)
        if len(self.output) > before:
            last_chunk = self.output[-1]
            if isinstance(last_chunk, _RawChunk):
                self.output[-1] = _RawChunk(last_chunk.raw)
            else:
                self.output[-1] = _RawChunk(last_chunk)

    def _take(self, start: int) -> str:
        chunks = self.output[start:]
        del self.output[start:]
        parts: list[str] = []
        for chunk in chunks:
            parts.append(chunk.raw if isinstance(chunk, _RawChunk) else chunk)
        value = "".join(parts)
        self.output_bytes -= _byte_length(value)
        return value

    # --- spacing / wrappers ----------------------------------------------

    def _quote_prefix(self) -> str:
        return "> " * min(8, self.quote_depth)

    def _prefix_quote(self) -> None:
        if not self.needs_quote_prefix or self.quote_depth == 0 or self.active_cell:
            return
        self._append(self._quote_prefix())
        self.needs_quote_prefix = False

    def _flush_space(self) -> None:
        if not self.pending_space:
            return
        marker = self.active_marker
        if marker and len(self.output) == marker.index + 1 and self.last not in (" ", "\n"):
            value = self.output[marker.index]
            if isinstance(value, str) or isinstance(value, _RawChunk):
                raw = value.raw if isinstance(value, _RawChunk) else value
                self.output[marker.index] = f" {raw}"
                self.output_bytes += 1
                marker.leading_space = True
                self.pending_space = False
                return
        if self.last and self.last not in ("\n", " "):
            self._append(" ")
        self.pending_space = False

    def _inline(self, value: str, open_token: bool = False, content: bool = False) -> None:
        if open_token:
            self._flush_space()
        self._prefix_quote()
        if self.pending_indent:
            self._append(self.pending_indent)
            self.pending_indent = ""
        if self.active_link and not self.link_open:
            self._append("[")
            self.link_open = True
        self._append(value, content)

    def _block(self) -> None:
        if self.active_link and self.link_open:
            self._close_link(self.active_link)
            self.link_open = False
        self.pending_space = False
        self._append("\n\n")
        self.block_count += 1
        self.needs_quote_prefix = self.quote_depth > 0
        self.pending_indent = self.active_item.indent if self.active_item else ""

    def _suspend_link(self, frame: _Frame) -> None:
        if not self.active_link:
            return
        frame.suspended_link = self.active_link
        self._block()
        self.active_link = None
        self.link_open = False

    # --- text formatting --------------------------------------------------

    def text(self, value: str) -> None:
        if self.active_code:
            self.active_code.text += value
            return
        for part in re.split(r"([\t\n\f\r ]+)", value):
            if not part:
                continue
            if re.fullmatch(r"[\t\n\f\r ]+", part):
                self.pending_space = True
                continue
            escaped = re.sub(r"([\\`*_\[\]<>|])", r"\\\1", part)
            escaped = escaped.replace("~", "\\~")
            escaped = re.sub(r"^([#+-])", r"\\\1", escaped)
            escaped = re.sub(r"^(\d+)\.", r"\1\\.", escaped)
            self._inline(escaped, True, True)

    @staticmethod
    def _destination(value: str) -> str:
        value = re.sub(r"([\\()])", r"\\\1", value)
        return re.sub(r"[\t\n\r ]+", "%20", value)

    @staticmethod
    def _title(value: str | None) -> str:
        if not value:
            return ""
        normalized = re.sub(r"[\t\n\r ]+", " ", value).strip()
        escaped = re.sub(r'([\\"])', r"\\\1", normalized)
        return f' "{escaped}"'

    def _close_link(self, link: _Link) -> None:
        self._append(f"]({self._destination(link.href)}{self._title(link.title)})")

    @staticmethod
    def _inline_marker(name: str) -> str | None:
        if name in ("strong", "b"):
            return "**"
        if name in ("em", "i"):
            return "*"
        if name in ("s", "strike", "del"):
            return "~~"
        return None

    def _finish_code(self, code: _Code) -> None:
        if code.inline and not code.text:
            return
        backticks = 0
        tildes = 0
        current_backticks = 0
        current_tildes = 0
        for character in code.text:
            current_backticks = current_backticks + 1 if character == "`" else 0
            current_tildes = current_tildes + 1 if character == "~" else 0
            backticks = max(backticks, current_backticks)
            tildes = max(tildes, current_tildes)
        if code.inline:
            fence = "`" * max(1, backticks + 1)
            self._flush_space()
            self._prefix_quote()
            available = max(
                0, _CONTENT_BYTES - self.output_bytes - len(fence.encode("utf-8")) * 2
            )
            payload = _slice_bytes(code.text, available)
            while payload:
                padding = (
                    " "
                    if re.search(r"^[ `]|[ `]$", payload)
                    and not re.fullmatch(r" +", payload)
                    else ""
                )
                size = _byte_length(payload)
                if size + len(padding) * 2 <= available:
                    self._append_raw(f"{fence}{padding}{payload}{padding}{fence}")
                    return
                payload = _slice_bytes(payload, size - 1)
            return
        if self.active_cell:
            self.text(code.text)
            return
        marker = "`" if backticks <= tildes else "~"
        length = max(3, (backticks if marker == "`" else tildes) + 1)
        fence = marker * length
        self._block()
        prefix = f"{fence}{code.language or ''}\n"
        quote = self._quote_prefix() if self.quote_depth > 0 else ""
        payload = code.text
        while True:
            candidate = prefix + payload + ("" if payload.endswith("\n") else "\n") + fence
            value = (
                re.sub(r"(?m)^", lambda _m: quote, candidate) if quote else candidate
            )
            value_bytes = _byte_length(value)
            if self.output_bytes + value_bytes <= _CONTENT_BYTES:
                self._append_raw(value)
                self._block()
                return
            if not payload:
                return
            excess = value_bytes - max(0, _CONTENT_BYTES - self.output_bytes)
            payload = _slice_bytes(
                payload, max(0, _byte_length(payload) - math.ceil(excess))
            )

    # --- parser callbacks -------------------------------------------------

    def open_tag(self, name: str, attrs: dict[str, str]) -> None:
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            if self.stack and self.stack[-1].suppressed:
                visible_parent = -1
                for index in range(len(self.stack) - 1, -1, -1):
                    if not self.stack[index].suppressed:
                        visible_parent = index
                        break
                self.fallback_suppressed_depth = visible_parent + 2
            self.active_code = None
            self.stopped = True
        if self.stopped:
            if name in _OMITTED:
                self.fallback_omitted_depth += 1
            else:
                self.pending_space = True
            return
        suppressed = (self.stack[-1].suppressed if self.stack else False) or (
            name in _OMITTED
        )
        frame = _Frame(suppressed=suppressed)
        hidden = (
            "hidden" in attrs
            or attrs.get("aria-hidden", "").lower() == "true"
            or name == "head"
        )
        details = self.active_details
        if hidden or (
            details is not None
            and not details.open
            and not details.summary
            and name != "summary"
        ):
            frame.suppressed = True
        self.stack.append(frame)
        if frame.suppressed:
            return

        if self.active_code and not self.active_code.inline:
            if name == "br":
                self.active_code.text += "\n"
            if name == "code" and attrs.get("class"):
                match = re.search(r"(?:language-|lang-)([^\s]+)", attrs["class"])
                if match:
                    self.active_code.language = match.group(1)
            return
        if name == "details":
            frame.details = _Details(
                open="open" in attrs, summary=False, previous=self.active_details
            )
            self.active_details = frame.details
            self._block()
            return
        if name == "summary":
            if details is not None:
                details.summary = True
            self._block()
            return
        if name == "pre":
            self._suspend_link(frame)
            frame.code = _Code(inline=False, text="")
            self.active_code = frame.code
            return
        if name == "code":
            if self.active_code and self.active_code.inline:
                return
            frame.code = _Code(inline=True, text="")
            self.active_code = frame.code
            return
        if name in _HEADINGS:
            self._block()
            self._inline("#" * int(name[1]) + " ")
            return
        if name in _BLOCKS:
            self._suspend_link(frame)
            if name == "p" and self.last == " ":
                return
            self._block()
            return
        if name == "br":
            self.pending_space = False
            self._inline("  \n")
            self.needs_quote_prefix = self.quote_depth > 0
            return
        if name == "hr":
            self._block()
            self._inline("---")
            self._block()
            return
        marker = self._inline_marker(name)
        if marker:
            self._inline(marker, True)
            frame.marker = _Marker(
                index=len(self.output) - 1,
                block=self.block_count,
                previous=self.active_marker,
            )
            self.active_marker = frame.marker
            return
        if name == "a":
            if (
                self.active_link is not None
                and self.active_code is not None
                and self.active_code.inline
            ):
                parent: _Frame | None = None
                for candidate in reversed(self.stack):
                    if (
                        candidate.link is self.active_link
                        and candidate.link_code is self.active_code
                    ):
                        parent = candidate
                        break
                if parent is not None:
                    self._finish_code(self.active_code)
                    if self.link_open:
                        self._close_link(self.active_link)
                    self.active_code = parent.resumed_code
                    parent.link = None
                    parent.link_code = None
                    self.active_link = None
                    self.link_open = False
            if self.active_code and self.active_code.inline:
                frame.resumed_code = self.active_code
                if self.active_code.text:
                    self._finish_code(self.active_code)
                self.active_code.text = ""
                self.active_code = None
                frame.link = _Link(
                    href=attrs.get("href", ""), title=attrs.get("title")
                )
                self.active_link = frame.link
                self.link_open = True
                self._inline("[", True)
                frame.link_code = _Code(inline=True, text="")
                self.active_code = frame.link_code
                return
            if self.active_link:
                if self.link_open:
                    self._close_link(self.active_link)
                parent = None
                for candidate in reversed(self.stack):
                    if candidate.link is self.active_link:
                        parent = candidate
                        break
                if parent is not None:
                    parent.link = None
                self.active_link = None
                self.link_open = False
            frame.link = _Link(href=attrs.get("href", ""), title=attrs.get("title"))
            self.active_link = frame.link
            self.link_open = True
            self._inline("[", True)
            return
        if name == "img":
            alt = re.sub(r"([\\\]])", r"\\\1", attrs.get("alt", ""))
            close = "]" + "(" + self._destination(attrs.get("src", "")) + (
                self._title(attrs.get("title"))
            ) + ")"
            open_token = "!["
            available = (
                _CONTENT_BYTES
                - self.output_bytes
                - _byte_length(open_token + close)
            )
            self._inline(
                f"{open_token}{_slice_bytes(alt, max(0, available))}{close}", True
            )
            return
        if name == "blockquote":
            self._suspend_link(frame)
            self._block()
            self.quote_depth += 1
            self.needs_quote_prefix = True
            return
        if name in ("ul", "ol"):
            self._suspend_link(frame)
            start = _parse_int(attrs.get("start", "1"), 1)
            frame.list = _ListState(
                ordered=name == "ol", next=start, previous=self.active_list
            )
            self.active_list = frame.list
            self._block()
            return
        if name == "li":
            self._block()
            value = _parse_int_optional(attrs.get("value"))
            if self.active_list and self.active_list.ordered and value is not None:
                self.active_list.next = value
            if self.active_list:
                marker = (
                    f"{self.active_list.next}."
                    if self.active_list.ordered
                    else "-"
                )
                if self.active_list.ordered:
                    self.active_list.next += 1
            else:
                marker = "-"
            parent_indent = self.active_item.indent if self.active_item else ""
            prefix = f"{parent_indent[:24]}{marker} "
            frame.item = _Item(indent=" " * len(prefix), previous=self.active_item)
            self.active_item = frame.item
            self.pending_indent = ""
            self._inline(prefix)
            return
        if name == "table":
            self._suspend_link(frame)
            self.table_depth += 1
            if self.table_depth == 1:
                self._block()
                frame.table = _Table(
                    start=len(self.output), rows=[], fallback=False, previous=self.active_table
                )
                self.active_table = frame.table
            else:
                self.pending_space = True
            return
        if name == "tr":
            if self.table_depth != 1:
                self.pending_space = True
                return
            if self.active_table is not None:
                self.active_table.row = []
            return
        if name in ("th", "td"):
            if self.table_depth != 1:
                self.pending_space = True
                return
            if (attrs.get("colspan") or attrs.get("rowspan")) and self.active_table:
                self.active_table.fallback = True
            frame.cell = _Cell(start=len(self.output))
            self.active_cell = frame.cell
            return
        if name == "caption":
            frame.caption = _Caption(start=len(self.output))
            return
        if name == "dt":
            self._block()
            self._inline("**")
            return
        if name == "dd":
            self._inline("\n: ")
            return

    def close_tag(self, name: str) -> None:
        self.depth -= 1
        if self.stopped:
            if self.fallback_omitted_depth > 0 and name in _OMITTED:
                self.fallback_omitted_depth -= 1
            if self.fallback_suppressed_depth > 0 and self.depth < self.fallback_suppressed_depth:
                self.fallback_suppressed_depth = 0
            return
        frame = self.stack.pop() if self.stack else None
        if frame is None or frame.suppressed:
            return
        if frame.link_code is not None:
            if self.active_link is not frame.link or not self.link_open:
                if frame.resumed_code is not None:
                    frame.resumed_code.text += frame.link_code.text
                self.active_code = frame.resumed_code
                if self.active_link is frame.link:
                    self.active_link = None
                self.link_open = False
                return
            self.active_code = None
            self._finish_code(frame.link_code)
            if frame.link is not None and self.link_open:
                self._close_link(frame.link)
            self.active_link = None
            self.link_open = False
            self.active_code = frame.resumed_code
            return
        if self.active_code and not self.active_code.inline and not frame.code:
            return
        if frame.code is not None:
            self.active_code = None
            self._finish_code(frame.code)
            if frame.suspended_link:
                self.active_link = frame.suspended_link
            return
        if name == "summary":
            if self.active_details is not None:
                self.active_details.summary = False
            self._block()
            return
        if name == "details":
            self.active_details = frame.details.previous if frame.details else None
            self._block()
            return
        if name == "dt":
            self._inline("**")
            return
        if name == "dd":
            self._block()
            return
        marker = self._inline_marker(name)
        if marker:
            trailing_space = self.pending_space
            self.pending_space = False
            if frame.marker is not None:
                self.active_marker = frame.marker.previous
            if frame.marker is not None and (
                frame.marker.block != self.block_count
                or len(self.output) == frame.marker.index + 1
            ):
                self.output[frame.marker.index] = ""
                self.pending_space = trailing_space or frame.marker.leading_space
                return
            self._inline(marker)
            self.pending_space = trailing_space or (
                frame.marker.leading_space if frame.marker else False
            )
            return
        if name == "a":
            if frame.link is not None and (
                self.active_link is frame.link or not self.active_link
            ):
                self.active_link = frame.link
                if self.link_open or (self.last and self.last != "\n"):
                    self._close_link(frame.link)
                self.link_open = False
                self.active_link = None
            return
        if name in _HEADINGS or name in _BLOCKS:
            self._block()
            if frame.suspended_link:
                self.active_link = frame.suspended_link
            return
        if name == "blockquote":
            self.quote_depth -= 1
            self._block()
            if frame.suspended_link:
                self.active_link = frame.suspended_link
            return
        if name == "li":
            self.active_item = frame.item.previous if frame.item else None
            self._block()
            return
        if name in ("ul", "ol"):
            self.active_list = frame.list.previous if frame.list else None
            self._block()
            if frame.suspended_link:
                self.active_link = frame.suspended_link
            return
        if name in ("th", "td") and self.table_depth == 1:
            self.active_cell = None
            if frame.cell is not None:
                value = self._take(frame.cell.start)
                value = re.sub(r"[\t\r\n ]+", " ", value).strip()
                value = re.sub(r"(?<!\\)\|", r"\\|", value)
                if self.active_table and self.active_table.row is not None:
                    self.active_table.row.append(value)
            return
        if name == "tr":
            if self.table_depth != 1:
                return
            if self.active_table and self.active_table.row:
                self.active_table.rows.append(self.active_table.row)
            if self.active_table:
                self.active_table.row = None
            self.pending_space = True
            return
        if name == "caption" and frame.caption is not None and self.active_table:
            value = self._take(frame.caption.start)
            self.active_table.caption = re.sub(r"[\t\r\n ]+", " ", value).strip()
            return
        if name == "table":
            self.table_depth -= 1
            if self.table_depth == 0:
                table = frame.table
                self.active_table = table.previous if table else None
                if table is not None:
                    loose = self._take(table.start)
                    loose = re.sub(r"[\t\r\n ]+", " ", loose).strip()
                    width = len(table.rows[0]) if table.rows else 0
                    rectangular = width > 0 and all(
                        len(row) == width for row in table.rows
                    )
                    if loose:
                        self._append(loose)
                        self._block()
                    if table.caption:
                        self._append(table.caption)
                        self._block()
                    if not table.fallback and rectangular:
                        prefix = (
                            (self._quote_prefix() if self.quote_depth > 0 else "")
                            + self.pending_indent
                        )
                        self.pending_indent = ""
                        self._append(
                            f"{prefix}| {' | '.join(table.rows[0])} |\n"
                            f"{prefix}|{' --- |' * width}"
                        )
                        for row in table.rows[1:]:
                            self._append(f"\n{prefix}| {' | '.join(row)} |")
                    else:
                        for index, row in enumerate(table.rows):
                            if index > 0:
                                self._block()
                            self._append(f"{' | '.join(row)}")
                self._block()
                if frame.suspended_link:
                    self.active_link = frame.suspended_link
                return
            self.pending_space = True

    def text_event(self, value: str) -> None:
        if self.stopped:
            if self.fallback_suppressed_depth == 0 and self.fallback_omitted_depth == 0:
                self.text(value)
            return
        if self.stack and self.stack[-1].suppressed:
            return
        self.text(value)

    # --- final normalization ----------------------------------------------

    def finish(self) -> str:
        normalized: list[str] = []
        pending_text = ""

        def flush_text() -> None:
            nonlocal pending_text
            if not pending_text:
                return
            text = re.sub(
                r"[ \t]+\n",
                lambda match: "  \n" if match.group(0).startswith("  ") else "\n",
                pending_text,
            )
            text = re.sub(r"\n{3,}", "\n\n", text)
            lines = text.split("\n")
            rendered: list[str] = []
            for index, line in enumerate(lines):
                if line:
                    rendered.append(line)
                    continue
                before_match = (
                    re.match(r"^(?:> )+", lines[index - 1]) if index > 0 else None
                )
                after_match = (
                    re.match(r"^(?:> )+", lines[index + 1])
                    if index + 1 < len(lines)
                    else None
                )
                if not before_match or not after_match:
                    rendered.append(line)
                    continue
                before = before_match.group(0)
                after = after_match.group(0)
                if len(before) == len(after):
                    rendered.append(line)
                    continue
                prefix = "> " * (min(len(before), len(after)) // 2)
                rendered.append(prefix.rstrip())
            normalized.append("\n".join(rendered))
            pending_text = ""

        for chunk in self.output:
            if isinstance(chunk, _RawChunk):
                flush_text()
                normalized.append(chunk.raw)
            else:
                pending_text += chunk
        flush_text()
        joined = "".join(normalized).strip()
        return _slice_bytes(joined, MAX_MARKDOWN_BYTES)


class _EventSink(Protocol):
    def open_tag(self, name: str, attrs: dict[str, str]) -> None: ...
    def close_tag(self, name: str) -> None: ...
    def text_event(self, value: str) -> None: ...


class _Html2Events(HTMLParser):
    """HTMLParser wrapper that emits htmlparser2-style open/close events."""

    def __init__(self, converter: _EventSink) -> None:
        super().__init__(convert_charrefs=True)
        self._converter = converter
        self._open_tags: list[str] = []
        self._foreign: list[bool] = []

    def _pop_foreign(self, name: str) -> None:
        if name in _FOREIGN_CONTEXT or name in _HTML_INTEGRATION:
            if self._foreign:
                self._foreign.pop()

    def _start(self, tag: str, attrs: list[tuple[str, str | None]], self_closing: bool) -> None:
        name = tag.lower()
        attrs_dict = {
            attr_name.lower(): (value if value is not None else "")
            for attr_name, value in attrs
        }
        implied = _OPEN_IMPLIES_CLOSE.get(name)
        if implied:
            while self._open_tags and self._open_tags[-1] in implied:
                closed = self._open_tags.pop()
                self._pop_foreign(closed)
                self._converter.close_tag(closed)
        if name in _FOREIGN_CONTEXT:
            self._foreign.append(True)
        elif name in _HTML_INTEGRATION:
            self._foreign.append(False)
        is_void = name in _VOID_ELEMENTS
        if not is_void:
            self._open_tags.append(name)
        self._converter.open_tag(name, attrs_dict)
        if is_void:
            self._converter.close_tag(name)
        elif self_closing and self._foreign and self._foreign[-1]:
            popped = self._open_tags.pop()
            self._pop_foreign(popped)
            self._converter.close_tag(popped)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, self_closing=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, self_closing=True)

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name == "br":
            self._converter.open_tag("br", {})
            self._converter.close_tag("br")
            return
        if name in _VOID_ELEMENTS:
            return
        self._pop_foreign(name)
        if name in self._open_tags:
            index = len(self._open_tags) - 1 - self._open_tags[::-1].index(name)
            while len(self._open_tags) - 1 >= index:
                popped = self._open_tags.pop()
                self._converter.close_tag(popped)
            return
        if name == "p":
            self._converter.open_tag("p", {})
            self._converter.close_tag("p")

    def handle_data(self, data: str) -> None:
        self._converter.text_event(data)

    def close(self) -> None:
        super().close()
        while self._open_tags:
            popped = self._open_tags.pop()
            self._pop_foreign(popped)
            self._converter.close_tag(popped)


def convert_html_to_markdown(html_text: str) -> str:
    """Convert HTML to bounded, readable Markdown (OpenCode-compatible)."""
    converter = _MarkdownConverter()
    parser = _Html2Events(converter)
    try:
        for start in range(0, len(html_text), 64 * 1024):
            parser.feed(html_text[start : start + 64 * 1024])
        parser.close()
    except Exception:  # pragma: no cover - defensive: parser glitches degrade
        try:
            parser.close()
        except Exception:
            pass
    return converter.finish()


class _TextExtractor:
    def __init__(self) -> None:
        self._text = ""
        self.skip_depth = 0

    def open_tag(self, name: str, attrs: dict[str, str]) -> None:
        del attrs
        if self.skip_depth > 0 or name in _TEXT_SKIP_TAGS:
            self.skip_depth += 1

    def text_event(self, value: str) -> None:
        if self.skip_depth == 0:
            self._text += value

    def close_tag(self, name: str) -> None:
        del name
        if self.skip_depth > 0:
            self.skip_depth -= 1


def extract_text_from_html(html_text: str) -> str:
    """Return visible text with OpenCode's skip rules, trimmed."""
    extractor = _TextExtractor()
    parser = _Html2Events(extractor)
    try:
        for start in range(0, len(html_text), 64 * 1024):
            parser.feed(html_text[start : start + 64 * 1024])
        parser.close()
    except Exception:  # pragma: no cover - defensive
        try:
            parser.close()
        except Exception:
            pass
    return extractor._text.strip()


def is_textual_mime(mime: str) -> bool:
    """OpenCode's Mime.isTextual predicate (mime is a lowercase essence)."""
    return (
        not mime
        or mime.startswith("text/")
        or mime == "application/json"
        or mime.endswith("+json")
        or mime == "application/xml"
        or mime.endswith("+xml")
        or mime == "application/javascript"
        or mime == "application/x-javascript"
    )


def is_image_attachment_mime(mime: str) -> bool:
    """OpenCode's unsupported image check (SVG and fastbidsheet excluded)."""
    return (
        mime.startswith("image/")
        and mime != "image/svg+xml"
        and mime != "image/vnd.fastbidsheet"
    )
