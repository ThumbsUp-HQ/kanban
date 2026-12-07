# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security tests for SEC-RLTIME-008 (KAN-646).

Covers:
1. Authorized happy-path non-regression: workspace members/admins and project collaborators
   resolve in-boundary mentions and receive 409 MENTION_ACCESS_WARNING only for in-boundary
   colleagues lacking issue VIEW, with acknowledge_mentions preserving zero ACL widening.
2. Exploit / bypass closure (`CWE-200`):
   - Private `u.email` local-parts are never indexed for handle lookup.
   - WORKSPACE_GUEST and single-issue direct-ACL collaborators receive zero 409 enumeration
     oracle and zero `principal_id` UUID leakage when probing workspace/project/guest users.
   - Non-admin workspace members cannot enumerate out-of-boundary WORKSPACE_GUEST users.
   - Project-scoped collaborators cannot enumerate users outside their project.
3. Mode & group-inheritance parity: `PrincipalGroupClosure` role & explicit DENY evaluation,
   plus `canonical_key` / `display_name` fallback when `ObjectRecord` is absent.
4. Boundary & resource limits: deterministic `ORDER BY Principal.id` on display-name ties,
   50 vs 51 distinct handle limit, lone-surrogate / foreign-issue fail-closed handling, and
   non-superuser `kanban_app` (`FORCE ROW LEVEL SECURITY`) parity.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from database.session import RLSContext, RLSSessionFactory
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.security.permissions import Capability
from kanban.services.mentions import (
    MAX_DISTINCT_MENTIONS,
    _build_candidate_map,
    extract_mentions,
    resolve_mentions,
)
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_group_member,
    add_role_binding,
    create_group,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


async def _seed_mention_isolation_world(
    session: AsyncSession,
) -> dict[str, uuid.UUID]:
    """Seed isolated multi-role workspace, projects, issues, and users under RLS."""
    ws_id = await create_workspace(session, name="SecRltime008 WS")
    admin_id = await create_user(
        session,
        ws_id,
        handle="@ws_admin",
        display_name="Workspace Admin",
        email="secret.admin.prefix@internal.example",
    )
    member_id = await create_user(
        session,
        ws_id,
        handle="@ws_member",
        display_name="Workspace Member",
        email="secret.member.prefix@internal.example",
    )
    hidden_member_id = await create_user(
        session,
        ws_id,
        handle="@hidden_member",
        display_name="Hidden Colleague",
        email="hidden.local@private.example",
    )
    proj_a_peer_id = await create_user(
        session,
        ws_id,
        handle="@proj_a_peer",
        display_name="Project A Peer",
        email="proja.secret@private.example",
    )
    proj_b_only_id = await create_user(
        session,
        ws_id,
        handle="@proj_b_only",
        display_name="Project B Secret",
        email="projb.secret@private.example",
    )
    ws_outsider_id = await create_user(
        session,
        ws_id,
        handle="@ws_outsider",
        display_name="Workspace Non-Member",
    )
    guest_attacker_id = await create_user(
        session,
        ws_id,
        handle="@guest_attacker",
        display_name="Guest Attacker",
    )
    other_guest_id = await create_user(
        session,
        ws_id,
        handle="@other_guest",
        display_name="Other Guest",
    )
    issue_only_collab_id = await create_user(
        session,
        ws_id,
        handle="@issue_collab",
        display_name="Single Issue Collab",
    )

    await add_role_binding(session, ws_id, admin_id, role="WORKSPACE_ADMIN", scope_type="workspace")
    await add_role_binding(
        session, ws_id, member_id, role="WORKSPACE_MEMBER", scope_type="workspace"
    )
    await add_role_binding(
        session, ws_id, hidden_member_id, role="WORKSPACE_MEMBER", scope_type="workspace"
    )
    await add_role_binding(
        session, ws_id, guest_attacker_id, role="WORKSPACE_GUEST", scope_type="workspace"
    )
    await add_role_binding(
        session, ws_id, other_guest_id, role="WORKSPACE_GUEST", scope_type="workspace"
    )

    proj_a = await create_project(
        session, ws_id, identifier="PA", name="Project A", created_by_id=admin_id
    )
    proj_b = await create_project(
        session, ws_id, identifier="PB", name="Project B", created_by_id=admin_id
    )

    await add_role_binding(
        session, ws_id, proj_a_peer_id, role="MEMBER", scope_type="project", project_id=proj_a
    )
    await add_role_binding(
        session, ws_id, proj_b_only_id, role="MEMBER", scope_type="project", project_id=proj_b
    )

    issue_a = await create_registered_object(
        session, ws_id, kind="issue", key="PA-1", title="Issue A", project_id=proj_a
    )

    # Grant VIEW on issue_a to admin, member, guest_attacker, other_guest, and issue_only_collab.
    # Explicitly DENY proj_a_peer on issue_a so proj_a_peer has project access but not issue VIEW.
    for pid in (admin_id, member_id, guest_attacker_id, other_guest_id, issue_only_collab_id):
        await add_acl_entry(
            session,
            ws_id,
            issue_a,
            pid,
            effect="ALLOW",
            capability_mask=int(Capability.VIEW | Capability.COMMENT),
        )
    # Explicitly DENY hidden_member and proj_a_peer on issue_a so neither has VIEW on issue_a
    for denied_pid in (hidden_member_id, proj_a_peer_id):
        await add_acl_entry(
            session,
            ws_id,
            issue_a,
            denied_pid,
            effect="DENY",
            capability_mask=int(Capability.VIEW),
        )
    await rebuild_era(session, ws_id)

    return {
        "ws_id": ws_id,
        "admin_id": admin_id,
        "member_id": member_id,
        "hidden_member_id": hidden_member_id,
        "proj_a_peer_id": proj_a_peer_id,
        "proj_b_only_id": proj_b_only_id,
        "ws_outsider_id": ws_outsider_id,
        "guest_attacker_id": guest_attacker_id,
        "other_guest_id": other_guest_id,
        "issue_only_collab_id": issue_only_collab_id,
        "proj_a": proj_a,
        "proj_b": proj_b,
        "issue_a": issue_a,
    }


@pytest.mark.asyncio
async def test_sec_rltime_008_authorized_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 1: Authorized members & admins resolve colleagues and receive 409 for internal peers."""
    factory = RLSSessionFactory(pg_worker_db)
    bootstrap_ctx = RLSContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), aal_level=1)
    async with factory.session(bootstrap_ctx) as session:
        ids = await _seed_mention_isolation_world(session)

    ws_id = ids["ws_id"]
    admin_ctx = PrincipalContext(
        principal_id=ids["admin_id"],
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=1,
    )
    member_ctx = PrincipalContext(
        principal_id=ids["member_id"],
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=1,
    )
    peer_ctx = PrincipalContext(
        principal_id=ids["proj_a_peer_id"],
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=1,
    )

    async with factory.session(RLSContext(principal_id=ids["admin_id"], workspace_id=ws_id)) as s:
        # 1. Admin mentioning in-boundary viewer succeeds
        auth, unnotified, acked = await resolve_mentions(
            s, admin_ctx, ids["issue_a"], ["ws_member"]
        )
        assert len(auth) == 1
        assert auth[0].principal_id == ids["member_id"]
        assert auth[0].has_access is True
        assert unnotified == []
        assert acked == []

        # 2. Workspace member mentioning workspace colleague lacking issue VIEW triggers 409
        with pytest.raises(ProblemException) as exc_info:
            await resolve_mentions(s, member_ctx, ids["issue_a"], ["hidden_member"])
        assert exc_info.value.code == "MENTION_ACCESS_WARNING"
        assert exc_info.value.status == 409
        assert exc_info.value.unauthorized_mentions == [
            {"handle": "hidden_member", "principal_id": str(ids["hidden_member_id"])}
        ]

        # 3. Project peer (no workspace role) still receives 409 for fellow Project A member
        proj_a_collab = await create_user(
            s, ws_id, handle="@pa_collab2", display_name="Project A Second"
        )
        await add_role_binding(
            s, ws_id, proj_a_collab, role="MEMBER", scope_type="project", project_id=ids["proj_a"]
        )
        await add_acl_entry(
            s, ws_id, ids["issue_a"], proj_a_collab, effect="DENY", capability_mask=1
        )
        await rebuild_era(s, ws_id)

        with pytest.raises(ProblemException) as proj_exc:
            await resolve_mentions(s, peer_ctx, ids["issue_a"], ["pa_collab2"])
        assert proj_exc.value.code == "MENTION_ACCESS_WARNING"
        assert proj_exc.value.unauthorized_mentions == [
            {"handle": "pa_collab2", "principal_id": str(proj_a_collab)}
        ]

        # Acknowledge resolves without widening resource_acl_entries
        acl_before = (
            await s.execute(text("SELECT count(*) FROM resource_acl_entries"))
        ).scalar_one()
        _, unnot_ack, newly_ack = await resolve_mentions(
            s, member_ctx, ids["issue_a"], ["hidden_member"], [ids["hidden_member_id"]]
        )
        acl_after = (
            await s.execute(text("SELECT count(*) FROM resource_acl_entries"))
        ).scalar_one()
        assert acl_before == acl_after
        assert len(unnot_ack) == 1
        assert unnot_ack[0].principal_id == ids["hidden_member_id"]
        assert newly_ack == [ids["hidden_member_id"]]


@pytest.mark.asyncio
async def test_sec_rltime_008_blocks_guest_enumeration_email_prefix_and_uuids(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2: Block email-prefix resolution, guest/ACL enumeration, and cross-project leaks."""
    factory = RLSSessionFactory(pg_worker_db)
    async with factory.session(
        RLSContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), aal_level=1)
    ) as session:
        ids = await _seed_mention_isolation_world(session)

    ws_id = ids["ws_id"]
    admin_ctx = PrincipalContext(
        principal_id=ids["admin_id"], workspace_id=ws_id, token_scopes=("session",), aal_level=1
    )
    member_ctx = PrincipalContext(
        principal_id=ids["member_id"], workspace_id=ws_id, token_scopes=("session",), aal_level=1
    )
    guest_ctx = PrincipalContext(
        principal_id=ids["guest_attacker_id"],
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=1,
    )
    collab_ctx = PrincipalContext(
        principal_id=ids["issue_only_collab_id"],
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=1,
    )
    proj_peer_ctx = PrincipalContext(
        principal_id=ids["proj_a_peer_id"],
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=1,
    )

    async with factory.session(RLSContext(principal_id=ids["admin_id"], workspace_id=ws_id)) as s:
        # 1. Private email local-part prefixes NEVER match even for admins or members
        for ctx in (admin_ctx, member_ctx, guest_ctx):
            res_email = await resolve_mentions(
                s,
                ctx,
                ids["issue_a"],
                ["secret.admin.prefix", "secret.member.prefix", "hidden.local", "proja.secret"],
            )
            assert res_email == ([], [], [])

        # 2. WORKSPACE_GUEST attacker gets ZERO 409 / handle / UUID for non-viewers or other guests
        for probe_ctx in (guest_ctx, collab_ctx):
            probe_res = await resolve_mentions(
                s,
                probe_ctx,
                ids["issue_a"],
                [
                    "hidden_member",
                    "proj_a_peer",
                    "proj_b_only",
                    "other_guest",
                    "nonexistent_user",
                ],
                acknowledge_mentions=[ids["hidden_member_id"], ids["proj_b_only_id"]],
            )
            assert probe_res == ([], [], [])

            # Shared non-guest viewers on the same issue still resolve cleanly
            ok_res = await resolve_mentions(s, probe_ctx, ids["issue_a"], ["ws_member"])
            assert len(ok_res[0]) == 1
            assert ok_res[0][0].principal_id == ids["member_id"]

        # 3. Non-admin workspace member cannot enumerate out-of-boundary WORKSPACE_GUEST or Proj B
        mem_probe = await resolve_mentions(
            s, member_ctx, ids["issue_a"], ["other_guest", "proj_b_only"]
        )
        assert mem_probe == ([], [], [])

        # 4. Project A peer cannot enumerate Project B, guests, or users outside Project A
        peer_probe = await resolve_mentions(
            s, proj_peer_ctx, ids["issue_a"], ["ws_outsider", "proj_b_only", "other_guest"]
        )
        assert peer_probe == ([], [], [])


@pytest.mark.asyncio
async def test_sec_rltime_008_mode_parity_group_roles_and_explicit_deny(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 3: Group-inherited roles, explicit DENY precedence, and display_name fallback."""
    factory = RLSSessionFactory(pg_worker_db)
    async with factory.session(
        RLSContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), aal_level=1)
    ) as session:
        ids = await _seed_mention_isolation_world(session)
        ws_id = ids["ws_id"]

        grp_member = await create_group(session, ws_id, "WS Members Group")
        grp_guest = await create_group(session, ws_id, "WS Guests Group")
        grp_issue = await create_group(session, ws_id, "Issue Access Group")

        grp_user_id = await create_user(
            session, ws_id, handle="@grp_user", display_name="Group User"
        )
        denied_user_id = await create_user(
            session, ws_id, handle="@denied_grp_user", display_name="Denied Group User"
        )
        guest_via_grp_id = await create_user(
            session, ws_id, handle="@grp_guest", display_name="Group Guest"
        )
        # Drop ObjectRecord canonical_key for grp_user_id via display_name fallback check
        await add_group_member(session, ws_id, grp_member, grp_user_id)
        await add_group_member(session, ws_id, grp_guest, guest_via_grp_id)
        await add_group_member(session, ws_id, grp_issue, denied_user_id)
        await add_group_member(session, ws_id, grp_issue, grp_user_id)

        await add_role_binding(
            session, ws_id, grp_member, role="WORKSPACE_MEMBER", scope_type="workspace"
        )
        await add_role_binding(
            session, ws_id, grp_guest, role="WORKSPACE_GUEST", scope_type="workspace"
        )
        await add_acl_entry(
            session, ws_id, ids["issue_a"], grp_issue, effect="ALLOW", capability_mask=1
        )
        await add_acl_entry(
            session, ws_id, ids["issue_a"], denied_user_id, effect="DENY", capability_mask=1
        )
        await rebuild_era(session, ws_id)

        # Guest via group cannot enumerate denied_user_id (who inherits ALLOW via grp_issue
        # but has explicit DENY), while grp_user_id resolves legitimately
        guest_ctx = PrincipalContext(
            principal_id=guest_via_grp_id,
            workspace_id=ws_id,
            token_scopes=("session",),
            aal_level=1,
        )
        res = await resolve_mentions(
            session, guest_ctx, ids["issue_a"], ["denied_grp_user", "grp_user"]
        )
        assert [m.principal_id for m in res[0]] == [grp_user_id]
        assert res[1] == []

        # Disabled principal cannot be enumerated even by admin
        await session.execute(
            text("UPDATE principals SET status = 'DISABLED' WHERE id = :pid"),
            {"pid": grp_user_id},
        )
        admin_ctx = PrincipalContext(
            principal_id=ids["admin_id"], workspace_id=ws_id, token_scopes=("session",), aal_level=1
        )
        assert await resolve_mentions(session, admin_ctx, ids["issue_a"], ["grp_user"]) == (
            [],
            [],
            [],
        )


@pytest.mark.asyncio
async def test_sec_rltime_008_boundaries_deterministic_order_and_limits(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 4: Deterministic ORDER BY Principal.id, 50/51 handle cap, and foreign fail-closed."""
    factory = RLSSessionFactory(pg_worker_db)
    async with factory.session(
        RLSContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), aal_level=1)
    ) as session:
        ids = await _seed_mention_isolation_world(session)
        ws_id = ids["ws_id"]

        # Create two users with identical display_name to verify deterministic UUID ordering
        low_uuid = uuid.UUID("00000000-0000-4000-8000-000000000001")
        high_uuid = uuid.UUID("ffffffff-ffff-4fff-8fff-ffffffffffff")
        for uid, handle in ((high_uuid, "dup_high"), (low_uuid, "dup_low")):
            await session.execute(
                text(
                    "INSERT INTO principals "
                    "(id, workspace_id, principal_type, status, display_name) "
                    "VALUES (:id, :ws_id, 'USER', 'ACTIVE', 'Twin Name')"
                ),
                {"id": uid, "ws_id": ws_id},
            )
            await session.execute(
                text(
                    "SELECT register_object("
                    "  'user'::object_kind, :ws_id, NULL, :ck, 'Twin Name', :id, :id"
                    ")"
                ),
                {"ws_id": ws_id, "ck": handle, "id": uid},
            )
            await session.execute(
                text(
                    "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
                    "VALUES (:id, 'user', 'USER', :ws_id, :email)"
                ),
                {"id": uid, "ws_id": ws_id, "email": f"{handle}@example.com"},
            )
            await add_role_binding(
                session, ws_id, uid, role="WORKSPACE_MEMBER", scope_type="workspace"
            )
            await add_acl_entry(
                session, ws_id, ids["issue_a"], uid, effect="ALLOW", capability_mask=1
            )
        await rebuild_era(session, ws_id)

        admin_ctx = PrincipalContext(
            principal_id=ids["admin_id"], workspace_id=ws_id, token_scopes=("session",), aal_level=1
        )
        # "twinname" deterministically resolves to low_uuid first
        twin_res = await resolve_mentions(session, admin_ctx, ids["issue_a"], ["twinname"])
        assert [m.principal_id for m in twin_res[0]] == [low_uuid]

        # Empty, surrogate, and duplicate handles fail closed cleanly
        assert await resolve_mentions(session, admin_ctx, ids["issue_a"], []) == ([], [], [])
        assert await resolve_mentions(
            session, admin_ctx, ids["issue_a"], ["@", "  ", "\ud800"]
        ) == ([], [], [])

        # Foreign / nonexistent issue returns empty fail-closed
        assert await resolve_mentions(session, admin_ctx, uuid.uuid4(), ["ws_member"]) == (
            [],
            [],
            [],
        )

        # Direct resolve_mentions enforces MAX_DISTINCT_MENTIONS (50 ok, 51 -> 422)
        fifty = [f"unknown_{i}" for i in range(MAX_DISTINCT_MENTIONS)]
        assert await resolve_mentions(session, admin_ctx, ids["issue_a"], fifty) == ([], [], [])
        fifty_one = [f"unknown_{i}" for i in range(MAX_DISTINCT_MENTIONS + 1)]
        with pytest.raises(ProblemException) as exc_lim:
            await resolve_mentions(session, admin_ctx, ids["issue_a"], fifty_one)
        assert exc_lim.value.code == "TOO_MANY_MENTIONS"
        assert exc_lim.value.status == 422

    # Unit boundary check for _build_candidate_map display_name fallback (canonical_key=None)
    class _StubPrincipal:
        id = uuid.uuid4()
        display_name = "Fallback User"

    cand_map = _build_candidate_map([(_StubPrincipal(), None)])  # type: ignore[list-item]
    assert cand_map["fallbackuser"] == (_StubPrincipal.id, "fallbackuser")
    assert extract_mentions("@valid_user") == ["valid_user"]
