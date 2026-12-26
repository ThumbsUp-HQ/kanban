"""Security headers middleware and Content-Security-Policy definition.

Implements the hardened production HTTP response headers mandated by Section 5.4,
including the strict Content-Security-Policy, anti-framing, nosniff, and
standalone cleartext loopback protections, as well as spoof-resistant client IP
resolution with trusted proxy traversal.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import uuid
from ipaddress import IPv6Address
from typing import TYPE_CHECKING, Final
from urllib.parse import urlparse

from starlette.datastructures import Headers

from kanban.security.client_ip import (
    _extract_direct_peer,
    _format_ip,
    _is_trusted,
    _parse_trusted_networks,
    _resolve_from_xff,
    resolve_client_ip,
)
from kanban.security.client_ip import (
    _get_raw_trusted_proxies as _client_ip_get_raw_trusted_proxies,
)
from kanban.settings import get_settings

__all__ = [
    "CSP_POLICY",
    "SecurityHeadersMiddleware",
    "_extract_direct_peer",
    "_format_ip",
    "_get_raw_trusted_proxies",
    "_is_trusted",
    "_parse_trusted_networks",
    "_resolve_from_xff",
    "build_csp_policy",
    "resolve_client_ip",
]

if TYPE_CHECKING:
    from collections.abc import Sequence
    from ipaddress import IPv4Network, IPv6Network

    from starlette.types import ASGIApp, Message, Receive, Scope, Send

    from kanban.settings import Settings

CSP_POLICY: Final[str] = (
    "default-src 'none'; "
    "manifest-src 'self'; "
    "script-src 'self'; "
    "worker-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' blob: data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "media-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "require-trusted-types-for 'script'; "
    "trusted-types kanban-sanitizer kanban-worker dompurify;"
)


_ASCII_SPACE_ORD: Final[int] = 0x20
_ASCII_DEL_ORD: Final[int] = 0x7F
_MAX_TCP_PORT: Final[int] = 65535


def _normalize_csp_hostname(hostname: str) -> str:
    """Normalize an IPv4/IPv6 literal or IDNA hostname for CSP authority."""
    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        try:
            return hostname.strip().lower().encode("idna").decode("ascii")
        except UnicodeError as err:
            msg = f"Invalid IDNA hostname in origin: {hostname!r}"
            raise ValueError(msg) from err
    return f"[{ip_obj.compressed}]" if isinstance(ip_obj, IPv6Address) else ip_obj.compressed


def _normalize_csp_authority(raw_origin: str) -> tuple[str, str]:
    """Validate and IDNA-normalize (scheme, host[:port]) from a public origin URL."""
    cleaned = raw_origin.strip()
    if any(
        ch.isspace() or ord(ch) < _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD for ch in cleaned
    ):
        msg = f"Invalid whitespace or control character in origin: {raw_origin!r}"
        raise ValueError(msg)

    if any(ch in cleaned for ch in (";", '"', "'", "*", "@", "?", "#")):
        msg = f"Forbidden character in origin: {raw_origin!r}"
        raise ValueError(msg)

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        msg = f"Unsupported origin scheme {scheme!r} for CSP"
        raise ValueError(msg)

    if parsed.path or parsed.params or parsed.query or parsed.fragment:
        msg = f"Origin must not include path, params, query, or fragment: {raw_origin!r}"
        raise ValueError(msg)

    netloc = parsed.netloc
    if not netloc or "/" in netloc:
        msg = f"Invalid authority in origin: {raw_origin!r}"
        raise ValueError(msg)

    try:
        port = parsed.port
    except ValueError as err:
        msg = f"Invalid port in origin authority: {netloc!r}"
        raise ValueError(msg) from err

    if port is not None and not (1 <= port <= _MAX_TCP_PORT):
        msg = f"Port out of range in origin authority: {port}"
        raise ValueError(msg)

    if not parsed.hostname:
        msg = f"Missing hostname in origin authority: {netloc!r}"
        raise ValueError(msg)

    norm_host = _normalize_csp_hostname(parsed.hostname)
    authority = f"{norm_host}:{port}" if port is not None else norm_host
    return scheme, authority


def _collect_csp_origins(settings: Settings) -> list[str]:
    """Collect ordered primary and active extra public origins from a Settings object."""
    from kanban.auth.origin_policy import get_origin_policy_snapshot  # noqa: PLC0415
    from kanban.settings import Settings as ConcreteSettings  # noqa: PLC0415

    origins: list[str] = []
    raw_origin = getattr(settings, "public_origin", None)
    primary = raw_origin.strip() if isinstance(raw_origin, str) and raw_origin.strip() else None
    if primary is None:
        raw_base = getattr(settings, "public_base_url", None)
        if isinstance(raw_base, str):
            candidate = raw_base.strip()
            if candidate and candidate.rstrip("/") != "https://kanban.example":
                primary = candidate
    if primary is not None:
        origins.append(primary)

    settings_obj: object = settings
    if isinstance(settings_obj, ConcreteSettings):
        raw_extras: object = get_origin_policy_snapshot(settings_obj).active_extra_origins
    else:
        raw_extras = getattr(settings_obj, "extra_public_origins", ())
    if isinstance(raw_extras, (tuple, list, set, frozenset)):
        for extra in raw_extras:
            if isinstance(extra, str) and extra.strip() and extra.strip() not in origins:
                origins.append(extra.strip())
    return origins


def build_csp_policy(settings: Settings | None = None) -> str:
    """Build Content-Security-Policy header value tailored to deployment mode and public origins."""
    if settings is None:
        return CSP_POLICY

    origins = _collect_csp_origins(settings)
    if not origins:
        return CSP_POLICY

    connect_sources = ["'self'"]
    for origin in origins:
        scheme, authority = _normalize_csp_authority(origin)
        wss_src = f"wss://{authority}"
        if wss_src not in connect_sources:
            connect_sources.append(wss_src)
        if scheme == "http":
            ws_scheme = "ws"
            ws_src = f"{ws_scheme}://{authority}"
            if ws_src not in connect_sources:
                connect_sources.append(ws_src)

    connect_directive = f"connect-src {' '.join(connect_sources)};"
    return CSP_POLICY.replace("connect-src 'self';", connect_directive, 1)


_SECURITY_HEADER_NAMES: Final[frozenset[bytes]] = frozenset(
    {
        b"content-security-policy",
        b"x-content-type-options",
        b"referrer-policy",
        b"x-frame-options",
        b"cross-origin-opener-policy",
        b"cross-origin-resource-policy",
        b"permissions-policy",
        b"strict-transport-security",
    }
)
_PUBLIC_SHARE_PREFIX: Final[str] = "/api/v1/public/shares"
_PUBLIC_SHARE_CACHE_CONTROL: Final[bytes] = b"no-store, max-age=0"
_PUBLIC_SHARE_ROBOTS_TAG: Final[bytes] = b"noindex, nofollow, noarchive"
_PUBLIC_SHARE_HEADER_NAMES: Final[frozenset[bytes]] = frozenset(
    {
        b"cache-control",
        b"x-robots-tag",
    }
)
_CROSS_ORIGIN_OAUTH_EXACT_PATHS: Final[frozenset[str]] = frozenset(
    {
        "/oauth/jwks.json",
        "/oauth/register",
        "/oauth/token",
        "/oauth/revoke",
        "/oauth/device/authorize",
    }
)
_CROSS_ORIGIN_WELL_KNOWN_PREFIXES: Final[tuple[str, ...]] = (
    "/.well-known/oauth-authorization-server",
    "/.well-known/openid-configuration",
    "/.well-known/oauth-protected-resource",
)


def _is_cross_origin_oauth_path(path: str) -> bool:
    """Return True only for machine/discovery OAuth endpoints (never /oauth/authorize*)."""
    if path in _CROSS_ORIGIN_OAUTH_EXACT_PATHS:
        return True
    return any(
        path == prefix or path.startswith(f"{prefix}/")
        for prefix in _CROSS_ORIGIN_WELL_KNOWN_PREFIXES
    )


def _enforce_csp_frame_ancestors_none(custom_csp: bytes) -> bytes:
    """Ensure any route-level custom Content-Security-Policy enforces frame-ancestors 'none'."""
    text_csp = custom_csp.decode("latin1")
    directives = [part.strip() for part in text_csp.split(";") if part.strip()]
    rebuilt: list[str] = []
    found_frame_ancestors = False
    for directive in directives:
        tokens = directive.split()
        if tokens and tokens[0].lower() == "frame-ancestors":
            found_frame_ancestors = True
            rebuilt.append("frame-ancestors 'none'")
        else:
            rebuilt.append(directive)
    if not found_frame_ancestors:
        rebuilt.append("frame-ancestors 'none'")
    trailing = ";" if text_csp.rstrip().endswith(";") else ""
    return ("; ".join(rebuilt) + trailing).encode("latin1")


def _is_public_share_path(path: str) -> bool:
    """Return True when the request targets the unauthenticated public share API."""
    return path == _PUBLIC_SHARE_PREFIX or path.startswith(f"{_PUBLIC_SHARE_PREFIX}/")


def _extract_host(host_header: str) -> str:
    """Extract lowercase host without port, preserving IPv6 brackets."""
    host = host_header.strip().lower()
    if host.startswith("["):
        closing = host.find("]")
        if closing != -1:
            return host[: closing + 1]
    if ":" in host:
        return host.rsplit(":", 1)[0]
    return host


def _split_quoted_tokens(text: str, sep: str) -> list[str] | None:
    """Split RFC 7239 header text on sep outside double quotes; None on unclosed quote."""
    parts: list[str] = []
    buf: list[str] = []
    in_quotes = False
    escaped = False
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
        elif in_quotes:
            if ch == "\\":
                buf.append(ch)
                escaped = True
            elif ch == '"':
                in_quotes = False
                buf.append(ch)
            else:
                buf.append(ch)
        elif ch == '"':
            in_quotes = True
            buf.append(ch)
        elif ch == sep:
            parts.append("".join(buf))
            buf.clear()
        else:
            buf.append(ch)
    if in_quotes or escaped:
        return None
    parts.append("".join(buf))
    return parts


def _extract_rightmost_forwarded_proto(forwarded: str) -> str | None:
    """Return the proto value from the rightmost RFC 7239 Forwarded element."""
    elements = _split_quoted_tokens(forwarded, ",")
    if elements is None:
        return "invalid"
    non_empty = [el.strip() for el in elements if el.strip()]
    if not non_empty:
        return None
    protos: list[str] = []
    for param in _split_quoted_tokens(non_empty[-1], ";") or ():
        key, sep, val = param.strip().partition("=")
        if sep and key.strip().lower() == "proto":
            cleaned = val.strip()
            if len(cleaned) > 1 and cleaned.startswith('"') and cleaned.endswith('"'):
                cleaned = cleaned[1:-1]
            protos.append(cleaned.strip().lower())
    if not protos:
        return None
    if len(set(protos)) > 1:
        return "invalid"
    return protos[-1]


def _has_forwarded_https_proto(forwarded: str) -> bool:
    """Check rightmost RFC 7239 Forwarded element for proto=https."""
    return _extract_rightmost_forwarded_proto(forwarded) == "https"


def _extract_rightmost_proto(headers: Headers, header_name: str) -> str | None:
    """Concatenate multi-header values in wire order and return rightmost token."""
    values = [val.strip() for val in headers.getlist(header_name) if val.strip()]
    if not values:
        return None
    joined = ",".join(values)
    tokens = [tok.strip().lower() for tok in joined.split(",") if tok.strip()]
    if not tokens:
        return None
    return tokens[-1]


def _is_https_request(
    scope: Scope,
    headers: Headers,
    trusted_proxies: Sequence[IPv4Network | IPv6Network | str] | str | None = None,
) -> bool:
    """Determine whether request arrived over HTTPS directly or via a trusted proxy."""
    raw_scheme = scope.get("scheme")
    if isinstance(raw_scheme, str) and raw_scheme.strip().lower() in ("https", "wss"):
        return True

    peer = _extract_direct_peer(scope)
    if isinstance(peer, str):
        return False

    raw_trusted = _get_raw_trusted_proxies() if trusted_proxies is None else trusted_proxies
    trusted_nets = _parse_trusted_networks(raw_trusted)
    if not trusted_nets or not _is_trusted(peer, trusted_nets):
        return False

    proto_candidates: list[str] = []
    xf_proto = _extract_rightmost_proto(headers, "x-forwarded-proto")
    if xf_proto is not None:
        proto_candidates.append(xf_proto)

    xf_scheme = _extract_rightmost_proto(headers, "x-forwarded-scheme")
    if xf_scheme is not None:
        proto_candidates.append(xf_scheme)

    forwarded_values = [val.strip() for val in headers.getlist("forwarded") if val.strip()]
    if forwarded_values:
        fwd_proto = _extract_rightmost_forwarded_proto(",".join(forwarded_values))
        if fwd_proto is not None:
            proto_candidates.append(fwd_proto)

    return bool(proto_candidates) and all(proto == "https" for proto in proto_candidates)


def _normalize_host_idna(host_name: str) -> set[str]:
    """Generate canonical ASCII Punycode and Unicode representations of a host name."""
    seeds = {host_name}
    # Handle UTF-8 host header bytes decoded as latin-1 by ASGI/Starlette
    with contextlib.suppress(UnicodeError):
        seeds.add(host_name.encode("latin-1").decode("utf-8"))

    candidates = set(seeds)
    for seed in seeds:
        with contextlib.suppress(UnicodeError):
            idna_ascii = seed.encode("idna").decode("ascii")
            candidates.add(idna_ascii)
            candidates.add(idna_ascii.encode("ascii").decode("idna"))
    return candidates


def _is_host_allowed(host_name: str, allowed_hosts: frozenset[str] | set[str]) -> bool:
    """Check if host matches allowed cleartext hosts under IDN / Punycode normalization."""
    candidates = _normalize_host_idna(host_name)
    if any(h in allowed_hosts for h in candidates):
        return True

    for allowed in allowed_hosts:
        with contextlib.suppress(UnicodeError):
            if allowed.encode("idna").decode("ascii") in candidates:
                return True

    return False


def _get_raw_trusted_proxies(settings: Settings | None = None) -> str:
    """Delegate raw trusted proxies lookup to the canonical client_ip helper."""
    if settings is not None and hasattr(settings, "trusted_proxies"):
        return _client_ip_get_raw_trusted_proxies(settings_loader=lambda: settings)
    return _client_ip_get_raw_trusted_proxies(settings_loader=get_settings)


class SecurityHeadersMiddleware:
    """Pure ASGI middleware enforcing hardening headers and standalone Host rules."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        """Initialize middleware with inner ASGI application and settings."""
        self.app = app
        self.settings = settings
        self._cached_origins_key: tuple[str, ...] | None = None
        self._default_csp_bytes = self._resolve_default_csp_bytes()

    def _resolve_default_csp_bytes(self) -> bytes:
        """Compute (and cache by authorized_origins) dynamic Content-Security-Policy."""
        from kanban.auth.origin_policy import get_origin_policy_snapshot  # noqa: PLC0415

        snapshot = get_origin_policy_snapshot(self.settings)
        if snapshot.authorized_origins != self._cached_origins_key:
            self._default_csp_bytes = build_csp_policy(self.settings).encode("latin1")
            self._cached_origins_key = snapshot.authorized_origins
        return self._default_csp_bytes

    async def _check_standalone_cleartext(
        self,
        scope: Scope,
        send: Send,
        *,
        is_public_share: bool,
    ) -> bool:
        """Block non-HTTPS standalone requests from untrusted hosts; return True if rejected."""
        if self.settings.deployment_mode != "standalone" or not self.settings.block_cleartext_http:
            return False
        headers = Headers(scope=scope)
        raw_trusted = _get_raw_trusted_proxies(self.settings)
        if _is_https_request(scope, headers, trusted_proxies=raw_trusted):
            return False
        host_header = headers.get("host")
        if not host_header:
            await self._send_problem(
                send,
                status=400,
                title="Bad Request",
                detail="Host header is required",
                is_public_share=is_public_share,
            )
            return True

        host_name = _extract_host(host_header)
        if not _is_host_allowed(host_name, self.settings.standalone_cleartext_hosts):
            await self._send_problem(
                send,
                status=403,
                title="CLEARTEXT_HTTP_BLOCKED",
                detail=(
                    "Standalone mode serves cleartext HTTP only to localhost. "
                    "Put a TLS reverse proxy in front or add the host to "
                    "KB_STANDALONE_CLEARTEXT_HOSTS."
                ),
                is_public_share=is_public_share,
            )
            return True
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Process incoming ASGI HTTP request and enforce security headers."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        is_public_share = _is_public_share_path(path)

        headers = Headers(scope=scope)
        raw_trusted = _get_raw_trusted_proxies(self.settings)
        is_https = _is_https_request(scope, headers, trusted_proxies=raw_trusted)
        emit_hsts = self.settings.deployment_mode == "production" or is_https

        if await self._check_standalone_cleartext(scope, send, is_public_share=is_public_share):
            return

        qs = scope.get("query_string", b"").decode("latin1")
        is_oauth_popup = path.startswith("/oauth/authorize") or (
            path == "/login"
            and ("next=/oauth/" in qs or "next=%2Foauth%2F" in qs or "next=%2foauth%2f" in qs)
        )
        is_cross_origin_oauth = _is_cross_origin_oauth_path(path)

        if is_cross_origin_oauth and scope.get("method") == "OPTIONS":
            cors_headers = self._inject_security_headers(
                [
                    (b"access-control-allow-origin", b"*"),
                    (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
                    (
                        b"access-control-allow-headers",
                        b"Authorization, Content-Type, MCP-Protocol-Version",
                    ),
                    (b"vary", b"Origin, Host, X-Forwarded-Host, X-Forwarded-Proto"),
                ],
                coop_unsafe_none=is_oauth_popup,
                corp_cross_origin=True,
                is_public_share=is_public_share,
                emit_hsts=emit_hsts,
            )
            await send({"type": "http.response.start", "status": 204, "headers": cors_headers})
            await send({"type": "http.response.body", "body": b""})
            return

        response_started = False

        # Wrap send to inject security headers
        async def send_wrapper(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                message["headers"] = self._inject_security_headers(
                    message.get("headers", []),
                    coop_unsafe_none=is_oauth_popup,
                    corp_cross_origin=is_cross_origin_oauth,
                    add_oauth_cors=is_cross_origin_oauth,
                    is_public_share=is_public_share,
                    emit_hsts=emit_hsts,
                )
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            if is_public_share and not response_started:
                await self._send_internal_error_problem(
                    scope,
                    send,
                    is_public_share=True,
                    emit_hsts=emit_hsts,
                )
            raise

    def _inject_security_headers(  # noqa: PLR0913
        self,
        existing_headers: list[tuple[bytes, bytes]],
        *,
        coop_unsafe_none: bool = False,
        corp_cross_origin: bool = False,
        add_oauth_cors: bool = False,
        is_public_share: bool = False,
        emit_hsts: bool | None = None,
    ) -> list[tuple[bytes, bytes]]:
        """Construct canonical security headers while preserving route-specific CSP."""
        custom_csp: bytes | None = None
        raw_headers: list[tuple[bytes, bytes]] = []
        existing_names: set[bytes] = set()
        for name, value in existing_headers:
            lname = name.lower()
            existing_names.add(lname)
            if lname == b"content-security-policy":
                custom_csp = value
            elif lname not in _SECURITY_HEADER_NAMES and not (
                is_public_share and lname in _PUBLIC_SHARE_HEADER_NAMES
            ):
                raw_headers.append((name, value))

        csp_val = (
            _enforce_csp_frame_ancestors_none(custom_csp)
            if custom_csp is not None
            else self._resolve_default_csp_bytes()
        )
        raw_headers.append((b"content-security-policy", csp_val))
        raw_headers.append((b"x-content-type-options", b"nosniff"))
        raw_headers.append((b"referrer-policy", b"no-referrer"))
        raw_headers.append((b"x-frame-options", b"DENY"))
        raw_headers.append(
            (
                b"cross-origin-opener-policy",
                b"unsafe-none" if coop_unsafe_none else b"same-origin",
            )
        )
        raw_headers.append(
            (
                b"cross-origin-resource-policy",
                b"cross-origin" if corp_cross_origin else b"same-origin",
            )
        )
        raw_headers.append((b"permissions-policy", b"camera=(), microphone=(), geolocation=()"))
        if add_oauth_cors:
            if b"access-control-allow-origin" not in existing_names:
                raw_headers.append((b"access-control-allow-origin", b"*"))
            if b"vary" not in existing_names:
                raw_headers.append((b"vary", b"Origin, Host, X-Forwarded-Host, X-Forwarded-Proto"))

        should_emit_hsts = (
            self.settings.deployment_mode == "production" if emit_hsts is None else emit_hsts
        )
        if should_emit_hsts and self.settings.hsts_max_age > 0:
            hsts_value = f"max-age={self.settings.hsts_max_age}; includeSubDomains".encode("latin1")
            raw_headers.append((b"strict-transport-security", hsts_value))

        if is_public_share:
            raw_headers.append((b"cache-control", _PUBLIC_SHARE_CACHE_CONTROL))
            raw_headers.append((b"x-robots-tag", _PUBLIC_SHARE_ROBOTS_TAG))

        return raw_headers

    async def _send_problem(
        self,
        send: Send,
        status: int,
        title: str,
        detail: str,
        *,
        is_public_share: bool = False,
    ) -> None:
        body = json.dumps(
            {
                "type": "about:blank",
                "title": title,
                "status": status,
                "detail": detail,
            }
        ).encode("utf-8")

        raw_headers = self._inject_security_headers(
            [
                (b"content-type", b"application/problem+json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
            is_public_share=is_public_share,
        )

        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": raw_headers,
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": body,
            }
        )

    async def _send_internal_error_problem(
        self,
        scope: Scope,
        send: Send,
        *,
        is_public_share: bool,
        emit_hsts: bool | None = None,
    ) -> None:
        """Emit an RFC 7807 500 response stamped with security and public share headers."""
        state = scope.get("state")
        raw_req_id = state.get("request_id") if isinstance(state, dict) else None
        req_id = (
            raw_req_id
            if isinstance(raw_req_id, str) and raw_req_id.isascii() and raw_req_id
            else uuid.uuid4().hex
        )
        body = json.dumps(
            {
                "type": "urn:kanban:problem:INTERNAL_ERROR",
                "title": "Internal Server Error",
                "status": 500,
                "code": "INTERNAL_ERROR",
                "request_id": req_id,
            }
        ).encode("utf-8")
        raw_headers = self._inject_security_headers(
            [
                (b"content-type", b"application/problem+json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"x-request-id", req_id.encode("ascii")),
            ],
            is_public_share=is_public_share,
            emit_hsts=emit_hsts,
        )
        await send(
            {
                "type": "http.response.start",
                "status": 500,
                "headers": raw_headers,
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b"" if scope.get("method") == "HEAD" else body,
            }
        )
