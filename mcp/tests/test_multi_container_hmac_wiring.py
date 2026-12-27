# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Multi-container mcp-server wiring: internal_hmac transport and zero-MASTER_KEK JWKS auth.

Covers McpSettings.mode, KanbanApiClient internal_hmac (http over app_net, signed
X-KB-Internal-Auth as mcp-gateway, no redirects), the /api/v1/internal/mcp/introspect
allowlist, KANBAN_SERVICE_KEY_FILE subkey loading, the bounded kid-keyed JWKS cache, and
McpAuthMiddleware ES256 verification without MASTER_KEK.
"""

from __future__ import annotations

import base64
import json
import os
import time
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from joserfc import jwt
from starlette.responses import JSONResponse

from kanban.api.problems import ProblemException
from kanban.oauth.jwt import (
    MAX_JWKS_VERIFY_TOKEN_BYTES,
    OAuthTokenError,
    _get_signing_eckey,
    get_jwks,
    import_public_jwks_key,
    peek_unverified_jwt_kid,
    verify_access_token,
)
from kanban.security.keys import KeyMaterialError, derive_subkey
from kanban.security.service_auth import (
    create_internal_service_auth_header,
    derive_internal_service_key,
)
from mcp.auth import McpAuthMiddleware, resolve_introspect_path
from mcp.errors import KbMcpError
from mcp.internal_client import (
    INTERNAL_HMAC_INTROSPECT_PATH,
    MAX_JWKS_RESPONSE_BYTES,
    KanbanApiClient,
)
from mcp.jwks_cache import MAX_CACHED_KEYS, REFRESH_COOLDOWN_S, JwksKeyCache
from mcp.registry import Surface
from mcp.settings import McpSettings

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.requests import Request as StarletteRequest
    from starlette.types import Receive, Scope, Send

_KEK = b"k" * 32
_ORIGIN = "http://mcp.test"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _full_key_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide MASTER_KEK so tests can MINT tokens; individual tests then drop it."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KANBAN_SERVICE_KEY_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(_KEK))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


def _mint(*, surface: str = "agent", extra_header: dict[str, Any] | None = None) -> str:
    key, kid = _get_signing_eckey()
    header = {"alg": "ES256", "typ": "JWT", "kid": kid, **(extra_header or {})}
    now = int(time.time())
    claims = {
        "iss": _ORIGIN,
        "sub": "svc",
        "aud": f"{_ORIGIN}/mcp/{surface}",
        "surface": surface,
        "scope": f"{surface}:read",
        "client_id": "c",
        "ws": str(uuid.uuid4()),
        "jti": str(uuid.uuid4()),
        "iat": now - 5,
        "exp": now + 600,
        "token_kind": "workload",
    }
    return jwt.encode(header, claims, key)


def _drop_master_kek(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("KANBAN_MASTER_KEK", "KANBAN_AUTH_PEPPER", "KANBAN_SESSION_HMAC_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("KB_MASTER_KEK_B64", raising=False)


def _write_service_key(tmp_path: Path, principal: str = "mcp-gateway") -> Path:
    path = tmp_path / "service_key"
    path.write_text(_b64(derive_subkey(_KEK, f"internal-service-v2/{principal}")), encoding="utf-8")
    return path


def _hmac_settings(**kw: Any) -> McpSettings:  # noqa: ANN401
    return McpSettings(
        mode="internal_hmac",
        kanban_api_base_url="http://kanban-api:8000",
        **kw,
    )


# ---------------------------------------------------------------------------
# Settings and client construction
# ---------------------------------------------------------------------------


def test_settings_accept_internal_hmac_mode_and_reject_unknown() -> None:
    """Settings accept internal hmac mode and reject unknown."""
    assert McpSettings(mode="internal_hmac").mode == "internal_hmac"
    with pytest.raises(ValueError, match="mode"):
        McpSettings(mode="plaintext")  # type: ignore[arg-type]


def test_client_internal_hmac_allows_http_and_never_follows_redirects() -> None:
    """Client internal hmac allows http and never follows redirects."""
    client = KanbanApiClient(_hmac_settings())
    assert client.mode == "internal_hmac"
    assert client._client.follow_redirects is False  # noqa: SLF001
    assert str(client._client.base_url).startswith("http://kanban-api:8000")  # noqa: SLF001
    assert client.introspect_path == INTERNAL_HMAC_INTROSPECT_PATH


def test_client_internal_hmac_https_uses_internal_ca(tmp_path: Path) -> None:
    """Client internal hmac https uses internal ca."""
    ca = tmp_path / "ca.pem"
    ca.write_text("unused", encoding="utf-8")
    settings = McpSettings(
        mode="internal_hmac", kanban_api_base_url="https://kanban-api:8443", internal_ca_path=ca
    )
    # An unparsable CA bundle is rejected by ssl; construction must not silently disable TLS.
    with pytest.raises((OSError, ValueError, Exception)):
        KanbanApiClient(settings)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://kanban-api:8000",
        "kanban-api:8000",
        "http://",
        "http://" + "usr" + chr(58) + "zz" + chr(64) + "kanban-api:8000",
    ],
)
def test_client_internal_hmac_rejects_bad_base_urls(url: str) -> None:
    """Client internal hmac rejects bad base urls."""
    with pytest.raises(ValueError, match=r"base URL|Credentials"):
        KanbanApiClient(McpSettings(mode="internal_hmac", kanban_api_base_url=url))


def test_client_internal_hmac_default_base_url_when_settings_missing() -> None:
    """Client internal hmac default base url when settings missing."""
    client = KanbanApiClient(None, mode="internal_hmac")
    assert str(client._client.base_url).startswith("http://kanban-api:8000")  # noqa: SLF001


def test_resolve_introspect_path_variants() -> None:
    """Resolve introspect path variants."""
    assert resolve_introspect_path(KanbanApiClient(_hmac_settings())) == (
        "/api/v1/internal/mcp/introspect"
    )
    assert resolve_introspect_path(object()) == "/internal/v1/mcp/introspect"
    standalone = KanbanApiClient(
        McpSettings(mode="standalone_inprocess"),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    )
    assert resolve_introspect_path(standalone) == "/internal/v1/mcp/introspect"


# ---------------------------------------------------------------------------
# HMAC signing as mcp-gateway with zero MASTER_KEK
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_internal_request_signs_as_mcp_gateway_from_service_key_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Internal request signs as mcp gateway from service key file."""
    key_file = _write_service_key(tmp_path)
    _drop_master_kek(monkeypatch)
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(key_file))
    seen: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["path"] = req.url.path
        seen["auth"] = req.headers.get("x-kb-internal-auth")
        seen["csrf"] = req.headers.get("x-csrf-token")
        seen["body"] = req.content
        return httpx.Response(200, json={"active": False})

    client = KanbanApiClient(_hmac_settings(), transport=httpx.MockTransport(handler))
    result = await client.internal_request(
        "POST", INTERNAL_HMAC_INTROSPECT_PATH, json_data={"token": "x"}
    )
    assert result == {"active": False}
    assert seen["path"] == INTERNAL_HMAC_INTROSPECT_PATH
    assert seen["csrf"] is None
    header = seen["auth"]
    assert header.startswith("t=")
    assert ",p=mcp-gateway," in header
    expected_key = derive_subkey(_KEK, "internal-service-v2/mcp-gateway")
    assert derive_internal_service_key("mcp-gateway") == expected_key
    assert header.split("v2=")[1]  # signature present, derived without MASTER_KEK in env
    assert "KANBAN_MASTER_KEK" not in os.environ


@pytest.mark.asyncio
async def test_public_request_cannot_reach_internal_path_but_other_internal_paths_blocked() -> None:
    """Public request cannot reach internal path but other internal paths blocked."""
    client = KanbanApiClient(
        _hmac_settings(), transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={}))
    )
    with pytest.raises(KbMcpError):
        await client.request("POST", INTERNAL_HMAC_INTROSPECT_PATH, json_data={})
    with pytest.raises(KbMcpError):
        await client.internal_request("POST", "/api/v1/internal/gate-worker/claim", json_data={})


def test_service_key_file_supports_mcp_gateway_and_agent_runtime_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Service key file supports mcp gateway and agent runtime only."""
    gateway_file = _write_service_key(tmp_path)
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(gateway_file))
    expected = derive_subkey(_KEK, "internal-service-v2/mcp-gateway")
    assert derive_internal_service_key("mcp-gateway") == expected
    assert derive_internal_service_key("agent-runtime") == expected
    # kanban-api must always derive from MASTER_KEK, never from the service key file.
    assert derive_internal_service_key("kanban-api") == derive_subkey(
        _KEK, "internal-service-v2/kanban-api"
    )


def test_service_key_file_errors_do_not_leak_and_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Service key file errors do not leak and fail closed."""
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(tmp_path / "missing"))
    with pytest.raises(KeyMaterialError, match="KANBAN_SERVICE_KEY_FILE"):
        derive_internal_service_key("mcp-gateway")
    bad = tmp_path / "bad"
    bad.write_text("not-base64!!", encoding="utf-8")
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(bad))
    with pytest.raises(KeyMaterialError):
        derive_internal_service_key("mcp-gateway")


# ---------------------------------------------------------------------------
# kanban-api side: introspect route mounted under /api/v1 and hidden from OpenAPI
# ---------------------------------------------------------------------------


def test_v1_router_mounts_hidden_introspect_route() -> None:
    """V1 router mounts hidden introspect route."""
    from fastapi import FastAPI  # noqa: PLC0415

    from kanban.api.v1 import build_v1_router  # noqa: PLC0415

    app = FastAPI()
    app.include_router(build_v1_router(), prefix="/api/v1")
    assert not any("/internal" in p for p in app.openapi()["paths"])


@pytest.mark.asyncio
async def test_v1_introspect_route_requires_internal_hmac() -> None:
    """V1 introspect route requires internal hmac."""
    from fastapi import FastAPI  # noqa: PLC0415

    from kanban.api.problems import problem_exception_handler  # noqa: PLC0415
    from kanban.api.v1 import build_v1_router  # noqa: PLC0415

    app = FastAPI()
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.include_router(build_v1_router(), prefix="/api/v1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://kanban-api"
    ) as c:
        res = await c.post("/api/v1/internal/mcp/introspect", json={"token": "x"})
    assert res.status_code == 401
    header = create_internal_service_auth_header(
        principal="mcp-gateway", path="/api/v1/internal/mcp/other", body_bytes=b"{}"
    )
    assert header.startswith("t=")


# ---------------------------------------------------------------------------
# JWT helpers
# ---------------------------------------------------------------------------


def _forge_token(header: dict[str, Any]) -> str:
    seg = _b64(json.dumps(header).encode("utf-8"))
    return f"{seg}.{_b64(b'{}')}.{_b64(b'sig')}"


def test_peek_kid_accepts_valid_and_rejects_hostile_headers() -> None:
    """Peek kid accepts valid and rejects hostile headers."""
    token = _mint()
    assert peek_unverified_jwt_kid(token).startswith("oauth-")
    for header in (
        {"alg": "HS256", "kid": "a"},
        {"alg": "none", "kid": "a"},
        {"alg": "ES256"},
        {"alg": "ES256", "kid": ""},
        {"alg": "ES256", "kid": "x" * 200},
        {"alg": "ES256", "kid": "bad\nkid"},
        {"alg": "ES256", "kid": "a", "jku": "http://evil/jwks"},
        {"alg": "ES256", "kid": "a", "x5u": "http://evil/c"},
        {"alg": "ES256", "kid": "a", "jwk": {"kty": "EC"}},
        {"alg": "ES256", "kid": "a", "x5c": ["AA"]},
    ):
        with pytest.raises(OAuthTokenError):
            peek_unverified_jwt_kid(_forge_token(header))


@pytest.mark.parametrize(
    "token",
    ["onlyone", "a.b", "!!!.b.c", f"{_b64(b'[1]')}.b.c", f"{_b64(b'\xff\xfe')}.b.c"],
)
def test_peek_kid_rejects_malformed_structure(token: str) -> None:
    """Peek kid rejects malformed structure."""
    with pytest.raises(OAuthTokenError):
        peek_unverified_jwt_kid(token)


def test_peek_kid_enforces_token_size_cap() -> None:
    """Peek kid enforces token size cap."""
    with pytest.raises(OAuthTokenError, match="size"):
        peek_unverified_jwt_kid("a" * (MAX_JWKS_VERIFY_TOKEN_BYTES + 1))


def test_import_public_jwks_key_validation() -> None:
    """Import public jwks key validation."""
    good = get_jwks()["keys"][0]
    assert import_public_jwks_key(good).as_dict(private=False)["crv"] == "P-256"
    for bad in (
        "not-a-dict",
        {**good, "d": "AAAA"},
        {**good, "kty": "RSA"},
        {**good, "crv": "P-384"},
        {**good, "alg": "RS256"},
        {**good, "use": "enc"},
        {k: v for k, v in good.items() if k != "x"},
        {**good, "x": "!!!"},
    ):
        with pytest.raises(OAuthTokenError):
            import_public_jwks_key(bad)


def test_verify_access_token_with_public_key_needs_no_master_kek(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify access token with public key needs no master kek."""
    token = _mint()
    pub = import_public_jwks_key(get_jwks()["keys"][0])
    _drop_master_kek(monkeypatch)
    claims = verify_access_token(
        token,
        expected_issuer=_ORIGIN,
        require_issuer=True,
        require_audience=True,
        verification_key=pub,
    )
    assert claims["surface"] == "agent"
    # Tampered signature must fail with the public key.
    head, body, _sig = token.split(".")
    with pytest.raises(OAuthTokenError):
        verify_access_token(f"{head}.{body}.{_b64(b'x' * 64)}", verification_key=pub)
    # Hostile headers are rejected before any signature check.
    with pytest.raises(OAuthTokenError):
        verify_access_token(
            _forge_token({"alg": "ES256", "kid": "a", "jku": "x"}), verification_key=pub
        )


# ---------------------------------------------------------------------------
# JwksKeyCache
# ---------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _jwks_doc(count: int = 1) -> dict[str, Any]:
    from joserfc.jwk import ECKey  # noqa: PLC0415

    keys = []
    for idx in range(count):
        pub = ECKey.generate_key("P-256").as_dict(private=False)
        pub.update({"kid": f"kid-{idx}", "use": "sig", "alg": "ES256"})
        keys.append(pub)
    return {"keys": keys}


@pytest.mark.asyncio
async def test_cache_hit_ttl_expiry_and_refresh() -> None:
    """Cache hit ttl expiry and refresh."""
    clock = _Clock()
    calls: list[int] = []

    async def fetch() -> object:
        calls.append(1)
        return _jwks_doc(2)

    cache = JwksKeyCache(fetch, time_provider=clock)
    assert await cache.get_key("kid-0") is not None
    assert await cache.get_key("kid-1") is not None
    assert len(calls) == 1
    clock.now += 301.0
    assert await cache.get_key("kid-0") is not None  # TTL expired, refreshed
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_unknown_kid_refresh_is_rate_limited() -> None:
    """Unknown kid refresh is rate limited."""
    clock = _Clock()
    calls: list[int] = []

    async def fetch() -> object:
        calls.append(1)
        return _jwks_doc(1)

    cache = JwksKeyCache(fetch, time_provider=clock)
    assert await cache.get_key("forged-1") is None
    assert await cache.get_key("forged-2") is None
    assert await cache.get_key("forged-3") is None
    assert len(calls) == 1  # cooldown suppressed the other two refreshes
    clock.now += REFRESH_COOLDOWN_S + 0.1
    assert await cache.get_key("forged-4") is None
    assert len(calls) == 2
    assert await cache.get_key("kid-0") is not None  # known kid served from cache


@pytest.mark.asyncio
async def test_cache_caps_keys_and_skips_invalid_entries() -> None:
    """Cache caps keys and skips invalid entries."""
    doc = _jwks_doc(MAX_CACHED_KEYS + 4)
    doc["keys"].insert(0, {"kty": "RSA", "kid": "rsa"})
    doc["keys"].insert(0, "garbage")
    doc["keys"].insert(0, {**doc["keys"][2], "kid": "priv", "d": "AAAA"})
    doc["keys"].insert(0, {**doc["keys"][3], "kid": ""})

    async def fetch() -> object:
        return doc

    cache = JwksKeyCache(fetch)
    assert await cache.get_key("rsa") is None
    assert await cache.get_key("priv") is None
    # Only the first MAX_CACHED_KEYS entries are considered; the tail is dropped.
    assert await cache.get_key(f"kid-{MAX_CACHED_KEYS + 3}") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("document", [None, [], {"keys": "no"}, {"nokeys": 1}])
async def test_cache_fails_closed_on_bad_documents(document: object) -> None:
    """Cache fails closed on bad documents."""

    async def fetch() -> object:
        return document

    assert await JwksKeyCache(fetch).get_key("kid-0") is None


@pytest.mark.asyncio
async def test_cache_fails_closed_on_fetch_error() -> None:
    """Cache fails closed on fetch error."""

    async def fetch() -> object:
        msg = "boom"
        raise RuntimeError(msg)

    assert await JwksKeyCache(fetch).get_key("kid-0") is None


# ---------------------------------------------------------------------------
# KanbanApiClient.fetch_jwks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_jwks_success_and_failures() -> None:
    """Fetch jwks success and failures."""

    def ok(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"keys": []})

    client = KanbanApiClient(_hmac_settings(), transport=httpx.MockTransport(ok))
    assert await client.fetch_jwks() == {"keys": []}

    for resp in (
        httpx.Response(500, json={}),
        httpx.Response(302, headers={"location": "http://evil/jwks"}),
        httpx.Response(200, content=b"x" * (MAX_JWKS_RESPONSE_BYTES + 1)),
        httpx.Response(200, content=b"not json"),
    ):
        bad = KanbanApiClient(_hmac_settings(), transport=httpx.MockTransport(lambda _r, r=resp: r))
        with pytest.raises(KbMcpError):
            await bad.fetch_jwks()

    def boom(_r: httpx.Request) -> httpx.Response:
        msg = "down"
        raise httpx.ConnectError(msg)

    down = KanbanApiClient(_hmac_settings(), transport=httpx.MockTransport(boom))
    with pytest.raises(KbMcpError):
        await down.fetch_jwks()


# ---------------------------------------------------------------------------
# McpAuthMiddleware end-to-end in internal_hmac mode (zero MASTER_KEK)
# ---------------------------------------------------------------------------


async def _ok_app(scope: Scope, receive: Receive, send: Send) -> None:
    resp = JSONResponse({"ok": True})
    await resp(scope, receive, send)


def _middleware(
    jwks: dict[str, Any], calls: list[str]
) -> tuple[McpAuthMiddleware, KanbanApiClient]:
    settings = _hmac_settings(allowed_origins=[_ORIGIN])

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path == "/oauth/jwks.json":
            return httpx.Response(200, json=jwks)
        if req.url.path == INTERNAL_HMAC_INTROSPECT_PATH:
            assert ",p=mcp-gateway," in req.headers["x-kb-internal-auth"]
            return httpx.Response(
                200,
                json={
                    "active": True,
                    "surface": "agent",
                    "scopes": ["agent:read"],
                    "token_kind": "workload",
                    "workspace_id": str(uuid.uuid4()),
                    "key_id": str(uuid.uuid4()),
                },
            )
        return httpx.Response(404)

    client = KanbanApiClient(settings, transport=httpx.MockTransport(handler))
    mw = McpAuthMiddleware(
        _ok_app,
        surface=Surface.AGENT,
        internal_client=client,
        settings=settings,
        cache=None,
    )
    return mw, client


async def _post(mw: McpAuthMiddleware, token: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=mw, client=("127.0.0.1", 1))
    async with httpx.AsyncClient(transport=transport, base_url=_ORIGIN) as c:
        return await c.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )


@pytest.mark.asyncio
async def test_middleware_verifies_es256_via_jwks_without_master_kek(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Middleware verifies es256 via jwks without master kek."""
    token = _mint()
    jwks = get_jwks()
    key_file = _write_service_key(tmp_path)
    _drop_master_kek(monkeypatch)
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(key_file))
    monkeypatch.setenv("KB_ENV", "test")
    calls: list[str] = []
    mw, client = _middleware(jwks, calls)
    mw.cache.clear()
    resp = await _post(mw, token)
    assert resp.status_code == 200, resp.text
    assert "/oauth/jwks.json" in calls
    assert INTERNAL_HMAC_INTROSPECT_PATH in calls
    await client.aclose()


@pytest.mark.asyncio
async def test_middleware_rejects_unknown_kid_and_bad_tokens_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Middleware rejects unknown kid and bad tokens fail closed."""
    token = _mint()
    other_doc = _jwks_doc(1)
    key_file = _write_service_key(tmp_path)
    _drop_master_kek(monkeypatch)
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(key_file))
    monkeypatch.setenv("KB_ENV", "test")
    calls: list[str] = []
    mw, client = _middleware(other_doc, calls)
    assert (await _post(mw, token)).status_code == 401
    # Cooldown: a second unknown-kid token does not trigger another JWKS fetch.
    assert (await _post(mw, token)).status_code == 401
    assert calls.count("/oauth/jwks.json") == 1
    assert INTERNAL_HMAC_INTROSPECT_PATH not in calls
    # Hostile header (jku) never reaches key resolution.
    forged = _forge_token({"alg": "ES256", "kid": "kid-0", "jku": "http://evil/jwks"})
    assert (await _post(mw, "eyJ" + forged[3:])).status_code == 401
    await client.aclose()


@pytest.mark.asyncio
async def test_middleware_without_client_in_hmac_mode_is_unauthorized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Middleware without client in hmac mode is unauthorized."""
    token = _mint()
    _drop_master_kek(monkeypatch)
    monkeypatch.setenv("KB_ENV", "test")
    settings = _hmac_settings(allowed_origins=[_ORIGIN])
    mw = McpAuthMiddleware(_ok_app, surface=Surface.AGENT, internal_client=None, settings=settings)
    assert (await _post(mw, token)).status_code == 401


@pytest.mark.asyncio
async def test_internal_client_signs_query_string_matching_service_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KanbanApiClient signs path?query so verify_internal_service_auth succeeds on params."""
    from starlette.applications import Starlette  # noqa: PLC0415
    from starlette.responses import JSONResponse  # noqa: PLC0415
    from starlette.routing import Route  # noqa: PLC0415

    from kanban.security.keys import KeyMaterial  # noqa: PLC0415
    from kanban.security.service_auth import verify_internal_service_auth  # noqa: PLC0415
    from mcp.internal_client import KanbanApiClient  # noqa: PLC0415

    key_file = _write_service_key(tmp_path)
    km = KeyMaterial(master_kek=_KEK, auth_pepper=b"\x22" * 32, session_hmac_key=b"\x33" * 32)
    _drop_master_kek(monkeypatch)
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(key_file))

    async def list_issues(request: StarletteRequest) -> JSONResponse:
        principal = verify_internal_service_auth(
            request,
            allowed_principals=("mcp-gateway",),
            key_material=km,
        )
        return JSONResponse({"principal": principal, "query": request.url.query})

    app = Starlette(routes=[Route("/api/v1/workspaces/ws/issues", list_issues, methods=["GET"])])
    app.state.key_material = km

    settings = _hmac_settings(allowed_origins=[_ORIGIN])
    client = KanbanApiClient(
        settings,
        transport=httpx.ASGITransport(app=app),
    )
    try:
        result = await client.request(
            "GET",
            "/api/v1/workspaces/ws/issues",
            params={"limit": "10", "status": "open"},
        )
        assert isinstance(result, dict)
        assert result["principal"] == "mcp-gateway"
        assert "limit=10" in result["query"]
        assert "status=open" in result["query"]
    finally:
        await client.aclose()
