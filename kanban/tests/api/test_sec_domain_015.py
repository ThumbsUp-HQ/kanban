# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-670 (SEC-DOMAIN-015).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - issue_archive: non-admin unarchive without admin_override; admin unarchive with
     admin_override=True records payload['admin_override'] = True.
   - issue_move: intra-column reorder, soft WIP warning, and admin hard WIP override
     with fresh AAL2.
   - issue_provenance: admin creator override with fresh AAL2, ETag parity, and
     CREATOR_OVERRIDDEN activity provenance.
2. Exploit / Bypass Closure (SEC-DOMAIN-015 Negative Security Invariant):
   - CWE-117 audit-log spoofing: non-admin passing admin_override=True on unarchive is
     rejected with 403 INSUFFICIENT_CAPABILITY and writes no ISSUE_UNARCHIVED record.
   - Centralized AAL2 expiry enforcement: raw aal_level=2 with missing/expired
     aal2_verified_at, expired aal2_expires_at, expired DB session_touch_aal2 window,
     or non-admin CredentialBoundary fails closed with 403 AAL2_STALE / AAL2_REQUIRED
     on both hard WIP limit overrides and creator provenance overrides.
3. Environment & Mode Compatibility Parity:
   - Real interactive DB session (SessionService + kb_auth.session_touch_aal2 sliding
     window), naive UTC timestamps, headless CredentialBoundary(surface="admin",
     has_aal2_provenance=True), and PROJECT_ADMIN / WORKSPACE_ADMIN / SERVER_ADMIN
     role parity.
4. Resource, Concurrency & Boundary Limits:
   - SAVEPOINT-isolated kanban_app session with FORCE RLS verifying edge/boundary
     paths and achieving >=95% coverage on issue_archive, issue_move, and
     issue_provenance.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from starlette.requests import Request

from database.models import Issue, ObjectRecord, RbacRoleModel, RbacRolePermission, WorkflowState
from database.session import RLSContext, RLSSessionFactory, bind_rls_context
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.issue_move import IssueMoveRequest
from kanban.api.v1.schemas.issue_provenance import IssueOverrideCreatorRequest
from kanban.auth.mfa.policy import (
    ADMIN_AAL2_MAX_AGE_SECONDS,
    assert_admin_routes_protected,
    require_aal2,
    require_aal2_freshness,
    require_server_admin_aal2,
    require_workspace_or_server_admin_aal2,
)
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.security.boundary import CredentialBoundary
from kanban.security.granular_permissions import GranularPermission
from kanban.security.mcp_keys import mint_mcp_api_key
from kanban.services.issue_archive import archive_issue, unarchive_issue
from kanban.services.issue_move import move_issue
from kanban.services.issue_provenance import (
    build_issue_provenance,
    override_issue_created_by,
    resolve_creator_summary,
)
from kanban.tests.security.helpers import create_agent, rebuild_era
from kanban.workflows.engine import TransitionOutcome

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _get_state_id(api_env: ApiEnv, project_id: uuid.UUID, group: str) -> uuid.UUID:
    """Return first workflow state UUID in the requested state_group."""
    await api_env.seed.rollback()
    row = (
        await api_env.seed.execute(
            select(WorkflowState.id)
            .where(WorkflowState.project_id == project_id, WorkflowState.state_group == group)
            .order_by(WorkflowState.sort_order)
            .limit(1)
        )
    ).first()
    assert row is not None
    return uuid.UUID(str(row[0]))


async def _create_issue(
    client: httpx.AsyncClient,
    proj_key: str,
    summary: str,
    *,
    state_id: uuid.UUID | None = None,
    parent: str | None = None,
) -> dict[str, Any]:
    """Create an issue via REST API and return serialized JSON payload."""
    body: dict[str, Any] = {"summary": summary, "description_markdown": f"Body for {summary}"}
    if state_id is not None:
        body["state_id"] = str(state_id)
    if parent is not None:
        body["parent"] = parent
    resp = await client.post(f"/api/v1/projects/{proj_key}/issues", json=body)
    assert resp.status_code == 201, resp.text
    result: dict[str, Any] = resp.json()
    return result


def _set_principal(  # noqa: PLR0913
    api_env: ApiEnv,
    user: SeededUser,
    *,
    aal_level: int = 2,
    session_id: uuid.UUID | None = None,
    aal2_verified_at: datetime | None = None,
    aal2_last_active_at: datetime | None = None,
    aal2_expires_at: datetime | None = None,
    is_mcp_credential: bool = False,
    credential_boundary: CredentialBoundary | None = None,
    scopes: tuple[str, ...] = ("session",),
) -> httpx.AsyncClient:
    """Configure MutableResolver and CSRF headers for explicit AAL2/session tests."""
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=scopes,
        aal_level=aal_level,
        session_id=session_id,
        aal2_verified_at=aal2_verified_at,
        aal2_last_active_at=aal2_last_active_at,
        aal2_expires_at=aal2_expires_at,
        is_mcp_credential=is_mcp_credential,
        credential_boundary=credential_boundary,
    )
    csrf_tok = generate_csrf_token(session_id or PRE_SESSION_ID, b"\x00" * 32)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf_tok
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
    return api_env.client


async def _grant_archive_permission(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> None:
    """Grant issue:archive granular permission to a non-admin MEMBER via custom RBAC."""
    await session.execute(text("SET LOCAL ROLE kanban_migrator"))
    role_id = uuid.uuid4()
    session.add(
        RbacRoleModel(
            id=role_id,
            workspace_id=workspace_id,
            slug=f"archiver_{role_id.hex[:8]}",
            name=f"Archiver {role_id.hex[:6]}",
            color_hex="#225588",
            is_system=False,
            system_role=None,
        )
    )
    await session.flush()
    session.add(
        RbacRolePermission(
            workspace_id=workspace_id,
            role_id=role_id,
            permission_key=GranularPermission.ISSUE_ARCHIVE.value,
            effect="ALLOW",
            project_id=project_id,
        )
    )
    await session.execute(
        text(
            "INSERT INTO principal_role_labels (workspace_id, principal_id, role_id, project_id) "
            "VALUES (:ws, :pid, :rid, :proj)"
        ),
        {"ws": workspace_id, "pid": principal_id, "rid": role_id, "proj": project_id},
    )
    await session.flush()
    await session.execute(text("RESET ROLE"))
    await rebuild_era(session, workspace_id)
    await session.commit()


async def _create_db_session(
    session: AsyncSession,
    user: SeededUser,
    *,
    aal_level: int = 2,
) -> uuid.UUID:
    """Create a real PostgreSQL session via SessionService under migrator role."""
    svc = SessionService(session_hmac_key=b"\x00" * 32)
    issued = await svc.create_after_login(
        session,
        principal_id=user.id,
        workspace_id=user.workspace_id,
        auth_card_id=None,
        aal_level=aal_level,
    )
    await session.commit()
    return issued.session_id


def _rls_factory(api_env: ApiEnv) -> RLSSessionFactory:
    """Return the app's kanban_app RLSSessionFactory enforcing FORCE ROW LEVEL SECURITY."""
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    factory: RLSSessionFactory = app.state.session_factory
    return factory


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_sec_domain_015_case1_authorized_happy_path(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized archive/unarchive, WIP override move, and creator override succeed."""
    admin = await make_user("d15_c1_adm", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("d15_c1_mem")
    new_creator = await make_user("d15_c1_new")
    proj_id = await make_project(
        "D15A",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", member: "MEMBER", new_creator: "MEMBER"},
    )
    await _grant_archive_permission(api_env.seed, api_env.workspace_id, proj_id, member.id)
    done_state = await _get_state_id(api_env, proj_id, "completed")
    started_state = await _get_state_id(api_env, proj_id, "started")

    member_client = as_principal(member)
    iss_done = await _create_issue(member_client, "D15A", "Archive happy item", state_id=done_state)
    done_key = iss_done["key"]

    # 1a. Archive and non-admin unarchive without admin_override
    arc_r = await member_client.post(f"/api/v1/issues/{done_key}/archive")
    assert arc_r.status_code == 200, arc_r.text
    assert arc_r.json()["archived_at"] is not None

    unarc_mem = await member_client.post(
        f"/api/v1/issues/{done_key}/unarchive",
        json={"reason": "Member resuming work", "admin_override": False},
    )
    assert unarc_mem.status_code == 200, unarc_mem.text
    assert unarc_mem.json()["archived_at"] is None

    await api_env.seed.rollback()
    unarc_payload = (
        await api_env.seed.execute(
            text(
                "SELECT payload FROM activity_records "
                "WHERE object_id = :oid AND event_type = 'ISSUE_UNARCHIVED' "
                "ORDER BY chain_seq DESC LIMIT 1"
            ),
            {"oid": uuid.UUID(iss_done["id"])},
        )
    ).scalar_one()
    assert "admin_override" not in unarc_payload
    assert unarc_payload["reason"] == "Member resuming work"

    # 1b. Re-archive and authorized PROJECT_ADMIN unarchive with admin_override=True
    assert (await member_client.post(f"/api/v1/issues/{done_key}/archive")).status_code == 200
    admin_client = as_principal(admin, aal_level=2)
    unarc_adm = await admin_client.post(
        f"/api/v1/issues/{done_key}/unarchive",
        json={"reason": "Admin authorized reopen", "admin_override": True},
    )
    assert unarc_adm.status_code == 200, unarc_adm.text
    await api_env.seed.rollback()
    adm_payload = (
        await api_env.seed.execute(
            text(
                "SELECT payload FROM activity_records "
                "WHERE object_id = :oid AND event_type = 'ISSUE_UNARCHIVED' "
                "ORDER BY chain_seq DESC LIMIT 1"
            ),
            {"oid": uuid.UUID(iss_done["id"])},
        )
    ).scalar_one()
    assert adm_payload["admin_override"] is True
    assert adm_payload["reason"] == "Admin authorized reopen"

    # 1c. Issue move: intra-column reorder + soft WIP + admin hard WIP override with fresh AAL2
    await api_env.seed.execute(
        text("UPDATE workflow_states SET wip_soft_limit = 1, wip_hard_limit = 2 WHERE id = :sid"),
        {"sid": started_state},
    )
    await api_env.seed.commit()

    member_client = as_principal(member)
    m1 = await _create_issue(member_client, "D15A", "Move 1")
    m2 = await _create_issue(member_client, "D15A", "Move 2")
    m3 = await _create_issue(member_client, "D15A", "Move 3")

    r_m1 = await member_client.post(
        f"/api/v1/issues/{m1['key']}/move",
        json={"target_state_id": str(started_state)},
    )
    assert r_m1.status_code == 200
    assert r_m1.json()["wip_warning"] is None

    r_m2 = await member_client.post(
        f"/api/v1/issues/{m2['key']}/move",
        json={"target_state_id": str(started_state)},
    )
    assert r_m2.status_code == 200
    assert r_m2.json()["wip_warning"]["soft_limit"] == 1
    assert r_m2.json()["wip_warning"]["resulting_count"] == 2

    # Intra-column reorder with before_issue and after_issue
    r_reorder = await member_client.post(
        f"/api/v1/issues/{m2['key']}/move",
        json={"before_issue": m1["key"]},
    )
    assert r_reorder.status_code == 200
    r_reorder2 = await member_client.post(
        f"/api/v1/issues/{m2['key']}/move",
        json={"after_issue": m1["key"]},
    )
    assert r_reorder2.status_code == 200

    # Admin overrides hard WIP limit with fresh AAL2
    admin_client = as_principal(admin, aal_level=2)
    r_override = await admin_client.post(
        f"/api/v1/issues/{m3['key']}/move",
        json={
            "target_state_id": str(started_state),
            "wip_override_reason": "Authorized emergency production hotfix",
        },
    )
    assert r_override.status_code == 200, r_override.text
    assert r_override.json()["hard_limit"] == 2
    assert r_override.json()["resulting_count"] == 3

    # 1d. Provenance override with fresh AAL2 succeeds and emits CREATOR_OVERRIDDEN
    prov_resp = await admin_client.patch(
        f"/api/v1/issues/{m1['key']}/created-by",
        json={
            "created_by": f"@{new_creator.handle}",
            "reason": "Authorized creator provenance correction",
        },
    )
    assert prov_resp.status_code == 200, prov_resp.text
    prov = prov_resp.json()["provenance"]
    assert prov["overridden"] is True
    assert prov["created_by"]["id"] == str(new_creator.id)
    assert prov["original_created_by"]["id"] == str(member.id)
    assert prov["reason"] == "Authorized creator provenance correction"
    assert prov_resp.headers.get("ETag") == prov_resp.json()["etag"]


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-DOMAIN-015 Negative Security Invariant)
# ---------------------------------------------------------------------------


async def test_sec_domain_015_case2_exploit_audit_spoof_and_aal2_expiry_closure(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Close unarchive audit-log spoofing and stale/expired AAL2 bypasses."""
    admin = await make_user("d15_c2_adm")
    member = await make_user("d15_c2_mem")
    other_mem = await make_user("d15_c2_other")
    viewer = await make_user("d15_c2_view")
    outsider = await make_user("d15_c2_out")
    proj_id = await make_project(
        "D15B",
        created_by=admin,
        roles={
            admin: "PROJECT_ADMIN",
            member: "MEMBER",
            other_mem: "MEMBER",
            viewer: "VIEWER",
        },
    )
    await _grant_archive_permission(api_env.seed, api_env.workspace_id, proj_id, member.id)
    done_state = await _get_state_id(api_env, proj_id, "completed")
    started_state = await _get_state_id(api_env, proj_id, "started")
    await api_env.seed.execute(
        text("UPDATE workflow_states SET wip_hard_limit = 1 WHERE id = :sid"),
        {"sid": started_state},
    )
    await api_env.seed.commit()

    mem_client = as_principal(member)
    iss_arc = await _create_issue(mem_client, "D15B", "Archived spoof target", state_id=done_state)
    iss_wip1 = await _create_issue(mem_client, "D15B", "WIP slot 1", state_id=started_state)
    iss_wip2 = await _create_issue(mem_client, "D15B", "WIP overflow target")
    assert iss_wip1["key"] != iss_wip2["key"]

    assert (await mem_client.post(f"/api/v1/issues/{iss_arc['key']}/archive")).status_code == 200

    # 2a. Non-admin passing admin_override=True cannot spoof ISSUE_UNARCHIVED (403)
    spoof_resp = await mem_client.post(
        f"/api/v1/issues/{iss_arc['key']}/unarchive",
        json={"reason": "Spoofing admin audit trail", "admin_override": True},
    )
    assert spoof_resp.status_code == 403, spoof_resp.text
    assert spoof_resp.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Confirm issue stayed archived and ZERO ISSUE_UNARCHIVED rows were emitted
    await api_env.seed.rollback()
    arc_at = (
        await api_env.seed.execute(
            text("SELECT archived_at FROM objects WHERE id = :oid"),
            {"oid": uuid.UUID(iss_arc["id"])},
        )
    ).scalar_one()
    assert arc_at is not None
    unarc_cnt = (
        await api_env.seed.execute(
            text(
                "SELECT count(*) FROM activity_records "
                "WHERE object_id = :oid AND event_type = 'ISSUE_UNARCHIVED'"
            ),
            {"oid": uuid.UUID(iss_arc["id"])},
        )
    ).scalar_one()
    assert int(unarc_cnt) == 0

    # 2b. Non-admin hitting hard WIP limit -> 409 WIP_HARD_LIMIT_EXCEEDED
    r_mem_wip = await mem_client.post(
        f"/api/v1/issues/{iss_wip2['key']}/move",
        json={"target_state_id": str(started_state), "wip_override_reason": "Member override"},
    )
    assert r_mem_wip.status_code == 409
    assert r_mem_wip.json()["code"] == "WIP_HARD_LIMIT_EXCEEDED"

    # 2c. AAL1 admin -> 403 AAL2_REQUIRED on both WIP override and provenance override
    aal1_client = as_principal(admin, aal_level=1)
    r_aal1_wip = await aal1_client.post(
        f"/api/v1/issues/{iss_wip2['key']}/move",
        json={
            "target_state_id": str(started_state),
            "wip_override_reason": "AAL1 emergency override attempt",
        },
    )
    assert r_aal1_wip.status_code == 403
    assert r_aal1_wip.json()["code"] == "AAL2_REQUIRED"

    r_aal1_prov = await aal1_client.patch(
        f"/api/v1/issues/{iss_wip2['key']}/created-by",
        json={"created_by": str(other_mem.id), "reason": "AAL1 provenance attempt"},
    )
    assert r_aal1_prov.status_code == 403
    assert r_aal1_prov.json()["code"] == "AAL2_REQUIRED"

    # 2d. Raw aal_level=2 with missing/expired aal2_verified_at or expired expires_at -> AAL2_STALE
    now = datetime.now(UTC)
    stale_configs: list[dict[str, Any]] = [
        {"aal2_verified_at": None},
        {"aal2_verified_at": now - timedelta(seconds=ADMIN_AAL2_MAX_AGE_SECONDS + 1)},
        {
            "aal2_verified_at": now - timedelta(seconds=30),
            "aal2_expires_at": now - timedelta(seconds=1),
        },
    ]
    for cfg in stale_configs:
        stale_client = _set_principal(api_env, admin, aal_level=2, **cfg)
        r_stale_wip = await stale_client.post(
            f"/api/v1/issues/{iss_wip2['key']}/move",
            json={
                "target_state_id": str(started_state),
                "wip_override_reason": "Expired AAL2 timestamp bypass attempt",
            },
        )
        assert r_stale_wip.status_code == 403, f"{cfg}: {r_stale_wip.text}"
        assert r_stale_wip.json()["code"] == "AAL2_STALE"

        r_stale_prov = await stale_client.patch(
            f"/api/v1/issues/{iss_wip2['key']}/created-by",
            json={
                "created_by": str(other_mem.id),
                "reason": "Expired AAL2 provenance bypass attempt",
            },
        )
        assert r_stale_prov.status_code == 403, f"{cfg}: {r_stale_prov.text}"
        assert r_stale_prov.json()["code"] == "AAL2_STALE"

    # 2e. Real DB session with expired idle/absolute AAL2 window fails closed even if
    # PrincipalContext claims aal_level=2 and aal2_verified_at=now (session_touch_aal2)
    sid = await _create_db_session(api_env.seed, admin, aal_level=2)
    for sql_update in (
        "UPDATE sessions SET aal2_last_active_at = :old WHERE id = :sid",
        (
            "UPDATE sessions SET aal2_verified_at = :abs_old, "
            "aal2_last_active_at = :now WHERE id = :sid"
        ),
        "UPDATE sessions SET aal2_verified_at = NULL WHERE id = :sid",
        "UPDATE sessions SET revoked_at = :now WHERE id = :sid",
    ):
        await api_env.seed.execute(
            text(sql_update),
            {
                "sid": sid,
                "now": now,
                "old": now - timedelta(seconds=905),
                "abs_old": now - timedelta(seconds=14405),
            },
        )
        await api_env.seed.commit()

        db_stale_client = _set_principal(
            api_env,
            admin,
            aal_level=2,
            session_id=sid,
            aal2_verified_at=now,
        )
        r_db_wip = await db_stale_client.post(
            f"/api/v1/issues/{iss_wip2['key']}/move",
            json={
                "target_state_id": str(started_state),
                "wip_override_reason": "DB expired AAL2 session bypass attempt",
            },
        )
        assert r_db_wip.status_code == 403, r_db_wip.text
        assert r_db_wip.json()["code"] == "AAL2_STALE"

        r_db_prov = await db_stale_client.patch(
            f"/api/v1/issues/{iss_wip2['key']}/created-by",
            json={
                "created_by": str(other_mem.id),
                "reason": "DB expired AAL2 provenance bypass attempt",
            },
        )
        assert r_db_prov.status_code == 403, r_db_prov.text
        assert r_db_prov.json()["code"] == "AAL2_STALE"

        # Restore session fields before next mutation test
        await api_env.seed.execute(
            text(
                "UPDATE sessions SET aal_level = 2, aal2_verified_at = :now, "
                "aal2_last_active_at = :now, revoked_at = NULL WHERE id = :sid"
            ),
            {"sid": sid, "now": now},
        )
        await api_env.seed.commit()

    # 2f. Non-admin CredentialBoundary (surface="agent") with raw aal_level=2 -> 403 AAL2_REQUIRED
    agent_cred_client = _set_principal(
        api_env,
        admin,
        aal_level=2,
        aal2_verified_at=now,
        is_mcp_credential=True,
        scopes=("agent:write",),
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="agent",
            workspace_allowlist=[api_env.workspace_id],
            capability_mask=255,
            has_aal2_provenance=False,
        ),
    )
    r_agent_wip = await agent_cred_client.post(
        f"/api/v1/issues/{iss_wip2['key']}/move",
        json={
            "target_state_id": str(started_state),
            "wip_override_reason": "Agent credential WIP bypass attempt",
        },
    )
    # p6_71 suppresses admin role in app_principal_has_role for agent-surface credentials,
    # so WIP override fails closed at the role check (409 WIP_HARD_LIMIT_EXCEEDED).
    assert r_agent_wip.status_code == 409
    assert r_agent_wip.json()["code"] == "WIP_HARD_LIMIT_EXCEEDED"

    r_agent_prov = await agent_cred_client.patch(
        f"/api/v1/issues/{iss_wip2['key']}/created-by",
        json={
            "created_by": str(other_mem.id),
            "reason": "Agent credential provenance bypass attempt",
        },
    )
    # p6_71 suppresses admin role in app_principal_has_role for agent-surface credentials,
    # so provenance override fails closed at the role check (403 INSUFFICIENT_CAPABILITY).
    assert r_agent_prov.status_code == 403
    assert r_agent_prov.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 2g. Non-viewer outsider gets 404; VIEWER gets 403 on provenance & unarchive
    outsider_client = as_principal(outsider, aal_level=2)
    assert (
        await outsider_client.patch(
            f"/api/v1/issues/{iss_wip2['key']}/created-by",
            json={"created_by": str(other_mem.id), "reason": "Outsider probe reason"},
        )
    ).status_code == 404
    assert (
        await outsider_client.post(
            f"/api/v1/issues/{iss_arc['key']}/unarchive",
            json={"admin_override": True},
        )
    ).status_code == 404

    viewer_client = as_principal(viewer, aal_level=2)
    assert (
        await viewer_client.post(
            f"/api/v1/issues/{iss_arc['key']}/unarchive",
            json={"admin_override": True},
        )
    ).status_code == 403
    assert (
        await as_principal(member, aal_level=2).patch(
            f"/api/v1/issues/{iss_wip2['key']}/created-by",
            json={"created_by": str(other_mem.id), "reason": "Member override denied"},
        )
    ).status_code == 403


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_sec_domain_015_case3_mode_and_role_parity(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3: Interactive sliding session, naive UTC, admin key, and role parity."""
    ws_admin = await make_user("d15_c3_ws", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("d15_c3_srv", workspace_role="SERVER_ADMIN")
    proj_owner = await make_user("d15_c3_own")
    target_u = await make_user("d15_c3_tgt")
    proj_id = await make_project(
        "D15C",
        created_by=proj_owner,
        roles={proj_owner: "PROJECT_ADMIN", target_u: "MEMBER"},
    )
    done_state = await _get_state_id(api_env, proj_id, "completed")
    started_state = await _get_state_id(api_env, proj_id, "started")
    await api_env.seed.execute(
        text("UPDATE workflow_states SET wip_hard_limit = 1 WHERE id = :sid"),
        {"sid": started_state},
    )
    await api_env.seed.commit()

    owner_client = as_principal(proj_owner)
    i_done = await _create_issue(owner_client, "D15C", "Parity archived", state_id=done_state)
    i_wip1 = await _create_issue(owner_client, "D15C", "Parity WIP 1", state_id=started_state)
    i_wip2 = await _create_issue(owner_client, "D15C", "Parity WIP 2")
    i_wip3 = await _create_issue(owner_client, "D15C", "Parity WIP 3")
    i_wip4 = await _create_issue(owner_client, "D15C", "Parity WIP 4")
    assert i_wip1["key"] != i_wip2["key"]

    # 3a. WORKSPACE_ADMIN (without explicit project role) succeeds on admin_override unarchive
    assert (await owner_client.post(f"/api/v1/issues/{i_done['key']}/archive")).status_code == 200
    ws_client = as_principal(ws_admin, aal_level=2)
    r_ws_unarc = await ws_client.post(
        f"/api/v1/issues/{i_done['key']}/unarchive",
        json={"reason": "Workspace admin reopen", "admin_override": True},
    )
    assert r_ws_unarc.status_code == 200, r_ws_unarc.text

    # 3b. SERVER_ADMIN (without explicit project role) succeeds on admin_override unarchive
    assert (await owner_client.post(f"/api/v1/issues/{i_done['key']}/archive")).status_code == 200
    srv_client = as_principal(srv_admin, aal_level=2)
    r_srv_unarc = await srv_client.post(
        f"/api/v1/issues/{i_done['key']}/unarchive",
        json={"reason": "Server admin reopen", "admin_override": True},
    )
    assert r_srv_unarc.status_code == 200, r_srv_unarc.text

    # 3c. Interactive DB session with active sliding window (aal2_verified_at 1000s ago,
    # aal2_last_active_at 10s ago -> still within 900s idle and 14400s absolute cap)
    now = datetime.now(UTC)
    sid = await _create_db_session(api_env.seed, ws_admin, aal_level=2)
    await api_env.seed.execute(
        text(
            "UPDATE sessions SET aal2_verified_at = :verified, "
            "aal2_last_active_at = :active WHERE id = :sid"
        ),
        {
            "sid": sid,
            "verified": now - timedelta(seconds=1000),
            "active": now - timedelta(seconds=10),
        },
    )
    await api_env.seed.commit()

    sliding_client = _set_principal(
        api_env,
        ws_admin,
        aal_level=2,
        session_id=sid,
        aal2_verified_at=now - timedelta(seconds=1000),
    )
    r_slide_wip = await sliding_client.post(
        f"/api/v1/issues/{i_wip2['key']}/move",
        json={
            "target_state_id": str(started_state),
            "wip_override_reason": "Sliding window active WIP override",
        },
    )
    assert r_slide_wip.status_code == 200, r_slide_wip.text

    r_slide_prov = await sliding_client.patch(
        f"/api/v1/issues/{i_wip2['key']}/created-by",
        json={
            "created_by": str(target_u.id),
            "reason": "Sliding window active provenance override",
        },
    )
    assert r_slide_prov.status_code == 200, r_slide_prov.text

    # 3d. Headless admin CredentialBoundary(surface="admin", has_aal2_provenance=True)
    # matching SessionCookieResolver._resolve_subject_token (session_id=None, aal2_verified_at=None)
    # succeeds on both WIP override and provenance override, and rejects when populated timestamps
    # are expired or boundary is missing.
    admin_boundary = CredentialBoundary(
        scope_tier="workspace",
        surface="admin",
        workspace_allowlist=[api_env.workspace_id],
        capability_mask=255,
        has_aal2_provenance=True,
    )
    admin_cred_client = _set_principal(
        api_env,
        srv_admin,
        aal_level=2,
        session_id=None,
        aal2_verified_at=None,
        aal2_expires_at=None,
        is_mcp_credential=True,
        scopes=("admin:write",),
        credential_boundary=admin_boundary,
    )
    r_cred_wip = await admin_cred_client.post(
        f"/api/v1/issues/{i_wip3['key']}/move",
        json={
            "target_state_id": str(started_state),
            "wip_override_reason": "Verified admin API key WIP override",
        },
    )
    assert r_cred_wip.status_code == 200, r_cred_wip.text

    r_cred_prov = await admin_cred_client.patch(
        f"/api/v1/issues/{i_wip3['key']}/created-by",
        json={
            "created_by": str(target_u.id),
            "reason": "Verified admin API key provenance override",
        },
    )
    assert r_cred_prov.status_code == 200, r_cred_prov.text

    # Admin credential with populated expired aal2_expires_at (even with aal2_verified_at=None)
    # or expired aal2_verified_at must fail closed with 403 AAL2_STALE
    for stale_key_cfg in (
        {"aal2_verified_at": None, "aal2_expires_at": now - timedelta(seconds=1)},
        {
            "aal2_verified_at": now - timedelta(seconds=ADMIN_AAL2_MAX_AGE_SECONDS + 1),
            "aal2_expires_at": None,
        },
    ):
        stale_adm_cred = _set_principal(
            api_env,
            srv_admin,
            aal_level=2,
            session_id=None,
            is_mcp_credential=True,
            scopes=("admin:write",),
            credential_boundary=admin_boundary,
            **stale_key_cfg,
        )
        r_exp_wip = await stale_adm_cred.post(
            f"/api/v1/issues/{i_wip4['key']}/move",
            json={
                "target_state_id": str(started_state),
                "wip_override_reason": "Expired admin API key WIP override",
            },
        )
        assert r_exp_wip.status_code == 403, r_exp_wip.text
        assert r_exp_wip.json()["code"] == "AAL2_STALE"

        r_exp_prov = await stale_adm_cred.patch(
            f"/api/v1/issues/{i_wip3['key']}/created-by",
            json={
                "created_by": str(proj_owner.id),
                "reason": "Expired admin API key provenance override",
            },
        )
        assert r_exp_prov.status_code == 403, r_exp_prov.text
        assert r_exp_prov.json()["code"] == "AAL2_STALE"

    # Admin MCP credential missing CredentialBoundary fails closed with 403 AAL2_REQUIRED
    missing_bnd_client = _set_principal(
        api_env,
        srv_admin,
        aal_level=2,
        session_id=None,
        aal2_verified_at=None,
        is_mcp_credential=True,
        scopes=("admin:write",),
        credential_boundary=None,
    )
    r_missing_bnd = await missing_bnd_client.post(
        f"/api/v1/issues/{i_wip4['key']}/move",
        json={
            "target_state_id": str(started_state),
            "wip_override_reason": "Missing boundary admin API key override",
        },
    )
    assert r_missing_bnd.status_code == 403
    assert r_missing_bnd.json()["code"] == "AAL2_REQUIRED"

    # 3e. Naive UTC datetime timestamps parity (899s fresh vs 901s stale, naive expires_at)
    factory = _rls_factory(api_env)
    naive_now = datetime.now(UTC).replace(tzinfo=None)
    ctx_adm = RLSContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    async with factory.session(ctx_adm) as rls_sess:
        await require_aal2_freshness(
            rls_sess,
            PrincipalContext(
                principal_id=ws_admin.id,
                workspace_id=api_env.workspace_id,
                aal_level=2,
                aal2_verified_at=naive_now - timedelta(seconds=ADMIN_AAL2_MAX_AGE_SECONDS - 1),
                aal2_expires_at=naive_now + timedelta(seconds=60),
            ),
        )
        with pytest.raises(ProblemException) as exc_naive_stale:
            await require_aal2_freshness(
                rls_sess,
                PrincipalContext(
                    principal_id=ws_admin.id,
                    workspace_id=api_env.workspace_id,
                    aal_level=2,
                    aal2_verified_at=naive_now - timedelta(seconds=ADMIN_AAL2_MAX_AGE_SECONDS + 1),
                ),
            )
        assert exc_naive_stale.value.code == "AAL2_STALE"

        with pytest.raises(ProblemException) as exc_naive_exp:
            await require_aal2_freshness(
                rls_sess,
                PrincipalContext(
                    principal_id=ws_admin.id,
                    workspace_id=api_env.workspace_id,
                    aal_level=2,
                    aal2_verified_at=naive_now,
                    aal2_expires_at=naive_now - timedelta(seconds=1),
                ),
            )
        assert exc_naive_exp.value.code == "AAL2_STALE"

        # Future aal2_expires_at with aal2_verified_at=None succeeds for verified admin credential
        await require_aal2_freshness(
            rls_sess,
            PrincipalContext(
                principal_id=srv_admin.id,
                workspace_id=api_env.workspace_id,
                aal_level=2,
                session_id=None,
                aal2_verified_at=None,
                aal2_expires_at=now + timedelta(seconds=60),
                is_mcp_credential=True,
                credential_boundary=admin_boundary,
            ),
        )


async def test_sec_domain_015_case3f_real_kb_adm_key_via_resolver(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3f: Real minted kb_adm_* key via SessionCookieResolver passes WIP and provenance."""
    srv_admin = await make_user("d15_c3f_srv", workspace_role="SERVER_ADMIN")
    target_u = await make_user("d15_c3f_tgt")
    proj_id = await make_project(
        "D15F",
        created_by=srv_admin,
        roles={srv_admin: "PROJECT_ADMIN", target_u: "MEMBER"},
    )
    started_state = await _get_state_id(api_env, proj_id, "started")
    await api_env.seed.execute(
        text("UPDATE workflow_states SET wip_hard_limit = 1 WHERE id = :sid"),
        {"sid": started_state},
    )
    await api_env.seed.commit()

    adm_client = as_principal(srv_admin, aal_level=2)
    await _create_issue(adm_client, "D15F", "Real key WIP 1", state_id=started_state)
    i_target = await _create_issue(adm_client, "D15F", "Real key WIP 2")

    if not api_env.seed.in_transaction():
        await api_env.seed.begin()
    await bind_rls_context(
        api_env.seed,
        RLSContext(principal_id=srv_admin.id, workspace_id=api_env.workspace_id, aal_level=2),
    )
    _, raw_adm_key = await mint_mcp_api_key(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        principal_id=srv_admin.id,
        surface="admin",
        scopes=["admin:read", "admin:write"],
        scope_tier="workspace",
        owner_kind="service_bot",
        capability_mask=255,
        created_by_id=srv_admin.id,
        caller_aal_level=2,
    )
    assert raw_adm_key.startswith("kb_adm_")
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    real_resolver = SessionCookieResolver(app.state.session_service, app.state.session_factory)
    orig_resolve = api_env.resolver.resolve
    orig_principal = api_env.resolver.principal
    api_env.resolver.resolve = real_resolver.resolve  # type: ignore[method-assign]
    api_env.resolver.principal = None
    try:
        headers = {"Authorization": f"Bearer {raw_adm_key}"}
        r_wip = await api_env.client.post(
            f"/api/v1/issues/{i_target['key']}/move",
            headers=headers,
            json={
                "target_state_id": str(started_state),
                "wip_override_reason": "Real kb_adm Bearer WIP override",
            },
        )
        assert r_wip.status_code == 200, r_wip.text

        r_prov = await api_env.client.patch(
            f"/api/v1/issues/{i_target['key']}/created-by",
            headers=headers,
            json={
                "created_by": str(target_u.id),
                "reason": "Real kb_adm Bearer provenance override",
            },
        )
        assert r_prov.status_code == 200, r_prov.text
        assert r_prov.json()["provenance"]["created_by"]["id"] == str(target_u.id)
    finally:
        api_env.resolver.resolve = orig_resolve  # type: ignore[method-assign]
        api_env.resolver.principal = orig_principal


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits (SAVEPOINT + FORCE RLS + >=95% Cov)
# ---------------------------------------------------------------------------


async def test_sec_domain_015_case4_savepoint_rls_and_service_boundaries(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: SAVEPOINT-isolated kanban_app FORCE RLS and full service branch coverage."""
    admin = await make_user("d15_c4_adm", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("d15_c4_mem")
    other_mem = await make_user("d15_c4_oth")
    outsider = await make_user("d15_c4_out")
    proj_id = await make_project(
        "D15D",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", member: "MEMBER", other_mem: "MEMBER"},
    )
    proj2_id = await make_project("D15E", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    await _grant_archive_permission(api_env.seed, api_env.workspace_id, proj_id, member.id)
    done_state = await _get_state_id(api_env, proj_id, "completed")
    started_state = await _get_state_id(api_env, proj_id, "started")
    backlog_state = await _get_state_id(api_env, proj_id, "backlog")
    other_proj_state = await _get_state_id(api_env, proj2_id, "started")

    adm_client = as_principal(admin, aal_level=2)
    i_parent = await _create_issue(adm_client, "D15D", "Parent done", state_id=done_state)
    i_child_vis = await _create_issue(
        adm_client, "D15D", "Visible open child", state_id=started_state, parent=i_parent["id"]
    )
    i_child_hid = await _create_issue(
        adm_client, "D15D", "Hidden open child", state_id=started_state, parent=i_parent["id"]
    )
    i_done_clean = await _create_issue(adm_client, "D15D", "Clean done", state_id=done_state)
    i_move_a = await _create_issue(adm_client, "D15D", "Anchor A", state_id=backlog_state)
    i_move_b = await _create_issue(adm_client, "D15D", "Anchor B", state_id=backlog_state)
    i_move_c = await _create_issue(adm_client, "D15D", "Move target", state_id=backlog_state)
    i_other_proj = await _create_issue(adm_client, "D15E", "Other proj", state_id=other_proj_state)

    agent_id = await create_agent(api_env.seed, api_env.workspace_id, "D15 Agent")
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    factory = _rls_factory(api_env)
    now = datetime.now(UTC)

    # 4a. Member SAVEPOINT-isolated session under kanban_app + FORCE RLS
    ctx_mem = RLSContext(
        principal_id=member.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=1,
    )
    caller_mem = PrincipalContext(
        principal_id=member.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=1,
    )
    async with factory.session(ctx_mem) as session:
        role_row = (
            await session.execute(text("SELECT current_user, current_setting('row_security')"))
        ).one()
        assert role_row[0] == "kanban_app"
        assert role_row[1] == "on"

        # Non-admin unarchive_issue(..., admin_override=True) fails inside SAVEPOINT
        with pytest.raises(ProblemException) as exc_mem_unarc:
            async with session.begin_nested():
                await unarchive_issue(session, caller_mem, i_done_clean["key"], admin_override=True)
        assert exc_mem_unarc.value.code == "INSUFFICIENT_CAPABILITY"

        # Archive with open subissues (visible and hidden branches) -> 409 ARCHIVE_OPEN_SUBISSUES
        with pytest.raises(ProblemException) as exc_subs:
            await archive_issue(session, caller_mem, i_parent["key"])
        assert exc_subs.value.code == "ARCHIVE_OPEN_SUBISSUES"
        assert exc_subs.value.open_subissue_keys is not None
        assert i_child_vis["key"] in exc_subs.value.open_subissue_keys
        assert i_child_hid["key"] in exc_subs.value.open_subissue_keys
        assert exc_subs.value.hidden_open_count == 0

        with (
            patch("kanban.services.issue_archive.evaluate_capabilities", return_value=set()),
            pytest.raises(ProblemException) as exc_subs_hid,
        ):
            await archive_issue(session, caller_mem, i_parent["key"])
        assert exc_subs_hid.value.code == "ARCHIVE_OPEN_SUBISSUES"
        assert exc_subs_hid.value.open_subissue_keys == []
        assert exc_subs_hid.value.hidden_open_count == 2

    # 4b. Admin SAVEPOINT-isolated session covering all remaining archive, move, provenance paths
    ctx_adm = RLSContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    caller_adm = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        aal2_verified_at=now,
    )
    async with factory.session(ctx_adm) as session:
        # Archive / unarchive boundary errors
        with pytest.raises(ProblemException) as exc_not_term:
            await archive_issue(session, caller_adm, i_move_a["key"])
        assert exc_not_term.value.code == "ARCHIVE_NOT_ALLOWED"

        with pytest.raises(ProblemException) as exc_not_arc:
            await unarchive_issue(session, caller_adm, i_done_clean["key"])
        assert exc_not_arc.value.code == "NOT_ARCHIVED"

        await archive_issue(session, caller_adm, i_done_clean["key"])
        with pytest.raises(ProblemException) as exc_already_arc:
            await archive_issue(session, caller_adm, i_done_clean["key"])
        assert exc_already_arc.value.code == "ALREADY_ARCHIVED"

        # Move on archived issue -> 409 ISSUE_ARCHIVED
        with pytest.raises(ProblemException) as exc_mv_arc:
            await move_issue(
                session,
                caller_adm,
                i_done_clean["key"],
                IssueMoveRequest(target_state_id=started_state),
            )
        assert exc_mv_arc.value.code == "ISSUE_ARCHIVED"

        # Move to invalid target_state_id (belongs to another project) -> 422 INVALID_REFERENCE
        with pytest.raises(ProblemException) as exc_bad_state:
            await move_issue(
                session,
                caller_adm,
                i_move_c["key"],
                IssueMoveRequest(target_state_id=other_proj_state),
            )
        assert exc_bad_state.value.code == "INVALID_REFERENCE"

        # Move anchor validations (missing, self, other project, archived, order conflict)
        for bad_anchor in (
            "NONEXIST-999",
            i_move_c["key"],
            i_other_proj["key"],
            i_done_clean["key"],
        ):
            with pytest.raises(ProblemException) as exc_anc:
                await move_issue(
                    session,
                    caller_adm,
                    i_move_c["key"],
                    IssueMoveRequest(after_issue=bad_anchor),
                )
            assert exc_anc.value.code == "INVALID_ANCHOR"

        with pytest.raises(ProblemException) as exc_order:
            await move_issue(
                session,
                caller_adm,
                i_move_c["key"],
                IssueMoveRequest(after_issue=i_move_b["key"], before_issue=i_move_a["key"]),
            )
        assert exc_order.value.code == "ANCHOR_ORDER_CONFLICT"

        # Exact rank collision branch + rebalance_scheduled branch
        await session.execute(
            text("UPDATE issues SET board_rank = 'zzzzzzzzzzzzzzzz' WHERE id = :id"),
            {"id": uuid.UUID(i_move_c["id"])},
        )
        await session.flush()
        with patch(
            "kanban.services.issue_move.midpoint_rank",
            side_effect=[i_move_b["board_rank"], "0" * 40],
        ):
            mv_rebal = await move_issue(
                session,
                caller_adm,
                i_move_c["key"],
                IssueMoveRequest(after_issue=i_move_a["key"]),
            )
        assert mv_rebal.rebalance_scheduled is True

        # No-op rank (old_rank == new_rank) skips ISSUE_RANK_MOVED
        with patch("kanban.services.issue_move.midpoint_rank", return_value="0" * 40):
            mv_same = await move_issue(
                session,
                caller_adm,
                i_move_c["key"],
                IssueMoveRequest(after_issue=i_move_a["key"]),
            )
        assert mv_same.board_rank == "0" * 40

        # Hard WIP override reason bounds (short / >500 chars)
        await session.execute(
            text("UPDATE workflow_states SET wip_hard_limit = 2 WHERE id = :sid"),
            {"sid": started_state},
        )
        await session.flush()
        for bad_reason in ("short", "x" * 501):
            with pytest.raises(ProblemException) as exc_wip_reason:
                await move_issue(
                    session,
                    caller_adm,
                    i_move_c["key"],
                    IssueMoveRequest(
                        target_state_id=started_state,
                        wip_override_reason=bad_reason,
                    ),
                )
            assert exc_wip_reason.value.code == "WIP_HARD_LIMIT_OVERRIDE_REQUIRED"

        # Pending agent gate 202 branch in move_issue
        pending_exec = uuid.uuid4()
        with patch(
            "kanban.services.issue_move.TransitionEngine.request_transition",
            return_value=TransitionOutcome(
                status_code=202,
                status="pending_agent_gate",
                execution_id=pending_exec,
                hook_name="gate-hook",
            ),
        ):
            mv_pending = await move_issue(
                session,
                caller_adm,
                i_move_c["key"],
                IssueMoveRequest(
                    target_state_id=started_state,
                    wip_override_reason="Pending gate WIP override valid reason",
                ),
            )
        assert mv_pending.gate_status == "pending"
        assert mv_pending.execution_id == pending_exec
        assert mv_pending.hard_limit == 2

        # Provenance helper & validation boundaries
        assert await resolve_creator_summary(session, None) is None
        unknown_sum = await resolve_creator_summary(session, uuid.uuid4())
        assert unknown_sum is not None
        assert unknown_sum.model_dump()["redacted"] is True

        fake_iss = Issue(
            id=uuid.uuid4(),
            project_id=proj_id,
            sequence_id=999,
            summary="Fake",
            created_by_id=member.id,
            original_created_by_id=admin.id,
            creator_modified_by_id=None,
            creator_modified_at=None,
        )
        fake_prov = await build_issue_provenance(session, fake_iss)
        assert fake_prov.overridden is True
        assert fake_prov.reason is None

        for bad_prov_reason in ("short", "r" * 501):
            with pytest.raises(ProblemException) as exc_pr_r:
                await override_issue_created_by(
                    session,
                    caller_adm,
                    i_move_a["key"],
                    IssueOverrideCreatorRequest(created_by=str(member.id), reason=bad_prov_reason),
                )
            assert exc_pr_r.value.code == "REASON_REQUIRED"

        for bad_target in ("@no_such_user", str(agent_id), str(outsider.id)):
            with pytest.raises(ProblemException) as exc_pr_tgt:
                await override_issue_created_by(
                    session,
                    caller_adm,
                    i_move_a["key"],
                    IssueOverrideCreatorRequest(
                        created_by=bad_target, reason="Valid provenance reason"
                    ),
                )
            assert exc_pr_tgt.value.code == "CREATOR_NOT_ELIGIBLE"

        with pytest.raises(ProblemException) as exc_same_cr:
            await override_issue_created_by(
                session,
                caller_adm,
                i_move_a["key"],
                IssueOverrideCreatorRequest(
                    created_by=str(admin.id), reason="Valid provenance reason"
                ),
            )
        assert exc_same_cr.value.code == "CREATOR_UNCHANGED"

        # DB trigger exception mapping branches
        orig_execute = session.execute
        for exc_str, expected_code in (
            ("CREATOR_OVERRIDE_FORBIDDEN", "INSUFFICIENT_CAPABILITY"),
            ("CREATOR_OVERRIDE_WORKSPACE_MISMATCH", "CREATOR_NOT_ELIGIBLE"),
        ):

            async def _raise_mapped(
                stmt: object,
                *args: object,
                _err_msg: str = exc_str,
                **kwargs: object,
            ) -> object:
                if "UPDATE issues" in str(stmt):
                    msg = "UPDATE"
                    raise DBAPIError(msg, {}, Exception(_err_msg))
                return await orig_execute(stmt, *args, **kwargs)  # type: ignore[call-overload]

            with (
                patch.object(session, "execute", side_effect=_raise_mapped),
                pytest.raises(ProblemException) as exc_db,
            ):
                await override_issue_created_by(
                    session,
                    caller_adm,
                    i_move_a["key"],
                    IssueOverrideCreatorRequest(
                        created_by=str(member.id), reason="Valid provenance reason"
                    ),
                )
            assert exc_db.value.code == expected_code

        async def _raise_unmapped(stmt: object, *args: object, **kwargs: object) -> object:
            if "UPDATE issues" in str(stmt):
                msg = "UPDATE"
                raise DBAPIError(msg, {}, Exception("UNEXPECTED_ERR"))
            return await orig_execute(stmt, *args, **kwargs)  # type: ignore[call-overload]

        with (
            patch.object(session, "execute", side_effect=_raise_unmapped),
            pytest.raises(DBAPIError),
        ):
            await override_issue_created_by(
                session,
                caller_adm,
                i_move_a["key"],
                IssueOverrideCreatorRequest(
                    created_by=str(member.id), reason="Valid provenance reason"
                ),
            )

        # Ensure ObjectRecord cleanup check doesn't leave dirty state
        obj = await session.get(ObjectRecord, uuid.UUID(i_done_clean["id"]))
        assert obj is not None


async def test_sec_domain_015_case4b_reason_sanitization_and_bounds(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4b: Unarchive, move, and provenance reason sanitization, CWE-117, and 500-char caps."""
    admin = await make_user("d15_c4b_adm", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("d15_c4b_mem")
    proj_id = await make_project(
        "D15G",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", member: "MEMBER"},
    )
    done_state = await _get_state_id(api_env, proj_id, "completed")
    started_state = await _get_state_id(api_env, proj_id, "started")
    await api_env.seed.execute(
        text("UPDATE workflow_states SET wip_hard_limit = 1 WHERE id = :sid"),
        {"sid": started_state},
    )
    await api_env.seed.commit()

    adm_client = as_principal(admin, aal_level=2)
    iss_arc = await _create_issue(adm_client, "D15G", "Reason boundary target", state_id=done_state)
    await _create_issue(adm_client, "D15G", "Reason WIP 1", state_id=started_state)
    iss_wip2 = await _create_issue(adm_client, "D15G", "Reason WIP 2")

    # 1. None reason omits payload["reason"]
    assert (await adm_client.post(f"/api/v1/issues/{iss_arc['key']}/archive")).status_code == 200
    r_none = await adm_client.post(
        f"/api/v1/issues/{iss_arc['key']}/unarchive",
        json={"reason": None, "admin_override": False},
    )
    assert r_none.status_code == 200, r_none.text
    await api_env.seed.rollback()
    p_none = (
        await api_env.seed.execute(
            text(
                "SELECT payload FROM activity_records "
                "WHERE object_id = :oid AND event_type = 'ISSUE_UNARCHIVED' "
                "ORDER BY chain_seq DESC LIMIT 1"
            ),
            {"oid": uuid.UUID(iss_arc["id"])},
        )
    ).scalar_one()
    assert "reason" not in p_none

    # 2. Whitespace/zero-width/control-char-only reason strips empty -> omits payload["reason"]
    assert (await adm_client.post(f"/api/v1/issues/{iss_arc['key']}/archive")).status_code == 200
    r_empty = await adm_client.post(
        f"/api/v1/issues/{iss_arc['key']}/unarchive",
        json={"reason": "  \u200b\x00\x07\n\t  "},
    )
    assert r_empty.status_code == 200, r_empty.text
    await api_env.seed.rollback()
    p_empty = (
        await api_env.seed.execute(
            text(
                "SELECT payload FROM activity_records "
                "WHERE object_id = :oid AND event_type = 'ISSUE_UNARCHIVED' "
                "ORDER BY chain_seq DESC LIMIT 1"
            ),
            {"oid": uuid.UUID(iss_arc["id"])},
        )
    ).scalar_one()
    assert "reason" not in p_empty

    # 3. Control chars, BiDi override, and newlines are neutralized via normalize_plain_text
    assert (await adm_client.post(f"/api/v1/issues/{iss_arc['key']}/archive")).status_code == 200
    r_ctrl = await adm_client.post(
        f"/api/v1/issues/{iss_arc['key']}/unarchive",
        json={"reason": "Control\x00\x07\x1b[31m\n\tchars \u202espoof"},
    )
    assert r_ctrl.status_code == 200, r_ctrl.text
    await api_env.seed.rollback()
    p_ctrl = (
        await api_env.seed.execute(
            text(
                "SELECT payload FROM activity_records "
                "WHERE object_id = :oid AND event_type = 'ISSUE_UNARCHIVED' "
                "ORDER BY chain_seq DESC LIMIT 1"
            ),
            {"oid": uuid.UUID(iss_arc["id"])},
        )
    ).scalar_one()
    assert p_ctrl["reason"] == "Control[31m chars spoof"

    # 4. Exact 500-char boundary succeeds
    assert (await adm_client.post(f"/api/v1/issues/{iss_arc['key']}/archive")).status_code == 200
    r_500 = await adm_client.post(
        f"/api/v1/issues/{iss_arc['key']}/unarchive",
        json={"reason": "a" * 500},
    )
    assert r_500.status_code == 200, r_500.text

    # 5. Oversized reasons (501 chars, >16384 bytes ActivityPayloadTooLarge, >65536 bytes) -> 422
    assert (await adm_client.post(f"/api/v1/issues/{iss_arc['key']}/archive")).status_code == 200
    for oversized, expected_code in (
        ("b" * 501, "REASON_TOO_LONG"),
        ("c" * 20000, "REASON_TOO_LONG"),
        ("d" * 70000, "INVALID_CONTENT"),
    ):
        r_over = await adm_client.post(
            f"/api/v1/issues/{iss_arc['key']}/unarchive",
            json={"reason": oversized},
        )
        assert r_over.status_code == 422, f"{len(oversized)}: {r_over.text}"
        assert r_over.json()["code"] == expected_code

    # Confirm issue stayed archived and no extra ISSUE_UNARCHIVED row was created
    await api_env.seed.rollback()
    arc_at = (
        await api_env.seed.execute(
            text("SELECT archived_at FROM objects WHERE id = :oid"),
            {"oid": uuid.UUID(iss_arc["id"])},
        )
    ).scalar_one()
    assert arc_at is not None

    # 6. Lone UTF-16 surrogate rejected cleanly with 422 INVALID_CONTENT across all three services
    factory = _rls_factory(api_env)
    ctx_adm = RLSContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    caller_adm = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        aal2_verified_at=datetime.now(UTC),
    )
    async with factory.session(ctx_adm) as session:
        with pytest.raises(ProblemException) as exc_unarc_surr:
            await unarchive_issue(
                session,
                caller_adm,
                iss_arc["key"],
                reason="bad\ud800surrogate",
                admin_override=True,
            )
        assert exc_unarc_surr.value.status == 422
        assert exc_unarc_surr.value.code == "INVALID_CONTENT"

        with pytest.raises(ProblemException) as exc_mv_surr:
            await move_issue(
                session,
                caller_adm,
                iss_wip2["key"],
                IssueMoveRequest(
                    target_state_id=started_state,
                    wip_override_reason="bad\ud800surrogate_reason",
                ),
            )
        assert exc_mv_surr.value.status == 422
        assert exc_mv_surr.value.code == "INVALID_CONTENT"

        with pytest.raises(ProblemException) as exc_prov_surr:
            await override_issue_created_by(
                session,
                caller_adm,
                iss_wip2["key"],
                IssueOverrideCreatorRequest(
                    created_by=str(member.id),
                    reason="bad\ud800surrogate_reason",
                ),
            )
        assert exc_prov_surr.value.status == 422
        assert exc_prov_surr.value.code == "INVALID_CONTENT"


async def test_sec_domain_015_case5_mfa_policy_branch_coverage(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 5: Cover remaining branches in kanban.auth.mfa.policy for >=95% coverage."""
    ws_admin = await make_user("d15_c5_ws", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("d15_c5_srv", workspace_role="SERVER_ADMIN")
    factory = _rls_factory(api_env)

    # 1. Missing session_factory in _require_admin_roles_aal2 raises RuntimeError
    app_no_factory = FastAPI()
    req_no_factory = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/admin/test",
            "headers": [],
            "app": app_no_factory,
        }
    )
    ws_ctx = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
        aal2_verified_at=datetime.now(UTC),
    )
    with pytest.raises(RuntimeError, match="Session factory is not configured"):
        await require_workspace_or_server_admin_aal2(req_no_factory, ws_ctx)

    # 2. require_workspace_or_server_admin_aal2 and require_server_admin_aal2 role gating
    app_with_factory = FastAPI()
    app_with_factory.state.session_factory = factory
    req_with_factory = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/admin/test",
            "headers": [],
            "app": app_with_factory,
        }
    )
    res_ws_ok = await require_workspace_or_server_admin_aal2(req_with_factory, ws_ctx)
    assert res_ws_ok.principal_id == ws_admin.id

    with pytest.raises(ProblemException) as exc_ws_srv:
        await require_server_admin_aal2(req_with_factory, ws_ctx)
    assert exc_ws_srv.value.code == "INSUFFICIENT_CAPABILITY"

    srv_ctx = PrincipalContext(
        principal_id=srv_admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
        aal2_verified_at=datetime.now(UTC),
    )
    res_srv_ok = await require_server_admin_aal2(req_with_factory, srv_ctx)
    assert res_srv_ok.principal_id == srv_admin.id

    # 3. _RequireAal2 edge branches (no max_age, naive verified_at, missing session_factory)
    dep_no_age = require_aal2()
    res_no_age = await dep_no_age(req_with_factory, ws_ctx)
    assert res_no_age.principal_id == ws_admin.id

    dep_with_age = require_aal2(max_age_seconds=900)
    naive_ctx = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
        aal2_verified_at=datetime.now(UTC).replace(tzinfo=None),
    )
    res_naive = await dep_with_age(req_with_factory, naive_ctx)
    assert res_naive.principal_id == ws_admin.id

    sid_ctx = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
        session_id=uuid.uuid4(),
        aal2_verified_at=datetime.now(UTC),
    )
    res_no_factory = await dep_with_age(req_no_factory, sid_ctx)
    assert res_no_factory.principal_id == ws_admin.id

    # 4. assert_admin_routes_protected non-APIRoute fallback branch
    fake_app = SimpleNamespace(
        routes=[
            SimpleNamespace(path="/api/v1/admin/raw", dependant=None),
            SimpleNamespace(path="/api/v1/issues", dependant=None),
        ]
    )
    assert assert_admin_routes_protected(fake_app) == ["/api/v1/admin/raw"]
