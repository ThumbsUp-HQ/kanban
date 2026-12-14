# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Server-Sent Events endpoint (/sse) with Last-Event-ID resume and RLS filtering (KB-P3-16)."""

from __future__ import annotations

import contextlib
import json
import logging
import uuid
from typing import TYPE_CHECKING, Self

from fastapi import Request  # noqa: TC002
from fastapi.responses import JSONResponse
from starlette.responses import StreamingResponse

from database.session import RLSContext
from kanban.auth.sessions.cookies import (
    extract_session_cookie,
    hash_session_token,
    parse_session_cookie,
)
from kanban.realtime.hub import (
    MAX_CHANNELS_PER_CONNECTION,
    RealtimeHub,
    SSEConnection,
)
from kanban.security.scrubber import contains_lone_surrogates

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from starlette.types import Receive, Scope, Send

    from database.session import RLSSessionFactory
    from kanban.auth.sessions.service import SessionService

logger = logging.getLogger("kanban.api.sse")

__all__ = [
    "handle_sse_endpoint",
]


class _SSELifecycleIterator:
    """Async iterator wrapper guaranteeing hub unregistration on close or exhaustion."""

    def __init__(
        self,
        stream: AsyncGenerator[str, None],
        hub: RealtimeHub,
        conn: SSEConnection,
    ) -> None:
        self._stream = stream
        self._hub = hub
        self._conn = conn
        self._closed = False

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> str:
        if self._closed or self._conn.closed:
            await self.aclose()
            raise StopAsyncIteration
        try:
            return await self._stream.__anext__()
        except BaseException:
            await self.aclose()
            raise

    async def aclose(self) -> None:
        """Close underlying generator and idempotently release the hub slot."""
        if not self._closed:
            self._closed = True
            with contextlib.suppress(BaseException):
                await self._stream.aclose()
            await self._hub.unregister_connection(self._conn.id)


class _SSEStreamingResponse(StreamingResponse):
    """StreamingResponse guaranteeing idempotent hub unregistration even on pre-stream abort."""

    def __init__(
        self,
        content: _SSELifecycleIterator,
        *,
        hub: RealtimeHub,
        conn_id: uuid.UUID,
        headers: dict[str, str],
    ) -> None:
        super().__init__(
            content,
            media_type="text/event-stream; charset=utf-8",
            headers=headers,
        )
        self._sse_iterator = content
        self._hub = hub
        self._conn_id = conn_id

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._sse_iterator.aclose()
            await self._hub.unregister_connection(self._conn_id)


async def _resolve_authenticated_session(
    request: Request,
    session_factory: RLSSessionFactory | None,
    session_service: SessionService | None,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, bytes] | None:
    """Extract and verify session cookie, resolving session credentials."""
    if session_factory is None or session_service is None:
        return None

    cookie_header = request.headers.get("cookie")
    cookie_val = extract_session_cookie(cookie_header, request=request)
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


async def _bind_sse_channels(
    hub: RealtimeHub,
    conn: SSEConnection,
    session_factory: RLSSessionFactory | None,
    requested_channels: list[str],
) -> None:
    """Resolve and bind authorized SSE channels, unregistering slot on setup error."""
    try:
        if session_factory is not None and requested_channels:
            ctx = RLSContext(
                principal_id=conn.principal_id,
                workspace_id=conn.workspace_id,
                token_scopes=("realtime",),
                aal_level=1,
            )
            async with session_factory.session(ctx) as session:
                for ch in requested_channels:
                    resolved = await hub.resolve_channel(
                        session, conn.workspace_id, conn.principal_id, ch
                    )
                    if resolved is not None:
                        canonical_ch, _, _ = resolved
                        if (
                            canonical_ch not in conn.subscribed_channels
                            and len(conn.subscribed_channels) >= MAX_CHANNELS_PER_CONNECTION
                        ):
                            continue
                        hub.bind_connection_channel(conn, ch, canonical_ch)
    except BaseException:
        await hub.unregister_connection(conn.id)
        raise


def _is_connection_closed(conn: SSEConnection) -> bool:
    """Read conn.closed without static narrowing across await/yield suspension points."""
    return conn.closed


async def _stream_replay_frames(
    hub: RealtimeHub,
    conn: SSEConnection,
    session_factory: RLSSessionFactory,
    last_event_id: str,
) -> AsyncGenerator[str, None]:
    """Yield replay or resync_required SSE frames while connection remains open."""
    replay_ctx = RLSContext(
        principal_id=conn.principal_id,
        workspace_id=conn.workspace_id,
        token_scopes=("realtime",),
        aal_level=1,
    )
    async with session_factory.session(replay_ctx) as replay_session:
        replay_channels = list(dict.fromkeys([*conn.subscribed_channels, *conn.channel_aliases]))
        replay_res = await hub.replayer.replay_events(
            replay_session,
            workspace_id=conn.workspace_id,
            principal_id=conn.principal_id,
            channels=replay_channels,
            last_event_id=last_event_id,
        )

    if _is_connection_closed(conn):
        return

    if replay_res.resync_required:
        resync_doc = {
            "latest_event_id": replay_res.latest_event_id,
            "type": "resync_required",
        }
        data_json = json.dumps(resync_doc, separators=(",", ":"), sort_keys=True)
        yield f"event: resync_required\ndata: {data_json}\n\n"
        return

    for event in replay_res.events:
        if _is_connection_closed(conn):
            return
        yield event.to_sse_frame()


async def _sse_event_generator(
    hub: RealtimeHub,
    conn: SSEConnection,
    session_factory: RLSSessionFactory | None,
    last_event_id: str | None,
) -> AsyncGenerator[str, None]:
    """Stream initial SSE comment, optional replay frames, and live queued events."""
    try:
        if _is_connection_closed(conn):
            return

        # Yield initial comment to flush headers and establish stream
        yield ": open\n\n"

        # 6. Replay missed events if Last-Event-ID supplied
        if (
            not _is_connection_closed(conn)
            and last_event_id is not None
            and conn.subscribed_channels
            and session_factory is not None
        ):
            async for frame in _stream_replay_frames(hub, conn, session_factory, last_event_id):
                yield frame

        # 7. Stream live queued events
        while not _is_connection_closed(conn):
            msg = await conn.queue.get()
            if _is_connection_closed(conn) or msg is None:
                break
            yield msg
    except Exception:
        logger.exception("Error in SSE event stream generator")
    finally:
        await hub.unregister_connection(conn.id)


async def handle_sse_endpoint(request: Request) -> StreamingResponse | JSONResponse:
    """Handle incoming SSE stream connection, authentication, and event replay."""
    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    session_service: SessionService | None = getattr(request.app.state, "session_service", None)

    # 1. Authenticate via session cookie
    session_auth = await _resolve_authenticated_session(request, session_factory, session_service)
    if session_auth is None:
        return JSONResponse(
            status_code=401,
            content={
                "code": "UNAUTHENTICATED",
                "detail": "Valid session cookie required",
                "status": 401,
                "title": "Unauthorized",
                "type": "about:blank",
            },
            media_type="application/problem+json",
        )

    principal_id, workspace_id, session_id, token_sha256 = session_auth

    # 2. Parse and validate channel and Last-Event-ID parameters
    channels_raw = request.query_params.get("channels") or request.query_params.get("channel", "")
    last_event_id = request.headers.get("last-event-id") or request.query_params.get(
        "last_event_id"
    )
    if contains_lone_surrogates(channels_raw) or contains_lone_surrogates(last_event_id):
        return JSONResponse(
            status_code=422,
            content={
                "code": "INVALID_UTF8_SURROGATE",
                "detail": "Query parameter or header contains forbidden UTF-16 lone surrogate",
                "status": 422,
                "title": "Unprocessable Entity",
                "type": "about:blank",
            },
            media_type="application/problem+json",
        )

    requested_channels = [c.strip() for c in channels_raw.split(",") if c.strip()]
    if len(requested_channels) > MAX_CHANNELS_PER_CONNECTION:
        return JSONResponse(
            status_code=422,
            content={
                "code": "CHANNEL_LIMIT_EXCEEDED",
                "detail": f"Exceeded maximum {MAX_CHANNELS_PER_CONNECTION} channels limit",
                "status": 422,
                "title": "Unprocessable Entity",
                "type": "about:blank",
            },
            media_type="application/problem+json",
        )

    # 3. Obtain or initialize RealtimeHub
    hub: RealtimeHub | None = getattr(request.app.state, "realtime_hub", None)
    if hub is None:
        hub = RealtimeHub(
            broker=getattr(request.app.state, "broker", None),
            session_factory=session_factory,
            session_service=session_service,
        )
        request.app.state.realtime_hub = hub
        await hub.start()

    conn = SSEConnection(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        principal_id=principal_id,
        session_id=session_id,
        token_sha256=token_sha256,
    )

    # 4. Enforce connection limit (max 16 per principal)
    registered = await hub.register_connection(conn)
    if not registered:
        return JSONResponse(
            status_code=429,
            content={
                "code": "CONNECTION_LIMIT_EXCEEDED",
                "detail": "Maximum concurrent realtime connections exceeded",
                "status": 429,
                "title": "Too Many Requests",
                "type": "about:blank",
            },
            media_type="application/problem+json",
        )

    try:
        # 5. Anti-enumeration channel subscription validation (unregister on error to prevent leaks)
        await _bind_sse_channels(hub, conn, session_factory, requested_channels)

        headers = {
            "Cache-Control": "no-store",
            "Connection": "keep-alive",
            "Content-Type": "text/event-stream; charset=utf-8",
            "X-Accel-Buffering": "no",
        }
        return _SSEStreamingResponse(
            _SSELifecycleIterator(
                _sse_event_generator(hub, conn, session_factory, last_event_id),
                hub,
                conn,
            ),
            hub=hub,
            conn_id=conn.id,
            headers=headers,
        )
    except BaseException:
        await hub.unregister_connection(conn.id)
        raise
