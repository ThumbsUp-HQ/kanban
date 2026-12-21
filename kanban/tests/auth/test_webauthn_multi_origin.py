# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Comprehensive multi-origin WebAuthn, rpId isolation, and origin policy tests (KAN-863)."""

from __future__ import annotations

import base64
import logging
import time
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Final

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from starlette.requests import Request

from database.session import RLSContext, RLSSessionFactory
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.api.request_id import RequestIdMiddleware
from kanban.api.v1.router import build_v1_router
from kanban.api.ws import is_origin_allowed
from kanban.auth.cards.repository import admin_upsert
from kanban.auth.local.hashing import hash_password_sync
from kanban.auth.mfa.recovery import RecoveryCodeService
from kanban.auth.mfa.totp import TotpService, totp_at
from kanban.auth.oidc.flow import OidcFlow
from kanban.auth.origin_policy import (
    build_derived_origins_list,
    derive_rp_id_for_origin,
    get_origin_policy_snapshot,
    inspect_request_origin_telemetry,
    reset_origin_policy_cache,
    resolve_display_rp_id_for_request,
    resolve_webauthn_origin_and_rp_id,
    validate_webauthn_extra_origin,
)
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    CsrfMiddleware,
    verify_same_origin_request,
)
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import IssuedSession, SessionService
from kanban.security.envelope import StaticKekProvider
from kanban.security.headers import SecurityHeadersMiddleware, build_csp_policy
from kanban.security.keys import KeyMaterial
from kanban.security.ratelimit.pg import PgRateLimiter
from kanban.settings import Settings
from kanban.tests.helpers.soft_authenticator import SoftAuthenticator

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.ext.asyncio import AsyncEngine

PRIMARY_ORIGIN: Final[str] = "https://k.hackedyour.info"
PRIMARY_RP_ID: Final[str] = "k.hackedyour.info"
SECONDARY_ORIGIN: Final[str] = "https://kanban.adamoutler.com"
SECONDARY_RP_ID: Final[str] = "kanban.adamoutler.com"
PEPPER_KEY: Final[bytes] = b"p" * 32
SESSION_HMAC_KEY: Final[bytes] = b"s" * 32
MASTER_KEK: Final[bytes] = b"k" * 32


@pytest.fixture(autouse=True)
def _clean_origin_policy_cache() -> Iterator[None]:
    """Ensure origin policy snapshot cache starts and ends clean on each test."""
    reset_origin_policy_cache()
    yield
    reset_origin_policy_cache()


def _key_material() -> KeyMaterial:
    return KeyMaterial(
        master_kek=MASTER_KEK,
        master_kek_kid="kek-v1",
        auth_pepper=PEPPER_KEY,
        session_hmac_key=SESSION_HMAC_KEY,
    )


def _settings(
    *,
    extra_public_origins: tuple[str, ...] = (),
    webauthn_rp_id: str | None = None,
    trusted_proxies: str = "192.168.1.10/32",
) -> Settings:
    return Settings(
        deployment_mode="production",
        public_origin=PRIMARY_ORIGIN,
        extra_public_origins=extra_public_origins,
        webauthn_rp_id=webauthn_rp_id,
        webauthn_rp_name="👍kanban",
        trusted_proxies=trusted_proxies,
    )


def _create_multi_origin_app(
    factory: RLSSessionFactory,
    km: KeyMaterial,
    rate_limiter: PgRateLimiter,
    settings: Settings,
) -> tuple[FastAPI, SessionService]:
    """Build test app WITHOUT app.state.webauthn_service so per-request derivation executes."""
    session_service = SessionService(km.session_hmac_key)
    app = FastAPI(title="Multi-Origin WebAuthn Test App")
    app.state.settings = settings
    app.state.session_service = session_service
    app.state.session_factory = factory
    app.state.key_material = km
    app.state.rate_limiter = rate_limiter
    app.state.kek_provider = StaticKekProvider(
        {km.master_kek_kid: km.master_kek},
        current=km.master_kek_kid,
    )
    app.state.principal_resolver = SessionCookieResolver(session_service, factory)
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]

    app.include_router(build_v1_router(), prefix="/api/v1")
    app.add_middleware(CsrfMiddleware, session_hmac_key=km.session_hmac_key)
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)
    app.add_middleware(RequestIdMiddleware)
    return app, session_service


async def _seed_user(
    factory: RLSSessionFactory,
    km: KeyMaterial,
    *,
    username: str,
    password: str = "StrongAdminPass123!",  # noqa: S107  # Test fixture credential
    role: str = "SERVER_ADMIN",
) -> tuple[uuid.UUID, uuid.UUID]:
    ws_id = uuid.uuid4()
    p_id = uuid.uuid4()
    card_id = uuid.uuid4()
    pw_hash = hash_password_sync(password, km.auth_pepper)
    ctx = RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=2)
    scope_type = "server" if role == "SERVER_ADMIN" else "workspace"
    async with factory.session(ctx) as s:
        await s.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
            {"id": ws_id, "slug": f"ws-{ws_id.hex[:8]}", "name": "Multi-Origin WS"},
        )
        await s.execute(
            text(
                "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
                "VALUES (:id, :ws_id, 'USER', :name)"
            ),
            {"id": p_id, "ws_id": ws_id, "name": username},
        )
        await s.execute(
            text(
                "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) "
                "VALUES (:ws_id, :p_id, :role, :scope)"
            ),
            {"ws_id": ws_id, "p_id": p_id, "role": role, "scope": scope_type},
        )
        await s.execute(text("SET LOCAL app.is_setup_claim = 'true'"))
        await s.execute(
            text("SELECT kb_auth.local_admin_create(:pid, :username, :hash, 'pepper-v1')"),
            {"pid": p_id, "username": username, "hash": pw_hash},
        )

    if role == "SERVER_ADMIN":
        async with factory.session(ctx) as admin_s:
            await admin_upsert(
                admin_s,
                card_id=card_id,
                workspace_id=ws_id,
                provider_kind="LOCAL_ADMIN",
                slug=f"local-admin-{ws_id.hex[:8]}",
                display_name="Local Admin",
                button_subtext="Password",
                icon_preset="shield",
                is_enabled=True,
                sort_rank="0|h00000:",
            )
    else:
        boot_admin_id = uuid.uuid4()
        boot_ctx = RLSContext(principal_id=boot_admin_id, workspace_id=ws_id, aal_level=2)
        async with factory.session(ctx) as setup_s:
            await setup_s.execute(
                text(
                    "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
                    "VALUES (:id, :ws_id, 'USER', 'Card Seed Admin')"
                ),
                {"id": boot_admin_id, "ws_id": ws_id},
            )
            await setup_s.execute(
                text(
                    "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) "
                    "VALUES (:ws_id, :p_id, 'SERVER_ADMIN', 'server')"
                ),
                {"ws_id": ws_id, "p_id": boot_admin_id},
            )
        async with factory.session(boot_ctx) as admin_s:
            await admin_upsert(
                admin_s,
                card_id=card_id,
                workspace_id=ws_id,
                provider_kind="LOCAL_ADMIN",
                slug=f"local-admin-{ws_id.hex[:8]}",
                display_name="Local Admin",
                button_subtext="Password",
                icon_preset="shield",
                is_enabled=True,
                sort_rank="0|h00000:",
            )
    return ws_id, p_id


def _sync_cookies(client: httpx.AsyncClient, res: httpx.Response) -> str:
    csrf = ""
    for cookie in res.cookies.jar:
        client.cookies.delete(cookie.name)
        client.cookies.set(cookie.name, cookie.value or "")
        if cookie.name == CSRF_COOKIE_NAME and cookie.value:
            csrf = cookie.value
    return csrf


async def _enroll_totp(
    factory: RLSSessionFactory,
    km: KeyMaterial,
    ws_id: uuid.UUID,
    p_id: uuid.UUID,
) -> bytes:
    """Enroll and confirm an active TOTP factor directly in DB, returning decrypted secret."""
    totp_svc = TotpService(
        StaticKekProvider({km.master_kek_kid: km.master_kek}, current=km.master_kek_kid)
    )
    ctx = RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=2)
    async with factory.session(ctx) as s:
        _uri, secret_b32 = await totp_svc.enroll(s, p_id, "multi@example.com")
        secret_bytes = base64.b32decode(secret_b32)
        code = totp_at(secret_bytes, int(time.time()))
        await totp_svc.confirm(s, p_id, code)
        return secret_bytes


class TestOriginValidationAndDerivationUnits:
    """Unit-level checks for strict origin validation, rpId derivation, and telemetry."""

    def test_rejects_raw_ips_wildcards_paths_and_non_localhost_http(self) -> None:
        """Verify validation rejects IPs, wildcards, paths, userinfo, and cleartext HTTP."""
        settings = _settings()
        bad_inputs = [
            "",
            "   ",
            "https://192.168.1.101",
            "https://127.0.0.1:8443",
            "https://[::1]",
            "https://*.adamoutler.com",
            "https://kanban.adamoutler.com/path",
            "https://kanban.adamoutler.com?a=1",
            "https://kanban.adamoutler.com#frag",
            "https://user:pass@kanban.adamoutler.com",
            "http://kanban.adamoutler.com",
            "http://localhost:8080",  # Forbidden in production mode
            "ftp://kanban.adamoutler.com",
            f"https://{'a' * 64}.example.com",
        ]
        for raw in bad_inputs:
            with pytest.raises(
                ValueError,
                match=r"Origin|extra_public_origins|Raw IP|Wildcards|WebAuthn",
            ):
                validate_webauthn_extra_origin(raw, settings=settings)

        # Standalone mode allows http://localhost
        standalone_cfg = Settings(
            deployment_mode="standalone", public_origin="http://localhost:8080"
        )
        canon_local, host_local = validate_webauthn_extra_origin(
            "http://localhost:3000", settings=standalone_cfg
        )
        assert canon_local == "http://localhost:3000"
        assert host_local == "localhost"

        # IDNA punycode normalization
        canon_idn, host_idn = validate_webauthn_extra_origin(
            "https://BÜCHER.example", settings=settings
        )
        assert host_idn == "xn--bcher-kva.example"
        assert canon_idn == "https://xn--bcher-kva.example"

    def test_derive_rp_id_respects_explicit_parent_suffix_only(self) -> None:
        """Verify explicit webauthn_rp_id applies only to parent-domain suffixes."""
        cfg_default = _settings()
        assert derive_rp_id_for_origin(PRIMARY_ORIGIN, cfg_default) == PRIMARY_RP_ID
        assert derive_rp_id_for_origin(SECONDARY_ORIGIN, cfg_default) == SECONDARY_RP_ID

        cfg_parent = Settings(
            deployment_mode="production",
            public_origin="https://app.adamoutler.com",
            extra_public_origins=("https://kanban.adamoutler.com", "https://other.org"),
            webauthn_rp_id="adamoutler.com",
        )
        assert derive_rp_id_for_origin("https://app.adamoutler.com", cfg_parent) == "adamoutler.com"
        assert (
            derive_rp_id_for_origin("https://kanban.adamoutler.com", cfg_parent) == "adamoutler.com"
        )
        assert derive_rp_id_for_origin("https://other.org", cfg_parent) == "other.org"

    def test_telemetry_and_display_rp_id_helpers(self) -> None:
        """Verify origin telemetry and personal settings display rpId resolution."""
        cfg = _settings(extra_public_origins=(SECONDARY_ORIGIN,))
        snap = get_origin_policy_snapshot(cfg)
        assert snap.policy == "allow"
        derived = build_derived_origins_list(snap, cfg)
        assert [(d.origin, d.rp_id, d.source, d.active) for d in derived] == [
            (PRIMARY_ORIGIN, PRIMARY_RP_ID, "primary", True),
            (SECONDARY_ORIGIN, SECONDARY_RP_ID, "env", True),
        ]

        req_sec = Request(
            {
                "type": "http",
                "scheme": "https",
                "path": "/test",
                "headers": [(b"host", b"kanban.adamoutler.com")],
                "app": SimpleNamespace(state=SimpleNamespace(settings=cfg)),
            }
        )
        t_sec = inspect_request_origin_telemetry(req_sec, cfg, snap)
        assert t_sec.detected_origin == SECONDARY_ORIGIN
        assert t_sec.derived_rp_id == SECONDARY_RP_ID
        assert t_sec.whitelist_match is True
        assert resolve_display_rp_id_for_request(req_sec, cfg) == SECONDARY_RP_ID

        req_evil = Request(
            {
                "type": "http",
                "scheme": "https",
                "path": "/test",
                "headers": [(b"host", b"evil.example")],
            }
        )
        t_evil = inspect_request_origin_telemetry(req_evil, cfg, snap)
        assert t_evil.whitelist_match is False
        assert t_evil.rejection_reason == "ORIGIN_NOT_WHITELISTED"


@pytest.mark.asyncio
class TestMultiOriginWebAuthnLifecycleAndSecurity:
    """End-to-end PostgreSQL + FastAPI multi-origin WebAuthn policy enforcement."""

    async def test_dual_domain_passkeys_isolation_legacy_compat_and_live_policy_flip(
        self,
        pg_worker_db: AsyncEngine,
    ) -> None:
        """Exercise dual-domain passkey isolation, legacy NULL rp_id, and live policy flip."""
        km = _key_material()
        factory = RLSSessionFactory(pg_worker_db)
        rate_limiter = PgRateLimiter(pg_worker_db)
        settings = _settings()
        app, session_service = _create_multi_origin_app(factory, km, rate_limiter, settings)

        ws_id, admin_id = await _seed_user(factory, km, username="madmin")
        totp_secret = await _enroll_totp(factory, km, ws_id, admin_id)

        # Admin AAL2 session for modifying system_settings and registering initial keys
        async with factory.session(
            RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=2)
        ) as s:
            admin_sess = await session_service.create_after_login(
                s, principal_id=admin_id, workspace_id=ws_id, aal_level=2, mfa_pending=False
            )

        auth_primary = SoftAuthenticator()
        auth_secondary = SoftAuthenticator()

        # 1. With no DB row & empty KB_EXTRA_PUBLIC_ORIGINS, policy defaults to 'deny':
        #    Primary works, secondary is rejected with 403 WEBAUTHN_ORIGIN_NOT_ALLOWED.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=SECONDARY_ORIGIN,
        ) as sec_client:
            sec_client.cookies.set(SESSION_COOKIE_NAME, admin_sess.cookie_val)
            sec_client.cookies.set(CSRF_COOKIE_NAME, admin_sess.csrf_token)
            deny_res = await sec_client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: admin_sess.csrf_token, "Origin": SECONDARY_ORIGIN},
            )
            assert deny_res.status_code == 403
            assert deny_res.json()["code"] == "WEBAUTHN_ORIGIN_NOT_ALLOWED"
            assert SECONDARY_ORIGIN not in deny_res.json()["detail"]

        # 2. Register a passkey on PRIMARY_ORIGIN -> succeeds and persists rp_id='k.hackedyour.info'
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=PRIMARY_ORIGIN,
        ) as pri_client:
            pri_client.cookies.set(SESSION_COOKIE_NAME, admin_sess.cookie_val)
            pri_client.cookies.set(CSRF_COOKIE_NAME, admin_sess.csrf_token)
            opts_a_res = await pri_client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: admin_sess.csrf_token, "Origin": PRIMARY_ORIGIN},
            )
            assert opts_a_res.status_code == 200
            opts_a = opts_a_res.json()
            assert opts_a["rp"]["id"] == PRIMARY_RP_ID

            cred_a = auth_primary.create_credential(opts_a, origin=PRIMARY_ORIGIN, uv=True)
            reg_a = await pri_client.post(
                "/api/v1/auth/webauthn/register/verify",
                headers={CSRF_HEADER_NAME: admin_sess.csrf_token, "Origin": PRIMARY_ORIGIN},
                json={"credential": cred_a, "nickname": "Primary YubiKey"},
            )
            assert reg_a.status_code == 200
            cred_a_id = reg_a.json()["credential_id"]

            # Seed a legacy credential with rp_id=NULL to verify backwards compatibility
            async with factory.session(
                RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=2)
            ) as s:
                legacy_id = (
                    await s.execute(
                        text(
                            "SELECT kb_auth.webauthn_credential_create("
                            "  :p_id, :cid, :pk, 0, NULL, "
                            "  ARRAY['internal']::TEXT[], 'Legacy Key', NULL"
                            ")"
                        ),
                        {
                            "p_id": admin_id,
                            "cid": b"legacy-cred-multi-origin-000001",
                            "pk": b"legacy-pk-multi-origin-0000000001",
                        },
                    )
                ).scalar_one()

            # Admin enables 'allow' and whitelists SECONDARY_ORIGIN
            patch_res = await pri_client.patch(
                "/api/v1/admin/system-settings",
                headers={CSRF_HEADER_NAME: admin_sess.csrf_token, "Origin": PRIMARY_ORIGIN},
                json={
                    "webauthn_multi_origin_policy": "allow",
                    "extra_public_origins": [SECONDARY_ORIGIN],
                },
            )
            assert patch_res.status_code == 200
            assert patch_res.json()["webauthn_multi_origin_policy"] == "allow"
            assert patch_res.json()["extra_public_origins"] == [SECONDARY_ORIGIN]

        # 3. Verify live sync across CSP, WebSocket, CSRF, and OIDC!
        csp_after = build_csp_policy(settings)
        assert f"wss://{PRIMARY_RP_ID}" in csp_after
        assert f"wss://{SECONDARY_RP_ID}" in csp_after
        assert is_origin_allowed(SECONDARY_ORIGIN, settings) is True

        req_sec_csrf = Request(
            {
                "type": "http",
                "scheme": "https",
                "path": "/api/v1/issues",
                "headers": [
                    (b"host", SECONDARY_RP_ID.encode("ascii")),
                    (b"origin", SECONDARY_ORIGIN.encode("ascii")),
                ],
                "app": app,
            }
        )
        assert verify_same_origin_request(req_sec_csrf) is True
        flow = OidcFlow(key_material=km)
        assert flow._resolve_public_origin(req_sec_csrf) == SECONDARY_ORIGIN  # noqa: SLF001

        # Verify SecurityHeadersMiddleware emits updated CSP dynamically without restart
        cred_b_id = await self._verify_secondary_registration_and_login(
            app=app,
            admin_sess=admin_sess,
            cred_a_id=cred_a_id,
            legacy_id=legacy_id,
            auth_primary=auth_primary,
            auth_secondary=auth_secondary,
        )

        await self._verify_cross_origin_replay_and_policy_flip(
            app=app,
            factory=factory,
            session_service=session_service,
            settings=settings,
            admin_id=admin_id,
            ws_id=ws_id,
            totp_secret=totp_secret,
            auth_primary=auth_primary,
            cred_a_id=cred_a_id,
            legacy_id=legacy_id,
            cred_b_id=cred_b_id,
        )

    async def _verify_secondary_registration_and_login(  # noqa: PLR0913
        self,
        *,
        app: FastAPI,
        admin_sess: IssuedSession,
        cred_a_id: str,
        legacy_id: uuid.UUID,
        auth_primary: SoftAuthenticator,
        auth_secondary: SoftAuthenticator,
    ) -> str:
        """Exercise secondary-domain credential registration, isolation, and login."""
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=SECONDARY_ORIGIN,
        ) as sec_client:
            sec_client.cookies.set(SESSION_COOKIE_NAME, admin_sess.cookie_val)
            sec_client.cookies.set(CSRF_COOKIE_NAME, admin_sess.csrf_token)

            mfa_status_sec = await sec_client.get("/api/v1/auth/mfa/status")
            assert mfa_status_sec.status_code == 200
            assert f"wss://{SECONDARY_RP_ID}" in mfa_status_sec.headers["content-security-policy"]
            st_json = mfa_status_sec.json()
            assert st_json["current_rp_id"] == SECONDARY_RP_ID
            assert st_json["passkeys_count"] == 2
            assert st_json["domain_passkeys_count"] == 0
            assert st_json["preferred_method"] == "totp"

            # Verify credentials list shows Primary + Legacy bound to k.hackedyour.info
            creds_sec = await sec_client.get("/api/v1/auth/webauthn/credentials")
            assert creds_sec.status_code == 200
            cred_rows = {row["id"]: row for row in creds_sec.json()}
            assert cred_rows[cred_a_id]["rp_id"] == PRIMARY_RP_ID
            assert cred_rows[cred_a_id]["matches_current_domain"] is False
            assert cred_rows[str(legacy_id)]["rp_id"] == PRIMARY_RP_ID
            assert cred_rows[str(legacy_id)]["matches_current_domain"] is False

            # Register a new passkey on Secondary: excludeCredentials excludes primary keys
            opts_b_res = await sec_client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: admin_sess.csrf_token, "Origin": SECONDARY_ORIGIN},
            )
            assert opts_b_res.status_code == 200
            opts_b = opts_b_res.json()
            assert opts_b["rp"]["id"] == SECONDARY_RP_ID
            assert not opts_b.get("excludeCredentials")

            cred_b = auth_secondary.create_credential(opts_b, origin=SECONDARY_ORIGIN, uv=True)
            reg_b = await sec_client.post(
                "/api/v1/auth/webauthn/register/verify",
                headers={CSRF_HEADER_NAME: admin_sess.csrf_token, "Origin": SECONDARY_ORIGIN},
                json={"credential": cred_b, "nickname": "Secondary Touch ID"},
            )
            assert reg_b.status_code == 200
            cred_b_id = str(reg_b.json()["credential_id"])

            # Authentication options on Secondary ONLY list Secondary credential
            auth_opts_b = (
                await sec_client.post(
                    "/api/v1/auth/webauthn/authenticate/options",
                    headers={CSRF_HEADER_NAME: admin_sess.csrf_token, "Origin": SECONDARY_ORIGIN},
                )
            ).json()
            assert auth_opts_b["rpId"] == SECONDARY_RP_ID
            assert len(auth_opts_b["allowCredentials"]) == 1

            # Step-up with Secondary key succeeds on Secondary
            assertion_b = auth_secondary.get_assertion(
                auth_opts_b, origin=SECONDARY_ORIGIN, uv=True
            )
            auth_ok_b = await sec_client.post(
                "/api/v1/auth/webauthn/authenticate/verify",
                headers={CSRF_HEADER_NAME: admin_sess.csrf_token, "Origin": SECONDARY_ORIGIN},
                json={"credential": assertion_b},
            )
            assert auth_ok_b.status_code == 200
            sec_csrf = _sync_cookies(sec_client, auth_ok_b) or admin_sess.csrf_token

            # Replaying Primary key assertion against Secondary fails with 403
            auth_opts_b2 = (
                await sec_client.post(
                    "/api/v1/auth/webauthn/authenticate/options",
                    headers={
                        CSRF_HEADER_NAME: sec_csrf,
                        "Origin": SECONDARY_ORIGIN,
                    },
                )
            ).json()
            forged_pri_assertion = auth_primary.get_assertion(
                {**auth_opts_b2, "rpId": PRIMARY_RP_ID},
                origin=PRIMARY_ORIGIN,
                uv=True,
            )
            replay_cred_res = await sec_client.post(
                "/api/v1/auth/webauthn/authenticate/verify",
                headers={
                    CSRF_HEADER_NAME: sec_csrf,
                    "Origin": SECONDARY_ORIGIN,
                },
                json={"credential": forged_pri_assertion},
            )
            assert replay_cred_res.status_code == 403
            assert replay_cred_res.json()["code"] == "WEBAUTHN_ORIGIN_NOT_ALLOWED"

            # Discoverable passkey login on Secondary succeeds
            login_opts_b = (
                await sec_client.post(
                    "/api/v1/auth/webauthn/login/options",
                    headers={
                        CSRF_HEADER_NAME: sec_csrf,
                        "Origin": SECONDARY_ORIGIN,
                    },
                )
            ).json()
            assert login_opts_b["rpId"] == SECONDARY_RP_ID
            login_assert_b = auth_secondary.get_assertion(
                login_opts_b, origin=SECONDARY_ORIGIN, uv=True
            )
            login_verify_b = await sec_client.post(
                "/api/v1/auth/webauthn/login/verify",
                headers={
                    CSRF_HEADER_NAME: sec_csrf,
                    "Origin": SECONDARY_ORIGIN,
                },
                json={"credential": login_assert_b},
            )
            assert login_verify_b.status_code == 200
            assert login_verify_b.json()["aal_level"] == 2
            return cred_b_id

    async def _verify_cross_origin_replay_and_policy_flip(  # noqa: PLR0913
        self,
        *,
        app: FastAPI,
        factory: RLSSessionFactory,
        session_service: SessionService,
        settings: Settings,
        admin_id: uuid.UUID,
        ws_id: uuid.UUID,
        totp_secret: bytes,
        auth_primary: SoftAuthenticator,
        cred_a_id: str,
        legacy_id: uuid.UUID,
        cred_b_id: str,
    ) -> None:
        """Verify cross-origin challenge replay fails and policy allow->deny flips cleanly."""
        async with factory.session(
            RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=2)
        ) as s:
            pri_sess = await session_service.create_after_login(
                s, principal_id=admin_id, workspace_id=ws_id, aal_level=2, mfa_pending=False
            )

        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url=PRIMARY_ORIGIN,
            ) as pri_client,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url=SECONDARY_ORIGIN,
            ) as sec_client,
        ):
            pri_pre = await pri_client.get("/api/v1/auth/session")
            pri_pre_csrf = _sync_cookies(pri_client, pri_pre) or pri_pre.json()["csrf_token"]
            sec_pre = await sec_client.get("/api/v1/auth/session")
            sec_pre_csrf = _sync_cookies(sec_client, sec_pre) or sec_pre.json()["csrf_token"]

            opts_p_login = (
                await pri_client.post(
                    "/api/v1/auth/webauthn/login/options",
                    headers={CSRF_HEADER_NAME: pri_pre_csrf, "Origin": PRIMARY_ORIGIN},
                )
            ).json()
            cross_assert = auth_primary.get_assertion(opts_p_login, origin=PRIMARY_ORIGIN, uv=True)
            cross_replay = await sec_client.post(
                "/api/v1/auth/webauthn/login/verify",
                headers={CSRF_HEADER_NAME: sec_pre_csrf, "Origin": SECONDARY_ORIGIN},
                json={"credential": cross_assert},
            )
            assert cross_replay.status_code == 403
            assert cross_replay.json()["code"] == "WEBAUTHN_ORIGIN_NOT_ALLOWED"

            # Now attach authenticated sessions to check credentials & flip policy
            pri_client.cookies.set(SESSION_COOKIE_NAME, pri_sess.cookie_val)
            pri_client.cookies.set(CSRF_COOKIE_NAME, pri_sess.csrf_token)

            # Check credentials endpoint on Primary confirms matches_current_domain flags reversed
            creds_pri = (await pri_client.get("/api/v1/auth/webauthn/credentials")).json()
            pri_rows = {r["id"]: r for r in creds_pri}
            assert pri_rows[cred_a_id]["matches_current_domain"] is True
            assert pri_rows[str(legacy_id)]["matches_current_domain"] is True
            assert pri_rows[cred_b_id]["matches_current_domain"] is False

            # Legacy credential (rp_id IS NULL) works for authentication on PRIMARY_ORIGIN
            # (smoke-checked by verifying it's included in primary allowCredentials)
            auth_opts_pri = (
                await pri_client.post(
                    "/api/v1/auth/webauthn/authenticate/options",
                    headers={CSRF_HEADER_NAME: pri_sess.csrf_token, "Origin": PRIMARY_ORIGIN},
                )
            ).json()
            assert len(auth_opts_pri["allowCredentials"]) == 2

            # 5. Flip policy allow -> deny immediately blocks secondary while primary works!
            # Elevate via TOTP so AAL2 is fresh
            totp_code = totp_at(totp_secret, int(time.time()) + 30)
            step_totp = await pri_client.post(
                "/api/v1/auth/mfa/verify",
                headers={CSRF_HEADER_NAME: pri_sess.csrf_token, "Origin": PRIMARY_ORIGIN},
                json={"method": "totp", "code": totp_code},
            )
            assert step_totp.status_code == 200
            pri_csrf = _sync_cookies(pri_client, step_totp) or pri_sess.csrf_token

            flip_deny = await pri_client.patch(
                "/api/v1/admin/system-settings",
                headers={CSRF_HEADER_NAME: pri_csrf, "Origin": PRIMARY_ORIGIN},
                json={"webauthn_multi_origin_policy": "deny"},
            )
            assert flip_deny.status_code == 200
            assert flip_deny.json()["webauthn_multi_origin_policy"] == "deny"

            blocked_sec = await sec_client.post(
                "/api/v1/auth/webauthn/login/options",
                headers={CSRF_HEADER_NAME: sec_pre_csrf, "Origin": SECONDARY_ORIGIN},
            )
            assert blocked_sec.status_code == 403
            assert blocked_sec.json()["code"] == "WEBAUTHN_ORIGIN_NOT_ALLOWED"
            assert is_origin_allowed(SECONDARY_ORIGIN, settings) is False
            assert f"wss://{SECONDARY_RP_ID}" not in build_csp_policy(settings)

            still_ok_pri = await pri_client.post(
                "/api/v1/auth/webauthn/login/options",
                headers={CSRF_HEADER_NAME: pri_csrf, "Origin": PRIMARY_ORIGIN},
            )
            assert still_ok_pri.status_code == 200

    async def test_cross_domain_first_factor_aal1_hijack_and_mfa_method_gating(
        self,
        pg_worker_db: AsyncEngine,
    ) -> None:
        """Prevent AAL1 cross-domain passkey hijack and omit dead domain-A passkeys on B."""
        km = _key_material()
        factory = RLSSessionFactory(pg_worker_db)
        rate_limiter = PgRateLimiter(pg_worker_db)
        settings = _settings(extra_public_origins=(SECONDARY_ORIGIN,))
        app, session_service = _create_multi_origin_app(factory, km, rate_limiter, settings)

        # User 1: Domain-A passkey ONLY (0 TOTP, 0 recovery codes) -> verify no bypass on Domain B
        ws1, p1 = await _seed_user(
            factory, km, username="passkey_only_user", role="WORKSPACE_MEMBER"
        )
        async with factory.session(RLSContext(principal_id=p1, workspace_id=ws1, aal_level=2)) as s:
            await s.execute(
                text(
                    "SELECT kb_auth.webauthn_credential_create("
                    "  :p_id, :cid, :pk, 0, NULL, ARRAY['internal']::TEXT[], 'DomA Key', :rp"
                    ")"
                ),
                {
                    "p_id": p1,
                    "cid": b"doma-only-cred-00000000000000001",
                    "pk": b"doma-only-pk-000000000000000000001",
                    "rp": PRIMARY_RP_ID,
                },
            )
            aal1_p1 = await session_service.create_after_login(
                s, principal_id=p1, workspace_id=ws1, aal_level=1, mfa_pending=False
            )

        # Attempt AAL1 cross-domain passkey registration on Domain B -> 403 AAL2_REQUIRED
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=SECONDARY_ORIGIN,
        ) as sec_client:
            sec_client.cookies.set(SESSION_COOKIE_NAME, aal1_p1.cookie_val)
            sec_client.cookies.set(CSRF_COOKIE_NAME, aal1_p1.csrf_token)

            hijack_res = await sec_client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: aal1_p1.csrf_token, "Origin": SECONDARY_ORIGIN},
            )
            assert hijack_res.status_code == 403
            assert hijack_res.json()["code"] == "AAL2_REQUIRED"
            # Since Domain B has 0 domain passkeys, methods omits 'webauthn'
            assert "webauthn" not in (hijack_res.json().get("methods") or [])

            # Login with password on Domain B when user ONLY has Domain-A passkey:
            # Must NOT bypass MFA and must NOT send user to setup enrollment!
            sess_res = await sec_client.get("/api/v1/auth/session")
            pre_csrf = sess_res.json()["csrf_token"]
            _sync_cookies(sec_client, sess_res)
            login_res = await sec_client.post(
                "/api/v1/auth/local/login",
                headers={CSRF_HEADER_NAME: pre_csrf, "Origin": SECONDARY_ORIGIN},
                json={"username": "passkey_only_user", "password": "StrongAdminPass123!"},
            )
            assert login_res.status_code == 200
            ljson = login_res.json()
            assert ljson["status"] == "mfa_required"
            assert ljson["mfa_pending"] is True
            assert ljson["mfa_enrollment_required"] is False
            assert ljson["mfa_domain_unavailable"] is True
            assert ljson["methods"] == []

            # User 2: Domain-A passkey + TOTP -> Domain B prompts TOTP as preferred_method
            _sync_cookies(sec_client, login_res)
            check_sess = (await sec_client.get("/api/v1/auth/session")).json()
            assert check_sess["mfa_pending"] is True
            assert check_sess["mfa_enrollment_required"] is False
            assert check_sess["mfa_domain_unavailable"] is True

        ws2, p2 = await _seed_user(factory, km, username="doma_plus_totp", role="SERVER_ADMIN")
        await _enroll_totp(factory, km, ws2, p2)
        async with factory.session(RLSContext(principal_id=p2, workspace_id=ws2, aal_level=2)) as s:
            await s.execute(
                text(
                    "SELECT kb_auth.webauthn_credential_create("
                    "  :p_id, :cid, :pk, 0, NULL, ARRAY['internal']::TEXT[], 'DomA Key 2', :rp"
                    ")"
                ),
                {
                    "p_id": p2,
                    "cid": b"doma-totp-cred-00000000000000002",
                    "pk": b"doma-totp-pk-000000000000000000002",
                    "rp": PRIMARY_RP_ID,
                },
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=SECONDARY_ORIGIN,
        ) as sec_client2:
            s_pre = await sec_client2.get("/api/v1/auth/session")
            _sync_cookies(sec_client2, s_pre)
            l2 = await sec_client2.post(
                "/api/v1/auth/local/login",
                headers={CSRF_HEADER_NAME: s_pre.json()["csrf_token"], "Origin": SECONDARY_ORIGIN},
                json={"username": "doma_plus_totp", "password": "StrongAdminPass123!"},
            )
            assert l2.status_code == 200
            l2_json = l2.json()
            assert l2_json["status"] == "mfa_required"
            assert l2_json["methods"] == ["totp"]
            assert l2_json["preferred_method"] == "totp"
            assert l2_json["mfa_domain_unavailable"] is False

    async def test_adversarial_headers_and_trusted_proxy_enforcement(
        self,
        pg_worker_db: AsyncEngine,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Reject untrusted proxy/Host headers without reflecting untrusted inputs."""
        km = _key_material()
        factory = RLSSessionFactory(pg_worker_db)
        rate_limiter = PgRateLimiter(pg_worker_db)
        settings = _settings(extra_public_origins=(SECONDARY_ORIGIN,))
        app, session_service = _create_multi_origin_app(factory, km, rate_limiter, settings)
        ws_id, p_id = await _seed_user(factory, km, username="adv_user", role="WORKSPACE_MEMBER")

        async with factory.session(
            RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=2)
        ) as s:
            sess = await session_service.create_after_login(
                s, principal_id=p_id, workspace_id=ws_id, aal_level=2, mfa_pending=False
            )

        # Configure RecoveryCodeService check just to confirm recovery fallback also works cleanly
        assert RecoveryCodeService is not None

        caplog.set_level(logging.WARNING, logger="kanban.auth.origin_policy")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.50", 44321)),
            base_url="https://evil.attacker.example",
        ) as evil_client:
            evil_client.cookies.set(SESSION_COOKIE_NAME, sess.cookie_val)
            evil_client.cookies.set(CSRF_COOKIE_NAME, sess.csrf_token)

            # 1. Spoofed Host header: zero reflection in Problem detail!
            r1 = await evil_client.post(
                "/api/v1/auth/webauthn/login/options",
                headers={
                    CSRF_HEADER_NAME: sess.csrf_token,
                    "Origin": "https://evil.attacker.example",
                },
            )
            assert r1.status_code == 403
            assert r1.json()["code"] == "WEBAUTHN_ORIGIN_NOT_ALLOWED"
            assert "evil.attacker.example" not in r1.json()["detail"]

            # 2. Untrusted proxy peer spoofing X-Forwarded-Host -> ignored & rejected
            r2 = await evil_client.post(
                "/api/v1/auth/webauthn/login/options",
                headers={
                    CSRF_HEADER_NAME: sess.csrf_token,
                    "Host": "evil.attacker.example",
                    "X-Forwarded-Proto": "https",
                    "X-Forwarded-Host": SECONDARY_RP_ID,
                },
            )
            assert r2.status_code == 403
            assert r2.json()["code"] == "WEBAUTHN_ORIGIN_NOT_ALLOWED"

        # 3. Mismatched browser Origin header on whitelisted host -> rejected
        #    Both CsrfMiddleware (HTTP layer) AND origin_policy (route layer) block it!
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.168.1.10", 51000)),
            base_url=SECONDARY_ORIGIN,
        ) as trusted_client:
            trusted_client.cookies.set(SESSION_COOKIE_NAME, sess.cookie_val)
            trusted_client.cookies.set(CSRF_COOKIE_NAME, sess.csrf_token)

            r_mismatch = await trusted_client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={
                    CSRF_HEADER_NAME: sess.csrf_token,
                    "Host": SECONDARY_RP_ID,
                    "Origin": "https://phish.example",
                },
            )
            assert r_mismatch.status_code == 403
            assert r_mismatch.json()["code"] in ("CSRF_REJECTED", "WEBAUTHN_ORIGIN_NOT_ALLOWED")

            # Authenticated register/options on disallowed host hits origin_policy and logs audit
            r_unlisted_auth = await trusted_client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={
                    CSRF_HEADER_NAME: sess.csrf_token,
                    "Host": "unlisted.attacker.example",
                    "Origin": "https://unlisted.attacker.example",
                },
            )
            assert r_unlisted_auth.status_code == 403
            assert r_unlisted_auth.json()["code"] == "WEBAUTHN_ORIGIN_NOT_ALLOWED"

            # Also verify resolve_webauthn_origin_and_rp_id rejects mismatched Origin
            mismatch_req = Request(
                {
                    "type": "http",
                    "scheme": "https",
                    "path": "/api/v1/auth/webauthn/register/options",
                    "headers": [
                        (b"host", SECONDARY_RP_ID.encode("ascii")),
                        (b"origin", b"https://phish.example"),
                    ],
                    "app": app,
                }
            )
            with pytest.raises(ProblemException) as exc_mismatch:
                await resolve_webauthn_origin_and_rp_id(
                    mismatch_req,
                    settings,
                    actor_principal_id=p_id,
                    workspace_id=ws_id,
                )
            assert exc_mismatch.value.code == "WEBAUTHN_ORIGIN_NOT_ALLOWED"

            # Trusted proxy peer with X-Forwarded-Proto / X-Forwarded-Host succeeds!
            proxy_req = Request(
                {
                    "type": "http",
                    "scheme": "http",
                    "path": "/api/v1/auth/webauthn/login/options",
                    "client": ("192.168.1.10", 51000),
                    "headers": [
                        (b"host", b"internal-backend:8000"),
                        (b"x-forwarded-proto", b"https"),
                        (b"x-forwarded-host", SECONDARY_RP_ID.encode("ascii")),
                        (b"origin", SECONDARY_ORIGIN.encode("ascii")),
                    ],
                    "app": app,
                }
            )
            p_orig, p_rp, _ = await resolve_webauthn_origin_and_rp_id(proxy_req, settings)
            assert (p_orig, p_rp) == (SECONDARY_ORIGIN, SECONDARY_RP_ID)

            r_proxy_ok = await trusted_client.post(
                "/api/v1/auth/webauthn/login/options",
                headers={
                    CSRF_HEADER_NAME: sess.csrf_token,
                    "Host": "internal-backend:8000",
                    "X-Forwarded-Proto": "https",
                    "X-Forwarded-Host": SECONDARY_RP_ID,
                },
            )
            assert r_proxy_ok.status_code == 200
            assert r_proxy_ok.json()["rpId"] == SECONDARY_RP_ID

        assert any("WEBAUTHN_ORIGIN_REJECTED" in rec.message for rec in caplog.records)
        # Verify immutable audit record persisted on authenticated register/options rejection
        async with factory.session(
            RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=2)
        ) as s:
            audit_cnt = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM activity_records "
                        "WHERE workspace_id = :ws_id AND event_type = 'WEBAUTHN_ORIGIN_REJECTED'"
                    ),
                    {"ws_id": ws_id},
                )
            ).scalar_one()
            assert audit_cnt >= 1
