"""DNS-resolve-then-pin SSRF protection for external media proxy (S5.4, S10.2).

Delegates core IP verification, unwrapping, and host resolution to shared
kanban.security.ssrf while preserving MEDIA_HOST_BLOCKED error codes and
supporting operator-configured split-horizon hostnames (KANBAN_MEDIA_PROXY_ALLOWED_HOSTS).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import TYPE_CHECKING

from kanban.api.problems import ProblemException
from kanban.security.ssrf import (
    _BLOCKED_NETWORKS,
    _NAT64_PREFIX,
    HARD_DENIED_METADATA_NETWORKS,
    AsyncHostResolver,
    DefaultAsyncHostResolver,
    SSRFBlockedError,
    _execute_resolution,
    _sanitize_log_value,
    _unwrap_ip,
    is_hard_denied_metadata_ip,
    is_public_global_ip,
)
from kanban.security.ssrf import (
    resolve_and_select_pinned_ip as _shared_resolve_and_select_pinned_ip,
)
from kanban.settings import Settings, get_settings

if TYPE_CHECKING:
    from collections.abc import Iterable

logger = logging.getLogger(__name__)

_SPLIT_HORIZON_INTERNAL_NETWORKS: tuple[IPv4Network | IPv6Network, ...] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fc00::/7"),
)

_MIN_TCP_PORT = 1
_MAX_TCP_PORT = 65535
_MAX_HOSTNAME_LENGTH = 253
_ASCII_LDH_LABEL_RE = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")
_HEX_SINGLE_LABEL_RE = re.compile(r"^0x[0-9a-f]+$", re.IGNORECASE)
_STANDARD_WEB_PORTS = frozenset({80, 443})
_HTTP_DEFAULT_PORT = 80
_HTTPS_DEFAULT_PORT = 443

__all__ = [
    "HARD_DENIED_METADATA_NETWORKS",
    "_BLOCKED_NETWORKS",
    "_NAT64_PREFIX",
    "AsyncHostResolver",
    "DefaultAsyncHostResolver",
    "_unwrap_ip",
    "get_media_proxy_allowed_hosts",
    "is_allowed_split_horizon_ip",
    "is_allowlisted_target_allowed",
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


def _is_valid_allowlist_hostname(host: str) -> bool:
    """Return True iff host is a strict ASCII LDH DNS hostname and not an IP literal."""
    if not host or len(host) > _MAX_HOSTNAME_LENGTH or not host.isascii():
        return False
    if _is_ip_literal(host):
        return False
    labels = host.split(".")
    if labels[-1].isdigit():
        return False
    if len(labels) == 1 and _HEX_SINGLE_LABEL_RE.fullmatch(labels[0]):
        return False
    return all(_ASCII_LDH_LABEL_RE.fullmatch(label) for label in labels)


def _normalize_single_allowlist_entry(raw_item: str) -> str | None:
    """Normalize a single allowlist entry ('host' or 'host:port'), or return None if invalid."""
    token = raw_item.strip().lower()
    if not token:
        return None

    if ":" not in token:
        host = token.removesuffix(".")
        return host if _is_valid_allowlist_hostname(host) else None

    host_part, port_part = token.rsplit(":", 1)
    host_part = host_part.removesuffix(".")
    if not _is_valid_allowlist_hostname(host_part) or not port_part.isdigit():
        return None
    port_num = int(port_part)
    if not (_MIN_TCP_PORT <= port_num <= _MAX_TCP_PORT):
        return None
    return f"{host_part}:{port_num}"


def normalize_allowed_hosts(raw: str | Iterable[str] | None) -> frozenset[str]:
    """Normalize exact lowercase DNS hostnames or explicit host:port entries.

    Rejects wildcards, IP literals, and malformed ports.
    """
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
        normalized = _normalize_single_allowlist_entry(item)
        if normalized is not None:
            result.add(normalized)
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
    """Return True iff host matches an allowlisted host or host:port entry."""
    if not host:
        return False
    candidate = host.strip().lower().removesuffix(".")
    if not _is_valid_allowlist_hostname(candidate):
        return False
    active = allowed_hosts if allowed_hosts is not None else get_media_proxy_allowed_hosts()
    if candidate in active:
        return True
    prefix = f"{candidate}:"
    return any(entry.startswith(prefix) for entry in active)


def is_allowlisted_target_allowed(
    host: str | None,
    port: int | None,
    *,
    scheme: str = "https",
    allowed_hosts: frozenset[str] | None = None,
) -> bool:
    """Return True iff allowlisted host+port is permitted (80/443 or explicit host:port)."""
    if not host:
        return False
    candidate = host.strip().lower().removesuffix(".")
    if not _is_valid_allowlist_hostname(candidate):
        return False
    active = allowed_hosts if allowed_hosts is not None else get_media_proxy_allowed_hosts()
    default_port = _HTTPS_DEFAULT_PORT if scheme.lower() == "https" else _HTTP_DEFAULT_PORT
    effective_port = port if port is not None else default_port
    if f"{candidate}:{effective_port}" in active:
        return True
    return candidate in active and effective_port in _STANDARD_WEB_PORTS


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

    # Cloud metadata and RFC 8215 local-NAT64 ranges (incl. 6to4/Teredo) are never allowlisted.
    if is_hard_denied_metadata_ip(raw_ip):
        return False

    if is_public_global_ip(raw_ip):
        return True

    ip = _unwrap_ip(raw_ip)
    if ip.is_loopback or ip.is_unspecified or ip.is_link_local or ip.is_multicast:
        return False

    if isinstance(raw_ip, IPv6Address) and (
        raw_ip.sixtofour is not None or raw_ip.teredo is not None
    ):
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
        logger.warning(
            "Media proxy DNS resolution timed out: host=%s timeout=%s",
            _sanitize_log_value(host),
            timeout,
        )
        msg = "Media host DNS resolution timed out"
        raise SSRFBlockedError(
            code="MEDIA_HOST_BLOCKED",
            status=403,
            title="Media Host Blocked",
            detail=msg,
        ) from err
    except ProblemException:
        raise
    except Exception as err:
        logger.warning(
            "Media proxy DNS resolution failed: host=%s err_type=%s err=%s",
            _sanitize_log_value(host),
            type(err).__name__,
            _sanitize_log_value(err),
        )
        msg = "Media host DNS resolution failed"
        raise SSRFBlockedError(
            code="MEDIA_HOST_BLOCKED",
            status=403,
            title="Media Host Blocked",
            detail=msg,
        ) from err

    if not records:
        logger.warning(
            "Media proxy DNS returned zero records: host=%s",
            _sanitize_log_value(host),
        )
        msg = "Media host DNS resolution returned zero records"
        raise SSRFBlockedError(
            code="MEDIA_HOST_BLOCKED",
            status=403,
            title="Media Host Blocked",
            detail=msg,
        )

    for rec in records:
        if not is_allowed_split_horizon_ip(rec):
            logger.warning(
                "Media proxy allowlisted host resolved to forbidden IP: host=%s ip=%s",
                _sanitize_log_value(host),
                _sanitize_log_value(rec),
            )
            msg = "Media host is blocked by egress policy"
            raise SSRFBlockedError(
                code="MEDIA_HOST_BLOCKED",
                status=403,
                title="Media Host Blocked",
                detail=msg,
            )

    return records[0]
