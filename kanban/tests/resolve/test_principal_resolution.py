# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and integration tests for 6-tier principal resolution and global-token assignees."""
# ruff: noqa: E501, PLR0915, ANN401, PT018

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select, text

from database.models.issues import Issue
from database.models.projects import Project
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.assignees import AssigneeCreate
from kanban.api.v1.schemas.issue_trees import IssueTreeNode
from kanban.issues import tree_service
from kanban.issues.tree_service import create_issue_tree
from kanban.resolve.service import ResolutionService
from kanban.services.assignees import (
    _add_free_text_assignee,
    _add_principal_assignee,
    add_assignee,
    get_issue_assignees,
    remove_assignee,
)
from kanban.services.principals import (
    format_principal_handle,
    resolve_single_workspace_principal,
    resolve_workspace_principal,
)
from kanban.tests.security.helpers import add_role_binding, rebuild_era

if TYPE_CHECKING:
    from kanban.tests.api.conftest import ApiEnv


def test_format_principal_handle_canonical_symmetry() -> None:
    """Ensure format_principal_handle emits single-@ handle and never @@handle, @email, or @<uuid>."""
    uid = uuid.uuid4()
    assert format_principal_handle(canonical_key="alice") == "@alice"
    assert format_principal_handle(canonical_key="@alice") == "@alice"
    assert format_principal_handle(canonical_key="@@alice") == "@alice"
    assert format_principal_handle(canonical_key=None, display_name="Alice Smith") == "@alicesmith"
    assert format_principal_handle(canonical_key=str(uid), display_name=None) == ""
    assert (
        format_principal_handle(canonical_key="alice@example.com", display_name="Alice") == "@alice"
    )
    assert (
        format_principal_handle(canonical_key="alice@example.com", display_name="alice@example.com")
        == "@alice"
    )
    assert format_principal_handle(canonical_key=None, display_name=None) == ""


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_resolve_workspace_principal_six_tiers_and_agent(
    api_env: ApiEnv,
    make_user: Any,
) -> None:
    """Verify 6-tier precedence, AGENT resolution via outerjoin(User), and 409 zero-PII."""
    alice = await make_user("alicec")
    ws_id = api_env.workspace_id
    db = api_env.seed

    # Set distinct display_name and email on alice via seed session
    await db.execute(
        text("UPDATE principals SET display_name = 'Alice Cooper' WHERE id = :id"),
        {"id": alice.id},
    )
    await db.execute(
        text("UPDATE users SET email = 'alice.cooper@acme.test' WHERE id = :id"),
        {"id": alice.id},
    )

    # Provision an AGENT principal with NO User row (tests LEFT OUTER JOIN User)
    agent_id = uuid.uuid4()
    await db.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, status, display_name) "
            "VALUES (:id, 'AGENT', :ws, 'ACTIVE', 'QA Bot')"
        ),
        {"id": agent_id, "ws": ws_id},
    )
    await db.execute(
        text(
            "INSERT INTO objects (id, object_type, workspace_id, canonical_key, display_title, created_by_id) "
            "VALUES (:id, 'user', :ws, '@qa-bot', 'QA Bot', :creator)"
        ),
        {"id": agent_id, "ws": ws_id, "creator": alice.id},
    )
    await db.flush()

    # Tier 1: me / @me
    res_me = await resolve_workspace_principal(db, ws_id, "@me", caller_principal_id=alice.id)
    assert len(res_me) == 1
    assert res_me[0].id == alice.id
    assert res_me[0].handle == "@alicec"

    assert await resolve_workspace_principal(db, ws_id, "me", caller_principal_id=None) == []

    # Tier 2: UUID (USER and AGENT)
    res_uuid = await resolve_workspace_principal(db, ws_id, str(alice.id))
    assert len(res_uuid) == 1 and res_uuid[0].id == alice.id

    res_agent_uuid = await resolve_workspace_principal(db, ws_id, f"@{agent_id}")
    assert len(res_agent_uuid) == 1 and res_agent_uuid[0].id == agent_id
    assert res_agent_uuid[0].principal_type == "AGENT"
    assert res_agent_uuid[0].handle == "@qa-bot"

    # Tier 3: @handle / handle / agent-slug via ObjectRecord.canonical_key
    res_agent_slug = await resolve_workspace_principal(db, ws_id, "qa-bot")
    assert len(res_agent_slug) == 1 and res_agent_slug[0].id == agent_id

    res_handle = await resolve_workspace_principal(db, ws_id, "@ALICEC")
    assert len(res_handle) == 1 and res_handle[0].id == alice.id

    # Tier 4: @user@domain.tld and user@domain.tld
    res_at_email = await resolve_workspace_principal(db, ws_id, "@alice.cooper@acme.test")
    assert len(res_at_email) == 1 and res_at_email[0].id == alice.id
    res_email = await resolve_workspace_principal(db, ws_id, "ALICE.COOPER@ACME.TEST")
    assert len(res_email) == 1 and res_email[0].id == alice.id

    # Tier 5: display_name exact and space-collapsed
    res_disp = await resolve_workspace_principal(db, ws_id, "Alice Cooper")
    assert len(res_disp) == 1 and res_disp[0].id == alice.id
    res_compact = await resolve_workspace_principal(db, ws_id, "alicecooper")
    assert len(res_compact) == 1 and res_compact[0].id == alice.id

    # Tier 6: unambiguous email local-part prefix
    res_prefix = await resolve_workspace_principal(db, ws_id, "alice.cooper")
    assert len(res_prefix) == 1 and res_prefix[0].id == alice.id

    # Tier 6: prefer non-synthetic USER over duplicate synthetic record
    synth_id = uuid.uuid4()
    await db.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, status, display_name) "
            "VALUES (:id, 'USER', :ws, 'ACTIVE', 'Alice Synthetic')"
        ),
        {"id": synth_id, "ws": ws_id},
    )
    await db.execute(
        text(
            "INSERT INTO objects (id, object_type, workspace_id, canonical_key, display_title, created_by_id) "
            "VALUES (:id, 'user', :ws, '@alice-synth', 'Alice Synthetic', :creator)"
        ),
        {"id": synth_id, "ws": ws_id, "creator": alice.id},
    )
    await db.execute(
        text(
            "INSERT INTO users (id, workspace_id, email) "
            "VALUES (:id, :ws, 'alice.cooper@synthetic.local')"
        ),
        {"id": synth_id, "ws": ws_id},
    )
    await db.flush()

    res_non_synth = await resolve_workspace_principal(db, ws_id, "alice.cooper")
    assert len(res_non_synth) == 1 and res_non_synth[0].id == alice.id

    # Tier 6: two distinct active non-synthetic users sharing email prefix -> 409 zero-PII
    bob1 = await make_user("bob-one")
    bob2 = await make_user("bob-two")
    await db.execute(
        text("UPDATE users SET email = 'sharedname@acme.test' WHERE id = :id"),
        {"id": bob1.id},
    )
    await db.execute(
        text("UPDATE users SET email = 'sharedname@beta.test' WHERE id = :id"),
        {"id": bob2.id},
    )
    await db.flush()

    with pytest.raises(ProblemException) as exc_409:
        await resolve_single_workspace_principal(db, ws_id, "sharedname")
    assert exc_409.value.status == 409
    assert exc_409.value.code == "AMBIGUOUS_IDENTIFIER"
    candidate_keys = {c["key"] for c in (exc_409.value.candidates or [])}
    assert candidate_keys == {"@bob-one", "@bob-two"}
    assert "acme.test" not in str(exc_409.value.candidates)
    assert "beta.test" not in str(exc_409.value.candidates)

    # ResolutionService delegates kind="user" to resolve_workspace_principal
    svc = ResolutionService()
    resolved_svc = await svc.resolve(
        db,
        kind="user",
        ref="@qa-bot",
        caller_workspace_id=ws_id,
    )
    assert resolved_svc.id == agent_id
    assert resolved_svc.key == "@qa-bot"
    assert resolved_svc.canonical_key == "@qa-bot"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_global_token_assignees_and_tree_service_workspace_scoping(
    api_env: ApiEnv,
    make_user: Any,
    make_project: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify global token (caller.workspace_id=None) works in assignees.py and tree_service.py."""
    admin = await make_user("adminglobal")
    outsider = await make_user("outsider")
    await api_env.seed.execute(
        text("UPDATE users SET email = 'admin.global@acme.test' WHERE id = :id"),
        {"id": admin.id},
    )
    proj_id = await make_project("GLB", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    db = api_env.seed
    await db.execute(
        text(
            "SELECT set_config('app.principal_id', :pid, true), "
            "set_config('app.workspace_id', :ws, true), "
            "set_config('app.current_principal_id', :pid, true), "
            "set_config('app.current_workspace_id', :ws, true)"
        ),
        {"pid": str(admin.id), "ws": str(api_env.workspace_id)},
    )
    proj_obj = (await db.execute(select(Project).where(Project.id == proj_id))).scalar_one()

    # Global token caller has workspace_id=None!
    global_caller = PrincipalContext(
        principal_id=admin.id,
        workspace_id=None,  # type: ignore[arg-type]
        principal_type="USER",
        aal_level=2,
    )

    # Allow get_project_or_404 and capability checks to pass for global_caller (workspace_id=None)
    # so create_issue_tree and assignees.py execute end-to-end with caller.workspace_id=None.
    async def _fake_get_proj(_session: Any, _caller: Any, _ref: str) -> Project:
        return proj_obj

    monkeypatch.setattr(tree_service, "get_project_or_404", _fake_get_proj)
    monkeypatch.setattr(tree_service, "require_capability", lambda *_a, **_kw: _async_val(None))
    monkeypatch.setattr(tree_service, "require_permissions", lambda *_a, **_kw: _async_val(None))
    monkeypatch.setattr(
        "kanban.services.assignees.require_capability", lambda *_a, **_kw: _async_val(None)
    )
    monkeypatch.setattr(
        "kanban.services.assignees.require_permissions", lambda *_a, **_kw: _async_val(None)
    )

    # 1. tree_service.create_issue_tree with @user@domain.tld + free-text assignee + global_caller
    tree_res = await create_issue_tree(
        db,
        global_caller,
        "GLB",
        IssueTreeNode(
            summary="Global token tree root",
            assignees=["@admin.global@acme.test", "External Vendor"],
        ),
    )
    root_id = tree_res.root.id
    issue_obj = (await db.execute(select(Issue).where(Issue.id == root_id))).scalar_one()

    assignees_list = await get_issue_assignees(db, root_id)
    assert len(assignees_list) == 2
    assert assignees_list[0].kind == "principal"
    assert assignees_list[0].principal.handle == "@adminglobal"
    assert assignees_list[1].kind == "free_text"

    # 2. assignees.py internal helpers with global_caller (workspace_id=None)
    monkeypatch.setattr(
        "kanban.services.assignees.resolve_issue_ref", lambda *_a, **_kw: _async_val(issue_obj)
    )
    await remove_assignee(db, global_caller, str(root_id), assignees_list[0].id)

    added = await _add_principal_assignee(db, global_caller, issue_obj, "@me")
    assert added.kind == "principal"
    assert added.principal.handle == "@adminglobal"

    added_ft = await _add_free_text_assignee(db, global_caller, issue_obj, "Second Vendor")
    assert added_ft.kind == "free_text"

    # Ineligible principal (no project VIEW) -> uniform 422 ASSIGNEE_NOT_ELIGIBLE
    with pytest.raises(ProblemException) as exc_inelig:
        await add_assignee(
            db,
            global_caller,
            str(root_id),
            AssigneeCreate(principal=f"@{outsider.handle.lstrip('@')}"),
        )
    assert exc_inelig.value.status == 422
    assert exc_inelig.value.code == "ASSIGNEE_NOT_ELIGIBLE"

    # Nonexistent @handle in tree_service -> uniform 422 ASSIGNEE_NOT_ELIGIBLE
    with pytest.raises(ProblemException) as exc_missing:
        await create_issue_tree(
            db,
            global_caller,
            "GLB",
            IssueTreeNode(
                summary="Missing assignee tree",
                assignees=["@nobody-here"],
            ),
        )
    assert exc_missing.value.status == 422
    assert exc_missing.value.code == "ASSIGNEE_NOT_ELIGIBLE"

    # Tier 6 project VIEW eligibility filtering: 2 users share prefix, only 1 has project VIEW -> selects that 1!
    elig_user = await make_user("elig-shared")
    inelig_user = await make_user("inelig-shared")
    await db.execute(
        text("UPDATE users SET email = 'dupproj@acme.test' WHERE id = :id"),
        {"id": elig_user.id},
    )
    await db.execute(
        text("UPDATE users SET email = 'dupproj@beta.test' WHERE id = :id"),
        {"id": inelig_user.id},
    )
    await add_role_binding(
        db,
        api_env.workspace_id,
        elig_user.id,
        role="MEMBER",
        scope_type="project",
        project_id=proj_id,
    )
    await rebuild_era(db, api_env.workspace_id)
    await db.flush()

    resolved_elig = await resolve_single_workspace_principal(
        db, api_env.workspace_id, "dupproj", project_id=proj_id
    )
    assert resolved_elig is not None
    assert resolved_elig.id == elig_user.id

    # 0 eligible on project -> None (422 ASSIGNEE_NOT_ELIGIBLE in assignees.py)
    await db.execute(
        text("UPDATE users SET email = 'noelig@acme.test' WHERE id = :id"),
        {"id": outsider.id},
    )
    await db.flush()
    assert (
        await resolve_single_workspace_principal(
            db, api_env.workspace_id, "noelig", project_id=proj_id
        )
        is None
    )


async def _async_val(val: Any) -> Any:
    return val
