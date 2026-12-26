# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Feature unit tests for /mcp/agent tool: read_ticket (KB-P4-04)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock

import pytest
import yaml

from mcp.context import McpRequestContext, reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.lod import Lod
from mcp.registry import Surface
from mcp.surfaces.agent.read_ticket import (
    _compact_link_endpoint,
    _extract_assignee_name,
    _extract_labels,
    _extract_principal_name,
    _format_assignees,
    _format_children,
    _format_comment_author,
    _format_parent,
    _load_comments,
    _load_cycle_name,
    _load_links,
    _load_module_names,
    _load_workpad_markdown,
    _project_compact_link_entries,
    _validate_read_arguments,
    format_compact_comments,
    normalize_read_ticket_args,
    read_ticket,
)

if TYPE_CHECKING:
    from mcp.tests.agent.conftest import AgentTestEnv

pytestmark = pytest.mark.committed_db


async def _call_read_ticket(
    env: AgentTestEnv,
    arguments: dict[str, Any],
    *,
    subject_token: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Invoke read_ticket via JSON-RPC 2.0 tools/call."""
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
            "name": "read_ticket",
            "arguments": arguments,
        },
    }
    resp = await env.mcp_client.post("/mcp/agent", json=req_payload, headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["jsonrpc"] == "2.0"
    assert data["id"] == 1
    return cast("dict[str, Any]", data["result"])


def _assert_ticket_identity(parsed: dict[str, Any], key: str) -> None:
    assert parsed["key"] == key
    for removed in (
        "issue_key",
        "sequence_number",
        "stage",
        "workspace",
        "access",
        "access_manifest",
        "activity",
        "provenance",
        "comment_count",
        "comments_count",
    ):
        assert removed not in parsed


@pytest.mark.asyncio
async def test_case_1_positive_read_ticket_all_lods(agent_test_env: AgentTestEnv) -> None:
    """Case 1: read_ticket('KAN-142') projects unified 3-tier LOD fields."""
    env = agent_test_env

    # 1. Full LOD
    res_full = await _call_read_ticket(env, {"identifier": "KAN-142", "lod": "full"})
    assert res_full["isError"] is False
    content_full = res_full["content"][0]["text"]
    parsed_full = yaml.safe_load(content_full)

    _assert_ticket_identity(parsed_full, "KAN-142")
    assert parsed_full["summary"] == "Harden Multi-Card OIDC & LDAPS Auth Studio"
    assert parsed_full["state"] == "In Progress"
    assert parsed_full["priority"] == "urgent"
    assert parsed_full["assignees"] == ["@adam"]
    assert "# OIDC Architecture" in parsed_full["description_markdown"]
    assert "links" in parsed_full
    assert "comments" in parsed_full
    assert len(parsed_full["comments"]) == 1
    assert parsed_full["comments"][0]["ref"] == "#c1"
    assert parsed_full["comments"][0]["body"] == "Initial security audit comment for OIDC."
    assert "etag" in parsed_full
    assert len(parsed_full["etag"]) == 12

    # 2. Standard LOD
    res_std = await _call_read_ticket(env, {"identifier": "KAN-142", "lod": "standard"})
    assert res_std["isError"] is False
    content_std = res_std["content"][0]["text"]
    parsed_std = yaml.safe_load(content_std)

    _assert_ticket_identity(parsed_std, "KAN-142")
    assert parsed_std["summary"] == "Harden Multi-Card OIDC & LDAPS Auth Studio"
    assert parsed_std["state"] == "In Progress"
    assert parsed_std["priority"] == "urgent"
    assert parsed_std["assignees"] == ["@adam"]
    assert "# OIDC Architecture" in parsed_std["description_markdown"]
    assert "links" in parsed_std
    assert "etag" in parsed_std
    assert len(parsed_std["etag"]) == 12
    assert len(parsed_std["comments"]) == 1
    assert parsed_std["comments"][0]["ref"] == "#c1"

    # 3. Summary LOD
    res_sum = await _call_read_ticket(env, {"identifier": "KAN-142", "lod": "summary"})
    assert res_sum["isError"] is False
    content_sum = res_sum["content"][0]["text"]
    parsed_sum = yaml.safe_load(content_sum)

    _assert_ticket_identity(parsed_sum, "KAN-142")
    assert parsed_sum["summary"] == "Harden Multi-Card OIDC & LDAPS Auth Studio"
    assert parsed_sum["state"] == "In Progress"
    assert parsed_sum["priority"] == "urgent"
    assert parsed_sum["assignees"] == ["@adam"]
    assert "description_markdown" not in parsed_sum
    assert "links" not in parsed_sum
    assert "comments" not in parsed_sum
    assert "etag" not in parsed_sum


@pytest.mark.asyncio
async def test_case_2_rls_security_identical_404(agent_test_env: AgentTestEnv) -> None:
    """Case 2: RLS security: caller without access gets byte-identical 404."""
    env = agent_test_env

    # 1. Call unreadable SEC-1 under Adam
    res_sec = await _call_read_ticket(
        env,
        {"identifier": "SEC-1"},
        subject_token=env.token_adam,
    )
    assert res_sec["isError"] is True
    text_sec = res_sec["content"][0]["text"]

    # 2. Call non-existent KAN-99999 under Adam
    res_missing = await _call_read_ticket(
        env,
        {"identifier": "KAN-99999"},
        subject_token=env.token_adam,
    )
    assert res_missing["isError"] is True
    text_missing = res_missing["content"][0]["text"]

    # Byte-identical structure assertion (anti-enumeration: unauthorized and missing
    # must follow byte-identical error structure modulo identifier)
    assert text_sec.replace("SEC-1", "TARGET") == text_missing.replace("KAN-99999", "TARGET"), (
        "Anti-enumeration: unauthorized and missing must follow byte-identical error structure!"
    )
    parsed = yaml.safe_load(text_sec)
    assert parsed["error"]["code"] == "NOT_FOUND"
    assert parsed["error"]["message"] == "ticket not found"
    assert "hint" in parsed["error"]
    assert "fix_hint" not in parsed["error"]
    assert "cli_example" not in parsed["error"]


@pytest.mark.asyncio
async def test_case_3_boundary_validation_read_ticket(agent_test_env: AgentTestEnv) -> None:
    """Case 3: Boundary and input schema validation for read_ticket."""
    env = agent_test_env

    # 1. Missing identifier
    res_no_id = await _call_read_ticket(env, {})
    assert res_no_id["isError"] is True
    err1 = yaml.safe_load(res_no_id["content"][0]["text"])
    assert err1["error"]["code"] == "VALIDATION_FAILED"

    # 2. Unknown key
    res_unknown = await _call_read_ticket(env, {"identifier": "KAN-142", "extra": "invalid"})
    assert res_unknown["isError"] is True
    err2 = yaml.safe_load(res_unknown["content"][0]["text"])
    assert err2["error"]["code"] == "VALIDATION_FAILED"
    assert "Unknown parameter 'extra'" in err2["error"]["message"]

    # 3. Invalid lod
    res_bad_lod = await _call_read_ticket(env, {"identifier": "KAN-142", "lod": "super_full"})
    assert res_bad_lod["isError"] is True
    err3 = yaml.safe_load(res_bad_lod["content"][0]["text"])
    assert err3["error"]["code"] == "VALIDATION_FAILED"

    # 4. Conflicting identifier and ticket_id alias fails closed
    res_conflict = await _call_read_ticket(
        env,
        {"identifier": "KAN-142", "ticket_id": "KAN-143"},
    )
    assert res_conflict["isError"] is True
    err4 = yaml.safe_load(res_conflict["content"][0]["text"])
    assert err4["error"]["code"] == "VALIDATION_FAILED"


@pytest.mark.asyncio
async def test_case_5_read_ticket_help(agent_test_env: AgentTestEnv) -> None:
    """Case 5: read_ticket(identifier='help') returns JIT progressive disclosure help block."""
    env = agent_test_env

    res_help = await _call_read_ticket(env, {"identifier": "help"})
    assert res_help["isError"] is False
    text_help = res_help["content"][0]["text"]
    parsed_help = yaml.safe_load(text_help)

    assert parsed_help["tool"] == "read_ticket"
    assert "params" in parsed_help
    assert "identifier" in parsed_help["params"]
    assert "lod" in parsed_help["params"]


def test_read_ticket_formatting_helpers() -> None:
    """Verify assignee and parent formatting helpers."""
    # Assignees
    raw_assignees = [
        "@alice",
        {"kind": "free_text", "free_text": "External Contributor"},
        {"kind": "principal", "principal": {"handle": "bob"}},
        {"kind": "principal", "principal": {"handle": "@charlie"}},
        {"kind": "principal", "principal": {"display_name": "Dave Smith"}},
        {"kind": "principal", "principal": {"id": "11111111-1111-1111-1111-111111111111"}},
        {"handle": "eve"},
        {"handle": "@frank"},
    ]
    formatted = _format_assignees(raw_assignees)
    assert "@alice" in formatted
    assert "External Contributor" in formatted
    assert "@bob" in formatted
    assert "@charlie" in formatted
    assert "@davesmith" in formatted
    assert "11111111-1111-1111-1111-111111111111" in formatted
    assert "@eve" in formatted
    assert "@frank" in formatted

    # Parent
    assert _format_parent(None) is None
    assert _format_parent("PAR-1") == "PAR-1"
    assert _format_parent({"restricted": True}) == {
        "restricted": True,
        "label": "🔒 Restricted Parent Issue",
    }
    assert _format_parent({"key": "PAR-2", "summary": "Parent Issue"}) == "PAR-2"
    assert _format_parent({"summary": "Only Summary"}) == "Only Summary"


@pytest.mark.asyncio
async def test_read_ticket_additional_validations() -> None:
    """Verify extra boundary validation paths in read_ticket."""
    # Context None
    with pytest.raises(KbMcpError) as exc_ctx:
        await read_ticket({"identifier": "KAN-142"})
    assert exc_ctx.value.code == McpErrorCode.INTERNAL

    # Non-string identifier
    with pytest.raises(KbMcpError) as exc_non_str:
        _validate_read_arguments({"identifier": 12345})
    assert exc_non_str.value.code == McpErrorCode.VALIDATION_FAILED

    # Whitespace identifier
    with pytest.raises(KbMcpError) as exc_ws:
        _validate_read_arguments({"identifier": "   "})
    assert exc_ws.value.code == McpErrorCode.VALIDATION_FAILED

    # Overly long identifier
    with pytest.raises(KbMcpError) as exc_long:
        _validate_read_arguments({"identifier": "K" * 201})
    assert exc_long.value.code == McpErrorCode.VALIDATION_FAILED

    # Legacy normalization aliases
    norm_alias = normalize_read_ticket_args(
        {"ticket_id": "KAN-142", "lod": "low", "workspace": "ws", "comments_limit": 10}
    )
    assert norm_alias == {"identifier": "KAN-142", "lod": "summary"}

    with pytest.raises(KbMcpError) as exc_conflict:
        normalize_read_ticket_args({"identifier": "KAN-1", "ticket": "KAN-2"})
    assert exc_conflict.value.code == McpErrorCode.VALIDATION_FAILED


@pytest.mark.asyncio
async def test_read_ticket_legacy_aliases_accepted_silently(agent_test_env: AgentTestEnv) -> None:
    """Verify legacy ticket_id, lod='low', workspace, and comments_limit work silently."""
    env = agent_test_env
    res = await _call_read_ticket(
        env,
        {"ticket_id": "KAN-142", "lod": "low", "workspace": "kanban", "comments_limit": 0},
    )
    assert res["isError"] is False
    parsed = yaml.safe_load(res["content"][0]["text"])
    assert parsed["key"] == "KAN-142"
    assert "description_markdown" not in parsed
    assert "workspace" not in parsed


@pytest.mark.asyncio
async def test_read_ticket_links_projection_unit() -> None:
    """Verify _load_links omits empty links and projects compact outbound/inbound and truncated."""
    # 1. Empty outbound and inbound -> None
    mock_client = AsyncMock()
    mock_client.request.return_value = {"outbound": [], "inbound": [], "truncated": False}
    ctx = McpRequestContext(surface=Surface.AGENT, client=mock_client)
    res_none = await _load_links("KAN-1", ctx)
    assert res_none is None

    # 2. Populated links with truncated=True
    mock_client.request.return_value = {
        "outbound": [
            {
                "id": "link-1",
                "link_type": "BLOCKS",
                "target": {"id": "uuid-2", "key": "KAN-2", "summary": "Blockee", "type": "issue"},
            }
        ],
        "inbound": [
            {
                "id": "link-2",
                "link_type": "RELATES_TO",
                "source": {"id": "uuid-3", "key": "KAN-3", "summary": "Relater", "type": "issue"},
            }
        ],
        "truncated": True,
    }
    res_links = await _load_links("KAN-1", ctx)
    assert res_links is not None
    assert res_links["truncated"] is True
    assert res_links["outbound"] == [
        {"link_type": "BLOCKS", "target": {"key": "KAN-2", "summary": "Blockee"}}
    ]
    assert res_links["inbound"] == [
        {"link_type": "RELATES_TO", "source": {"key": "KAN-3", "summary": "Relater"}}
    ]

    # 3. Populated links with truncated=False -> truncated key omitted
    mock_client.request.return_value = {
        "outbound": [
            {
                "id": "link-1",
                "link_type": "BLOCKS",
                "target": {"key": "KAN-2"},
            }
        ],
        "inbound": [],
        "truncated": False,
    }
    res_links_notrunc = await _load_links("KAN-1", ctx)
    assert res_links_notrunc is not None
    assert "truncated" not in res_links_notrunc
    assert "inbound" not in res_links_notrunc
    assert res_links_notrunc["outbound"] == [{"link_type": "BLOCKS", "target": {"key": "KAN-2"}}]


@pytest.mark.asyncio
async def test_read_ticket_empty_links_omitted_standard(agent_test_env: AgentTestEnv) -> None:
    """Verify read_ticket with lod=standard omits links when empty and formats populated links."""
    env = agent_test_env

    # 1. KAN-3 has no links -> links omitted
    res = await _call_read_ticket(env, {"identifier": "KAN-3", "lod": "standard"})
    assert res["isError"] is False
    parsed = yaml.safe_load(res["content"][0]["text"])
    assert "links" not in parsed

    # 2. KAN-142 has links -> compact link entries without truncated=false
    res_142 = await _call_read_ticket(env, {"identifier": "KAN-142", "lod": "standard"})
    parsed_142 = yaml.safe_load(res_142["content"][0]["text"])
    assert "links" in parsed_142
    assert "outbound" in parsed_142["links"]
    assert "truncated" not in parsed_142["links"]
    assert parsed_142["links"]["outbound"][0]["link_type"] == "RELATES_TO"
    assert parsed_142["links"]["outbound"][0]["target"]["key"] == "KAN-150"


@pytest.mark.asyncio
async def test_read_ticket_standard_omits_access_and_workspace(
    agent_test_env: AgentTestEnv,
) -> None:
    """Verify read_ticket in standard LOD omits access, access_manifest, workspace, activity."""
    env = agent_test_env

    res = await _call_read_ticket(env, {"identifier": "KAN-142", "lod": "standard"})
    assert res["isError"] is False
    parsed = yaml.safe_load(res["content"][0]["text"])
    _assert_ticket_identity(parsed, "KAN-142")


@pytest.mark.asyncio
async def test_read_ticket_full_and_standard_compact_comments_and_workpad() -> None:
    """Verify #c1..#cN formatting, standard pinning + 3000-char cap, workpad, and hydration."""
    raw_comments = [
        {
            "id": f"00000000-0000-0000-0000-00000000000{i}",
            "author": {"handle": f"user{i}"},
            "created_at": f"2026-12-26T07:0{i}:00Z",
            "body_markdown": ("x" * 3500) if i in (1, 5) else f"Comment {i}",
            "permalink": f"/issues/KAN-1#c{i}",
            **({"parent_comment_id": "00000000-0000-0000-0000-000000000001"} if i == 2 else {}),
        }
        for i in range(1, 9)
    ]

    # Standard LOD: 8 comments -> #c1, omitted(+3), #c5..#c8; #c1/#c5 capped, #c8 untruncated
    std_comments = format_compact_comments(raw_comments, Lod.STANDARD)
    assert len(std_comments) == 6
    assert std_comments[0]["ref"] == "#c1"
    assert std_comments[0]["at"] == "2026-12-26 07:01"
    assert std_comments[0]["body"].endswith("... [truncated; pass lod='full']")
    assert len(std_comments[0]["body"]) == 3000 + len("... [truncated; pass lod='full']")
    assert "id" not in std_comments[0]
    assert "permalink" not in std_comments[0]
    assert std_comments[1] == {"omitted": "+3 middle comments; pass lod='full' for all"}
    assert [c["ref"] for c in std_comments[2:]] == ["#c5", "#c6", "#c7", "#c8"]
    assert std_comments[2]["body"].endswith("... [truncated; pass lod='full']")

    # Latest comment (#c8) untruncated even if >3000 chars
    raw_long_tail = [*raw_comments[:-1], {**raw_comments[-1], "body_markdown": "y" * 3500}]
    std_long_tail = format_compact_comments(raw_long_tail, Lod.STANDARD)
    assert std_long_tail[-1]["ref"] == "#c8"
    assert len(std_long_tail[-1]["body"]) == 3500

    # Full LOD: all 8 untruncated, threaded reply_to preserved
    full_comments = format_compact_comments(raw_comments, Lod.FULL)
    assert len(full_comments) == 8
    assert full_comments[1]["reply_to"] == "#c1"
    assert len(full_comments[0]["body"]) == 3500

    # <= 5 comments: never duplicate #c1
    std_small = format_compact_comments(raw_comments[:3], Lod.STANDARD)
    assert [c["ref"] for c in std_small] == ["#c1", "#c2", "#c3"]

    # Workpad, cycle, and module hydration + pagination
    mock_client = AsyncMock()
    ctx = McpRequestContext(surface=Surface.AGENT, client=mock_client)
    mock_client.request.side_effect = [
        {"id": None, "body_markdown": "ignored"},
        {"id": "wp-1", "workspace_id": "w1", "body_markdown": "   "},
        {
            "id": "wp-1",
            "workspace_id": "w1",
            "body_markdown": ("My secret sk-proj-" + "1234567890abcdef1234567890abcdef1234567890"),
        },
        {"name": "Sprint 42"},
        {"name": "Auth Module"},
        {"items": [raw_comments[0]], "next_cursor": "cur-2"},
        {"items": [raw_comments[1]], "next_cursor": None},
    ]
    assert await _load_workpad_markdown("KAN-1", ctx) is None
    assert await _load_workpad_markdown("KAN-1", ctx) is None
    wp = await _load_workpad_markdown("KAN-1", ctx)
    assert wp == "My secret [REDACTED:API_KEY]"
    assert await _load_cycle_name("11111111-1111-1111-1111-111111111111", ctx) == "Sprint 42"
    assert await _load_module_names(["22222222-2222-2222-2222-222222222222"], ctx) == [
        "Auth Module"
    ]
    paginated = await _load_comments("KAN-1", ctx)
    assert len(paginated) == 2


@pytest.mark.asyncio
async def test_read_ticket_free_text_secret_scrubbing(agent_test_env: AgentTestEnv) -> None:
    """Verify read_ticket output scrubs known secret patterns in description and comments."""
    env = agent_test_env

    # 1. Create issue with secret patterns in description
    pem_key = (
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEowIBAAKCAQEA0Y1234567890abcdefghijklmnopqrstuvwxyzABCDEFGHIJ\n"
        "KLMNOPQRSTUVWXYZ0123456789+/abcdefghijklmnopqrstuvwxyzABCDEFGHIJ\n"
        "-----END RSA PRIVATE KEY-----"
    )
    desc_with_secrets = (
        "# Secret Manifest\n\n"
        "Testing outbound redaction:\n"
        "- OpenAI: sk-proj-1234567890abcdef1234567890abcdef1234567890\n"
        "- GitHub: ghp_1234567890abcdefghijklmnopqrstuvwxyz12\n"
        "- AWS: AKIAIOSFODNN7EXAMPLE\n"
        "- Kanban agent: kb_agt_0123456789abcdef\n"
        f"- Private key:\n```\n{pem_key}\n```\n"
    )

    issue_res = await env.internal_client.request(
        "POST",
        "/api/v1/projects/KAN/issues",
        json_data={"summary": "Ticket with Secrets", "description_markdown": desc_with_secrets},
        subject_token=env.token_adam,
    )
    assert isinstance(issue_res, dict)
    issue_key = str(issue_res["key"])

    # 2. Add comment with secret patterns
    await env.internal_client.request(
        "POST",
        f"/api/v1/issues/{issue_key}/comments",
        json_data={
            "body_markdown": (
                "Comment secret: sk-proj-1234567890abcdef1234567890abcdef1234567890 "
                "and AKIAIOSFODNN7EXAMPLE"
            )
        },
        subject_token=env.token_adam,
        mcp_session_id="test-session-secret-scrub",
    )

    # 3. Call read_ticket via MCP with lod=full
    res = await _call_read_ticket(env, {"identifier": issue_key, "lod": "full"})
    assert res["isError"] is False
    yaml_text = res["content"][0]["text"]

    # 4. Verify raw secrets are absent and redacted placeholders appear in YAML output
    assert "sk-proj-1234567890" not in yaml_text
    assert "ghp_1234567890" not in yaml_text
    assert "AKIAIOSFODNN7EXAMPLE" not in yaml_text
    assert "kb_agt_0123456789" not in yaml_text
    assert "BEGIN RSA PRIVATE KEY" not in yaml_text

    assert "[REDACTED:API_KEY]" in yaml_text
    assert "[REDACTED:GITHUB_TOKEN]" in yaml_text
    assert "[REDACTED:AWS_ACCESS_KEY]" in yaml_text
    assert "[REDACTED:KANBAN_KEY]" in yaml_text
    assert "[REDACTED:PRIVATE_KEY]" in yaml_text

    # 5. Verify parsed structure also has scrubbed values
    parsed = yaml.safe_load(yaml_text)
    assert "[REDACTED:API_KEY]" in parsed["description_markdown"]
    assert len(parsed["comments"]) > 0
    assert "[REDACTED:API_KEY]" in parsed["comments"][0]["body"]


def test_read_ticket_unit_formatters() -> None:
    """Cover unit formatters and argument validations in read_ticket."""
    # 1. _validate_read_arguments
    with pytest.raises(KbMcpError) as exc_unk:
        _validate_read_arguments({"identifier": "KAN-1", "unknown_param": 123})
    assert exc_unk.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_no_id:
        _validate_read_arguments({})
    assert exc_no_id.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_lod:
        _validate_read_arguments({"identifier": "KAN-1", "lod": "invalid_lod"})
    assert exc_lod.value.code == McpErrorCode.VALIDATION_FAILED

    # 2. _extract_principal_name
    assert _extract_principal_name({}) is None
    assert _extract_principal_name({"handle": "bob"}) == "@bob"
    assert _extract_principal_name({"handle": "@bob"}) == "@bob"
    assert _extract_principal_name({"display_name": "Bob Smith"}) == "@bobsmith"
    assert _extract_principal_name({"id": "user-uuid"}) == "user-uuid"

    # 3. _extract_assignee_name
    assert _extract_assignee_name(12345) is None
    assert _extract_assignee_name({}) is None
    assert _extract_assignee_name({"kind": "free_text", "free_text": "contractor"}) == "contractor"
    assert _extract_assignee_name({"principal": {"handle": "alice"}}) == "@alice"
    assert _extract_assignee_name({"handle": "charlie"}) == "@charlie"

    # 4. _compact_link_endpoint
    assert _compact_link_endpoint("not-a-dict") == "not-a-dict"
    assert _compact_link_endpoint({"restricted": True, "label": "Secret"}) == {
        "restricted": True,
        "label": "Secret",
    }
    assert _compact_link_endpoint({"restricted": True}) == {
        "restricted": True,
        "label": "🔒 Restricted Object",
    }
    assert _compact_link_endpoint({"summary": "Feature"}) == {"summary": "Feature"}

    # 5. _project_compact_link_entries
    assert _project_compact_link_entries(
        ["not-a-dict", {"link_type": "RELATES_TO", "target": {"key": "KAN-2"}}], "target"
    ) == [{"link_type": "RELATES_TO", "target": {"key": "KAN-2"}}]

    # 6. _format_parent
    assert _format_parent(None) is None
    assert _format_parent("raw-str") == "raw-str"
    assert _format_parent({"summary": "Parent Issue"}) == "Parent Issue"
    assert _format_parent({"key": "KAN-10", "summary": "Parent Issue"}) == "KAN-10"

    # 7. _format_comment_author & format_compact_comments
    assert _format_comment_author("alice") == "@alice"
    assert _format_comment_author("@alice") == "@alice"
    assert _format_comment_author({"handle": "bob"}) == "@bob"
    assert _format_comment_author({"name": "charlie"}) == "@charlie"
    assert _format_comment_author({"id": "uuid-1"}) == "@uuid-1"

    c1 = format_compact_comments(
        [
            {
                "id": "c1",
                "author_id": "user-1",
                "body_markdown": "hello",
                "created_at": "2026-01-01T10:00:00Z",
            }
        ],
        Lod.STANDARD,
    )
    assert c1 == [{"ref": "#c1", "author": "@user-1", "at": "2026-01-01 10:00", "body": "hello"}]


@pytest.mark.asyncio
async def test_read_ticket_load_and_dispatch_branches() -> None:
    """Cover async loading and dispatch branches in read_ticket."""
    dummy_ctx_no_client = McpRequestContext(surface=Surface.AGENT, client=None)
    assert await _load_links("KAN-1", dummy_ctx_no_client) is None
    assert await _load_comments("KAN-1", dummy_ctx_no_client) == []
    assert await _load_workpad_markdown("KAN-1", dummy_ctx_no_client) is None

    mock_client = AsyncMock()
    dummy_ctx = McpRequestContext(surface=Surface.AGENT, client=mock_client)

    # Empty / non-dict responses
    mock_client.request.return_value = "not-a-dict"
    assert await _load_links("KAN-1", dummy_ctx) is None
    assert await _load_comments("KAN-1", dummy_ctx) == []
    assert await _load_workpad_markdown("KAN-1", dummy_ctx) is None

    # Raising KbMcpError
    mock_client.request.side_effect = KbMcpError(McpErrorCode.NOT_FOUND, "fail")
    assert await _load_links("KAN-1", dummy_ctx) is None
    assert await _load_comments("KAN-1", dummy_ctx) == []
    assert await _load_workpad_markdown("KAN-1", dummy_ctx) is None
    mock_client.request.side_effect = None

    # Truncated links
    mock_client.request.return_value = {
        "outbound": [{"link_type": "BLOCKS", "target": {"key": "KAN-3"}}],
        "inbound": [{"link_type": "BLOCKED_BY", "source": {"key": "KAN-1"}}],
        "truncated": True,
    }
    loaded_links = await _load_links("KAN-2", dummy_ctx)
    assert loaded_links is not None
    assert loaded_links.get("truncated") is True
    assert "outbound" in loaded_links
    assert "inbound" in loaded_links

    # read_ticket("help") and non-dict issue_data
    token = set_current_mcp_context(dummy_ctx)
    try:
        mock_client.request.return_value = {"tool": "read_ticket", "description": "help text"}
        help_res = await read_ticket({"identifier": "help"})
        assert help_res["tool"] == "read_ticket"

        mock_client.request.return_value = "not-a-dict"
        with pytest.raises(KbMcpError) as exc_int:
            await read_ticket({"identifier": "KAN-1"})
        assert exc_int.value.code == McpErrorCode.NOT_FOUND
    finally:
        reset_current_mcp_context(token)


@pytest.mark.asyncio
async def test_read_ticket_additional_coverage_boosters() -> None:
    """Exercise remaining helper branches and full coverage in read_ticket."""
    assert _extract_labels([{"name": "tag1"}, "tag2", None]) == ["tag1", "tag2"]
    assert _extract_labels(None) == []

    children = _format_children(
        [
            {"key": "KAN-10", "sequence_number": 10, "summary": "Sub 1", "state": "Todo"},
            {"key": "KAN-11", "summary": "Sub 2", "state": {"name": "Done"}},
            {"restricted": True, "key": "SEC-1", "summary": "Secret"},
            "not-a-dict",
        ]
    )
    assert children is not None
    assert len(children) == 3
    assert children[0] == {"key": "KAN-10", "summary": "Sub 1", "state": "Todo"}
    assert children[1] == {"key": "KAN-11", "summary": "Sub 2", "state": "Done"}
    assert children[2] == {"restricted": True, "label": "🔒 Restricted Child Issue"}
    assert _format_children(None) is None

    mock_client = AsyncMock()
    ctx = McpRequestContext(surface=Surface.AGENT, client=mock_client)
    token = set_current_mcp_context(ctx)
    try:
        mock_client.request.side_effect = [
            # issue GET
            {
                "key": "KAN-20",
                "sequence_number": 20,
                "summary": "Parent",
                "state": "Todo",
                "priority": "high",
                "labels": [{"name": "backend"}],
                "children": [{"key": "KAN-21", "summary": "Child", "state": "Todo"}],
            },
            # links
            None,
            # workpad
            None,
            # comments
            [],
        ]
        res = await read_ticket({"identifier": "KAN-20", "workspace": "test-ws", "lod": "full"})
        assert res["key"] == "KAN-20"
        assert "issue_key" not in res
        assert "sequence_number" not in res
        assert len(res["children"]) == 1
        assert res["children"][0] == {"key": "KAN-21", "summary": "Child", "state": "Todo"}

        # Error re-raise on non-404 KbMcpError in _fetch_issue_data
        mock_client.request.side_effect = KbMcpError(McpErrorCode.INTERNAL, "backend fail")
        with pytest.raises(KbMcpError) as exc_err:
            await read_ticket({"identifier": "KAN-20"})
        assert exc_err.value.code == McpErrorCode.INTERNAL
    finally:
        reset_current_mcp_context(token)


@pytest.mark.asyncio
async def test_read_ticket_kan879_hydration_and_edge_branches() -> None:
    """Cover cycle/module hydration, >4 links, deleted comments, and error branches."""
    # normalize_read_ticket_args matching aliases and ticket alias
    assert normalize_read_ticket_args({"identifier": "KAN-1", "ticket": " KAN-1 "}) == {
        "identifier": "KAN-1"
    }
    assert normalize_read_ticket_args({"ticket": "KAN-2"}) == {"identifier": "KAN-2"}

    # format_compact_comments edge cases: empty, deleted, non-str timestamp, missing author
    assert format_compact_comments([], Lod.STANDARD) == []
    edge_comments = format_compact_comments(
        [
            {"id": "1", "deleted": True, "body_markdown": None, "created_at": 123},
            {"id": "2", "body_markdown": 999, "created_at": "2026-12-26", "parent_comment_id": "x"},
        ],
        Lod.FULL,
    )
    assert edge_comments[0]["body"] == "[deleted]"
    assert edge_comments[0]["at"] == ""
    assert edge_comments[1]["at"] == "2026-12-26"
    assert "reply_to" not in edge_comments[1]

    # None client branches
    no_client_ctx = McpRequestContext(surface=Surface.AGENT, client=None)
    assert await _load_workpad_markdown("KAN-1", no_client_ctx) is None
    assert await _load_cycle_name("cid", no_client_ctx) is None
    assert await _load_module_names(["mid"], no_client_ctx) is None

    mock_client = AsyncMock()
    ctx = McpRequestContext(surface=Surface.AGENT, client=mock_client)

    # VALIDATION_FAILED propagation on subloaders
    mock_client.request.side_effect = KbMcpError(McpErrorCode.VALIDATION_FAILED, "bad")
    for coro in (
        _load_comments("KAN-1", ctx),
        _load_workpad_markdown("KAN-1", ctx),
        _load_cycle_name("cid", ctx),
        _load_module_names(["mid"], ctx),
    ):
        with pytest.raises(KbMcpError) as exc:
            await coro
        assert exc.value.code == McpErrorCode.VALIDATION_FAILED

    # StopAsyncIteration graceful degradation
    mock_client.request.side_effect = StopAsyncIteration
    assert await _load_comments("KAN-1", ctx) == []
    assert await _load_workpad_markdown("KAN-1", ctx) is None
    assert await _load_cycle_name("cid", ctx) is None
    assert await _load_module_names(["mid"], ctx) is None

    # End-to-end read_ticket with cycle_id, module_ids, and >4 links
    mock_client.request.side_effect = [
        {
            "key": "KAN-50",
            "summary": "Hydrated",
            "state": "Todo",
            "priority": "high",
            "cycle_id": "11111111-1111-1111-1111-111111111111",
            "module_ids": ["22222222-2222-2222-2222-222222222222"],
            "description_markdown": "Desc",
            "etag": "a" * 64,
        },
        {
            "outbound": [
                {"link_type": "BLOCKS", "target": {"key": f"KAN-{i}", "summary": f"Sum {i}"}}
                for i in range(1, 6)
            ],
            "inbound": [],
        },
        {"id": "wp-50", "body_markdown": "Workpad text"},
        {"items": [], "next_cursor": None},
        {"name": "Cycle 9"},
        {"name": "API"},
    ]
    token = set_current_mcp_context(ctx)
    try:
        res = await read_ticket({"identifier": "KAN-50", "lod": "standard"})
        assert res["cycle"] == "Cycle 9"
        assert res["modules"] == ["API"]
        assert res["workpad"] == "Workpad text"
        assert "summary" not in res["links"]["outbound"][0]["target"]
    finally:
        reset_current_mcp_context(token)

    # Additional branch coverage: _format_comment_author, _load_links StopAsync, hydration misses
    assert _format_comment_author("") == ""
    assert _format_comment_author("@") == ""
    assert _format_comment_author("11111111-1111-1111-1111-111111111111@acme.test") == ""
    assert _format_comment_author({}) == ""
    assert _format_comment_author({"handle": "   ", "display_name": "   "}) == ""
    assert _format_parent({"restricted": False}) is None

    mock_client.request.side_effect = StopAsyncIteration
    assert await _load_links("KAN-1", ctx) is None

    mock_client.request.side_effect = KbMcpError(McpErrorCode.NOT_FOUND, "missing")
    assert await _load_cycle_name("cid", ctx) is None
    assert await _load_module_names(["mid"], ctx) is None

    mock_client.request.side_effect = None
    mock_client.request.return_value = {"name": "   "}
    assert await _load_cycle_name("cid", ctx) is None
    assert await _load_module_names(["mid"], ctx) is None
