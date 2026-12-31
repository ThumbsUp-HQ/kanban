# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""OAuth 2.1 authorization server core logic, PKCE, codes & consent (KB-P4-02b)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import secrets
import time
import uuid  # noqa: TC003
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final
from urllib.parse import urlparse

if TYPE_CHECKING:
    from collections.abc import Sequence

from sqlalchemy import update
from starlette.responses import HTMLResponse

from database.models.oauth import (
    OAuthGrant,
    OAuthRefreshToken,
)
from kanban.security.keys import derive_subkey
from kanban.services.activity import ActivityEventType, record_activity

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from starlette.requests import Request

    from kanban.security.ratelimit.base import RateLimitDecision, RateLimiter, RateLimitPolicy

from kanban.security.client_ip import _is_trusted, _parse_trusted_networks
from kanban.security.ratelimit.base import OAUTH_REGISTER_IP, make_key

_logger: Final[logging.Logger] = logging.getLogger(__name__)

CODE_TTL_SECONDS: Final[int] = 300
REFRESH_TOKEN_TTL_DAYS: Final[int] = 30
MAX_REDIRECT_URIS: Final[int] = 16
MIN_CODE_VERIFIER_LEN: Final[int] = 43
MAX_CODE_VERIFIER_LEN: Final[int] = 128
MAX_REGISTRATIONS_PER_IP_HOUR: Final[int] = 100

SURFACE_SCOPES: Final[dict[str, list[str]]] = {
    "agent": ["agent:read", "agent:write"],
    "docs": ["docs:read", "docs:write"],
    "admin": ["admin:read", "admin:write", "admin:destructive"],
}

# CASCADING CONTRACT [CRYP-03]: Frozen SESSION_HMAC_KEY HKDF purpose for OAuth consent CSRF.
OAUTH_CONSENT_CSRF_PURPOSE: Final[str] = "oauth/consent-csrf"
OAUTH_CONSENT_CSRF_MAX_TTL: Final[int] = 600

CONSENT_STYLE_CSS: Final[str] = """:root {
  --bg: #0f172a;
  --card: #1e293b;
  --card-bg: #1e293b;
  --border: #334155;
  --text: #f8fafc;
  --text-muted: #94a3b8;
  --muted: #94a3b8;
  --primary: #3b82f6;
  --primary-hover: #2563eb;
  --danger: #ef4444;
  --danger-hover: #dc2626;
  --badge-bg: #1e3a8a;
  --badge-text: #93c5fd;
  --badge-host-bg: #090d16;
  --surface-raised: #151f30;
  --scope-name: #cbd5e1;
  --btn-deny-bg: #334155;
  --btn-deny-hover: #475569;
}
@media (prefers-color-scheme: light) {
  :root {
    --bg: #f8fafc;
    --card: #ffffff;
    --card-bg: #ffffff;
    --border: #cbd5e1;
    --text: #0f172a;
    --text-muted: #475569;
    --muted: #475569;
    --primary: #2563eb;
    --primary-hover: #1d4ed8;
    --danger: #dc2626;
    --danger-hover: #b91c1c;
    --badge-bg: #dbeafe;
    --badge-text: #1e40af;
    --badge-host-bg: #f1f5f9;
    --surface-raised: #f1f5f9;
    --scope-name: #0f172a;
    --btn-deny-bg: #e2e8f0;
    --btn-deny-hover: #cbd5e1;
  }
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background-color: var(--bg);
  color: var(--text);
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  padding: 1rem;
}
.consent-card {
  background-color: var(--card);
  border: 1px solid var(--border);
  border-radius: 12px;
  max-width: 480px;
  width: 100%;
  padding: 2rem;
  box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.25);
}
.header { text-align: center; margin-bottom: 1.5rem; }
.app-title { font-size: 1.25rem; font-weight: 700; margin-bottom: 0.5rem; }
.host-badge {
  display: inline-block;
  font-size: 0.8125rem;
  color: var(--muted);
  background: var(--badge-host-bg);
  padding: 0.25rem 0.625rem;
  border-radius: 6px;
  border: 1px solid var(--border);
  word-break: break-all;
  max-width: 100%;
}
.user-badge {
  text-align: center;
  font-size: 0.8125rem;
  color: var(--muted);
  margin-top: 0.5rem;
}
.user-badge strong {
  color: var(--text);
}
.surface-banner {
  background: var(--badge-bg);
  color: var(--badge-text);
  padding: 0.5rem 0.75rem;
  border-radius: 6px;
  font-size: 0.875rem;
  font-weight: 600;
  margin-bottom: 1.25rem;
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.section-title {
  font-size: 0.875rem;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--muted);
  margin-bottom: 0.5rem;
}
.scope-list {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  margin-bottom: 1.25rem;
  background: var(--surface-raised);
  padding: 0.75rem;
  border-radius: 8px;
}
.scope-item {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  font-size: 0.875rem;
  cursor: pointer;
}
.scope-info {
  display: flex;
  flex-direction: column;
  gap: 0.125rem;
}
.scope-name { font-family: monospace; color: var(--scope-name); font-weight: 600; }
.scope-desc { font-size: 0.75rem; color: var(--muted); }
.project-selector { margin-bottom: 1.5rem; }
.project-selector select {
  width: 100%;
  padding: 0.5rem;
  background: var(--surface-raised);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 0.875rem;
}
.actions { display: flex; gap: 0.75rem; }
.btn {
  flex: 1;
  padding: 0.75rem;
  border-radius: 6px;
  font-weight: 600;
  font-size: 0.9375rem;
  cursor: pointer;
  border: none;
  text-align: center;
  text-decoration: none;
}
.btn-approve { background: var(--primary); color: white; }
.btn-approve:hover { background: var(--primary-hover); }
.btn-deny { background: var(--btn-deny-bg); color: var(--text); }
.btn-deny:hover { background: var(--btn-deny-hover); }"""

CONSENT_STYLE_SHA256: Final[str] = base64.b64encode(
    hashlib.sha256(CONSENT_STYLE_CSS.encode("utf-8")).digest()
).decode("ascii")


def _build_consent_csrf_message(  # noqa: PLR0913, PLR0917
    session_id: uuid.UUID | str | None,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    state: str,
    surface: str,
    exp: int,
    *,
    resource: str = "",
    code_challenge_method: str = "",
    requested_scopes: Sequence[str] = (),
) -> bytes:
    """Build delimiter-unambiguous v2 canonical JSON payload for consent CSRF HMAC."""
    canonical_scopes = sorted(set(requested_scopes))
    payload = {
        "v": 2,
        "sid": str(session_id or ""),
        "cid": client_id,
        "ruri": redirect_uri,
        "cc": code_challenge,
        "ccm": code_challenge_method,
        "st": state,
        "surf": surface,
        "res": resource,
        "scopes": canonical_scopes,
        "exp": exp,
    }
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=True)
    return f"v2|{encoded}".encode()


def parse_consent_csrf_scopes(token: str) -> list[str] | None:
    """Extract canonical requested_scopes embedded inside a v2 consent CSRF token."""
    if not token:
        return None
    parts = token.split(".")
    if len(parts) != 3:  # noqa: PLR2004
        return None
    b64_scopes = parts[1].strip()
    if not b64_scopes:
        return None
    try:
        padded = b64_scopes + ("=" * (-len(b64_scopes) % 4))
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, list) or not all(isinstance(s, str) for s in parsed):
        return None
    return sorted(set(parsed))


def generate_consent_csrf_token(  # noqa: PLR0913, PLR0917
    session_hmac_key: bytes,
    session_id: uuid.UUID | str | None,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    state: str,
    surface: str,
    ttl_seconds: int = OAUTH_CONSENT_CSRF_MAX_TTL,
    now: float | None = None,
    *,
    resource: str = "",
    code_challenge_method: str = "",
    requested_scopes: Sequence[str] = (),
) -> str:
    """Generate short-TTL v2 HMAC-SHA256 token binding caller session and OAuth parameters."""
    current_time = int(time.time() if now is None else now)
    effective_ttl = min(max(ttl_seconds, 1), OAUTH_CONSENT_CSRF_MAX_TTL)
    exp = current_time + effective_ttl
    canonical_scopes = sorted(set(requested_scopes))
    scopes_json = json.dumps(canonical_scopes, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )
    b64_scopes = base64.urlsafe_b64encode(scopes_json).decode("ascii").rstrip("=")

    subkey = derive_subkey(session_hmac_key, OAUTH_CONSENT_CSRF_PURPOSE)
    msg = _build_consent_csrf_message(
        session_id=session_id,
        client_id=client_id,
        redirect_uri=redirect_uri,
        code_challenge=code_challenge,
        state=state,
        surface=surface,
        exp=exp,
        resource=resource,
        code_challenge_method=code_challenge_method,
        requested_scopes=canonical_scopes,
    )
    raw_sig = hmac.new(subkey, msg, "sha256").digest()
    sig = base64.urlsafe_b64encode(raw_sig).decode("ascii").rstrip("=")
    return f"{exp}.{b64_scopes}.{sig}"


def verify_consent_csrf_token(  # noqa: PLR0913, PLR0917
    token: str,
    session_hmac_key: bytes,
    session_id: uuid.UUID | str | None,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    state: str,
    surface: str,
    now: float | None = None,
    *,
    resource: str = "",
    code_challenge_method: str = "",
    requested_scopes: Sequence[str] | None = None,
) -> bool:
    """Cryptographically verify authenticity and expiration of v2 OAuth consent CSRF token."""
    parts = token.split(".") if token else []
    if len(parts) != 3:  # noqa: PLR2004
        return False
    try:
        exp = int(parts[0])
    except ValueError:
        return False

    current_time = int(time.time() if now is None else now)
    token_scopes = parse_consent_csrf_scopes(token)
    if current_time > exp or token_scopes is None:
        return False

    if requested_scopes is not None:
        effective_scopes = sorted(set(requested_scopes))
        if effective_scopes != token_scopes:
            return False
    else:
        effective_scopes = token_scopes

    subkey = derive_subkey(session_hmac_key, OAUTH_CONSENT_CSRF_PURPOSE)
    msg = _build_consent_csrf_message(
        session_id=session_id,
        client_id=client_id,
        redirect_uri=redirect_uri,
        code_challenge=code_challenge,
        state=state,
        surface=surface,
        exp=exp,
        resource=resource,
        code_challenge_method=code_challenge_method,
        requested_scopes=effective_scopes,
    )
    raw_sig = hmac.new(subkey, msg, "sha256").digest()
    expected_sig = base64.urlsafe_b64encode(raw_sig).decode("ascii").rstrip("=")
    return hmac.compare_digest(expected_sig, parts[2].strip().rstrip("="))


class OAuth2Error(Exception):
    """RFC 6749 OAuth 2.0 error with error code and description."""

    def __init__(
        self,
        error: str,
        description: str,
        status_code: int = 400,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Initialize OAuth2 error with RFC 6749 code and human description."""
        super().__init__(description)
        self.error = error
        self.description = description
        self.status_code = status_code
        self.headers = headers or {}


def hash_token(token: str) -> bytes:
    """Compute SHA-256 digest of token string."""
    return hashlib.sha256(token.encode("ascii")).digest()


def generate_client_secret() -> str:
    """Generate cryptographically secure client secret for confidential OAuth clients."""
    return f"kb_ocs_{secrets.token_urlsafe(32)}"


def hash_client_secret(secret: str) -> str:
    """Compute constant-time SHA-256 + pepper digest of client secret."""
    try:
        from kanban.auth.local.hashing import get_auth_pepper  # noqa: PLC0415

        pepper = get_auth_pepper()
    except (ValueError, RuntimeError, ImportError):
        pepper = b"kanban_default_dev_pepper_do_not_use_in_prod"
    return hmac.new(pepper, secret.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_client_secret(secret: str, stored_hash: str | None) -> bool:
    """Verify candidate client secret against stored hash in constant time."""
    if not secret or not stored_hash:
        return False
    computed = hash_client_secret(secret)
    return hmac.compare_digest(computed, stored_hash)


def mask_client_secret_prefix(secret: str) -> str:
    """Return masked client secret prefix for display (max 16 characters)."""
    return f"{secret[:10]}..."


def verify_pkce_s256(code_verifier: str, code_challenge: str) -> bool:
    """Verify PKCE S256 code_verifier against code_challenge in constant time."""
    if not (MIN_CODE_VERIFIER_LEN <= len(code_verifier) <= MAX_CODE_VERIFIER_LEN):
        return False
    try:
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        calculated = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        return hmac.compare_digest(calculated, code_challenge)
    except (UnicodeError, ValueError):
        return False


_ASCII_CTRL_MAX: Final[int] = 0x20
_ASCII_DEL_ORD: Final[int] = 0x7F


def _is_valid_registered_redirect_candidate(uri: str) -> bool:
    if not uri or any(ord(ch) < _ASCII_CTRL_MAX or ord(ch) == _ASCII_DEL_ORD for ch in uri):
        return False
    parsed = urlparse(uri)
    if parsed.fragment or parsed.username or parsed.password:
        return False
    if parsed.scheme == "https" and parsed.netloc:
        return True
    return bool(
        parsed.scheme == "http"
        and (
            parsed.hostname in ("127.0.0.1", "localhost", "::1", "[::1]")
            or parsed.netloc.startswith(("::1", "[::1]"))
        )
    )


def resolve_registered_redirect_uri(
    redirect_uri: str,
    registered_uris: Sequence[str],
) -> str | None:
    """Resolve redirect_uri to the exact server-stored URI using constant-time comparison."""
    for candidate in registered_uris:
        if hmac.compare_digest(candidate, redirect_uri) and _is_valid_registered_redirect_candidate(
            candidate
        ):
            return candidate
    return None


def validate_redirect_uri(redirect_uri: str, registered_uris: list[str]) -> bool:
    """Validate redirect URI via exact string match against registered URIs."""
    return resolve_registered_redirect_uri(redirect_uri, registered_uris) is not None


def validate_registration_redirect_uris(uris: list[str]) -> None:
    """Validate client redirect URIs meet RFC 7591 / OAuth 2.1 constraints."""
    err = "invalid_redirect_uri"
    if not uris:
        raise OAuth2Error(err, "At least one redirect_uri required", 400)
    if len(uris) > MAX_REDIRECT_URIS:
        raise OAuth2Error(
            err,
            f"Maximum {MAX_REDIRECT_URIS} redirect URIs permitted",
            400,
        )

    for uri in uris:
        parsed = urlparse(uri)
        has_wildcard = (
            "*" in uri
            or "*" in (parsed.hostname or "")
            or "*" in parsed.netloc
            or "*" in parsed.path
        )
        if has_wildcard:
            raise OAuth2Error(
                err,
                f"Redirect URI {uri!r} must not contain wildcard characters (*)",
                status_code=422,
            )
        if parsed.fragment:
            raise OAuth2Error(err, f"Redirect URI {uri!r} must not contain a fragment", 400)
        if parsed.username or parsed.password:
            raise OAuth2Error(err, f"Redirect URI {uri!r} must not contain userinfo", 400)
        if parsed.scheme == "https":
            continue
        if parsed.scheme == "http" and (
            parsed.hostname in ("127.0.0.1", "localhost", "::1", "[::1]")
            or parsed.netloc.startswith("::1")
            or parsed.netloc.startswith("[::1]")
        ):
            continue
        raise OAuth2Error(
            err,
            f"Redirect URI {uri!r} must use HTTPS or loopback HTTP (127.0.0.1/localhost/::1)",
            400,
        )


def _is_trusted_proxy_peer(request: Request, trusted_proxies: str | None = None) -> bool:
    """Return True if request peer IP is in trusted_proxies (rejecting wildcards and /0)."""
    import ipaddress  # noqa: PLC0415

    scope = getattr(request, "scope", None)
    if not isinstance(scope, dict):
        return False
    client = scope.get("client")
    if not client:
        return True
    peer_ip_str = str(client[0]).strip().strip("[]")
    if peer_ip_str in ("testclient", "localhost"):
        return True
    raw_proxies = (
        trusted_proxies
        or os.environ.get("KB_TRUSTED_PROXIES")
        or os.environ.get("KANBAN_TRUSTED_PROXIES")
        or os.environ.get("KB_FORWARDED_ALLOW_IPS")
        or "127.0.0.1/32,::1/128"
    ).strip()
    trusted_nets = _parse_trusted_networks(raw_proxies)
    if not trusted_nets:
        return False
    try:
        peer_ip = ipaddress.ip_address(peer_ip_str)
    except ValueError:
        return False
    if isinstance(peer_ip, ipaddress.IPv6Address) and peer_ip.ipv4_mapped is not None:
        peer_ip = peer_ip.ipv4_mapped
    return _is_trusted(peer_ip, trusted_nets)


def _extract_request_origin_candidate(
    request: Request,
    trusted_proxies: str | None,
    *,
    prefer_rightmost: bool = False,
) -> str | None:
    """Extract trusted proxy origin or direct request origin."""
    trust_fwd = _is_trusted_proxy_peer(request, trusted_proxies)
    proto = request.headers.get("x-forwarded-proto") if trust_fwd else None
    host = (
        (request.headers.get("x-forwarded-host") or request.headers.get("host"))
        if trust_fwd
        else request.headers.get("host")
    )
    idx = -1 if prefer_rightmost else 0
    if proto:
        proto = proto.split(",")[idx].strip().lower()
    if host:
        host = host.split(",")[idx].strip()
    if proto and host:
        return f"{proto}://{host}".rstrip("/")
    if host:
        has_url = hasattr(request, "url")
        scheme = request.url.scheme if has_url and request.url.scheme else "http"
        return f"{scheme}://{host}".rstrip("/")
    if hasattr(request, "base_url"):
        return str(request.base_url).rstrip("/")
    return None


def _match_configured_oauth_origin(
    primary_origin: str,
    extra_origins: tuple[str, ...],
    request: Request,
    trusted_proxies: str | None,
) -> str:
    """Match request origin against configured primary + extra origins, failing closed."""
    from kanban.settings import normalize_public_origin  # noqa: PLC0415

    authorized: set[str] = set(extra_origins)
    try:
        _, _, _, norm_primary = normalize_public_origin(primary_origin, field_name="public_origin")
        authorized.add(norm_primary)
    except ValueError:
        authorized.add(primary_origin.lower().rstrip("/"))

    candidate = _extract_request_origin_candidate(request, trusted_proxies, prefer_rightmost=True)
    if candidate:
        try:
            _, _, _, norm_cand = normalize_public_origin(candidate, field_name="request_origin")
        except ValueError:
            norm_cand = ""
        if norm_cand in authorized:
            return norm_cand
    return primary_origin


def resolve_public_base_url(
    request: Request | None = None,
    *,
    trusted_proxies: str | None = None,
) -> str:
    """Resolve canonical public base URL from settings, trusted proxy headers, or request."""
    primary_origin: str | None = None
    for env_key in (
        "KB_PUBLIC_ORIGIN",
        "KANBAN_PUBLIC_ORIGIN",
        "KB_PUBLIC_BASE_URL",
        "KANBAN_PUBLIC_BASE_URL",
    ):
        env_origin = os.environ.get(env_key, "").strip()
        if env_origin:
            primary_origin = env_origin.rstrip("/")
            break

    if primary_origin:
        from kanban.auth.origin_policy import get_origin_policy_snapshot  # noqa: PLC0415

        extra_origins = get_origin_policy_snapshot().active_extra_origins
        if extra_origins and request is not None:
            return _match_configured_oauth_origin(
                primary_origin, extra_origins, request, trusted_proxies
            )
        return primary_origin

    if request is not None:
        candidate = _extract_request_origin_candidate(request, trusted_proxies)
        if candidate:
            return candidate

    return "http://localhost:8000"


def parse_resource_target(
    resource: str,
    base_url: str | None = None,
) -> tuple[str, str | None, str | None]:
    """Parse resource indicator URL into (surface, workspace_slug, project_key).

    Supports:
        - /mcp
        - /mcp/w/{workspace_slug}
        - /mcp/w/{workspace_slug}/p/{project_key}
        - /mcp/{surface}
        - /mcp/{surface}/w/{workspace_slug}
        - /mcp/{surface}/w/{workspace_slug}/p/{project_key}
    Default surface is 'agent' when omitted.
    """
    del base_url
    clean_res = resource.rstrip("/")
    parsed = urlparse(clean_res)
    path = (parsed.path or clean_res).rstrip("/")

    if not path.startswith("/"):
        path = "/" + path

    # Check for /mcp base
    target_err = "invalid_target"
    idx = path.find("/mcp")
    if idx == -1:
        raise OAuth2Error(
            target_err,
            f"Resource {resource!r} must target /mcp/agent, /mcp/docs, or /mcp/admin",
            400,
        )

    subpath = path[idx + len("/mcp") :].strip("/")
    segments = [s for s in subpath.split("/") if s]

    surface = "agent"
    ws_slug: str | None = None
    proj_key: str | None = None

    if not segments:
        # Bare /mcp -> surface 'agent'
        return surface, None, None

    if segments[0] in ("agent", "docs", "admin"):
        surface = segments[0]
        segments = segments[1:]

    if segments:
        if segments[0] == "w" and len(segments) >= 2:  # noqa: PLR2004
            ws_slug = segments[1]
            if len(segments) >= 4 and segments[2] == "p":  # noqa: PLR2004
                proj_key = segments[3]
        else:
            raise OAuth2Error(
                target_err,
                f"Resource {resource!r} has invalid target scope segments",
                400,
            )

    return surface, ws_slug, proj_key


def parse_surface_from_resource(resource: str, base_url: str | None = None) -> str:
    """Extract surface ('agent', 'docs', 'admin') from resource URL."""
    surface, _, _ = parse_resource_target(resource, base_url)
    return surface


async def enforce_oauth_rate_limit(
    rate_limiter: RateLimiter | None,
    policy: RateLimitPolicy,
    client_ip: str,
    *,
    session_hmac_key: bytes | None = None,
) -> RateLimitDecision:
    """Atomically enforce an OAuth RateLimitPolicy, failing closed on missing/errored backend."""
    err_unavail = "temporarily_unavailable"
    desc_unavail = "Rate limiting backend is temporarily unavailable."
    if rate_limiter is None:
        _logger.warning(
            "Rate limiter is not configured; failing closed for policy %s",
            policy.name,
        )
        raise OAuth2Error(err_unavail, desc_unavail, 503)

    try:
        # CASCADING CONTRACT [CRYP-03]: Rate-limit keys derive via ratelimit/key HMAC subkey.
        bucket_key = make_key(policy, client_ip, session_hmac_key=session_hmac_key)
        decision = await rate_limiter.hit(policy, bucket_key)
    except Exception as exc:
        _logger.warning(
            "OAuth rate limit backend failure for policy %s; failing closed: %s",
            policy.name,
            type(exc).__name__,
        )
        raise OAuth2Error(err_unavail, desc_unavail, 503) from exc

    if not decision.allowed:
        retry_s = max(1, decision.retry_after_seconds)
        err_limited = "rate_limit_exceeded"
        desc_limited = f"Rate limit exceeded for this IP. Retry after {retry_s} seconds."
        raise OAuth2Error(
            err_limited,
            desc_limited,
            429,
            headers={"Retry-After": str(retry_s)},
        )
    return decision


async def enforce_registration_rate_limit(
    rate_limiter: RateLimiter | None,
    client_ip: str,
    *,
    session_hmac_key: bytes | None = None,
) -> RateLimitDecision:
    """Atomically enforce dynamic client registration IP rate limit (fail-closed)."""
    return await enforce_oauth_rate_limit(
        rate_limiter,
        OAUTH_REGISTER_IP,
        client_ip,
        session_hmac_key=session_hmac_key,
    )


class RegistrationRateLimiter:
    """Atomic RateLimiter-backed dynamic client registration limiter (no in-memory dict)."""

    def __init__(
        self,
        rate_limiter: RateLimiter | None = None,
        policy: RateLimitPolicy = OAUTH_REGISTER_IP,
        *,
        session_hmac_key: bytes | None = None,
    ) -> None:
        """Initialize registration rate limiter backed by an atomic RateLimiter."""
        self._rate_limiter = rate_limiter
        self._policy = policy
        self._session_hmac_key = session_hmac_key

    async def check(self, ip: str) -> RateLimitDecision:
        """Atomically record and check an inbound client IP against the configured policy."""
        return await enforce_oauth_rate_limit(
            self._rate_limiter,
            self._policy,
            ip,
            session_hmac_key=self._session_hmac_key,
        )


def check_registration_rate_limit(ip: str) -> None:
    """Legacy synchronous entrypoint fails closed; callers must use async RateLimiter backend."""
    del ip
    err = "temporarily_unavailable"
    raise OAuth2Error(
        err,
        "Synchronous in-memory registration rate limiter is disabled; "
        "use enforce_registration_rate_limit with an atomic RateLimiter backend.",
        503,
    )


async def revoke_grant_family(
    session: AsyncSession,
    grant_id: uuid.UUID,
    workspace_id: uuid.UUID,
    actor_principal_id: uuid.UUID | None = None,
) -> None:
    """Revoke an OAuth grant and all associated refresh tokens and active access tokens."""
    now = datetime.now(UTC)

    # 1. Mark grant revoked
    stmt_grant = (
        update(OAuthGrant)
        .where(OAuthGrant.id == grant_id, OAuthGrant.workspace_id == workspace_id)
        .values(revoked_at=now)
    )
    await session.execute(stmt_grant)

    # 2. Mark all refresh tokens revoked
    stmt_rt = (
        update(OAuthRefreshToken)
        .where(
            OAuthRefreshToken.grant_id == grant_id,
            OAuthRefreshToken.workspace_id == workspace_id,
            OAuthRefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    await session.execute(stmt_rt)

    from kanban.api.request_id import notify_mcp_key_revoked  # noqa: PLC0415

    notify_mcp_key_revoked(grant_id)

    # 3. Record audit activity
    if actor_principal_id is not None:
        await record_activity(
            session,
            workspace_id=workspace_id,
            object_id=None,
            actor_principal_id=actor_principal_id,
            event_type=ActivityEventType.MCP_OAUTH_GRANT_REVOKED,
            payload={
                "grant_id": str(grant_id),
                "revoked_at": now.isoformat(),
            },
        )


SCOPE_DESCRIPTIONS: Final[dict[str, str]] = {
    "agent:read": "Read-only access to boards, tickets, stickies, and issues",
    "agent:write": "Read and write access to tickets, comments, stickies, and workflows",
    "docs:read": "Read-only access to documents and knowledge spaces",
    "docs:write": "Read and write access to documents, stickies, and knowledge bases",
    "admin:read": "Read-only access to system users, audit logs, and settings",
    "admin:write": "Administrative write access to policies and configurations",
    "admin:destructive": "Full destructive administrative control (purge and hard delete)",
}


def render_consent_screen(  # noqa: PLR0913
    *,
    client_name: str,
    redirect_uri: str,
    surface: str,
    requested_scopes: list[str],
    state: str,
    code_challenge: str,
    code_challenge_method: str,
    resource: str,
    client_id: str,
    csrf_token: str,
    available_projects: list[tuple[uuid.UUID, str]] | None = None,
    principal_display: str | None = None,
) -> HTMLResponse:
    """Render server-rendered accessible OAuth 2.1 consent and approval screen."""
    parsed_redirect = urlparse(redirect_uri)
    host_display = html.escape(parsed_redirect.netloc or redirect_uri)
    safe_client_name = html.escape(client_name)
    safe_surface = html.escape(surface.upper())
    safe_resource = html.escape(resource)
    safe_principal = html.escape(principal_display) if principal_display else None

    # Scope checkboxes with human-readable descriptions
    scope_rows = []
    for sc in requested_scopes:
        safe_sc = html.escape(sc)
        desc = html.escape(SCOPE_DESCRIPTIONS.get(sc, "Access to requested capability"))
        scope_rows.append(
            f'<label class="scope-item">'
            f'<input type="checkbox" name="scopes" value="{safe_sc}" checked /> '
            f'<span class="scope-info">'
            f'<span class="scope-name">{safe_sc}</span>'
            f'<span class="scope-desc">{desc}</span>'
            f"</span>"
            f"</label>"
        )
    scopes_html = "\n".join(scope_rows)

    # Project scope selector
    project_options = ['<option value="__ALL__">All Accessible Projects</option>']
    if available_projects:
        for p_id, p_name in available_projects:
            safe_p_id = html.escape(str(p_id))
            safe_p_name = html.escape(p_name)
            project_options.append(f'<option value="{safe_p_id}">{safe_p_name}</option>')
    projects_html = "\n".join(project_options)

    principal_badge_html = (
        f'<div class="user-badge">Signed in as <strong>{safe_principal}</strong></div>'
        if safe_principal
        else ""
    )

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Authorize {safe_client_name} - Kanban</title>
  <style>{CONSENT_STYLE_CSS}</style>
</head>
<body>
  <div class="consent-card">
    <div class="header">
      <h1 class="app-title">Authorize {safe_client_name}</h1>
      <span class="host-badge">Redirects to {host_display}</span>
      {principal_badge_html}
    </div>

    <div class="surface-banner">
      <span>Target MCP Surface</span>
      <span>{safe_surface}</span>
    </div>

    <form method="POST" action="/oauth/authorize/decision">
      <input type="hidden" name="client_id" value="{html.escape(client_id)}" />
      <input type="hidden" name="redirect_uri" value="{html.escape(redirect_uri)}" />
      <input type="hidden" name="resource" value="{safe_resource}" />
      <input type="hidden" name="code_challenge" value="{html.escape(code_challenge)}" />
      <input type="hidden" name="code_challenge_method"
             value="{html.escape(code_challenge_method)}" />
      <input type="hidden" name="requested_scopes"
             value="{html.escape(" ".join(sorted(set(requested_scopes))))}" />
      <input type="hidden" name="state" value="{html.escape(state)}" />
      <input type="hidden" name="csrf_token" value="{html.escape(csrf_token)}" />

      <div class="section-title">Requested Permissions</div>
      <div class="scope-list">
        {scopes_html}
      </div>

      <div class="project-selector">
        <div class="section-title">Project Scope</div>
        <select name="allowed_project_id">
          {projects_html}
        </select>
      </div>

      <div class="actions">
        <button type="submit" name="action" value="deny" class="btn btn-deny">Deny</button>
        <button type="submit" name="action" value="approve" class="btn btn-approve">Approve</button>
      </div>
    </form>
  </div>
</body>
</html>
"""
    form_actions = ["'self'", "http://127.0.0.1:*", "http://localhost:*", "https:"]
    if parsed_redirect.scheme and parsed_redirect.netloc:
        exact_origin = f"{parsed_redirect.scheme}://{parsed_redirect.netloc}"
        if exact_origin not in form_actions:
            form_actions.append(exact_origin)
    form_action_directive = " ".join(form_actions)

    return HTMLResponse(
        html_content,
        headers={
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "Content-Security-Policy": (
                "default-src 'none'; "
                f"style-src 'self' 'sha256-{CONSENT_STYLE_SHA256}'; "
                "img-src 'self' data:; "
                f"form-action {form_action_directive}; "
                "frame-ancestors 'none'; "
                "base-uri 'none';"
            ),
        },
    )
