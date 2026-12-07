# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-CNTWEB-002 (KAN-769).

Covers:
1. Authorized happy-path non-regression (authenticated, workspace-bound signed, host:port).
2. Exploit / bypass closure:
   - Chunked-body pre-allocation OOM DoS and negative/malformed chunk lengths.
   - HTTP header count/size limits and asyncio.LimitOverrunError handling.
   - Request-line corruption via whitespace, control chars, and non-ASCII bytes.
   - Allowlisted host port bounds (80/443 or explicit host:port) and non-allowlisted HTTP redirects.
   - Workspace-scoped air-gap enforcement via DefaultAirGapChecker(request=request) and ws binding.
3. Environment & mode compatibility parity (standalone air_gap_mode, host:port parsing).
4. Resource, concurrency & boundary limits (exact 10 MiB chunked boundary, chunk/trailer caps).
"""

from __future__ import annotations

import asyncio
import ipaddress
import uuid
from typing import TYPE_CHECKING
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.app import create_app
from kanban.media_proxy.client import (
    _MAX_CHUNKS,
    _MAX_HEADER_COUNT,
    _MAX_LINE_BYTES,
    _MAX_TRAILER_LINES,
    MAX_PROXY_BYTES,
    MediaFetchOptions,
    PinnedTlsMediaClient,
    _HopTarget,
    _read_http_headers,
    _readline_bounded,
    _resolve_and_validate_redirect_target,
)
from kanban.media_proxy.service import MediaProxyService
from kanban.media_proxy.signing import (
    sign_media_proxy_url,
    validate_external_image_url,
    verify_media_proxy_url,
)
from kanban.media_proxy.ssrf import (
    is_allowlisted_target_allowed,
    is_media_host_allowlisted,
    normalize_allowed_hosts,
)
from kanban.security.keys import KeyMaterial
from kanban.security.ratelimit.valkey import ValkeyRateLimiter
from kanban.settings import Settings
from kanban.tests.security.fakes import FakeValkey

if TYPE_CHECKING:
    from collections.abc import Sequence
    from ipaddress import IPv4Address, IPv6Address

VALID_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"


class _StubPrincipalResolver:
    def __init__(self, principal: PrincipalContext | None) -> None:
        self.principal = principal

    async def resolve(self, _request: object) -> PrincipalContext | None:
        return self.principal


class _StubDnsResolver:
    def __init__(
        self, host_map: dict[str, Sequence[IPv4Address | IPv6Address]] | None = None
    ) -> None:
        self.host_map = host_map or {}
        self.default = [ipaddress.ip_address("93.184.216.34")]

    async def resolve(self, host: str) -> Sequence[IPv4Address | IPv6Address]:
        return self.host_map.get(host, self.default)


class _QueuedTransport:
    def __init__(self, payloads: Sequence[bytes]) -> None:
        self._payloads = list(payloads)
        self.connections: list[dict[str, object]] = []
        self.requests: list[bytes] = []

    async def open_connection(
        self,
        ip: str,
        port: int,
        server_hostname: str,
        connect_timeout: float,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        idx = min(len(self.connections), len(self._payloads) - 1)
        self.connections.append(
            {
                "ip": ip,
                "port": port,
                "server_hostname": server_hostname,
                "connect_timeout": connect_timeout,
            }
        )
        reader = asyncio.StreamReader()
        reader.feed_data(self._payloads[idx])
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


@pytest.fixture
def keys() -> KeyMaterial:
    """Provide static test KeyMaterial."""
    return KeyMaterial(
        master_kek=b"K" * 32,
        auth_pepper=b"P" * 32,
        session_hmac_key=b"S" * 32,
        master_kek_kid="cntweb002-kek",
    )


def _png_200(body: bytes = VALID_PNG) -> bytes:
    return (
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: image/png\r\n"
        b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body
    )


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_1_authorized_happy_path_and_explicit_host_port(keys: KeyMaterial) -> None:
    """Authorized session, workspace-bound signed URL, and host:port allowlist succeed."""
    ws_id = uuid.uuid4()
    principal = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=ws_id,
        token_scopes=("session",),
    )

    resolver = _StubDnsResolver({"git.internal.lan": [ipaddress.ip_address("192.168.1.50")]})
    transport = _QueuedTransport([_png_200(), _png_200(), _png_200()])

    settings = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "KANBAN_MEDIA_PROXY_ALLOWED_HOSTS": "git.internal.lan:3000,web.internal.lan",
        }
    )
    app = create_app(settings)
    app.state.key_material = keys
    app.state.rate_limiter = ValkeyRateLimiter(FakeValkey())
    app.state.is_air_gap_enabled = lambda _ws: False
    app.state.media_proxy_service = MediaProxyService(
        resolver=resolver,
        client=PinnedTlsMediaClient(transport=transport, resolver=resolver),
        allowed_hosts=settings.media_proxy_allowed_hosts,
    )

    # 1. Workspace-bound signed URL works unauthenticated
    app.state.principal_resolver = _StubPrincipalResolver(None)
    signed_ws_url = sign_media_proxy_url(
        "https://cdn.example.com/diagram.png",
        keys,
        workspace_id=ws_id,
    )
    assert f"&ws={ws_id}&sig=" in signed_ws_url

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp_signed = await client.get(signed_ws_url)
        assert resp_signed.status_code == 200
        assert resp_signed.content == VALID_PNG

        # 2. Authenticated caller accessing explicit host:port allowlist succeeds
        app.state.principal_resolver = _StubPrincipalResolver(principal)
        resp_port = await client.get(
            "/api/v1/media-proxy",
            params={"u": "http://git.internal.lan:3000/org/repo/img.png"},
        )
        assert resp_port.status_code == 200
        assert resp_port.content == VALID_PNG
        assert transport.connections[1]["port"] == 3000

        # 3. Bare allowlisted host succeeds on standard web ports 80 and 443
        resp_80 = await client.get(
            "/api/v1/media-proxy",
            params={"u": "http://web.internal.lan/img.png"},
        )
        assert resp_80.status_code == 200
        assert transport.connections[2]["port"] == 80


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-002 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_2a_chunked_body_pre_allocation_oom_and_negative_len_closed() -> None:
    """Chunked parser validates 0 <= chunk_len <= remaining BEFORE calling readexactly."""
    client = PinnedTlsMediaClient()
    readexactly_calls: list[int] = []

    class _SpyOversizeReader:
        def __init__(self, lines: list[bytes]) -> None:
            self._lines = list(lines)

        async def readline(self) -> bytes:
            return self._lines.pop(0) if self._lines else b""

        async def readexactly(self, n: int) -> bytes:
            readexactly_calls.append(n)
            msg = f"readexactly({n}) must not be called for invalid/oversized chunk"
            raise AssertionError(msg)

    # 1. Giant 2 GiB hex chunk size fails closed BEFORE readexactly(0x7fffffff)
    giant_reader = _SpyOversizeReader([b"7fffffff\r\n"])
    with pytest.raises(ProblemException) as exc_giant:
        await client._read_chunked_body(giant_reader)  # type: ignore[arg-type] # noqa: SLF001
    assert exc_giant.value.status == 502
    assert exc_giant.value.code == "MEDIA_TOO_LARGE"
    assert readexactly_calls == []

    # 2. Negative/signed chunk size fails closed with 502 (not unhandled ValueError 500)
    for bad_line in (b"-5\r\n", b"+5\r\n", b"\r\n"):
        bad_reader = _SpyOversizeReader([bad_line])
        with pytest.raises(ProblemException) as exc_bad:
            await client._read_chunked_body(bad_reader)  # type: ignore[arg-type] # noqa: SLF001
        assert exc_bad.value.status == 502
        assert exc_bad.value.code == "MEDIA_UPSTREAM_ERROR"
        assert readexactly_calls == []

    # 3. IncompleteReadError mid-chunk returns 502 MEDIA_UPSTREAM_ERROR
    trunc_reader = asyncio.StreamReader()
    trunc_reader.feed_data(b"a\r\n123")
    trunc_reader.feed_eof()
    with pytest.raises(ProblemException) as exc_trunc:
        await client._read_chunked_body(trunc_reader)  # noqa: SLF001
    assert exc_trunc.value.status == 502
    assert exc_trunc.value.code == "MEDIA_UPSTREAM_ERROR"


@pytest.mark.asyncio
async def test_2b_http_header_caps_and_limit_overrun_closed() -> None:
    """Header count/byte limits and asyncio.LimitOverrunError fail closed with 502."""
    # 1. Too many headers (> _MAX_HEADER_COUNT)
    many_headers = "".join(f"X-H-{i}: v\r\n" for i in range(_MAX_HEADER_COUNT + 1)).encode("ascii")
    reader_many = asyncio.StreamReader()
    reader_many.feed_data(many_headers + b"\r\n")
    reader_many.feed_eof()
    with pytest.raises(ProblemException) as exc_cnt:
        await _read_http_headers(reader_many, original_host="evil.example")
    assert exc_cnt.value.status == 502
    assert exc_cnt.value.code == "MEDIA_UPSTREAM_ERROR"

    # 2. Oversized total headers (> _MAX_HEADER_BYTES = 64 KiB)
    big_val = "v" * 8000
    large_headers = "".join(f"X-Big-{i}: {big_val}\r\n" for i in range(9)).encode("ascii")
    reader_large = asyncio.StreamReader()
    reader_large.feed_data(large_headers + b"\r\n")
    reader_large.feed_eof()
    with pytest.raises(ProblemException) as exc_bytes:
        await _read_http_headers(reader_large, original_host="evil.example")
    assert exc_bytes.value.status == 502
    assert exc_bytes.value.code == "MEDIA_UPSTREAM_ERROR"

    # 3. Line exceeding _MAX_LINE_BYTES
    long_line_reader = asyncio.StreamReader()
    long_line_reader.feed_data(b"X-Long: " + b"a" * (_MAX_LINE_BYTES + 10) + b"\r\n\r\n")
    long_line_reader.feed_eof()
    with pytest.raises(ProblemException) as exc_line:
        await _readline_bounded(long_line_reader, "evil.example")
    assert exc_line.value.status == 502
    assert exc_line.value.code == "MEDIA_UPSTREAM_ERROR"

    # 4. asyncio.LimitOverrunError from StreamReader buffer limit
    overrun_reader = asyncio.StreamReader(limit=64)
    overrun_reader.feed_data(b"HTTP/1.1 200 " + b"A" * 128 + b"\r\n")
    overrun_reader.feed_eof()
    with pytest.raises(ProblemException) as exc_overrun:
        await _readline_bounded(overrun_reader, "evil.example")
    assert exc_overrun.value.status == 502
    assert exc_overrun.value.code == "MEDIA_UPSTREAM_ERROR"


@pytest.mark.asyncio
async def test_2c_request_line_corruption_spaces_control_and_non_ascii_rejected() -> None:
    """Spaces, control characters, and non-ASCII bytes fail closed in URLs and redirects."""
    for bad_url in (
        "https://cdn.example.com/a b.png",
        "https://cdn.example.com/caf\u00e9.png",
        "https://cdn.example.com/a\x7fb.png",
        "https://cdn.example.com/a\tb.png",
    ):
        with pytest.raises(ProblemException) as exc_url:
            validate_external_image_url(bad_url)
        assert exc_url.value.status == 400
        assert exc_url.value.code == "INVALID_MEDIA_URL"

    # Redirect Location with spaces or non-ASCII rejected with 502 MEDIA_REDIRECT_BLOCKED
    origin = _HopTarget(scheme="https", host="cdn.example.com", port=443, path_and_query="/a.png")
    for bad_loc in ("/has space.png", "/caf\u00e9.png"):
        with pytest.raises(ProblemException) as exc_redir:
            _resolve_and_validate_redirect_target(origin, bad_loc)
        assert exc_redir.value.status == 502
        assert exc_redir.value.code == "MEDIA_REDIRECT_BLOCKED"

    # Direct _execute_single_hop rejects unvalidated non-ASCII/whitespace path
    client = PinnedTlsMediaClient(transport=_QueuedTransport([_png_200()]))
    bad_target = _HopTarget(
        scheme="https",
        host="cdn.example.com",
        port=443,
        path_and_query="/bad path \u00e9.png",
    )
    with pytest.raises(ProblemException) as exc_hop:
        await client._execute_single_hop(  # noqa: SLF001
            ipaddress.ip_address("93.184.216.34"),
            bad_target,
        )
    assert exc_hop.value.status == 400
    assert exc_hop.value.code == "INVALID_MEDIA_URL"


@pytest.mark.asyncio
async def test_2d_allowlisted_arbitrary_port_and_http_redirect_bypass_closed() -> None:
    """Allowlisted hosts restrict ports (80/443 or host:port) and block external HTTP redirects."""
    bare_allowed = frozenset({"git.internal.lan"})
    explicit_allowed = frozenset({"git.internal.lan:3000"})

    # 1. Bare allowlisted host rejects arbitrary internal ports (5432, 6379, 3000)
    for bad_port in (3000, 5432, 6379):
        with pytest.raises(ProblemException) as exc_p:
            validate_external_image_url(
                f"http://git.internal.lan:{bad_port}/img.png",
                allowed_hosts=bare_allowed,
            )
        assert exc_p.value.status == 400
        assert exc_p.value.code == "INVALID_MEDIA_URL"

    # 2. Explicit host:port rejects other ports
    with pytest.raises(ProblemException) as exc_exp:
        validate_external_image_url(
            "http://git.internal.lan:5432/img.png",
            allowed_hosts=explicit_allowed,
        )
    assert exc_exp.value.status == 400
    assert exc_exp.value.code == "INVALID_MEDIA_URL"

    # 3. Redirect target validation enforces allowlisted port bounds too
    http_origin = _HopTarget(
        scheme="http",
        host="git.internal.lan",
        port=3000,
        path_and_query="/a.png",
    )
    with pytest.raises(ProblemException) as exc_redir_port:
        _resolve_and_validate_redirect_target(
            http_origin,
            "http://git.internal.lan:5432/secret",
            allowed_hosts=explicit_allowed,
        )
    assert exc_redir_port.value.status == 502
    assert exc_redir_port.value.code == "MEDIA_REDIRECT_BLOCKED"

    # 4. Redirect from allowlisted http:// host to non-allowlisted external http:// host BLOCKED
    with pytest.raises(ProblemException) as exc_http_ext:
        _resolve_and_validate_redirect_target(
            http_origin,
            "http://evil-external.example.com/leak.png",
            allowed_hosts=explicit_allowed,
        )
    assert exc_http_ext.value.status == 502
    assert exc_http_ext.value.code == "MEDIA_REDIRECT_BLOCKED"

    # 5. PinnedTlsMediaClient.fetch_media also rejects disallowed scheme/port on initial hop
    media_client = PinnedTlsMediaClient(transport=_QueuedTransport([_png_200()]))
    with pytest.raises(ProblemException) as exc_init_non:
        await media_client.fetch_media(
            ipaddress.ip_address("93.184.216.34"),
            "cdn.example.com",
            "/a.png",
            options=MediaFetchOptions(scheme="http", port=80),
        )
    assert exc_init_non.value.status == 400
    assert exc_init_non.value.code == "INVALID_MEDIA_URL"

    with pytest.raises(ProblemException) as exc_init_allow:
        await media_client.fetch_media(
            ipaddress.ip_address("192.168.1.50"),
            "git.internal.lan",
            "/a.png",
            options=MediaFetchOptions(scheme="http", port=5432, allowed_hosts=explicit_allowed),
        )
    assert exc_init_allow.value.status == 400
    assert exc_init_allow.value.code == "INVALID_MEDIA_URL"


@pytest.mark.asyncio
async def test_2e_workspace_air_gap_binding_and_tamper_closure(keys: KeyMaterial) -> None:
    """Signed URLs bind workspace_id and DefaultAirGapChecker(request=request) blocks air-gap."""
    ws_airgapped = uuid.uuid4()
    ws_open = uuid.uuid4()
    target_url = "https://cdn.example.com/secret.png"

    settings = Settings(deployment_mode="standalone", public_base_url="http://localhost:8080")
    app = create_app(settings)
    app.state.key_material = keys
    app.state.rate_limiter = ValkeyRateLimiter(FakeValkey())
    app.state.principal_resolver = _StubPrincipalResolver(None)
    # Intentionally leave app.state.air_gap_checker unset and app.state.media_proxy_service unset!
    # Only workspace-scoped callback on app.state is set (returns True ONLY for ws_airgapped).
    app.state.is_air_gap_enabled = lambda ws: ws == ws_airgapped

    signed_airgap = sign_media_proxy_url(target_url, keys, workspace_id=ws_airgapped)
    qs = parse_qs(urlsplit(signed_airgap).query)
    exp = qs["exp"][0]
    sig = qs["sig"][0]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # 1. Unauthenticated signed URL for air-gapped workspace returns air-gap placeholder!
        resp_gap = await client.get(signed_airgap)
        assert resp_gap.status_code == 200
        assert resp_gap.headers["x-kanban-media-status"] == "air-gap-placeholder"

        # 2. Tampering ws to non-airgapped workspace fails HMAC verification (403)
        resp_swap = await client.get(
            "/api/v1/media-proxy",
            params={"u": target_url, "exp": exp, "ws": str(ws_open), "sig": sig},
        )
        assert resp_swap.status_code == 403
        assert resp_swap.json()["code"] == "INVALID_SIGNATURE"

        # 3. Stripping ws parameter fails HMAC verification (403)
        resp_strip = await client.get(
            "/api/v1/media-proxy",
            params={"u": target_url, "exp": exp, "sig": sig},
        )
        assert resp_strip.status_code == 403
        assert resp_strip.json()["code"] == "INVALID_SIGNATURE"

        # 4. Malformed ws UUID fails closed with 403 INVALID_SIGNATURE (never 422/500)
        resp_bad_ws = await client.get(
            "/api/v1/media-proxy",
            params={"u": target_url, "exp": exp, "ws": "not-a-uuid", "sig": sig},
        )
        assert resp_bad_ws.status_code == 403
        assert resp_bad_ws.json()["code"] == "INVALID_SIGNATURE"

    # Direct signing verification check
    assert (
        verify_media_proxy_url(
            target_url,
            sig,
            keys,
            exp=int(exp),
            workspace_id=ws_airgapped,
        )
        is True
    )
    assert (
        verify_media_proxy_url(target_url, sig, keys, exp=int(exp), workspace_id=ws_open) is False
    )


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_3_standalone_settings_air_gap_and_allowlist_parsing_parity(
    keys: KeyMaterial,
) -> None:
    """Standalone settings.air_gap_mode and host:port allowlist helpers retain full parity."""
    settings = Settings(
        deployment_mode="standalone",
        public_base_url="http://localhost:8080",
        air_gap_mode=True,
    )
    app = create_app(settings)
    app.state.key_material = keys
    app.state.rate_limiter = ValkeyRateLimiter(FakeValkey())
    app.state.principal_resolver = _StubPrincipalResolver(None)

    signed = sign_media_proxy_url("https://cdn.example.com/a.png", keys)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get(signed)
    assert resp.status_code == 200
    assert resp.headers["x-kanban-media-status"] == "air-gap-placeholder"

    # Allowlist parsing edge cases
    parsed = normalize_allowed_hosts(
        "Git.Lan:3000, Web.Lan., bad:0, bad:70000, bad:port, [::1]:3000, *.wild, 10.0.0.1"
    )
    assert parsed == frozenset({"git.lan:3000", "web.lan"})
    assert is_media_host_allowlisted("git.lan", parsed) is True
    assert is_allowlisted_target_allowed("git.lan", 3000, scheme="http", allowed_hosts=parsed)
    assert not is_allowlisted_target_allowed("git.lan", 80, scheme="http", allowed_hosts=parsed)
    assert is_allowlisted_target_allowed("web.lan", None, scheme="https", allowed_hosts=parsed)
    assert not is_allowlisted_target_allowed("", 443, allowed_hosts=parsed)
    assert not is_allowlisted_target_allowed("10.0.0.1", 443, allowed_hosts=parsed)

    s_non_iter = Settings.model_validate(
        {
            "deployment_mode": "standalone",
            "public_base_url": "http://localhost:8080",
            "KANBAN_MEDIA_PROXY_ALLOWED_HOSTS": 12345,
        }
    )
    assert s_non_iter.media_proxy_allowed_hosts == frozenset()


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_4_chunked_and_header_exact_boundaries() -> None:
    """Exact 10 MiB chunked payload succeeds while +1 byte, >10k chunks, and >64 trailers fail."""
    client = PinnedTlsMediaClient()

    # 1. Exact MAX_PROXY_BYTES across two chunks passes _read_chunked_body
    half = MAX_PROXY_BYTES // 2
    rem = MAX_PROXY_BYTES - half
    exact_stream = (
        f"{half:x}\r\n".encode("ascii")
        + b"A" * half
        + b"\r\n"
        + f"{rem:x}\r\n".encode("ascii")
        + b"B" * rem
        + b"\r\n0\r\n\r\n"
    )
    reader_exact = asyncio.StreamReader(limit=MAX_PROXY_BYTES + 1024)
    reader_exact.feed_data(exact_stream)
    reader_exact.feed_eof()
    body = await client._read_chunked_body(reader_exact)  # noqa: SLF001
    assert len(body) == MAX_PROXY_BYTES

    # 2. Exact MAX_PROXY_BYTES + 1 triggers 502 MEDIA_TOO_LARGE before reading extra byte
    over_stream = (
        f"{MAX_PROXY_BYTES:x}\r\n".encode("ascii")
        + b"A" * MAX_PROXY_BYTES
        + b"\r\n1\r\nB\r\n0\r\n\r\n"
    )
    reader_over = asyncio.StreamReader(limit=MAX_PROXY_BYTES + 1024)
    reader_over.feed_data(over_stream)
    reader_over.feed_eof()
    with pytest.raises(ProblemException) as exc_over:
        await client._read_chunked_body(reader_over)  # noqa: SLF001
    assert exc_over.value.status == 502
    assert exc_over.value.code == "MEDIA_TOO_LARGE"

    # 3. Chunk count > _MAX_CHUNKS fails closed with 502 MEDIA_UPSTREAM_ERROR
    many_chunks = b"1\r\na\r\n" * (_MAX_CHUNKS + 1) + b"0\r\n\r\n"
    reader_chunks = asyncio.StreamReader()
    reader_chunks.feed_data(many_chunks)
    reader_chunks.feed_eof()
    with pytest.raises(ProblemException) as exc_chunks:
        await client._read_chunked_body(reader_chunks)  # noqa: SLF001
    assert exc_chunks.value.status == 502
    assert exc_chunks.value.code == "MEDIA_UPSTREAM_ERROR"

    # 4. Trailer lines > _MAX_TRAILER_LINES fails closed with 502 MEDIA_UPSTREAM_ERROR
    trailers = (b"X-T: 1\r\n" * (_MAX_TRAILER_LINES + 1)) + b"\r\n"
    reader_trailers = asyncio.StreamReader()
    reader_trailers.feed_data(b"0\r\n" + trailers)
    reader_trailers.feed_eof()
    with pytest.raises(ProblemException) as exc_tr:
        await client._read_chunked_body(reader_trailers)  # noqa: SLF001
    assert exc_tr.value.status == 502
    assert exc_tr.value.code == "MEDIA_UPSTREAM_ERROR"

    # 5. Exact _MAX_HEADER_COUNT succeeds
    ok_headers = "".join(f"X-Ok-{i}: v\r\n" for i in range(_MAX_HEADER_COUNT)).encode("ascii")
    reader_ok_h = asyncio.StreamReader()
    reader_ok_h.feed_data(ok_headers + b"\r\n")
    reader_ok_h.feed_eof()
    parsed_h = await _read_http_headers(reader_ok_h, original_host="ok.example")
    assert len(parsed_h) == _MAX_HEADER_COUNT
