# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-795 (SEC-RLTIME-005).

Covers:
1. Authorized Happy-Path Non-Regression (Positive): session, write, agent:write,
   admin:write, and admin:destructive tokens mutate notifications & subscriptions with
   exact wire DTOs and status codes; read-only tokens can still GET notifications/subs.
2. Exploit / Bypass Closure (CWE-863): read-only tokens ('read', 'agent:read',
   'admin:read', 'docs:read', 'docs:write', 'comment', 'share', empty, unknown),
   read_only=True, and ephemeral tokens fail closed with 403 INSUFFICIENT_SCOPE on
   POST /notifications/*/read, POST /notifications/read-all, and PUT/PATCH/DELETE
   /issues/*/subscription; mark_all_read with x-kb-scope-workspace targets and emits
   OutboxEvent.workspace_id using active RLS workspace under kanban_app FORCE RLS.
3. Environment & Mode Compatibility Parity: standalone and production ASGI parity plus
   _resolve_active_workspace_id GUC/zero-UUID/invalid-UUID fallback paths.
4. Resource, Concurrency & Boundary Limits: mark_all_read marked==0 skips outbox emit,
   non-owner notification read returns 404, and SAVEPOINT-isolated FORCE RLS parity.
"""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, Literal

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from database.models import Notification, OutboxEvent
from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.app import create_app
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.services.notifications import (
    _resolve_active_workspace_id,
    ensure_write_scope,
    mark_all_read,
    mark_notification_read,
)
from kanban.settings import Settings
from kanban.tests.realtime.conftest import create_realtime_test_fixtures

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


class _MutableResolver:
    """Principal resolver whose active PrincipalContext can be switched per request."""

    def __init__(self) -> None:
        self.principal: PrincipalContext | None = None

    async def resolve(self, request: Any) -> PrincipalContext | None:  # noqa: ANN401
        del request
        return self.principal


@asynccontextmanager
async def _build_http_client(
    pg_worker_db: AsyncEngine,
    *,
    deployment_mode: Literal["standalone", "production"] = "production",
) -> AsyncIterator[tuple[httpx.AsyncClient, _MutableResolver, RLSSessionFactory]]:
    """Build an ASGI httpx client running against kanban_app with FORCE RLS active."""
    db_name = pg_worker_db.url.database or "kanban_test_master"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=4,
        max_overflow=0,
    )
    app_factory = RLSSessionFactory(app_engine)
    resolver = _MutableResolver()
    settings = Settings(
        deployment_mode=deployment_mode,
        public_base_url="https://kanban.example",
        standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
    )
    app = create_app(settings)
    app.state.session_factory = app_factory
    app.state.rate_limiter = build_rate_limiter(engine=app_engine)
    app.state.principal_resolver = resolver
    csrf_token = generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers={CSRF_HEADER_NAME: csrf_token},
            cookies={CSRF_COOKIE_NAME: csrf_token},
        ) as client:
            yield client, resolver, RLSSessionFactory(pg_worker_db)
    finally:
        await app_engine.dispose()


async def _seed_notification(
    session: AsyncSession,
    ws_id: uuid.UUID,
    recipient_id: uuid.UUID,
    issue_id: uuid.UUID,
) -> uuid.UUID:
    """Insert an unread notification row and return its UUID."""
    nid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO notifications "
            "(id, workspace_id, recipient_principal_id, issue_id, activity_record_id, event_type) "
            "VALUES (:id, :ws_id, :rid, :iid, :act_id, 'COMMENT_CREATED')"
        ),
        {
            "act_id": uuid.uuid4(),
            "id": nid,
            "iid": issue_id,
            "rid": recipient_id,
            "ws_id": ws_id,
        },
    )
    return nid


async def _provision_second_workspace(
    session: AsyncSession,
) -> tuple[uuid.UUID, str, uuid.UUID, uuid.UUID]:
    """Create a second workspace, a local WORKSPACE_ADMIN, and a project/issue."""
    ws2_id = uuid.uuid4()
    ws2_slug = f"ws2-{ws2_id.hex[:8]}"
    ws2_admin_id = uuid.uuid4()
    proj2_id = uuid.uuid4()
    issue2_id = uuid.uuid4()

    await session.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, 'Scoped Workspace')"),
        {"id": ws2_id, "slug": ws2_slug},
    )
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws_id, 'WS2 Admin', 'ACTIVE')"
        ),
        {"id": ws2_admin_id, "ws_id": ws2_id},
    )
    await session.execute(
        text(
            "SELECT register_object("
            "'user'::object_kind, :ws_id, NULL, :ckey, 'WS2 Admin', :uid, :uid"
            ")"
        ),
        {"ckey": f"usr-{ws2_admin_id.hex}", "uid": ws2_admin_id, "ws_id": ws2_id},
    )
    await session.execute(
        text(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES (:id, 'user', 'USER', :ws_id, 'ws2admin@example.com')"
        ),
        {"id": ws2_admin_id, "ws_id": ws2_id},
    )
    await session.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws_id, :pid, 'WORKSPACE_ADMIN', 'workspace', NULL)"
        ),
        {"pid": ws2_admin_id, "ws_id": ws2_id},
    )
    await session.execute(
        text(
            "SELECT register_object("
            "'project'::object_kind, :ws_id, NULL, 'WSB', 'WSB Project', :aid, :pid"
            ")"
        ),
        {"aid": ws2_admin_id, "pid": proj2_id, "ws_id": ws2_id},
    )
    await session.execute(
        text(
            "INSERT INTO projects (id, object_type, workspace_id, identifier, name) "
            "VALUES (:id, 'project', :ws_id, 'WSB', 'WSB Project')"
        ),
        {"id": proj2_id, "ws_id": ws2_id},
    )
    seq_id = await session.scalar(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj2_id})
    await session.execute(
        text(
            "SELECT register_object("
            "'issue'::object_kind, :ws_id, :pid, 'WSB-1', 'WS2 Issue', :aid, :iid"
            ")"
        ),
        {"aid": ws2_admin_id, "iid": issue2_id, "pid": proj2_id, "ws_id": ws2_id},
    )
    state_id = (
        await session.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :pid AND is_default"),
            {"pid": proj2_id},
        )
    ).scalar_one()
    priority_id = (
        await session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :pid AND is_default"),
            {"pid": proj2_id},
        )
    ).scalar_one()
    await session.execute(
        text(
            "INSERT INTO issues ("
            "  id, object_type, workspace_id, project_id, sequence_id, summary, "
            "  state_id, priority_id, created_by_id, original_created_by_id, "
            "  ancestry_path, board_rank"
            ") VALUES ("
            "  :iid, 'issue', :ws_id, :pid, :seq, 'WS2 Issue', "
            "  :state_id, :priority_id, :aid, :aid, text2ltree(:path_str), '0|hzzzzz:'"
            ")"
        ),
        {
            "aid": ws2_admin_id,
            "iid": issue2_id,
            "path_str": str(issue2_id).replace("-", ""),
            "pid": proj2_id,
            "priority_id": priority_id,
            "seq": seq_id,
            "state_id": state_id,
            "ws_id": ws2_id,
        },
    )
    return ws2_id, ws2_slug, ws2_admin_id, issue2_id


@pytest.mark.asyncio
async def test_sec_rltime_005_authorized_happy_path_write_scopes_and_contracts(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 1: Permitted write scopes mutate notifications & subscriptions cleanly."""
    async with _build_http_client(pg_worker_db) as (client, resolver, factory):
        fixtures = await create_realtime_test_fixtures(factory)
        ws_id = fixtures["ws_id"]
        admin_id = fixtures["admin_id"]
        issue_id = fixtures["issue_id"]

        ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
        async with factory.session(ctx) as session:
            notif_ids = [
                await _seed_notification(session, ws_id, admin_id, issue_id) for _ in range(5)
            ]

        # Verify each allowed write scope works for notification & subscription mutations
        allowed_scopes = (
            ("session",),
            ("write",),
            ("agent:write",),
            ("admin:write",),
            ("admin:destructive",),
        )
        for idx, scopes in enumerate(allowed_scopes):
            resolver.principal = PrincipalContext(
                principal_id=admin_id,
                workspace_id=ws_id,
                token_scopes=scopes,
            )
            r_mark = await client.post(f"/api/v1/notifications/{notif_ids[idx]}/read")
            assert r_mark.status_code == 204, r_mark.text

            r_put = await client.put(f"/api/v1/issues/{issue_id}/subscription")
            assert r_put.status_code == 200, r_put.text
            assert r_put.json()["subscribed"] is True

            r_patch = await client.patch(
                f"/api/v1/issues/{issue_id}/subscription",
                json={"muted_event_types": ["COMMENT_CREATED"]},
            )
            assert r_patch.status_code == 200, r_patch.text
            assert r_patch.json()["muted_event_types"] == ["COMMENT_CREATED"]

            r_del = await client.delete(f"/api/v1/issues/{issue_id}/subscription")
            assert r_del.status_code == 204, r_del.text

        # Seed two more unread notifications -> POST /notifications/read-all succeeds with 2
        async with factory.session(ctx) as session:
            await _seed_notification(session, ws_id, admin_id, issue_id)
            await _seed_notification(session, ws_id, admin_id, issue_id)

        resolver.principal = PrincipalContext(
            principal_id=admin_id, workspace_id=ws_id, token_scopes=("write",)
        )
        r_all = await client.post("/api/v1/notifications/read-all")
        assert r_all.status_code == 200, r_all.text
        assert r_all.json() == {"marked": 2}

        # Read-only scoped tokens retain GET access on /notifications & /subscription
        resolver.principal = PrincipalContext(
            principal_id=admin_id, workspace_id=ws_id, token_scopes=("read",), read_only=True
        )
        r_get_n = await client.get("/api/v1/notifications")
        assert r_get_n.status_code == 200
        r_get_s = await client.get(f"/api/v1/issues/{issue_id}/subscription")
        assert r_get_s.status_code == 200
        assert r_get_s.json()["subscribed"] is False


@pytest.mark.asyncio
async def test_sec_rltime_005_exploit_closure_readonly_scopes_and_workspace_mismatch(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2: Block read-only/unprivileged mutations and fix mark_all_read workspace scope."""
    async with _build_http_client(pg_worker_db) as (client, resolver, factory):
        fixtures = await create_realtime_test_fixtures(factory)
        ws1_id = fixtures["ws_id"]
        admin_id = fixtures["admin_id"]
        proj1_id = fixtures["proj_id"]
        issue1_id = fixtures["issue_id"]

        ctx1 = RLSContext(principal_id=admin_id, workspace_id=ws1_id, aal_level=1)
        async with factory.session(ctx1) as session:
            n_ws1 = await _seed_notification(session, ws1_id, admin_id, issue1_id)
            ws2_id, ws2_slug, ws2_admin_id, issue2_id = await _provision_second_workspace(session)

        ctx2 = RLSContext(principal_id=ws2_admin_id, workspace_id=ws2_id, aal_level=1)
        async with factory.session(ctx2) as session:
            n_ws2_a = await _seed_notification(session, ws2_id, ws2_admin_id, issue2_id)
            n_ws2_b = await _seed_notification(session, ws2_id, ws2_admin_id, issue2_id)

        # Activate a subscription in ws1 using a legitimate write token
        resolver.principal = PrincipalContext(
            principal_id=admin_id, workspace_id=ws1_id, token_scopes=("session",)
        )
        assert (await client.put(f"/api/v1/issues/{issue1_id}/subscription")).status_code == 200

        # Exploit A: Read-only/non-write/ephemeral callers cannot mutate notifications or subs
        blocked_contexts = [
            PrincipalContext(principal_id=admin_id, workspace_id=ws1_id, token_scopes=("read",)),
            PrincipalContext(
                principal_id=admin_id, workspace_id=ws1_id, token_scopes=("agent:read",)
            ),
            PrincipalContext(
                principal_id=admin_id, workspace_id=ws1_id, token_scopes=("admin:read",)
            ),
            PrincipalContext(
                principal_id=admin_id, workspace_id=ws1_id, token_scopes=("docs:read",)
            ),
            PrincipalContext(
                principal_id=admin_id, workspace_id=ws1_id, token_scopes=("docs:write",)
            ),
            PrincipalContext(principal_id=admin_id, workspace_id=ws1_id, token_scopes=("comment",)),
            PrincipalContext(principal_id=admin_id, workspace_id=ws1_id, token_scopes=("share",)),
            PrincipalContext(principal_id=admin_id, workspace_id=ws1_id, token_scopes=()),
            PrincipalContext(
                principal_id=admin_id,
                workspace_id=ws1_id,
                token_scopes=("session",),
                read_only=True,
            ),
            PrincipalContext(
                principal_id=admin_id,
                workspace_id=ws1_id,
                token_scopes=("write",),
                ephemeral_project_id=proj1_id,
            ),
        ]
        for bad_ctx in blocked_contexts:
            resolver.principal = bad_ctx
            for method, path, body in (
                ("POST", f"/api/v1/notifications/{n_ws1}/read", None),
                ("POST", "/api/v1/notifications/read-all", None),
                ("PUT", f"/api/v1/issues/{issue1_id}/subscription", None),
                (
                    "PATCH",
                    f"/api/v1/issues/{issue1_id}/subscription",
                    {"muted_event_types": ["COMMENT_CREATED"]},
                ),
                ("DELETE", f"/api/v1/issues/{issue1_id}/subscription", None),
            ):
                resp = await client.request(method, path, json=body)
                assert resp.status_code == 403, (bad_ctx.token_scopes, method, path, resp.text)
                assert resp.json()["code"] == "INSUFFICIENT_SCOPE"

        # Verify zero mutations occurred in ws1
        async with factory.session(ctx1) as session:
            notif_row = (
                await session.execute(select(Notification).where(Notification.id == n_ws1))
            ).scalar_one()
            assert notif_row.read_at is None
            with pytest.raises(ProblemException) as exc_svc_one:
                await mark_notification_read(session, blocked_contexts[0], n_ws1)
            assert exc_svc_one.value.code == "INSUFFICIENT_SCOPE"
            with pytest.raises(ProblemException) as exc_svc_all:
                await mark_all_read(session, blocked_contexts[0])
            assert exc_svc_all.value.code == "INSUFFICIENT_SCOPE"

        # Exploit B: caller.workspace_id == ws1_id with x-kb-scope-workspace: ws2_slug
        # Must succeed under kanban_app FORCE RLS and emit OutboxEvent with workspace_id=ws2_id
        resolver.principal = PrincipalContext(
            principal_id=ws2_admin_id, workspace_id=ws1_id, token_scopes=("session",)
        )
        r_scoped = await client.post(
            "/api/v1/notifications/read-all",
            headers={"x-kb-scope-workspace": ws2_slug},
        )
        assert r_scoped.status_code == 200, r_scoped.text
        assert r_scoped.json() == {"marked": 2}

        async with factory.session(ctx1) as session:
            ws1_unread = (
                await session.execute(select(Notification).where(Notification.id == n_ws1))
            ).scalar_one()
            assert ws1_unread.read_at is None

        async with factory.session(ctx2) as session:
            ws2_notifs = (
                (
                    await session.execute(
                        select(Notification).where(Notification.id.in_([n_ws2_a, n_ws2_b]))
                    )
                )
                .scalars()
                .all()
            )
            assert all(row.read_at is not None for row in ws2_notifs)
            ws2_outbox = (
                (
                    await session.execute(
                        select(OutboxEvent).where(
                            OutboxEvent.workspace_id == ws2_id,
                            OutboxEvent.topic == "notification.read_all",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(ws2_outbox) == 1
            assert ws2_outbox[0].payload["marked_count"] == 2


@pytest.mark.asyncio
async def test_sec_rltime_005_mode_parity_standalone_production_and_guc_resolution(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 3: Standalone/production mode parity and _resolve_active_workspace_id fallbacks."""
    mode: Literal["standalone", "production"]
    for mode in ("standalone", "production"):
        async with _build_http_client(pg_worker_db, deployment_mode=mode) as (
            client,
            resolver,
            factory,
        ):
            fixtures = await create_realtime_test_fixtures(factory)
            ws_id = fixtures["ws_id"]
            admin_id = fixtures["admin_id"]
            issue_id = fixtures["issue_id"]

            ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
            async with factory.session(ctx) as session:
                await _seed_notification(session, ws_id, admin_id, issue_id)

            resolver.principal = PrincipalContext(
                principal_id=admin_id, workspace_id=ws_id, token_scopes=("agent:read",)
            )
            assert (await client.post("/api/v1/notifications/read-all")).status_code == 403
            assert (await client.put(f"/api/v1/issues/{issue_id}/subscription")).status_code == 403

            resolver.principal = PrincipalContext(
                principal_id=admin_id, workspace_id=ws_id, token_scopes=("agent:write",)
            )
            r_ok = await client.post("/api/v1/notifications/read-all")
            assert r_ok.status_code == 200
            assert r_ok.json() == {"marked": 1}

    # Direct _resolve_active_workspace_id GUC fallback checks (without rls_context)
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx) as session:
        session.info.pop("rls_context", None)
        caller = PrincipalContext(
            principal_id=admin_id, workspace_id=uuid.uuid4(), token_scopes=("session",)
        )
        assert await _resolve_active_workspace_id(session, caller) == ws_id

        await session.execute(text("SELECT set_config('app.workspace_id', 'not-a-uuid', true)"))
        assert await _resolve_active_workspace_id(session, caller) == caller.workspace_id

        await session.execute(
            text("SELECT set_config('app.workspace_id', :zero_ws, true)"),
            {"zero_ws": str(uuid.UUID(int=0))},
        )
        assert await _resolve_active_workspace_id(session, caller) == caller.workspace_id


@pytest.mark.asyncio
async def test_sec_rltime_005_boundaries_rls_mark_all_zero_and_empty_scopes(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 4: mark_all_read zero-count boundary, mixed scopes, and RLS ownership checks."""
    factory = RLSSessionFactory(pg_worker_db)
    fixtures = await create_realtime_test_fixtures(factory)
    ws_id = fixtures["ws_id"]
    admin_id = fixtures["admin_id"]
    maya_id = fixtures["maya_id"]
    issue_id = fixtures["issue_id"]

    ctx_admin = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    async with factory.session(ctx_admin) as session:
        admin_notif = await _seed_notification(session, ws_id, admin_id, issue_id)
        maya_notif = await _seed_notification(session, ws_id, maya_id, issue_id)

        # Mixed scopes including 'write' pass ensure_write_scope cleanly
        mixed_caller = PrincipalContext(
            principal_id=admin_id,
            workspace_id=ws_id,
            token_scopes=("read", "write"),
        )
        assert ensure_write_scope(mixed_caller) is mixed_caller

        # Non-owner cannot mark another user's notification read (404 anti-enumeration)
        with pytest.raises(ProblemException) as exc_other:
            await mark_notification_read(session, mixed_caller, maya_notif)
        assert exc_other.value.status == 404

        # mark_all_read marks admin_notif (1), then subsequent mark_all_read marks 0 without outbox
        assert await mark_all_read(session, mixed_caller) == 1
        assert await mark_all_read(session, mixed_caller) == 0

        # Idempotent read on already-read notification emits no duplicate outbox row
        await mark_notification_read(session, mixed_caller, admin_notif)

        rows = (
            (
                await session.execute(
                    select(OutboxEvent).where(
                        OutboxEvent.workspace_id == ws_id,
                        OutboxEvent.topic == "notification.read_all",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
