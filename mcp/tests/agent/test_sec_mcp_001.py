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

from kanban.api.deps import PrincipalContext, get_principal, get_rls_session
from kanban.api.internal.mcp_ephemeral import verify_mint_service_principal, verify_revoke_auth
from kanban.api.problems import ProblemException
from kanban.api.v1.admin.acl import router as admin_acl_router
from kanban.auth.mfa.policy import require_admin_aal2
from kanban.security.access_manifest import AccessManifest, InheritedScope
from kanban.security.service_auth import create_internal_service_auth_header
from mcp.admin.tools.manage_ai_and_agent_runners import manage_ai_and_agent_runners
from mcp.admin.tools.manage_custom_fields_and_scripts import manage_custom_fields_and_scripts
from mcp.admin.tools.manage_workflow_interceptors import manage_workflow_interceptors
from mcp.app import create_mcp_app
from mcp.auth import McpAuthMiddleware
from mcp.cli.auth import ResolvedConfig
from mcp.cli.schema_cli import execute_tool_action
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
from mcp.surfaces.admin.architect_project import architect_project
from mcp.surfaces.admin.manage_access_policies import manage_access_policies_tool
from mcp.surfaces.admin.manage_auth_cards import manage_auth_cards
from mcp.surfaces.admin.manage_cycles_and_modules import manage_cycles_and_modules
from mcp.surfaces.admin.manage_principals_and_groups import manage_principals_and_groups_tool
from mcp.surfaces.admin.override_ticket_provenance import override_ticket_provenance
from mcp.surfaces.agent import create_agent_registry
from mcp.surfaces.agent.begin_work import begin_work
from mcp.surfaces.agent.create_ticket import create_ticket
from mcp.surfaces.agent.read_ticket import read_ticket
from mcp.surfaces.agent.update_ticket import update_ticket
from mcp.surfaces.agent.workpad import update_workpad
from mcp.surfaces.docs.create import create_handler
from mcp.surfaces.docs.link_knowledge import link_knowledge_handler
from mcp.surfaces.docs.manage_stickies import manage_stickies_handler
from mcp.surfaces.docs.promote_sticky_to_doc import promote_sticky_to_doc_handler
from mcp.surfaces.docs.read_doc import read_doc_handler
from mcp.surfaces.docs.search import search_handler
from mcp.surfaces.docs.update import update_handler
from mcp.surfaces.docs.upsert_doc import upsert_doc_handler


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
        "/oauth/token",
        "/mcp/admin",
        "/api/v2/issues/KAN-1",
    ]
    for bad_path in hostile_paths:
        with pytest.raises(KbMcpError) as exc_info:
            await client.request("POST", bad_path, json_data={})
        assert exc_info.value.code == McpErrorCode.VALIDATION_FAILED, f"Failed for {bad_path!r}"

    for non_v1_built in ("/oauth/token", "/mcp/admin", "/api/v2/issues"):
        built_non_v1 = httpx.Request("POST", f"http://localhost{non_v1_built}")
        with pytest.raises(KbMcpError) as exc_non_v1:
            client._verify_built_request(  # noqa: SLF001
                built_non_v1,
                non_v1_built,
                allow_internal=False,
            )
        assert exc_non_v1.value.code == McpErrorCode.VALIDATION_FAILED

    assert recorded == []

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
    """Case 2b: Tool handlers reject traversal/slash fail-closed and encode ?, # with safe=''."""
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
            "KAN/members",
        ):
            with pytest.raises(KbMcpError) as exc_ct:
                await create_ticket({"project": bad_proj, "summary": "Exploit"})
            assert exc_ct.value.code == McpErrorCode.VALIDATION_FAILED

        for bad_id in (
            "../../internal/v1/mcp/introspect",
            "..",
            "KAN\x7f",
            "KAN-1/comments",
            "KAN-1%2fcomments",
            "KAN-1\\comments",
        ):
            with pytest.raises(KbMcpError) as exc_rt:
                await read_ticket({"identifier": bad_id, "lod": "summary"})
            assert exc_rt.value.code == McpErrorCode.VALIDATION_FAILED

        for bad_help_proj in ("../../internal/v1/mcp/introspect", "KAN/members"):
            with pytest.raises(KbMcpError) as exc_help:
                await build_help("create_ticket", project=bad_help_proj, client=client)
            assert exc_help.value.code == McpErrorCode.VALIDATION_FAILED

        for bad_acl_obj in (
            "../../internal/v1/mcp/introspect",
            "docs/arch/auth?x=1#y",
            "/",
            "//",
            "//docs/arch",
        ):
            with pytest.raises(KbMcpError) as exc_acl:
                await manage_access_policies_tool({"action": "inspect", "object": bad_acl_obj})
            assert exc_acl.value.code == McpErrorCode.VALIDATION_FAILED

        assert recorded == []

        ct_enc = await create_ticket({"project": "KAN?admin=1#frag", "summary": "Encoded test"})
        assert ct_enc["created"] == 1
        await read_ticket({"identifier": "KAN-1?secret=1#frag", "lod": "summary"})
        await manage_access_policies_tool({"action": "inspect", "object": "docs/arch/auth"})
        await manage_access_policies_tool({"action": "inspect", "object": "KAN-1?x=1#y"})
    finally:
        reset_current_mcp_context(ctx_token)
        await client.aclose()

    raw_paths = [req.url.raw_path for req in recorded]
    assert b"/api/v1/projects/KAN%3Fadmin%3D1%23frag/issue-trees" in raw_paths
    assert b"/api/v1/issues/KAN-1%3Fsecret%3D1%23frag" in raw_paths
    assert b"/api/v1/admin/acl-entries/docs/arch/auth/manifest" in raw_paths
    assert b"/api/v1/admin/acl-entries/KAN-1%3Fx%3D1%23y/manifest" in raw_paths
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


@pytest.mark.asyncio
async def test_case_5_real_asgi_acl_manifest_path_route_and_internal_v1_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 5: Real ASGITransport /{object_id:path}/manifest parity and /api/v1/internal/* block."""
    captured_object_ids: list[str] = []
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()

    async def _fake_inspect_access_manifest(
        _session: object,
        _caller: object,
        object_id: str | uuid.UUID,
    ) -> AccessManifest:
        captured_object_ids.append(str(object_id))
        return AccessManifest(
            pill_label="Project",
            explicit_grant_count=0,
            inherited_scope=InheritedScope(
                kind="project",
                scope_label="Project: KAN",
                workspace_id=ws_id,
                workspace_name="Workspace",
                project_id=proj_id,
                project_key="KAN",
                project_name="Kanban",
            ),
        )

    monkeypatch.setattr(
        "kanban.admin.acl_service.inspect_access_manifest",
        _fake_inspect_access_manifest,
    )

    asgi_app = FastAPI()
    asgi_app.include_router(admin_acl_router, prefix="/api/v1")

    principal = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=ws_id,
        token_scopes=("admin:read",),
        aal_level=2,
    )

    def _fake_rls_session() -> MagicMock:
        return MagicMock()

    asgi_app.dependency_overrides[require_admin_aal2] = lambda: principal
    asgi_app.dependency_overrides[get_principal] = lambda: principal
    asgi_app.dependency_overrides[get_rls_session] = _fake_rls_session

    client = KanbanApiClient(
        McpSettings(mode="standalone_inprocess"),
        kanban_app=asgi_app,
        mode="standalone_inprocess",
    )
    ctx_token = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_adm_test",  # noqa: S106
            session_id="sess-asgi",
            caller_scopes=frozenset({"admin:read", "admin:write"}),
        )
    )
    try:
        acl_res = await manage_access_policies_tool(
            {"action": "inspect", "object": "docs/arch/auth"}
        )
        assert acl_res["object"] == "docs/arch/auth"
        assert acl_res["inherited_scope"] == "Project: KAN"
        assert captured_object_ids == ["docs/arch/auth"]
    finally:
        reset_current_mcp_context(ctx_token)
        await client.aclose()

    # Verify /api/v1/internal/* and percent-decoded/case variants are blocked with 0 dispatches
    rec_client, recorded = _make_recording_client()
    try:
        for internal_api_path in (
            "/api/v1/internal/gate-worker/claim",
            "/api/v1/internal",
            "/api/v1/internal/",
            "/API/V1/INTERNAL/gate-worker/claim",
            "/api/v2/internal/anything",
            "/api/v1/%69nternal/gate-worker/claim",
            "/api/v1/internal%2Fgate-worker/claim",
            "/api/v1/internal%252Fgate-worker/claim",
        ):
            with pytest.raises(KbMcpError) as exc_int:
                await rec_client.request("POST", internal_api_path, json_data={})
            assert exc_int.value.code == McpErrorCode.VALIDATION_FAILED, internal_api_path

        built_api_internal = httpx.Request(
            "POST", "http://localhost/api/v1/internal/gate-worker/claim"
        )
        with pytest.raises(KbMcpError) as exc_built:
            rec_client._verify_built_request(  # noqa: SLF001
                built_api_internal,
                "/api/v1/internal/gate-worker/claim",
                allow_internal=False,
            )
        assert exc_built.value.code == McpErrorCode.VALIDATION_FAILED
        assert recorded == []
    finally:
        await rec_client.aclose()


@pytest.mark.asyncio
async def test_case_6a_search_and_agent_handlers_fail_closed() -> None:
    """Case 6a: search and agent tool handlers fail closed without swallowing."""
    subject_tok = "kb_agt_test"
    client, recorded = _make_recording_client(
        {
            "/api/v1/docs/arch": httpx.Response(
                200,
                json={
                    "id": str(uuid.uuid4()),
                    "canonical_key": "docs/arch",
                    "title": "Architecture",
                    "body_markdown": "# Architecture\n\nDetails",
                    "etag": "a" * 64,
                },
            ),
            "/api/v1/docs/arch/tree": httpx.Response(200, json=[]),
            "/api/v1/pages/docs/arch/auth": httpx.Response(
                200,
                json={
                    "id": str(uuid.uuid4()),
                    "canonical_key": "docs/arch/auth",
                    "title": "Auth Architecture",
                    "body_markdown": "# Auth\n\nDetails",
                    "etag": "b" * 64,
                },
            ),
            "/api/v1/objects/1/links": httpx.Response(200, json={"outbound": [], "inbound": []}),
        }
    )

    for bad_proj in ("KAN/issues", "../../internal/v1/mcp/introspect"):
        with pytest.raises(KbMcpError) as exc_search:
            await search_handler(
                {"project": bad_proj, "include_tree": True, "type": "ALL"},
                client=client,
                subject_token=subject_tok,
            )
        assert exc_search.value.code == McpErrorCode.VALIDATION_FAILED
    assert recorded == []

    with pytest.raises(KbMcpError) as exc_search_id:
        await search_handler(
            {"id": "../../internal/v1/mcp/introspect"},
            client=client,
            subject_token=subject_tok,
        )
    assert exc_search_id.value.code == McpErrorCode.VALIDATION_FAILED
    assert recorded == []

    doc_found = await search_handler(
        {"id": "docs/arch", "include_tree": True},
        client=client,
        subject_token=subject_tok,
    )
    assert doc_found["kind"] == "doc"
    assert doc_found["key"] == "docs/arch"
    assert any(req.url.path == "/api/v1/docs/arch" for req in recorded)

    page_found = await search_handler(
        {"id": "docs/arch/auth"},
        client=client,
        subject_token=subject_tok,
    )
    assert page_found["kind"] == "page"
    assert page_found["key"] == "docs/arch/auth"
    assert any(req.url.path == "/api/v1/pages/docs/arch/auth" for req in recorded)

    recorded.clear()
    ctx_token = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=client,
            subject_token=subject_tok,
            session_id="sess-agent",
            caller_scopes=frozenset({"agent:read", "agent:write"}),
        )
    )
    try:
        for bad_ticket in ("KAN-1/workpad", "../../internal/v1/mcp/introspect"):
            with pytest.raises(KbMcpError) as exc_upd:
                await update_ticket({"identifier": bad_ticket, "summary": "x"})
            assert exc_upd.value.code == McpErrorCode.VALIDATION_FAILED

            with pytest.raises(KbMcpError) as exc_bw:
                await begin_work({"identifier": bad_ticket, "plan_markdown": "plan"})
            assert exc_bw.value.code == McpErrorCode.VALIDATION_FAILED

            with pytest.raises(KbMcpError) as exc_wp:
                await update_workpad({"identifier": bad_ticket, "body_markdown": "pad"})
            assert exc_wp.value.code == McpErrorCode.VALIDATION_FAILED
        assert recorded == []
    finally:
        reset_current_mcp_context(ctx_token)
        await client.aclose()


@pytest.mark.asyncio
async def test_case_6b_docs_handlers_fail_closed() -> None:
    """Case 6b: docs handlers fail closed on traversal or slash in single-segment IDs."""
    client, recorded = _make_recording_client()
    with pytest.raises(KbMcpError) as exc_rd:
        await read_doc_handler({"identifier": "../../internal/v1/mcp/introspect"}, client=client)
    assert exc_rd.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_cr:
        await create_handler(
            {"type": "STICKY", "title": "t", "project": "KAN/issues"},
            client=client,
        )
    assert exc_cr.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_up:
        await upsert_doc_handler(
            {
                "identifier": "../../internal/v1/mcp/introspect",
                "if_match": "a" * 64,
                "body_markdown": "x",
            },
            client=client,
        )
    assert exc_up.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_ms:
        await manage_stickies_handler(
            {"action": "list", "project": "KAN/issues"},
            client=client,
        )
    assert exc_ms.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_ud:
        await update_handler(
            {"id": "../../internal/v1/mcp/introspect", "content": "x"},
            client=client,
        )
    assert exc_ud.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_lk:
        await link_knowledge_handler(
            {
                "source": "../../internal/v1/mcp/introspect",
                "target": "KAN-1",
                "target_kind": "ISSUE",
            },
            client=client,
        )
    assert exc_lk.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_pr:
        await promote_sticky_to_doc_handler(
            {"sticky": "not-a-uuid/../../evil"},
            client=client,
        )
    assert exc_pr.value.code == McpErrorCode.VALIDATION_FAILED
    assert recorded == []
    await client.aclose()


@pytest.mark.asyncio
async def test_case_6c_admin_handlers_fail_closed() -> None:
    """Case 6c: admin handlers fail closed on traversal or slash in single-segment IDs."""
    client, recorded = _make_recording_client()
    ctx_token = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_adm_test",  # noqa: S106
            session_id="sess-handlers",
            caller_scopes=frozenset({"admin:read", "admin:write", "admin:destructive"}),
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_ac:
            await manage_auth_cards({"action": "get", "card": "ldap/../../evil"})
        assert exc_ac.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_pg:
            await manage_principals_and_groups_tool({"action": "get", "principal": "@a/b"})
        assert exc_pg.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_ap:
            await architect_project({"action": "get", "project": "KAN/issues"})
        assert exc_ap.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_cm:
            await manage_cycles_and_modules({"action": "list_cycles", "project": "KAN/issues"})
        assert exc_cm.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_otp:
            await override_ticket_provenance(
                {
                    "action": "override_creator",
                    "issue": "KAN-1/workpad",
                    "new_creator": "@adam",
                    "reason": "Audit remediation verification check",
                }
            )
        assert exc_otp.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_wi:
            await manage_workflow_interceptors({"action": "enable", "hook": "hook/../../evil"})
        assert exc_wi.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_cf:
            await manage_custom_fields_and_scripts(
                {"action": "list_fields", "project": "KAN/issues"}
            )
        assert exc_cf.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_ai:
            await manage_ai_and_agent_runners(
                {"action": "disable_provider", "id": "prov/../../evil"}
            )
        assert exc_ai.value.code == McpErrorCode.VALIDATION_FAILED

        assert recorded == []
    finally:
        reset_current_mcp_context(ctx_token)
        await client.aclose()


@pytest.mark.asyncio
async def test_case_7a_workpad_full_coverage() -> None:
    """Case 7a: Cover update_workpad happy path, help, validation limits, and error mapping."""
    client, _ = _make_recording_client(
        {
            "/api/v1/issues/KAN-1/workpad": httpx.Response(
                200, json={"id": "wp-1", "revision": 2, "body_markdown": "updated"}
            ),
            "/api/v1/issues/KAN-2/workpad": httpx.Response(200, json=["not-a-dict"]),
        }
    )
    help_res = await update_workpad({"identifier": "help"}, client=client)
    assert help_res["tool"] == "update_workpad"

    for bad_args in (
        {"identifier": "KAN-1", "body_markdown": "x", "extra": 1},
        {"body_markdown": "x"},
        {"identifier": "   ", "body_markdown": "x"},
        {"identifier": "A" * 201, "body_markdown": "x"},
        {"identifier": "KAN-1"},
        {"identifier": "KAN-1", "body_markdown": 123},
        {"identifier": "KAN-1", "body_markdown": "x" * 65537},
    ):
        with pytest.raises(KbMcpError) as exc_wp:
            await update_workpad(bad_args, client=client)
        assert exc_wp.value.code == McpErrorCode.VALIDATION_FAILED

    ok_res = await update_workpad(
        {"identifier": "KAN-1", "body_markdown": "updated", "revision": 1},
        client=client,
    )
    assert ok_res["revision"] == 2

    with pytest.raises(KbMcpError) as exc_bad_resp:
        await update_workpad({"identifier": "KAN-2", "body_markdown": "x"}, client=client)
    assert exc_bad_resp.value.code == McpErrorCode.UPSTREAM_ERROR
    await client.aclose()


@pytest.mark.asyncio
async def test_case_7b_validation_propagation_and_extra_branches() -> None:
    """Case 7b: Cover VALIDATION_FAILED propagation across try/except fallback paths."""
    val_422 = httpx.Response(
        422, json={"code": "VALIDATION_FAILED", "detail": "Upstream validation rejected"}
    )
    client_422, _ = _make_recording_client(
        {
            "/api/v1/stickies/00000000-0000-0000-0000-000000000001": val_422,
            "/api/v1/pages/sub": val_422,
            "/api/v1/pages/a/b/c": val_422,
            "/api/v1/docs/doc1": val_422,
            "/api/v1/pages/doc1": val_422,
            "/api/v1/docs": val_422,
            "/api/v1/stickies": val_422,
            "/api/v1/projects/00000000-0000-0000-0000-000000000001/states": val_422,
        }
    )
    sticky_uuid = "00000000-0000-0000-0000-000000000001"

    for search_args in (
        {"id": sticky_uuid, "type": "STICKY"},
        {"id": "pages/sub"},
        {"id": "a/b/c"},
        {"id": "docs/doc1", "type": "DOC"},
        {"id": "doc1"},
        {"project": "KAN", "include_tree": True, "type": "DOC"},
        {"project": "KAN", "type": "STICKY"},
        {"type": "DOC"},
        {"type": "STICKY"},
    ):
        if "project" in search_args:
            val_client, _ = _make_recording_client(
                {
                    "/api/v1/projects/KAN/docs/tree": val_422,
                    "/api/v1/projects/KAN/stickies": val_422,
                }
            )
            with pytest.raises(KbMcpError) as exc_s:
                await search_handler(search_args, client=val_client)
            assert exc_s.value.code == McpErrorCode.VALIDATION_FAILED
            await val_client.aclose()
        else:
            with pytest.raises(KbMcpError) as exc_s:
                await search_handler(search_args, client=client_422)
            assert exc_s.value.code == McpErrorCode.VALIDATION_FAILED

    for call in (
        read_doc_handler({"identifier": sticky_uuid}, client=client_422),
        read_doc_handler({"identifier": "pages/sub"}, client=client_422),
        upsert_doc_handler(
            {"identifier": "doc1", "if_match": "a" * 64, "body_markdown": "x"},
            client=client_422,
        ),
        promote_sticky_to_doc_handler(
            {"sticky": sticky_uuid, "parent": "pages/sub"},
            client=client_422,
        ),
        update_handler({"id": sticky_uuid, "content": "x"}, client=client_422),
        update_handler({"id": "pages/sub", "content": "x"}, client=client_422),
        link_knowledge_handler(
            {
                "source": sticky_uuid,
                "target": "KAN-1",
                "target_kind": "ISSUE",
                "link_type": "VERIFIED_BY_DOC",
            },
            client=client_422,
        ),
        link_knowledge_handler(
            {"source": "pages/sub", "target": "KAN-1", "target_kind": "ISSUE"},
            client=client_422,
        ),
    ):
        with pytest.raises(KbMcpError) as exc_c:
            await call
        assert exc_c.value.code == McpErrorCode.VALIDATION_FAILED

    ctx_token = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client_422,
            subject_token="kb_adm_test",  # noqa: S106
            session_id="sess-7b",
            caller_scopes=frozenset({"admin:read", "admin:write", "admin:destructive"}),
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_ai_slug:
            await manage_ai_and_agent_runners(
                {"action": "upsert_agent_definition", "slug": "bad/slug"}
            )
        assert exc_ai_slug.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_wi_help:
            await manage_workflow_interceptors({"action": "help", "project": sticky_uuid})
        assert exc_wi_help.value.code == McpErrorCode.VALIDATION_FAILED
    finally:
        reset_current_mcp_context(ctx_token)
        await client_422.aclose()


@pytest.mark.asyncio
async def test_case_8a_real_asgi_blocks_slash_segment_sibling_routes() -> None:
    """Case 8a: Real ASGITransport rejects slash inputs fail-closed before sibling routes."""
    dispatched_hits: list[str] = []
    asgi_app = FastAPI()

    @asgi_app.get("/api/v1/issues/{issue_id}/workpad")
    async def _sibling_workpad(issue_id: str) -> dict[str, str]:
        dispatched_hits.append(f"workpad:{issue_id}")
        return {"issue_id": issue_id}

    @asgi_app.post("/api/v1/projects/{project_id}/members/issue-trees")
    async def _sibling_members_tree(project_id: str) -> dict[str, str]:
        dispatched_hits.append(f"members_tree:{project_id}")
        return {"project_id": project_id}

    @asgi_app.get("/api/v1/projects/{project_id}/members")
    async def _sibling_members(project_id: str) -> dict[str, str]:
        dispatched_hits.append(f"members:{project_id}")
        return {"project_id": project_id}

    @asgi_app.get("/api/v1/issues/{issue_id}")
    async def _sibling_issue(issue_id: str) -> dict[str, str]:
        dispatched_hits.append(f"issue:{issue_id}")
        return {"issue_id": issue_id}

    @asgi_app.post("/api/v1/projects/{project_id}/issue-trees")
    async def _sibling_issue_trees(project_id: str) -> dict[str, str]:
        dispatched_hits.append(f"issue_trees:{project_id}")
        return {"project_id": project_id}

    asgi_client = KanbanApiClient(
        McpSettings(mode="standalone_inprocess"),
        kanban_app=asgi_app,
        mode="standalone_inprocess",
    )
    ctx_token = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=asgi_client,
            subject_token="kb_agt_test",  # noqa: S106
            session_id="sess-asgi-neg",
            caller_scopes=frozenset({"agent:read", "agent:write"}),
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_rt_slash:
            await read_ticket({"identifier": "KAN-1/workpad"})
        assert exc_rt_slash.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_ct_slash:
            await create_ticket({"project": "KAN/members", "summary": "help"})
        assert exc_ct_slash.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_help_slash:
            await build_help("create_ticket", project="KAN/members", client=asgi_client)
        assert exc_help_slash.value.code == McpErrorCode.VALIDATION_FAILED

        assert dispatched_hits == []
    finally:
        reset_current_mcp_context(ctx_token)
        await asgi_client.aclose()


@pytest.mark.asyncio
async def test_case_8b_read_ticket_subloaders_and_help_propagation() -> None:
    """Case 8b: Verify read_ticket sub-loaders and help propagate VALIDATION_FAILED."""
    val_422 = httpx.Response(
        422, json={"code": "VALIDATION_FAILED", "detail": "Upstream validation rejected"}
    )
    base_issue_resp = httpx.Response(
        200,
        json={
            "key": "KAN-99",
            "summary": "S",
            "state": {"name": "Backlog", "state_group": "backlog"},
            "priority": {"slug": "medium"},
            "description_markdown": "Body",
            "labels": [],
            "assignees": [],
            "etag": "e99",
        },
    )
    for sub_path in (
        "/api/v1/objects/KAN-99/links",
        "/api/v1/issues/KAN-99/comments",
        "/api/v1/issues/KAN-99/activity",
        "/api/v1/issues/KAN-99/workpad",
    ):
        resp_map: dict[str, httpx.Response] = {
            "/api/v1/issues/KAN-99": base_issue_resp,
            "/api/v1/objects/KAN-99/links": httpx.Response(
                200, json={"outbound": [], "inbound": []}
            ),
            "/api/v1/issues/KAN-99/comments": httpx.Response(200, json={"items": []}),
            "/api/v1/issues/KAN-99/activity": httpx.Response(200, json={"items": []}),
            "/api/v1/issues/KAN-99/workpad": httpx.Response(200, json={"body_markdown": "ok"}),
        }
        resp_map[sub_path] = val_422
        sub_client, _ = _make_recording_client(resp_map)
        sub_tok = set_current_mcp_context(
            McpRequestContext(
                surface=Surface.AGENT,
                client=sub_client,
                subject_token="kb_agt_test",  # noqa: S106
                session_id="sess-sub",
                caller_scopes=frozenset({"agent:read"}),
            )
        )
        try:
            with pytest.raises(KbMcpError) as exc_sub:
                await read_ticket({"identifier": "KAN-99", "lod": "full"})
            assert exc_sub.value.code == McpErrorCode.VALIDATION_FAILED
        finally:
            reset_current_mcp_context(sub_tok)
            await sub_client.aclose()

    # Non-VALIDATION_FAILED upstream errors on read_ticket sub-loaders still degrade gracefully
    err_500 = httpx.Response(500, json={"detail": "transient upstream error"})
    degrade_client, _ = _make_recording_client(
        {
            "/api/v1/issues/KAN-99": base_issue_resp,
            "/api/v1/objects/KAN-99/links": err_500,
            "/api/v1/issues/KAN-99/comments": err_500,
            "/api/v1/issues/KAN-99/activity": err_500,
            "/api/v1/issues/KAN-99/workpad": err_500,
        }
    )
    deg_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=degrade_client,
            subject_token="kb_agt_test",  # noqa: S106
            session_id="sess-deg",
            caller_scopes=frozenset({"agent:read"}),
        )
    )
    try:
        deg_res = await read_ticket({"identifier": "KAN-99", "lod": "full"})
        assert deg_res["key"] == "KAN-99"
        assert deg_res["links"] is None
        assert deg_res["comments"] == []
        assert deg_res["activity"] == []
        assert deg_res["workpad"] is None
    finally:
        reset_current_mcp_context(deg_tok)
        await degrade_client.aclose()


@pytest.mark.asyncio
async def test_case_8c_search_validation_and_fallback_branches() -> None:
    """Case 8c: Cover remaining search.py VALIDATION_FAILED propagation and fallback branches."""
    val_422 = httpx.Response(
        422, json={"code": "VALIDATION_FAILED", "detail": "Upstream validation rejected"}
    )
    sticky_id = "00000000-0000-0000-0000-000000000099"
    dummy_client, _ = _make_recording_client()
    with pytest.raises(KbMcpError) as exc_bad_type:
        await search_handler({"type": "BOGUS"}, client=dummy_client)
    assert exc_bad_type.value.code == McpErrorCode.VALIDATION_FAILED
    await dummy_client.aclose()

    search_page_fb_client, _ = _make_recording_client(
        {
            "/api/v1/docs/slug": httpx.Response(404, json={"detail": "missing"}),
            "/api/v1/pages/docs/slug": httpx.Response(
                200,
                json={
                    "id": "p1",
                    "canonical_key": "docs/slug",
                    "title": "Page Fallback",
                },
            ),
            "/api/v1/projects/KAN/stickies": httpx.Response(404, json={"detail": "missing"}),
        }
    )
    fb_page = await search_handler({"id": "docs/slug"}, client=search_page_fb_client)
    assert fb_page["kind"] == "page"
    fb_stickies = await search_handler(
        {"project": "KAN", "type": "STICKY"}, client=search_page_fb_client
    )
    assert fb_stickies["stickies"] == []
    await search_page_fb_client.aclose()

    for search_err_map, search_args in (
        (
            {
                "/api/v1/docs/slug": httpx.Response(404, json={"detail": "missing"}),
                "/api/v1/pages/docs/slug": val_422,
            },
            {"id": "docs/slug"},
        ),
        (
            {
                f"/api/v1/stickies/{sticky_id}": httpx.Response(
                    200,
                    json={"id": sticky_id, "body_markdown": "# S", "color_token": "amber"},
                ),
                f"/api/v1/objects/{sticky_id}/links": val_422,
            },
            {"id": sticky_id, "lod": "full"},
        ),
        (
            {
                "/api/v1/docs/arch": httpx.Response(
                    200,
                    json={"id": "doc-1", "canonical_key": "docs/arch", "title": "Arch"},
                ),
                "/api/v1/docs/doc-1/tree": val_422,
            },
            {"id": "docs/arch", "include_tree": True},
        ),
        (
            {
                "/api/v1/docs/arch": httpx.Response(
                    200,
                    json={"id": "doc-1", "canonical_key": "docs/arch", "title": "Arch"},
                ),
                "/api/v1/docs/doc-1/tree": httpx.Response(200, json=[]),
                "/api/v1/objects/doc-1/links": val_422,
            },
            {"id": "docs/arch", "lod": "full"},
        ),
    ):
        s_client, _ = _make_recording_client(search_err_map)
        try:
            with pytest.raises(KbMcpError) as exc_s_err:
                await search_handler(search_args, client=s_client)
            assert exc_s_err.value.code == McpErrorCode.VALIDATION_FAILED
        finally:
            await s_client.aclose()

    for help_map in (
        {"/api/v1/resolve": val_422},
        {"/api/v1/resolve": httpx.Response(200, json={"key": "KAN/bad"})},
        {
            "/api/v1/resolve": httpx.Response(200, json={"key": "KAN"}),
            "/api/v1/projects/KAN": val_422,
        },
    ):
        h_client, _ = _make_recording_client(help_map)
        try:
            with pytest.raises(KbMcpError) as exc_h:
                await build_help("create_ticket", project="KAN", client=h_client)
            assert exc_h.value.code == McpErrorCode.VALIDATION_FAILED
        finally:
            await h_client.aclose()


@pytest.mark.asyncio
async def test_case_8d_jit_help_asgi_jsonrpc_and_cli_fail_closed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Case 8d: Hostile project in JIT help fails closed in build_help, ASGI JSON-RPC, and CLI."""
    for bad_proj in ("../../internal/v1/mcp/introspect", "KAN/members"):
        with pytest.raises(KbMcpError) as exc_none:
            await build_help("create_ticket", project=bad_proj, client=None)
        assert exc_none.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_meta:
            await build_help(
                "create_ticket",
                project=bad_proj,
                client=None,
                project_metadata={"key": "KAN"},
            )
        assert exc_meta.value.code == McpErrorCode.VALIDATION_FAILED

    rec_client, recorded = _make_recording_client()
    mcp_app = create_mcp_app(
        McpSettings(mode="standalone_inprocess", auth_enabled=False),
        agent_registry=create_agent_registry(),
        internal_client=rec_client,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mcp_app),
        base_url="http://test",
    ) as asgi_client:
        init_resp = await asgi_client.post(
            "/mcp/agent",
            headers={"MCP-Protocol-Version": "2025-06-18"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "sec-mcp-001", "version": "1.0"},
                },
            },
        )
        assert init_resp.status_code == 200
        session_id = init_resp.headers["mcp-session-id"]
        rpc_headers = {
            "MCP-Protocol-Version": "2025-06-18",
            "mcp-session-id": session_id,
        }

        for req_idx, bad_proj in enumerate(
            ("../../internal/v1/mcp/introspect", "KAN/members"),
            start=2,
        ):
            rpc_resp = await asgi_client.post(
                "/mcp/agent",
                headers=rpc_headers,
                json={
                    "jsonrpc": "2.0",
                    "id": req_idx,
                    "method": "tools/call",
                    "params": {
                        "name": "create_ticket",
                        "arguments": {"project": bad_proj, "summary": "help"},
                    },
                },
            )
            assert rpc_resp.status_code == 200
            rpc_body = rpc_resp.json()
            assert rpc_body["result"]["isError"] is True
            err_yaml = rpc_body["result"]["content"][0]["text"]
            assert "VALIDATION_FAILED" in err_yaml

    agent_reg = create_agent_registry()
    create_spec = agent_reg.get("create_ticket")
    assert create_spec is not None
    cli_cfg = ResolvedConfig(
        url="http://localhost:8080",
        workspace="ws",
        project="KAN",
        token="kb_cli_test",  # noqa: S106
    )

    for bad_proj in ("../../internal/v1/mcp/introspect", "KAN/members"):
        capsys.readouterr()
        rc = await execute_tool_action(
            Surface.AGENT,
            create_spec,
            {"project": bad_proj, "summary": "help"},
            cli_cfg,
            internal_client=rec_client,
        )
        assert rc == 2
        captured = capsys.readouterr()
        assert "VALIDATION_FAILED" in captured.err

    capsys.readouterr()
    rc_none = await execute_tool_action(
        Surface.AGENT,
        create_spec,
        {"project": "../../internal/v1/mcp/introspect", "summary": "help"},
        cli_cfg,
        internal_client=None,
    )
    assert rc_none == 2
    assert "VALIDATION_FAILED" in capsys.readouterr().err

    assert recorded == []
    await rec_client.aclose()
