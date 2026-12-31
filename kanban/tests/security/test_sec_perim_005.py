# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security boundary tests for KAN-728 / SEC-PERIM-005 (CWE-436)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from kanban.api.middleware.json_limits import (
    DEFAULT_MAX_BODY_BYTES,
    LARGE_UPLOAD_MAX_BODY_BYTES,
    MAX_JSON_KEYS,
    JsonLimitsMiddleware,
    is_large_upload_path,
    max_body_bytes_for_path,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from starlette.requests import Request
    from starlette.types import Message, Receive, Scope, Send


def _build_app() -> Starlette:
    async def echo_json(request: Request) -> JSONResponse:
        data = await request.json()
        return JSONResponse({"status": "ok", "echo": data})

    async def echo_raw(request: Request) -> JSONResponse:
        body = await request.body()
        return JSONResponse({"status": "ok", "bytes_len": len(body)})

    routes = [
        Route("/api/v1/echo", echo_json, methods=["POST"]),
        Route("/mcp/agent", echo_json, methods=["POST"]),
        Route("/api/v1/raw", echo_raw, methods=["POST"]),
        Route("/api/v1/echo/attachments", echo_json, methods=["POST"]),
        Route("/api/v1/projects/PROJ1/attachments", echo_raw, methods=["POST"]),
        Route("/api/v1/issues/KAN1/attachments", echo_raw, methods=["POST"]),
        Route("/api/v1/attachments/upload", echo_raw, methods=["POST"]),
        Route("/api/v1/admin/imports/plane", echo_raw, methods=["POST"]),
        Route("/api/v1/admin/import/plane/preview", echo_raw, methods=["POST"]),
    ]
    return Starlette(routes=routes, middleware=[Middleware(JsonLimitsMiddleware)])


# ---------------------------------------------------------------------------
# Test 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_sec_perim_005_happy_path_json_and_anchored_large_routes() -> None:
    """Legitimate JSON variants and genuine anchored upload routes continue to succeed."""
    client = TestClient(_build_app())

    for media in ("application/json", "application/problem+json", "text/json"):
        resp = client.post(
            "/api/v1/echo",
            content=b'{"ok": true, "items": [1, 2]}',
            headers={"Content-Type": f"{media}; charset=utf-8"},
        )
        assert resp.status_code == 200
        assert resp.json()["echo"] == {"ok": True, "items": [1, 2]}

    mid_bytes = 3 * 1024 * 1024
    for upload_path in (
        "/api/v1/projects/PROJ1/attachments",
        "/api/v1/issues/KAN1/attachments",
        "/api/v1/attachments/upload",
        "/api/v1/admin/imports/plane",
        "/api/v1/admin/import/plane/preview",
    ):
        assert is_large_upload_path(upload_path) is True
        assert (
            max_body_bytes_for_path(upload_path, media_type="multipart/form-data")
            == LARGE_UPLOAD_MAX_BODY_BYTES
        )
        assert max_body_bytes_for_path(upload_path) == DEFAULT_MAX_BODY_BYTES
        resp_up = client.post(
            upload_path,
            content=b"Z" * mid_bytes,
            headers={"Content-Type": "multipart/form-data; boundary=testboundary"},
        )
        assert resp_up.status_code == 200
        assert resp_up.json()["bytes_len"] == mid_bytes


# ---------------------------------------------------------------------------
# Test 2: Exploit / Bypass Closure (SEC-PERIM-005 CWE-436)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_perim_005_duplicate_content_type_header_rejected_400() -> None:
    """Duplicate Content-Type headers fail closed with 400 INVALID_HEADER before reaching app."""
    app_called = False

    async def downstream(_scope: Scope, _receive: Receive, _send: Send) -> None:
        nonlocal app_called
        app_called = True

    mw = JsonLimitsMiddleware(downstream)

    for dup_headers in (
        [(b"content-type", b"application/json"), (b"content-type", b"text/plain")],
        [(b"content-type", b"text/plain"), (b"content-type", b"application/json")],
    ):
        messages: list[Message] = []

        async def _recv() -> Message:
            return {"type": "http.request", "body": b"{}", "more_body": False}

        def _make_send(target: list[Message]) -> Send:
            async def _send(msg: Message) -> None:
                target.append(msg)

            return _send

        await mw(
            {"type": "http", "path": "/api/v1/echo", "headers": dup_headers},
            _recv,
            _make_send(messages),
        )
        assert app_called is False
        start_msg = next(m for m in messages if m["type"] == "http.response.start")
        assert start_msg["status"] == 400
        body_msg = next(m for m in messages if m["type"] == "http.response.body")
        assert json.loads(body_msg["body"])["code"] == "INVALID_HEADER"


@pytest.mark.asyncio
async def test_sec_perim_005_missing_content_type_enforces_json_and_surrogates() -> None:
    """Missing Content-Type on /api and /mcp routes cannot bypass depth, keys, or surrogates."""
    app_called = False

    async def downstream(_scope: Scope, _receive: Receive, _send: Send) -> None:
        nonlocal app_called
        app_called = True

    mw = JsonLimitsMiddleware(downstream)

    attack_cases: list[tuple[str, bytes, int, str]] = [
        ("/api/v1/echo", ("[" * 40 + "]" * 40).encode("ascii"), 422, "JSON_DEPTH_EXCEEDED"),
        ("/mcp/agent", b'{"bad": "\\ud800"}', 422, "INVALID_UTF8_SURROGATE"),
        ("/api/v1/raw", b"plain\xed\xa0\x80text", 422, "INVALID_UTF8_SURROGATE"),
        (
            "/api/v1/echo",
            b"{" + b",".join(f'"dup":{i}'.encode("ascii") for i in range(MAX_JSON_KEYS + 1)) + b"}",
            422,
            "JSON_KEYS_EXCEEDED",
        ),
    ]

    for route_path, payload_bytes, exp_status, exp_code in attack_cases:
        messages: list[Message] = []
        sent_once = False

        async def _recv(p: bytes = payload_bytes) -> Message:
            nonlocal sent_once
            if not sent_once:
                sent_once = True
                return {"type": "http.request", "body": p, "more_body": False}
            return {"type": "http.disconnect"}

        async def _send_to(msg: Message, target: list[Message] = messages) -> None:
            target.append(msg)

        await mw(
            {"type": "http", "path": route_path, "headers": []},
            _recv,
            _send_to,
        )
        assert app_called is False
        start_msg = next(m for m in messages if m["type"] == "http.response.start")
        assert start_msg["status"] == exp_status
        body_msg = next(m for m in messages if m["type"] == "http.response.body")
        assert json.loads(body_msg["body"])["code"] == exp_code


def test_sec_perim_005_duplicate_keys_and_substring_25mib_blocked() -> None:
    """Duplicate object keys trigger MAX_JSON_KEYS and substring spoofs stay capped at 2 MiB."""
    client = TestClient(_build_app())

    # 5001 duplicate keys (collapses to len=1 in plain dict!) must reject 422 JSON_KEYS_EXCEEDED
    dup_payload = (
        b"{" + b",".join(f'"same":{i}'.encode("ascii") for i in range(MAX_JSON_KEYS + 1)) + b"}"
    )
    res_dup = client.post(
        "/api/v1/echo",
        content=dup_payload,
        headers={"Content-Type": "application/json"},
    )
    assert res_dup.status_code == 422
    assert res_dup.json()["code"] == "JSON_KEYS_EXCEEDED"

    # Duplicate key with lone surrogate on first occurrence (would be overwritten by json.loads)
    dup_surr_key = b'{"\\ud800": "first", "\\ud800": "second"}'
    res_surr = client.post(
        "/api/v1/echo",
        content=dup_surr_key,
        headers={"Content-Type": "application/json"},
    )
    assert res_surr.status_code == 422
    assert res_surr.json()["code"] == "INVALID_UTF8_SURROGATE"

    # Substring amplification routes MUST NOT receive 25 MiB cap
    spoof_paths = [
        "/api/v1/echo/attachments",
        "/api/v1/issues/1/attachments/extra",
        "/api/v1/projects/a/b/attachments",
        "/api/v1/admin/imports/arbitrary",
        "/api/v1/projects/../attachments",
        "/custom/imports",
    ]
    for spoof in spoof_paths:
        assert is_large_upload_path(spoof) is False
        assert max_body_bytes_for_path(spoof) == DEFAULT_MAX_BODY_BYTES

    three_mib = b'{"x":"' + (b"A" * (3 * 1024 * 1024)) + b'"}'
    res_amp = client.post(
        "/api/v1/echo/attachments",
        content=three_mib,
        headers={"Content-Type": "application/json"},
    )
    assert res_amp.status_code == 413
    assert res_amp.json()["code"] == "PAYLOAD_TOO_LARGE"


# ---------------------------------------------------------------------------
# Test 3: Environment & Mode Parity (Missing-CT Plain Body & Streaming Non-JSON)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_perim_005_missing_ct_non_json_and_initial_disconnect_replay() -> None:
    """Valid missing-CT non-JSON plain text and initial disconnect replay preserve parity."""
    received_bodies: list[bytes] = []
    disconnected_types: list[str] = []

    async def plain_app(_scope: Scope, receive: Receive, send: Send) -> None:
        m1 = await receive()
        m2 = await receive()
        received_bodies.append(m1.get("body", b""))
        disconnected_types.append(str(m2["type"]))
        resp = JSONResponse({"len": len(received_bodies[-1])})
        await resp(_scope, receive, send)

    mw = JsonLimitsMiddleware(plain_app)

    # 1. Missing Content-Type with valid plain UTF-8 text (not JSON-like) succeeds
    msgs_ok: list[Message] = []
    seq: Iterator[Message] = iter(
        [
            {"type": "http.request", "body": b"plain non-json text", "more_body": False},
            {"type": "http.disconnect"},
        ]
    )

    async def _recv_plain() -> Message:
        return next(seq)

    async def _send_ok(msg: Message) -> None:
        msgs_ok.append(msg)

    await mw({"type": "http", "path": "/api/v1/raw", "headers": []}, _recv_plain, _send_ok)
    assert received_bodies == [b"plain non-json text"]
    assert disconnected_types == ["http.disconnect"]
    assert next(m for m in msgs_ok if m["type"] == "http.response.start")["status"] == 200

    # 2. Initial non-request message with multiple downstream receive() calls
    seen_types: list[str] = []

    async def multi_recv_app(_scope: Scope, receive: Receive, _send: Send) -> None:
        seen_types.append(str((await receive())["type"]))
        seen_types.append(str((await receive())["type"]))

    mw2 = JsonLimitsMiddleware(multi_recv_app)
    init_seq = iter([{"type": "http.disconnect"}, {"type": "http.disconnect"}])

    async def _recv_init() -> Message:
        return next(init_seq)

    await mw2(
        {
            "type": "http",
            "path": "/api/v1/echo",
            "headers": [(b"content-type", b"application/json")],
        },
        _recv_init,
        _send_ok,
    )
    assert seen_types == ["http.disconnect", "http.disconnect"]


# ---------------------------------------------------------------------------
# Test 4: Concurrency, Disconnect Abort & Already-Started Response 413 Guard
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_perim_005_mid_stream_disconnect_and_started_response_413_guard() -> None:
    """Mid-stream disconnect aborts cleanly; 413 is suppressed if response already started."""
    invoked = False

    async def app_never(_scope: Scope, _receive: Receive, _send: Send) -> None:
        nonlocal invoked
        invoked = True

    mw_disc = JsonLimitsMiddleware(app_never)
    disc_msgs: list[dict[str, Any]] = [
        {"type": "http.request", "body": b'{"partial": ', "more_body": True},
        {"type": "http.disconnect"},
    ]
    disc_iter = iter(disc_msgs)
    sent_disc: list[Message] = []

    async def _recv_disc() -> Message:
        return next(disc_iter)

    async def _send_disc(msg: Message) -> None:
        sent_disc.append(msg)

    await mw_disc(
        {
            "type": "http",
            "path": "/api/v1/echo",
            "headers": [(b"content-type", b"application/json")],
        },
        _recv_disc,
        _send_disc,
    )
    assert invoked is False
    assert sent_disc == []

    # Guard against sending a second http.response.start if 413 fires post-start
    async def early_start_app(_scope: Scope, receive: Receive, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        # Triggers PayloadTooLargeLimitError inside limited_streaming_receive AFTER 200 start
        await receive()

    mw_started = JsonLimitsMiddleware(early_start_app)
    huge = b"Y" * (DEFAULT_MAX_BODY_BYTES + 128)
    sent_frames: list[Message] = []

    async def _recv_huge() -> Message:
        return {"type": "http.request", "body": huge, "more_body": False}

    async def _send_capture(msg: Message) -> None:
        sent_frames.append(msg)

    await mw_started(
        {"type": "http", "path": "/api/v1/raw", "headers": [(b"content-type", b"text/plain")]},
        _recv_huge,
        _send_capture,
    )
    starts = [m for m in sent_frames if m["type"] == "http.response.start"]
    assert len(starts) == 1
    assert starts[0]["status"] == 200
