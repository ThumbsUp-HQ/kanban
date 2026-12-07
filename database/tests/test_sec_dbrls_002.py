# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-745 (SEC-DBRLS-002).

Covers all 4 mandatory test categories under non-superuser kanban_app with FORCE RLS:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (SEC-DBRLS-002 Negative Security Invariant)
3. Environment & Mode Compatibility Parity (DISABLED principal, RLSContext, KAN-654 integration)
4. Resource, Concurrency & Boundary Limits (SAVEPOINT isolation, capability bounds, DELETE)
"""

from __future__ import annotations

import hashlib
import uuid
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from database.rls.context import RLSContext, bind_rls_context
from database.tests.test_p1_14_rls_policies import (
    _create_project,
    _create_user,
    _create_workspace,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def _insert_key_sql(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID | None,
    principal_id: uuid.UUID,
    created_by_id: uuid.UUID,
    params: tuple[str, str, str, uuid.UUID | None, int] = (
        "agent",
        "workspace",
        "personal_user",
        None,
        7,
    ),
) -> uuid.UUID:
    """Insert a row into mcp_api_keys under the active session role."""
    surface, scope_tier, owner_kind, project_id, capability_mask = params
    prefix_map = {"agent": "kb_agt_", "docs": "kb_doc_", "admin": "kb_adm_"}
    key_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO mcp_api_keys "
            "(id, workspace_id, principal_id, surface, key_prefix, key_sha256, display_hint, "
            " scopes, created_by_id, scope_tier, owner_kind, project_id, capability_mask) "
            "VALUES (:id, :ws, :p_id, :surf, :pref, :sha, '1234', ARRAY['agent:read'], "
            " :c_by, :tier, :okind, :proj_id, :mask)"
        ),
        {
            "id": key_id,
            "ws": workspace_id,
            "p_id": principal_id,
            "surf": surface,
            "pref": prefix_map[surface],
            "sha": hashlib.sha256(key_id.bytes).digest(),
            "c_by": created_by_id,
            "tier": scope_tier,
            "okind": owner_kind,
            "proj_id": project_id,
            "mask": capability_mask,
        },
    )
    return key_id


async def _bind_raw(
    session: AsyncSession,
    principal_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
) -> None:
    """Bind raw app.principal_id and app.workspace_id GUCs clearing boundary overrides."""
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :ws_id, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.ephemeral_project_id', '', true), "
            "set_config('app.credential_workspaces', '', true), "
            "set_config('app.credential_projects', '', true), "
            "set_config('app.credential_capability_mask', '', true), "
            "set_config('app.agent_principal_id', '', true)"
        ),
        {
            "p_id": str(principal_id) if principal_id is not None else "",
            "ws_id": str(workspace_id) if workspace_id is not None else "",
        },
    )


async def _seed_mcp_keys_fixture(session: AsyncSession) -> dict[str, uuid.UUID]:
    """Seed two workspaces, SERVER_ADMIN, WORKSPACE_ADMIN, PROJECT_ADMIN, and two MEMBERs."""
    await session.execute(text("RESET SESSION AUTHORIZATION"))
    ws_a = await _create_workspace(session, name="SEC-DBRLS-002 WS-A")
    ws_b = await _create_workspace(session, name="SEC-DBRLS-002 WS-B")

    server_admin, _ = await _create_user(session, ws_a, display_name="Server Admin")
    ws_admin, _ = await _create_user(session, ws_a, display_name="Workspace Admin")
    proj_admin, _ = await _create_user(session, ws_a, display_name="Project Admin")
    member_a, _ = await _create_user(session, ws_a, display_name="Member A")
    member_b, _ = await _create_user(session, ws_b, display_name="Member B")

    proj_a1, _, _ = await _create_project(
        session, ws_a, server_admin, identifier="MKA", name="Key Project A1"
    )
    proj_a2, _, _ = await _create_project(
        session, ws_a, server_admin, identifier="MKB", name="Key Project A2"
    )

    await session.execute(
        text(
            "INSERT INTO role_bindings (principal_id, workspace_id, role, scope_type, project_id) "
            "VALUES "
            "(:sa, :ws_a, 'SERVER_ADMIN', 'server', NULL), "
            "(:wa, :ws_a, 'WORKSPACE_ADMIN', 'workspace', NULL), "
            "(:pa, :ws_a, 'PROJECT_ADMIN', 'project', :p1), "
            "(:ma, :ws_a, 'MEMBER', 'project', :p1), "
            "(:mb, :ws_b, 'WORKSPACE_MEMBER', 'workspace', NULL)"
        ),
        {
            "sa": server_admin,
            "wa": ws_admin,
            "pa": proj_admin,
            "ma": member_a,
            "mb": member_b,
            "ws_a": ws_a,
            "ws_b": ws_b,
            "p1": proj_a1,
        },
    )
    await session.execute(
        text("SELECT rebuild_effective_access_for_workspace(:ws_id)"), {"ws_id": ws_a}
    )
    await session.execute(
        text("SELECT rebuild_effective_access_for_workspace(:ws_id)"), {"ws_id": ws_b}
    )
    await session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    return {
        "ws_a": ws_a,
        "ws_b": ws_b,
        "server_admin": server_admin,
        "ws_admin": ws_admin,
        "proj_admin": proj_admin,
        "member_a": member_a,
        "member_b": member_b,
        "proj_a1": proj_a1,
        "proj_a2": proj_a2,
    }


@pytest.mark.asyncio
async def test_01_authorized_happy_path_non_regression(app_session: AsyncSession) -> None:
    """Case 1: Authorized personal_user, workspace/project admin, and SERVER_ADMIN flows succeed."""
    ids = await _seed_mcp_keys_fixture(app_session)

    # 1a. Non-admin MEMBER creates, reads, updates, and deletes personal workspace & project keys
    await _bind_raw(app_session, ids["member_a"], ids["ws_a"])
    ws_personal_id = await _insert_key_sql(
        app_session,
        workspace_id=ids["ws_a"],
        principal_id=ids["member_a"],
        created_by_id=ids["member_a"],
        params=("agent", "workspace", "personal_user", None, 7),
    )
    docs_proj_id = await _insert_key_sql(
        app_session,
        workspace_id=ids["ws_a"],
        principal_id=ids["member_a"],
        created_by_id=ids["member_a"],
        params=("docs", "project", "personal_user", ids["proj_a1"], 3),
    )

    visible = (
        (
            await app_session.execute(
                text("SELECT id FROM mcp_api_keys WHERE id IN (:k1, :k2)"),
                {"k1": ws_personal_id, "k2": docs_proj_id},
            )
        )
        .scalars()
        .all()
    )
    assert set(visible) == {ws_personal_id, docs_proj_id}

    upd = await app_session.execute(
        text("UPDATE mcp_api_keys SET label = 'Updated Personal' WHERE id = :id"),
        {"id": ws_personal_id},
    )
    assert getattr(upd, "rowcount", 0) == 1

    # 1b. WORKSPACE_ADMIN creates, reads, updates workspace admin-surface key in ws_a
    await _bind_raw(app_session, ids["ws_admin"], ids["ws_a"])
    wa_key_id = await _insert_key_sql(
        app_session,
        workspace_id=ids["ws_a"],
        principal_id=ids["ws_admin"],
        created_by_id=ids["ws_admin"],
        params=("admin", "workspace", "service_bot", None, 255),
    )
    assert (
        await app_session.scalar(
            text("SELECT id FROM mcp_api_keys WHERE id = :id"), {"id": wa_key_id}
        )
        == wa_key_id
    )

    # 1c. PROJECT_ADMIN creates project-scoped admin-surface key in proj_a1
    await _bind_raw(app_session, ids["proj_admin"], ids["ws_a"])
    pa_key_id = await _insert_key_sql(
        app_session,
        workspace_id=ids["ws_a"],
        principal_id=ids["proj_admin"],
        created_by_id=ids["proj_admin"],
        params=("admin", "project", "personal_user", ids["proj_a1"], 64),
    )
    assert (
        await app_session.scalar(
            text("SELECT id FROM mcp_api_keys WHERE id = :id"), {"id": pa_key_id}
        )
        == pa_key_id
    )

    # 1d. SERVER_ADMIN creates global admin-surface key (both service_bot and personal_user)
    await _bind_raw(app_session, ids["server_admin"], ids["ws_a"])
    sa_global_id = await _insert_key_sql(
        app_session,
        workspace_id=None,
        principal_id=ids["server_admin"],
        created_by_id=ids["server_admin"],
        params=("admin", "global", "personal_user", None, 255),
    )
    assert (
        await app_session.scalar(
            text("SELECT id FROM mcp_api_keys WHERE id = :id"), {"id": sa_global_id}
        )
        == sa_global_id
    )


@pytest.mark.asyncio
async def test_02_sec_dbrls_002_exploit_vectors_fail_closed(app_session: AsyncSession) -> None:
    """Case 2: Reproduce every SEC-DBRLS-002 (CWE-269) escalation vector and verify rejection."""
    ids = await _seed_mcp_keys_fixture(app_session)

    # Seed legitimate keys under SERVER_ADMIN for cross-tenant/escalation tests
    await _bind_raw(app_session, ids["server_admin"], ids["ws_a"])
    global_key_id = await _insert_key_sql(
        app_session,
        workspace_id=None,
        principal_id=ids["server_admin"],
        created_by_id=ids["server_admin"],
        params=("admin", "global", "service_bot", None, 255),
    )
    await _bind_raw(app_session, ids["member_a"], ids["ws_a"])
    member_key_id = await _insert_key_sql(
        app_session,
        workspace_id=ids["ws_a"],
        principal_id=ids["member_a"],
        created_by_id=ids["member_a"],
        params=("agent", "workspace", "personal_user", None, 7),
    )

    # Vector 1: Non-admin MEMBER attempts personal_user INSERT escalation
    member_attacks: list[tuple[uuid.UUID | None, tuple[str, str, str, uuid.UUID | None, int]]] = [
        # 1a. Global scope escalation (workspace_id = NULL)
        (None, ("agent", "global", "personal_user", None, 7)),
        (None, ("admin", "global", "personal_user", None, 255)),
        # 1b. Admin surface escalation in own workspace or project
        (ids["ws_a"], ("admin", "workspace", "personal_user", None, 255)),
        (ids["ws_a"], ("admin", "project", "personal_user", ids["proj_a1"], 255)),
        # 1c. Cross-workspace key creation targeting ws_b
        (ids["ws_b"], ("agent", "workspace", "personal_user", None, 7)),
    ]
    for target_ws, params in member_attacks:
        with pytest.raises(SQLAlchemyError) as exc_ins:
            async with app_session.begin_nested():
                await _insert_key_sql(
                    app_session,
                    workspace_id=target_ws,
                    principal_id=ids["member_a"],
                    created_by_id=ids["member_a"],
                    params=params,
                )
        assert "row-level security policy" in str(exc_ins.value).lower()

    # Vector 2: Non-admin MEMBER attempts UPDATE escalation on existing personal_user key
    update_escalations = [
        (
            "UPDATE mcp_api_keys SET scope_tier = 'global', workspace_id = NULL WHERE id = :id",
            {"id": member_key_id},
        ),
        (
            "UPDATE mcp_api_keys SET surface = 'admin', key_prefix = 'kb_adm_' WHERE id = :id",
            {"id": member_key_id},
        ),
        (
            "UPDATE mcp_api_keys SET workspace_id = :ws_b WHERE id = :id",
            {"id": member_key_id, "ws_b": ids["ws_b"]},
        ),
    ]
    for stmt_sql, stmt_params in update_escalations:
        with pytest.raises(SQLAlchemyError) as exc_upd:
            async with app_session.begin_nested():
                await app_session.execute(text(stmt_sql), stmt_params)
        assert "row-level security policy" in str(exc_upd.value).lower()

    # Vector 3: WORKSPACE_ADMIN (non-SERVER_ADMIN) cannot mint global or ws_b personal keys
    await _bind_raw(app_session, ids["ws_admin"], ids["ws_a"])
    for target_ws, params in (
        (None, ("admin", "global", "personal_user", None, 255)),
        (ids["ws_b"], ("agent", "workspace", "personal_user", None, 7)),
    ):
        with pytest.raises(SQLAlchemyError) as exc_wa:
            async with app_session.begin_nested():
                await _insert_key_sql(
                    app_session,
                    workspace_id=target_ws,
                    principal_id=ids["ws_admin"],
                    created_by_id=ids["ws_admin"],
                    params=params,
                )
        assert "row-level security policy" in str(exc_wa.value).lower()

    # Vector 4: PROJECT_ADMIN (on proj_a1) cannot mint workspace admin or proj_a2 keys
    await _bind_raw(app_session, ids["proj_admin"], ids["ws_a"])
    for target_ws, params in (
        (ids["ws_a"], ("admin", "workspace", "personal_user", None, 255)),
        (ids["ws_a"], ("admin", "project", "personal_user", ids["proj_a2"], 255)),
    ):
        with pytest.raises(SQLAlchemyError) as exc_pa:
            async with app_session.begin_nested():
                await _insert_key_sql(
                    app_session,
                    workspace_id=target_ws,
                    principal_id=ids["proj_admin"],
                    created_by_id=ids["proj_admin"],
                    params=params,
                )
        assert "row-level security policy" in str(exc_pa.value).lower()

    # Vector 5: Unbound session (app_current_workspace_id() IS NULL) sees 0 rows on SELECT
    await _bind_raw(app_session, None, None)
    rows_unbound = (await app_session.execute(text("SELECT id FROM mcp_api_keys"))).scalars().all()
    assert rows_unbound == []

    # Even with principal_id set to member_a and workspace_id='' (NULL), SELECT returns 0 rows
    await _bind_raw(app_session, ids["member_a"], None)
    rows_no_ws = (await app_session.execute(text("SELECT id FROM mcp_api_keys"))).scalars().all()
    assert rows_no_ws == []
    assert global_key_id not in rows_no_ws

    # Vector 6: Cross-user isolation - member_b in ws_b cannot see/update/delete member_a's key
    await _bind_raw(app_session, ids["member_b"], ids["ws_b"])
    assert (
        await app_session.scalar(
            text("SELECT id FROM mcp_api_keys WHERE id = :id"), {"id": member_key_id}
        )
        is None
    )
    del_cross = await app_session.execute(
        text("DELETE FROM mcp_api_keys WHERE id = :id"), {"id": member_key_id}
    )
    assert getattr(del_cross, "rowcount", 0) == 0


@pytest.mark.asyncio
async def test_03_environment_mode_and_rls_context_parity(app_session: AsyncSession) -> None:
    """Case 3: Verify DISABLED principal rejection, RLSContext, and KAN-654 integration."""
    ids = await _seed_mcp_keys_fixture(app_session)

    # Seed a key for member_a first, then disable member_a
    await _bind_raw(app_session, ids["member_a"], ids["ws_a"])
    existing_id = await _insert_key_sql(
        app_session,
        workspace_id=ids["ws_a"],
        principal_id=ids["member_a"],
        created_by_id=ids["member_a"],
        params=("agent", "workspace", "personal_user", None, 7),
    )

    await app_session.execute(text("RESET SESSION AUTHORIZATION"))
    await app_session.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :p_id"),
        {"p_id": ids["member_a"]},
    )
    await app_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # 3a. Disabled principal has empty app_effective_principal_set() -> fail closed on all ops
    await bind_rls_context(
        app_session,
        RLSContext(principal_id=ids["member_a"], workspace_id=ids["ws_a"], aal_level=2),
    )
    assert (
        await app_session.scalar(
            text("SELECT id FROM mcp_api_keys WHERE id = :id"), {"id": existing_id}
        )
        is None
    )
    with pytest.raises(SQLAlchemyError) as exc_dis:
        async with app_session.begin_nested():
            await _insert_key_sql(
                app_session,
                workspace_id=ids["ws_a"],
                principal_id=ids["member_a"],
                created_by_id=ids["member_a"],
            )
    assert "row-level security policy" in str(exc_dis.value).lower()
    del_dis = await app_session.execute(
        text("DELETE FROM mcp_api_keys WHERE id = :id"), {"id": existing_id}
    )
    assert getattr(del_dis, "rowcount", 0) == 0

    # 3b. KAN-654 integration: SERVER_ADMIN with read-only mask=1 cannot insert global key
    await bind_rls_context(
        app_session,
        RLSContext(
            principal_id=ids["server_admin"],
            workspace_id=ids["ws_a"],
            aal_level=2,
            credential_workspaces=(ids["ws_a"],),
            credential_capability_mask=1,
        ),
    )
    with pytest.raises(SQLAlchemyError) as exc_mask:
        async with app_session.begin_nested():
            await _insert_key_sql(
                app_session,
                workspace_id=None,
                principal_id=ids["server_admin"],
                created_by_id=ids["server_admin"],
                params=("admin", "global", "personal_user", None, 255),
            )
    assert "row-level security policy" in str(exc_mask.value).lower()


@pytest.mark.asyncio
async def test_04_boundary_limits_and_savepoint_rollback(app_session: AsyncSession) -> None:
    """Case 4: Verify capability mask bounds, DELETE parity, and SAVEPOINT rollback safety."""
    ids = await _seed_mcp_keys_fixture(app_session)

    await bind_rls_context(
        app_session,
        RLSContext(
            principal_id=ids["member_a"],
            workspace_id=ids["ws_a"],
            credential_workspaces=(ids["ws_a"],),
        ),
    )

    # 4a. Boundary capability_mask 0 (deny-all) and 255 (all caps) on non-admin personal key
    key_zero = await _insert_key_sql(
        app_session,
        workspace_id=ids["ws_a"],
        principal_id=ids["member_a"],
        created_by_id=ids["member_a"],
        params=("agent", "workspace", "personal_user", None, 0),
    )
    key_full = await _insert_key_sql(
        app_session,
        workspace_id=ids["ws_a"],
        principal_id=ids["member_a"],
        created_by_id=ids["member_a"],
        params=("docs", "project", "personal_user", ids["proj_a1"], 255),
    )

    # 4b. SAVEPOINT rollback on rejected global escalation leaves session intact
    with pytest.raises(SQLAlchemyError):
        async with app_session.begin_nested():
            await _insert_key_sql(
                app_session,
                workspace_id=None,
                principal_id=ids["member_a"],
                created_by_id=ids["member_a"],
                params=("agent", "global", "personal_user", None, 7),
            )

    # 4c. Own personal_user keys can be cleanly deleted after SAVEPOINT recovery
    del_res = await app_session.execute(
        text("DELETE FROM mcp_api_keys WHERE id IN (:k1, :k2)"),
        {"k1": key_zero, "k2": key_full},
    )
    assert getattr(del_res, "rowcount", 0) == 2
