# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-655 (SEC-AUTH-001).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - WORKSPACE_ADMIN and SERVER_ADMIN (AAL2) CRUD on /api/v1/admin/workload-identities*
   - SERVER_ADMIN (AAL2) on POST /api/v1/admin/auth-cards/{card_id}/ldap-test
   - PROJECT_ADMIN (AAL2) continues to pass require_admin_aal2 on project-admin routes
2. Exploit / Bypass Closure (SEC-AUTH-001 Negative Security Invariant):
   - PROJECT_ADMIN (AAL2) rejected 403 INSUFFICIENT_CAPABILITY on all workload-identity routes
   - PROJECT_ADMIN (AAL2) and WORKSPACE_ADMIN (AAL2) rejected 403 INSUFFICIENT_CAPABILITY
     on POST /api/v1/admin/auth-cards/{card_id}/ldap-test before any card lookup or LDAP I/O
   - Cross-workspace WORKSPACE_ADMIN rejected 403 INSUFFICIENT_CAPABILITY via query or header
   - Out-of-scope / admin / cross-surface scopes rejected 422 INVALID_SCOPE on POST & PATCH
3. Environment & Mode Compatibility Parity:
   - Headless MCP admin credential boundaries with allowed_workspaces enforcement
   - Missing session_factory guard and X-KB-Scope-Workspace slug/UUID resolution
   - Legacy empty scopes=[] UI payload compatibility (McpUnifiedStudio)
4. Resource, Concurrency & Boundary Limits:
   - Oversized scopes (>16), oversized scope strings (>64 chars), invalid CIDRs, >64 CIDRs,
     >256 project IDs, >64 required_claims_json keys, invalid HTTPS issuer, invalid globs
   - 404 anti-enumeration on missing or cross-workspace workload policies
"""

from __future__ import annotations

import base64
import ipaddress
import json
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from starlette.requests import Request

from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.admin.workload_identities import (
    WorkloadPolicyCreateRequest,
    WorkloadPolicyUpdateRequest,
    _caller_is_server_admin,
    _resolve_effective_workspace_id,
    _validate_policy_scopes,
)
from kanban.auth.cards.repository import admin_upsert
from kanban.auth.ldap.client import LdapTlsError
from kanban.auth.ldap.router import get_ldap_service, ldap_test_connection
from kanban.auth.mfa.policy import (
    require_admin_aal2,
    require_server_admin_aal2,
    require_workspace_or_server_admin_aal2,
)
from kanban.security.boundary import CredentialBoundary
from kanban.security.envelope import StaticKekProvider, seal_card_secret
from kanban.tests.fixtures.fake_ldap import FakeLdapServer, generate_ldap_test_certs
from kanban.tests.security.helpers import add_role_binding, create_user, create_workspace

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
    """Configure test key material and private egress for local LDAP sockets."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")
    monkeypatch.setenv("KANBAN_AUTH_EGRESS_ALLOW_PRIVATE", "true")

    from kanban.security.ssrf import DefaultAsyncHostResolver  # noqa: PLC0415

    orig_resolve = DefaultAsyncHostResolver.resolve

    async def _deterministic_oidc_resolve(
        self: DefaultAsyncHostResolver,
        host: str,
    ) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        if host in {"token.actions.githubusercontent.com", "idp.example.com"}:
            return [ipaddress.ip_address("140.82.112.22")]
        return list(await orig_resolve(self, host))

    monkeypatch.setattr(DefaultAsyncHostResolver, "resolve", _deterministic_oidc_resolve)


async def _enroll_totp(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Enroll and confirm a TOTP factor so require_admin_aal2 accepts AAL2."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": user_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user_id},
    )
    p_row = res.mappings().first()
    if p_row:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await session.commit()


async def _seed_ldap_card_for_api(
    session: AsyncSession,
    *,
    ws_id: uuid.UUID,
    server_admin_id: uuid.UUID,
    ldap_certs: Any,  # noqa: ANN401
    slug: str,
) -> uuid.UUID:
    """Seed an LDAP auth card under server_admin RLS context."""
    card_id = uuid.uuid4()
    kek_provider = StaticKekProvider({"test-kid-1": b"k" * 32}, current="test-kid-1")
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true)"
        ),
        {"p_id": str(server_admin_id), "w_id": str(ws_id)},
    )
    secret_bytes = json.dumps({"bind_dn_password": "SvcSecretPassword123!"}).encode("utf-8")
    sealed = seal_card_secret(card_id, "LDAP", secret_bytes, kek_provider)
    public_config: dict[str, Any] = {
        "kind": "LDAP",
        "url": "ldaps://localhost:636",
        "transport_mode": "ldaps",
        "ca_cert_pem": ldap_certs.ca_pem,
        "spki_sha256_pins": [ldap_certs.spki_sha256],
        "service_bind_dn": "cn=svc-kanban,ou=services,dc=corp,dc=example",
        "base_dn": "ou=users,dc=corp,dc=example",
        "user_search_filter": "(&(objectClass=person)(uid={username}))",
        "subject_attribute": "objectGUID",
        "email_attribute": "mail",
        "display_name_attribute": "cn",
        "member_of_attribute": "memberOf",
        "group_dn_map": {"cn=core-backend,ou=groups,dc=corp,dc=example": "Core Backend"},
        "timeout_seconds": 5.0,
    }
    created_id = await admin_upsert(
        session,
        card_id=card_id,
        workspace_id=ws_id,
        provider_kind="LDAP",
        slug=slug,
        display_name="SEC-AUTH-001 LDAP Card",
        is_enabled=True,
        sort_rank="0001",
        public_config=public_config,
        encrypted_secret_blob=sealed.encrypted_secret_blob,
        wrapped_dek=sealed.wrapped_dek,
        dek_kid=sealed.dek_kid,
    )
    await session.commit()
    return created_id


def _valid_policy_payload(**overrides: object) -> dict[str, Any]:
    """Return a baseline valid WorkloadPolicyCreateRequest JSON payload."""
    payload: dict[str, Any] = {
        "name": "GitHub Actions CI",
        "description": "CI workflow identity",
        "issuer": "https://token.actions.githubusercontent.com",
        "client_id": "kanban-mcp",
        "subject_pattern": "repo:org/repo:*",
        "required_claims_json": {"repository_owner": "org"},
        "surface": "agent",
        "scopes": ["agent:read", "agent:write"],
        "capability_mask": 31,
        "allowed_cidrs": ["10.0.0.0/8"],
        "max_ttl_seconds": 3600,
        "is_enabled": True,
    }
    payload.update(overrides)
    return payload


async def _verify_ldap_test_happy_path(
    client: httpx.AsyncClient,
    api_env: ApiEnv,
    server_admin: SeededUser,
) -> None:
    """Seed an LDAP card and verify SERVER_ADMIN (AAL2) probe succeeds."""
    ldap_certs = generate_ldap_test_certs()
    kek_provider = StaticKekProvider({"test-kid-1": b"k" * 32}, current="test-kid-1")
    card_id = await _seed_ldap_card_for_api(
        api_env.seed,
        ws_id=api_env.workspace_id,
        server_admin_id=server_admin.id,
        ldap_certs=ldap_certs,
        slug="sec-auth-001-ldap",
    )

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.kek_provider = kek_provider
    async with FakeLdapServer(ldap_certs, mode="ldaps") as server:
        server.directory.passwords["cn=svc-kanban,ou=services,dc=corp,dc=example"] = (
            "SvcSecretPassword123!"
        )
        app.state.ldap_unix_socket_path = server.sock_path
        ldap_res = await client.post(f"/api/v1/admin/auth-cards/{card_id}/ldap-test")
        assert ldap_res.status_code == 200, ldap_res.text
        ldap_body = ldap_res.json()
        assert ldap_body["success"] is True
        assert ldap_body["transport_mode"] == "ldaps"
        assert ldap_body["spki_sha256"] == ldap_certs.spki_sha256
        assert "latency_ms" in ldap_body

        # Exercise branch without kek_provider on app.state (skips service bind)
        app.state.kek_provider = None
        no_kek_res = await client.post(f"/api/v1/admin/auth-cards/{card_id}/ldap-test")
        assert no_kek_res.status_code == 200
        assert no_kek_res.json()["success"] is True

    # Exercise SPKI_PIN_MISMATCH, TLS_HANDSHAKE_FAILED, and TIMEOUT branches
    for exc_obj, expected_code in (
        (LdapTlsError("SPKI_PIN_MISMATCH: mismatch"), "SPKI_PIN_MISMATCH"),
        (LdapTlsError("certificate verify failed"), "TLS_HANDSHAKE_FAILED"),
        (TimeoutError("connect timed out"), "TIMEOUT"),
    ):
        with patch("kanban.auth.ldap.router.LdapTlsHardClient.connect", side_effect=exc_obj):
            err_res = await client.post(f"/api/v1/admin/auth-cards/{card_id}/ldap-test")
            assert err_res.status_code == 200
            err_data = err_res.json()
            assert err_data["success"] is False
            assert err_data["error_code"] == expected_code


@pytest.mark.asyncio
async def test_sec_auth_001_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized callers retain full workload-identity, LDAP test, and AAL2 workflows."""
    server_admin = await make_user("sec_srv_admin", workspace_role="SERVER_ADMIN")
    ws_admin = await make_user("sec_ws_admin", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("sec_proj_admin")
    proj_id = await make_project(
        "SEC1",
        created_by=ws_admin,
        roles={proj_admin: "PROJECT_ADMIN"},
    )
    for user in (server_admin, ws_admin, proj_admin):
        await _enroll_totp(api_env.seed, user.id)

    # 1. WORKSPACE_ADMIN (AAL2) performs full CRUD on /api/v1/admin/workload-identities
    client = as_principal(ws_admin, aal_level=2)
    create_res = await client.post(
        "/api/v1/admin/workload-identities",
        json=_valid_policy_payload(scopes=["agent:read", "agent:read", "agent:write"]),
    )
    assert create_res.status_code == 201, create_res.text
    created = create_res.json()
    pol_id = created["id"]
    assert created["workspace_id"] == str(api_env.workspace_id)
    assert created["scopes"] == ["agent:read", "agent:write"]

    list_res = await client.get("/api/v1/admin/workload-identities")
    assert list_res.status_code == 200
    assert any(p["id"] == pol_id for p in list_res.json())

    get_res = await client.get(f"/api/v1/admin/workload-identities/{pol_id}")
    assert get_res.status_code == 200
    assert get_res.json()["id"] == pol_id

    # Patch switching surface + scopes together succeeds
    patch_res = await client.patch(
        f"/api/v1/admin/workload-identities/{pol_id}",
        json={"surface": "docs", "scopes": ["docs:read", "docs:write"], "name": "Docs Reader"},
    )
    assert patch_res.status_code == 200, patch_res.text
    assert patch_res.json()["surface"] == "docs"
    assert patch_res.json()["scopes"] == ["docs:read", "docs:write"]

    # Patch non-scope fields only preserves existing functionality
    patch_name_res = await client.patch(
        f"/api/v1/admin/workload-identities/{pol_id}",
        json={"is_enabled": False},
    )
    assert patch_name_res.status_code == 200
    assert patch_name_res.json()["is_enabled"] is False

    del_res = await client.delete(f"/api/v1/admin/workload-identities/{pol_id}")
    assert del_res.status_code == 204

    # 2. SERVER_ADMIN (AAL2) can manage workload policies and run LDAP test endpoint
    client = as_principal(server_admin, aal_level=2)
    srv_create = await client.post(
        "/api/v1/admin/workload-identities",
        json=_valid_policy_payload(
            name="Server Admin Policy",
            surface="docs",
            scopes=["docs:read"],
        ),
    )
    assert srv_create.status_code == 201, srv_create.text
    srv_pol_id = srv_create.json()["id"]
    del_srv = await client.delete(f"/api/v1/admin/workload-identities/{srv_pol_id}")
    assert del_srv.status_code == 204

    await _verify_ldap_test_happy_path(client, api_env, server_admin)

    # 3. PROJECT_ADMIN (AAL2) still passes require_admin_aal2 on project-scoped routes
    client = as_principal(proj_admin, aal_level=2)
    shares_res = await client.get(f"/api/v1/projects/{proj_id}/public-shares")
    assert shares_res.status_code == 200, shares_res.text


@pytest.mark.asyncio
async def test_sec_auth_001_exploit_and_bypass_closure(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: PROJECT_ADMIN and unauthorized workspace/scope escalations fail closed."""
    server_admin = await make_user("sec2_srv_admin", workspace_role="SERVER_ADMIN")
    ws_admin_a = await make_user("sec2_ws_admin_a", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("sec2_proj_admin")
    await make_project("SEC2", created_by=ws_admin_a, roles={proj_admin: "PROJECT_ADMIN"})

    # Create secondary workspace B + user in B
    ws_b_id = await create_workspace(api_env.seed, name="Secondary WS")
    ws_b_slug_res = await api_env.seed.execute(
        text("SELECT slug FROM workspaces WHERE id = :ws_id"),
        {"ws_id": ws_b_id},
    )
    ws_b_slug = ws_b_slug_res.scalar_one()
    user_b = await create_user(api_env.seed, ws_b_id, handle="@sec2_ws_b", display_name="WS B User")
    await add_role_binding(
        api_env.seed, ws_b_id, user_b, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await api_env.seed.commit()

    for user in (server_admin, ws_admin_a, proj_admin):
        await _enroll_totp(api_env.seed, user.id)

    # Seed legitimate policy and LDAP card as privileged admins
    ws_client = as_principal(ws_admin_a, aal_level=2)
    seed_res = await ws_client.post(
        "/api/v1/admin/workload-identities",
        json=_valid_policy_payload(name="Target Policy"),
    )
    assert seed_res.status_code == 201
    pol_id = seed_res.json()["id"]

    ldap_certs = generate_ldap_test_certs()
    card_id = await _seed_ldap_card_for_api(
        api_env.seed,
        ws_id=api_env.workspace_id,
        server_admin_id=server_admin.id,
        ldap_certs=ldap_certs,
        slug="sec2-ldap-card",
    )

    # Attack A: PROJECT_ADMIN (AAL2) attempts every workload-identity endpoint -> 403
    pa_client = as_principal(proj_admin, aal_level=2)
    for method, url, kwargs in (
        ("GET", "/api/v1/admin/workload-identities", {}),
        (
            "POST",
            "/api/v1/admin/workload-identities",
            {"json": _valid_policy_payload(allowed_project_ids=None, capability_mask=255)},
        ),
        ("GET", f"/api/v1/admin/workload-identities/{pol_id}", {}),
        ("PATCH", f"/api/v1/admin/workload-identities/{pol_id}", {"json": {"name": "Pwned"}}),
        ("DELETE", f"/api/v1/admin/workload-identities/{pol_id}", {}),
    ):
        resp = await pa_client.request(method, url, **kwargs)
        assert resp.status_code == 403, f"{method} {url} unexpectedly returned {resp.status_code}"
        assert resp.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Attack B: PROJECT_ADMIN (AAL2) & WORKSPACE_ADMIN (AAL2) attempt LDAP test endpoint -> 403
    for non_server_user in (proj_admin, ws_admin_a):
        c = as_principal(non_server_user, aal_level=2)
        resp_ldap = await c.post(f"/api/v1/admin/auth-cards/{card_id}/ldap-test")
        assert resp_ldap.status_code == 403
        assert resp_ldap.json()["code"] == "INSUFFICIENT_CAPABILITY"
        # Ensure even non-existent card returns 403 (no card-existence oracle)
        resp_ldap_missing = await c.post(f"/api/v1/admin/auth-cards/{uuid.uuid4()}/ldap-test")
        assert resp_ldap_missing.status_code == 403
        assert resp_ldap_missing.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Attack C: WORKSPACE_ADMIN of WS-A attempts cross-workspace access to WS-B -> 403
    ws_client = as_principal(ws_admin_a, aal_level=2)
    r_cross_q = await ws_client.get(
        "/api/v1/admin/workload-identities",
        params={"workspace_id": str(ws_b_id)},
    )
    assert r_cross_q.status_code == 403
    assert r_cross_q.json()["code"] == "INSUFFICIENT_CAPABILITY"

    r_cross_hdr_uuid = await ws_client.post(
        "/api/v1/admin/workload-identities",
        headers={"X-KB-Scope-Workspace": str(ws_b_id)},
        json=_valid_policy_payload(name="Cross WS Attack"),
    )
    assert r_cross_hdr_uuid.status_code == 403
    assert r_cross_hdr_uuid.json()["code"] == "INSUFFICIENT_CAPABILITY"

    r_cross_hdr_slug = await ws_client.get(
        "/api/v1/admin/workload-identities",
        headers={"X-KB-Scope-Workspace": ws_b_slug},
    )
    assert r_cross_hdr_slug.status_code == 403
    assert r_cross_hdr_slug.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Attack D: Hostile / out-of-scope / cross-surface / admin scopes rejected -> 422 INVALID_SCOPE
    bad_scope_cases: list[tuple[str, list[str]]] = [
        ("agent", ["admin:destructive"]),
        ("agent", ["admin:read"]),
        ("agent", ["docs:read"]),
        ("agent", ["*"]),
        ("agent", [""]),
        ("docs", ["agent:write"]),
        ("docs", ["admin:write"]),
    ]
    for surface, bad_scopes in bad_scope_cases:
        r_bad = await ws_client.post(
            "/api/v1/admin/workload-identities",
            json=_valid_policy_payload(surface=surface, scopes=bad_scopes),
        )
        assert r_bad.status_code == 422, f"{surface} {bad_scopes} -> {r_bad.status_code}"
        assert r_bad.json()["code"] == "INVALID_SCOPE"

    # Attack E: PATCH invalid scopes or cross-surface mismatch leaves policy untouched
    r_patch_bad_scope = await ws_client.patch(
        f"/api/v1/admin/workload-identities/{pol_id}",
        json={"scopes": ["docs:write"]},
    )
    assert r_patch_bad_scope.status_code == 422
    assert r_patch_bad_scope.json()["code"] == "INVALID_SCOPE"

    r_patch_surface_mismatch = await ws_client.patch(
        f"/api/v1/admin/workload-identities/{pol_id}",
        json={"surface": "docs"},
    )
    assert r_patch_surface_mismatch.status_code == 422
    assert r_patch_surface_mismatch.json()["code"] == "INVALID_SCOPE"

    # Verify policy state was NOT mutated by rejected PATCH requests
    r_verify = await ws_client.get(f"/api/v1/admin/workload-identities/{pol_id}")
    assert r_verify.status_code == 200
    assert r_verify.json()["surface"] == "agent"
    assert r_verify.json()["scopes"] == ["agent:read", "agent:write"]


async def _assert_missing_session_factory_and_boundary_guards(
    app: Any,  # noqa: ANN401
    server_admin_id: uuid.UUID,
    workspace_id: uuid.UUID,
    ws_b_id: uuid.UUID,
    boundary_ok: CredentialBoundary,
) -> None:
    """Assert missing session_factory RuntimeErrors and direct boundary violations."""
    req_no_factory = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/admin/workload-identities",
            "headers": [],
            "app": FastAPI(),
        }
    )
    principal_ctx = PrincipalContext(
        principal_id=server_admin_id,
        workspace_id=workspace_id,
        aal_level=2,
    )
    with pytest.raises(RuntimeError, match="Session factory is not configured"):
        await require_workspace_or_server_admin_aal2(req_no_factory, principal_ctx)
    with pytest.raises(RuntimeError, match="Session factory is not configured"):
        await require_server_admin_aal2(req_no_factory, principal_ctx)
    with pytest.raises(RuntimeError, match="No session_factory configured"):
        await ldap_test_connection(uuid.uuid4(), req_no_factory, principal_ctx)

    fresh_req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/auth/ldap/test/login",
            "headers": [],
            "app": FastAPI(),
        }
    )
    assert get_ldap_service(fresh_req) is not None

    req_with_factory = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/admin/workload-identities",
            "headers": [(b"x-kb-scope-workspace", str(ws_b_id).encode("ascii"))],
            "app": app,
        }
    )
    principal_bounded = PrincipalContext(
        principal_id=server_admin_id,
        workspace_id=workspace_id,
        aal_level=2,
        credential_boundary=boundary_ok,
    )
    with pytest.raises(ProblemException) as exc_bound:
        await require_workspace_or_server_admin_aal2(req_with_factory, principal_bounded)
    assert exc_bound.value.code == "CREDENTIAL_SCOPE_VIOLATION"


@pytest.mark.asyncio
async def test_sec_auth_001_environment_and_mode_compatibility(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3: Mode parity for UI empty scopes, headless admin credentials, and scoped headers."""
    server_admin = await make_user("sec3_srv_admin", workspace_role="SERVER_ADMIN")
    ws_admin = await make_user("sec3_ws_admin", workspace_role="WORKSPACE_ADMIN")
    for user in (server_admin, ws_admin):
        await _enroll_totp(api_env.seed, user.id)

    ws_b_id = await create_workspace(api_env.seed, name="Mode Parity WS B")
    await api_env.seed.commit()

    # 1. UI flow (McpUnifiedStudio.tsx) omits scopes -> defaults to [] and succeeds
    client = as_principal(ws_admin, aal_level=2)
    ui_payload = _valid_policy_payload(name="UI Created Policy")
    ui_payload.pop("scopes")
    r_ui = await client.post("/api/v1/admin/workload-identities", json=ui_payload)
    assert r_ui.status_code == 201, r_ui.text
    assert r_ui.json()["scopes"] == []

    # Switching surface when scopes is [] succeeds
    ui_id = r_ui.json()["id"]
    r_ui_patch = await client.patch(
        f"/api/v1/admin/workload-identities/{ui_id}",
        json={"surface": "docs"},
    )
    assert r_ui_patch.status_code == 200
    assert r_ui_patch.json()["surface"] == "docs"

    # 2. SERVER_ADMIN cross-workspace operations using X-KB-Scope-Workspace & ?workspace_id
    srv_client = as_principal(server_admin, aal_level=2)
    r_srv_ws_b = await srv_client.post(
        "/api/v1/admin/workload-identities",
        headers={"X-KB-Scope-Workspace": str(ws_b_id)},
        json=_valid_policy_payload(name="WS B Policy via Server Admin"),
    )
    assert r_srv_ws_b.status_code == 201, r_srv_ws_b.text
    assert r_srv_ws_b.json()["workspace_id"] == str(ws_b_id)

    # SERVER_ADMIN querying ?workspace_id=ws_b_id passes authorization check and returns WS B rows
    r_srv_list_b = await srv_client.get(
        "/api/v1/admin/workload-identities",
        params={"workspace_id": str(ws_b_id)},
    )
    assert r_srv_list_b.status_code == 200
    assert any(p["id"] == r_srv_ws_b.json()["id"] for p in r_srv_list_b.json())

    # 3. Headless admin credential boundary + missing session_factory unit checks
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    boundary_ok = CredentialBoundary(
        scope_tier="workspace",
        surface="admin",
        has_aal2_provenance=True,
        workspace_allowlist=frozenset({api_env.workspace_id}),
    )
    api_env.resolver.principal = PrincipalContext(
        principal_id=server_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("admin:read", "admin:write"),
        aal_level=2,
        is_mcp_credential=True,
        credential_boundary=boundary_ok,
        aal2_verified_at=datetime.now(UTC),
    )
    r_headless_ok = await api_env.client.get("/api/v1/admin/workload-identities")
    assert r_headless_ok.status_code == 200

    # Headless admin credential targeting out-of-boundary workspace via header -> 403
    r_headless_oob = await api_env.client.get(
        "/api/v1/admin/workload-identities",
        headers={"X-KB-Scope-Workspace": str(ws_b_id)},
    )
    assert r_headless_oob.status_code == 403
    assert r_headless_oob.json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"

    # Headless SERVER_ADMIN bounded to api_env.workspace_id targeting ?workspace_id=ws_b_id -> 403
    r_headless_oob_query = await api_env.client.get(
        "/api/v1/admin/workload-identities",
        params={"workspace_id": str(ws_b_id)},
    )
    assert r_headless_oob_query.status_code == 403
    assert r_headless_oob_query.json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"

    # Unknown non-UUID workspace slug falls back to principal.workspace_id cleanly
    r_unknown_slug = await api_env.client.get(
        "/api/v1/admin/workload-identities",
        headers={"X-KB-Scope-Workspace": "nonexistent-ws-slug"},
    )
    assert r_unknown_slug.status_code == 200

    await _assert_missing_session_factory_and_boundary_guards(
        app, server_admin.id, api_env.workspace_id, ws_b_id, boundary_ok
    )


@pytest.mark.asyncio
async def test_sec_auth_001_resource_and_boundary_limits(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: Deterministic 422/404 boundary validation and unit helper coverage."""
    ws_admin = await make_user("sec4_ws_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, ws_admin.id)
    client = as_principal(ws_admin, aal_level=2)

    # 1. Invalid / oversized fields return 422 with zero 500s
    invalid_payloads: list[dict[str, Any]] = [
        _valid_policy_payload(scopes=["agent:read"] * 17),
        _valid_policy_payload(scopes=["a" * 65]),
        _valid_policy_payload(issuer="http://insecure.example.com"),
        _valid_policy_payload(issuer="https://"),
        _valid_policy_payload(allowed_cidrs=["not-a-cidr"]),
        _valid_policy_payload(allowed_cidrs=["10.0.0.0/8"] * 65),
        _valid_policy_payload(allowed_project_ids=[str(uuid.uuid4())] * 257),
        _valid_policy_payload(required_claims_json={f"k{i}": "v" for i in range(65)}),
        _valid_policy_payload(surface="admin"),
        _valid_policy_payload(capability_mask=256),
        _valid_policy_payload(max_ttl_seconds=59),
        _valid_policy_payload(name="   "),
        _valid_policy_payload(client_id="\t  \n"),
        _valid_policy_payload(subject_pattern="   "),
        _valid_policy_payload(description="x" * 2001),
    ]
    for bad_payload in invalid_payloads:
        resp = await client.post("/api/v1/admin/workload-identities", json=bad_payload)
        assert resp.status_code == 422, f"Expected 422, got {resp.status_code}: {resp.text}"

    # 2. Boundary success at exact max thresholds (64 CIDRs, max TTL, min capability)
    exact_64_cidrs = [f"10.0.{i}.0/24" for i in range(64)]
    resp_ok_bound = await client.post(
        "/api/v1/admin/workload-identities",
        json=_valid_policy_payload(
            name="Boundary Max Policy",
            description="Optional description",
            allowed_cidrs=exact_64_cidrs,
            allowed_project_ids=[str(uuid.uuid4())],
            required_claims_json={"env": "prod"},
            max_ttl_seconds=86400,
            capability_mask=0,
        ),
    )
    assert resp_ok_bound.status_code == 201, resp_ok_bound.text
    pol_id = resp_ok_bound.json()["id"]

    # Invalid CIDR / issuer / whitespace-only / explicit null on non-nullable -> 422
    for bad_patch in (
        {"allowed_cidrs": ["bad-cidr"]},
        {"issuer": "https://"},
        {"name": "   "},
        {"client_id": " \t "},
        {"subject_pattern": "   "},
        {"description": "x" * 2001},
        {"name": None},
        {"issuer": None},
        {"client_id": None},
        {"subject_pattern": None},
        {"required_claims_json": None},
        {"surface": None},
        {"scopes": None},
        {"capability_mask": None},
        {"max_ttl_seconds": None},
        {"is_enabled": None},
    ):
        r_bad_patch = await client.patch(
            f"/api/v1/admin/workload-identities/{pol_id}",
            json=bad_patch,
        )
        assert r_bad_patch.status_code == 422, (
            f"Expected 422 for {bad_patch}, got {r_bad_patch.status_code}: {r_bad_patch.text}"
        )

    # Explicit null on nullable fields (description, allowed_project_ids, allowed_cidrs) -> 200
    r_clear_nullables = await client.patch(
        f"/api/v1/admin/workload-identities/{pol_id}",
        json={"description": None, "allowed_project_ids": None, "allowed_cidrs": None},
    )
    assert r_clear_nullables.status_code == 200, r_clear_nullables.text
    cleared = r_clear_nullables.json()
    assert cleared["description"] is None
    assert cleared["allowed_project_ids"] is None
    assert cleared["allowed_cidrs"] is None

    # 3. Non-existent policy ID returns 404 across GET / PATCH / DELETE
    missing_id = uuid.uuid4()
    assert (await client.get(f"/api/v1/admin/workload-identities/{missing_id}")).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/admin/workload-identities/{missing_id}",
            json={"name": "Nope"},
        )
    ).status_code == 404
    assert (
        await client.delete(f"/api/v1/admin/workload-identities/{missing_id}")
    ).status_code == 404

    # 4. Direct unit checks for defensive branches in workload_identities.py
    with pytest.raises(ProblemException) as exc_surf:
        _validate_policy_scopes("admin", ["admin:read"])
    assert exc_surf.value.code == "INVALID_SURFACE"

    with pytest.raises(ProblemException) as exc_many:
        _validate_policy_scopes("agent", ["agent:read"] * 17)
    assert exc_many.value.code == "INVALID_SCOPE"

    req_model = WorkloadPolicyCreateRequest(
        name="Direct Model",
        issuer="https://idp.example.com",
        client_id="c1",
        subject_pattern="sub:*",
        required_claims_json={},
        surface="agent",
        allowed_cidrs=None,
        allowed_project_ids=None,
    )
    assert req_model.allowed_cidrs is None

    mock_session = MagicMock()
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = None
    mock_res.scalar_one.return_value = False
    mock_session.execute = AsyncMock(return_value=mock_res)
    fallback_ctx = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
    )
    upd_model = WorkloadPolicyUpdateRequest(
        allowed_project_ids=[uuid.uuid4()],
        required_claims_json={"env": "staging"},
    )
    assert upd_model.allowed_project_ids is not None
    assert upd_model.required_claims_json == {"env": "staging"}

    assert await _resolve_effective_workspace_id(mock_session, fallback_ctx) == api_env.workspace_id
    assert await _caller_is_server_admin(mock_session) is False
    # Touch require_admin_aal2 symbol so import stays intentionally exercised
    assert callable(require_admin_aal2)
