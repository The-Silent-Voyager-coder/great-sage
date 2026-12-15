"""Network + Home Assistant tool tests (roadmap Phase C, offline)."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from greatsage.tools.homeassistant_tools import HomeAssistantCallTool, HomeAssistantStatesTool
from greatsage.tools.models import ToolCategory, ToolContext, ToolRisk
from greatsage.tools.network_tools import (
    WEBFETCH_FALLBACK_USER_AGENT,
    WEBFETCH_MAX_REDIRECTS,
    WEBFETCH_MAX_RESPONSE_BYTES,
    WEBFETCH_USER_AGENT,
    NetworkFetchTool,
    NetworkSearchTool,
    NetworkWebfetchTool,
    parse_search_rss,
)


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep URL validation offline; private-target tests override this."""
    monkeypatch.setattr(
        "greatsage.tools.network_security.resolve_host",
        lambda host, port=None: ("93.184.216.34",),
    )


def _context() -> ToolContext:
    return ToolContext(
        working_directory=Path("."),
        environment={},
        timeout_seconds=5.0,
        max_output_bytes=65536,
    )


class _FakeHeaders:
    def __init__(self, content_type: str | None = "text/html", **extra: str) -> None:
        values: dict[str, str] = {}
        if content_type is not None:
            values["content-type"] = content_type
        for key, value in extra.items():
            values[key.lower().replace("_", "-")] = value
        self._values = values

    def get(self, name: str, default: str = "") -> str:
        return self._values.get(name.lower(), default)


class _FakeResponse:
    def __init__(
        self, body: bytes, status: int = 200, headers: _FakeHeaders | None = None
    ) -> None:
        self._body = body
        self._offset = 0
        self.status = status
        self.headers = headers if headers is not None else _FakeHeaders()
        self.closed = False

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            chunk = self._body[self._offset :]
            self._offset = len(self._body)
            return chunk
        chunk = self._body[self._offset : self._offset + n]
        self._offset += len(chunk)
        return chunk

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def test_tool_declarations() -> None:
    fetch = NetworkFetchTool()
    assert fetch.category is ToolCategory.NETWORK
    assert fetch.risk_level is ToolRisk.MEDIUM
    states = HomeAssistantStatesTool()
    assert states.risk_level is ToolRisk.LOW
    call = HomeAssistantCallTool()
    assert call.risk_level is ToolRisk.HIGH


def test_fetch_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_url",
        lambda req, timeout=None: _FakeResponse(b"hello world"),
    )
    result = NetworkFetchTool().execute({"url": "https://example.com/"}, _context())
    assert result.success is True
    assert result.output is not None
    assert result.output["text"] == "hello world"
    assert result.output["status"] == 200
    assert result.output["truncated"] is False


def test_fetch_truncates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_url",
        lambda req, timeout=None: _FakeResponse(b"x" * 100),
    )
    result = NetworkFetchTool().execute(
        {"url": "https://example.com/", "max_bytes": 10}, _context()
    )
    assert result.success is True
    assert result.output is not None
    assert result.output["truncated"] is True
    assert len(result.output["text"]) == 10


def test_fetch_rejects_bad_urls() -> None:
    tool = NetworkFetchTool()
    assert tool.execute({"url": "ftp://example.com/x"}, _context()).success is False
    assert tool.execute({"url": "file:///etc/passwd"}, _context()).success is False
    assert tool.execute({"url": "https://user:pass@example.com/"}, _context()).success is False
    assert tool.execute({"url": "https://"}, _context()).success is False
    assert tool.execute({"url": ""}, _context()).success is False
    bad_size = {"url": "https://example.com", "max_bytes": "lots"}
    assert tool.execute(bad_size, _context()).success is False


@pytest.mark.parametrize(
    ("url", "resolved"),
    [
        ("http://127.0.0.1/", "127.0.0.1"),
        ("http://localhost/", "127.0.0.1"),
        ("http://[::1]/", "::1"),
        ("http://169.254.169.254/latest/meta-data/", "169.254.169.254"),
        ("http://10.0.0.1/", "10.0.0.1"),
    ],
)
def test_fetch_refuses_private_targets(
    monkeypatch: pytest.MonkeyPatch, url: str, resolved: str
) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_security.resolve_host",
        lambda host, port=None: (resolved,),
    )
    result = NetworkFetchTool().execute({"url": url}, _context())
    assert result.success is False
    assert "non-public" in (result.error or "")


def test_webfetch_refuses_private_target(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_security.resolve_host",
        lambda host, port=None: ("10.0.0.5",),
    )
    result = NetworkWebfetchTool().execute(
        {"url": "https://internal.example/"}, _context()
    )
    assert result.success is False
    assert "non-public" in (result.error or "")


def test_fetch_refuses_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_url",
        lambda req, timeout=None: _FakeResponse(b"\x89PNG\x00binary"),
    )
    result = NetworkFetchTool().execute({"url": "https://example.com/a.png"}, _context())
    assert result.success is False


def test_fetch_http_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(req: object, timeout: object = None) -> _FakeResponse:
        raise urllib.error.HTTPError(str(req), 404, "nope", {}, io.BytesIO())

    monkeypatch.setattr("greatsage.tools.network_tools._open_url", boom)
    result = NetworkFetchTool().execute({"url": "https://example.com/missing"}, _context())
    assert result.success is False
    assert "404" in (result.error or "")


# --- webfetch: OpenCode webfetch 1:1 port ---------------------------------


_HTML_PAGE = b"""<html><head><title>Example Docs</title>
<style>body{color:red}</style></head>
<body>
<h1>Welcome</h1>
<p>Great Sage can <a href="/guide">read docs</a> and summarize them.</p>
<script>alert('not visible')</script>
<ul><li>alpha</li><li>beta</li></ul>
<h2>Usage</h2>
<p>Call webfetch &amp; relax.</p>
</body></html>"""


def _html_response(body: bytes) -> _FakeResponse:
    return _FakeResponse(body, headers=_FakeHeaders("text/html; charset=utf-8"))


def _webfetch_response(
    body: bytes, content_type: str = "text/plain", status: int = 200, **extra: str
) -> _FakeResponse:
    return _FakeResponse(body, status=status, headers=_FakeHeaders(content_type, **extra))


def _http_error(
    url: str,
    status: int,
    *,
    location: str | None = None,
    cf_mitigated: str | None = None,
) -> urllib.error.HTTPError:
    extra: dict[str, str] = {}
    if location is not None:
        extra["location"] = location
    if cf_mitigated is not None:
        extra["cf_mitigated"] = cf_mitigated
    return urllib.error.HTTPError(
        url, status, "error", _FakeHeaders(None, **extra), io.BytesIO(b"")
    )


def test_webfetch_declarations() -> None:
    tool = NetworkWebfetchTool()
    assert tool.category is ToolCategory.NETWORK
    assert tool.risk_level is ToolRisk.MEDIUM
    assert tool.id == "network.webfetch"
    props = tool.input_schema["properties"]
    assert set(props) == {"url", "format", "timeout"}
    assert props["format"]["enum"] == ["text", "markdown", "html"]
    assert tool.output_schema["required"] == ["contentType", "output"]
    assert WEBFETCH_MAX_RESPONSE_BYTES == 5 * 1024 * 1024
    assert WEBFETCH_MAX_REDIRECTS == 10


@pytest.mark.parametrize(
    ("fmt", "accept"),
    [
        (
            "markdown",
            "text/markdown;q=1.0, text/x-markdown;q=0.9, text/plain;q=0.8, "
            "text/html;q=0.7, */*;q=0.1",
        ),
        (
            "text",
            "text/plain;q=1.0, text/markdown;q=0.9, text/html;q=0.8, */*;q=0.1",
        ),
        (
            "html",
            "text/html;q=1.0, application/xhtml+xml;q=0.9, text/plain;q=0.8, "
            "text/markdown;q=0.7, */*;q=0.1",
        ),
    ],
)
def test_webfetch_request_headers(monkeypatch: pytest.MonkeyPatch, fmt: str, accept: str) -> None:
    seen: dict[str, Any] = {}

    def fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        seen["url"] = req.full_url  # type: ignore[attr-defined]
        seen["headers"] = dict(req.headers)  # type: ignore[attr-defined]
        seen["timeout"] = timeout
        return _webfetch_response(b"hello")

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    result = NetworkWebfetchTool().execute(
        {"url": "http://example.com/public", "format": fmt, "timeout": 4}, _context()
    )
    assert result.success is True
    assert result.output == {"contentType": "text/plain", "output": "hello"}
    assert seen["url"] == "http://example.com/public"
    headers = seen["headers"]
    assert headers["User-agent"] == WEBFETCH_USER_AGENT
    assert headers["Accept"] == accept
    assert headers["Accept-language"] == "en-US,en;q=0.9"
    assert 0 < seen["timeout"] <= 4
    assert result.metadata["contentType"] == "text/plain"
    assert result.metadata["truncated"] is False


def test_webfetch_strips_fragment_before_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    def fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        seen.append(req.full_url)  # type: ignore[attr-defined]
        return _webfetch_response(b"ok")

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    result = NetworkWebfetchTool().execute(
        {"url": "https://example.com/start#section", "format": "text"}, _context()
    )
    assert result.success is True
    assert seen == ["https://example.com/start"]


def test_webfetch_rejects_bad_urls() -> None:
    tool = NetworkWebfetchTool()
    ftp = tool.execute({"url": "ftp://example.com/x"}, _context())
    assert ftp.success is False
    assert "URL must use http:// or https://" in (ftp.error or "")
    credentials = tool.execute({"url": "https://user:pass@example.com/"}, _context())
    assert credentials.success is False
    assert "URL must not include credentials" in (credentials.error or "")
    assert tool.execute({"url": "https://"}, _context()).success is False
    assert tool.execute({"url": ""}, _context()).success is False
    assert tool.execute({"url": 123}, _context()).success is False
    assert tool.execute({}, _context()).success is False


def test_webfetch_rejects_bad_format_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        nonlocal calls
        calls += 1
        return _webfetch_response(b"ok")

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    tool = NetworkWebfetchTool()
    assert (
        tool.execute({"url": "https://example.com", "format": "pdf"}, _context()).success
        is False
    )
    for timeout in (0, -1, 121, 120.1, True, "10"):
        result = tool.execute(
            {"url": "https://example.com", "timeout": timeout}, _context()
        )
        assert result.success is False
        assert "timeout" in (result.error or "")
    assert calls == 0
    assert tool.execute({"url": "https://example.com", "timeout": 120}, _context()).success is True


def test_webfetch_html_conversion_formats(monkeypatch: pytest.MonkeyPatch) -> None:
    html = b"<h1>Hello</h1><p>world <strong>wide</strong></p><script>bad()</script>"

    def fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        return _webfetch_response(html, "text/html; charset=utf-8")

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    tool = NetworkWebfetchTool()
    markdown = tool.execute({"url": "https://example.com"}, _context())
    assert markdown.success is True
    assert markdown.output == {
        "contentType": "text/html; charset=utf-8",
        "output": "# Hello\n\nworld **wide**",
    }
    text = tool.execute({"url": "https://example.com", "format": "text"}, _context())
    assert text.success is True
    assert text.output == {
        "contentType": "text/html; charset=utf-8",
        "output": "Helloworld wide",
    }
    raw = tool.execute({"url": "https://example.com", "format": "html"}, _context())
    assert raw.success is True
    assert raw.output == {
        "contentType": "text/html; charset=utf-8",
        "output": html.decode("utf-8"),
    }


def test_webfetch_markdown_extraction_quality(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_once",
        lambda req, *, timeout=0: _html_response(_HTML_PAGE),
    )
    result = NetworkWebfetchTool().execute(
        {"url": "https://example.com/start"}, _context()
    )
    assert result.success is True
    content = (result.output or {})["output"]
    assert "# Welcome" in content
    assert "## Usage" in content
    assert "[read docs](/guide)" in content  # OpenCode preserves relative hrefs
    assert "- alpha" in content and "- beta" in content
    assert "Call webfetch & relax." in content
    assert "alert" not in content
    assert "color:red" not in content


def test_webfetch_text_format_drops_markup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_once",
        lambda req, *, timeout=0: _html_response(_HTML_PAGE),
    )
    result = NetworkWebfetchTool().execute(
        {"url": "https://example.com/", "format": "text"}, _context()
    )
    assert result.success is True
    content = (result.output or {})["output"]
    assert "Welcome" in content
    assert "# " not in content
    assert "](" not in content
    assert "read docs" in content
    assert "alert" not in content


def test_webfetch_plain_text_and_json_passthrough(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = {
        "robots": _webfetch_response(b"plain body", "text/plain"),
        "data": _webfetch_response(b'{"ok":true}', "application/json"),
    }

    def fake(req: object, *, timeout: float = 9) -> _FakeResponse:
        url = req.full_url  # type: ignore[attr-defined]
        return responses["data"] if url.endswith("/data") else responses["robots"]

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    tool = NetworkWebfetchTool()
    text = tool.execute({"url": "https://example.com/robots.txt"}, _context())
    assert text.success is True
    assert text.output == {"contentType": "text/plain", "output": "plain body"}
    assert text.metadata["format"] == "markdown"
    data = tool.execute({"url": "https://example.com/data"}, _context())
    assert data.success is True
    assert data.output["output"] == '{"ok":true}'


def test_webfetch_empty_content_type_returns_raw_without_sniffing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_once",
        lambda req, *, timeout=0: _FakeResponse(
            b"<h1>raw</h1>", headers=_FakeHeaders(None)
        ),
    )
    result = NetworkWebfetchTool().execute({"url": "https://example.com"}, _context())
    assert result.success is True
    assert result.output == {"contentType": "", "output": "<h1>raw</h1>"}


@pytest.mark.parametrize(
    ("content_type", "error_part"),
    [
        ("image/png", "Unsupported fetched image content type: image/png"),
        ("application/pdf", "Unsupported fetched file content type: application/pdf"),
        (
            "application/octet-stream",
            "Unsupported fetched file content type: application/octet-stream",
        ),
    ],
)
def test_webfetch_rejects_unsupported_content_types(
    monkeypatch: pytest.MonkeyPatch, content_type: str, error_part: str
) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_once",
        lambda req, *, timeout=0: _webfetch_response(b"x", content_type),
    )
    result = NetworkWebfetchTool().execute({"url": "https://example.com/file"}, _context())
    assert result.success is False
    assert error_part in (result.error or "")


def test_webfetch_accepts_svg_and_xhtml_as_text(monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = {
        "svg": _webfetch_response(b"<svg></svg>", "image/svg+xml"),
        "xhtml": _webfetch_response(b"<h1>x</h1>", "application/xhtml+xml"),
    }

    def fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        url = req.full_url  # type: ignore[attr-defined]
        return bodies["svg"] if url.endswith(".svg") else bodies["xhtml"]

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    tool = NetworkWebfetchTool()
    svg = tool.execute({"url": "https://example.com/a.svg"}, _context())
    assert svg.success is True
    assert svg.output["output"] == "<svg></svg>"
    xhtml = tool.execute({"url": "https://example.com/a.xhtml"}, _context())
    assert xhtml.success is True
    assert xhtml.output["output"] == "<h1>x</h1>"


def test_webfetch_rejects_declared_and_streamed_oversized_bodies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import greatsage.tools.network_tools as network_tools

    monkeypatch.setattr(network_tools, "WEBFETCH_MAX_RESPONSE_BYTES", 64)

    def declared(req: object, *, timeout: float = 0) -> _FakeResponse:
        return _FakeResponse(
            b"small",
            headers=_FakeHeaders("text/plain", content_length="65"),
        )

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", declared)
    result = NetworkWebfetchTool().execute({"url": "https://example.com/a"}, _context())
    assert result.success is False
    assert "Response too large (exceeds 64 byte limit)" in (result.error or "")

    def streamed(req: object, *, timeout: float = 0) -> _FakeResponse:
        return _webfetch_response(b"x" * 65, "text/plain")

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", streamed)
    result = NetworkWebfetchTool().execute({"url": "https://example.com/b"}, _context())
    assert result.success is False
    assert "Response too large (exceeds 64 byte limit)" in (result.error or "")


def test_webfetch_follows_redirects_revalidating_each_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[dict[str, Any]] = []

    def fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        requests.append(
            {
                "url": req.full_url,  # type: ignore[attr-defined]
                "headers": dict(req.headers),  # type: ignore[attr-defined]
            }
        )
        if req.full_url == "https://example.com/redirect":  # type: ignore[attr-defined]
            raise _http_error(
                req.full_url,  # type: ignore[attr-defined]
                302,
                location="/target",
            )
        return _webfetch_response(b"redirected", "text/plain")

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    result = NetworkWebfetchTool().execute(
        {"url": "https://example.com/redirect", "format": "text"}, _context()
    )
    assert result.success is True
    assert result.output == {"contentType": "text/plain", "output": "redirected"}
    assert result.metadata["finalUrl"] == "https://example.com/target"
    assert [entry["url"] for entry in requests] == [
        "https://example.com/redirect",
        "https://example.com/target",
    ]
    for entry in requests:
        assert entry["headers"]["User-agent"] == WEBFETCH_USER_AGENT
        assert entry["headers"]["Accept"] == (
            "text/plain;q=1.0, text/markdown;q=0.9, text/html;q=0.8, */*;q=0.1"
        )


def test_webfetch_stops_at_denied_redirect_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        calls.append(req.full_url)  # type: ignore[attr-defined]
        raise _http_error(
            req.full_url,  # type: ignore[attr-defined]
            302,
            location=redirect_to,
        )

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    tool = NetworkWebfetchTool()
    cases = [
        ("file:///etc/passwd", "URL must use http:// or https://"),
        ("https://user@example.com/x", "URL must not include credentials"),
        ("http://10.0.0.1/x", "non-public"),
    ]
    for redirect_to, expected in cases:
        calls.clear()
        result = tool.execute({"url": "https://example.com/start"}, _context())
        assert result.success is False
        assert expected in (result.error or "")
        assert calls == ["https://example.com/start"]


def test_webfetch_rejects_endless_redirect_chains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        nonlocal calls
        calls += 1
        current = req.full_url  # type: ignore[attr-defined]
        raise _http_error(current, 307, location=f"{current}x")

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    result = NetworkWebfetchTool().execute(
        {"url": "https://example.com/a", "format": "text"}, _context()
    )
    assert result.success is False
    assert f"Too many redirects (more than {WEBFETCH_MAX_REDIRECTS})" in (
        result.error or ""
    )
    assert calls == WEBFETCH_MAX_REDIRECTS + 1


def test_webfetch_retries_cloudflare_challenge_with_fallback_ua(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agents: list[str] = []

    def fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        agents.append(req.headers["User-agent"])  # type: ignore[attr-defined]
        if len(agents) == 1:
            raise _http_error(
                req.full_url,  # type: ignore[attr-defined]
                403,
                cf_mitigated="challenge",
            )
        return _webfetch_response(b"ok", "text/plain")

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    result = NetworkWebfetchTool().execute(
        {"url": "https://example.com/", "format": "text"}, _context()
    )
    assert result.success is True
    assert result.output == {"contentType": "text/plain", "output": "ok"}
    assert agents == [WEBFETCH_USER_AGENT, WEBFETCH_FALLBACK_USER_AGENT]


def test_webfetch_does_not_retry_ordinary_403(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        nonlocal calls
        calls += 1
        raise _http_error(
            req.full_url,  # type: ignore[attr-defined]
            403,
        )

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", fake)
    url = "https://example.com/forbidden"
    result = NetworkWebfetchTool().execute({"url": url, "format": "text"}, _context())
    assert result.success is False
    assert f"StatusCode: non 2xx status code (403 GET {url})" in (result.error or "")
    assert calls == 1


def test_webfetch_timeout_and_network_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def timeout_fake(req: object, *, timeout: float = 0) -> _FakeResponse:
        raise TimeoutError("timed out")

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", timeout_fake)
    result = NetworkWebfetchTool().execute({"url": "https://example.com/slow"}, _context())
    assert result.success is False
    assert "Request timed out" in (result.error or "")

    def url_timeout(req: object, *, timeout: float = 0) -> _FakeResponse:
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", url_timeout)
    result = NetworkWebfetchTool().execute({"url": "https://example.com/slow"}, _context())
    assert result.success is False
    assert "Request timed out" in (result.error or "")

    def url_fail(req: object, *, timeout: float = 0) -> _FakeResponse:
        raise urllib.error.URLError("dns failure")

    monkeypatch.setattr("greatsage.tools.network_tools._open_once", url_fail)
    result = NetworkWebfetchTool().execute({"url": "https://example.com/x"}, _context())
    assert result.success is False
    assert "Request failed" in (result.error or "")


def test_webfetch_redacts_secret_shaped_content(monkeypatch: pytest.MonkeyPatch) -> None:
    page = b"<html><body><p>token sk-ABCDEFGHIJKLMNOPQRSTUV leaked</p></body></html>"
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_once",
        lambda req, *, timeout=0: _html_response(page),
    )
    result = NetworkWebfetchTool().execute({"url": "https://example.com/"}, _context())
    content = (result.output or {})["output"]
    assert "sk-ABCDEFGHIJKLMNOPQRSTUV" not in content
    assert "REDACTED" in content


def test_webfetch_truncates_large_output_to_context_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = b"x" * 1000
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_once",
        lambda req, *, timeout=0: _webfetch_response(body, "text/plain"),
    )
    context = ToolContext(
        working_directory=Path("."),
        environment={},
        timeout_seconds=5.0,
        max_output_bytes=300,
    )
    result = NetworkWebfetchTool().execute({"url": "https://example.com/"}, context)
    assert result.success is True
    assert result.output is not None
    assert set(result.output) == {"contentType", "output"}
    assert result.metadata["truncated"] is True
    assert result.metadata["totalChars"] == 1000
    assert result.output["output"].endswith("characters]")
    assert len(json.dumps(result.output)) <= 300


# --- search: Bing RSS -> ranked results ----------------------------------

_RSS_RESULTS = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Bing: chinmaya</title>
<item>
  <title>Chinmaya Vidyalaya ERP</title>
  <link>https://erp.example.edu/login</link>
  <description>Login page &amp; portal for &lt;b&gt;parents&lt;/b&gt;.</description>
</item>
<item>
  <title>Duplicate link</title>
  <link>https://erp.example.edu/login</link>
  <description>same url again</description>
</item>
<item>
  <title>Script scheme</title>
  <link>javascript:alert(1)</link>
  <description>must be skipped</description>
</item>
<item>
  <title>Credentials in URL</title>
  <link>https://user:pass@example.com/x</link>
  <description>must be skipped</description>
</item>
<item>
  <title>Second result</title>
  <link>https://school.example.org/erp</link>
  <description>Leaked token sk-ABCDEFGHIJKLMNOPQRSTUV here.</description>
</item>
</channel></rss>"""


def test_search_declarations() -> None:
    tool = NetworkSearchTool()
    assert tool.id == "network.search"
    assert tool.category is ToolCategory.NETWORK
    assert tool.risk_level is ToolRisk.MEDIUM
    assert "network.webfetch" in tool.description


def test_search_parses_rss_and_cleans_results(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake(req: object, timeout: object = None) -> _FakeResponse:
        seen["url"] = req.full_url  # type: ignore[union-attr]
        seen["ua"] = req.get_header("User-agent")  # type: ignore[union-attr]
        return _FakeResponse(_RSS_RESULTS)

    monkeypatch.setattr("greatsage.tools.network_tools._open_url", fake)
    result = NetworkSearchTool().execute(
        {"query": "  Chinmaya   Vidyalaya ERP "}, _context()
    )
    assert result.success is True
    output = result.output or {}
    assert output["query"] == "Chinmaya Vidyalaya ERP"
    assert output["count"] == 2
    results = output["results"]
    assert [r["url"] for r in results] == [
        "https://erp.example.edu/login",
        "https://school.example.org/erp",
    ]
    # HTML stripped + entities decoded + whitespace collapsed
    assert results[0]["title"] == "Chinmaya Vidyalaya ERP"
    assert results[0]["snippet"] == "Login page & portal for parents."
    # secret-shaped snippet text is redacted; javascript:/credential URLs dropped
    assert "sk-ABCDEFGHIJKLMNOPQRSTUV" not in results[1]["snippet"]
    assert "REDACTED" in results[1]["snippet"]
    assert all(r["url"].startswith("https://") for r in results)
    # request went to Bing's RSS endpoint with explicit market params
    assert "bing.com/search?" in seen["url"]
    assert "format=rss" in seen["url"]
    assert "mkt=en-US" in seen["url"]
    assert "q=Chinmaya+Vidyalaya+ERP" in seen["url"]
    assert seen["ua"] == "GreatSage-local/1.0"


def test_search_respects_max_results_and_clamps(monkeypatch: pytest.MonkeyPatch) -> None:
    requested: list[str] = []

    def fake(req: object, timeout: object = None) -> _FakeResponse:
        requested.append(req.full_url)  # type: ignore[union-attr]
        return _FakeResponse(_RSS_RESULTS)

    monkeypatch.setattr("greatsage.tools.network_tools._open_url", fake)
    tool = NetworkSearchTool()
    one = tool.execute({"query": "q", "max_results": 1}, _context())
    assert one.success is True
    assert one.output["count"] == 1
    assert "count=1" in requested[-1]
    clamped = tool.execute({"query": "q", "max_results": 999}, _context())
    assert clamped.success is True
    assert "count=10" in requested[-1]
    assert tool.execute({"query": "q", "max_results": 0}, _context()).output["count"] >= 1


def test_search_empty_results_is_success_with_zero_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty = b'<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_url",
        lambda req, timeout=None: _FakeResponse(empty),
    )
    result = NetworkSearchTool().execute({"query": "nothing here"}, _context())
    assert result.success is True
    assert result.output["count"] == 0
    assert result.output["results"] == []


def test_search_rejects_bad_arguments() -> None:
    tool = NetworkSearchTool()
    assert tool.execute({}, _context()).success is False
    assert tool.execute({"query": "   "}, _context()).success is False
    assert tool.execute({"query": 123}, _context()).success is False
    assert tool.execute({"query": "x" * 401}, _context()).success is False
    bad_max = tool.execute({"query": "q", "max_results": "5"}, _context())
    assert bad_max.success is False
    bool_max = tool.execute({"query": "q", "max_results": True}, _context())
    assert bool_max.success is False


def test_search_malformed_xml_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_url",
        lambda req, timeout=None: _FakeResponse(b"<html>not rss"),
    )
    result = NetworkSearchTool().execute({"query": "q"}, _context())
    assert result.success is False
    assert "no parseable results" in (result.error or "")


def test_search_non_200_status_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_tools._open_url",
        lambda req, timeout=None: _FakeResponse(_RSS_RESULTS, status=202),
    )
    result = NetworkSearchTool().execute({"query": "q"}, _context())
    assert result.success is False
    assert "202" in (result.error or "")


def test_search_http_and_network_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = NetworkSearchTool()

    def http_boom(req: object, timeout: object = None) -> _FakeResponse:
        raise urllib.error.HTTPError(str(req), 503, "down", {}, io.BytesIO())

    monkeypatch.setattr("greatsage.tools.network_tools._open_url", http_boom)
    result = tool.execute({"query": "q"}, _context())
    assert result.success is False
    assert "503" in (result.error or "")

    def url_boom(req: object, timeout: object = None) -> _FakeResponse:
        raise urllib.error.URLError("dns failure")

    monkeypatch.setattr("greatsage.tools.network_tools._open_url", url_boom)
    result = tool.execute({"query": "q"}, _context())
    assert result.success is False
    assert "failed" in (result.error or "")

    def timeout_boom(req: object, timeout: object = None) -> _FakeResponse:
        raise TimeoutError("timed out")

    monkeypatch.setattr("greatsage.tools.network_tools._open_url", timeout_boom)
    assert tool.execute({"query": "q"}, _context()).success is False


def test_search_refuses_private_target(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "greatsage.tools.network_security.resolve_host",
        lambda host, port=None: ("10.0.0.5",),
    )
    result = NetworkSearchTool().execute({"query": "q"}, _context())
    assert result.success is False
    assert "non-public" in (result.error or "")


def test_parse_search_rss_never_trusts_xml() -> None:
    results = parse_search_rss(
        b"<rss><channel><item><title>&lt;script&gt;x&lt;/script&gt;"
        b"</title><link>https://ok.example/</link>"
        b"<description>&amp;nbsp; hi &#39;there&#39;</description></item>"
        b"<item><title>rel</title><link>/relative</link></item></channel></rss>",
        max_results=5,
    )
    assert len(results) == 1  # relative link skipped
    assert "<script>" not in results[0]["title"]
    assert results[0]["title"] == "x"
    assert "there" in results[0]["snippet"]


def test_ha_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HA_BASE_URL", raising=False)
    monkeypatch.delenv("HA_TOKEN", raising=False)
    result = HomeAssistantStatesTool().execute({}, _context())
    assert result.success is False
    assert "not configured" in (result.error or "")
    result = HomeAssistantCallTool().execute(
        {"domain": "light", "service": "turn_on"}, _context()
    )
    assert result.success is False


def test_ha_states(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HA_BASE_URL", "http://ha.local:8123")
    monkeypatch.setenv("HA_TOKEN", "token-abc")
    seen: dict[str, Any] = {}

    def fake(req: object, timeout: object = None) -> _FakeResponse:
        seen["url"] = req.full_url  # type: ignore[union-attr]
        seen["auth"] = req.headers.get("Authorization")  # type: ignore[union-attr]
        body = json.dumps([{"entity_id": "light.lamp", "state": "on"}]).encode()
        return _FakeResponse(body)

    monkeypatch.setattr("urllib.request.urlopen", fake)
    result = HomeAssistantStatesTool().execute({}, _context())
    assert result.success is True
    assert seen["url"] == "http://ha.local:8123/api/states"
    assert seen["auth"] == "Bearer token-abc"

    result = HomeAssistantStatesTool().execute({"entity_id": "light.lamp"}, _context())
    assert result.success is True
    assert seen["url"].endswith("/api/states/light.lamp")
    assert HomeAssistantStatesTool().execute({"entity_id": "../evil"}, _context()).success is False


def test_ha_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HA_BASE_URL", "http://ha.local:8123")
    monkeypatch.setenv("HA_TOKEN", "token-abc")
    seen: dict[str, Any] = {}

    def fake(req: object, timeout: object = None) -> _FakeResponse:
        seen["url"] = req.full_url  # type: ignore[union-attr]
        seen["data"] = json.loads(req.data.decode())  # type: ignore[union-attr]
        return _FakeResponse(b"[]")

    monkeypatch.setattr("urllib.request.urlopen", fake)
    result = HomeAssistantCallTool().execute(
        {"domain": "light", "service": "turn_on",
         "entity_id": "light.lamp", "data": {"brightness": 100}},
        _context(),
    )
    assert result.success is True
    assert seen["url"] == "http://ha.local:8123/api/services/light/turn_on"
    assert seen["data"] == {"entity_id": "light.lamp", "brightness": 100}
    assert "token-abc" not in json.dumps(result.output)

    tool = HomeAssistantCallTool()
    assert tool.execute({"domain": "light/../x", "service": "turn_on"}, _context()).success is False
    assert tool.execute({"domain": "light"}, _context()).success is False
