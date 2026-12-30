"""Browser tools: open validated public URLs and searches in Google Chrome.

These tools end the "browser" category reservation. They do not automate page
content yet: they hand Chrome one validated ``http(s)`` URL, which opens a tab
(or a window when Chrome is not already running). Structured page control
(CDP) is a later increment.

Security posture:

- Only absolute ``http(s)`` URLs without credentials are accepted.
- The host must resolve to public addresses (loopback, private, link-local,
  metadata, and reserved targets are refused), reusing the network policy.
- Chrome is launched with an explicit argument vector — never a shell — and
  no environment variables are passed through this tool.
- Both tools are MEDIUM risk and therefore ASK-gated in normal mode.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import urllib.parse
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from greatsage.tools import network_security
from greatsage.tools.models import BaseTool, ToolCategory, ToolContext, ToolResult, ToolRisk

_MAX_URL_CHARS = 2048
_MAX_QUERY_CHARS = 500
_SEARCH_URL = "https://duckduckgo.com/?q="


def _failure(tool_id: str, error: str) -> ToolResult:
    return ToolResult(request_id="", tool_id=tool_id, success=False, error=error)


def _validated_url(value: object, tool_id: str) -> tuple[str | None, str | None]:
    try:
        url = network_security.validate_http_url(value)
    except network_security.NetworkTargetError as exc:
        return None, f"{tool_id} refuses {exc}"
    if len(url) > _MAX_URL_CHARS:
        return None, f"{tool_id} url is capped at {_MAX_URL_CHARS} characters"
    return url, None


def find_chrome(
    *,
    which: Callable[[str], str | None] | None = None,
    environ: Mapping[str, str] | None = None,
    platform: str | None = None,
) -> str | None:
    """Locate Chrome without modifying PATH or launching a shell.

    PATH is checked first, then the Windows App Paths registry entry, then the
    standard per-machine and per-user install directories. Returns ``None``
    when Chrome is not installed; callers must fail with a clear message
    instead of silently opening a different browser.
    """
    lookup = which or shutil.which
    for name in ("chrome.exe", "chrome"):
        found = lookup(name)
        if found:
            return found

    env = os.environ if environ is None else environ
    current_platform = sys.platform if platform is None else platform
    if current_platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe",
            ) as key:
                value, _kind = winreg.QueryValueEx(key, "")
            if isinstance(value, str) and value and Path(value).is_file():
                return value
        except (ImportError, OSError):
            pass

    roots = (
        env.get("PROGRAMFILES"),
        env.get("PROGRAMFILES(X86)"),
        env.get("LOCALAPPDATA"),
    )
    for root in roots:
        if not root:
            continue
        candidate = Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def _spawn_chrome(chrome: str, url: str) -> int:
    """Start Chrome with one URL; the process is detached from tool output."""
    process = subprocess.Popen(
        [chrome, url],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    return process.pid


def _launch(url: str, tool_id: str) -> tuple[dict[str, Any] | None, str | None]:
    chrome = find_chrome()
    if chrome is None:
        return None, (
            f"{tool_id} could not find Google Chrome; install Chrome or add "
            "chrome.exe to PATH"
        )
    try:
        pid = _spawn_chrome(chrome, url)
    except OSError as exc:
        return None, f"{tool_id} could not start Chrome: {exc}"
    return {"url": url, "browser": "chrome", "launched": True, "pid": pid}, None


class BrowserOpenTool(BaseTool):
    id = "browser.open"
    name = "Open a URL in Chrome"
    description = (
        "Open one validated public http(s) URL in a Google Chrome tab "
        "(acts on the desktop; ASK-gated)."
    )
    version = "1.0.0"
    risk_level = ToolRisk.MEDIUM
    category = ToolCategory.BROWSER
    capabilities = ("navigate",)
    input_schema = {
        "type": "object",
        "properties": {"url": {"type": "string"}},
        "required": ["url"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string"},
            "browser": {"type": "string"},
            "launched": {"type": "boolean"},
            "pid": {"type": "integer"},
        },
        "required": ["url", "browser", "launched"],
    }

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        url, error = _validated_url(arguments.get("url"), self.id)
        if error is not None or url is None:
            return _failure(self.id, error or "invalid url")
        output, launch_error = _launch(url, self.id)
        if launch_error is not None or output is None:
            return _failure(self.id, launch_error or "launch failed")
        return ToolResult(request_id="", tool_id=self.id, success=True, output=output)


class BrowserSearchTool(BaseTool):
    id = "browser.search"
    name = "Search the web in Chrome"
    description = (
        "Open a DuckDuckGo search for a query in a Google Chrome tab "
        "(acts on the desktop; ASK-gated). Opens a tab for the user and "
        "returns only the URL; it does NOT return search results. Use "
        "network.search when you need to read results."
    )
    version = "1.0.0"
    risk_level = ToolRisk.MEDIUM
    category = ToolCategory.BROWSER
    capabilities = ("navigate", "search")
    input_schema = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "url": {"type": "string"},
            "browser": {"type": "string"},
            "launched": {"type": "boolean"},
            "pid": {"type": "integer"},
        },
        "required": ["query", "url", "browser", "launched"],
    }

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            return _failure(self.id, "browser.search requires a non-empty query")
        query = " ".join(query.split())
        if len(query) > _MAX_QUERY_CHARS:
            return _failure(
                self.id, f"browser.search query is capped at {_MAX_QUERY_CHARS} characters"
            )
        url, error = _validated_url(_SEARCH_URL + urllib.parse.quote_plus(query), self.id)
        if error is not None or url is None:
            return _failure(self.id, error or "invalid search url")
        output, launch_error = _launch(url, self.id)
        if launch_error is not None or output is None:
            return _failure(self.id, launch_error or "launch failed")
        output["query"] = query
        return ToolResult(request_id="", tool_id=self.id, success=True, output=output)
