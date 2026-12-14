# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-PUBSHR-005 (KAN-813).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): verified AAL2 admins can create,
   list, get, update, rotate, and revoke public shares with unchanged DTO shapes,
   while anonymous /api/v1/public/shares/{token} viewing stays intact and EVERY
   admin_router response carries Cache-Control: no-store, max-age=0 and Pragma: no-cache.
2. Exploit / Bypass Closure (SEC-PUBSHR-005 Negative Security Invariant): compromised AAL1
   PROJECT_ADMIN / WORKSPACE_ADMIN / SERVER_ADMIN, stale AAL2 (missing/expired timestamp or
   expired/revoked DB session), un-enrolled AAL2, mfa_pending=True, and non-admin-AAL2
   headless credentials NEVER receive unsealed live bearer tokens (share_url=None,
   share_path=None, zero shr_ substring in response, unseal never invoked) on GET
   list/get; AND all admin_router error responses (401/403/404/409/422) carry no-store.
3. Environment & Mode Compatibility Parity: headless kb_adm_* AAL2 key, interactive
   sliding AAL2 DB session, revoked shares always returning None, and ProblemException
   header merging on AdminPublicShareRoute.
4. Resource, Concurrency & Boundary Limits: CRYP-04 AAD verification, SAVEPOINT-isolated
   kanban_app RLS cross-workspace isolation, and concurrent AAL1 vs AAL2 read isolation.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from sqlalchemy import select, text

from database.models import ProjectPublicShare
from database.session import RLSContext, RLSSessionFactory
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.api.v1 import public_shares as public_shares_mod
from kanban.auth.mfa.policy import ADMIN_AAL2_MAX_AGE_SECONDS
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.auth.sessions.service import SessionService
from kanban.security.boundary import CredentialBoundary
from kanban.security.envelope import (
    EnvelopeDecryptError,
    SealedSecret,
    StaticKekProvider,
    open_bound,
)
from kanban.services import public_share_service as svc
from kanban.services.public_share_service import (
    build_public_share_aad,
    generate_public_share_token,
    seal_public_share_token,
    unseal_public_share_token,
)
from kanban.tests.security.helpers import add_role_binding, create_user, create_workspace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Seed a confirmed TOTP factor so AAL2 verification accepts the user."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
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
    row = res.mappings().first()
    if row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": row["id"]},
        )
    await api_env.seed.commit()


def _assert_admin_no_store_headers(resp: httpx.Response) -> None:
    """Assert mandatory non-caching headers on admin_router responses."""
    assert resp.headers.get("cache-control") == "no-store, max-age=0"
    assert resp.headers.get("pragma") == "no-cache"


def _set_principal(  # noqa: PLR0913
    api_env: ApiEnv,
    user: SeededUser,
    *,
    aal_level: int = 2,
    session_id: uuid.UUID | None = None,
    aal2_verified_at: datetime | None = None,
    aal2_last_active_at: datetime | None = None,
    aal2_expires_at: datetime | None = None,
    mfa_pending: bool = False,
    is_mcp_credential: bool = False,
    credential_boundary: CredentialBoundary | None = None,
    scopes: tuple[str, ...] = ("session",),
) -> httpx.AsyncClient:
    """Configure MutableResolver and CSRF headers for explicit AAL2/session test cases."""
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=scopes,
        aal_level=aal_level,
        session_id=session_id,
        aal2_verified_at=aal2_verified_at,
        aal2_last_active_at=aal2_last_active_at,
        aal2_expires_at=aal2_expires_at,
        mfa_pending=mfa_pending,
        is_mcp_credential=is_mcp_credential,
        credential_boundary=credential_boundary,
    )
    csrf_tok = generate_csrf_token(session_id or PRE_SESSION_ID, b"\x00" * 32)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf_tok
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
    return api_env.client


async def _create_db_session(
    session: AsyncSession,
    user: SeededUser,
    *,
    aal_level: int = 2,
) -> uuid.UUID:
    """Create a real PostgreSQL session row via SessionService."""
    session_svc = SessionService(session_hmac_key=b"\x00" * 32)
    issued = await session_svc.create_after_login(
        session,
        principal_id=user.id,
        workspace_id=user.workspace_id,
        auth_card_id=None,
        aal_level=aal_level,
    )
    await session.commit()
    return issued.session_id


def _create_payload(name: str = "Partner Portal") -> dict[str, Any]:
    return {
        "name": name,
        "description": "Internal governance note",
        "shared_views": ["board", "list"],
        "default_view": "board",
        "metadata_policy": {
            "show_descriptions": True,
            "show_fields": True,
            "show_assignees": False,
            "show_comments": False,
            "show_reactions": False,
            "show_history": False,
            "show_attachments": False,
        },
        "acknowledged_public_exposure": True,
    }


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_pubshr_005_authorized_happy_path_and_no_store_headers(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Verified AAL2 admins retain full share lifecycle and every response has no-store."""
    ws_admin = await make_user("ps05_ws_admin", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("ps05_proj_admin")
    await _enroll_totp(api_env, ws_admin)
    await _enroll_totp(api_env, proj_admin)

    await make_project("PS05", created_by=ws_admin, roles={proj_admin: "PROJECT_ADMIN"})

    # 1. Create (AAL2 WORKSPACE_ADMIN)
    r_create = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/PS05/public-shares",
        json=_create_payload("External Board"),
    )
    assert r_create.status_code == 201, r_create.text
    _assert_admin_no_store_headers(r_create)
    created = r_create.json()
    share_id = created["id"]
    token_v1 = str(created["share_path"]).removeprefix("/share/")
    assert token_v1.startswith("shr_")
    assert created["share_url"].endswith(f"/share/{token_v1}")

    # 2. List & Get at verified AAL2 (both WORKSPACE_ADMIN and PROJECT_ADMIN)
    for caller_user in (ws_admin, proj_admin):
        r_list = await as_principal(caller_user, aal_level=2).get(
            "/api/v1/projects/PS05/public-shares"
        )
        assert r_list.status_code == 200
        _assert_admin_no_store_headers(r_list)
        assert r_list.json()["active_count"] == 1
        assert r_list.json()["items"][0]["share_url"] == created["share_url"]
        assert r_list.json()["items"][0]["share_path"] == created["share_path"]

        r_get = await as_principal(caller_user, aal_level=2).get(
            f"/api/v1/projects/PS05/public-shares/{share_id}"
        )
        assert r_get.status_code == 200
        _assert_admin_no_store_headers(r_get)
        assert r_get.json()["share_url"] == created["share_url"]
        assert r_get.json()["share_path"] == created["share_path"]

    # 3. Update & Rotate (AAL2 WORKSPACE_ADMIN)
    r_patch = await as_principal(ws_admin, aal_level=2).patch(
        f"/api/v1/projects/PS05/public-shares/{share_id}",
        json={"name": "External Board v2"},
    )
    assert r_patch.status_code == 200
    _assert_admin_no_store_headers(r_patch)
    assert r_patch.json()["share_url"] == created["share_url"]

    r_rot = await as_principal(ws_admin, aal_level=2).post(
        f"/api/v1/projects/PS05/public-shares/{share_id}/rotate"
    )
    assert r_rot.status_code == 200
    _assert_admin_no_store_headers(r_rot)
    token_v2 = str(r_rot.json()["share_path"]).removeprefix("/share/")
    assert token_v2 != token_v1

    # 4. Anonymous public share viewing works normally with rotated token
    api_env.resolver.principal = None
    r_pub = await api_env.client.get(f"/api/v1/public/shares/{token_v2}")
    assert r_pub.status_code == 200
    assert r_pub.json()["share_name"] == "External Board v2"

    # 5. Revoke & Revoke-All both carry no-store headers
    r_rev = await as_principal(proj_admin, aal_level=1).post(
        f"/api/v1/projects/PS05/public-shares/{share_id}/revoke"
    )
    assert r_rev.status_code == 200
    _assert_admin_no_store_headers(r_rev)
    assert r_rev.json()["is_revoked"] is True
    assert r_rev.json()["share_url"] is None

    r_rev_all = await as_principal(proj_admin, aal_level=1).post(
        "/api/v1/projects/PS05/public-shares/revoke-all"
    )
    assert r_rev_all.status_code == 200
    _assert_admin_no_store_headers(r_rev_all)
    assert r_rev_all.json()["revoked_count"] == 0


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-PUBSHR-005 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_pubshr_005_exploit_and_bypass_closure(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: AAL1, stale AAL2, un-enrolled MFA, and non-admin keys never unseal live tokens."""
    srv_admin = await make_user("ps05_neg_srv", workspace_role="SERVER_ADMIN")
    ws_admin = await make_user("ps05_neg_ws", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("ps05_neg_pa")
    no_mfa_pa = await make_user("ps05_neg_nomfa_pa")
    member = await make_user("ps05_neg_member")

    await _enroll_totp(api_env, srv_admin)
    await _enroll_totp(api_env, ws_admin)
    await _enroll_totp(api_env, proj_admin)
    # Intentionally do NOT enroll MFA for no_mfa_pa

    await make_project(
        "PS5N",
        created_by=ws_admin,
        roles={proj_admin: "PROJECT_ADMIN", no_mfa_pa: "PROJECT_ADMIN", member: "MEMBER"},
    )

    r_create = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/PS5N/public-shares",
        json=_create_payload("Sensitive Token Share"),
    )
    assert r_create.status_code == 201
    share_id = r_create.json()["id"]
    live_token = str(r_create.json()["share_path"]).removeprefix("/share/")

    # 2a. AAL1 callers (PROJECT_ADMIN, WORKSPACE_ADMIN, SERVER_ADMIN) NEVER unseal token
    #     and NEVER even call unseal_public_share_token
    with patch.object(
        svc,
        "unseal_public_share_token",
        side_effect=AssertionError("unseal_public_share_token MUST NOT be called at AAL1"),
    ):
        for aal1_user in (proj_admin, ws_admin, srv_admin):
            r_list = await as_principal(aal1_user, aal_level=1).get(
                "/api/v1/projects/PS5N/public-shares"
            )
            assert r_list.status_code == 200
            _assert_admin_no_store_headers(r_list)
            assert r_list.json()["active_count"] == 1
            item = r_list.json()["items"][0]
            assert item["name"] == "Sensitive Token Share"
            assert item["share_url"] is None
            assert item["share_path"] is None
            assert live_token not in r_list.text
            assert "shr_" not in r_list.text

            r_get = await as_principal(aal1_user, aal_level=1).get(
                f"/api/v1/projects/PS5N/public-shares/{share_id}"
            )
            assert r_get.status_code == 200
            _assert_admin_no_store_headers(r_get)
            assert r_get.json()["share_url"] is None
            assert r_get.json()["share_path"] is None
            assert live_token not in r_get.text
            assert "shr_" not in r_get.text

    # 2b. Stale AAL2 timestamps (missing/expired aal2_verified_at, expired aal2_expires_at)
    #     and un-enrolled MFA admin with forged aal_level=2 MUST fail closed
    now = datetime.now(UTC)
    stale_clients = [
        _set_principal(api_env, proj_admin, aal_level=2, aal2_verified_at=None),
        _set_principal(
            api_env,
            ws_admin,
            aal_level=2,
            aal2_verified_at=now - timedelta(seconds=ADMIN_AAL2_MAX_AGE_SECONDS + 5),
        ),
        _set_principal(
            api_env,
            ws_admin,
            aal_level=2,
            aal2_verified_at=now - timedelta(seconds=10),
            aal2_expires_at=now - timedelta(seconds=1),
        ),
        _set_principal(
            api_env,
            no_mfa_pa,
            aal_level=2,
            aal2_verified_at=now,
        ),
    ]
    for client in stale_clients:
        r_stale_list = await client.get("/api/v1/projects/PS5N/public-shares")
        assert r_stale_list.status_code == 200
        _assert_admin_no_store_headers(r_stale_list)
        assert r_stale_list.json()["items"][0]["share_url"] is None
        assert r_stale_list.json()["items"][0]["share_path"] is None
        assert live_token not in r_stale_list.text

        r_stale_get = await client.get(f"/api/v1/projects/PS5N/public-shares/{share_id}")
        assert r_stale_get.status_code == 200
        _assert_admin_no_store_headers(r_stale_get)
        assert r_stale_get.json()["share_url"] is None
        assert r_stale_get.json()["share_path"] is None
        assert live_token not in r_stale_get.text

    # 2c. Expired / revoked DB AAL2 session fails closed on GET (redacted) & POST/PATCH (403)
    sid = await _create_db_session(api_env.seed, ws_admin, aal_level=2)
    for sql_update in (
        "UPDATE sessions SET aal2_last_active_at = :old WHERE id = :sid",
        (
            "UPDATE sessions SET aal2_verified_at = :abs_old, "
            "aal2_last_active_at = :now WHERE id = :sid"
        ),
        "UPDATE sessions SET aal2_verified_at = NULL WHERE id = :sid",
        "UPDATE sessions SET revoked_at = :now WHERE id = :sid",
    ):
        await api_env.seed.execute(
            text(sql_update),
            {
                "sid": sid,
                "now": now,
                "old": now - timedelta(seconds=ADMIN_AAL2_MAX_AGE_SECONDS + 5),
                "abs_old": now - timedelta(seconds=14405),
            },
        )
        await api_env.seed.commit()

        db_stale = _set_principal(
            api_env,
            ws_admin,
            aal_level=2,
            session_id=sid,
            aal2_verified_at=now,
        )
        r_db_list = await db_stale.get("/api/v1/projects/PS5N/public-shares")
        assert r_db_list.status_code == 200
        _assert_admin_no_store_headers(r_db_list)
        assert r_db_list.json()["items"][0]["share_url"] is None
        assert live_token not in r_db_list.text

        r_db_rot = await db_stale.post(f"/api/v1/projects/PS5N/public-shares/{share_id}/rotate")
        assert r_db_rot.status_code == 403
        assert r_db_rot.json()["code"] == "AAL2_STALE"
        _assert_admin_no_store_headers(r_db_rot)

        await api_env.seed.execute(
            text(
                "UPDATE sessions SET aal_level = 2, aal2_verified_at = :now, "
                "aal2_last_active_at = :now, revoked_at = NULL WHERE id = :sid"
            ),
            {"sid": sid, "now": now},
        )
        await api_env.seed.commit()

    # 2d. Stale non-session AAL2 timestamp on POST/PATCH/rotate rejected with 403 AAL2_STALE
    stale_ws_client = _set_principal(
        api_env,
        ws_admin,
        aal_level=2,
        aal2_verified_at=now - timedelta(seconds=ADMIN_AAL2_MAX_AGE_SECONDS + 10),
    )
    for method, url, payload in (
        ("POST", "/api/v1/projects/PS5N/public-shares", _create_payload("Blocked Create")),
        ("PATCH", f"/api/v1/projects/PS5N/public-shares/{share_id}", {"name": "Blocked Patch"}),
        ("POST", f"/api/v1/projects/PS5N/public-shares/{share_id}/rotate", None),
    ):
        resp = await stale_ws_client.request(method, url, json=payload)
        assert resp.status_code == 403
        assert resp.json()["code"] == "AAL2_STALE"
        _assert_admin_no_store_headers(resp)

    # 2e. Non-admin-AAL2 headless credentials (docs, agent, or has_aal2_provenance=False)
    for surface, has_prov, expected_code in (
        ("docs", True, "INSUFFICIENT_SCOPE"),
        ("agent", True, "AAL2_REQUIRED"),
        ("admin", False, "AAL2_REQUIRED"),
    ):
        non_admin_cred = _set_principal(
            api_env,
            ws_admin,
            aal_level=2,
            is_mcp_credential=True,
            scopes=("admin:read", "admin:write"),
            credential_boundary=CredentialBoundary(
                scope_tier="workspace",
                surface=surface,
                workspace_allowlist=[api_env.workspace_id],
                capability_mask=255,
                has_aal2_provenance=has_prov,
            ),
        )
        r_cred_list = await non_admin_cred.get("/api/v1/projects/PS5N/public-shares")
        assert r_cred_list.status_code == 200
        _assert_admin_no_store_headers(r_cred_list)
        assert r_cred_list.json()["items"][0]["share_url"] is None
        assert live_token not in r_cred_list.text

        r_cred_rot = await non_admin_cred.post(
            f"/api/v1/projects/PS5N/public-shares/{share_id}/rotate"
        )
        assert r_cred_rot.status_code == 403
        assert r_cred_rot.json()["code"] == expected_code
        _assert_admin_no_store_headers(r_cred_rot)

    # Reset CSRF/session headers back to PRE_SESSION_ID before using as_principal
    _set_principal(api_env, ws_admin, aal_level=1)

    # 2f. All admin_router error responses (401, 403, 404, 409, 422) carry Cache-Control: no-store
    # 401 unauthenticated
    api_env.resolver.principal = None
    r_401 = await api_env.client.get("/api/v1/projects/PS5N/public-shares")
    assert r_401.status_code == 401
    _assert_admin_no_store_headers(r_401)

    # 403 FORBIDDEN (regular member)
    r_403_mem = await as_principal(member, aal_level=1).get("/api/v1/projects/PS5N/public-shares")
    assert r_403_mem.status_code == 403
    _assert_admin_no_store_headers(r_403_mem)

    # 403 AAL2_REQUIRED (AAL1 create)
    r_403_aal1 = await as_principal(ws_admin, aal_level=1).post(
        "/api/v1/projects/PS5N/public-shares",
        json=_create_payload("AAL1 Blocked"),
    )
    assert r_403_aal1.status_code == 403
    assert r_403_aal1.json()["code"] == "AAL2_REQUIRED"
    _assert_admin_no_store_headers(r_403_aal1)

    # 403 MFA_ENROLLMENT_REQUIRED (no_mfa_pa at AAL2 hitting create)
    r_403_mfa = await as_principal(no_mfa_pa, aal_level=2).post(
        "/api/v1/projects/PS5N/public-shares",
        json=_create_payload("No MFA Blocked"),
    )
    assert r_403_mfa.status_code == 403
    assert r_403_mfa.json()["code"] == "MFA_ENROLLMENT_REQUIRED"
    _assert_admin_no_store_headers(r_403_mfa)

    # 404 NOT_FOUND (missing share_id and missing project)
    r_404_share = await as_principal(ws_admin, aal_level=2).get(
        f"/api/v1/projects/PS5N/public-shares/{uuid.uuid4()}"
    )
    assert r_404_share.status_code == 404
    _assert_admin_no_store_headers(r_404_share)

    r_404_proj = await as_principal(ws_admin, aal_level=2).get(
        "/api/v1/projects/NOPE/public-shares"
    )
    assert r_404_proj.status_code == 404
    _assert_admin_no_store_headers(r_404_proj)

    # 409 SHARE_NAME_CONFLICT
    r_409 = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/PS5N/public-shares",
        json=_create_payload("Sensitive Token Share"),
    )
    assert r_409.status_code == 409
    _assert_admin_no_store_headers(r_409)

    # 422 RequestValidationError (bad UUID path + bad request body)
    r_422_uuid = await as_principal(ws_admin, aal_level=2).get(
        "/api/v1/projects/PS5N/public-shares/not-a-uuid"
    )
    assert r_422_uuid.status_code == 422
    assert r_422_uuid.json()["code"] == "VALIDATION_FAILED"
    _assert_admin_no_store_headers(r_422_uuid)

    r_422_body = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/PS5N/public-shares",
        json={"name": ""},
    )
    assert r_422_body.status_code == 422
    assert r_422_body.json()["code"] == "VALIDATION_FAILED"
    _assert_admin_no_store_headers(r_422_body)

    # mfa_pending=True fails closed at service helper too
    pending_caller = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=ws_admin.workspace_id,
        aal_level=2,
        mfa_pending=True,
        aal2_verified_at=now,
    )
    assert await svc._caller_has_verified_fresh_aal2(api_env.seed, pending_caller) is False  # noqa: SLF001


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_pubshr_005_env_and_mode_compatibility_parity(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 3: Headless kb_adm_* key, sliding DB AAL2 session, revoked shares, header merge."""
    ws_admin = await make_user("ps05_mode_ws", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)
    await make_project("PS5M", created_by=ws_admin)

    # 3a. Headless verified admin API key (kb_adm_*, session_id=None, aal2_verified_at=None)
    admin_boundary = CredentialBoundary(
        scope_tier="workspace",
        surface="admin",
        workspace_allowlist=[api_env.workspace_id],
        capability_mask=255,
        has_aal2_provenance=True,
    )
    adm_key_client = _set_principal(
        api_env,
        ws_admin,
        aal_level=2,
        session_id=None,
        aal2_verified_at=None,
        aal2_expires_at=None,
        is_mcp_credential=True,
        scopes=("admin:read", "admin:write"),
        credential_boundary=admin_boundary,
    )
    r_key_create = await adm_key_client.post(
        "/api/v1/projects/PS5M/public-shares",
        json=_create_payload("Headless Key Share"),
    )
    assert r_key_create.status_code == 201, r_key_create.text
    _assert_admin_no_store_headers(r_key_create)
    key_share_id = r_key_create.json()["id"]
    key_url = r_key_create.json()["share_url"]
    assert key_url is not None

    r_key_list = await adm_key_client.get("/api/v1/projects/PS5M/public-shares")
    assert r_key_list.status_code == 200
    _assert_admin_no_store_headers(r_key_list)
    assert r_key_list.json()["items"][0]["share_url"] == key_url

    r_key_get = await adm_key_client.get(f"/api/v1/projects/PS5M/public-shares/{key_share_id}")
    assert r_key_get.status_code == 200
    _assert_admin_no_store_headers(r_key_get)
    assert r_key_get.json()["share_url"] == key_url

    # Expired aal2_expires_at on verified admin key still fails closed
    expired_key_client = _set_principal(
        api_env,
        ws_admin,
        aal_level=2,
        session_id=None,
        aal2_verified_at=None,
        aal2_expires_at=datetime.now(UTC) - timedelta(seconds=1),
        is_mcp_credential=True,
        scopes=("admin:read", "admin:write"),
        credential_boundary=admin_boundary,
    )
    r_exp_key_get = await expired_key_client.get(
        f"/api/v1/projects/PS5M/public-shares/{key_share_id}"
    )
    assert r_exp_key_get.status_code == 200
    assert r_exp_key_get.json()["share_url"] is None
    assert r_exp_key_get.json()["share_path"] is None

    # 3b. Interactive sliding AAL2 DB session (active within 900s idle window)
    sid = await _create_db_session(api_env.seed, ws_admin, aal_level=2)
    sliding_client = _set_principal(
        api_env,
        ws_admin,
        aal_level=2,
        session_id=sid,
        aal2_verified_at=datetime.now(UTC),
    )
    r_slide_list = await sliding_client.get("/api/v1/projects/PS5M/public-shares")
    assert r_slide_list.status_code == 200
    _assert_admin_no_store_headers(r_slide_list)
    assert r_slide_list.json()["items"][0]["share_url"] == key_url

    r_slide_get = await sliding_client.get(f"/api/v1/projects/PS5M/public-shares/{key_share_id}")
    assert r_slide_get.status_code == 200
    _assert_admin_no_store_headers(r_slide_get)
    assert r_slide_get.json()["share_url"] == key_url

    # 3c. Revoked share NEVER unseals even at fresh AAL2
    r_rev = await _set_principal(api_env, ws_admin, aal_level=1).post(
        f"/api/v1/projects/PS5M/public-shares/{key_share_id}/revoke"
    )
    assert r_rev.status_code == 200
    _assert_admin_no_store_headers(r_rev)
    assert r_rev.json()["share_url"] is None

    r_rev_list = await sliding_client.get(
        "/api/v1/projects/PS5M/public-shares?include_revoked=true"
    )
    assert r_rev_list.status_code == 200
    assert r_rev_list.json()["items"][0]["is_revoked"] is True
    assert r_rev_list.json()["items"][0]["share_url"] is None
    assert r_rev_list.json()["items"][0]["share_path"] is None

    r_rev_get = await adm_key_client.get(f"/api/v1/projects/PS5M/public-shares/{key_share_id}")
    assert r_rev_get.status_code == 200
    assert r_rev_get.json()["share_url"] is None

    # 3d. AdminPublicShareRoute preserves custom ProblemException.headers while adding no-store
    admin_route = next(
        route
        for route in public_shares_mod.admin_router.routes
        if isinstance(route, public_shares_mod.AdminPublicShareRoute)
        and route.path.endswith("/public-shares")
        and route.methods is not None
        and "GET" in route.methods
    )
    assert isinstance(admin_route, public_shares_mod.AdminPublicShareRoute)

    probe_app = FastAPI()
    probe_app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    probe_router = APIRouter(route_class=public_shares_mod.AdminPublicShareRoute)

    @probe_router.get("/probe-problem-headers")
    async def _raise_with_headers() -> dict[str, str]:
        raise ProblemException(
            code="RATE_LIMITED",
            status=429,
            title="Too Many Requests",
            headers={"Retry-After": "15"},
        )

    probe_app.include_router(probe_router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=probe_app),
        base_url="http://test",
    ) as probe_client:
        r_probe = await probe_client.get("/probe-problem-headers")
    assert r_probe.status_code == 429
    assert r_probe.headers.get("retry-after") == "15"
    _assert_admin_no_store_headers(r_probe)


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_pubshr_005_cryp04_rls_and_concurrency_boundaries(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: CRYP-04 AAD enforcement, SAVEPOINT RLS isolation, and concurrent AAL1/AAL2 reads."""
    ws_admin_a = await make_user("ps05_b_admin_a", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin_a)
    proj_a_id = await make_project("PS5A", created_by=ws_admin_a)

    r_create = await as_principal(ws_admin_a, aal_level=2).post(
        "/api/v1/projects/PS5A/public-shares",
        json=_create_payload("Boundary Share"),
    )
    assert r_create.status_code == 201
    share_id = uuid.UUID(r_create.json()["id"])
    live_url = r_create.json()["share_url"]
    live_token = str(r_create.json()["share_path"]).removeprefix("/share/")

    # 4a. CRYP-04 AAD mismatch rejects cross-share / cross-workspace / cross-project decryption
    kek = StaticKekProvider({"kek-v1": b"k" * 32}, current="kek-v1")
    tok, _ = generate_public_share_token()
    sealed = seal_public_share_token(
        share_id=share_id,
        workspace_id=api_env.workspace_id,
        project_id=proj_a_id,
        token=tok,
        kek=kek,
    )
    for bad_aad in (
        build_public_share_aad(uuid.uuid4(), api_env.workspace_id, proj_a_id),
        build_public_share_aad(share_id, uuid.uuid4(), proj_a_id),
        build_public_share_aad(share_id, api_env.workspace_id, uuid.uuid4()),
    ):
        with pytest.raises(EnvelopeDecryptError):
            open_bound(
                SealedSecret(
                    encrypted_secret_blob=sealed.encrypted_secret_blob,
                    wrapped_dek=sealed.wrapped_dek,
                    dek_kid=sealed.dek_kid,
                ),
                bad_aad,
                kek,
            )

    # 4b. SAVEPOINT-isolated kanban_app FORCE RLS prevents cross-workspace access
    ws_b_id = await create_workspace(api_env.seed, name="Isolated Workspace B")
    ws_b_admin_id = await create_user(
        api_env.seed, ws_b_id, handle="@ps05_b_admin_b", display_name="WS B Admin"
    )
    await add_role_binding(
        api_env.seed,
        ws_b_id,
        ws_b_admin_id,
        role="WORKSPACE_ADMIN",
        scope_type="workspace",
    )
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    sf: RLSSessionFactory = app.state.session_factory
    async with sf.session(
        RLSContext(
            principal_id=ws_b_admin_id,
            workspace_id=ws_b_id,
            token_scopes=("session",),
            aal_level=2,
        )
    ) as rls_sess:
        visible = (
            await rls_sess.execute(
                select(ProjectPublicShare.id).where(ProjectPublicShare.id == share_id)
            )
        ).scalar_one_or_none()
        assert visible is None

    # 4c. Concurrent AAL1 and AAL2 service calls stay strictly isolated without token bleed
    caller_aal1 = PrincipalContext(
        principal_id=ws_admin_a.id,
        workspace_id=ws_admin_a.workspace_id,
        token_scopes=("session",),
        aal_level=1,
    )
    caller_aal2 = PrincipalContext(
        principal_id=ws_admin_a.id,
        workspace_id=ws_admin_a.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        aal2_verified_at=datetime.now(UTC),
    )
    app_kek = public_shares_mod._get_kek_provider(  # noqa: SLF001
        type("Req", (), {"app": app})()
    )

    async def _read_list(caller: PrincipalContext) -> str | None:
        async with sf.session(
            RLSContext(
                principal_id=caller.principal_id,
                workspace_id=caller.workspace_id,
                token_scopes=caller.token_scopes,
                aal_level=2 if caller.aal_level == 2 else 1,
            )
        ) as sess:
            res = await svc.list_project_public_shares(
                sess,
                caller,
                "PS5A",
                include_revoked=False,
                kek=app_kek,
                base_url="https://kanban.example",
            )
            return res.items[0].share_url

    results = await asyncio.gather(*([_read_list(caller_aal1), _read_list(caller_aal2)] * 5))
    aal1_results = results[0::2]
    aal2_results = results[1::2]
    assert all(url is None for url in aal1_results)
    expected_url = f"https://kanban.example/share/{live_token}"
    assert all(
        url == expected_url and live_url.endswith(f"/share/{live_token}") for url in aal2_results
    )
    assert unseal_public_share_token is not None
