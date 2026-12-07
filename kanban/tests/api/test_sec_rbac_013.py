# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression tests for SEC-RBAC-013 (KAN-781).

Covers:
1. Non-PII minimal projection on GET /objects/{id}/access/principals (active principals only).
2. Blocking direct and group-inherited WORKSPACE_GUEST SHARE holders from enumerating principals.
3. Redacting non-self principals, groups, agents, deny capabilities, and explicit_grant_count
   in AccessManifest for WORKSPACE_GUEST callers.
4. Removing User.email local-part handle fallback in _create_manifest_user.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from database.models import ObjectRecord, Principal
from kanban.admin import principal_service
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.objects_access import get_object_access_manifest, list_object_acl_principals
from kanban.security.access_manifest import (
    _create_manifest_user,
    _ManifestContext,
    build_access_manifest,
)
from kanban.security.permissions import Capability
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_group_member,
    add_role_binding,
    create_agent,
    create_group,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    import uuid
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _ctx(principal_id: uuid.UUID, ws_id: uuid.UUID) -> PrincipalContext:
    """Build a standard interactive PrincipalContext."""
    return PrincipalContext(
        principal_id=principal_id, workspace_id=ws_id, token_scopes=("session",)
    )


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_1_authorized_principals_projection_and_manifest_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized SHARE holders search active principals; members see manifest."""
    ws_id = api_env.workspace_id
    sa_user = await make_user("rbac13_sa", workspace_role="WORKSPACE_ADMIN")
    sharer = await make_user("rbac13_sharer", workspace_role="WORKSPACE_MEMBER")
    await add_role_binding(
        api_env.seed, ws_id, sa_user.id, role="SERVER_ADMIN", scope_type="server"
    )

    proj_id = await make_project(
        "R13C1", created_by=sa_user, roles={sa_user: "PROJECT_ADMIN", sharer: "MEMBER"}
    )
    issue_id = await create_registered_object(
        api_env.seed,
        ws_id,
        kind="issue",
        key="R13C1-1",
        project_id=proj_id,
        created_by_id=sa_user.id,
    )
    grp_id = await create_group(api_env.seed, ws_id, name="AlphaReviewers")
    await add_role_binding(
        api_env.seed, ws_id, grp_id, role="VIEWER", scope_type="project", project_id=proj_id
    )
    await add_acl_entry(
        api_env.seed,
        ws_id,
        issue_id,
        sharer.id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW | Capability.SHARE),
    )
    await add_acl_entry(
        api_env.seed,
        ws_id,
        issue_id,
        grp_id,
        effect="ALLOW",
        capability_mask=int(Capability.COMMENT),
    )
    await rebuild_era(api_env.seed, ws_id)
    await api_env.seed.commit()

    # 1. Authorized SHARE holder searches active principals by group name and gets minimal fields
    sharer_client = as_principal(sharer, scopes=("session",))
    grp_resp = await sharer_client.get(
        f"/api/v1/objects/{issue_id}/access/principals",
        params={"q": "AlphaReviewers", "type": "GROUP"},
    )
    assert grp_resp.status_code == 200
    grp_items = grp_resp.json()
    assert len(grp_items) == 1
    assert grp_items[0]["name"] == "AlphaReviewers"
    assert grp_items[0]["principal_type"] == "GROUP"
    assert "email" not in grp_items[0]

    # 2. Authorized member still receives full in-boundary AccessManifest
    man_resp = await sharer_client.get(f"/api/v1/objects/{issue_id}/access")
    assert man_resp.status_code == 200
    man = man_resp.json()
    assert man["explicit_grant_count"] == 2
    assert man["pill_label"] == "Project + 2"
    assert any(g["name"] == "AlphaReviewers" for g in man["groups"])


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2a_share_principals_no_pii_and_guest_blocked(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2a: Non-admin SHARE holders get no PII/disabled accounts; WORKSPACE_GUEST blocked."""
    ws_id = api_env.workspace_id
    sa_user = await make_user("rbac13_c2a_sa", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("rbac13_c2a_mem", workspace_role="WORKSPACE_MEMBER")
    direct_guest = await make_user("rbac13_c2a_guest", workspace_role="WORKSPACE_GUEST")
    grp_guest_member = await make_user("rbac13_c2a_gguest", workspace_role="WORKSPACE_GUEST")

    await api_env.seed.execute(
        text("UPDATE users SET email = 'secret-ceo@private.invalid' WHERE id = :id"),
        {"id": sa_user.id},
    )
    await add_role_binding(
        api_env.seed, ws_id, sa_user.id, role="SERVER_ADMIN", scope_type="server"
    )

    disabled_id = await create_user(
        api_env.seed,
        ws_id,
        handle="@disabled_user",
        display_name="Disabled Ghost",
        email="disabled@private.invalid",
    )
    await api_env.seed.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :id"), {"id": disabled_id}
    )

    guest_grp = await create_group(api_env.seed, ws_id, name="VendorGuests")
    await add_group_member(api_env.seed, ws_id, guest_grp, grp_guest_member.id)
    await add_role_binding(
        api_env.seed, ws_id, guest_grp, role="WORKSPACE_GUEST", scope_type="workspace"
    )

    proj_id = await make_project("R13C2A", created_by=sa_user, roles={sa_user: "PROJECT_ADMIN"})
    issue_id = await create_registered_object(
        api_env.seed,
        ws_id,
        kind="issue",
        key="R13C2A-1",
        project_id=proj_id,
        created_by_id=sa_user.id,
    )
    for pid in (member.id, direct_guest.id, grp_guest_member.id):
        await add_acl_entry(
            api_env.seed,
            ws_id,
            issue_id,
            pid,
            effect="ALLOW",
            capability_mask=int(Capability.VIEW | Capability.SHARE),
        )
    await rebuild_era(api_env.seed, ws_id)
    await api_env.seed.commit()

    # 1. Member SHARE holder receives minimal active-only entries with zero PII/role/provider
    mem_resp = await as_principal(member, scopes=("session",)).get(
        f"/api/v1/objects/{issue_id}/access/principals"
    )
    assert mem_resp.status_code == 200
    raw_body = json.dumps(mem_resp.json())
    assert "secret-ceo@private.invalid" not in raw_body
    assert "SERVER_ADMIN" not in raw_body
    assert "Disabled Ghost" not in raw_body
    assert "disabled@private.invalid" not in raw_body
    for entry in mem_resp.json():
        assert set(entry.keys()) <= {
            "id",
            "principal",
            "handle",
            "display_name",
            "name",
            "type",
            "principal_type",
        }

    # 2. Direct and group-inherited WORKSPACE_GUEST SHARE holders are blocked 403
    for guest_u in (direct_guest, grp_guest_member):
        g_resp = await as_principal(guest_u, scopes=("session",)).get(
            f"/api/v1/objects/{issue_id}/access/principals"
        )
        assert g_resp.status_code == 403
        assert g_resp.json()["code"] == "INSUFFICIENT_CAPABILITY"


@pytest.mark.asyncio
async def test_case_2b_guest_access_manifest_redaction_and_no_email_fallback(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2b: WORKSPACE_GUEST manifest redacts non-self principals, deny caps, and counts."""
    ws_id = await create_workspace(db_session, name="RBAC13-Case2b")
    sa_id = await create_user(
        db_session,
        ws_id,
        handle="@internal_sa",
        display_name="Internal SA",
        email="sa@corp.invalid",
    )
    mem_id = await create_user(
        db_session,
        ws_id,
        handle="@internal_mem",
        display_name="Internal Mem",
        email="mem@corp.invalid",
    )
    guest_id = await create_user(
        db_session,
        ws_id,
        handle="@guest_caller",
        display_name="Guest Caller",
        email="guest@vendor.invalid",
    )
    deny_target_id = await create_user(
        db_session,
        ws_id,
        handle="@denied_peer",
        display_name="Denied Peer",
        email="peer@corp.invalid",
    )
    agent_id = await create_agent(db_session, ws_id, "Internal Agent", principal_type="AGENT")
    grp_id = await create_group(db_session, ws_id, name="Internal Core Group")
    await add_group_member(db_session, ws_id, grp_id, mem_id)

    proj_id = await create_project(db_session, ws_id, identifier="R13M", created_by_id=sa_id)
    issue_id = await create_registered_object(
        db_session, ws_id, kind="issue", key="R13M-1", project_id=proj_id, created_by_id=sa_id
    )

    await add_role_binding(db_session, ws_id, sa_id, role="SERVER_ADMIN", scope_type="server")
    await add_role_binding(
        db_session, ws_id, guest_id, role="WORKSPACE_GUEST", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_id, grp_id, role="MEMBER", scope_type="project", project_id=proj_id
    )
    await add_role_binding(
        db_session, ws_id, agent_id, role="VIEWER", scope_type="project", project_id=proj_id
    )

    # Direct grants: guest (self), internal member, and an explicit DENY override on deny_target
    await add_acl_entry(
        db_session, ws_id, issue_id, guest_id, effect="ALLOW", capability_mask=int(Capability.VIEW)
    )
    await add_acl_entry(
        db_session, ws_id, issue_id, mem_id, effect="ALLOW", capability_mask=int(Capability.EDIT)
    )
    await add_acl_entry(
        db_session,
        ws_id,
        issue_id,
        deny_target_id,
        effect="DENY",
        capability_mask=int(Capability.DELETE | Capability.SHARE),
    )
    await rebuild_era(db_session, ws_id)

    manifest = await build_access_manifest(db_session, _ctx(guest_id, ws_id), issue_id)
    dumped = json.dumps(manifest.model_dump(mode="json"))

    # Guest sees only self; all non-self users/groups/agents and their PII are redacted
    assert [u.principal_id for u in manifest.users] == [guest_id]
    assert manifest.groups == []
    assert manifest.agents == []
    assert manifest.redacted_count >= 3
    assert manifest.explicit_grant_count == 1
    assert manifest.pill_label == "Project + 1"

    for secret in (
        "internal_sa",
        "internal_mem",
        "Internal Core Group",
        "Internal Agent",
        "Denied Peer",
    ):
        assert secret not in dumped

    assert len(manifest.deny_overrides) == 1
    redacted_deny = manifest.deny_overrides[0]
    assert redacted_deny.redacted is True
    assert redacted_deny.principal_id is None
    assert redacted_deny.denied_capabilities == []

    # _create_manifest_user never falls back to email local-part when ObjectRecord is missing
    no_key_user_id = await create_user(
        db_session,
        ws_id,
        handle="@temp_hidden",
        display_name="NoKey User",
        email="private-localpart@corp.invalid",
    )
    p_obj = await db_session.get(Principal, no_key_user_id)
    assert p_obj is not None
    orig_get = db_session.get

    async def _get_without_object(model: object, ident: object, **kwargs: object) -> object:
        if model is ObjectRecord and ident == no_key_user_id:
            return None
        return await orig_get(model, ident, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(db_session, "get", _get_without_object)
    m_user = await _create_manifest_user(
        db_session,
        p_obj,
        int(Capability.VIEW),
        _ManifestContext(
            caller_ws_id=ws_id,
            project_owner_id=None,
            direct_allow=set(),
            project_roles={},
            workspace_roles={},
        ),
    )
    assert m_user.handle == f"@{no_key_user_id.hex[:8]}"
    assert "private-localpart" not in m_user.handle


@pytest.mark.asyncio
async def test_case_3_direct_helper_and_admin_parity(db_session: AsyncSession) -> None:
    """Case 3: Admin list_principals keeps full fields while object endpoint projects non-PII."""
    ws_id = await create_workspace(db_session, name="RBAC13-Case3")
    admin_id = await create_user(
        db_session, ws_id, handle="@c3_admin", display_name="C3 Admin", email="c3admin@corp.invalid"
    )
    guest_id = await create_user(
        db_session, ws_id, handle="@c3_guest", display_name="C3 Guest", email="c3guest@corp.invalid"
    )
    await add_role_binding(db_session, ws_id, admin_id, role="SERVER_ADMIN", scope_type="server")
    await add_role_binding(
        db_session, ws_id, guest_id, role="WORKSPACE_GUEST", scope_type="workspace"
    )
    proj_id = await create_project(db_session, ws_id, identifier="R13C3", created_by_id=admin_id)
    issue_id = await create_registered_object(
        db_session, ws_id, kind="issue", key="R13C3-1", project_id=proj_id, created_by_id=admin_id
    )
    await add_acl_entry(
        db_session,
        ws_id,
        issue_id,
        guest_id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW | Capability.SHARE),
    )
    await rebuild_era(db_session, ws_id)

    # Admin governance service retains email/role/provider/status
    admin_rows = await principal_service.list_principals(db_session, ws_id)
    sa_row = next(r for r in admin_rows if r["id"] == str(admin_id))
    assert sa_row["email"] == "c3admin@corp.invalid"
    assert sa_row["role"] == "SERVER_ADMIN"

    # Direct objects_access handler projects minimal fields for admin and blocks guest
    direct_rows = await list_object_acl_principals(str(issue_id), _ctx(admin_id, ws_id), db_session)
    direct_sa = next(r for r in direct_rows if r["id"] == str(admin_id))
    assert "email" not in direct_sa
    assert "role" not in direct_sa

    with pytest.raises(ProblemException) as exc_guest:
        await list_object_acl_principals(str(issue_id), _ctx(guest_id, ws_id), db_session)
    assert exc_guest.value.status == 403

    direct_manifest = await get_object_access_manifest(
        str(issue_id), _ctx(guest_id, ws_id), db_session
    )
    assert [u.principal_id for u in direct_manifest.users] == [guest_id]
    assert direct_manifest.redacted_count >= 1


@pytest.mark.asyncio
async def test_case_4_rls_kanban_app_isolation_and_limit_bounds(
    db_session: AsyncSession,
) -> None:
    """Case 4: kanban_app FORCE RLS hides cross-tenant objects and enforces limit bounds."""
    ws_a = await create_workspace(db_session, name="RBAC13-TenantA")
    ws_b = await create_workspace(db_session, name="RBAC13-TenantB")
    user_a = await create_user(db_session, ws_a, handle="@r13_ta", display_name="Tenant A User")
    proj_b = await create_project(db_session, ws_b, identifier="R13TB", created_by_id=user_a)
    issue_b = await create_registered_object(
        db_session, ws_b, kind="issue", key="R13TB-1", project_id=proj_b, created_by_id=user_a
    )
    await add_role_binding(db_session, ws_a, user_a, role="WORKSPACE_ADMIN", scope_type="workspace")
    await rebuild_era(db_session, ws_a)

    # Exact limit bounds on list_shareable_principals
    with pytest.raises(ProblemException) as exc_low:
        await principal_service.list_shareable_principals(db_session, ws_a, limit=0)
    assert exc_low.value.status == 422

    with pytest.raises(ProblemException) as exc_high:
        await principal_service.list_shareable_principals(db_session, ws_a, limit=101)
    assert exc_high.value.status == 422

    assert len(await principal_service.list_shareable_principals(db_session, ws_a, limit=1)) == 1

    # Drop privileges to kanban_app under FORCE RLS
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    await db_session.execute(
        text(
            "SELECT "
            "set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"p_id": str(user_a), "w_id": str(ws_a)},
    )
    assert (await db_session.execute(text("SELECT current_user"))).scalar_one() == "kanban_app"

    with pytest.raises(ProblemException) as exc_cross_p:
        await list_object_acl_principals(str(issue_b), _ctx(user_a, ws_a), db_session)
    assert exc_cross_p.value.status == 404

    with pytest.raises(ProblemException) as exc_cross_m:
        await build_access_manifest(db_session, _ctx(user_a, ws_a), issue_b)
    assert exc_cross_m.value.status == 404
