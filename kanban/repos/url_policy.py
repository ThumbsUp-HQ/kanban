# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Strict URL policy validation and SSRF defenses for git repositories (KB-P5-19b, S14.3)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import ipaddress
import re
import socket
import urllib.parse
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NoReturn

from kanban.api.problems import ProblemException
from kanban.security.ssrf import _NAT64_PREFIX, _unwrap_ip, is_public_global_ip

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

__all__ = [
    "DNS_RESOLVE_TIMEOUT_SECONDS",
    "RepoUrlRejectedError",
    "ValidatedRemoteUrl",
    "async_resolve_host_ips",
    "async_validate_remote_url",
    "classify_ip_address",
    "is_ssh_remote_url",
    "resolve_host_ips",
    "validate_remote_url",
    "validate_repo_credential",
]

DNS_RESOLVE_TIMEOUT_SECONDS: Final[float] = 2.0

_MAX_URL_LENGTH: Final[int] = 2048
_MAX_CREDENTIAL_LENGTH: Final[int] = 16384
_MAX_PORT: Final[int] = 65535
_IPV6_VERSION: Final[int] = 6
_IPV4_VERSION: Final[int] = 4
_ASCII_SPACE: Final[int] = 32
_ASCII_DEL: Final[int] = 127
_NAT64_LOCAL_PREFIX: Final[ipaddress.IPv6Network] = ipaddress.IPv6Network("64:ff9b:1::/48")
_RFC1918_OR_ULA_NETWORKS: Final[tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
)
_DISALLOWED_SCHEME_PREFIXES: Final[tuple[str, ...]] = (
    "file://",
    "ext::",
    "fd::",
    "git://",
    "http://",
    "ftp://",
    "ftps://",
)

_MAX_HOSTNAME_LENGTH: Final[int] = 253
_SCP_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^([a-zA-Z0-9][a-zA-Z0-9._-]*)@([a-zA-Z0-9][a-zA-Z0-9.-]*):([a-zA-Z0-9._/~-]+)$"
)
_SCP_OPTION_HOST_RE: Final[re.Pattern[str]] = re.compile(r"^[^/:@]+@-")
_SAFE_SSH_USER_RE: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_SAFE_HOST_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$"
)


class RepoUrlRejectedError(ProblemException):
    """Raised when a remote repository URL fails security or scheme validation."""

    def __init__(self, reason: str, detail: str | None = None) -> None:
        """Initialize exception with machine-readable reason code."""
        msg = detail or f"Repository URL rejected: {reason}"
        super().__init__(
            code="REPO_URL_REJECTED",
            status=422,
            title="Repository URL Rejected",
            detail=msg,
            extra={"reason": reason},
        )
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ValidatedRemoteUrl:
    """Validated and normalized remote repository URL with DNS pinning data."""

    raw_url: str
    normalized_url: str
    scheme: str  # "https" | "ssh"
    host: str
    port: int
    pinned_ip: str | None
    path: str


def _extract_unique_ips(addrinfo: Sequence[tuple[object, ...]]) -> list[str]:
    """Extract unique IP address strings from socket.getaddrinfo tuples."""
    ips: list[str] = []
    for item in addrinfo:
        sockaddr = item[4]
        if isinstance(sockaddr, (tuple, list)) and sockaddr:
            ip_str = str(sockaddr[0])
            if ip_str not in ips:
                ips.append(ip_str)
    return ips


def resolve_host_ips(
    host: str,
    *,
    timeout: float = DNS_RESOLVE_TIMEOUT_SECONDS,
) -> list[str]:
    """Resolve DNS host to IPv4 and IPv6 addresses within a bounded timeout."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return [host]

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(
        socket.getaddrinfo,
        host,
        None,
        socket.AF_UNSPEC,
        socket.SOCK_STREAM,
    )
    try:
        addrinfo = future.result(timeout=timeout)
    except TimeoutError:
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    except socket.gaierror:
        executor.shutdown(wait=False)
        return []
    executor.shutdown(wait=False)
    return _extract_unique_ips(addrinfo)


async def async_resolve_host_ips(
    host: str,
    *,
    timeout: float = DNS_RESOLVE_TIMEOUT_SECONDS,  # noqa: ASYNC109
) -> list[str]:
    """Resolve DNS host asynchronously with an enforced timeout."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return [host]

    loop = asyncio.get_running_loop()
    try:
        addrinfo = await asyncio.wait_for(
            loop.getaddrinfo(
                host,
                None,
                family=socket.AF_UNSPEC,
                type=socket.SOCK_STREAM,
            ),
            timeout=timeout,
        )
    except socket.gaierror:
        return []
    return _extract_unique_ips(addrinfo)


def classify_ip_address(ip_addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    """Classify IP address into SSRF risk categories, returning forbidden reason or None."""
    target_addr = _unwrap_ip(ip_addr)
    reason: str | None = None

    if target_addr.is_loopback:
        reason = "LOOPBACK_ADDRESS_FORBIDDEN"
    elif str(target_addr) in ("169.254.169.254", "fd00:ec2::254") or target_addr.is_link_local:
        reason = "METADATA_OR_LINK_LOCAL_ADDRESS"
    elif target_addr.is_multicast or target_addr.is_unspecified or target_addr.is_reserved:
        reason = "DISALLOWED_IP_RANGE"
    elif any(target_addr in net for net in _RFC1918_OR_ULA_NETWORKS):
        reason = "RFC1918_ADDRESS_FORBIDDEN"
    else:
        is_nat64 = isinstance(ip_addr, ipaddress.IPv6Address) and (
            ip_addr in _NAT64_PREFIX or ip_addr in _NAT64_LOCAL_PREFIX
        )
        if (
            is_nat64
            or target_addr.is_private
            or not is_public_global_ip(ip_addr)
            or not is_public_global_ip(target_addr)
        ):
            reason = "DISALLOWED_IP_RANGE"

    return reason


def _is_ip_in_cidrs(
    ip_addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    cidrs: Sequence[str],
) -> bool:
    """Return True if ip_addr is contained in any of the allowed CIDR blocks."""
    for cidr_str in cidrs:
        try:
            net = ipaddress.ip_network(cidr_str.strip(), strict=False)
            target: ipaddress.IPv4Address | ipaddress.IPv6Address = ip_addr
            if (
                isinstance(ip_addr, ipaddress.IPv6Address)
                and ip_addr.ipv4_mapped
                and net.version == _IPV4_VERSION
            ):
                target = ip_addr.ipv4_mapped
            if target.version == net.version and target in net:
                return True
        except ValueError:
            continue
    return False


def _reject(reason: str, detail: str) -> NoReturn:
    """Raise RepoUrlRejectedError with structured reason and detail."""
    raise RepoUrlRejectedError(reason, detail)


def _validate_url_prefix_and_chars(url: str) -> None:
    """Validate non-empty URL, disallowed scheme prefixes, control chars, and length."""
    if not url or not url.strip():
        _reject("EMPTY_URL", "Repository URL cannot be empty")

    if url.startswith("-"):
        _reject("OPTION_INJECTION", "Leading option characters are rejected")

    lower_url = url.lower()
    explicit_rejections = (
        ("file://", "SCHEME_FILE_DISALLOWED", "file:// scheme is forbidden"),
        ("ext::", "SCHEME_EXT_DISALLOWED", "ext:: remote helper is forbidden"),
        ("fd::", "SCHEME_FD_DISALLOWED", "fd:: remote helper is forbidden"),
        ("git://", "SCHEME_GIT_DISALLOWED", "git:// insecure protocol is forbidden"),
    )
    for prefix, reason_code, detail in explicit_rejections:
        if lower_url.startswith(prefix):
            _reject(reason_code, detail)

    scheme_part, sep, _ = lower_url.partition("://")
    if sep and scheme_part == "http":
        _reject("INSECURE_HTTP_SCHEME", "Cleartext HTTP protocol is forbidden")

    for disallowed in _DISALLOWED_SCHEME_PREFIXES:
        if lower_url.startswith(disallowed):
            _reject("DISALLOWED_SCHEME", f"Protocol {disallowed} is not permitted")

    if any(c.isspace() or ord(c) < _ASCII_SPACE or ord(c) == _ASCII_DEL for c in url):
        _reject("INVALID_CHARACTERS", "Whitespace or control characters are rejected")

    if len(url) > _MAX_URL_LENGTH:
        _reject("URL_TOO_LONG", f"URL exceeds {_MAX_URL_LENGTH} characters")


def _validate_parsed_authority(parsed: urllib.parse.SplitResult, scheme: str) -> tuple[str, int]:
    """Validate username, hostname, and port bounds to prevent SSH/URI option injection."""
    if parsed.username is not None:
        if parsed.username.startswith("-"):
            _reject("OPTION_INJECTION", "Leading option characters in username are rejected")
        if not _SAFE_SSH_USER_RE.match(parsed.username):
            _reject(
                "INVALID_USERNAME",
                "Repository URL username contains disallowed characters",
            )

    host = parsed.hostname
    if not host:
        _reject("MISSING_HOST", "Missing host in repository URL")
    if host.startswith("-"):
        _reject("OPTION_INJECTION", "Leading option characters in hostname are rejected")

    try:
        ipaddress.ip_address(host)
    except ValueError:
        is_valid_fqdn = len(host) <= _MAX_HOSTNAME_LENGTH and all(
            _SAFE_HOST_LABEL_RE.match(label) for label in host.split(".")
        )
        if not is_valid_fqdn:
            _reject("INVALID_HOSTNAME", "Repository URL hostname contains invalid syntax")

    try:
        parsed_port = parsed.port
    except ValueError:
        _reject("INVALID_PORT", "Repository URL contains an invalid port")

    if parsed_port is not None and (parsed_port < 1 or parsed_port > _MAX_PORT):
        _reject("INVALID_PORT", f"Repository URL port {parsed_port} out of range 1..{_MAX_PORT}")

    port = parsed_port if parsed_port is not None else (443 if scheme == "https" else 22)
    return host, port


def _parse_remote_url(url: str) -> tuple[str, str, str, int, str]:
    """Validate URL syntax, scheme, length, and credentials; return normalized parts."""
    _validate_url_prefix_and_chars(url)

    # Normalize scp-like ssh syntax: git@host:path -> ssh://git@host/path
    scp_match = _SCP_PATTERN.match(url)
    if scp_match:
        user, scp_host, path = scp_match.groups()
        normalized_url = f"ssh://{user}@{scp_host}/{path}"
    else:
        if _SCP_OPTION_HOST_RE.match(url) and ":" in url.split("@", 1)[1]:
            _reject("OPTION_INJECTION", "Leading option characters in SCP hostname are rejected")
        normalized_url = url

    parsed = urllib.parse.urlsplit(normalized_url)
    scheme = parsed.scheme.lower()

    if scheme not in ("https", "ssh"):
        _reject("DISALLOWED_SCHEME", f"Unsupported repository scheme '{scheme}'")

    if scheme == "https" and (parsed.username or parsed.password):
        _reject("EMBEDDED_CREDENTIALS", "Embedded user credentials in HTTPS URLs are forbidden")
    if scheme == "ssh" and parsed.password:
        _reject("EMBEDDED_CREDENTIALS", "Embedded passwords in SSH URLs are forbidden")

    host, port = _validate_parsed_authority(parsed, scheme)
    return normalized_url, scheme, host, port, parsed.path


def _validate_resolved_ips(
    host: str,
    resolved_ips: Sequence[str],
    *,
    allowed_git_cidrs: Sequence[str] | None,
    air_gap_mode: bool,
) -> str:
    """Validate all resolved IPs against SSRF/air-gap policy and return pinned IP."""
    if not resolved_ips:
        _reject("HOST_RESOLUTION_FAILED", f"Could not resolve host '{host}'")

    allowed_cidrs = list(allowed_git_cidrs or [])
    pinned_ip: str | None = None

    for ip_str in resolved_ips:
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            _reject("INVALID_RESOLVED_IP", f"Invalid IP returned by resolver: {ip_str}")

        is_allowed_by_cidr = _is_ip_in_cidrs(ip_obj, allowed_cidrs)

        if air_gap_mode and not is_allowed_by_cidr:
            _reject(
                "AIR_GAP_HOST_NOT_ALLOWED",
                f"Host '{host}' ({ip_str}) is not in allowed_git_cidrs under air-gap mode",
            )

        if not is_allowed_by_cidr:
            risk_category = classify_ip_address(ip_obj)
            if risk_category:
                _reject(risk_category, f"Host '{host}' resolves to forbidden IP {ip_str}")

        if pinned_ip is None:
            pinned_ip = ip_str

    if pinned_ip is None:
        _reject("HOST_RESOLUTION_FAILED", f"Could not resolve host '{host}'")
    return pinned_ip


def validate_remote_url(
    url: str,
    *,
    allowed_git_cidrs: Sequence[str] | None = None,
    air_gap_mode: bool = False,
    resolver: Callable[[str], Sequence[str]] | None = None,
    dns_timeout: float = DNS_RESOLVE_TIMEOUT_SECONDS,
) -> ValidatedRemoteUrl:
    """Validate remote URL for strict scheme, bounds, and SSRF avoidance."""
    normalized_url, scheme, host, port, path = _parse_remote_url(url)

    try:
        resolved_ips = (
            resolver(host) if resolver is not None else resolve_host_ips(host, timeout=dns_timeout)
        )
    except TimeoutError:
        _reject("HOST_RESOLUTION_FAILED", f"DNS resolution timed out for host '{host}'")

    pinned_ip = _validate_resolved_ips(
        host,
        list(resolved_ips),
        allowed_git_cidrs=allowed_git_cidrs,
        air_gap_mode=air_gap_mode,
    )
    return ValidatedRemoteUrl(
        raw_url=url,
        normalized_url=normalized_url,
        scheme=scheme,
        host=host,
        port=port,
        pinned_ip=pinned_ip,
        path=path,
    )


async def async_validate_remote_url(
    url: str,
    *,
    allowed_git_cidrs: Sequence[str] | None = None,
    air_gap_mode: bool = False,
    resolver: Callable[[str], Sequence[str] | Awaitable[Sequence[str]]] | None = None,
    dns_timeout: float = DNS_RESOLVE_TIMEOUT_SECONDS,
) -> ValidatedRemoteUrl:
    """Asynchronously validate remote URL with bounded DNS timeout and SSRF defense."""
    normalized_url, scheme, host, port, path = _parse_remote_url(url)

    try:
        if resolver is None:
            resolved_ips: Sequence[str] = await async_resolve_host_ips(host, timeout=dns_timeout)
        else:
            raw_res = resolver(host)
            if inspect.isawaitable(raw_res):
                resolved_ips = await asyncio.wait_for(raw_res, timeout=dns_timeout)
            else:
                resolved_ips = raw_res
    except TimeoutError:
        _reject("HOST_RESOLUTION_FAILED", f"DNS resolution timed out for host '{host}'")

    pinned_ip = _validate_resolved_ips(
        host,
        list(resolved_ips),
        allowed_git_cidrs=allowed_git_cidrs,
        air_gap_mode=air_gap_mode,
    )
    return ValidatedRemoteUrl(
        raw_url=url,
        normalized_url=normalized_url,
        scheme=scheme,
        host=host,
        port=port,
        pinned_ip=pinned_ip,
        path=path,
    )


def is_ssh_remote_url(url: str) -> bool:
    """Return True only when remote URL uses ssh:// scheme or SCP git@host:path syntax."""
    stripped = url.strip()
    return stripped.lower().startswith("ssh://") or bool(_SCP_PATTERN.match(stripped))


def validate_repo_credential(credential: str, *, is_ssh: bool) -> str:
    """Validate repository deploy credential against config/control-character injection.

    HTTPS bearer tokens MUST be printable single-line ASCII (no CR, LF, NUL, TAB,
    DEL, or non-ASCII characters). SSH private keys permit LF/CR newlines while
    rejecting NUL and other non-printable control or non-ASCII characters.
    """
    if len(credential) > _MAX_CREDENTIAL_LENGTH:
        _reject(
            "INVALID_CREDENTIAL",
            f"Repository credential exceeds {_MAX_CREDENTIAL_LENGTH} characters",
        )

    if is_ssh:
        has_bad_ssh_char = any(
            (ord(c) < _ASCII_SPACE and c not in ("\n", "\r")) or ord(c) >= _ASCII_DEL
            for c in credential
        )
        if has_bad_ssh_char:
            _reject(
                "INVALID_CREDENTIAL",
                "SSH credential contains forbidden control or non-ASCII characters",
            )
        if not credential.strip():
            _reject("INVALID_CREDENTIAL", "SSH credential cannot be empty")
        return credential

    if any(ord(c) < _ASCII_SPACE or ord(c) >= _ASCII_DEL for c in credential):
        _reject(
            "INVALID_CREDENTIAL",
            "HTTPS credential contains forbidden CR, LF, NUL, or non-printable ASCII characters",
        )

    cleaned = credential.strip()
    if not cleaned:
        _reject("INVALID_CREDENTIAL", "HTTPS credential cannot be empty")
    return cleaned
