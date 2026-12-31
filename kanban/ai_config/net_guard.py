# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Network security guards for AI endpoints: resolve-then-check SSRF defense."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import urllib.parse
from typing import TYPE_CHECKING, Any

from kanban.security.ssrf import (
    HARD_DENIED_METADATA_NETWORKS,
    is_hard_denied_metadata_ip,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence
    from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network

__all__ = [
    "HARD_DENIED_METADATA_NETWORKS",
    "HARD_DENIED_NETWORKS",
    "IPV6_ULA_NETWORKS",
    "LOCAL_AND_PRIVATE_CIDRS",
    "LOOPBACK_NETWORKS",
    "PRIVATE_LAN_NETWORKS",
    "PRIVATE_LAN_TLDS",
    "RFC1918_NETWORKS",
    "EgressDeniedError",
    "Resolver",
    "SSRFBlockedError",
    "enforce_local_private_egress",
    "is_hard_denied",
    "is_hard_denied_metadata_ip",
    "is_local_base_url",
    "is_local_or_private_ip",
    "is_private_lan_hostname",
    "resolve_and_pin",
]

_GETADDRINFO_TUPLE_LEN: int = 5
_DNS_RESOLVE_TIMEOUT_SECONDS: float = 2.0
_NAT64_PREFIX: IPv6Network = ipaddress.IPv6Network("64:ff9b::/96")
_NAT64_LOCAL_PREFIX: IPv6Network = ipaddress.IPv6Network("64:ff9b:1::/48")

# Hard-denied network ranges protecting cloud metadata, link-local, reserved, and multicast
HARD_DENIED_NETWORKS: tuple[IPv4Network | IPv6Network, ...] = (
    *HARD_DENIED_METADATA_NETWORKS,
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("255.255.255.255/32"),
    ipaddress.ip_network("fec0::/10"),
    ipaddress.ip_network("ff00::/8"),
    ipaddress.ip_network("::ffff:169.254.0.0/112"),
    ipaddress.ip_network("::ffff:100.64.0.0/106"),
)

RFC1918_NETWORKS: tuple[IPv4Network, ...] = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

IPV6_ULA_NETWORKS: tuple[IPv6Network, ...] = (ipaddress.IPv6Network("fc00::/7"),)

LOOPBACK_NETWORKS: tuple[IPv4Network | IPv6Network, ...] = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
)

PRIVATE_LAN_NETWORKS: tuple[IPv4Network | IPv6Network, ...] = (
    *LOOPBACK_NETWORKS,
    *RFC1918_NETWORKS,
    *IPV6_ULA_NETWORKS,
)

# Canonical alias for private and local CIDR ranges
LOCAL_AND_PRIVATE_CIDRS: tuple[IPv4Network | IPv6Network, ...] = PRIVATE_LAN_NETWORKS

_LOOPBACK_HOSTS: frozenset[str] = frozenset(
    {"127.0.0.1", "::1", "[::1]", "localhost", "localhost.localdomain"}
)

PRIVATE_LAN_TLDS: tuple[str, ...] = (
    ".local",
    ".lan",
    ".internal",
    ".home",
    ".home.arpa",
    ".corp",
    ".intranet",
    ".private",
    ".test",
)

type Resolver = Callable[[str, int], Awaitable[Sequence[Any]]]


class EgressDeniedError(Exception):
    """Raised when network egress is denied due to SSRF protection or CIDR policy."""

    def __init__(self, message: str, code: str = "EGRESS_DENIED") -> None:
        """Initialize egress denial with diagnostic error code."""
        super().__init__(message)
        self.message: str = message
        self.code: str = code


class SSRFBlockedError(EgressDeniedError):
    """Raised when an HTTP endpoint resolves to a public or forbidden IP address."""

    def __init__(self, message: str, code: str = "SSRF_BLOCKED") -> None:
        """Initialize SSRF blocked error with diagnostic error code."""
        super().__init__(message, code=code)


def _unwrap_nat64_ip(ip: IPv4Address | IPv6Address) -> IPv4Address | None:
    """Extract embedded IPv4 address from RFC 6052 / RFC 8215 NAT64 IPv6 prefixes."""
    if isinstance(ip, ipaddress.IPv6Address) and (ip in _NAT64_PREFIX or ip in _NAT64_LOCAL_PREFIX):
        return ipaddress.IPv4Address(ip.packed[-4:])
    return None


def is_hard_denied(ip: IPv4Address | IPv6Address) -> bool:
    """Check if an IP address belongs to any unconditionally denied metadata/link-local network."""
    if is_hard_denied_metadata_ip(ip) or any(ip in network for network in HARD_DENIED_NETWORKS):
        return True

    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None and any(
            ip.ipv4_mapped in network for network in HARD_DENIED_NETWORKS
        ):
            return True
        if ip.sixtofour is not None and any(
            ip.sixtofour in network for network in (*HARD_DENIED_NETWORKS, *PRIVATE_LAN_NETWORKS)
        ):
            return True
        if ip.teredo is not None and any(
            addr in network
            for addr in ip.teredo
            for network in (*HARD_DENIED_NETWORKS, *PRIVATE_LAN_NETWORKS)
        ):
            return True
        nat64_v4 = _unwrap_nat64_ip(ip)
        if nat64_v4 is not None and (
            ip in _NAT64_LOCAL_PREFIX
            or any(nat64_v4 in network for network in HARD_DENIED_NETWORKS)
            or any(nat64_v4 in network for network in PRIVATE_LAN_NETWORKS)
        ):
            return True

    return False


def is_local_or_private_ip(ip: IPv4Address | IPv6Address) -> bool:
    """Check if an IP address belongs to loopback, RFC1918, or IPv6 ULA without hard denial."""
    if is_hard_denied(ip):
        return False

    for network in PRIVATE_LAN_NETWORKS:
        if ip in network:
            return True

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        mapped = ip.ipv4_mapped
        for network in PRIVATE_LAN_NETWORKS:
            if mapped in network:
                return True

    return False


_DNS_LABEL_RE = re.compile(r"^[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?$")
_MAX_DNS_HOSTNAME_LEN: int = 253
_INTEGER_BASE_PREFIXES: dict[str, int] = {"0x": 16, "0o": 8, "0b": 2}
_PREFIX_LEN: int = 2


def _is_integer_ip_encoding(label: str) -> bool:
    """Detect decimal, octal, or hex integer IP forms (e.g. 134744072, 0x08080808)."""
    if label.isdigit():
        return True
    prefix = label[:_PREFIX_LEN]
    base = _INTEGER_BASE_PREFIXES.get(prefix)
    if base is not None and len(label) > _PREFIX_LEN:
        try:
            int(label[_PREFIX_LEN:], base)
        except ValueError:
            return False
        return True
    return False


def is_private_lan_hostname(host: str) -> bool:
    """Syntactic classification hint for loopback, single-label service, or private LAN hosts.

    SECURITY WARNING: This helper performs syntactic hostname classification ONLY (for example,
    deciding whether plain HTTP may be configured for an unrouted LAN endpoint). It MUST NOT be
    relied upon alone as an air-gap or SSRF security boundary because hostile DNS, split-horizon
    records, or integer IP representations can spoof syntactic checks; always pair with
    ``resolve_and_pin`` or ``enforce_local_private_egress`` against ``LOCAL_AND_PRIVATE_CIDRS``.
    """
    raw = host.strip()
    cleaned = raw.strip("[]").lower()
    if cleaned in _LOOPBACK_HOSTS:
        return True
    if not raw or raw.startswith("[") or raw.endswith("]") or ":" in cleaned:
        return False
    cleaned = cleaned.removesuffix(".")
    if cleaned in _LOOPBACK_HOSTS:
        return True
    valid_syntax = (
        bool(cleaned)
        and len(cleaned) <= _MAX_DNS_HOSTNAME_LEN
        and ".." not in cleaned
        and not cleaned.startswith(".")
    )
    labels = cleaned.split(".") if valid_syntax else []
    if not valid_syntax or any(not _DNS_LABEL_RE.fullmatch(label) for label in labels):
        return False
    if len(labels) == 1 and _is_integer_ip_encoding(labels[0]):
        return False
    return any(cleaned.endswith(tld) for tld in PRIVATE_LAN_TLDS) or "." not in cleaned


def is_local_base_url(url: str | None) -> bool:
    """Syntactic check whether a base URL targets loopback, RFC1918, ULA, or private LAN host.

    Note: Caller must still invoke ``enforce_local_private_egress`` or ``resolve_and_pin``
    before network transport to verify resolved DNS IPs match ``LOCAL_AND_PRIVATE_CIDRS``.
    """
    trimmed = (url or "").strip()
    if not trimmed:
        return False
    try:
        parsed = urllib.parse.urlsplit(trimmed)
    except ValueError:
        return False
    host = (parsed.hostname or "").strip("[]").lower().rstrip(".")
    if (
        parsed.scheme.lower() not in ("http", "https")
        or parsed.username is not None
        or parsed.password is not None
        or not host
    ):
        return False
    if host in _LOOPBACK_HOSTS:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return is_private_lan_hostname(host)
    return is_local_or_private_ip(ip)


def _is_in_allowed_cidrs(
    ip: IPv4Address | IPv6Address,
    allowed_cidrs: Sequence[IPv4Network | IPv6Network],
) -> bool:
    for cidr in allowed_cidrs:
        if ip in cidr:
            return True

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        mapped = ip.ipv4_mapped
        for cidr in allowed_cidrs:
            if mapped in cidr:
                return True

    return False


def _extract_ip(entry: object) -> IPv4Address | IPv6Address:
    if isinstance(entry, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        return entry
    if isinstance(entry, str):
        return ipaddress.ip_address(entry)
    if isinstance(entry, (tuple, list)) and len(entry) >= _GETADDRINFO_TUPLE_LEN:
        sockaddr = entry[4]
        if isinstance(sockaddr, (tuple, list)) and len(sockaddr) >= 1:
            return ipaddress.ip_address(str(sockaddr[0]))
    msg = f"Unable to parse IP address from resolver record: {entry!r}"
    raise ValueError(msg)


def _check_literal_ip(
    host: str,
    allowed_cidrs: Sequence[IPv4Network | IPv6Network] | None,
) -> IPv4Address | IPv6Address | None:
    cleaned = host.strip("[]").rstrip(".")
    try:
        literal_ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return None

    if is_hard_denied(literal_ip):
        msg = f"Host '{host}' resolves to hard-denied metadata or link-local network"
        raise EgressDeniedError(msg, code="OLLAMA_METADATA_DENIED")
    if allowed_cidrs is not None and not _is_in_allowed_cidrs(literal_ip, allowed_cidrs):
        msg = f"Host '{host}' is outside allowed CIDRs"
        raise EgressDeniedError(msg, code="OLLAMA_CIDR_DENIED")

    return literal_ip


async def _resolve_ips(
    host: str,
    port: int,
    resolver: Resolver | None,
) -> list[IPv4Address | IPv6Address]:
    try:
        async with asyncio.timeout(_DNS_RESOLVE_TIMEOUT_SECONDS):
            if resolver is not None:
                raw_results = await resolver(host, port)
            else:
                loop = asyncio.get_running_loop()
                raw_results = await loop.getaddrinfo(host, port)
    except TimeoutError as err:
        msg = (
            f"DNS resolution timed out for host '{host}' after {_DNS_RESOLVE_TIMEOUT_SECONDS:.1f}s"
        )
        raise SSRFBlockedError(msg, code="SSRF_BLOCKED") from err

    if not raw_results:
        msg = f"DNS resolution for '{host}' returned zero addresses"
        raise EgressDeniedError(msg, code="OLLAMA_CIDR_DENIED")

    return [_extract_ip(item) for item in raw_results]


async def resolve_and_pin(
    host: str,
    port: int,
    allowed_cidrs: Sequence[IPv4Network | IPv6Network] | None = None,
    *,
    resolver: Resolver | None = None,
) -> IPv4Address | IPv6Address:
    """Resolve host and verify all resolved addresses against allowed and denied CIDRs.

    Raises EgressDeniedError with code 'OLLAMA_METADATA_DENIED' if any address matches
    cloud metadata or link-local ranges, or 'OLLAMA_CIDR_DENIED' if any address
    falls outside the allowed CIDR list.
    """
    literal = _check_literal_ip(host, allowed_cidrs)
    if literal is not None:
        return literal

    parsed_ips = await _resolve_ips(host, port, resolver)

    # Multi-record rebinding defense: EVERY resolved address must be tested
    for ip in parsed_ips:
        if is_hard_denied(ip):
            msg = f"DNS resolution for '{host}' contains hard-denied metadata IP '{ip}'"
            raise EgressDeniedError(msg, code="OLLAMA_METADATA_DENIED")

    if allowed_cidrs is not None:
        for ip in parsed_ips:
            if not _is_in_allowed_cidrs(ip, allowed_cidrs):
                msg = (
                    f"DNS resolution for '{host}' contains unapproved IP '{ip}' "
                    "outside allowed CIDRs"
                )
                raise EgressDeniedError(msg, code="OLLAMA_CIDR_DENIED")

    return parsed_ips[0]


async def enforce_local_private_egress(
    base_url: str | None,
    *,
    resolver: Resolver | None = None,
) -> IPv4Address | IPv6Address:
    """Enforce air-gap egress policy by resolving base_url and verifying LOCAL_AND_PRIVATE_CIDRS.

    Rejects missing, malformed, non-HTTP(S), userinfo-containing, metadata, or public-IP targets
    with ``EgressDeniedError(..., code='AIR_GAP_EGRESS_DENIED')`` even when a hostname matches a
    syntactic LAN suffix such as ``.local`` or ``.internal``.
    """
    if base_url is None or not base_url.strip():
        msg = "Air-gap egress denied: provider base_url is missing"
        raise EgressDeniedError(msg, code="AIR_GAP_EGRESS_DENIED")
    trimmed = base_url.strip()
    try:
        parsed = urllib.parse.urlsplit(trimmed)
        port = parsed.port
    except ValueError as err:
        msg = f"Air-gap egress denied: invalid provider base_url '{trimmed}'"
        raise EgressDeniedError(msg, code="AIR_GAP_EGRESS_DENIED") from err

    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        msg = f"Air-gap egress denied: unsupported URL scheme '{parsed.scheme}'"
        raise EgressDeniedError(msg, code="AIR_GAP_EGRESS_DENIED")
    if parsed.username is not None or parsed.password is not None:
        msg = "Air-gap egress denied: base_url must not contain userinfo"
        raise EgressDeniedError(msg, code="AIR_GAP_EGRESS_DENIED")

    host = (parsed.hostname or "").strip("[]").lower().rstrip(".")
    if not host:
        msg = "Air-gap egress denied: provider base_url lacks hostname"
        raise EgressDeniedError(msg, code="AIR_GAP_EGRESS_DENIED")

    resolved_port = port if port is not None else (443 if scheme == "https" else 80)
    try:
        return await resolve_and_pin(
            host,
            resolved_port,
            LOCAL_AND_PRIVATE_CIDRS,
            resolver=resolver,
        )
    except EgressDeniedError as err:
        raise EgressDeniedError(str(err), code="AIR_GAP_EGRESS_DENIED") from err
