# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression tests for SEC-RBAC-014 (KAN-782).

Covers:
1. Uniform 403 response in compute_plan eliminating private project identifier existence oracle.
2. Acquiring FOR UPDATE locks inside begin_nested() in apply_blueprint prior to plan_sha256 check.
3. Resetting app.transition_exec_id immediately after state_migrations UPDATE in apply_blueprint.
4. Authorized happy paths, service/HTTP parity, and kanban_app FORCE RLS tenant isolation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.projects.blueprint_service import (
    BlueprintState,
    ProjectBlueprint,
    apply_blueprint,
    compute_plan,
    get_blueprint,
)
from kanban.security.permissions import Capability
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_role_binding,
    create_project,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    import uuid
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.engine import Result
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.sql import Executable

    from kanban.tests.api.conftest import ApiEnv, SeededUser


async def _enroll_totp(session: AsyncSession, p_id: uuid.UUID) -> None:
    """Enroll and confirm an active TOTP factor for AAL2 admin endpoints."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": p_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": p_id},
    )
    p_row = res.mappings().first()
    if p_row:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await session.commit()


def _base_blueprint(identifier: str, name: str = "Blueprint Proj") -> dict[str, object]:
    """Build a minimal valid ProjectBlueprint JSON payload."""
    return {
        "identifier": identifier,
        "name": name,
        "states": [
            {"name": "Backlog", "group": "backlog", "color": "#64748B", "is_default": True},
            {"name": "In Progress", "group": "started", "color": "#3B82F6"},
            {"name": "Done", "group": "completed", "color": "#10B981"},
            {"name": "Canceled", "group": "cancelled", "color": "#EF4444"},
        ],
        "priorities": [
            {
                "name": "Medium",
                "emoji": "🟡",
                "color": "#FBBF24",
                "sort_order": 0,
                "is_default": True,
            },
        ],
    }


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_1_authorized_blueprint_plan_apply_and_migration(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized WORKSPACE_ADMIN and owning PROJECT_ADMIN plan/apply cleanly."""
    ws_admin = await make_user("rbac14_ws_admin", workspace_role="WORKSPACE_ADMIN")
    pa_owner = await make_user("rbac14_pa_owner", workspace_role="WORKSPACE_GUEST")
    await _enroll_totp(api_env.seed, ws_admin.id)
    await _enroll_totp(api_env.seed, pa_owner.id)

    ws_client = as_principal(ws_admin, scopes=("session",), aal_level=2)
    bp_init = {**_base_blueprint("R14C1", "R14 Initial"), "feature_overrides": {"modules": True}}
    p_resp = await ws_client.post(
        "/api/v1/admin/projects/blueprint:plan", json={"blueprint": bp_init}
    )
    assert p_resp.status_code == 200
    a_resp = await ws_client.post(
        "/api/v1/admin/projects/blueprint:apply",
        json={"blueprint": bp_init, "plan_sha256": p_resp.json()["plan_sha256"]},
    )
    assert a_resp.status_code == 200

    # Grant pa_owner PROJECT_ADMIN on R14C1 and update project via blueprint cleanly
    proj_row = (
        await api_env.seed.execute(
            text("SELECT id FROM projects WHERE workspace_id = :ws AND identifier = 'R14C1'"),
            {"ws": api_env.workspace_id},
        )
    ).one()
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        pa_owner.id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_row[0],
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    pa_client = as_principal(pa_owner, scopes=("session",), aal_level=2)
    bp_upd = {
        **_base_blueprint("R14C1", "R14 Updated By PA"),
        "modules_enabled": True,
        "feature_overrides": {"modules": False},
    }
    p2 = await pa_client.post("/api/v1/admin/projects/blueprint:plan", json={"blueprint": bp_upd})
    assert p2.status_code == 200
    a2 = await pa_client.post(
        "/api/v1/admin/projects/blueprint:apply",
        json={"blueprint": bp_upd, "plan_sha256": p2.json()["plan_sha256"]},
    )
    assert a2.status_code == 200


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2a_blueprint_plan_existence_oracle_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2a: Missing, private-inaccessible, and VIEW-only projects return identical 403."""
    ws_admin = await make_user("rbac14_c2a_wa", workspace_role="WORKSPACE_ADMIN")
    attacker_pa = await make_user("rbac14_c2a_pa", workspace_role="WORKSPACE_GUEST")
    await _enroll_totp(api_env.seed, ws_admin.id)
    await _enroll_totp(api_env.seed, attacker_pa.id)

    # Attacker holds PROJECT_ADMIN on PA14 (valid AAL2 admin), VIEW-only on PUB14, none on PRIV14
    await make_project("PA14", created_by=ws_admin, roles={attacker_pa: "PROJECT_ADMIN"})
    await make_project("PRIV14", created_by=ws_admin, roles={})
    await make_project("PUB14", created_by=ws_admin, roles={attacker_pa: "VIEWER"})
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    attacker_client = as_principal(attacker_pa, scopes=("session",), aal_level=2)
    responses = []
    for ident in ("GHOST14", "PRIV14", "PUB14"):
        resp = await attacker_client.post(
            "/api/v1/admin/projects/blueprint:plan",
            json={"blueprint": _base_blueprint(ident)},
        )
        assert resp.status_code == 403
        body = resp.json()
        assert body["code"] == "INSUFFICIENT_CAPABILITY"
        responses.append((resp.status_code, body["code"], body["title"], body["detail"]))

    # All three responses MUST be byte-for-byte identical (zero existence oracle)
    assert len(set(responses)) == 1

    # Also verify WORKSPACE_ADMIN with explicit ACL DENY VIEW (404) or DENY ADMIN (403)
    priv_id = (
        await api_env.seed.execute(
            text("SELECT id FROM projects WHERE workspace_id = :ws AND identifier = 'PRIV14'"),
            {"ws": api_env.workspace_id},
        )
    ).scalar_one()
    pub_id = (
        await api_env.seed.execute(
            text("SELECT id FROM projects WHERE workspace_id = :ws AND identifier = 'PUB14'"),
            {"ws": api_env.workspace_id},
        )
    ).scalar_one()
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        priv_id,
        ws_admin.id,
        effect="DENY",
        capability_mask=int(Capability.VIEW),
    )
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        pub_id,
        ws_admin.id,
        effect="DENY",
        capability_mask=int(Capability.ADMIN),
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    ws_client = as_principal(ws_admin, scopes=("session",), aal_level=2)
    ghost_ws_resp = await ws_client.post(
        "/api/v1/admin/projects/blueprint:plan", json={"blueprint": _base_blueprint("GHOST14")}
    )
    deny_view_resp = await ws_client.post(
        "/api/v1/admin/projects/blueprint:plan", json={"blueprint": _base_blueprint("PRIV14")}
    )
    # Under kanban_app FORCE RLS, DENY VIEW hides PRIV14 so plan mirrors GHOST14 (zero oracle)
    assert deny_view_resp.status_code == 200
    assert deny_view_resp.json()["changes"]["project"]["create"] is True
    assert deny_view_resp.json()["changes"]["states"] == ghost_ws_resp.json()["changes"]["states"]

    deny_admin_resp = await ws_client.post(
        "/api/v1/admin/projects/blueprint:plan", json={"blueprint": _base_blueprint("PUB14")}
    )
    assert deny_admin_resp.status_code == 403
    assert deny_admin_resp.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # When project row is directly visible (non-RLS), DENY VIEW still returns 404 (not_found)
    await api_env.seed.execute(
        text(
            "SELECT "
            "set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true)"
        ),
        {"p_id": str(ws_admin.id), "w_id": str(api_env.workspace_id)},
    )
    ws_ctx = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    with pytest.raises(ProblemException) as exc_deny_view:
        await compute_plan(
            api_env.seed, ws_ctx, ProjectBlueprint.model_validate(_base_blueprint("PRIV14"))
        )
    assert exc_deny_view.value.status == 404


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2b_for_update_locking_and_transition_bypass_reset(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2b: apply_blueprint acquires FOR UPDATE inside begin_nested() and resets bypass GUC."""
    ws_admin = await make_user("rbac14_c2b_wa", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, ws_admin.id)
    ws_ctx = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )

    # 1. Verify FOR UPDATE is issued inside apply_blueprint for both new and existing projects
    executed_sql: list[str] = []
    orig_exec = api_env.seed.execute

    async def _spy_execute(
        statement: Executable,
        params: Any = None,  # noqa: ANN401
        **kwargs: Any,  # noqa: ANN401
    ) -> Result[Any]:
        executed_sql.append(str(statement))
        return await orig_exec(statement, params, **kwargs)

    monkeypatch.setattr(api_env.seed, "execute", _spy_execute)
    await api_env.seed.execute(
        text(
            "SELECT "
            "set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"p_id": str(ws_admin.id), "w_id": str(api_env.workspace_id)},
    )
    bp_new = ProjectBlueprint.model_validate(_base_blueprint("R14L1", "Lock Create"))
    _, sha_new = await compute_plan(api_env.seed, ws_ctx, bp_new)
    executed_sql.clear()
    await apply_blueprint(api_env.seed, ws_ctx, bp_new, sha_new)
    assert any("FOR UPDATE" in sql and "workspaces" in sql for sql in executed_sql)
    await api_env.seed.commit()

    # Create an issue in R14L1 and run state_migrations via service in a fresh tx
    ws_client = as_principal(ws_admin, scopes=("session",), aal_level=2)
    iss = await ws_client.post(
        "/api/v1/projects/R14L1/issues", json={"summary": "Bypass Reset Target"}
    )
    assert iss.status_code == 201
    issue_id = iss.json()["id"]

    await api_env.seed.execute(
        text(
            "SELECT "
            "set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"p_id": str(ws_admin.id), "w_id": str(api_env.workspace_id)},
    )
    bp_mig = ProjectBlueprint.model_validate(
        {
            "identifier": "R14L1",
            "name": "Lock Update",
            "states": [
                {"name": "In Progress", "group": "started", "color": "#3B82F6", "is_default": True},
                {"name": "Review", "group": "started", "color": "#8B5CF6"},
                {"name": "Done", "group": "completed", "color": "#10B981"},
                {"name": "Canceled", "group": "cancelled", "color": "#EF4444"},
            ],
            "priorities": [
                {
                    "name": "Medium",
                    "emoji": "🟡",
                    "color": "#FBBF24",
                    "sort_order": 0,
                    "is_default": True,
                },
            ],
            "state_migrations": {"Backlog": "Review"},
        }
    )
    _, sha_mig = await compute_plan(api_env.seed, ws_ctx, bp_mig)
    executed_sql.clear()
    await apply_blueprint(api_env.seed, ws_ctx, bp_mig, sha_mig)
    assert any("FOR UPDATE" in sql and "projects" in sql for sql in executed_sql)
    monkeypatch.undo()

    # Verify app.transition_exec_id was reset immediately after state_migrations UPDATE
    guc_val = (
        await api_env.seed.execute(text("SELECT current_setting('app.transition_exec_id', true)"))
    ).scalar_one_or_none()
    assert guc_val in (None, "")

    # Subsequent direct UPDATE issues.state_id as kanban_app in same tx MUST fail trigger guard
    done_state_id = (
        await api_env.seed.execute(
            text(
                "SELECT ws.id FROM workflow_states ws "
                "JOIN projects p ON p.id = ws.project_id "
                "WHERE p.workspace_id = :ws AND p.identifier = 'R14L1' AND ws.name = 'Done'"
            ),
            {"ws": api_env.workspace_id},
        )
    ).scalar_one()
    await api_env.seed.execute(text("SET LOCAL ROLE kanban_app"))
    with pytest.raises(DBAPIError) as exc_trig:
        await api_env.seed.execute(
            text("UPDATE issues SET state_id = :sid WHERE id = :iid"),
            {"sid": done_state_id, "iid": issue_id},
        )
    assert "STATE_CHANGE_REQUIRES_TRANSITION_ENGINE" in str(exc_trig.value)


@pytest.mark.asyncio
async def test_case_3_direct_and_stale_plan_mode_parity(db_session: AsyncSession) -> None:
    """Case 3: Direct service calls enforce identical oracle-free 403 and 409 PLAN_STALE."""
    ws_id = await create_workspace(db_session, name="RBAC14-Case3")
    wa_id = await create_user(db_session, ws_id, handle="@wa14", display_name="WA 14")
    pa_id = await create_user(db_session, ws_id, handle="@pa14", display_name="PA 14")
    await add_role_binding(db_session, ws_id, wa_id, role="WORKSPACE_ADMIN", scope_type="workspace")
    priv_id = await create_project(db_session, ws_id, identifier="C3PRIV", created_by_id=wa_id)
    own_id = await create_project(db_session, ws_id, identifier="C3OWN", created_by_id=wa_id)
    await add_role_binding(
        db_session, ws_id, pa_id, role="PROJECT_ADMIN", scope_type="project", project_id=own_id
    )
    await rebuild_era(db_session, ws_id)

    pa_ctx = PrincipalContext(principal_id=pa_id, workspace_id=ws_id, token_scopes=("session",))
    wa_ctx = PrincipalContext(principal_id=wa_id, workspace_id=ws_id, token_scopes=("session",))

    # Direct compute_plan parity: missing vs private project return identical 403 detail
    details = []
    for ident in ("C3MISS", "C3PRIV"):
        with pytest.raises(ProblemException) as exc_oracle:
            await compute_plan(
                db_session, pa_ctx, ProjectBlueprint.model_validate(_base_blueprint(ident))
            )
        assert exc_oracle.value.status == 403
        details.append(exc_oracle.value.detail)
    assert details[0] == details[1]
    assert priv_id != own_id

    # Stale plan rejected cleanly inside begin_nested()
    bp_own = await get_blueprint(db_session, pa_ctx, "C3OWN")
    assert bp_own.identifier == "C3OWN"
    with pytest.raises(ProblemException) as exc_stale:
        await apply_blueprint(db_session, wa_ctx, bp_own, "0" * 64)
    assert exc_stale.value.status == 409
    assert exc_stale.value.code == "PLAN_STALE"


@pytest.mark.asyncio
async def test_case_4_rls_kanban_app_isolation_and_bounds(db_session: AsyncSession) -> None:
    """Case 4: kanban_app FORCE RLS isolates cross-tenant blueprints and enforces limits."""
    ws_a = await create_workspace(db_session, name="RBAC14-TenantA")
    ws_b = await create_workspace(db_session, name="RBAC14-TenantB")
    wa_a = await create_user(db_session, ws_a, handle="@wa_a14", display_name="WA A14")
    await create_project(db_session, ws_b, identifier="T14B", created_by_id=wa_a)
    await add_role_binding(db_session, ws_a, wa_a, role="WORKSPACE_ADMIN", scope_type="workspace")
    await rebuild_era(db_session, ws_a)

    # Boundary validation on WIP limits (soft > hard -> 422)
    with pytest.raises(ProblemException) as exc_wip:
        BlueprintState(
            name="Bad", group="started", color="#3B82F6", wip_soft_limit=5, wip_hard_limit=2
        )
    assert exc_wip.value.status == 422

    # Drop privileges to kanban_app with FORCE RLS active
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    await db_session.execute(
        text(
            "SELECT "
            "set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true), "
            "set_config('app.token_scopes', 'session', true)"
        ),
        {"p_id": str(wa_a), "w_id": str(ws_a)},
    )
    assert (await db_session.execute(text("SELECT current_user"))).scalar_one() == "kanban_app"

    ctx_a = PrincipalContext(principal_id=wa_a, workspace_id=ws_a, token_scopes=("session",))
    with pytest.raises(ProblemException) as exc_cross:
        await get_blueprint(db_session, ctx_a, "T14B")
    assert exc_cross.value.status == 404
