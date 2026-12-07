# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-822 (SEC-AUTH-007 / SEC-AUTH-008).

Verifies closure of cross-workspace admin split-brain via X-KB-Scope-Workspace:
1. Positive non-regression: same-workspace WORKSPACE_ADMIN (WS-A and WS-B) and
   SERVER_ADMIN cross-workspace (slug & UUID) pass require_admin_aal2 and
   admin endpoints cleanly.
2. Exploit/bypass closure:
   - WS-A WORKSPACE_ADMIN / PROJECT_ADMIN sending X-KB-Scope-Workspace: <ws_b>
     is blocked at require_admin_aal2, _resolve_admin_target_workspace, and
     all /api/v1/admin/* routes (403 INSUFFICIENT_CAPABILITY).
   - Even when target workspace membership is permitted (e.g. a WS-B non-admin
     member holding a WS-A session, or patched resolve_scoped_workspace_id),
     require_admin_aal2 binds RLSContext to target_ws_id and blocks with
     403 FORBIDDEN rather than evaluating admin roles in WS-A.
3. Mode parity: signed __Host-kb_session cookies via SessionCookieResolver,
   CredentialBoundary scoping, AAL1 rejection, and unknown/whitespace fallback.
4. Resource & boundary bounds: NUL/control-byte and oversized header rejection,
   minimal ASGI/mock request handling, and concurrent mixed probes.
"""

from __future__ import annotations

import asyncio
import base64
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text
from starlette.requests import Request

from database.session import RLSContext
from kanban.api.deps import PrincipalContext, get_settings, resolve_scoped_workspace_id
from kanban.api.problems import ProblemException
from kanban.auth.mfa.policy import _resolve_admin_target_workspace, require_admin_aal2
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.security.boundary import CredentialBoundary
from kanban.settings import Settings
from kanban.tests.api.conftest import SeededUser
from kanban.tests.security.helpers import (
    add_role_binding,
    create_project,
    create_user,
    create_workspace,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic local key material for AAL2 and session cookies."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _enroll_confirmed_totp(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Enroll and confirm a TOTP factor so require_admin_aal2 accepts AAL2."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {"p_id": user_id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
    )
    fid = (
        await session.execute(
            text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
            {"p_id": user_id},
        )
    ).scalar_one()
    await session.execute(text("SELECT kb_auth.totp_confirm(:p_fid, 100)"), {"p_fid": fid})


def _make_request(
    app: object,
    scope_ws_header: str | None = None,
    *,
    cookie_value: str | None = None,
) -> Request:
    """Build an ASGI Request with optional X-KB-Scope-Workspace and session cookie."""
    headers: list[tuple[bytes, bytes]] = []
    if scope_ws_header is not None:
        headers.append((b"x-kb-scope-workspace", scope_ws_header.encode("utf-8")))
    if cookie_value is not None:
        headers.append((b"cookie", f"{SESSION_COOKIE_NAME}={cookie_value}".encode("ascii")))
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/admin/webhooks",
            "headers": headers,
            "app": app,
        }
    )


async def _seed_webhook(
    session: AsyncSession,
    ws_id: uuid.UUID,
    created_by: uuid.UUID,
    url: str,
) -> uuid.UUID:
    """Insert a workspace webhook subscription for cross-workspace visibility checks."""
    sub_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO webhook_subscriptions ("
            "  id, workspace_id, project_id, target_url, events, secret_ciphertext, created_by"
            ") VALUES ("
            "  :id, :ws, NULL, :url, ARRAY['issue.*'], :ct, :pid"
            ")"
        ),
        {"id": sub_id, "ws": ws_id, "url": url, "ct": b"\x01\x02hook", "pid": created_by},
    )
    return sub_id


async def _make_ws_user(
    session: AsyncSession,
    ws_id: uuid.UUID,
    handle_prefix: str,
    role: str,
) -> SeededUser:
    """Create a user inside a specific workspace with a confirmed TOTP factor."""
    uid = await create_user(
        session,
        ws_id,
        handle=f"@{handle_prefix}_{uuid.uuid4().hex[:6]}",
        display_name=handle_prefix,
    )
    await add_role_binding(session, ws_id, uid, role=role, scope_type="workspace")
    await _enroll_confirmed_totp(session, uid)
    return SeededUser(id=uid, workspace_id=ws_id, handle=handle_prefix)


@pytest.mark.asyncio
async def test_split_brain_cross_workspace_admin_aal2_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1 & 2: Close cross-workspace admin split-brain while preserving valid scopes."""
    ws_a_id = api_env.workspace_id
    ws_a_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :ws_id"),
            {"ws_id": ws_a_id},
        )
    ).scalar_one()

    srv_admin = await make_user("srv_822", workspace_role="SERVER_ADMIN")
    ws_admin_a = await make_user("ws_admin_a_822", workspace_role="WORKSPACE_ADMIN")

    ws_b_slug = f"ws-b-822-{uuid.uuid4().hex[:6]}"
    ws_b_id = await create_workspace(api_env.seed, slug=ws_b_slug, name="Target Workspace B")
    ws_admin_b = await _make_ws_user(api_env.seed, ws_b_id, "ws_admin_b_822", "WORKSPACE_ADMIN")

    for user in (srv_admin, ws_admin_a):
        await _enroll_confirmed_totp(api_env.seed, user.id)

    sub_a_id = await _seed_webhook(
        api_env.seed, ws_a_id, srv_admin.id, "https://hooks.ws-a.example.com/ev"
    )
    sub_b_id = await _seed_webhook(
        api_env.seed, ws_b_id, srv_admin.id, "https://hooks.ws-b.example.com/ev"
    )
    hook_b_id = uuid.uuid4()
    await api_env.seed.execute(
        text(
            "INSERT INTO default_workflow_hooks ("
            "  id, scope_kind, workspace_id, name, to_state_name, hook_kind, created_by"
            ") VALUES (:id, 'workspace', :ws, 'WS B Hook 822', 'Done', 'builtin', :pid)"
        ),
        {"id": hook_b_id, "ws": ws_b_id, "pid": srv_admin.id},
    )
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]

    # Case 1a: Same-workspace WORKSPACE_ADMIN works on home workspace (absent, slug, UUID)
    for scope_hdr in (None, ws_a_slug, str(ws_a_id)):
        client = as_principal(ws_admin_a, aal_level=2)
        hdrs = {"X-KB-Scope-Workspace": scope_hdr} if scope_hdr is not None else {}
        res_hooks = await client.get("/api/v1/admin/webhooks", headers=hdrs)
        assert res_hooks.status_code == 200
        ids = {item["id"] for item in res_hooks.json()}
        assert str(sub_a_id) in ids
        assert str(sub_b_id) not in ids

        res_dwh = await client.get("/api/v1/admin/default-workflow-hooks", headers=hdrs)
        assert res_dwh.status_code == 200

    # Case 1b: WORKSPACE_ADMIN in WS-B works in WS-B with absent or WS-B header
    for scope_hdr in (None, ws_b_slug, str(ws_b_id)):
        client = as_principal(ws_admin_b, aal_level=2)
        hdrs = {"X-KB-Scope-Workspace": scope_hdr} if scope_hdr is not None else {}
        res_hooks_b = await client.get("/api/v1/admin/webhooks", headers=hdrs)
        assert res_hooks_b.status_code == 200
        assert {item["id"] for item in res_hooks_b.json()} == {str(sub_b_id)}

    # Case 1c: SERVER_ADMIN cross-workspace via slug/UUID succeeds with WS-A binding
    for scope_hdr in (ws_b_slug, str(ws_b_id)):
        client = as_principal(srv_admin, aal_level=2)
        res_dwh_b = await client.get(
            "/api/v1/admin/default-workflow-hooks",
            params={"scope_kind": "workspace", "workspace_id": str(ws_b_id)},
            headers={"X-KB-Scope-Workspace": scope_hdr},
        )
        assert res_dwh_b.status_code == 200
        assert any(item["id"] == str(hook_b_id) for item in res_dwh_b.json())

        res_cards = await client.get(
            "/api/v1/admin/auth-cards", headers={"X-KB-Scope-Workspace": scope_hdr}
        )
        assert res_cards.status_code == 200


@pytest.mark.asyncio
async def test_split_brain_exploit_closure(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Block WS-A admin and member split-brain attacks on WS-B admin routes."""
    ws_a_id = api_env.workspace_id
    srv_admin = await make_user("srv_exp_822", workspace_role="SERVER_ADMIN")
    ws_admin_a = await make_user("ws_exp_822", workspace_role="WORKSPACE_ADMIN")
    proj_admin_a = await make_user("proj_exp_822", workspace_role=None)

    proj_a_id = await create_project(
        api_env.seed,
        ws_a_id,
        identifier="EX822",
        name="Exploit Proj A",
        created_by_id=srv_admin.id,
    )
    await add_role_binding(
        api_env.seed,
        ws_a_id,
        proj_admin_a.id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_a_id,
    )

    ws_b_slug = f"ws-exp-b-{uuid.uuid4().hex[:6]}"
    ws_b_id = await create_workspace(api_env.seed, slug=ws_b_slug, name="Exploit WS B")
    member_b = await _make_ws_user(api_env.seed, ws_b_id, "member_b_exp_822", "WORKSPACE_MEMBER")

    for user in (ws_admin_a, proj_admin_a):
        await _enroll_confirmed_totp(api_env.seed, user.id)
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]

    # Case 2a: Exploit closure - WS-A WORKSPACE_ADMIN targeting WS-B across admin routes
    for target_hdr in (ws_b_slug, str(ws_b_id)):
        client = as_principal(ws_admin_a, aal_level=2)
        hdrs = {"X-KB-Scope-Workspace": target_hdr}

        res_get = await client.get("/api/v1/admin/webhooks", headers=hdrs)
        assert res_get.status_code == 403
        assert res_get.json()["code"] == "INSUFFICIENT_CAPABILITY"

        res_post = await client.post(
            "/api/v1/admin/webhooks",
            headers=hdrs,
            json={
                "target_url": "https://hooks.attacker.example.com/steal",
                "events": ["issue.created"],
                "secret": "split-brain-secret-value-1234",
            },
        )
        assert res_post.status_code == 403
        assert res_post.json()["code"] == "INSUFFICIENT_CAPABILITY"

        res_cards = await client.get("/api/v1/admin/auth-cards", headers=hdrs)
        assert res_cards.status_code == 403
        assert res_cards.json()["code"] == "INSUFFICIENT_CAPABILITY"

        res_dwh = await client.get("/api/v1/admin/default-workflow-hooks", headers=hdrs)
        assert res_dwh.status_code == 403
        assert res_dwh.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Case 2b: WS-A PROJECT_ADMIN targeting WS-B fails INSUFFICIENT_CAPABILITY
    res_proj = await as_principal(proj_admin_a, aal_level=2).get(
        "/api/v1/admin/webhooks", headers={"X-KB-Scope-Workspace": str(ws_b_id)}
    )
    assert res_proj.status_code == 403
    assert res_proj.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Case 2c & 2d: Direct guard/helper checks & defense-in-depth RLS split-brain proof
    as_principal(ws_admin_a, aal_level=2)
    ws_admin_ctx = api_env.resolver.principal
    assert ws_admin_ctx is not None
    await _assert_direct_and_defense_in_depth_blocks(
        app, ws_admin_ctx, member_b.id, ws_b_id, ws_b_slug
    )


async def _assert_direct_and_defense_in_depth_blocks(
    app: object,
    ws_admin_ctx: PrincipalContext,
    member_b_id: uuid.UUID,
    ws_b_id: uuid.UUID,
    ws_b_slug: str,
) -> None:
    """Assert direct guard calls reject non-members and WS-B non-admins."""
    with pytest.raises(ProblemException) as exc_direct:
        await require_admin_aal2(_make_request(app, ws_b_slug), ws_admin_ctx)
    assert exc_direct.value.status == 403
    assert exc_direct.value.code == "INSUFFICIENT_CAPABILITY"

    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    with pytest.raises(ProblemException) as exc_helper:
        await _resolve_admin_target_workspace(
            _make_request(app, str(ws_b_id)), ws_admin_ctx, session_factory
        )
    assert exc_helper.value.status == 403
    assert exc_helper.value.code == "INSUFFICIENT_CAPABILITY"

    # Case 2d: Even when target workspace membership resolves WS-B, require_admin_aal2
    # binds RLSContext to target_ws_id=WS-B and rejects WS-A admin / WS-B non-admin.
    member_b_on_ws_a = PrincipalContext(
        principal_id=member_b_id,
        workspace_id=ws_admin_ctx.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    with pytest.raises(ProblemException) as exc_member_split:
        await require_admin_aal2(_make_request(app, ws_b_slug), member_b_on_ws_a)
    assert exc_member_split.value.status == 403
    assert exc_member_split.value.code == "FORBIDDEN"

    with patch(
        "kanban.auth.mfa.policy.resolve_scoped_workspace_id",
        new=AsyncMock(return_value=ws_b_id),
    ):
        with pytest.raises(ProblemException) as exc_rls_split:
            await require_admin_aal2(_make_request(app, ws_b_slug), ws_admin_ctx)
        assert exc_rls_split.value.status == 403
        assert exc_rls_split.value.code == "FORBIDDEN"


@pytest.mark.asyncio
async def test_mode_parity_cookie_boundary_and_fallback(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3: Verify cookie sessions, CredentialBoundary, AAL1, and fallback parity."""
    ws_a_id = api_env.workspace_id
    srv_admin = await make_user("srv_mode_822", workspace_role="SERVER_ADMIN")
    ws_admin_a = await make_user("ws_mode_822", workspace_role="WORKSPACE_ADMIN")
    member_a = await make_user("member_mode_822", workspace_role="WORKSPACE_MEMBER")

    ws_b_slug = f"ws-mode-b-{uuid.uuid4().hex[:6]}"
    ws_b_id = await create_workspace(api_env.seed, slug=ws_b_slug, name="Mode Parity WS B")
    member_b = await _make_ws_user(api_env.seed, ws_b_id, "member_b_mode_822", "WORKSPACE_MEMBER")

    for user in (srv_admin, ws_admin_a):
        await _enroll_confirmed_totp(api_env.seed, user.id)
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    factory = app.state.session_factory
    session_service = SessionService(b"s" * 32)
    cookie_resolver = SessionCookieResolver(session_service, factory)

    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with factory.session(anon_ctx) as sess:
        srv_cookie = await session_service.create_after_login(
            sess,
            principal_id=srv_admin.id,
            workspace_id=ws_a_id,
            aal_level=2,
            mfa_pending=False,
        )
        ws_admin_cookie = await session_service.create_after_login(
            sess,
            principal_id=ws_admin_a.id,
            workspace_id=ws_a_id,
            aal_level=2,
            mfa_pending=False,
        )
        member_b_ws_a_cookie = await session_service.create_after_login(
            sess,
            principal_id=member_b.id,
            workspace_id=ws_a_id,
            aal_level=2,
            mfa_pending=False,
        )

    # 1. Signed cookie + X-KB-Scope-Workspace: WS-B passes for SERVER_ADMIN
    srv_req = _make_request(app, ws_b_slug, cookie_value=srv_cookie.cookie_val)
    srv_principal = await cookie_resolver.resolve(srv_req)
    assert srv_principal is not None
    assert srv_principal.workspace_id == ws_a_id
    checked_srv = await require_admin_aal2(srv_req, srv_principal)
    assert checked_srv.principal_id == srv_admin.id

    # 2. Signed cookie + X-KB-Scope-Workspace: WS-B fails INSUFFICIENT_CAPABILITY for WS-A admin
    ws_admin_req = _make_request(app, ws_b_slug, cookie_value=ws_admin_cookie.cookie_val)
    ws_admin_principal = await cookie_resolver.resolve(ws_admin_req)
    assert ws_admin_principal is not None
    with pytest.raises(ProblemException) as exc_cookie_ws:
        await require_admin_aal2(ws_admin_req, ws_admin_principal)
    assert exc_cookie_ws.value.code == "INSUFFICIENT_CAPABILITY"

    # 3. Signed cookie minted on WS-A for WS-B member + X-KB-Scope-Workspace: WS-B fails FORBIDDEN
    member_req = _make_request(app, ws_b_slug, cookie_value=member_b_ws_a_cookie.cookie_val)
    member_principal = await cookie_resolver.resolve(member_req)
    assert member_principal is not None
    assert member_principal.workspace_id == ws_a_id
    with pytest.raises(ProblemException) as exc_cookie_member:
        await require_admin_aal2(member_req, member_principal)
    assert exc_cookie_member.value.code == "FORBIDDEN"

    # 4. Admin API key with CredentialBoundary allowlist={WS-A} cannot pivot to WS-B
    scoped_admin_key = PrincipalContext(
        principal_id=srv_admin.id,
        workspace_id=ws_a_id,
        token_scopes=("server:admin",),
        aal_level=2,
        is_mcp_credential=True,
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="admin",
            workspace_allowlist=frozenset({ws_a_id}),
            has_aal2_provenance=True,
        ),
    )
    with pytest.raises(ProblemException) as exc_boundary:
        await require_admin_aal2(_make_request(app, str(ws_b_id)), scoped_admin_key)
    assert exc_boundary.value.status == 403
    assert exc_boundary.value.code == "CREDENTIAL_SCOPE_VIOLATION"

    # 5. Unknown slug, whitespace fallback, and AAL1 checks
    await _assert_fallback_and_aal1(as_principal, ws_admin_a, member_a)


async def _assert_fallback_and_aal1(
    as_principal: Callable[..., httpx.AsyncClient],
    ws_admin_a: SeededUser,
    member_a: SeededUser,
) -> None:
    for fallback_hdr in ("   ", "nonexistent-ws-slug-822"):
        res_admin = await as_principal(ws_admin_a, aal_level=2).get(
            "/api/v1/admin/webhooks", headers={"X-KB-Scope-Workspace": fallback_hdr}
        )
        assert res_admin.status_code == 200

        res_member = await as_principal(member_a, aal_level=2).get(
            "/api/v1/admin/webhooks", headers={"X-KB-Scope-Workspace": fallback_hdr}
        )
        assert res_member.status_code == 403
        assert res_member.json()["code"] == "FORBIDDEN"

    # 6. Valid home workspace at AAL1 still requires AAL2 elevation
    res_aal1 = await as_principal(ws_admin_a, aal_level=1).get("/api/v1/admin/webhooks")
    assert res_aal1.status_code == 403
    assert res_aal1.json()["code"] == "AAL2_REQUIRED"


@pytest.mark.asyncio
async def test_scope_header_bounds_and_concurrent_isolation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: Enforce header bounds (NUL/control/length), mock safety, and concurrency."""
    ws_a_id = api_env.workspace_id
    srv_admin = await make_user("srv_bounds_822", workspace_role="SERVER_ADMIN")
    ws_admin_a = await make_user("ws_bounds_822", workspace_role="WORKSPACE_ADMIN")

    ws_b_slug = f"ws-bounds-b-{uuid.uuid4().hex[:6]}"
    ws_b_id = await create_workspace(api_env.seed, slug=ws_b_slug, name="Bounds WS B")
    ws_admin_b = await _make_ws_user(api_env.seed, ws_b_id, "ws_b_bounds_822", "WORKSPACE_ADMIN")

    for user in (srv_admin, ws_admin_a):
        await _enroll_confirmed_totp(api_env.seed, user.id)
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    factory = app.state.session_factory

    as_principal(srv_admin, aal_level=2)
    srv_ctx = api_env.resolver.principal
    assert srv_ctx is not None

    # 1. NUL, control characters, oversized identifier, and oversized whitespace fail closed (400)
    bad_headers = [
        f"{ws_a_id}\x00spoof",
        "bad-ws\x07slug",
        "x" * 129,
        " " * 260,
    ]
    for bad_val in bad_headers:
        with pytest.raises(ProblemException) as exc_bad:
            await resolve_scoped_workspace_id(_make_request(app, bad_val), srv_ctx, factory)
        assert exc_bad.value.status == 400
        assert exc_bad.value.code == "VALIDATION_FAILED"

    res_http_bad = await as_principal(srv_admin, aal_level=2).get(
        "/api/v1/admin/webhooks", headers={"X-KB-Scope-Workspace": "y" * 200}
    )
    assert res_http_bad.status_code == 400
    assert res_http_bad.json()["code"] == "VALIDATION_FAILED"

    # 2. Minimal ASGI Request without "headers" scope key and MagicMock fallback safely
    bare_req = Request({"type": "http", "method": "GET", "path": "/api/v1/admin/webhooks"})
    assert await resolve_scoped_workspace_id(bare_req, srv_ctx, factory) == ws_a_id
    assert (
        await resolve_scoped_workspace_id(
            cast("Request", SimpleNamespace(headers=None)), srv_ctx, factory
        )
        == ws_a_id
    )
    assert isinstance(get_settings(_make_request(app)), Settings)
    assert srv_ctx.actor_channel == "human"
    assert (
        PrincipalContext(
            principal_id=srv_ctx.principal_id,
            workspace_id=ws_a_id,
            agent_principal_id=uuid.uuid4(),
        ).actor_channel
        == "agent_delegated"
    )
    mock_req = MagicMock()
    assert await resolve_scoped_workspace_id(mock_req, srv_ctx, factory) == ws_a_id

    # 3. Concurrent mixed probes show zero cross-request context bleed
    ws_a_ctx = PrincipalContext(
        principal_id=ws_admin_a.id,
        workspace_id=ws_a_id,
        token_scopes=("session",),
        aal_level=2,
    )
    ws_b_ctx = PrincipalContext(
        principal_id=ws_admin_b.id,
        workspace_id=ws_b_id,
        token_scopes=("session",),
        aal_level=2,
    )

    async def _probe(ctx: PrincipalContext, hdr: str) -> str:
        try:
            await require_admin_aal2(_make_request(app, hdr), ctx)
        except ProblemException as exc:
            return f"err:{exc.code}"
        return "ok"

    results = await asyncio.gather(
        *[_probe(srv_ctx, ws_b_slug) for _ in range(4)],
        *[_probe(ws_a_ctx, ws_b_slug) for _ in range(4)],
        *[_probe(ws_b_ctx, ws_b_slug) for _ in range(4)],
        *[_probe(ws_a_ctx, str(ws_a_id)) for _ in range(4)],
    )
    assert results == (["ok"] * 4 + ["err:INSUFFICIENT_CAPABILITY"] * 4 + ["ok"] * 4 + ["ok"] * 4)
