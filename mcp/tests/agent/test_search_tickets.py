# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Feature unit tests for /mcp/agent tool: search_tickets with 3-param DSL (KB-P4-04, KAN-880)."""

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
from mcp.query_dsl import (
    SearchQueryAst,
    normalize_search_tickets_args,
    parse_search_query_dsl,
)
from mcp.registry import Surface
from mcp.resolver import EntityResolver
from mcp.surfaces.agent.search_tickets import (
    SEARCH_TICKETS_SCHEMA,
    _compose_search_filters,
    _execute_search_request,
    _project_stripped_rows,
    _resolve_assignees,
    _resolve_project_key,
    search_tickets,
)
from mcp.tests.agent.conftest import _seed_issue

if TYPE_CHECKING:
    from mcp.tests.agent.conftest import AgentTestEnv

pytestmark = pytest.mark.committed_db

_FORBIDDEN_ROW_KEYS: frozenset[str] = frozenset(
    {
        "stage",
        "workspace",
        "issue_key",
        "sequence_number",
        "description_markdown",
        "match_reason",
    }
)
_FORBIDDEN_TOP_KEYS: frozenset[str] = frozenset({"mode", "executed_mode", "next"})


def _assert_stripped_response(parsed: dict[str, Any]) -> None:
    """Assert response conforms strictly to stripped KAN-880 YAML contract."""
    for top_k in _FORBIDDEN_TOP_KEYS:
        assert top_k not in parsed, f"Forbidden top-level key '{top_k}' present"
    assert "total" in parsed
    if int(parsed["total"]) > 0:
        assert "items" in parsed
    for it in parsed.get("items", []):
        assert set(it.keys()) <= {"key", "summary", "state", "priority", "assignees"}
        for bad_k in _FORBIDDEN_ROW_KEYS:
            assert bad_k not in it, f"Forbidden item key '{bad_k}' present"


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
    """Case 1: search_tickets returns stripped YAML rows for DSL and legacy calls."""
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

    # 1. Native 3-param DSL query
    res_dsl = await _call_search_tickets(
        env,
        {"query": 'OIDC project:KAN state:"In Progress" assignee:@me'},
        subject_token=env.token_adam,
        session_id=session_id,
    )
    assert res_dsl["isError"] is False
    parsed = yaml.safe_load(res_dsl["content"][0]["text"])
    _assert_stripped_response(parsed)
    assert parsed["total"] == 1
    assert len(parsed["items"]) == 1
    item = parsed["items"][0]
    assert item["key"] == "KAN-142"
    assert item["summary"] == "Harden Multi-Card OIDC & LDAPS Auth Studio"
    assert item["state"] == "In Progress"
    assert item["priority"] == "urgent"
    assert item["assignees"] == ["@adam"]

    # 2. Legacy top-level args remain 100% compatible via pre_validate
    res_legacy = await _call_search_tickets(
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
    assert res_legacy["isError"] is False
    assert yaml.safe_load(res_legacy["content"][0]["text"]) == parsed


@pytest.mark.asyncio
async def test_case_2_rls_security_search_tickets(agent_test_env: AgentTestEnv) -> None:
    """Case 2: RLS security: search_tickets excludes restricted SEC issues."""
    env = agent_test_env

    res_adam = await _call_search_tickets(
        env,
        {"query": "secret"},
        subject_token=env.token_adam,
    )
    assert res_adam["isError"] is False
    parsed_adam = yaml.safe_load(res_adam["content"][0]["text"])
    _assert_stripped_response(parsed_adam)
    assert parsed_adam["total"] == 0
    assert len(parsed_adam.get("items", [])) == 0

    res_admin = await _call_search_tickets(
        env,
        {"query": "secret"},
        subject_token=env.token_admin,
    )
    assert res_admin["isError"] is False
    parsed_admin = yaml.safe_load(res_admin["content"][0]["text"])
    _assert_stripped_response(parsed_admin)
    assert parsed_admin["total"] == 1
    assert parsed_admin["items"][0]["key"] == "SEC-1"

    res_no_grant = await _call_search_tickets(
        env,
        {"query": "OIDC project:KAN"},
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

    res_lim51 = await _call_search_tickets(env, {"limit": 51})
    assert res_lim51["isError"] is True
    err1 = yaml.safe_load(res_lim51["content"][0]["text"])
    assert err1["error"]["code"] == "VALIDATION_FAILED"
    assert "limit must be an integer between 1 and 50" in err1["error"]["message"]

    res_long_q = await _call_search_tickets(env, {"query": "a" * 501})
    assert res_long_q["isError"] is True
    err2 = yaml.safe_load(res_long_q["content"][0]["text"])
    assert err2["error"]["code"] == "VALIDATION_FAILED"

    res_unknown = await _call_search_tickets(env, {"foo": "bar"})
    assert res_unknown["isError"] is True
    err3 = yaml.safe_load(res_unknown["content"][0]["text"])
    assert err3["error"]["code"] == "VALIDATION_FAILED"
    assert "Unknown parameter 'foo'" in err3["error"]["message"]

    res_lim50 = await _call_search_tickets(
        env,
        {"limit": 50},
        subject_token=env.token_adam,
    )
    assert res_lim50["isError"] is False
    parsed_50 = yaml.safe_load(res_lim50["content"][0]["text"])
    _assert_stripped_response(parsed_50)
    assert parsed_50["total"] == 30
    assert len(parsed_50["items"]) == 30
    assert "next_cursor" not in parsed_50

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
async def test_case_4_stripped_rows_hybrid_mode_and_gate_status(
    agent_test_env: AgentTestEnv,
) -> None:
    """Case 4: Stripped rows (even with legacy lod), mode:hybrid, and gate: qualifier."""
    env = agent_test_env

    # 1. Stripped output never emits description_markdown or mode, even if legacy lod='standard'
    res_std = await _call_search_tickets(
        env,
        {"query": "OIDC", "lod": "standard"},
        subject_token=env.token_adam,
    )
    parsed_std = yaml.safe_load(res_std["content"][0]["text"])
    _assert_stripped_response(parsed_std)
    assert len(parsed_std["items"]) == 2

    # 2. mode:hybrid works via DSL and omits mode/executed_mode from output
    res_hyb = await _call_search_tickets(
        env,
        {"query": "OIDC mode:hybrid"},
        subject_token=env.token_adam,
    )
    parsed_hyb = yaml.safe_load(res_hyb["content"][0]["text"])
    _assert_stripped_response(parsed_hyb)
    assert parsed_hyb["total"] >= 1

    # 3. gate:pending returns only issues with non-null pending_transition_exec_id
    res_gate = await _call_search_tickets(
        env,
        {"query": "gate:pending"},
        subject_token=env.token_adam,
    )
    parsed_gate = yaml.safe_load(res_gate["content"][0]["text"])
    _assert_stripped_response(parsed_gate)
    assert parsed_gate["total"] == 1
    assert len(parsed_gate["items"]) == 1
    assert parsed_gate["items"][0]["key"] == "KAN-3"

    # 4. gate:approved / gate:rejected returns empty with note
    res_approved = await _call_search_tickets(
        env,
        {"query": "gate:approved"},
        subject_token=env.token_adam,
    )
    parsed_app = yaml.safe_load(res_approved["content"][0]["text"])
    _assert_stripped_response(parsed_app)
    assert parsed_app["total"] == 0
    assert parsed_app.get("items", []) == []
    assert parsed_app["note"] == "gate history available in Phase 5"


@pytest.mark.asyncio
async def test_tools_list_agent_surface_and_3_param_schema(
    agent_test_env: AgentTestEnv,
) -> None:
    """Verify tools/list on /mcp/agent exposes 10 tools and search_tickets has 3 params."""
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
    tools = res_data["result"]["tools"]
    tool_names = [t["name"] for t in tools]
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
    ]
    search_tool = next(t for t in tools if t["name"] == "search_tickets")
    assert set(search_tool["inputSchema"]["properties"].keys()) == {"query", "limit", "cursor"}
    assert search_tool["inputSchema"]["additionalProperties"] is False
    assert set(SEARCH_TICKETS_SCHEMA["properties"].keys()) == {"query", "limit", "cursor"}


@pytest.mark.asyncio
async def test_search_tickets_helper_and_request_coverage() -> None:
    """Test helper functions in search_tickets for full unit coverage."""
    with pytest.raises(KbMcpError) as exc_ctx:
        await search_tickets({"query": "test"})
    assert exc_ctx.value.code == McpErrorCode.INTERNAL

    no_client_ctx = McpRequestContext(surface=Surface.AGENT, client=None)
    with pytest.raises(KbMcpError) as exc_no_client:
        await _execute_search_request(no_client_ctx, {})
    assert exc_no_client.value.code == McpErrorCode.INTERNAL

    mock_client = AsyncMock()
    client_ctx = McpRequestContext(surface=Surface.AGENT, client=mock_client)
    mock_client.request.return_value = "invalid-payload"
    with pytest.raises(KbMcpError) as exc_bad_res:
        await _execute_search_request(client_ctx, {})
    assert exc_bad_res.value.code == McpErrorCode.UPSTREAM_ERROR

    mock_client.request.return_value = {
        "items": [
            {
                "key": "KAN-1",
                "summary": "Title 1",
                "state": {"name": "Todo"},
                "priority": {"slug": "high"},
                "assignees": ["@adam"],
                "sequence_number": 1,
                "match_reason": "exact_title",
                "stage": "unstarted",
                "workspace": "eng",
                "description_markdown": "Secret body",
            },
        ],
        "total": 1,
        "executed_mode": "hybrid",
        "next_cursor": "cur-123",
    }
    exec_res = await _execute_search_request(client_ctx, {"mode": "hybrid"})
    _assert_stripped_response(exec_res)
    assert exec_res == {
        "total": 1,
        "items": [
            {
                "key": "KAN-1",
                "summary": "Title 1",
                "state": "Todo",
                "priority": "high",
                "assignees": ["@adam"],
            }
        ],
        "next_cursor": "cur-123",
    }

    # Multi-workspace key collision prefixes ws/KEY-N ONLY on colliding keys
    colliding = _project_stripped_rows(
        [
            {
                "key": "API-1",
                "workspace": "ws-a",
                "summary": "A",
                "state": "Todo",
                "priority": "low",
            },
            {
                "key": "API-1",
                "workspace": "ws-b",
                "summary": "B",
                "state": "Todo",
                "priority": "high",
            },
            {
                "key": "KAN-9",
                "workspace": "ws-a",
                "summary": "C",
                "state": "Done",
                "priority": "none",
            },
        ]
    )
    assert [r["key"] for r in colliding] == ["ws-a/API-1", "ws-b/API-1", "KAN-9"]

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

    mock_user = AsyncMock()
    mock_user.id = "user-uuid-1"
    mock_resolver.resolve.side_effect = None
    mock_resolver.resolve.return_value = mock_user
    ok_a, assignee_ids = await _resolve_assignees(mock_resolver, ("me", "unassigned", "alice"))
    assert ok_a is True
    assert assignee_ids == ["me", "unassigned", "user-uuid-1"]


@pytest.mark.asyncio
async def test_search_tickets_filters_and_not_found_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test filter resolution and NOT_FOUND on project/parent/assignee/cycle/module -> empty."""
    mock_resolver = AsyncMock()
    mock_ent = AsyncMock()
    mock_ent.id = "ent-uuid-1"
    mock_resolver.resolve.return_value = mock_ent
    ast = parse_search_query_dsl(
        "state:Todo -state:Backlog priority:high label:bug assignee:@me,alice "
        "cycle:cycle-1 module:mod-1 parent:KAN-9 is:blocked gate:pending"
    )
    ok_f, filters = await _compose_search_filters(mock_resolver, ast, "KAN")
    assert ok_f is True
    assert filters["state_names"] == ["Todo"]
    assert filters["exclude_state_names"] == ["Backlog"]
    assert filters["priority_slugs"] == ["high"]
    assert filters["label_names"] == ["bug"]
    assert filters["assignee_ids"] == ["me", "ent-uuid-1"]
    assert filters["cycle_ids"] == ["ent-uuid-1"]
    assert filters["module_ids"] == ["ent-uuid-1"]
    assert filters["parent_issue_id"] == "ent-uuid-1"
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
            project: str | None = None,
            workspace: str | None = None,
        ) -> object:
            _ = (project, workspace)
            if _entity_type == "project" and _reference == "KAN":
                return type("R", (), {"id": "p1", "key": "KAN", "title": "Kanban"})()
            raise KbMcpError(McpErrorCode.NOT_FOUND, "not found")

        monkeypatch.setattr(EntityResolver, "resolve", mock_resolve)
        for q_nf in (
            "project:MISSING_PROJ",
            "parent:KAN-9999",
            "assignee:@ghost",
            "project:KAN cycle:NoSuchCycle",
            "project:KAN module:NoSuchMod",
        ):
            res_empty = await search_tickets({"query": q_nf})
            assert res_empty == {"total": 0, "items": []}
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
async def test_kan608_custom_states_board_scan_ordering(
    agent_test_env: AgentTestEnv,
) -> None:
    """KAN-608 + KAN-880: Board scan ordering with stripped YAML rows and cursor pagination."""
    env = agent_test_env
    await _seed_custom_states_project(env)

    res_scan = await _call_search_tickets(
        env,
        {"query": "project:CUSTOM"},
        subject_token=env.token_adam,
    )
    assert res_scan["isError"] is False
    parsed = yaml.safe_load(res_scan["content"][0]["text"])
    _assert_stripped_response(parsed)

    assert parsed["total"] == 8
    keys = [it["key"] for it in parsed["items"]]
    assert keys == [
        "CUSTOM-10",
        "CUSTOM-9",
        "CUSTOM-8",
        "CUSTOM-7",
        "CUSTOM-6",
        "CUSTOM-5",
        "CUSTOM-4",
        "CUSTOM-3",
    ]
    assert [it["state"] for it in parsed["items"]] == [
        "Active Review",
        "In Progress",
        "In Progress",
        "Crazy_Ideas",
        "Queued",
        "Queued",
        "Queued",
        "Icebox",
    ]

    res_p1 = await _call_search_tickets(
        env,
        {"query": "project:CUSTOM", "limit": 3},
        subject_token=env.token_adam,
    )
    p1 = yaml.safe_load(res_p1["content"][0]["text"])
    assert [it["key"] for it in p1["items"]] == keys[:3]
    assert p1.get("next_cursor")

    res_p2 = await _call_search_tickets(
        env,
        {"query": "project:CUSTOM", "limit": 5, "cursor": p1["next_cursor"]},
        subject_token=env.token_adam,
    )
    p2 = yaml.safe_load(res_p2["content"][0]["text"])
    assert [it["key"] for it in p2["items"]] == keys[3:]
    assert "next_cursor" not in p2


@pytest.mark.asyncio
async def test_kan608_state_groups_filters_and_read_ticket_low(
    agent_test_env: AgentTestEnv,
) -> None:
    """KAN-608 + KAN-880: Verify stage:, is:closed, state:, and read_ticket lod='low'."""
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

    res_all = await _call_search_tickets(
        env,
        {"query": "project:CUSTOM is:closed"},
        subject_token=env.token_adam,
    )
    parsed_all = yaml.safe_load(res_all["content"][0]["text"])
    assert parsed_all["total"] == 10
    assert [it["key"] for it in parsed_all["items"]][-2:] == ["CUSTOM-1", "CUSTOM-2"]

    res_comp = await _call_search_tickets(
        env,
        {"query": "project:CUSTOM stage:completed"},
        subject_token=env.token_adam,
    )
    parsed_comp = yaml.safe_load(res_comp["content"][0]["text"])
    assert [it["key"] for it in parsed_comp["items"]] == ["CUSTOM-1"]
    assert parsed_comp["items"][0]["state"] == "Shipped"

    res_open = await _call_search_tickets(
        env,
        {"query": "project:CUSTOM stage:open"},
        subject_token=env.token_adam,
    )
    parsed_open = yaml.safe_load(res_open["content"][0]["text"])
    assert [it["key"] for it in parsed_open["items"]] == keys

    res_kw = await _call_search_tickets(
        env,
        {"query": "milestone project:CUSTOM"},
        subject_token=env.token_adam,
    )
    parsed_kw = yaml.safe_load(res_kw["content"][0]["text"])
    assert [it["key"] for it in parsed_kw["items"]] == ["CUSTOM-1"]

    res_explicit = await _call_search_tickets(
        env,
        {"query": "project:CUSTOM state:Shipped"},
        subject_token=env.token_adam,
    )
    parsed_explicit = yaml.safe_load(res_explicit["content"][0]["text"])
    assert [it["key"] for it in parsed_explicit["items"]] == ["CUSTOM-1"]

    # Board-scan cursor tamper / malformed / mismatch rejections
    uid = uuid.uuid4()
    valid_cur = _encode_board_scan_cursor((1, -2, 0, "0|a:", 1), uid, "qhash1")
    assert _decode_board_scan_cursor(valid_cur, "qhash1") == (1, -2, 0, "0|a:", 1, uid)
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


@pytest.mark.asyncio
async def test_kan843_mcp_search_tickets_scope_guard_and_fixture_exclusion(  # noqa: PLR0915
    agent_test_env: AgentTestEnv,
) -> None:
    """KAN-843: Verify projects_matched single-line flow YAML, scope_hint, and fixture guard."""
    from mcp.scoping import ConnectionScope, ScopeMode  # noqa: PLC0415

    env = agent_test_env
    session = env.seed_session
    ws_id = env.workspace_id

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

    # 1. Unscoped board scan excludes FXB & SEC, emits single-line flow YAML
    res_unscoped = await _call_search_tickets(
        env,
        {"limit": 5},
        subject_token=env.token_adam,
    )
    assert res_unscoped["isError"] is False
    raw_yaml = res_unscoped["content"][0]["text"]
    parsed_unscoped = yaml.safe_load(raw_yaml)
    _assert_stripped_response(parsed_unscoped)

    assert parsed_unscoped["total"] == 36
    assert parsed_unscoped["projects_matched"] == {"KAN": 20, "PUB": 10, "P3": 2, "_other": 4}
    assert "FXB" not in parsed_unscoped["projects_matched"]
    assert "SEC" not in parsed_unscoped["projects_matched"]
    assert "1 fixture excluded" in parsed_unscoped["scope_hint"]
    assert "\n" not in parsed_unscoped["scope_hint"]

    yaml_lines = raw_yaml.splitlines()
    pm_lines = [ln for ln in yaml_lines if ln.startswith("projects_matched:")]
    assert len(pm_lines) == 1
    assert "{" in pm_lines[0]
    hint_idx = next(i for i, ln in enumerate(yaml_lines) if ln.startswith("scope_hint:"))
    items_idx = next(i for i, ln in enumerate(yaml_lines) if ln.startswith("items:"))
    assert hint_idx + 1 == items_idx

    # 2. Reusing next_cursor with is:fixture fails closed
    cur = parsed_unscoped["next_cursor"]
    res_tamper = await _call_search_tickets(
        env,
        {"query": "is:fixture", "limit": 5, "cursor": cur},
        subject_token=env.token_adam,
    )
    assert res_tamper["isError"] is True
    err_tamper = yaml.safe_load(res_tamper["content"][0]["text"])
    assert err_tamper["error"]["code"] == "VALIDATION_FAILED"
    assert "Cursor was issued for a different query" in err_tamper["error"]["message"]

    # 3. Exact issue key resolves fixture issue FXB-1
    res_key = await _call_search_tickets(
        env,
        {"query": "FXB-1"},
        subject_token=env.token_adam,
    )
    assert res_key["isError"] is False
    parsed_key = yaml.safe_load(res_key["content"][0]["text"])
    assert parsed_key["total"] >= 1
    assert parsed_key["items"][0]["key"] == "FXB-1"

    # 4. is:fixtures includes FXB
    res_inc = await _call_search_tickets(
        env,
        {"query": "McpScopeTarget is:fixtures"},
        subject_token=env.token_adam,
    )
    assert res_inc["isError"] is False
    parsed_inc = yaml.safe_load(res_inc["content"][0]["text"])
    assert parsed_inc["total"] == 8
    assert parsed_inc["projects_matched"] == {"FXB": 2, "P3": 2, "P4": 2, "P5": 2}

    # 5. Explicit project: omits BOTH projects_matched and scope_hint
    res_proj = await _call_search_tickets(
        env,
        {"query": "project:KAN", "limit": 5},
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
        {"query": "is:fixture"},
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


def test_kan880_query_dsl_parser_bounds_surrogates_and_quotes() -> None:
    """KAN-880: Verify O(N) parser, surrogate rejection, mid-token quotes, and all qualifiers."""
    assert parse_search_query_dsl(None) == SearchQueryAst()
    assert parse_search_query_dsl("   ") == SearchQueryAst()

    # 1. Lone UTF-16 surrogates rejected fail-closed BEFORE UTF-8 encoding
    for bad_surr in ("hello \ud800", "state:\udfff"):
        with pytest.raises(KbMcpError) as exc_s:
            parse_search_query_dsl(bad_surr)
        assert exc_s.value.code == McpErrorCode.VALIDATION_FAILED
        assert "INVALID_UTF8_SURROGATE" in exc_s.value.message

    # 2. Complexity bounds: >500 chars, >32 tokens, >20 comma values, unclosed quotes
    with pytest.raises(KbMcpError) as exc_len:
        parse_search_query_dsl("x" * 501)
    assert exc_len.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_tok:
        parse_search_query_dsl(" ".join(f"w{i}" for i in range(33)))
    assert exc_tok.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_arr:
        parse_search_query_dsl("state:" + ",".join(f"s{i}" for i in range(21)))
    assert exc_arr.value.code == McpErrorCode.VALIDATION_FAILED

    for bad_syntax in (
        'state:"In Progress',
        "state:",
        "state:Todo,",
        'state:"In Progress"extra',
        "p:/KAN",
        "p:ws/",
        "p:a/b/c",
        "is:closed is:open",
        "is:blocked is:unblocked",
        "project:KAN project:PUB",
    ):
        with pytest.raises(KbMcpError) as exc_syn:
            parse_search_query_dsl(bad_syntax)
        assert exc_syn.value.code == McpErrorCode.VALIDATION_FAILED

    # 3. Invalid enum qualifiers include valid_options
    for bad_enum in ("stage:bad", "pri:critical", "gate:unknown", "is:bogus", "mode:semantic"):
        with pytest.raises(KbMcpError) as exc_e:
            parse_search_query_dsl(bad_enum)
        assert exc_e.value.code == McpErrorCode.VALIDATION_FAILED
        assert exc_e.value.valid_options

    # 4. Mid-token quotes & full qualifier extraction
    ast = parse_search_query_dsl(
        'p:eng/KAN state:"In Progress",Todo -state:"Won\'t Fix",Cancelled '
        "stage:started,unstarted pri:urgent,high assignee:@me,@bob@co.io,unassigned "
        'label:"bug fix",sec cycle:active module:auth gate_status:pending '
        "parent:KAN-1 is:blocked,fixture mode:hybrid OIDC auth"
    )
    assert ast.workspace == "eng"
    assert ast.project == "KAN"
    assert ast.states == ("In Progress", "Todo")
    assert ast.exclude_states == ("Won't Fix", "Cancelled")
    assert ast.stages == ("started", "unstarted")
    assert ast.priorities == ("urgent", "high")
    assert ast.assignees == ("me", "@bob@co.io", "unassigned")
    assert ast.labels == ("bug fix", "sec")
    assert ast.cycles == ("active",)
    assert ast.modules == ("auth",)
    assert ast.gate_status == "pending"
    assert ast.parent == "KAN-1"
    assert ast.blocked is True
    assert ast.include_fixtures is True
    assert ast.mode == "hybrid"
    assert ast.text == "OIDC auth"
    assert ast.is_help is False

    # 5. Help detection
    assert parse_search_query_dsl("help").is_help is True
    help_proj = parse_search_query_dsl("help project:KAN")
    assert help_proj.is_help is True
    assert help_proj.project == "KAN"
    assert parse_search_query_dsl('"help"').is_help is False
    assert parse_search_query_dsl("help button broken").is_help is False


def test_kan880_normalize_search_tickets_args_legacy_translation() -> None:
    """KAN-880: Verify strict legacy validation and 3-param DSL translation."""
    # 1. Invalid inputs
    for bad_args in (
        {"unknown_key": 1},
        {"limit": True},
        {"limit": 0},
        {"limit": 51},
        {"cursor": "c" * 201},
        {"lod": "full"},
        {"mode": "semantic"},
        {"gate_status": "other"},
        {"blocked": "yes"},
        {"include_closed": "yes"},
        {"include_fixtures": "yes"},
        {"states": "Todo"},
        {"states": [f"s{i}" for i in range(21)]},
        {"states": [123]},
        {"state_groups": "closed"},
        {"state_groups": ["started"] * 6},
        {"state_groups": ["bad_stage"]},
        {"project": "KAN", "project_slug": "PUB"},
        {"query": "bad\ud800"},
    ):
        with pytest.raises(KbMcpError) as exc_v:
            normalize_search_tickets_args(bad_args)
        assert exc_v.value.code == McpErrorCode.VALIDATION_FAILED

    # 2. Full legacy translation emits ONLY {"query", "limit", "cursor"}
    norm = normalize_search_tickets_args(
        {
            "query": "OIDC",
            "project_slug": "KAN",
            "workspace": "eng-ws",
            "states": ["In Progress", "Todo"],
            "state_groups": ["started"],
            "priority": "urgent",
            "priorities": ["high"],
            "assignees": ["me"],
            "labels": ["bug fix"],
            "cycle": "Sprint 1",
            "modules": ["auth"],
            "blocked": True,
            "gate_status": "pending",
            "include_closed": True,
            "include_fixtures": True,
            "mode": "hybrid",
            "lod": "standard",
            "limit": 15,
            "cursor": "cur1",
        }
    )
    assert set(norm.keys()) == {"query", "limit", "cursor"}
    assert norm["limit"] == 15
    assert norm["cursor"] == "cur1"
    ast = parse_search_query_dsl(norm["query"])
    assert ast.text == "OIDC"
    assert ast.workspace == "eng-ws"
    assert ast.project == "KAN"
    assert ast.states == ("In Progress", "Todo")
    assert ast.stages == ("started",)
    assert ast.priorities == ("urgent", "high")
    assert ast.assignees == ("me",)
    assert ast.labels == ("bug fix",)
    assert ast.cycles == ("Sprint 1",)
    assert ast.modules == ("auth",)
    assert ast.blocked is True
    assert ast.include_closed is True
    assert ast.include_fixtures is True
    assert ast.gate_status == "pending"
    assert ast.mode == "hybrid"

    # Idempotency check
    assert normalize_search_tickets_args(norm) == norm


@pytest.mark.asyncio
async def test_kan880_e2e_cross_project_dsl_filters_help_and_cursor_tamper(
    agent_test_env: AgentTestEnv,
) -> None:
    """KAN-880: End-to-end cross-project DSL filters, help, and cursor tampering."""
    env = agent_test_env
    session = env.seed_session
    ws_id = env.workspace_id

    # Seed label 'security' on KAN-142 and make KAN-150 a child of KAN-142
    lbl_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO project_labels (id, workspace_id, project_id, name, color_hex) "
            "VALUES (:id, :ws, :p, 'security', '#EF4444')"
        ),
        {"id": lbl_id, "ws": ws_id, "p": env.proj_kan_id},
    )
    await session.execute(
        text("INSERT INTO issue_labels (issue_id, label_id, workspace_id) VALUES (:i, :l, :ws)"),
        {"i": env.issue_142_id, "l": lbl_id, "ws": ws_id},
    )
    await session.execute(
        text("UPDATE issues SET parent_issue_id = :par WHERE id = :child"),
        {"par": env.issue_142_id, "child": env.issue_150_id},
    )
    await session.commit()

    # 1. Cross-project priority:urgent + label:security
    res_pri_lbl = await _call_search_tickets(
        env,
        {"query": "pri:urgent label:security"},
        subject_token=env.token_adam,
    )
    parsed_pl = yaml.safe_load(res_pri_lbl["content"][0]["text"])
    _assert_stripped_response(parsed_pl)
    assert parsed_pl["total"] == 1
    assert parsed_pl["items"][0]["key"] == "KAN-142"

    # 2. parent:KAN-142 finds KAN-150; parent:KAN-99999 returns {total: 0, items: []}
    res_par = await _call_search_tickets(
        env,
        {"query": "parent:KAN-142"},
        subject_token=env.token_adam,
    )
    parsed_par = yaml.safe_load(res_par["content"][0]["text"])
    assert [it["key"] for it in parsed_par["items"]] == ["KAN-150"]

    res_par_missing = await _call_search_tickets(
        env,
        {"query": "parent:KAN-99999"},
        subject_token=env.token_adam,
    )
    assert res_par_missing["isError"] is False
    parsed_missing = yaml.safe_load(res_par_missing["content"][0]["text"])
    assert parsed_missing["total"] == 0
    assert parsed_missing.get("items", []) == []

    # 3. -state:"In Progress" excludes KAN-142
    res_excl = await _call_search_tickets(
        env,
        {"query": 'project:KAN -state:"In Progress"'},
        subject_token=env.token_adam,
    )
    parsed_excl = yaml.safe_load(res_excl["content"][0]["text"])
    assert all(it["state"] != "In Progress" for it in parsed_excl["items"])

    # 4. query="help" and query="help project:KAN" return JIT help YAML
    res_help = await _call_search_tickets(
        env,
        {"query": "help project:KAN"},
        subject_token=env.token_adam,
    )
    assert res_help["isError"] is False
    parsed_help = yaml.safe_load(res_help["content"][0]["text"])
    assert parsed_help["tool"] == "search_tickets"
    assert parsed_help["project"] == "KAN"
    assert "states" in parsed_help

    # 5. Cursor HMAC tampering across different priority DSL filters fails closed
    res_c1 = await _call_search_tickets(
        env,
        {"query": "pri:urgent", "limit": 1},
        subject_token=env.token_adam,
    )
    p_c1 = yaml.safe_load(res_c1["content"][0]["text"])
    if p_c1.get("next_cursor"):
        res_tamper = await _call_search_tickets(
            env,
            {"query": "pri:low", "limit": 1, "cursor": p_c1["next_cursor"]},
            subject_token=env.token_adam,
        )
        assert res_tamper["isError"] is True
        err_t = yaml.safe_load(res_tamper["content"][0]["text"])
        assert err_t["error"]["code"] == "VALIDATION_FAILED"
        assert "Cursor was issued for a different query" in err_t["error"]["message"]


def test_kan880_dsl_parser_and_normalizer_edge_branches() -> None:
    """KAN-880: Exercise parser and normalizer edge branches."""
    from mcp.query_dsl import assert_no_surrogates  # noqa: PLC0415

    assert_no_surrogates(["ok", {"k": "v"}])
    with pytest.raises(KbMcpError):
        assert_no_surrogates(["bad\ud800"])

    ast_ws = parse_search_query_dsl('state:"a\\"b"\t\n"exact phrase"')
    assert ast_ws.states == ('a"b',)
    assert ast_ws.text == '"exact phrase"'
    with pytest.raises(KbMcpError):
        parse_search_query_dsl('state:"a\\"b" \x01\x7f "exact phrase"')

    for bad_q in (
        123,
        '"unclosed',
        '"ok"extra',
        'state:""',
        "project:A,B",
        "workspace:w1,w2",
        "workspace:w1 workspace:w2",
        "gate:pending,approved",
        "gate:pending gate:approved",
        "parent:KAN-1,KAN-2",
        "mode:lexical mode:hybrid",
        "workspace:other p:ws/KAN",
        "is:open is:closed",
        "is:unblocked is:blocked",
    ):
        with pytest.raises(KbMcpError):
            parse_search_query_dsl(bad_q)  # type: ignore[arg-type]

    ast_unb = parse_search_query_dsl("is:unblocked,open")
    assert ast_unb.blocked is False
    assert ast_unb.include_closed is False

    with pytest.raises(KbMcpError):
        normalize_search_tickets_args("not-a-dict")  # type: ignore[arg-type]
    for bad_norm in (
        {"query": 123},
        {"cursor": 123},
        {"project": 123},
        {"priority": "critical"},
        {"priorities": ["critical"]},
        {"state_groups": 123},
    ):
        with pytest.raises(KbMcpError):
            normalize_search_tickets_args(bad_norm)

    assert normalize_search_tickets_args({"project": "help"}) == {"query": "help"}
    assert normalize_search_tickets_args({"query": "help", "project": "help"}) == {"query": "help"}
    norm_ws = normalize_search_tickets_args(
        {"workspace": "ws1", "blocked": False, "include_closed": False}
    )
    assert "workspace:ws1" in norm_ws["query"]
    assert "is:unblocked" in norm_ws["query"]
    assert "is:open" in norm_ws["query"]


@pytest.mark.asyncio
async def test_kan880_search_tickets_resolver_edge_branches() -> None:
    """KAN-880: Exercise cycle, module, parent, and payload edge branches."""
    from mcp.surfaces.agent.search_tickets import (  # noqa: PLC0415
        _build_search_payload,
        _resolve_cycles,
        _resolve_modules,
        _resolve_parent_ref,
    )

    mock_resolver = AsyncMock()
    ok_c, cids = await _resolve_cycles(mock_resolver, ("active", "none"), None)
    assert ok_c is True
    assert cids == ["active", "none"]

    with pytest.raises(KbMcpError) as exc_cyc:
        await _resolve_cycles(mock_resolver, ("Sprint1",), None)
    assert exc_cyc.value.code == McpErrorCode.VALIDATION_FAILED

    mock_resolver.resolve.side_effect = KbMcpError(McpErrorCode.INTERNAL, "boom")
    with pytest.raises(KbMcpError):
        await _resolve_cycles(mock_resolver, ("Sprint1",), "KAN")
    with pytest.raises(KbMcpError):
        await _resolve_modules(mock_resolver, ("Mod1",), "KAN")
    with pytest.raises(KbMcpError):
        await _resolve_assignees(mock_resolver, ("@alice",))
    with pytest.raises(KbMcpError):
        await _resolve_parent_ref(mock_resolver, "KAN-1", None)

    ok_m, mids = await _resolve_modules(mock_resolver, ("none",), None)
    assert ok_m is True
    assert mids == ["none"]

    with pytest.raises(KbMcpError) as exc_mod:
        await _resolve_modules(mock_resolver, ("Mod1",), None)
    assert exc_mod.value.code == McpErrorCode.VALIDATION_FAILED

    uid = str(uuid.uuid4())
    assert await _resolve_parent_ref(mock_resolver, "none", None) == (True, "none")
    assert await _resolve_parent_ref(mock_resolver, uid.upper(), None) == (True, uid.lower())

    ast_stages = parse_search_query_dsl("stage:open,started p:ws/KAN")
    payload = _build_search_payload({}, ast_stages, None, "KAN", {})
    assert payload["state_groups"] == ["started", "unstarted", "backlog"]
    assert payload["workspace"] == "ws"
    assert payload["project"] == "KAN"


@pytest.mark.asyncio
async def test_kan880_50_item_wire_bytes_under_8500(agent_test_env: AgentTestEnv) -> None:
    """KAN-880: 50-item search_tickets(limit=50) wire YAML stays under 8500 bytes and stripped."""
    env = agent_test_env
    session = env.seed_session
    ws_id = env.workspace_id

    proj_50 = await create_project(
        session,
        ws_id,
        identifier="W50",
        name="Fifty Item Benchmark Board",
        created_by_id=env.admin_user.id,
    )
    await add_role_binding(
        session,
        ws_id,
        env.adam_user.id,
        role="MEMBER",
        scope_type="project",
        project_id=proj_50,
    )
    todo_state = (
        await session.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :p AND name = 'Todo'"),
            {"p": proj_50},
        )
    ).scalar_one()
    high_pri = (
        await session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :p AND slug = 'high'"),
            {"p": proj_50},
        )
    ).scalar_one()

    for idx in range(1, 51):
        iss_id = await _seed_issue(
            session,
            ws_id,
            proj_50,
            "W50",
            idx,
            f"Harden OIDC & RBAC gate check {idx}",
            f"Detailed markdown body {idx}",
            env.admin_user.id,
            todo_state,
            high_pri,
            f"w{idx:04d}",
        )
        await session.execute(
            text("INSERT INTO issue_assignees (issue_id, principal_id) VALUES (:i, :u)"),
            {"i": iss_id, "u": env.adam_user.id},
        )

    await rebuild_era(session, ws_id)
    await session.commit()

    res_50 = await _call_search_tickets(
        env,
        {"query": "project:W50", "limit": 50},
        subject_token=env.token_adam,
    )
    assert res_50["isError"] is False
    raw_yaml = res_50["content"][0]["text"]
    assert len(raw_yaml.encode("utf-8")) < 8500
    parsed_50 = yaml.safe_load(raw_yaml)
    assert parsed_50["total"] == 50
    assert len(parsed_50["items"]) == 50
    _assert_stripped_response(parsed_50)

    res_zero = await _call_search_tickets(
        env,
        {"query": "project:W50 unmatchable_kan880_token", "limit": 50},
        subject_token=env.token_adam,
    )
    assert res_zero["isError"] is False
    parsed_zero = yaml.safe_load(res_zero["content"][0]["text"])
    assert parsed_zero["total"] == 0
    assert parsed_zero.get("items", []) == []
