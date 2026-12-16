"""NVIDIA NIM adapter tests against an in-process fake HTTP server.

Covers: health (ready, missing key, rejected key, unreachable, malformed),
generation (text, usage, tool calls, name translation, error mapping),
capability gating, and the tool-name wire map. No internet, no real NIM.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from greatsage.exceptions import (
    ProviderError,
    ProviderUnavailableError,
)
from greatsage.intelligence.models import (
    AIRequest,
    Message,
    Role,
    ToolCallPart,
    ToolDefinition,
)
from greatsage.intelligence.nim import NimProvider, ToolNameMap
from greatsage.intelligence.provider import Capability, ProviderState

MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
MODELS_BODY = {"data": [{"id": MODEL}, {"id": "meta/other-model"}]}

READ_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {"type": "string"},
        "start_line": {"type": "integer"},
    },
    "required": ["path"],
}


@pytest.fixture(autouse=True)
def nim_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIM_TEST_KEY", "test-key")


def make_provider(fake_server: Any, **overrides: Any) -> NimProvider:
    kwargs: dict[str, Any] = {
        "base_url": fake_server.url,
        "model": MODEL,
        "api_key_env": "NIM_TEST_KEY",
        "timeout_seconds": 5.0,
        "retry_backoff_seconds": 0.0,
    }
    kwargs.update(overrides)
    return NimProvider(**kwargs)


def chat_response(
    *,
    content: str | None = "hello",
    tool_calls: list[dict[str, Any]] | None = None,
    finish_reason: str = "stop",
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {
        "model": MODEL,
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": usage
        or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


# --- health -------------------------------------------------------------


def test_init_ready_when_models_are_listed(fake_server) -> None:
    fake_server.route("GET", "/models", 200, MODELS_BODY)
    provider = make_provider(fake_server)
    provider.init()
    assert provider.state is ProviderState.READY
    capabilities = provider.capabilities()
    assert capabilities.supports(Capability.TEXT_GENERATION)
    assert capabilities.supports(Capability.STREAMING)
    assert capabilities.supports(Capability.TOOL_CALLING)
    assert capabilities.supports(Capability.REMOTE)
    assert MODEL in capabilities.model_ids

    request = fake_server.requests[0]
    assert request["headers"]["Authorization"] == "Bearer test-key"


def test_init_unavailable_without_key(fake_server, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NIM_TEST_KEY")
    provider = make_provider(fake_server)
    provider.init()
    assert provider.state is ProviderState.UNAVAILABLE
    assert "NIM_TEST_KEY" in (provider.detail or "")
    assert fake_server.requests == []


def test_init_unavailable_when_key_is_rejected(fake_server) -> None:
    fake_server.route("GET", "/models", 401, {"message": "unauthorized"})
    provider = make_provider(fake_server)
    provider.init()
    assert provider.state is ProviderState.UNAVAILABLE
    assert "401" in (provider.detail or "")
    assert "test-key" not in (provider.detail or "")


def test_init_unavailable_when_unreachable() -> None:
    provider = NimProvider(
        base_url="http://127.0.0.1:9",
        model=MODEL,
        api_key_env="NIM_TEST_KEY",
        timeout_seconds=1.0,
    )
    provider.init()
    assert provider.state is ProviderState.UNAVAILABLE


def test_init_degraded_when_models_are_empty(fake_server) -> None:
    fake_server.route("GET", "/models", 200, {"data": []})
    provider = make_provider(fake_server)
    provider.init()
    assert provider.state is ProviderState.DEGRADED


def test_init_degraded_when_models_are_malformed(fake_server) -> None:
    fake_server.route("GET", "/models", 200, "not json")
    provider = make_provider(fake_server)
    provider.init()
    assert provider.state is ProviderState.DEGRADED


# --- generation ---------------------------------------------------------


def _ready(fake_server: Any, **overrides: Any) -> NimProvider:
    fake_server.route("GET", "/models", 200, MODELS_BODY)
    provider = make_provider(fake_server, **overrides)
    provider.init()
    return provider


def test_generate_returns_text_and_usage(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route("POST", "/chat/completions", 200, chat_response())
    response = provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert response.content == "hello"
    assert response.provider == "nim"
    assert response.model == MODEL
    assert response.usage is not None
    assert response.usage.prompt_tokens == 10
    assert response.usage.completion_tokens == 5
    assert response.usage.total_tokens == 15

    body = json.loads(fake_server.requests[-1]["body"])
    assert body["model"] == MODEL
    assert body["max_tokens"] == 1024
    assert body["stream"] is False
    assert "tools" not in body
    assert "temperature" not in body


def test_generate_respects_request_overrides(fake_server) -> None:
    provider = _ready(fake_server, max_tokens=512)
    fake_server.route("POST", "/chat/completions", 200, chat_response())
    provider.generate(
        AIRequest(
            messages=[Message.user("hi")],
            system_prompt="be brief",
            temperature=0.3,
            max_tokens=64,
        )
    )
    body = json.loads(fake_server.requests[-1]["body"])
    assert body["max_tokens"] == 64
    assert body["temperature"] == 0.3
    assert body["messages"][0] == {"role": "system", "content": "be brief"}


def test_generate_translates_tool_names_both_ways(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route(
        "POST",
        "/chat/completions",
        200,
        chat_response(
            content=None,
            finish_reason="tool_calls",
            tool_calls=[
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "filesystem_read",
                        "arguments": '{"path": "notes.txt", "start_line": "3"}',
                    },
                }
            ],
        ),
    )
    request = AIRequest(
        messages=[Message.user("read notes.txt")],
        tools=[
            ToolDefinition(
                name="filesystem.read", description="read", input_schema=READ_SCHEMA
            )
        ],
    )
    response = provider.generate(request)
    assert response.tool_calls is not None
    call = response.tool_calls[0]
    assert call.name == "filesystem.read"
    assert call.arguments == {"path": "notes.txt", "start_line": 3}
    assert response.finish_reason.value == "tool_call"

    body = json.loads(fake_server.requests[-1]["body"])
    assert body["tools"][0]["function"]["name"] == "filesystem_read"
    assert body["tool_choice"] == "auto"


def test_generate_leaves_unknown_tool_names_for_the_pipeline(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route(
        "POST",
        "/chat/completions",
        200,
        chat_response(
            content=None,
            finish_reason="tool_calls",
            tool_calls=[
                {
                    "id": "call_1",
                    "function": {"name": "filesystem_delete", "arguments": "{}"},
                }
            ],
        ),
    )
    response = provider.generate(
        AIRequest(
            messages=[Message.user("delete it")],
            tools=[
                ToolDefinition(
                    name="filesystem.read", description="read", input_schema=READ_SCHEMA
                )
            ],
        )
    )
    assert response.tool_calls is not None
    # Wire-safe name, not a Great Sage id: the tool service rejects it as unknown.
    assert response.tool_calls[0].name == "filesystem_delete"


def test_generate_renders_assistant_tool_calls_and_results(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route("POST", "/chat/completions", 200, chat_response(content="done"))
    provider.generate(
        AIRequest(
            messages=[
                Message.user("read it"),
                Message(
                    role=Role.ASSISTANT,
                    content=[
                        ToolCallPart(
                            id="call_1", name="filesystem.read", arguments={"path": "a.txt"}
                        )
                    ],
                ),
                Message.tool("call_1", '{"success": true}'),
            ]
        )
    )
    body = json.loads(fake_server.requests[-1]["body"])
    assistant = body["messages"][1]
    assert assistant["tool_calls"][0]["function"]["name"] == "filesystem_read"
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == {
        "path": "a.txt"
    }
    assert body["messages"][2]["tool_call_id"] == "call_1"


def test_generate_retries_transient_failures_then_succeeds(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route_sequence(
        "POST",
        "/chat/completions",
        [
            (502, {"message": "bad gateway"}),
            (503, {"message": "service unavailable"}),
            (200, chat_response(content="recovered")),
        ],
    )
    response = provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert response.content == "recovered"
    posts = [r for r in fake_server.requests if r["method"] == "POST"]
    assert len(posts) == 3
    assert provider.state is ProviderState.READY


@pytest.mark.parametrize("status", [404, 408, 410, 429, 500, 502, 503, 504])
def test_generate_retries_all_transient_statuses(fake_server, status: int) -> None:
    provider = _ready(fake_server)
    fake_server.route_sequence(
        "POST",
        "/chat/completions",
        [(status, {"message": "transient"}), (200, chat_response(content="ok"))],
    )
    response = provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert response.content == "ok"
    posts = [r for r in fake_server.requests if r["method"] == "POST"]
    assert len(posts) == 2


def test_generate_stops_after_retry_budget(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route("POST", "/chat/completions", 502, {"message": "bad gateway"})
    with pytest.raises(ProviderError) as excinfo:
        provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert "502" in str(excinfo.value)
    posts = [r for r in fake_server.requests if r["method"] == "POST"]
    assert len(posts) == 3  # one attempt + two retries


def test_generate_does_not_retry_non_transient_client_error(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route("POST", "/chat/completions", 400, {"message": "bad request"})
    with pytest.raises(ProviderError) as excinfo:
        provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert "400" in str(excinfo.value)
    posts = [r for r in fake_server.requests if r["method"] == "POST"]
    assert len(posts) == 1


def test_generate_retry_backoff_is_exponential(
    fake_server, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("greatsage.intelligence.nim.time.sleep", sleeps.append)
    provider = _ready(fake_server, retry_backoff_seconds=0.25)
    fake_server.route_sequence(
        "POST",
        "/chat/completions",
        [
            (503, {"message": "busy"}),
            (503, {"message": "busy"}),
            (200, chat_response(content="ok")),
        ],
    )
    response = provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert response.content == "ok"
    assert sleeps == [0.25, 0.5]


def test_generate_retry_budget_is_clamped() -> None:
    high = NimProvider(max_retries=99, retry_backoff_seconds=0.0)
    low = NimProvider(max_retries=-3, retry_backoff_seconds=0.0)
    assert high._max_retries == 5
    assert low._max_retries == 0


def test_stream_retries_transient_failure_before_first_chunk(fake_server) -> None:
    sse = "\n".join(
        [
            'data: {"choices":[{"index":0,"delta":{"content":"Hello"},"finish_reason":null}]}',
            'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
            "",
        ]
    )
    provider = _ready(fake_server)
    fake_server.route_sequence(
        "POST",
        "/chat/completions",
        [(503, {"message": "busy"}), (200, sse)],
    )
    request = AIRequest(messages=[Message.user("hi")])
    chunks = asyncio.run(_collect(provider.stream(request)))
    assert [chunk.text for chunk in chunks if chunk.kind == "text"] == ["Hello"]
    assert chunks[-1].kind == "completion"
    posts = [r for r in fake_server.requests if r["method"] == "POST"]
    assert len(posts) == 2


def test_generate_requires_ready(fake_server) -> None:
    provider = make_provider(fake_server)
    with pytest.raises(ProviderUnavailableError):
        provider.generate(AIRequest(messages=[Message.user("hi")]))


def test_generate_reports_rejected_key_and_degrades(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route("POST", "/chat/completions", 401, {"message": "unauthorized"})
    with pytest.raises(ProviderUnavailableError):
        provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert provider.state is ProviderState.UNAVAILABLE


def test_generate_reports_rate_limit(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route("POST", "/chat/completions", 429, {"message": "slow down"})
    with pytest.raises(ProviderError) as excinfo:
        provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert "rate limit" in str(excinfo.value)


def test_generate_reports_server_errors_without_body_text(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route("POST", "/chat/completions", 500, {"message": "secret prompt echo"})
    with pytest.raises(ProviderError) as excinfo:
        provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert "500" in str(excinfo.value)
    assert "secret prompt echo" not in str(excinfo.value)


def test_generate_records_reasoning_tokens(fake_server) -> None:
    provider = _ready(fake_server)
    payload = chat_response()
    payload["usage"]["completion_tokens_details"] = {"reasoning_tokens": 42}
    fake_server.route("POST", "/chat/completions", 200, payload)
    response = provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert response.metadata.get("reasoning_tokens") == 42


def test_generate_rejects_missing_choices(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route("POST", "/chat/completions", 200, {"model": MODEL, "choices": []})
    with pytest.raises(ProviderError) as excinfo:
        provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert "no choices" in str(excinfo.value)


def test_generate_tolerates_non_dict_usage_and_null_content(fake_server) -> None:
    provider = _ready(fake_server)
    payload = chat_response(content=None)
    payload["usage"] = ["not", "a", "dict"]
    fake_server.route("POST", "/chat/completions", 200, payload)
    response = provider.generate(AIRequest(messages=[Message.user("hi")]))
    assert response.content == ""
    assert response.usage is None
    assert response.finish_reason.value == "stop"


def test_generate_skips_malformed_tool_call_entries(fake_server) -> None:
    provider = _ready(fake_server)
    fake_server.route(
        "POST",
        "/chat/completions",
        200,
        chat_response(
            content=None,
            finish_reason="tool_calls",
            tool_calls=[
                "junk",
                {"function": {"name": "filesystem_read", "arguments": "{}"}},
            ],
        ),
    )
    response = provider.generate(
        AIRequest(
            messages=[Message.user("read")],
            tools=[
                ToolDefinition(
                    name="filesystem.read", description="read", input_schema=READ_SCHEMA
                )
            ],
        )
    )
    assert response.tool_calls is not None
    assert len(response.tool_calls) == 1
    assert response.tool_calls[0].name == "filesystem.read"
    assert response.tool_calls[0].arguments == {}


def test_stream_yields_text_deltas_and_disables_thinking(fake_server) -> None:
    sse = "\n".join(
        [
            'data: {"choices":[{"index":0,"delta":{"content":"Hello"},"finish_reason":null}]}',
            'data: {"choices":[{"index":0,"delta":{"content":" there"},"finish_reason":null}]}',
            'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}],'
            '"usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5}}',
            "data: [DONE]",
            "",
        ]
    )
    fake_server.route("POST", "/chat/completions", 200, sse)
    provider = _ready(fake_server)
    request = AIRequest(
        messages=[Message.user("hi")],
        metadata={"think": False},
    )

    chunks = asyncio.run(_collect(provider.stream(request)))

    assert [chunk.text for chunk in chunks if chunk.kind == "text"] == [
        "Hello",
        " there",
    ]
    assert chunks[-1].kind == "completion"
    assert chunks[-1].finish_reason is not None
    assert chunks[-1].finish_reason.value == "stop"
    assert chunks[-1].usage is not None
    assert chunks[-1].usage.completion_tokens == 2
    body = json.loads(fake_server.requests[-1]["body"])
    assert body["stream"] is True
    assert body["chat_template_kwargs"] == {"enable_thinking": False}


def test_stream_rejects_tool_requests(fake_server) -> None:
    provider = _ready(fake_server)
    request = AIRequest(
        messages=[Message.user("read")],
        tools=[
            ToolDefinition(
                name="filesystem.read", description="read", input_schema=READ_SCHEMA
            )
        ],
    )
    with pytest.raises(ProviderError, match="does not support tool calls"):
        asyncio.run(_collect(provider.stream(request)))


async def _collect(stream: Any) -> list[Any]:
    return [chunk async for chunk in stream]


# --- wire-name map ------------------------------------------------------


def test_tool_name_map_resolves_collisions() -> None:
    names = ToolNameMap(
        [
            ToolDefinition(name="a.b", description="x"),
            ToolDefinition(name="a_b", description="x"),
        ]
    )
    first = names.wire("a.b")
    second = names.wire("a_b")
    assert first == "a_b"
    assert second == "a_b_2"
    assert names.resolve(first) == "a.b"
    assert names.resolve(second) == "a_b"
    assert names.wire("unknown.id") == "unknown_id"
