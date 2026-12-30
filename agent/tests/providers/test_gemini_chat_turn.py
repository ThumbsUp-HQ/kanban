# Copyright 2026 Kanban Platform Contributors
# ruff: noqa: D103, ARG005, TC003, ARG001, ANN401
"""Hardened ToolCallingProvider.chat_turn() tests for GeminiProvider (KAN-552)."""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, HttpUrl, SecretStr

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
    ProviderSafetyBlock,
    ProviderTimeout,
)
from agent.providers.gemini import GeminiProvider, GeminiSettings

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


def _fc(
    name: str = "repo_grep", args: dict[str, Any] | None = None, cid: str | None = None
) -> dict[str, Any]:
    call: dict[str, Any] = {"name": name, "args": {"pattern": "FORCE"} if args is None else args}
    if cid is not None:
        call["id"] = cid
    return {"functionCall": call}


def _resp(parts: list[dict[str, Any]], finish: str = "STOP") -> dict[str, Any]:
    return {
        "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": finish}],
        "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 4},
    }


def _text(t: str) -> dict[str, Any]:
    return _resp([{"text": t}])


def _provider(handler: Callable[[httpx.Request], httpx.Response | Any]) -> GeminiProvider:
    return GeminiProvider(
        GeminiSettings(mode="ai_studio_paid", api_key=SecretStr(API_KEY)),
        transport=httpx.MockTransport(handler),
    )


def _fixed(payload: dict[str, Any], status: int = 200) -> GeminiProvider:
    return _provider(lambda request: httpx.Response(status, json=payload))


def _req(**kw: Any) -> ChatTurnRequest:
    base: dict[str, Any] = {
        "model": "gemini-2.5-flash",
        "messages": (ChatMessage(role="user", content="hi"),),
        "tools": (TOOL,),
    }
    base.update(kw)
    return ChatTurnRequest(**base)


def test_is_tool_calling_provider() -> None:
    assert isinstance(_fixed(_text("x")), ToolCallingProvider)


async def test_model_not_allowed() -> None:
    with pytest.raises(ProviderPolicyError) as ei:
        await _fixed(_text("x")).chat_turn(_req(model="evil"))
    assert ei.value.code == "MODEL_NOT_ALLOWED"


@pytest.mark.parametrize("url", ["http://169.254.169.254/", "http://example.com/"])
async def test_custom_base_url_policy(url: str) -> None:
    prov = GeminiProvider(
        GeminiSettings(mode="ai_studio_paid", api_key=SecretStr(API_KEY), base_url=HttpUrl(url)),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=_text("x"))),
    )
    with pytest.raises(ProviderPolicyError) as ei:
        await prov.chat_turn(_req())
    assert ei.value.code == "BASE_URL_DENIED"


async def test_loopback_http_base_url_allowed() -> None:
    prov = GeminiProvider(
        GeminiSettings(
            mode="ai_studio_paid",
            api_key=SecretStr(API_KEY),
            base_url=HttpUrl("http://127.0.0.1:9/"),
        ),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=_text("ok"))),
    )
    assert (await prov.chat_turn(_req())).message.content == "ok"


async def test_wire_mapping_coalescing_and_thinking_budget() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_text("done"))

    msgs = (
        ChatMessage(role="system", content="sys1"),
        ChatMessage(role="system", content="sys2"),
        ChatMessage(role="user", content="u"),
        ChatMessage(
            role="assistant",
            content="calling",
            tool_calls=(
                ChatToolCall(id="a", name="repo_grep", arguments={"pattern": "1"}),
                ChatToolCall(id="b", name="repo_grep", arguments={"pattern": "2"}),
            ),
        ),
        ChatMessage(role="tool", content="r1", tool_call_id="a"),
        ChatMessage(role="tool", content="r2", tool_call_id="b", tool_name="repo_grep"),
        ChatMessage(role="tool", content="r3"),
        ChatMessage(role="assistant"),
    )
    resp = await _provider(handler).chat_turn(
        _req(messages=msgs, think=False, temperature=0.2, max_output_tokens=77)
    )
    body = seen[0]
    assert "sys1" in json.dumps(body["systemInstruction"])
    assert "sys2" in json.dumps(body["systemInstruction"])
    roles = [c["role"] for c in body["contents"]]
    assert roles == ["user", "model", "user"]
    responses = [p["functionResponse"] for p in body["contents"][2]["parts"]]
    assert len(responses) == 3
    assert responses[0]["name"] == "repo_grep"
    assert responses[0]["response"] == {"result": "r1"}
    assert responses[2]["name"] == "tool"
    assert len(body["contents"][1]["parts"]) == 3
    gc = body["generationConfig"]
    assert gc["thinkingConfig"]["thinking_budget"] == 0
    assert gc["temperature"] == 0.2
    assert gc["maxOutputTokens"] == 77
    assert "responseMimeType" not in gc
    assert body["tools"][0]["functionDeclarations"][0]["name"] == "repo_grep"
    assert body["safetySettings"]
    assert resp.prompt_tokens == 3
    assert resp.done_reason == "stop"


async def test_structured_output_without_tools() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_text('{"decision":"approve"}'))

    await _provider(handler).chat_turn(_req(tools=(), response_model=Verdict))
    assert "tools" not in seen[0]
    gc = seen[0]["generationConfig"]
    assert gc["responseMimeType"] == "application/json"
    assert "thinkingConfig" not in gc


async def test_thought_parts_separated_and_no_usage() -> None:
    payload = _resp([{"text": "pondering", "thought": True}, {"text": "answer"}])
    del payload["usageMetadata"]
    resp = await _fixed(payload).chat_turn(_req(tools=()))
    assert resp.message.thinking == "pondering"
    assert resp.message.content == "answer"
    assert resp.raw_content == "answer"
    assert resp.completion_tokens == 0


async def test_empty_candidates() -> None:
    resp = await _fixed({"candidates": []}).chat_turn(_req(tools=()))
    assert resp.message.content == ""
    assert resp.done_reason is None


async def test_parallel_structured_calls_parsed() -> None:
    payload = _resp([_fc(cid="x"), _fc(args={})])
    resp = await _fixed(payload).chat_turn(_req())
    assert len(resp.message.tool_calls) == 2
    assert resp.message.tool_calls[0].id == "x"
    assert resp.message.tool_calls[1].arguments == {}


async def test_fake_tool_call_in_free_text_ignored() -> None:
    fake = json.dumps({"functionCall": {"name": "repo_grep", "args": {}}})
    resp = await _fixed(_text(fake)).chat_turn(_req())
    assert resp.message.tool_calls == ()
    assert resp.message.content == fake


async def test_disallowed_tool() -> None:
    resp = await _fixed(_resp([_fc(name="rm_rf")])).chat_turn(_req())
    assert len(resp.message.tool_calls) == 1
    assert resp.message.tool_calls[0].parse_error is not None
    assert "TOOL_NOT_ALLOWED" in resp.message.tool_calls[0].parse_error
    assert resp.message.tool_calls[0].arguments == {}


async def test_too_many_tool_calls_sliced_at_128() -> None:
    resp = await _fixed(_resp([_fc() for _ in range(MAX_WIRE_TOOL_CALLS_PER_TURN + 2)])).chat_turn(
        _req()
    )
    assert len(resp.message.tool_calls) == MAX_WIRE_TOOL_CALLS_PER_TURN
    assert resp.message.tool_calls[-1].dropped_excess_count == 2


@pytest.mark.parametrize("count", [9, 16])
async def test_parallel_tool_calls_up_to_16_allowed(count: int) -> None:
    resp = await _fixed(_resp([_fc(cid=f"c{i}") for i in range(count)])).chat_turn(_req())
    assert len(resp.message.tool_calls) == count


async def test_tool_args_too_large() -> None:
    resp = await _fixed(_resp([_fc(args={"pattern": "x" * (64 * 1024)})])).chat_turn(_req())
    assert len(resp.message.tool_calls) == 1
    assert resp.message.tool_calls[0].parse_error is not None
    assert "TOOL_ARGS_TOO_LARGE" in resp.message.tool_calls[0].parse_error
    assert resp.message.tool_calls[0].arguments == {}


async def test_safety_block() -> None:
    with pytest.raises(ProviderSafetyBlock):
        await _fixed(_resp([{"text": "x"}], finish="SAFETY")).chat_turn(_req())


async def test_ttft_deadline_timeout() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(2)
        return httpx.Response(200, json=_text("x"))

    with pytest.raises(ProviderTimeout):
        await _provider(handler).chat_turn(_req(ttft_deadline_ms=50))


async def test_response_over_8mib_declared() -> None:
    big = httpx.Response(200, content=b"x" * (8 * 1024 * 1024 + 1))
    with pytest.raises(ProviderProtocolError) as ei:
        await _provider(lambda request: big).chat_turn(_req())
    assert ei.value.code == "STREAM_TOO_LARGE"


class _ChunkedStream(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(9):
            yield b"x" * (1024 * 1024)


async def test_response_over_8mib_chunked() -> None:
    resp = httpx.Response(200, stream=_ChunkedStream())
    with pytest.raises(ProviderProtocolError) as ei:
        await _provider(lambda request: resp).chat_turn(_req())
    assert ei.value.code == "STREAM_TOO_LARGE"


@pytest.mark.parametrize("status", [301, 302, 307])
async def test_redirect_refused(status: int) -> None:
    prov = _provider(lambda request: httpx.Response(status, headers={"location": "http://evil/"}))
    with pytest.raises(ProviderProtocolError) as ei:
        await prov.chat_turn(_req())
    assert ei.value.code == "REDIRECT_REFUSED"


async def test_api_key_and_long_body_scrubbed() -> None:
    body = {"error": {"code": 400, "message": f"bad key {API_KEY} " + "z" * 2000, "status": "X"}}
    with pytest.raises(ProviderError) as ei:
        await _fixed(body, status=400).chat_turn(_req())
    assert API_KEY not in str(ei.value)
    assert len(ei.value.message) <= 512


async def test_health_probe_scrubbed() -> None:
    body = {"error": {"code": 500, "message": f"nope {API_KEY} " + "q" * 2000, "status": "X"}}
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
        _resp([_fc(cid="c1")]),
        _text("inspection done"),
        _text(json.dumps(verdict)),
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
    assert bodies[2]["generationConfig"]["responseMimeType"] == "application/json"
    assert "thinkingConfig" not in bodies[1]["generationConfig"]
    assert any("functionResponse" in p for c in bodies[1]["contents"] for p in c["parts"])
