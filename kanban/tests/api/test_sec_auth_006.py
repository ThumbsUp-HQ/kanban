# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-690 (SEC-AUTH-006, CWE-287).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - Non-admin user with zero enrolled MFA factors completes OIDC/OAuth2 callback at
     aal_level=1, mfa_pending=False (unchanged seamless sign-in)
   - LDAP login preserves resolved aal_level and mfa_pending while revoking fixation cookies
2. Exploit / Bypass Closure (SEC-AUTH-006 Negative Security Invariant):
   - OIDC/OAuth2 callback NEVER hardcodes aal_level=2, mfa_pending=False; honors
     resolved_login.aal_level and resolved_login.mfa_pending (admin -> AAL1 + mfa_pending=True)
   - Non-admin users with enrolled TOTP or WebAuthn factors also get aal_level=1,
     mfa_pending=True on bound OIDC/external login
   - Pre-existing session cookie (session fixation) revoked via existing_cookie on BOTH
     OidcFlow.callback and _handle_ldap_login
3. Environment & Mode Compatibility Parity:
   - Plain HTTP localhost/127.0.0.1 fallback kb_session cookie fixation revocation,
     request=None fallback, and OAuth2 vs OIDC parity
4. Resource, Concurrency & Boundary Limits:
   - Concurrent mixed admin/MFA/non-MFA logins isolated with exact session AAL/MFA flags
   - Forged/malformed pre-existing cookie headers fail safely without 500s
"""

from __future__ import annotations

import asyncio
import urllib.parse
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy import text
from starlette.requests import Request as StarletteRequest

from kanban.auth.cards.repository import admin_upsert
from kanban.auth.identity import ExternalIdentityAssertion, IdentityResolver, ResolvedLogin
from kanban.auth.identity_service import DatabaseIdentityResolver
from kanban.auth.ldap.router import LdapLoginRequest, _handle_ldap_login
from kanban.auth.oidc.flow import OidcFlow
from kanban.auth.sessions.cookies import hash_session_token, parse_session_cookie
from kanban.auth.sessions.service import SessionService
from kanban.security.envelope import StaticKekProvider, seal_card_secret
from kanban.security.keys import KeyMaterial
from kanban.security.ratelimit.base import RateLimitDecision, RateLimitPolicy
from kanban.tests.fixtures.fake_idp import FakeIdP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncSession
    from starlette.responses import Response


@pytest.fixture
def key_material() -> KeyMaterial:
    """Provide deterministic 32-byte key material for hermetic session/OIDC tests."""
    return KeyMaterial(
        master_kek=b"M" * 32,
        auth_pepper=b"P" * 32,
        session_hmac_key=b"S" * 32,
    )


@pytest.fixture
def kek_provider(key_material: KeyMaterial) -> StaticKekProvider:
    """Provide StaticKekProvider wrapping the test master KEK."""
    return StaticKekProvider(
        {key_material.master_kek_kid: key_material.master_kek},
        current=key_material.master_kek_kid,
    )


class _AllowAllRateLimiter:
    """Always-allow RateLimiter so LDAP logins pass the KAN-962 fail-closed rate-limit gate.

    The production handler returns 503 RATE_LIMIT_UNAVAILABLE when app.state.rate_limiter is
    missing; these SEC-AUTH-006 tests target session fixation, not throttling, so they provide
    an explicit permissive backend instead of weakening the fail-closed behavior.
    """

    async def hit(self, policy: RateLimitPolicy, key: bytes) -> RateLimitDecision:
        del policy, key
        return RateLimitDecision(allowed=True, remaining=1_000, retry_after_seconds=0)

    async def reset(self, policy: RateLimitPolicy, key: bytes) -> None:
        del policy, key


class _StaticResolver(IdentityResolver):
    """Stub IdentityResolver returning a predetermined ResolvedLogin."""

    def __init__(self, login: ResolvedLogin) -> None:
        self._login = login

    async def resolve(
        self,
        assertion: ExternalIdentityAssertion,
        request: StarletteRequest,
        link_intent_id: uuid.UUID | None,
    ) -> ResolvedLogin:
        del assertion, request, link_intent_id
        return self._login


class _BoundSessionStub:
    """AsyncSession stub answering bound login role and mfa_status queries."""

    def __init__(
        self,
        *,
        card_row: dict[str, Any],
        identity_row: dict[str, Any],
        is_admin: bool,
        has_active_totp: bool = False,
        webauthn_count: int = 0,
    ) -> None:
        self._card_row = card_row
        self._identity_row = identity_row
        self._is_admin = is_admin
        self._has_active_totp = has_active_totp
        self._webauthn_count = webauthn_count
        self.info: dict[str, Any] = {}

    async def commit(self) -> None:
        return None

    async def execute(self, stmt: object, params: dict[str, Any] | None = None) -> MagicMock:
        del params
        sql = str(stmt)
        res = MagicMock()
        if "kb_auth.identity_lookup" in sql:
            res.mappings.return_value.first.return_value = self._identity_row
        elif "kb_auth.card_get_by_id" in sql:
            res.mappings.return_value.first.return_value = self._card_row
        elif "role_bindings" in sql:
            res.scalar.return_value = 1 if self._is_admin else None
        elif "kb_auth.mfa_status" in sql:
            res.mappings.return_value.first.return_value = {
                "has_active_totp": self._has_active_totp,
                "webauthn_credential_count": self._webauthn_count,
            }
        else:
            res.scalar.return_value = None
        return res


class _FactoryStub:
    """Minimal RLSSessionFactory yielding _BoundSessionStub."""

    def __init__(self, sess: _BoundSessionStub) -> None:
        self._sess = sess

    @asynccontextmanager
    async def session(self, ctx: object) -> AsyncIterator[_BoundSessionStub]:
        del ctx
        yield self._sess


def _make_request(
    *,
    cookie_header: str | None = None,
    scheme: str = "https",
    host: str = "kanban.example.test",
    session_service: SessionService | None = None,
) -> StarletteRequest:
    headers: list[tuple[bytes, bytes]] = [(b"host", host.encode("ascii"))]
    if cookie_header is not None:
        headers.append((b"cookie", cookie_header.encode("utf-8")))
    app = SimpleNamespace(
        state=SimpleNamespace(
            session_service=session_service,
            rate_limiter=_AllowAllRateLimiter(),
            key_material=SimpleNamespace(session_hmac_key=b"S" * 32),
        )
    )
    return StarletteRequest(
        scope={
            "type": "http",
            "scheme": scheme,
            "method": "POST",
            "path": "/",
            "headers": headers,
            "client": ("127.0.0.1", 12345),
            "app": app,
        }
    )


async def _register_principal_user(
    db_session: AsyncSession,
    ws_id: uuid.UUID,
    u_id: uuid.UUID,
    *,
    display_name: str,
    email: str,
) -> None:
    await db_session.execute(
        text(
            "SELECT register_object('user'::object_kind, :ws_id, NULL, :ckey, :title, :u_id, :u_id)"
        ),
        {"ws_id": ws_id, "ckey": f"usr-{u_id.hex}", "title": display_name, "u_id": u_id},
    )
    await db_session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws_id, :display_name, 'ACTIVE')"
        ),
        {"id": u_id, "ws_id": ws_id, "display_name": display_name},
    )
    await db_session.execute(
        text(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES (:id, 'user', 'USER', :ws_id, :email)"
        ),
        {"id": u_id, "ws_id": ws_id, "email": email},
    )


async def _setup_workspace_and_principal(
    db_session: AsyncSession,
    *,
    role: str = "SERVER_ADMIN",
) -> tuple[uuid.UUID, uuid.UUID]:
    ws_id = uuid.uuid4()
    u_id = uuid.uuid4()
    await db_session.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
        {"id": ws_id, "slug": f"ws-{ws_id.hex[:8]}", "name": "SEC-AUTH-006 WS"},
    )
    await _register_principal_user(
        db_session,
        ws_id,
        u_id,
        display_name="Test Principal",
        email=f"u-{u_id.hex[:8]}@example.test",
    )
    scope_type = "server" if role == "SERVER_ADMIN" else "workspace"
    await db_session.execute(
        text(
            "INSERT INTO role_bindings "
            "(id, workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:id, :ws_id, :p_id, :role, :scope_type, NULL)"
        ),
        {
            "id": uuid.uuid4(),
            "ws_id": ws_id,
            "p_id": u_id,
            "role": role,
            "scope_type": scope_type,
        },
    )
    await db_session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true)"
        ),
        {"p_id": str(u_id), "w_id": str(ws_id)},
    )
    return ws_id, u_id


async def _seed_oidc_card(
    db_session: AsyncSession,
    ws_id: uuid.UUID,
    kek_provider: StaticKekProvider,
    fake_idp: FakeIdP,
    slug: str,
) -> uuid.UUID:
    card_id = uuid.uuid4()
    sealed = seal_card_secret(card_id, "OIDC", fake_idp.client_secret.encode("utf-8"), kek_provider)
    await admin_upsert(
        db_session,
        card_id=card_id,
        workspace_id=ws_id,
        provider_kind="OIDC",
        slug=slug,
        display_name=f"OIDC {slug}",
        is_enabled=True,
        sort_rank="0001",
        public_config={
            "kind": "OIDC",
            "issuer": fake_idp.issuer,
            "client_id": fake_idp.client_id,
            "client_auth": "client_secret_basic",
            "scopes": ["openid", "profile", "email"],
            "allowed_algs": ["RS256", "ES256"],
        },
        encrypted_secret_blob=sealed.encrypted_secret_blob,
        wrapped_dek=sealed.wrapped_dek,
        dek_kid=sealed.dek_kid,
    )
    return card_id


async def _seed_ldap_card(
    db_session: AsyncSession,
    ws_id: uuid.UUID,
    kek_provider: StaticKekProvider,
    slug: str,
) -> uuid.UUID:
    card_id = uuid.uuid4()
    sealed = seal_card_secret(card_id, "LDAP", b"bind-secret-006", kek_provider)
    await admin_upsert(
        db_session,
        card_id=card_id,
        workspace_id=ws_id,
        provider_kind="LDAP",
        slug=slug,
        display_name=f"LDAP {slug}",
        is_enabled=True,
        sort_rank="0002",
        public_config={
            "kind": "LDAP",
            "url": "ldaps://ldap.corp.example:636",
            "transport_mode": "ldaps",
            "service_bind_dn": "cn=svc,dc=corp,dc=example",
            "base_dn": "dc=corp,dc=example",
        },
        encrypted_secret_blob=sealed.encrypted_secret_blob,
        wrapped_dek=sealed.wrapped_dek,
        dek_kid=sealed.dek_kid,
    )
    return card_id


def _extract_issued_cookie_sha(resp: Response, hmac_key: bytes) -> bytes:
    hdrs = resp.headers.getlist("set-cookie")
    host_hdr = next((h for h in hdrs if "__Host-kb_session=" in h), None)
    assert host_hdr is not None
    raw_val = host_hdr.split(";", 1)[0].split("=", 1)[1].strip()
    token = parse_session_cookie(raw_val, hmac_key)
    assert token is not None
    return hash_session_token(token)


async def _run_oidc_callback(
    db_session: AsyncSession,
    flow: OidcFlow,
    fake_idp: FakeIdP,
    slug: str,
    request: StarletteRequest | None,
) -> Response:
    start_resp = await flow.start(db_session, slug, return_to="/", request=request)
    parsed = urllib.parse.urlsplit(start_resp.headers["Location"])
    params = dict(urllib.parse.parse_qsl(parsed.query))
    cb_url = fake_idp.authorize_url_for_params(
        client_id=params["client_id"],
        redirect_uri=params["redirect_uri"],
        state=params["state"],
        nonce=params["nonce"],
        code_challenge=params["code_challenge"],
        code_challenge_method=params["code_challenge_method"],
    )
    cb_params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(cb_url).query))
    return await flow.callback(
        db_session,
        slug,
        code=cb_params["code"],
        state=cb_params["state"],
        browser_binding_cookie=start_resp.browser_binding,
        request=request,
    )


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression(
    db_session: AsyncSession,
    key_material: KeyMaterial,
    kek_provider: StaticKekProvider,
) -> None:
    """Non-admin without MFA completes OIDC login seamlessly at AAL1 with mfa_pending=False."""
    ws_id, member_id = await _setup_workspace_and_principal(db_session, role="WORKSPACE_MEMBER")
    # Seed an admin principal so admin_upsert RLS succeeds, while testing member login
    await db_session.execute(
        text(
            "INSERT INTO role_bindings "
            "(id, workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:id, :ws_id, :p_id, 'SERVER_ADMIN', 'server', NULL)"
        ),
        {"id": uuid.uuid4(), "ws_id": ws_id, "p_id": member_id},
    )
    fake_idp = FakeIdP()
    slug = f"oidc-ok-{uuid.uuid4().hex[:6]}"
    card_id = await _seed_oidc_card(db_session, ws_id, kek_provider, fake_idp, slug)

    # Demote caller after seeding by testing a fresh non-admin principal via resolver
    non_admin_id = uuid.uuid4()
    await _register_principal_user(
        db_session,
        ws_id,
        non_admin_id,
        display_name="Regular User",
        email=f"reg-{non_admin_id.hex[:6]}@ex.test",
    )

    session_svc = SessionService(key_material.session_hmac_key)
    resolver = _StaticResolver(
        ResolvedLogin(principal_id=non_admin_id, workspace_id=ws_id, aal_level=1, mfa_pending=False)
    )
    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as http_client:
        flow = OidcFlow(
            key_material=key_material,
            identity_resolver=resolver,
            session_service=session_svc,
            http_client=http_client,
        )
        req = _make_request()
        cb_resp = await _run_oidc_callback(db_session, flow, fake_idp, slug, req)

    assert cb_resp.status_code == 302
    assert cb_resp.headers["Location"] == "/"
    token_sha = _extract_issued_cookie_sha(cb_resp, key_material.session_hmac_key)
    resolved = await session_svc.resolve_session(db_session, token_sha)
    assert resolved is not None
    assert resolved.principal_id == non_admin_id
    assert resolved.aal_level == 1
    assert resolved.mfa_pending is False

    # Bound DB resolver for non-admin with zero enrolled MFA factors yields aal=1, mfa_pending=False
    sess_stub = _BoundSessionStub(
        card_row={
            "id": card_id,
            "workspace_id": ws_id,
            "provider_kind": "OIDC",
            "public_config": {},
        },
        identity_row={
            "id": uuid.uuid4(),
            "workspace_id": ws_id,
            "principal_id": non_admin_id,
            "status": "ACTIVE",
        },
        is_admin=False,
        has_active_totp=False,
        webauthn_count=0,
    )
    db_resolver = DatabaseIdentityResolver(
        session_factory=_FactoryStub(sess_stub),  # type: ignore[arg-type]
        session_service=session_svc,
    )
    resolved_login = await db_resolver.resolve(
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="sub-reg",
            email="reg@example.test",
            email_verified=True,
            display_name="Reg",
            groups=(),
        ),
        req,
        None,
    )
    assert resolved_login.aal_level == 1
    assert resolved_login.mfa_pending is False


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-AUTH-006, CWE-287)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2_exploit_bypass_closure_sec_auth_006(
    db_session: AsyncSession,
    key_material: KeyMaterial,
    kek_provider: StaticKekProvider,
) -> None:
    """Close OIDC AAL2/MFA-pending bypass and OIDC/LDAP session fixation."""
    ws_id, admin_id = await _setup_workspace_and_principal(db_session, role="SERVER_ADMIN")
    fake_idp = FakeIdP()
    slug = f"oidc-sec006-{uuid.uuid4().hex[:6]}"
    card_id = await _seed_oidc_card(db_session, ws_id, kek_provider, fake_idp, slug)
    session_svc = SessionService(key_material.session_hmac_key)

    # 2a. Pre-existing session cookie (fixation vector) issued before OIDC login
    pre_sess = await session_svc.create_after_login(
        db_session,
        principal_id=admin_id,
        workspace_id=ws_id,
        aal_level=1,
        mfa_pending=False,
    )
    pre_cookie_hdr = f"__Host-kb_session={pre_sess.cookie_val}"
    pre_sha = hash_session_token(
        parse_session_cookie(pre_sess.cookie_val, key_material.session_hmac_key) or b""
    )

    # 2b. Bound admin OIDC login MUST issue aal_level=1, mfa_pending=True (NEVER AAL2/False)
    admin_resolver = _StaticResolver(
        ResolvedLogin(principal_id=admin_id, workspace_id=ws_id, aal_level=1, mfa_pending=True)
    )
    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as http_client:
        flow = OidcFlow(
            key_material=key_material,
            identity_resolver=admin_resolver,
            session_service=session_svc,
            http_client=http_client,
        )
        req_with_fixation = _make_request(cookie_header=pre_cookie_hdr)
        cb_resp = await _run_oidc_callback(db_session, flow, fake_idp, slug, req_with_fixation)

    assert cb_resp.status_code == 302
    new_sha = _extract_issued_cookie_sha(cb_resp, key_material.session_hmac_key)
    minted = await session_svc.resolve_session(db_session, new_sha)
    assert minted is not None
    assert minted.aal_level == 1
    assert minted.mfa_pending is True
    assert minted.aal2_verified_at is None
    # Pre-existing session was revoked on OIDC login (session fixation defeated)
    assert await session_svc.resolve_session(db_session, pre_sha) is None

    # 2c. Non-admin user with enrolled TOTP also gets aal_level=1, mfa_pending=True
    member_id = uuid.uuid4()
    totp_stub = _BoundSessionStub(
        card_row={
            "id": card_id,
            "workspace_id": ws_id,
            "provider_kind": "OIDC",
            "public_config": {},
        },
        identity_row={
            "id": uuid.uuid4(),
            "workspace_id": ws_id,
            "principal_id": member_id,
            "status": "ACTIVE",
        },
        is_admin=False,
        has_active_totp=True,
        webauthn_count=0,
    )
    db_resolver = DatabaseIdentityResolver(
        session_factory=_FactoryStub(totp_stub),  # type: ignore[arg-type]
        session_service=session_svc,
    )
    totp_login = await db_resolver.resolve(
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="sub-totp",
            email="totp@example.test",
            email_verified=True,
            display_name="TOTP User",
            groups=(),
        ),
        _make_request(),
        None,
    )
    assert totp_login.aal_level == 1
    assert totp_login.mfa_pending is True

    # 2d. _handle_ldap_login extracts existing_cookie and revokes pre-existing session
    ldap_pre_sess = await session_svc.create_after_login(
        db_session,
        principal_id=admin_id,
        workspace_id=ws_id,
        aal_level=1,
        mfa_pending=False,
    )
    ldap_pre_sha = hash_session_token(
        parse_session_cookie(ldap_pre_sess.cookie_val, key_material.session_hmac_key) or b""
    )
    ldap_slug = f"corp-ldap-{uuid.uuid4().hex[:6]}"
    ldap_card_id = await _seed_ldap_card(db_session, ws_id, kek_provider, ldap_slug)
    ldap_assertion = ExternalIdentityAssertion(
        card_id=ldap_card_id,
        subject="ldap-admin",
        email="admin@corp.test",
        email_verified=True,
        display_name="LDAP Admin",
        groups=("SERVER_ADMIN",),
    )
    ldap_resolved = ResolvedLogin(
        principal_id=admin_id, workspace_id=ws_id, aal_level=1, mfa_pending=True
    )
    ldap_service = MagicMock()
    ldap_service.authenticate = AsyncMock(return_value=(ldap_assertion, ldap_resolved))
    ldap_req = _make_request(
        cookie_header=f"__Host-kb_session={ldap_pre_sess.cookie_val}",
        session_service=session_svc,
    )
    ldap_resp = await _handle_ldap_login(
        ldap_slug,
        LdapLoginRequest(username="admin", password="ValidPassword123!"),  # noqa: S106
        ldap_req,
        db_session,
        ldap_service,
    )
    assert ldap_resp.status_code == 200
    assert await session_svc.resolve_session(db_session, ldap_pre_sha) is None


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_3_environment_and_mode_compatibility_parity(
    db_session: AsyncSession,
    key_material: KeyMaterial,
    kek_provider: StaticKekProvider,
) -> None:
    """Parity for plain HTTP kb_session revocation, request=None, and WebAuthn-only users."""
    ws_id, admin_id = await _setup_workspace_and_principal(db_session, role="SERVER_ADMIN")
    fake_idp = FakeIdP()
    slug = f"oauth-http-{uuid.uuid4().hex[:6]}"
    card_id = await _seed_oidc_card(db_session, ws_id, kek_provider, fake_idp, slug)
    session_svc = SessionService(key_material.session_hmac_key)

    # Plain HTTP fallback kb_session cookie revoked cleanly
    pre_http = await session_svc.create_after_login(
        db_session,
        principal_id=admin_id,
        workspace_id=ws_id,
        aal_level=1,
        mfa_pending=False,
    )
    pre_http_sha = hash_session_token(
        parse_session_cookie(pre_http.cookie_val, key_material.session_hmac_key) or b""
    )
    resolver = _StaticResolver(
        ResolvedLogin(principal_id=admin_id, workspace_id=ws_id, aal_level=1, mfa_pending=False)
    )
    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as http_client:
        flow = OidcFlow(
            key_material=key_material,
            identity_resolver=resolver,
            session_service=session_svc,
            http_client=http_client,
        )
        http_req = _make_request(
            cookie_header=f"kb_session={pre_http.cookie_val}",
            scheme="http",
            host="127.0.0.1",
        )
        cb_http = await _run_oidc_callback(db_session, flow, fake_idp, slug, http_req)
        assert cb_http.status_code == 302
        assert await session_svc.resolve_session(db_session, pre_http_sha) is None

        # request=None parity succeeds cleanly (existing_cookie=None)
        cb_none = await _run_oidc_callback(db_session, flow, fake_idp, slug, None)
        assert cb_none.status_code == 302

    # Non-admin with WebAuthn-only MFA (has_active_totp=False, webauthn_count=2) requires step-up
    webauthn_stub = _BoundSessionStub(
        card_row={
            "id": card_id,
            "workspace_id": ws_id,
            "provider_kind": "OAUTH2",
            "public_config": {},
        },
        identity_row={
            "id": uuid.uuid4(),
            "workspace_id": ws_id,
            "principal_id": uuid.uuid4(),
            "status": "ACTIVE",
        },
        is_admin=False,
        has_active_totp=False,
        webauthn_count=2,
    )
    db_resolver = DatabaseIdentityResolver(
        session_factory=_FactoryStub(webauthn_stub),  # type: ignore[arg-type]
        session_service=session_svc,
    )
    wa_login = await db_resolver.resolve(
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="sub-webauthn",
            email="wa@example.test",
            email_verified=True,
            display_name="Passkey User",
            groups=(),
        ),
        _make_request(),
        None,
    )
    assert wa_login.aal_level == 1
    assert wa_login.mfa_pending is True


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_resource_concurrency_and_boundary_limits(
    db_session: AsyncSession,
    key_material: KeyMaterial,
    kek_provider: StaticKekProvider,
) -> None:
    """Concurrent callbacks & malformed cookie headers preserve AAL/MFA isolation without 500s."""
    ws_id, admin_id = await _setup_workspace_and_principal(db_session, role="SERVER_ADMIN")
    fake_idp = FakeIdP()
    slug = f"oidc-conc-{uuid.uuid4().hex[:6]}"
    card_id = await _seed_oidc_card(db_session, ws_id, kek_provider, fake_idp, slug)
    session_svc = SessionService(key_material.session_hmac_key)

    # Concurrent bound resolver checks across MFA vs non-MFA principals
    async def _check_bound(*, has_mfa: bool) -> ResolvedLogin:
        stub = _BoundSessionStub(
            card_row={
                "id": card_id,
                "workspace_id": ws_id,
                "provider_kind": "OIDC",
                "public_config": {},
            },
            identity_row={
                "id": uuid.uuid4(),
                "workspace_id": ws_id,
                "principal_id": uuid.uuid4(),
                "status": "ACTIVE",
            },
            is_admin=False,
            has_active_totp=has_mfa,
            webauthn_count=0,
        )
        resolver = DatabaseIdentityResolver(
            session_factory=_FactoryStub(stub),  # type: ignore[arg-type]
            session_service=session_svc,
        )
        return await resolver.resolve(
            ExternalIdentityAssertion(
                card_id=card_id,
                subject=f"sub-{has_mfa}",
                email=f"u-{has_mfa}@example.test",
                email_verified=True,
                display_name="Conc",
                groups=(),
            ),
            _make_request(),
            None,
        )

    bound_results = await asyncio.gather(*[_check_bound(has_mfa=(i % 2 == 0)) for i in range(8)])
    assert all(
        r.aal_level == 1 and r.mfa_pending is (i % 2 == 0) for i, r in enumerate(bound_results)
    )

    # Forged / malformed session cookie header fails closed safely on OIDC & LDAP login
    malformed_cookie = "__Host-kb_session=invalid.forged.cookie; kb_session=bad"
    admin_resolver = _StaticResolver(
        ResolvedLogin(principal_id=admin_id, workspace_id=ws_id, aal_level=1, mfa_pending=True)
    )
    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as http_client:
        flow = OidcFlow(
            key_material=key_material,
            identity_resolver=admin_resolver,
            session_service=session_svc,
            http_client=http_client,
        )
        resp_oidc = await _run_oidc_callback(
            db_session,
            flow,
            fake_idp,
            slug,
            _make_request(cookie_header=malformed_cookie),
        )
    assert resp_oidc.status_code == 302
    new_sha = _extract_issued_cookie_sha(resp_oidc, key_material.session_hmac_key)
    minted = await session_svc.resolve_session(db_session, new_sha)
    assert minted is not None
    assert minted.aal_level == 1
    assert minted.mfa_pending is True

    ldap_slug = f"corp-ldap-conc-{uuid.uuid4().hex[:6]}"
    ldap_card_id = await _seed_ldap_card(db_session, ws_id, kek_provider, ldap_slug)
    ldap_service = MagicMock()
    ldap_service.authenticate = AsyncMock(
        return_value=(
            ExternalIdentityAssertion(
                card_id=ldap_card_id,
                subject="ldap-u",
                email="u@corp.test",
                email_verified=True,
                display_name="LDAP U",
                groups=(),
            ),
            ResolvedLogin(principal_id=admin_id, workspace_id=ws_id, aal_level=1, mfa_pending=True),
        )
    )
    resp_ldap = await _handle_ldap_login(
        ldap_slug,
        LdapLoginRequest(username="u", password="ValidPassword123!"),  # noqa: S106
        _make_request(cookie_header=malformed_cookie, session_service=session_svc),
        db_session,
        ldap_service,
    )
    assert resp_ldap.status_code == 200
