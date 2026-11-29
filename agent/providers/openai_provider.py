# Copyright 2026 Kanban Platform Contributors
"""OpenAIProvider adapter implementing LLMProvider protocol over AsyncOpenAI."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import time
from typing import TYPE_CHECKING, Any, Literal, NoReturn, TypeVar

import httpx
import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, model_validator

from agent.providers.base import (
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ChatTurnResponse,
    CompletionRequest,
    EmbedBatchRequest,
    EmittedToolCall,
    HealthStatus,
    LLMProvider,
    StreamChunk,
    StructuredRequest,
    StructuredResponse,
    ToolCallingProvider,
    ToolCallRequest,
    ToolProbeResult,
    ToolProbingProvider,
)
from agent.providers.errors import (
    ProviderError,
    ProviderHTTPError,
    ProviderPolicyError,
    ProviderProtocolError,
    ProviderRefusal,
    ProviderSchemaError,
    ProviderTimeout,
    ProviderUnavailable,
)
from agent.providers.schema_utils import (
    dereference_json_schema,
    make_strict_json_schema,
    strip_think_tags,
)
from kanban.ai_config.net_guard import (
    is_hard_denied,
    is_local_or_private_ip,
    is_private_lan_hostname,
)
from kanban.security.scrubber import scrub_text

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

__all__ = [
    "OpenAIProvider",
    "OpenAISettings",
]

TModel = TypeVar("TModel", bound=BaseModel)

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})
_HTTP_REDIRECT_MIN: int = 300
_HTTP_REDIRECT_MAX: int = 400
_HTTP_TOO_MANY_REQUESTS: int = 429
_HTTP_SERVER_ERROR_MIN: int = 500
_MAX_RESPONSE_BYTES: int = 8 * 1024 * 1024
_MAX_TOOL_CALLS: int = 8
_MAX_TOOL_ARGS_BYTES: int = 64 * 1024
_MAX_ERROR_CHARS: int = 512


async def enforce_response_cap(response: httpx.Response) -> None:
    """Refuse oversized non-streaming bodies (declared or actual) beyond 8 MiB."""
    if "text/event-stream" in response.headers.get("content-type", ""):
        return
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _MAX_RESPONSE_BYTES:
        msg = "Upstream response exceeds 8 MiB cap"
        raise ProviderProtocolError(msg, code="STREAM_TOO_LARGE")
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > _MAX_RESPONSE_BYTES:
            await response.aclose()
            msg = "Upstream response exceeds 8 MiB cap"
            raise ProviderProtocolError(msg, code="STREAM_TOO_LARGE")
        chunks.append(chunk)
    response._content = b"".join(chunks)  # noqa: SLF001  # re-arm body for the SDK reader


def _parse_openai_tool_calls(raw: object, allowed: frozenset[str]) -> tuple[ChatToolCall, ...]:
    """Validate structured tool_calls against allowlist, count and size caps."""
    if not raw:
        return ()
    items = list(raw) if isinstance(raw, (list, tuple)) else []
    if len(items) > _MAX_TOOL_CALLS:
        msg = f"OpenAI returned {len(items)} tool calls (max {_MAX_TOOL_CALLS})"
        raise ProviderProtocolError(msg, code="TOO_MANY_TOOL_CALLS")
    calls: list[ChatToolCall] = []
    for item in items:
        fn = getattr(item, "function", None)
        name = getattr(fn, "name", None)
        if not isinstance(name, str) or name not in allowed:
            msg = "OpenAI tool call names an undeclared tool"
            raise ProviderProtocolError(msg, code="TOOL_NOT_ALLOWED")
        raw_args = getattr(fn, "arguments", "") or ""
        if not isinstance(raw_args, str):
            msg = "OpenAI tool call arguments are not a JSON string"
            raise ProviderProtocolError(msg, code="PROTOCOL_ERROR")
        if len(raw_args.encode("utf-8")) > _MAX_TOOL_ARGS_BYTES:
            msg = "OpenAI tool call arguments too large"
            raise ProviderProtocolError(msg, code="TOOL_ARGS_TOO_LARGE")
        try:
            args = json.loads(raw_args) if raw_args.strip() else {}
        except json.JSONDecodeError as err:
            msg = "OpenAI tool call arguments are malformed JSON"
            raise ProviderProtocolError(msg, code="PROTOCOL_ERROR") from err
        if not isinstance(args, dict):
            msg = "OpenAI tool call arguments are not an object"
            raise ProviderProtocolError(msg, code="PROTOCOL_ERROR")
        call_id = getattr(item, "id", None)
        calls.append(
            ChatToolCall(
                id=call_id if isinstance(call_id, str) else None, name=name, arguments=args
            )
        )
    return tuple(calls)


def _image_url_parts(m: ChatMessage) -> list[dict[str, Any]]:
    """Build OpenAI image_url content parts using validated inline data URIs only."""
    return [
        {
            "type": "image_url",
            "image_url": {"url": f"data:{img.mime_type};base64,{img.data_base64}"},
        }
        for img in m.images
    ]


def _message_to_openai(m: ChatMessage) -> dict[str, Any]:
    """Map one ChatMessage to an OpenAI chat wire message."""
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.tool_call_id or "", "content": m.content}
    if m.role == "user" and m.images:
        parts: list[dict[str, Any]] = []
        if m.content != "":
            parts.append({"type": "text", "text": m.content})
        parts.extend(_image_url_parts(m))
        return {"role": "user", "content": parts}
    if m.role != "assistant":
        return {"role": m.role, "content": m.content}
    out: dict[str, Any] = {
        "role": "assistant",
        "content": m.content or (None if m.tool_calls else ""),
    }
    if m.tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.id or f"call_{i}",
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": json.dumps(tc.arguments, separators=(",", ":")),
                },
            }
            for i, tc in enumerate(m.tool_calls)
        ]
    return out


def _messages_to_openai(messages: tuple[ChatMessage, ...]) -> list[dict[str, Any]]:
    """Map ChatMessages to OpenAI wire messages, splitting tool-attached images safely."""
    wire: list[dict[str, Any]] = []
    for m in messages:
        wire.append(_message_to_openai(m))
        if m.role == "tool" and m.images:
            wire.append({"role": "user", "content": _image_url_parts(m)})
    return wire


def _validate_openai_base_url(url: HttpUrl) -> bool:
    """Validate OpenAI base_url and return whether it targets a local/private endpoint."""
    if url.username or url.password:
        msg = "base_url must not contain userinfo"
        raise ValueError(msg)
    if url.query:
        msg = "base_url must not contain query parameters"
        raise ValueError(msg)
    if url.fragment:
        msg = "base_url must not contain fragment"
        raise ValueError(msg)

    host = (url.host or "").strip("[]").lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if is_hard_denied(ip):
            msg = f"base_url must not target link-local, multicast, or metadata address '{host}'"
            raise ValueError(msg)
        if url.scheme != "https" and not is_local_or_private_ip(ip):
            msg = (
                "base_url must use HTTPS unless targeting loopback (127.0.0.1, ::1) or private LAN"
            )
            raise ValueError(msg)
        return is_local_or_private_ip(ip)

    if url.scheme != "https" and not is_private_lan_hostname(host):
        msg = "base_url must use HTTPS unless targeting loopback (127.0.0.1, ::1) or private LAN"
        raise ValueError(msg)
    return is_private_lan_hostname(host)


class OpenAISettings(BaseModel):
    """Configuration settings for OpenAI provider with residency and URL controls."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_key: SecretStr | None = None
    base_url: HttpUrl | None = None
    base_url_kind: Literal["openai", "azure", "vllm", "litellm"] = "openai"
    model_allowlist: tuple[str, ...] = Field(min_length=1)
    organization: str | None = None
    timeout_s: float = Field(default=30.0, ge=1.0, le=600.0)
    residency_tier: str = "openai-zdr-us"

    @model_validator(mode="after")
    def validate_settings(self) -> OpenAISettings:
        """Validate base URL scheme, host, and absence of userinfo/query/fragment."""
        is_local = False
        if self.base_url is not None:
            is_local = _validate_openai_base_url(self.base_url)

        if not is_local and (self.api_key is None or not self.api_key.get_secret_value().strip()):
            msg = "api_key is required for cloud OpenAI endpoints"
            raise ValueError(msg)

        return self


def _make_strict_json_schema(
    model: type[BaseModel], *, dereference: bool = False
) -> dict[str, Any]:
    """Generate OpenAI-compliant strict JSON schema with additionalProperties=False."""
    return make_strict_json_schema(model, dereference=dereference)


def _raise_ttft_timeout(ttft_ms: float, deadline: int) -> NoReturn:
    """Raise ProviderTimeout for TTFT SLA breach."""
    msg = f"TTFT SLA breached: {ttft_ms:.1f}ms > {deadline}ms"
    raise ProviderTimeout(msg, code="TIMEOUT")


class OpenAIProvider(LLMProvider, ToolCallingProvider, ToolProbingProvider):
    """Vendor-neutral LLM provider adapter for OpenAI and compatible inference endpoints."""

    def __init__(
        self,
        settings: OpenAISettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize provider with validated settings and optional HTTP transport."""
        self._settings: OpenAISettings = settings
        self._transport: httpx.AsyncBaseTransport | None = transport
        base_url_str = (
            str(settings.base_url) if settings.base_url is not None else "https://api.openai.com/v1"
        )
        self._http_client: httpx.AsyncClient = httpx.AsyncClient(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            event_hooks={"response": [enforce_response_cap]},
        )
        api_key_val = (
            settings.api_key.get_secret_value()
            if settings.api_key is not None and settings.api_key.get_secret_value()
            else "none"
        )
        self._client: AsyncOpenAI = AsyncOpenAI(
            api_key=api_key_val,
            base_url=base_url_str,
            organization=settings.organization,
            timeout=settings.timeout_s,
            max_retries=0,
            http_client=self._http_client,  # type: ignore[arg-type]
        )

    def __repr__(self) -> str:
        """Return safe developer-facing string with API key strictly excluded."""
        base_url = (
            str(self._settings.base_url) if self._settings.base_url else "https://api.openai.com/v1"
        )
        return (
            f"OpenAIProvider(base_url={base_url!r}, "
            f"models={self._settings.model_allowlist!r}, "
            f"residency_tier={self._settings.residency_tier!r})"
        )

    @property
    def residency_tier(self) -> str:
        """Return admin-configured data residency tier."""
        return self._settings.residency_tier

    @property
    def http_client(self) -> httpx.AsyncClient:
        """Return underlying HTTPX async client instance."""
        return self._http_client

    def _chat_kwargs(
        self,
        req: CompletionRequest | StructuredRequest[Any],
        **extra: object,
    ) -> dict[str, Any]:
        """Construct validated chat parameters enforcing store=False and allowlist bounds."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowlist"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")

        messages: list[dict[str, str]] = []
        if req.system_prompt:
            messages.append({"role": "system", "content": req.system_prompt})
        messages.append({"role": "user", "content": req.prompt})

        return {
            "model": req.model,
            "messages": messages,
            "store": False,
            "temperature": req.temperature,
            "max_tokens": req.max_output_tokens,
            **extra,
        }

    def _scrub(self, text: str) -> str:
        """Remove the configured API key and secret patterns; cap at 512 chars."""
        key = self._settings.api_key.get_secret_value() if self._settings.api_key else ""
        if key:
            text = text.replace(key, "[REDACTED]")
        return scrub_text(text)[:_MAX_ERROR_CHARS]

    def _map_and_raise(self, exc: Exception) -> NoReturn:  # noqa: C901
        """Map upstream OpenAI SDK and HTTPX exceptions to typed ProviderError hierarchy."""
        if isinstance(exc, ProviderError):
            raise exc
        cause = exc.__cause__
        if isinstance(cause, ProviderError):
            raise cause from exc
        if isinstance(exc, TimeoutError):
            raise ProviderTimeout(self._scrub(str(exc)), code="TIMEOUT") from exc

        if isinstance(exc, openai.APIStatusError):
            status = exc.status_code
            if _HTTP_REDIRECT_MIN <= status < _HTTP_REDIRECT_MAX:
                msg = f"Redirect refused ({status})"
                raise ProviderProtocolError(msg, code="REDIRECT_REFUSED") from exc
            if status == _HTTP_TOO_MANY_REQUESTS:
                retry_after = None
                if hasattr(exc.response, "headers") and "retry-after" in exc.response.headers:
                    with contextlib.suppress(ValueError):
                        retry_after = float(exc.response.headers["retry-after"])
                raise ProviderHTTPError(
                    self._scrub(str(exc)),
                    status=_HTTP_TOO_MANY_REQUESTS,
                    retry_after_s=retry_after,
                    code="RATE_LIMITED",
                ) from exc
            if status >= _HTTP_SERVER_ERROR_MIN:
                raise ProviderHTTPError(
                    self._scrub(str(exc)), status=status, code="UPSTREAM_5XX"
                ) from exc
            raise ProviderHTTPError(
                self._scrub(str(exc)), status=status, code="HTTP_ERROR"
            ) from exc

        if isinstance(exc, (openai.APITimeoutError, httpx.TimeoutException)):
            raise ProviderTimeout(self._scrub(str(exc)), code="TIMEOUT") from exc

        if isinstance(exc, (openai.APIConnectionError, httpx.ConnectError)):
            raise ProviderUnavailable(self._scrub(str(exc)), code="UNAVAILABLE") from exc

        raise ProviderError(self._scrub(str(exc)), code="PROVIDER_ERROR") from exc

    async def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        """Stream token-by-token completion chunks from OpenAI chat completion."""
        kwargs = self._chat_kwargs(req, stream=True, stream_options={"include_usage": True})
        t0 = time.perf_counter()
        index = 0
        first_chunk = True
        try:
            stream = await self._client.chat.completions.create(**kwargs)
            async for chunk in stream:
                delta = ""
                finish_reason: Literal["stop", "length", "tool_calls"] | None = None
                if chunk.choices:
                    choice = chunk.choices[0]
                    delta = choice.delta.content or ""
                    fr = choice.finish_reason
                    if fr in ("stop", "length", "tool_calls"):
                        finish_reason = fr

                ttft_ms = None
                if first_chunk:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                    first_chunk = False
                    if req.ttft_deadline_ms is not None and ttft_ms > req.ttft_deadline_ms:
                        _raise_ttft_timeout(ttft_ms, req.ttft_deadline_ms)

                prompt_tokens = chunk.usage.prompt_tokens if chunk.usage else None
                completion_tokens = chunk.usage.completion_tokens if chunk.usage else None

                yield StreamChunk(
                    delta=delta,
                    index=index,
                    finish_reason=finish_reason,
                    ttft_ms=ttft_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                )
                index += 1
        except Exception as exc:  # noqa: BLE001  # Map all exceptions to ProviderError
            self._map_and_raise(exc)

    async def generate_structured(
        self, req: StructuredRequest[TModel]
    ) -> StructuredResponse[TModel]:
        """Generate typed structured output parsed and validated into req.response_model."""
        t0 = time.perf_counter()
        strict_schema = _make_strict_json_schema(req.response_model, dereference=True)
        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": req.response_model.__name__,
                "strict": True,
                "schema": strict_schema,
            },
        }
        kwargs = self._chat_kwargs(req, response_format=response_format)
        try:
            resp = await self._client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001  # Map all exceptions to ProviderError
            self._map_and_raise(exc)

        total_latency_ms = (time.perf_counter() - t0) * 1000.0
        if not resp.choices:
            msg = "OpenAI returned empty choices list"
            raise ProviderProtocolError(msg, code="PROTOCOL_ERROR")

        choice = resp.choices[0]
        if getattr(choice.message, "refusal", None):
            refusal_text = str(choice.message.refusal)
            raise ProviderRefusal(refusal_text, code="REFUSAL")

        content = choice.message.content or ""
        cleaned_content = strip_think_tags(content)
        try:
            raw_data = json.loads(cleaned_content)
            parsed = req.response_model.model_validate(raw_data)
        except Exception as exc:
            msg = f"Output validation failed against schema {req.response_model.__name__}: {exc}"
            raise ProviderSchemaError(msg, code="SCHEMA_ERROR") from exc

        prompt_tokens = resp.usage.prompt_tokens if resp.usage else 0
        completion_tokens = resp.usage.completion_tokens if resp.usage else 0

        return StructuredResponse(
            parsed=parsed,
            raw_json=cleaned_content,
            tool_trace=(),
            ttft_ms=total_latency_ms,
            total_latency_ms=total_latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
        """Run one tool-calling chat turn; tool calls come only from structured fields."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowlist"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")
        kwargs: dict[str, Any] = {
            "model": req.model,
            "messages": _messages_to_openai(req.messages),
            "store": False,
            "temperature": req.temperature,
            "max_tokens": req.max_output_tokens,
        }
        if req.tools:
            kwargs["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": dereference_json_schema(t.parameters),
                    },
                }
                for t in req.tools
            ]
        elif req.response_model is not None:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": req.response_model.__name__,
                    "strict": True,
                    "schema": _make_strict_json_schema(req.response_model, dereference=True),
                },
            }
        allowed = frozenset(t.name for t in req.tools)
        t0 = time.perf_counter()
        try:
            async with asyncio.timeout(
                req.ttft_deadline_ms / 1000.0 if req.ttft_deadline_ms is not None else None
            ):
                resp = await self._client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001  # Map all exceptions to ProviderError
            self._map_and_raise(exc)
        latency_ms = (time.perf_counter() - t0) * 1000.0
        if not resp.choices:
            msg = "OpenAI returned empty choices list"
            raise ProviderProtocolError(msg, code="PROTOCOL_ERROR")
        choice = resp.choices[0]
        if getattr(choice.message, "refusal", None):
            raise ProviderRefusal(self._scrub(str(choice.message.refusal)), code="REFUSAL")
        tool_calls = _parse_openai_tool_calls(getattr(choice.message, "tool_calls", None), allowed)
        raw_content = choice.message.content or ""
        return ChatTurnResponse(
            message=ChatMessage(
                role="assistant",
                content=strip_think_tags(raw_content),
                tool_calls=tool_calls,
            ),
            raw_content=raw_content,
            done_reason=choice.finish_reason,
            ttft_ms=latency_ms,
            total_latency_ms=latency_ms,
            prompt_tokens=resp.usage.prompt_tokens if resp.usage else 0,
            completion_tokens=resp.usage.completion_tokens if resp.usage else 0,
        )

    async def probe_tool_call(self, req: ToolCallRequest) -> ToolProbeResult:  # noqa: C901, PLR0912, PLR0915
        """Stream a single turn with tools and abort immediately on first tool call."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowlist"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")

        messages: list[dict[str, str]] = []
        if req.system_prompt:
            messages.append({"role": "system", "content": req.system_prompt})
        messages.append({"role": "user", "content": req.prompt})

        kwargs: dict[str, Any] = {
            "model": req.model,
            "messages": messages,
            "store": False,
            "temperature": req.temperature,
            "max_tokens": min(req.max_output_tokens, 256),
            "stream": True,
            "stream_options": {"include_usage": True},
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": dereference_json_schema(t.parameters),
                    },
                }
                for t in req.tools
            ],
        }

        t0 = time.perf_counter()
        ttft_ms: float | None = None
        first_chunk = True
        prompt_tokens = 0
        completion_tokens = 0
        raw_content_parts: list[str] = []
        done_reason: str | None = None
        aborted_early = False
        acc: dict[int, dict[str, Any]] = {}
        stream: Any = None

        try:
            async with asyncio.timeout(
                req.ttft_deadline_ms / 1000.0 if req.ttft_deadline_ms is not None else None
            ):
                stream = await self._client.chat.completions.create(**kwargs)
                try:
                    async for chunk in stream:
                        if first_chunk:
                            ttft_ms = (time.perf_counter() - t0) * 1000.0
                            first_chunk = False
                        if getattr(chunk, "usage", None) is not None:
                            prompt_tokens = chunk.usage.prompt_tokens or 0
                            completion_tokens = chunk.usage.completion_tokens or 0
                        if not getattr(chunk, "choices", None):
                            continue
                        choice = chunk.choices[0]
                        delta = choice.delta
                        if getattr(delta, "refusal", None):
                            raise ProviderRefusal(
                                self._scrub(str(delta.refusal)), code="REFUSAL"
                            )
                        if getattr(delta, "content", None):
                            raw_content_parts.append(delta.content)

                        break_outer = False
                        for tc_delta in getattr(delta, "tool_calls", None) or ():
                            idx = getattr(tc_delta, "index", 0)
                            if idx is None:
                                idx = 0
                            if idx > 0 and 0 in acc:
                                aborted_early = True
                                break_outer = True
                                break
                            entry = acc.setdefault(
                                idx,
                                {"id": None, "name": "", "args_parts": [], "args_bytes": 0},
                            )
                            tc_id = getattr(tc_delta, "id", None)
                            if isinstance(tc_id, str) and tc_id:
                                entry["id"] = tc_id
                            fn = getattr(tc_delta, "function", None)
                            if fn is not None:
                                fn_name = getattr(fn, "name", None)
                                if isinstance(fn_name, str) and fn_name:
                                    entry["name"] += fn_name
                                fn_args = getattr(fn, "arguments", None)
                                if isinstance(fn_args, str) and fn_args:
                                    entry["args_bytes"] += len(fn_args.encode("utf-8"))
                                    if entry["args_bytes"] > _MAX_TOOL_ARGS_BYTES:
                                        msg = "OpenAI tool call arguments too large"
                                        raise ProviderProtocolError(
                                            msg, code="TOOL_ARGS_TOO_LARGE"
                                        )
                                    entry["args_parts"].append(fn_args)

                        if break_outer:
                            break

                        if 0 in acc and acc[0]["name"]:
                            joined_0 = "".join(acc[0]["args_parts"]).strip()
                            if joined_0.startswith("{") and joined_0.endswith("}"):
                                with contextlib.suppress(json.JSONDecodeError):
                                    parsed_0 = json.loads(joined_0)
                                    if isinstance(parsed_0, dict):
                                        aborted_early = True
                                        break

                        fr = getattr(choice, "finish_reason", None)
                        if fr is not None:
                            done_reason = str(fr)
                            if fr == "tool_calls" and acc:
                                aborted_early = True
                                break
                finally:
                    if stream is not None and hasattr(stream, "aclose"):
                        with contextlib.suppress(Exception):
                            await stream.aclose()
        except Exception as exc:
            if isinstance(exc, openai.APIStatusError) and exc.status_code == 400:  # noqa: PLR2004
                err_lower = str(exc).lower()
                if any(
                    marker in err_lower
                    for marker in ("tool", "function", "unsupported", "not support")
                ):
                    raise ProviderPolicyError(
                        self._scrub(str(exc)), code="TOOL_CALLING_UNSUPPORTED"
                    ) from exc
            self._map_and_raise(exc)

        emitted: list[EmittedToolCall] = []
        for idx in sorted(acc):
            entry = acc[idx]
            name = str(entry["name"])
            raw_args = "".join(entry["args_parts"])
            try:
                parsed_args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError as err:
                msg = "OpenAI tool call arguments are malformed JSON"
                raise ProviderProtocolError(msg, code="PROTOCOL_ERROR") from err
            if not isinstance(parsed_args, dict):
                msg = "OpenAI tool call arguments are not an object"
                raise ProviderProtocolError(msg, code="PROTOCOL_ERROR")
            emitted.append(
                EmittedToolCall(
                    id=entry["id"] if isinstance(entry["id"], str) else None,
                    name=name,
                    arguments=parsed_args,
                )
            )

        total_latency_ms = (time.perf_counter() - t0) * 1000.0
        return ToolProbeResult(
            tool_calls=tuple(emitted),
            aborted_early=aborted_early,
            ttft_ms=ttft_ms if ttft_ms is not None else total_latency_ms,
            total_latency_ms=total_latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            raw_content="".join(raw_content_parts),
            done_reason=done_reason,
        )

    async def embed_batch(self, req: EmbedBatchRequest) -> list[list[float]]:
        """Generate batch vector embeddings for up to 64 inputs."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowlist"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")

        try:
            resp = await self._client.embeddings.create(
                model=req.model,
                input=list(req.inputs),
            )
        except Exception as exc:  # noqa: BLE001  # Map all exceptions to ProviderError
            self._map_and_raise(exc)

        return [item.embedding for item in resp.data]

    async def health_probe(self) -> HealthStatus:
        """Probe upstream availability by retrieving the first allowlisted model."""
        t0 = time.perf_counter()
        try:
            target_model = self._settings.model_allowlist[0]
            await self._client.models.retrieve(target_model)
            latency = (time.perf_counter() - t0) * 1000.0
            return HealthStatus(
                ok=True,
                latency_ms=latency,
                models=self._settings.model_allowlist,
            )
        except Exception as exc:  # noqa: BLE001  # Health probe must never raise
            latency = (time.perf_counter() - t0) * 1000.0
            return HealthStatus(
                ok=False,
                latency_ms=latency,
                models=(),
                detail=self._scrub(str(exc)),
            )
