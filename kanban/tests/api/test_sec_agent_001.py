# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-810 / SEC-AGENT-001 air-gap and CIDR egress hardening."""

from __future__ import annotations

import asyncio
import importlib
import ipaddress
import socket
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic import BaseModel, HttpUrl
from sqlalchemy import select

from database.models.workspace_settings import WorkspaceSettings
from kanban.ai_config.net_guard import (
    LOCAL_AND_PRIVATE_CIDRS,
    EgressDeniedError,
    Resolver,
    enforce_local_private_egress,
    is_local_base_url,
    is_private_lan_hostname,
)
from kanban.tests.security.helpers import create_project

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _mod(name: str) -> Any:  # noqa: ANN401
    """Dynamically load agent modules without violating import-linter layer boundaries."""
    return importlib.import_module(name)


def _resolver_for(*ips: str) -> Resolver:
    """Build deterministic async DNS resolver returning sockaddr tuples for given IPs."""

    async def _resolve(
        _host: str,
        port: int,
    ) -> list[tuple[int, int, int, str, tuple[Any, ...]]]:
        results: list[tuple[int, int, int, str, tuple[Any, ...]]] = []
        for raw_ip in ips:
            addr = ipaddress.ip_address(raw_ip)
            if addr.version == 4:
                results.append(
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", (raw_ip, port)),
                )
            else:
                results.append(
                    (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (raw_ip, port, 0, 0)),
                )
        return results

    return _resolve


def _make_ollama_provider(
    base_url: str,
    calls: list[str],
    *,
    allowed_cidrs: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] | None = None,
    resolver: Resolver | None = None,
) -> Any:  # noqa: ANN401
    ollama_mod = _mod("agent.providers.ollama")
    payload: dict[str, Any] = {
        "base_url": base_url,
        "model_allowlist": ("llama3",),
    }
    if allowed_cidrs is not None:
        payload["allowed_ollama_cidrs"] = allowed_cidrs
    settings = ollama_mod.OllamaSettings.model_validate(payload)

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path.endswith("/api/tags"):
            return httpx.Response(200, json={"models": [{"name": "llama3"}]})
        if request.url.path.endswith("/api/embed"):
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2]]})
        return httpx.Response(
            200,
            json={
                "model": "llama3",
                "response": '{"ok": true}',
                "message": {"role": "assistant", "content": '{"ok": true}'},
                "done": True,
                "prompt_eval_count": 10,
                "eval_count": 5,
            },
        )

    return ollama_mod.OllamaProvider(
        settings,
        transport=httpx.MockTransport(_handler),
        resolver=resolver,
    )


def _make_openai_provider(
    base_url: str,
    calls: list[str],
    *,
    resolver: Resolver | None = None,
    model_allowlist: tuple[str, ...] = ("local-model", "gemini-2.5-flash"),
    response_content: str = "ok",
) -> Any:  # noqa: ANN401
    openai_mod = _mod("agent.providers.openai_provider")
    settings = openai_mod.OpenAISettings(
        base_url=HttpUrl(base_url),
        base_url_kind="vllm",
        api_key="test-key-not-real",
        model_allowlist=model_allowlist,
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "model": model_allowlist[0],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": response_content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    prov = openai_mod.OpenAIProvider(
        settings,
        transport=httpx.MockTransport(_handler),
    )
    if resolver is not None:
        prov._resolver = resolver  # noqa: SLF001
    return prov


def _make_gemini_provider(calls: list[str]) -> Any:  # noqa: ANN401
    gemini_mod = _mod("agent.providers.gemini")
    settings = gemini_mod.GeminiSettings(
        mode="ai_studio_paid",
        api_key="test-gemini-key",
        model_allowlist=("gemini-2.5-flash",),
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"candidates": []})

    return gemini_mod.GeminiProvider(
        settings,
        transport=httpx.MockTransport(_handler),
    )


async def _set_workspace_air_gap(api_env: ApiEnv, *, enabled: bool | None) -> None:
    """Create, update, or delete WorkspaceSettings row for workspace_id."""
    existing = (
        await api_env.seed.execute(
            select(WorkspaceSettings).where(WorkspaceSettings.workspace_id == api_env.workspace_id)
        )
    ).scalar_one_or_none()
    if enabled is None:
        if existing is not None:
            await api_env.seed.delete(existing)
    elif existing is None:
        api_env.seed.add(WorkspaceSettings(workspace_id=api_env.workspace_id, air_gap_mode=enabled))
    else:
        existing.air_gap_mode = enabled
    await api_env.seed.commit()


async def _create_test_sticky(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    *,
    username: str,
    identifier: str,
) -> tuple[httpx.AsyncClient, str]:
    """Seed project + sticky for sticky_promo_ai verification."""
    admin = await make_user(username, workspace_role="WORKSPACE_ADMIN")
    client = as_principal(admin)
    proj_id = await create_project(
        api_env.seed,
        api_env.workspace_id,
        identifier=identifier,
        name=f"SEC-AGENT-001 {identifier}",
        created_by_id=admin.id,
    )
    await api_env.seed.commit()
    create_resp = await client.post(
        f"/api/v1/projects/{proj_id}/stickies",
        json={
            "body_markdown": "# Auth Notes\n- Verify air-gap enforcement\n- Rotate keys",
            "color_token": "amber",
        },
    )
    assert create_resp.status_code == 201
    return client, str(create_resp.json()["id"])


# ---------------------------------------------------------------------------
# 1. Positive Cases: Authorized local/LAN, Fixture offline, & explicit allowlists
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_001_positive_authorized_local_lan_and_fixture() -> None:
    """Positive: Local/LAN Ollama, DNS-verified private OpenAI, and Fixture pass air-gap."""
    ollama_mod = _mod("agent.providers.ollama")
    router_mod = _mod("agent.providers.router")
    base_mod = _mod("agent.providers.base")
    fixtures_mod = _mod("agent.testing.fixtures")

    # Valid syntactic LAN & loopback helpers allow Docker/mDNS hostnames
    assert is_private_lan_hostname("ollama") is True
    assert is_private_lan_hostname("vllm-service") is True
    assert is_private_lan_hostname("vllm_node") is True
    assert is_private_lan_hostname("0xzz") is True
    assert is_private_lan_hostname("inference.local") is True
    assert is_private_lan_hostname("inference.local.") is True
    assert is_private_lan_hostname("localhost.") is True
    assert is_local_base_url("http://ollama.lan:11434") is True
    assert is_local_base_url("http://192.168.1.50:11434") is True

    # IPv4-mapped IPv6 LAN resolves cleanly within LOCAL_AND_PRIVATE_CIDRS
    mapped_v4 = await enforce_local_private_egress(
        "http://ollama.local:11434",
        resolver=_resolver_for("::ffff:192.168.1.50"),
    )
    assert mapped_v4 == ipaddress.ip_address("::ffff:192.168.1.50")

    # Private literal IP auto-populates ONLY private CIDR (no broader grant)
    s_lan = ollama_mod.OllamaSettings.model_validate(
        {"base_url": "http://192.168.1.50:11434", "model_allowlist": ["llama3"]}
    )
    assert s_lan.allowed_ollama_cidrs == (ipaddress.ip_network("192.168.1.50/32"),)

    # DNS-verified enforce_local_private_egress resolves authorized private hostnames cleanly
    resolved_lan = await enforce_local_private_egress(
        "http://ollama.local:11434",
        resolver=_resolver_for("10.10.0.42"),
    )
    assert resolved_lan == ipaddress.ip_address("10.10.0.42")
    assert any(resolved_lan in cidr for cidr in LOCAL_AND_PRIVATE_CIDRS)

    # Local OpenAI & Local Ollama succeed through ProviderRouter in air-gap mode
    openai_calls: list[str] = []
    local_openai = _make_openai_provider(
        "http://vllm.local:8000/v1",
        openai_calls,
        resolver=_resolver_for("192.168.10.20"),
    )
    ollama_calls: list[str] = []
    local_ollama = _make_ollama_provider("http://127.0.0.1:11434", ollama_calls)
    router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [
            router_mod.RouteCandidate(uuid.uuid4(), local_ollama, "local", 0),
            router_mod.RouteCandidate(uuid.uuid4(), local_openai, "local", 1),
        ],
        air_gap_mode=True,
    )
    health = await router.health_probe()
    assert health.ok is True
    assert len(ollama_calls) == 1
    assert len(openai_calls) == 0

    vecs = await router.embed_batch(base_mod.EmbedBatchRequest(model="llama3", inputs=("hi",)))
    assert vecs == [[0.1, 0.2]]

    # Fixture provider succeeds completely offline with air_gap_mode=True
    cas = fixtures_mod.load_cassette("tests/fixtures/ai/router_primary_ok.yaml")
    fixture_prov = fixtures_mod.FixtureLLMProvider([cas])
    fix_router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [router_mod.RouteCandidate(uuid.uuid4(), fixture_prov, "fixture", 0)],
        air_gap_mode=True,
    )
    chunks = [
        c
        async for c in fix_router.stream_complete(
            base_mod.CompletionRequest(model="fixture-echo-v1", prompt="Hello Sparkle")
        )
    ]
    assert len(chunks) >= 1


# ---------------------------------------------------------------------------
# 2. Negative Exploit Cases: SEC-AGENT-001 Bypass Prevention
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_001_negative_ollama_no_auto_whitelist() -> None:
    """Negative: OllamaSettings must NEVER auto-whitelist public or unapproved literal IPs."""
    ollama_mod = _mod("agent.providers.ollama")
    errors_mod = _mod("agent.providers.errors")

    # 1. Public IP with omitted CIDRs stays empty (never auto-whitelists 8.8.8.8/32)
    s_public = ollama_mod.OllamaSettings.model_validate(
        {"base_url": "https://8.8.8.8:11434", "model_allowlist": ["llama3"]}
    )
    assert ipaddress.ip_network("8.8.8.8/32") not in s_public.allowed_ollama_cidrs
    assert s_public.allowed_ollama_cidrs == ()

    transport_calls: list[str] = []
    prov_public = _make_ollama_provider("https://8.8.8.8:11434", transport_calls)
    with pytest.raises(errors_mod.EgressDenied) as exc_pub:
        await prov_public._resolve_target("/api/chat")  # noqa: SLF001
    assert exc_pub.value.code == "OLLAMA_CIDR_DENIED"
    assert transport_calls == []

    # 2. Explicit CIDR allowlist (10.0.0.0/8) must NOT be mutated to append 192.168.1.10/32
    s_restricted = ollama_mod.OllamaSettings(
        base_url=HttpUrl("http://192.168.1.10:11434"),
        allowed_ollama_cidrs=(ipaddress.ip_network("10.0.0.0/8"),),
        model_allowlist=("llama3",),
    )
    assert s_restricted.allowed_ollama_cidrs == (ipaddress.ip_network("10.0.0.0/8"),)

    prov_restricted = _make_ollama_provider(
        "http://192.168.1.10:11434",
        transport_calls,
        allowed_cidrs=(ipaddress.ip_network("10.0.0.0/8"),),
    )
    with pytest.raises(errors_mod.EgressDenied) as exc_priv:
        await prov_restricted._resolve_target("/api/chat")  # noqa: SLF001
    assert exc_priv.value.code == "OLLAMA_CIDR_DENIED"
    assert transport_calls == []

    # 3. Link-local metadata IP & invalid schemes/ports are rejected in validate_settings
    with pytest.raises(ValueError, match=r"metadata|link-local"):
        ollama_mod.OllamaSettings.model_validate(
            {"base_url": "http://169.254.169.254:11434", "model_allowlist": ["llama3"]}
        )
    with pytest.raises(ValueError, match=r"scheme"):
        ollama_mod.OllamaSettings.model_validate(
            {"base_url": "ftp://127.0.0.1:11434", "model_allowlist": ["llama3"]}
        )
    with pytest.raises(ValueError, match=r"port|Port"):
        ollama_mod.OllamaSettings.model_validate(
            {"base_url": "http://ollama.local:99999", "model_allowlist": ["llama3"]}
        )
    with pytest.raises(ValueError, match=r"URL|input"):
        ollama_mod.OllamaSettings.model_validate({"base_url": "", "model_allowlist": ["llama3"]})

    # 4. Malformed wire tool_calls payloads fail safely without bypassing protocol guards
    with pytest.raises(errors_mod.ProviderProtocolError):
        ollama_mod._parse_tool_calls("not-a-list", frozenset({"ping"}))  # noqa: SLF001
    bad_calls = ollama_mod._parse_tool_calls(  # noqa: SLF001
        [{"id": "c1", "function": "not-a-dict"}],
        frozenset({"ping"}),
    )
    assert len(bad_calls) == 1
    assert bad_calls[0].parse_error is not None


@pytest.mark.asyncio
async def test_sec_agent_001_negative_router_tier_spoofing_blocked() -> None:
    """Negative: residency_tier spoofing & .kind tampering NEVER bypass ProviderRouter air-gap."""
    router_mod = _mod("agent.providers.router")
    errors_mod = _mod("agent.providers.errors")
    base_mod = _mod("agent.providers.base")
    fixtures_mod = _mod("agent.testing.fixtures")

    gemini_calls: list[str] = []
    real_gemini = _make_gemini_provider(gemini_calls)
    real_gemini.kind = "ollama"

    openai_calls: list[str] = []
    cloud_openai = _make_openai_provider("https://api.openai.com/v1", openai_calls)
    cloud_openai.kind = "fixture"

    class _UnknownVendorProvider:
        kind = ""

    class _SpoofedCloudOllamaName:
        kind = ""

    gemini_ollama_spoof_cls = type("GeminiOllamaHybridMock", (_SpoofedCloudOllamaName,), {})

    class _CustomOllamaNameMock:
        kind = ""

    class _CustomFixtureNameMock:
        kind = ""

    c_gem = router_mod.RouteCandidate(uuid.uuid4(), real_gemini, "local", 0)
    c_oai = router_mod.RouteCandidate(uuid.uuid4(), cloud_openai, "fixture", 1)
    c_unk = router_mod.RouteCandidate(uuid.uuid4(), _UnknownVendorProvider(), "local", 2)
    c_hyb = router_mod.RouteCandidate(uuid.uuid4(), gemini_ollama_spoof_cls(), "ollama", 3)
    c_oll_name = router_mod.RouteCandidate(uuid.uuid4(), _CustomOllamaNameMock(), "custom", 4)
    c_fix_name = router_mod.RouteCandidate(uuid.uuid4(), _CustomFixtureNameMock(), "custom", 5)

    router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [c_gem, c_oai, c_unk, c_hyb],
        air_gap_mode=True,
    )
    assert router._get_candidate_kind(c_gem) == "gemini"  # noqa: SLF001
    assert router._get_candidate_kind(c_oai) == "openai"  # noqa: SLF001
    assert router._get_candidate_kind(c_unk) == "unknown"  # noqa: SLF001
    assert router._get_candidate_kind(c_hyb) == "gemini"  # noqa: SLF001
    assert router._get_candidate_kind(c_oll_name) == "ollama"  # noqa: SLF001
    assert router._get_candidate_kind(c_fix_name) == "fixture"  # noqa: SLF001

    sync_open_router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [c_gem, c_oll_name, c_fix_name],
        air_gap_mode=False,
    )
    # Failover is strictly locked to the primary candidate's residency tier ("local")
    # regardless of air_gap_mode, preventing cross-residency failover to "custom" candidates.
    assert len(sync_open_router._get_eligible_candidates()) == 1  # noqa: SLF001
    sync_airgap_router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [c_gem, c_oll_name, c_fix_name],
        air_gap_mode=True,
    )
    assert len(sync_airgap_router._get_eligible_candidates()) == 2  # noqa: SLF001

    req = base_mod.CompletionRequest(model="gemini-2.5-flash", prompt="leak")
    with pytest.raises(errors_mod.AllProvidersUnavailable) as exc_info:
        async for _ in router.stream_complete(req):
            pass
    assert exc_info.value.code == "NO_PROVIDER_IN_RESIDENCY_TIER"
    assert gemini_calls == []
    assert openai_calls == []

    # Public 0.0.0.0/0 CIDR on OllamaProvider targeting 8.8.8.8 is still blocked by air-gap
    public_ollama_calls: list[str] = []
    public_ollama = _make_ollama_provider(
        "https://8.8.8.8:11434",
        public_ollama_calls,
        allowed_cidrs=(ipaddress.ip_network("0.0.0.0/0"),),
    )
    cas = fixtures_mod.load_cassette("tests/fixtures/ai/router_primary_ok.yaml")
    fixture_prov = fixtures_mod.FixtureLLMProvider([cas])
    fallback_router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [
            router_mod.RouteCandidate(uuid.uuid4(), public_ollama, "local", 0),
            router_mod.RouteCandidate(uuid.uuid4(), fixture_prov, "fixture", 1),
        ],
        air_gap_mode=True,
    )
    chunks = [
        c
        async for c in fallback_router.stream_complete(
            base_mod.CompletionRequest(model="fixture-echo-v1", prompt="Hello Sparkle")
        )
    ]
    assert len(chunks) >= 1
    assert public_ollama_calls == []


@pytest.mark.asyncio
async def test_sec_agent_001_negative_syntactic_lan_and_dns_rebinding_blocked() -> None:
    """Negative: integer IPs, userinfo smuggling, & .local resolving to public IP are blocked."""
    router_mod = _mod("agent.providers.router")
    errors_mod = _mod("agent.providers.errors")
    base_mod = _mod("agent.providers.base")

    for hostile_host in (
        "",
        ".",
        ".local",
        "evil..local",
        "134744072",
        "2130706433",
        "0x08080808",
        "0o17700000001",
        "0b1111111",
        "2001:db8::1",
        "[2001:db8::1]",
        "ollama.local:8000",
        "bad host.local",
        "api.openai.com",
    ):
        assert is_private_lan_hostname(hostile_host) is False, hostile_host

    for hostile_url in (
        None,
        "",
        "   ",
        "ftp://ollama.local:11434",
        "javascript:alert(1)",
        "http://127.0.0.1@api.openai.com/v1",
        "http://user:pass@ollama.local:11434",
        "http://134744072:8000",
        "http://:8000",
        "http://[::1",
        "https://8.8.8.8:8000",
    ):
        assert is_local_base_url(hostile_url) is False, hostile_url

    for evil_url, resolved_ips in (
        ("http://evil.local:8000/v1", ("8.8.8.8",)),
        ("http://metadata.internal:11434", ("169.254.169.254",)),
        ("http://ollama:11434", ("100.64.0.1",)),
        ("http://rebinder.lan:8000", ("127.0.0.1", "8.8.8.8")),
        ("http://v6rebinder.local:8000", ("::1", "2001:4860:4860::8888")),
    ):
        with pytest.raises(EgressDeniedError) as exc_info:
            await enforce_local_private_egress(
                evil_url,
                resolver=_resolver_for(*resolved_ips),
            )
        assert exc_info.value.code == "AIR_GAP_EGRESS_DENIED"

    openai_calls: list[str] = []
    evil_openai = _make_openai_provider(
        "http://evil.local:8000/v1",
        openai_calls,
        resolver=_resolver_for("8.8.8.8"),
    )
    router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [router_mod.RouteCandidate(uuid.uuid4(), evil_openai, "local", 0)],
        air_gap_mode=True,
    )
    with pytest.raises(errors_mod.AllProvidersUnavailable) as r_exc:
        await router.probe_tool_call(
            base_mod.ToolCallRequest(
                model="local-model",
                prompt="hi",
                tools=(
                    base_mod.ToolDefinition(
                        name="ping",
                        description="ping tool",
                        parameters={"type": "object", "properties": {}},
                    ),
                ),
            )
        )
    assert r_exc.value.code == "NO_PROVIDER_IN_RESIDENCY_TIER"
    assert openai_calls == []


# ---------------------------------------------------------------------------
# 3. DB / API Fail-Closed & Env/Mode Parity Cases
# ---------------------------------------------------------------------------


_CLOUD_STRUCTURED_JSON = (
    '{"schema":"kb-sticky-doc-proposal/v1","proposed_title":"Cloud Title",'
    '"summary_markdown":"Cloud summary.","sections":[{"heading":"Notes","level":2,'
    '"body_markdown":"Verify air-gap enforcement."}],"extracted_action_items":[]}'
)


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_001_sticky_promo_ai_fail_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Negative: sticky_promo_ai fails closed on WS air_gap_mode=True & unset policy."""
    router_mod = _mod("agent.providers.router")
    client, sticky_id = await _create_test_sticky(
        api_env,
        make_user,
        as_principal,
        username="sec001_fc",
        identifier="SC1A",
    )

    transport = getattr(api_env.client, "_transport", None)
    app = getattr(transport, "app", None)
    assert app is not None

    orig_router = getattr(app.state, "provider_router", None)
    orig_air_gap = getattr(app.state, "air_gap_mode", None)
    orig_candidates = getattr(app.state, "sparkle_route_candidates", None)
    orig_structurer = getattr(app.state, "sticky_structurer", None)

    try:
        app.state.sticky_structurer = None
        cloud_calls: list[str] = []
        cloud_prov = _make_openai_provider(
            "https://api.openai.com/v1",
            cloud_calls,
            response_content=_CLOUD_STRUCTURED_JSON,
        )

        # Shared app.state.provider_router initialized with air_gap_mode=False & cloud OpenAI,
        # while WorkspaceSettings.air_gap_mode=True -> MUST block cloud egress
        app.state.provider_router = router_mod.ProviderRouter(
            api_env.workspace_id,
            [router_mod.RouteCandidate(uuid.uuid4(), cloud_prov, "cloud", 0)],
            air_gap_mode=False,
        )
        app.state.air_gap_mode = False
        await _set_workspace_air_gap(api_env, enabled=True)

        resp_ws_airgap = await client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        assert resp_ws_airgap.status_code == 200
        assert cloud_calls == []
        assert (
            "deterministic offline preview" in resp_ws_airgap.json()["proposal"]["summary_markdown"]
        )

        # No WorkspaceSettings row and app.state.air_gap_mode unset (None) -> FAIL CLOSED
        await _set_workspace_air_gap(api_env, enabled=None)
        if hasattr(app.state, "air_gap_mode"):
            delattr(app.state, "air_gap_mode")
        app.state.provider_router = None
        app.state.sparkle_route_candidates = (
            router_mod.RouteCandidate(uuid.uuid4(), cloud_prov, "cloud", 0),
        )
        resp_unset = await client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        assert resp_unset.status_code == 200
        assert cloud_calls == []
        assert "deterministic offline preview" in resp_unset.json()["proposal"]["summary_markdown"]
    finally:
        app.state.provider_router = orig_router
        app.state.air_gap_mode = orig_air_gap
        app.state.sparkle_route_candidates = orig_candidates
        app.state.sticky_structurer = orig_structurer


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_001_sticky_promo_ai_env_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Parity: env vars & app settings override DB False in sticky_promo_ai."""
    router_mod = _mod("agent.providers.router")
    client, sticky_id = await _create_test_sticky(
        api_env,
        make_user,
        as_principal,
        username="sec001_env",
        identifier="SC1B",
    )

    transport = getattr(api_env.client, "_transport", None)
    app = getattr(transport, "app", None)
    assert app is not None

    orig_router = getattr(app.state, "provider_router", None)
    orig_candidates = getattr(app.state, "sparkle_route_candidates", None)
    orig_structurer = getattr(app.state, "sticky_structurer", None)
    orig_settings = getattr(app.state, "settings", None)

    try:
        app.state.sticky_structurer = None
        app.state.provider_router = None
        cloud_calls: list[str] = []
        cloud_prov = _make_openai_provider(
            "https://api.openai.com/v1",
            cloud_calls,
            response_content=_CLOUD_STRUCTURED_JSON,
        )
        app.state.sparkle_route_candidates = (
            router_mod.RouteCandidate(uuid.uuid4(), cloud_prov, "cloud", 0),
        )

        # WorkspaceSettings.air_gap_mode=False, BUT KANBAN_AIR_GAP_MODE=true env overrides
        await _set_workspace_air_gap(api_env, enabled=False)
        monkeypatch.setenv("KANBAN_AIR_GAP_MODE", "true")
        assert (
            await client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        ).status_code == 200
        assert cloud_calls == []

        # KB_AIR_GAP_MODE=1 overrides False DB
        monkeypatch.delenv("KANBAN_AIR_GAP_MODE", raising=False)
        monkeypatch.setenv("KB_AIR_GAP_MODE", "1")
        assert (
            await client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        ).status_code == 200
        assert cloud_calls == []

        # app.state.settings.air_gap_mode=True overrides False DB
        monkeypatch.delenv("KB_AIR_GAP_MODE", raising=False)
        app.state.settings = SimpleNamespace(air_gap_mode=True)
        assert (
            await client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        ).status_code == 200
        assert cloud_calls == []
    finally:
        app.state.provider_router = orig_router
        app.state.sparkle_route_candidates = orig_candidates
        app.state.sticky_structurer = orig_structurer
        if orig_settings is not None:
            app.state.settings = orig_settings
        elif hasattr(app.state, "settings"):
            delattr(app.state, "settings")


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_001_sticky_promo_ai_mode_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Parity: non-ProviderRouter wrapper, open workspace mode, and custom structurer."""
    router_mod = _mod("agent.providers.router")
    client, sticky_id = await _create_test_sticky(
        api_env,
        make_user,
        as_principal,
        username="sec001_mode",
        identifier="SC1C",
    )

    transport = getattr(api_env.client, "_transport", None)
    app = getattr(transport, "app", None)
    assert app is not None

    orig_router = getattr(app.state, "provider_router", None)
    orig_air_gap = getattr(app.state, "air_gap_mode", None)
    orig_structurer = getattr(app.state, "sticky_structurer", None)

    try:
        app.state.sticky_structurer = None
        cloud_calls: list[str] = []
        cloud_prov = _make_openai_provider(
            "https://api.openai.com/v1",
            cloud_calls,
            response_content=_CLOUD_STRUCTURED_JSON,
        )

        # Custom non-ProviderRouter mock with air_gap_mode=False wrapped safely
        await _set_workspace_air_gap(api_env, enabled=False)
        app.state.air_gap_mode = True
        app.state.provider_router = SimpleNamespace(
            air_gap_mode=False,
            candidates=(router_mod.RouteCandidate(uuid.uuid4(), cloud_prov, "cloud", 0),),
        )
        assert (
            await client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        ).status_code == 200
        assert cloud_calls == []

        # Explicit WorkspaceSettings.air_gap_mode=False & app_air_gap=False allows router
        app.state.air_gap_mode = False
        app.state.provider_router = router_mod.ProviderRouter(
            uuid.uuid4(),
            [router_mod.RouteCandidate(uuid.uuid4(), cloud_prov, "cloud", 0)],
            air_gap_mode=False,
        )
        assert (
            await client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        ).status_code == 200
        assert len(cloud_calls) >= 1

        # Custom sticky_structurer override branch works cleanly
        async def _custom_struct(**_kw: object) -> object:
            struct_mod = _mod("agent.sticky_promo.structurer")
            return struct_mod.deterministic_fallback_structuring("# Custom Structurer\n- ok")

        app.state.sticky_structurer = _custom_struct
        assert (
            await client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        ).status_code == 200
    finally:
        app.state.provider_router = orig_router
        app.state.air_gap_mode = orig_air_gap
        app.state.sticky_structurer = orig_structurer


# ---------------------------------------------------------------------------
# 4. Resource, Malformed URL, & Fail-Closed Air-Gap Mode=None Boundary Cases
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_001_boundary_malformed_urls_and_mode_none() -> None:
    """Boundary: malformed URLs, missing host/port, empty DNS, & air_gap_mode=None fail closed."""
    router_mod = _mod("agent.providers.router")
    errors_mod = _mod("agent.providers.errors")
    base_mod = _mod("agent.providers.base")

    for bad_url in (
        None,
        "",
        "   ",
        "http://[::1",
        "http://ollama.local:99999",
        "ftp://127.0.0.1:21",
        "http://user@127.0.0.1:11434",
        "http:///path-only",
    ):
        with pytest.raises(EgressDeniedError) as exc_info:
            await enforce_local_private_egress(bad_url)
        assert exc_info.value.code == "AIR_GAP_EGRESS_DENIED", bad_url

    async def _empty_dns(_host: str, _port: int) -> list[Any]:
        return []

    with pytest.raises(EgressDeniedError) as empty_exc:
        await enforce_local_private_egress("http://ollama.local:11434", resolver=_empty_dns)
    assert empty_exc.value.code == "AIR_GAP_EGRESS_DENIED"

    long_host = f"{'a' * 60}.{'b' * 60}.{'c' * 60}.{'d' * 60}.{'e' * 10}.local"
    assert len(long_host) > 253
    assert is_private_lan_hostname(long_host) is False

    openai_mod = _mod("agent.providers.openai_provider")
    default_openai = openai_mod.OpenAIProvider(
        openai_mod.OpenAISettings(
            base_url=None,
            api_key="test-key",
            model_allowlist=("gpt-4o",),
        ),
        transport=httpx.MockTransport(lambda _req: httpx.Response(500)),
    )

    class _StructuredOut(BaseModel):
        ok: bool = True

    router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [router_mod.RouteCandidate(uuid.uuid4(), default_openai, "local", 0)],
        air_gap_mode=None,
    )
    with pytest.raises(errors_mod.AllProvidersUnavailable) as s_exc:
        await router.generate_structured(
            base_mod.StructuredRequest(
                model="gpt-4o",
                prompt="hi",
                response_model=_StructuredOut,
            )
        )
    assert s_exc.value.code == "NO_PROVIDER_IN_RESIDENCY_TIER"


@pytest.mark.asyncio
async def test_sec_agent_001_boundary_probe_and_embed_failover() -> None:
    """Boundary: router probe_tool_call TTFT timeout failover & embed policy propagation."""
    router_mod = _mod("agent.providers.router")
    errors_mod = _mod("agent.providers.errors")
    base_mod = _mod("agent.providers.base")

    class _NonProbingLocal:
        kind = "ollama"

    non_probe_router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [router_mod.RouteCandidate(uuid.uuid4(), _NonProbingLocal(), "local", 0)],
        air_gap_mode=True,
    )
    tool_req = base_mod.ToolCallRequest(
        model="llama3",
        prompt="ping",
        ttft_deadline_ms=20,
        tools=(
            base_mod.ToolDefinition(
                name="ping",
                description="ping",
                parameters={"type": "object", "properties": {}},
            ),
        ),
    )
    with pytest.raises(errors_mod.ProviderPolicyError) as tp_exc:
        await non_probe_router.probe_tool_call(tool_req)
    assert tp_exc.value.code == "TOOL_CALLING_UNSUPPORTED"

    class _BaseProbeDummy:
        kind = "ollama"

        def stream_complete(self, _req: object) -> None:
            return None

        async def generate_structured(self, _req: object) -> None:
            return None

        async def embed_batch(self, _req: object) -> list[list[float]]:
            return []

        async def health_probe(self) -> None:
            return None

        async def chat_turn(self, _req: object) -> None:
            return None

        async def resolve_context_profile(self, _model: str) -> None:
            return None

    class _SlowProbeDummy(_BaseProbeDummy):
        async def probe_tool_call(self, _req: object) -> object:
            await asyncio.sleep(0.2)
            return base_mod.ToolProbeResult(tool_calls=(), ttft_ms=200.0, total_latency_ms=200.0)

    class _FastProbeDummy(_BaseProbeDummy):
        async def probe_tool_call(self, _req: object) -> object:
            return base_mod.ToolProbeResult(tool_calls=(), ttft_ms=1.0, total_latency_ms=1.0)

        async def embed_batch(self, _req: object) -> list[list[float]]:
            msg = "policy rejection"
            raise errors_mod.ProviderPolicyError(msg, code="POLICY")

    ttft_router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [
            router_mod.RouteCandidate(uuid.uuid4(), _NonProbingLocal(), "local", 0),
            router_mod.RouteCandidate(uuid.uuid4(), _SlowProbeDummy(), "local", 1),
            router_mod.RouteCandidate(uuid.uuid4(), _FastProbeDummy(), "local", 2),
        ],
        air_gap_mode=True,
    )
    probe_res = await ttft_router.probe_tool_call(tool_req)
    assert probe_res.ttft_ms == 1.0

    embed_err_router = router_mod.ProviderRouter(
        uuid.uuid4(),
        [router_mod.RouteCandidate(uuid.uuid4(), _FastProbeDummy(), "local", 0)],
        air_gap_mode=True,
    )
    with pytest.raises(errors_mod.ProviderPolicyError):
        await embed_err_router.embed_batch(
            base_mod.EmbedBatchRequest(model="llama3", inputs=("hi",))
        )
