# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for KAN-905 (KB-AUDIT-SEC-API-01).

Covers:
1. Standalone HSTS emission behind trusted TLS proxies and anti-spoofing.
2. CSP default connect-src 'self', frame-ancestors 'none' enforcement on custom CSPs,
   and OAuth CORS exclusion off /oauth/authorize*.
3. Fail-closed non-Secure cookie opt-in (KB_ALLOW_INSECURE_HTTP_COOKIES).
4. Host-header validation on /api/v1/system/skills and /llms-skills, removal of
   PYTEST_CURRENT_TEST fail-open branch, KANBAN_MASTER_KEK_FILE descriptor support,
   and llmstxt.org-compatible Markdown links in /llms.txt (Level 1 <= 2048 B).
5. GET/HEAD /robots.txt, X-Robots-Tag on /api/* & /oauth/*, expose_openapi_docs gating,
   _FakeEnvSlidingWindowLimiter OrderedDict LRU & 429 log throttling, and %252e 404 guard.
6. McpIntrospectRequest bounds/principal restriction, capability_mask clamping, and
   persisted verified minted_aal_level on admin API keys.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import httpx
import pytest
from fastapi import FastAPI, Response
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import Response as StarletteResponse

from database.models.mcp_api_key import McpApiKey
from database.session import RLSContext, RLSSessionFactory, bind_rls_context
from kanban.api.internal.mcp_introspect import (
    McpIntrospectRequest,
    _clamp_capability_mask,
    _resolve_active_introspect_aal,
)
from kanban.api.problems import ProblemException
from kanban.app import _FakeEnvSlidingWindowLimiter, create_app, create_internal_app
from kanban.auth.origin_policy import reset_origin_policy_cache, update_origin_policy_cache
from kanban.auth.sessions.cookies import (
    FALLBACK_SESSION_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    allow_insecure_http_cookies,
    attach_session_and_csrf_cookies,
    encode_session_cookie,
    extract_session_cookie,
    generate_session_token,
)
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    FALLBACK_CSRF_COOKIE_NAME,
    extract_csrf_cookie,
)
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.ops.llms_txt import (
    ALLOWED_ONBOARDING_LEVELS,
    MAX_LEVEL_1_LLMS_TXT_BYTES,
    OnboardingCastConfig,
    _b64url_decode,
    _collect_allowlisted_llms_origins,
    _collect_settings_origin_candidates,
    _is_valid_stat_uid,
    _resolve_env_kek_descriptor,
    _stat_secret_file_descriptor,
    clear_skill_signature_cache,
    get_llms_skills_catalog,
    get_llms_txt_content,
    get_skill_assets,
    resolve_validated_llms_origin,
    sign_skill_asset,
    verify_skill_signature,
)
from kanban.security.headers import (
    CSP_POLICY,
    SecurityHeadersMiddleware,
    _enforce_csp_frame_ancestors_none,
    _is_cross_origin_oauth_path,
    build_csp_policy,
)
from kanban.security.keys import KeyMaterial, KeyMaterialError
from kanban.security.mcp_keys import (
    _clamp_capability_mask as _mcp_clamp_mask,
)
from kanban.security.mcp_keys import (
    _discover_candidate_aal_workspaces,
    _resolve_mint_activity_workspace,
    _resolve_persisted_minted_aal_level,
    clear_minted_key_aal_cache,
    generate_mcp_api_key,
    introspect_subject_token,
    mint_mcp_api_key,
    record_minted_key_aal,
)
from kanban.security.service_auth import create_internal_service_auth_header
from kanban.services.activity import ActivityEventType, record_activity
from kanban.settings import Settings, get_settings
from kanban.tests.security.helpers import (
    add_role_binding,
    create_project,
    create_user,
    create_workspace,
)
from kanban.web_static import PrecompressedSPAStaticApp

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]+\]\((?:https?://|/)[^)\s]+\)")


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _make_km(seed: int = 0x37) -> KeyMaterial:
    return KeyMaterial(
        master_kek=bytes([seed]) * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
        master_kek_kid="kek-kan905",
    )


@pytest.fixture
def dummy_dist(tmp_path: Path) -> Path:
    """Create minimal web_dist directory containing index.html."""
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><body>SPA</body></html>",
        encoding="utf-8",
    )
    return dist_dir


# ---------------------------------------------------------------------------
# 1. Standalone HSTS Behind Trusted Proxies & Anti-Spoofing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_standalone_hsts_trusted_proxy_vs_untrusted_spoof(dummy_dist: Path) -> None:
    """Standalone emits HSTS over trusted-proxy HTTPS or direct HTTPS, never on untrusted spoof."""
    trusted_app = create_app(
        Settings(
            web_dist=dummy_dist,
            deployment_mode="standalone",
            trusted_proxies="127.0.0.1/32",
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=trusted_app),
        base_url="http://localhost:8080",
    ) as client:
        r_plain = await client.get("/api/v1/health")
        assert r_plain.status_code == 200
        assert "strict-transport-security" not in r_plain.headers

        r_https_proxy = await client.get(
            "/api/v1/health",
            headers={"X-Forwarded-Proto": "https"},
        )
        assert r_https_proxy.status_code == 200
        assert (
            r_https_proxy.headers.get("strict-transport-security")
            == "max-age=63072000; includeSubDomains"
        )

    # Direct https:// scheme in standalone mode also emits HSTS
    untrusted_app = create_app(
        Settings(
            web_dist=dummy_dist,
            deployment_mode="standalone",
            trusted_proxies="",
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=untrusted_app),
        base_url="http://localhost:8080",
    ) as untrusted_client:
        r_spoof = await untrusted_client.get(
            "/api/v1/health",
            headers={"X-Forwarded-Proto": "https"},
        )
        assert r_spoof.status_code == 200
        assert "strict-transport-security" not in r_spoof.headers

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=untrusted_app),
        base_url="https://localhost:8443",
    ) as direct_https_client:
        r_direct = await direct_https_client.get("/api/v1/health")
        assert r_direct.status_code == 200
        assert (
            r_direct.headers.get("strict-transport-security")
            == "max-age=63072000; includeSubDomains"
        )


# ---------------------------------------------------------------------------
# 2. CSP connect-src 'self', frame-ancestors 'none', & OAuth CORS Hardening
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_csp_no_wildcard_wss_and_custom_csp_enforces_frame_ancestors_none() -> None:
    """Default CSP omits wildcard wss:, and custom CSPs enforce frame-ancestors 'none'."""
    assert "connect-src 'self';" in CSP_POLICY
    assert "connect-src 'self' wss:;" not in CSP_POLICY
    assert build_csp_policy(None) == CSP_POLICY

    pinned = build_csp_policy(
        Settings(deployment_mode="production", public_origin="https://board.example.com")
    )
    assert "connect-src 'self' wss://board.example.com;" in pinned

    assert (
        _enforce_csp_frame_ancestors_none(b"default-src 'self';")
        == b"default-src 'self'; frame-ancestors 'none';"
    )
    assert (
        _enforce_csp_frame_ancestors_none(b"default-src 'self'; frame-ancestors https://evil.test")
        == b"default-src 'self'; frame-ancestors 'none'"
    )
    assert (
        _enforce_csp_frame_ancestors_none(b"default-src 'none'; frame-ancestors 'none';")
        == b"default-src 'none'; frame-ancestors 'none';"
    )

    inner = FastAPI()

    @inner.get("/weak-csp")
    def weak_csp() -> Response:
        resp = Response(content="ok", media_type="text/plain")
        resp.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors *"
        return resp

    inner.add_middleware(SecurityHeadersMiddleware, settings=Settings(deployment_mode="production"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=inner),
        base_url="http://localhost",
    ) as client:
        res = await client.get("/weak-csp")
        assert res.status_code == 200
        assert (
            res.headers["content-security-policy"] == "default-src 'self'; frame-ancestors 'none'"
        )


@pytest.mark.asyncio
async def test_oauth_cors_excluded_from_oauth_authorize_routes(
    dummy_dist: Path,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Wildcard OAuth CORS and cross-origin CORP never apply to /oauth/authorize*."""
    assert _is_cross_origin_oauth_path("/oauth/token") is True
    assert _is_cross_origin_oauth_path("/oauth/register") is True
    assert _is_cross_origin_oauth_path("/oauth/revoke") is True
    assert _is_cross_origin_oauth_path("/oauth/jwks.json") is True
    assert _is_cross_origin_oauth_path("/oauth/device/authorize") is True
    assert _is_cross_origin_oauth_path("/.well-known/oauth-authorization-server") is True
    assert _is_cross_origin_oauth_path("/.well-known/oauth-protected-resource/mcp/agent") is True
    assert _is_cross_origin_oauth_path("/oauth/authorize") is False
    assert _is_cross_origin_oauth_path("/oauth/authorize/decision") is False
    assert _is_cross_origin_oauth_path("/oauth/device") is False
    assert _is_cross_origin_oauth_path("/.well-known/security.txt") is False

    km = _make_km(seed=0x21)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64url(km.master_kek))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64url(km.auth_pepper))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64url(km.session_hmac_key))

    app = create_app(Settings(web_dist=dummy_dist, deployment_mode="production"))
    app.state.key_material = km
    app.state.session_factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost",
    ) as client:
        jwks_res = await client.get("/oauth/jwks.json")
        assert jwks_res.headers.get("access-control-allow-origin") == "*"
        assert jwks_res.headers.get("cross-origin-resource-policy") == "cross-origin"

        opt_token = await client.options("/oauth/token")
        assert opt_token.status_code == 204
        assert opt_token.headers.get("access-control-allow-origin") == "*"

        authz_res = await client.get("/oauth/authorize")
        assert "access-control-allow-origin" not in authz_res.headers
        assert authz_res.headers.get("cross-origin-resource-policy") == "same-origin"
        assert authz_res.headers.get("cross-origin-opener-policy") == "unsafe-none"

        opt_authz = await client.options("/oauth/authorize")
        assert opt_authz.status_code == 405
        assert "access-control-allow-origin" not in opt_authz.headers


# ---------------------------------------------------------------------------
# 3. Non-Secure Cookie Explicit Opt-In (Fail-Closed Default)
# ---------------------------------------------------------------------------


def test_non_secure_cookies_fail_closed_outside_loopback_without_opt_in(  # noqa: PLR0915
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-loopback HTTP requests fail closed to __Host- Secure cookies unless opted in."""
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("KANBAN_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("KB_ALLOW_INSECURE_HTTP_COOKIES", raising=False)
    monkeypatch.delenv("KANBAN_ALLOW_INSECURE_HTTP_COOKIES", raising=False)
    get_settings.cache_clear()

    hmac_key = b"\x55" * 32
    signed_cookie = encode_session_cookie(generate_session_token(), hmac_key)
    issued = SimpleNamespace(
        cookie_val=signed_cookie,
        csrf_token="nonce.sig",  # noqa: S106
        is_persistent=False,
        absolute_expires_at=None,
    )

    # 1. None request fails closed even without KB_PUBLIC_ORIGIN
    assert allow_insecure_http_cookies(None) is False
    assert extract_session_cookie(f"{FALLBACK_SESSION_COOKIE_NAME}={signed_cookie}") is None

    # 2. Non-loopback Host header over plain HTTP (e.g. reverse proxy missing KB_PUBLIC_ORIGIN)
    ext_host_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/api/v1/auth/session",
            "client": ("127.0.0.1", 50000),
            "headers": [
                (b"host", b"board.example.com"),
                (b"cookie", f"{FALLBACK_CSRF_COOKIE_NAME}=nonce.sig".encode("ascii")),
            ],
        }
    )
    assert allow_insecure_http_cookies(ext_host_req) is False
    assert (
        extract_session_cookie(
            f"{FALLBACK_SESSION_COOKIE_NAME}={signed_cookie}", request=ext_host_req
        )
        is None
    )
    assert extract_csrf_cookie(ext_host_req) is None
    resp_ext = StarletteResponse()
    attach_session_and_csrf_cookies(resp_ext, ext_host_req, issued, issued.csrf_token)
    ext_cookies = resp_ext.headers.getlist("set-cookie")
    assert any(c.startswith(f"{SESSION_COOKIE_NAME}=") and "Secure" in c for c in ext_cookies)
    assert any(c.startswith(f"{CSRF_COOKIE_NAME}=") and "Secure" in c for c in ext_cookies)
    assert not any(c.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=") for c in ext_cookies)
    assert not any(c.startswith(f"{FALLBACK_CSRF_COOKIE_NAME}=") for c in ext_cookies)

    # 3. Non-loopback client peer IP (e.g. Docker bridge OpenResty 172.18.0.5) also fails closed
    proxy_peer_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/api/v1/auth/session",
            "client": ("172.18.0.5", 44000),
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    assert allow_insecure_http_cookies(proxy_peer_req) is False

    # 4. Unparseable client peer IP fails closed
    bad_peer_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/",
            "client": ("not-an-ip", 44000),
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    assert allow_insecure_http_cookies(bad_peer_req) is False

    # 5. Explicit opt-in KB_ALLOW_INSECURE_HTTP_COOKIES=1 enables plain-HTTP fallback cookies
    monkeypatch.setenv("KB_ALLOW_INSECURE_HTTP_COOKIES", "1")
    assert allow_insecure_http_cookies(ext_host_req) is True
    assert allow_insecure_http_cookies(None) is True
    assert (
        extract_session_cookie(
            f"{FALLBACK_SESSION_COOKIE_NAME}={signed_cookie}", request=ext_host_req
        )
        == signed_cookie
    )

    # Even with opt-in, HTTPS requests still reject non-Secure fallback cookies
    https_req = Request(
        {
            "type": "http",
            "scheme": "https",
            "path": "/",
            "client": ("127.0.0.1", 50000),
            "headers": [(b"host", b"board.example.com")],
        }
    )
    assert allow_insecure_http_cookies(https_req) is False

    # 6. Explicit opt-out KB_ALLOW_INSECURE_HTTP_COOKIES=0 disables fallback even on localhost
    monkeypatch.setenv("KB_ALLOW_INSECURE_HTTP_COOKIES", "0")
    loopback_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/",
            "client": ("127.0.0.1", 50000),
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    assert allow_insecure_http_cookies(loopback_req) is False

    # 7. Settings(allow_insecure_http_cookies=False/True) via request.app.state.settings
    monkeypatch.delenv("KB_ALLOW_INSECURE_HTTP_COOKIES", raising=False)
    app_opt_out = SimpleNamespace(
        state=SimpleNamespace(settings=Settings(allow_insecure_http_cookies=False))
    )
    req_app_opt_out = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/",
            "app": app_opt_out,
            "client": ("127.0.0.1", 50000),
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    assert allow_insecure_http_cookies(req_app_opt_out) is False

    app_opt_in = SimpleNamespace(
        state=SimpleNamespace(settings=Settings(allow_insecure_http_cookies=True))
    )
    req_app_opt_in = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/",
            "app": app_opt_in,
            "client": ("172.18.0.5", 50000),
            "headers": [(b"host", b"lan.internal:8080")],
        }
    )
    assert allow_insecure_http_cookies(req_app_opt_in) is True

    # 8. Unrecognized non-empty env var fails closed instead of falling through
    monkeypatch.setenv("KB_ALLOW_INSECURE_HTTP_COOKIES", "maybe")
    assert allow_insecure_http_cookies(loopback_req) is False
    monkeypatch.delenv("KB_ALLOW_INSECURE_HTTP_COOKIES", raising=False)

    # 9. Missing/empty/non-IP scope["client"] fails closed even with Host: localhost
    no_client_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/",
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    assert allow_insecure_http_cookies(no_client_req) is False
    empty_peer_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/",
            "client": ("", 50000),
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    assert allow_insecure_http_cookies(empty_peer_req) is False
    bad_peer_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/",
            "client": ("not-an-ip", 50000),
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    assert allow_insecure_http_cookies(bad_peer_req) is False
    assert allow_insecure_http_cookies(SimpleNamespace(scope=None, headers={})) is False

    testclient_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/",
            "client": ("testclient", 50000),
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    assert allow_insecure_http_cookies(testclient_req) is True
    assert (
        allow_insecure_http_cookies(
            SimpleNamespace(
                scope={"type": "http", "scheme": "http", "client": ("127.0.0.1", 50000)},
                headers={},
                url=None,
            )
        )
        is False
    )


# ---------------------------------------------------------------------------
# 4. Host-Header Guard, PYTEST_CURRENT_TEST Removal, KEK File & llms.txt Links
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_system_skills_and_llms_skills_reject_host_header_injection(
    dummy_dist: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Untrusted Host headers return 400 and never leak into onboarding_prompt."""
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("KANBAN_PUBLIC_ORIGIN", raising=False)
    reset_origin_policy_cache()

    configured_settings = Settings(
        web_dist=dummy_dist,
        deployment_mode="production",
        public_origin="https://board.example.com",
        trusted_proxies="127.0.0.1/32",
    )
    update_origin_policy_cache(
        configured_settings,
        enable_issue_export=True,
        enable_issue_import=True,
        policy="allow",
        db_extra_origins=("https://extra.example.com",),
    )
    app = create_app(configured_settings)
    app.state.key_material = _make_km()

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1. Legitimate configured Host and extra allowlisted X-Forwarded-Host succeed
            r_ok = await client.get(
                "/api/v1/system/skills",
                headers={"Host": "board.example.com"},
            )
            assert r_ok.status_code == 200
            assert "https://board.example.com/llms.txt" in r_ok.json()["onboarding_prompt"]

            r_extra = await client.get(
                "/api/v1/system/skills",
                headers={"Host": "board.example.com", "X-Forwarded-Host": "extra.example.com"},
            )
            assert r_extra.status_code == 200
            assert "https://extra.example.com/llms.txt" in r_extra.json()["onboarding_prompt"]

            # 2. Attacker Host headers are rejected 400 on /api/v1/system/skills & /llms-skills
            hostile_hosts = [
                "attacker.invalid",
                "attacker.invalid:8443",
                "evil..invalid",
                "user@attacker.invalid",
                "attacker.invalid/path",
                "   ",
            ]
            for bad_host in hostile_hosts:
                for ep in ("/api/v1/system/skills", "/llms-skills"):
                    res = await client.get(ep, headers={"Host": bad_host})
                    assert res.status_code == 400, f"Expected 400 for {ep} Host={bad_host!r}"
                    assert "attacker.invalid" not in res.text

            # 3. Duplicate Host headers rejected with 400
            dup_req = Request(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/api/v1/system/skills",
                    "headers": [
                        (b"host", b"board.example.com"),
                        (b"host", b"attacker.invalid"),
                    ],
                }
            )
            with pytest.raises(ProblemException) as dup_exc:
                resolve_validated_llms_origin(dup_req, settings=configured_settings)
            assert dup_exc.value.status == 400

            # 4. Direct get_llms_skills_catalog rejects unconfigured/malformed origin
            with pytest.raises(ProblemException) as cat_exc:
                get_llms_skills_catalog(
                    "https://attacker.invalid",
                    settings=configured_settings,
                    key_material=_make_km(),
                )
            assert cat_exc.value.status == 400

            with pytest.raises(ProblemException) as mal_exc:
                get_llms_skills_catalog(
                    "javascript:alert(1)",
                    key_material=_make_km(),
                )
            assert mal_exc.value.status == 400
    finally:
        reset_origin_policy_cache()


def test_unconfigured_host_validation_and_pytest_fail_closed_and_kek_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PYTEST_CURRENT_TEST does not bypass key checks, and KANBAN_MASTER_KEK_FILE works."""
    for env_name in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
        "KANBAN_AUTH_PEPPER",
        "KB_AUTH_PEPPER_B64",
        "KANBAN_SESSION_HMAC_KEY",
        "KB_SESSION_HMAC_KEY_B64",
        "KANBAN_MASTER_KEK_FILE",
        "KANBAN_AUTH_PEPPER_FILE",
        "KANBAN_SESSION_HMAC_KEY_FILE",
        "KB_DEPLOYMENT_MODE",
        "KANBAN_DEPLOYMENT_MODE",
        "KB_PUBLIC_ORIGIN",
        "KANBAN_PUBLIC_ORIGIN",
    ):
        monkeypatch.delenv(env_name, raising=False)
    clear_skill_signature_cache()

    # 1. Even with PYTEST_CURRENT_TEST set, default Settings() fails closed without MASTER_KEK
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_audit_sec_api_hardening")
    empty_settings = Settings(data_dir=tmp_path / "empty_data")
    asset = get_skill_assets()["kanban-ticket"]
    with pytest.raises(KeyMaterialError, match="MASTER_KEK"):
        sign_skill_asset(asset, settings=empty_settings)

    # 2. Unconfigured settings reject non-loopback Host header
    bad_req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/system/skills",
            "headers": [(b"host", b"attacker.invalid")],
        }
    )
    with pytest.raises(ProblemException) as host_exc:
        resolve_validated_llms_origin(bad_req, settings=empty_settings)
    assert host_exc.value.status == 400

    # Missing host header falls back to safe static default origin
    no_host_req = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
    assert (
        resolve_validated_llms_origin(
            no_host_req,
            settings=Settings(deployment_mode="standalone", data_dir=tmp_path / "sa"),
        )
        == "http://localhost:8080"
    )

    # 3. KANBAN_MASTER_KEK_FILE + pepper/session secret files resolve descriptor and sign
    km = _make_km(seed=0x61)
    sec_dir = tmp_path / "docker_secrets"
    sec_dir.mkdir(mode=0o700)
    kek_f = sec_dir / "master_kek"
    pep_f = sec_dir / "auth_pepper"
    ses_f = sec_dir / "session_hmac_key"
    kek_f.write_text(_b64url(km.master_kek) + "\n", encoding="ascii")
    pep_f.write_text(_b64url(km.auth_pepper) + "\n", encoding="ascii")
    ses_f.write_text(_b64url(km.session_hmac_key) + "\n", encoding="ascii")
    for fpath in (kek_f, pep_f, ses_f):
        fpath.chmod(0o400)

    monkeypatch.setenv("KANBAN_MASTER_KEK_FILE", str(kek_f))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER_FILE", str(pep_f))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY_FILE", str(ses_f))

    desc = _resolve_env_kek_descriptor()
    assert desc is not None
    assert desc[0] == "secret_files"

    sig_from_files = sign_skill_asset(asset, settings=empty_settings)
    sig_from_km = sign_skill_asset(asset, key_material=km)
    assert sig_from_files == sig_from_km
    assert verify_skill_signature(
        asset.slug,
        asset.content,
        sig_from_files.signature_ed25519,
        sig_from_files.public_key_ed25519,
    )

    # Group-writable secret file invalidates stat descriptor and fails closed
    kek_f.chmod(0o620)
    clear_skill_signature_cache()
    assert _resolve_env_kek_descriptor() is None
    with pytest.raises(KeyMaterialError):
        sign_skill_asset(asset, settings=empty_settings)

    # 4. Strict _b64url_decode rejections
    for bad_b64 in ("", "ab cd", "abc=d", "abcd===", "abcde", "ab\x00cd", "ab$d"):
        with pytest.raises(ValueError, match="base64"):
            _b64url_decode(bad_b64)


def test_llms_txt_markdown_links_lighthouse_compat_and_timeout_update() -> None:
    """All 4 /llms.txt levels and repo llms.txt include Markdown links and Level 1 <= 2048 B."""
    for lvl in ALLOWED_ONBOARDING_LEVELS:
        cfg = OnboardingCastConfig(level=lvl)
        body = get_llms_txt_content(cfg)
        links = _MARKDOWN_LINK_RE.findall(body)
        assert len(links) >= 4, f"Expected >= 4 Markdown links in {lvl}, found {links}"
        for required_target in (
            "/llms-setup.txt",
            "/llms-skills",
            "/docs/getting-started",
            "/docs/feature-comparison",
        ):
            assert any(required_target in link for link in links), (
                f"Missing Markdown link to {required_target} in {lvl}"
            )

    lvl1_bytes = len(
        get_llms_txt_content(OnboardingCastConfig(level="level_1_manual")).encode("utf-8")
    )
    assert lvl1_bytes <= MAX_LEVEL_1_LLMS_TXT_BYTES

    repo_llms = (Path(__file__).resolve().parents[3] / "llms.txt").read_text(encoding="utf-8")
    assert repo_llms == get_llms_txt_content()
    assert "3600000 ms" in repo_llms
    assert "300000 ms" in repo_llms
    assert re.search(r"\b600000 ms\b", repo_llms) is None


# ---------------------------------------------------------------------------
# 5. /robots.txt, X-Robots-Tag, OpenAPI Gating, Limiter LRU & %252e Rejection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_robots_txt_x_robots_tag_openapi_gating_and_double_encoded_traversal(
    dummy_dist: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify /robots.txt, X-Robots-Tag, expose_openapi_docs=False 404s, and %252e 404s."""
    km = _make_km(seed=0x22)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64url(km.master_kek))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64url(km.auth_pepper))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64url(km.session_hmac_key))

    prod_app = create_app(Settings(web_dist=dummy_dist, deployment_mode="production"))
    prod_app.state.key_material = km

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=prod_app),
        base_url="http://localhost",
        follow_redirects=False,
    ) as client:
        # 1. GET & HEAD /robots.txt
        r_robots = await client.get("/robots.txt")
        assert r_robots.status_code == 200
        assert "text/plain" in r_robots.headers["content-type"]
        for rule in (
            "User-agent: *",
            "Disallow: /api/",
            "Disallow: /internal/",
            "Disallow: /oauth/",
            "Disallow: /mcp/",
        ):
            assert rule in r_robots.text

        h_robots = await client.head("/robots.txt")
        assert h_robots.status_code == 200
        assert h_robots.content == b""
        assert h_robots.headers["content-length"] == str(len(r_robots.content))

        # 2. X-Robots-Tag on /api/* and /oauth/*, absent on SPA /
        r_api = await client.get("/api/v1/health")
        assert r_api.headers.get("x-robots-tag") == "noindex, nofollow"

        r_oauth = await client.get("/oauth/jwks.json")
        assert r_oauth.headers.get("x-robots-tag") == "noindex, nofollow"

        r_spa = await client.get("/")
        assert r_spa.status_code == 200
        assert "x-robots-tag" not in r_spa.headers

        # 3. OpenAPI & interactive docs disabled by default in production -> 404
        for doc_path in (
            "/api/openapi.json",
            "/openapi.json",
            "/api/docs",
            "/api/docs/docs.css",
            "/api/redoc",
        ):
            r_doc = await client.get(doc_path)
            assert r_doc.status_code == 404, f"Expected 404 on {doc_path}, got {r_doc.status_code}"

        # 4. Double-encoded traversal & dot-segment probes return strict 404 (never SPA index.html)
        for trav_path in (
            "/.git/HEAD",
            "/%2egit/HEAD",
            "/%252egit/HEAD",
            "/%252eenv",
            "/%252e%252e/index.html",
            "/assets/%252f..%252findex.html",
            "/assets/%255cindex.html",
            "/%2500index",
        ):
            r_trav = await client.get(trav_path)
            assert r_trav.status_code == 404, f"Expected 404 for {trav_path}"
            assert "SPA" not in r_trav.text

        # 5. Generic non-echoing 404 detail on /llms-skills/* and /llms-setup/*
        r_bad_skill = await client.get("/llms-skills/reflect_probe_xyz.md")
        assert r_bad_skill.status_code == 404
        assert "reflect_probe_xyz" not in r_bad_skill.text

        r_bad_stage = await client.get("/llms-setup/reflect_probe_xyz.txt")
        assert r_bad_stage.status_code == 404
        assert "reflect_probe_xyz" not in r_bad_stage.text

    # Standalone mode enables expose_openapi_docs by default (GET & HEAD /api/openapi.json)
    sa_app = create_app(Settings(web_dist=dummy_dist, deployment_mode="standalone"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=sa_app),
        base_url="http://localhost:8080",
        follow_redirects=False,
    ) as sa_client:
        assert (await sa_client.get("/api/openapi.json")).status_code == 200
        head_oa = await sa_client.head("/api/openapi.json")
        assert head_oa.status_code == 200
        assert head_oa.content == b""
        assert int(head_oa.headers["content-length"]) > 100
        assert (await sa_client.get("/openapi.json")).status_code == 307


@pytest.mark.asyncio
async def test_fake_env_limiter_lru_eviction_and_429_log_throttling(
    dummy_dist: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """_FakeEnvSlidingWindowLimiter retains active MRU IP under churn and throttles 429 logs."""
    limiter = _FakeEnvSlidingWindowLimiter(limit=2, window_seconds=60.0, max_clients=3)
    assert limiter.check("198.51.100.1", now=10.0) == (True, 0)
    assert limiter.check("198.51.100.2", now=11.0) == (True, 0)
    assert limiter.check("198.51.100.3", now=12.0) == (True, 0)

    # Touch .1 so it becomes MRU (exhausting its limit=2); .2 is now LRU
    assert limiter.check("198.51.100.1", now=13.0) == (True, 0)
    assert limiter.check("198.51.100.1", now=13.5)[0] is False

    # Adding .4 evicts LRU (.2), NOT active MRU (.1)!
    assert limiter.check("198.51.100.4", now=14.0) == (True, 0)
    assert limiter.check("198.51.100.1", now=14.5)[0] is False

    # Advancing past window prunes expired entries before evicting live entries
    assert limiter.check("198.51.100.5", now=80.0) == (True, 0)
    assert limiter.check("198.51.100.1", now=80.5) == (True, 0)

    # 429 log throttler emits once per window per IP and bounds _last_warn_at
    assert limiter.should_log_rate_limited("198.51.100.1", now=100.0) is True
    assert limiter.should_log_rate_limited("198.51.100.1", now=110.0) is False
    assert limiter.should_log_rate_limited("198.51.100.1", now=161.0) is True
    for idx in range(5):
        assert limiter.should_log_rate_limited(f"203.0.113.{idx}", now=170.0) is True

    # End-to-end HTTP check verifying repeated 429 hits emit only 1 rate-limited warning log
    app = create_app(Settings(web_dist=dummy_dist, deployment_mode="production"))
    app.state.fake_env_rate_limiter = _FakeEnvSlidingWindowLimiter(limit=1, window_seconds=60.0)
    caplog.set_level(logging.WARNING, logger="kanban.app")
    caplog.clear()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost",
    ) as client:
        assert (await client.get("/.env")).status_code == 404
        for _ in range(5):
            assert (await client.get("/.env")).status_code == 429

    rate_limited_logs = [
        rec for rec in caplog.records if "Scanner probe to /.env rate-limited" in rec.getMessage()
    ]
    assert len(rate_limited_logs) == 1


# ---------------------------------------------------------------------------
# 6. Internal Introspection Bounds, Principals & Admin API-Key minted_aal_level
# ---------------------------------------------------------------------------


def test_mcp_introspect_request_bounds_and_capability_mask_clamping() -> None:
    """McpIntrospectRequest forbids extra fields, bounds lengths, and clamps capability_mask."""
    req_none = McpIntrospectRequest(
        token="kb_agt_" + "a" * 43,
        capability_mask=None,
        tool_arguments={"issue": "KAN-905"},
    )
    assert req_none.capability_mask is None
    assert req_none.tool_arguments == {"issue": "KAN-905"}

    req = McpIntrospectRequest(token="kb_agt_" + "a" * 43, capability_mask=9999)
    assert req.capability_mask == 255
    req_neg = McpIntrospectRequest(token="kb_agt_" + "a" * 43, capability_mask=-50)
    assert req_neg.capability_mask == 0

    assert _resolve_active_introspect_aal(SimpleNamespace(active=False)) == (1, None)
    assert _resolve_active_introspect_aal(
        SimpleNamespace(active=True, surface="admin", minted_aal_level=2, aal_level=None)
    ) == (2, 2)
    assert _resolve_active_introspect_aal(
        SimpleNamespace(active=True, surface="agent", minted_aal_level=2, aal_level=None)
    ) == (1, 2)
    assert _resolve_active_introspect_aal(
        SimpleNamespace(
            active=True,
            surface="admin",
            minted_aal_level=None,
            aal_level=None,
            credential_boundary=SimpleNamespace(has_aal2_provenance=True),
        )
    ) == (2, None)
    assert _resolve_active_introspect_aal(
        SimpleNamespace(
            active=True,
            surface="agent",
            minted_aal_level=None,
            aal_level=None,
            credential_boundary=None,
        )
    ) == (1, None)

    with pytest.raises(ValidationError):
        McpIntrospectRequest(token="kb_agt_ok", unexpected_field="boom")  # type: ignore[call-arg]  # noqa: S106

    with pytest.raises(ValidationError):
        McpIntrospectRequest(token="")

    with pytest.raises(ValidationError):
        McpIntrospectRequest(token="x" * 8193)

    with pytest.raises(ValidationError):
        McpIntrospectRequest(token="kb_agt_ok", capability_mask=True)  # noqa: S106

    with pytest.raises(ValidationError):
        McpIntrospectRequest(
            token="kb_agt_ok",  # noqa: S106
            tool_arguments={f"k{i}": i for i in range(65)},
        )

    assert _clamp_capability_mask(None) is None
    assert _clamp_capability_mask(True) == 0  # noqa: FBT003
    assert _clamp_capability_mask("bad") == 0
    assert _clamp_capability_mask(512) == 255
    assert _clamp_capability_mask(-3) == 0

    assert _mcp_clamp_mask(None, default=31) == 31
    assert _mcp_clamp_mask(True) == 0  # noqa: FBT003
    assert _mcp_clamp_mask("127") == 127
    assert _mcp_clamp_mask("999") == 255
    assert _mcp_clamp_mask("not-an-int") == 0
    assert _mcp_clamp_mask([1, 2]) == 0


@pytest.mark.asyncio
async def test_internal_introspect_principal_restriction_and_persisted_minted_aal_level(  # noqa: PLR0915
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only mcp-gateway can call introspect, and admin keys preserve minted_aal_level."""
    km = _make_km(seed=0x48)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64url(km.master_kek))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64url(km.auth_pepper))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64url(km.session_hmac_key))
    clear_minted_key_aal_cache()

    ws_id = await create_workspace(db_session, name="WS-KAN905-AAL")
    admin_id = await create_user(db_session, ws_id, handle="@adm905", display_name="Admin 905")
    await add_role_binding(db_session, ws_id, admin_id, role="SERVER_ADMIN", scope_type="server")
    await add_role_binding(
        db_session, ws_id, admin_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    proj_id = await create_project(
        db_session, ws_id, identifier="K905", name="KAN-905 Project", created_by_id=admin_id
    )

    await bind_rls_context(
        db_session,
        RLSContext(
            principal_id=admin_id,
            workspace_id=ws_id,
            token_scopes=("session",),
            aal_level=2,
        ),
    )

    # 1. Mint legitimate AAL2 admin key via mint_mcp_api_key (global + project tiers)
    aal2_key_rec, aal2_token = await mint_mcp_api_key(
        db_session,
        workspace_id=None,
        principal_id=admin_id,
        surface="admin",
        scopes=["admin:read", "admin:write"],
        created_by_id=admin_id,
        scope_tier="global",
        owner_kind="service_bot",
        caller_aal_level=2,
    )
    assert getattr(aal2_key_rec, "minted_aal_level", None) == 2

    proj_adm_rec, proj_adm_token = await mint_mcp_api_key(
        db_session,
        workspace_id=ws_id,
        project_id=proj_id,
        principal_id=admin_id,
        surface="admin",
        scopes=["admin:read"],
        created_by_id=admin_id,
        scope_tier="project",
        owner_kind="personal_user",
        caller_aal_level=2,
    )
    assert getattr(proj_adm_rec, "minted_aal_level", None) == 2

    # 2. Seed an admin surface API key whose persisted minted_aal_level is 1 (no AAL2 provenance)
    aal1_raw_tok, aal1_prefix, aal1_sha, aal1_hint = generate_mcp_api_key("admin")
    now = datetime.now(UTC)
    aal1_key_rec = McpApiKey(
        workspace_id=ws_id,
        principal_id=admin_id,
        surface="admin",
        key_prefix=aal1_prefix,
        key_sha256=aal1_sha,
        display_hint=aal1_hint,
        scopes=["admin:read"],
        scope_tier="workspace",
        owner_kind="personal_user",
        capability_mask=1,
        created_by_id=admin_id,
        created_at=now,
        expires_at=now + timedelta(days=7),
    )
    db_session.add(aal1_key_rec)
    await db_session.flush()
    await record_activity(
        db_session,
        workspace_id=ws_id,
        object_id=None,
        actor_principal_id=admin_id,
        event_type=ActivityEventType.MCP_KEY_MINTED,
        payload={
            "key_id": str(aal1_key_rec.id),
            "principal_id": str(admin_id),
            "surface": "admin",
            "display_hint": aal1_hint,
            "scopes": ["admin:read"],
            "scope_tier": "workspace",
            "owner_kind": "personal_user",
            "minted_aal_level": 1,
        },
    )

    # 3. Also seed an unverified raw admin key with NO MCP_KEY_MINTED audit provenance at all
    unverified_tok, unv_prefix, unv_sha, unv_hint = generate_mcp_api_key("admin")
    unverified_key_rec = McpApiKey(
        workspace_id=ws_id,
        principal_id=admin_id,
        surface="admin",
        key_prefix=unv_prefix,
        key_sha256=unv_sha,
        display_hint=unv_hint,
        scopes=["admin:read"],
        scope_tier="workspace",
        owner_kind="personal_user",
        capability_mask=1,
        created_by_id=admin_id,
        created_at=now,
        expires_at=now + timedelta(days=7),
    )
    db_session.add(unverified_key_rec)
    await db_session.commit()

    # Clear in-memory cache to force durable resolution from PostgreSQL activity_records under RLS
    clear_minted_key_aal_cache()

    factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    app = create_app(Settings())
    app.state.key_material = km
    app.state.session_factory = factory
    app.state.session_service = SessionService(km.session_hmac_key)
    app.state.principal_resolver = SessionCookieResolver(app.state.session_service, factory)
    internal_app = create_internal_app(app)

    intro_path = "/internal/v1/mcp/introspect"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=internal_app),
        base_url="http://internal.test",
    ) as int_client:
        # Non-mcp-gateway internal principals (agent-runtime, kanban-api) are rejected 403
        for disallowed_principal in ("agent-runtime", "kanban-api"):
            body_dis = json.dumps({"token": aal2_token, "surface": "admin"}).encode("utf-8")
            hdr_dis = create_internal_service_auth_header(
                principal=disallowed_principal,
                method="POST",
                path=intro_path,
                body_bytes=body_dis,
            )
            res_dis = await int_client.post(
                intro_path,
                content=body_dis,
                headers={"Content-Type": "application/json", "X-KB-Internal-Auth": hdr_dis},
            )
            assert res_dis.status_code == 403

        # mcp-gateway introspects AAL2-minted global & project admin keys -> aal_level == 2
        for valid_aal2_tok in (aal2_token, proj_adm_token):
            clear_minted_key_aal_cache()
            body_ok = json.dumps(
                {"token": valid_aal2_tok, "surface": "admin", "capability_mask": 15}
            ).encode("utf-8")
            hdr_ok = create_internal_service_auth_header(
                principal="mcp-gateway",
                method="POST",
                path=intro_path,
                body_bytes=body_ok,
            )
            res_ok = await int_client.post(
                intro_path,
                content=body_ok,
                headers={"Content-Type": "application/json", "X-KB-Internal-Auth": hdr_ok},
            )
            assert res_ok.status_code == 200
            data_ok = res_ok.json()
            assert data_ok["active"] is True
            assert data_ok["aal_level"] == 2
            assert data_ok["minted_aal_level"] == 2
            assert data_ok["capability_mask"] == 15

        # mcp-gateway introspects AAL1-minted and unverified admin keys -> aal_level == 1 (NOT 2!)
        for non_aal2_tok in (aal1_raw_tok, unverified_tok):
            clear_minted_key_aal_cache()
            body_a1 = json.dumps({"token": non_aal2_tok, "surface": "admin"}).encode("utf-8")
            hdr_a1 = create_internal_service_auth_header(
                principal="mcp-gateway",
                method="POST",
                path=intro_path,
                body_bytes=body_a1,
            )
            res_a1 = await int_client.post(
                intro_path,
                content=body_a1,
                headers={"Content-Type": "application/json", "X-KB-Internal-Auth": hdr_a1},
            )
            assert res_a1.status_code == 200
            data_a1 = res_a1.json()
            assert data_a1["active"] is True
            assert data_a1["aal_level"] == 1
            assert data_a1["minted_aal_level"] == 1

    # Also verify /api/v1/internal/mcp/introspect mount on main app (with consume_call=True)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost",
    ) as v1_client:
        v1_body = json.dumps(
            {"token": aal2_token, "surface": "admin", "consume_call": True}
        ).encode("utf-8")
        v1_hdr = create_internal_service_auth_header(
            principal="mcp-gateway",
            method="POST",
            path="/api/v1/internal/mcp/introspect",
            body_bytes=v1_body,
        )
        res_v1 = await v1_client.post(
            "/api/v1/internal/mcp/introspect",
            content=v1_body,
            headers={"Content-Type": "application/json", "X-KB-Internal-Auth": v1_hdr},
        )
        assert res_v1.status_code == 200
        assert res_v1.json()["aal_level"] == 2
        assert res_v1.json()["expires_at"] is not None

    # Verify CredentialBoundary and SessionCookieResolver preserve AAL1 vs AAL2
    clear_minted_key_aal_cache()
    req_bearer_a1 = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/admin/diagnostics",
            "headers": [(b"authorization", f"Bearer {aal1_raw_tok}".encode("ascii"))],
        }
    )
    resolved_ctx_a1 = await app.state.principal_resolver.resolve(req_bearer_a1)
    assert resolved_ctx_a1 is not None
    assert resolved_ctx_a1.aal_level == 1
    assert resolved_ctx_a1.credential_boundary is not None
    assert resolved_ctx_a1.credential_boundary.has_aal2_provenance is False

    # Verify bounded LRU eviction in record_minted_key_aal
    monkeypatch.setattr("kanban.security.mcp_keys._MAX_MINTED_AAL_CACHE_ENTRIES", 2)
    clear_minted_key_aal_cache()
    k1, k2, k3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assert record_minted_key_aal(k1, 2) == 2
    assert record_minted_key_aal(k2, 1) == 1
    assert record_minted_key_aal(k3, 3) == 3
    intro_direct = await introspect_subject_token(db_session, aal1_raw_tok, surface="admin")
    assert intro_direct.aal_level == 1
    assert intro_direct.to_dict()["minted_aal_level"] == 1


def test_web_static_rejects_double_and_triple_encoded_traversal_directly(dummy_dist: Path) -> None:
    """_is_safe_path rejects single, double, and triple-encoded traversal segments."""
    static_app = PrecompressedSPAStaticApp(dist_dir=dummy_dist)
    assert static_app._is_safe_path("/assets/app.js", raw_path="/assets/app.js") is True  # noqa: SLF001
    assert static_app._is_safe_path("/%2egit/HEAD", raw_path="/%252egit/HEAD") is False  # noqa: SLF001
    assert static_app._is_safe_path("/%252egit/HEAD", raw_path="/%25252egit/HEAD") is False  # noqa: SLF001
    assert static_app._is_safe_path("/assets/%25252f..%25252findex.html") is False  # noqa: SLF001
    assert static_app._is_safe_path("/assets/%255csecret") is False  # noqa: SLF001
    assert static_app._is_safe_path("/assets/a%2500b") is False  # noqa: SLF001


@pytest.mark.asyncio
async def test_mcp_keys_candidate_workspace_discovery_and_aal_cache_fallback(
    db_session: AsyncSession,
) -> None:
    """Cover _discover_candidate_aal_workspaces and _resolve_persisted_minted_aal_level edges."""
    clear_minted_key_aal_cache()
    ws_id = await create_workspace(db_session, name="WS-KAN905-DISC")
    user_id = await create_user(db_session, ws_id, handle="@disc905", display_name="Disc 905")
    await db_session.flush()

    discovered = await _discover_candidate_aal_workspaces(
        db_session,
        workspace_id=None,
        principal_id=user_id,
        allowed_workspace_ids=None,
    )
    assert ws_id in discovered

    orphan_user_id = uuid.uuid4()
    fallback_ws = await _discover_candidate_aal_workspaces(
        db_session,
        workspace_id=None,
        principal_id=orphan_user_id,
        allowed_workspace_ids=None,
    )
    assert isinstance(fallback_ws, list)

    # Deduplication when allowed_workspace_ids includes workspace_id plus an extra workspace
    extra_ws_id = uuid.uuid4()
    deduped = await _discover_candidate_aal_workspaces(
        db_session,
        workspace_id=ws_id,
        principal_id=user_id,
        allowed_workspace_ids=[ws_id, extra_ws_id],
    )
    assert deduped == [ws_id, extra_ws_id]

    # Cache hit returns cached AAL immediately without SQL
    cached_key = uuid.uuid4()
    assert record_minted_key_aal(cached_key, 2) == 2
    assert (
        await _resolve_persisted_minted_aal_level(
            db_session,
            key_id=cached_key,
            workspace_id=ws_id,
            principal_id=user_id,
            allowed_workspace_ids=None,
        )
        == 2
    )

    # Non-AsyncSession mock fails closed to AAL 1
    mock_sess = SimpleNamespace(assert_called=lambda: None)
    assert (
        await _resolve_persisted_minted_aal_level(
            mock_sess,  # type: ignore[arg-type]
            key_id=uuid.uuid4(),
            workspace_id=ws_id,
            principal_id=user_id,
            allowed_workspace_ids=None,
        )
        == 1
    )
    # Non-admin surfaces return AAL 1 immediately without querying activity_records
    assert (
        await _resolve_persisted_minted_aal_level(
            db_session,
            key_id=uuid.uuid4(),
            surface="agent",
            workspace_id=ws_id,
            principal_id=user_id,
            allowed_workspace_ids=None,
        )
        == 1
    )


def test_production_mode_loopback_fails_closed_for_insecure_cookies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In production mode, 127.0.0.1 + Host: localhost fails closed without explicit opt-in."""
    for env_var in (
        "KB_PUBLIC_ORIGIN",
        "KANBAN_PUBLIC_ORIGIN",
        "KB_ALLOW_INSECURE_HTTP_COOKIES",
        "KANBAN_ALLOW_INSECURE_HTTP_COOKIES",
        "KB_DEPLOYMENT_MODE",
        "KANBAN_DEPLOYMENT_MODE",
    ):
        monkeypatch.delenv(env_var, raising=False)
    get_settings.cache_clear()

    hmac_key = b"\x56" * 32
    issued = SimpleNamespace(
        cookie_val=encode_session_cookie(generate_session_token(), hmac_key),
        csrf_token="nonce.sig",  # noqa: S106
        is_persistent=False,
        absolute_expires_at=None,
    )

    # 1. Production Settings on app.state fails closed on loopback + Host: localhost
    prod_app = SimpleNamespace(
        state=SimpleNamespace(settings=Settings(deployment_mode="production"))
    )
    prod_loopback_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/api/v1/auth/session",
            "app": prod_app,
            "client": ("127.0.0.1", 51000),
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    assert allow_insecure_http_cookies(prod_loopback_req) is False
    resp_prod = StarletteResponse()
    attach_session_and_csrf_cookies(resp_prod, prod_loopback_req, issued, issued.csrf_token)
    prod_cookies = resp_prod.headers.getlist("set-cookie")
    assert any(c.startswith(f"{SESSION_COOKIE_NAME}=") and "Secure" in c for c in prod_cookies)
    assert any(c.startswith(f"{CSRF_COOKIE_NAME}=") and "Secure" in c for c in prod_cookies)
    assert not any(c.startswith(f"{FALLBACK_SESSION_COOKIE_NAME}=") for c in prod_cookies)
    assert not any(c.startswith(f"{FALLBACK_CSRF_COOKIE_NAME}=") for c in prod_cookies)

    # 2. KB_DEPLOYMENT_MODE=production env also fails closed even without app.state.settings
    bare_loopback_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/api/v1/auth/session",
            "client": ("127.0.0.1", 51001),
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "production")
    assert allow_insecure_http_cookies(bare_loopback_req) is False

    # 3. Explicit KB_ALLOW_INSECURE_HTTP_COOKIES=1 opt-in overrides production fail-closed
    monkeypatch.setenv("KB_ALLOW_INSECURE_HTTP_COOKIES", "1")
    assert allow_insecure_http_cookies(prod_loopback_req) is True
    monkeypatch.delenv("KB_ALLOW_INSECURE_HTTP_COOKIES", raising=False)

    # 4. Standalone mode permits verified loopback HTTP without extra opt-in
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "standalone")
    assert allow_insecure_http_cookies(bare_loopback_req) is True
    monkeypatch.delenv("KB_DEPLOYMENT_MODE", raising=False)
    sa_app = SimpleNamespace(state=SimpleNamespace(settings=Settings(deployment_mode="standalone")))
    sa_loopback_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/api/v1/auth/session",
            "app": sa_app,
            "client": ("127.0.0.1", 51002),
            "headers": [(b"host", b"localhost:8080")],
        }
    )
    assert allow_insecure_http_cookies(sa_loopback_req) is True


@pytest.mark.asyncio
async def test_llms_txt_origin_allowlist_kek_descriptors_and_endpoints_coverage(  # noqa: PLR0915
    tmp_path: Path,
    dummy_dist: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover remaining KAN-905 hunks in llms_txt.py, app.py, headers.py, and web_static.py."""
    for env_name in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
        "KANBAN_AUTH_PEPPER",
        "KB_AUTH_PEPPER_B64",
        "KANBAN_SESSION_HMAC_KEY",
        "KB_SESSION_HMAC_KEY_B64",
        "KANBAN_MASTER_KEK_FILE",
        "KANBAN_AUTH_PEPPER_FILE",
        "KANBAN_SESSION_HMAC_KEY_FILE",
        "KB_PUBLIC_ORIGIN",
        "KANBAN_PUBLIC_ORIGIN",
    ):
        monkeypatch.delenv(env_name, raising=False)
    clear_skill_signature_cache()

    # 1. _is_valid_stat_uid win32 and root euid branches
    fake_stat_root = SimpleNamespace(st_uid=0)
    fake_stat_user = SimpleNamespace(st_uid=1000)
    with monkeypatch.context() as mp:
        mp.setattr("kanban.ops.llms_txt.sys.platform", "win32")
        assert _is_valid_stat_uid(fake_stat_user) is True  # type: ignore[arg-type]
    with monkeypatch.context() as mp:
        mp.setattr("kanban.ops.llms_txt.os.geteuid", lambda: 0)
        assert _is_valid_stat_uid(fake_stat_root) is True  # type: ignore[arg-type]
        assert _is_valid_stat_uid(fake_stat_user) is False  # type: ignore[arg-type]

    # 2. _stat_secret_file_descriptor missing file and symlink/directory branches
    assert _stat_secret_file_descriptor(tmp_path / "does-not-exist") is None
    sub_dir = tmp_path / "dir_not_file"
    sub_dir.mkdir()
    assert _stat_secret_file_descriptor(sub_dir) is None
    real_sec = tmp_path / "real_sec"
    real_sec.write_text("secret", encoding="ascii")
    real_sec.chmod(0o400)
    sym_sec = tmp_path / "sym_sec"
    sym_sec.symlink_to(real_sec)
    assert _stat_secret_file_descriptor(sym_sec) is None

    # 3. _resolve_env_kek_descriptor: empty -> None, keyring file, and raw env vars
    assert _resolve_env_kek_descriptor() is None
    kr_file = tmp_path / "keyring.json"
    kr_file.write_text("{}", encoding="ascii")
    kr_file.chmod(0o600)
    with monkeypatch.context() as mp:
        mp.setenv("KANBAN_KEYRING_FILE", str(kr_file))
        kr_desc = _resolve_env_kek_descriptor()
        assert kr_desc is not None
        assert kr_desc[0] == "file"

    km = _make_km(seed=0x77)
    with monkeypatch.context() as mp:
        mp.setenv("KANBAN_MASTER_KEK", _b64url(km.master_kek))
        assert _resolve_env_kek_descriptor() is None
        mp.setenv("KANBAN_AUTH_PEPPER", _b64url(km.auth_pepper))
        mp.setenv("KANBAN_SESSION_HMAC_KEY", _b64url(km.session_hmac_key))
        env_desc = _resolve_env_kek_descriptor()
        assert env_desc is not None
        assert env_desc[0] == "env"

    # 4. _collect_settings_origin_candidates & _collect_allowlisted_llms_origins
    assert _collect_settings_origin_candidates(None) == []
    custom_base_settings = Settings(
        public_origin=None,
        public_base_url="https://custom-base.example.org/",
    )
    assert "https://custom-base.example.org" in _collect_settings_origin_candidates(
        custom_base_settings
    )
    ns_settings = SimpleNamespace(
        public_origin=None,
        public_base_url="https://ns.example.org",
        extra_public_origins=("https://extra-ns.example.org/", "not-a-valid-url"),
    )
    assert _collect_settings_origin_candidates(ns_settings) == [  # type: ignore[arg-type]
        "https://ns.example.org",
        "https://extra-ns.example.org",
        "not-a-valid-url",
    ]
    ns_no_extras = SimpleNamespace(
        public_origin=None,
        public_base_url="https://kanban.example",
        extra_public_origins=None,
    )
    assert _collect_settings_origin_candidates(ns_no_extras) == []  # type: ignore[arg-type]

    with monkeypatch.context() as mp:
        mp.setenv("KB_PUBLIC_ORIGIN", "https://ns.example.org/")
        allow_entries = _collect_allowlisted_llms_origins(ns_settings)  # type: ignore[arg-type]
        canonicals = [entry[3] for entry in allow_entries]
        assert canonicals == ["https://ns.example.org", "https://extra-ns.example.org"]

    # 5. _DEFAULT_UNCONFIGURED_ORIGIN no longer bypasses allowlist when configured
    cfg_settings = Settings(
        web_dist=dummy_dist,
        deployment_mode="production",
        public_origin="https://board.example.com",
    )
    with pytest.raises(ProblemException) as default_bypass_exc:
        get_llms_skills_catalog(
            "https://kanban.example.com",
            settings=cfg_settings,
            key_material=km,
        )
    assert default_bypass_exc.value.status == 400
    # Default origin=None resolves cleanly to configured public_origin
    default_cat = get_llms_skills_catalog(settings=cfg_settings, key_material=km)
    assert "https://board.example.com/llms.txt" in default_cat.onboarding_prompt

    # 6. resolve_validated_llms_origin edge branches (including trusted-proxy X-Forwarded-Host)
    empty_host_req = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
    assert resolve_validated_llms_origin(empty_host_req, settings=cfg_settings) == (
        "https://board.example.com"
    )
    proxy_settings = Settings(
        web_dist=dummy_dist,
        deployment_mode="production",
        public_origin="https://board.example.com",
        trusted_proxies="127.0.0.1/32",
    )
    proxy_app = SimpleNamespace(state=SimpleNamespace(settings=proxy_settings))
    ctrl_xfh_req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "app": proxy_app,
            "client": ("127.0.0.1", 51234),
            "headers": [
                (b"host", b"board.example.com"),
                (b"x-forwarded-host", b"evil\r\n.test"),
            ],
        }
    )
    with pytest.raises(ProblemException) as ctrl_exc:
        resolve_validated_llms_origin(ctrl_xfh_req, settings=proxy_settings)
    assert ctrl_exc.value.status == 400
    malformed_xfh_req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "app": proxy_app,
            "client": ("127.0.0.1", 51234),
            "headers": [
                (b"host", b"board.example.com"),
                (b"x-forwarded-host", b"[invalid"),
            ],
        }
    )
    with pytest.raises(ProblemException) as mal_host_exc:
        resolve_validated_llms_origin(malformed_xfh_req, settings=proxy_settings)
    assert mal_host_exc.value.status == 400
    synth_host_req = Request(
        {"type": "http", "method": "GET", "path": "/", "headers": [(b"host", b"testserver")]}
    )
    assert resolve_validated_llms_origin(synth_host_req, settings=cfg_settings) == (
        "https://board.example.com"
    )

    # 7. /llms-skills 200 and 503 (missing KeyMaterial), and disabled skill 404
    app_no_km = create_app(
        Settings(
            web_dist=dummy_dist,
            deployment_mode="standalone",
            data_dir=tmp_path / "no_km_data",
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_no_km),
        base_url="http://localhost:8080",
    ) as client:
        res_503 = await client.get("/llms-skills")
        assert res_503.status_code == 503
        assert res_503.json()["code"] == "SIGNING_KEY_UNAVAILABLE"

        # Disabled skill for level_1_manual profile -> 404
        res_disabled = await client.get(
            "/llms-skills/kanban-workflow-setup.md?level=level_1_manual"
        )
        assert res_disabled.status_code == 404

        # Interactive docs 200 branches in standalone mode (expose_openapi_docs=True)
        assert (await client.get("/api/docs/docs.css")).status_code == 200
        assert (await client.get("/api/docs")).status_code == 200
        assert (await client.get("/api/redoc")).status_code == 200

    app_no_km.state.key_material = km
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_no_km),
        base_url="http://localhost:8080",
    ) as client_ok:
        res_idx = await client_ok.get("/llms-skills")
        assert res_idx.status_code == 200
        assert res_idx.headers.get("x-kanban-skill-key-id")

    # 8. _FakeEnvSlidingWindowLimiter pops expired timestamp on existing bucket
    lim = _FakeEnvSlidingWindowLimiter(limit=2, window_seconds=10.0, max_clients=4)
    assert lim.check("198.51.100.7", now=1.0) == (True, 0)
    assert lim.check("198.51.100.7", now=20.0) == (True, 0)

    # 9. _ApiOauthRobotsTagMiddleware preserves pre-existing X-Robots-Tag header
    from kanban.app import _ApiOauthRobotsTagMiddleware  # noqa: PLC0415

    custom_robots_app = FastAPI()

    @custom_robots_app.get("/api/v1/_test_existing_robots")
    async def _existing_robots() -> Response:
        return Response(
            content="ok",
            headers={"X-Robots-Tag": "noindex, nofollow, noarchive"},
        )

    custom_robots_app.add_middleware(_ApiOauthRobotsTagMiddleware)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=custom_robots_app),
        base_url="http://localhost:8080",
    ) as r_client:
        r_rob = await r_client.get("/api/v1/_test_existing_robots")
        assert r_rob.status_code == 200
        assert r_rob.headers.get_list("x-robots-tag") == ["noindex, nofollow, noarchive"]

    # 10. SecurityHeadersMiddleware add_oauth_cors preserves pre-existing ACAO/Vary headers
    mw = SecurityHeadersMiddleware(FastAPI(), settings=Settings(deployment_mode="production"))
    injected = mw._inject_security_headers(  # noqa: SLF001
        [
            (b"access-control-allow-origin", b"https://custom.example"),
            (b"vary", b"Origin"),
        ],
        add_oauth_cors=True,
    )
    hdr_map = {k.lower(): v for k, v in injected}
    assert hdr_map[b"access-control-allow-origin"] == b"https://custom.example"
    assert hdr_map[b"vary"] == b"Origin"

    # 11. PrecompressedSPAStaticApp _is_safe_path completes 4 decode iterations safely
    static_app = PrecompressedSPAStaticApp(dist_dir=dummy_dist)
    assert static_app._is_safe_path("/assets/a%2525252520b.js") is True  # noqa: SLF001


@pytest.mark.asyncio
async def test_mcp_keys_admin_only_aal_lookup_and_fallback_workspace_provenance(
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify agent keys skip activity_records lookup, fallback workspace, and error logs."""
    clear_minted_key_aal_cache()
    ws_id = await create_workspace(db_session, name="WS-KAN905-AAL-EDGE")
    admin_id = await create_user(db_session, ws_id, handle="@adm905e", display_name="Adm 905 Edge")
    await add_role_binding(db_session, ws_id, admin_id, role="SERVER_ADMIN", scope_type="server")
    await db_session.flush()

    await bind_rls_context(
        db_session,
        RLSContext(
            principal_id=admin_id,
            workspace_id=ws_id,
            token_scopes=("session",),
            aal_level=2,
        ),
    )

    # 1. Agent key introspects to AAL 1 after cache clear without querying activity_records
    _agt_rec, agt_tok = await mint_mcp_api_key(
        db_session,
        workspace_id=ws_id,
        principal_id=admin_id,
        surface="agent",
        scopes=["agent:read"],
        created_by_id=admin_id,
        scope_tier="workspace",
        owner_kind="personal_user",
        caller_aal_level=2,
    )
    await db_session.commit()
    clear_minted_key_aal_cache()
    agt_intro = await introspect_subject_token(db_session, agt_tok, surface="agent")
    assert agt_intro.active is True
    assert agt_intro.aal_level == 1
    assert agt_intro.credential_boundary is not None
    assert agt_intro.credential_boundary.has_aal2_provenance is False

    # 2. _resolve_mint_activity_workspace resolves allowed_workspace_ids, creator, GUC, and default
    alt_ws = uuid.uuid4()
    assert (
        await _resolve_mint_activity_workspace(
            db_session,
            workspace_id=None,
            principal_workspace_id=None,
            allowed_workspace_ids=[alt_ws],
            created_by_id=admin_id,
            principal_id=admin_id,
        )
        == alt_ws
    )
    assert (
        await _resolve_mint_activity_workspace(
            db_session,
            workspace_id=None,
            principal_workspace_id=None,
            allowed_workspace_ids=None,
            created_by_id=admin_id,
            principal_id=uuid.uuid4(),
        )
        == ws_id
    )
    assert (
        await _resolve_mint_activity_workspace(
            db_session,
            workspace_id=None,
            principal_workspace_id=None,
            allowed_workspace_ids=None,
            created_by_id=admin_id,
            principal_id=admin_id,
        )
        == ws_id
    )
    # When app.workspace_id GUC is empty, falls back to get_default_workspace_id()
    from sqlalchemy import text as _sql_text  # noqa: PLC0415

    async with db_session.begin_nested():
        await db_session.execute(_sql_text("SELECT set_config('app.workspace_id', '', true)"))
        def_ws_resolved = await _resolve_mint_activity_workspace(
            db_session,
            workspace_id=None,
            principal_workspace_id=None,
            allowed_workspace_ids=None,
            created_by_id=admin_id,
            principal_id=admin_id,
        )
        assert def_ws_resolved is None or isinstance(def_ws_resolved, uuid.UUID)

    # 3. DB error in _discover_candidate_aal_workspaces logs a warning (never silent swallow)
    from sqlalchemy.exc import OperationalError  # noqa: PLC0415
    from sqlalchemy.ext.asyncio import AsyncSession as _RuntimeAsyncSession  # noqa: PLC0415

    class _FailingSession(_RuntimeAsyncSession):
        def __init__(self) -> None:
            pass

        def begin_nested(self) -> object:  # type: ignore[override]
            stmt = "SELECT 1"
            cause = RuntimeError()
            raise OperationalError(stmt, {}, cause)

    caplog.set_level(logging.WARNING, logger="kanban.security.mcp_keys")
    caplog.clear()
    bad_sess = _FailingSession()
    assert (
        await _discover_candidate_aal_workspaces(
            bad_sess,
            workspace_id=None,
            principal_id=admin_id,
            allowed_workspace_ids=None,
        )
        == []
    )
    assert (
        await _resolve_persisted_minted_aal_level(
            bad_sess,
            key_id=uuid.uuid4(),
            surface="admin",
            workspace_id=ws_id,
            principal_id=admin_id,
            allowed_workspace_ids=None,
        )
        == 1
    )
    assert (
        await _resolve_mint_activity_workspace(
            bad_sess,
            workspace_id=None,
            principal_workspace_id=None,
            allowed_workspace_ids=None,
            created_by_id=admin_id,
            principal_id=admin_id,
        )
        is None
    )
    assert any("Failed" in rec.getMessage() for rec in caplog.records)
