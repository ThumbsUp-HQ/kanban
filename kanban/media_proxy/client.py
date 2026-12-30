"""Pinned TLS socket HTTP client for cookieless media retrieval (S5.4, S10.2)."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NoReturn
from urllib.parse import SplitResult, urljoin, urlsplit

from kanban.api.problems import ProblemException
from kanban.media_proxy.ssrf import (
    AsyncHostResolver,
    is_allowed_split_horizon_ip,
    is_allowlisted_target_allowed,
    is_media_host_allowlisted,
    is_public_global_ip,
    resolve_and_select_pinned_ip,
)
from kanban.security.ssrf import (
    DefaultPinnedConnectionTransport,
    PinnedConnectionTransport,
    _sanitize_log_value,
    validate_not_redirect,
)

if TYPE_CHECKING:
    from ipaddress import IPv4Address, IPv6Address

logger = logging.getLogger(__name__)

MAX_PROXY_BYTES: Final[int] = 10_485_760  # 10 MiB
MAX_REDIRECT_HOPS: Final[int] = 3
_CONNECT_TIMEOUT: Final[float] = 3.0
_READ_TIMEOUT: Final[float] = 5.0
_TOTAL_TIMEOUT: Final[float] = 8.0

_HTTP_OK: Final[int] = 200
_HTTPS_PORT: Final[int] = 443
_HTTP_PORT: Final[int] = 80
_MAX_URL_LENGTH: Final[int] = 2048
_MAX_HOST_LENGTH: Final[int] = 253
_STATUS_LINE_MIN_PARTS: Final[int] = 2
_MAX_HEADER_COUNT: Final[int] = 128
_MAX_HEADER_BYTES: Final[int] = 65_536
_MAX_LINE_BYTES: Final[int] = 16_384
_MAX_CHUNKS: Final[int] = 10_000
_MAX_TRAILER_LINES: Final[int] = 64
_PRINTABLE_ASCII_MIN: Final[int] = 33
_PRINTABLE_ASCII_MAX: Final[int] = 126
_FOLLOWABLE_REDIRECT_CODES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})

_MIN_SIGNATURE_BYTES: Final[int] = 4
_CONTAINER_SIGNATURE_BYTES: Final[int] = 12
_AVIF_BRANDS: Final[frozenset[bytes]] = frozenset({b"avif", b"avis", b"mif1"})

_ALLOWED_CONTENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/avif",
        "image/gif",
    }
)


@dataclass(frozen=True, slots=True)
class MediaFetchOptions:
    """Per-request scheme, port, and redirect SSRF options for PinnedTlsMediaClient."""

    scheme: str = "https"
    port: int | None = None
    resolver: AsyncHostResolver | None = None
    allowed_hosts: frozenset[str] | None = None
    max_redirects: int = MAX_REDIRECT_HOPS


@dataclass(frozen=True, slots=True)
class _HopTarget:
    """Validated target parameters for a single pinned HTTP/HTTPS hop."""

    scheme: str
    host: str
    port: int
    path_and_query: str

    @property
    def host_header(self) -> str:
        """Format HTTP Host header omitting default scheme ports."""
        default_port = _HTTPS_PORT if self.scheme == "https" else _HTTP_PORT
        if self.port != default_port:
            return f"{self.host}:{self.port}"
        return self.host

    @property
    def canonical_url(self) -> str:
        """Build canonical URL used for relative Location header resolution."""
        raw_path = self.path_and_query
        path = raw_path if raw_path.startswith("/") else f"/{raw_path}"
        return f"{self.scheme}://{self.host_header}{path}"


def _verify_magic_signature(content_type: str, data: bytes) -> bool:
    """Verify first bytes match expected raster image magic signature."""
    if len(data) < _MIN_SIGNATURE_BYTES:
        return False
    if content_type == "image/png":
        valid = data.startswith(b"\x89PNG\r\n\x1a\n")
    elif content_type == "image/jpeg":
        valid = data.startswith(b"\xff\xd8\xff")
    elif content_type == "image/gif":
        valid = data.startswith((b"GIF87a", b"GIF89a"))
    elif len(data) >= _CONTAINER_SIGNATURE_BYTES and content_type == "image/webp":
        valid = data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    elif len(data) >= _CONTAINER_SIGNATURE_BYTES and content_type == "image/avif":
        valid = data[4:8] == b"ftyp" and data[8:12] in _AVIF_BRANDS
    else:
        valid = False
    return valid


def _parse_status_code(
    status_line_bytes: bytes,
    original_host: str,
    *,
    allow_redirects: bool = False,
) -> int:
    """Parse HTTP status line and validate 200 or followable redirect status."""
    if not status_line_bytes:
        logger.warning("Media proxy empty response: host=%s", _sanitize_log_value(original_host))
        msg = "Upstream media host returned an invalid response"
        raise ProblemException(
            code="MEDIA_UPSTREAM_ERROR",
            status=502,
            title="Media Upstream Error",
            detail=msg,
        )

    status_line = status_line_bytes.decode("latin1", errors="replace").strip()
    parts = status_line.split(" ", 2)
    if len(parts) < _STATUS_LINE_MIN_PARTS:
        logger.warning(
            "Media proxy malformed status line: host=%s banner=%s",
            _sanitize_log_value(original_host),
            _sanitize_log_value(status_line),
        )
        msg = "Upstream media host returned an invalid response"
        raise ProblemException(
            code="MEDIA_UPSTREAM_ERROR",
            status=502,
            title="Media Upstream Error",
            detail=msg,
        )

    try:
        status_code = int(parts[1])
    except ValueError:
        logger.warning(
            "Media proxy invalid status code: host=%s token=%s",
            _sanitize_log_value(original_host),
            _sanitize_log_value(parts[1]),
        )
        msg = "Upstream media host returned an invalid response"
        raise ProblemException(
            code="MEDIA_UPSTREAM_ERROR",
            status=502,
            title="Media Upstream Error",
            detail=msg,
        ) from None

    if allow_redirects and status_code in _FOLLOWABLE_REDIRECT_CODES:
        return status_code

    validate_not_redirect(
        status_code,
        original_host,
        error_code="MEDIA_REDIRECT_BLOCKED",
        error_title="Media Redirect Blocked",
        detail="Upstream media host attempted a disallowed redirect",
    )

    if status_code != _HTTP_OK:
        logger.warning(
            "Media proxy upstream non-200 status: host=%s status=%d",
            _sanitize_log_value(original_host),
            status_code,
        )
        msg = "Upstream media host returned an error response"
        raise ProblemException(
            code="MEDIA_UPSTREAM_ERROR",
            status=502,
            title="Media Upstream Error",
            detail=msg,
        )

    return status_code


def _is_safe_ascii_request_token(value: str) -> bool:
    """Return True iff value is non-empty printable ASCII without whitespace or control chars."""
    return bool(value) and all(
        _PRINTABLE_ASCII_MIN <= ord(ch) <= _PRINTABLE_ASCII_MAX for ch in value
    )


def _fail_redirect_blocked(detail: str, *, cause: Exception | None = None) -> NoReturn:
    """Raise 502 MEDIA_REDIRECT_BLOCKED ProblemException with explicit message."""
    raise ProblemException(
        code="MEDIA_REDIRECT_BLOCKED",
        status=502,
        title="Media Redirect Blocked",
        detail=detail,
    ) from cause


def _parse_redirect_url(current: _HopTarget, location: str) -> tuple[SplitResult, int | None]:
    """Validate raw Location header, resolve against current URL, and parse components."""
    cleaned_loc = location.strip()
    if not cleaned_loc or any(ch in cleaned_loc for ch in ("\r", "\n", "\x00")):
        logger.warning(
            "Media proxy redirect blocked: invalid Location header host=%s",
            _sanitize_log_value(current.host),
        )
        _fail_redirect_blocked("Redirect target URL is invalid")

    next_url = urljoin(current.canonical_url, cleaned_loc)
    if len(next_url) > _MAX_URL_LENGTH:
        _fail_redirect_blocked("Redirect target URL exceeds maximum allowed length")

    if not _is_safe_ascii_request_token(next_url):
        _fail_redirect_blocked("Redirect target URL contains disallowed characters")

    try:
        parsed = urlsplit(next_url)
        raw_port = parsed.port
    except ValueError as err:
        logger.warning(
            "Media proxy redirect blocked: malformed URL host=%s err=%s",
            _sanitize_log_value(current.host),
            _sanitize_log_value(err),
        )
        _fail_redirect_blocked("Redirect target URL is malformed", cause=err)

    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        _fail_redirect_blocked("Redirect target URL must not include credentials or fragments")

    return parsed, raw_port


def _resolve_and_validate_redirect_target(
    current: _HopTarget,
    location: str,
    *,
    allowed_hosts: frozenset[str] | None = None,
) -> _HopTarget:
    """Resolve relative or absolute Location header and enforce redirect security bounds."""
    parsed, raw_port = _parse_redirect_url(current, location)

    next_scheme = parsed.scheme.lower()
    if next_scheme not in ("https", "http"):
        logger.warning(
            "Media proxy redirect blocked: disallowed scheme=%s",
            _sanitize_log_value(parsed.scheme),
        )
        _fail_redirect_blocked("Redirect target scheme is not allowed")

    if current.scheme == "https" and next_scheme == "http":
        logger.warning(
            "Media proxy redirect downgrade blocked: host=%s target=%s",
            _sanitize_log_value(current.host),
            _sanitize_log_value(parsed.hostname or ""),
        )
        _fail_redirect_blocked("HTTPS to HTTP redirect downgrade is not allowed")

    next_host = parsed.hostname or ""
    if not next_host or len(next_host) > _MAX_HOST_LENGTH:
        _fail_redirect_blocked("Redirect target URL contains missing or oversized host")

    host_allowlisted = is_media_host_allowlisted(next_host, allowed_hosts=allowed_hosts)
    if next_scheme != "https" and not host_allowlisted:
        logger.warning(
            "Media proxy redirect blocked: non-HTTPS target host=%s target=%s",
            _sanitize_log_value(current.host),
            _sanitize_log_value(next_host),
        )
        _fail_redirect_blocked("Redirect target requires HTTPS")

    default_port = _HTTPS_PORT if next_scheme == "https" else _HTTP_PORT
    next_port = raw_port if raw_port is not None else default_port
    if not host_allowlisted and next_port != default_port:
        logger.warning(
            "Media proxy redirect blocked: disallowed port=%d target=%s",
            next_port,
            _sanitize_log_value(next_host),
        )
        _fail_redirect_blocked("Redirect target port is not allowed")
    if host_allowlisted and not is_allowlisted_target_allowed(
        next_host,
        next_port,
        scheme=next_scheme,
        allowed_hosts=allowed_hosts,
    ):
        logger.warning(
            "Media proxy redirect blocked: disallowed allowlisted port=%d target=%s",
            next_port,
            _sanitize_log_value(next_host),
        )
        _fail_redirect_blocked("Redirect target port is not allowed")

    stripped_ip_candidate = next_host.strip("[]")
    with contextlib.suppress(ValueError):
        ip_literal = ipaddress.ip_address(stripped_ip_candidate)
        if not is_public_global_ip(ip_literal):
            logger.warning(
                "Media proxy redirect blocked: literal IP=%s",
                _sanitize_log_value(next_host),
            )
            msg = "Media host is blocked by egress policy"
            raise ProblemException(
                code="MEDIA_HOST_BLOCKED",
                status=403,
                title="Media Host Blocked",
                detail=msg,
            )

    next_path = parsed.path or "/"
    if parsed.query:
        next_path = f"{next_path}?{parsed.query}"

    return _HopTarget(
        scheme=next_scheme,
        host=next_host,
        port=next_port,
        path_and_query=next_path,
    )


async def _readline_bounded(
    reader: asyncio.StreamReader,
    original_host: str,
    *,
    max_bytes: int = _MAX_LINE_BYTES,
) -> bytes:
    """Read a single HTTP line enforcing line-length bounds and catching LimitOverrunError."""
    try:
        line = await asyncio.wait_for(reader.readline(), timeout=_READ_TIMEOUT)
    except (asyncio.LimitOverrunError, ValueError) as err:
        logger.warning(
            "Media proxy oversized HTTP line: host=%s err=%s",
            _sanitize_log_value(original_host),
            _sanitize_log_value(err),
        )
        msg = "Upstream media host returned an invalid response"
        raise ProblemException(
            code="MEDIA_UPSTREAM_ERROR",
            status=502,
            title="Media Upstream Error",
            detail=msg,
        ) from err

    if len(line) > max_bytes:
        logger.warning(
            "Media proxy line exceeded cap: host=%s len=%d max=%d",
            _sanitize_log_value(original_host),
            len(line),
            max_bytes,
        )
        msg = "Upstream media host returned an invalid response"
        raise ProblemException(
            code="MEDIA_UPSTREAM_ERROR",
            status=502,
            title="Media Upstream Error",
            detail=msg,
        )
    return line


async def _read_http_headers(
    reader: asyncio.StreamReader,
    original_host: str = "",
) -> dict[str, str]:
    """Read RFC 7230 HTTP headers until terminating CRLF with strict count and size caps."""
    raw_headers: dict[str, str] = {}
    header_count = 0
    total_header_bytes = 0
    while True:
        header_line_bytes = await _readline_bounded(reader, original_host)
        if not header_line_bytes or header_line_bytes in (b"\r\n", b"\n"):
            break
        header_count += 1
        total_header_bytes += len(header_line_bytes)
        if header_count > _MAX_HEADER_COUNT or total_header_bytes > _MAX_HEADER_BYTES:
            logger.warning(
                "Media proxy header limit exceeded: host=%s count=%d bytes=%d",
                _sanitize_log_value(original_host),
                header_count,
                total_header_bytes,
            )
            msg = "Upstream media host returned an invalid response"
            raise ProblemException(
                code="MEDIA_UPSTREAM_ERROR",
                status=502,
                title="Media Upstream Error",
                detail=msg,
            )
        header_line = header_line_bytes.decode("latin1", errors="replace").strip()
        if ":" in header_line:
            k, v = header_line.split(":", 1)
            raw_headers[k.strip().lower()] = v.strip()
    return raw_headers


def _validate_content_type_and_length(raw_headers: dict[str, str]) -> str:
    """Validate content-type is raster image and declared length is within limit."""
    content_type_raw = raw_headers.get("content-type", "")
    content_type = content_type_raw.split(";", 1)[0].strip().lower()

    if content_type not in _ALLOWED_CONTENT_TYPES:
        logger.warning(
            "Media proxy disallowed content-type: content_type=%s",
            _sanitize_log_value(content_type_raw),
        )
        msg = (
            "Disallowed media content type; "
            "only raster images (PNG, JPEG, WebP, AVIF, GIF) are allowed"
        )
        raise ProblemException(
            code="MEDIA_TYPE_DISALLOWED",
            status=415,
            title="Media Type Disallowed",
            detail=msg,
        )

    cl_header = raw_headers.get("content-length")
    if cl_header is not None:
        try:
            cl_val = int(cl_header)
            if cl_val > MAX_PROXY_BYTES:
                msg = (
                    f"Declared Content-Length {cl_val} exceeds "
                    f"maximum limit of {MAX_PROXY_BYTES} bytes"
                )
                raise ProblemException(
                    code="MEDIA_TOO_LARGE",
                    status=502,
                    title="Media Too Large",
                    detail=msg,
                )
        except ValueError:
            pass

    return content_type


__all__ = [
    "MAX_PROXY_BYTES",
    "MAX_REDIRECT_HOPS",
    "DefaultPinnedConnectionTransport",
    "MediaFetchOptions",
    "PinnedConnectionTransport",
    "PinnedTlsMediaClient",
]


class PinnedTlsMediaClient:
    """Cookieless media retrieval client pinning DNS-resolved IP literals per hop."""

    def __init__(
        self,
        transport: PinnedConnectionTransport | None = None,
        resolver: AsyncHostResolver | None = None,
        allowed_hosts: frozenset[str] | None = None,
    ) -> None:
        """Initialize client with optional socket transport and DNS resolver doubles."""
        self._transport = transport or DefaultPinnedConnectionTransport()
        self._resolver = resolver
        self._allowed_hosts = allowed_hosts

    async def fetch_media(
        self,
        pinned_ip: IPv4Address | IPv6Address,
        original_host: str,
        path_and_query: str,
        *,
        options: MediaFetchOptions | None = None,
    ) -> tuple[str, bytes]:
        """Retrieve external media payload over pinned IP socket without cookie forwarding.

        Follows up to max_redirects (default 3) HTTP 301/302/303/307/308 redirects,
        re-running DNS resolution, SSRF IP pinning, and TLS SNI verification on every hop.
        """
        opts = options or MediaFetchOptions()
        norm_scheme = opts.scheme.lower()
        effective_port = (
            opts.port
            if opts.port is not None
            else (_HTTPS_PORT if norm_scheme == "https" else _HTTP_PORT)
        )
        active_resolver = opts.resolver or self._resolver
        active_allowed = (
            opts.allowed_hosts if opts.allowed_hosts is not None else self._allowed_hosts
        )
        self._validate_initial_target(
            scheme=norm_scheme,
            host=original_host,
            port=effective_port,
            allowed_hosts=active_allowed,
        )
        host_allowlisted = is_media_host_allowlisted(original_host, allowed_hosts=active_allowed)
        ip_allowed = (
            is_allowed_split_horizon_ip(pinned_ip)
            if host_allowlisted
            else is_public_global_ip(pinned_ip)
        )
        if not ip_allowed:
            logger.warning(
                "Media proxy blocked initial_ip: host=%s ip=%s allowlisted=%s",
                _sanitize_log_value(original_host),
                _sanitize_log_value(pinned_ip),
                host_allowlisted,
            )
            msg = "Media host is blocked by egress policy"
            raise ProblemException(
                code="MEDIA_HOST_BLOCKED",
                status=403,
                title="Media Host Blocked",
                detail=msg,
            )
        initial_target = _HopTarget(
            scheme=norm_scheme,
            host=original_host,
            port=effective_port,
            path_and_query=path_and_query,
        )

        return await asyncio.wait_for(
            self._fetch_with_redirects(
                initial_ip=pinned_ip,
                initial_target=initial_target,
                resolver=active_resolver,
                allowed_hosts=active_allowed,
                max_redirects=opts.max_redirects,
            ),
            timeout=_TOTAL_TIMEOUT,
        )

    @staticmethod
    def _validate_initial_target(
        *,
        scheme: str,
        host: str,
        port: int,
        allowed_hosts: frozenset[str] | None,
    ) -> None:
        """Enforce scheme and port bounds on initial fetch_media hop."""
        host_allowlisted = is_media_host_allowlisted(host, allowed_hosts=allowed_hosts)
        if not host_allowlisted:
            if scheme != "https" or port != _HTTPS_PORT:
                msg = (
                    f"Disallowed media target {scheme}://{host}:{port}; requires HTTPS on port 443"
                )
                raise ProblemException(
                    code="INVALID_MEDIA_URL",
                    status=400,
                    title="Invalid Media URL",
                    detail=msg,
                )
            return

        if scheme not in ("https", "http") or not is_allowlisted_target_allowed(
            host,
            port,
            scheme=scheme,
            allowed_hosts=allowed_hosts,
        ):
            msg = f"Disallowed port '{port}' or scheme '{scheme}' for allowlisted host '{host}'"
            raise ProblemException(
                code="INVALID_MEDIA_URL",
                status=400,
                title="Invalid Media URL",
                detail=msg,
            )

    async def _open_hop_connection(
        self,
        pinned_ip: IPv4Address | IPv6Address,
        target: _HopTarget,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Open pinned TCP or TLS+SNI socket for the given hop target."""
        try:
            if target.scheme == "http" and isinstance(
                self._transport, DefaultPinnedConnectionTransport
            ):
                return await asyncio.wait_for(
                    asyncio.open_connection(host=str(pinned_ip), port=target.port),
                    timeout=_CONNECT_TIMEOUT,
                )
            sni_hostname = target.host if target.scheme == "https" else ""
            return await self._transport.open_connection(
                ip=str(pinned_ip),
                port=target.port,
                server_hostname=sni_hostname,
                connect_timeout=_CONNECT_TIMEOUT,
            )
        except Exception as err:
            logger.warning(
                "Media proxy connect failed: host=%s port=%d err_type=%s err=%s",
                _sanitize_log_value(target.host),
                target.port,
                type(err).__name__,
                _sanitize_log_value(err),
            )
            msg = "Failed to connect to upstream media host"
            raise ProblemException(
                code="MEDIA_UPSTREAM_ERROR",
                status=502,
                title="Media Upstream Error",
                detail=msg,
            ) from err

    async def _fetch_with_redirects(
        self,
        initial_ip: IPv4Address | IPv6Address,
        initial_target: _HopTarget,
        resolver: AsyncHostResolver | None,
        allowed_hosts: frozenset[str] | None,
        max_redirects: int,
    ) -> tuple[str, bytes]:
        """Execute bounded multi-hop retrieval re-validating SSRF policy on every redirect."""
        current_ip = initial_ip
        current_target = initial_target

        for hop_idx in range(max_redirects + 1):
            status_code, raw_headers, body_result = await self._execute_single_hop(
                current_ip, current_target
            )
            if status_code == _HTTP_OK and body_result is not None:
                return body_result

            if hop_idx >= max_redirects:
                logger.warning(
                    "Media proxy redirect limit exceeded: host=%s max=%d",
                    _sanitize_log_value(current_target.host),
                    max_redirects,
                )
                _fail_redirect_blocked("Exceeded maximum media redirects")

            next_target = _resolve_and_validate_redirect_target(
                current_target,
                raw_headers.get("location", ""),
                allowed_hosts=allowed_hosts,
            )
            current_ip = await resolve_and_select_pinned_ip(
                next_target.host,
                resolver=resolver,
                allowed_hosts=allowed_hosts,
            )
            current_target = next_target

        _fail_redirect_blocked("Exceeded maximum media redirects")  # pragma: no cover

    async def _execute_single_hop(
        self,
        pinned_ip: IPv4Address | IPv6Address,
        target: _HopTarget,
    ) -> tuple[int, dict[str, str], tuple[str, bytes] | None]:
        """Perform one cookieless HTTP GET exchange over a pinned IP connection."""
        path = (
            target.path_and_query
            if target.path_and_query.startswith("/")
            else f"/{target.path_and_query}"
        )
        if not _is_safe_ascii_request_token(path) or not _is_safe_ascii_request_token(
            target.host_header
        ):
            msg = "Media request target contains disallowed whitespace, control, or non-ASCII bytes"
            raise ProblemException(
                code="INVALID_MEDIA_URL",
                status=400,
                title="Invalid Media URL",
                detail=msg,
            )
        req_lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {target.host_header}",
            "User-Agent: Kanban-Media-Proxy/1.0",
            "Accept: image/png, image/jpeg, image/webp, image/avif, image/gif",
            "Accept-Encoding: identity",
            "Connection: close",
            "",
            "",
        ]
        req_payload = "\r\n".join(req_lines).encode("ascii")

        reader, writer = await self._open_hop_connection(pinned_ip, target)
        try:
            writer.write(req_payload)
            await asyncio.wait_for(writer.drain(), timeout=_READ_TIMEOUT)

            status_line_bytes = await _readline_bounded(reader, target.host)
            status_code = _parse_status_code(
                status_line_bytes,
                target.host,
                allow_redirects=True,
            )
            raw_headers = await _read_http_headers(reader, original_host=target.host)

            if status_code in _FOLLOWABLE_REDIRECT_CODES:
                return status_code, raw_headers, None

            content_type = _validate_content_type_and_length(raw_headers)
            is_chunked = raw_headers.get("transfer-encoding", "").lower() == "chunked"
            if is_chunked:
                body_bytes = await self._read_chunked_body(reader)
            else:
                body_bytes = await self._read_fixed_body(reader)

            if len(body_bytes) > MAX_PROXY_BYTES:
                msg = f"Payload size {len(body_bytes)} exceeds limit of {MAX_PROXY_BYTES} bytes"
                raise ProblemException(
                    code="MEDIA_TOO_LARGE",
                    status=502,
                    title="Media Too Large",
                    detail=msg,
                )

            if not _verify_magic_signature(content_type, body_bytes):
                msg = f"Payload magic bytes do not match declared content type '{content_type}'"
                raise ProblemException(
                    code="MEDIA_SIGNATURE_MISMATCH",
                    status=502,
                    title="Media Signature Mismatch",
                    detail=msg,
                )

            return status_code, raw_headers, (content_type, body_bytes)
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    async def _read_fixed_body(self, reader: asyncio.StreamReader) -> bytes:
        """Read stream body until EOF with strict MAX_PROXY_BYTES enforcement."""
        chunks: list[bytes] = []
        total_bytes = 0
        while True:
            chunk = await asyncio.wait_for(reader.read(65536), timeout=_READ_TIMEOUT)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > MAX_PROXY_BYTES:
                msg = f"Streamed payload exceeded {MAX_PROXY_BYTES} bytes"
                raise ProblemException(
                    code="MEDIA_TOO_LARGE",
                    status=502,
                    title="Media Too Large",
                    detail=msg,
                )
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    def _parse_chunk_size(size_line: bytes, remaining_budget: int) -> int:
        """Parse hex chunk length and enforce non-negative and remaining byte budget bounds."""
        chunk_size_str = size_line.decode("ascii", errors="replace").split(";")[0].strip()
        if not chunk_size_str or chunk_size_str.startswith(("+", "-")):
            logger.warning(
                "Media proxy invalid chunk size: token=%s",
                _sanitize_log_value(chunk_size_str),
            )
            msg = "Upstream media host returned an invalid response"
            raise ProblemException(
                code="MEDIA_UPSTREAM_ERROR",
                status=502,
                title="Media Upstream Error",
                detail=msg,
            )
        try:
            chunk_len = int(chunk_size_str, 16)
        except ValueError as err:
            logger.warning(
                "Media proxy invalid chunk size hex: token=%s",
                _sanitize_log_value(chunk_size_str),
            )
            msg = "Upstream media host returned an invalid response"
            raise ProblemException(
                code="MEDIA_UPSTREAM_ERROR",
                status=502,
                title="Media Upstream Error",
                detail=msg,
            ) from err

        if chunk_len > remaining_budget:
            msg = f"Chunked payload size exceeds {MAX_PROXY_BYTES} bytes"
            raise ProblemException(
                code="MEDIA_TOO_LARGE",
                status=502,
                title="Media Too Large",
                detail=msg,
            )
        return chunk_len

    @staticmethod
    async def _drain_chunk_trailers(reader: asyncio.StreamReader) -> None:
        """Consume bounded trailing headers after terminal zero-length chunk."""
        for _ in range(_MAX_TRAILER_LINES):
            trailer = await _readline_bounded(reader, "chunk-trailer")
            if not trailer or trailer in (b"\r\n", b"\n"):
                return
        logger.warning("Media proxy exceeded maximum chunk trailer lines")
        msg = "Upstream media host returned an invalid response"
        raise ProblemException(
            code="MEDIA_UPSTREAM_ERROR",
            status=502,
            title="Media Upstream Error",
            detail=msg,
        )

    async def _read_chunked_body(self, reader: asyncio.StreamReader) -> bytes:
        """Read HTTP chunked transfer-encoded body with pre-allocation bounds."""
        chunks: list[bytes] = []
        total_bytes = 0
        chunk_count = 0
        while True:
            size_line = await _readline_bounded(reader, "chunk-size")
            if not size_line:
                break
            chunk_len = self._parse_chunk_size(size_line, MAX_PROXY_BYTES - total_bytes)
            if chunk_len == 0:
                await self._drain_chunk_trailers(reader)
                break

            chunk_count += 1
            if chunk_count > _MAX_CHUNKS:
                logger.warning("Media proxy exceeded maximum chunk count: max=%d", _MAX_CHUNKS)
                msg = "Upstream media host returned an invalid response"
                raise ProblemException(
                    code="MEDIA_UPSTREAM_ERROR",
                    status=502,
                    title="Media Upstream Error",
                    detail=msg,
                )

            try:
                chunk_data = await asyncio.wait_for(
                    reader.readexactly(chunk_len), timeout=_READ_TIMEOUT
                )
            except asyncio.IncompleteReadError as err:
                msg = "Upstream media host closed connection prematurely"
                raise ProblemException(
                    code="MEDIA_UPSTREAM_ERROR",
                    status=502,
                    title="Media Upstream Error",
                    detail=msg,
                ) from err

            total_bytes += len(chunk_data)
            chunks.append(chunk_data)

            await _readline_bounded(reader, "chunk-crlf")

        return b"".join(chunks)
