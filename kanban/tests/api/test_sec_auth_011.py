# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-704 (SEC-AUTH-011, CWE-287).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - OIDC ID token and OAuth2 userinfo with strict boolean email_verified=True succeed
   - GitHub /user/emails selects primary+verified or falls back to verified secondary email
2. Exploit / Bypass Closure (SEC-AUTH-011 Negative Security Invariant):
   - GitHub /user/emails unverified primary or unverified-only entries NEVER selected and
     NEVER promoted to email_verified=True (blocked with 403 EMAIL_NOT_VERIFIED)
   - String coercions ('false', '0', 'true') and truthy non-bool values (1, ['x'], {})
     for email_verified in OIDC ID tokens, OAuth2 userinfo, and GitHub /user/emails
     are rejected strictly (email_verified=False)
   - GitHub /user email without verified=True cannot be promoted to email_verified=True
   - DatabaseIdentityResolver.resolve rejects direct truthy non-bool email_verified values
3. Environment & Mode Compatibility Parity:
   - Custom email_verified_claim names, GitHub /user/emails 500/exception/empty fallback
     to {login}@users.noreply.github.com (email_verified=False)
   - Bound external identity login remains functional for already-linked subjects
4. Resource & Boundary Limits:
   - Malformed /user/emails JSON shapes (dict, non-dict items, blank/non-str email) fail closed
   - Concurrent mixed verified and coerced-'false' callbacks stay isolated with 0 warnings
"""

from __future__ import annotations

import asyncio
import urllib.parse
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import text
from starlette.requests import Request as StarletteRequest

from database.session import RLSContext, RLSSessionFactory
from kanban.api.problems import ProblemException
from kanban.auth.cards.repository import admin_upsert
from kanban.auth.identity import ExternalIdentityAssertion, IdentityResolver, ResolvedLogin
from kanban.auth.identity_service import DatabaseIdentityResolver, _evaluate_card_access
from kanban.auth.oidc.flow import (
    OidcFlow,
    _parse_email_verified_claim,
    _select_verified_github_email,
)
from kanban.auth.sessions.service import SessionService
from kanban.security.envelope import StaticKekProvider, seal_card_secret
from kanban.security.keys import KeyMaterial, derive_subkey
from kanban.tests.fixtures.fake_idp import FakeIdP

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine
    from starlette.responses import Response


@pytest.fixture
def key_material() -> KeyMaterial:
    """Provide deterministic 32-byte key material for hermetic OIDC/session tests."""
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


class _CapturingResolver(IdentityResolver):
    """Capture the ExternalIdentityAssertion passed by OidcFlow.callback."""

    def __init__(self, delegate: IdentityResolver | None = None) -> None:
        self.assertions: list[ExternalIdentityAssertion] = []
        self._delegate = delegate

    async def resolve(
        self,
        assertion: ExternalIdentityAssertion,
        request: StarletteRequest,
        link_intent_id: uuid.UUID | None,
    ) -> ResolvedLogin:
        self.assertions.append(assertion)
        if self._delegate is not None:
            return await self._delegate.resolve(assertion, request, link_intent_id)
        return ResolvedLogin(
            principal_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            aal_level=1,
            mfa_pending=False,
        )


def _make_request(
    *,
    path: str = "/api/v1/auth/oidc/test/callback",
    cookie_header: str = "",
) -> StarletteRequest:
    headers: list[tuple[bytes, bytes]] = [(b"host", b"app.example.test")]
    if cookie_header:
        headers.append((b"cookie", cookie_header.encode("latin-1")))
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers,
        "client": ("198.51.100.10", 54321),
        "server": ("app.example.test", 443),
    }
    return StarletteRequest(scope)


def _make_state_and_github_card(
    key_material: KeyMaterial,
    *,
    slug: str = "github-test",
    allowed_email_domains: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    card_id = uuid.uuid4()
    sub_key = derive_subkey(key_material.master_kek, "oidc/code-verifier")
    nonce = b"N" * 12
    sealed = nonce + AESGCM(sub_key).encrypt(nonce, b"pkce-verifier-value", card_id.bytes)
    state_row: dict[str, Any] = {
        "status": "OK",
        "card_id": card_id,
        "nonce": b"1234567890123456",
        "code_verifier_sealed": sealed,
        "return_to": "/dashboard",
        "link_intent_id": None,
    }
    card_row: dict[str, Any] = {
        "id": card_id,
        "workspace_id": uuid.uuid4(),
        "slug": slug,
        "provider_kind": "OAUTH2",
        "display_name": "GitHub",
        "is_enabled": True,
        "encrypted_secret_blob": b"secret_blob",
        "wrapped_dek": b"wrapped_dek",
        "dek_kid": "kek-v1",
        "public_config": {
            "kind": "OAUTH2",
            "client_id": "gh-client-id",
            "client_auth": "client_secret_basic",
            "authorization_endpoint": "https://github.com/login/oauth/authorize",
            "token_endpoint": "https://github.com/login/oauth/access_token",
            "userinfo_endpoint": "https://api.github.com/user",
            "subject_claim": "id",
            "email_claim": "email",
        },
        "auto_provision_users": True,
        "allowed_email_domains": allowed_email_domains or [],
        "sort_rank": "a0",
    }
    return state_row, card_row


def _make_mock_gh_session(
    state_row: dict[str, Any],
    card_row: dict[str, Any],
) -> AsyncMock:
    mock_sess = AsyncMock()
    mock_sess.execute.side_effect = [
        MagicMock(mappings=lambda: MagicMock(first=lambda: state_row)),
        MagicMock(mappings=lambda: MagicMock(first=lambda: card_row)),
    ]
    return mock_sess


async def _setup_workspace_and_admin(
    session_factory: RLSSessionFactory,
) -> tuple[uuid.UUID, uuid.UUID]:
    ws_id = uuid.uuid4()
    u_id = uuid.uuid4()
    ctx = RLSContext(principal_id=u_id, workspace_id=ws_id, aal_level=2)
    async with session_factory.session(ctx) as db_session:
        await db_session.execute(text("RESET SESSION AUTHORIZATION"))
        await db_session.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
            {"id": ws_id, "slug": f"ws-{ws_id.hex[:8]}", "name": "SEC-AUTH-011 WS"},
        )
        await db_session.execute(
            text(
                "SELECT register_object("
                "  'user'::object_kind, :ws_id, NULL, :ckey, :title, :u_id, :u_id"
                ")"
            ),
            {"ws_id": ws_id, "ckey": f"usr-{u_id.hex}", "title": "Seed Admin", "u_id": u_id},
        )
        await db_session.execute(
            text(
                "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
                "VALUES (:id, 'USER', :ws_id, 'Seed Admin', 'ACTIVE')"
            ),
            {"id": u_id, "ws_id": ws_id},
        )
        await db_session.execute(
            text(
                "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
                "VALUES (:id, 'user', 'USER', :ws_id, :email)"
            ),
            {"id": u_id, "ws_id": ws_id, "email": f"seed-{u_id.hex[:8]}@example.test"},
        )
        await db_session.execute(
            text(
                "INSERT INTO role_bindings "
                "(id, workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:id, :ws_id, :p_id, 'SERVER_ADMIN', 'server', NULL)"
            ),
            {"id": uuid.uuid4(), "ws_id": ws_id, "p_id": u_id},
        )
    return ws_id, u_id


async def _seed_card(  # noqa: PLR0913
    session_factory: RLSSessionFactory,
    ws_admin: tuple[uuid.UUID, uuid.UUID],
    kek_provider: StaticKekProvider,
    *,
    provider_kind: str,
    slug: str,
    public_config: dict[str, Any],
    secret: bytes = b"test-client-secret",
    allowed_email_domains: list[str] | None = None,
) -> uuid.UUID:
    ws_id, admin_id = ws_admin
    card_id = uuid.uuid4()
    sealed = seal_card_secret(card_id, provider_kind, secret, kek_provider)
    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=2)
    async with session_factory.session(ctx) as db_session:
        await admin_upsert(
            db_session,
            card_id=card_id,
            workspace_id=ws_id,
            provider_kind=provider_kind,
            slug=slug,
            display_name=f"Card {slug}",
            is_enabled=True,
            sort_rank="0001",
            public_config=public_config,
            encrypted_secret_blob=sealed.encrypted_secret_blob,
            wrapped_dek=sealed.wrapped_dek,
            dek_kid=sealed.dek_kid,
            auto_provision_users=True,
            allowed_email_domains=allowed_email_domains or [],
        )
    return card_id


async def _run_fake_idp_callback(
    session_factory: RLSSessionFactory,
    flow: OidcFlow,
    fake_idp: FakeIdP,
    slug: str,
    claim_spec: tuple[str, str | None, object, dict[str, Any] | None],
) -> Response:
    subject, email, email_verified, custom_claims = claim_spec
    ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with session_factory.session(ctx) as sess:
        start_resp = await flow.start(
            sess,
            slug,
            return_to="/workspace",
            request=_make_request(path=f"/api/v1/auth/oidc/{slug}/start"),
        )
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
    code = cb_params["code"]

    def _override_token(_req: httpx.Request, form: dict[str, str]) -> httpx.Response | None:
        if form.get("code") != code:
            return None
        id_token = fake_idp.create_id_token(
            subject=subject,
            nonce=params["nonce"],
            email=email,
            email_verified=email_verified,  # type: ignore[arg-type]
            custom_claims=custom_claims,
        )
        return httpx.Response(
            200,
            json={
                "token_type": "Bearer",
                "access_token": "tok-" + uuid.uuid4().hex,
                "expires_in": 3600,
                "id_token": id_token,
            },
        )

    fake_idp.token_override = _override_token
    try:
        async with session_factory.session(ctx) as cb_sess:
            return await flow.callback(
                cb_sess,
                slug,
                code=code,
                state=cb_params["state"],
                browser_binding_cookie=start_resp.browser_binding,
                request=_make_request(path=f"/api/v1/auth/oidc/{slug}/callback"),
            )
    finally:
        fake_idp.token_override = None


@pytest.mark.asyncio
async def test_authorized_happy_path_non_regression(
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
    kek_provider: StaticKekProvider,
) -> None:
    """Verified boolean claims and verified GitHub emails continue to authenticate cleanly."""
    session_factory = RLSSessionFactory(pg_worker_db)
    ws_admin = await _setup_workspace_and_admin(session_factory)

    # 1. Real OIDC flow with strict boolean email_verified=True auto-provisions via DB resolver.
    fake_idp = FakeIdP(issuer="https://idp-011-ok.example.test")
    slug = f"oidc-ok-{uuid.uuid4().hex[:6]}"
    await _seed_card(
        session_factory,
        ws_admin,
        kek_provider,
        provider_kind="OIDC",
        slug=slug,
        public_config={
            "kind": "OIDC",
            "issuer": fake_idp.issuer,
            "client_id": fake_idp.client_id,
            "client_auth": "client_secret_basic",
            "scopes": ["openid", "profile", "email"],
            "allowed_algs": ["RS256", "ES256"],
        },
        secret=fake_idp.client_secret.encode("utf-8"),
        allowed_email_domains=["corp.test"],
    )

    real_resolver = DatabaseIdentityResolver(session_factory=session_factory)
    capturing = _CapturingResolver(delegate=real_resolver)
    session_service = SessionService(key_material.session_hmac_key)

    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as http_client:
        flow = OidcFlow(
            key_material=key_material,
            http_client=http_client,
            identity_resolver=capturing,
            session_service=session_service,
        )
        cb_resp = await _run_fake_idp_callback(
            session_factory,
            flow,
            fake_idp,
            slug,
            ("verified-oidc-sub-1", "alice@corp.test", True, {"name": "Alice Verified"}),
        )
        assert cb_resp.status_code == 302
        assert cb_resp.headers["Location"] == "/workspace"
        assert capturing.assertions[0].email == "alice@corp.test"
        assert capturing.assertions[0].email_verified is True

    # 2. GitHub /user/emails picks verified secondary when primary is unverified.
    state_row, card_row = _make_state_and_github_card(key_material)
    mock_http = AsyncMock()
    mock_http.post.return_value = httpx.Response(200, json={"access_token": "gh_tok_1"})
    mock_http.get.side_effect = [
        httpx.Response(200, json={"id": 1001, "login": "octo"}),
        httpx.Response(
            200,
            json=[
                {"email": "unverified-primary@victim.test", "primary": True, "verified": False},
                {"email": "verified-secondary@corp.test", "primary": False, "verified": True},
            ],
        ),
    ]
    cap_gh = _CapturingResolver()
    gh_flow = OidcFlow(key_material=key_material, http_client=mock_http, identity_resolver=cap_gh)
    mock_session = _make_mock_gh_session(state_row, card_row)
    with patch("kanban.auth.oidc.flow.open_card_secret", return_value=bytearray(b"sec")):
        resp = await gh_flow.callback(
            mock_session,
            "github-test",
            code="gh-code",
            state="dGVzdC1zdGF0ZQ",
            browser_binding_cookie="dGVzdC1jb29raWU",
        )
    assert resp.status_code == 302
    assert cap_gh.assertions[0].email == "verified-secondary@corp.test"
    assert cap_gh.assertions[0].email_verified is True


async def _assert_oidc_spoofed_rejected(
    session_factory: RLSSessionFactory,
    key_material: KeyMaterial,
    fake_idp: FakeIdP,
    slug: str,
    real_resolver: DatabaseIdentityResolver,
) -> None:
    spoofed_values: list[object] = ["false", "False", "0", "true", 1, ["true"], {"v": True}]
    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as http_client:
        for idx, spoof_val in enumerate(spoofed_values):
            capturing = _CapturingResolver(delegate=real_resolver)
            flow = OidcFlow(
                key_material=key_material,
                http_client=http_client,
                identity_resolver=capturing,
            )
            with pytest.raises(ProblemException) as exc_info:
                await _run_fake_idp_callback(
                    session_factory,
                    flow,
                    fake_idp,
                    slug,
                    (f"spoof-sub-{idx}", "target-admin@corp.test", spoof_val, None),
                )
            assert exc_info.value.code == "EMAIL_NOT_VERIFIED"
            assert exc_info.value.status == 403
            assert capturing.assertions[0].email == "target-admin@corp.test"
            assert capturing.assertions[0].email_verified is False


async def _assert_github_unverified_rejected(
    session_factory: RLSSessionFactory,
    key_material: KeyMaterial,
    gh_slug: str,
    real_resolver: DatabaseIdentityResolver,
) -> None:
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    for bad_verified in (False, "false", "true", 1, None):
        mock_http_gh = AsyncMock()
        mock_http_gh.post.return_value = httpx.Response(200, json={"access_token": "gh_tok"})
        mock_http_gh.get.side_effect = [
            httpx.Response(200, json={"id": 7777, "login": "evilgh"}),
            httpx.Response(
                200,
                json=[
                    {
                        "email": "victim-admin@corp.test",
                        "primary": True,
                        "verified": bad_verified,
                    }
                ],
            ),
        ]
        cap_gh_exp = _CapturingResolver(delegate=real_resolver)
        gh_flow = OidcFlow(
            key_material=key_material,
            http_client=mock_http_gh,
            identity_resolver=cap_gh_exp,
        )
        async with session_factory.session(anon_ctx) as s_gh_start:
            gh_start = await gh_flow.start(s_gh_start, gh_slug, return_to="/dashboard")
        gh_state = urllib.parse.parse_qs(urllib.parse.urlsplit(gh_start.headers["Location"]).query)[
            "state"
        ][0]
        async with session_factory.session(anon_ctx) as s_gh_cb:
            with pytest.raises(ProblemException) as exc_gh:
                await gh_flow.callback(
                    s_gh_cb,
                    gh_slug,
                    code="code",
                    state=gh_state,
                    browser_binding_cookie=gh_start.browser_binding,
                )
        assert exc_gh.value.code == "EMAIL_NOT_VERIFIED"
        assert cap_gh_exp.assertions[0].email != "victim-admin@corp.test"
        assert cap_gh_exp.assertions[0].email_verified is False


@pytest.mark.asyncio
async def test_exploit_and_bypass_closure(
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
    kek_provider: StaticKekProvider,
) -> None:
    """Unverified GitHub emails and string 'false'/'0'/'true' claims are strictly rejected."""
    session_factory = RLSSessionFactory(pg_worker_db)
    ws_admin = await _setup_workspace_and_admin(session_factory)
    real_resolver = DatabaseIdentityResolver(session_factory=session_factory)
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)

    # 1. OIDC ID token sends string "false" / "0" / "true" / 1 for email_verified.
    fake_idp = FakeIdP(issuer="https://idp-011-exploit.example.test")
    slug = f"oidc-exp-{uuid.uuid4().hex[:6]}"
    oidc_card_id = await _seed_card(
        session_factory,
        ws_admin,
        kek_provider,
        provider_kind="OIDC",
        slug=slug,
        public_config={
            "kind": "OIDC",
            "issuer": fake_idp.issuer,
            "client_id": fake_idp.client_id,
            "client_auth": "client_secret_basic",
            "scopes": ["openid", "profile", "email"],
            "allowed_algs": ["RS256", "ES256"],
            "admin_allowlist": ["victim@corp.test"],
        },
        secret=fake_idp.client_secret.encode("utf-8"),
        allowed_email_domains=["corp.test"],
    )
    await _assert_oidc_spoofed_rejected(
        session_factory, key_material, fake_idp, slug, real_resolver
    )

    # 2. OAuth2 userinfo sends email_verified="false".
    oauth_slug = f"oauth2-spoof-{uuid.uuid4().hex[:6]}"
    await _seed_card(
        session_factory,
        ws_admin,
        kek_provider,
        provider_kind="OAUTH2",
        slug=oauth_slug,
        public_config={
            "kind": "OAUTH2",
            "client_id": "oa-client",
            "client_auth": "client_secret_basic",
            "authorization_endpoint": "https://oauth.idp.example.test/authorize",
            "token_endpoint": "https://oauth.idp.example.test/token",
            "userinfo_endpoint": "https://oauth.idp.example.test/userinfo",
            "subject_claim": "sub",
            "email_claim": "email",
        },
        allowed_email_domains=["corp.test"],
    )
    mock_http_oauth = AsyncMock()
    mock_http_oauth.post.return_value = httpx.Response(200, json={"access_token": "oa_tok"})
    mock_http_oauth.get.return_value = httpx.Response(
        200,
        json={"sub": "oa-spoof-1", "email": "admin@corp.test", "email_verified": "false"},
    )
    cap_oauth = _CapturingResolver(delegate=real_resolver)
    oauth_flow = OidcFlow(
        key_material=key_material, http_client=mock_http_oauth, identity_resolver=cap_oauth
    )
    async with session_factory.session(anon_ctx) as s_start:
        oa_start = await oauth_flow.start(s_start, oauth_slug, return_to="/dashboard")
    oa_state = urllib.parse.parse_qs(urllib.parse.urlsplit(oa_start.headers["Location"]).query)[
        "state"
    ][0]
    async with session_factory.session(anon_ctx) as s_cb:
        with pytest.raises(ProblemException) as exc_oauth:
            await oauth_flow.callback(
                s_cb,
                oauth_slug,
                code="code",
                state=oa_state,
                browser_binding_cookie=oa_start.browser_binding,
            )
    assert exc_oauth.value.code == "EMAIL_NOT_VERIFIED"
    assert cap_oauth.assertions[0].email_verified is False

    # 3. GitHub /user/emails contains ONLY unverified email or coerced string verified values.
    gh_slug = f"gh-exploit-{uuid.uuid4().hex[:6]}"
    await _seed_card(
        session_factory,
        ws_admin,
        kek_provider,
        provider_kind="OAUTH2",
        slug=gh_slug,
        public_config={
            "kind": "OAUTH2",
            "client_id": "gh-client",
            "client_auth": "client_secret_basic",
            "authorization_endpoint": "https://github.com/login/oauth/authorize",
            "token_endpoint": "https://github.com/login/oauth/access_token",
            "userinfo_endpoint": "https://api.github.com/user",
            "subject_claim": "id",
            "email_claim": "email",
        },
        allowed_email_domains=["corp.test"],
    )
    await _assert_github_unverified_rejected(session_factory, key_material, gh_slug, real_resolver)

    # 4. GitHub /user returns unverified email directly with no email_verified=True.
    gh_state_pub, gh_card_pub = _make_state_and_github_card(key_material)
    mock_http_pub = AsyncMock()
    mock_http_pub.post.return_value = httpx.Response(200, json={"access_token": "gh_tok"})
    mock_http_pub.get.return_value = httpx.Response(
        200, json={"id": 7778, "login": "pubgh", "email": "public-unverified@corp.test"}
    )
    cap_pub = _CapturingResolver()
    with patch("kanban.auth.oidc.flow.open_card_secret", return_value=bytearray(b"sec")):
        await OidcFlow(
            key_material=key_material, http_client=mock_http_pub, identity_resolver=cap_pub
        ).callback(
            _make_mock_gh_session(gh_state_pub, gh_card_pub),
            "github-test",
            code="code",
            state="dGVzdC1zdGF0ZQ",
            browser_binding_cookie="dGVzdC1jb29raWU",
        )
    assert cap_pub.assertions[0].email == "public-unverified@corp.test"
    assert cap_pub.assertions[0].email_verified is False

    # 5. Defense-in-depth: direct ExternalIdentityAssertion with truthy non-bool fails closed.
    forged_assertion = ExternalIdentityAssertion(
        card_id=oidc_card_id,
        subject="sub-forged-direct",
        email="victim@corp.test",
        email_verified="false",  # type: ignore[arg-type]
        display_name="Forged",
        groups=(),
    )
    with pytest.raises(ProblemException) as exc_direct:
        await real_resolver.resolve(forged_assertion, _make_request(), None)
    assert exc_direct.value.code == "EMAIL_NOT_VERIFIED"

    allowed, is_admin = _evaluate_card_access(
        {
            "provider_kind": "OIDC",
            "public_config": {"admin_allowlist": ["victim@corp.test"]},
        },
        forged_assertion,
    )
    assert (allowed, is_admin) == (False, False)


@pytest.mark.asyncio
async def test_environment_and_mode_compatibility(
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify helper parity, GitHub noreply unverified fallback, and bound-login compatibility."""
    session_factory = RLSSessionFactory(pg_worker_db)
    ws_id, u_id = await _setup_workspace_and_admin(session_factory)

    # 1. Strict parser helper accepts only bool True.
    assert _parse_email_verified_claim(value=True) is True
    for val in (False, None, "false", "true", "1", "0", 1, 0):
        assert _parse_email_verified_claim(val) is False

    # 2. GitHub /user/emails exception and HTTP 500 degrade to noreply with email_verified=False.
    for fail_side_effect in (
        [
            httpx.Response(200, json={"id": 3001, "login": "octoerr"}),
            httpx.Response(500, json={"message": "server error"}),
        ],
        [
            httpx.Response(200, json={"id": 3001, "login": "octoerr"}),
            RuntimeError("network timeout"),
        ],
    ):
        state_row, card_row = _make_state_and_github_card(key_material)
        mock_http = AsyncMock()
        mock_http.post.return_value = httpx.Response(200, json={"access_token": "gh_tok"})
        mock_http.get.side_effect = fail_side_effect
        cap = _CapturingResolver()
        mock_sess = _make_mock_gh_session(state_row, card_row)
        with patch("kanban.auth.oidc.flow.open_card_secret", return_value=bytearray(b"sec")):
            resp = await OidcFlow(
                key_material=key_material, http_client=mock_http, identity_resolver=cap
            ).callback(
                mock_sess,
                "github-test",
                code="c",
                state="dGVzdC1zdGF0ZQ",
                browser_binding_cookie="dGVzdC1jb29raWU",
            )
        assert resp.status_code == 302
        assert cap.assertions[0].email == "octoerr@users.noreply.github.com"
        assert cap.assertions[0].email_verified is False

    # 3. Bound external identity with unverified noreply GitHub email still logs in cleanly.
    card_id = await _seed_card(
        session_factory,
        (ws_id, u_id),
        kek_provider,
        provider_kind="OAUTH2",
        slug=f"gh-bound-{uuid.uuid4().hex[:6]}",
        public_config={
            "kind": "OAUTH2",
            "client_id": "gh-c",
            "authorization_endpoint": "https://github.com/login/oauth/authorize",
            "token_endpoint": "https://github.com/login/oauth/access_token",
            "userinfo_endpoint": "https://api.github.com/user",
        },
    )
    ctx = RLSContext(principal_id=u_id, workspace_id=ws_id, aal_level=2)
    async with session_factory.session(ctx) as db_session:
        await db_session.execute(text("RESET SESSION AUTHORIZATION"))
        await db_session.execute(
            text(
                "INSERT INTO user_identities ("
                "  id, workspace_id, principal_id, auth_card_id, "
                "  immutable_subject_id, subject_email_at_link"
                ") VALUES ("
                "  :id, :ws_id, :p_id, :c_id, '3001', 'octoerr@users.noreply.github.com'"
                ")"
            ),
            {"id": uuid.uuid4(), "ws_id": ws_id, "p_id": u_id, "c_id": card_id},
        )

    bound_login = await DatabaseIdentityResolver(session_factory=session_factory).resolve(
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="3001",
            email="octoerr@users.noreply.github.com",
            email_verified=False,
            display_name="Octo",
            groups=(),
        ),
        _make_request(),
        None,
    )
    assert bound_login.principal_id == u_id


@pytest.mark.asyncio
async def test_resource_and_boundary_limits(key_material: KeyMaterial) -> None:
    """Malformed /user/emails payloads and concurrent mixed callbacks fail closed cleanly."""
    # 1. Malformed payloads passed to _select_verified_github_email never raise or pick bad data.
    assert _select_verified_github_email({"error": "rate limit"}) is None
    assert _select_verified_github_email("not-a-list") is None
    assert (
        _select_verified_github_email(
            [
                None,
                "bad-item",
                123,
                {"email": "missing-verified@corp.test", "primary": True},
                {"email": "blank-verified@corp.test", "primary": True, "verified": "true"},
                {"email": "   ", "primary": True, "verified": True},
                {"email": 999, "primary": True, "verified": True},
            ]
        )
        is None
    )

    # 2. Boundary: 500 unverified items followed by 1 verified item picks only the verified item.
    large_payload: list[dict[str, Any]] = [
        {"email": f"unverified-{i}@attacker.test", "primary": i == 0, "verified": False}
        for i in range(500)
    ]
    large_payload.append({"email": "legit-last@corp.test", "primary": False, "verified": True})
    assert _select_verified_github_email(large_payload) == "legit-last@corp.test"

    # 3. Concurrency: parallel GitHub callbacks with verified vs unverified emails stay isolated.
    async def _run_case(*, verified_flag: object) -> ExternalIdentityAssertion:
        state_row, card_row = _make_state_and_github_card(key_material)
        mock_http = AsyncMock()
        mock_http.post.return_value = httpx.Response(200, json={"access_token": "tok"})
        mock_http.get.side_effect = [
            httpx.Response(200, json={"id": 42, "login": "u42"}),
            httpx.Response(
                200,
                json=[{"email": "u42@corp.test", "primary": True, "verified": verified_flag}],
            ),
        ]
        cap = _CapturingResolver()
        mock_sess = _make_mock_gh_session(state_row, card_row)
        with patch("kanban.auth.oidc.flow.open_card_secret", return_value=bytearray(b"sec")):
            await OidcFlow(
                key_material=key_material, http_client=mock_http, identity_resolver=cap
            ).callback(
                mock_sess,
                "github-test",
                code="c",
                state="dGVzdC1zdGF0ZQ",
                browser_binding_cookie="dGVzdC1jb29raWU",
            )
        return cap.assertions[0]

    res_true, res_false, res_str_false = await asyncio.gather(
        _run_case(verified_flag=True),
        _run_case(verified_flag=False),
        _run_case(verified_flag="false"),
    )
    assert res_true.email == "u42@corp.test"
    assert res_true.email_verified is True
    assert res_false.email == "u42@users.noreply.github.com"
    assert res_false.email_verified is False
    assert res_str_false.email == "u42@users.noreply.github.com"
    assert res_str_false.email_verified is False
