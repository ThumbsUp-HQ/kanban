# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""OIDC and OAuth2 authorization-code flow orchestration with PKCE S256 (KB-P2-06)."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import ipaddress
import logging
import os
import re
import secrets
import urllib.parse
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, Final

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import text
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from kanban.api.problems import ProblemException
from kanban.auth.cards.repository import get_for_login
from kanban.auth.identity import (
    MAX_SUBJECT_LENGTH,
    ExternalIdentityAssertion,
    IdentityResolver,
    RejectAllIdentityResolver,
)
from kanban.auth.oidc.config import OidcCardConfig, resolve_and_validate_oidc_url
from kanban.auth.oidc.discovery import (
    ERR_RESPONSE_TOO_LARGE,
    ERR_SSRF_BLOCKED,
    JwksCache,
    OidcError,
    _build_pinned_request,
    _is_mock_http_client,
    fetch_discovery,
)
from kanban.auth.oidc.tokens import build_private_key_jwt, validate_id_token
from kanban.auth.sessions.cookies import (
    allow_insecure_http_cookies,
    attach_session_and_csrf_cookies,
    extract_session_cookie,
    is_trusted_proxy_peer,
    resolve_configured_public_origin,
)
from kanban.logging import sanitize_log_arg
from kanban.security.envelope import SealedSecret, StaticKekProvider, open_card_secret
from kanban.security.headers import (
    _extract_rightmost_forwarded_proto,
    _extract_rightmost_proto,
)
from kanban.security.keys import derive_subkey
from kanban.security.ssrf import AsyncHostResolver, PinnedConnectionTransport, SSRFBlockedError
from kanban.security.url_utils import url_matches_host
from kanban.settings import get_settings

if TYPE_CHECKING:
    import uuid
    from collections.abc import Awaitable, Callable, Sequence
    from ipaddress import IPv4Address, IPv6Address

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.auth.sessions.service import SessionService
    from kanban.security.keys import KeyMaterial

logger = logging.getLogger(__name__)

RETURN_TO_REGEX: Final[re.Pattern[str]] = re.compile(
    r"^/(?![/\\])[A-Za-z0-9/_.\-?=&%:+~@,;!$'()*]{0,8192}$"
)

BROWSER_BINDING_COOKIE_NAME: Final[str] = "__Host-kb_oidc"
FALLBACK_BROWSER_BINDING_COOKIE_NAME: Final[str] = "kb_oidc"
BROWSER_BINDING_TTL_SECONDS: Final[int] = 300
MAX_TOKEN_RESPONSE_BYTES: Final[int] = 65536  # 64 KiB
_SAFE_UNCONFIGURED_HOSTS: Final[frozenset[str]] = frozenset(
    {"localhost", "127.0.0.1", "::1", "[::1]", "test", "testserver"}
)
_FORBIDDEN_AUTHORITY_CHARS: Final[frozenset[str]] = frozenset(
    {"/", "\\", "@", "?", "#", ";", '"', "'", "*", ","}
)
_HOSTNAME_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$"
)
_ASCII_SPACE_ORD: Final[int] = 0x20
_ASCII_DEL_ORD: Final[int] = 0x7F
_MAX_TCP_PORT: Final[int] = 65535
_MAX_HOSTNAME_LEN: Final[int] = 253


def _is_valid_hostname(hostname: str) -> bool:
    """Validate hostname as an IP literal or IDNA-normalized DNS label sequence."""
    if len(hostname) > _MAX_HOSTNAME_LEN:
        return False
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        try:
            ascii_host = hostname.encode("idna").decode("ascii")
        except UnicodeError:
            return False
        return all(_HOSTNAME_LABEL_RE.match(label) for label in ascii_host.split("."))
    return True


def _validate_authority(raw_host: str | None) -> str | None:
    """Validate HTTP host[:port] authority syntax, rejecting CR/LF/userinfo/path/garbage."""
    if not isinstance(raw_host, str):
        return None
    candidate = raw_host.strip()
    has_bad_chars = any(
        ch.isspace()
        or ord(ch) < _ASCII_SPACE_ORD
        or ord(ch) == _ASCII_DEL_ORD
        or ch in _FORBIDDEN_AUTHORITY_CHARS
        for ch in candidate
    )
    if not candidate or len(candidate) > _MAX_HOSTNAME_LEN + 7 or has_bad_chars:
        return None

    try:
        parsed = urllib.parse.urlsplit(f"https://{candidate}")
        port = parsed.port
    except ValueError:
        return None

    hostname = parsed.hostname
    has_valid_parts = (
        parsed.username is None
        and parsed.password is None
        and not (parsed.path or parsed.query or parsed.fragment)
        and parsed.netloc == candidate
        and (port is None or 1 <= port <= _MAX_TCP_PORT)
        and isinstance(hostname, str)
        and _is_valid_hostname(hostname)
    )
    return candidate if has_valid_parts else None


def _get_headers_view(request: Request) -> Headers | None:
    """Safely obtain Starlette Headers or convert Mapping headers."""
    raw = getattr(request, "headers", None)
    if isinstance(raw, Headers):
        return raw
    if hasattr(raw, "getlist") and hasattr(raw, "get"):
        return raw
    if isinstance(raw, Mapping):
        str_headers = {
            str(k): str(v) for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)
        }
        return Headers(headers=str_headers)
    return None


def _extract_rightmost_header_value(headers: Headers, header_name: str) -> str | None:
    """Concatenate multi-header values in wire order and return rightmost non-empty token."""
    values = [val.strip() for val in headers.getlist(header_name) if val.strip()]
    if not values:
        return None
    tokens = [tok.strip() for tok in ",".join(values).split(",") if tok.strip()]
    return tokens[-1] if tokens else None


def _get_direct_request_scheme(request: Request) -> str | None:
    """Return 'http' or 'https' from request.url.scheme when present."""
    url = getattr(request, "url", None)
    raw_scheme = getattr(url, "scheme", None)
    if isinstance(raw_scheme, str):
        cleaned = raw_scheme.strip().lower()
        if cleaned in ("http", "https"):
            return cleaned
    return None


def _is_safe_unconfigured_host(host_authority: str, request: Request) -> bool:
    """Restrict unconfigured Host/base_url fallback to loopback, test, or standalone hosts."""
    parsed = urllib.parse.urlsplit(f"https://{host_authority}")
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return False

    allowed = set(_SAFE_UNCONFIGURED_HOSTS)
    scope = getattr(request, "scope", None)
    app = scope.get("app") if isinstance(scope, Mapping) else getattr(request, "app", None)
    state = getattr(app, "state", None) if app is not None else None
    settings_obj = getattr(state, "settings", None) if state is not None else None
    if settings_obj is None:
        with contextlib.suppress(RuntimeError, ValueError):
            settings_obj = get_settings()

    if settings_obj is not None and getattr(settings_obj, "deployment_mode", None) == "standalone":
        extra_hosts = getattr(settings_obj, "standalone_cleartext_hosts", None)
        if isinstance(extra_hosts, (set, frozenset, list, tuple)):
            for item in extra_hosts:
                if isinstance(item, str):
                    clean = item.strip().lower()
                    allowed.add(clean)
                    allowed.add(clean.strip("[]"))

    return hostname in allowed or f"[{hostname}]" in allowed


def _should_emit_fallback_oidc_cookie(request: Request | None) -> bool:
    """Return True only when request permits fallback HTTP cookies outside ASGI test hosts."""
    if request is None or not allow_insecure_http_cookies(request):
        return False
    host_name = (request.headers.get("host") or "").split(":")[0].lower()
    return host_name not in ("testserver", "test")


def _parse_email_verified_claim(value: object) -> bool:
    """Strictly parse an email_verified claim, accepting only boolean True."""
    return value is True


def _select_verified_github_email(emails_data: object) -> str | None:
    """Select a verified email from GitHub /user/emails, preferring primary+verified."""
    if not isinstance(emails_data, list):
        return None
    fallback_verified: str | None = None
    for em_item in emails_data:
        if not isinstance(em_item, dict) or em_item.get("verified") is not True:
            continue
        raw_email = em_item.get("email")
        if not isinstance(raw_email, str) or not raw_email.strip():
            continue
        clean_email = raw_email.strip()
        if em_item.get("primary") is True:
            return clean_email
        if fallback_verified is None:
            fallback_verified = clean_email
    return fallback_verified


def sanitize_return_to(return_to: str | None) -> str:
    """Validate and sanitize redirect return_to target against open-redirect vectors."""
    if not return_to:
        return "/"

    # Invariant: Must match regex, starting with single '/' and no immediate slash or backslash
    if not RETURN_TO_REGEX.match(return_to):
        return "/"

    path_part, _, _query_part = return_to.partition("?")
    unquoted_path = urllib.parse.unquote(path_part)
    if not unquoted_path.startswith("/") or unquoted_path.startswith(("//", "/\\")):
        return "/"

    if "\\" in unquoted_path or ":" in unquoted_path:
        return "/"

    # Invariant: Unquoted full target must not contain backslashes
    unquoted = urllib.parse.unquote(return_to)
    if "\\" in unquoted:
        return "/"

    return return_to


def build_browser_binding_cookie(
    cookie_val: str, max_age: int = BROWSER_BINDING_TTL_SECONDS
) -> str:
    """Construct Set-Cookie header for __Host-kb_oidc browser-binding cookie."""
    return (
        f"{BROWSER_BINDING_COOKIE_NAME}={cookie_val}; "
        f"Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax; Secure"
    )


def build_fallback_browser_binding_cookie(
    cookie_val: str, max_age: int = BROWSER_BINDING_TTL_SECONDS
) -> str:
    """Construct HTTP fallback Set-Cookie header for kb_oidc on non-TLS loopback/reverse-proxy."""
    return (
        f"{FALLBACK_BROWSER_BINDING_COOKIE_NAME}={cookie_val}; "
        f"Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax"
    )


def build_clear_browser_binding_cookie() -> str:
    """Construct Set-Cookie header to clear __Host-kb_oidc cookie."""
    return f"{BROWSER_BINDING_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax; Secure"


def build_clear_fallback_browser_binding_cookie() -> str:
    """Construct Set-Cookie header to clear HTTP fallback kb_oidc cookie."""
    return f"{FALLBACK_BROWSER_BINDING_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"


class OidcStartResponse(RedirectResponse):
    """HTTP 302 redirect response initializing an OIDC/OAuth2 authentication flow."""

    def __init__(  # noqa: PLR0913
        self,
        url: str,
        *,
        state: str,
        nonce: str | None,
        code_challenge: str,
        browser_binding: str,
        cookie_header: str,
    ) -> None:
        """Initialize OidcStartResponse with redirect URL and browser-binding cookies."""
        super().__init__(url=url, status_code=302)
        self.state = state
        self.nonce = nonce
        self.code_challenge = code_challenge
        self.browser_binding = browser_binding
        self.headers["Set-Cookie"] = cookie_header
        self.headers["Location"] = url


class OidcFlow:
    """Orchestrates authorization-code flow with PKCE S256 for OIDC and OAuth2 cards."""

    def __init__(  # noqa: PLR0913, PLR0917
        self,
        key_material: KeyMaterial,
        jwks_cache: JwksCache | None = None,
        identity_resolver: IdentityResolver | None = None,
        session_service: SessionService | None = None,
        http_client: httpx.AsyncClient | None = None,
        public_origin: str | None = None,
        dns_resolver: (
            AsyncHostResolver
            | Callable[
                [str],
                Sequence[str | IPv4Address | IPv6Address]
                | Awaitable[Sequence[str | IPv4Address | IPv6Address]],
            ]
            | None
        ) = None,
        pinned_transport: PinnedConnectionTransport | None = None,
    ) -> None:
        """Initialize OidcFlow orchestrator."""
        self._key_material = key_material
        self._jwks_cache = jwks_cache or JwksCache()
        self._identity_resolver = identity_resolver or RejectAllIdentityResolver()
        self._session_service = session_service
        self._http_client = http_client
        self._dns_resolver = dns_resolver
        self._pinned_transport = pinned_transport
        self._explicit_public_origin: str | None = (
            public_origin.strip().rstrip("/")
            if isinstance(public_origin, str) and public_origin.strip()
            else None
        )
        self._public_origin = (
            self._explicit_public_origin
            or os.environ.get("KB_PUBLIC_ORIGIN", "").strip().rstrip("/")
            or os.environ.get("KANBAN_PUBLIC_ORIGIN", "").strip().rstrip("/")
            or "http://localhost:8000"
        )

    @property
    def key_material(self) -> KeyMaterial:
        """Return key material provider."""
        return self._key_material

    @property
    def jwks_cache(self) -> JwksCache:
        """Return rate-limited JWKS cache."""
        return self._jwks_cache

    @property
    def identity_resolver(self) -> IdentityResolver:
        """Return identity resolver."""
        return self._identity_resolver

    @property
    def session_service(self) -> SessionService | None:
        """Return session service if configured."""
        return self._session_service

    @property
    def public_origin(self) -> str:
        """Return canonical public origin for callback redirects."""
        return self._public_origin

    @staticmethod
    def _extract_trusted_scheme(headers: Headers, request: Request) -> str | None:
        """Extract rightmost wire-order forwarded scheme, returning None on invalid/conflict."""
        proto_candidates: list[str] = []
        for header_name in ("x-forwarded-proto", "x-forwarded-scheme"):
            val = _extract_rightmost_proto(headers, header_name)
            if val is not None:
                proto_candidates.append(val)
        forwarded_values = [val.strip() for val in headers.getlist("forwarded") if val.strip()]
        if forwarded_values:
            fwd_proto = _extract_rightmost_forwarded_proto(",".join(forwarded_values))
            if fwd_proto is not None:
                proto_candidates.append(fwd_proto)

        if not proto_candidates:
            return _get_direct_request_scheme(request) or "http"
        if len(set(proto_candidates)) == 1 and proto_candidates[0] in ("http", "https"):
            return proto_candidates[0]
        return None

    def _extract_trusted_proxy_origin(self, request: Request) -> str:
        """Resolve origin from rightmost forwarded headers for a verified trusted proxy peer."""
        headers = _get_headers_view(request)
        if headers is None:
            return self._public_origin

        scheme = self._extract_trusted_scheme(headers, request)
        if scheme is None:
            return self._public_origin

        xf_host = _extract_rightmost_header_value(headers, "x-forwarded-host")
        if xf_host is not None:
            validated_host = _validate_authority(xf_host)
            return f"{scheme}://{validated_host}" if validated_host else self._public_origin

        host_list = [val.strip() for val in headers.getlist("host") if val.strip()]
        if len(host_list) == 1:
            validated_host = _validate_authority(host_list[0])
            if validated_host is not None:
                return f"{scheme}://{validated_host}"
        return self._public_origin

    def _resolve_untrusted_request_origin(self, request: Request) -> str:
        """Resolve origin without proxy headers, restricting fallback to safe hosts."""
        headers = _get_headers_view(request)
        if headers is not None:
            host_list = [val.strip() for val in headers.getlist("host") if val.strip()]
            if len(host_list) == 1:
                validated_host = _validate_authority(host_list[0])
                if validated_host is not None and _is_safe_unconfigured_host(
                    validated_host, request
                ):
                    scheme = _get_direct_request_scheme(request) or "http"
                    return f"{scheme}://{validated_host}"
                return self._public_origin
            if len(host_list) > 1:
                return self._public_origin

        base_url = getattr(request, "base_url", None)
        if base_url is not None:
            raw_base = str(base_url).strip().rstrip("/")
            parsed = urllib.parse.urlsplit(raw_base)
            scheme = parsed.scheme.lower()
            validated_host = _validate_authority(parsed.netloc)
            if (
                scheme in ("http", "https")
                and validated_host is not None
                and _is_safe_unconfigured_host(validated_host, request)
            ):
                return f"{scheme}://{validated_host}"

        return self._public_origin

    def _resolve_extra_public_origins(self, request: Request | None) -> tuple[str, ...]:
        """Resolve active extra public origins from live origin policy and env/app settings."""
        from kanban.auth.origin_policy import get_origin_policy_snapshot  # noqa: PLC0415
        from kanban.settings import Settings  # noqa: PLC0415

        app: object = None
        if request is not None:
            scope = getattr(request, "scope", None)
            app = scope.get("app") if isinstance(scope, dict) else getattr(request, "app", None)
        state = getattr(app, "state", None) if app is not None else None
        settings = getattr(state, "settings", None) if state is not None else None
        resolved_settings = settings if isinstance(settings, Settings) else Settings()
        return get_origin_policy_snapshot(resolved_settings).active_extra_origins

    def _extract_direct_request_origin(self, request: Request) -> str | None:
        """Extract direct scheme + single validated Host header without proxy headers."""
        headers = _get_headers_view(request)
        if headers is None:
            return None
        host_list = [val.strip() for val in headers.getlist("host") if val.strip()]
        if len(host_list) != 1:
            return None
        validated_host = _validate_authority(host_list[0])
        if validated_host is None:
            return None
        scheme = _get_direct_request_scheme(request) or "https"
        return f"{scheme}://{validated_host}"

    def _match_authorized_origin(
        self, primary_origin: str, extra_origins: tuple[str, ...], request: Request
    ) -> str:
        """Match request origin against primary + extra origins, failing closed to primary."""
        from kanban.settings import normalize_public_origin  # noqa: PLC0415

        authorized: set[str] = set(extra_origins)
        try:
            _, _, _, norm_primary = normalize_public_origin(
                primary_origin, field_name="public_origin"
            )
            authorized.add(norm_primary)
        except ValueError:
            authorized.add(primary_origin.lower().rstrip("/"))

        raw_candidate = (
            self._extract_trusted_proxy_origin(request)
            if is_trusted_proxy_peer(request)
            else self._extract_direct_request_origin(request)
        )
        if raw_candidate:
            try:
                _, _, _, norm_cand = normalize_public_origin(
                    raw_candidate, field_name="request_origin"
                )
            except ValueError:
                norm_cand = ""
            if norm_cand in authorized:
                return norm_cand
        return primary_origin

    def _resolve_public_origin(self, request: Request | None = None) -> str:
        """Resolve canonical public origin, gating forwarded headers on trusted proxies."""
        primary_origin: str | None = None
        env_origin = (
            os.environ.get("KB_PUBLIC_ORIGIN", "").strip()
            or os.environ.get("KANBAN_PUBLIC_ORIGIN", "").strip()
        )
        if env_origin:
            primary_origin = env_origin.rstrip("/")
        elif self._explicit_public_origin:
            primary_origin = self._explicit_public_origin
        else:
            primary_origin = resolve_configured_public_origin(request)

        if primary_origin:
            extra_origins = self._resolve_extra_public_origins(request)
            if extra_origins and request is not None:
                return self._match_authorized_origin(primary_origin, extra_origins, request)
            return primary_origin

        if request is not None:
            if is_trusted_proxy_peer(request):
                return self._extract_trusted_proxy_origin(request)
            return self._resolve_untrusted_request_origin(request)

        return self._public_origin

    async def start(  # noqa: PLR0913
        self,
        session: AsyncSession,
        slug: str,
        *,
        return_to: str | None = None,
        link_intent_id: uuid.UUID | None = None,
        request: Request | None = None,
        ttl_seconds: int = BROWSER_BINDING_TTL_SECONDS,
        remember_me: bool = True,
    ) -> OidcStartResponse:
        """Initialize authorization-code flow with PKCE S256 and browser-bound state."""
        card = await get_for_login(session, slug)
        if card is None or card.provider_kind not in ("OIDC", "OAUTH2"):
            raise ProblemException(
                code="AUTH_PROVIDER_NOT_FOUND",
                status=404,
                title="Auth Provider Not Found",
                detail=f"Provider card '{slug}' not found or disabled",
            )

        config = OidcCardConfig.model_validate(card.public_config or {})
        sanitized_return_to = sanitize_return_to(return_to)

        # Generate cryptographic single-use entropy
        state_bytes = secrets.token_bytes(16)
        nonce_bytes = secrets.token_bytes(16)
        code_verifier = secrets.token_urlsafe(32)

        # PKCE S256 code challenge
        verifier_hash = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(verifier_hash).rstrip(b"=").decode("ascii")

        # Browser binding cookie
        browser_binding = secrets.token_bytes(32)
        browser_binding_cookie_val = (
            base64.urlsafe_b64encode(browser_binding).rstrip(b"=").decode("ascii")
        )
        browser_binding_hash = hashlib.sha256(browser_binding).digest()

        # Database state hashes
        state_hash = hashlib.sha256(state_bytes).digest()
        state_str = base64.urlsafe_b64encode(state_bytes).rstrip(b"=").decode("ascii")
        nonce_str = base64.urlsafe_b64encode(nonce_bytes).rstrip(b"=").decode("ascii")

        # Seal code_verifier using AES-256-GCM subkey bound to card_id
        # CASCADING CONTRACT [CRYP-01, CRYP-04]: Frozen MASTER_KEK HKDF purpose & card.id.bytes AAD.
        sub_key = derive_subkey(self._key_material.master_kek, "oidc/code-verifier")
        aes_nonce = os.urandom(12)
        code_verifier_ct = AESGCM(sub_key).encrypt(
            aes_nonce, code_verifier.encode("utf-8"), card.id.bytes
        )
        code_verifier_sealed = aes_nonce + code_verifier_ct

        expires_at = datetime.now(UTC) + timedelta(seconds=ttl_seconds)

        # Store auth request atomically in database
        stmt = text(
            "SELECT kb_auth.oidc_request_create("
            "    :p_card_id, "
            "    :p_state_hash, "
            "    :p_nonce, "
            "    :p_code_verifier_sealed, "
            "    :p_browser_binding_hash, "
            "    :p_return_to, "
            "    :p_link_intent_id, "
            "    :p_expires_at, "
            "    NULL, "
            "    :p_remember_me"
            ")"
        )
        await session.execute(
            stmt,
            {
                "p_card_id": card.id,
                "p_state_hash": state_hash,
                "p_nonce": nonce_bytes,
                "p_code_verifier_sealed": code_verifier_sealed,
                "p_browser_binding_hash": browser_binding_hash,
                "p_return_to": sanitized_return_to,
                "p_link_intent_id": link_intent_id,
                "p_expires_at": expires_at,
                "p_remember_me": remember_me,
            },
        )
        await session.commit()

        # Resolve authorization endpoint
        if config.kind == "OIDC":
            discovery = await fetch_discovery(
                str(config.issuer),
                client=self._http_client,
                allowed_cidrs=config.allowed_private_cidrs,
                resolver=self._dns_resolver,
                pinned_transport=self._pinned_transport,
            )
            auth_endpoint = discovery.authorization_endpoint
        else:
            auth_endpoint = str(config.authorization_endpoint)

        public_origin = self._resolve_public_origin(request)
        redirect_uri = f"{public_origin}/api/v1/auth/oidc/{slug}/callback"

        query_params: dict[str, str] = {
            "response_type": "code",
            "client_id": config.client_id,
            "redirect_uri": redirect_uri,
            "scope": " ".join(config.scopes),
            "state": state_str,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if config.kind == "OIDC":
            query_params["nonce"] = nonce_str

        encoded_params = urllib.parse.urlencode(query_params)
        delimiter = "&" if "?" in auth_endpoint else "?"
        authorization_url = f"{auth_endpoint}{delimiter}{encoded_params}"

        cookie_header = build_browser_binding_cookie(browser_binding_cookie_val)
        start_resp = OidcStartResponse(
            url=authorization_url,
            state=state_str,
            nonce=nonce_str if config.kind == "OIDC" else None,
            code_challenge=code_challenge,
            browser_binding=browser_binding_cookie_val,
            cookie_header=cookie_header,
        )
        if _should_emit_fallback_oidc_cookie(request):
            start_resp.headers.append(
                "Set-Cookie",
                build_fallback_browser_binding_cookie(browser_binding_cookie_val),
            )
        return start_resp

    async def callback(  # noqa: C901, PLR0912, PLR0913, PLR0915
        self,
        session: AsyncSession,
        slug: str,
        *,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
        error_description: str | None = None,
        browser_binding_cookie: str | None = None,
        request: Request | None = None,
        link_intent_id: uuid.UUID | None = None,
    ) -> Response:
        """Handle IdP callback, validate single-use state/nonce, and resolve identity."""
        del error_description  # Strictly never echoed in responses or logs

        if error:
            raise ProblemException(
                code="OIDC_PROVIDER_ERROR",
                status=400,
                title="IdP Provider Error",
                detail="Authentication was rejected by the external identity provider",
            )

        if not code or not state:
            raise ProblemException(
                code="OIDC_STATE_INVALID",
                status=400,
                title="Invalid State",
                detail="Missing authorization code or state parameter",
            )

        if not browser_binding_cookie:
            raise ProblemException(
                code="OIDC_STATE_INVALID",
                status=400,
                title="Invalid State",
                detail="Missing browser binding cookie",
            )

        try:
            state_padding = "=" * (-len(state) % 4)
            state_bytes = base64.urlsafe_b64decode(state + state_padding)
        except Exception as err:
            raise ProblemException(
                code="OIDC_STATE_INVALID",
                status=400,
                title="Invalid State",
                detail="Malformed state parameter",
            ) from err

        try:
            cookie_padding = "=" * (-len(browser_binding_cookie) % 4)
            binding_bytes = base64.urlsafe_b64decode(browser_binding_cookie + cookie_padding)
        except Exception as err:
            raise ProblemException(
                code="OIDC_STATE_INVALID",
                status=400,
                title="Invalid State",
                detail="Malformed browser binding cookie",
            ) from err

        state_hash = hashlib.sha256(state_bytes).digest()
        binding_hash = hashlib.sha256(binding_bytes).digest()

        # Atomically consume auth request row
        stmt = text(
            "SELECT id, card_id, nonce, code_verifier_sealed, return_to, link_intent_id, "
            "remember_me, status "
            "FROM kb_auth.oidc_request_consume(:p_state_hash, :p_browser_binding_hash)"
        )
        res = await session.execute(
            stmt,
            {
                "p_state_hash": state_hash,
                "p_browser_binding_hash": binding_hash,
            },
        )
        row = res.mappings().first()
        await session.commit()
        if hasattr(session, "info") and isinstance(session.info, dict):
            session.info["rls_bound"] = True

        if not row or row["status"] != "OK":
            raise ProblemException(
                code="OIDC_STATE_INVALID",
                status=400,
                title="Invalid State",
                detail="State parameter is invalid, expired, or already consumed",
            )

        req_card_id: uuid.UUID = row["card_id"]
        nonce_bytes: bytes = bytes(row["nonce"])
        code_verifier_sealed: bytes = bytes(row["code_verifier_sealed"])
        return_to: str = str(row["return_to"])
        remember_me: bool = bool(row["remember_me"]) if row.get("remember_me") is not None else True
        del link_intent_id  # Intent ID must originate from cryptographically bound row
        resolved_link_intent_id: uuid.UUID | None = row["link_intent_id"]

        # Unseal code_verifier
        sub_key = derive_subkey(self._key_material.master_kek, "oidc/code-verifier")
        min_sealed_length = 12 + 16
        if len(code_verifier_sealed) < min_sealed_length:
            raise ProblemException(
                code="OIDC_STATE_INVALID",
                status=400,
                title="Invalid State",
                detail="Corrupt sealed code verifier",
            )

        aes_nonce = code_verifier_sealed[:12]
        ct = code_verifier_sealed[12:]
        try:
            code_verifier = (
                AESGCM(sub_key).decrypt(aes_nonce, ct, req_card_id.bytes).decode("utf-8")
            )
        except Exception as err:
            raise ProblemException(
                code="OIDC_STATE_INVALID",
                status=400,
                title="Invalid State",
                detail="Failed to decrypt code verifier",
            ) from err

        # Load card
        card = await get_for_login(session, slug)
        if card is None or card.id != req_card_id:
            raise ProblemException(
                code="AUTH_PROVIDER_NOT_FOUND",
                status=404,
                title="Auth Provider Not Found",
                detail=f"Provider card '{slug}' not found or mismatched",
            )

        config = OidcCardConfig.model_validate(card.public_config or {})

        # Open secret if present
        card_secret_str: str | None = None
        if card.encrypted_secret_blob and card.wrapped_dek:
            sealed = SealedSecret(
                encrypted_secret_blob=card.encrypted_secret_blob,
                wrapped_dek=card.wrapped_dek,
                dek_kid=card.dek_kid or "kek-v1",
            )
            kek_provider = StaticKekProvider.from_key_material(self._key_material)
            secret_bytes = open_card_secret(card.id, card.provider_kind, sealed, kek_provider)
            try:
                card_secret_str = secret_bytes.decode("utf-8")
            finally:
                for idx in range(len(secret_bytes)):
                    secret_bytes[idx] = 0

        # Resolve endpoints
        if config.kind == "OIDC":
            discovery = await fetch_discovery(
                str(config.issuer),
                client=self._http_client,
                allowed_cidrs=config.allowed_private_cidrs,
                resolver=self._dns_resolver,
                pinned_transport=self._pinned_transport,
            )
            token_endpoint = discovery.token_endpoint
            jwks_uri = discovery.jwks_uri
            issuer_pinned = discovery.issuer
            userinfo_endpoint = discovery.userinfo_endpoint or config.userinfo_endpoint
        else:
            token_endpoint = str(config.token_endpoint)
            jwks_uri = None
            issuer_pinned = None
            userinfo_endpoint = str(config.userinfo_endpoint)

        public_origin = self._resolve_public_origin(request)
        redirect_uri = f"{public_origin}/api/v1/auth/oidc/{slug}/callback"

        # Exchange authorization code for token
        token_payload: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }
        token_headers: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        }

        if config.client_auth == "client_secret_basic":
            if not card_secret_str:
                raise ProblemException(
                    code="OIDC_TOKEN_INVALID",
                    status=401,
                    title="Authentication Failed",
                    detail="Missing client secret for basic authentication",
                )
            basic_creds = f"{config.client_id}:{card_secret_str}".encode()
            b64_creds = base64.b64encode(basic_creds).decode("ascii")
            token_headers["Authorization"] = f"Basic {b64_creds}"
        elif config.client_auth == "private_key_jwt":
            if not card_secret_str:
                raise ProblemException(
                    code="OIDC_TOKEN_INVALID",
                    status=401,
                    title="Authentication Failed",
                    detail="Missing private key for client assertion",
                )
            client_jwt = build_private_key_jwt(config.client_id, token_endpoint, card_secret_str)
            token_payload["client_assertion_type"] = (
                "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
            )
            token_payload["client_assertion"] = client_jwt

        # POST to token endpoint
        allow_mock = _is_mock_http_client(self._http_client)
        try:
            clean_token_ep, token_pinned_ip = await resolve_and_validate_oidc_url(
                token_endpoint,
                field_name="token_endpoint",
                allowed_cidrs=config.allowed_private_cidrs,
                resolver=self._dns_resolver,
                allow_offline_mock=allow_mock,
            )
        except (ValueError, SSRFBlockedError, ProblemException) as err:
            detail = getattr(err, "detail", None) or str(err)
            raise OidcError(ERR_SSRF_BLOCKED, str(detail)) from err

        async def _do_token_post(c: httpx.AsyncClient) -> httpx.Response:
            c_obj: object = c
            if isinstance(c_obj, httpx.AsyncClient) and token_pinned_ip is not None:
                p_url, p_headers, p_ext = _build_pinned_request(
                    clean_token_ep, token_pinned_ip, token_headers
                )
                return await c.post(
                    p_url,
                    data=token_payload,
                    headers=p_headers,
                    extensions=p_ext,
                    timeout=httpx.Timeout(5.0),
                )
            return await c.post(
                clean_token_ep,
                data=token_payload,
                headers=token_headers,
                timeout=httpx.Timeout(5.0),
            )

        if self._http_client is not None:
            token_resp = await _do_token_post(self._http_client)
        else:
            async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as default_client:
                token_resp = await _do_token_post(default_client)

        if len(token_resp.content) > MAX_TOKEN_RESPONSE_BYTES:
            raise OidcError(
                ERR_RESPONSE_TOO_LARGE,
                f"Token response exceeded {MAX_TOKEN_RESPONSE_BYTES} bytes",
            )

        if token_resp.status_code != HTTPStatus.OK:
            idp_err = ""
            with contextlib.suppress(Exception):
                err_json = token_resp.json()
                if isinstance(err_json, dict) and err_json.get("error"):
                    idp_err = f" ({err_json['error']})"
            parsed_origin = urllib.parse.urlsplit(public_origin)
            safe_origin = sanitize_log_arg(
                urllib.parse.urlunsplit((parsed_origin.scheme, parsed_origin.netloc, "", "", ""))
            )
            logger.warning(
                "OIDC token exchange failed on card '%s': HTTP %d%s (origin=%s)",
                sanitize_log_arg(card.id),
                token_resp.status_code,
                sanitize_log_arg(idp_err),
                safe_origin,
            )
            raise ProblemException(
                code="OIDC_TOKEN_INVALID",
                status=401,
                title="Token Exchange Failed",
                detail=(
                    f"Token endpoint returned non-200 status code "
                    f"(HTTP {token_resp.status_code}{idp_err})"
                ),
            )

        try:
            token_data = token_resp.json()
        except Exception as err:
            raise ProblemException(
                code="OIDC_TOKEN_INVALID",
                status=401,
                title="Token Exchange Failed",
                detail="Token endpoint returned malformed JSON",
            ) from err

        # Process token claims or userinfo
        if config.kind == "OIDC":
            raw_id_token = token_data.get("id_token")
            if not raw_id_token or not isinstance(raw_id_token, str):
                raise ProblemException(
                    code="OIDC_TOKEN_INVALID",
                    status=401,
                    title="Invalid ID Token",
                    detail="Token response missing id_token",
                )
            if not jwks_uri or not issuer_pinned:
                raise ProblemException(
                    code="OIDC_TOKEN_INVALID",
                    status=401,
                    title="Invalid ID Token",
                    detail="Missing JWKS URI or issuer in discovery",
                )

            jwks = await self._jwks_cache.get_keyset(
                card.id,
                jwks_uri,
                client=self._http_client,
                allowed_cidrs=config.allowed_private_cidrs,
                resolver=self._dns_resolver,
                pinned_transport=self._pinned_transport,
            )
            claims = validate_id_token(
                raw_id_token,
                jwks,
                issuer=issuer_pinned,
                client_id=config.client_id,
                expected_nonce=nonce_bytes,
                allowed_algs=config.allowed_algs,
            )

            raw_sub = claims.get(config.subject_claim, claims.get("sub"))
            if raw_sub is None or len(str(raw_sub)) == 0 or len(str(raw_sub)) > MAX_SUBJECT_LENGTH:
                raise ProblemException(
                    code="OIDC_TOKEN_INVALID",
                    status=401,
                    title="Invalid Subject",
                    detail=f"Subject claim is missing or exceeds {MAX_SUBJECT_LENGTH} characters",
                )
            subject = str(raw_sub)
            email_val = claims.get(config.email_claim)
            email = str(email_val) if email_val is not None else None
            email_verified = _parse_email_verified_claim(
                claims.get(config.email_verified_claim, False)
            )
            name_val = claims.get("name") or claims.get("preferred_username")
            display_name = str(name_val) if name_val is not None else None
            groups_val = claims.get(config.groups_claim) if config.groups_claim else ()
            groups = (
                tuple(str(g) for g in groups_val) if isinstance(groups_val, (list, tuple)) else ()
            )
        else:
            # OAuth2 flow
            access_token = token_data.get("access_token")
            if not access_token or not isinstance(access_token, str):
                raise ProblemException(
                    code="OIDC_TOKEN_INVALID",
                    status=401,
                    title="Missing Access Token",
                    detail="Token response missing access_token",
                )
            if not userinfo_endpoint:
                raise ProblemException(
                    code="OIDC_TOKEN_INVALID",
                    status=401,
                    title="Missing Userinfo Endpoint",
                    detail="OAuth2 card requires userinfo_endpoint",
                )

            try:
                clean_userinfo_ep, userinfo_pinned_ip = await resolve_and_validate_oidc_url(
                    userinfo_endpoint,
                    field_name="userinfo_endpoint",
                    allowed_cidrs=config.allowed_private_cidrs,
                    resolver=self._dns_resolver,
                    allow_offline_mock=allow_mock,
                )
            except (ValueError, SSRFBlockedError, ProblemException) as err:
                detail = getattr(err, "detail", None) or str(err)
                raise OidcError(ERR_SSRF_BLOCKED, str(detail)) from err

            ui_headers = {
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            }

            async def _do_userinfo_get(c: httpx.AsyncClient) -> httpx.Response:
                c_obj: object = c
                if isinstance(c_obj, httpx.AsyncClient) and userinfo_pinned_ip is not None:
                    p_url, p_headers, p_ext = _build_pinned_request(
                        clean_userinfo_ep, userinfo_pinned_ip, ui_headers
                    )
                    return await c.get(
                        p_url,
                        headers=p_headers,
                        extensions=p_ext,
                        timeout=httpx.Timeout(5.0),
                    )
                return await c.get(
                    clean_userinfo_ep,
                    headers=ui_headers,
                    timeout=httpx.Timeout(5.0),
                )

            if self._http_client is not None:
                userinfo_resp = await _do_userinfo_get(self._http_client)
            else:
                async with httpx.AsyncClient(
                    follow_redirects=False, trust_env=False
                ) as default_client:
                    userinfo_resp = await _do_userinfo_get(default_client)

            if len(userinfo_resp.content) > MAX_TOKEN_RESPONSE_BYTES:
                raise OidcError(
                    ERR_RESPONSE_TOO_LARGE,
                    f"Userinfo response exceeded {MAX_TOKEN_RESPONSE_BYTES} bytes",
                )

            if userinfo_resp.status_code != HTTPStatus.OK:
                logger.warning(
                    "OAuth2 userinfo request failed on card '%s': HTTP %d",
                    sanitize_log_arg(card.id),
                    userinfo_resp.status_code,
                )
                raise ProblemException(
                    code="OIDC_TOKEN_INVALID",
                    status=401,
                    title="Userinfo Failed",
                    detail=(
                        f"Userinfo endpoint returned non-200 status code "
                        f"(HTTP {userinfo_resp.status_code})"
                    ),
                )

            try:
                userinfo = userinfo_resp.json()
            except Exception as err:
                raise ProblemException(
                    code="OIDC_TOKEN_INVALID",
                    status=401,
                    title="Userinfo Failed",
                    detail="Userinfo endpoint returned malformed JSON",
                ) from err

            raw_sub = userinfo.get(config.subject_claim)
            if raw_sub is None and "id" in userinfo:
                raw_sub = userinfo["id"]
            if raw_sub is None or len(str(raw_sub)) == 0 or len(str(raw_sub)) > MAX_SUBJECT_LENGTH:
                raise ProblemException(
                    code="OIDC_TOKEN_INVALID",
                    status=401,
                    title="Invalid Subject",
                    detail=f"Subject claim is missing or exceeds {MAX_SUBJECT_LENGTH} characters",
                )
            subject = str(raw_sub)
            email_val = userinfo.get(config.email_claim)
            email = str(email_val) if email_val is not None else None
            email_verified = _parse_email_verified_claim(
                userinfo.get(config.email_verified_claim, False)
            )

            # GitHub email handling: fetch /user/emails (verified) or unverified noreply fallback
            if not email and url_matches_host(
                userinfo_endpoint, "api.github.com", allowed_schemes=frozenset({"https"})
            ):
                emails_url = "https://api.github.com/user/emails"

                async def _do_emails_get(c: httpx.AsyncClient) -> httpx.Response:
                    return await c.get(
                        emails_url,
                        headers={
                            "Authorization": f"Bearer {access_token}",
                            "Accept": "application/json",
                        },
                        timeout=httpx.Timeout(5.0),
                    )

                try:
                    if self._http_client is not None:
                        emails_resp = await _do_emails_get(self._http_client)
                    else:
                        async with httpx.AsyncClient(follow_redirects=False) as default_client:
                            emails_resp = await _do_emails_get(default_client)

                    if emails_resp.status_code == HTTPStatus.OK:
                        email = _select_verified_github_email(emails_resp.json())
                        if email:
                            email_verified = True
                except Exception:
                    logger.debug(
                        "Failed to retrieve emails from GitHub /user/emails", exc_info=True
                    )

                if not email:
                    login_name = userinfo.get("login") or "user"
                    email = f"{login_name}@users.noreply.github.com"
                    email_verified = False

            name_val = userinfo.get("name") or userinfo.get("login")
            display_name = str(name_val) if name_val is not None else None
            groups_val = userinfo.get(config.groups_claim) if config.groups_claim else ()
            groups = (
                tuple(str(g) for g in groups_val) if isinstance(groups_val, (list, tuple)) else ()
            )

        assertion = ExternalIdentityAssertion(
            card_id=card.id,
            subject=subject,
            email=email,
            email_verified=email_verified,
            display_name=display_name,
            groups=groups,
        )

        dummy_req = request
        if dummy_req is None:
            dummy_req = Request(
                {
                    "type": "http",
                    "method": "GET",
                    "path": redirect_uri,
                    "headers": [],
                }
            )

        # Link flow: preserve caller session and redirect cleanly to /settings/profile
        if resolved_link_intent_id is not None:
            try:
                await self._identity_resolver.resolve(assertion, dummy_req, resolved_link_intent_id)
            except ProblemException as exc:
                err_code = exc.code or "LINK_FAILED"
                target_url = f"/settings/profile?link_error={err_code}"
                response = RedirectResponse(url=target_url, status_code=302)
                response.headers.append("Set-Cookie", build_clear_browser_binding_cookie())
                if _should_emit_fallback_oidc_cookie(request):
                    response.headers.append(
                        "Set-Cookie",
                        build_clear_fallback_browser_binding_cookie(),
                    )
                return response

            target_url = f"/settings/profile?linked={slug}"
            response = RedirectResponse(url=target_url, status_code=302)
            response.headers.append("Set-Cookie", build_clear_browser_binding_cookie())
            if _should_emit_fallback_oidc_cookie(request):
                response.headers.append(
                    "Set-Cookie",
                    build_clear_fallback_browser_binding_cookie(),
                )
            return response

        resolved_login = await self._identity_resolver.resolve(
            assertion, dummy_req, resolved_link_intent_id
        )

        # Clear the browser binding cookie on the response
        clear_cookie_hdr = build_clear_browser_binding_cookie()
        response = RedirectResponse(url=return_to, status_code=302)
        response.headers.append("Set-Cookie", clear_cookie_hdr)
        if _should_emit_fallback_oidc_cookie(request):
            response.headers.append(
                "Set-Cookie",
                build_clear_fallback_browser_binding_cookie(),
            )

        # If SessionService is configured, issue session & CSRF cookies honoring resolved AAL/MFA
        if self._session_service is not None:
            if hasattr(session, "info") and isinstance(session.info, dict):
                session.info["rls_bound"] = True
            existing_cookie = (
                extract_session_cookie(request.headers.get("cookie"), request=request)
                if request is not None
                else None
            )
            issued_session = await self._session_service.create_after_login(
                session,
                principal_id=resolved_login.principal_id,
                workspace_id=resolved_login.workspace_id,
                auth_card_id=card.id,
                aal_level=resolved_login.aal_level,
                mfa_pending=resolved_login.mfa_pending,
                existing_cookie=existing_cookie,
                remember_me=remember_me,
            )
            await session.commit()
            if hasattr(session, "info") and isinstance(session.info, dict):
                session.info["rls_bound"] = True
            attach_session_and_csrf_cookies(
                response,
                request,
                issued_session,
                issued_session.csrf_token,
                persistent=issued_session.is_persistent,
            )

        return response
