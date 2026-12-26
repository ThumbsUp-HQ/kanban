# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""API authorization, validation, and audit tests for system-settings & diagnostics (KAN-863)."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from kanban.api.deps import PrincipalContext
from kanban.auth.origin_policy import reset_origin_policy_cache
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, generate_csrf_token
from kanban.security.lemmas.primitives import Capability, CredentialBoundary
from kanban.settings import get_settings

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from httpx import AsyncClient

    from kanban.tests.api.conftest import ApiEnv, SeededUser


@pytest.fixture(autouse=True)
def _reset_cache_between_tests() -> Iterator[None]:
    reset_origin_policy_cache()
    yield
    reset_origin_policy_cache()


async def _enroll_totp_and_elevate(  # noqa: PLR0913  # Test helper kwargs
    api_env: ApiEnv,
    user: SeededUser,
    *,
    session_id: uuid.UUID | None = None,
    is_mcp_credential: bool = False,
    credential_boundary: CredentialBoundary | None = None,
    token_scopes: tuple[str, ...] = ("session",),
    token_kind: str | None = None,
    aal_level: int = 2,
) -> None:
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user.id},
    )
    p_row = res.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )

    if session_id is not None:
        await api_env.seed.execute(
            text(
                "INSERT INTO sessions ("
                "  id, token_sha256, principal_id, workspace_id, aal_level, "
                "  aal2_verified_at, aal2_last_active_at, last_seen_at, "
                "  idle_expires_at, absolute_expires_at"
                ") VALUES ("
                "  :id, :tok, :p_id, :ws_id, :aal, "
                "  :v_at, :v_at, :now, :idle_exp, :abs_exp"
                ") ON CONFLICT (id) DO NOTHING"
            ),
            {
                "id": session_id,
                "tok": secrets.token_bytes(32),
                "p_id": user.id,
                "ws_id": user.workspace_id,
                "aal": aal_level,
                "v_at": datetime.now(UTC) if aal_level == 2 else None,
                "now": datetime.now(UTC),
                "idle_exp": datetime.now(UTC) + timedelta(hours=1),
                "abs_exp": datetime.now(UTC) + timedelta(days=1),
            },
        )
    await api_env.seed.commit()

    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=token_scopes,
        aal_level=aal_level,
        session_id=session_id,
        aal2_verified_at=datetime.now(UTC) if aal_level == 2 else None,
        is_server_admin=True,
        is_mcp_credential=is_mcp_credential,
        credential_boundary=credential_boundary,
        token_kind=token_kind,
    )
    if session_id is not None:
        csrf = generate_csrf_token(session_id, b"\x00" * 32)
        api_env.client.cookies.delete(CSRF_COOKIE_NAME)
        api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf)
        api_env.client.headers[CSRF_HEADER_NAME] = csrf


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_system_settings_rbac_interactive_session_and_validation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., AsyncClient],
) -> None:
    """Verify RBAC, non-interactive MCP/API key rejection, URL validation, and audit logging."""
    server_admin = await make_user("ss_srv_admin", workspace_role="SERVER_ADMIN")
    ws_admin = await make_user("ss_ws_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("ss_member", workspace_role="WORKSPACE_MEMBER")

    try:
        # 1. Non-server admins denied on GET/PATCH /api/v1/admin/system-settings
        for non_srv in (ws_admin, member):
            client = as_principal(non_srv)
            assert (await client.get("/api/v1/admin/system-settings")).status_code == 403
            assert (
                await client.patch(
                    "/api/v1/admin/system-settings",
                    json={"webauthn_multi_origin_policy": "allow"},
                )
            ).status_code == 403

        # 2. WORKSPACE_ADMIN with AAL2 CAN read /api/v1/admin/diagnostics including origin_policy
        ws_admin_sess_id = uuid.uuid4()
        await _enroll_totp_and_elevate(api_env, ws_admin, session_id=ws_admin_sess_id)
        api_env.resolver.principal = PrincipalContext(
            principal_id=ws_admin.id,
            workspace_id=ws_admin.workspace_id,
            token_scopes=("session",),
            aal_level=2,
            session_id=ws_admin_sess_id,
            aal2_verified_at=datetime.now(UTC),
            is_server_admin=False,
        )
        diag_ws_res = await api_env.client.get("/api/v1/admin/diagnostics")
        assert diag_ws_res.status_code == 200
        diag_body = diag_ws_res.json()
        assert "origin_policy" in diag_body
        assert diag_body["origin_policy"]["policy"] in ("allow", "deny")

        # 3. SERVER_ADMIN at AAL1 is denied on system-settings
        await _enroll_totp_and_elevate(api_env, server_admin, session_id=uuid.uuid4(), aal_level=1)
        assert (await api_env.client.get("/api/v1/admin/system-settings")).status_code == 403

        # 4. Non-interactive MCP key, OAuth token, and session_id=None rejected on PATCH
        mcp_boundary = CredentialBoundary(
            surface="admin",
            capability_mask=int(Capability.ALL),
            has_aal2_provenance=True,
        )
        await _enroll_totp_and_elevate(
            api_env,
            server_admin,
            session_id=uuid.uuid4(),
            is_mcp_credential=True,
            credential_boundary=mcp_boundary,
            token_scopes=("admin:write",),
        )
        mcp_patch = await api_env.client.patch(
            "/api/v1/admin/system-settings",
            json={
                "webauthn_multi_origin_policy": "allow",
                "extra_public_origins": ["https://evil.example"],
            },
        )
        assert mcp_patch.status_code == 403

        await _enroll_totp_and_elevate(
            api_env,
            server_admin,
            session_id=None,
            token_scopes=("session",),
        )
        from kanban.auth.sessions.csrf import PRE_SESSION_ID  # noqa: PLC0415

        pre_csrf = generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)
        api_env.client.cookies.delete(CSRF_COOKIE_NAME)
        api_env.client.cookies.set(CSRF_COOKIE_NAME, pre_csrf)
        api_env.client.headers[CSRF_HEADER_NAME] = pre_csrf
        no_sess_patch = await api_env.client.patch(
            "/api/v1/admin/system-settings",
            json={"webauthn_multi_origin_policy": "allow"},
        )
        assert no_sess_patch.status_code == 403

        await _enroll_totp_and_elevate(
            api_env,
            server_admin,
            session_id=uuid.uuid4(),
            token_kind="oauth",  # noqa: S106
            token_scopes=("session",),
        )
        oauth_patch = await api_env.client.patch(
            "/api/v1/admin/system-settings",
            json={"webauthn_multi_origin_policy": "allow"},
        )
        assert oauth_patch.status_code == 403

        # 5. Interactive browser AAL2 SERVER_ADMIN succeeds with strict validation & persistence
        await _assert_validation_and_persistence(api_env, server_admin)
    finally:
        await api_env.seed.rollback()
        get_settings().enable_issue_export = True
        get_settings().enable_issue_import = True


async def _assert_validation_and_persistence(api_env: ApiEnv, server_admin: SeededUser) -> None:
    """Verify strict origin validation (422) and DB persistence + audit ledger."""
    await _enroll_totp_and_elevate(api_env, server_admin, session_id=uuid.uuid4())
    bad_origins = [
        "https://192.168.1.101",
        "https://[::1]",
        "https://*.adamoutler.com",
        "https://kanban.adamoutler.com/subpath",
        "https://user:pass@kanban.adamoutler.com",
        "http://kanban.adamoutler.com",
        "",
    ]
    for bad in bad_origins:
        bad_res = await api_env.client.patch(
            "/api/v1/admin/system-settings",
            json={"extra_public_origins": [bad]},
        )
        assert bad_res.status_code == 422, f"Expected 422 for {bad!r}, got {bad_res.status_code}"

    # IDN normalization + valid origin succeeds & updates diagnostics + activity ledger
    ok_patch = await api_env.client.patch(
        "/api/v1/admin/system-settings",
        json={
            "webauthn_multi_origin_policy": "allow",
            "extra_public_origins": ["https://kanban.adamoutler.com", "https://BÜCHER.example"],
        },
    )
    assert ok_patch.status_code == 200
    ok_json = ok_patch.json()
    assert ok_json["webauthn_multi_origin_policy"] == "allow"
    assert ok_json["extra_public_origins"] == [
        "https://kanban.adamoutler.com",
        "https://xn--bcher-kva.example",
    ]
    assert ok_json["persisted"] is True
    derived_map = {d["origin"]: d for d in ok_json["derived_origins"]}
    assert derived_map["https://kanban.adamoutler.com"]["rp_id"] == "kanban.adamoutler.com"
    assert derived_map["https://kanban.adamoutler.com"]["active"] is True
    assert derived_map["https://xn--bcher-kva.example"]["rp_id"] == "xn--bcher-kva.example"

    # Verify persisted in DB across cache reset
    reset_origin_policy_cache()
    reloaded = await api_env.client.get("/api/v1/admin/system-settings")
    assert reloaded.status_code == 200
    assert reloaded.json()["webauthn_multi_origin_policy"] == "allow"
    assert reloaded.json()["extra_public_origins"] == [
        "https://kanban.adamoutler.com",
        "https://xn--bcher-kva.example",
    ]

    # Verify immutable audit ledger event recorded
    audit_row = (
        await api_env.seed.execute(
            text(
                "SELECT event_type FROM activity_records "
                "WHERE workspace_id = :ws_id AND event_type = 'SYSTEM_SETTINGS_UPDATED' "
                "LIMIT 1"
            ),
            {"ws_id": server_admin.workspace_id},
        )
    ).first()
    assert audit_row is not None
