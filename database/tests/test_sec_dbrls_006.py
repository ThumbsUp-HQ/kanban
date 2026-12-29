# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-786 (SEC-DBRLS-006, CWE-269).

Covers all 4 mandatory test categories:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (SEC-DBRLS-006 Negative Security Invariant)
3. Environment & Mode Compatibility Parity (CredentialBoundary GUCs, ACL isolation)
4. Resource, Concurrency & Boundary Limits (NULL/disabled/keyless, SAVEPOINT)
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Literal

import asyncpg  # type: ignore[import-untyped]
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from database.rls.context import RLSContext, bind_rls_context
from database.tests.test_p1_14_rls_policies import (
    _create_project,
    _create_user,
    _create_workspace,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from database.session import RLSSessionFactory


async def _bind_gucs(  # noqa: PLR0913
    session: AsyncSession,
    *,
    principal_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
    aal_level: int = 1,
    credential_workspaces: str = "",
    credential_projects: str = "",
    ephemeral_project_id: str = "",
    credential_capability_mask: str = "",
    agent_runtime_guc: str = "",
) -> None:
    """Bind transaction-local RLS GUCs on the active session."""
    if principal_id is not None and workspace_id is not None:
        aal_val: Literal[1, 2] = 2 if aal_level == 2 else 1
        await bind_rls_context(
            session,
            RLSContext(
                principal_id=principal_id,
                workspace_id=workspace_id,
                aal_level=aal_val,
            ),
        )
    else:
        await session.execute(
            text(
                "SELECT set_config('app.principal_id', :pid, true), "
                "set_config('app.workspace_id', :ws, true), "
                "set_config('app.aal_level', '1', true)"
            ),
            {
                "pid": str(principal_id) if principal_id is not None else "",
                "ws": str(workspace_id) if workspace_id is not None else "",
            },
        )

    await session.execute(
        text(
            "SELECT set_config('app.credential_workspaces', :cw, true), "
            "set_config('app.credential_projects', :cp, true), "
            "set_config('app.ephemeral_project_id', :eph, true), "
            "set_config('app.credential_capability_mask', :cmask, true), "
            "set_config('app.agent_runtime_principal_id', :ag_rt, true)"
        ),
        {
            "cw": credential_workspaces,
            "cp": credential_projects,
            "eph": ephemeral_project_id,
            "cmask": credential_capability_mask,
            "ag_rt": agent_runtime_guc,
        },
    )


async def _seed_agent_runtime_principal(
    session: AsyncSession,
    ws_id: uuid.UUID,
    *,
    status: str = "ACTIVE",
) -> uuid.UUID:
    """Seed a svc-agent-runtime SERVICE_PRINCIPAL in ws_id."""
    pid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO principals (id, workspace_id, principal_type, display_name, status) "
            "VALUES (:id, :ws_id, 'SERVICE_PRINCIPAL', 'svc-agent-runtime', :status)"
        ),
        {"id": pid, "ws_id": ws_id, "status": status},
    )
    return pid


async def _seed_provider_config(  # noqa: PLR0913
    session: AsyncSession,
    ws_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
    is_enabled: bool = True,
    with_secret: bool = True,
    provider_kind: str = "openai",
    base_url: str | None = "https://api.openai.com/v1",
) -> uuid.UUID:
    """Insert an ai_provider_configs row as superuser."""
    cfg_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO ai_provider_configs ("
            "  id, workspace_id, project_id, provider_kind, display_name, base_url, "
            "  model_allowlist, residency_tier, wrapped_api_key, api_key_nonce, "
            "  wrapped_dek, dek_kid, is_enabled"
            ") VALUES ("
            "  :id, :ws_id, :proj_id, :kind, :disp, :url, "
            "  ARRAY['gpt-4o'], 'default', :key, :nonce, :dek, :kid, :enabled"
            ")"
        ),
        {
            "id": cfg_id,
            "ws_id": ws_id,
            "proj_id": project_id,
            "kind": provider_kind,
            "disp": f"Provider-{cfg_id.hex[:6]}",
            "url": base_url,
            "key": b"\x01wrapped-key" if with_secret else None,
            "nonce": b"123456789012" if with_secret else None,
            "dek": b"\x01wrapped-dek" if with_secret else None,
            "kid": "kek-v1" if with_secret else None,
            "enabled": is_enabled,
        },
    )
    return cfg_id


async def _seed_role(
    session: AsyncSession,
    ws_id: uuid.UUID,
    principal_id: uuid.UUID,
    role: str,
    *,
    project_id: uuid.UUID | None = None,
) -> None:
    """Insert a role_binding as superuser."""
    scope = "server" if role == "SERVER_ADMIN" else ("project" if project_id else "workspace")
    await session.execute(
        text(
            "INSERT INTO role_bindings "
            "(id, workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:id, :ws, :pid, :role, :scope, :proj)"
        ),
        {
            "id": uuid.uuid4(),
            "ws": ws_id,
            "pid": principal_id,
            "role": role,
            "scope": scope,
            "proj": project_id,
        },
    )


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_01_authorized_agent_runtime_and_admin_access(
    db_session: AsyncSession,
) -> None:
    """kanban_agent_runtime + SET ROLE agent-runtime succeeds for svc-agent-runtime & admins."""
    ws_id = await _create_workspace(db_session, slug=f"sec006-pos-{uuid.uuid4().hex[:6]}")
    agent_rt_pid = await _seed_agent_runtime_principal(db_session, ws_id)
    admin_uid, _ = await _create_user(db_session, ws_id, display_name="Admin")
    await _seed_role(db_session, ws_id, admin_uid, "WORKSPACE_ADMIN")

    cfg_openai = await _seed_provider_config(db_session, ws_id, with_secret=True)

    # 1a. Dedicated LOGIN role kanban_agent_runtime executes ai_provider_secret directly
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_agent_runtime"))
    await _bind_gucs(db_session, principal_id=agent_rt_pid, workspace_id=ws_id)
    row = (
        await db_session.execute(
            text(
                "SELECT wrapped_api_key, api_key_nonce, wrapped_dek, dek_kid "
                "FROM ai_provider_secret(:cid)"
            ),
            {"cid": cfg_openai},
        )
    ).one()
    assert bytes(row.wrapped_api_key) == b"\x01wrapped-key"
    assert row.dek_kid == "kek-v1"

    # 1b. Admin principal under kanban_agent_runtime also authorized
    await _bind_gucs(db_session, principal_id=admin_uid, workspace_id=ws_id, aal_level=2)
    admin_row = (
        await db_session.execute(
            text("SELECT dek_kid FROM ai_provider_secret(:cid)"),
            {"cid": cfg_openai},
        )
    ).one()
    assert admin_row.dek_kid == "kek-v1"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-DBRLS-006 Negative Security Invariant)
# ---------------------------------------------------------------------------
def _assert_insufficient_privilege(exc: DBAPIError) -> None:
    """Walk SQLAlchemy/asyncpg exception chain and assert InsufficientPrivilegeError (42501)."""
    assert "permission denied" in str(exc).lower()
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, asyncpg.exceptions.InsufficientPrivilegeError):
            assert cur.sqlstate == "42501"
            return
        nxt = getattr(cur, "orig", None)
        cur = nxt if isinstance(nxt, BaseException) else (cur.__cause__ or cur.__context__)
    pytest.fail(f"Expected asyncpg InsufficientPrivilegeError (42501), got {exc!r}")


@pytest.mark.asyncio
async def test_02a_kanban_app_cannot_invoke_or_assume_agent_runtime(
    db_session: AsyncSession,
) -> None:
    """kanban_app has no agent-runtime membership and cannot call ai_provider_secret."""
    ws_id = await _create_workspace(db_session, slug=f"sec006-app-{uuid.uuid4().hex[:6]}")
    admin_uid, _ = await _create_user(db_session, ws_id, display_name="Admin")
    await _seed_role(db_session, ws_id, admin_uid, "WORKSPACE_ADMIN")
    cfg_id = await _seed_provider_config(db_session, ws_id, with_secret=True)

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await _bind_gucs(db_session, principal_id=admin_uid, workspace_id=ws_id, aal_level=2)

    # 1. Direct call as kanban_app fails permission denied (SQLSTATE 42501)
    with pytest.raises(DBAPIError) as exc_exec:
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT * FROM ai_provider_secret(:cid)"),
                {"cid": cfg_id},
            )
    _assert_insufficient_privilege(exc_exec.value)

    # 2. SET ROLE "agent-runtime" as kanban_app fails permission denied (SQLSTATE 42501)
    with pytest.raises(DBAPIError) as exc_role:
        async with db_session.begin_nested():
            await db_session.execute(text('SET LOCAL ROLE "agent-runtime"'))
    _assert_insufficient_privilege(exc_role.value)

    # 3. SET ROLE kanban_agent_runtime as kanban_app fails permission denied (SQLSTATE 42501)
    with pytest.raises(DBAPIError) as exc_login_role:
        async with db_session.begin_nested():
            await db_session.execute(text("SET LOCAL ROLE kanban_agent_runtime"))
    _assert_insufficient_privilege(exc_login_role.value)


@pytest.mark.asyncio
async def test_02b_ai_provider_secret_blocks_unbound_spoofed_and_low_priv_callers(
    db_session: AsyncSession,
) -> None:
    """Even under agent-runtime role, unbound, credential_workspaces-excluded, and members fail."""
    ws_victim = await _create_workspace(db_session, slug=f"sec006-vic-{uuid.uuid4().hex[:6]}")
    ws_attacker = await _create_workspace(db_session, slug=f"sec006-att-{uuid.uuid4().hex[:6]}")
    member_uid, _ = await _create_user(db_session, ws_victim, display_name="LowPriv Member")
    await _seed_role(db_session, ws_victim, member_uid, "WORKSPACE_MEMBER")
    disabled_rt = await _seed_agent_runtime_principal(db_session, ws_victim, status="DISABLED")
    att_rt = await _seed_agent_runtime_principal(db_session, ws_attacker, status="ACTIVE")
    cfg_victim = await _seed_provider_config(db_session, ws_victim, with_secret=True)

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_agent_runtime"))

    async def _query_secret() -> list[object]:
        res = await db_session.execute(
            text("SELECT * FROM ai_provider_secret(:cid)"),
            {"cid": cfg_victim},
        )
        return list(res.all())

    # 1. Unbound workspace / principal -> 0 rows
    await _bind_gucs(db_session, principal_id=None, workspace_id=None)
    assert await _query_secret() == []

    # 2. Spoofed app.agent_runtime_principal_id GUC with no matching active principal -> 0 rows
    fake_rt = uuid.uuid4()
    await _bind_gucs(
        db_session,
        principal_id=fake_rt,
        workspace_id=ws_victim,
        agent_runtime_guc=str(fake_rt),
    )
    assert await _query_secret() == []

    # 3. Low-privilege WORKSPACE_MEMBER in ws_victim -> 0 rows
    await _bind_gucs(db_session, principal_id=member_uid, workspace_id=ws_victim)
    assert await _query_secret() == []

    # 4. Cross-workspace svc-agent-runtime spoofing app.workspace_id=ws_victim -> 0 rows
    await _bind_gucs(db_session, principal_id=att_rt, workspace_id=ws_victim)
    assert await _query_secret() == []

    # 5. Disabled svc-agent-runtime principal -> 0 rows
    await _bind_gucs(db_session, principal_id=disabled_rt, workspace_id=ws_victim)
    assert await _query_secret() == []

    # 6. Valid svc-agent-runtime excluded by app.credential_workspaces -> 0 rows
    active_rt = uuid.uuid4()
    await db_session.execute(text("RESET ROLE"))
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    await db_session.execute(
        text(
            "INSERT INTO principals (id, workspace_id, principal_type, display_name, status) "
            "VALUES (:id, :ws, 'SERVICE_PRINCIPAL', 'svc-agent-runtime', 'ACTIVE')"
        ),
        {"id": active_rt, "ws": ws_victim},
    )
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_agent_runtime"))
    await _bind_gucs(
        db_session,
        principal_id=active_rt,
        workspace_id=ws_victim,
        credential_workspaces=str(ws_attacker),
    )
    assert await _query_secret() == []


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity (CredentialBoundary, ACLs)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_03_credential_boundary_and_role_acl_parity(
    db_session: AsyncSession,
) -> None:
    """Ephemeral project, credential_projects, and capability_mask restrict ai_provider_secret."""
    ws_id = await _create_workspace(db_session, slug=f"sec006-cb-{uuid.uuid4().hex[:6]}")
    owner_uid, _ = await _create_user(db_session, ws_id, display_name="Proj Owner")
    proj_a, _, _ = await _create_project(
        db_session, ws_id, owner_uid, identifier="PROJA", name="Project A"
    )
    proj_b, _, _ = await _create_project(
        db_session, ws_id, owner_uid, identifier="PROJB", name="Project B"
    )
    rt_pid = await _seed_agent_runtime_principal(db_session, ws_id)

    cfg_ws = await _seed_provider_config(db_session, ws_id, project_id=None, with_secret=True)
    cfg_proj_a = await _seed_provider_config(db_session, ws_id, project_id=proj_a, with_secret=True)

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_agent_runtime"))

    # 3a. Ephemeral project context blocks all secret extraction
    await _bind_gucs(
        db_session,
        principal_id=rt_pid,
        workspace_id=ws_id,
        ephemeral_project_id=str(proj_a),
    )
    assert (
        await db_session.execute(text("SELECT * FROM ai_provider_secret(:c)"), {"c": cfg_proj_a})
    ).all() == []

    # 3b. credential_projects allows proj_a but blocks ws-level and proj_b configs
    await _bind_gucs(
        db_session,
        principal_id=rt_pid,
        workspace_id=ws_id,
        credential_projects=str(proj_a),
    )
    proj_rows = (
        await db_session.execute(
            text("SELECT * FROM ai_provider_secret(:c)"),
            {"c": cfg_proj_a},
        )
    ).all()
    assert len(proj_rows) == 1
    assert (
        await db_session.execute(text("SELECT * FROM ai_provider_secret(:c)"), {"c": cfg_ws})
    ).all() == []

    await _bind_gucs(
        db_session,
        principal_id=rt_pid,
        workspace_id=ws_id,
        credential_projects=str(proj_b),
    )
    assert (
        await db_session.execute(text("SELECT * FROM ai_provider_secret(:c)"), {"c": cfg_proj_a})
    ).all() == []

    # 3c. Zero capability mask blocks secret extraction
    await _bind_gucs(
        db_session,
        principal_id=rt_pid,
        workspace_id=ws_id,
        credential_capability_mask="0",
    )
    assert (
        await db_session.execute(text("SELECT * FROM ai_provider_secret(:c)"), {"c": cfg_ws})
    ).all() == []

    # 3d. ACL isolation parity across unprivileged DB roles
    await db_session.execute(text("RESET ROLE"))
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    for role_name in ("kanban_app", "app_rls_reader", "kanban_relay"):
        can_exec = await db_session.scalar(
            text("SELECT has_function_privilege(:r, 'public.ai_provider_secret(uuid)', 'EXECUTE')"),
            {"r": role_name},
        )
        assert can_exec is False


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_04_null_disabled_keyless_and_savepoint_boundaries(
    db_session: AsyncSession,
) -> None:
    """NULL, missing, disabled, and keyless configs return 0 rows cleanly inside SAVEPOINT."""
    ws_id = await _create_workspace(db_session, slug=f"sec006-bnd-{uuid.uuid4().hex[:6]}")
    rt_pid = await _seed_agent_runtime_principal(db_session, ws_id)
    cfg_disabled = await _seed_provider_config(
        db_session, ws_id, is_enabled=False, with_secret=True
    )
    cfg_keyless = await _seed_provider_config(db_session, ws_id, is_enabled=True, with_secret=False)

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_agent_runtime"))
    await _bind_gucs(db_session, principal_id=rt_pid, workspace_id=ws_id)

    for target_id in (None, uuid.uuid4(), cfg_disabled, cfg_keyless):
        rows = (
            await db_session.execute(
                text("SELECT * FROM ai_provider_secret(:cid)"),
                {"cid": target_id},
            )
        ).all()
        assert rows == []

    # Literal 'NONE' credential_projects & malformed capability_mask fail closed with 0 rows
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    cfg_enabled = await _seed_provider_config(
        db_session, ws_id, project_id=None, is_enabled=True, with_secret=True
    )
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_agent_runtime"))
    for bad_cp, bad_cmask in (
        ("NONE", ""),
        ("not-a-uuid", ""),
        ("", "not-an-int"),
        ("", "999"),
    ):
        await _bind_gucs(
            db_session,
            principal_id=rt_pid,
            workspace_id=ws_id,
            credential_projects=bad_cp,
            credential_capability_mask=bad_cmask,
        )
        bad_rows = (
            await db_session.execute(
                text("SELECT * FROM ai_provider_secret(:cid)"),
                {"cid": cfg_enabled},
            )
        ).all()
        assert bad_rows == []

    # Zero table SELECT on ai_provider_configs and forbidden SET ROLE "agent-runtime"
    with pytest.raises(DBAPIError) as exc_tbl:
        async with db_session.begin_nested():
            await db_session.execute(text("SELECT id FROM public.ai_provider_configs LIMIT 1"))
    assert "permission denied" in str(exc_tbl.value).lower()

    with pytest.raises(DBAPIError) as exc_role:
        async with db_session.begin_nested():
            await db_session.execute(text('SET LOCAL ROLE "agent-runtime"'))
    assert "permission denied" in str(exc_role.value).lower()


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_05_agent_runtime_session_factory_read_only_and_secret_unwrap(
    committed_db_session: AsyncSession,
    pg_worker_db: AsyncEngine,
    agent_runtime_session_factory: RLSSessionFactory,
) -> None:
    """Dedicated kanban_agent_runtime engine enforces non-bypass, read-only, and scoped unwrap."""
    ws_id = await _create_workspace(
        committed_db_session, slug=f"sec006-pool-{uuid.uuid4().hex[:6]}"
    )
    other_ws = await _create_workspace(
        committed_db_session, slug=f"sec006-other-{uuid.uuid4().hex[:6]}"
    )
    rt_pid = await _seed_agent_runtime_principal(committed_db_session, ws_id)
    cfg_id = await _seed_provider_config(
        committed_db_session, ws_id, is_enabled=True, with_secret=True
    )
    await committed_db_session.commit()

    # Verify non-bypass role check passes for kanban_agent_runtime
    await agent_runtime_session_factory.verify_non_bypass_role()

    assert pg_worker_db is not None
    rt_ctx = RLSContext(
        principal_id=rt_pid,
        workspace_id=ws_id,
        read_only=True,
        credential_workspaces=frozenset({ws_id}),
    )
    async with agent_runtime_session_factory.session(rt_ctx) as rt_sess:
        assert await rt_sess.scalar(text("SELECT current_user")) == "kanban_agent_runtime"
        assert await rt_sess.scalar(text("SHOW transaction_read_only")) == "on"
        rows = (
            await rt_sess.execute(
                text("SELECT * FROM public.ai_provider_secret(:cid)"), {"cid": cfg_id}
            )
        ).all()
        assert len(rows) == 1

        with pytest.raises(DBAPIError) as exc_sel:
            await rt_sess.execute(text("SELECT id FROM public.ai_provider_configs LIMIT 1"))
        assert "permission denied" in str(exc_sel.value).lower()

    # Narrowing via empty credential_projects / cross-workspace returns 0 rows
    narrowed_ctx = RLSContext(
        principal_id=rt_pid,
        workspace_id=other_ws,
        read_only=True,
        credential_workspaces=frozenset({other_ws}),
        credential_projects=frozenset(),
        credential_capability_mask=0,
    )
    async with agent_runtime_session_factory.session(narrowed_ctx) as rt_sess_narrow:
        rows_narrow = (
            await rt_sess_narrow.execute(
                text("SELECT * FROM public.ai_provider_secret(:cid)"), {"cid": cfg_id}
            )
        ).all()
        assert rows_narrow == []
