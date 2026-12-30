# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0915
"""Security regression and boundary tests for SEC-DOMAIN-003 / KAN-732.

Verifies closure of:
1. Event-loop freeze caused by ThreadPoolExecutor.shutdown(wait=True) on runaway Jinja2
   templates (replaced with killable asyncio.create_subprocess_exec + SIGKILL process group).
2. Pre-check output OOM and memory amplification (RLIMIT_AS + streaming template.generate()
   and _read_stream_capped aborting on overflow).
3. Missing project ownership check on POST /workspaces/{workspace_ref}/report-templates
   when body.project_id belongs to another workspace or does not exist.
4. Fail-closed RFC 7807 ProblemException error surfaces across preview and generate endpoints.
"""

from __future__ import annotations

import asyncio
import dataclasses
import io
import os
import resource
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from jinja2.exceptions import SecurityError
from sqlalchemy import func, select, text

from database.models.report_template import ReportTemplate
from kanban.reports.sandbox import (
    ReportContext,
    ReportIssueRow,
    _apply_posix_rlimit,
    _build_sanitized_subprocess_env,
    _deserialize_context,
    _kill_process_group,
    _raise_worker_failure,
    _read_stream_capped,
    _run_subprocess_worker,
    _set_sandbox_rlimits,
    create_sandboxed_environment,
    render_sandboxed_template,
    render_sandboxed_template_async,
)
from kanban.tests.security.helpers import create_project, create_workspace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _rich_context() -> ReportContext:
    issue = ReportIssueRow(
        id=str(uuid.uuid4()),
        key="DOM-1",
        sequence_number=1,
        summary="Authorized finding",
        description_markdown="Details",
        state="In Progress",
        priority="High",
        assignees=("Alice",),
        created_date="2026-12-01 10:00 UTC",
        due_date="2026-12-15",
        labels=("sec",),
        cycle="Sprint 4",
        modules=("API",),
    )
    return ReportContext(
        workspace_name="SecWorkspace",
        project_name="SecProject",
        project_key="DOM",
        issues=[issue],
        parameters={"release": "2026.12", "_hidden": "ignored", "workspace_name": "override"},
    )


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_case_1_positive_authorized_reports_and_owned_project_template(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Authorized report preview, generation, and same-workspace project template creation succeed."""
    admin = await make_user("dom3_pos_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("dom3_pos_member", workspace_role="WORKSPACE_MEMBER")
    owned_proj = await make_project("DOMP", created_by=admin, roles={admin: "PROJECT_ADMIN"})

    # 1a. Admin creates a custom template scoped to an owned project in ws_id
    c_admin = as_principal(admin)
    r_tpl = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "slug": "dom3-owned-tpl",
            "name": "Owned Project Template",
            "project_id": str(owned_proj),
            "template_markdown": "# {{ project_key or workspace_name }}\nRelease: {{ release }}\n{{ issues_table }}",
            "allowed_formats": ["MD", "HTML"],
        },
    )
    assert r_tpl.status_code == 201, r_tpl.text
    assert r_tpl.json()["project_id"] == str(owned_proj)

    # 1b. Member previews inline markdown in HTML and MD formats cleanly
    c_member = as_principal(member)
    r_prev = await c_member.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={
            "template_markdown": "# Hello {{ workspace_name }} ({{ release }})\n{{ issues_table }}",
            "parameters": {"release": "v1.0"},
            "format": "MD",
        },
    )
    assert r_prev.status_code == 200, r_prev.text
    prev_body = r_prev.json()
    assert "Hello Preview Workspace (v1.0)" in prev_body["rendered_content"]
    assert prev_body["format"] == "MD"

    # 1c. Create a real issue with due_date, then test template GET/LIST/PATCH + preview/generate
    c_admin = as_principal(admin)
    r_issue = await c_admin.post(
        f"/api/v1/projects/{owned_proj}/issues",
        json={
            "summary": "Verify sandbox report coverage",
            "description_markdown": "Runaway protection",
            "due_date": "2026-12-31",
        },
    )
    assert r_issue.status_code == 201, r_issue.text
    issue_id = r_issue.json()["id"]
    tpl_id = r_tpl.json()["id"]

    r_list = await c_admin.get(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        params={"project_ref": "DOMP"},
    )
    assert r_list.status_code == 200, r_list.text
    assert any(item["id"] == tpl_id for item in r_list.json()["items"])

    r_get_uuid = await c_admin.get(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_id}",
    )
    assert r_get_uuid.status_code == 200, r_get_uuid.text

    # Invalid patch rejected cleanly; full valid patch updates all optional fields
    r_bad_patch = await c_admin.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_id}",
        json={"template_markdown": "{{ unclosed"},
    )
    assert r_bad_patch.status_code == 422
    assert r_bad_patch.json()["code"] == "INVALID_TEMPLATE_SYNTAX"

    r_patch = await c_admin.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/{tpl_id}",
        json={
            "name": "Owned Project Template Updated",
            "description": "Updated description",
            "template_markdown": "# {{ project_key or workspace_name }}\nRelease: {{ release }}\n{{ issues_table }}",
            "parameters_schema_json": {"release": {"type": "string"}},
            "csv_columns_json": [
                {"key": "key", "label": "Key"},
                {"key": "summary", "label": "Summary"},
            ],
            "allowed_formats": ["MD", "HTML"],
        },
    )
    assert r_patch.status_code == 200, r_patch.text
    assert r_patch.json()["name"] == "Owned Project Template Updated"

    # Filtered preview by project_ref + issue_ids
    r_prev_filtered = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={
            "template_ref": tpl_id,
            "project_ref": "DOMP",
            "issue_ids": [issue_id],
            "parameters": {"release": "2.0"},
            "format": "MD",
        },
    )
    assert r_prev_filtered.status_code == 200, r_prev_filtered.text
    assert r_prev_filtered.json()["issue_count"] == 1

    # Admin generates project report using the owned custom template + zip workspace export
    r_gen = await c_admin.post(
        f"/api/v1/projects/{owned_proj}/reports/generate",
        json={"template_ref": "dom3-owned-tpl", "format": "MD", "parameters": {"release": "2.0"}},
    )
    assert r_gen.status_code == 200, r_gen.text
    assert b"Release: 2.0" in r_gen.content

    r_zip = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/generate",
        json={
            "template_ref": tpl_id,
            "format": "MD",
            "issue_ids": [issue_id],
            "parameters": {"release": "2.0"},
            "zip_password": "ZipSecret!12",
        },
    )
    assert r_zip.status_code == 200, r_zip.text
    assert r_zip.headers["content-type"].startswith("application/zip")

    # 1d. Sync wrapper works even if invoked while an event loop is already running
    ctx = _rich_context()
    sync_out = render_sandboxed_template(
        "{{ project_key }}:{{ release }}:{{ issues[0].cycle }}",
        ctx,
    )
    assert sync_out == "DOM:2026.12:Sprint 4"


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (Negative Security Invariants)
# ---------------------------------------------------------------------------


async def test_case_2_negative_sec_domain_003_exploit_vectors(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Runaway templates cannot block the event loop or OOM, and foreign project_id is rejected."""
    admin = await make_user("dom3_neg_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("dom3_neg_member", workspace_role="WORKSPACE_MEMBER")
    c_admin = as_principal(admin)
    c_member = as_principal(member)

    # 2a. Event loop non-blocking check + SIGKILL cleanup on runaway CPU template
    ctx = _rich_context()
    runaway_tpl = "{% for i in range(10000) %}{% for j in range(10000) %}{{ i }}{{ j }}{% endfor %}{% endfor %}"

    ticks = 0

    async def heartbeat() -> None:
        nonlocal ticks
        for _ in range(25):
            await asyncio.sleep(0.02)
            ticks += 1

    hb_task = asyncio.create_task(heartbeat())
    try:
        with pytest.raises(TimeoutError, match="Report rendering exceeded timeout"):
            await render_sandboxed_template_async(runaway_tpl, ctx, timeout_seconds=0.35)
    finally:
        await hb_task

    # Event loop kept ticking smoothly while runaway subprocess was executing & killed
    assert ticks >= 10

    # 2b. API POST /reports/preview returns structured 422 REPORT_RENDER_TIMEOUT (never 500 or hang)
    async def fast_timeout_render(template_str: str, context: ReportContext) -> str:
        return await render_sandboxed_template_async(template_str, context, timeout_seconds=0.25)

    monkeypatch.setattr(
        "kanban.api.v1.reports.render_sandboxed_template_async", fast_timeout_render
    )
    r_timeout = await c_member.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"template_markdown": runaway_tpl, "format": "MD"},
    )
    assert r_timeout.status_code == 422, r_timeout.text
    assert r_timeout.json()["code"] == "REPORT_RENDER_TIMEOUT"
    monkeypatch.undo()

    # 2c. Pre-check streaming output overflow + RLIMIT_AS memory bomb rejected cleanly with 422
    stream_bomb = "{% for i in range(400) %}{{ 'X' * 512 }}{% endfor %}"
    with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
        await render_sandboxed_template_async(stream_bomb, ctx, max_output_size=8192)

    oom_bomb = "{{ 'A' * 300000000 }}"
    with pytest.raises(ValueError, match=r"memory cap|limit|Memory"):
        await render_sandboxed_template_async(oom_bomb, ctx, timeout_seconds=3.0)

    r_oom = await c_member.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"template_markdown": oom_bomb, "format": "MD"},
    )
    assert r_oom.status_code == 422, r_oom.text
    assert r_oom.json()["code"] == "REPORT_LIMIT_EXCEEDED"

    # 2d. SSTI payload in POST /reports/preview returns 422 UNSAFE_REPORT_TEMPLATE (never 500)
    r_ssti = await c_member.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"template_markdown": "{{ [].__class__.__mro__ }}", "format": "MD"},
    )
    assert r_ssti.status_code == 422
    assert r_ssti.json()["code"] == "UNSAFE_REPORT_TEMPLATE"

    # 2e. Hostile environment secrets stripped from subprocess env
    monkeypatch.setenv("MASTER_KEK", "super-secret-kek")
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("KB_AUTH_PEPPER", "super-secret-pepper")
    sub_env = _build_sanitized_subprocess_env()
    assert "MASTER_KEK" not in sub_env
    assert "DATABASE_URL" not in sub_env
    assert "KB_AUTH_PEPPER" not in sub_env
    assert sub_env["PYTHONNOUSERSITE"] == "1"

    # 2f. Cross-workspace and nonexistent project_id rejected in create_report_template
    foreign_ws_id = await create_workspace(
        api_env.seed,
        slug=f"foreign-{uuid.uuid4().hex[:8]}",
        name="Foreign WS",
    )
    foreign_proj_id = await create_project(
        api_env.seed,
        foreign_ws_id,
        identifier="FRGN",
        name="Foreign Proj",
        created_by_id=admin.id,
    )
    await api_env.seed.commit()

    before_count = (
        await api_env.seed.execute(
            select(func.count())
            .select_from(ReportTemplate)
            .where(ReportTemplate.workspace_id == api_env.workspace_id)
        )
    ).scalar_one()

    c_admin = as_principal(admin)
    for bad_proj in (str(foreign_proj_id), str(uuid.uuid4())):
        r_cross = await c_admin.post(
            f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
            json={
                "slug": f"cross-ws-{uuid.uuid4().hex[:6]}",
                "name": "Cross WS Template",
                "project_id": bad_proj,
                "template_markdown": "# Hi",
            },
        )
        assert r_cross.status_code == 404, r_cross.text
        assert r_cross.json()["code"] == "NOT_FOUND"

    after_count = (
        await api_env.seed.execute(
            select(func.count())
            .select_from(ReportTemplate)
            .where(ReportTemplate.workspace_id == api_env.workspace_id)
        )
    ).scalar_one()
    assert after_count == before_count

    # 2g. Duplicate slug, missing template ref, bad workspace/project refs, and governance checks
    r_dup_1 = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "slug": "dom3-dup-slug",
            "name": "Dup 1",
            "template_markdown": "# 1",
            "allowed_formats": ["MD"],
        },
    )
    assert r_dup_1.status_code == 201
    r_dup_2 = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={"slug": "dom3-dup-slug", "name": "Dup 2", "template_markdown": "# 2"},
    )
    assert r_dup_2.status_code == 409
    assert r_dup_2.json()["code"] == "SLUG_EXISTS"

    r_missing_ws = await c_admin.get("/api/v1/workspaces/nonexistent-ws-slug/report-templates")
    assert r_missing_ws.status_code == 404

    r_missing_proj = await c_admin.get(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        params={"project_ref": "NO_SUCH_PROJ"},
    )
    assert r_missing_proj.status_code == 404

    r_missing_tpl_get = await c_admin.get(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates/no-such-template",
    )
    assert r_missing_tpl_get.status_code == 404

    r_missing_tpl_body = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"format": "MD"},
    )
    assert r_missing_tpl_body.status_code == 422
    assert r_missing_tpl_body.json()["code"] == "MISSING_TEMPLATE"

    r_bad_fmt_ws = await c_admin.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/generate",
        json={"template_ref": "dom3-dup-slug", "format": "CSV"},
    )
    assert r_bad_fmt_ws.status_code == 422
    assert r_bad_fmt_ws.json()["code"] == "FORMAT_NOT_ALLOWED"

    proj_neg = await create_project(
        api_env.seed,
        api_env.workspace_id,
        identifier="D3NG",
        name="Dom3 Neg Proj",
        created_by_id=admin.id,
    )
    await api_env.seed.commit()
    r_bad_fmt_proj = await c_admin.post(
        f"/api/v1/projects/{proj_neg}/reports/generate",
        json={"template_ref": "dom3-dup-slug", "format": "CSV"},
    )
    assert r_bad_fmt_proj.status_code == 422
    assert r_bad_fmt_proj.json()["code"] == "FORMAT_NOT_ALLOWED"

    # Role governance branches (VIEWER / custom allowed role + system export disabled)
    await api_env.seed.execute(
        text(
            "UPDATE workspace_settings SET report_export_enabled = true, "
            'report_export_allowed_roles = \'["VIEWER", "CUSTOM_AUDITOR"]\'::jsonb '
            "WHERE workspace_id = :ws"
        ),
        {"ws": api_env.workspace_id},
    )
    await api_env.seed.commit()
    c_member = as_principal(member)
    r_viewer_role = await c_member.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"template_markdown": "# OK", "format": "MD"},
    )
    assert r_viewer_role.status_code == 200

    monkeypatch.setattr(
        "kanban.api.v1.reports.get_settings",
        lambda: SimpleNamespace(enable_report_templates=True, enable_issue_export=False),
    )
    r_sys_disabled = await c_member.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={"template_markdown": "# Disabled", "format": "MD"},
    )
    assert r_sys_disabled.status_code == 403
    assert r_sys_disabled.json()["code"] == "REPORT_EXPORT_DISABLED"
    monkeypatch.undo()


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_case_3_mode_compatibility_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Workspace-level templates (project_id=None), server_admin/slug resolution, and guards work."""
    server_admin = await make_user("dom3_srv_admin", workspace_role="SERVER_ADMIN")
    ws_slug_row = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :ws"),
            {"ws": api_env.workspace_id},
        )
    ).scalar_one()
    foreign_ws_id = await create_workspace(
        api_env.seed,
        slug=f"srv-{uuid.uuid4().hex[:8]}",
        name="Server Admin Target WS",
    )
    await api_env.seed.commit()

    c_srv = as_principal(server_admin)
    assert api_env.resolver.principal is not None
    api_env.resolver.principal = dataclasses.replace(
        api_env.resolver.principal,
        is_server_admin=True,
    )

    # Server admin can resolve workspace by slug and foreign workspace UUID cleanly
    r_slug_list = await c_srv.get(f"/api/v1/workspaces/{ws_slug_row}/report-templates")
    assert r_slug_list.status_code == 200
    r_foreign_list = await c_srv.get(f"/api/v1/workspaces/{foreign_ws_id}/report-templates")
    assert r_foreign_list.status_code == 200

    # Workspace-scoped custom template (project_id omitted)
    r_ws_tpl = await c_srv.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/report-templates",
        json={
            "slug": "dom3-ws-wide-tpl",
            "name": "WS Wide Template",
            "template_markdown": "# {{ workspace_name }}\nKey: {{ custom_val | default('ok') }}",
        },
    )
    assert r_ws_tpl.status_code == 201
    assert r_ws_tpl.json()["project_id"] is None

    # HTML preview + workspace generate
    r_html = await c_srv.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
        json={
            "template_ref": "dom3-ws-wide-tpl",
            "format": "HTML",
            "parameters": {"custom_val": "parity"},
        },
    )
    assert r_html.status_code == 200
    assert "parity" in r_html.json()["rendered_content"]

    r_ws_gen = await c_srv.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/generate",
        json={"template_ref": "dom3-ws-wide-tpl", "format": "MD"},
    )
    assert r_ws_gen.status_code == 200
    assert b"Key: ok" in r_ws_gen.content

    # _hidden parameter stripped, workspace_name override blocked
    ctx = _rich_context()
    rendered = await render_sandboxed_template_async(
        "{{ workspace_name }}|{{ _hidden | default('blocked') }}",
        ctx,
    )
    assert rendered == "SecWorkspace|blocked"


# ---------------------------------------------------------------------------
# Test Case 4: Boundary, Resource Limits & Worker Unit Edge Cases
# ---------------------------------------------------------------------------


async def test_case_4_boundary_and_worker_edge_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boundary caps, _run_subprocess_worker exit paths, and _raise_worker_failure handle all edges."""
    ctx = _rich_context()

    # 4a. Exact template size, exact output size, and HardenedSandboxedEnvironment edge paths
    exact_tpl = "A" * 64
    assert (
        await render_sandboxed_template_async(
            exact_tpl, ctx, max_template_size=64, max_output_size=64
        )
        == exact_tpl
    )
    with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
        await render_sandboxed_template_async("A" * 65, ctx, max_template_size=64)
    with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
        await render_sandboxed_template_async("A" * 65, ctx, max_output_size=64)

    env = create_sandboxed_environment()
    assert callable(env.getattr("abc", "upper"))
    assert env.is_safe_attribute(int, "real", 1) is False
    assert env.is_safe_attribute(lambda: None, "x", 1) is False
    assert env.is_safe_attribute(SimpleNamespace(x=1), "x", 1) is True
    assert env.is_safe_callable(int) is False
    assert env.is_safe_callable(str.upper) is True
    assert env.getitem({"a": 1}, "a") == 1
    with pytest.raises(SecurityError, match="forbidden"):
        env.getitem({"a": 1}, "__class__")

    # 4b. Unserializable context failure + _deserialize_context reconstruction
    ctx_deser = _deserialize_context(
        {
            "workspace_name": "W",
            "project_name": None,
            "project_key": None,
            "issues": [
                {
                    "id": "1",
                    "key": "K-1",
                    "sequence_number": 1,
                    "summary": "S",
                    "due_date": None,
                    "cycle": None,
                }
            ],
            "stats": {"total_issues": 1, "state_counts": {"Backlog": 1}},
            "parameters": {"k": "v"},
        }
    )
    assert ctx_deser.stats is not None
    assert ctx_deser.stats.state_counts == {"Backlog": 1}

    monkeypatch.setattr(
        "kanban.reports.sandbox.json.dumps",
        lambda *_a, **_kw: (_ for _ in ()).throw(TypeError("bad-json")),
    )
    with pytest.raises(ValueError, match="Report context serialization failed"):
        await render_sandboxed_template_async("Hi", ctx)
    monkeypatch.undo()

    # 4c. Direct _run_subprocess_worker execution (flush threshold, apply_limits=True mocked, MemoryError)
    def run_worker(payload_text: str, *, apply_limits: bool = False) -> tuple[int, bytes, bytes]:
        stdin = io.BytesIO(payload_text.encode("utf-8"))
        stdout = io.BytesIO()
        stderr = io.BytesIO()
        rc = _run_subprocess_worker(stdin, stdout, stderr, apply_limits=apply_limits)
        return rc, stdout.getvalue(), stderr.getvalue()

    recorded_limits: list[tuple[int, int, int]] = []

    def fake_getrlimit(res_id: int) -> tuple[int, int]:
        return (
            (1024, 1024)
            if res_id == resource.RLIMIT_NOFILE
            else (resource.RLIM_INFINITY, resource.RLIM_INFINITY)
        )

    def fake_setrlimit(res_id: int, limits: tuple[int, int]) -> None:
        recorded_limits.append((res_id, limits[0], limits[1]))

    monkeypatch.setattr(resource, "getrlimit", fake_getrlimit)
    monkeypatch.setattr(resource, "setrlimit", fake_setrlimit)

    rc_ok, out_ok, _ = run_worker(
        '{"template_str":"Hi {{ workspace_name }}:{{ k }}:{{ \'Z\' * 70000 }}","max_output_size":200000,'
        '"context":{"workspace_name":"X","issues":[],"parameters":{"k":"v","workspace_name":"bad","_priv":"no"}}}',
        apply_limits=True,
    )
    assert rc_ok == 0
    assert out_ok.startswith(b"Hi X:v:ZZZZ")
    assert len(recorded_limits) == 5
    _apply_posix_rlimit("RLIMIT_NOFILE", 32)
    _set_sandbox_rlimits()

    # Fail-closed check: OSError from setrlimit raises RuntimeError and worker exits non-zero
    def failing_setrlimit(res_id: int, limits: tuple[int, int]) -> None:
        recorded_limits.append((res_id, limits[0], limits[1]))
        if res_id == resource.RLIMIT_CORE:
            err_msg = "simulated-limit-error"
            raise OSError(err_msg)

    monkeypatch.setattr(resource, "setrlimit", failing_setrlimit)
    with pytest.raises(RuntimeError, match="Failed to enforce sandbox resource limit RLIMIT_CORE"):
        _apply_posix_rlimit("RLIMIT_CORE", 0)
    rc_lim_fail, _, err_lim_fail = run_worker(
        '{"template_str":"Hi","max_output_size":100,"context":{"issues":[]}}',
        apply_limits=True,
    )
    assert rc_lim_fail == 4
    assert b"RuntimeError" in err_lim_fail
    monkeypatch.undo()

    rc_sec, _, err_sec = run_worker(
        '{"template_str":"{{ [].__class__ }}","max_output_size":100,"context":{"issues":[]}}'
    )
    assert rc_sec == 2
    assert b"SecurityError" in err_sec

    rc_syn, _, err_syn = run_worker(
        '{"template_str":"{{ unclosed","max_output_size":100,"context":{"issues":[]}}'
    )
    assert rc_syn == 2
    assert b"Template rendering error" in err_syn

    rc_ovf, _, err_ovf = run_worker(
        '{"template_str":"{{ \'A\' * 20 }}","max_output_size":5,"context":{"issues":[]}}'
    )
    assert rc_ovf == 2
    assert b"exceeds maximum allowed cap" in err_ovf

    rc_bad_json, _, err_bad_json = run_worker("not-json")
    assert rc_bad_json == 2
    assert b"ValueError" in err_bad_json

    rc_missing_key, _, err_missing_key = run_worker("{}")
    assert rc_missing_key == 2
    assert b"RuntimeError" in err_missing_key

    monkeypatch.setattr(
        "kanban.reports.sandbox._stream_template_to_stdout",
        lambda *_a, **_kw: (_ for _ in ()).throw(MemoryError("oom")),
    )
    rc_mem, _, err_mem = run_worker(
        '{"template_str":"Hi","max_output_size":100,"context":{"issues":[]}}'
    )
    assert rc_mem == 3
    assert b"MemoryError" in err_mem
    monkeypatch.undo()

    # 4d. _read_stream_capped None + overflow callback + parent overflow guard
    assert await _read_stream_capped(None, 100) == (b"", False)
    reader = asyncio.StreamReader()
    reader.feed_data(b"0123456789ABCDEF")
    reader.feed_eof()
    exceeded_calls: list[bool] = []
    data, was_exceeded = await _read_stream_capped(
        reader, 10, on_exceed=lambda: exceeded_calls.append(True)
    )
    assert len(data) == 10
    assert was_exceeded is True
    assert exceeded_calls == [True]

    fake_stdout = asyncio.StreamReader()
    fake_stdout.feed_data(b"OVERFLOW_PAYLOAD_DATA")
    fake_stdout.feed_eof()
    fake_stderr = asyncio.StreamReader()
    fake_stderr.feed_eof()

    class _FakeProc:
        stdin = None
        stdout = fake_stdout
        stderr = fake_stderr
        returncode = 0
        pid = 999999

        def kill(self) -> None:
            return None

        async def wait(self) -> int:
            return 0

    async def _fake_exec(*_args: object, **_kwargs: object) -> _FakeProc:
        return _FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
    with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
        await render_sandboxed_template_async("Hi", ctx, max_output_size=8)
    monkeypatch.undo()

    # 4e. _raise_worker_failure covers structured errors, malformed JSON, negative signal, and raw fallback
    with pytest.raises(SecurityError, match="blocked"):
        _raise_worker_failure(
            b'KANBAN_SANDBOX_ERROR:{"error_type":"SecurityError","detail":"blocked"}\n', 2
        )
    with pytest.raises(ValueError, match="oob"):
        _raise_worker_failure(
            b'KANBAN_SANDBOX_ERROR:{"error_type":"ValueError","detail":"oob"}\n', 2
        )
    with pytest.raises(ValueError, match="signal 9"):
        _raise_worker_failure(b"", -9)
    with pytest.raises(ValueError, match="failed with exit status 1") as raw_exc:
        _raise_worker_failure(b"raw failure /home/secret/path", 1)
    assert "raw failure" not in str(raw_exc.value)
    assert "/home/secret/path" not in str(raw_exc.value)
    with pytest.raises(ValueError, match="failed with exit status 2") as bad_json_exc:
        _raise_worker_failure(b"KANBAN_SANDBOX_ERROR:{not-json\n", 2)
    assert "not-json" not in str(bad_json_exc.value)
    with pytest.raises(ValueError, match="failed with exit status 2"):
        _raise_worker_failure(b"", 2)

    # 4f. _kill_process_group handles already-exited process safely
    fake_done = SimpleNamespace(returncode=0, pid=os.getpid(), kill=lambda: None)
    _kill_process_group(fake_done)  # type: ignore[arg-type]
