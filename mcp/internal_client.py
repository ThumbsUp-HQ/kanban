# Copyright 2026 Kanban Platform Contributors
"""Authenticated internal HTTP/2 client for communication between MCP and kanban-api."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import re
import urllib.parse
from typing import TYPE_CHECKING, Any, Final, Self

import httpx

from kanban.security.service_auth import create_internal_service_auth_header
from mcp.errors import KbMcpError, McpErrorCode

if TYPE_CHECKING:
    import types

    from starlette.types import ASGIApp

    from mcp.settings import McpSettings

__all__ = [
    "KanbanApiClient",
    "encode_hierarchical_path",
    "encode_path_segment",
]

_ALLOWED_INTERNAL_PATHS: Final[frozenset[str]] = frozenset(
    {"/internal/v1/mcp/introspect", "/api/v1/internal/mcp/introspect"}
)
JWKS_PATH: Final[str] = "/oauth/jwks.json"
MAX_JWKS_RESPONSE_BYTES: Final[int] = 65_536
INTERNAL_HMAC_INTROSPECT_PATH: Final[str] = "/api/v1/internal/mcp/introspect"
STANDALONE_INTROSPECT_PATH: Final[str] = "/internal/v1/mcp/introspect"
_INTERNAL_SERVICE_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"^/(?:api/v[0-9]+/)?internal(?:/|$)",
    re.IGNORECASE,
)
_ASCII_SPACE: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F


def _has_control_chars(value: str) -> bool:
    """Return True if string contains ASCII control characters or DEL."""
    return any(ord(ch) < _ASCII_SPACE or ord(ch) == _ASCII_DEL for ch in value)


def _is_internal_service_path(candidate: str) -> bool:
    """Return True if candidate or its percent-decoded forms target an internal endpoint."""
    current = candidate
    for _ in range(3):
        if _INTERNAL_SERVICE_PATH_RE.match(current):
            return True
        decoded = urllib.parse.unquote(current)
        if decoded == current:
            break
        current = decoded
    return bool(_INTERNAL_SERVICE_PATH_RE.match(current))


def encode_path_segment(
    value: object,
    *,
    field_name: str = "identifier",
    allow_slash: bool = False,
) -> str:
    """Validate and percent-encode a single dynamic URL path segment using safe=''."""
    raw = str(value).strip() if value is not None else ""
    if not raw:
        msg = f"{field_name} must be a non-empty string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
    if _has_control_chars(raw) or raw in (".", "..") or ".." in raw:
        msg = f"Invalid {field_name}: path traversal or control characters are forbidden"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
    if not allow_slash and (
        "/" in raw or "\\" in raw or "%2f" in raw.lower() or "%5c" in raw.lower()
    ):
        msg = f"Invalid {field_name}: path separators are forbidden"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
    return urllib.parse.quote(raw, safe="")


def encode_hierarchical_path(value: object, *, field_name: str = "identifier") -> str:
    """Validate and percent-encode a slash-delimited resource path segment by segment."""
    raw = str(value).strip().lstrip("/") if value is not None else ""
    if not raw:
        msg = f"{field_name} must be a non-empty string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
    if _has_control_chars(raw) or "//" in raw or "?" in raw or "#" in raw or "\\" in raw:
        msg = f"Invalid {field_name}: unsafe path characters are forbidden"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
    encoded_segments: list[str] = []
    for seg in raw.split("/"):
        if not seg or seg in (".", "..") or ".." in seg:
            msg = f"Invalid {field_name}: empty or traversal path segment is forbidden"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
        encoded_segments.append(urllib.parse.quote(seg, safe=""))
    return "/".join(encoded_segments)


_CONNECT_TIMEOUT_S: Final[float] = 2.0
_READ_TIMEOUT_S: Final[float] = 10.0
_WRITE_TIMEOUT_S: Final[float] = 10.0
_POOL_TIMEOUT_S: Final[float] = 2.0
_DEFAULT_BODY_LIMIT_BYTES: Final[int] = 8 * 1024 * 1024  # 8 MiB

_HTTP_BAD_REQUEST: Final[int] = 400
_HTTP_NOT_FOUND: Final[int] = 404
_HTTP_CONFLICT: Final[int] = 409
_HTTP_PRECONDITION_FAILED: Final[int] = 412
_HTTP_UNPROCESSABLE_ENTITY: Final[int] = 422
_HTTP_TOO_MANY_REQUESTS: Final[int] = 429
_HTTP_SERVER_ERROR_MIN: Final[int] = 500


class KanbanApiClient:
    """Internal HTTP/2 mTLS client connecting MCP server to kanban-api."""

    def __init__(  # noqa: C901, PLR0912, PLR0913, PLR0915
        self,
        settings: McpSettings | Any = None,  # noqa: ANN401
        *,
        kanban_app: ASGIApp | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        mode: str | None = None,
        api_token: str | None = None,
        base_url: str | None = None,
    ) -> None:
        """Initialize client with mTLS, ASGI transport, or remote CLI bearer auth.

        Raises:
            ValueError: If plaintext http:// base URL is provided in mtls mode,
                or if plaintext http:// base URL is used for non-loopback hosts,
                or if kanban_app is omitted in standalone_inprocess mode.

        """
        active_mode = mode or (getattr(settings, "mode", None) if settings else None) or "mtls"
        self.mode: Final[str] = active_mode
        self.settings: Final[Any] = settings
        self.api_token: Final[str | None] = api_token or (
            getattr(settings, "api_token", None) if settings else None
        )
        self.response_body_limit_bytes: Final[int] = (
            getattr(settings, "response_body_limit_bytes", _DEFAULT_BODY_LIMIT_BYTES)
            if settings is not None
            else _DEFAULT_BODY_LIMIT_BYTES
        )

        timeout = httpx.Timeout(
            connect=_CONNECT_TIMEOUT_S,
            read=_READ_TIMEOUT_S,
            write=_WRITE_TIMEOUT_S,
            pool=_POOL_TIMEOUT_S,
        )

        if active_mode == "standalone_inprocess":
            if transport is not None:
                active_transport = transport
            elif kanban_app is not None:
                active_transport = httpx.ASGITransport(app=kanban_app)
            else:
                msg = "kanban_app or transport is required in standalone_inprocess mode"
                raise ValueError(msg)
            self._client = httpx.AsyncClient(
                transport=active_transport,
                base_url="http://localhost",
                timeout=timeout,
            )
        elif active_mode == "internal_hmac":
            self._client = self._build_internal_hmac_client(settings, transport, timeout)
        elif active_mode == "cli_remote":
            raw_base_url = (
                base_url
                or (getattr(settings, "kanban_api_base_url", None) if settings else None)
                or "http://localhost:8080"
            )
            parsed = urllib.parse.urlparse(raw_base_url)
            if not parsed.scheme:
                msg = f"Invalid base URL (missing scheme): '{raw_base_url}'"
                raise ValueError(msg)
            if parsed.scheme == "http":
                host = parsed.hostname or ""
                is_loopback = False
                if host in ("localhost", "127.0.0.1", "::1", "[::1]"):
                    is_loopback = True
                else:
                    try:
                        ip = ipaddress.ip_address(host)
                        if ip.is_loopback:
                            is_loopback = True
                    except ValueError:
                        is_loopback = False
                if not is_loopback:
                    msg = (
                        "Plaintext http:// base URL is strictly prohibited for remote hosts in "
                        f"cli_remote mode: '{raw_base_url}' "
                        "(only loopback localhost, 127.0.0.1, [::1] permitted)"
                    )
                    raise ValueError(msg)
            elif parsed.scheme != "https":
                msg = (
                    f"Unsupported base URL scheme '{parsed.scheme}' in cli_remote mode: "
                    f"'{raw_base_url}' (expected http:// for loopback or https:// for remote)"
                )
                raise ValueError(msg)

            default_headers: dict[str, str] = {}
            if self.api_token:
                default_headers["Authorization"] = f"Bearer {self.api_token}"

            if transport is not None:
                self._client = httpx.AsyncClient(
                    transport=transport,
                    base_url=raw_base_url,
                    timeout=timeout,
                    follow_redirects=False,
                    headers=default_headers,
                )
            elif kanban_app is not None:
                self._client = httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=kanban_app),
                    base_url=raw_base_url,
                    timeout=timeout,
                    follow_redirects=False,
                    headers=default_headers,
                )
            else:
                self._client = httpx.AsyncClient(
                    base_url=raw_base_url,
                    timeout=timeout,
                    follow_redirects=False,
                    headers=default_headers,
                )
        else:
            # mTLS mode
            api_url = (
                getattr(settings, "kanban_api_base_url", None) if settings else None
            ) or "https://127.0.0.1:8443"
            if api_url.startswith("http://"):
                msg = f"Plaintext http:// base URL is strictly prohibited in mtls mode: '{api_url}'"
                raise ValueError(msg)

            verify: str | bool = (
                str(settings.internal_ca_path)
                if getattr(settings, "internal_ca_path", None)
                else True
            )
            cert = (
                (str(settings.client_cert_path), str(settings.client_key_path))
                if getattr(settings, "client_cert_path", None)
                and getattr(settings, "client_key_path", None)
                else None
            )

            if transport is not None:
                self._client = httpx.AsyncClient(
                    transport=transport,
                    base_url=api_url,
                    timeout=timeout,
                )

            else:
                self._client = httpx.AsyncClient(
                    http2=True,
                    verify=verify,
                    cert=cert,
                    base_url=api_url,
                    timeout=timeout,
                )

        self._csrf_token: str | None = None
        self._close_tasks: set[asyncio.Task[None]] = set()

    @property
    def introspect_path(self) -> str:
        """Return the allowlisted internal introspection path for the active transport mode."""
        if self.mode == "internal_hmac":
            return INTERNAL_HMAC_INTROSPECT_PATH
        return STANDALONE_INTROSPECT_PATH

    @staticmethod
    def _build_internal_hmac_client(
        settings: McpSettings | Any,  # noqa: ANN401
        transport: httpx.AsyncBaseTransport | None,
        timeout: httpx.Timeout,
    ) -> httpx.AsyncClient:
        """Build the app_net-only HMAC client (http:// permitted, redirects never followed).

        Raises:
            ValueError: If the base URL has no scheme/host, an unsupported scheme, or userinfo.

        """
        raw_base_url = (
            getattr(settings, "kanban_api_base_url", None) if settings else None
        ) or "http://kanban-api:8000"
        parsed = urllib.parse.urlparse(raw_base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            msg = (
                f"Unsupported base URL in internal_hmac mode: '{raw_base_url}' "
                "(expected http:// or https:// with a host)"
            )
            raise ValueError(msg)
        if parsed.username is not None or parsed.password is not None:
            msg = "Credentials embedded in the kanban-api base URL are forbidden"
            raise ValueError(msg)
        if transport is not None:
            return httpx.AsyncClient(
                transport=transport,
                base_url=raw_base_url,
                timeout=timeout,
                follow_redirects=False,
            )
        verify: str | bool = (
            str(settings.internal_ca_path)
            if parsed.scheme == "https" and getattr(settings, "internal_ca_path", None)
            else True
        )
        return httpx.AsyncClient(
            verify=verify,
            base_url=raw_base_url,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        )

    async def fetch_jwks(self) -> object:
        """GET the public OAuth JWKS document from kanban-api (bounded, no redirects).

        Raises:
            KbMcpError: On transport failure, non-200 status, oversize body, or bad JSON.

        """
        try:
            resp = await self._client.send(
                self._client.build_request("GET", JWKS_PATH), stream=True, follow_redirects=False
            )
        except httpx.TransportError as exc:
            msg = f"Upstream communication failure: {exc}"
            raise KbMcpError(McpErrorCode.UPSTREAM_UNAVAILABLE, msg) from exc
        try:
            if resp.status_code != httpx.codes.OK:
                msg = f"JWKS endpoint returned HTTP {resp.status_code}"
                raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg)
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > MAX_JWKS_RESPONSE_BYTES:
                    msg = "JWKS response exceeds size limit"
                    raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg)
                chunks.append(chunk)
        finally:
            await resp.aclose()
        try:
            return json.loads(b"".join(chunks).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            msg = "JWKS response is not valid JSON"
            raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg) from exc

    async def aclose(self) -> None:
        """Close the underlying HTTP client session and connections."""
        await self._client.aclose()

    def close(self) -> None:
        """Close the underlying HTTP client session synchronously."""
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(self.aclose())
            self._close_tasks.add(task)
            task.add_done_callback(self._close_tasks.discard)
        except RuntimeError:
            asyncio.run(self.aclose())

    async def __aenter__(self) -> Self:
        """Async context manager entry."""
        await self._client.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: types.TracebackType | None,
    ) -> None:
        """Async context manager exit."""
        await self._client.__aexit__(exc_type, exc_val, exc_tb)

    async def _ensure_csrf_token(
        self, req_headers: dict[str, str], method: str, path: str = ""
    ) -> None:
        if self.mode == "cli_remote":
            return
        unsafe_methods = ("POST", "PUT", "PATCH", "DELETE")
        if (
            method.upper() not in unsafe_methods
            or _is_internal_service_path(path)
            or "X-CSRF-Token" in req_headers
        ):
            return
        if self._csrf_token is None:
            try:
                csrf_resp = await self._client.get("/api/v1/auth/session")
                if csrf_resp.status_code == httpx.codes.OK:
                    data = csrf_resp.json()
                    if isinstance(data, dict) and "csrf_token" in data:
                        self._csrf_token = str(data["csrf_token"])
                        self._client.cookies.set("__Host-kb_csrf", self._csrf_token)
            except (httpx.HTTPError, ValueError):
                pass
        if self._csrf_token:
            req_headers["X-CSRF-Token"] = self._csrf_token

    @staticmethod
    def _validate_request_path(path: str, *, allow_internal: bool) -> None:
        """Reject traversal, query/fragment smuggling, control chars, and internal paths."""
        if not path or not path.startswith("/"):
            msg = "Request path must be a non-empty path starting with '/'"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path")
        if (
            _has_control_chars(path)
            or ".." in path
            or "//" in path
            or "?" in path
            or "#" in path
            or "\\" in path
        ):
            msg = (
                "Request path contains forbidden traversal, query, fragment, or control characters"
            )
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path")

        for seg in path.split("/")[1:]:
            decoded_seg = urllib.parse.unquote(seg)
            if (
                decoded_seg in (".", "..")
                or ".." in decoded_seg
                or _has_control_chars(decoded_seg)
                or "\\" in decoded_seg
            ):
                msg = "Request path segment contains forbidden traversal or control characters"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path")

        if allow_internal:
            if path not in _ALLOWED_INTERNAL_PATHS:
                msg = f"Internal service path '{path}' is not allowlisted"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path")
        elif _is_internal_service_path(path):
            msg = "Internal service endpoints cannot be invoked via public API request()"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path")
        elif not path.startswith("/api/v1/"):
            msg = "Public API request() paths must start with '/api/v1/'"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path")

    def _verify_built_request(
        self,
        req: httpx.Request,
        intended_path: str,
        *,
        allow_internal: bool,
    ) -> None:
        """Verify httpx did not normalize, split, or redirect the built request URL path."""
        base_url = self._client.base_url
        if (req.url.scheme, req.url.host, req.url.port) != (
            base_url.scheme,
            base_url.host,
            base_url.port,
        ):
            msg = "Constructed request origin does not match configured base URL"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path")

        base_path = base_url.path.rstrip("/")
        raw_path_bytes = req.url.raw_path.split(b"?", 1)[0]
        try:
            actual_raw_path = raw_path_bytes.decode("ascii", errors="strict")
        except UnicodeDecodeError as exc:
            msg = "Constructed request raw path contains non-ASCII bytes"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path") from exc

        expected_url_path = f"{base_path}{urllib.parse.unquote(intended_path)}"
        if (
            urllib.parse.unquote(actual_raw_path) != req.url.path
            or req.url.path != expected_url_path
            or req.url.fragment
        ):
            msg = "Constructed request URL path does not match intended path"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path")

        rel_path = (
            req.url.path[len(base_path) :]
            if base_path and req.url.path.startswith(base_path)
            else req.url.path
        )
        if not allow_internal:
            if _is_internal_service_path(rel_path) or _is_internal_service_path(req.url.path):
                msg = "Internal service path is forbidden on public API request()"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path")
            if not rel_path.startswith("/api/v1/"):
                msg = "Constructed public API request path must start with '/api/v1/'"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="path")

    async def request(  # noqa: PLR0913
        self,
        method: str,
        path: str,
        *,
        subject_token: str | None = None,
        mcp_session_id: str | None = None,
        json_data: object = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout_s: float | None = None,
    ) -> object:
        """Send authenticated request to /api/v1/* endpoints (never /internal/*)."""
        return await self._execute_request(
            method,
            path,
            allow_internal=False,
            subject_token=subject_token,
            mcp_session_id=mcp_session_id,
            json_data=json_data,
            params=params,
            headers=headers,
            timeout_s=timeout_s,
        )

    async def internal_request(  # noqa: PLR0913
        self,
        method: str,
        path: str,
        *,
        subject_token: str | None = None,
        mcp_session_id: str | None = None,
        json_data: object = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout_s: float | None = None,
    ) -> object:
        """Send authenticated request strictly to allowlisted /internal/v1/* endpoints."""
        return await self._execute_request(
            method,
            path,
            allow_internal=True,
            subject_token=subject_token,
            mcp_session_id=mcp_session_id,
            json_data=json_data,
            params=params,
            headers=headers,
            timeout_s=timeout_s,
        )

    @staticmethod
    def _apply_context_scope_headers(req_headers: dict[str, str]) -> None:
        """Forward active MCP session and connection scope headers if present."""
        from mcp.context import get_current_mcp_context  # noqa: PLC0415

        ctx = get_current_mcp_context()
        if ctx is None:
            return
        if ctx.session_id and "X-KB-MCP-Session" not in req_headers:
            req_headers["X-KB-MCP-Session"] = ctx.session_id
        scope = ctx.connection_scope
        if scope is None:
            return
        if scope.workspace_slug or scope.workspace_id:
            req_headers.setdefault(
                "X-KB-Scope-Workspace", str(scope.workspace_slug or scope.workspace_id)
            )
        if scope.project_key or scope.project_id:
            req_headers.setdefault("X-KB-Scope-Project", str(scope.project_key or scope.project_id))
        if scope.is_global:
            req_headers.setdefault("X-KB-Scope-Global", "true")

    async def _build_request_headers(
        self,
        method: str,
        path: str,
        *,
        subject_token: str | None,
        mcp_session_id: str | None,
        headers: dict[str, str] | None,
    ) -> dict[str, str]:
        """Assemble identity, CSRF, session, and scope headers for upstream requests."""
        req_headers = dict(headers or {})
        if subject_token:
            req_headers["X-KB-Subject-Token"] = subject_token
            if self.mode == "cli_remote":
                req_headers["Authorization"] = f"Bearer {subject_token}"
        elif (
            self.mode == "cli_remote"
            and self.api_token
            and "Authorization" not in req_headers
            and "authorization" not in req_headers
        ):
            req_headers["Authorization"] = f"Bearer {self.api_token}"

        if mcp_session_id:
            req_headers["X-KB-MCP-Session"] = mcp_session_id

        await self._ensure_csrf_token(req_headers, method, path)
        self._apply_context_scope_headers(req_headers)
        return req_headers

    async def _execute_request(  # noqa: PLR0913
        self,
        method: str,
        path: str,
        *,
        allow_internal: bool,
        subject_token: str | None = None,
        mcp_session_id: str | None = None,
        json_data: object = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout_s: float | None = None,
    ) -> object:
        """Send authenticated internal request with path validation and error mapping."""
        self._validate_request_path(path, allow_internal=allow_internal)
        req_headers = await self._build_request_headers(
            method,
            path,
            subject_token=subject_token,
            mcp_session_id=mcp_session_id,
            headers=headers,
        )

        try:
            req = self._client.build_request(
                method,
                path,
                json=json_data,
                params=params,
                headers=req_headers,
                timeout=(
                    httpx.Timeout(
                        connect=_CONNECT_TIMEOUT_S,
                        read=timeout_s,
                        write=_WRITE_TIMEOUT_S,
                        pool=_POOL_TIMEOUT_S,
                    )
                    if timeout_s is not None
                    else httpx.USE_CLIENT_DEFAULT
                ),
            )
            self._verify_built_request(req, path, allow_internal=allow_internal)
            if (
                self.mode in ("standalone_inprocess", "internal_hmac")
                and "x-kb-internal-auth" not in req.headers
            ):
                query_str = req.url.query.decode("ascii") if req.url.query else ""
                signed_target = f"{req.url.path}?{query_str}" if query_str else req.url.path
                req.headers["X-KB-Internal-Auth"] = create_internal_service_auth_header(
                    principal="mcp-gateway",
                    method=req.method,
                    path=signed_target,
                    body_bytes=req.content,
                )
            resp = await self._client.send(req, stream=True)
        except httpx.TransportError as exc:
            msg = f"Upstream communication failure: {exc}"
            raise KbMcpError(McpErrorCode.UPSTREAM_UNAVAILABLE, msg) from exc

        body_chunks: list[bytes] = []
        total_bytes = 0
        try:
            async for chunk in resp.aiter_bytes():
                total_bytes += len(chunk)
                if total_bytes > self.response_body_limit_bytes:
                    await resp.aclose()
                    msg = (
                        f"Response body size ({total_bytes} bytes) exceeds limit of "
                        f"{self.response_body_limit_bytes} bytes"
                    )
                    raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg)
                body_chunks.append(chunk)
        finally:
            await resp.aclose()

        body_bytes = b"".join(body_chunks)

        if resp.status_code >= _HTTP_BAD_REQUEST:
            self._map_upstream_error(resp.status_code, body_bytes)

        if not body_bytes:
            return None

        try:
            return json.loads(body_bytes.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return body_bytes.decode("utf-8", errors="replace")

    def _map_upstream_error(self, status_code: int, body_bytes: bytes) -> None:
        """Map RFC 7807 problem details or raw HTTP error status to McpErrorCode."""
        problem: dict[str, Any] = {}
        if body_bytes:
            with contextlib.suppress(json.JSONDecodeError, UnicodeDecodeError):
                loaded = json.loads(body_bytes.decode("utf-8"))
                if isinstance(loaded, dict):
                    problem = loaded

        prob_type = str(problem.get("type", ""))
        prob_title = str(problem.get("title", ""))
        prob_detail = str(problem.get("detail", ""))
        prob_code = str(problem.get("code", ""))
        prob_hint = problem.get("hint")
        prob_candidates = problem.get("candidates")
        error_message = prob_detail or prob_title or f"Upstream returned HTTP {status_code}"

        mapped_code = self._resolve_error_code(status_code, prob_type, prob_code)
        hint_str = str(prob_hint) if prob_hint is not None else None
        extra_layer = problem.get("layer") or (
            problem["extra"].get("layer") if isinstance(problem.get("extra"), dict) else None
        )
        if extra_layer:
            layer_text = f"layer: {extra_layer}"
            hint_str = f"{hint_str} ({layer_text})" if hint_str else layer_text

        candidates_list = (
            [dict(c) for c in prob_candidates] if isinstance(prob_candidates, list) else None
        )
        prob_blockers = problem.get("blockers")
        blockers_list = [str(b) for b in prob_blockers] if isinstance(prob_blockers, list) else None
        extra_dict: dict[str, Any] = {}
        if "unauthorized_mentions" in problem:
            extra_dict["unauthorized_mentions"] = problem["unauthorized_mentions"]
        for secret_key in ("rule_id", "secret_kind", "line", "fingerprint"):
            if secret_key in problem:
                extra_dict[secret_key] = problem[secret_key]
            elif isinstance(problem.get("extra"), dict) and secret_key in problem["extra"]:
                extra_dict[secret_key] = problem["extra"][secret_key]

        enriched = self._enrich_progressive_disclosure(mapped_code, problem, hint_str, extra_dict)
        raise KbMcpError(
            mapped_code,
            error_message,
            hint=hint_str,
            candidates=candidates_list,
            blockers=blockers_list,
            extra=extra_dict or None,
            field=enriched["field"],
            fix_hint=enriched["fix_hint"],
            cli_example=enriched["cli_example"],
            valid_options=enriched["valid_options"],
            did_you_mean=enriched["did_you_mean"],
            closest_match=enriched["closest_match"],
        )

    @staticmethod
    def _enrich_progressive_disclosure(  # noqa: C901, PLR0912
        mapped_code: McpErrorCode,
        problem: dict[str, Any],
        hint_str: str | None,
        extra_dict: dict[str, Any],
    ) -> dict[str, Any]:
        """Extract and synthesize self-correcting progressive disclosure error fields."""
        fix_hint = problem.get("fix_hint") or hint_str
        cli_example = problem.get("cli_example")
        raw_options = (
            problem.get("valid_options")
            or problem.get("valid_states")
            or (
                problem["extra"].get("valid_states")
                if isinstance(problem.get("extra"), dict)
                else None
            )
        )
        valid_options = list(raw_options) if isinstance(raw_options, (list, tuple)) else None
        raw_mean = problem.get("did_you_mean")
        did_you_mean = list(raw_mean) if isinstance(raw_mean, (list, tuple)) else None
        raw_closest = problem.get("closest_match")
        closest_match = [dict(c) for c in raw_closest] if isinstance(raw_closest, list) else None

        if mapped_code == McpErrorCode.INVALID_TRANSITION and valid_options:
            opts_str = ", ".join(str(s) for s in valid_options)
            fix_hint = fix_hint or f"Allowed target states: {opts_str}"
            first_opt = valid_options[0]
            cli_example = cli_example or (
                f'kanban-cli-agent transition_ticket --identifier="<key>" --to-state="{first_opt}"'
            )
        elif mapped_code == McpErrorCode.FEATURE_DISABLED:
            fix_hint = fix_hint or (
                "This optional feature is disabled in workspace or project settings. "
                "Re-enable it via configure_workspace or architect_project."
            )
            cli_example = cli_example or (
                'kanban-cli-admin configure_workspace --action=get --lod="full"'
            )
        elif mapped_code == McpErrorCode.CONFLICT_ETAG:
            current_etag = (
                problem.get("current_etag") or problem.get("etag") or problem.get("fresh_etag")
            )
            if current_etag:
                extra_dict["current_etag"] = str(current_etag)
                fix_hint = (
                    fix_hint or f"Concurrency conflict. Retry with current ETag: {current_etag}"
                )
                cli_example = cli_example or (
                    'kanban-cli-agent update_ticket --identifier="<key>" '
                    f'--if-match="{current_etag}"'
                )
        elif mapped_code == McpErrorCode.ALREADY_PROMOTED:
            target_doc = (
                problem.get("target_doc_key")
                or problem.get("doc_key")
                or problem.get("promoted_to_doc_id")
            )
            if target_doc:
                extra_dict["target_doc_key"] = str(target_doc)
                fix_hint = fix_hint or (
                    f"Sticky has already been promoted to Doc '{target_doc}'. Use update instead."
                )
                cli_example = cli_example or f'kanban-cli-docs update --id="{target_doc}"'
        elif mapped_code in (
            McpErrorCode.SECRET_DETECTED_IN_PAYLOAD,
            McpErrorCode.SECRET_DETECTED_PUSH_PROTECTION,
        ):
            fix_hint = fix_hint or (
                "Remove sensitive credentials, tokens, or private keys before submission."
            )
        elif mapped_code == McpErrorCode.LEMMA_PROOF_FAILED:
            fix_hint = fix_hint or (
                "Inspect failing lemma predicates and stale_reasons with action='lemma_status' "
                "at lod='standard', or run offline verification via kanban-agent validate-lemmas."
            )
            cli_example = cli_example or (
                "kanban-cli-admin manage_access_policies --action=lemma_status --lod=standard"
            )
        elif mapped_code == McpErrorCode.DELEGATION_ATTENUATION_VIOLATION:
            fix_hint = fix_hint or (
                "Delegated credentials can only narrow parent workspace, project, "
                "capability_mask, allowed_tools, and TTL bounds (AMEP I1..I6)."
            )
            cli_example = cli_example or (
                "kanban-cli-admin manage_access_policies --action=inspect "
                "--object=KAN-1 --lod=summary"
            )
        elif mapped_code == McpErrorCode.AAL2_REQUIRED:
            fix_hint = fix_hint or (
                "Complete AAL2 multi-factor step-up authentication (Passkey or TOTP) or use a "
                "verified admin-surface kb_adm_* credential."
            )
        elif mapped_code in (McpErrorCode.NOT_FOUND, McpErrorCode.SECTION_NOT_FOUND):
            if not fix_hint:
                fix_hint = (
                    "Verify identifier or use search tool to discover valid entities."
                    if mapped_code == McpErrorCode.NOT_FOUND
                    else "Verify section heading or inspect document structure."
                )
            if not cli_example:
                ident = (
                    problem.get("identifier")
                    or problem.get("id")
                    or problem.get("key")
                    or problem.get("doc_id")
                    or problem.get("ticket_id")
                )
                safe_ident = str(ident).replace('"', '\\"') if ident else ""
                if mapped_code == McpErrorCode.SECTION_NOT_FOUND:
                    cli_example = (
                        f'kanban-cli-docs read --id="{safe_ident}"'
                        if safe_ident
                        else 'kanban-cli-docs search --query=""'
                    )
                else:
                    cli_example = (
                        f'kanban-cli-agent search_tickets --query="{safe_ident}"'
                        if safe_ident
                        else 'kanban-cli-agent search_tickets --query=""'
                    )

        return {
            "field": str(problem["field"]) if "field" in problem else None,
            "fix_hint": str(fix_hint) if fix_hint is not None else None,
            "cli_example": str(cli_example) if cli_example is not None else None,
            "valid_options": valid_options,
            "did_you_mean": did_you_mean,
            "closest_match": closest_match,
        }

    @staticmethod
    def _resolve_conflict_code(prob_type: str, prob_code: str) -> McpErrorCode:
        if prob_type.endswith("etag-mismatch"):
            return McpErrorCode.CONFLICT_ETAG
        conflict_map: dict[str, McpErrorCode] = {
            "AMBIGUOUS_IDENTIFIER": McpErrorCode.AMBIGUOUS_IDENTIFIER,
            "ALREADY_PROMOTED": McpErrorCode.ALREADY_PROMOTED,
            "LINK_TYPE_NOT_ALLOWED": McpErrorCode.LINK_TYPE_NOT_ALLOWED,
            "MENTION_ACCESS_WARNING": McpErrorCode.MENTION_ACCESS_WARNING,
            "LINK_NOT_FLAGGED": McpErrorCode.LINK_NOT_FLAGGED,
            "CREATOR_UNCHANGED": McpErrorCode.CREATOR_UNCHANGED,
            "NOT_ARCHIVED": McpErrorCode.NOT_ARCHIVED,
            "LOCKOUT_PREVENTED": McpErrorCode.LOCKOUT_PREVENTED,
            "PLAN_STALE": McpErrorCode.PLAN_STALE,
            "STATE_IN_USE": McpErrorCode.STATE_IN_USE,
            "PRIORITY_IN_USE": McpErrorCode.PRIORITY_IN_USE,
            "INVALID_TRANSITION": McpErrorCode.INVALID_TRANSITION,
            "INVALID_CYCLE_TRANSITION": McpErrorCode.INVALID_TRANSITION,
            "OPEN_CHILD_BLOCKERS": McpErrorCode.OPEN_CHILD_BLOCKERS,
            "REWORK_LOOP_LIMIT_EXCEEDED": McpErrorCode.REWORK_LOOP_LIMIT_EXCEEDED,
            "TRANSITION_HELD": McpErrorCode.TRANSITION_HELD,
            "TRANSITION_PENDING": McpErrorCode.TRANSITION_PENDING,
            "GROUP_CYCLE_REJECTED": McpErrorCode.GROUP_CYCLE_REJECTED,
            "GROUP_DEPTH_EXCEEDED": McpErrorCode.GROUP_DEPTH_EXCEEDED,
        }
        if prob_code in conflict_map:
            return conflict_map[prob_code]
        if prob_type.endswith("mention-access-warning"):
            return McpErrorCode.MENTION_ACCESS_WARNING
        for name, code in conflict_map.items():
            if prob_type.endswith(name.lower().replace("_", "-")):
                return code
        return McpErrorCode.VALIDATION_FAILED

    @staticmethod
    def _resolve_error_code(
        status_code: int,
        prob_type: str,
        prob_code: str = "",
    ) -> McpErrorCode:
        """Determine McpErrorCode from HTTP status and problem type."""
        code_map: dict[str, McpErrorCode] = {
            "AAL2_REQUIRED": McpErrorCode.AAL2_REQUIRED,
            "AAL2_STALE": McpErrorCode.AAL2_REQUIRED,
            "MFA_ENROLLMENT_REQUIRED": McpErrorCode.AAL2_REQUIRED,
            "FORBIDDEN": McpErrorCode.INSUFFICIENT_PERMISSION,
            "INSUFFICIENT_PERMISSION": McpErrorCode.INSUFFICIENT_PERMISSION,
            "INSUFFICIENT_CAPABILITY": McpErrorCode.INSUFFICIENT_PERMISSION,
            "DELEGATION_ATTENUATION_VIOLATION": McpErrorCode.DELEGATION_ATTENUATION_VIOLATION,
            "DELEGATION_CHAIN_REVOKED": McpErrorCode.TOKEN_EXPIRED_OR_REVOKED,
            "LEMMA_PROOF_FAILED": McpErrorCode.LEMMA_PROOF_FAILED,
            "UNKNOWN_SECURITY_LEMMA": McpErrorCode.VALIDATION_FAILED,
            "INVALID_PROOF_RECEIPT": McpErrorCode.VALIDATION_FAILED,
            "PROBE_CONCURRENCY_LIMIT": McpErrorCode.RATE_LIMITED,
            "MODULES_DISABLED": McpErrorCode.MODULES_DISABLED,
            "FEATURE_DISABLED": McpErrorCode.FEATURE_DISABLED,
            "SECTION_NOT_FOUND": McpErrorCode.SECTION_NOT_FOUND,
            "TARGET_NOT_FOUND": McpErrorCode.NOT_FOUND,
            "SOURCE_NOT_FOUND": McpErrorCode.NOT_FOUND,
            "ALREADY_PROMOTED": McpErrorCode.ALREADY_PROMOTED,
            "LINK_TYPE_NOT_ALLOWED": McpErrorCode.LINK_TYPE_NOT_ALLOWED,
            "MENTION_ACCESS_WARNING": McpErrorCode.MENTION_ACCESS_WARNING,
            "SELF_LINK": McpErrorCode.VALIDATION_FAILED,
            "CREATOR_NOT_ELIGIBLE": McpErrorCode.CREATOR_NOT_ELIGIBLE,
            "LINK_NOT_FLAGGED": McpErrorCode.LINK_NOT_FLAGGED,
            "CREATOR_UNCHANGED": McpErrorCode.CREATOR_UNCHANGED,
            "NOT_ARCHIVED": McpErrorCode.NOT_ARCHIVED,
            "CONFIRM_PHRASE_MISMATCH": McpErrorCode.CONFIRM_PHRASE_MISMATCH,
            "LOCKOUT_PREVENTED": McpErrorCode.LOCKOUT_PREVENTED,
            "KEY_SCOPE_VIOLATION": McpErrorCode.KEY_SCOPE_VIOLATION,
            "CONNECTION_SCOPE_VIOLATION": McpErrorCode.CONNECTION_SCOPE_VIOLATION,
            "CONFLICTING_SCOPE_HEADERS": McpErrorCode.CONFLICTING_SCOPE_HEADERS,
            "NO_STARTED_STATE": McpErrorCode.NO_STARTED_STATE,
            "USE_COMPLETE_WORK": McpErrorCode.USE_COMPLETE_WORK,
            "OPEN_CHILD_BLOCKERS": McpErrorCode.OPEN_CHILD_BLOCKERS,
            "QA_VERDICT_NOT_READY": McpErrorCode.QA_VERDICT_NOT_READY,
            "REWORK_LOOP_LIMIT_EXCEEDED": McpErrorCode.REWORK_LOOP_LIMIT_EXCEEDED,
            "INVALID_TRANSITION": McpErrorCode.INVALID_TRANSITION,
            "TRANSITION_HELD": McpErrorCode.TRANSITION_HELD,
            "TRANSITION_PENDING": McpErrorCode.TRANSITION_PENDING,
            "GROUP_CYCLE_REJECTED": McpErrorCode.GROUP_CYCLE_REJECTED,
            "GROUP_DEPTH_EXCEEDED": McpErrorCode.GROUP_DEPTH_EXCEEDED,
            "CONFIRMATION_TOKEN_INVALID_OR_EXPIRED": (
                McpErrorCode.CONFIRMATION_TOKEN_INVALID_OR_EXPIRED
            ),
            "TOKEN_CALLER_MISMATCH": McpErrorCode.TOKEN_CALLER_MISMATCH,
            "TOKEN_TARGET_MISMATCH": McpErrorCode.TOKEN_TARGET_MISMATCH,
            "BLAST_RADIUS_CHANGED": McpErrorCode.BLAST_RADIUS_CHANGED,
            "SOFT_TRASH_REQUIRED_FIRST": McpErrorCode.SOFT_TRASH_REQUIRED_FIRST,
            "SERVER_ADMIN_REQUIRED": McpErrorCode.SERVER_ADMIN_REQUIRED,
            "SECRET_DETECTED_IN_PAYLOAD": McpErrorCode.SECRET_DETECTED_IN_PAYLOAD,
            "SECRET_DETECTED_PUSH_PROTECTION": McpErrorCode.SECRET_DETECTED_PUSH_PROTECTION,
        }
        if prob_code in code_map:
            return code_map[prob_code]

        suffix_map: dict[str, McpErrorCode] = {
            "secret-detected-in-payload": McpErrorCode.SECRET_DETECTED_IN_PAYLOAD,
            "secret-detected-push-protection": McpErrorCode.SECRET_DETECTED_PUSH_PROTECTION,
            "delegation-attenuation-violation": McpErrorCode.DELEGATION_ATTENUATION_VIOLATION,
            "delegation-chain-revoked": McpErrorCode.TOKEN_EXPIRED_OR_REVOKED,
            "lemma-proof-failed": McpErrorCode.LEMMA_PROOF_FAILED,
            "unknown-security-lemma": McpErrorCode.VALIDATION_FAILED,
            "invalid-proof-receipt": McpErrorCode.VALIDATION_FAILED,
            "probe-concurrency-limit": McpErrorCode.RATE_LIMITED,
            "aal2-required": McpErrorCode.AAL2_REQUIRED,
            "aal2-stale": McpErrorCode.AAL2_REQUIRED,
            "mfa-enrollment-required": McpErrorCode.AAL2_REQUIRED,
            "insufficient-capability": McpErrorCode.INSUFFICIENT_PERMISSION,
            "insufficient-permission": McpErrorCode.INSUFFICIENT_PERMISSION,
            "modules-disabled": McpErrorCode.MODULES_DISABLED,
            "feature-disabled": McpErrorCode.FEATURE_DISABLED,
            "section-not-found": McpErrorCode.SECTION_NOT_FOUND,
            "already-promoted": McpErrorCode.ALREADY_PROMOTED,
            "link-type-not-allowed": McpErrorCode.LINK_TYPE_NOT_ALLOWED,
            "mention-access-warning": McpErrorCode.MENTION_ACCESS_WARNING,
            "creator-not-eligible": McpErrorCode.CREATOR_NOT_ELIGIBLE,
            "link-not-flagged": McpErrorCode.LINK_NOT_FLAGGED,
            "creator-unchanged": McpErrorCode.CREATOR_UNCHANGED,
            "not-archived": McpErrorCode.NOT_ARCHIVED,
            "confirm-phrase-mismatch": McpErrorCode.CONFIRM_PHRASE_MISMATCH,
            "lockout-prevented": McpErrorCode.LOCKOUT_PREVENTED,
            "no-started-state": McpErrorCode.NO_STARTED_STATE,
            "use-complete-work": McpErrorCode.USE_COMPLETE_WORK,
            "open-child-blockers": McpErrorCode.OPEN_CHILD_BLOCKERS,
            "qa-verdict-not-ready": McpErrorCode.QA_VERDICT_NOT_READY,
            "rework-loop-limit-exceeded": McpErrorCode.REWORK_LOOP_LIMIT_EXCEEDED,
            "invalid-transition": McpErrorCode.INVALID_TRANSITION,
            "transition-held": McpErrorCode.TRANSITION_HELD,
            "group-cycle-rejected": McpErrorCode.GROUP_CYCLE_REJECTED,
            "group-depth-exceeded": McpErrorCode.GROUP_DEPTH_EXCEEDED,
            "confirmation-token-invalid-or-expired": (
                McpErrorCode.CONFIRMATION_TOKEN_INVALID_OR_EXPIRED
            ),
            "token-caller-mismatch": McpErrorCode.TOKEN_CALLER_MISMATCH,
            "token-target-mismatch": McpErrorCode.TOKEN_TARGET_MISMATCH,
            "blast-radius-changed": McpErrorCode.BLAST_RADIUS_CHANGED,
            "soft-trash-required-first": McpErrorCode.SOFT_TRASH_REQUIRED_FIRST,
            "server-admin-required": McpErrorCode.SERVER_ADMIN_REQUIRED,
        }
        for suffix, err_code in suffix_map.items():
            if prob_type.endswith(suffix):
                return err_code

        direct_map = {
            _HTTP_NOT_FOUND: McpErrorCode.NOT_FOUND,
            _HTTP_PRECONDITION_FAILED: McpErrorCode.CONFLICT_ETAG,
            _HTTP_UNPROCESSABLE_ENTITY: McpErrorCode.VALIDATION_FAILED,
            _HTTP_TOO_MANY_REQUESTS: McpErrorCode.RATE_LIMITED,
        }
        if status_code in direct_map:
            return direct_map[status_code]
        if status_code == _HTTP_CONFLICT:
            return KanbanApiClient._resolve_conflict_code(prob_type, prob_code)
        if status_code >= _HTTP_SERVER_ERROR_MIN:
            return McpErrorCode.UPSTREAM_UNAVAILABLE
        return McpErrorCode.UPSTREAM_ERROR
