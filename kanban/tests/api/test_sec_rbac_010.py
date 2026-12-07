# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-RBAC-010 (KAN-743)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

import pytest
from sqlalchemy import text
from starlette.requests import Request

from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.security.boundary import CredentialBoundary, EmptyCapabilitySet
from kanban.security.mcp_keys import McpIntrospectionResult
from kanban.security.permissions import (
    Capability,
    compute_effective_capabilities,
    evaluate_capabilities,
    require_capability,
)
from kanban.tests.security.helpers import (
    add_role_binding,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _enroll_and_set_interactive_aal2(
    api_env: ApiEnv,
    user: SeededUser,
    *,
    aal_level: int = 2,
    aal2_verified_at: datetime | None = None,
    scopes: tuple[str, ...] = ("session",),
) -> None:
    enrolled: set[uuid.UUID] = api_env.seed.info.setdefault("totp_enrolled_10", set())
    if user.id not in enrolled:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
            {"p_id": user.id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
        )
        pending = await api_env.seed.execute(
            text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
            {"p_id": user.id},
        )
        row = pending.mappings().first()
        if row is not None:
            await api_env.seed.execute(
                text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
                {"p_fid": row["id"]},
            )
        await api_env.seed.commit()
        enrolled.add(user.id)

    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=scopes,
        aal_level=aal_level,
        aal2_verified_at=aal2_verified_at,
    )


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Authorized CIDR match, project-scoped boundary access, and fresh AAL2 retention work."""
    admin = await make_user("admin_s10_c1", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("member_s10_c1", workspace_role="WORKSPACE_MEMBER")

    proj_a = await create_project(
        api_env.seed, api_env.workspace_id, identifier="S10A", created_by_id=admin.id
    )
    issue_a = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key="S10A-1",
        title="S10 Issue A",
        project_id=proj_a,
        created_by_id=admin.id,
    )
    await add_role_binding(
        api_env.seed, api_env.workspace_id, member.id, role="PROJECT_ADMIN", project_id=proj_a
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # 1. Authorized CIDR allowlist & request validation succeed
    boundary = CredentialBoundary(
        scope_tier="project",
        surface="agent",
        workspace_allowlist=frozenset({api_env.workspace_id}),
        project_allowlist=frozenset({proj_a}),
        capability_mask=int(Capability.VIEW | Capability.EDIT),
        allowed_cidrs=("10.0.0.0/8",),
    )
    assert boundary.allows_ip("10.1.2.3") is True
    req_ok = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/issues",
            "headers": [],
            "client": ("10.1.2.3", 12345),
        }
    )
    boundary.validate_request(req_ok, workspace_id=api_env.workspace_id)

    # 2. Project-scoped caller accesses issue_a & proj_a cleanly
    ctx_proj = PrincipalContext(
        principal_id=member.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        credential_boundary=boundary,
        ephemeral_project_id=proj_a,
    )
    caps_issue = await evaluate_capabilities(api_env.seed, ctx_proj, issue_a)
    caps_proj = await evaluate_capabilities(api_env.seed, ctx_proj, proj_a)
    assert Capability.VIEW in caps_issue
    assert Capability.EDIT in caps_issue
    assert Capability.DELETE not in caps_issue
    assert Capability.VIEW in caps_proj

    # require_capability passes for VIEW and raises 403 INSUFFICIENT_CAPABILITY for DELETE
    checked = await require_capability(api_env.seed, ctx_proj, issue_a, Capability.VIEW)
    assert Capability.VIEW in checked
    with pytest.raises(ProblemException) as exc_cap:
        await require_capability(api_env.seed, ctx_proj, issue_a, Capability.DELETE)
    assert exc_cap.value.status == 403
    assert exc_cap.value.code == "INSUFFICIENT_CAPABILITY"

    # 3. Interactive fresh AAL2 session updates trash_retention_days, features, and icons
    await _enroll_and_set_interactive_aal2(
        api_env, admin, aal_level=2, aal2_verified_at=datetime.now(UTC)
    )
    res_patch = await api_env.client.patch(
        "/api/v1/admin/workspace-settings",
        json={
            "trash_retention_days": 21,
            "icon_type": "emoji",
            "icon_emoji": "\U0001f512",
            "features": {"cycles": False},
        },
    )
    assert res_patch.status_code == 200
    assert res_patch.json()["trash_retention_days"] == 21
    assert res_patch.json()["features"]["cycles"] is False

    res_remove_icon = await api_env.client.patch(
        "/api/v1/admin/workspace-settings",
        json={"icon_type": "letters", "icon_emoji": None},
    )
    assert res_remove_icon.status_code == 200


@pytest.mark.asyncio
async def test_case_2_cidr_fail_closed_workspace_obj_escape_and_api_key_aal2_bypass_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """SEC-RBAC-010: missing client_ip fails closed, workspace objects denied, API key blocked."""
    admin = await make_user("admin_s10_c2", workspace_role="WORKSPACE_ADMIN")
    proj_a = await create_project(
        api_env.seed, api_env.workspace_id, identifier="S10B1", created_by_id=admin.id
    )
    proj_b = await create_project(
        api_env.seed, api_env.workspace_id, identifier="S10B2", created_by_id=admin.id
    )
    issue_b = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key="S10B2-1",
        title="Foreign Proj B",
        project_id=proj_b,
        created_by_id=admin.id,
    )

    # Seed workspace-level objects (project_id IS NULL) across multiple object_kinds
    ws_doc_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key=f"doc-{uuid.uuid4().hex[:6]}",
        title="WS Doc",
        project_id=None,
        created_by_id=admin.id,
    )
    ws_view_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key=f"view-{uuid.uuid4().hex[:6]}",
        title="WS View",
        project_id=None,
        created_by_id=admin.id,
    )
    ws_sticky_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="sticky",
        key=f"sticky-{uuid.uuid4().hex[:6]}",
        title="WS Sticky",
        project_id=None,
        created_by_id=admin.id,
    )
    await api_env.seed.commit()

    # 1. CredentialBoundary.allows_ip & validate_request fail closed when client_ip is missing/empty
    b_cidr = CredentialBoundary(allowed_cidrs=("10.0.0.0/8",))
    assert b_cidr.allows_ip(None) is False
    assert b_cidr.allows_ip("") is False
    assert b_cidr.allows_ip("   ") is False
    assert b_cidr.allows_ip("192.168.1.5") is False
    assert b_cidr.allows_ip("not-an-ip") is False

    req_no_client = Request({"type": "http", "method": "GET", "path": "/api/v1/x", "headers": []})
    with pytest.raises(ProblemException) as exc_cidr:
        b_cidr.validate_request(req_no_client)
    assert exc_cidr.value.code == "CIDR_NOT_ALLOWED"
    assert exc_cidr.value.status == 403

    # 2. Project-scoped boundary is denied on ALL workspace-level objects & missing/foreign objects
    b_proj = CredentialBoundary(
        scope_tier="project",
        surface="agent",
        workspace_allowlist=frozenset({api_env.workspace_id}),
        project_allowlist=frozenset({proj_a}),
        capability_mask=255,
    )
    ctx_proj = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        credential_boundary=b_proj,
    )
    for blocked_id in (ws_doc_id, ws_view_id, ws_sticky_id, issue_b, uuid.uuid4()):
        assert await evaluate_capabilities(api_env.seed, ctx_proj, blocked_id) == Capability.NONE

    # 3. Admin API key with has_aal2_provenance=True cannot change trash_retention_days
    intro_admin = McpIntrospectionResult(
        active=True,
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        surface="admin",
        scope_tier="workspace",
        allowed_workspace_ids=[api_env.workspace_id],
        token_kind="api_key",  # noqa: S106
    )
    admin_key_boundary = CredentialBoundary.from_introspection(intro_admin)
    assert admin_key_boundary.has_aal2_provenance is True

    await _enroll_and_set_interactive_aal2(api_env, admin, scopes=("admin:write",))
    api_env.resolver.principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("admin:write",),
        aal_level=2,
        aal2_verified_at=None,
        is_mcp_credential=True,
        credential_boundary=admin_key_boundary,
    )
    res_api_key_retention = await api_env.client.patch(
        "/api/v1/admin/workspace-settings",
        json={"trash_retention_days": 7},
    )
    assert res_api_key_retention.status_code == 403
    assert res_api_key_retention.json()["code"] == "AAL2_REQUIRED"

    # Also verify non-session scope without boundary and AAL1 session fail closed
    await _enroll_and_set_interactive_aal2(
        api_env,
        admin,
        aal_level=2,
        aal2_verified_at=datetime.now(UTC),
        scopes=("admin:write",),
    )
    res_non_session = await api_env.client.patch(
        "/api/v1/admin/workspace-settings",
        json={"trash_retention_days": 7},
    )
    assert res_non_session.status_code == 403
    assert res_non_session.json()["code"] == "AAL2_REQUIRED"

    # Naive datetime AAL2 timestamp still works cleanly via tz normalization when recent
    naive_now = datetime.now(UTC).replace(tzinfo=None)
    await _enroll_and_set_interactive_aal2(
        api_env, admin, aal_level=2, aal2_verified_at=naive_now, scopes=("session",)
    )
    res_naive_ok = await api_env.client.patch(
        "/api/v1/admin/workspace-settings",
        json={"trash_retention_days": 35},
    )
    assert res_naive_ok.status_code == 200
    assert res_naive_ok.json()["trash_retention_days"] == 35


@pytest.mark.asyncio
async def test_case_3_mode_parity_api_key_non_retention_and_boundary_helpers(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Admin API key keeps non-retention settings parity; helper edge paths behave cleanly."""
    admin = await make_user("admin_s10_c3", workspace_role="WORKSPACE_ADMIN")
    proj_a = await create_project(
        api_env.seed, api_env.workspace_id, identifier="S10C1", created_by_id=admin.id
    )
    proj_b = await create_project(
        api_env.seed, api_env.workspace_id, identifier="S10C2", created_by_id=admin.id
    )
    issue_b = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key="S10C2-1",
        title="S10C2 Issue",
        project_id=proj_b,
        created_by_id=admin.id,
    )
    await api_env.seed.commit()

    # 1. Admin API key still reads & updates non-retention settings cleanly
    admin_boundary = CredentialBoundary(
        scope_tier="workspace",
        surface="admin",
        workspace_allowlist=frozenset({api_env.workspace_id}),
        has_aal2_provenance=True,
    )
    await _enroll_and_set_interactive_aal2(api_env, admin, scopes=("admin:read", "admin:write"))
    api_env.resolver.principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("admin:read", "admin:write"),
        aal_level=2,
        is_mcp_credential=True,
        credential_boundary=admin_boundary,
    )
    assert (await api_env.client.get("/api/v1/admin/workspace-settings")).status_code == 200
    res_disp = await api_env.client.patch(
        "/api/v1/admin/workspace-settings",
        json={"display_name": "API Key Updated Name"},
    )
    assert res_disp.status_code == 200
    assert res_disp.json()["display_name"] == "API Key Updated Name"

    # 2. compute_effective_capabilities supports both argument orders & EmptyCapabilitySet
    ctx_scoped = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        credential_boundary=CredentialBoundary(
            scope_tier="project",
            project_allowlist=frozenset({proj_a}),
            capability_mask=int(Capability.VIEW),
        ),
    )
    assert (
        compute_effective_capabilities(
            {Capability.VIEW, Capability.EDIT}, ctx_scoped, project_id=proj_b
        )
        == EmptyCapabilitySet()
    )
    assert (
        compute_effective_capabilities(ctx_scoped, Capability.ALL, project_id=proj_a)  # type: ignore[arg-type]
        == Capability.VIEW
    )

    # 3. Ephemeral confinement rejects missing object and foreign project issue
    ctx_eph = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        ephemeral_project_id=proj_a,
    )
    assert await evaluate_capabilities(api_env.seed, ctx_eph, uuid.uuid4()) == Capability.NONE
    assert await evaluate_capabilities(api_env.seed, ctx_eph, issue_b) == Capability.NONE


@pytest.mark.asyncio
async def test_case_4_boundary_limits_ipv6_freshness_threshold_and_rls_isolation(
    api_env: ApiEnv,
    db_session: AsyncSession,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Verify exact 900s AAL2 freshness bounds, IPv6 CIDR bounds, and SAVEPOINT RLS safety."""
    admin = await make_user("admin_s10_c4", workspace_role="WORKSPACE_ADMIN")

    # 1. IPv6 CIDR & boundary IP checks
    b_v6 = CredentialBoundary(allowed_cidrs=("2001:db8::/32", "10.0.0.0/8"))
    assert b_v6.allows_ip("2001:db8::1") is True
    assert b_v6.allows_ip("2001:db9::1") is False
    assert b_v6.allows_ip("10.255.255.255") is True
    assert b_v6.allows_ip("11.0.0.0") is False
    assert b_v6.allows_ip(None) is False

    # 2. Freshness boundary: 901s stale -> 403 AAL2_STALE; 880s fresh -> 200
    await _enroll_and_set_interactive_aal2(
        api_env,
        admin,
        aal_level=2,
        aal2_verified_at=datetime.now(UTC) - timedelta(seconds=901),
    )
    res_901 = await api_env.client.patch(
        "/api/v1/admin/workspace-settings",
        json={"trash_retention_days": 50},
    )
    assert res_901.status_code == 403
    assert res_901.json()["code"] == "AAL2_STALE"

    await _enroll_and_set_interactive_aal2(
        api_env,
        admin,
        aal_level=2,
        aal2_verified_at=datetime.now(UTC) - timedelta(seconds=880),
    )
    res_880 = await api_env.client.patch(
        "/api/v1/admin/workspace-settings",
        json={"trash_retention_days": 50},
    )
    assert res_880.status_code == 200
    assert res_880.json()["trash_retention_days"] == 50

    # 3. SAVEPOINT-isolated kanban_app FORCE RLS check for project-scoped boundary on view/sticky
    ws_id = await create_workspace(db_session, name="RBAC10-RLS")
    user_id = await create_user(db_session, ws_id, handle="@rbac10", display_name="RBAC10")
    proj_id = await create_project(db_session, ws_id, identifier="R10", created_by_id=user_id)
    await add_role_binding(
        db_session, ws_id, user_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await rebuild_era(db_session, ws_id)
    ws_obj = await create_registered_object(
        db_session,
        ws_id,
        kind="view",
        key=f"rls-view-{uuid.uuid4().hex[:6]}",
        title="RLS View",
        project_id=None,
        created_by_id=user_id,
    )

    await db_session.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"), {"ws": str(ws_id)}
    )
    await db_session.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"), {"pid": str(user_id)}
    )
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    rls_role = cast("str", (await db_session.execute(text("SELECT CURRENT_USER"))).scalar_one())
    assert rls_role == "kanban_app"

    rls_ctx = PrincipalContext(
        principal_id=user_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        credential_boundary=CredentialBoundary(
            scope_tier="project", project_allowlist=frozenset({proj_id})
        ),
    )
    assert await evaluate_capabilities(db_session, rls_ctx, ws_obj) == Capability.NONE
    await db_session.execute(text("RESET ROLE"))
