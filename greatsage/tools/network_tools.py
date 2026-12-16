"""Network tools (roadmap Phase C + webfetch + search).

- `network.fetch` — bounded read-only HTTP(S) GET, raw bounded text.
- `network.webfetch` — 1:1 behavioural port of OpenCode's `webfetch` tool:
  `url` + `format` (`markdown` default, `text`, `html`) + `timeout`
  (default 30 s, max 120 s); browser-style Accept headers; manual redirects
  (max 10) revalidated against the public-only policy; Cloudflare challenge
  retry; 5 MiB body cap; OpenCode MIME rules; and a stdlib port of OpenCode's
  HTML -> Markdown converter. Great Sage keeps its stronger safety rules:
  public-only targets, no credentials, ASK-gated MEDIUM risk, secret
  redaction, and output truncated with a marker to fit the configured
  `max_output_bytes` limit.
- `network.search` — web search that returns ranked results (title, url,
  snippet). Uses Bing's RSS endpoint (clean XML, no HTML scraping) with an
  explicit en-US market; DuckDuckGo blocks non-browser clients with a
  captcha, which is why search does not use it. The model reads results
  here, then optionally calls `network.webfetch` on one of them.

All tools: never send credentials (urls with userinfo are refused), never
touch non-HTTP schemes, cap download bytes, and are MEDIUM risk so every
call is ASK-gated in normal mode. Fetched content is untrusted data:
secret-shaped strings are redacted defensively, and audit events carry only
urls/counts (never page content).
"""

from __future__ import annotations

import html
import json
import logging
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

from greatsage.tools import network_security
from greatsage.tools.html_markdown import (
    MAX_MARKDOWN_BYTES,
    convert_html_to_markdown,
    extract_text_from_html,
    is_image_attachment_mime,
    is_textual_mime,
)
from greatsage.tools.models import BaseTool, ToolCategory, ToolContext, ToolResult, ToolRisk
from greatsage.tools.redaction import redact_secrets

log = logging.getLogger("greatsage.tools.network")

_DEFAULT_MAX_BYTES = 32768
_ABSOLUTE_MAX_BYTES = 262144

#: OpenCode webfetch contract (verified against v2.5.1 source/tests).
WEBFETCH_MAX_RESPONSE_BYTES = MAX_MARKDOWN_BYTES
WEBFETCH_DEFAULT_TIMEOUT_SECONDS = 30.0
WEBFETCH_MAX_TIMEOUT_SECONDS = 120.0
WEBFETCH_MAX_REDIRECTS = 10
WEBFETCH_USER_AGENT = (
    "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; GreatSage/1.0"
)
WEBFETCH_FALLBACK_USER_AGENT = "GreatSage"
_WEBFETCH_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_WEBFETCH_ACCEPT_HEADERS = {
    "markdown": (
        "text/markdown;q=1.0, text/x-markdown;q=0.9, text/plain;q=0.8, "
        "text/html;q=0.7, */*;q=0.1"
    ),
    "text": "text/plain;q=1.0, text/markdown;q=0.9, text/html;q=0.8, */*;q=0.1",
    "html": (
        "text/html;q=1.0, application/xhtml+xml;q=0.9, text/plain;q=0.8, "
        "text/markdown;q=0.7, */*;q=0.1"
    ),
}


def _failure(request_id: str, tool_id: str, error: str) -> ToolResult:
    return ToolResult(request_id=request_id, tool_id=tool_id, success=False, error=error)


def _open_url(
    request: urllib.request.Request, *, timeout: float
) -> Any:
    """Open a validated request with redirect re-validation (test seam)."""
    return network_security.open_public_url(request, timeout=timeout)


def _validate_url(url: object, tool_id: str) -> tuple[str | None, str | None]:
    """Shared url validation: returns (normalized_url, error)."""
    try:
        return network_security.validate_http_url(url), None
    except network_security.NetworkTargetError as exc:
        return None, f"{tool_id} refuses {exc}"


class NetworkFetchTool(BaseTool):
    id = "network.fetch"
    name = "Network fetch"
    description = "Bounded read-only HTTP(S) GET; text only, no credentials, no other schemes."
    version = "1.0.0"
    risk_level = ToolRisk.MEDIUM
    category = ToolCategory.NETWORK
    capabilities = ("read",)
    input_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string"},
            "max_bytes": {"type": "integer"},
        },
        "required": ["url"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string"},
            "status": {"type": "integer"},
            "content_type": {"type": "string"},
            "truncated": {"type": "boolean"},
            "text": {"type": "string"},
        },
        "required": ["url", "status", "truncated", "text"],
    }

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        started = time.monotonic()
        url, error = _validate_url(arguments.get("url"), self.id)
        if error is not None or url is None:
            return _failure("", self.id, error or "invalid url")
        parsed = urllib.parse.urlsplit(url)
        max_bytes = arguments.get("max_bytes", _DEFAULT_MAX_BYTES)
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int):
            return _failure("", self.id, "network.fetch max_bytes must be an integer")
        max_bytes = max(1, min(max_bytes, _ABSOLUTE_MAX_BYTES))
        timeout = max(1.0, min(context.timeout_seconds, 60.0))
        request = urllib.request.Request(
            url, headers={"User-Agent": "GreatSage-local/1.0"}, method="GET"
        )
        try:
            with _open_url(request, timeout=timeout) as response:
                status = response.status
                content_type = response.headers.get("Content-Type", "")
                raw = response.read(max_bytes + 1)
        except network_security.NetworkTargetError as exc:
            return _failure("", self.id, f"network.fetch refused target: {exc}")
        except urllib.error.HTTPError as exc:
            return _failure(
                "", self.id, f"network.fetch http error {exc.code} for {parsed.hostname}"
            )
        except urllib.error.URLError as exc:
            return _failure(
                "", self.id, f"network.fetch failed for {parsed.hostname}: {exc.reason}"
            )
        except (TimeoutError, OSError) as exc:
            return _failure("", self.id, f"network.fetch failed for {parsed.hostname}: {exc}")
        truncated = len(raw) > max_bytes
        raw = raw[:max_bytes]
        if b"\x00" in raw:
            return _failure("", self.id, "network.fetch refuses binary content")
        text = raw.decode("utf-8", errors="replace")
        duration_ms = (time.monotonic() - started) * 1000.0
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={
                "url": url,
                "status": status,
                "content_type": content_type,
                "truncated": truncated,
                "text": text,
            },
            duration_ms=duration_ms,
        )


# --- webfetch: OpenCode webfetch 1:1 port ---------------------------------


class _WebfetchError(Exception):
    """Internal webfetch failure carrying the OpenCode-style detail."""


class _CloudflareChallenge(_WebfetchError):
    """Signals a 403 cf-mitigated challenge that is retried once."""


@dataclass(frozen=True)
class _FetchedPage:
    final_url: str
    content_type: str
    body: bytes


def _open_once(request: urllib.request.Request, *, timeout: float) -> Any:
    """Single-hop request seam (redirects handled manually by webfetch)."""
    return network_security.open_public_url_once(request, timeout=timeout)


def _get_header(headers: Any, name: str) -> str:
    try:
        value = headers.get(name, "")
    except Exception:
        return ""
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def _close_quietly(resource: Any) -> None:
    close = getattr(resource, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _is_cloudflare_challenge(headers: Any) -> bool:
    return _get_header(headers, "cf-mitigated").lower() == "challenge"


def _parse_declared_size(value: str) -> int | None:
    if not value:
        return None
    match = re.match(r"^[\t\n\r ]*([+-]?\d+)", value)
    if not match:
        return None
    try:
        size = int(match.group(1))
    except ValueError:
        return None
    if size < 0 or size > 9_007_199_254_740_991:
        return None
    return size


def _validate_request_url(candidate: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(candidate)
        _ = parsed.port
    except ValueError as exc:
        raise _WebfetchError(f"Invalid URL: {exc}") from exc
    if parsed.scheme not in ("http", "https"):
        raise _WebfetchError("URL must use http:// or https://")
    if not parsed.hostname:
        raise _WebfetchError("URL must include a host")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise _WebfetchError("URL must not include credentials")
    try:
        network_security.ensure_public_url(candidate)
    except network_security.NetworkTargetError as exc:
        raise _WebfetchError(f"network.webfetch refused target: {exc}") from exc
    return candidate


def _validate_webfetch_url(raw_url: str) -> str:
    # Rules match the URL as written; the fragment is never sent.
    candidate = raw_url.strip().split("#", 1)[0].strip()
    return _validate_request_url(candidate)


def _resolve_redirect(current_url: str, location: str) -> str:
    try:
        target = urllib.parse.urljoin(current_url, location.strip())
    except ValueError as exc:
        raise _WebfetchError(f"Invalid redirect URL: {exc}") from exc
    target = target.split("#", 1)[0].strip()
    return _validate_request_url(target)


def _webfetch_headers(fmt: str, user_agent: str) -> dict[str, str]:
    return {
        "User-Agent": user_agent,
        "Accept": _WEBFETCH_ACCEPT_HEADERS[fmt],
        "Accept-Language": "en-US,en;q=0.9",
    }


def _collect_body(response: Any, deadline: float) -> bytes:
    declared = _parse_declared_size(
        _get_header(response.headers, "Content-Length")
    )
    if declared is not None and declared > WEBFETCH_MAX_RESPONSE_BYTES:
        raise _WebfetchError(
            f"Response too large (exceeds {WEBFETCH_MAX_RESPONSE_BYTES} byte limit)"
        )
    chunks: list[bytes] = []
    size = 0
    while True:
        if time.monotonic() > deadline:
            raise _WebfetchError("Request timed out")
        chunk = response.read(64 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > WEBFETCH_MAX_RESPONSE_BYTES:
            raise _WebfetchError(
                f"Response too large (exceeds {WEBFETCH_MAX_RESPONSE_BYTES} byte limit)"
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _fetch_chain(
    start_url: str, fmt: str, deadline: float, user_agent: str
) -> _FetchedPage:
    current = start_url
    redirects = 0
    while True:
        if time.monotonic() > deadline:
            raise _WebfetchError("Request timed out")
        remaining = max(0.001, deadline - time.monotonic())
        request = urllib.request.Request(
            current, headers=_webfetch_headers(fmt, user_agent), method="GET"
        )
        try:
            response = _open_once(request, timeout=remaining)
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            headers = exc.headers
            location = (
                _get_header(headers, "Location")
                if code in _WEBFETCH_REDIRECT_STATUSES
                else ""
            )
            if code in _WEBFETCH_REDIRECT_STATUSES and location:
                _close_quietly(exc)
                if redirects >= WEBFETCH_MAX_REDIRECTS:
                    raise _WebfetchError(
                        f"Too many redirects (more than {WEBFETCH_MAX_REDIRECTS})"
                    ) from None
                current = _resolve_redirect(current, location)
                redirects += 1
                continue
            if (
                code == 403
                and _is_cloudflare_challenge(headers)
                and user_agent != WEBFETCH_FALLBACK_USER_AGENT
            ):
                _close_quietly(exc)
                raise _CloudflareChallenge() from None
            _close_quietly(exc)
            raise _WebfetchError(
                f"StatusCode: non 2xx status code ({code} GET {current})"
            ) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise _WebfetchError("Request timed out") from exc
            raise _WebfetchError(f"Request failed: {exc.reason}") from exc
        except TimeoutError as exc:
            raise _WebfetchError("Request timed out") from exc
        except OSError as exc:
            raise _WebfetchError(f"Request failed: {exc}") from exc

        status = int(getattr(response, "status", 0) or 0)
        response_headers = getattr(response, "headers", {})
        if status in _WEBFETCH_REDIRECT_STATUSES:
            location = _get_header(response_headers, "Location")
            _close_quietly(response)
            if not location:
                raise _WebfetchError(
                    f"StatusCode: non 2xx status code ({status} GET {current})"
                )
            if redirects >= WEBFETCH_MAX_REDIRECTS:
                raise _WebfetchError(
                    f"Too many redirects (more than {WEBFETCH_MAX_REDIRECTS})"
                )
            current = _resolve_redirect(current, location)
            redirects += 1
            continue
        if not (200 <= status < 300):
            if (
                status == 403
                and _is_cloudflare_challenge(response_headers)
                and user_agent != WEBFETCH_FALLBACK_USER_AGENT
            ):
                _close_quietly(response)
                raise _CloudflareChallenge()
            _close_quietly(response)
            raise _WebfetchError(
                f"StatusCode: non 2xx status code ({status} GET {current})"
            )
        content_type = _get_header(response_headers, "Content-Type")
        mime = content_type.split(";", 1)[0].strip().lower()
        if is_image_attachment_mime(mime):
            _close_quietly(response)
            raise _WebfetchError(f"Unsupported fetched image content type: {mime}")
        if not is_textual_mime(mime):
            _close_quietly(response)
            raise _WebfetchError(f"Unsupported fetched file content type: {mime}")
        try:
            body = _collect_body(response, deadline)
        except _WebfetchError:
            raise
        except TimeoutError as exc:
            raise _WebfetchError("Request timed out") from exc
        except OSError as exc:
            raise _WebfetchError(f"Request failed: {exc}") from exc
        finally:
            _close_quietly(response)
        if time.monotonic() > deadline:
            raise _WebfetchError("Request timed out")
        return _FetchedPage(final_url=current, content_type=content_type, body=body)


def _fetch_webfetch(url: str, fmt: str, timeout: float) -> _FetchedPage:
    deadline = time.monotonic() + timeout
    try:
        return _fetch_chain(url, fmt, deadline, WEBFETCH_USER_AGENT)
    except _CloudflareChallenge:
        return _fetch_chain(url, fmt, deadline, WEBFETCH_FALLBACK_USER_AGENT)


def _convert_webfetch_content(content: str, content_type: str, fmt: str) -> str:
    if "text/html" not in content_type.lower():
        return content
    if fmt == "markdown":
        return convert_html_to_markdown(content)
    if fmt == "text":
        return extract_text_from_html(content)
    return content


def _fit_webfetch_output(
    content_type: str, text: str, limit: int
) -> tuple[dict[str, str], bool]:
    output = {"contentType": content_type, "output": text}
    if len(json.dumps(output)) <= limit:
        return output, False
    total = len(text)
    lo, hi = 0, min(total, limit)
    best: dict[str, str] | None = None
    while lo <= hi:
        mid = (lo + hi) // 2
        marker = f"\n\n[output truncated: showing {mid} of {total} characters]"
        candidate = {"contentType": content_type, "output": text[:mid] + marker}
        if len(json.dumps(candidate)) <= limit:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    if best is None:
        return {"contentType": content_type, "output": ""}, True
    return best, True


class NetworkWebfetchTool(BaseTool):
    id = "network.webfetch"
    name = "Web fetch"
    description = (
        "Fetch content from an HTTP or HTTPS URL and return it as text, "
        "markdown, or HTML. Markdown is the default. Use a more targeted "
        "tool when one is available. This tool is read-only. Large text "
        "results may be truncated to fit the tool output limit. ASK-gated."
    )
    version = "2.0.0"
    risk_level = ToolRisk.MEDIUM
    category = ToolCategory.NETWORK
    capabilities = ("read",)
    input_schema = {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "The HTTP or HTTPS URL to fetch content from",
            },
            "format": {
                "type": "string",
                "enum": ["text", "markdown", "html"],
                "description": "The format to return the content in. Defaults to markdown.",
            },
            "timeout": {
                "type": "number",
                "description": (
                    "Optional timeout in seconds (maximum: "
                    f"{int(WEBFETCH_MAX_TIMEOUT_SECONDS)})"
                ),
            },
        },
        "required": ["url"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "contentType": {"type": "string"},
            "output": {"type": "string"},
        },
        "required": ["contentType", "output"],
    }

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        started = time.monotonic()
        raw_url = arguments.get("url")
        if not isinstance(raw_url, str) or not raw_url.strip():
            return _failure("", self.id, "network.webfetch url must be a non-empty string")
        fmt = arguments.get("format", "markdown")
        if not isinstance(fmt, str) or fmt not in ("text", "markdown", "html"):
            return _failure(
                "", self.id, "network.webfetch format must be text, markdown, or html"
            )
        timeout_arg = arguments.get("timeout")
        if timeout_arg is None:
            timeout = WEBFETCH_DEFAULT_TIMEOUT_SECONDS
        else:
            if isinstance(timeout_arg, bool) or not isinstance(timeout_arg, (int, float)):
                return _failure(
                    "",
                    self.id,
                    "network.webfetch timeout must be a number between 0 and 120 seconds",
                )
            timeout = float(timeout_arg)
            if (
                not math.isfinite(timeout)
                or timeout <= 0
                or timeout > WEBFETCH_MAX_TIMEOUT_SECONDS
            ):
                return _failure(
                    "",
                    self.id,
                    "network.webfetch timeout must be a number between 0 and 120 seconds",
                )
        try:
            url = _validate_webfetch_url(raw_url)
            fetched = _fetch_webfetch(url, fmt, timeout)
            decoded = fetched.body.decode("utf-8", errors="replace")
            converted = _convert_webfetch_content(decoded, fetched.content_type, fmt)
            redacted = redact_secrets(converted)
            final_text = redacted if isinstance(redacted, str) else converted
        except _WebfetchError as exc:
            return _failure("", self.id, f"Unable to fetch {raw_url}: {exc}")
        limit = int(context.max_output_bytes)
        output, truncated = _fit_webfetch_output(
            fetched.content_type, final_text, limit
        )
        duration_ms = (time.monotonic() - started) * 1000.0
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output=output,
            metadata={
                "contentType": fetched.content_type,
                "format": fmt,
                "finalUrl": fetched.final_url,
                "truncated": truncated,
                "totalChars": len(final_text),
            },
            duration_ms=duration_ms,
        )


# --- search: Bing RSS -> ranked results ----------------------------------

_SEARCH_ENDPOINT = "https://www.bing.com/search"
_SEARCH_DEFAULT_RESULTS = 5
_SEARCH_MAX_RESULTS = 10
_SEARCH_MAX_QUERY_CHARS = 400
_SEARCH_MAX_DOWNLOAD_BYTES = 262144
_SEARCH_TITLE_CHARS = 200
_SEARCH_SNIPPET_CHARS = 400
_SEARCH_URL_CHARS = 500
_TAG_RE = re.compile(r"<[^>]+>")
_BREAK_TAG_RE = re.compile(
    r"<\s*/?\s*(?:br|p|div|li|tr|h[1-6]|blockquote)\b[^>]*>",
    re.IGNORECASE,
)


def _clean_markup(value: str | None, limit: int) -> str:
    """Strip inline HTML, unescape entities, collapse whitespace, cap length."""
    if not value:
        return ""
    text = _BREAK_TAG_RE.sub(" ", value)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = " ".join(text.split())
    return text[:limit]


def _result_link(value: str | None) -> str | None:
    """Accept only plain absolute http(s) result links (display-only data)."""
    if not value:
        return None
    link = value.strip()
    if not link or len(link) > _SEARCH_URL_CHARS:
        return None
    try:
        parsed = urllib.parse.urlsplit(link)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.username or parsed.password or "@" in parsed.netloc:
        return None
    return link


def parse_search_rss(body: bytes, *, max_results: int) -> list[dict[str, str]]:
    """Parse a Bing RSS search response into bounded, redacted results.

    Raises ``ET.ParseError`` for malformed XML (caller maps it to a failure).
    """
    root = ET.fromstring(body.decode("utf-8", errors="replace"))
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in root.iter("item"):
        if len(results) >= max_results:
            break
        link = _result_link(item.findtext("link"))
        if link is None or link in seen:
            continue
        title = _clean_markup(item.findtext("title"), _SEARCH_TITLE_CHARS)
        snippet = _clean_markup(
            item.findtext("description"), _SEARCH_SNIPPET_CHARS
        )
        seen.add(link)
        results.append(
            {
                "title": redact_secrets(title) or title,
                "url": link,
                "snippet": redact_secrets(snippet) or snippet,
            }
        )
    return results


def search_web(
    query: str, max_results: int, timeout: float
) -> tuple[str | None, list[dict[str, str]] | None, str | None]:
    """Run one bounded Bing RSS search (shared by search + research tools).

    Returns ``(url, results, error)``; on success ``error`` is None, on
    failure ``results`` is None. Network targets stay public-only.
    """
    params = urllib.parse.urlencode(
        {
            "q": query,
            "format": "rss",
            "mkt": "en-US",
            "setlang": "en-US",
            "cc": "US",
            "count": max_results,
        }
    )
    url, error = _validate_url(f"{_SEARCH_ENDPOINT}?{params}", "network.search")
    if error is not None or url is None:
        return None, None, error or "invalid search url"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "GreatSage-local/1.0",
            "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
        method="GET",
    )
    try:
        with _open_url(request, timeout=timeout) as response:
            status = response.status
            body = response.read(_SEARCH_MAX_DOWNLOAD_BYTES + 1)
    except network_security.NetworkTargetError as exc:
        return None, None, f"network.search refused target: {exc}"
    except urllib.error.HTTPError as exc:
        return None, None, f"network.search http error {exc.code} for bing.com"
    except urllib.error.URLError as exc:
        return None, None, f"network.search failed: {exc.reason}"
    except (TimeoutError, OSError) as exc:
        return None, None, f"network.search failed: {exc}"
    if status != 200:
        return None, None, f"network.search provider returned HTTP {status}"
    body = body[: _SEARCH_MAX_DOWNLOAD_BYTES]
    try:
        results = parse_search_rss(body, max_results=max_results)
    except ET.ParseError:
        return None, None, "network.search returned no parseable results"
    return url, results, None


class NetworkSearchTool(BaseTool):
    id = "network.search"
    name = "Web search"
    description = (
        "Search the web and return ranked results (title, url, snippet) "
        "without opening a browser. Use this to find pages, then "
        "network.webfetch to read one. ASK-gated."
    )
    version = "1.0.0"
    risk_level = ToolRisk.MEDIUM
    category = ToolCategory.NETWORK
    capabilities = ("read", "search")
    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "max_results": {"type": "integer"},
        },
        "required": ["query"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "url": {"type": "string"},
            "count": {"type": "integer"},
            "results": {"type": "array"},
        },
        "required": ["query", "url", "count", "results"],
    }

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        started = time.monotonic()
        raw_query = arguments.get("query")
        if not isinstance(raw_query, str) or not raw_query.strip():
            return _failure("", self.id, "network.search requires a non-empty query")
        query = " ".join(raw_query.split())
        if len(query) > _SEARCH_MAX_QUERY_CHARS:
            return _failure(
                "",
                self.id,
                f"network.search query is capped at {_SEARCH_MAX_QUERY_CHARS} characters",
            )
        max_results = arguments.get("max_results", _SEARCH_DEFAULT_RESULTS)
        if isinstance(max_results, bool) or not isinstance(max_results, int):
            return _failure("", self.id, "network.search max_results must be an integer")
        max_results = max(1, min(max_results, _SEARCH_MAX_RESULTS))
        timeout = max(1.0, min(context.timeout_seconds, 30.0))
        url, results, error = search_web(query, max_results, timeout)
        if error is not None or results is None or url is None:
            return _failure("", self.id, error or "network.search failed")
        duration_ms = (time.monotonic() - started) * 1000.0
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={
                "query": query,
                "url": url,
                "count": len(results),
                "results": results,
            },
            duration_ms=duration_ms,
        )
