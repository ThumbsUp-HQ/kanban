# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-720 / SEC-AGENT-006 runtime DNS pinning & SSRF defense."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar, cast
from unittest.mock import AsyncMock

import httpx
import openai
import pytest
from google.auth.credentials import Credentials
from pydantic import BaseModel, HttpUrl, SecretStr

from agent.cli_report import ExitCode
from agent.providers.base import (
    ChatMessage,
    ChatTurnRequest,
    CompletionRequest,
    EmbedBatchRequest,
    StructuredRequest,
    ToolCallRequest,
    ToolDefinition,
)
from agent.providers.errors import EgressDenied, ProviderPolicyError
from agent.providers.gemini import GeminiProvider, GeminiSettings
from agent.providers.net_guard import (
    LOCAL_AND_PRIVATE_CIDRS,
    EgressPolicy,
    PinnedEgressTransport,
    build_pinned_transport,
    resolve_and_pin,
    resolve_and_pin_egress,
    unwrap_provider_error,
)
from agent.providers.openai_provider import (
    OpenAIProvider,
    OpenAISettings,
    _validate_openai_base_url,
)
from agent.testing.fixtures import Cassette, FixtureLLMProvider
from agent.validation.service import AgentValidationService, _default_build_provider
from database.tests.conftest import bootstrap_workspace_admin
from kanban.ai_config.net_guard import EgressDeniedError
from kanban.ai_config.service import AIProviderConfigService
from kanban.security.envelope import StaticKekProvider

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from ipaddress import IPv4Network, IPv6Network

    from sqlalchemy.ext.asyncio import AsyncSession


class _StructuredAnswer(BaseModel):
    verdict: str


class _EchoToolArgs(BaseModel):
    echo_nonce: str


class _StaticCredentials(Credentials):
    """Minimal credential stub for Vertex AI client instantiation."""

    def __init__(self) -> None:
        super().__init__()  # type: ignore[no-untyped-call]
        self.token = "test-vertex-token"

    def refresh(self, request: object) -> None:
        _ = request
        self.token = "test-vertex-token"

    @property
    def valid(self) -> bool:
        return True


def _resolver_for(
    mapping: dict[str, list[str]] | Callable[[str, int], list[str]],
) -> tuple[Callable[[str, int], Any], list[tuple[str, int]]]:
    calls: list[tuple[str, int]] = []

    async def _resolve(host: str, port: int) -> list[str]:
        calls.append((host, port))
        if callable(mapping):
            return mapping(host, port)
        return mapping.get(host, [])

    return _resolve, calls


def _openai_chat_json(text: str = "ok") -> dict[str, Any]:
    return {
        "id": "chatcmpl-sec-006",
        "object": "chat.completion",
        "created": 1700000000,
        "model": "gpt-4o-mini",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    }


def _openai_tool_sse(nonce: str = "canary-nonce") -> bytes:
    chunk = {
        "id": "chatcmpl-tool",
        "object": "chat.completion.chunk",
        "created": 1700000000,
        "model": "gpt-4o-mini",
        "choices": [
            {
                "index": 0,
                "delta": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_canary_1",
                            "type": "function",
                            "function": {
                                "name": "kanban_validation_ping",
                                "arguments": json.dumps(
                                    {"echo_nonce": nonce, "probe_status": "ready"}
                                ),
                            },
                        }
                    ],
                },
                "finish_reason": None,
            }
        ],
    }
    return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()


def _gemini_text_json(text: str = "ok") -> dict[str, Any]:
    return {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"text": text}]},
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2},
    }


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_006_positive_openai_pinned_ip_host_and_sni() -> None:
    """OpenAIProvider resolves and pins public IP while preserving Host header and TLS SNI."""
    seen_requests: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(200, json=_openai_chat_json("pinned-ok"))

    resolver, resolve_calls = _resolver_for({"api.openai.com": ["93.184.216.34"]})
    settings = OpenAISettings(
        api_key=SecretStr("sk-sec006-test"),
        base_url=HttpUrl("https://api.openai.com:8443/v1"),
        model_allowlist=("gpt-4o-mini",),
    )
    provider = OpenAIProvider(
        settings,
        transport=httpx.MockTransport(_handler),
        resolver=resolver,
    )

    resp = await provider.chat_turn(
        ChatTurnRequest(
            model="gpt-4o-mini",
            messages=(ChatMessage(role="user", content="hello"),),
        )
    )
    assert resp.message.content == "pinned-ok"
    assert resolve_calls == [("api.openai.com", 8443)]
    assert len(seen_requests) == 1
    forwarded = seen_requests[0]
    assert forwarded.url.host == "93.184.216.34"
    assert forwarded.url.port == 8443
    assert forwarded.headers["host"] == "api.openai.com:8443"
    assert forwarded.extensions["sni_hostname"] == "api.openai.com"


@pytest.mark.asyncio
async def test_sec_agent_006_positive_gemini_pinned_ip_across_methods() -> None:
    """GeminiProvider pins DNS on chat_turn, stream, structured, embed, and health_probe."""
    seen_requests: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        path = request.url.path
        if "embedContent" in path or "batchEmbedContents" in path:
            return httpx.Response(200, json={"embedding": {"values": [0.1, 0.2]}})
        if path.endswith("/models/gemini-2.5-flash") and request.method == "GET":
            return httpx.Response(200, json={"name": "models/gemini-2.5-flash"})
        if "streamGenerateContent" in path:
            body = json.dumps(_gemini_text_json('{"verdict": "ok"}'))
            return httpx.Response(
                200,
                content=f"data: {body}\n\n".encode(),
                headers={"content-type": "text/event-stream"},
            )
        if "verdict" in request.content.decode("utf-8", errors="ignore"):
            return httpx.Response(200, json=_gemini_text_json('{"verdict": "ready"}'))
        return httpx.Response(200, json=_gemini_text_json("gemini-ok"))

    resolver, resolve_calls = _resolver_for({"custom.gemini.example": ["2001:db8::42"]})
    settings = GeminiSettings(
        mode="ai_studio_paid",
        api_key=SecretStr("test-gemini-key"),
        base_url=HttpUrl("https://custom.gemini.example"),
        model_allowlist=("gemini-2.5-flash", "text-embedding-004"),
    )
    provider = GeminiProvider(
        settings,
        transport=httpx.MockTransport(_handler),
        resolver=resolver,
    )

    chat_res = await provider.chat_turn(
        ChatTurnRequest(
            model="gemini-2.5-flash",
            messages=(ChatMessage(role="user", content="hi"),),
        )
    )
    assert chat_res.message.content == "gemini-ok"

    struct_res = await provider.generate_structured(
        StructuredRequest(
            model="gemini-2.5-flash",
            prompt="Return verdict JSON",
            response_model=_StructuredAnswer,
        )
    )
    assert struct_res.parsed.verdict == "ready"

    chunks = [
        chunk.delta
        async for chunk in provider.stream_complete(
            CompletionRequest(model="gemini-2.5-flash", prompt="stream please")
        )
    ]
    assert chunks

    health = await provider.health_probe()
    assert health.ok is True

    assert len(resolve_calls) >= 4
    for req in seen_requests:
        assert req.url.host == "2001:db8::42"
        assert req.headers["host"] == "custom.gemini.example"
        assert req.extensions["sni_hostname"] == "custom.gemini.example"


@pytest.mark.asyncio
async def test_sec_agent_006_positive_http_local_and_fixture_non_regression() -> None:
    """Plain HTTP local endpoint skips sni_hostname; FixtureLLMProvider works offline."""
    captured: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"ok": True})

    resolver, _ = _resolver_for({"vllm.local": ["192.168.10.25"]})
    transport = PinnedEgressTransport(
        inner_transport=httpx.MockTransport(_handler),
        allowed_cidrs=LOCAL_AND_PRIVATE_CIDRS,
        allow_private_ips=True,
        resolver=resolver,
    )
    async with httpx.AsyncClient(transport=transport) as client:
        res = await client.get("http://vllm.local:8000/v1/models")
        assert res.status_code == 200

    assert len(captured) == 1
    assert captured[0].url.host == "192.168.10.25"
    assert captured[0].headers["host"] == "vllm.local:8000"
    assert "sni_hostname" not in captured[0].extensions

    cas = Cassette.model_validate(
        {
            "cassette_version": 1,
            "matcher": {},
            "tool_script": [
                {
                    "call": {
                        "tool": "kanban_validation_ping",
                        "args": {"echo_nonce": "ok", "probe_status": "ready"},
                    }
                }
            ],
        }
    )
    fixture = FixtureLLMProvider(cas)
    probe = await fixture.probe_tool_call(
        ToolCallRequest(
            model="fixture-model",
            prompt="ping",
            tools=(
                ToolDefinition(
                    name="kanban_validation_ping",
                    description="ping",
                    parameters=_EchoToolArgs.model_json_schema(),
                ),
            ),
        )
    )
    assert probe.tool_calls[0].name == "kanban_validation_ping"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-AGENT-006 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_006_openai_and_gemini_dns_rebinding_blocked() -> None:
    """DNS rebinding between request 1 and request 2 fails closed with zero inner calls."""
    oa_phase = 0

    def _oa_dns(_host: str, _port: int) -> list[str]:
        nonlocal oa_phase
        oa_phase += 1
        return ["93.184.216.34"] if oa_phase == 1 else ["169.254.169.254"]

    oa_inner_hits = 0

    def _oa_handler(request: httpx.Request) -> httpx.Response:
        nonlocal oa_inner_hits
        _ = request
        oa_inner_hits += 1
        return httpx.Response(200, json=_openai_chat_json("turn-1"))

    oa_resolver, _ = _resolver_for(_oa_dns)
    oa_provider = OpenAIProvider(
        OpenAISettings(
            api_key=SecretStr("sk-rebind"),
            base_url=HttpUrl("https://rebind.attacker.example/v1"),
            model_allowlist=("gpt-4o-mini",),
        ),
        transport=httpx.MockTransport(_oa_handler),
        resolver=oa_resolver,
    )
    req = ChatTurnRequest(model="gpt-4o-mini", messages=(ChatMessage(role="user", content="1"),))
    assert (await oa_provider.chat_turn(req)).message.content == "turn-1"
    with pytest.raises(EgressDenied) as oa_exc:
        await oa_provider.chat_turn(req)
    assert oa_exc.value.code == "OLLAMA_METADATA_DENIED"
    assert oa_inner_hits == 1

    gem_phase = 0

    def _gem_dns(_host: str, _port: int) -> list[str]:
        nonlocal gem_phase
        gem_phase += 1
        return ["142.250.80.10"] if gem_phase == 1 else ["127.0.0.1"]

    gem_inner_hits = 0

    def _gem_handler(request: httpx.Request) -> httpx.Response:
        nonlocal gem_inner_hits
        _ = request
        gem_inner_hits += 1
        return httpx.Response(200, json=_gemini_text_json("turn-1"))

    gem_resolver, _ = _resolver_for(_gem_dns)
    gem_provider = GeminiProvider(
        GeminiSettings(
            mode="ai_studio_paid",
            api_key=SecretStr("gem-rebind"),
            base_url=HttpUrl("https://rebind-gem.attacker.example"),
            model_allowlist=("gemini-2.5-flash",),
        ),
        transport=httpx.MockTransport(_gem_handler),
        resolver=gem_resolver,
    )
    gem_req = ChatTurnRequest(
        model="gemini-2.5-flash", messages=(ChatMessage(role="user", content="1"),)
    )
    assert (await gem_provider.chat_turn(gem_req)).message.content == "turn-1"
    with pytest.raises(EgressDenied) as gem_exc:
        await gem_provider.chat_turn(gem_req)
    assert gem_exc.value.code == "SSRF_BLOCKED"
    assert gem_inner_hits == 1


class _FakeResult:
    def __init__(self, *, value: object) -> None:
        self._value = value

    def scalar_one_or_none(self) -> object:
        return self._value


class _FakeValidationSession:
    def __init__(self, cfg: object) -> None:
        self._cfg = cfg

    async def execute(self, stmt: object) -> _FakeResult:
        if "workspace_settings" in str(stmt):
            return _FakeResult(value=False)
        return _FakeResult(value=self._cfg)


class _FakeBudgetEnforcer:
    released: ClassVar[list[object]] = []

    def __init__(self, session: object) -> None:
        _ = session

    async def reserve(self, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(reserved_ledger_ids=(uuid.uuid4(),))

    async def release(self, reservation: object) -> None:
        self.released.append(reservation)


@pytest.mark.asyncio
async def test_sec_agent_006_validation_service_phase1_to_phase2_rebinding_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AgentValidationService rejects Phase 2 DNS rebinding even after Phase 1 passes."""
    dns_step = 0

    def _rebind_dns(host: str, port: int) -> list[str]:
        _ = host, port
        nonlocal dns_step
        dns_step += 1
        return ["93.184.216.34"] if dns_step == 1 else ["fd00:ec2::254"]

    resolver, resolve_calls = _resolver_for(_rebind_dns)

    cfg = SimpleNamespace(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        project_id=None,
        provider_kind="openai",
        display_name="Rebind OpenAI",
        base_url="https://rebind.validation.example/v1",
        model_allowlist=["gpt-4o-mini"],
        residency_tier="openai-zdr-us",
        timeout_s=10,
        max_context_tokens=None,
        settings_json={},
        dek_kid="kid-test",
        wrapped_api_key=b"wrapped",
    )
    agent_def = SimpleNamespace(
        id=uuid.uuid4(),
        workspace_id=cfg.workspace_id,
        project_id=None,
        principal_id=uuid.uuid4(),
        slug="rebind-canary",
        harness_kind="in_app_sdk",
        provider_kind="openai",
        model_id="gpt-4o-mini",
        system_instructions_md="ping",
        mcp_servers_json={},
        cli_binary_allowlist_id=None,
        cli_command=None,
        cli_args_json=[],
        remote_runner_id=None,
        remote_runner_pool_slug=None,
        timeout_ms=5000,
    )

    @contextlib.asynccontextmanager
    async def _session_opener() -> AsyncIterator[_FakeValidationSession]:
        yield _FakeValidationSession(cfg)

    _FakeBudgetEnforcer.released = []

    async def _fail_if_network_reached(*_args: object, **_kwargs: object) -> httpx.Response:
        msg = "Underlying HTTP socket must never be reached after DNS rebind"
        raise AssertionError(msg)

    async def _fake_unwrap(self: object, config_id: object) -> bytearray:
        _ = self, config_id
        return bytearray(b"sk-phase2-test")

    monkeypatch.setattr("agent.validation.service.BudgetEnforcer", _FakeBudgetEnforcer)
    monkeypatch.setattr(AIProviderConfigService, "unwrap_api_key", _fake_unwrap)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _fail_if_network_reached)

    service = AgentValidationService(resolver=resolver)
    outcome = await service.validate(
        agent_def,  # type: ignore[arg-type]
        session_opener=_session_opener,  # type: ignore[arg-type]
    )

    assert outcome.valid is False
    assert outcome.status == "policy_violation"
    assert outcome.error_code == "OLLAMA_METADATA_DENIED"
    assert outcome.exit_code == int(ExitCode.SCHEMA_OR_POLICY_VIOLATION)
    assert len(resolve_calls) == 2
    assert len(_FakeBudgetEnforcer.released) == 1


@pytest.mark.asyncio
async def test_sec_agent_006_validation_service_phase1_blocks_private_cloud_dns() -> None:
    """Phase 1 _check_sdk_network_policy rejects private/loopback DNS for cloud endpoints."""
    resolver, _ = _resolver_for({"evil.cloud.example": ["93.184.216.34", "10.20.30.40"]})
    service = AgentValidationService(resolver=resolver)
    cfg = SimpleNamespace(
        provider_kind="gemini",
        base_url="https://evil.cloud.example",
        settings_json={},
    )
    outcome = await service._check_sdk_network_policy(  # noqa: SLF001
        cfg,  # type: ignore[arg-type]
        air_gap_active=False,
        rendered_ctx="ctx",
    )
    assert outcome is not None
    assert outcome.status == "policy_violation"
    assert outcome.error_code == "SSRF_BLOCKED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bad_ips", "expected_code"),
    [
        (["93.184.216.34", "127.0.0.1"], "SSRF_BLOCKED"),
        (["93.184.216.34", "10.0.0.1"], "SSRF_BLOCKED"),
        (["93.184.216.34", "192.168.1.1"], "SSRF_BLOCKED"),
        (["93.184.216.34", "::ffff:127.0.0.1"], "SSRF_BLOCKED"),
        (["93.184.216.34", "169.254.169.254"], "OLLAMA_METADATA_DENIED"),
        (["fd00:ec2::254"], "OLLAMA_METADATA_DENIED"),
        ([], "OLLAMA_CIDR_DENIED"),
    ],
)
async def test_sec_agent_006_multi_record_and_metadata_dns_blocked(
    bad_ips: list[str],
    expected_code: str,
) -> None:
    """Any denied or private IP across multi-record DNS answers aborts before connect."""
    resolver, _ = _resolver_for({"multi.attacker.example": bad_ips})
    with pytest.raises(EgressDenied) as exc_info:
        await resolve_and_pin_egress(
            "multi.attacker.example",
            443,
            allow_private_ips=False,
            resolver=resolver,
        )
    assert exc_info.value.code == expected_code


@pytest.mark.asyncio
async def test_sec_agent_006_gemini_all_methods_reject_metadata_base_url() -> None:
    """Every GeminiProvider RPC enforces _check_custom_base_url against metadata targets."""
    settings = GeminiSettings(
        mode="ai_studio_paid",
        api_key=SecretStr("test-key"),
        base_url=HttpUrl("http://169.254.169.254/"),
        model_allowlist=("gemini-2.5-flash", "text-embedding-004"),
    )
    provider = GeminiProvider(
        settings,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    )

    with pytest.raises(ProviderPolicyError) as err_stream:
        async for _chunk in provider.stream_complete(
            CompletionRequest(model="gemini-2.5-flash", prompt="x")
        ):
            pass
    assert err_stream.value.code == "BASE_URL_DENIED"

    with pytest.raises(ProviderPolicyError) as err_struct:
        await provider.generate_structured(
            StructuredRequest(
                model="gemini-2.5-flash", prompt="x", response_model=_StructuredAnswer
            )
        )
    assert err_struct.value.code == "BASE_URL_DENIED"

    with pytest.raises(ProviderPolicyError) as err_embed:
        await provider.embed_batch(EmbedBatchRequest(model="text-embedding-004", inputs=("a",)))
    assert err_embed.value.code == "BASE_URL_DENIED"

    health = await provider.health_probe()
    assert health.ok is False
    assert "denied address" in (health.detail or "")


@pytest.mark.asyncio
async def test_sec_agent_006_transport_host_scheme_and_local_cidr_smuggling() -> None:
    """Rejects bad schemes, userinfo, missing hosts, localhost-on-cloud, and .internal public IP."""
    transport = PinnedEgressTransport(
        inner_transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    )

    for bad_url in (
        "ftp://api.openai.com/file",
        "https://user:pw@api.openai.com/v1",
        "https:///missing-host",
        "https://localhost./v1",
    ):
        req = httpx.Request("GET", bad_url)
        with pytest.raises(EgressDenied) as exc:
            await transport.handle_async_request(req)
        assert exc.value.code == "SSRF_BLOCKED"

    await transport.aclose()

    # Local .internal hostname resolving to public IP under OpenAI local heuristic -> denied
    resolver, _ = _resolver_for({"evil.internal": ["8.8.8.8"]})
    local_oa = OpenAIProvider(
        OpenAISettings(
            api_key=SecretStr("sk-local"),
            base_url=HttpUrl("http://evil.internal:8000/v1"),
            base_url_kind="vllm",
            model_allowlist=("m",),
        ),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=_openai_chat_json())),
        resolver=resolver,
    )
    with pytest.raises(EgressDenied) as exc_local:
        await local_oa.chat_turn(
            ChatTurnRequest(model="m", messages=(ChatMessage(role="user", content="hi"),))
        )
    assert exc_local.value.code == "OLLAMA_CIDR_DENIED"


def test_sec_agent_006_runtime_defaults_and_error_unwrapping() -> None:
    """OpenAIProvider & GeminiProvider attach PinnedEgressTransport when transport=None."""
    oa = OpenAIProvider(
        OpenAISettings(api_key=SecretStr("sk-def"), model_allowlist=("gpt-4o-mini",))
    )
    assert isinstance(oa._transport, PinnedEgressTransport)  # noqa: SLF001

    gem = GeminiProvider(
        GeminiSettings(
            mode="vertex",
            vertex_project="proj",
            vertex_location="us-central1",
            model_allowlist=("gemini-2.5-flash",),
        ),
        credentials=_StaticCredentials(),
    )
    async_client = gem._client._api_client._async_httpx_client  # noqa: SLF001
    assert async_client is not None
    assert isinstance(async_client._transport, PinnedEgressTransport)  # noqa: SLF001

    # Direct build_pinned_transport branches
    assert isinstance(
        build_pinned_transport(
            raw_base_url=None,
            transport=oa._transport,  # noqa: SLF001
        ),
        PinnedEgressTransport,
    )
    raw_mock = httpx.MockTransport(lambda _r: httpx.Response(200))
    assert build_pinned_transport(raw_base_url=None, transport=raw_mock) is raw_mock
    forced_public = build_pinned_transport(
        raw_base_url="http://box.local:8000",
        transport=raw_mock,
        policy=EgressPolicy(allow_private_ips=False),
    )
    assert isinstance(forced_public, PinnedEgressTransport)

    # Error unwrapping across cause/context chains and cycles
    sentinel = EgressDenied("blocked", code="SSRF_BLOCKED")
    req = httpx.Request("GET", "https://api.openai.com/v1")
    wrapped = openai.APIConnectionError(request=cast("Any", req))
    wrapped.__cause__ = RuntimeError("mid")
    wrapped.__cause__.__context__ = sentinel
    assert unwrap_provider_error(wrapped) is sentinel

    cycle_a = RuntimeError("a")
    cycle_b = RuntimeError("b")
    cycle_a.__cause__ = cycle_b
    cycle_b.__cause__ = cycle_a
    assert unwrap_provider_error(cycle_a) is None

    # Trailing dot validated identically
    assert _validate_openai_base_url(HttpUrl("http://127.0.0.1.:8000/v1")) is True


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_006_air_gap_local_openai_and_dynamic_resolver_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Air-gap allows local LAN OpenAI in Phase 1 & 2; dynamic prov._resolver works."""
    resolver, _ = _resolver_for({"vllm.internal": ["10.10.0.25"]})
    seen: list[httpx.Request] = []

    async def _fake_inner(self: object, request: httpx.Request) -> httpx.Response:
        _ = self
        seen.append(request)
        raw_body = (await request.aread()).decode("utf-8", errors="ignore")
        body = json.loads(raw_body) if raw_body else {}
        if (
            "chat/completions" in request.url.path
            and body.get("stream") is True
            and body.get("tools")
        ):
            return httpx.Response(
                200,
                content=_openai_tool_sse("nonce-air"),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(200, json=_openai_chat_json("ok"))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _fake_inner)

    cfg = SimpleNamespace(
        provider_kind="openai",
        base_url="http://vllm.internal:8000/v1",
        settings_json={},
        model_allowlist=["gpt-4o-mini"],
        residency_tier="local",
    )
    prov = _default_build_provider(
        cfg,  # type: ignore[arg-type]
        bytearray(b"sk-airgap"),
        5000,
        resolver=resolver,
        air_gap_active=True,
    )
    tool_res = await prov.probe_tool_call(
        ToolCallRequest(
            model="gpt-4o-mini",
            prompt="ping",
            tools=(
                ToolDefinition(
                    name="kanban_validation_ping",
                    description="ping",
                    parameters=_EchoToolArgs.model_json_schema(),
                ),
            ),
        )
    )
    assert tool_res.aborted_early is True
    assert len(seen) == 1
    assert seen[0].url.host == "10.10.0.25"
    assert seen[0].headers["host"] == "vllm.internal:8000"

    # Also validate _default_build_provider with kind='ollama' + resolver
    ollama_cfg = SimpleNamespace(
        provider_kind="ollama",
        base_url="http://ollama.internal:11434",
        settings_json={},
        model_allowlist=["llama3.1"],
        residency_tier="local",
    )
    ollama_prov = _default_build_provider(
        ollama_cfg,  # type: ignore[arg-type]
        None,
        5000,
        resolver=resolver,
    )
    assert getattr(ollama_prov, "_resolver", None) is resolver

    # Dynamic post-init _resolver mutation on OpenAIProvider
    oa_dyn = OpenAIProvider(
        OpenAISettings(
            api_key=SecretStr("sk-dyn"),
            base_url=HttpUrl("https://dyn.openai.example/v1"),
            model_allowlist=("gpt-4o-mini",),
        )
    )
    oa_dyn._resolver = AsyncMock(return_value=["198.51.100.7"])  # noqa: SLF001
    dyn_resp = await oa_dyn.chat_turn(
        ChatTurnRequest(model="gpt-4o-mini", messages=(ChatMessage(role="user", content="dyn"),))
    )
    assert dyn_resp.message.content == "ok"
    assert seen[-1].url.host == "198.51.100.7"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_006_concurrent_isolation_and_system_getaddrinfo_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent resolutions never leak observed IPs; system getaddrinfo fallback pins IP."""
    literal_pub = await resolve_and_pin_egress("93.184.216.34", 443, allow_private_ips=False)
    assert literal_pub == ipaddress.IPv4Address("93.184.216.34")

    with pytest.raises(EgressDenied) as err_empty:
        await resolve_and_pin_egress("   ", 443)
    assert err_empty.value.code == "SSRF_BLOCKED"

    # Mock OS loop.getaddrinfo to verify system-resolver branch hermetically
    async def _fake_getaddrinfo(_self: object, host: str, port: int) -> list[tuple[Any, ...]]:
        _ = port
        if host == "safe.system.example":
            return [(2, 1, 6, "", ("93.184.216.34", 443))]
        return [(2, 1, 6, "", ("127.0.0.1", 443))]

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", _fake_getaddrinfo.__get__(loop, type(loop)))

    safe_task = resolve_and_pin_egress("safe.system.example", 443, allow_private_ips=False)
    bad_task = resolve_and_pin_egress("bad.system.example", 443, allow_private_ips=False)
    res_safe, res_bad = await asyncio.gather(safe_task, bad_task, return_exceptions=True)

    assert res_safe == ipaddress.IPv4Address("93.184.216.34")
    assert isinstance(res_bad, EgressDenied)
    assert res_bad.code == "SSRF_BLOCKED"

    # Verify resolve_and_pin wrapper error mapping when EgressDeniedError is raised
    allowed: tuple[IPv4Network | IPv6Network, ...] = tuple(LOCAL_AND_PRIVATE_CIDRS)
    with pytest.raises(EgressDenied) as err_meta:
        await resolve_and_pin("169.254.169.254", 80, allowed)
    assert err_meta.value.code == "OLLAMA_METADATA_DENIED"
    assert isinstance(EgressDeniedError("x"), Exception)


@pytest.mark.asyncio
async def test_sec_agent_006_pg_rls_validation_rebinding_and_budget_release(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real PG SAVEPOINT-isolated kanban_app FORCE RLS aborts Phase 2 rebind without leak."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    kek = StaticKekProvider({"kek-006": b"k" * 32}, current="kek-006")
    cfg_svc = AIProviderConfigService(db_session, kek_provider=kek)
    cfg = await cfg_svc.create_config(
        ws_id,
        "openai",
        "PG Rebind OpenAI",
        ["gpt-4o-mini"],
        residency_tier="openai-zdr-us",
        base_url="https://rebind.pg.example/v1",
        api_key="sk-pg-secret-key-999",
        air_gap_mode=False,
    )

    dns_calls = 0

    async def _rebind_pg(host: str, port: int) -> list[str]:
        _ = host, port
        nonlocal dns_calls
        dns_calls += 1
        return ["93.184.216.34"] if dns_calls == 1 else ["127.0.0.1"]

    async def _fail_if_network_reached(*_args: object, **_kwargs: object) -> httpx.Response:
        msg = "Underlying HTTP socket must never open on Phase 2 DNS rebind"
        raise AssertionError(msg)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _fail_if_network_reached)

    @contextlib.asynccontextmanager
    async def _opener() -> AsyncIterator[AsyncSession]:
        yield db_session

    agent_def = SimpleNamespace(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=None,
        principal_id=uuid.uuid4(),
        slug="pg-rebind-agent",
        harness_kind="in_app_sdk",
        provider_kind="openai",
        model_id="gpt-4o-mini",
        system_instructions_md="ping",
        mcp_servers_json={},
        cli_binary_allowlist_id=None,
        cli_command=None,
        cli_args_json=[],
        remote_runner_id=None,
        remote_runner_pool_slug=None,
        timeout_ms=5000,
    )
    service = AgentValidationService(resolver=_rebind_pg, kek_provider=kek)
    outcome = await service.validate(
        agent_def,  # type: ignore[arg-type]
        session_opener=_opener,
    )
    assert cfg.id is not None
    assert outcome.valid is False
    assert outcome.status == "policy_violation"
    assert outcome.error_code == "SSRF_BLOCKED"
    assert "sk-pg-secret-key-999" not in outcome.report_text
    assert dns_calls == 2


@pytest.mark.asyncio
async def test_sec_agent_006_validation_cli_remote_and_provider_probe_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover validation cli_pipe/remote_runner policies."""
    from agent.validation.canary import CanaryProbeOutcome, CanaryValidationResult  # noqa: PLC0415

    # 1. Validation cli_pipe policy rejection & remote_runner offline / online parity
    ws_id = uuid.uuid4()
    bad_cli_ag = SimpleNamespace(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=None,
        principal_id=uuid.uuid4(),
        slug="bad-cli",
        harness_kind="cli_pipe",
        provider_kind=None,
        model_id=None,
        system_instructions_md="ping",
        mcp_servers_json={},
        cli_binary_allowlist_id="unknown-binary",
        cli_command=None,
        cli_args_json=[],
        remote_runner_id=None,
        remote_runner_pool_slug=None,
        timeout_ms=5000,
    )

    @contextlib.asynccontextmanager
    async def _noop_opener() -> AsyncIterator[_FakeValidationSession]:
        yield _FakeValidationSession(None)

    svc = AgentValidationService()
    cli_out = await svc.validate(
        bad_cli_ag,  # type: ignore[arg-type]
        session_opener=_noop_opener,  # type: ignore[arg-type]
    )
    assert cli_out.status == "policy_violation"

    class _FakeHub:
        def __init__(self, runners: list[object]) -> None:
            self._runners = runners

        def evict_stale_runners(self) -> None:
            return None

        def get_pool_runners(self, _ws: object, _pool: str) -> list[object]:
            return self._runners

    remote_ag = SimpleNamespace(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=None,
        principal_id=uuid.uuid4(),
        slug="remote-ag",
        harness_kind="remote_runner",
        provider_kind=None,
        model_id=None,
        system_instructions_md="ping",
        mcp_servers_json={},
        cli_binary_allowlist_id=None,
        cli_command=None,
        cli_args_json=[],
        remote_runner_id=None,
        remote_runner_pool_slug="pool-a",
        timeout_ms=5000,
    )
    svc_offline = AgentValidationService(runner_hub=_FakeHub([]))  # type: ignore[arg-type]
    off_out = await svc_offline.validate(
        remote_ag,  # type: ignore[arg-type]
        session_opener=_noop_opener,  # type: ignore[arg-type]
    )
    assert off_out.error_code == "RUNNER_OFFLINE"

    async def _fake_remote_probe(**_kwargs: object) -> CanaryProbeOutcome:
        return CanaryProbeOutcome(
            tool_calls=(),
            aborted_early=True,
            ttft_ms=1.0,
            total_latency_ms=2.0,
            prompt_tokens=3,
            completion_tokens=1,
            prompt_scrubbed="ok",
            validation=CanaryValidationResult(valid=True),
        )

    monkeypatch.setattr(
        "agent.validation.service.run_remote_runner_canary_probe", _fake_remote_probe
    )
    svc_online = AgentValidationService(
        runner_hub=_FakeHub([SimpleNamespace(id="runner-1")]),  # type: ignore[arg-type]
        remote_harness_factory=lambda _h, _a, _t: SimpleNamespace(),  # type: ignore[arg-type,return-value]
    )
    on_out = await svc_online.validate(
        remote_ag,  # type: ignore[arg-type]
        session_opener=_noop_opener,  # type: ignore[arg-type]
    )
    assert on_out.valid is True


@pytest.mark.asyncio
async def test_sec_agent_006_gemini_vertex_express_and_probe_edges() -> None:
    """Cover Gemini vertex_express validation and probe_tool_call edge paths."""
    from pydantic import ValidationError  # noqa: PLC0415

    from agent.providers.errors import ProviderProtocolError  # noqa: PLC0415

    for bad_express in (
        {"mode": "vertex_express", "model_allowlist": ("gemini-2.5-flash",)},
        {
            "mode": "vertex_express",
            "api_key": "AQ.k",
            "vertex_project": "proj",
            "model_allowlist": ("gemini-2.5-flash",),
        },
        {
            "mode": "vertex_express",
            "api_key": "AQ.k",
            "vertex_location": "mars-west1",
            "model_allowlist": ("gemini-2.5-flash",),
        },
    ):
        with pytest.raises(ValidationError):
            GeminiSettings.model_validate(bad_express)

    gem_resolver, _ = _resolver_for({"us-central1-aiplatform.googleapis.com": ["142.250.80.20"]})
    gem_mode = "ok"

    def _gem_probe_handler(request: httpx.Request) -> httpx.Response:
        _ = request
        payload: dict[str, Any]
        if gem_mode == "too_many":
            parts = [
                {"functionCall": {"name": "kanban_validation_ping", "args": {"echo_nonce": str(i)}}}
                for i in range(9)
            ]
            payload = {"candidates": [{"content": {"role": "model", "parts": parts}}]}
        elif gem_mode == "too_big":
            parts = [
                {
                    "functionCall": {
                        "name": "kanban_validation_ping",
                        "args": {"echo_nonce": "x" * 70_000},
                    }
                }
            ]
            payload = {"candidates": [{"content": {"role": "model", "parts": parts}}]}
        elif gem_mode == "unsupported":
            return httpx.Response(
                400,
                json={"error": {"code": 400, "message": "Function calling unsupported"}},
            )
        else:
            parts = [
                {
                    "functionCall": {
                        "name": "kanban_validation_ping",
                        "args": {"echo_nonce": "e1"},
                    }
                }
            ]
            payload = {
                "candidates": [
                    {"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}
                ],
                "usageMetadata": {"promptTokenCount": 2, "candidatesTokenCount": 1},
            }
        return httpx.Response(
            200,
            content=f"data: {json.dumps(payload)}\n\n".encode(),
            headers={"content-type": "text/event-stream"},
        )

    gem_exp = GeminiProvider(
        GeminiSettings(
            mode="vertex_express",
            api_key=SecretStr("AQ.testkey"),
            vertex_location="us-central1",
            model_allowlist=("gemini-2.5-flash",),
        ),
        transport=httpx.MockTransport(_gem_probe_handler),
        resolver=gem_resolver,
    )
    tool_req = ToolCallRequest(
        model="gemini-2.5-flash",
        prompt="ping",
        tools=(
            ToolDefinition(
                name="kanban_validation_ping",
                description="ping",
                parameters=_EchoToolArgs.model_json_schema(),
            ),
        ),
    )
    ok_gem_probe = await gem_exp.probe_tool_call(tool_req)
    assert ok_gem_probe.aborted_early is True
    gem_mode = "too_many"
    with pytest.raises(ProviderProtocolError, match="TOO_MANY_TOOL_CALLS"):
        await gem_exp.probe_tool_call(tool_req)
    gem_mode = "too_big"
    with pytest.raises(ProviderProtocolError, match="TOOL_ARGS_TOO_LARGE"):
        await gem_exp.probe_tool_call(tool_req)
    gem_mode = "unsupported"
    with pytest.raises(ProviderPolicyError, match="TOOL_CALLING_UNSUPPORTED"):
        await gem_exp.probe_tool_call(tool_req)


@pytest.mark.asyncio
async def test_sec_agent_006_openai_llamacpp_and_probe_edges() -> None:
    """Cover OpenAI llamacpp /props and probe_tool_call edge paths under pinned DNS."""
    from agent.providers.errors import ProviderProtocolError, ProviderRefusal  # noqa: PLC0415

    oa_resolver, _ = _resolver_for(
        {"llama.local": ["10.20.0.5"], "api.openai.com": ["93.184.216.34"]}
    )
    llama_oa = OpenAIProvider(
        OpenAISettings(
            api_key=SecretStr("sk-llama"),
            base_url=HttpUrl("http://llama.local:8080/v1"),
            base_url_kind="llamacpp",
            model_allowlist=("local-gguf",),
        ),
        transport=httpx.MockTransport(
            lambda req: (
                httpx.Response(200, json={"default_generation_settings": {"n_ctx": 8192}})
                if req.url.path.endswith("/props")
                else httpx.Response(404)
            )
        ),
        resolver=oa_resolver,
    )
    prof = await llama_oa.resolve_context_profile("local-gguf")
    assert prof.effective_ctx_tokens == 8192

    oa_mode = "refusal"

    def _oa_edge_handler(request: httpx.Request) -> httpx.Response:
        _ = request
        if oa_mode == "refusal":
            chunk = {
                "id": "1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "gpt-4o-mini",
                "choices": [{"index": 0, "delta": {"refusal": "no"}, "finish_reason": None}],
            }
        elif oa_mode == "too_big":
            chunk = {
                "id": "1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "c1",
                                    "function": {
                                        "name": "kanban_validation_ping",
                                        "arguments": "x" * 70_000,
                                    },
                                }
                            ]
                        },
                        "finish_reason": None,
                    }
                ],
            }
        elif oa_mode == "unsupported":
            return httpx.Response(400, json={"error": {"message": "tool calling unsupported"}})
        else:
            chunk = {
                "id": "1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "c1",
                                    "function": {
                                        "name": "kanban_validation_ping",
                                        "arguments": '{"echo_nonce":',
                                    },
                                }
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        return httpx.Response(
            200,
            content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(),
            headers={"content-type": "text/event-stream"},
        )

    edge_oa = OpenAIProvider(
        OpenAISettings(api_key=SecretStr("sk-edge"), model_allowlist=("gpt-4o-mini",)),
        transport=httpx.MockTransport(_oa_edge_handler),
        resolver=oa_resolver,
    )
    oa_tool_req = ToolCallRequest(
        model="gpt-4o-mini",
        prompt="ping",
        tools=(
            ToolDefinition(
                name="kanban_validation_ping",
                description="ping",
                parameters=_EchoToolArgs.model_json_schema(),
            ),
        ),
    )
    with pytest.raises(ProviderRefusal):
        await edge_oa.probe_tool_call(oa_tool_req)
    oa_mode = "too_big"
    with pytest.raises(ProviderProtocolError, match="TOOL_ARGS_TOO_LARGE"):
        await edge_oa.probe_tool_call(oa_tool_req)
    oa_mode = "unsupported"
    with pytest.raises(ProviderPolicyError, match="TOOL_CALLING_UNSUPPORTED"):
        await edge_oa.probe_tool_call(oa_tool_req)
    oa_mode = "finish_tc"
    with pytest.raises(ProviderProtocolError):
        await edge_oa.probe_tool_call(oa_tool_req)


@pytest.mark.asyncio
async def test_sec_agent_006_openai_settings_openwebui_and_tool_delta_edges() -> None:
    """Cover OpenAISettings IP rejection, OpenWebUI probe, and tool delta boundary cases."""
    from pydantic import ValidationError  # noqa: PLC0415

    for bad_cfg in (
        {"base_url": "http://169.254.169.254/v1", "api_key": "sk-x", "model_allowlist": ("m",)},
        {"base_url": "http://8.8.8.8/v1", "api_key": "sk-x", "model_allowlist": ("m",)},
        {"base_url": "https://api.openai.com/v1", "model_allowlist": ("m",)},
    ):
        with pytest.raises(ValidationError):
            OpenAISettings.model_validate(bad_cfg)

    owui_resolver, _ = _resolver_for({"owui.local": ["10.30.0.5"]})

    def _owui_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/api/v1/models"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "ow-model",
                            "ollama": {"details": {"parameter_size": "8B"}},
                            "info": {"params": {"num_ctx": 16384}},
                        }
                    ]
                },
            )
        if path.endswith("/ollama/api/ps"):
            return httpx.Response(200, json={"models": [{"name": "ow-model", "size_vram": 100}]})
        if path.endswith("/ollama/api/show"):
            return httpx.Response(
                200,
                json={"model_info": {"llama.context_length": 32768}, "capabilities": ["tools"]},
            )
        return httpx.Response(404)

    owui = OpenAIProvider(
        OpenAISettings(
            api_key=SecretStr("sk-owui"),
            base_url=HttpUrl("http://owui.local:3000"),
            base_url_kind="openwebui",
            model_allowlist=("ow-model",),
        ),
        transport=httpx.MockTransport(_owui_handler),
        resolver=owui_resolver,
    )
    prof_capped = await owui.resolve_context_profile("ow-model", user_cap=8192)
    assert prof_capped.effective_ctx_tokens == 8192
    prof_full = await owui.resolve_context_profile("ow-model")
    assert prof_full.effective_ctx_tokens == 16384


@pytest.mark.asyncio
async def test_sec_agent_006_openai_openwebui_chat_turn_and_probe_fallbacks() -> None:
    """Exercise OpenWebUI cache-miss chat_turn, probe failure fallbacks, and user_cap checks."""
    owui_resolver, _ = _resolver_for({"owui.local": ["10.30.0.5"]})

    def _owui_chat_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/api/v1/models"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "ow-model",
                            "ollama": {"details": {"parameter_size": "8B"}},
                            "info": {"params": {"num_ctx": 16384}},
                        }
                    ]
                },
            )
        if path.endswith("/ollama/api/ps"):
            return httpx.Response(200, json={"models": [{"name": "ow-model", "size_vram": 100}]})
        if path.endswith("/ollama/api/show"):
            return httpx.Response(
                200,
                json={"model_info": {"llama.context_length": 32768}, "capabilities": ["tools"]},
            )
        if path.endswith("/chat/completions"):
            return httpx.Response(200, json=_openai_chat_json("ow-ok"))
        return httpx.Response(404)

    owui_chat = OpenAIProvider(
        OpenAISettings(
            api_key=SecretStr("sk-owui"),
            base_url=HttpUrl("http://owui.local:3000"),
            base_url_kind="openwebui",
            model_allowlist=("ow-model", "small-ow"),
        ),
        transport=httpx.MockTransport(_owui_chat_handler),
        resolver=owui_resolver,
    )
    assert owui_chat.http_client is owui_chat._http_client  # noqa: SLF001
    ow_resp = await owui_chat.chat_turn(
        ChatTurnRequest(model="ow-model", messages=(ChatMessage(role="user", content="hi"),))
    )
    assert ow_resp.message.content == "ow-ok"

    # Probe exception fallback branches (ps/show fail cleanly, 500 ignored) + user_cap ineligible
    def _owui_fail_probe_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/api/v1/models"):
            return httpx.Response(200, json={"data": [{"id": "other-model"}]})
        if path.endswith(("/ollama/api/ps", "/ollama/api/show")):
            msg = "probe fail"
            raise httpx.ConnectError(msg, request=request)
        return httpx.Response(500, text="err")

    owui_fail = OpenAIProvider(
        OpenAISettings(
            api_key=SecretStr("sk-owui"),
            base_url=HttpUrl("http://owui.local:3000"),
            base_url_kind="openwebui",
            model_allowlist=("small-ow",),
            max_context_tokens=2048,
        ),
        transport=httpx.MockTransport(_owui_fail_probe_handler),
        resolver=owui_resolver,
    )
    with pytest.raises(ProviderPolicyError, match="MODEL_INELIGIBLE_FOR_TASK"):
        await owui_fail.chat_turn(
            ChatTurnRequest(
                model="small-ow",
                messages=(ChatMessage(role="user", content="hi"),),
            )
        )


@pytest.mark.asyncio
async def test_sec_agent_006_openai_tool_delta_edges() -> None:
    """Cover non-object tool args & idx=1 break & empty-choices chunk."""
    from agent.providers.errors import ProviderProtocolError  # noqa: PLC0415

    # Non-object tool args & idx=1 break & empty-choices chunk
    def _delta_handler(request: httpx.Request) -> httpx.Response:
        _ = request
        events = [
            {
                "id": "1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "gpt-4o-mini",
                "choices": [],
            },
            {
                "id": "1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "content": "thinking",
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "c0",
                                    "function": {
                                        "name": "kanban_validation_ping",
                                        "arguments": "[]",
                                    },
                                }
                            ],
                        },
                        "finish_reason": None,
                    }
                ],
            },
            {
                "id": "1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 1,
                                    "id": "c1",
                                    "function": {
                                        "name": "kanban_validation_ping",
                                        "arguments": "{}",
                                    },
                                }
                            ]
                        },
                        "finish_reason": None,
                    }
                ],
            },
        ]
        sse = "".join(f"data: {json.dumps(ev)}\n\n" for ev in events) + "data: [DONE]\n\n"
        return httpx.Response(
            200,
            content=sse.encode(),
            headers={"content-type": "text/event-stream"},
        )

    oa_res, _ = _resolver_for({"api.openai.com": ["93.184.216.34"]})
    oa_delta = OpenAIProvider(
        OpenAISettings(api_key=SecretStr("sk-delta"), model_allowlist=("gpt-4o-mini",)),
        transport=httpx.MockTransport(_delta_handler),
        resolver=oa_res,
    )
    with pytest.raises(ProviderProtocolError, match="not an object"):
        await oa_delta.probe_tool_call(
            ToolCallRequest(
                model="gpt-4o-mini",
                prompt="ping",
                tools=(
                    ToolDefinition(
                        name="kanban_validation_ping",
                        description="ping",
                        parameters=_EchoToolArgs.model_json_schema(),
                    ),
                ),
            )
        )
