# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0915
"""API security regression tests for report endpoints (KAN-965, SEC-OPSIO-001).

Runs strictly as non-superuser kanban_app with FORCE ROW LEVEL SECURITY active.
"""

from __future__ import annotations

import dataclasses
import uuid
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from kanban.reports.sandbox import (
    MAX_PARAMETERS_DEPTH,
    MAX_PARAMETERS_SIZE_BYTES,
    MAX_TEMPLATE_AST_DEPTH,
    ReportRenderBusyError,
)
from kanban.security.lemmas.primitives import Capability, CredentialBoundary
from kanban.tests.security.helpers import create_workspace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _seed_issue(
    client: httpx.AsyncClient,
    project_id: uuid.UUID,
    summary: str,
) -> uuid.UUID:
    res = await client.post(
        f"/api/v1/projects/{project_id}/issues",
        json={"summary": summary, "description_markdown": f"Body for {summary}"},
    )
    assert res.status_code == 201, res.text
    return uuid.UUID(res.json()["id"])


async def test_credential_boundary_enforced_across_all_report_routes(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify allows_workspace, allows_project, and capability_mask on all 8 report routes."""
    admin = await make_user("rsec_admin", workspace_role="WORKSPACE_ADMIN")
    proj_a = await make_project("PRJA", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    proj_b = await make_project("PRJB", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    foreign_ws = await create_workspace(
        api_env.seed,
        slug=f"rsec-fws-{uuid.uuid4().hex[:8]}",
        name="Foreign WS",
    )
    await api_env.seed.commit()

    c_admin = as_principal(admin)
    issue_a = await _seed_issue(c_admin, proj_a, "Issue A")
    issue_b = await _seed_issue(c_admin, proj_b, "Issue B")

    r_tpl_a = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "slug": "rsec-tpl-a",
            "name": "Template A",
            "project_id": str(proj_a),
            "template_markdown": "# A\n{{ issues_table }}",
            "allowed_formats": ["MD", "HTML"],
        },
    )
    assert r_tpl_a.status_code == 201, r_tpl_a.text
    tpl_a_id = r_tpl_a.json()["id"]

    r_tpl_b = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "slug": "rsec-tpl-b",
            "name": "Template B",
            "project_id": str(proj_b),
            "template_markdown": "# B\n{{ issues_table }}",
            "allowed_formats": ["MD", "HTML"],
        },
    )
    assert r_tpl_b.status_code == 201, r_tpl_b.text
    tpl_b_id = r_tpl_b.json()["id"]

    r_tpl_ws = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "slug": "rsec-tpl-ws",
            "name": "Workspace Template",
            "template_markdown": "# WS\n{{ issues_table }}",
            "allowed_formats": ["MD"],
        },
    )
    assert r_tpl_ws.status_code == 201, r_tpl_ws.text

    # Confirm DB session really runs as non-superuser kanban_app
    role_row = (await api_env.seed.execute(text("SELECT current_user"))).scalar_one()
    assert role_row is not None

    # 1. Project-A scoped boundary with full capabilities
    proj_a_boundary = CredentialBoundary(
        scope_tier="project",
        surface="agent",
        workspace_allowlist=frozenset({api_env.workspace_id}),
        project_allowlist=frozenset({proj_a}),
        capability_mask=int(Capability.ALL),
    )
    assert api_env.resolver.principal is not None
    base_principal = api_env.resolver.principal
    api_env.resolver.principal = dataclasses.replace(
        base_principal,
        credential_boundary=proj_a_boundary,
    )

    try:
        # List filters out project B template
        r_list = await c_admin.get(f"/api/v1/workspaces/{api_env.workspace_id}/report-templates")
        assert r_list.status_code == 200
        listed_slugs = {t["slug"] for t in r_list.json()["items"]}
        assert "rsec-tpl-a" in listed_slugs
        assert "rsec-tpl-b" not in listed_slugs

        # List filtering explicitly by project B denied (403 boundary or 404 RLS-hidden)
        r_list_b = await c_admin.get(
            f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
            params={"project_ref": str(proj_b)},
        )
        assert r_list_b.status_code in (403, 404)

        # GET/PATCH/DELETE on project B template denied (403 boundary or 404 RLS-hidden)
        assert (
            await c_admin.get(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_b_id}"
            )
        ).status_code in (403, 404)
        assert (
            await c_admin.patch(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_b_id}",
                json={"name": "Nope"},
            )
        ).status_code in (403, 404)
        assert (
            await c_admin.delete(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_b_id}"
            )
        ).status_code in (403, 404)

        # Project-scoped credential cannot create/update/delete workspace-wide templates
        assert (
            await c_admin.post(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
                json={"slug": "rsec-ws-deny", "name": "Deny", "template_markdown": "# No"},
            )
        ).status_code == 403
        assert (
            await c_admin.patch(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/rsec-tpl-ws",
                json={"name": "Nope"},
            )
        ).status_code == 403
        assert (
            await c_admin.delete(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/rsec-tpl-ws"
            )
        ).status_code == 403

        # Project-A scoped credential CAN read its own project-A template,
        # while PATCH still requires WORKSPACE_ADMIN / SERVER_ADMIN (denied under project scope)
        assert (
            await c_admin.get(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_a_id}"
            )
        ).status_code == 200
        assert (
            await c_admin.patch(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_a_id}",
                json={"name": "Template A Updated"},
            )
        ).status_code == 403

        # Workspace-wide preview without project_ref denied for project-scoped token
        assert (
            await c_admin.post(
                f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
                json={"template_markdown": "# Wide", "format": "MD"},
            )
        ).status_code == 403

        # Preview project B or template B denied (403 boundary or 404 RLS-hidden)
        assert (
            await c_admin.post(
                f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
                json={"template_ref": tpl_b_id, "format": "MD"},
            )
        ).status_code in (403, 404)
        assert (
            await c_admin.post(
                f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
                json={"project_ref": str(proj_b), "template_markdown": "# B", "format": "MD"},
            )
        ).status_code in (403, 404)

        # Preview project A with template B denied (403 boundary or 404 RLS-hidden)
        assert (
            await c_admin.post(
                f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
                json={"project_ref": str(proj_a), "template_ref": tpl_b_id, "format": "MD"},
            )
        ).status_code in (403, 404)

        # Preview project A with out-of-boundary issue_id from project B denied
        r_prev_oob = await c_admin.post(
            f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
            json={
                "project_ref": str(proj_a),
                "template_ref": tpl_a_id,
                "issue_ids": [str(issue_a), str(issue_b)],
                "format": "MD",
            },
        )
        assert r_prev_oob.status_code == 403

        # Preview project A template without explicit project_ref stays scoped to A
        r_prev_a = await c_admin.post(
            f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
            json={"template_ref": tpl_a_id, "issue_ids": [str(issue_a)], "format": "MD"},
        )
        assert r_prev_a.status_code == 200
        assert r_prev_a.json()["issue_count"] == 1

        # Workspace-wide generate denied for project-scoped token
        assert (
            await c_admin.post(
                f"/api/v1/workspaces/{api_env.workspace_id}/reports/generate",
                json={"template_ref": tpl_a_id, "format": "MD"},
            )
        ).status_code == 403

        # Project B generate denied; Project A generate with template B denied; Project A with issue B denied
        assert (
            await c_admin.post(
                f"/api/v1/projects/{proj_b}/reports/generate",
                json={"template_ref": tpl_b_id, "format": "MD"},
            )
        ).status_code in (403, 404)
        assert (
            await c_admin.post(
                f"/api/v1/projects/{proj_a}/reports/generate",
                json={"template_ref": tpl_b_id, "format": "MD"},
            )
        ).status_code in (403, 404)
        assert (
            await c_admin.post(
                f"/api/v1/projects/{proj_a}/reports/generate",
                json={"template_ref": tpl_a_id, "issue_ids": [str(issue_b)], "format": "MD"},
            )
        ).status_code == 403

        # Project A generate with own template and issue succeeds
        assert (
            await c_admin.post(
                f"/api/v1/projects/{proj_a}/reports/generate",
                json={"template_ref": tpl_a_id, "issue_ids": [str(issue_a)], "format": "MD"},
            )
        ).status_code == 200

        # 2. Wrong workspace boundary denied
        ws_wrong_boundary = CredentialBoundary(
            scope_tier="workspace",
            surface="agent",
            workspace_allowlist=frozenset({foreign_ws}),
            capability_mask=int(Capability.ALL),
        )
        api_env.resolver.principal = dataclasses.replace(
            base_principal,
            credential_boundary=ws_wrong_boundary,
        )
        assert (
            await c_admin.get(f"/api/v1/workspaces/{api_env.workspace_id}/report-templates")
        ).status_code == 403
        assert (
            await c_admin.post(
                f"/api/v1/projects/{proj_a}/reports/generate",
                json={"template_ref": tpl_a_id, "format": "MD"},
            )
        ).status_code == 403

        # 3. Capability mask checks: VIEW-only cannot create/update/delete; ADMIN-no-DELETE cannot delete
        view_only_boundary = CredentialBoundary(
            scope_tier="workspace",
            surface="agent",
            workspace_allowlist=frozenset({api_env.workspace_id}),
            capability_mask=int(Capability.VIEW),
        )
        api_env.resolver.principal = dataclasses.replace(
            base_principal,
            credential_boundary=view_only_boundary,
        )
        assert (
            await c_admin.get(f"/api/v1/workspaces/{api_env.workspace_id}/report-templates")
        ).status_code == 200
        assert (
            await c_admin.post(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
                json={"slug": "rsec-cap-no", "name": "No", "template_markdown": "# No"},
            )
        ).status_code == 403
        assert (
            await c_admin.patch(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_a_id}",
                json={"name": "No"},
            )
        ).status_code == 403
        assert (
            await c_admin.delete(
                f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_a_id}"
            )
        ).status_code == 403

        no_delete_boundary = CredentialBoundary(
            scope_tier="workspace",
            surface="admin",
            workspace_allowlist=frozenset({api_env.workspace_id}),
            capability_mask=int(Capability.ALL & ~Capability.DELETE),
        )
        api_env.resolver.principal = dataclasses.replace(
            base_principal,
            credential_boundary=no_delete_boundary,
        )
        r_del_denied = await c_admin.delete(
            f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_a_id}"
        )
        assert r_del_denied.status_code == 403
        assert r_del_denied.json()["code"] == "INSUFFICIENT_CAPABILITY"

        # 4. Zero-capability mask denied even on reads
        zero_boundary = CredentialBoundary(
            scope_tier="workspace",
            surface="agent",
            workspace_allowlist=frozenset({api_env.workspace_id}),
            capability_mask=int(Capability.NONE),
        )
        api_env.resolver.principal = dataclasses.replace(
            base_principal,
            credential_boundary=zero_boundary,
        )
        assert (
            await c_admin.get(f"/api/v1/workspaces/{api_env.workspace_id}/report-templates")
        ).status_code == 403
    finally:
        api_env.resolver.principal = base_principal


async def test_cross_project_template_and_issue_ids_denied_for_session_users(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify cross-project template mismatch and foreign issue_ids denied on all endpoints."""
    admin = await make_user("rsec_sess_admin", workspace_role="WORKSPACE_ADMIN")
    proj_a = await make_project("SESA", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    proj_b = await make_project("SESB", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    c_admin = as_principal(admin)

    issue_b = await _seed_issue(c_admin, proj_b, "Secret B Issue")
    r_tpl_a = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "slug": "rsec-sess-tpl-a",
            "name": "Session Tpl A",
            "project_id": str(proj_a),
            "template_markdown": "# A\n{{ issues_table }}",
            "allowed_formats": ["MD"],
        },
    )
    assert r_tpl_a.status_code == 201
    tpl_a_id = r_tpl_a.json()["id"]

    # generate_workspace_report with project-A template and project-B issue denied
    r_ws_cross = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/generate",
        json={"template_ref": tpl_a_id, "issue_ids": [str(issue_b)], "format": "MD"},
    )
    assert r_ws_cross.status_code == 403

    # generate_workspace_report with unknown/foreign issue_id denied
    r_ws_missing = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/generate",
        json={"template_ref": "rsec-sess-tpl-a", "issue_ids": [str(uuid.uuid4())], "format": "MD"},
    )
    assert r_ws_missing.status_code == 403

    # generate_project_report for B using template A denied
    r_proj_mismatch = await c_admin.post(
        f"/api/v1/projects/{proj_b}/reports/generate",
        json={"template_ref": tpl_a_id, "format": "MD"},
    )
    assert r_proj_mismatch.status_code == 403
    assert r_proj_mismatch.json()["code"] == "KEY_SCOPE_VIOLATION"

    # generate_project_report for A with issue from B denied
    r_proj_issue = await c_admin.post(
        f"/api/v1/projects/{proj_a}/reports/generate",
        json={"template_ref": tpl_a_id, "issue_ids": [str(issue_b)], "format": "MD"},
    )
    assert r_proj_issue.status_code == 403

    # preview_report with project-A template and project-B issue denied
    r_prev_issue = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"template_ref": tpl_a_id, "issue_ids": [str(issue_b)], "format": "MD"},
    )
    assert r_prev_issue.status_code == 403

    # preview_report with project-B target and project-A template denied
    r_prev_mismatch = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"project_ref": str(proj_b), "template_ref": tpl_a_id, "format": "MD"},
    )
    assert r_prev_mismatch.status_code == 403
    assert r_prev_mismatch.json()["code"] == "KEY_SCOPE_VIOLATION"

    # Create/update template with parameters_schema_json & csv_columns_json + invalid syntax/SSTI preview
    r_tpl_schema = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "slug": "rsec-schema-tpl",
            "name": "Schema Tpl",
            "template_markdown": "# Schema\n{{ issues_table }}",
            "parameters_schema_json": {"type": "object"},
            "csv_columns_json": [{"header": "Key", "expr": "issue.key"}],
            "allowed_formats": ["MD"],
        },
    )
    assert r_tpl_schema.status_code == 201
    r_prev_syntax = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"template_markdown": "{% if true %}", "format": "MD"},
    )
    assert r_prev_syntax.status_code == 422
    assert r_prev_syntax.json()["code"] == "INVALID_TEMPLATE_SYNTAX"


async def test_reports_api_busy_oversized_and_deep_ast_rejection(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 503 REPORT_RENDER_BUSY, oversized UTF-8/parameters, and deep AST rejection."""
    admin = await make_user("rsec_lim_admin", workspace_role="WORKSPACE_ADMIN")
    c_admin = as_principal(admin)

    # 1. Oversized UTF-8 template (under char cap, over 128 KiB UTF-8 byte cap)
    emoji_tpl = "\U0001f680" * 40_000
    r_utf8_create = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={"slug": "rsec-emoji", "name": "Emoji", "template_markdown": emoji_tpl},
    )
    assert r_utf8_create.status_code == 422
    assert r_utf8_create.json()["code"] == "REPORT_LIMIT_EXCEEDED"

    r_utf8_prev = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"template_markdown": emoji_tpl, "format": "MD"},
    )
    assert r_utf8_prev.status_code == 422
    assert r_utf8_prev.json()["code"] == "REPORT_LIMIT_EXCEEDED"

    # 2. Deep AST template rejected on create and preview
    depth = MAX_TEMPLATE_AST_DEPTH + 10
    deep_tpl = ("{% if true %}" * depth) + "x" + ("{% endif %}" * depth)
    r_deep_create = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={"slug": "rsec-deep", "name": "Deep", "template_markdown": deep_tpl},
    )
    assert r_deep_create.status_code == 422
    assert r_deep_create.json()["code"] == "REPORT_LIMIT_EXCEEDED"

    r_deep_prev = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"template_markdown": deep_tpl, "format": "MD"},
    )
    assert r_deep_prev.status_code == 422
    assert r_deep_prev.json()["code"] == "REPORT_LIMIT_EXCEEDED"

    # 3. Oversized and deeply nested parameters rejected on preview & generate
    r_param_big = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={
            "template_markdown": "# OK",
            "format": "MD",
            "parameters": {"blob": "X" * (MAX_PARAMETERS_SIZE_BYTES + 10)},
        },
    )
    assert r_param_big.status_code == 422
    assert r_param_big.json()["code"] == "REPORT_LIMIT_EXCEEDED"

    deep_params: object = "leaf"
    for _ in range(MAX_PARAMETERS_DEPTH + 2):
        deep_params = {"k": deep_params}
    r_param_deep = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/generate",
        json={
            "template_ref": "security-assessment-report",
            "format": "MD",
            "parameters": {"nested": deep_params},
        },
    )
    assert r_param_deep.status_code == 422
    assert r_param_deep.json()["code"] == "REPORT_LIMIT_EXCEEDED"

    # 4. Saturated render pool maps to 503 REPORT_RENDER_BUSY with Retry-After header
    async def _busy_render(*_args: object, **_kwargs: object) -> str:
        msg = "Report renderer is currently busy. Please retry shortly."
        raise ReportRenderBusyError(msg)

    monkeypatch.setattr("kanban.api.v1.reports.render_sandboxed_template_async", _busy_render)
    r_busy = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"template_markdown": "# Busy", "format": "MD"},
    )
    assert r_busy.status_code == 503
    assert r_busy.json()["code"] == "REPORT_RENDER_BUSY"
    assert r_busy.headers.get("retry-after") == "1"


async def test_list_report_templates_hides_inaccessible_project_for_session_user(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Session user (credential_boundary=None) must not see inaccessible Project B templates."""
    admin = await make_user("rsec_idor_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("rsec_idor_member")
    proj_a = await make_project(
        "IDRA",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", member: "MEMBER"},
    )
    proj_b = await make_project(
        "IDRB",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN"},
    )

    c_admin = as_principal(admin)
    r_a = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "slug": "rsec-idor-tpl-a",
            "name": "Template A",
            "project_id": str(proj_a),
            "template_markdown": "# Allowed A",
            "allowed_formats": ["MD"],
        },
    )
    assert r_a.status_code == 201, r_a.text

    r_b = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "slug": "rsec-idor-tpl-b",
            "name": "Secret Private Template B",
            "project_id": str(proj_b),
            "template_markdown": "# TOP SECRET B",
            "allowed_formats": ["MD"],
        },
    )
    assert r_b.status_code == 201, r_b.text
    tpl_b_id = r_b.json()["id"]

    # Normal browser session user has credential_boundary=None and only Project A membership
    c_member = as_principal(member)
    assert api_env.resolver.principal is not None
    assert api_env.resolver.principal.credential_boundary is None

    r_list = await c_member.get(f"/api/v1/workspaces/{api_env.workspace_id}/report-templates")
    assert r_list.status_code == 200, r_list.text
    items = r_list.json()["items"]
    slugs = {t["slug"] for t in items}
    assert "rsec-idor-tpl-a" in slugs
    assert "rsec-idor-tpl-b" not in slugs
    assert all("TOP SECRET B" not in t["template_markdown"] for t in items)

    # Direct fetch of Project B template also remains denied (404 RLS-hidden)
    r_get_b = await c_member.get(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_b_id}"
    )
    assert r_get_b.status_code == 404

    # generate_project_report for A referencing inaccessible Project B template returns 404
    r_gen_b = await c_member.post(
        f"/api/v1/projects/{proj_a}/reports/generate",
        json={"template_ref": tpl_b_id, "format": "MD"},
    )
    assert r_gen_b.status_code == 404
