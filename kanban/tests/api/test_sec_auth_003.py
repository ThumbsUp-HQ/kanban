# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-657 (SEC-AUTH-003).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - Interactive AAL2 admin (WORKSPACE_ADMIN / SERVER_ADMIN) authorizes /mcp/admin via
     GET /oauth/authorize, POST /oauth/authorize/decision, and POST /api/v1/oauth/device/activate
   - Interactive AAL2 admin lists governance MCP keys (view=governance) and revokes under
     governance (DELETE /api/v1/mcp-keys/{id})
   - PROJECT_ADMIN authorizes project-scoped /w/<ws>/p/<proj>/mcp/admin OAuth and device flow
   - Non-admin WORKSPACE_MEMBER continues to authorize /mcp/agent normally at AAL1
2. Exploit / Bypass Closure (SEC-AUTH-003 Negative Security Invariant):
   - mfa_pending=True session rejected on GET /oauth/authorize (302 /login/mfa for HTML,
     403 MFA_VERIFICATION_REQUIRED for JSON) with zero workspace project leakage
   - Non-admin (WORKSPACE_MEMBER at AAL2) and out-of-scope PROJECT_ADMIN rejected on
     surface='admin' /oauth/authorize, /oauth/authorize/decision, and /api/v1/oauth/device/activate
   - Stale AAL2 browser session (>900s idle or >4h absolute, and session_id=None with stale
     aal2_verified_at) rejected across admin OAuth authorize, decision, device activation,
     and governance MCP key list/revoke endpoints
   - Bearer / MCP credential rejected across admin OAuth & MCP key governance endpoints
3. Environment & Mode Compatibility Parity:
   - Real SessionCookieResolver cookie + CSRF middleware flow with mfa_pending -> AAL2 transition
   - Personal view=mine, owner self-revocation at AAL1, and admin device denial (approved=False)
     remain unaffected
4. Resource, Concurrency & Boundary Limits:
   - Exact 900s AAL2 sliding threshold (890s passes, 905s rejects AAL2_STALE / aal2_stale)
   - Naive tzinfo=None aal2_verified_at fallback handling and project-scoped device resource lookup
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import urllib.parse
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import func, select, text

from database.models.oauth import OAuthAuthorizationCode, OAuthDeviceCode, OAuthGrant
from kanban.api.deps import PrincipalContext
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.oauth.server import generate_consent_csrf_token
from kanban.security.boundary import CredentialBoundary
from kanban.tests.security.helpers import add_role_binding, create_project

if TYPE_CHECKING:
    import uuid
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _generate_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def _extract_csrf(html_text: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
    assert m is not None, "csrf_token input field not found in HTML"
    return m.group(1)


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic key material matching OAuth consent and session signing."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _enroll_totp(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Enroll and confirm a TOTP factor for a test user."""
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
    mfa_pending: bool = False,
) -> tuple[uuid.UUID, str]:
    """Create a real sessions row and bind PrincipalContext + matching CSRF tokens."""
    svc = SessionService(b"s" * 32)
    issued = await svc.create_after_login(
        api_env.seed,
        principal_id=user.id,
        workspace_id=user.workspace_id,
        aal_level=aal_level,
        mfa_pending=mfa_pending,
    )
    await api_env.seed.commit()
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=aal_level,
        mfa_pending=mfa_pending,
        session_id=issued.session_id,
        aal2_verified_at=issued.aal2_verified_at,
        aal2_last_active_at=issued.aal2_last_active_at,
        token_kind="session",  # noqa: S106
        owner_kind="user",
    )
    csrf_token = generate_csrf_token(issued.session_id, b"\x00" * 32)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf_token
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_token)
    api_env.client.headers["Origin"] = "http://test"
    return issued.session_id, issued.cookie_val


async def _register_oauth_client(api_env: ApiEnv) -> tuple[str, str]:
    redirect_uri = "http://127.0.0.1:8080/callback"
    resp = await api_env.client.post(
        "/oauth/register",
        json={"client_name": "SEC-AUTH-003 Test Client", "redirect_uris": [redirect_uri]},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["client_id"], redirect_uri


async def _count_grants(session: AsyncSession, principal_id: uuid.UUID) -> int:
    stmt = (
        select(func.count()).select_from(OAuthGrant).where(OAuthGrant.principal_id == principal_id)
    )
    return int((await session.execute(stmt)).scalar_one())


async def _count_codes(session: AsyncSession, principal_id: uuid.UUID) -> int:
    stmt = (
        select(func.count())
        .select_from(OAuthAuthorizationCode)
        .where(OAuthAuthorizationCode.principal_id == principal_id)
    )
    return int((await session.execute(stmt)).scalar_one())


async def _get_workspace_slug(session: AsyncSession, workspace_id: uuid.UUID) -> str:
    res = await session.execute(
        text("SELECT resolve_workspace_slug(:ws_id)"),
        {"ws_id": workspace_id},
    )
    slug = res.scalar_one_or_none()
    assert slug
    return str(slug)


@pytest.mark.asyncio
async def test_sec_auth_003_authorized_happy_path_non_regression(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 1: Fresh AAL2 admins and normal AAL1 agent callers succeed cleanly."""
    ws_admin = await make_user("s3_ws_admin", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("s3_proj_admin", workspace_role="WORKSPACE_MEMBER")
    member = await make_user("s3_member", workspace_role="WORKSPACE_MEMBER")
    for u in (ws_admin, proj_admin, member):
        await _enroll_totp(api_env.seed, u.id)

    proj_id = await create_project(
        api_env.seed,
        ws_admin.workspace_id,
        identifier="S3P",
        name="S3 Happy Project",
        created_by_id=ws_admin.id,
    )
    await add_role_binding(
        api_env.seed,
        ws_admin.workspace_id,
        proj_admin.id,
        "PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await api_env.seed.commit()
    ws_slug = await _get_workspace_slug(api_env.seed, ws_admin.workspace_id)

    client_id, redirect_uri = await _register_oauth_client(api_env)
    client = api_env.client

    # 1. WORKSPACE_ADMIN with fresh AAL2 session authorizes /mcp/admin via OAuth & device flow
    await _bind_browser_session(api_env, ws_admin, aal_level=2)
    _, challenge = _generate_pkce()
    r_auth = await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "happy-admin",
            "resource": "http://test/mcp/admin",
        },
        follow_redirects=False,
    )
    assert r_auth.status_code == 200, r_auth.text
    csrf_consent = _extract_csrf(r_auth.text)

    r_dec = await client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": "http://test/mcp/admin",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "happy-admin",
            "action": "approve",
            "csrf_token": csrf_consent,
            "scopes": ["admin:read"],
        },
        follow_redirects=False,
    )
    assert r_dec.status_code == 302
    dec_qs = urllib.parse.parse_qs(urllib.parse.urlparse(r_dec.headers["location"]).query)
    assert "code" in dec_qs

    r_dev = await client.post(
        "/oauth/device/authorize",
        data={"client_id": client_id, "resource": "http://test/mcp/admin"},
    )
    assert r_dev.status_code == 200
    r_act = await client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": r_dev.json()["user_code"],
            "approved": True,
            "scopes": ["admin:read"],
            "scope_tier_opt_in": "workspace",
        },
    )
    assert r_act.status_code == 200
    assert r_act.json()["status"] == "approved"

    # 2. WORKSPACE_ADMIN governance MCP keys list and non-owner revocation succeed
    await _bind_browser_session(api_env, member, aal_level=2)
    r_mem_key = await client.post(
        "/api/v1/mcp-keys",
        json={
            "label": "Member Key For Gov Revoke",
            "surface": "agent",
            "scopes": ["agent:read"],
            "scope_tier": "workspace",
        },
    )
    assert r_mem_key.status_code == 201
    mem_key_id = r_mem_key.json()["id"]

    await _bind_browser_session(api_env, ws_admin, aal_level=2)
    r_gov = await client.get("/api/v1/mcp-keys?view=governance")
    assert r_gov.status_code == 200
    assert any(k["id"] == mem_key_id for k in r_gov.json())
    assert (await client.delete(f"/api/v1/mcp-keys/{mem_key_id}")).status_code == 204

    # 3. PROJECT_ADMIN with fresh AAL2 authorizes project-scoped /mcp/admin/w/<slug>/p/S3P
    await _bind_browser_session(api_env, proj_admin, aal_level=2)
    proj_admin_res = f"http://test/mcp/admin/w/{ws_slug}/p/S3P"
    _, ch_proj = _generate_pkce()
    r_pa_auth = await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": ch_proj,
            "code_challenge_method": "S256",
            "state": "happy-pa",
            "resource": proj_admin_res,
        },
        follow_redirects=False,
    )
    assert r_pa_auth.status_code == 200, r_pa_auth.text
    r_pa_dec = await client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": proj_admin_res,
            "code_challenge": ch_proj,
            "code_challenge_method": "S256",
            "state": "happy-pa",
            "action": "approve",
            "csrf_token": _extract_csrf(r_pa_auth.text),
            "scopes": ["admin:read"],
        },
        follow_redirects=False,
    )
    assert r_pa_dec.status_code == 302
    assert "code" in urllib.parse.parse_qs(
        urllib.parse.urlparse(r_pa_dec.headers["location"]).query
    )

    r_pa_dev = await client.post(
        "/oauth/device/authorize",
        data={"client_id": client_id, "resource": proj_admin_res},
    )
    assert (
        await client.post(
            "/api/v1/oauth/device/activate",
            json={
                "user_code": r_pa_dev.json()["user_code"],
                "approved": True,
                "scopes": ["admin:read"],
                "allowed_projects": [str(proj_id)],
            },
        )
    ).status_code == 200

    # 4. WORKSPACE_MEMBER at AAL1 continues to authorize /mcp/agent normally
    await _bind_browser_session(api_env, member, aal_level=1)
    _, ch_mem = _generate_pkce()
    r_mem_auth = await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": ch_mem,
            "code_challenge_method": "S256",
            "state": "happy-mem",
            "resource": "http://test/mcp/agent",
        },
        follow_redirects=False,
    )
    assert r_mem_auth.status_code == 200
    r_mem_dec = await client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": "http://test/mcp/agent",
            "code_challenge": ch_mem,
            "code_challenge_method": "S256",
            "state": "happy-mem",
            "action": "approve",
            "csrf_token": _extract_csrf(r_mem_auth.text),
            "scopes": ["agent:read"],
        },
        follow_redirects=False,
    )
    assert r_mem_dec.status_code == 302
    assert "code" in urllib.parse.parse_qs(
        urllib.parse.urlparse(r_mem_dec.headers["location"]).query
    )


@pytest.mark.asyncio
async def test_sec_auth_003_exploit_and_bypass_closure(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2: Close mfa_pending, non-admin admin-surface, stale AAL2, and Bearer bypasses."""
    ws_admin = await make_user("s3_atk_admin", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("s3_atk_pa", workspace_role="WORKSPACE_MEMBER")
    member = await make_user("s3_atk_member", workspace_role="WORKSPACE_MEMBER")
    for u in (ws_admin, proj_admin, member):
        await _enroll_totp(api_env.seed, u.id)

    secret_proj_name = "Classified M&A Project Name"
    proj_id = await create_project(
        api_env.seed,
        ws_admin.workspace_id,
        identifier="S3X",
        name=secret_proj_name,
        created_by_id=ws_admin.id,
    )
    await add_role_binding(
        api_env.seed,
        ws_admin.workspace_id,
        proj_admin.id,
        "PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await api_env.seed.commit()

    # Seed one MCP key owned by member so governance revocation attempts target a real active key
    await _bind_browser_session(api_env, member, aal_level=2)
    r_seed_key = await api_env.client.post(
        "/api/v1/mcp-keys",
        json={
            "label": "Protected Member Key",
            "surface": "agent",
            "scopes": ["agent:read"],
            "scope_tier": "workspace",
        },
    )
    assert r_seed_key.status_code == 201
    target_key_id = r_seed_key.json()["id"]

    client_id, redirect_uri = await _register_oauth_client(api_env)
    client = api_env.client
    _, challenge = _generate_pkce()

    # Create pending /mcp/admin device authorization
    r_dev = await client.post(
        "/oauth/device/authorize",
        data={"client_id": client_id, "resource": "http://test/mcp/admin"},
    )
    admin_user_code = r_dev.json()["user_code"]

    # Vector A: mfa_pending=True session cannot enumerate projects via GET /oauth/authorize
    await _bind_browser_session(api_env, member, aal_level=1, mfa_pending=True)
    r_pending_html = await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "pending-html",
            "resource": "http://test/mcp/agent",
        },
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert r_pending_html.status_code == 302
    assert r_pending_html.headers["location"].startswith("/login/mfa?next=")
    assert secret_proj_name not in r_pending_html.text

    r_pending_json = await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "pending-json",
            "resource": "http://test/mcp/agent",
        },
        headers={"Accept": "application/json"},
        follow_redirects=False,
    )
    assert r_pending_json.status_code == 403
    assert r_pending_json.json()["code"] == "MFA_VERIFICATION_REQUIRED"

    # Vector B: Non-admin (WORKSPACE_MEMBER at AAL2) & project-only admin blocked on workspace admin
    for non_ws_admin in (member, proj_admin):
        sid, _ = await _bind_browser_session(api_env, non_ws_admin, aal_level=2)
        grants_before = await _count_grants(api_env.seed, non_ws_admin.id)
        codes_before = await _count_codes(api_env.seed, non_ws_admin.id)

        r_na_auth = await client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "na-admin",
                "resource": "http://test/mcp/admin",
            },
            follow_redirects=False,
        )
        assert r_na_auth.status_code == 302
        qs_na = urllib.parse.parse_qs(urllib.parse.urlparse(r_na_auth.headers["location"]).query)
        assert qs_na["error"] == ["access_denied"]
        assert qs_na["error_description"] == ["admin_role_required"]
        assert secret_proj_name not in r_na_auth.text

        crafted_csrf = generate_consent_csrf_token(
            session_hmac_key=b"s" * 32,
            session_id=sid,
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_challenge=challenge,
            state="na-dec",
            surface="admin",
            resource="http://test/mcp/admin",
            code_challenge_method="S256",
            requested_scopes=["admin:read"],
        )
        r_na_dec = await client.post(
            "/oauth/authorize/decision",
            data={
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "resource": "http://test/mcp/admin",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "na-dec",
                "action": "approve",
                "csrf_token": crafted_csrf,
                "scopes": ["admin:read"],
            },
            follow_redirects=False,
        )
        assert r_na_dec.status_code == 302
        qs_dec = urllib.parse.parse_qs(urllib.parse.urlparse(r_na_dec.headers["location"]).query)
        assert qs_dec["error"] == ["access_denied"]
        assert qs_dec["error_description"] == ["admin_role_required"]

        r_na_dev = await client.post(
            "/api/v1/oauth/device/activate",
            json={"user_code": admin_user_code, "approved": True, "scopes": ["admin:read"]},
        )
        assert r_na_dev.status_code == 403
        assert r_na_dev.json()["code"] == "FORBIDDEN"

        assert await _count_grants(api_env.seed, non_ws_admin.id) == grants_before
        assert await _count_codes(api_env.seed, non_ws_admin.id) == codes_before

    # Vector C: Stale AAL2 session (>900s idle) with aal_level=2 still set in DB
    stale_sid, _ = await _bind_browser_session(api_env, ws_admin, aal_level=2)
    stale_ts = datetime.now(UTC) - timedelta(seconds=905)
    await api_env.seed.execute(
        text(
            "UPDATE sessions SET aal2_verified_at = :ts, aal2_last_active_at = :ts WHERE id = :sid"
        ),
        {"ts": stale_ts, "sid": stale_sid},
    )
    await api_env.seed.commit()

    stale_grants_before = await _count_grants(api_env.seed, ws_admin.id)
    r_st_auth = await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "stale-auth",
            "resource": "http://test/mcp/admin",
        },
        follow_redirects=False,
    )
    assert r_st_auth.status_code == 302
    qs_st = urllib.parse.parse_qs(urllib.parse.urlparse(r_st_auth.headers["location"]).query)
    assert qs_st["error"] == ["access_denied"]
    assert qs_st["error_description"] == ["aal2_stale"]

    stale_csrf = generate_consent_csrf_token(
        session_hmac_key=b"s" * 32,
        session_id=stale_sid,
        client_id=client_id,
        redirect_uri=redirect_uri,
        code_challenge=challenge,
        state="stale-dec",
        surface="admin",
        resource="http://test/mcp/admin",
        code_challenge_method="S256",
        requested_scopes=["admin:read"],
    )
    r_st_dec = await client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": "http://test/mcp/admin",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "stale-dec",
            "action": "approve",
            "csrf_token": stale_csrf,
            "scopes": ["admin:read"],
        },
        follow_redirects=False,
    )
    assert r_st_dec.status_code == 302
    qs_st_dec = urllib.parse.parse_qs(urllib.parse.urlparse(r_st_dec.headers["location"]).query)
    assert qs_st_dec["error_description"] == ["aal2_stale"]

    r_st_dev = await client.post(
        "/api/v1/oauth/device/activate",
        json={"user_code": admin_user_code, "approved": True, "scopes": ["admin:read"]},
    )
    assert r_st_dev.status_code == 403
    assert r_st_dev.json()["code"] == "AAL2_STALE"
    assert await _count_grants(api_env.seed, ws_admin.id) == stale_grants_before

    r_st_gov = await client.get("/api/v1/mcp-keys?view=governance")
    assert r_st_gov.status_code == 403
    assert r_st_gov.json()["code"] == "AAL2_STALE"

    r_st_del = await client.delete(f"/api/v1/mcp-keys/{target_key_id}")
    assert r_st_del.status_code == 403
    assert r_st_del.json()["code"] == "AAL2_STALE"

    # Also verify stale aal2_verified_at when session_id=None (oidc / stateless stale fallback)
    pre_csrf = generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)
    client.cookies.set(CSRF_COOKIE_NAME, pre_csrf)
    client.headers[CSRF_HEADER_NAME] = pre_csrf
    api_env.resolver.principal = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=ws_admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        session_id=None,
        aal2_verified_at=stale_ts.replace(tzinfo=None),
    )
    assert (await client.get("/api/v1/mcp-keys?view=governance")).json()["code"] == "AAL2_STALE"
    assert (await client.delete(f"/api/v1/mcp-keys/{target_key_id}")).json()["code"] == "AAL2_STALE"
    r_st_nosid_auth = await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "nosid-stale",
            "resource": "http://test/mcp/admin",
        },
        follow_redirects=False,
    )
    assert urllib.parse.parse_qs(urllib.parse.urlparse(r_st_nosid_auth.headers["location"]).query)[
        "error_description"
    ] == ["aal2_stale"]

    # Vector D: Bearer / MCP credential rejected on admin OAuth & MCP key governance
    api_env.resolver.principal = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=ws_admin.workspace_id,
        token_scopes=("admin:read",),
        aal_level=2,
        session_id=None,
        is_mcp_credential=True,
        token_kind="api_key",  # noqa: S106
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="admin",
            workspace_allowlist=frozenset({ws_admin.workspace_id}),
            has_aal2_provenance=True,
        ),
    )
    bearer_hdr = {"Authorization": "Bearer kb_adm_synthetic_bearer"}
    r_b_auth = await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "bearer-auth",
            "resource": "http://test/mcp/admin",
        },
        headers=bearer_hdr,
        follow_redirects=False,
    )
    assert r_b_auth.status_code == 302
    assert urllib.parse.parse_qs(urllib.parse.urlparse(r_b_auth.headers["location"]).query)[
        "error_description"
    ] == ["admin_role_required"]
    r_b_dev = await client.post(
        "/api/v1/oauth/device/activate",
        headers=bearer_hdr,
        json={"user_code": admin_user_code, "approved": True, "scopes": ["admin:read"]},
    )
    assert r_b_dev.status_code == 403
    assert r_b_dev.json()["code"] == "FORBIDDEN"

    assert (
        await client.get("/api/v1/mcp-keys?view=governance", headers=bearer_hdr)
    ).status_code == 403
    # p6_71 RLS hides non-owned keys from admin:read before the governance check (404 anti-enum).
    assert (
        await client.delete(f"/api/v1/mcp-keys/{target_key_id}", headers=bearer_hdr)
    ).status_code in (403, 404)

    # With admin:write + is_mcp_credential=True, governance revocation MUST still return 403.
    api_env.resolver.principal = replace(
        api_env.resolver.principal, token_scopes=("admin:read", "admin:write")
    )
    assert (
        await client.delete(f"/api/v1/mcp-keys/{target_key_id}", headers=bearer_hdr)
    ).status_code == 403

    # Verify device code stays pending and target key was never revoked
    dev_row = (
        await api_env.seed.execute(
            select(OAuthDeviceCode).where(OAuthDeviceCode.user_code == admin_user_code)
        )
    ).scalar_one()
    assert dev_row.status == "pending"
    target_revoked = (
        await api_env.seed.execute(
            text("SELECT revoked_at FROM mcp_api_keys WHERE id = :id"),
            {"id": target_key_id},
        )
    ).scalar_one()
    assert target_revoked is None


@pytest.mark.asyncio
async def test_sec_auth_003_environment_and_mode_compatibility(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 3: Real cookie+CSRF flow with mfa_pending->AAL2, personal AAL1, and admin deny."""
    ws_admin = await make_user("s3_mode_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("s3_mode_member", workspace_role="WORKSPACE_MEMBER")
    await _enroll_totp(api_env.seed, ws_admin.id)
    await _enroll_totp(api_env.seed, member.id)

    client_id, redirect_uri = await _register_oauth_client(api_env)
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    session_service = SessionService(b"s" * 32)
    app.state.session_service = session_service
    real_resolver = SessionCookieResolver(session_service, app.state.session_factory)
    orig_resolve = api_env.resolver.resolve

    async def _cookie_resolve(request: Any) -> PrincipalContext | None:  # noqa: ANN401
        return await real_resolver.resolve(request)

    pending_issued = await session_service.create_after_login(
        api_env.seed,
        principal_id=ws_admin.id,
        workspace_id=ws_admin.workspace_id,
        aal_level=1,
        mfa_pending=True,
    )
    full_issued = await session_service.create_after_login(
        api_env.seed,
        principal_id=ws_admin.id,
        workspace_id=ws_admin.workspace_id,
        aal_level=2,
        mfa_pending=False,
    )
    await api_env.seed.commit()

    _, challenge = _generate_pkce()
    api_env.resolver.resolve = _cookie_resolve  # type: ignore[method-assign]
    try:
        # 1. Real cookie with mfa_pending=True blocked on GET /oauth/authorize
        api_env.client.cookies.set(SESSION_COOKIE_NAME, pending_issued.cookie_val)
        r_pend = await api_env.client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "real-pending",
                "resource": "http://test/mcp/admin",
            },
            headers={"Accept": "application/json"},
            follow_redirects=False,
        )
        assert r_pend.status_code == 403
        assert r_pend.json()["code"] == "MFA_VERIFICATION_REQUIRED"

        # 2. Full AAL2 cookie + CSRF works on admin OAuth & governance endpoints
        csrf_tok = generate_csrf_token(full_issued.session_id, b"\x00" * 32)
        api_env.client.cookies.set(SESSION_COOKIE_NAME, full_issued.cookie_val)
        api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
        api_env.client.headers[CSRF_HEADER_NAME] = csrf_tok
        api_env.client.headers["Origin"] = "http://test"

        r_ok = await api_env.client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "real-aal2",
                "resource": "http://test/mcp/admin",
            },
            follow_redirects=False,
        )
        assert r_ok.status_code == 200
        assert (await api_env.client.get("/api/v1/mcp-keys?view=governance")).status_code == 200
    finally:
        api_env.resolver.resolve = orig_resolve  # type: ignore[method-assign]

    # 3. Personal view=mine and owner self-revocation at AAL1 remain intact
    await _bind_browser_session(api_env, member, aal_level=2)
    r_own = await api_env.client.post(
        "/api/v1/mcp-keys",
        json={
            "label": "Member Self Key",
            "surface": "agent",
            "scopes": ["agent:read"],
            "scope_tier": "workspace",
        },
    )
    own_key_id = r_own.json()["id"]
    await _bind_browser_session(api_env, member, aal_level=1)
    assert (await api_env.client.get("/api/v1/mcp-keys?view=mine")).status_code == 200
    assert (await api_env.client.delete(f"/api/v1/mcp-keys/{own_key_id}")).status_code == 204

    # 4. Denying an /mcp/admin device code (approved=False) succeeds even at AAL1
    r_dev = await api_env.client.post(
        "/oauth/device/authorize",
        data={"client_id": client_id, "resource": "http://test/mcp/admin"},
    )
    r_deny = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={"user_code": r_dev.json()["user_code"], "approved": False},
    )
    assert r_deny.status_code == 200
    assert r_deny.json()["status"] == "denied"


@pytest.mark.asyncio
async def test_sec_auth_003_resource_and_boundary_limits(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 4: Exact 900s AAL2 sliding boundary, naive timestamp, and resource project lookup."""
    ws_admin = await make_user("s3_bnd_admin", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("s3_bnd_pa", workspace_role="WORKSPACE_MEMBER")
    other_pa = await make_user("s3_bnd_other_pa", workspace_role="WORKSPACE_MEMBER")
    for u in (ws_admin, proj_admin, other_pa):
        await _enroll_totp(api_env.seed, u.id)

    proj_a = await create_project(
        api_env.seed,
        ws_admin.workspace_id,
        identifier="S3A",
        name="Boundary A",
        created_by_id=ws_admin.id,
    )
    proj_b = await create_project(
        api_env.seed,
        ws_admin.workspace_id,
        identifier="S3B",
        name="Boundary B",
        created_by_id=ws_admin.id,
    )
    await add_role_binding(
        api_env.seed,
        ws_admin.workspace_id,
        proj_admin.id,
        "PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_a,
    )
    await add_role_binding(
        api_env.seed,
        ws_admin.workspace_id,
        other_pa.id,
        "PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_b,
    )
    await api_env.seed.commit()
    ws_slug = await _get_workspace_slug(api_env.seed, ws_admin.workspace_id)
    client_id, redirect_uri = await _register_oauth_client(api_env)

    # 1. Exact 900s sliding window: 890s passes, 905s fails
    sid, _ = await _bind_browser_session(api_env, ws_admin, aal_level=2)
    near_exp = datetime.now(UTC) - timedelta(seconds=890)
    await api_env.seed.execute(
        text(
            "UPDATE sessions SET aal2_verified_at = :ts, aal2_last_active_at = :ts WHERE id = :sid"
        ),
        {"ts": near_exp, "sid": sid},
    )
    await api_env.seed.commit()

    _, ch = _generate_pkce()
    assert (
        await api_env.client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": ch,
                "code_challenge_method": "S256",
                "state": "bnd-890",
                "resource": "http://test/mcp/admin",
            },
            follow_redirects=False,
        )
    ).status_code == 200
    assert (await api_env.client.get("/api/v1/mcp-keys?view=governance")).status_code == 200

    # Check naive tzinfo=None fresh fallback on session_id=None
    api_env.resolver.principal = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=ws_admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        session_id=None,
        aal2_verified_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=60),
    )
    assert (await api_env.client.get("/api/v1/mcp-keys?view=governance")).status_code == 200

    # Push past 900s -> 403 AAL2_STALE
    past_exp = datetime.now(UTC) - timedelta(seconds=905)
    await _bind_browser_session(api_env, ws_admin, aal_level=2)
    # Re-read newly bound sid from resolver
    cur_sid = api_env.resolver.principal.session_id
    await api_env.seed.execute(
        text(
            "UPDATE sessions SET aal2_verified_at = :ts, aal2_last_active_at = :ts WHERE id = :sid"
        ),
        {"ts": past_exp, "sid": cur_sid},
    )
    await api_env.seed.commit()
    assert (await api_env.client.get("/api/v1/mcp-keys?view=governance")).json()[
        "code"
    ] == "AAL2_STALE"

    # 2. Project-scoped device authorization without body.allowed_projects resolves resource S3A
    r_dev = await api_env.client.post(
        "/oauth/device/authorize",
        data={"client_id": client_id, "resource": f"http://test/mcp/admin/w/{ws_slug}/p/S3A"},
    )
    ucode = r_dev.json()["user_code"]

    # Admin of S3B cannot approve S3A admin device code (even with allowed_projects=[proj_b])
    await _bind_browser_session(api_env, other_pa, aal_level=2)
    r_wrong_pa = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={"user_code": ucode, "approved": True, "scopes": ["admin:read"]},
    )
    assert r_wrong_pa.status_code == 403
    assert r_wrong_pa.json()["code"] == "FORBIDDEN"

    r_swap_pa = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["admin:read"],
            "allowed_projects": [str(proj_b)],
        },
    )
    assert r_swap_pa.status_code == 403
    assert r_swap_pa.json()["code"] == "FORBIDDEN"

    # Even a WORKSPACE_ADMIN cannot approve an S3A code while swapping allowed_projects to S3B
    await _bind_browser_session(api_env, ws_admin, aal_level=2)
    r_swap_ws = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["admin:read"],
            "allowed_projects": [str(proj_b)],
        },
    )
    assert r_swap_ws.status_code == 403
    assert r_swap_ws.json()["code"] == "FORBIDDEN"

    # Admin of S3A approves S3A admin device code without specifying allowed_projects
    await _bind_browser_session(api_env, proj_admin, aal_level=2)
    r_right_pa = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={"user_code": ucode, "approved": True, "scopes": ["admin:read"]},
    )
    assert r_right_pa.status_code == 200
    assert r_right_pa.json()["status"] == "approved"
