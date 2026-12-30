"""Spoof-resistant client IP resolution with trusted proxy traversal (S2.4, S3.3).

Exposes resolve_client_ip for resolving peer identifiers from ASGI scopes while
protecting against multi-header X-Forwarded-For spoofing, untrusted X-Real-IP
fallback, missing client scope fail-open defaults, and IPv6 subnet rotation.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import TYPE_CHECKING, Any, Final

from kanban.settings import get_settings

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from kanban.settings import Settings

_UNKNOWN_CLIENT_IP: Final[str] = "unknown"
_logger: Final[logging.Logger] = logging.getLogger(__name__)


def _is_overbroad_network(network: IPv4Network | IPv6Network) -> bool:
    """Return True for /0 networks (0.0.0.0/0, ::/0) that would trust every peer."""
    return network.prefixlen == 0


def _get_raw_trusted_proxies(
    settings_loader: Callable[[], Settings] | None = None,
) -> str:
    """Retrieve raw trusted proxies string from environment or application settings."""
    raw_env = (
        os.environ.get("KB_TRUSTED_PROXIES", "").strip()
        or os.environ.get("KANBAN_TRUSTED_PROXIES", "").strip()
    )
    if not raw_env:
        loader = settings_loader if settings_loader is not None else get_settings
        try:
            raw_env = loader().trusted_proxies
        except (RuntimeError, ValueError):
            return ""
    return raw_env


def _parse_trusted_networks(
    trusted: Sequence[IPv4Network | IPv6Network | str] | str | None,
) -> tuple[IPv4Network | IPv6Network, ...]:
    """Parse trusted proxy CIDR entries from sequence, string, or environment."""
    if trusted is None:
        raw_str = _get_raw_trusted_proxies()
        entries: Sequence[IPv4Network | IPv6Network | str] = [
            item.strip() for item in raw_str.replace(" ", ",").split(",") if item.strip()
        ]
    elif isinstance(trusted, str):
        entries = [item.strip() for item in trusted.replace(" ", ",").split(",") if item.strip()]
    else:
        entries = trusted

    parsed_list: list[IPv4Network | IPv6Network] = []
    for item in entries:
        if isinstance(item, (IPv4Network, IPv6Network)):
            if _is_overbroad_network(item):
                _logger.warning("Ignoring overbroad trusted proxy CIDR %s", item)
                continue
            parsed_list.append(item)
            continue
        token = item.strip()
        if not token:
            continue
        if "*" in token:
            _logger.warning("Ignoring wildcard trusted proxy entry %r", token)
            continue
        try:
            net = ipaddress.ip_network(token, strict=False)
        except ValueError:
            continue
        if _is_overbroad_network(net):
            _logger.warning("Ignoring overbroad trusted proxy CIDR %s", net)
            continue
        parsed_list.append(net)
    return tuple(parsed_list)


def _is_trusted(
    ip: IPv4Address | IPv6Address,
    trusted_networks: Sequence[IPv4Network | IPv6Network],
) -> bool:
    """Determine whether an IP address falls within configured trusted proxy CIDRs."""
    return any(ip in net for net in trusted_networks)


def _format_ip(ip: IPv4Address | IPv6Address, *, bucket_ipv6: bool = True) -> str:
    """Format IP address normalizing IPv4-mapped IPv6 and optionally bucketing IPv6 by /64."""
    if isinstance(ip, IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        if ip.scope_id is not None:
            ip = IPv6Address(int(ip))
        if not bucket_ipv6:
            return str(ip)
        network = IPv6Network(f"{ip}/64", strict=False)
        return f"{network.network_address}/64"
    return str(ip)


def _extract_direct_peer(scope: Mapping[str, Any]) -> IPv4Address | IPv6Address | str:
    """Extract and normalize the direct peer IP from the ASGI connection scope."""
    client_info = scope.get("client")
    direct_peer_str: str = ""
    if (
        client_info
        and not isinstance(client_info, (str, bytes))
        and len(client_info) > 0
        and client_info[0] is not None
    ):
        direct_peer_str = str(client_info[0]).strip().strip("[]")

    if not direct_peer_str:
        return _UNKNOWN_CLIENT_IP

    try:
        ip = ipaddress.ip_address(direct_peer_str)
    except ValueError:
        return direct_peer_str
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _extract_xff_header(scope: Mapping[str, Any]) -> str | None:
    """Extract and join all X-Forwarded-For headers in wire order per RFC 9110."""
    raw_headers: Any = scope.get("headers", ())
    if hasattr(raw_headers, "raw"):
        raw_headers = raw_headers.raw

    parts: list[str] = []
    for key, value in raw_headers:
        key_bytes = key if isinstance(key, bytes) else str(key).encode("latin-1")
        if key_bytes.lower() == b"x-forwarded-for":
            if isinstance(value, bytes):
                try:
                    decoded = value.decode("utf-8").strip()
                except UnicodeDecodeError:
                    return None
            else:
                decoded = str(value).strip()
            if decoded:
                parts.append(decoded)
    if not parts:
        return None
    return ",".join(parts)


def _resolve_from_xff(
    xff_str: str,
    trusted_nets: Sequence[IPv4Network | IPv6Network],
    direct_ip: IPv4Address | IPv6Address,
) -> IPv4Address | IPv6Address:
    """Walk X-Forwarded-For entries right-to-left and return the client address."""
    entries = [elem.strip().strip("[]") for elem in xff_str.split(",") if elem.strip()]
    if not entries:
        return direct_ip

    leftmost: IPv4Address | IPv6Address | None = None
    for entry in reversed(entries):
        try:
            candidate = ipaddress.ip_address(entry)
        except ValueError:
            return direct_ip

        if isinstance(candidate, IPv6Address) and candidate.ipv4_mapped is not None:
            candidate = candidate.ipv4_mapped

        leftmost = candidate
        if not _is_trusted(candidate, trusted_nets):
            return candidate

    return leftmost or direct_ip


def resolve_client_ip(
    scope: Mapping[str, Any],
    trusted_proxies: Sequence[IPv4Network | IPv6Network | str] | str | None = None,
    *,
    bucket_ipv6: bool = True,
) -> str:
    """Resolve spoof-resistant client IP address from ASGI connection scope.

    Uses scope['client'][0] as the direct peer. Missing or empty scope['client'] fails
    closed by returning 'unknown' without consulting forwarding headers.
    X-Forwarded-For headers are inspected only if the direct peer is inside
    trusted_proxies (or KB_TRUSTED_PROXIES / KANBAN_TRUSTED_PROXIES). All
    X-Forwarded-For header instances are joined in wire order per RFC 9110 and walked
    right-to-left, returning the first untrusted address. X-Real-IP is never used.
    Malformed entries immediately fall back to the direct peer. IPv4-mapped IPv6
    addresses are normalized to IPv4. When bucket_ipv6=True (default for rate limiting),
    IPv6 clients are bucketed by their /64 prefix; pass bucket_ipv6=False for exact
    host CIDR allowlist checks (e.g. /128 host rules).
    """
    if hasattr(scope, "scope"):
        scope = scope.scope
    peer = _extract_direct_peer(scope)
    if isinstance(peer, str):
        return peer

    trusted_nets = _parse_trusted_networks(trusted_proxies)
    if not trusted_nets or not _is_trusted(peer, trusted_nets):
        return _format_ip(peer, bucket_ipv6=bucket_ipv6)

    xff_str = _extract_xff_header(scope)
    if not xff_str:
        return _format_ip(peer, bucket_ipv6=bucket_ipv6)

    client_ip = _resolve_from_xff(xff_str, trusted_nets, peer)
    return _format_ip(client_ip, bucket_ipv6=bucket_ipv6)
