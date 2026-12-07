# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""WebSocket realtime endpoint (/ws) with strict Origin and session authentication (KB-P3-16)."""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, Literal
from urllib.parse import urlsplit

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from database.session import RLSContext
from kanban.auth.sessions.cookies import (
    extract_session_cookie,
    hash_session_token,
    parse_session_cookie,
)
from kanban.realtime.hub import (
    MAX_INBOUND_FRAME_BYTES,
    WS_CLOSE_CONNECTION_LIMIT,
    WS_CLOSE_FRAME_TOO_LARGE,
    WS_CLOSE_ORIGIN_MISMATCH,
    WS_CLOSE_UNAUTHENTICATED,
    RealtimeHub,
    WebSocketConnection,
)
from kanban.security.scrubber import contains_lone_surrogates
from kanban.settings import Settings

if TYPE_CHECKING:
    from database.session import RLSSessionFactory
    from kanban.auth.sessions.service import SessionService

logger = logging.getLogger("kanban.api.ws")

__all__ = [
    "MAX_WS_FRAMES_PER_WINDOW",
    "MAX_WS_RATE_LIMIT_STRIKES",
    "MAX_WS_REPLAY_PER_WINDOW",
    "MAX_WS_SUBSCRIBE_PER_WINDOW",
    "WS_CLOSE_FRAME_TOO_LARGE",
    "WS_CLOSE_UNAUTHENTICATED",
    "WS_RATE_LIMIT_WINDOW_S",
    "PingFrame",
    "PongFrame",
    "SubscribeFrame",
    "UnsubscribeFrame",
    "handle_ws_connection",
    "is_origin_allowed",
]

MAX_WS_FRAMES_PER_WINDOW: Final[int] = 120
MAX_WS_SUBSCRIBE_PER_WINDOW: Final[int] = 10
MAX_WS_REPLAY_PER_WINDOW: Final[int] = 5
MAX_WS_RATE_LIMIT_STRIKES: Final[int] = 5
WS_RATE_LIMIT_WINDOW_S: Final[float] = 10.0


class _SlidingWindowRateLimiter:
    """In-memory per-connection sliding-window rate limiter using monotonic timestamps."""

    def __init__(self, max_events: int, window_seconds: float) -> None:
        if max_events < 1:
            msg = "max_events must be >= 1"
            raise ValueError(msg)
        if window_seconds <= 0:
            msg = "window_seconds must be > 0"
            raise ValueError(msg)
        self._max_events = max_events
        self._window_seconds = window_seconds
        self._timestamps: deque[float] = deque()

    def allow(self, now: float | None = None) -> bool:
        """Record an event if under cap within window; return False if throttled."""
        current = time.monotonic() if now is None else now
        cutoff = current - self._window_seconds
        while self._timestamps and self._timestamps[0] <= cutoff:
            self._timestamps.popleft()
        if len(self._timestamps) >= self._max_events:
            return False
        self._timestamps.append(current)
        return True


class PingFrame(BaseModel):
    """Client frame requesting server ping/pong probe."""

    model_config = ConfigDict(extra="ignore")

    op: Literal["ping"]
    req_id: str | None = None
    client_ts: float | int | str | None = None


class SubscribeFrame(BaseModel):
    """Client frame for channel subscription."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["subscribe"]
    req_id: str = Field(min_length=1, max_length=128)
    channels: list[str] = Field(min_length=1, max_length=64)
    last_event_id: str | None = None


class UnsubscribeFrame(BaseModel):
    """Client frame for channel unsubscription."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["unsubscribe"]
    req_id: str = Field(min_length=1, max_length=128)
    channels: list[str] = Field(min_length=1, max_length=64)


class PongFrame(BaseModel):
    """Client frame responding to server ping."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["pong"]


def _extract_ws_host(raw_host: str | None) -> str:
    """Normalize a Host header to lowercase hostname without port."""
    if not raw_host:
        return ""
    clean = raw_host.strip().lower()
    if not clean.startswith("[") and ":" in clean:
        return clean.rsplit(":", 1)[0]
    return clean


def is_origin_allowed(
    origin: str | None,
    settings: Settings,
    request_host: str | None = None,
) -> bool:
    """Validate Origin header against PUBLIC_BASE_URL, request Host, and cleartext hosts."""
    if not origin:
        return True

    try:
        parsed_origin = urlsplit(origin)
        parsed_base = urlsplit(settings.public_base_url)
    except (ValueError, TypeError, AttributeError):
        return False

    origin_scheme = parsed_origin.scheme.lower()
    origin_host = (parsed_origin.hostname or "").lower()
    if origin_scheme not in ("http", "https") or not origin_host:
        return False

    if origin_host in settings.standalone_cleartext_hosts or origin_host == "testserver":
        return True

    req_host = _extract_ws_host(request_host)
    if (
        req_host
        and settings.deployment_mode == "standalone"
        and origin_host == req_host
        and (not settings.block_cleartext_http or origin_scheme == "https")
    ):
        return True

    target_url = settings.public_origin or settings.public_base_url
    parsed_target = urlsplit(target_url) if settings.public_origin else parsed_base
    base_host = (parsed_target.hostname or "").lower()
    return origin_host == base_host and (
        settings.deployment_mode != "production" or origin_scheme == parsed_target.scheme.lower()
    )


async def _resolve_authenticated_session(
    websocket: WebSocket,
    session_factory: RLSSessionFactory | None,
    session_service: SessionService | None,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, bytes] | None:
    """Extract and verify session cookie, resolving session credentials."""
    if session_factory is None or session_service is None:
        return None

    cookie_header = websocket.headers.get("cookie")
    cookie_val = extract_session_cookie(cookie_header)
    if not cookie_val:
        return None

    token = parse_session_cookie(cookie_val, session_service.session_hmac_key)
    if not token:
        return None

    token_sha256 = hash_session_token(token)

    anon_ctx = RLSContext(
        principal_id=uuid.UUID(int=0),
        workspace_id=uuid.UUID(int=0),
        token_scopes=("session",),
        aal_level=1,
    )
    async with session_factory.session(anon_ctx) as session:
        user_session = await session_service.resolve_session(session, token_sha256)

    if user_session is None or user_session.mfa_pending:
        return None

    return (user_session.principal_id, user_session.workspace_id, user_session.id, token_sha256)


async def handle_ws_connection(websocket: WebSocket) -> None:  # noqa: C901, PLR0912, PLR0915
    """Handle incoming WebSocket connection, origin/auth verification, and message loop."""
    settings: Settings = getattr(websocket.app.state, "settings", None) or Settings()
    session_factory: RLSSessionFactory | None = getattr(
        websocket.app.state, "session_factory", None
    )
    session_service: SessionService | None = getattr(websocket.app.state, "session_service", None)

    # 1. Enforce strict Origin allowlist before accept
    origin = websocket.headers.get("origin")
    if not is_origin_allowed(origin, settings, request_host=websocket.headers.get("host")):
        await websocket.close(code=WS_CLOSE_ORIGIN_MISMATCH, reason="ORIGIN_MISMATCH")
        return

    # 2. Authenticate session cookie before accept
    session_auth = await _resolve_authenticated_session(websocket, session_factory, session_service)
    if session_auth is None:
        await websocket.close(code=WS_CLOSE_UNAUTHENTICATED, reason="UNAUTHENTICATED")
        return

    principal_id, workspace_id, session_id, token_sha256 = session_auth

    # 3. Obtain or initialize RealtimeHub
    hub: RealtimeHub | None = getattr(websocket.app.state, "realtime_hub", None)
    if hub is None:
        hub = RealtimeHub(
            broker=getattr(websocket.app.state, "broker", None),
            session_factory=session_factory,
            session_service=session_service,
        )
        websocket.app.state.realtime_hub = hub
        await hub.start()

    mcp_session_id = websocket.headers.get("x-kb-mcp-session") or websocket.query_params.get(
        "mcp_session"
    )
    if mcp_session_id and contains_lone_surrogates(mcp_session_id):
        await websocket.close(code=WS_CLOSE_UNAUTHENTICATED, reason="INVALID_UTF8_SURROGATE")
        return
    conn = WebSocketConnection(
        id=uuid.uuid4(),
        websocket=websocket,
        workspace_id=workspace_id,
        principal_id=principal_id,
        session_id=session_id,
        token_sha256=token_sha256,
        mcp_session_id=mcp_session_id,
    )

    # 4. Enforce connection limit (max 16 per principal)
    registered = await hub.register_connection(conn)
    if not registered:
        await websocket.close(code=WS_CLOSE_CONNECTION_LIMIT, reason="CONNECTION_LIMIT_EXCEEDED")
        return

    await websocket.accept()

    frame_limiter = _SlidingWindowRateLimiter(MAX_WS_FRAMES_PER_WINDOW, WS_RATE_LIMIT_WINDOW_S)
    subscribe_limiter = _SlidingWindowRateLimiter(
        MAX_WS_SUBSCRIBE_PER_WINDOW, WS_RATE_LIMIT_WINDOW_S
    )
    replay_limiter = _SlidingWindowRateLimiter(MAX_WS_REPLAY_PER_WINDOW, WS_RATE_LIMIT_WINDOW_S)
    rate_limit_strikes = 0

    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break

            text_payload = message.get("text")
            bytes_payload = message.get("bytes")

            if text_payload is not None and contains_lone_surrogates(text_payload):
                await conn.send_json(
                    {
                        "code": "INVALID_UTF8_SURROGATE",
                        "message": "WebSocket frame contains forbidden UTF-16 lone surrogate",
                        "type": "error",
                    }
                )
                continue

            raw_bytes = (
                text_payload.encode("utf-8") if text_payload is not None else (bytes_payload or b"")
            )
            if len(raw_bytes) > MAX_INBOUND_FRAME_BYTES:
                await websocket.close(code=WS_CLOSE_FRAME_TOO_LARGE, reason="FRAME_TOO_LARGE")
                break

            if not frame_limiter.allow():
                await websocket.close(code=WS_CLOSE_CONNECTION_LIMIT, reason="RATE_LIMIT_EXCEEDED")
                break

            if text_payload is None:
                continue

            try:
                data = json.loads(text_payload)
            except json.JSONDecodeError:
                await conn.send_json(
                    {"code": "INVALID_JSON", "message": "Malformed JSON frame", "type": "error"}
                )
                continue

            if contains_lone_surrogates(data):
                err_frame: dict[str, Any] = {
                    "code": "INVALID_UTF8_SURROGATE",
                    "message": "JSON payload contains forbidden UTF-16 lone surrogate",
                    "type": "error",
                }
                if isinstance(data, dict):
                    raw_req_id = data.get("req_id")
                    if isinstance(raw_req_id, str) and not contains_lone_surrogates(raw_req_id):
                        err_frame["req_id"] = raw_req_id
                await conn.send_json(err_frame)
                continue

            if not isinstance(data, dict):
                await conn.send_json(
                    {"code": "INVALID_FRAME", "message": "Expected JSON object", "type": "error"}
                )
                continue

            op = data.get("op")
            if op == "subscribe":
                try:
                    sub_frame = SubscribeFrame.model_validate(data)
                except ValidationError as err:
                    await conn.send_json(
                        {
                            "code": "INVALID_FRAME",
                            "message": str(err),
                            "req_id": str(data.get("req_id", "")),
                            "type": "error",
                        }
                    )
                    continue

                allowed_sub = subscribe_limiter.allow()
                allowed_replay = (
                    replay_limiter.allow() if sub_frame.last_event_id is not None else True
                )
                if not allowed_sub or not allowed_replay:
                    rate_limit_strikes += 1
                    if rate_limit_strikes >= MAX_WS_RATE_LIMIT_STRIKES:
                        await websocket.close(
                            code=WS_CLOSE_CONNECTION_LIMIT,
                            reason="RATE_LIMIT_EXCEEDED",
                        )
                        break
                    await conn.send_json(
                        {
                            "code": "RATE_LIMIT_EXCEEDED",
                            "message": "WebSocket subscribe rate limit exceeded",
                            "req_id": sub_frame.req_id,
                            "type": "error",
                        }
                    )
                    continue

                if session_factory is not None:
                    ctx = RLSContext(
                        principal_id=principal_id,
                        workspace_id=workspace_id,
                        token_scopes=("realtime",),
                        aal_level=1,
                    )
                    async with session_factory.session(ctx) as session:
                        await hub.handle_subscribe(
                            session,
                            conn,
                            sub_frame.req_id,
                            sub_frame.channels,
                            sub_frame.last_event_id,
                        )
            elif op == "unsubscribe":
                try:
                    unsub_frame = UnsubscribeFrame.model_validate(data)
                except ValidationError as err:
                    await conn.send_json(
                        {
                            "code": "INVALID_FRAME",
                            "message": str(err),
                            "req_id": str(data.get("req_id", "")),
                            "type": "error",
                        }
                    )
                    continue

                await hub.handle_unsubscribe(conn, unsub_frame.req_id, unsub_frame.channels)
            elif op == "ping":
                req_id = data.get("req_id")
                client_ts = data.get("client_ts")
                now_utc = datetime.now(UTC)
                server_time_ms = int(now_utc.timestamp() * 1000)
                pong_data: dict[str, Any] = {
                    "type": "pong",
                    "op": "pong",
                    "server_time": server_time_ms,
                    "server_ts": now_utc.isoformat(),
                }
                if req_id is not None:
                    pong_data["req_id"] = str(req_id)
                if client_ts is not None:
                    pong_data["client_ts"] = client_ts
                await conn.send_json(pong_data)
            elif op == "pong":
                try:
                    PongFrame.model_validate(data)
                except ValidationError:
                    continue
                conn.last_pong_at = datetime.now(UTC)
            else:
                await conn.send_json(
                    {
                        "code": "UNKNOWN_OP",
                        "message": f"Unsupported op {op!r}",
                        "req_id": str(data.get("req_id", "")),
                        "type": "error",
                    }
                )
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Error in WebSocket connection loop")
    finally:
        await hub.unregister_connection(conn.id)
