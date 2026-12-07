# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-788 (SEC-DBRLS-008, CWE-863).

Covers all 4 mandatory test categories:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (app_current_workspace_id() IS NULL across 14 tables + empty allowlist)
3. Environment & Mode Compatibility Parity (Global/Workspace/Project allowlist tiers, SERVER_ADMIN)
4. Resource, Concurrency & Boundary Limits (NONE sentinel SQL safety, SAVEPOINT rollback)
"""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from database.rls.context import RLSContext, bind_rls_context, bind_rls_context_sync
from database.tests.test_p1_14_rls_policies import (
    _create_project,
    _create_user,
    _create_workspace,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult, Result
    from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class _BoundaryStub:
    """Minimal duck-typed CredentialBoundary matching kanban.security.boundary attributes."""

    scope_tier: str = "workspace"
    workspace_allowlist: frozenset[uuid.UUID] | None = frozenset()
    project_allowlist: frozenset[uuid.UUID] | None = frozenset()
    capability_mask: int = 255


def _rc(result: Result[Any]) -> int:
    """Return integer rowcount from a DML SQLAlchemy Result."""
    return int(cast("CursorResult[Any]", result).rowcount or 0)


async def _seed_workspace_bundle(session: AsyncSession, slug_prefix: str) -> dict[str, Any]:
    """Seed one isolated workspace with admin, member, project, issue, and all 14 target tables."""
    ws_id = await _create_workspace(session, f"{slug_prefix}-{uuid.uuid4().hex[:6]}")
    _, admin_id = await _create_user(session, ws_id, f"{slug_prefix}_admin")
    _, member_id = await _create_user(session, ws_id, f"{slug_prefix}_member")

    await session.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws, :pid, 'WORKSPACE_ADMIN', 'workspace', NULL)"
        ),
        {"ws": ws_id, "pid": admin_id},
    )
    await session.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws, :pid, 'WORKSPACE_MEMBER', 'workspace', NULL)"
        ),
        {"ws": ws_id, "pid": member_id},
    )

    proj_ident = f"K{uuid.uuid4().hex[:3].upper()}"
    proj_id, state_todo, prio_id = await _create_project(session, ws_id, admin_id, proj_ident)
    seq = await session.scalar(text("SELECT allocate_issue_sequence(:proj)"), {"proj": proj_id})
    issue_id = await session.scalar(
        text(
            "SELECT register_object('issue'::object_kind, :ws, :proj, :ckey, 'Sec008 Issue', :uid)"
        ),
        {"ws": ws_id, "proj": proj_id, "ckey": f"{proj_ident}-{seq}", "uid": admin_id},
    )
    assert isinstance(issue_id, uuid.UUID)
    await session.execute(
        text(
            "INSERT INTO issues ("
            "  id, workspace_id, project_id, sequence_id, summary,"
            "  description_markdown, state_id, priority_id,"
            "  created_by_id, original_created_by_id, board_rank"
            ") VALUES ("
            "  :id, :ws, :proj, :seq, 'Sec008 Issue', 'Body', :st, :pr, :uid, :uid, '0|i00000:'"
            ")"
        ),
        {
            "id": issue_id,
            "ws": ws_id,
            "proj": proj_id,
            "seq": seq,
            "st": state_todo,
            "pr": prio_id,
            "uid": admin_id,
        },
    )

    # 1. activity_record_keys
    act_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO activity_record_keys ("
            "  workspace_id, activity_id, object_id, actor_id, wrapped_dek, dek_nonce, dek_kid"
            ") VALUES (:ws, :act, :obj, :actor, :dek, :nonce, 'kek-v1')"
        ),
        {
            "ws": ws_id,
            "act": act_id,
            "obj": issue_id,
            "actor": admin_id,
            "dek": os.urandom(32),
            "nonce": os.urandom(12),
        },
    )

    # 2. workload_identity_policies & 3. workload_jti_replays
    pol_id = uuid.uuid4()
    pol_client_id = f"aud-{pol_id.hex[:12]}"
    await session.execute(
        text(
            "INSERT INTO workload_identity_policies ("
            "  id, workspace_id, name, issuer, client_id, subject_pattern,"
            "  surface, scopes, is_enabled, created_by_id"
            ") VALUES ("
            "  :id, :ws, 'gh-ci', 'https://token.actions.githubusercontent.com',"
            "  :cid, 'repo:org/*', 'agent', ARRAY['agent:read'], true, :uid"
            ")"
        ),
        {"id": pol_id, "ws": ws_id, "cid": pol_client_id, "uid": admin_id},
    )
    jti_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO workload_jti_replays (id, workspace_id, policy_id, jti, expires_at) "
            "VALUES (:id, :ws, :pid, :jti, clock_timestamp() + interval '1 hour')"
        ),
        {"id": jti_id, "ws": ws_id, "pid": pol_id, "jti": f"jti-{uuid.uuid4().hex}"},
    )

    # 4-6. rbac_roles, rbac_role_permissions, principal_role_labels
    await session.execute(text("SELECT seed_workspace_rbac_roles(:ws)"), {"ws": ws_id})
    role_id = await session.scalar(
        text("SELECT id FROM rbac_roles WHERE workspace_id = :ws AND slug = 'users' LIMIT 1"),
        {"ws": ws_id},
    )
    assert isinstance(role_id, uuid.UUID)
    await session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_migrator"))
    await session.execute(
        text(
            "INSERT INTO principal_role_labels (workspace_id, principal_id, role_id) "
            "VALUES (:ws, :pid, :rid) ON CONFLICT DO NOTHING"
        ),
        {"ws": ws_id, "pid": member_id, "rid": role_id},
    )
    await session.execute(text("RESET SESSION AUTHORIZATION"))

    # 7-12. OAuth tables
    oauth_client_uuid = uuid.uuid4()
    oauth_client_str = f"cli-{uuid.uuid4().hex[:10]}"
    await session.execute(
        text(
            "INSERT INTO oauth_clients ("
            "  id, client_id, client_name, client_type, redirect_uris, status, workspace_id"
            ") VALUES ("
            "  :id, :cid, 'Test OAuth', 'public', ARRAY['https://localhost/cb'], 'active', :ws"
            ")"
        ),
        {"id": oauth_client_uuid, "cid": oauth_client_str, "ws": ws_id},
    )
    grant_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO oauth_grants ("
            "  id, workspace_id, principal_id, client_id, surface, scopes"
            ") VALUES (:id, :ws, :pid, :cid, 'agent', ARRAY['agent:read'])"
        ),
        {"id": grant_id, "ws": ws_id, "pid": member_id, "cid": oauth_client_uuid},
    )
    code_sha = hashlib.sha256(f"code-{ws_id}".encode()).digest()
    code_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO oauth_authorization_codes ("
            "  id, code_sha256, grant_id, client_id, principal_id, workspace_id,"
            "  code_challenge, code_challenge_method, resource, redirect_uri,"
            "  surface, scopes, expires_at"
            ") VALUES ("
            "  :id, :sha, :gid, :cid, :pid, :ws, 'ch', 'S256',"
            "  'https://localhost/mcp/agent', 'https://localhost/cb',"
            "  'agent', ARRAY['agent:read'], clock_timestamp() + interval '10 minutes'"
            ")"
        ),
        {
            "id": code_id,
            "sha": code_sha,
            "gid": grant_id,
            "cid": oauth_client_uuid,
            "pid": member_id,
            "ws": ws_id,
        },
    )
    rt_sha = hashlib.sha256(f"rt-{ws_id}".encode()).digest()
    rt_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO oauth_refresh_tokens ("
            "  id, token_sha256, grant_id, workspace_id, client_id, principal_id, expires_at"
            ") VALUES ("
            "  :id, :sha, :gid, :ws, :cid, :pid, clock_timestamp() + interval '7 days'"
            ")"
        ),
        {
            "id": rt_id,
            "sha": rt_sha,
            "gid": grant_id,
            "ws": ws_id,
            "cid": oauth_client_uuid,
            "pid": member_id,
        },
    )
    rev_jti = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO oauth_revoked_jtis (jti, grant_id, workspace_id, expires_at) "
            "VALUES (:jti, :gid, :ws, clock_timestamp() + interval '1 hour')"
        ),
        {"jti": rev_jti, "gid": grant_id, "ws": ws_id},
    )
    dev_sha = hashlib.sha256(f"dev-{ws_id}".encode()).digest()
    dev_id = uuid.uuid4()
    # Base-20 consonant-safe user_code (BCDFGHJKLMNPQRSTVWXZ)
    letters = "BCDFGHJKLMNPQRSTVWXZ"
    uc_chars = [letters[b % len(letters)] for b in dev_id.bytes[:8]]
    user_code = f"{''.join(uc_chars[:4])}-{''.join(uc_chars[4:8])}"
    await session.execute(
        text(
            "INSERT INTO oauth_device_codes ("
            "  id, device_code_sha256, user_code, client_id, workspace_id, resource,"
            "  surface, requested_scopes, status, expires_at"
            ") VALUES ("
            "  :id, :sha, :uc, :cid, :ws, 'https://localhost/mcp/agent',"
            "  'agent', ARRAY['agent:read'], 'pending', clock_timestamp() + interval '10 minutes'"
            ")"
        ),
        {"id": dev_id, "sha": dev_sha, "uc": user_code, "cid": oauth_client_uuid, "ws": ws_id},
    )

    # 13. mcp_ephemeral_tokens
    eph_sha = hashlib.sha256(f"eph-{ws_id}".encode()).digest()
    eph_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO mcp_ephemeral_tokens ("
            "  id, workspace_id, execution_id, invoking_principal_id, agent_principal_id,"
            "  project_id, token_sha256, allowed_tools, max_calls, expires_at"
            ") VALUES ("
            "  :id, :ws, :exec_id, :pid, :pid, :proj, :sha, ARRAY['read_ticket'], 5,"
            "  clock_timestamp() + interval '60 seconds'"
            ")"
        ),
        {
            "id": eph_id,
            "ws": ws_id,
            "exec_id": uuid.uuid4(),
            "pid": member_id,
            "proj": proj_id,
            "sha": eph_sha,
        },
    )

    # 14. notifications
    notif_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO notifications ("
            "  id, workspace_id, recipient_principal_id, issue_id, activity_record_id, event_type"
            ") VALUES (:id, :ws, :pid, :issue_id, :act_id, 'ISSUE_CREATED')"
        ),
        {"id": notif_id, "ws": ws_id, "pid": member_id, "issue_id": issue_id, "act_id": act_id},
    )

    await session.execute(text("SELECT rebuild_effective_access_for_workspace(:ws)"), {"ws": ws_id})

    return {
        "ws_id": ws_id,
        "admin_id": admin_id,
        "member_id": member_id,
        "proj_id": proj_id,
        "issue_id": issue_id,
        "act_id": act_id,
        "pol_id": pol_id,
        "pol_client_id": pol_client_id,
        "jti_id": jti_id,
        "role_id": role_id,
        "oauth_client_uuid": oauth_client_uuid,
        "oauth_client_str": oauth_client_str,
        "grant_id": grant_id,
        "code_sha": code_sha,
        "rt_sha": rt_sha,
        "dev_sha": dev_sha,
        "user_code": user_code,
        "eph_sha": eph_sha,
        "eph_id": eph_id,
        "notif_id": notif_id,
    }


async def _bind_unbound_or_rejected(
    session: AsyncSession,
    *,
    principal_id: str = "",
    workspace_id: str = "",
    credential_workspaces: str = "",
    credential_projects: str = "",
) -> None:
    """Bind raw transaction-local GUCs directly for negative/unbound SQL tests."""
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :pid, true), "
            "set_config('app.workspace_id', :ws, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.credential_workspaces', :cw, true), "
            "set_config('app.credential_projects', :cp, true)"
        ),
        {
            "pid": principal_id,
            "ws": workspace_id,
            "cw": credential_workspaces,
            "cp": credential_projects,
        },
    )


# =============================================================================
# Category 1: Authorized Happy-Path Non-Regression
# =============================================================================


async def test_authorized_workspace_scoped_access_and_preauth_rpcs(
    db_session: AsyncSession,
) -> None:
    """Authorized workspace admins/members and pre-auth SECURITY DEFINER RPCs succeed."""
    a = await _seed_workspace_bundle(db_session, "pos-a")
    b = await _seed_workspace_bundle(db_session, "pos-b")

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=a["admin_id"], workspace_id=a["ws_id"], aal_level=2),
    )

    # Admin reads own workspace activity key and shreds own workspace DEK
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM activity_record_keys WHERE workspace_id = :ws"),
            {"ws": a["ws_id"]},
        )
    ) == 1
    assert (
        _rc(
            await db_session.execute(
                text(
                    "UPDATE activity_record_keys "
                    "SET wrapped_dek = NULL, dek_nonce = NULL, shredded_at = clock_timestamp() "
                    "WHERE activity_id = :aid"
                ),
                {"aid": a["act_id"]},
            )
        )
        == 1
    )

    # Cannot see or shred workspace B
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM activity_record_keys WHERE workspace_id = :ws"),
            {"ws": b["ws_id"]},
        )
    ) == 0
    assert (
        _rc(
            await db_session.execute(
                text(
                    "UPDATE activity_record_keys SET shredded_at = clock_timestamp() "
                    "WHERE activity_id = :aid"
                ),
                {"aid": b["act_id"]},
            )
        )
        == 0
    )

    # Admin reads workload_identity_policies & rbac_roles & oauth_grants in own workspace only
    assert (await db_session.scalar(text("SELECT count(*) FROM workload_identity_policies"))) == 1
    assert (await db_session.scalar(text("SELECT count(*) FROM oauth_grants"))) == 1
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM rbac_roles WHERE workspace_id = :ws"),
            {"ws": b["ws_id"]},
        )
    ) == 0

    # Pre-auth SECURITY DEFINER RPCs succeed from unbound session without exposing other tenants
    await _bind_unbound_or_rejected(db_session)
    eph_row = (
        await db_session.execute(
            text("SELECT workspace_id, project_id FROM introspect_ephemeral_mcp_token(:sha)"),
            {"sha": a["eph_sha"]},
        )
    ).first()
    assert eph_row is not None
    assert eph_row[0] == a["ws_id"]

    consumed = (
        await db_session.execute(
            text("SELECT calls_used FROM consume_ephemeral_mcp_token(:sha, 'read_ticket')"),
            {"sha": a["eph_sha"]},
        )
    ).first()
    assert consumed is not None
    assert consumed[0] == 1

    code_ctx = (
        await db_session.execute(
            text("SELECT workspace_id, principal_id FROM resolve_oauth_code_context(:sha)"),
            {"sha": a["code_sha"]},
        )
    ).first()
    assert code_ctx == (a["ws_id"], a["member_id"])

    rt_ctx = (
        await db_session.execute(
            text("SELECT workspace_id, principal_id FROM resolve_oauth_refresh_context(:sha)"),
            {"sha": a["rt_sha"]},
        )
    ).first()
    assert rt_ctx == (a["ws_id"], a["member_id"])

    cli_row = (
        await db_session.execute(
            text("SELECT workspace_id, status FROM lookup_oauth_client_by_client_id(:cid)"),
            {"cid": a["oauth_client_str"]},
        )
    ).first()
    assert cli_row == (a["ws_id"], "active")

    pol_rows = (
        await db_session.execute(
            text("SELECT id FROM lookup_enabled_workload_policies(:iss, :cid, NULL)"),
            {
                "iss": "https://token.actions.githubusercontent.com",
                "cid": a["pol_client_id"],
            },
        )
    ).all()
    assert [r[0] for r in pol_rows] == [a["pol_id"]]

    new_jti = await db_session.scalar(
        text("SELECT record_workload_jti_replay(:ws, :pid, :jti, :exp)"),
        {
            "ws": a["ws_id"],
            "pid": a["pol_id"],
            "jti": "fresh-jti-1",
            "exp": datetime.now(UTC) + timedelta(minutes=10),
        },
    )
    assert isinstance(new_jti, uuid.UUID)
    # Replay returns NULL
    dup_jti = await db_session.scalar(
        text("SELECT record_workload_jti_replay(:ws, :pid, :jti, :exp)"),
        {
            "ws": a["ws_id"],
            "pid": a["pol_id"],
            "jti": "fresh-jti-1",
            "exp": datetime.now(UTC) + timedelta(minutes=10),
        },
    )
    assert dup_jti is None


# =============================================================================
# Category 2: Exploit / Bypass Closure (SEC-DBRLS-008)
# =============================================================================


async def test_exploit_unbound_and_rejected_workspace_fail_closed_across_14_tables(
    db_session: AsyncSession,
) -> None:
    """All 14 tables return 0 rows and block DML when workspace is unbound or boundary-rejected."""
    a = await _seed_workspace_bundle(db_session, "exp-a")
    b = await _seed_workspace_bundle(db_session, "exp-b")

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    tables_14 = (
        ("activity_record_keys", text("SELECT count(*) FROM activity_record_keys")),
        ("workload_identity_policies", text("SELECT count(*) FROM workload_identity_policies")),
        ("workload_jti_replays", text("SELECT count(*) FROM workload_jti_replays")),
        ("rbac_roles", text("SELECT count(*) FROM rbac_roles")),
        ("rbac_role_permissions", text("SELECT count(*) FROM rbac_role_permissions")),
        ("principal_role_labels", text("SELECT count(*) FROM principal_role_labels")),
        ("oauth_clients", text("SELECT count(*) FROM oauth_clients")),
        ("oauth_grants", text("SELECT count(*) FROM oauth_grants")),
        ("oauth_authorization_codes", text("SELECT count(*) FROM oauth_authorization_codes")),
        ("oauth_refresh_tokens", text("SELECT count(*) FROM oauth_refresh_tokens")),
        ("oauth_revoked_jtis", text("SELECT count(*) FROM oauth_revoked_jtis")),
        ("oauth_device_codes", text("SELECT count(*) FROM oauth_device_codes")),
        ("mcp_ephemeral_tokens", text("SELECT count(*) FROM mcp_ephemeral_tokens")),
        ("notifications", text("SELECT count(*) FROM notifications")),
    )

    scenarios = [
        # (a) Completely unbound workspace & principal
        {"principal_id": "", "workspace_id": "", "credential_workspaces": ""},
        # (b) Authenticated user in ws_a whose credential_workspaces only allows ws_b
        #     -> app_current_workspace_id() returns NULL!
        {
            "principal_id": str(a["admin_id"]),
            "workspace_id": str(a["ws_id"]),
            "credential_workspaces": str(b["ws_id"]),
        },
        # (c) Empty workspace allowlist sentinel 'NONE'
        {
            "principal_id": str(a["admin_id"]),
            "workspace_id": str(a["ws_id"]),
            "credential_workspaces": "NONE",
        },
    ]

    for sc in scenarios:
        await _bind_unbound_or_rejected(
            db_session,
            principal_id=sc["principal_id"],
            workspace_id=sc["workspace_id"],
            credential_workspaces=sc["credential_workspaces"],
        )

        for tbl, count_stmt in tables_14:
            cnt = await db_session.scalar(count_stmt)
            assert cnt == 0, f"Table {tbl} leaked {cnt} rows under {sc}"

        # Destructive crypto-shredding via activity_record_keys_update_rls MUST affect 0 rows
        assert (
            _rc(
                await db_session.execute(
                    text("UPDATE activity_record_keys SET shredded_at = clock_timestamp()")
                )
            )
            == 0
        )

        # Direct INSERT into notifications / oauth_grants / workload_identity_policies MUST fail
        with pytest.raises(DBAPIError):
            async with db_session.begin_nested():
                await db_session.execute(
                    text(
                        "INSERT INTO notifications ("
                        "  workspace_id, recipient_principal_id, issue_id,"
                        "  activity_record_id, event_type"
                        ") VALUES (:ws, :pid, :iss, :act, 'ISSUE_CREATED')"
                    ),
                    {
                        "ws": a["ws_id"],
                        "pid": a["member_id"],
                        "iss": a["issue_id"],
                        "act": a["act_id"],
                    },
                )
        with pytest.raises(DBAPIError):
            async with db_session.begin_nested():
                await db_session.execute(
                    text(
                        "INSERT INTO oauth_grants ("
                        "  workspace_id, principal_id, client_id, surface, scopes"
                        ") VALUES (:ws, :pid, :cid, 'admin', ARRAY['admin:write'])"
                    ),
                    {
                        "ws": a["ws_id"],
                        "pid": a["member_id"],
                        "cid": a["oauth_client_uuid"],
                    },
                )
        with pytest.raises(DBAPIError):
            async with db_session.begin_nested():
                await db_session.execute(
                    text(
                        "INSERT INTO workload_identity_policies ("
                        "  workspace_id, name, issuer, client_id, subject_pattern, surface"
                        ") VALUES (:ws, 'evil', 'https://evil.example', 'x', '*', 'agent')"
                    ),
                    {"ws": a["ws_id"]},
                )


async def test_exploit_empty_frozenset_allowlist_serializes_none_and_denies_all(
    db_session: AsyncSession,
) -> None:
    """Empty frozenset() allowlists serialize to 'NONE' instead of '' and deny all rows."""
    a = await _seed_workspace_bundle(db_session, "empty-allow")

    # 1. Workspace-scoped CredentialBoundary with empty workspace_allowlist -> 'NONE'
    ctx_ws_empty = RLSContext(
        principal_id=a["admin_id"],
        workspace_id=a["ws_id"],
        aal_level=2,
        credential_boundary=_BoundaryStub(
            scope_tier="workspace",
            workspace_allowlist=frozenset(),
            project_allowlist=frozenset(),
        ),
    )
    # 2. Project-scoped CredentialBoundary with empty project_allowlist -> 'NONE'
    ctx_proj_empty = RLSContext(
        principal_id=a["admin_id"],
        workspace_id=a["ws_id"],
        aal_level=2,
        credential_boundary=_BoundaryStub(
            scope_tier="project",
            workspace_allowlist=frozenset({a["ws_id"]}),
            project_allowlist=frozenset(),
        ),
    )
    # 3. Direct empty frozenset() passed directly on RLSContext
    ctx_direct_ws_empty = RLSContext(
        principal_id=a["admin_id"],
        workspace_id=a["ws_id"],
        credential_workspaces=frozenset(),
    )
    ctx_direct_proj_empty = RLSContext(
        principal_id=a["admin_id"],
        workspace_id=a["ws_id"],
        credential_projects=frozenset(),
    )

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    for ctx in (ctx_ws_empty, ctx_direct_ws_empty):
        await bind_rls_context(db_session, ctx)
        assert (
            await db_session.scalar(
                text("SELECT current_setting('app.credential_workspaces', true)")
            )
        ) == "NONE"
        assert (await db_session.scalar(text("SELECT app_current_workspace_id()"))) is None
        assert (
            await db_session.scalar(
                text("SELECT app_principal_has_role(NULL, ARRAY['WORKSPACE_ADMIN'])")
            )
        ) is False
        assert (await db_session.scalar(text("SELECT count(*) FROM oauth_grants"))) == 0
        assert (await db_session.scalar(text("SELECT count(*) FROM issues"))) == 0

    for ctx in (ctx_proj_empty, ctx_direct_proj_empty):
        await bind_rls_context(db_session, ctx)
        assert (
            await db_session.scalar(text("SELECT current_setting('app.credential_projects', true)"))
        ) == "NONE"
        assert (
            await db_session.scalar(
                text(
                    "SELECT app_principal_has_role("
                    "  :proj, ARRAY['WORKSPACE_ADMIN', 'PROJECT_ADMIN']"
                    ")"
                ),
                {"proj": a["proj_id"]},
            )
        ) is False
        assert (
            await db_session.scalar(
                text("SELECT app_has_object_capability(:proj, 1)"),
                {"proj": a["proj_id"]},
            )
        ) is False
        assert (await db_session.scalar(text("SELECT count(*) FROM issues"))) == 0


# =============================================================================
# Category 3: Environment & Mode Compatibility Parity
# =============================================================================


async def test_environment_parity_global_and_workspace_tiers_and_server_admin(
    db_session: AsyncSession,
) -> None:
    """Global-tier, workspace-tier, and SERVER_ADMIN sessions remain functional."""
    a = await _seed_workspace_bundle(db_session, "par-a")
    b = await _seed_workspace_bundle(db_session, "par-b")

    # Promote a['admin_id'] to SERVER_ADMIN
    await db_session.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws, :pid, 'SERVER_ADMIN', 'server', NULL)"
        ),
        {"ws": a["ws_id"], "pid": a["admin_id"]},
    )

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # 1. Global-tier CredentialBoundary keeps both allowlists unrestricted ('')
    ctx_global = RLSContext(
        principal_id=a["admin_id"],
        workspace_id=a["ws_id"],
        aal_level=2,
        credential_boundary=_BoundaryStub(
            scope_tier="global",
            workspace_allowlist=frozenset(),
            project_allowlist=frozenset(),
        ),
    )
    await bind_rls_context(db_session, ctx_global)
    assert (
        await db_session.scalar(text("SELECT current_setting('app.credential_workspaces', true)"))
    ) == ""
    assert (
        await db_session.scalar(text("SELECT current_setting('app.credential_projects', true)"))
    ) == ""
    assert (
        await db_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
    ) is True
    # Still strictly isolated to bound app.workspace_id = ws_a (never leaks ws_b)
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM oauth_grants WHERE workspace_id = :ws"),
            {"ws": b["ws_id"]},
        )
    ) == 0

    # 2. Workspace-tier CredentialBoundary with empty project_allowlist allows projects in ws_a
    ctx_ws_tier = RLSContext(
        principal_id=a["admin_id"],
        workspace_id=a["ws_id"],
        aal_level=2,
        credential_boundary=_BoundaryStub(
            scope_tier="workspace",
            workspace_allowlist=frozenset({a["ws_id"]}),
            project_allowlist=frozenset(),
        ),
    )
    await bind_rls_context(db_session, ctx_ws_tier)
    assert (
        await db_session.scalar(text("SELECT current_setting('app.credential_projects', true)"))
    ) == ""
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM issues WHERE id = :id"), {"id": a["issue_id"]}
        )
    ) == 1

    # 3. Exercise OBO agent binding (agent lacks SERVER_ADMIN so role check returns False),
    # plus list token_scopes and bytes user_access_hash serialization
    await bind_rls_context(
        db_session,
        RLSContext(
            principal_id=a["admin_id"],
            workspace_id=b["ws_id"],
            aal_level=2,
            token_scopes=["agent:read"],  # type: ignore[arg-type]
            user_access_hash=b"\xab\xcd",
            agent_principal_id=b["member_id"],
            credential_boundary=_BoundaryStub(
                scope_tier="global",
                workspace_allowlist=None,
                project_allowlist=None,
            ),
        ),
    )
    assert (
        await db_session.scalar(text("SELECT current_setting('app.token_scopes', true)"))
    ) == "agent:read"
    assert (
        await db_session.scalar(text("SELECT current_setting('app.user_access_hash', true)"))
    ) == "abcd"
    assert (
        await db_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
    ) is False
    # 4. Normal interactive human SERVER_ADMIN switching to workspace B works cleanly
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=a["admin_id"], workspace_id=b["ws_id"], aal_level=2),
    )
    assert (
        await db_session.scalar(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
    ) is True
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM activity_record_keys WHERE workspace_id = :ws"),
            {"ws": b["ws_id"]},
        )
    ) == 1


# =============================================================================
# Category 4: Boundary Limits & SAVEPOINT Isolation
# =============================================================================


async def test_boundary_rpc_validation_and_savepoint_rollback(
    db_session: AsyncSession,
) -> None:
    """RPCs reject malformed keys safely and SAVEPOINT rollback leaves state clean."""
    a = await _seed_workspace_bundle(db_session, "bnd")
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await _bind_unbound_or_rejected(db_session)

    # 1. Invalid/non-32-byte hashes and empty strings return empty cleanly without SQL error
    assert (
        await db_session.execute(
            text("SELECT * FROM introspect_ephemeral_mcp_token(:bad)"),
            {"bad": b"short"},
        )
    ).all() == []
    assert (
        await db_session.execute(
            text("SELECT * FROM consume_ephemeral_mcp_token(:bad, 'read_ticket')"),
            {"bad": b"short"},
        )
    ).all() == []
    assert (
        await db_session.execute(
            text("SELECT * FROM resolve_oauth_code_context(:bad)"),
            {"bad": b""},
        )
    ).all() == []
    assert (
        await db_session.execute(
            text("SELECT * FROM resolve_oauth_refresh_context(:bad)"),
            {"bad": b""},
        )
    ).all() == []
    assert (
        await db_session.execute(
            text("SELECT * FROM lookup_enabled_workload_policies('', NULL, NULL)")
        )
    ).all() == []
    assert (
        await db_session.scalar(text("SELECT revoke_ephemeral_mcp_tokens_by_execution(NULL)")) == 0
    )

    # 2. app_credential_workspaces() / app_credential_projects() handle 'NONE' without uuid errors
    await _bind_unbound_or_rejected(
        db_session,
        principal_id=str(a["admin_id"]),
        workspace_id=str(a["ws_id"]),
        credential_workspaces="NONE",
        credential_projects="NONE",
    )
    assert (await db_session.scalar(text("SELECT app_credential_workspaces()"))) == []
    assert (await db_session.scalar(text("SELECT app_credential_projects()"))) == []

    # 3. SAVEPOINT rollback on crypto-shredding leaves key intact
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=a["admin_id"], workspace_id=a["ws_id"], aal_level=2),
    )
    sp = await db_session.begin_nested()
    await db_session.execute(
        text(
            "UPDATE activity_record_keys SET shredded_at = clock_timestamp() "
            "WHERE activity_id = :aid"
        ),
        {"aid": a["act_id"]},
    )
    await sp.rollback()
    assert (
        await db_session.scalar(
            text("SELECT shredded_at IS NULL FROM activity_record_keys WHERE activity_id = :aid"),
            {"aid": a["act_id"]},
        )
    ) is True

    # 4. Exercise string user_access_hash + bind_rls_context_sync read_only=True parity
    sync_conn = MagicMock()
    sync_ctx = RLSContext(
        principal_id=a["admin_id"],
        workspace_id=a["ws_id"],
        user_access_hash="cafebabe",
        read_only=True,
    )
    bind_rls_context_sync(sync_conn, sync_ctx)
    assert sync_conn.execute.call_count == 2
