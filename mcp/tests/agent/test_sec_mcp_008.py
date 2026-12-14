# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for KAN-678 (SEC-MCP-008, CWE-287).

Validates that:
1. McpIntrospectResponse defaults aal_level=1 and populates aal_level=2 strictly
   from verified AAL2 credentials/provenance.
2. McpAuthMiddleware strips untrusted client X-KB-AAL-Level, X-KB-Scopes, and
   X-KB-Subject-Token headers and fails closed to aal_level=1 when absent/invalid.
3. McpProtocolHandler defaults unauthenticated/fallback aal_level=1 and NEVER
   allows X-KB-AAL-Level or X-KB-Scopes to overwrite an authenticated auth_context
   or escalate when auth_enabled=True (only permitting isolated auth_enabled=False
   unit harnesses with no bound auth_context).
4. destructive_lifecycle rejects ctx.aal_level < 2 deterministically and cannot be
   bypassed with X-KB-AAL-Level: 2.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import yaml
from fastapi import FastAPI
from pydantic import ValidationError
from starlette.requests import Request

from kanban.api.internal.mcp_introspect import McpIntrospectResponse
from kanban.api.internal.mcp_introspect import router as introspect_router
from kanban.security.boundary import CredentialBoundary
from kanban.security.mcp_keys import McpIntrospectionResult
from kanban.security.service_auth import create_internal_service_auth_header
from mcp.app import create_mcp_app
from mcp.auth import McpAuthContext, McpAuthMiddleware
from mcp.context import McpRequestContext, reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import KanbanApiClient
from mcp.protocol import InMemorySessionStore, McpProtocolHandler
from mcp.registry import Surface, ToolRegistry, ToolSpec
from mcp.settings import McpSettings
from mcp.surfaces.admin.configure_workspace import create_configure_workspace_tool
from mcp.surfaces.admin.destructive_lifecycle import (
    create_destructive_lifecycle_tool,
    destructive_lifecycle_handler,
)

if TYPE_CHECKING:
    from starlette.types import Receive, Scope, Send


def _build_admin_test_app(
    *,
    introspect_by_token: dict[str, dict[str, Any]],
    auth_enabled: bool = True,
    mode: Literal["mtls", "standalone_inprocess"] = "standalone_inprocess",
    recorded_admin_calls: list[tuple[str, dict[str, Any]]] | None = None,
) -> tuple[Any, KanbanApiClient]:
    """Construct an MCP app with /mcp/admin and /mcp/agent wired to mock introspection."""
    settings = McpSettings(mode=mode, auth_enabled=auth_enabled)

    def _transport(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/internal/v1/mcp/introspect":
            body = json.loads(req.content.decode("utf-8"))
            tok = str(body.get("token") or "")
            payload = introspect_by_token.get(tok, {"active": False})
            return httpx.Response(200, json=payload)
        if req.url.path == "/api/v1/admin/destructive:request":
            req_json = json.loads(req.content.decode("utf-8"))
            if recorded_admin_calls is not None:
                recorded_admin_calls.append(("destructive:request", req_json))
            return httpx.Response(
                200,
                json={
                    "stage": "confirmation_required",
                    "target": req_json["target"],
                    "target_kind": req_json["target_kind"],
                    "target_id": "00000000-0000-0000-0000-000000000678",
                    "mode": req_json.get("mode", "trash"),
                    "blast_summary": "1 issue",
                    "blast_hash": "a" * 64,
                    "confirm_phrase": f"TRASH ISSUE {req_json['target']}",
                    "confirmation_token": "kb_del_test_token",
                    "expires_in_sec": 300,
                },
            )
        if req.url.path == "/api/v1/admin/workspace-settings":
            req_json = json.loads(req.content.decode("utf-8"))
            if recorded_admin_calls is not None:
                recorded_admin_calls.append(("workspace-settings", req_json))
            return httpx.Response(
                200,
                json={
                    "name": "Engineering",
                    "air_gap_mode": req_json.get("air_gap_mode", False),
                },
            )
        return httpx.Response(404, json={"detail": "Not found"})

    client = KanbanApiClient(settings, transport=httpx.MockTransport(_transport))

    admin_reg = ToolRegistry(Surface.ADMIN)
    admin_reg.register(create_destructive_lifecycle_tool(client))
    admin_reg.register(create_configure_workspace_tool())
    admin_reg.freeze()

    agent_reg = ToolRegistry(Surface.AGENT)

    async def _ping(_args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True}

    agent_reg.register(
        ToolSpec(
            name="ping_agent",
            description="Agent ping",
            surface=Surface.AGENT,
            input_schema={"type": "object"},
            handler=_ping,
        )
    )
    agent_reg.freeze()

    app = create_mcp_app(
        settings,
        internal_client=client,
        admin_registry=admin_reg,
        agent_registry=agent_reg,
    )
    return app, client


async def _init_session(
    client: httpx.AsyncClient,
    path: str,
    *,
    token: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> str:
    """Initialize MCP session and return Mcp-Session-Id."""
    headers: dict[str, str] = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    resp = await client.post(
        path,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "sec-mcp-008", "version": "1.0"},
            },
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.headers["mcp-session-id"]


async def _call_tool(  # noqa: PLR0913
    client: httpx.AsyncClient,
    path: str,
    session_id: str,
    name: str,
    arguments: dict[str, Any],
    *,
    token: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute JSON-RPC tools/call and return parsed response payload."""
    headers: dict[str, str] = {"mcp-session-id": session_id}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    resp = await client.post(
        path,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()  # type: ignore[no-any-return]


def _make_introspect_app() -> FastAPI:
    """Create minimal FastAPI app mounting internal mcp_introspect router."""
    app = FastAPI()
    app.include_router(introspect_router)

    class _DummySessionCtx:
        async def __aenter__(self) -> SimpleNamespace:
            return SimpleNamespace(info={}, commit=AsyncMock())

        async def __aexit__(self, *_args: object) -> None:
            return None

    app.state.session_factory = SimpleNamespace(sessionmaker=_DummySessionCtx)
    return app


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verified AAL2 admin succeeds on /mcp/admin; AAL1 agent works on /mcp/agent."""
    # 1a. McpIntrospectResponse schema defaults aal_level=1 and accepts 1..3
    default_resp = McpIntrospectResponse(active=True)
    assert default_resp.aal_level == 1
    assert McpIntrospectResponse(active=True, aal_level=2).aal_level == 2
    assert McpIntrospectResponse(active=True, aal_level=3).aal_level == 3

    # 1b. Internal /internal/v1/mcp/introspect populates aal_level=2 for kb_adm_* and 1 for others
    monkeypatch.setenv("KANBAN_INTERNAL_AUTH_SECRET", "test-internal-secret-kan678-32bytes")
    intro_app = _make_introspect_app()

    adm_uid = uuid.uuid4()
    ws_uid = uuid.uuid4()

    async def _fake_introspect(
        _session: object,
        *,
        token: str,
        **_kwargs: object,
    ) -> McpIntrospectionResult:
        if token.startswith("kb_adm_"):
            return McpIntrospectionResult(
                active=True,
                key_id=uuid.uuid4(),
                principal_id=adm_uid,
                workspace_id=ws_uid,
                surface="admin",
                scopes=["admin:read", "admin:write", "admin:destructive"],
                token_kind="api_key",  # noqa: S106
                credential_boundary=CredentialBoundary(
                    surface="admin",
                    has_aal2_provenance=True,
                ),
            )
        if token.startswith("kb_agt_val_"):
            return McpIntrospectionResult(
                active=True,
                key_id=uuid.uuid4(),
                principal_id=adm_uid,
                workspace_id=ws_uid,
                surface="agent",
                scopes=["agent:read"],
                token_kind="validation",  # noqa: S106
                credential_boundary=CredentialBoundary(
                    surface="agent",
                    has_aal2_provenance=False,
                ),
            )
        if token.startswith("eyJ"):
            return McpIntrospectionResult(
                active=True,
                key_id=uuid.uuid4(),
                principal_id=adm_uid,
                workspace_id=ws_uid,
                surface="admin",
                scopes=["admin:read"],
                token_kind="oauth",  # noqa: S106
                credential_boundary=CredentialBoundary(
                    surface="admin",
                    has_aal2_provenance=False,
                ),
            )
        return McpIntrospectionResult(
            active=True,
            key_id=uuid.uuid4(),
            principal_id=adm_uid,
            workspace_id=ws_uid,
            surface="agent",
            scopes=["agent:read"],
            token_kind="api_key",  # noqa: S106
            credential_boundary=CredentialBoundary(
                surface="agent",
                has_aal2_provenance=False,
            ),
        )

    with patch("kanban.api.internal.mcp_introspect.introspect_subject_token", _fake_introspect):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=intro_app),
            base_url="http://internal.test",
        ) as int_client:
            for tok, surf, expected_aal in [
                ("kb_adm_" + "a" * 43, "admin", 2),
                ("kb_agt_" + "b" * 43, "agent", 1),
                ("kb_agt_val_" + "c" * 32, "agent", 1),
                ("eyJmock.oauth.token", "admin", 1),
            ]:
                body_bytes = json.dumps({"token": tok, "surface": surf}).encode("utf-8")
                hdr = create_internal_service_auth_header(
                    principal="mcp-gateway",
                    method="POST",
                    path="/internal/v1/mcp/introspect",
                    body_bytes=body_bytes,
                )
                r_int = await int_client.post(
                    "/internal/v1/mcp/introspect",
                    headers={"Content-Type": "application/json", "X-KB-Internal-Auth": hdr},
                    content=body_bytes,
                )
                assert r_int.status_code == 200, r_int.text
                assert r_int.json()["aal_level"] == expected_aal

    # 1c. End-to-end verified AAL2 admin token succeeds on destructive_lifecycle & air_gap_mode
    adm_tok = "kb_adm_" + "d" * 43
    agt_tok = "kb_agt_" + "e" * 43
    recorded: list[tuple[str, dict[str, Any]]] = []
    app, _ = _build_admin_test_app(
        introspect_by_token={
            adm_tok: {
                "active": True,
                "principal_id": str(adm_uid),
                "workspace_id": str(ws_uid),
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
                "aal_level": 2,
            },
            agt_tok: {
                "active": True,
                "principal_id": str(adm_uid),
                "workspace_id": str(ws_uid),
                "surface": "agent",
                "scopes": ["agent:read"],
                "token_kind": "api_key",
                "aal_level": 1,
            },
        },
        recorded_admin_calls=recorded,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        adm_sid = await _init_session(client, "/mcp/admin", token=adm_tok)
        res_del = await _call_tool(
            client,
            "/mcp/admin",
            adm_sid,
            "destructive_lifecycle",
            {"action": "request_delete", "target_kind": "issue", "target": "KAN-678"},
            token=adm_tok,
        )
        assert res_del["result"]["isError"] is False
        parsed_del = yaml.safe_load(res_del["result"]["content"][0]["text"])
        assert parsed_del["stage"] == "confirmation_required"
        assert parsed_del["confirmation_token"] == "kb_del_test_token"

        res_air = await _call_tool(
            client,
            "/mcp/admin",
            adm_sid,
            "configure_workspace",
            {"action": "update", "settings": {"air_gap_mode": True}},
            token=adm_tok,
        )
        assert res_air["result"]["isError"] is False
        assert len(recorded) == 2

        agt_sid = await _init_session(client, "/mcp/agent", token=agt_tok)
        res_ping = await _call_tool(
            client,
            "/mcp/agent",
            agt_sid,
            "ping_agent",
            {},
            token=agt_tok,
        )
        assert res_ping["result"]["isError"] is False
        assert yaml.safe_load(res_ping["result"]["content"][0]["text"]) == {"ok": True}


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-MCP-008, CWE-287)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2_exploit_bypass_closure_sec_mcp_008() -> None:  # noqa: PLR0915
    """Untrusted X-KB-AAL-Level/X-KB-Scopes headers and missing aal_level fail closed."""
    # 2a. McpIntrospectResponse enforces aal_level bounds [1, 3]
    with pytest.raises(ValidationError):
        McpIntrospectResponse(active=True, aal_level=0)
    with pytest.raises(ValidationError):
        McpIntrospectResponse(active=True, aal_level=4)

    # 2b. McpAuthMiddleware strips x-kb-aal-level, x-kb-scopes, and spoofed x-kb-subject-token
    observed_headers: list[list[tuple[bytes, bytes]]] = []
    observed_auth_ctx: list[McpAuthContext] = []

    async def _probe_app(scope: Scope, _receive: Receive, send: Send) -> None:
        observed_headers.append(list(scope.get("headers", [])))
        observed_auth_ctx.append(scope["state"]["mcp_auth"])
        body = b'{"ok":true}'
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})

    bad_aal_payloads: list[dict[str, Any]] = [
        {},  # missing aal_level -> fail closed to 1 (never 2!)
        {"aal_level": None},
        {"aal_level": "2"},
        {"aal_level": True},
        {"aal_level": 0},
        {"aal_level": 99},
    ]
    for bad_aal_payload in bad_aal_payloads:
        observed_headers.clear()
        observed_auth_ctx.clear()
        tok = "kb_adm_" + uuid.uuid4().hex + "abcdefghijk"
        settings = McpSettings(mode="standalone_inprocess", auth_enabled=True)

        def _make_transport(extra: dict[str, Any]) -> httpx.MockTransport:
            def _h(_req: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={
                        "active": True,
                        "principal_id": str(uuid.uuid4()),
                        "workspace_id": str(uuid.uuid4()),
                        "surface": "admin",
                        "scopes": ["admin:read", "admin:write", "admin:destructive"],
                        "token_kind": "api_key",
                        **extra,
                    },
                )

            return httpx.MockTransport(_h)

        mw = McpAuthMiddleware(
            _probe_app,
            surface=Surface.ADMIN,
            internal_client=KanbanApiClient(settings, transport=_make_transport(bad_aal_payload)),
            settings=settings,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=mw),
            base_url="http://test",
        ) as c:
            r = await c.post(
                "/mcp/admin",
                headers={
                    "Authorization": f"Bearer {tok}",
                    "X-KB-AAL-Level": "2",
                    "X-KB-Scopes": "admin:destructive,super:all",
                    "X-KB-Subject-Token": "kb_adm_spoofed_override",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            )
            assert r.status_code == 200

        assert len(observed_headers) == 1
        hdr_names = [k.lower() for k, _ in observed_headers[0]]
        assert b"x-kb-aal-level" not in hdr_names
        assert b"x-kb-scopes" not in hdr_names
        subj_vals = [
            v.decode("ascii") for k, v in observed_headers[0] if k.lower() == b"x-kb-subject-token"
        ]
        assert subj_vals == [tok]
        assert observed_auth_ctx[0].aal_level == 1

    # 2c. End-to-end /mcp/admin rejects AAL1 & missing-aal_level tokens even with X-KB-AAL-Level: 2
    tok_aal1 = "kb_adm_" + "1" * 43
    tok_missing_aal = "kb_adm_" + "m" * 43
    tok_read_only = "kb_adm_" + "r" * 43
    recorded_calls: list[tuple[str, dict[str, Any]]] = []
    app, _ = _build_admin_test_app(
        introspect_by_token={
            tok_aal1: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
                "aal_level": 1,
            },
            tok_missing_aal: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
            },
            tok_read_only: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read"],
                "token_kind": "api_key",
                "aal_level": 2,
            },
        },
        recorded_admin_calls=recorded_calls,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        for exploit_tok in (tok_aal1, tok_missing_aal):
            sid = await _init_session(
                client,
                "/mcp/admin",
                token=exploit_tok,
                extra_headers={"X-KB-AAL-Level": "2", "X-KB-Scopes": "admin:destructive"},
            )
            res_destr = await _call_tool(
                client,
                "/mcp/admin",
                sid,
                "destructive_lifecycle",
                {"action": "request_delete", "target_kind": "issue", "target": "KAN-678"},
                token=exploit_tok,
                extra_headers={"X-KB-AAL-Level": "2", "X-KB-Scopes": "admin:destructive"},
            )
            assert res_destr["result"]["isError"] is True
            err_yaml = yaml.safe_load(res_destr["result"]["content"][0]["text"])
            assert err_yaml["error"]["code"] == "AAL2_REQUIRED"

            res_air = await _call_tool(
                client,
                "/mcp/admin",
                sid,
                "configure_workspace",
                {"action": "update", "settings": {"air_gap_mode": True}},
                token=exploit_tok,
                extra_headers={"X-KB-AAL-Level": "2"},
            )
            assert res_air["result"]["isError"] is True
            air_yaml = yaml.safe_load(res_air["result"]["content"][0]["text"])
            assert air_yaml["error"]["code"] == "AAL2_REQUIRED"

        # Scope escalation via X-KB-Scopes header on AAL2 read-only token is rejected
        sid_ro = await _init_session(client, "/mcp/admin", token=tok_read_only)
        res_scope_esc = await _call_tool(
            client,
            "/mcp/admin",
            sid_ro,
            "destructive_lifecycle",
            {"action": "request_delete", "target_kind": "issue", "target": "KAN-678"},
            token=tok_read_only,
            extra_headers={"X-KB-Scopes": "admin:destructive"},
        )
        assert res_scope_esc["result"]["isError"] is True
        scope_yaml = yaml.safe_load(res_scope_esc["result"]["content"][0]["text"])
        assert scope_yaml["error"]["code"] == "INSUFFICIENT_SCOPE"

    assert recorded_calls == []

    # 2d. Direct McpProtocolHandler defense-in-depth (bypassing middleware)
    reg = ToolRegistry(Surface.ADMIN)
    reg.register(create_destructive_lifecycle_tool())
    reg.freeze()
    store = InMemorySessionStore()
    handler_auth = McpProtocolHandler(Surface.ADMIN, reg, store, McpSettings(auth_enabled=True))
    session = store.create_session(Surface.ADMIN)

    # Even with no mcp_auth bound and auth_enabled=True, X-KB-AAL-Level: 2 & X-KB-Scopes ignored
    req_direct = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp/admin",
            "headers": [
                (b"mcp-session-id", session.session_id.encode("ascii")),
                (b"x-kb-aal-level", b"2"),
                (b"x-kb-scopes", b"admin:destructive"),
            ],
        }
    )
    resp_direct = await handler_auth._process_valid_payload(  # noqa: SLF001
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "destructive_lifecycle",
                "arguments": {"action": "request_delete", "target_kind": "issue", "target": "K-1"},
            },
        },
        req_direct,
    )
    direct_err = yaml.safe_load(json.loads(bytes(resp_direct.body))["result"]["content"][0]["text"])
    assert direct_err["error"]["code"] == "AAL2_REQUIRED"

    # With bound mcp_auth(aal_level=1), X-KB-AAL-Level: 2 NEVER overwrites auth_context.aal_level
    req_bound = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp/admin",
            "headers": [
                (b"mcp-session-id", session.session_id.encode("ascii")),
                (b"x-kb-aal-level", b"2"),
            ],
        }
    )
    req_bound.state.mcp_auth = McpAuthContext(
        token="kb_adm_bound",  # noqa: S106
        token_sha256=b"digest",
        surface=Surface.ADMIN,
        scopes=frozenset({"admin:destructive"}),
        aal_level=1,
    )
    req_bound.state.mcp_scopes = frozenset({"admin:destructive"})
    resp_bound = await handler_auth._process_valid_payload(  # noqa: SLF001
        {
            "jsonrpc": "2.0",
            "id": 100,
            "method": "tools/call",
            "params": {
                "name": "destructive_lifecycle",
                "arguments": {"action": "request_delete", "target_kind": "issue", "target": "K-1"},
            },
        },
        req_bound,
    )
    bound_err = yaml.safe_load(json.loads(bytes(resp_bound.body))["result"]["content"][0]["text"])
    assert bound_err["error"]["code"] == "AAL2_REQUIRED"

    # 2e. Direct destructive_lifecycle_handler rejects aal_level=1 and boolean True
    for bad_aal in (1, True):
        ctx_tok = set_current_mcp_context(
            McpRequestContext(surface=Surface.ADMIN, aal_level=bad_aal)
        )
        try:
            with pytest.raises(KbMcpError) as exc_info:
                await destructive_lifecycle_handler(
                    {"action": "request_delete", "target_kind": "issue", "target": "K-1"},
                    client=AsyncMock(),
                )
            assert exc_info.value.code == McpErrorCode.AAL2_REQUIRED
        finally:
            reset_current_mcp_context(ctx_tok)


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_3_environment_and_mode_compatibility_parity() -> None:
    """Parity across auth_enabled=True (mtls/standalone_inprocess) and auth_enabled=False."""
    # 3a. Default McpAuthContext is fail-closed aal_level=1
    default_ctx = McpAuthContext(
        token="tok",  # noqa: S106
        token_sha256=b"h",
        surface=Surface.ADMIN,
        scopes=frozenset({"admin:read"}),
    )
    assert default_ctx.aal_level == 1

    # 3b. auth_enabled=False without X-KB-AAL-Level defaults fail-closed to 1
    recorded_noauth: list[tuple[str, dict[str, Any]]] = []
    noauth_app, _ = _build_admin_test_app(
        introspect_by_token={},
        auth_enabled=False,
        recorded_admin_calls=recorded_noauth,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=noauth_app),
        base_url="http://test",
    ) as client:
        sid = await _init_session(client, "/mcp/admin")
        # No X-KB-AAL-Level header -> defaults to AAL1 -> AAL2_REQUIRED
        res_default = await _call_tool(
            client,
            "/mcp/admin",
            sid,
            "destructive_lifecycle",
            {"action": "request_delete", "target_kind": "issue", "target": "KAN-1"},
        )
        assert res_default["result"]["isError"] is True
        assert (
            yaml.safe_load(res_default["result"]["content"][0]["text"])["error"]["code"]
            == "AAL2_REQUIRED"
        )

        # Out-of-bounds X-KB-AAL-Level (0, 99, invalid) -> falls back to 1 -> AAL2_REQUIRED
        for bad_hdr in ("0", "99", "invalid"):
            res_oob = await _call_tool(
                client,
                "/mcp/admin",
                sid,
                "destructive_lifecycle",
                {"action": "request_delete", "target_kind": "issue", "target": "KAN-1"},
                extra_headers={"X-KB-AAL-Level": bad_hdr},
            )
            assert (
                yaml.safe_load(res_oob["result"]["content"][0]["text"])["error"]["code"]
                == "AAL2_REQUIRED"
            )

        # Explicit X-KB-AAL-Level: 2 in isolated auth_enabled=False unit test harness works
        res_ok = await _call_tool(
            client,
            "/mcp/admin",
            sid,
            "destructive_lifecycle",
            {"action": "request_delete", "target_kind": "issue", "target": "KAN-1"},
            extra_headers={"X-KB-AAL-Level": "2"},
        )
        assert res_ok["result"]["isError"] is False
        assert len(recorded_noauth) == 1

    # 3c. Even when auth_enabled=False, if mcp_auth IS explicitly bound, header cannot escalate
    reg = ToolRegistry(Surface.ADMIN)
    reg.register(create_destructive_lifecycle_tool())
    reg.freeze()
    store = InMemorySessionStore()
    handler_noauth = McpProtocolHandler(Surface.ADMIN, reg, store, McpSettings(auth_enabled=False))
    sess = store.create_session(Surface.ADMIN)
    req_bound_noauth = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp/admin",
            "headers": [
                (b"mcp-session-id", sess.session_id.encode("ascii")),
                (b"x-kb-aal-level", b"2"),
            ],
        }
    )
    req_bound_noauth.state.mcp_auth = McpAuthContext(
        token="kb_adm_bound_noauth",  # noqa: S106
        token_sha256=b"h",
        surface=Surface.ADMIN,
        scopes=frozenset({"admin:destructive"}),
        aal_level=1,
    )
    resp_bound_noauth = await handler_noauth._process_valid_payload(  # noqa: SLF001
        {
            "jsonrpc": "2.0",
            "id": 101,
            "method": "tools/call",
            "params": {
                "name": "destructive_lifecycle",
                "arguments": {"action": "request_delete", "target_kind": "issue", "target": "K-1"},
            },
        },
        req_bound_noauth,
    )
    err_bound_noauth = yaml.safe_load(
        json.loads(bytes(resp_bound_noauth.body))["result"]["content"][0]["text"]
    )
    assert err_bound_noauth["error"]["code"] == "AAL2_REQUIRED"

    # 3d. mode="mtls" with auth_enabled=True enforces identical header stripping & AAL2 check
    tok_mtls_aal1 = "kb_adm_" + "f" * 43
    mtls_app, _ = _build_admin_test_app(
        introspect_by_token={
            tok_mtls_aal1: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:destructive"],
                "token_kind": "api_key",
                "aal_level": 1,
            }
        },
        auth_enabled=True,
        mode="mtls",
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mtls_app),
        base_url="http://test",
    ) as c_mtls:
        sid_mtls = await _init_session(c_mtls, "/mcp/admin", token=tok_mtls_aal1)
        res_mtls = await _call_tool(
            c_mtls,
            "/mcp/admin",
            sid_mtls,
            "destructive_lifecycle",
            {"action": "request_delete", "target_kind": "issue", "target": "KAN-1"},
            token=tok_mtls_aal1,
            extra_headers={"X-KB-AAL-Level": "2"},
        )
        assert (
            yaml.safe_load(res_mtls["result"]["content"][0]["text"])["error"]["code"]
            == "AAL2_REQUIRED"
        )


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_resource_concurrency_and_boundary_limits() -> None:
    """Concurrent mixed AAL1-spoofed and AAL2 calls remain strictly isolated with zero leakage."""
    tok_aal2 = "kb_adm_" + "2" * 43
    tok_aal1 = "kb_adm_" + "1" * 43
    tok_no_aal = "kb_adm_" + "0" * 43
    uid = str(uuid.uuid4())
    ws_id = str(uuid.uuid4())

    app, _ = _build_admin_test_app(
        introspect_by_token={
            tok_aal2: {
                "active": True,
                "principal_id": uid,
                "workspace_id": ws_id,
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
                "aal_level": 2,
            },
            tok_aal1: {
                "active": True,
                "principal_id": uid,
                "workspace_id": ws_id,
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
                "aal_level": 1,
            },
            tok_no_aal: {
                "active": True,
                "principal_id": uid,
                "workspace_id": ws_id,
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
            },
        },
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        sid_2 = await _init_session(client, "/mcp/admin", token=tok_aal2)
        sid_1 = await _init_session(client, "/mcp/admin", token=tok_aal1)
        sid_0 = await _init_session(client, "/mcp/admin", token=tok_no_aal)

        async def _run_aal2(idx: int) -> bool:
            res = await _call_tool(
                client,
                "/mcp/admin",
                sid_2,
                "destructive_lifecycle",
                {"action": "request_delete", "target_kind": "issue", "target": f"KAN-{idx}"},
                token=tok_aal2,
                extra_headers={"X-KB-AAL-Level": "1"},  # spoofed downgrade ignored too
            )
            return bool(res["result"]["isError"])

        async def _run_aal1_spoof(idx: int, tok: str, sid: str) -> str:
            res = await _call_tool(
                client,
                "/mcp/admin",
                sid,
                "destructive_lifecycle",
                {"action": "request_delete", "target_kind": "issue", "target": f"KAN-{idx}"},
                token=tok,
                extra_headers={"X-KB-AAL-Level": "2"},
            )
            assert res["result"]["isError"] is True
            err_doc = yaml.safe_load(res["result"]["content"][0]["text"])
            return str(err_doc["error"]["code"])

        tasks = [
            *(_run_aal2(i) for i in range(10)),
            *(_run_aal1_spoof(100 + i, tok_aal1, sid_1) for i in range(10)),
            *(_run_aal1_spoof(200 + i, tok_no_aal, sid_0) for i in range(10)),
        ]
        results = await asyncio.gather(*tasks)

        assert results[:10] == [False] * 10
        assert results[10:] == ["AAL2_REQUIRED"] * 20
