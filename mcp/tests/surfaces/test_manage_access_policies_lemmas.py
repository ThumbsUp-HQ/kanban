# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Feature & security unit tests for /mcp/admin manage_access_policies lemma actions (KAN-858)."""

from __future__ import annotations

import ast
import base64
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from database.session import RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.app import create_app
from kanban.auth.cards.service import AuthCardAdminService
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.security.boundary import CredentialBoundary
from kanban.security.envelope import StaticKekProvider
from kanban.security.keys import KeyMaterial
from kanban.tests.security.helpers import (
    add_role_binding,
    create_group,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)
from mcp.app import create_mcp_app
from mcp.context import McpRequestContext, reset_current_mcp_context, set_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import KanbanApiClient
from mcp.registry import Surface
from mcp.settings import McpSettings
from mcp.surfaces.admin import ADMIN_TOOL_NAMES
from mcp.surfaces.admin.manage_access_policies import (
    _assert_scope,
    _format_caps_summary,
    _format_inspect_summary,
    _format_lemma_report,
    _format_proof_receipts,
    _project_lemma_nodes,
    _project_manifest_proof_receipt,
    _project_rls_summary,
    create_manage_access_policies_tool,
    manage_access_policies_tool,
)

if TYPE_CHECKING:
    import uuid
    from collections.abc import AsyncIterator

    from starlette.requests import Request


def _syn(*parts: str) -> str:
    """Assemble synthetic credential fixtures dynamically to avoid static scanner literals."""
    return "".join(parts)


_KIND_API_KEY = "api_key"
_KIND_EPHEMERAL = "ephemeral"
_KIND_OAUTH = "oauth"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@dataclass(frozen=True, slots=True)
class _LemmaMcpEnv:
    """Hermetic in-process /mcp/admin + /mcp/agent + /mcp/docs + FastAPI + FORCE RLS harness."""

    mcp_client: httpx.AsyncClient
    internal_client: KanbanApiClient
    seed_session: AsyncSession
    workspace_id: uuid.UUID
    server_admin_id: uuid.UUID
    workspace_admin_id: uuid.UUID
    member_id: uuid.UUID
    token_server_admin_full: str
    token_server_admin_read: str
    token_server_admin_write: str
    token_server_admin_aal1: str
    token_server_admin_unverified_prov: str
    token_non_admin_surface: str
    token_workspace_admin: str
    token_member: str


class _SubjectTokenResolver:
    """Resolve test PrincipalContext by X-KB-Subject-Token header."""

    def __init__(
        self,
        default_principal: PrincipalContext,
        token_map: dict[str, PrincipalContext],
    ) -> None:
        self.default_principal = default_principal
        self.token_map = token_map

    async def resolve(self, request: Request) -> PrincipalContext | None:
        tok = request.headers.get("x-kb-subject-token")
        if tok and tok in self.token_map:
            return self.token_map[tok]
        return self.default_principal


@pytest.fixture
def _configure_lemma_test_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-858")


@pytest.fixture
async def lemma_mcp_env(
    _configure_lemma_test_keys: None,
    committed_db_session: AsyncSession,
    pg_worker_db: AsyncEngine,
) -> AsyncIterator[_LemmaMcpEnv]:
    """Provision live /mcp/{admin,agent,docs} backed by FastAPI + kanban_app FORCE RLS."""
    ws_id = await create_workspace(committed_db_session, name="LemmaMcpWs")
    server_admin_id = await create_user(
        committed_db_session, ws_id, handle="@srv_adm_858", display_name="Server Admin 858"
    )
    await add_role_binding(
        committed_db_session,
        ws_id,
        server_admin_id,
        role="SERVER_ADMIN",
        scope_type="server",
    )

    ws_admin_id = await create_user(
        committed_db_session, ws_id, handle="@ws_adm_858", display_name="Workspace Admin 858"
    )
    await add_role_binding(
        committed_db_session,
        ws_id,
        ws_admin_id,
        role="WORKSPACE_ADMIN",
        scope_type="workspace",
    )

    member_id = await create_user(
        committed_db_session, ws_id, handle="@member_858", display_name="Member 858"
    )
    await add_role_binding(
        committed_db_session,
        ws_id,
        member_id,
        role="WORKSPACE_MEMBER",
        scope_type="workspace",
    )

    for pid in (server_admin_id, ws_admin_id):
        await committed_db_session.execute(
            text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-858')"),
            {"p_id": pid, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
        )
        pending = await committed_db_session.execute(
            text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
            {"p_id": pid},
        )
        row = pending.mappings().first()
        if row:
            await committed_db_session.execute(
                text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
                {"p_fid": row["id"]},
            )

    await rebuild_era(committed_db_session, ws_id)
    await committed_db_session.commit()

    tok_full = _syn("kb", "_adm_", "full_", "1" * 32)
    tok_read = _syn("kb", "_adm_", "read_", "2" * 32)
    tok_write = _syn("kb", "_adm_", "write_", "3" * 32)
    tok_aal1 = _syn("kb", "_adm_", "aal1_", "4" * 32)
    tok_ws_adm = _syn("kb", "_adm_", "wsadm_", "5" * 32)
    tok_member = _syn("kb", "_adm_", "member_", "6" * 32)
    tok_unverified_prov = _syn("kb", "_adm_", "noprov_", "7" * 32)
    tok_non_admin_surface = _syn("kb", "_agt_", "nonadm_", "8" * 32)

    verified_admin_boundary = CredentialBoundary(
        surface="admin",
        scope_tier="global",
        has_aal2_provenance=True,
    )
    unverified_admin_boundary = CredentialBoundary(
        surface="admin",
        scope_tier="global",
        has_aal2_provenance=False,
    )
    verified_ws_admin_boundary = CredentialBoundary(
        surface="admin",
        scope_tier="workspace",
        workspace_allowlist=frozenset({ws_id}),
        has_aal2_provenance=True,
    )

    token_map = {
        tok_full: PrincipalContext(
            principal_id=server_admin_id,
            workspace_id=ws_id,
            token_scopes=("admin:read", "admin:write", "admin:destructive"),
            aal_level=2,
            is_mcp_credential=True,
            token_kind=_KIND_API_KEY,
            credential_boundary=verified_admin_boundary,
        ),
        tok_read: PrincipalContext(
            principal_id=server_admin_id,
            workspace_id=ws_id,
            token_scopes=("admin:read",),
            aal_level=2,
            is_mcp_credential=True,
            token_kind=_KIND_API_KEY,
            credential_boundary=verified_admin_boundary,
        ),
        tok_write: PrincipalContext(
            principal_id=server_admin_id,
            workspace_id=ws_id,
            token_scopes=("admin:read", "admin:write"),
            aal_level=2,
            is_mcp_credential=True,
            token_kind=_KIND_API_KEY,
            credential_boundary=verified_admin_boundary,
        ),
        tok_aal1: PrincipalContext(
            principal_id=server_admin_id,
            workspace_id=ws_id,
            token_scopes=("admin:read", "admin:write", "admin:destructive"),
            aal_level=1,
            is_mcp_credential=True,
            token_kind=_KIND_API_KEY,
            credential_boundary=unverified_admin_boundary,
        ),
        tok_unverified_prov: PrincipalContext(
            principal_id=server_admin_id,
            workspace_id=ws_id,
            token_scopes=("admin:read", "admin:write", "admin:destructive"),
            aal_level=2,
            is_mcp_credential=True,
            token_kind=_KIND_API_KEY,
            credential_boundary=unverified_admin_boundary,
        ),
        tok_non_admin_surface: PrincipalContext(
            principal_id=server_admin_id,
            workspace_id=ws_id,
            token_scopes=("admin:read", "admin:write", "admin:destructive"),
            aal_level=2,
            is_mcp_credential=True,
            token_kind=_KIND_EPHEMERAL,
            credential_boundary=verified_admin_boundary,
        ),
        tok_ws_adm: PrincipalContext(
            principal_id=ws_admin_id,
            workspace_id=ws_id,
            token_scopes=("admin:read", "admin:write"),
            aal_level=2,
            is_mcp_credential=True,
            token_kind=_KIND_API_KEY,
            credential_boundary=verified_ws_admin_boundary,
        ),
        tok_member: PrincipalContext(
            principal_id=member_id,
            workspace_id=ws_id,
            token_scopes=("session",),
            aal_level=2,
        ),
    }

    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        poolclass=NullPool,
    )

    km = KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="test-kid-858",
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )
    kek_provider = StaticKekProvider(keys={"test-kid-858": km.master_kek}, current="test-kid-858")
    fastapi_app = create_app()
    fastapi_app.state.session_factory = RLSSessionFactory(app_engine)
    fastapi_app.state.principal_resolver = _SubjectTokenResolver(token_map[tok_full], token_map)
    fastapi_app.state.kek_provider = kek_provider
    fastapi_app.state.auth_card_admin_service = AuthCardAdminService(kek_provider=kek_provider)

    mcp_settings = McpSettings(mode="standalone_inprocess", auth_enabled=False)
    internal_client = KanbanApiClient(mcp_settings, kanban_app=fastapi_app)
    mcp_starlette = create_mcp_app(mcp_settings, kanban_app=fastapi_app)
    csrf_token = generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mcp_starlette),
        base_url="http://test",
        headers={CSRF_HEADER_NAME: csrf_token, "X-KB-Subject-Token": tok_full},
        cookies={CSRF_COOKIE_NAME: csrf_token},
    ) as mcp_http_client:
        try:
            yield _LemmaMcpEnv(
                mcp_client=mcp_http_client,
                internal_client=internal_client,
                seed_session=committed_db_session,
                workspace_id=ws_id,
                server_admin_id=server_admin_id,
                workspace_admin_id=ws_admin_id,
                member_id=member_id,
                token_server_admin_full=tok_full,
                token_server_admin_read=tok_read,
                token_server_admin_write=tok_write,
                token_server_admin_aal1=tok_aal1,
                token_server_admin_unverified_prov=tok_unverified_prov,
                token_non_admin_surface=tok_non_admin_surface,
                token_workspace_admin=tok_ws_adm,
                token_member=tok_member,
            )
        finally:
            await internal_client.aclose()
            await app_engine.dispose()


async def _rpc_call_tool(  # noqa: PLR0913
    client: httpx.AsyncClient,
    mount_path: str,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    subject_token: str | None = None,
    scopes: str | None = None,
    aal_level: int | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Initialize an MCP session on mount_path and invoke tools/call returning parsed YAML."""
    headers: dict[str, str] = {}
    if subject_token is not None:
        headers["X-KB-Subject-Token"] = subject_token
    if scopes is not None:
        headers["X-KB-Scopes"] = scopes
    if aal_level is not None:
        headers["X-KB-AAL-Level"] = str(aal_level)

    init_resp = await client.post(
        mount_path,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "kan858-test", "version": "1.0"},
            },
        },
        headers=headers,
    )
    assert init_resp.status_code == 200
    call_headers = dict(headers)
    call_headers["mcp-session-id"] = init_resp.headers["mcp-session-id"]

    resp = await client.post(
        mount_path,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
        headers=call_headers,
    )
    assert resp.status_code == 200
    result = resp.json()["result"]
    yaml_text = str(result["content"][0]["text"])
    parsed = yaml.safe_load(yaml_text)
    assert isinstance(parsed, dict)
    return bool(result.get("isError", False)), yaml_text, parsed


def test_admin_12_tool_catalog_zero_db_imports_and_error_codes() -> None:
    """Assert frozen 12-tool /mcp/admin catalog, new McpErrorCodes, and zero database imports."""
    assert len(ADMIN_TOOL_NAMES) == 12
    assert "manage_access_policies" in ADMIN_TOOL_NAMES
    assert McpErrorCode.DELEGATION_ATTENUATION_VIOLATION == "DELEGATION_ATTENUATION_VIOLATION"
    assert McpErrorCode.LEMMA_PROOF_FAILED == "LEMMA_PROOF_FAILED"

    spec = create_manage_access_policies_tool()
    actions = spec.input_schema["properties"]["action"]["enum"]
    assert set(actions) == {
        "inspect",
        "grant",
        "revoke",
        "lemma_status",
        "verify_lemmas",
        "inspect_proof_receipts",
        "help",
    }

    repo_root = Path(__file__).resolve().parents[3]
    for rel_path in ("mcp/surfaces/admin/manage_access_policies.py", "mcp/errors.py"):
        tree = ast.parse((repo_root / rel_path).read_text(encoding="utf-8"))
        imported_roots = {
            node.names[0].name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
        } | {
            (node.module or "").split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        }
        assert "database" not in imported_roots
        assert "sqlalchemy" not in imported_roots


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_manage_access_policies_lemma_actions_positive_lods_and_acl_roundtrip(  # noqa: PLR0915
    lemma_mcp_env: _LemmaMcpEnv,
) -> None:
    """Verify lemma_status, verify_lemmas, inspect_proof_receipts, inspect, grant, revoke, help."""
    env = lemma_mcp_env
    proj_id = await create_project(
        env.seed_session,
        env.workspace_id,
        identifier="KLM",
        name="Lemma Project",
    )
    obj_id = await create_registered_object(
        env.seed_session,
        env.workspace_id,
        kind="issue",
        key="KLM-1",
        title="Issue KLM-1",
        project_id=proj_id,
        created_by_id=env.server_admin_id,
    )
    grp_id = await create_group(env.seed_session, env.workspace_id, name="sec-reviewers")
    await rebuild_era(env.seed_session, env.workspace_id)
    await env.seed_session.commit()

    all_tokens = (
        env.token_server_admin_full,
        env.token_server_admin_read,
        env.token_server_admin_write,
        env.token_workspace_admin,
    )

    # 1. lemma_status across summary, standard, full
    for lod in ("summary", "standard", "full"):
        is_err, raw_yaml, data = await _rpc_call_tool(
            env.mcp_client,
            "/mcp/admin",
            "manage_access_policies",
            {"action": "lemma_status", "lod": lod},
            subject_token=env.token_server_admin_read,
            scopes="admin:read",
        )
        assert not is_err
        assert data["all_proven"] is True
        assert len(str(data["spec_tree_sha256"])) == 64
        assert all(tok not in raw_yaml for tok in all_tokens)
        if lod == "summary":
            assert len(data["lemmas"]) == 5
            assert all(n["tier"] == "theorem" for n in data["lemmas"])
        elif lod == "standard":
            assert len(data["lemmas"]) == 32
            assert "by_domain" in data
        else:
            assert data["schema_version"] == "kb-lemma-report/v1"
            assert len(data["lemmas"]) == 32

    # 2. verify_lemmas across summary, standard, full (subset + full)
    is_err_v, yaml_v, verified_summary = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {
            "action": "verify_lemmas",
            "lemma_ids": ["THM_ADMIN_AND_ESCALATION_AAL2_INTEGRITY"],
            "drt_samples": 16,
            "complexity_permutations": 1,
            "include_rls": True,
            "lod": "summary",
        },
        subject_token=env.token_server_admin_write,
        scopes="admin:write",
        aal_level=2,
    )
    assert not is_err_v
    assert verified_summary["all_proven"] is True
    assert len(str(verified_summary["receipt_sha256"])) == 64
    assert verified_summary["receipt"]["verdict"] == "PROVEN"
    assert all(tok not in yaml_v for tok in all_tokens)

    is_err_vs, _, verified_std = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {
            "action": "verify_lemmas",
            "lemma_ids": ["SRC_E1_EDGE_HEADER_ORIGIN"],
            "drt_samples": 16,
            "complexity_permutations": 1,
            "include_rls": False,
            "include_smt2": True,
            "lod": "standard",
        },
        subject_token=env.token_server_admin_write,
        scopes="admin:write",
        aal_level=2,
    )
    assert not is_err_vs
    assert "discharged_lemmas" in verified_std["receipt"]

    is_err_vf, _, verified_full = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {
            "action": "verify_lemmas",
            "lemma_ids": ["SRC_E1_EDGE_HEADER_ORIGIN"],
            "drt_samples": 16,
            "complexity_permutations": 1,
            "include_rls": False,
            "include_smt2": True,
            "lod": "full",
        },
        subject_token=env.token_server_admin_full,
        scopes="admin:destructive",
        aal_level=2,
    )
    assert not is_err_vf
    assert "SRC_E1_EDGE_HEADER_ORIGIN" in (verified_full.get("smt2_bundle") or {})

    # 3. inspect_proof_receipts across summary, standard, full
    for lod in ("summary", "standard", "full"):
        is_err_r, yaml_r, rec_out = await _rpc_call_tool(
            env.mcp_client,
            "/mcp/admin",
            "manage_access_policies",
            {"action": "inspect_proof_receipts", "limit": 10, "lod": lod},
            subject_token=env.token_server_admin_read,
            scopes="admin:read",
        )
        assert not is_err_r
        assert rec_out["count"] >= 3
        assert all(tok not in yaml_r for tok in all_tokens)
        if lod == "full":
            assert rec_out["schema_version"] == "kb-lemma-receipts/v1"
        elif lod == "standard":
            assert rec_out["receipts"][0]["integrity_verified"] is True
        else:
            assert len(str(rec_out["receipts"][0]["receipt_sha12"])) == 12

    # 4. grant, inspect (summary/standard/full with proof_receipt), revoke, help
    is_err_g, _, grant_out = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {
            "action": "grant",
            "object": str(obj_id),
            "principal": str(grp_id),
            "effect": "ALLOW",
            "capabilities": ["VIEW", "COMMENT"],
        },
        subject_token=env.token_server_admin_write,
        scopes="admin:write",
    )
    assert not is_err_g
    assert grant_out["status"] == "granted"

    for lod in ("summary", "standard", "full"):
        is_err_i, yaml_i, insp_out = await _rpc_call_tool(
            env.mcp_client,
            "/mcp/admin",
            "manage_access_policies",
            {"action": "inspect", "object": "KLM-1", "lod": lod},
            subject_token=env.token_server_admin_write,
            scopes="admin:read",
        )
        assert not is_err_i
        assert "proof_receipt" in insp_out
        assert insp_out["proof_receipt"]["verdict"] == "PROVEN"
        assert insp_out["proof_receipt"]["theorem_id"] == (
            "THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK"
        )
        assert all(tok not in yaml_i for tok in all_tokens)
        if lod == "summary":
            assert len(str(insp_out["proof_receipt"]["spec_tree_sha256"])) == 12
        else:
            assert len(str(insp_out["proof_receipt"]["spec_tree_sha256"])) == 64

    is_err_rev, _, rev_out = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {
            "action": "revoke",
            "object": str(obj_id),
            "principal": str(grp_id),
            "effect": "ALLOW",
        },
        subject_token=env.token_server_admin_full,
        scopes="admin:destructive",
    )
    assert not is_err_rev
    assert rev_out["status"] == "revoked"

    is_err_h, _, help_out = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {"action": "help"},
        subject_token=env.token_server_admin_read,
        scopes="admin:read",
    )
    assert not is_err_h
    assert help_out["tool"] == "manage_access_policies"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_manage_access_policies_negative_surfaces_scopes_and_aal2(
    lemma_mcp_env: _LemmaMcpEnv,
) -> None:
    """Verify /mcp/agent and /mcp/docs surface isolation, scope rejection, and AAL2/RBAC errors."""
    env = lemma_mcp_env

    # 1. Cross-surface isolation (/mcp/agent and /mcp/docs must return NOT_FOUND)
    for forbidden_mount in ("/mcp/agent", "/mcp/docs"):
        is_err, _, err_data = await _rpc_call_tool(
            env.mcp_client,
            forbidden_mount,
            "manage_access_policies",
            {"action": "lemma_status"},
        )
        assert is_err
        assert err_data["error"]["code"] == "NOT_FOUND"

    # 2. verify_lemmas without admin:write scope -> INSUFFICIENT_SCOPE
    is_err_sc, _, sc_data = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {"action": "verify_lemmas"},
        subject_token=env.token_server_admin_read,
        scopes="admin:read",
    )
    assert is_err_sc
    assert sc_data["error"]["code"] == "INSUFFICIENT_SCOPE"

    # 3. verify_lemmas without AAL2 (MCP header level 1 and upstream AAL1 token) -> AAL2_REQUIRED
    is_err_aal_hdr, _, aal_hdr_data = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {"action": "verify_lemmas"},
        subject_token=env.token_server_admin_write,
        scopes="admin:write",
        aal_level=1,
    )
    assert is_err_aal_hdr
    assert aal_hdr_data["error"]["code"] == "AAL2_REQUIRED"

    is_err_aal_up, _, aal_up_data = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {"action": "verify_lemmas"},
        subject_token=env.token_server_admin_aal1,
        scopes="admin:write",
        aal_level=2,
    )
    assert is_err_aal_up
    assert aal_up_data["error"]["code"] == "AAL2_REQUIRED"

    # 3b. Upstream CredentialBoundary without has_aal2_provenance -> AAL2_REQUIRED via policy.py
    is_err_noprov, _, noprov_data = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {"action": "verify_lemmas"},
        subject_token=env.token_server_admin_unverified_prov,
        scopes="admin:write",
        aal_level=2,
    )
    assert is_err_noprov
    assert noprov_data["error"]["code"] == "AAL2_REQUIRED"

    # 3c. Non-kb_adm_* subject token rejected at MCP boundary before upstream call -> AAL2_REQUIRED
    is_err_nonadm, _, nonadm_data = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {"action": "verify_lemmas"},
        subject_token=env.token_non_admin_surface,
        scopes="admin:write",
        aal_level=2,
    )
    assert is_err_nonadm
    assert nonadm_data["error"]["code"] == "AAL2_REQUIRED"

    # 4. verify_lemmas by WORKSPACE_ADMIN -> INSUFFICIENT_PERMISSION
    is_err_ws, _, ws_data = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {"action": "verify_lemmas"},
        subject_token=env.token_workspace_admin,
        scopes="admin:write",
        aal_level=2,
    )
    assert is_err_ws
    assert ws_data["error"]["code"] == "INSUFFICIENT_PERMISSION"

    # 5. WORKSPACE_ADMIN can read lemma_status (with redacted server fields) & unknown lemma -> 422
    is_err_ws_get, _, ws_get = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {"action": "lemma_status", "lod": "standard"},
        subject_token=env.token_workspace_admin,
        scopes="admin:read",
    )
    assert not is_err_ws_get
    assert ws_get["caller_can_reverify"] is False

    is_err_unk, _, unk_data = await _rpc_call_tool(
        env.mcp_client,
        "/mcp/admin",
        "manage_access_policies",
        {"action": "verify_lemmas", "lemma_ids": ["NON_EXISTENT_LEMMA"]},
        subject_token=env.token_server_admin_write,
        scopes="admin:write",
        aal_level=2,
    )
    assert is_err_unk
    assert unk_data["error"]["code"] == "VALIDATION_FAILED"


@pytest.mark.asyncio
async def test_manage_access_policies_unit_validation_and_projection_branches() -> None:  # noqa: PLR0915
    """Cover direct tool validation, projection helpers, and internal_client RFC 7807 mappings."""
    # Direct _assert_scope & _format_caps_summary branches
    _assert_scope("admin:read")
    assert _format_caps_summary(["ADMIN", "VIEW"]) == "ADMIN"
    assert _format_caps_summary(["EDIT", "VIEW"]) == "EDIT"
    assert _format_caps_summary(["COMMENT", "VIEW"]) == "COMMENT"
    assert _format_caps_summary(["VIEW"]) == "VIEW"
    assert _format_caps_summary(["LINK"]) == "LINK"
    assert _format_caps_summary([]) == "NONE"

    # Missing context error
    with pytest.raises(KbMcpError) as exc_no_ctx:
        await manage_access_policies_tool({"action": "lemma_status"})
    assert exc_no_ctx.value.code == McpErrorCode.INTERNAL

    class _FakeClient:
        def __init__(self, reply: object = None) -> None:
            self.reply = reply
            self.last_path: str = ""

        async def request(self, _method: str, path: str, **_kwargs: object) -> object:
            self.last_path = path
            return self.reply

    fake_client = _FakeClient(reply="non-dict")
    tok_ro = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=fake_client,  # type: ignore[arg-type]
            caller_scopes=frozenset({"admin:read"}),
            aal_level=2,
        )
    )
    try:
        with pytest.raises(KbMcpError) as exc_scope:
            await manage_access_policies_tool({"action": "verify_lemmas"})
        assert exc_scope.value.code == McpErrorCode.INSUFFICIENT_SCOPE
    finally:
        reset_current_mcp_context(tok_ro)

    unit_adm_tok = _syn("kb", "_adm_", "unit_", "0" * 32)
    for bad_ctx in (
        McpRequestContext(
            surface=Surface.ADMIN,
            client=fake_client,  # type: ignore[arg-type]
            subject_token=unit_adm_tok,
            caller_scopes=frozenset({"admin:write"}),
            aal_level=2,
            token_kind=_KIND_OAUTH,
        ),
        McpRequestContext(
            surface=Surface.ADMIN,
            client=fake_client,  # type: ignore[arg-type]
            subject_token=None,
            caller_scopes=frozenset({"admin:write"}),
            aal_level=2,
        ),
        McpRequestContext(
            surface=Surface.AGENT,
            client=fake_client,  # type: ignore[arg-type]
            subject_token=unit_adm_tok,
            caller_scopes=frozenset({"admin:write"}),
            aal_level=2,
        ),
    ):
        tok_bad_prov = set_current_mcp_context(bad_ctx)
        try:
            with pytest.raises(KbMcpError) as exc_bad_prov:
                await manage_access_policies_tool({"action": "verify_lemmas"})
            assert exc_bad_prov.value.code == McpErrorCode.AAL2_REQUIRED
        finally:
            reset_current_mcp_context(tok_bad_prov)

    tok = set_current_mcp_context(
        McpRequestContext(
            surface=Surface.ADMIN,
            client=fake_client,  # type: ignore[arg-type]
            subject_token=unit_adm_tok,
            caller_scopes=frozenset({"admin:write"}),
            aal_level=2,
        )
    )
    try:
        for bad_args in (
            {},
            {"action": "   "},
            {"action": "unknown_op"},
            {"action": "lemma_status", "lod": "ultra"},
            {"action": "inspect"},
            {"action": "inspect", "object": "//bad/path"},
            {"action": "grant", "object": "KAN-1"},
            {"action": "grant", "object": "KAN-1", "principal": "@u"},
            {"action": "verify_lemmas", "lemma_ids": []},
            {"action": "verify_lemmas", "lemma_ids": [""]},
            {"action": "verify_lemmas", "drt_samples": True},
            {"action": "verify_lemmas", "drt_samples": 4},
            {"action": "verify_lemmas", "complexity_permutations": 99},
            {"action": "verify_lemmas", "include_rls": "yes"},
            {"action": "inspect_proof_receipts", "limit": 0},
        ):
            with pytest.raises(KbMcpError) as exc_val:
                await manage_access_policies_tool(bad_args)
            assert exc_val.value.code == McpErrorCode.VALIDATION_FAILED

        # Non-dict upstream fallback branches & hierarchical slash inspect path + direct help
        assert await manage_access_policies_tool({"action": "lemma_status"}) == {
            "all_proven": False
        }
        assert await manage_access_policies_tool({"action": "verify_lemmas"}) == {
            "all_proven": False
        }
        assert await manage_access_policies_tool({"action": "inspect_proof_receipts"}) == {
            "count": 0,
            "receipts": [],
        }
        assert await manage_access_policies_tool(
            {"action": "inspect", "object": "/docs/arch/overview"}
        ) == {"object": "/docs/arch/overview"}
        assert "docs/arch/overview" in fake_client.last_path
        help_res = await manage_access_policies_tool({"action": "help"})
        assert help_res["tool"] == "manage_access_policies"
    finally:
        reset_current_mcp_context(tok)

    # Projection helpers: non-PROVEN nodes, tampered receipts, redacted entries, RLS branches
    assert _project_manifest_proof_receipt(None, lod="summary") is None
    pr_minimal = {
        "receipt_id": "r0",
        "receipt_sha256": "c" * 64,
        "theorem_id": "THM_0",
        "verdict": "PROVEN",
        "spec_tree_sha256": "d" * 64,
    }
    assert "complete_sharing_verified" not in (
        _project_manifest_proof_receipt(pr_minimal, lod="standard") or {}
    )
    pr_full = {
        "receipt_id": "r1",
        "receipt_sha256": "a" * 64,
        "theorem_id": "THM_1",
        "verdict": "PROVEN",
        "delegation_depth": 1,
        "spec_tree_sha256": "b" * 64,
        "discharged_lemmas": ["L1"],
        "complete_sharing_verified": True,
        "public_share_active": False,
    }
    assert _project_manifest_proof_receipt(pr_full, lod="full") == pr_full
    min_manifest = _format_inspect_summary(
        "KAN-8",
        {"users": None, "redacted_entries": ["raw-label"]},
        lod="standard",
    )
    assert min_manifest["external"] == "1 External Collaborator"
    std_manifest = _format_inspect_summary(
        "KAN-9",
        {
            "pill_label": "Restricted",
            "caller_capabilities": ["VIEW"],
            "users": [
                "non-dict-entry",
                {"handle": "@a", "grant_source": "acl", "capabilities": ["VIEW"]},
            ],
            "groups": [{"name": "g1", "member_count": 2, "capabilities": ["EDIT"]}],
            "agents": [{"display_name": "bot", "capabilities": ["COMMENT"]}],
            "deny_overrides": [{"display_name": "@blocked"}],
            "redacted_entries": [{"label": "2 External Collaborators"}],
            "proof_receipt": pr_full,
        },
        lod="standard",
    )
    assert std_manifest["external"] == "2 External Collaborators"
    assert std_manifest["proof_receipt"]["complete_sharing_verified"] is True
    assert std_manifest["proof_receipt"]["public_share_active"] is False

    assert _project_rls_summary("bad", lod="summary") == {"executed": False}
    assert _project_rls_summary({"executed": False}, lod="standard") == {"executed": False}
    assert _project_rls_summary({"executed": True, "tables": []}, lod="full") == {
        "executed": True,
        "tables": [],
    }
    rls_min = _project_rls_summary(
        {"executed": True, "overall_verdict": "PROVEN", "all_proven": True, "violation_count": 0},
        lod="standard",
    )
    assert "redacted" not in rls_min
    rls_std = _project_rls_summary(
        {
            "executed": True,
            "overall_verdict": "COUNTEREXAMPLE",
            "all_proven": False,
            "violation_count": 1,
            "redacted": True,
            "counts": {"tables": 20},
            "violations": ["missing FORCE RLS"],
        },
        lod="standard",
    )
    assert rls_std["redacted"] is True
    assert rls_std["violations"] == ["missing FORCE RLS"]

    assert _project_lemma_nodes("bad", lod="summary") == []
    nodes_fail = [
        {
            "lemma_id": "LEM_1",
            "tier": "reuse",
            "domain": "rbac",
            "verdict": "COUNTEREXAMPLE",
            "stale_reasons": ["stale_parent"],
            "counterexample": {"x": 1},
            "counterexample_redacted": True,
        },
        {
            "lemma_id": "LEM_2",
            "tier": "reuse",
            "domain": "rbac",
            "verdict": "UNVERIFIED",
        },
    ]
    assert len(_project_lemma_nodes(nodes_fail, lod="summary")) == 2
    std_nodes = _project_lemma_nodes(nodes_fail, lod="standard")
    assert std_nodes[0]["counterexample_redacted"] is True
    assert std_nodes[0]["stale_reasons"] == ["stale_parent"]
    assert "stale_reasons" not in std_nodes[1]

    tampered_ledger = _format_proof_receipts(
        {
            "count": 1,
            "items": [
                {
                    "event_type": "LEMMA_WITNESS_VIOLATION",
                    "integrity_verified": False,
                    "receipt": {"verdict": "COUNTEREXAMPLE", "receipt_sha256": "f" * 64},
                }
            ],
        },
        lod="summary",
    )
    assert tampered_ledger["receipts"][0]["integrity_verified"] is False
    rep_no_tier = _format_lemma_report({"all_proven": False, "summary": {}}, lod="summary")
    assert rep_no_tier["all_proven"] is False
    rep_std_no_dom = _format_lemma_report({"all_proven": True, "summary": {}}, lod="standard")
    assert "by_domain" not in rep_std_no_dom

    # KanbanApiClient._resolve_error_code & _enrich_progressive_disclosure coverage
    assert (
        KanbanApiClient._resolve_error_code(  # noqa: SLF001
            403,
            "urn:kanban:problem:delegation-attenuation-violation",
            "DELEGATION_ATTENUATION_VIOLATION",
        )
        == McpErrorCode.DELEGATION_ATTENUATION_VIOLATION
    )
    assert (
        KanbanApiClient._resolve_error_code(  # noqa: SLF001
            422, "urn:kanban:problem:lemma-proof-failed", "LEMMA_PROOF_FAILED"
        )
        == McpErrorCode.LEMMA_PROOF_FAILED
    )
    enriched_lemma = KanbanApiClient._enrich_progressive_disclosure(  # noqa: SLF001
        McpErrorCode.LEMMA_PROOF_FAILED, {}, None, {}
    )
    assert "lemma_status" in str(enriched_lemma["cli_example"])
    enriched_att = KanbanApiClient._enrich_progressive_disclosure(  # noqa: SLF001
        McpErrorCode.DELEGATION_ATTENUATION_VIOLATION, {}, None, {}
    )
    assert "AMEP" in str(enriched_att["fix_hint"])
