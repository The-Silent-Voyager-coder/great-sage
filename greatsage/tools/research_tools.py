"""Parallel web research tool (network.research).

Runs 1-4 search queries concurrently, then fetches the top result pages
concurrently and returns one merged, redacted brief with citations. It is a
bounded fan-out over the same public-target rules as network.search and
network.webfetch: every URL is validated public-only before fetch, every
network call has a deadline, the total fetched-page count is capped, and
secrets are redacted from excerpts. Read-only; ASK-gated as MEDIUM risk.
"""

from __future__ import annotations

import concurrent.futures
import copy
import json
import time
from typing import Any

from greatsage.tools.models import (
    BaseTool,
    ToolCategory,
    ToolContext,
    ToolResult,
    ToolRisk,
)
from greatsage.tools.network_tools import (
    _convert_webfetch_content,
    _fetch_webfetch,
    _validate_webfetch_url,
    search_web,
)
from greatsage.tools.redaction import redact_secrets

MAX_QUERIES = 4
MAX_QUERY_CHARS = 200
DEFAULT_RESULTS_PER_QUERY = 4
MAX_RESULTS_PER_QUERY = 8
DEFAULT_FETCH_TOP = 2
MAX_FETCH_TOP = 3
MAX_FETCH_PAGES = 6
DEFAULT_EXCERPT_CHARS = 1200
MIN_EXCERPT_CHARS = 160
MAX_WORKERS = 4
MAX_CALL_TIMEOUT_SECONDS = 15.0
_ERROR_MAX_CHARS = 200


def _search_one(query: str, max_results: int, timeout: float) -> dict[str, Any]:
    """One search query -> per-query result block (never raises)."""
    url, results, error = search_web(query, max_results, timeout)
    if error is not None or results is None:
        return {
            "query": query,
            "count": 0,
            "results": [],
            "error": (error or "search failed")[: _ERROR_MAX_CHARS],
        }
    return {
        "query": query,
        "url": url or "",
        "count": len(results),
        "results": results[:max_results],
        "error": None,
    }


def _fetch_one(url: str, timeout: float, excerpt_chars: int) -> dict[str, Any]:
    """Fetch one validated public page as a redacted markdown excerpt."""
    try:
        safe_url = _validate_webfetch_url(url)
        fetched = _fetch_webfetch(safe_url, "markdown", timeout)
        decoded = fetched.body.decode("utf-8", errors="replace")
        converted = _convert_webfetch_content(decoded, fetched.content_type, "markdown")
        redacted = redact_secrets(converted)
        text = redacted if isinstance(redacted, str) else converted
    except Exception as exc:  # bounded page error, never fails the whole brief
        return {
            "url": url,
            "ok": False,
            "error": (redact_secrets(str(exc)) or "")[: _ERROR_MAX_CHARS],
        }
    return {
        "url": url,
        "final_url": fetched.final_url,
        "ok": True,
        "content_type": fetched.content_type[:120],
        "excerpt": text[:excerpt_chars],
        "truncated": len(text) > excerpt_chars,
    }


def _parallel(
    func: Any,
    tasks: list[tuple[Any, ...]],
    workers: int,
) -> list[Any]:
    """Run tasks in a bounded thread pool, preserving input order."""
    if not tasks:
        return []
    count = max(1, min(MAX_WORKERS, workers, len(tasks)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=count) as pool:
        futures = [pool.submit(func, *args) for args in tasks]
        results: list[Any] = []
        for future in futures:
            try:
                results.append(future.result())
            except Exception as exc:  # isolated per task; callers record it
                results.append(exc)
        return results


def _fit_research_output(output: dict[str, Any], limit: int) -> dict[str, Any]:
    """Shrink page excerpts (binary search) so the JSON fits the output cap."""
    if len(json.dumps(output)) <= limit:
        return output
    pages = output.get("pages")
    if not isinstance(pages, list):
        return output
    max_len = max(
        (len(p.get("excerpt", "")) for p in pages if isinstance(p, dict)),
        default=0,
    )
    if max_len <= 0:
        return output
    lo, hi, best = 0, max_len, None
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = copy.deepcopy(output)
        for page in candidate["pages"]:
            excerpt = page.get("excerpt")
            if isinstance(excerpt, str) and len(excerpt) > mid:
                suffix = "[truncated]" if mid else ""
                page["excerpt"] = excerpt[:mid] + suffix
                page["truncated"] = True
        if len(json.dumps(candidate)) <= limit:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    return best if best is not None else output


class NetworkResearchTool(BaseTool):
    id = "network.research"
    name = "Web research (parallel)"
    description = (
        "Research a topic with 1-4 web search queries in parallel, then fetch "
        "the top results into short redacted excerpts with citations. Use "
        "this for multi-angle or deep research before writing; for a single "
        "known page use network.webfetch. Public targets only; ASK-gated."
    )
    version = "1.0.0"
    risk_level = ToolRisk.MEDIUM
    category = ToolCategory.NETWORK
    capabilities = ("read", "search", "research")
    input_schema = {
        "type": "object",
        "properties": {
            "queries": {
                "type": "array",
                "description": (
                    f"1-{MAX_QUERIES} search queries (each up to "
                    f"{MAX_QUERY_CHARS} characters)"
                ),
                "items": {"type": "string"},
            },
            "results_per_query": {
                "type": "integer",
                "description": (
                    f"Results per query (1-{MAX_RESULTS_PER_QUERY}, "
                    f"default {DEFAULT_RESULTS_PER_QUERY})"
                ),
            },
            "fetch_top": {
                "type": "integer",
                "description": (
                    f"Top results to fetch per query (0-{MAX_FETCH_TOP}, "
                    f"default {DEFAULT_FETCH_TOP}); total capped at "
                    f"{MAX_FETCH_PAGES} pages"
                ),
            },
        },
        "required": ["queries"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "queries": {"type": "array"},
            "pages": {"type": "array"},
            "fetched": {"type": "integer"},
            "results_per_query": {"type": "integer"},
            "fetch_top": {"type": "integer"},
        },
        "required": [
            "queries",
            "pages",
            "fetched",
            "results_per_query",
            "fetch_top",
        ],
    }

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        started = time.monotonic()
        raw_queries = arguments.get("queries")
        if not isinstance(raw_queries, list) or not raw_queries:
            return self._failure(
                f"network.research requires 1-{MAX_QUERIES} queries", started
            )
        if len(raw_queries) > MAX_QUERIES:
            return self._failure(
                f"network.research accepts at most {MAX_QUERIES} queries", started
            )
        queries: list[str] = []
        seen: set[str] = set()
        for index, raw in enumerate(raw_queries):
            if not isinstance(raw, str) or not raw.strip():
                return self._failure(
                    f"queries[{index}] must be a non-empty string", started
                )
            query = " ".join(raw.split())
            if len(query) > MAX_QUERY_CHARS:
                return self._failure(
                    f"queries[{index}] is capped at {MAX_QUERY_CHARS} characters",
                    started,
                )
            key = query.casefold()
            if key not in seen:
                seen.add(key)
                queries.append(query)

        results_per_query = arguments.get("results_per_query", DEFAULT_RESULTS_PER_QUERY)
        if isinstance(results_per_query, bool) or not isinstance(results_per_query, int):
            return self._failure("results_per_query must be an integer", started)
        results_per_query = max(1, min(results_per_query, MAX_RESULTS_PER_QUERY))

        fetch_top = arguments.get("fetch_top", DEFAULT_FETCH_TOP)
        if isinstance(fetch_top, bool) or not isinstance(fetch_top, int):
            return self._failure("fetch_top must be an integer", started)
        fetch_top = max(0, min(fetch_top, MAX_FETCH_TOP))

        try:
            timeout = max(
                1.0,
                min(MAX_CALL_TIMEOUT_SECONDS, float(context.timeout_seconds) / 2.0),
            )
        except (TypeError, ValueError):
            timeout = 5.0
        excerpt_chars = max(
            MIN_EXCERPT_CHARS,
            min(DEFAULT_EXCERPT_CHARS, max(1024, int(context.max_output_bytes)) // 10),
        )
        workers = min(MAX_WORKERS, max(1, len(queries)))

        raw_search = _parallel(
            _search_one,
            [(query, results_per_query, timeout) for query in queries],
            workers,
        )
        query_outputs: list[dict[str, Any]] = []
        for index, item in enumerate(raw_search):
            if isinstance(item, dict):
                query_outputs.append(item)
            else:
                error = (redact_secrets(str(item)) or "")[: _ERROR_MAX_CHARS]
                query_outputs.append(
                    {
                        "query": queries[index],
                        "count": 0,
                        "results": [],
                        "error": error,
                    }
                )

        if all(entry.get("error") for entry in query_outputs):
            first_error = str(query_outputs[0].get("error", "search failed"))
            return self._failure(
                f"network.research failed: {first_error}", started
            )

        candidates: list[tuple[str, str]] = []
        seen_urls: set[str] = set()
        if fetch_top > 0:
            for entry in query_outputs:
                for result in entry.get("results", [])[:fetch_top]:
                    if not isinstance(result, dict):
                        continue
                    url = result.get("url")
                    title = result.get("title", "")
                    if not isinstance(url, str) or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    candidates.append((url, str(title)))
                    if len(candidates) >= MAX_FETCH_PAGES:
                        break
                if len(candidates) >= MAX_FETCH_PAGES:
                    break

        pages: list[dict[str, Any]] = []
        if candidates:
            try:
                raw_pages = _parallel(
                    _fetch_one,
                    [(url, timeout, excerpt_chars) for url, _ in candidates],
                    min(MAX_WORKERS, max(1, len(candidates))),
                )
            except Exception as exc:  # pragma: no cover - defensive isolation
                raw_pages = [
                    {
                        "url": url,
                        "ok": False,
                        "error": (redact_secrets(str(exc)) or "")[: _ERROR_MAX_CHARS],
                    }
                    for url, _ in candidates
                ]
            for (url, title), item in zip(candidates, raw_pages, strict=False):
                page = dict(item) if isinstance(item, dict) else {
                    "url": url,
                    "ok": False,
                    "error": (redact_secrets(str(item)) or "")[: _ERROR_MAX_CHARS],
                }
                page.setdefault("url", url)
                page["title"] = title
                pages.append(page)

        output: dict[str, Any] = {
            "queries": query_outputs,
            "pages": pages,
            "fetched": len(pages),
            "results_per_query": results_per_query,
            "fetch_top": fetch_top,
        }
        fitted = _fit_research_output(output, max(1024, int(context.max_output_bytes)))
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output=fitted,
            duration_ms=(time.monotonic() - started) * 1000.0,
        )

    def _failure(self, error: str, started: float) -> ToolResult:
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=False,
            error=error,
            duration_ms=(time.monotonic() - started) * 1000.0,
        )
