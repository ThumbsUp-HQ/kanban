# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for KAN-716 (SEC-MCP-011, CWE-613).

Validates that:
1. Authorized happy-path initialize -> tool/ping -> DELETE lifecycle and multi-worker
   stateless `mcss1.` session failover within `idle_ttl_s` work seamlessly across surfaces
   and scopes.
2. Cross-surface (`/mcp/agent -> /mcp/admin`), cross-token, missing-token, and cross-scope
   HTTP DELETE attempts fail closed (HTTP 404/400) without deleting or tombstoning the
   victim's active session; deleted `mcss1.` sessions cannot resurrect even under 10,000+
   unrelated DELETE floods; and idle-expired `mcss1.` sessions older than `idle_ttl_s`
   cannot resurrect on a fresh worker/store.
3. Environment & mode compatibility parity holds across `/mcp/agent`, `/mcp/docs`,
   `/mcp/admin`, `/w/<ws>/p/<proj>` scoped paths, stdio/CLI requests without `Origin`,
   explicit Origin enforcement, `auth_enabled=False`/`True`, and custom `SessionStore`.
4. Resource, concurrency, and boundary limits enforce tombstone memory bounds, expired-entry
   GC, exact `idle_ttl_s` boundary semantics, and thread/async concurrency under concurrent
   POST + unauthorized DELETE stress.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from typing import Any

import httpx
import pytest
from starlette.requests import Request

from mcp.app import create_mcp_app
from mcp.auth import McpAuthMiddleware
from mcp.internal_client import KanbanApiClient
from mcp.protocol import (
    PROTOCOL_VERSION,
    InMemorySessionStore,
    McpProtocolHandler,
    Session,
)
from mcp.registry import Surface, ToolRegistry, ToolSpec
from mcp.settings import McpSettings


def _build_agent_registry() -> ToolRegistry:
    """Create a frozen Agent ToolRegistry with a read-only echo tool."""
    reg = ToolRegistry(Surface.AGENT)
    reg.register(
        ToolSpec(
            name="ping_agent",
            description="Echo probe",
            surface=Surface.AGENT,
            input_schema={"type": "object", "properties": {"text": {"type": "string"}}},
            handler=lambda args: {"echo": args.get("text", "ok")},
        )
    )
    reg.freeze()
    return reg


def _build_docs_registry() -> ToolRegistry:
    """Create a frozen Docs ToolRegistry with a read-only search tool."""
    reg = ToolRegistry(Surface.DOCS)
    reg.register(
        ToolSpec(
            name="search",
            description="Docs search probe",
            surface=Surface.DOCS,
            input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
            handler=lambda args: {"hits": [args.get("query", "")]},
        )
    )
    reg.freeze()
    return reg


def _build_admin_registry() -> ToolRegistry:
    """Create a frozen Admin ToolRegistry with configure_workspace."""
    reg = ToolRegistry(Surface.ADMIN)
    reg.register(
        ToolSpec(
            name="configure_workspace",
            description="Workspace admin probe",
            surface=Surface.ADMIN,
            input_schema={
                "type": "object",
                "properties": {"action": {"type": "string"}},
            },
            handler=lambda args: {"status": "ok", "action": args.get("action", "get")},
        )
    )
    reg.freeze()
    return reg


def _mock_introspect_client(settings: McpSettings) -> KanbanApiClient:
    """Build an in-process KanbanApiClient authenticating multi-surface test tokens."""

    def _handler(req: httpx.Request) -> httpx.Response:
        if req.url.path != "/internal/v1/mcp/introspect":
            return httpx.Response(200, json={"ok": True})
        body = json.loads(req.content.decode("utf-8"))
        tok = str(body.get("token") or "")
        surface = str(body.get("surface") or "")
        if tok.startswith("kb_agt_011_") and surface == "agent":
            principal = tok.removeprefix("kb_agt_011_")
            return httpx.Response(
                200,
                json={
                    "active": True,
                    "key_id": f"00000000-0000-0000-0000-0000000001{len(principal):02d}",
                    "principal_id": f"user-{principal}",
                    "surface": "agent",
                    "scopes": ["agent:read", "agent:write"],
                    "token_kind": "api_key",
                    "scope_tier": "global",
                    "capability_mask": 255,
                },
            )
        if tok.startswith("kb_doc_011_") and surface == "docs":
            principal = tok.removeprefix("kb_doc_011_")
            return httpx.Response(
                200,
                json={
                    "active": True,
                    "key_id": f"00000000-0000-0000-0000-0000000002{len(principal):02d}",
                    "principal_id": f"user-{principal}",
                    "surface": "docs",
                    "scopes": ["docs:read"],
                    "token_kind": "api_key",
                    "scope_tier": "global",
                    "capability_mask": 255,
                },
            )
        if tok.startswith("kb_adm_011_") and surface == "admin":
            principal = tok.removeprefix("kb_adm_011_")
            return httpx.Response(
                200,
                json={
                    "active": True,
                    "key_id": f"00000000-0000-0000-0000-0000000003{len(principal):02d}",
                    "principal_id": f"admin-{principal}",
                    "surface": "admin",
                    "scopes": ["admin:read", "admin:write"],
                    "token_kind": "api_key",
                    "aal_level": 2,
                    "scope_tier": "global",
                    "capability_mask": 255,
                },
            )
        return httpx.Response(200, json={"active": False, "reason": "SURFACE_KEY_MISMATCH"})

    return KanbanApiClient(settings, transport=httpx.MockTransport(_handler))


def _build_authenticated_app(
    *,
    settings: McpSettings | None = None,
    session_ttl_s: float = 3600.0,
) -> tuple[McpAuthMiddleware, Any]:
    """Create McpAuthMiddleware wrapping create_mcp_app with isolated test registries."""
    eff_settings = settings or McpSettings(
        mode="standalone_inprocess",
        auth_enabled=True,
        session_ttl_s=session_ttl_s,
    )
    client = _mock_introspect_client(eff_settings)
    inner_app = create_mcp_app(
        McpSettings(
            mode=eff_settings.mode,
            auth_enabled=False,
            allowed_origins=eff_settings.allowed_origins,
            session_ttl_s=eff_settings.session_ttl_s,
            max_sessions=eff_settings.max_sessions,
        ),
        internal_client=client,
        agent_registry=_build_agent_registry(),
        docs_registry=_build_docs_registry(),
        admin_registry=_build_admin_registry(),
    )
    return (
        McpAuthMiddleware(
            inner_app,
            internal_client=client,
            settings=eff_settings,
        ),
        inner_app,
    )


def _init_payload(req_id: int = 1) -> dict[str, Any]:
    """Return a valid MCP initialize JSON-RPC request body."""
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "sec-mcp-011", "version": "1.0"},
        },
    }


def _sign_mcss1(payload: dict[str, Any], hmac_key: bytes) -> str:
    """Mint a signed mcss1. token from an arbitrary payload dict for boundary tests."""
    payload_b64 = (
        base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        )
        .decode("ascii")
        .rstrip("=")
    )
    sig = hmac.new(hmac_key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"mcss1.{payload_b64}.{sig_b64}"


# ==============================================================================
# Category 1: Authorized Happy-Path Non-Regression
# ==============================================================================


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Owning initialize -> tool call -> DELETE and multi-worker mcss1. failover succeed."""
    b64_key = base64.urlsafe_b64encode(b"h" * 32).decode("ascii").rstrip("=")
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", b64_key)

    auth_app, _ = _build_authenticated_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=auth_app),
        base_url="http://testserver",
    ) as client:
        cases = [
            ("/mcp/agent", "kb_agt_011_alice", "ping_agent", {"text": "hi"}),
            ("/mcp/docs/w/acme", "kb_doc_011_alice", "search", {"query": "kanban"}),
            (
                "/mcp/admin/w/acme/p/KAN",
                "kb_adm_011_alice",
                "configure_workspace",
                {"action": "get"},
            ),
        ]
        for mount, token, tool_name, tool_args in cases:
            headers = {"Authorization": f"Bearer {token}"}
            r_init = await client.post(mount, headers=headers, json=_init_payload(1))
            assert r_init.status_code == 200
            sid = r_init.headers["mcp-session-id"]
            assert sid.startswith("mcss1.")

            r_call = await client.post(
                mount,
                headers={**headers, "Mcp-Session-Id": sid},
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": tool_name, "arguments": tool_args},
                },
            )
            assert r_call.status_code == 200
            assert r_call.json()["result"]["isError"] is False

            # Owning caller DELETE on same surface/token/scope succeeds with 204
            r_del = await client.delete(
                mount,
                headers={**headers, "Mcp-Session-Id": sid},
            )
            assert r_del.status_code == 204

            # Session cannot be reused after owning DELETE
            r_reuse = await client.post(
                mount,
                headers={**headers, "Mcp-Session-Id": sid},
                json={"jsonrpc": "2.0", "id": 3, "method": "ping"},
            )
            assert r_reuse.status_code == 404

    # Multi-worker stateless failover within idle_ttl_s works across fresh stores & apps
    clock_now = [1_700_000_000.0]
    hmac_key = b"w" * 32
    worker_a = InMemorySessionStore(
        idle_ttl_s=3600.0,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    tok_sha = hashlib.sha256(b"alice-tok").digest()
    fp = hashlib.sha256(b"alice-fp").digest()
    sess = worker_a.create_session(
        Surface.AGENT,
        token_sha256=tok_sha,
        scope_fingerprint=fp,
        protocol_version=PROTOCOL_VERSION,
    )

    clock_now[0] += 1800.0  # Well within idle_ttl_s (3600s)
    worker_b = InMemorySessionStore(
        idle_ttl_s=3600.0,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    recovered = worker_b.get_session(sess.session_id)
    assert recovered is not None
    assert recovered.surface == Surface.AGENT
    assert recovered.token_sha256 == tok_sha
    assert recovered.scope_fingerprint == fp
    assert worker_b.delete_session(sess.session_id) is True
    assert worker_b.get_session(sess.session_id) is None

    # Full ASGI app restart failover + owning DELETE on app2
    auth_app1, _ = _build_authenticated_app()
    auth_app2, _ = _build_authenticated_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=auth_app1),
        base_url="http://testserver",
    ) as c1:
        r_i = await c1.post(
            "/mcp/agent/w/acme/p/KAN",
            headers={"Authorization": "Bearer kb_agt_011_bob"},
            json=_init_payload(1),
        )
        assert r_i.status_code == 200
        failover_sid = r_i.headers["mcp-session-id"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=auth_app2),
        base_url="http://testserver",
    ) as c2:
        r_p = await c2.post(
            "/mcp/agent/w/acme/p/KAN",
            headers={"Authorization": "Bearer kb_agt_011_bob", "Mcp-Session-Id": failover_sid},
            json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        )
        assert r_p.status_code == 200
        r_d = await c2.delete(
            "/mcp/agent/w/acme/p/KAN",
            headers={"Authorization": "Bearer kb_agt_011_bob", "Mcp-Session-Id": failover_sid},
        )
        assert r_d.status_code == 204
        r_after = await c2.post(
            "/mcp/agent/w/acme/p/KAN",
            headers={"Authorization": "Bearer kb_agt_011_bob", "Mcp-Session-Id": failover_sid},
            json={"jsonrpc": "2.0", "id": 3, "method": "ping"},
        )
        assert r_after.status_code == 404


# ==============================================================================
# Category 2: Exploit / Bypass Closure (SEC-MCP-011, CWE-613)
# ==============================================================================


async def _assert_cross_surface_and_token_delete_blocked(
    client: httpx.AsyncClient,
    inner_app: Any,  # noqa: ANN401
    admin_sid: str,
    agent_scoped_sid: str,
) -> None:
    """Verify cross-surface, cross-token, cross-scope, and unauthenticated DELETE fail closed."""
    adm_headers = {"Authorization": "Bearer kb_adm_011_victim"}
    agt_headers = {"Authorization": "Bearer kb_agt_011_victim"}

    # Cross-surface DELETE (/mcp/agent & /mcp/docs -> /mcp/admin session) fails closed
    for mount, atk_tok in (
        ("/mcp/agent", "kb_agt_011_attacker"),
        ("/mcp/docs", "kb_doc_011_attacker"),
    ):
        r_xsurf = await client.delete(
            mount,
            headers={"Authorization": f"Bearer {atk_tok}", "Mcp-Session-Id": admin_sid},
        )
        assert r_xsurf.status_code == 404
        assert b"Session bound to different surface" in r_xsurf.content

    r_adm_ping = await client.post(
        "/mcp/admin",
        headers={**adm_headers, "Mcp-Session-Id": admin_sid},
        json={"jsonrpc": "2.0", "id": 3, "method": "ping"},
    )
    assert r_adm_ping.status_code == 200

    # Cross-token DELETE on same surface fails closed without deleting victim session
    r_xtok = await client.delete(
        "/mcp/agent/w/acme/p/PROJ1",
        headers={
            "Authorization": "Bearer kb_agt_011_attacker",
            "Mcp-Session-Id": agent_scoped_sid,
        },
    )
    assert r_xtok.status_code == 404
    assert b"Session bound to different token" in r_xtok.content

    # Cross-scope DELETE with same owning token fails closed without deleting session
    for wrong_scope_mount in ("/mcp/agent/w/acme/p/PROJ2", "/mcp/agent/w/acme", "/mcp/agent"):
        r_xscope = await client.delete(
            wrong_scope_mount,
            headers={**agt_headers, "Mcp-Session-Id": agent_scoped_sid},
        )
        assert r_xscope.status_code == 404
        assert b"Session bound to different scope" in r_xscope.content

    r_conflict = await client.delete(
        "/mcp/agent/w/acme/p/PROJ1",
        headers={
            **agt_headers,
            "Mcp-Session-Id": agent_scoped_sid,
            "X-Workspace-Slug": "evil-ws",
        },
    )
    assert r_conflict.status_code == 400

    r_agt_call = await client.post(
        "/mcp/agent/w/acme/p/PROJ1",
        headers={**agt_headers, "Mcp-Session-Id": agent_scoped_sid},
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "ping_agent", "arguments": {"text": "still-alive"}},
        },
    )
    assert r_agt_call.status_code == 200
    assert "still-alive" in r_agt_call.text

    # Missing Authorization header against token-bound session on auth_enabled=False
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=inner_app),
        base_url="http://testserver",
    ) as raw_client:
        r_no_tok = await raw_client.delete(
            "/mcp/agent/w/acme/p/PROJ1",
            headers={"Mcp-Session-Id": agent_scoped_sid},
        )
        assert r_no_tok.status_code == 404
        assert b"Session bound to different token" in r_no_tok.content


def _assert_stateless_resurrection_blocked() -> None:
    """Verify deleted mcss1. survives 12,000 DELETE floods and idle-expired mcss1. stays dead."""
    clock_now = [1_700_000_000.0]
    hmac_key = b"t" * 32
    flood_store = InMemorySessionStore(
        idle_ttl_s=3600.0,
        max_sessions=100,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    victim_sess = flood_store.create_session(
        Surface.AGENT,
        token_sha256=b"v" * 32,
        scope_fingerprint=b"f" * 32,
    )
    unrelated_alive = flood_store.create_session(
        Surface.AGENT,
        token_sha256=b"a" * 32,
        scope_fingerprint=b"g" * 32,
    )
    assert flood_store.delete_session(victim_sess.session_id) is True
    assert flood_store.get_session(victim_sess.session_id) is None

    for _ in range(12_000):
        noise = flood_store.create_session(Surface.AGENT)
        assert flood_store.delete_session(noise.session_id) is True

    assert flood_store.peek_session(victim_sess.session_id) is None
    assert flood_store.get_session(victim_sess.session_id) is None
    assert flood_store.delete_session(victim_sess.session_id) is False
    assert flood_store.get_session(unrelated_alive.session_id) is not None

    short_clock = [2_000_000.0]
    worker1 = InMemorySessionStore(
        idle_ttl_s=60.0,
        stateless_max_age_s=86400.0,
        clock=lambda: short_clock[0],
        hmac_key=hmac_key,
    )
    short_sess = worker1.create_session(Surface.AGENT)
    short_clock[0] += 61.0
    worker2 = InMemorySessionStore(
        idle_ttl_s=60.0,
        stateless_max_age_s=86400.0,
        clock=lambda: short_clock[0],
        hmac_key=hmac_key,
    )
    assert worker2.get_session(short_sess.session_id) is None
    assert worker2.delete_session(short_sess.session_id) is False

    default_clock = [3_000_000.0]
    w_def1 = InMemorySessionStore(clock=lambda: default_clock[0], hmac_key=hmac_key)
    def_sess = w_def1.create_session(Surface.ADMIN)
    default_clock[0] += 3601.0
    w_def2 = InMemorySessionStore(clock=lambda: default_clock[0], hmac_key=hmac_key)
    assert w_def2.get_session(def_sess.session_id) is None


@pytest.mark.asyncio
async def test_case_2_sec_mcp_011_exploit_closure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cross-surface/token/scope DELETEs fail closed without harming victim; mcss1. stays dead."""
    b64_key = base64.urlsafe_b64encode(b"z" * 32).decode("ascii").rstrip("=")
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", b64_key)

    auth_app, inner_app = _build_authenticated_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=auth_app),
        base_url="http://testserver",
    ) as client:
        r_adm = await client.post(
            "/mcp/admin",
            headers={"Authorization": "Bearer kb_adm_011_victim"},
            json=_init_payload(1),
        )
        assert r_adm.status_code == 200
        admin_sid = r_adm.headers["mcp-session-id"]

        r_agt = await client.post(
            "/mcp/agent/w/acme/p/PROJ1",
            headers={"Authorization": "Bearer kb_agt_011_victim"},
            json=_init_payload(2),
        )
        assert r_agt.status_code == 200
        agent_scoped_sid = r_agt.headers["mcp-session-id"]

        await _assert_cross_surface_and_token_delete_blocked(
            client, inner_app, admin_sid, agent_scoped_sid
        )

    # Uncached cross-surface DELETE on fresh worker does NOT pollute _sessions or evict
    fresh_auth_app, fresh_inner = _build_authenticated_app()
    assert len(fresh_inner.state.session_store._sessions) == 0  # noqa: SLF001
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=fresh_auth_app),
        base_url="http://testserver",
    ) as fresh_client:
        r_uncached_xsurf = await fresh_client.delete(
            "/mcp/docs",
            headers={
                "Authorization": "Bearer kb_doc_011_attacker",
                "Mcp-Session-Id": admin_sid,
            },
        )
        assert r_uncached_xsurf.status_code == 404
        assert len(fresh_inner.state.session_store._sessions) == 0  # noqa: SLF001

    _assert_stateless_resurrection_blocked()


# ==============================================================================
# Category 3: Environment & Mode Compatibility Parity
# ==============================================================================


@pytest.mark.asyncio
async def test_case_3_environment_and_mode_compatibility_parity() -> None:
    """Verify Origin/stdio parity, auth_enabled=False binding, and custom SessionStore."""
    # 3a. Disallowed Origin on DELETE returns 403 WITHOUT deleting the session;
    #     requests without Origin (stdio/CLI) and allowed Origin succeed.
    origin_settings = McpSettings(
        mode="standalone_inprocess",
        auth_enabled=False,
        allowed_origins=["https://ui.kanban.local"],
    )
    origin_app = create_mcp_app(origin_settings, agent_registry=_build_agent_registry())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=origin_app),
        base_url="http://testserver",
    ) as client:
        tok_hdr = {"Authorization": "Bearer stdio-cli-token"}
        r_init = await client.post(
            "/mcp/agent/w/ws1/p/P1",
            headers=tok_hdr,  # No Origin (CLI/stdio)
            json=_init_payload(1),
        )
        assert r_init.status_code == 200
        cli_sid = r_init.headers["mcp-session-id"]

        # Disallowed Origin on DELETE -> 403, session stays intact
        r_bad_origin = await client.delete(
            "/mcp/agent/w/ws1/p/P1",
            headers={**tok_hdr, "Mcp-Session-Id": cli_sid, "Origin": "https://evil.example"},
        )
        assert r_bad_origin.status_code == 403

        # Allowed Origin on DELETE -> 204
        r_ok_origin = await client.delete(
            "/mcp/agent/w/ws1/p/P1",
            headers={
                **tok_hdr,
                "Mcp-Session-Id": cli_sid,
                "Origin": "https://ui.kanban.local",
            },
        )
        assert r_ok_origin.status_code == 204

    # 3b. Custom SessionStore without peek_session() still enforces binding on DELETE
    class _MinimalStore:
        def __init__(self) -> None:
            self.sessions: dict[str, Session] = {}
            self.deleted: list[str] = []

        def create_session(
            self,
            surface: Surface,
            *,
            token_sha256: bytes | None = None,
            scope_fingerprint: bytes | None = None,
            protocol_version: str = PROTOCOL_VERSION,
        ) -> Session:
            sess = Session(
                session_id="custom-011",
                surface=surface,
                created_at_s=100.0,
                last_seen_s=100.0,
                token_sha256=token_sha256,
                scope_fingerprint=scope_fingerprint,
                protocol_version=protocol_version,
            )
            self.sessions[sess.session_id] = sess
            return sess

        def get_session(self, session_id: str) -> Session | None:
            return self.sessions.get(session_id)

        def touch_session(self, session_id: str) -> None:
            pass

        def delete_session(self, session_id: str) -> bool:
            if session_id in self.sessions:
                self.sessions.pop(session_id)
                self.deleted.append(session_id)
                return True
            return False

    custom_store = _MinimalStore()
    handler_admin = McpProtocolHandler(
        Surface.ADMIN,
        _build_admin_registry(),
        custom_store,
        McpSettings(auth_enabled=False),
    )
    handler_agent = McpProtocolHandler(
        Surface.AGENT,
        _build_agent_registry(),
        custom_store,
        McpSettings(auth_enabled=False),
    )
    created = custom_store.create_session(
        Surface.ADMIN,
        token_sha256=hashlib.sha256(b"adm-tok").digest(),
    )
    xsurf_req = Request(
        {
            "type": "http",
            "method": "DELETE",
            "path": "/mcp/agent",
            "headers": [
                (b"mcp-session-id", created.session_id.encode("ascii")),
                (b"authorization", b"Bearer adm-tok"),
            ],
        }
    )
    xsurf_resp = handler_agent._handle_delete_session(xsurf_req)  # noqa: SLF001
    assert xsurf_resp.status_code == 404
    assert created.session_id in custom_store.sessions

    owner_del_req = Request(
        {
            "type": "http",
            "method": "DELETE",
            "path": "/mcp/admin",
            "headers": [
                (b"mcp-session-id", created.session_id.encode("ascii")),
                (b"authorization", b"Bearer adm-tok"),
            ],
        }
    )
    owner_del_resp = handler_admin._handle_delete_session(owner_del_req)  # noqa: SLF001
    assert owner_del_resp.status_code == 204
    assert custom_store.deleted == [created.session_id]

    # Race between peek_session and delete_session returning False triggers 404 safely
    class _RacyStore(_MinimalStore):
        def delete_session(self, _session_id: str) -> bool:
            return False

    racy_store = _RacyStore()
    racy_sess = racy_store.create_session(Surface.AGENT)
    racy_handler = McpProtocolHandler(
        Surface.AGENT,
        _build_agent_registry(),
        racy_store,
        McpSettings(auth_enabled=False),
    )
    racy_req = Request(
        {
            "type": "http",
            "method": "DELETE",
            "path": "/mcp/agent",
            "headers": [(b"mcp-session-id", racy_sess.session_id.encode("ascii"))],
        }
    )
    assert racy_handler._handle_delete_session(racy_req).status_code == 404  # noqa: SLF001


# ==============================================================================
# Category 4: Resource, Concurrency & Boundary Limits
# ==============================================================================


def _assert_tombstone_eviction_branches(clock_now: list[float], hmac_key: bytes) -> None:
    """Verify malformed token, idle-expired peek, stale heap skip, and equal-iat cutoff."""
    capped_store = InMemorySessionStore(
        idle_ttl_s=3600.0,
        max_sessions=5,
        max_tombstones=20,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    first_deleted = capped_store.create_session(Surface.AGENT)
    assert capped_store.delete_session(first_deleted.session_id) is True
    for _ in range(60):
        clock_now[0] += 0.1
        extra = capped_store.create_session(Surface.AGENT)
        assert capped_store.delete_session(extra.session_id) is True
        assert len(capped_store._terminated) <= 20  # noqa: SLF001
    assert capped_store.get_session(first_deleted.session_id) is None

    nan_token = _sign_mcss1(
        {"v": 1, "s": "agent", "pv": PROTOCOL_VERSION, "iat": float("nan")},
        hmac_key,
    )
    assert capped_store.get_session(nan_token) is None
    bad_field_token = _sign_mcss1(
        {"v": 1, "s": "agent", "pv": PROTOCOL_VERSION, "iat": clock_now[0], "t": 12345},
        hmac_key,
    )
    assert capped_store.get_session(bad_field_token) is None
    bad_types_tok = _sign_mcss1({"v": 1, "s": 123, "pv": PROTOCOL_VERSION, "iat": 1}, hmac_key)
    assert capped_store.get_session(bad_types_tok) is None
    bad_iat_tok = _sign_mcss1({"v": 1, "s": "agent", "pv": PROTOCOL_VERSION, "iat": True}, hmac_key)
    assert capped_store.get_session(bad_iat_tok) is None
    bad_surf_tok = _sign_mcss1(
        {"v": 1, "s": "bogus", "pv": PROTOCOL_VERSION, "iat": clock_now[0]}, hmac_key
    )
    assert capped_store.get_session(bad_surf_tok) is None
    raw_bad_b64 = base64.urlsafe_b64encode(b"{not-json").decode("ascii").rstrip("=")
    bad_sig = (
        base64.urlsafe_b64encode(
            hmac.new(hmac_key, raw_bad_b64.encode("ascii"), hashlib.sha256).digest()
        )
        .decode("ascii")
        .rstrip("=")
    )
    assert capped_store.get_session(f"mcss1.{raw_bad_b64}.{bad_sig}") is None

    manual_sess = Session(
        session_id="legacy-non-stateless-id",
        surface=Surface.AGENT,
        created_at_s=clock_now[0],
        last_seen_s=clock_now[0],
    )
    capped_store._sessions[manual_sess.session_id] = manual_sess  # noqa: SLF001
    assert capped_store.delete_session(manual_sess.session_id) is True
    assert capped_store.get_session(manual_sess.session_id) is None

    expired_manual = Session(
        session_id="expired-manual-id",
        surface=Surface.AGENT,
        created_at_s=clock_now[0] - 5000.0,
        last_seen_s=clock_now[0] - 5000.0,
    )
    capped_store._sessions[expired_manual.session_id] = expired_manual  # noqa: SLF001
    capped_store._sessions["idle-peek-id"] = Session(  # noqa: SLF001
        session_id="idle-peek-id",
        surface=Surface.AGENT,
        created_at_s=clock_now[0] - 5000.0,
        last_seen_s=clock_now[0] - 5000.0,
    )
    assert capped_store.peek_session("idle-peek-id") is None

    mini_store = InMemorySessionStore(
        idle_ttl_s=3600.0,
        max_sessions=10,
        max_tombstones=2,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    mini_store._record_tombstone(  # noqa: SLF001
        "legacy-a",
        expires_at=clock_now[0] + 10.0,
        now=clock_now[0],
        is_stateless=False,
    )
    mini_store._record_tombstone(  # noqa: SLF001
        "legacy-a",
        expires_at=clock_now[0] + 20.0,
        now=clock_now[0],
        is_stateless=False,
    )
    s_same_1 = mini_store.create_session(Surface.AGENT)
    s_same_2 = mini_store.create_session(Surface.AGENT)
    assert mini_store.delete_session(s_same_1.session_id) is True
    assert mini_store.delete_session(s_same_2.session_id) is True
    assert mini_store.delete_session(mini_store.create_session(Surface.AGENT).session_id) is True
    assert len(mini_store._terminated) <= 2  # noqa: SLF001
    assert capped_store.delete_session(expired_manual.session_id) is False


def _assert_tombstone_bounds_and_gc() -> None:
    """Verify exact idle_ttl_s boundary and expired tombstone GC."""
    clock_now = [1000.0]
    hmac_key = b"b" * 32

    s_a = InMemorySessionStore(
        idle_ttl_s=60.0,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    sess_alive = s_a.create_session(Surface.AGENT)
    sess_del = s_a.create_session(Surface.AGENT)
    assert s_a.delete_session(sess_del.session_id) is True

    clock_now[0] = 1060.0
    s_b = InMemorySessionStore(
        idle_ttl_s=60.0,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    assert s_b.get_session(sess_alive.session_id) is not None
    assert s_a.get_session(sess_del.session_id) is None

    clock_now[0] = 1060.001
    s_c = InMemorySessionStore(
        idle_ttl_s=60.0,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    assert s_c.get_session(sess_alive.session_id) is None
    assert s_a.get_session(sess_del.session_id) is None
    assert len(s_a._terminated) == 0  # noqa: SLF001

    clock_now[0] = 5000.0
    gc_store = InMemorySessionStore(
        idle_ttl_s=60.0,
        max_sessions=50,
        clock=lambda: clock_now[0],
        hmac_key=hmac_key,
    )
    for _ in range(300):
        s = gc_store.create_session(Surface.DOCS)
        assert gc_store.delete_session(s.session_id) is True
    assert len(gc_store._terminated) == 300  # noqa: SLF001

    clock_now[0] = 5061.0
    fresh_s = gc_store.create_session(Surface.DOCS)
    assert gc_store.delete_session(fresh_s.session_id) is True
    assert len(gc_store._terminated) == 1  # noqa: SLF001

    _assert_tombstone_eviction_branches(clock_now, hmac_key)


@pytest.mark.asyncio
async def test_case_4_resource_concurrency_and_boundary_limits() -> None:
    """Verify tombstone GC, max_tombstones bounds, exact idle_ttl_s, and concurrent stress."""
    _assert_tombstone_bounds_and_gc()

    auth_app, _ = _build_authenticated_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=auth_app),
        base_url="http://testserver",
    ) as client:
        victim_hdr = {"Authorization": "Bearer kb_agt_011_concurrent_victim"}
        r_init = await client.post("/mcp/agent/w/acme", headers=victim_hdr, json=_init_payload(1))
        assert r_init.status_code == 200
        victim_sid = r_init.headers["mcp-session-id"]

        async def _victim_ping(idx: int) -> int:
            res = await client.post(
                "/mcp/agent/w/acme",
                headers={**victim_hdr, "Mcp-Session-Id": victim_sid},
                json={"jsonrpc": "2.0", "id": idx, "method": "ping"},
            )
            return res.status_code

        async def _attacker_delete(kind: int) -> int:
            mode = kind % 4
            if mode == 0:
                res = await client.delete(
                    "/mcp/admin",
                    headers={
                        "Authorization": "Bearer kb_adm_011_concurrent_atk",
                        "Mcp-Session-Id": victim_sid,
                    },
                )
            elif mode == 1:
                res = await client.delete(
                    "/mcp/docs",
                    headers={
                        "Authorization": "Bearer kb_doc_011_concurrent_atk",
                        "Mcp-Session-Id": victim_sid,
                    },
                )
            elif mode == 2:
                res = await client.delete(
                    "/mcp/agent/w/acme",
                    headers={
                        "Authorization": "Bearer kb_agt_011_concurrent_atk",
                        "Mcp-Session-Id": victim_sid,
                    },
                )
            else:
                res = await client.delete(
                    "/mcp/agent/w/other",
                    headers={**victim_hdr, "Mcp-Session-Id": victim_sid},
                )
            return res.status_code

        tasks = [
            *[_victim_ping(i) for i in range(25)],
            *[_attacker_delete(i) for i in range(25)],
        ]
        results = await asyncio.gather(*tasks)
        assert results[:25] == [200] * 25
        assert results[25:] == [404] * 25

        # Owning DELETE succeeds after stress and terminates the session
        r_final_del = await client.delete(
            "/mcp/agent/w/acme",
            headers={**victim_hdr, "Mcp-Session-Id": victim_sid},
        )
        assert r_final_del.status_code == 204
        r_post_del = await client.post(
            "/mcp/agent/w/acme",
            headers={**victim_hdr, "Mcp-Session-Id": victim_sid},
            json={"jsonrpc": "2.0", "id": 999, "method": "ping"},
        )
        assert r_post_del.status_code == 404
