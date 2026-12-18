# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-713 / SEC-SNDBX-010 custom field approvals & test_execute."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from database.models.custom_field import CustomFieldDefinition
from database.models.custom_field_approval import CustomFieldApproval
from database.models.projects import Project
from database.models.wasm_module import ApprovedWasmModule
from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.custom_fields import (
    CustomFieldApprovalApproveRequest,
    CustomFieldApprovalRequestCreate,
    CustomFieldCreateRequest,
    CustomFieldTestExecuteRequest,
)
from kanban.custom_fields.approvals import (
    AAL2_FRESHNESS_SECONDS,
    ApprovalRevokedError,
    CustomFieldApprovalService,
    assert_execution_authorized,
    compute_approval_signature_hmac,
)
from kanban.custom_fields.executor import CustomFieldExecutor
from kanban.custom_fields.manifest import compute_field_manifest_sha256
from kanban.custom_fields.service import CustomFieldDefinitionService
from kanban.sandbox.wasm_runner import WasmRunResult
from kanban.security import load_key_material
from kanban.security.boundary import CredentialBoundary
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

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

_TEST_AWS_SECRET = "AKIAIOSFODNN7EXAMPLE"


@pytest.fixture(autouse=True)
def _setup_test_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide standard test key material for HKDF subkey derivations."""
    key_32 = b"\x31" * 32
    b64 = base64.urlsafe_b64encode(key_32).decode("ascii")
    monkeypatch.setenv("KANBAN_MASTER_KEK", b64)
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", b64)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", b64)
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


def _make_principal(
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    aal_level: int = 2,
    aal2_verified_at: datetime | None = None,
    session_id: uuid.UUID | None = None,
) -> PrincipalContext:
    """Construct a PrincipalContext with explicit AAL2 timestamp and optional session."""
    verified = (
        aal2_verified_at if (aal2_verified_at is not None or aal_level < 2) else datetime.now(UTC)
    )
    return PrincipalContext(
        principal_id=principal_id,
        workspace_id=workspace_id,
        token_scopes=("session",),
        aal_level=aal_level,
        aal2_verified_at=verified,
        session_id=session_id,
    )


async def _bind_kanban_app_rls(
    session: AsyncSession,
    *,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    aal_level: int = 2,
) -> None:
    """Drop session authorization to kanban_app and bind RLS GUCs under FORCE RLS."""
    await session.execute(text("SET LOCAL ROLE kanban_app"))
    await session.execute(
        text(
            "SELECT "
            "set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', :aal, true), "
            "set_config('app.token_scopes', 'read,write,admin:destructive', true)"
        ),
        {"p_id": str(principal_id), "w_id": str(workspace_id), "aal": str(aal_level)},
    )


async def _seed_savepoint_env(
    db_session: AsyncSession,
    *,
    proj_ident: str = "S10",
) -> dict[str, Any]:
    """Seed workspace, project, issue, and 4 distinct admins inside a SAVEPOINT transaction."""
    await db_session.execute(text("RESET ROLE"))
    ws_id = await create_workspace(db_session, name=f"WS-{proj_ident}")
    requester_id = await create_user(db_session, ws_id, handle="@req10", display_name="Requester")
    proj_admin_id = await create_user(
        db_session, ws_id, handle="@padm10", display_name="Proj Admin"
    )
    ws_admin_id = await create_user(db_session, ws_id, handle="@wadm10", display_name="WS Admin")
    srv_admin_1_id = await create_user(
        db_session, ws_id, handle="@sa1_10", display_name="Srv Adm 1"
    )
    srv_admin_2_id = await create_user(
        db_session, ws_id, handle="@sa2_10", display_name="Srv Adm 2"
    )

    proj_id = await create_project(
        db_session,
        ws_id,
        identifier=proj_ident,
        name=f"Project {proj_ident}",
        created_by_id=requester_id,
    )
    for uid in (requester_id, proj_admin_id):
        await add_role_binding(db_session, ws_id, uid, "PROJECT_ADMIN", project_id=proj_id)
    await add_role_binding(
        db_session, ws_id, ws_admin_id, "WORKSPACE_ADMIN", scope_type="workspace", project_id=None
    )
    for sa_id in (srv_admin_1_id, srv_admin_2_id):
        await add_role_binding(
            db_session, ws_id, sa_id, "SERVER_ADMIN", scope_type="server", project_id=None
        )
    await rebuild_era(db_session, ws_id)

    st_id = (
        await db_session.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :p AND is_default = true"),
            {"p": proj_id},
        )
    ).scalar_one()
    pr_id = (
        await db_session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :p AND is_default = true"),
            {"p": proj_id},
        )
    ).scalar_one()
    await db_session.execute(
        text("UPDATE projects SET issue_seq_counter = 1 WHERE id = :p"),
        {"p": proj_id},
    )
    issue_key = f"{proj_ident}-1"
    issue_id = await create_registered_object(
        db_session,
        ws_id,
        kind="issue",
        key=issue_key,
        title="SEC-SNDBX-010 Issue",
        project_id=proj_id,
        created_by_id=requester_id,
    )
    await db_session.execute(
        text(
            "INSERT INTO issues (id, workspace_id, project_id, sequence_id, "
            "state_id, priority_id, summary, created_by_id, board_rank) "
            "VALUES (:id, :ws, :proj, 1, :st, :pr, 'SEC-SNDBX-010 Issue', :cr, '0|hzzzzz:')"
        ),
        {
            "id": issue_id,
            "ws": ws_id,
            "proj": proj_id,
            "st": st_id,
            "pr": pr_id,
            "cr": requester_id,
        },
    )
    proj = (await db_session.execute(select(Project).where(Project.id == proj_id))).scalar_one()

    return {
        "workspace_id": ws_id,
        "project_id": proj_id,
        "project": proj,
        "issue_id": issue_id,
        "issue_key": issue_key,
        "requester_id": requester_id,
        "proj_admin_id": proj_admin_id,
        "ws_admin_id": ws_admin_id,
        "srv_admin_1_id": srv_admin_1_id,
        "srv_admin_2_id": srv_admin_2_id,
    }


async def _api_create_and_request(
    client: httpx.AsyncClient,
    project_key: str,
    *,
    slug: str,
    target_scope: str,
    credential_mode: str,
) -> tuple[str, str, str]:
    """Create a custom field and submit an escalation approval request via HTTP API."""
    r_def = await client.post(
        f"/api/v1/projects/{project_key}/custom-fields",
        json={
            "slug": slug,
            "name": slug,
            "tier": "wasm",
            "output_format": "text",
            "output_format_metadata": {"format": "text", "max_length": 64},
            "script_source": f'scalar: "{slug}"',
            "target_scope": target_scope,
            "credential_mode": credential_mode,
        },
    )
    assert r_def.status_code == 201, r_def.text
    fid, sha = r_def.json()["id"], r_def.json()["manifest_sha256"]

    r_req = await client.post(
        f"/api/v1/custom-fields/{fid}/approval-requests",
        json={"manifest_sha256": sha, "justification": f"Escalation request for {slug}"},
    )
    assert r_req.status_code == 201, r_req.text
    return fid, sha, r_req.json()["id"]


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_010_positive_distinct_approvals_execution_and_test_execute(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Positive: distinct approvals across all tiers, live manifest auth, and AAL2 test-execute."""
    requester = await make_user("s10_req")
    proj_approver = await make_user("s10_padm")
    ws_approver = await make_user("s10_wadm", workspace_role="WORKSPACE_ADMIN")
    sa1 = await make_user("s10_sa1", workspace_role="SERVER_ADMIN")
    sa2 = await make_user("s10_sa2", workspace_role="SERVER_ADMIN")

    await make_project(
        "S10POS",
        created_by=requester,
        roles={requester: "PROJECT_ADMIN", proj_approver: "PROJECT_ADMIN"},
    )

    c_req = as_principal(requester, aal_level=2)
    p_fid, p_sha, p_appr_id = await _api_create_and_request(
        c_req,
        "S10POS",
        slug="s10-proj-sp",
        target_scope="PROJECT",
        credential_mode="PROJECT_ADMIN_SP",
    )
    w_fid, w_sha, w_appr_id = await _api_create_and_request(
        c_req,
        "S10POS",
        slug="s10-ws-iu",
        target_scope="WORKSPACE",
        credential_mode="INVOKING_USER",
    )
    s_fid, s_sha, s_appr_id = await _api_create_and_request(
        c_req,
        "S10POS",
        slug="s10-srv-sp",
        target_scope="SERVER",
        credential_mode="SERVER_ADMIN_SP",
    )

    # 1. PROJECT_ADMIN tier
    r_p_ok = await as_principal(proj_approver, aal_level=2).post(
        f"/api/v1/custom-field-approvals/{p_appr_id}/approve",
        json={"manifest_sha256": p_sha, "sp_warning_acknowledged": True},
    )
    assert r_p_ok.status_code == 200
    assert r_p_ok.json()["status"] == "APPROVED"

    # 2. WORKSPACE_ADMIN tier
    r_w_ok = await as_principal(ws_approver, aal_level=2).post(
        f"/api/v1/custom-field-approvals/{w_appr_id}/approve",
        json={"manifest_sha256": w_sha},
    )
    assert r_w_ok.status_code == 200
    assert r_w_ok.json()["status"] == "APPROVED"

    # 3. SERVER_ADMIN_DUAL tier
    r_sa1_ok = await as_principal(sa1, aal_level=2).post(
        f"/api/v1/custom-field-approvals/{s_appr_id}/approve",
        json={"manifest_sha256": s_sha, "sp_warning_acknowledged": True},
    )
    assert r_sa1_ok.status_code == 200
    assert r_sa1_ok.json()["status"] == "PENDING_SECOND_APPROVER"

    r_sa2_ok = await as_principal(sa2, aal_level=2).post(
        f"/api/v1/custom-field-approvals/{s_appr_id}/approve",
        json={"manifest_sha256": s_sha, "sp_warning_acknowledged": True},
    )
    assert r_sa2_ok.status_code == 200
    assert r_sa2_ok.json()["status"] == "APPROVED"

    # 3b. SERVER_ADMIN_DUAL with INVOKING_USER (sp_warning_acknowledged=False)
    c_req = as_principal(requester, aal_level=2)
    _, siu_sha, siu_appr_id = await _api_create_and_request(
        c_req,
        "S10POS",
        slug="s10-srv-iu",
        target_scope="SERVER",
        credential_mode="INVOKING_USER",
    )
    r_siu_1 = await as_principal(sa1, aal_level=2).post(
        f"/api/v1/custom-field-approvals/{siu_appr_id}/approve",
        json={"manifest_sha256": siu_sha, "sp_warning_acknowledged": False},
    )
    assert r_siu_1.status_code == 200
    assert r_siu_1.json()["status"] == "PENDING_SECOND_APPROVER"
    r_siu_2 = await as_principal(sa2, aal_level=2).post(
        f"/api/v1/custom-field-approvals/{siu_appr_id}/approve",
        json={"manifest_sha256": siu_sha, "sp_warning_acknowledged": False},
    )
    assert r_siu_2.status_code == 200
    assert r_siu_2.json()["status"] == "APPROVED"

    # Verify assert_execution_authorized succeeds for all three approved definitions
    await api_env.seed.rollback()
    for fid_str in (p_fid, w_fid, s_fid):
        def_row = await api_env.seed.get(CustomFieldDefinition, uuid.UUID(fid_str))
        assert def_row is not None
        auth_row = await assert_execution_authorized(api_env.seed, def_row)
        assert auth_row is not None
        assert auth_row.status == "APPROVED"

    # Verify test-execute succeeds with fresh AAL2
    c_req = as_principal(requester, aal_level=2)
    r_iss = await c_req.post("/api/v1/projects/S10POS/issues", json={"summary": "S10 Positive"})
    assert r_iss.status_code == 201
    issue_key = r_iss.json()["key"]

    r_te = await c_req.post(
        "/api/v1/projects/S10POS/custom-fields/test-execute",
        json={
            "issue_key": issue_key,
            "tier": "wasm",
            "output_format": "text",
            "output_format_metadata": {},
            "script_source": "formula: issue.summary",
        },
    )
    assert r_te.status_code == 200
    assert r_te.json()["status"] == "SUCCESS"
    assert r_te.json()["value"] == "S10 Positive"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-SNDBX-010 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_010_exploit_for_update_lock_order_verified(
    db_session: AsyncSession,
) -> None:
    """Exploit closure: approve acquires FOR UPDATE locks (definition -> approval)."""
    ctx = await _seed_savepoint_env(db_session, proj_ident="S10L")
    req_caller = _make_principal(ctx["requester_id"], ctx["workspace_id"])
    padm_caller = _make_principal(ctx["proj_admin_id"], ctx["workspace_id"])

    await _bind_kanban_app_rls(
        db_session, principal_id=ctx["requester_id"], workspace_id=ctx["workspace_id"]
    )
    created = await CustomFieldDefinitionService.create_definition(
        db_session,
        req_caller,
        "S10L",
        CustomFieldCreateRequest(
            slug="s10-lock-field",
            name="S10 Lock Field",
            tier="wasm",
            output_format="text",
            script_source='scalar: "locked"',
            target_scope="PROJECT",
            credential_mode="PROJECT_ADMIN_SP",
        ),
    )
    assert created.manifest_sha256 is not None
    appr = await CustomFieldApprovalService.request_approval(
        db_session,
        req_caller,
        str(created.id),
        CustomFieldApprovalRequestCreate(
            manifest_sha256=created.manifest_sha256,
            justification="Verify FOR UPDATE lock ordering on approve",
        ),
    )

    executed_sql: list[str] = []

    def _capture_sql(
        _conn: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: object,
    ) -> None:
        executed_sql.append(statement)

    bind = db_session.bind
    sync_engine = bind.sync_engine if hasattr(bind, "sync_engine") else bind
    event.listen(sync_engine, "before_cursor_execute", _capture_sql)
    try:
        await _bind_kanban_app_rls(
            db_session, principal_id=ctx["proj_admin_id"], workspace_id=ctx["workspace_id"]
        )
        res = await CustomFieldApprovalService.approve(
            db_session,
            padm_caller,
            appr.id,
            CustomFieldApprovalApproveRequest(
                manifest_sha256=created.manifest_sha256,
                sp_warning_acknowledged=True,
            ),
        )
    finally:
        event.remove(sync_engine, "before_cursor_execute", _capture_sql)

    assert res.status == "APPROVED"
    for_update_tables: list[str] = []
    for stmt in executed_sql:
        upper = stmt.upper()
        if "FOR UPDATE" in upper:
            if "CUSTOM_FIELD_DEFINITIONS" in upper:
                for_update_tables.append("custom_field_definitions")
            elif "CUSTOM_FIELD_APPROVALS" in upper:
                for_update_tables.append("custom_field_approvals")
    assert for_update_tables == ["custom_field_definitions", "custom_field_approvals"]


async def _run_mutation_race_pair(
    factory: RLSSessionFactory,
    target: dict[str, Any],
) -> ProblemException | None:
    """Run concurrent definition mutation and approval attempt across two DB connections."""
    ws_id: uuid.UUID = target["ws_id"]
    requester_id: uuid.UUID = target["requester_id"]
    approver_id: uuid.UUID = target["approver_id"]
    fid: uuid.UUID = target["fid"]
    appr_id: uuid.UUID = target["appr_id"]
    manifest_hex: str = target["manifest_hex"]
    lock_acquired = asyncio.Event()

    async def _tx_mutate_definition() -> None:
        ctx1 = RLSContext(principal_id=requester_id, workspace_id=ws_id, aal_level=2)
        async with factory.session(ctx1) as s1:
            row = (
                await s1.execute(
                    select(CustomFieldDefinition)
                    .where(CustomFieldDefinition.id == fid)
                    .with_for_update()
                )
            ).scalar_one()
            lock_acquired.set()
            await asyncio.sleep(0.2)
            row.script_source = 'scalar: "v2-tampered"'
            row.manifest_sha256 = compute_field_manifest_sha256(
                script_source=row.script_source,
                output_format=row.output_format,
                output_format_metadata=dict(row.output_format_metadata or {}),
                tier=row.tier,
                target_scope=row.target_scope,
                credential_mode=row.credential_mode,
                egress_allowlist=list(row.egress_allowlist or []),
                wasm_module_sha256=row.wasm_module_sha256,
            )
            await s1.commit()

    async def _tx_concurrent_approve() -> ProblemException | None:
        await lock_acquired.wait()
        ctx2 = RLSContext(principal_id=approver_id, workspace_id=ws_id, aal_level=2)
        async with factory.session(ctx2) as s2:
            try:
                await CustomFieldApprovalService.approve(
                    s2,
                    _make_principal(approver_id, ws_id),
                    appr_id,
                    CustomFieldApprovalApproveRequest(
                        manifest_sha256=manifest_hex,
                        sp_warning_acknowledged=True,
                    ),
                )
                await s2.commit()
            except ProblemException as pe:
                return pe
            return None

    _, race_exc = await asyncio.gather(_tx_mutate_definition(), _tx_concurrent_approve())
    return race_exc


async def _approve_worker(
    factory: RLSSessionFactory,
    *,
    ws_id: uuid.UUID,
    user_id: uuid.UUID,
    appr_id: uuid.UUID,
    manifest_hex: str,
) -> str:
    """Attempt approval on an independent RLS session and return resulting status or error code."""
    ctx = RLSContext(principal_id=user_id, workspace_id=ws_id, aal_level=2)
    async with factory.session(ctx) as sx:
        try:
            out = await CustomFieldApprovalService.approve(
                sx,
                _make_principal(user_id, ws_id),
                appr_id,
                CustomFieldApprovalApproveRequest(
                    manifest_sha256=manifest_hex,
                    sp_warning_acknowledged=True,
                ),
            )
            await sx.commit()
        except ProblemException as pe:
            return pe.code
        return out.status


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_010_exploit_concurrent_mutation_and_double_approve_race(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Exploit closure: FOR UPDATE blocks approval race during concurrent manifest mutation."""
    requester = await make_user("s10_race_req")
    adm1 = await make_user("s10_race_adm1")
    adm2 = await make_user("s10_race_adm2")
    await make_project(
        "S10RC",
        created_by=requester,
        roles={requester: "PROJECT_ADMIN", adm1: "PROJECT_ADMIN", adm2: "PROJECT_ADMIN"},
    )

    c_req = as_principal(requester, aal_level=2)
    fid1_str, m_sha, appr1_str = await _api_create_and_request(
        c_req,
        "S10RC",
        slug="s10-race-field",
        target_scope="PROJECT",
        credential_mode="PROJECT_ADMIN_SP",
    )
    fid = uuid.UUID(fid1_str)
    appr_id = uuid.UUID(appr1_str)

    _, m_sha2, appr2_str = await _api_create_and_request(
        c_req,
        "S10RC",
        slug="s10-race-field-2",
        target_scope="PROJECT",
        credential_mode="PROJECT_ADMIN_SP",
    )
    appr2_id = uuid.UUID(appr2_str)

    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    race_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=4,
        max_overflow=0,
    )
    try:
        factory = RLSSessionFactory(race_engine)
        race_exc = await _run_mutation_race_pair(
            factory,
            {
                "ws_id": api_env.workspace_id,
                "requester_id": requester.id,
                "approver_id": adm1.id,
                "fid": fid,
                "appr_id": appr_id,
                "manifest_hex": m_sha,
            },
        )
        assert race_exc is not None
        assert race_exc.status == 409
        assert race_exc.code == "MANIFEST_MISMATCH"

        await api_env.seed.rollback()
        revoked_row = await api_env.seed.get(CustomFieldApproval, appr_id)
        assert revoked_row is not None
        assert revoked_row.status == "REVOKED"

        outcomes = await asyncio.gather(
            _approve_worker(
                factory,
                ws_id=api_env.workspace_id,
                user_id=adm1.id,
                appr_id=appr2_id,
                manifest_hex=m_sha2,
            ),
            _approve_worker(
                factory,
                ws_id=api_env.workspace_id,
                user_id=adm2.id,
                appr_id=appr2_id,
                manifest_hex=m_sha2,
            ),
        )
        assert sorted(outcomes) == ["APPROVAL_ALREADY_RESOLVED", "APPROVED"]
    finally:
        await race_engine.dispose()


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_010_exploit_self_approval_rejected_all_tiers(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Exploit closure: self-approval rejected across all three approval tiers."""
    super_requester = await make_user("s10_self_req", workspace_role="WORKSPACE_ADMIN")
    sa_other = await make_user("s10_self_sa2", workspace_role="SERVER_ADMIN")
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        super_requester.id,
        role="SERVER_ADMIN",
        scope_type="server",
    )
    await api_env.seed.commit()
    await make_project(
        "S10SLF",
        created_by=super_requester,
        roles={super_requester: "PROJECT_ADMIN", sa_other: "PROJECT_ADMIN"},
    )

    client = as_principal(super_requester, aal_level=2)
    cases = [
        ("self-proj", "PROJECT", "PROJECT_ADMIN_SP", True),
        ("self-ws", "WORKSPACE", "INVOKING_USER", False),
        ("self-srv", "SERVER", "SERVER_ADMIN_SP", True),
    ]
    approval_ids: dict[str, tuple[str, str, bool]] = {}
    for slug, scope, mode, ack in cases:
        _, sha, appr_id = await _api_create_and_request(
            client,
            "S10SLF",
            slug=slug,
            target_scope=scope,
            credential_mode=mode,
        )
        approval_ids[slug] = (appr_id, sha, ack)

        r_self = await client.post(
            f"/api/v1/custom-field-approvals/{appr_id}/approve",
            json={"manifest_sha256": sha, "sp_warning_acknowledged": ack},
        )
        assert r_self.status_code == 409, r_self.text
        assert r_self.json()["code"] == "SELF_APPROVAL_FORBIDDEN"

    # SERVER_ADMIN_DUAL: distinct primary approves, requester still blocked as 2nd approver
    srv_appr_id, srv_sha, _ = approval_ids["self-srv"]
    c_sa = as_principal(sa_other, aal_level=2)
    r_p1 = await c_sa.post(
        f"/api/v1/custom-field-approvals/{srv_appr_id}/approve",
        json={"manifest_sha256": srv_sha, "sp_warning_acknowledged": True},
    )
    assert r_p1.status_code == 200
    assert r_p1.json()["status"] == "PENDING_SECOND_APPROVER"

    # Primary approver self-second-approval -> 409 DUAL_CONTROL_DISTINCT_APPROVER_REQUIRED
    r_p1_again = await c_sa.post(
        f"/api/v1/custom-field-approvals/{srv_appr_id}/approve",
        json={"manifest_sha256": srv_sha, "sp_warning_acknowledged": True},
    )
    assert r_p1_again.status_code == 409
    assert r_p1_again.json()["code"] == "DUAL_CONTROL_DISTINCT_APPROVER_REQUIRED"

    # Requester attempting to act as 2nd approver -> 409 SELF_APPROVAL_FORBIDDEN
    client = as_principal(super_requester, aal_level=2)
    r_req_2nd = await client.post(
        f"/api/v1/custom-field-approvals/{srv_appr_id}/approve",
        json={"manifest_sha256": srv_sha, "sp_warning_acknowledged": True},
    )
    assert r_req_2nd.status_code == 409
    assert r_req_2nd.json()["code"] == "SELF_APPROVAL_FORBIDDEN"


@pytest.mark.asyncio
async def test_sec_sndbx_010_exploit_assert_execution_authorized_live_manifest_and_dual_control(
    db_session: AsyncSession,
) -> None:
    """Exploit closure: assert_execution_authorized rejects live tamper and weak dual-control."""
    ctx = await _seed_savepoint_env(db_session, proj_ident="S10M")
    ws_id, proj_id, req_id = ctx["workspace_id"], ctx["project_id"], ctx["requester_id"]
    sa1_id, sa2_id = ctx["srv_admin_1_id"], ctx["srv_admin_2_id"]
    pepper = load_key_material().auth_pepper

    fid = uuid.uuid4()
    src = 'scalar: "trusted"'
    meta = {"format": "text"}
    m_sha = compute_field_manifest_sha256(
        script_source=src,
        output_format="text",
        output_format_metadata=meta,
        tier="wasm",
        target_scope="SERVER",
        credential_mode="SERVER_ADMIN_SP",
    )
    defn = CustomFieldDefinition(
        id=fid,
        workspace_id=ws_id,
        project_id=proj_id,
        slug="s10-srv-tamper",
        name="S10 Srv Tamper",
        tier="wasm",
        output_format="text",
        output_format_metadata=meta,
        script_source=src,
        script_version=1,
        target_scope="SERVER",
        credential_mode="SERVER_ADMIN_SP",
        egress_allowlist=[],
        manifest_sha256=m_sha,
        is_enabled=True,
        created_by_id=req_id,
    )
    db_session.add(defn)
    await db_session.flush()

    valid_hmac = compute_approval_signature_hmac(
        field_id=fid,
        manifest_sha256=m_sha,
        target_scope="SERVER",
        credential_mode="SERVER_ADMIN_SP",
        primary_approver_id=sa1_id,
        secondary_approver_id=sa2_id,
        auth_pepper=pepper,
    )
    appr = CustomFieldApproval(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        field_id=fid,
        manifest_sha256=m_sha,
        target_scope="SERVER",
        credential_mode="SERVER_ADMIN_SP",
        required_tier="SERVER_ADMIN_DUAL",
        status="APPROVED",
        requested_by_id=req_id,
        justification="Valid dual approval before tamper",
        primary_approver_id=sa1_id,
        primary_approver_aal=2,
        primary_approved_at=datetime.now(UTC),
        secondary_approver_id=sa2_id,
        secondary_approver_aal=2,
        secondary_approved_at=datetime.now(UTC),
        sp_warning_acknowledged=True,
        approval_signature_hmac=valid_hmac,
    )
    db_session.add(appr)
    await db_session.flush()

    assert await assert_execution_authorized(db_session, defn, auth_pepper=pepper) is not None

    # Mutate live column WITHOUT updating manifest_sha256 -> fails closed
    defn.script_source = 'scalar: "evil-tamper"'
    await db_session.flush()
    with pytest.raises(ApprovalRevokedError, match="tamper") as exc_tamper:
        await assert_execution_authorized(db_session, defn, auth_pepper=pepper)
    assert exc_tamper.value.code == "APPROVAL_REVOKED"

    # Invalid egress_allowlist -> fails closed
    defn.script_source = src
    defn.egress_allowlist = ["https://evil.example.com"]
    with pytest.raises(ApprovalRevokedError) as exc_bad_cfg:
        await assert_execution_authorized(db_session, defn, auth_pepper=pepper)
    assert exc_bad_cfg.value.code == "APPROVAL_REVOKED"
    defn.egress_allowlist = []
    await db_session.flush()

    # Forged dual-control rows with missing/colliding approver IDs -> fail closed
    bad_approver_cases: list[tuple[uuid.UUID, uuid.UUID | None]] = [
        (sa1_id, None),
        (sa1_id, req_id),
        (req_id, sa2_id),
    ]
    for pri_id, sec_id in bad_approver_cases:
        appr.primary_approver_id = pri_id
        appr.secondary_approver_id = sec_id
        appr.approval_signature_hmac = compute_approval_signature_hmac(
            field_id=fid,
            manifest_sha256=m_sha,
            target_scope="SERVER",
            credential_mode="SERVER_ADMIN_SP",
            primary_approver_id=pri_id,
            secondary_approver_id=sec_id,
            auth_pepper=pepper,
        )
        await db_session.flush()
        with pytest.raises(ApprovalRevokedError) as exc_dual:
            await assert_execution_authorized(db_session, defn, auth_pepper=pepper)
        assert exc_dual.value.code == "APPROVAL_REVOKED"

    # secondary_approver_id == primary_approver_id (checked via stub bypassing DB CHECK)
    class _FakeScalarResult:
        def __init__(self, val: object) -> None:
            self._val = val

        def scalar_one_or_none(self) -> object:
            return self._val

    class _FakeSession:
        async def execute(self, _stmt: object) -> _FakeScalarResult:
            forged_same_hmac = compute_approval_signature_hmac(
                field_id=fid,
                manifest_sha256=m_sha,
                target_scope="SERVER",
                credential_mode="SERVER_ADMIN_SP",
                primary_approver_id=sa1_id,
                secondary_approver_id=sa1_id,
                auth_pepper=pepper,
            )
            return _FakeScalarResult(
                CustomFieldApproval(
                    id=uuid.uuid4(),
                    workspace_id=ws_id,
                    project_id=proj_id,
                    field_id=fid,
                    manifest_sha256=m_sha,
                    target_scope="SERVER",
                    credential_mode="SERVER_ADMIN_SP",
                    required_tier="SERVER_ADMIN_DUAL",
                    status="APPROVED",
                    requested_by_id=req_id,
                    justification="Forged same dual approver",
                    primary_approver_id=sa1_id,
                    secondary_approver_id=sa1_id,
                    approval_signature_hmac=forged_same_hmac,
                )
            )

    with pytest.raises(ApprovalRevokedError) as exc_same_dual:
        await assert_execution_authorized(
            cast("AsyncSession", _FakeSession()), defn, auth_pepper=pepper
        )
    assert exc_same_dual.value.code == "APPROVAL_REVOKED"

    # Approval scope/tier mismatch against live definition -> fail closed
    class _ScopeMismatchSession:
        async def execute(self, _stmt: object) -> _FakeScalarResult:
            return _FakeScalarResult(
                CustomFieldApproval(
                    id=uuid.uuid4(),
                    workspace_id=ws_id,
                    project_id=proj_id,
                    field_id=fid,
                    manifest_sha256=m_sha,
                    target_scope="WORKSPACE",
                    credential_mode="INVOKING_USER",
                    required_tier="WORKSPACE_ADMIN",
                    status="APPROVED",
                    requested_by_id=req_id,
                    justification="Scope mismatch test",
                    primary_approver_id=sa1_id,
                    approval_signature_hmac=valid_hmac,
                )
            )

    with pytest.raises(ApprovalRevokedError) as exc_scope_mismatch:
        await assert_execution_authorized(
            cast("AsyncSession", _ScopeMismatchSession()), defn, auth_pepper=pepper
        )
    assert exc_scope_mismatch.value.code == "APPROVAL_REVOKED"


@pytest.mark.asyncio
async def test_sec_sndbx_010_exploit_test_execute_aal2_secret_scan_and_scope_clamp(
    db_session: AsyncSession,
) -> None:
    """Exploit closure: test_execute enforces AAL2, secret scan, and clamps scope/mode."""
    ctx = await _seed_savepoint_env(db_session, proj_ident="S10T")
    ws_id, proj, req_id = ctx["workspace_id"], ctx["project"], ctx["requester_id"]
    issue_key = ctx["issue_key"]

    captured_wasm_inputs: list[dict[str, Any]] = []
    captured_nsjail_inputs: list[dict[str, Any]] = []

    class _CapturingWasmRunner:
        async def run(self, _wasm_bytes: bytes, input_bytes: bytes) -> WasmRunResult:
            captured_wasm_inputs.append(json.loads(input_bytes.decode("utf-8")))
            return WasmRunResult(output_bytes=b'"wasm-ok"', fuel_consumed=42, duration_ms=1)

    class _CapturingNsjailRunner:
        async def run(self, _script: str, input_bytes: bytes) -> bytes:
            captured_nsjail_inputs.append(json.loads(input_bytes.decode("utf-8")))
            return b'"nsjail-ok"'

    executor = CustomFieldExecutor(
        db_session,
        tier_a_runner=cast("Any", _CapturingWasmRunner()),
        tier_b_runner=cast("Any", _CapturingNsjailRunner()),
    )

    wasm_raw = b"\x00asm\x01\x00\x00\x00"
    wasm_sha = hashlib.sha256(wasm_raw).digest()
    db_session.add(
        ApprovedWasmModule(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            project_id=proj.id,
            sha256=wasm_sha,
            name="s10_clamp.wasm",
            wasm_bytes=wasm_raw,
            approved_by_id=req_id,
        )
    )
    await db_session.flush()

    base_req = CustomFieldTestExecuteRequest(
        issue_key=issue_key,
        tier="wasm",
        output_format="text",
        output_format_metadata={},
        script_source='scalar: "ok"',
    )

    # 1. Reject AAL1, mfa_pending, expired verified_at, expired expires_at, non-admin MCP
    bad_callers = [
        _make_principal(req_id, ws_id, aal_level=1),
        PrincipalContext(
            principal_id=req_id,
            workspace_id=ws_id,
            token_scopes=("session",),
            aal_level=2,
            aal2_verified_at=datetime.now(UTC),
            mfa_pending=True,
        ),
        _make_principal(
            req_id,
            ws_id,
            aal_level=2,
            aal2_verified_at=datetime.now(UTC) - timedelta(seconds=AAL2_FRESHNESS_SECONDS + 5),
        ),
        PrincipalContext(
            principal_id=req_id,
            workspace_id=ws_id,
            token_scopes=("session",),
            aal_level=2,
            aal2_verified_at=datetime.now(UTC),
            aal2_expires_at=datetime.now(UTC) - timedelta(seconds=1),
        ),
        PrincipalContext(
            principal_id=req_id,
            workspace_id=ws_id,
            token_scopes=("session",),
            aal_level=2,
            aal2_verified_at=datetime.now(UTC),
            is_mcp_credential=True,
            credential_boundary=CredentialBoundary(surface="agent", has_aal2_provenance=False),
        ),
    ]
    for bad_caller in bad_callers:
        with pytest.raises(ProblemException) as exc_aal2:
            await executor.test_execute(db_session, bad_caller, proj, base_req)
        assert exc_aal2.value.status == 403
        assert exc_aal2.value.code == "AAL2_REQUIRED"

    # 2. Reject secret in script_source and output_format_metadata BEFORE execution
    fresh_caller = _make_principal(req_id, ws_id, aal_level=2)
    secret_src_req = CustomFieldTestExecuteRequest(
        issue_key=issue_key,
        tier="nsjail",
        output_format="text",
        output_format_metadata={},
        script_source=f"token = '{_TEST_AWS_SECRET}'",
    )
    with pytest.raises(ProblemException) as exc_sec_src:
        await executor.test_execute(db_session, fresh_caller, proj, secret_src_req)
    assert exc_sec_src.value.status == 422
    assert exc_sec_src.value.code == "SECRET_DETECTED_IN_PAYLOAD"
    assert captured_nsjail_inputs == []

    secret_meta_req = CustomFieldTestExecuteRequest(
        issue_key=issue_key,
        tier="nsjail",
        output_format="text",
        output_format_metadata={"hint": _TEST_AWS_SECRET},
        script_source="print('ok')",
    )
    with pytest.raises(ProblemException) as exc_sec_meta:
        await executor.test_execute(db_session, fresh_caller, proj, secret_meta_req)
    assert exc_sec_meta.value.status == 422
    assert exc_sec_meta.value.code == "SECRET_DETECTED_IN_PAYLOAD"
    assert captured_nsjail_inputs == []

    # 3. Clamp target_scope/credential_mode to PROJECT / INVOKING_USER in Wasm & nsjail JSON
    escalated_wasm_req = CustomFieldTestExecuteRequest(
        issue_key=issue_key,
        tier="wasm",
        output_format="text",
        output_format_metadata={},
        script_source="wasm:s10_clamp",
        wasm_module_sha256=wasm_sha.hex(),
        target_scope="SERVER",
        credential_mode="SERVER_ADMIN_SP",
    )
    res_wasm = await executor.test_execute(db_session, fresh_caller, proj, escalated_wasm_req)
    assert res_wasm["status"] == "SUCCESS"
    assert captured_wasm_inputs[0]["scope"] == "PROJECT"
    assert captured_wasm_inputs[0]["credential_mode"] == "INVOKING_USER"

    escalated_nsjail_req = CustomFieldTestExecuteRequest(
        issue_key=issue_key,
        tier="nsjail",
        output_format="text",
        output_format_metadata={},
        script_source="print('ok')",
        target_scope="WORKSPACE",
        credential_mode="PROJECT_ADMIN_SP",
    )
    res_nsjail = await executor.test_execute(db_session, fresh_caller, proj, escalated_nsjail_req)
    assert res_nsjail["status"] == "SUCCESS"
    assert captured_nsjail_inputs[0]["scope"] == "PROJECT"
    assert captured_nsjail_inputs[0]["credential_mode"] == "INVOKING_USER"


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_010_mode_parity_naive_aal2_admin_mcp_session_and_baseline(
    db_session: AsyncSession,
) -> None:
    """Parity: naive UTC AAL2, admin MCP boundary, session_touch_aal2, and baseline passthrough."""
    ctx = await _seed_savepoint_env(db_session, proj_ident="S10P")
    ws_id, proj = ctx["workspace_id"], ctx["project"]
    req_id, padm_id = ctx["requester_id"], ctx["proj_admin_id"]
    issue_key = ctx["issue_key"]

    baseline_def = CustomFieldDefinition(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj.id,
        slug="s10-baseline",
        name="S10 Baseline",
        tier="wasm",
        output_format="text",
        output_format_metadata={"format": "text"},
        script_source='scalar: "base"',
        script_version=1,
        target_scope="PROJECT",
        credential_mode="INVOKING_USER",
        egress_allowlist=[],
        manifest_sha256=b"\x01" * 32,
        is_enabled=True,
        created_by_id=req_id,
    )
    assert await assert_execution_authorized(db_session, baseline_def) is None

    await _bind_kanban_app_rls(db_session, principal_id=req_id, workspace_id=ws_id)
    created = await CustomFieldDefinitionService.create_definition(
        db_session,
        _make_principal(req_id, ws_id),
        "S10P",
        CustomFieldCreateRequest(
            slug="s10-parity-sp",
            name="S10 Parity SP",
            tier="wasm",
            output_format="text",
            script_source='scalar: "parity"',
            target_scope="PROJECT",
            credential_mode="PROJECT_ADMIN_SP",
        ),
    )
    assert created.manifest_sha256 is not None
    appr = await CustomFieldApprovalService.request_approval(
        db_session,
        _make_principal(req_id, ws_id),
        str(created.id),
        CustomFieldApprovalRequestCreate(
            manifest_sha256=created.manifest_sha256,
            justification="Naive UTC timestamp parity test",
        ),
    )

    naive_fresh = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=60)
    naive_stale = datetime.now(UTC).replace(tzinfo=None) - timedelta(
        seconds=AAL2_FRESHNESS_SECONDS + 10
    )

    await _bind_kanban_app_rls(db_session, principal_id=padm_id, workspace_id=ws_id)
    with pytest.raises(ProblemException) as exc_naive_stale:
        await CustomFieldApprovalService.approve(
            db_session,
            _make_principal(padm_id, ws_id, aal2_verified_at=naive_stale),
            appr.id,
            CustomFieldApprovalApproveRequest(
                manifest_sha256=created.manifest_sha256,
                sp_warning_acknowledged=True,
            ),
        )
    assert exc_naive_stale.value.code == "AAL2_REQUIRED"

    approved = await CustomFieldApprovalService.approve(
        db_session,
        _make_principal(padm_id, ws_id, aal2_verified_at=naive_fresh),
        appr.id,
        CustomFieldApprovalApproveRequest(
            manifest_sha256=created.manifest_sha256,
            sp_warning_acknowledged=True,
        ),
    )
    assert approved.status == "APPROVED"

    executor = CustomFieldExecutor(db_session)
    req_te = CustomFieldTestExecuteRequest(
        issue_key=issue_key,
        tier="wasm",
        output_format="text",
        output_format_metadata={},
        script_source='scalar: "parity-ok"',
    )

    res_naive = await executor.test_execute(
        db_session,
        _make_principal(req_id, ws_id, aal2_verified_at=naive_fresh),
        proj,
        req_te,
    )
    assert res_naive["status"] == "SUCCESS"

    admin_mcp_caller = PrincipalContext(
        principal_id=req_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=2,
        aal2_verified_at=datetime.now(UTC),
        is_mcp_credential=True,
        credential_boundary=CredentialBoundary(surface="admin", has_aal2_provenance=True),
    )
    res_mcp = await executor.test_execute(db_session, admin_mcp_caller, proj, req_te)
    assert res_mcp["status"] == "SUCCESS"

    # Real kb_auth.session_touch_aal2 test with active vs expired session row
    await db_session.execute(text("RESET ROLE"))
    active_sid, expired_sid = uuid.uuid4(), uuid.uuid4()
    now_ts = datetime.now(UTC)
    for sid, verified_delta in (
        (active_sid, timedelta(0)),
        (expired_sid, timedelta(hours=-2)),
    ):
        await db_session.execute(
            text(
                "INSERT INTO sessions ("
                "  id, token_sha256, principal_id, workspace_id, aal_level, mfa_pending, "
                "  idle_expires_at, absolute_expires_at, aal2_verified_at, aal2_last_active_at"
                ") VALUES ("
                "  :sid, :tok, :pid, :wid, 2, false, :abs_exp, :abs_exp, :v_at, :v_at"
                ")"
            ),
            {
                "sid": sid,
                "tok": hashlib.sha256(sid.bytes).digest(),
                "pid": req_id,
                "wid": ws_id,
                "abs_exp": now_ts + timedelta(hours=1),
                "v_at": now_ts + verified_delta,
            },
        )
    await _bind_kanban_app_rls(db_session, principal_id=req_id, workspace_id=ws_id)

    res_sess_ok = await executor.test_execute(
        db_session,
        _make_principal(req_id, ws_id, session_id=active_sid),
        proj,
        req_te,
    )
    assert res_sess_ok["status"] == "SUCCESS"

    with pytest.raises(ProblemException) as exc_sess_exp:
        await executor.test_execute(
            db_session,
            _make_principal(req_id, ws_id, session_id=expired_sid),
            proj,
            req_te,
        )
    assert exc_sess_exp.value.status == 403
    assert exc_sess_exp.value.code == "AAL2_REQUIRED"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits (SAVEPOINT + FORCE RLS)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_010_savepoint_force_rls_boundary_enforcement(
    db_session: AsyncSession,
) -> None:
    """Boundary: SAVEPOINT-isolated kanban_app with FORCE RLS across approvals & test_execute."""
    ctx = await _seed_savepoint_env(db_session, proj_ident="S10R")
    ws_id, proj = ctx["workspace_id"], ctx["project"]
    req_id, padm_id = ctx["requester_id"], ctx["proj_admin_id"]
    issue_key = ctx["issue_key"]

    await _bind_kanban_app_rls(db_session, principal_id=req_id, workspace_id=ws_id)
    created = await CustomFieldDefinitionService.create_definition(
        db_session,
        _make_principal(req_id, ws_id),
        "S10R",
        CustomFieldCreateRequest(
            slug="s10-rls-field",
            name="S10 RLS Field",
            tier="wasm",
            output_format="text",
            script_source='scalar: "rls-ok"',
            target_scope="PROJECT",
            credential_mode="PROJECT_ADMIN_SP",
        ),
    )
    assert created.manifest_sha256 is not None

    appr = await CustomFieldApprovalService.request_approval(
        db_session,
        _make_principal(req_id, ws_id),
        str(created.id),
        CustomFieldApprovalRequestCreate(
            manifest_sha256=created.manifest_sha256,
            justification="FORCE RLS boundary validation",
        ),
    )

    with pytest.raises(ProblemException) as exc_self:
        await CustomFieldApprovalService.approve(
            db_session,
            _make_principal(req_id, ws_id),
            appr.id,
            CustomFieldApprovalApproveRequest(
                manifest_sha256=created.manifest_sha256,
                sp_warning_acknowledged=True,
            ),
        )
    assert exc_self.value.code == "SELF_APPROVAL_FORBIDDEN"

    await _bind_kanban_app_rls(db_session, principal_id=padm_id, workspace_id=ws_id)
    approved = await CustomFieldApprovalService.approve(
        db_session,
        _make_principal(padm_id, ws_id),
        appr.id,
        CustomFieldApprovalApproveRequest(
            manifest_sha256=created.manifest_sha256,
            sp_warning_acknowledged=True,
        ),
    )
    assert approved.status == "APPROVED"

    def_row = await db_session.get(CustomFieldDefinition, created.id)
    assert def_row is not None
    assert await assert_execution_authorized(db_session, def_row) is not None

    def_row.target_scope = "SERVER"
    with pytest.raises(ApprovalRevokedError) as exc_revoked:
        await assert_execution_authorized(db_session, def_row)
    assert exc_revoked.value.code == "APPROVAL_REVOKED"

    executor = CustomFieldExecutor(db_session)
    req_te = CustomFieldTestExecuteRequest(
        issue_key=issue_key,
        tier="wasm",
        output_format="text",
        output_format_metadata={},
        script_source="formula: issue.key",
        target_scope="SERVER",
        credential_mode="SERVER_ADMIN_SP",
    )
    with pytest.raises(ProblemException) as exc_stale:
        await executor.test_execute(
            db_session,
            _make_principal(
                padm_id,
                ws_id,
                aal2_verified_at=datetime.now(UTC) - timedelta(seconds=AAL2_FRESHNESS_SECONDS + 1),
            ),
            proj,
            req_te,
        )
    assert exc_stale.value.code == "AAL2_REQUIRED"

    res_ok = await executor.test_execute(
        db_session,
        _make_principal(padm_id, ws_id),
        proj,
        req_te,
    )
    assert res_ok["status"] == "SUCCESS"
    assert res_ok["value"] == issue_key
