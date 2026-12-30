# Copyright 2026 Kanban Platform Contributors
# ruff: noqa: D103, ARG005, TC003, ARG001, ANN401
"""Hardened ToolCallingProvider.chat_turn() tests for OpenAIProvider (KAN-552)."""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from agent.context.transition_context import McpAccess, RepoContext, build_transition_context
from agent.harnesses.in_app_sdk import InAppSdkHarness
from agent.providers.base import (
    MAX_WIRE_TOOL_CALLS_PER_TURN,
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ToolCallingProvider,
    ToolDefinition,
)
from agent.providers.errors import (
    ProviderError,
    ProviderPolicyError,
    ProviderProtocolError,
    ProviderRefusal,
    ProviderTimeout,
)
from agent.providers.openai_provider import OpenAIProvider, OpenAISettings, enforce_response_cap

API_KEY = "plainsecretkey-without-prefix-9f8e7d6c"
TOOL = ToolDefinition(
    name="repo_grep",
    description="grep",
    parameters={"type": "object", "properties": {"pattern": {"type": "string"}}},
)


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


class Verdict(BaseModel):
    """Structured output model."""

    decision: str


def _completion(
    content: str | None = "ok",
    tool_calls: list[dict[str, Any]] | None = None,
    **message_extra: Any,
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content, **message_extra}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "gpt-4o",
        "choices": [
            {
                "index": 0,
                "finish_reason": "tool_calls" if tool_calls else "stop",
                "message": message,
            }
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
    }


def _tc(
    name: str = "repo_grep", args: str = '{"pattern":"FORCE"}', cid: str = "c1"
) -> dict[str, Any]:
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": args}}


def _provider(
    handler: Callable[[httpx.Request], httpx.Response | Any],
) -> OpenAIProvider:
    return OpenAIProvider(
        OpenAISettings(api_key=SecretStr(API_KEY), model_allowlist=("gpt-4o", "gemini-2.5-flash")),
        transport=httpx.MockTransport(handler),
    )


def _fixed(payload: dict[str, Any], status: int = 200) -> OpenAIProvider:
    return _provider(lambda request: httpx.Response(status, json=payload))


def _req(**kw: Any) -> ChatTurnRequest:
    base: dict[str, Any] = {
        "model": "gpt-4o",
        "messages": (ChatMessage(role="user", content="hi"),),
        "tools": (TOOL,),
    }
    base.update(kw)
    return ChatTurnRequest(**base)


def test_is_tool_calling_provider() -> None:
    assert isinstance(_fixed(_completion()), ToolCallingProvider)


async def test_model_not_allowed() -> None:
    with pytest.raises(ProviderPolicyError) as ei:
        await _fixed(_completion()).chat_turn(_req(model="evil"))
    assert ei.value.code == "MODEL_NOT_ALLOWED"


async def test_wire_mapping_with_tools() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_completion("done <think>x</think>answer"))

    msgs = (
        ChatMessage(role="system", content="sys"),
        ChatMessage(role="user", content="u"),
        ChatMessage(
            role="assistant",
            tool_calls=(ChatToolCall(name="repo_grep", arguments={"pattern": "a"}),),
        ),
        ChatMessage(role="tool", content="res", tool_call_id="call_0"),
        ChatMessage(role="tool", content="res2"),
        ChatMessage(role="assistant"),
    )
    resp = await _provider(handler).chat_turn(
        _req(messages=msgs, temperature=0.3, max_output_tokens=99)
    )
    body = seen[0]
    assert body["store"] is False
    assert body["temperature"] == 0.3
    assert body["max_tokens"] == 99
    assert "response_format" not in body
    assert body["tools"][0]["function"]["name"] == "repo_grep"
    assert body["messages"][2] == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_0",
                "type": "function",
                "function": {"name": "repo_grep", "arguments": '{"pattern":"a"}'},
            }
        ],
    }
    assert body["messages"][3] == {"role": "tool", "tool_call_id": "call_0", "content": "res"}
    assert body["messages"][4]["tool_call_id"] == ""
    assert body["messages"][5] == {"role": "assistant", "content": ""}
    assert resp.message.content == "done answer"
    assert resp.raw_content == "done <think>x</think>answer"
    assert resp.prompt_tokens == 3
    assert resp.done_reason == "stop"


async def test_response_format_without_tools() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_completion('{"decision":"approve"}'))

    await _provider(handler).chat_turn(_req(tools=(), response_model=Verdict))
    assert "tools" not in seen[0]
    rf = seen[0]["response_format"]
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["name"] == "Verdict"
    assert rf["json_schema"]["strict"] is True


async def test_no_usage_and_plain_text() -> None:
    payload = _completion("plain")
    del payload["usage"]
    resp = await _fixed(payload).chat_turn(_req(tools=()))
    assert resp.prompt_tokens == 0
    assert resp.completion_tokens == 0
    assert resp.message.tool_calls == ()


async def test_structured_tool_call_parsed_and_empty_args() -> None:
    payload = _completion(None, [_tc(), _tc(args="", cid="c2")])
    resp = await _fixed(payload).chat_turn(_req())
    assert [c.arguments for c in resp.message.tool_calls] == [{"pattern": "FORCE"}, {}]
    assert resp.message.tool_calls[0].id == "c1"


async def test_fake_tool_call_in_free_text_ignored() -> None:
    fake = json.dumps({"tool_calls": [{"function": {"name": "repo_grep", "arguments": "{}"}}]})
    resp = await _fixed(_completion(fake)).chat_turn(_req())
    assert resp.message.tool_calls == ()
    assert resp.message.content == fake


async def test_disallowed_tool() -> None:
    resp = await _fixed(_completion(None, [_tc(name="rm_rf")])).chat_turn(_req())
    assert len(resp.message.tool_calls) == 1
    assert resp.message.tool_calls[0].parse_error is not None
    assert "TOOL_NOT_ALLOWED" in resp.message.tool_calls[0].parse_error
    assert resp.message.tool_calls[0].arguments == {}


async def test_too_many_tool_calls_sliced_at_128() -> None:
    calls = [_tc(cid=f"c{i}") for i in range(MAX_WIRE_TOOL_CALLS_PER_TURN + 5)]
    resp = await _fixed(_completion(None, calls)).chat_turn(_req())
    assert len(resp.message.tool_calls) == MAX_WIRE_TOOL_CALLS_PER_TURN
    assert resp.message.tool_calls[-1].dropped_excess_count == 5


@pytest.mark.parametrize("count", [8, 9, 16])
async def test_parallel_tool_calls_up_to_16_allowed(count: int) -> None:
    calls = [_tc(cid=f"c{i}") for i in range(count)]
    resp = await _fixed(_completion(None, calls)).chat_turn(_req())
    assert len(resp.message.tool_calls) == count


@pytest.mark.parametrize(
    ("args", "expected_code"),
    [
        (json.dumps({"pattern": "x" * (64 * 1024)}), "TOOL_ARGS_TOO_LARGE"),
        ("{not json", "PROTOCOL_ERROR"),
        ("[1,2]", "PROTOCOL_ERROR"),
    ],
)
async def test_bad_tool_arguments(args: str, expected_code: str) -> None:
    resp = await _fixed(_completion(None, [_tc(args=args)])).chat_turn(_req())
    assert len(resp.message.tool_calls) == 1
    assert resp.message.tool_calls[0].parse_error is not None
    assert expected_code in resp.message.tool_calls[0].parse_error
    assert resp.message.tool_calls[0].arguments == {}


async def test_empty_choices_and_refusal() -> None:
    payload = _completion()
    payload["choices"] = []
    with pytest.raises(ProviderProtocolError) as ei:
        await _fixed(payload).chat_turn(_req())
    assert ei.value.code == "PROTOCOL_ERROR"
    with pytest.raises(ProviderRefusal):
        await _fixed(_completion(None, refusal="no")).chat_turn(_req())


async def test_ttft_deadline_timeout() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(2)
        return httpx.Response(200, json=_completion())

    with pytest.raises(ProviderTimeout):
        await _provider(handler).chat_turn(_req(ttft_deadline_ms=50))


async def test_response_over_8mib_declared() -> None:
    big = httpx.Response(200, content=b"x" * (8 * 1024 * 1024 + 1))
    with pytest.raises(ProviderProtocolError) as ei:
        await _provider(lambda request: big).chat_turn(_req())
    assert ei.value.code == "STREAM_TOO_LARGE"


class _ChunkedStream(httpx.AsyncByteStream):
    def __init__(self, chunks: int) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(self._chunks):
            yield b"x" * (1024 * 1024)


async def test_response_over_8mib_chunked() -> None:
    resp = httpx.Response(200, stream=_ChunkedStream(9))
    with pytest.raises(ProviderProtocolError) as ei:
        await _provider(lambda request: resp).chat_turn(_req())
    assert ei.value.code == "STREAM_TOO_LARGE"


async def test_cap_skips_event_stream() -> None:
    resp = httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"data: x")
    await enforce_response_cap(resp)


@pytest.mark.parametrize("status", [301, 302, 307])
async def test_redirect_refused(status: int) -> None:
    prov = _provider(lambda request: httpx.Response(status, headers={"location": "http://evil/"}))
    with pytest.raises(ProviderProtocolError) as ei:
        await prov.chat_turn(_req())
    assert ei.value.code == "REDIRECT_REFUSED"
    assert prov.http_client.follow_redirects is False


async def test_api_key_and_long_body_scrubbed() -> None:
    body = {"error": {"message": f"bad key {API_KEY} " + "z" * 2000}}
    prov = _fixed(body, status=400)
    with pytest.raises(ProviderError) as ei:
        await prov.chat_turn(_req())
    assert API_KEY not in str(ei.value)
    assert len(ei.value.message) <= 512


async def test_health_probe_scrubbed() -> None:
    body = {"error": {"message": f"nope {API_KEY} " + "q" * 2000}}
    status = await _fixed(body, status=500).health_probe()
    assert status.ok is False
    assert status.detail is not None
    assert API_KEY not in status.detail
    assert len(status.detail) <= 512


# --- End-to-end harness loop through a real bare git repository -------------


@pytest.fixture
def bare_repo(tmp_path: Path) -> tuple[Path, str]:
    work = tmp_path / "work"
    (work / "src").mkdir(parents=True)

    def git(*a: str) -> str:
        return subprocess.run(
            ["git", *a], cwd=work, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init")
    git("config", "user.name", "T")
    git("config", "user.email", "t@example.com")
    git("config", "commit.gpgsign", "false")
    (work / "src" / "app.py").write_text("# FORCE ROW LEVEL SECURITY\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "c1")
    head = git("rev-parse", "HEAD")
    bare = tmp_path / "repo.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work), str(bare)], check=True, capture_output=True
    )
    return bare, head


@pytest.mark.parametrize(("decision", "grade"), [("approve", "A"), ("reject", "F")])
async def test_harness_multi_turn_loop(
    bare_repo: tuple[Path, str], decision: str, grade: str
) -> None:
    bare, head = bare_repo
    verdict = {
        "decision": decision,
        "reason_markdown": "checked src/app.py",
        "cited_files": ["src/app.py"],
        "grade": grade,
    }
    script = [
        _completion(None, [_tc(args='{"pattern":"FORCE"}')]),
        _completion("inspection done"),
        _completion(json.dumps(verdict)),
    ]
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=script[len(bodies) - 1])

    harness = InAppSdkHarness(provider=_provider(handler))
    repo_ctx = RepoContext(
        mount_path=str(bare), access="read-only", head_commit=head, mirror_path=bare
    )
    mcp = McpAccess(
        agent_url="https://kanban.internal/mcp/agent", docs_url="https://kanban.internal/mcp/docs"
    )
    execution = {
        "id": "0196ed40-7b2a-7000-8000-112233445566",
        "project_key": "KAN",
        "from_state": "In Review",
        "to_state": "Done",
        "actor": "@reviewer",
        "allowed_mutable_fields": ("labels",),
    }
    issue = {"key": "KAN-552", "summary": "s", "description_markdown": "d"}
    agent_def = {"slug": "forensic-code-check", "repo_access_mode": "read-only"}
    ctx = build_transition_context(execution, issue, agent_def, repo_ctx, mcp)
    raw = await harness.run(ctx, agent_def)

    out = json.loads(raw)
    assert out["decision"] == decision
    assert out["grade"] == grade
    assert "src/app.py" in json.dumps(out)
    assert [t.tool_name for t in harness.last_tool_traces] == ["repo_grep"]
    assert harness.last_tool_traces[0].status == "ok"
    assert len(bodies) == 3
    assert "response_format" in bodies[2]
    assert any(m["role"] == "tool" and m["tool_call_id"] == "c1" for m in bodies[1]["messages"])
