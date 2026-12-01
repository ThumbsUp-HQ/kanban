"""DNS-resolve-then-pin SSRF protection for external media proxy (S5.4, S10.2).

Delegates core IP verification, unwrapping, and host resolution to shared
kanban.security.ssrf while preserving MEDIA_HOST_BLOCKED error codes and
supporting operator-configured split-horizon hostnames (KANBAN_MEDIA_PROXY_ALLOWED_HOSTS).
"""

from __future__ import annotations

import ipaddress
import json
import os
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import TYPE_CHECKING

from kanban.api.problems import ProblemException
from kanban.security.ssrf import (
    _BLOCKED_NETWORKS,
    _NAT64_PREFIX,
    AsyncHostResolver,
    DefaultAsyncHostResolver,
    SSRFBlockedError,
    _execute_resolution,
    _unwrap_ip,
    is_public_global_ip,
)
from kanban.security.ssrf import (
    resolve_and_select_pinned_ip as _shared_resolve_and_select_pinned_ip,
)
from kanban.settings import Settings, get_settings

if TYPE_CHECKING:
    from collections.abc import Iterable

_SPLIT_HORIZON_INTERNAL_NETWORKS: tuple[IPv4Network | IPv6Network, ...] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fc00::/7"),
)

__all__ = [
    "_BLOCKED_NETWORKS",
    "_NAT64_PREFIX",
    "AsyncHostResolver",
    "DefaultAsyncHostResolver",
    "_unwrap_ip",
    "get_media_proxy_allowed_hosts",
    "is_allowed_split_horizon_ip",
    "is_media_host_allowlisted",
    "is_public_global_ip",
    "normalize_allowed_hosts",
    "resolve_and_select_pinned_ip",
]


def _is_ip_literal(value: str) -> bool:
    """Return True when value parses as a literal IPv4 or IPv6 address."""
    cleaned = value.strip().strip("[]")
    if not cleaned:
        return False
    try:
        ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return True


def normalize_allowed_hosts(raw: str | Iterable[str] | None) -> frozenset[str]:
    """Normalize exact lowercase DNS hostnames, rejecting wildcards and IP literals."""
    if raw is None:
        return frozenset()

    candidates: list[str] = []
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return frozenset()
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
                candidates = [str(item) for item in parsed]
            except ValueError:
                candidates = stripped.replace(",", " ").split()
        else:
            candidates = stripped.replace(",", " ").split()
    else:
        candidates = [str(item) for item in raw]

    result: set[str] = set()
    for item in candidates:
        host = item.strip().lower().rstrip(".")
        if not host or not all(ch.isalnum() or ch in ".-" for ch in host):
            continue
        if _is_ip_literal(host):
            continue
        result.add(host)
    return frozenset(result)


def get_media_proxy_allowed_hosts(settings: Settings | None = None) -> frozenset[str]:
    """Resolve active KANBAN_MEDIA_PROXY_ALLOWED_HOSTS set from settings or live environment."""
    if settings is not None:
        return normalize_allowed_hosts(settings.media_proxy_allowed_hosts)

    for env_key in ("KANBAN_MEDIA_PROXY_ALLOWED_HOSTS", "KB_MEDIA_PROXY_ALLOWED_HOSTS"):
        if env_key in os.environ:
            return normalize_allowed_hosts(os.environ.get(env_key, ""))

    return normalize_allowed_hosts(get_settings().media_proxy_allowed_hosts)


def is_media_host_allowlisted(
    host: str | None,
    allowed_hosts: frozenset[str] | None = None,
) -> bool:
    """Return True iff host is an exact lowercase DNS match in allowed_hosts."""
    if not host:
        return False
    candidate = host.strip().lower().rstrip(".")
    if not candidate or "*" in candidate or _is_ip_literal(candidate):
        return False
    active = allowed_hosts if allowed_hosts is not None else get_media_proxy_allowed_hosts()
    return candidate in active


def is_allowed_split_horizon_ip(addr: str | IPv4Address | IPv6Address) -> bool:
    """Return True if IP is public global OR an internal LAN/ULA unicast address.

    Strictly rejects loopback (127.0.0.0/8, ::1), unspecified (0.0.0.0/8, ::),
    link-local / cloud metadata IMDS (169.254.0.0/16, fe80::/10), multicast, and
    reserved ranges even for explicitly allowlisted split-horizon hostnames.
    """
    if isinstance(addr, str):
        cleaned = addr.strip().strip("[]")
        try:
            raw_ip = ipaddress.ip_address(cleaned)
        except ValueError:
            return False
    else:
        raw_ip = addr

    ip = _unwrap_ip(raw_ip)
    if is_public_global_ip(ip):
        return True

    if ip.is_loopback or ip.is_unspecified or ip.is_link_local or ip.is_multicast:
        return False

    return any(ip in net for net in _SPLIT_HORIZON_INTERNAL_NETWORKS)


async def resolve_and_select_pinned_ip(
    host: str,
    resolver: AsyncHostResolver | None = None,
    *,
    allowed_hosts: frozenset[str] | None = None,
    timeout: float = 2.0,  # noqa: ASYNC109
) -> IPv4Address | IPv6Address:
    """Resolve host once with DNS timeout and enforce SSRF IP policy.

    Non-allowlisted hosts must pass is_public_global_ip on every returned record.
    Allowlisted exact hostnames permit split-horizon RFC1918/CGNAT/ULA records while
    continuing to reject loopback, unspecified, and link-local/IMDS records.
    """
    if not is_media_host_allowlisted(host, allowed_hosts=allowed_hosts):
        return await _shared_resolve_and_select_pinned_ip(
            host,
            resolver,
            timeout=timeout,
            error_code="MEDIA_HOST_BLOCKED",
            error_title="Media Host Blocked",
        )

    active_resolver = resolver or DefaultAsyncHostResolver()
    try:
        records = await _execute_resolution(active_resolver, host, timeout)
    except TimeoutError as err:
        msg = f"DNS resolution timed out for host '{host}'"
        raise SSRFBlockedError(
            code="MEDIA_HOST_BLOCKED",
            status=403,
            title="Media Host Blocked",
            detail=msg,
        ) from err
    except ProblemException:
        raise
    except Exception as err:
        msg = f"DNS resolution failed for host '{host}': {err}"
        raise SSRFBlockedError(
            code="MEDIA_HOST_BLOCKED",
            status=403,
            title="Media Host Blocked",
            detail=msg,
        ) from err

    if not records:
        msg = f"DNS resolution returned zero records for host '{host}'"
        raise SSRFBlockedError(
            code="MEDIA_HOST_BLOCKED",
            status=403,
            title="Media Host Blocked",
            detail=msg,
        )

    for rec in records:
        if not is_allowed_split_horizon_ip(rec):
            msg = (
                f"Allowlisted host '{host}' resolved to forbidden loopback, unspecified, "
                f"or link-local/metadata IP address '{rec}' (SSRF guard)"
            )
            raise SSRFBlockedError(
                code="MEDIA_HOST_BLOCKED",
                status=403,
                title="Media Host Blocked",
                detail=msg,
            )

    return records[0]
