# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for KAN-680 (SEC-MCP-004, CWE-1188).

Validates:
1. McpSettings fail-closed defaults (auth_enabled=True, empty allowed_origins rejects Origins).
2. create_mcp_app() automatically wires McpAuthMiddleware and app.state.rate_limiter.
3. Unauthenticated callers with spoofed X-KB-* headers are rejected (401).
4. Rate-limit HMAC bucketing uses CRYP-03 HKDF / per-instance CSPRNG (never static 0x01*32).
"""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from starlette.applications import Starlette

from kanban.security.ratelimit import MCP_TOOLS_CALL_RATE_LIMIT
from kanban.security.ratelimit.base import RateLimitDecision, RateLimitPolicy
from mcp.app import InMemorySlidingWindowRateLimiter, create_mcp_app
from mcp.internal_client import KanbanApiClient
from mcp.protocol import _resolve_mcp_session_hmac_key
from mcp.registry import Surface, ToolRegistry, ToolSpec
from mcp.settings import McpSettings

_VALID_KEY_PREFIX = "kb_agt_testsec004_"


@pytest.fixture(autouse=True)
def _clean_crypto_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear ambient keyring and session HMAC env vars for deterministic testing."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY", raising=False)
    monkeypatch.delenv("KB_SESSION_HMAC_KEY", raising=False)
    monkeypatch.delenv("KB_SESSION_HMAC_KEY_B64", raising=False)
    monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
    monkeypatch.delenv("KANBAN_AUTH_PEPPER", raising=False)
    monkeypatch.delenv("KB_MCP_AUTH_ENABLED", raising=False)


def _agent_registry() -> ToolRegistry:
    """Create a small frozen agent ToolRegistry for MCP dispatch tests."""
    reg = ToolRegistry(Surface.AGENT)

    async def _ping(_args: dict[str, Any]) -> dict[str, str]:
        return {"status": "pong"}

    reg.register(
        ToolSpec(
            name="ping_agent",
            description="Liveness check",
            surface=Surface.AGENT,
            input_schema={"type": "object"},
            handler=_ping,
        )
    )
    reg.freeze()
    return reg


def _mock_introspect_client(settings: McpSettings) -> KanbanApiClient:
    """Build an in-process KanbanApiClient that accepts _VALID_KEY_PREFIX Bearer tokens."""

    def _handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/internal/v1/mcp/introspect":
            body = json.loads(req.content.decode("utf-8"))
            tok = str(body.get("token") or "")
            if tok.startswith(_VALID_KEY_PREFIX):
                return httpx.Response(
                    200,
                    json={
                        "active": True,
                        "key_id": "00000000-0000-0000-0000-000000000680",
                        "principal_id": "00000000-0000-0000-0000-000000000681",
                        "workspace_id": "00000000-0000-0000-0000-000000000682",
                        "workspace_slug": "acme",
                        "surface": "agent",
                        "scopes": ["agent:read"],
                        "token_kind": "api_key",
                        "scope_tier": "workspace",
                        "capability_mask": 255,
                    },
                )
            return httpx.Response(200, json={"active": False})
        return httpx.Response(200, json={"ok": True})

    return KanbanApiClient(settings, transport=httpx.MockTransport(_handler))


def _init_payload(req_id: int = 1) -> dict[str, Any]:
    """Return a minimal MCP initialize request body."""
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "sec-mcp-004", "version": "1.0"},
        },
    }


def _call_payload(req_id: int = 2) -> dict[str, Any]:
    """Return a minimal MCP tools/call request body."""
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": "ping_agent", "arguments": {}},
    }


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression() -> None:
    """Default McpSettings permits authenticated CLI (no Origin) and allowlisted Origin."""
    settings = McpSettings(mode="standalone_inprocess")
    assert settings.auth_enabled is True
    assert settings.allowed_origins == []

    app = create_mcp_app(
        settings,
        internal_client=_mock_introspect_client(settings),
        agent_registry=_agent_registry(),
    )
    assert isinstance(app.state.rate_limiter, InMemorySlidingWindowRateLimiter)

    tok = f"{_VALID_KEY_PREFIX}valid1"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Authenticated CLI/stdio request omitting Origin succeeds
        r_init = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {tok}"},
            json=_init_payload(1),
        )
        assert r_init.status_code == 200
        sid = r_init.headers["mcp-session-id"]

        r_call = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {tok}", "Mcp-Session-Id": sid},
            json=_call_payload(2),
        )
        assert r_call.status_code == 200
        assert "pong" in json.dumps(r_call.json())

    # Explicitly allowlisted Origin succeeds cleanly when authenticated
    browser_settings = McpSettings(
        mode="standalone_inprocess",
        allowed_origins=["https://ui.kanban.local"],
    )
    browser_app = create_mcp_app(
        browser_settings,
        internal_client=_mock_introspect_client(browser_settings),
        agent_registry=_agent_registry(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=browser_app),
        base_url="http://test",
    ) as b_client:
        r_browser = await b_client.post(
            "/mcp/agent",
            headers={
                "Authorization": f"Bearer {tok}",
                "Origin": "https://ui.kanban.local",
            },
            json=_init_payload(3),
        )
        assert r_browser.status_code == 200


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-MCP-004, CWE-1188)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2_exploit_bypass_closure_sec_mcp_004() -> None:
    """Default create_mcp_app blocks spoofed X-KB-*, empty-list Origins, and static HMAC."""
    default_settings = McpSettings()
    assert default_settings.auth_enabled is True
    assert default_settings.allowed_origins == []

    # 2a. Unauthenticated caller with spoofed X-KB-* headers rejected 401
    default_app = create_mcp_app(agent_registry=_agent_registry())
    assert hasattr(default_app.state, "rate_limiter")
    assert default_app.state.rate_limiter is not None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=default_app),
        base_url="http://test",
    ) as client:
        r_spoof = await client.post(
            "/mcp/agent",
            headers={
                "X-KB-Subject-Token": "kb_adm_spoofed_token",
                "X-KB-Scopes": "admin:read,admin:write",
                "X-KB-AAL-Level": "2",
            },
            json=_init_payload(10),
        )
        assert r_spoof.status_code == 401

    # 2b. Empty allowed_origins MUST reject ANY Origin header (DNS-rebinding defense)
    tok = f"{_VALID_KEY_PREFIX}origincheck"
    authed_empty_origins = create_mcp_app(
        default_settings,
        internal_client=_mock_introspect_client(default_settings),
        agent_registry=_agent_registry(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=authed_empty_origins),
        base_url="http://test",
    ) as authed_client:
        for hostile_origin in ("https://evil.dnsrebind.example", "http://localhost", ""):
            r_origin = await authed_client.post(
                "/mcp/agent",
                headers={"Authorization": f"Bearer {tok}", "Origin": hostile_origin},
                json=_init_payload(11),
            )
            assert r_origin.status_code == 403
            assert "Forbidden Origin" in r_origin.text

    # 2c. Unauthenticated handler with auth_enabled=False still blocks Origin when empty
    noauth_settings = McpSettings(mode="standalone_inprocess", auth_enabled=False)
    noauth_app = create_mcp_app(noauth_settings, agent_registry=_agent_registry())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=noauth_app),
        base_url="http://test",
    ) as noauth_client:
        r_dns_rebind = await noauth_client.post(
            "/mcp/agent",
            headers={"Origin": "https://attacker.local"},
            json=_init_payload(12),
        )
        assert r_dns_rebind.status_code == 403

    # 2d. Default wired rate_limiter enforces 429 on burst WITHOUT manual wiring
    burst_app = create_mcp_app(
        McpSettings(mode="standalone_inprocess", auth_enabled=False),
        agent_registry=_agent_registry(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=burst_app),
        base_url="http://test",
    ) as burst_client:
        init_res = await burst_client.post("/mcp/agent", json=_init_payload(13))
        assert init_res.status_code == 200
        sid = init_res.headers["mcp-session-id"]
        call_headers = {"Mcp-Session-Id": sid}

        statuses: list[int] = []
        for idx in range(MCP_TOOLS_CALL_RATE_LIMIT.limit + 2):
            res = await burst_client.post(
                "/mcp/agent",
                headers=call_headers,
                json=_call_payload(100 + idx),
            )
            statuses.append(res.status_code)
            if res.status_code == 429:
                assert int(res.headers["retry-after"]) >= 1
                assert res.json()["code"] == "RATE_LIMITED"
                break
        assert statuses[-1] == 429
        assert len(statuses) == MCP_TOOLS_CALL_RATE_LIMIT.limit + 1

    # 2e. Rate-limit HMAC key resolution never falls back to static b'\x01' * 32
    from mcp.protocol import InMemorySessionStore, McpProtocolHandler  # noqa: PLC0415

    handler_a = McpProtocolHandler(
        Surface.AGENT,
        _agent_registry(),
        InMemorySessionStore(),
        noauth_settings,
    )
    handler_b = McpProtocolHandler(
        Surface.AGENT,
        _agent_registry(),
        InMemorySessionStore(),
        noauth_settings,
    )
    fake_req = MagicMock()
    fake_req.app = noauth_app
    key_a1 = handler_a._resolve_rate_limit_hmac_key(fake_req)  # noqa: SLF001
    key_a2 = handler_a._resolve_rate_limit_hmac_key(fake_req)  # noqa: SLF001
    key_b1 = handler_b._resolve_rate_limit_hmac_key(fake_req)  # noqa: SLF001
    assert len(key_a1) == 32
    assert key_a1 != b"\x01" * 32
    assert key_a1 == key_a2
    assert key_a1 != key_b1


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_3_environment_and_mode_compatibility_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify env overrides, kanban_app rate-limiter reuse, and CRYP-03 key parity."""
    # 3a. KB_MCP_AUTH_ENABLED=false opt-out override respected
    monkeypatch.setenv("KB_MCP_AUTH_ENABLED", "false")
    env_settings = McpSettings()
    assert env_settings.auth_enabled is False

    # 3b. kanban_app.state.rate_limiter reuse + rate_limiter override kwarg
    custom_limiter = InMemorySlidingWindowRateLimiter(max_keys=50)
    kb_app = Starlette()
    kb_app.state.rate_limiter = custom_limiter
    mounted_app = create_mcp_app(
        McpSettings(mode="standalone_inprocess", auth_enabled=False),
        kanban_app=kb_app,
        agent_registry=_agent_registry(),
    )
    assert mounted_app.state.rate_limiter is custom_limiter

    override_limiter = InMemorySlidingWindowRateLimiter(max_keys=10)
    overridden_app = create_mcp_app(
        McpSettings(mode="standalone_inprocess", auth_enabled=False),
        kanban_app=kb_app,
        agent_registry=_agent_registry(),
        rate_limiter=override_limiter,
    )
    assert overridden_app.state.rate_limiter is override_limiter

    # 3c. kanban_app with valkey_client wires ValkeyRateLimiter via build_rate_limiter
    kb_valkey = Starlette()
    kb_valkey.state.deployment_mode = "distributed"
    kb_valkey.state.valkey_client = AsyncMock()
    valkey_app = create_mcp_app(
        McpSettings(mode="standalone_inprocess", auth_enabled=False),
        kanban_app=kb_valkey,
        agent_registry=_agent_registry(),
    )
    assert valkey_app.state.rate_limiter is not None
    assert not isinstance(valkey_app.state.rate_limiter, InMemorySlidingWindowRateLimiter)

    # 3d. KB_SESSION_HMAC_KEY env and key_material HKDF derivation parity
    raw_b64 = base64.urlsafe_b64encode(b"k" * 32).decode("ascii").rstrip("=")
    monkeypatch.setenv("KB_SESSION_HMAC_KEY", raw_b64)
    derived_1 = _resolve_mcp_session_hmac_key()
    derived_2 = _resolve_mcp_session_hmac_key()
    assert len(derived_1) == 32
    assert derived_1 == derived_2
    assert derived_1 != b"\x01" * 32

    from mcp.protocol import InMemorySessionStore, McpProtocolHandler  # noqa: PLC0415

    handler = McpProtocolHandler(
        Surface.AGENT,
        _agent_registry(),
        InMemorySessionStore(),
        McpSettings(mode="standalone_inprocess", auth_enabled=False),
    )
    req_env = MagicMock()
    req_env.app = overridden_app
    assert handler._resolve_rate_limit_hmac_key(req_env) == derived_1  # noqa: SLF001

    monkeypatch.setenv(
        "KANBAN_MASTER_KEK",
        base64.urlsafe_b64encode(b"m" * 32).decode("ascii").rstrip("="),
    )
    monkeypatch.setenv(
        "KANBAN_AUTH_PEPPER",
        base64.urlsafe_b64encode(b"p" * 32).decode("ascii").rstrip("="),
    )
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", raw_b64)
    km_key = handler._resolve_rate_limit_hmac_key(req_env)  # noqa: SLF001
    assert len(km_key) == 32
    assert km_key != b"\x01" * 32


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_resource_concurrency_and_boundary_limits() -> None:
    """Verify InMemorySlidingWindowRateLimiter max_keys eviction, reset, and concurrency."""
    limiter = InMemorySlidingWindowRateLimiter(max_keys=3)
    policy = RateLimitPolicy(name="mcp_test_bucket", limit=5, window_seconds=60, fail_mode="closed")

    # Fill 3 keys then insert a 4th to trigger LRU eviction at max_keys=3
    for idx in range(4):
        dec = await limiter.hit(policy, f"key-{idx}".encode())
        assert dec == RateLimitDecision(allowed=True, remaining=4, retry_after_seconds=0)
    assert len(limiter._hits) == 3  # noqa: SLF001
    assert (policy.name, b"key-0") not in limiter._hits  # noqa: SLF001

    # Concurrent burst against a single bucket: 4 remaining allowed, overflow denied
    concurrent_decisions = await asyncio.gather(
        *[limiter.hit(policy, b"key-1") for _ in range(10)],
    )
    allowed_count = sum(1 for d in concurrent_decisions if d.allowed)
    denied = [d for d in concurrent_decisions if not d.allowed]
    assert allowed_count == 4
    assert len(denied) == 6
    assert all(d.retry_after_seconds >= 1 for d in denied)

    # Reset clears bucket and restores full allowance
    await limiter.reset(policy, b"key-1")
    after_reset = await limiter.hit(policy, b"key-1")
    assert after_reset.allowed is True
    assert after_reset.remaining == 4
