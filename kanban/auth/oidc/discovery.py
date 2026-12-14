# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""OIDC discovery document retrieval and rate-limited JWKS caching (KB-P2-06)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import urllib.parse
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Final, cast

import httpx
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

from kanban.api.problems import ProblemException
from kanban.auth.oidc.config import _validate_safe_url, resolve_and_validate_oidc_url
from kanban.security.ssrf import (
    AsyncHostResolver,
    DefaultPinnedConnectionTransport,
    PinnedConnectionTransport,
    SSRFBlockedError,
)

if TYPE_CHECKING:
    import uuid
    from collections.abc import Awaitable, Callable, Sequence
    from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network

DISCOVERY_TIMEOUT_SECONDS: Final[float] = 5.0
MAX_DISCOVERY_BYTES: Final[int] = 262144  # 256 KiB
MAX_JWKS_KEYS: Final[int] = 20
DEFAULT_JWKS_TTL_SECONDS: Final[float] = 3600.0  # 1 hour
DEFAULT_REFETCH_COOLDOWN_SECONDS: Final[float] = 60.0  # 60s flood protection
_STREAM_CHUNK_SIZE: Final[int] = 8192
_HTTPS_DEFAULT_PORT: Final[int] = 443
_IPV6_VERSION: Final[int] = 6
_HTTP_REDIRECT_MIN: Final[int] = 300
_HTTP_REDIRECT_MAX: Final[int] = 399
_MAX_HEADER_COUNT: Final[int] = 128
_MAX_HEADER_BYTES: Final[int] = 65536
_STATUS_LINE_MIN_PARTS: Final[int] = 2
_DEFAULT_HTTPX_ASYNC_CLIENT: Final[type[httpx.AsyncClient]] = httpx.AsyncClient
_OPTIONAL_DISCOVERY_ENDPOINTS: Final[tuple[str, ...]] = (
    "userinfo_endpoint",
    "end_session_endpoint",
    "revocation_endpoint",
)

# Error codes
ERR_REDIRECT_REFUSED: Final[str] = "REDIRECT_REFUSED"
ERR_DISCOVERY_FAILED: Final[str] = "DISCOVERY_FAILED"
ERR_RESPONSE_TOO_LARGE: Final[str] = "RESPONSE_TOO_LARGE"
ERR_ISSUER_MISMATCH: Final[str] = "ISSUER_MISMATCH"
ERR_JWKS_FETCH_FAILED: Final[str] = "JWKS_FETCH_FAILED"
ERR_JWKS_TOO_LARGE: Final[str] = "JWKS_TOO_LARGE"
ERR_JWKS_PRIVATE_KEY_FORBIDDEN: Final[str] = "JWKS_PRIVATE_KEY_FORBIDDEN"
ERR_JWKS_PARSE_FAILED: Final[str] = "JWKS_PARSE_FAILED"
ERR_SSRF_BLOCKED: Final[str] = "SSRF_BLOCKED"

type _ResolverArg = (
    AsyncHostResolver
    | Callable[
        [str],
        Sequence[str | IPv4Address | IPv6Address]
        | Awaitable[Sequence[str | IPv4Address | IPv6Address]],
    ]
    | None
)


class OidcError(Exception):
    """Domain exception for OIDC / OAuth2 protocol failures.

    Does not leak remote response bodies in string representations.
    """

    def __init__(self, code: str, message: str = "") -> None:
        """Initialize OidcError with code and message."""
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}" if message else code)


@dataclass(frozen=True, slots=True)
class OidcDiscoveryDoc:
    """Resolved endpoints and metadata from OpenID Connect configuration."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    userinfo_endpoint: str | None = None
    id_token_signing_alg_values_supported: list[str] = field(default_factory=list)


def _is_mock_http_client(client: object | None) -> bool:
    """Return True when client is an in-memory MockTransport or mock test double."""
    if client is None:
        return False
    if not isinstance(client, _DEFAULT_HTTPX_ASYNC_CLIENT):
        return True
    return isinstance(getattr(client, "_transport", None), httpx.MockTransport)


def _build_pinned_request(
    target_url: str,
    pinned_ip: IPv4Address | IPv6Address | None,
    headers: dict[str, str],
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Rewrite target_url to literal pinned_ip preserving Host header and TLS SNI."""
    if pinned_ip is None:
        return target_url, dict(headers), {}

    parsed = urllib.parse.urlsplit(target_url)
    orig_host = (parsed.hostname or "").strip("[]")
    port = parsed.port
    ip_host = f"[{pinned_ip}]" if pinned_ip.version == _IPV6_VERSION else str(pinned_ip)
    pinned_netloc = f"{ip_host}:{port}" if port is not None else ip_host
    pinned_url = urllib.parse.urlunsplit(
        (parsed.scheme.lower(), pinned_netloc, parsed.path or "/", parsed.query, "")
    )

    host_in_header = f"[{orig_host}]" if ":" in orig_host else orig_host
    host_header = (
        f"{host_in_header}:{port}"
        if port is not None and port != _HTTPS_DEFAULT_PORT
        else host_in_header
    )
    req_headers = {**headers, "Host": host_header}
    extensions: dict[str, Any] = {"sni_hostname": orig_host}
    return pinned_url, req_headers, extensions


async def _read_chunked_bounded(
    reader: asyncio.StreamReader,
    max_bytes: int,
    timeout: float,  # noqa: ASYNC109
    too_large_msg: str,
    fetch_err_code: str,
) -> bytes:
    """Decode HTTP/1.1 chunked body while enforcing strict byte cap."""
    buf = bytearray()
    while True:
        size_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if not size_line:
            msg = "Unexpected EOF in chunked OIDC response"
            raise OidcError(fetch_err_code, msg)
        size_token = size_line.split(b";", 1)[0].strip()
        try:
            chunk_len = int(size_token, 16)
        except ValueError as err:
            msg = f"Invalid chunk size in OIDC response: {err}"
            raise OidcError(fetch_err_code, msg) from err
        if chunk_len < 0:
            msg = "Negative chunk size in OIDC response"
            raise OidcError(fetch_err_code, msg)
        if chunk_len == 0:
            break
        if len(buf) + chunk_len > max_bytes:
            raise OidcError(ERR_RESPONSE_TOO_LARGE, too_large_msg)
        chunk_data = await asyncio.wait_for(reader.readexactly(chunk_len), timeout=timeout)
        buf.extend(chunk_data)
        crlf = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if crlf not in (b"\r\n", b"\n"):
            msg = "Malformed chunk terminator in OIDC response"
            raise OidcError(fetch_err_code, msg)
    return bytes(buf)


async def _read_pinned_http_body(  # noqa: PLR0913
    reader: asyncio.StreamReader,
    headers: dict[str, str],
    *,
    max_bytes: int,
    timeout: float,  # noqa: ASYNC109
    too_large_msg: str,
    fetch_err_code: str,
) -> bytes:
    """Read bounded HTTP response body from pinned TLS stream."""
    raw_cl = headers.get("content-length")
    if raw_cl is not None:
        try:
            cl_val = int(raw_cl)
        except ValueError as err:
            msg = f"Malformed Content-Length header: {raw_cl!r}"
            raise OidcError(fetch_err_code, msg) from err
        if cl_val < 0:
            msg = f"Negative Content-Length header: {cl_val}"
            raise OidcError(fetch_err_code, msg)
        if cl_val > max_bytes:
            raise OidcError(ERR_RESPONSE_TOO_LARGE, too_large_msg)

    te = headers.get("transfer-encoding", "").lower()
    if "chunked" in te:
        return await _read_chunked_bounded(
            reader, max_bytes, timeout, too_large_msg, fetch_err_code
        )

    buf = bytearray()
    while True:
        chunk = await asyncio.wait_for(reader.read(_STREAM_CHUNK_SIZE), timeout=timeout)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise OidcError(ERR_RESPONSE_TOO_LARGE, too_large_msg)
    return bytes(buf)


async def _read_pinned_status_and_headers(
    reader: asyncio.StreamReader,
    orig_host: str,
    *,
    timeout: float,  # noqa: ASYNC109
    redirect_msg: str,
    fetch_err_code: str,
) -> tuple[int, dict[str, str]]:
    """Read HTTP/1.1 status line and headers, refusing redirects and header floods."""
    status_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
    if not status_line:
        msg = f"Empty HTTP response from OIDC host '{orig_host}'"
        raise OidcError(fetch_err_code, msg)
    parts = status_line.decode("latin1", errors="replace").strip().split(" ", 2)
    if len(parts) < _STATUS_LINE_MIN_PARTS:
        msg = f"Malformed HTTP status line from OIDC host '{orig_host}'"
        raise OidcError(fetch_err_code, msg)
    try:
        status_code = int(parts[1])
    except ValueError as err:
        msg = f"Invalid HTTP status code from OIDC host '{orig_host}'"
        raise OidcError(fetch_err_code, msg) from err

    if _HTTP_REDIRECT_MIN <= status_code <= _HTTP_REDIRECT_MAX:
        raise OidcError(ERR_REDIRECT_REFUSED, redirect_msg)

    resp_headers: dict[str, str] = {}
    header_count = 0
    total_header_bytes = 0
    while True:
        hdr_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if not hdr_line or hdr_line in (b"\r\n", b"\n"):
            break
        header_count += 1
        total_header_bytes += len(hdr_line)
        if header_count > _MAX_HEADER_COUNT or total_header_bytes > _MAX_HEADER_BYTES:
            msg = f"OIDC host '{orig_host}' exceeded HTTP response header limits"
            raise OidcError(fetch_err_code, msg)
        decoded_hdr = hdr_line.decode("latin1", errors="replace").strip()
        if ":" in decoded_hdr:
            k, v = decoded_hdr.split(":", 1)
            resp_headers[k.strip().lower()] = v.strip()
    return status_code, resp_headers


async def _fetch_via_pinned_transport(  # noqa: PLR0913
    transport: PinnedConnectionTransport,
    target_url: str,
    pinned_ip: IPv4Address | IPv6Address,
    *,
    max_bytes: int,
    timeout: float,  # noqa: ASYNC109
    redirect_msg: str,
    too_large_msg: str,
    fetch_err_code: str,
) -> tuple[int, bytes]:
    """Execute HTTP/1.1 GET directly over PinnedConnectionTransport socket."""
    parsed = urllib.parse.urlsplit(target_url)
    orig_host = (parsed.hostname or "").strip("[]")
    port = parsed.port or _HTTPS_DEFAULT_PORT
    path_and_query = parsed.path or "/"
    if parsed.query:
        path_and_query = f"{path_and_query}?{parsed.query}"

    host_in_header = f"[{orig_host}]" if ":" in orig_host else orig_host
    host_header = f"{host_in_header}:{port}" if port != _HTTPS_DEFAULT_PORT else host_in_header

    try:
        reader, writer = await transport.open_connection(
            ip=str(pinned_ip),
            port=port,
            server_hostname=orig_host,
            connect_timeout=timeout,
        )
    except Exception as err:
        msg = f"Failed to connect to OIDC host '{orig_host}': {err}"
        raise OidcError(fetch_err_code, msg) from err

    try:
        request_head = (
            f"GET {path_and_query} HTTP/1.1\r\n"
            f"Host: {host_header}\r\n"
            "Accept: application/json\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(request_head)
        await asyncio.wait_for(writer.drain(), timeout=timeout)

        status_code, resp_headers = await _read_pinned_status_and_headers(
            reader,
            orig_host,
            timeout=timeout,
            redirect_msg=redirect_msg,
            fetch_err_code=fetch_err_code,
        )
        body = await _read_pinned_http_body(
            reader,
            resp_headers,
            max_bytes=max_bytes,
            timeout=timeout,
            too_large_msg=too_large_msg,
            fetch_err_code=fetch_err_code,
        )
        return status_code, body
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def _stream_get_via_client(  # noqa: PLR0913
    http_client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    extensions: dict[str, Any],
    *,
    max_bytes: int,
    timeout: float,  # noqa: ASYNC109
    redirect_msg: str,
    too_large_msg: str,
) -> tuple[int, bytes]:
    """Execute streaming GET via httpx.AsyncClient enforcing redirect and byte bounds."""
    async with http_client.stream(
        "GET",
        url,
        headers=headers,
        extensions=extensions,
        timeout=httpx.Timeout(timeout),
        follow_redirects=False,
    ) as response:
        if response.is_redirect or (
            _HTTP_REDIRECT_MIN <= response.status_code <= _HTTP_REDIRECT_MAX
        ):
            raise OidcError(ERR_REDIRECT_REFUSED, redirect_msg)

        raw_cl = response.headers.get("content-length")
        if raw_cl is not None:
            with contextlib.suppress(ValueError):
                if int(raw_cl) > max_bytes:
                    raise OidcError(ERR_RESPONSE_TOO_LARGE, too_large_msg)

        buf = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=_STREAM_CHUNK_SIZE):
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise OidcError(ERR_RESPONSE_TOO_LARGE, too_large_msg)

        return response.status_code, bytes(buf)


async def _perform_pinned_get(  # noqa: PLR0913
    url: str,
    *,
    field_name: str,
    client: httpx.AsyncClient | None,
    allowed_cidrs: Sequence[str | IPv4Network | IPv6Network] | None,
    resolver: _ResolverArg,
    pinned_transport: PinnedConnectionTransport | None,
    redirect_msg: str,
    too_large_msg: str,
    fetch_err_code: str,
) -> tuple[int, bytes]:
    """Validate URL, resolve and verify DNS records, and execute IP-pinned bounded GET."""
    allow_mock = _is_mock_http_client(client)
    try:
        cleaned_url, pinned_ip = await resolve_and_validate_oidc_url(
            url,
            field_name=field_name,
            allowed_cidrs=allowed_cidrs,
            resolver=resolver,
            allow_offline_mock=allow_mock,
        )
    except (ValueError, SSRFBlockedError, ProblemException) as err:
        detail = getattr(err, "detail", None) or str(err)
        raise OidcError(ERR_SSRF_BLOCKED, str(detail)) from err

    headers = {"Accept": "application/json"}
    if client is not None:
        pinned_url, req_headers, extensions = _build_pinned_request(cleaned_url, pinned_ip, headers)
        return await _stream_get_via_client(
            client,
            pinned_url,
            req_headers,
            extensions,
            max_bytes=MAX_DISCOVERY_BYTES,
            timeout=DISCOVERY_TIMEOUT_SECONDS,
            redirect_msg=redirect_msg,
            too_large_msg=too_large_msg,
        )

    if pinned_ip is None:
        msg = f"Missing pinned IP resolution for OIDC URL '{cleaned_url}'"
        raise OidcError(ERR_SSRF_BLOCKED, msg)

    if pinned_transport is not None or httpx.AsyncClient is _DEFAULT_HTTPX_ASYNC_CLIENT:
        active_transport = pinned_transport or DefaultPinnedConnectionTransport()
        return await _fetch_via_pinned_transport(
            active_transport,
            cleaned_url,
            pinned_ip,
            max_bytes=MAX_DISCOVERY_BYTES,
            timeout=DISCOVERY_TIMEOUT_SECONDS,
            redirect_msg=redirect_msg,
            too_large_msg=too_large_msg,
            fetch_err_code=fetch_err_code,
        )

    pinned_url, req_headers, extensions = _build_pinned_request(cleaned_url, pinned_ip, headers)
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as default_client:
        return await _stream_get_via_client(
            default_client,
            pinned_url,
            req_headers,
            extensions,
            max_bytes=MAX_DISCOVERY_BYTES,
            timeout=DISCOVERY_TIMEOUT_SECONDS,
            redirect_msg=redirect_msg,
            too_large_msg=too_large_msg,
        )


async def _validate_discovered_endpoint(
    raw_value: object,
    *,
    field_name: str,
    allowed_cidrs: Sequence[str | IPv4Network | IPv6Network] | None,
    resolver: _ResolverArg,
    allow_offline_mock: bool,
) -> str:
    """Validate a discovered OIDC endpoint URL for https scheme and safe DNS resolution."""
    if not isinstance(raw_value, str) or not raw_value.strip():
        msg = f"Discovery doc contains invalid '{field_name}' endpoint"
        raise OidcError(ERR_SSRF_BLOCKED, msg)
    try:
        cleaned, _pinned = await resolve_and_validate_oidc_url(
            raw_value,
            field_name=field_name,
            allowed_cidrs=allowed_cidrs,
            resolver=resolver,
            allow_offline_mock=allow_offline_mock,
        )
    except (ValueError, SSRFBlockedError, ProblemException) as err:
        detail = getattr(err, "detail", None) or str(err)
        raise OidcError(ERR_SSRF_BLOCKED, str(detail)) from err
    return cleaned


async def fetch_discovery(
    issuer: str,
    client: httpx.AsyncClient | None = None,
    *,
    allowed_cidrs: Sequence[str | IPv4Network | IPv6Network] | None = None,
    resolver: _ResolverArg = None,
    pinned_transport: PinnedConnectionTransport | None = None,
) -> OidcDiscoveryDoc:
    """Fetch and validate .well-known/openid-configuration with mix-up and SSRF protection."""
    clean_issuer = issuer.strip().rstrip("/")
    url = f"{clean_issuer}/.well-known/openid-configuration"
    allow_mock = _is_mock_http_client(client)

    status_code, body_bytes = await _perform_pinned_get(
        url,
        field_name="issuer",
        client=client,
        allowed_cidrs=allowed_cidrs,
        resolver=resolver,
        pinned_transport=pinned_transport,
        redirect_msg="Discovery endpoint returned a redirect",
        too_large_msg=f"Discovery response exceeded {MAX_DISCOVERY_BYTES} bytes",
        fetch_err_code=ERR_DISCOVERY_FAILED,
    )

    if status_code != HTTPStatus.OK:
        msg = f"Discovery endpoint returned HTTP {status_code}"
        raise OidcError(ERR_DISCOVERY_FAILED, msg)

    try:
        raw_data: object = json.loads(body_bytes.decode("utf-8"))
    except (ValueError, TypeError, KeyError, UnicodeDecodeError) as err:
        msg = f"Discovery endpoint returned invalid JSON: {err}"
        raise OidcError(ERR_DISCOVERY_FAILED, msg) from err

    if not isinstance(raw_data, dict):
        msg = "Discovery endpoint returned non-object JSON"
        raise OidcError(ERR_DISCOVERY_FAILED, msg)
    data: dict[str, Any] = raw_data

    # Section 4.2: returned issuer must equal configured issuer byte-for-byte
    returned_issuer = data.get("issuer")
    if returned_issuer != clean_issuer:
        msg = (
            f"Discovery doc issuer '{returned_issuer}' does not match configured issuer '{issuer}'"
        )
        raise OidcError(ERR_ISSUER_MISMATCH, msg)

    auth_ep_raw = data.get("authorization_endpoint")
    token_ep_raw = data.get("token_endpoint")
    jwks_uri_raw = data.get("jwks_uri")

    if not auth_ep_raw or not token_ep_raw or not jwks_uri_raw:
        msg = "Discovery doc missing required endpoints (authorization, token, or jwks_uri)"
        raise OidcError(ERR_DISCOVERY_FAILED, msg)

    auth_ep = await _validate_discovered_endpoint(
        auth_ep_raw,
        field_name="authorization_endpoint",
        allowed_cidrs=allowed_cidrs,
        resolver=resolver,
        allow_offline_mock=allow_mock,
    )
    token_ep = await _validate_discovered_endpoint(
        token_ep_raw,
        field_name="token_endpoint",
        allowed_cidrs=allowed_cidrs,
        resolver=resolver,
        allow_offline_mock=allow_mock,
    )
    jwks_uri = await _validate_discovered_endpoint(
        jwks_uri_raw,
        field_name="jwks_uri",
        allowed_cidrs=allowed_cidrs,
        resolver=resolver,
        allow_offline_mock=allow_mock,
    )

    validated_optional: dict[str, str] = {}
    for opt_field in _OPTIONAL_DISCOVERY_ENDPOINTS:
        if opt_field in data and data[opt_field] is not None:
            validated_optional[opt_field] = await _validate_discovered_endpoint(
                data[opt_field],
                field_name=opt_field,
                allowed_cidrs=allowed_cidrs,
                resolver=resolver,
                allow_offline_mock=allow_mock,
            )

    return OidcDiscoveryDoc(
        issuer=str(returned_issuer),
        authorization_endpoint=auth_ep,
        token_endpoint=token_ep,
        jwks_uri=jwks_uri,
        userinfo_endpoint=validated_optional.get("userinfo_endpoint"),
        id_token_signing_alg_values_supported=list(
            data.get("id_token_signing_alg_values_supported", [])
        ),
    )


@dataclass(slots=True)
class _JwksCacheEntry:
    keyset: KeySet
    kids: set[str]
    fetched_at: float
    last_refetch_at: float


class JwksCache:
    """Per-card rate-limited cache for JWKS keysets with JWKS flooding defense."""

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_JWKS_TTL_SECONDS,
        refetch_cooldown_seconds: float = DEFAULT_REFETCH_COOLDOWN_SECONDS,
    ) -> None:
        """Initialize JwksCache with TTL and flood defense cooldown."""
        self._ttl = ttl_seconds
        self._cooldown = refetch_cooldown_seconds
        self._cache: dict[uuid.UUID, _JwksCacheEntry] = {}

    def clear(self) -> None:
        """Clear all cached JWKS keysets."""
        self._cache.clear()

    async def get_keyset(  # noqa: PLR0913
        self,
        card_id: uuid.UUID,
        jwks_uri: str,
        *,
        kid: str | None = None,
        client: httpx.AsyncClient | None = None,
        now: float | None = None,
        allowed_cidrs: Sequence[str | IPv4Network | IPv6Network] | None = None,
        resolver: _ResolverArg = None,
        pinned_transport: PinnedConnectionTransport | None = None,
    ) -> KeySet:
        """Retrieve cached KeySet, refetching if expired or unknown kid arrives outside cooldown."""
        try:
            _validate_safe_url(jwks_uri, "jwks_uri", allowed_cidrs=allowed_cidrs)
        except ValueError as err:
            raise OidcError(ERR_SSRF_BLOCKED, str(err)) from err

        current_time = time.time() if now is None else now
        entry = self._cache.get(card_id)

        if entry is not None:
            if kid is not None:
                if kid in entry.kids:
                    return entry.keyset
                # Unknown kid: check flood cooldown
                if current_time - entry.last_refetch_at < self._cooldown:
                    return entry.keyset
            elif current_time - entry.fetched_at < self._ttl:
                return entry.keyset

        # Perform fetch
        keyset, kids = await self._fetch_jwks(
            jwks_uri,
            client=client,
            allowed_cidrs=allowed_cidrs,
            resolver=resolver,
            pinned_transport=pinned_transport,
        )

        refetch_time = current_time
        self._cache[card_id] = _JwksCacheEntry(
            keyset=keyset,
            kids=kids,
            fetched_at=current_time,
            last_refetch_at=refetch_time,
        )
        return keyset

    async def _fetch_jwks(
        self,
        jwks_uri: str,
        client: httpx.AsyncClient | None = None,
        *,
        allowed_cidrs: Sequence[str | IPv4Network | IPv6Network] | None = None,
        resolver: _ResolverArg = None,
        pinned_transport: PinnedConnectionTransport | None = None,
    ) -> tuple[KeySet, set[str]]:
        """Fetch and parse JWKS over SSRF-pinned transport, rejecting private keys."""
        status_code, body_bytes = await _perform_pinned_get(
            jwks_uri,
            field_name="jwks_uri",
            client=client,
            allowed_cidrs=allowed_cidrs,
            resolver=resolver,
            pinned_transport=pinned_transport,
            redirect_msg="JWKS endpoint returned a redirect",
            too_large_msg=f"JWKS response exceeded {MAX_DISCOVERY_BYTES} bytes",
            fetch_err_code=ERR_JWKS_FETCH_FAILED,
        )

        if status_code != HTTPStatus.OK:
            msg = f"JWKS endpoint returned HTTP {status_code}"
            raise OidcError(ERR_JWKS_FETCH_FAILED, msg)

        try:
            raw_data: object = json.loads(body_bytes.decode("utf-8"))
        except (ValueError, TypeError, KeyError, UnicodeDecodeError) as err:
            msg = f"JWKS endpoint returned invalid JSON: {err}"
            raise OidcError(ERR_JWKS_FETCH_FAILED, msg) from err

        if not isinstance(raw_data, dict):
            msg = "JWKS endpoint returned non-object JSON"
            raise OidcError(ERR_JWKS_FETCH_FAILED, msg)
        data: dict[str, Any] = raw_data

        raw_keys = data.get("keys")
        keys_list: list[object] = raw_keys if isinstance(raw_keys, list) else []
        if len(keys_list) > MAX_JWKS_KEYS:
            msg = f"JWKS contains {len(keys_list)} keys, exceeding limit of {MAX_JWKS_KEYS}"
            raise OidcError(ERR_JWKS_TOO_LARGE, msg)

        # Security check: forbid private key components (d, p, q, dp, dq, qi)
        banned_private_members = {"d", "p", "q", "dp", "dq", "qi"}
        kids: set[str] = set()

        for k in keys_list:
            if not isinstance(k, dict):
                continue
            if banned_private_members.intersection(k.keys()):
                msg = "JWKS entry contains prohibited private key members"
                raise OidcError(ERR_JWKS_PRIVATE_KEY_FORBIDDEN, msg)
            kid_val = k.get("kid")
            if isinstance(kid_val, str):
                kids.add(kid_val)

        try:
            keyset = KeySet.import_key_set(cast("Any", data))
        except (ValueError, TypeError, KeyError, JoseError) as err:
            msg = f"Failed to parse JWKS: {err}"
            raise OidcError(ERR_JWKS_PARSE_FAILED, msg) from err

        return keyset, kids
