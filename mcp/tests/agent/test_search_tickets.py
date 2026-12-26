# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Feature unit tests for /mcp/agent tool: search_tickets (KB-P4-04)."""

from __future__ import annotations

import base64
import json
import uuid
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock

import pytest
import yaml
from sqlalchemy import text

from kanban.api.problems import ProblemException
from kanban.services.search import _decode_board_scan_cursor, _encode_board_scan_cursor
from kanban.tests.security.helpers import add_role_binding, create_project, rebuild_era
from mcp.context import McpRequestContext, reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.registry import Surface
from mcp.resolver import EntityResolver
from mcp.surfaces.agent.search_tickets import (
    _NEXT_READ_TICKET_HINT,
    _compose_search_filters,
    _execute_search_request,
    _resolve_assignees,
    _resolve_project_key,
    _validate_keys,
    _validate_search_arguments,
    search_tickets,
)
from mcp.tests.agent.conftest import _seed_issue

if TYPE_CHECKING:
    from mcp.tests.agent.conftest import AgentTestEnv

pytestmark = pytest.mark.committed_db


async def _call_search_tickets(
    env: AgentTestEnv,
    arguments: dict[str, Any],
    *,
    subject_token: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Invoke search_tickets via JSON-RPC 2.0 tools/call."""
    active_session_id = session_id
    if active_session_id is None:
        init_resp = await env.mcp_client.post(
            "/mcp/agent",
            json={
                "jsonrpc": "2.0",
                "id": 999,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test-agent", "version": "1.0"},
                },
            },
            headers={"X-KB-Subject-Token": subject_token} if subject_token else {},
        )
        assert init_resp.status_code == 200
        active_session_id = init_resp.headers["mcp-session-id"]

    headers: dict[str, str] = {"mcp-session-id": active_session_id}
    if subject_token is not None:
        headers["X-KB-Subject-Token"] = subject_token

    req_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "search_tickets",
            "arguments": arguments,
        },
    }
    resp = await env.mcp_client.post("/mcp/agent", json=req_payload, headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["jsonrpc"] == "2.0"
    assert data["id"] == 1
    return cast("dict[str, Any]", data["result"])


@pytest.mark.asyncio
async def test_case_1_positive_search_tickets(agent_test_env: AgentTestEnv) -> None:
    """Case 1: search_tickets returns fixture-expected keys in rank order at summary LOD."""
    env = agent_test_env

    # 1. Initialize MCP session
    init_resp = await env.mcp_client.post(
        "/mcp/agent",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test-agent", "version": "1.0"},
            },
        },
    )
    assert init_resp.status_code == 200
    session_id = init_resp.headers["mcp-session-id"]

    # 2. Call search_tickets with filters
    res = await _call_search_tickets(
        env,
        {
            "query": "OIDC",
            "project": "KAN",
            "states": ["In Progress"],
            "assignees": ["me"],
            "lod": "summary",
        },
        subject_token=env.token_adam,
        session_id=session_id,
    )
    assert res["isError"] is False
    content_text = res["content"][0]["text"]
    parsed = yaml.safe_load(content_text)

    assert parsed["mode"] == "lexical"
    assert parsed["total"] == 1
    assert len(parsed["items"]) == 1
    item = parsed["items"][0]
    assert item["key"] == "KAN-142"
    assert item["issue_key"] == "KAN-142"
    assert item["sequence_number"] == 142
    assert isinstance(item["sequence_number"], int)
    assert item["summary"] == "Harden Multi-Card OIDC & LDAPS Auth Studio"
    assert item["state"] == "In Progress"
    assert item["priority"] == "urgent"
    assert item["assignees"] == ["@adam"]
    # summary LOD must NOT contain description_markdown
    assert "description_markdown" not in item


@pytest.mark.asyncio
async def test_case_2_rls_security_search_tickets(agent_test_env: AgentTestEnv) -> None:
    """Case 2: RLS security: search_tickets excludes restricted SEC issues."""
    env = agent_test_env

    # Search for 'secret' under Adam (who has NO access to SEC)
    res_adam = await _call_search_tickets(
        env,
        {"query": "secret"},
        subject_token=env.token_adam,
    )
    assert res_adam["isError"] is False
    parsed_adam = yaml.safe_load(res_adam["content"][0]["text"])
    assert parsed_adam["total"] == 0
    assert len(parsed_adam.get("items", [])) == 0

    # Search under Admin (who HAS access to SEC) -> should find SEC-1
    res_admin = await _call_search_tickets(
        env,
        {"query": "secret"},
        subject_token=env.token_admin,
    )
    assert res_admin["isError"] is False
    parsed_admin = yaml.safe_load(res_admin["content"][0]["text"])
    assert parsed_admin["total"] == 1
    assert parsed_admin["items"][0]["key"] == "SEC-1"

    # Agent key whose principal has no AgentGrant on KAN sees total: 0
    res_no_grant = await _call_search_tickets(
        env,
        {"query": "OIDC", "project": "KAN"},
        subject_token=env.token_no_grant,
    )
    assert res_no_grant["isError"] is False
    parsed_no_grant = yaml.safe_load(res_no_grant["content"][0]["text"])
    assert parsed_no_grant["total"] == 0
    assert len(parsed_no_grant.get("items", [])) == 0


@pytest.mark.asyncio
async def test_case_3_boundary_validation_and_pagination(agent_test_env: AgentTestEnv) -> None:
    """Case 3: Boundary validation and cursor pagination over 30 items."""
    env = agent_test_env

    # 1. limit=51 -> VALIDATION_FAILED
    res_lim51 = await _call_search_tickets(env, {"limit": 51})
    assert res_lim51["isError"] is True
    err1 = yaml.safe_load(res_lim51["content"][0]["text"])
    assert err1["error"]["code"] == "VALIDATION_FAILED"
    assert "limit must be an integer between 1 and 50" in err1["error"]["message"]

    # 2. query of 501 chars -> VALIDATION_FAILED
    res_long_q = await _call_search_tickets(env, {"query": "a" * 501})
    assert res_long_q["isError"] is True
    err2 = yaml.safe_load(res_long_q["content"][0]["text"])
    assert err2["error"]["code"] == "VALIDATION_FAILED"

    # 3. unknown key foo -> VALIDATION_FAILED
    res_unknown = await _call_search_tickets(env, {"foo": "bar"})
    assert res_unknown["isError"] is True
    err3 = yaml.safe_load(res_unknown["content"][0]["text"])
    assert err3["error"]["code"] == "VALIDATION_FAILED"
    assert "Unknown parameter 'foo'" in err3["error"]["message"]

    # 4. limit=50 with 30 matches returns 30 and NO next_cursor
    res_lim50 = await _call_search_tickets(
        env,
        {"limit": 50},
        subject_token=env.token_adam,
    )
    assert res_lim50["isError"] is False
    parsed_50 = yaml.safe_load(res_lim50["content"][0]["text"])
    assert parsed_50["total"] == 30
    assert len(parsed_50["items"]) == 30
    assert "next_cursor" not in parsed_50

    # 5. Cursor pagination over 30 items at limit=20 returns 20 then 10
    res_p1 = await _call_search_tickets(
        env,
        {"limit": 20},
        subject_token=env.token_adam,
    )
    assert res_p1["isError"] is False
    parsed_p1 = yaml.safe_load(res_p1["content"][0]["text"])
    assert len(parsed_p1["items"]) == 20
    assert "next_cursor" in parsed_p1
    cursor1 = parsed_p1["next_cursor"]
    assert cursor1

    res_p2 = await _call_search_tickets(
        env,
        {"limit": 20, "cursor": cursor1},
        subject_token=env.token_adam,
    )
    assert res_p2["isError"] is False
    parsed_p2 = yaml.safe_load(res_p2["content"][0]["text"])
    assert len(parsed_p2["items"]) == 10
    assert "next_cursor" not in parsed_p2


@pytest.mark.asyncio
async def test_case_4_lod_hybrid_mode_and_gate_status(agent_test_env: AgentTestEnv) -> None:
    """Case 4: LOD verification, mode='hybrid', and gate_status filtering."""
    env = agent_test_env

    # 1. summary output contains no description_markdown
    res_sum = await _call_search_tickets(
        env,
        {"query": "OIDC", "lod": "summary"},
        subject_token=env.token_adam,
    )
    parsed_sum = yaml.safe_load(res_sum["content"][0]["text"])
    for it in parsed_sum["items"]:
        assert "description_markdown" not in it
        assert it["issue_key"] == it["key"]
        assert isinstance(it["sequence_number"], int)

    # 2. standard LOD contains description_markdown
    res_std = await _call_search_tickets(
        env,
        {"query": "OIDC", "lod": "standard"},
        subject_token=env.token_adam,
    )
    parsed_std = yaml.safe_load(res_std["content"][0]["text"])
    assert len(parsed_std["items"]) == 2
    kan_142_item = next(it for it in parsed_std["items"] if it["key"] == "KAN-142")
    assert kan_142_item["issue_key"] == "KAN-142"
    assert kan_142_item["sequence_number"] == 142
    assert isinstance(kan_142_item["sequence_number"], int)
    assert "description_markdown" in kan_142_item
    assert "# OIDC Architecture" in kan_142_item["description_markdown"]

    # 3. mode="hybrid" returns mode: lexical
    res_hyb = await _call_search_tickets(
        env,
        {"query": "OIDC", "mode": "hybrid"},
        subject_token=env.token_adam,
    )
    parsed_hyb = yaml.safe_load(res_hyb["content"][0]["text"])
    assert parsed_hyb["mode"] == "lexical"

    # 4. gate_status="pending" returns only issues with non-null pending_transition_exec_id
    res_gate = await _call_search_tickets(
        env,
        {"gate_status": "pending"},
        subject_token=env.token_adam,
    )
    parsed_gate = yaml.safe_load(res_gate["content"][0]["text"])
    assert parsed_gate["total"] == 1
    assert len(parsed_gate["items"]) == 1
    assert parsed_gate["items"][0]["key"] == "KAN-3"

    # 5. gate_status="approved" or "rejected" returns empty with note
    res_approved = await _call_search_tickets(
        env,
        {"gate_status": "approved"},
        subject_token=env.token_adam,
    )
    parsed_app = yaml.safe_load(res_approved["content"][0]["text"])
    assert parsed_app["total"] == 0
    assert parsed_app.get("items", []) == []
    assert parsed_app["note"] == "gate history available in Phase 5"


@pytest.mark.asyncio
async def test_search_tickets_additional_validations() -> None:
    """Verify detailed validation paths in search_tickets."""
    # Context None
    with pytest.raises(KbMcpError) as exc_ctx:
        await search_tickets({"query": "test"})
    assert exc_ctx.value.code == McpErrorCode.INTERNAL

    # Non-string query
    with pytest.raises(KbMcpError) as exc_q:
        _validate_search_arguments({"query": 123})
    assert exc_q.value.code == McpErrorCode.VALIDATION_FAILED

    # Non-string cursor
    with pytest.raises(KbMcpError) as exc_cur:
        _validate_search_arguments({"cursor": 123})
    assert exc_cur.value.code == McpErrorCode.VALIDATION_FAILED

    # Overly long cursor
    with pytest.raises(KbMcpError) as exc_long_cur:
        _validate_search_arguments({"cursor": "c" * 201})
    assert exc_long_cur.value.code == McpErrorCode.VALIDATION_FAILED

    # Invalid lod (full is rejected for search_tickets)
    with pytest.raises(KbMcpError) as exc_lod:
        _validate_search_arguments({"lod": "full"})
    assert exc_lod.value.code == McpErrorCode.VALIDATION_FAILED

    # Invalid mode
    with pytest.raises(KbMcpError) as exc_mode:
        _validate_search_arguments({"mode": "semantic"})
    assert exc_mode.value.code == McpErrorCode.VALIDATION_FAILED

    # Invalid gate_status
    with pytest.raises(KbMcpError) as exc_gate:
        _validate_search_arguments({"gate_status": "other"})
    assert exc_gate.value.code == McpErrorCode.VALIDATION_FAILED

    # Non-list states
    with pytest.raises(KbMcpError) as exc_states_list:
        _validate_search_arguments({"states": "Todo"})
    assert exc_states_list.value.code == McpErrorCode.VALIDATION_FAILED

    # Too many items in array
    with pytest.raises(KbMcpError) as exc_too_many:
        _validate_search_arguments({"states": [f"s{i}" for i in range(21)]})
    assert exc_too_many.value.code == McpErrorCode.VALIDATION_FAILED

    # Non-string item in array
    with pytest.raises(KbMcpError) as exc_non_str_item:
        _validate_search_arguments({"states": [123]})
    assert exc_non_str_item.value.code == McpErrorCode.VALIDATION_FAILED

    # Non-bool blocked
    with pytest.raises(KbMcpError) as exc_blocked:
        _validate_search_arguments({"blocked": "yes"})
    assert exc_blocked.value.code == McpErrorCode.VALIDATION_FAILED

    # Bool limit
    with pytest.raises(KbMcpError) as exc_bool_lim:
        _validate_search_arguments({"limit": True})
    assert exc_bool_lim.value.code == McpErrorCode.VALIDATION_FAILED


@pytest.mark.asyncio
async def test_tools_list_agent_surface(agent_test_env: AgentTestEnv) -> None:
    """Verify tools/list on /mcp/agent returns exactly search_tickets and read_ticket."""
    env = agent_test_env
    init_resp = await env.mcp_client.post(
        "/mcp/agent",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test-agent", "version": "1.0"},
            },
        },
    )
    assert init_resp.status_code == 200
    session_id = init_resp.headers["mcp-session-id"]

    list_resp = await env.mcp_client.post(
        "/mcp/agent",
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {},
        },
        headers={"mcp-session-id": session_id},
    )
    assert list_resp.status_code == 200
    res_data = list_resp.json()
    assert res_data["jsonrpc"] == "2.0"
    tool_names = [t["name"] for t in res_data["result"]["tools"]]
    assert tool_names == [
        "search_tickets",
        "read_ticket",
        "create_ticket",
        "update_ticket",
        "begin_work",
        "transition_ticket",
        "complete_work",
        "add_comment",
        "link_objects",
        "update_workpad",
    ]


@pytest.mark.asyncio
async def test_search_tickets_helper_and_request_coverage() -> None:
    """Test helper functions in search_tickets for full unit coverage."""
    # 1. _validate_keys
    with pytest.raises(KbMcpError) as exc_keys:
        _validate_keys({"bogus_key": 1})
    assert exc_keys.value.code == McpErrorCode.VALIDATION_FAILED

    # 2. _execute_search_request edge cases
    no_client_ctx = McpRequestContext(surface=Surface.AGENT, client=None)
    with pytest.raises(KbMcpError) as exc_no_client:
        await _execute_search_request(no_client_ctx, {}, "summary")
    assert exc_no_client.value.code == McpErrorCode.INTERNAL

    mock_client = AsyncMock()
    client_ctx = McpRequestContext(surface=Surface.AGENT, client=mock_client)
    mock_client.request.return_value = "invalid-payload"
    with pytest.raises(KbMcpError) as exc_bad_res:
        await _execute_search_request(client_ctx, {}, "summary")
    assert exc_bad_res.value.code == McpErrorCode.UPSTREAM_ERROR

    # 3. match_reason in projected items and cursor
    mock_client.request.return_value = {
        "items": [
            {"key": "KAN-1", "sequence_number": 1, "match_reason": "exact_title"},
        ],
        "total": 1,
        "next_cursor": "cur-123",
    }
    exec_res = await _execute_search_request(client_ctx, {"mode": "hybrid"}, "summary")
    assert exec_res["mode"] == "hybrid"
    assert exec_res["total"] == 1
    assert exec_res["next_cursor"] == "cur-123"
    assert exec_res["items"][0]["key"] == "KAN-1"
    assert exec_res["items"][0]["issue_key"] == "KAN-1"
    assert exec_res["items"][0]["sequence_number"] == 1
    assert exec_res["items"][0]["match_reason"] == "exact_title"

    # 4. _resolve_project_key with project_ref=None and NOT_FOUND
    mock_resolver = AsyncMock()
    found, key = await _resolve_project_key(mock_resolver, None)
    assert found is True
    assert key is None

    mock_resolver.resolve.side_effect = KbMcpError(McpErrorCode.NOT_FOUND, "missing")
    found, key = await _resolve_project_key(mock_resolver, "UNKNOWN")
    assert found is False
    assert key is None

    mock_resolver.resolve.side_effect = KbMcpError(McpErrorCode.INTERNAL, "db error")
    with pytest.raises(KbMcpError):
        await _resolve_project_key(mock_resolver, "FAIL")

    # 5. _resolve_assignees with "me" and username
    mock_user = AsyncMock()
    mock_user.id = "user-uuid-1"
    mock_resolver.resolve.side_effect = None
    mock_resolver.resolve.return_value = mock_user
    assignee_ids = await _resolve_assignees(mock_resolver, ["me", "alice"])
    assert assignee_ids == ["me", "user-uuid-1"]


@pytest.mark.asyncio
async def test_search_tickets_filters_and_missing_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test search filter resolution and missing project handling."""
    mock_resolver = AsyncMock()
    mock_ent = AsyncMock()
    mock_ent.id = "ent-uuid-1"
    mock_resolver.resolve.return_value = mock_ent
    filters = await _compose_search_filters(
        mock_resolver,
        {
            "states": ["todo"],
            "assignees": ["me"],
            "cycle": "cycle-1",
            "modules": ["mod-1"],
            "labels": ["bug"],
            "blocked": True,
            "gate_status": "pending",
        },
        "KAN",
    )
    assert filters["state_ids"] == ["ent-uuid-1"]
    assert filters["assignee_ids"] == ["me"]
    assert filters["cycle_ids"] == ["ent-uuid-1"]
    assert filters["module_ids"] == ["ent-uuid-1"]
    assert filters["label_ids"] == ["ent-uuid-1"]
    assert filters["blocked"] is True
    assert filters["gate_status"] == "pending"

    mock_client = AsyncMock()
    client_ctx = McpRequestContext(surface=Surface.AGENT, client=mock_client)
    token = set_current_mcp_context(client_ctx)
    try:

        async def mock_resolve(
            _self: EntityResolver,
            _entity_type: str,
            _reference: str,
            *,
            _project: str | None = None,
        ) -> None:
            raise KbMcpError(McpErrorCode.NOT_FOUND, "not found")

        monkeypatch.setattr(EntityResolver, "resolve", mock_resolve)
        res_empty = await search_tickets({"project": "MISSING_PROJ"})
        assert res_empty["items"] == []
        assert res_empty["total"] == 0
    finally:
        reset_current_mcp_context(token)


async def _seed_custom_states_project(env: AgentTestEnv) -> None:
    """Seed CUSTOM project with non-default workflow states across all 5 canonical groups."""
    session = env.seed_session
    ws_id = env.workspace_id
    proj_id = await create_project(
        session,
        ws_id,
        identifier="CUSTOM",
        name="Custom States Board",
        created_by_id=env.admin_user.id,
    )
    await add_role_binding(
        session,
        ws_id,
        env.adam_user.id,
        role="MEMBER",
        scope_type="project",
        project_id=proj_id,
    )
    # Insert custom states first (keeping In Progress), then delete replaced defaults
    # so the LAST_TERMINAL_STATE_REQUIRED DB trigger stays satisfied.
    custom_state_defs = [
        ("Active Review", "started", "#10B981", 3, False),
        ("Crazy_Ideas", "started", "#8B5CF6", 0, False),
        ("Queued", "unstarted", "#3B82F6", 1, False),
        ("Icebox", "backlog", "#A3A3A3", 0, False),
        ("Shipped", "completed", "#16A34A", 4, False),
        ("Dropped", "cancelled", "#DC2626", 5, False),
    ]
    state_ids: dict[str, uuid.UUID] = {}
    for name, group, color, sort_order, is_def in custom_state_defs:
        st_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO workflow_states "
                "(id, workspace_id, project_id, name, state_group, color_hex, "
                "sort_order, is_default) "
                "VALUES (:id, :ws, :p, :name, :grp, :col, :ord, :is_def)"
            ),
            {
                "id": st_id,
                "ws": ws_id,
                "p": proj_id,
                "name": name,
                "grp": group,
                "col": color,
                "ord": sort_order,
                "is_def": is_def,
            },
        )
        state_ids[name] = st_id

    await session.execute(
        text(
            "DELETE FROM workflow_states "
            "WHERE project_id = :p AND name IN ('Backlog', 'Todo', 'Done', 'Cancelled')"
        ),
        {"p": proj_id},
    )
    in_prog_id = (
        await session.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :p AND name = 'In Progress'"),
            {"p": proj_id},
        )
    ).scalar_one()
    state_ids["In Progress"] = in_prog_id

    pri_ids: dict[str, uuid.UUID] = {
        row[0]: row[1]
        for row in (
            await session.execute(
                text("SELECT slug, id FROM project_priorities WHERE project_id = :p"),
                {"p": proj_id},
            )
        ).all()
    }
    seed_rows = [
        (1, "Shipped release milestone", "Shipped", "urgent", "0|a00001:"),
        (2, "Dropped duplicate experiment", "Dropped", "high", "0|a00002:"),
        (3, "Icebox long-term refactor", "Icebox", "high", "0|a00003:"),
        (4, "Queued medium task B", "Queued", "medium", "0|a00005:"),
        (5, "Queued medium task A", "Queued", "medium", "0|a00004:"),
        (6, "Queued high priority task", "Queued", "high", "0|a00006:"),
        (7, "Crazy idea parking ticket", "Crazy_Ideas", "urgent", "0|a00007:"),
        (8, "In Progress low priority", "In Progress", "low", "0|a00008:"),
        (9, "In Progress urgent fix", "In Progress", "urgent", "0|a00009:"),
        (10, "Active Review ready to merge", "Active Review", "medium", "0|a00010:"),
    ]
    for seq, title, st_name, pri_slug, rank in seed_rows:
        await _seed_issue(
            session,
            ws_id,
            proj_id,
            "CUSTOM",
            seq=seq,
            summary=title,
            description=f"Full body for {title}.",
            user_id=env.admin_user.id,
            state_id=state_ids[st_name],
            priority_id=pri_ids[pri_slug],
            board_rank=rank,
        )
    await rebuild_era(session, ws_id)
    await session.commit()


@pytest.mark.asyncio
async def test_kan608_custom_states_board_scan_ordering_and_next_hint(
    agent_test_env: AgentTestEnv,
) -> None:
    """KAN-608: Zero-instruction open board scan with custom state names, stage, and next hint."""
    env = agent_test_env
    await _seed_custom_states_project(env)

    # 1. Generic board scan: search_tickets(project="CUSTOM")
    res_scan = await _call_search_tickets(
        env,
        {"project": "CUSTOM"},
        subject_token=env.token_adam,
    )
    assert res_scan["isError"] is False
    raw_yaml = res_scan["content"][0]["text"]
    parsed = yaml.safe_load(raw_yaml)

    # Excludes Shipped (completed) and Dropped (cancelled)
    assert parsed["total"] == 8
    keys = [it["key"] for it in parsed["items"]]
    assert keys == [
        "CUSTOM-10",  # Active Review (started, sort_order=3)
        "CUSTOM-9",  # In Progress (started, sort_order=2, urgent)
        "CUSTOM-8",  # In Progress (started, sort_order=2, low)
        "CUSTOM-7",  # Crazy_Ideas (started, sort_order=0 - pushed after active started)
        "CUSTOM-6",  # Queued (unstarted, high)
        "CUSTOM-5",  # Queued (unstarted, medium, board_rank 0|a00004:)
        "CUSTOM-4",  # Queued (unstarted, medium, board_rank 0|a00005:)
        "CUSTOM-3",  # Icebox (backlog)
    ]
    stages = [it["stage"] for it in parsed["items"]]
    assert stages == [
        "started",
        "started",
        "started",
        "started",
        "unstarted",
        "unstarted",
        "unstarted",
        "backlog",
    ]
    for it in parsed["items"]:
        assert "description_markdown" not in it

    # Trailing 'next' affordance at the bottom of YAML output
    assert parsed["next"] == _NEXT_READ_TICKET_HINT
    assert raw_yaml.strip().splitlines()[-1].startswith("next:")

    # 2. Explicit lod="low" alias matches default compact output
    res_low = await _call_search_tickets(
        env,
        {"project": "CUSTOM", "lod": "low"},
        subject_token=env.token_adam,
    )
    assert res_low["isError"] is False
    parsed_low = yaml.safe_load(res_low["content"][0]["text"])
    assert [it["key"] for it in parsed_low["items"]] == keys
    assert parsed_low["next"] == _NEXT_READ_TICKET_HINT

    # 3. Board-scan cursor pagination preserves exact deterministic triage order
    res_p1 = await _call_search_tickets(
        env,
        {"project": "CUSTOM", "limit": 3},
        subject_token=env.token_adam,
    )
    p1 = yaml.safe_load(res_p1["content"][0]["text"])
    assert [it["key"] for it in p1["items"]] == keys[:3]
    assert p1.get("next_cursor")

    res_p2 = await _call_search_tickets(
        env,
        {"project": "CUSTOM", "limit": 5, "cursor": p1["next_cursor"]},
        subject_token=env.token_adam,
    )
    p2 = yaml.safe_load(res_p2["content"][0]["text"])
    assert [it["key"] for it in p2["items"]] == keys[3:]
    assert "next_cursor" not in p2


@pytest.mark.asyncio
async def test_kan608_state_groups_filters_and_read_ticket_low(
    agent_test_env: AgentTestEnv,
) -> None:
    """KAN-608: Verify state_groups, include_closed, backward-compat, and read_ticket lod='low'."""
    env = agent_test_env
    await _seed_custom_states_project(env)
    keys = [
        "CUSTOM-10",
        "CUSTOM-9",
        "CUSTOM-8",
        "CUSTOM-7",
        "CUSTOM-6",
        "CUSTOM-5",
        "CUSTOM-4",
        "CUSTOM-3",
    ]

    # 1. include_closed=True includes completed & cancelled at the end
    res_all = await _call_search_tickets(
        env,
        {"project": "CUSTOM", "include_closed": True},
        subject_token=env.token_adam,
    )
    parsed_all = yaml.safe_load(res_all["content"][0]["text"])
    assert parsed_all["total"] == 10
    assert [it["key"] for it in parsed_all["items"]][-2:] == ["CUSTOM-1", "CUSTOM-2"]

    # 2. state_groups=["completed"] returns only Shipped
    res_comp = await _call_search_tickets(
        env,
        {"project": "CUSTOM", "state_groups": ["completed"]},
        subject_token=env.token_adam,
    )
    parsed_comp = yaml.safe_load(res_comp["content"][0]["text"])
    assert [it["key"] for it in parsed_comp["items"]] == ["CUSTOM-1"]
    assert parsed_comp["items"][0]["stage"] == "completed"

    # 3. state_groups="open" returns open actionable stages only
    res_open = await _call_search_tickets(
        env,
        {"project": "CUSTOM", "state_groups": "open"},
        subject_token=env.token_adam,
    )
    parsed_open = yaml.safe_load(res_open["content"][0]["text"])
    assert [it["key"] for it in parsed_open["items"]] == keys

    # 4. Backward compatibility: keyword search finds Shipped even without include_closed
    res_kw = await _call_search_tickets(
        env,
        {"project": "CUSTOM", "query": "milestone"},
        subject_token=env.token_adam,
    )
    parsed_kw = yaml.safe_load(res_kw["content"][0]["text"])
    assert [it["key"] for it in parsed_kw["items"]] == ["CUSTOM-1"]

    # 5. Backward compatibility: explicit states=["Shipped"] finds Shipped even with empty query
    res_explicit = await _call_search_tickets(
        env,
        {"project": "CUSTOM", "states": ["Shipped"]},
        subject_token=env.token_adam,
    )
    parsed_explicit = yaml.safe_load(res_explicit["content"][0]["text"])
    assert [it["key"] for it in parsed_explicit["items"]] == ["CUSTOM-1"]

    # 6. read_ticket accepts lod="low" as first-class alias for summary
    init_resp = await env.mcp_client.post(
        "/mcp/agent",
        json={
            "jsonrpc": "2.0",
            "id": 99,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test-agent", "version": "1.0"},
            },
        },
        headers={"X-KB-Subject-Token": env.token_adam},
    )
    sid = init_resp.headers["mcp-session-id"]
    rt_resp = await env.mcp_client.post(
        "/mcp/agent",
        json={
            "jsonrpc": "2.0",
            "id": 100,
            "method": "tools/call",
            "params": {
                "name": "read_ticket",
                "arguments": {"identifier": "CUSTOM-10", "lod": "low"},
            },
        },
        headers={"mcp-session-id": sid, "X-KB-Subject-Token": env.token_adam},
    )
    assert rt_resp.status_code == 200
    rt_result = rt_resp.json()["result"]
    assert rt_result["isError"] is False
    rt_parsed = yaml.safe_load(rt_result["content"][0]["text"])
    assert rt_parsed["key"] == "CUSTOM-10"
    assert rt_parsed["state"] == "Active Review"
    assert rt_parsed["stage"] == "started"
    assert "description_markdown" not in rt_parsed


@pytest.mark.asyncio
async def test_kan608_search_tickets_validation_and_standard_preview_cap() -> None:
    """KAN-608: Validate state_groups, include_closed, and multi-item standard preview cap."""
    # Invalid include_closed
    with pytest.raises(KbMcpError) as exc_ic:
        _validate_search_arguments({"include_closed": "yes"})
    assert exc_ic.value.code == McpErrorCode.VALIDATION_FAILED

    # Invalid state_groups string (not 'open')
    with pytest.raises(KbMcpError) as exc_sg_str:
        _validate_search_arguments({"state_groups": "closed"})
    assert exc_sg_str.value.code == McpErrorCode.VALIDATION_FAILED

    # Invalid state_groups type
    with pytest.raises(KbMcpError) as exc_sg_type:
        _validate_search_arguments({"state_groups": 123})
    assert exc_sg_type.value.code == McpErrorCode.VALIDATION_FAILED

    # Too many state_groups
    with pytest.raises(KbMcpError) as exc_sg_many:
        _validate_search_arguments({"state_groups": ["started"] * 6})
    assert exc_sg_many.value.code == McpErrorCode.VALIDATION_FAILED

    # Invalid state_groups item
    with pytest.raises(KbMcpError) as exc_sg_item:
        _validate_search_arguments({"state_groups": ["invalid_stage"]})
    assert exc_sg_item.value.code == McpErrorCode.VALIDATION_FAILED

    # Valid state_groups and include_closed pass validation
    _validate_search_arguments({"state_groups": "open", "include_closed": False, "lod": "low"})
    _validate_search_arguments({"state_groups": ["started", "unstarted"], "include_closed": True})

    # Multi-item standard LOD caps oversized description_markdown previews and omits 'next'
    mock_client = AsyncMock()
    client_ctx = McpRequestContext(surface=Surface.AGENT, client=mock_client)
    long_body = "A" * 600
    mock_client.request.return_value = {
        "items": [
            {"key": "KAN-1", "sequence_number": 1, "description_markdown": long_body},
            {"key": "KAN-2", "sequence_number": 2, "description_markdown": "Short body"},
        ],
        "total": 2,
    }
    res_std = await _execute_search_request(client_ctx, {"mode": "lexical"}, "standard")
    assert "next" not in res_std
    truncated_desc = res_std["items"][0]["description_markdown"]
    assert "truncated; call read_ticket(identifier='KAN-1')" in truncated_desc
    assert res_std["items"][1]["description_markdown"] == "Short body"

    # Compact low LOD includes trailing 'next' hint
    res_low = await _execute_search_request(client_ctx, {"mode": "lexical"}, "low")
    assert res_low["next"] == _NEXT_READ_TICKET_HINT
    assert "description_markdown" not in res_low["items"][0]

    # Board-scan cursor tamper / malformed / mismatch rejections
    uid = uuid.uuid4()
    valid_cur = _encode_board_scan_cursor((1, -2, 0, "0|a:", 1), uid, "qhash1")
    decoded = _decode_board_scan_cursor(valid_cur, "qhash1")
    assert decoded == (1, -2, 0, "0|a:", 1, uid)

    with pytest.raises(ProblemException):
        _decode_board_scan_cursor("not-valid-b64!!!", "qhash1")
    with pytest.raises(ProblemException):
        _decode_board_scan_cursor(valid_cur, "wrong-qhash")
    bad_len = (
        base64.urlsafe_b64encode(
            json.dumps({"k": [1, 2], "i": uid.hex, "q": "qhash1", "s": "x"}).encode()
        )
        .decode()
        .rstrip("=")
    )
    with pytest.raises(ProblemException):
        _decode_board_scan_cursor(bad_len, "qhash1")
    bad_int = (
        base64.urlsafe_b64encode(
            json.dumps({"k": ["x", 0, 0, "a", 1], "i": uid.hex, "q": "qhash1", "s": "x"}).encode()
        )
        .decode()
        .rstrip("=")
    )
    with pytest.raises(ProblemException):
        _decode_board_scan_cursor(bad_int, "qhash1")
    bad_sig = (
        base64.urlsafe_b64encode(
            json.dumps(
                {"k": [1, -2, 0, "0|a:", 1], "i": uid.hex, "q": "qhash1", "s": "bad"}
            ).encode()
        )
        .decode()
        .rstrip("=")
    )
    with pytest.raises(ProblemException):
        _decode_board_scan_cursor(bad_sig, "qhash1")


@pytest.mark.asyncio
async def test_kan843_mcp_search_tickets_scope_guard_and_fixture_exclusion(  # noqa: PLR0915
    agent_test_env: AgentTestEnv,
) -> None:
    """KAN-843: Verify projects_matched single-line flow YAML, scope_hint, and fixture guard."""
    from mcp.scoping import ConnectionScope, ScopeMode  # noqa: PLC0415

    env = agent_test_env
    session = env.seed_session
    ws_id = env.workspace_id

    # Seed 3 additional active projects (P3, P4, P5 -> 5 total with KAN, PUB) + 1 fixture project
    for ident, is_fix in (("P3", False), ("P4", False), ("P5", False), ("FXB", True)):
        pid = await create_project(
            session,
            ws_id,
            identifier=ident,
            name=f"Project {ident}",
            created_by_id=env.admin_user.id,
        )
        await add_role_binding(
            session,
            ws_id,
            env.adam_user.id,
            role="MEMBER",
            scope_type="project",
            project_id=pid,
        )
        if is_fix:
            await session.execute(
                text("UPDATE projects SET is_benchmark_fixture = true WHERE id = :p"),
                {"p": pid},
            )
        st_id = (
            await session.execute(
                text("SELECT id FROM workflow_states WHERE project_id = :p LIMIT 1"), {"p": pid}
            )
        ).scalar_one()
        pri_id = (
            await session.execute(
                text("SELECT id FROM project_priorities WHERE project_id = :p LIMIT 1"), {"p": pid}
            )
        ).scalar_one()
        for seq in range(1, 3):
            await _seed_issue(
                session,
                ws_id,
                pid,
                ident,
                seq,
                f"McpScopeTarget {ident} issue {seq}",
                f"Details for McpScopeTarget {ident}-{seq}.",
                env.admin_user.id,
                st_id,
                pri_id,
                f"0|z{seq:05d}:",
            )
    await rebuild_era(session, ws_id)
    await session.commit()

    # 1. Unscoped board scan (no project, no query) excludes FXB & SEC, emits single-line flow YAML
    res_unscoped = await _call_search_tickets(
        env,
        {"limit": 5},
        subject_token=env.token_adam,
    )
    assert res_unscoped["isError"] is False
    raw_yaml = res_unscoped["content"][0]["text"]
    parsed_unscoped = yaml.safe_load(raw_yaml)

    # Adam has KAN(20), PUB(10), P3(2), P4(2), P5(2) = 36 active issues; FXB(2) excluded, SEC hidden
    assert parsed_unscoped["total"] == 36
    assert parsed_unscoped["projects_matched"] == {"KAN": 20, "PUB": 10, "P3": 2, "_other": 4}
    assert "FXB" not in parsed_unscoped["projects_matched"]
    assert "SEC" not in parsed_unscoped["projects_matched"]
    assert "1 fixture excluded" in parsed_unscoped["scope_hint"]
    assert "\n" not in parsed_unscoped["scope_hint"]

    # Verify single-line flow rendering for projects_matched and scope_hint immediately above items
    yaml_lines = raw_yaml.splitlines()
    pm_lines = [ln for ln in yaml_lines if ln.startswith("projects_matched:")]
    assert len(pm_lines) == 1
    assert "{" in pm_lines[0]
    assert "}" in pm_lines[0]
    hint_idx = next(i for i, ln in enumerate(yaml_lines) if ln.startswith("scope_hint:"))
    items_idx = next(i for i, ln in enumerate(yaml_lines) if ln.startswith("items:"))
    assert hint_idx + 1 == items_idx

    # 2. Reusing next_cursor with include_fixtures=True fails closed with 422 / INVALID_CURSOR
    cur = parsed_unscoped["next_cursor"]
    res_tamper = await _call_search_tickets(
        env,
        {"limit": 5, "include_fixtures": True, "cursor": cur},
        subject_token=env.token_adam,
    )
    assert res_tamper["isError"] is True
    err_tamper = yaml.safe_load(res_tamper["content"][0]["text"])
    assert err_tamper["error"]["code"] == "VALIDATION_FAILED"
    assert "Cursor was issued for a different query" in err_tamper["error"]["message"]

    # 3. Exact issue key resolves fixture issue FXB-1 even with include_fixtures=False
    res_key = await _call_search_tickets(
        env,
        {"query": "FXB-1"},
        subject_token=env.token_adam,
    )
    assert res_key["isError"] is False
    parsed_key = yaml.safe_load(res_key["content"][0]["text"])
    assert parsed_key["total"] >= 1
    assert parsed_key["items"][0]["key"] == "FXB-1"

    # 4. include_fixtures=True includes FXB
    res_inc = await _call_search_tickets(
        env,
        {"query": "McpScopeTarget", "include_fixtures": True},
        subject_token=env.token_adam,
    )
    assert res_inc["isError"] is False
    parsed_inc = yaml.safe_load(res_inc["content"][0]["text"])
    assert parsed_inc["total"] == 8
    assert parsed_inc["projects_matched"] == {"FXB": 2, "P3": 2, "P4": 2, "P5": 2}

    # 5. Explicit project omits BOTH projects_matched and scope_hint
    res_proj = await _call_search_tickets(
        env,
        {"project": "KAN", "limit": 5},
        subject_token=env.token_adam,
    )
    assert res_proj["isError"] is False
    parsed_proj = yaml.safe_load(res_proj["content"][0]["text"])
    assert "projects_matched" not in parsed_proj
    assert "scope_hint" not in parsed_proj

    # 6. Pinned connection_scope omits projects_matched and scope_hint
    pinned_ctx = McpRequestContext(
        surface=Surface.AGENT,
        client=env.internal_client,
        subject_token=env.token_adam,
        connection_scope=ConnectionScope(
            mode=ScopeMode.PROJECT,
            workspace_slug="engineering-ws",
            project_key="KAN",
        ),
    )
    tok = set_current_mcp_context(pinned_ctx)
    try:
        pinned_res = await search_tickets({"limit": 5})
    finally:
        reset_current_mcp_context(tok)
    assert "projects_matched" not in pinned_res
    assert "scope_hint" not in pinned_res
    assert all(it["key"].startswith("KAN-") for it in pinned_res["items"])

    # 6b. Project-scoped CredentialBoundary token restricted to KAN never leaks PUB/FXB/SEC
    from kanban.api.deps import PrincipalContext  # noqa: PLC0415
    from kanban.security.boundary import CredentialBoundary  # noqa: PLC0415

    fastapi_app = env.internal_client._client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    token_kan_boundary = "kb_agt_kan_bound_" + "k" * 24
    fastapi_app.state.principal_resolver.token_map[token_kan_boundary] = PrincipalContext(
        principal_id=env.adam_user.id,
        workspace_id=ws_id,
        token_scopes=("agent:read",),
        credential_boundary=CredentialBoundary(
            scope_tier="project",
            surface="agent",
            workspace_allowlist=frozenset({ws_id}),
            project_allowlist=frozenset({env.proj_kan_id}),
            capability_mask=1,
        ),
    )
    res_kan_bound = await _call_search_tickets(
        env,
        {"include_fixtures": True},
        subject_token=token_kan_boundary,
    )
    assert res_kan_bound["isError"] is False
    raw_bound_yaml = res_kan_bound["content"][0]["text"]
    parsed_bound = yaml.safe_load(raw_bound_yaml)
    assert parsed_bound["total"] == 20
    assert all(it["key"].startswith("KAN-") for it in parsed_bound["items"])
    assert "projects_matched" not in parsed_bound
    assert "scope_hint" not in parsed_bound
    for forbidden_slug in ("PUB", "FXB", "SEC", "P3", "P4", "P5"):
        assert forbidden_slug not in raw_bound_yaml

    # 7. Invalid include_fixtures type fails validation
    with pytest.raises(KbMcpError) as exc_inc:
        _validate_search_arguments({"include_fixtures": "yes"})
    assert exc_inc.value.code == McpErrorCode.VALIDATION_FAILED
