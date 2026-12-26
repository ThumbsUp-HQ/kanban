# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & non-regression tests for KAN-809 (SEC-MCP-002: multi-project scoping)."""

from __future__ import annotations

import base64
import time
import uuid
from typing import Any

import httpx
import pytest
import yaml
from fastapi import FastAPI, Request
from joserfc import jwt

from kanban.oauth.jwt import _get_signing_eckey
from mcp.app import create_mcp_app
from mcp.auth import McpAuthContext, McpAuthMiddleware, _non_uuid_upper_keys
from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import KanbanApiClient
from mcp.registry import Surface, ToolRegistry, ToolSpec
from mcp.scoping import (
    ConnectionScope,
    CredentialBoundary,
    ScopeMode,
    compute_session_fingerprint,
    enforce_credential_boundary_on_tool_call,
    intersect_key_and_connection_scope,
    parse_connection_scope,
)
from mcp.settings import McpSettings


def _build_scoping_middleware_app(
    introspect_payload: dict[str, Any],
) -> httpx.AsyncClient:
    """Construct an ASGI test app wrapped with McpAuthMiddleware."""
    reg = ToolRegistry(Surface.AGENT)

    async def _echo_tool(args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "args": args}

    for tool_name in ("create_ticket", "read_ticket", "search_tickets"):
        reg.register(
            ToolSpec(
                name=tool_name,
                description=f"Test {tool_name}",
                surface=Surface.AGENT,
                input_schema={"type": "object"},
                handler=_echo_tool,
            )
        )
    reg.freeze()

    settings = McpSettings(mode="standalone_inprocess", auth_enabled=True)
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=introspect_payload))
    internal_client = KanbanApiClient(settings, transport=transport)
    base_app = create_mcp_app(settings, agent_registry=reg, internal_client=internal_client)
    mw = McpAuthMiddleware(
        base_app,
        surface=Surface.AGENT,
        internal_client=internal_client,
        settings=settings,
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=mw), base_url="http://test")


def _build_passthrough_auth_app(
    introspect_payload: dict[str, Any],
) -> httpx.AsyncClient:
    """Construct a minimal app capturing resolved connection_scope and mcp_auth."""
    app = FastAPI()

    @app.post("/mcp/agent")
    @app.post("/mcp/agent/w/{ws}")
    @app.post("/mcp/agent/w/{ws}/p/{proj}")
    async def _probe(request: Request) -> dict[str, Any]:
        scope: ConnectionScope = request.state.connection_scope
        auth: McpAuthContext = request.state.mcp_auth
        return {
            "mode": scope.mode.value,
            "workspace": scope.workspace_slug,
            "project_key": scope.project_key,
            "project_id": scope.project_id,
            "boundary_keys": sorted(auth.credential_boundary.project_key_allowlist)
            if auth.credential_boundary
            else [],
        }

    settings = McpSettings(mode="standalone_inprocess", auth_enabled=True)
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=introspect_payload))
    internal_client = KanbanApiClient(settings, transport=transport)
    mw = McpAuthMiddleware(
        app,
        surface=Surface.AGENT,
        internal_client=internal_client,
        settings=settings,
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=mw), base_url="http://test")


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_positive_single_and_multi_project_allowed_paths() -> None:
    """Case 1: Single-project global inheritance and explicit multi-project paths succeed."""
    ws_id = str(uuid.uuid4())
    proj_a_id = uuid.uuid4()
    proj_b_id = uuid.uuid4()

    # 1a. Single-project key inherits ScopeMode.PROJECT on global /mcp/agent
    single_ctx = McpAuthContext(
        token="kb_agt_single",  # noqa: S106
        token_sha256=b"s1",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read", "agent:write"}),
        workspace_id=ws_id,
        workspace_slug="acme",
        scope_tier="project",
        allowed_projects=[str(proj_a_id)],
        allowed_project_keys=["PRJA"],
    )
    inherited = intersect_key_and_connection_scope(single_ctx, ConnectionScope(ScopeMode.GLOBAL))
    assert inherited.is_project
    assert inherited.workspace_slug == "acme"
    assert inherited.project_key == "PRJA"
    assert inherited.project_id == str(proj_a_id)

    # 1b. Multi-project key connecting explicitly to /w/{ws}/p/PRJA and /w/{ws}/p/PRJB succeeds
    multi_ctx = McpAuthContext(
        token="kb_agt_multi",  # noqa: S106
        token_sha256=b"m1",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read", "agent:write"}),
        workspace_id=ws_id,
        workspace_slug="acme",
        scope_tier="project",
        allowed_projects=[str(proj_a_id), str(proj_b_id)],
        allowed_project_keys=["PRJA", "PRJB"],
        credential_boundary=CredentialBoundary(
            scope_tier="project",
            surface="agent",
            workspace_allowlist=frozenset({uuid.UUID(ws_id)}),
            project_allowlist=frozenset({proj_a_id, proj_b_id}),
            project_key_allowlist=frozenset({"PRJA", "PRJB"}),
        ),
    )
    for allowed_key in ("PRJA", "PRJB"):
        conn_scope = intersect_key_and_connection_scope(
            multi_ctx,
            ConnectionScope(ScopeMode.PROJECT, workspace_slug="acme", project_key=allowed_key),
        )
        assert conn_scope.is_project
        assert conn_scope.project_key == allowed_key

    # 1c. CredentialBoundary allows both UUIDs and canonical human keys on allowed projects
    boundary = multi_ctx.credential_boundary
    assert boundary is not None
    enforce_credential_boundary_on_tool_call("create_ticket", {"project": "PRJA"}, boundary)
    enforce_credential_boundary_on_tool_call("create_ticket", {"project": "prjb"}, boundary)
    enforce_credential_boundary_on_tool_call("create_ticket", {"project": str(proj_a_id)}, boundary)
    enforce_credential_boundary_on_tool_call("read_ticket", {"identifier": "PRJB-42"}, boundary)

    # 1d. End-to-end middleware accepts multi-project key on explicit /w/acme/p/PRJA
    async with _build_passthrough_auth_app(
        {
            "active": True,
            "principal_id": str(uuid.uuid4()),
            "workspace_id": ws_id,
            "workspace_slug": "acme",
            "surface": "agent",
            "scopes": ["agent:read", "agent:write"],
            "scope_tier": "project",
            "allowed_projects": [str(proj_a_id), str(proj_b_id)],
            "allowed_project_keys": ["PRJA", "PRJB"],
        }
    ) as client:
        resp = await client.post(
            "/mcp/agent/w/acme/p/PRJA",
            headers={"Authorization": "Bearer kb_agt_multi_allowed"},
            json={},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["mode"] == "PROJECT"
        assert body["project_key"] == "PRJA"
        assert body["boundary_keys"] == ["PRJA", "PRJB"]


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-MCP-002 Negative Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2a_multi_project_global_widening_blocked() -> None:
    """Case 2a: Multi-project keys cannot connect to global /mcp/{surface} or workspace mode."""
    ws_id = str(uuid.uuid4())
    proj_a = str(uuid.uuid4())
    proj_b = str(uuid.uuid4())

    # 1. With workspace_slug present (exact SEC-MCP-002 trace)
    multi_ctx = McpAuthContext(
        token="kb_agt_multi",  # noqa: S106
        token_sha256=b"m2",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read", "agent:write"}),
        workspace_id=ws_id,
        workspace_slug="acme",
        scope_tier="project",
        allowed_projects=[proj_a, proj_b],
        allowed_project_keys=["PRJA", "PRJB"],
    )
    with pytest.raises(KbMcpError) as exc_global:
        intersect_key_and_connection_scope(multi_ctx, ConnectionScope(ScopeMode.GLOBAL))
    assert exc_global.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    # 2. Without workspace_slug/workspace_id (token_ws=None must still block multi-project keys)
    multi_no_ws = McpAuthContext(
        token="kb_agt_multi_nows",  # noqa: S106
        token_sha256=b"m3",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        scope_tier="project",
        allowed_projects=[proj_a, proj_b],
    )
    with pytest.raises(KbMcpError) as exc_nows:
        intersect_key_and_connection_scope(multi_no_ws, ConnectionScope(ScopeMode.GLOBAL))
    assert exc_nows.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    # 3. End-to-end McpAuthMiddleware rejects global /mcp/agent and /mcp/agent/w/acme with 403
    async with _build_passthrough_auth_app(
        {
            "active": True,
            "principal_id": str(uuid.uuid4()),
            "workspace_id": ws_id,
            "workspace_slug": "acme",
            "surface": "agent",
            "scopes": ["agent:read", "agent:write"],
            "scope_tier": "project",
            "allowed_projects": [proj_a, proj_b],
            "allowed_project_keys": ["PRJA", "PRJB"],
        }
    ) as client:
        r_global = await client.post(
            "/mcp/agent",
            headers={"Authorization": "Bearer kb_agt_multi_global"},
            json={},
        )
        assert r_global.status_code == 403
        assert r_global.json()["error"] == "KEY_SCOPE_VIOLATION"

        r_ws = await client.post(
            "/mcp/agent/w/acme",
            headers={"Authorization": "Bearer kb_agt_multi_ws"},
            json={},
        )
        assert r_ws.status_code == 403
        assert r_ws.json()["error"] == "KEY_SCOPE_VIOLATION"

        r_foreign = await client.post(
            "/mcp/agent/w/acme/p/FORBIDDEN",
            headers={"Authorization": "Bearer kb_agt_multi_foreign"},
            json={},
        )
        assert r_foreign.status_code == 403
        assert r_foreign.json()["error"] == "KEY_SCOPE_VIOLATION"


@pytest.mark.asyncio
async def test_case_2b_boundary_allowlists_block_forbidden_human_keys() -> None:
    """Case 2b: _check_boundary_allowlists rejects forbidden human keys and unverified targets."""
    ws_id = uuid.uuid4()
    proj_a = uuid.uuid4()
    proj_b = uuid.uuid4()
    proj_forbidden = uuid.uuid4()

    # 1. Boundary with both UUID and human key allowlists blocks FORBIDDEN human/issue/UUID targets
    boundary_both = CredentialBoundary(
        scope_tier="project",
        surface="agent",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_a, proj_b}),
        project_key_allowlist=frozenset({"PRJA", "PRJB"}),
    )
    hostile_args_list: list[tuple[str, dict[str, Any]]] = [
        ("create_ticket", {"project": "FORBIDDEN", "summary": "x"}),
        ("create_ticket", {"project": "forbidden", "summary": "x"}),
        ("create_ticket", {"project_id": str(proj_forbidden), "summary": "x"}),
        ("read_ticket", {"identifier": "FORBIDDEN-1"}),
        ("read_ticket", {"identifier": "forbidden-99"}),
        ("create_ticket", {"project": "PRJA", "parent": "FORBIDDEN-2", "summary": "x"}),
        ("create_ticket", {"parent": "FORBIDDEN-2", "summary": "x"}),
        ("transition_ticket", {"ticket": "FORBIDDEN-3"}),
        ("update", {"id": "FORBIDDEN-4"}),
    ]
    for tool_name, args in hostile_args_list:
        with pytest.raises(KbMcpError) as exc_b:
            enforce_credential_boundary_on_tool_call(tool_name, args, boundary_both)
        assert exc_b.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    # 2. UUID-only boundary fails closed on unverified human project/issue keys
    boundary_uuid_only = CredentialBoundary(
        scope_tier="project",
        surface="agent",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_a, proj_b}),
    )
    enforce_credential_boundary_on_tool_call(
        "create_ticket", {"project": str(proj_a)}, boundary_uuid_only
    )
    for unverified_args in (
        {"project": "FORBIDDEN"},
        {"identifier": "FORBIDDEN-1"},
        {"project": str(proj_forbidden)},
    ):
        with pytest.raises(KbMcpError) as exc_u:
            enforce_credential_boundary_on_tool_call(
                "read_ticket", unverified_args, boundary_uuid_only
            )
        assert exc_u.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    # 3. End-to-end JSON-RPC tool call rejects FORBIDDEN-1 when boundary is active
    async with _build_scoping_middleware_app(
        {
            "active": True,
            "principal_id": str(uuid.uuid4()),
            "workspace_id": str(ws_id),
            "workspace_slug": "acme",
            "surface": "agent",
            "scopes": ["agent:read", "agent:write"],
            "scope_tier": "project",
            "allowed_projects": [str(proj_a), str(proj_b)],
            "allowed_project_keys": ["PRJA", "PRJB"],
        }
    ) as client:
        init_resp = await client.post(
            "/mcp/agent/w/acme/p/PRJA",
            headers={"Authorization": "Bearer kb_agt_rpc_multi"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "sec-test", "version": "1.0"},
                },
            },
        )
        assert init_resp.status_code == 200
        sid = init_resp.headers["mcp-session-id"]

        ok_call = await client.post(
            "/mcp/agent/w/acme/p/PRJA",
            headers={"Authorization": "Bearer kb_agt_rpc_multi", "Mcp-Session-Id": sid},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "read_ticket", "arguments": {"identifier": "PRJA-7"}},
            },
        )
        assert ok_call.status_code == 200
        assert ok_call.json()["result"].get("isError") is not True

        bad_call = await client.post(
            "/mcp/agent/w/acme/p/PRJA",
            headers={"Authorization": "Bearer kb_agt_rpc_multi", "Mcp-Session-Id": sid},
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "read_ticket", "arguments": {"identifier": "FORBIDDEN-1"}},
            },
        )
        assert bad_call.status_code == 200
        err_doc = yaml.safe_load(bad_call.json()["result"]["content"][0]["text"])
        assert err_doc["error"]["code"] in (
            "CONNECTION_SCOPE_VIOLATION",
            "KEY_SCOPE_VIOLATION",
        )


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_3_workload_jwt_and_human_key_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Case 3: Workload JWT fast-path and human-key introspection preserve scoping parity."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", base64.urlsafe_b64encode(b"k" * 32).decode("ascii"))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", base64.urlsafe_b64encode(b"p" * 32).decode("ascii"))
    monkeypatch.setenv(
        "KANBAN_SESSION_HMAC_KEY", base64.urlsafe_b64encode(b"s" * 32).decode("ascii")
    )
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-sec-mcp-002")
    ws_id = str(uuid.uuid4())
    proj_a_id = str(uuid.uuid4())
    proj_b_id = str(uuid.uuid4())

    # 3a. Multi-project Workload JWT (UUIDs) blocked on global /mcp/agent
    eckey, kid = _get_signing_eckey()
    now = int(time.time())
    jwt_multi_uuid = jwt.encode(
        {"alg": "ES256", "typ": "JWT", "kid": kid},
        {
            "iss": "http://test",
            "sub": str(uuid.uuid4()),
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "scope": "agent:read agent:write",
            "ws": ws_id,
            "jti": str(uuid.uuid4()),
            "iat": now - 10,
            "exp": now + 3600,
            "token_kind": "workload",
            "allowed_projects": [proj_a_id, proj_b_id],
        },
        eckey,
    )
    async with _build_passthrough_auth_app(
        {
            "active": True,
            "principal_id": str(uuid.uuid4()),
            "workspace_id": ws_id,
            "surface": "agent",
            "scopes": ["agent:read", "agent:write"],
            "token_kind": "workload",
            "scope_tier": "project",
            "allowed_projects": [proj_a_id, proj_b_id],
            "allowed_project_ids": [proj_a_id, proj_b_id],
        }
    ) as client:
        r_glob = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {jwt_multi_uuid}"},
            json={},
        )
        assert r_glob.status_code == 403
        assert r_glob.json()["error"] == "KEY_SCOPE_VIOLATION"

    # 3b. Multi-project human keys in allowed_projects without allowed_project_keys
    async with _build_passthrough_auth_app(
        {
            "active": True,
            "principal_id": str(uuid.uuid4()),
            "workspace_id": ws_id,
            "workspace_slug": "acme",
            "surface": "agent",
            "scopes": ["agent:read"],
            "scope_tier": "project",
            "allowed_projects": ["PRJA", "PRJB"],
        }
    ) as client:
        r_ok = await client.post(
            "/mcp/agent/w/acme/p/PRJB",
            headers={"Authorization": "Bearer kb_agt_human_multi"},
            json={},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["boundary_keys"] == ["PRJA", "PRJB"]

        r_glob_human = await client.post(
            "/mcp/agent",
            headers={"Authorization": "Bearer kb_agt_human_multi"},
            json={},
        )
        assert r_glob_human.status_code == 403

    # 3c. _non_uuid_upper_keys extracts uppercase non-UUID keys cleanly
    assert _non_uuid_upper_keys([proj_a_id, " kanba ", "", "sec"]) == frozenset({"KANBA", "SEC"})
    assert _non_uuid_upper_keys(None) == frozenset()


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_case_4_boundary_limits_and_edge_branches() -> None:
    """Case 4: Empty/unverified project boundaries, workspace boundary, and edge cases."""
    ws_id = uuid.uuid4()
    ws_other = uuid.uuid4()
    proj_id = uuid.uuid4()

    # 4a. CredentialBoundary.allows_project & allows_project_key edge inputs
    b_proj_empty = CredentialBoundary(scope_tier="project")
    assert b_proj_empty.allows_project(None) is True
    assert b_proj_empty.allows_project(proj_id) is False
    assert b_proj_empty.allows_project("FORBIDDEN") is False
    assert b_proj_empty.allows_project_key(None) is True
    assert b_proj_empty.allows_project_key("   ") is False
    assert b_proj_empty.allows_project_key("FORBIDDEN") is False

    b_key_only = CredentialBoundary(
        scope_tier="project",
        project_key_allowlist=frozenset({"KANBA"}),
    )
    assert b_key_only.allows_project("kanba") is True
    assert b_key_only.allows_project("OTHER") is False
    assert b_key_only.allows_project(proj_id) is False

    b_ephemeral = CredentialBoundary(
        scope_tier="ephemeral",
        project_allowlist=frozenset({proj_id}),
    )
    assert b_ephemeral.allows_project_key("KAN") is True

    # 4b. Whitespace-only project argument falls back to identifier check and rejects FORBIDDEN-1
    with pytest.raises(KbMcpError) as exc_ws_proj:
        enforce_credential_boundary_on_tool_call(
            "read_ticket",
            {"project": "   ", "identifier": "FORBIDDEN-1"},
            b_key_only,
        )
    assert exc_ws_proj.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    # 4c. _validate_boundary_project & _validate_boundary_workspace edge rejections
    ctx_ws_boundary = McpAuthContext(
        token="t",  # noqa: S106
        token_sha256=b"h",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        workspace_id=str(ws_other),
        credential_boundary=CredentialBoundary(
            scope_tier="project",
            workspace_allowlist=frozenset({ws_id}),
            project_key_allowlist=frozenset({"KANBA"}),
        ),
    )
    with pytest.raises(KbMcpError) as exc_ws_b:
        intersect_key_and_connection_scope(
            ctx_ws_boundary,
            ConnectionScope(
                ScopeMode.WORKSPACE, workspace_slug="other", workspace_id=str(ws_other)
            ),
        )
    assert exc_ws_b.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    ctx_proj_key_only = McpAuthContext(
        token="t",  # noqa: S106
        token_sha256=b"h",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        workspace_slug="acme",
        credential_boundary=CredentialBoundary(
            scope_tier="project",
            project_key_allowlist=frozenset({"KANBA"}),
        ),
    )
    with pytest.raises(KbMcpError) as exc_pk_bad:
        intersect_key_and_connection_scope(
            ctx_proj_key_only,
            ConnectionScope(
                ScopeMode.PROJECT,
                workspace_slug="acme",
                project_key="OTHER",
                project_id=str(proj_id),
            ),
        )
    assert exc_pk_bad.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    with pytest.raises(KbMcpError) as exc_pk_missing:
        intersect_key_and_connection_scope(
            ctx_proj_key_only,
            ConnectionScope(ScopeMode.PROJECT, workspace_slug="acme", project_key=None),
        )
    assert exc_pk_missing.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    ctx_proj_uuid_boundary = McpAuthContext(
        token="t",  # noqa: S106
        token_sha256=b"h",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        workspace_slug="acme",
        credential_boundary=CredentialBoundary(
            scope_tier="project",
            project_allowlist=frozenset({proj_id}),
        ),
    )
    with pytest.raises(KbMcpError) as exc_p_uuid_bad:
        intersect_key_and_connection_scope(
            ctx_proj_uuid_boundary,
            ConnectionScope(
                ScopeMode.PROJECT,
                workspace_slug="acme",
                project_key="KANBA",
                project_id=str(uuid.uuid4()),
            ),
        )
    assert exc_p_uuid_bad.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    # 4d. Global mode with auth_ctx.project_id pinned
    ctx_pinned_proj_id = McpAuthContext(
        token="t",  # noqa: S106
        token_sha256=b"h",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        workspace_slug="acme",
        scope_tier="project",
        project_id=str(proj_id),
    )
    pinned_res = intersect_key_and_connection_scope(
        ctx_pinned_proj_id, ConnectionScope(ScopeMode.GLOBAL)
    )
    assert pinned_res.is_project
    assert pinned_res.project_id == str(proj_id)

    # 4e. parse_connection_scope and compute_session_fingerprint parity
    parsed = parse_connection_scope("/mcp/agent/w/acme/p/KANBA")
    assert parsed.is_project
    assert parsed.project_key == "KANBA"
    fp1 = compute_session_fingerprint(b"tok", b"acme", b"KANBA")
    fp2 = compute_session_fingerprint(b"tok", "acme", "KANBA")
    assert fp1 == fp2
