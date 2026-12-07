# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Comprehensive API, RLS, EntityResolver, and MCP tests for KAN-602 Feature Toggles."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from database.models.projects import Project
from database.models.prose import Sticky
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.features import (
    ALL_TOGGLEABLE_FEATURE_KEYS,
    PROJECT_SCOPED_FEATURE_KEYS,
    ProjectEffectiveFeatures,
    ProjectFeatureOverridesPatch,
    WorkspaceFeatures,
    WorkspaceFeaturesPatch,
)
from kanban.services.features import (
    apply_project_overrides_patch,
    apply_workspace_features_patch,
    compute_effective_project_features,
    normalize_project_overrides,
    parse_workspace_features,
    require_project_feature,
    require_workspace_feature,
    workspace_features_to_json,
)
from kanban.services.stickies import ensure_sticky_feature_enabled

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def test_feature_schemas_and_pure_inheritance_helpers() -> None:
    """Validate core 'issues: true' invariant, extra=forbid, and tri-state inheritance."""
    ws_default = WorkspaceFeatures()
    assert ws_default.issues is True
    for key in ALL_TOGGLEABLE_FEATURE_KEYS:
        assert getattr(ws_default, key) is True

    # Core invariant: issues=False MUST raise ValidationError (422 at API boundary)
    with pytest.raises(ValidationError, match="Core feature 'issues' is always enabled"):
        WorkspaceFeaturesPatch(issues=False)

    with pytest.raises(ValidationError, match="Core feature 'issues' is always enabled"):
        ProjectFeatureOverridesPatch(issues=False)

    # Explicit issues=True is accepted as a harmless no-op
    ws_patch = WorkspaceFeaturesPatch(issues=True, drafts=False, board=False)
    merged_ws = apply_workspace_features_patch({"cycles": False}, ws_patch)
    assert merged_ws["drafts"] is False
    assert merged_ws["board"] is False
    assert merged_ws["cycles"] is False
    assert merged_ws["table"] is True

    # Unknown keys rejected
    with pytest.raises(ValidationError):
        WorkspaceFeaturesPatch.model_validate({"unknown_flag": True})

    # Normalization ignores non-dict / non-boolean noise safely
    parsed = parse_workspace_features({"drafts": False, "board": "not-a-bool", "extra": 1})
    assert parsed.drafts is False
    assert parsed.board is True
    assert workspace_features_to_json(parsed)["drafts"] is False
    assert parse_workspace_features(None).issues is True
    assert normalize_project_overrides(None) == {}
    assert normalize_project_overrides({"board": False, "bad": "str", "drafts": False}) == {
        "board": False
    }

    # Tri-state project override patching: True | False | None (reset to inherit)
    p_patch_set = ProjectFeatureOverridesPatch(board=True, cycles=False)
    ov_step1 = apply_project_overrides_patch({"modules": False}, p_patch_set)
    assert ov_step1 == {"modules": False, "board": True, "cycles": False}

    p_patch_reset = ProjectFeatureOverridesPatch(board=None, modules=None)
    ov_step2 = apply_project_overrides_patch(ov_step1, p_patch_reset)
    assert ov_step2 == {"cycles": False}

    # Effective feature computation: override[k] if k in overrides else workspace[k]
    eff = compute_effective_project_features(
        {"board": False, "cycles": True, "modules": True},
        {"board": True, "cycles": False},
        legacy_modules_enabled=False,
    )
    assert isinstance(eff, ProjectEffectiveFeatures)
    assert eff.issues is True
    assert eff.board is True  # override wins over workspace False
    assert eff.cycles is False  # override wins over workspace True
    assert eff.modules is False  # legacy_modules_enabled honored when no override


async def test_workspace_settings_features_endpoints_and_rbac(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify GET /workspaces, GET/PATCH /workspaces/{slug}/settings, RBAC, and 422 issues=False."""
    admin = await make_user("wsadmin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("wsmember", workspace_role="WORKSPACE_MEMBER")

    # Seed active TOTP factor for admin AAL2 policy if /api/v1/admin/* is called
    await api_env.seed.execute(
        text(
            "INSERT INTO totp_factors "
            "(id, principal_id, encrypted_secret_blob, wrapped_dek, status) "
            "VALUES (:id, :p_id, :sec, :dek, 'ACTIVE')"
        ),
        {"id": uuid.uuid4(), "p_id": admin.id, "sec": b"\x01" * 32, "dek": b"\x02" * 32},
    )
    ws_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :id"),
            {"id": api_env.workspace_id},
        )
    ).scalar_one()
    await api_env.seed.commit()

    # 1. Non-admin member can read GET /api/v1/workspaces (with features)
    #    but receives 403 on GET/PATCH /api/v1/workspaces/{slug}/settings
    member_client = as_principal(member)
    ws_list_resp = await member_client.get("/api/v1/workspaces")
    assert ws_list_resp.status_code == 200
    ws_items = ws_list_resp.json()
    assert len(ws_items) == 1
    assert ws_items[0]["features"]["issues"] is True
    assert ws_items[0]["features"]["drafts"] is True

    forbidden_get = await member_client.get(f"/api/v1/workspaces/{ws_slug}/settings")
    assert forbidden_get.status_code == 403
    assert forbidden_get.json()["code"] == "INSUFFICIENT_CAPABILITY"

    forbidden_patch = await member_client.patch(
        f"/api/v1/workspaces/{ws_slug}/settings",
        json={"features": {"drafts": False}},
    )
    assert forbidden_patch.status_code == 403

    # 2. Workspace Admin can GET/PATCH /{slug}/settings and /current/settings
    admin_client = as_principal(admin, aal_level=2)
    not_found_ws = await admin_client.get("/api/v1/workspaces/nonexistent-ws-slug/settings")
    assert not_found_ws.status_code == 404
    assert not_found_ws.json()["code"] == "WORKSPACE_NOT_FOUND"

    not_found_patch = await admin_client.patch(
        "/api/v1/workspaces/nonexistent-ws-slug/settings",
        json={"features": {"drafts": False}},
    )
    assert not_found_patch.status_code == 404

    # 422 when attempting to disable core 'issues'
    bad_issues = await admin_client.patch(
        f"/api/v1/workspaces/{ws_slug}/settings",
        json={"features": {"issues": False}},
    )
    assert bad_issues.status_code == 422

    # Valid PATCH disabling drafts, workspace_wiki, and board
    patch_resp = await admin_client.patch(
        f"/api/v1/workspaces/{ws_slug}/settings",
        json={"features": {"drafts": False, "workspace_wiki": False, "board": False}},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    patched_features = patch_resp.json()["features"]
    assert patched_features["issues"] is True
    assert patched_features["drafts"] is False
    assert patched_features["workspace_wiki"] is False
    assert patched_features["board"] is False
    assert patched_features["table"] is True

    # Verify /current/settings and /admin/workspace-settings reflect identical state
    cur_resp = await admin_client.get("/api/v1/workspaces/current/settings")
    assert cur_resp.status_code == 200
    assert cur_resp.json()["features"] == patched_features

    admin_ws_patch = await admin_client.patch(
        "/api/v1/admin/workspace-settings",
        json={"features": {"calendar": False}},
    )
    assert admin_ws_patch.status_code == 200
    assert admin_ws_patch.json()["features"]["calendar"] is False
    assert admin_ws_patch.json()["features"]["drafts"] is False

    # Verify GET /api/v1/workspaces reflects updated features immediately
    ws_list_after = (await member_client.get("/api/v1/workspaces")).json()
    assert ws_list_after[0]["features"]["drafts"] is False
    assert ws_list_after[0]["features"]["calendar"] is False


async def test_project_inheritance_autocomplete_and_non_destructive_guards(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify inheritance, autocomplete flags, 404 FEATURE_DISABLED guards, and data retention."""
    admin = await make_user("padmin", workspace_role="WORKSPACE_ADMIN")
    await api_env.seed.execute(
        text(
            "INSERT INTO totp_factors "
            "(id, principal_id, encrypted_secret_blob, wrapped_dek, status) "
            "VALUES (:id, :p_id, :sec, :dek, 'ACTIVE')"
        ),
        {"id": uuid.uuid4(), "p_id": admin.id, "sec": b"\x01" * 32, "dek": b"\x02" * 32},
    )
    client = as_principal(admin, aal_level=2)

    ws_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :id"),
            {"id": api_env.workspace_id},
        )
    ).scalar_one()
    await api_env.seed.commit()

    # 1. Create project with modules enabled
    create_resp = await client.post(
        "/api/v1/projects",
        json={
            "identifier": "KAN",
            "name": "Feature Toggles Project",
            "feature_overrides": {"modules": True},
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    proj = create_resp.json()
    assert proj["feature_overrides"] == {"modules": True}
    assert proj["effective_features"]["modules"] is True
    assert proj["effective_features"]["issues"] is True
    for k in PROJECT_SCOPED_FEATURE_KEYS:
        assert proj["effective_features"][k] is True

    # Reject issues: False on project PATCH with 422
    bad_proj_patch = await client.patch(
        "/api/v1/projects/KAN",
        json={"feature_overrides": {"issues": False}},
    )
    assert bad_proj_patch.status_code == 422

    # 2. Seed entities across all optional features BEFORE disabling them
    issue_resp = await client.post(
        "/api/v1/projects/KAN/issues",
        json={"summary": "Core Issue survives all feature toggles"},
    )
    assert issue_resp.status_code == 201, issue_resp.text
    issue_key = issue_resp.json()["key"]

    #    - Cycle
    cycle_resp = await client.post(
        "/api/v1/projects/KAN/cycles",
        json={"name": "Sprint Alpha", "start_date": "2026-05-01", "end_date": "2026-05-14"},
    )
    assert cycle_resp.status_code == 201, cycle_resp.text
    cycle_id = cycle_resp.json()["id"]

    #    - Module
    mod_resp = await client.post(
        "/api/v1/projects/KAN/modules",
        json={"name": "Auth Engine"},
    )
    assert mod_resp.status_code == 201, mod_resp.text
    module_id = mod_resp.json()["id"]

    #    - Saved View
    view_resp = await client.post(
        "/api/v1/projects/KAN/views",
        json={"name": "Triage Board", "layout": "board"},
    )
    assert view_resp.status_code == 201, view_resp.text
    view_id = view_resp.json()["id"]

    #    - Project Sticky (also listed in workspace stickies GET /api/v1/stickies)
    p_sticky_resp = await client.post(
        "/api/v1/projects/KAN/stickies",
        json={"body_markdown": "Project sticky note"},
    )
    assert p_sticky_resp.status_code == 201, p_sticky_resp.text
    p_sticky_id = p_sticky_resp.json()["id"]

    #    - Project Doc & Workspace Wiki Doc
    p_doc_resp = await client.post(
        "/api/v1/docs",
        json={"project_id": proj["id"], "title": "Architecture Spec"},
    )
    assert p_doc_resp.status_code == 201, p_doc_resp.text
    p_doc_id = p_doc_resp.json()["id"]

    w_doc_resp = await client.post(
        "/api/v1/docs",
        json={"title": "Engineering Handbook"},
    )
    assert w_doc_resp.status_code == 201, w_doc_resp.text
    w_doc_id = w_doc_resp.json()["id"]

    # 3. Disable workspace features and override board=True on KAN to prove override wins
    await client.patch(
        f"/api/v1/workspaces/{ws_slug}/settings",
        json={
            "features": {
                "drafts": False,
                "workspace_stickies": False,
                "workspace_wiki": False,
                "board": False,
                "table": False,
                "calendar": False,
                "timeline": False,
                "cycles": False,
                "modules": False,
                "project_stickies": False,
                "project_docs": False,
                "analytics": False,
                "saved_views": False,
            }
        },
    )
    proj_override_resp = await client.patch(
        "/api/v1/projects/KAN",
        json={"feature_overrides": {"board": True, "modules": None}},
    )
    assert proj_override_resp.status_code == 200, proj_override_resp.text
    eff = proj_override_resp.json()["effective_features"]
    assert eff["issues"] is True
    assert eff["board"] is True  # Project override=True beats workspace=False
    assert eff["table"] is False
    assert eff["cycles"] is False
    assert eff["modules"] is False  # Reset to None -> inherits workspace False

    # Verify /projects/autocomplete exposes identical effective_features & feature_overrides
    auto_resp = await client.get("/api/v1/projects/autocomplete")
    assert auto_resp.status_code == 200
    auto_item = auto_resp.json()["items"][0]
    assert auto_item["identifier"] == "KAN"
    assert auto_item["feature_overrides"] == {"board": True}
    assert auto_item["effective_features"] == eff

    # 4. Assert Core Issues STILL WORK 100% (list query, board query, and issue detail)
    list_q = await client.post("/api/v1/projects/KAN/issues:query", json={"layout": "list"})
    assert list_q.status_code == 200
    board_q = await client.post("/api/v1/projects/KAN/issues:query", json={"layout": "board"})
    assert board_q.status_code == 200
    detail_r = await client.get(f"/api/v1/issues/{issue_key}")
    assert detail_r.status_code == 200

    # 5. Assert all disabled feature endpoints return 404 FEATURE_DISABLED / MODULES_DISABLED
    table_q = await client.post("/api/v1/projects/KAN/issues:query", json={"layout": "table"})
    assert table_q.status_code == 404
    assert table_q.json()["code"] == "FEATURE_DISABLED"

    cyc_list = await client.get("/api/v1/projects/KAN/cycles")
    assert cyc_list.status_code == 404
    assert cyc_list.json()["code"] == "FEATURE_DISABLED"

    burndown = await client.get(f"/api/v1/cycles/{cycle_id}/burndown")
    assert burndown.status_code == 404
    assert burndown.json()["code"] == "FEATURE_DISABLED"

    cyc_resolve = await client.get(
        "/api/v1/resolve", params={"kind": "cycle", "ref": "Sprint Alpha", "project": "KAN"}
    )
    assert cyc_resolve.status_code == 422
    assert cyc_resolve.json()["code"] == "FEATURE_DISABLED"

    mod_list = await client.get("/api/v1/projects/KAN/modules")
    assert mod_list.status_code == 404
    assert mod_list.json()["code"] == "MODULES_DISABLED"

    mod_get = await client.get(f"/api/v1/modules/{module_id}")
    assert mod_get.status_code == 404
    assert mod_get.json()["code"] == "MODULES_DISABLED"

    mod_resolve = await client.get(
        "/api/v1/resolve", params={"kind": "module", "ref": "Auth Engine", "project": "KAN"}
    )
    assert mod_resolve.status_code == 422
    assert mod_resolve.json()["code"] == "MODULES_DISABLED"

    views_list = await client.get("/api/v1/projects/KAN/views")
    assert views_list.status_code == 404
    assert views_list.json()["code"] == "FEATURE_DISABLED"

    flow_resp = await client.get("/api/v1/projects/KAN/analytics/flow")
    assert flow_resp.status_code == 404
    assert flow_resp.json()["code"] == "FEATURE_DISABLED"

    p_stickies_get = await client.get("/api/v1/projects/KAN/stickies")
    assert p_stickies_get.status_code == 404
    assert p_stickies_get.json()["code"] == "FEATURE_DISABLED"

    w_stickies_get = await client.get("/api/v1/stickies")
    assert w_stickies_get.status_code == 404
    assert w_stickies_get.json()["code"] == "FEATURE_DISABLED"

    p_docs_get = await client.get("/api/v1/projects/KAN/docs/tree")
    assert p_docs_get.status_code == 404
    assert p_docs_get.json()["code"] == "FEATURE_DISABLED"

    p_docs_list_disabled = await client.get(f"/api/v1/docs?project={proj['id']}")
    assert p_docs_list_disabled.status_code == 404
    assert p_docs_list_disabled.json()["code"] == "FEATURE_DISABLED"

    w_docs_get = await client.get("/api/v1/workspaces/docs/tree")
    assert w_docs_get.status_code == 404
    assert w_docs_get.json()["code"] == "FEATURE_DISABLED"

    w_page_post_disabled = await client.post(
        "/api/v1/workspaces/docs/pages",
        json={"title": "Blocked Wiki Page"},
    )
    assert w_page_post_disabled.status_code == 404
    assert w_page_post_disabled.json()["code"] == "FEATURE_DISABLED"

    # 6. Re-enable all features and prove ZERO data loss (non-destructive guarantee!)
    await client.patch(
        f"/api/v1/workspaces/{ws_slug}/settings",
        json={
            "features": dict.fromkeys(ALL_TOGGLEABLE_FEATURE_KEYS, True),
        },
    )
    await client.patch(
        "/api/v1/projects/KAN",
        json={"feature_overrides": {"board": None, "modules": True}},
    )

    assert any(
        c["id"] == cycle_id for c in (await client.get("/api/v1/projects/KAN/cycles")).json()
    )
    assert any(
        m["id"] == module_id for m in (await client.get("/api/v1/projects/KAN/modules")).json()
    )
    views_restored = (await client.get("/api/v1/projects/KAN/views")).json()
    view_items = views_restored if isinstance(views_restored, list) else views_restored["items"]
    assert any(v["id"] == view_id for v in view_items)
    p_stickies_restored = (await client.get("/api/v1/projects/KAN/stickies")).json()
    p_sticky_items = (
        p_stickies_restored
        if isinstance(p_stickies_restored, list)
        else p_stickies_restored["items"]
    )
    assert any(s["id"] == p_sticky_id for s in p_sticky_items)

    w_stickies_restored = (await client.get("/api/v1/stickies")).json()
    w_sticky_items = (
        w_stickies_restored
        if isinstance(w_stickies_restored, list)
        else w_stickies_restored["items"]
    )
    assert any(s["id"] == p_sticky_id for s in w_sticky_items)

    p_docs_restored = (await client.get(f"/api/v1/docs?project={proj['id']}")).json()
    assert any(d["id"] == p_doc_id for d in p_docs_restored)

    w_docs_restored = (await client.get("/api/v1/docs")).json()
    assert any(d["id"] == w_doc_id for d in w_docs_restored)

    assert (await client.get("/api/v1/projects/KAN/analytics/flow")).status_code == 200

    # Exercise cycle rollover validation, sticky snooze + promote guard, and repo_binding resolve
    roll_same = await client.post(
        f"/api/v1/cycles/{cycle_id}/rollover",
        json={"target_cycle_id": cycle_id},
    )
    assert roll_same.status_code == 422

    roll_missing = await client.post(
        f"/api/v1/cycles/{cycle_id}/rollover",
        json={"target_cycle_id": str(uuid.uuid4())},
    )
    assert roll_missing.status_code == 422

    roll_not_found = await client.post(
        f"/api/v1/cycles/{uuid.uuid4()}/rollover",
        json={"target_cycle_id": cycle_id},
    )
    assert roll_not_found.status_code == 404

    stk_get = await client.get(f"/api/v1/stickies/{p_sticky_id}")
    assert stk_get.status_code == 200
    stk_etag = stk_get.headers.get("ETag", "")
    stk_snooze = await client.patch(
        f"/api/v1/stickies/{p_sticky_id}",
        headers={"If-Match": stk_etag},
        json={"promotion_snoozed_at_length": 120},
    )
    assert stk_snooze.status_code == 200

    # Disabling project_docs blocks sticky promotion without deleting the sticky
    await client.patch("/api/v1/projects/KAN", json={"feature_overrides": {"project_docs": False}})
    promo_blocked = await client.post(
        f"/api/v1/stickies/{p_sticky_id}/promote-to-doc",
        json={"title": "Blocked Doc"},
    )
    assert promo_blocked.status_code == 404
    assert promo_blocked.json()["code"] == "FEATURE_DISABLED"

    # Resolve repo_binding by UUID and slug (not found -> 404)
    rb_uuid = await client.get(
        "/api/v1/resolve",
        params={"kind": "repo_binding", "ref": str(uuid.uuid4()), "project": "KAN"},
    )
    assert rb_uuid.status_code == 404
    rb_slug = await client.get(
        "/api/v1/resolve",
        params={"kind": "repo_binding", "ref": "nonexistent-repo", "project": "KAN"},
    )
    assert rb_slug.status_code == 404


async def test_require_feature_direct_helpers(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Exercise direct service guards for 'issues' core short-circuit and disabled rejection."""
    admin = await make_user("svcadmin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SVC", created_by=admin, modules_enabled=True)

    await api_env.seed.execute(
        text(
            "INSERT INTO workspace_settings (workspace_id, features_json) "
            "VALUES (:ws, CAST(:fj AS jsonb)) "
            "ON CONFLICT (workspace_id) DO UPDATE SET features_json = EXCLUDED.features_json"
        ),
        {"ws": api_env.workspace_id, "fj": '{"drafts": false, "cycles": false}'},
    )
    await api_env.seed.commit()

    # Core 'issues' never raises
    await require_workspace_feature(api_env.seed, api_env.workspace_id, "issues")

    with pytest.raises(ProblemException) as ws_exc:
        await require_workspace_feature(api_env.seed, api_env.workspace_id, "drafts")
    assert ws_exc.value.code == "FEATURE_DISABLED"

    project_obj = await api_env.seed.get(Project, proj_id)
    assert project_obj is not None
    await require_project_feature(api_env.seed, project_obj, "issues")

    with pytest.raises(ProblemException) as proj_exc:
        await require_project_feature(api_env.seed, project_obj, "cycles")
    assert proj_exc.value.code == "FEATURE_DISABLED"

    # Workspace-scoped sticky guard (project_id=None) + check_doc_target
    ws_sticky = Sticky(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=None,
        body_markdown="Workspace sticky",
    )
    await ensure_sticky_feature_enabled(api_env.seed, ws_sticky, check_doc_target=True)
    await api_env.seed.execute(
        text(
            "UPDATE workspace_settings "
            "SET features_json = jsonb_set("
            "features_json, '{workspace_wiki}', 'false'::jsonb, true) "
            "WHERE workspace_id = :ws"
        ),
        {"ws": api_env.workspace_id},
    )
    await api_env.seed.commit()
    with pytest.raises(ProblemException) as ws_stk_exc:
        await ensure_sticky_feature_enabled(api_env.seed, ws_sticky, check_doc_target=True)
    assert ws_stk_exc.value.code == "FEATURE_DISABLED"
