# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""API & session-layer tests for KAN-789 (SEC-DBRLS-009, CWE-639).

Verifies:
1. Authorized cross-workspace SERVER_ADMIN and same-workspace header resolution.
2. Rejection (403 INSUFFICIENT_CAPABILITY) of cross-tenant X-KB-Scope-Workspace
   UUID and slug overrides in get_rls_session(), resolve_scoped_workspace_id(),
   and SessionCookieResolver bearer token resolution on /api/v1/admin/webhooks and
   /api/v1/admin/default-workflow-hooks.
"""

from __future__ import annotations

import base64
import uuid
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from starlette.requests import Request

from kanban.api.deps import get_rls_session, resolve_scoped_workspace_id
from kanban.api.problems import ProblemException
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.security.mcp_keys import McpIntrospectionResult
from kanban.tests.security.helpers import create_workspace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure local test key material for admin AAL2 tests."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _enroll_totp(session: AsyncSession, user_id: uuid.UUID) -> None:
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


@pytest.mark.asyncio
async def test_x_kb_scope_workspace_membership_enforced_across_api(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Cross-tenant X-KB-Scope-Workspace is blocked 403 while authorized scopes work."""
    ws_admin_a = await make_user("ws_admin_a_789", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("srv_admin_789", workspace_role="SERVER_ADMIN")
    for u in (ws_admin_a, srv_admin):
        await _enroll_totp(api_env.seed, u.id)

    ws_b_slug = f"victim-ws-{uuid.uuid4().hex[:6]}"
    ws_b_id = await create_workspace(api_env.seed, slug=ws_b_slug, name="Victim WS B")
    sub_b_id = uuid.uuid4()
    await api_env.seed.execute(
        text(
            "INSERT INTO webhook_subscriptions ("
            "  id, workspace_id, project_id, target_url, events, secret_ciphertext, created_by"
            ") VALUES ("
            "  :id, :ws, NULL, 'https://hooks.victim.org/events', ARRAY['issue.*'], :ct, :pid"
            ")"
        ),
        {"id": sub_b_id, "ws": ws_b_id, "ct": b"\x01\x02victim", "pid": srv_admin.id},
    )
    hook_b_id = uuid.uuid4()
    await api_env.seed.execute(
        text(
            "INSERT INTO default_workflow_hooks ("
            "  id, scope_kind, workspace_id, name, to_state_name, hook_kind, created_by"
            ") VALUES (:id, 'workspace', :ws, 'Victim Hook', 'Done', 'builtin', :pid)"
        ),
        {"id": hook_b_id, "ws": ws_b_id, "pid": srv_admin.id},
    )
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]

    # Positive SERVER_ADMIN cross-workspace read via X-KB-Scope-Workspace succeeds
    srv_client = as_principal(srv_admin, aal_level=2)
    r_srv_hk = await srv_client.get(
        "/api/v1/admin/default-workflow-hooks",
        params={"scope_kind": "workspace", "workspace_id": str(ws_b_id)},
        headers={"X-KB-Scope-Workspace": ws_b_slug},
    )
    assert r_srv_hk.status_code == 200, r_srv_hk.text
    assert any(row["id"] == str(hook_b_id) for row in r_srv_hk.json())

    # Attack 1: WORKSPACE_ADMIN of WS-A tries X-KB-Scope-Workspace: <ws_b_id> and <ws_b_slug>
    ws_a_client = as_principal(ws_admin_a, aal_level=2)
    for hdr_val in (str(ws_b_id), ws_b_slug):
        r_wh_get = await ws_a_client.get(
            f"/api/v1/admin/webhooks/{sub_b_id}",
            headers={"X-KB-Scope-Workspace": hdr_val},
        )
        assert r_wh_get.status_code == 403
        assert r_wh_get.json()["code"] == "INSUFFICIENT_CAPABILITY"

        r_wh_del = await ws_a_client.delete(
            f"/api/v1/admin/webhooks/{sub_b_id}",
            headers={"X-KB-Scope-Workspace": hdr_val},
        )
        assert r_wh_del.status_code == 403
        assert r_wh_del.json()["code"] == "INSUFFICIENT_CAPABILITY"

        r_hk_list = await ws_a_client.get(
            "/api/v1/admin/default-workflow-hooks",
            headers={"X-KB-Scope-Workspace": hdr_val},
        )
        assert r_hk_list.status_code == 403
        assert r_hk_list.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Parity: own workspace slug, whitespace-only header, and nonexistent slug succeed
    ws_a_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :ws"),
            {"ws": api_env.workspace_id},
        )
    ).scalar_one()
    for ok_hdr in (ws_a_slug, "   ", "unknown-ws-slug-999"):
        resp = await ws_a_client.get(
            "/api/v1/admin/webhooks",
            headers={"X-KB-Scope-Workspace": ok_hdr},
        )
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_resolver_and_deps_scope_membership_bounds(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify resolve_scoped_workspace_id, get_rls_session, and SessionCookieResolver bounds."""
    ws_admin_a = await make_user("ws_admin_res_789", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("srv_admin_res_789", workspace_role="SERVER_ADMIN")
    ws_b_slug = f"victim-res-{uuid.uuid4().hex[:6]}"
    ws_b_id = await create_workspace(api_env.seed, slug=ws_b_slug, name="Victim Res B")
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    as_principal(ws_admin_a, aal_level=2)
    principal_obj = api_env.resolver.principal
    assert principal_obj is not None

    req_empty = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/admin/webhooks",
            "headers": [],
            "app": app,
        }
    )
    resolved_own = await resolve_scoped_workspace_id(
        req_empty, principal_obj, app.state.session_factory
    )
    assert resolved_own == principal_obj.workspace_id

    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = ws_b_id
    mock_session.execute = AsyncMock(return_value=mock_result)

    class _MockFactory:
        def session(self, _ctx: object) -> MagicMock:
            cm = MagicMock()
            cm.__aenter__ = AsyncMock(return_value=mock_session)
            cm.__aexit__ = AsyncMock(return_value=False)
            return cm

    req_mock = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/admin/webhooks",
            "headers": [(b"x-kb-scope-workspace", str(ws_b_id).encode("ascii"))],
            "app": app,
        }
    )
    assert (
        await resolve_scoped_workspace_id(req_mock, principal_obj, _MockFactory())  # type: ignore[arg-type]
        == ws_b_id
    )

    bad_app = FastAPI()
    req_bad = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "app": bad_app})
    with pytest.raises(RuntimeError, match="RLS session factory is not configured"):
        await anext(get_rls_session(req_bad, principal_obj))

    resolver = SessionCookieResolver(MagicMock(), app.state.session_factory)
    intro_global_non_admin = McpIntrospectionResult(
        active=True,
        principal_id=ws_admin_a.id,
        workspace_id=None,
        scopes=["agent:read"],
        surface="agent",
        agent_principal_id=None,
        project_id=None,
        scope_tier="global",
        key_id=uuid.uuid4(),
        token_kind="api_key",  # noqa: S106
        owner_kind="user",
    )
    with patch(
        "kanban.security.mcp_keys.introspect_subject_token",
        new=AsyncMock(return_value=intro_global_non_admin),
    ):
        for target_hdr in (str(ws_b_id).encode("ascii"), ws_b_slug.encode("ascii")):
            req_bearer = Request(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/api/v1/issues",
                    "headers": [
                        (b"authorization", b"Bearer kb_agt_fake_token_12345"),
                        (b"x-kb-scope-workspace", target_hdr),
                    ],
                    "app": app,
                }
            )
            with pytest.raises(ProblemException) as exc_bearer:
                await resolver.resolve(req_bearer)
            assert exc_bearer.value.status == 403
            assert exc_bearer.value.code == "INSUFFICIENT_CAPABILITY"

        req_unknown_bearer = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/issues",
                "headers": [
                    (b"authorization", b"Bearer kb_agt_fake_token_12345"),
                    (b"x-kb-scope-workspace", b"unknown-bearer-slug"),
                ],
                "app": app,
            }
        )
        ctx_fallback = await resolver.resolve(req_unknown_bearer)
        assert ctx_fallback is not None

        intro_srv = McpIntrospectionResult(
            active=True,
            principal_id=srv_admin.id,
            workspace_id=None,
            scopes=["agent:read"],
            surface="agent",
            agent_principal_id=None,
            project_id=None,
            scope_tier="global",
            key_id=uuid.uuid4(),
            token_kind="api_key",  # noqa: S106
            owner_kind="user",
        )
        with patch(
            "kanban.security.mcp_keys.introspect_subject_token",
            new=AsyncMock(return_value=intro_srv),
        ):
            req_srv_bearer = Request(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/api/v1/issues",
                    "headers": [
                        (b"authorization", b"Bearer kb_agt_srv_token_12345"),
                        (b"x-kb-scope-workspace", ws_b_slug.encode("ascii")),
                    ],
                    "app": app,
                }
            )
            ctx_srv = await resolver.resolve(req_srv_bearer)
            assert ctx_srv is not None
            assert ctx_srv.workspace_id == ws_b_id

        # Workspace-bound bearer token ignores untrusted X-KB-Scope-Workspace in resolver
        intro_ws_bound = McpIntrospectionResult(
            active=True,
            principal_id=ws_admin_a.id,
            workspace_id=api_env.workspace_id,
            scopes=["agent:read"],
            surface="agent",
            agent_principal_id=None,
            project_id=None,
            scope_tier="workspace",
            key_id=uuid.uuid4(),
            token_kind="api_key",  # noqa: S106
            owner_kind="user",
        )
        with patch(
            "kanban.security.mcp_keys.introspect_subject_token",
            new=AsyncMock(return_value=intro_ws_bound),
        ):
            req_ws_bearer = Request(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/api/v1/issues",
                    "headers": [
                        (b"authorization", b"Bearer kb_agt_ws_token_12345"),
                        (b"x-kb-scope-workspace", str(ws_b_id).encode("ascii")),
                    ],
                    "app": app,
                }
            )
            ctx_ws = await resolver.resolve(req_ws_bearer)
            assert ctx_ws is not None
            assert ctx_ws.workspace_id == api_env.workspace_id
