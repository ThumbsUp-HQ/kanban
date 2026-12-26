# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-812 (SEC-AUTH-020, CWE-778).

Verifies that failed MFA verification attempts commit immutable ``MFA_FAILED``
audit ledger records instead of discarding them via transaction rollback when
``ProblemException(code="MFA_INVALID", status=401)`` is raised:

1. Authorized Happy-Path Non-Regression (Positive):
   - Valid TOTP and single-use recovery code verification succeed, emit
     ``MFA_VERIFIED`` (and ``RECOVERY_CODE_USED``), rotate session/CSRF to AAL2,
     and preserve response DTOs and ``GET /api/v1/auth/mfa/status``.
2. Exploit / Bypass Closure (SEC-AUTH-020 Negative Security Invariant):
   - Invalid TOTP code on ``POST /api/v1/auth/mfa/verify`` returns ``401 MFA_INVALID``
     AND permanently commits an ``MFA_FAILED`` row in ``activity_records`` (verified
     in a brand-new ``RLSSessionFactory`` transaction with valid hash-chain integrity
     and zero session AAL2 elevation).
   - Invalid/malformed recovery code on ``POST /api/v1/auth/mfa/verify`` returns
     ``401 MFA_INVALID`` AND permanently commits ``MFA_FAILED`` in a fresh DB
     transaction while leaving all unused recovery codes unconsumed.
3. Environment & Mode Compatibility Parity:
   - ``mfa_pending=True`` login step-up vs ``mfa_pending=False`` WebSudo AAL2 step-up,
     plus ``session_id=None``, ledger-error fallback, and KEK fallback coverage.
4. Resource, Concurrency & Boundary Limits:
   - Repeated failed MFA attempts up to the ``AUTH_MFA_VERIFY`` rate-limit boundary
     (5 evaluated failures -> 5 committed ``MFA_FAILED`` rows; 6th throttled -> 429
     with zero new ledger rows) and ``SAVEPOINT``-isolated ``kanban_app`` with
     ``FORCE ROW LEVEL SECURITY``.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import time
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from starlette.requests import Request

from database.session import RLSContext, RLSSessionFactory
from kanban.api.v1.auth_mfa import (
    _get_kek_provider,
    _record_verify_activity,
)
from kanban.auth.mfa.recovery import RecoveryCodeService
from kanban.auth.mfa.totp import TotpService, totp_at
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME, hash_session_token
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.auth.sessions.service import IssuedSession, SessionService
from kanban.security.envelope import StaticKekProvider
from kanban.security.keys import KeyMaterialError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from database.models.auth import UserSession
    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic local key material for TOTP, recovery, and session signing."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


def _configure_session_service(api_env: ApiEnv) -> SessionService:
    """Attach a deterministic SessionService to the running test app."""
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    session_service: SessionService | None = getattr(app.state, "session_service", None)
    if session_service is None:
        session_service = SessionService(b"s" * 32)
        app.state.session_service = session_service
    return session_service


def _set_principal(
    api_env: ApiEnv,
    *,
    aal_level: int = 1,
    mfa_pending: bool = True,
    session_id: uuid.UUID | None = None,
) -> None:
    """Update active principal AAL/pending state and matching double-submit CSRF cookie."""
    assert api_env.resolver.principal is not None
    api_env.resolver.principal = dataclasses.replace(
        api_env.resolver.principal,
        aal_level=aal_level,
        mfa_pending=mfa_pending,
        session_id=session_id,
    )
    csrf_sid = session_id if session_id is not None else PRE_SESSION_ID
    csrf_tok = generate_csrf_token(csrf_sid, b"\x00" * 32)
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf_tok


async def _create_db_session(
    api_env: ApiEnv,
    user_id: uuid.UUID,
    *,
    aal_level: int = 1,
    mfa_pending: bool = True,
) -> IssuedSession:
    """Create a real DB session row via SessionService and return the IssuedSession."""
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    session_service = _configure_session_service(api_env)
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with app.state.session_factory.session(anon_ctx) as sess:
        return await session_service.create_after_login(
            sess,
            principal_id=user_id,
            workspace_id=api_env.workspace_id,
            aal_level=aal_level,
            mfa_pending=mfa_pending,
        )


async def _enroll_totp_and_recovery(
    api_env: ApiEnv,
    user: SeededUser,
    *,
    as_principal: Callable[..., httpx.AsyncClient],
    direct_db: bool = False,
) -> tuple[str, list[str]]:
    """Enroll and confirm TOTP (at step s-1 to allow s verify) plus 10 recovery codes."""
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    rem = 30.0 - (time.time() % 30.0)
    if rem < 4.0:
        await asyncio.sleep(rem + 0.1)
    confirm_ts = int(time.time()) - 30
    if direct_db:
        kek = StaticKekProvider({"test-kid-1": b"k" * 32}, current="test-kid-1")
        totp_service = TotpService(kek)
        user_ctx = RLSContext(
            principal_id=user.id,
            workspace_id=api_env.workspace_id,
            aal_level=2,
        )
        async with app.state.session_factory.session(user_ctx) as sess:
            _, secret_b32 = await totp_service.enroll(sess, user.id, user.handle)
            confirm_code = totp_at(base64.b32decode(secret_b32), confirm_ts)
            ok = await totp_service.confirm(sess, user.id, confirm_code, timestamp=confirm_ts)
            assert ok is True
    else:
        client = as_principal(user, aal_level=1)
        _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=None)

        en_res = await client.post("/api/v1/auth/mfa/totp/enroll")
        assert en_res.status_code == 200, en_res.text
        secret_b32 = str(en_res.json()["secret"])
        confirm_code = totp_at(base64.b32decode(secret_b32), confirm_ts)

        conf_res = await client.post("/api/v1/auth/mfa/totp/confirm", json={"code": confirm_code})
        assert conf_res.status_code == 200, conf_res.text
        assert conf_res.json()["confirmed"] is True

    recovery_service = RecoveryCodeService(b"p" * 32)
    user_ctx = RLSContext(
        principal_id=user.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
    )
    async with app.state.session_factory.session(user_ctx) as sess:
        codes = await recovery_service.regenerate_codes(sess, user.id)

    return secret_b32, codes


async def _fetch_actor_activity_and_chain(
    session_factory: RLSSessionFactory,
    *,
    admin_id: uuid.UUID,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Query activity_records and verify_activity_chain in a brand-new RLS transaction."""
    admin_ctx = RLSContext(principal_id=admin_id, workspace_id=workspace_id, aal_level=2)
    async with session_factory.session(admin_ctx) as sess:
        rows_res = await sess.execute(
            text(
                "SELECT id, event_type, actor_id, payload, chain_seq, prev_hash, row_hash "
                "FROM activity_records "
                "WHERE workspace_id = :ws_id AND actor_id = :actor_id "
                "ORDER BY chain_seq ASC"
            ),
            {"ws_id": workspace_id, "actor_id": actor_id},
        )
        records = [dict(r) for r in rows_res.mappings().all()]

        chain_res = await sess.execute(
            text("SELECT * FROM verify_activity_chain(:ws_id)"),
            {"ws_id": workspace_id},
        )
        chain_row = dict(chain_res.mappings().one())
    return records, chain_row


async def _fetch_session_state(
    session_factory: RLSSessionFactory,
    session_service: SessionService,
    issued: IssuedSession,
) -> tuple[dict[str, Any] | None, UserSession | None]:
    """Query session_get_metadata and session_resolve in a brand-new RLS transaction."""
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with session_factory.session(anon_ctx) as sess:
        res = await sess.execute(
            text("SELECT * FROM kb_auth.session_get_metadata(:sid)"),
            {"sid": issued.session_id},
        )
        meta_row = res.mappings().first()
        resolved = await session_service.resolve_session(sess, hash_session_token(issued.token))
    return (dict(meta_row) if meta_row is not None else None), resolved


@pytest.mark.asyncio
async def test_positive_totp_verify_emits_ledger_and_elevates(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1a: Valid TOTP verification elevates to AAL2, emits MFA_VERIFIED, keeps DTOs."""
    admin = await make_user("admin_reader_020", workspace_role="WORKSPACE_ADMIN")
    user_totp = await make_user("user_pos_totp_020", workspace_role="WORKSPACE_MEMBER")

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    factory: RLSSessionFactory = app.state.session_factory
    session_service = _configure_session_service(api_env)

    secret_b32, _ = await _enroll_totp_and_recovery(api_env, user_totp, as_principal=as_principal)
    issued_totp = await _create_db_session(api_env, user_totp.id, aal_level=1, mfa_pending=True)
    client = as_principal(user_totp, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=issued_totp.session_id)

    status_res = await client.get("/api/v1/auth/mfa/status")
    assert status_res.status_code == 200, status_res.text
    status_body = status_res.json()
    assert {
        k: status_body[k]
        for k in ("totp_enabled", "passkeys_count", "recovery_codes_remaining", "preferred_method")
    } == {
        "totp_enabled": True,
        "passkeys_count": 0,
        "recovery_codes_remaining": 10,
        "preferred_method": "totp",
    }
    assert status_body["domain_passkeys_count"] == 0
    assert isinstance(status_body["current_rp_id"], str)
    assert status_body["current_rp_id"]

    valid_code = totp_at(base64.b32decode(secret_b32), int(time.time()))
    totp_res = await client.post(
        "/api/v1/auth/mfa/verify",
        json={"method": "totp", "code": valid_code},
    )
    assert totp_res.status_code == 200, totp_res.text
    totp_body = totp_res.json()
    assert totp_body["verified"] is True
    assert totp_body["status"] == "authenticated"
    assert totp_body["aal_level"] == 2
    assert totp_body["session_id"] != str(issued_totp.session_id)
    assert totp_body["csrf_token"]
    assert "X-KB-AAL2-Expires-At" in totp_res.headers
    assert SESSION_COOKIE_NAME in totp_res.cookies
    assert CSRF_COOKIE_NAME in totp_res.cookies

    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with factory.session(anon_ctx) as sess:
        new_meta = (
            (
                await sess.execute(
                    text("SELECT * FROM kb_auth.session_get_metadata(:sid)"),
                    {"sid": uuid.UUID(totp_body["session_id"])},
                )
            )
            .mappings()
            .one()
        )
    assert int(new_meta["aal_level"]) == 2
    assert new_meta["aal2_verified_at"] is not None
    old_meta, old_resolved = await _fetch_session_state(factory, session_service, issued_totp)
    assert old_meta is None
    assert old_resolved is None

    records_t, chain_t = await _fetch_actor_activity_and_chain(
        factory,
        admin_id=admin.id,
        workspace_id=api_env.workspace_id,
        actor_id=user_totp.id,
    )
    assert [r["event_type"] for r in records_t] == ["MFA_VERIFIED"]
    assert records_t[0]["payload"] == {"method": "totp"}
    assert chain_t["is_valid"] is True


@pytest.mark.asyncio
async def test_positive_recovery_verify_emits_ledger_and_elevates(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1b: Valid recovery code elevates to AAL2 and emits MFA_VERIFIED + RECOVERY_CODE_USED."""
    admin = await make_user("admin_rec_pos_020", workspace_role="WORKSPACE_ADMIN")
    user_rec = await make_user("user_pos_rec_020", workspace_role="WORKSPACE_MEMBER")

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    factory: RLSSessionFactory = app.state.session_factory

    _, rec_codes = await _enroll_totp_and_recovery(api_env, user_rec, as_principal=as_principal)
    issued_rec = await _create_db_session(api_env, user_rec.id, aal_level=1, mfa_pending=True)
    client = as_principal(user_rec, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=issued_rec.session_id)

    rec_res = await client.post(
        "/api/v1/auth/mfa/verify",
        json={"method": "recovery", "code": rec_codes[0]},
    )
    assert rec_res.status_code == 200, rec_res.text
    rec_body = rec_res.json()
    assert rec_body["verified"] is True
    assert rec_body["status"] == "authenticated"
    assert rec_body["aal_level"] == 2
    assert rec_body["session_id"] != str(issued_rec.session_id)
    assert rec_body["csrf_token"]

    records_r, chain_r = await _fetch_actor_activity_and_chain(
        factory,
        admin_id=admin.id,
        workspace_id=api_env.workspace_id,
        actor_id=user_rec.id,
    )
    assert [r["event_type"] for r in records_r] == ["MFA_VERIFIED", "RECOVERY_CODE_USED"]
    assert records_r[0]["payload"] == {"method": "recovery"}
    assert records_r[1]["payload"] == {"remaining_count": 9}
    assert chain_r["is_valid"] is True


@pytest.mark.asyncio
async def test_exploit_failed_totp_commits_mfa_failed_without_elevation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2a (SEC-AUTH-020): Failed TOTP verify commits MFA_FAILED & keeps AAL1."""
    admin = await make_user("admin_sec_totp_020", workspace_role="WORKSPACE_ADMIN")
    user_totp = await make_user("user_fail_totp_020", workspace_role="WORKSPACE_MEMBER")

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    factory: RLSSessionFactory = app.state.session_factory
    session_service = _configure_session_service(api_env)

    secret_b32, _ = await _enroll_totp_and_recovery(api_env, user_totp, as_principal=as_principal)
    issued_totp = await _create_db_session(api_env, user_totp.id, aal_level=1, mfa_pending=True)
    client = as_principal(user_totp, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=issued_totp.session_id)

    real_code = totp_at(base64.b32decode(secret_b32), int(time.time()))
    bad_totp = "999999" if real_code != "999999" else "000000"

    fail_totp_res = await client.post(
        "/api/v1/auth/mfa/verify",
        json={"method": "totp", "code": bad_totp},
    )
    assert fail_totp_res.status_code == 401, fail_totp_res.text
    assert fail_totp_res.json()["code"] == "MFA_INVALID"
    assert "X-KB-AAL2-Expires-At" not in fail_totp_res.headers
    assert SESSION_COOKIE_NAME not in fail_totp_res.cookies

    records_t, chain_t = await _fetch_actor_activity_and_chain(
        factory,
        admin_id=admin.id,
        workspace_id=api_env.workspace_id,
        actor_id=user_totp.id,
    )
    assert len(records_t) == 1
    assert records_t[0]["event_type"] == "MFA_FAILED"
    assert records_t[0]["actor_id"] == user_totp.id
    assert records_t[0]["payload"] == {"method": "totp"}
    assert len(bytes(records_t[0]["prev_hash"])) == 32
    assert len(bytes(records_t[0]["row_hash"])) == 32
    assert chain_t["is_valid"] is True

    meta_t, resolved_t = await _fetch_session_state(factory, session_service, issued_totp)
    assert meta_t is not None
    assert int(meta_t["aal_level"]) == 1
    assert meta_t["aal2_verified_at"] is None
    assert resolved_t is not None
    assert resolved_t.aal_level == 1
    assert resolved_t.mfa_pending is True


@pytest.mark.asyncio
async def test_exploit_failed_recovery_commits_mfa_failed_without_consuming_codes(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2b (SEC-AUTH-020): Failed recovery verify commits MFA_FAILED & preserves codes."""
    admin = await make_user("admin_sec_rec_020", workspace_role="WORKSPACE_ADMIN")
    user_rec = await make_user("user_fail_rec_020", workspace_role="WORKSPACE_MEMBER")

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    factory: RLSSessionFactory = app.state.session_factory
    session_service = _configure_session_service(api_env)

    _, rec_codes = await _enroll_totp_and_recovery(api_env, user_rec, as_principal=as_principal)
    issued_rec = await _create_db_session(api_env, user_rec.id, aal_level=1, mfa_pending=True)
    client = as_principal(user_rec, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=issued_rec.session_id)

    for bad_rec in ("00000-00000", "invalid-format!"):
        fail_rec_res = await client.post(
            "/api/v1/auth/mfa/verify",
            json={"method": "recovery", "code": bad_rec},
        )
        assert fail_rec_res.status_code == 401, fail_rec_res.text
        assert fail_rec_res.json()["code"] == "MFA_INVALID"
        assert "X-KB-AAL2-Expires-At" not in fail_rec_res.headers

    records_r, chain_r = await _fetch_actor_activity_and_chain(
        factory,
        admin_id=admin.id,
        workspace_id=api_env.workspace_id,
        actor_id=user_rec.id,
    )
    assert [r["event_type"] for r in records_r] == ["MFA_FAILED", "MFA_FAILED"]
    assert all(r["payload"] == {"method": "recovery"} for r in records_r)
    assert chain_r["is_valid"] is True

    meta_r, resolved_r = await _fetch_session_state(factory, session_service, issued_rec)
    assert meta_r is not None
    assert int(meta_r["aal_level"]) == 1
    assert meta_r["aal2_verified_at"] is None
    assert resolved_r is not None
    assert resolved_r.aal_level == 1
    assert resolved_r.mfa_pending is True

    status_after = await client.get("/api/v1/auth/mfa/status")
    assert status_after.status_code == 200
    assert status_after.json()["recovery_codes_remaining"] == 10

    ok_rec = await client.post(
        "/api/v1/auth/mfa/verify",
        json={"method": "recovery", "code": rec_codes[0]},
    )
    assert ok_rec.status_code == 200


@pytest.mark.asyncio
async def test_mode_parity_pending_vs_websudo_and_fallback_branches(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 3: Parity across mfa_pending=True vs WebSudo (mfa_pending=False) plus edge branches."""
    admin = await make_user("admin_mode_020", workspace_role="WORKSPACE_ADMIN")
    user_pending = await make_user("user_pending_020", workspace_role="WORKSPACE_MEMBER")
    user_websudo = await make_user("user_websudo_020", workspace_role="WORKSPACE_MEMBER")

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    factory: RLSSessionFactory = app.state.session_factory
    session_service = _configure_session_service(api_env)

    for user_obj, pending_flag in ((user_pending, True), (user_websudo, False)):
        sec_b32, _ = await _enroll_totp_and_recovery(api_env, user_obj, as_principal=as_principal)
        issued = await _create_db_session(
            api_env, user_obj.id, aal_level=1, mfa_pending=pending_flag
        )
        client = as_principal(user_obj, aal_level=1)
        _set_principal(api_env, aal_level=1, mfa_pending=pending_flag, session_id=issued.session_id)

        real_code = totp_at(base64.b32decode(sec_b32), int(time.time()))
        bad_code = "111111" if real_code != "111111" else "222222"

        fail_res = await client.post(
            "/api/v1/auth/mfa/verify",
            json={"method": "totp", "code": bad_code},
        )
        assert fail_res.status_code == 401
        assert fail_res.json()["code"] == "MFA_INVALID"

        meta, resolved = await _fetch_session_state(factory, session_service, issued)
        assert meta is not None
        assert int(meta["aal_level"]) == 1
        assert resolved is not None
        assert resolved.mfa_pending is pending_flag

        ok_res = await client.post(
            "/api/v1/auth/mfa/verify",
            json={"method": "totp", "code": real_code},
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["aal_level"] == 2

        recs, chain = await _fetch_actor_activity_and_chain(
            factory,
            admin_id=admin.id,
            workspace_id=api_env.workspace_id,
            actor_id=user_obj.id,
        )
        assert [r["event_type"] for r in recs] == ["MFA_FAILED", "MFA_VERIFIED"]
        assert chain["is_valid"] is True

    # 3b. Verify principal.session_id=None still verifies and returns elevated DTO without cookie
    user_nosid = await make_user("user_nosid_020", workspace_role="WORKSPACE_MEMBER")
    sec_nosid, _ = await _enroll_totp_and_recovery(api_env, user_nosid, as_principal=as_principal)
    client = as_principal(user_nosid, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=None)
    code_nosid = totp_at(base64.b32decode(sec_nosid), int(time.time()))
    res_nosid = await client.post(
        "/api/v1/auth/mfa/verify",
        json={"method": "totp", "code": code_nosid},
    )
    assert res_nosid.status_code == 200
    assert res_nosid.json()["verified"] is True
    assert res_nosid.json()["csrf_token"] == ""
    assert "X-KB-AAL2-Expires-At" not in res_nosid.headers

    # 3c. Exercise _get_kek_provider fail-closed guard and _record_verify_activity resilience
    bare_app = FastAPI()
    req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/mfa/verify",
            "headers": [],
            "app": bare_app,
        }
    )
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        MagicMock(side_effect=KeyMaterialError("no keyring")),
    )
    with pytest.raises(KeyMaterialError, match="no keyring"):
        _get_kek_provider(req)

    monkeypatch.setattr(
        "kanban.api.v1.auth_mfa.record_activity",
        AsyncMock(side_effect=RuntimeError("transient ledger outage")),
    )
    await _record_verify_activity(
        AsyncMock(),
        workspace_id=api_env.workspace_id,
        principal_id=user_nosid.id,
        method="totp",
        is_success=False,
        remaining_count=None,
    )


@pytest.mark.asyncio
async def test_boundary_rate_limit_commits_every_failure_and_savepoint_force_rls(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: Every evaluated failure up to rate limit commits MFA_FAILED; FORCE RLS holds."""
    admin = await make_user("admin_bound_020", workspace_role="WORKSPACE_ADMIN")
    user = await make_user("user_bound_020", workspace_role="WORKSPACE_MEMBER")

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    factory: RLSSessionFactory = app.state.session_factory

    # Verify non-bypass role (kanban_app)
    await factory.verify_non_bypass_role()

    # Enroll directly in DB so AUTH_MFA_VERIFY rate-limit bucket starts at 0 hits
    secret_b32, _ = await _enroll_totp_and_recovery(
        api_env, user, as_principal=as_principal, direct_db=True
    )
    issued = await _create_db_session(api_env, user.id, aal_level=1, mfa_pending=True)
    client = as_principal(user, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=issued.session_id)

    real_code = totp_at(base64.b32decode(secret_b32), int(time.time()))
    bad_code = "000000" if real_code != "000000" else "999999"

    # Hits 1..5 are evaluated and each must permanently commit an MFA_FAILED ledger entry
    for attempt in range(5):
        res = await client.post(
            "/api/v1/auth/mfa/verify",
            json={"method": "totp" if attempt % 2 == 0 else "recovery", "code": bad_code},
        )
        assert res.status_code == 401, res.text
        assert res.json()["code"] == "MFA_INVALID"

    # Hit 6 hits AUTH_MFA_VERIFY rate limit (429 RATE_LIMITED) before verification
    res_6 = await client.post(
        "/api/v1/auth/mfa/verify",
        json={"method": "totp", "code": real_code},
    )
    assert res_6.status_code == 429
    assert res_6.json()["code"] == "RATE_LIMITED"
    assert int(res_6.headers["Retry-After"]) >= 1

    # Brand-new transaction confirms exactly 5 MFA_FAILED rows and intact hash chain
    records, chain = await _fetch_actor_activity_and_chain(
        factory,
        admin_id=admin.id,
        workspace_id=api_env.workspace_id,
        actor_id=user.id,
    )
    assert len(records) == 5
    assert all(r["event_type"] == "MFA_FAILED" for r in records)
    assert [r["payload"]["method"] for r in records] == [
        "totp",
        "recovery",
        "totp",
        "recovery",
        "totp",
    ]
    assert chain["is_valid"] is True

    # FORCE ROW LEVEL SECURITY check: non-admin WORKSPACE_MEMBER cannot enumerate
    # workspace-wide object_id IS NULL activity_records, and SAVEPOINT rollback leaves
    # committed MFA_FAILED records intact.
    member_ctx = RLSContext(
        principal_id=user.id,
        workspace_id=api_env.workspace_id,
        aal_level=1,
    )
    async with factory.session(member_ctx) as member_sess:
        rel_row = (
            (
                await member_sess.execute(
                    text(
                        "SELECT relrowsecurity, relforcerowsecurity "
                        "FROM pg_class WHERE relname = 'activity_records'"
                    )
                )
            )
            .mappings()
            .one()
        )
        assert bool(rel_row["relrowsecurity"]) is True
        assert bool(rel_row["relforcerowsecurity"]) is True

        visible_count = (
            await member_sess.execute(
                text("SELECT count(*) FROM activity_records WHERE workspace_id = :ws_id"),
                {"ws_id": api_env.workspace_id},
            )
        ).scalar_one()
        assert int(visible_count) == 0

    admin_ctx = RLSContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
    )
    async with factory.session(admin_ctx) as admin_sess:
        sp = await admin_sess.begin_nested()
        await admin_sess.execute(
            text(
                "SELECT append_activity("
                ":ws, NULL, NULL, :actor, 'MFA_FAILED', '{\"method\":\"totp\"}'::jsonb)"
            ),
            {"ws": api_env.workspace_id, "actor": admin.id},
        )
        await sp.rollback()

        after_sp, chain_after = await _fetch_actor_activity_and_chain(
            factory,
            admin_id=admin.id,
            workspace_id=api_env.workspace_id,
            actor_id=user.id,
        )
        assert len(after_sp) == 5
        assert chain_after["is_valid"] is True
        admin_rows = (
            await admin_sess.execute(
                text(
                    "SELECT count(*) FROM activity_records "
                    "WHERE workspace_id = :ws_id AND actor_id = :actor_id"
                ),
                {"ws_id": api_env.workspace_id, "actor_id": admin.id},
            )
        ).scalar_one()
        assert int(admin_rows) == 0
