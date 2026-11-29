# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: D103, ANN401, SLF001
"""Tests for multimodal ChatImage DTOs, provider wire formats, and num_ctx wiring."""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Self
from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import BaseModel, HttpUrl, ValidationError

from agent.cli_commands.validate_transition import (
    _build_ollama_provider,
    configure_validate_transition_parser,
    handle_validate_transition,
)
from agent.gates.runner import GateWorkerRunner
from agent.providers.base import (
    MAX_CHAT_IMAGES,
    MAX_IMAGE_BASE64_CHARS,
    ChatImage,
    ChatMessage,
    ChatTurnRequest,
    StructuredRequest,
    ToolCallingProvider,
)
from agent.providers.errors import ProviderPolicyError
from agent.providers.gemini import _contents_from_messages
from agent.providers.ollama import (
    DEFAULT_OLLAMA_NUM_CTX,
    OllamaProvider,
    OllamaSettings,
    _message_to_wire,
)
from agent.providers.openai_provider import (
    OpenAIProvider,
    OpenAISettings,
    _message_to_openai,
    _messages_to_openai,
)
from agent.testing.fixtures import (
    Cassette,
    CassetteMatcher,
    CassetteMismatchError,
    FixtureLLMProvider,
)
from database.models.agent_definition import AgentDefinition
from database.models.ai import AIProviderConfig

if TYPE_CHECKING:
    from pathlib import Path


class _DummyOut(BaseModel):
    ok: bool


def _b64(raw: bytes = b"\x89PNG\r\n\x1a\n") -> str:
    return base64.b64encode(raw).decode("ascii")


def test_chat_image_and_message_validation() -> None:
    img = ChatImage(
        mime_type="image/png",
        data_base64=_b64(),
        sha256="abc",
        width=100,
        height=50,
        source_path="docs/qa/shot.png",
    )
    assert img.mime_type == "image/png"

    # Reject empty, non-ASCII, invalid base64, oversized base64, invalid mime/dims
    with pytest.raises(ValidationError):
        ChatImage(mime_type="image/png", data_base64="")
    with pytest.raises(ValidationError):
        ChatImage(mime_type="image/png", data_base64="éééé")
    with pytest.raises(ValidationError):
        ChatImage(mime_type="image/png", data_base64="not*valid*b64!")
    with pytest.raises(ValidationError):
        ChatImage(mime_type="image/png", data_base64="A" * (MAX_IMAGE_BASE64_CHARS + 4))
    with pytest.raises(ValidationError):
        ChatImage(mime_type="image/svg+xml", data_base64=_b64())  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        ChatImage(mime_type="image/png", data_base64=_b64(), width=0)
    with pytest.raises(ValidationError):
        ChatImage(mime_type="image/png", data_base64=_b64(), height=8193)

    # Allowed on user and tool; forbidden on system and assistant
    ChatMessage(role="user", content="hi", images=(img,))
    ChatMessage(role="tool", content="ok", images=(img,), tool_name="repo_view_image")
    for role in ("system", "assistant"):
        with pytest.raises(ValidationError):
            ChatMessage(role=role, content="nope", images=(img,))


def test_request_num_ctx_and_image_caps() -> None:
    img = ChatImage(mime_type="image/jpeg", data_base64=_b64())
    req = ChatTurnRequest(
        model="gemma4:31b",
        messages=(ChatMessage(role="user", content="check", images=(img,)),),
        num_ctx=65_536,
    )
    assert req.num_ctx == 65_536

    # Reject bool and out-of-range num_ctx and num_ctx <= max_output_tokens
    with pytest.raises(ValidationError):
        ChatTurnRequest(
            model="m",
            messages=(ChatMessage(role="user", content="hi"),),
            num_ctx=True,
        )
    with pytest.raises(ValidationError):
        ChatTurnRequest(
            model="m",
            messages=(ChatMessage(role="user", content="hi"),),
            num_ctx=1024,
        )
    with pytest.raises(ValidationError):
        ChatTurnRequest(
            model="m",
            messages=(ChatMessage(role="user", content="hi"),),
            max_output_tokens=4096,
            num_ctx=4096,
        )
    with pytest.raises(ValidationError):
        StructuredRequest(
            model="m",
            prompt="p",
            response_model=_DummyOut,
            max_output_tokens=4096,
            num_ctx=4096,
        )

    # Reject > MAX_CHAT_IMAGES
    with pytest.raises(ValidationError):
        ChatTurnRequest(
            model="m",
            messages=(
                ChatMessage(role="user", content="hi", images=(img,) * (MAX_CHAT_IMAGES + 1)),
            ),
        )

    # Reject total base64 > 12_000_000
    big_b64 = base64.b64encode(b"x" * 1_650_000).decode("ascii")  # ~2.2M chars each
    big_img = ChatImage(mime_type="image/png", data_base64=big_b64)
    with pytest.raises(ValidationError):
        ChatTurnRequest(
            model="m",
            messages=(ChatMessage(role="user", content="hi", images=(big_img,) * 6),),
        )


def test_ollama_settings_num_ctx_and_env_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KANBAN_OLLAMA_NUM_CTX", raising=False)
    monkeypatch.delenv("OLLAMA_NUM_CTX", raising=False)
    s_default = OllamaSettings(
        base_url=HttpUrl("http://127.0.0.1:11434"), model_allowlist=("gemma4:31b",)
    )
    assert DEFAULT_OLLAMA_NUM_CTX == 65_536
    assert s_default.num_ctx == 65_536

    monkeypatch.setenv("OLLAMA_NUM_CTX", "32768")
    assert (
        OllamaSettings(
            base_url=HttpUrl("http://127.0.0.1:11434"), model_allowlist=("gemma4:31b",)
        ).num_ctx
        == 32_768
    )

    monkeypatch.setenv("KANBAN_OLLAMA_NUM_CTX", "131072")
    assert (
        OllamaSettings(
            base_url=HttpUrl("http://127.0.0.1:11434"), model_allowlist=("gemma4:31b",)
        ).num_ctx
        == 131_072
    )

    # Explicit overrides env
    s_explicit = OllamaSettings(
        base_url=HttpUrl("http://127.0.0.1:11434"),
        model_allowlist=("gemma4:31b",),
        num_ctx=16_384,
    )
    assert s_explicit.num_ctx == 16_384

    # Invalid / bool env values rejected
    for bad in ("true", "False", "abc", "12.5", "1024"):
        monkeypatch.setenv("KANBAN_OLLAMA_NUM_CTX", bad)
        with pytest.raises(ValidationError):
            OllamaSettings(
                base_url=HttpUrl("http://127.0.0.1:11434"), model_allowlist=("gemma4:31b",)
            )

    # Non-dict validation input handled cleanly
    with pytest.raises(ValidationError):
        OllamaSettings.model_validate("not-a-dict")


async def test_ollama_provider_wire_num_ctx_and_retries() -> None:
    sent_payloads: list[dict[str, Any]] = []
    responses = [
        # 1st call in chat_turn: HTTP 400 triggers think removal retry
        httpx.Response(400, json={"error": "unknown field think"}),
        # 2nd call: done_reason=length with empty content triggers num_predict*=2 retry
        httpx.Response(
            200, json={"message": {"role": "assistant", "content": ""}, "done_reason": "length"}
        ),
        # 3rd call: success
        httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": "ok"},
                "done_reason": "stop",
                "prompt_eval_count": 5,
                "eval_count": 2,
            },
        ),
        # 4th call (generate_structured): success
        httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": '{"ok": true}'},
                "done_reason": "stop",
                "prompt_eval_count": 3,
                "eval_count": 2,
            },
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        sent_payloads.append(json.loads(request.content.decode("utf-8")))
        return responses.pop(0)

    settings = OllamaSettings(
        base_url=HttpUrl("http://127.0.0.1:11434"),
        model_allowlist=("gemma4:31b",),
        num_ctx=65_536,
    )
    prov = OllamaProvider(settings, transport=httpx.MockTransport(handler))
    assert isinstance(prov, ToolCallingProvider)

    img = ChatImage(mime_type="image/png", data_base64=_b64())
    wire = _message_to_wire(ChatMessage(role="user", content="look", images=(img,)))
    assert wire["images"] == [_b64()]

    res = await prov.chat_turn(
        ChatTurnRequest(
            model="gemma4:31b",
            messages=(ChatMessage(role="user", content="look", images=(img,)),),
            max_output_tokens=2048,
            num_ctx=49_152,
            think=True,
        )
    )
    assert res.message.content == "ok"
    assert len(sent_payloads) == 3
    for p in sent_payloads:
        assert p["options"]["num_ctx"] == 49_152
    assert sent_payloads[0]["messages"][0]["images"] == [_b64()]

    s_res = await prov.generate_structured(
        StructuredRequest(
            model="gemma4:31b", prompt="go", response_model=_DummyOut, max_output_tokens=1024
        )
    )
    assert s_res.parsed.ok is True
    assert sent_payloads[3]["options"]["num_ctx"] == 65_536

    # Reject when effective_num_ctx <= max_output_tokens
    low_settings = OllamaSettings(
        base_url=HttpUrl("http://127.0.0.1:11434"),
        model_allowlist=("gemma4:31b",),
        num_ctx=2048,
    )
    low_prov = OllamaProvider(low_settings, transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderPolicyError) as exc:
        await low_prov.chat_turn(
            ChatTurnRequest(
                model="gemma4:31b",
                messages=(ChatMessage(role="user", content="hi"),),
                max_output_tokens=4096,
            )
        )
    assert exc.value.code == "INVALID_NUM_CTX"


def test_openai_and_gemini_multimodal_wire() -> None:
    b64 = _b64()
    img = ChatImage(mime_type="image/webp", data_base64=b64)

    # OpenAI user message with text + image
    msg_user = _message_to_openai(ChatMessage(role="user", content="inspect", images=(img,)))
    assert msg_user == {
        "role": "user",
        "content": [
            {"type": "text", "text": "inspect"},
            {"type": "image_url", "image_url": {"url": f"data:image/webp;base64,{b64}"}},
        ],
    }

    # OpenAI user message with empty text omits empty text block
    msg_user_empty = _message_to_openai(ChatMessage(role="user", content="", images=(img,)))
    assert msg_user_empty == {
        "role": "user",
        "content": [{"type": "image_url", "image_url": {"url": f"data:image/webp;base64,{b64}"}}],
    }

    # OpenAI tool message with image splits into tool + user messages
    wire_msgs = _messages_to_openai(
        (ChatMessage(role="tool", content="ATTACHED", tool_call_id="tc1", images=(img,)),)
    )
    assert len(wire_msgs) == 2
    assert wire_msgs[0] == {"role": "tool", "tool_call_id": "tc1", "content": "ATTACHED"}
    assert wire_msgs[1]["role"] == "user"
    assert wire_msgs[1]["content"][0]["image_url"]["url"].startswith("data:image/webp;base64,")

    # Gemini user and tool messages attach Part.from_bytes
    _sys, contents = _contents_from_messages(
        (
            ChatMessage(role="user", content="hi", images=(img,)),
            ChatMessage(
                role="tool",
                content="done",
                tool_name="repo_view_image",
                tool_call_id="t1",
                images=(img,),
            ),
        )
    )
    assert len(contents) == 1  # coalesced into one user Content
    parts = contents[0].parts or []
    inline_parts = [p for p in parts if getattr(p, "inline_data", None) is not None]
    assert len(inline_parts) == 2
    assert inline_parts[0].inline_data is not None
    assert inline_parts[0].inline_data.mime_type == "image/webp"


async def test_openai_chat_turn_uses_multimodal_messages() -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "created": 1,
                "model": "gpt-4o",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
            },
        )

    prov = OpenAIProvider(
        OpenAISettings(base_url=HttpUrl("http://127.0.0.1:8000/v1"), model_allowlist=("gpt-4o",)),
        transport=httpx.MockTransport(handler),
    )
    img = ChatImage(mime_type="image/png", data_base64=_b64())
    res = await prov.chat_turn(
        ChatTurnRequest(
            model="gpt-4o",
            messages=(ChatMessage(role="user", content="see", images=(img,)),),
        )
    )
    assert res.message.content == "ok"
    assert isinstance(captured[0]["messages"][0]["content"], list)


async def test_fixture_provider_handles_images_without_leaking_base64() -> None:
    secret_b64 = base64.b64encode(b"UNIQUE_IMAGE_PAYLOAD_MARKER" * 40).decode("ascii")
    img = ChatImage(mime_type="image/png", data_base64=secret_b64)
    cas = Cassette(matcher=CassetteMatcher(model="fixture-vision"))
    prov = FixtureLLMProvider([cas])

    res = await prov.chat_turn(
        ChatTurnRequest(
            model="fixture-vision",
            messages=(ChatMessage(role="user", content="hello", images=(img,)),),
        )
    )
    assert res.message.content == "done"
    assert secret_b64 not in json.dumps(prov.call_log)
    assert prov.call_log[-1]["request"]["image_count"] == 1

    with pytest.raises(CassetteMismatchError) as exc:
        await prov.chat_turn(
            ChatTurnRequest(
                model="other-model",
                messages=(ChatMessage(role="user", content="x" * 700, images=(img,)),),
            )
        )
    assert secret_b64 not in str(exc.value)
    assert "...[truncated]" in str(exc.value)


async def test_gate_runner_wires_num_ctx_into_ollama_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_settings: list[OllamaSettings] = []

    def fake_build(kind: str, settings: Any) -> object:
        if kind == "ollama":
            captured_settings.append(settings)
        return SimpleNamespace(residency_tier="ollama")

    monkeypatch.setattr("agent.providers.registry.build_provider", fake_build)

    ws_id = uuid.uuid4()
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()
    agent_id = uuid.uuid4()
    issue_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    from_id = uuid.uuid4()
    to_id = uuid.uuid4()

    prov_row = AIProviderConfig(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        provider_kind="ollama",
        display_name="Ollama",
        base_url="http://127.0.0.1:11434",
        model_allowlist=["gemma4:31b"],
        residency_tier="local",
        priority=1,
        settings_json={"timeout_ms": 60000, "num_ctx": 98_304},
        is_enabled=True,
    )
    agent_row = AgentDefinition(
        id=agent_id,
        workspace_id=ws_id,
        principal_id=uuid.uuid4(),
        slug="rc",
        display_name="RC",
        harness_kind="in_app_sdk",
        provider_kind="ollama",
        model_id="gemma4:31b",
        repo_access_mode="none",
        mcp_allowed_tools=[],
        system_instructions_md="check",
        timeout_ms=60000,
    )
    exec_row = SimpleNamespace(
        id=exec_id,
        issue_id=issue_id,
        project_id=proj_id,
        from_state_id=from_id,
        to_state_id=to_id,
        invoking_principal_id=uuid.uuid4(),
    )
    hook_row = SimpleNamespace(
        id=hook_id,
        agent_definition_id=agent_id,
        timeout_ms=60000,
        allowed_mutable_fields=("labels",),
    )
    issue_row = SimpleNamespace(id=issue_id, sequence_id=1, summary="S", description_markdown="D")
    proj_row = SimpleNamespace(id=proj_id, identifier="KAN", default_gate_timeout_ms=60000)
    from_row = SimpleNamespace(id=from_id, name="In Review")
    to_row = SimpleNamespace(id=to_id, name="Done")

    class _FakeSession:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_a: object) -> None:
            return None

        async def get(self, model: type[Any], key: Any) -> Any:
            table = getattr(model, "__tablename__", "")
            return {
                "workflow_transition_executions": exec_row,
                "workflow_transition_hooks": hook_row,
                "agent_definitions": agent_row,
                "issues": issue_row,
                "projects": proj_row,
                "workflow_states": from_row if key == from_id else to_row,
            }.get(table)

        async def execute(self, stmt: Any) -> Any:
            res = MagicMock()
            sql = str(stmt)
            if "ai_provider_configs" in sql:
                res.scalar_one_or_none.return_value = prov_row
            else:
                res.scalars.return_value.all.return_value = []
            return res

    factory = MagicMock()
    factory.session.return_value = _FakeSession()
    factory._engine = None

    runner = GateWorkerRunner(
        session_factory=factory, workspace_id=ws_id, admin_principal_id=uuid.uuid4()
    )
    await runner._load_entities(
        {
            "execution_id": str(exec_id),
            "hook_id": str(hook_id),
            "agent_definition_id": str(agent_id),
        }
    )

    assert len(captured_settings) == 1
    assert captured_settings[0].num_ctx == 98_304

    # Invalid/bool num_ctx falls back to DEFAULT_OLLAMA_NUM_CTX; repo_ctx sets allowed_mirror_root
    prov_row.settings_json = {"num_ctx": True}
    agent_row.repo_access_mode = "read-only"
    monkeypatch.setattr(
        "agent.gates.runner._load_repo_context",
        lambda *_a, **_k: _async_return(
            SimpleNamespace(head_commit="a" * 40, mirror_path="/tmp/m")
        ),
    )
    _, _, agent_dict_out, _, _ = await runner._load_entities(
        {
            "execution_id": str(exec_id),
            "hook_id": str(hook_id),
            "agent_definition_id": str(agent_id),
        }
    )
    assert captured_settings[1].num_ctx == DEFAULT_OLLAMA_NUM_CTX
    assert isinstance(agent_dict_out, dict)
    assert "allowed_mirror_root" in agent_dict_out


async def _async_return(val: object) -> object:
    return val


async def test_gate_runner_poll_once_resolves_hook_provider_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = uuid.uuid4()
    hook_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    agent_id = uuid.uuid4()
    inv_id = uuid.uuid4()
    exec_id = uuid.uuid4()

    inv_row = SimpleNamespace(
        id=inv_id,
        execution_id=exec_id,
        hook_id=hook_id,
        workspace_id=ws_id,
        status="running",
        started_at=dt.datetime.now(dt.UTC),
        deadline_at=dt.datetime.now(dt.UTC) + dt.timedelta(seconds=30),
        claimed_by_worker=None,
        claim_expires_at=None,
    )
    hook_row = SimpleNamespace(
        id=hook_id,
        project_id=proj_id,
        agent_definition_id=agent_id,
        timeout_ms=60000,
    )
    proj_row = SimpleNamespace(id=proj_id, default_gate_timeout_ms=60000)
    agent_row = SimpleNamespace(
        id=agent_id,
        principal_id=uuid.uuid4(),
        provider_kind="ollama",
        timeout_ms=60000,
    )
    prov_row = SimpleNamespace(settings_json={"timeout_ms": 5000})

    class _SweepSession:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_a: object) -> None:
            return None

        async def flush(self) -> None:
            return None

        async def get(self, model: type[Any], _key: Any) -> Any:
            table = getattr(model, "__tablename__", "")
            return {
                "workflow_transition_hooks": hook_row,
                "projects": proj_row,
                "agent_definitions": agent_row,
            }.get(table)

        async def execute(self, stmt: Any) -> Any:
            res = MagicMock()
            sql = str(stmt)
            if "ai_provider_configs" in sql:
                res.scalar_one_or_none.return_value = prov_row
            else:
                res.scalars.return_value.all.return_value = [inv_row]
            return res

    factory = MagicMock()
    factory.session.return_value = _SweepSession()
    factory._engine = None

    runner = GateWorkerRunner(
        session_factory=factory, workspace_id=ws_id, admin_principal_id=uuid.uuid4()
    )
    monkeypatch.setattr(runner.worker, "handle_dispatch", lambda _ev: _async_return(None))
    handled = await runner.poll_once()
    assert handled == 1


async def test_gate_runner_resolve_workspace_and_admin() -> None:
    ws_found = uuid.uuid4()
    pid_found = uuid.uuid4()

    class _FakeConn:
        def __init__(self, *, empty_admin: bool = False) -> None:
            self._empty_admin = empty_admin

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_a: object) -> None:
            return None

        async def execute(self, stmt: Any) -> Any:
            res = MagicMock()
            if "get_default_workspace_id" in str(stmt):
                res.scalar.return_value = ws_found
            else:
                res.first.return_value = None if self._empty_admin else (pid_found,)
            return res

    fake_engine = MagicMock()
    fake_engine.connect.return_value = _FakeConn()
    runner_db = GateWorkerRunner(session_factory=MagicMock(engine=fake_engine))
    assert await runner_db._resolve_workspace_and_admin() == (ws_found, pid_found)

    fake_engine_empty = MagicMock()
    fake_engine_empty.connect.return_value = _FakeConn(empty_admin=True)
    runner_ws_only = GateWorkerRunner(
        session_factory=MagicMock(engine=fake_engine_empty),
        workspace_id=ws_found,
    )
    assert await runner_ws_only._resolve_workspace_and_admin() == (ws_found, None)

    runner_pid_only = GateWorkerRunner(
        session_factory=MagicMock(engine=fake_engine),
        admin_principal_id=pid_found,
    )
    assert await runner_pid_only._resolve_workspace_and_admin() == (ws_found, pid_found)


def test_validate_transition_cli_num_ctx_option(tmp_path: Path) -> None:
    parser = argparse.ArgumentParser()
    configure_validate_transition_parser(parser)
    parsed = parser.parse_args(
        [
            "--agent-config",
            "a.yaml",
            "--ticket-file",
            "t.yaml",
            "--from-state",
            "In Review",
            "--to-state",
            "Done",
            "--provider",
            "ollama",
            "--base-url",
            "http://127.0.0.1:11434",
            "--model",
            "gemma4:31b",
            "--num-ctx",
            "49152",
        ]
    )
    agent_cfg: dict[str, Any] = {}
    prov, rec = _build_ollama_provider(parsed, agent_cfg)
    assert prov._settings.num_ctx == 49_152
    assert agent_cfg["num_ctx"] == 49_152
    assert rec is None

    # Config-provided num_ctx + record_http_cassette + missing base_url error
    parsed_rec = parser.parse_args(
        [
            "--agent-config",
            "a.yaml",
            "--ticket-file",
            "t.yaml",
            "--from-state",
            "In Review",
            "--to-state",
            "Done",
            "--provider",
            "ollama",
            "--base-url",
            "http://127.0.0.1:11434",
            "--model",
            "gemma4:31b",
            "--record-http-cassette",
            str(tmp_path / "rec.yaml"),
        ]
    )
    agent_cfg2: dict[str, Any] = {"num_ctx": 32_768}
    prov2, rec2 = _build_ollama_provider(parsed_rec, agent_cfg2)
    assert prov2._settings.num_ctx == 32_768
    assert rec2 is not None

    parsed_missing = parser.parse_args(
        [
            "--agent-config",
            "a.yaml",
            "--ticket-file",
            "t.yaml",
            "--from-state",
            "In Review",
            "--to-state",
            "Done",
            "--provider",
            "ollama",
        ]
    )
    with pytest.raises(ValueError, match="--provider ollama requires"):
        _build_ollama_provider(parsed_missing, {})


async def test_validate_transition_handle_with_num_ctx_and_http_cassette(tmp_path: Path) -> None:
    agent_file = tmp_path / "agent.yaml"
    agent_file.write_text(
        json.dumps(
            {
                "slug": "rc-gate",
                "harness_kind": "in_app_sdk",
                "provider_kind": "ollama",
                "base_url": "http://127.0.0.1:11434",
                "model_id": "gemma4:31b",
                "repo_access_mode": "none",
            }
        ),
        encoding="utf-8",
    )
    ticket_file = tmp_path / "ticket.yaml"
    ticket_file.write_text(
        json.dumps({"id": "KAN-562", "summary": "Test", "description": "Check"}),
        encoding="utf-8",
    )
    http_cas = tmp_path / "http.yaml"
    http_cas.write_text(
        json.dumps(
            {
                "http_exchanges": [
                    {
                        "request": {"method": "POST", "path": "/api/chat"},
                        "response": {
                            "status": 200,
                            "json_body": {
                                "message": {"role": "assistant", "content": ""},
                                "done_reason": "stop",
                                "prompt_eval_count": 5,
                                "eval_count": 1,
                            },
                        },
                    },
                    {
                        "request": {"method": "POST", "path": "/api/chat"},
                        "response": {
                            "status": 200,
                            "json_body": {
                                "message": {
                                    "role": "assistant",
                                    "content": json.dumps(
                                        {"decision": "approve", "reason_markdown": "ok"}
                                    ),
                                },
                                "done_reason": "stop",
                                "prompt_eval_count": 10,
                                "eval_count": 5,
                            },
                        },
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    parser = argparse.ArgumentParser()
    configure_validate_transition_parser(parser)
    args = parser.parse_args(
        [
            "--agent-config",
            str(agent_file),
            "--ticket-file",
            str(ticket_file),
            "--from-state",
            "In Review",
            "--to-state",
            "Done",
            "--provider",
            "ollama",
            "--http-cassette",
            str(http_cas),
            "--num-ctx",
            "65536",
        ]
    )
    report, code = await handle_validate_transition(args)
    assert code == 0, report.schema_status.model_dump()
    assert report.schema_status.valid is True
