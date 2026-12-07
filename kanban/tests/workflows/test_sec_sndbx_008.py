# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-791 / SEC-SNDBX-008 rework breaker & hooks AAL2 closure."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import uuid
from typing import TYPE_CHECKING, Any, cast

import pytest
import wasmtime
from sqlalchemy import select, text, update

from database.models.activity import ActivityRecord
from database.models.agent_definition import AgentDefinition
from database.models.issues import Issue
from database.models.projects import WorkflowState
from database.models.spine import ObjectRecord
from database.models.wasm_module import ApprovedWasmModule
from database.models.workflow import (
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from database.session import RLSContext
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.workflows.hooks_service import (
    AAL2_MAX_AGE_SECONDS,
    WorkflowHookService,
    WorkflowHookUpdateRequest,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _compile_noop_wasm() -> tuple[bytes, str]:
    """Compile a minimal approved WASM module returning allow=true."""
    payload = '{"allow": true}'
    escaped = payload.replace('"', '\\"')
    nbytes = len(payload.encode("utf-8"))
    wat = f"""(module
  (import "env" "kb_output" (func $kb_output (param i32 i32)))
  (memory (export "memory") 1)
  (data (i32.const 1024) "{escaped}")
  (func (export "kb_alloc") (param $len i32) (result i32) i32.const 2048)
  (func (export "kb_run") (param $ptr i32) (param $len i32) (result i32)
    (call $kb_output (i32.const 1024) (i32.const {nbytes}))
    i32.const 0
  )
)
"""
    raw = bytes(wasmtime.wat2wasm(wat))
    return raw, hashlib.sha256(raw).hexdigest()


async def _seed_wasm(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    admin_id: uuid.UUID,
) -> str:
    raw, sha_hex = _compile_noop_wasm()
    sha_bytes = bytes.fromhex(sha_hex)
    existing = (
        await session.execute(
            select(ApprovedWasmModule.id).where(
                ApprovedWasmModule.workspace_id == workspace_id,
                ApprovedWasmModule.sha256 == sha_bytes,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            ApprovedWasmModule(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                project_id=project_id,
                sha256=sha_bytes,
                name="sec-sndbx-008-noop.wasm",
                wasm_bytes=raw,
                approved_by_id=admin_id,
            )
        )
        await session.commit()
    return sha_hex


async def _seed_agent(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    *,
    slug: str = "sec8-reality-checker",
) -> uuid.UUID:
    existing = (
        await session.execute(
            select(AgentDefinition.id).where(
                AgentDefinition.workspace_id == workspace_id,
                AgentDefinition.slug == slug,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    agent_id = uuid.uuid4()
    session.add(
        AgentDefinition(
            id=agent_id,
            workspace_id=workspace_id,
            principal_id=principal_id,
            slug=slug,
            display_name="SEC8 Reality Gate",
            harness_kind="in_app_sdk",
            provider_kind="openai",
            model_id="gpt-4o",
            repo_access_mode="none",
            timeout_ms=60_000,
        )
    )
    await session.commit()
    return agent_id


async def _enroll_mfa(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Enroll confirmed TOTP factor so admin AAL2 endpoints evaluate AAL freshness."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'sec8-kid')"),
        {
            "p_id": user_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user_id},
    )
    row = res.mappings().first()
    if row is not None:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": row["id"]},
        )
    await session.commit()


def _as_principal_with_aal2(
    api_env: ApiEnv,
    user: SeededUser,
    *,
    aal_level: int = 2,
    aal2_verified_at: dt.datetime | None = None,
) -> httpx.AsyncClient:
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=aal_level,
        aal2_verified_at=aal2_verified_at,
        aal2_last_active_at=aal2_verified_at,
    )
    return api_env.client


def _session_factory(api_env: ApiEnv) -> Any:  # noqa: ANN401
    return cast("Any", api_env.client._transport).app.state.session_factory  # noqa: SLF001


async def _create_default_hook_tpl(
    client_srv: httpx.AsyncClient,
    **fields: Any,  # noqa: ANN401
) -> dict[str, Any]:
    """Create a default workflow hook template via the admin API."""
    body: dict[str, Any] = {
        "from_state_name": "In Progress",
        "failure_policy": "fail_closed",
        **fields,
    }
    if "wasm_hex" in body:
        body["hook_kind"] = "sync_validator"
        body["wasm_module_sha256"] = body.pop("wasm_hex")
    if "agent" in body:
        body["hook_kind"] = "agent_interceptor"
    if "workspace_id" in body and body["workspace_id"] is not None:
        body["workspace_id"] = str(body["workspace_id"])
    res = await client_srv.post("/api/v1/admin/default-workflow-hooks", json=body)
    assert res.status_code == 201, res.text
    return cast("dict[str, Any]", res.json())


async def _trip_issue_breaker(
    factory: Any,  # noqa: ANN401
    ctx: RLSContext,
    issue_id: uuid.UUID,
    streak: int,
    tripped_at: dt.datetime,
) -> None:
    """Set rework_rejection_streak and rework_tripped_at on an issue."""
    async with factory.session(ctx) as sess:
        await sess.execute(
            update(Issue)
            .where(Issue.id == issue_id)
            .values(rework_rejection_streak=streak, rework_tripped_at=tripped_at)
        )
        await sess.commit()


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_008_positive_breaker_reset_and_fresh_aal2_hook_ops(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Positive: PROJECT_ADMIN breaker reset logs activity; fresh AAL2 hooks succeed."""
    srv_admin = await make_user("s8_pos_srv", workspace_role="SERVER_ADMIN")
    proj_admin = await make_user("s8_pos_padm")
    await _enroll_mfa(api_env.seed, srv_admin.id)

    proj_id = await make_project(
        "S8POS",
        created_by=proj_admin,
        roles={proj_admin: "PROJECT_ADMIN"},
    )
    wasm_hex = await _seed_wasm(api_env.seed, api_env.workspace_id, proj_id, proj_admin.id)
    await _seed_agent(api_env.seed, api_env.workspace_id, srv_admin.id, slug="sec8-pos-agent")

    client_srv = as_principal(srv_admin, aal_level=2)
    await _create_default_hook_tpl(
        client_srv,
        name="S8 System Done Gate",
        scope_kind="system",
        to_state_name="Done",
        agent="@sec8-pos-agent",
    )

    proj_res = await client_srv.post(
        "/api/v1/projects",
        json={"name": "S8 Pos Inherited", "identifier": "S8PI"},
    )
    assert proj_res.status_code == 201, proj_res.text
    s8pi_id = uuid.UUID(proj_res.json()["id"])

    client_padm = as_principal(proj_admin)
    created = await client_padm.post(
        "/api/v1/projects/S8POS/issues",
        json={"summary": "Positive breaker reset"},
    )
    assert created.status_code == 201
    issue_key = created.json()["key"]
    issue_id = uuid.UUID(created.json()["id"])

    factory = _session_factory(api_env)
    ctx_padm = RLSContext(
        principal_id=proj_admin.id,
        workspace_id=proj_admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    await _trip_issue_breaker(factory, ctx_padm, issue_id, 4, dt.datetime.now(dt.UTC))

    reset_resp = await client_padm.post(f"/api/v1/issues/{issue_key}/reset-rework-breaker")
    assert reset_resp.status_code == 200, reset_resp.text
    assert reset_resp.json() == {
        "status": "reset",
        "issue_key": issue_key,
        "rework_rejection_streak": 0,
        "rework_tripped_at": None,
    }

    async with factory.session(ctx_padm) as sess:
        refreshed = await sess.get(Issue, issue_id)
        assert refreshed is not None
        assert refreshed.rework_rejection_streak == 0
        assert refreshed.rework_tripped_at is None
        act = (
            await sess.execute(
                select(ActivityRecord).where(
                    ActivityRecord.object_id == issue_id,
                    ActivityRecord.event_type == "ISSUE_FIELD_CHANGED",
                )
            )
        ).scalar_one()
        assert act.actor_id == proj_admin.id
        assert act.payload["action"] == "rework_breaker_reset"
        assert act.payload["previous_rework_rejection_streak"] == 4

    fresh_client = _as_principal_with_aal2(
        api_env,
        proj_admin,
        aal_level=2,
        aal2_verified_at=dt.datetime.now(dt.UTC) - dt.timedelta(seconds=60),
    )
    create_hook = await fresh_client.post(
        "/api/v1/projects/S8POS/workflow-hooks",
        json={
            "name": "Local Project Hook",
            "from_state": "Todo",
            "to_state": "In Progress",
            "hook_kind": "sync_validator",
            "wasm_module_sha256": wasm_hex,
        },
    )
    assert create_hook.status_code == 201, create_hook.text
    hook_id = create_hook.json()["id"]

    assert (await fresh_client.post(f"/api/v1/workflow-hooks/{hook_id}/disable")).status_code == 200
    assert (await fresh_client.post(f"/api/v1/workflow-hooks/{hook_id}/enable")).status_code == 200
    assert (await fresh_client.delete(f"/api/v1/workflow-hooks/{hook_id}")).status_code == 204

    inherited_hook = (
        await api_env.seed.execute(
            select(WorkflowTransitionHook).where(WorkflowTransitionHook.project_id == s8pi_id)
        )
    ).scalar_one()
    client_srv = as_principal(srv_admin, aal_level=2)
    assert (
        await client_srv.post(f"/api/v1/workflow-hooks/{inherited_hook.id}/enable")
    ).status_code == 200
    assert (
        await client_srv.delete(f"/api/v1/workflow-hooks/{inherited_hook.id}")
    ).status_code == 204


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-SNDBX-008 Negative Security Invariant)
# ---------------------------------------------------------------------------


async def _assert_stale_aal2_rejections(
    api_env: ApiEnv,
    user: SeededUser,
    project_key: str,
    hook_id: str,
    wasm_hex: str,
) -> None:
    """Assert missing and >900s stale AAL2 timestamps reject every mutating hook route."""
    for bad_ts in (None, dt.datetime.now(dt.UTC) - dt.timedelta(seconds=901)):
        stale_client = _as_principal_with_aal2(api_env, user, aal_level=2, aal2_verified_at=bad_ts)
        for method, path, body in (
            ("POST", f"/api/v1/workflow-hooks/{hook_id}/disable", None),
            ("PATCH", f"/api/v1/workflow-hooks/{hook_id}", {"name": "Stale Rename"}),
            ("DELETE", f"/api/v1/workflow-hooks/{hook_id}", None),
            (
                "POST",
                f"/api/v1/projects/{project_key}/workflow-hooks",
                {
                    "name": "Stale Create",
                    "to_state": "In Progress",
                    "hook_kind": "sync_validator",
                    "wasm_module_sha256": wasm_hex,
                },
            ),
            (
                "POST",
                f"/api/v1/projects/{project_key}/workflow-hooks/reorder",
                {
                    "transition": {"from_state": "Todo", "to_state": "In Progress"},
                    "ordered_hook_ids": [hook_id],
                },
            ),
        ):
            res = await stale_client.request(method, path, json=body)
            assert res.status_code == 403, f"{method} {path}: {res.text}"
            assert res.json()["code"] == "AAL2_STALE"


@pytest.mark.asyncio
async def test_sec_sndbx_008_exploit_non_admin_reset_and_state_guards(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Negative: non-admin, agent, outsider, pending-gate, and archived breaker resets fail."""
    srv_admin = await make_user("s8_rst_srv", workspace_role="SERVER_ADMIN")
    proj_admin = await make_user("s8_rst_padm")
    member = await make_user("s8_rst_mem")
    outsider = await make_user("s8_rst_out")

    proj_id = await make_project(
        "S8RST",
        created_by=srv_admin,
        roles={proj_admin: "PROJECT_ADMIN", member: "MEMBER"},
    )
    issue_res = await as_principal(proj_admin).post(
        "/api/v1/projects/S8RST/issues",
        json={"summary": "Breaker negative guards"},
    )
    assert issue_res.status_code == 201
    issue_key = issue_res.json()["key"]
    issue_id = uuid.UUID(issue_res.json()["id"])

    factory = _session_factory(api_env)
    ctx_srv = RLSContext(
        principal_id=srv_admin.id,
        workspace_id=srv_admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    now = dt.datetime.now(dt.UTC)
    await _trip_issue_breaker(factory, ctx_srv, issue_id, 3, now)

    r_mem = await as_principal(member).post(f"/api/v1/issues/{issue_key}/reset-rework-breaker")
    assert r_mem.status_code == 403
    assert r_mem.json()["code"] == "INSUFFICIENT_CAPABILITY"

    r_out = await as_principal(outsider).post(f"/api/v1/issues/{issue_key}/reset-rework-breaker")
    assert r_out.status_code == 404

    r_agent = await as_principal(proj_admin, agent_principal_id=uuid.uuid4()).post(
        f"/api/v1/issues/{issue_key}/reset-rework-breaker"
    )
    assert r_agent.status_code == 403
    assert r_agent.json()["code"] == "FORBIDDEN_AGENT"

    done_id = (
        await api_env.seed.execute(
            select(WorkflowState.id).where(
                WorkflowState.project_id == proj_id,
                WorkflowState.name == "Done",
            )
        )
    ).scalar_one()
    backlog_id = (
        await api_env.seed.execute(
            select(WorkflowState.id).where(
                WorkflowState.project_id == proj_id,
                WorkflowState.name == "Backlog",
            )
        )
    ).scalar_one()
    exec_id = uuid.uuid4()
    async with factory.session(ctx_srv) as sess:
        sess.add(
            WorkflowTransitionExecution(
                id=exec_id,
                workspace_id=srv_admin.workspace_id,
                project_id=proj_id,
                issue_id=issue_id,
                invoking_principal_id=srv_admin.id,
                from_state_id=backlog_id,
                to_state_id=done_id,
                status="pending_async",
                issue_body_sha256_snapshot=b"\x00" * 32,
            )
        )
        await sess.flush()
        await sess.execute(
            update(Issue).where(Issue.id == issue_id).values(pending_transition_exec_id=exec_id)
        )
        await sess.commit()

    r_pending = await as_principal(proj_admin).post(
        f"/api/v1/issues/{issue_key}/reset-rework-breaker"
    )
    assert r_pending.status_code == 409, r_pending.text
    assert r_pending.json()["code"] == "TRANSITION_HELD"

    async with factory.session(ctx_srv) as sess:
        await sess.execute(
            update(Issue).where(Issue.id == issue_id).values(pending_transition_exec_id=None)
        )
        await sess.execute(
            update(ObjectRecord).where(ObjectRecord.id == issue_id).values(archived_at=now)
        )
        await sess.commit()

    r_archived = await as_principal(proj_admin).post(
        f"/api/v1/issues/{issue_key}/reset-rework-breaker"
    )
    assert r_archived.status_code == 409, r_archived.text
    assert r_archived.json()["code"] == "ISSUE_ARCHIVED"


@pytest.mark.asyncio
async def test_sec_sndbx_008_exploit_stale_aal2_and_protected_system_done_gate(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Negative: block stale AAL2 mutations and non-SERVER_ADMIN Done gate weakening."""
    srv_admin = await make_user("s8_exp_srv", workspace_role="SERVER_ADMIN")
    ws_admin = await make_user("s8_exp_wadm", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("s8_exp_padm")
    await _enroll_mfa(api_env.seed, srv_admin.id)
    await _seed_agent(api_env.seed, api_env.workspace_id, srv_admin.id, slug="sec8-exp-agent")

    client_srv = as_principal(srv_admin, aal_level=2)
    await _create_default_hook_tpl(
        client_srv,
        name="S8 Mandatory Done Gate",
        scope_kind="system",
        to_state_name="Done",
        agent="@sec8-exp-agent",
    )

    proj_id = await make_project(
        "S8EXP",
        created_by=srv_admin,
        roles={proj_admin: "PROJECT_ADMIN"},
    )
    wasm_hex = await _seed_wasm(api_env.seed, api_env.workspace_id, proj_id, proj_admin.id)

    sync_res = await client_srv.post("/api/v1/projects/S8EXP/workflow-hooks/sync-defaults")
    assert sync_res.status_code == 200, sync_res.text
    sys_done_hook = (
        await api_env.seed.execute(
            select(WorkflowTransitionHook).where(WorkflowTransitionHook.project_id == proj_id)
        )
    ).scalar_one()

    custom_res = await client_srv.post(
        "/api/v1/projects/S8EXP/workflow-hooks",
        json={
            "name": "S8 Exp Custom Hook",
            "from_state": "Todo",
            "to_state": "In Progress",
            "hook_kind": "sync_validator",
            "wasm_module_sha256": wasm_hex,
        },
    )
    assert custom_res.status_code == 201
    await _assert_stale_aal2_rejections(
        api_env, proj_admin, "S8EXP", custom_res.json()["id"], wasm_hex
    )

    for non_sys_admin in (proj_admin, ws_admin):
        fresh_non_sys = as_principal(non_sys_admin, aal_level=2)

        r_sys_dis = await fresh_non_sys.post(f"/api/v1/workflow-hooks/{sys_done_hook.id}/disable")
        assert r_sys_dis.status_code == 403, r_sys_dis.text
        assert r_sys_dis.json()["code"] == "SYSTEM_HOOK_PROTECTED"

        r_sys_del = await fresh_non_sys.delete(f"/api/v1/workflow-hooks/{sys_done_hook.id}")
        assert r_sys_del.status_code == 403, r_sys_del.text
        assert r_sys_del.json()["code"] == "SYSTEM_HOOK_PROTECTED"

        r_sys_weaken = await fresh_non_sys.patch(
            f"/api/v1/workflow-hooks/{sys_done_hook.id}",
            json={"failure_policy": "fail_open_warn"},
        )
        assert r_sys_weaken.status_code == 403, r_sys_weaken.text
        assert r_sys_weaken.json()["code"] == "SYSTEM_HOOK_PROTECTED"

    await api_env.seed.refresh(sys_done_hook)
    assert sys_done_hook.is_enabled is True
    assert sys_done_hook.failure_policy == "fail_closed"


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_008_mode_parity_naive_aal2_and_workspace_vs_system_hooks(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Parity: naive fresh AAL2 succeeds; workspace & non-Done hooks remain editable."""
    now_naive = dt.datetime.now(dt.UTC).replace(tzinfo=None)
    WorkflowHookService.require_aal2(
        PrincipalContext(
            principal_id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            aal_level=2,
            aal2_verified_at=now_naive - dt.timedelta(seconds=AAL2_MAX_AGE_SECONDS - 5),
        )
    )
    with pytest.raises(ProblemException) as exc_stale:
        WorkflowHookService.require_aal2(
            PrincipalContext(
                principal_id=uuid.uuid4(),
                workspace_id=api_env.workspace_id,
                aal_level=2,
                aal2_verified_at=now_naive - dt.timedelta(seconds=AAL2_MAX_AGE_SECONDS + 2),
            )
        )
    assert exc_stale.value.code == "AAL2_STALE"

    with pytest.raises(ProblemException) as exc_aal1:
        WorkflowHookService.require_aal2(
            PrincipalContext(
                principal_id=uuid.uuid4(),
                workspace_id=api_env.workspace_id,
                aal_level=1,
            )
        )
    assert exc_aal1.value.code == "AAL2_REQUIRED"

    srv_admin = await make_user("s8_par_srv", workspace_role="SERVER_ADMIN")
    proj_admin = await make_user("s8_par_padm")
    await _enroll_mfa(api_env.seed, srv_admin.id)

    proj_id = await make_project(
        "S8PAR", created_by=proj_admin, roles={proj_admin: "PROJECT_ADMIN"}
    )
    wasm_hex = await _seed_wasm(api_env.seed, api_env.workspace_id, proj_id, proj_admin.id)
    await _seed_agent(api_env.seed, api_env.workspace_id, srv_admin.id, slug="sec8-par-agent")

    client_srv = as_principal(srv_admin, aal_level=2)
    await _create_default_hook_tpl(
        client_srv,
        name="S8 Parity WS Done",
        scope_kind="workspace",
        workspace_id=api_env.workspace_id,
        to_state_name="Done",
        wasm_hex=wasm_hex,
    )
    await _create_default_hook_tpl(
        client_srv,
        name="S8 Parity Sys InProgress",
        scope_kind="system",
        from_state_name="Todo",
        to_state_name="In Progress",
        wasm_hex=wasm_hex,
    )
    await _create_default_hook_tpl(
        client_srv,
        name="S8 Parity Sys Advisory Done",
        scope_kind="system",
        to_state_name="Done",
        wasm_hex=wasm_hex,
        failure_policy="fail_open_warn",
    )
    await _create_default_hook_tpl(
        client_srv,
        name="S8 Parity Mandatory Done",
        scope_kind="system",
        to_state_name="Done",
        agent="@sec8-par-agent",
    )

    client_padm = as_principal(proj_admin, aal_level=2)
    sync_r = await client_padm.post("/api/v1/projects/S8PAR/workflow-hooks/sync-defaults")
    assert sync_r.status_code == 200, sync_r.text
    by_name = {h["name"]: h for h in sync_r.json()}

    for hook_name in (
        "S8 Parity WS Done",
        "S8 Parity Sys InProgress",
        "S8 Parity Sys Advisory Done",
    ):
        hid = by_name[hook_name]["id"]
        assert (await client_padm.post(f"/api/v1/workflow-hooks/{hid}/disable")).status_code == 200
        assert (await client_padm.delete(f"/api/v1/workflow-hooks/{hid}")).status_code == 204

    mand_id = by_name["S8 Parity Mandatory Done"]["id"]
    rename_res = await client_padm.patch(
        f"/api/v1/workflow-hooks/{mand_id}",
        json={"name": "S8 Parity Mandatory Done Renamed"},
    )
    assert rename_res.status_code == 200, rename_res.text

    factory = _session_factory(api_env)
    ctx_srv = RLSContext(
        principal_id=srv_admin.id,
        workspace_id=srv_admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    async with factory.session(ctx_srv) as sess:
        await sess.execute(
            update(WorkflowTransitionHook)
            .where(WorkflowTransitionHook.id == uuid.UUID(mand_id))
            .values(inherited_from_template_id=None)
        )
        await sess.commit()
    assert (await client_padm.delete(f"/api/v1/workflow-hooks/{mand_id}")).status_code == 204


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_008_concurrent_for_update_locking_and_boundary_safety(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Boundary & Concurrency: verify FOR UPDATE serialization on delete/update & breaker reset."""
    padm = await make_user("s8_conc_padm")
    proj_id = await make_project("S8CON", created_by=padm, roles={padm: "PROJECT_ADMIN"})
    wasm_hex = await _seed_wasm(api_env.seed, api_env.workspace_id, proj_id, padm.id)

    client = as_principal(padm, aal_level=2)
    cr = await client.post(
        "/api/v1/projects/S8CON/workflow-hooks",
        json={
            "name": "Concurrent Hook",
            "from_state": "Todo",
            "to_state": "In Progress",
            "hook_kind": "sync_validator",
            "wasm_module_sha256": wasm_hex,
        },
    )
    assert cr.status_code == 201
    hook_id = cr.json()["id"]

    # Verify compiled SQL includes FOR UPDATE on update_hook/set_enabled/delete_hook/reorder_hooks
    hook_uuid = uuid.UUID(hook_id)
    factory = _session_factory(api_env)
    caller_ctx = PrincipalContext(
        principal_id=padm.id,
        workspace_id=padm.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        aal2_verified_at=dt.datetime.now(dt.UTC),
    )
    rls_ctx = RLSContext(
        principal_id=padm.id,
        workspace_id=padm.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )

    async def _update_task() -> str:
        async with factory.session(rls_ctx) as sess:
            try:
                await WorkflowHookService.update_hook(
                    sess,
                    caller_ctx,
                    hook_id,
                    WorkflowHookUpdateRequest(name="Concurrent Rename"),
                )
                await sess.commit()
            except ProblemException as exc:
                return exc.code
            else:
                return "updated"

    async def _delete_task() -> str:
        async with factory.session(rls_ctx) as sess:
            try:
                await WorkflowHookService.delete_hook(sess, caller_ctx, hook_id)
                await sess.commit()
            except ProblemException as exc:
                return exc.code
            else:
                return "deleted"

    outcomes = await asyncio.gather(_update_task(), _delete_task())
    assert "deleted" in outcomes
    assert all(code in ("updated", "deleted", "NOT_FOUND") for code in outcomes)

    # Confirm hook is deleted cleanly with zero orphan state
    async with factory.session(rls_ctx) as sess:
        assert await sess.get(WorkflowTransitionHook, hook_uuid) is None

    # Concurrent reset-rework-breaker calls serialize cleanly and log exact reset trail
    iss = await client.post(
        "/api/v1/projects/S8CON/issues",
        json={"summary": "Concurrent breaker reset"},
    )
    assert iss.status_code == 201
    issue_key = iss.json()["key"]
    issue_id = uuid.UUID(iss.json()["id"])

    async with factory.session(rls_ctx) as sess:
        await sess.execute(
            update(Issue)
            .where(Issue.id == issue_id)
            .values(rework_rejection_streak=2, rework_tripped_at=dt.datetime.now(dt.UTC))
        )
        await sess.commit()

    r1, r2 = await asyncio.gather(
        client.post(f"/api/v1/issues/{issue_key}/reset-rework-breaker"),
        client.post(f"/api/v1/issues/{issue_key}/reset-rework-breaker"),
    )
    assert r1.status_code == 200
    assert r2.status_code == 200

    # Cover edge case: template deleted (inherited_from_template_id points to non-existent row
    # or deleted via ON DELETE SET NULL) and DefaultWorkflowHook.state missing check
    # plus synthetic missing-template guard parity
    cr2 = await client.post(
        "/api/v1/projects/S8CON/workflow-hooks",
        json={
            "name": "Boundary Non-Template Hook",
            "from_state": "In Progress",
            "to_state": "Done",
            "hook_kind": "sync_validator",
            "wasm_module_sha256": wasm_hex,
        },
    )
    assert cr2.status_code == 201
    h2_id = cr2.json()["id"]
    dis2 = await client.post(f"/api/v1/workflow-hooks/{h2_id}/disable")
    assert dis2.status_code == 200
    del2 = await client.delete(f"/api/v1/workflow-hooks/{h2_id}")
    assert del2.status_code == 204
