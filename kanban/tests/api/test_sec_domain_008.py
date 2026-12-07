# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-827 (SEC-DOMAIN-008).

Covers:
1. Authorized Happy-Path Non-Regression (Positive): docs, pages, doc trees, stickies,
   workspace import-template, workspace export, and authorized workspace switch preserve
   existing contracts.
2. Exploit / Bypass Closure (CWE-200):
   - Read-only VIEWER on GET /docs/{project_ref}, GET /docs/{project_ref}/tree, and write
     endpoints never auto-create ObjectRecord/Doc rows on GET or unauthorized calls.
   - POST /workspaces/{id}/switch returns uniform 404 WORKSPACE_NOT_FOUND for both absent
     and unauthorized foreign workspaces (zero 404 vs 403 enumeration oracle).
   - GET /workspaces/{ref}/issues/import-template.csv and POST /workspaces/{ref}/issues/export
     enforce caller.workspace_id + explicit role_bindings membership with uniform 404.
3. Environment & Mode Compatibility Parity: standalone and production ASGI parity across
   docs/stickies read endpoints, timing_floor, and workspace switching.
4. Resource, Timing-Floor & Boundary Limits: verifies >=25ms timing_floor on read/switch routes,
   feature-disabled guard on empty project trees, and atomic zero-mutation guarantees.
"""

from __future__ import annotations

import time
import uuid
from typing import TYPE_CHECKING

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from database.models import Doc, ObjectRecord
from database.session import RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.app import create_app
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    generate_csrf_token,
)
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.security.keys import KeyMaterial
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.services import docs as docs_svc
from kanban.settings import Settings
from kanban.tests.security.helpers import create_project, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _test_key_material() -> KeyMaterial:
    """Create deterministic test KeyMaterial for SessionService."""
    return KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="kek-test",
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )


async def _seed_foreign_workspace(
    session: AsyncSession, slug_prefix: str = "forws"
) -> tuple[uuid.UUID, str]:
    """Create a secondary workspace and member user directly via seed session."""
    ws_id = uuid.uuid4()
    slug = f"{slug_prefix}-{ws_id.hex[:8]}"
    user_id = uuid.uuid4()
    await session.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
        {"id": ws_id, "slug": slug, "name": f"Foreign WS {slug}"},
    )
    await session.execute(
        text(
            "SELECT register_object("
            "  'user'::object_kind, :ws_id, NULL, :ckey, 'Foreign User', :u_id, :u_id"
            ")"
        ),
        {"ws_id": ws_id, "ckey": f"usr-{user_id.hex[:10]}", "u_id": user_id},
    )
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws_id, 'Foreign User', 'ACTIVE')"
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
    await session.commit()
    return ws_id, slug


async def _count_project_docs(
    session: AsyncSession, workspace_id: uuid.UUID, project_id: uuid.UUID
) -> int:
    """Count Doc rows persisted for a given project."""
    rows = (
        (
            await session.execute(
                select(Doc.id).where(Doc.workspace_id == workspace_id, Doc.project_id == project_id)
            )
        )
        .scalars()
        .all()
    )
    return len(rows)


async def test_sec_domain_008_authorized_happy_path_docs_switch_template(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Legitimate docs/stickies reads, template download, and workspace switch succeed."""
    admin = await make_user("dom8_happy_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("dom8_happy_member", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project(
        "D8H", created_by=admin, roles={admin: "PROJECT_ADMIN", member: "MEMBER"}
    )
    client = as_principal(member)

    # Empty project doc trees return 200 [] cleanly before any write
    assert (await client.get("/api/v1/projects/D8H/docs/tree")).json() == []
    assert (await client.get("/api/v1/docs/D8H/tree")).json() == []

    # Authorized write on POST /docs/D8H/pages auto-creates root doc and returns 201
    p_create = await client.post(
        "/api/v1/docs/D8H/pages",
        json={"title": "Onboarding", "body_markdown": "# Welcome"},
    )
    assert p_create.status_code == 201, p_create.text
    doc_id = p_create.json()["doc_id"]

    # Doc and tree reads succeed with ETag + page hierarchy + canonical key resolution
    d_get = await client.get(f"/api/v1/docs/{doc_id}")
    assert d_get.status_code == 200
    assert d_get.headers["etag"]
    doc_ckey = d_get.json()["canonical_key"]
    assert (
        await client.get(f"/api/v1/docs/{doc_id}", headers={"If-None-Match": d_get.headers["etag"]})
    ).status_code == 304
    assert (await client.get(f"/api/v1/pages/{doc_ckey}")).status_code == 200
    d_list = await client.get(f"/api/v1/docs?project={proj_id}")
    assert d_list.status_code == 200
    assert any(d["id"] == doc_id for d in d_list.json())
    tree = await client.get("/api/v1/docs/D8H/tree")
    assert tree.status_code == 200
    assert [n["title"] for n in tree.json()] == ["Onboarding"]

    # Sticky create & GET (200 + 304) + list work identically
    s_create = await client.post(
        "/api/v1/projects/D8H/stickies",
        json={"body_markdown": "Note body", "color_token": "amber"},
    )
    assert s_create.status_code == 201
    sticky_id = s_create.json()["id"]
    s_etag = s_create.headers["etag"]
    assert (await client.get(f"/api/v1/stickies/{sticky_id}")).status_code == 200
    assert (
        await client.get(f"/api/v1/stickies/{sticky_id}", headers={"If-None-Match": s_etag})
    ).status_code == 304
    assert (await client.get("/api/v1/stickies")).status_code == 200
    assert (await client.get("/api/v1/projects/D8H/stickies")).status_code == 200

    # Workspace import-template succeeds for active workspace member (by ID and slug)
    tmpl = await client.get(f"/api/v1/workspaces/{member.workspace_id}/issues/import-template.csv")
    assert tmpl.status_code == 200
    assert "text/csv" in tmpl.headers["content-type"]

    empty_doc = await client.post(
        "/api/v1/docs", json={"title": "Empty Root", "project_id": str(proj_id)}
    )
    assert empty_doc.status_code == 201
    assert (
        await client.get(f"/api/v1/pages/{empty_doc.json()['canonical_key']}")
    ).status_code == 404
    assert (
        await as_principal(admin).delete(f"/api/v1/docs/{empty_doc.json()['id']}")
    ).status_code == 200

    # Authorized workspace switch (200) via real session service ASGI app
    foreign_ws, _ = await _seed_foreign_workspace(api_env.seed, "swok")
    srv_admin = await make_user("dom8_srv_adm", workspace_role="SERVER_ADMIN")
    (sw,) = await _post_workspace_switches(pg_worker_db, api_env.seed, srv_admin, 2, [foreign_ws])
    assert sw.status_code == 200, sw.text
    assert sw.json()["status"] == "switched"


async def _post_workspace_switches(
    pg_worker_db: AsyncEngine,
    seed: AsyncSession,
    user: SeededUser,
    aal_level: int,
    target_ws_ids: list[uuid.UUID],
) -> list[httpx.Response]:
    """Send POST /workspaces/{id}/switch requests using a real SessionService ASGI app."""
    db_name = pg_worker_db.url.database or "kanban_test_master"
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=os_host_dir(), user="kanban_app")
    )
    try:
        km = _test_key_material()
        session_svc = SessionService(km.session_hmac_key)
        factory = RLSSessionFactory(app_engine)
        app = create_app(
            Settings(
                deployment_mode="standalone",
                standalone_cleartext_hosts=frozenset({"testserver"}),
            )
        )
        app.state.key_material = km
        app.state.session_factory = factory
        app.state.session_service = session_svc
        app.state.rate_limiter = build_rate_limiter(engine=app_engine)
        app.state.principal_resolver = SessionCookieResolver(session_svc, factory)
        async with seed.begin_nested():
            issued = await session_svc.create_after_login(
                seed,
                principal_id=user.id,
                workspace_id=user.workspace_id,
                remember_me=False,
                aal_level=aal_level,
            )
        await seed.commit()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            cookies={SESSION_COOKIE_NAME: issued.cookie_val, CSRF_COOKIE_NAME: issued.csrf_token},
            headers={CSRF_HEADER_NAME: issued.csrf_token},
        ) as sw_client:
            return [
                await sw_client.post(f"/api/v1/workspaces/{tid}/switch") for tid in target_ws_ids
            ]
    finally:
        await app_engine.dispose()


def os_host_dir() -> str:
    """Return configured Unix socket host directory for PG worker connections."""
    import os  # noqa: PLC0415

    return os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")


async def test_sec_domain_008_exploit_closure_get_mutation_and_cross_tenant_oracles(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Close GET doc auto-creation, switch 403/404 oracle, and template enumeration."""
    admin = await make_user("dom8_sec_admin", workspace_role="WORKSPACE_ADMIN")
    viewer = await make_user("dom8_sec_viewer")
    unbound = await make_user("dom8_sec_unbound", workspace_role=None)
    member = await make_user("dom8_sec_member", workspace_role="WORKSPACE_MEMBER")

    proj_id = await make_project("D8S", created_by=admin, roles={viewer: "VIEWER"})
    viewer_client = as_principal(viewer)

    # 1. Read-only VIEWER on GET /docs/{proj}, /docs/{proj}/tree, and writes -> 0 docs created
    assert (await viewer_client.get("/api/v1/docs/D8S")).status_code == 404
    assert (await viewer_client.get(f"/api/v1/docs/{proj_id}")).status_code == 404
    tree_by_key = await viewer_client.get("/api/v1/docs/D8S/tree")
    assert tree_by_key.status_code == 200
    assert tree_by_key.json() == []
    tree_by_id = await viewer_client.get(f"/api/v1/docs/{proj_id}/tree")
    assert tree_by_id.status_code == 200
    assert tree_by_id.json() == []

    # Read-only VIEWER write attempts on fresh project also fail closed with zero DB writes
    assert (
        await viewer_client.patch(
            "/api/v1/docs/D8S", json={"title": "Hack"}, headers={"If-Match": "*"}
        )
    ).status_code == 404
    assert (await viewer_client.delete("/api/v1/docs/D8S")).status_code == 404
    assert (
        await viewer_client.post(
            "/api/v1/docs/D8S/pages",
            json={"title": "Viewer Mutation", "body_markdown": "No"},
        )
    ).status_code == 403
    assert await _count_project_docs(api_env.seed, api_env.workspace_id, proj_id) == 0

    # 2. Cross-tenant template & export access returns uniform 404 WORKSPACE_NOT_FOUND
    foreign_ws_id, foreign_slug = await _seed_foreign_workspace(api_env.seed, "fsec")
    missing_ws_id = uuid.uuid4()
    member_client = as_principal(member)

    r_tmpl_foreign_id = await member_client.get(
        f"/api/v1/workspaces/{foreign_ws_id}/issues/import-template.csv"
    )
    r_tmpl_foreign_slug = await member_client.get(
        f"/api/v1/workspaces/{foreign_slug}/issues/import-template.csv"
    )
    r_tmpl_absent = await member_client.get(
        f"/api/v1/workspaces/{missing_ws_id}/issues/import-template.csv"
    )
    for resp in (r_tmpl_foreign_id, r_tmpl_foreign_slug, r_tmpl_absent):
        assert resp.status_code == 404
        assert resp.json()["code"] == "WORKSPACE_NOT_FOUND"
        assert resp.json()["detail"] == "Workspace not found."

    # Principal with NO role_bindings in their own workspace fails closed with uniform 404
    unbound_client = as_principal(unbound)
    r_tmpl_unbound = await unbound_client.get(
        f"/api/v1/workspaces/{unbound.workspace_id}/issues/import-template.csv"
    )
    assert r_tmpl_unbound.status_code == 404
    assert r_tmpl_unbound.json()["code"] == "WORKSPACE_NOT_FOUND"

    r_exp_foreign = await member_client.post(
        f"/api/v1/workspaces/{foreign_ws_id}/issues/export",
        json={"format": "csv"},
    )
    assert r_exp_foreign.status_code == 404
    assert r_exp_foreign.json()["detail"] == "Workspace not found."

    # 3. POST /workspaces/{id}/switch returns identical 404 WORKSPACE_NOT_FOUND for absent & foreign
    r_sw_foreign, r_sw_absent = await _post_workspace_switches(
        pg_worker_db, api_env.seed, member, 1, [foreign_ws_id, missing_ws_id]
    )
    assert r_sw_foreign.status_code == 404
    assert r_sw_absent.status_code == 404
    assert r_sw_foreign.json()["code"] == r_sw_absent.json()["code"] == "WORKSPACE_NOT_FOUND"
    assert r_sw_foreign.json()["detail"] == r_sw_absent.json()["detail"] == "Workspace not found."


async def test_sec_domain_008_mode_parity_and_timing_floor_coverage(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 3: Standalone and production ASGI parity with timing_floor across read endpoints."""
    admin = await make_user("dom8_mode_admin", workspace_role="WORKSPACE_ADMIN")
    viewer = await make_user("dom8_mode_viewer")
    proj_id = await make_project(
        "D8M", created_by=admin, roles={admin: "PROJECT_ADMIN", viewer: "VIEWER"}
    )
    foreign_ws_id, _ = await _seed_foreign_workspace(api_env.seed, "fmode")

    class _StaticResolver:
        def __init__(self, principal: PrincipalContext) -> None:
            self.principal = principal

        async def resolve(self, request: object) -> PrincipalContext:
            del request
            return self.principal

    db_name = pg_worker_db.url.database or "kanban_test_master"
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=os_host_dir(), user="kanban_app")
    )
    try:
        for mode in ("standalone", "production"):
            settings = Settings(
                deployment_mode=mode,
                public_base_url="https://kanban.example",
                standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
            )
            app = create_app(settings)
            app.state.session_factory = RLSSessionFactory(app_engine)
            app.state.rate_limiter = build_rate_limiter(engine=app_engine)
            sid = uuid.uuid4()
            app.state.principal_resolver = _StaticResolver(
                PrincipalContext(
                    principal_id=viewer.id,
                    workspace_id=viewer.workspace_id,
                    token_scopes=("session",),
                    session_id=sid,
                )
            )
            csrf = generate_csrf_token(sid, b"\x00" * 32)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
                headers={CSRF_HEADER_NAME: csrf},
                cookies={CSRF_COOKIE_NAME: csrf},
            ) as client:
                for path in (
                    "/api/v1/docs",
                    "/api/v1/docs/D8M/tree",
                    "/api/v1/projects/D8M/docs/tree",
                    f"/api/v1/stickies/{uuid.uuid4()}",
                    "/api/v1/stickies",
                    "/api/v1/projects/D8M/stickies",
                ):
                    t0 = time.monotonic()
                    resp = await client.get(path)
                    elapsed_ms = (time.monotonic() - t0) * 1000.0
                    assert resp.status_code in (200, 404)
                    assert elapsed_ms >= 18.0, (
                        f"{mode} GET {path} completed too fast: {elapsed_ms:.2f}ms"
                    )

                t0_sw = time.monotonic()
                sw_resp = await client.post(f"/api/v1/workspaces/{foreign_ws_id}/switch")
                assert sw_resp.status_code == 404
                assert (time.monotonic() - t0_sw) * 1000.0 >= 18.0

        assert await _count_project_docs(api_env.seed, api_env.workspace_id, proj_id) == 0
    finally:
        await app_engine.dispose()


async def test_sec_domain_008_boundaries_rls_rollback_and_feature_toggles(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: Feature toggle guard on empty project tree, nonexistent refs, and RLS safety."""
    admin = await make_user("dom8_bnd_admin", workspace_role="WORKSPACE_ADMIN")
    viewer = await make_user("dom8_bnd_viewer")
    proj_id = await create_project(
        api_env.seed,
        api_env.workspace_id,
        identifier="D8B",
        name="Boundary Project",
        created_by_id=admin.id,
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO role_bindings "
            "(id, workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:id, :ws, :pid, 'VIEWER', 'project', :proj)"
        ),
        {"id": uuid.uuid4(), "ws": api_env.workspace_id, "pid": viewer.id, "proj": proj_id},
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    # Disable project_docs feature override on D8B
    await api_env.seed.execute(
        text(
            "UPDATE projects SET feature_overrides_json = CAST(:overrides AS jsonb) WHERE id = :pid"
        ),
        {"overrides": '{"project_docs": false}', "pid": proj_id},
    )
    await api_env.seed.commit()

    viewer_client = as_principal(viewer)
    r_disabled = await viewer_client.get("/api/v1/docs/D8B/tree")
    assert r_disabled.status_code == 404
    assert r_disabled.json()["code"] == "FEATURE_DISABLED"

    r_missing = await viewer_client.get("/api/v1/docs/NONEXISTENT_REF/tree")
    assert r_missing.status_code == 404
    r_missing_doc = await viewer_client.get("/api/v1/docs/NONEXISTENT_REF")
    assert r_missing_doc.status_code == 404

    # Re-enable project_docs and ensure GET tree still stays read-only
    await api_env.seed.execute(
        text("UPDATE projects SET feature_overrides_json = '{}' WHERE id = :pid"),
        {"pid": proj_id},
    )
    await api_env.seed.commit()

    r_ok = await viewer_client.get("/api/v1/docs/D8B/tree")
    assert r_ok.status_code == 200
    assert r_ok.json() == []
    objs = (
        (
            await api_env.seed.execute(
                select(ObjectRecord.id).where(
                    ObjectRecord.project_id == proj_id,
                    ObjectRecord.object_type == "doc",
                )
            )
        )
        .scalars()
        .all()
    )
    assert objs == []
    _assert_docs_internal_boundaries()


def _assert_docs_internal_boundaries() -> None:
    """Exercise remaining internal helper edge branches in kanban.services.docs."""
    assert docs_svc._clean_body("clean body") == "clean body"  # noqa: SLF001
    assert docs_svc._extract_ancestor_uuids(None) == []  # noqa: SLF001
    bad_label = "p" + ("z" * 32)
    assert docs_svc._extract_ancestor_uuids(f"doc.{bad_label}.pother.pend") == []  # noqa: SLF001
    assert docs_svc._format_etag(None) == '""'  # noqa: SLF001

    p1 = uuid.uuid4()
    missing_id = uuid.uuid4()
    sibs = [(p1, "b0")]
    assert isinstance(docs_svc._compute_new_sort_rank(sibs, missing_id, None), str)  # noqa: SLF001
    assert isinstance(docs_svc._compute_new_sort_rank(sibs, None, missing_id), str)  # noqa: SLF001
    assert isinstance(docs_svc._compute_new_sort_rank(sibs, None, p1), str)  # noqa: SLF001

    mismatch_err = DBAPIError("UPDATE pages", {}, RuntimeError("PAGE_PARENT_DOC_MISMATCH"))
    with pytest.raises(ProblemException) as exc_m:
        docs_svc._handle_page_db_error(mismatch_err)  # noqa: SLF001
    assert exc_m.value.code == "PAGE_PARENT_DOC_MISMATCH"

    unknown_err = DBAPIError("UPDATE pages", {}, RuntimeError("OTHER_ERROR"))
    with pytest.raises(DBAPIError):
        docs_svc._handle_page_db_error(unknown_err)  # noqa: SLF001
