"""NVIDIA NIM provider (OpenAI-compatible chat completions).

NIM exposes an OpenAI-style `POST /v1/chat/completions` endpoint with native
tool calling. This adapter maps that wire format onto the provider-neutral
models and never bypasses the tool security pipeline: it only proposes calls.

Boundary rules:

- The API key comes from the environment variable named by `api_key_env`
  (default `NVIDIA_NIM_API_KEY`); it is never logged, stored in config, or
  written to events.
- Function names on the wire must match ``[A-Za-z0-9_-]+``; Great Sage tool ids
  use dots (`filesystem.read`), so this adapter translates outbound names and
  translates the model's answer back. Collisions receive a numeric suffix.
- Prompts leave the machine when a remote provider is enabled — that is an
  explicit operator decision, documented in docs/CONFIGURATION.md.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
from datetime import UTC, datetime
from typing import Any, NoReturn

from greatsage.exceptions import ProviderError, ProviderUnavailableError
from greatsage.intelligence import transport
from greatsage.intelligence.models import (
    AIRequest,
    AIResponse,
    FinishReason,
    Message,
    StreamChunk,
    TokenUsage,
    ToolCall,
    ToolCallPart,
    ToolDefinition,
)
from greatsage.intelligence.provider import (
    AIProvider,
    Capability,
    ProviderCapabilities,
    ProviderHealth,
    ProviderState,
)
from greatsage.intelligence.toolargs import normalise_tool_arguments

log = logging.getLogger("greatsage.intelligence.nim")

NIM_DEFAULT_URL = "https://integrate.api.nvidia.com/v1"

_WIRE_NAME = re.compile(r"[^A-Za-z0-9_-]+")

# Transient failures worth another attempt. The NIM free tier intermittently
# returns gateway errors and briefly missing model routes; retries are small
# and bounded so an unavailable provider still fails in seconds.
_TRANSIENT_STATUSES = frozenset({404, 408, 410, 425, 429, 500, 502, 503, 504})
_DEFAULT_MAX_RETRIES = 2
_MAX_RETRIES_CEILING = 5
_DEFAULT_RETRY_BACKOFF_SECONDS = 0.5
_RETRY_BACKOFF_CEILING_SECONDS = 5.0


def _retry_delay(backoff: float, retry_index: int) -> float:
    """Exponential delay for retry ``retry_index`` (0-based), capped."""
    return min(backoff * (2.0**retry_index), _RETRY_BACKOFF_CEILING_SECONDS)


def _wire_name(tool_id: str) -> str:
    """NIM function names allow only letters, digits, underscores, and dashes."""
    cleaned = _WIRE_NAME.sub("_", tool_id).strip("_")
    return cleaned or "tool"


class ToolNameMap:
    """Bidirectional map between Great Sage tool ids and wire function names."""

    def __init__(self, tools: tuple[ToolDefinition, ...] | list[ToolDefinition]) -> None:
        used: set[str] = set()
        self._to_wire: dict[str, str] = {}
        for tool in tools:
            base = _wire_name(tool.name)
            name = base
            suffix = 2
            while name in used:
                name = f"{base}_{suffix}"
                suffix += 1
            used.add(name)
            self._to_wire[tool.name] = name
        self._from_wire = {wire: tool_id for tool_id, wire in self._to_wire.items()}

    def wire(self, tool_id: str) -> str:
        return self._to_wire.get(tool_id, _wire_name(tool_id))

    def resolve(self, wire_name: str) -> str:
        return self._from_wire.get(wire_name, wire_name)


def _map_finish_reason(reason: str | None) -> FinishReason:
    if reason == "length":
        return FinishReason.LENGTH
    if reason in ("tool_calls", "function_call"):
        return FinishReason.TOOL_CALL
    if reason == "content_filter":
        return FinishReason.CONTENT_FILTERED
    return FinishReason.STOP


def _parse_tool_calls(
    raw: Any,
    names: ToolNameMap,
    schemas: dict[str, dict[str, Any]],
) -> list[ToolCall] | None:
    if not isinstance(raw, list) or not raw:
        return None
    calls: list[ToolCall] = []
    for index, call in enumerate(raw):
        if not isinstance(call, dict):
            continue
        raw_function = call.get("function")
        function: dict[str, Any] = raw_function if isinstance(raw_function, dict) else {}
        name = names.resolve(str(function.get("name") or ""))
        arguments = normalise_tool_arguments(function.get("arguments"), schemas.get(name))
        calls.append(
            ToolCall(
                id=str(call.get("id") or f"call_{index + 1}"),
                name=name,
                arguments=arguments,
            )
        )
    return calls or None


class NimProvider(AIProvider):
    """Adapter for NVIDIA NIM's OpenAI-compatible chat completions."""

    def __init__(
        self,
        *,
        base_url: str = NIM_DEFAULT_URL,
        model: str = "",
        api_key_env: str = "NVIDIA_NIM_API_KEY",
        timeout_seconds: float = 120.0,
        max_tokens: int = 1024,
        provider_id: str = "nim",
        max_retries: int = _DEFAULT_MAX_RETRIES,
        retry_backoff_seconds: float = _DEFAULT_RETRY_BACKOFF_SECONDS,
    ) -> None:
        super().__init__(provider_id)
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key_env = api_key_env
        self._timeout = timeout_seconds
        self._max_tokens = max_tokens
        self._max_retries = max(0, min(int(max_retries), _MAX_RETRIES_CEILING))
        self._retry_backoff = max(0.0, float(retry_backoff_seconds))
        self._models: tuple[str, ...] = ()

    # --- identity -------------------------------------------------------

    def capabilities(self) -> ProviderCapabilities:
        model_ids = self._models
        if not model_ids and self._model:
            model_ids = (self._model,)
        return ProviderCapabilities(
            capabilities=frozenset(
                {
                    Capability.TEXT_GENERATION,
                    Capability.STREAMING,
                    Capability.TOOL_CALLING,
                    Capability.REMOTE,
                }
            ),
            model_ids=model_ids,
        )

    # --- health ---------------------------------------------------------

    def _read_key(self) -> str | None:
        value = os.environ.get(self._api_key_env, "").strip()
        return value or None

    def _probe_health(self) -> ProviderHealth:
        started = time.monotonic()
        now = datetime.now(UTC)
        key = self._read_key()
        if key is None:
            return ProviderHealth(
                provider_id=self._provider_id,
                ok=False,
                state=ProviderState.UNAVAILABLE,
                detail=f"missing environment variable {self._api_key_env}",
                last_check=now,
            )
        try:
            data = transport.request_json(
                self._base_url + "/models",
                headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
                timeout=min(self._timeout, 15.0),
                default_timeout=15.0,
            )
            latency = (time.monotonic() - started) * 1000.0
            models = self._model_ids(data)
            self._models = models
            if not models:
                return ProviderHealth(
                    provider_id=self._provider_id,
                    ok=False,
                    state=ProviderState.DEGRADED,
                    detail="models endpoint returned no models",
                    latency_ms=latency,
                    last_check=now,
                )
            return ProviderHealth(
                provider_id=self._provider_id,
                ok=True,
                state=ProviderState.READY,
                detail=f"{len(models)} models available",
                latency_ms=latency,
                model_loaded=self._model or models[0],
                last_check=now,
            )
        except transport.HTTPErrorStatus as exc:
            detail = (
                f"models probe rejected the api key (HTTP {exc.status})"
                if exc.status in (401, 403)
                else f"models probe failed (HTTP {exc.status})"
            )
            return ProviderHealth(
                provider_id=self._provider_id,
                ok=False,
                state=ProviderState.UNAVAILABLE,
                detail=detail,
                latency_ms=(time.monotonic() - started) * 1000.0,
                last_check=now,
            )
        except urllib.error.URLError as exc:
            return ProviderHealth(
                provider_id=self._provider_id,
                ok=False,
                state=ProviderState.UNAVAILABLE,
                detail=f"unreachable: {getattr(exc, 'reason', exc)}",
                latency_ms=(time.monotonic() - started) * 1000.0,
                last_check=now,
            )
        except ValueError:
            return ProviderHealth(
                provider_id=self._provider_id,
                ok=False,
                state=ProviderState.DEGRADED,
                detail="malformed models response",
                latency_ms=(time.monotonic() - started) * 1000.0,
                last_check=now,
            )

    @staticmethod
    def _model_ids(data: Any) -> tuple[str, ...]:
        if not isinstance(data, dict):
            return ()
        entries = data.get("data")
        if not isinstance(entries, list):
            return ()
        return tuple(
            str(entry["id"])
            for entry in entries
            if isinstance(entry, dict) and isinstance(entry.get("id"), str)
        )

    # --- generation -----------------------------------------------------

    def _wait_before_retry(
        self, status: int | None, retry_index: int, *, stream: bool
    ) -> None:
        delay = _retry_delay(self._retry_backoff, retry_index)
        detail = f"HTTP {status}" if status is not None else "connection error"
        log.warning(
            "nim %stransient %s; retrying in %.2fs (retry %d/%d)",
            "stream " if stream else "",
            detail,
            delay,
            retry_index + 1,
            self._max_retries,
            extra={
                "component": "intelligence",
                "provider": self._provider_id,
                "status": status,
            },
        )
        if delay > 0:
            time.sleep(delay)

    def _raise_http_error(
        self, exc: transport.HTTPErrorStatus, *, stream: bool
    ) -> NoReturn:
        if exc.status in (401, 403):
            self._set_state(ProviderState.UNAVAILABLE, "api key rejected")
            raise ProviderUnavailableError(
                f"nim rejected the api key (HTTP {exc.status})"
            ) from exc
        if exc.status == 429:
            raise ProviderError("nim rate limit reached (HTTP 429)") from exc
        label = "nim stream failed" if stream else "nim request failed"
        raise ProviderError(f"{label} (HTTP {exc.status})") from exc

    def _request_chat(
        self,
        body: dict[str, Any],
        *,
        key: str,
        timeout: float,
    ) -> Any:
        """POST chat completions with bounded retries on transient failures."""
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            try:
                return transport.request_json(
                    self._base_url + "/chat/completions",
                    method="POST",
                    body=body,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                    },
                    timeout=timeout,
                    default_timeout=self._timeout,
                )
            except transport.HTTPErrorStatus as exc:
                if exc.status in _TRANSIENT_STATUSES and attempt < self._max_retries:
                    self._wait_before_retry(exc.status, attempt, stream=False)
                    continue
                self._raise_http_error(exc, stream=False)
            except urllib.error.URLError as exc:
                if attempt < self._max_retries:
                    self._wait_before_retry(None, attempt, stream=False)
                    continue
                self._set_state(ProviderState.UNAVAILABLE, "connection failed")
                raise ProviderUnavailableError(
                    f"nim unreachable: {getattr(exc, 'reason', exc)}"
                ) from exc
        raise ProviderError("nim request failed after retries")  # pragma: no cover

    def generate(self, request: AIRequest) -> AIResponse:
        self._require_ready()
        if request.tools:
            self._require_capability(Capability.TOOL_CALLING)
        key = self._read_key()
        if key is None:
            raise ProviderUnavailableError(
                f"nim requires environment variable {self._api_key_env}"
            )
        names = ToolNameMap(request.tools or ())
        body = self._chat_body(request, names)
        started = datetime.now(UTC)
        data = self._request_chat(
            body,
            key=key,
            timeout=request.timeout or self._timeout,
        )
        if not isinstance(data, dict):
            raise ProviderError("nim returned a non-object response")

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError("nim returned no choices")
        choice = choices[0] if isinstance(choices[0], dict) else {}
        raw_message = choice.get("message")
        message: dict[str, Any] = raw_message if isinstance(raw_message, dict) else {}
        schemas = {tool.name: tool.input_schema for tool in (request.tools or [])}
        tool_calls = _parse_tool_calls(message.get("tool_calls"), names, schemas)
        content = message.get("content")
        text = content if isinstance(content, str) else ""
        finish_reason = _map_finish_reason(
            choice.get("finish_reason") if isinstance(choice.get("finish_reason"), str) else None
        )
        if tool_calls:
            finish_reason = FinishReason.TOOL_CALL
        raw_usage = data.get("usage")
        usage = self._usage(raw_usage)
        metadata: dict[str, Any] = {}
        details = (
            raw_usage.get("completion_tokens_details")
            if isinstance(raw_usage, dict)
            else None
        )
        if isinstance(details, dict) and isinstance(details.get("reasoning_tokens"), int):
            metadata["reasoning_tokens"] = details["reasoning_tokens"]
        model = str(data.get("model") or request.model or self._model)
        elapsed = (datetime.now(UTC) - started).total_seconds() * 1000.0
        log.info(
            "nim generate completed",
            extra={
                "component": "intelligence",
                "provider": self._provider_id,
                "duration_ms": elapsed,
                "model": model,
                "tool_calls": len(tool_calls or ()),
            },
        )
        return AIResponse(
            request_id=request.request_id,
            provider=self._provider_id,
            model=model,
            content=text,
            finish_reason=finish_reason,
            usage=usage,
            tool_calls=tool_calls,
            metadata=metadata,
        )

    async def stream(self, request: AIRequest) -> Any:
        """Yield text deltas from NIM's OpenAI-compatible SSE stream.

        Tool calls are not streamed by this adapter; voice chat is tool-free,
        and the agent loop keeps using the non-streaming ``generate`` path.
        """
        self._require_ready()
        if request.tools:
            raise ProviderError("nim streaming does not support tool calls")
        key = self._read_key()
        if key is None:
            raise ProviderUnavailableError(
                f"nim requires environment variable {self._api_key_env}"
            )
        body = self._chat_body(request, ToolNameMap(()))
        body["stream"] = True
        finish_reason = FinishReason.STOP
        usage: TokenUsage | None = None
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            emitted = False
            finish_reason = FinishReason.STOP
            usage = None
            try:
                for line in transport.request_lines(
                    self._base_url + "/chat/completions",
                    method="POST",
                    body=body,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                        "Accept": "text/event-stream",
                    },
                    timeout=request.timeout or self._timeout,
                    default_timeout=self._timeout,
                ):
                    payload = line.strip()
                    if not payload or payload.startswith(":"):
                        continue
                    if payload.startswith("data:"):
                        payload = payload[5:].strip()
                    if not payload:
                        continue
                    if payload == "[DONE]":
                        break
                    try:
                        data = json.loads(payload)
                    except ValueError:
                        continue
                    if not isinstance(data, dict):
                        continue
                    if data.get("error"):
                        yield StreamChunk.error_chunk(str(data["error"]))
                        return
                    raw_usage = data.get("usage")
                    if isinstance(raw_usage, dict):
                        usage = self._usage(raw_usage)
                    choices = data.get("choices")
                    if not isinstance(choices, list) or not choices:
                        continue
                    choice = choices[0] if isinstance(choices[0], dict) else {}
                    delta = choice.get("delta")
                    if isinstance(delta, dict):
                        content = delta.get("content")
                        if isinstance(content, str) and content:
                            emitted = True
                            yield StreamChunk.text_delta(content)
                    raw_finish = choice.get("finish_reason")
                    if isinstance(raw_finish, str):
                        finish_reason = _map_finish_reason(raw_finish)
                break
            except transport.HTTPErrorStatus as exc:
                if (
                    exc.status in _TRANSIENT_STATUSES
                    and not emitted
                    and attempt < self._max_retries
                ):
                    self._wait_before_retry(exc.status, attempt, stream=True)
                    continue
                self._raise_http_error(exc, stream=True)
            except urllib.error.URLError as exc:
                if not emitted and attempt < self._max_retries:
                    self._wait_before_retry(None, attempt, stream=True)
                    continue
                self._set_state(ProviderState.UNAVAILABLE, "connection failed")
                raise ProviderUnavailableError(
                    f"nim unreachable: {getattr(exc, 'reason', exc)}"
                ) from exc
            except Exception as exc:
                raise ProviderError(f"nim stream failed: {exc}") from exc
        yield StreamChunk.completion(finish_reason, usage=usage)

    @staticmethod
    def _usage(raw: Any) -> TokenUsage | None:
        if not isinstance(raw, dict):
            return None
        prompt = raw.get("prompt_tokens")
        completion = raw.get("completion_tokens")
        total = raw.get("total_tokens")
        if prompt is None and completion is None and total is None:
            return None
        return TokenUsage(
            prompt_tokens=prompt if isinstance(prompt, int) else None,
            completion_tokens=completion if isinstance(completion, int) else None,
            total_tokens=total if isinstance(total, int) else None,
        )

    def _chat_body(self, request: AIRequest, names: ToolNameMap) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        if request.system_prompt:
            messages.append({"role": "system", "content": request.system_prompt})
        for message in request.messages:
            messages.append(self._render_message(message, names))
        body: dict[str, Any] = {
            "model": request.model or self._model,
            "messages": messages,
            "stream": False,
            "max_tokens": request.max_tokens or self._max_tokens,
        }
        if request.temperature is not None:
            body["temperature"] = request.temperature
        # Voice chat sets think=False so the model answers immediately instead
        # of spending seconds on an internal reasoning trace first.
        think = request.metadata.get("think")
        if isinstance(think, bool):
            body["chat_template_kwargs"] = {"enable_thinking": think}
        if request.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": names.wire(tool.name),
                        "description": tool.description,
                        "parameters": tool.input_schema,
                    },
                }
                for tool in request.tools
            ]
            body["tool_choice"] = "auto"
        return body

    def _render_message(self, message: Message, names: ToolNameMap) -> dict[str, Any]:
        role = message.role.value
        if isinstance(message.content, str):
            plain: dict[str, Any] = {"role": role, "content": message.content}
            if message.tool_call_id:
                plain["tool_call_id"] = message.tool_call_id
            return plain
        texts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        for part in message.content:
            if isinstance(part, ToolCallPart):
                tool_calls.append(
                    {
                        "id": part.id or f"call_{len(tool_calls) + 1}",
                        "type": "function",
                        "function": {
                            "name": names.wire(part.name),
                            "arguments": json.dumps(part.arguments, ensure_ascii=False),
                        },
                    }
                )
            else:
                texts.append(part.text)
        rendered: dict[str, Any] = {"role": role, "content": "".join(texts) or None}
        if tool_calls:
            rendered["tool_calls"] = tool_calls
        if message.tool_call_id:
            rendered["tool_call_id"] = message.tool_call_id
        return rendered


__all__ = ["NIM_DEFAULT_URL", "NimProvider", "ToolNameMap"]
