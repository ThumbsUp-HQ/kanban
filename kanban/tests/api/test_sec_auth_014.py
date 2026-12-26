# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: SLF001
"""Security and non-regression tests for KAN-774 (SEC-AUTH-014, CWE-377).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - First-boot setup token generation, atomic 0o600 persistence under a 0o700
     parent directory, and initial SERVER_ADMIN claim succeed with unchanged
     HTTP response schema.
2. Exploit / Bypass Closure (SEC-AUTH-014 Negative Security Invariant):
   - Running _persist_token under os.umask(0o000) creates the file with 0o600
     directly at os.open birth (never Path.write_text + post-hoc Path.chmod).
   - PermissionError on /run/kanban and /var/lib/kanban/... never falls back
     to /tmp (tempfile.gettempdir()) and fails closed cleanly (returns None).
   - Pre-planted live symlinks, dangling symlinks, symlinked parents/ancestors,
     symlinked fallbacks, and TOCTOU symlinks before replace fail closed
     without overwriting symlink targets.
3. Environment & Mode Compatibility Parity:
   - Standalone and production Settings modes, explicit tmp_path / env overrides
     (KB_SETUP_TOKEN_FILE, KB_SETUP_TOKEN_PATH, KANBAN_SETUP_TOKEN_PATH,
     KANBAN_DATA_DIR, KANBAN_RUN_DIR), and storage_contracts STOR-07 parity.
4. Resource, Concurrency & Boundary Limits:
   - SAVEPOINT-isolated kanban_app FORCE RLS verification, concurrent first-boot
     claim race (strictly 1 x 200 OK and N-1 x 401 SETUP_TOKEN_INVALID),
     atomic rotation, short-write temp cleanup, and token entropy/length bounds.
"""

from __future__ import annotations

import asyncio
import io
import os
import stat
import tempfile
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Annotated
from unittest.mock import patch

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.api.request_id import RequestIdMiddleware
from kanban.api.v1 import build_v1_router
from kanban.auth.mfa.policy import require_aal2
from kanban.auth.mfa.webauthn import WebauthnService
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, CsrfMiddleware
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.auth.setup import (
    SETUP_TOKEN_REGEX,
    SetupBootstrapService,
    generate_setup_token,
    hash_setup_token,
    mint_setup_token_if_uninitialized,
)
from kanban.security.envelope import StaticKekProvider
from kanban.security.keys import KeyMaterial
from kanban.security.ratelimit.pg import PgRateLimiter
from kanban.settings import Settings
from kanban.storage_contracts import CANONICAL_RUN_DIR, STORAGE_CONTRACTS

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.api.deps import PrincipalContext

ORIGIN = "https://kanban.example.com"
RP_ID = "kanban.example.com"

_ENV_VARS_TO_CLEAR: tuple[str, ...] = (
    "KB_SETUP_TOKEN_FILE",
    "KB_SETUP_TOKEN_PATH",
    "KANBAN_SETUP_TOKEN_PATH",
    "KANBAN_SETUP_TOKEN_FILE",
    "KB_DATA_DIR",
    "KANBAN_DATA_DIR",
    "KB_RUN_DIR",
    "KANBAN_RUN_DIR",
)


def _make_key_material() -> KeyMaterial:
    """Provide deterministic cryptographic key material for setup tests."""
    return KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="kek-v1",
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )


def _make_prod_settings() -> Settings:
    """Provide production-mode Settings for setup claim testing."""
    return Settings(
        deployment_mode="production",
        public_origin=ORIGIN,
        webauthn_rp_id=RP_ID,
        webauthn_rp_name="👍kanban",
    )


def _clear_setup_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var_name in _ENV_VARS_TO_CLEAR:
        monkeypatch.delenv(var_name, raising=False)


def _make_deny_mkdir(
    prefixes: tuple[str, ...],
    *,
    recorded: list[str] | None = None,
    record_prefixes: tuple[str, ...] = (),
) -> Callable[..., None]:
    real_mkdir = Path.mkdir

    def _guarded_mkdir(
        self: Path,
        mode: int = 0o777,
        parents: bool = False,  # noqa: FBT001, FBT002
        exist_ok: bool = False,  # noqa: FBT001, FBT002
    ) -> None:
        path_str = str(self)
        if any(path_str.startswith(pfx) for pfx in prefixes):
            msg = f"Permission denied: {path_str}"
            raise PermissionError(msg)
        if recorded is not None and any(path_str.startswith(pfx) for pfx in record_prefixes):
            recorded.append(path_str)
        real_mkdir(self, mode=mode, parents=parents, exist_ok=exist_ok)

    return _guarded_mkdir


def _build_app(
    factory: RLSSessionFactory,
    key_material: KeyMaterial,
    rate_limiter: PgRateLimiter,
    settings: Settings,
) -> FastAPI:
    """Build minimal FastAPI application with setup and auth routers."""
    session_service = SessionService(key_material.session_hmac_key)
    app = FastAPI(title="SEC-AUTH-014 Setup Test App")
    app.state.settings = settings
    app.state.session_service = session_service
    app.state.session_factory = factory
    app.state.key_material = key_material
    app.state.rate_limiter = rate_limiter
    app.state.kek_provider = StaticKekProvider(
        {key_material.master_kek_kid: key_material.master_kek},
        current=key_material.master_kek_kid,
    )
    app.state.webauthn_service = WebauthnService(
        rp_id=settings.effective_rp_id,
        rp_name=settings.webauthn_rp_name,
        expected_origin=settings.effective_origin,
    )
    app.state.principal_resolver = SessionCookieResolver(session_service, factory)
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.include_router(build_v1_router(), prefix="/api/v1")

    @app.get("/api/v1/admin/auth-cards")
    async def _admin_auth_cards(
        principal: Annotated[PrincipalContext, Depends(require_aal2())],
    ) -> dict[str, str]:
        return {"status": "ok", "principal_id": str(principal.principal_id)}

    app.add_middleware(CsrfMiddleware, session_hmac_key=key_material.session_hmac_key)
    app.add_middleware(RequestIdMiddleware)
    return app


@pytest.fixture
async def clean_app_factory(pg_worker_db: AsyncEngine) -> AsyncIterator[RLSSessionFactory]:
    """Provide a kanban_app RLSSessionFactory with clean setup tables before/after test."""
    truncate_sql = (
        "TRUNCATE workspaces, principals, users, role_bindings, auth_provider_cards, "
        "activity_records, activity_chain_heads, sessions, rate_limit_buckets, "
        "local_admin_credentials, setup_claim_tokens, "
        "totp_factors, webauthn_credentials "
        "RESTART IDENTITY CASCADE"
    )
    async with pg_worker_db.connect() as conn:
        await conn.execute(text(truncate_sql))
        await conn.commit()

    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=5,
        max_overflow=0,
    )
    try:
        yield RLSSessionFactory(app_engine)
    finally:
        await app_engine.dispose()
        async with pg_worker_db.connect() as conn:
            await conn.execute(text(truncate_sql))
            await conn.commit()


# --- 1. Authorized Happy-Path Non-Regression (Positive) ---


@pytest.mark.asyncio
async def test_sec_auth_014_happy_path_mint_persist_0600_and_claim(
    clean_app_factory: RLSSessionFactory,
    pg_worker_db: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """First-boot token generation, 0o600 persistence, and SERVER_ADMIN claim succeed."""
    _clear_setup_env(monkeypatch)
    key_material = _make_key_material()
    prod_settings = _make_prod_settings()
    token_path = tmp_path / "run_state" / "setup_token"
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(token_path))

    stdout_buf = io.StringIO()
    minted = await mint_setup_token_if_uninitialized(
        clean_app_factory,
        key_material=key_material,
        settings=prod_settings,
        stdout=stdout_buf,
    )
    assert minted is not None
    assert SETUP_TOKEN_REGEX.match(minted)

    # Parent dir is 0o700, file is 0o600, banner redacts secret and mentions persisted path
    assert stat.S_IMODE(token_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
    persisted_token = token_path.read_text(encoding="utf-8")
    assert persisted_token == minted
    banner = stdout_buf.getvalue()
    assert "[REDACTED:SETUP_TOKEN]" in banner
    assert f"claim token written to {token_path}" in banner
    assert minted not in banner

    rate_limiter = PgRateLimiter(pg_worker_db)
    app = _build_app(clean_app_factory, key_material, rate_limiter, prod_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url=ORIGIN, headers={"Origin": ORIGIN}
    ) as client:
        status_before = await client.get("/api/v1/setup/status")
        assert status_before.status_code == 200
        assert status_before.json() == {"initialized": False}

        session_res = await client.get("/api/v1/auth/session")
        assert session_res.status_code == 200
        csrf_token = str(session_res.json()["csrf_token"])

        claim_res = await client.post(
            "/api/v1/setup/claim",
            json={
                "token": persisted_token,
                "username": "rootadmin",
                "display_name": "Root Administrator",
                "password": "SecurePassword1234!",
                "email": "root@kanban.example",
            },
            headers={CSRF_HEADER_NAME: csrf_token},
        )
        assert claim_res.status_code == 200
        body = claim_res.json()
        assert body["status"] == "enrollment_required"
        assert isinstance(uuid.UUID(body["principal_id"]), uuid.UUID)
        assert isinstance(uuid.UUID(body["enrollment_id"]), uuid.UUID)
        assert isinstance(body["csrf_token"], str)
        assert set(body.keys()) == {"status", "principal_id", "enrollment_id", "csrf_token"}
        assert session_res.cookies.get(CSRF_COOKIE_NAME) is not None

        status_after = await client.get("/api/v1/setup/status")
        assert status_after.status_code == 200
        assert status_after.json() == {"initialized": True}


# --- 2. Exploit / Bypass Closure (SEC-AUTH-014 Negative Security Invariant) ---


def test_sec_auth_014_umask_000_atomic_0600_birth_and_no_post_hoc_chmod(
    tmp_path: Path,
) -> None:
    """Under umask(0o000), token file is born 0o600 via os.open with O_NOFOLLOW."""
    target = tmp_path / "nested_private" / "sub" / "setup_token"
    token = generate_setup_token()

    real_open = os.open
    observed_opens: list[tuple[str, int, int | None, int]] = []

    def spy_open(path: str, flags: int, mode: int | None = None) -> int:
        fd = real_open(path, flags) if mode is None else real_open(path, flags, mode)
        created_mode = stat.S_IMODE(os.fstat(fd).st_mode)
        observed_opens.append((path, flags, mode, created_mode))
        return fd

    def forbidden_write_text(*_args: object, **_kwargs: object) -> int:
        msg = "Path.write_text must never be used to persist setup tokens"
        raise AssertionError(msg)

    def forbidden_chmod(*_args: object, **_kwargs: object) -> None:
        msg = "Path.chmod must never be used on setup token file post-creation"
        raise AssertionError(msg)

    old_umask = os.umask(0o000)
    try:
        with (
            patch("kanban.auth.setup.os.open", side_effect=spy_open),
            patch.object(Path, "write_text", forbidden_write_text),
            patch.object(Path, "chmod", forbidden_chmod),
        ):
            written = SetupBootstrapService._persist_token(str(target), token)
    finally:
        os.umask(old_umask)

    assert written == str(target)
    assert target.read_text(encoding="utf-8") == token
    assert len(observed_opens) == 1

    opened_path, opened_flags, requested_mode, birth_mode = observed_opens[0]
    assert Path(opened_path).parent == target.parent
    assert opened_path != str(target)
    assert bool(opened_flags & os.O_WRONLY)
    assert bool(opened_flags & os.O_CREAT)
    assert bool(opened_flags & os.O_EXCL)
    if hasattr(os, "O_NOFOLLOW"):
        assert bool(opened_flags & os.O_NOFOLLOW)
    assert requested_mode == 0o600
    assert birth_mode == 0o600

    # Every newly created parent dir has 0o700 even under umask(0o000)
    assert stat.S_IMODE((tmp_path / "nested_private").stat().st_mode) == 0o700
    assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    # Zero leftover temp files in parent directory
    assert [p.name for p in target.parent.iterdir()] == ["setup_token"]


class _UninitSessionFactory:
    """Minimal session factory stub returning uninitialized status for minting."""

    def session(self, _ctx: object) -> object:
        class _CM:
            async def __aenter__(self) -> object:
                class _S:
                    async def execute(self, *_a: object, **_kw: object) -> object:
                        class _R:
                            def scalar_one(self) -> bool:
                                return True

                        return _R()

                return _S()

            async def __aexit__(self, *_a: object) -> None:
                return None

        return _CM()


@pytest.mark.asyncio
async def test_sec_auth_014_permission_error_never_falls_back_to_tmp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PermissionError on /run/kanban and /var/lib/kanban/... never writes under /tmp."""
    _clear_setup_env(monkeypatch)
    isolated_tmp = tmp_path / "isolated_sys_tmp"
    isolated_tmp.mkdir(mode=0o700)
    monkeypatch.setenv("TMPDIR", str(isolated_tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(isolated_tmp))
    assert Path(tempfile.gettempdir()) == isolated_tmp

    real_open = os.open
    attempted_tmp_paths: list[str] = []
    guarded_mkdir = _make_deny_mkdir(
        ("/run/kanban", "/var/lib/kanban"),
        recorded=attempted_tmp_paths,
        record_prefixes=("/tmp", str(isolated_tmp)),
    )

    def spy_open(path: str, flags: int, mode: int | None = None) -> int:
        if path.startswith(("/tmp", str(isolated_tmp))):
            attempted_tmp_paths.append(path)
        return real_open(path, flags) if mode is None else real_open(path, flags, mode)

    monkeypatch.setattr(Path, "mkdir", guarded_mkdir)
    monkeypatch.setattr("kanban.auth.setup.os.open", spy_open)

    token = generate_setup_token()
    assert SetupBootstrapService._persist_token("/run/kanban/setup_token", token) is None
    assert attempted_tmp_paths == []
    assert list(isolated_tmp.iterdir()) == []

    out = io.StringIO()
    svc = SetupBootstrapService(
        _UninitSessionFactory(),  # type: ignore[arg-type]
        key_material=_make_key_material(),
        settings=Settings(run_dir=Path("/run/kanban")),
    )
    minted = await svc.mint_token_if_uninitialized(stdout=out)
    assert minted is not None
    assert "(token claim available via setup wizard)" in out.getvalue()
    assert str(isolated_tmp) not in out.getvalue()
    assert attempted_tmp_paths == []
    assert list(isolated_tmp.iterdir()) == []


def test_sec_auth_014_symlink_target_parent_fallback_and_toctou_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-planted symlinks (target, dangling, parent, fallback, TOCTOU) fail closed."""
    _clear_setup_env(monkeypatch)
    token = generate_setup_token()

    # 1. Pre-planted live symlink at primary target (even with writable fallback configured)
    fallback_data = tmp_path / "fallback_data"
    fallback_data.mkdir(mode=0o700)
    monkeypatch.setenv("KB_DATA_DIR", str(fallback_data))

    victim = tmp_path / "victim.txt"
    victim.write_text("DO_NOT_OVERWRITE", encoding="utf-8")
    live_symlink = tmp_path / "setup_token_live_link"
    live_symlink.symlink_to(victim)

    assert SetupBootstrapService._persist_token(str(live_symlink), token) is None
    assert victim.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE"
    assert not (fallback_data / "secrets" / "setup_token").exists()

    # 2. Pre-planted dangling symlink at primary target
    dangling_target = tmp_path / "never_created"
    dangling_link = tmp_path / "setup_token_dangling_link"
    dangling_link.symlink_to(dangling_target)

    assert SetupBootstrapService._persist_token(str(dangling_link), token) is None
    assert not dangling_target.exists()

    # 3. Symlinked parent directory and symlinked ancestor directory
    victim_dir = tmp_path / "victim_dir"
    victim_dir.mkdir(mode=0o700)
    sym_parent = tmp_path / "sym_parent"
    sym_parent.symlink_to(victim_dir)

    assert SetupBootstrapService._persist_token(str(sym_parent / "setup_token"), token) is None
    assert SetupBootstrapService._persist_token(str(sym_parent / "sub" / "setup_token"), token) is (
        None
    )
    assert list(victim_dir.iterdir()) == []

    # 4. Symlink planted at fallback destination when primary raises PermissionError
    fb_secrets = fallback_data / "secrets"
    fb_secrets.mkdir(mode=0o700)
    fb_link = fb_secrets / "setup_token"
    fb_link.symlink_to(victim)

    with patch.object(Path, "mkdir", _make_deny_mkdir(("/run/kanban",))):
        assert SetupBootstrapService._persist_token("/run/kanban/setup_token", token) is None
    assert victim.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE"

    # 5. TOCTOU race: target swapped to symlink right before atomic replace
    race_dir = tmp_path / "toctou_dir"
    race_dir.mkdir(mode=0o700)
    race_target = race_dir / "setup_token"
    real_fsync = os.fsync

    def swap_during_fsync(fd: int) -> None:
        real_fsync(fd)
        if not race_target.is_symlink():
            race_target.symlink_to(victim)

    with patch("kanban.auth.setup.os.fsync", side_effect=swap_during_fsync):
        assert SetupBootstrapService._persist_token(str(race_target), token) is None
    assert victim.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE"
    # Only the planted symlink remains; atomic temp file was cleaned up
    assert [p.name for p in race_dir.iterdir()] == ["setup_token"]
    assert race_target.is_symlink()


# --- 3. Environment & Mode Compatibility Parity ---


def test_sec_auth_014_storage_contracts_and_fallback_env_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Storage contract STOR-07 and KANBAN_DATA_DIR / KANBAN_RUN_DIR fallbacks stay aligned."""
    assert Path("/run/kanban") == CANONICAL_RUN_DIR
    assert STORAGE_CONTRACTS["STOR-07"].canonical_path == CANONICAL_RUN_DIR

    setup_py = Path(__file__).resolve().parents[2] / "auth" / "setup.py"
    setup_src = setup_py.read_text(encoding="utf-8")
    assert "CASCADING CONTRACT [STOR-07]:" in setup_src
    assert "CASCADING CONTRACT [CRYP-02]:" in setup_src
    assert "tempfile" not in setup_src

    _clear_setup_env(monkeypatch)
    k_data = tmp_path / "kanban_data_fb"
    monkeypatch.setenv("KANBAN_DATA_DIR", str(k_data))
    with patch.object(Path, "mkdir", _make_deny_mkdir(("/run/kanban",))):
        written_data = SetupBootstrapService._persist_token(
            "/run/kanban/setup_token", generate_setup_token()
        )
    assert written_data == str(k_data / "secrets" / "setup_token")
    assert stat.S_IMODE((k_data / "secrets").stat().st_mode) == 0o700
    assert stat.S_IMODE(Path(written_data).stat().st_mode) == 0o600

    _clear_setup_env(monkeypatch)
    k_run = tmp_path / "kanban_run_fb"
    monkeypatch.setenv("KANBAN_RUN_DIR", str(k_run))
    with patch.object(Path, "mkdir", _make_deny_mkdir(("/run/kanban",))):
        written_run = SetupBootstrapService._persist_token(
            "/run/kanban/setup_token", generate_setup_token()
        )
    assert written_run == str(k_run / "setup_token")
    assert stat.S_IMODE(Path(written_run).stat().st_mode) == 0o600


@pytest.mark.asyncio
async def test_sec_auth_014_env_and_mode_compatibility_parity(
    clean_app_factory: RLSSessionFactory,
    pg_worker_db: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Standalone, production, explicit env token paths, and Settings.run_dir work."""
    key_material = _make_key_material()

    for env_var in (
        "KB_SETUP_TOKEN_FILE",
        "KB_SETUP_TOKEN_PATH",
        "KANBAN_SETUP_TOKEN_PATH",
        "KANBAN_SETUP_TOKEN_FILE",
    ):
        _clear_setup_env(monkeypatch)
        dest = tmp_path / f"dir_{env_var.lower()}" / "setup_token"
        monkeypatch.setenv(env_var, str(dest))
        settings = (
            Settings(deployment_mode="standalone", public_origin="http://localhost:8080")
            if "FILE" in env_var
            else _make_prod_settings()
        )
        token = await mint_setup_token_if_uninitialized(
            clean_app_factory,
            key_material=key_material,
            settings=settings,
            stdout=io.StringIO(),
        )
        assert token is not None
        assert dest.read_text(encoding="utf-8") == token
        assert stat.S_IMODE(dest.stat().st_mode) == 0o600

        async with pg_worker_db.connect() as conn:
            await conn.execute(text("TRUNCATE setup_claim_tokens RESTART IDENTITY CASCADE"))
            await conn.commit()

    # Verify Settings.run_dir works when token path env vars are unset
    _clear_setup_env(monkeypatch)
    custom_run = tmp_path / "settings_run"
    settings_with_run = Settings(deployment_mode="standalone", run_dir=custom_run)
    token2 = await mint_setup_token_if_uninitialized(
        clean_app_factory,
        key_material=key_material,
        settings=settings_with_run,
        stdout=io.StringIO(),
    )
    assert token2 is not None
    expected_run_token = custom_run / "setup_token"
    assert expected_run_token.read_text(encoding="utf-8") == token2
    assert stat.S_IMODE(expected_run_token.stat().st_mode) == 0o600


# --- 4. Resource, Concurrency & Boundary Limits ---


def test_sec_auth_014_token_bounds_empty_dest_and_short_write_cleanup(tmp_path: Path) -> None:
    """Verify token bounds, empty dest fail-closed, short-write cleanup, and overwrite."""
    tok = generate_setup_token()
    assert len(tok) == 52
    assert SETUP_TOKEN_REGEX.fullmatch(tok) is not None
    digest = hash_setup_token(tok, b"p" * 32)
    assert len(digest) == 32

    assert SetupBootstrapService._persist_token("", tok) is None
    assert SetupBootstrapService._persist_token("   ", tok) is None

    err_dir = tmp_path / "short_write_dir"
    err_target = err_dir / "setup_token"
    with patch("kanban.auth.setup.os.write", return_value=0):
        assert SetupBootstrapService._persist_token(str(err_target), tok) is None
    assert not err_target.exists()
    assert list(err_dir.iterdir()) == []

    tok2 = generate_setup_token()
    assert SetupBootstrapService._persist_token(str(err_target), tok) == str(err_target)
    assert SetupBootstrapService._persist_token(str(err_target), tok2) == str(err_target)
    assert err_target.read_text(encoding="utf-8") == tok2
    assert stat.S_IMODE(err_target.stat().st_mode) == 0o600
    assert [p.name for p in err_dir.iterdir()] == ["setup_token"]


@pytest.mark.asyncio
async def test_sec_auth_014_savepoint_rls_kanban_app_isolation(
    db_session: AsyncSession,
) -> None:
    """Verify SAVEPOINT-isolated kanban_app FORCE ROW LEVEL SECURITY on setup_claim_tokens."""
    rls_res = await db_session.execute(
        text(
            "SELECT relrowsecurity, relforcerowsecurity "
            "FROM pg_class WHERE relname = 'setup_claim_tokens'"
        )
    )
    row = rls_res.first()
    assert row is not None
    assert bool(row[0]) is True
    assert bool(row[1]) is True

    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    role_res = await db_session.execute(text("SELECT current_user"))
    assert role_res.scalar_one() == "kanban_app"
    is_init = await db_session.execute(text("SELECT kb_auth.setup_is_initialized()"))
    assert isinstance(is_init.scalar_one(), bool)


@pytest.mark.asyncio
async def test_sec_auth_014_concurrent_first_boot_claim_race(
    clean_app_factory: RLSSessionFactory,
    pg_worker_db: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent POST /api/v1/setup/claim with persisted token yields strictly 1 x 200."""
    _clear_setup_env(monkeypatch)
    key_material = _make_key_material()
    prod_settings = _make_prod_settings()
    token_path = tmp_path / "race_run" / "setup_token"
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(token_path))

    minted = await mint_setup_token_if_uninitialized(
        clean_app_factory,
        key_material=key_material,
        settings=prod_settings,
        stdout=io.StringIO(),
    )
    assert minted is not None
    persisted_token = token_path.read_text(encoding="utf-8")

    rate_limiter = PgRateLimiter(pg_worker_db)
    app = _build_app(clean_app_factory, key_material, rate_limiter, prod_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url=ORIGIN, headers={"Origin": ORIGIN}
    ) as client:
        session_res = await client.get("/api/v1/auth/session")
        assert session_res.status_code == 200
        csrf_token = str(session_res.json()["csrf_token"])

        async def _attempt(idx: int) -> httpx.Response:
            return await client.post(
                "/api/v1/setup/claim",
                json={
                    "token": persisted_token,
                    "username": f"raceadmin{idx}",
                    "display_name": f"Race Admin {idx}",
                    "password": "RacePassword12345!",
                    "email": f"race{idx}@kanban.example",
                },
                headers={CSRF_HEADER_NAME: csrf_token},
            )

        responses = await asyncio.gather(_attempt(1), _attempt(2), _attempt(3))

    statuses = sorted(r.status_code for r in responses)
    assert statuses == [200, 401, 401]
    failed_codes = [r.json()["code"] for r in responses if r.status_code == 401]
    assert failed_codes == ["SETUP_TOKEN_INVALID", "SETUP_TOKEN_INVALID"]

    # Confirm strictly 1 user exists in DB
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0))
    async with clean_app_factory.session(anon_ctx) as session:
        res = await session.execute(text("SELECT kb_auth.setup_is_initialized()"))
        assert res.scalar_one() is True
