# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-706 (SEC-AUTH-013, CWE-863).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - Regular personal MCP API keys (kb_agt_*) and browser session cookies continue to
     authenticate REST /api/v1/* endpoints cleanly through SessionCookieResolver
   - Ephemeral hook tokens (kb_agt_eph_*) and canary validation tokens (kb_agt_val_*)
     continue to work through MCP gateway consuming introspection (surface="agent"/"docs")
2. Exploit / Bypass Closure (SEC-AUTH-013 Negative Security Invariant):
   - Presenting kb_agt_eph_*, kb_eat_*, or kb_agt_val_* via Authorization: Bearer or
     X-KB-Subject-Token (even with ambient session cookie) on REST endpoints fails closed (401)
   - Defense-in-depth rejects mocked active results with token_kind in ('ephemeral', 'validation')
   - Calling introspect_subject_token or introspect_and_consume_ephemeral_token with
     surface=None or surface="admin" returns active=False (SURFACE_KEY_MISMATCH)
3. Environment & Mode Compatibility Parity:
   - OAuth2 JWT + X-KB-Scope-Workspace and fallback workspace resolution stay intact on REST
   - Ephemeral docs surface vs validation agent-only surface enforcement parity
4. Resource & Boundary Limits:
   - Oversized prefixed tokens fail before opening DB sessions or calling introspection
   - Concurrent mixed valid API key, ephemeral, and validation REST probes stay isolated
"""

from __future__ import annotations

import asyncio
import base64
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from joserfc import jwt as joserfc_jwt
from sqlalchemy import text
from starlette.requests import Request as StarletteRequest

from database.session import RLSContext
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME, encode_session_cookie
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.oauth.jwt import _get_signing_eckey
from kanban.security.ephemeral_mcp_tokens import (
    introspect_and_consume_ephemeral_token,
    mint_ephemeral_token,
)
from kanban.security.mcp_keys import (
    McpIntrospectionResult,
    introspect_subject_token,
    mint_mcp_api_key,
)
from kanban.security.permissions import Capability
from kanban.security.validation_mcp_tokens import get_validation_probe_store
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_role_binding,
    create_agent,
    create_project,
    rebuild_era,
)
from kanban.tests.security.test_internal_route_isolation import seed_bound_execution

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastapi import FastAPI

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _get_app(api_env: ApiEnv) -> FastAPI:
    return api_env.client._transport.app  # type: ignore[attr-defined,no-any-return]  # noqa: SLF001


pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test key material for session & JWT signing."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "standalone")
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "http://test")


async def _bind_admin_and_mint_key(
    api_env: ApiEnv,
    user: SeededUser,
) -> str:
    ctx = RLSContext(principal_id=user.id, workspace_id=user.workspace_id, aal_level=2)
    async with _get_app(api_env).state.session_factory.session(ctx) as db_s:
        _key, raw_key = await mint_mcp_api_key(
            db_s,
            principal_id=user.id,
            created_by_id=user.id,
            surface="agent",
            scopes=["agent:read"],
            workspace_id=user.workspace_id,
            scope_tier="workspace",
            owner_kind="personal_user",
            caller_aal_level=2,
            label="SEC-AUTH-013 Valid REST Key",
        )
        await db_s.commit()
    return raw_key


async def _seed_ephemeral_token(
    api_env: ApiEnv,
    user: SeededUser,
    *,
    max_calls: int = 5,
) -> tuple[uuid.UUID, str]:
    agent_id = await create_agent(api_env.seed, user.workspace_id, display_name="eph-agent-013")
    proj_id = await create_project(
        api_env.seed,
        user.workspace_id,
        identifier=f"E{uuid.uuid4().hex[:3].upper()}",
        name="Eph Project",
        created_by_id=user.id,
    )
    await add_acl_entry(
        api_env.seed,
        user.workspace_id,
        proj_id,
        user.id,
        effect="ALLOW",
        capability_mask=Capability.VIEW,
    )
    await add_acl_entry(
        api_env.seed,
        user.workspace_id,
        proj_id,
        agent_id,
        effect="ALLOW",
        capability_mask=Capability.VIEW,
    )
    await add_role_binding(
        api_env.seed, user.workspace_id, agent_id, role="WORKSPACE_MEMBER", scope_type="workspace"
    )
    await rebuild_era(api_env.seed, user.workspace_id)
    exec_id = await seed_bound_execution(
        api_env.seed,
        ws_id=user.workspace_id,
        proj_id=proj_id,
        invoking_principal_id=user.id,
        agent_principal_id=agent_id,
    )
    await api_env.seed.commit()
    ctx = RLSContext(principal_id=user.id, workspace_id=user.workspace_id, aal_level=2)
    async with _get_app(api_env).state.session_factory.session(ctx) as db_s:
        _rec, token = await mint_ephemeral_token(
            db_s,
            workspace_id=user.workspace_id,
            execution_id=exec_id,
            invoking_principal_id=user.id,
            agent_principal_id=agent_id,
            project_id=proj_id,
            allowed_tools=["search_tickets", "read_ticket", "search_knowledge"],
            ttl_seconds=120,
            max_calls=max_calls,
        )
        await db_s.commit()
    return proj_id, token


def _install_real_resolver(api_env: ApiEnv) -> SessionService:
    app = _get_app(api_env)
    sess_svc = getattr(app.state, "session_service", None)
    if not isinstance(sess_svc, SessionService):
        sess_svc = SessionService(b"s" * 32)
        app.state.session_service = sess_svc
    real_resolver = SessionCookieResolver(sess_svc, app.state.session_factory)
    api_env.resolver.resolve = real_resolver.resolve  # type: ignore[method-assign]
    api_env.resolver.principal = None
    return sess_svc


@pytest.mark.asyncio
async def test_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Regular API keys/cookies work on REST; ephemeral/validation work via MCP surface path."""
    member = await make_user("s13_happy", workspace_role="WORKSPACE_ADMIN")
    valid_api_key = await _bind_admin_and_mint_key(api_env, member)
    _proj_id, eph_token = await _seed_ephemeral_token(api_env, member, max_calls=3)

    sess_svc = _install_real_resolver(api_env)

    # 1. Valid MCP API key resolves cleanly via Bearer and X-KB-Subject-Token on REST.
    r_bearer = await api_env.client.get(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {valid_api_key}"},
    )
    assert r_bearer.status_code == 200, r_bearer.text

    r_subj = await api_env.client.get(
        "/api/v1/workspaces",
        headers={"X-KB-Subject-Token": valid_api_key},
    )
    assert r_subj.status_code == 200, r_subj.text

    # 2. Valid browser session cookie resolves cleanly on REST.
    async with _get_app(api_env).state.session_factory.session(
        RLSContext(principal_id=member.id, workspace_id=member.workspace_id, aal_level=2)
    ) as db_s:
        issued = await sess_svc.create_after_login(
            db_s,
            principal_id=member.id,
            workspace_id=member.workspace_id,
            aal_level=2,
        )
        await db_s.commit()
    cookie_pair = f"{SESSION_COOKIE_NAME}={issued.cookie_val}"
    r_cookie = await api_env.client.get(
        "/api/v1/workspaces",
        headers={"Cookie": cookie_pair},
    )
    assert r_cookie.status_code == 200, r_cookie.text

    # 3. MCP surface-scoped introspection for ephemeral and canary validation tokens works.
    eph_mcp = await introspect_subject_token(
        api_env.seed,
        eph_token,
        surface="agent",
        consume_call=True,
        tool_name="read_ticket",
    )
    assert eph_mcp.active is True
    assert eph_mcp.calls_used == 1

    val_store = get_validation_probe_store()
    val_rec, val_buf = val_store.mint(
        challenge_nonce="nonce-013-ok",
        workspace_id=member.workspace_id,
        principal_id=member.id,
    )
    try:
        val_tok = bytes(val_buf).decode("ascii")
        val_mcp = await introspect_subject_token(
            None,
            val_tok,
            surface="agent",
            consume_call=True,
            tool_name="kanban_validation_ping",
            tool_arguments={"echo_nonce": "nonce-013-ok"},
        )
        assert val_mcp.active is True
        assert val_mcp.calls_used == 1
    finally:
        val_buf[:] = b"\x00" * len(val_buf)
        val_store.revoke(val_rec.token_sha256)


@pytest.mark.asyncio
async def test_exploit_and_bypass_closure(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Ephemeral and canary tokens are rejected on REST without consuming/bypassing budgets."""
    admin = await make_user("s13_exploit", workspace_role="WORKSPACE_ADMIN")
    _proj_id, eph_token = await _seed_ephemeral_token(api_env, admin, max_calls=2)
    sess_svc = _install_real_resolver(api_env)

    # Seed ambient session cookie to verify Bearer-first precedence prevents cookie fallback.
    async with _get_app(api_env).state.session_factory.session(
        RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id, aal_level=2)
    ) as db_s:
        issued = await sess_svc.create_after_login(
            db_s,
            principal_id=admin.id,
            workspace_id=admin.workspace_id,
            aal_level=2,
        )
        await db_s.commit()
    ambient_cookie = f"{SESSION_COOKIE_NAME}={issued.cookie_val}"

    val_store = get_validation_probe_store()
    val_rec, val_buf = val_store.mint(
        challenge_nonce="nonce-013-exp",
        workspace_id=admin.workspace_id,
        principal_id=admin.id,
    )
    try:
        val_token = bytes(val_buf).decode("ascii")
        hostile_tokens = [eph_token, f"kb_eat_{eph_token[11:]}", val_token]

        for tok in hostile_tokens:
            for hdrs in (
                {"Authorization": f"Bearer {tok}"},
                {"X-KB-Subject-Token": tok},
                {"Authorization": f"Bearer {tok}", "Cookie": ambient_cookie},
            ):
                resp = await api_env.client.get("/api/v1/workspaces", headers=hdrs)
                assert resp.status_code == 401, f"Expected 401 for {tok[:12]}: {resp.text}"
                assert resp.json()["code"] == "AUTHENTICATION_REQUIRED"

        # Verify budgets are still intact after REST rejection.
        eph_check = await introspect_subject_token(api_env.seed, eph_token, surface="agent")
        assert eph_check.active is True
        assert eph_check.calls_used == 0

        val_check = await introspect_subject_token(None, val_token, surface="agent")
        assert val_check.active is True
        assert val_check.calls_used == 0

        # Direct introspection without an MCP surface (surface=None or surface="admin") fails.
        for bad_surface in (None, "admin", "rest"):
            assert (
                await introspect_subject_token(api_env.seed, eph_token, surface=bad_surface)
            ).active is False
            assert (
                await introspect_and_consume_ephemeral_token(
                    api_env.seed, token=eph_token, surface=bad_surface
                )
            ).reason == "SURFACE_KEY_MISMATCH"
            assert (
                await introspect_subject_token(None, val_token, surface=bad_surface)
            ).reason == "SURFACE_KEY_MISMATCH"
    finally:
        val_buf[:] = b"\x00" * len(val_buf)
        val_store.revoke(val_rec.token_sha256)

    # Defense-in-depth: mocked active ephemeral/validation introspection on non-prefixed tokens
    # still fails closed inside SessionCookieResolver._resolve_subject_token.
    for kind in ("ephemeral", "validation"):
        mock_intro = McpIntrospectionResult(
            active=True,
            principal_id=admin.id,
            workspace_id=admin.workspace_id,
            surface="agent",
            scopes=["agent:read"],
            token_kind=kind,
        )
        with patch(
            "kanban.security.mcp_keys.introspect_subject_token",
            new=AsyncMock(return_value=mock_intro),
        ):
            r_kind = await api_env.client.get(
                "/api/v1/workspaces",
                headers={"Authorization": "Bearer custom_nonprefixed_tok"},
            )
            assert r_kind.status_code == 401


@pytest.mark.asyncio
async def test_environment_and_mode_compatibility(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OAuth JWT with X-KB-Scope-Workspace on REST and docs-surface ephemeral checks stay intact."""
    admin = await make_user("s13_compat", workspace_role="WORKSPACE_ADMIN")
    _proj_id, eph_token = await _seed_ephemeral_token(api_env, admin, max_calls=2)
    ws_slug = str(
        (
            await api_env.seed.execute(
                text("SELECT resolve_workspace_slug(:ws_id)"), {"ws_id": admin.workspace_id}
            )
        ).scalar_one()
    )
    _install_real_resolver(api_env)

    # 1. Server-scoped OAuth JWT works with X-KB-Scope-Workspace UUID, slug, and default fallback.
    eckey, kid = _get_signing_eckey()
    now = int(time.time())
    oauth_jwt = str(
        joserfc_jwt.encode(
            {"alg": "ES256", "typ": "JWT", "kid": kid},
            {
                "iss": "http://test",
                "sub": str(admin.id),
                "aud": "http://test/mcp/agent",
                "surface": "agent",
                "scope": "agent:read",
                "scope_tier": "server",
                "jti": str(uuid.uuid4()),
                "iat": now,
                "exp": now + 300,
            },
            eckey,
        )
    )
    for ws_hdr in (str(admin.workspace_id), ws_slug):
        r_ws = await api_env.client.get(
            "/api/v1/workspaces",
            headers={"Authorization": f"Bearer {oauth_jwt}", "X-KB-Scope-Workspace": ws_hdr},
        )
        assert r_ws.status_code == 200, r_ws.text

    # Omitted ws on server-scoped JWT falls back cleanly via get_default_workspace_id().
    r_def = await api_env.client.get(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {oauth_jwt}"},
    )
    assert r_def.status_code == 200, r_def.text

    # Unknown X-KB-Scope-Workspace slug safely falls back without crashing.
    r_unknown_ws = await api_env.client.get(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {oauth_jwt}", "X-KB-Scope-Workspace": "missing-ws-013"},
    )
    assert r_unknown_ws.status_code == 200

    # Unauthenticated request without Authorization/Cookie resolves to 401.
    assert (await api_env.client.get("/api/v1/workspaces")).status_code == 401

    # Cookie session with naive AAL2/expiry datetimes normalizes UTC cleanly in resolver.
    naive_now = datetime.now(UTC).replace(tzinfo=None)
    naive_sess = MagicMock(
        id=uuid.uuid4(),
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        aal_level=2,
        mfa_pending=False,
        aal2_verified_at=naive_now - timedelta(minutes=1),
        aal2_last_active_at=naive_now - timedelta(seconds=30),
        idle_expires_at=naive_now + timedelta(hours=1),
        absolute_expires_at=naive_now + timedelta(hours=4),
    )
    naive_svc = MagicMock(session_hmac_key=b"s" * 32)
    naive_svc.resolve_session = AsyncMock(return_value=naive_sess)
    naive_resolver = SessionCookieResolver(naive_svc, _get_app(api_env).state.session_factory)
    naive_cookie = encode_session_cookie(b"T" * 32, b"s" * 32)
    naive_req = StarletteRequest(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/workspaces",
            "headers": [(b"cookie", f"{SESSION_COOKIE_NAME}={naive_cookie}".encode("ascii"))],
        }
    )
    resolved_naive = await naive_resolver.resolve(naive_req)
    assert resolved_naive is not None
    assert resolved_naive.aal2_expires_at is not None

    # Configured KB_PUBLIC_ORIGIN rejects mismatched workload aud origin fail-closed.
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://trusted.example.test")
    wl_bad_aud = str(
        joserfc_jwt.encode(
            {"alg": "ES256", "typ": "JWT", "kid": kid},
            {
                "iss": "https://trusted.example.test",
                "sub": str(admin.id),
                "aud": "https://evil.example.test/mcp/agent",
                "surface": "agent",
                "token_kind": "workload",
                "scope": "agent:read",
                "ws": str(admin.workspace_id),
                "jti": str(uuid.uuid4()),
                "iat": now,
                "exp": now + 300,
            },
            eckey,
        )
    )
    assert (
        await introspect_subject_token(api_env.seed, wl_bad_aud, surface="agent")
    ).reason == "SURFACE_KEY_MISMATCH"
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)

    # 2. Ephemeral token on surface="docs" stays valid on MCP introspection, while val rejects docs.
    eph_docs = await introspect_subject_token(
        api_env.seed,
        eph_token,
        surface="docs",
        consume_call=True,
        tool_name="search",
    )
    assert eph_docs.active is True
    assert eph_docs.surface == "docs"

    val_store = get_validation_probe_store()
    val_rec, val_buf = val_store.mint(challenge_nonce="nonce-docs-rej")
    try:
        assert (
            await introspect_subject_token(None, bytes(val_buf).decode("ascii"), surface="docs")
        ).reason == "SURFACE_KEY_MISMATCH"
    finally:
        val_buf[:] = b"\x00" * len(val_buf)
        val_store.revoke(val_rec.token_sha256)


@pytest.mark.asyncio
async def test_resource_and_boundary_limits(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Oversized prefixed tokens skip DB/introspection; concurrent mixed requests stay isolated."""
    admin = await make_user("s13_bound", workspace_role="WORKSPACE_ADMIN")
    valid_key = await _bind_admin_and_mint_key(api_env, admin)
    _proj_id, eph_token = await _seed_ephemeral_token(api_env, admin, max_calls=5)
    _install_real_resolver(api_env)

    # 1. Oversized ephemeral/validation tokens reject before calling introspect_subject_token.
    with patch(
        "kanban.security.mcp_keys.introspect_subject_token",
        new=AsyncMock(side_effect=AssertionError("should not introspect rejected prefix")),
    ):
        for prefix in ("kb_agt_eph_", "kb_eat_", "kb_agt_val_"):
            r_big = await api_env.client.get(
                "/api/v1/workspaces",
                headers={"Authorization": f"Bearer {prefix}{'x' * 4096}"},
            )
            assert r_big.status_code == 401

    # 2. Concurrency: parallel REST requests with valid API key vs ephemeral token isolate cleanly.
    val_store = get_validation_probe_store()
    val_rec, val_buf = val_store.mint(challenge_nonce="nonce-conc-013")
    try:
        val_tok = bytes(val_buf).decode("ascii")
        res_ok, res_eph, res_val = await asyncio.gather(
            api_env.client.get(
                "/api/v1/workspaces",
                headers={"Authorization": f"Bearer {valid_key}"},
            ),
            api_env.client.get(
                "/api/v1/workspaces",
                headers={"Authorization": f"Bearer {eph_token}"},
            ),
            api_env.client.get(
                "/api/v1/workspaces",
                headers={"Authorization": f"Bearer {val_tok}"},
            ),
        )
        assert res_ok.status_code == 200
        assert res_eph.status_code == 401
        assert res_val.status_code == 401
    finally:
        val_buf[:] = b"\x00" * len(val_buf)
        val_store.revoke(val_rec.token_sha256)
