"""network.research tool tests (parallel bounded search + fetch fan-out)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from greatsage.tools import research_tools
from greatsage.tools.models import ToolCategory, ToolContext, ToolRisk
from greatsage.tools.network_tools import _FetchedPage
from greatsage.tools.research_tools import (
    MAX_FETCH_PAGES,
    MAX_QUERIES,
    NetworkResearchTool,
)


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_security.resolve_host",
        lambda host, port=None: ("93.184.216.34",),
    )


def _context(**overrides: Any) -> ToolContext:
    values: dict[str, Any] = {
        "working_directory": Path("."),
        "environment": {},
        "timeout_seconds": 10.0,
        "max_output_bytes": 65536,
    }
    values.update(overrides)
    return ToolContext(**values)


def _result(url: str, title: str = "T") -> dict[str, str]:
    return {"title": title, "url": url, "snippet": "snippet"}


def test_declaration_matches_network_policy() -> None:
    tool = NetworkResearchTool()
    assert tool.id == "network.research"
    assert tool.risk_level is ToolRisk.MEDIUM
    assert tool.category is ToolCategory.NETWORK
    assert tool.input_schema["required"] == ["queries"]
    assert "network.webfetch" in tool.description


def test_parallel_search_and_deduplicated_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    searched: list[tuple[str, int, float]] = []

    def fake_search(query: str, max_results: int, timeout: float) -> dict[str, Any]:
        searched.append((query, max_results, timeout))
        if query == "alpha topic":
            return {
                "query": query,
                "url": "https://search.example/?q=alpha",
                "count": 3,
                "results": [
                    _result("https://shared.example/page", "Shared"),
                    _result("https://alpha.example/one", "Alpha one"),
                    _result("https://alpha.example/two", "Alpha two"),
                ],
                "error": None,
            }
        return {
            "query": query,
            "url": "https://search.example/?q=beta",
            "count": 2,
            "results": [
                _result("https://shared.example/page", "Shared again"),
                _result("https://beta.example/page", "Beta"),
            ],
            "error": None,
        }

    fetched: list[tuple[str, float, int]] = []

    def fake_fetch(url: str, timeout: float, excerpt_chars: int) -> dict[str, Any]:
        fetched.append((url, timeout, excerpt_chars))
        return {
            "url": url,
            "final_url": url,
            "ok": True,
            "content_type": "text/html",
            "excerpt": f"content of {url}",
            "truncated": False,
        }

    monkeypatch.setattr(research_tools, "_search_one", fake_search)
    monkeypatch.setattr(research_tools, "_fetch_one", fake_fetch)

    result = NetworkResearchTool().execute(
        {
            "queries": ["  alpha   topic ", "beta topic", "ALPHA TOPIC"],
            "results_per_query": 5,
            "fetch_top": 2,
        },
        _context(),
    )
    assert result.success is True and result.output is not None
    output = result.output
    # duplicate query (case/space-insensitive) was dropped
    assert [q["query"] for q in output["queries"]] == ["alpha topic", "beta topic"]
    assert output["results_per_query"] == 5
    assert output["fetch_top"] == 2
    assert sorted(searched) == [
        ("alpha topic", 5, 5.0),
        ("beta topic", 5, 5.0),
    ]
    # shared URL fetched once; total capped at 2 per query and deduped
    assert [p["url"] for p in output["pages"]] == [
        "https://shared.example/page",
        "https://alpha.example/one",
        "https://beta.example/page",
    ]
    assert output["fetched"] == 3
    assert all(p["ok"] is True for p in output["pages"])
    assert output["pages"][0]["title"] == "Shared"
    # every fetch received the excerpt bound derived from the output budget
    assert all(entry[2] == 1200 for entry in fetched)


def test_fetch_cap_and_dedup_across_queries(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_search(query: str, max_results: int, timeout: float) -> dict[str, Any]:
        return {
            "query": query,
            "url": "https://search.example/",
            "count": max_results,
            "results": [
                _result(f"https://site{query}.example/{i}") for i in range(max_results)
            ],
            "error": None,
        }

    fetched_urls: list[str] = []

    def fake_fetch(url: str, timeout: float, excerpt_chars: int) -> dict[str, Any]:
        fetched_urls.append(url)
        return {
            "url": url,
            "ok": True,
            "content_type": "text/html",
            "excerpt": "x",
            "truncated": False,
        }

    monkeypatch.setattr(research_tools, "_search_one", fake_search)
    monkeypatch.setattr(research_tools, "_fetch_one", fake_fetch)
    result = NetworkResearchTool().execute(
        {
            "queries": ["a", "b", "c", "d"],
            "results_per_query": 8,
            "fetch_top": 3,
        },
        _context(),
    )
    assert result.success is True and result.output is not None
    # 4 queries x 3 top = 12 candidates, capped to 6 total pages
    assert len(fetched_urls) == MAX_FETCH_PAGES
    assert result.output["fetched"] == MAX_FETCH_PAGES
    assert all(p["title"] for p in result.output["pages"])


def test_fetch_top_zero_skips_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        research_tools,
        "_search_one",
        lambda q, n, t: {
            "query": q,
            "url": "https://search.example/",
            "count": 1,
            "results": [_result("https://example.com/a")],
            "error": None,
        },
    )
    monkeypatch.setattr(
        research_tools,
        "_fetch_one",
        lambda *a: (_ for _ in ()).throw(AssertionError("should not fetch")),
    )
    result = NetworkResearchTool().execute(
        {"queries": ["q"], "fetch_top": 0}, _context()
    )
    assert result.success is True and result.output is not None
    assert result.output["pages"] == [] and result.output["fetched"] == 0


def test_partial_query_failure_and_page_failure_stay_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_search(query: str, max_results: int, timeout: float) -> dict[str, Any]:
        if query == "broken":
            return {
                "query": query,
                "count": 0,
                "results": [],
                "error": "network.search failed: dns",
            }
        return {
            "query": query,
            "url": "https://search.example/",
            "count": 1,
            "results": [_result("https://example.com/ok"), _result("https://example.com/bad")],
            "error": None,
        }

    def fake_fetch(url: str, timeout: float, excerpt_chars: int) -> dict[str, Any]:
        if url.endswith("/bad"):
            return {"url": url, "ok": False, "error": "StatusCode: non 2xx status code (404 GET x)"}
        return {
            "url": url,
            "ok": True,
            "content_type": "text/html",
            "excerpt": "fine",
            "truncated": False,
        }

    monkeypatch.setattr(research_tools, "_search_one", fake_search)
    monkeypatch.setattr(research_tools, "_fetch_one", fake_fetch)
    result = NetworkResearchTool().execute(
        {"queries": ["broken", "good"], "fetch_top": 2}, _context()
    )
    assert result.success is True and result.output is not None
    errors = {q["query"]: q["error"] for q in result.output["queries"]}
    assert "dns" in errors["broken"] and errors["good"] is None
    pages = {p["url"]: p for p in result.output["pages"]}
    assert pages["https://example.com/ok"]["ok"] is True
    assert pages["https://example.com/bad"]["ok"] is False
    assert "404" in pages["https://example.com/bad"]["error"]


def test_all_queries_failing_fails_the_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        research_tools,
        "_search_one",
        lambda q, n, t: {
            "query": q,
            "count": 0,
            "results": [],
            "error": "network.search failed: down",
        },
    )
    result = NetworkResearchTool().execute({"queries": ["a", "b"]}, _context())
    assert result.success is False
    assert "network.research failed" in (result.error or "")
    assert result.output is None


def test_query_exception_is_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_search(query: str, max_results: int, timeout: float) -> dict[str, Any]:
        if query == "boom":
            raise RuntimeError("unexpected")
        return {"query": query, "count": 0, "results": [], "error": None}

    monkeypatch.setattr(research_tools, "_search_one", fake_search)
    result = NetworkResearchTool().execute(
        {"queries": ["boom", "fine"], "fetch_top": 0}, _context()
    )
    assert result.success is True and result.output is not None
    by_query = {q["query"]: q for q in result.output["queries"]}
    assert by_query["boom"]["error"] and by_query["fine"]["error"] is None


def test_fetch_one_redacts_and_truncates(monkeypatch: pytest.MonkeyPatch) -> None:
    page = _FetchedPage(
        final_url="https://example.com/final",
        content_type="text/html; charset=utf-8",
        body=b"<h1>Title</h1><p>hello sk-ABCDEFGHIJKLMNOPQRSTUV world</p>",
    )
    monkeypatch.setattr(research_tools, "_fetch_webfetch", lambda url, fmt, timeout: page)
    result = research_tools._fetch_one("https://example.com/a", 5.0, 25)
    assert result["ok"] is True
    assert result["final_url"] == "https://example.com/final"
    assert result["truncated"] is True
    assert "sk-ABCDEFGHIJKLMNOPQRSTUV" not in result["excerpt"]
    assert "REDACTED" in result["excerpt"]
    assert len(result["excerpt"]) == 25


def test_fetch_one_failure_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(url: str, fmt: str, timeout: float) -> Any:
        raise RuntimeError("kaboom")

    monkeypatch.setattr(research_tools, "_fetch_webfetch", boom)
    result = research_tools._fetch_one("https://example.com/a", 5.0, 100)
    assert result["ok"] is False
    assert "kaboom" in result["error"]


def test_fetch_one_rejects_private_target_before_fetching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []
    monkeypatch.setattr(
        "greatsage.tools.network_security.resolve_host",
        lambda host, port=None: ("10.0.0.5",),
    )
    monkeypatch.setattr(
        research_tools,
        "_fetch_webfetch",
        lambda *a: called.append("x") or None,
    )
    result = research_tools._fetch_one("https://internal.example/", 5.0, 100)
    assert result["ok"] is False
    assert "non-public" in result["error"]
    assert called == []


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"queries": "nope"},
        {"queries": []},
        {"queries": ["ok", ""]},
        {"queries": ["ok", 3]},
        {"queries": ["x" * 201]},
        {"queries": ["ok"] * (MAX_QUERIES + 1)},
        {"queries": ["ok"], "results_per_query": "3"},
        {"queries": ["ok"], "results_per_query": True},
        {"queries": ["ok"], "fetch_top": False},
    ],
)
def test_invalid_arguments_fail_closed(arguments: dict[str, Any]) -> None:
    result = NetworkResearchTool().execute(arguments, _context())
    assert result.success is False
    assert result.error


def test_output_fitting_shrinks_excerpts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        research_tools,
        "_search_one",
        lambda q, n, t: {
            "query": q,
            "url": "https://search.example/",
            "count": 1,
            "results": [_result("https://example.com/a")],
            "error": None,
        },
    )
    monkeypatch.setattr(
        research_tools,
        "_fetch_one",
        lambda url, timeout, excerpt_chars: {
            "url": url,
            "ok": True,
            "content_type": "text/html",
            "excerpt": "a" * 800,
            "truncated": False,
        },
    )
    result = NetworkResearchTool().execute(
        {"queries": ["q"], "fetch_top": 1}, _context(max_output_bytes=1024)
    )
    assert result.success is True and result.output is not None
    page = result.output["pages"][0]
    assert len(page["excerpt"]) < 800
    assert page["truncated"] is True
    assert len(research_tools.json.dumps(result.output)) <= 1024


def test_timeout_and_excerpt_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[float, int]] = []

    def fake_search(query: str, max_results: int, timeout: float) -> dict[str, Any]:
        seen.append((timeout, 0))
        return {
            "query": query,
            "url": "https://search.example/",
            "count": 1,
            "results": [_result("https://example.com/a")],
            "error": None,
        }

    def fake_fetch(url: str, timeout: float, excerpt_chars: int) -> dict[str, Any]:
        seen.append((timeout, excerpt_chars))
        return {"url": url, "ok": True, "excerpt": "x", "truncated": False}

    monkeypatch.setattr(research_tools, "_search_one", fake_search)
    monkeypatch.setattr(research_tools, "_fetch_one", fake_fetch)
    NetworkResearchTool().execute(
        {"queries": ["q"], "fetch_top": 1},
        _context(timeout_seconds=300.0, max_output_bytes=4096),
    )
    assert seen[0] == (15.0, 0)
    assert seen[1][0] == 15.0
    assert seen[1][1] == 409
