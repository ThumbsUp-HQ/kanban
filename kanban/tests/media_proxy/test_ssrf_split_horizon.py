# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for metadata IP denies, allowlist LDH, downgrades, and generic errors (KAN-971)."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kanban.api.problems import ProblemException
from kanban.media_proxy.client import (
    MAX_PROXY_BYTES,
    MediaFetchOptions,
    PinnedTlsMediaClient,
    _HopTarget,
    _parse_status_code,
    _read_http_headers,
    _readline_bounded,
    _resolve_and_validate_redirect_target,
)
from kanban.media_proxy.ssrf import (
    HARD_DENIED_METADATA_NETWORKS as MEDIA_METADATA_NETS,
)
from kanban.media_proxy.ssrf import (
    _is_valid_allowlist_hostname,
    is_allowed_split_horizon_ip,
    is_allowlisted_target_allowed,
    is_media_host_allowlisted,
    normalize_allowed_hosts,
    resolve_and_select_pinned_ip,
)
from kanban.security.ssrf import (
    HARD_DENIED_METADATA_NETWORKS,
    DefaultAsyncHostResolver,
    is_hard_denied_metadata_ip,
    is_public_global_ip,
    validate_not_redirect,
)
from kanban.security.ssrf import (
    resolve_and_select_pinned_ip as shared_resolve_and_select_pinned_ip,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from ipaddress import IPv4Address, IPv6Address


class _StubResolver:
    def __init__(self, records: Sequence[IPv4Address | IPv6Address]) -> None:
        self._records = list(records)

    async def resolve(self, _host: str) -> Sequence[IPv4Address | IPv6Address]:
        return self._records


class _RawResponseTransport:
    def __init__(self, raw_response: bytes) -> None:
        self._raw = raw_response
        self.connect_calls = 0

    async def open_connection(
        self,
        ip: str,  # noqa: ARG002
        port: int,  # noqa: ARG002
        server_hostname: str,  # noqa: ARG002
        connect_timeout: float,  # noqa: ARG002
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        self.connect_calls += 1
        reader = asyncio.StreamReader()
        reader.feed_data(self._raw)
        reader.feed_eof()
        writer = MagicMock()
        writer.write = MagicMock()
        writer.close = MagicMock()
        writer.drain = AsyncMock()
        writer.wait_closed = AsyncMock()
        return reader, writer


_METADATA_AND_LOCAL_NAT64_IPS: tuple[str, ...] = (
    "169.254.169.254",
    "169.254.170.2",
    "169.254.0.1",
    "100.100.100.200",
    "fd00:ec2::254",
    "64:ff9b:1::1",
    "64:ff9b:1::a9fe:a9fe",
    "168.63.129.16",
    # IPv4-mapped IPv6 variants
    "::ffff:169.254.169.254",
    "::ffff:169.254.170.2",
    "::ffff:100.100.100.200",
    "::ffff:168.63.129.16",
    # Well-known NAT64 (64:ff9b::/96) variants
    "64:ff9b::a9fe:a9fe",
    "64:ff9b::a9fe:aa02",
    "64:ff9b::6464:64c8",
    "64:ff9b::a83f:8110",
    # 6to4 (2002::/16) metadata variants
    "2002:a9fe:a9fe::1",
    "2002:a83f:8110::1",
    # Teredo (2001:0000::/32) server and client=169.254.169.254 (~0xa9fea9fe=0x56015601)
    "2001:0000:a9fe:a9fe:0000:0000:a2b3:c4d5",
    "2001:0000:4136:e378:8000:63bf:5601:5601",
)


def test_shared_hard_denied_metadata_networks_constant() -> None:
    """HARD_DENIED_METADATA_NETWORKS is shared across security and media_proxy modules."""
    assert MEDIA_METADATA_NETS is HARD_DENIED_METADATA_NETWORKS
    expected = {
        ipaddress.ip_network("169.254.0.0/16"),
        ipaddress.ip_network("100.100.100.200/32"),
        ipaddress.ip_network("fd00:ec2::254/128"),
        ipaddress.ip_network("64:ff9b:1::/48"),
        ipaddress.ip_network("168.63.129.16/32"),
    }
    assert set(HARD_DENIED_METADATA_NETWORKS) == expected
    assert is_hard_denied_metadata_ip(ipaddress.ip_address("100.100.100.200")) is True
    assert is_hard_denied_metadata_ip(ipaddress.ip_address("100.90.1.2")) is False


@pytest.mark.parametrize("ip_str", _METADATA_AND_LOCAL_NAT64_IPS)
@pytest.mark.asyncio
async def test_metadata_ips_never_bypassed_even_when_allowlisted(
    ip_str: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Cloud metadata and RFC 8215 local NAT64 IPs fail closed even for allowlisted hosts."""
    assert is_public_global_ip(ip_str) is False
    assert is_allowed_split_horizon_ip(ip_str) is False

    allowed = frozenset({"git.internal.local"})
    resolver = _StubResolver([ipaddress.ip_address(ip_str)])
    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(ProblemException) as exc_info,
    ):
        await resolve_and_select_pinned_ip(
            "git.internal.local",
            resolver=resolver,
            allowed_hosts=allowed,
        )

    assert exc_info.value.status == 403
    assert exc_info.value.code == "MEDIA_HOST_BLOCKED"
    detail = str(exc_info.value.detail)
    assert ip_str not in detail
    assert "git.internal.local" not in detail
    assert "blocked by egress policy" in detail.lower()
    assert any("forbidden IP" in rec.message for rec in caplog.records)


def test_split_horizon_still_allows_rfc1918_and_cgnat_non_metadata() -> None:
    """Non-metadata RFC1918, CGNAT, and ULA remain allowed for split-horizon allowlists."""
    for ip_str in ("10.0.0.5", "172.16.0.10", "192.168.1.50", "100.90.1.2", "fd00::1234"):
        assert is_public_global_ip(ip_str) is False
        assert is_allowed_split_horizon_ip(ip_str) is True


def test_strict_allowlist_hostname_validation() -> None:
    """Allowlist hostname validator enforces ASCII, <=253 chars, and strict LDH labels."""
    valid_hosts = (
        "git.internal.local",
        "localhost",
        "a.b-c.example",
        f"{'a' * 63}.example.com",
    )
    for host in valid_hosts:
        assert _is_valid_allowlist_hostname(host) is True

    invalid_hosts = (
        "",
        "ex\u00e4mple.com",  # non-ASCII
        "a" * 254,  # oversized
        f"{'a' * 64}.example.com",  # label > 63
        "git..example.com",  # empty label
        ".example.com",  # leading dot / empty label
        "git.example.com.",  # trailing dot (caller strips single trailing dot)
        "-bad.example.com",  # leading hyphen
        "bad-.example.com",  # trailing hyphen
        "bad_label.example.com",  # underscore
        "*.example.com",  # wildcard
        "192.168.1.10",  # IPv4 literal
        "::1",  # IPv6 literal
        "0177.0.0.1",  # octal/numeric-TLD IPv4 trick
        "127.1",  # short numeric IPv4 trick
        "0x7f000001",  # single-label hex IPv4 trick
    )
    for host in invalid_hosts:
        assert _is_valid_allowlist_hostname(host) is False, f"Should reject {host!r}"

    # Multi-dot and numeric-TLD rejected directly by is_media_host_allowlisted / target check
    allowed_set = frozenset({"git.internal.local"})
    for bad in ("git.internal.local..", "0177.0.0.1", "0x7f000001", "git..internal.local"):
        assert is_media_host_allowlisted(bad, allowed_hosts=allowed_set) is False
        assert is_allowlisted_target_allowed(bad, 443, allowed_hosts=allowed_set) is False

    normalized = normalize_allowed_hosts(
        "git.internal.local., git..bad, -lead.local, tail-.local, ex\u00e4mple.com, "
        "double.dot.., forgejo.lan:3000"
    )
    assert normalized == frozenset({"git.internal.local", "forgejo.lan:3000"})


@pytest.mark.parametrize("status_code", [301, 302, 303, 307, 308])
@pytest.mark.asyncio
async def test_https_to_http_redirect_downgrade_blocked_even_allowlisted(
    status_code: int,
) -> None:
    """Unconditionally block HTTPS->HTTP redirects across 301/302/303/307/308 even allowlisted."""
    allowed = frozenset({"git.internal.local", "git.internal.local:3000"})
    raw_resp = (
        f"HTTP/1.1 {status_code} Redirect\r\n"
        "Location: http://git.internal.local:3000/img.png\r\n\r\n"
    ).encode("ascii")
    transport = _RawResponseTransport(raw_resp)
    client = PinnedTlsMediaClient(
        transport=transport,
        resolver=_StubResolver([ipaddress.ip_address("192.168.1.10")]),
        allowed_hosts=allowed,
    )

    with pytest.raises(ProblemException) as exc_info:
        await client.fetch_media(
            ipaddress.ip_address("93.184.216.34"),
            "origin.example.com",
            "/pic.png",
            options=MediaFetchOptions(scheme="https", port=443, allowed_hosts=allowed),
        )

    assert exc_info.value.status == 502
    assert exc_info.value.code == "MEDIA_REDIRECT_BLOCKED"
    detail = str(exc_info.value.detail)
    assert "downgrade" in detail.lower()
    assert "origin.example.com" not in detail
    assert "git.internal.local" not in detail

    # Also verify HTTP -> HTTPS upgrade remains allowed.
    http_origin = _HopTarget(
        scheme="http", host="git.internal.local", port=3000, path_and_query="/a.png"
    )
    upgraded = _resolve_and_validate_redirect_target(
        http_origin,
        "https://cdn.example.com/a.png",
        allowed_hosts=allowed,
    )
    assert upgraded.scheme == "https"
    assert upgraded.host == "cdn.example.com"


@pytest.mark.parametrize(
    ("host", "ip_str", "allowed"),
    [
        ("public.example.com", "10.0.0.5", frozenset()),
        ("public.example.com", "168.63.129.16", frozenset()),
        ("public.example.com", "169.254.169.254", frozenset()),
        ("git.internal.local", "169.254.169.254", frozenset({"git.internal.local"})),
        ("git.internal.local", "100.100.100.200", frozenset({"git.internal.local"})),
        ("git.internal.local", "fd00:ec2::254", frozenset({"git.internal.local"})),
        ("git.internal.local", "64:ff9b:1::1", frozenset({"git.internal.local"})),
        ("git.internal.local", "127.0.0.1", frozenset({"git.internal.local"})),
    ],
)
@pytest.mark.asyncio
async def test_fetch_media_revalidates_initial_ip(
    host: str,
    ip_str: str,
    allowed: frozenset[str],
) -> None:
    """Direct fetch_media calls reject disallowed initial_ip with zero socket connections."""
    transport = _RawResponseTransport(b"")
    client = PinnedTlsMediaClient(transport=transport, allowed_hosts=allowed)

    with pytest.raises(ProblemException) as exc_info:
        await client.fetch_media(
            ipaddress.ip_address(ip_str),
            host,
            "/asset.png",
            options=MediaFetchOptions(scheme="https", port=443, allowed_hosts=allowed),
        )

    assert exc_info.value.status == 403
    assert exc_info.value.code == "MEDIA_HOST_BLOCKED"
    assert ip_str not in str(exc_info.value.detail)
    assert host not in str(exc_info.value.detail)
    assert transport.connect_calls == 0


@pytest.mark.asyncio
async def test_generic_client_safe_errors_and_sanitized_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Client RFC 9457 errors omit raw IP, host, DNS error, HTTP status, and non-HTTP banners."""
    banner = b"SSH-2.0-OpenSSH_9.6p1 secret-host\r\n"
    with caplog.at_level(logging.WARNING):
        with pytest.raises(ProblemException) as exc_banner:
            _parse_status_code(banner, "internal.example.com")
        assert exc_banner.value.code == "MEDIA_UPSTREAM_ERROR"
        assert "OpenSSH" not in str(exc_banner.value.detail)
        assert "internal.example.com" not in str(exc_banner.value.detail)

        with pytest.raises(ProblemException) as exc_status:
            _parse_status_code(b"HTTP/1.1 403 Forbidden\r\n", "internal.example.com")
        assert exc_status.value.code == "MEDIA_UPSTREAM_ERROR"
        assert "403" not in str(exc_status.value.detail)
        assert "internal.example.com" not in str(exc_status.value.detail)

        with pytest.raises(ProblemException) as exc_redir:
            validate_not_redirect(
                302,
                "internal.example.com",
                error_code="MEDIA_REDIRECT_BLOCKED",
                error_title="Media Redirect Blocked",
            )
        assert exc_redir.value.code == "MEDIA_REDIRECT_BLOCKED"
        assert "302" not in str(exc_redir.value.detail)
        assert "internal.example.com" not in str(exc_redir.value.detail)

        # Shared SSRF_HOST_BLOCKED omits raw resolved IP, host, and DNS exception details.
        with pytest.raises(ProblemException) as exc_ip:
            await shared_resolve_and_select_pinned_ip(
                "secret.example.com",
                resolver=_StubResolver([ipaddress.ip_address("169.254.169.254")]),
            )
        assert exc_ip.value.code == "SSRF_HOST_BLOCKED"
        assert "169.254.169.254" not in str(exc_ip.value.detail)
        assert "secret.example.com" not in str(exc_ip.value.detail)

        class _BoomResolver:
            async def resolve(self, _host: str) -> Sequence[IPv4Address]:
                msg = "SERVFAIL internal-dns.corp:53"
                raise RuntimeError(msg)

        with pytest.raises(ProblemException) as exc_dns:
            await shared_resolve_and_select_pinned_ip(
                "secret.example.com",
                resolver=_BoomResolver(),
            )
        assert exc_dns.value.code == "SSRF_HOST_BLOCKED"
        assert "SERVFAIL" not in str(exc_dns.value.detail)
        assert "internal-dns.corp" not in str(exc_dns.value.detail)

        resolver = DefaultAsyncHostResolver(
            port=443, error_code="SSRF_HOST_BLOCKED", error_title="SSRF Blocked"
        )
        with patch("asyncio.get_running_loop") as mock_loop_fn:
            mock_loop = AsyncMock()
            mock_loop.getaddrinfo = AsyncMock(
                side_effect=socket.gaierror("secret-gaierror\r\nforged")
            )
            mock_loop_fn.return_value = mock_loop
            with pytest.raises(ProblemException) as exc_gai:
                await resolver.resolve("evil\r\nhost.example.com")
        assert exc_gai.value.code == "SSRF_HOST_BLOCKED"
        assert "secret-gaierror" not in str(exc_gai.value.detail)
        assert "host.example.com" not in str(exc_gai.value.detail)

    # Verify CRLF injection characters were sanitized out of server logs.
    for rec in caplog.records:
        assert "\r" not in rec.message
        assert "\n" not in rec.message


@pytest.mark.asyncio
async def test_tunnel_ip_blocks_and_415_content_type_not_reflected(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Block 6to4/Teredo private endpoints and avoid reflecting raw 415 Content-Type."""
    for tunnel_ip in ("2002:0a00:0001::1", "2002:7f00:0001::1"):
        assert is_public_global_ip(tunnel_ip) is False
        assert is_allowed_split_horizon_ip(tunnel_ip) is False

    xss_ct_resp = (
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: text/html; x=<script>alert(1)</script>\r\n"
        b"Content-Length: 4\r\n\r\ntest"
    )
    client_415 = PinnedTlsMediaClient(transport=_RawResponseTransport(xss_ct_resp))
    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(ProblemException) as exc_415,
    ):
        await client_415.fetch_media(
            ipaddress.ip_address("93.184.216.34"),
            "cdn.example.com",
            "/evil.png",
        )
    assert exc_415.value.status == 415
    assert exc_415.value.code == "MEDIA_TYPE_DISALLOWED"
    assert "<script>" not in str(exc_415.value.detail)
    assert "text/html" not in str(exc_415.value.detail)
    for rec in caplog.records:
        assert "\r" not in rec.message
        assert "\n" not in rec.message


@pytest.mark.asyncio
async def test_client_bounded_read_header_and_redirect_errors() -> None:
    """Verify generic client-safe errors across redirect, line, and header guards."""
    http_origin = _HopTarget(
        scheme="http", host="git.internal.local", port=3000, path_and_query="/a.png"
    )
    allowed = frozenset({"git.internal.local:3000"})

    # Disallowed non-ASCII / control character in redirect URL
    with pytest.raises(ProblemException) as exc_ascii:
        _resolve_and_validate_redirect_target(
            http_origin, "https://example.com/\x7fbad.png", allowed_hosts=allowed
        )
    assert exc_ascii.value.code == "MEDIA_REDIRECT_BLOCKED"

    # Non-allowlisted HTTP redirect (same scheme http -> http)
    with pytest.raises(ProblemException) as exc_http:
        _resolve_and_validate_redirect_target(
            http_origin, "http://other.example.com/a.png", allowed_hosts=allowed
        )
    assert exc_http.value.code == "MEDIA_REDIRECT_BLOCKED"

    # Allowlisted host on disallowed port
    with pytest.raises(ProblemException) as exc_port:
        _resolve_and_validate_redirect_target(
            http_origin, "http://git.internal.local:9999/a.png", allowed_hosts=allowed
        )
    assert exc_port.value.code == "MEDIA_REDIRECT_BLOCKED"

    # _readline_bounded: LimitOverrunError and oversized line
    class _OverrunReader:
        async def readline(self) -> bytes:
            msg = "too long"
            raise asyncio.LimitOverrunError(msg, 10)

    with pytest.raises(ProblemException) as exc_overrun:
        await _readline_bounded(_OverrunReader(), "secret.host")  # type: ignore[arg-type]
    assert exc_overrun.value.code == "MEDIA_UPSTREAM_ERROR"
    assert "secret.host" not in str(exc_overrun.value.detail)

    big_line_reader = asyncio.StreamReader()
    big_line_reader.feed_data(b"X" * 32 + b"\r\n")
    big_line_reader.feed_eof()
    with pytest.raises(ProblemException) as exc_bigline:
        await _readline_bounded(big_line_reader, "secret.host", max_bytes=16)
    assert exc_bigline.value.code == "MEDIA_UPSTREAM_ERROR"
    assert "secret.host" not in str(exc_bigline.value.detail)

    # _read_http_headers: header count limit exceeded
    many_headers = asyncio.StreamReader()
    for i in range(130):
        many_headers.feed_data(f"X-H-{i}: val\r\n".encode("ascii"))
    many_headers.feed_data(b"\r\n")
    many_headers.feed_eof()
    with pytest.raises(ProblemException) as exc_hdrs:
        await _read_http_headers(many_headers, original_host="secret.host")
    assert exc_hdrs.value.code == "MEDIA_UPSTREAM_ERROR"
    assert "secret.host" not in str(exc_hdrs.value.detail)


@pytest.mark.asyncio
async def test_client_chunked_body_error_responses() -> None:
    """Verify generic client-safe errors across malformed/oversized chunked responses."""
    hdr = b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nTransfer-Encoding: chunked\r\n\r\n"
    pub_ip = ipaddress.ip_address("93.184.216.34")

    for bad_body in (
        b"\r\n",
        b"+4\r\n",
        b"-4\r\n",
        b"NOTHEX\r\n",
        b"0\r\n" + (b"X-T: v\r\n" * 70),
        b"10\r\nonly4",
        (b"1\r\na\r\n" * 10_002) + b"0\r\n\r\n",
    ):
        client = PinnedTlsMediaClient(transport=_RawResponseTransport(hdr + bad_body))
        with pytest.raises(ProblemException) as exc_cs:
            await client.fetch_media(pub_ip, "cdn.example.com", "/img.png")
        assert exc_cs.value.code == "MEDIA_UPSTREAM_ERROR"
        assert "NOTHEX" not in str(exc_cs.value.detail)
        assert "cdn.example.com" not in str(exc_cs.value.detail)

    oversized_body = f"{MAX_PROXY_BYTES + 1:x}\r\n".encode("ascii")
    client_big = PinnedTlsMediaClient(transport=_RawResponseTransport(hdr + oversized_body))
    with pytest.raises(ProblemException) as exc_big:
        await client_big.fetch_media(pub_ip, "cdn.example.com", "/img.png")
    assert exc_big.value.code == "MEDIA_TOO_LARGE"
