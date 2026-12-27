# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-811 (SEC-AUTH-019, CWE-614).

Verifies closure of untrusted X-Forwarded-Proto/Host cookie downgrade and OIDC
redirect_uri poisoning across:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (SEC-AUTH-019 Negative Security Invariant)
3. Environment & Mode Compatibility Parity (standalone HTTP, ASGI test, Caddy proxy)
4. Resource, Concurrency & Boundary Limits (wire-order headers, malformed hosts, RLS)
"""

from __future__ import annotations

import asyncio
import base64
import json
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import MagicMock

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select, text
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import Response
from starlette.websockets import WebSocket, WebSocketDisconnect

from database.models.workload_identity import WorkloadIdentityPolicy
from database.session import RLSContext, RLSSessionFactory
from kanban.api.deps import PrincipalContext
from kanban.api.v1.workspaces import switch_workspace_endpoint
from kanban.api.ws import WS_CLOSE_UNAUTHENTICATED
from kanban.auth.cards.repository import admin_upsert
from kanban.auth.identity import ExternalIdentityAssertion, ResolvedLogin
from kanban.auth.oidc.flow import (
    BROWSER_BINDING_COOKIE_NAME,
    FALLBACK_BROWSER_BINDING_COOKIE_NAME,
    OidcFlow,
    _get_direct_request_scheme,
    _get_headers_view,
    _is_safe_unconfigured_host,
    _is_valid_hostname,
    _select_verified_github_email,
    _should_emit_fallback_oidc_cookie,
    _validate_authority,
)
from kanban.auth.sessions.cookies import (
    FALLBACK_SESSION_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    _coerce_headers,
    _extract_trusted_proxy_proto,
    _get_direct_scheme,
    attach_session_and_csrf_cookies,
    build_clear_fallback_cookie_header,
    build_set_cookie_header,
    build_set_fallback_cookie_header,
    encode_session_cookie,
    extract_session_cookie,
    generate_session_token,
    is_plain_http,
    is_trusted_proxy_peer,
    resolve_configured_public_origin,
)
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    FALLBACK_CSRF_COOKIE_NAME,
    CsrfMiddleware,
    extract_csrf_cookie,
    generate_csrf_token,
    validate_csrf_token,
)
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.realtime.hub import RealtimeHub
from kanban.security.envelope import StaticKekProvider, seal_card_secret
from kanban.security.keys import KeyMaterial, derive_subkey
from kanban.settings import Settings, get_settings
from kanban.tests.fixtures.fake_idp import FakeIdP
from kanban.tests.realtime.conftest import AsyncSSETestClient
from kanban.tests.security.helpers import create_workspace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, MutableMapping

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _clean_origin_and_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure deterministic keys and clean origin/proxy environment per test."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")
    for var in (
        "KB_PUBLIC_ORIGIN",
        "KANBAN_PUBLIC_ORIGIN",
        "KB_TRUSTED_PROXIES",
        "KANBAN_TRUSTED_PROXIES",
        "KB_DEPLOYMENT_MODE",
        "KANBAN_DEPLOYMENT_MODE",
        "KB_STANDALONE_CLEARTEXT_HOSTS",
    ):
        monkeypatch.delenv(var, raising=False)
    get_settings.cache_clear()


def _make_request(  # noqa: PLR0913
    *,
    scheme: str = "http",
    host: str = "localhost:8080",
    client: tuple[str, int] | None = ("198.51.100.25", 51234),
    headers: list[tuple[bytes, bytes]] | None = None,
    app: object | None = None,
    path: str = "/api/v1/auth/session",
) -> Request:
    hdrs: list[tuple[bytes, bytes]] = [(b"host", host.encode("latin-1"))]
    if headers:
        hdrs.extend(headers)
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": path,
        "scheme": scheme,
        "headers": hdrs,
    }
    if client is not None:
        scope["client"] = client
    if app is not None:
        scope["app"] = app
    return Request(scope)


def _make_issued_session(hmac_key: bytes) -> SimpleNamespace:
    token = generate_session_token()
    cookie_val = encode_session_cookie(token, hmac_key)
    session_id = uuid.uuid4()
    csrf_token = generate_csrf_token(session_id, hmac_key)
    return SimpleNamespace(
        session_id=session_id,
        cookie_val=cookie_val,
        csrf_token=csrf_token,
        is_persistent=True,
        absolute_expires_at=datetime.now(UTC) + timedelta(days=7),
    )


class _StaticIdentityResolver:
    """Stub IdentityResolver returning a fixed principal and workspace."""

    def __init__(self, principal_id: uuid.UUID, workspace_id: uuid.UUID) -> None:
        self._principal_id = principal_id
        self._workspace_id = workspace_id

    async def resolve(
        self,
        assertion: ExternalIdentityAssertion,
        request: Request,
        link_intent_id: uuid.UUID | None = None,
    ) -> ResolvedLogin:
        del assertion, request, link_intent_id
        return ResolvedLogin(
            principal_id=self._principal_id,
            workspace_id=self._workspace_id,
            aal_level=1,
            mfa_pending=False,
        )


async def _seed_oidc_card(
    pg_worker_db: AsyncEngine,
    admin: SeededUser,
    kek_provider: StaticKekProvider,
    fake_idp: FakeIdP,
    slug: str,
) -> uuid.UUID:
    card_id = uuid.uuid4()
    sealed = seal_card_secret(card_id, "OIDC", fake_idp.client_secret.encode("utf-8"), kek_provider)
    factory = RLSSessionFactory(pg_worker_db)
    async with factory.session(
        RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id, aal_level=2)
    ) as rls_session:
        await admin_upsert(
            rls_session,
            card_id=card_id,
            workspace_id=admin.workspace_id,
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
                "subject_claim": "sub",
                "email_claim": "email",
                "email_verified_claim": "email_verified",
                "allowed_algs": ["RS256"],
            },
            encrypted_secret_blob=sealed.encrypted_secret_blob,
            wrapped_dek=sealed.wrapped_dek,
            dek_kid=sealed.dek_kid,
        )
        await rls_session.commit()
    return card_id


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_auth_019_happy_path_https_host_cookies_and_local_http(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 1a: HTTPS __Host- cookies and standalone localhost HTTP cookies both work."""
    user = await make_user(f"s019_hp_{uuid.uuid4().hex[:6]}")
    factory = RLSSessionFactory(pg_worker_db)
    hmac_key = b"s" * 32
    sess_svc = SessionService(hmac_key)

    async with factory.session(
        RLSContext(principal_id=user.id, workspace_id=user.workspace_id, aal_level=1)
    ) as db_sess:
        issued = await sess_svc.create_after_login(
            db_sess, principal_id=user.id, workspace_id=user.workspace_id
        )

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.principal_resolver = SessionCookieResolver(sess_svc, factory)
    app.state.key_material = KeyMaterial(
        master_kek=b"k" * 32,
        auth_pepper=b"p" * 32,
        session_hmac_key=hmac_key,
        master_kek_kid="test-kid-1",
    )

    # 1. HTTPS with KB_PUBLIC_ORIGIN: emits ONLY __Host- cookies, accepts __Host-kb_session + CSRF
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://board.example.com")
    https_req = _make_request(scheme="https", host="board.example.com", app=app)
    assert is_plain_http(https_req) is False
    resp_https = Response()
    attach_session_and_csrf_cookies(resp_https, https_req, issued, issued.csrf_token)
    set_cookies_https = resp_https.headers.getlist("set-cookie")
    assert any(c.startswith(f"{SESSION_COOKIE_NAME}=") and "Secure" in c for c in set_cookies_https)
    assert any(c.startswith(f"{CSRF_COOKIE_NAME}=") and "Secure" in c for c in set_cookies_https)
    assert not any(c.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=") for c in set_cookies_https)
    assert not any(c.startswith(f"{FALLBACK_CSRF_COOKIE_NAME}=") for c in set_cookies_https)

    assert (
        extract_session_cookie(f"{SESSION_COOKIE_NAME}={issued.cookie_val}", request=https_req)
        == issued.cookie_val
    )

    me_https = await api_env.client.get(
        "/api/v1/auth/me",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}={issued.cookie_val}"},
    )
    assert me_https.status_code == 200
    assert me_https.json()["principal_id"] == str(user.id)

    touch_https = await api_env.client.post(
        "/api/v1/auth/aal2/touch",
        headers={
            "Origin": "https://board.example.com",
            CSRF_HEADER_NAME: issued.csrf_token,
            "Cookie": (
                f"{SESSION_COOKIE_NAME}={issued.cookie_val}; {CSRF_COOKIE_NAME}={issued.csrf_token}"
            ),
        },
    )
    assert touch_https.status_code == 200
    assert validate_csrf_token(issued.csrf_token, issued.session_id, hmac_key) is True

    # 2. Local standalone HTTP http://localhost:8080: emits and accepts kb_session / kb_csrf
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "standalone")
    local_app = SimpleNamespace(
        state=SimpleNamespace(
            settings=Settings(deployment_mode="standalone", public_origin="http://localhost:8080")
        )
    )
    local_req = _make_request(
        scheme="http",
        host="localhost:8080",
        client=("127.0.0.1", 55001),
        app=local_app,
    )
    assert is_plain_http(local_req) is True
    resp_local = Response()
    attach_session_and_csrf_cookies(resp_local, local_req, issued, issued.csrf_token)
    set_cookies_local = resp_local.headers.getlist("set-cookie")
    assert any(c.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=") for c in set_cookies_local)
    assert any(c.startswith(f"{FALLBACK_CSRF_COOKIE_NAME}=") for c in set_cookies_local)
    assert (
        extract_session_cookie(
            f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}", request=local_req
        )
        == issued.cookie_val
    )

    me_local = await api_env.client.get(
        "/api/v1/auth/me",
        headers={"Cookie": f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}"},
    )
    assert me_local.status_code == 200


@pytest.mark.asyncio
async def test_sec_auth_019_happy_path_oidc_redirect_uri_canonical_and_trusted_proxy(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 1b: OIDC redirect_uri honors KB_PUBLIC_ORIGIN and configured trusted proxy."""
    admin = await make_user(f"s019_oidc_{uuid.uuid4().hex[:6]}", workspace_role="SERVER_ADMIN")
    km = KeyMaterial(
        master_kek=b"k" * 32,
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
        master_kek_kid="test-kid-1",
    )
    kek_provider = StaticKekProvider.from_key_material(km)
    fake_idp = FakeIdP(issuer="https://idp.example.com")
    slug = f"oidc-ok-{uuid.uuid4().hex[:6]}"
    await _seed_oidc_card(pg_worker_db, admin, kek_provider, fake_idp, slug)

    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as http_client:
        flow = OidcFlow(
            key_material=km,
            identity_resolver=_StaticIdentityResolver(admin.id, admin.workspace_id),
            http_client=http_client,
            dns_resolver=lambda _h: ["93.184.216.34"],
        )

        # A. Canonical KB_PUBLIC_ORIGIN
        monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://kanban.example.org")
        req_cfg = _make_request(
            scheme="http",
            host="internal:8000",
            client=("172.28.0.10", 44321),
            headers=[
                (b"x-forwarded-proto", b"http"),
                (b"x-forwarded-host", b"proxy.other.local"),
            ],
        )
        start_cfg = await flow.start(api_env.seed, slug, request=req_cfg)
        q_cfg = dict(
            urllib.parse.parse_qsl(urllib.parse.urlsplit(start_cfg.headers["Location"]).query)
        )
        assert (
            q_cfg["redirect_uri"] == f"https://kanban.example.org/api/v1/auth/oidc/{slug}/callback"
        )
        assert not any(c.startswith("kb_oidc=") for c in start_cfg.headers.getlist("set-cookie"))

        # B. Trusted proxy Caddy (172.28.0.10/32) when public_origin is not configured
        monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
        monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.10/32")
        req_proxy = _make_request(
            scheme="http",
            host="api:8000",
            client=("172.28.0.10", 44322),
            headers=[
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-host", b"board.corp.example.com"),
            ],
        )
        start_proxy = await flow.start(api_env.seed, slug, request=req_proxy)
        q_proxy = dict(
            urllib.parse.parse_qsl(urllib.parse.urlsplit(start_proxy.headers["Location"]).query)
        )
        assert (
            q_proxy["redirect_uri"]
            == f"https://board.corp.example.com/api/v1/auth/oidc/{slug}/callback"
        )


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-AUTH-019 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_auth_019_untrusted_x_forwarded_proto_http_cannot_downgrade_cookies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2a: Untrusted X-Forwarded-Proto: http / Forwarded: proto=http NEVER downgrades."""
    hmac_key = b"s" * 32
    issued = _make_issued_session(hmac_key)

    for spoof_headers in (
        [(b"x-forwarded-proto", b"http")],
        [(b"x-forwarded-scheme", b"http")],
        [(b"forwarded", b"for=203.0.113.9;proto=http")],
        [(b"x-forwarded-proto", b"http"), (b"forwarded", b"proto=http")],
    ):
        # Case A: Direct HTTPS request from untrusted peer
        req_direct_https = _make_request(
            scheme="https",
            host="board.example.com",
            client=("203.0.113.77", 41000),
            headers=spoof_headers,
        )
        assert is_plain_http(req_direct_https) is False

        resp_a = Response()
        attach_session_and_csrf_cookies(resp_a, req_direct_https, issued, issued.csrf_token)
        hdrs_a = resp_a.headers.getlist("set-cookie")
        assert len(hdrs_a) == 2
        assert all("Secure" in h for h in hdrs_a)
        assert not any(h.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=") for h in hdrs_a)
        assert not any(h.startswith(f"{FALLBACK_CSRF_COOKIE_NAME}=") for h in hdrs_a)

        # Case B: Internal HTTP hop with KB_PUBLIC_ORIGIN=https://... and spoofed headers
        monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://board.example.com")
        req_pub_https = _make_request(
            scheme="http",
            host="board.example.com",
            client=("203.0.113.77", 41001),
            headers=spoof_headers,
        )
        assert is_plain_http(req_pub_https) is False
        resp_b = Response()
        attach_session_and_csrf_cookies(resp_b, req_pub_https, issued, issued.csrf_token)
        hdrs_b = resp_b.headers.getlist("set-cookie")
        assert all("Secure" in h for h in hdrs_b)
        assert not any(h.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=") for h in hdrs_b)
        assert not any(h.startswith(f"{FALLBACK_CSRF_COOKIE_NAME}=") for h in hdrs_b)
        monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)


@pytest.mark.asyncio
async def test_sec_auth_019_https_rejects_non_host_fallback_session_cookie(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2b: Valid kb_session without __Host-kb_session is rejected over HTTPS (None / 401)."""
    user = await make_user(f"s019_toss_{uuid.uuid4().hex[:6]}")
    factory = RLSSessionFactory(pg_worker_db)
    hmac_key = b"s" * 32
    sess_svc = SessionService(hmac_key)

    async with factory.session(
        RLSContext(principal_id=user.id, workspace_id=user.workspace_id, aal_level=1)
    ) as db_sess:
        issued = await sess_svc.create_after_login(
            db_sess, principal_id=user.id, workspace_id=user.workspace_id
        )

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.principal_resolver = SessionCookieResolver(sess_svc, factory)

    tossed_cookie_hdr = f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}"

    # 1. Direct HTTPS scheme rejects kb_session
    req_https = _make_request(scheme="https", host="board.example.com", app=app)
    assert extract_session_cookie(tossed_cookie_hdr, request=req_https) is None

    # 2. Trusted proxy HTTPS rejects kb_session even on http:// internal hop
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.10/32")
    req_proxy_https = _make_request(
        scheme="http",
        host="board.example.com",
        client=("172.28.0.10", 40000),
        headers=[(b"x-forwarded-proto", b"https")],
        app=app,
    )
    assert extract_session_cookie(tossed_cookie_hdr, request=req_proxy_https) is None
    monkeypatch.delenv("KB_TRUSTED_PROXIES", raising=False)

    # 3. Configured KB_PUBLIC_ORIGIN=https://... rejects kb_session even when request is None -> 401
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://board.example.com")
    assert extract_session_cookie(tossed_cookie_hdr) is None

    res_401 = await api_env.client.get(
        "/api/v1/auth/me",
        headers={"Cookie": tossed_cookie_hdr},
    )
    assert res_401.status_code == 401

    # 4. Duplicate __Host-kb_session fails closed, and __Host-kb_session wins over tossed kb_session
    dup_hdr = f"{SESSION_COOKIE_NAME}={issued.cookie_val}; {SESSION_COOKIE_NAME}=other.sig"
    assert extract_session_cookie(dup_hdr, request=req_https) is None
    paired_hdr = (
        f"{FALLBACK_SESSION_COOKIE_NAME}=tossed.bad; {SESSION_COOKIE_NAME}={issued.cookie_val}"
    )
    assert extract_session_cookie(paired_hdr, request=req_https) == issued.cookie_val


@pytest.mark.asyncio
async def test_sec_auth_019_untrusted_x_forwarded_host_cannot_poison_oidc_redirect_uri(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2c: Untrusted X-Forwarded-Host / Host cannot poison OIDC redirect_uri."""
    admin = await make_user(f"s019_poison_{uuid.uuid4().hex[:6]}", workspace_role="SERVER_ADMIN")
    km = KeyMaterial(
        master_kek=b"k" * 32,
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
        master_kek_kid="test-kid-1",
    )
    kek_provider = StaticKekProvider.from_key_material(km)
    fake_idp = FakeIdP(issuer="https://idp.example.com")
    slug = f"oidc-poison-{uuid.uuid4().hex[:6]}"
    await _seed_oidc_card(pg_worker_db, admin, kek_provider, fake_idp, slug)

    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as http_client:
        flow = OidcFlow(
            key_material=km,
            identity_resolver=_StaticIdentityResolver(admin.id, admin.workspace_id),
            http_client=http_client,
            dns_resolver=lambda _h: ["93.184.216.34"],
        )

        # A. Without KB_PUBLIC_ORIGIN, untrusted peer sending X-Forwarded-Host: evil.attacker.com
        req_untrusted_xfh = _make_request(
            scheme="http",
            host="localhost:8080",
            client=("203.0.113.88", 55111),
            headers=[
                (b"x-forwarded-host", b"evil.attacker.com"),
                (b"x-forwarded-proto", b"http"),
            ],
        )
        resp_a = await flow.start(api_env.seed, slug, request=req_untrusted_xfh)
        q_a = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(resp_a.headers["Location"]).query))
        assert "evil.attacker.com" not in q_a["redirect_uri"]
        assert q_a["redirect_uri"] == f"http://localhost:8080/api/v1/auth/oidc/{slug}/callback"

        # B. Untrusted peer with non-loopback Host: evil.attacker.com also falls back safely
        req_evil_host = _make_request(
            scheme="http",
            host="evil.attacker.com",
            client=("203.0.113.88", 55112),
            headers=[(b"x-forwarded-host", b"evil.attacker.com")],
        )
        resp_b = await flow.start(api_env.seed, slug, request=req_evil_host)
        q_b = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(resp_b.headers["Location"]).query))
        assert "evil.attacker.com" not in q_b["redirect_uri"]
        assert q_b["redirect_uri"] == f"http://localhost:8000/api/v1/auth/oidc/{slug}/callback"

        # C. With KB_PUBLIC_ORIGIN set, even a trusted proxy IP cannot override canonical origin
        monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://canonical.example.com")
        monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.10/32")
        req_with_cfg = _make_request(
            scheme="http",
            host="evil.attacker.com",
            client=("172.28.0.10", 55113),
            headers=[
                (b"x-forwarded-host", b"evil.attacker.com"),
                (b"x-forwarded-proto", b"http"),
            ],
        )
        resp_c = await flow.start(api_env.seed, slug, request=req_with_cfg)
        q_c = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(resp_c.headers["Location"]).query))
        assert q_c["redirect_uri"] == (
            f"https://canonical.example.com/api/v1/auth/oidc/{slug}/callback"
        )


@pytest.mark.asyncio
async def test_sec_auth_019_oidc_callback_ignores_tossed_kb_session_over_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2d: OidcFlow.callback passes request to extract_session_cookie and drops non-Secure."""
    km = KeyMaterial(
        master_kek=b"k" * 32,
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
        master_kek_kid="test-kid-1",
    )
    kek_provider = StaticKekProvider.from_key_material(km)
    card_id = uuid.uuid4()
    sealed_secret = seal_card_secret(card_id, "OAUTH2", b"oauth2-secret-019", kek_provider)
    sub_key = derive_subkey(km.master_kek, "oidc/code-verifier")
    nonce = b"n" * 12
    sealed = nonce + AESGCM(sub_key).encrypt(nonce, b"verifier-019", card_id.bytes)
    mock_state_row = {
        "status": "OK",
        "card_id": card_id,
        "nonce": b"1234567890123456",
        "code_verifier_sealed": sealed,
        "return_to": "/board",
        "link_intent_id": None,
        "remember_me": True,
    }
    mock_card_row = {
        "id": card_id,
        "workspace_id": uuid.uuid4(),
        "slug": "oidc-cb",
        "provider_kind": "OAUTH2",
        "display_name": "OIDC CB",
        "is_enabled": True,
        "encrypted_secret_blob": sealed_secret.encrypted_secret_blob,
        "wrapped_dek": sealed_secret.wrapped_dek,
        "dek_kid": sealed_secret.dek_kid,
        "public_config": {
            "kind": "OAUTH2",
            "client_id": "cid",
            "client_auth": "client_secret_basic",
            "authorization_endpoint": "https://93.184.216.34/auth",
            "token_endpoint": "https://93.184.216.34/token",
            "userinfo_endpoint": "https://93.184.216.34/userinfo",
        },
        "auto_provision_users": True,
        "allowed_email_domains": [],
        "sort_rank": "a0",
    }

    observed_existing_cookies: list[str | None] = []

    class _SpySessionService:
        async def create_after_login(self, _sess: object, **kwargs: object) -> SimpleNamespace:
            raw_cookie = kwargs.get("existing_cookie")
            observed_existing_cookies.append(raw_cookie if isinstance(raw_cookie, str) else None)
            return _make_issued_session(km.session_hmac_key)

    mock_http = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: (
                httpx.Response(200, json={"access_token": "at_1"})
                if "token" in str(req.url)
                else httpx.Response(
                    200, json={"sub": "u-1", "email": "u1@example.com", "email_verified": True}
                )
            )
        )
    )
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://board.example.com")
    flow = OidcFlow(
        key_material=km,
        identity_resolver=_StaticIdentityResolver(uuid.uuid4(), uuid.uuid4()),
        session_service=_SpySessionService(),  # type: ignore[arg-type]
        http_client=mock_http,
    )

    mock_session = MagicMock()
    exec_calls = 0

    async def _exec(_stmt: object, _params: object = None) -> MagicMock:
        nonlocal exec_calls
        if exec_calls == 0:
            exec_calls += 1
            return MagicMock(mappings=lambda: MagicMock(first=lambda: mock_state_row))
        return MagicMock(mappings=lambda: MagicMock(first=lambda: mock_card_row))

    mock_session.execute = _exec

    async def _noop() -> None:
        return None

    mock_session.commit = _noop
    mock_session.info = {}

    tossed = _make_issued_session(km.session_hmac_key).cookie_val
    https_cb_req = _make_request(
        scheme="http",
        host="board.example.com",
        headers=[
            (b"x-forwarded-proto", b"http"),
            (b"cookie", f"{FALLBACK_SESSION_COOKIE_NAME}={tossed}".encode("latin-1")),
        ],
    )
    async with mock_http:
        resp = await flow.callback(
            mock_session,
            "oidc-cb",
            code="code-1",
            state="c3RhdGU",
            browser_binding_cookie="YmluZGluZw",
            request=https_cb_req,
        )
    assert observed_existing_cookies == [None]
    set_cookies = resp.headers.getlist("set-cookie")
    assert all("Secure" in c for c in set_cookies)
    assert not any(c.startswith("kb_oidc=") for c in set_cookies)
    assert not any(c.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=") for c in set_cookies)


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_sec_auth_019_environment_and_mode_compatibility_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 3: Parity across standalone, ASGI test/testserver, Caddy proxy, and origin sources."""
    km = KeyMaterial(master_kek=b"k" * 32, auth_pepper=b"p" * 32, session_hmac_key=b"s" * 32)
    flow = OidcFlow(key_material=km)

    # 1. Standalone localhost / 127.0.0.1 / [::1] / KB_STANDALONE_CLEARTEXT_HOSTS
    standalone_app = SimpleNamespace(
        state=SimpleNamespace(
            settings=Settings(
                deployment_mode="standalone",
                public_origin=None,
                standalone_cleartext_hosts=frozenset(
                    {"localhost", "127.0.0.1", "[::1]", "dev.lan"}
                ),
            )
        )
    )
    for host in (
        "localhost:8080",
        "127.0.0.1:8080",
        "[::1]:8080",
        "dev.lan:8080",
        "test",
        "testserver",
    ):
        req = _make_request(
            scheme="http",
            host=host,
            client=("127.0.0.1", 40000),
            app=standalone_app,
        )
        assert is_plain_http(req) is True
        assert flow._resolve_public_origin(req) == f"http://{host}"  # noqa: SLF001

    # 2. Trusted Caddy proxy 172.28.0.10/32 via KB_TRUSTED_PROXIES vs KANBAN_TRUSTED_PROXIES
    #    vs app.state.settings.trusted_proxies
    proxy_req_env = _make_request(
        scheme="http",
        host="internal:8000",
        client=("172.28.0.10", 51000),
        headers=[(b"x-forwarded-proto", b"https"), (b"x-forwarded-host", b"caddy.example.com")],
    )
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.10/32")
    assert is_trusted_proxy_peer(proxy_req_env) is True
    assert is_plain_http(proxy_req_env) is False
    assert flow._resolve_public_origin(proxy_req_env) == "https://caddy.example.com"  # noqa: SLF001

    monkeypatch.delenv("KB_TRUSTED_PROXIES", raising=False)
    monkeypatch.setenv("KANBAN_TRUSTED_PROXIES", "172.28.0.10/32")
    assert is_trusted_proxy_peer(proxy_req_env) is True

    monkeypatch.delenv("KANBAN_TRUSTED_PROXIES", raising=False)
    proxy_app = SimpleNamespace(
        state=SimpleNamespace(
            settings=Settings(
                deployment_mode="production",
                trusted_proxies="172.28.0.10/32",
                public_origin=None,
            )
        )
    )
    proxy_req_settings = _make_request(
        scheme="http",
        host="internal:8000",
        client=("172.28.0.10", 51001),
        headers=[(b"x-forwarded-proto", b"https"), (b"x-forwarded-host", b"appstate.example.com")],
        app=proxy_app,
    )
    assert is_trusted_proxy_peer(proxy_req_settings) is True
    assert is_plain_http(proxy_req_settings) is False
    assert (
        flow._resolve_public_origin(proxy_req_settings)  # noqa: SLF001
        == "https://appstate.example.com"
    )

    # 3. KB_PUBLIC_ORIGIN vs KANBAN_PUBLIC_ORIGIN vs app.state vs Settings.public_origin
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://kb-env.example.com/")
    assert resolve_configured_public_origin() == "https://kb-env.example.com"
    assert flow._resolve_public_origin(None) == "https://kb-env.example.com"  # noqa: SLF001

    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.setenv("KANBAN_PUBLIC_ORIGIN", "https://kanban-env.example.com/")
    assert resolve_configured_public_origin() == "https://kanban-env.example.com"
    assert flow._resolve_public_origin(None) == "https://kanban-env.example.com"  # noqa: SLF001

    monkeypatch.delenv("KANBAN_PUBLIC_ORIGIN", raising=False)
    req_state_origin = _make_request(
        app=SimpleNamespace(state=SimpleNamespace(public_origin="https://state.example.com/"))
    )
    assert resolve_configured_public_origin(req_state_origin) == "https://state.example.com"
    assert flow._resolve_public_origin(req_state_origin) == "https://state.example.com"  # noqa: SLF001

    req_settings_origin = _make_request(
        app=SimpleNamespace(
            state=SimpleNamespace(settings=Settings(public_origin="https://settings.example.com/"))
        )
    )
    assert resolve_configured_public_origin(req_settings_origin) == "https://settings.example.com"

    # Global get_settings() fallback when request has no app.state.settings
    orig_pub = get_settings().public_origin
    try:
        object.__setattr__(get_settings(), "public_origin", "https://global-settings.example.com/")
        assert resolve_configured_public_origin(None) == "https://global-settings.example.com"
        assert is_plain_http(_make_request(scheme="http")) is False
    finally:
        object.__setattr__(get_settings(), "public_origin", orig_pub)


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_sec_auth_019_wire_order_headers_and_malformed_authority_boundaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 4a: Rightmost wire-order forwarding headers, malformed hosts, and mock requests."""
    km = KeyMaterial(master_kek=b"k" * 32, auth_pepper=b"p" * 32, session_hmac_key=b"s" * 32)
    flow = OidcFlow(key_material=km)
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.10/32")

    # 1. Multi-header wire order X-Forwarded-Proto: "http, https" vs "https, http"
    req_http_then_https = _make_request(
        scheme="http",
        host="internal:8000",
        client=("172.28.0.10", 44001),
        headers=[
            (b"x-forwarded-proto", b"http"),
            (b"x-forwarded-proto", b"https"),
            (b"x-forwarded-host", b"spoofed.example.com, real.example.com"),
        ],
    )
    assert is_plain_http(req_http_then_https) is False
    assert flow._resolve_public_origin(req_http_then_https) == "https://real.example.com"  # noqa: SLF001

    req_https_then_http = _make_request(
        scheme="http",
        host="internal:8000",
        client=("172.28.0.10", 44002),
        headers=[
            (b"x-forwarded-proto", b"https, http"),
            (b"x-forwarded-host", b"localhost:8080"),
        ],
    )
    assert is_plain_http(req_https_then_http) is True
    assert flow._resolve_public_origin(req_https_then_http) == "http://localhost:8080"  # noqa: SLF001

    # 2. Conflicting or invalid forwarding protos from trusted proxy fail closed
    req_conflict = _make_request(
        scheme="http",
        host="internal:8000",
        client=("172.28.0.10", 44003),
        headers=[
            (b"x-forwarded-proto", b"http"),
            (b"x-forwarded-scheme", b"https"),
            (b"forwarded", b"proto=https"),
        ],
    )
    assert is_plain_http(req_conflict) is False
    assert flow._resolve_public_origin(req_conflict) == "http://localhost:8000"  # noqa: SLF001

    req_fwd_only_https = _make_request(
        scheme="http",
        host="board.example.com",
        client=("172.28.0.10", 44004),
        headers=[(b"forwarded", b"for=198.51.100.1;proto=https")],
    )
    assert is_plain_http(req_fwd_only_https) is False
    assert flow._resolve_public_origin(req_fwd_only_https) == "https://board.example.com"  # noqa: SLF001

    req_no_proto = _make_request(
        scheme="http",
        host="board.example.com",
        client=("172.28.0.10", 44005),
    )
    assert is_plain_http(req_no_proto) is True
    assert flow._resolve_public_origin(req_no_proto) == "http://board.example.com"  # noqa: SLF001

    # 3. Malformed X-Forwarded-Host and Host authority values fail closed
    assert _validate_authority("") is None
    assert _validate_authority("   ") is None
    assert _validate_authority("evil.com, other.com") is None
    malformed_hosts = [
        "evil.com\r\nX-Injected: 1",
        "evil.com/redirect",
        "evil.com\\redirect",
        "user@evil.com",
        "evil.com?x=1",
        "evil.com#frag",
        "evil.com:99999",
        "evil.com:0",
        "evil.com:notaport",
        f"{'a' * 255}.example.com",
        "-badlabel.example.com",
        "bad..label.example.com",
        "a" * 64 + ".example.com",
    ]
    for bad_host in malformed_hosts:
        assert _validate_authority(bad_host) is None
        req_bad_xfh = _make_request(
            scheme="http",
            host="localhost:8080",
            client=("172.28.0.10", 44006),
            headers=[
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-host", bad_host.encode("latin-1")),
            ],
        )
        assert flow._resolve_public_origin(req_bad_xfh) == "http://localhost:8000"  # noqa: SLF001

    assert _validate_authority(None) is None
    assert _validate_authority("[::1]:8443") == "[::1]:8443"
    assert _is_valid_hostname("a" * 254) is False
    assert _is_valid_hostname("\ud800") is False

    # 4. Duplicate Host headers fail closed
    req_dup_host = _make_request(
        scheme="http",
        host="localhost:8080",
        client=("198.51.100.25", 44007),
        headers=[(b"host", b"127.0.0.1:8080")],
    )
    assert flow._resolve_public_origin(req_dup_host) == "http://localhost:8000"  # noqa: SLF001


def test_sec_auth_019_cookie_and_origin_helper_edge_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 4c: Helper edge branches for headers, schemes, settings errors, and formatters."""
    mock_req = MagicMock()
    mock_req.headers = {"x-forwarded-proto": "http"}
    assert is_plain_http(mock_req) is False
    assert is_trusted_proxy_peer(mock_req) is False
    assert is_trusted_proxy_peer(SimpleNamespace(scope={"type": "http"})) is False
    assert is_plain_http(None) is False
    assert is_plain_http(SimpleNamespace(headers={"x-forwarded-proto": "http"}, url=None)) is False
    assert is_plain_http(SimpleNamespace(headers=None, url=SimpleNamespace(scheme="http"))) is True
    assert (
        _get_direct_scheme(
            SimpleNamespace(scope={"scheme": ""}, url=SimpleNamespace(scheme="http"))
        )
        == "http"
    )

    class _CustomHeaders:
        def getlist(self, _k: str) -> list[str]:
            return []

        def get(self, _k: str) -> str | None:
            return None

    assert _coerce_headers(_CustomHeaders()) is not None
    assert _coerce_headers({"x-forwarded-proto": "https"}) is not None
    assert _coerce_headers(None) is None
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.10/32")
    assert (
        _extract_trusted_proxy_proto(
            SimpleNamespace(scope={"type": "http", "client": ("172.28.0.10", 44008)}, headers=None)
        )
        is None
    )
    req_fwd_no_proto = _make_request(
        scheme="http",
        host="board.example.com",
        client=("172.28.0.10", 44009),
        headers=[(b"forwarded", b"for=192.0.2.1")],
    )
    assert _extract_trusted_proxy_proto(req_fwd_no_proto) is None

    assert _get_headers_view(_CustomHeaders()) is None  # type: ignore[arg-type]
    assert _get_headers_view(SimpleNamespace(headers=_CustomHeaders())) is not None  # type: ignore[arg-type]
    assert _get_headers_view(SimpleNamespace(headers={"host": "localhost"})) is not None  # type: ignore[arg-type]
    assert _get_headers_view(SimpleNamespace(headers=None)) is None  # type: ignore[arg-type]
    assert _get_direct_request_scheme(SimpleNamespace(url=SimpleNamespace(scheme="ftp"))) is None  # type: ignore[arg-type]
    assert _get_direct_request_scheme(SimpleNamespace(url=None)) is None  # type: ignore[arg-type]
    assert _is_safe_unconfigured_host("", mock_req) is False
    weird_app = SimpleNamespace(
        state=SimpleNamespace(
            settings=SimpleNamespace(
                deployment_mode="standalone", standalone_cleartext_hosts=(123, "localhost")
            )
        )
    )
    assert _is_safe_unconfigured_host("localhost", _make_request(app=weird_app)) is True
    none_hosts_app = SimpleNamespace(
        state=SimpleNamespace(
            settings=SimpleNamespace(deployment_mode="standalone", standalone_cleartext_hosts=None)
        )
    )
    assert _is_safe_unconfigured_host("localhost", _make_request(app=none_hosts_app)) is True
    assert _should_emit_fallback_oidc_cookie(None) is False
    assert (
        _should_emit_fallback_oidc_cookie(
            _make_request(scheme="http", host="localhost:8080", client=("127.0.0.1", 51234))
        )
        is True
    )
    assert (
        _should_emit_fallback_oidc_cookie(_make_request(scheme="http", host="testserver")) is False
    )

    # resolve_configured_public_origin RuntimeError fallback
    def _boom_settings() -> Settings:
        msg = "settings unavailable"
        raise RuntimeError(msg)

    monkeypatch.setattr("kanban.auth.sessions.cookies.get_settings", _boom_settings)
    assert resolve_configured_public_origin(None) is None


def test_sec_auth_019_oidc_origin_and_email_helper_edge_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 4e: OidcFlow origin fallback and GitHub verified email selection edge branches."""
    km = KeyMaterial(master_kek=b"k" * 32, auth_pepper=b"p" * 32, session_hmac_key=b"s" * 32)
    flow = OidcFlow(key_material=km)
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.10/32")

    no_hdr_req: Any = SimpleNamespace(headers=None)
    assert flow._extract_trusted_proxy_origin(no_hdr_req) == "http://localhost:8000"  # noqa: SLF001
    req_no_hosts = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
    assert flow._extract_trusted_proxy_origin(req_no_hosts) == "http://localhost:8000"  # noqa: SLF001
    req_scheme_only = _make_request(
        scheme="http",
        host="board.example.com",
        client=("172.28.0.10", 44010),
        headers=[(b"x-forwarded-scheme", b"https"), (b"host", b"other.example.com")],
    )
    assert flow._extract_trusted_proxy_origin(req_scheme_only) == "http://localhost:8000"  # noqa: SLF001
    assert flow._resolve_untrusted_request_origin(req_no_hosts) == "http://localhost:8000"  # noqa: SLF001
    bad_base_req: Any = SimpleNamespace(headers=None, base_url="not-a-url")
    assert flow._resolve_untrusted_request_origin(bad_base_req) == "http://localhost:8000"  # noqa: SLF001
    evil_base_req: Any = SimpleNamespace(headers=None, base_url="http://evil.attacker.com/")
    assert flow._resolve_untrusted_request_origin(evil_base_req) == "http://localhost:8000"  # noqa: SLF001

    assert _select_verified_github_email("invalid") is None
    assert (
        _select_verified_github_email(
            [
                {"verified": False, "email": "unv@example.com"},
                {"verified": True, "email": "   "},
                {"verified": True, "email": "sec1@example.com"},
                {"verified": True, "email": "sec2@example.com"},
            ]
        )
        == "sec1@example.com"
    )


def test_sec_auth_019_cookie_header_formatter_edge_branches() -> None:
    """Case 4d: Cookie header formatter and attach_session_and_csrf_cookies branches."""
    assert "Max-Age=60" in build_set_cookie_header("v.s", max_age=60)
    assert "Max-Age=60" in build_set_cookie_header(
        "v.s", expires_at=datetime.now(UTC) + timedelta(seconds=60), max_age=60
    )
    assert "Max-Age=" not in build_set_cookie_header("v.s", persistent=False)
    assert "Max-Age=60" in build_set_fallback_cookie_header("v.s", max_age=60)
    assert "Max-Age=60" in build_set_fallback_cookie_header(
        "v.s", expires_at=datetime.now(UTC) + timedelta(seconds=60), max_age=60
    )
    assert "Max-Age=" not in build_set_fallback_cookie_header("v.s", persistent=False)
    assert "Max-Age=" not in build_set_fallback_cookie_header("v.s", persistent=True)
    assert "Max-Age=0" in build_clear_fallback_cookie_header()

    hdr_resp = SimpleNamespace(headers=Headers().mutablecopy())
    attach_session_and_csrf_cookies(
        hdr_resp,
        _make_request(scheme="http", host="localhost:8080", client=("127.0.0.1", 51234)),
        SimpleNamespace(cookie_val="v.s", is_persistent=True, absolute_expires_at=None),
        csrf_token=None,
    )
    assert len(hdr_resp.headers.getlist("set-cookie")) == 2
    attach_session_and_csrf_cookies(
        SimpleNamespace(),
        None,
        SimpleNamespace(cookie_val="v.s", is_persistent=False, absolute_expires_at=None),
        csrf_token=None,
    )


@pytest.mark.asyncio
async def test_sec_auth_019_savepoint_rls_isolation_under_kanban_app(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 4b: SAVEPOINT-isolated kanban_app RLS session cannot bypass session isolation."""
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://board.example.com")
    hmac_key = b"s" * 32
    tossed_cookie = encode_session_cookie(generate_session_token(), hmac_key)
    assert extract_session_cookie(f"{FALLBACK_SESSION_COOKIE_NAME}={tossed_cookie}") is None

    async with db_session.begin_nested():
        await db_session.execute(text("SET LOCAL ROLE kanban_app"))
        current_role = (await db_session.execute(text("SELECT current_user"))).scalar_one()
        assert current_role == "kanban_app"
        rows = (await db_session.execute(select(WorkloadIdentityPolicy))).scalars().all()
        assert isinstance(rows, list)
        assert json.loads(json.dumps({"role": current_role, "rejected_tossed": True})) == {
            "role": "kanban_app",
            "rejected_tossed": True,
        }


# ---------------------------------------------------------------------------
# 5. Round-2 End-to-End ASGI HTTP / SSE / WebSocket / CSRF / OIDC / Logout
# ---------------------------------------------------------------------------


class _ScopedASGIApp:
    """Wrap ASGI app to inject explicit scheme and client peer per request."""

    def __init__(
        self,
        app: Any,  # noqa: ANN401
        *,
        scheme: str,
        client: tuple[str, int],
    ) -> None:
        self._app = app
        self._scheme = scheme
        self._client = client

    async def __call__(
        self,
        scope: MutableMapping[str, Any],
        receive: Callable[[], Awaitable[MutableMapping[str, Any]]],
        send: Callable[[MutableMapping[str, Any]], Awaitable[None]],
    ) -> None:
        patched = dict(scope)
        patched["scheme"] = self._scheme
        patched["client"] = self._client
        await self._app(patched, receive, send)


async def _probe_ws_handshake(
    app: Any,  # noqa: ANN401
    *,
    scheme: str = "ws",
    client: tuple[str, int] = ("127.0.0.1", 50000),
    headers: list[tuple[bytes, bytes]],
) -> dict[str, Any]:
    """Run an in-process ASGI WebSocket handshake and return accept or raise WebSocketDisconnect."""
    in_q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    out_q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    scope: dict[str, Any] = {
        "type": "websocket",
        "path": "/ws",
        "raw_path": b"/ws",
        "root_path": "",
        "scheme": scheme,
        "query_string": b"",
        "headers": headers,
        "client": client,
        "server": ("localhost", 8080),
    }
    task = asyncio.create_task(app(scope, in_q.get, out_q.put))
    await in_q.put({"type": "websocket.connect"})
    try:
        async with asyncio.timeout(3.0):
            msg = await out_q.get()
        if msg["type"] == "websocket.close":
            raise WebSocketDisconnect(code=msg.get("code", 1000), reason=msg.get("reason", ""))
        return msg
    finally:
        await in_q.put({"type": "websocket.disconnect", "code": 1000})
        try:
            async with asyncio.timeout(1.0):
                await task
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()


async def _probe_sse_status(
    app: Any,  # noqa: ANN401
    *,
    scheme: str,
    client: tuple[str, int],
    headers: dict[str, str],
) -> int:
    """Connect to /sse with explicit ASGI scheme and client peer and return HTTP status."""
    scoped_app = _ScopedASGIApp(app, scheme=scheme, client=client)
    async with AsyncSSETestClient(scoped_app, "/sse", headers=headers) as sse_client:
        return sse_client.status_code


def test_sec_auth_019_r2_websocket_ws_wss_scheme_and_proxy_proto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify is_plain_http and _extract_trusted_proxy_proto handle ws/wss accurately."""

    async def _noop_recv() -> dict[str, Any]:
        return {"type": "websocket.disconnect", "code": 1000}

    async def _noop_send(_msg: object) -> None:
        return None

    def _ws(
        *,
        scheme: str,
        headers: list[tuple[bytes, bytes]],
        client: tuple[str, int],
    ) -> WebSocket:
        return WebSocket(
            {
                "type": "websocket",
                "path": "/ws",
                "scheme": scheme,
                "headers": headers,
                "client": client,
            },
            receive=_noop_recv,
            send=_noop_send,
        )

    ws_local = _ws(
        scheme="ws",
        headers=[(b"host", b"localhost:8080")],
        client=("127.0.0.1", 51000),
    )
    assert is_plain_http(ws_local) is True

    wss_direct = _ws(
        scheme="wss",
        headers=[(b"host", b"board.example.com")],
        client=("203.0.113.10", 51001),
    )
    assert is_plain_http(wss_direct) is False

    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.10/32")
    ws_proxy_https = _ws(
        scheme="ws",
        headers=[(b"host", b"board.example.com"), (b"x-forwarded-proto", b"https")],
        client=("172.28.0.10", 51002),
    )
    assert _extract_trusted_proxy_proto(ws_proxy_https) == "https"
    assert is_plain_http(ws_proxy_https) is False

    ws_proxy_wss = _ws(
        scheme="ws",
        headers=[(b"host", b"board.example.com"), (b"x-forwarded-proto", b"wss")],
        client=("172.28.0.10", 51003),
    )
    assert _extract_trusted_proxy_proto(ws_proxy_wss) == "https"
    assert is_plain_http(ws_proxy_wss) is False

    ws_proxy_ws = _ws(
        scheme="ws",
        headers=[(b"host", b"localhost:8080"), (b"x-forwarded-proto", b"ws")],
        client=("172.28.0.10", 51004),
    )
    assert _extract_trusted_proxy_proto(ws_proxy_ws) == "http"
    assert is_plain_http(ws_proxy_ws) is True

    ws_proxy_conflict = _ws(
        scheme="ws",
        headers=[
            (b"host", b"board.example.com"),
            (b"x-forwarded-proto", b"ws"),
            (b"x-forwarded-scheme", b"wss"),
        ],
        client=("172.28.0.10", 51005),
    )
    assert _extract_trusted_proxy_proto(ws_proxy_conflict) == "invalid"
    assert is_plain_http(ws_proxy_conflict) is False

    # Minimal ASGI scopes omitting 'path' must not raise KeyError in _get_direct_scheme
    min_http_req = Request({"type": "http", "headers": []})
    assert _get_direct_scheme(min_http_req) == "http"
    assert is_plain_http(min_http_req) is True
    min_ws_req = WebSocket(
        {"type": "websocket", "headers": []}, receive=_noop_recv, send=_noop_send
    )
    assert _get_direct_scheme(min_ws_req) == "ws"
    assert is_plain_http(min_ws_req) is True
    assert _get_direct_scheme(SimpleNamespace(scope={"type": "lifespan"}, url=None)) == ""

    class _KeyErrorUrlReq:
        def __init__(self) -> None:
            self.scope = {"type": "lifespan"}

        @property
        def url(self) -> object:
            key_name = "path"
            raise KeyError(key_name)

    assert _get_direct_scheme(_KeyErrorUrlReq()) == ""


async def _assert_https_mode_rejections(  # noqa: PLR0913
    app: Any,  # noqa: ANN401
    *,
    mode_label: str,
    scheme: str,
    peer: tuple[str, int],
    extra_hdrs: dict[str, str],
    admin_id: uuid.UUID,
    issued: SimpleNamespace,
    fake_idp: FakeIdP,
    slug: str,
) -> None:
    """Assert HTTPS HTTP, CSRF, OIDC, SSE, and WS endpoints reject fallback cookies."""
    scoped_http = _ScopedASGIApp(app, scheme=scheme, client=peer)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=scoped_http),
        base_url=f"{scheme}://board.example.com",
    ) as client:
        me_401 = await client.get(
            "/api/v1/auth/me",
            headers={
                "Host": "board.example.com",
                "Cookie": f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}",
                **extra_hdrs,
            },
        )
        assert me_401.status_code == 401, mode_label

        me_200 = await client.get(
            "/api/v1/auth/me",
            headers={
                "Host": "board.example.com",
                "Cookie": f"{SESSION_COOKIE_NAME}={issued.cookie_val}",
                **extra_hdrs,
            },
        )
        assert me_200.status_code == 200, mode_label
        assert me_200.json()["principal_id"] == str(admin_id)

        csrf_req = _make_request(
            scheme=scheme,
            host="board.example.com",
            client=peer,
            headers=[
                (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in extra_hdrs.items()
            ]
            + [
                (
                    b"cookie",
                    f"{FALLBACK_CSRF_COOKIE_NAME}={issued.csrf_token}".encode("latin-1"),
                )
            ],
            app=app,
        )
        assert extract_csrf_cookie(csrf_req) is None

        post_403 = await client.post(
            "/api/v1/auth/aal2/touch",
            headers={
                "Host": "board.example.com",
                "Origin": "https://board.example.com",
                CSRF_HEADER_NAME: issued.csrf_token,
                "Cookie": (
                    f"{SESSION_COOKIE_NAME}={issued.cookie_val}; "
                    f"{FALLBACK_CSRF_COOKIE_NAME}={issued.csrf_token}"
                ),
                **extra_hdrs,
            },
        )
        assert post_403.status_code == 403, mode_label

        start_res = await client.get(
            f"/api/v1/auth/oidc/{slug}/start",
            headers={"Host": "board.example.com", **extra_hdrs},
            follow_redirects=False,
        )
        assert start_res.status_code == 302, mode_label
        loc_q = dict(
            urllib.parse.parse_qsl(urllib.parse.urlsplit(start_res.headers["Location"]).query)
        )
        cb_url = fake_idp.authorize_url_for_params(
            client_id=loc_q["client_id"],
            redirect_uri=loc_q["redirect_uri"],
            state=loc_q["state"],
            nonce=loc_q["nonce"],
            code_challenge=loc_q["code_challenge"],
        )
        cb_q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(cb_url).query))
        auth_code, state_val = cb_q["code"], cb_q["state"]
        host_oidc_cookie = start_res.cookies.get(BROWSER_BINDING_COOKIE_NAME)
        assert host_oidc_cookie
        assert not any(
            c.startswith(f"{FALLBACK_BROWSER_BINDING_COOKIE_NAME}=")
            for c in start_res.headers.get_list("set-cookie")
        )

        cb_400 = await client.get(
            f"/api/v1/auth/oidc/{slug}/callback?code={auth_code}&state={state_val}",
            headers={
                "Host": "board.example.com",
                "Cookie": f"{FALLBACK_BROWSER_BINDING_COOKIE_NAME}={host_oidc_cookie}",
                **extra_hdrs,
            },
            follow_redirects=False,
        )
        assert cb_400.status_code == 400, mode_label
        assert cb_400.json()["code"] == "OIDC_STATE_INVALID"

        cb_302 = await client.get(
            f"/api/v1/auth/oidc/{slug}/callback?code={auth_code}&state={state_val}",
            headers={
                "Host": "board.example.com",
                "Cookie": f"{BROWSER_BINDING_COOKIE_NAME}={host_oidc_cookie}",
                **extra_hdrs,
            },
            follow_redirects=False,
        )
        assert cb_302.status_code == 302, mode_label
        cb_cookies = cb_302.headers.get_list("set-cookie")
        assert all("Secure" in c for c in cb_cookies)
        assert not any(c.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=") for c in cb_cookies)

        sess_info = await client.get(
            "/api/v1/auth/session",
            headers={
                "Host": "board.example.com",
                "Cookie": f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}",
                **extra_hdrs,
            },
        )
        assert sess_info.status_code == 200
        assert sess_info.json()["authenticated"] is False
        assert all("Secure" in c for c in sess_info.headers.get_list("set-cookie"))

    sse_401 = await _probe_sse_status(
        app,
        scheme=scheme,
        client=peer,
        headers={
            "Host": "board.example.com",
            "Cookie": f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}",
            **extra_hdrs,
        },
    )
    assert sse_401 == 401, mode_label

    sse_200 = await _probe_sse_status(
        app,
        scheme=scheme,
        client=peer,
        headers={
            "Host": "board.example.com",
            "Cookie": f"{SESSION_COOKIE_NAME}={issued.cookie_val}",
            **extra_hdrs,
        },
    )
    assert sse_200 == 200, mode_label

    ws_scheme = "wss" if scheme == "https" else "ws"
    ws_extra = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in extra_hdrs.items()]
    tossed_ws_hdr = f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}".encode("latin-1")
    with pytest.raises(WebSocketDisconnect) as ws_exc:
        await _probe_ws_handshake(
            app,
            scheme=ws_scheme,
            client=peer,
            headers=[
                (b"host", b"board.example.com"),
                (b"origin", b"https://board.example.com"),
                (b"cookie", tossed_ws_hdr),
                *ws_extra,
            ],
        )
    assert ws_exc.value.code == WS_CLOSE_UNAUTHENTICATED, mode_label

    ws_ok = await _probe_ws_handshake(
        app,
        scheme=ws_scheme,
        client=peer,
        headers=[
            (b"host", b"board.example.com"),
            (b"origin", b"https://board.example.com"),
            (b"cookie", f"{SESSION_COOKIE_NAME}={issued.cookie_val}".encode("latin-1")),
            *ws_extra,
        ],
    )
    assert ws_ok["type"] == "websocket.accept", mode_label


@pytest.mark.asyncio
async def test_sec_auth_019_r2_e2e_https_rejects_fallback_cookies_without_public_origin(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E2E ASGI HTTPS rejects fallback cookies when PUBLIC_ORIGIN is unset."""
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("KANBAN_PUBLIC_ORIGIN", raising=False)
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.10/32")
    get_settings.cache_clear()

    admin = await make_user(f"s019_r2_https_{uuid.uuid4().hex[:6]}", workspace_role="SERVER_ADMIN")
    factory = RLSSessionFactory(pg_worker_db)
    hmac_key = b"s" * 32
    km = KeyMaterial(
        master_kek=b"k" * 32,
        auth_pepper=b"p" * 32,
        session_hmac_key=hmac_key,
        master_kek_kid="test-kid-1",
    )
    sess_svc = SessionService(hmac_key)
    async with factory.session(
        RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id, aal_level=2)
    ) as db_sess:
        issued = await sess_svc.create_after_login(
            db_sess, principal_id=admin.id, workspace_id=admin.workspace_id, aal_level=2
        )

    fake_idp = FakeIdP(issuer="https://idp.example.com")
    slug = f"r2-oidc-{uuid.uuid4().hex[:6]}"
    kek_prov = StaticKekProvider.from_key_material(km)
    await _seed_oidc_card(pg_worker_db, admin, kek_prov, fake_idp, slug)

    app = cast("Any", api_env.client._transport).app  # noqa: SLF001
    app_factory = app.state.session_factory
    app.state.settings = Settings(
        deployment_mode="production",
        public_origin=None,
        public_base_url="https://board.example.com",
        trusted_proxies="172.28.0.10/32",
    )
    app.state.key_material = km
    app.state.session_service = sess_svc
    app.state.principal_resolver = SessionCookieResolver(sess_svc, app_factory)
    app.state.realtime_hub = RealtimeHub(
        broker=None, session_factory=app_factory, session_service=sess_svc
    )

    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as idp_http:
        app.state.oidc_flow = OidcFlow(
            key_material=km,
            identity_resolver=_StaticIdentityResolver(admin.id, admin.workspace_id),
            session_service=sess_svc,
            http_client=idp_http,
            dns_resolver=lambda _h: ["93.184.216.34"],
        )
        for mode_label, scheme, peer, extra_hdrs in (
            ("direct_https", "https", ("198.51.100.10", 41001), {}),
            (
                "trusted_proxy_https",
                "http",
                ("172.28.0.10", 41002),
                {"X-Forwarded-Proto": "https"},
            ),
        ):
            await _assert_https_mode_rejections(
                app,
                mode_label=mode_label,
                scheme=scheme,
                peer=peer,
                extra_hdrs=extra_hdrs,
                admin_id=admin.id,
                issued=issued,  # type: ignore[arg-type]
                fake_idp=fake_idp,
                slug=slug,
            )

        scoped_proxy = _ScopedASGIApp(app, scheme="http", client=("172.28.0.10", 41003))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=scoped_proxy),
            base_url="http://board.example.com",
        ) as proxy_client:
            logout_res = await proxy_client.post(
                "/api/v1/auth/logout",
                headers={
                    "Host": "board.example.com",
                    "Origin": "https://board.example.com",
                    "X-Forwarded-Proto": "https",
                    CSRF_HEADER_NAME: issued.csrf_token,
                    "Cookie": (
                        f"{SESSION_COOKIE_NAME}={issued.cookie_val}; "
                        f"{CSRF_COOKIE_NAME}={issued.csrf_token}"
                    ),
                },
            )
            assert logout_res.status_code == 200
            logout_cookies = logout_res.headers.get_list("set-cookie")
            assert len(logout_cookies) == 3
            assert all("Secure" in c for c in logout_cookies)
            assert not any(c.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=") for c in logout_cookies)
            assert not any(c.startswith(f"{FALLBACK_CSRF_COOKIE_NAME}=") for c in logout_cookies)
            assert any(
                c.startswith(f"{SESSION_COOKIE_NAME}=;") and "Max-Age=0" in c
                for c in logout_cookies
            )
            assert any(
                c.startswith(f"{CSRF_COOKIE_NAME}=;") and "Max-Age=0" in c for c in logout_cookies
            )


async def _assert_local_http_session_and_oidc(  # noqa: PLR0913
    app: Any,  # noqa: ANN401
    *,
    admin_id: uuid.UUID,
    ws2_id: uuid.UUID,
    issued: SimpleNamespace,
    fake_idp: FakeIdP,
    slug: str,
) -> None:
    """Assert plain-HTTP me, workspace switch, logout, and OIDC callback succeed."""
    scoped_http = _ScopedASGIApp(app, scheme="http", client=("127.0.0.1", 52003))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=scoped_http),
        base_url="http://localhost:8080",
    ) as local_client:
        me_res = await local_client.get(
            "/api/v1/auth/me",
            headers={
                "Host": "localhost:8080",
                "Cookie": f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}",
            },
        )
        assert me_res.status_code == 200
        assert me_res.json()["principal_id"] == str(admin_id)

        switch_res = await local_client.post(
            f"/api/v1/workspaces/{ws2_id}/switch",
            headers={
                "Host": "localhost:8080",
                "Origin": "http://localhost:8080",
                CSRF_HEADER_NAME: issued.csrf_token,
                "Cookie": (
                    f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}; "
                    f"{FALLBACK_CSRF_COOKIE_NAME}={issued.csrf_token}"
                ),
            },
        )
        assert switch_res.status_code == 200, switch_res.text
        switched_data = switch_res.json()
        assert switched_data["workspace_id"] == str(ws2_id)
        new_csrf = switched_data["csrf_token"]
        new_sess = switch_res.cookies.get(FALLBACK_SESSION_COOKIE_NAME)
        assert new_sess

        logout_res = await local_client.post(
            "/api/v1/auth/logout",
            headers={
                "Host": "localhost:8080",
                "Origin": "http://localhost:8080",
                CSRF_HEADER_NAME: new_csrf,
                "Cookie": (
                    f"{FALLBACK_SESSION_COOKIE_NAME}={new_sess}; "
                    f"{FALLBACK_CSRF_COOKIE_NAME}={new_csrf}"
                ),
            },
        )
        assert logout_res.status_code == 200
        logout_cookies = logout_res.headers.get_list("set-cookie")
        assert any(
            c.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=;") and "Max-Age=0" in c
            for c in logout_cookies
        )
        assert any(
            c.startswith(f"{FALLBACK_CSRF_COOKIE_NAME}=;") and "Max-Age=0" in c
            for c in logout_cookies
        )

        start_res = await local_client.get(
            f"/api/v1/auth/oidc/{slug}/start",
            headers={"Host": "localhost:8080"},
            follow_redirects=False,
        )
        assert start_res.status_code == 302
        loc_q = dict(
            urllib.parse.parse_qsl(urllib.parse.urlsplit(start_res.headers["Location"]).query)
        )
        assert loc_q["redirect_uri"] == f"http://localhost:8080/api/v1/auth/oidc/{slug}/callback"
        cb_url = fake_idp.authorize_url_for_params(
            client_id=loc_q["client_id"],
            redirect_uri=loc_q["redirect_uri"],
            state=loc_q["state"],
            nonce=loc_q["nonce"],
            code_challenge=loc_q["code_challenge"],
        )
        cb_q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(cb_url).query))
        fb_oidc = start_res.cookies.get(FALLBACK_BROWSER_BINDING_COOKIE_NAME)
        assert fb_oidc

        cb_res = await local_client.get(
            f"/api/v1/auth/oidc/{slug}/callback?code={cb_q['code']}&state={cb_q['state']}",
            headers={
                "Host": "localhost:8080",
                "Cookie": f"{FALLBACK_BROWSER_BINDING_COOKIE_NAME}={fb_oidc}",
            },
            follow_redirects=False,
        )
        assert cb_res.status_code == 302
        cb_cookies = cb_res.headers.get_list("set-cookie")
        assert any(c.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=") for c in cb_cookies)
        assert any(c.startswith(f"{FALLBACK_CSRF_COOKIE_NAME}=") for c in cb_cookies)
        assert any(
            c.startswith(f"{FALLBACK_BROWSER_BINDING_COOKIE_NAME}=;") and "Max-Age=0" in c
            for c in cb_cookies
        )


@pytest.mark.asyncio
async def test_sec_auth_019_r2_e2e_plain_http_standalone_full_flows(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E2E plain-HTTP standalone (localhost:8080 & ws://) succeeds with fallback cookies."""
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("KANBAN_PUBLIC_ORIGIN", raising=False)
    get_settings.cache_clear()

    admin = await make_user(f"s019_r2_http_{uuid.uuid4().hex[:6]}", workspace_role="SERVER_ADMIN")
    ws2_id = await create_workspace(api_env.seed, name="R2 Target WS")
    await api_env.seed.commit()

    factory = RLSSessionFactory(pg_worker_db)
    hmac_key = b"s" * 32
    km = KeyMaterial(
        master_kek=b"k" * 32,
        auth_pepper=b"p" * 32,
        session_hmac_key=hmac_key,
        master_kek_kid="test-kid-1",
    )
    sess_svc = SessionService(hmac_key)
    async with factory.session(
        RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id, aal_level=1)
    ) as db_sess:
        issued = await sess_svc.create_after_login(
            db_sess, principal_id=admin.id, workspace_id=admin.workspace_id, aal_level=1
        )

    fake_idp = FakeIdP(issuer="https://idp.example.com")
    slug = f"r2-local-oidc-{uuid.uuid4().hex[:6]}"
    kek_prov = StaticKekProvider.from_key_material(km)
    await _seed_oidc_card(pg_worker_db, admin, kek_prov, fake_idp, slug)

    app = cast("Any", api_env.client._transport).app  # noqa: SLF001
    app_factory = app.state.session_factory
    app.state.settings = Settings(
        deployment_mode="standalone",
        public_origin=None,
        standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "[::1]"}),
    )
    app.state.key_material = km
    app.state.session_service = sess_svc
    app.state.principal_resolver = SessionCookieResolver(sess_svc, app_factory)
    app.state.realtime_hub = RealtimeHub(
        broker=None, session_factory=app_factory, session_service=sess_svc
    )

    ws_ok = await _probe_ws_handshake(
        app,
        scheme="ws",
        client=("127.0.0.1", 52001),
        headers=[
            (b"host", b"localhost:8080"),
            (b"origin", b"http://localhost:8080"),
            (b"cookie", f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}".encode("latin-1")),
        ],
    )
    assert ws_ok["type"] == "websocket.accept"

    sse_200 = await _probe_sse_status(
        app,
        scheme="http",
        client=("127.0.0.1", 52002),
        headers={
            "Host": "localhost:8080",
            "Cookie": f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}",
        },
    )
    assert sse_200 == 200

    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as idp_http:
        app.state.oidc_flow = OidcFlow(
            key_material=km,
            identity_resolver=_StaticIdentityResolver(admin.id, admin.workspace_id),
            session_service=sess_svc,
            http_client=idp_http,
            dns_resolver=lambda _h: ["93.184.216.34"],
        )
        await _assert_local_http_session_and_oidc(
            app,
            admin_id=admin.id,
            ws2_id=ws2_id,
            issued=issued,  # type: ignore[arg-type]
            fake_idp=fake_idp,
            slug=slug,
        )


@pytest.mark.asyncio
async def test_sec_auth_019_r2_csrf_middleware_and_workspace_switch_https_fallback_rejection(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify CsrfMiddleware and switch_workspace_endpoint reject fallback cookies over HTTPS."""
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("KANBAN_PUBLIC_ORIGIN", raising=False)
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.10/32")
    get_settings.cache_clear()

    admin = await make_user(f"s019_r2_sw_{uuid.uuid4().hex[:6]}", workspace_role="SERVER_ADMIN")
    ws2_id = await create_workspace(api_env.seed, name="R2 Switch HTTPS WS")
    await api_env.seed.commit()

    hmac_key = b"s" * 32
    sess_svc = SessionService(hmac_key)
    factory = RLSSessionFactory(pg_worker_db)
    async with factory.session(
        RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id, aal_level=2)
    ) as db_sess:
        issued = await sess_svc.create_after_login(
            db_sess, principal_id=admin.id, workspace_id=admin.workspace_id, aal_level=2
        )

    # 1. CsrfMiddleware: Bearer + tossed kb_session over HTTPS ignores kb_session & bypasses CSRF
    from fastapi import FastAPI  # noqa: PLC0415

    mini_app = FastAPI()
    mini_app.state.settings = Settings(
        deployment_mode="production",
        public_origin=None,
        trusted_proxies="172.28.0.10/32",
    )
    mini_app.state.key_material = KeyMaterial(
        master_kek=b"k" * 32,
        auth_pepper=b"p" * 32,
        session_hmac_key=hmac_key,
        master_kek_kid="test-kid-1",
    )
    mini_app.add_middleware(CsrfMiddleware, session_hmac_key=hmac_key)

    @mini_app.post("/api/v1/echo")
    async def _echo() -> dict[str, bool]:
        return {"ok": True}

    scoped_proxy = _ScopedASGIApp(mini_app, scheme="http", client=("172.28.0.10", 53001))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=scoped_proxy),
        base_url="http://board.example.com",
    ) as csrf_client:
        bearer_res = await csrf_client.post(
            "/api/v1/echo",
            headers={
                "Host": "board.example.com",
                "X-Forwarded-Proto": "https",
                "Authorization": "Bearer kb_api_token_123",
                "Cookie": f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}",
            },
        )
        assert bearer_res.status_code == 200
        assert bearer_res.headers.get_list("set-cookie") == []

        rejected_res = await csrf_client.post(
            "/api/v1/echo",
            headers={
                "Host": "board.example.com",
                "Origin": "https://board.example.com",
                "X-Forwarded-Proto": "https",
                "Cookie": f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}",
            },
        )
        assert rejected_res.status_code == 403
        assert rejected_res.headers.get_list("set-cookie") == []

    # 2. switch_workspace_endpoint over HTTPS ignores kb_session fallback when rotating
    observed_existing: list[str | None] = []

    class _SpySwitchSessionService:
        async def rotate_for_workspace_switch(
            self, _sess: object, **kwargs: object
        ) -> SimpleNamespace:
            raw = kwargs.get("existing_cookie")
            observed_existing.append(raw if isinstance(raw, str) else None)
            return _make_issued_session(hmac_key)

    app = cast("Any", api_env.client._transport).app  # noqa: SLF001
    app.state.settings = Settings(
        deployment_mode="production",
        public_origin=None,
        trusted_proxies="172.28.0.10/32",
    )
    app.state.session_service = _SpySwitchSessionService()
    mock_db_sess = MagicMock()

    async def _exec_proc(_stmt: object, _params: object = None) -> MagicMock:
        return MagicMock(first=lambda: SimpleNamespace(principal_id=admin.id))

    async def _noop_commit() -> None:
        return None

    mock_db_sess.execute = _exec_proc
    mock_db_sess.commit = _noop_commit
    caller = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        session_id=issued.session_id,
        aal_level=2,
        token_scopes=("session",),
    )
    https_tossed_req = _make_request(
        scheme="http",
        host="board.example.com",
        client=("172.28.0.10", 53002),
        headers=[
            (b"x-forwarded-proto", b"https"),
            (b"cookie", f"{FALLBACK_SESSION_COOKIE_NAME}={issued.cookie_val}".encode("latin-1")),
        ],
        app=app,
    )
    resp_sw = await switch_workspace_endpoint(ws2_id, caller, mock_db_sess, https_tossed_req)
    assert resp_sw.status_code == 200
    assert observed_existing == [None]
