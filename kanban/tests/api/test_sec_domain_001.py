# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and coverage tests for SEC-DOMAIN-001 (KAN-730).

Verifies that account-management endpoints (PATCH /auth/me, PUT/DELETE /auth/me/avatar,
POST /auth/me/password) inject get_rls_session and fail closed (403) on read-only,
ephemeral script, OBO agent, MCP/boundary, and non-session API credentials, while
preserving confinement attributes on read/preferences RLSContext construction.
"""

from __future__ import annotations

import base64
import io
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import pytest
from PIL import Image
from sqlalchemy import text
from starlette.requests import Request

from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.user_settings import (
    UpdateProfileRequest,
    UpdateUserPreferencesRequest,
    _build_rls_context_from_principal,
    build_me_response,
    get_user_preferences,
    update_profile,
    update_user_preferences,
)
from kanban.auth.local.hashing import get_auth_pepper, hash_password_sync
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.security.boundary import CredentialBoundary
from kanban.security.permissions import Capability
from kanban.tests.security.helpers import create_agent, create_project

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import httpx

    from database.session import RLSContext
    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _png_bytes() -> bytes:
    """Create minimal valid PNG image bytes."""
    im = Image.new("RGBA", (32, 32), (10, 120, 220, 255))
    bio = io.BytesIO()
    im.save(bio, format="PNG")
    return bio.getvalue()


@pytest.fixture(autouse=True)
def _pepper_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure deterministic auth pepper env is configured for password tests."""
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", base64.urlsafe_b64encode(b"p" * 32).decode("ascii"))


def _apply_principal_and_csrf(api_env: ApiEnv, ctx: PrincipalContext) -> dict[str, str]:
    """Set active resolver principal and matching CSRF token/cookie for HTTP test requests."""
    api_env.resolver.principal = ctx
    sid = ctx.session_id if ctx.session_id is not None else PRE_SESSION_ID
    tok = generate_csrf_token(sid, b"\x00" * 32)
    api_env.client.cookies.set(CSRF_COOKIE_NAME, tok)
    api_env.client.headers[CSRF_HEADER_NAME] = tok
    return {CSRF_HEADER_NAME: tok}


@pytest.mark.asyncio
async def test_case_1_authorized_human_session_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Interactive browser session succeeds across all account management endpoints."""
    user = await make_user("sec-dom1-ok")
    sess_id = uuid.uuid4()
    as_principal(user, aal_level=1)
    _apply_principal_and_csrf(
        api_env,
        PrincipalContext(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("session",),
            aal_level=1,
            session_id=sess_id,
            principal_type="USER",
        ),
    )

    # 1. PATCH /auth/me
    r_me = await api_env.client.patch(
        "/api/v1/auth/me",
        json={"display_name": "Happy User", "timezone": "UTC"},
    )
    assert r_me.status_code == 200
    assert r_me.json()["display_name"] == "Happy User"

    # 2. PUT /auth/me/avatar
    r_put_av = await api_env.client.put(
        "/api/v1/auth/me/avatar",
        files={"file": ("avatar.png", _png_bytes(), "image/png")},
    )
    assert r_put_av.status_code == 200
    assert r_put_av.json()["avatar_url"] is not None

    # 3. DELETE /auth/me/avatar
    r_del_av = await api_env.client.delete("/api/v1/auth/me/avatar")
    assert r_del_av.status_code == 200
    assert r_del_av.json()["avatar_url"] is None

    # 4. POST /auth/me/password (KAN-961: fresh AAL2/WebSudo required when cred is None)
    from datetime import UTC, datetime  # noqa: PLC0415

    now_utc = datetime.now(UTC)
    await api_env.seed.execute(
        text(
            "INSERT INTO sessions (id, token_sha256, principal_id, workspace_id, aal_level, "
            "aal2_verified_at, aal2_last_active_at, idle_expires_at, absolute_expires_at, "
            "is_persistent) VALUES (:sid, :tok, :pid, :wid, 2, :now, :now, "
            "clock_timestamp() + interval '1 hour', clock_timestamp() + interval '1 day', true)"
        ),
        {
            "sid": sess_id,
            "tok": b"\x99" * 32,
            "pid": user.id,
            "wid": user.workspace_id,
            "now": now_utc,
        },
    )
    await api_env.seed.commit()
    pw_headers = _apply_principal_and_csrf(
        api_env,
        PrincipalContext(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("session",),
            aal_level=2,
            aal2_verified_at=now_utc,
            aal2_last_active_at=now_utc,
            session_id=sess_id,
            principal_type="USER",
        ),
    )
    r_pw = await api_env.client.post(
        "/api/v1/auth/me/password",
        json={"new_password": "ValidUserPassword123!"},
        headers=pw_headers,
    )
    assert r_pw.status_code == 200
    assert r_pw.json()["success"] is True

    # 5. PATCH /users/me/preferences (session scope)
    r_pref = await api_env.client.patch(
        "/api/v1/users/me/preferences",
        json={"achievement_toast_mode": "silent", "custom_notes": "Interactive session note"},
    )
    assert r_pref.status_code == 200
    assert r_pref.json()["achievement_toast_mode"] == "silent"
    assert r_pref.json()["agent_onboarding_prefs"]["custom_notes"] == "Interactive session note"

    # 6. PATCH /users/me/preferences (session_id + user scope interactive session)
    user_scope_headers = _apply_principal_and_csrf(
        api_env,
        PrincipalContext(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("user",),
            aal_level=1,
            session_id=sess_id,
            principal_type="USER",
        ),
    )
    r_pref_user = await api_env.client.patch(
        "/api/v1/users/me/preferences",
        json={"achievement_toast_mode": "rare_plus"},
        headers=user_scope_headers,
    )
    assert r_pref_user.status_code == 200
    assert r_pref_user.json()["achievement_toast_mode"] == "rare_plus"

    # 7. PUT /users/me/project-order
    r_order = await api_env.client.put(
        "/api/v1/users/me/project-order",
        json={"project_keys": ["DOMOK"]},
        headers=user_scope_headers,
    )
    assert r_order.status_code == 200
    assert r_order.json() == {"project_keys": ["DOMOK"]}


@pytest.mark.asyncio
async def test_case_2_confined_tokens_rejected_fail_closed_zero_mutations(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2: Read-only, ephemeral, OBO, MCP/boundary, and non-session tokens fail closed."""
    user = await make_user("sec-dom1-target")
    bot_id = await create_agent(api_env.seed, api_env.workspace_id, display_name="Confined Bot")
    proj_id = await create_project(
        api_env.seed, api_env.workspace_id, identifier="DOM1", created_by_id=user.id
    )
    pepper = get_auth_pepper()
    orig_pw = "OriginalPassword1234!"
    orig_hash = hash_password_sync(orig_pw, pepper)
    await api_env.seed.execute(text("SET LOCAL app.is_setup_claim = 'true'"))
    await api_env.seed.execute(
        text("SELECT kb_auth.local_admin_create(:p_id, 'dom1-target', :hash)"),
        {"p_id": user.id, "hash": orig_hash},
    )
    await api_env.seed.commit()

    # Baseline avatar + display_name under normal session
    sess_id = uuid.uuid4()
    _apply_principal_and_csrf(
        api_env,
        PrincipalContext(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("session",),
            aal_level=2,
            session_id=sess_id,
            principal_type="USER",
        ),
    )
    assert (
        await api_env.client.patch(
            "/api/v1/auth/me", json={"display_name": "Original Name", "timezone": "UTC"}
        )
    ).status_code == 200
    assert (
        await api_env.client.put(
            "/api/v1/auth/me/avatar",
            files={"file": ("av.png", _png_bytes(), "image/png")},
        )
    ).status_code == 200
    assert (
        await api_env.client.patch(
            "/api/v1/users/me/preferences",
            json={"custom_notes": "Original Safe Note", "achievement_toast_mode": "all"},
        )
    ).status_code == 200
    assert (
        await api_env.client.put(
            "/api/v1/users/me/project-order",
            json={"project_keys": ["DOM1"]},
        )
    ).status_code == 200

    bnd = CredentialBoundary(
        scope_tier="project",
        surface="mcp_agent",
        workspace_allowlist=frozenset({api_env.workspace_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=Capability.ALL,
    )

    hostile_contexts: list[tuple[PrincipalContext, str]] = [
        (
            PrincipalContext(
                principal_id=user.id,
                workspace_id=user.workspace_id,
                token_scopes=("session",),
                aal_level=2,
                session_id=sess_id,
                read_only=True,
            ),
            "READ_ONLY_CREDENTIAL",
        ),
        (
            PrincipalContext(
                principal_id=user.id,
                workspace_id=user.workspace_id,
                token_scopes=("session",),
                aal_level=2,
                ephemeral_project_id=proj_id,
            ),
            "FORBIDDEN",
        ),
        (
            PrincipalContext(
                principal_id=user.id,
                workspace_id=user.workspace_id,
                token_scopes=("session",),
                aal_level=2,
                agent_principal_id=bot_id,
            ),
            "FORBIDDEN",
        ),
        (
            PrincipalContext(
                principal_id=user.id,
                workspace_id=user.workspace_id,
                token_scopes=("session",),
                aal_level=2,
                is_mcp_credential=True,
            ),
            "FORBIDDEN",
        ),
        (
            PrincipalContext(
                principal_id=user.id,
                workspace_id=user.workspace_id,
                token_scopes=("session",),
                aal_level=2,
                credential_boundary=bnd,
            ),
            "FORBIDDEN",
        ),
        (
            PrincipalContext(
                principal_id=user.id,
                workspace_id=user.workspace_id,
                token_scopes=("session",),
                aal_level=2,
                principal_type="AGENT",
            ),
            "FORBIDDEN",
        ),
        (
            PrincipalContext(
                principal_id=user.id,
                workspace_id=user.workspace_id,
                token_scopes=("session",),
                aal_level=2,
                principal_type="SERVICE_PRINCIPAL",
            ),
            "FORBIDDEN",
        ),
        (
            PrincipalContext(
                principal_id=user.id,
                workspace_id=user.workspace_id,
                token_scopes=("write",),
                aal_level=2,
            ),
            "FORBIDDEN",
        ),
        (
            PrincipalContext(
                principal_id=user.id,
                workspace_id=user.workspace_id,
                token_scopes=("user",),
                aal_level=2,
                session_id=None,
            ),
            "FORBIDDEN",
        ),
    ]

    png_payload = _png_bytes()
    for ctx, expected_code in hostile_contexts:
        headers = _apply_principal_and_csrf(api_env, ctx)

        r_profile = await api_env.client.patch(
            "/api/v1/auth/me",
            json={"display_name": "Hacked Name", "timezone": "America/New_York"},
        )
        assert r_profile.status_code == 403
        assert r_profile.json()["code"] == expected_code

        r_avatar_put = await api_env.client.put(
            "/api/v1/auth/me/avatar",
            files={"file": ("hack.png", png_payload, "image/png")},
        )
        assert r_avatar_put.status_code == 403
        assert r_avatar_put.json()["code"] == expected_code

        r_avatar_del = await api_env.client.delete("/api/v1/auth/me/avatar")
        assert r_avatar_del.status_code == 403
        assert r_avatar_del.json()["code"] == expected_code

        r_pw = await api_env.client.post(
            "/api/v1/auth/me/password",
            json={"current_password": orig_pw, "new_password": "AttackerPassword123!"},
            headers=headers,
        )
        assert r_pw.status_code == 403
        assert r_pw.json()["code"] == expected_code

        r_pref = await api_env.client.patch(
            "/api/v1/users/me/preferences",
            json={"custom_notes": "Hacked Note", "achievement_toast_mode": "silent"},
            headers=headers,
        )
        assert r_pref.status_code == 403
        assert r_pref.json()["code"] == expected_code

        r_order = await api_env.client.put(
            "/api/v1/users/me/project-order",
            json={"project_keys": ["HACK"]},
            headers=headers,
        )
        assert r_order.status_code == 403
        assert r_order.json()["code"] == expected_code

    # Assert zero DB mutations occurred on target user
    api_env.seed.expire_all()
    p_name = (
        await api_env.seed.execute(
            text("SELECT display_name FROM principals WHERE id = :pid"),
            {"pid": user.id},
        )
    ).scalar_one()
    assert p_name == "Original Name"

    pref_row = (
        (
            await api_env.seed.execute(
                text(
                    "SELECT avatar_storage_key, agent_onboarding_prefs_json, "
                    "       achievement_toast_mode, project_order_json "
                    "FROM user_preferences WHERE principal_id = :pid"
                ),
                {"pid": user.id},
            )
        )
        .mappings()
        .one()
    )
    assert pref_row["avatar_storage_key"] is not None
    assert pref_row["agent_onboarding_prefs_json"]["custom_notes"] == "Original Safe Note"
    assert pref_row["achievement_toast_mode"] == "all"
    assert pref_row["project_order_json"] == ["DOM1"]

    stored_hash = (
        await api_env.seed.execute(
            text("SELECT password_hash FROM local_admin_credentials WHERE principal_id = :pid"),
            {"pid": user.id},
        )
    ).scalar_one()
    assert stored_hash == orig_hash


@pytest.mark.asyncio
async def test_case_3_rls_context_preservation_and_read_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 3: GET /auth/me & /users/me/preferences remain readable and forward full RLSContext."""
    user = await make_user("sec-dom1-read")
    bot_id = await create_agent(api_env.seed, api_env.workspace_id, display_name="Read Bot")
    proj_id = await create_project(
        api_env.seed, api_env.workspace_id, identifier="RD1", created_by_id=user.id
    )
    await api_env.seed.commit()

    bnd = CredentialBoundary(
        scope_tier="project",
        surface="mcp_agent",
        workspace_allowlist=frozenset({api_env.workspace_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=Capability.VIEW,
    )
    confined = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("read",),
        aal_level=1,
        agent_principal_id=bot_id,
        ephemeral_project_id=proj_id,
        read_only=False,
        credential_boundary=bnd,
    )

    # _build_rls_context_from_principal preserves all confinement fields
    built = _build_rls_context_from_principal(confined)
    assert built.agent_principal_id == bot_id
    assert built.ephemeral_project_id == proj_id
    assert built.read_only is True
    assert built.credential_boundary == bnd

    # Capturing session factory verifies build_me_response & get_user_preferences RLSContext
    captured: list[RLSContext] = []

    class _FakeSession:
        async def execute(self, *_args: object, **_kwargs: object) -> object:
            class _EmptyRes:
                def scalar_one_or_none(self) -> None:
                    return None

                def scalar_one(self) -> bool:
                    return False

                def mappings(self) -> _EmptyRes:
                    return self

                def first(self) -> None:
                    return None

                def all(self) -> list[object]:
                    return []

            return _EmptyRes()

        @asynccontextmanager
        async def begin_nested(self) -> AsyncIterator[None]:
            yield

    class _CapturingFactory:
        @asynccontextmanager
        async def session(self, ctx: RLSContext) -> AsyncIterator[_FakeSession]:
            captured.append(ctx)
            yield _FakeSession()

    fake_app = type(
        "FakeApp",
        (),
        {"state": type("FakeState", (), {"session_factory": _CapturingFactory()})()},
    )()
    fake_req = Request({"type": "http", "app": fake_app, "headers": []})

    resp_me = await build_me_response(fake_req, confined)
    assert resp_me.status_code == 200
    resp_prefs = await get_user_preferences(fake_req, confined)
    assert resp_prefs.principal_id == str(user.id)

    assert len(captured) == 2
    for rls_ctx in captured:
        assert rls_ctx.agent_principal_id == bot_id
        assert rls_ctx.ephemeral_project_id == proj_id
        assert rls_ctx.read_only is True
        assert rls_ctx.credential_boundary == bnd

    # Direct fallback invocation without session_factory raises RuntimeError on update_profile too
    no_sf_app = type(
        "NoSfApp",
        (),
        {"state": type("NoSfState", (), {"session_factory": None})()},
    )()
    no_sf_req = Request({"type": "http", "app": no_sf_app, "headers": []})
    with pytest.raises(RuntimeError, match="Session factory is not configured"):
        await update_profile(
            body=UpdateProfileRequest(display_name="Fallback Check", timezone="UTC"),
            request=no_sf_req,
            principal=confined,
        )


@pytest.mark.asyncio
async def test_case_4_boundary_limits_and_transaction_rollback_safety(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 4: Enforces payload/timezone boundaries and fail-closed rollback on direct fallback."""
    user = await make_user("sec-dom1-bnd")
    sess_id = uuid.uuid4()
    _apply_principal_and_csrf(
        api_env,
        PrincipalContext(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("session",),
            aal_level=1,
            session_id=sess_id,
            principal_type="USER",
        ),
    )

    # Validation boundaries preserve unchanged 422 / 413 responses
    r_bad_tz = await api_env.client.patch(
        "/api/v1/auth/me",
        json={"display_name": "Valid Name", "timezone": "Invalid/Region"},
    )
    assert r_bad_tz.status_code == 422
    assert r_bad_tz.json()["code"] == "INVALID_TIMEZONE"

    # Direct python invocation of update_profile with confined principal + fake factory fails 403
    captured_enter = False

    class _SentinelFactory:
        @asynccontextmanager
        async def session(self, _ctx: RLSContext) -> AsyncIterator[object]:
            nonlocal captured_enter
            captured_enter = True
            yield object()

    fake_app = type(
        "App",
        (),
        {"state": type("State", (), {"session_factory": _SentinelFactory()})()},
    )()
    req = Request({"type": "http", "app": fake_app, "headers": []})
    confined = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        read_only=True,
    )
    with pytest.raises(ProblemException) as exc_ro:
        await update_profile(
            body=UpdateProfileRequest(display_name="Should Block", timezone="UTC"),
            request=req,
            principal=confined,
        )
    assert exc_ro.value.status == 403
    assert exc_ro.value.code == "READ_ONLY_CREDENTIAL"
    assert captured_enter is False

    # Direct python invocation of update_user_preferences with MCP, boundary, and non-session
    # principals fails closed 403 BEFORE touching any session factory
    bnd = CredentialBoundary(
        scope_tier="project",
        surface="mcp_agent",
        workspace_allowlist=frozenset({user.workspace_id}),
        project_allowlist=frozenset({uuid.uuid4()}),
        capability_mask=Capability.ALL,
    )
    for direct_hostile in (
        PrincipalContext(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("session",),
            is_mcp_credential=True,
        ),
        PrincipalContext(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("session",),
            credential_boundary=bnd,
        ),
        PrincipalContext(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("write",),
            session_id=None,
        ),
    ):
        with pytest.raises(ProblemException) as exc_pref:
            await update_user_preferences(
                body=UpdateUserPreferencesRequest(custom_notes="Blocked direct"),
                request=req,
                principal=direct_hostile,
            )
        assert exc_pref.value.status == 403
        assert exc_pref.value.code == "FORBIDDEN"
    assert captured_enter is False
