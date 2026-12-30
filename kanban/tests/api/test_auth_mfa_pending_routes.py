# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security tests for exact allow_mfa_pending allowlist and enrollment parity (KAN-961)."""

from __future__ import annotations

import base64
import dataclasses
import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.requests import Request

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import (
    MFA_PENDING_ALLOWED_ROUTES,
    PrincipalContext,
    get_optional_principal,
    get_principal,
    is_mfa_pending_route_allowed,
)
from kanban.api.problems import ProblemException
from kanban.api.v1 import auth_mfa, auth_webauthn
from kanban.app import create_app
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, generate_csrf_token
from kanban.security.boundary import CredentialBoundary

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _configure_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))


class _StaticResolver:
    def __init__(self, principal: PrincipalContext) -> None:
        self._principal = principal

    async def resolve(self, request: Request) -> PrincipalContext | None:
        del request
        return self._principal


def _make_request(
    method: str,
    path: str,
    principal: PrincipalContext,
    *,
    raw_path: bytes | None = None,
    endpoint: object = None,
) -> Request:
    app = FastAPI()
    app.state.principal_resolver = _StaticResolver(principal)
    scope: dict[str, Any] = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
        "query_string": b"",
        "app": app,
    }
    if raw_path is not None:
        scope["raw_path"] = raw_path
    if endpoint is not None:
        scope["endpoint"] = endpoint
    return Request(scope)


async def _assert_kanban_app_force_rls(
    pg_worker_db: AsyncEngine,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AsyncEngine:
    """Create a non-superuser kanban_app engine and assert FORCE RLS is active."""
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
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

        for tbl in ("role_bindings", "webauthn_credentials", "local_admin_credentials"):
            force_rls = (
                await s.execute(
                    text(
                        "SELECT relforcerowsecurity FROM pg_class "
                        "WHERE relname = :tbl AND relnamespace = 'public'::regnamespace"
                    ),
                    {"tbl": tbl},
                )
            ).scalar_one()
            assert force_rls is True, f"{tbl} must enforce FORCE ROW LEVEL SECURITY"
    return app_engine


@pytest.mark.asyncio
async def test_mfa_pending_exact_allowlist_and_path_variant_bypass_blocked() -> None:
    """Verify exact (METHOD, path) allowlist and fail-closed path-variant handling."""
    pending = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        token_scopes=("session",),
        aal_level=1,
        mfa_pending=True,
    )

    # Every explicitly allowlisted (method, path) passes get_principal & get_optional_principal.
    for method, path in sorted(MFA_PENDING_ALLOWED_ROUTES):
        req = _make_request(method, path, pending, raw_path=path.encode("ascii"))
        assert is_mfa_pending_route_allowed(req) is True, f"{method} {path} should be allowed"
        assert await get_principal(req) is pending
        assert await get_optional_principal(req) is pending

    cred_id = uuid.uuid4()
    blocked_cases: list[tuple[str, str, bytes | None]] = [
        # Wrong HTTP methods on allowlisted paths
        ("GET", "/api/v1/auth/mfa/verify", None),
        ("DELETE", "/api/v1/auth/mfa/verify", None),
        ("GET", "/api/v1/auth/totp/enroll", None),
        ("GET", "/api/v1/auth/logout", None),
        ("POST", "/api/v1/auth/session", None),
        ("DELETE", "/api/v1/auth/me", None),
        # Removed broad prefix routes
        ("GET", "/api/v1/mfa/status", None),
        ("GET", "/api/v1/mfa/verify-view", None),
        ("POST", "/api/v1/auth/mfa/status", None),
        ("GET", "/api/v1/auth/mfa/status/", None),
        ("DELETE", "/api/v1/auth/mfa/totp", None),
        ("POST", "/api/v1/auth/mfa/recovery/regenerate", None),
        ("POST", "/api/v1/auth/mfa/recovery-codes/generate", None),
        ("GET", "/api/v1/auth/webauthn/credentials", None),
        ("PATCH", f"/api/v1/auth/webauthn/credentials/{cred_id}", None),
        ("DELETE", f"/api/v1/auth/webauthn/credentials/{cred_id}", None),
        ("POST", "/api/v1/auth/me/password", None),
        ("POST", "/api/v1/auth/aal2/touch", None),
        ("POST", "/api/v1/auth/aal2/drop", None),
        # Trailing-slash, double-slash, dot-segment, backslash, and encoded variants
        ("POST", "/api/v1/auth/mfa/verify/", None),
        ("POST", "/api/v1/auth/mfa//verify", None),
        ("POST", "/api/v1/auth/mfa/./verify", None),
        ("POST", "/api/v1/auth/mfa/status/../verify", None),
        ("POST", "/api/v1/auth/mfa/verify/..", None),
        ("POST", "/api/v1/auth/mfa/verify/.", None),
        ("POST", "/api/v1/auth/mfa\\verify", None),
        ("POST", "/api/v1/auth/mfa/%76erify", None),
        ("POST", "/api/v1/auth/mfa/verify", b"/api/v1/auth/mfa/%76erify"),
        ("POST", "/api/v1/auth/mfa/verify", b"/api/v1/auth/mfa/\xffverify"),
        ("GET", "/api/v1/auth/session/", None),
        ("POST", "/api/v1/auth/webauthn/register/options/", None),
    ]

    for method, path, raw_path in blocked_cases:
        req = _make_request(method, path, pending, raw_path=raw_path)
        assert is_mfa_pending_route_allowed(req) is False, f"{method} {path} must fail closed"
        with pytest.raises(ProblemException) as exc_info:
            await get_principal(req)
        assert exc_info.value.status == 401
        assert exc_info.value.code == "MFA_REQUIRED"

        opt_req = _make_request(method, path, pending, raw_path=raw_path)
        assert await get_optional_principal(opt_req) is None
        assert getattr(opt_req.state, "mfa_pending_principal", False) is True


def _collect_route_methods(
    found: list[tuple[str, str, object]],
    path: str,
    methods: object,
    endpoint: object,
) -> None:
    for method in methods or set():  # type: ignore[attr-defined]
        m_upper = str(method).upper()
        if m_upper not in {"HEAD", "OPTIONS"}:
            found.append((m_upper, path, endpoint))


def _iter_app_routes(app: FastAPI) -> list[tuple[str, str, object]]:
    """Collect (METHOD, path, endpoint) across top-level and _IncludedRouter entries."""
    found: list[tuple[str, str, object]] = []

    def _walk(routes: object, prefix: str = "") -> None:
        for route in routes:  # type: ignore[attr-defined]
            if hasattr(route, "effective_route_contexts") and callable(
                route.effective_route_contexts
            ):
                for ctx in route.effective_route_contexts():
                    _collect_route_methods(
                        found,
                        f"{prefix}{getattr(ctx, 'path', '')}",
                        getattr(ctx, "methods", set()),
                        getattr(ctx, "endpoint", None),
                    )
                continue
            full_path = f"{prefix}{getattr(route, 'path', '')}"
            sub_routes = getattr(route, "routes", None)
            if sub_routes:
                _walk(sub_routes, full_path)
                continue
            inner_routes = getattr(getattr(route, "app", None), "routes", None)
            if inner_routes is not None and not hasattr(route, "methods"):
                _walk(inner_routes, full_path)
                continue
            _collect_route_methods(
                found,
                full_path,
                getattr(route, "methods", set()),
                getattr(route, "endpoint", None),
            )

    _walk(app.routes)
    return found


def test_app_route_inventory_no_management_or_admin_route_allows_mfa_pending() -> None:
    """Audit live FastAPI routes so no admin/delete/rename/disable route allows mfa_pending."""
    app = create_app()
    registered_pairs: set[tuple[str, str]] = set()
    forbidden_allowed: list[tuple[str, str, str]] = []

    for m_upper, path, endpoint in _iter_app_routes(app):
        pair = (m_upper, path)
        registered_pairs.add(pair)
        ep_allows = bool(endpoint and getattr(endpoint, "allow_mfa_pending", False))
        in_allowlist = pair in MFA_PENDING_ALLOWED_ROUTES
        if not (ep_allows or in_allowlist):
            continue

        is_forbidden = (
            path.startswith(("/api/v1/admin", "/api/v1/auth/aal2"))
            or m_upper in {"DELETE", "PATCH", "PUT"}
            or "/credentials" in path
            or path == "/api/v1/auth/me/password"
            or "recovery/regenerate" in path
            or "recovery-codes/generate" in path
        )
        if is_forbidden:
            reason = "endpoint_flag" if ep_allows else "allowlist"
            forbidden_allowed.append((m_upper, path, reason))

    assert forbidden_allowed == [], f"Forbidden routes permit mfa_pending: {forbidden_allowed}"

    missing_from_app = MFA_PENDING_ALLOWED_ROUTES - registered_pairs
    assert missing_from_app == set(), f"Stale allowlist entries not registered: {missing_from_app}"


def _csrf_headers(client: httpx.AsyncClient, session_id: uuid.UUID) -> dict[str, str]:
    tok = generate_csrf_token(session_id, b"\x00" * 32)
    client.cookies.set(CSRF_COOKIE_NAME, tok)
    return {CSRF_HEADER_NAME: tok}


@pytest.mark.committed_db
async def test_mfa_pending_http_blocked_on_credential_management_under_kanban_app_rls(  # noqa: PLR0915
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mfa_pending sessions receive 401/403 on all management and re-enroll routes."""
    _configure_env_keys(monkeypatch)
    user = await make_user("pending_guard_user")
    cred_pk_id = uuid.uuid4()
    session_id = uuid.uuid4()

    # Seed 1 active TOTP factor and 1 WebAuthn credential under migrator/superuser session.
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {"p_id": user.id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
    )
    pending_totp = (
        (
            await api_env.seed.execute(
                text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"), {"p_id": user.id}
            )
        )
        .mappings()
        .first()
    )
    assert pending_totp is not None
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_confirm(:fid, 100)"), {"fid": pending_totp["id"]}
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO webauthn_credentials "
            "(id, principal_id, credential_id, public_key, sign_count, rp_id) "
            "VALUES (:id, :p_id, :cred_id, :pub_key, 0, 'testserver')"
        ),
        {
            "id": cred_pk_id,
            "p_id": user.id,
            "cred_id": uuid.uuid4().bytes,
            "pub_key": b"\xa5\x01\x02",
        },
    )
    await api_env.seed.commit()

    app_engine = await _assert_kanban_app_force_rls(pg_worker_db, user.workspace_id, user.id)
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    prev_factory = app.state.session_factory
    app.state.session_factory = RLSSessionFactory(app_engine)
    try:
        client = as_principal(user, aal_level=1)
        assert api_env.resolver.principal is not None
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal,
            session_id=session_id,
            mfa_pending=True,
            aal_level=1,
        )

        headers = _csrf_headers(client, session_id)
        # Credential listing, rename, delete, status, recovery regen, password change -> 401
        blocked_requests: list[tuple[str, str, dict[str, object] | None, dict[str, str] | None]] = [
            ("GET", "/api/v1/auth/webauthn/credentials", None, None),
            (
                "PATCH",
                f"/api/v1/auth/webauthn/credentials/{cred_pk_id}",
                {"nickname": "Renamed"},
                headers,
            ),
            ("DELETE", f"/api/v1/auth/webauthn/credentials/{cred_pk_id}", None, headers),
            ("DELETE", "/api/v1/auth/mfa/totp", None, headers),
            ("POST", "/api/v1/auth/mfa/recovery/regenerate", None, headers),
            ("POST", "/api/v1/auth/mfa/recovery-codes/generate", None, headers),
            ("POST", "/api/v1/auth/me/password", {"new_password": "NewPassword12345!"}, headers),
        ]
        for method, url, payload_opt, hdrs in blocked_requests:
            res = await client.request(method, url, json=payload_opt, headers=hdrs)
            assert res.status_code == 401, f"{method} {url} -> {res.status_code}: {res.text}"
            assert res.json()["code"] == "MFA_REQUIRED"

        # Aggregate MFA status remains accessible while mfa_pending (zero credential IDs/secrets).
        st_res = await client.get("/api/v1/auth/mfa/status")
        assert st_res.status_code == 200, st_res.text
        assert st_res.json()["totp_enabled"] is True
        assert st_res.json()["passkeys_count"] == 1

        # Trailing-slash variants fail closed (404 from router or 401 MFA_REQUIRED from deps).
        slash_requests: list[tuple[str, str, dict[str, object] | None, dict[str, str] | None]] = [
            ("GET", "/api/v1/auth/webauthn/credentials/", None, None),
            ("POST", "/api/v1/auth/mfa/verify/", {"method": "totp", "code": "000000"}, headers),
        ]
        for method, url, payload_opt, hdrs in slash_requests:
            res = await client.request(method, url, json=payload_opt, headers=hdrs)
            assert res.status_code in (401, 404), f"{method} {url} -> {res.status_code}"
            if res.status_code == 401:
                assert res.json()["code"] == "MFA_REQUIRED"

        # Re-enrollment over an already-enrolled account -> 403 AAL2_REQUIRED
        from kanban.auth.sessions.service import SessionService  # noqa: PLC0415

        prev_ss = getattr(app.state, "session_service", None)
        app.state.session_service = SessionService(b"s" * 32)
        try:
            for url, payload in (
                ("/api/v1/auth/mfa/totp/enroll", {}),
                ("/api/v1/auth/webauthn/register/options", {}),
                (
                    "/api/v1/auth/webauthn/register/verify",
                    {"credential": {"id": "fake", "rawId": "fake", "type": "public-key"}},
                ),
            ):
                res = await client.post(url, json=payload, headers=headers)
                assert res.status_code == 403, f"POST {url} -> {res.status_code}: {res.text}"
                assert res.json()["code"] == "AAL2_REQUIRED"
        finally:
            app.state.session_service = prev_ss

        # Direct handler defense-in-depth rejects mfa_pending without relying on get_principal.
        pending_principal = api_env.resolver.principal
        req = _make_request("GET", "/api/v1/auth/mfa/status", pending_principal)
        for coro in (
            auth_mfa.delete_totp(req, pending_principal),
            auth_mfa.regenerate_recovery_codes(req, pending_principal),
            auth_webauthn.list_credentials(req, pending_principal),
            auth_webauthn.rename_credential(
                cred_pk_id,
                auth_webauthn.WebauthnRenameRequest(nickname="x"),
                req,
                pending_principal,
            ),
            auth_webauthn.delete_credential(cred_pk_id, req, pending_principal),
        ):
            with pytest.raises(ProblemException) as exc_info:
                await coro
            assert exc_info.value.status == 401
            assert exc_info.value.code == "MFA_REQUIRED"
    finally:
        app.state.session_factory = prev_factory
        await app_engine.dispose()


@pytest.mark.committed_db
async def test_totp_enrollment_blocked_when_webauthn_already_enrolled_global_parity(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TOTP enrollment enforces global MFA existence parity with WebAuthn cross-domain guard."""
    _configure_env_keys(monkeypatch)
    user = await make_user("cross_domain_totp_guard")
    session_id = uuid.uuid4()

    # Enroll ONLY a WebAuthn passkey on a DIFFERENT rp_id (zero TOTP factors).
    await api_env.seed.execute(
        text(
            "INSERT INTO webauthn_credentials "
            "(id, principal_id, credential_id, public_key, sign_count, rp_id) "
            "VALUES (:id, :p_id, :cred_id, :pub_key, 0, 'other.example.invalid')"
        ),
        {
            "id": uuid.uuid4(),
            "p_id": user.id,
            "cred_id": uuid.uuid4().bytes,
            "pub_key": b"\xa5\x01\x02",
        },
    )
    await api_env.seed.commit()

    app_engine = await _assert_kanban_app_force_rls(pg_worker_db, user.workspace_id, user.id)
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    prev_factory = app.state.session_factory
    app.state.session_factory = RLSSessionFactory(app_engine)
    try:
        client = as_principal(user, aal_level=1)
        assert api_env.resolver.principal is not None

        headers = _csrf_headers(client, session_id)
        # 1. mfa_pending=True, AAL1 -> 403 AAL2_REQUIRED (cannot add rogue TOTP!)
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal,
            session_id=session_id,
            mfa_pending=True,
            aal_level=1,
        )
        r_pending = await client.post("/api/v1/auth/mfa/totp/enroll", headers=headers)
        assert r_pending.status_code == 403
        assert r_pending.json()["code"] == "AAL2_REQUIRED"

        # 2. AAL2 with missing aal2_verified_at -> 403 AAL2_STALE
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal,
            mfa_pending=False,
            aal_level=2,
            aal2_verified_at=None,
        )
        r_missing_ts = await client.post("/api/v1/auth/mfa/totp/enroll", headers=headers)
        assert r_missing_ts.status_code == 403
        assert r_missing_ts.json()["code"] == "AAL2_STALE"

        # 3. AAL2 with stale aal2_verified_at (> 900s) -> 403 AAL2_STALE
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal,
            aal2_verified_at=datetime.now(UTC) - timedelta(seconds=1000),
        )
        r_stale = await client.post("/api/v1/auth/mfa/totp/enroll", headers=headers)
        assert r_stale.status_code == 403
        assert r_stale.json()["code"] == "AAL2_STALE"

        # 4. AAL2 with fresh aal2_verified_at -> 200 OK
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal,
            aal2_verified_at=datetime.now(UTC),
        )
        r_ok = await client.post("/api/v1/auth/mfa/totp/enroll", headers=headers)
        assert r_ok.status_code == 200
        assert "otpauth_uri" in r_ok.json()
    finally:
        app.state.session_factory = prev_factory
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_human_session_required_on_totp_and_webauthn_enrollment() -> None:
    """Reject agent, token-auth, MCP, OBO, ephemeral, read-only, and sessionless callers."""
    ws_id = uuid.uuid4()
    pid = uuid.uuid4()
    sid = uuid.uuid4()
    boundary = CredentialBoundary(
        scope_tier="workspace",
        surface="agent",
        workspace_allowlist=frozenset({ws_id}),
        capability_mask=1,
        has_aal2_provenance=False,
    )
    bad_principals: list[Any] = [
        SimpleNamespace(
            principal_id=pid,
            workspace_id=ws_id,
            session_id=sid,
            is_agent=True,
            is_token_auth=False,
            is_agent_or_mcp_caller=False,
            principal_type="USER",
        ),
        SimpleNamespace(
            principal_id=pid,
            workspace_id=ws_id,
            session_id=sid,
            is_agent=False,
            is_token_auth=True,
            is_agent_or_mcp_caller=False,
            principal_type="USER",
        ),
        PrincipalContext(
            principal_id=pid,
            workspace_id=ws_id,
            session_id=sid,
            principal_type="AGENT",
        ),
        PrincipalContext(
            principal_id=pid,
            workspace_id=ws_id,
            session_id=sid,
            principal_type="SERVICE_PRINCIPAL",
        ),
        PrincipalContext(
            principal_id=pid,
            workspace_id=ws_id,
            session_id=sid,
            agent_principal_id=uuid.uuid4(),
        ),
        PrincipalContext(
            principal_id=pid,
            workspace_id=ws_id,
            session_id=sid,
            ephemeral_project_id=uuid.uuid4(),
        ),
        PrincipalContext(
            principal_id=pid,
            workspace_id=ws_id,
            session_id=sid,
            is_mcp_credential=True,
            credential_boundary=boundary,
        ),
        PrincipalContext(
            principal_id=pid,
            workspace_id=ws_id,
            session_id=sid,
            read_only=True,
        ),
    ]

    for bad in bad_principals:
        req = MagicMock()
        for coro in (
            auth_mfa.enroll_totp(req, bad),
            auth_mfa.confirm_totp(req, auth_mfa.TotpConfirmRequest(code="123456"), bad),
            auth_webauthn.register_options(req, bad),
            auth_webauthn.register_verify(req, bad),
        ):
            with pytest.raises(ProblemException) as exc_info:
                await coro
            assert exc_info.value.status == 403
            assert exc_info.value.code == "HUMAN_SESSION_REQUIRED"

    # Sessionless human principal fails closed with 401 on session-bound WebAuthn enrollment.
    sessionless = PrincipalContext(principal_id=pid, workspace_id=ws_id, session_id=None)
    req_sl = MagicMock()
    for coro in (
        auth_webauthn.register_options(req_sl, sessionless),
        auth_webauthn.register_verify(req_sl, sessionless),
    ):
        with pytest.raises(ProblemException) as exc_info:
            await coro
        assert exc_info.value.status == 401
        assert exc_info.value.code == "UNAUTHENTICATED"


@pytest.mark.asyncio
async def test_validate_enrollment_id_binding_and_status_branches() -> None:
    """Cover _validate_enrollment_id_binding and _methods_from_status_row fail-closed paths."""
    sid = uuid.uuid4()
    pid = uuid.uuid4()
    pending = PrincipalContext(
        principal_id=pid,
        workspace_id=uuid.uuid4(),
        session_id=sid,
        aal_level=1,
        mfa_pending=True,
    )

    class _FakeResult:
        def __init__(self, row: object) -> None:
            self._row = row

        def mappings(self) -> _FakeResult:
            return self

        def first(self) -> object:
            return self._row

        def scalar_one_or_none(self) -> object:
            return self._row

    class _FakeDb:
        def __init__(self, results: list[object]) -> None:
            self._results = iter(results)

        async def execute(self, *_args: object, **_kwargs: object) -> _FakeResult:
            return _FakeResult(next(self._results))

    for eid in ("", "x" * 65, "not-a-uuid", str(uuid.uuid4())):
        with pytest.raises(ProblemException) as exc_info:
            await auth_mfa._validate_enrollment_id_binding(  # noqa: SLF001
                _FakeDb([]),  # type: ignore[arg-type]
                pending,
                eid,
            )
        assert exc_info.value.code == "INVALID_ENROLLMENT_ID"

    # Real DB session meta missing or already elevated -> 403 INVALID_ENROLLMENT_ID
    for db_results in ([None], [{"id": sid, "aal_level": 2}], [{"id": sid, "aal_level": 1}, None]):
        with pytest.raises(ProblemException) as exc_info:
            await auth_mfa._validate_enrollment_id_binding(  # noqa: SLF001
                _FakeDb(db_results),  # type: ignore[arg-type]
                pending,
                str(sid),
            )
        assert exc_info.value.code == "INVALID_ENROLLMENT_ID"

    # Valid pending session + pending TOTP factor passes cleanly
    await auth_mfa._validate_enrollment_id_binding(  # noqa: SLF001
        _FakeDb([{"id": sid, "aal_level": 1}, uuid.uuid4()]),  # type: ignore[arg-type]
        pending,
        str(sid),
    )

    # _methods_from_status_row handles recovery-only and empty rows cleanly
    assert auth_mfa._methods_from_status_row(  # noqa: SLF001
        {
            "has_active_totp": False,
            "webauthn_credential_count": 0,
            "domain_webauthn_credential_count": 0,
            "unused_recovery_codes": 3,
        }
    ) == (False, 0, ["recovery"], "recovery")
    assert auth_mfa._methods_from_status_row(None) == (False, 0, [], "totp")  # noqa: SLF001
