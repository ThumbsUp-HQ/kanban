# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardening regression tests for MCP scoping, Query DSL, CAS update, JWKS, and sandbox client."""

from __future__ import annotations

import asyncio
import tempfile
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from kanban.sandbox.probe import SandboxUnavailableError
from kanban.sandbox.remote_client import (
    MAX_CLIENT_TIMEOUT_MS,
    MAX_TIER_B_TIMEOUT_MS,
    RemoteSandboxTierBRunner,
)
from kanban.security.lemmas.primitives import CredentialBoundary
from mcp.auth import McpAuthContext
from mcp.context import McpRequestContext, reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.jwks_cache import MAX_CACHED_KEYS, REFRESH_COOLDOWN_S, JwksKeyCache
from mcp.lod import Lod, parse_lod, short_etag, verify_short_or_full_etag
from mcp.query_dsl import (
    MAX_SURROGATE_DEPTH,
    MAX_SURROGATE_NODES,
    assert_no_surrogates,
    normalize_search_tickets_args,
    parse_search_query_dsl,
)
from mcp.registry import Surface
from mcp.scoping import (
    ConnectionScope,
    ScopeMode,
    enforce_connection_scope_on_tool_call,
    enforce_credential_boundary_on_tool_call,
    intersect_key_and_connection_scope,
    parse_connection_scope,
)
from mcp.surfaces.agent.update_ticket import update_ticket

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


# ---------------------------------------------------------------------------
# 1. mcp/scoping.py: workspace UUID/slug & CredentialBoundary targets
# ---------------------------------------------------------------------------


def test_pinned_scope_blocks_foreign_workspace_uuid_and_slug_in_dsl() -> None:
    """_validate_search_tickets_pinned_scope blocks foreign workspace UUIDs and slugs."""
    ws_uuid = str(uuid.uuid4())
    other_ws_uuid = str(uuid.uuid4())
    proj_uuid = str(uuid.uuid4())
    other_proj_uuid = str(uuid.uuid4())

    scope = ConnectionScope(
        mode=ScopeMode.PROJECT,
        workspace_slug="acme",
        project_key="KAN",
        workspace_id=ws_uuid,
        project_id=proj_uuid,
    )

    # Matching workspace slug, workspace UUID, project key, and project UUID succeed
    enforce_connection_scope_on_tool_call(
        "search_tickets",
        {"query": f"workspace:{ws_uuid} project:{proj_uuid} parent:KAN-1"},
        scope,
    )

    # Foreign workspace UUID, foreign workspace slug, and foreign project UUID fail closed
    for bad_q in (
        f"workspace:{other_ws_uuid}",
        "workspace:evil-ws",
        f"project:{other_proj_uuid}",
        f"p:{other_ws_uuid}/KAN",
    ):
        with pytest.raises(KbMcpError) as exc:
            enforce_connection_scope_on_tool_call("search_tickets", {"query": bad_q}, scope)
        assert exc.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION

    # Project-pinned scope without workspace_slug still rejects explicit workspace:slug
    no_ws_slug_scope = ConnectionScope(mode=ScopeMode.PROJECT, project_key="KAN")
    with pytest.raises(KbMcpError) as exc_no_ws:
        enforce_connection_scope_on_tool_call(
            "search_tickets", {"query": "workspace:any-ws"}, no_ws_slug_scope
        )
    assert exc_no_ws.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION


def test_validate_boundary_workspace_blocks_slug_bypass_on_global_or_unmatched_ctx() -> None:
    """_validate_boundary_workspace fails closed on /w/<slug> when UUID cannot be verified."""
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()

    # Global-tier token carrying a workspace_allowlist cannot bypass via /w/<slug>
    global_bounded_ctx = McpAuthContext(
        token="kb_agt_test",  # noqa: S106
        token_sha256=b"sha",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        scope_tier="global",
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            workspace_allowlist=frozenset({ws_a}),
        ),
    )
    for bad_scope in (
        ConnectionScope(ScopeMode.WORKSPACE, workspace_slug="evil-slug"),
        ConnectionScope(ScopeMode.WORKSPACE, workspace_slug=str(ws_b)),
        ConnectionScope(ScopeMode.PROJECT, workspace_slug="evil-slug", project_key="KAN"),
        ConnectionScope(
            ScopeMode.PROJECT,
            workspace_slug=str(ws_b),
            workspace_id=str(ws_a),
            project_key="KAN",
        ),
        ConnectionScope(
            ScopeMode.PROJECT,
            workspace_slug="evil-slug",
            workspace_id=str(ws_a),
            project_key="KAN",
        ),
        ConnectionScope(
            ScopeMode.WORKSPACE,
            workspace_slug="evil-slug",
            workspace_id=str(ws_a),
        ),
    ):
        with pytest.raises(KbMcpError) as exc:
            intersect_key_and_connection_scope(global_bounded_ctx, bad_scope)
        assert exc.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    # Matching workspace slug with verified auth_ctx.workspace_id succeeds
    matched_ctx = McpAuthContext(
        token="kb_agt_test",  # noqa: S106
        token_sha256=b"sha",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        workspace_id=str(ws_a),
        workspace_slug="acme",
        scope_tier="workspace",
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            workspace_allowlist=frozenset({ws_a}),
        ),
    )
    ok = intersect_key_and_connection_scope(
        matched_ctx, ConnectionScope(ScopeMode.WORKSPACE, workspace_slug="acme")
    )
    assert ok.workspace_slug == "acme"
    assert ok.workspace_id == str(ws_a)


def test_check_boundary_allowlists_workspace_slug_and_dsl_bypasses() -> None:
    """_check_boundary_allowlists rejects workspace slugs and DSL workspace: targets."""
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    boundary = CredentialBoundary(
        scope_tier="workspace",
        surface="agent",
        workspace_allowlist=frozenset({ws_a}),
    )

    # Allowed UUID passes
    enforce_credential_boundary_on_tool_call("search_tickets", {"workspace": str(ws_a)}, boundary)

    # Foreign slug, foreign UUID, and DSL workspace: (even alongside valid top-level workspace) fail
    for args in (
        {"workspace": "evil-slug"},
        {"workspace_id": "evil-slug"},
        {"workspace_id": str(ws_b)},
        {"query": "workspace:evil-slug"},
        {"query": f"workspace:{ws_b}"},
        {"workspace": str(ws_a), "query": "workspace:evil-slug"},
        {"query": "p:evil-slug/KAN"},
    ):
        with pytest.raises(KbMcpError) as exc:
            enforce_credential_boundary_on_tool_call("search_tickets", args, boundary)
        assert exc.value.code == McpErrorCode.KEY_SCOPE_VIOLATION


def test_credential_boundary_project_allowlist_nested_and_prefixed_targets() -> None:
    """CredentialBoundary enforces project allowlists across source/target/links/children."""
    proj_a = uuid.uuid4()
    proj_foreign = uuid.uuid4()
    boundary = CredentialBoundary(
        scope_tier="project",
        surface="agent",
        project_allowlist=frozenset({proj_a}),
        project_key_allowlist=frozenset({"ALLOWED"}),
    )

    # Allowed targets pass
    enforce_credential_boundary_on_tool_call(
        "link_objects",
        {"source": "ALLOWED-1", "target": "issue:ALLOWED-2"},
        boundary,
    )
    enforce_credential_boundary_on_tool_call(
        "create_ticket",
        {
            "project": "ALLOWED",
            "links": [{"target": "ALLOWED-3"}],
            "children": [{"summary": "c1", "parent": "ALLOWED-1"}],
        },
        boundary,
    )
    # link_knowledge.source is a doc slug like 'doc-1' and must remain exempt
    enforce_credential_boundary_on_tool_call(
        "link_knowledge",
        {"source": "doc-1", "target": "ALLOWED-5", "target_kind": "issue"},
        boundary,
    )
    enforce_credential_boundary_on_tool_call(
        "link_knowledge",
        {"source": "doc-1", "target": "project:ALLOWED", "target_kind": "project"},
        boundary,
    )

    # Foreign targets across all newly covered fields and prefixes must fail closed
    forbidden_cases: list[tuple[str, dict[str, Any]]] = [
        ("link_objects", {"source": "FOREIGN-1", "target": "ALLOWED-2"}),
        ("link_objects", {"source": "ALLOWED-1", "target": "FOREIGN-2"}),
        ("read_ticket", {"issue": "FOREIGN-3"}),
        ("read_ticket", {"issue_key": "FOREIGN-4"}),
        ("read_ticket", {"identifier": "issue:FOREIGN-5"}),
        ("create_ticket", {"parent": "project:FOREIGN"}),
        ("create_ticket", {"parent": f"project:{proj_foreign}"}),
        ("create_ticket", {"project": "ALLOWED", "links": [{"target": "FOREIGN-6"}]}),
        ("create_ticket", {"project": "ALLOWED", "links": [{"target": "issue:FOREIGN-7"}]}),
        (
            "create_ticket",
            {"project": "ALLOWED", "children": [{"summary": "x", "project": "FOREIGN"}]},
        ),
        (
            "create_ticket",
            {"project": "ALLOWED", "children": [{"summary": "x", "parent": "FOREIGN-8"}]},
        ),
        (
            "create_ticket",
            {
                "project": "ALLOWED",
                "children": [{"summary": "x", "links": [{"target": "FOREIGN-9"}]}],
            },
        ),
        ("link_knowledge", {"source": "doc-1", "target": "FOREIGN", "target_kind": "project"}),
        (
            "link_knowledge",
            {"source": "doc-1", "target": "project:FOREIGN", "target_kind": "project"},
        ),
        ("search_tickets", {"query": "parent:issue:FOREIGN-10"}),
        ("search_tickets", {"query": "parent:project:FOREIGN"}),
    ]
    for tool_name, bad_args in forbidden_cases:
        with pytest.raises(KbMcpError) as exc:
            enforce_credential_boundary_on_tool_call(tool_name, bad_args, boundary)
        assert exc.value.code == McpErrorCode.KEY_SCOPE_VIOLATION, (tool_name, bad_args)


# ---------------------------------------------------------------------------
# 2. mcp/query_dsl.py + mcp/lod.py: depth bounds, conflicts, parent, controls
# ---------------------------------------------------------------------------


def test_assert_no_surrogates_depth_bound_and_lod_controls() -> None:
    """assert_no_surrogates bounds recursion depth and lod rejects control chars."""
    # Just within depth limit passes
    ok_nested: Any = "clean"
    for _ in range(MAX_SURROGATE_DEPTH):
        ok_nested = [ok_nested]
    assert_no_surrogates(ok_nested)

    # Exceeding MAX_SURROGATE_DEPTH fails closed with VALIDATION_FAILED (no RecursionError)
    too_deep: Any = "leaf"
    for _ in range(MAX_SURROGATE_DEPTH + 2):
        too_deep = [too_deep]
    with pytest.raises(KbMcpError) as exc_depth:
        assert_no_surrogates(too_deep)
    assert exc_depth.value.code == McpErrorCode.VALIDATION_FAILED
    assert "Nesting depth" in exc_depth.value.message

    # Dict depth is also bounded
    deep_dict: Any = "leaf"
    for _ in range(MAX_SURROGATE_DEPTH + 2):
        deep_dict = {"k": deep_dict}
    with pytest.raises(KbMcpError) as exc_dd:
        assert_no_surrogates(deep_dict)
    assert exc_dd.value.code == McpErrorCode.VALIDATION_FAILED

    # lod.parse_lod rejects control chars and surrogates; short_etag strips W/ and rejects controls
    for bad_lod in ("summary\x00", "full\n", "low\x85", "summary\ud800"):
        with pytest.raises(KbMcpError) as exc_lod:
            parse_lod(bad_lod)
        assert exc_lod.value.code == McpErrorCode.VALIDATION_FAILED
    assert parse_lod("STANDARD") == Lod.STANDARD
    assert short_etag('W/"AABBCCDD11223344"') == "aabbccdd1122"
    assert short_etag("aabbccdd1122\x00") == ""


def test_query_dsl_conflicting_ws_project_repeated_parent_and_controls() -> None:
    """Reject conflicting workspace+project, repeated parent:, and control chars."""
    # Conflicting workspace and project="ws-b/KEY"
    with pytest.raises(KbMcpError) as exc_ws:
        normalize_search_tickets_args({"workspace": "ws-a", "project": "ws-b/KEY"})
    assert exc_ws.value.code == McpErrorCode.VALIDATION_FAILED

    # Matching workspace and project="ws-a/KEY" succeeds
    norm_ok = normalize_search_tickets_args({"workspace": "ws-a", "project": "ws-a/KEY"})
    assert norm_ok["query"] == "project:ws-a/KEY"

    # Repeated or conflicting parent: qualifiers rejected
    for bad_parent_q in ("parent:KAN-1 parent:KAN-2", "parent:KAN-1 parent:KAN-1"):
        with pytest.raises(KbMcpError) as exc_par:
            parse_search_query_dsl(bad_parent_q)
        assert exc_par.value.code == McpErrorCode.VALIDATION_FAILED

    # Control characters (ASCII & C1) rejected in legacy scalar and list fields
    for bad_args in (
        {"cursor": "abc\ndef"},
        {"cursor": "abc\x00def"},
        {"cursor": "abc\x85def"},
        {"workspace": "ws\x01"},
        {"project": "KAN\n"},
        {"cycle": "sprint\x7f"},
        {"states": ["Todo\x00"]},
        {"labels": ["bug\x90"]},
    ):
        with pytest.raises(KbMcpError) as exc_ctrl:
            normalize_search_tickets_args(bad_args)
        assert exc_ctrl.value.code == McpErrorCode.VALIDATION_FAILED

    # Non-whitespace ASCII/C1/DEL control chars inside query fail closed in parser & normalizer
    for bad_q in ("auth\x00token", "auth\x85token", "auth\x01token", "auth\x7ftoken"):
        with pytest.raises(KbMcpError) as exc_q_ctrl:
            parse_search_query_dsl(bad_q)
        assert exc_q_ctrl.value.code == McpErrorCode.VALIDATION_FAILED
        with pytest.raises(KbMcpError) as exc_n_ctrl:
            normalize_search_tickets_args({"query": bad_q})
        assert exc_n_ctrl.value.code == McpErrorCode.VALIDATION_FAILED

    # Standard whitespace (\t, \n, \r) remains allowed
    ast_ws = parse_search_query_dsl("auth\ttoken\nlogin\rok")
    assert ast_ws.text == "auth token login ok"


# ---------------------------------------------------------------------------
# 3. mcp/surfaces/agent/update_ticket.py: caller etag, CAS retry, assignees
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_ticket_enforces_caller_etag_on_patch_and_append() -> None:
    """Caller-supplied etag is validated and enforced on surgical patch and append."""
    curr = {
        "key": "KAN-50",
        "description_markdown": "hello world",
        "etag": "a" * 64,
        "assignees": [],
        "labels": [],
    }
    mock_client = MagicMock()
    mock_client.request = AsyncMock(return_value=curr)
    tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=mock_client,
            subject_token="t",  # noqa: S106
            session_id="s",
        )
    )
    try:
        # Malformed etag on patch fails validation
        with pytest.raises(KbMcpError) as exc_bad:
            await update_ticket(
                {
                    "identifier": "KAN-50",
                    "original_text": "hello",
                    "replacement_text": "hi",
                    "etag": "not-hex",
                }
            )
        assert exc_bad.value.code == McpErrorCode.VALIDATION_FAILED

        # Stale etag on patch raises CONFLICT_ETAG without calling PATCH
        with pytest.raises(KbMcpError) as exc_patch:
            await update_ticket(
                {
                    "identifier": "KAN-50",
                    "original_text": "hello",
                    "replacement_text": "hi",
                    "etag": "b" * 12,
                }
            )
        assert exc_patch.value.code == McpErrorCode.CONFLICT_ETAG

        # Stale etag on append raises CONFLICT_ETAG without calling PATCH
        with pytest.raises(KbMcpError) as exc_app:
            await update_ticket(
                {
                    "identifier": "KAN-50",
                    "append": "more",
                    "etag": "b" * 12,
                }
            )
        assert exc_app.value.code == McpErrorCode.CONFLICT_ETAG
        assert mock_client.request.call_count == 2  # only GETs, zero PATCHes
    finally:
        reset_current_mcp_context(tok)


@pytest.mark.asyncio
async def test_update_ticket_cas_retry_recomputes_non_description_deltas() -> None:
    """CAS retry recomputes label/module deltas against fresh_issue without clobbering."""
    lbl_1 = "0196ed40-7b2a-7000-8000-000000000001"
    lbl_concurrent = "0196ed40-7b2a-7000-8000-000000000002"
    lbl_new = "0196ed40-7b2a-7000-8000-000000000003"
    mod_concurrent = "0196ed40-7b2a-7000-8000-000000000010"
    mod_new = "0196ed40-7b2a-7000-8000-000000000011"

    patch_bodies: list[dict[str, Any]] = []
    state = {"gets": 0, "patches": 0}

    async def _handler(method: str, path: str, **kwargs: Any) -> Any:  # noqa: ANN401
        if method == "GET" and path == "/api/v1/issues/KAN-70":
            state["gets"] += 1
            if state["gets"] == 1:
                return {
                    "key": "KAN-70",
                    "description_markdown": "line1",
                    "etag": "1" * 64,
                    "labels": [{"id": lbl_1, "name": "existing"}],
                    "module_ids": [],
                    "assignees": [],
                }
            # Concurrent writer added lbl_concurrent and mod_concurrent before our PATCH!
            return {
                "key": "KAN-70",
                "description_markdown": "line1\nconcurrent",
                "etag": "2" * 64,
                "labels": [
                    {"id": lbl_1, "name": "existing"},
                    {"id": lbl_concurrent, "name": "concurrent"},
                ],
                "module_ids": [mod_concurrent],
                "assignees": [],
            }
        if method == "PATCH" and path == "/api/v1/issues/KAN-70":
            state["patches"] += 1
            patch_bodies.append(dict(kwargs.get("json_data") or {}))
            if state["patches"] == 1:
                raise KbMcpError(McpErrorCode.CONFLICT_ETAG, "conflict")
            return {"key": "KAN-70", "etag": "3" * 64}
        return {}

    mock_client = MagicMock()
    mock_client.request = AsyncMock(side_effect=_handler)
    tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=mock_client,
            subject_token="t",  # noqa: S106
            session_id="s",
        )
    )
    try:
        res = await update_ticket(
            {
                "identifier": "KAN-70",
                "append": "tail",
                "labels_add": [lbl_new],
                "modules_add": [mod_new],
            }
        )
        assert res["etag"] == "3" * 12
        assert len(patch_bodies) == 2
        # Second PATCH must preserve concurrent additions!
        assert set(patch_bodies[1]["label_ids"]) == {lbl_1, lbl_concurrent, lbl_new}
        assert set(patch_bodies[1]["module_ids"]) == {mod_concurrent, mod_new}
    finally:
        reset_current_mcp_context(tok)


@pytest.mark.asyncio
async def test_update_ticket_scans_assignees_add_for_secrets_and_surrogates() -> None:
    """assignees_add rejects secret material and lone UTF-16 surrogates."""
    mock_client = MagicMock()
    mock_client.request = AsyncMock(return_value={"key": "KAN-1"})
    tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=mock_client,
            subject_token="t",  # noqa: S106
            session_id="s",
        )
    )
    try:
        fake_ghp = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        with pytest.raises(KbMcpError) as exc_sec:
            await update_ticket({"identifier": "KAN-1", "assignees_add": [fake_ghp]})
        assert exc_sec.value.code == McpErrorCode.SECRET_DETECTED_IN_PAYLOAD

        with pytest.raises(KbMcpError) as exc_surr:
            await update_ticket({"identifier": "KAN-1", "assignees_add": ["bad\ud800name"]})
        assert exc_surr.value.code == McpErrorCode.VALIDATION_FAILED
        assert exc_surr.value.message == "INVALID_UTF8_SURROGATE"

        with pytest.raises(KbMcpError) as exc_nonlist:
            await update_ticket({"identifier": "KAN-1", "assignees_add": "not-a-list"})
        assert exc_nonlist.value.code == McpErrorCode.VALIDATION_FAILED

        with pytest.raises(KbMcpError) as exc_rem_surr:
            await update_ticket({"identifier": "KAN-1", "assignees_remove": ["bad\udfff"]})
        assert exc_rem_surr.value.code == McpErrorCode.VALIDATION_FAILED
        mock_client.request.assert_not_called()

        # Summary-only update with caller etag sends If-Match and supports lease_action
        seen_calls: list[tuple[str, str, dict[str, Any]]] = []

        async def _lease_mock(method: str, path: str, **kwargs: Any) -> Any:  # noqa: ANN401
            seen_calls.append((method, path, kwargs))
            if method == "GET":
                return {"key": "KAN-1", "etag": "a" * 64, "assignees": []}
            return {"key": "KAN-1", "etag": "b" * 64}

        mock_client.request = AsyncMock(side_effect=_lease_mock)
        await update_ticket(
            {
                "identifier": "KAN-1",
                "summary": "Updated title",
                "etag": "a" * 12,
                "fencing_token": 7,
                "lease_action": "renew",
            }
        )
        await update_ticket(
            {
                "identifier": "KAN-1",
                "fencing_token": 7,
                "lease_action": "release",
            }
        )
        patch_call = next(c for c in seen_calls if c[0] == "PATCH")
        assert patch_call[2]["headers"]["If-Match"] == f'"{"a" * 64}"'
        assert patch_call[2]["headers"]["X-Fencing-Token"] == "7"
        assert any(c[0] == "POST" and c[1].endswith("/lease/heartbeat") for c in seen_calls)
        assert any(c[0] == "DELETE" and c[1].endswith("/lease") for c in seen_calls)
    finally:
        reset_current_mcp_context(tok)


# ---------------------------------------------------------------------------
# 4. mcp/jwks_cache.py: empty JWKS wipe, duplicate kids, rotation starvation
# ---------------------------------------------------------------------------


def _ec_pub_jwk(kid: str) -> dict[str, Any]:
    from joserfc.jwk import ECKey  # noqa: PLC0415

    pub = ECKey.generate_key("P-256").as_dict(private=False)
    pub.update({"kid": kid, "use": "sig", "alg": "ES256"})
    return pub


@pytest.mark.asyncio
async def test_jwks_cache_refuses_empty_wipe_and_duplicate_kids() -> None:
    """Verify JWKS cache refuses empty wipes, invalid kids, and duplicate kid entries."""
    now = [1000.0]
    k0 = _ec_pub_jwk("kid-0")
    k1 = _ec_pub_jwk("kid-1")
    responses: list[dict[str, Any]] = [
        {"keys": [k0]},
        {"keys": []},  # empty wipe attempt
        {"keys": [k0, _ec_pub_jwk("kid-0"), k1]},  # duplicate kid-0 + valid kid-1
    ]
    calls = 0

    async def fetch() -> object:
        nonlocal calls
        doc = responses[min(calls, len(responses) - 1)]
        calls += 1
        return doc

    cache = JwksKeyCache(
        fetch, ttl_s=300.0, refresh_cooldown_s=REFRESH_COOLDOWN_S, time_provider=lambda: now[0]
    )

    assert await cache.get_key("kid-0") is not None
    assert calls == 1

    # Invalid/overlong/control-char kids fail closed without fetching or burning cooldown
    assert await cache.get_key("") is None
    assert await cache.get_key("x" * 200) is None
    assert await cache.get_key("bad\x00kid") is None
    assert calls == 1

    # Empty JWKS response during unknown-kid refresh refuses to wipe cached kid-0
    assert await cache.get_key("forged-1") is None
    assert calls == 2
    assert await cache.get_key("kid-0") is not None

    # Unknown-kid flood suppressed within cooldown; duplicate kid rejected after cooldown
    assert await cache.get_key("forged-2") is None
    assert calls == 2
    now[0] += REFRESH_COOLDOWN_S + 1.0
    assert await cache.get_key("kid-1") is not None
    assert calls == 3
    assert await cache.get_key("kid-0") is None


@pytest.mark.asyncio
async def test_jwks_cache_prevents_forged_unknown_kid_rotation_starvation() -> None:
    """Forged unknown-kid refreshes do not starve known-key TTL refreshes."""
    k0 = _ec_pub_jwk("kid-0")
    t = [1000.0]
    fetch_count = 0

    async def fetch_rot() -> object:
        nonlocal fetch_count
        fetch_count += 1
        return {"keys": [k0]}

    cache2 = JwksKeyCache(fetch_rot, ttl_s=300.0, time_provider=lambda: t[0])
    assert await cache2.get_key("kid-0") is not None
    t[0] = 1298.0
    assert await cache2.get_key("forged-just-before-ttl") is None
    t[0] = 1301.0  # kid-0 remains fresh from the 1298.0 fetch
    assert await cache2.get_key("kid-0") is not None
    assert fetch_count == 2

    # When TTL expires while unknown-kid cooldown is still active, known key still refreshes
    t_short = [1000.0]
    short_calls = 0

    async def fetch_short() -> object:
        nonlocal short_calls
        short_calls += 1
        return {"keys": [k0]}

    cache3 = JwksKeyCache(fetch_short, ttl_s=5.0, time_provider=lambda: t_short[0])
    assert await cache3.get_key("kid-0") is not None
    t_short[0] = 1003.0
    assert await cache3.get_key("forged-1") is None
    t_short[0] = 1009.0  # TTL (5s) expired, unknown-kid cooldown (10s) still active
    assert await cache3.get_key("kid-0") is not None
    assert short_calls == 3
    assert MAX_CACHED_KEYS == 16

    # Negative-cache expiry, LRU cap eviction, and fetch-error cooldown
    t_neg = [1000.0]
    neg_calls = 0

    async def fetch_neg() -> object:
        nonlocal neg_calls
        neg_calls += 1
        if neg_calls == 2:
            msg = "transient error"
            raise RuntimeError(msg)
        return {"keys": [k0]}

    cache4 = JwksKeyCache(fetch_neg, ttl_s=300.0, time_provider=lambda: t_neg[0])
    assert await cache4.get_key("miss-0") is None
    assert neg_calls == 1
    assert await cache4.get_key("miss-0") is None  # negative cache hit
    assert neg_calls == 1
    t_neg[0] += REFRESH_COOLDOWN_S + 1.0
    assert await cache4.get_key("miss-0") is None  # negative entry expired; fetch fails
    assert neg_calls == 2
    assert await cache4.get_key("miss-1") is None  # error cooldown active (10s)
    assert neg_calls == 2
    t_neg[0] += REFRESH_COOLDOWN_S + 1.0
    assert await cache4.get_key("miss-1") is None
    assert neg_calls == 3
    for i in range(260):
        cache4._record_negative_kid(f"lru-{i}", t_neg[0])  # noqa: SLF001
    assert len(cache4._negative_kids) <= 256  # noqa: SLF001


# ---------------------------------------------------------------------------
# 5. kanban/sandbox/remote_client.py: prod TCP, Unix lstat/mode, timeout_ms
# ---------------------------------------------------------------------------


def test_remote_sandbox_disallows_plaintext_non_loopback_tcp_in_prod(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Plaintext non-loopback TCP is rejected in production mode while loopback/unix work."""
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "production")
    monkeypatch.delenv("KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP", raising=False)

    for bad_addr in ("script-sandbox:8765", "203.0.113.1:8765", "0.0.0.0:8765"):
        with pytest.raises(ValueError, match="production mode"):
            RemoteSandboxTierBRunner(bad_addr)
        with pytest.raises(ValueError, match="production mode"):
            RemoteSandboxTierBRunner.from_env(
                {"KANBAN_SANDBOX_ADDR": bad_addr, "KB_DEPLOYMENT_MODE": "production"}
            )

    # Loopback and Unix sockets remain permitted in production mode
    assert RemoteSandboxTierBRunner("127.0.0.1:8765").endpoint.host == "127.0.0.1"
    assert RemoteSandboxTierBRunner("[::1]:8765").endpoint.host == "::1"
    assert RemoteSandboxTierBRunner("localhost:8765").endpoint.host == "localhost"
    assert RemoteSandboxTierBRunner("unix:/run/kanban/sandbox/worker.sock").endpoint.kind == "unix"


@pytest.mark.asyncio
async def test_remote_sandbox_unix_socket_lstat_mode_owner_and_timeout_bounds() -> None:
    """Unix socket rejects symlinks/non-sockets/world-writable modes; timeout_ms bounded."""
    with tempfile.TemporaryDirectory(prefix="kb_sock_") as tmp:
        tmp_dir = Path(tmp)

        # 1. Non-socket file fails closed with 503 SandboxUnavailableError
        regular = tmp_dir / "not_sock"
        regular.write_text("x", encoding="utf-8")
        with pytest.raises(SandboxUnavailableError):
            await RemoteSandboxTierBRunner(f"unix:{regular}").run("x", b"{}")

        # 2. Symlink to a real socket fails closed
        real_sock = tmp_dir / "real.sock"

        async def _noop_client(_r: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.close()

        server = await asyncio.start_unix_server(_noop_client, path=str(real_sock))
        try:
            real_sock.chmod(0o600)
            link_sock = tmp_dir / "link.sock"
            link_sock.symlink_to(real_sock)
            with pytest.raises(SandboxUnavailableError):
                await RemoteSandboxTierBRunner(f"unix:{link_sock}").run("x", b"{}")

            # 3. Symlinked parent directory fails closed
            real_sub = tmp_dir / "sub"
            real_sub.mkdir()
            link_sub = tmp_dir / "sub_link"
            link_sub.symlink_to(real_sub)
            with pytest.raises(SandboxUnavailableError):
                await RemoteSandboxTierBRunner(f"unix:{link_sub}/w.sock").run("x", b"{}")

            # 4. World-writable / group-writable socket permissions fail closed
            real_sock.chmod(0o666)
            with pytest.raises(SandboxUnavailableError):
                await RemoteSandboxTierBRunner(f"unix:{real_sock}").run("x", b"{}")
        finally:
            server.close()
            await server.wait_closed()

    # 5. Strict timeout_ms bounds (reject float, bool, <=0, > MAX_CLIENT_TIMEOUT_MS)
    runner = RemoteSandboxTierBRunner("127.0.0.1:9")
    for bad_t in (0, -1, True, 1.5, MAX_CLIENT_TIMEOUT_MS + 1):
        with pytest.raises(ValueError, match="timeout_ms"):
            await runner.run("x", b"{}", timeout_ms=bad_t)  # type: ignore[arg-type]

    # Non-finite or huge client timeouts rejected at __init__
    for bad_kw in (
        {"connect_timeout_s": float("nan")},
        {"io_timeout_s": float("inf")},
        {"io_timeout_s": True},
        {"io_timeout_s": 301.0},
    ):
        with pytest.raises(ValueError, match="timeout"):
            RemoteSandboxTierBRunner("127.0.0.1:9", **bad_kw)


def test_scoping_rejects_excessive_children_nesting_fail_closed() -> None:
    """Deeply nested children[] payloads fail closed rather than silently skipping."""
    proj_uuid = uuid.uuid4()
    boundary = CredentialBoundary(
        scope_tier="project",
        project_allowlist=frozenset({proj_uuid}),
    )
    node: dict[str, Any] = {"project_id": str(proj_uuid)}
    for _ in range(18):
        node = {"project_id": str(proj_uuid), "children": [node]}
    with pytest.raises(KbMcpError, match="Nested children depth") as exc_info:
        enforce_credential_boundary_on_tool_call("create_ticket", node, boundary)
    assert exc_info.value.code == McpErrorCode.KEY_SCOPE_VIOLATION


@pytest.mark.asyncio
async def test_jwks_cache_rejects_non_finite_ttl_and_cooldown() -> None:
    """JwksKeyCache constructor rejects NaN, +/-inf, and bool ttl_s/refresh_cooldown_s."""

    async def _noop() -> object:
        return {"keys": []}

    for bad_val in (float("nan"), float("inf"), float("-inf"), True):
        with pytest.raises(ValueError, match="ttl_s"):
            JwksKeyCache(_noop, ttl_s=bad_val)
        with pytest.raises(ValueError, match="refresh_cooldown_s"):
            JwksKeyCache(_noop, refresh_cooldown_s=bad_val)


# ---------------------------------------------------------------------------
# 6. KAN-906 Round 2 comprehensive bypass closure regression tests
# ---------------------------------------------------------------------------


def test_round2_scoping_headers_spoofed_slug_workspace_mode_and_read_tools() -> None:
    """KAN-906 R2: header charsets, spoofed slug+id, WORKSPACE boundary/pinning, read tools."""
    # 1. X-Workspace-Slug & X-Project-Key header and URL path charset validation
    ok_hdr_scope = parse_connection_scope(
        "/mcp/agent",
        {"X-Workspace-Slug": "acme_prod-01", "X-Project-Key": "kan906", "X-Empty": ""},
    )
    assert ok_hdr_scope == ConnectionScope(ScopeMode.PROJECT, "acme_prod-01", "KAN906")
    assert parse_connection_scope("/mcp/agent", {"X-Workspace-Slug": ""}).is_global

    for bad_ws_hdr in (
        "a" * 64,
        "../admin",
        "acme/p/KAN",
        "bad slug",
        "   ",
        "ws\x00",
        "ws\x85",
        "ws\ud800",
    ):
        with pytest.raises(KbMcpError) as exc_ws_h:
            parse_connection_scope("/mcp/agent", {"X-Workspace-Slug": bad_ws_hdr})
        assert exc_ws_h.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(KbMcpError) as exc_long_path:
        parse_connection_scope(f"/mcp/agent/w/{'a' * 64}")
    assert exc_long_path.value.code == McpErrorCode.VALIDATION_FAILED

    for bad_proj_hdr in (
        "PRJ_A",
        "1ABC",
        "ABCDEFGHIJK",
        "KAN/OTHER",
        "   ",
        "KAN\r\n",
        "KAN\ud800",
    ):
        with pytest.raises(KbMcpError) as exc_p_h:
            parse_connection_scope(
                "/mcp/agent",
                {"X-Workspace-Slug": "acme", "X-Project-Key": bad_proj_hdr},
            )
        assert exc_p_h.value.code == McpErrorCode.VALIDATION_FAILED

    # 2. Spoofed non-UUID workspace_slug paired with valid workspace_id is rejected
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    proj_a = uuid.uuid4()
    proj_b = uuid.uuid4()
    ctx_dual_ws = McpAuthContext(
        token="kb_agt_test",  # noqa: S106
        token_sha256=b"sha",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        workspace_id=str(ws_a),
        workspace_slug="acme",
        scope_tier="global",
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            workspace_allowlist=frozenset({ws_a, ws_b}),
        ),
    )
    for spoofed_scope in (
        ConnectionScope(ScopeMode.WORKSPACE, workspace_slug="acme", workspace_id="not-a-uuid"),
        ConnectionScope(ScopeMode.WORKSPACE, workspace_slug="evil-slug", workspace_id=str(ws_a)),
        ConnectionScope(
            ScopeMode.PROJECT,
            workspace_slug="evil-slug",
            workspace_id=str(ws_a),
            project_key="KAN",
        ),
        ConnectionScope(ScopeMode.WORKSPACE, workspace_slug="acme", workspace_id=str(ws_b)),
        ConnectionScope(ScopeMode.WORKSPACE, workspace_slug=str(ws_b), workspace_id=str(ws_a)),
    ):
        with pytest.raises(KbMcpError) as exc_spoof:
            intersect_key_and_connection_scope(ctx_dual_ws, spoofed_scope)
        assert exc_spoof.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    # 3. _validate_boundary_project called in ScopeMode.WORKSPACE + conflicting project_id/key
    proj_bound_ctx = McpAuthContext(
        token="kb_agt_test",  # noqa: S106
        token_sha256=b"sha",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        workspace_id=str(ws_a),
        workspace_slug="acme",
        project_id=str(proj_a),
        scope_tier="workspace",
        credential_boundary=CredentialBoundary(
            scope_tier="project",
            workspace_allowlist=frozenset({ws_a}),
            project_allowlist=frozenset({proj_a}),
            project_key_allowlist=frozenset({"KAN"}),
        ),
    )
    with pytest.raises(KbMcpError) as exc_ws_proj_bound:
        intersect_key_and_connection_scope(
            proj_bound_ctx,
            ConnectionScope(ScopeMode.WORKSPACE, workspace_slug="acme"),
        )
    assert exc_ws_proj_bound.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    for bad_proj_scope in (
        ConnectionScope(ScopeMode.PROJECT, workspace_slug="acme", project_key="FOREIGN"),
        ConnectionScope(
            ScopeMode.PROJECT,
            workspace_slug="acme",
            project_key="FOREIGN",
            project_id=str(proj_a),
        ),
        ConnectionScope(
            ScopeMode.PROJECT,
            workspace_slug="acme",
            project_key=str(proj_b),
            project_id=str(proj_a),
        ),
    ):
        with pytest.raises(KbMcpError) as exc_bad_ps:
            intersect_key_and_connection_scope(proj_bound_ctx, bad_proj_scope)
        assert exc_bad_ps.value.code == McpErrorCode.KEY_SCOPE_VIOLATION

    key_only_proj_ctx = McpAuthContext(
        token="kb_agt_test",  # noqa: S106
        token_sha256=b"sha",
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        workspace_id=str(ws_a),
        workspace_slug="acme",
        scope_tier="project",
        credential_boundary=CredentialBoundary(
            scope_tier="project",
            workspace_allowlist=frozenset({ws_a}),
            project_key_allowlist=frozenset({"KAN"}),
        ),
    )
    with pytest.raises(KbMcpError) as exc_key_only_uuid:
        intersect_key_and_connection_scope(
            key_only_proj_ctx,
            ConnectionScope(ScopeMode.PROJECT, workspace_slug="acme", project_key=str(proj_b)),
        )
    assert exc_key_only_uuid.value.code == McpErrorCode.KEY_SCOPE_VIOLATION


def test_round2_scoping_read_tools_workspace_mode_and_children() -> None:
    """KAN-906 R2: _READ_SCOPED_TOOLS, WORKSPACE pinning, ws/KEY splits, and children depth."""
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    proj_a = uuid.uuid4()
    proj_b = uuid.uuid4()

    # 4. _READ_SCOPED_TOOLS (read_ticket, read_doc), project_slug, ws/KEY, children depth & case
    pinned = ConnectionScope(
        ScopeMode.PROJECT,
        workspace_slug="acme",
        project_key="KAN",
        workspace_id=str(ws_a),
        project_id=str(proj_a),
    )
    enforce_connection_scope_on_tool_call("read_ticket", {"identifier": "KAN-9"}, pinned)
    enforce_connection_scope_on_tool_call("read_doc", {"id": "KAN-9"}, pinned)
    args_ps: dict[str, Any] = {"project_slug": "kan", "workspace": ""}
    enforce_connection_scope_on_tool_call("create_ticket", args_ps, pinned)
    assert args_ps["project_slug"] == "KAN"

    deep_child: dict[str, Any] = {"summary": "leaf"}
    for _ in range(18):
        deep_child = {"summary": "node", "children": [deep_child]}

    for tool_n, bad_call_args in (
        ("read_ticket", {"identifier": "FOREIGN-1"}),
        ("read_ticket", {"issue_key": "FOREIGN-2"}),
        ("read_doc", {"identifier": "FOREIGN-3"}),
        ("read_doc", {"project_slug": "FOREIGN", "id": "doc-1"}),
        ("search_tickets", {"project_slug": "FOREIGN"}),
        ("create_ticket", {"project_slug": "FOREIGN", "title": "x"}),
        ("create_ticket", {"project": "evil-ws/KAN", "title": "x"}),
        ("create_ticket", {"project_id": str(proj_b), "title": "x"}),
        ("create_ticket", {"workspace": "evil-ws", "title": "x"}),
        ("create_ticket", {"workspace_id": str(ws_b), "title": "x"}),
        ("create_ticket", {"children": [{"summary": "c", "project_id": str(proj_b)}]}),
        ("create_ticket", {"children": [{"summary": "c", "project_slug": "FOREIGN"}]}),
        ("create_ticket", {"children": [{"summary": "c", "workspace": "evil-ws"}]}),
        (
            "create_ticket",
            {"children": [{"summary": "c", "target_kind": "PROJECT", "target": "FOREIGN"}]},
        ),
        ("link_knowledge", {"source": "doc-1", "target_kind": "PROJECT", "target": "FOREIGN"}),
        (
            "create_ticket",
            {"links": [{"target_kind": "PROJECT", "target": "FOREIGN"}]},
        ),
        ("create_ticket", {"parent": f"project:{proj_b}"}),
        ("create_ticket", {"project": "a/b/c"}),
        ("create_ticket", deep_child),
    ):
        with pytest.raises(KbMcpError) as exc_pin:
            enforce_connection_scope_on_tool_call(tool_n, dict(bad_call_args), pinned)
        assert exc_pin.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION, (
            tool_n,
            bad_call_args,
        )

    # 5. ScopeMode.WORKSPACE pins explicit workspace/workspace_id, ws/KEY, children, and DSL
    ws_scope = ConnectionScope(ScopeMode.WORKSPACE, workspace_slug="acme", workspace_id=str(ws_a))
    enforce_connection_scope_on_tool_call(
        "create_ticket", {"workspace": "acme", "project": "acme/ANY", "title": "ok"}, ws_scope
    )
    for tool_ws, bad_ws_args in (
        ("create_ticket", {"workspace": "evil-ws", "title": "x"}),
        ("create_ticket", {"workspace_id": str(ws_b), "title": "x"}),
        ("create_ticket", {"project": "evil-ws/KAN", "title": "x"}),
        ("create_ticket", {"children": [{"summary": "c", "workspace": "evil-ws"}]}),
        (
            "create_ticket",
            {"project": "KAN", "links": [{"target_kind": "PROJECT", "target": "evil-ws/KAN"}]},
        ),
        (
            "create_ticket",
            {
                "project": "KAN",
                "children": [
                    {
                        "summary": "c",
                        "links": [{"target_kind": "PROJECT", "target": "evil-ws/KAN"}],
                    }
                ],
            },
        ),
        ("search_tickets", {"query": "workspace:evil-ws"}),
        ("search_tickets", {"query": "p:evil-ws/KAN"}),
        ("create_ticket", deep_child),
    ):
        with pytest.raises(KbMcpError) as exc_ws_pin:
            enforce_connection_scope_on_tool_call(tool_ws, dict(bad_ws_args), ws_scope)
        assert exc_ws_pin.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION

    # 6. CredentialBoundary checks project_slug, ws/KEY splits, children[].workspace, target_kind
    ws_and_proj_boundary = CredentialBoundary(
        scope_tier="project",
        surface="agent",
        workspace_allowlist=frozenset({ws_a}),
        project_allowlist=frozenset({proj_a}),
        project_key_allowlist=frozenset({"KAN"}),
    )
    enforce_credential_boundary_on_tool_call(
        "create_ticket",
        {"project": f"{ws_a}/KAN", "project_slug": "KAN"},
        ws_and_proj_boundary,
    )
    for b_tool, b_args in (
        ("create_ticket", {"project_slug": "FOREIGN"}),
        ("create_ticket", {"project": "evil-ws/KAN"}),
        ("create_ticket", {"project_id": f"{ws_b}/KAN"}),
        ("create_ticket", {"project": f"{ws_a}/FOREIGN"}),
        ("create_ticket", {"children": [{"summary": "c", "workspace": "evil-ws"}]}),
        ("create_ticket", {"children": [{"summary": "c", "workspace_id": str(ws_b)}]}),
        ("create_ticket", {"children": [{"summary": "c", "project_slug": "FOREIGN"}]}),
        (
            "create_ticket",
            {"children": [{"summary": "c", "target_kind": "Project", "target": "FOREIGN"}]},
        ),
        ("link_knowledge", {"source": "doc-1", "target_kind": "PROJECT", "target": "FOREIGN"}),
        ("link_knowledge", {"source": "doc-1", "target_kind": "PROJECT", "target": "evil-ws/KAN"}),
        (
            "create_ticket",
            {"links": [{"target_kind": "PROJECT", "target": "FOREIGN"}]},
        ),
        (
            "create_ticket",
            {"project": "KAN", "links": [{"target_kind": "PROJECT", "target": "evil-ws/KAN"}]},
        ),
        (
            "create_ticket",
            {
                "project": "KAN",
                "children": [
                    {
                        "summary": "c",
                        "links": [{"target_kind": "PROJECT", "target": "evil-ws/KAN"}],
                    }
                ],
            },
        ),
        ("create_ticket", deep_child),
    ):
        with pytest.raises(KbMcpError) as exc_cb:
            enforce_credential_boundary_on_tool_call(b_tool, b_args, ws_and_proj_boundary)
        assert exc_cb.value.code == McpErrorCode.KEY_SCOPE_VIOLATION, (b_tool, b_args)


@pytest.mark.asyncio
async def test_round2_surrogate_nodes_weak_etag_and_iso_dates() -> None:
    """KAN-906 R2: MAX_SURROGATE_NODES, weak W/ ETag rejection, and strict ISO-8601 dates."""
    # 1. MAX_SURROGATE_NODES = 10_000 cap in assert_no_surrogates
    assert MAX_SURROGATE_NODES == 10_000
    assert_no_surrogates(["ok"] * 100)
    with pytest.raises(KbMcpError, match="maximum of 10000 nodes") as exc_nodes:
        assert_no_surrogates(["x"] * (MAX_SURROGATE_NODES + 5))
    assert exc_nodes.value.code == McpErrorCode.VALIDATION_FAILED

    # 2. verify_short_or_full_etag rejects weak W/ / w/ caller ETags and control/surrogate chars
    sha = "a" * 64
    assert verify_short_or_full_etag("a" * 12, sha) is True
    assert verify_short_or_full_etag('"' + "a" * 12 + '"', sha) is True
    for bad_prov in (
        'W/"' + "a" * 12 + '"',
        'w/"' + "a" * 12 + '"',
        '"W/' + "a" * 12 + '"',
        "W/" + "a" * 12,
        "w/" + "a" * 12,
        "a" * 12 + "\x00",
        "a" * 12 + "\ud800",
    ):
        assert verify_short_or_full_etag(bad_prov, sha) is False
    for bad_curr in ("a" * 64 + "\x00", "a" * 64 + "\x85", "a" * 64 + "\ud800", "not-hex"):
        assert verify_short_or_full_etag("a" * 12, bad_curr) is False

    # 3. update_ticket strict ISO-8601 YYYY-MM-DD dates (surrogates + date comparison, no lex!)
    seen_patches: list[dict[str, Any]] = []

    async def _date_handler(method: str, path: str, **kwargs: Any) -> Any:  # noqa: ANN401
        if method == "GET" and path == "/api/v1/issues/KAN-88":
            return {
                "key": "KAN-88",
                "description_markdown": "body",
                "etag": "a" * 64,
                "start_date": "2026-05-10T00:00:00Z",
                "assignees": [],
                "labels": [],
            }
        if method == "PATCH":
            seen_patches.append(dict(kwargs.get("json_data") or {}))
            return {"key": "KAN-88", "etag": "b" * 64}
        return {}

    mock_client = MagicMock()
    mock_client.request = AsyncMock(side_effect=_date_handler)
    tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=mock_client,
            subject_token="t",  # noqa: S106
            session_id="s",
        )
    )
    try:
        for bad_date_args in (
            {"identifier": "KAN-88", "start_date": "2026-05-\ud800"},
            {"identifier": "KAN-88", "due_date": "2026-5-9"},
            {"identifier": "KAN-88", "start_date": "20260501"},
            {"identifier": "KAN-88", "start_date": "2026-02-30"},
            {"identifier": "KAN-88", "start_date": " 2026-05-01 "},
            {"identifier": "KAN-88", "start_date": "2026-05-01T00:00:00Z"},
            {"identifier": "KAN-88", "start_date": 20260501},
            {"identifier": "KAN-88", "start_date": "2026-05-10", "due_date": "2026-05-09"},
            {"identifier": "KAN-88", "due_date": "2026-05-09"},  # < snapshot start_date 2026-05-10
            {"identifier": "KAN-88", "description": "x", "if_match": 'W/"' + "a" * 12 + '"'},
        ):
            with pytest.raises(KbMcpError) as exc_dt:
                await update_ticket(bad_date_args)
            assert exc_dt.value.code == McpErrorCode.VALIDATION_FAILED, bad_date_args

        res_ok = await update_ticket(
            {"identifier": "KAN-88", "start_date": "2026-05-10", "due_date": "2026-10-01"}
        )
        assert "start_date" in res_ok["changed"]
        assert "due_date" in res_ok["changed"]
        res_clear = await update_ticket({"identifier": "KAN-88", "due_date": None})
        assert "due_date" in res_clear["changed"]

        # Snapshot date as datetime.date object + malformed snapshot date handling
        from datetime import date as dt_date  # noqa: PLC0415

        mock_client.request = AsyncMock(
            return_value={
                "key": "KAN-88",
                "etag": "a" * 64,
                "start_date": dt_date(2026, 5, 10),
                "assignees": [],
                "labels": [],
            }
        )
        with pytest.raises(KbMcpError) as exc_dt_obj:
            await update_ticket({"identifier": "KAN-88", "due_date": "2026-05-09"})
        assert exc_dt_obj.value.code == McpErrorCode.VALIDATION_FAILED

        for bad_snap_start in ("2026-02-30", "not-iso"):
            mock_client.request = AsyncMock(
                return_value={
                    "key": "KAN-88",
                    "etag": "a" * 64,
                    "start_date": bad_snap_start,
                    "assignees": [],
                    "labels": [],
                }
            )
            with pytest.raises(KbMcpError) as exc_bad_snap:
                await update_ticket({"identifier": "KAN-88", "due_date": "2026-06-01"})
            assert exc_bad_snap.value.code == McpErrorCode.VALIDATION_FAILED
    finally:
        reset_current_mcp_context(tok)


@pytest.mark.asyncio
async def test_round2_jwks_slice_clock_and_sandbox_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KAN-906 R2: JWKS C1/surrogate kid, full duplicate scan, post-fetch error ts, sandbox."""
    # 1. jwks_cache: C1/surrogate kid rejection, full raw_keys duplicate scan, post-fetch error ts
    clock = [1000.0]
    keys_20 = [_ec_pub_jwk(f"k-{i}") for i in range(17)]
    keys_20.append(_ec_pub_jwk("k-0"))  # duplicate at index 17 (> MAX_CACHED_KEYS=16)!
    jwks_step = {"n": 0}

    async def _jwks_fetcher() -> object:
        jwks_step["n"] += 1
        if jwks_step["n"] == 1:
            return {"keys": keys_20}
        # Simulate slow 15s network hang before failing (> REFRESH_COOLDOWN_S=10s)
        clock[0] += 15.0
        msg = "upstream timeout"
        raise TimeoutError(msg)

    jcache = JwksKeyCache(_jwks_fetcher, time_provider=lambda: clock[0])
    for bad_kid in ("kid\x80", "kid\x85", "kid\x9f", "kid\ud800"):
        assert await jcache.get_key(bad_kid) is None
    assert jwks_step["n"] == 0

    # k-1 succeeds, while k-0 (duplicated at index 17 beyond max_keys=16) was rejected!
    assert await jcache.get_key("k-1") is not None
    assert jwks_step["n"] == 1
    assert await jcache.get_key("k-0") is None
    assert jwks_step["n"] == 1  # negatively cached duplicate

    # Advance past cooldown so miss-slow triggers the 15s failing fetch
    clock[0] += REFRESH_COOLDOWN_S + 1.0
    assert await jcache.get_key("miss-slow") is None
    assert jwks_step["n"] == 2
    # Post-fetch _last_error_at ensures error cooldown is still active 5s AFTER the slow fetch!
    clock[0] += 5.0
    assert await jcache.get_key("miss-after-slow") is None
    assert jwks_step["n"] == 2

    # 5. remote_client: unset deployment mode defaults to production, MAX_CLIENT_TIMEOUT_MS==3000,
    #    and non-sticky group/world-writable ancestor dir rejected on Unix socket
    assert MAX_CLIENT_TIMEOUT_MS == MAX_TIER_B_TIMEOUT_MS == 3_000
    monkeypatch.delenv("KB_DEPLOYMENT_MODE", raising=False)
    monkeypatch.delenv("KANBAN_DEPLOYMENT_MODE", raising=False)
    monkeypatch.delenv("KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP", raising=False)
    with pytest.raises(ValueError, match="production mode"):
        RemoteSandboxTierBRunner("script-sandbox:8765")
    with pytest.raises(ValueError, match="production mode"):
        RemoteSandboxTierBRunner.from_env({"KANBAN_SANDBOX_ADDR": "script-sandbox:8765"})

    with tempfile.TemporaryDirectory(prefix="kb_anc_") as tmp:
        gw_parent = Path(tmp) / "gw_parent"
        gw_parent.mkdir(mode=0o700)
        sock_p = gw_parent / "w.sock"

        async def _close_cb(_r: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.close()

        srv = await asyncio.start_unix_server(_close_cb, path=str(sock_p))
        try:
            sock_p.chmod(0o600)
            gw_parent.chmod(0o770)  # group-writable without sticky bit
            with pytest.raises(SandboxUnavailableError):
                await RemoteSandboxTierBRunner(f"unix:{sock_p}").run("x", b"{}")
        finally:
            gw_parent.chmod(0o700)
            srv.close()
            await srv.wait_closed()


# ---------------------------------------------------------------------------
# 7. KAN-906 Round 4 RC R2 bypass & edge-case closure regression tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_round4_rc_r2_scoping_bypasses_and_path_anchoring() -> None:
    """KAN-906 R4: project:ws/KEY bypasses, ctx_has_ws=False fail-closed, _PATH_WORKSPACE_RE."""
    # 1. _PATH_WORKSPACE_RE rejects malformed /w/ and /p/ segments without truncation/downgrade
    assert parse_connection_scope("/mcp/agent/w/acme/p/KANBA/") == ConnectionScope(
        ScopeMode.PROJECT, "acme", "KANBA"
    )
    assert parse_connection_scope("/mcp/agent/w/acme/sse") == ConnectionScope(
        ScopeMode.WORKSPACE, "acme"
    )
    for bad_path in (
        "/mcp/agent/w/acme/p/ABCDEFGHIJK",
        "/mcp/agent/w/acme/p/BAD_KEY",
        "/mcp/agent/w/acme/p/bad",
        "/mcp/agent/w/acme/p/",
        "/mcp/agent/w/acme.evil",
        "/mcp/agent/w/",
    ):
        with pytest.raises(KbMcpError) as exc_bp:
            parse_connection_scope(bad_path)
        assert exc_bp.value.code == McpErrorCode.VALIDATION_FAILED, bad_path

    # 2. _validate_boundary_workspace fails closed on non-UUID workspace_slug when ctx_has_ws=False
    ws_a = uuid.uuid4()
    for tier in ("global", "project", "workspace"):
        unpinned_ctx = McpAuthContext(
            token="kb_agt_test",  # noqa: S106
            token_sha256=b"sha",
            surface=Surface.AGENT,
            scopes=frozenset({"agent:read"}),
            scope_tier=tier,
            credential_boundary=CredentialBoundary(
                scope_tier=tier,
                workspace_allowlist=frozenset({ws_a}),
                project_key_allowlist=frozenset({"KAN"}) if tier == "project" else frozenset(),
            ),
        )
        bad_scope = (
            ConnectionScope(
                ScopeMode.PROJECT,
                workspace_slug="evil-ws",
                workspace_id=str(ws_a),
                project_key="KAN",
            )
            if tier == "project"
            else ConnectionScope(
                ScopeMode.WORKSPACE,
                workspace_slug="evil-ws",
                workspace_id=str(ws_a),
            )
        )
        with pytest.raises(KbMcpError) as exc_unv:
            intersect_key_and_connection_scope(unpinned_ctx, bad_scope)
        assert exc_unv.value.code == McpErrorCode.KEY_SCOPE_VIOLATION, tier

        # Verified UUID workspace_slug matching allowed workspace_id succeeds
        ok_uuid_scope = (
            ConnectionScope(
                ScopeMode.PROJECT,
                workspace_slug=str(ws_a),
                workspace_id=str(ws_a),
                project_key="KAN",
            )
            if tier == "project"
            else ConnectionScope(
                ScopeMode.WORKSPACE,
                workspace_slug=str(ws_a),
                workspace_id=str(ws_a),
            )
        )
        ok_res = intersect_key_and_connection_scope(unpinned_ctx, ok_uuid_scope)
        assert ok_res.workspace_id == str(ws_a)

    # 3. project:ws/KEY cross-workspace bypass blocked in ScopeMode.WORKSPACE & ws-only boundary
    ws_scope = ConnectionScope(ScopeMode.WORKSPACE, workspace_slug="acme", workspace_id=str(ws_a))
    ws_only_boundary = CredentialBoundary(
        scope_tier="workspace",
        surface="agent",
        workspace_allowlist=frozenset({ws_a}),
    )
    cross_ws_calls: tuple[tuple[str, dict[str, Any]], ...] = (
        ("create_ticket", {"parent": "project:evil-ws/KAN"}),
        ("link_objects", {"source": "project:evil-ws/KAN", "target": "KAN-1"}),
        ("link_objects", {"source": "KAN-1", "target": "project:evil-ws/KAN"}),
        ("read_ticket", {"identifier": "project:evil-ws/KAN"}),
        ("complete_work", {"identifiers": ["KAN-1", "project:evil-ws/KAN"]}),
        ("update_ticket", {"ticket": "project:evil-ws/KAN"}),
        ("read_doc", {"id": "project:evil-ws/KAN"}),
        ("read_ticket", {"issue": "project:evil-ws/KAN"}),
        ("read_ticket", {"issue_key": "project:evil-ws/KAN"}),
        ("create_ticket", {"links": [{"target": "project:evil-ws/KAN"}]}),
        ("create_ticket", {"links": [{"source": "project:evil-ws/KAN"}]}),
        ("create_ticket", {"children": [{"summary": "c", "parent": "project:evil-ws/KAN"}]}),
        (
            "create_ticket",
            {"children": [{"summary": "c", "links": [{"target": "project:evil-ws/KAN"}]}]},
        ),
        ("search_tickets", {"query": "parent:project:evil-ws/KAN"}),
        ("search_tickets", {"query": "parent:PROJECT:evil-ws/KAN"}),
    )
    for tool_name, call_args in cross_ws_calls:
        with pytest.raises(KbMcpError) as exc_ws_mode:
            enforce_connection_scope_on_tool_call(tool_name, dict(call_args), ws_scope)
        assert exc_ws_mode.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION, (
            tool_name,
            call_args,
        )
        with pytest.raises(KbMcpError) as exc_ws_bnd:
            enforce_credential_boundary_on_tool_call(tool_name, dict(call_args), ws_only_boundary)
        assert exc_ws_bnd.value.code == McpErrorCode.KEY_SCOPE_VIOLATION, (tool_name, call_args)

    # Matching workspace in project:ws/KEY succeeds in WORKSPACE mode and ws+proj boundary
    enforce_connection_scope_on_tool_call(
        "search_tickets", {"query": "parent:project:acme/KAN"}, ws_scope
    )
    ws_proj_boundary = CredentialBoundary(
        scope_tier="project",
        surface="agent",
        workspace_allowlist=frozenset({ws_a}),
        project_key_allowlist=frozenset({"ALLOWED"}),
    )
    enforce_credential_boundary_on_tool_call(
        "create_ticket", {"parent": f"project:{ws_a}/ALLOWED"}, ws_proj_boundary
    )
    enforce_credential_boundary_on_tool_call(
        "search_tickets", {"query": f"parent:project:{ws_a}/ALLOWED"}, ws_proj_boundary
    )
    for bad_proj_ref in (f"project:{ws_a}/FOREIGN", "project:a/b/c"):
        with pytest.raises(KbMcpError) as exc_bad_pr:
            enforce_credential_boundary_on_tool_call(
                "create_ticket", {"parent": bad_proj_ref}, ws_proj_boundary
            )
        assert exc_bad_pr.value.code == McpErrorCode.KEY_SCOPE_VIOLATION


@pytest.mark.asyncio
async def test_round4_update_ticket_datetime_weak_w_query_priority_and_jwks_bool() -> None:
    """KAN-906 R4: datetime snapshot date, lowercase w/ ETag, priority ctrl, JWKS bool max_keys."""
    from datetime import UTC  # noqa: PLC0415
    from datetime import datetime as dt_datetime  # noqa: PLC0415

    # 1. update_ticket: datetime.datetime snapshot converts via .date() (no TypeError)
    #    and lowercase w/ upstream ETag cleans to bare hex in If-Match header
    sent_headers: list[dict[str, str]] = []
    full_sha = "a" * 64

    async def _r4_handler(method: str, path: str, **kwargs: Any) -> Any:  # noqa: ANN401
        if method == "GET" and path == "/api/v1/issues/KAN-99":
            return {
                "key": "KAN-99",
                "description_markdown": "hello world",
                "etag": f'w/"{full_sha}"',
                "start_date": dt_datetime(2026, 5, 10, 12, 30, tzinfo=UTC),
                "assignees": [],
                "labels": [],
            }
        if method == "PATCH":
            sent_headers.append(dict(kwargs.get("headers") or {}))
            return {"key": "KAN-99", "etag": f'w/"{"b" * 64}"'}
        return {}

    mock_client = MagicMock()
    mock_client.request = AsyncMock(side_effect=_r4_handler)
    tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.AGENT,
            client=mock_client,
            subject_token="t",  # noqa: S106
            session_id="s",
        )
    )
    try:
        # due_date earlier than datetime snapshot start_date -> VALIDATION_FAILED (no TypeError)
        with pytest.raises(KbMcpError) as exc_dt_ord:
            await update_ticket({"identifier": "KAN-99", "due_date": "2026-05-09"})
        assert exc_dt_ord.value.code == McpErrorCode.VALIDATION_FAILED

        # Caller-supplied lowercase weak w/ ETag is rejected
        with pytest.raises(KbMcpError) as exc_weak_w:
            await update_ticket(
                {"identifier": "KAN-99", "description": "new", "if_match": f'w/"{"a" * 12}"'}
            )
        assert exc_weak_w.value.code == McpErrorCode.VALIDATION_FAILED

        # Valid due_date + full description replace with clean hex ETag sends valid quoted If-Match
        res = await update_ticket(
            {
                "identifier": "KAN-99",
                "due_date": "2026-05-12",
                "description": "updated body",
                "etag": "a" * 12,
            }
        )
        assert res["etag"] == "b" * 12
        assert sent_headers[-1]["If-Match"] == f'"{full_sha}"'
    finally:
        reset_current_mcp_context(tok)

    # 2. query_dsl: scalar priority rejects control chars (e.g. "high\n")
    for bad_pri in ("high\n", "high\x00", "urgent\x85", 123):
        with pytest.raises(KbMcpError) as exc_pri:
            normalize_search_tickets_args({"priority": bad_pri})
        assert exc_pri.value.code == McpErrorCode.VALIDATION_FAILED

    # 3. jwks_cache: max_keys rejects bool / non-int
    async def _noop() -> object:
        return {"keys": []}

    for bad_mk in (True, False, 1.5, "4"):
        with pytest.raises(TypeError, match="max_keys"):
            JwksKeyCache(_noop, max_keys=bad_mk)  # type: ignore[arg-type]
