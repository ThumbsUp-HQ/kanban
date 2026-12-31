# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression tests preventing read_doc -> search ephemeral token expansion (KAN-969)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import text

from kanban.security.ephemeral_mcp_tokens import (
    SURFACE_ALLOWED_EPHEMERAL_TOOLS,
    _compute_surface_tools,
    introspect_and_consume_ephemeral_token,
    mint_ephemeral_token,
)
from kanban.tests.security.helpers import (
    add_role_binding,
    create_agent,
    create_project,
    create_user,
    create_workspace,
    rebuild_era,
)
from kanban.tests.security.test_internal_route_isolation import seed_bound_execution
from mcp.auth import McpAuthContext
from mcp.context import reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import KanbanApiClient
from mcp.protocol import InMemorySessionStore, McpProtocolHandler
from mcp.registry import Surface, ToolRegistry, ToolSpec
from mcp.settings import McpSettings
from mcp.surfaces.docs.search import search_handler

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def test_surface_allowed_tools_keep_read_doc_without_expanding_to_search() -> None:
    """_compute_surface_tools keeps read_doc scoped and never expands it into search."""
    assert SURFACE_ALLOWED_EPHEMERAL_TOOLS["docs"] == frozenset(
        {"search_knowledge", "read_doc", "search"}
    )
    assert _compute_surface_tools("docs", ["read_doc"]) == ["read_doc"]
    assert _compute_surface_tools("docs", ["search_knowledge"]) == ["search", "search_knowledge"]
    assert _compute_surface_tools("docs", ["search"]) == ["search"]
    assert _compute_surface_tools("agent", ["search_tickets", "read_ticket"]) == [
        "read_ticket",
        "search_tickets",
    ]


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_ephemeral_read_doc_token_cannot_consume_search_or_leak_cross_surface_scopes(
    committed_db_session: AsyncSession,
) -> None:
    """Verify DB parity: read_doc-only token fails search (0 burn), allows read_doc."""
    ws_id = await create_workspace(committed_db_session, name="WS-KAN969-Eph")
    user_id = await create_user(
        committed_db_session, ws_id, handle="@kan969-user", display_name="KAN969 User"
    )
    agent_id = await create_agent(committed_db_session, ws_id, display_name="kan969-agent")
    proj_id = await create_project(
        committed_db_session, ws_id, identifier="K969", name="KAN969 Docs", created_by_id=user_id
    )
    await add_role_binding(
        committed_db_session, ws_id, user_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    exec_id = await seed_bound_execution(
        committed_db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
    )
    await rebuild_era(committed_db_session, ws_id)
    await committed_db_session.commit()

    rec_rd, tok_rd = await mint_ephemeral_token(
        committed_db_session,
        workspace_id=ws_id,
        execution_id=exec_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
        project_id=proj_id,
        allowed_tools=["read_doc"],
        ttl_seconds=60,
        max_calls=5,
    )
    _rec_sk, tok_sk = await mint_ephemeral_token(
        committed_db_session,
        workspace_id=ws_id,
        execution_id=exec_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
        project_id=proj_id,
        allowed_tools=["search_knowledge"],
        ttl_seconds=60,
        max_calls=5,
    )
    _rec_agt, tok_agt = await mint_ephemeral_token(
        committed_db_session,
        workspace_id=ws_id,
        execution_id=exec_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
        project_id=proj_id,
        allowed_tools=["search_tickets"],
        ttl_seconds=60,
        max_calls=5,
    )
    await committed_db_session.commit()

    # Non-consuming check on read_doc-only token: docs:read only, no 'search' expansion
    rd_list = await introspect_and_consume_ephemeral_token(
        committed_db_session, token=tok_rd, surface="docs", consume_call=False
    )
    assert rd_list.active is True
    assert rd_list.scopes == ["docs:read"]
    assert rd_list.allowed_tools == ["read_doc"]

    # Consuming 'search' MUST fail closed WITHOUT burning call budget in PG
    rd_search = await introspect_and_consume_ephemeral_token(
        committed_db_session,
        token=tok_rd,
        surface="docs",
        consume_call=True,
        tool_name="search",
    )
    assert rd_search.active is False
    assert rd_search.reason == "EPHEMERAL_TOOL_FORBIDDEN"

    calls_used_after_denied = (
        await committed_db_session.execute(
            text("SELECT calls_used FROM mcp_ephemeral_tokens WHERE id = :id"),
            {"id": rec_rd.id},
        )
    ).scalar_one()
    assert calls_used_after_denied == 0

    # Consuming 'read_doc' succeeds with docs:read scope and consumes exactly 1 call
    rd_ok = await introspect_and_consume_ephemeral_token(
        committed_db_session,
        token=tok_rd,
        surface="docs",
        consume_call=True,
        tool_name="read_doc",
    )
    assert rd_ok.active is True
    assert rd_ok.scopes == ["docs:read"]
    assert rd_ok.allowed_tools == ["read_doc"]
    assert rd_ok.calls_used == 1

    # search_knowledge token on docs returns ONLY ["docs:read"]
    sk_list = await introspect_and_consume_ephemeral_token(
        committed_db_session, token=tok_sk, surface="docs", consume_call=False
    )
    assert sk_list.active is True
    assert sk_list.scopes == ["docs:read"]
    assert sk_list.allowed_tools == ["search", "search_knowledge"]

    sk_call = await introspect_and_consume_ephemeral_token(
        committed_db_session, token=tok_sk, surface="docs", consume_call=True, tool_name="search"
    )
    assert sk_call.active is True
    assert sk_call.scopes == ["docs:read"]

    # agent token on agent returns ONLY ["agent:read"]
    agt_list = await introspect_and_consume_ephemeral_token(
        committed_db_session, token=tok_agt, surface="agent", consume_call=False
    )
    assert agt_list.active is True
    assert agt_list.scopes == ["agent:read"]

    agt_call = await introspect_and_consume_ephemeral_token(
        committed_db_session,
        token=tok_agt,
        surface="agent",
        consume_call=True,
        tool_name="search_tickets",
    )
    assert agt_call.active is True
    assert agt_call.scopes == ["agent:read"]


@pytest.mark.asyncio
async def test_protocol_and_search_handler_allow_id_read_and_block_query_and_list() -> None:
    """read_doc-only token reads by id via search(id=...) and blocks query/list with 0 burn."""
    introspect_calls: list[dict[str, object]] = []

    def _mock_introspect(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        introspect_calls.append(body)
        return httpx.Response(200, json={"active": True})

    reg = ToolRegistry(Surface.DOCS)
    reg.register(
        ToolSpec(
            name="search",
            description="Unified docs search",
            input_schema={"type": "object"},
            surface=Surface.DOCS,
            handler=AsyncMock(return_value={"title": "Architecture"}),
        )
    )
    reg.freeze()

    client = KanbanApiClient(
        McpSettings(mode="standalone_inprocess", auth_enabled=True),
        transport=httpx.MockTransport(_mock_introspect),
    )
    handler = McpProtocolHandler(
        Surface.DOCS,
        reg,
        InMemorySessionStore(),
        McpSettings(mode="standalone_inprocess", auth_enabled=True),
        internal_client=client,
    )

    read_doc_auth = McpAuthContext(
        token="kb_agt_eph_readdoc",  # noqa: S106
        token_sha256=b"1" * 32,
        surface=Surface.DOCS,
        scopes=frozenset({"docs:read"}),
        token_kind="ephemeral",  # noqa: S106
        allowed_tools=frozenset({"read_doc"}),
    )

    # tools/list exposes search so read_doc-only clients can invoke search(id=...)
    list_resp = await handler._dispatch_method("tools/list", 1, {}, auth_context=read_doc_auth)  # noqa: SLF001
    assert b'"search"' in bytes(list_resp.body)

    # Blocked modes return EPHEMERAL_TOOL_FORBIDDEN with ZERO introspect calls (0 burn)
    for args in (
        {"query": "secret"},
        {},
        {"project": "KAN"},
        {"id": "   "},
        {"id": "docs/arch", "query": "secret"},
    ):
        call_resp = await handler._dispatch_method(  # noqa: SLF001
            "tools/call", 2, {"name": "search", "arguments": args}, auth_context=read_doc_auth
        )
        assert b"EPHEMERAL_TOOL_FORBIDDEN" in bytes(call_resp.body)
    assert introspect_calls == []

    # Positive single-doc read routes end-to-end with introspect_tool='read_doc'
    ok_resp = await handler._dispatch_method(  # noqa: SLF001
        "tools/call",
        3,
        {"name": "search", "arguments": {"id": "docs/arch"}},
        auth_context=read_doc_auth,
    )
    assert b"Architecture" in bytes(ok_resp.body)
    assert len(introspect_calls) == 1
    assert introspect_calls[0]["tool_name"] == "read_doc"
    assert introspect_calls[0]["consume_call"] is True

    # Direct search_handler defense-in-depth guard lives in the next test


@pytest.mark.asyncio
async def test_search_handler_read_doc_defense_in_depth() -> None:
    """Direct search_handler allows help/id-read and blocks query/list for read_doc-only ctx."""
    read_doc_auth = McpAuthContext(
        token="kb_agt_eph_readdoc",  # noqa: S106
        token_sha256=b"1" * 32,
        surface=Surface.DOCS,
        scopes=frozenset({"docs:read"}),
        token_kind="ephemeral",  # noqa: S106
        allowed_tools=frozenset({"read_doc"}),
    )
    mock_client = KanbanApiClient(
        McpSettings(mode="standalone_inprocess", auth_enabled=False),
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"id": "d1", "title": "Doc 1"})
        ),
    )
    ctx_read_doc = SimpleNamespace(
        token_kind="ephemeral",  # noqa: S106
        allowed_tools=frozenset({"read_doc"}),
        auth_context=read_doc_auth,
        subject_token=None,
        session_id=None,
        connection_scope=None,
    )
    tok = set_current_mcp_context(ctx_read_doc)  # type: ignore[arg-type]
    try:
        help_res = await search_handler({"id": "help"}, client=mock_client)
        assert help_res["tool"] == "search"

        read_res = await search_handler({"id": "docs/arch"}, client=mock_client)
        assert read_res["title"] == "Doc 1"

        for blocked_args in (
            {"query": "secret"},
            {},
            {"project": "KAN"},
            {"id": "docs/a", "query": "x"},
        ):
            with pytest.raises(KbMcpError) as exc_info:
                await search_handler(blocked_args, client=mock_client)
            assert exc_info.value.code == McpErrorCode.EPHEMERAL_TOOL_FORBIDDEN
    finally:
        reset_current_mcp_context(tok)

    # Ephemeral context with allowed_tools=None is unrestricted by this guard
    ctx_none = SimpleNamespace(
        token_kind="ephemeral",  # noqa: S106
        allowed_tools=None,
        auth_context=None,
        subject_token=None,
        session_id=None,
        connection_scope=None,
    )
    tok2 = set_current_mcp_context(ctx_none)  # type: ignore[arg-type]
    try:
        help_res2 = await search_handler({"id": "help"}, client=mock_client)
        assert help_res2["tool"] == "search"
    finally:
        reset_current_mcp_context(tok2)

    # Non-ephemeral context is unaffected
    ctx_key = SimpleNamespace(
        token_kind="api_key",  # noqa: S106
        allowed_tools=frozenset({"read_doc"}),
        subject_token=None,
        session_id=None,
        connection_scope=None,
    )
    tok3 = set_current_mcp_context(ctx_key)  # type: ignore[arg-type]
    try:
        help_res3 = await search_handler({"id": "help"}, client=mock_client)
        assert help_res3["tool"] == "search"
    finally:
        reset_current_mcp_context(tok3)

    # Ephemeral context with search_knowledge is permitted to run query mode
    ctx_sk = SimpleNamespace(
        token_kind="ephemeral",  # noqa: S106
        allowed_tools=frozenset({"search_knowledge"}),
        auth_context=None,
        subject_token=None,
        session_id=None,
        connection_scope=None,
    )
    tok4 = set_current_mcp_context(ctx_sk)  # type: ignore[arg-type]
    try:
        q_res = await search_handler({"query": "architecture"}, client=mock_client)
        assert q_res["mode"] == "lexical"
    finally:
        reset_current_mcp_context(tok4)
