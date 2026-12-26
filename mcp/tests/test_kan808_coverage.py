# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Targeted branch & statement coverage tests for KAN-808 touched MCP modules."""

from __future__ import annotations

import argparse
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mcp.admin.tools.manage_ai_and_agent_runners import manage_ai_and_agent_runners
from mcp.cli.auth import ResolvedConfig
from mcp.cli.schema_cli import (
    _add_global_flags,
    _add_tool_arguments_to_parser,
    _apply_predicate_filter,
    _normalize_parsed_arguments,
    execute_tool_action,
    parse_and_execute_cli,
)
from mcp.context import McpRequestContext, reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import KanbanApiClient
from mcp.registry import Surface, ToolSpec
from mcp.settings import McpSettings
from mcp.surfaces.admin.architect_project import (
    _map_api_error_to_mcp_error,
    architect_project,
)
from mcp.surfaces.admin.manage_auth_cards import manage_auth_cards
from mcp.surfaces.admin.manage_principals_and_groups import manage_principals_and_groups_tool
from mcp.surfaces.agent.begin_work import begin_work
from mcp.surfaces.agent.link_objects import link_objects
from mcp.surfaces.agent.update_ticket import update_ticket
from mcp.surfaces.docs.link_knowledge import link_knowledge_handler
from mcp.surfaces.docs.promote_sticky_to_doc import promote_sticky_to_doc_handler
from mcp.surfaces.docs.read_doc import read_doc_handler
from mcp.surfaces.docs.update import update_handler
from mcp.surfaces.docs.upsert_doc import upsert_doc_handler

if TYPE_CHECKING:
    from collections.abc import Callable


def _make_client(handler: Callable[[httpx.Request], httpx.Response]) -> KanbanApiClient:
    """Create a standalone_inprocess KanbanApiClient backed by a custom MockTransport."""
    return KanbanApiClient(
        McpSettings(mode="standalone_inprocess"),
        transport=httpx.MockTransport(handler),
        mode="standalone_inprocess",
    )


def _make_table_client(
    routes: dict[tuple[str, str], httpx.Response | Callable[[httpx.Request], httpx.Response]],
    *,
    default_status: int = 404,
) -> KanbanApiClient:
    """Create a KanbanApiClient backed by a (method, path) lookup table."""

    def _handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/auth/session":
            return httpx.Response(200, json={"csrf_token": "csrf_tok"})
        entry = routes.get((req.method, req.url.path))
        if callable(entry):
            return entry(req)
        if entry is not None:
            return entry
        if default_status == 200:
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(default_status, json={"detail": "missing"})

    return _make_client(_handler)


@pytest.mark.asyncio
async def test_upsert_doc_coverage_branches() -> None:
    """Cover upsert_doc create/update/error branches including doc canonical updates."""
    etag_val = "a" * 64
    client = _make_table_client(
        {
            (
                "GET",
                "/api/v1/docs/doc-a",
            ): httpx.Response(
                200,
                json={
                    "id": "d-1",
                    "canonical_key": "docs/doc-a",
                    "body_markdown": "## Intro\n\nOld text",
                    "etag": etag_val,
                    "version_seq": 1,
                },
            ),
            (
                "PATCH",
                "/api/v1/docs/doc-a",
            ): httpx.Response(
                200,
                json={"canonical_key": "docs/doc-a", "etag": "b" * 64, "version_seq": 2},
            ),
            (
                "GET",
                "/api/v1/docs/doc-val",
            ): httpx.Response(422, json={"code": "VALIDATION_FAILED", "detail": "bad doc"}),
            (
                "POST",
                "/api/v1/docs/parent-doc/pages",
            ): httpx.Response(
                200, json={"canonical_key": "docs/parent-doc/child", "etag": etag_val}
            ),
            (
                "GET",
                "/api/v1/docs/doc-bad-patch",
            ): httpx.Response(
                200,
                json={
                    "id": "d-2",
                    "canonical_key": "docs/doc-bad-patch",
                    "body_markdown": "hi",
                    "etag": etag_val,
                },
            ),
            ("PATCH", "/api/v1/docs/doc-bad-patch"): httpx.Response(200, json=["not-a-dict"]),
        }
    )
    try:
        with pytest.raises(KbMcpError) as exc_title:
            await upsert_doc_handler({"body_markdown": 123}, client=client)
        assert exc_title.value.code == McpErrorCode.VALIDATION_FAILED

        created = await upsert_doc_handler(
            {"title": "Child", "parent": "docs/parent-doc", "body_markdown": 123},
            client=client,
        )
        assert created["status"] == "created"
        assert created["key"] == "docs/parent-doc/child"

        with pytest.raises(KbMcpError) as exc_val:
            await upsert_doc_handler(
                {"identifier": "doc-val", "if_match": etag_val, "body_markdown": "x"},
                client=client,
            )
        assert exc_val.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_etag:
            await upsert_doc_handler(
                {"identifier": "doc-a", "if_match": "c" * 64, "body_markdown": "x"},
                client=client,
            )
        assert exc_etag.value.code == McpErrorCode.CONFLICT_ETAG

        with pytest.raises(KbMcpError) as exc_mode:
            await upsert_doc_handler(
                {
                    "identifier": "doc-a",
                    "if_match": etag_val,
                    "mode": "bogus",
                    "body_markdown": "x",
                },
                client=client,
            )
        assert exc_mode.value.code == McpErrorCode.VALIDATION_FAILED

        upd_append = await upsert_doc_handler(
            {
                "identifier": "doc-a",
                "if_match": etag_val,
                "mode": "append",
                "title": "New Title",
                "body_markdown": "More",
            },
            client=client,
        )
        assert upd_append["status"] == "updated"

        upd_sec = await upsert_doc_handler(
            {
                "identifier": "doc-a",
                "if_match": etag_val,
                "mode": "section_patch",
                "section_heading": "## Intro",
                "body_markdown": "Patched",
            },
            client=client,
        )
        assert upd_sec["status"] == "updated"

        with pytest.raises(KbMcpError) as exc_patch_bad:
            await upsert_doc_handler(
                {"identifier": "doc-bad-patch", "if_match": etag_val, "body_markdown": "x"},
                client=client,
            )
        assert exc_patch_bad.value.code == McpErrorCode.UPSTREAM_ERROR
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_link_knowledge_coverage_branches() -> None:
    """Cover remaining link_knowledge validation, sticky check, and remove branches."""
    sticky_id = str(uuid.uuid4())
    sticky_404 = "00000000-0000-0000-0000-000000000404"
    sticky_422 = "00000000-0000-0000-0000-000000000422"
    client = _make_table_client(
        {
            ("GET", "/api/v1/pages/val-parent"): httpx.Response(
                422, json={"code": "VALIDATION_FAILED", "detail": "bad"}
            ),
            ("GET", "/api/v1/pages/lk-val"): httpx.Response(
                422, json={"code": "VALIDATION_FAILED", "detail": "bad page"}
            ),
            ("GET", f"/api/v1/stickies/{sticky_id}"): httpx.Response(
                200, json={"id": sticky_id, "body_markdown": "S"}
            ),
            ("GET", f"/api/v1/stickies/{sticky_422}"): httpx.Response(
                422, json={"code": "VALIDATION_FAILED", "detail": "bad sticky"}
            ),
            ("POST", f"/api/v1/objects/{sticky_id}/links"): httpx.Response(200, json={"ok": True}),
            ("POST", f"/api/v1/objects/{sticky_404}/links"): httpx.Response(200, json={"ok": True}),
            ("GET", "/api/v1/objects/non-dict-links/links"): httpx.Response(200, json=["not-dict"]),
            ("GET", "/api/v1/objects/bad-outbound/links"): httpx.Response(
                200, json={"outbound": "not-a-list"}
            ),
            ("GET", "/api/v1/objects/edge-list/links"): httpx.Response(
                200,
                json={
                    "outbound": [
                        "not-a-dict",
                        {"id": "l-1", "type": "RELATES_TO", "target": {"key": "OTHER"}},
                        {"id": "l-2", "type": "RELATES_TO", "target": {"key": "KAN-1"}},
                    ]
                },
            ),
            ("DELETE", "/api/v1/links/l-2"): httpx.Response(204),
        }
    )
    try:
        with pytest.raises(KbMcpError) as exc_lt:
            await link_knowledge_handler(
                {
                    "source": "docs/arch",
                    "target": "KAN-1",
                    "target_kind": "issue",
                    "link_type": "BOGUS",
                },
                client=client,
            )
        assert exc_lt.value.code == McpErrorCode.LINK_TYPE_NOT_ALLOWED

        with pytest.raises(KbMcpError) as exc_act:
            await link_knowledge_handler(
                {
                    "source": "docs/arch",
                    "target": "KAN-1",
                    "target_kind": "issue",
                    "action": "invalid",
                },
                client=client,
            )
        assert exc_act.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError):
            await link_knowledge_handler(
                {
                    "source": "val-parent",
                    "target": "KAN-1",
                    "target_kind": "issue",
                    "link_type": "VERIFIED_BY_DOC",
                },
                client=client,
            )

        res_verified = await link_knowledge_handler(
            {
                "source": sticky_id,
                "target": "KAN-1",
                "target_kind": "issue",
                "link_type": "VERIFIED_BY_DOC",
            },
            client=client,
        )
        assert res_verified["status"] == "linked"

        res_404_sticky = await link_knowledge_handler(
            {
                "source": sticky_404,
                "target": "KAN-1",
                "target_kind": "issue",
                "link_type": "VERIFIED_BY_DOC",
            },
            client=client,
        )
        assert res_404_sticky["status"] == "linked"

        for bad_src, ltype in ((sticky_422, "VERIFIED_BY_DOC"), ("pages/lk-val", "RELATES_TO")):
            with pytest.raises(KbMcpError) as exc_lk:
                await link_knowledge_handler(
                    {
                        "source": bad_src,
                        "target": "KAN-1",
                        "target_kind": "issue",
                        "link_type": ltype,
                    },
                    client=client,
                )
            assert exc_lk.value.code == McpErrorCode.VALIDATION_FAILED

        for src in ("non-dict-links", "bad-outbound", "edge-list"):
            rem_res = await link_knowledge_handler(
                {
                    "source": src,
                    "target": "KAN-1",
                    "target_kind": "issue",
                    "action": "remove",
                },
                client=client,
            )
            assert rem_res["status"] == "unlinked"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_promote_sticky_and_read_doc_branches() -> None:
    """Cover remaining branches in promote_sticky_to_doc and read_doc."""
    sticky_id = str(uuid.uuid4())
    doc_uuid = str(uuid.uuid4())
    client = _make_table_client(
        {
            ("GET", "/api/v1/pages/val-parent"): httpx.Response(
                422, json={"code": "VALIDATION_FAILED", "detail": "bad"}
            ),
            ("GET", "/api/v1/pages/doc-val"): httpx.Response(200, json=["not-dict"]),
            ("GET", "/api/v1/docs/doc-val"): httpx.Response(
                422, json={"code": "VALIDATION_FAILED", "detail": "bad doc"}
            ),
            ("GET", f"/api/v1/stickies/{sticky_id}"): httpx.Response(
                200, json={"id": sticky_id, "body_markdown": "S"}
            ),
            ("POST", f"/api/v1/stickies/{sticky_id}/promote-to-doc"): httpx.Response(
                200, json={"promoted_to_doc_id": doc_uuid}
            ),
            ("GET", "/api/v1/docs/arch"): httpx.Response(200, json=["not-a-dict"]),
            ("GET", "/api/v1/pages/arch"): httpx.Response(
                200, json={"canonical_key": "pages/arch", "title": "Arch"}
            ),
            ("GET", "/api/v1/docs/arch-links"): httpx.Response(
                200, json={"id": doc_uuid, "canonical_key": "docs/arch-links"}
            ),
            ("GET", f"/api/v1/objects/{doc_uuid}/links"): httpx.Response(
                200, json={"outbound": ["a"], "inbound": ["b"]}
            ),
            ("GET", "/api/v1/docs/bad-links"): httpx.Response(
                200, json={"id": "bad-links-id", "canonical_key": "docs/bad-links"}
            ),
            ("GET", "/api/v1/objects/bad-links-id/links"): httpx.Response(200, json=["not-dict"]),
            ("GET", "/api/v1/docs/val-links"): httpx.Response(
                200, json={"id": "val-links-id", "canonical_key": "docs/val-links"}
            ),
            ("GET", "/api/v1/objects/val-links-id/links"): httpx.Response(
                422, json={"code": "VALIDATION_FAILED", "detail": "bad links"}
            ),
        }
    )
    try:
        with pytest.raises(KbMcpError) as exc_no_sticky:
            await promote_sticky_to_doc_handler({}, client=client)
        assert exc_no_sticky.value.code == McpErrorCode.VALIDATION_FAILED

        for bad_parent in ("val-parent", "doc-val"):
            with pytest.raises(KbMcpError) as exc_p:
                await promote_sticky_to_doc_handler(
                    {"sticky": sticky_id, "parent": bad_parent},
                    client=client,
                )
            assert exc_p.value.code == McpErrorCode.VALIDATION_FAILED

        prom_ok = await promote_sticky_to_doc_handler(
            {"sticky": sticky_id, "parent": "missing-parent"},
            client=client,
        )
        assert prom_ok["doc"] == f"docs/{doc_uuid}"

        with pytest.raises(KbMcpError) as exc_rd_nf:
            await read_doc_handler({"identifier": str(uuid.uuid4())}, client=client)
        assert exc_rd_nf.value.code == McpErrorCode.NOT_FOUND

        rd_no_id = await read_doc_handler({"identifier": "arch", "lod": "full"}, client=client)
        assert rd_no_id["links"] == []

        rd_links = await read_doc_handler(
            {"identifier": "arch-links", "lod": "full"}, client=client
        )
        assert rd_links["links"] == ["a", "b"]

        rd_bad_links = await read_doc_handler(
            {"identifier": "bad-links", "lod": "full"}, client=client
        )
        assert rd_bad_links["links"] == []

        with pytest.raises(KbMcpError) as exc_rd_val:
            await read_doc_handler({"identifier": "val-links", "lod": "full"}, client=client)
        assert exc_rd_val.value.code == McpErrorCode.VALIDATION_FAILED
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_docs_update_extra_branches() -> None:
    """Cover remaining validation and fallback branches in mcp/surfaces/docs/update.py."""
    etag = "e" * 64
    sticky_uuid = str(uuid.uuid4())
    val_422 = httpx.Response(422, json={"code": "VALIDATION_FAILED", "detail": "bad"})
    client = _make_table_client(
        {
            ("GET", f"/api/v1/stickies/{sticky_uuid}"): httpx.Response(
                200,
                json={"id": sticky_uuid, "body_markdown": "Sticky", "body_sha256": etag},
            ),
            ("GET", "/api/v1/pages/p-val"): val_422,
            ("GET", "/api/v1/docs/d-val"): val_422,
            ("GET", "/api/v1/pages/a/b/c"): val_422,
            ("GET", "/api/v1/pages/doc-404"): val_422,
            ("GET", "/api/v1/pages/docs/doc-only"): val_422,
            ("GET", "/api/v1/docs/ok-doc"): httpx.Response(
                200,
                json={
                    "id": "doc-ok-1",
                    "canonical_key": "docs/ok-doc",
                    "body_markdown": "body",
                    "etag": etag,
                },
            ),
            ("PATCH", "/api/v1/docs/ok-doc"): httpx.Response(
                200, json={"canonical_key": "docs/ok-doc", "etag": etag, "version_seq": 2}
            ),
            ("GET", "/api/v1/objects/doc-ok-1/links"): httpx.Response(
                200,
                json={
                    "outbound": [
                        {"id": "lnk-del", "type": "RELATES_TO", "target": {"key": "KAN-9"}},
                    ]
                },
            ),
            ("DELETE", "/api/v1/links/lnk-del"): val_422,
        }
    )
    try:
        canary = "ghp_" + "A" * 36
        with pytest.raises(KbMcpError) as exc_sec_title:
            await update_handler({"id": "ok-doc", "title": canary}, client=client)
        assert exc_sec_title.value.code == McpErrorCode.SECRET_DETECTED_IN_PAYLOAD

        with pytest.raises(KbMcpError) as exc_sec_rep:
            await update_handler(
                {"id": "ok-doc", "original_text": "body", "replacement_text": canary},
                client=client,
            )
        assert exc_sec_rep.value.code == McpErrorCode.SECRET_DETECTED_IN_PAYLOAD

        for bad_parent in ("p-val", "d-val"):
            with pytest.raises(KbMcpError) as exc_par:
                await update_handler(
                    {"id": sticky_uuid, "type": "DOC", "parent": bad_parent, "content": "x"},
                    client=client,
                )
            assert exc_par.value.code == McpErrorCode.VALIDATION_FAILED

        for bad_id, extra in (
            ("a/b/c", {}),
            ("docs/doc-only", {"type": "DOC"}),
            ("doc-404", {}),
            ("d-val", {}),
        ):
            with pytest.raises(KbMcpError) as exc_ent:
                await update_handler({"id": bad_id, "content": "x", **extra}, client=client)
            assert exc_ent.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_nf:
            await update_handler({"id": "a/b/d", "content": "x"}, client=client)
        assert exc_nf.value.code == McpErrorCode.NOT_FOUND

        with pytest.raises(KbMcpError) as exc_del_val:
            await update_handler(
                {
                    "id": "ok-doc",
                    "content": "new",
                    "if_match": etag,
                    "links": [123, "-KAN-MISSING", "-KAN-9"],
                },
                client=client,
            )
        assert exc_del_val.value.code == McpErrorCode.VALIDATION_FAILED
    finally:
        await client.aclose()


def _make_admin_test_client() -> KanbanApiClient:
    """Create shared mock client for admin coverage tests."""
    return _make_table_client(
        {
            ("GET", "/api/v1/admin/agent-definitions/val-slug"): httpx.Response(
                422, json={"code": "VALIDATION_FAILED", "detail": "bad slug"}
            ),
            ("GET", "/api/v1/admin/agent-definitions/new-slug"): httpx.Response(
                404, json={"detail": "missing"}
            ),
            ("POST", "/api/v1/admin/agent-definitions"): httpx.Response(200, json=["not-dict"]),
            ("GET", "/api/v1/admin/agent-definitions"): httpx.Response(200, json={"not": "list"}),
            ("POST", "/api/v1/admin/agent-runners/enrollment-tokens"): httpx.Response(
                200, json=["not-dict"]
            ),
            ("GET", "/api/v1/admin/agent-runners"): lambda req: (
                httpx.Response(200, json={"not": "list"})
                if req.url.params.get("status") == "bad"
                else httpx.Response(
                    200,
                    json=[
                        {"id": "r1", "pool_slug": "default", "hostname": "h1", "status": "online"}
                    ],
                )
            ),
            ("POST", "/api/v1/admin/agent-runners/r-bad:revoke"): httpx.Response(
                200, json=["not-dict"]
            ),
            ("GET", "/api/v1/admin/ai/budgets"): httpx.Response(
                200,
                json=[
                    {"scope_type": "workspace", "period_kind": "monthly", "token_cap": 100},
                    {"scope_type": "project", "period_kind": "daily", "token_cap": 10},
                ],
            ),
            ("GET", "/api/v1/admin/auth-cards"): httpx.Response(200, json=["not-dict"]),
            ("POST", "/api/v1/admin/auth-cards"): httpx.Response(200, json={"slug": "oidc-1"}),
            ("PATCH", "/api/v1/admin/auth-cards/oidc-1"): httpx.Response(
                200, json={"slug": "oidc-1"}
            ),
            ("GET", "/api/v1/admin/principals"): httpx.Response(200, json={"not": "list"}),
            ("GET", "/api/v1/admin/principals/ghost"): httpx.Response(200, json=["not-dict"]),
        },
        default_status=200,
    )


@pytest.mark.asyncio
async def test_ai_and_agent_runners_coverage_branches() -> None:
    """Cover remaining branches in manage_ai_and_agent_runners."""
    client = _make_admin_test_client()
    help_yaml = await manage_ai_and_agent_runners({"action": "help"})
    assert "manage_ai_and_agent_runners" in help_yaml

    agt_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_agt_should_fail",  # noqa: S106
            session_id="s1",
            caller_scopes=frozenset({"admin:read", "admin:write", "admin:destructive"}),
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_mismatch:
            await manage_ai_and_agent_runners({"action": "list_providers"})
        assert exc_mismatch.value.code == McpErrorCode.SURFACE_KEY_MISMATCH
    finally:
        reset_current_mcp_context(agt_tok)

    ro_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_adm_ro",  # noqa: S106
            session_id="s2",
            caller_scopes=frozenset({"admin:read"}),
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_del_scope:
            await manage_ai_and_agent_runners({"action": "delete_agent_definition", "slug": "x"})
        assert exc_del_scope.value.code == McpErrorCode.INSUFFICIENT_SCOPE

        budget_multi = await manage_ai_and_agent_runners(
            {"action": "get_budget_usage", "provider_config_id": "cfg-1", "lod": "full"}
        )
        assert "monthly" in budget_multi
        assert "daily" in budget_multi

        runners_std = await manage_ai_and_agent_runners(
            {
                "action": "list_remote_runners",
                "pool_slug": "default",
                "status": "online",
                "lod": "standard",
            }
        )
        assert "pool_slug: default" in runners_std

        runners_full = await manage_ai_and_agent_runners(
            {"action": "list_remote_runners", "lod": "full"}
        )
        assert "pool_slug: default" in runners_full

        with pytest.raises(KbMcpError) as exc_runners_bad:
            await manage_ai_and_agent_runners({"action": "list_remote_runners", "status": "bad"})
        assert exc_runners_bad.value.code == McpErrorCode.UPSTREAM_ERROR

        with pytest.raises(KbMcpError) as exc_defs_bad:
            await manage_ai_and_agent_runners({"action": "list_agent_definitions"})
        assert exc_defs_bad.value.code == McpErrorCode.UPSTREAM_ERROR
    finally:
        reset_current_mcp_context(ro_tok)
        await client.aclose()


@pytest.mark.asyncio
async def test_ai_and_agent_runners_admin_write_branches() -> None:
    """Cover admin write and validation error branches in manage_ai_and_agent_runners."""
    client = _make_admin_test_client()
    adm_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_adm_rw",  # noqa: S106
            session_id="s3",
            caller_scopes=frozenset({"admin:read", "admin:write", "admin:destructive"}),
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_val_slug:
            await manage_ai_and_agent_runners(
                {
                    "action": "upsert_agent_definition",
                    "slug": "val-slug",
                    "cli_args": ["--safe", 123],
                }
            )
        assert exc_val_slug.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_post_bad:
            await manage_ai_and_agent_runners(
                {"action": "upsert_agent_definition", "slug": "new-slug"}
            )
        assert exc_post_bad.value.code == McpErrorCode.UPSTREAM_ERROR

        for missing_action in ("delete_agent_definition", "revoke_remote_runner"):
            with pytest.raises(KbMcpError) as exc_miss:
                await manage_ai_and_agent_runners({"action": missing_action})
            assert exc_miss.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_mint_bad:
            await manage_ai_and_agent_runners(
                {"action": "mint_runner_enrollment_token", "pool_slug": "default"}
            )
        assert exc_mint_bad.value.code == McpErrorCode.UPSTREAM_ERROR

        with pytest.raises(KbMcpError) as exc_rev_bad:
            await manage_ai_and_agent_runners(
                {"action": "revoke_remote_runner", "id": "r-bad", "confirm": True}
            )
        assert exc_rev_bad.value.code == McpErrorCode.UPSTREAM_ERROR
    finally:
        reset_current_mcp_context(adm_tok)
        await client.aclose()


@pytest.mark.asyncio
async def test_admin_surface_tools_coverage_branches() -> None:
    """Cover remaining branches in auth_cards, architect_project, and principals."""
    client = _make_admin_test_client()
    ro_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_adm_ro",  # noqa: S106
            session_id="s2",
            caller_scopes=frozenset({"admin:read"}),
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_card_scope:
            await manage_auth_cards({"action": "list"})
        assert exc_card_scope.value.code == McpErrorCode.UPSTREAM_ERROR

        with pytest.raises(KbMcpError) as exc_arch_scope:
            await architect_project({"action": "plan", "project": "KAN", "blueprint": {}})
        assert exc_arch_scope.value.code == McpErrorCode.INSUFFICIENT_SCOPE
    finally:
        reset_current_mcp_context(ro_tok)
        await client.aclose()


@pytest.mark.asyncio
async def test_admin_surface_write_branches() -> None:
    """Cover admin write and validation error branches on auth_cards, architect, and principals."""
    client = _make_admin_test_client()
    adm_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_adm_rw",  # noqa: S106
            session_id="s3",
            caller_scopes=frozenset({"admin:read", "admin:write", "admin:destructive"}),
        )
    )
    try:
        for bad_card_args in (
            {"unknown": 1},
            {"action": 123},
            {"action": "create", "provider_kind": "BOGUS", "display_name": "X"},
            {"action": "bogus"},
        ):
            with pytest.raises(KbMcpError) as exc_mc:
                await manage_auth_cards(bad_card_args)
            assert exc_mc.value.code == McpErrorCode.VALIDATION_FAILED

        created_card = await manage_auth_cards(
            {"action": "create", "provider_kind": "OIDC", "display_name": "Corp SSO"}
        )
        assert "oidc-1" in created_card

        upd_card = await manage_auth_cards(
            {"action": "update", "card": "oidc-1", "allowed_email_domains": ["example.com"]}
        )
        assert "oidc-1" in upd_card

        with pytest.raises(KbMcpError) as exc_arch_unk:
            await architect_project({"unknown": 1})
        assert exc_arch_unk.value.code == McpErrorCode.VALIDATION_FAILED

        assert "architect_project" in await architect_project({"action": "help"})
        orig_err = KbMcpError(McpErrorCode.UPSTREAM_ERROR, "boom")
        assert _map_api_error_to_mcp_error(orig_err) is orig_err

        for bad_pg in ({}, {"action": "unknown_act"}, {"action": "provision_user", "handle": "a"}):
            with pytest.raises(KbMcpError) as exc_pg:
                await manage_principals_and_groups_tool(bad_pg)
            assert exc_pg.value.code == McpErrorCode.VALIDATION_FAILED

        assert await manage_principals_and_groups_tool({"action": "list"}) == {"principals": []}
        get_empty = await manage_principals_and_groups_tool({"action": "get", "principal": "ghost"})
        assert get_empty == {}
    finally:
        reset_current_mcp_context(adm_tok)
        await client.aclose()


@pytest.mark.asyncio
async def test_admin_surface_scope_fallback_branches() -> None:
    """Cover None/insufficient scope fallback branches on admin surface tools."""
    client = _make_admin_test_client()
    none_scope_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_adm_none",  # noqa: S106
            session_id="s4",
            caller_scopes=None,
        )
    )
    try:
        with pytest.raises(KbMcpError):
            await manage_auth_cards({"action": "list"})
        assert "ok: true" in await architect_project({"action": "get", "project": "KAN"})
    finally:
        reset_current_mcp_context(none_scope_tok)

    no_admin_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=client,
            subject_token="kb_adm_empty",  # noqa: S106
            session_id="s5",
            caller_scopes=frozenset({"agent:read"}),
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_pg_scope:
            await manage_principals_and_groups_tool({"action": "list"})
        assert exc_pg_scope.value.code == McpErrorCode.INSUFFICIENT_SCOPE
    finally:
        reset_current_mcp_context(no_admin_tok)
        await client.aclose()


@pytest.mark.asyncio
async def test_agent_tools_coverage_branches() -> None:
    """Cover remaining branches in begin_work, update_ticket, and link_objects."""
    etag_cur = "1" * 64
    canary = "ghp_" + "B" * 36
    client = _make_table_client(
        {
            ("POST", "/api/v1/issues/KAN-1/begin-work"): httpx.Response(
                200,
                json={
                    "key": "KAN-1",
                    "execution_id": "exec-1",
                    "active_agent": "claude",
                    "from_state": {"name": "Todo"},
                    "to_state": {"name": "In Progress"},
                    "lease_id": "lease-1",
                    "fencing_token": 7,
                    "lease_expires_at": "2026-12-08T16:00:00Z",
                },
            ),
            ("POST", "/api/v1/issues/KAN-2/begin-work"): httpx.Response(
                200,
                json={
                    "key": "KAN-2",
                    "state": {"name": "In Progress"},
                    "assignees": [],
                    "cycle": {"name": "Cycle 1"},
                },
            ),
            ("GET", "/api/v1/issues/KAN-500"): httpx.Response(
                500, json={"detail": "upstream down"}
            ),
            ("GET", "/api/v1/issues/KAN-10"): httpx.Response(
                200,
                json={
                    "key": "KAN-10",
                    "summary": "S",
                    "description_markdown": "Old",
                    "description_sha256": etag_cur,
                    "module_ids": ["m1"],
                    "labels": [{"id": "l1"}],
                    "assignees": [],
                    "state": {"name": "Todo"},
                    "priority": {"slug": "medium"},
                },
            ),
            ("PATCH", "/api/v1/issues/KAN-10"): lambda req: (
                httpx.Response(
                    409, json={"type": "urn:problem-type:etag-mismatch", "detail": "etag conflict"}
                )
                if req.headers.get("x-fencing-token") == "99"
                else httpx.Response(500, json={"detail": "patch failed"})
            ),
            ("DELETE", "/api/v1/issues/KAN-10/lease"): httpx.Response(204),
            ("GET", "/api/v1/resolve"): lambda req: httpx.Response(
                200,
                json={
                    "id": f"id-{req.url.params.get('ref', '')}",
                    "kind": "issue",
                    "key": req.url.params.get("ref", ""),
                    "title": req.url.params.get("ref", ""),
                },
            ),
            ("GET", "/api/v1/objects/id-KAN-1/links"): httpx.Response(
                200,
                json={
                    "outbound": [
                        "not-dict",
                        {"id": "l-o1", "link_type": "BLOCKS", "target": "str-target"},
                        {
                            "id": "l-o2",
                            "link_type": "BLOCKS",
                            "target": {"id": "other", "key": "KAN-99"},
                        },
                    ],
                    "inbound": [
                        "not-dict",
                        {"id": "l-i1", "link_type": "RELATES_TO", "source": {"id": "x"}},
                        {"id": "l-i2", "link_type": "BLOCKS", "source": "str-src"},
                        {
                            "id": "l-i3",
                            "link_type": "BLOCKS",
                            "source": {"id": "other", "key": "KAN-99"},
                        },
                        {
                            "id": "l-i4",
                            "link_type": "BLOCKS",
                            "source": {"id": "id-KAN-2", "key": "KAN-2"},
                        },
                    ],
                },
            ),
            ("DELETE", "/api/v1/links/l-i4"): httpx.Response(204),
        },
        default_status=200,
    )
    ctx_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=client,
            subject_token="kb_agt_test",  # noqa: S106
            session_id="sess-agt",
            caller_scopes=frozenset({"agent:read", "agent:write"}),
        )
    )
    try:
        bw_help = await begin_work({"identifier": "help", "plan_markdown": "p"})
        assert bw_help["tool"] == "begin_work"

        with pytest.raises(KbMcpError) as exc_ft:
            await begin_work({"identifier": "KAN-1", "plan_markdown": "p", "fencing_token": "bad"})
        assert exc_ft.value.code == McpErrorCode.VALIDATION_FAILED

        bw_gate = await begin_work(
            {"identifier": "KAN-1", "plan_markdown": "p", "use_workpad": False}
        )
        assert bw_gate == {
            "key": "KAN-1",
            "status": "pending_gate",
            "execution_id": "exec-1",
        }

        bw_cycle = await begin_work({"identifier": "KAN-2", "plan_markdown": "p"})
        assert bw_cycle["cycle"] == "Cycle 1"

        for bad_ut in (
            {"identifier": "KAN-10", "summary": "S", "fencing_token": "bad"},
            {"identifier": "KAN-10", "summary": "S", "lease_action": "bogus"},
            {"identifier": "KAN-500", "summary": "S"},
        ):
            with pytest.raises(KbMcpError):
                await update_ticket(bad_ut)

        with pytest.raises(KbMcpError) as exc_sec_sum:
            await update_ticket({"identifier": "KAN-10", "summary": canary})
        assert exc_sec_sum.value.code == McpErrorCode.SECRET_DETECTED_IN_PAYLOAD

        with pytest.raises(KbMcpError) as exc_sec_desc:
            await update_ticket(
                {"identifier": "KAN-10", "description_markdown": canary, "if_match": etag_cur}
            )
        assert exc_sec_desc.value.code == McpErrorCode.SECRET_DETECTED_IN_PAYLOAD

        rel_res = await update_ticket(
            {
                "identifier": "KAN-10",
                "modules_add": "not-list",
                "modules_remove": "not-list",
                "labels_add": "not-list",
                "labels_remove": "not-list",
                "lease_action": "release",
                "fencing_token": 7,
            }
        )
        assert rel_res["key"] == "KAN-10"

        with pytest.raises(KbMcpError) as exc_conf:
            await update_ticket({"identifier": "KAN-10", "summary": "New", "fencing_token": 99})
        assert exc_conf.value.code == McpErrorCode.CONFLICT_ETAG

        with pytest.raises(KbMcpError) as exc_patch_500:
            await update_ticket({"identifier": "KAN-10", "summary": "New"})
        assert exc_patch_500.value.code == McpErrorCode.UPSTREAM_UNAVAILABLE

        lo_rem = await link_objects(
            {"source": "KAN-1", "target": "KAN-2", "link_type": "blocks", "action": "remove"}
        )
        assert lo_rem == {"unlinked": "KAN-1 blocks KAN-2"}
    finally:
        reset_current_mcp_context(ctx_tok)
        await client.aclose()


@pytest.mark.asyncio
async def test_schema_cli_coverage_branches(capsys: pytest.CaptureFixture[str]) -> None:
    """Cover remaining parser, predicate, array normalization, and streaming branches."""
    parser = argparse.ArgumentParser()
    _add_global_flags(parser, is_subparser=False)
    _add_global_flags(parser, is_subparser=True)

    bad_spec = ToolSpec(
        name="custom_tool",
        description="desc",
        surface=Surface.AGENT,
        input_schema={
            "type": "object",
            "properties": {
                "skip_me": "not-a-dict",
                "tags": {"type": "array"},
                "count": {"type": "integer"},
            },
        },
        handler=lambda _args: {"ok": True},
    )
    _add_tool_arguments_to_parser(parser, bad_spec)

    norm = _normalize_parsed_arguments(bad_spec, {"tags": ["a,b", '["c"]', "d"], "count": 5})
    assert norm["tags"] == ["a", "b", "c", "d"]
    assert norm["count"] == 5

    norm_str_arr = _normalize_parsed_arguments(bad_spec, {"tags": '["x", "y"]'})
    assert norm_str_arr["tags"] == ["x", "y"]

    pred_args: dict[str, Any] = {}
    _apply_predicate_filter(
        pred_args,
        (
            "assignee:@alice gate:pending unknown_field>=foo "
            "state:Todo assignee:@bob cycle:C1 module:Core label:sec "
            "blocked:true gate_status:passed priority:high bareword"
        ),
    )
    assert "Todo" in pred_args["states"]
    assert "@alice" in pred_args["assignees"]
    assert "@bob" in pred_args["assignees"]
    assert pred_args["cycle"] == "C1"
    assert pred_args["modules"] == ["Core"]
    assert pred_args["labels"] == ["sec"]
    assert pred_args["blocked"] is True
    assert pred_args["gate_status"] == "passed"
    assert pred_args["_filter_priority"] == "high"
    assert "bareword" in pred_args["query"]

    page_calls = 0

    def _sync_paged(args: dict[str, Any]) -> dict[str, Any]:
        nonlocal page_calls
        page_calls += 1
        if "cursor" not in args:
            return {"items": [{"k": 1}], "next_cursor": "c2"}
        return {"unexpected": "no_items"}

    paged_spec = ToolSpec(
        name="paged_tool",
        description="desc",
        surface=Surface.AGENT,
        input_schema={"type": "object", "properties": {}},
        handler=_sync_paged,
    )
    rec_client = _make_table_client({}, default_status=200)
    cfg = ResolvedConfig(
        url="http://localhost:8080",
        workspace="ws",
        project="KAN",
        token="kb_cli_tok",  # noqa: S106
    )
    try:
        rc = await execute_tool_action(
            Surface.AGENT,
            paged_spec,
            {},
            cfg,
            jsonl_mode=True,
            internal_client=rec_client,
        )
        assert rc == 0
        assert page_calls == 2
        assert '{"k": 1}' in capsys.readouterr().out

        rc_unk = await parse_and_execute_cli(["--bogus-flag"], client=rec_client)
        assert rc_unk == 2
        assert "VALIDATION_FAILED" in capsys.readouterr().err
    finally:
        await rec_client.aclose()
