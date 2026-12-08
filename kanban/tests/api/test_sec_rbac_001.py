# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-RBAC-001 (KAN-691).

Covers:
1. Authorized happy-path non-regression for SHARE and ADMIN callers.
2. Self-escalation prevention from Capability.SHARE to ADMIN/DELETE or unheld capabilities.
3. Restriction of DENY grants and DENY revocations to Capability.ADMIN.
4. Elimination of the principal-existence oracle (403 vs 404) before object authorization.
5. Complete agent_kill_switch coverage for SCRIPT_EPHEMERAL, cross-workspace agents,
   and 25.0ms timing_floor enforcement.
6. Mode/token-scope parity and boundary limits.
"""

from __future__ import annotations

import time
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from database.models.principals import ResourceAclEntry
from kanban.admin.acl_service import grant_acl_entry, inspect_access_manifest, revoke_acl_entry
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.objects_access import (
    ObjectAclGrantRequest,
    ObjectAclRevokeRequest,
    agent_kill_switch,
    grant_object_acl_entry,
    list_object_acl_principals,
    revoke_object_acl_entry,
)
from kanban.security.permissions import Capability, evaluate_capabilities
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_role_binding,
    create_agent,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _seed_rbac_scenario(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> dict[str, Any]:
    """Seed admin, share-holder, viewer-only, outsider, target user, and agents."""
    admin = await make_user("sec_admin", workspace_role="WORKSPACE_ADMIN")
    share_user = await make_user("sec_share")
    viewer = await make_user("sec_viewer")
    outsider = await make_user("sec_outsider")
    target = await make_user("sec_target")

    proj_id = await make_project(
        "SEC",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", viewer: "VIEWER"},
    )
    issue_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key="SEC-101",
        title="RBAC Target Issue",
        project_id=proj_id,
        created_by_id=admin.id,
    )

    # share_user holds VIEW | COMMENT | SHARE (no EDIT/ADMIN/DELETE) on issue_id
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        issue_id,
        share_user.id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW | Capability.COMMENT | Capability.SHARE),
        created_by_id=admin.id,
    )

    # Standard AGENT, SERVICE_PRINCIPAL, and SCRIPT_EPHEMERAL active on issue_id
    agent_std = await create_agent(
        api_env.seed, api_env.workspace_id, "Std Agent (codex)", principal_type="AGENT"
    )
    agent_svc = await create_agent(
        api_env.seed,
        api_env.workspace_id,
        "Svc Agent (runner)",
        principal_type="SERVICE_PRINCIPAL",
    )
    agent_eph = await create_agent(
        api_env.seed,
        api_env.workspace_id,
        "Ephemeral Script Agent",
        principal_type="SCRIPT_EPHEMERAL",
    )
    for aid in (agent_std, agent_svc, agent_eph):
        await add_acl_entry(
            api_env.seed,
            api_env.workspace_id,
            issue_id,
            aid,
            effect="ALLOW",
            capability_mask=int(Capability.VIEW | Capability.EDIT),
            created_by_id=admin.id,
        )

    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    return {
        "admin": admin,
        "share_user": share_user,
        "viewer": viewer,
        "outsider": outsider,
        "target": target,
        "proj_id": proj_id,
        "issue_id": issue_id,
        "agent_std": agent_std,
        "agent_svc": agent_svc,
        "agent_eph": agent_eph,
    }


@pytest.mark.asyncio
async def test_1_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Legitimate SHARE and ADMIN workflows retain full HTTP and service parity."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    issue_id: uuid.UUID = s["issue_id"]
    share_user: SeededUser = s["share_user"]
    target: SeededUser = s["target"]
    admin: SeededUser = s["admin"]

    # 1a. SHARE holder CAN grant capabilities within their own capability mask
    client = as_principal(share_user)
    resp_grant = await client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={
            "principal_id": f"@{target.handle}",
            "effect": "ALLOW",
            "capabilities": ["VIEW", "COMMENT"],
        },
    )
    assert resp_grant.status_code == 200
    manifest = resp_grant.json()
    assert any(
        u["principal_id"] == str(target.id) and set(u["capabilities"]) == {"VIEW", "COMMENT"}
        for u in manifest["users"]
    )

    # 1b. SHARE holder CAN revoke an ALLOW entry
    resp_revoke = await client.request(
        "DELETE",
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(target.id), "effect": "ALLOW"},
    )
    assert resp_revoke.status_code == 200
    assert not any(u["principal_id"] == str(target.id) for u in resp_revoke.json()["users"])

    # 1c. ADMIN holder CAN grant ADMIN/DELETE, grant DENY, and revoke DENY
    admin_client = as_principal(admin, aal_level=2)
    resp_admin_grant = await admin_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={
            "principal_id": str(target.id),
            "effect": "ALLOW",
            "capabilities": ["VIEW", "ADMIN", "DELETE"],
        },
    )
    assert resp_admin_grant.status_code == 200
    assert any(
        u["principal_id"] == str(target.id)
        and {"VIEW", "ADMIN", "DELETE"}.issubset(set(u["capabilities"]))
        for u in resp_admin_grant.json()["users"]
    )

    resp_admin_deny = await admin_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={
            "principal_id": str(target.id),
            "effect": "DENY",
            "capabilities": ["ADMIN", "DELETE"],
        },
    )
    assert resp_admin_deny.status_code == 200
    assert any(
        d["principal_id"] == str(target.id) and set(d["denied_capabilities"]) == {"ADMIN", "DELETE"}
        for d in resp_admin_deny.json()["deny_overrides"]
    )

    resp_admin_revoke_deny = await admin_client.request(
        "DELETE",
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(target.id), "effect": "DENY"},
    )
    assert resp_admin_revoke_deny.status_code == 200
    assert not any(
        d["principal_id"] == str(target.id) for d in resp_admin_revoke_deny.json()["deny_overrides"]
    )

    # 1d. inspect_access_manifest works for authorized callers
    admin_ctx = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    inspected = await inspect_access_manifest(api_env.seed, admin_ctx, issue_id)
    assert inspected.canonical_key == "SEC-101"


@pytest.mark.asyncio
async def test_2_sec_rbac_001_share_escalation_and_deny_bypass_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Block SHARE->ADMIN/DELETE escalation, unheld cap grants, and DENY mutations."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    issue_id: uuid.UUID = s["issue_id"]
    share_user: SeededUser = s["share_user"]
    target: SeededUser = s["target"]
    admin: SeededUser = s["admin"]

    # Admin installs an explicit DENY [VIEW] on target (simulating admin lockdown)
    admin_client = as_principal(admin, aal_level=2)
    r_deny = await admin_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(target.id), "effect": "DENY", "capabilities": ["VIEW"]},
    )
    assert r_deny.status_code == 200

    # Switch to AAL1 SHARE holder (holds VIEW | COMMENT | SHARE only)
    share_client = as_principal(share_user)

    # 2a. Self-escalation exploit: SHARE -> VIEW, ADMIN, DELETE
    r_self_esc = await share_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={
            "principal_id": str(share_user.id),
            "effect": "ALLOW",
            "capabilities": ["VIEW", "ADMIN", "DELETE"],
        },
    )
    assert r_self_esc.status_code == 403
    assert r_self_esc.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 2b. Single privileged capability grant (ADMIN only / DELETE only)
    for priv_cap in ("ADMIN", "DELETE"):
        r_priv = await share_client.post(
            f"/api/v1/objects/{issue_id}/access/entries",
            json={
                "principal_id": str(target.id),
                "effect": "ALLOW",
                "capabilities": [priv_cap],
            },
        )
        assert r_priv.status_code == 403
        assert r_priv.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 2c. Granting unheld capability (EDIT) -> rejected by (cap_mask & actor_caps) == cap_mask
    r_unheld = await share_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={
            "principal_id": str(target.id),
            "effect": "ALLOW",
            "capabilities": ["EDIT"],
        },
    )
    assert r_unheld.status_code == 403
    assert r_unheld.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 2d. Even if a user holds DELETE + SHARE without ADMIN, granting DELETE is blocked
    deleter = await make_user("sec_deleter", workspace_role="WORKSPACE_GUEST")
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        issue_id,
        deleter.id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW | Capability.SHARE | Capability.DELETE),
        created_by_id=admin.id,
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    deleter_client = as_principal(deleter)
    r_del_no_admin = await deleter_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={
            "principal_id": str(target.id),
            "effect": "ALLOW",
            "capabilities": ["DELETE"],
        },
    )
    assert r_del_no_admin.status_code == 403
    assert r_del_no_admin.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 2e. SHARE holder cannot grant a DENY entry (even for capabilities they hold like VIEW)
    r_grant_deny = await share_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={
            "principal_id": str(admin.id),
            "effect": "DENY",
            "capabilities": ["VIEW"],
        },
    )
    assert r_grant_deny.status_code == 403
    assert r_grant_deny.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 2f. SHARE holder cannot revoke an existing DENY entry
    r_revoke_deny = await share_client.request(
        "DELETE",
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(target.id), "effect": "DENY"},
    )
    assert r_revoke_deny.status_code == 403
    assert r_revoke_deny.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Verify share_user did not escalate and target's DENY remains intact
    share_ctx = PrincipalContext(
        principal_id=share_user.id, workspace_id=share_user.workspace_id, token_scopes=("session",)
    )
    share_caps = await evaluate_capabilities(api_env.seed, share_ctx, issue_id)
    assert Capability.ADMIN not in share_caps
    assert Capability.DELETE not in share_caps

    target_ctx = PrincipalContext(
        principal_id=target.id, workspace_id=target.workspace_id, token_scopes=("session",)
    )
    assert Capability.VIEW not in await evaluate_capabilities(api_env.seed, target_ctx, issue_id)


@pytest.mark.asyncio
async def test_2b_sec_rbac_001_principal_oracle_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 2b: _assert_admin_on_object runs before resolve_principal_id (zero 403/404 oracle)."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    issue_id: uuid.UUID = s["issue_id"]
    viewer: SeededUser = s["viewer"]
    outsider: SeededUser = s["outsider"]
    share_user: SeededUser = s["share_user"]
    target: SeededUser = s["target"]

    viewer_ctx = PrincipalContext(
        principal_id=viewer.id, workspace_id=viewer.workspace_id, token_scopes=("session",)
    )
    outsider_ctx = PrincipalContext(
        principal_id=outsider.id, workspace_id=outsider.workspace_id, token_scopes=("session",)
    )
    share_ctx = PrincipalContext(
        principal_id=share_user.id, workspace_id=share_user.workspace_id, token_scopes=("session",)
    )

    existing_refs: list[str | uuid.UUID] = [f"@{target.handle}", target.id, str(target.id)]
    missing_refs: list[str | uuid.UUID] = [
        "@no_such_principal_xyz",
        uuid.uuid4(),
        str(uuid.uuid4()),
    ]

    # 1. VIEW-only caller gets identical 403 INSUFFICIENT_PERMISSION for existing & missing targets
    for ref in [*existing_refs, *missing_refs]:
        with pytest.raises(ProblemException) as exc_g:
            await grant_acl_entry(
                api_env.seed, api_env.workspace_id, viewer_ctx, issue_id, ref, "ALLOW", ["VIEW"]
            )
        assert exc_g.value.status == 403
        assert exc_g.value.code == "INSUFFICIENT_PERMISSION"

        with pytest.raises(ProblemException) as exc_r:
            await revoke_acl_entry(
                api_env.seed, api_env.workspace_id, viewer_ctx, issue_id, ref, "ALLOW"
            )
        assert exc_r.value.status == 403
        assert exc_r.value.code == "INSUFFICIENT_PERMISSION"

    # 2. Outsider (no VIEW) gets identical 404 NOT_FOUND for existing & missing targets
    for ref in [*existing_refs, *missing_refs]:
        with pytest.raises(ProblemException) as exc_out_g:
            await grant_acl_entry(
                api_env.seed, api_env.workspace_id, outsider_ctx, issue_id, ref, "ALLOW", ["VIEW"]
            )
        assert exc_out_g.value.status == 404

        with pytest.raises(ProblemException) as exc_out_r:
            await revoke_acl_entry(
                api_env.seed, api_env.workspace_id, outsider_ctx, issue_id, ref, "ALLOW"
            )
        assert exc_out_r.value.status == 404

    # 3. SHARE holder attempting ADMIN/DELETE/DENY gets identical 403 regardless of principal
    for ref in [*existing_refs, *missing_refs]:
        with pytest.raises(ProblemException) as exc_sh_g:
            await grant_acl_entry(
                api_env.seed, api_env.workspace_id, share_ctx, issue_id, ref, "ALLOW", ["ADMIN"]
            )
        assert exc_sh_g.value.status == 403
        assert exc_sh_g.value.code == "INSUFFICIENT_CAPABILITY"

        with pytest.raises(ProblemException) as exc_sh_r:
            await revoke_acl_entry(
                api_env.seed, api_env.workspace_id, share_ctx, issue_id, ref, "DENY"
            )
        assert exc_sh_r.value.status == 403
        assert exc_sh_r.value.code == "INSUFFICIENT_CAPABILITY"


@pytest.mark.asyncio
async def test_2c_sec_rbac_001_kill_switch_ephemeral_cross_ws_and_timing(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2c: agent_kill_switch revokes SCRIPT_EPHEMERAL, cross-ws agents, and enforces 25ms."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    issue_id: uuid.UUID = s["issue_id"]
    share_user: SeededUser = s["share_user"]
    agent_std: uuid.UUID = s["agent_std"]
    agent_svc: uuid.UUID = s["agent_svc"]
    agent_eph: uuid.UUID = s["agent_eph"]

    # Pre-check: SCRIPT_EPHEMERAL currently holds VIEW | EDIT
    eph_ctx = PrincipalContext(
        principal_id=agent_eph, workspace_id=api_env.workspace_id, token_scopes=("session",)
    )
    assert Capability.VIEW in await evaluate_capabilities(api_env.seed, eph_ctx, issue_id)

    # Invoke kill-switch via HTTP as SHARE holder and verify timing_floor >= 25ms
    share_client = as_principal(share_user)
    t0 = time.perf_counter()
    resp_kill = await share_client.post(f"/api/v1/objects/{issue_id}/access/agent-kill-switch")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert resp_kill.status_code == 200
    assert elapsed_ms >= 20.0  # timing_floor(25.0) active

    manifest = resp_kill.json()
    assert manifest["agents"] == []

    # Verify DENY 255 entries exist for AGENT, SERVICE_PRINCIPAL, and SCRIPT_EPHEMERAL
    deny_rows = (
        (
            await api_env.seed.execute(
                select(ResourceAclEntry).where(
                    ResourceAclEntry.object_id == issue_id,
                    ResourceAclEntry.effect == "DENY",
                )
            )
        )
        .scalars()
        .all()
    )
    denied_pids = {row.principal_id for row in deny_rows if row.capability_mask == 255}
    assert {agent_std, agent_svc, agent_eph}.issubset(denied_pids)

    # SCRIPT_EPHEMERAL now evaluates to Capability.NONE
    assert await evaluate_capabilities(api_env.seed, eph_ctx, issue_id) == Capability.NONE

    # SHARE holder cannot undo the kill-switch DENY on SCRIPT_EPHEMERAL or AGENT
    r_undo = await share_client.request(
        "DELETE",
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(agent_std), "effect": "DENY"},
    )
    assert r_undo.status_code == 403
    assert r_undo.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Timing floor also holds on 404 failure path in agent_kill_switch
    t_404_0 = time.perf_counter()
    r_404 = await share_client.post(f"/api/v1/objects/{uuid.uuid4()}/access/agent-kill-switch")
    elapsed_404_ms = (time.perf_counter() - t_404_0) * 1000.0
    assert r_404.status_code == 404
    assert elapsed_404_ms >= 20.0


@pytest.mark.asyncio
async def test_2d_kill_switch_role_bound_and_cross_workspace_agents_real_rls(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2d: Real PostgreSQL RLS tests for role-bound and cross-workspace agent kill-switch."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    proj_id: uuid.UUID = s["proj_id"]
    issue_id: uuid.UUID = s["issue_id"]
    share_user: SeededUser = s["share_user"]
    viewer: SeededUser = s["viewer"]
    outsider: SeededUser = s["outsider"]

    # (a) Project-role-bound AGENT, SERVICE_PRINCIPAL, and SCRIPT_EPHEMERAL (no direct ACL)
    role_agent_std = await create_agent(
        api_env.seed, api_env.workspace_id, "Role Agent Std", principal_type="AGENT"
    )
    role_agent_svc = await create_agent(
        api_env.seed,
        api_env.workspace_id,
        "Role Agent Svc",
        principal_type="SERVICE_PRINCIPAL",
    )
    role_agent_eph = await create_agent(
        api_env.seed,
        api_env.workspace_id,
        "Role Agent Eph",
        principal_type="SCRIPT_EPHEMERAL",
    )
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        role_agent_std,
        role="MEMBER",
        scope_type="project",
        project_id=proj_id,
    )
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        role_agent_svc,
        role="VIEWER",
        scope_type="project",
        project_id=proj_id,
    )
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        role_agent_eph,
        role="MEMBER",
        scope_type="project",
        project_id=proj_id,
    )

    # (b) Second workspace active AGENT with global SERVER_ADMIN role binding
    ws2_id = await create_workspace(api_env.seed, name="Foreign Workspace")
    cross_ws_agent = await create_agent(
        api_env.seed, ws2_id, "Foreign Server Admin Agent", principal_type="AGENT"
    )
    await add_role_binding(
        api_env.seed,
        ws2_id,
        cross_ws_agent,
        role="SERVER_ADMIN",
        scope_type="server",
        project_id=None,
    )

    await rebuild_era(api_env.seed, ws2_id)
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Pre-check: cross-workspace SERVER_ADMIN agent materializes in ws1 ERA with allow_mask=255
    pre_era = (
        await api_env.seed.execute(
            text(
                "SELECT allow_mask, deny_mask, effective_mask "
                "FROM effective_resource_access "
                "WHERE object_id = :obj_id AND principal_id = :pid"
            ),
            {"obj_id": issue_id, "pid": cross_ws_agent},
        )
    ).one()
    assert pre_era.allow_mask == 255
    assert pre_era.deny_mask == 0
    assert pre_era.effective_mask == 255

    # Unauthorized callers (viewer / outsider) cannot invoke kill-switch over HTTP
    r_viewer_kill = await as_principal(viewer).post(
        f"/api/v1/objects/{issue_id}/access/agent-kill-switch"
    )
    assert r_viewer_kill.status_code == 403

    r_outsider_kill = await as_principal(outsider).post(
        f"/api/v1/objects/{issue_id}/access/agent-kill-switch"
    )
    assert r_outsider_kill.status_code == 404

    # Invoke kill-switch over HTTP as non-admin Capability.SHARE caller under kanban_app RLS
    share_client = as_principal(share_user)
    resp_kill = await share_client.post(f"/api/v1/objects/{issue_id}/access/agent-kill-switch")
    assert resp_kill.status_code == 200
    assert resp_kill.json()["agents"] == []

    # Verify DENY 255 persisted in resource_acl_entries and effective_mask == 0 in ERA
    expected_killed = (role_agent_std, role_agent_svc, role_agent_eph, cross_ws_agent)
    for pid in expected_killed:
        deny_mask = (
            await api_env.seed.execute(
                text(
                    "SELECT capability_mask FROM resource_acl_entries "
                    "WHERE object_id = :obj_id AND workspace_id = :ws_id "
                    "AND principal_id = :pid AND effect = 'DENY'"
                ),
                {"obj_id": issue_id, "ws_id": api_env.workspace_id, "pid": pid},
            )
        ).scalar_one()
        assert deny_mask == 255

        era_eff = (
            await api_env.seed.execute(
                text(
                    "SELECT effective_mask FROM effective_resource_access "
                    "WHERE object_id = :obj_id AND workspace_id = :ws_id AND principal_id = :pid"
                ),
                {"obj_id": issue_id, "ws_id": api_env.workspace_id, "pid": pid},
            )
        ).scalar_one()
        assert era_eff == 0

    for pid in (role_agent_std, role_agent_svc, role_agent_eph):
        ctx = PrincipalContext(
            principal_id=pid, workspace_id=api_env.workspace_id, token_scopes=("session",)
        )
        assert await evaluate_capabilities(api_env.seed, ctx, issue_id) == Capability.NONE

    cross_ctx = PrincipalContext(
        principal_id=cross_ws_agent, workspace_id=ws2_id, token_scopes=("session",)
    )
    assert await evaluate_capabilities(api_env.seed, cross_ctx, issue_id) == Capability.NONE


@pytest.mark.asyncio
async def test_2e_share_cannot_overwrite_or_revoke_higher_privileged_allow(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2e: Prevent SHARE privilege-stripping of existing higher-privileged ALLOW entries."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    issue_id: uuid.UUID = s["issue_id"]
    admin: SeededUser = s["admin"]
    share_user: SeededUser = s["share_user"]
    target: SeededUser = s["target"]
    unheld_target = await make_user("sec_unheld_target")
    mutable_target = await make_user("sec_mutable_target")

    admin_client = as_principal(admin, aal_level=2)
    for pid, caps in (
        (target.id, ["VIEW", "ADMIN", "DELETE"]),
        (unheld_target.id, ["VIEW", "EDIT"]),
        (mutable_target.id, ["VIEW", "COMMENT"]),
    ):
        resp = await admin_client.post(
            f"/api/v1/objects/{issue_id}/access/entries",
            json={"principal_id": str(pid), "effect": "ALLOW", "capabilities": caps},
        )
        assert resp.status_code == 200

    share_client = as_principal(share_user)

    # (c) SHARE cannot downgrade/overwrite or revoke ALLOW [VIEW, ADMIN, DELETE] or [VIEW, EDIT]
    for protected_pid, expected_mask in (
        (target.id, int(Capability.VIEW | Capability.ADMIN | Capability.DELETE)),
        (unheld_target.id, int(Capability.VIEW | Capability.EDIT)),
    ):
        r_down = await share_client.post(
            f"/api/v1/objects/{issue_id}/access/entries",
            json={
                "principal_id": str(protected_pid),
                "effect": "ALLOW",
                "capabilities": ["VIEW"],
            },
        )
        assert r_down.status_code == 403
        assert r_down.json()["code"] == "INSUFFICIENT_CAPABILITY"

        r_del = await share_client.request(
            "DELETE",
            f"/api/v1/objects/{issue_id}/access/entries",
            json={"principal_id": str(protected_pid), "effect": "ALLOW"},
        )
        assert r_del.status_code == 403
        assert r_del.json()["code"] == "INSUFFICIENT_CAPABILITY"

        actual_mask = (
            await api_env.seed.execute(
                text(
                    "SELECT capability_mask FROM resource_acl_entries "
                    "WHERE object_id = :obj_id AND principal_id = :pid AND effect = 'ALLOW'"
                ),
                {"obj_id": issue_id, "pid": protected_pid},
            )
        ).scalar_one()
        assert actual_mask == expected_mask

    # SHARE CAN overwrite and revoke entries strictly within its own capability mask
    r_mut_ok = await share_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(mutable_target.id), "effect": "ALLOW", "capabilities": ["VIEW"]},
    )
    assert r_mut_ok.status_code == 200
    r_mut_del = await share_client.request(
        "DELETE",
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(mutable_target.id), "effect": "ALLOW"},
    )
    assert r_mut_del.status_code == 200


@pytest.mark.asyncio
async def test_2e2_http_principal_oracle_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2e2: HTTP-level principal-oracle parity under viewer, outsider, and share_user."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    issue_id: uuid.UUID = s["issue_id"]
    share_user: SeededUser = s["share_user"]
    viewer: SeededUser = s["viewer"]
    outsider: SeededUser = s["outsider"]
    target: SeededUser = s["target"]

    existing_refs = [f"@{target.handle}", str(target.id)]
    missing_refs = ["@no_such_principal_xyz", str(uuid.uuid4())]

    viewer_client = as_principal(viewer)
    for ref in [*existing_refs, *missing_refs]:
        rg = await viewer_client.post(
            f"/api/v1/objects/{issue_id}/access/entries",
            json={"principal_id": ref, "effect": "ALLOW", "capabilities": ["VIEW"]},
        )
        assert rg.status_code == 403
        assert rg.json()["code"] == "INSUFFICIENT_CAPABILITY"

        rr = await viewer_client.request(
            "DELETE",
            f"/api/v1/objects/{issue_id}/access/entries",
            json={"principal_id": ref, "effect": "ALLOW"},
        )
        assert rr.status_code == 403
        assert rr.json()["code"] == "INSUFFICIENT_CAPABILITY"

    outsider_client = as_principal(outsider)
    for ref in [*existing_refs, *missing_refs]:
        rg = await outsider_client.post(
            f"/api/v1/objects/{issue_id}/access/entries",
            json={"principal_id": ref, "effect": "ALLOW", "capabilities": ["VIEW"]},
        )
        assert rg.status_code == 404
        assert rg.json()["code"] == "NOT_FOUND"

        rr = await outsider_client.request(
            "DELETE",
            f"/api/v1/objects/{issue_id}/access/entries",
            json={"principal_id": ref, "effect": "ALLOW"},
        )
        assert rr.status_code == 404
        assert rr.json()["code"] == "NOT_FOUND"

    share_client = as_principal(share_user)
    for ref in [*existing_refs, *missing_refs]:
        rg = await share_client.post(
            f"/api/v1/objects/{issue_id}/access/entries",
            json={"principal_id": ref, "effect": "ALLOW", "capabilities": ["ADMIN"]},
        )
        assert rg.status_code == 403
        assert rg.json()["code"] == "INSUFFICIENT_CAPABILITY"

        rr = await share_client.request(
            "DELETE",
            f"/api/v1/objects/{issue_id}/access/entries",
            json={"principal_id": ref, "effect": "DENY"},
        )
        assert rr.status_code == 403
        assert rr.json()["code"] == "INSUFFICIENT_CAPABILITY"


@pytest.mark.asyncio
async def test_2f_kill_switch_rpc_and_guard_rls_invariants(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Verify kill-switch SECURITY DEFINER RPC gating and resource_acl_guard_biu invariants."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    issue_id: uuid.UUID = s["issue_id"]
    share_user: SeededUser = s["share_user"]
    viewer: SeededUser = s["viewer"]
    outsider: SeededUser = s["outsider"]

    ws2_id = await create_workspace(api_env.seed, name="Guard Foreign WS")
    ws2_user = await create_user(api_env.seed, ws2_id, handle="@ws2_user", display_name="WS2 User")
    ws2_agent = await create_agent(api_env.seed, ws2_id, "WS2 Server Agent", principal_type="AGENT")
    await add_role_binding(
        api_env.seed,
        ws2_id,
        ws2_agent,
        role="SERVER_ADMIN",
        scope_type="server",
        project_id=None,
    )
    await add_role_binding(
        api_env.seed,
        ws2_id,
        ws2_user,
        role="WORKSPACE_ADMIN",
        scope_type="workspace",
        project_id=None,
    )
    await rebuild_era(api_env.seed, ws2_id)
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # 1. Cross-workspace ALLOW for agent still fails with ACL_WORKSPACE_MISMATCH
    sp_allow = await api_env.seed.begin_nested()
    with pytest.raises(DBAPIError) as exc_allow:
        await api_env.seed.execute(
            text(
                "INSERT INTO resource_acl_entries ("
                "  workspace_id, object_id, principal_id, effect, capability_mask"
                ") VALUES (:ws_id, :obj_id, :pid, 'ALLOW', 1)"
            ),
            {"ws_id": api_env.workspace_id, "obj_id": issue_id, "pid": ws2_agent},
        )
    assert "ACL_WORKSPACE_MISMATCH" in str(exc_allow.value)
    await sp_allow.rollback()

    # 2. Cross-workspace DENY for USER (non-agent) still fails with ACL_WORKSPACE_MISMATCH
    sp_user_deny = await api_env.seed.begin_nested()
    with pytest.raises(DBAPIError) as exc_user_deny:
        await api_env.seed.execute(
            text(
                "INSERT INTO resource_acl_entries ("
                "  workspace_id, object_id, principal_id, effect, capability_mask"
                ") VALUES (:ws_id, :obj_id, :pid, 'DENY', 255)"
            ),
            {"ws_id": api_env.workspace_id, "obj_id": issue_id, "pid": ws2_user},
        )
    assert "ACL_WORKSPACE_MISMATCH" in str(exc_user_deny.value)
    await sp_user_deny.rollback()

    # 3. Direct RPC invocation under kanban_app role: unauthorized/foreign/unbound return 0 rows
    rpc_sql = text("SELECT principal_id FROM list_active_object_agents_for_kill_switch(:oid)")
    for ctx_ws, ctx_pid in (
        (None, None),
        (api_env.workspace_id, viewer.id),
        (api_env.workspace_id, outsider.id),
        (ws2_id, ws2_user),
    ):
        sp_rpc = await api_env.seed.begin_nested()
        await api_env.seed.execute(text("SET LOCAL ROLE kanban_app"))
        await api_env.seed.execute(
            text("SELECT set_config('app.workspace_id', :ws, true)"),
            {"ws": str(ctx_ws) if ctx_ws is not None else ""},
        )
        await api_env.seed.execute(
            text("SELECT set_config('app.principal_id', :pid, true)"),
            {"pid": str(ctx_pid) if ctx_pid is not None else ""},
        )
        rows = (await api_env.seed.execute(rpc_sql, {"oid": issue_id})).scalars().all()
        assert rows == []
        await sp_rpc.rollback()

    # 4. Authorized SHARE caller under kanban_app resolves both same-ws and cross-ws agents
    sp_share = await api_env.seed.begin_nested()
    await api_env.seed.execute(text("SET LOCAL ROLE kanban_app"))
    await api_env.seed.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"),
        {"ws": str(api_env.workspace_id)},
    )
    await api_env.seed.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"),
        {"pid": str(share_user.id)},
    )
    share_rows = set((await api_env.seed.execute(rpc_sql, {"oid": issue_id})).scalars().all())
    assert {s["agent_std"], s["agent_svc"], s["agent_eph"], ws2_agent}.issubset(share_rows)
    await sp_share.rollback()


@pytest.mark.asyncio
async def test_3_token_scope_and_mode_compatibility_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3: Scoped credentials (share, admin:write, admin:destructive) enforce exact ceilings."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    issue_id: uuid.UUID = s["issue_id"]
    admin: SeededUser = s["admin"]
    target: SeededUser = s["target"]

    # 3a. Admin with "share" token scope only holds VIEW | SHARE -> cannot grant EDIT or ADMIN
    share_scoped_client = as_principal(admin, scopes=("share",))
    r_ok = await share_scoped_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(target.id), "effect": "ALLOW", "capabilities": ["VIEW"]},
    )
    assert r_ok.status_code == 200

    r_esc = await share_scoped_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(target.id), "effect": "ALLOW", "capabilities": ["EDIT"]},
    )
    assert r_esc.status_code == 403
    assert r_esc.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 3b. Admin with "admin:write" token scope (ALL & ~DELETE) can grant ADMIN and DENY, not DELETE
    write_scoped_client = as_principal(admin, scopes=("admin:write",))
    r_adm_ok = await write_scoped_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={
            "principal_id": str(target.id),
            "effect": "ALLOW",
            "capabilities": ["VIEW", "ADMIN"],
        },
    )
    assert r_adm_ok.status_code == 200

    r_del_blocked = await write_scoped_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={
            "principal_id": str(target.id),
            "effect": "ALLOW",
            "capabilities": ["DELETE"],
        },
    )
    assert r_del_blocked.status_code == 403
    assert r_del_blocked.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 3c. Admin with "admin:destructive" token scope can grant DELETE
    destr_client = as_principal(admin, scopes=("admin:destructive",))
    r_del_ok = await destr_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={
            "principal_id": str(target.id),
            "effect": "ALLOW",
            "capabilities": ["VIEW", "DELETE"],
        },
    )
    assert r_del_ok.status_code == 200


@pytest.mark.asyncio
async def test_4_boundaries_rls_and_zero_partial_mutation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Boundary limits, cross-tenant RLS isolation, and zero partial mutations on failure."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    issue_id: uuid.UUID = s["issue_id"]
    admin: SeededUser = s["admin"]
    share_user: SeededUser = s["share_user"]
    agent_eph: uuid.UUID = s["agent_eph"]

    # Snapshot initial ResourceAclEntry count for issue_id
    initial_count = (
        await api_env.seed.execute(
            text("SELECT count(*) FROM resource_acl_entries WHERE object_id = :oid"),
            {"oid": issue_id},
        )
    ).scalar_one()

    # 4a. Failed escalation attempts produce zero mutations in resource_acl_entries
    share_client = as_principal(share_user)
    for bad_payload in (
        {"principal_id": str(share_user.id), "effect": "ALLOW", "capabilities": ["ADMIN"]},
        {"principal_id": str(admin.id), "effect": "DENY", "capabilities": ["VIEW"]},
        {"principal_id": str(share_user.id), "effect": "ALLOW", "capabilities": []},
        {"principal_id": str(share_user.id), "effect": "ALLOW", "capabilities": ["BOGUS"]},
        {
            "principal_id": str(share_user.id),
            "effect": "ALLOW",
            "capabilities": ["VIEW"] * 9,
        },
    ):
        resp = await share_client.post(
            f"/api/v1/objects/{issue_id}/access/entries", json=bad_payload
        )
        assert resp.status_code in (403, 422)

    after_count = (
        await api_env.seed.execute(
            text("SELECT count(*) FROM resource_acl_entries WHERE object_id = :oid"),
            {"oid": issue_id},
        )
    ).scalar_one()
    assert after_count == initial_count

    # 4b. SCRIPT_EPHEMERAL cannot be targeted directly by grant_acl_entry / revoke_acl_entry
    admin_ctx = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    with pytest.raises(ProblemException) as exc_eph_g:
        await grant_acl_entry(
            api_env.seed, api_env.workspace_id, admin_ctx, issue_id, agent_eph, "ALLOW", ["VIEW"]
        )
    assert exc_eph_g.value.status == 404

    with pytest.raises(ProblemException) as exc_eph_r:
        await revoke_acl_entry(
            api_env.seed, api_env.workspace_id, admin_ctx, issue_id, agent_eph, "ALLOW"
        )
    assert exc_eph_r.value.status == 404

    # 4c. String UUID target that does not exist returns 404 for authorized admin
    with pytest.raises(ProblemException) as exc_missing_str:
        await grant_acl_entry(
            api_env.seed,
            api_env.workspace_id,
            admin_ctx,
            issue_id,
            str(uuid.uuid4()),
            "ALLOW",
            ["VIEW"],
        )
    assert exc_missing_str.value.status == 404

    # 4d. HTTP DELETE with invalid effect returns 422
    admin_client = as_principal(admin, aal_level=2)
    r_bad_del = await admin_client.request(
        "DELETE",
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(share_user.id), "effect": "BOGUS"},
    )
    assert r_bad_del.status_code == 422

    # 4e. Non-existent object on grant/revoke HTTP endpoints returns 404
    r_404_g = await admin_client.post(
        f"/api/v1/objects/{uuid.uuid4()}/access/entries",
        json={"principal_id": str(share_user.id), "effect": "ALLOW", "capabilities": ["VIEW"]},
    )
    assert r_404_g.status_code == 404

    r_404_r = await admin_client.request(
        "DELETE",
        f"/api/v1/objects/{uuid.uuid4()}/access/entries",
        json={"principal_id": str(share_user.id), "effect": "ALLOW"},
    )
    assert r_404_r.status_code == 404

    # 4f. Viewer (no SHARE/ADMIN) on grant/revoke HTTP endpoints returns 403
    viewer_client = as_principal(s["viewer"])
    r_403_r = await viewer_client.request(
        "DELETE",
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(share_user.id), "effect": "ALLOW"},
    )
    assert r_403_r.status_code == 403

    # 4g. Outsider (no VIEW) on grant/revoke HTTP endpoints returns 404
    outsider_client = as_principal(s["outsider"])
    r_404_out_g = await outsider_client.post(
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(share_user.id), "effect": "ALLOW", "capabilities": ["VIEW"]},
    )
    assert r_404_out_g.status_code == 404

    r_404_out_r = await outsider_client.request(
        "DELETE",
        f"/api/v1/objects/{issue_id}/access/entries",
        json={"principal_id": str(share_user.id), "effect": "ALLOW"},
    )
    assert r_404_out_r.status_code == 404


@pytest.mark.asyncio
async def test_4b_objects_access_branch_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Cover direct-handler VIEW/not-found branches and principal search filters."""
    s = await _seed_rbac_scenario(api_env, make_user, make_project)
    issue_id: uuid.UUID = s["issue_id"]
    admin: SeededUser = s["admin"]
    outsider: SeededUser = s["outsider"]

    admin_ctx = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    outsider_ctx = PrincipalContext(
        principal_id=outsider.id,
        workspace_id=outsider.workspace_id,
        token_scopes=("session",),
        aal_level=1,
    )

    # 1. Direct handler calls where resolve_object_ref succeeds on seed but caller lacks VIEW
    with pytest.raises(ProblemException) as exc_g_view:
        await grant_object_acl_entry(
            str(issue_id),
            ObjectAclGrantRequest(
                principal_id=str(admin.id), effect="ALLOW", capabilities=["VIEW"]
            ),
            outsider_ctx,
            api_env.seed,
        )
    assert exc_g_view.value.status == 404

    with pytest.raises(ProblemException) as exc_r_view:
        await revoke_object_acl_entry(
            str(issue_id),
            ObjectAclRevokeRequest(principal_id=str(admin.id), effect="ALLOW"),
            outsider_ctx,
            api_env.seed,
        )
    assert exc_r_view.value.status == 404

    with pytest.raises(ProblemException) as exc_p_view:
        await list_object_acl_principals(str(issue_id), outsider_ctx, api_env.seed)
    assert exc_p_view.value.status == 404

    # 2. agent_kill_switch when session.get(ObjectRecord, ...) returns None -> 404
    mock_obj = MagicMock(id=issue_id, workspace_id=api_env.workspace_id)
    mock_session = AsyncMock()
    mock_session.get.return_value = None
    with (
        patch("kanban.api.v1.objects_access.resolve_object_ref", return_value=mock_obj),
        patch("kanban.api.v1.objects_access.evaluate_capabilities", return_value=Capability.ALL),
        pytest.raises(ProblemException) as exc_missing_rec,
    ):
        await agent_kill_switch(str(issue_id), admin_ctx, mock_session)
    assert exc_missing_rec.value.status == 404

    # 3. list_object_acl_principals HTTP branches: 404, 403, type=ALL, empty q
    admin_client = as_principal(admin, aal_level=2)
    r_p_404 = await admin_client.get(f"/api/v1/objects/{uuid.uuid4()}/access/principals")
    assert r_p_404.status_code == 404

    viewer_client = as_principal(s["viewer"])
    r_p_403 = await viewer_client.get(f"/api/v1/objects/{issue_id}/access/principals")
    assert r_p_403.status_code == 403

    admin_client = as_principal(admin, aal_level=2)
    r_p_all = await admin_client.get(f"/api/v1/objects/{issue_id}/access/principals?type=ALL&q=")
    assert r_p_all.status_code == 200
    assert len(r_p_all.json()) >= 1
