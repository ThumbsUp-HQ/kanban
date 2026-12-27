# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: S106
"""Tests for kanban-ctl auth bootstrap, revoke-bootstrap, and key-mint hardening (KAN-852)."""

from __future__ import annotations

import base64
import io
import json
import os
import stat
import uuid
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from deploy.standalone.keyring import load_or_create_keyring
from kanban.api.deps import PrincipalContext
from kanban.app import create_app
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, generate_csrf_token
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.auth.setup import mint_setup_token_if_uninitialized
from kanban.cli.auth import (
    _read_bootstrap_context,
    _resolve_app_dsn_and_key_material,
    register_auth_subparsers,
)
from kanban.cli.ctl import main
from kanban.cli.ops import check_forbidden_secret_args
from kanban.security.boundary import CredentialBoundary
from kanban.security.keys import KeyMaterial
from kanban.security.mcp_keys import introspect_subject_token, mint_mcp_api_key

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture
def key_material() -> KeyMaterial:
    """Provide deterministic cryptographic keys for CLI bootstrap tests."""
    return KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="kek-v1",
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )


@pytest.fixture
def _env_keys(monkeypatch: pytest.MonkeyPatch, key_material: KeyMaterial) -> None:
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(key_material.master_kek))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(key_material.auth_pepper))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(key_material.session_hmac_key))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", key_material.master_kek_kid)


@pytest.fixture
async def clean_setup_db(pg_worker_db: AsyncEngine) -> AsyncIterator[None]:
    """Reset setup state before and after each CLI bootstrap integration test."""

    async def _truncate() -> None:
        async with pg_worker_db.connect() as conn:
            await conn.execute(
                text(
                    "TRUNCATE workspaces, principals, users, role_bindings, auth_provider_cards, "
                    "activity_records, activity_chain_heads, sessions, rate_limit_buckets, "
                    "local_admin_credentials, setup_claim_tokens, totp_factors, "
                    "webauthn_credentials, mcp_api_keys, projects, custom_field_definitions "
                    "RESTART IDENTITY CASCADE"
                )
            )
            await conn.commit()

    await _truncate()
    try:
        yield
    finally:
        await _truncate()


def _app_dsn(pg_worker_db: AsyncEngine) -> str:
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    return build_dsn(database=db_name, host=socket_dir, user="kanban_app")


async def _mint_setup_token_file(
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
    token_path: Path,
    *,
    ttl_seconds: int = 3600,
) -> str:
    app_engine = create_async_engine(_app_dsn(pg_worker_db))
    try:
        factory = RLSSessionFactory(app_engine)
        with patch.dict(os.environ, {"KB_SETUP_TOKEN_FILE": str(token_path)}):
            token = await mint_setup_token_if_uninitialized(
                factory,
                key_material=key_material,
                ttl_seconds=ttl_seconds,
                stdout=io.StringIO(),
            )
        assert token is not None
        return token
    finally:
        await app_engine.dispose()


def _run_ctl(argv: list[str]) -> tuple[int, str, str]:
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
        code = main(argv)
    return code, stdout_buf.getvalue(), stderr_buf.getvalue()


@pytest.mark.usefixtures("_env_keys", "clean_setup_db")
@pytest.mark.asyncio
async def test_bootstrap_developer_preset_and_revoke(  # noqa: PLR0915
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Developer preset consumes setup_token under kanban_app RLS and mints/revokes kb_adm_*."""
    token_path = tmp_path / "run" / "setup_token"
    await _mint_setup_token_file(pg_worker_db, key_material, token_path)
    assert token_path.is_file()

    monkeypatch.setenv("KANBAN_DATABASE_URL", _app_dsn(pg_worker_db))
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(token_path))
    monkeypatch.setenv("KB_RUN_DIR", str(token_path.parent))

    code, out, err = _run_ctl(["auth", "bootstrap", "--json-out", "-"])
    assert code == 0, f"stderr={err} stdout={out}"
    data = json.loads(out)

    assert data["username"] == "admin"
    assert data["display_name"] == "Server Administrator"
    assert data["email"] == "admin@local.kanban"
    assert len(data["temp_password"]) == 24
    assert data["mfa_factors_enrolled"] == 0
    assert data["workspace_name"] == "General"
    assert data["workspace_slug"] == "general"
    assert data["project_name"] == "General"
    assert data["project_key"] == "GEN"
    assert data["applied_preset"] == "developer"
    assert data["custom_fields"] == []
    assert data["bootstrap_api_key"].startswith("kb_adm_")
    assert data["bootstrap_key_label"] == "first-boot-agent-bootstrap"
    assert data["bootstrap_key_scopes"] == ["admin:read", "admin:write"]
    assert data["bootstrap_key_capability_mask"] == 127
    assert not token_path.exists()

    # Verify 0 MFA factors, 0 custom fields, and valid active bootstrap key in DB
    async with pg_worker_db.connect() as conn:
        mfa_row = (
            (
                await conn.execute(
                    text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
                    {"p_id": uuid.UUID(data["principal_id"])},
                )
            )
            .mappings()
            .one()
        )
        assert mfa_row["has_active_totp"] is False
        assert int(mfa_row["webauthn_credential_count"]) == 0
        assert int(mfa_row["unused_recovery_codes"]) == 0

        cf_count = await conn.scalar(
            text("SELECT count(*) FROM custom_field_definitions WHERE project_id = :pid"),
            {"pid": uuid.UUID(data["project_id"])},
        )
        assert cf_count == 0

        key_row = (
            (
                await conn.execute(
                    text(
                        "SELECT surface, scopes, capability_mask, expires_at, created_at, "
                        "revoked_at FROM mcp_api_keys WHERE id = :kid"
                    ),
                    {"kid": uuid.UUID(data["bootstrap_key_id"])},
                )
            )
            .mappings()
            .one()
        )
        assert key_row["surface"] == "admin"
        assert list(key_row["scopes"]) == ["admin:read", "admin:write"]
        assert key_row["capability_mask"] == 127
        assert key_row["revoked_at"] is None
        delta = key_row["expires_at"] - key_row["created_at"]
        assert timedelta(minutes=29) <= delta <= timedelta(minutes=31)

    # Re-running bootstrap after initialization fails closed (exit 1)
    code_reinit, _, err_reinit = _run_ctl(["auth", "bootstrap", "--json-out", "-"])
    assert code_reinit == 1
    assert "already initialized" in err_reinit.lower()

    # Revoke bootstrap key via CLI
    code_rev, out_rev, err_rev = _run_ctl(["auth", "revoke-bootstrap", "--json-out", "-"])
    assert code_rev == 0, err_rev
    rev_data = json.loads(out_rev)
    assert rev_data["revoked_count"] == 1
    assert data["bootstrap_key_id"] in rev_data["revoked_key_ids"]

    # Idempotent second revoke-bootstrap succeeds with count=0
    code_rev2, out_rev2, _ = _run_ctl(["auth", "revoke-bootstrap"])
    assert code_rev2 == 0
    assert "revoked_count=0" in out_rev2

    async with pg_worker_db.connect() as conn:
        revoked_at = await conn.scalar(
            text("SELECT revoked_at FROM mcp_api_keys WHERE id = :kid"),
            {"kid": uuid.UUID(data["bootstrap_key_id"])},
        )
        assert revoked_at is not None


@pytest.mark.usefixtures("_env_keys", "clean_setup_db")
@pytest.mark.asyncio
async def test_bootstrap_security_preset_seeds_triage_fields(
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security preset creates editable cve-id, impact, and likelihood fields on project."""
    token_path = tmp_path / "run" / "setup_token"
    await _mint_setup_token_file(pg_worker_db, key_material, token_path)

    json_file = tmp_path / "out" / "bootstrap.json"
    monkeypatch.setenv("KANBAN_DATABASE_URL", _app_dsn(pg_worker_db))
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(token_path))
    monkeypatch.setenv("KB_RUN_DIR", str(token_path.parent))

    code, out, err = _run_ctl(
        [
            "auth",
            "bootstrap",
            "--username",
            "secadmin",
            "--display-name",
            "SecOps Lead",
            "--email",
            "secops@example.com",
            "--workspace-name",
            "AppSec",
            "--workspace-slug",
            "appsec",
            "--project-name",
            "Vuln Triage",
            "--project-key",
            "VULN",
            "--preset",
            "security",
            "--ttl-minutes",
            "15",
            "--json-out",
            str(json_file),
        ]
    )
    assert code == 0, f"stderr={err} stdout={out}"
    assert stat.S_IMODE(json_file.stat().st_mode) == 0o600
    data = json.loads(json_file.read_text(encoding="utf-8"))

    assert data["applied_preset"] == "security"
    assert data["custom_fields"] == ["cve-id", "impact", "likelihood"]
    assert data["project_key"] == "VULN"
    assert data["project_name"] == "Vuln Triage"

    async with pg_worker_db.connect() as conn:
        rows = (
            (
                await conn.execute(
                    text(
                        "SELECT slug, name, field_kind, output_format, output_format_metadata, "
                        "show_in_create_modal, sort_order "
                        "FROM custom_field_definitions WHERE project_id = :pid "
                        "ORDER BY sort_order ASC"
                    ),
                    {"pid": uuid.UUID(data["project_id"])},
                )
            )
            .mappings()
            .all()
        )
        assert [r["slug"] for r in rows] == ["cve-id", "impact", "likelihood"]
        assert all(r["field_kind"] == "editable" for r in rows)
        assert all(r["show_in_create_modal"] is True for r in rows)
        assert rows[0]["output_format"] == "text"
        assert rows[0]["output_format_metadata"]["monospace"] is True
        assert rows[0]["output_format_metadata"]["max_length"] == 64
        assert rows[1]["output_format"] == "select"
        assert [o["value"] for o in rows[1]["output_format_metadata"]["options"]] == [
            "Critical",
            "High",
            "Medium",
            "Low",
            "Informational",
        ]
        assert rows[2]["output_format"] == "select"
        assert [o["value"] for o in rows[2]["output_format_metadata"]["options"]] == [
            "High",
            "Medium",
            "Low",
        ]

    # Revoke-bootstrap works even with custom username via bootstrap_context.json
    code_rev, out_rev, _ = _run_ctl(["auth", "revoke-bootstrap", "--json-out", "-"])
    assert code_rev == 0
    assert json.loads(out_rev)["revoked_count"] == 1


@pytest.mark.usefixtures("_env_keys", "clean_setup_db")
@pytest.mark.asyncio
async def test_bootstrap_negative_guards_and_fail_closed(
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify secret argv rejection, TTL bounds, missing/expired token, and non-bypass guard."""
    # 1. Secret flags in argv exit 2 with SECRET_IN_ARGV_FORBIDDEN
    for bad_argv in (
        ["auth", "bootstrap", "--password", "SuperSecret1234!"],
        ["auth", "bootstrap", "--token", "kb_setup_abc"],
        ["auth", "bootstrap", "--secret", "xyz"],
        ["auth", "bootstrap", "--key", "rawkey"],
        ["auth", "bootstrap", "--passphrase", "secret"],
        ["auth", "bootstrap", "--db-url", "postgresql://u:pass@localhost/db"],
    ):
        code, _, err = _run_ctl(bad_argv)
        assert code == 2
        assert "SECRET_IN_ARGV_FORBIDDEN" in err

    # 2. TTL bounds 5..60 and invalid flags
    for bad_ttl in ("4", "61"):
        code, _, _ = _run_ctl(["auth", "bootstrap", "--ttl-minutes", bad_ttl])
        assert code == 2

    for bad_flag_argv in (
        ["auth", "bootstrap", "--project-key", "invalid!"],
        ["auth", "bootstrap", "--workspace-slug", "Bad_Slug"],
        ["auth", "bootstrap", "--username", "X"],
    ):
        code, _, _ = _run_ctl(bad_flag_argv)
        assert code == 2

    # 3. Missing setup_token fails closed (exit 1)
    missing_tok = tmp_path / "run" / "missing_setup_token"
    monkeypatch.setenv("KANBAN_DATABASE_URL", _app_dsn(pg_worker_db))
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(missing_tok))
    code_missing, _, err_missing = _run_ctl(["auth", "bootstrap"])
    assert code_missing == 1
    assert "setup token" in err_missing.lower()

    # 4. Symlinked setup_token fails closed (exit 1)
    real_file = tmp_path / "real_tok"
    real_file.write_text("kb_setup_" + "A" * 43, encoding="utf-8")
    sym_tok = tmp_path / "sym_tok"
    sym_tok.symlink_to(real_file)
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(sym_tok))
    code_sym, _, err_sym = _run_ctl(["auth", "bootstrap"])
    assert code_sym == 1
    assert "symlink" in err_sym.lower()

    # 5. Expired setup_token in DB fails closed (exit 1)
    exp_tok = tmp_path / "run" / "expired_token"
    await _mint_setup_token_file(pg_worker_db, key_material, exp_tok, ttl_seconds=-10)
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(exp_tok))
    code_exp, _, err_exp = _run_ctl(["auth", "bootstrap"])
    assert code_exp == 1
    assert "SETUP_TOKEN_INVALID" in err_exp

    # 6. Bypass role (kanban_test / migrator) rejected by verify_non_bypass_role()
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    user = os.environ.get("KB_TEST_PGUSER", "kanban_test")
    monkeypatch.setenv(
        "KANBAN_DATABASE_URL", build_dsn(database=db_name, host=socket_dir, user=user)
    )
    code_bypass, _, err_bypass = _run_ctl(["auth", "bootstrap"])
    assert code_bypass == 1
    assert "kanban_app" in err_bypass


def test_standalone_keyring_resolution_and_missing_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve standalone keyring.json when DB URL is unset and fail closed if absent."""
    monkeypatch.delenv("KANBAN_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    missing_kr = tmp_path / "secrets" / "keyring.json"
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(missing_kr))
    code, _, err = _run_ctl(["auth", "bootstrap"])
    assert code == 1
    assert "keyring" in err.lower()

    kr = load_or_create_keyring(missing_kr)
    monkeypatch.setenv("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    dsn, km = _resolve_app_dsn_and_key_material()
    assert "kanban_app:" in dsn
    assert km.master_kek == kr.master_kek
    assert km.auth_pepper == kr.auth_pepper
    assert km.session_hmac_key == kr.session_hmac_key


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_non_interactive_key_mint_guard_and_password_change_revokes_bootstrap(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
    key_material: KeyMaterial,
) -> None:
    """Ephemeral kb_adm_* and session_id=None cannot mint keys; password revokes bootstrap."""
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(key_material.master_kek))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(key_material.auth_pepper))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(key_material.session_hmac_key))

    admin = await make_user("boot_admin", workspace_role="SERVER_ADMIN")
    # Enroll TOTP so AAL2 checks pass for interactive session
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {"p_id": admin.id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
    )
    pending = (
        await api_env.seed.execute(
            text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
            {"p_id": admin.id},
        )
    ).scalar_one()
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
        {"p_fid": pending},
    )

    # Seed an ephemeral bootstrap kb_adm_* key labeled first-boot-agent-bootstrap
    await api_env.seed.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"),
        {"pid": str(admin.id)},
    )
    await api_env.seed.execute(
        text("SELECT set_config('app.workspace_id', :ws_id, true)"),
        {"ws_id": str(admin.workspace_id)},
    )
    boot_key, raw_boot_key = await mint_mcp_api_key(
        api_env.seed,
        workspace_id=admin.workspace_id,
        principal_id=admin.id,
        surface="admin",
        scopes=["admin:read", "admin:write"],
        created_by_id=admin.id,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
        scope_tier="workspace",
        owner_kind="service_bot",
        capability_mask=127,
        caller_aal_level=2,
        label="first-boot-agent-bootstrap",
    )
    await api_env.seed.commit()
    assert raw_boot_key.startswith("kb_adm_")

    # 1. Calling POST /api/v1/auth/mcp-keys, /admin/mcp-keys, or /mcp-keys with
    #    ephemeral kb_adm_* credential OR session_id=None MUST return 403 FORBIDDEN.
    api_env.resolver.principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("admin:read", "admin:write"),
        aal_level=2,
        session_id=None,
        is_mcp_credential=True,
        credential_id=boot_key.id,
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="admin",
            workspace_allowlist=frozenset({admin.workspace_id}),
            capability_mask=127,
            has_aal2_provenance=True,
        ),
    )

    for endpoint in ("/api/v1/auth/mcp-keys", "/api/v1/admin/mcp-keys", "/api/v1/mcp-keys"):
        resp = await api_env.client.post(
            endpoint,
            json={"surface": "agent", "scopes": ["agent:read"], "scope_tier": "workspace"},
        )
        assert resp.status_code == 403, f"{endpoint} returned {resp.status_code}: {resp.text}"
        assert resp.json()["code"] == "FORBIDDEN"

    # Also session_id=None without is_mcp_credential must return 403 FORBIDDEN
    api_env.resolver.principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        session_id=None,
        is_mcp_credential=False,
    )
    for endpoint in ("/api/v1/auth/mcp-keys", "/api/v1/admin/mcp-keys"):
        resp_nosess = await api_env.client.post(
            endpoint,
            json={"surface": "agent", "scopes": ["agent:read"], "scope_tier": "workspace"},
        )
        assert resp_nosess.status_code == 403
        assert resp_nosess.json()["code"] == "FORBIDDEN"

    # 2. Interactive browser session changing password revokes first-boot-agent-bootstrap key
    svc = SessionService(key_material.session_hmac_key)
    issued = await svc.create_after_login(
        api_env.seed,
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        aal_level=2,
        mfa_pending=False,
    )
    await api_env.seed.commit()

    api_env.resolver.principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        session_id=issued.session_id,
        aal2_verified_at=issued.aal2_verified_at,
        aal2_last_active_at=issued.aal2_last_active_at,
        token_kind="session",
        owner_kind="user",
    )
    csrf_tok = generate_csrf_token(issued.session_id, b"\x00" * 32)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf_tok
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)

    pw_res = await api_env.client.post(
        "/api/v1/auth/me/password",
        json={"new_password": "BrandNewAdminPass1234!"},
    )
    assert pw_res.status_code == 200, pw_res.text

    # Confirm the bootstrap key is now revoked and fails introspection
    revoked_at = await api_env.seed.scalar(
        text("SELECT revoked_at FROM mcp_api_keys WHERE id = :kid"),
        {"kid": boot_key.id},
    )
    assert revoked_at is not None
    intro = await introspect_subject_token(api_env.seed, raw_boot_key, surface="admin")
    assert intro.active is False

    # Verify audit event MCP_KEY_REVOKED was emitted
    rev_event = await api_env.seed.scalar(
        text(
            "SELECT count(*) FROM activity_records "
            "WHERE workspace_id = :ws_id AND event_type = 'MCP_KEY_REVOKED'"
        ),
        {"ws_id": admin.workspace_id},
    )
    assert int(rev_event or 0) >= 1


def test_check_forbidden_secret_args_direct() -> None:
    """Direct unit tests for check_forbidden_secret_args across all secret flags."""
    for flag in (
        "--password",
        "--temp-password",
        "--token",
        "--setup-token",
        "--secret",
        "--api-key",
        "--key",
        "--passphrase",
    ):
        assert check_forbidden_secret_args(["auth", "bootstrap", flag, "val"]) is True
        assert check_forbidden_secret_args(["auth", "bootstrap", f"{flag}=val"]) is True

    assert check_forbidden_secret_args(["auth", "bootstrap", "--username", "admin"]) is False
    assert check_forbidden_secret_args(["auth", "bootstrap", "--", "--password", "x"]) is False

    import argparse  # noqa: PLC0415

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    register_auth_subparsers(sub)
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["auth", "bootstrap", "--password", "x"])
    assert exc_info.value.code == 2


@pytest.mark.usefixtures("_env_keys", "clean_setup_db")
@pytest.mark.asyncio
async def test_bootstrap_cli_coverage_paths(
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover token file errors, non-JSON stdout summary, and --workspace revoke paths."""
    monkeypatch.setenv("KANBAN_DATABASE_URL", _app_dsn(pg_worker_db))
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KB_RUN_DIR", str(run_dir))

    # Empty, malformed, and symlink setup token files fail closed (exit 1)
    tok_file = run_dir / "setup_token"
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(tok_file))

    tok_file.write_bytes(b"")
    code_empty, _, err_empty = _run_ctl(["auth", "bootstrap"])
    assert code_empty == 1
    assert "invalid size" in err_empty.lower()

    tok_file.write_text("not-a-valid-token\n", encoding="utf-8")
    code_bad, _, err_bad = _run_ctl(["auth", "bootstrap"])
    assert code_bad == 1
    assert "format" in err_bad.lower()

    sym_file = run_dir / "setup_token_sym"
    sym_file.symlink_to(tok_file)
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(sym_file))
    code_sym, _, err_sym = _run_ctl(["auth", "bootstrap"])
    assert code_sym == 1
    assert "symlink" in err_sym.lower()

    tok_dir = run_dir / "setup_token_dir"
    tok_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(tok_dir))
    code_dir, _, err_dir = _run_ctl(["auth", "bootstrap"])
    assert code_dir == 1
    assert "regular file" in err_dir.lower()

    # Mint real setup token and run non-JSON stdout bootstrap (--preset developer)
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(tok_file))
    tok_file.unlink()
    await _mint_setup_token_file(pg_worker_db, key_material, tok_file)
    code_ok, out_ok, err_ok = _run_ctl(["auth", "bootstrap"])
    assert code_ok == 0, err_ok
    assert "BOOTSTRAP_SUCCESS" in out_ok
    assert "preset=developer" in out_ok
    assert "custom_fields=none" in out_ok

    # Corrupt bootstrap_context.json and exercise both no-workspace and --workspace revoke paths
    ctx_file = run_dir / "bootstrap_context.json"
    ctx_file.write_text("{corrupt-json", encoding="utf-8")
    code_rev_nows, out_rev_nows, err_rev_nows = _run_ctl(["auth", "revoke-bootstrap"])
    assert code_rev_nows == 0, err_rev_nows
    assert "BOOTSTRAP_KEYS_REVOKED" in out_rev_nows
    assert "revoked_count=1" in out_rev_nows

    code_rev, out_rev, err_rev = _run_ctl(["auth", "revoke-bootstrap", "--workspace", "general"])
    assert code_rev == 0, err_rev
    assert "BOOTSTRAP_KEYS_REVOKED" in out_rev
    assert "revoked_count=0" in out_rev

    code_none, out_none, err_none = _run_ctl(
        ["auth", "revoke-bootstrap", "--username", "no_such_admin"]
    )
    assert code_none == 0, err_none
    assert "revoked_count=0" in out_none


@pytest.mark.usefixtures("_env_keys", "clean_setup_db")
@pytest.mark.asyncio
async def test_bootstrap_bearer_http_end_to_end(
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify real Authorization: Bearer <bootstrap_api_key> HTTP behavior end-to-end."""
    import httpx  # noqa: PLC0415

    tok_file = tmp_path / "run" / "setup_token"
    monkeypatch.setenv("KB_RUN_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(tok_file))
    monkeypatch.setenv("KANBAN_DATABASE_URL", _app_dsn(pg_worker_db))
    await _mint_setup_token_file(pg_worker_db, key_material, tok_file)

    code, out, err = _run_ctl(
        [
            "auth",
            "bootstrap",
            "--preset",
            "security",
            "--project-name",
            "Sec Lab",
            "--project-key",
            "SECLAB",
            "--json-out",
            "-",
        ]
    )
    assert code == 0, err
    boot_data = json.loads(out)
    boot_key = boot_data["bootstrap_api_key"]
    assert boot_key.startswith("kb_adm_")

    app_engine = create_async_engine(_app_dsn(pg_worker_db), pool_size=5, max_overflow=0)
    session_factory = RLSSessionFactory(app_engine)
    session_service = SessionService(key_material.session_hmac_key)
    app = create_app()
    app.state.key_material = key_material
    app.state.session_factory = session_factory
    app.state.session_service = session_service
    app.state.principal_resolver = SessionCookieResolver(session_service, session_factory)

    bearer_headers = {"Authorization": f"Bearer {boot_key}"}
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            # 1. Seeded security custom fields readable over HTTP
            cf_resp = await client.get(
                "/api/v1/projects/SECLAB/custom-fields", headers=bearer_headers
            )
            assert cf_resp.status_code == 200, cf_resp.text
            cf_items = cf_resp.json()
            cf_list = cf_items.get("items", cf_items) if isinstance(cf_items, dict) else cf_items
            assert [f["slug"] for f in cf_list] == ["cve-id", "impact", "likelihood"]

            # 2. Admin read endpoint succeeds with bootstrap Bearer token
            adm_get = await client.get("/api/v1/admin/mcp-keys", headers=bearer_headers)
            assert adm_get.status_code == 200, adm_get.text

            # 3. Non-interactive key minting is blocked (403) on all 3 endpoints
            for mint_ep in ("/api/v1/mcp-keys", "/api/v1/auth/mcp-keys", "/api/v1/admin/mcp-keys"):
                mint_resp = await client.post(
                    mint_ep,
                    headers=bearer_headers,
                    json={"surface": "agent", "scopes": ["agent:read"], "scope_tier": "workspace"},
                )
                assert mint_resp.status_code == 403, f"{mint_ep}: {mint_resp.text}"

            # 4. After kanban-ctl auth revoke-bootstrap, Bearer token returns 401
            rev_code, rev_out, rev_err = _run_ctl(["auth", "revoke-bootstrap", "--json-out", "-"])
            assert rev_code == 0, rev_err
            assert json.loads(rev_out)["revoked_count"] == 1

            adm_after_rev = await client.get("/api/v1/admin/mcp-keys", headers=bearer_headers)
            assert adm_after_rev.status_code == 401, adm_after_rev.text

            # 5. Also verify POST /api/v1/auth/me/password revokes an active bootstrap key over HTTP
            await _assert_password_change_revokes_bearer_key(
                client=client,
                session_factory=session_factory,
                session_service=session_service,
                key_material=key_material,
                boot_data=boot_data,
            )
    finally:
        await app_engine.dispose()


async def _assert_password_change_revokes_bearer_key(
    *,
    client: object,
    session_factory: RLSSessionFactory,
    session_service: SessionService,
    key_material: KeyMaterial,
    boot_data: dict[str, object],
) -> None:
    """Mint a bootstrap key, change password via HTTP, and confirm Bearer returns 401."""
    import httpx  # noqa: PLC0415

    assert isinstance(client, httpx.AsyncClient)
    principal_id = uuid.UUID(str(boot_data["principal_id"]))
    workspace_id = uuid.UUID(str(boot_data["workspace_id"]))
    rls_ctx = RLSContext(
        principal_id=principal_id,
        workspace_id=workspace_id,
        aal_level=2,
        token_scopes=("session",),
    )
    async with session_factory.session(rls_ctx) as db_sess:
        _, raw_key_2 = await mint_mcp_api_key(
            db_sess,
            workspace_id=workspace_id,
            principal_id=principal_id,
            created_by_id=principal_id,
            surface="admin",
            scopes=["admin:read", "admin:write"],
            label="first-boot-agent-bootstrap",
            capability_mask=127,
            expires_at=datetime.now(UTC) + timedelta(minutes=30),
        )
        issued = await session_service.create_after_login(
            db_sess,
            principal_id=principal_id,
            workspace_id=workspace_id,
            aal_level=2,
            mfa_pending=False,
        )
        await db_sess.commit()

    bearer_headers_2 = {"Authorization": f"Bearer {raw_key_2}"}
    assert (await client.get("/api/v1/admin/mcp-keys", headers=bearer_headers_2)).status_code == 200

    csrf_tok = generate_csrf_token(issued.session_id, key_material.session_hmac_key)
    client.cookies.set(SESSION_COOKIE_NAME, issued.cookie_val)
    client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
    pw_resp = await client.post(
        "/api/v1/auth/me/password",
        headers={CSRF_HEADER_NAME: csrf_tok},
        json={
            "current_password": str(boot_data["temp_password"]),
            "new_password": "RotatedAdminPassword1234!",
        },
    )
    assert pw_resp.status_code == 200, pw_resp.text

    adm_after_pw = await client.get("/api/v1/admin/mcp-keys", headers=bearer_headers_2)
    assert adm_after_pw.status_code == 401, adm_after_pw.text


@pytest.mark.usefixtures("_env_keys", "clean_setup_db")
@pytest.mark.asyncio
async def test_emergency_unlock_coverage(
    pg_worker_db: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover auth emergency-unlock paths in kanban.cli.auth for >=95% branch coverage."""
    admin_dsn = pg_worker_db.url.render_as_string(hide_password=False)
    monkeypatch.setenv("KANBAN_ADMIN_DATABASE_URL", admin_dsn)

    # 1. Missing --enable-local-admin, oversized reason, control-char reason -> exit 2
    assert _run_ctl(["auth", "emergency-unlock", "--reason", "Missing flag"])[0] == 2
    assert (
        _run_ctl(["auth", "emergency-unlock", "--enable-local-admin", "--reason", "a" * 300])[0]
        == 2
    )
    assert (
        _run_ctl(["auth", "emergency-unlock", "--enable-local-admin", "--reason", "\x01\x02"])[0]
        == 2
    )

    # 2. No workspaces in DB -> exit 1
    code_empty, _, err_empty = _run_ctl(
        ["auth", "emergency-unlock", "--enable-local-admin", "--reason", "No workspace check"]
    )
    assert code_empty == 1
    assert "no workspaces" in err_empty.lower()

    # 2. Seed one workspace -> unlock succeeds via implicit single workspace & --workspace slug/UUID
    ws1 = uuid.uuid4()
    ws2 = uuid.uuid4()
    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text("INSERT INTO workspaces (id, name, slug) VALUES (:id, 'General', 'general')"),
            {"id": ws1},
        )

    code_slug, out_slug, err_slug = _run_ctl(
        [
            "auth",
            "emergency-unlock",
            "--enable-local-admin",
            "--workspace",
            "general",
            "--reason",
            "Slug unlock test",
        ]
    )
    assert code_slug == 0, err_slug
    assert "EMERGENCY_UNLOCK_SUCCESS" in out_slug

    code_uuid, out_uuid, err_uuid = _run_ctl(
        [
            "auth",
            "emergency-unlock",
            "--enable-local-admin",
            "--workspace",
            str(ws1),
            "--reason",
            "UUID unlock test",
        ]
    )
    assert code_uuid == 0, err_uuid
    assert "EMERGENCY_UNLOCK_SUCCESS" in out_uuid

    code_missing, _, err_missing = _run_ctl(
        [
            "auth",
            "emergency-unlock",
            "--enable-local-admin",
            "--workspace",
            "does-not-exist",
            "--reason",
            "Missing slug",
        ]
    )
    assert code_missing == 1
    assert "not found" in err_missing.lower()

    # 3. Multiple workspaces without --workspace -> exit 2
    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text("INSERT INTO workspaces (id, name, slug) VALUES (:id, 'Second', 'second')"),
            {"id": ws2},
        )

    code_multi, _, err_multi = _run_ctl(
        [
            "auth",
            "emergency-unlock",
            "--enable-local-admin",
            "--reason",
            "Ambiguous multi workspace",
        ]
    )
    assert code_multi == 2
    assert "multiple workspaces" in err_multi.lower()


def test_bootstrap_and_unlock_error_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover fail-closed keyring, DSN, and DB error branches in kanban.cli.auth."""
    # 1. Missing KANBAN_DATABASE_URL + missing keyring -> exit 1 on bootstrap & revoke-bootstrap
    monkeypatch.delenv("KANBAN_DATABASE_URL", raising=False)
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(tmp_path / "missing_keyring.json"))
    monkeypatch.setenv("KB_SETUP_TOKEN_FILE", str(tmp_path / "missing_tok"))
    code_b, _, err_b = _run_ctl(["auth", "bootstrap"])
    assert code_b == 1
    assert "database" in err_b.lower() or "keyring" in err_b.lower()

    code_r, _, err_r = _run_ctl(["auth", "revoke-bootstrap"])
    assert code_r == 1
    assert "database" in err_r.lower() or "keyring" in err_r.lower()

    # 2. Invalid KANBAN_MASTER_KEK -> exit 1
    monkeypatch.setenv("KANBAN_DATABASE_URL", "postgresql+asyncpg://kanban_app@localhost/db")
    monkeypatch.setenv("KANBAN_MASTER_KEK", "not-valid-base64!")
    code_k, _, _ = _run_ctl(["auth", "bootstrap"])
    assert code_k == 1

    # 3. Unreachable DB DSN -> revoke-bootstrap and emergency-unlock fail closed (exit 1)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/bad")
    monkeypatch.setenv("KANBAN_ADMIN_DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/bad")

    code_rev_err, _, err_rev_err = _run_ctl(["auth", "revoke-bootstrap"])
    assert code_rev_err == 1
    assert "error" in err_rev_err.lower()

    code_unl_err, _, err_unl_err = _run_ctl(
        ["auth", "emergency-unlock", "--enable-local-admin", "--reason", "Unreachable DB test"]
    )
    assert code_unl_err == 1
    assert "error" in err_unl_err.lower()

    # 4. Corrupt / incomplete keyring.json & non-dict bootstrap_context.json
    kr_bad = tmp_path / "bad_keyring.json"
    kr_bad.write_text("{bad-json", encoding="utf-8")
    monkeypatch.delenv("KANBAN_DATABASE_URL", raising=False)
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(kr_bad))
    assert _run_ctl(["auth", "bootstrap"])[0] == 1

    kr_nodsn = tmp_path / "nodsn_keyring.json"
    kr_nodsn.write_text(json.dumps({"master_kek": _b64(b"k" * 32)}), encoding="utf-8")
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(kr_nodsn))
    assert _run_ctl(["auth", "bootstrap"])[0] == 1

    run_dir = tmp_path / "run_nondict"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "bootstrap_context.json").write_text("[]", encoding="utf-8")
    monkeypatch.setenv("KB_RUN_DIR", str(run_dir))
    assert _read_bootstrap_context() is None

    # 5. Unexpected bootstrap DB error fails closed (exit 1)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_DATABASE_URL", "postgresql+asyncpg://kanban_app@127.0.0.1:1/db")
    with patch(
        "kanban.cli.auth._execute_bootstrap_tx",
        side_effect=RuntimeError("simulated db error"),
    ):
        code_err, _, err_msg = _run_ctl(["auth", "bootstrap"])
        assert code_err == 1
        assert "error executing bootstrap" in err_msg.lower()


@pytest.mark.usefixtures("_env_keys", "clean_setup_db")
@pytest.mark.asyncio
async def test_revoke_bootstrap_rejects_bypass_role(
    pg_worker_db: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify revoke-bootstrap fails closed if executed with BYPASSRLS/superuser role."""
    monkeypatch.setenv(
        "KANBAN_DATABASE_URL", pg_worker_db.url.render_as_string(hide_password=False)
    )
    code, _, err = _run_ctl(["auth", "revoke-bootstrap"])
    assert code == 1
    assert "kanban_app" in err.lower()
