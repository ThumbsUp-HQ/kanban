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
    RemoteSandboxTierBRunner,
)
from kanban.security.lemmas.primitives import CredentialBoundary
from mcp.auth import McpAuthContext
from mcp.context import McpRequestContext, reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.jwks_cache import MAX_CACHED_KEYS, REFRESH_COOLDOWN_S, JwksKeyCache
from mcp.lod import Lod, parse_lod, short_etag
from mcp.query_dsl import (
    MAX_SURROGATE_DEPTH,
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

    # C1 control chars inside raw query string are cleaned safely
    ast_c1 = parse_search_query_dsl("auth\x85token")
    assert ast_c1.text == "auth token"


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
            JwksKeyCache(_noop, ttl_s=bad_val)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="refresh_cooldown_s"):
            JwksKeyCache(_noop, refresh_cooldown_s=bad_val)  # type: ignore[arg-type]
