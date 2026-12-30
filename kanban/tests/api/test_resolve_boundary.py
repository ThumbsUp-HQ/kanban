# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security boundary tests for /api/v1/resolve and ResolutionService (KAN-969 / SEC-MCP-001)."""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import (
    ProblemException,
    problem_exception_handler,
    validation_exception_handler,
)
from kanban.api.v1.resolve import _resolve_effective_workspace, resolve_router
from kanban.resolve.service import ResolutionService
from kanban.security.boundary import CredentialBoundary

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def _make_kanban_app_engine(pg_worker_db: AsyncEngine) -> AsyncEngine:
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    return create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=4,
        max_overflow=0,
    )


@pytest.fixture
async def kanban_app_factory(pg_worker_db: AsyncEngine) -> AsyncIterator[RLSSessionFactory]:
    """Provide an RLSSessionFactory connected strictly as non-superuser kanban_app."""
    engine = _make_kanban_app_engine(pg_worker_db)
    try:
        yield RLSSessionFactory(engine)
    finally:
        await engine.dispose()


class _StaticPrincipalResolver:
    def __init__(self, principal: PrincipalContext) -> None:
        self._principal = principal

    async def resolve(self, request: Any) -> PrincipalContext | None:  # noqa: ANN401
        del request
        return self._principal


def _build_app(
    principal: PrincipalContext,
    session_factory: RLSSessionFactory | None,
) -> FastAPI:
    app = FastAPI(title="KAN-969 Resolve Boundary Test")
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.state.principal_resolver = _StaticPrincipalResolver(principal)
    if session_factory is not None:
        app.state.session_factory = session_factory
    app.state.resolution_service = ResolutionService()
    app.include_router(resolve_router, prefix="/api/v1")
    return app


async def _seed_two_workspaces(session: AsyncSession) -> dict[str, Any]:
    """Seed two isolated workspaces (ws_a, ws_b) with users, projects, and issues."""
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    slug_a = f"wsa-{ws_a.hex[:8]}"
    slug_b = f"wsb-{ws_b.hex[:8]}"
    await session.execute(
        text(
            "INSERT INTO workspaces (id, slug, name) VALUES "
            "(:wsa, :sa, 'Workspace A'), (:wsb, :sb, 'Workspace B')"
        ),
        {"wsa": ws_a, "sa": slug_a, "wsb": ws_b, "sb": slug_b},
    )

    alice_id = uuid.uuid4()
    bob_id = uuid.uuid4()
    multi_id = uuid.uuid4()
    for pid, ws, name, email in [
        (alice_id, ws_a, "Alice", f"alice-{alice_id.hex[:6]}@example.com"),
        (bob_id, ws_b, "Bob", f"bob-{bob_id.hex[:6]}@example.com"),
        (multi_id, ws_a, "Multi", f"multi-{multi_id.hex[:6]}@example.com"),
    ]:
        await session.execute(
            text(
                "INSERT INTO principals (id, principal_type, workspace_id, display_name) "
                "VALUES (:id, 'USER', :ws, :name)"
            ),
            {"id": pid, "ws": ws, "name": name},
        )
        await session.execute(
            text(
                "SELECT register_object('user'::object_kind, :ws, NULL::uuid, "
                ":ckey, :name, :creator, :id)"
            ),
            {"ws": ws, "ckey": f"usr-{pid.hex[:8]}", "name": name, "creator": pid, "id": pid},
        )
        await session.execute(
            text("INSERT INTO users (id, workspace_id, email) VALUES (:id, :ws, :email)"),
            {"id": pid, "ws": ws, "email": email},
        )

    proj_a = uuid.uuid4()
    proj_b = uuid.uuid4()
    for proj_id, ws, ident, name, creator in [
        (proj_a, ws_a, "ALPH", "Alpha Core", alice_id),
        (proj_b, ws_b, "BETA", "Beta Secret", bob_id),
    ]:
        await session.execute(
            text(
                "SELECT register_object('project'::object_kind, :ws, NULL::uuid, "
                ":ident, :name, :creator, :id)"
            ),
            {"ws": ws, "ident": ident, "name": name, "creator": creator, "id": proj_id},
        )
        await session.execute(
            text(
                "INSERT INTO projects (id, workspace_id, identifier, name, issue_seq_counter) "
                "VALUES (:id, :ws, :ident, :name, 1)"
            ),
            {"id": proj_id, "ws": ws, "ident": ident, "name": name},
        )

    iss_a = uuid.uuid4()
    iss_b = uuid.uuid4()
    for iss_id, ws, proj_id, key, summary, creator in [
        (iss_a, ws_a, proj_a, "ALPH-1", "Alpha Issue", alice_id),
        (iss_b, ws_b, proj_b, "BETA-1", "Beta Secret Issue", bob_id),
    ]:
        st_id = (
            await session.execute(
                text("SELECT id FROM workflow_states WHERE project_id = :p LIMIT 1"),
                {"p": proj_id},
            )
        ).scalar_one()
        pr_id = (
            await session.execute(
                text("SELECT id FROM project_priorities WHERE project_id = :p LIMIT 1"),
                {"p": proj_id},
            )
        ).scalar_one()
        await session.execute(
            text(
                "SELECT register_object('issue'::object_kind, :ws, :proj, "
                ":key, :summary, :creator, :id)"
            ),
            {
                "ws": ws,
                "proj": proj_id,
                "key": key,
                "summary": summary,
                "creator": creator,
                "id": iss_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO issues (id, workspace_id, project_id, sequence_id, "
                "state_id, priority_id, summary, created_by_id, board_rank) "
                "VALUES (:id, :ws, :proj, 1, :st, :pr, :summary, :creator, '0|hzzzzz:')"
            ),
            {
                "id": iss_id,
                "ws": ws,
                "proj": proj_id,
                "st": st_id,
                "pr": pr_id,
                "summary": summary,
                "creator": creator,
            },
        )

    for ws, pid, proj in [
        (ws_a, alice_id, proj_a),
        (ws_b, bob_id, proj_b),
        (ws_a, multi_id, proj_a),
    ]:
        await session.execute(
            text(
                "INSERT INTO role_bindings "
                "(workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:ws, :p, 'MEMBER', 'project', :proj)"
            ),
            {"ws": ws, "p": pid, "proj": proj},
        )

    # Grant multi_id SERVER_ADMIN (scope_type='server') for cross-workspace access to ws_b
    await session.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) "
            "VALUES (:ws, :p, 'SERVER_ADMIN', 'server')"
        ),
        {"ws": ws_a, "p": multi_id},
    )
    await session.execute(text("SELECT rebuild_effective_access_for_workspace(:ws)"), {"ws": ws_a})
    await session.execute(text("SELECT rebuild_effective_access_for_workspace(:ws)"), {"ws": ws_b})

    return {
        "ws_a": ws_a,
        "ws_b": ws_b,
        "slug_a": slug_a,
        "slug_b": slug_b,
        "alice_id": alice_id,
        "bob_id": bob_id,
        "multi_id": multi_id,
        "proj_a": proj_a,
        "proj_b": proj_b,
        "iss_a": iss_a,
        "iss_b": iss_b,
    }


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_resolve_query_workspace_enforces_credential_boundary_and_membership(
    kanban_app_factory: RLSSessionFactory,
    committed_db_session: AsyncSession,
) -> None:
    """Reject cross-workspace ?workspace= and header overrides under kanban_app FORCE RLS."""
    data = await _seed_two_workspaces(committed_db_session)
    await committed_db_session.commit()

    factory = kanban_app_factory

    # Verify RLS session operates strictly as non-superuser kanban_app
    check_ctx = RLSContext(
        principal_id=data["alice_id"],
        workspace_id=data["ws_a"],
        token_scopes=("read",),
        aal_level=1,
    )
    async with factory.session(check_ctx) as rls_sess:
        role_name = (await rls_sess.execute(text("SELECT current_user"))).scalar_one()
        assert role_name == "kanban_app"

    # 1. CredentialBoundary locked to ws_a cannot override via ?workspace= or header
    bounded_alice = PrincipalContext(
        principal_id=data["alice_id"],
        workspace_id=data["ws_a"],
        credential_boundary=CredentialBoundary(
            workspace_allowlist=frozenset({data["ws_a"]}),
        ),
    )
    app_bounded = _build_app(bounded_alice, factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_bounded), base_url="http://test"
    ) as client:
        for ws_val in (data["slug_b"], str(data["ws_b"])):
            r_query = await client.get(f"/api/v1/resolve?kind=issue&ref=BETA-1&workspace={ws_val}")
            assert r_query.status_code == 403
            assert r_query.json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"

            r_hdr = await client.get(
                "/api/v1/resolve?kind=issue&ref=BETA-1",
                headers={"X-KB-Scope-Workspace": ws_val},
            )
            assert r_hdr.status_code == 403
            assert r_hdr.json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"

        # Allowed workspace succeeds
        r_ok = await client.get(f"/api/v1/resolve?kind=issue&ref=ALPH-1&workspace={data['slug_a']}")
        assert r_ok.status_code == 200
        assert r_ok.json()["id"] == str(data["iss_a"])

        # Unknown workspace slug returns 404 (never falls back to ws_a silently)
        r_missing = await client.get(
            "/api/v1/resolve?kind=issue&ref=ALPH-1&workspace=no-such-workspace"
        )
        assert r_missing.status_code == 404

        # Control characters and oversized workspace param rejected with 400
        for bad_ws in ("bad\x00ws", "bad\x7fws", "a" * 129):
            r_bad = await client.get(
                "/api/v1/resolve",
                params={"kind": "issue", "ref": "ALPH-1", "workspace": bad_ws},
            )
            assert r_bad.status_code == 400
            assert r_bad.json()["code"] == "VALIDATION_FAILED"

    # 2. Unbounded principal without membership in ws_b rejected by kb_auth_can_access_workspace
    unbounded_alice = PrincipalContext(
        principal_id=data["alice_id"],
        workspace_id=data["ws_a"],
    )
    app_unbounded = _build_app(unbounded_alice, factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_unbounded), base_url="http://test"
    ) as client:
        for ws_val in (data["slug_b"], str(data["ws_b"])):
            r_denied = await client.get(f"/api/v1/resolve?kind=issue&ref=BETA-1&workspace={ws_val}")
            assert r_denied.status_code == 403
            assert r_denied.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 3. Multi-workspace authorized member: matching ?workspace= succeeds, mismatch rejected
    multi_principal = PrincipalContext(
        principal_id=data["multi_id"],
        workspace_id=data["ws_a"],
        credential_boundary=CredentialBoundary(
            workspace_allowlist=frozenset({data["ws_a"], data["ws_b"]}),
        ),
    )
    app_multi = _build_app(multi_principal, factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_multi), base_url="http://test"
    ) as client:
        # Authorized cross-workspace via ?workspace= opens properly scoped RLS session
        r_cross = await client.get(
            f"/api/v1/resolve?kind=issue&ref=BETA-1&workspace={data['slug_b']}"
        )
        assert r_cross.status_code == 200
        assert r_cross.json()["id"] == str(data["iss_b"])

        # Authorized via header only
        r_hdr_ok = await client.get(
            "/api/v1/resolve?kind=issue&ref=BETA-1",
            headers={"X-KB-Scope-Workspace": data["slug_b"]},
        )
        assert r_hdr_ok.status_code == 200
        assert r_hdr_ok.json()["id"] == str(data["iss_b"])

        # Mismatched query ?workspace= vs X-KB-Scope-Workspace header rejected
        r_mismatch = await client.get(
            f"/api/v1/resolve?kind=issue&ref=ALPH-1&workspace={data['slug_a']}",
            headers={"X-KB-Scope-Workspace": data["slug_b"]},
        )
        assert r_mismatch.status_code == 403
        assert r_mismatch.json()["code"] == "WORKSPACE_SCOPE_MISMATCH"

        # Whitespace-only query workspace falls back to header scope
        r_ws_blank = await client.get(
            "/api/v1/resolve?kind=issue&ref=BETA-1&workspace=%20%20",
            headers={"X-KB-Scope-Workspace": data["slug_b"]},
        )
        assert r_ws_blank.status_code == 200
        assert r_ws_blank.json()["id"] == str(data["iss_b"])


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_resolution_service_defense_in_depth_workspace_checks(
    kanban_app_factory: RLSSessionFactory,
    committed_db_session: AsyncSession,
) -> None:
    """ResolutionService.resolve validates workspace_ref, boundary, caller scope, and UUIDs."""
    data = await _seed_two_workspaces(committed_db_session)
    await committed_db_session.commit()

    factory = kanban_app_factory
    svc = ResolutionService()
    ctx_a = RLSContext(
        principal_id=data["alice_id"],
        workspace_id=data["ws_a"],
        token_scopes=("read",),
        aal_level=1,
    )
    async with factory.session(ctx_a) as rls_sess:
        # Control char / oversized workspace_ref rejected
        for bad_ws in ("ws\n1", "x" * 201):
            with pytest.raises(ProblemException) as exc_val:
                await svc.resolve(rls_sess, "issue", "ALPH-1", workspace_ref=bad_ws)
            assert exc_val.value.status == 422
            assert exc_val.value.code == "VALIDATION_FAILED"

        # caller_workspace_id != workspace_ref rejected (never silently overridden)
        with pytest.raises(ProblemException) as exc_mismatch:
            await svc.resolve(
                rls_sess,
                "issue",
                "BETA-1",
                caller_workspace_id=data["ws_a"],
                workspace_ref=str(data["ws_b"]),
            )
        assert exc_mismatch.value.status == 403
        assert exc_mismatch.value.code == "WORKSPACE_SCOPE_MISMATCH"

        # credential_boundary blocks disallowed workspace_ref
        boundary_a = CredentialBoundary(workspace_allowlist=frozenset({data["ws_a"]}))
        with pytest.raises(ProblemException) as exc_bnd:
            await svc.resolve(
                rls_sess,
                "issue",
                "BETA-1",
                workspace_ref=str(data["ws_b"]),
                credential_boundary=boundary_a,
            )
        assert exc_bnd.value.status == 403
        assert exc_bnd.value.code == "CREDENTIAL_SCOPE_VIOLATION"

        # credential_boundary blocks disallowed caller_workspace_id even without workspace_ref
        with pytest.raises(ProblemException) as exc_bnd_caller:
            await svc.resolve(
                rls_sess,
                "issue",
                "ALPH-1",
                caller_workspace_id=data["ws_b"],
                credential_boundary=boundary_a,
            )
        assert exc_bnd_caller.value.status == 403
        assert exc_bnd_caller.value.code == "CREDENTIAL_SCOPE_VIOLATION"

        # Project lookup by UUID enforces workspace_id filter
        with pytest.raises(ProblemException) as exc_proj_nf:
            await svc.resolve(
                rls_sess,
                "project",
                str(data["proj_b"]),
                caller_workspace_id=data["ws_a"],
            )
        assert exc_proj_nf.value.status == 404

        resolved_a = await svc.resolve(
            rls_sess,
            "project",
            str(data["proj_a"]),
            caller_workspace_id=data["ws_a"],
            credential_boundary=boundary_a,
        )
        assert resolved_a.id == data["proj_a"]


@pytest.mark.asyncio
async def test_resolve_effective_workspace_fallbacks_without_session_factory() -> None:
    """_resolve_effective_workspace never clears caller_ws_id when session_factory is absent."""
    ws_id = uuid.uuid4()
    pid = uuid.uuid4()
    principal = PrincipalContext(principal_id=pid, workspace_id=ws_id)
    fake_session: Any = SimpleNamespace(info={})

    # 1. Query ?workspace= with no session_factory stays pinned to principal.workspace_id
    req_query: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()),
        headers={},
    )
    caller_ws, ws_ref = await _resolve_effective_workspace(
        req_query, fake_session, principal, "other-ws"
    )
    assert caller_ws == ws_id
    assert ws_ref == "other-ws"

    # 2. Header X-KB-Scope-Workspace with no session_factory or scoped_workspace_id
    req_hdr: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()),
        headers={"x-kb-scope-workspace": "hdr-ws"},
    )
    caller_ws2, ws_ref2 = await _resolve_effective_workspace(req_hdr, fake_session, principal, None)
    assert caller_ws2 == ws_id
    assert ws_ref2 == "hdr-ws"

    # 3. Header X-KB-Scope-Workspace with session_factory and no scoped_workspace_id in info
    async def _empty_exec(*_args: object, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(scalar_one_or_none=lambda: None)

    class _DummyCtx:
        async def __aenter__(self) -> SimpleNamespace:
            return SimpleNamespace(execute=_empty_exec)

        async def __aexit__(self, *_exc: object) -> None:
            return None

    fake_factory: Any = SimpleNamespace(session=lambda _ctx: _DummyCtx())
    req_hdr_factory: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(session_factory=fake_factory)),
        scope={"headers": []},
        headers={"x-kb-scope-workspace": "unknown-slug"},
    )
    caller_ws3, ws_ref3 = await _resolve_effective_workspace(
        req_hdr_factory, fake_session, principal, None
    )
    assert caller_ws3 == ws_id
    assert ws_ref3 == "unknown-slug"

    # 4. Header X-KB-Scope-Workspace with pre-bound scoped_workspace_id in session.info
    bound_ws = uuid.uuid4()
    bound_session: Any = SimpleNamespace(info={"scoped_workspace_id": bound_ws})
    caller_ws4, ws_ref4 = await _resolve_effective_workspace(
        req_hdr, bound_session, principal, None
    )
    assert caller_ws4 == bound_ws
    assert ws_ref4 == "hdr-ws"
