# Copyright 2026 Kanban Platform Contributors
# ruff: noqa: ASYNC109, D103, SLF001
"""Tests for Ollama schema flattening, XML-500 classification, and bounded retry (KAN-549)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from agent.harnesses.in_app_sdk import StrictVerdictSchema
from agent.providers.base import ChatMessage, ChatToolCall
from agent.providers.errors import (
    ProviderHTTPError,
    ProviderProtocolError,
    ProviderTimeout,
)
from agent.providers.ollama import OllamaProvider, _message_to_wire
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
