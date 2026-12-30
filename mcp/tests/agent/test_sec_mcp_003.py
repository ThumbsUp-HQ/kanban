# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for KAN-679 (SEC-MCP-003, CWE-613).

Validates that Workload Identity Federation JWTs and OAuth JWTs cannot bypass:
1. /internal/v1/mcp/introspect JTI revocation checks (with bounded 15s cache).
2. Audience URL binding (expected_surface_url / origin + surface parity).
3. Non-empty issuer verification even when *_PUBLIC_* environment variables are unset.
4. Valid UUID jti enforcement and fail-closed admin-surface isolation.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from joserfc import jwt
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Route

from kanban.oauth.jwt import OAuthTokenError, _get_signing_eckey, verify_access_token
from kanban.security.mcp_keys import introspect_subject_token
from mcp.app import create_mcp_app
from mcp.auth import DEFAULT_CACHE_TTL_S, IntrospectionCache, McpAuthMiddleware
from mcp.internal_client import KanbanApiClient
from mcp.registry import Surface, ToolRegistry, ToolSpec
from mcp.scoping import Capability
from mcp.settings import McpSettings

_TEST_BASE_URL = "http://test"
_PUBLIC_ENV_KEYS = (
    "KB_PUBLIC_ORIGIN",
    "KANBAN_PUBLIC_ORIGIN",
    "KB_PUBLIC_BASE_URL",
    "KANBAN_PUBLIC_BASE_URL",
)


if TYPE_CHECKING:
    from collections.abc import AsyncIterator

_CREATED_INTERNAL_CLIENTS: list[KanbanApiClient] = []


@pytest.fixture(autouse=True)
async def _cleanup_internal_clients() -> AsyncIterator[None]:
    """Deterministically close KanbanApiClient instances created during each test."""
    _CREATED_INTERNAL_CLIENTS.clear()
    try:
        yield
    finally:
        while _CREATED_INTERNAL_CLIENTS:
            client = _CREATED_INTERNAL_CLIENTS.pop()
            await client.aclose()


@pytest.fixture(autouse=True)
def _setup_test_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test key material and clear public origin env vars."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv(
        "KANBAN_MASTER_KEK",
        base64.urlsafe_b64encode(b"a" * 32).decode("ascii").rstrip("="),
    )
    monkeypatch.setenv(
        "KANBAN_AUTH_PEPPER",
        base64.urlsafe_b64encode(b"b" * 32).decode("ascii").rstrip("="),
    )
    monkeypatch.setenv(
        "KANBAN_SESSION_HMAC_KEY",
        base64.urlsafe_b64encode(b"c" * 32).decode("ascii").rstrip("="),
    )
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-sec-mcp-003")
    for env_key in _PUBLIC_ENV_KEYS:
        monkeypatch.delenv(env_key, raising=False)


def _mint_jwt(**opts: object) -> str:
    """Mint an ES256 JWT with configurable claims for security testing."""
    eckey, kid = _get_signing_eckey()
    now = int(time.time())
    surface = str(opts.get("surface", "agent"))
    scopes = opts.get("scopes")
    scope_list = (
        [str(s) for s in scopes]
        if isinstance(scopes, list)
        else [f"{surface}:read", f"{surface}:write"]
    )
    ttl_val = opts.get("ttl_seconds", 600)
    ttl_seconds = int(ttl_val) if isinstance(ttl_val, (int, float)) else 600
    cap_val = opts.get("capability_mask", 255)
    cap_mask = int(cap_val) if isinstance(cap_val, (int, float)) else 255

    claims: dict[str, Any] = {
        "sub": str(opts.get("sub", "user-workload-003")),
        "surface": surface,
        "scope": " ".join(scope_list),
        "client_id": "workload-client-003",
        "ws": str(opts.get("workspace_id") or uuid.uuid4()),
        "iat": now - 5,
        "exp": now + ttl_seconds,
        "token_kind": str(opts.get("kind", "workload")),
        "capability_mask": cap_mask,
    }
    if opts.get("include_iss", True):
        claims["iss"] = opts.get("issuer", _TEST_BASE_URL)
    if opts.get("include_aud", True):
        claims["aud"] = opts.get("audience", f"{_TEST_BASE_URL}/mcp/{surface}")
    if opts.get("include_jti", True):
        jti_raw = opts.get("jti", "__AUTO__")
        claims["jti"] = str(uuid.uuid4()) if jti_raw == "__AUTO__" else jti_raw
    ws_slug = opts.get("workspace_slug")
    if ws_slug is not None:
        claims["ws_slug"] = ws_slug
    allowed_projects = opts.get("allowed_projects")
    if isinstance(allowed_projects, list):
        claims["allowed_project_ids"] = allowed_projects
        claims["allowed_projects"] = allowed_projects
    return jwt.encode({"alg": "ES256", "typ": "JWT", "kid": kid}, claims, eckey)


def _build_mcp_test_app(
    *,
    surface: Surface = Surface.AGENT,
    revoked_jtis: set[str] | None = None,
    introspect_calls: list[dict[str, Any]] | None = None,
    settings: McpSettings | None = None,
    cache: IntrospectionCache | None = None,
) -> McpAuthMiddleware:
    """Build an in-process MCP ASGI app with a simulated /internal/v1/mcp/introspect backend."""
    revoked = revoked_jtis if revoked_jtis is not None else set()
    calls = introspect_calls if introspect_calls is not None else []
    eff_settings = settings or McpSettings(mode="standalone_inprocess", auth_enabled=True)

    reg = ToolRegistry(surface)

    async def _echo_tool(_args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True}

    read_name = "read_ticket" if surface == Surface.AGENT else "read_doc"
    reg.register(
        ToolSpec(
            name=read_name,
            description="Read operation",
            surface=surface,
            input_schema={"type": "object"},
            handler=_echo_tool,
        )
    )

    def _transport_handler(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content.decode("utf-8"))
        calls.append(payload)
        tok = str(payload.get("token") or "")
        claims = verify_access_token(tok)
        jti_val = str(claims.get("jti") or "")
        if jti_val in revoked:
            return httpx.Response(200, json={"active": False})
        proj_raw = claims.get("allowed_project_ids") or claims.get("allowed_projects") or []
        proj_uuids = [str(p) for p in proj_raw if _is_uuid(str(p))]
        proj_keys = [str(p).upper() for p in proj_raw if not _is_uuid(str(p))]
        ws_val = claims.get("ws")
        tier = "project" if (proj_uuids or proj_keys) else ("workspace" if ws_val else "server")
        return httpx.Response(
            200,
            json={
                "active": True,
                "key_id": jti_val,
                "principal_id": claims.get("sub"),
                "workspace_id": ws_val,
                "workspace_slug": claims.get("ws_slug"),
                "surface": claims.get("surface"),
                "scopes": str(claims.get("scope") or "").split(),
                "token_kind": claims.get("token_kind", "workload"),
                "scope_tier": tier,
                "allowed_projects": proj_uuids or None,
                "allowed_project_ids": proj_uuids or None,
                "allowed_project_keys": proj_keys or None,
                "capability_mask": int(claims.get("capability_mask", 255)),
                "allowed_cidrs": claims.get("allowed_cidrs"),
            },
        )

    internal_client = KanbanApiClient(
        eff_settings,
        transport=httpx.MockTransport(_transport_handler),
    )
    _CREATED_INTERNAL_CLIENTS.append(internal_client)

    inner_settings = McpSettings(mode="standalone_inprocess", auth_enabled=False)
    kwargs: dict[str, Any] = {"settings": inner_settings, "kanban_app": None}
    if surface == Surface.AGENT:
        kwargs["agent_registry"] = reg
    elif surface == Surface.DOCS:
        kwargs["docs_registry"] = reg
    else:
        kwargs["admin_registry"] = reg

    base_app = create_mcp_app(**kwargs)
    return McpAuthMiddleware(
        base_app,
        surface=surface,
        internal_client=internal_client,
        settings=eff_settings,
        cache=cache if cache is not None else IntrospectionCache(),
    )


def _is_uuid(raw: str) -> bool:
    """Return True when raw parses as a UUID."""
    try:
        uuid.UUID(raw)
    except ValueError:
        return False
    return True


def _init_rpc_body(req_id: int = 1) -> dict[str, Any]:
    """Return a minimal MCP initialize JSON-RPC request body."""
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "sec-mcp-003-test", "version": "1.0"},
        },
    }


def _mock_async_session(*, jti_revoked: bool = False) -> AsyncMock:
    """Create an AsyncMock database session for direct introspect_subject_token unit tests."""
    session = AsyncMock()

    async def _execute(stmt: object, _params: dict[str, Any] | None = None) -> MagicMock:
        sql_text = str(stmt)
        res = MagicMock()
        if "check_oauth_token_status" in sql_text:
            res.first.return_value = (jti_revoked,)
        elif "resolve_workspace_slug" in sql_text:
            res.scalar_one_or_none.return_value = "kanban"
        else:
            res.scalar_one_or_none.return_value = ["KANBA"]
        return res

    session.execute.side_effect = _execute
    return session


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid workload and scoped OAuth JWTs route through introspection and succeed."""
    origin = "https://k.example.test"
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", origin)
    calls: list[dict[str, Any]] = []
    app = _build_mcp_test_app(surface=Surface.AGENT, introspect_calls=calls)

    workload_tok = _mint_jwt(
        issuer=origin,
        audience=f"{origin}/mcp/agent",
        surface="agent",
        kind="workload",
        capability_mask=int(Capability.VIEW),
    )

    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
        resp = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {workload_tok}"},
            json=_init_rpc_body(1),
        )
        assert resp.status_code == 200
        assert "mcp-session-id" in resp.headers
        assert len(calls) == 1
        assert calls[0]["surface"] == "agent"
        assert calls[0]["token"] == workload_tok

        # Also invoke a read tool to verify end-to-end tool dispatch under workload JWT
        sess_id = resp.headers["mcp-session-id"]
        call_resp = await client.post(
            "/mcp/agent",
            headers={
                "Authorization": f"Bearer {workload_tok}",
                "Mcp-Session-Id": sess_id,
            },
            json={
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {"name": "read_ticket", "arguments": {}},
            },
        )
        assert call_resp.status_code == 200

        # Scoped OAuth JWT with workspace suffix in aud also continues to pass
        oauth_tok = _mint_jwt(
            issuer=origin,
            audience=f"{origin}/mcp/agent/w/acme",
            surface="agent",
            kind="oauth",
            sub=str(uuid.uuid4()),
            workspace_slug="acme",
            scopes=["agent:read"],
        )
        resp_oauth = await client.post(
            "/mcp/agent/w/acme",
            headers={"Authorization": f"Bearer {oauth_tok}"},
            json=_init_rpc_body(2),
        )
        assert resp_oauth.status_code == 200
        assert len(calls) == 2

    # Direct introspect_subject_token positive parity with UUID allowlist resolved to keys
    wl_key_tok = _mint_jwt(
        issuer=origin,
        audience=f"{origin}/mcp/agent",
        surface="agent",
        kind="workload",
        sub=str(uuid.uuid4()),
        workspace_id=str(uuid.uuid4()),
        allowed_projects=[str(uuid.uuid4())],
    )
    res = await introspect_subject_token(
        _mock_async_session(jti_revoked=False),
        wl_key_tok,
        surface="agent",
    )
    assert res.active is True
    assert res.token_kind == "workload"
    assert res.scope_tier == "project"
    assert res.allowed_project_keys == ["KANBA"]


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-MCP-003, CWE-613)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2a_middleware_jwt_revocation_aud_iss_bypass_closure() -> None:
    """Revoked JTI, mismatched audience, unset-env issuer mismatch, and bad JTI fail closed."""
    revoked_jti = str(uuid.uuid4())
    calls: list[dict[str, Any]] = []
    app = _build_mcp_test_app(
        surface=Surface.AGENT,
        revoked_jtis={revoked_jti},
        introspect_calls=calls,
    )

    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(transport=transport, base_url=_TEST_BASE_URL) as client:
        # Revoked JTI (jti_revoked=True) MUST be rejected via /internal/v1/mcp/introspect
        r_revoked = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {_mint_jwt(jti=revoked_jti)}"},
            json=_init_rpc_body(10),
        )
        assert r_revoked.status_code == 401
        assert len(calls) == 1

        # Attacker-controlled aud URL (same surface claim, wrong origin) -> 403 before DB call
        r_bad_aud = await client.post(
            "/mcp/agent",
            headers={
                "Authorization": (
                    f"Bearer {_mint_jwt(audience='https://evil.attacker.example/mcp/agent')}"
                )
            },
            json=_init_rpc_body(11),
        )
        assert r_bad_aud.status_code == 403
        assert r_bad_aud.json()["error"] == "SURFACE_KEY_MISMATCH"
        assert len(calls) == 1

        r_cross_aud = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {_mint_jwt(audience=f'{_TEST_BASE_URL}/mcp/docs')}"},
            json=_init_rpc_body(12),
        )
        assert r_cross_aud.status_code == 403
        assert r_cross_aud.json()["error"] == "SURFACE_KEY_MISMATCH"

        # Missing aud claim -> 403 SURFACE_KEY_MISMATCH
        r_no_aud = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {_mint_jwt(include_aud=False)}"},
            json=_init_rpc_body(12),
        )
        assert r_no_aud.status_code == 403
        assert r_no_aud.json()["error"] == "SURFACE_KEY_MISMATCH"

        # Non-workload OAuth token with mismatched aud surface -> 403 SURFACE_KEY_MISMATCH
        oauth_docs_aud = _mint_jwt(kind="oauth", audience=f"{_TEST_BASE_URL}/mcp/docs")
        r_oauth_aud = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {oauth_docs_aud}"},
            json=_init_rpc_body(13),
        )
        assert r_oauth_aud.status_code == 403
        assert r_oauth_aud.json()["error"] == "SURFACE_KEY_MISMATCH"

        # Unset *_PUBLIC_* env vars MUST NOT disable iss verification
        for bad_iss_tok in (
            _mint_jwt(issuer="https://rogue-issuer.example"),
            _mint_jwt(include_iss=False),
            _mint_jwt(include_jti=False),
            _mint_jwt(jti="not-a-valid-uuid"),
        ):
            r_fail = await client.post(
                "/mcp/agent",
                headers={"Authorization": f"Bearer {bad_iss_tok}"},
                json=_init_rpc_body(13),
            )
            assert r_fail.status_code == 401

    # Host-header spoofing from untrusted peer cannot forge expected_issuer/aud
    untrusted_transport = httpx.ASGITransport(app=app, client=("203.0.113.42", 54321))
    spoofed_tok = _mint_jwt(
        issuer="https://evil.spoofed.example",
        audience="https://evil.spoofed.example/mcp/agent",
    )
    async with httpx.AsyncClient(
        transport=untrusted_transport, base_url="https://evil.spoofed.example"
    ) as spoof_client:
        r_spoof = await spoof_client.post(
            "/mcp/agent",
            headers={
                "Host": "evil.spoofed.example",
                "Authorization": f"Bearer {spoofed_tok}",
            },
            json=_init_rpc_body(17),
        )
        assert r_spoof.status_code == 401


@pytest.mark.asyncio
async def test_case_2b_direct_verify_and_introspect_bypass_closure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """verify_access_token and introspect_subject_token enforce strict iss/aud/jti invariants."""
    sample_tok = _mint_jwt(
        issuer="https://k.example.test",
        audience="https://k.example.test/mcp/agent",
    )
    with pytest.raises(OAuthTokenError):
        verify_access_token(sample_tok, expected_issuer="", require_issuer=True)
    with pytest.raises(OAuthTokenError) as exc_aud_empty:
        verify_access_token(sample_tok, expected_surface_url="")
    assert exc_aud_empty.value.code == "SURFACE_KEY_MISMATCH"
    with pytest.raises(OAuthTokenError):
        verify_access_token(sample_tok, expected_issuer=None, require_issuer=True)

    no_aud_tok = _mint_jwt(include_aud=False)
    with pytest.raises(OAuthTokenError) as exc_no_aud:
        verify_access_token(no_aud_tok, require_audience=True)
    assert exc_no_aud.value.code == "SURFACE_KEY_MISMATCH"

    # DB-backed jti_revoked check rejects revoked workload JTI
    revoked_res = await introspect_subject_token(
        _mock_async_session(jti_revoked=True),
        _mint_jwt(jti=str(uuid.uuid4())),
        surface="agent",
    )
    assert revoked_res.active is False

    # Missing JTI in workload JWT fails closed (never skips revocation lookup)
    missing_jti_res = await introspect_subject_token(
        _mock_async_session(jti_revoked=False),
        _mint_jwt(include_jti=False),
        surface="agent",
    )
    assert missing_jti_res.active is False

    # Configured public origin rejects mismatched aud origin & admin workload tokens
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://k.example.test")
    mismatch_res = await introspect_subject_token(
        _mock_async_session(jti_revoked=False),
        _mint_jwt(
            issuer="https://k.example.test",
            audience="https://other.example.test/mcp/agent",
        ),
        surface="agent",
    )
    assert mismatch_res.active is False
    assert mismatch_res.reason == "SURFACE_KEY_MISMATCH"

    admin_wl_res = await introspect_subject_token(
        _mock_async_session(jti_revoked=False),
        _mint_jwt(
            issuer="https://k.example.test",
            audience="https://k.example.test/mcp/admin",
            surface="admin",
        ),
        surface="admin",
    )
    assert admin_wl_res.active is False
    assert admin_wl_res.reason == "SURFACE_KEY_MISMATCH"

    # Workload JWT with same origin but extra path suffix in aud fails exact workload aud check
    extra_suffix_res = await introspect_subject_token(
        _mock_async_session(jti_revoked=False),
        _mint_jwt(
            issuer="https://k.example.test",
            audience="https://k.example.test/mcp/agent/w/acme",
            surface="agent",
        ),
        surface="agent",
    )
    assert extra_suffix_res.active is False
    assert extra_suffix_res.reason == "SURFACE_KEY_MISMATCH"

    # Explicit expected_surface_url mismatch in introspect_subject_token
    explicit_aud_res = await introspect_subject_token(
        _mock_async_session(jti_revoked=False),
        _mint_jwt(
            issuer="https://k.example.test",
            audience="https://k.example.test/mcp/agent",
            surface="agent",
        ),
        surface="agent",
        expected_issuer="https://k.example.test",
        expected_surface_url="https://k.example.test/mcp/docs",
    )
    assert explicit_aud_res.active is False
    assert explicit_aud_res.reason == "SURFACE_KEY_MISMATCH"


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_3_environment_and_mode_compatibility_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify standalone, mtls/trusted-proxy, allowed_origins, and stdio Origin-less parity."""
    proxy_origin = "https://proxy.kanban.local"
    app_proxy = _build_mcp_test_app(
        surface=Surface.DOCS,
        settings=McpSettings(mode="mtls", auth_enabled=True),
    )
    proxy_tok = _mint_jwt(
        issuer=proxy_origin,
        audience=f"{proxy_origin}/mcp/docs",
        surface="docs",
    )
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "127.0.0.1/32")
    monkeypatch.setenv("KB_ALLOWED_HOSTS", "proxy.kanban.local")
    transport_proxy = httpx.ASGITransport(app=app_proxy, client=("127.0.0.1", 44321))
    async with httpx.AsyncClient(transport=transport_proxy, base_url=proxy_origin) as c:
        resp = await c.post(
            "/mcp/docs",
            headers={
                "Authorization": f"Bearer {proxy_tok}",
                "X-Forwarded-Proto": "https",
                "X-Forwarded-Host": "proxy.kanban.local",
            },
            json=_init_rpc_body(20),
        )
        assert resp.status_code == 200
    monkeypatch.delenv("KB_TRUSTED_PROXIES", raising=False)
    monkeypatch.delenv("KB_ALLOWED_HOSTS", raising=False)

    monkeypatch.setenv("KANBAN_PUBLIC_BASE_URL", "https://edge.kanban.local")
    edge_tok = _mint_jwt(
        issuer="https://edge.kanban.local",
        audience="https://edge.kanban.local/mcp/agent",
        surface="agent",
    )
    app_edge = _build_mcp_test_app(
        surface=Surface.AGENT,
        settings=McpSettings(
            mode="standalone_inprocess",
            auth_enabled=True,
            allowed_origins=["https://edge.kanban.local"],
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_edge, client=("127.0.0.1", 9999)),
        base_url="https://edge.kanban.local",
    ) as c_edge:
        resp_edge = await c_edge.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {edge_tok}"},
            json=_init_rpc_body(21),
        )
        assert resp_edge.status_code == 200

    admin_tok = _mint_jwt(
        issuer="https://edge.kanban.local",
        audience="https://edge.kanban.local/mcp/admin",
        surface="admin",
    )
    app_admin = _build_mcp_test_app(surface=Surface.ADMIN)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_admin, client=("127.0.0.1", 9999)),
        base_url="https://edge.kanban.local",
    ) as c_adm:
        resp_adm = await c_adm.post(
            "/mcp/admin",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json=_init_rpc_body(22),
        )
        assert resp_adm.status_code == 403
        assert resp_adm.json()["error"] == "SURFACE_KEY_MISMATCH"

    # Helper origin and resource URL edge branches (without public env vars)
    for key in _PUBLIC_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("KB_TRUSTED_PROXIES", raising=False)
    monkeypatch.delenv("KANBAN_TRUSTED_PROXIES", raising=False)
    assert app_proxy._is_trusted_proxy_peer(None) is False  # noqa: SLF001
    assert app_proxy._is_trusted_proxy_peer({"client": ("testclient", 1)}) is False  # noqa: SLF001
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "*")
    assert app_proxy._is_trusted_proxy_peer({"client": ("198.51.100.1", 1)}) is False  # noqa: SLF001
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "127.0.0.1/32")
    assert app_proxy._is_trusted_proxy_peer({"client": ("bad-ip", 1)}) is False  # noqa: SLF001
    assert app_proxy._resolve_jwt_expected_origin(headers=None, scope=None).startswith(  # noqa: SLF001
        "https://"
    )
    assert app_proxy._resolve_jwt_expected_origin(  # noqa: SLF001
        headers=Headers({}), scope={"client": ("127.0.0.1", 1)}
    ).startswith("https://")
    assert app_proxy._resolve_jwt_expected_origin(  # noqa: SLF001
        headers=Headers({"host": "bad host/slash"}), scope={"client": ("127.0.0.1", 1)}
    ).startswith("https://")
    assert app_proxy._extract_surface_from_resource_url("https://h/other") is None  # noqa: SLF001
    assert app_proxy._extract_surface_from_resource_url("https://h/mcp") == "agent"  # noqa: SLF001
    assert app_proxy._extract_surface_from_resource_url("https://h/mcp/w/acme") == "agent"  # noqa: SLF001
    assert app_proxy._extract_surface_from_resource_url("https://h/mcp/bad/seg") is None  # noqa: SLF001


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_resource_concurrency_and_boundary_limits() -> None:
    """Verify 15s introspection cache bounded by exp, eviction on revoke, and concurrency."""
    now_box = [time.time()]

    def _clock() -> float:
        return now_box[0]

    cache = IntrospectionCache(time_provider=_clock)
    revoked_jtis: set[str] = set()
    calls: list[dict[str, Any]] = []
    app = _build_mcp_test_app(
        surface=Surface.AGENT,
        revoked_jtis=revoked_jtis,
        introspect_calls=calls,
        cache=cache,
    )

    jti_val = str(uuid.uuid4())
    tok = _mint_jwt(jti=jti_val, ttl_seconds=60)

    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(transport=transport, base_url=_TEST_BASE_URL) as client:
        r1 = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {tok}"},
            json=_init_rpc_body(30),
        )
        assert r1.status_code == 200
        assert len(calls) == 1

        now_box[0] += DEFAULT_CACHE_TTL_S - 1.0
        r2 = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {tok}"},
            json=_init_rpc_body(31),
        )
        assert r2.status_code == 200
        assert len(calls) == 1

        revoked_jtis.add(jti_val)
        now_box[0] += 2.0
        r3 = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {tok}"},
            json=_init_rpc_body(32),
        )
        assert r3.status_code == 401
        assert len(calls) == 2

        valid_toks = [_mint_jwt() for _ in range(10)]
        revoked_batch_jtis = [str(uuid.uuid4()) for _ in range(10)]
        revoked_jtis.update(revoked_batch_jtis)
        revoked_toks = [_mint_jwt(jti=j) for j in revoked_batch_jtis]

        async def _send(token_str: str, idx: int) -> int:
            resp = await client.post(
                "/mcp/agent",
                headers={"Authorization": f"Bearer {token_str}"},
                json=_init_rpc_body(100 + idx),
            )
            return resp.status_code

        results = await asyncio.gather(
            *[_send(t, i) for i, t in enumerate(valid_toks)],
            *[_send(t, 20 + i) for i, t in enumerate(revoked_toks)],
        )
        assert results[:10] == [200] * 10
        assert results[10:] == [401] * 10

    inner = Starlette(routes=[Route("/mcp/agent", lambda _r: JSONResponse({"ok": True}))])
    no_client_mw = McpAuthMiddleware(
        inner,
        surface=Surface.AGENT,
        internal_client=None,
        settings=McpSettings(mode="standalone_inprocess", auth_enabled=True),
        cache=IntrospectionCache(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=no_client_mw, client=("127.0.0.1", 12345)),
        base_url=_TEST_BASE_URL,
    ) as c_no_upstream:
        r_503 = await c_no_upstream.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {_mint_jwt()}"},
            json=_init_rpc_body(99),
        )
        assert r_503.status_code == 503
        assert r_503.json()["error"] == "UPSTREAM_UNAVAILABLE"
