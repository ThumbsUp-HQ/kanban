# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Session token generation, HMAC cookie signing, and verification (KB-P2-02)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import os
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Final

from starlette.datastructures import Headers

from kanban.security.client_ip import (
    _extract_direct_peer,
    _get_raw_trusted_proxies,
    _is_trusted,
    _parse_trusted_networks,
)
from kanban.security.headers import (
    _extract_host,
    _extract_rightmost_forwarded_proto,
    _extract_rightmost_proto,
)
from kanban.security.keys import derive_subkey
from kanban.settings import get_settings

__all__ = [
    "FALLBACK_SESSION_COOKIE_NAME",
    "MAX_COOKIE_LEN",
    "SESSION_COOKIE_NAME",
    "TOKEN_BYTES_LEN",
    "allow_insecure_http_cookies",
    "attach_session_and_csrf_cookies",
    "build_clear_cookie_header",
    "build_clear_fallback_cookie_header",
    "build_set_cookie_header",
    "build_set_fallback_cookie_header",
    "encode_session_cookie",
    "extract_session_cookie",
    "generate_session_token",
    "hash_session_token",
    "is_plain_http",
    "is_trusted_proxy_peer",
    "parse_session_cookie",
    "resolve_configured_public_origin",
]

SESSION_COOKIE_NAME: Final[str] = "__Host-kb_session"
FALLBACK_SESSION_COOKIE_NAME: Final[str] = "kb_session"
MAX_COOKIE_LEN: Final[int] = 128
MIN_SIGNED_COOKIE_LEN: Final[int] = 80
TOKEN_BYTES_LEN: Final[int] = 32
SIG_BYTES_LEN: Final[int] = 32


def generate_session_token() -> bytes:
    """Generate 32 cryptographically random bytes for an opaque session token."""
    return secrets.token_bytes(TOKEN_BYTES_LEN)


def hash_session_token(token: bytes) -> bytes:
    """Compute SHA-256 digest of session token for safe persistence."""
    return hashlib.sha256(token).digest()


def encode_session_cookie(token: bytes, session_hmac_key: bytes) -> str:
    """Sign token with HMAC-SHA256 and return dot-delimited URL-safe base64 string."""
    if len(token) != TOKEN_BYTES_LEN:
        msg = f"Token must be {TOKEN_BYTES_LEN} bytes, got {len(token)}"
        raise ValueError(msg)

    # CASCADING CONTRACT [CRYP-03]: Frozen SESSION_HMAC_KEY HKDF purpose for session cookies.
    cookie_key = derive_subkey(session_hmac_key, "session/cookie")
    signature = hmac.new(cookie_key, token, hashlib.sha256).digest()

    b64_token = base64.urlsafe_b64encode(token).rstrip(b"=").decode("ascii")
    b64_sig = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
    return f"{b64_token}.{b64_sig}"


def parse_session_cookie(cookie_val: str, session_hmac_key: bytes) -> bytes | None:
    """Parse and verify signed session cookie without querying database.

    Enforces:
    1. Maximum length constraint (<= 128 chars).
    2. Dot-separated format (token.sig).
    3. Exact byte length requirements (32-byte token, 32-byte signature).
    4. Constant-time HMAC verification.
    """
    if not cookie_val or len(cookie_val) > MAX_COOKIE_LEN:
        return None

    parts = cookie_val.split(".")
    if len(parts) != 2:  # noqa: PLR2004
        return None

    b64_token, b64_sig = parts

    try:
        token_padding = "=" * (-len(b64_token) % 4)
        token = base64.urlsafe_b64decode(b64_token + token_padding)

        sig_padding = "=" * (-len(b64_sig) % 4)
        given_sig = base64.urlsafe_b64decode(b64_sig + sig_padding)
    except (ValueError, binascii.Error):
        return None

    if len(token) != TOKEN_BYTES_LEN or len(given_sig) != SIG_BYTES_LEN:
        return None

    # CASCADING CONTRACT [CRYP-03]: Frozen SESSION_HMAC_KEY HKDF purpose for session cookies.
    cookie_key = derive_subkey(session_hmac_key, "session/cookie")
    expected_sig = hmac.new(cookie_key, token, hashlib.sha256).digest()

    if not hmac.compare_digest(expected_sig, given_sig):
        return None

    return token


def _get_app_state(request: object | None) -> object | None:
    """Safely retrieve request.app.state without failing on Starlette scopes lacking 'app'."""
    if request is None:
        return None
    scope = getattr(request, "scope", None)
    app = scope.get("app") if isinstance(scope, Mapping) else getattr(request, "app", None)
    return getattr(app, "state", None) if app is not None else None


def _extract_state_origin(request: object | None) -> tuple[bool, str | None]:
    """Return (has_explicit_settings_scope, origin) from request.app.state."""
    state = _get_app_state(request)
    if state is None:
        return False, None

    state_origin = getattr(state, "public_origin", None)
    if isinstance(state_origin, str) and state_origin.strip():
        return True, state_origin.strip().rstrip("/")

    settings_obj = getattr(state, "settings", None)
    if settings_obj is not None:
        settings_origin = getattr(settings_obj, "public_origin", None)
        if isinstance(settings_origin, str):
            return True, settings_origin.strip().rstrip("/") or None
        if settings_origin is None:
            return True, None
    return False, None


def resolve_configured_public_origin(request: object | None = None) -> str | None:
    """Resolve explicitly configured public_origin from env, app state, or settings."""
    env_origin = (
        os.environ.get("KB_PUBLIC_ORIGIN", "").strip()
        or os.environ.get("KANBAN_PUBLIC_ORIGIN", "").strip()
    )
    if env_origin:
        return env_origin.rstrip("/")

    has_scoped_settings, scoped_origin = _extract_state_origin(request)
    if has_scoped_settings:
        return scoped_origin

    try:
        global_origin = get_settings().public_origin
    except (RuntimeError, ValueError):
        return None
    return global_origin.strip().rstrip("/") or None if isinstance(global_origin, str) else None


def _is_https_public_origin(request: object | None = None) -> bool:
    """Return True when configured public_origin mandates HTTPS."""
    origin = resolve_configured_public_origin(request)
    return bool(origin and origin.lower().startswith("https://"))


def _coerce_headers(headers_obj: object) -> Headers | None:
    """Convert a Starlette Headers or Mapping into Starlette Headers safely."""
    if isinstance(headers_obj, Headers):
        return headers_obj
    if hasattr(headers_obj, "getlist") and hasattr(headers_obj, "get"):
        return headers_obj  # type: ignore[return-value]
    if isinstance(headers_obj, Mapping):
        str_items = {
            str(k): str(v)
            for k, v in headers_obj.items()
            if isinstance(k, str) and isinstance(v, str)
        }
        return Headers(headers=str_items)
    return None


def is_trusted_proxy_peer(request: object) -> bool:
    """Return True only when request direct peer IP falls within configured trusted_proxies."""
    scope = getattr(request, "scope", None)
    if not isinstance(scope, Mapping):
        return False

    peer = _extract_direct_peer(scope)
    if isinstance(peer, str):
        return False

    state = _get_app_state(request)
    settings_obj = getattr(state, "settings", None) if state is not None else None
    if settings_obj is not None and isinstance(getattr(settings_obj, "trusted_proxies", None), str):
        raw_trusted = _get_raw_trusted_proxies(settings_loader=lambda: settings_obj)
    else:
        raw_trusted = _get_raw_trusted_proxies()

    trusted_nets = _parse_trusted_networks(raw_trusted)
    return bool(trusted_nets and _is_trusted(peer, trusted_nets))


def _extract_trusted_proxy_proto(request: object) -> str | None:
    """Extract rightmost wire-order forwarded proto only when direct peer is a trusted proxy."""
    if not is_trusted_proxy_peer(request):
        return None

    headers = _coerce_headers(getattr(request, "headers", None))
    if headers is None:
        return None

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

    if not proto_candidates:
        return None
    if all(proto in ("https", "wss") for proto in proto_candidates):
        return "https"
    if all(proto in ("http", "ws") for proto in proto_candidates):
        return "http"
    return "invalid"


def _get_direct_scheme(request: object) -> str:
    """Return normalized ASGI scope or URL scheme when present as a string."""
    scope = getattr(request, "scope", None)
    if isinstance(scope, Mapping):
        raw_scope_scheme = scope.get("scheme")
        if isinstance(raw_scope_scheme, str) and raw_scope_scheme.strip():
            return raw_scope_scheme.strip().lower()
    try:
        url = getattr(request, "url", None)
    except KeyError:
        scope_type = scope.get("type") if isinstance(scope, Mapping) else None
        if scope_type == "http":
            return "http"
        if scope_type == "websocket":
            return "ws"
        return ""
    raw_url_scheme = getattr(url, "scheme", None)
    if isinstance(raw_url_scheme, str) and raw_url_scheme.strip():
        return raw_url_scheme.strip().lower()
    return ""


_LOOPBACK_AND_TEST_COOKIE_HOSTS: Final[frozenset[str]] = frozenset(
    {"localhost", "127.0.0.1", "[::1]", "::1", "test", "testserver"}
)
_TRUTHY_COOKIE_OPT_IN: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_FALSY_COOKIE_OPT_OUT: Final[frozenset[str]] = frozenset({"0", "false", "no", "off"})


def _check_settings_cookie_flag(settings_obj: object | None) -> bool | None:
    """Inspect explicit allow_insecure_http_cookies flag on a Settings instance."""
    if settings_obj is None:
        return None
    flag = getattr(settings_obj, "allow_insecure_http_cookies", None)
    if flag is True:
        return True
    fields_set: object = getattr(settings_obj, "model_fields_set", ())
    if isinstance(fields_set, (set, frozenset, tuple, list)) and (
        "allow_insecure_http_cookies" in fields_set and flag is False
    ):
        return False
    return None


def _resolve_insecure_cookie_opt_in(request: object | None) -> bool | None:
    """Return explicit True/False opt-in/out for non-Secure HTTP cookies, or None if unset."""
    for env_key in ("KB_ALLOW_INSECURE_HTTP_COOKIES", "KANBAN_ALLOW_INSECURE_HTTP_COOKIES"):
        raw_env = os.environ.get(env_key)
        if raw_env is not None and raw_env.strip():
            norm = raw_env.strip().lower()
            if norm in _TRUTHY_COOKIE_OPT_IN:
                return True
            if norm in _FALSY_COOKIE_OPT_OUT:
                return False
            return False

    state = _get_app_state(request)
    return _check_settings_cookie_flag(
        getattr(state, "settings", None) if state is not None else None
    )


def _is_loopback_or_testclient_peer(request: object) -> bool:
    """Return True only when ASGI scope carries an explicit loopback IP or 'testclient' peer."""
    scope = getattr(request, "scope", None)
    if not isinstance(scope, Mapping):
        return False
    client = scope.get("client")
    if not isinstance(client, (tuple, list)) or not client:
        return False
    peer_host = str(client[0]).strip()
    if not peer_host:
        return False
    if peer_host == "testclient":
        return True
    try:
        return ipaddress.ip_address(peer_host.strip("[]")).is_loopback
    except ValueError:
        return False


def _is_verified_loopback_or_test_request(request: object) -> bool:
    """Return True only when explicit peer IP and Host belong to local loopback or ASGI test."""
    if not _is_loopback_or_testclient_peer(request):
        return False

    headers = _coerce_headers(getattr(request, "headers", None))
    raw_host = headers.get("host") if headers is not None else None
    if raw_host is not None and raw_host.strip():
        return _extract_host(raw_host) in _LOOPBACK_AND_TEST_COOKIE_HOSTS

    url = None
    try:
        url = getattr(request, "url", None)
    except KeyError:
        url = None
    url_host = getattr(url, "hostname", None) if url is not None else None
    if isinstance(url_host, str) and url_host.strip():
        return url_host.strip().lower() in _LOOPBACK_AND_TEST_COOKIE_HOSTS
    return False


def _resolve_deployment_mode(request: object | None) -> str | None:
    """Resolve effective deployment_mode from env or request.app.state.settings."""
    for env_key in ("KB_DEPLOYMENT_MODE", "KANBAN_DEPLOYMENT_MODE"):
        raw_mode = os.environ.get(env_key)
        if raw_mode is not None and raw_mode.strip():
            return raw_mode.strip().lower()
    state = _get_app_state(request)
    settings_obj = getattr(state, "settings", None) if state is not None else None
    raw_settings_mode = getattr(settings_obj, "deployment_mode", None)
    if isinstance(raw_settings_mode, str) and raw_settings_mode.strip():
        return raw_settings_mode.strip().lower()
    return None


def allow_insecure_http_cookies(request: object | None = None) -> bool:
    """Return True only when non-Secure fallback cookies are opted in or standalone loopback.

    Fails closed by default whenever request is None, HTTPS is active (direct, trusted proxy,
    or configured https:// public_origin), deployment_mode is 'production' without explicit
    KB_ALLOW_INSECURE_HTTP_COOKIES=1 opt-in (even on loopback), or the request arrives on a
    non-loopback host/peer without explicit opt-in.
    """
    if request is None:
        opt_in = _resolve_insecure_cookie_opt_in(None)
        return bool(opt_in is True and not _is_https_public_origin(None))
    if not is_plain_http(request):
        return False
    opt_in = _resolve_insecure_cookie_opt_in(request)
    if opt_in is True:
        return True
    if opt_in is False:
        return False
    if _resolve_deployment_mode(request) == "production":
        return False
    return _is_verified_loopback_or_test_request(request)


def _allow_fallback_cookie(request: object | None) -> bool:
    """Return True only when request/config permits non-Host kb_session fallback."""
    return allow_insecure_http_cookies(request)


def extract_session_cookie(
    cookie_header: str | None,
    request: object | None = None,
) -> str | None:
    """Extract single __Host-kb_session cookie from raw Cookie header string.

    Enforces:
    - Rejects duplicate __Host-kb_session cookies (ambiguity defense)
    - Rejects non-Host fallback kb_session over HTTPS (direct scheme, trusted proxy,
      or configured public_origin=https://...) to block subdomain cookie-tossing/fixation
    - Permits signed kb_session fallback only on verified plain-HTTP local/dev/test flows
    """
    if not cookie_header:
        return None

    found_values: list[str] = []
    fallback_values: list[str] = []
    # Split on semicolon to get individual cookie declarations
    for item in cookie_header.split(";"):
        stripped = item.strip()
        if "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        key = key.strip()
        clean_val = val.strip()
        if key == SESSION_COOKIE_NAME:
            found_values.append(clean_val)
        elif key == FALLBACK_SESSION_COOKIE_NAME:
            fallback_values.append(clean_val)

    # Ambiguity check: duplicate __Host-kb_session cookies must fail closed
    if len(found_values) == 1:
        return found_values[0]
    if len(found_values) > 1 or len(fallback_values) != 1:
        return None

    candidate = fallback_values[0]
    if (
        "." in candidate
        and MIN_SIGNED_COOKIE_LEN <= len(candidate) <= MAX_COOKIE_LEN
        and _allow_fallback_cookie(request)
    ):
        return candidate

    return None


def build_set_cookie_header(
    cookie_val: str,
    expires_at: datetime | None = None,
    *,
    max_age: int | None = None,
    persistent: bool = True,
) -> str:
    """Format Set-Cookie header for __Host-kb_session."""
    parts = [
        f"{SESSION_COOKIE_NAME}={cookie_val}",
        "Path=/",
        "HttpOnly",
        "Secure",
        "SameSite=Lax",
    ]
    if persistent:
        if expires_at is not None:
            utc_dt = expires_at.astimezone(UTC)
            expires_str = utc_dt.strftime("%a, %d %b %Y %H:%M:%S GMT")
            parts.append(f"Expires={expires_str}")
            if max_age is None:
                calc_max_age = max(0, int((utc_dt - datetime.now(UTC)).total_seconds()))
                parts.append(f"Max-Age={calc_max_age}")
            else:
                parts.append(f"Max-Age={max_age}")
        elif max_age is not None:
            parts.append(f"Max-Age={max_age}")
            from datetime import timedelta  # noqa: PLC0415

            utc_dt = datetime.now(UTC) + timedelta(seconds=max_age)
            expires_str = utc_dt.strftime("%a, %d %b %Y %H:%M:%S GMT")
            parts.append(f"Expires={expires_str}")

    return "; ".join(parts)


def build_set_fallback_cookie_header(
    cookie_val: str,
    expires_at: datetime | None = None,
    *,
    max_age: int | None = None,
    persistent: bool = True,
) -> str:
    """Format Set-Cookie header for non-Host kb_session over plain HTTP local dev."""
    parts = [
        f"{FALLBACK_SESSION_COOKIE_NAME}={cookie_val}",
        "Path=/",
        "HttpOnly",
        "SameSite=Lax",
    ]
    if persistent:
        if expires_at is not None:
            utc_dt = expires_at.astimezone(UTC)
            expires_str = utc_dt.strftime("%a, %d %b %Y %H:%M:%S GMT")
            parts.append(f"Expires={expires_str}")
            if max_age is None:
                calc_max_age = max(0, int((utc_dt - datetime.now(UTC)).total_seconds()))
                parts.append(f"Max-Age={calc_max_age}")
            else:
                parts.append(f"Max-Age={max_age}")
        elif max_age is not None:
            parts.append(f"Max-Age={max_age}")
            from datetime import timedelta  # noqa: PLC0415

            utc_dt = datetime.now(UTC) + timedelta(seconds=max_age)
            expires_str = utc_dt.strftime("%a, %d %b %Y %H:%M:%S GMT")
            parts.append(f"Expires={expires_str}")

    return "; ".join(parts)


def is_plain_http(request: object | None) -> bool:
    """Detect whether request is genuinely plain HTTP, gating forwarding headers on trusted proxies.

    Returns False whenever configured public_origin uses https://, direct scheme is https/wss,
    or a verified trusted proxy indicates HTTPS (or ambiguous/invalid proto). Untrusted peers'
    X-Forwarded-Proto / Forwarded headers are unconditionally ignored.
    """
    if request is None:
        return False
    if _is_https_public_origin(request):
        return False

    direct_scheme = _get_direct_scheme(request)
    if direct_scheme in ("https", "wss"):
        return False

    trusted_proto = _extract_trusted_proxy_proto(request)
    if trusted_proto is not None:
        return trusted_proto == "http"

    return direct_scheme in ("http", "ws")


def attach_session_and_csrf_cookies(
    response: object,
    request: object | None,
    issued: object,
    csrf_token: str | None = None,
    *,
    persistent: bool | None = None,
) -> None:
    """Unified helper to attach __Host- and fallback session & CSRF cookies to responses."""
    from kanban.auth.sessions.csrf import (  # noqa: PLC0415
        build_set_csrf_cookie_header,
        build_set_fallback_csrf_cookie_header,
    )

    is_persist = persistent if persistent is not None else getattr(issued, "is_persistent", True)
    cookie_val = getattr(issued, "cookie_val", str(issued))
    token_csrf = csrf_token or getattr(issued, "csrf_token", None)
    expires_at = getattr(issued, "absolute_expires_at", None) if is_persist else None

    sess_hdr = build_set_cookie_header(cookie_val, expires_at=expires_at, persistent=is_persist)

    def _add(hdr: str) -> None:
        if hasattr(response, "raw_headers"):
            response.raw_headers.append((b"set-cookie", hdr.encode("latin-1")))
        elif hasattr(response, "headers"):
            response.headers.append("Set-Cookie", hdr)

    _add(sess_hdr)
    if token_csrf:
        _add(build_set_csrf_cookie_header(token_csrf))

    if allow_insecure_http_cookies(request):
        fb_sess_hdr = build_set_fallback_cookie_header(
            cookie_val, expires_at=expires_at, persistent=is_persist
        )
        _add(fb_sess_hdr)
        if token_csrf:
            _add(build_set_fallback_csrf_cookie_header(token_csrf))


def build_clear_cookie_header() -> str:
    """Format Set-Cookie header to clear __Host-kb_session."""
    return f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0"


def build_clear_fallback_cookie_header() -> str:
    """Format Set-Cookie header to clear non-Host kb_session."""
    return f"{FALLBACK_SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
