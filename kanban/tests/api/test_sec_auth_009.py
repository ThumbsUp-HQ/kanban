# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-824 (SEC-AUTH-009, CWE-307).

Verifies:
1. Positive non-regression: pending TOTP confirm without enrollment_id, bound
   server-issued mfa_pending enrollment_id triggering AAL2 elevation + recovery
   codes, and /totp/verify alias parity.
2. Exploit/bypass closure:
   - Brute-force guesses on POST /api/v1/auth/mfa/totp/confirm (and /totp/verify)
     are throttled by AUTH_MFA_VERIFY (5 hits / 300s -> 429 RATE_LIMITED).
   - Forged, empty, non-UUID, cross-session, non-pending, revoked-session, or
     no-pending-factor enrollment_id values are rejected 403 INVALID_ENROLLMENT_ID
     prior to service.confirm (zero TOTP activation, AAL2 elevation, or
     recovery code overwrite).
3. Mode parity: _get_session_hmac_key fallback chain and shared AUTH_MFA_VERIFY
   bucket across confirm_totp and verify_mfa.
4. Boundary limits: oversized enrollment_id bounds and exact 5-vs-6 rate-limit
   threshold enforcement.
"""

from __future__ import annotations

import base64
import dataclasses
import time
import uuid
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from starlette.requests import Request

from database.session import RLSContext
from kanban.api.v1.auth_mfa import _get_session_hmac_key
from kanban.auth.mfa.totp import totp_at
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.auth.sessions.service import SessionService
from kanban.security.keys import KeyMaterial, KeyMaterialError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic local key material for TOTP and rate-limit keying."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


def _set_principal(
    api_env: ApiEnv,
    *,
    aal_level: int = 1,
    mfa_pending: bool = True,
    session_id: uuid.UUID | None = None,
) -> None:
    """Configure the active principal state and matching CSRF token for API requests."""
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


async def _create_pending_session(api_env: ApiEnv, user_id: uuid.UUID) -> uuid.UUID:
    """Create a real mfa_pending=True database session and configure SessionService."""
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    session_service = SessionService(b"s" * 32)
    app.state.session_service = session_service
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with app.state.session_factory.session(anon_ctx) as sess:
        issued = await session_service.create_after_login(
            sess,
            principal_id=user_id,
            workspace_id=api_env.workspace_id,
            aal_level=1,
            mfa_pending=True,
        )
    return issued.session_id


@pytest.mark.asyncio
async def test_positive_confirm_without_and_with_bound_enrollment_id(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Both bare confirm and bound server-issued enrollment_id elevation succeed."""
    # 1a. Standard confirm without enrollment_id returns {"confirmed": True, "ok": True}
    user_a = await make_user("user_pos_a_824", workspace_role="WORKSPACE_MEMBER")
    client = as_principal(user_a, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=None)

    en_a = await client.post("/api/v1/auth/mfa/totp/enroll")
    assert en_a.status_code == 200
    code_a = totp_at(base64.b32decode(en_a.json()["secret"]), int(time.time()))
    conf_a = await client.post("/api/v1/auth/mfa/totp/confirm", json={"code": code_a})
    assert conf_a.status_code == 200
    assert conf_a.json() == {"confirmed": True, "ok": True}

    # 1b. Bound server-issued enrollment_id == session_id elevates session & mints recovery codes
    user_b = await make_user("user_pos_b_824", workspace_role="WORKSPACE_ADMIN")
    sid_b = await _create_pending_session(api_env, user_b.id)
    as_principal(user_b, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=sid_b)

    en_b = await client.post("/api/v1/auth/mfa/totp/enroll")
    assert en_b.status_code == 200
    code_b = totp_at(base64.b32decode(en_b.json()["secret"]), int(time.time()))
    conf_b = await client.post(
        "/api/v1/auth/mfa/totp/confirm",
        json={"code": code_b, "enrollment_id": str(sid_b)},
    )
    assert conf_b.status_code == 200
    body_b = conf_b.json()
    assert body_b["status"] == "enrolled"
    assert body_b["aal_level"] == 2
    assert len(body_b["recovery_codes"]) == 10
    assert "X-KB-AAL2-Expires-At" in conf_b.headers

    # 1c. /totp/verify alias confirms an initial factor identically
    user_c = await make_user("user_pos_c_824", workspace_role="WORKSPACE_MEMBER")
    as_principal(user_c, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=None)
    en_c = await client.post("/api/v1/auth/mfa/totp/enroll")
    code_c = totp_at(base64.b32decode(en_c.json()["secret"]), int(time.time()))
    verify_alias = await client.post("/api/v1/auth/mfa/totp/verify", json={"code": code_c})
    assert verify_alias.status_code == 200
    assert verify_alias.json() == {"confirmed": True, "ok": True}


@pytest.mark.asyncio
async def test_unvalidated_enrollment_id_rejected_before_confirm(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2a: Forged/mismatched/non-pending/revoked enrollment_id fails 403 fail-closed."""
    user = await make_user("user_forged_824", workspace_role="WORKSPACE_ADMIN")
    sid = await _create_pending_session(api_env, user.id)
    client = as_principal(user, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=sid)

    # First check: valid enrollment_id with NO pending TOTP factor fails 403 INVALID_ENROLLMENT_ID
    res_no_pending = await client.post(
        "/api/v1/auth/mfa/totp/confirm",
        json={"code": "123456", "enrollment_id": str(sid)},
    )
    assert res_no_pending.status_code == 403
    assert res_no_pending.json()["code"] == "INVALID_ENROLLMENT_ID"

    # Enroll pending TOTP secret and compute valid 6-digit code
    en_res = await client.post("/api/v1/auth/mfa/totp/enroll")
    assert en_res.status_code == 200
    valid_code = totp_at(base64.b32decode(en_res.json()["secret"]), int(time.time()))

    # Test forged, empty, oversized, cross-session, and session_id=None cases (each fresh user
    # or <=5 total guesses? Note INVALID_ENROLLMENT_ID does not bypass rate limit, so use 2nd user
    # for the remaining checks to stay cleanly under the 5-hit limit per principal)
    for bad_eid in ("arbitrary-string", "", "   ", str(uuid.uuid4())):
        res_bad = await client.post(
            "/api/v1/auth/mfa/totp/confirm",
            json={"code": valid_code, "enrollment_id": bad_eid},
        )
        assert res_bad.status_code == 403
        assert res_bad.json()["code"] == "INVALID_ENROLLMENT_ID"

    # Second user checks non-pending session, session_id=None, oversized, and revoked session
    user2 = await make_user("user_forged2_824", workspace_role="WORKSPACE_ADMIN")
    sid2 = await _create_pending_session(api_env, user2.id)
    as_principal(user2, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=sid2)
    en_res2 = await client.post("/api/v1/auth/mfa/totp/enroll")
    valid_code2 = totp_at(base64.b32decode(en_res2.json()["secret"]), int(time.time()))

    _set_principal(api_env, aal_level=1, mfa_pending=False, session_id=sid2)
    res_non_pending = await client.post(
        "/api/v1/auth/mfa/totp/confirm",
        json={"code": valid_code2, "enrollment_id": str(sid2)},
    )
    assert res_non_pending.status_code == 403
    assert res_non_pending.json()["code"] == "INVALID_ENROLLMENT_ID"

    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=None)
    res_no_sid = await client.post(
        "/api/v1/auth/mfa/totp/confirm",
        json={"code": valid_code2, "enrollment_id": str(sid2)},
    )
    assert res_no_sid.status_code == 403
    assert res_no_sid.json()["code"] == "INVALID_ENROLLMENT_ID"

    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=sid2)
    res_oversized = await client.post(
        "/api/v1/auth/mfa/totp/confirm",
        json={"code": valid_code2, "enrollment_id": "a" * 200},
    )
    assert res_oversized.status_code == 403
    assert res_oversized.json()["code"] == "INVALID_ENROLLMENT_ID"

    # Revoked session in DB fails 403 INVALID_ENROLLMENT_ID
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with app.state.session_factory.session(anon_ctx) as sess:
        await sess.execute(text("SELECT kb_auth.session_revoke(:sid)"), {"sid": sid2})
    res_revoked = await client.post(
        "/api/v1/auth/mfa/totp/confirm",
        json={"code": valid_code2, "enrollment_id": str(sid2)},
    )
    assert res_revoked.status_code == 403
    assert res_revoked.json()["code"] == "INVALID_ENROLLMENT_ID"

    # Confirm zero active TOTP factor or recovery codes were created for either user
    for uid in (user.id, user2.id):
        row = (
            (
                await api_env.seed.execute(
                    text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
                    {"p_id": uid},
                )
            )
            .mappings()
            .one()
        )
        assert row["has_active_totp"] is False
        assert int(row["unused_recovery_codes"]) == 0


@pytest.mark.asyncio
async def test_confirm_totp_rate_limit_and_boundary_threshold(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2b & 4: Brute-force on confirm_totp & /totp/verify trips 429 RATE_LIMITED at hit 6."""
    user = await make_user("user_rl_824", workspace_role="WORKSPACE_MEMBER")
    sid = await _create_pending_session(api_env, user.id)
    client = as_principal(user, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=sid)

    en_res = await client.post("/api/v1/auth/mfa/totp/enroll")
    assert en_res.status_code == 200
    valid_code = totp_at(base64.b32decode(en_res.json()["secret"]), int(time.time()))

    # Hits 1..5 fail MFA_INVALID (401); hit 6 (even with valid code) hits 429 RATE_LIMITED
    for _ in range(5):
        res_guess = await client.post("/api/v1/auth/mfa/totp/confirm", json={"code": "000000"})
        assert res_guess.status_code == 401
        assert res_guess.json()["code"] == "MFA_INVALID"

    for endpoint in ("/api/v1/auth/mfa/totp/confirm", "/api/v1/auth/mfa/totp/verify"):
        res_throttled = await client.post(endpoint, json={"code": valid_code})
        assert res_throttled.status_code == 429
        assert res_throttled.json()["code"] == "RATE_LIMITED"
        assert int(res_throttled.headers["Retry-After"]) >= 1

    # Active TOTP was NOT confirmed during the 6th throttled request
    row = (
        (
            await api_env.seed.execute(
                text("SELECT has_active_totp FROM kb_auth.mfa_status(:p_id)"),
                {"p_id": user.id},
            )
        )
        .mappings()
        .one()
    )
    assert row["has_active_totp"] is False


@pytest.mark.asyncio
async def test_mode_parity_hmac_fallback_and_shared_verify_bucket(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 3: Verify _get_session_hmac_key fallback chain and shared confirm/verify bucket."""
    # 1. _get_session_hmac_key resolution precedence
    app = FastAPI()
    req = Request(
        {"type": "http", "method": "POST", "path": "/api/v1/auth/mfa", "headers": [], "app": app}
    )

    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        MagicMock(side_effect=KeyMaterialError("no keyring")),
    )
    assert _get_session_hmac_key(req) == b"s" * 32

    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY", raising=False)
    monkeypatch.delenv("KB_AUTH_SESSION_HMAC_KEY", raising=False)
    with pytest.raises(KeyMaterialError, match="session HMAC key is not configured"):
        _get_session_hmac_key(req)

    km_hmac = b"m" * 32
    app.state.key_material = KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="k1",
        auth_pepper=b"p" * 32,
        session_hmac_key=km_hmac,
    )
    assert _get_session_hmac_key(req) == km_hmac

    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        MagicMock(
            return_value=KeyMaterial(
                master_kek=b"k" * 32,
                master_kek_kid="k1",
                auth_pepper=b"p" * 32,
                session_hmac_key=b"l" * 32,
            )
        ),
    )
    app.state.key_material = None
    assert _get_session_hmac_key(req) == b"l" * 32

    # 2. confirm_totp and verify_mfa share the AUTH_MFA_VERIFY rate-limit bucket
    user = await make_user("user_shared_824", workspace_role="WORKSPACE_MEMBER")
    await _create_pending_session(api_env, user.id)
    client = as_principal(user, aal_level=1)
    _set_principal(api_env, aal_level=1, mfa_pending=True, session_id=None)
    await client.post("/api/v1/auth/mfa/totp/enroll")

    for _ in range(3):
        assert (
            await client.post("/api/v1/auth/mfa/totp/confirm", json={"code": "000000"})
        ).status_code == 401
    for _ in range(2):
        assert (
            await client.post("/api/v1/auth/mfa/verify", json={"method": "totp", "code": "000000"})
        ).status_code == 401

    res_6 = await client.post("/api/v1/auth/mfa/totp/confirm", json={"code": "000000"})
    assert res_6.status_code == 429
    assert res_6.json()["code"] == "RATE_LIMITED"
