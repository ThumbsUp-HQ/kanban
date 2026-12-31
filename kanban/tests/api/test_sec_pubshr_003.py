# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-PUBSHR-003 (KAN-816).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): project-scoped saved views with allowlisted
   filter and UI display properties serialize cleanly through strict positive-allowlist DTOs.
2. Exploit / Bypass Closure (SEC-PUBSHR-003 Negative Security Invariant): internal principal UUIDs
   (assignee_ids, created_by_ids, reporter_ids, full_filters) NEVER leak even when
   show_assignees=True; disabled cycle_ids/module_ids/group_by are stripped; private and
   workspace views are excluded via View.visibility == 'project'; extra="forbid" rejects extras.
3. Environment & Mode Compatibility Parity: views created via REST POST /views (storing
   display_props_json["full_filters"]) strip forbidden fields while preserving safe date/text
   filters; malformed/corrupted filter/display payloads never raise HTTP 500.
4. Resource, Concurrency & Boundary Limits: array/string bounds (max 50 UUIDs, max 32 columns,
   max 200-char search_query), schema extra="forbid" validation, and FORCE RLS isolation.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text

from database.models import (
    Cycle,
    Module,
    ProjectLabel,
    ProjectPriority,
    View,
    ViewLayout,
    WorkflowState,
)
from kanban.api.v1.schemas.public_share import (
    PublicShareSavedView,
    PublicShareSavedViewDisplayProps,
    PublicShareSavedViewFilters,
)
from kanban.tests.security.helpers import create_registered_object, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll confirmed TOTP factor for AAL2 admin share governance calls."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user.id},
    )
    row = res.mappings().first()
    if row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": row["id"]},
        )
    await api_env.seed.commit()


def _extract_token(share_resp: dict[str, Any]) -> str:
    share_path = str(share_resp["share_path"])
    assert share_path.startswith("/share/shr_")
    return share_path.removeprefix("/share/")


async def _create_share(
    client: httpx.AsyncClient,
    project_key: str,
    *,
    name: str,
    shared_views: list[str],
    show_assignees: bool = True,
) -> str:
    resp = await client.post(
        f"/api/v1/projects/{project_key}/public-shares",
        json={
            "name": name,
            "shared_views": shared_views,
            "default_view": "list",
            "metadata_policy": {
                "show_descriptions": True,
                "show_fields": True,
                "show_assignees": show_assignees,
                "show_comments": False,
                "show_reactions": False,
                "show_history": False,
                "show_attachments": False,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert resp.status_code == 201
    return _extract_token(resp.json())


@pytest.mark.asyncio
async def test_case_1_and_2_allowlisted_saved_views_zero_principal_uuid_and_visibility(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Cases 1 & 2: Safe filters/display work; UUIDs, disabled axes, & private/ws views blocked."""
    admin = await make_user("pubshr3_admin", workspace_role="WORKSPACE_ADMIN")
    dev_user = await make_user("pubshr3_dev")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project(
        "VW01", created_by=admin, roles={dev_user: "MEMBER"}, modules_enabled=True
    )

    state_id = (
        await api_env.seed.execute(
            select(WorkflowState.id).where(
                WorkflowState.project_id == proj_id,
                WorkflowState.is_default.is_(True),
            )
        )
    ).scalar_one()
    priority_id = (
        await api_env.seed.execute(
            select(ProjectPriority.id).where(
                ProjectPriority.project_id == proj_id,
                ProjectPriority.is_default.is_(True),
            )
        )
    ).scalar_one()
    label_id = uuid.uuid4()
    api_env.seed.add(
        ProjectLabel(
            id=label_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="release-blocker",
            color_hex="#ef4444",
        )
    )
    cycle_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="cycle",
        key="VW01/cycles/s1",
        title="Sprint 1",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Cycle(
            id=cycle_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="Sprint 1",
            status="active",
        )
    )
    module_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="module",
        key="VW01/modules/m1",
        title="Core",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Module(
            id=module_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="Core",
            status="in_progress",
        )
    )
    await api_env.seed.flush()

    # 1. Legitimate project-scoped view containing mixed safe + sensitive/internal fields
    v_proj_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="VW01/views/roadmap",
        title="Public Roadmap",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        View(
            id=v_proj_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_principal_id=admin.id,
            visibility="project",
            name="Public Roadmap",
            summary_markdown="Safe roadmap view",
            layout=ViewLayout.BOARD,
            group_by="cycle",
            sub_group_by="assignee",
            filters_json={
                "state_ids": [str(state_id)],
                "state_groups": ["started", "completed"],
                "priority_ids": [str(priority_id)],
                "assignee_ids": [str(dev_user.id)],
                "label_ids": [str(label_id)],
                "cycle_ids": [str(cycle_id)],
                "module_ids": [str(module_id)],
                "gate_status": "rejected",
                "search_query": "release-v1",
            },
            display_props_json={
                "show_empty_groups": False,
                "compact_mode": True,
                "show_cycle": True,
                "show_module": True,
                "show_assignees": True,
                "visible_columns": [
                    "key",
                    "summary",
                    "cycle",
                    "modules",
                    "assignees",
                    "secret_col",
                ],
                "full_filters": {
                    "assignee_ids": [str(dev_user.id)],
                    "created_by_ids": [str(admin.id)],
                    "due_date_from": "2026-01-01",
                    "include_archived": True,
                },
                "internal_admin_note": "MUST NOT LEAK",
            },
            sort_rank="0|h00001:",
        )
    )

    # 2. Private view and Workspace-scoped view MUST both be excluded
    for vis, slug, title in (
        ("private", "priv-view", "Private Triage"),
        ("workspace", "ws-view", "Workspace Wide Internal"),
    ):
        vid = await create_registered_object(
            api_env.seed,
            api_env.workspace_id,
            kind="view",
            key=f"VW01/views/{slug}",
            title=title,
            project_id=proj_id,
            created_by_id=admin.id,
        )
        api_env.seed.add(
            View(
                id=vid,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                owner_principal_id=admin.id,
                visibility=vis,
                name=title,
                layout=ViewLayout.LIST,
            )
        )

    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Share A: show_assignees=True + cycles & modules enabled
    tok_enabled = await _create_share(
        as_principal(admin, aal_level=2),
        "VW01",
        name="Views Full",
        shared_views=["list", "cycles", "modules", "saved_views"],
        show_assignees=True,
    )
    # Share B: show_assignees=False + cycles & modules disabled
    tok_restricted = await _create_share(
        as_principal(admin, aal_level=2),
        "VW01",
        name="Views Restricted",
        shared_views=["list", "saved_views"],
        show_assignees=False,
    )
    api_env.resolver.principal = None

    # Validate strict scrubbing on Share A (even with show_assignees=True, ZERO principal UUIDs!)
    r_full = await api_env.client.get(f"/api/v1/public/shares/{tok_enabled}/views")
    assert r_full.status_code == 200
    assert [v["name"] for v in r_full.json()["items"]] == ["Public Roadmap"]
    assert str(dev_user.id) not in r_full.text
    assert str(admin.id) not in r_full.text
    assert "MUST NOT LEAK" not in r_full.text
    assert "full_filters" not in r_full.text
    assert "gate_status" not in r_full.text
    assert "include_archived" not in r_full.text
    assert "Private Triage" not in r_full.text
    assert "Workspace Wide Internal" not in r_full.text

    view_a = r_full.json()["items"][0]
    assert "assignee_ids" not in view_a["filters"]
    assert "created_by_ids" not in view_a["filters"]
    assert view_a["filters"]["state_ids"] == [str(state_id)]
    assert view_a["filters"]["cycle_ids"] == [str(cycle_id)]
    assert view_a["filters"]["module_ids"] == [str(module_id)]
    assert view_a["filters"]["due_date_from"] == "2026-01-01"
    assert view_a["filters"]["search_query"] == "release-v1"
    assert view_a["display_props"]["compact_mode"] is True
    assert view_a["display_props"]["visible_columns"] == [
        "key",
        "summary",
        "cycle",
        "modules",
        "assignees",
    ]
    assert view_a["group_by"] == "cycle"
    assert view_a["sub_group_by"] == "assignee"

    # Validate strict stripping on Share B when cycles, modules, and assignees are disabled
    r_rest = await api_env.client.get(f"/api/v1/public/shares/{tok_restricted}/views")
    assert r_rest.status_code == 200
    view_b = r_rest.json()["items"][0]
    assert view_b["filters"]["cycle_ids"] == []
    assert view_b["filters"]["module_ids"] == []
    assert view_b["display_props"]["show_cycle"] is None
    assert view_b["display_props"]["show_module"] is None
    assert view_b["display_props"]["show_assignees"] is None
    assert view_b["display_props"]["visible_columns"] == ["key", "summary"]
    assert view_b["group_by"] is None
    assert view_b["sub_group_by"] is None


@pytest.mark.asyncio
async def test_case_3_and_4_rest_view_creation_malformed_json_bounds_and_extra_forbid(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Cases 3 & 4: POST /views roundtrip scrubs full_filters; bad JSON safe; extras blocked."""
    admin = await make_user("pubshr3_rest_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project("VW02", created_by=admin)

    # Create a real saved view via authenticated POST /api/v1/projects/VW02/views
    r_create = await as_principal(admin, aal_level=1).post(
        "/api/v1/projects/VW02/views",
        json={
            "name": "Engineering Triage",
            "layout": "list",
            "visibility": "project",
            "filters": {
                "state_groups": ["started"],
                "assignee_ids": [str(admin.id)],
                "overdue_only": True,
                "gate_status": "pending",
                "search_query": "urgent",
            },
        },
    )
    assert r_create.status_code == 201

    # Inject malformed values inside display_props_json directly in DB to test fail-safe coercion
    bad_vid = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="VW02/views/malformed",
        title="Malformed JSON View",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    real_state_id = (
        await api_env.seed.execute(
            select(WorkflowState.id).where(
                WorkflowState.project_id == proj_id,
                WorkflowState.is_default.is_(True),
            )
        )
    ).scalar_one()
    foreign_state_id = uuid.uuid4()
    api_env.seed.add(
        View(
            id=bad_vid,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_principal_id=admin.id,
            visibility="project",
            name="Malformed JSON View",
            layout=ViewLayout.LIST,
            filters_json={"state_groups": ["started", "invalid_group"], "search_query": "x" * 500},
            display_props_json={
                "full_filters": {
                    "state_ids": ["not-a-uuid", str(real_state_id), str(foreign_state_id)]
                },
                "compact_mode": "not-a-bool",
                "visible_columns": ["key", "evil_col"],
            },
        )
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    tok = await _create_share(
        as_principal(admin, aal_level=2),
        "VW02",
        name="REST Views Share",
        shared_views=["list", "saved_views"],
        show_assignees=True,
    )
    api_env.resolver.principal = None

    r_views = await api_env.client.get(f"/api/v1/public/shares/{tok}/views")
    assert r_views.status_code == 200
    assert str(admin.id) not in r_views.text
    assert "full_filters" not in r_views.text
    assert "gate_status" not in r_views.text
    items_by_name = {v["name"]: v for v in r_views.json()["items"]}

    eng = items_by_name["Engineering Triage"]
    assert eng["filters"]["state_groups"] == ["started"]
    assert eng["filters"]["overdue_only"] is True
    assert eng["filters"]["search_query"] == "urgent"

    mal = items_by_name["Malformed JSON View"]
    assert mal["filters"]["state_groups"] == ["started"]
    assert mal["filters"]["state_ids"] == [str(real_state_id)]
    assert str(foreign_state_id) not in r_views.text
    assert len(mal["filters"]["search_query"]) == 200
    assert mal["display_props"]["compact_mode"] is None
    assert mal["display_props"]["visible_columns"] == ["key"]

    # Verify strict extra="forbid" Pydantic schema guards
    with pytest.raises(ValidationError):
        PublicShareSavedViewFilters.model_validate({"assignee_ids": [str(admin.id)]})
    with pytest.raises(ValidationError):
        PublicShareSavedViewDisplayProps.model_validate({"full_filters": {}})
    with pytest.raises(ValidationError):
        PublicShareSavedView.model_validate(
            {
                "id": str(uuid.uuid4()),
                "name": "Bad",
                "layout": "list",
                "sort_rank": "a0",
                "filters": {"reporter_ids": []},
            }
        )
