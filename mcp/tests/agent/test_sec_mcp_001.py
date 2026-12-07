# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & non-regression tests for KAN-808 (SEC-MCP-001: MCP path traversal & injection)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any, Literal
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import Request as StarletteRequest

from kanban.api.internal.mcp_ephemeral import verify_mint_service_principal, verify_revoke_auth
from kanban.api.problems import ProblemException
from kanban.security.service_auth import create_internal_service_auth_header
from mcp.auth import McpAuthMiddleware
from mcp.context import McpRequestContext, reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.internal_client import (
    KanbanApiClient,
    encode_hierarchical_path,
    encode_path_segment,
)
from mcp.protocol import InMemorySessionStore
from mcp.registry import Surface
from mcp.settings import McpSettings
from mcp.surfaces.admin.manage_access_policies import manage_access_policies_tool
from mcp.surfaces.agent.create_ticket import create_ticket
from mcp.surfaces.agent.read_ticket import read_ticket


def _make_recording_client(
    responses: dict[str, httpx.Response] | None = None,
    *,
    mode: str = "standalone_inprocess",
    base_url: str | None = None,
    api_token: str | None = None,
) -> tuple[KanbanApiClient, list[httpx.Request]]:
    """Build a KanbanApiClient backed by MockTransport that records every dispatched request."""
    recorded: list[httpx.Request] = []
    resp_map = responses or {}

    def _handler(req: httpx.Request) -> httpx.Response:
        recorded.append(req)
        raw_path = req.url.raw_path.decode("ascii").split("?", 1)[0]
        if raw_path == "/api/v1/auth/session":
            return httpx.Response(200, json={"csrf_token": "csrf_test_tok"})
        if raw_path in resp_map:
            return resp_map[raw_path]
        return httpx.Response(200, json={"ok": True, "path": raw_path})

    settings_mode: Literal["mtls", "standalone_inprocess"] = (
        "mtls" if mode == "mtls" else "standalone_inprocess"
    )
    settings = McpSettings(mode=settings_mode)
    client = KanbanApiClient(
        settings,
        transport=httpx.MockTransport(_handler),
        mode=mode,
        base_url=base_url,
        api_token=api_token,
    )
    return client, recorded


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_positive_authorized_workflows_non_regression() -> None:
    """Case 1: Legitimate callers across all target modules succeed with unchanged behavior."""
    assert encode_path_segment("KANBA", field_name="project") == "KANBA"
    assert encode_path_segment("KAN-808", field_name="identifier") == "KAN-808"
    assert encode_path_segment("@adam", field_name="object") == "%40adam"
    assert encode_hierarchical_path("docs/arch/auth-studio") == "docs/arch/auth-studio"
    assert encode_hierarchical_path("/docs/arch/auth-studio") == "docs/arch/auth-studio"

    client, recorded = _make_recording_client(
        {
            "/api/v1/projects/KAN/issue-trees": httpx.Response(
                200,
                json={
                    "created": 1,
                    "root": {
                        "key": "KAN-42",
                        "summary": "Legit ticket",
                        "state": "Backlog",
                        "priority": "medium",
                    },
                    "children": [],
                },
            ),
            "/api/v1/issues/KAN-42": httpx.Response(
                200,
                json={
                    "key": "KAN-42",
                    "summary": "Legit ticket",
                    "state": {"name": "Backlog", "state_group": "backlog"},
                    "priority": {"slug": "medium"},
                    "description_markdown": "Safe body",
                    "labels": [],
                    "assignees": [],
                    "etag": "etag-42",
                    "access": "Project",
                },
            ),
            "/api/v1/objects/KAN-42/links": httpx.Response(
                200, json={"outbound": [], "inbound": []}
            ),
            "/api/v1/issues/KAN-42/comments": httpx.Response(200, json={"items": []}),
            "/api/v1/issues/KAN-42/activity": httpx.Response(200, json={"items": []}),
            "/api/v1/issues/KAN-42/workpad": httpx.Response(200, json={"body_markdown": "pad"}),
            "/api/v1/resolve": httpx.Response(200, json={"key": "KAN"}),
            "/api/v1/projects/KAN": httpx.Response(
                200,
                json={"key": "KAN", "states": ["Backlog", "Done"], "priorities": ["high"]},
            ),
            "/api/v1/admin/acl-entries/KAN-42/manifest": httpx.Response(
                200,
                json={
                    "inherited_scope": {"project_key": "KAN"},
                    "users": [],
                    "groups": [],
                    "agents": [],
                    "deny_overrides": [],
                },
            ),
            "/internal/v1/mcp/introspect": httpx.Response(
                200,
                json={"active": True, "surface": "agent"},
            ),
        }
    )

    intro = await client.internal_request(
        "POST",
        "/internal/v1/mcp/introspect",
        json_data={"token": "kb_agt_test", "surface": "agent"},
    )
    assert intro == {"active": True, "surface": "agent"}

    ctx_token = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=client,
            subject_token="kb_agt_subject",  # noqa: S106
            session_id="sess-1",
            caller_scopes=frozenset({"admin:read", "admin:write"}),
        )
    )
    try:
        created = await create_ticket({"project": "KAN", "summary": "Legit ticket"})
        assert created["created"] == 1
        assert created["root"]["key"] == "KAN-42"

        read_res = await read_ticket({"identifier": "KAN-42", "lod": "full"})
        assert read_res["key"] == "KAN-42"
        assert read_res["workpad"] == {"body_markdown": "pad"}

        help_res = await build_help("create_ticket", project="KAN", client=client)
        assert help_res["project"] == "KAN"
        assert help_res["states"] == ["Backlog", "Done"]

        acl_res = await manage_access_policies_tool({"action": "inspect", "object": "KAN-42"})
        assert acl_res["object"] == "KAN-42"
        assert acl_res["inherited_scope"] == "Project: KAN"
    finally:
        reset_current_mcp_context(ctx_token)
        await client.aclose()

    signed_paths = [r.url.path for r in recorded if "x-kb-internal-auth" in r.headers]
    assert "/internal/v1/mcp/introspect" in signed_paths
    assert "/api/v1/projects/KAN/issue-trees" in signed_paths
    assert "/api/v1/issues/KAN-42" in signed_paths
    assert "/api/v1/admin/acl-entries/KAN-42/manifest" in signed_paths


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-MCP-001 Negative Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2a_internal_client_path_validation_blocks_traversal() -> None:
    """Case 2a: KanbanApiClient rejects traversal, //, ?, #, controls, and /internal/*."""
    client, recorded = _make_recording_client()

    hostile_paths = [
        "",
        "api/v1/issues/KAN-1",
        "/api/v1/projects/../../internal/v1/mcp/ephemeral-tokens/by-execution/123/revoke",
        "/api/v1/projects/%2e%2e/%2e%2e/internal/v1/mcp/introspect",
        "/api/v1/projects/%2E%2E/issue-trees",
        "/api/v1//admin/auth-cards",
        "//evil.example.com/api/v1/issues",
        "/api/v1/issues/KAN-1?admin=true",
        "/api/v1/issues/KAN-1#fragment",
        "/api/v1/issues/KAN-1\\..\\admin",
        "/api/v1/issues/KAN-1\x00evil",
        "/api/v1/issues/KAN-1\r\nX-Injected: 1",
        "/api/v1/issues/KAN-1%00evil",
        "/internal/v1/mcp/introspect",
        "/internal/v1/mcp/ephemeral-tokens/by-execution/123/revoke",
        "/internal",
        "/%69nternal/v1/mcp/introspect",
    ]
    for bad_path in hostile_paths:
        with pytest.raises(KbMcpError) as exc_info:
            await client.request("POST", bad_path, json_data={})
        assert exc_info.value.code == McpErrorCode.VALIDATION_FAILED, f"Failed for {bad_path!r}"

    for disallowed_internal in (
        "/internal/v1/mcp/ephemeral-tokens",
        "/internal/v1/mcp/ephemeral-tokens/by-execution/01930000-0000-7000-8000-000000000001/revoke",
        "/internal/mcp/introspect",
        "/internal/v1/mcp/introspect/../ephemeral-tokens",
    ):
        with pytest.raises(KbMcpError) as exc_int:
            await client.internal_request("POST", disallowed_internal, json_data={})
        assert exc_int.value.code == McpErrorCode.VALIDATION_FAILED

    assert recorded == []

    bad_req_origin = httpx.Request("GET", "https://evil.example.com/api/v1/issues/KAN-1")
    with pytest.raises(KbMcpError) as exc_origin:
        client._verify_built_request(  # noqa: SLF001
            bad_req_origin, "/api/v1/issues/KAN-1", allow_internal=False
        )
    assert exc_origin.value.code == McpErrorCode.VALIDATION_FAILED

    bad_req_frag = httpx.Request("GET", "http://localhost/api/v1/issues/KAN-1#frag")
    with pytest.raises(KbMcpError) as exc_frag:
        client._verify_built_request(  # noqa: SLF001
            bad_req_frag, "/api/v1/issues/KAN-1", allow_internal=False
        )
    assert exc_frag.value.code == McpErrorCode.VALIDATION_FAILED

    bad_req_norm = httpx.Request("GET", "http://localhost/api/v1/other")
    with pytest.raises(KbMcpError) as exc_norm:
        client._verify_built_request(  # noqa: SLF001
            bad_req_norm, "/api/v1/issues/KAN-1", allow_internal=False
        )
    assert exc_norm.value.code == McpErrorCode.VALIDATION_FAILED

    bad_req_non_ascii = SimpleNamespace(
        url=SimpleNamespace(
            scheme="http",
            host="localhost",
            port=None,
            raw_path=b"/api/v1/issues/\xff",
            path="/api/v1/issues/KAN-1",
            fragment="",
        )
    )
    with pytest.raises(KbMcpError) as exc_ascii:
        client._verify_built_request(  # noqa: SLF001
            bad_req_non_ascii,  # type: ignore[arg-type]
            "/api/v1/issues/KAN-1",
            allow_internal=False,
        )
    assert exc_ascii.value.code == McpErrorCode.VALIDATION_FAILED

    bad_req_internal = httpx.Request("POST", "http://localhost/internal/v1/mcp/introspect")
    with pytest.raises(KbMcpError) as exc_blk_int:
        client._verify_built_request(  # noqa: SLF001
            bad_req_internal, "/internal/v1/mcp/introspect", allow_internal=False
        )
    assert exc_blk_int.value.code == McpErrorCode.VALIDATION_FAILED
    await client.aclose()


@pytest.mark.asyncio
async def test_case_2b_tool_handlers_encode_and_reject_traversal() -> None:
    """Case 2b: Tool handlers reject traversal fail-closed and encode ?, #, / with safe=''."""
    client, recorded = _make_recording_client()
    ctx_token = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=client,
            subject_token="kb_agt_subject",  # noqa: S106
            session_id="sess-sec",
            caller_scopes=frozenset({"admin:read", "admin:write"}),
        )
    )
    try:
        for bad_proj in (
            "../../internal/v1/mcp/ephemeral-tokens/by-execution/123/revoke#",
            "..",
            ".",
            "KAN\x00evil",
        ):
            with pytest.raises(KbMcpError) as exc_ct:
                await create_ticket({"project": bad_proj, "summary": "Exploit"})
            assert exc_ct.value.code == McpErrorCode.VALIDATION_FAILED

        for bad_id in ("../../internal/v1/mcp/introspect", "..", "KAN\x7f"):
            with pytest.raises(KbMcpError) as exc_rt:
                await read_ticket({"identifier": bad_id})
            assert exc_rt.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_acl:
            await manage_access_policies_tool(
                {"action": "inspect", "object": "../../internal/v1/mcp/introspect"}
            )
        assert exc_acl.value.code == McpErrorCode.VALIDATION_FAILED
        assert recorded == []

        ct_enc = await create_ticket({"project": "KAN?admin=1#frag", "summary": "Encoded test"})
        assert ct_enc["created"] == 1
        await read_ticket({"identifier": "KAN-1?secret=1#frag", "lod": "summary"})
        await read_ticket({"identifier": "KAN-1/comments", "lod": "summary"})
        await manage_access_policies_tool({"action": "inspect", "object": "docs/arch/auth?x=1#y"})
        help_bad = await build_help(
            "create_ticket",
            project="../../internal/v1/mcp/introspect",
            client=client,
        )
        assert help_bad["tool"] == "create_ticket"
    finally:
        reset_current_mcp_context(ctx_token)
        await client.aclose()

    raw_paths = [req.url.raw_path for req in recorded]
    assert b"/api/v1/projects/KAN%3Fadmin%3D1%23frag/issue-trees" in raw_paths
    assert b"/api/v1/issues/KAN-1%3Fsecret%3D1%23frag" in raw_paths
    assert b"/api/v1/issues/KAN-1%2Fcomments" in raw_paths
    assert b"/api/v1/admin/acl-entries/docs%2Farch%2Fauth%3Fx%3D1%23y/manifest" in raw_paths
    assert all(req.url.query == b"" or req.url.path == "/api/v1/resolve" for req in recorded)
    assert all(req.url.fragment == "" for req in recorded)
    assert not any("/internal/" in req.url.path for req in recorded)
    assert not any("/projects/.." in req.url.path for req in recorded)


@pytest.mark.asyncio
async def test_case_2c_verify_revoke_auth_blocks_mcp_gateway() -> None:
    """Case 2c: verify_revoke_auth in mcp_ephemeral.py rejects mcp-gateway with HTTP 403."""
    exec_id = uuid.uuid4()
    revoke_path = f"/internal/v1/mcp/ephemeral-tokens/by-execution/{exec_id}/revoke"
    mint_path = "/internal/v1/mcp/ephemeral-tokens"

    async def _build_req(path: str, principal: str) -> StarletteRequest:
        auth_hdr = create_internal_service_auth_header(
            principal=principal,
            method="POST",
            path=path,
            body_bytes=b"",
        )
        scope: dict[str, Any] = {
            "type": "http",
            "method": "POST",
            "path": path,
            "headers": [(b"x-kb-internal-auth", auth_hdr.encode("ascii"))],
        }

        async def _receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        return StarletteRequest(scope, _receive)

    gw_revoke_req = await _build_req(revoke_path, "mcp-gateway")
    with pytest.raises(ProblemException) as exc_rev:
        await verify_revoke_auth(gw_revoke_req)
    assert exc_rev.value.status == 403

    gw_mint_req = await _build_req(mint_path, "mcp-gateway")
    with pytest.raises(ProblemException) as exc_mint:
        await verify_mint_service_principal(gw_mint_req)
    assert exc_mint.value.status == 403

    for allowed_principal in ("agent-runtime", "kanban-api"):
        ok_req = await _build_req(revoke_path, allowed_principal)
        await verify_revoke_auth(ok_req)


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_3_mode_compatibility_parity() -> None:
    """Case 3: standalone_inprocess, cli_remote, and mtls modes share identical path guards."""
    for mode, base_url, token in (
        ("standalone_inprocess", None, None),
        ("cli_remote", "http://localhost:8080", "kb_cli_token"),
        ("mtls", None, None),
    ):
        client, recorded = _make_recording_client(mode=mode, base_url=base_url, api_token=token)
        try:
            res = await client.request("GET", "/api/v1/projects/KANBA")
            assert isinstance(res, dict)
            assert res["path"] == "/api/v1/projects/KANBA"

            with pytest.raises(KbMcpError) as exc_trav:
                await client.request("GET", "/api/v1/projects/../internal/v1/mcp/introspect")
            assert exc_trav.value.code == McpErrorCode.VALIDATION_FAILED

            with pytest.raises(KbMcpError) as exc_int:
                await client.request("POST", "/internal/v1/mcp/introspect", json_data={})
            assert exc_int.value.code == McpErrorCode.VALIDATION_FAILED
        finally:
            await client.aclose()

        assert len(recorded) == 1

    dummy_app = FastAPI()
    settings = McpSettings(mode="standalone_inprocess", auth_enabled=True)
    failing_client, _ = _make_recording_client()
    failing_client.internal_request = AsyncMock(  # type: ignore[method-assign]
        side_effect=KbMcpError(McpErrorCode.UPSTREAM_UNAVAILABLE, "introspect down")
    )
    mw = McpAuthMiddleware(
        dummy_app,
        surface=Surface.AGENT,
        internal_client=failing_client,
        settings=settings,
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mw), base_url="http://t") as hc:
        resp = await hc.post(
            "/mcp/agent",
            headers={"Authorization": "Bearer kb_agt_dummy_tok_for_sec_mcp_001"},
            json={},
        )
        assert resp.status_code == 401
    await failing_client.aclose()


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_boundary_and_validation_limits() -> None:
    """Case 4: Empty/malformed inputs, hierarchical path guards, and edge branches fail closed."""
    for empty_val in ("", "   ", None):
        with pytest.raises(KbMcpError) as exc_empty:
            encode_path_segment(empty_val, field_name="project")
        assert exc_empty.value.code == McpErrorCode.VALIDATION_FAILED

    for bad_hier in (
        "",
        "/",
        "docs//secret",
        "docs/a/../b",
        "docs/.",
        "docs/..",
        "docs/page?q=1",
        "docs/page#frag",
        "docs/page\\x",
        "docs/page\x00",
        "docs/",
    ):
        with pytest.raises(KbMcpError) as exc_hier:
            encode_hierarchical_path(bad_hier, field_name="identifier")
        assert exc_hier.value.code == McpErrorCode.VALIDATION_FAILED

    client, _ = _make_recording_client(
        {"/api/v1/admin/acl-entries/KAN-1/manifest": httpx.Response(200, json=["not-a-dict"])}
    )
    ctx_token = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_agt_admin",  # noqa: S106
            session_id="sess-bnd",
            caller_scopes=frozenset({"admin:read", "admin:write"}),
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_no_act:
            await manage_access_policies_tool({})
        assert exc_no_act.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_bad_act:
            await manage_access_policies_tool({"action": "bogus"})
        assert exc_bad_act.value.code == McpErrorCode.VALIDATION_FAILED

        non_dict_res = await manage_access_policies_tool({"action": "inspect", "object": "KAN-1"})
        assert non_dict_res == {"object": "KAN-1"}
    finally:
        reset_current_mcp_context(ctx_token)
        await client.aclose()

    ok_client, _ = _make_recording_client()
    ok_req = httpx.Request("POST", "http://localhost/internal/v1/mcp/introspect")
    ok_client._verify_built_request(  # noqa: SLF001
        ok_req, "/internal/v1/mcp/introspect", allow_internal=True
    )
    await ok_client.aclose()

    dummy = MagicMock()
    assert dummy is not None

    # Auth middleware edge branches: empty bearer token & allowed_workspace_ids/project_ids
    ok_intro_client, _ = _make_recording_client(
        {
            "/internal/v1/mcp/introspect": httpx.Response(
                200,
                json={
                    "active": True,
                    "scopes": ["agent:read"],
                    "allowed_workspace_ids": [str(uuid.uuid4())],
                    "allowed_project_ids": [str(uuid.uuid4())],
                },
            )
        }
    )
    ok_app = FastAPI()

    @ok_app.post("/mcp/agent")
    async def _ok_endpoint() -> dict[str, str]:
        return {"status": "ok"}

    ok_mw = McpAuthMiddleware(
        ok_app,
        surface=Surface.AGENT,
        internal_client=ok_intro_client,
        settings=McpSettings(mode="standalone_inprocess", auth_enabled=True),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=ok_mw), base_url="http://t"
    ) as hc:
        empty_tok_resp = await hc.post(
            "/mcp/agent",
            headers={"Authorization": "Bearer   "},
            json={},
        )
        assert empty_tok_resp.status_code == 401

        good_tok_resp = await hc.post(
            "/mcp/agent",
            headers={"Authorization": "Bearer kb_agt_valid_scope_ids_test"},
            json={},
        )
        assert good_tok_resp.status_code == 200
    await ok_intro_client.aclose()

    # InMemorySessionStore stateless ID decoding boundary checks
    store = InMemorySessionStore()
    assert store.get_session("mcss1.onlyonepart") is None
    assert store.get_session("mcss1..sig") is None
    assert store.get_session("mcss1.abc.") is None
