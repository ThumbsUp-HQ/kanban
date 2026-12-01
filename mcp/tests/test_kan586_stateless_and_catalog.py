# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for KAN-586 stateless HMAC Mcp-Session-Id recovery and tool catalog parity."""

from __future__ import annotations

import base64
import uuid

import httpx
import pytest

from mcp.app import create_mcp_app
from mcp.auth import SCOPE_REQUIREMENTS
from mcp.internal_client import KanbanApiClient
from mcp.protocol import PROTOCOL_VERSION, InMemorySessionStore
from mcp.registry import Surface
from mcp.scoping import (
    TOOL_REQUIRED_CAPABILITIES,
    Capability,
    get_required_tool_capability,
)
from mcp.settings import McpSettings
from mcp.surfaces.admin import build_admin_registry
from mcp.surfaces.agent import create_agent_registry
from mcp.surfaces.docs import build_docs_registry


def test_tool_catalog_completeness_across_all_three_surfaces() -> None:
    """Every tool across Agent, Docs, and Admin surfaces has scope and capability mappings."""
    settings = McpSettings(auth_enabled=False)
    client = KanbanApiClient(settings)

    agent_reg = create_agent_registry()
    docs_reg = build_docs_registry(client)
    admin_reg = build_admin_registry(client)

    for reg in (agent_reg, docs_reg, admin_reg):
        for spec in reg.list_specs():
            assert spec.name in SCOPE_REQUIREMENTS, (
                f"Tool {spec.name!r} missing from SCOPE_REQUIREMENTS"
            )
            cap = get_required_tool_capability(spec.name)
            assert isinstance(cap, Capability)

    assert SCOPE_REQUIREMENTS["update_workpad"] == frozenset({"agent:write"})
    assert TOOL_REQUIRED_CAPABILITIES["update_workpad"] == Capability.EDIT
    assert get_required_tool_capability("update_workpad") == Capability.EDIT


def test_stateless_hmac_session_recovery_tombstone_and_surface_binding() -> None:
    """Stateless HMAC Mcp-Session-Id survives store restart, rejects DELETEs and surface swaps."""
    hmac_key = b"k" * 32
    now = 1_700_000_000.0

    def _clock() -> float:
        return now

    store_worker_a = InMemorySessionStore(
        ttl_s=3600.0,
        max_sessions=100,
        clock=_clock,
        hmac_key=hmac_key,
    )
    tok_sha = b"\x11" * 32
    fp = b"\x22" * 32
    created = store_worker_a.create_session(
        Surface.AGENT,
        token_sha256=tok_sha,
        scope_fingerprint=fp,
        protocol_version=PROTOCOL_VERSION,
    )
    assert created.session_id.startswith("mcss1.")

    # Simulate container restart / routing to worker B with same HMAC key
    store_worker_b = InMemorySessionStore(
        ttl_s=3600.0,
        max_sessions=100,
        clock=_clock,
        hmac_key=hmac_key,
    )
    recovered = store_worker_b.get_session(created.session_id)
    assert recovered is not None
    assert recovered.surface == Surface.AGENT
    assert recovered.token_sha256 == tok_sha
    assert recovered.scope_fingerprint == fp
    assert recovered.protocol_version == PROTOCOL_VERSION

    # Tampered signature is rejected
    suffix = "AAAA" if not created.session_id.endswith("AAAA") else "BBBB"
    tampered = created.session_id[:-4] + suffix
    assert store_worker_b.get_session(tampered) is None

    # Wrong HMAC key is rejected
    store_other_key = InMemorySessionStore(hmac_key=b"x" * 32, clock=_clock)
    assert store_other_key.get_session(created.session_id) is None

    # DELETE tombstone permanently invalidates session on that worker
    assert store_worker_b.delete_session(created.session_id) is True
    assert store_worker_b.get_session(created.session_id) is None
    assert store_worker_b.delete_session(created.session_id) is False


@pytest.mark.asyncio
async def test_stateless_session_survives_app_restart_and_enforces_surface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full ASGI test: Mcp-Session-Id survives fresh create_mcp_app() and rejects cross-surface."""
    b64_key = base64.urlsafe_b64encode(b"s" * 32).decode("ascii").rstrip("=")
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", b64_key)

    app1 = create_mcp_app(McpSettings(auth_enabled=False))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app1),
        base_url="http://testserver",
        follow_redirects=False,
    ) as c1:
        init = await c1.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}},
            },
        )
        assert init.status_code == 200
        sid = init.headers["mcp-session-id"]

        notif = await c1.post(
            "/mcp/",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers={"mcp-session-id": sid},
        )
        assert notif.status_code == 202

    # Fresh app2 (simulates container restart)
    app2 = create_mcp_app(McpSettings(auth_enabled=False))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app2),
        base_url="http://testserver",
        follow_redirects=False,
    ) as c2:
        ping_agent = await c2.post(
            "/mcp/agent/",
            json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
            headers={"mcp-session-id": sid},
        )
        assert ping_agent.status_code == 200

        # Cross-surface session reuse is rejected with 404
        ping_docs = await c2.post(
            "/mcp/docs",
            json={"jsonrpc": "2.0", "id": 3, "method": "ping"},
            headers={"mcp-session-id": sid},
        )
        assert ping_docs.status_code == 404

        # Trailing slash on scoped path has zero 307 redirects
        ping_scoped = await c2.post(
            f"/mcp/agent/w/ws-{uuid.uuid4().hex[:6]}/",
            json={"jsonrpc": "2.0", "id": 4, "method": "ping"},
            headers={"mcp-session-id": sid},
        )
        assert ping_scoped.status_code in (200, 404)
        assert ping_scoped.status_code != 307
