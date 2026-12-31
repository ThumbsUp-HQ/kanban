# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardening & regression tests for KAN-964 (JsonLimitsMiddleware & RequestIdMiddleware order)."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.testclient import TestClient

from kanban.api.middleware.json_limits import (
    BACKUP_UPLOAD_MAX_BODY_BYTES,
    DEFAULT_MAX_BODY_BYTES,
    ICON_MAX_BODY_BYTES,
    LARGE_UPLOAD_MAX_BODY_BYTES,
    JsonLimitsMiddleware,
    PayloadTooLargeLimitError,
    is_backup_upload_path,
    is_icon_upload_path,
    is_large_upload_path,
    max_body_bytes_for_path,
)
from kanban.api.problems import unhandled_exception_handler
from kanban.api.request_id import RequestIdMiddleware
from kanban.app import create_app, create_internal_app

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.types import Message, Receive, Scope, Send

_REQ_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_MP_CT = "multipart/form-data; boundary=kan964"


async def _read_stream(request: Request) -> JSONResponse:
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
    return JSONResponse({"status": "ok", "bytes_len": total})


async def _swallow_500(request: Request) -> JSONResponse:
    try:
        async for _ in request.stream():
            pass
    except Exception:  # noqa: BLE001
        return JSONResponse({"code": "SWALLOWED"}, status_code=500)
    return JSONResponse({"status": "ok"})


async def _wrap_error(request: Request) -> JSONResponse:
    try:
        async for _ in request.stream():
            pass
    except Exception as exc:
        msg = "wrapped"
        raise RuntimeError(msg) from exc
    return JSONResponse({"status": "ok"})


async def _boom() -> JSONResponse:
    msg = "boom"
    raise RuntimeError(msg)


def _build_streaming_fastapi_app() -> FastAPI:
    """Create a FastAPI app mirroring kanban.app error handlers and middleware order."""
    app = FastAPI()
    app.add_exception_handler(Exception, unhandled_exception_handler)

    app.add_api_route("/api/v1/echo", _read_stream, methods=["POST"])
    app.add_api_route("/api/v1/attachments/upload", _read_stream, methods=["POST"])
    app.add_api_route("/api/v1/auth/me/avatar", _read_stream, methods=["PUT"])
    app.add_api_route("/api/v1/workspaces/{ref}/icon", _read_stream, methods=["PUT"])
    app.add_api_route("/api/v1/swallow-500", _swallow_500, methods=["POST"])
    app.add_api_route("/api/v1/wrap-error", _wrap_error, methods=["POST"])
    app.add_api_route("/api/v1/boom", _boom, methods=["POST"])

    # Mirror Starlette LIFO order: RequestIdMiddleware wraps outside JsonLimitsMiddleware.
    app.add_middleware(JsonLimitsMiddleware)
    app.add_middleware(RequestIdMiddleware)
    return app


def test_max_body_bytes_elevated_only_for_multipart() -> None:
    """Elevated ceilings apply strictly to multipart/form-data; others cap at 2 MiB."""
    large_paths = (
        "/api/v1/projects/PROJ1/attachments",
        "/api/v1/issues/KAN-1/attachments",
        "/api/v1/attachments/upload",
        "/api/v1/admin/imports/plane",
        "/api/v1/admin/import/plane/execute",
    )
    for path in large_paths:
        assert max_body_bytes_for_path(path, media_type="multipart/form-data") == (
            LARGE_UPLOAD_MAX_BODY_BYTES
        )
        for non_mp in (
            None,
            "",
            "application/json",
            "application/octet-stream",
            "text/plain",
        ):
            assert max_body_bytes_for_path(path, media_type=non_mp) == DEFAULT_MAX_BODY_BYTES

    icon_paths = (
        "/api/v1/workspaces/default/icon",
        "/api/v1/projects/KAN/icon",
        "/api/v1/auth/me/avatar",
    )
    for path in icon_paths:
        assert max_body_bytes_for_path(path, media_type="multipart/form-data") == (
            ICON_MAX_BODY_BYTES
        )
        for non_mp in (
            None,
            "",
            "application/json",
            "application/octet-stream",
            "image/png",
            "image/jpeg",
            "image/webp",
        ):
            assert max_body_bytes_for_path(path, media_type=non_mp) == DEFAULT_MAX_BODY_BYTES

    assert (
        max_body_bytes_for_path(
            "/api/v1/admin/standalone/restore", media_type="multipart/form-data"
        )
        == BACKUP_UPLOAD_MAX_BODY_BYTES
    )
    assert (
        max_body_bytes_for_path("/api/v1/admin/standalone/restore", media_type="application/json")
        == DEFAULT_MAX_BODY_BYTES
    )


@pytest.mark.parametrize(
    "bad_icon_path",
    [
        "/api/v1/workspaces/../icon",
        "/api/v1/projects/../icon",
        "/api/v1/workspaces/%2e%2e/icon",
        "/api/v1/workspaces/%2E%2E/icon",
        "/api/v1/workspaces/%2e./icon",
        "/api/v1/workspaces/.%2e/icon",
        "/api/v1/projects/%2E./icon",
        "/api/v1/projects/.%2E/icon",
        "/api/v1/workspaces/foo%2e%2ebar/icon",
    ],
)
def test_icon_upload_path_rejects_traversal_and_encoded_dot_dot(bad_icon_path: str) -> None:
    """Path traversal segments (literal and percent-encoded) never receive elevated ceilings."""
    assert is_icon_upload_path(bad_icon_path) is False
    assert (
        max_body_bytes_for_path(bad_icon_path, media_type="multipart/form-data")
        == DEFAULT_MAX_BODY_BYTES
    )


def test_traversal_rejected_on_large_and_backup_paths_too() -> None:
    """Encoded traversal variants are rejected on large and backup upload paths as well."""
    for path in (
        "/api/v1/projects/%2e%2e/attachments",
        "/api/v1/issues/%2E%2E/attachments",
        "/api/v1/projects/%2e./attachments",
        "/api/v1/issues/.%2e/attachments",
    ):
        assert is_large_upload_path(path) is False
        assert max_body_bytes_for_path(path, media_type="multipart/form-data") == (
            DEFAULT_MAX_BODY_BYTES
        )

    assert is_backup_upload_path("/api/v1/admin/standalone/%2e%2e/restore") is False
    assert is_icon_upload_path("/api/v1/workspaces/my.org/icon") is True


def test_positive_multipart_and_raw_2mib_avatar_uploads() -> None:
    """Multipart uploads within ceiling and raw 2 MiB image avatar uploads succeed."""
    client = TestClient(_build_streaming_fastapi_app())

    # 3 MiB multipart attachment upload succeeds
    att_payload = b"M" * (3 * 1024 * 1024)
    res_att = client.post(
        "/api/v1/attachments/upload",
        content=att_payload,
        headers={"Content-Type": _MP_CT, "X-Request-ID": "req-att-mp-001"},
    )
    assert res_att.status_code == 200
    assert res_att.json()["bytes_len"] == len(att_payload)
    assert res_att.headers["x-request-id"] == "req-att-mp-001"

    # 2 MiB + 1 KiB multipart icon upload succeeds
    icon_payload = b"I" * (2 * 1024 * 1024 + 1024)
    res_icon = client.put(
        "/api/v1/workspaces/default/icon",
        content=icon_payload,
        headers={"Content-Type": _MP_CT},
    )
    assert res_icon.status_code == 200
    assert res_icon.json()["bytes_len"] == len(icon_payload)

    # Raw binary 2 MiB exact image/{png,jpeg,webp} avatar upload succeeds
    exact_2mib = b"\x89" * DEFAULT_MAX_BODY_BYTES
    for img_ct in ("image/png", "image/jpeg", "image/webp"):
        res_av = client.put(
            "/api/v1/auth/me/avatar",
            content=exact_2mib,
            headers={"Content-Type": img_ct},
        )
        assert res_av.status_code == 200
        assert res_av.json()["bytes_len"] == DEFAULT_MAX_BODY_BYTES


def test_negative_json_and_missing_ct_on_upload_routes_return_413_with_request_id() -> None:
    """JSON, octet-stream, and missing-CT bodies over 2 MiB on upload routes return 413."""
    client = TestClient(_build_streaming_fastapi_app())
    over_2mib_json = b'{"x":"' + (b"A" * (DEFAULT_MAX_BODY_BYTES + 128)) + b'"}'

    # application/json over 2 MiB on attachment and icon routes -> 413 + X-Request-ID
    for method, path in (
        ("POST", "/api/v1/attachments/upload"),
        ("PUT", "/api/v1/workspaces/default/icon"),
        ("PUT", "/api/v1/auth/me/avatar"),
    ):
        res_json = client.request(
            method,
            path,
            content=over_2mib_json,
            headers={"Content-Type": "application/json", "X-Request-ID": "req-json-413-01"},
        )
        assert res_json.status_code == 413
        assert res_json.headers["content-type"] == "application/problem+json"
        assert res_json.headers["x-request-id"] == "req-json-413-01"
        assert res_json.json()["code"] == "PAYLOAD_TOO_LARGE"

    # Missing Content-Type on upload paths does NOT bypass size or JSON depth/surrogate checks
    res_missing_ct_big = client.post(
        "/api/v1/attachments/upload",
        content=b"X" * (DEFAULT_MAX_BODY_BYTES + 1),
        headers={"X-Request-ID": "req-noct-413-01"},
    )
    assert res_missing_ct_big.status_code == 413
    assert res_missing_ct_big.headers["x-request-id"] == "req-noct-413-01"
    assert res_missing_ct_big.json()["code"] == "PAYLOAD_TOO_LARGE"

    res_missing_ct_depth = client.put(
        "/api/v1/workspaces/default/icon",
        content=("[" * 40 + "]" * 40).encode("ascii"),
    )
    assert res_missing_ct_depth.status_code == 422
    assert res_missing_ct_depth.json()["code"] == "JSON_DEPTH_EXCEEDED"
    assert _REQ_ID_RE.match(res_missing_ct_depth.headers["x-request-id"])

    # Raw image/png > 2 MiB on avatar route -> 413
    res_av_over = client.put(
        "/api/v1/auth/me/avatar",
        content=b"\x00" * (DEFAULT_MAX_BODY_BYTES + 1),
        headers={"Content-Type": "image/png"},
    )
    assert res_av_over.status_code == 413
    assert res_av_over.json()["code"] == "PAYLOAD_TOO_LARGE"
    assert _REQ_ID_RE.match(res_av_over.headers["x-request-id"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cl_headers",
    [
        [(b"content-length", b"10"), (b"content-length", b"10")],
        [(b"content-length", b"10"), (b"content-length", b"20")],
        [(b"content-length", b"-1")],
        [(b"content-length", b"+5")],
        [(b"content-length", b"1_000")],
        [(b"content-length", b"12abc")],
        [(b"content-length", b"10, 20")],
        [(b"content-length", b"")],
        [(b"content-length", b"   ")],
        [(b"content-length", b"\xff")],
    ],
)
async def test_invalid_duplicate_and_negative_content_length_return_400_with_request_id(
    cl_headers: list[tuple[bytes, bytes]],
) -> None:
    """Duplicate, malformed, negative, or non-ASCII Content-Length returns 400 INVALID_HEADER."""
    app = _build_streaming_fastapi_app()
    downstream_called = False

    async def noop_app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        nonlocal downstream_called
        downstream_called = True

    mw = RequestIdMiddleware(JsonLimitsMiddleware(noop_app))
    messages: list[Message] = []

    async def recv() -> Message:
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def capture(msg: Message) -> None:
        messages.append(msg)

    scope: Scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/echo",
        "headers": [
            (b"content-type", b"application/json"),
            (b"x-request-id", b"req-bad-cl-001"),
            *cl_headers,
        ],
    }
    await mw(scope, recv, capture)

    assert downstream_called is False
    start = next(m for m in messages if m["type"] == "http.response.start")
    body = next(m for m in messages if m["type"] == "http.response.body")
    headers = {k.lower(): v for k, v in start["headers"]}
    assert start["status"] == 400
    assert headers[b"content-type"] == b"application/problem+json"
    assert headers[b"x-request-id"] == b"req-bad-cl-001"
    assert json.loads(body["body"])["code"] == "INVALID_HEADER"

    # Sanity: app itself also accepts valid padded Content-Length " 2 "
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        res_ok = await client.post(
            "/api/v1/echo",
            content=b"{}",
            headers={"Content-Type": "application/json", "Content-Length": " 2 "},
        )
    assert res_ok.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("raise_app_exceptions", [False, True])
async def test_chunked_streaming_non_json_overflow_returns_413_not_500(
    raise_app_exceptions: bool,  # noqa: FBT001
) -> None:
    """Chunked non-JSON uploads exceeding limit return 413 with X-Request-ID, never 500."""
    app = _build_streaming_fastapi_app()

    async def chunked_over_2mib() -> AsyncIterator[bytes]:
        chunk = b"C" * (512 * 1024)
        for _ in range(5):  # 2.5 MiB total, no Content-Length
            yield chunk

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post(
            "/api/v1/attachments/upload",
            content=chunked_over_2mib(),
            headers={
                "Content-Type": "application/octet-stream",
                "X-Request-ID": "req-stream-413-01",
            },
        )
    assert res.status_code == 413
    assert res.headers["content-type"] == "application/problem+json"
    assert res.headers["x-request-id"] == "req-stream-413-01"
    assert res.json()["code"] == "PAYLOAD_TOO_LARGE"


@pytest.mark.asyncio
async def test_streaming_413_preserved_even_if_downstream_swallows_or_wraps_exception() -> None:
    """Downstream handlers catching Exception cannot downgrade streaming 413 to 500."""
    app = _build_streaming_fastapi_app()

    async def chunked_over_2mib() -> AsyncIterator[bytes]:
        for _ in range(5):
            yield b"D" * (512 * 1024)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        res_swallow = await client.post(
            "/api/v1/swallow-500",
            content=chunked_over_2mib(),
            headers={"Content-Type": "text/plain", "X-Request-ID": "req-swallow-413"},
        )
        assert res_swallow.status_code == 413
        assert res_swallow.headers["x-request-id"] == "req-swallow-413"
        assert res_swallow.json()["code"] == "PAYLOAD_TOO_LARGE"

        res_wrap = await client.post(
            "/api/v1/wrap-error",
            content=chunked_over_2mib(),
            headers={"Content-Type": "text/plain", "X-Request-ID": "req-wrap-413"},
        )
        assert res_wrap.status_code == 413
        assert res_wrap.headers["x-request-id"] == "req-wrap-413"
        assert res_wrap.json()["code"] == "PAYLOAD_TOO_LARGE"

        # Non-overflow exception still produces normal 500 (not swallowed).
        res_boom = await client.post(
            "/api/v1/boom",
            headers={"Content-Type": "text/plain"},
        )
        assert res_boom.status_code == 500


@pytest.mark.asyncio
async def test_streaming_direct_payload_too_large_exception_returns_413() -> None:
    """PayloadTooLargeLimitError raised directly by downstream maps to 413 problem response."""

    async def raising_app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        msg = "direct limit hit"
        raise PayloadTooLargeLimitError(msg)

    mw = RequestIdMiddleware(JsonLimitsMiddleware(raising_app))
    messages: list[Message] = []

    async def recv() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def capture(msg: Message) -> None:
        messages.append(msg)

    await mw(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/text",
            "headers": [(b"content-type", b"text/plain")],
        },
        recv,
        capture,
    )
    start = next(m for m in messages if m["type"] == "http.response.start")
    headers = {k.lower(): v for k, v in start["headers"]}
    assert start["status"] == 413
    assert b"x-request-id" in headers


@pytest.mark.asyncio
async def test_streaming_non_request_message_passthrough() -> None:
    """Non-http.request ASGI messages pass straight through limited_streaming_receive."""
    seen: list[str] = []

    async def read_disconnect(_scope: Scope, receive: Receive, send: Send) -> None:
        msg = await receive()
        seen.append(str(msg["type"]))
        resp = JSONResponse({"type": seen[0]})
        await resp(_scope, receive, send)

    mw = JsonLimitsMiddleware(read_disconnect)
    messages: list[Message] = []

    async def recv() -> Message:
        return {"type": "http.disconnect"}

    async def capture(msg: Message) -> None:
        messages.append(msg)

    await mw(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/text",
            "headers": [(b"content-type", b"text/plain")],
        },
        recv,
        capture,
    )
    assert seen == ["http.disconnect"]
    assert next(m for m in messages if m["type"] == "http.response.start")["status"] == 200


def test_real_create_app_and_internal_app_request_id_on_early_rejections() -> None:
    """Verify Starlette LIFO order in kanban.app stamps X-Request-ID on 400/413/422."""
    pub_app = create_app()
    pub_client = TestClient(pub_app)

    # 413 from JsonLimitsMiddleware on public app
    res_413 = pub_client.post(
        "/api/v1/attachments/upload",
        content=b"X" * (DEFAULT_MAX_BODY_BYTES + 1),
        headers={"Content-Type": "application/json", "X-Request-ID": "pub-early-413-ok"},
    )
    assert res_413.status_code == 413
    assert res_413.headers["content-type"] == "application/problem+json"
    assert res_413.headers["x-request-id"] == "pub-early-413-ok"
    assert res_413.json()["code"] == "PAYLOAD_TOO_LARGE"

    # 422 from JsonLimitsMiddleware on public app with generated X-Request-ID
    res_422 = pub_client.post(
        "/api/v1/issues",
        content=("[" * 40 + "]" * 40).encode("ascii"),
        headers={"Content-Type": "application/json"},
    )
    assert res_422.status_code == 422
    assert res_422.headers["content-type"] == "application/problem+json"
    assert _REQ_ID_RE.match(res_422.headers["x-request-id"])
    assert res_422.json()["code"] == "JSON_DEPTH_EXCEEDED"

    # 400 from negative Content-Length header on public app
    res_400 = pub_client.post(
        "/api/v1/issues",
        content=b"{}",
        headers={
            "Content-Type": "application/json",
            "Content-Length": "-5",
            "X-Request-ID": "pub-early-400-ok",
        },
    )
    assert res_400.status_code == 400
    assert res_400.headers["content-type"] == "application/problem+json"
    assert res_400.headers["x-request-id"] == "pub-early-400-ok"
    assert res_400.json()["code"] == "INVALID_HEADER"

    # 413 on create_internal_app() as well
    int_app = create_internal_app()
    int_client = TestClient(int_app)
    res_int_413 = int_client.post(
        "/internal/mcp/introspect",
        content=b"X" * (DEFAULT_MAX_BODY_BYTES + 1),
        headers={"Content-Type": "application/json", "X-Request-ID": "int-early-413-ok"},
    )
    assert res_int_413.status_code == 413
    assert res_int_413.headers["content-type"] == "application/problem+json"
    assert res_int_413.headers["x-request-id"] == "int-early-413-ok"
    assert res_int_413.json()["code"] == "PAYLOAD_TOO_LARGE"
