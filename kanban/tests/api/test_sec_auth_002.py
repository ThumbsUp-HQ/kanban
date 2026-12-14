# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-656 (SEC-AUTH-002).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - Interactive AAL2 browser session minting personal/workspace/global MCP API keys
   - mint_mcp_api_key(..., caller_aal_level=None) with app.aal_level='2' succeeds
2. Exploit / Bypass Closure (SEC-AUTH-002 Negative Security Invariant):
   - Narrow MCP API key Bearer (kb_agt_*) and admin MCP API key (kb_adm_*) rejected 403
   - OAuth 2.1 JWT and Workload OIDC JWT Bearer tokens rejected 403
   - Synthetic PrincipalContext with session_id=None rejected 403
   - Interactive AAL1 session rejected 403 AAL2_REQUIRED; stale AAL2 rejected 403 AAL2_STALE
   - mint_mcp_api_key(..., caller_aal_level=None) fails closed to effective_aal=1 when
     app.aal_level is unset or SQLAlchemyError occurs
3. Environment & Mode Compatibility Parity:
   - End-to-end SessionCookieResolver cookie + CSRF flow and Bearer-first precedence
     (Bearer + ambient AAL2 session cookie still rejects 403)
   - Personal /api/v1/auth/mcp-keys and view=mine/governance continuity
4. Resource, Concurrency & Boundary Limits:
   - Exact 900s AAL2 sliding boundary, >16 scopes, >64 CIDRs, invalid CIDRs,
     >256 allowed_project_ids / allowed_projects / tools -> deterministic 422
"""

from __future__ import annotations

import base64
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from joserfc import jwt as joserfc_jwt
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from database.models.mcp_api_key import McpApiKey
from database.session import RLSContext, bind_rls_context
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.oauth.jwt import _get_signing_eckey, mint_access_token
from kanban.security.boundary import CredentialBoundary
from kanban.security.mcp_keys import (
    McpIntrospectionResult,
    evaluate_key_boundary,
    introspect_subject_token,
    mint_mcp_api_key,
    verify_internal_mcp_auth_header,
)
from kanban.security.validation_mcp_tokens import VALIDATION_TOKEN_PREFIX
from kanban.tests.security.helpers import create_project

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test key material for session and MCP key crypto."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://test.local")


async def _enroll_totp(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Enroll and confirm a TOTP factor for user."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": user_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user_id},
    )
    row = res.mappings().first()
    if row:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": row["id"]},
        )
    await session.commit()


async def _bind_browser_session(
    api_env: ApiEnv,
    user: SeededUser,
    *,
    aal_level: int = 2,
) -> tuple[uuid.UUID, str]:
    """Create a real sessions row and bind PrincipalContext + matching CSRF tokens."""
    svc = SessionService(b"s" * 32)
    issued = await svc.create_after_login(
        api_env.seed,
        principal_id=user.id,
        workspace_id=user.workspace_id,
        aal_level=aal_level,
        mfa_pending=False,
    )
    await api_env.seed.commit()
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=aal_level,
        session_id=issued.session_id,
        aal2_verified_at=issued.aal2_verified_at,
        aal2_last_active_at=issued.aal2_last_active_at,
        token_kind="session",  # noqa: S106
        owner_kind="user",
    )
    csrf_token = generate_csrf_token(issued.session_id, b"\x00" * 32)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf_token
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_token)
    return issued.session_id, issued.cookie_val


async def _count_mcp_keys(session: AsyncSession, principal_id: uuid.UUID) -> int:
    """Count total MCP API key rows belonging to principal_id."""
    stmt = select(func.count()).select_from(McpApiKey).where(McpApiKey.principal_id == principal_id)
    return int((await session.execute(stmt)).scalar_one())


@pytest.mark.asyncio
async def test_sec_auth_002_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 1: Interactive AAL2 browser sessions mint, introspect, and revoke keys normally."""
    member = await make_user("sec002_member", workspace_role="WORKSPACE_MEMBER")
    ws_admin = await make_user("sec002_ws_admin", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("sec002_srv_admin", workspace_role="SERVER_ADMIN")
    await make_project("S2P", created_by=ws_admin)
    for u in (member, ws_admin, srv_admin):
        await _enroll_totp(api_env.seed, u.id)

    client = api_env.client

    # 1. WORKSPACE_MEMBER with interactive AAL2 browser session mints personal key
    await _bind_browser_session(api_env, member, aal_level=2)
    res_member = await client.post(
        "/api/v1/mcp-keys",
        json={
            "label": "Browser Personal Key",
            "surface": "agent",
            "scopes": ["agent:read", "agent:write"],
            "scope_tier": "project",
            "allowed_projects": ["S2P"],
            "expires_in_days": 30,
        },
    )
    assert res_member.status_code == 201, res_member.text
    member_data = res_member.json()
    assert member_data["key_prefix"] == "kb_agt_"
    assert member_data["allowed_projects"] == ["S2P"]
    assert res_member.headers["location"] == f"/api/v1/mcp-keys/{member_data['id']}"

    intro = await introspect_subject_token(api_env.seed, member_data["raw_key"], surface="agent")
    await api_env.seed.commit()
    assert intro.active is True
    assert intro.principal_id == member.id

    # Revoke works cleanly
    assert (await client.delete(f"/api/v1/mcp-keys/{member_data['id']}")).status_code == 204

    # 2. SERVER_ADMIN with interactive AAL2 browser session mints global admin:destructive key
    await _bind_browser_session(api_env, srv_admin, aal_level=2)
    res_srv = await client.post(
        "/api/v1/mcp-keys",
        json={
            "label": "Global Admin Key",
            "surface": "admin",
            "scopes": ["admin:read", "admin:destructive"],
            "scope_tier": "server",
            "owner_kind": "service_bot",
        },
    )
    assert res_srv.status_code == 201, res_srv.text
    assert res_srv.json()["scope_tier"] == "global"

    # 3. mint_mcp_api_key(..., caller_aal_level=None) succeeds when app.aal_level='2' in session
    if not api_env.seed.in_transaction():
        await api_env.seed.begin()
    await bind_rls_context(
        api_env.seed,
        RLSContext(principal_id=ws_admin.id, workspace_id=ws_admin.workspace_id, aal_level=2),
    )
    key_rec, raw = await mint_mcp_api_key(
        api_env.seed,
        workspace_id=ws_admin.workspace_id,
        principal_id=ws_admin.id,
        surface="agent",
        scopes=["agent:read"],
        scope_tier="workspace",
        owner_kind="service_bot",
        created_by_id=ws_admin.id,
        caller_aal_level=None,
    )
    assert key_rec.id is not None
    assert raw.startswith("kb_agt_")
    await api_env.seed.commit()


@pytest.mark.asyncio
async def test_sec_auth_002_exploit_and_bypass_closure(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2: Block Bearer tokens, non-session callers, AAL1/stale sessions, and fail-open AAL2."""
    srv_admin = await make_user("sec002_atk_srv", workspace_role="SERVER_ADMIN")
    member = await make_user("sec002_atk_mem", workspace_role="WORKSPACE_MEMBER")
    await _enroll_totp(api_env.seed, srv_admin.id)
    await _enroll_totp(api_env.seed, member.id)

    client = api_env.client

    # Seed one valid agent key and one admin key via interactive AAL2 browser session
    await _bind_browser_session(api_env, srv_admin, aal_level=2)
    res_agt = await client.post(
        "/api/v1/mcp-keys",
        json={
            "label": "Narrow Seeded Agent Key",
            "surface": "agent",
            "scopes": ["agent:read"],
            "scope_tier": "workspace",
        },
    )
    assert res_agt.status_code == 201
    narrow_agent_token = res_agt.json()["raw_key"]

    res_adm = await client.post(
        "/api/v1/mcp-keys",
        json={
            "label": "Admin Seeded Key",
            "surface": "admin",
            "scopes": ["admin:read"],
            "scope_tier": "workspace",
        },
    )
    assert res_adm.status_code == 201
    admin_mcp_token = res_adm.json()["raw_key"]

    count_before = await _count_mcp_keys(api_env.seed, srv_admin.id)

    # Swap resolver to real SessionCookieResolver to test actual Bearer tokens end-to-end
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    real_resolver = SessionCookieResolver(app.state.session_service, app.state.session_factory)
    orig_resolve = api_env.resolver.resolve

    async def _use_real_or_mock(request: Any) -> PrincipalContext | None:  # noqa: ANN401
        if api_env.resolver.principal is not None:
            return api_env.resolver.principal
        return await real_resolver.resolve(request)

    api_env.resolver.resolve = _use_real_or_mock  # type: ignore[method-assign]
    api_env.resolver.principal = None

    try:
        # Attack A: Narrow kb_agt_* and admin kb_adm_* Bearer tokens cannot mint new keys -> 403
        for bearer_tok in (narrow_agent_token, admin_mcp_token):
            r_bearer = await client.post(
                "/api/v1/mcp-keys",
                headers={"Authorization": f"Bearer {bearer_tok}"},
                json={
                    "label": "Escaped Unlimited Key",
                    "surface": "agent",
                    "scopes": ["agent:read", "agent:write"],
                    "capability_mask": 255,
                    "unlimited": True,
                    "confirm_unlimited": True,
                },
            )
            assert r_bearer.status_code == 403, r_bearer.text
            assert r_bearer.json()["code"] == "FORBIDDEN"
    finally:
        api_env.resolver.resolve = orig_resolve  # type: ignore[method-assign]

    # Attack B: OAuth 2.1 JWT and Workload OIDC JWT PrincipalContext rejected -> 403 FORBIDDEN
    for token_kind, surface, aal in (
        ("oauth", "agent", 1),
        ("workload", "agent", 1),
        ("api_key", "admin", 2),
    ):
        api_env.resolver.principal = PrincipalContext(
            principal_id=srv_admin.id,
            workspace_id=srv_admin.workspace_id,
            token_scopes=(f"{surface}:read",),
            aal_level=aal,
            session_id=None,
            is_mcp_credential=True,
            token_kind=token_kind,
            credential_boundary=CredentialBoundary(
                scope_tier="workspace",
                surface=surface,
                workspace_allowlist=frozenset({srv_admin.workspace_id}),
                has_aal2_provenance=(surface == "admin"),
            ),
        )
        r_tok = await client.post(
            "/api/v1/mcp-keys",
            headers={"Authorization": f"Bearer synthetic-{token_kind}-token"},
            json={
                "label": f"Escape via {token_kind}",
                "surface": "agent",
                "scopes": ["agent:read"],
            },
        )
        assert r_tok.status_code == 403
        assert r_tok.json()["code"] == "FORBIDDEN"

    # Attack C: Synthetic PrincipalContext with session_id=None rejected -> 403 FORBIDDEN
    pre_csrf = generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)
    client.cookies.set(CSRF_COOKIE_NAME, pre_csrf)
    client.headers[CSRF_HEADER_NAME] = pre_csrf
    api_env.resolver.principal = PrincipalContext(
        principal_id=srv_admin.id,
        workspace_id=srv_admin.workspace_id,
        aal_level=2,
        session_id=None,
        is_mcp_credential=False,
    )
    r_no_sess = await client.post(
        "/api/v1/mcp-keys",
        json={"label": "No Session Escape", "surface": "agent", "scopes": ["agent:read"]},
    )
    assert r_no_sess.status_code == 403
    assert r_no_sess.json()["code"] == "FORBIDDEN"

    # Attack D: Interactive browser session at AAL1 rejected -> 403 AAL2_REQUIRED
    await _bind_browser_session(api_env, member, aal_level=1)
    r_aal1 = await client.post(
        "/api/v1/mcp-keys",
        json={"label": "AAL1 Browser Key", "surface": "agent", "scopes": ["agent:read"]},
    )
    assert r_aal1.status_code == 403
    assert r_aal1.json()["code"] == "AAL2_REQUIRED"

    # Attack E: Interactive browser session with stale AAL2 (>900s) rejected -> 403 AAL2_STALE
    stale_sid, _ = await _bind_browser_session(api_env, srv_admin, aal_level=2)
    stale_ts = datetime.now(UTC) - timedelta(seconds=905)
    await api_env.seed.execute(
        text(
            "UPDATE sessions SET aal2_verified_at = :ts, aal2_last_active_at = :ts WHERE id = :sid"
        ),
        {"ts": stale_ts, "sid": stale_sid},
    )
    await api_env.seed.commit()
    r_stale = await client.post(
        "/api/v1/mcp-keys",
        json={"label": "Stale Browser Key", "surface": "agent", "scopes": ["agent:read"]},
    )
    assert r_stale.status_code == 403
    assert r_stale.json()["code"] == "AAL2_STALE"

    assert await _count_mcp_keys(api_env.seed, srv_admin.id) == count_before

    # Attack F: Fail-open AAL2 default closure in mint_mcp_api_key when app.aal_level is unset
    await api_env.seed.execute(text("SELECT set_config('app.aal_level', '', true)"))
    with pytest.raises(ProblemException) as exc_unset:
        await mint_mcp_api_key(
            api_env.seed,
            workspace_id=srv_admin.workspace_id,
            principal_id=srv_admin.id,
            surface="agent",
            scopes=["agent:read"],
            scope_tier="workspace",
            owner_kind="service_bot",
            created_by_id=srv_admin.id,
            caller_aal_level=None,
        )
    assert exc_unset.value.status == 403
    assert exc_unset.value.code == "AAL2_REQUIRED"

    # Attack G: Fail-open AAL2 default closure when app.aal_level query raises SQLAlchemyError
    mock_session = MagicMock()
    mock_session.execute = AsyncMock(side_effect=SQLAlchemyError("simulated DB failure"))
    with pytest.raises(ProblemException) as exc_sqlerr:
        await mint_mcp_api_key(
            mock_session,
            workspace_id=srv_admin.workspace_id,
            principal_id=srv_admin.id,
            surface="admin",
            scopes=["admin:read"],
            scope_tier="workspace",
            owner_kind="personal_user",
            created_by_id=srv_admin.id,
            caller_aal_level=None,
        )
    assert exc_sqlerr.value.status == 403
    assert exc_sqlerr.value.code == "AAL2_REQUIRED"


@pytest.mark.asyncio
async def test_sec_auth_002_environment_and_mode_compatibility(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 3: Real cookie+CSRF browser flow works; Bearer+cookie rejects ambient fallback."""
    ws_admin = await make_user("sec002_mode_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, ws_admin.id)

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    session_service = SessionService(b"\x00" * 32)
    app.state.session_service = session_service
    real_resolver = SessionCookieResolver(session_service, app.state.session_factory)
    orig_resolve = api_env.resolver.resolve

    async def _cookie_resolver(request: Any) -> PrincipalContext | None:  # noqa: ANN401
        return await real_resolver.resolve(request)

    issued = await session_service.create_after_login(
        api_env.seed,
        principal_id=ws_admin.id,
        workspace_id=ws_admin.workspace_id,
        aal_level=2,
        mfa_pending=False,
    )
    await api_env.seed.commit()

    api_env.resolver.resolve = _cookie_resolver  # type: ignore[method-assign]
    csrf_tok = generate_csrf_token(issued.session_id, b"\x00" * 32)
    api_env.client.cookies.set(SESSION_COOKIE_NAME, issued.cookie_val)
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf_tok

    try:
        # 1. Real browser session cookie + CSRF succeeds
        r_ok = await api_env.client.post(
            "/api/v1/mcp-keys",
            json={
                "label": "Real Cookie Session Key",
                "surface": "agent",
                "scopes": ["agent:read"],
                "scope_tier": "workspace",
            },
        )
        assert r_ok.status_code == 201, r_ok.text
        minted_raw = r_ok.json()["raw_key"]

        # 2. Bearer-first precedence: Bearer header + ambient AAL2 cookie MUST still reject 403
        #    (First with session CSRF -> 403 CSRF_REJECTED since resolved session_id=None,
        #     then with PRE_SESSION_ID CSRF -> route guard 403 FORBIDDEN.)
        r_both_csrf = await api_env.client.post(
            "/api/v1/mcp-keys",
            headers={"Authorization": f"Bearer {minted_raw}"},
            json={
                "label": "Ambient Cookie Hijack Attempt (Session CSRF)",
                "surface": "agent",
                "scopes": ["agent:read", "agent:write"],
                "scope_tier": "workspace",
            },
        )
        assert r_both_csrf.status_code == 403, r_both_csrf.text
        assert r_both_csrf.json()["code"] == "CSRF_REJECTED"

        pre_csrf = generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)
        api_env.client.cookies.set(CSRF_COOKIE_NAME, pre_csrf)
        api_env.client.headers[CSRF_HEADER_NAME] = pre_csrf
        r_both = await api_env.client.post(
            "/api/v1/mcp-keys",
            headers={"Authorization": f"Bearer {minted_raw}"},
            json={
                "label": "Ambient Cookie Hijack Attempt",
                "surface": "agent",
                "scopes": ["agent:read", "agent:write"],
                "scope_tier": "workspace",
            },
        )
        assert r_both.status_code == 403, r_both.text
        assert r_both.json()["code"] == "FORBIDDEN"

        # Restore browser session CSRF for personal endpoint continuity check
        api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
        api_env.client.headers[CSRF_HEADER_NAME] = csrf_tok

        # 3. Personal /api/v1/auth/mcp-keys continuity remains functional
        r_personal = await api_env.client.post(
            "/api/v1/auth/mcp-keys",
            json={"surface": "docs", "scopes": ["docs:read"], "scope_tier": "workspace"},
        )
        assert r_personal.status_code == 201, r_personal.text
    finally:
        api_env.resolver.resolve = orig_resolve  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_sec_auth_002_resource_and_boundary_limits(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 4: Bounded request validation (422) and exact 900s freshness threshold."""
    ws_admin = await make_user("sec002_bound_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, ws_admin.id)
    sid, _ = await _bind_browser_session(api_env, ws_admin, aal_level=2)

    client = api_env.client

    # 1. Oversized / malformed field bounds return 422
    bad_payloads: list[dict[str, Any]] = [
        {"surface": "agent", "scopes": ["agent:read"] * 17},
        {"surface": "agent", "scopes": ["agent:read"], "allowed_cidrs": ["bad-cidr"]},
        {"surface": "agent", "scopes": ["agent:read"], "allowed_cidrs": ["10.0.0.0/8"] * 65},
        {
            "surface": "agent",
            "scopes": ["agent:read"],
            "allowed_project_ids": [str(uuid.uuid4())] * 257,
        },
        {"surface": "agent", "scopes": ["agent:read"], "allowed_projects": ["PRJ"] * 257},
        {"surface": "agent", "scopes": ["agent:read"], "allowed_tools": ["read_ticket"] * 257},
        {"surface": "agent", "scopes": ["agent:read"], "disabled_tools": ["add_comment"] * 257},
    ]
    for bad in bad_payloads:
        resp = await client.post("/api/v1/mcp-keys", json=bad)
        assert resp.status_code == 422, f"Expected 422, got {resp.status_code}: {resp.text}"

    # 2. Exact boundary success: 64 CIDRs + fresh AAL2 at 890s (< 900s)
    near_exp = datetime.now(UTC) - timedelta(seconds=890)
    await api_env.seed.execute(
        text(
            "UPDATE sessions SET aal2_verified_at = :ts, aal2_last_active_at = :ts WHERE id = :sid"
        ),
        {"ts": near_exp, "sid": sid},
    )
    await api_env.seed.commit()

    ok_64_cidrs = [f"10.1.{i}.0/24" for i in range(64)]
    resp_ok = await client.post(
        "/api/v1/mcp-keys",
        json={
            "label": "Exact Boundary Key",
            "surface": "agent",
            "scopes": ["agent:read"],
            "allowed_cidrs": ok_64_cidrs,
            "capability_mask": 255,
        },
    )
    assert resp_ok.status_code == 201, resp_ok.text
    assert len(resp_ok.json()["allowed_cidrs"]) == 64

    # 3. Just past 900s boundary (905s) -> 403 AAL2_STALE
    past_exp = datetime.now(UTC) - timedelta(seconds=905)
    await api_env.seed.execute(
        text(
            "UPDATE sessions SET aal2_verified_at = :ts, aal2_last_active_at = :ts WHERE id = :sid"
        ),
        {"ts": past_exp, "sid": sid},
    )
    await api_env.seed.commit()

    resp_stale = await client.post(
        "/api/v1/mcp-keys",
        json={"label": "Past 900s", "surface": "agent", "scopes": ["agent:read"]},
    )
    assert resp_stale.status_code == 403
    assert resp_stale.json()["code"] == "AAL2_STALE"

    # 4. Also exercise project_id auto-fill + UUID allowed_projects fallback on POST
    await _bind_browser_session(api_env, ws_admin, aal_level=2)
    proj_id = await create_project(
        api_env.seed,
        ws_admin.workspace_id,
        identifier="S2U",
        name="UUID Project",
        created_by_id=ws_admin.id,
    )
    await api_env.seed.commit()
    resp_uuid_proj = await client.post(
        "/api/v1/mcp-keys",
        json={
            "label": "UUID Ref Project Key",
            "surface": "agent",
            "scope_tier": "project",
            "project_ref": str(proj_id),
        },
    )
    assert resp_uuid_proj.status_code == 201, resp_uuid_proj.text
    assert resp_uuid_proj.json()["project_id"] == str(proj_id)
    assert resp_uuid_proj.json()["scopes"] == ["agent:read", "agent:write"]


@pytest.mark.asyncio
async def test_sec_auth_002_mcp_keys_introspection_and_boundary_coverage(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Exercise workload JWT introspection, legacy fallback, to_dict, and boundary branches."""
    ws_admin = await make_user("sec002_cov_ws", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("sec002_cov_mem", workspace_role="WORKSPACE_MEMBER")
    proj_id = await create_project(
        api_env.seed,
        ws_admin.workspace_id,
        identifier="S2C",
        name="Cov Project",
        created_by_id=ws_admin.id,
    )
    await api_env.seed.commit()

    # 1. McpIntrospectionResult.to_dict full and inactive branches + HMAC header edge
    inactive = McpIntrospectionResult(active=False, reason="DENY", calls_used=1, max_calls=2)
    assert inactive.to_dict()["calls_used"] == 1
    assert inactive.to_dict()["max_calls"] == 2
    full_res = McpIntrospectionResult(
        active=True,
        principal_id=ws_admin.id,
        workspace_id=ws_admin.workspace_id,
        workspace_slug="ws",
        key_id=uuid.uuid4(),
        agent_principal_id=ws_admin.id,
        project_id=proj_id,
        execution_id=uuid.uuid4(),
        surface="agent",
        scopes=["agent:read"],
        token_kind="api_key",  # noqa: S106
        scope_tier="project",
        owner_kind="service_bot",
        allowed_workspace_ids=[ws_admin.workspace_id],
        allowed_project_ids=[proj_id],
        allowed_projects=[proj_id],
        allowed_project_keys=["S2C"],
        capability_mask=7,
        allowed_tools=["read_ticket"],
        disabled_tools=[],
        allowed_cidrs=["10.0.0.0/8"],
        calls_used=1,
        max_calls=5,
        expires_at=datetime.now(UTC),
    )
    dumped = full_res.to_dict()
    assert dumped["workspace_slug"] == "ws"
    assert dumped["allowed_project_keys"] == ["S2C"]
    assert verify_internal_mcp_auth_header("t=,v1=abc") is False

    # 2. Validation probe consume without tool_name + missing session on persistent token
    val_deny = await introspect_subject_token(
        None,
        f"{VALIDATION_TOKEN_PREFIX}dummy",
        surface="agent",
        consume_call=True,
        tool_name=None,
    )
    assert val_deny.active is False
    assert val_deny.reason == "VALIDATION_TOOL_FORBIDDEN"
    with pytest.raises(RuntimeError):
        await introspect_subject_token(None, "kb_agt_dummy", surface="agent")

    # 3. Workload JWT introspection (active, bad JWT, surface mismatch, bad ws, revoked)
    key, kid = _get_signing_eckey()
    now = int(time.time())
    wl_jti = uuid.uuid4()
    wl_tok = joserfc_jwt.encode(
        {"alg": "ES256", "typ": "JWT", "kid": kid},
        {
            "iss": "https://test.local",
            "sub": str(ws_admin.id),
            "aud": "https://test.local/mcp/agent",
            "surface": "agent",
            "token_kind": "workload",
            "scope": "agent:read",
            "ws": str(ws_admin.workspace_id),
            "allowed_project_ids": [str(proj_id)],
            "capability_mask": 7,
            "allowed_cidrs": ["10.0.0.0/8"],
            "jti": str(wl_jti),
            "iat": now,
            "exp": now + 300,
        },
        key,
    )
    wl_intro = await introspect_subject_token(api_env.seed, wl_tok, surface="agent")
    assert wl_intro.active is True
    assert wl_intro.token_kind == "workload"
    assert wl_intro.allowed_project_keys == ["S2C"]

    assert (
        await introspect_subject_token(api_env.seed, "eyJbad.tok.sig", surface="agent")
    ).active is False
    oauth_docs_tok = mint_access_token(
        issuer="https://test.local",
        subject=ws_admin.id,
        audience="https://test.local/mcp/docs",
        surface="docs",
        scopes=["docs:read"],
        client_id="cid",
        grant_id=uuid.uuid4(),
        workspace_id=ws_admin.workspace_id,
    )
    mismatch = await introspect_subject_token(api_env.seed, oauth_docs_tok, surface="agent")
    assert mismatch.reason == "SURFACE_KEY_MISMATCH"

    for bad_claims in (
        {"sub": "", "ws": str(ws_admin.workspace_id)},
        {"sub": "wl-sub", "ws": "not-a-uuid"},
    ):
        bad_wl = joserfc_jwt.encode(
            {"alg": "ES256", "typ": "JWT", "kid": kid},
            {
                "iss": "https://test.local",
                "aud": "https://test.local/mcp/agent",
                "surface": "agent",
                "token_kind": "workload",
                "scope": "agent:read",
                "jti": str(uuid.uuid4()),
                "iat": now,
                "exp": now + 300,
                **bad_claims,
            },
            key,
        )
        assert (
            await introspect_subject_token(api_env.seed, bad_wl, surface="agent")
        ).active is False

    revoked_sess = MagicMock()
    rev_res = MagicMock()
    rev_res.first.return_value = (True,)
    revoked_sess.execute = AsyncMock(return_value=rev_res)
    assert (await introspect_subject_token(revoked_sess, wl_tok, surface="agent")).active is False

    # OAuth JWT malformed claims / missing status_row edges
    for oauth_claims in (
        {"sub": "", "ws": str(ws_admin.workspace_id)},
        {"sub": "not-a-uuid", "ws": str(ws_admin.workspace_id)},
        {"sub": str(ws_admin.id), "ws": "bad-ws"},
        {"sub": str(ws_admin.id), "ws": "", "scope_tier": "workspace"},
        {"sub": str(ws_admin.id), "ws": str(ws_admin.workspace_id)},
    ):
        oauth_edge_tok = joserfc_jwt.encode(
            {"alg": "ES256", "typ": "JWT", "kid": kid},
            {
                "iss": "https://test.local",
                "aud": "https://test.local/mcp/agent",
                "surface": "agent",
                "scope": "agent:read",
                "grant_id": str(uuid.uuid4()),
                "jti": str(uuid.uuid4()),
                "iat": now,
                "exp": now + 300,
                **oauth_claims,
            },
            key,
        )
        edge_sess = MagicMock()
        edge_res = MagicMock()
        edge_res.first.return_value = (False, False, True)
        edge_sess.execute = AsyncMock(
            return_value=(
                MagicMock(first=MagicMock(return_value=None))
                if oauth_claims["ws"] == str(ws_admin.workspace_id)
                and oauth_claims["sub"] == str(ws_admin.id)
                else edge_res
            )
        )
        assert (
            await introspect_subject_token(edge_sess, oauth_edge_tok, surface="agent")
        ).active is False

    # 4. Legacy 20-column DB fallback and token-prefix mismatch in introspect_subject_token
    legacy_row = (
        uuid.uuid4(),
        ws_admin.workspace_id,
        ws_admin.id,
        "agent",
        "kb_agt_",
        ["agent:read"],
        datetime.now(UTC),
        datetime.now(UTC) + timedelta(days=1),
        None,
        None,
        "ACTIVE",
        "workspace",
        "personal_user",
        None,
        None,
        None,
        255,
        None,
        None,
        None,
    )
    legacy_res = MagicMock()
    legacy_res.first.return_value = legacy_row
    legacy_sess = MagicMock()
    legacy_sess.begin_nested.return_value.__aenter__ = AsyncMock(side_effect=SQLAlchemyError("col"))
    legacy_sess.begin_nested.return_value.__aexit__ = AsyncMock(return_value=False)
    legacy_sess.execute = AsyncMock(return_value=legacy_res)
    leg_intro = await introspect_subject_token(legacy_sess, "kb_agt_legacy_tok", surface="agent")
    assert leg_intro.active is True
    assert leg_intro.workspace_slug is None

    mismatch_prefix_row = (*legacy_row[:4], "kb_other_", *legacy_row[5:])
    mm_res = MagicMock()
    mm_res.first.return_value = mismatch_prefix_row
    mm_sess = MagicMock()
    mm_sess.begin_nested.return_value.__aenter__ = AsyncMock(side_effect=SQLAlchemyError("col"))
    mm_sess.begin_nested.return_value.__aexit__ = AsyncMock(return_value=False)
    mm_sess.execute = AsyncMock(return_value=mm_res)
    assert (
        await introspect_subject_token(mm_sess, "kb_agt_legacy_tok", surface="agent")
    ).reason == "SURFACE_KEY_MISMATCH"

    # Deny VIEW permission checks (workspace and project personal_user)
    deny_sess = MagicMock()
    deny_sess.execute = AsyncMock(return_value=MagicMock(scalar_one=MagicMock(return_value=False)))
    with pytest.raises(ProblemException):
        await mint_mcp_api_key(
            deny_sess,
            workspace_id=member.workspace_id,
            principal_id=member.id,
            surface="agent",
            scopes=["agent:read"],
            scope_tier="workspace",
            project_id=None,
            owner_kind="personal_user",
            created_by_id=member.id,
            caller_aal_level=2,
        )
    with pytest.raises(ProblemException):
        await mint_mcp_api_key(
            deny_sess,
            workspace_id=member.workspace_id,
            principal_id=member.id,
            surface="agent",
            scopes=["agent:read"],
            scope_tier="project",
            project_id=proj_id,
            owner_kind="personal_user",
            created_by_id=member.id,
            caller_aal_level=2,
        )

    # 5. mint_mcp_api_key validation / privilege edges
    if not api_env.seed.in_transaction():
        await api_env.seed.begin()
    await bind_rls_context(
        api_env.seed,
        RLSContext(principal_id=member.id, workspace_id=member.workspace_id, aal_level=1),
    )
    bad_mint_cases: list[dict[str, Any]] = [
        {"scopes": ["admin:destructive"], "surface": "admin", "caller_aal_level": 1},
        {"scope_tier": "bad", "caller_aal_level": 2},
        {"scope_tier": "global", "workspace_id": member.workspace_id, "caller_aal_level": 2},
        {"scope_tier": "workspace", "workspace_id": None, "caller_aal_level": 2},
        {
            "scope_tier": "workspace",
            "owner_kind": "personal_user",
            "created_by_id": ws_admin.id,
            "caller_aal_level": 2,
        },
        {
            "scope_tier": "global",
            "workspace_id": None,
            "owner_kind": "service_bot",
            "caller_aal_level": 2,
        },
        {
            "scope_tier": "workspace",
            "owner_kind": "service_bot",
            "caller_aal_level": 2,
        },
        {
            "scope_tier": "project",
            "project_id": proj_id,
            "owner_kind": "service_bot",
            "caller_aal_level": 2,
        },
        {"allowed_cidrs": ["bad-cidr"], "caller_aal_level": 2},
        {"capability_mask": 999, "caller_aal_level": 2},
    ]
    for kwargs in bad_mint_cases:
        merged: dict[str, Any] = {
            "workspace_id": member.workspace_id,
            "principal_id": member.id,
            "surface": "agent",
            "scopes": ["agent:read"],
            "scope_tier": "workspace",
            "owner_kind": "personal_user",
            "created_by_id": member.id,
            **kwargs,
        }
        with pytest.raises(ProblemException):
            await mint_mcp_api_key(api_env.seed, **merged)
    await api_env.seed.rollback()

    # 6. evaluate_key_boundary edge denials
    other_ws = uuid.uuid4()
    other_proj = uuid.uuid4()
    g_key = McpIntrospectionResult(
        active=True,
        scope_tier="global",
        allowed_workspace_ids=[ws_admin.workspace_id],
        allowed_project_ids=[proj_id],
        allowed_tools=["read_ticket"],
        disabled_tools=[],
        capability_mask=None,
    )
    evaluate_key_boundary(
        g_key,
        target_workspace_id=ws_admin.workspace_id,
        target_project_id=proj_id,
        required_capability=1,
    )
    with pytest.raises(ProblemException):
        evaluate_key_boundary(g_key, target_workspace_id=other_ws)
    with pytest.raises(ProblemException):
        evaluate_key_boundary(g_key, target_project_id=other_proj)
    with pytest.raises(ProblemException):
        evaluate_key_boundary(g_key, tool_name="write_ticket")
    with pytest.raises(ProblemException):
        evaluate_key_boundary(g_key, required_capability=64)
    ws_key = McpIntrospectionResult(
        active=True,
        scope_tier="workspace",
        workspace_id=ws_admin.workspace_id,
        allowed_project_ids=[proj_id],
    )
    with pytest.raises(ProblemException):
        evaluate_key_boundary(ws_key, target_workspace_id=other_ws)
    with pytest.raises(ProblemException):
        evaluate_key_boundary(ws_key, target_project_id=other_proj)
    prj_key = McpIntrospectionResult(
        active=True,
        scope_tier="project",
        workspace_id=ws_admin.workspace_id,
        project_id=proj_id,
    )
    with pytest.raises(ProblemException):
        evaluate_key_boundary(prj_key, target_workspace_id=other_ws)
