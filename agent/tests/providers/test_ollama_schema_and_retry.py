# Copyright 2026 Kanban Platform Contributors
# ruff: noqa: ASYNC109, D103, SLF001
"""Tests for Ollama schema flattening, XML-500 classification, and bounded retry (KAN-549)."""

from __future__ import annotations

import asyncio
import ipaddress
import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, HttpUrl, SecretStr

from agent.harnesses.in_app_sdk import StrictVerdictSchema
from agent.providers.base import (
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ToolCallRequest,
    ToolDefinition,
)
from agent.providers.errors import (
    ProviderHTTPError,
    ProviderPolicyError,
    ProviderProtocolError,
    ProviderTimeout,
)
from agent.providers.ollama import (
    _MAX_ERROR_BODY_CHARS,
    OllamaProvider,
    OllamaSettings,
    _message_to_wire,
    _safe_body,
)
from agent.providers.schema_utils import clean_gemini_schema, clean_ollama_schema
from agent.tools.repo_path_guard import RepoToolPolicyError
from agent.tools.schemas import (
    MCP_READ_TOOL_DEFINITIONS,
    REPO_TOOL_DEFINITIONS,
    validate_tool_args,
)

_BANNED = ("$defs", "definitions", "title", "default", "anyOf", "$schema")


def _walk_keys(node: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            keys.add(k)
            if k != "properties":
                keys |= _walk_keys(v)
            else:
                for pv in v.values():
                    keys |= _walk_keys(pv)
    elif isinstance(node, list):
        for i in node:
            keys |= _walk_keys(i)
    return keys


class _Inner(BaseModel):
    x: int = 1


class _Outer(BaseModel):
    inner: _Inner
    opt: _Inner | None = None
    union: int | str | None = None
    multi: int | str = 1


def test_clean_ollama_schema_strict_verdict() -> None:
    out = clean_ollama_schema(StrictVerdictSchema)
    assert not set(_BANNED) & _walk_keys(out)
    assert "grade" in out["properties"]


def test_clean_gemini_schema_strict_verdict() -> None:
    out = clean_gemini_schema(StrictVerdictSchema)
    assert not (set(_BANNED) | {"additionalProperties"}) & _walk_keys(out)


def test_clean_ollama_schema_union_and_dict_input() -> None:
    out = clean_ollama_schema(_Outer.model_json_schema())
    assert out["properties"]["opt"]["type"] == "object"
    assert out["properties"]["union"]["anyOf"] == [{"type": "integer"}, {"type": "string"}]
    assert "anyOf" in out["properties"]["multi"]


def test_clean_schema_rejects_bad_type() -> None:
    with pytest.raises(TypeError):
        clean_ollama_schema(1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        clean_gemini_schema(1)  # type: ignore[arg-type]


def test_tool_definitions_are_flat() -> None:
    for t in (*REPO_TOOL_DEFINITIONS, *MCP_READ_TOOL_DEFINITIONS):
        assert not {"$defs", "title", "default", "anyOf"} & _walk_keys(t.parameters)
    assert all("repo-relative" in t.description for t in REPO_TOOL_DEFINITIONS)


def test_message_to_wire_has_function_type() -> None:
    m = ChatMessage(
        role="assistant",
        content="",
        tool_calls=(ChatToolCall(id="1", name="repo_tree", arguments={}),),
    )
    assert _message_to_wire(m)["tool_calls"][0]["type"] == "function"


def _provider(responses: list[Any], calls: list[int]) -> OllamaProvider:
    prov = object.__new__(OllamaProvider)
    queue = list(responses)

    async def fake_post(*_a: Any, **_k: Any) -> httpx.Response:  # noqa: ANN401
        calls.append(1)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, httpx.Response)
        return item

    prov._post_bounded = fake_post  # type: ignore[method-assign]
    return prov


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _s(_d: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _s)


def _resp(status: int, body: str = "x") -> httpx.Response:
    return httpx.Response(status, content=body.encode())


async def _go(prov: OllamaProvider, timeout: float | None = None) -> httpx.Response:
    return await prov._post_with_availability_retry("u", {}, {}, {}, timeout)


def test_wire_json_serializable() -> None:
    json.dumps(_message_to_wire(ChatMessage(role="user", content="hi")))


async def test_xml_500_is_malformed_and_not_retried() -> None:
    calls: list[int] = []
    prov = _provider([_resp(500, "XML syntax error on line 12: unexpected EOF")], calls)
    resp = await _go(prov)
    with pytest.raises(ProviderProtocolError) as ei:
        prov._handle_error_response(resp)
    assert ei.value.code == "MALFORMED_PROVIDER_OUTPUT"
    assert len(calls) == 1


@pytest.mark.parametrize("status", [502, 503, 504])
async def test_5xx_retry_then_success(status: int) -> None:
    calls: list[int] = []
    prov = _provider([_resp(status), _resp(200)], calls)
    assert (await _go(prov, 10.0)).status_code == 200
    assert len(calls) == 2


@pytest.mark.parametrize("status", [502, 503, 504])
async def test_5xx_exhaust_after_three(status: int) -> None:
    calls: list[int] = []
    prov = _provider([_resp(status)] * 3, calls)
    with pytest.raises(ProviderHTTPError) as ei:
        await _go(prov)
    assert ei.value.status == status
    assert len(calls) == 3


async def test_connect_error_and_remote_protocol_retry() -> None:
    calls: list[int] = []
    prov = _provider([httpx.ConnectError("x"), httpx.RemoteProtocolError("y"), _resp(200)], calls)
    assert (await _go(prov)).status_code == 200
    assert len(calls) == 3
    calls2: list[int] = []
    prov2 = _provider([httpx.ConnectError("x")] * 3, calls2)
    with pytest.raises(httpx.ConnectError):
        await _go(prov2)
    assert len(calls2) == 3


async def test_retry_stops_when_deadline_exhausted() -> None:
    calls: list[int] = []
    prov = _provider([_resp(503)] * 3, calls)
    with pytest.raises(ProviderHTTPError):
        await _go(prov, 0.0)
    assert len(calls) == 1


@pytest.mark.parametrize("status", [400, 404, 500])
async def test_non_retryable_status_returns_once(status: int) -> None:
    calls: list[int] = []
    prov = _provider([_resp(status, "boom")], calls)
    resp = await _go(prov)
    assert resp.status_code == status
    assert len(calls) == 1
    with pytest.raises(ProviderHTTPError):
        prov._handle_error_response(resp)


async def test_timeout_not_retried() -> None:
    calls: list[int] = []
    prov = _provider([ProviderTimeout("t")], calls)
    with pytest.raises(ProviderTimeout):
        await _go(prov)
    assert len(calls) == 1


async def test_non_retryable_provider_http_error_reraised() -> None:
    calls: list[int] = []
    prov = _provider([ProviderHTTPError("m", status=429)], calls)
    with pytest.raises(ProviderHTTPError):
        await _go(prov)
    assert len(calls) == 1


def test_validate_tool_args_paths() -> None:
    assert validate_tool_args("repo_tree", {})["path"] == ""
    with pytest.raises(RepoToolPolicyError):
        validate_tool_args("nope", {})
    with pytest.raises(RepoToolPolicyError):
        validate_tool_args("repo_tree", {"bad": 1})
    with pytest.raises(RepoToolPolicyError):
        validate_tool_args("repo_tree", [])  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "error_body",
    [
        '{"error":"expected \'{\' in tool call"}',
        '{"error":"expected \'{\'"}',
        '{"error":"failed to parse tool call"}',
        '{"error":"malformed tool arguments"}',
    ],
)
async def test_tool_call_500_classified_as_malformed_not_availability(error_body: str) -> None:
    """KAN-845: Ollama tool-call parser 500s classify as MALFORMED_PROVIDER_OUTPUT."""
    calls: list[int] = []
    prov = _provider([_resp(500, error_body)], calls)
    resp = await _go(prov)
    with pytest.raises(ProviderProtocolError) as ei:
        prov._handle_error_response(resp)
    assert ei.value.code == "MALFORMED_PROVIDER_OUTPUT"
    assert len(calls) == 1


@pytest.mark.parametrize(
    "error_body",
    [
        '{"error":"CUDA out of memory"}',
        '{"error":"llama runner process crashed: exit status 2"}',
    ],
)
async def test_non_parser_500_stays_provider_http_error(error_body: str) -> None:
    """KAN-845: Genuine OOM/crash 500s remain ProviderHTTPError(status=500)."""
    calls: list[int] = []
    prov = _provider([_resp(500, error_body)], calls)
    resp = await _go(prov)
    with pytest.raises(ProviderHTTPError) as ei:
        prov._handle_error_response(resp)
    assert ei.value.status == 500
    assert len(calls) == 1


async def test_pre_truncation_scrubbing_prevents_secret_straddling_512() -> None:
    """KAN-845: Secrets straddling char 512 are scrubbed before 512-char truncation."""
    dyn_kb = "kb_agt_eph_" + "x" * 32
    dyn_api_key = "ol_secret_" + "y" * 32
    padding = "A" * 500 + " "
    body_kb = f"{padding}{dyn_kb} trailing"
    body_api = f"{padding}{dyn_api_key} trailing"

    assert len(padding) < _MAX_ERROR_BODY_CHARS < len(padding) + len(dyn_kb)

    scrubbed_safe = _safe_body(_resp(500, body_kb))
    assert len(scrubbed_safe) <= _MAX_ERROR_BODY_CHARS
    assert "kb_agt_eph_" not in scrubbed_safe
    assert dyn_kb not in scrubbed_safe

    settings = OllamaSettings(
        base_url=HttpUrl("http://127.0.0.1:11434"),
        allowed_ollama_cidrs=(ipaddress.ip_network("127.0.0.0/8"),),
        model_allowlist=("qwen3:30b",),
        api_key=SecretStr(dyn_api_key),
    )
    prov = OllamaProvider(
        settings,
        transport=httpx.MockTransport(lambda _r: httpx.Response(400, text=f"tool {body_api}")),
    )
    scrubbed_member = prov._scrub_body(_resp(500, body_api))
    assert len(scrubbed_member) <= _MAX_ERROR_BODY_CHARS
    assert "ol_secret_" not in scrubbed_member
    assert dyn_api_key not in scrubbed_member

    scrubbed_member_kb = prov._scrub_body(_resp(500, body_kb))
    assert "kb_agt_eph_" not in scrubbed_member_kb
    assert dyn_kb not in scrubbed_member_kb

    # probe_tool_call 400 path routes through _scrub_body (no straddling leak)
    tool = ToolDefinition(
        name="repo_tree",
        description="tree",
        parameters={"type": "object", "properties": {}},
    )
    with pytest.raises(ProviderPolicyError) as ei:
        await prov.probe_tool_call(
            ToolCallRequest(model="qwen3:30b", prompt="hi", tools=(tool,), num_ctx=8192)
        )
    assert "ol_secret_" not in str(ei.value)
    assert dyn_api_key not in str(ei.value)


def _make_gate_ollama_provider(
    responses: list[httpx.Response],
) -> tuple[OllamaProvider, list[httpx.Request]]:
    requests_seen: list[httpx.Request] = []
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        return queue.pop(0)

    settings = OllamaSettings(
        base_url=HttpUrl("http://127.0.0.1:11434"),
        allowed_ollama_cidrs=(ipaddress.ip_network("127.0.0.0/8"),),
        model_allowlist=("qwen3:30b",),
        num_ctx=32_768,
    )
    return OllamaProvider(settings, transport=httpx.MockTransport(handler)), requests_seen


async def test_chat_turn_read_only_gate_single_retry_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KAN-845: Read-only gate turn retries once on 500 malformed tool-call JSON and succeeds."""
    sleep_delays: list[float] = []

    async def spy_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    monkeypatch.setattr(asyncio, "sleep", spy_sleep)

    tool = ToolDefinition(
        name="repo_tree",
        description="tree",
        parameters={"type": "object", "properties": {}},
    )
    ok_payload = {
        "model": "qwen3:30b",
        "message": {"role": "assistant", "content": "done"},
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 12,
        "eval_count": 4,
    }
    prov, seen = _make_gate_ollama_provider(
        [
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
            httpx.Response(200, json=ok_payload),
        ]
    )
    resp = await prov.chat_turn(
        ChatTurnRequest(
            model="qwen3:30b",
            messages=(ChatMessage(role="user", content="check"),),
            tools=(tool,),
            num_ctx=32_768,
            ttft_deadline_ms=10_000,
        )
    )
    assert len(seen) == 2
    assert resp.malformed_retries == 1
    assert resp.message.content == "done"
    assert len(sleep_delays) == 1
    assert 0.18 <= sleep_delays[0] <= 0.38


async def test_chat_turn_read_only_gate_persistent_500_caps_at_one_retry() -> None:
    """KAN-845: Persistent 500 malformed tool-call JSON executes at most 2 POSTs then raises."""
    tool = ToolDefinition(
        name="repo_tree",
        description="tree",
        parameters={"type": "object", "properties": {}},
    )
    prov, seen = _make_gate_ollama_provider(
        [
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
            httpx.Response(200, json={"message": {"role": "assistant", "content": "unreachable"}}),
        ]
    )
    with pytest.raises(ProviderProtocolError) as ei:
        await prov.chat_turn(
            ChatTurnRequest(
                model="qwen3:30b",
                messages=(ChatMessage(role="user", content="check"),),
                tools=(tool,),
                num_ctx=32_768,
                ttft_deadline_ms=10_000,
            )
        )
    assert ei.value.code == "MALFORMED_PROVIDER_OUTPUT"
    assert len(seen) == 2


async def test_chat_turn_non_gate_or_opted_out_does_not_retry_500() -> None:
    """KAN-845: Non-gate or read_only_gate=False turns do not retry malformed 500."""
    tool = ToolDefinition(
        name="repo_tree",
        description="tree",
        parameters={"type": "object", "properties": {}},
    )
    # 1. Explicit read_only_gate=False with tools
    prov1, seen1 = _make_gate_ollama_provider(
        [
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
            httpx.Response(200, json={"message": {"role": "assistant", "content": "unreachable"}}),
        ]
    )
    with pytest.raises(ProviderProtocolError) as ei1:
        await prov1.chat_turn(
            ChatTurnRequest(
                model="qwen3:30b",
                messages=(ChatMessage(role="user", content="check"),),
                tools=(tool,),
                num_ctx=32_768,
                metadata={"read_only_gate": False},
            )
        )
    assert ei1.value.code == "MALFORMED_PROVIDER_OUTPUT"
    assert len(seen1) == 1

    # 2. Structured synthesis (no tools, no read_only_gate=True)
    prov2, seen2 = _make_gate_ollama_provider(
        [
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
        ]
    )
    with pytest.raises(ProviderProtocolError) as ei2:
        await prov2.chat_turn(
            ChatTurnRequest(
                model="qwen3:30b",
                messages=(ChatMessage(role="user", content="check"),),
                tools=(),
                num_ctx=32_768,
            )
        )
    assert ei2.value.code == "MALFORMED_PROVIDER_OUTPUT"
    assert len(seen2) == 1

    # 3. Final verdict turn with no tools BUT read_only_gate=True DOES retry once
    ok_payload = {
        "model": "qwen3:30b",
        "message": {"role": "assistant", "content": '{"decision":"approve"}'},
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 5,
        "eval_count": 5,
    }
    prov3, seen3 = _make_gate_ollama_provider(
        [
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
            httpx.Response(200, json=ok_payload),
        ]
    )
    resp3 = await prov3.chat_turn(
        ChatTurnRequest(
            model="qwen3:30b",
            messages=(ChatMessage(role="user", content="verdict"),),
            tools=(),
            num_ctx=32_768,
            metadata={"read_only_gate": True},
        )
    )
    assert len(seen3) == 2
    assert resp3.malformed_retries == 1


async def test_chat_turn_tight_deadline_skips_retry_without_sleeping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KAN-845: Tight ttft_deadline_ms re-raises immediately without sleeping or re-POSTing."""
    sleep_calls: list[float] = []

    async def spy_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    monkeypatch.setattr(asyncio, "sleep", spy_sleep)

    tool = ToolDefinition(
        name="repo_tree",
        description="tree",
        parameters={"type": "object", "properties": {}},
    )
    prov, seen = _make_gate_ollama_provider(
        [
            httpx.Response(500, json={"error": "expected '{' in tool call"}),
            httpx.Response(200, json={"message": {"role": "assistant", "content": "unreachable"}}),
        ]
    )
    with pytest.raises(ProviderProtocolError) as ei:
        await prov.chat_turn(
            ChatTurnRequest(
                model="qwen3:30b",
                messages=(ChatMessage(role="user", content="check"),),
                tools=(tool,),
                num_ctx=32_768,
                ttft_deadline_ms=400,
            )
        )
    assert ei.value.code == "MALFORMED_PROVIDER_OUTPUT"
    assert len(seen) == 1
    assert sleep_calls == []


async def test_chat_turn_oom_500_does_not_use_malformed_retry() -> None:
    """KAN-845: Non-parser 500s stay ProviderHTTPError(500) and are not malformed-retried."""
    tool = ToolDefinition(
        name="repo_tree",
        description="tree",
        parameters={"type": "object", "properties": {}},
    )
    prov, seen = _make_gate_ollama_provider(
        [
            httpx.Response(500, json={"error": "runner process crashed unexpectedly"}),
        ]
    )
    with pytest.raises(ProviderHTTPError) as ei:
        await prov.chat_turn(
            ChatTurnRequest(
                model="qwen3:30b",
                messages=(ChatMessage(role="user", content="check"),),
                tools=(tool,),
                num_ctx=32_768,
                ttft_deadline_ms=10_000,
            )
        )
    assert ei.value.status == 500
    assert len(seen) == 1
