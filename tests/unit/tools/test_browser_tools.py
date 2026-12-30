"""Browser tool tests (offline): URL policy, Chrome discovery, launch seam."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from greatsage.tools import browser_tools
from greatsage.tools.browser_tools import BrowserOpenTool, BrowserSearchTool, find_chrome
from greatsage.tools.defaults import DEFAULT_TOOL_CLASSES
from greatsage.tools.models import ToolCategory, ToolContext, ToolRisk


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve public names to a public address; keep private ones private."""

    def resolver(host: str, port: int | None = None) -> tuple[str, ...]:
        if host in ("localhost", "internal.example", "127.0.0.1"):
            return ("127.0.0.1",)
        return ("93.184.216.34",)

    monkeypatch.setattr(
        "greatsage.tools.network_security.resolve_host", resolver
    )


def _context() -> ToolContext:
    return ToolContext(
        working_directory=Path("."),
        environment={},
        timeout_seconds=5.0,
        max_output_bytes=65536,
    )


def test_tools_are_registered_and_medium_risk() -> None:
    ids = {cls.id for cls in DEFAULT_TOOL_CLASSES}
    assert {"browser.open", "browser.search"} <= ids
    for tool in (BrowserOpenTool(), BrowserSearchTool()):
        assert tool.category is ToolCategory.BROWSER
        assert tool.risk_level is ToolRisk.MEDIUM


def test_find_chrome_prefers_path(monkeypatch: pytest.MonkeyPatch) -> None:
    found = find_chrome(
        which=lambda name: r"C:\Tools\chrome.exe" if name == "chrome.exe" else None,
        environ={},
        platform="win32",
    )
    assert found == r"C:\Tools\chrome.exe"


def test_find_chrome_uses_standard_install_dir(tmp_path: Path) -> None:
    chrome = tmp_path / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.write_bytes(b"MZ")
    found = find_chrome(
        which=lambda name: None,
        environ={"PROGRAMFILES": str(tmp_path)},
        platform="linux",
    )
    assert found == str(chrome)


def test_find_chrome_returns_none_when_missing() -> None:
    assert find_chrome(which=lambda name: None, environ={}, platform="linux") is None


@pytest.mark.parametrize(
    "url",
    [
        "file:///C:/Windows/System32/calc.exe",
        "javascript:alert(1)",
        "data:text/html,<h1>x</h1>",
        "chrome://settings",
        "http://127.0.0.1/",
        "http://localhost/",
        "http://internal.example/",
        "https://user:pass@example.com/",
        "https://",
        "",
        "ftp://example.com/file",
    ],
)
def test_open_rejects_unsafe_urls(url: str) -> None:
    result = BrowserOpenTool().execute({"url": url}, _context())
    assert result.success is False
    assert result.error


def test_open_rejects_overlong_url() -> None:
    result = BrowserOpenTool().execute(
        {"url": "https://example.com/" + "a" * 3000}, _context()
    )
    assert result.success is False
    assert "capped" in (result.error or "")


def test_open_launches_chrome_with_validated_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def fake_spawn(chrome: str, url: str) -> int:
        seen["chrome"] = chrome
        seen["url"] = url
        return 4242

    monkeypatch.setattr(browser_tools, "find_chrome", lambda: r"C:\Chrome\chrome.exe")
    monkeypatch.setattr(browser_tools, "_spawn_chrome", fake_spawn)

    result = BrowserOpenTool().execute(
        {"url": "  https://example.com/path?q=1  "}, _context()
    )

    assert result.success is True
    assert result.output["url"] == "https://example.com/path?q=1"
    assert result.output["browser"] == "chrome"
    assert result.output["launched"] is True
    assert result.output["pid"] == 4242
    assert seen == {
        "chrome": r"C:\Chrome\chrome.exe",
        "url": "https://example.com/path?q=1",
    }


def test_open_fails_when_chrome_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_tools, "find_chrome", lambda: None)
    result = BrowserOpenTool().execute({"url": "https://example.com/"}, _context())
    assert result.success is False
    assert "could not find Google Chrome" in (result.error or "")


def test_open_reports_launch_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_tools, "find_chrome", lambda: r"C:\Chrome\chrome.exe")
    monkeypatch.setattr(
        browser_tools,
        "_spawn_chrome",
        lambda chrome, url: (_ for _ in ()).throw(OSError("denied")),
    )
    result = BrowserOpenTool().execute({"url": "https://example.com/"}, _context())
    assert result.success is False
    assert "could not start Chrome" in (result.error or "")


def test_search_builds_a_duckduckgo_url(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}

    def fake_spawn(chrome: str, url: str) -> int:
        seen["url"] = url
        return 7

    monkeypatch.setattr(browser_tools, "find_chrome", lambda: r"C:\Chrome\chrome.exe")
    monkeypatch.setattr(browser_tools, "_spawn_chrome", fake_spawn)

    result = BrowserSearchTool().execute(
        {"query": "  great   sage & ai  "}, _context()
    )

    assert result.success is True
    assert result.output["query"] == "great sage & ai"
    assert result.output["url"] == (
        "https://duckduckgo.com/?q=great+sage+%26+ai"
    )
    assert seen["url"] == result.output["url"]


@pytest.mark.parametrize("query", ["", "   ", 42])
def test_search_rejects_empty_or_non_string_queries(query: object) -> None:
    result = BrowserSearchTool().execute({"query": query}, _context())
    assert result.success is False


def test_search_rejects_overlong_query() -> None:
    result = BrowserSearchTool().execute({"query": "x" * 501}, _context())
    assert result.success is False
    assert "capped" in (result.error or "")
