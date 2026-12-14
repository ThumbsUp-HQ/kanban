# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for KAN-714 (SEC-MCP-009, CWE-863).

Validates:
1. Removal of the legacy capability_mask == 7 admin exemption in mcp/scoping.py.
2. Exhaustive deny-by-default (tool_name, action) -> required_admin_scope enforcement
   in mcp/protocol.py across all 12 /mcp/admin tools and every schema action enum.
3. Tool-layer admin:destructive enforcement for delete_agent_definition and
   revoke_remote_runner in mcp/admin/tools/manage_ai_and_agent_runners.py.
4. Compatibility parity for auth_enabled=False, /mcp/agent, and /mcp/docs, plus
   concurrent boundary enforcement.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import Iterator

import httpx
import pytest
import yaml

from mcp.app import create_mcp_app
from mcp.auth import get_default_cache
from mcp.context import McpRequestContext, reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import KanbanApiClient
from mcp.protocol import (
    ADMIN_ACTION_REQUIRED_SCOPES,
    InMemorySessionStore,
    McpProtocolHandler,
)
from mcp.registry import Surface, ToolRegistry, ToolSpec
from mcp.scoping import (
    Capability,
    CredentialBoundary,
    enforce_credential_boundary_on_tool_call,
    get_required_tool_capability,
)
from mcp.settings import McpSettings
from mcp.surfaces.admin import ADMIN_TOOL_NAMES, build_admin_registry
from mcp.surfaces.admin.manage_ai_and_agent_runners import manage_ai_and_agent_runners


@pytest.fixture(autouse=True)
def _isolate_introspection_cache() -> Iterator[None]:
    """Ensure the shared IntrospectionCache is clean before and after each test."""
    get_default_cache().clear()
    yield
    get_default_cache().clear()


def _make_mock_transport(
    introspect_by_token: dict[str, dict[str, Any]],
    recorded_calls: list[tuple[str, str, dict[str, Any] | None]] | None,
) -> httpx.MockTransport:
    """Construct a route-table MockTransport for /mcp/admin integration tests."""
    ws_id = "00000000-0000-0000-0000-000000000714"
    proj_id = "00000000-0000-0000-0000-000000000715"
    binding_id = "00000000-0000-0000-0000-000000000716"
    routes: dict[tuple[str, str], tuple[int, Any]] = {
        ("GET", "/api/v1/admin/workspace-settings"): (
            200,
            {"name": "SecOps Workspace", "air_gap_mode": False, "features": {}},
        ),
        ("GET", "/api/v1/admin/auth-cards"): (200, {"cards": [{"slug": "local-admin"}]}),
        ("POST", "/api/v1/admin/auth-cards"): (201, {"slug": "sso-card", "provider_kind": "OIDC"}),
        ("DELETE", "/api/v1/admin/auth-cards/sso-card"): (200, {"deleted": True}),
        ("GET", "/api/v1/admin/acl-entries/KAN-1/manifest"): (
            200,
            {"inherited_scope": {"project_key": "KAN"}},
        ),
        ("POST", "/api/v1/admin/acl-entries"): (200, {"capabilities": ["VIEW"]}),
        ("DELETE", "/api/v1/admin/acl-entries"): (200, {"effective_capabilities": []}),
        ("GET", "/api/v1/resolve"): (
            200,
            {"id": proj_id, "key": "KAN", "kind": "project", "name": "Kanban"},
        ),
        ("GET", f"/api/v1/projects/{proj_id}/cycles"): (200, []),
        ("GET", "/api/v1/projects/KAN/cycles"): (200, []),
        ("POST", f"/api/v1/projects/{proj_id}/cycles"): (
            201,
            {"id": str(uuid.uuid4()), "name": "Sprint 1"},
        ),
        ("DELETE", f"/api/v1/repo-bindings/{binding_id}"): (200, {"deleted": True}),
        ("GET", "/api/v1/admin/ai/providers"): (200, []),
        ("POST", "/api/v1/admin/ai/providers"): (
            201,
            {"id": str(uuid.uuid4()), "provider_kind": "fixture"},
        ),
        ("DELETE", "/api/v1/admin/agent-definitions/sec-bot"): (200, {"deleted": True}),
        ("POST", "/api/v1/admin/agent-runners/runner-1:revoke"): (
            200,
            {"id": "runner-1", "status": "revoked"},
        ),
        ("POST", "/api/v1/admin/destructive:request"): (
            200,
            {
                "stage": "confirmation_required",
                "target": "KAN-1",
                "target_kind": "issue",
                "target_id": str(uuid.uuid4()),
                "mode": "trash",
                "blast_summary": "1 issue",
                "blast_hash": "b" * 64,
                "confirm_phrase": "TRASH ISSUE KAN-1",
                "confirmation_token": "kb_del_tok",
                "expires_in_sec": 300,
            },
        ),
        ("POST", "/api/v1/admin/destructive:execute"): (
            200,
            {
                "status": "executed",
                "target": "KAN-1",
                "target_kind": "issue",
                "target_id": str(uuid.uuid4()),
                "mode": "trash",
                "reason": "Clean up obsolete test ticket",
                "blast_hash": "b" * 64,
            },
        ),
        ("POST", "/api/v1/admin/destructive:restore"): (
            200,
            {
                "status": "restored",
                "target": "KAN-1",
                "target_kind": "issue",
                "target_id": str(uuid.uuid4()),
                "reason": "Restore ticket for verification",
            },
        ),
    }

    def _transport(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/internal/v1/mcp/introspect":
            body = json.loads(req.content.decode("utf-8"))
            tok = str(body.get("token") or "")
            return httpx.Response(200, json=introspect_by_token.get(tok, {"active": False}))
        req_json = json.loads(req.content.decode("utf-8")) if req.content else None
        if recorded_calls is not None:
            recorded_calls.append((req.method, path, req_json))
        status, payload = routes.get((req.method, path), (200, {"ok": True, "workspace_id": ws_id}))
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(_transport)


def _build_full_admin_and_surface_app(
    *,
    introspect_by_token: dict[str, dict[str, Any]],
    auth_enabled: bool = True,
    mode: Literal["mtls", "standalone_inprocess"] = "standalone_inprocess",
    recorded_calls: list[tuple[str, str, dict[str, Any] | None]] | None = None,
) -> tuple[Any, KanbanApiClient]:
    """Build an MCP ASGI app with all 12 /mcp/admin tools plus /mcp/agent and /mcp/docs."""
    settings = McpSettings(mode=mode, auth_enabled=auth_enabled)
    client = KanbanApiClient(
        settings,
        transport=_make_mock_transport(introspect_by_token, recorded_calls),
    )
    admin_reg = build_admin_registry(client)
    admin_reg.freeze()

    def _make_stub_handler(name: str) -> Any:  # noqa: ANN401
        def _handler(args: dict[str, Any]) -> dict[str, Any]:
            return {"tool": name, "ok": True, "args": args}

        return _handler

    agent_reg = ToolRegistry(Surface.AGENT)
    for t_name in ("read_ticket", "create_ticket", "add_comment", "transition_ticket"):
        agent_reg.register(
            ToolSpec(
                name=t_name,
                description=f"Stub {t_name}",
                surface=Surface.AGENT,
                input_schema={"type": "object", "properties": {"id": {"type": "string"}}},
                handler=_make_stub_handler(t_name),
            )
        )
    agent_reg.freeze()

    docs_reg = ToolRegistry(Surface.DOCS)
    for t_name in ("search", "create_doc", "manage_stickies"):
        docs_reg.register(
            ToolSpec(
                name=t_name,
                description=f"Stub {t_name}",
                surface=Surface.DOCS,
                input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
                handler=_make_stub_handler(t_name),
            )
        )
    docs_reg.freeze()

    app = create_mcp_app(
        settings,
        internal_client=client,
        admin_registry=admin_reg,
        agent_registry=agent_reg,
        docs_registry=docs_reg,
    )
    return app, client


async def _init_session(
    http_client: httpx.AsyncClient,
    path: str,
    *,
    token: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> str:
    """Initialize an MCP session and return Mcp-Session-Id."""
    headers: dict[str, str] = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    resp = await http_client.post(
        path,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "sec-mcp-009", "version": "1.0"},
            },
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.headers["mcp-session-id"]


async def _rpc_call(  # noqa: PLR0913
    http_client: httpx.AsyncClient,
    path: str,
    session_id: str,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    token: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute JSON-RPC request and return parsed JSON body."""
    headers: dict[str, str] = {"mcp-session-id": session_id}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    resp = await http_client.post(
        path,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": method,
            "params": params or {},
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()  # type: ignore[no-any-return]


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_exhaustive_admin_scope_table_and_happy_path() -> None:
    """100% of registered /mcp/admin (tool, action) pairs are mapped and happy path succeeds."""
    admin_reg = build_admin_registry()
    specs = admin_reg.list_specs()
    assert len(specs) == 12
    assert {s.name for s in specs} == set(ADMIN_TOOL_NAMES)

    valid_scopes = {"admin:read", "admin:write", "admin:destructive"}
    seen_pairs: set[tuple[str, str]] = set()
    for spec in specs:
        action_prop = spec.input_schema["properties"]["action"]
        enum_actions = action_prop["enum"]
        assert isinstance(enum_actions, list)
        assert len(enum_actions) > 0
        for act in enum_actions:
            pair = (spec.name, act)
            seen_pairs.add(pair)
            assert pair in ADMIN_ACTION_REQUIRED_SCOPES, (
                f"Missing deny-by-default mapping for /mcp/admin {pair}"
            )
            assert ADMIN_ACTION_REQUIRED_SCOPES[pair] in valid_scopes

    # Ensure there are no stale unowned entries in ADMIN_ACTION_REQUIRED_SCOPES
    assert set(ADMIN_ACTION_REQUIRED_SCOPES.keys()) == seen_pairs

    tok_full = "kb_adm_009_full_" + "f" * 34
    recorded: list[tuple[str, str, dict[str, Any] | None]] = []
    app, client = _build_full_admin_and_surface_app(
        introspect_by_token={
            tok_full: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
                "aal_level": 2,
                "capability_mask": 255,
            }
        },
        recorded_calls=recorded,
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as http_client:
            sid = await _init_session(http_client, "/mcp/admin", token=tok_full)

            # tools/list exposes all 12 admin tools with capability_mask=255
            list_res = await _rpc_call(http_client, "/mcp/admin", sid, "tools/list", token=tok_full)
            assert len(list_res["result"]["tools"]) == 12

            # Read action
            r_get = await _rpc_call(
                http_client,
                "/mcp/admin",
                sid,
                "tools/call",
                {"name": "configure_workspace", "arguments": {"action": "get"}},
                token=tok_full,
            )
            assert r_get["result"].get("isError") is False
            assert yaml.safe_load(r_get["result"]["content"][0]["text"])["workspace"] == (
                "SecOps Workspace"
            )

            # Write action
            r_grant = await _rpc_call(
                http_client,
                "/mcp/admin",
                sid,
                "tools/call",
                {
                    "name": "manage_access_policies",
                    "arguments": {
                        "action": "grant",
                        "object": "KAN-1",
                        "principal": "@alice",
                        "effect": "ALLOW",
                        "capabilities": ["VIEW"],
                    },
                },
                token=tok_full,
            )
            assert r_grant["result"].get("isError") is False
            assert yaml.safe_load(r_grant["result"]["content"][0]["text"])["status"] == "granted"

            # Destructive actions across all destructive tools
            destructive_calls = [
                (
                    "manage_auth_cards",
                    {"action": "delete", "card": "sso-card", "confirm_slug": "sso-card"},
                ),
                (
                    "manage_access_policies",
                    {
                        "action": "revoke",
                        "object": "KAN-1",
                        "principal": "@alice",
                        "effect": "ALLOW",
                    },
                ),
                (
                    "manage_cycles_and_modules",
                    {
                        "action": "unbind_project_repo",
                        "project": "KAN",
                        "binding": "00000000-0000-0000-0000-000000000716",
                        "confirm": True,
                    },
                ),
                (
                    "manage_ai_and_agent_runners",
                    {"action": "delete_agent_definition", "slug": "sec-bot", "confirm": True},
                ),
                (
                    "manage_ai_and_agent_runners",
                    {"action": "revoke_remote_runner", "runner_id": "runner-1", "confirm": True},
                ),
                (
                    "destructive_lifecycle",
                    {"action": "request_delete", "target_kind": "issue", "target": "KAN-1"},
                ),
                (
                    "destructive_lifecycle",
                    {
                        "action": "execute_delete",
                        "target_kind": "issue",
                        "target": "KAN-1",
                        "confirmation_token": "kb_del_tok",
                        "confirm_phrase": "TRASH ISSUE KAN-1",
                        "reason": "Clean up obsolete test ticket",
                    },
                ),
                (
                    "destructive_lifecycle",
                    {
                        "action": "restore",
                        "target_kind": "issue",
                        "target": "KAN-1",
                        "reason": "Restore ticket for verification",
                    },
                ),
            ]
            for tool_name, args in destructive_calls:
                res = await _rpc_call(
                    http_client,
                    "/mcp/admin",
                    sid,
                    "tools/call",
                    {"name": tool_name, "arguments": args},
                    token=tok_full,
                )
                assert res["result"].get("isError") is False, f"{tool_name} failed: {res}"
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-MCP-009, CWE-863)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2a_capability_mask_7_admin_bypass_closed() -> None:
    """capability_mask=7 (VIEW|COMMENT|EDIT) MUST NOT bypass admin or destructive checks."""
    boundary_mask7 = CredentialBoundary(
        scope_tier="workspace",
        surface="admin",
        capability_mask=int(Capability.VIEW | Capability.COMMENT | Capability.EDIT),  # 7
    )

    # Direct boundary check rejects all admin tools & destructive actions with mask=7
    for tool_name, action in (
        ("configure_workspace", "get"),
        ("configure_workspace", "update"),
        ("manage_auth_cards", "delete"),
        ("manage_access_policies", "revoke"),
        ("manage_cycles_and_modules", "unbind_project_repo"),
        ("manage_ai_and_agent_runners", "delete_agent_definition"),
        ("destructive_lifecycle", "request_delete"),
    ):
        with pytest.raises(KbMcpError) as exc_info:
            enforce_credential_boundary_on_tool_call(tool_name, {"action": action}, boundary_mask7)
        assert exc_info.value.code == McpErrorCode.INSUFFICIENT_SCOPE
        assert exc_info.value.extra is not None
        assert exc_info.value.extra["capability_mask"] == 7

    # End-to-end /mcp/admin HTTP check with capability_mask=7 even with full admin scopes + AAL2
    tok_mask7 = "kb_adm_009_mask7_" + "7" * 33
    recorded: list[tuple[str, str, dict[str, Any] | None]] = []
    app, client = _build_full_admin_and_surface_app(
        introspect_by_token={
            tok_mask7: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
                "aal_level": 2,
                "capability_mask": 7,
            }
        },
        recorded_calls=recorded,
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as http_client:
            sid = await _init_session(http_client, "/mcp/admin", token=tok_mask7)

            # tools/list hides all 12 admin tools when capability_mask=7
            list_res = await _rpc_call(
                http_client, "/mcp/admin", sid, "tools/list", token=tok_mask7
            )
            assert list_res["result"]["tools"] == []

            for tool_name, args in (
                ("configure_workspace", {"action": "get"}),
                ("manage_auth_cards", {"action": "delete", "card": "sso", "confirm_slug": "sso"}),
                (
                    "destructive_lifecycle",
                    {"action": "request_delete", "target_kind": "issue", "target": "KAN-1"},
                ),
            ):
                res = await _rpc_call(
                    http_client,
                    "/mcp/admin",
                    sid,
                    "tools/call",
                    {"name": tool_name, "arguments": args},
                    token=tok_mask7,
                )
                assert res["result"]["isError"] is True
                err = yaml.safe_load(res["result"]["content"][0]["text"])["error"]
                assert err["code"] == "INSUFFICIENT_SCOPE"
            assert recorded == []
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_case_2b_admin_write_rejected_on_all_destructive_actions() -> None:
    """admin:read and admin:write (lacking admin:destructive) fail closed on destructive actions."""
    tok_read = "kb_adm_009_read_" + "r" * 34
    tok_write = "kb_adm_009_write_" + "w" * 33
    recorded: list[tuple[str, str, dict[str, Any] | None]] = []
    app, client = _build_full_admin_and_surface_app(
        introspect_by_token={
            tok_read: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read"],
                "token_kind": "api_key",
                "aal_level": 2,
                "capability_mask": 255,
            },
            tok_write: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read", "admin:write"],
                "token_kind": "api_key",
                "aal_level": 2,
                "capability_mask": 255,
            },
        },
        recorded_calls=recorded,
    )

    destructive_cases = [
        (
            "manage_auth_cards",
            {"action": "delete", "card": "sso-card", "confirm_slug": "sso-card"},
        ),
        (
            "manage_access_policies",
            {"action": "revoke", "object": "KAN-1", "principal": "@alice", "effect": "ALLOW"},
        ),
        (
            "manage_cycles_and_modules",
            {
                "action": "unbind_project_repo",
                "project": "KAN",
                "binding": "00000000-0000-0000-0000-000000000716",
                "confirm": True,
            },
        ),
        (
            "manage_ai_and_agent_runners",
            {"action": "delete_agent_definition", "slug": "sec-bot", "confirm": True},
        ),
        (
            "manage_ai_and_agent_runners",
            {"action": "revoke_remote_runner", "runner_id": "runner-1", "confirm": True},
        ),
        (
            "manage_custom_fields_and_scripts",
            {"action": "delete_field", "project": "KAN", "field": "risk"},
        ),
        (
            "manage_workflow_interceptors",
            {"action": "detach", "hook": "hook-1", "confirm": True},
        ),
        (
            "audit_and_purge_object_links",
            {"action": "purge_audited", "audit_ids": ["a1"], "reason": "Purging invalid links"},
        ),
        (
            "destructive_lifecycle",
            {"action": "request_delete", "target_kind": "issue", "target": "KAN-1"},
        ),
        (
            "destructive_lifecycle",
            {
                "action": "execute_delete",
                "target_kind": "issue",
                "target": "KAN-1",
                "confirmation_token": "tok",
                "confirm_phrase": "TRASH ISSUE KAN-1",
                "reason": "Purge test issue",
            },
        ),
        (
            "destructive_lifecycle",
            {
                "action": "restore",
                "target_kind": "issue",
                "target": "KAN-1",
                "reason": "Restore test issue",
            },
        ),
    ]

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as http_client:
            for tok in (tok_read, tok_write):
                sid = await _init_session(http_client, "/mcp/admin", token=tok)
                for tool_name, args in destructive_cases:
                    res = await _rpc_call(
                        http_client,
                        "/mcp/admin",
                        sid,
                        "tools/call",
                        {"name": tool_name, "arguments": args},
                        token=tok,
                    )
                    assert res["result"]["isError"] is True, f"{tool_name}/{args} allowed for {tok}"
                    err = yaml.safe_load(res["result"]["content"][0]["text"])["error"]
                    assert err["code"] == "INSUFFICIENT_SCOPE"
                    assert "admin:destructive" in err["message"]

            # Also verify non-prefixed write actions fail closed for admin:read
            sid_ro = await _init_session(http_client, "/mcp/admin", token=tok_read)
            for tool_name, args in (
                ("manage_cycles_and_modules", {"action": "start_cycle", "project": "KAN"}),
                ("manage_cycles_and_modules", {"action": "complete_cycle", "project": "KAN"}),
                ("manage_cycles_and_modules", {"action": "rollover", "project": "KAN"}),
                (
                    "manage_custom_fields_and_scripts",
                    {"action": "upload_wasm_module", "project": "KAN"},
                ),
                (
                    "manage_custom_fields_and_scripts",
                    {"action": "execute_field", "issue": "KAN-1", "field": "f"},
                ),
                ("manage_workflow_interceptors", {"action": "reorder", "hook": "h"}),
                ("manage_workflow_interceptors", {"action": "dry_run", "project": "KAN"}),
                ("manage_auth_cards", {"action": "enable", "card": "local-admin"}),
                ("manage_access_policies", {"action": "grant", "object": "KAN-1"}),
            ):
                res_ro = await _rpc_call(
                    http_client,
                    "/mcp/admin",
                    sid_ro,
                    "tools/call",
                    {"name": tool_name, "arguments": args},
                    token=tok_read,
                )
                assert res_ro["result"]["isError"] is True
                err_ro = yaml.safe_load(res_ro["result"]["content"][0]["text"])["error"]
                assert err_ro["code"] == "INSUFFICIENT_SCOPE"
                assert "admin:write" in err_ro["message"]

            assert recorded == []
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_case_2c_tool_layer_manage_ai_and_agent_runners_requires_destructive() -> None:
    """Tool handler rejects admin:write for delete_agent_definition & revoke_remote_runner."""
    _, client = _build_full_admin_and_surface_app(introspect_by_token={})
    write_only_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_adm_" + "w" * 43,
            session_id="sess-1",
            caller_scopes=frozenset({"admin:read", "admin:write"}),
        )
    )
    try:
        for action, extra in (
            ("delete_agent_definition", {"slug": "sec-bot", "confirm": True}),
            ("revoke_remote_runner", {"runner_id": "runner-1", "confirm": True}),
        ):
            with pytest.raises(KbMcpError) as exc_info:
                await manage_ai_and_agent_runners({"action": action, **extra})
            assert exc_info.value.code == McpErrorCode.INSUFFICIENT_SCOPE
            assert "admin:destructive" in exc_info.value.message
    finally:
        reset_current_mcp_context(write_only_tok)

    destr_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_adm_" + "d" * 43,
            session_id="sess-2",
            caller_scopes=frozenset({"admin:read", "admin:write", "admin:destructive"}),
        )
    )
    try:
        del_res = await manage_ai_and_agent_runners(
            {"action": "delete_agent_definition", "slug": "sec-bot", "confirm": True}
        )
        assert "deleted" in del_res

        rev_res = await manage_ai_and_agent_runners(
            {"action": "revoke_remote_runner", "runner_id": "runner-1", "confirm": True}
        )
        assert "revoked" in rev_res
    finally:
        reset_current_mcp_context(destr_tok)
        await client.aclose()


@pytest.mark.asyncio
async def test_case_2d_unmapped_action_or_tool_fails_closed_at_protocol_scope_check() -> None:
    """Unknown/unmapped (tool_name, action) pairs on /mcp/admin fail closed before handler."""
    tok_full = "kb_adm_009_unmapped_" + "x" * 30
    recorded: list[tuple[str, str, dict[str, Any] | None]] = []
    app, client = _build_full_admin_and_surface_app(
        introspect_by_token={
            tok_full: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
                "aal_level": 2,
                "capability_mask": 255,
            }
        },
        recorded_calls=recorded,
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as http_client:
            sid = await _init_session(http_client, "/mcp/admin", token=tok_full)
            for bad_args in (
                {"action": "unknown_bypass_action"},
                {"action": "DELETE"},
                {"action": ""},
                {},
                {"action": None},
                {"action": "unmapped_act", "identifier": "help"},
            ):
                res = await _rpc_call(
                    http_client,
                    "/mcp/admin",
                    sid,
                    "tools/call",
                    {"name": "configure_workspace", "arguments": bad_args},
                    token=tok_full,
                )
                assert res["result"]["isError"] is True
                err = yaml.safe_load(res["result"]["content"][0]["text"])["error"]
                assert err["code"] == "INSUFFICIENT_SCOPE"
                assert "is not mapped to an authorized administrative scope" in err["message"]
            assert recorded == []
    finally:
        await client.aclose()

    # Unmapped synthetic tool on Surface.ADMIN with caller_scopes also fails closed
    reg = ToolRegistry(Surface.ADMIN)
    handler_called = False

    def _stub(_args: dict[str, Any]) -> str:
        nonlocal handler_called
        handler_called = True
        return "should_not_run"

    reg.register(
        ToolSpec(
            name="custom_unmapped_admin_tool",
            description="Unmapped tool",
            surface=Surface.ADMIN,
            input_schema={"type": "object", "properties": {"action": {"type": "string"}}},
            handler=_stub,
        )
    )
    proto = McpProtocolHandler(Surface.ADMIN, reg, InMemorySessionStore(), McpSettings())
    res_proto = await proto._dispatch_method(  # noqa: SLF001
        "tools/call",
        1,
        {"name": "custom_unmapped_admin_tool", "arguments": {"action": "create_anything"}},
        caller_scopes=frozenset({"admin:read", "admin:write", "admin:destructive"}),
    )
    assert res_proto.status_code == 200
    assert isinstance(res_proto.body, bytes)
    assert "INSUFFICIENT_SCOPE" in res_proto.body.decode("utf-8")
    assert handler_called is False


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_3_mode_compatibility_auth_disabled_and_non_admin_surfaces() -> None:
    """auth_enabled=False without scopes, /mcp/agent, and /mcp/docs remain fully functional."""
    # 1. auth_enabled=False without X-KB-Scopes (caller_scopes=None) still dispatches tools
    app_noauth, client_noauth = _build_full_admin_and_surface_app(
        introspect_by_token={}, auth_enabled=False
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_noauth),
            base_url="http://test",
        ) as http_client:
            sid = await _init_session(http_client, "/mcp/admin")
            r_get = await _rpc_call(
                http_client,
                "/mcp/admin",
                sid,
                "tools/call",
                {"name": "configure_workspace", "arguments": {"action": "get"}},
            )
            assert r_get["result"].get("isError") is False

            # When X-KB-Scopes IS supplied in auth_enabled=False harness, deny-by-default applies
            r_unmapped = await _rpc_call(
                http_client,
                "/mcp/admin",
                sid,
                "tools/call",
                {"name": "configure_workspace", "arguments": {"action": "bogus"}},
                extra_headers={"X-KB-Scopes": "admin:write"},
            )
            assert r_unmapped["result"]["isError"] is True
            err = yaml.safe_load(r_unmapped["result"]["content"][0]["text"])["error"]
            assert err["code"] == "INSUFFICIENT_SCOPE"
    finally:
        await client_noauth.aclose()

    # 2. /mcp/agent and /mcp/docs with capability_mask=7 (VIEW|COMMENT|EDIT) continue to work
    tok_agent = "kb_agt_009_" + "7" * 39
    tok_docs = "kb_doc_009_" + "7" * 39
    app_auth, client_auth = _build_full_admin_and_surface_app(
        introspect_by_token={
            tok_agent: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "agent",
                "scopes": ["agent:read", "agent:write"],
                "token_kind": "api_key",
                "capability_mask": 7,
            },
            tok_docs: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "docs",
                "scopes": ["docs:read", "docs:write"],
                "token_kind": "api_key",
                "capability_mask": 7,
            },
        },
        auth_enabled=True,
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_auth),
            base_url="http://test",
        ) as http_client:
            sid_agt = await _init_session(http_client, "/mcp/agent", token=tok_agent)
            for tn in ("read_ticket", "create_ticket", "add_comment"):
                r_agt = await _rpc_call(
                    http_client,
                    "/mcp/agent",
                    sid_agt,
                    "tools/call",
                    {"name": tn, "arguments": {"id": "KAN-1"}},
                    token=tok_agent,
                )
                assert r_agt["result"].get("isError") is False

            # TRANSITION bit (8) is NOT in mask=7, so transition_ticket still fails
            r_trans = await _rpc_call(
                http_client,
                "/mcp/agent",
                sid_agt,
                "tools/call",
                {"name": "transition_ticket", "arguments": {"id": "KAN-1"}},
                token=tok_agent,
            )
            assert r_trans["result"]["isError"] is True

            sid_doc = await _init_session(http_client, "/mcp/docs", token=tok_docs)
            for tn in ("search", "create_doc", "manage_stickies"):
                r_doc = await _rpc_call(
                    http_client,
                    "/mcp/docs",
                    sid_doc,
                    "tools/call",
                    {"name": tn, "arguments": {"q": "auth"}},
                    token=tok_docs,
                )
                assert r_doc["result"].get("isError") is False
    finally:
        await client_auth.aclose()


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_boundary_masks_and_concurrent_admin_dispatch() -> None:
    """Boundary capability masks and concurrent mixed-privilege requests isolate cleanly."""
    # 1. Exact capability_mask boundaries on /mcp/admin
    for mask_val in (0, 1, 7, 31, 63):
        b = CredentialBoundary(scope_tier="workspace", surface="admin", capability_mask=mask_val)
        with pytest.raises(KbMcpError) as exc_low:
            enforce_credential_boundary_on_tool_call("configure_workspace", {"action": "get"}, b)
        assert exc_low.value.code == McpErrorCode.INSUFFICIENT_SCOPE

    # mask=64 (ADMIN only, no DELETE=128): allows configure_workspace, denies DELETE actions
    b_admin_only = CredentialBoundary(
        scope_tier="workspace", surface="admin", capability_mask=int(Capability.ADMIN)
    )
    enforce_credential_boundary_on_tool_call("configure_workspace", {"action": "get"}, b_admin_only)
    for tool_name, act in (
        ("manage_auth_cards", "delete"),
        ("manage_access_policies", "revoke"),
        ("manage_cycles_and_modules", "unbind_project_repo"),
        ("manage_ai_and_agent_runners", "delete_agent_definition"),
        ("manage_ai_and_agent_runners", "revoke_remote_runner"),
        ("destructive_lifecycle", "request_delete"),
    ):
        assert get_required_tool_capability(tool_name, act) == Capability.DELETE
        with pytest.raises(KbMcpError) as exc_del:
            enforce_credential_boundary_on_tool_call(tool_name, {"action": act}, b_admin_only)
        assert exc_del.value.code == McpErrorCode.INSUFFICIENT_SCOPE

    # mask=127 (ALL & ~DELETE): still denied on destructive actions
    b_no_del = CredentialBoundary(
        scope_tier="workspace",
        surface="admin",
        capability_mask=int(Capability.ALL & ~Capability.DELETE),
    )
    for tool_name, act in (
        ("manage_auth_cards", "delete"),
        ("manage_access_policies", "revoke"),
        ("manage_cycles_and_modules", "unbind_project_repo"),
    ):
        with pytest.raises(KbMcpError):
            enforce_credential_boundary_on_tool_call(tool_name, {"action": act}, b_no_del)

    # 2. Concurrent mixed-privilege requests
    tok_full = "kb_adm_009_conc_full_" + "a" * 29
    tok_mask7 = "kb_adm_009_conc_m7_" + "b" * 31
    tok_write = "kb_adm_009_conc_wr_" + "c" * 31
    app, client = _build_full_admin_and_surface_app(
        introspect_by_token={
            tok_full: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
                "aal_level": 2,
                "capability_mask": 255,
            },
            tok_mask7: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read", "admin:write", "admin:destructive"],
                "token_kind": "api_key",
                "aal_level": 2,
                "capability_mask": 7,
            },
            tok_write: {
                "active": True,
                "principal_id": str(uuid.uuid4()),
                "workspace_id": str(uuid.uuid4()),
                "surface": "admin",
                "scopes": ["admin:read", "admin:write"],
                "token_kind": "api_key",
                "aal_level": 2,
                "capability_mask": 255,
            },
        }
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as http_client:
            sid_full, sid_m7, sid_wr = await asyncio.gather(
                _init_session(http_client, "/mcp/admin", token=tok_full),
                _init_session(http_client, "/mcp/admin", token=tok_mask7),
                _init_session(http_client, "/mcp/admin", token=tok_write),
            )
            r_ok, r_m7, r_wr_del, r_unmapped = await asyncio.gather(
                _rpc_call(
                    http_client,
                    "/mcp/admin",
                    sid_full,
                    "tools/call",
                    {
                        "name": "manage_auth_cards",
                        "arguments": {
                            "action": "delete",
                            "card": "sso-card",
                            "confirm_slug": "sso-card",
                        },
                    },
                    token=tok_full,
                ),
                _rpc_call(
                    http_client,
                    "/mcp/admin",
                    sid_m7,
                    "tools/call",
                    {"name": "configure_workspace", "arguments": {"action": "get"}},
                    token=tok_mask7,
                ),
                _rpc_call(
                    http_client,
                    "/mcp/admin",
                    sid_wr,
                    "tools/call",
                    {"name": "manage_access_policies", "arguments": {"action": "revoke"}},
                    token=tok_write,
                ),
                _rpc_call(
                    http_client,
                    "/mcp/admin",
                    sid_full,
                    "tools/call",
                    {"name": "configure_workspace", "arguments": {"action": "nonexistent"}},
                    token=tok_full,
                ),
            )
            assert r_ok["result"].get("isError") is False
            assert r_m7["result"]["isError"] is True
            assert r_wr_del["result"]["isError"] is True
            assert r_unmapped["result"]["isError"] is True
    finally:
        await client.aclose()
