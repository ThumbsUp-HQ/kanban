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
import os
import uuid
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlparse

from starlette.datastructures import Headers

from kanban.settings import get_settings

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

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
    "connect-src 'self' wss:; "
    "media-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "require-trusted-types-for 'script'; "
    "trusted-types kanban-sanitizer dompurify;"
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


def build_csp_policy(settings: Settings | None = None) -> str:
    """Build Content-Security-Policy header value tailored to deployment mode and public origin."""
    if settings is None:
        return CSP_POLICY

    raw_origin = getattr(settings, "public_origin", None)
    origin = raw_origin.strip() if isinstance(raw_origin, str) and raw_origin.strip() else None
    if origin is None:
        raw_base = getattr(settings, "public_base_url", None)
        if isinstance(raw_base, str):
            candidate = raw_base.strip()
            if candidate and candidate.rstrip("/") != "https://kanban.example":
                origin = candidate

    if origin is None:
        return CSP_POLICY

    scheme, authority = _normalize_csp_authority(origin)
    connect_sources = ["'self'", f"wss://{authority}"]
    if scheme == "http":
        connect_sources.append(f"ws://{authority}")

    connect_directive = f"connect-src {' '.join(connect_sources)};"
    return CSP_POLICY.replace("connect-src 'self' wss:;", connect_directive, 1)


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


def _has_forwarded_https_proto(forwarded: str) -> bool:
    """Check RFC 7239 Forwarded header for proto=https."""
    for element in forwarded.split(","):
        for param in element.split(";"):
            key, sep, val = param.strip().partition("=")
            if sep and key.strip().lower() == "proto" and val.strip().strip('"').lower() == "https":
                return True
    return False


def _is_https_request(scope: Scope, headers: Headers) -> bool:
    """Determine whether request was received over HTTPS (direct or reverse proxy)."""
    if scope.get("scheme", "").lower() == "https":
        return True

    xf_proto = headers.get("x-forwarded-proto")
    if xf_proto and any(p.strip().lower() == "https" for p in xf_proto.split(",")):
        return True

    xf_scheme = headers.get("x-forwarded-scheme")
    if xf_scheme and any(s.strip().lower() == "https" for s in xf_scheme.split(",")):
        return True

    forwarded = headers.get("forwarded")
    return bool(forwarded and _has_forwarded_https_proto(forwarded))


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


def _get_raw_trusted_proxies() -> str:
    """Retrieve raw trusted proxies string from environment or application settings."""
    raw_env = os.environ.get("KB_TRUSTED_PROXIES") or os.environ.get("KANBAN_TRUSTED_PROXIES", "")
    if not raw_env.strip():
        try:
            raw_env = get_settings().trusted_proxies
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
            parsed_list.append(item)
            continue
        token = item.strip()
        if not token:
            continue
        try:
            parsed_list.append(ipaddress.ip_network(token, strict=False))
        except ValueError:
            continue
    return tuple(parsed_list)


def _is_trusted(
    ip: IPv4Address | IPv6Address,
    trusted_networks: Sequence[IPv4Network | IPv6Network],
) -> bool:
    """Determine whether an IP address falls within configured trusted proxy CIDRs."""
    return any(ip in net for net in trusted_networks)


def _format_ip(ip: IPv4Address | IPv6Address) -> str:
    """Format IP address normalizing IPv4-mapped IPv6 and bucketing IPv6 by /64."""
    if isinstance(ip, IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        network = IPv6Network(f"{ip}/64", strict=False)
        return f"{network.network_address}/64"
    return str(ip)


def _extract_direct_peer(scope: Mapping[str, Any]) -> IPv4Address | IPv6Address | str:
    """Extract and normalize the direct peer IP from the ASGI connection scope."""
    if hasattr(scope, "scope"):
        scope = scope.scope
    client_info = scope.get("client")
    direct_peer_str: str = ""
    if client_info and len(client_info) > 0 and client_info[0]:
        direct_peer_str = str(client_info[0]).strip().strip("[]")

    if not direct_peer_str:
        return ipaddress.ip_address("127.0.0.1")

    try:
        ip = ipaddress.ip_address(direct_peer_str)
    except ValueError:
        return direct_peer_str
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _extract_header_val(scope: Mapping[str, Any], header_name_bytes: bytes) -> str | None:
    """Extract decoded header string from ASGI headers if present."""
    headers: Sequence[tuple[bytes, bytes]] = scope.get("headers", ())
    for key, value in headers:
        if key.lower() == header_name_bytes:
            try:
                decoded = value.decode("utf-8").strip()
            except UnicodeDecodeError:
                return None
            return decoded or None
    return None


def _resolve_from_xff(
    xff_str: str,
    trusted_nets: Sequence[IPv4Network | IPv6Network],
    direct_ip: IPv4Address | IPv6Address,
) -> IPv4Address | IPv6Address:
    """Walk X-Forwarded-For entries right-to-left and return first untrusted address."""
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


def _resolve_from_real_ip(
    real_ip_str: str,
    direct_ip: IPv4Address | IPv6Address,
) -> IPv4Address | IPv6Address:
    """Parse X-Real-IP candidate returning normalized address or direct peer fallback."""
    candidate_str = real_ip_str.strip().strip("[]")
    try:
        candidate = ipaddress.ip_address(candidate_str)
    except ValueError:
        return direct_ip
    else:
        if isinstance(candidate, IPv6Address) and candidate.ipv4_mapped is not None:
            return candidate.ipv4_mapped
        return candidate


def resolve_client_ip(
    scope: Mapping[str, Any],
    trusted_proxies: Sequence[IPv4Network | IPv6Network | str] | str | None = None,
) -> str:
    """Resolve spoof-resistant client IP address from ASGI connection scope.

    Uses scope['client'][0] as the direct peer. X-Forwarded-For and X-Real-IP headers
    are inspected ONLY if the direct peer is inside trusted_proxies (or KB_TRUSTED_PROXIES /
    KANBAN_TRUSTED_PROXIES).
    Untrusted peers have their direct peer IP returned immediately, ignoring all spoofed headers.
    When the direct peer is trusted, X-Forwarded-For is traversed right-to-left. If absent,
    X-Real-IP is inspected. Malformed entries immediately fall back to the direct peer.
    IPv4-mapped IPv6 addresses are normalized to IPv4. IPv6 clients are bucketed by /64 prefix.
    """
    if hasattr(scope, "scope"):
        scope = scope.scope
    peer = _extract_direct_peer(scope)
    if isinstance(peer, str):
        return peer

    trusted_nets = _parse_trusted_networks(trusted_proxies)
    if not trusted_nets or not _is_trusted(peer, trusted_nets):
        return _format_ip(peer)

    # 1. Check X-Forwarded-For
    xff_str = _extract_header_val(scope, b"x-forwarded-for")
    if xff_str:
        candidate = _resolve_from_xff(xff_str, trusted_nets, peer)
        if candidate != peer or not _is_trusted(candidate, trusted_nets):
            return _format_ip(candidate)

    # 2. Fall back to X-Real-IP if X-Forwarded-For is absent
    x_real_ip = _extract_header_val(scope, b"x-real-ip")
    if x_real_ip:
        candidate = _resolve_from_real_ip(x_real_ip, peer)
        return _format_ip(candidate)

    return _format_ip(peer)


class SecurityHeadersMiddleware:
    """Pure ASGI middleware enforcing hardening headers and standalone Host rules."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        """Initialize middleware with inner ASGI application and settings."""
        self.app = app
        self.settings = settings
        self._default_csp_bytes = build_csp_policy(settings).encode("latin1")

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
        if _is_https_request(scope, headers):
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

        if await self._check_standalone_cleartext(scope, send, is_public_share=is_public_share):
            return

        qs = scope.get("query_string", b"").decode("latin1")
        is_oauth_popup = path.startswith("/oauth/authorize") or (
            path == "/login"
            and ("next=/oauth/" in qs or "next=%2Foauth%2F" in qs or "next=%2foauth%2f" in qs)
        )
        is_cross_origin_oauth = path.startswith(("/.well-known/", "/oauth/"))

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
                )
            raise

    def _inject_security_headers(
        self,
        existing_headers: list[tuple[bytes, bytes]],
        *,
        coop_unsafe_none: bool = False,
        corp_cross_origin: bool = False,
        add_oauth_cors: bool = False,
        is_public_share: bool = False,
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

        csp_val = custom_csp if custom_csp is not None else self._default_csp_bytes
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

        if self.settings.deployment_mode == "production":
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
