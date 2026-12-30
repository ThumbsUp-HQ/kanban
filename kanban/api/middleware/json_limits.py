# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Pure ASGI middleware enforcing body size, JSON depth, keys, and surrogates (KB-P3-AUDIT-11)."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Final

from starlette.responses import Response

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

DEFAULT_MAX_BODY_BYTES: Final[int] = 2 * 1024 * 1024  # 2 MiB
ICON_MAX_BODY_BYTES: Final[int] = 2 * 1024 * 1024 + 65_536  # 2 MiB + 64 KiB multipart overhead
LARGE_UPLOAD_MAX_BODY_BYTES: Final[int] = 25 * 1024 * 1024  # 25 MiB
# Matches MAX_RESTORE_UPLOAD_BYTES (512 MiB) + MULTIPART_FORM_OVERHEAD_BYTES (64 KiB).
BACKUP_UPLOAD_MAX_BODY_BYTES: Final[int] = 512 * 1024 * 1024 + 65_536
MAX_JSON_DEPTH: Final[int] = 32
MAX_JSON_KEYS: Final[int] = 5000

_ICON_UPLOAD_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"^/api/v1/(?:(?:workspaces|projects)/[^/]+/icon|auth/me/avatar)$"
)
_LARGE_UPLOAD_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"^/api/v1/(?:"
    r"(?:projects|issues)/[^/]+/attachments"
    r"|attachments/upload"
    r"|admin/imports/(?:plane|jira|github|linear)"
    r"|admin/import/plane/(?:preview|execute)"
    r")$"
)
_BACKUP_UPLOAD_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"^/api/v1/admin/standalone/(?:restore|backup/verify)$"
)
_ENCODED_DOT_DOT_RE: Final[re.Pattern[str]] = re.compile(r"(?:%2e%2e|%2e\.|\.%2e)", re.IGNORECASE)
_CONTENT_LENGTH_RE: Final[re.Pattern[str]] = re.compile(r"[0-9]+")
_JSON_MEDIA_TYPES: Final[frozenset[str]] = frozenset(
    {"application/json", "text/json", "application/x-json"}
)

SURROGATE_MIN: Final[int] = 0xD800
SURROGATE_MAX: Final[int] = 0xDFFF


class JsonLimitError(Exception):
    """Base class for JSON limits errors."""

    def __init__(self, code: str, title: str, status: int, detail: str) -> None:
        """Initialize error details."""
        super().__init__(detail)
        self.code = code
        self.title = title
        self.status = status
        self.detail = detail


class PayloadTooLargeLimitError(JsonLimitError):
    """Request body exceeds byte size ceiling."""

    def __init__(self, detail: str) -> None:
        """Initialize 413 Payload Too Large error."""
        super().__init__(
            code="PAYLOAD_TOO_LARGE",
            title="Payload Too Large",
            status=413,
            detail=detail,
        )


class JsonSurrogateLimitError(JsonLimitError):
    """JSON payload contains forbidden UTF-16 lone surrogate character."""

    def __init__(self, detail: str) -> None:
        """Initialize 422 Invalid UTF-8 Surrogate error."""
        super().__init__(
            code="INVALID_UTF8_SURROGATE",
            title="Invalid UTF-8 Surrogate",
            status=422,
            detail=detail,
        )


class JsonDepthLimitError(JsonLimitError):
    """JSON nesting depth exceeds ceiling."""

    def __init__(self, detail: str) -> None:
        """Initialize 422 JSON Depth Exceeded error."""
        super().__init__(
            code="JSON_DEPTH_EXCEEDED",
            title="JSON Depth Exceeded",
            status=422,
            detail=detail,
        )


class JsonKeysLimitError(JsonLimitError):
    """JSON total object keys count exceeds ceiling."""

    def __init__(self, detail: str) -> None:
        """Initialize 422 JSON Keys Exceeded error."""
        super().__init__(
            code="JSON_KEYS_EXCEEDED",
            title="JSON Keys Exceeded",
            status=422,
            detail=detail,
        )


class JsonSyntaxLimitError(JsonLimitError):
    """JSON syntax decode error."""

    def __init__(self, detail: str) -> None:
        """Initialize 422 Invalid JSON syntax error."""
        super().__init__(
            code="INVALID_JSON",
            title="Invalid JSON",
            status=422,
            detail=detail,
        )


class InvalidHeaderLimitError(JsonLimitError):
    """Request headers are malformed or conflicting (e.g. duplicate Content-Type)."""

    def __init__(self, detail: str) -> None:
        """Initialize 400 Invalid Header error."""
        super().__init__(
            code="INVALID_HEADER",
            title="Invalid Request Header",
            status=400,
            detail=detail,
        )


def _has_path_traversal(path: str) -> bool:
    """Return True if path contains a '..' segment or percent-encoded dot-dot sequence."""
    return ".." in path.split("/") or _ENCODED_DOT_DOT_RE.search(path) is not None


def is_large_upload_path(path: str) -> bool:
    """Check if request path matches anchored attachment or import upload routes."""
    if _has_path_traversal(path):
        return False
    return _LARGE_UPLOAD_PATH_RE.match(path) is not None


def is_icon_upload_path(path: str) -> bool:
    """Check if request path matches workspace/project icon or user avatar upload routes."""
    if _has_path_traversal(path):
        return False
    return _ICON_UPLOAD_PATH_RE.match(path) is not None


def is_backup_upload_path(path: str) -> bool:
    """Check if request path matches standalone backup verify or restore upload routes."""
    if _has_path_traversal(path):
        return False
    return _BACKUP_UPLOAD_PATH_RE.match(path) is not None


def max_body_bytes_for_path(path: str, *, media_type: str | None = None) -> int:
    """Return the streaming request body byte ceiling for ``path``.

    Elevated upload ceilings apply only to ``multipart/form-data`` requests.
    Raw binary ``image/png|jpeg|webp`` avatar uploads up to 2 MiB remain within
    ``DEFAULT_MAX_BODY_BYTES`` (2 MiB).
    """
    if media_type == "multipart/form-data":
        if is_large_upload_path(path):
            return LARGE_UPLOAD_MAX_BODY_BYTES
        if is_icon_upload_path(path):
            return ICON_MAX_BODY_BYTES
        if is_backup_upload_path(path):
            return BACKUP_UPLOAD_MAX_BODY_BYTES
    return DEFAULT_MAX_BODY_BYTES


def _scan_json_depth_iterative(text: str) -> bool:
    """Scan JSON text iteratively to ensure bracket nesting depth does not exceed ceiling.

    Runs in O(N) time and O(1) stack space before full AST deserialization.
    """
    in_string = False
    escape = False
    depth = 0

    for char in text:
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in ("{", "["):
            depth += 1
            if depth > MAX_JSON_DEPTH:
                return False
        elif char in ("}", "]") and depth > 0:
            depth -= 1

    return True


def _validate_json_structure_iterative(root: Any) -> None:  # noqa: C901, PLR0912, ANN401
    """Validate parsed JSON structure depth, total keys, and lone surrogates using a heap stack."""
    stack: list[tuple[Any, int]] = [(root, 1)]
    total_keys = 0

    while stack:
        node, depth = stack.pop()
        if depth > MAX_JSON_DEPTH:
            depth_msg = f"JSON nesting depth exceeds maximum allowed depth of {MAX_JSON_DEPTH}"
            raise JsonDepthLimitError(depth_msg)

        if isinstance(node, dict):
            total_keys += len(node)
            if total_keys > MAX_JSON_KEYS:
                keys_msg = f"JSON object key count ({total_keys}) exceeds maximum ({MAX_JSON_KEYS})"
                raise JsonKeysLimitError(keys_msg)

            for k, v in node.items():
                if isinstance(k, str):
                    for ch in k:
                        if SURROGATE_MIN <= ord(ch) <= SURROGATE_MAX:
                            surr_k_msg = (
                                "JSON key contains forbidden UTF-16 lone surrogate character"
                            )
                            raise JsonSurrogateLimitError(surr_k_msg)
                if isinstance(v, str):
                    for ch in v:
                        if SURROGATE_MIN <= ord(ch) <= SURROGATE_MAX:
                            surr_v_msg = (
                                "JSON value contains forbidden UTF-16 lone surrogate character"
                            )
                            raise JsonSurrogateLimitError(surr_v_msg)
                elif isinstance(v, (dict, list)):
                    stack.append((v, depth + 1))

        elif isinstance(node, list):
            for item in node:
                if isinstance(item, str):
                    for ch in item:
                        if SURROGATE_MIN <= ord(ch) <= SURROGATE_MAX:
                            surr_item_msg = (
                                "JSON array item contains forbidden UTF-16 lone surrogate character"
                            )
                            raise JsonSurrogateLimitError(surr_item_msg)
                elif isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))

        elif isinstance(node, str):
            for ch in node:
                if SURROGATE_MIN <= ord(ch) <= SURROGATE_MAX:
                    surr_str_msg = "JSON string contains forbidden UTF-16 lone surrogate character"
                    raise JsonSurrogateLimitError(surr_str_msg)


def _make_problem_response(exc: JsonLimitError) -> Response:
    """Construct canonical RFC 7807 problem response."""
    payload = {
        "type": f"urn:kanban:problem:{exc.code}",
        "title": exc.title,
        "status": exc.status,
        "code": exc.code,
        "detail": exc.detail,
    }
    return Response(
        content=json.dumps(payload).encode("utf-8"),
        status_code=exc.status,
        media_type="application/problem+json",
    )


def _scan_text_for_surrogates(text: str, msg: str) -> None:
    """Raise JsonSurrogateLimitError if text contains any UTF-16 lone surrogate."""
    for ch in text:
        if SURROGATE_MIN <= ord(ch) <= SURROGATE_MAX:
            raise JsonSurrogateLimitError(msg)


def _decode_utf8_no_surrogates(raw_body: bytes) -> str:
    """Decode UTF-8 bytes and reject any raw or malformed UTF-8 lone surrogates."""
    try:
        decoded = raw_body.decode("utf-8", errors="surrogatepass")
    except UnicodeDecodeError as err:
        decode_msg = f"Request body is not valid UTF-8: {err}"
        raise JsonSyntaxLimitError(decode_msg) from err

    _scan_text_for_surrogates(
        decoded,
        "JSON payload contains forbidden UTF-16 lone surrogate character",
    )
    return decoded


def _parse_and_validate_json(decoded_text: str) -> None:
    """Verify JSON nesting depth, raw object key count (including duplicates), and surrogates."""
    if not _scan_json_depth_iterative(decoded_text):
        depth_err_msg = f"JSON nesting depth exceeds maximum allowed depth of {MAX_JSON_DEPTH}"
        raise JsonDepthLimitError(depth_err_msg)

    raw_key_count = 0

    def _counting_pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal raw_key_count
        raw_key_count += len(pairs)
        if raw_key_count > MAX_JSON_KEYS:
            keys_msg = f"JSON object key count ({raw_key_count}) exceeds maximum ({MAX_JSON_KEYS})"
            raise JsonKeysLimitError(keys_msg)
        for k, _ in pairs:
            _scan_text_for_surrogates(
                k,
                "JSON key contains forbidden UTF-16 lone surrogate character",
            )
        return dict(pairs)

    try:
        parsed_data = json.loads(decoded_text, object_pairs_hook=_counting_pairs_hook)
    except JsonLimitError:
        raise
    except (json.JSONDecodeError, ValueError) as err:
        parse_msg = f"Failed to parse JSON request body: {err}"
        raise JsonSyntaxLimitError(parse_msg) from err

    _validate_json_structure_iterative(parsed_data)


def _make_replay_receive(raw_body: bytes, receive: Receive) -> Receive:
    """Build an ASGI receive callable replaying raw_body once before delegating."""
    body_sent = False

    async def replay_receive() -> Message:
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return await receive()

    return replay_receive


def _make_first_message_replay_receive(first_msg: Message, receive: Receive) -> Receive:
    """Build an ASGI receive callable replaying a single non-request message first."""
    first_consumed = False

    async def passthrough_first_receive() -> Message:
        nonlocal first_consumed
        if not first_consumed:
            first_consumed = True
            return first_msg
        return await receive()

    return passthrough_first_receive


def _extract_request_headers(scope: Scope) -> tuple[str, int | None]:
    """Extract Content-Type and Content-Length, rejecting duplicates or invalid values."""
    content_type = ""
    content_type_count = 0
    content_length: int | None = None
    content_length_count = 0
    for raw_k, raw_v in scope.get("headers", []):
        k_lower = raw_k.lower()
        if k_lower == b"content-type":
            content_type_count += 1
            if content_type_count > 1:
                dup_msg = "Duplicate Content-Type headers are not permitted"
                raise InvalidHeaderLimitError(dup_msg)
            content_type = raw_v.decode("latin1", errors="replace").strip().lower()
        elif k_lower == b"content-length":
            content_length_count += 1
            if content_length_count > 1:
                dup_cl_msg = "Duplicate Content-Length headers are not permitted"
                raise InvalidHeaderLimitError(dup_cl_msg)
            try:
                cl_text = raw_v.decode("ascii").strip()
            except UnicodeDecodeError as err:
                invalid_cl_enc_msg = "Malformed Content-Length header encoding"
                raise InvalidHeaderLimitError(invalid_cl_enc_msg) from err
            if not _CONTENT_LENGTH_RE.fullmatch(cl_text):
                invalid_cl_msg = "Content-Length header must be a non-negative integer"
                raise InvalidHeaderLimitError(invalid_cl_msg)
            content_length = int(cl_text)
    return content_type, content_length


class JsonLimitsMiddleware:
    """Pure ASGI middleware enforcing streaming body size caps and JSON structural bounds."""

    def __init__(self, app: ASGIApp) -> None:
        """Initialize middleware wrapping next ASGI application."""
        self.app = app

    async def _handle_streaming_non_json(  # noqa: C901
        self, scope: Scope, receive: Receive, send: Send, max_bytes: int
    ) -> None:
        """Stream explicit non-JSON bodies with byte cap and response-started guard."""
        bytes_received = 0
        response_started = False
        overflow_error: PayloadTooLargeLimitError | None = None

        async def limited_streaming_receive() -> Message:
            nonlocal bytes_received, overflow_error
            msg = await receive()
            if msg["type"] != "http.request":
                return msg
            bytes_received += len(msg.get("body", b""))
            if bytes_received > max_bytes:
                stream_msg = f"Streaming request body exceeded maximum limit of {max_bytes} bytes"
                overflow_error = PayloadTooLargeLimitError(stream_msg)
                raise overflow_error
            return msg

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if overflow_error is not None and not response_started:
                # Suppress downstream error responses (e.g. ServerErrorMiddleware 500)
                # triggered when the streaming limit exception interrupts body reading.
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_streaming_receive, guarded_send)
        except PayloadTooLargeLimitError as err:
            overflow_error = overflow_error or err
        except Exception:
            if overflow_error is None:
                raise

        if overflow_error is not None and not response_started:
            await _make_problem_response(overflow_error)(scope, receive, send)

    async def __call__(  # noqa: C901, PLR0911
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        """Process ASGI HTTP request enforcing size, depth, keys, and surrogate limits."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")

        try:
            content_type, content_length = _extract_request_headers(scope)
        except JsonLimitError as err:
            resp = _make_problem_response(err)
            await resp(scope, receive, send)
            return

        media_type = content_type.split(";")[0].strip()
        # Grant elevated upload ceilings ONLY for streaming multipart/form-data;
        # JSON, raw binary, and missing-Content-Type stay capped at DEFAULT_MAX_BODY_BYTES (2 MiB).
        max_bytes = max_body_bytes_for_path(path, media_type=media_type)

        if content_length is not None and content_length > max_bytes:
            cl_err_msg = (
                f"Request content-length ({content_length} bytes) exceeds {max_bytes} bytes"
            )
            resp = _make_problem_response(PayloadTooLargeLimitError(cl_err_msg))
            await resp(scope, receive, send)
            return

        is_json = media_type in _JSON_MEDIA_TYPES or media_type.endswith("+json")
        is_missing_ct_api = not media_type and path.startswith(("/api/", "/mcp/"))

        if not is_json and not is_missing_ct_api:
            await self._handle_streaming_non_json(scope, receive, send, max_bytes)
            return

        chunks: list[bytes] = []
        total_bytes = 0
        more_body = True

        while more_body:
            msg = await receive()
            if msg["type"] != "http.request":
                if chunks:
                    # Client disconnected mid-body: abort cleanly without forwarding partial JSON.
                    return
                await self.app(scope, _make_first_message_replay_receive(msg, receive), send)
                return

            chunk = msg.get("body", b"")
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                body_limit_msg = f"Request body size exceeded limit of {max_bytes} bytes"
                resp = _make_problem_response(PayloadTooLargeLimitError(body_limit_msg))
                await resp(scope, receive, send)
                return

            chunks.append(chunk)
            more_body = msg.get("more_body", False)

        raw_body = b"".join(chunks)

        if not raw_body.strip():
            await self.app(scope, _make_replay_receive(raw_body, receive), send)
            return

        try:
            decoded_text = _decode_utf8_no_surrogates(raw_body)
            stripped_text = decoded_text.lstrip()
            looks_json = is_json or stripped_text.startswith(("{", "[", '"'))
            if looks_json:
                _parse_and_validate_json(decoded_text)
        except JsonLimitError as err:
            resp = _make_problem_response(err)
            await resp(scope, receive, send)
            return

        await self.app(scope, _make_replay_receive(raw_body, receive), send)
