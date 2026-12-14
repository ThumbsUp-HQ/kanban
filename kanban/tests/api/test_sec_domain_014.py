# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
r"""Security regression and non-regression tests for KAN-669 (SEC-DOMAIN-014, CWE-1236).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - Benign CSV/XLSX reports, CSV issue export/import round-trip, and >=12-char AES-ZIP
     report generation via both workspace and project endpoints.
2. Exploit / Bypass Closure (SEC-DOMAIN-014 Negative Security Invariant):
   - Leading whitespace (' ', '\t', '\r', '\n', '\x0b', '\x0c') and multiline payloads
     after CR/LF before formula triggers ('=', '+', '-', '@', '\t', '\r') neutralized in
     both neutralize_formula (kanban.reports.renderers) and sanitize_cell_for_export
     (kanban.csv.issue_csv).
   - ReportContext.workspace_name (and generated_at) neutralized in render_xlsx Sheet 1.
   - ReportGenerateRequest rejects zip_password of length 1..11 (including 4..11) with
     422 validation error and accepts length >= 12.
   - KAN-637 process_issue_import cross-project key prefix rejection remains 100% intact.
3. Environment & Mode Compatibility Parity:
   - Neutralization parity between render_csv, render_xlsx, export_issues_to_csv, and
     ASGI workspace/project /reports/generate and /issues/export under kanban_app FORCE RLS.
4. Resource, Concurrency & Boundary Limits:
   - SAVEPOINT-isolated kanban_app FORCE RLS verification, zip_password boundary lengths
     (11 vs 12 vs 128 vs 129), whitespace-only/empty/1000-line inputs, and >=95%
     coverage across touched modules.
"""

from __future__ import annotations

import base64
import csv
import io
import os
import uuid
import zipfile
from typing import TYPE_CHECKING
from unittest.mock import patch

import defusedxml.ElementTree as DefusedET
import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from database.models import Project
from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.v1.schemas.reports import ReportGenerateRequest
from kanban.content.normalize import ContentNormalizeError
from kanban.csv.issue_csv import (
    desanitize_cell_from_import,
    export_issues_to_csv,
    generate_issue_import_template,
    parse_issues_from_csv,
    process_issue_import,
    sanitize_cell_for_export,
    validate_no_surrogates,
)
from kanban.reports.renderers import (
    neutralize_formula,
    render_csv,
    render_docx,
    render_html,
    render_markdown,
    render_odt,
    render_pdf,
    render_report_bundle,
    render_xlsx,
)
from kanban.reports.sandbox import ReportContext, ReportIssueRow
from kanban.reports.zip_packaging import read_aes256_zip

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

_XML_NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure valid test key material is configured for ASGI/session tests."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "sec14-kid-1")


def _sample_context(
    *,
    workspace_name: str = "Acme Engineering",
    generated_at: str = "2026-12-13 18:00 UTC",
    issues: list[ReportIssueRow] | None = None,
) -> ReportContext:
    default_issues = [
        ReportIssueRow(
            id=str(uuid.uuid4()),
            key="SEC-1",
            sequence_number=1,
            summary="Harden CSV formula sanitizer",
            description_markdown="Verify CWE-1236 neutralization.",
            state="In Progress",
            priority="High",
            assignees=("alice", "bob"),
            created_date="2026-12-13",
            due_date="2026-12-20",
            labels=("security", "csv"),
            cycle="Sprint 14",
            modules=("Reports",),
        )
    ]
    return ReportContext(
        workspace_name=workspace_name,
        project_name="Security",
        project_key="SEC",
        generated_at=generated_at,
        generated_by="sec-tester",
        mission="Deliver secure software",
        boilerplate="Confidential internal report",
        executive_summary="All milestones on track",
        appendix="No exceptions noted",
        issues=default_issues if issues is None else issues,
    )


def _extract_xlsx_cells(xlsx_bytes: bytes, sheet_path: str) -> list[str]:
    """Parse an XLSX worksheet with defusedxml and return all inline string cell values."""
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
        xml_bytes = zf.read(sheet_path)
    root = DefusedET.fromstring(xml_bytes)
    return [node.text or "" for node in root.findall(".//main:t", _XML_NS)]


def _assert_xlsx_bypass_closed() -> None:
    """Verify render_xlsx neutralizes workspace_name, generated_at, and report body cells."""
    for ws_payload in ("=CMD()", " =CMD()", '\n=HYPERLINK("http://evil","x")', "ws\r\n+1"):
        malicious_ctx = ReportContext(
            workspace_name=ws_payload,
            project_name="Security",
            project_key="SEC",
            generated_at="2026\n=CMD()",
            generated_by="sec-tester",
            mission=" =1+1",
            boilerplate="\t+cmd",
            executive_summary="ok\n=SUM(1,2)",
            appendix="note\r-5",
            issues=[
                ReportIssueRow(
                    id=str(uuid.uuid4()),
                    key="SEC-2",
                    sequence_number=2,
                    summary=" =CMD()",
                    description_markdown="",
                    state="Open",
                    priority="High",
                    assignees=(" =evil",),
                    created_date="2026-12-13",
                )
            ],
        )
        xlsx_bytes = render_xlsx("# X", malicious_ctx)
        sh1_cells = _extract_xlsx_cells(xlsx_bytes, "xl/worksheets/sheet1.xml")
        sh2_cells = _extract_xlsx_cells(xlsx_bytes, "xl/worksheets/sheet2.xml")
        sh3_cells = _extract_xlsx_cells(xlsx_bytes, "xl/worksheets/sheet3.xml")
        expected_ws = f"'{ws_payload.replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10))}"
        assert expected_ws in sh1_cells
        assert "'Date: 2026\n=CMD()" in sh1_cells
        assert "' =1+1" in sh1_cells
        assert "'\t+cmd" in sh1_cells
        assert "'ok\n=SUM(1,2)" in sh1_cells
        assert "' =CMD()" in sh2_cells
        assert "' =evil" in sh2_cells
        assert "'note\n-5" in sh3_cells


async def _assert_api_bypass_vectors(
    client: httpx.AsyncClient,
    workspace_id: uuid.UUID,
    proj_a_id: uuid.UUID,
) -> None:
    """Verify ASGI XLSX/CSV exports neutralize formulas and reject 4..11-char zip_password."""
    r_xlsx = await client.post(
        f"/api/v1/workspaces/{workspace_id}/reports/generate",
        json={"template_ref": "security-assessment-report", "format": "XLSX"},
    )
    assert r_xlsx.status_code == 200, r_xlsx.text
    sh1_api = _extract_xlsx_cells(r_xlsx.content, "xl/worksheets/sheet1.xml")
    sh2_api = _extract_xlsx_cells(r_xlsx.content, "xl/worksheets/sheet2.xml")
    assert "' =CMD()" in sh1_api
    assert '\' =HYPERLINK("http://evil","bad")' in sh2_api
    assert "'line1\n=CMD()" in sh2_api

    r_csv_exp = await client.post(
        "/api/v1/projects/SEC14B/issues/export",
        json={"format": "csv"},
    )
    assert r_csv_exp.status_code == 200, r_csv_exp.text
    exported_rows = list(csv.DictReader(io.StringIO(r_csv_exp.text)))
    summaries = {r["summary"] for r in exported_rows}
    assert '\' =HYPERLINK("http://evil","bad")' in summaries
    assert "'line1\n=CMD()" in summaries

    for bad_len in (4, 8, 11):
        r_ws_422 = await client.post(
            f"/api/v1/workspaces/{workspace_id}/reports/generate",
            json={
                "template_ref": "security-assessment-report",
                "format": "CSV",
                "zip_password": "x" * bad_len,
            },
        )
        assert r_ws_422.status_code == 422
        r_proj_422 = await client.post(
            f"/api/v1/projects/{proj_a_id}/reports/generate",
            json={
                "template_ref": "security-assessment-report",
                "format": "CSV",
                "zip_password": "y" * bad_len,
            },
        )
        assert r_proj_422.status_code == 422


def _assert_boundary_helpers_and_renderers() -> None:
    """Exercise zip_password boundaries, formula edge strings, and remaining renderer branches."""
    valid_12 = "a" * 12
    valid_128 = "a" * 128
    assert ReportGenerateRequest(template_ref="t", zip_password=None).zip_password is None
    assert (
        len(ReportGenerateRequest(template_ref="t", zip_password=valid_12).zip_password or "") == 12
    )
    assert (
        len(ReportGenerateRequest(template_ref="t", zip_password=valid_128).zip_password or "")
        == 128
    )
    for bad_pw in ("", "a" * 11, "a" * 129):
        with pytest.raises(ValidationError):
            ReportGenerateRequest(template_ref="t", zip_password=bad_pw)

    assert neutralize_formula("") == ""
    assert neutralize_formula("   ") == "   "
    assert neutralize_formula("\n\n") == "\n\n"
    assert sanitize_cell_for_export("") == ""
    assert sanitize_cell_for_export("   ") == "   "
    assert desanitize_cell_from_import("'") == "'"
    assert desanitize_cell_from_import("'safe") == "'safe"
    with pytest.raises(ContentNormalizeError, match="INVALID_UTF8_SURROGATE"):
        validate_no_surrogates("bad\ud800text")

    huge_payload = ("safe line\n" * 999) + " =CMD()"
    assert neutralize_formula(huge_payload) == f"'{huge_payload}"
    assert sanitize_cell_for_export(huge_payload) == f"'{huge_payload}"

    with pytest.raises(ValueError, match="Unsupported report export format"):
        render_report_bundle("invalid", "", _sample_context())  # type: ignore[arg-type]

    with (
        patch("kanban.reports.renderers._execute_subprocess", return_value={"status": "error"}),
        pytest.raises(ValueError, match="Generated PDF failed security validation"),
    ):
        render_pdf("# Title", _sample_context())

    ctx_clean = _sample_context()
    assert b"# Title" in render_markdown("# Title   \n", ctx_clean)
    assert b"<strong>ok</strong>" in render_html("**ok**", ctx_clean)
    assert len(render_docx("# H1\n## H2\n### H3\nText\n", ctx_clean)) > 0
    assert len(render_odt("# H1\n## H2\n### H3\nText\n", ctx_clean)) > 0


# ---------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_sec_domain_014_case1_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Benign CSV/XLSX reports, CSV export/import, and >=12-char AES-ZIP exports work."""
    benign_values = [
        "Normal Text",
        "12345",
        "Release v2.0.0 - Q4",
        "Line 1\nLine 2\nLine 3",
        "## Objective\nConfigure OIDC PKCE flow cleanly.",
        "   indented benign text",
    ]
    for val in benign_values:
        assert neutralize_formula(val) == val
        assert sanitize_cell_for_export(val) == val
        assert desanitize_cell_from_import(val) == val

    assert neutralize_formula(None) == ""
    assert sanitize_cell_for_export(None) == ""
    assert sanitize_cell_for_export(["alice", "bob"]) == "alice; bob"
    assert sanitize_cell_for_export(("sec", "api")) == "sec; api"

    ctx = _sample_context()
    csv_bytes = render_csv(ctx)
    assert csv_bytes.startswith(b"\xef\xbb\xbf")
    csv_text = csv_bytes.decode("utf-8-sig")
    assert "SEC-1,Harden CSV formula sanitizer,In Progress,High" in csv_text

    custom_csv = render_csv(
        ctx,
        [
            {"header": "Key", "expr": "issue.key"},
            {"header": "Seq", "expr": "issue.sequence_number"},
            {"header": "Summary", "expr": "issue.summary"},
            {"header": "State", "expr": "issue.state"},
            {"header": "Priority", "expr": "issue.priority"},
            {"header": "Created", "expr": "issue.created_date"},
            {"header": "Due", "expr": "issue.due_date"},
            {"header": "Assignees", "expr": "issue.assignees"},
            {"header": "Labels", "expr": "issue.labels"},
            {"header": "Cycle", "expr": "issue.cycle"},
            {"header": "Modules", "expr": "issue.modules"},
            {"header": "Static", "default": "OK"},
            {"header": "Unknown", "expr": "issue.nonexistent"},
        ],
    ).decode("utf-8-sig")
    assert "SEC-1,1,Harden CSV formula sanitizer" in custom_csv
    assert "Sprint 14,Reports,OK," in custom_csv

    xlsx_bytes = render_xlsx("# Report", ctx)
    assert "Acme Engineering" in _extract_xlsx_cells(xlsx_bytes, "xl/worksheets/sheet1.xml")
    assert "Date: 2026-12-13 18:00 UTC" in _extract_xlsx_cells(
        xlsx_bytes, "xl/worksheets/sheet1.xml"
    )
    assert "SEC-1" in _extract_xlsx_cells(xlsx_bytes, "xl/worksheets/sheet2.xml")
    assert "No exceptions noted" in _extract_xlsx_cells(xlsx_bytes, "xl/worksheets/sheet3.xml")

    for fmt in ("md", "html", "csv", "xlsx", "docx", "odt", "pdf"):
        bundle_bytes, _mime, ext = render_report_bundle(
            fmt,
            "# Heading\n## Sub\n### Detail\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\nBody text.",
            ctx,
        )
        assert ext == fmt
        assert len(bundle_bytes) > 0

    tmpl = generate_issue_import_template("SEC")
    assert "SEC-1" in tmpl
    exported_csv = export_issues_to_csv(
        [
            {
                "key": "SEC-1",
                "project_key": "SEC",
                "summary": "Benign issue",
                "description_markdown": "Details",
                "state": "Todo",
                "priority": "high",
                "assignees": ["alice"],
                "labels": ["sec"],
                "cycle": "Sprint 14",
                "modules": ["Reports"],
                "created_at": "2026-12-13T00:00:00Z",
                "updated_at": "2026-12-13T00:00:00Z",
            }
        ]
    )
    parsed = parse_issues_from_csv(exported_csv.encode("utf-8"))
    assert len(parsed) == 1
    assert parsed[0]["summary"] == "Benign issue"

    pwd = "TwelveChar12"
    req_12 = ReportGenerateRequest(
        template_ref="security-assessment-report",
        format="XLSX",
        zip_password=pwd,
    )
    assert req_12.zip_password == pwd

    admin = await make_user("sec14_pos_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SEC14A", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    assert (
        await client.post("/api/v1/projects/SEC14A/issues", json={"summary": "Normal report item"})
    ).status_code == 201

    res_csv = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/generate",
        json={"template_ref": "security-assessment-report", "format": "CSV"},
    )
    assert res_csv.status_code == 200, res_csv.text
    assert "Normal report item" in res_csv.text

    res_zip = await client.post(
        f"/api/v1/projects/{proj_id}/reports/generate",
        json={
            "template_ref": "security-assessment-report",
            "format": "XLSX",
            "zip_password": pwd,
        },
    )
    assert res_zip.status_code == 200, res_zip.text
    assert res_zip.headers["content-type"] == "application/zip"
    unpacked = read_aes256_zip(res_zip.content, pwd)
    xlsx_name = next(name for name in unpacked if name.endswith(".xlsx"))
    assert "Workspace" in _extract_xlsx_cells(unpacked[xlsx_name], "xl/worksheets/sheet1.xml")


# ---------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-DOMAIN-014 Negative Security Invariant)
# ---------------------------------------------------------------------------


async def test_sec_domain_014_case2_formula_bypass_and_zip_policy_closure(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Close leading-whitespace/multiline formula bypasses, XLSX workspace_name, and <12 ZIP pwd."""
    bypass_payloads = [
        "=CMD()",
        " =CMD()",
        "  +1+1",
        "\t+cmd",
        "\t=cmd|'/C calc'!A0",
        "\r=1+1",
        "\n=1+1",
        "\r\n=1+1",
        "\x0b=1+1",
        "\x0c@SUM(A1:A10)",
        "   \t\r\n\x0b\x0c-5+5",
        'line1\n=HYPERLINK("http://evil.example","click")',
        "line1\r=1+1",
        "line1\r\n =CMD()",
        "line1\n\t+cmd",
        "line1\n\x0b-1",
        "line1\n\x0c@SUM(A1:A2)",
    ]

    for payload in bypass_payloads:
        r_rep = neutralize_formula(payload)
        r_csv = sanitize_cell_for_export(payload)
        assert r_rep == f"'{payload}", f"neutralize_formula failed for {payload!r}: {r_rep!r}"
        assert r_csv == f"'{payload}", f"sanitize_cell_for_export failed for {payload!r}: {r_csv!r}"
        assert desanitize_cell_from_import(r_csv) == payload

    assert sanitize_cell_for_export(["ok\n=CMD()", "b"]) == "'ok\n=CMD(); b"

    _assert_xlsx_bypass_closed()

    for bad_len in range(1, 12):
        with pytest.raises(ValidationError):
            ReportGenerateRequest(
                template_ref="security-assessment-report",
                format="CSV",
                zip_password="A" * bad_len,
            )

    admin = await make_user("sec14_neg_adm", workspace_role="WORKSPACE_ADMIN")
    proj_a_id = await make_project("SEC14B", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    await make_project("SEC14C", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    await api_env.seed.execute(
        text("UPDATE workspaces SET name = :name WHERE id = :ws"),
        {"name": " =CMD()", "ws": api_env.workspace_id},
    )
    await api_env.seed.commit()

    r_i1 = await client.post("/api/v1/projects/SEC14B/issues", json={"summary": "Placeholder 1"})
    assert r_i1.status_code == 201
    r_i2 = await client.post("/api/v1/projects/SEC14B/issues", json={"summary": "Placeholder 2"})
    assert r_i2.status_code == 201
    await api_env.seed.execute(
        text("UPDATE issues SET summary = :s WHERE id = :id"),
        {"s": ' =HYPERLINK("http://evil","bad")', "id": uuid.UUID(r_i1.json()["id"])},
    )
    await api_env.seed.execute(
        text("UPDATE issues SET summary = :s WHERE id = :id"),
        {"s": "line1\n=CMD()", "id": uuid.UUID(r_i2.json()["id"])},
    )
    await api_env.seed.commit()

    await _assert_api_bypass_vectors(client, api_env.workspace_id, proj_a_id)

    # Confirm KAN-637 process_issue_import cross-project prefix rejection remains intact
    proj_a = (
        await api_env.seed.execute(select(Project).where(Project.id == proj_a_id))
    ).scalar_one()
    caller = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
    )
    imp_rep = await process_issue_import(
        api_env.seed,
        caller,
        proj_a,
        [{"key": "SEC14C-1", "summary": "Cross project attempt"}],
        dry_run=False,
    )
    assert imp_rep.error_count == 1
    assert imp_rep.errors[0].column == "key"
    assert imp_rep.creates_count == 0
    assert imp_rep.updates_count == 0


# ---------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_sec_domain_014_case3_mode_compatibility_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify parity across renderers, issue_csv, and workspace/project report endpoints."""
    matrix = [
        " =SUM(1,2)",
        "\t-cmd",
        "\r+cmd",
        "\n@SUM(A1)",
        "\x0b=1+1",
        "\x0c+2+2",
        "alpha\nbeta\n =CMD()",
        "alpha\r\n\t@eval",
    ]
    for sample in matrix:
        assert neutralize_formula(sample) == sanitize_cell_for_export(sample)

    ctx = _sample_context(
        workspace_name="\n=CMD()",
        issues=[
            ReportIssueRow(
                id=str(uuid.uuid4()),
                key="PAR-1",
                sequence_number=1,
                summary=" =1+1",
                description_markdown="desc",
                state="Todo",
                priority="Low",
                assignees=("\t+evil",),
                created_date="2026-12-13",
            )
        ],
    )
    bundle_csv, mime_csv, ext_csv = render_report_bundle("csv", "", ctx)
    assert mime_csv == "text/csv; charset=utf-8"
    assert ext_csv == "csv"
    assert bundle_csv == render_csv(ctx)
    assert b"' =1+1" in bundle_csv
    assert b"'\t+evil" in bundle_csv

    bundle_xlsx, mime_xlsx, ext_xlsx = render_report_bundle("xlsx", "", ctx)
    assert ext_xlsx == "xlsx"
    assert "spreadsheetml.sheet" in mime_xlsx
    assert "'\n=CMD()" in _extract_xlsx_cells(bundle_xlsx, "xl/worksheets/sheet1.xml")
    assert "' =1+1" in _extract_xlsx_cells(bundle_xlsx, "xl/worksheets/sheet2.xml")

    admin = await make_user("sec14_par_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("PAR14", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)
    created_par = await client.post(
        "/api/v1/projects/PAR14/issues", json={"summary": "Placeholder"}
    )
    assert created_par.status_code == 201
    par_issue_id = uuid.UUID(created_par.json()["id"])
    await api_env.seed.execute(
        text("UPDATE issues SET summary = :s WHERE id = :id"),
        {"s": " =CMD()", "id": par_issue_id},
    )
    await api_env.seed.commit()

    pw = "ParitySecret12!"
    for url in (
        f"/api/v1/workspaces/{api_env.workspace_id}/reports/generate",
        f"/api/v1/projects/{proj_id}/reports/generate",
    ):
        resp = await client.post(
            url,
            json={
                "template_ref": "security-assessment-report",
                "format": "CSV",
                "zip_password": pw,
            },
        )
        assert resp.status_code == 200, resp.text
        files = read_aes256_zip(resp.content, pw)
        csv_payload = next(iter(files.values())).decode("utf-8-sig")
        assert "' =CMD()" in csv_payload


# ---------------------------------------------------------------------------
# Case 4: Resource, Concurrency & Boundary Limits (SAVEPOINT FORCE RLS)
# ---------------------------------------------------------------------------


async def test_sec_domain_014_case4_savepoint_force_rls_and_boundaries(
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify SAVEPOINT-isolated kanban_app FORCE RLS and boundary inputs."""
    admin = await make_user("sec14_bnd_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("BND14", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    assert (
        await client.post(
            "/api/v1/projects/BND14/issues",
            json={"summary": "\n=CMD()", "description_markdown": "ok"},
        )
    ).status_code == 201

    _assert_boundary_helpers_and_renderers()

    db_name = pg_worker_db.url.database or "kanban_test_master"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    try:
        rls_factory = RLSSessionFactory(app_engine)
        rls_ctx = RLSContext(
            principal_id=admin.id,
            workspace_id=admin.workspace_id,
            token_scopes=("session",),
            aal_level=1,
        )
        caller = PrincipalContext(
            principal_id=admin.id,
            workspace_id=admin.workspace_id,
            token_scopes=("session",),
        )
        async with rls_factory.session(rls_ctx) as rls_session:
            role_row = (await rls_session.execute(text("SELECT CURRENT_USER"))).scalar_one()
            assert role_row == "kanban_app"

            force_rls = (
                await rls_session.execute(
                    text(
                        "SELECT relforcerowsecurity FROM pg_class "
                        "WHERE relname = 'issues' AND relnamespace = 'public'::regnamespace"
                    )
                )
            ).scalar_one()
            assert force_rls is True

            proj = (
                await rls_session.execute(select(Project).where(Project.id == proj_id))
            ).scalar_one()
            sp = await rls_session.begin_nested()
            try:
                imp_res = await process_issue_import(
                    rls_session,
                    caller,
                    proj,
                    [
                        {
                            "summary": "RLS Imported Issue",
                            "description_markdown": "Safe markdown",
                            "state": "Todo",
                            "priority": "high",
                            "start_date": "2026-12-01",
                            "due_date": "2026-12-15",
                        }
                    ],
                    dry_run=False,
                )
                assert imp_res.creates_count == 1
                assert imp_res.error_count == 0

                err_res = await process_issue_import(
                    rls_session,
                    caller,
                    proj,
                    [
                        {"summary": "Bad desc", "description_markdown": "x\ud800y"},
                        {"summary": "Bad state", "state": "NoSuchState"},
                        {"summary": "Bad prio", "priority": "no-such-prio"},
                        {"summary": "Bad start", "start_date": "not-a-date"},
                        {"summary": "Bad due", "due_date": "not-a-date"},
                        {
                            "summary": "Inverted dates",
                            "start_date": "2026-12-20",
                            "due_date": "2026-12-01",
                        },
                    ],
                    dry_run=True,
                )
                assert err_res.error_count == 6
            finally:
                await sp.rollback()
    finally:
        await app_engine.dispose()
