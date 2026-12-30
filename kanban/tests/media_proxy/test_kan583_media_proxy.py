# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Comprehensive unit and security tests for KAN-583 media proxy fixes.

Covers:
1. Dual authentication: authenticated unsigned ?u=... returns 200 (never 422),
   unauthenticated unsigned returns 401, unauthenticated valid (sig, exp) returns 200,
   invalid/partial/expired (sig, exp) returns 403 before DNS lookup, mfa_pending handling.
2. Bounded HTTP 301/302/303/307/308 redirects (<= 3 hops), relative Location resolution,
   per-hop DNS resolution + SSRF IP pinning + TLS SNI verification, cookieless cross-origin
   header hygiene, >3 hop rejection, scheme downgrade rejection, and SSRF redirect blocks.
3. KANBAN_MEDIA_PROXY_ALLOWED_HOSTS parsing, exact lowercase split-horizon LAN/ULA allowlisting,
   strict rejection of wildcards/IP literals/subdomains, and continued blocking of loopback,
   unspecified, and link-local/cloud metadata IPs even for allowlisted hosts.
"""

from __future__ import annotations

import asyncio
import ipaddress
import uuid
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from kanban.api.deps import (
    PrincipalContext,
    get_optional_principal,
    get_principal,
    get_rls_session,
)
from kanban.api.deps import (
    get_settings as get_dep_settings,
)
from kanban.api.problems import ProblemException
from kanban.app import create_app
from kanban.media_proxy.client import (
    DefaultPinnedConnectionTransport,
    MediaFetchOptions,
    PinnedTlsMediaClient,
    _HopTarget,
    _resolve_and_validate_redirect_target,
)
from kanban.media_proxy.service import MediaProxyService
from kanban.media_proxy.signing import sign_media_proxy_url, validate_external_image_url
from kanban.media_proxy.ssrf import (
    get_media_proxy_allowed_hosts,
    is_allowed_split_horizon_ip,
    is_media_host_allowlisted,
    normalize_allowed_hosts,
    resolve_and_select_pinned_ip,
)
from kanban.security.keys import KeyMaterial
from kanban.security.ratelimit.valkey import ValkeyRateLimiter
from kanban.settings import Settings
from kanban.tests.security.fakes import FakeValkey

if TYPE_CHECKING:
    from collections.abc import Sequence
    from ipaddress import IPv4Address, IPv6Address

VALID_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"


class _ResolverStub:
    """Host-aware DNS resolver spy supporting per-host or sequential IP responses."""

    def __init__(
        self,
        host_map: dict[str, Sequence[IPv4Address | IPv6Address]] | None = None,
        default_records: Sequence[IPv4Address | IPv6Address] | None = None,
    ) -> None:
        self.host_map = host_map or {}
        self.default_records = (
            list(default_records)
            if default_records is not None
            else [ipaddress.ip_address("93.184.216.34")]
        )
        self.calls: list[str] = []

    async def resolve(self, host: str) -> Sequence[IPv4Address | IPv6Address]:
        self.calls.append(host)
        if host in self.host_map:
            return self.host_map[host]
        return self.default_records


class _MultiHopTransport:
    """Queued HTTP response transport recording per-hop IP, port, SNI, and raw request bytes."""

    def __init__(self, responses: Sequence[bytes]) -> None:
        self._responses = list(responses)
        self.connections: list[dict[str, object]] = []
        self.requests: list[bytes] = []

    async def open_connection(
        self,
        ip: str,
        port: int,
        server_hostname: str,
        connect_timeout: float,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        idx = min(len(self.connections), len(self._responses) - 1)
        payload = self._responses[idx]
        self.connections.append(
            {
                "ip": ip,
                "port": port,
                "server_hostname": server_hostname,
                "connect_timeout": connect_timeout,
            }
        )

        reader = asyncio.StreamReader()
        reader.feed_data(payload)
        reader.feed_eof()

        captured = bytearray()
        writer = MagicMock()
        writer.write = MagicMock(side_effect=captured.extend)

        async def _drain() -> None:
            self.requests.append(bytes(captured))

        async def _wait_closed() -> None:
            return None

        writer.drain = _drain
        writer.close = MagicMock()
        writer.wait_closed = _wait_closed
        return reader, writer


class _PrincipalResolverStub:
    def __init__(self, principal: PrincipalContext | None) -> None:
        self.principal = principal
        self.calls = 0

    async def resolve(self, _request: object) -> PrincipalContext | None:
        self.calls += 1
        return self.principal


@pytest.fixture
def keys() -> KeyMaterial:
    """Provide static test KeyMaterial for HMAC verification."""
    return KeyMaterial(
        master_kek=b"K" * 32,
        auth_pepper=b"P" * 32,
        session_hmac_key=b"S" * 32,
        master_kek_kid="kan583-kek",
    )


@pytest.fixture
def user_principal() -> PrincipalContext:
    """Provide standard authenticated PrincipalContext."""
    return PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        token_scopes=("session",),
    )


def _jpeg_200_response(body: bytes = VALID_JPEG_BYTES) -> bytes:
    return (
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: image/jpeg\r\n"
        b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body
    )


@pytest.mark.asyncio
async def test_kan583_dual_auth_unsigned_authenticated_and_signed_unauthenticated(
    keys: KeyMaterial,
    user_principal: PrincipalContext,
) -> None:
    """Verify authenticated unsigned ?u=... returns 200 and unauthenticated fails 401."""
    resolver = _ResolverStub()
    transport = _MultiHopTransport([_jpeg_200_response(), _jpeg_200_response()])
    service = MediaProxyService(
        resolver=resolver,
        client=PinnedTlsMediaClient(transport=transport, resolver=resolver),
    )

    settings = Settings(deployment_mode="standalone", public_base_url="http://localhost:8080")
    app = create_app(settings)
    app.state.key_material = keys
    principal_stub = _PrincipalResolverStub(user_principal)
    app.state.principal_resolver = principal_stub
    app.state.media_proxy_service = service
    app.state.rate_limiter = ValkeyRateLimiter(FakeValkey())

    raw_url = "https://git.example.com/ThumbsUp-HQ/kanban/raw/branch/main/meatloaf-rookie-card.jpg"
    asgi = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=asgi, base_url="http://testserver") as client:
        # 1. Authenticated session WITHOUT sig/exp -> 200 OK (zero 422!)
        resp_auth = await client.get("/api/v1/media-proxy", params={"u": raw_url})
        assert resp_auth.status_code == 200
        assert resp_auth.headers["content-type"] == "image/jpeg"
        assert resp_auth.content == VALID_JPEG_BYTES
        assert principal_stub.calls == 1

        # 2. Unauthenticated caller WITHOUT sig/exp -> 401 AUTHENTICATION_REQUIRED, zero DNS calls
        before_dns = len(resolver.calls)
        app.state.principal_resolver = _PrincipalResolverStub(None)
        resp_unauth = await client.get("/api/v1/media-proxy", params={"u": raw_url})
        assert resp_unauth.status_code == 401
        assert resp_unauth.json()["code"] == "AUTHENTICATION_REQUIRED"
        assert len(resolver.calls) == before_dns

        # 3. Unauthenticated caller WITH invalid/partial sig -> 403 INVALID_SIGNATURE
        resp_partial_exp = await client.get(
            "/api/v1/media-proxy", params={"u": raw_url, "exp": "1999999999"}
        )
        assert resp_partial_exp.status_code == 403
        assert resp_partial_exp.json()["code"] == "INVALID_SIGNATURE"
        assert len(resolver.calls) == before_dns

        # 4. Unauthenticated caller WITH valid (sig, exp) -> 200 OK
        signed_url = sign_media_proxy_url(raw_url, keys)
        resp_signed = await client.get(signed_url)
        assert resp_signed.status_code == 200
        assert resp_signed.content == VALID_JPEG_BYTES


@pytest.mark.asyncio
async def test_kan583_mfa_pending_and_default_service_instantiation(
    keys: KeyMaterial,
) -> None:
    """Verify mfa_pending principal is rejected on unsigned media-proxy but allowed when signed."""
    mfa_principal = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        token_scopes=("session",),
        mfa_pending=True,
    )
    settings = Settings(deployment_mode="standalone", public_base_url="http://localhost:8080")
    app = create_app(settings)
    app.state.key_material = keys
    app.state.principal_resolver = _PrincipalResolverStub(mfa_principal)
    app.state.rate_limiter = ValkeyRateLimiter(FakeValkey())

    raw_url = "https://cdn.example.com/photo.jpg"
    asgi = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=asgi, base_url="http://testserver") as client:
        resp_unsigned = await client.get("/api/v1/media-proxy", params={"u": raw_url})
        assert resp_unsigned.status_code == 401
        assert resp_unsigned.json()["code"] == "MFA_REQUIRED"

        with patch.object(
            MediaProxyService,
            "fetch_proxy_media",
            new=AsyncMock(return_value=("image/jpeg", VALID_JPEG_BYTES, {})),
        ):
            signed_url = sign_media_proxy_url(raw_url, keys)
            resp_signed = await client.get(signed_url)
            assert resp_signed.status_code == 200


@pytest.mark.asyncio
async def test_get_optional_principal_boundary_and_allow_mfa_flags() -> None:
    """Exercise get_optional_principal allow_mfa_pending and credential_boundary branches."""
    boundary_mock = MagicMock()
    principal = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        token_scopes=("session",),
        mfa_pending=True,
        credential_boundary=boundary_mock,
    )

    def _endpoint() -> None:
        return None

    _endpoint.allow_mfa_pending = True  # type: ignore[attr-defined]

    req = MagicMock()
    req.state = MagicMock()
    req.state.optional_principal_resolved = False
    req.state.allow_mfa_pending = False
    req.scope = {"endpoint": _endpoint}
    req.app.state.principal_resolver = _PrincipalResolverStub(principal)

    resolved = await get_optional_principal(req)
    assert resolved is principal
    boundary_mock.validate_request.assert_called_once_with(req, principal.workspace_id)


@pytest.mark.asyncio
async def test_kan583_bounded_redirects_and_per_hop_sni_ssrf_pinning() -> None:
    """Verify <=3 redirects (301/302/303/307/308) re-pin DNS+SNI per hop and >3 hops fail 502."""
    ip_hop0 = ipaddress.ip_address("93.184.216.34")
    ip_hop1 = ipaddress.ip_address("93.184.216.35")
    ip_hop2 = ipaddress.ip_address("198.51.100.10")
    ip_cdn = ipaddress.ip_address("1.1.1.1")

    resolver = _ResolverStub(
        host_map={
            "git.example.com": [ip_hop0],
            "mirror.example.org": [ip_hop1],
            "cdn.example.net": [ip_cdn],
            "blocked-redir.example.org": [ip_hop2],
        }
    )

    responses_3_hops = [
        (
            b"HTTP/1.1 301 Moved Permanently\r\n"
            b"Location: /ThumbsUp-HQ/kanban/raw/branch/main/card.jpg\r\n\r\n"
        ),
        (
            b"HTTP/1.1 302 Found\r\n"
            b"Location: https://mirror.example.org/assets/card.jpg?raw=1\r\n\r\n"
        ),
        (
            b"HTTP/1.1 308 Permanent Redirect\r\n"
            b"Location: https://cdn.example.net/final/card.jpg\r\n\r\n"
        ),
        _jpeg_200_response(),
    ]
    transport = _MultiHopTransport(responses_3_hops)
    service = MediaProxyService(resolver=resolver, transport=transport)

    ctype, data, _ = await service.fetch_proxy_media(
        "https://git.example.com/AI/thumbs-up-kanban/raw/branch/main/card.jpg"
    )
    assert ctype == "image/jpeg"
    assert data == VALID_JPEG_BYTES

    assert resolver.calls == [
        "git.example.com",
        "git.example.com",
        "mirror.example.org",
        "cdn.example.net",
    ]
    assert [c["ip"] for c in transport.connections] == [
        "93.184.216.34",
        "93.184.216.34",
        "93.184.216.35",
        "1.1.1.1",
    ]
    assert [c["server_hostname"] for c in transport.connections] == [
        "git.example.com",
        "git.example.com",
        "mirror.example.org",
        "cdn.example.net",
    ]
    assert b"GET /ThumbsUp-HQ/kanban/raw/branch/main/card.jpg HTTP/1.1" in transport.requests[1]
    assert b"Host: mirror.example.org\r\n" in transport.requests[2]
    assert b"Host: cdn.example.net\r\n" in transport.requests[3]
    for req_wire in transport.requests:
        assert b"Cookie:" not in req_wire
        assert b"Authorization:" not in req_wire

    transport_303_307 = _MultiHopTransport(
        [
            b"HTTP/1.1 303 See Other\r\nLocation: /step2.jpg\r\n\r\n",
            b"HTTP/1.1 307 Temporary Redirect\r\nLocation: /step3.jpg\r\n\r\n",
            _jpeg_200_response(),
        ]
    )
    service_303 = MediaProxyService(resolver=resolver, transport=transport_303_307)
    ctype2, _, _ = await service_303.fetch_proxy_media("https://git.example.com/step1.jpg")
    assert ctype2 == "image/jpeg"

    transport_4_hops = _MultiHopTransport(
        [
            b"HTTP/1.1 302 Found\r\nLocation: /hop1.jpg\r\n\r\n",
            b"HTTP/1.1 302 Found\r\nLocation: /hop2.jpg\r\n\r\n",
            b"HTTP/1.1 302 Found\r\nLocation: /hop3.jpg\r\n\r\n",
            b"HTTP/1.1 302 Found\r\nLocation: /hop4.jpg\r\n\r\n",
        ]
    )
    service_loop = MediaProxyService(resolver=resolver, transport=transport_4_hops)
    with pytest.raises(ProblemException) as exc_loop:
        await service_loop.fetch_proxy_media("https://git.example.com/start.jpg")
    assert exc_loop.value.status == 502
    assert exc_loop.value.code == "MEDIA_REDIRECT_BLOCKED"
    assert len(transport_4_hops.connections) == 4

    transport_ssrf_hop = _MultiHopTransport(
        [
            b"HTTP/1.1 302 Found\r\nLocation: https://blocked-redir.example.org/x.jpg\r\n\r\n",
            _jpeg_200_response(),
        ]
    )
    service_ssrf_hop = MediaProxyService(resolver=resolver, transport=transport_ssrf_hop)
    with pytest.raises(ProblemException) as exc_ssrf:
        await service_ssrf_hop.fetch_proxy_media("https://git.example.com/start.jpg")
    assert exc_ssrf.value.status == 403
    assert exc_ssrf.value.code == "MEDIA_HOST_BLOCKED"
    assert len(transport_ssrf_hop.connections) == 1

    transport_304 = _MultiHopTransport([b"HTTP/1.1 304 Not Modified\r\n\r\n"])
    service_304 = MediaProxyService(resolver=resolver, transport=transport_304)
    with pytest.raises(ProblemException) as exc_304:
        await service_304.fetch_proxy_media("https://git.example.com/cached.jpg")
    assert exc_304.value.status == 502
    assert exc_304.value.code == "MEDIA_REDIRECT_BLOCKED"


def test_kan583_redirect_target_validation_edge_cases() -> None:
    """Exercise all defensive error branches in _resolve_and_validate_redirect_target."""
    origin = _HopTarget(scheme="https", host="git.example.com", port=443, path_and_query="/a.jpg")

    for bad_loc in ("", "   ", "https://git.example.com/b.jpg\r\nX-Injected: 1"):
        with pytest.raises(ProblemException) as exc:
            _resolve_and_validate_redirect_target(origin, bad_loc)
        assert exc.value.code == "MEDIA_REDIRECT_BLOCKED"

    with pytest.raises(ProblemException) as exc_len:
        _resolve_and_validate_redirect_target(origin, "/" + ("x" * 2050))
    assert exc_len.value.code == "MEDIA_REDIRECT_BLOCKED"

    with pytest.raises(ProblemException) as exc_port_parse:
        _resolve_and_validate_redirect_target(origin, "https://git.example.com:badport/a.jpg")
    assert exc_port_parse.value.code == "MEDIA_REDIRECT_BLOCKED"

    with pytest.raises(ProblemException) as exc_scheme:
        _resolve_and_validate_redirect_target(origin, "ftp://git.example.com/a.jpg")
    assert exc_scheme.value.code == "MEDIA_REDIRECT_BLOCKED"

    with pytest.raises(ProblemException) as exc_host:
        _resolve_and_validate_redirect_target(origin, f"https://{'a' * 255}/a.jpg")
    assert exc_host.value.code == "MEDIA_REDIRECT_BLOCKED"

    for cred_or_frag in (
        "https://user:secret@git.example.com/a.jpg",
        "https://git.example.com/a.jpg#frag",
    ):
        with pytest.raises(ProblemException) as exc_cf:
            _resolve_and_validate_redirect_target(origin, cred_or_frag)
        assert exc_cf.value.code == "MEDIA_REDIRECT_BLOCKED"

    with pytest.raises(ProblemException) as exc_downgrade:
        _resolve_and_validate_redirect_target(origin, "http://internal.lan/a.jpg")
    assert exc_downgrade.value.code == "MEDIA_REDIRECT_BLOCKED"

    # HTTPS -> HTTP downgrade MUST be blocked even when target is allowlisted.
    with pytest.raises(ProblemException) as exc_downgrade_allowed:
        _resolve_and_validate_redirect_target(
            origin,
            "http://git.adamoutler.com:3000/img.jpg?raw=1",
            allowed_hosts=frozenset({"git.adamoutler.com:3000"}),
        )
    assert exc_downgrade_allowed.value.code == "MEDIA_REDIRECT_BLOCKED"

    # HTTP -> HTTP to an explicitly allowlisted host:port remains permitted.
    http_origin = _HopTarget(
        scheme="http", host="git.adamoutler.com", port=3000, path_and_query="/a.jpg"
    )
    allowed_hop = _resolve_and_validate_redirect_target(
        http_origin,
        "http://git.adamoutler.com:3000/img.jpg?raw=1",
        allowed_hosts=frozenset({"git.adamoutler.com:3000"}),
    )
    assert allowed_hop.scheme == "http"
    assert allowed_hop.port == 3000
    assert allowed_hop.host_header == "git.adamoutler.com:3000"
    assert allowed_hop.canonical_url == "http://git.adamoutler.com:3000/img.jpg?raw=1"

    with pytest.raises(ProblemException) as exc_nonstd:
        _resolve_and_validate_redirect_target(origin, "https://git.example.com:8443/a.jpg")
    assert exc_nonstd.value.code == "MEDIA_REDIRECT_BLOCKED"

    with pytest.raises(ProblemException) as exc_imds:
        _resolve_and_validate_redirect_target(origin, "https://169.254.169.254/latest/meta-data/")
    assert exc_imds.value.status == 403
    assert exc_imds.value.code == "MEDIA_HOST_BLOCKED"

    pub_ip_hop = _resolve_and_validate_redirect_target(origin, "https://93.184.216.34/a.jpg")
    assert pub_ip_hop.host == "93.184.216.34"


def test_kan583_allowed_hosts_settings_and_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify KANBAN_MEDIA_PROXY_ALLOWED_HOSTS parsing across CSV, JSON, and sequences."""
    raw_csv = "Git.AdamOutler.com., forgejo.internal , *.bad.wildcard, 192.168.1.107, bad:port"
    s_csv = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "KANBAN_MEDIA_PROXY_ALLOWED_HOSTS": raw_csv,
        }
    )
    assert s_csv.media_proxy_allowed_hosts == frozenset({"git.adamoutler.com", "forgejo.internal"})
    assert get_media_proxy_allowed_hosts(s_csv) == frozenset(
        {"git.adamoutler.com", "forgejo.internal"}
    )

    s_json = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "KANBAN_MEDIA_PROXY_ALLOWED_HOSTS": '["Git.AdamOutler.com.", "gitea.lan"]',
        }
    )
    assert s_json.media_proxy_allowed_hosts == frozenset({"git.adamoutler.com", "gitea.lan"})

    s_bad_json = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "KANBAN_MEDIA_PROXY_ALLOWED_HOSTS": "[not-valid-json, git.lan",
        }
    )
    assert s_bad_json.media_proxy_allowed_hosts == frozenset({"git.lan"})

    s_seq = Settings(
        deployment_mode="standalone",
        public_base_url="http://localhost:8080",
        media_proxy_allowed_hosts=frozenset({"git.adamoutler.com"}),
    )
    assert s_seq.media_proxy_allowed_hosts == frozenset({"git.adamoutler.com"})

    assert normalize_allowed_hosts(None) == frozenset()
    assert normalize_allowed_hosts("   ") == frozenset()
    assert normalize_allowed_hosts('{"not": "list"}') == frozenset()
    assert normalize_allowed_hosts('["Git.AdamOutler.com.", "forgejo.lan"]') == frozenset(
        {"git.adamoutler.com", "forgejo.lan"}
    )
    assert normalize_allowed_hosts("[broken, git.lan") == frozenset({"git.lan"})
    assert normalize_allowed_hosts(["git.adamoutler.com", "192.168.1.1", "*.wild"]) == frozenset(
        {"git.adamoutler.com"}
    )
    assert is_media_host_allowlisted("", frozenset({"git.adamoutler.com"})) is False
    assert is_media_host_allowlisted("...", frozenset({"git.adamoutler.com"})) is False
    assert is_media_host_allowlisted("[]", frozenset({"git.adamoutler.com"})) is False
    assert is_media_host_allowlisted("192.168.1.107", frozenset({"git.adamoutler.com"})) is False
    assert is_allowed_split_horizon_ip("93.184.216.34") is True

    s_empty = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "KANBAN_MEDIA_PROXY_ALLOWED_HOSTS": "",
        }
    )
    assert s_empty.media_proxy_allowed_hosts == frozenset()
    s_none = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "KANBAN_MEDIA_PROXY_ALLOWED_HOSTS": None,
        }
    )
    assert s_none.media_proxy_allowed_hosts == frozenset()

    monkeypatch.delenv("KANBAN_MEDIA_PROXY_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("KB_MEDIA_PROXY_ALLOWED_HOSTS", raising=False)
    assert isinstance(get_media_proxy_allowed_hosts(), frozenset)

    monkeypatch.setenv(
        "KANBAN_MEDIA_PROXY_ALLOWED_HOSTS", "git.adamoutler.com,git.adamoutler.com:3000"
    )
    assert get_media_proxy_allowed_hosts() == frozenset(
        {"git.adamoutler.com", "git.adamoutler.com:3000"}
    )
    assert is_media_host_allowlisted("GIT.ADAMOUTLER.COM.") is True
    assert is_media_host_allowlisted("sub.git.adamoutler.com") is False

    parsed_internal = validate_external_image_url("http://git.adamoutler.com:3000/repo/img.jpg")
    assert parsed_internal.hostname == "git.adamoutler.com"
    assert parsed_internal.port == 3000

    with pytest.raises(ProblemException) as exc_bad_port:
        validate_external_image_url("https://git.adamoutler.com:99999/repo/img.jpg")
    assert exc_bad_port.value.code == "INVALID_MEDIA_URL"


@pytest.mark.asyncio
async def test_kan583_split_horizon_resolution_and_ssrf_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify allowlisted hosts permit RFC1918/ULA while keeping loopback/IMDS blocked."""
    monkeypatch.setenv("KANBAN_MEDIA_PROXY_ALLOWED_HOSTS", "git.adamoutler.com")

    for lan_ip in ("192.168.1.107", "10.10.20.5", "172.20.0.9", "100.90.1.2", "fd00::1234"):
        assert is_allowed_split_horizon_ip(lan_ip) is True
        resolver_ok = _ResolverStub(default_records=[ipaddress.ip_address(lan_ip)])
        pinned = await resolve_and_select_pinned_ip("git.adamoutler.com", resolver=resolver_ok)
        assert str(pinned) == lan_ip

        with pytest.raises(ProblemException) as exc_other:
            await resolve_and_select_pinned_ip("untrusted.internal.lan", resolver=resolver_ok)
        assert exc_other.value.status == 403
        assert exc_other.value.code == "MEDIA_HOST_BLOCKED"

    assert is_allowed_split_horizon_ip("not-an-ip") is False
    for forbidden_ip in (
        "127.0.0.1",
        "::1",
        "::ffff:127.0.0.1",
        "0.0.0.0",  # noqa: S104
        "::",
        "169.254.169.254",
        "fe80::1",
        "::ffff:169.254.169.254",
        "64:ff9b::a9fe:a9fe",
        "224.0.0.1",
        "255.255.255.255",
    ):
        assert is_allowed_split_horizon_ip(forbidden_ip) is False
        resolver_bad = _ResolverStub(default_records=[ipaddress.ip_address(forbidden_ip)])
        with pytest.raises(ProblemException) as exc_forbid:
            await resolve_and_select_pinned_ip("git.adamoutler.com", resolver=resolver_bad)
        assert exc_forbid.value.status == 403
        assert exc_forbid.value.code == "MEDIA_HOST_BLOCKED"

    empty_res = _ResolverStub(default_records=[])
    with pytest.raises(ProblemException) as exc_empty:
        await resolve_and_select_pinned_ip("git.adamoutler.com", resolver=empty_res)
    assert exc_empty.value.code == "MEDIA_HOST_BLOCKED"

    class _TimeoutResolver:
        async def resolve(self, _h: str) -> Sequence[IPv4Address]:
            await asyncio.sleep(0.2)
            return []

    with pytest.raises(ProblemException) as exc_to:
        await resolve_and_select_pinned_ip(
            "git.adamoutler.com", resolver=_TimeoutResolver(), timeout=0.02
        )
    assert exc_to.value.code == "MEDIA_HOST_BLOCKED"

    class _BoomResolver:
        async def resolve(self, _h: str) -> Sequence[IPv4Address]:
            msg = "resolver exploded"
            raise RuntimeError(msg)

    with pytest.raises(ProblemException) as exc_boom:
        await resolve_and_select_pinned_ip("git.adamoutler.com", resolver=_BoomResolver())
    assert exc_boom.value.code == "MEDIA_HOST_BLOCKED"

    class _ProblemResolver:
        async def resolve(self, _h: str) -> Sequence[IPv4Address]:
            raise ProblemException(
                code="MEDIA_HOST_BLOCKED",
                status=403,
                title="Media Host Blocked",
                detail="gaierror",
            )

    with pytest.raises(ProblemException) as exc_prob:
        await resolve_and_select_pinned_ip("git.adamoutler.com", resolver=_ProblemResolver())
    assert exc_prob.value.code == "MEDIA_HOST_BLOCKED"


@pytest.mark.asyncio
async def test_kan583_plain_http_transport_and_connect_failure() -> None:
    """Verify plain HTTP connection path for allowlisted hosts and 502 on connect failure."""
    client = PinnedTlsMediaClient(transport=DefaultPinnedConnectionTransport())
    reader = asyncio.StreamReader()
    reader.feed_data(_jpeg_200_response())
    reader.feed_eof()
    writer = MagicMock()
    writer.write = MagicMock()
    writer.drain = AsyncMock()
    writer.close = MagicMock()
    writer.wait_closed = AsyncMock()

    opts = MediaFetchOptions(
        scheme="http",
        port=3000,
        allowed_hosts=frozenset({"git.adamoutler.com:3000"}),
    )

    mock_conn = AsyncMock(return_value=(reader, writer))
    with patch("asyncio.open_connection", new=mock_conn) as mock_open:
        ctype, body = await client.fetch_media(
            ipaddress.ip_address("192.168.1.107"),
            "git.adamoutler.com",
            "/card.jpg",
            options=opts,
        )
        assert ctype == "image/jpeg"
        assert body == VALID_JPEG_BYTES
        mock_open.assert_awaited_once_with(host="192.168.1.107", port=3000)

    with (
        patch("asyncio.open_connection", new=AsyncMock(side_effect=OSError("Connection refused"))),
        pytest.raises(ProblemException) as exc_conn,
    ):
        await client.fetch_media(
            ipaddress.ip_address("192.168.1.107"),
            "git.adamoutler.com",
            "/card.jpg",
            options=opts,
        )
    assert exc_conn.value.status == 502
    assert exc_conn.value.code == "MEDIA_UPSTREAM_ERROR"


@pytest.mark.asyncio
async def test_kan583_settings_and_deps_branch_parity() -> None:
    """Exercise remaining branches in Settings and deps.py for >=95% touched-file coverage."""
    # Settings cleartext hosts & URL/origin validators
    s1 = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "standalone_cleartext_hosts": '["dev.local"]',
        }
    )
    assert "dev.local" in s1.standalone_cleartext_hosts
    assert s1.effective_origin == "http://localhost:8080"

    s2 = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "standalone_cleartext_hosts": "[bad-json",
        }
    )
    assert "localhost" in s2.standalone_cleartext_hosts

    s3 = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "standalone_cleartext_hosts": ("lan.local",),
        }
    )
    assert "lan.local" in s3.standalone_cleartext_hosts

    s4 = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "standalone_cleartext_hosts": 123,
        }
    )
    assert "localhost" in s4.standalone_cleartext_hosts

    for bad_cfg in (
        {
            "deployment_mode": "standalone",
            "block_cleartext_http": True,
            "public_base_url": "http://192.168.1.50:8080",
        },
        {"deployment_mode": "production", "public_base_url": "http://kanban.example"},
        {
            "deployment_mode": "standalone",
            "block_cleartext_http": True,
            "public_base_url": "https://kanban.example",
            "public_origin": "http://192.168.1.50:8080",
        },
        {
            "deployment_mode": "production",
            "public_base_url": "https://kanban.example",
            "public_origin": "ftp://kanban.example",
        },
    ):
        with pytest.raises(ValueError, match=r".+"):
            Settings.model_validate(bad_cfg)

    # PrincipalContext & deps helpers
    uid = uuid.uuid4()
    ws_id = uuid.uuid4()
    assert PrincipalContext(uid, ws_id, principal_type="AGENT").is_agent_or_mcp_caller is True
    assert PrincipalContext(uid, ws_id, agent_principal_id=uid).is_agent_or_mcp_caller is True
    assert PrincipalContext(uid, ws_id, is_mcp_credential=True).is_agent_or_mcp_caller is True
    assert PrincipalContext(uid, ws_id, token_scopes=("agent:read",)).is_agent_or_mcp_caller is True
    assert PrincipalContext(uid, ws_id, token_scopes=("session",)).is_agent_or_mcp_caller is False

    req_mfa = MagicMock()
    req_mfa.state = MagicMock()
    req_mfa.state.allow_mfa_pending = False
    req_mfa.scope = {"endpoint": None}
    req_mfa.url.path = "/api/v1/projects"
    req_mfa.app.state.principal_resolver = _PrincipalResolverStub(
        PrincipalContext(uid, ws_id, mfa_pending=True)
    )
    with pytest.raises(ProblemException) as exc_mfa:
        await get_principal(req_mfa)
    assert exc_mfa.value.code == "MFA_REQUIRED"

    req_settings = MagicMock()
    req_settings.app.state.settings = s1
    assert get_dep_settings(req_settings) is s1
    req_settings.app.state.settings = None
    assert isinstance(get_dep_settings(req_settings), Settings)

    # get_rls_session slug lookup branch
    resolved_ws = uuid.uuid4()
    mock_db_session = AsyncMock()
    mock_db_session.info = {}
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = resolved_ws
    mock_db_session.execute = AsyncMock(return_value=mock_result)

    class _FakeFactory:
        def session(self, _ctx: object) -> MagicMock:
            cm = MagicMock()
            cm.__aenter__ = AsyncMock(return_value=mock_db_session)
            cm.__aexit__ = AsyncMock(return_value=False)
            return cm

    req_rls = MagicMock()
    req_rls.app.state.session_factory = _FakeFactory()
    req_rls.headers = {"x-kb-scope-workspace": "general"}
    sessions = [
        s
        async for s in get_rls_session(
            req_rls, PrincipalContext(uid, ws_id, user_access_hash=b"x" * 32)
        )
    ]
    assert sessions == [mock_db_session]
