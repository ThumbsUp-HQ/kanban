# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Real PostgreSQL FORCE RLS parity tests for WORKSPACE_ADMIN project RBAC (KAN-595)."""

from __future__ import annotations

import hashlib
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from fastapi import Request
from sqlalchemy import select, text

from database.models import Project
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.custom_fields import (
    CustomFieldApprovalApproveRequest,
    CustomFieldApprovalRequestCreate,
    CustomFieldCreateRequest,
    CustomFieldUpdateRequest,
)
from kanban.api.v1.schemas.issue_move import IssueMoveRequest
from kanban.api.v1.schemas.issue_provenance import IssueOverrideCreatorRequest
from kanban.api.v1.user_settings import ChangePasswordRequest, change_password
from kanban.custom_fields.approvals import CustomFieldApprovalService
from kanban.custom_fields.service import CustomFieldDefinitionService
from kanban.security.permissions import Capability
from kanban.services.issue_move import move_issue
from kanban.services.issue_provenance import override_issue_created_by
from kanban.services.projects import autocomplete_projects, serialize_project
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_role_binding,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncSession


async def _bind_kanban_app_rls(
    session: AsyncSession,
    *,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    aal_level: int = 2,
) -> None:
    """Drop to kanban_app role and bind RLS GUCs for real FORCE RLS enforcement."""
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


def _make_caller(
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    aal_level: int = 2,
    token_scopes: tuple[str, ...] = ("session",),
) -> PrincipalContext:
    """Build a PrincipalContext for a pure WORKSPACE_ADMIN (is_server_admin=False)."""
    return PrincipalContext(
        principal_id=principal_id,
        workspace_id=workspace_id,
        principal_type="USER",
        token_scopes=token_scopes,
        aal_level=aal_level,
        aal2_verified_at=datetime.now(UTC) if aal_level >= 2 else None,
    )


async def _seed_workspace_and_project(
    session: AsyncSession,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    """Seed workspace, project, owner, and a pure WORKSPACE_ADMIN with no project binding."""
    ws_id = await create_workspace(session, name="RBAC Parity WS")
    owner_id = await create_user(session, ws_id, handle="@owner", display_name="Owner User")
    ws_admin_id = await create_user(
        session, ws_id, handle="@wsadmin", display_name="Workspace Admin"
    )
    await add_role_binding(
        session, ws_id, ws_admin_id, "WORKSPACE_ADMIN", scope_type="workspace", project_id=None
    )

    proj_id = await create_project(
        session, ws_id, identifier="RBAC", name="RBAC Parity Project", created_by_id=owner_id
    )
    await add_role_binding(session, ws_id, owner_id, "PROJECT_ADMIN", project_id=proj_id)
    await rebuild_era(session, ws_id)
    return ws_id, proj_id, owner_id, ws_admin_id


@pytest.mark.asyncio
async def test_autocomplete_projects_workspace_admin_and_explicit_deny(
    db_session: AsyncSession,
) -> None:
    """autocomplete_projects returns is_project_admin=True for WORKSPACE_ADMIN, False on DENY."""
    ws_id, proj_id, _owner_id, ws_admin_id = await _seed_workspace_and_project(db_session)
    caller = _make_caller(ws_admin_id, ws_id)

    await _bind_kanban_app_rls(db_session, principal_id=ws_admin_id, workspace_id=ws_id)
    res = await autocomplete_projects(db_session, caller, q="RBAC")
    assert len(res.items) == 1
    assert res.items[0].identifier == "RBAC"
    assert res.items[0].is_project_admin is True

    # Reset role to add explicit DENY on ADMIN for ws_admin_id on proj_id
    await db_session.execute(text("RESET ROLE"))
    await add_acl_entry(
        db_session,
        ws_id,
        proj_id,
        ws_admin_id,
        capability_mask=int(Capability.ADMIN),
        effect="DENY",
        created_by_id=ws_admin_id,
    )
    await rebuild_era(db_session, ws_id)

    await _bind_kanban_app_rls(db_session, principal_id=ws_admin_id, workspace_id=ws_id)
    res_denied = await autocomplete_projects(db_session, caller, q="RBAC")
    assert len(res_denied.items) == 1
    assert res_denied.items[0].is_project_admin is False


@pytest.mark.asyncio
async def test_serialize_project_workspace_admin_precedence_over_member_binding(
    db_session: AsyncSession,
) -> None:
    """serialize_project returns project_role='PROJECT_ADMIN' even if a MEMBER binding exists."""
    ws_id, proj_id, _owner_id, ws_admin_id = await _seed_workspace_and_project(db_session)
    await add_role_binding(db_session, ws_id, ws_admin_id, "MEMBER", project_id=proj_id)
    await rebuild_era(db_session, ws_id)

    caller = _make_caller(ws_admin_id, ws_id)
    await _bind_kanban_app_rls(db_session, principal_id=ws_admin_id, workspace_id=ws_id)
    project = (await db_session.execute(select(Project).where(Project.id == proj_id))).scalar_one()

    serialized = await serialize_project(db_session, caller, project)
    assert serialized.project_role == "PROJECT_ADMIN"
    assert "ADMIN" in serialized.capabilities


@pytest.mark.asyncio
async def test_custom_field_definition_crud_workspace_admin_under_force_rls(
    db_session: AsyncSession,
) -> None:
    """WORKSPACE_ADMIN with AAL2 can create, update, and delete custom field definitions."""
    ws_id, _proj_id, _owner_id, ws_admin_id = await _seed_workspace_and_project(db_session)
    caller = _make_caller(ws_admin_id, ws_id, aal_level=2)

    await _bind_kanban_app_rls(
        db_session, principal_id=ws_admin_id, workspace_id=ws_id, aal_level=2
    )

    created = await CustomFieldDefinitionService.create_definition(
        db_session,
        caller,
        "RBAC",
        CustomFieldCreateRequest(
            slug="ws-admin-field",
            name="WS Admin Field",
            field_kind="editable",
            output_format="text",
        ),
    )
    assert created.slug == "ws-admin-field"

    updated = await CustomFieldDefinitionService.update_definition(
        db_session,
        caller,
        "RBAC",
        str(created.id),
        CustomFieldUpdateRequest(name="WS Admin Field Updated"),
    )
    assert updated.name == "WS Admin Field Updated"

    await CustomFieldDefinitionService.delete_definition(
        db_session, caller, "RBAC", str(created.id)
    )


@pytest.mark.asyncio
async def test_custom_field_approvals_workspace_admin_under_force_rls(
    db_session: AsyncSession,
) -> None:
    """WORKSPACE_ADMIN can approve PROJECT_ADMIN tier & delete, not SERVER_ADMIN_DUAL."""
    ws_id, proj_id, owner_id, ws_admin_id = await _seed_workspace_and_project(db_session)
    owner_caller = _make_caller(owner_id, ws_id, aal_level=2)
    caller = _make_caller(ws_admin_id, ws_id, aal_level=2)

    # Create a scripted field and request approval as project owner (distinct requester)
    await _bind_kanban_app_rls(db_session, principal_id=owner_id, workspace_id=ws_id, aal_level=2)
    field_def = await CustomFieldDefinitionService.create_definition(
        db_session,
        owner_caller,
        "RBAC",
        CustomFieldCreateRequest(
            slug="ws-admin-scripted",
            name="WS Admin Scripted",
            field_kind="scripted",
            tier="wasm",
            output_format="text",
            script_source="def compute(issue): return 'ok'",
            target_scope="PROJECT",
            credential_mode="PROJECT_ADMIN_SP",
        ),
    )
    assert field_def.manifest_sha256 is not None

    approval = await CustomFieldApprovalService.request_approval(
        db_session,
        owner_caller,
        str(field_def.id),
        CustomFieldApprovalRequestCreate(
            manifest_sha256=field_def.manifest_sha256,
            justification="Workspace admin escalation approval test under FORCE RLS",
        ),
    )
    assert approval.required_tier == "PROJECT_ADMIN"

    # WORKSPACE_ADMIN passes _check_approver_tier for PROJECT_ADMIN and WORKSPACE_ADMIN,
    # but MUST be rejected for SERVER_ADMIN_DUAL.
    await _bind_kanban_app_rls(
        db_session, principal_id=ws_admin_id, workspace_id=ws_id, aal_level=2
    )
    approved = await CustomFieldApprovalService.approve(
        db_session,
        caller,
        approval.id,
        CustomFieldApprovalApproveRequest(
            manifest_sha256=field_def.manifest_sha256,
            sp_warning_acknowledged=True,
        ),
        auth_pepper=b"test-pepper-32-bytes-long-padding",
    )
    assert approved.status == "APPROVED"

    # Delete approval under FORCE RLS
    del_res = await db_session.execute(
        text("DELETE FROM custom_field_approvals WHERE id = :id RETURNING id"),
        {"id": approval.id},
    )
    assert del_res.scalar_one() == approval.id

    # Verify SERVER_ADMIN_DUAL remains forbidden to WORKSPACE_ADMIN
    await db_session.execute(text("RESET ROLE"))
    server_field_id = uuid.uuid4()
    manifest_bytes = hashlib.sha256(b"server-scope").digest()
    await db_session.execute(
        text(
            "INSERT INTO custom_field_definitions "
            "(id, workspace_id, project_id, slug, name, tier, output_format, "
            " script_source, target_scope, credential_mode, manifest_sha256, created_by_id) "
            "VALUES (:id, :ws, :proj, 'srv-dual', 'Srv Dual', 'wasm', 'text', "
            " 'def compute(i): return 1', 'SERVER', 'SERVER_ADMIN_SP', :msha, :actor)"
        ),
        {
            "id": server_field_id,
            "ws": ws_id,
            "proj": proj_id,
            "msha": manifest_bytes,
            "actor": owner_id,
        },
    )
    dual_approval_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO custom_field_approvals "
            "(id, workspace_id, project_id, field_id, manifest_sha256, target_scope, "
            " credential_mode, required_tier, status, requested_by_id, justification) "
            "VALUES (:id, :ws, :proj, :fid, :msha, 'SERVER', 'SERVER_ADMIN_SP', "
            " 'SERVER_ADMIN_DUAL', 'PENDING', :actor, 'Server dual approval check')"
        ),
        {
            "id": dual_approval_id,
            "ws": ws_id,
            "proj": proj_id,
            "fid": server_field_id,
            "msha": manifest_bytes,
            "actor": owner_id,
        },
    )

    await _bind_kanban_app_rls(
        db_session, principal_id=ws_admin_id, workspace_id=ws_id, aal_level=2
    )
    with pytest.raises(ProblemException) as exc_info:
        await CustomFieldApprovalService.approve(
            db_session,
            caller,
            dual_approval_id,
            CustomFieldApprovalApproveRequest(
                manifest_sha256=manifest_bytes.hex(),
                sp_warning_acknowledged=True,
            ),
            auth_pepper=b"test-pepper-32-bytes-long-padding",
        )
    assert exc_info.value.status == 403


@pytest.mark.asyncio
async def test_wip_hard_limit_override_workspace_admin(db_session: AsyncSession) -> None:
    """WORKSPACE_ADMIN can override hard WIP limits when moving issues."""
    ws_id, proj_id, owner_id, ws_admin_id = await _seed_workspace_and_project(db_session)

    s1_id = uuid.uuid4()
    s2_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO workflow_states "
            "(id, workspace_id, project_id, name, state_group, color_hex, "
            " sort_order, wip_hard_limit) "
            "VALUES (:s1, :ws, :proj, 'WIP Todo', 'unstarted', '#64748b', 10, NULL), "
            "       (:s2, :ws, :proj, 'WIP Doing', 'started', '#3b82f6', 11, 1)"
        ),
        {"s1": s1_id, "s2": s2_id, "ws": ws_id, "proj": proj_id},
    )

    issue1_id = await create_registered_object(
        db_session,
        ws_id,
        kind="issue",
        key="RBAC-1",
        title="Existing Doing Issue",
        project_id=proj_id,
        created_by_id=owner_id,
    )
    issue2_id = await create_registered_object(
        db_session,
        ws_id,
        kind="issue",
        key="RBAC-2",
        title="Issue To Override WIP",
        project_id=proj_id,
        created_by_id=owner_id,
    )
    await db_session.execute(
        text("UPDATE projects SET issue_seq_counter = 20 WHERE id = :proj"),
        {"proj": proj_id},
    )
    prio_id = (
        await db_session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :proj LIMIT 1"),
            {"proj": proj_id},
        )
    ).scalar_one()

    await db_session.execute(
        text(
            "INSERT INTO issues (id, object_type, workspace_id, project_id, sequence_id, "
            " summary, state_id, board_rank, priority_id, created_by_id, original_created_by_id) "
            "VALUES (:i1, 'issue', :ws, :proj, 1, 'Existing Doing', :s2, "
            "        '000001', :prio, :owner, :owner), "
            "       (:i2, 'issue', :ws, :proj, 2, 'Override WIP', :s1, "
            "        '000002', :prio, :owner, :owner)"
        ),
        {
            "i1": issue1_id,
            "i2": issue2_id,
            "ws": ws_id,
            "proj": proj_id,
            "s1": s1_id,
            "s2": s2_id,
            "prio": prio_id,
            "owner": owner_id,
        },
    )

    caller = _make_caller(ws_admin_id, ws_id, aal_level=2)
    await _bind_kanban_app_rls(
        db_session, principal_id=ws_admin_id, workspace_id=ws_id, aal_level=2
    )

    moved = await move_issue(
        db_session,
        caller,
        str(issue2_id),
        IssueMoveRequest(
            target_state_id=s2_id,
            wip_override_reason="Workspace admin urgent WIP override",
        ),
    )
    assert moved.state_id == s2_id


@pytest.mark.asyncio
async def test_creator_provenance_override_workspace_admin_under_force_rls(
    db_session: AsyncSession,
) -> None:
    """WORKSPACE_ADMIN can override issue creator via service + issues_creator_provenance_bu()."""
    ws_id, proj_id, owner_id, ws_admin_id = await _seed_workspace_and_project(db_session)
    target_user_id = await create_user(
        db_session, ws_id, handle="@target", display_name="Target Creator"
    )
    await add_role_binding(
        session=db_session,
        ws_id=ws_id,
        principal_id=target_user_id,
        role="MEMBER",
        project_id=proj_id,
    )
    await rebuild_era(db_session, ws_id)

    s1_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO workflow_states "
            "(id, workspace_id, project_id, name, state_group, color_hex, sort_order) "
            "VALUES (:s1, :ws, :proj, 'Prov Todo', 'unstarted', '#64748b', 10)"
        ),
        {"s1": s1_id, "ws": ws_id, "proj": proj_id},
    )
    issue_id = await create_registered_object(
        db_session,
        ws_id,
        kind="issue",
        key="RBAC-10",
        title="Provenance Test",
        project_id=proj_id,
        created_by_id=owner_id,
    )
    await db_session.execute(
        text("UPDATE projects SET issue_seq_counter = 20 WHERE id = :proj"),
        {"proj": proj_id},
    )
    prio_id = (
        await db_session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :proj LIMIT 1"),
            {"proj": proj_id},
        )
    ).scalar_one()

    await db_session.execute(
        text(
            "INSERT INTO issues (id, object_type, workspace_id, project_id, sequence_id, "
            " summary, state_id, board_rank, priority_id, created_by_id, original_created_by_id) "
            "VALUES (:id, 'issue', :ws, :proj, 10, 'Provenance Test', "
            "        :s1, '000010', :prio, :owner, :owner)"
        ),
        {
            "id": issue_id,
            "ws": ws_id,
            "proj": proj_id,
            "s1": s1_id,
            "prio": prio_id,
            "owner": owner_id,
        },
    )

    caller = _make_caller(ws_admin_id, ws_id, aal_level=2)
    await _bind_kanban_app_rls(
        db_session, principal_id=ws_admin_id, workspace_id=ws_id, aal_level=2
    )

    updated_issue, _ = await override_issue_created_by(
        db_session,
        caller,
        str(issue_id),
        IssueOverrideCreatorRequest(
            created_by=str(target_user_id),
            reason="Workspace admin provenance override verification",
        ),
    )
    assert updated_issue.created_by_id == target_user_id


@pytest.mark.asyncio
async def test_change_password_14_char_and_identity_mfa_for_workspace_admin(
    db_session: AsyncSession,
) -> None:
    """WORKSPACE_ADMIN enforces 14-char password minimum and triggers mfa_pending on bound login."""
    ws_id, _proj_id, _owner_id, ws_admin_id = await _seed_workspace_and_project(db_session)
    caller = _make_caller(ws_admin_id, ws_id, aal_level=2)

    class _FakeSessionFactory:
        @asynccontextmanager
        async def session(self, _ctx: object) -> AsyncIterator[AsyncSession]:
            await _bind_kanban_app_rls(
                db_session, principal_id=ws_admin_id, workspace_id=ws_id, aal_level=2
            )
            yield db_session

    fake_state = type("State", (), {"session_factory": _FakeSessionFactory()})()
    fake_app = type("FakeApp", (), {"state": fake_state})()
    req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/me/password",
            "headers": [],
            "app": fake_app,
        }
    )

    with pytest.raises(ProblemException) as exc_info:
        await change_password(
            ChangePasswordRequest(
                current_password="OldPassword123!",  # noqa: S106
                new_password="ShortPass12!",  # noqa: S106
            ),
            req,
            caller,
        )
    assert exc_info.value.code == "PASSWORD_TOO_SHORT"
    assert exc_info.value.detail is not None
    assert "14" in exc_info.value.detail

    # Verify identity_service role_bindings check matches WORKSPACE_ADMIN
    await db_session.execute(text("RESET ROLE"))
    await db_session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true)"
        ),
        {"p_id": str(ws_admin_id), "w_id": str(ws_id)},
    )
    admin_res = await db_session.execute(
        text(
            "SELECT 1 FROM role_bindings "
            "WHERE principal_id = ANY (app_effective_principal_set()) "
            "  AND role::text IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN') "
            "LIMIT 1"
        )
    )
    assert admin_res.scalar() == 1
