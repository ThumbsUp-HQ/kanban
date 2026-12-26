# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Fail-closed key custody, group-admin LAST_FACTOR, and setup regex tests (KAN-914)."""

from __future__ import annotations

import base64
import os
import uuid
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.requests import Request

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.v1 import auth_mfa, auth_webauthn
from kanban.auth.setup import SETUP_TOKEN_REGEX, generate_setup_token
from kanban.security.keys import KeyMaterial, KeyMaterialError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _clear_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for env_name in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KANBAN_AUTH_PEPPER",
        "KB_AUTH_PEPPER",
        "KANBAN_SESSION_HMAC_KEY",
        "KB_AUTH_SESSION_HMAC_KEY",
        "KANBAN_MASTER_KEK_FILE",
        "KANBAN_AUTH_PEPPER_FILE",
        "KANBAN_SESSION_HMAC_KEY_FILE",
    ):
        monkeypatch.delenv(env_name, raising=False)


def _bare_request() -> tuple[FastAPI, Request]:
    app = FastAPI()
    req = Request({"type": "http", "method": "POST", "path": "/api/v1/auth/mfa", "app": app})
    return app, req


def test_kek_provider_resolution_and_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """_get_kek_provider resolves configured sources and fails closed without hardcoded fallback."""
    _clear_key_env(monkeypatch)
    app, req = _bare_request()

    # 1. Unconfigured keyring raises KeyMaterialError (no b"k"*32 fallback)
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        MagicMock(side_effect=KeyMaterialError("no keyring")),
    )
    with pytest.raises(KeyMaterialError, match="no keyring"):
        auth_mfa._get_kek_provider(req)  # noqa: SLF001

    # 2. Non-KeyMaterialError load failures wrap as KeyMaterialError
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        MagicMock(side_effect=OSError("disk offline")),
    )
    with pytest.raises(KeyMaterialError, match="KEK material is not configured"):
        auth_mfa._get_kek_provider(req)  # noqa: SLF001

    # 3. Valid load_key_material caches StaticKekProvider on app.state
    loaded_km = KeyMaterial(
        master_kek=b"a" * 32,
        master_kek_kid="loaded-kid",
        auth_pepper=b"b" * 32,
        session_hmac_key=b"c" * 32,
    )
    monkeypatch.setattr("kanban.security.keys.load_key_material", MagicMock(return_value=loaded_km))
    resolved = auth_mfa._get_kek_provider(req)  # noqa: SLF001
    assert resolved is app.state.kek_provider
    assert auth_mfa._get_kek_provider(req) is resolved  # noqa: SLF001

    # 4. app.state.key_material resolution
    app2, req2 = _bare_request()
    app2.state.key_material = loaded_km
    resolved2 = auth_mfa._get_kek_provider(req2)  # noqa: SLF001
    assert resolved2 is app2.state.kek_provider


def test_auth_pepper_resolution_and_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """_get_auth_pepper rejects missing or malformed config without b'p'*32 fallback."""
    _clear_key_env(monkeypatch)
    app, req = _bare_request()

    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        MagicMock(side_effect=KeyMaterialError("no keyring")),
    )

    # 1. Unconfigured -> KeyMaterialError
    with pytest.raises(KeyMaterialError, match="auth pepper is not configured"):
        auth_mfa._get_auth_pepper(req)  # noqa: SLF001

    # 1b. Non-KeyMaterialError load failure checks env and fails closed if absent
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        MagicMock(side_effect=OSError("disk offline")),
    )
    with pytest.raises(KeyMaterialError, match="auth pepper is not configured"):
        auth_mfa._get_auth_pepper(req)  # noqa: SLF001

    # 2. Invalid base64url env var -> KeyMaterialError
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", "!!!not-base64!!!")
    with pytest.raises(KeyMaterialError, match="valid base64url"):
        auth_mfa._get_auth_pepper(req)  # noqa: SLF001

    # 3. Short decoded env var (<16 bytes) -> KeyMaterialError
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"short"))
    with pytest.raises(KeyMaterialError, match="at least 16 bytes"):
        auth_mfa._get_auth_pepper(req)  # noqa: SLF001

    # 4. Valid KB_AUTH_PEPPER env var -> decoded bytes
    monkeypatch.delenv("KANBAN_AUTH_PEPPER", raising=False)
    monkeypatch.setenv("KB_AUTH_PEPPER", _b64(b"q" * 32))
    assert auth_mfa._get_auth_pepper(req) == b"q" * 32  # noqa: SLF001

    # 5. load_key_material and app.state.key_material precedence
    km = KeyMaterial(
        master_kek=b"a" * 32,
        master_kek_kid="k1",
        auth_pepper=b"r" * 32,
        session_hmac_key=b"c" * 32,
    )
    monkeypatch.setattr("kanban.security.keys.load_key_material", MagicMock(return_value=km))
    assert auth_mfa._get_auth_pepper(req) == b"r" * 32  # noqa: SLF001

    app.state.key_material = KeyMaterial(
        master_kek=b"a" * 32,
        master_kek_kid="k1",
        auth_pepper=b"t" * 32,
        session_hmac_key=b"c" * 32,
    )
    assert auth_mfa._get_auth_pepper(req) == b"t" * 32  # noqa: SLF001


@pytest.mark.parametrize(
    "resolver",
    [auth_mfa._get_session_hmac_key, auth_webauthn._get_session_hmac_key],  # noqa: SLF001
)
def test_session_hmac_key_fail_closed_across_mfa_and_webauthn(
    monkeypatch: pytest.MonkeyPatch,
    resolver: object,
) -> None:
    """Both auth_mfa and auth_webauthn fail closed without hardcoded fallback keys."""
    _clear_key_env(monkeypatch)
    app, req = _bare_request()

    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        MagicMock(side_effect=KeyMaterialError("no keyring")),
    )

    # 1. Unconfigured -> KeyMaterialError
    with pytest.raises(KeyMaterialError, match="session HMAC key is not configured"):
        resolver(req)  # type: ignore[operator]

    # 1b. Non-KeyMaterialError load failure checks env and fails closed if absent
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        MagicMock(side_effect=OSError("disk offline")),
    )
    with pytest.raises(KeyMaterialError, match="session HMAC key is not configured"):
        resolver(req)  # type: ignore[operator]

    # 2. Invalid base64url env var -> KeyMaterialError
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", "%%%bad%%%")
    with pytest.raises(KeyMaterialError, match="valid base64url"):
        resolver(req)  # type: ignore[operator]

    # 3. Short env var (<16 bytes) -> KeyMaterialError
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"tiny"))
    with pytest.raises(KeyMaterialError, match="at least 16 bytes"):
        resolver(req)  # type: ignore[operator]

    # 4. Valid env var fallback
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY", raising=False)
    monkeypatch.setenv("KB_AUTH_SESSION_HMAC_KEY", _b64(b"z" * 32))
    assert resolver(req) == b"z" * 32  # type: ignore[operator]

    # 5. load_key_material, app.state.key_material, app.state.session_service precedence
    km = KeyMaterial(
        master_kek=b"a" * 32,
        master_kek_kid="k1",
        auth_pepper=b"b" * 32,
        session_hmac_key=b"x" * 32,
    )
    monkeypatch.setattr("kanban.security.keys.load_key_material", MagicMock(return_value=km))
    assert resolver(req) == b"x" * 32  # type: ignore[operator]

    app.state.key_material = KeyMaterial(
        master_kek=b"a" * 32,
        master_kek_kid="k1",
        auth_pepper=b"b" * 32,
        session_hmac_key=b"y" * 32,
    )
    assert resolver(req) == b"y" * 32  # type: ignore[operator]

    app.state.session_service = MagicMock(session_hmac_key=b"w" * 32)
    assert resolver(req) == b"w" * 32  # type: ignore[operator]


@pytest.mark.parametrize("keyring_env", ["KANBAN_KEYRING_FILE", "KB_KEYRING_PATH"])
def test_explicit_corrupt_keyring_reraises_instead_of_env_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    keyring_env: str,
) -> None:
    """Explicit corrupt/insecure keyring files must raise KeyMaterialError, never use env vars."""
    _clear_key_env(monkeypatch)
    bad_keyring = tmp_path / "keyring.json"
    bad_keyring.write_text("{not valid json", encoding="utf-8")
    bad_keyring.chmod(0o600)

    monkeypatch.setenv(keyring_env, str(bad_keyring))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))

    _, req = _bare_request()
    with pytest.raises(KeyMaterialError, match="Failed to read or parse keyring JSON"):
        auth_mfa._get_auth_pepper(req)  # noqa: SLF001
    with pytest.raises(KeyMaterialError, match="Failed to read or parse keyring JSON"):
        auth_mfa._get_session_hmac_key(req)  # noqa: SLF001

    bad_keyring.write_text("{}", encoding="utf-8")
    bad_keyring.chmod(0o644)
    with pytest.raises(KeyMaterialError, match="too permissive"):
        auth_mfa._get_auth_pepper(req)  # noqa: SLF001
    with pytest.raises(KeyMaterialError, match="too permissive"):
        auth_webauthn._get_session_hmac_key(req)  # noqa: SLF001


def test_setup_token_regex_rejects_trailing_and_embedded_newlines() -> None:
    """SETUP_TOKEN_REGEX must enforce start/end anchors so trailing newlines never match."""
    valid_token = generate_setup_token()
    assert SETUP_TOKEN_REGEX.match(valid_token) is not None

    for invalid_token in (
        f"{valid_token}\n",
        f"{valid_token}\r\n",
        f"\n{valid_token}",
        f"{valid_token[:-1]}\n",
        f"kb_setup_{'A' * 42}",
        f"kb_setup_{'A' * 44}",
        f"other_prefix_{'A' * 43}",
    ):
        assert SETUP_TOKEN_REGEX.match(invalid_token) is None


async def _assert_non_bypass_kanban_app_rls(
    pg_worker_db: AsyncEngine,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    expected_group_ids: tuple[uuid.UUID, ...],
) -> None:
    """Verify tests execute as non-bypass kanban_app with FORCE RLS active on role_bindings."""
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    try:
        app_factory = RLSSessionFactory(app_engine)
        ctx = RLSContext(principal_id=user_id, workspace_id=workspace_id, aal_level=2)
        async with app_factory.session(ctx) as s:
            role_row = (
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
            assert role_row["cur_user"] == "kanban_app"
            assert role_row["rolsuper"] is False
            assert role_row["rolbypassrls"] is False

            force_rls = (
                await s.execute(
                    text(
                        "SELECT relforcerowsecurity FROM pg_class "
                        "WHERE relname = 'role_bindings' AND relnamespace = 'public'::regnamespace"
                    )
                )
            ).scalar_one()
            assert force_rls is True

            eff_set = set(
                (await s.execute(text("SELECT app_effective_principal_set()"))).scalar_one()
            )
            assert user_id in eff_set
            for gid in expected_group_ids:
                assert gid in eff_set
    finally:
        await app_engine.dispose()


@pytest.mark.committed_db
@pytest.mark.parametrize(
    "case",
    [
        ("WORKSPACE_ADMIN", "workspace", "WORKSPACE_MEMBER", False),
        ("PROJECT_ADMIN", "project", "MEMBER", True),
    ],
)
async def test_group_granted_admin_enforces_last_factor_on_totp_and_webauthn_delete(  # noqa: PLR0913, PLR0917
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, str, str, bool],
) -> None:
    """Group-granted admins hit 409 LAST_FACTOR over HTTP under kanban_app FORCE RLS."""
    admin_role, scope_type, downgraded_role, nested_group = case
    _clear_key_env(monkeypatch)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")

    # Seed bootstrap workspace/user/group/MFA rows under migrator/superuser session
    user = await make_user(f"grp_{admin_role.lower()}_{'nested' if nested_group else 'direct'}")
    ws_id = user.workspace_id
    project_id = (
        await make_project("GRPMFA", created_by=user) if scope_type == "project" else None
    )
    parent_group_id = uuid.uuid4()
    child_group_id = uuid.uuid4() if nested_group else None
    cred_pk_id = uuid.uuid4()

    group_specs = [(parent_group_id, "Parent Admin Group")]
    if child_group_id is not None:
        group_specs.append((child_group_id, "Child Member Group"))
    for gid, gname in group_specs:
        await api_env.seed.execute(
            text(
                "INSERT INTO principals (id, workspace_id, principal_type, display_name, status) "
                "VALUES (:id, :ws_id, 'GROUP', :name, 'ACTIVE')"
            ),
            {"id": gid, "ws_id": ws_id, "name": gname},
        )
        await api_env.seed.execute(
            text(
                "INSERT INTO groups (id, principal_type, workspace_id, name) "
                "VALUES (:id, 'GROUP', :ws_id, :name)"
            ),
            {"id": gid, "ws_id": ws_id, "name": gname},
        )

    if child_group_id is not None:
        await api_env.seed.execute(
            text(
                "INSERT INTO principal_group_edges (member_id, group_id, workspace_id) "
                "VALUES (:uid, :child_gid, :ws_id), (:child_gid, :parent_gid, :ws_id)"
            ),
            {
                "uid": user.id,
                "child_gid": child_group_id,
                "parent_gid": parent_group_id,
                "ws_id": ws_id,
            },
        )
    else:
        await api_env.seed.execute(
            text(
                "INSERT INTO principal_group_edges (member_id, group_id, workspace_id) "
                "VALUES (:uid, :parent_gid, :ws_id)"
            ),
            {"uid": user.id, "parent_gid": parent_group_id, "ws_id": ws_id},
        )

    # Admin role granted ONLY to parent_group_id (never directly to user.id)
    await api_env.seed.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws_id, :gid, :role, :scope_type, :proj_id)"
        ),
        {
            "ws_id": ws_id,
            "gid": parent_group_id,
            "role": admin_role,
            "scope_type": scope_type,
            "proj_id": project_id,
        },
    )
    # Enroll and confirm 1 TOTP factor
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {"p_id": user.id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
    )
    pending = (
        (
            await api_env.seed.execute(
                text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"), {"p_id": user.id}
            )
        )
        .mappings()
        .first()
    )
    assert pending is not None
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_confirm(:fid, 100)"), {"fid": pending["id"]}
    )
    await api_env.seed.commit()

    expected_groups = (
        (parent_group_id, child_group_id) if child_group_id is not None else (parent_group_id,)
    )
    await _assert_non_bypass_kanban_app_rls(pg_worker_db, ws_id, user.id, expected_groups)

    client = as_principal(user, aal_level=2)

    # 1. Sole factor (TOTP) cannot be deleted by group-granted admin -> 409 LAST_FACTOR
    totp_res = await client.delete("/api/v1/auth/mfa/totp")
    assert totp_res.status_code == 409
    assert totp_res.json()["code"] == "LAST_FACTOR"

    # 2. Add a WebAuthn credential; now deleting TOTP succeeds, leaving 1 WebAuthn credential
    await api_env.seed.execute(
        text(
            "INSERT INTO webauthn_credentials "
            "(id, principal_id, credential_id, public_key, sign_count) "
            "VALUES (:id, :p_id, :cred_id, :pub_key, 0)"
        ),
        {
            "id": cred_pk_id,
            "p_id": user.id,
            "cred_id": uuid.uuid4().bytes,
            "pub_key": b"\xa5\x01\x02",
        },
    )
    await api_env.seed.commit()

    del_totp_res = await client.delete("/api/v1/auth/mfa/totp")
    assert del_totp_res.status_code == 200
    assert del_totp_res.json() == {"revoked": True}

    # 3. Sole remaining factor (WebAuthn) cannot be deleted by group-granted admin -> 409
    cred_res = await client.delete(f"/api/v1/auth/webauthn/credentials/{cred_pk_id}")
    assert cred_res.status_code == 409
    assert cred_res.json()["code"] == "LAST_FACTOR"

    # 4. Downgrade group role to non-admin -> deleting credential now succeeds
    await api_env.seed.execute(
        text("UPDATE role_bindings SET role = :role WHERE principal_id = :gid"),
        {"role": downgraded_role, "gid": parent_group_id},
    )
    await api_env.seed.commit()

    del_cred_res = await client.delete(f"/api/v1/auth/webauthn/credentials/{cred_pk_id}")
    assert del_cred_res.status_code == 200
    assert del_cred_res.json() == {"deleted": True}
