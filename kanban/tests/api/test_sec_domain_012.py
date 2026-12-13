# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-637 (SEC-DOMAIN-012).

Covers:
1. Authorized Happy-Path Non-Regression (Positive): CSV import create/update within the
   target project (passing str(existing_issue.id) to update_issue), project/workspace CSV
   and encrypted ZIP exports, filter sorting, assignees/labels/modules hydration, and
   import-template endpoints.
2. Exploit / Bypass Closure (SEC-DOMAIN-012, CWE-639):
   - Cross-project CSV import update (importing PROJB-1 into PROJA) fails with a row error
     on column 'key', performs atomic savepoint rollback, and leaves both PROJB-1 and
     PROJA-1 untouched.
   - Workspace CSV export with req.issue_ids=['PROJA-1'] returns only PROJA-1 and never
     leaks PROJB-1 (even when both have sequence_id=1).
   - Workspace CSV export supports exact Issue.id UUID filtering, rejects non-member /
     unbound / credential-bounded workspace access with uniform 404 WORKSPACE_NOT_FOUND,
     and uses resolved ws_id rather than caller.workspace_id.
3. Environment & Mode Compatibility Parity: standalone and production ASGI parity under
   kanban_app FORCE RLS across import prefix enforcement and workspace export filtering.
4. Resource, Concurrency & Boundary Limits: SAVEPOINT-isolated kanban_app FORCE RLS session
   verification, invalid/overflowing key & issue_ids bounds, upload byte/row ceilings,
   ZIP/UTF-8 error branches, and >=95% statement+branch coverage on touched modules.
"""

from __future__ import annotations

import base64
import csv
import io
import os
import uuid
from typing import TYPE_CHECKING, Literal
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from database.models import Issue, Project
from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1 import issue_csv as issue_csv_api
from kanban.api.v1.issue_csv import IssueExportRequest, _execute_export_query
from kanban.app import create_app
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.csv import issue_csv as issue_csv_mod
from kanban.csv.aes_zip import create_winzip_aes256_zip, extract_winzip_aes256_zip
from kanban.security.boundary import CredentialBoundary
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.services import issues as issue_svc
from kanban.settings import Settings, get_settings
from kanban.tests.security.helpers import rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from kanban.api.v1.schemas.issues import IssuePatch, IssueResponse
    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure valid test key material is configured for ASGI/session tests."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "sec12-kid-1")


def _parse_csv_rows(csv_text: str) -> list[dict[str, str]]:
    """Parse CSV text into dictionary rows."""
    return list(csv.DictReader(io.StringIO(csv_text)))


async def _seed_foreign_workspace(
    session: AsyncSession,
    *,
    slug_prefix: str = "sec12ws",
) -> tuple[uuid.UUID, str, uuid.UUID]:
    """Create an isolated secondary workspace and admin user."""
    ws_id = uuid.uuid4()
    slug = f"{slug_prefix}-{ws_id.hex[:8]}"
    user_id = uuid.uuid4()
    await session.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
        {"id": ws_id, "slug": slug, "name": f"Workspace {slug}"},
    )
    await session.execute(
        text(
            "SELECT register_object("
            "  'user'::object_kind, :ws_id, NULL, :ckey, 'Sec12 Foreign User', :u_id, :u_id"
            ")"
        ),
        {"ws_id": ws_id, "ckey": f"usr-{user_id.hex[:10]}", "u_id": user_id},
    )
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws_id, 'Sec12 Foreign User', 'ACTIVE')"
        ),
        {"id": user_id, "ws_id": ws_id},
    )
    await session.execute(
        text(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES (:id, 'user', 'USER', :ws_id, :email)"
        ),
        {"id": user_id, "ws_id": ws_id, "email": f"{slug}@example.com"},
    )
    await session.execute(
        text(
            "INSERT INTO role_bindings "
            "(id, workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:id, :ws_id, :p_id, 'WORKSPACE_ADMIN', 'workspace', NULL)"
        ),
        {"id": uuid.uuid4(), "ws_id": ws_id, "p_id": user_id},
    )
    await rebuild_era(session, ws_id)
    await session.commit()
    return ws_id, slug, user_id


async def _seed_project_metadata(
    api_env: ApiEnv,
    proj_id: uuid.UUID,
    user: SeededUser,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Create a label, cycle, and module in proj_id and return their UUIDs."""
    label_id = uuid.uuid4()
    cycle_id = uuid.uuid4()
    module_id = uuid.uuid4()

    await api_env.seed.execute(
        text(
            "INSERT INTO project_labels (id, workspace_id, project_id, name, color_hex) "
            "VALUES (:id, :ws, :proj, 'sec12-label', '#123456')"
        ),
        {"id": label_id, "ws": api_env.workspace_id, "proj": proj_id},
    )
    await api_env.seed.execute(
        text(
            "SELECT register_object("
            "  'cycle'::object_kind, :ws, :proj, :ckey, 'Cycle Alpha', :uid, :id"
            ")"
        ),
        {
            "id": cycle_id,
            "ws": api_env.workspace_id,
            "proj": proj_id,
            "ckey": f"cyc-{cycle_id.hex[:8]}",
            "uid": user.id,
        },
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO cycles (id, workspace_id, project_id, name, status) "
            "VALUES (:id, :ws, :proj, 'Cycle Alpha', 'active')"
        ),
        {"id": cycle_id, "ws": api_env.workspace_id, "proj": proj_id},
    )
    await api_env.seed.execute(
        text(
            "SELECT register_object("
            "  'module'::object_kind, :ws, :proj, :ckey, 'Auth Module', :uid, :id"
            ")"
        ),
        {
            "id": module_id,
            "ws": api_env.workspace_id,
            "proj": proj_id,
            "ckey": f"mod-{module_id.hex[:8]}",
            "uid": user.id,
        },
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO modules (id, object_type, workspace_id, project_id, name) "
            "VALUES (:id, 'module', :ws, :proj, 'Auth Module')"
        ),
        {"id": module_id, "ws": api_env.workspace_id, "proj": proj_id},
    )
    await api_env.seed.commit()
    return label_id, cycle_id, module_id


# ==============================================================================
# 1. Authorized Happy-Path Non-Regression (Positive)
# ==============================================================================


async def _assert_filtered_exports(
    client: httpx.AsyncClient,
    workspace_id: uuid.UUID,
    a1_id: str,
    state_id: uuid.UUID,
    meta_ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID],
) -> None:
    """Verify template endpoints, filtered CSV export, and encrypted ZIP export."""
    label_id, cycle_id, module_id = meta_ids
    t_proj = await client.get("/api/v1/projects/PROJA/issues/import-template.csv")
    assert t_proj.status_code == 200
    t_ws = await client.get(f"/api/v1/workspaces/{workspace_id}/issues/import-template.csv")
    assert t_ws.status_code == 200

    ws_csv = await client.post(
        f"/api/v1/workspaces/{workspace_id}/issues/export",
        json={
            "q": "Alpha",
            "state_ids": [str(state_id)],
            "priorities": ["high"],
            "cycle_id": str(cycle_id),
            "module_id": str(module_id),
            "label_ids": [str(label_id)],
            "issue_ids": ["PROJA-1", a1_id],
            "sort_by": "sequence_id",
            "sort_dir": "desc",
            "format": "csv",
        },
    )
    assert ws_csv.status_code == 200
    exported_rows = _parse_csv_rows(ws_csv.text)
    assert [r["key"] for r in exported_rows] == ["PROJA-1"]
    assert exported_rows[0]["summary"] == "Alpha One Updated"
    assert "sec12-label" in exported_rows[0]["labels"]
    assert "Auth Module" in exported_rows[0]["modules"]
    assert exported_rows[0]["cycle"] == "Cycle Alpha"
    assert exported_rows[0]["assignees"]

    pwd = "StrongSec12ExportPass!"
    ws_zip = await client.post(
        f"/api/v1/workspaces/{workspace_id}/issues/export",
        json={
            "issue_ids": ["PROJA-1", "PROJB-1"],
            "sort_by": "board_rank",
            "sort_dir": "desc",
            "format": "zip_csv",
            "zip_password": pwd,
        },
    )
    assert ws_zip.status_code == 200
    extracted = extract_winzip_aes256_zip(ws_zip.content, pwd)
    csv_in_zip = next(iter(extracted.values())).decode("utf-8")
    zip_keys = {r["key"] for r in _parse_csv_rows(csv_in_zip)}
    assert zip_keys == {"PROJA-1", "PROJB-1"}


async def test_sec_domain_012_authorized_happy_path_csv_import_and_export(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized CSV import update/create, template, and filtered exports succeed."""
    admin = await make_user("sec12_adm", workspace_role="WORKSPACE_ADMIN")
    proj_a_id = await make_project(
        "PROJA", created_by=admin, roles={admin: "PROJECT_ADMIN"}, modules_enabled=True
    )
    await make_project("PROJB", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    meta_ids = await _seed_project_metadata(api_env, proj_a_id, admin)

    client = as_principal(admin)
    r_a1 = await client.post(
        "/api/v1/projects/PROJA/issues",
        json={"summary": "Alpha One Initial", "description_markdown": "Initial alpha"},
    )
    assert r_a1.status_code == 201
    a1 = r_a1.json()
    assert a1["key"] == "PROJA-1"

    r_b1 = await client.post(
        "/api/v1/projects/PROJB/issues",
        json={"summary": "Beta One", "description_markdown": "Beta desc"},
    )
    assert r_b1.status_code == 201
    assert r_b1.json()["key"] == "PROJB-1"

    csv_payload = (
        b"key,project_key,summary,description_markdown,state,priority,cycle,labels,modules\n"
        b"PROJA-1,PROJA,Alpha One Updated,Updated alpha,Backlog,high,"
        b"Cycle Alpha,sec12-label,Auth Module\n"
        b",PROJA,Alpha Two Created,Created alpha,Todo,medium,"
        b"Cycle Alpha,sec12-label,Auth Module\n"
    )
    dry_res = await client.post(
        "/api/v1/projects/PROJA/issues/import?dry_run=true",
        files={"file": ("import.csv", csv_payload, "text/csv")},
    )
    assert dry_res.status_code == 200
    assert dry_res.json()["error_count"] == 0
    assert dry_res.json()["updated_keys"] == ["PROJA-1"]

    commit_res = await client.post(
        "/api/v1/projects/PROJA/issues/import?dry_run=false",
        files={"file": ("import.csv", csv_payload, "text/csv")},
    )
    assert commit_res.status_code == 200
    commit_json = commit_res.json()
    assert commit_json["error_count"] == 0
    assert commit_json["updates_count"] == 1
    assert commit_json["creates_count"] == 1
    assert commit_json["updated_keys"] == ["PROJA-1"]
    assert commit_json["created_keys"] == ["PROJA-2"]

    add_asg = await client.post(
        f"/api/v1/issues/{a1['id']}/assignees",
        json={"principal": str(admin.id)},
    )
    assert add_asg.status_code == 201

    a1_state_id = (
        await api_env.seed.execute(select(Issue.state_id).where(Issue.id == uuid.UUID(a1["id"])))
    ).scalar_one()
    await _assert_filtered_exports(client, admin.workspace_id, a1["id"], a1_state_id, meta_ids)


# ==============================================================================
# 2. Exploit / Bypass Closure (SEC-DOMAIN-012 Negative Security Invariant)
# ==============================================================================


async def _assert_cross_project_import_rejected(
    client: httpx.AsyncClient,
    seed: AsyncSession,
    a1_id: uuid.UUID,
    b1_id: uuid.UUID,
) -> None:
    """Verify cross-project key PROJB-1 into PROJA fails and rolls back atomically."""
    for dry_flag in ("true", "false"):
        evil_csv = (
            b"key,summary,description_markdown\n"
            b"PROJB-1,Hijacked Beta Issue,Cross-project overwrite attempt\n"
        )
        res_evil = await client.post(
            f"/api/v1/projects/PROJA/issues/import?dry_run={dry_flag}",
            files={"file": ("evil.csv", evil_csv, "text/csv")},
        )
        assert res_evil.status_code == 200
        rep = res_evil.json()
        assert rep["error_count"] == 1
        assert rep["updates_count"] == 0
        assert rep["creates_count"] == 0
        assert rep["updated_keys"] == []
        assert rep["errors"][0]["column"] == "key"
        assert "PROJA" in rep["errors"][0]["message"]

    mixed_csv = (
        b"key,summary,description_markdown\n"
        b"PROJA-1,Should Rollback,Rolled back\n"
        b"PROJB-1,Should Reject,Cross-project attempt\n"
    )
    res_mixed = await client.post(
        "/api/v1/projects/PROJA/issues/import?dry_run=false",
        files={"file": ("mixed.csv", mixed_csv, "text/csv")},
    )
    assert res_mixed.status_code == 200
    assert res_mixed.json()["error_count"] == 1

    db_a1 = (await seed.execute(select(Issue).where(Issue.id == a1_id))).scalar_one()
    db_b1 = (await seed.execute(select(Issue).where(Issue.id == b1_id))).scalar_one()
    assert db_a1.summary == "Project A Issue 1"
    assert db_b1.summary == "Project B Issue 1"


async def _assert_export_isolation_and_membership(
    client: httpx.AsyncClient,
    seed: AsyncSession,
    admin: SeededUser,
    foreign_ws_id: uuid.UUID,
    b2_id: uuid.UUID,
) -> None:
    """Verify tuple filtering, UUID export, and workspace membership enforcement."""
    exp_a1 = await client.post(
        f"/api/v1/workspaces/{admin.workspace_id}/issues/export",
        json={"issue_ids": ["PROJA-1"], "format": "csv"},
    )
    assert exp_a1.status_code == 200
    assert [r["key"] for r in _parse_csv_rows(exp_a1.text)] == ["PROJA-1"]
    assert "Project B Issue 1" not in exp_a1.text

    exp_b2_uuid = await client.post(
        f"/api/v1/workspaces/{admin.workspace_id}/issues/export",
        json={"issue_ids": [str(b2_id)], "format": "csv"},
    )
    assert exp_b2_uuid.status_code == 200
    assert [r["key"] for r in _parse_csv_rows(exp_b2_uuid.text)] == ["PROJB-2"]

    exp_proj_cross = await client.post(
        "/api/v1/projects/PROJA/issues/export",
        json={"issue_ids": ["PROJB-1"], "format": "csv"},
    )
    assert exp_proj_cross.status_code == 200
    assert _parse_csv_rows(exp_proj_cross.text) == []

    caller_ctx = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
    )
    with pytest.raises(ProblemException) as exc_foreign:
        await _execute_export_query(
            seed,
            caller_ctx,
            None,
            IssueExportRequest(format="csv"),
            workspace_id=foreign_ws_id,
        )
    assert exc_foreign.value.status == 404
    assert exc_foreign.value.code == "WORKSPACE_NOT_FOUND"

    bounded_caller = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
        credential_boundary=CredentialBoundary(workspace_allowlist=frozenset({foreign_ws_id})),
    )
    with pytest.raises(ProblemException) as exc_bound:
        await _execute_export_query(
            seed,
            bounded_caller,
            None,
            IssueExportRequest(format="csv"),
            workspace_id=admin.workspace_id,
        )
    assert exc_bound.value.status == 404
    assert exc_bound.value.code == "WORKSPACE_NOT_FOUND"

    other_ws_caller = PrincipalContext(
        principal_id=admin.id,
        workspace_id=foreign_ws_id,
        token_scopes=("session",),
    )
    explicit_rows = await _execute_export_query(
        seed,
        other_ws_caller,
        None,
        IssueExportRequest(issue_ids=["PROJA-1"], format="csv"),
        workspace_id=admin.workspace_id,
    )
    assert [r["key"] for r in explicit_rows] == ["PROJA-1"]


async def test_sec_domain_012_exploit_closure_cross_project_key_and_export_filter(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Close cross-project CSV import key confusion and bare sequence_id export leak."""
    admin = await make_user("sec12_sec_adm", workspace_role="WORKSPACE_ADMIN")
    unbound = await make_user("sec12_unbound", workspace_role=None)
    proj_a_id = await make_project("PROJA", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    proj_b_id = await make_project("PROJB", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    foreign_ws_id, _foreign_slug, _foreign_uid = await _seed_foreign_workspace(api_env.seed)

    client = as_principal(admin)
    r_a1 = await client.post(
        "/api/v1/projects/PROJA/issues",
        json={"summary": "Project A Issue 1", "description_markdown": "Secret A"},
    )
    r_b1 = await client.post(
        "/api/v1/projects/PROJB/issues",
        json={"summary": "Project B Issue 1", "description_markdown": "Secret B"},
    )
    r_b2 = await client.post(
        "/api/v1/projects/PROJB/issues",
        json={"summary": "Project B Issue 2", "description_markdown": "Secret B2"},
    )
    assert r_a1.status_code == 201
    assert r_b1.status_code == 201
    assert r_b2.status_code == 201
    a1_id = uuid.UUID(r_a1.json()["id"])
    b1_id = uuid.UUID(r_b1.json()["id"])
    b2_id = uuid.UUID(r_b2.json()["id"])

    await _assert_cross_project_import_rejected(client, api_env.seed, a1_id, b1_id)

    # Verify process_issue_import passes str(existing_issue.id) to update_issue
    proj_a = (
        await api_env.seed.execute(select(Project).where(Project.id == proj_a_id))
    ).scalar_one()
    captured_refs: list[str] = []
    orig_update = issue_svc.update_issue

    async def _spy_update(
        session: AsyncSession,
        caller: PrincipalContext,
        issue_ref: str,
        body: IssuePatch,
        if_match: str | None,
    ) -> tuple[IssueResponse, str]:
        captured_refs.append(issue_ref)
        return await orig_update(session, caller, issue_ref, body, if_match)

    caller_ctx = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
    )
    with patch.object(issue_svc, "update_issue", side_effect=_spy_update):
        async with api_env.seed.begin_nested():
            await issue_csv_mod.process_issue_import(
                api_env.seed,
                caller_ctx,
                proj_a,
                [{"key": "PROJA-1", "summary": "UUID Check", "description_markdown": "Safe"}],
                dry_run=False,
            )
    await api_env.seed.rollback()
    assert captured_refs == [str(a1_id)]

    unbound_client = as_principal(unbound)
    r_unbound = await unbound_client.post(
        f"/api/v1/workspaces/{unbound.workspace_id}/issues/export",
        json={"format": "csv"},
    )
    assert r_unbound.status_code == 404
    assert r_unbound.json()["code"] == "WORKSPACE_NOT_FOUND"

    await _assert_export_isolation_and_membership(
        as_principal(admin), api_env.seed, admin, foreign_ws_id, b2_id
    )
    assert proj_b_id != proj_a_id


# ==============================================================================
# 3. Environment & Mode Compatibility Parity
# ==============================================================================


async def test_sec_domain_012_mode_parity_standalone_and_production(
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 3: Standalone and production ASGI modes enforce SEC-DOMAIN-012 identically."""
    admin = await make_user("sec12_mode_adm", workspace_role="WORKSPACE_ADMIN")
    await make_project("MODA", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    await make_project("MODB", created_by=admin, roles={admin: "PROJECT_ADMIN"})

    class _StaticResolver:
        def __init__(self, principal: PrincipalContext) -> None:
            self.principal = principal

        async def resolve(self, request: object) -> PrincipalContext:
            del request
            return self.principal

    db_name = pg_worker_db.url.database or "kanban_test_master"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    try:
        csrf = generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)
        modes: tuple[Literal["standalone", "production"], ...] = ("standalone", "production")
        for idx, mode in enumerate(modes):
            app = create_app(
                Settings(
                    deployment_mode=mode,
                    public_base_url="https://kanban.example",
                    standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
                )
            )
            app.state.session_factory = RLSSessionFactory(app_engine)
            app.state.rate_limiter = build_rate_limiter(engine=app_engine)
            app.state.principal_resolver = _StaticResolver(
                PrincipalContext(
                    principal_id=admin.id,
                    workspace_id=admin.workspace_id,
                    token_scopes=("session",),
                )
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
                headers={CSRF_HEADER_NAME: csrf},
                cookies={CSRF_COOKIE_NAME: csrf},
            ) as client:
                if idx == 0:
                    assert (
                        await client.post(
                            "/api/v1/projects/MODA/issues", json={"summary": "Mode A1"}
                        )
                    ).status_code == 201
                    assert (
                        await client.post(
                            "/api/v1/projects/MODB/issues", json={"summary": "Mode B1"}
                        )
                    ).status_code == 201

                r_imp = await client.post(
                    "/api/v1/projects/MODA/issues/import?dry_run=false",
                    content=b"key,summary\nMODB-1,Cross Mode Hijack\n",
                    headers={"Content-Type": "text/csv"},
                )
                assert r_imp.status_code == 200
                assert r_imp.json()["error_count"] == 1
                assert r_imp.json()["errors"][0]["column"] == "key"

                r_exp = await client.post(
                    f"/api/v1/workspaces/{admin.workspace_id}/issues/export",
                    json={"issue_ids": ["MODA-1"], "format": "csv"},
                )
                assert r_exp.status_code == 200
                assert [r["key"] for r in _parse_csv_rows(r_exp.text)] == ["MODA-1"]
    finally:
        await app_engine.dispose()


# ==============================================================================
# 4. Resource, Concurrency & Boundary Limits (SAVEPOINT + FORCE RLS)
# ==============================================================================


async def _assert_http_upload_and_export_bounds(
    client: httpx.AsyncClient,
    workspace_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify HTTP export password/404 bounds and import byte/row/format boundaries."""
    assert (
        await client.post(
            "/api/v1/workspaces/nonexistent-ws-sec12/issues/export", json={"format": "csv"}
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/workspaces/{workspace_id}/issues/export", json={"format": "zip_csv"}
        )
    ).status_code == 422
    assert (
        await client.post(
            f"/api/v1/workspaces/{workspace_id}/issues/export",
            json={"format": "zip_csv", "zip_password": "short"},
        )
    ).status_code == 422

    monkeypatch.setattr(issue_csv_api, "MAX_CSV_UPLOAD_BYTES", 32)
    r_cl_over = await client.post(
        "/api/v1/projects/BNDA/issues/import?dry_run=true",
        content=b"key,summary\n,Small\n",
        headers={"Content-Type": "text/csv", "Content-Length": "1024"},
    )
    assert r_cl_over.status_code == 413

    r_stream_over = await client.post(
        "/api/v1/projects/BNDA/issues/import?dry_run=true",
        content=b"key,summary\n," + b"A" * 64 + b"\n",
        headers={"Content-Type": "text/csv"},
    )
    assert r_stream_over.status_code == 413

    monkeypatch.setattr(issue_csv_api, "MAX_CSV_UPLOAD_BYTES", 10 * 1024 * 1024)
    monkeypatch.setattr(issue_csv_api, "MAX_CSV_IMPORT_ROWS", 1)
    r_rows_over = await client.post(
        "/api/v1/projects/BNDA/issues/import?dry_run=true",
        content=b"key,summary\n,Row 1\n,Row 2\n",
        headers={"Content-Type": "text/csv"},
    )
    assert r_rows_over.status_code == 422
    assert r_rows_over.json()["code"] == "CSV_ROW_LIMIT_EXCEEDED"

    r_qp_pw = await client.post(
        "/api/v1/projects/BNDA/issues/import?zip_password=Leak123456789",
        content=b"key,summary\n,Row 1\n",
        headers={"Content-Type": "text/csv"},
    )
    assert r_qp_pw.status_code == 422

    r_empty = await client.post(
        "/api/v1/projects/BNDA/issues/import?dry_run=true",
        content=b"",
        headers={"Content-Type": "text/csv"},
    )
    assert r_empty.status_code == 422

    r_bad_utf8 = await client.post(
        "/api/v1/projects/BNDA/issues/import?dry_run=true",
        content=b"\xff\xfe",
        headers={"Content-Type": "text/csv"},
    )
    assert r_bad_utf8.status_code == 422
    assert r_bad_utf8.json()["code"] == "INVALID_ENCODING"

    zip_pw = "StrongSec12ZipPass!"
    no_csv_zip = create_winzip_aes256_zip({"notes.txt": b"no csv here"}, zip_pw)
    r_no_csv = await client.post(
        "/api/v1/projects/BNDA/issues/import?dry_run=true",
        files={"file": ("archive.zip", no_csv_zip, "application/zip")},
        data={"zip_password": zip_pw},
    )
    assert r_no_csv.status_code == 422
    assert r_no_csv.json()["code"] == "CSV_NOT_FOUND_IN_ZIP"


async def test_sec_domain_012_savepoint_rls_and_boundary_limits(
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 4: SAVEPOINT-isolated kanban_app FORCE RLS + import/export boundary guards."""
    admin = await make_user("sec12_bnd_adm", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("sec12_srv_adm", workspace_role="SERVER_ADMIN")
    proj_a_id = await make_project("BNDA", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    await make_project("BNDB", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    assert (
        await client.post("/api/v1/projects/BNDA/issues", json={"summary": "Bound A1"})
    ).status_code == 201
    assert (
        await client.post("/api/v1/projects/BNDB/issues", json={"summary": "Bound B1"})
    ).status_code == 201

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
        caller_ctx = PrincipalContext(
            principal_id=admin.id,
            workspace_id=admin.workspace_id,
            token_scopes=("session",),
        )
        async with rls_factory.session(rls_ctx) as rls_session:
            proj_a = (
                await rls_session.execute(select(Project).where(Project.id == proj_a_id))
            ).scalar_one()

            bad_rows = [
                {"key": "NOHYPHEN", "summary": "Missing hyphen"},
                {"key": "BNDB-1", "summary": "Wrong project prefix"},
                {"key": "BNDA-abc", "summary": "Non-digit sequence"},
                {"key": "BNDA-0", "summary": "Zero sequence"},
                {"key": "BNDA-99999999999999999999", "summary": "Int32 overflow"},
                {"key": "BNDA-999", "summary": "New key create"},
            ]
            rep_rls = await issue_csv_mod.process_issue_import(
                rls_session, caller_ctx, proj_a, bad_rows, dry_run=False
            )
            assert rep_rls.error_count == 5
            assert rep_rls.creates_count == 1
            assert all(e.column == "key" for e in rep_rls.errors)

            rows_invalid = await _execute_export_query(
                rls_session,
                caller_ctx,
                None,
                IssueExportRequest(
                    issue_ids=["  ", "nohyphen", "BNDA-abc", "BNDA-0", "BNDA-999999999999999"],
                    format="csv",
                ),
                workspace_id=admin.workspace_id,
            )
            assert rows_invalid == []

            srv_ctx = PrincipalContext(
                principal_id=srv_admin.id,
                workspace_id=srv_admin.workspace_id,
                token_scopes=("session",),
            )
            rows_srv = await _execute_export_query(
                rls_session,
                srv_ctx,
                None,
                IssueExportRequest(issue_ids=["BNDA-1"], format="csv"),
                workspace_id=admin.workspace_id,
            )
            assert [r["key"] for r in rows_srv] == ["BNDA-1"]

            cnt_a = (
                (await rls_session.execute(select(Issue).where(Issue.project_id == proj_a_id)))
                .scalars()
                .all()
            )
            assert len(cnt_a) == 1
    finally:
        await app_engine.dispose()

    await _assert_http_upload_and_export_bounds(client, admin.workspace_id, monkeypatch)
    assert get_settings().enable_issue_export is True
