# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: D103, ARG005, TC003
"""Hardened ToolCallingProvider.chat_turn() and probe cap tests for OllamaProvider."""

from __future__ import annotations

import ipaddress
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import HttpUrl

from agent.providers.base import (
    MAX_PROBE_TOOL_CALLS,
    MAX_TOOL_CALLS_PER_TURN,
    MAX_WIRE_TOOL_CALLS_PER_TURN,
    ChatMessage,
    ChatTurnRequest,
    ToolCallRequest,
    ToolDefinition,
)
from agent.providers.errors import ProviderProtocolError
from agent.providers.ollama import OllamaProvider, OllamaSettings

TOOL = ToolDefinition(
    name="repo_grep",
    description="grep",
    parameters={"type": "object", "properties": {"pattern": {"type": "string"}}},
)


def _settings() -> OllamaSettings:
    return OllamaSettings(
        base_url=HttpUrl("http://127.0.0.1:11434"),
        allowed_ollama_cidrs=(ipaddress.ip_network("127.0.0.0/8"),),
        model_allowlist=("qwen2.5-coder:7b",),
    )


def _provider(handler: Callable[[httpx.Request], httpx.Response]) -> OllamaProvider:
    return OllamaProvider(_settings(), transport=httpx.MockTransport(handler))


def _chat_payload(tool_calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": "" if tool_calls else "ok"}
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    return {
        "model": "qwen2.5-coder:7b",
        "message": msg,
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 5,
        "eval_count": 3,
    }


def _tc(cid: str = "c1") -> dict[str, Any]:
    return {
        "id": cid,
        "type": "function",
        "function": {"name": "repo_grep", "arguments": {"pattern": "FORCE"}},
    }


def _req() -> ChatTurnRequest:
    return ChatTurnRequest(
        model="qwen2.5-coder:7b",
        messages=(ChatMessage(role="user", content="hi"),),
        tools=(TOOL,),
    )


@pytest.mark.parametrize("count", [9, 16])
async def test_ollama_chat_turn_allows_up_to_16_tool_calls(count: int) -> None:
    assert MAX_TOOL_CALLS_PER_TURN == 16
    payload = _chat_payload([_tc(f"c{i}") for i in range(count)])
    prov = _provider(lambda request: httpx.Response(200, json=payload))
    resp = await prov.chat_turn(_req())
    assert len(resp.message.tool_calls) == count


async def test_ollama_chat_turn_slices_above_128_tool_calls() -> None:
    payload = _chat_payload([_tc(f"c{i}") for i in range(MAX_WIRE_TOOL_CALLS_PER_TURN + 3)])
    prov = _provider(lambda request: httpx.Response(200, json=payload))
    resp = await prov.chat_turn(_req())
    assert len(resp.message.tool_calls) == MAX_WIRE_TOOL_CALLS_PER_TURN
    assert resp.message.tool_calls[-1].dropped_excess_count == 3


async def test_ollama_probe_tool_call_keeps_cap_at_8() -> None:
    assert MAX_PROBE_TOOL_CALLS == 8
    ndjson_line = json.dumps(
        {
            "model": "qwen2.5-coder:7b",
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [_tc(f"p{i}") for i in range(MAX_PROBE_TOOL_CALLS + 1)],
            },
            "done": False,
        }
    )
    prov = _provider(
        lambda request: httpx.Response(
            200,
            content=(ndjson_line + "\n").encode("utf-8"),
            headers={"content-type": "application/x-ndjson"},
        )
    )
    with pytest.raises(ProviderProtocolError) as ei:
        await prov.probe_tool_call(
            ToolCallRequest(model="qwen2.5-coder:7b", prompt="hi", tools=(TOOL,))
        )
    assert ei.value.code == "TOO_MANY_TOOL_CALLS"
