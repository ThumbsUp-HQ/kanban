# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""RFC 9728 protected-resource metadata endpoints for MCP surfaces (KB-P4-02b, KB-P4-15)."""

from __future__ import annotations

import contextlib
import ipaddress
import os
import re
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Final

from starlette.responses import JSONResponse, Response

if TYPE_CHECKING:
    from starlette.requests import Request

__all__ = [
    "SURFACE_SCOPES",
    "UntrustedHostError",
    "build_protected_resource_metadata",
    "protected_resource_metadata_endpoint",
    "resolve_public_base_url",
]

SURFACE_SCOPES: Final[dict[str, list[str]]] = {
    "agent": ["agent:read", "agent:write"],
    "docs": ["docs:read", "docs:write"],
    "admin": ["admin:read", "admin:write", "admin:destructive"],
}

_PUBLIC_ORIGIN_ENV_KEYS: Final[tuple[str, ...]] = (
    "KB_PUBLIC_ORIGIN",
    "KANBAN_PUBLIC_ORIGIN",
    "KB_PUBLIC_BASE_URL",
    "KANBAN_PUBLIC_BASE_URL",
)
_TRUSTED_PROXIES_ENV_KEYS: Final[tuple[str, ...]] = (
    "KB_TRUSTED_PROXIES",
    "KANBAN_TRUSTED_PROXIES",
    "KB_FORWARDED_ALLOW_IPS",
)
_ALLOWED_HOSTS_ENV_KEYS: Final[tuple[str, ...]] = (
    "KB_ALLOWED_HOSTS",
    "KANBAN_ALLOWED_HOSTS",
)
_DEPLOYMENT_MODE_ENV_KEYS: Final[tuple[str, ...]] = (
    "KB_DEPLOYMENT_MODE",
    "KANBAN_DEPLOYMENT_MODE",
    "KB_ENV",
    "KANBAN_ENV",
    "ENVIRONMENT",
)
_PROD_MODES: Final[frozenset[str]] = frozenset(
    {"production", "prod", "production_multi_container", "multi_container"}
)
_NON_PROD_MODES: Final[frozenset[str]] = frozenset(
    {
        "standalone",
        "standalone_inprocess",
        "standalone_embedded_pg",
        "dev",
        "development",
        "local",
        "test",
        "testing",
    }
)
DEV_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset(
    {"localhost", "127.0.0.1", "[::1]", "testserver", "testclient", "test"}
)
_MAX_AUTHORITY_HEADER_LEN: Final[int] = 512
_MAX_HOST_LEN: Final[int] = 265
_MAX_DNS_NAME_LEN: Final[int] = 253
_MAX_PORT: Final[int] = 65535
_MAX_FORWARDED_HOPS: Final[int] = 16
_ASCII_PRINTABLE_MIN: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_FORBIDDEN_AUTHORITY_CHARS: Final[frozenset[str]] = frozenset({"@", "/", "\\", "?", "#", ";", ","})
_HOST_LABEL_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_UNCONFIGURED_KANBAN_DEFAULT_BASE_URL: Final[str] = "https://kanban.example"


class UntrustedHostError(ValueError):
    """Raised when Host or forwarding headers are malformed or not allowlisted."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 421,
        error_code: str = "untrusted_host",
    ) -> None:
        """Initialize host validation error with HTTP status and error code."""
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


def _has_control_or_non_ascii(value: str) -> bool:
    """Return True if string contains CR, LF, NUL, control chars, or non-ASCII bytes."""
    return any(ord(ch) < _ASCII_PRINTABLE_MIN or ord(ch) >= _ASCII_DEL for ch in value)


def _extract_header_values(headers: object, name: str) -> list[str]:
    """Extract all values for a header name in wire order."""
    if headers is None:
        return []
    getlist = getattr(headers, "getlist", None)
    if callable(getlist):
        return [str(v) for v in getlist(name)]
    if isinstance(headers, Mapping):
        target = name.lower()
        return [str(v) for k, v in headers.items() if str(k).lower() == target]
    return []


def is_production_mode(settings: object | None = None) -> bool:
    """Determine whether runtime is operating in fail-closed production mode."""
    for env_key in _DEPLOYMENT_MODE_ENV_KEYS:
        raw_val = os.environ.get(env_key, "").strip().lower()
        if raw_val in _PROD_MODES:
            return True
        if raw_val in _NON_PROD_MODES:
            return False

    if settings is not None:
        dep_mode = getattr(settings, "deployment_mode", None)
        if isinstance(dep_mode, str) and dep_mode.strip():
            norm_dep = dep_mode.strip().lower()
            if norm_dep in _PROD_MODES:
                return True
            if norm_dep in _NON_PROD_MODES:
                return False
        if getattr(settings, "mode", None) == "standalone_inprocess":
            return False

    return not os.environ.get("PYTEST_CURRENT_TEST")


def get_configured_public_origin(settings: object | None = None) -> str | None:
    """Return statically configured canonical public origin from env or settings."""
    for env_key in _PUBLIC_ORIGIN_ENV_KEYS:
        env_origin = os.environ.get(env_key, "").strip()
        if env_origin:
            return env_origin.rstrip("/")

    if settings is not None:
        pub_origin = getattr(settings, "public_origin", None)
        if isinstance(pub_origin, str) and pub_origin.strip():
            return pub_origin.strip().rstrip("/")
        pub_base = getattr(settings, "public_base_url", None)
        if isinstance(pub_base, str) and pub_base.strip():
            cleaned = pub_base.strip().rstrip("/")
            if cleaned != _UNCONFIGURED_KANBAN_DEFAULT_BASE_URL:
                return cleaned

    return None


def get_configured_public_origins(settings: object | None = None) -> tuple[str, ...]:
    """Return ordered primary + extra configured public origins (empty if unconfigured)."""
    from kanban.origin_utils import parse_extra_public_origins_env  # noqa: PLC0415

    origins: list[str] = []
    primary = get_configured_public_origin(settings)
    if primary:
        origins.append(primary)
    for extra in parse_extra_public_origins_env(settings):
        if extra not in origins:
            origins.append(extra)
    return tuple(origins)


def resolve_configured_origin_for_request(
    *,
    headers: Mapping[str, str] | None,
    scope: Mapping[str, Any] | None,
    settings: object | None = None,
    trusted_proxies: str | None = None,
    default_scheme: str = "https",
) -> tuple[str | None, bool]:
    """Resolve static or multi-origin configured public URL for a request.

    Returns (origin_or_none, is_static_cacheable). When >1 origins are configured,
    returns (matched_origin_or_primary, False) so shared caches never cross-serve domains.
    """
    configured = get_configured_public_origins(settings)
    if not configured:
        return None, False
    if len(configured) == 1:
        return configured[0], True
    if headers is None or len(headers) == 0:
        return configured[0], False

    from kanban.origin_utils import normalize_public_origin  # noqa: PLC0415

    authorized: dict[str, str] = {}
    for raw_orig in configured:
        try:
            _, _, _, norm = normalize_public_origin(raw_orig, field_name="public_origin")
        except ValueError:
            norm = raw_orig.lower().rstrip("/")
        authorized[norm] = norm

    trust_fwd = is_trusted_proxy_scope(
        scope,
        trusted_proxies=trusted_proxies,
        settings=settings,
    )
    try:
        candidate_origin, _, _, _, _ = extract_validated_request_origin(
            headers=headers,
            default_scheme=default_scheme,
            trust_fwd=trust_fwd,
        )
        _, _, _, norm_cand = normalize_public_origin(candidate_origin, field_name="request_origin")
    except (UntrustedHostError, ValueError):
        return configured[0], False

    if norm_cand in authorized:
        return authorized[norm_cand], False
    return configured[0], False


def _resolve_raw_trusted_proxies(
    trusted_proxies: str | None = None,
    settings: object | None = None,
) -> str:
    """Resolve raw trusted proxy CIDR string strictly from explicit config or env."""
    if trusted_proxies is not None:
        return trusted_proxies.strip()

    settings_proxies = getattr(settings, "trusted_proxies", None) if settings is not None else None
    if isinstance(settings_proxies, str) and settings_proxies.strip():
        return settings_proxies.strip()

    for env_key in _TRUSTED_PROXIES_ENV_KEYS:
        val = os.environ.get(env_key, "").strip()
        if val:
            return val

    return ""


def _extract_peer_ip(
    scope: Mapping[str, Any] | None,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Extract and normalize peer IP address from ASGI scope, returning None if absent/invalid."""
    if not isinstance(scope, Mapping):
        return None
    client = scope.get("client")
    if not client or not isinstance(client, (tuple, list)) or client[0] is None:
        return None
    peer_ip_str = str(client[0]).strip().strip("[]")
    if not peer_ip_str:
        return None
    try:
        peer_ip = ipaddress.ip_address(peer_ip_str)
    except ValueError:
        return None
    if isinstance(peer_ip, ipaddress.IPv6Address) and peer_ip.ipv4_mapped is not None:
        return peer_ip.ipv4_mapped
    return peer_ip


def is_trusted_proxy_scope(
    scope: Mapping[str, Any] | None,
    trusted_proxies: str | None = None,
    *,
    settings: object | None = None,
) -> bool:
    """Return True only when ASGI client peer IP matches explicitly configured trusted proxies."""
    peer_ip = _extract_peer_ip(scope)
    if peer_ip is None:
        return False

    raw_proxies = _resolve_raw_trusted_proxies(trusted_proxies, settings)
    if not raw_proxies:
        return False

    from kanban.security.client_ip import _is_trusted, _parse_trusted_networks  # noqa: PLC0415

    trusted_nets = _parse_trusted_networks(raw_proxies)
    if not trusted_nets:
        return False
    return _is_trusted(peer_ip, trusted_nets)


def _get_request_settings(request: Request | None) -> object | None:
    """Safely retrieve app.state.settings from a Starlette Request without KeyError."""
    if request is None:
        return None
    scope = getattr(request, "scope", None)
    app_obj = scope.get("app") if isinstance(scope, Mapping) else None
    app_state = getattr(app_obj, "state", None)
    return getattr(app_state, "settings", None)


def _is_trusted_proxy_peer(
    request: Request,
    trusted_proxies: str | None = None,
) -> bool:
    """Return True if request peer IP is in explicitly configured trusted_proxies."""
    scope = getattr(request, "scope", None)
    return is_trusted_proxy_scope(
        scope if isinstance(scope, Mapping) else None,
        trusted_proxies=trusted_proxies,
        settings=_get_request_settings(request),
    )


def _parse_port(port_str: str) -> int:
    """Parse and validate a TCP port string in range 1..65535."""
    if not port_str or not (port_str.isascii() and port_str.isdigit()):
        msg = "Invalid port in Host authority"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_host")
    port = int(port_str)
    if not (1 <= port <= _MAX_PORT):
        msg = "Port out of range in Host authority"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_host")
    return port


def _parse_ipv6_authority(raw_authority: str) -> tuple[str, int | None]:
    """Validate bracketed IPv6 literal authority `[addr][:port]`."""
    end_idx = raw_authority.find("]")
    if end_idx <= 1:
        msg = "Malformed IPv6 Host authority"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_host")
    ip_text = raw_authority[1:end_idx]
    if "%" in ip_text:
        msg = "Zone identifier not permitted in Host authority"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_host")
    try:
        parsed_v6 = ipaddress.IPv6Address(ip_text)
    except ValueError as exc:
        msg = "Invalid IPv6 address in Host authority"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_host") from exc
    rest = raw_authority[end_idx + 1 :]
    if not rest:
        return f"[{parsed_v6}]", None
    if not rest.startswith(":"):
        msg = "Malformed suffix after IPv6 Host authority"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_host")
    return f"[{parsed_v6}]", _parse_port(rest[1:])


def _parse_hostname_or_ipv4_authority(raw_authority: str) -> tuple[str, int | None]:
    """Validate unbracketed IPv4 or DNS hostname authority `host[:port]`."""
    if "[" in raw_authority or "]" in raw_authority or raw_authority.count(":") > 1:
        msg = "Invalid Host authority syntax"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_host")
    port: int | None = None
    if ":" in raw_authority:
        host_part, port_str = raw_authority.split(":", 1)
        port = _parse_port(port_str)
    else:
        host_part = raw_authority

    if not host_part or len(host_part) > _MAX_DNS_NAME_LEN:
        msg = "Invalid hostname length in Host authority"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_host")

    host_lower = host_part.lower()
    try:
        return str(ipaddress.IPv4Address(host_lower)), port
    except ValueError:
        labels = host_lower.split(".")
        if any(not label or not _HOST_LABEL_RE.match(label) for label in labels):
            msg = "Invalid DNS hostname in Host authority"
            raise UntrustedHostError(msg, status_code=400, error_code="invalid_host") from None
        return host_lower, port


def parse_and_validate_authority(raw_authority: str) -> tuple[str, int | None, str]:
    """Validate HTTP authority syntax (host[:port]) and return (canonical_host, port, authority)."""
    if (
        not raw_authority
        or len(raw_authority) > _MAX_HOST_LEN
        or _has_control_or_non_ascii(raw_authority)
        or any(ch.isspace() or ch in _FORBIDDEN_AUTHORITY_CHARS for ch in raw_authority)
    ):
        msg = "Malformed Host authority"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_host")

    if raw_authority.startswith("["):
        canonical_host, port = _parse_ipv6_authority(raw_authority)
    else:
        canonical_host, port = _parse_hostname_or_ipv4_authority(raw_authority)

    canonical_authority = f"{canonical_host}:{port}" if port is not None else canonical_host
    return canonical_host, port, canonical_authority


def parse_allowed_hosts(settings: object | None = None) -> set[tuple[str, int | None]]:
    """Parse KB_ALLOWED_HOSTS / KANBAN_ALLOWED_HOSTS / settings.allowed_hosts into (host, port)."""
    raw_items: list[str] = []
    for env_key in _ALLOWED_HOSTS_ENV_KEYS:
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            raw_items.extend(env_val.split(","))
            break

    if not raw_items and settings is not None:
        settings_allowed = getattr(settings, "allowed_hosts", None)
        if isinstance(settings_allowed, str) and settings_allowed.strip():
            raw_items.extend(settings_allowed.split(","))
        elif isinstance(settings_allowed, Iterable) and not isinstance(
            settings_allowed, (bytes, bytearray)
        ):
            raw_items.extend(str(item) for item in settings_allowed)

    parsed: set[tuple[str, int | None]] = set()
    for raw_item in raw_items:
        cand = raw_item.strip()
        if not cand or cand == "*":
            continue
        with contextlib.suppress(UntrustedHostError):
            canonical_host, port, _ = parse_and_validate_authority(cand)
            parsed.add((canonical_host, port))
    return parsed


def is_authority_allowlisted(
    canonical_host: str,
    port: int | None,
    *,
    allowed_hosts: set[tuple[str, int | None]],
    is_production: bool,
) -> bool:
    """Return True if parsed (canonical_host, port) is explicitly allowlisted or non-prod local."""
    if (canonical_host, port) in allowed_hosts or (canonical_host, None) in allowed_hosts:
        return True
    return (not is_production) and (canonical_host in DEV_LOOPBACK_HOSTS)


def _extract_rightmost_forwarded_value(
    headers: object,
    header_name: str,
    *,
    error_code: str,
) -> str | None:
    """Validate all forwarded header entries and return the rightmost non-empty token."""
    values = _extract_header_values(headers, header_name)
    if not values:
        return None
    tokens: list[str] = []
    for raw_val in values:
        if len(raw_val) > _MAX_AUTHORITY_HEADER_LEN or _has_control_or_non_ascii(raw_val):
            msg = f"Malformed {header_name} header"
            raise UntrustedHostError(msg, status_code=400, error_code=error_code)
        for part in raw_val.split(","):
            cleaned = part.strip()
            if cleaned:
                tokens.append(cleaned)
    if not tokens or len(tokens) > _MAX_FORWARDED_HOPS:
        msg = f"Invalid {header_name} hop list"
        raise UntrustedHostError(msg, status_code=400, error_code=error_code)
    if len({tok.lower() for tok in tokens}) > 1:
        msg = f"Conflicting multiple values in {header_name} header"
        raise UntrustedHostError(msg, status_code=400, error_code=error_code)
    return tokens[-1]


def extract_validated_request_origin(
    *,
    headers: object,
    default_scheme: str = "http",
    trust_fwd: bool = False,
) -> tuple[str, str, int | None, str, bool]:
    """Extract and syntax-validate (origin, canonical_host, port, authority, used_xfh)."""
    host_values = _extract_header_values(headers, "host")
    if len(host_values) > 1:
        msg = "Multiple Host headers are not permitted"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_host")
    if host_values:
        raw_host_hdr = host_values[0]
        if len(raw_host_hdr) > _MAX_AUTHORITY_HEADER_LEN or _has_control_or_non_ascii(raw_host_hdr):
            msg = "Malformed Host header"
            raise UntrustedHostError(msg, status_code=400, error_code="invalid_host")

    xfh_val = (
        _extract_rightmost_forwarded_value(headers, "x-forwarded-host", error_code="invalid_host")
        if trust_fwd
        else None
    )
    xfp_val = (
        _extract_rightmost_forwarded_value(headers, "x-forwarded-proto", error_code="invalid_proto")
        if trust_fwd
        else None
    )

    used_xfh = xfh_val is not None
    raw_candidate_host = xfh_val if used_xfh else (host_values[0].strip() if host_values else "")
    if not raw_candidate_host:
        msg = "Host header is required"
        raise UntrustedHostError(msg, status_code=400, error_code="missing_host")

    canonical_host, port, authority = parse_and_validate_authority(raw_candidate_host)

    scheme = (xfp_val or default_scheme or "http").strip().lower()
    if scheme not in ("http", "https"):
        msg = "Invalid request scheme"
        raise UntrustedHostError(msg, status_code=400, error_code="invalid_proto")

    origin = f"{scheme}://{authority}"
    return origin, canonical_host, port, authority, used_xfh


def resolve_public_base_url_with_source(
    request: Request | None = None,
    *,
    trusted_proxies: str | None = None,
    settings: object | None = None,
) -> tuple[str, bool]:
    """Resolve canonical public base URL and whether it came from static config."""
    effective_settings = settings if settings is not None else _get_request_settings(request)

    scope = getattr(request, "scope", None) if request is not None else None
    default_scheme = (
        request.url.scheme
        if request is not None and hasattr(request, "url") and request.url.scheme
        else "https"
    )
    configured_origin, is_static = resolve_configured_origin_for_request(
        headers=request.headers if request is not None else None,
        scope=scope if isinstance(scope, Mapping) else None,
        settings=effective_settings,
        trusted_proxies=trusted_proxies,
        default_scheme=default_scheme,
    )
    if configured_origin is not None:
        return configured_origin, is_static

    if request is None:
        return "http://localhost:8000", False

    trust_fwd = is_trusted_proxy_scope(
        scope if isinstance(scope, Mapping) else None,
        trusted_proxies=trusted_proxies,
        settings=effective_settings,
    )
    default_scheme = (
        request.url.scheme if hasattr(request, "url") and request.url.scheme else "http"
    )
    origin, canonical_host, port, _, _ = extract_validated_request_origin(
        headers=request.headers,
        default_scheme=default_scheme,
        trust_fwd=trust_fwd,
    )
    allowed_hosts = parse_allowed_hosts(effective_settings)
    if not is_authority_allowlisted(
        canonical_host,
        port,
        allowed_hosts=allowed_hosts,
        is_production=is_production_mode(effective_settings),
    ):
        msg = "Untrusted Host header"
        raise UntrustedHostError(msg, status_code=421, error_code="untrusted_host")

    return origin, False


def resolve_public_base_url(
    request: Request | None = None,
    *,
    trusted_proxies: str | None = None,
    settings: object | None = None,
) -> str:
    """Resolve canonical public base URL from static origin or allowlisted request headers."""
    base_url, _ = resolve_public_base_url_with_source(
        request,
        trusted_proxies=trusted_proxies,
        settings=settings,
    )
    return base_url


def build_protected_resource_metadata(  # noqa: PLR0913
    surface: str,
    base_url: str,
    issuer: str | None = None,
    *,
    workspace_slug: str | None = None,
    project_key: str | None = None,
    exact_mcp_root: bool = False,
) -> dict[str, Any] | None:
    """Construct RFC 9728 metadata document for a given MCP surface and optional scope."""
    raw_surface = surface.lower().strip()
    normalized_surface = "agent" if (not raw_surface or raw_surface == "mcp") else raw_surface
    scopes = SURFACE_SCOPES.get(normalized_surface)
    if scopes is None:
        return None

    clean_base = base_url.rstrip("/")
    clean_issuer = issuer.rstrip("/") if issuer else clean_base

    if exact_mcp_root and not workspace_slug:
        resource = f"{clean_base}/mcp"
    else:
        resource = f"{clean_base}/mcp/{normalized_surface}"
        if workspace_slug:
            resource += f"/w/{workspace_slug}"
            if project_key:
                resource += f"/p/{project_key}"

    return {
        "resource": resource,
        "authorization_servers": [clean_issuer],
        "scopes_supported": scopes,
        "bearer_methods_supported": ["header"],
    }


def _parse_metadata_path(
    path: str, default_surface: str = ""
) -> tuple[str, str | None, str | None]:
    """Parse surface, workspace_slug, and project_key from an RFC 9728 discovery path."""
    prefix = "/.well-known/oauth-protected-resource"
    if not path.startswith(prefix):
        return default_surface or "agent", None, None

    sub = path[len(prefix) :].strip("/")
    parts = [p for p in sub.split("/") if p]
    if parts and parts[0] == "mcp":
        parts = parts[1:]

    surface = default_surface
    if parts and parts[0] in ("agent", "docs", "admin"):
        surface = parts[0]
        parts = parts[1:]
    elif parts and parts[0] == "w":
        surface = surface or "agent"
    elif parts:
        surface = parts[0]
        parts = parts[1:]
    else:
        surface = surface or "agent"

    workspace_slug: str | None = None
    project_key: str | None = None
    if parts and parts[0] == "w" and len(parts) >= 2:  # noqa: PLR2004
        workspace_slug = parts[1]
        if len(parts) >= 4 and parts[2] == "p":  # noqa: PLR2004
            project_key = parts[3]

    if not surface or surface == "mcp":
        surface = "agent"

    return surface, workspace_slug, project_key


async def protected_resource_metadata_endpoint(request: Request) -> Response:
    """Handle GET/OPTIONS /.well-known/oauth-protected-resource.

    Supports surface in path, bare /mcp, and optional [/w/...[/p/...]] suffixes.
    """
    cors_headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type, MCP-Protocol-Version",
        "Vary": "Origin, Host, X-Forwarded-Host, X-Forwarded-Proto",
    }
    if request.method == "OPTIONS":
        return Response(status_code=204, headers=cors_headers)

    try:
        base_url, is_static_origin = resolve_public_base_url_with_source(request)
    except UntrustedHostError as exc:
        return JSONResponse(
            {"error": exc.error_code, "message": str(exc)},
            status_code=exc.status_code,
            headers={"Cache-Control": "no-store", **cors_headers},
        )

    default_surface = request.path_params.get("surface", "").strip()
    path = request.url.path.rstrip("/")
    exact_mcp_root = path == "/.well-known/oauth-protected-resource/mcp"
    surface, workspace_slug, project_key = _parse_metadata_path(path, default_surface)

    # Allow explicit path_params override if provided
    workspace_slug = request.path_params.get("workspace_slug") or workspace_slug
    project_key = request.path_params.get("project_key") or project_key

    metadata = build_protected_resource_metadata(
        surface,
        base_url,
        workspace_slug=workspace_slug,
        project_key=project_key,
        exact_mcp_root=exact_mcp_root,
    )
    if metadata is None:
        return JSONResponse(
            {"error": "not_found", "message": f"Unknown surface {surface!r}"},
            status_code=404,
            headers={"Cache-Control": "no-store", **cors_headers},
        )

    cache_control = "public, max-age=3600" if is_static_origin else "no-store"
    return JSONResponse(
        metadata,
        headers={
            "Content-Type": "application/json",
            "Cache-Control": cache_control,
            **cors_headers,
        },
    )
