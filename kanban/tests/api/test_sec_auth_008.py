# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-823 (SEC-AUTH-008, CWE-362).

Verifies:
1. Positive non-regression: initial TOTP enroll/confirm from mfa_pending/AAL1,
   fresh AAL2 TOTP rotation, and sequential non-last factor deletion.
2. Exploit/bypass closure:
   - Stale AAL2 session (aal2_verified_at expired or missing) cannot overwrite
     an active TOTP factor via /totp/enroll, /auth/totp/enroll, or TOCTOU /totp/confirm.
   - Concurrent DELETE /api/v1/auth/mfa/totp and
     DELETE /api/v1/auth/webauthn/credentials/{id} for an admin with 1 TOTP + 1 WebAuthn
     are serialized by per-principal advisory locks so at least 1 active factor remains.
3. Mode parity: mfa_pending/AAL1 overwrite rejection (AAL2_REQUIRED), naive datetime
   handling, _enrolled_methods_from_session branches, and non-admin member last-factor delete.
4. Boundary & concurrency limits: exact 899s vs 901s freshness boundary and 4-way
   concurrent DELETE race across independent connections.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from starlette.requests import Request

from kanban.api.deps import PrincipalContext
from kanban.api.v1.auth_mfa import (
    MfaVerifyRequest,
    TotpConfirmRequest,
    _enrolled_methods_from_session,
    _get_auth_pepper,
    _get_rate_limiter,
    confirm_totp,
    delete_totp,
    enroll_totp,
    regenerate_recovery_codes,
    verify_mfa,
)
from kanban.auth.mfa.totp import totp_at
from kanban.auth.sessions.service import IssuedSession
from kanban.security.keys import KeyMaterialError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic local key material for TOTP and WebAuthn tests."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _seed_webauthn_cred(session: AsyncSession, principal_id: uuid.UUID) -> uuid.UUID:
    """Insert an active WebAuthn credential for a principal."""
    cred_pk_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO webauthn_credentials "
            "(id, principal_id, credential_id, public_key, sign_count) "
            "VALUES (:id, :p_id, :cred_id, :pub_key, 0)"
        ),
        {
            "id": cred_pk_id,
            "p_id": principal_id,
            "cred_id": uuid.uuid4().bytes,
            "pub_key": b"\xa5\x01\x02",
        },
    )
    return cred_pk_id


async def _enroll_and_confirm_totp(client: httpx.AsyncClient) -> str:
    """Enroll and confirm a TOTP factor for the active principal, returning base32 secret."""
    en_res = await client.post("/api/v1/auth/mfa/totp/enroll")
    assert en_res.status_code == 200
    secret_b32: str = en_res.json()["secret"]
    code = totp_at(base64.b32decode(secret_b32), int(time.time()))
    conf_res = await client.post("/api/v1/auth/mfa/totp/confirm", json={"code": code})
    assert conf_res.status_code == 200
    assert conf_res.json()["confirmed"] is True
    return secret_b32


def _set_principal_aal(
    api_env: ApiEnv,
    *,
    aal_level: int = 2,
    mfa_pending: bool = False,
    verified_at: datetime | None = None,
) -> None:
    """Update active principal's AAL level, pending flag, and verification timestamp."""
    assert api_env.resolver.principal is not None
    api_env.resolver.principal = dataclasses.replace(
        api_env.resolver.principal,
        aal_level=aal_level,
        mfa_pending=mfa_pending,
        aal2_verified_at=verified_at,
        aal2_last_active_at=verified_at,
    )


@pytest.mark.asyncio
async def test_positive_totp_lifecycle_and_non_last_delete(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Initial enroll/confirm, fresh AAL2 rotation, and non-last delete succeed."""
    admin = await make_user("admin_pos_823", workspace_role="WORKSPACE_ADMIN")

    # 1. Initial enrollment allowed from mfa_pending AAL1 session (no active MFA factor yet)
    client = as_principal(admin, aal_level=1)
    _set_principal_aal(api_env, aal_level=1, mfa_pending=True, verified_at=None)
    sec_initial = await _enroll_and_confirm_totp(client)

    # Seed backup WebAuthn credential so admin retains >=1 factor upon TOTP deletion
    await _seed_webauthn_cred(api_env.seed, admin.id)
    await api_env.seed.commit()

    # 2. Fresh AAL2 session can rotate/re-enroll and confirm a new TOTP factor
    client = as_principal(admin, aal_level=2)
    _set_principal_aal(
        api_env,
        aal_level=2,
        mfa_pending=False,
        verified_at=datetime.now(UTC) - timedelta(seconds=60),
    )
    sec_rotated = await _enroll_and_confirm_totp(client)
    assert sec_rotated != sec_initial

    # 3. Admin holding 1 TOTP + 1 WebAuthn credential can delete TOTP sequentially (200)
    del_res = await client.delete("/api/v1/auth/mfa/totp")
    assert del_res.status_code == 200
    assert del_res.json() == {"revoked": True}


@pytest.mark.asyncio
async def test_stale_aal2_totp_overwrite_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2a: Reject stale AAL2 sessions overwriting active TOTP via enroll or confirm."""
    user = await make_user("user_stale_823", workspace_role="WORKSPACE_MEMBER")

    client = as_principal(user, aal_level=1)
    _set_principal_aal(api_env, aal_level=1, mfa_pending=True, verified_at=None)
    await _enroll_and_confirm_totp(client)
    await _seed_webauthn_cred(api_env.seed, user.id)
    await api_env.seed.commit()

    active_before = (
        (
            await api_env.seed.execute(
                text("SELECT id, encrypted_secret_blob FROM kb_auth.totp_get_active(:p_id)"),
                {"p_id": user.id},
            )
        )
        .mappings()
        .one()
    )

    # Enroll pending rotation while AAL2 is still fresh (simulates pre-expiry prep)
    as_principal(user, aal_level=2)
    _set_principal_aal(api_env, aal_level=2, verified_at=datetime.now(UTC) - timedelta(seconds=30))
    pending_res = await client.post("/api/v1/auth/mfa/totp/enroll")
    assert pending_res.status_code == 200
    pending_secret = pending_res.json()["secret"]
    pending_code = totp_at(base64.b32decode(pending_secret), int(time.time()))

    # Advance session into stale AAL2 (aal_level remains 2, aal2_verified_at expired >900s or None)
    stale_timestamps = [None, datetime.now(UTC) - timedelta(hours=2)]
    for stale_ts in stale_timestamps:
        _set_principal_aal(api_env, aal_level=2, verified_at=stale_ts)

        for enroll_path in ("/api/v1/auth/mfa/totp/enroll", "/api/v1/auth/totp/enroll"):
            res_enroll = await client.post(enroll_path)
            assert res_enroll.status_code == 403
            err = res_enroll.json()
            assert err["code"] == "AAL2_STALE"
            assert "totp" in err.get("methods", [])
            assert "webauthn" in err.get("methods", [])

        # Confirming pending factor after AAL2 expires must also fail closed (TOCTOU closed)
        res_confirm = await client.post(
            "/api/v1/auth/mfa/totp/confirm",
            json={"code": pending_code},
        )
        assert res_confirm.status_code == 403
        assert res_confirm.json()["code"] == "AAL2_STALE"

    # Original active TOTP secret and factor ID remain untouched
    active_after = (
        (
            await api_env.seed.execute(
                text("SELECT id, encrypted_secret_blob FROM kb_auth.totp_get_active(:p_id)"),
                {"p_id": user.id},
            )
        )
        .mappings()
        .one()
    )
    assert active_after["id"] == active_before["id"]
    assert active_after["encrypted_secret_blob"] == active_before["encrypted_secret_blob"]


@pytest.mark.asyncio
async def test_concurrent_admin_last_factor_deletion_race_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2b: Concurrent DELETE totp vs webauthn cannot leave admin with 0 MFA factors."""
    admin = await make_user("admin_race_823", workspace_role="WORKSPACE_ADMIN")
    cred_id = await _seed_webauthn_cred(api_env.seed, admin.id)
    await api_env.seed.commit()

    client = as_principal(admin, aal_level=2)
    await _enroll_and_confirm_totp(client)

    res_totp, res_webauthn = await asyncio.gather(
        client.delete("/api/v1/auth/mfa/totp"),
        client.delete(f"/api/v1/auth/webauthn/credentials/{cred_id}"),
    )
    statuses = sorted([res_totp.status_code, res_webauthn.status_code])
    assert statuses == [200, 409]
    loser = res_totp if res_totp.status_code == 409 else res_webauthn
    assert loser.json()["code"] == "LAST_FACTOR"

    row = (
        (
            await api_env.seed.execute(
                text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
                {"p_id": admin.id},
            )
        )
        .mappings()
        .first()
    )
    assert row is not None
    assert bool(row["has_active_totp"]) or int(row["webauthn_credential_count"]) == 1


@pytest.mark.asyncio
async def test_mode_parity_pending_naive_dt_and_helper_branches(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3: Mode parity across mfa_pending, naive datetime, mock mfa_status, and member."""
    member = await make_user("member_mode_823", workspace_role="WORKSPACE_MEMBER")
    client = as_principal(member, aal_level=1)
    _set_principal_aal(api_env, aal_level=1, mfa_pending=True, verified_at=None)
    await _enroll_and_confirm_totp(client)

    # 1. mfa_pending / AAL1 returns AAL2_REQUIRED (KAN-333 parity)
    for aal, pending in ((1, True), (1, False), (2, True)):
        _set_principal_aal(
            api_env, aal_level=aal, mfa_pending=pending, verified_at=datetime.now(UTC)
        )
        res = await client.post("/api/v1/auth/mfa/totp/enroll")
        assert res.status_code == 403
        assert res.json()["code"] == "AAL2_REQUIRED"

    # 2. Naive datetime (tzinfo=None) works cleanly when fresh and fails when stale
    as_principal(member, aal_level=2)
    naive_fresh = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=30)
    _set_principal_aal(api_env, aal_level=2, mfa_pending=False, verified_at=naive_fresh)
    assert (await client.post("/api/v1/auth/mfa/totp/enroll")).status_code == 200

    naive_stale = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1200)
    _set_principal_aal(api_env, aal_level=2, mfa_pending=False, verified_at=naive_stale)
    res_naive_stale = await client.post("/api/v1/auth/mfa/totp/enroll")
    assert res_naive_stale.status_code == 403
    assert res_naive_stale.json()["code"] == "AAL2_STALE"

    # 3. _enrolled_methods_from_session handles missing mfa_status row cleanly
    mock_sess = AsyncMock()
    mock_res = MagicMock()
    mock_res.mappings.return_value.first.return_value = None
    mock_sess.execute.return_value = mock_res
    assert await _enrolled_methods_from_session(mock_sess, member.id) == ([], "totp")

    # 4. Non-admin member can delete their final factor when fresh AAL2 is present
    _set_principal_aal(api_env, aal_level=2, mfa_pending=False, verified_at=datetime.now(UTC))
    del_member = await client.delete("/api/v1/auth/mfa/totp")
    assert del_member.status_code == 200


@pytest.mark.asyncio
async def test_freshness_threshold_bounds_and_multiway_webauthn_race(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: Enforce 899s/901s freshness boundary and 4-way concurrent DELETE serialization."""
    admin = await make_user("admin_bounds_823", workspace_role="SERVER_ADMIN")
    cred_1 = await _seed_webauthn_cred(api_env.seed, admin.id)
    cred_2 = await _seed_webauthn_cred(api_env.seed, admin.id)
    await api_env.seed.commit()

    client = as_principal(admin, aal_level=2)
    await _enroll_and_confirm_totp(client)

    # 1. Exact threshold bounds: 899s passes, 901s fails closed
    _set_principal_aal(api_env, aal_level=2, verified_at=datetime.now(UTC) - timedelta(seconds=899))
    assert (await client.post("/api/v1/auth/mfa/totp/enroll")).status_code == 200

    _set_principal_aal(api_env, aal_level=2, verified_at=datetime.now(UTC) - timedelta(seconds=901))
    res_901 = await client.post("/api/v1/auth/mfa/totp/enroll")
    assert res_901.status_code == 403
    assert res_901.json()["code"] == "AAL2_STALE"

    # 2. 4-way concurrent race (1x DELETE totp + 3x DELETE webauthn across 2 credentials)
    _set_principal_aal(api_env, aal_level=2, verified_at=datetime.now(UTC))
    responses = await asyncio.gather(
        client.delete("/api/v1/auth/mfa/totp"),
        client.delete(f"/api/v1/auth/webauthn/credentials/{cred_1}"),
        client.delete(f"/api/v1/auth/webauthn/credentials/{cred_2}"),
        client.delete("/api/v1/auth/mfa/totp"),
    )
    codes = [r.status_code for r in responses]
    assert all(c in (200, 404, 409) for c in codes)
    assert 409 in codes

    row = (
        (
            await api_env.seed.execute(
                text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
                {"p_id": admin.id},
            )
        )
        .mappings()
        .first()
    )
    assert row is not None
    remaining_factors = (1 if row["has_active_totp"] else 0) + int(row["webauthn_credential_count"])
    assert remaining_factors >= 1


@pytest.mark.asyncio
async def test_auth_mfa_helper_and_guard_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify _get_auth_pepper, _get_rate_limiter, method helper, and session_factory guards."""
    app = FastAPI()
    req = Request(
        {"type": "http", "method": "POST", "path": "/api/v1/auth/mfa", "headers": [], "app": app}
    )
    principal = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        aal_level=2,
        aal2_verified_at=datetime.now(UTC),
    )

    # 1. Fail-closed session_factory & session_service missing guards
    for fn_call in (
        enroll_totp(req, principal),
        confirm_totp(req, TotpConfirmRequest(code="123456"), principal),
        delete_totp(req, principal),
        verify_mfa(req, MfaVerifyRequest(method="totp", code="123456"), principal),
        regenerate_recovery_codes(req, principal),
    ):
        with pytest.raises(RuntimeError, match="Session factory is not configured"):
            await fn_call

    app.state.session_factory = MagicMock(engine=None)
    with pytest.raises(RuntimeError, match="Session service is not configured"):
        await verify_mfa(req, MfaVerifyRequest(method="totp", code="123456"), principal)

    # 2. _get_rate_limiter fallback + _get_auth_pepper keyring error -> env -> default fallback
    assert _get_rate_limiter(req) is app.state.rate_limiter
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        MagicMock(side_effect=KeyMaterialError("no keyring")),
    )
    assert _get_auth_pepper(req) == b"p" * 32
    monkeypatch.delenv("KANBAN_AUTH_PEPPER", raising=False)
    monkeypatch.delenv("KB_AUTH_PEPPER", raising=False)
    with pytest.raises(KeyMaterialError, match="auth pepper is not configured"):
        _get_auth_pepper(req)

    # 3. _enrolled_methods_from_session recovery-only branch
    mock_sess = AsyncMock()
    mock_res = MagicMock()
    mock_res.mappings.return_value.first.return_value = {
        "webauthn_credential_count": 0,
        "has_active_totp": False,
        "unused_recovery_codes": 5,
    }
    mock_sess.execute.return_value = mock_res
    assert await _enrolled_methods_from_session(mock_sess, principal.principal_id) == (
        ["recovery"],
        "recovery",
    )


@pytest.mark.asyncio
async def test_confirm_enrollment_id_and_recovery_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify confirm_totp enrollment_id elevation & regenerate_recovery_codes activity fallback."""
    app = FastAPI()
    mock_db = AsyncMock()
    mock_db.execute.return_value = MagicMock()
    factory = MagicMock()
    factory.session.return_value.__aenter__.return_value = mock_db
    app.state.session_factory = factory
    app.state.rate_limiter = MagicMock(
        hit=AsyncMock(return_value=MagicMock(allowed=True, retry_after_seconds=0))
    )

    req = Request(
        {"type": "http", "method": "POST", "path": "/api/v1/auth/mfa", "headers": [], "app": app}
    )
    principal = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        aal_level=1,
        mfa_pending=True,
        session_id=uuid.uuid4(),
    )

    monkeypatch.setattr(
        "kanban.api.v1.auth_mfa.TotpService.has_active_factor", AsyncMock(return_value=False)
    )
    monkeypatch.setattr("kanban.api.v1.auth_mfa.TotpService.confirm", AsyncMock(return_value=True))
    monkeypatch.setattr("kanban.api.v1.auth_mfa.record_totp_confirm_metric", AsyncMock())
    monkeypatch.setattr(
        "kanban.api.v1.auth_mfa.RecoveryCodeService.regenerate_codes",
        AsyncMock(return_value=["ABCD-1234"]),
    )
    monkeypatch.setattr(
        "kanban.api.v1.auth_mfa.record_activity",
        AsyncMock(side_effect=RuntimeError("ledger transient")),
    )

    assert principal.session_id is not None
    eid = str(principal.session_id)

    # 1. confirm_totp with enrollment_id when session_service is None
    res_no_ss = await confirm_totp(
        req, TotpConfirmRequest(code="123456", enrollment_id=eid), principal
    )
    assert res_no_ss.status_code == 200

    # 2. confirm_totp with enrollment_id & IssuedSession elevation (sets X-KB-AAL2-Expires-At)
    now = datetime.now(UTC)
    issued = IssuedSession(
        session_id=uuid.uuid4(),
        token=b"t" * 32,
        cookie_val="cookie",
        csrf_token=uuid.uuid4().hex,
        aal_level=2,
        mfa_pending=False,
        idle_expires_at=now + timedelta(hours=1),
        absolute_expires_at=now + timedelta(hours=4),
        aal2_expires_at=now + timedelta(minutes=15),
    )
    app.state.session_service = MagicMock(
        elevate_aal=AsyncMock(return_value=issued),
        session_hmac_key=b"s" * 32,
    )
    res_elev = await confirm_totp(
        req, TotpConfirmRequest(code="123456", enrollment_id=eid), principal
    )
    assert res_elev.status_code == 200
    assert "X-KB-AAL2-Expires-At" in res_elev.headers

    # 3. regenerate_recovery_codes swallows non-fatal activity write error (requires AAL2)
    elevated_principal = PrincipalContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        aal_level=2,
        mfa_pending=False,
        session_id=issued.session_id,
        aal2_verified_at=now,
    )
    res_rec = await regenerate_recovery_codes(req, elevated_principal)
    assert res_rec.status_code == 200
