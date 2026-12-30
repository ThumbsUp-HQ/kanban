# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security tests for password change fresh AAL2, re-auth, rate limits, and 409 conflicts."""

from __future__ import annotations

import base64
import dataclasses
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1 import user_settings
from kanban.auth.local.hashing import hash_password_sync, verify_password_sync
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, generate_csrf_token
from kanban.security.ratelimit.pg import PgRateLimiter

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _clear_pepper_env(monkeypatch: pytest.MonkeyPatch) -> bytes:
    pepper = b"p" * 32
    for name in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_AUTH_PEPPER",
        "KB_AUTH_PEPPER",
        "KB_AUTH_PEPPER_B64",
        "KANBAN_SESSION_HMAC_KEY",
        "KB_AUTH_SESSION_HMAC_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KB_AUTH_PEPPER", _b64(pepper))
    return pepper


async def _open_kanban_app_engine(
    pg_worker_db: AsyncEngine,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AsyncEngine:
    """Create a non-superuser kanban_app engine and assert FORCE RLS is active."""
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    app_factory = RLSSessionFactory(app_engine)
    ctx = RLSContext(principal_id=user_id, workspace_id=workspace_id, aal_level=2)
    async with app_factory.session(ctx) as s:
        row = (
            (
                await s.execute(
                    text(
                        "SELECT current_user AS cur_user, r.rolsuper, r.rolbypassrls "
                        "FROM pg_roles r WHERE r.rolname = current_user"
                    )
                )
            )
            .mappings()
            .one()
        )
        assert row["cur_user"] == "kanban_app"
        assert row["rolsuper"] is False
        assert row["rolbypassrls"] is False

        force_rls = (
            await s.execute(
                text(
                    "SELECT relforcerowsecurity FROM pg_class "
                    "WHERE relname = 'local_admin_credentials' "
                    "AND relnamespace = 'public'::regnamespace"
                )
            )
        ).scalar_one()
        assert force_rls is True
    return app_engine


async def _seed_session(  # noqa: PLR0913
    api_env: ApiEnv,
    *,
    session_id: uuid.UUID,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    aal_level: int,
    aal2_verified_at: datetime | None,
    aal2_last_active_at: datetime | None,
    token_byte: int,
) -> None:
    await api_env.seed.execute(
        text(
            "INSERT INTO sessions (id, token_sha256, principal_id, workspace_id, aal_level, "
            "aal2_verified_at, aal2_last_active_at, idle_expires_at, absolute_expires_at, "
            "is_persistent) VALUES (:sid, :tok, :pid, :wid, :aal, :v_at, :la_at, "
            "clock_timestamp() + interval '2 hours', clock_timestamp() + interval '1 day', true)"
        ),
        {
            "sid": session_id,
            "tok": bytes([token_byte]) * 32,
            "pid": principal_id,
            "wid": workspace_id,
            "aal": aal_level,
            "v_at": aal2_verified_at,
            "la_at": aal2_last_active_at,
        },
    )


def _csrf_headers(client: httpx.AsyncClient, session_id: uuid.UUID) -> dict[str, str]:
    tok = generate_csrf_token(session_id, b"\x00" * 32)
    client.cookies.set(CSRF_COOKIE_NAME, tok)
    return {CSRF_HEADER_NAME: tok}


@pytest.mark.committed_db
async def test_change_password_rejects_mfa_pending_and_stale_aal2_under_kanban_app_rls(  # noqa: PLR0915
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MFA-enrolled users need fresh AAL2 (<=900s) and non-pending sessions to change password."""
    pepper = _clear_pepper_env(monkeypatch)
    user = await make_user("mfa_pw_guard")
    current_pw = "CurrentStrongPassword123!"
    new_pw = "RotatedStrongPassword456!"
    pw_hash = hash_password_sync(current_pw, pepper)

    now = datetime.now(UTC)
    fresh_sid = uuid.uuid4()
    stale_sid = uuid.uuid4()
    null_ts_sid = uuid.uuid4()

    await api_env.seed.execute(text("SET LOCAL app.is_setup_claim = 'true'"))
    await api_env.seed.execute(
        text("SELECT kb_auth.local_admin_create(:p_id, 'mfa-pw-guard', :hash)"),
        {"p_id": user.id, "hash": pw_hash},
    )
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {"p_id": user.id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
    )
    pending_totp = (
        (
            await api_env.seed.execute(
                text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"), {"p_id": user.id}
            )
        )
        .mappings()
        .first()
    )
    assert pending_totp is not None
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_confirm(:fid, 100)"), {"fid": pending_totp["id"]}
    )
    await _seed_session(
        api_env,
        session_id=fresh_sid,
        principal_id=user.id,
        workspace_id=user.workspace_id,
        aal_level=2,
        aal2_verified_at=now,
        aal2_last_active_at=now,
        token_byte=1,
    )
    await _seed_session(
        api_env,
        session_id=stale_sid,
        principal_id=user.id,
        workspace_id=user.workspace_id,
        aal_level=2,
        aal2_verified_at=now - timedelta(seconds=1000),
        aal2_last_active_at=now - timedelta(seconds=1000),
        token_byte=2,
    )
    await _seed_session(
        api_env,
        session_id=null_ts_sid,
        principal_id=user.id,
        workspace_id=user.workspace_id,
        aal_level=2,
        aal2_verified_at=None,
        aal2_last_active_at=None,
        token_byte=3,
    )
    await api_env.seed.commit()

    app_engine = await _open_kanban_app_engine(pg_worker_db, user.workspace_id, user.id)
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    prev_factory = app.state.session_factory
    prev_limiter = getattr(app.state, "rate_limiter", None)
    app.state.session_factory = RLSSessionFactory(app_engine)
    app.state.rate_limiter = PgRateLimiter(app_engine)
    try:
        # 1. mfa_pending=True rejected directly with 401 MFA_REQUIRED
        pending_principal = PrincipalContext(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            session_id=fresh_sid,
            token_scopes=("session",),
            aal_level=1,
            mfa_pending=True,
        )
        with pytest.raises(ProblemException) as exc_pending:
            await user_settings.change_password(
                user_settings.ChangePasswordRequest(
                    current_password=current_pw, new_password=new_pw
                ),
                MagicMock(),
                pending_principal,
            )
        assert exc_pending.value.status == 401
        assert exc_pending.value.code == "MFA_REQUIRED"

        client = as_principal(user, aal_level=1)
        assert api_env.resolver.principal is not None

        # 2. AAL1 on MFA-enrolled user -> 403 AAL2_REQUIRED (before password oracle check)
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal, session_id=fresh_sid, aal_level=1, mfa_pending=False
        )
        r_aal1 = await client.post(
            "/api/v1/auth/me/password",
            json={"current_password": "WrongPassword123!", "new_password": new_pw},
            headers=_csrf_headers(client, fresh_sid),
        )
        assert r_aal1.status_code == 403
        assert r_aal1.json()["code"] == "AAL2_REQUIRED"

        # 3. Stale AAL2 session (> 900s) -> 403 AAL2_STALE via session_touch_aal2(..., FALSE)
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal,
            session_id=stale_sid,
            aal_level=2,
            aal2_verified_at=now - timedelta(seconds=1000),
            aal2_last_active_at=now - timedelta(seconds=1000),
        )
        r_stale = await client.post(
            "/api/v1/auth/me/password",
            json={"current_password": current_pw, "new_password": new_pw},
            headers=_csrf_headers(client, stale_sid),
        )
        assert r_stale.status_code == 403
        assert r_stale.json()["code"] == "AAL2_STALE"

        # 4. Null aal2_verified_at session -> 403 AAL2_STALE
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal,
            session_id=null_ts_sid,
            aal_level=2,
            aal2_verified_at=None,
            aal2_last_active_at=None,
        )
        r_null = await client.post(
            "/api/v1/auth/me/password",
            json={"current_password": current_pw, "new_password": new_pw},
            headers=_csrf_headers(client, null_ts_sid),
        )
        assert r_null.status_code == 403
        assert r_null.json()["code"] == "AAL2_STALE"

        # 5. Fresh AAL2 session (<= 900s) -> 200 OK and CRYP-02 KB_AUTH_PEPPER preserved
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal,
            session_id=fresh_sid,
            aal_level=2,
            aal2_verified_at=now,
            aal2_last_active_at=now,
        )
        r_ok = await client.post(
            "/api/v1/auth/me/password",
            json={"current_password": current_pw, "new_password": new_pw},
            headers=_csrf_headers(client, fresh_sid),
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["success"] is True

        stored_hash = (
            await api_env.seed.execute(
                text("SELECT password_hash FROM local_admin_credentials WHERE principal_id = :pid"),
                {"pid": user.id},
            )
        ).scalar_one()
        assert verify_password_sync(stored_hash, new_pw, pepper=pepper) is True
        assert verify_password_sync(stored_hash, current_pw, pepper=pepper) is False

        rev_rows = (
            (
                await api_env.seed.execute(
                    text("SELECT id, revoked_at FROM sessions WHERE principal_id = :pid"),
                    {"pid": user.id},
                )
            )
            .mappings()
            .all()
        )
        for row in rev_rows:
            if row["id"] == fresh_sid:
                assert row["revoked_at"] is None
            else:
                assert row["revoked_at"] is not None
    finally:
        app.state.session_factory = prev_factory
        app.state.rate_limiter = prev_limiter
        await app_engine.dispose()


@pytest.mark.committed_db
async def test_change_password_sso_aal1_no_cred_blocked_and_rate_limited(  # noqa: PLR0915
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevent stale AAL1 SSO password planting and throttle rapid current_password guesses."""
    pepper = _clear_pepper_env(monkeypatch)
    sso_user = await make_user("sso_no_cred")
    pw_user = await make_user("rl_pw_user")
    current_pw = "CurrentUserPassword123!"
    new_pw = "BrandNewUserPassword456!"
    pw_hash = hash_password_sync(current_pw, pepper)

    now = datetime.now(UTC)
    sso_stale_sid = uuid.uuid4()
    rl_sid = uuid.uuid4()

    await api_env.seed.execute(text("SET LOCAL app.is_setup_claim = 'true'"))
    await api_env.seed.execute(
        text("SELECT kb_auth.local_admin_create(:p_id, 'rl-pw-user', :hash)"),
        {"p_id": pw_user.id, "hash": pw_hash},
    )
    await _seed_session(
        api_env,
        session_id=sso_stale_sid,
        principal_id=sso_user.id,
        workspace_id=sso_user.workspace_id,
        aal_level=2,
        aal2_verified_at=now - timedelta(seconds=1200),
        aal2_last_active_at=now - timedelta(seconds=1200),
        token_byte=11,
    )
    await api_env.seed.commit()

    app_engine = await _open_kanban_app_engine(pg_worker_db, pw_user.workspace_id, pw_user.id)
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    prev_factory = app.state.session_factory
    prev_limiter = getattr(app.state, "rate_limiter", None)
    prev_km = getattr(app.state, "key_material", None)
    prev_svc = getattr(app.state, "session_service", None)
    app.state.session_factory = RLSSessionFactory(app_engine)
    app.state.rate_limiter = PgRateLimiter(app_engine)
    app.state.key_material = None
    app.state.session_service = None
    try:
        # 1. AAL1 SSO user (cred is None) -> 403 REAUTH_REQUIRED
        sso_client = as_principal(sso_user, aal_level=1)
        assert api_env.resolver.principal is not None
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal, session_id=sso_stale_sid, aal_level=1
        )
        r_sso_aal1 = await sso_client.post(
            "/api/v1/auth/me/password",
            json={"new_password": new_pw},
            headers=_csrf_headers(sso_client, sso_stale_sid),
        )
        assert r_sso_aal1.status_code == 403
        assert r_sso_aal1.json()["code"] == "REAUTH_REQUIRED"

        # 2. SSO user (cred is None) with stale AAL2 -> 403 AAL2_STALE
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal,
            session_id=sso_stale_sid,
            aal_level=2,
            aal2_verified_at=now - timedelta(seconds=1200),
        )
        r_sso_stale = await sso_client.post(
            "/api/v1/auth/me/password",
            json={"new_password": new_pw},
            headers=_csrf_headers(sso_client, sso_stale_sid),
        )
        assert r_sso_stale.status_code == 403
        assert r_sso_stale.json()["code"] == "AAL2_STALE"

        # 3. Rate-limit current_password guesses (attempts 1..5 -> 401, attempt 6 -> 429)
        pw_client = as_principal(pw_user, aal_level=1)
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal, session_id=rl_sid, aal_level=1
        )
        headers = _csrf_headers(pw_client, rl_sid)
        for attempt in range(5):
            r_bad = await pw_client.post(
                "/api/v1/auth/me/password",
                json={"current_password": f"WrongPass{attempt}!", "new_password": new_pw},
                headers=headers,
            )
            assert r_bad.status_code == 401
            assert r_bad.json()["code"] == "INVALID_CREDENTIALS"

        r_rl = await pw_client.post(
            "/api/v1/auth/me/password",
            json={"current_password": current_pw, "new_password": new_pw},
            headers=headers,
        )
        assert r_rl.status_code == 429
        assert r_rl.json()["code"] == "RATE_LIMITED"
        assert int(r_rl.headers["Retry-After"]) >= 1

        # 4. Reset limiter and confirm valid change succeeds using CRYP-02 KB_AUTH_PEPPER only.
        from kanban.security.ratelimit.base import make_key  # noqa: PLC0415

        rl_key = make_key(
            user_settings.PASSWORD_CHANGE_VERIFY,
            str(pw_user.id),
            session_hmac_key=user_settings._get_password_change_hmac_key(  # noqa: SLF001
                MagicMock(app=app), pepper
            ),
        )
        await app.state.rate_limiter.reset(user_settings.PASSWORD_CHANGE_VERIFY, rl_key)
        r_ok = await pw_client.post(
            "/api/v1/auth/me/password",
            json={"current_password": current_pw, "new_password": new_pw},
            headers=headers,
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["success"] is True
    finally:
        app.state.session_factory = prev_factory
        app.state.rate_limiter = prev_limiter
        app.state.key_material = prev_km
        app.state.session_service = prev_svc
        await app_engine.dispose()


@pytest.mark.committed_db
async def test_create_local_credential_no_overwrite_and_409_on_conflict(  # noqa: PLR0915
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent or colliding credential creation returns 409 without overwriting."""
    pepper = _clear_pepper_env(monkeypatch)
    existing_user = await make_user("conflict_owner")
    victim_name_user = await make_user("shared_uname_target")
    new_user = await make_user("fresh_sso_user")

    orig_hash = hash_password_sync("OriginalPassword123!", pepper)
    other_hash = hash_password_sync("OtherUserPassword123!", pepper)
    attacker_hash = hash_password_sync("AttackerPassword123!", pepper)

    # Set victim_name_user display_name identical to new_user to test username collision.
    await api_env.seed.execute(
        text("UPDATE principals SET display_name = 'shared_uname' WHERE id IN (:u1, :u2)"),
        {"u1": victim_name_user.id, "u2": new_user.id},
    )
    await api_env.seed.execute(text("SET LOCAL app.is_setup_claim = 'true'"))
    await api_env.seed.execute(
        text("SELECT kb_auth.local_admin_create(:p_id, 'conflict-owner', :hash)"),
        {"p_id": existing_user.id, "hash": orig_hash},
    )
    await api_env.seed.execute(
        text("SELECT kb_auth.local_admin_create(:p_id, 'shared_uname', :hash)"),
        {"p_id": victim_name_user.id, "hash": other_hash},
    )
    await api_env.seed.commit()

    app_engine = await _open_kanban_app_engine(
        pg_worker_db, existing_user.workspace_id, existing_user.id
    )
    app_factory = RLSSessionFactory(app_engine)
    try:
        # 1. Existing credential for same principal -> 409 CREDENTIAL_ALREADY_EXISTS
        p_existing = PrincipalContext(
            principal_id=existing_user.id,
            workspace_id=existing_user.workspace_id,
            token_scopes=("session",),
            aal_level=2,
        )
        ctx1 = RLSContext(
            principal_id=existing_user.id, workspace_id=existing_user.workspace_id, aal_level=2
        )
        async with app_factory.session(ctx1) as db_session:
            with pytest.raises(ProblemException) as exc_exists:
                await user_settings._create_local_credential_no_overwrite(  # noqa: SLF001
                    db_session, p_existing, attacker_hash
                )
            assert exc_exists.value.status == 409
            assert exc_exists.value.code == "CREDENTIAL_ALREADY_EXISTS"

        # 2. Username already owned by another principal -> 409 USERNAME_CONFLICT
        p_new = PrincipalContext(
            principal_id=new_user.id,
            workspace_id=new_user.workspace_id,
            token_scopes=("session",),
            aal_level=2,
        )
        ctx2 = RLSContext(principal_id=new_user.id, workspace_id=new_user.workspace_id, aal_level=2)
        async with app_factory.session(ctx2) as db_session:
            with pytest.raises(ProblemException) as exc_uname:
                await user_settings._create_local_credential_no_overwrite(  # noqa: SLF001
                    db_session, p_new, attacker_hash
                )
            assert exc_uname.value.status == 409
            assert exc_uname.value.code == "USERNAME_CONFLICT"

        # Confirm neither existing credential was overwritten or deleted.
        h1 = (
            await api_env.seed.execute(
                text("SELECT password_hash FROM local_admin_credentials WHERE principal_id = :pid"),
                {"pid": existing_user.id},
            )
        ).scalar_one()
        h2 = (
            await api_env.seed.execute(
                text("SELECT password_hash FROM local_admin_credentials WHERE principal_id = :pid"),
                {"pid": victim_name_user.id},
            )
        ).scalar_one()
        assert h1 == orig_hash
        assert h2 == other_hash
    finally:
        await app_engine.dispose()

    # 3. Simulated IntegrityError race inside local_admin_create -> 409 CREDENTIAL_ALREADY_EXISTS
    mock_session = AsyncMock()
    res_dname = MagicMock()
    res_dname.scalar_one_or_none.return_value = "race_user"
    res_empty = MagicMock()
    res_empty.scalar_one_or_none.return_value = None
    mock_nested = MagicMock()
    mock_nested.__aenter__ = AsyncMock(return_value=mock_nested)
    mock_nested.__aexit__ = AsyncMock(return_value=False)
    mock_session.begin_nested = MagicMock(return_value=mock_nested)
    mock_session.execute = AsyncMock(
        side_effect=[
            res_dname,
            MagicMock(),
            MagicMock(),
            res_empty,
            res_empty,
            IntegrityError("INSERT", {}, Exception("duplicate key")),
        ]
    )
    p_race = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        token_scopes=("session",),
        aal_level=2,
    )
    with pytest.raises(ProblemException) as exc_race:
        await user_settings._create_local_credential_no_overwrite(  # noqa: SLF001
            mock_session, p_race, attacker_hash
        )
    assert exc_race.value.status == 409
    assert exc_race.value.code == "CREDENTIAL_ALREADY_EXISTS"
