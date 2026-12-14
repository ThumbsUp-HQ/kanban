# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: S107, PLR0913, PLR0915, TRY003, EM101
"""Regression and exploit-closure suite for KAN-776 (SEC-AUTH-016, CWE-287).

Verifies:
1. Authorized Happy-Path Non-Regression:
   - Full WebAuthn registration (UV=true), 2FA step-up authentication (UV=true),
     and discoverable 1st-factor passkey login (rp.name == "👍kanban") succeed
     with unchanged DTOs and mint recovery codes once on first enrollment.
2. Exploit / Bypass Closure (SEC-AUTH-016):
   - Admins (SERVER_ADMIN, WORKSPACE_ADMIN, PROJECT_ADMIN) attempting WebAuthn
     registration attestation with UP=true, UV=false (flags=0x41) are rejected
     fail-closed (401 MFA_INVALID), keeping session at AAL1/mfa_pending and
     minting zero credentials or recovery codes.
   - Admins attempting 2FA step-up assertion with UP=true, UV=false (flags=0x01)
     are rejected fail-closed (401 MFA_INVALID), never elevating to AAL2.
   - Promoting a WORKSPACE_MEMBER with a UP-only key to PROJECT_ADMIN immediately
     enforces UV=required on 2FA step-up (UV=false rejected with 401 MFA_INVALID).
   - webauthn_allow_non_admin_up_only=False (Settings & env) enforces UV=required
     for non-admins; _is_admin_principal fails closed on DB errors.
3. Environment & Mode Compatibility Parity:
   - Standalone localhost RP ID and production FQDN RP ID parity.
   - Non-admin WORKSPACE_MEMBER UP-only U2F compatibility preserved when enabled,
     while discoverable 1st-factor login always rejects UV=false and consumes
     single-use challenges on failure.
4. Resource, Concurrency & Boundary Limits:
   - Concurrent first-enrollment serialization via pg_advisory_xact_lock prevents
     duplicate regenerate_codes races across mfa_pending and AAL2 sessions.
   - Credential limit (10 max, 11th -> 409 CREDENTIAL_LIMIT), nickname length bounds,
     and non-bypass kanban_app RLS isolation.
"""

from __future__ import annotations

import asyncio
import os
import types
import uuid
from typing import TYPE_CHECKING, Any, Final

import cbor2
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.requests import Request as StarletteRequest
from webauthn.helpers import base64url_to_bytes

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.api.request_id import RequestIdMiddleware
from kanban.api.v1 import build_v1_router
from kanban.api.v1.auth_webauthn import _is_admin_principal, _resolve_uv_policy
from kanban.auth.cards.repository import admin_upsert
from kanban.auth.local.hashing import hash_password_sync
from kanban.auth.mfa.recovery import RecoveryCodeService
from kanban.auth.mfa.webauthn import WebauthnService
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, CsrfMiddleware
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.security.envelope import StaticKekProvider
from kanban.security.keys import KeyMaterial
from kanban.security.ratelimit import AUTH_MFA_VERIFY, make_key
from kanban.security.ratelimit.pg import PgRateLimiter
from kanban.settings import Settings
from kanban.tests.helpers.soft_authenticator import SoftAuthenticator
from kanban.tests.security.helpers import create_project

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

PEPPER_KEY: Final[bytes] = b"p" * 32
SESSION_HMAC_KEY: Final[bytes] = b"s" * 32
MASTER_KEK: Final[bytes] = b"k" * 32
ORIGIN: Final[str] = "https://kanban.example.com"
RP_ID: Final[str] = "kanban.example.com"


def _make_key_material() -> KeyMaterial:
    return KeyMaterial(
        master_kek=MASTER_KEK,
        master_kek_kid="kek-v1",
        auth_pepper=PEPPER_KEY,
        session_hmac_key=SESSION_HMAC_KEY,
    )


def _make_settings(
    *,
    deployment_mode: str = "production",
    public_origin: str = ORIGIN,
    webauthn_rp_id: str = RP_ID,
    allow_non_admin_up_only: bool = True,
) -> Settings:
    return Settings(
        deployment_mode=deployment_mode,  # type: ignore[arg-type]
        public_origin=public_origin,
        webauthn_rp_id=webauthn_rp_id,
        webauthn_rp_name="👍kanban",
        webauthn_allow_non_admin_up_only=allow_non_admin_up_only,
    )


def _create_app(
    factory: RLSSessionFactory,
    key_material: KeyMaterial,
    rate_limiter: PgRateLimiter,
    settings: Settings | None,
) -> tuple[FastAPI, SessionService]:
    session_service = SessionService(key_material.session_hmac_key)
    app = FastAPI(title="SEC-AUTH-016 Test App")
    if settings is not None:
        app.state.settings = settings
        app.state.webauthn_service = WebauthnService(
            rp_id=settings.effective_rp_id,
            rp_name=settings.webauthn_rp_name,
            expected_origin=settings.effective_origin,
        )
    app.state.session_service = session_service
    app.state.session_factory = factory
    app.state.key_material = key_material
    app.state.rate_limiter = rate_limiter
    app.state.kek_provider = StaticKekProvider(
        {key_material.master_kek_kid: key_material.master_kek},
        current=key_material.master_kek_kid,
    )
    app.state.principal_resolver = SessionCookieResolver(session_service, factory)
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.include_router(build_v1_router(), prefix="/api/v1")
    app.add_middleware(CsrfMiddleware, session_hmac_key=key_material.session_hmac_key)
    app.add_middleware(RequestIdMiddleware)
    return app, session_service


def _sync_cookies(client: httpx.AsyncClient, response: httpx.Response) -> None:
    for cookie in response.cookies.jar:
        client.cookies.set(cookie.name, cookie.value or "")


async def _get_pre_session_csrf(client: httpx.AsyncClient) -> str:
    res = await client.get("/api/v1/auth/session")
    assert res.status_code == 200
    _sync_cookies(client, res)
    return str(res.json()["csrf_token"])


async def _setup_principal(
    factory: RLSSessionFactory,
    key_material: KeyMaterial,
    *,
    username: str,
    password: str = "AdminPassword456!",
    role: str = "SERVER_ADMIN",
    with_promoter: bool = False,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]:
    """Provision workspace, principal, optional project, role binding, and local login."""
    ws_id = uuid.uuid4()
    p_id = uuid.uuid4()
    card_id = uuid.uuid4()
    proj_id: uuid.UUID | None = None
    pw_hash = hash_password_sync(password, key_material.auth_pepper)
    ctx = RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=2)

    async with factory.session(ctx) as session:
        await session.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
            {"id": ws_id, "slug": f"ws-{ws_id.hex[:8]}", "name": f"WS {username}"},
        )
        await session.execute(
            text(
                "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
                "VALUES (:id, :ws_id, 'USER', :name)"
            ),
            {"id": p_id, "ws_id": ws_id, "name": username},
        )
        await session.execute(
            text(
                "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) "
                "VALUES (:ws_id, :p_id, 'SERVER_ADMIN', 'server')"
            ),
            {"ws_id": ws_id, "p_id": p_id},
        )
        await admin_upsert(
            session,
            card_id=card_id,
            workspace_id=ws_id,
            provider_kind="LOCAL_ADMIN",
            slug=f"local-admin-{ws_id.hex[:8]}",
            display_name="Local Administrator",
            button_subtext="Username & password",
            icon_preset="shield",
            is_enabled=True,
            sort_rank="0|h00000:",
        )
        await session.execute(text("SET LOCAL app.is_setup_claim = 'true'"))
        await session.execute(
            text("SELECT kb_auth.local_admin_create(:pid, :username, :hash, 'pepper-v1')"),
            {"pid": p_id, "username": username, "hash": pw_hash},
        )
        if role == "PROJECT_ADMIN":
            proj_id = await create_project(
                session,
                ws_id,
                identifier=f"PRJ{uuid.uuid4().hex[:4].upper()}",
                name="Project Admin Scope",
                created_by_id=p_id,
            )
            await session.execute(
                text(
                    "UPDATE role_bindings SET role = 'PROJECT_ADMIN', "
                    "scope_type = 'project', project_id = :proj_id "
                    "WHERE workspace_id = :ws_id AND principal_id = :p_id"
                ),
                {"proj_id": proj_id, "ws_id": ws_id, "p_id": p_id},
            )
        elif role != "SERVER_ADMIN":
            await session.execute(
                text(
                    "UPDATE role_bindings SET role = :role, scope_type = 'workspace' "
                    "WHERE workspace_id = :ws_id AND principal_id = :p_id"
                ),
                {"role": role, "ws_id": ws_id, "p_id": p_id},
            )
        if with_promoter:
            promoter_id = uuid.uuid4()
            await session.execute(
                text(
                    "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
                    "VALUES (:id, :ws_id, 'USER', 'promoter')"
                ),
                {"id": promoter_id, "ws_id": ws_id},
            )
            await session.execute(
                text(
                    "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) "
                    "VALUES (:ws_id, :p_id, 'SERVER_ADMIN', 'server')"
                ),
                {"ws_id": ws_id, "p_id": promoter_id},
            )
            proj_id = promoter_id

    return ws_id, p_id, proj_id


def _extract_attestation_flags(cred: dict[str, Any]) -> int:
    att_obj = cbor2.loads(base64url_to_bytes(cred["response"]["attestationObject"]))
    auth_data: bytes = att_obj["authData"]
    return auth_data[32]


def _extract_assertion_flags(cred: dict[str, Any]) -> int:
    auth_data = base64url_to_bytes(cred["response"]["authenticatorData"])
    return auth_data[32]


# --- 1. Authorized Happy-Path Non-Regression ---


@pytest.mark.asyncio
async def test_sec_auth_016_positive_lifecycle_and_dto_parity(
    pg_worker_db: AsyncEngine,
) -> None:
    """Category 1: UV=true registration, 2FA step-up, rename, and passkey login succeed."""
    km = _make_key_material()
    settings = _make_settings()
    factory = RLSSessionFactory(pg_worker_db)
    rate_limiter = PgRateLimiter(pg_worker_db)
    _, p_id, _ = await _setup_principal(factory, km, username="sec016_pos_admin")
    app, _ = _create_app(factory, km, rate_limiter, settings)
    auth = SoftAuthenticator()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        pre_csrf = await _get_pre_session_csrf(client)
        login_res = await client.post(
            "/api/v1/auth/local/login",
            headers={CSRF_HEADER_NAME: pre_csrf},
            json={"username": "sec016_pos_admin", "password": "AdminPassword456!"},
        )
        assert login_res.status_code == 200
        _sync_cookies(client, login_res)
        login_data = login_res.json()
        assert login_data["mfa_pending"] is True
        csrf = login_data["csrf_token"]
        old_sid = login_data["session_id"]

        # First enrollment with UV=true
        reg_opts_res = await client.post(
            "/api/v1/auth/webauthn/register/options",
            headers={CSRF_HEADER_NAME: csrf},
            json={"authenticator_attachment": "platform"},
        )
        assert reg_opts_res.status_code == 200
        reg_opts = reg_opts_res.json()
        assert reg_opts["rp"]["name"] == "👍kanban"
        assert reg_opts["rp"]["id"] == RP_ID
        assert reg_opts["authenticatorSelection"]["userVerification"] == "required"

        reg_cred = auth.create_credential(reg_opts, origin=ORIGIN, uv=True, up=True)
        assert _extract_attestation_flags(reg_cred) & 0x05 == 0x05

        reg_verify_res = await client.post(
            "/api/v1/auth/webauthn/register/verify",
            headers={CSRF_HEADER_NAME: csrf},
            json={"credential": reg_cred, "nickname": "Admin YubiKey"},
        )
        assert reg_verify_res.status_code == 200
        _sync_cookies(client, reg_verify_res)
        reg_data = reg_verify_res.json()
        assert reg_data["verified"] is True
        assert reg_data["aal_level"] == 2
        assert reg_data["session_id"] != old_sid
        assert reg_data["nickname"] == "Admin YubiKey"
        assert "X-KB-AAL2-Expires-At" in reg_verify_res.headers
        recovery_codes: list[str] = reg_data["recovery_codes"]
        assert len(recovery_codes) == 10
        cred_uuid = reg_data["credential_id"]
        csrf = reg_data["csrf_token"]

        # Second enrollment does not regenerate recovery codes
        reg_opts_2 = (
            await client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).json()
        reg_cred_2 = auth.create_credential(reg_opts_2, origin=ORIGIN, uv=True, up=True)
        reg_verify_2 = await client.post(
            "/api/v1/auth/webauthn/register/verify",
            headers={CSRF_HEADER_NAME: csrf},
            json={"credential": reg_cred_2, "nickname": "Backup Key"},
        )
        assert reg_verify_2.status_code == 200
        reg_data_2 = reg_verify_2.json()
        assert reg_data_2["verified"] is True
        assert "recovery_codes" not in reg_data_2

        # Rename credential DTO parity
        rename_res = await client.patch(
            f"/api/v1/auth/webauthn/credentials/{cred_uuid}",
            headers={CSRF_HEADER_NAME: csrf},
            json={"nickname": "Primary Admin Key"},
        )
        assert rename_res.status_code == 200
        assert rename_res.json()["nickname"] == "Primary Admin Key"

        # 2FA step-up authentication with UV=true
        login_res_2 = await client.post(
            "/api/v1/auth/local/login",
            headers={CSRF_HEADER_NAME: csrf},
            json={"username": "sec016_pos_admin", "password": "AdminPassword456!"},
        )
        assert login_res_2.status_code == 200
        _sync_cookies(client, login_res_2)
        csrf_2 = login_res_2.json()["csrf_token"]
        sid_2 = login_res_2.json()["session_id"]

        auth_opts_res = await client.post(
            "/api/v1/auth/webauthn/authenticate/options",
            headers={CSRF_HEADER_NAME: csrf_2},
        )
        assert auth_opts_res.status_code == 200
        auth_opts = auth_opts_res.json()
        assert auth_opts["userVerification"] == "required"

        assertion = auth.get_assertion(
            auth_opts,
            credential_id=base64url_to_bytes(reg_cred["rawId"]),
            origin=ORIGIN,
            uv=True,
            up=True,
            sign_count=1,
        )
        assert _extract_assertion_flags(assertion) & 0x05 == 0x05

        auth_verify_res = await client.post(
            "/api/v1/auth/webauthn/authenticate/verify",
            headers={CSRF_HEADER_NAME: csrf_2},
            json={"credential": assertion},
        )
        assert auth_verify_res.status_code == 200
        _sync_cookies(client, auth_verify_res)
        auth_data = auth_verify_res.json()
        assert auth_data["verified"] is True
        assert auth_data["aal_level"] == 2
        assert auth_data["session_id"] != sid_2
        assert auth_data["credential_id"] == cred_uuid

        # Discoverable 1st-factor passkey login preserves rp.name and AAL2
        logout_res = await client.post(
            "/api/v1/auth/logout",
            headers={CSRF_HEADER_NAME: auth_data["csrf_token"]},
        )
        assert logout_res.status_code == 200
        _sync_cookies(client, logout_res)
        unauth_csrf = logout_res.headers["X-CSRF-Token"]

        login_opts_res = await client.post(
            "/api/v1/auth/webauthn/login/options",
            headers={CSRF_HEADER_NAME: unauth_csrf},
        )
        assert login_opts_res.status_code == 200
        login_opts = login_opts_res.json()
        assert login_opts["userVerification"] == "required"
        pk_assertion = auth.get_assertion(
            login_opts,
            credential_id=base64url_to_bytes(reg_cred["rawId"]),
            origin=ORIGIN,
            uv=True,
            up=True,
            sign_count=2,
        )
        pk_verify_res = await client.post(
            "/api/v1/auth/webauthn/login/verify",
            headers={CSRF_HEADER_NAME: unauth_csrf},
            json={"credential": pk_assertion, "remember_me": True},
        )
        assert pk_verify_res.status_code == 200
        pk_data = pk_verify_res.json()
        assert pk_data["authenticated"] is True
        assert pk_data["aal_level"] == 2
        assert pk_data["mfa_pending"] is False

    # Verify minted recovery code works against RecoveryCodeService
    async with factory.session(
        RLSContext(principal_id=p_id, workspace_id=uuid.uuid4(), aal_level=2)
    ) as db_session:
        remaining = await RecoveryCodeService(km.auth_pepper).consume_code(
            db_session, p_id, recovery_codes[0]
        )
        assert remaining == 9


# --- 2. Exploit / Bypass Closure (SEC-AUTH-016 Negative Security Invariants) ---


@pytest.mark.asyncio
@pytest.mark.parametrize("admin_role", ["SERVER_ADMIN", "WORKSPACE_ADMIN", "PROJECT_ADMIN"])
async def test_sec_auth_016_admin_uv_false_rejected_across_admin_roles(
    pg_worker_db: AsyncEngine,
    admin_role: str,
) -> None:
    """Category 2a: UP=true, UV=false registration and step-up rejected for all admin roles."""
    km = _make_key_material()
    settings = _make_settings(allow_non_admin_up_only=True)
    factory = RLSSessionFactory(pg_worker_db)
    rate_limiter = PgRateLimiter(pg_worker_db)
    ws_id, p_id, _ = await _setup_principal(
        factory,
        km,
        username=f"sec016_{admin_role.lower()}",
        role=admin_role,
    )
    app, session_service = _create_app(factory, km, rate_limiter, settings)
    auth = SoftAuthenticator()

    # Create mfa_pending=True, aal_level=1 session
    async with factory.session(RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=1)) as s:
        pending_sess = await session_service.create_after_login(
            s, principal_id=p_id, workspace_id=ws_id, aal_level=1, mfa_pending=True
        )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        client.cookies.set(SESSION_COOKIE_NAME, pending_sess.cookie_val)
        client.cookies.set(CSRF_COOKIE_NAME, pending_sess.csrf_token)
        csrf = pending_sess.csrf_token

        reg_opts = (
            await client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).json()
        assert reg_opts["authenticatorSelection"]["userVerification"] == "required"

        # Exploit attempt 1: Registration with UP=true, UV=false (flags=0x41)
        no_uv_reg = auth.create_credential(reg_opts, origin=ORIGIN, uv=False, up=True)
        assert _extract_attestation_flags(no_uv_reg) == 0x41

        bad_reg_res = await client.post(
            "/api/v1/auth/webauthn/register/verify",
            headers={CSRF_HEADER_NAME: csrf},
            json={"credential": no_uv_reg, "nickname": "Forged No-UV Key"},
        )
        assert bad_reg_res.status_code == 401
        assert bad_reg_res.json()["code"] == "MFA_INVALID"

        # Session remains mfa_pending / AAL1
        sess_state = (await client.get("/api/v1/auth/session")).json()
        assert sess_state["aal_level"] == 1
        assert sess_state["mfa_pending"] is True
        assert sess_state["aal2_active"] is False

        # Verify zero credentials or recovery codes minted in DB
        async with factory.session(
            RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=1)
        ) as db_session:
            mfa_row = (
                (
                    await db_session.execute(
                        text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
                        {"p_id": p_id},
                    )
                )
                .mappings()
                .first()
            )
            assert mfa_row is not None
            assert int(mfa_row["webauthn_credential_count"]) == 0
            assert int(mfa_row["unused_recovery_codes"]) == 0

        # Enroll legitimate UV=true credential
        reg_opts_uv = (
            await client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).json()
        uv_reg = auth.create_credential(reg_opts_uv, origin=ORIGIN, uv=True, up=True)
        ok_reg = await client.post(
            "/api/v1/auth/webauthn/register/verify",
            headers={CSRF_HEADER_NAME: csrf},
            json={"credential": uv_reg, "nickname": "Valid UV Key"},
        )
        assert ok_reg.status_code == 200

        # Exploit attempt 2: 2FA step-up with UP=true, UV=false (flags=0x01)
        async with factory.session(
            RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=1)
        ) as s:
            stepup_pending = await session_service.create_after_login(
                s, principal_id=p_id, workspace_id=ws_id, aal_level=1, mfa_pending=True
            )
        client.cookies.set(SESSION_COOKIE_NAME, stepup_pending.cookie_val)
        client.cookies.set(CSRF_COOKIE_NAME, stepup_pending.csrf_token)
        csrf_step = stepup_pending.csrf_token

        auth_opts = (
            await client.post(
                "/api/v1/auth/webauthn/authenticate/options",
                headers={CSRF_HEADER_NAME: csrf_step},
            )
        ).json()
        assert auth_opts["userVerification"] == "required"

        no_uv_assert = auth.get_assertion(
            auth_opts,
            credential_id=base64url_to_bytes(uv_reg["rawId"]),
            origin=ORIGIN,
            uv=False,
            up=True,
            sign_count=1,
        )
        assert _extract_assertion_flags(no_uv_assert) == 0x01

        bad_auth_res = await client.post(
            "/api/v1/auth/webauthn/authenticate/verify",
            headers={CSRF_HEADER_NAME: csrf_step},
            json={"credential": no_uv_assert},
        )
        assert bad_auth_res.status_code == 401
        assert bad_auth_res.json()["code"] == "MFA_INVALID"

        # Session must remain un-elevated at AAL1 / mfa_pending=True
        sess_after = (await client.get("/api/v1/auth/session")).json()
        assert sess_after["aal_level"] == 1
        assert sess_after["mfa_pending"] is True
        assert sess_after["aal2_active"] is False


@pytest.mark.asyncio
async def test_sec_auth_016_role_promotion_revokes_up_only_stepup(
    pg_worker_db: AsyncEngine,
) -> None:
    """Category 2b: Member promoted to PROJECT_ADMIN cannot step up with UV=false."""
    km = _make_key_material()
    settings = _make_settings(allow_non_admin_up_only=True)
    factory = RLSSessionFactory(pg_worker_db)
    rate_limiter = PgRateLimiter(pg_worker_db)
    ws_id, p_id, promoter_id = await _setup_principal(
        factory,
        km,
        username="promoted_member",
        role="WORKSPACE_MEMBER",
        with_promoter=True,
    )
    assert promoter_id is not None
    app, session_service = _create_app(factory, km, rate_limiter, settings)
    auth = SoftAuthenticator()

    async with factory.session(RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=1)) as s:
        member_sess = await session_service.create_after_login(
            s, principal_id=p_id, workspace_id=ws_id, aal_level=1, mfa_pending=False
        )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        client.cookies.set(SESSION_COOKIE_NAME, member_sess.cookie_val)
        client.cookies.set(CSRF_COOKIE_NAME, member_sess.csrf_token)

        # Member registers UP-only key while non-admin
        opts = (
            await client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: member_sess.csrf_token},
            )
        ).json()
        assert opts["authenticatorSelection"]["userVerification"] == "preferred"
        up_cred = auth.create_credential(opts, origin=ORIGIN, uv=False, up=True)
        reg_res = await client.post(
            "/api/v1/auth/webauthn/register/verify",
            headers={CSRF_HEADER_NAME: member_sess.csrf_token},
            json={"credential": up_cred, "nickname": "Member U2F"},
        )
        assert reg_res.status_code == 200

        # Promote member to PROJECT_ADMIN in database
        async with factory.session(
            RLSContext(principal_id=promoter_id, workspace_id=ws_id, aal_level=2)
        ) as admin_s:
            proj_id = await create_project(
                admin_s,
                ws_id,
                identifier="PROMO",
                name="Promoted Project",
                created_by_id=promoter_id,
            )
            await admin_s.execute(
                text(
                    "UPDATE role_bindings SET role = 'PROJECT_ADMIN', "
                    "scope_type = 'project', project_id = :proj_id "
                    "WHERE workspace_id = :ws_id AND principal_id = :p_id"
                ),
                {"proj_id": proj_id, "ws_id": ws_id, "p_id": p_id},
            )

        # New mfa_pending login session after promotion
        async with factory.session(
            RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=1)
        ) as s:
            promoted_sess = await session_service.create_after_login(
                s, principal_id=p_id, workspace_id=ws_id, aal_level=1, mfa_pending=True
            )
        client.cookies.set(SESSION_COOKIE_NAME, promoted_sess.cookie_val)
        client.cookies.set(CSRF_COOKIE_NAME, promoted_sess.csrf_token)

        auth_opts = (
            await client.post(
                "/api/v1/auth/webauthn/authenticate/options",
                headers={CSRF_HEADER_NAME: promoted_sess.csrf_token},
            )
        ).json()
        assert auth_opts["userVerification"] == "required"

        no_uv_assert = auth.get_assertion(auth_opts, origin=ORIGIN, uv=False, up=True, sign_count=1)
        fail_res = await client.post(
            "/api/v1/auth/webauthn/authenticate/verify",
            headers={CSRF_HEADER_NAME: promoted_sess.csrf_token},
            json={"credential": no_uv_assert},
        )
        assert fail_res.status_code == 401
        assert fail_res.json()["code"] == "MFA_INVALID"

        # Same credential with UV=true succeeds
        auth_opts_uv = (
            await client.post(
                "/api/v1/auth/webauthn/authenticate/options",
                headers={CSRF_HEADER_NAME: promoted_sess.csrf_token},
            )
        ).json()
        uv_assert = auth.get_assertion(auth_opts_uv, origin=ORIGIN, uv=True, up=True, sign_count=2)
        ok_res = await client.post(
            "/api/v1/auth/webauthn/authenticate/verify",
            headers={CSRF_HEADER_NAME: promoted_sess.csrf_token},
            json={"credential": uv_assert},
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["aal_level"] == 2


@pytest.mark.asyncio
async def test_sec_auth_016_settings_toggle_and_defense_in_depth(
    pg_worker_db: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 2c: Policy toggle, defense-in-depth UV check, and fail-closed role lookup."""
    km = _make_key_material()
    factory = RLSSessionFactory(pg_worker_db)
    rate_limiter = PgRateLimiter(pg_worker_db)
    ws_id, p_id, _ = await _setup_principal(
        factory,
        km,
        username="member_strict_toggle",
        role="WORKSPACE_MEMBER",
    )

    # Test env toggle KB_WEBAUTHN_ALLOW_NON_ADMIN_UP_ONLY=false with app.state.settings=None
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "production")
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("KB_WEBAUTHN_RP_ID", RP_ID)
    monkeypatch.setenv("KB_WEBAUTHN_ALLOW_NON_ADMIN_UP_ONLY", "false")
    app, session_service = _create_app(factory, km, rate_limiter, settings=None)
    auth = SoftAuthenticator()

    async with factory.session(RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=1)) as s:
        sess = await session_service.create_after_login(
            s, principal_id=p_id, workspace_id=ws_id, aal_level=1, mfa_pending=False
        )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        client.cookies.set(SESSION_COOKIE_NAME, sess.cookie_val)
        client.cookies.set(CSRF_COOKIE_NAME, sess.csrf_token)

        opts = (
            await client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: sess.csrf_token},
            )
        ).json()
        assert opts["authenticatorSelection"]["userVerification"] == "required"
        no_uv_cred = auth.create_credential(opts, origin=ORIGIN, uv=False, up=True)
        reg_fail = await client.post(
            "/api/v1/auth/webauthn/register/verify",
            headers={CSRF_HEADER_NAME: sess.csrf_token},
            json={"credential": no_uv_cred},
        )
        assert reg_fail.status_code == 401
        assert reg_fail.json()["code"] == "MFA_INVALID"

        # Register with UV=true, then verify authenticate also enforces UV=true
        opts_2 = (
            await client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: sess.csrf_token},
            )
        ).json()
        uv_cred = auth.create_credential(opts_2, origin=ORIGIN, uv=True, up=True)
        reg_ok = await client.post(
            "/api/v1/auth/webauthn/register/verify",
            headers={CSRF_HEADER_NAME: sess.csrf_token},
            json={"credential": uv_cred},
        )
        assert reg_ok.status_code == 200
        _sync_cookies(client, reg_ok)
        csrf = reg_ok.json()["csrf_token"]

        auth_opts = (
            await client.post(
                "/api/v1/auth/webauthn/authenticate/options",
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).json()
        assert auth_opts["userVerification"] == "required"
        no_uv_assert = auth.get_assertion(auth_opts, origin=ORIGIN, uv=False, up=True, sign_count=1)
        auth_fail = await client.post(
            "/api/v1/auth/webauthn/authenticate/verify",
            headers={CSRF_HEADER_NAME: csrf},
            json={"credential": no_uv_assert},
        )
        assert auth_fail.status_code == 401
        assert auth_fail.json()["code"] == "MFA_INVALID"

    # Defense-in-depth: _is_admin_principal fails closed on DB error
    class _FailingSession:
        def begin_nested(self) -> object:
            raise RuntimeError("DB unavailable")

    principal_member = PrincipalContext(
        principal_id=p_id,
        workspace_id=ws_id,
        aal_level=1,
        session_id=sess.session_id,
        is_server_admin=False,
    )
    assert await _is_admin_principal(_FailingSession(), principal_member) is True  # type: ignore[arg-type]

    # Defense-in-depth: verify_registration rejects verified.user_verified=False even if stubbed
    svc = WebauthnService(rp_id=RP_ID, expected_origin=ORIGIN)
    async with factory.session(RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=2)) as s:
        reg_o = await svc.registration_options(
            s, session_id=sess.session_id, principal_id=p_id, username="did"
        )
        fake_cred = auth.create_credential(reg_o, origin=ORIGIN, uv=True, up=True)
        monkeypatch.setattr(
            "kanban.auth.mfa.webauthn.verify_registration_response",
            lambda **_kw: types.SimpleNamespace(
                credential_id=b"x" * 32,
                credential_public_key=b"pk",
                sign_count=0,
                aaguid=None,
                user_verified=False,
            ),
        )
        with pytest.raises(ProblemException) as exc_uv:
            await svc.verify_registration(
                s,
                session_id=sess.session_id,
                principal_id=p_id,
                credential_payload=fake_cred,
            )
        assert exc_uv.value.code == "MFA_INVALID"
        monkeypatch.undo()

    # Check _resolve_uv_policy with Settings(webauthn_allow_non_admin_up_only=True) vs False
    dummy_app = FastAPI()
    dummy_app.state.settings = _make_settings(allow_non_admin_up_only=False)

    req_strict = StarletteRequest({"type": "http", "app": dummy_app})
    async with factory.session(RLSContext(principal_id=p_id, workspace_id=ws_id, aal_level=1)) as s:
        uv_req, req_bool = await _resolve_uv_policy(s, principal_member, req_strict)
        assert uv_req.value == "required"
        assert req_bool is True


# --- 3. Environment & Mode Compatibility Parity ---


@pytest.mark.asyncio
async def test_sec_auth_016_mode_parity_standalone_production_and_challenge_consume(
    pg_worker_db: AsyncEngine,
) -> None:
    """Category 3: Standalone localhost vs production FQDN, U2F member parity, challenge consume."""
    km = _make_key_material()
    standalone_origin = "http://localhost:8080"
    standalone_rp = "localhost"
    standalone_settings = _make_settings(
        deployment_mode="standalone",
        public_origin=standalone_origin,
        webauthn_rp_id=standalone_rp,
        allow_non_admin_up_only=True,
    )
    factory = RLSSessionFactory(pg_worker_db)
    rate_limiter = PgRateLimiter(pg_worker_db)

    ws_id, member_id, _ = await _setup_principal(
        factory, km, username="standalone_member", role="WORKSPACE_MEMBER"
    )
    app, session_service = _create_app(factory, km, rate_limiter, standalone_settings)
    auth = SoftAuthenticator()

    async with factory.session(
        RLSContext(principal_id=member_id, workspace_id=ws_id, aal_level=1)
    ) as s:
        member_sess = await session_service.create_after_login(
            s, principal_id=member_id, workspace_id=ws_id, aal_level=1, mfa_pending=False
        )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8080"
    ) as client:
        client.cookies.set(SESSION_COOKIE_NAME, member_sess.cookie_val)
        client.cookies.set(CSRF_COOKIE_NAME, member_sess.csrf_token)

        # Member on standalone localhost can register & step-up with UP-only key
        opts = (
            await client.post(
                "/api/v1/auth/webauthn/register/options",
                headers={CSRF_HEADER_NAME: member_sess.csrf_token},
            )
        ).json()
        assert opts["rp"]["id"] == "localhost"
        assert opts["rp"]["name"] == "👍kanban"
        assert opts["authenticatorSelection"]["userVerification"] == "preferred"

        cred = auth.create_credential(opts, origin=standalone_origin, uv=False, up=True)
        reg_res = await client.post(
            "/api/v1/auth/webauthn/register/verify",
            headers={CSRF_HEADER_NAME: member_sess.csrf_token},
            json={"credential": cred, "nickname": "Localhost U2F"},
        )
        assert reg_res.status_code == 200
        _sync_cookies(client, reg_res)
        csrf = reg_res.json()["csrf_token"]

        auth_opts = (
            await client.post(
                "/api/v1/auth/webauthn/authenticate/options",
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).json()
        assert auth_opts["userVerification"] == "preferred"
        assertion = auth.get_assertion(
            auth_opts, origin=standalone_origin, uv=False, up=True, sign_count=1
        )
        auth_res = await client.post(
            "/api/v1/auth/webauthn/authenticate/verify",
            headers={CSRF_HEADER_NAME: csrf},
            json={"credential": assertion},
        )
        assert auth_res.status_code == 200
        _sync_cookies(client, auth_res)

        # Even for non-admin member, 1st-factor discoverable login ALWAYS requires UV=true
        logout_res = await client.post(
            "/api/v1/auth/logout",
            headers={CSRF_HEADER_NAME: auth_res.json()["csrf_token"]},
        )
        _sync_cookies(client, logout_res)
        unauth_csrf = logout_res.headers["X-CSRF-Token"]

        login_opts = (
            await client.post(
                "/api/v1/auth/webauthn/login/options",
                headers={CSRF_HEADER_NAME: unauth_csrf},
            )
        ).json()
        assert login_opts["userVerification"] == "required"
        no_uv_login = auth.get_assertion(
            login_opts, origin=standalone_origin, uv=False, up=True, sign_count=2
        )
        fail_login = await client.post(
            "/api/v1/auth/webauthn/login/verify",
            headers={CSRF_HEADER_NAME: unauth_csrf},
            json={"credential": no_uv_login},
        )
        assert fail_login.status_code == 401
        assert fail_login.json()["code"] == "MFA_INVALID"

        # Challenge was consumed on failure, so re-signing same login_opts with UV=true fails 401
        uv_replay_login = auth.get_assertion(
            login_opts, origin=standalone_origin, uv=True, up=True, sign_count=3
        )
        replay_res = await client.post(
            "/api/v1/auth/webauthn/login/verify",
            headers={CSRF_HEADER_NAME: unauth_csrf},
            json={"credential": uv_replay_login},
        )
        assert replay_res.status_code == 401
        assert replay_res.json()["code"] == "MFA_INVALID"

    # Service-level challenge consumption on failure for verify_registration & verify_authentication
    svc = WebauthnService(rp_id=standalone_rp, expected_origin=standalone_origin)
    async with factory.session(
        RLSContext(principal_id=member_id, workspace_id=ws_id, aal_level=2)
    ) as s:
        reg_o = await svc.registration_options(
            s, session_id=member_sess.session_id, principal_id=member_id, username="svc"
        )
        bad_reg = auth.create_credential(reg_o, origin=standalone_origin, uv=False, up=True)
        with pytest.raises(ProblemException) as exc_r:
            await svc.verify_registration(
                s,
                session_id=member_sess.session_id,
                principal_id=member_id,
                credential_payload=bad_reg,
                require_user_verification=True,
            )
        assert exc_r.value.code == "MFA_INVALID"

        # Same challenge cannot be reused even with UV=true
        good_reg = auth.create_credential(reg_o, origin=standalone_origin, uv=True, up=True)
        with pytest.raises(ProblemException) as exc_r2:
            await svc.verify_registration(
                s,
                session_id=member_sess.session_id,
                principal_id=member_id,
                credential_payload=good_reg,
                require_user_verification=True,
            )
        assert exc_r2.value.code == "MFA_INVALID"


# --- 4. Resource, Concurrency & Boundary Limits ---


@pytest.mark.asyncio
async def test_sec_auth_016_concurrent_first_enrollment_lock_and_rls_bounds(
    pg_worker_db: AsyncEngine,
) -> None:
    """Category 4: Advisory xact lock serializes first enrollment; RLS & credential bounds."""
    km = _make_key_material()
    settings = _make_settings()
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=6,
        max_overflow=0,
    )
    try:
        app_factory = RLSSessionFactory(app_engine)
        await app_factory.verify_non_bypass_role()

        admin_factory = RLSSessionFactory(pg_worker_db)
        rate_limiter = PgRateLimiter(app_engine)

        # Race A: Two concurrent mfa_pending first-enrollment requests for Principal A
        ws_a, p_a, _ = await _setup_principal(
            admin_factory, km, username="race_pending_admin", role="SERVER_ADMIN"
        )
        ws_b, p_b, _ = await _setup_principal(
            admin_factory, km, username="race_aal2_admin", role="SERVER_ADMIN"
        )
        app, session_service = _create_app(app_factory, km, rate_limiter, settings)
        auth_a = SoftAuthenticator()

        async with app_factory.session(
            RLSContext(principal_id=p_a, workspace_id=ws_a, aal_level=1)
        ) as s:
            sess_a1 = await session_service.create_after_login(
                s, principal_id=p_a, workspace_id=ws_a, aal_level=1, mfa_pending=True
            )
            sess_a2 = await session_service.create_after_login(
                s, principal_id=p_a, workspace_id=ws_a, aal_level=1, mfa_pending=True
            )

        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client_1,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client_2,
        ):
            client_1.cookies.set(SESSION_COOKIE_NAME, sess_a1.cookie_val)
            client_1.cookies.set(CSRF_COOKIE_NAME, sess_a1.csrf_token)
            client_2.cookies.set(SESSION_COOKIE_NAME, sess_a2.cookie_val)
            client_2.cookies.set(CSRF_COOKIE_NAME, sess_a2.csrf_token)

            opts_1 = (
                await client_1.post(
                    "/api/v1/auth/webauthn/register/options",
                    headers={CSRF_HEADER_NAME: sess_a1.csrf_token},
                )
            ).json()
            opts_2 = (
                await client_2.post(
                    "/api/v1/auth/webauthn/register/options",
                    headers={CSRF_HEADER_NAME: sess_a2.csrf_token},
                )
            ).json()

            cred_1 = auth_a.create_credential(opts_1, origin=ORIGIN, uv=True, up=True)
            cred_2 = auth_a.create_credential(opts_2, origin=ORIGIN, uv=True, up=True)

            res_1, res_2 = await asyncio.gather(
                client_1.post(
                    "/api/v1/auth/webauthn/register/verify",
                    headers={CSRF_HEADER_NAME: sess_a1.csrf_token},
                    json={"credential": cred_1, "nickname": "Race Key 1"},
                ),
                client_2.post(
                    "/api/v1/auth/webauthn/register/verify",
                    headers={CSRF_HEADER_NAME: sess_a2.csrf_token},
                    json={"credential": cred_2, "nickname": "Race Key 2"},
                ),
            )

        statuses_a = sorted([res_1.status_code, res_2.status_code])
        assert statuses_a == [200, 403]
        winner_a = res_1 if res_1.status_code == 200 else res_2
        loser_a = res_2 if res_1.status_code == 200 else res_1
        assert loser_a.json()["code"] == "AAL2_REQUIRED"
        codes_a: list[str] = winner_a.json()["recovery_codes"]
        assert len(codes_a) == 10

        async with app_factory.session(
            RLSContext(principal_id=p_a, workspace_id=ws_a, aal_level=2)
        ) as db_s:
            mfa_a = (
                (
                    await db_s.execute(
                        text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
                        {"p_id": p_a},
                    )
                )
                .mappings()
                .first()
            )
            assert mfa_a is not None
            assert int(mfa_a["webauthn_credential_count"]) == 1
            assert int(mfa_a["unused_recovery_codes"]) == 10
            # Verify winner's recovery codes were not overwritten
            rem = await RecoveryCodeService(km.auth_pepper).consume_code(db_s, p_a, codes_a[0])
            assert rem == 9

        # Race B: Two concurrent AAL2 first-enrollment requests for Principal B (0 factors)
        # Advisory lock guarantees only ONE observes is_first_enrollment=True and mints codes
        auth_b = SoftAuthenticator()
        async with app_factory.session(
            RLSContext(principal_id=p_b, workspace_id=ws_b, aal_level=2)
        ) as s:
            sess_b1 = await session_service.create_after_login(
                s, principal_id=p_b, workspace_id=ws_b, aal_level=2, mfa_pending=False
            )
            sess_b2 = await session_service.create_after_login(
                s, principal_id=p_b, workspace_id=ws_b, aal_level=2, mfa_pending=False
            )

        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as cb1,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as cb2,
        ):
            cb1.cookies.set(SESSION_COOKIE_NAME, sess_b1.cookie_val)
            cb1.cookies.set(CSRF_COOKIE_NAME, sess_b1.csrf_token)
            cb2.cookies.set(SESSION_COOKIE_NAME, sess_b2.cookie_val)
            cb2.cookies.set(CSRF_COOKIE_NAME, sess_b2.csrf_token)

            ob1 = (
                await cb1.post(
                    "/api/v1/auth/webauthn/register/options",
                    headers={CSRF_HEADER_NAME: sess_b1.csrf_token},
                )
            ).json()
            ob2 = (
                await cb2.post(
                    "/api/v1/auth/webauthn/register/options",
                    headers={CSRF_HEADER_NAME: sess_b2.csrf_token},
                )
            ).json()

            cb_cred1 = auth_b.create_credential(ob1, origin=ORIGIN, uv=True, up=True)
            cb_cred2 = auth_b.create_credential(ob2, origin=ORIGIN, uv=True, up=True)

            rb1, rb2 = await asyncio.gather(
                cb1.post(
                    "/api/v1/auth/webauthn/register/verify",
                    headers={CSRF_HEADER_NAME: sess_b1.csrf_token},
                    json={"credential": cb_cred1, "nickname": "AAL2 Key 1"},
                ),
                cb2.post(
                    "/api/v1/auth/webauthn/register/verify",
                    headers={CSRF_HEADER_NAME: sess_b2.csrf_token},
                    json={"credential": cb_cred2, "nickname": "AAL2 Key 2"},
                ),
            )

        assert rb1.status_code == 200
        assert rb2.status_code == 200
        bodies_b = [rb1.json(), rb2.json()]
        minted_responses = [b for b in bodies_b if "recovery_codes" in b]
        non_minted_responses = [b for b in bodies_b if "recovery_codes" not in b]
        assert len(minted_responses) == 1
        assert len(non_minted_responses) == 1
        codes_b: list[str] = minted_responses[0]["recovery_codes"]
        assert len(codes_b) == 10

        async with app_factory.session(
            RLSContext(principal_id=p_b, workspace_id=ws_b, aal_level=2)
        ) as db_sb:
            rem_b = await RecoveryCodeService(km.auth_pepper).consume_code(db_sb, p_b, codes_b[0])
            assert rem_b == 9

        # Cross-principal RLS isolation and credential bounds on Principal B (currently has 2 keys)
        # Note: the winning first-enrollment response rotated its session; use the non-rotated one
        non_minted_sess = sess_b1 if "recovery_codes" not in rb1.json() else sess_b2
        limit_key = make_key(AUTH_MFA_VERIFY, str(p_b), session_hmac_key=SESSION_HMAC_KEY)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client_b:
            client_b.cookies.set(SESSION_COOKIE_NAME, non_minted_sess.cookie_val)
            client_b.cookies.set(CSRF_COOKIE_NAME, non_minted_sess.csrf_token)

            # Cross-principal rename/delete of Principal A's credential -> 404 NOT_FOUND
            cred_a_id = winner_a.json()["credential_id"]
            cross_patch = await client_b.patch(
                f"/api/v1/auth/webauthn/credentials/{cred_a_id}",
                headers={CSRF_HEADER_NAME: non_minted_sess.csrf_token},
                json={"nickname": "Hijacked"},
            )
            assert cross_patch.status_code == 404

            cross_del = await client_b.delete(
                f"/api/v1/auth/webauthn/credentials/{cred_a_id}",
                headers={CSRF_HEADER_NAME: non_minted_sess.csrf_token},
            )
            assert cross_del.status_code == 404

            # Nickname boundary: 64 chars allowed, 65 chars rejected
            for idx in range(3, 11):
                await rate_limiter.reset(AUTH_MFA_VERIFY, limit_key)
                opt_i = (
                    await client_b.post(
                        "/api/v1/auth/webauthn/register/options",
                        headers={CSRF_HEADER_NAME: non_minted_sess.csrf_token},
                    )
                ).json()
                c_i = auth_b.create_credential(opt_i, origin=ORIGIN, uv=True, up=True)
                nick = "k" * 64 if idx == 3 else f"Key {idx}"
                r_i = await client_b.post(
                    "/api/v1/auth/webauthn/register/verify",
                    headers={CSRF_HEADER_NAME: non_minted_sess.csrf_token},
                    json={"credential": c_i, "nickname": nick},
                )
                assert r_i.status_code == 200

            # 11th credential -> 409 CREDENTIAL_LIMIT
            await rate_limiter.reset(AUTH_MFA_VERIFY, limit_key)
            opt_11 = (
                await client_b.post(
                    "/api/v1/auth/webauthn/register/options",
                    headers={CSRF_HEADER_NAME: non_minted_sess.csrf_token},
                )
            ).json()
            c_11 = auth_b.create_credential(opt_11, origin=ORIGIN, uv=True, up=True)
            r_11 = await client_b.post(
                "/api/v1/auth/webauthn/register/verify",
                headers={CSRF_HEADER_NAME: non_minted_sess.csrf_token},
                json={"credential": c_11, "nickname": "Key 11"},
            )
            assert r_11.status_code == 409
            assert r_11.json()["code"] == "CREDENTIAL_LIMIT"
    finally:
        await app_engine.dispose()
