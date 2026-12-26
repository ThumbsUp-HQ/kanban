# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for KAN-682 (SEC-MCP-006, CWE-863).

Validates that Mode C project-pinned connections (/mcp/{surface}/w/{ws}/p/{project}):
1. Do NOT return early when arguments['project'] matches scope.project_key.
2. Validate ALL target-bearing fields (identifier, identifiers[], parent, ticket, id,
   source, target, issue, issue_key, nested children[], and links[]).
3. Reject batch complete_work(identifiers=['ALLOWED-1', 'FOREIGN-2']) upfront with zero
   partial mutations both at McpProtocolHandler dispatch and inside complete_work().
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import yaml

from mcp.app import create_mcp_app
from mcp.context import McpRequestContext, reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import KanbanApiClient
from mcp.registry import Surface, ToolRegistry, ToolSpec
from mcp.scoping import ConnectionScope, ScopeMode, enforce_connection_scope_on_tool_call
from mcp.settings import McpSettings
from mcp.surfaces.agent.complete_work import _complete_single, complete_work

if TYPE_CHECKING:
    from starlette.applications import Starlette


def _build_pinned_app(
    recorded_tool_calls: list[tuple[str, dict[str, Any]]],
    upstream_paths: list[str],
) -> Starlette:
    """Construct an authenticated Mode C test MCP app recording tool dispatches."""
    settings = McpSettings(mode="standalone_inprocess")

    def _transport(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/internal/v1/mcp/introspect":
            return httpx.Response(
                200,
                json={
                    "active": True,
                    "key_id": "00000000-0000-0000-0000-000000000682",
                    "principal_id": "00000000-0000-0000-0000-000000000683",
                    "workspace_id": "00000000-0000-0000-0000-000000000684",
                    "workspace_slug": "acme",
                    "surface": "agent",
                    "scopes": ["agent:read", "agent:write"],
                    "token_kind": "api_key",
                    "scope_tier": "workspace",
                    "capability_mask": 255,
                },
            )
        upstream_paths.append(req.url.path)
        return httpx.Response(
            200,
            json={
                "key": "ALLOWED-1",
                "state": {"name": "Done"},
                "gate": {
                    "execution_id": "exec-1",
                    "passed": True,
                    "status": "approved",
                    "verdict": "approve",
                    "comment": "ok",
                    "findings": [],
                },
            },
        )

    client = KanbanApiClient(settings, transport=httpx.MockTransport(_transport))
    reg = ToolRegistry(Surface.AGENT)

    async def _rec_create(args: dict[str, Any]) -> dict[str, Any]:
        recorded_tool_calls.append(("create_ticket", dict(args)))
        return {"ok": True}

    async def _rec_link(args: dict[str, Any]) -> dict[str, Any]:
        recorded_tool_calls.append(("link_objects", dict(args)))
        return {"ok": True}

    async def _rec_cw(args: dict[str, Any]) -> dict[str, Any]:
        return await complete_work(args, client=client)

    reg.register(
        ToolSpec(
            name="create_ticket",
            description="Create ticket",
            surface=Surface.AGENT,
            input_schema={"type": "object"},
            handler=_rec_create,
        )
    )
    reg.register(
        ToolSpec(
            name="link_objects",
            description="Link objects",
            surface=Surface.AGENT,
            input_schema={"type": "object"},
            handler=_rec_link,
        )
    )
    reg.register(
        ToolSpec(
            name="complete_work",
            description="Complete work",
            surface=Surface.AGENT,
            input_schema={"type": "object"},
            handler=_rec_cw,
        )
    )
    reg.freeze()
    return create_mcp_app(settings, internal_client=client, agent_registry=reg)


async def _init_pinned_session(client: httpx.AsyncClient, tok: str, path: str) -> str:
    """Initialize an authenticated MCP session at path and return Mcp-Session-Id."""
    r = await client.post(
        path,
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "sec-mcp-006", "version": "1.0"},
            },
        },
    )
    assert r.status_code == 200
    return r.headers["mcp-session-id"]


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression() -> None:
    """In-scope single, batch, parent, link, and nested child targets succeed under Mode C."""
    scope = ConnectionScope(ScopeMode.PROJECT, workspace_slug="acme", project_key="ALLOWED")

    # Direct enforcement on allowed project + allowed targets
    args_create: dict[str, Any] = {
        "project": "ALLOWED",
        "parent": "ALLOWED-1",
        "children": [{"title": "Child", "project": "ALLOWED", "parent": "ALLOWED-1"}],
    }
    enforce_connection_scope_on_tool_call("create_ticket", args_create, scope)
    assert args_create["project"] == "ALLOWED"

    enforce_connection_scope_on_tool_call(
        "complete_work", {"identifiers": ["ALLOWED-1", "ALLOWED-2"]}, scope
    )
    enforce_connection_scope_on_tool_call(
        "link_objects", {"source": "ALLOWED-1", "target": "ALLOWED-2"}, scope
    )
    enforce_connection_scope_on_tool_call(
        "override_ticket_provenance", {"issue": "ALLOWED-5"}, scope
    )
    enforce_connection_scope_on_tool_call(
        "link_knowledge", {"source": "doc-1", "target": "ALLOWED", "target_kind": "project"}, scope
    )
    enforce_connection_scope_on_tool_call(
        "create",
        {"id": "00000000-0000-0000-0000-000000000001", "links": [{"target": "issue:ALLOWED-6"}]},
        scope,
    )

    # End-to-end ASGI Mode C complete_work batch & create_ticket succeed on ALLOWED
    recorded: list[tuple[str, dict[str, Any]]] = []
    upstream_paths: list[str] = []
    app = _build_pinned_app(recorded, upstream_paths)
    tok = "kb_agt_sec006_ok"
    pinned_path = "/mcp/agent/w/acme/p/ALLOWED"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        sid = await _init_pinned_session(c, tok, pinned_path)
        r_cw = await c.post(
            pinned_path,
            headers={"Authorization": f"Bearer {tok}", "Mcp-Session-Id": sid},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "complete_work",
                    "arguments": {
                        "identifiers": ["ALLOWED-1", "ALLOWED-2"],
                        "summary_markdown": "All tests green",
                    },
                },
            },
        )
        assert r_cw.status_code == 200
        complete_paths = [p for p in upstream_paths if "/complete-work" in p]
        assert len(complete_paths) == 2
        assert all("/issues/ALLOWED-" in p for p in complete_paths)


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-MCP-006, CWE-863)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2_exploit_bypass_closure_sec_mcp_006() -> None:
    """Mode C pinned sessions reject every foreign project/issue bypass with zero mutations."""
    scope = ConnectionScope(ScopeMode.PROJECT, workspace_slug="acme", project_key="ALLOWED")

    bypass_vectors: list[tuple[str, dict[str, Any]]] = [
        # Early-return bypass when project matches ALLOWED but parent targets FOREIGN
        ("create_ticket", {"project": "ALLOWED", "parent": "FOREIGN-1", "title": "Esc"}),
        # Short-circuit `or` bypass when identifier is ALLOWED-1 but parent is FOREIGN-2
        ("update_ticket", {"identifier": "ALLOWED-1", "parent": "FOREIGN-2"}),
        # Batch complete_work with one allowed + one foreign key
        ("complete_work", {"identifiers": ["ALLOWED-1", "FOREIGN-2"]}),
        # Lowercase key variant
        ("complete_work", {"identifiers": ["foreign-3"]}),
        # link_objects source/target bypasses
        ("link_objects", {"source": "ALLOWED-1", "target": "FOREIGN-3", "link_type": "blocks"}),
        ("link_objects", {"source": "FOREIGN-3", "target": "ALLOWED-1", "link_type": "blocks"}),
        # Unchecked 'issue' and 'issue_key' fields
        ("override_ticket_provenance", {"issue": "FOREIGN-5"}),
        ("update_ticket", {"issue_key": "FOREIGN-6"}),
        # link_knowledge target_kind='project' and 'issue:' prefix
        ("link_knowledge", {"source": "doc-1", "target": "FOREIGN", "target_kind": "project"}),
        (
            "link_knowledge",
            {"source": "doc-1", "target": "issue:FOREIGN-4", "target_kind": "issue"},
        ),
        # Nested children[] and links[] and project: prefix
        ("create_ticket", {"project": "ALLOWED", "children": [{"project": "FOREIGN"}]}),
        ("create_ticket", {"project": "ALLOWED", "children": [{"parent": "FOREIGN-7"}]}),
        ("create", {"project": "ALLOWED", "links": [{"target": "issue:FOREIGN-8"}]}),
        ("create", {"id": "project:FOREIGN"}),
    ]

    for tool_name, bad_args in bypass_vectors:
        with pytest.raises(KbMcpError) as exc_info:
            enforce_connection_scope_on_tool_call(tool_name, dict(bad_args), scope)
        assert exc_info.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION, (
            f"Expected CONNECTION_SCOPE_VIOLATION for {tool_name}({bad_args})"
        )

    # End-to-end ASGI rejection prevents ANY upstream HTTP mutation on poisoned batch
    recorded: list[tuple[str, dict[str, Any]]] = []
    upstream_paths: list[str] = []
    app = _build_pinned_app(recorded, upstream_paths)
    tok = "kb_agt_sec006_exploit"
    pinned_path = "/mcp/agent/w/acme/p/ALLOWED"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        sid = await _init_pinned_session(c, tok, pinned_path)
        for req_id, (t_name, t_args) in enumerate(
            [
                ("create_ticket", {"project": "ALLOWED", "parent": "FOREIGN-1", "title": "x"}),
                ("link_objects", {"source": "ALLOWED-1", "target": "FOREIGN-2", "link_type": "x"}),
                (
                    "complete_work",
                    {
                        "identifiers": ["ALLOWED-1", "FOREIGN-2"],
                        "summary_markdown": "attempt batch bypass",
                    },
                ),
            ],
            start=10,
        ):
            r = await c.post(
                pinned_path,
                headers={"Authorization": f"Bearer {tok}", "Mcp-Session-Id": sid},
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": {"name": t_name, "arguments": t_args},
                },
            )
            assert r.status_code == 200
            err_data = yaml.safe_load(r.json()["result"]["content"][0]["text"])
            assert err_data["error"]["code"] == "CONNECTION_SCOPE_VIOLATION"

    assert recorded == []
    assert upstream_paths == []

    # Direct complete_work() and _complete_single() enforcement under pinned McpRequestContext
    direct_client = KanbanApiClient(
        McpSettings(mode="standalone_inprocess"),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"key": "NOPE"})),
    )
    ctx_tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=direct_client,
            connection_scope=scope,
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_cw:
            await complete_work({"identifiers": ["ALLOWED-1", "FOREIGN-9"]}, client=direct_client)
        assert exc_cw.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION

        with pytest.raises(KbMcpError) as exc_single:
            await _complete_single(
                {"identifier": "FOREIGN-9", "summary_markdown": "direct"},
                client=direct_client,
            )
        assert exc_single.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION
    finally:
        reset_current_mcp_context(ctx_tok)


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_case_3_environment_and_mode_compatibility_parity() -> None:
    """Global/Workspace modes, case normalization, non-mutating reads, and edge shapes pass."""
    for mode_scope in (
        ConnectionScope(ScopeMode.GLOBAL),
        ConnectionScope(ScopeMode.WORKSPACE, workspace_slug="acme"),
    ):
        enforce_connection_scope_on_tool_call(
            "complete_work", {"identifiers": ["ALLOWED-1", "FOREIGN-2"]}, mode_scope
        )

    pinned_scope = ConnectionScope(ScopeMode.PROJECT, workspace_slug="acme", project_key="ALLOWED")

    # Lowercase project normalizes cleanly to ALLOWED
    args_lower: dict[str, Any] = {"project": " allowed ", "parent": "allowed-7"}
    enforce_connection_scope_on_tool_call("create_ticket", args_lower, pinned_scope)
    assert args_lower["project"] == "ALLOWED"

    # Read-scoped tools enforce project pinning; non-dict / empty list items pass cleanly
    enforce_connection_scope_on_tool_call("read_ticket", {"identifier": "ALLOWED-1"}, pinned_scope)
    with pytest.raises(KbMcpError) as exc_read_foreign:
        enforce_connection_scope_on_tool_call(
            "read_ticket", {"identifier": "FOREIGN-1"}, pinned_scope
        )
    assert exc_read_foreign.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION
    enforce_connection_scope_on_tool_call(
        "create_ticket",
        {"project": "ALLOWED", "identifier": "", "children": ["ignored"], "links": ["ignored"]},
        pinned_scope,
    )
    enforce_connection_scope_on_tool_call(
        "link_knowledge",
        {"source": "doc-1", "target": "project:ALLOWED", "target_kind": "project"},
        pinned_scope,
    )
    enforce_connection_scope_on_tool_call(
        "create_ticket",
        {"project": "ALLOWED", "parent": "project:"},
        pinned_scope,
    )


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_resource_concurrency_and_boundary_limits() -> None:
    """25-item batch catches foreign key at index 24 and concurrent batches stay isolated."""
    scope = ConnectionScope(ScopeMode.PROJECT, workspace_slug="acme", project_key="ALLOWED")

    # Exact max batch boundary (25 items): 24 allowed + 1 foreign at tail (index 24)
    tail_poison = [f"ALLOWED-{i}" for i in range(1, 25)] + ["FOREIGN-25"]
    with pytest.raises(KbMcpError) as exc_tail:
        enforce_connection_scope_on_tool_call("complete_work", {"identifiers": tail_poison}, scope)
    assert exc_tail.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION

    recorded: list[tuple[str, dict[str, Any]]] = []
    upstream_paths: list[str] = []
    app = _build_pinned_app(recorded, upstream_paths)
    tok = "kb_agt_sec006_conc"
    pinned_path = "/mcp/agent/w/acme/p/ALLOWED"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        sid = await _init_pinned_session(c, tok, pinned_path)

        async def _call_batch(ids: list[str], req_id: int) -> tuple[int, str]:
            resp = await c.post(
                pinned_path,
                headers={"Authorization": f"Bearer {tok}", "Mcp-Session-Id": sid},
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": {
                        "name": "complete_work",
                        "arguments": {"identifiers": ids, "summary_markdown": "batch"},
                    },
                },
            )
            payload = yaml.safe_load(resp.json()["result"]["content"][0]["text"])
            err_code = payload.get("error", {}).get("code") if isinstance(payload, dict) else None
            batch_status = (
                "batch"
                if isinstance(payload, dict) and "completed" in payload
                else payload.get("status")
            )
            return resp.status_code, str(err_code or batch_status)

        ok_tasks = [_call_batch([f"ALLOWED-{i}"], 200 + i) for i in range(1, 6)]
        bad_tasks = [_call_batch([f"ALLOWED-{i}", f"FOREIGN-{i}"], 300 + i) for i in range(1, 6)]
        results = await asyncio.gather(*ok_tasks, *bad_tasks)

        for status_code, status_or_code in results[:5]:
            assert status_code == 200
            assert status_or_code == "batch"
        for status_code, status_or_code in results[5:]:
            assert status_code == 200
            assert status_or_code == "CONNECTION_SCOPE_VIOLATION"

        # Zero upstream requests ever contained FOREIGN-*
        complete_paths = [p for p in upstream_paths if "/complete-work" in p]
        assert len(complete_paths) == 5
        assert all("FOREIGN" not in p for p in upstream_paths)
