# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: D103, SLF001
"""Targeted coverage tests for OllamaProvider error handling, settings, streaming, and probing."""

from __future__ import annotations

import ipaddress
import json
import time

import httpx
import pytest
from pydantic import BaseModel, HttpUrl, SecretStr, ValidationError

from agent.providers.base import (
    MAX_PROBE_TOOL_CALLS,
    ChatMessage,
    ChatTurnRequest,
    EmbedBatchRequest,
    ModelContextProfile,
    StructuredRequest,
    ToolCallRequest,
    ToolDefinition,
)
from agent.providers.errors import (
    ProviderHTTPError,
    ProviderPolicyError,
    ProviderProtocolError,
    ProviderSchemaError,
    ProviderTimeout,
    ProviderUnavailable,
)
from agent.providers.ollama import (
    _MAX_LINE_BYTES,
    _MAX_STREAM_BYTES,
    _MAX_TOOL_ARGS_BYTES,
    OllamaProvider,
    OllamaSettings,
    _message_to_wire,
    _parse_probe_tool_calls,
)


class _SimpleOut(BaseModel):
    ok: bool


_TOOL = ToolDefinition(
    name="repo_read_file",
    description="read file",
    parameters={"type": "object", "properties": {"path": {"type": "string"}}},
)


def _settings(
    *,
    api_key: str | None = None,
    num_ctx: int | None = None,
) -> OllamaSettings:
    return OllamaSettings(
        base_url=HttpUrl("http://127.0.0.1:11434"),
        allowed_ollama_cidrs=(ipaddress.ip_network("127.0.0.0/8"),),
        model_allowlist=("qwen2.5-coder:7b", "gemma4:31b", "nomic-embed-text:latest"),
        api_key=SecretStr(api_key) if api_key is not None else None,
        num_ctx=num_ctx,
    )


def test_ollama_settings_cidr_and_url_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    allow = ("gemma4:31b",)
    s_v4 = OllamaSettings(base_url=HttpUrl("http://10.0.0.5:11434"), model_allowlist=allow)
    assert str(s_v4.allowed_ollama_cidrs[0]) == "10.0.0.5/32"

    s_v6 = OllamaSettings(base_url=HttpUrl("http://[fd00::1]:11434"), model_allowlist=allow)
    assert str(s_v6.allowed_ollama_cidrs[0]) == "fd00::1/128"

    s_host = OllamaSettings(base_url=HttpUrl("http://ollama.internal:11434"), model_allowlist=allow)
    assert s_host.allowed_ollama_cidrs == ()

    monkeypatch.setenv("KANBAN_OLLAMA_NUM_CTX", " 32768 ")
    assert (
        OllamaSettings(base_url=HttpUrl("http://127.0.0.1:11434"), model_allowlist=allow).num_ctx
        == 32_768
    )
    monkeypatch.setenv("KANBAN_OLLAMA_NUM_CTX", "true")
    with pytest.raises(ValidationError, match="Invalid integer value"):
        OllamaSettings(base_url=HttpUrl("http://127.0.0.1:11434"), model_allowlist=allow)
    monkeypatch.setenv("KANBAN_OLLAMA_NUM_CTX", "not-an-int")
    with pytest.raises(ValidationError, match="Invalid integer value"):
        OllamaSettings(base_url=HttpUrl("http://127.0.0.1:11434"), model_allowlist=allow)
    monkeypatch.delenv("KANBAN_OLLAMA_NUM_CTX", raising=False)

    with pytest.raises(ValidationError, match="scheme"):
        OllamaSettings(base_url=HttpUrl("ftp://127.0.0.1:11434"), model_allowlist=allow)
    with pytest.raises(ValidationError, match="userinfo"):
        OllamaSettings(base_url=HttpUrl("http://user:pass@127.0.0.1:11434"), model_allowlist=allow)
    with pytest.raises(ValidationError, match="query"):
        OllamaSettings(base_url=HttpUrl("http://127.0.0.1:11434/?a=1"), model_allowlist=allow)
    with pytest.raises(ValidationError, match="fragment"):
        OllamaSettings(base_url=HttpUrl("http://127.0.0.1:11434/#frag"), model_allowlist=allow)


def test_parse_probe_tool_calls_and_wire_serialization() -> None:
    assert _parse_probe_tool_calls(None) == ()
    with pytest.raises(ProviderProtocolError, match="not a list"):
        _parse_probe_tool_calls("bad")
    with pytest.raises(ProviderProtocolError, match="max"):
        _parse_probe_tool_calls([{}] * (MAX_PROBE_TOOL_CALLS + 1))
    with pytest.raises(ProviderProtocolError, match="missing function"):
        _parse_probe_tool_calls([{"function": "bad"}])
    with pytest.raises(ProviderProtocolError, match="missing tool name"):
        _parse_probe_tool_calls([{"function": {"name": ""}}])
    with pytest.raises(ProviderProtocolError, match="too large"):
        _parse_probe_tool_calls(
            [{"function": {"name": "t", "arguments": "x" * (_MAX_TOOL_ARGS_BYTES + 1)}}]
        )
    with pytest.raises(ProviderProtocolError, match="malformed JSON"):
        _parse_probe_tool_calls([{"function": {"name": "t", "arguments": "{bad"}}])
    with pytest.raises(ProviderProtocolError, match="not an object"):
        _parse_probe_tool_calls([{"function": {"name": "t", "arguments": [1, 2]}}])

    ok_calls = _parse_probe_tool_calls(
        [{"id": "tc1", "function": {"name": "t", "arguments": '{"k": 1}'}}]
    )
    assert ok_calls[0].arguments == {"k": 1}

    wire_tool = _message_to_wire(
        ChatMessage(role="tool", content="done", tool_name="repo_grep", tool_call_id="c1")
    )
    assert wire_tool["tool_name"] == "repo_grep"
    assert wire_tool["tool_call_id"] == "c1"


@pytest.mark.asyncio
async def test_resolve_num_ctx_oom_scrub_and_error_responses() -> None:
    prov = OllamaProvider(
        _settings(api_key="top-secret-token", num_ctx=65_536),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    )

    with pytest.raises(ProviderPolicyError, match=r"INVALID_NUM_CTX|must be greater than"):
        prov._resolve_num_ctx(1024, 2048)

    with pytest.raises(ProviderPolicyError, match="embedding model"):
        await prov._resolve_turn_num_ctx(
            "nomic-embed-text:latest", None, 1024, task_kind="agent_gate"
        )

    with pytest.raises(ProviderPolicyError, match="must be greater than"):
        await prov._resolve_turn_num_ctx("gemma4:31b", 2048, 2048, task_kind="agent_gate")

    _, oom_map = prov._cache_stores()
    oom_map[(prov._base_cache_key(), "gemma4:31b")] = 32_768
    eff_req, _ = await prov._resolve_turn_num_ctx(
        "gemma4:31b", 65_536, 2048, task_kind="agent_gate"
    )
    assert eff_req == 32_768
    eff_set, _ = await prov._resolve_turn_num_ctx("gemma4:31b", None, 2048, task_kind="agent_gate")
    assert eff_set == 32_768
    oom_map.clear()

    prov_auto = OllamaProvider(
        _settings(api_key="top-secret-token"),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    )

    async def _ineligible_profile(*_a: object, **_kw: object) -> ModelContextProfile:
        return ModelContextProfile(
            provider_kind="ollama",
            backend_flavor="ollama",
            model="gemma4:31b",
            native_max_ctx_tokens=8192,
            slot_ctx_tokens=None,
            effective_ctx_tokens=4096,
            effective_max_output_tokens=2048,
            send_explicit_num_ctx=True,
            supports_tools=False,
            is_embedding=False,
            cpu_spill_detected=False,
            source="test",
            eligible_for_task=False,
            ineligible_reason="no tools",
        )

    prov_auto.resolve_context_profile = _ineligible_profile  # type: ignore[method-assign]
    with pytest.raises(ProviderPolicyError, match="no tools"):
        await prov_auto._resolve_turn_num_ctx("gemma4:31b", None, 1024, task_kind="agent_gate")

    async def _small_profile(*_a: object, **_kw: object) -> ModelContextProfile:
        return ModelContextProfile(
            provider_kind="ollama",
            backend_flavor="ollama",
            model="gemma4:31b",
            native_max_ctx_tokens=4096,
            slot_ctx_tokens=None,
            effective_ctx_tokens=4096,
            effective_max_output_tokens=2048,
            send_explicit_num_ctx=True,
            supports_tools=True,
            is_embedding=False,
            cpu_spill_detected=False,
            source="test",
            eligible_for_task=True,
        )

    prov_auto.resolve_context_profile = _small_profile  # type: ignore[method-assign]
    with pytest.raises(ProviderPolicyError, match="must be greater than"):
        await prov_auto._resolve_turn_num_ctx("gemma4:31b", None, 8192, task_kind="agent_gate")

    floor_resp = httpx.Response(500, text="CUDA out of memory")
    assert (
        prov._try_oom_stepdown(
            floor_resp,
            {"options": {"num_ctx": 8192}},
            current_ctx=8192,
            min_output_tokens=8192,
            model="gemma4:31b",
        )
        is None
    )

    with pytest.raises(ProviderProtocolError, match="Unexpected redirect"):
        prov._handle_error_response(httpx.Response(302))
    with pytest.raises(ProviderHTTPError) as exc_429:
        prov._handle_error_response(
            httpx.Response(429, headers={"retry-after": "bad"}, text="secret=top-secret-token")
        )
    assert exc_429.value.retry_after_s is None
    assert "[REDACTED]" in str(exc_429.value)
    assert "top-secret-token" not in str(exc_429.value)


@pytest.mark.asyncio
async def test_chat_turn_error_branches() -> None:
    req = ChatTurnRequest(
        model="gemma4:31b",
        messages=(ChatMessage(role="user", content="hi"),),
        response_model=_SimpleOut,
        num_ctx=32_768,
        max_output_tokens=2048,
    )

    with pytest.raises(ProviderProtocolError, match="malformed JSON"):
        await OllamaProvider(
            _settings(), transport=httpx.MockTransport(lambda _r: httpx.Response(200, text="bad"))
        ).chat_turn(req)

    with pytest.raises(ProviderProtocolError, match="not a JSON object"):
        await OllamaProvider(
            _settings(), transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=[1]))
        ).chat_turn(req)

    with pytest.raises(ProviderProtocolError, match="message is not an object"):
        await OllamaProvider(
            _settings(),
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"message": "oops"})),
        ).chat_turn(req)

    def _raise_timeout(_r: httpx.Request) -> httpx.Response:
        err = "slow"
        raise httpx.ReadTimeout(err)

    def _raise_conn(_r: httpx.Request) -> httpx.Response:
        err = "down"
        raise httpx.ConnectError(err)

    def _raise_req(_r: httpx.Request) -> httpx.Response:
        err = "wire"
        raise httpx.RequestError(err)

    with pytest.raises(ProviderTimeout):
        await OllamaProvider(_settings(), transport=httpx.MockTransport(_raise_timeout)).chat_turn(
            req
        )
    with pytest.raises(ProviderUnavailable):
        await OllamaProvider(_settings(), transport=httpx.MockTransport(_raise_conn)).chat_turn(req)
    with pytest.raises(ProviderProtocolError):
        await OllamaProvider(_settings(), transport=httpx.MockTransport(_raise_req)).chat_turn(req)


@pytest.mark.asyncio
async def test_generate_structured_and_embed_error_branches() -> None:
    oom_calls = 0

    def _oom_then_length(_r: httpx.Request) -> httpx.Response:
        nonlocal oom_calls
        oom_calls += 1
        if oom_calls == 1:
            return httpx.Response(500, text="CUDA error: out of memory")
        return httpx.Response(
            200,
            json={
                "message": {"content": '{"ok": ', "thinking": "abc"},
                "done": True,
                "done_reason": "length",
            },
        )

    sreq = StructuredRequest(
        model="gemma4:31b",
        prompt="give json",
        response_model=_SimpleOut,
        num_ctx=32_768,
        max_output_tokens=2048,
    )
    with pytest.raises(ProviderSchemaError, match="done_reason=length"):
        await OllamaProvider(
            _settings(), transport=httpx.MockTransport(_oom_then_length)
        ).generate_structured(sreq)
    assert oom_calls == 2

    def _conn(_r: httpx.Request) -> httpx.Response:
        err = "down"
        raise httpx.ConnectError(err)

    def _req_err(_r: httpx.Request) -> httpx.Response:
        err = "broken"
        raise httpx.RequestError(err)

    with pytest.raises(ProviderUnavailable):
        await OllamaProvider(_settings(), transport=httpx.MockTransport(_conn)).generate_structured(
            sreq
        )

    with pytest.raises(ProviderProtocolError):
        await OllamaProvider(
            _settings(), transport=httpx.MockTransport(_req_err)
        ).generate_structured(sreq)

    with pytest.raises(ProviderProtocolError):
        await OllamaProvider(_settings(), transport=httpx.MockTransport(_req_err)).embed_batch(
            EmbedBatchRequest(model="nomic-embed-text:latest", inputs=("hi",))
        )


@pytest.mark.asyncio
async def test_probe_tool_call_and_stream_edge_cases() -> None:
    prov_embed = OllamaProvider(
        _settings(),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    )
    with pytest.raises(ProviderPolicyError, match="embedding model"):
        await prov_embed.probe_tool_call(
            ToolCallRequest(
                model="nomic-embed-text:latest",
                prompt="hi",
                tools=(_TOOL,),
            )
        )

    # think unsupported -> deletes think & retries -> NDJSON stream with blank lines & tool_calls
    calls = 0

    def _think_then_stream(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = json.loads(req.content)
        if calls == 1:
            assert "think" in body
            return httpx.Response(400, text="model does not support think parameter")
        assert "think" not in body
        ndjson = "\n".join(
            [
                "",
                json.dumps({"message": {"content": "working..."}, "done": False}),
                json.dumps(
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "p1",
                                    "function": {
                                        "name": "repo_read_file",
                                        "arguments": {"path": "a.py"},
                                    },
                                }
                            ],
                        },
                        "done": False,
                        "done_reason": "tool_calls",
                        "prompt_eval_count": 11,
                        "eval_count": 7,
                    }
                ),
            ]
        )
        return httpx.Response(200, content=ndjson.encode("utf-8"))

    res = await OllamaProvider(
        _settings(), transport=httpx.MockTransport(_think_then_stream)
    ).probe_tool_call(
        ToolCallRequest(
            model="gemma4:31b",
            system_prompt="sys",
            prompt="read a.py",
            tools=(_TOOL,),
            think=True,
            num_ctx=16_384,
            max_output_tokens=256,
        )
    )
    assert calls == 2
    assert res.aborted_early is True
    assert res.prompt_tokens == 11
    assert res.completion_tokens == 7
    assert res.raw_content == "working..."
    assert res.done_reason == "tool_calls"

    with pytest.raises(
        ProviderPolicyError, match=r"TOOL_CALLING_UNSUPPORTED|does not support tool"
    ):
        await OllamaProvider(
            _settings(),
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(400, text="does not support tools")
            ),
        ).probe_tool_call(
            ToolCallRequest(model="gemma4:31b", prompt="p", tools=(_TOOL,), num_ctx=16_384)
        )

    req_probe = ToolCallRequest(model="gemma4:31b", prompt="p", tools=(_TOOL,), num_ctx=16_384)
    for raw_bytes, expected_err in (
        (b"a" * (_MAX_LINE_BYTES + 1) + b"\n", ProviderProtocolError),
        (
            b"\n".join(
                [b"a" * (_MAX_LINE_BYTES - 10)]
                * ((_MAX_STREAM_BYTES // (_MAX_LINE_BYTES - 10)) + 2)
            ),
            ProviderProtocolError,
        ),
        (b"{not-json}\n", ProviderProtocolError),
        (b"[1, 2]\n", ProviderProtocolError),
        (b'{"message": "not-dict"}\n', ProviderProtocolError),
    ):
        with pytest.raises(expected_err):
            await OllamaProvider(
                _settings(),
                transport=httpx.MockTransport(
                    lambda _r, data=raw_bytes: httpx.Response(200, content=data)
                ),
            ).probe_tool_call(req_probe)

    def _slow_first_chunk(_r: httpx.Request) -> httpx.Response:
        time.sleep(0.005)
        return httpx.Response(200, content=b'{"message": {"content": "hi"}, "done": true}\n')

    with pytest.raises(ProviderTimeout, match="TTFT SLA"):
        await OllamaProvider(
            _settings(),
            transport=httpx.MockTransport(_slow_first_chunk),
        ).probe_tool_call(
            ToolCallRequest(
                model="gemma4:31b",
                prompt="p",
                tools=(_TOOL,),
                num_ctx=16_384,
                ttft_deadline_ms=1,
            )
        )

    def _err_timeout(_r: httpx.Request) -> httpx.Response:
        err = "deadline"
        raise TimeoutError(err)

    def _err_read_timeout(_r: httpx.Request) -> httpx.Response:
        err = "rt"
        raise httpx.ReadTimeout(err)

    def _err_conn(_r: httpx.Request) -> httpx.Response:
        err = "down"
        raise httpx.ConnectError(err)

    def _err_req(_r: httpx.Request) -> httpx.Response:
        err = "io"
        raise httpx.RequestError(err)

    for fn, expected_cls in (
        (_err_timeout, ProviderTimeout),
        (_err_read_timeout, ProviderTimeout),
        (_err_conn, ProviderUnavailable),
        (_err_req, ProviderProtocolError),
    ):
        with pytest.raises(expected_cls):
            await OllamaProvider(_settings(), transport=httpx.MockTransport(fn)).probe_tool_call(
                req_probe
            )
