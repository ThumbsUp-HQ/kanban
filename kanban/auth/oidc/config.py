# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""OIDC & OAuth2 card configuration schema and SSRF validation (KB-P2-06, KB-AUTH-JSON)."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import urllib.parse
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from kanban.api.problems import ProblemException
from kanban.security.ssrf import (
    _NAT64_PREFIX,
    AsyncHostResolver,
    DefaultAsyncHostResolver,
    SSRFBlockedError,
    _execute_resolution,
    _unwrap_ip,
    is_public_global_ip,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

_OIDC_ALLOWED_CIDR_ENV_VARS: Final[tuple[str, ...]] = (
    "KB_OIDC_ALLOWED_PRIVATE_CIDRS",
    "KANBAN_OIDC_ALLOWED_PRIVATE_CIDRS",
    "KB_OIDC_ALLOWED_CIDRS",
    "KANBAN_OIDC_ALLOWED_CIDRS",
)
_MAX_HOSTNAME_LENGTH: Final[int] = 253
_MAX_PORT: Final[int] = 65535
_ASCII_SPACE: Final[int] = 32
_ASCII_DEL: Final[int] = 127
_DNS_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?$"
)

_HARD_DENIED_METADATA_NETS: Final[tuple[IPv4Network | IPv6Network, ...]] = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)
_HARD_DENIED_UNSPECIFIED_NETS: Final[tuple[IPv4Network | IPv6Network, ...]] = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("::/128"),
)
_HARD_DENIED_NONROUTABLE_NETS: Final[tuple[IPv4Network | IPv6Network, ...]] = (
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("255.255.255.255/32"),
    ipaddress.ip_network("ff00::/8"),
)
_LOOPBACK_NETS: Final[tuple[IPv4Network | IPv6Network, ...]] = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
)


def _extract_cidr_items(
    raw: Sequence[str | IPv4Network | IPv6Network] | str,
) -> list[str | IPv4Network | IPv6Network]:
    """Split a raw CIDR string or sequence into normalized entries."""
    if not isinstance(raw, str):
        return [
            entry if isinstance(entry, (IPv4Network, IPv6Network)) else str(entry).strip()
            for entry in raw
            if isinstance(entry, (IPv4Network, IPv6Network)) or str(entry).strip()
        ]
    stripped = raw.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        try:
            parsed_json = json.loads(stripped)
        except ValueError as err:
            msg = f"Invalid JSON CIDR allowlist: {err}"
            raise ValueError(msg) from err
        if not isinstance(parsed_json, list):
            msg = "OIDC allowed CIDR allowlist JSON must be an array"
            raise ValueError(msg)
        return [str(entry).strip() for entry in parsed_json if str(entry).strip()]
    return [part.strip() for part in stripped.replace(",", " ").split() if part.strip()]


def parse_allowed_oidc_cidrs(
    raw: Sequence[str | IPv4Network | IPv6Network] | str | None,
) -> tuple[IPv4Network | IPv6Network, ...]:
    """Parse explicit admin-configured internal/LAN OIDC IdP CIDR allowlist entries."""
    if raw is None:
        return ()

    items = _extract_cidr_items(raw)
    networks: list[IPv4Network | IPv6Network] = []
    for item in items:
        net = (
            item
            if isinstance(item, (IPv4Network, IPv6Network))
            else ipaddress.ip_network(item, strict=False)
        )
        if net.prefixlen == 0:
            msg = f"Overbroad CIDR '{net}' is forbidden in OIDC CIDR allowlist"
            raise ValueError(msg)
        for denied in (*_HARD_DENIED_METADATA_NETS, *_HARD_DENIED_UNSPECIFIED_NETS):
            if net.version == denied.version and net.overlaps(denied):
                msg = f"Prohibited metadata/unspecified CIDR '{net}' in OIDC CIDR allowlist"
                raise ValueError(msg)
        networks.append(net)
    return tuple(networks)


def get_env_allowed_oidc_cidrs() -> tuple[IPv4Network | IPv6Network, ...]:
    """Collect and parse configured OIDC CIDR allowlists from environment variables."""
    combined: list[IPv4Network | IPv6Network] = []
    for env_name in _OIDC_ALLOWED_CIDR_ENV_VARS:
        raw_val = os.environ.get(env_name, "")
        if raw_val.strip():
            combined.extend(parse_allowed_oidc_cidrs(raw_val))
    return tuple(combined)


def _is_ip_in_cidrs(
    ip: IPv4Address | IPv6Address,
    cidrs: Sequence[IPv4Network | IPv6Network],
) -> bool:
    """Return True if literal ip directly matches any non-zero-prefix CIDR of same IP family."""
    return any(ip.version == net.version and net.prefixlen > 0 and ip in net for net in cidrs)


def _is_loopback_allowlisted(
    ip: IPv4Address | IPv6Address,
    cidrs: Sequence[IPv4Network | IPv6Network],
) -> bool:
    """Return True if loopback is explicitly enabled for dev/test or via loopback CIDR."""
    if os.environ.get("KANBAN_AUTH_EGRESS_ALLOW_PRIVATE", "false").lower() == "true":
        return True
    return any(
        ip.version == net.version
        and net.prefixlen > 0
        and ip in net
        and any(
            net.subnet_of(lb)  # type: ignore[arg-type]
            for lb in _LOOPBACK_NETS
            if lb.version == net.version
        )
        for net in cidrs
    )


def _has_any_loopback_allowlist(cidrs: Sequence[IPv4Network | IPv6Network]) -> bool:
    """Return True if dev/test loopback flag or any explicit loopback CIDR is configured."""
    if os.environ.get("KANBAN_AUTH_EGRESS_ALLOW_PRIVATE", "false").lower() == "true":
        return True
    return any(
        net.prefixlen > 0
        and any(
            net.subnet_of(lb)  # type: ignore[arg-type]
            for lb in _LOOPBACK_NETS
            if lb.version == net.version
        )
        for net in cidrs
    )


def _matches_any_net(
    ip: IPv4Address | IPv6Address,
    nets: tuple[IPv4Network | IPv6Network, ...],
) -> bool:
    """Return True if ip falls inside any network of matching IP family."""
    return any(ip in net for net in nets if ip.version == net.version)


def validate_oidc_ip(
    ip_addr: str | IPv4Address | IPv6Address,
    *,
    allowed_cidrs: Sequence[str | IPv4Network | IPv6Network] | None = None,
    field_name: str = "url",
) -> IPv4Address | IPv6Address:
    """Validate an IP against SSRF hard-blocks, public-global check, and admin CIDR allowlists."""
    raw_ip = (
        ipaddress.ip_address(ip_addr.strip().strip("[]")) if isinstance(ip_addr, str) else ip_addr
    )
    unwrapped = _unwrap_ip(raw_ip)

    if (
        unwrapped.is_link_local
        or raw_ip.is_link_local
        or _matches_any_net(unwrapped, _HARD_DENIED_METADATA_NETS)
        or _matches_any_net(raw_ip, _HARD_DENIED_METADATA_NETS)
    ):
        msg = f"{field_name} targets prohibited link-local or cloud metadata IP '{raw_ip}'"
        raise ValueError(msg)

    if (
        unwrapped.is_unspecified
        or raw_ip.is_unspecified
        or _matches_any_net(unwrapped, _HARD_DENIED_UNSPECIFIED_NETS)
        or _matches_any_net(raw_ip, _HARD_DENIED_UNSPECIFIED_NETS)
    ):
        msg = f"{field_name} targets prohibited unspecified IP '{raw_ip}'"
        raise ValueError(msg)

    if (
        unwrapped.is_multicast
        or unwrapped.is_reserved
        or raw_ip.is_multicast
        or raw_ip.is_reserved
        or _matches_any_net(unwrapped, _HARD_DENIED_NONROUTABLE_NETS)
    ):
        msg = f"{field_name} targets prohibited non-routable IP '{raw_ip}'"
        raise ValueError(msg)

    effective_cidrs = get_env_allowed_oidc_cidrs() + parse_allowed_oidc_cidrs(allowed_cidrs)

    is_mapped_or_nat64 = isinstance(raw_ip, IPv6Address) and (
        raw_ip.ipv4_mapped is not None or raw_ip in _NAT64_PREFIX
    )

    if unwrapped.is_loopback or raw_ip.is_loopback:
        if is_mapped_or_nat64 or not _is_loopback_allowlisted(raw_ip, effective_cidrs):
            msg = f"{field_name} targets loopback IP '{raw_ip}'"
            raise ValueError(msg)
        return raw_ip

    if is_public_global_ip(raw_ip):
        return raw_ip

    if not is_mapped_or_nat64 and _is_ip_in_cidrs(raw_ip, effective_cidrs):
        return raw_ip

    msg = f"{field_name} targets non-public IP '{raw_ip}'"
    raise ValueError(msg)


def _try_parse_ip_literal(hostname: str) -> IPv4Address | IPv6Address | None:
    """Parse canonical IPv4/IPv6 literal or return None for domain hostnames."""
    cleaned = hostname.strip("[]")
    try:
        return ipaddress.ip_address(cleaned)
    except ValueError:
        return None


def _reject_non_canonical_ip_hostname(hostname: str, field_name: str) -> None:
    """Reject decimal, octal, hex, or shorthand IPv4 notations accepted by inet_aton."""
    if ":" in hostname or hostname.startswith("[") or hostname.endswith("]"):
        return
    try:
        socket.inet_aton(hostname)
    except OSError:
        return
    msg = f"{field_name} contains non-canonical IP literal '{hostname}'"
    raise ValueError(msg)


def _parse_https_split_url(cleaned: str, field_name: str) -> urllib.parse.SplitResult:
    """Parse URL and enforce https scheme, no control chars, no credentials, and valid port."""
    if not cleaned:
        msg = f"{field_name} must use the https:// scheme"
        raise ValueError(msg)

    if any(c.isspace() or ord(c) < _ASCII_SPACE or ord(c) == _ASCII_DEL for c in cleaned):
        msg = f"{field_name} contains disallowed whitespace or control characters"
        raise ValueError(msg)

    try:
        parsed = urllib.parse.urlsplit(cleaned)
        port = parsed.port
    except ValueError as err:
        msg = f"{field_name} contains an invalid URL or port: {err}"
        raise ValueError(msg) from err

    if parsed.scheme.lower() != "https":
        msg = f"{field_name} must use the https:// scheme"
        raise ValueError(msg)

    if parsed.username is not None or parsed.password is not None:
        msg = f"{field_name} must not contain embedded credentials"
        raise ValueError(msg)

    if port is not None and (port < 1 or port > _MAX_PORT):
        msg = f"{field_name} port {port} is out of range"
        raise ValueError(msg)

    return parsed


def _validate_safe_url(
    url_str: str | None,
    field_name: str,
    *,
    allowed_cidrs: Sequence[str | IPv4Network | IPv6Network] | None = None,
) -> str | None:
    """Validate URL is https, has no credentials, and passes SSRF IP/CIDR policy."""
    if url_str is None:
        return None

    cleaned = url_str.strip()
    parsed = _parse_https_split_url(cleaned, field_name)
    hostname = parsed.hostname
    if not hostname:
        msg = f"{field_name} must specify a valid hostname"
        raise ValueError(msg)

    effective_cidrs = get_env_allowed_oidc_cidrs() + parse_allowed_oidc_cidrs(allowed_cidrs)
    norm_host = hostname.strip("[]").rstrip(".").lower()

    if norm_host in ("localhost", "localhost.localdomain"):
        if not _has_any_loopback_allowlist(effective_cidrs):
            msg = f"{field_name} targets loopback hostname '{hostname}'"
            raise ValueError(msg)
        return cleaned

    literal_ip = _try_parse_ip_literal(hostname)
    if literal_ip is not None:
        validate_oidc_ip(literal_ip, allowed_cidrs=effective_cidrs, field_name=field_name)
        return cleaned

    _reject_non_canonical_ip_hostname(norm_host, field_name)

    if len(norm_host) > _MAX_HOSTNAME_LENGTH or ".." in norm_host or norm_host.startswith("."):
        msg = f"{field_name} specifies an invalid hostname '{hostname}'"
        raise ValueError(msg)
    if any(not _DNS_LABEL_RE.fullmatch(label) for label in norm_host.split(".")):
        msg = f"{field_name} specifies an invalid hostname '{hostname}'"
        raise ValueError(msg)

    return cleaned


async def resolve_and_validate_oidc_url(  # noqa: PLR0913
    url_str: str,
    field_name: str = "url",
    *,
    allowed_cidrs: Sequence[str | IPv4Network | IPv6Network] | None = None,
    resolver: (
        AsyncHostResolver
        | Callable[
            [str],
            Sequence[str | IPv4Address | IPv6Address]
            | Awaitable[Sequence[str | IPv4Address | IPv6Address]],
        ]
        | None
    ) = None,
    timeout: float = 2.0,  # noqa: ASYNC109
    allow_offline_mock: bool = False,
) -> tuple[str, IPv4Address | IPv6Address | None]:
    """Validate URL syntax, resolve DNS, enforce IP/CIDR policy on all records, and pin IP."""
    cleaned = _validate_safe_url(url_str, field_name, allowed_cidrs=allowed_cidrs)
    if cleaned is None:
        msg = f"{field_name} must not be empty"
        raise ValueError(msg)

    parsed = urllib.parse.urlsplit(cleaned)
    hostname = (parsed.hostname or "").strip("[]")
    port = parsed.port or 443
    effective_cidrs = get_env_allowed_oidc_cidrs() + parse_allowed_oidc_cidrs(allowed_cidrs)

    literal_ip = _try_parse_ip_literal(hostname)
    if literal_ip is not None:
        validated = validate_oidc_ip(
            literal_ip, allowed_cidrs=effective_cidrs, field_name=field_name
        )
        return cleaned, validated

    if allow_offline_mock and resolver is None:
        return cleaned, None

    active_resolver = resolver or DefaultAsyncHostResolver(
        port=port,
        error_code="OIDC_SSRF_BLOCKED",
        error_title="OIDC Host Blocked",
    )

    try:
        records = await _execute_resolution(active_resolver, hostname, timeout)
    except TimeoutError as err:
        msg = f"DNS resolution timed out for {field_name} host '{hostname}'"
        raise SSRFBlockedError(
            detail=msg, code="OIDC_SSRF_BLOCKED", status=422, title="OIDC Host Blocked"
        ) from err
    except ProblemException as err:
        raise SSRFBlockedError(
            detail=str(err.detail or err.title),
            code="OIDC_SSRF_BLOCKED",
            status=422,
            title="OIDC Host Blocked",
        ) from err
    except Exception as err:
        msg = f"DNS resolution failed for {field_name} host '{hostname}': {err}"
        raise SSRFBlockedError(
            detail=msg, code="OIDC_SSRF_BLOCKED", status=422, title="OIDC Host Blocked"
        ) from err

    if not records:
        msg = f"DNS resolution returned zero records for {field_name} host '{hostname}'"
        raise SSRFBlockedError(
            detail=msg, code="OIDC_SSRF_BLOCKED", status=422, title="OIDC Host Blocked"
        )

    validated_records: list[IPv4Address | IPv6Address] = []
    for rec in records:
        try:
            validated_records.append(
                validate_oidc_ip(rec, allowed_cidrs=effective_cidrs, field_name=field_name)
            )
        except ValueError as err:
            raise SSRFBlockedError(
                detail=str(err),
                code="OIDC_SSRF_BLOCKED",
                status=422,
                title="OIDC Host Blocked",
            ) from err

    return cleaned, validated_records[0]


AllowedAlg = Literal["RS256", "PS256", "ES256", "EdDSA"]


def _default_allowed_algs() -> list[AllowedAlg]:
    return ["RS256", "ES256"]


FORBIDDEN_PUBLIC_CONFIG_KEYS = {
    "client_secret",
    "private_key",
    "refresh_token",
    "google_oauth_json",
    "redirect_uris",
    "javascript_origins",
}


class OidcCardConfig(BaseModel):
    """Configuration schema for OIDC and OAuth2 authentication provider cards."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["OIDC", "OAUTH2"]
    allowed_private_cidrs: list[str] = Field(default_factory=list)
    issuer: str | None = None
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None
    userinfo_endpoint: str | None = None
    jwks_uri: str | None = None
    client_id: str = Field(min_length=1, max_length=255)
    client_auth: Literal["client_secret_basic", "private_key_jwt"] = "client_secret_basic"
    scopes: list[str] = Field(default_factory=lambda: ["openid", "profile", "email"])
    subject_claim: str = "sub"
    email_claim: str = "email"
    email_verified_claim: str = "email_verified"
    groups_claim: str | None = None
    allowed_algs: list[AllowedAlg] = Field(default_factory=_default_allowed_algs)
    admin_allowlist: list[str] = Field(default_factory=list)
    user_allowlist: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def reject_secrets_and_normalize(cls, data: object) -> object:
        """Reject secrets in public_config and normalize frontend UI alias keys."""
        if not isinstance(data, dict):
            return data
        for forbidden in ("client_secret", "private_key", "refresh_token", "google_oauth_json"):
            if forbidden in data and data[forbidden] is not None:
                raise ProblemException(
                    code="SECRET_IN_PUBLIC_CONFIG",
                    status=422,
                    title="Secret In Public Config",
                    detail=f"Forbidden credential key '{forbidden}' found in public_config.",
                )
        d = dict(data)
        if "issuer_url" in d and "issuer" not in d:
            d["issuer"] = d.pop("issuer_url")
        elif "issuer_url" in d:
            d.pop("issuer_url")
        if "token_auth_method" in d and "client_auth" not in d:
            d["client_auth"] = d.pop("token_auth_method")
        elif "token_auth_method" in d:
            d.pop("token_auth_method")
        d.pop("pkce_method", None)
        d.pop("access_mode", None)
        return d

    @field_validator("allowed_private_cidrs", mode="after")
    @classmethod
    def validate_allowed_private_cidrs(cls, v: list[str]) -> list[str]:
        """Validate explicit admin-configured internal/LAN IdP CIDRs."""
        parsed = parse_allowed_oidc_cidrs(v)
        return [str(net) for net in parsed]

    @field_validator(
        "issuer",
        "authorization_endpoint",
        "token_endpoint",
        "userinfo_endpoint",
        "jwks_uri",
        mode="after",
    )
    @classmethod
    def validate_endpoints(cls, v: str | None, info: object) -> str | None:
        """Validate URL scheme and SSRF constraints on endpoints."""
        field_name = getattr(info, "field_name", "endpoint")
        data = getattr(info, "data", None)
        allowed_cidrs = data.get("allowed_private_cidrs") if isinstance(data, dict) else None
        return _validate_safe_url(v, field_name, allowed_cidrs=allowed_cidrs)

    @model_validator(mode="after")
    def validate_kind_requirements(self) -> OidcCardConfig:
        """Validate mandatory endpoints and scopes depending on provider kind."""
        if self.kind == "OIDC":
            if not self.issuer:
                msg = "OIDC provider cards require an 'issuer' endpoint"
                raise ValueError(msg)
            if "openid" not in self.scopes:
                msg = "OIDC provider cards must include 'openid' scope"
                raise ValueError(msg)
        elif self.kind == "OAUTH2":
            if not self.authorization_endpoint:
                msg = "OAuth2 provider cards require an 'authorization_endpoint'"
                raise ValueError(msg)
            if not self.token_endpoint:
                msg = "OAuth2 provider cards require a 'token_endpoint'"
                raise ValueError(msg)
            if not self.userinfo_endpoint:
                msg = "OAuth2 provider cards require a 'userinfo_endpoint'"
                raise ValueError(msg)

        if not self.allowed_algs:
            msg = "allowed_algs cannot be empty"
            raise ValueError(msg)

        return self
