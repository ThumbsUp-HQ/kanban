# Copyright 2026 Kanban Platform Contributors
"""Test LOD projections and JIT progressive disclosure help (Test Case 5)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from mcp.app import create_mcp_app
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import WorkspaceHelpCache, build_help
from mcp.lod import (
    Lod,
    _compact_access_manifest,
    _extract_provenance,
    _format_provenance_handle,
    _hydrate_cycle_name,
    _hydrate_module_names,
    _project_child_issue,
    _project_links_field,
    _project_parent_ref,
    extract_issue_sequence,
    parse_lod,
    project_doc,
    project_entity,
    project_issue,
    short_etag,
)
from mcp.registry import Surface, ToolRegistry, ToolSpec, create_placeholder_tool
from mcp.settings import McpSettings
from mcp.surfaces.agent.read_ticket import _extract_principal_name, _format_comment_author
from mcp.yaml_out import dump_yaml


def test_parse_lod_valid_and_invalid() -> None:
    """Verify parse_lod handles valid values and rejects unknown strings with VALIDATION_FAILED."""
    assert parse_lod(None) == Lod.SUMMARY
    assert parse_lod(Lod.FULL) == Lod.FULL
    assert parse_lod("low") == Lod.SUMMARY
    assert parse_lod(" LOW ") == Lod.SUMMARY
    assert parse_lod("summary") == Lod.SUMMARY
    assert parse_lod("STANDARD") == Lod.STANDARD
    assert parse_lod("full") == Lod.FULL

    with pytest.raises(KbMcpError) as exc_info:
        parse_lod("huge")
    assert exc_info.value.code == McpErrorCode.VALIDATION_FAILED
    assert "Unknown lod 'huge'" in exc_info.value.message


def test_issue_summary_projection_keys() -> None:
    """Verify issue at summary has exactly the summary keys (minus empties)."""
    raw_issue = {
        "id": "11111111-1111-1111-1111-111111111111",
        "key": "KAN-142",
        "summary": "Fix connection timeout",
        "state": "In Progress",
        "priority": "urgent",
        "assignees": ["@adam", "@reviewer"],
        "gate": "approved",
        "description_markdown": "Full description with sensitive details",
        "labels": ["security"],
        "access_manifest": {"users": ["@adam"]},
        "custom_fields": {"risk": "low"},
        "comments": [{"id": 1, "body": "Comment"}],
    }

    summary = project_issue(raw_issue, Lod.SUMMARY)
    assert set(summary.keys()) == {
        "key",
        "summary",
        "state",
        "priority",
        "assignees",
    }
    assert summary["key"] == "KAN-142"
    assert "issue_key" not in summary
    assert "sequence_number" not in summary
    assert "description_markdown" not in summary
    assert "access_manifest" not in summary
    assert "gate" not in summary  # Gate omitted because not pending

    # Verify stage and workspace are stripped on summary/low
    raw_with_stage = {**raw_issue, "stage": "started", "workspace": "ws-1"}
    summary_low = project_issue(raw_with_stage, "low")
    assert "stage" not in summary_low
    assert "workspace" not in summary_low
    assert "description_markdown" not in summary_low


def test_issue_summary_gate_included_only_when_pending() -> None:
    """Verify pending gate is preserved in summary projection."""
    raw_pending = {
        "key": "KAN-143",
        "summary": "Deploy check",
        "state": "In Review",
        "priority": "high",
        "assignees": ["@qa"],
        "gate": "pending",
    }
    summary = project_issue(raw_pending, Lod.SUMMARY)
    assert summary["gate"] == "pending"

    raw_dict_pending = {
        "key": "KAN-144",
        "summary": "Deploy check 2",
        "gate": {"status": "pending", "agent": "reality-checker"},
    }
    summary2 = project_issue(raw_dict_pending, Lod.SUMMARY)
    assert summary2["gate"] == {"status": "pending", "agent": "reality-checker"}


def test_issue_standard_and_full_projections() -> None:
    """Verify standard and full projections include expected extended fields."""
    raw_issue = {
        "key": "KAN-142",
        "summary": "Fix connection timeout",
        "state": "In Progress",
        "priority": "urgent",
        "assignees": ["@adam"],
        "description_markdown": "# Detailed Markdown\nSteps to reproduce...",
        "labels": ["security", "auth"],
        "cycle": "Cycle 4",
        "modules": ["Backend"],
        "parent": "KAN-100",
        "start_date": "2026-11-01",
        "due_date": "2026-11-15",
        "links": {"outbound": [{"link_type": "RELATES_TO", "target": {"key": "KAN-99"}}]},
        "etag": '"ABCDEF1234567890abcdef1234567890abcdef1234567890abcdef1234567890"',
        "access": "Project + 2",
        "access_manifest": {"users": ["@adam"], "inherited_scope": "workspace"},
        "custom_fields": {"complexity": "high"},
        "latest_gate_verdict": {"verdict": "READY"},
        "comments": [{"ref": f"#c{i}", "body": f"c{i}"} for i in range(1, 11)],
        "activity": [{"seq": i} for i in range(60)],
        "workpad": "Active workpad notes",
        "created_by": "@adam",
        "original_created_by": "@creator",
        "creator_modified_by": None,
    }

    standard = project_issue(raw_issue, Lod.STANDARD)
    assert standard["key"] == "KAN-142"
    assert "issue_key" not in standard
    assert "sequence_number" not in standard
    assert standard["etag"] == "abcdef123456"
    assert "description_markdown" in standard
    assert "labels" in standard
    assert standard["cycle"] == "Cycle 4"
    assert standard["modules"] == ["Backend"]
    assert standard["workpad"] == "Active workpad notes"
    assert len(standard["comments"]) == 6  # #c1 + omitted + latest 4
    assert "access" not in standard
    assert "access_manifest" not in standard
    assert "custom_fields" not in standard
    assert "activity" not in standard
    assert "provenance" not in standard

    full = project_issue(raw_issue, Lod.FULL)
    assert full["key"] == "KAN-142"
    assert "issue_key" not in full
    assert "sequence_number" not in full
    assert full["etag"] == "abcdef123456"
    assert "access_manifest" not in full
    assert "activity" not in full
    assert "provenance" not in full
    assert "custom_fields" in full
    assert full["latest_gate_verdict"] == {"verdict": "READY"}
    assert len(full["comments"]) == 10  # All comments untruncated


def test_provenance_overridden_boundary_cases() -> None:
    """Verify provenance helper and that project_issue omits provenance."""
    raw_overridden_true = {
        "key": "KAN-1",
        "summary": "Overridden creator",
        "provenance": {
            "created_by": "adam",
            "original_created_by": "@bob",
            "overridden": True,
        },
    }
    assert _extract_provenance(raw_overridden_true) == {
        "created_by": "@adam",
        "original_created_by": "@bob",
        "overridden": True,
    }
    assert "provenance" not in project_issue(raw_overridden_true, Lod.FULL)

    raw_overridden_false = {
        "key": "KAN-2",
        "summary": "Normal creator",
        "provenance": {
            "created_by": "@carol",
            "original_created_by": "@carol",
            "overridden": False,
        },
    }
    prov_false = _extract_provenance(raw_overridden_false)
    assert prov_false == {"created_by": "@carol"}
    assert "original_created_by" not in prov_false
    assert "overridden" not in prov_false


def test_compact_access_manifest_unit() -> None:
    """Verify _compact_access_manifest strips internal UUIDs, zero counts, redundant keys."""
    raw_manifest = {
        "workspace_id": "018d-work-uuid",
        "project_id": "018d-proj-uuid",
        "canonical_key": "KAN-1",
        "object_type": "issue",
        "pill_label": "Project",
        "explicit_grant_count": 0,
        "redacted_count": 0,
        "caller_capabilities": ["read", "write"],
        "inherited_scope": {
            "workspace_id": "018d-work-uuid",
            "kind": "project",
            "scope_label": "Project Scope",
            "project_key": "KAN",
        },
        "users": [
            {
                "principal_id": "018d-user-uuid",
                "handle": "alice",
                "grant_source": "role",
                "capabilities": ["admin"],
            }
        ],
    }
    compact = _compact_access_manifest(raw_manifest)
    assert isinstance(compact, dict)
    assert compact["pill_label"] == "Project"
    assert "workspace_id" not in compact
    assert "project_id" not in compact
    assert "canonical_key" not in compact
    assert "object_type" not in compact
    assert "explicit_grant_count" not in compact
    assert "redacted_count" not in compact
    assert compact["caller_capabilities"] == ["read", "write"]
    assert compact["inherited_scope"] == {
        "kind": "project",
        "scope_label": "Project Scope",
        "project_key": "KAN",
    }
    assert compact["users"] == [
        {
            "handle": "@alice",
            "grant_source": "role",
            "capabilities": ["admin"],
        }
    ]


def test_doc_sticky_project_entity_projections() -> None:
    """Verify project_entity dispatches correctly across doc, sticky, project kinds."""
    raw_doc = {
        "id": "doc-1",
        "key": "DOC-1",
        "title": "Architecture Overview",
        "project": "KAN",
        "state": "published",
        "content_markdown": "# Spec",
        "access_manifest": {"scope": "public"},
    }
    doc_sum = project_entity("doc", raw_doc, Lod.SUMMARY)
    assert "content_markdown" not in doc_sum
    doc_full = project_entity("doc", raw_doc, Lod.FULL)
    assert "access_manifest" in doc_full

    raw_sticky = {
        "id": "st-1",
        "project": "KAN",
        "color": "yellow",
        "content": "Quick idea",
        "position": 1,
        "content_markdown": "Full idea",
    }
    sticky_sum = project_entity("sticky", raw_sticky, Lod.SUMMARY)
    assert "content_markdown" not in sticky_sum

    raw_project = {
        "id": "p-1",
        "key": "KAN",
        "name": "Kanban",
        "status": "active",
        "description": "Core tracker",
        "modules_enabled": True,
        "access_manifest": {"scope": "private"},
    }
    proj_sum = project_entity("project", raw_project, Lod.SUMMARY)
    assert "description" not in proj_sum
    proj_full = project_entity("project", raw_project, Lod.FULL)
    assert "access_manifest" in proj_full

    generic = project_entity("custom", {"id": "c-1", "secret": "hide"}, Lod.SUMMARY)
    assert generic == {"id": "c-1"}

    generic_full = project_entity("custom", {"id": "c-1", "secret": "show"}, Lod.FULL)
    assert generic_full == {"id": "c-1", "secret": "show"}

    issue_proj = project_entity("issue", {"key": "KAN-1", "summary": "One"}, Lod.SUMMARY)
    assert issue_proj == {
        "key": "KAN-1",
        "summary": "One",
    }


def test_issue_projections_edge_cases() -> None:
    """Verify edge branches in issue, doc, and sticky projections."""
    # Standard with pending gate
    std_gate = project_issue(
        {"key": "KAN-2", "summary": "Two", "gate": "pending", "description_markdown": "MD"},
        Lod.STANDARD,
    )
    assert std_gate["gate"] == "pending"

    # Full omits activity, provenance, and non-pending gate; preserves latest_gate_verdict
    full_issue = project_issue(
        {
            "key": "KAN-3",
            "summary": "Three",
            "activity": [{"seq": 1}],
            "provenance": {"source": "import"},
            "gate": "approved",
            "latest_gate_verdict": {"verdict": "READY"},
        },
        Lod.FULL,
    )
    assert "activity" not in full_issue
    assert "provenance" not in full_issue
    assert "gate" not in full_issue
    assert full_issue["latest_gate_verdict"] == {"verdict": "READY"}

    # Full with no provenance keys at all
    full_no_prov = project_issue(
        {"key": "KAN-4", "summary": "Four"},
        Lod.FULL,
    )
    assert "provenance" not in full_no_prov

    # Doc with list comments and non-list comments
    doc_with_comments = project_doc(
        {"id": "d-1", "key": "D-1", "comments": [{"id": i} for i in range(60)]},
        Lod.FULL,
    )
    assert len(doc_with_comments["comments"]) == 50

    doc_nonlist_comments = project_doc(
        {"id": "d-2", "key": "D-2", "comments": "none"},
        Lod.FULL,
    )
    assert doc_nonlist_comments["comments"] == "none"

    doc_std = project_doc({"id": "d-3", "key": "D-3", "content_markdown": "text"}, Lod.STANDARD)
    assert doc_std["content_markdown"] == "text"


@pytest.mark.asyncio
async def test_build_help_with_mock_client() -> None:
    """Verify build_help live client resolution query and error handling."""

    class MockClientSuccess:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        async def request(self, *args: object, **kwargs: object) -> dict[str, str]:
            self.calls.append({"args": args, "kwargs": kwargs})
            return {"key": "RESOLVED_KEY"}

    mock_client = MockClientSuccess()
    help_resolved = await build_help(
        "update_ticket",
        project="alias_name",
        client=mock_client,  # type: ignore[arg-type]
        subject_token="kb_usr_test",  # noqa: S106
        mcp_session_id="sess_123",
    )
    assert help_resolved["project"] == "RESOLVED_KEY"
    assert mock_client.calls[0]["kwargs"]["subject_token"] == "kb_usr_test"
    assert mock_client.calls[0]["kwargs"]["mcp_session_id"] == "sess_123"

    class MockClientFailure:
        async def request(self, *_args: object, **_kwargs: object) -> None:
            msg = "Network connection failed"
            raise RuntimeError(msg)

    help_failed = await build_help(
        "update_ticket",
        project="fallback_name",
        client=MockClientFailure(),  # type: ignore[arg-type]
    )
    assert help_failed["project"] == "fallback_name"


@pytest.mark.asyncio
async def test_build_help_with_live_project_metadata_success() -> None:
    """Verify build_help populates live states, priorities, labels, cycles on success."""

    class MockClientMetadata:
        async def request(
            self,
            _method: str,
            path: str,
            *_args: Any,  # noqa: ANN401
            **_kwargs: Any,  # noqa: ANN401
        ) -> Any:  # noqa: ANN401
            if path == "/api/v1/resolve":
                return {"key": "PROJ"}
            if path == "/api/v1/projects/PROJ":
                return {
                    "states": ["Open", "Closed"],
                    "priorities": ["urgent", "low"],
                    "labels": ["bug"],
                    "cycles": [{"name": "Cycle 1", "status": "active"}],
                    "modules": [{"name": "Mod1"}],
                    "modules_enabled": True,
                    "custom_fields": ["cf1"],
                    "agents": ["bot1"],
                }
            return {}

    help_doc = await build_help(
        "read_ticket",
        project="PROJ",
        client=MockClientMetadata(),  # type: ignore[arg-type]
    )
    assert help_doc["states"] == ["Open", "Closed"]
    assert help_doc["priorities"] == ["urgent", "low"]
    assert help_doc["labels"] == ["bug"]
    assert help_doc["cycles"] == [{"name": "Cycle 1", "status": "active"}]
    assert help_doc["modules"] == [{"name": "Mod1"}]
    assert help_doc["custom_fields"] == ["cf1"]
    assert help_doc["agents"] == ["bot1"]


@pytest.mark.asyncio
async def test_build_help_modules_disabled_omits_modules() -> None:
    """Verify JIT help for a project with modules disabled completely omits modules."""
    help_meta_enabled = {
        "modules_enabled": True,
        "modules": [{"name": "Core", "status": "active"}],
    }
    help_doc = await build_help("update_ticket", project="KAN", project_metadata=help_meta_enabled)
    assert "modules" in help_doc
    assert help_doc["tool"] == "update_ticket"
    assert help_doc["project"] == "KAN"

    help_meta_disabled = {
        "modules_enabled": False,
        "modules": [{"name": "Core", "status": "active"}],
    }
    help_doc_disabled = await build_help(
        "update_ticket", project="KAN", project_metadata=help_meta_disabled
    )
    assert "modules" not in help_doc_disabled


@pytest.mark.asyncio
async def test_build_help_yaml_rendering() -> None:
    """Verify help document renders into clean YAML matching specification sample."""
    help_doc = await build_help(
        "update_ticket",
        project="KAN",
        project_metadata={
            "states": ["Backlog", "Todo", "In Progress", "In Review", "Done", "Cancelled"],
            "priorities": ["urgent", "high", "medium", "low", "none"],
            "labels": ["security", "auth", "qa-needs-work"],
            "cycles": [{"name": "Cycle 4", "status": "active"}],
        },
        params_summary={"identifier": "KAN-142 | uuid", "description_mode": "append | replace"},
    )
    rendered = dump_yaml(help_doc)

    assert "tool: update_ticket" in rendered
    assert "project: KAN" in rendered
    assert "states: [Backlog, Todo, In Progress, In Review, Done, Cancelled]" in rendered
    assert "params: {identifier: KAN-142 | uuid, description_mode: append | replace}" in rendered


@pytest.mark.asyncio
async def test_mcp_transcript_help_and_ambiguity() -> None:
    """Capture MCP transcript showing ping_agent action=help and AMBIGUOUS_IDENTIFIER error."""
    test_reg = ToolRegistry(Surface.AGENT)
    test_reg.register(create_placeholder_tool(Surface.AGENT))

    async def _ambiguous_handler(_args: dict[str, Any]) -> dict[str, Any]:
        msg = "Reference 'bug' matched multiple candidates for kind 'label'"
        raise KbMcpError(
            McpErrorCode.AMBIGUOUS_IDENTIFIER,
            msg,
            hint="Specify exact UUID or qualified identifier",
            candidates=[{"key": "Bug", "title": "Bug"}, {"key": "bug", "title": "bug"}],
        )

    test_reg.register(
        ToolSpec(
            name="test_ambiguous_tool",
            description="Test ambiguity tool",
            surface=Surface.AGENT,
            input_schema={"type": "object"},
            handler=_ambiguous_handler,
        )
    )

    settings = McpSettings(mode="standalone_inprocess", auth_enabled=False)
    test_app = create_mcp_app(settings, agent_registry=test_reg)
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as mcp_client:
        # 1. Initialize
        init_resp = await mcp_client.post(
            "/mcp/agent",
            headers={"MCP-Protocol-Version": "2025-06-18"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test-client", "version": "1.0"},
                },
            },
        )
        assert init_resp.status_code == 200
        session_id = init_resp.headers.get("mcp-session-id")
        headers = {"MCP-Protocol-Version": "2025-06-18"}
        if session_id:
            headers["mcp-session-id"] = session_id

        # 2. Call ping_agent with action="help"
        resp_help = await mcp_client.post(
            "/mcp/agent",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "ping_agent",
                    "arguments": {"action": "help", "project": "KAN"},
                },
            },
        )
        assert resp_help.status_code == 200
        body_help = resp_help.json()
        assert body_help["result"]["isError"] is False
        assert "tool: ping_agent" in body_help["result"]["content"][0]["text"]

        # 3. Call test_ambiguous_tool -> AMBIGUOUS_IDENTIFIER error
        resp_amb = await mcp_client.post(
            "/mcp/agent",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "test_ambiguous_tool",
                    "arguments": {"action": "ambiguous"},
                },
            },
        )
        assert resp_amb.status_code == 200
        body_amb = resp_amb.json()
        assert body_amb["result"]["isError"] is True
        assert "AMBIGUOUS_IDENTIFIER" in body_amb["result"]["content"][0]["text"]


@pytest.mark.asyncio
async def test_internal_exception_non_disclosure() -> None:
    """Verify internal exception traceback and message are not disclosed to client (F2)."""
    test_reg = ToolRegistry(Surface.AGENT)

    async def _leaky_handler(_args: dict[str, Any]) -> dict[str, Any]:
        msg = "SELECT secret FROM x at /srv/app.py"
        raise RuntimeError(msg)

    test_reg.register(
        ToolSpec(
            name="test_leaky_tool",
            description="Tool that raises internal exception",
            surface=Surface.AGENT,
            input_schema={"type": "object"},
            handler=_leaky_handler,
        )
    )

    settings = McpSettings(mode="standalone_inprocess", auth_enabled=False)
    test_app = create_mcp_app(settings, agent_registry=test_reg)
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        init_resp = await client.post(
            "/mcp/agent",
            headers={"MCP-Protocol-Version": "2025-06-18"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1.0"},
                },
            },
        )
        session_id = init_resp.headers["mcp-session-id"]

        call_resp = await client.post(
            "/mcp/agent",
            headers={"MCP-Protocol-Version": "2025-06-18", "mcp-session-id": session_id},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "test_leaky_tool", "arguments": {}},
            },
        )
        assert call_resp.status_code == 200
        body = call_resp.json()
        assert body["result"]["isError"] is True
        error_text = body["result"]["content"][0]["text"]
        assert "Internal tool execution error" in error_text
        assert "SELECT" not in error_text
        assert "/srv/" not in error_text
        assert "RuntimeError" not in error_text
        assert "secret" not in error_text


@pytest.mark.asyncio
async def test_build_help_workflow_tools() -> None:
    """Verify build_help for transition_ticket and complete_work returns correct param defaults."""
    tt_help = await build_help("transition_ticket")
    assert tt_help["params"]["to_state"] == "str"
    assert "state" not in tt_help["params"]

    cw_help = await build_help("complete_work")
    assert cw_help["params"]["identifier"] == "KAN-142 | ['KAN-1', 'KAN-2']"
    assert cw_help["params"]["summary"] == "str (optional)"
    assert cw_help["params"]["verification_proof"] == "object (optional)"


@pytest.mark.asyncio
async def test_build_help_edge_cases() -> None:
    """Verify build_help branches for client=None, missing params, and metadata fallbacks."""
    # 1. Project specified with client=None
    h1 = await build_help("create_ticket", project="CUSTOM")
    assert h1["project"] == "CUSTOM"

    # 2. Tool without default params
    h2 = await build_help("nonexistent_tool_without_defaults")
    assert "params" not in h2

    # 3. _resolve_live_metadata with resolve returning dict without 'key' and non-dict fetch
    mock_client = MagicMock()
    mock_client.request = AsyncMock(
        side_effect=[
            {"no_key": 1},
            "not-a-dict",
        ]
    )
    h3 = await build_help("create_ticket", project="PRJ", client=mock_client)
    assert h3["project"] == "PRJ"


def test_extract_issue_sequence_and_child_framing() -> None:
    """Verify typed sequence extraction and child issue projection across all LOD tiers."""
    # 1. extract_issue_sequence variations
    assert extract_issue_sequence({"sequence_number": 404}) == 404
    assert extract_issue_sequence({"sequence_number": "404"}) == 404
    assert extract_issue_sequence({"sequence_id": 505}) == 505
    assert extract_issue_sequence({"sequence_id": "505"}) == 505
    assert extract_issue_sequence(key="KAN-404") == 404
    assert extract_issue_sequence(key="404") == 404
    assert extract_issue_sequence({"key": "KAN-404"}) == 404
    assert extract_issue_sequence({"issue_key": "KAN-404"}) == 404
    assert extract_issue_sequence({"key": "NONUMBER"}) == 0
    assert extract_issue_sequence(None, None) == 0

    # 2. project_issue with nested children
    parent_with_children = {
        "key": "KAN-100",
        "summary": "Parent Issue",
        "state": "In Progress",
        "priority": "high",
        "children": [
            {
                "key": "KAN-101",
                "summary": "Child One",
                "parent": "KAN-100",
            },
            {
                "issue_key": "KAN-102",
                "summary": "Child Two",
                "parent": "KAN-100",
            },
        ],
    }

    for tier in (Lod.SUMMARY, Lod.STANDARD, Lod.FULL):
        projected = project_issue(parent_with_children, tier)
        assert projected["key"] == "KAN-100"
        assert "issue_key" not in projected
        assert "sequence_number" not in projected

        children = projected.get("children", [])
        assert len(children) == 2
        assert children[0]["key"] == "KAN-101"
        assert "issue_key" not in children[0]
        assert "sequence_number" not in children[0]
        assert "parent" not in children[0]

        assert children[1]["key"] == "KAN-102"
        assert "issue_key" not in children[1]
        assert "sequence_number" not in children[1]
        assert "parent" not in children[1]


def test_lod_coverage_boosters() -> None:
    """Exercise remaining branches for sticky, project, and provenance formatting."""
    # Sticky standard and full
    raw_st = {"id": "s1", "project": "KAN", "color": "blue", "content": "hi", "position": 1}
    st_std = project_entity("sticky", raw_st, Lod.STANDARD)
    assert st_std["color"] == "blue"
    st_full = project_entity("sticky", raw_st, Lod.FULL)
    assert st_full["color"] == "blue"

    # Project standard and full
    raw_prj = {"id": "p1", "key": "P1", "name": "Prj", "status": "active"}
    prj_std = project_entity("project", raw_prj, Lod.STANDARD)
    assert prj_std["name"] == "Prj"
    prj_full = project_entity("project", raw_prj, Lod.FULL)
    assert prj_full["name"] == "Prj"

    # Issue with no key or issue_key
    raw_no_keys = {"summary": "no keys issue"}
    proj_no_keys = project_issue(raw_no_keys, Lod.SUMMARY)
    assert "key" not in proj_no_keys
    assert "issue_key" not in proj_no_keys

    # Issue with invalid sequence number
    assert extract_issue_sequence({"sequence_number": "not_int"}) == 0
    assert extract_issue_sequence({"sequence_id": "not_int"}) == 0

    # Provenance handle formatting
    assert _format_provenance_handle({"handle": "maya"}) == "@maya"
    assert _format_provenance_handle({"name": "alex"}) == "@alex"
    assert _format_provenance_handle({"id": 12345}) == "@12345"
    assert _format_provenance_handle({}) is None
    assert _format_provenance_handle("   ") is None

    # Provenance with string raw provenance and creator_modified_by
    prov_raw_str = _extract_provenance({"provenance": "raw_creator_str"})
    assert prov_raw_str == {"raw": "raw_creator_str"}

    prov_mod = _extract_provenance(
        {
            "provenance": {
                "created_by": "adam",
                "creator_modified_by": "lead",
                "source": "import_job",
            }
        }
    )
    assert prov_mod is not None
    assert prov_mod["creator_modified_by"] == "@lead"
    assert prov_mod["source"] == "import_job"


def test_workspace_help_cache_lru_ttl_and_isolation() -> None:
    """Verify WorkspaceHelpCache enforces TTL, LRU eviction, and deepcopy isolation."""
    now = [100.0]
    cache = WorkspaceHelpCache(max_entries=2, ttl_s=10.0, clock=lambda: now[0])

    k1 = cache.make_key("ws-a", "kan", "tok-1")
    k2 = cache.make_key("ws-a", "ops", "tok-1")
    k3 = cache.make_key("ws-a", "sec", "tok-1")

    cache.set(k1, {"project": "KAN", "states": ["Todo"]})
    got = cache.get(k1)
    assert got == {"project": "KAN", "states": ["Todo"]}
    assert got is not None
    got["states"].append("Mutated")
    assert cache.get(k1) == {"project": "KAN", "states": ["Todo"]}

    cache.set(k2, {"project": "OPS"})
    # Access k1 so k2 becomes LRU
    assert cache.get(k1) is not None
    cache.set(k3, {"project": "SEC"})
    assert cache.get(k2) is None
    assert cache.get(k1) is not None
    assert cache.get(k3) is not None

    # TTL expiration
    now[0] += 10.0
    assert cache.get(k1) is None


@pytest.mark.asyncio
async def test_build_help_workspace_overview_and_caching() -> None:
    """Verify build_help(project=None/'help') <=8 vs >8 projects, caching, and error bypass."""
    calls: list[str] = []

    class OverviewClient:
        def __init__(self, count: int) -> None:
            self.count = count

        async def request(
            self,
            _method: str,
            path: str,
            *,
            params: dict[str, str] | None = None,
            subject_token: str | None = None,
            mcp_session_id: str | None = None,
        ) -> Any:  # noqa: ANN401
            del params, subject_token, mcp_session_id
            calls.append(path)
            if path == "/api/v1/projects":
                return {
                    "items": [
                        {"identifier": f"P{i}", "name": f"Proj {i}"} for i in range(self.count)
                    ]
                }
            if path.endswith("/states"):
                return [{"name": "Backlog"}, {"name": "Done"}]
            if path.endswith("/priorities"):
                return [{"name": "urgent"}, {"name": "high"}, {"name": "medium"}]
            if path.endswith("/labels"):
                return [{"name": "bug"}] if path.startswith("/api/v1/projects/P0/") else []
            if path.endswith("/cycles"):
                return [{"name": "Cycle 1", "status": "active"}, {"name": "Old", "status": "done"}]
            return {}

    cache = WorkspaceHelpCache(max_entries=16, ttl_s=60.0)
    small_client = OverviewClient(2)

    h_small = await build_help(
        "create_ticket",
        project=None,
        client=small_client,  # type: ignore[arg-type]
        subject_token="tok-a",  # noqa: S106
        workspace_scope="ws1",
        cache=cache,
    )
    assert h_small["tool"] == "create_ticket"
    assert len(h_small["projects"]) == 2
    assert h_small["projects"][0]["states"] == ["Backlog", "Done"]
    assert h_small["projects"][0]["labels"] == ["bug"]
    assert h_small["projects"][0]["cycles"] == ["Cycle 1"]
    assert "labels" not in h_small["projects"][1]
    assert h_small["priorities"] == ["urgent", "high", "medium"]

    call_count_after_first = len(calls)
    h_cached = await build_help(
        "update_ticket",
        project="help",
        client=small_client,  # type: ignore[arg-type]
        subject_token="tok-a",  # noqa: S106
        workspace_scope="ws1",
        cache=cache,
        params_summary={"custom": "yes"},
    )
    assert len(calls) == call_count_after_first  # Served from cache!
    assert h_cached["tool"] == "update_ticket"
    assert h_cached["params"] == {"custom": "yes"}

    # subject_token=None bypasses shared cache
    await build_help(
        "create_ticket",
        project=None,
        client=small_client,  # type: ignore[arg-type]
        subject_token=None,
        workspace_scope="ws1",
        cache=cache,
    )
    assert len(calls) > call_count_after_first

    # > 8 projects returns compact project list + hint
    big_client = OverviewClient(10)
    h_big = await build_help(
        "search_tickets",
        project="help",
        client=big_client,  # type: ignore[arg-type]
        subject_token="tok-b",  # noqa: S106
        workspace_scope="ws1",
        cache=cache,
    )
    assert len(h_big["projects"]) == 10
    assert "states" not in h_big["projects"][0]
    assert h_big["hint"] == "Pass project='<KEY>' for states and labels"


@pytest.mark.asyncio
async def test_build_help_specific_project_multi_endpoint_and_no_error_cache() -> None:
    """Verify specific project fetches sub-endpoints concurrently and never caches errors."""

    class MultiEndpointClient:
        def __init__(
            self,
            *,
            fail_states: bool = False,
            modules_enabled: bool = True,
            cycles_enabled: bool = True,
        ) -> None:
            self.fail_states = fail_states
            self.modules_enabled = modules_enabled
            self.cycles_enabled = cycles_enabled
            self.calls: list[str] = []

        async def request(
            self,
            _method: str,
            path: str,
            *,
            params: dict[str, str] | None = None,
            subject_token: str | None = None,
            mcp_session_id: str | None = None,
        ) -> Any:  # noqa: ANN401
            del params, subject_token, mcp_session_id
            self.calls.append(path)
            if path == "/api/v1/projects/KAN/states" and self.fail_states:
                raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, "500 Internal Error")
            routes: dict[str, Any] = {
                "/api/v1/resolve": {"key": "KAN"},
                "/api/v1/projects/KAN": {
                    "key": "KAN",
                    "modules_enabled": self.modules_enabled,
                    "effective_features": {"cycles": self.cycles_enabled},
                },
                "/api/v1/projects/KAN/states": [{"name": "Todo"}, {"name": "In Progress"}],
                "/api/v1/projects/KAN/priorities": [{"name": "urgent"}, {"name": "low"}],
                "/api/v1/projects/KAN/labels": [],
                "/api/v1/projects/KAN/cycles": [{"name": "Cycle 4", "status": "active"}],
                "/api/v1/projects/KAN/modules": [{"name": "Core"}],
            }
            return routes.get(path, {})

    cache = WorkspaceHelpCache(max_entries=16, ttl_s=60.0)
    err_client = MultiEndpointClient(fail_states=True)
    h_err = await build_help(
        "create_ticket",
        project="KAN",
        client=err_client,  # type: ignore[arg-type]
        subject_token="tok-err",  # noqa: S106
        workspace_scope="ws1",
        cache=cache,
    )
    assert h_err["project"] == "KAN"
    # Error response must NOT be cached
    assert cache.get(cache.make_key("ws1", "KAN", "tok-err")) is None

    ok_client = MultiEndpointClient(fail_states=False, modules_enabled=False)
    h_ok = await build_help(
        "create_ticket",
        project="KAN",
        client=ok_client,  # type: ignore[arg-type]
        subject_token="tok-ok",  # noqa: S106
        workspace_scope="ws1",
        cache=cache,
    )
    assert h_ok["states"] == ["Todo", "In Progress"]
    assert h_ok["priorities"] == ["urgent", "low"]
    assert "labels" not in h_ok  # Empty array stripped
    assert "modules" not in h_ok  # modules_enabled=False
    assert h_ok["cycles"] == ["Cycle 4"]
    assert cache.get(cache.make_key("ws1", "KAN", "tok-ok")) is not None

    # cycles_enabled=False omits cycles
    no_cycles_client = MultiEndpointClient(
        fail_states=False, modules_enabled=False, cycles_enabled=False
    )
    h_no_cycles = await build_help(
        "create_ticket",
        project="KAN",
        client=no_cycles_client,  # type: ignore[arg-type]
        subject_token="tok-nocyc",  # noqa: S106
        workspace_scope="ws1",
        cache=cache,
    )
    assert "cycles" not in h_no_cycles


def test_read_ticket_canonical_handle_formatting() -> None:
    """Verify read_ticket principal and comment-author helpers never emit @@ or @<uuid>."""
    uid = "11111111-2222-3333-4444-555555555555"
    assert _extract_principal_name({"handle": "@@alice"}) == "@alice"
    assert _extract_principal_name({"handle": "alice"}) == "@alice"
    assert _extract_principal_name({"handle": None, "display_name": "Bob Ross"}) == "@bobross"
    assert _extract_principal_name({"id": uid}) == uid

    assert _format_comment_author({"handle": "@@alice"}) == "@alice"
    assert _format_comment_author({"id": uid}) == uid
    assert _format_comment_author(uid) == uid
    assert _format_comment_author("@@bob") == "@bob"
    assert _format_comment_author("alice@acme.test") == "@alice"


def test_lod_kan879_projection_and_security_branches() -> None:
    """Cover short_etag, restricted masking, >4 links, and cycle/module UUID suppression."""
    assert short_etag(None) == ""
    assert short_etag("   ") == ""
    assert short_etag('"AABBCCDD1122334455"') == "aabbccdd1122"

    assert _project_child_issue(
        {"restricted": True, "id": "u1", "key": "SEC-1", "summary": "Secret"}
    ) == {"restricted": True, "label": "🔒 Restricted Child Issue"}
    assert _project_child_issue({"key": "KAN-2", "state": {"name": "Done"}}) == {
        "key": "KAN-2",
        "state": "Done",
    }

    assert _project_parent_ref("") is None
    assert _project_parent_ref({"restricted": True, "key": "SEC-1"}) == {
        "restricted": True,
        "label": "🔒 Restricted Parent Issue",
    }
    assert _project_parent_ref({"key": "KAN-10"}) == "KAN-10"

    assert _project_links_field("not-dict") is None
    assert _project_links_field({"outbound": [], "inbound": []}) is None
    many_links = {
        "outbound": [
            "bad-item",
            *[
                {"link_type": "BLOCKS", "target": {"key": f"KAN-{i}", "summary": f"S{i}"}}
                for i in range(1, 5)
            ],
        ],
        "inbound": [
            "bad-item",
            {"link_type": "RELATES_TO", "source": {"restricted": True, "key": "SEC-9"}},
            {"link_type": "RELATES_TO", "source": "raw-src"},
        ],
        "truncated": True,
    }
    proj_links = _project_links_field(many_links)
    assert proj_links is not None
    assert proj_links["truncated"] is True
    assert "summary" not in proj_links["outbound"][0]["target"]
    assert proj_links["inbound"][0]["source"] == {
        "restricted": True,
        "label": "🔒 Restricted Object",
    }

    uid = "11111111-1111-1111-1111-111111111111"
    assert _hydrate_cycle_name(uid) is None
    assert _hydrate_cycle_name({"name": "Sprint 5"}) == "Sprint 5"
    assert _hydrate_cycle_name({"name": uid}) is None
    assert _hydrate_module_names("bad") is None
    assert _hydrate_module_names([uid, {"name": "Core"}, {"name": uid}]) == ["Core"]
    assert _project_links_field({"outbound": "bad", "inbound": "bad"}) is None
    assert _project_links_field({"outbound": [{"link_type": "BLOCKS"}]}) == {
        "outbound": [{"link_type": "BLOCKS"}]
    }
    assert _project_links_field({"inbound": [{"link_type": "BLOCKS"}]}) == {
        "inbound": [{"link_type": "BLOCKS"}]
    }
    assert _project_parent_ref({"restricted": False}) is None
    assert _project_child_issue({"key": "KAN-3", "summary": None, "state": None}) == {
        "key": "KAN-3",
        "summary": "",
        "state": "",
    }
    std_dates = project_issue(
        {
            "key": "KAN-4",
            "summary": "Dates",
            "start_date": "2026-12-01",
            "due_date": "2026-12-31",
            "workpad": "   ",
        },
        Lod.STANDARD,
    )
    assert std_dates["start_date"] == "2026-12-01"
    assert std_dates["due_date"] == "2026-12-31"
    assert "workpad" not in std_dates

    # Cover remaining _compact_access_manifest and _extract_provenance branches
    assert _compact_access_manifest("not-a-dict") == "not-a-dict"
    assert _compact_access_manifest(
        {
            "explicit_grant_count": 2,
            "redacted_count": 1,
            "inherited_scope": "workspace",
            "users": [
                "not-dict",
                {"handle": "alice", "grant_source": "direct", "capabilities": ["read"]},
                {},
            ],
            "caller_capabilities": ["read"],
            "scope": "project",
        }
    ) == {
        "explicit_grant_count": 2,
        "redacted_count": 1,
        "inherited_scope": "workspace",
        "users": [{"handle": "@alice", "grant_source": "direct", "capabilities": ["read"]}],
        "caller_capabilities": ["read"],
        "scope": "project",
    }
    assert _extract_provenance({"provenance": None}) is None
    assert _extract_provenance({"provenance": {}}) is None
    assert (
        _extract_provenance({"provenance": {"created_by": "   ", "creator_modified_by": "   "}})
        is None
    )
