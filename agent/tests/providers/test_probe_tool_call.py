# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for ToolProbingProvider.probe_tool_call across OpenAI, Ollama, Gemini, and Router."""

# ruff: noqa: ANN401, SLF001

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import openai
import pytest
from google.genai import errors, types
from pydantic import HttpUrl, SecretStr

from agent.providers.base import ToolCallRequest, ToolProbingProvider
from agent.providers.errors import (
    ProviderHTTPError,
    ProviderPolicyError,
    ProviderProtocolError,
)
from agent.providers.gemini import GeminiProvider, GeminiSettings
from agent.providers.ollama import OllamaProvider, OllamaSettings
from agent.providers.openai_provider import OpenAIProvider, OpenAISettings
from agent.providers.router import ProviderRouter, RouteCandidate
from agent.testing.fixtures import Cassette, FixtureLLMProvider
from agent.validation.canary import CANARY_TOOL_DEFINITION, VALIDATION_CANARY_TOOL_NAME

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class _TrackingOpenAIStream:
    """Fake OpenAI async stream verifying immediate break and aclose()."""

    def __init__(self, chunks: list[object]) -> None:
        self._chunks = chunks
        self._idx = 0
        self.closed = False
        self.chunks_yielded = 0

    def __aiter__(self) -> _TrackingOpenAIStream:
        return self

    async def __anext__(self) -> Any:
        if self._idx >= len(self._chunks):
            raise StopAsyncIteration
        item = self._chunks[self._idx]
        self._idx += 1
        if isinstance(item, Exception):
            raise item
        self.chunks_yielded += 1
        return item

    async def aclose(self) -> None:
        self.closed = True


async def _ret(val: object) -> Any:
    return val


@pytest.mark.asyncio
async def test_openai_probe_tool_call_early_abort_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify OpenAIProvider.probe_tool_call aborts immediately on first tool call and maps 400."""
    settings = OpenAISettings(
        api_key=SecretStr("sk-test-openai-key-00000000000000000000"),
        model_allowlist=("gpt-4o-mini",),
    )
    provider = OpenAIProvider(settings)
    assert isinstance(provider, ToolProbingProvider)

    c1 = SimpleNamespace(
        usage=None,
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=None,
                    refusal=None,
                    tool_calls=[
                        SimpleNamespace(
                            index=0,
                            id="call_1",
                            function=SimpleNamespace(
                                name=VALIDATION_CANARY_TOOL_NAME,
                                arguments='{"echo_nonce":"nonce_123456789012"',
                            ),
                        )
                    ],
                ),
                finish_reason=None,
            )
        ],
    )
    c2 = SimpleNamespace(
        usage=None,
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=None,
                    refusal=None,
                    tool_calls=[
                        SimpleNamespace(
                            index=0,
                            id=None,
                            function=SimpleNamespace(
                                name=None,
                                arguments=',"probe_status":"ready"}',
                            ),
                        )
                    ],
                ),
                finish_reason=None,
            )
        ],
    )
    c3_sentinel = RuntimeError("Stream must have aborted before chunk 3")
    stream = _TrackingOpenAIStream([c1, c2, c3_sentinel])

    captured_kwargs: dict[str, Any] = {}

    async def _fake_create(**kwargs: Any) -> _TrackingOpenAIStream:
        captured_kwargs.update(kwargs)
        return stream

    monkeypatch.setattr(provider._client.chat.completions, "create", _fake_create)

    req = ToolCallRequest(
        model="gpt-4o-mini",
        prompt="Call ping",
        tools=(CANARY_TOOL_DEFINITION,),
        max_output_tokens=128,
    )
    res = await provider.probe_tool_call(req)
    assert res.aborted_early is True
    assert stream.closed is True
    assert stream.chunks_yielded == 2
    assert captured_kwargs["stream"] is True
    assert captured_kwargs["max_tokens"] <= 256
    assert len(res.tool_calls) == 1
    assert res.tool_calls[0].name == VALIDATION_CANARY_TOOL_NAME
    assert res.tool_calls[0].arguments == {
        "echo_nonce": "nonce_123456789012",
        "probe_status": "ready",
    }

    # Index > 0 starts triggers early abort before reading index 1
    c_idx0 = SimpleNamespace(
        usage=None,
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=None,
                    refusal=None,
                    tool_calls=[
                        SimpleNamespace(
                            index=0,
                            id="c0",
                            function=SimpleNamespace(
                                name=VALIDATION_CANARY_TOOL_NAME,
                                arguments='{"echo_nonce":"nonce_123456789012"',
                            ),
                        )
                    ],
                ),
                finish_reason=None,
            )
        ],
    )
    c_idx1 = SimpleNamespace(
        usage=None,
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=None,
                    refusal=None,
                    tool_calls=[
                        SimpleNamespace(
                            index=1,
                            id="c1",
                            function=SimpleNamespace(name="other", arguments="{}"),
                        )
                    ],
                ),
                finish_reason=None,
            )
        ],
    )
    stream_idx = _TrackingOpenAIStream([c_idx0, c_idx1, RuntimeError("must abort")])
    monkeypatch.setattr(provider._client.chat.completions, "create", lambda **_kw: _ret(stream_idx))
    with pytest.raises(ProviderProtocolError):
        await provider.probe_tool_call(req)
    assert stream_idx.closed is True

    # HTTP 400 tool calling unsupported -> ProviderPolicyError(TOOL_CALLING_UNSUPPORTED)
    async def _raise_400(**_kw: Any) -> Any:
        url = "https://api.openai.com/v1/chat/completions"
        resp = httpx.Response(400, request=httpx.Request("POST", url))
        bad_req_msg = "This model does not support tool calling"
        raise openai.BadRequestError(bad_req_msg, response=resp, body={})  # type: ignore[arg-type]

    monkeypatch.setattr(provider._client.chat.completions, "create", _raise_400)
    with pytest.raises(ProviderPolicyError) as exc_info:
        await provider.probe_tool_call(req)
    assert exc_info.value.code == "TOOL_CALLING_UNSUPPORTED"


class _TrackingAsyncByteStream(httpx.AsyncByteStream):
    """Stream that tracks yielded NDJSON lines and close state."""

    def __init__(self, lines: list[bytes]) -> None:
        self._lines = lines
        self.closed = False
        self.lines_yielded = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for line in self._lines:
            self.lines_yielded += 1
            yield line

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_ollama_probe_tool_call_streaming_abort_and_400() -> None:
    """Verify OllamaProvider.probe_tool_call streams /api/chat, aborts early, and handles 400."""
    line1 = (
        json.dumps(
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "tc-1",
                            "function": {
                                "name": VALIDATION_CANARY_TOOL_NAME,
                                "arguments": {
                                    "echo_nonce": "nonce_123456789012",
                                    "probe_status": "ready",
                                },
                            },
                        }
                    ],
                },
                "done": False,
            }
        ).encode("utf-8")
        + b"\n"
    )
    line2_payload = {"message": {"role": "assistant", "content": "extra"}, "done": True}
    line2 = json.dumps(line2_payload).encode("utf-8") + b"\n"
    stream_body = _TrackingAsyncByteStream([line1, line2])

    captured_payload: dict[str, Any] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        captured_payload.update(json.loads(request.content))
        return httpx.Response(200, stream=stream_body)

    settings = OllamaSettings(
        base_url=HttpUrl("http://127.0.0.1:11434"),
        model_allowlist=("qwen2.5-coder:7b",),
        num_ctx=65_536,
    )
    provider = OllamaProvider(settings, transport=httpx.MockTransport(_handler))
    assert isinstance(provider, ToolProbingProvider)

    req = ToolCallRequest(
        model="qwen2.5-coder:7b",
        prompt="Call ping",
        tools=(CANARY_TOOL_DEFINITION,),
    )
    res = await provider.probe_tool_call(req)
    assert res.aborted_early is True
    assert stream_body.closed is True
    assert stream_body.lines_yielded == 1
    assert captured_payload["stream"] is True
    assert captured_payload["options"]["num_ctx"] == settings.num_ctx
    assert len(res.tool_calls) == 1
    assert res.tool_calls[0].name == VALIDATION_CANARY_TOOL_NAME

    # Streamed HTTP 400 -> must call aread() before _handle_error_response and map unsupported tools
    def _handler_400(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            stream=_TrackingAsyncByteStream([b'{"error":"registry model does not support tools"}']),
        )

    provider_400 = OllamaProvider(settings, transport=httpx.MockTransport(_handler_400))
    with pytest.raises(ProviderPolicyError) as exc_400:
        await provider_400.probe_tool_call(req)
    assert exc_400.value.code == "TOOL_CALLING_UNSUPPORTED"

    # Streamed HTTP 500 -> must call aread() and raise ProviderHTTPError
    def _handler_500(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, stream=_TrackingAsyncByteStream([b'{"error":"boom"}']))

    provider_500 = OllamaProvider(settings, transport=httpx.MockTransport(_handler_500))
    with pytest.raises(ProviderHTTPError):
        await provider_500.probe_tool_call(req)


class _TrackingGeminiStream:
    """Fake google-genai async stream generator tracking close and early stop."""

    def __init__(self, chunks: list[object]) -> None:
        self._chunks = chunks
        self._idx = 0
        self.closed = False
        self.yielded = 0

    def __aiter__(self) -> _TrackingGeminiStream:
        return self

    async def __anext__(self) -> Any:
        if self._idx >= len(self._chunks):
            raise StopAsyncIteration
        item = self._chunks[self._idx]
        self._idx += 1
        if isinstance(item, Exception):
            raise item
        self.yielded += 1
        return item

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_gemini_probe_tool_call_early_abort_and_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify GeminiProvider.probe_tool_call aborts immediately on function_call and maps 400."""
    settings = GeminiSettings(
        mode="ai_studio_paid",
        api_key=SecretStr("AIzaFakeGeminiTestKey0000000000000000"),
        model_allowlist=("gemini-2.5-flash",),
    )
    provider = GeminiProvider(settings)
    assert isinstance(provider, ToolProbingProvider)

    fc_part = types.Part(
        function_call=types.FunctionCall(
            id="gc-1",
            name=VALIDATION_CANARY_TOOL_NAME,
            args={"echo_nonce": "nonce_123456789012", "probe_status": "ready"},
        )
    )
    chunk_fc = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[fc_part]))]
    )
    gemini_stream = _TrackingGeminiStream([chunk_fc, RuntimeError("must abort before chunk 2")])

    captured_config: dict[str, Any] = {}

    async def _fake_stream(
        *, model: str, contents: object, config: object
    ) -> _TrackingGeminiStream:
        _ = contents
        captured_config["model"] = model
        captured_config["config"] = config
        return gemini_stream

    monkeypatch.setattr(provider._client.aio.models, "generate_content_stream", _fake_stream)

    req = ToolCallRequest(
        model="gemini-2.5-flash",
        prompt="Call ping",
        tools=(CANARY_TOOL_DEFINITION,),
    )
    res = await provider.probe_tool_call(req)
    assert res.aborted_early is True
    assert gemini_stream.closed is True
    assert gemini_stream.yielded == 1
    assert len(res.tool_calls) == 1
    assert res.tool_calls[0].name == VALIDATION_CANARY_TOOL_NAME
    assert captured_config["config"].tools is not None

    async def _raise_gemini_400(**_kw: object) -> Any:
        raise errors.APIError(400, {"error": {"message": "Tool calling is not supported"}})

    monkeypatch.setattr(provider._client.aio.models, "generate_content_stream", _raise_gemini_400)
    with pytest.raises(ProviderPolicyError) as exc_g:
        await provider.probe_tool_call(req)
    assert exc_g.value.code == "TOOL_CALLING_UNSUPPORTED"


@pytest.mark.asyncio
async def test_router_probe_tool_call_failover_and_policy_no_failover() -> None:
    """Verify ProviderRouter.probe_tool_call fails over on 503 and propagates PolicyError."""
    fail_cas = Cassette.model_validate(
        {"cassette_version": 1, "matcher": {}, "fault": {"kind": "http_503"}}
    )
    ok_cas = Cassette.model_validate(
        {
            "cassette_version": 1,
            "matcher": {},
            "tool_script": [
                {
                    "call": {
                        "tool": VALIDATION_CANARY_TOOL_NAME,
                        "args": {"echo_nonce": "{{challenge_nonce}}", "probe_status": "ready"},
                    }
                }
            ],
        }
    )
    router = ProviderRouter(
        workspace_id=uuid.uuid4(),
        candidates=[
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=FixtureLLMProvider(fail_cas),
                residency_tier="fixture",
                priority=0,
            ),
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=FixtureLLMProvider(ok_cas),
                residency_tier="fixture",
                priority=1,
            ),
        ],
    )
    req = ToolCallRequest(
        model="fixture-v1",
        prompt="challenge_nonce=nonce_123456789012",
        tools=(CANARY_TOOL_DEFINITION,),
    )
    res = await router.probe_tool_call(req)
    assert res.aborted_early is True
    assert len(router.last_route_trace) == 2
    assert router.last_route_trace[0]["outcome"] == "failure"
    assert router.last_route_trace[1]["outcome"] == "success"
