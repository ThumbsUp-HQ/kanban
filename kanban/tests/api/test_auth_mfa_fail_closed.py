# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Fail-closed key custody, group-admin LAST_FACTOR, and setup regex tests (KAN-914)."""

from __future__ import annotations

import base64
import uuid
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from starlette.requests import Request

from database.session import RLSContext, RLSSessionFactory
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1 import auth_mfa, auth_webauthn
from kanban.auth.setup import SETUP_TOKEN_REGEX, generate_setup_token
from kanban.security.envelope import StaticKekProvider
from kanban.security.keys import KeyMaterial, KeyMaterialError
from kanban.settings import Settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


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


@pytest.mark.asyncio
async def test_group_granted_admin_enforces_last_factor_on_totp_and_webauthn_delete(
    pg_worker_db: AsyncEngine,
) -> None:
    """Group-granted admins must hit 409 LAST_FACTOR on delete_totp and delete_credential."""
    factory = RLSSessionFactory(pg_worker_db)
    app = FastAPI()
    app.state.session_factory = factory
    app.state.kek_provider = StaticKekProvider({"kek-v1": b"a" * 32}, current="kek-v1")
    app.state.settings = Settings(
        deployment_mode="standalone",
        public_origin="http://localhost:8080",
        webauthn_rp_id="localhost",
        webauthn_rp_name="👍kanban",
    )
    req = Request({"type": "http", "app": app})

    ws_id = uuid.uuid4()
    user_id = uuid.uuid4()
    group_id = uuid.uuid4()
    cred_pk_id = uuid.uuid4()

    ctx = RLSContext(principal_id=user_id, workspace_id=ws_id, aal_level=2)
    async with factory.session(ctx) as s:
        await s.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
            {"id": ws_id, "slug": f"ws-{ws_id.hex[:8]}", "name": "Group Admin MFA WS"},
        )
        await s.execute(
            text(
                "INSERT INTO principals (id, workspace_id, principal_type, display_name, status) "
                "VALUES (:id, :ws_id, 'USER', 'Group Admin User', 'ACTIVE')"
            ),
            {"id": user_id, "ws_id": ws_id},
        )
        await s.execute(
            text(
                "INSERT INTO principals (id, workspace_id, principal_type, display_name, status) "
                "VALUES (:id, :ws_id, 'GROUP', 'Workspace Admins', 'ACTIVE')"
            ),
            {"id": group_id, "ws_id": ws_id},
        )
        await s.execute(
            text(
                "INSERT INTO groups (id, principal_type, workspace_id, name) "
                "VALUES (:id, 'GROUP', :ws_id, 'Workspace Admins')"
            ),
            {"id": group_id, "ws_id": ws_id},
        )
        await s.execute(
            text(
                "INSERT INTO principal_group_edges (member_id, group_id, workspace_id) "
                "VALUES (:uid, :gid, :ws_id)"
            ),
            {"uid": user_id, "gid": group_id, "ws_id": ws_id},
        )
        # Admin role granted ONLY to the group, not directly to user_id
        await s.execute(
            text(
                "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) "
                "VALUES (:ws_id, :gid, 'WORKSPACE_ADMIN', 'workspace')"
            ),
            {"ws_id": ws_id, "gid": group_id},
        )
        # Enroll and confirm 1 TOTP factor
        await s.execute(
            text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
            {"p_id": user_id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
        )
        pending = (
            await s.execute(
                text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"), {"p_id": user_id}
            )
        ).mappings().first()
        assert pending is not None
        await s.execute(text("SELECT kb_auth.totp_confirm(:fid, 100)"), {"fid": pending["id"]})

    principal = PrincipalContext(
        principal_id=user_id,
        workspace_id=ws_id,
        aal_level=2,
        session_id=uuid.uuid4(),
        is_server_admin=False,
    )

    # 1. Sole factor (TOTP) cannot be deleted by group-granted WORKSPACE_ADMIN -> 409 LAST_FACTOR
    with pytest.raises(ProblemException) as totp_exc:
        await auth_mfa.delete_totp(req, principal)
    assert totp_exc.value.status == 409
    assert totp_exc.value.code == "LAST_FACTOR"

    # 2. Add a WebAuthn credential; now delete_totp succeeds, leaving 1 WebAuthn credential
    async with factory.session(ctx) as s:
        await s.execute(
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

    del_totp_res = await auth_mfa.delete_totp(req, principal)
    assert del_totp_res.status_code == 200

    # 3. Sole remaining factor (WebAuthn) cannot be deleted by group-granted admin -> 409
    with pytest.raises(ProblemException) as cred_exc:
        await auth_webauthn.delete_credential(cred_pk_id, req, principal)
    assert cred_exc.value.status == 409
    assert cred_exc.value.code == "LAST_FACTOR"

    # 4. Downgrade group role to WORKSPACE_MEMBER -> delete_credential now succeeds
    async with factory.session(ctx) as s:
        await s.execute(
            text("UPDATE role_bindings SET role = 'WORKSPACE_MEMBER' WHERE principal_id = :gid"),
            {"gid": group_id},
        )

    del_cred_res = await auth_webauthn.delete_credential(cred_pk_id, req, principal)
    assert del_cred_res.status_code == 200
