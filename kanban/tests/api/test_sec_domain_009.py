"""Security tests for KAN-828 / SEC-DOMAIN-009: issue:create RBAC, scrub & modules."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.modules import (
    MAX_DESCRIPTION_BYTES,
    IssueModulesUpdate,
    ModuleCreate,
    ModulePatch,
    normalize_module_description,
)
from kanban.content import ContentNormalizeError
from kanban.security.permissions import Capability
from kanban.services.modules import create_module, patch_module
from kanban.tests.security.helpers import add_acl_entry, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _build_token() -> str:
    """Assemble synthetic token without keeping a contiguous literal in code."""
    return "ghp_" + ("A1b2C3d4E" * 4)


async def _seed_roles(api_env: ApiEnv) -> None:
    """Ensure built-in RBAC roles exist for the test workspace."""
    row = (
        await api_env.seed.execute(
            text("SELECT COUNT(*) FROM rbac_roles WHERE workspace_id = :ws"),
            {"ws": api_env.workspace_id},
        )
    ).scalar_one()
    if int(row) == 0:
        await api_env.seed.execute(
            text("SELECT seed_workspace_rbac_roles(:ws)"),
            {"ws": api_env.workspace_id},
        )
        await api_env.seed.commit()


async def test_sec_domain_009_case1_authorized_happy_path(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized issue, tree, batch list, report, and module paths succeed."""
    await _seed_roles(api_env)
    admin = await make_user("dom9_c1_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("dom9_c1_member")
    await make_project(
        "DOM9A",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", member: "MEMBER"},
        modules_enabled=True,
    )

    client_member = as_principal(member)
    c1 = await client_member.post(
        "/api/v1/projects/DOM9A/issues",
        json={"summary": "Authorized issue", "description_markdown": "Clean body"},
    )
    assert c1.status_code == 201, c1.text

    tree_resp = await client_member.post(
        "/api/v1/projects/DOM9A/issue-trees",
        json={
            "summary": "Authorized root",
            "description_markdown": "Root body",
            "children": [{"summary": "Authorized child", "description_markdown": "Child body"}],
        },
    )
    assert tree_resp.status_code == 201, tree_resp.text
    assert tree_resp.json()["created"] == 2

    list_resp = await client_member.get("/api/v1/projects/DOM9A/issues")
    assert list_resp.status_code == 200, list_resp.text
    assert len(list_resp.json()["items"]) == 3

    rep_resp = await client_member.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={
            "template_markdown": (
                "{% for i in issues %}{{ i.key }}: {{ i.summary }} | "
                "{{ i.description_markdown }}\n{% endfor %}"
            ),
            "project_ref": "DOM9A",
            "format": "MD",
        },
    )
    assert rep_resp.status_code == 200, rep_resp.text
    assert "Authorized issue" in rep_resp.json()["rendered_content"]

    client_admin = as_principal(admin)
    mod_c = await client_admin.post(
        "/api/v1/projects/DOM9A/modules",
        json={"name": "Auth Module", "description_markdown": "# Overview\n\nClean text."},
    )
    assert mod_c.status_code == 201, mod_c.text
    mod_id = mod_c.json()["id"]

    mod_u = await client_admin.patch(
        f"/api/v1/modules/{mod_id}",
        json={"description_markdown": "# Updated\n\nStill clean."},
    )
    assert mod_u.status_code == 200, mod_u.text
    assert "Updated" in mod_u.json()["description_markdown"]


async def _grant_custom_role(
    api_env: ApiEnv,
    admin: SeededUser,
    target_user: SeededUser,
    permissions: list[str],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Enroll admin TOTP, create a custom RBAC role, and attach it to target_user."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": admin.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    totp_row = (
        await api_env.seed.execute(
            text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
            {"p_id": admin.id},
        )
    ).first()
    if totp_row is not None:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:fid, 100)"),
            {"fid": totp_row[0]},
        )
    await api_env.seed.commit()

    client_aal2 = as_principal(admin, aal_level=2)
    r_role = await client_aal2.post(
        "/api/v1/admin/rbac/roles",
        json={"name": f"Custom {uuid.uuid4().hex[:6]}", "slug": f"role-{uuid.uuid4().hex[:6]}"},
    )
    assert r_role.status_code == 201, r_role.text
    role_id = r_role.json()["id"]
    r_perm = await client_aal2.put(
        f"/api/v1/admin/rbac/roles/{role_id}/permissions",
        json={"permissions": permissions},
    )
    assert r_perm.status_code == 200, r_perm.text
    r_lbl = await client_aal2.post(
        f"/api/v1/admin/principals/{target_user.id}/role-labels",
        json={"role_id": role_id},
    )
    assert r_lbl.status_code == 201, r_lbl.text


async def _assert_rbac_issue_create_blocked(
    api_env: ApiEnv,
    admin: SeededUser,
    bypass_user: SeededUser,
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Grant VIEWER + custom role with EDIT ('field:modify_summary') but no issue:create -> 403."""
    await _grant_custom_role(api_env, admin, bypass_user, ["field:modify_summary"], as_principal)

    client_bypass = as_principal(bypass_user)
    r_issue = await client_bypass.post(
        "/api/v1/projects/DOM9B/issues",
        json={"summary": "Bypass attempt", "description_markdown": "Should fail"},
    )
    assert r_issue.status_code == 403, r_issue.text
    assert r_issue.json()["code"] == "INSUFFICIENT_PERMISSION"
    assert "issue:create" in r_issue.json().get("missing_permissions", [])

    r_tree = await client_bypass.post(
        "/api/v1/projects/DOM9B/issue-trees",
        json={"summary": "Bypass tree attempt", "description_markdown": "Should fail"},
    )
    assert r_tree.status_code == 403, r_tree.text
    assert r_tree.json()["code"] == "INSUFFICIENT_PERMISSION"


async def _assert_batch_and_report_scrub(
    api_env: ApiEnv,
    admin: SeededUser,
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Plant raw secret directly in DB and verify batch list & report scrub it."""
    secret = _build_token()
    client_admin = as_principal(admin)
    p_resp = await client_admin.post(
        "/api/v1/projects/DOM9B/issues",
        json={"summary": "Clean parent", "description_markdown": "Clean"},
    )
    assert p_resp.status_code == 201, p_resp.text
    parent_key = p_resp.json()["key"]
    parent_id = uuid.UUID(p_resp.json()["id"])

    c_resp = await client_admin.post(
        "/api/v1/projects/DOM9B/issues",
        json={
            "summary": "Clean child",
            "description_markdown": "Clean",
            "parent": parent_key,
        },
    )
    assert c_resp.status_code == 201, c_resp.text
    child_id = uuid.UUID(c_resp.json()["id"])

    await api_env.seed.execute(
        text("UPDATE issues SET summary = :s WHERE id = :id"),
        {"s": f"Parent leak {secret}", "id": parent_id},
    )
    await api_env.seed.execute(
        text("UPDATE issues SET summary = :s, description_markdown = :d WHERE id = :id"),
        {"s": f"Child leak {secret}", "d": f"Desc leak {secret}", "id": child_id},
    )
    await api_env.seed.commit()

    batch_std = await client_admin.get("/api/v1/projects/DOM9B/issues", params={"lod": "full"})
    assert batch_std.status_code == 200, batch_std.text
    assert secret not in batch_std.text
    child_item = next(i for i in batch_std.json()["items"] if i["id"] == str(child_id))
    assert child_item["parent"]["summary"] != f"Parent leak {secret}"

    tpl_resp = await client_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "name": "Secret Scrub Audit",
            "slug": f"scrub-audit-{uuid.uuid4().hex[:6]}",
            "template_markdown": (
                "{% for i in issues %}{{ i.key }}: {{ i.summary }} | "
                "{{ i.description_markdown }}\n{% endfor %}"
            ),
            "allowed_formats": ["MD", "HTML"],
        },
    )
    assert tpl_resp.status_code == 201, tpl_resp.text
    tpl_id = tpl_resp.json()["id"]

    rep = await client_admin.post(
        "/api/v1/projects/DOM9B/reports/generate",
        json={"template_ref": tpl_id, "format": "MD"},
    )
    assert rep.status_code == 200, rep.text
    assert secret not in rep.text


async def test_sec_domain_009_case2_bypass_and_secret_scrub_closure(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Close issue:create bypass, batch/report secret leaks & module sanitation."""
    await _seed_roles(api_env)
    admin = await make_user("dom9_c2_admin", workspace_role="WORKSPACE_ADMIN")
    bypass_user = await make_user("dom9_c2_bypass")
    await make_project(
        "DOM9B",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", bypass_user: "VIEWER"},
        modules_enabled=True,
    )

    await _assert_rbac_issue_create_blocked(api_env, admin, bypass_user, as_principal)
    await _assert_batch_and_report_scrub(api_env, admin, as_principal)

    secret = _build_token()
    client_admin = as_principal(admin)

    # Module HTML/script sanitization + push protection on create and patch
    mod_resp = await client_admin.post(
        "/api/v1/projects/DOM9B/modules",
        json={
            "name": "Hardened Mod",
            "description_markdown": f"<script>alert(1)</script><p>Safe {secret}</p>",
        },
    )
    assert mod_resp.status_code == 201, mod_resp.text
    mod_data = mod_resp.json()
    assert "<script" not in mod_data["description_markdown"].lower()
    assert secret not in mod_data["description_markdown"]

    patch_mod = await client_admin.patch(
        f"/api/v1/modules/{mod_data['id']}",
        json={"description_markdown": f"<img src=x onerror=alert(1)>Patched {secret}"},
    )
    assert patch_mod.status_code == 200, patch_mod.text
    assert "onerror" not in patch_mod.json()["description_markdown"].lower()
    assert secret not in patch_mod.json()["description_markdown"]

    # Direct service-layer push protection bypass test using model_construct
    raw_create = ModuleCreate.model_construct(
        name="Direct Mod",
        description_markdown=f"Direct secret {secret}",
        lead_principal_id=None,
        status="planned",
        start_date=None,
        target_date=None,
    )
    caller_admin = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
    )
    created_direct = await create_module(api_env.seed, caller_admin, "DOM9B", raw_create)
    assert secret not in created_direct.description_markdown

    raw_patch = ModulePatch.model_construct(
        name=None,
        description_markdown=f"Direct patch secret {secret}",
        lead_principal_id=None,
        status=None,
        start_date=None,
        target_date=None,
    )
    patched_direct = await patch_module(api_env.seed, caller_admin, created_direct.id, raw_patch)
    assert secret not in patched_direct.description_markdown
    await api_env.seed.commit()


async def test_sec_domain_009_case3_mode_and_report_preview_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3: Summary LOD parity, report filters/HTML export, and custom issue:create role."""
    await _seed_roles(api_env)
    admin = await make_user("dom9_c3_admin", workspace_role="WORKSPACE_ADMIN")
    custom_user = await make_user("dom9_c3_custom")
    proj_id = await make_project(
        "DOM9C",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", custom_user: "VIEWER"},
    )
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        custom_user.id,
        effect="ALLOW",
        capability_mask=int(Capability.VIEW | Capability.EDIT),
        created_by_id=admin.id,
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Grant custom role with field:modify_summary + issue:create so custom_user succeeds
    await _grant_custom_role(
        api_env, admin, custom_user, ["field:modify_summary", "issue:create"], as_principal
    )

    client_custom = as_principal(custom_user)
    ok_issue = await client_custom.post(
        "/api/v1/projects/DOM9C/issues",
        json={"summary": "Custom role created", "description_markdown": "Valid"},
    )
    assert ok_issue.status_code == 201, ok_issue.text
    issue_id = ok_issue.json()["id"]

    # Plant secret and test lod="summary" batch + issue_ids filtered HTML report
    secret = _build_token()
    await api_env.seed.execute(
        text("UPDATE issues SET summary = :s, description_markdown = :d WHERE id = :id"),
        {"s": f"Summary {secret}", "d": f"Details {secret}", "id": uuid.UUID(issue_id)},
    )
    await api_env.seed.commit()

    client_admin = as_principal(admin)
    sum_list = await client_admin.get("/api/v1/projects/DOM9C/issues", params={"lod": "summary"})
    assert sum_list.status_code == 200
    assert secret not in sum_list.text

    tpl_html = await client_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "name": "HTML Issue Export",
            "slug": f"html-export-{uuid.uuid4().hex[:6]}",
            "template_markdown": (
                "{% for i in issues %}{{ i.key }}: {{ i.summary }} | "
                "{{ i.description_markdown }}\n{% endfor %}"
            ),
            "allowed_formats": ["HTML"],
        },
    )
    assert tpl_html.status_code == 201, tpl_html.text

    html_rep = await client_admin.post(
        "/api/v1/projects/DOM9C/reports/generate",
        json={
            "template_ref": tpl_html.json()["id"],
            "format": "HTML",
            "issue_ids": [issue_id],
        },
    )
    assert html_rep.status_code == 200, html_rep.text
    assert secret not in html_rep.text


async def test_sec_domain_009_case4_bounds_surrogates_and_rls_isolation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: Lone surrogates, oversized descriptions, and outsider 404 fail-closed."""
    await _seed_roles(api_env)
    admin = await make_user("dom9_c4_admin", workspace_role="WORKSPACE_ADMIN")
    outsider = await make_user("dom9_c4_outsider")
    await make_project(
        "DOM9D",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN"},
        modules_enabled=True,
    )

    caller_admin = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
    )

    # Lone UTF-16 surrogate rejected cleanly with 422 INVALID_CONTENT (no 500)
    with pytest.raises(ProblemException) as exc_surr_c:
        ModuleCreate(name="Bad Mod", description_markdown="Surrogate \ud800 here")
    assert exc_surr_c.value.status == 422
    assert exc_surr_c.value.code == "INVALID_CONTENT"

    with pytest.raises(ProblemException) as exc_surr_p:
        ModulePatch(description_markdown="Surrogate \udfff patch")
    assert exc_surr_p.value.status == 422
    assert exc_surr_p.value.code == "INVALID_CONTENT"

    # Oversized description (>65536 bytes) rejected with 422 DESCRIPTION_TOO_LARGE
    oversized = "x" * (MAX_DESCRIPTION_BYTES + 1)
    with pytest.raises(ProblemException) as exc_big_c:
        ModuleCreate(name="Big Mod", description_markdown=oversized)
    assert exc_big_c.value.status == 422
    assert exc_big_c.value.code == "DESCRIPTION_TOO_LARGE"

    with pytest.raises(ProblemException) as exc_big_p:
        ModulePatch(description_markdown=oversized)
    assert exc_big_p.value.status == 422
    assert exc_big_p.value.code == "DESCRIPTION_TOO_LARGE"

    raw_bad: Any = ModuleCreate.model_construct(
        name="Direct Bad",
        description_markdown="Surrogate \ud800 raw",
        lead_principal_id=None,
        status="planned",
        start_date=None,
        target_date=None,
    )

    assert ModulePatch(name=None, description_markdown=None).name is None
    with pytest.raises(ProblemException) as exc_empty_name:
        ModulePatch(name="   ")
    assert exc_empty_name.value.code == "INVALID_MODULE_NAME"
    dup_uid = uuid.uuid4()
    assert len(IssueModulesUpdate(module_ids=[dup_uid, dup_uid]).module_ids) == 1

    # Cover ContentNormalizeError(CONTENT_TOO_LARGE) branch cleanly
    with pytest.MonkeyPatch.context() as mp:

        def _raise_too_large(*_a: object, **_kw: object) -> str:
            code = "CONTENT_TOO_LARGE"
            msg = "oversized"
            raise ContentNormalizeError(code, msg)

        mp.setattr("kanban.api.v1.schemas.modules.normalize_to_markdown", _raise_too_large)
        with pytest.raises(ProblemException) as exc_too_big:
            normalize_module_description("ok")
        assert exc_too_big.value.code == "DESCRIPTION_TOO_LARGE"

    # Also verify direct service create_module rejects raw invalid surrogate
    with pytest.raises(ProblemException) as exc_svc:
        await create_module(api_env.seed, caller_admin, "DOM9D", raw_bad)
    assert exc_svc.value.status == 422

    # Non-member outsider gets 404 across create endpoints (RLS + anti-enumeration)
    client_out = as_principal(outsider)
    assert (
        await client_out.post(
            "/api/v1/projects/DOM9D/issues",
            json={"summary": "Outsider", "description_markdown": "Body"},
        )
    ).status_code == 404
    assert (
        await client_out.post(
            "/api/v1/projects/DOM9D/issue-trees",
            json={"summary": "Outsider tree", "description_markdown": "Body"},
        )
    ).status_code == 404
    assert (
        await client_out.post(
            "/api/v1/projects/DOM9D/modules",
            json={"name": "Outsider mod", "description_markdown": "Body"},
        )
    ).status_code == 404
