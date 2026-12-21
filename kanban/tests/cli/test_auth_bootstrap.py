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

from database.session import RLSSessionFactory
from database.testing.pg_harness import build_dsn
from deploy.standalone.keyring import load_or_create_keyring
from kanban.api.deps import PrincipalContext
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, generate_csrf_token
from kanban.auth.sessions.service import SessionService
from kanban.auth.setup import mint_setup_token_if_uninitialized
from kanban.cli.auth import _resolve_app_dsn_and_key_material
from kanban.cli.ctl import main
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
