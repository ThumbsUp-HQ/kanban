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
async def test_2d_kill_switch_includes_cross_workspace_agents_unit() -> None:
    """Case 2d: Verify agent_kill_switch queries cross-workspace agents without workspace filter."""
    ws_id = uuid.uuid4()
    obj_id = uuid.uuid4()
    caller_id = uuid.uuid4()
    cross_ws_agent_id = uuid.uuid4()
    direct_acl_agent_id = uuid.uuid4()

    mock_obj = MagicMock(id=obj_id, workspace_id=ws_id, object_type="issue")
    era_result = MagicMock()
    era_result.scalars.return_value.all.return_value = [cross_ws_agent_id]
    acl_result = MagicMock()
    acl_result.scalars.return_value.all.return_value = [cross_ws_agent_id, direct_acl_agent_id]

    mock_session = AsyncMock()
    mock_session.get.return_value = mock_obj
    mock_session.execute.side_effect = [
        era_result,
        acl_result,
        MagicMock(),
        MagicMock(),
        MagicMock(),
        MagicMock(),
    ]

    caller_ctx = PrincipalContext(
        principal_id=caller_id, workspace_id=ws_id, token_scopes=("session",)
    )

    with (
        patch("kanban.api.v1.objects_access.resolve_object_ref", return_value=mock_obj),
        patch(
            "kanban.api.v1.objects_access.evaluate_capabilities",
            return_value=Capability.VIEW | Capability.SHARE,
        ),
        patch(
            "kanban.api.v1.objects_access.build_access_manifest",
            return_value=MagicMock(agents=[]),
        ),
        patch("kanban.api.v1.objects_access.timing_floor") as tf_mock,
    ):
        tf_cm = AsyncMock()
        tf_mock.return_value = tf_cm
        await agent_kill_switch(str(obj_id), caller_ctx, mock_session)

    tf_mock.assert_called_once_with(floor_ms=25.0)

    # Confirm the ERA Principal query does not constrain Principal.workspace_id
    era_stmt = mock_session.execute.call_args_list[0].args[0]
    era_stmt_sql = str(era_stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "principals.workspace_id" not in era_stmt_sql
    assert "SCRIPT_EPHEMERAL" in era_stmt_sql

    # Both cross_ws_agent_id and direct_acl_agent_id received DENY 255 upserts
    upsert_params = [call.args[1]["agent_id"] for call in mock_session.execute.call_args_list[2:4]]
    assert upsert_params == [cross_ws_agent_id, direct_acl_agent_id]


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
    # Suppress unused import warning on add_role_binding if needed; kept for fixture parity
    assert callable(add_role_binding)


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
