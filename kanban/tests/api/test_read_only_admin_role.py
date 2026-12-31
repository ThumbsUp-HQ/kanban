# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Positive and negative tests for read-only ``admin:read`` role resolution (p6_71)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text
from starlette.requests import Request

from kanban.api.deps import PrincipalContext
from kanban.auth.mfa.policy import (
    build_read_only_admin_rls_context,
    has_read_only_admin_role,
)
from kanban.security.lemmas.primitives import CredentialBoundary

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _make_request(method: str = "GET", app: object | None = None) -> Request:
    scope: dict[str, object] = {
        "type": "http",
        "method": method,
        "path": "/api/v1/admin/security/lemmas",
        "headers": [],
        "app": app if app is not None else SimpleNamespace(state=SimpleNamespace()),
    }
    return Request(scope=scope)


def _admin_boundary(surface: str = "admin", mask: int = 1) -> CredentialBoundary:
    return CredentialBoundary(
        scope_tier="workspace",
        surface=surface,
        capability_mask=mask,
        has_aal2_provenance=True,
    )


@pytest.mark.asyncio
async def test_build_read_only_admin_rls_context_unit_matrix() -> None:
    """Verify build_read_only_admin_rls_context enforces method, scope, surface, and non-OBO."""
    ws_id = uuid.uuid4()
    pid = uuid.uuid4()

    # Positive: GET and HEAD with admin:read and surface=='admin'
    for method in ("GET", "HEAD"):
        p_ok = PrincipalContext(
            principal_id=pid,
            workspace_id=ws_id,
            token_scopes=("admin:read",),
            aal_level=2,
            credential_boundary=_admin_boundary("admin", mask=1),
        )
        ctx = build_read_only_admin_rls_context(
            _make_request(method), p_ok, target_workspace_id=ws_id
        )
        assert ctx is not None
        assert "admin:read" in ctx.token_scopes
        assert "admin:write" in ctx.token_scopes
        assert ctx.credential_boundary is not None
        assert ctx.credential_boundary.capability_mask & 64 == 64

    # Negative: mutating HTTP methods
    p_base = PrincipalContext(
        principal_id=pid,
        workspace_id=ws_id,
        token_scopes=("admin:read",),
        aal_level=2,
        credential_boundary=_admin_boundary("admin"),
    )
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert (
            build_read_only_admin_rls_context(
                _make_request(method), p_base, target_workspace_id=ws_id
            )
            is None
        )

    # Negative: non-admin:read scopes
    for bad_scopes in (("read",), ("agent:read",), ("write",), ("admin:write",)):
        p_bad_scope = PrincipalContext(
            principal_id=pid,
            workspace_id=ws_id,
            token_scopes=bad_scopes,
            aal_level=2,
            credential_boundary=_admin_boundary("admin"),
        )
        assert (
            build_read_only_admin_rls_context(
                _make_request("GET"), p_bad_scope, target_workspace_id=ws_id
            )
            is None
        )

    # Negative: non-admin surface
    for bad_surface in ("agent", "docs", "mcp"):
        p_bad_surface = PrincipalContext(
            principal_id=pid,
            workspace_id=ws_id,
            token_scopes=("admin:read",),
            aal_level=2,
            credential_boundary=_admin_boundary(bad_surface),
        )
        assert (
            build_read_only_admin_rls_context(
                _make_request("GET"), p_bad_surface, target_workspace_id=ws_id
            )
            is None
        )

    # Reject agent_principal_id or ephemeral_project_id (OBO / agent / ephemeral)
    p_agent = PrincipalContext(
        principal_id=pid,
        workspace_id=ws_id,
        token_scopes=("admin:read",),
        aal_level=2,
        agent_principal_id=uuid.uuid4(),
        credential_boundary=_admin_boundary("admin"),
    )
    assert (
        build_read_only_admin_rls_context(_make_request("GET"), p_agent, target_workspace_id=ws_id)
        is None
    )

    p_eph = PrincipalContext(
        principal_id=pid,
        workspace_id=ws_id,
        token_scopes=("admin:read",),
        aal_level=2,
        ephemeral_project_id=uuid.uuid4(),
        credential_boundary=_admin_boundary("admin"),
    )
    assert (
        build_read_only_admin_rls_context(_make_request("GET"), p_eph, target_workspace_id=ws_id)
        is None
    )

    # Negative: missing session_factory on app.state returns False
    assert (
        await has_read_only_admin_role(
            _make_request("GET"),
            p_base,
            allowed_roles=("SERVER_ADMIN",),
            target_workspace_id=ws_id,
        )
        is False
    )


@pytest.mark.asyncio
@pytest.mark.committed_db
async def test_admin_read_only_routes_positive_and_negative(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Verify admin:read succeeds on GET lemmas/receipts/repo-bindings and fails on writes."""
    admin = await make_user("ro_admin", workspace_role="SERVER_ADMIN")
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": admin.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res_totp = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": admin.id},
    )
    p_row = res_totp.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()
    await make_project("ROA", created_by=admin)
    proj_key = "ROA"
    now = datetime.now(UTC)

    def _set_admin_principal(
        scopes: tuple[str, ...],
        *,
        surface: str = "admin",
        agent_principal_id: uuid.UUID | None = None,
        ephemeral_project_id: uuid.UUID | None = None,
    ) -> None:
        api_env.resolver.principal = PrincipalContext(
            principal_id=admin.id,
            workspace_id=api_env.workspace_id,
            token_scopes=scopes,
            aal_level=2,
            aal2_verified_at=now,
            is_server_admin=True,
            agent_principal_id=agent_principal_id,
            ephemeral_project_id=ephemeral_project_id,
            credential_boundary=CredentialBoundary(
                scope_tier="global",
                surface=surface,
                workspace_allowlist=frozenset({api_env.workspace_id}),
                project_allowlist=frozenset(),
                capability_mask=255,
                has_aal2_provenance=True,
            ),
        )

    # Positive: admin:read on GET /admin/security/lemmas, /receipts, /projects/{p}/repo-bindings
    _set_admin_principal(("admin:read",))
    r_lemmas = await api_env.client.get("/api/v1/admin/security/lemmas")
    assert r_lemmas.status_code == 200

    r_receipts = await api_env.client.get("/api/v1/admin/security/lemmas/receipts")
    assert r_receipts.status_code == 200

    r_bindings = await api_env.client.get(f"/api/v1/projects/{proj_key}/repo-bindings")
    assert r_bindings.status_code == 200
    assert isinstance(r_bindings.json(), list)

    # Negative: admin:read MUST fail closed on POST/DELETE mutations
    r_verify = await api_env.client.post("/api/v1/admin/security/lemmas/verify")
    assert r_verify.status_code == 403

    r_bind_post = await api_env.client.post(
        f"/api/v1/projects/{proj_key}/repo-bindings",
        json={
            "slug": "r1",
            "remote_url": "https://github.com/example/repo.git",
            "access_mode": "bare_git_tools",
        },
    )
    assert r_bind_post.status_code in (403, 404)

    r_bind_del = await api_env.client.delete(
        f"/api/v1/projects/{proj_key}/repo-bindings/{uuid.uuid4()}"
    )
    assert r_bind_del.status_code in (403, 404)

    # Negative: read, agent:read, write, non-admin surface, and OBO/agent fail closed on GETs
    for bad_scopes in (("read",), ("agent:read",), ("write",)):
        _set_admin_principal(bad_scopes)
        assert (await api_env.client.get("/api/v1/admin/security/lemmas")).status_code == 403
        assert (
            await api_env.client.get(f"/api/v1/projects/{proj_key}/repo-bindings")
        ).status_code in (403, 404)

    _set_admin_principal(("admin:read",), surface="agent")
    assert (await api_env.client.get("/api/v1/admin/security/lemmas")).status_code == 403
    assert (await api_env.client.get(f"/api/v1/projects/{proj_key}/repo-bindings")).status_code in (
        403,
        404,
    )

    _set_admin_principal(("admin:read",), agent_principal_id=uuid.uuid4())
    assert (await api_env.client.get("/api/v1/admin/security/lemmas")).status_code == 403
    assert (await api_env.client.get(f"/api/v1/projects/{proj_key}/repo-bindings")).status_code in (
        403,
        404,
    )
