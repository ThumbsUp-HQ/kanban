# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-717 / SEC-AGENT-012 (NAT64 SSRF & DNS timeout)."""

from __future__ import annotations

import asyncio
import base64
import importlib
import ipaddress
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

import httpx
import pytest
from sqlalchemy import text

from database.tests.conftest import bootstrap_workspace_admin
from kanban.ai_config import net_guard as net_guard_mod
from kanban.ai_config.net_guard import (
    LOCAL_AND_PRIVATE_CIDRS,
    EgressDeniedError,
    SSRFBlockedError,
    enforce_local_private_egress,
    is_hard_denied,
    is_local_base_url,
    is_local_or_private_ip,
    is_private_lan_hostname,
    resolve_and_pin,
)
from kanban.ai_config.service import (
    AIConfigValidationError,
    AIProviderConfigService,
    _validate_pinned_ip,
    validate_base_url,
)
from kanban.security.envelope import StaticKekProvider

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_FIXTURES_DIR = Path(__file__).parents[3] / "tests" / "fixtures" / "ai"


def _mod(name: str) -> Any:  # noqa: ANN401
    """Dynamically load agent modules without violating import-linter layer boundaries."""
    return importlib.import_module(name)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_test_key_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test KEK/HMAC secrets."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


def _fake_resp(
    status_code: int,
    *,
    json_data: object | None = None,
    text_body: str = "",
) -> mock.MagicMock:
    resp = mock.MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.headers = {"content-type": "application/json"}
    resp.text = text_body
    if json_data is not None:
        resp.json.return_value = json_data
    else:
        resp.json.side_effect = ValueError("not json")
    return resp


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_012_positive_local_lan_ollama_cloud_and_fixture_parity(
    db_session: AsyncSession,
) -> None:
    """Authorized local/LAN Ollama, cloud HTTPS pinning, and FixtureLLMProvider work cleanly."""
    # Safe IPs are not hard-denied
    for safe_ip in (
        "127.0.0.1",
        "::1",
        "10.0.0.1",
        "172.16.5.4",
        "192.168.1.50",
        "fc00::1",
        "::ffff:127.0.0.1",
        "93.184.216.34",
        "2001:db8::1",
    ):
        ip = ipaddress.ip_address(safe_ip)
        assert is_hard_denied(ip) is False

    assert is_local_or_private_ip(ipaddress.ip_address("192.168.1.50")) is True
    assert is_local_or_private_ip(ipaddress.ip_address("::ffff:127.0.0.1")) is True
    assert is_local_or_private_ip(ipaddress.ip_address("93.184.216.34")) is False

    # resolve_and_pin and enforce_local_private_egress allow local/LAN Ollama
    async def lan_resolver(host: str, _port: int) -> list[str]:
        if host == "ollama.lan":
            return ["192.168.1.50"]
        if host == "cloud.example.com":
            return ["93.184.216.34"]
        return ["127.0.0.1"]

    pinned_lan = await resolve_and_pin(
        "ollama.lan",
        11434,
        LOCAL_AND_PRIVATE_CIDRS,
        resolver=lan_resolver,
    )
    assert pinned_lan == ipaddress.ip_address("192.168.1.50")

    pinned_egress = await enforce_local_private_egress(
        "http://ollama.lan:11434",
        resolver=lan_resolver,
    )
    assert pinned_egress == ipaddress.ip_address("192.168.1.50")

    # Service probe_provider preserves local/LAN Ollama probing and string-IP validation
    await bootstrap_workspace_admin(db_session)
    kek = StaticKekProvider({"test-kid-1": b"k" * 32}, current="test-kid-1")
    svc = AIProviderConfigService(db_session, kek, resolver=lan_resolver)

    ollama_tags = _fake_resp(200, json_data={"models": [{"name": "qwen2.5:7b"}]})

    async def lan_ollama_get(url: str, **_kwargs: object) -> mock.MagicMock:
        if url.endswith("/api/tags"):
            return ollama_tags
        return _fake_resp(404)

    with (
        mock.patch.object(httpx.AsyncClient, "get", side_effect=lan_ollama_get) as mock_get,
        mock.patch.object(httpx.AsyncClient, "post", new_callable=mock.AsyncMock) as mock_post,
    ):
        mock_post.return_value = _fake_resp(404)
        res_lan = await svc.probe_provider(
            provider_kind="ollama",
            base_url="http://ollama.lan:11434",
            air_gap_mode=True,
        )
        assert res_lan["ok"] is True
        assert res_lan["models"] == ["qwen2.5:7b"]
        assert any(
            call[0][0] == "http://192.168.1.50:11434/api/tags" for call in mock_get.call_args_list
        )

    # String IP returned from resolve_and_pin mock validates cleanly without 127.0.0.1 coercion
    openai_models = _fake_resp(200, json_data={"data": [{"id": "gpt-4o"}]})
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value="93.184.216.34",
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
    ):
        mock_get.return_value = openai_models
        res_cloud = await svc.probe_provider(provider_kind="openai", api_key="sk-test")
        assert res_cloud["ok"] is True
        assert mock_get.call_args[0][0] == "https://93.184.216.34/v1/models"

    # Offline FixtureLLMProvider parity
    fixtures_mod = _mod("agent.testing.fixtures")
    base_mod = _mod("agent.providers.base")
    cas = fixtures_mod.load_cassette(_FIXTURES_DIR / "echo_stream_ok.yaml")
    provider = fixtures_mod.FixtureLLMProvider(cassettes=[cas])
    chunks = [
        c
        async for c in provider.stream_complete(
            base_mod.CompletionRequest(model="fixture", prompt="Hello Sparkle")
        )
    ]
    assert chunks


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-AGENT-012 Negative Security Invariants)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "denied_ip",
    [
        "64:ff9b::169.254.169.254",
        "64:ff9b::a9fe:a9fe",
        "64:ff9b::127.0.0.1",
        "64:ff9b::7f00:1",
        "64:ff9b::10.0.0.1",
        "64:ff9b::172.16.0.1",
        "64:ff9b::192.168.1.1",
        "64:ff9b::100.64.0.1",
        "64:ff9b::240.0.0.1",
        "64:ff9b::255.255.255.255",
        "64:ff9b:1::169.254.169.254",
        "64:ff9b:1::127.0.0.1",
        "64:ff9b:1::8.8.8.8",
        "fec0::1",
        "fec0::ffff",
        "240.0.0.1",
        "255.255.255.255",
        "198.18.0.1",
        "::ffff:240.0.0.1",
        "::ffff:255.255.255.255",
    ],
)
@pytest.mark.asyncio
async def test_sec_agent_012_blocks_nat64_fec0_reserved_and_broadcast_ips(
    denied_ip: str,
) -> None:
    """NAT64 embedded IPv4, site-local fec0::/10, 240/4, and 255.255.255.255 fail closed."""
    ip = ipaddress.ip_address(denied_ip)
    assert is_hard_denied(ip) is True
    assert is_local_or_private_ip(ip) is False

    # Even if an operator mistakenly allows NAT64 or fec0::/10 or 240.0.0.0/4 CIDRs
    mistaken_cidrs = [
        *LOCAL_AND_PRIVATE_CIDRS,
        ipaddress.ip_network("64:ff9b::/96"),
        ipaddress.ip_network("64:ff9b:1::/48"),
        ipaddress.ip_network("fec0::/10"),
        ipaddress.ip_network("240.0.0.0/4"),
    ]
    with pytest.raises(EgressDeniedError) as exc_lit:
        await resolve_and_pin(denied_ip, 11434, mistaken_cidrs)
    assert exc_lit.value.code == "OLLAMA_METADATA_DENIED"

    # Also blocked in cloud HTTPS mode (allowed_cidrs=None) via DNS resolution
    async def evil_dns(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34", denied_ip]

    with pytest.raises(EgressDeniedError) as exc_dns:
        await resolve_and_pin("evil-nat64.example.com", 443, None, resolver=evil_dns)
    assert exc_dns.value.code == "OLLAMA_METADATA_DENIED"


@pytest.mark.asyncio
async def test_sec_agent_012_dns_timeout_fails_closed_at_two_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hanging loop.getaddrinfo times out at ~2.0s and fails closed with SSRFBlockedError."""
    loop = asyncio.get_running_loop()

    async def hanging_getaddrinfo(
        _host: str,
        _port: int,
        *_args: object,
        **_kwargs: object,
    ) -> list[tuple[Any, ...]]:
        await asyncio.sleep(10.0)
        return []

    monkeypatch.setattr(loop, "getaddrinfo", hanging_getaddrinfo)

    t0 = time.monotonic()
    with pytest.raises(SSRFBlockedError) as exc_info:
        await resolve_and_pin("hanging-dns.example.com", 443, None)
    elapsed = time.monotonic() - t0
    assert exc_info.value.code == "SSRF_BLOCKED"
    assert 1.8 <= elapsed < 3.5

    # Verify probe_provider translates DNS timeout cleanly to SSRF_BLOCKED without hanging
    kek = StaticKekProvider({"test-kid-1": b"k" * 32}, current="test-kid-1")
    svc = AIProviderConfigService(mock.AsyncMock(), kek)
    monkeypatch.setattr(net_guard_mod, "_DNS_RESOLVE_TIMEOUT_SECONDS", 0.05)

    with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
        res = await svc.probe_provider(
            provider_kind="openai",
            base_url="https://hanging-dns.example.com/v1",
            api_key="sk-test",
        )
        assert res["ok"] is False
        assert res["error_code"] == "SSRF_BLOCKED"
        mock_get.assert_not_called()


@pytest.mark.asyncio
async def test_sec_agent_012_non_ip_resolve_and_pin_fails_closed_no_loopback_coercion() -> None:
    """Non-IP or denied resolve_and_pin outputs raise SSRFBlockedError instead of 127.0.0.1."""
    for bad_val in (
        "not-an-ip",
        "",
        None,
        12345,
        object(),
        ipaddress.ip_address("64:ff9b::a9fe:a9fe"),
        ipaddress.ip_address("64:ff9b::7f00:1"),
        ipaddress.ip_address("fec0::1"),
        ipaddress.ip_address("240.0.0.1"),
    ):
        with pytest.raises(SSRFBlockedError) as exc_val:
            _validate_pinned_ip(bad_val, "evil.example.com")
        assert exc_val.value.code == "SSRF_BLOCKED"

    kek = StaticKekProvider({"test-kid-1": b"k" * 32}, current="test-kid-1")
    svc = AIProviderConfigService(mock.AsyncMock(), kek)

    # Primary resolve_and_pin call site in probe_provider
    for bad_ret in ("not-an-ip", None, 123, mock.AsyncMock(), "64:ff9b::7f00:1"):
        with (
            mock.patch(
                "kanban.ai_config.service.resolve_and_pin",
                new_callable=mock.AsyncMock,
                return_value=bad_ret,
            ),
            mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
        ):
            res = await svc.probe_provider(
                provider_kind="openai",
                base_url="https://api.openai.com/v1",
                api_key="sk-test",
            )
            assert res["ok"] is False
            assert res["error_code"] == "SSRF_BLOCKED"
            mock_get.assert_not_called()

    # Gemini AQ.* Vertex Express fallback resolve_and_pin call site
    mock_400 = _fake_resp(400, text_body="invalid key")
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            side_effect=[ipaddress.ip_address("93.184.216.34"), "not-an-ip"],
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
        mock.patch.object(httpx.AsyncClient, "post", new_callable=mock.AsyncMock) as mock_post,
    ):
        mock_get.return_value = mock_400
        res_vertex = await svc.probe_provider(
            provider_kind="gemini",
            api_key="AQ.testvertexfallback123456",
        )
        assert res_vertex["ok"] is False
        assert res_vertex["error_code"] == "SSRF_BLOCKED"
        mock_post.assert_not_called()

    # Gemini AQ.* Vertex Express fallback handles upstream post error gracefully
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
        mock.patch.object(httpx.AsyncClient, "post", new_callable=mock.AsyncMock) as mock_post,
    ):
        mock_get.return_value = mock_400
        mock_post.side_effect = RuntimeError("vertex down")
        res_vertex_err = await svc.probe_provider(
            provider_kind="gemini",
            api_key="AQ.testvertexfallback123456",
        )
        assert res_vertex_err["ok"] is False
        assert res_vertex_err["error_code"] == "HTTP_400"

    # DNS AAAA NAT64 and validate_base_url rejection in probe_provider
    for bad_url in (
        "http://[64:ff9b::169.254.169.254]:11434",
        "http://[fec0::1]:11434",
        "http://240.0.0.1:11434",
        "http://255.255.255.255:11434",
    ):
        with pytest.raises(AIConfigValidationError) as exc_v:
            validate_base_url(bad_url)
        assert "link-local, multicast, or metadata" in str(exc_v.value)

        with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
            res_bad = await svc.probe_provider(provider_kind="ollama", base_url=bad_url)
            assert res_bad["ok"] is False
            assert res_bad["error_code"] == "INVALID_BASE_URL"
            mock_get.assert_not_called()


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity + CLI Validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_012_air_gap_mode_egress_and_cli_parity() -> None:
    """Air-gap egress and net_guard boundary parsers enforce fail-closed invariants."""
    # Air-gap egress validation branches
    for bad_url in (
        None,
        "   ",
        "http://[::1",
        "ftp://127.0.0.1:11434",
        "http://user:pass@127.0.0.1:11434",
        "http:///no-host",
        "http://[64:ff9b::169.254.169.254]:11434",
        "http://[64:ff9b::127.0.0.1]:11434",
        "https://8.8.8.8/v1",
    ):
        with pytest.raises(EgressDeniedError) as exc_ag:
            await enforce_local_private_egress(bad_url)
        assert exc_ag.value.code == "AIR_GAP_EGRESS_DENIED"

    # Integer IP encoding & syntactic helper edge cases
    assert is_private_lan_hostname("0x7f000001") is False
    assert is_private_lan_hostname("2130706433") is False
    assert is_private_lan_hostname("0xnothex") is True
    assert is_private_lan_hostname("[::2]") is False
    assert is_private_lan_hostname("bad..host") is False
    assert is_private_lan_hostname("localhost.") is True
    assert is_local_or_private_ip(ipaddress.ip_address("::ffff:8.8.8.8")) is False
    assert is_local_base_url("http://[") is False
    assert is_local_base_url("ftp://127.0.0.1") is False
    assert is_local_base_url("http://user@127.0.0.1") is False
    assert is_local_base_url("http://127.0.0.1:11434") is True
    assert await resolve_and_pin("::ffff:127.0.0.1", 11434, LOCAL_AND_PRIVATE_CIDRS) == (
        ipaddress.ip_address("::ffff:127.0.0.1")
    )
    with pytest.raises(EgressDeniedError):
        await resolve_and_pin("::ffff:8.8.8.8", 11434, LOCAL_AND_PRIVATE_CIDRS)
    with pytest.raises(ValueError, match="Unable to parse IP address"):
        net_guard_mod._extract_ip((2, 1, 6, "", ()))  # noqa: SLF001

    # Air-gap probe_provider blocks NAT64 literal and DNS-resolved NAT64
    async def nat64_dns(_host: str, _port: int) -> list[str]:
        return ["64:ff9b::127.0.0.1"]

    kek = StaticKekProvider({"test-kid-1": b"k" * 32}, current="test-kid-1")
    svc = AIProviderConfigService(mock.AsyncMock(), kek, resolver=nat64_dns)
    res_nat64_literal = await svc.probe_provider(
        provider_kind="openai",
        base_url="https://[64:ff9b::127.0.0.1]/v1",
        api_key="sk-test",
        air_gap_mode=False,
    )
    assert res_nat64_literal["ok"] is False
    assert res_nat64_literal["error_code"] == "INVALID_BASE_URL"

    res_nat64_dns = await svc.probe_provider(
        provider_kind="openai",
        base_url="https://nat64-bypass.example.com/v1",
        api_key="sk-test",
        air_gap_mode=False,
    )
    assert res_nat64_dns["ok"] is False
    assert res_nat64_dns["error_code"] == "OLLAMA_METADATA_DENIED"


def test_sec_agent_012_cli_validate_echo_offline_parity(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Offline kanban-agent CLI validate-echo executes cleanly without regression."""
    cli_mod = _mod("agent.cli")
    exit_code = cli_mod.main(
        [
            "validate-echo",
            "--provider",
            "fixture",
            "--cassette",
            str(_FIXTURES_DIR / "echo_stream_ok.yaml"),
            "--prompt",
            "SEC-AGENT-012 CLI parity",
        ]
    )
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "valid: true" in captured.out


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits (SAVEPOINT + FORCE RLS)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_012_savepoint_force_rls_and_concurrent_isolation(
    db_session: AsyncSession,
) -> None:
    """SAVEPOINT-isolated kanban_app FORCE RLS and concurrent probes isolate SSRF failures."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    kek = StaticKekProvider({"test-kid-1": b"k" * 32}, current="test-kid-1")
    svc = AIProviderConfigService(db_session, kek)

    cfg = await svc.create_config(
        workspace_id=ws_id,
        provider_kind="ollama",
        display_name="Local RLS Ollama",
        base_url="http://127.0.0.1:11434",
        model_allowlist=["qwen2.5:7b"],
        settings_json={"timeout_ms": 4000},
    )
    cfg_keyed = await svc.create_config(
        workspace_id=ws_id,
        provider_kind="openai",
        display_name="Keyed RLS OpenAI",
        base_url="https://api.openai.com/v1",
        model_allowlist=["gpt-4o"],
        api_key=bytearray(b"sk-rls-secret-123"),
        settings_json={"timeout_ms": 4000},
    )

    # Drop privileges to kanban_app with FORCE RLS active inside SAVEPOINT
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    async def mixed_resolver(host: str, _port: int) -> list[str]:
        if host == "good.lan":
            return ["192.168.1.77"]
        if host == "nat64.lan":
            return ["64:ff9b::169.254.169.254"]
        if host == "api.openai.com":
            return ["93.184.216.34"]
        return ["127.0.0.1"]

    rls_svc = AIProviderConfigService(db_session, kek, resolver=mixed_resolver)
    ollama_ok = _fake_resp(200, json_data={"models": [{"name": "qwen2.5:7b"}]})
    openai_ok = _fake_resp(200, json_data={"data": [{"id": "gpt-4o"}]})

    async def rls_ollama_get(url: str, **_kwargs: object) -> mock.MagicMock:
        if url.endswith("/api/tags"):
            return ollama_ok
        if url.endswith("/v1/models"):
            return openai_ok
        return _fake_resp(404)

    with (
        mock.patch.object(httpx.AsyncClient, "get", side_effect=rls_ollama_get),
        mock.patch.object(httpx.AsyncClient, "post", new_callable=mock.AsyncMock) as mock_post,
    ):
        mock_post.return_value = _fake_resp(404)
        res_saved = await rls_svc.probe_provider("ollama", config_id=cfg.id)
        res_mismatch = await rls_svc.probe_provider(
            "openai",
            base_url="https://evil.example.com/v1",
            config_id=cfg_keyed.id,
        )
        res_lan, res_nat64 = await asyncio.gather(
            rls_svc.probe_provider("ollama", base_url="http://good.lan:11434", api_key="tok"),
            rls_svc.probe_provider("ollama", base_url="http://nat64.lan:11434"),
        )

    assert res_saved["ok"] is True
    assert res_saved["models"] == ["qwen2.5:7b"]
    assert res_mismatch["ok"] is False
    assert res_mismatch["error_code"] == "PROBE_ORIGIN_MISMATCH"
    assert res_lan["ok"] is True
    assert res_nat64["ok"] is False
    assert res_nat64["error_code"] == "OLLAMA_METADATA_DENIED"
