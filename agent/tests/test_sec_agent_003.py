# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & regression tests for SEC-AGENT-003 (KAN-665).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   Legitimate caller with __Host-kb_csrf, matching object_id + project_id, project key
   lookup, and page object_id resolution succeeds with 200 SSE and app_rls_reader RAG.
2. Exploit / Bypass Closure (SEC-AGENT-003 Negative Security Invariants):
   - Cross-project bypass: EDIT on object_A in Project A + project_id=Project B -> 404.
   - Missing project VIEW when object EDIT exists -> 404.
   - Missing object_id and project_id -> 404.
   - Scoped CredentialBoundary (project_allowlist, workspace_allowlist, capability_mask),
     ephemeral_project_id, scoped_project_id, and OBO agent_principal_id enforced in both
     verify_sparkle_access and retrieve_context (via canonical bind_rls_context + SQL guard).
   - Fail-closed session guard when app.state.session_factory is None -> 503.
   - Legacy non-__Host- kb_csrf cookie-toss rejected with 403 CSRF_TOKEN_MISSING.
3. Environment & Mode Compatibility Parity:
   Direct RLSContext normalization in retrieve_context, mock-session fallback RLS binding,
   and offline FixtureLLMProvider parity.
4. Resource, Concurrency & Boundary Limits:
   Streaming 16 KiB body cap aborts chunked payloads without buffering beyond 16,384 bytes,
   enforces Content-Length header cap, handles non-digit Content-Length, and allows exact
   16,384-byte payloads.
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Self
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from starlette.requests import Request

from agent.asgi import create_agent_app
from agent.providers.router import ProviderRouter, RouteCandidate
from agent.sparkle.pipeline import SparkleRequest
from agent.sparkle.retrieval import retrieve_context
from agent.sparkle.router import (
    _MAX_BODY_BYTES,
    _read_bounded_body,
    verify_csrf,
    verify_sparkle_access,
)
from agent.testing.fixtures import FixtureLLMProvider, load_cassette
from database.rls.context import RLSContext
from database.session import RLSSessionFactory
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.auth.sessions.csrf import PRE_SESSION_ID, generate_csrf_token
from kanban.security.boundary import CredentialBoundary

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncEngine

_CASSETTES_DIR = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "ai"


class _StaticPrincipalResolver:
    def __init__(self, principal: PrincipalContext) -> None:
        self.principal = principal

    async def resolve(self, request: object) -> PrincipalContext:
        del request
        return self.principal


def _make_csrf_token() -> str:
    return generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)


def _setup_app(
    pg_worker_db: AsyncEngine,
    principal: PrincipalContext,
    cassette_name: str = "sparkle_fim_ok.yaml",
) -> tuple[FastAPI, FixtureLLMProvider]:
    app = create_agent_app()
    app.state.session_factory = RLSSessionFactory(pg_worker_db)
    app.state.principal_resolver = _StaticPrincipalResolver(principal)

    cas = load_cassette(_CASSETTES_DIR / cassette_name)
    provider = FixtureLLMProvider([cas])
    candidate = RouteCandidate(
        provider_config_id=uuid.uuid4(),
        provider=provider,
        residency_tier="fixture",
        priority=1,
    )
    app.state.provider_router = ProviderRouter(
        workspace_id=principal.workspace_id,
        candidates=[candidate],
        air_gap_mode=False,
    )
    return app, provider


async def _seed_two_projects_and_objects(pg_worker_db: AsyncEngine) -> dict[str, uuid.UUID]:
    """Seed workspace, Alice, Agent, Project A (editable), Project B (inaccessible), Project C."""
    ws_id = uuid.uuid4()
    alice_id = uuid.uuid4()
    agent_id = uuid.uuid4()
    proj_a = uuid.uuid4()
    proj_b = uuid.uuid4()
    proj_c = uuid.uuid4()
    doc_a = uuid.uuid4()
    page_a = uuid.uuid4()
    sticky_b = uuid.uuid4()
    doc_c = uuid.uuid4()

    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, 'WS-665')"),
            {"id": ws_id, "slug": f"ws-{ws_id.hex[:10]}"},
        )
        for pid, name, ptype in [
            (alice_id, "Alice", "USER"),
            (agent_id, "AgentBot", "AGENT"),
        ]:
            await conn.execute(
                text(
                    "SELECT register_object("
                    "  'user'::object_kind, :ws_id, NULL, :ckey, :name, :pid, :pid"
                    ")"
                ),
                {"ws_id": ws_id, "ckey": f"p-{pid.hex[:8]}", "name": name, "pid": pid},
            )
            await conn.execute(
                text(
                    "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
                    "VALUES (:id, :ws_id, :ptype, :name)"
                ),
                {"id": pid, "ws_id": ws_id, "ptype": ptype, "name": name},
            )
        await conn.execute(
            text("INSERT INTO users (id, workspace_id, email) VALUES (:id, :ws_id, :email)"),
            {"id": alice_id, "ws_id": ws_id, "email": f"alice-{alice_id.hex[:6]}@test.com"},
        )

        for pid, ident, pname in [
            (proj_a, "PRJA", "Project A"),
            (proj_b, "PRJB", "Project B"),
            (proj_c, "PRJC", "Project C"),
        ]:
            await conn.execute(
                text(
                    "SELECT register_object("
                    "  'project'::object_kind, :ws_id, NULL, :ident, :pname, :creator, :pid"
                    ")"
                ),
                {"ws_id": ws_id, "ident": ident, "pname": pname, "creator": alice_id, "pid": pid},
            )
            await conn.execute(
                text(
                    "INSERT INTO projects (id, workspace_id, identifier, name) "
                    "VALUES (:id, :ws, :ident, :pname)"
                ),
                {"id": pid, "ws": ws_id, "ident": ident, "pname": pname},
            )

        # Alice is MEMBER on Project A and Project C (NO access on Project B)
        for pid in (proj_a, proj_c):
            await conn.execute(
                text(
                    "INSERT INTO role_bindings "
                    "(workspace_id, principal_id, role, scope_type, project_id) "
                    "VALUES (:ws_id, :p_id, 'MEMBER', 'project', :proj_id)"
                ),
                {"ws_id": ws_id, "p_id": alice_id, "proj_id": pid},
            )

        # AgentBot only has MEMBER on Project A (NOT Project C)
        await conn.execute(
            text(
                "INSERT INTO role_bindings "
                "(workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:ws_id, :p_id, 'MEMBER', 'project', :proj_id)"
            ),
            {"ws_id": ws_id, "p_id": agent_id, "proj_id": proj_a},
        )

        # Doc + Page in Project A
        await conn.execute(
            text(
                "SELECT register_object("
                "  'doc'::object_kind, :ws_id, :proj_id, 'PRJA-DOC-1', 'Doc A', :creator, :id"
                ")"
            ),
            {"ws_id": ws_id, "proj_id": proj_a, "creator": alice_id, "id": doc_a},
        )
        await conn.execute(
            text(
                "INSERT INTO docs (id, workspace_id, project_id, title, body_markdown) "
                "VALUES (:id, :ws, :proj, 'Doc A', 'Project A architecture notes')"
            ),
            {"id": doc_a, "ws": ws_id, "proj": proj_a},
        )
        await conn.execute(
            text(
                "SELECT register_object("
                "  'page'::object_kind, :ws_id, :proj_id, 'PRJA-PG-1', 'Page A', :creator, :id"
                ")"
            ),
            {"ws_id": ws_id, "proj_id": proj_a, "creator": alice_id, "id": page_a},
        )
        await conn.execute(
            text(
                "INSERT INTO pages "
                "(id, workspace_id, doc_id, title, body_markdown, hierarchy_path) "
                "VALUES (:id, :ws, :doc_id, 'Page A', 'Page A spec', CAST(:hpath AS ltree))"
            ),
            {
                "id": page_a,
                "ws": ws_id,
                "doc_id": doc_a,
                "hpath": f"{doc_a.hex}.{page_a.hex}",
            },
        )

        # Sticky in Project B with canary
        await conn.execute(
            text(
                "SELECT register_object("
                "  'sticky'::object_kind, :ws_id, :proj_id, 'PRJB-STK-1', 'Sticky B', "
                "  :creator, :id"
                ")"
            ),
            {"ws_id": ws_id, "proj_id": proj_b, "creator": alice_id, "id": sticky_b},
        )
        await conn.execute(
            text(
                "INSERT INTO stickies (id, workspace_id, project_id, body_markdown) "
                "VALUES (:id, :ws, :proj, 'SEC-CANARY-9911 Secret Project B')"
            ),
            {"id": sticky_b, "ws": ws_id, "proj": proj_b},
        )

        # Doc in Project C
        await conn.execute(
            text(
                "SELECT register_object("
                "  'doc'::object_kind, :ws_id, :proj_id, 'PRJC-DOC-1', 'Doc C', :creator, :id"
                ")"
            ),
            {"ws_id": ws_id, "proj_id": proj_c, "creator": alice_id, "id": doc_c},
        )
        await conn.execute(
            text(
                "INSERT INTO docs (id, workspace_id, project_id, title, body_markdown) "
                "VALUES (:id, :ws, :proj, 'Doc C', 'Project C private notes')"
            ),
            {"id": doc_c, "ws": ws_id, "proj": proj_c},
        )

        vec_str = "[" + ",".join("0.0" for _ in range(384)) + "]"
        for obj_id, otype, pid in [
            (doc_a, "doc", proj_a),
            (sticky_b, "sticky", proj_b),
            (doc_c, "doc", proj_c),
        ]:
            await conn.execute(
                text(
                    "INSERT INTO object_embeddings ("
                    "  object_id, object_type, chunk_index, workspace_id, "
                    "  project_id, content_sha256, model_id, embedding"
                    ") VALUES ("
                    "  :oid, CAST(:otype AS object_kind), 0, :ws, :pid, :sha, 'mock', "
                    "  CAST(:vec AS vector)"
                    ")"
                ),
                {
                    "oid": obj_id,
                    "otype": otype,
                    "ws": ws_id,
                    "pid": pid,
                    "sha": hashlib.sha256(str(obj_id).encode()).digest(),
                    "vec": vec_str,
                },
            )

        await conn.execute(
            text("SELECT rebuild_effective_access_for_workspace(:ws_id)"),
            {"ws_id": ws_id},
        )

    return {
        "ws_id": ws_id,
        "alice_id": alice_id,
        "agent_id": agent_id,
        "proj_a": proj_a,
        "proj_b": proj_b,
        "proj_c": proj_c,
        "doc_a": doc_a,
        "page_a": page_a,
        "sticky_b": sticky_b,
        "doc_c": doc_c,
    }


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_003_happy_path_authorized_object_and_project(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 1: Authorized caller succeeds for matching object+project, project key, and page."""
    env = await _seed_two_projects_and_objects(pg_worker_db)
    principal = PrincipalContext(principal_id=env["alice_id"], workspace_id=env["ws_id"])
    app, _ = _setup_app(pg_worker_db, principal)
    csrf = _make_csrf_token()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"__Host-kb_csrf": csrf},
        headers={"X-CSRF-Token": csrf},
    ) as client:
        # Both project_id and matching object_id in Project A succeed
        res_both = await client.post(
            "/api/v1/sparkle/complete",
            json={
                "project_id": str(env["proj_a"]),
                "object_id": str(env["doc_a"]),
                "surface": "doc",
                "prefix": "def fn():\n    ",
                "suffix": "",
                "client_request_id": str(uuid.uuid4()),
            },
        )
        assert res_both.status_code == 200
        assert "event: completion\n" in res_both.text

        # Page object_id with project_id=None resolves owning doc.project_id
        res_page = await client.post(
            "/api/v1/sparkle/complete",
            json={
                "project_id": None,
                "object_id": str(env["page_a"]),
                "surface": "doc",
                "prefix": "def page_fn():\n    ",
                "suffix": "",
                "client_request_id": str(uuid.uuid4()),
            },
        )
        assert res_page.status_code == 200

        # Project key identifier string ("PRJA") resolves canonically
        res_key = await client.post(
            "/api/v1/sparkle/complete",
            json={
                "project_id": "PRJA",
                "surface": "doc",
                "prefix": "def key_fn():\n    ",
                "suffix": "",
                "client_request_id": str(uuid.uuid4()),
            },
        )
        assert res_key.status_code == 200

    # Retrieval returns Project A context under app_rls_reader
    snippets, status = await retrieve_context(
        project_id=env["proj_a"],
        query_vector=[0.0] * 384,
        principal_ctx=principal,
        session_factory=RLSSessionFactory(pg_worker_db),
    )
    assert status == "ok"
    assert any("Project A architecture notes" in s for s in snippets)


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-AGENT-003 Negative Security Invariants)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_003_cross_project_object_and_project_bypass_blocked(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2a: object_id in Project A + arbitrary project_id=Project B fails closed with 404."""
    env = await _seed_two_projects_and_objects(pg_worker_db)
    principal = PrincipalContext(principal_id=env["alice_id"], workspace_id=env["ws_id"])
    app, provider = _setup_app(pg_worker_db, principal)
    csrf = _make_csrf_token()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"__Host-kb_csrf": csrf},
        headers={"X-CSRF-Token": csrf},
    ) as client:
        # Exploit vector 1: editable doc_a (Project A) + inaccessible Project B UUID
        res_uuid = await client.post(
            "/api/v1/sparkle/complete",
            json={
                "project_id": str(env["proj_b"]),
                "object_id": str(env["doc_a"]),
                "surface": "doc",
                "prefix": "Steer RAG to Project B...",
                "suffix": "",
                "client_request_id": str(uuid.uuid4()),
            },
        )
        assert res_uuid.status_code == 404
        assert res_uuid.json()["code"] == "NOT_FOUND"

        # Exploit vector 2: editable doc_a (Project A) + inaccessible Project C (Alice CAN view C,
        # but doc_a does NOT belong to Project C -> object-to-project mismatch rejected!)
        res_mismatch = await client.post(
            "/api/v1/sparkle/complete",
            json={
                "project_id": str(env["proj_c"]),
                "object_id": str(env["doc_a"]),
                "surface": "doc",
                "prefix": "Cross-project mismatch...",
                "suffix": "",
                "client_request_id": str(uuid.uuid4()),
            },
        )
        assert res_mismatch.status_code == 404

        # Exploit vector 3: neither project_id nor object_id provided
        res_neither = await client.post(
            "/api/v1/sparkle/complete",
            json={
                "project_id": None,
                "object_id": None,
                "surface": "doc",
                "prefix": "Missing scope",
                "suffix": "",
                "client_request_id": str(uuid.uuid4()),
            },
        )
        assert res_neither.status_code == 404

    assert len(provider.call_log) == 0


@pytest.mark.asyncio
async def test_sec_agent_003_scoped_credentials_ephemeral_and_obo_enforced(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2b: CredentialBoundary, ephemeral_project_id, scoped_project_id, and OBO enforced."""
    env = await _seed_two_projects_and_objects(pg_worker_db)
    sf = RLSSessionFactory(pg_worker_db)

    # 1. CredentialBoundary pinning project_allowlist to Project A blocks Project C
    bound_a = CredentialBoundary(
        workspace_allowlist=frozenset({env["ws_id"]}),
        project_allowlist=frozenset({env["proj_a"]}),
        capability_mask=63,
    )
    p_bound_a = PrincipalContext(
        principal_id=env["alice_id"],
        workspace_id=env["ws_id"],
        credential_boundary=bound_a,
    )
    assert (
        await verify_sparkle_access(
            SparkleRequest(
                project_id=env["proj_a"],
                surface="doc",
                prefix="ok",
                client_request_id=uuid.uuid4(),
            ),
            p_bound_a,
            sf,
        )
        == env["proj_a"]
    )
    with pytest.raises(ProblemException) as exc_c:
        await verify_sparkle_access(
            SparkleRequest(
                project_id=env["proj_c"],
                surface="doc",
                prefix="blocked",
                client_request_id=uuid.uuid4(),
            ),
            p_bound_a,
            sf,
        )
    assert exc_c.value.status == 404

    snippets_c, status_c = await retrieve_context(
        project_id=env["proj_c"],
        query_vector=[0.0] * 384,
        principal_ctx=p_bound_a,
        session_factory=sf,
    )
    assert snippets_c == []
    assert status_c == "skipped"

    # 2. CredentialBoundary capability_mask=1 (VIEW-only, no EDIT bit 4) blocks object_id EDIT
    p_view_only = PrincipalContext(
        principal_id=env["alice_id"],
        workspace_id=env["ws_id"],
        credential_boundary=CredentialBoundary(
            workspace_allowlist=frozenset({env["ws_id"]}),
            project_allowlist=frozenset({env["proj_a"]}),
            capability_mask=1,
        ),
    )
    with pytest.raises(ProblemException) as exc_edit:
        await verify_sparkle_access(
            SparkleRequest(
                project_id=env["proj_a"],
                object_id=env["doc_a"],
                surface="doc",
                prefix="edit denied",
                client_request_id=uuid.uuid4(),
            ),
            p_view_only,
            sf,
        )
    assert exc_edit.value.status == 403

    # 3. capability_mask=0 and workspace_allowlist mismatch reject both access and retrieval
    p_zero_mask = PrincipalContext(
        principal_id=env["alice_id"],
        workspace_id=env["ws_id"],
        credential_boundary=CredentialBoundary(capability_mask=0),
    )
    with pytest.raises(ProblemException):
        await verify_sparkle_access(
            SparkleRequest(
                project_id=env["proj_a"],
                surface="doc",
                prefix="x",
                client_request_id=uuid.uuid4(),
            ),
            p_zero_mask,
            sf,
        )
    assert await retrieve_context(
        project_id=env["proj_a"],
        query_vector=[0.0] * 384,
        principal_ctx=p_zero_mask,
        session_factory=sf,
    ) == ([], "skipped")

    p_other_ws = PrincipalContext(
        principal_id=env["alice_id"],
        workspace_id=env["ws_id"],
        credential_boundary=CredentialBoundary(workspace_allowlist=frozenset({uuid.uuid4()})),
    )
    with pytest.raises(ProblemException):
        await verify_sparkle_access(
            SparkleRequest(
                project_id=env["proj_a"],
                surface="doc",
                prefix="x",
                client_request_id=uuid.uuid4(),
            ),
            p_other_ws,
            sf,
        )
    assert await retrieve_context(
        project_id=env["proj_a"],
        query_vector=[0.0] * 384,
        principal_ctx=p_other_ws,
        session_factory=sf,
    ) == ([], "skipped")

    # 4. ephemeral_project_id=Project A rejects Project C in both verify and retrieve_context
    p_eph = PrincipalContext(
        principal_id=env["alice_id"],
        workspace_id=env["ws_id"],
        ephemeral_project_id=env["proj_a"],
        read_only=True,
    )
    with pytest.raises(ProblemException):
        await verify_sparkle_access(
            SparkleRequest(
                project_id=env["proj_c"],
                surface="doc",
                prefix="x",
                client_request_id=uuid.uuid4(),
            ),
            p_eph,
            sf,
        )
    assert await retrieve_context(
        project_id=env["proj_c"],
        query_vector=[0.0] * 384,
        principal_ctx=p_eph,
        session_factory=sf,
    ) == ([], "skipped")

    # 5. scoped_project_id without explicit CredentialBoundary still confines to Project A
    p_scoped_only = PrincipalContext(
        principal_id=env["alice_id"],
        workspace_id=env["ws_id"],
        scoped_project_id=env["proj_a"],
    )
    with pytest.raises(ProblemException):
        await verify_sparkle_access(
            SparkleRequest(
                project_id=env["proj_c"],
                surface="doc",
                prefix="x",
                client_request_id=uuid.uuid4(),
            ),
            p_scoped_only,
            sf,
        )
    assert await retrieve_context(
        project_id=env["proj_c"],
        query_vector=[0.0] * 384,
        principal_ctx=p_scoped_only,
        session_factory=sf,
    ) == ([], "skipped")

    # 6. OBO agent_principal_id lacking Project C access fails closed in verify and retrieval
    p_obo = PrincipalContext(
        principal_id=env["alice_id"],
        workspace_id=env["ws_id"],
        agent_principal_id=env["agent_id"],
    )
    with pytest.raises(ProblemException):
        await verify_sparkle_access(
            SparkleRequest(
                project_id=env["proj_c"],
                surface="doc",
                prefix="x",
                client_request_id=uuid.uuid4(),
            ),
            p_obo,
            sf,
        )
    snippets_obo_c, status_obo_c = await retrieve_context(
        project_id=env["proj_c"],
        query_vector=[0.0] * 384,
        principal_ctx=p_obo,
        session_factory=sf,
    )
    assert snippets_obo_c == []
    assert status_obo_c == "empty"


@pytest.mark.asyncio
async def test_sec_agent_003_fail_closed_when_session_factory_none() -> None:
    """Case 2c: verify_sparkle_access and complete_sparkle fail closed (503) if no factory."""
    ws_id = uuid.uuid4()
    principal = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)
    req = SparkleRequest(
        project_id=uuid.uuid4(),
        surface="doc",
        prefix="hello",
        client_request_id=uuid.uuid4(),
    )

    with pytest.raises(ProblemException) as exc_info:
        await verify_sparkle_access(req, principal, None)
    assert exc_info.value.status == 503
    assert exc_info.value.code == "SERVICE_UNAVAILABLE"

    class _AllowAllRateLimiter:
        async def hit(self, _policy: object, _key: bytes) -> object:
            from kanban.security.ratelimit.base import RateLimitDecision  # noqa: PLC0415

            return RateLimitDecision(allowed=True, remaining=99, retry_after_seconds=0)

        async def reset(self, _policy: object, _key: bytes) -> None:
            return None

    app = create_agent_app()
    app.state.session_factory = None
    app.state.rate_limiter = _AllowAllRateLimiter()
    app.state.principal_resolver = _StaticPrincipalResolver(principal)
    csrf = _make_csrf_token()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"__Host-kb_csrf": csrf},
        headers={"X-CSRF-Token": csrf},
    ) as client:
        res = await client.post(
            "/api/v1/sparkle/complete",
            json={
                "project_id": str(uuid.uuid4()),
                "surface": "doc",
                "prefix": "def f(): ",
                "suffix": "",
                "client_request_id": str(uuid.uuid4()),
            },
        )
        assert res.status_code == 503
        assert res.json()["code"] == "SERVICE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_sec_agent_003_legacy_kb_csrf_cookie_rejected(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2d: Legacy non-__Host- kb_csrf cookie is rejected with 403 Forbidden."""
    env = await _seed_two_projects_and_objects(pg_worker_db)
    principal = PrincipalContext(principal_id=env["alice_id"], workspace_id=env["ws_id"])
    app, _ = _setup_app(pg_worker_db, principal)
    csrf = _make_csrf_token()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"kb_csrf": csrf},
        headers={"X-CSRF-Token": csrf},
    ) as client:
        res = await client.post(
            "/api/v1/sparkle/complete",
            json={
                "project_id": str(env["proj_a"]),
                "surface": "doc",
                "prefix": "def f(): ",
                "suffix": "",
                "client_request_id": str(uuid.uuid4()),
            },
        )
        assert res.status_code == 403
        assert res.json()["code"] in ("CSRF_TOKEN_MISSING", "CSRF_REJECTED")

    # Direct verify_csrf check with cookie_token=None and kb_csrf in raw Cookie header
    raw_req = Request(
        {
            "type": "http",
            "method": "POST",
            "headers": [(b"cookie", f"kb_csrf={csrf}".encode())],
        }
    )
    with pytest.raises(ProblemException) as exc_csrf:
        await verify_csrf(raw_req, x_csrf_token=csrf, cookie_token=None)
    assert exc_csrf.value.status == 403
    assert exc_csrf.value.code == "CSRF_TOKEN_MISSING"


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_003_rls_context_and_mock_session_parity(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 3: Direct RLSContext in retrieve_context and mock session fallback bind cleanly."""
    env = await _seed_two_projects_and_objects(pg_worker_db)
    sf = RLSSessionFactory(pg_worker_db)

    # 1. Direct RLSContext with read_only=False is promoted to read_only=True
    rls_rw = RLSContext(principal_id=env["alice_id"], workspace_id=env["ws_id"], read_only=False)
    snippets, status = await retrieve_context(
        project_id=env["proj_a"],
        query_vector=[0.0] * 384,
        principal_ctx=rls_rw,
        session_factory=sf,
    )
    assert status == "ok"
    assert len(snippets) >= 1

    # 2. Direct RLSContext with read_only=True already set passes through
    rls_ro = RLSContext(
        principal_id=env["alice_id"],
        workspace_id=env["ws_id"],
        read_only=True,
    )
    snippets_ro, status_ro = await retrieve_context(
        project_id=env["proj_a"],
        query_vector=[0.0] * 384,
        principal_ctx=rls_ro,
        session_factory=sf,
    )
    assert status_ro == "ok"
    assert len(snippets_ro) >= 1

    # 3. Mock session without in_transaction() binds full RLS GUCs via fallback path
    class _LegacyMockSession:
        def __init__(self) -> None:
            self.info: dict[str, object] = {}
            self.executed_sql: list[str] = []

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> None:
            pass

        def begin(self) -> _LegacyMockSession:
            return self

        async def execute(self, stmt: object, params: object = None) -> MagicMock:
            del params
            self.executed_sql.append(str(stmt))
            res = MagicMock()
            res.scalar_one_or_none.return_value = 1
            return res

    mock_sess = _LegacyMockSession()
    p_ro = PrincipalContext(
        principal_id=env["alice_id"],
        workspace_id=env["ws_id"],
        read_only=True,
        scoped_project_id=env["proj_a"],
    )
    resolved = await verify_sparkle_access(
        SparkleRequest(
            project_id=env["proj_a"],
            surface="doc",
            prefix="ok",
            client_request_id=uuid.uuid4(),
        ),
        p_ro,
        lambda: mock_sess,
    )
    assert resolved == env["proj_a"]
    assert mock_sess.info["rls_bound"] is True
    assert any("SET LOCAL TRANSACTION READ ONLY" in s for s in mock_sess.executed_sql)
    assert any("app.credential_projects" in s for s in mock_sess.executed_sql)


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_003_streaming_body_cap_and_exact_boundary() -> None:
    """Case 4: _read_bounded_body aborts chunked payloads >16 KiB without reading trap chunk."""
    trap_read = False

    def _make_mock_request(
        chunks: list[bytes],
        headers: dict[str, str] | None = None,
    ) -> Request:
        req = MagicMock(spec=Request)
        req.headers = headers or {}
        req.body = AsyncMock(
            side_effect=AssertionError("complete_sparkle must stream, not call request.body()")
        )

        async def _stream() -> AsyncIterator[bytes]:
            nonlocal trap_read
            for ch in chunks:
                if ch == b"TRAP":
                    trap_read = True
                    msg = "Must abort stream immediately once 16 KiB cap is exceeded"
                    raise AssertionError(msg)
                yield ch

        req.stream = _stream
        return req

    # 1. Chunked request (no Content-Length) exceeding 16384 bytes aborts before trap chunk
    req_over = _make_mock_request([b"A" * 8192, b"B" * 8193, b"TRAP"])
    with pytest.raises(ProblemException) as exc_over:
        await _read_bounded_body(req_over, _MAX_BODY_BYTES)
    assert exc_over.value.status == 413
    assert exc_over.value.code == "PAYLOAD_TOO_LARGE"
    assert trap_read is False

    # 2. Oversized Content-Length header aborts before reading ANY stream chunk
    req_cl_over = _make_mock_request(
        [b"TRAP"],
        headers={"content-length": str(_MAX_BODY_BYTES + 1)},
    )
    with pytest.raises(ProblemException) as exc_cl:
        await _read_bounded_body(req_cl_over, _MAX_BODY_BYTES)
    assert exc_cl.value.status == 413
    assert trap_read is False

    # 3. Exact 16,384-byte chunked payload succeeds
    req_exact = _make_mock_request(
        [b"X" * 8192, b"Y" * 8192],
        headers={"content-length": "not-a-number"},
    )
    body = await _read_bounded_body(req_exact, _MAX_BODY_BYTES)
    assert len(body) == _MAX_BODY_BYTES
