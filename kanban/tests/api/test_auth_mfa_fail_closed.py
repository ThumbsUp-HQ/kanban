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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.requests import Request

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.v1 import auth_mfa, auth_webauthn
from kanban.auth.setup import SETUP_TOKEN_REGEX, generate_setup_token
from kanban.security.boundary import CredentialBoundary
from kanban.security.keys import KeyMaterial, KeyMaterialError
from kanban.tests.security.helpers import (
    add_group_member,
    add_role_binding,
    create_group,
    create_project,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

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


async def _seed_group_role_hierarchy(  # noqa: PLR0913
    seed: AsyncSession,
    *,
    ws_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    scope_type: str,
    project_id: uuid.UUID | None,
    nested_group: bool,
) -> tuple[uuid.UUID, uuid.UUID | None]:
    """Create direct or 2-level nested group membership and bind a role to the parent group."""
    parent_group_id = await create_group(seed, ws_id, f"Parent {role} Group")
    child_group_id: uuid.UUID | None = None
    if nested_group:
        child_group_id = await create_group(seed, ws_id, f"Child {role} Group")
        await add_group_member(seed, ws_id, child_group_id, user_id)
        await add_group_member(seed, ws_id, parent_group_id, child_group_id)
    else:
        await add_group_member(seed, ws_id, parent_group_id, user_id)

    await add_role_binding(
        seed,
        ws_id,
        parent_group_id,
        role=role,
        scope_type=scope_type,
        project_id=project_id,
    )
    await rebuild_era(seed, ws_id)
    return parent_group_id, child_group_id


async def _enroll_confirmed_totp(seed: AsyncSession, user_id: uuid.UUID) -> None:
    """Enroll and confirm one synthetic TOTP factor for a user principal."""
    await seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {"p_id": user_id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
    )
    pending = (
        (
            await seed.execute(
                text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
                {"p_id": user_id},
            )
        )
        .mappings()
        .first()
    )
    assert pending is not None
    await seed.execute(text("SELECT kb_auth.totp_confirm(:fid, 100)"), {"fid": pending["id"]})


@pytest.mark.committed_db
@pytest.mark.parametrize(
    "case",
    [
        ("WORKSPACE_ADMIN", "workspace", "WORKSPACE_MEMBER", False),
        ("PROJECT_ADMIN", "project", "MEMBER", True),
        ("SERVER_ADMIN", "server", "WORKSPACE_MEMBER", True),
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

    user = await make_user(f"grp_{admin_role.lower()}_{'nested' if nested_group else 'direct'}")
    ws_id = user.workspace_id
    project_id = await make_project("GRPMFA", created_by=user) if scope_type == "project" else None
    cred_pk_id = uuid.uuid4()

    parent_group_id, child_group_id = await _seed_group_role_hierarchy(
        api_env.seed,
        ws_id=ws_id,
        user_id=user.id,
        role=admin_role,
        scope_type=scope_type,
        project_id=project_id,
        nested_group=nested_group,
    )
    await _enroll_confirmed_totp(api_env.seed, user.id)
    await api_env.seed.commit()

    expected_groups = (
        (parent_group_id, child_group_id) if child_group_id is not None else (parent_group_id,)
    )
    await _assert_non_bypass_kanban_app_rls(pg_worker_db, ws_id, user.id, expected_groups)

    client = as_principal(user, aal_level=2)
    assert api_env.resolver.principal is not None
    assert api_env.resolver.principal.is_server_admin is False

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
    new_scope = "workspace" if downgraded_role == "WORKSPACE_MEMBER" else scope_type
    new_proj = project_id if downgraded_role == "MEMBER" else None
    await api_env.seed.execute(
        text(
            "UPDATE role_bindings "
            "SET role = :role, scope_type = :scope_type, project_id = :proj_id "
            "WHERE principal_id = :gid"
        ),
        {
            "role": downgraded_role,
            "scope_type": new_scope,
            "proj_id": new_proj,
            "gid": parent_group_id,
        },
    )
    await api_env.seed.commit()

    del_cred_res = await client.delete(f"/api/v1/auth/webauthn/credentials/{cred_pk_id}")
    assert del_cred_res.status_code == 200
    assert del_cred_res.json() == {"deleted": True}


@pytest.mark.committed_db
@pytest.mark.parametrize(
    "case",
    [
        ("WORKSPACE_ADMIN", "workspace", False),
        ("PROJECT_ADMIN", "project", True),
        ("SERVER_ADMIN", "server", True),
    ],
)
async def test_group_granted_admin_require_admin_aal2_matrix(  # noqa: PLR0913, PLR0917
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    case: tuple[str, str, bool],
) -> None:
    """Group-granted admins enforce MFA_ENROLLMENT_REQUIRED, AAL2_REQUIRED, and pass at AAL2."""
    admin_role, scope_type, nested_group = case
    owner = await make_user(f"owner_{admin_role.lower()}")
    user = await make_user(f"aal2_{admin_role.lower()}_{'nested' if nested_group else 'direct'}")
    ws_id = user.workspace_id
    proj_id = await make_project(f"AAL2{admin_role[:4]}", created_by=owner)

    parent_group_id, child_group_id = await _seed_group_role_hierarchy(
        api_env.seed,
        ws_id=ws_id,
        user_id=user.id,
        role=admin_role,
        scope_type=scope_type,
        project_id=proj_id if scope_type == "project" else None,
        nested_group=nested_group,
    )
    await api_env.seed.commit()

    expected_groups = (
        (parent_group_id, child_group_id) if child_group_id is not None else (parent_group_id,)
    )
    await _assert_non_bypass_kanban_app_rls(pg_worker_db, ws_id, user.id, expected_groups)

    # 1. No enrolled MFA factor -> 403 MFA_ENROLLMENT_REQUIRED
    client = as_principal(user, aal_level=1)
    assert api_env.resolver.principal is not None
    assert api_env.resolver.principal.is_server_admin is False

    res_no_mfa = await client.get(f"/api/v1/admin/projects/{proj_id}/blueprint")
    assert res_no_mfa.status_code == 403
    assert res_no_mfa.json()["code"] == "MFA_ENROLLMENT_REQUIRED"

    # 2. Enrolled factor but AAL1 session -> 403 AAL2_REQUIRED
    await _enroll_confirmed_totp(api_env.seed, user.id)
    await api_env.seed.commit()

    res_aal1 = await client.get(f"/api/v1/admin/projects/{proj_id}/blueprint")
    assert res_aal1.status_code == 403
    assert res_aal1.json()["code"] == "AAL2_REQUIRED"

    # 3. Fresh AAL2 session -> 200 OK
    client = as_principal(user, aal_level=2)
    res_aal2 = await client.get(f"/api/v1/admin/projects/{proj_id}/blueprint")
    assert res_aal2.status_code == 200
    assert res_aal2.json()["identifier"] == f"AAL2{admin_role[:4]}"


@pytest.mark.committed_db
async def test_regular_group_member_receives_forbidden_from_require_admin_aal2(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Non-admin member of a regular group receives 403 FORBIDDEN even at fresh AAL2."""
    owner = await make_user("reg_owner")
    member = await make_user("reg_grp_member")
    ws_id = member.workspace_id
    proj_id = await make_project("REGGRP", created_by=owner)

    parent_group_id, child_group_id = await _seed_group_role_hierarchy(
        api_env.seed,
        ws_id=ws_id,
        user_id=member.id,
        role="WORKSPACE_MEMBER",
        scope_type="workspace",
        project_id=None,
        nested_group=True,
    )
    await _enroll_confirmed_totp(api_env.seed, member.id)
    await api_env.seed.commit()

    assert child_group_id is not None
    await _assert_non_bypass_kanban_app_rls(
        pg_worker_db, ws_id, member.id, (parent_group_id, child_group_id)
    )

    client = as_principal(member, aal_level=2)
    res = await client.get(f"/api/v1/admin/projects/{proj_id}/blueprint")
    assert res.status_code == 403
    assert res.json()["code"] == "FORBIDDEN"


def _build_kanban_app_engine(pg_worker_db: AsyncEngine) -> AsyncEngine:
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    return create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )


async def _insert_webauthn_credential(seed: AsyncSession, user_id: uuid.UUID) -> uuid.UUID:
    cred_pk_id = uuid.uuid4()
    await seed.execute(
        text(
            "INSERT INTO webauthn_credentials "
            "(id, principal_id, credential_id, public_key, sign_count) "
            "VALUES (:id, :p_id, :cred_id, :pub_key, 0)"
        ),
        {
            "id": cred_pk_id,
            "p_id": user_id,
            "cred_id": uuid.uuid4().bytes,
            "pub_key": b"\xa5\x01\x02",
        },
    )
    return cred_pk_id


@pytest.mark.committed_db
async def test_nested_group_server_admin_cross_workspace_last_factor_and_aal2(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nested-group SERVER_ADMIN with is_server_admin=False is enforced outside home workspace."""
    _clear_key_env(monkeypatch)
    for k, v in (
        ("KANBAN_MASTER_KEK", _b64(b"k" * 32)),
        ("KANBAN_AUTH_PEPPER", _b64(b"p" * 32)),
        ("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32)),
        ("KANBAN_MASTER_KEK_KID", "test-kid-1"),
    ):
        monkeypatch.setenv(k, v)

    user = await make_user("nested_sa_cross_ws")
    home_ws_id = user.workspace_id
    parent_group_id, child_group_id = await _seed_group_role_hierarchy(
        api_env.seed,
        ws_id=home_ws_id,
        user_id=user.id,
        role="SERVER_ADMIN",
        scope_type="server",
        project_id=None,
        nested_group=True,
    )
    await _enroll_confirmed_totp(api_env.seed, user.id)

    secondary_ws_id = await create_workspace(api_env.seed, name="Secondary WS")
    secondary_proj_id = await create_project(
        api_env.seed,
        secondary_ws_id,
        identifier="SECWS",
        name="Secondary WS Project",
        created_by_id=user.id,
    )
    await rebuild_era(api_env.seed, secondary_ws_id)
    await api_env.seed.commit()

    assert child_group_id is not None
    await _assert_non_bypass_kanban_app_rls(
        pg_worker_db, home_ws_id, user.id, (parent_group_id, child_group_id)
    )

    # role_bindings_select_rls hides home_ws_id bindings when active workspace is secondary_ws_id
    app_engine = _build_kanban_app_engine(pg_worker_db)
    try:
        app_factory = RLSSessionFactory(app_engine)
        ctx_secondary = RLSContext(principal_id=user.id, workspace_id=secondary_ws_id, aal_level=2)
        async with app_factory.session(ctx_secondary) as s:
            rb_row = (
                await s.execute(text("SELECT 1 FROM role_bindings LIMIT 1"))
            ).scalar_one_or_none()
            assert rb_row is None
            has_sa = (
                await s.execute(text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"))
            ).scalar_one()
            assert has_sa is True
    finally:
        await app_engine.dispose()

    secondary_user = type(user)(id=user.id, workspace_id=secondary_ws_id, handle=user.handle)
    client = as_principal(secondary_user, aal_level=1)
    assert api_env.resolver.principal is not None
    assert api_env.resolver.principal.is_server_admin is False

    res_aal1 = await client.get(f"/api/v1/admin/projects/{secondary_proj_id}/blueprint")
    assert res_aal1.status_code == 403
    assert res_aal1.json()["code"] == "AAL2_REQUIRED"

    client = as_principal(secondary_user, aal_level=2)
    res_aal2 = await client.get(f"/api/v1/admin/projects/{secondary_proj_id}/blueprint")
    assert res_aal2.status_code == 200
    assert res_aal2.json()["identifier"] == "SECWS"

    # Sole TOTP delete blocked by LAST_FACTOR even when active workspace is secondary_ws_id
    totp_del = await client.delete("/api/v1/auth/mfa/totp")
    assert totp_del.status_code == 409
    assert totp_del.json()["code"] == "LAST_FACTOR"

    cred_pk_id = await _insert_webauthn_credential(api_env.seed, user.id)
    await api_env.seed.commit()

    assert (await client.delete("/api/v1/auth/mfa/totp")).status_code == 200
    cred_del = await client.delete(f"/api/v1/auth/webauthn/credentials/{cred_pk_id}")
    assert cred_del.status_code == 409
    assert cred_del.json()["code"] == "LAST_FACTOR"


async def _assert_has_admin_false(
    app_factory: RLSSessionFactory,
    ctx: RLSContext,
    principal: PrincipalContext,
) -> None:
    async with app_factory.session(ctx) as s:
        assert await auth_mfa._has_admin_role_binding(s, principal) is False  # noqa: SLF001


@pytest.mark.committed_db
async def test_group_admin_fail_closed_liveness_scope_and_credential_boundary(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Disabled users, inactive ancestor groups, bad scope_type, and mismatched boundaries fail."""
    owner = await make_user("liveness_owner")
    user = await make_user("liveness_grp_admin")
    ws_id = user.workspace_id
    proj_id = await make_project("LIVEADM", created_by=owner)
    other_ws_id = await create_workspace(api_env.seed, name="Unrelated Boundary WS")

    parent_group_id, child_group_id = await _seed_group_role_hierarchy(
        api_env.seed,
        ws_id=ws_id,
        user_id=user.id,
        role="WORKSPACE_ADMIN",
        scope_type="workspace",
        project_id=None,
        nested_group=True,
    )
    await _enroll_confirmed_totp(api_env.seed, user.id)
    await api_env.seed.commit()

    assert child_group_id is not None
    await _assert_non_bypass_kanban_app_rls(
        pg_worker_db, ws_id, user.id, (parent_group_id, child_group_id)
    )

    # 1. Wrong scope_type for SERVER_ADMIN is rejected by DB CHECK constraint
    bad_group_id = await create_group(api_env.seed, ws_id, "Invalid Scope Group")
    with pytest.raises(IntegrityError):
        await add_role_binding(
            api_env.seed,
            ws_id,
            bad_group_id,
            role="SERVER_ADMIN",
            scope_type="workspace",
            project_id=None,
        )
    await api_env.seed.rollback()

    # 2. CredentialBoundary workspace mismatch -> 403 CREDENTIAL_SCOPE_VIOLATION + DB fail closed
    mismatched_boundary = CredentialBoundary(
        scope_tier="workspace",
        surface="admin",
        workspace_allowlist=frozenset({other_ws_id}),
        has_aal2_provenance=True,
    )
    client = as_principal(user, scopes=("admin",), aal_level=2)
    mismatched_principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=ws_id,
        token_scopes=("admin",),
        aal_level=2,
        credential_boundary=mismatched_boundary,
    )
    api_env.resolver.principal = mismatched_principal
    res_mismatch = await client.get(f"/api/v1/admin/projects/{proj_id}/blueprint")
    assert res_mismatch.status_code == 403
    assert res_mismatch.json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"

    app_engine = _build_kanban_app_engine(pg_worker_db)
    try:
        app_factory = RLSSessionFactory(app_engine)
        ctx_mismatch = RLSContext(
            principal_id=user.id,
            workspace_id=ws_id,
            aal_level=2,
            credential_boundary=mismatched_boundary,
        )
        await _assert_has_admin_false(app_factory, ctx_mismatch, mismatched_principal)

        # 3. Inactive ancestor group -> 403 FORBIDDEN + _has_admin_role_binding False
        await api_env.seed.execute(
            text("UPDATE principals SET status = 'DISABLED' WHERE id = :gid"),
            {"gid": parent_group_id},
        )
        await api_env.seed.commit()

        client = as_principal(user, aal_level=2)
        assert api_env.resolver.principal is not None
        res_inactive_grp = await client.get(f"/api/v1/admin/projects/{proj_id}/blueprint")
        assert res_inactive_grp.status_code == 403
        assert res_inactive_grp.json()["code"] == "FORBIDDEN"

        ctx_active = RLSContext(principal_id=user.id, workspace_id=ws_id, aal_level=2)
        await _assert_has_admin_false(app_factory, ctx_active, api_env.resolver.principal)

        # 4. Reactivate group, add direct binding, then disable user -> 403 FORBIDDEN + False
        await api_env.seed.execute(
            text("UPDATE principals SET status = 'ACTIVE' WHERE id = :gid"),
            {"gid": parent_group_id},
        )
        await add_role_binding(
            api_env.seed, ws_id, user.id, role="WORKSPACE_ADMIN", scope_type="workspace"
        )
        await api_env.seed.execute(
            text("UPDATE principals SET status = 'DISABLED' WHERE id = :uid"),
            {"uid": user.id},
        )
        await api_env.seed.commit()

        res_disabled_user = await client.get(f"/api/v1/admin/projects/{proj_id}/blueprint")
        assert res_disabled_user.status_code == 403
        assert res_disabled_user.json()["code"] == "FORBIDDEN"
        await _assert_has_admin_false(app_factory, ctx_active, api_env.resolver.principal)
    finally:
        await app_engine.dispose()
