# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Realtime WebSocket & SSE connection hub with delivery-time RLS filtering (KB-P3-16)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable

from sqlalchemy import text

from database.session import RLSContext
from kanban.realtime.replay import OutboxReplayer
from kanban.realtime.rls_filter import (
    NOTIFICATION_TOPICS,
    authorize_event_recipients,
    authorize_principal_objects,
)
from kanban.security.scrubber import contains_lone_surrogates

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from fastapi import WebSocket
    from sqlalchemy.ext.asyncio import AsyncSession

    from database.outbox.broker import OutboxEnvelope, RealtimeBroker
    from database.session import RLSSessionFactory
    from kanban.auth.sessions.service import SessionService

logger = logging.getLogger("kanban.realtime.hub")

MAX_CONNECTIONS_PER_PRINCIPAL: Final[int] = 16
MAX_CHANNELS_PER_CONNECTION: Final[int] = 64
MAX_INBOUND_FRAME_BYTES: Final[int] = 4096
DEFAULT_PING_INTERVAL_S: Final[float] = 25.0
DEFAULT_PONG_TIMEOUT_S: Final[float] = 75.0
DEFAULT_SESSION_CHECK_INTERVAL_S: Final[float] = 60.0
DEFAULT_WS_SEND_QUEUE_MAXSIZE: Final[int] = 1024
DEFAULT_WS_SEND_TIMEOUT_S: Final[float] = 2.0
DEFAULT_WS_CLOSE_TIMEOUT_S: Final[float] = 0.25
MAX_PG_INT32: Final[int] = (1 << 31) - 1

WS_CLOSE_UNAUTHENTICATED: Final[int] = 4401
WS_CLOSE_ORIGIN_MISMATCH: Final[int] = 4403
WS_CLOSE_SLOW_CONSUMER: Final[int] = 4408
WS_CLOSE_FRAME_TOO_LARGE: Final[int] = 4413
WS_CLOSE_CONNECTION_LIMIT: Final[int] = 4429
WS_CLOSE_DRAINING: Final[int] = 1001

_CHANNEL_REGEX = re.compile(
    r"^(?:(?P<kind>workspace|project|issue|doc|user):(?P<id>[0-9a-fA-F-]{36}|[0-9a-fA-F]{32})|notifications:self)$"
)


def _build_event_payload(envelope: OutboxEnvelope, channel: str) -> dict[str, Any]:
    """Build canonical wire dictionary for an OutboxEnvelope on a channel."""
    return {
        "channel": channel,
        "created_at": envelope.created_at.isoformat(),
        "event_id": str(envelope.seq),
        "object_id": str(envelope.object_id) if envelope.object_id is not None else None,
        "payload": envelope.payload,
        "project_id": str(envelope.project_id) if envelope.project_id is not None else None,
        "topic": envelope.topic,
        "type": "event",
        "workspace_id": str(envelope.workspace_id),
    }


def _parse_optional_uuid(raw_value: object) -> uuid.UUID | None:
    """Parse optional UUID value safely, returning None if absent or malformed."""
    if not raw_value or isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, uuid.UUID):
        return raw_value
    if not isinstance(raw_value, str) or contains_lone_surrogates(raw_value):
        return None
    try:
        return uuid.UUID(raw_value)
    except (ValueError, TypeError, AttributeError):
        return None


@runtime_checkable
class RealtimeConnection(Protocol):
    """Abstract protocol for active realtime connections (WebSocket or SSE)."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    principal_id: uuid.UUID
    session_id: uuid.UUID
    token_sha256: bytes | None
    subscribed_channels: set[str]
    mcp_session_id: str | None

    async def send_json(self, data: dict[str, Any]) -> None:
        """Send JSON payload to the client."""
        ...

    async def send_event(self, envelope: OutboxEnvelope, channel: str) -> None:
        """Deliver domain event frame to the client."""
        ...

    async def close(self, code: int, reason: str = "") -> None:
        """Close connection with code and reason."""
        ...


@dataclass(slots=True)
class WebSocketConnection:
    """Manages an active WebSocket client session with bounded outbound queue."""

    id: uuid.UUID
    websocket: WebSocket
    workspace_id: uuid.UUID
    principal_id: uuid.UUID
    session_id: uuid.UUID
    token_sha256: bytes | None = None
    mcp_session_id: str | None = None
    subscribed_channels: set[str] = field(default_factory=set)
    channel_aliases: dict[str, str] = field(default_factory=dict)
    connected_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_pong_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    send_queue_maxsize: int = DEFAULT_WS_SEND_QUEUE_MAXSIZE
    send_timeout_s: float = DEFAULT_WS_SEND_TIMEOUT_S
    close_timeout_s: float = DEFAULT_WS_CLOSE_TIMEOUT_S
    send_queue: asyncio.Queue[str] = field(init=False, repr=False)
    _writer_task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)
    _evict_task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)
    _on_evict: Callable[[uuid.UUID], Awaitable[None]] | None = field(
        default=None, init=False, repr=False
    )
    _closed: bool = field(default=False, init=False, repr=False)
    _ws_closed: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        """Validate bounds and initialize bounded outbound send queue."""
        if self.send_queue_maxsize < 1:
            msg = "send_queue_maxsize must be >= 1"
            raise ValueError(msg)
        if self.send_timeout_s <= 0:
            msg = "send_timeout_s must be > 0"
            raise ValueError(msg)
        if self.close_timeout_s <= 0:
            msg = "close_timeout_s must be > 0"
            raise ValueError(msg)
        self.send_queue = asyncio.Queue(maxsize=self.send_queue_maxsize)

    def _clear_send_queue(self) -> None:
        """Discard any pending outbound frames from the queue."""
        while not self.send_queue.empty():
            with contextlib.suppress(asyncio.QueueEmpty):
                self.send_queue.get_nowait()
                self.send_queue.task_done()

    def _ensure_writer_running(self) -> None:
        """Start the dedicated per-connection writer task when idle."""
        if self._closed:
            return
        if self._writer_task is None or self._writer_task.done():
            self._writer_task = asyncio.create_task(
                self._writer_loop(),
                name=f"ws-writer-{self.id}",
            )

    def _schedule_eviction(self, code: int, reason: str) -> None:
        """Schedule asynchronous slow-consumer eviction and socket closure."""
        if self._evict_task is None or self._evict_task.done():
            self._evict_task = asyncio.create_task(
                self._evict_and_close(code, reason),
                name=f"ws-evict-{self.id}",
            )

    async def _evict_and_close(self, code: int, reason: str) -> None:
        """Unregister connection from hub and close WebSocket."""
        on_evict = self._on_evict
        self._on_evict = None
        if on_evict is not None:
            with contextlib.suppress(Exception):
                await on_evict(self.id)
        await self.close(code=code, reason=reason)

    async def _writer_loop(self) -> None:
        """Drain outbound frames sequentially with bounded per-frame write timeout."""
        try:
            while not self._closed:
                try:
                    raw = self.send_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break

                try:
                    async with asyncio.timeout(self.send_timeout_s):
                        await self.websocket.send_text(raw)
                except TimeoutError:
                    logger.warning(
                        "WebSocket write timed out after %.2fs for conn=%s; evicting slow consumer",
                        self.send_timeout_s,
                        self.id,
                    )
                    self._closed = True
                    self._clear_send_queue()
                    await self._evict_and_close(WS_CLOSE_SLOW_CONSUMER, "WRITE_TIMEOUT")
                    break
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "WebSocket send failed for conn=%s (%s); closing connection",
                        self.id,
                        type(exc).__name__,
                    )
                    self._closed = True
                    self._clear_send_queue()
                    await self._evict_and_close(WS_CLOSE_SLOW_CONSUMER, "SEND_FAILED")
                    break
                finally:
                    self.send_queue.task_done()
        finally:
            if self._writer_task is asyncio.current_task():
                self._writer_task = None

    def enqueue_raw(self, raw: str) -> bool:
        """Enqueue serialized frame without blocking; evict fail-closed on overflow."""
        if self._closed:
            return False
        try:
            self.send_queue.put_nowait(raw)
        except asyncio.QueueFull:
            logger.warning(
                "WebSocket send queue full (maxsize=%d) for conn=%s; evicting slow consumer",
                self.send_queue.maxsize,
                self.id,
            )
            self._closed = True
            self._clear_send_queue()
            self._schedule_eviction(WS_CLOSE_SLOW_CONSUMER, "SEND_QUEUE_FULL")
            return False
        self._ensure_writer_running()
        return True

    def enqueue_json(self, data: dict[str, Any]) -> bool:
        """Serialize JSON payload and enqueue onto bounded outbound queue."""
        raw = json.dumps(data, separators=(",", ":"), sort_keys=True)
        return self.enqueue_raw(raw)

    def enqueue_event(self, envelope: OutboxEnvelope, channel: str) -> bool:
        """Format and enqueue domain event frame onto bounded outbound queue."""
        return self.enqueue_json(_build_event_payload(envelope, channel))

    async def send_json(self, data: dict[str, Any]) -> None:
        """Enqueue serialized JSON message frame over WebSocket."""
        self.enqueue_json(data)
        await asyncio.sleep(0)

    async def send_event(self, envelope: OutboxEnvelope, channel: str) -> None:
        """Format and enqueue domain event frame."""
        self.enqueue_event(envelope, channel)
        await asyncio.sleep(0)

    async def close(self, code: int, reason: str = "") -> None:
        """Cancel writer task and close underlying WebSocket with bounded timeout."""
        self._closed = True
        self._clear_send_queue()
        writer_task = self._writer_task
        self._writer_task = None
        current = asyncio.current_task()
        if writer_task is not None and not writer_task.done() and writer_task is not current:
            writer_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, TimeoutError, Exception):
                async with asyncio.timeout(self.close_timeout_s):
                    await writer_task

        if not self._ws_closed:
            self._ws_closed = True
            with contextlib.suppress(TimeoutError, Exception):
                async with asyncio.timeout(self.close_timeout_s):
                    await self.websocket.close(code=code, reason=reason)


@dataclass(slots=True)
class SSEConnection:
    """Manages an active Server-Sent Events client stream."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    principal_id: uuid.UUID
    session_id: uuid.UUID
    token_sha256: bytes | None = None
    mcp_session_id: str | None = None
    subscribed_channels: set[str] = field(default_factory=set)
    channel_aliases: dict[str, str] = field(default_factory=dict)
    queue: asyncio.Queue[str | None] = field(default_factory=lambda: asyncio.Queue(maxsize=1024))
    connected_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    closed: bool = False

    def _enqueue_frame(self, frame: str) -> bool:
        """Enqueue a formatted SSE frame if open; drop silently when closed or full."""
        if self.closed:
            return False
        try:
            self.queue.put_nowait(frame)
        except asyncio.QueueFull:
            return False
        return True

    async def send_json(self, data: dict[str, Any]) -> None:
        """Format arbitrary JSON as an SSE event message frame."""
        if self.closed:
            return
        msg_type = data.get("type", "message")
        raw = json.dumps(data, separators=(",", ":"), sort_keys=True)
        self._enqueue_frame(f"event: {msg_type}\ndata: {raw}\n\n")

    async def send_event(self, envelope: OutboxEnvelope, channel: str) -> None:
        """Format OutboxEnvelope as canonical SSE message frame."""
        if self.closed:
            return
        body = _build_event_payload(envelope, channel)
        raw = json.dumps(body, separators=(",", ":"), sort_keys=True)
        self._enqueue_frame(f"id: {envelope.seq}\nevent: {envelope.topic}\ndata: {raw}\n\n")

    async def send_heartbeat(self) -> None:
        """Send SSE heartbeat comment."""
        self._enqueue_frame(": heartbeat\n\n")

    def _close_and_drain(self) -> None:
        """Mark stream closed, discard queued frames, and enqueue end-of-stream sentinel."""
        self.closed = True
        while True:
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        with contextlib.suppress(asyncio.QueueFull):
            self.queue.put_nowait(None)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        """Close SSE stream, discard queued frames, and enqueue end-of-stream sentinel."""
        del code, reason
        self._close_and_drain()


class RealtimeHub:
    """Subscription manager and fanout hub coordinating WebSocket and SSE connections."""

    def __init__(  # noqa: PLR0913
        self,
        broker: RealtimeBroker | None = None,
        session_factory: RLSSessionFactory | None = None,
        session_service: SessionService | None = None,
        *,
        ping_interval_s: float = DEFAULT_PING_INTERVAL_S,
        pong_timeout_s: float = DEFAULT_PONG_TIMEOUT_S,
        session_check_interval_s: float = DEFAULT_SESSION_CHECK_INTERVAL_S,
    ) -> None:
        """Initialize realtime hub with broker, session dependencies, and interval timers."""
        if ping_interval_s <= 0:
            msg = "ping_interval_s must be > 0"
            raise ValueError(msg)
        if pong_timeout_s <= 0:
            msg = "pong_timeout_s must be > 0"
            raise ValueError(msg)
        if session_check_interval_s <= 0:
            msg = "session_check_interval_s must be > 0"
            raise ValueError(msg)

        self._broker = broker
        self._session_factory = session_factory
        self._session_service = session_service
        self._ping_interval_s = ping_interval_s
        self._pong_timeout_s = pong_timeout_s
        self._session_check_interval_s = session_check_interval_s

        self._connections: dict[uuid.UUID, RealtimeConnection] = {}
        self._user_connections: dict[tuple[uuid.UUID, uuid.UUID], set[uuid.UUID]] = defaultdict(set)
        self._lock = asyncio.Lock()
        self._replayer = OutboxReplayer()

        self._listener_task: asyncio.Task[None] | None = None
        self._ping_task: asyncio.Task[None] | None = None
        self._session_check_task: asyncio.Task[None] | None = None

        self._running = False
        self._draining = False
        self._slow_consumer_evictions = 0
        self._pong_timeout_evictions = 0

    @property
    def replayer(self) -> OutboxReplayer:
        """The underlying outbox replayer service."""
        return self._replayer

    @property
    def active_connection_count(self) -> int:
        """Current number of active registered connections."""
        return len(self._connections)

    def get_diagnostics_snapshot(self) -> dict[str, Any]:
        """Return diagnostic snapshot of realtime hub connections, broker, and tasks."""
        ws_count = sum(1 for c in self._connections.values() if isinstance(c, WebSocketConnection))
        sse_count = sum(1 for c in self._connections.values() if isinstance(c, SSEConnection))

        ws_by_workspace: dict[str, int] = defaultdict(int)
        for (w_id, _), conn_ids in self._user_connections.items():
            ws_by_workspace[str(w_id)] += len(conn_ids)

        broker_kind = "none"
        broker_listener_connected = False
        broker_publisher_connected = False
        if self._broker is not None:
            broker_kind = getattr(self._broker, "kind", "pg_notify")
            if hasattr(self._broker, "get_diagnostics_snapshot"):
                b_snap = self._broker.get_diagnostics_snapshot()
                broker_listener_connected = b_snap.get("listener_connected", False)
                broker_publisher_connected = b_snap.get("publisher_connected", False)

        return {
            "hub_running": self._running,
            "hub_draining": self._draining,
            "broker_kind": broker_kind,
            "broker_listener_connected": broker_listener_connected,
            "broker_publisher_connected": broker_publisher_connected,
            "active_connections_total": len(self._connections),
            "ws_connections": ws_count,
            "sse_connections": sse_count,
            "workspace_connections": dict(ws_by_workspace),
            "heartbeat_interval_s": self._ping_interval_s,
            "pong_timeout_s": self._pong_timeout_s,
            "session_recheck_interval_s": self._session_check_interval_s,
            "slow_consumer_evictions": self._slow_consumer_evictions,
            "pong_timeout_evictions": self._pong_timeout_evictions,
            "replay_retention_minutes": 60,
            "background_tasks": {
                "listener_alive": (
                    self._listener_task is not None and not self._listener_task.done()
                ),
                "ping_alive": self._ping_task is not None and not self._ping_task.done(),
                "session_check_alive": (
                    self._session_check_task is not None and not self._session_check_task.done()
                ),
            },
        }

    def get_status(self) -> dict[str, Any]:
        """Alias for get_diagnostics_snapshot."""
        return self.get_diagnostics_snapshot()

    async def start(self) -> None:
        """Start background listener, heartbeat ping, and session expiration loops."""
        async with self._lock:
            if self._running:
                return
            self._running = True
            self._draining = False

            if self._broker is not None:
                self._listener_task = asyncio.create_task(
                    self._broker_listener_loop(), name="realtime-broker-listener"
                )
            self._ping_task = asyncio.create_task(self._heartbeat_loop(), name="realtime-heartbeat")
            self._session_check_task = asyncio.create_task(
                self._session_recheck_loop(), name="realtime-session-recheck"
            )

    async def drain(self, timeout_seconds: float = 3.0) -> None:
        """Gracefully notify and disconnect all clients within timeout ceiling."""
        async with self._lock:
            self._draining = True
            self._running = False

            tasks_to_cancel = [
                t
                for t in (self._listener_task, self._ping_task, self._session_check_task)
                if t is not None
            ]
            for t in tasks_to_cancel:
                t.cancel()

            # Broadcast server.draining frame to all active connections
            active_conns = list(self._connections.values())

        draining_payload = {"type": "server.draining", "retry_ms": 1000}
        writer_tasks: list[asyncio.Task[None]] = []
        for conn in active_conns:
            with contextlib.suppress(Exception):
                if isinstance(conn, WebSocketConnection):
                    conn.enqueue_json(draining_payload)
                    if conn._writer_task is not None and not conn._writer_task.done():  # noqa: SLF001
                        writer_tasks.append(conn._writer_task)  # noqa: SLF001
                else:
                    await conn.send_json(draining_payload)

        if writer_tasks:
            with contextlib.suppress(Exception):
                await asyncio.wait(writer_tasks, timeout=min(0.05, timeout_seconds / 4))

        if active_conns:
            with contextlib.suppress(TimeoutError, Exception):
                async with asyncio.timeout(timeout_seconds):
                    await asyncio.gather(
                        *(
                            conn.close(code=WS_CLOSE_DRAINING, reason="server.draining")
                            for conn in active_conns
                        ),
                        return_exceptions=True,
                    )

        try:
            async with asyncio.timeout(timeout_seconds):
                for t in tasks_to_cancel:
                    with contextlib.suppress(asyncio.CancelledError):
                        await t
        except TimeoutError:
            logger.warning("RealtimeHub drain timed out after %.1fs", timeout_seconds)

        async with self._lock:
            self._connections.clear()
            self._user_connections.clear()

    async def register_connection(self, conn: RealtimeConnection) -> bool:
        """Register active connection. Returns False if concurrent connection cap is reached."""
        async with self._lock:
            if self._draining:
                return False

            key = (conn.workspace_id, conn.principal_id)
            current_user_conns = self._user_connections[key]
            if len(current_user_conns) >= MAX_CONNECTIONS_PER_PRINCIPAL:
                return False

            if isinstance(conn, WebSocketConnection):
                conn._on_evict = self._evict_slow_connection  # noqa: SLF001
            self._connections[conn.id] = conn
            current_user_conns.add(conn.id)
            return True

    async def _evict_slow_connection(self, conn_id: uuid.UUID) -> None:
        """Record slow-consumer eviction and unregister the connection."""
        self._slow_consumer_evictions += 1
        await self.unregister_connection(conn_id)

    async def _evict_stale_pong_connection(self, conn: WebSocketConnection) -> None:
        """Unregister and close a WebSocket connection whose pong timed out."""
        self._pong_timeout_evictions += 1
        await self.unregister_connection(conn.id)
        await conn.close(code=WS_CLOSE_SLOW_CONSUMER, reason="PONG_TIMEOUT")

    async def unregister_connection(self, conn_id: uuid.UUID) -> None:
        """Remove connection and release capacity slot."""
        async with self._lock:
            conn = self._connections.pop(conn_id, None)
            if conn is not None:
                key = (conn.workspace_id, conn.principal_id)
                self._user_connections[key].discard(conn_id)
                if not self._user_connections[key]:
                    self._user_connections.pop(key, None)
        if isinstance(conn, WebSocketConnection):
            conn._closed = True  # noqa: SLF001
            conn._on_evict = None  # noqa: SLF001
            conn._clear_send_queue()  # noqa: SLF001
            writer_task = conn._writer_task  # noqa: SLF001
            if (
                writer_task is not None
                and not writer_task.done()
                and writer_task is not asyncio.current_task()
            ):
                writer_task.cancel()
        elif isinstance(conn, SSEConnection):
            conn._close_and_drain()  # noqa: SLF001

    def get_connection(self, conn_id: uuid.UUID) -> RealtimeConnection | None:
        """Lookup active connection by ID."""
        return self._connections.get(conn_id)

    def get_user_connections(
        self, workspace_id: uuid.UUID, principal_id: uuid.UUID
    ) -> list[RealtimeConnection]:
        """Lookup all active connections belonging to a principal."""
        conn_ids = self._user_connections.get((workspace_id, principal_id), set())
        return [self._connections[cid] for cid in conn_ids if cid in self._connections]

    async def _check_object_view(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        target_uuid: uuid.UUID,
    ) -> bool:
        await session.execute(
            text(
                "SELECT set_config('app.workspace_id', :ws_id, true), "
                "       set_config('app.principal_id', :pid, true)"
            ),
            {"ws_id": str(workspace_id), "pid": str(principal_id)},
        )
        return bool(
            await session.scalar(
                text("SELECT app_has_object_capability(:obj_id, 1)"),
                {"obj_id": target_uuid},
            )
        )

    async def _principal_can_subscribe_workspace(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        *,
        require_role: bool = False,
    ) -> bool:
        """Verify active non-guest workspace membership for workspace channel subscriptions."""
        await session.execute(
            text(
                "SELECT set_config('app.workspace_id', :ws_id, true), "
                "       set_config('app.principal_id', :pid, true)"
            ),
            {"pid": str(principal_id), "ws_id": str(workspace_id)},
        )
        stmt = text(
            """
            SELECT
                EXISTS (
                    SELECT 1
                    FROM principals p
                    WHERE p.id = :pid
                      AND p.workspace_id = :ws_id
                      AND p.status = 'ACTIVE'
                      AND p.principal_type <> 'SCRIPT_EPHEMERAL'
                ) AS is_active_principal,
                EXISTS (
                    SELECT 1
                    FROM role_bindings rb
                    WHERE rb.workspace_id = :ws_id
                      AND rb.role = 'WORKSPACE_GUEST'
                      AND rb.scope_type = 'workspace'
                      AND rb.principal_id = ANY(app_effective_principal_set_for(:pid))
                ) AS is_workspace_guest,
                EXISTS (
                    SELECT 1
                    FROM role_bindings rb
                    WHERE rb.workspace_id = :ws_id
                      AND rb.role <> 'WORKSPACE_GUEST'
                      AND rb.principal_id = ANY(app_effective_principal_set_for(:pid))
                ) AS has_non_guest_role
            """
        )
        row = (await session.execute(stmt, {"pid": principal_id, "ws_id": workspace_id})).first()
        if row is None or not bool(row[0]) or bool(row[1]):
            return False
        return not (require_role and not bool(row[2]))

    async def _resolve_workspace_channel(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        raw_id: str,
        principal_id: uuid.UUID | None = None,
    ) -> tuple[str, uuid.UUID, str] | None:
        if raw_id == "stickies":
            if principal_id is not None and not await self._principal_can_subscribe_workspace(
                session, workspace_id, principal_id, require_role=True
            ):
                return None
            return ("workspace:stickies", workspace_id, "workspace")

        try:
            target_uuid = uuid.UUID(raw_id)
        except ValueError:
            stmt = text("SELECT id FROM workspaces WHERE slug = :slug")
            row = (await session.execute(stmt, {"slug": raw_id})).first()
            if row is None:
                return None
            target_uuid = uuid.UUID(str(row[0]))

        if target_uuid != workspace_id:
            return None
        if principal_id is not None and not await self._principal_can_subscribe_workspace(
            session, workspace_id, principal_id, require_role=False
        ):
            return None
        return (f"workspace:{target_uuid}", target_uuid, "workspace")

    async def _resolve_project_channel(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        raw_id: str,
    ) -> tuple[str, uuid.UUID, str] | None:
        try:
            target_uuid = uuid.UUID(raw_id)
        except ValueError:
            stmt = text(
                "SELECT p.id FROM projects p "
                "JOIN objects o ON o.id = p.id "
                "WHERE p.workspace_id = :ws_id "
                "  AND p.identifier = :ident "
                "  AND o.deleted_at IS NULL"
            )
            row = (
                await session.execute(stmt, {"ws_id": workspace_id, "ident": raw_id.upper()})
            ).first()
            if row is None:
                return None
            target_uuid = uuid.UUID(str(row[0]))

        if not await self._check_object_view(session, workspace_id, principal_id, target_uuid):
            return None
        return (f"project:{target_uuid}", target_uuid, "project")

    async def _resolve_issue_channel(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        raw_id: str,
    ) -> tuple[str, uuid.UUID, str] | None:
        target_uuid: uuid.UUID | None = None
        try:
            target_uuid = uuid.UUID(raw_id)
        except ValueError:
            if "-" in raw_id:
                ident, seq_str = raw_id.rsplit("-", 1)
                seq_id = self._parse_issue_sequence_id(seq_str)
                if seq_id is not None:
                    stmt = text(
                        "SELECT i.id FROM issues i "
                        "JOIN projects p ON p.id = i.project_id "
                        "JOIN objects o ON o.id = i.id "
                        "WHERE p.identifier = :ident AND i.sequence_id = :seq_id "
                        "  AND i.workspace_id = :ws_id AND o.deleted_at IS NULL"
                    )
                    row = (
                        await session.execute(
                            stmt,
                            {
                                "ws_id": workspace_id,
                                "ident": ident.upper(),
                                "seq_id": seq_id,
                            },
                        )
                    ).first()
                    if row is not None:
                        target_uuid = uuid.UUID(str(row[0]))
            if target_uuid is None:
                stmt = text(
                    "SELECT id FROM objects "
                    "WHERE workspace_id = :ws_id "
                    "  AND (canonical_key = :raw_id OR display_title = :raw_id) "
                    "  AND object_type = 'issue' AND deleted_at IS NULL"
                )
                row = (
                    await session.execute(
                        stmt,
                        {"ws_id": workspace_id, "raw_id": raw_id},
                    )
                ).first()
                if row is not None:
                    target_uuid = uuid.UUID(str(row[0]))

        if target_uuid is None:
            return None

        if not await self._check_object_view(session, workspace_id, principal_id, target_uuid):
            return None
        return (f"issue:{target_uuid}", target_uuid, "issue")

    async def _resolve_doc_channel(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        raw_id: str,
    ) -> tuple[str, uuid.UUID, str] | None:
        try:
            target_uuid = uuid.UUID(raw_id)
        except ValueError:
            return None

        if not await self._check_object_view(session, workspace_id, principal_id, target_uuid):
            return None
        return (f"doc:{target_uuid}", target_uuid, "doc")

    @staticmethod
    def _resolve_user_channel(
        principal_id: uuid.UUID,
        kind: str,
        raw_id: str,
    ) -> tuple[str, uuid.UUID, str] | None:
        if kind == "notifications":
            if raw_id == "self":
                return (f"user:{principal_id}", principal_id, "user")
            return None

        try:
            target_uuid = uuid.UUID(raw_id)
        except ValueError:
            return None

        if target_uuid != principal_id:
            return None
        return (f"user:{principal_id}", principal_id, "user")

    async def resolve_channel(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        channel: str,
    ) -> tuple[str, uuid.UUID, str] | None:
        """Resolve channel identifier to (canonical_channel, target_uuid, kind).

        Supports:
        - workspace:<UUID> or workspace:<SLUG> or workspace:stickies
        - project:<UUID> or project:<KEY>
        - issue:<UUID> or issue:<KEY>
        - doc:<UUID>
        - notifications:self or user:<SELF_UUID>

        Returns None if channel format is invalid, target does not exist, or principal lacks VIEW.
        """
        parsed = self._parse_channel_request(channel)
        if parsed is None:
            return None
        kind, raw_id = parsed

        result: tuple[str, uuid.UUID, str] | None = None
        if kind == "workspace":
            result = await self._resolve_workspace_channel(
                session, workspace_id, raw_id, principal_id=principal_id
            )
        elif kind == "project":
            result = await self._resolve_project_channel(
                session, workspace_id, principal_id, raw_id
            )
        elif kind == "issue":
            result = await self._resolve_issue_channel(session, workspace_id, principal_id, raw_id)
        elif kind == "doc":
            result = await self._resolve_doc_channel(session, workspace_id, principal_id, raw_id)
        elif kind in ("notifications", "user"):
            result = self._resolve_user_channel(principal_id, kind, raw_id)
        return result

    async def check_channel_viewable(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        channel: str,
    ) -> bool:
        """Evaluate VIEW permission on target channel, preventing enumeration."""
        resolved = await self.resolve_channel(session, workspace_id, principal_id, channel)
        return resolved is not None

    @staticmethod
    def _parse_channel_request(channel: str) -> tuple[str, str] | None:
        """Split raw channel string into (kind, stripped_raw_id) or None if malformed."""
        if ":" not in channel or contains_lone_surrogates(channel):
            return None
        kind, raw_id = channel.split(":", 1)
        raw_id = raw_id.strip()
        if not raw_id:
            return None
        return (kind, raw_id)

    @staticmethod
    def _parse_issue_sequence_id(seq_str: str) -> int | None:
        """Parse ASCII positive 32-bit integer issue sequence ID, returning None if invalid."""
        if not seq_str or not seq_str.isascii() or not seq_str.isdigit():
            return None
        seq_id = int(seq_str)
        if seq_id < 1 or seq_id > MAX_PG_INT32:
            return None
        return seq_id

    @staticmethod
    def _try_parse_uuid(raw_id: str) -> uuid.UUID | None:
        """Parse UUID string or return None."""
        try:
            return uuid.UUID(raw_id)
        except ValueError:
            return None

    async def _batch_resolve_slugs_and_keys(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        workspace_slugs: dict[str, str],
        project_keys: dict[str, str],
    ) -> tuple[dict[str, tuple[str, uuid.UUID, str] | None], dict[str, tuple[str, uuid.UUID]]]:
        """Batch-resolve workspace slugs and project identifier keys."""
        resolved: dict[str, tuple[str, uuid.UUID, str] | None] = {}
        pending_auth: dict[str, tuple[str, uuid.UUID]] = {}

        if workspace_slugs:
            slug_rows = (
                await session.execute(
                    text(
                        "SELECT slug, id FROM workspaces WHERE slug = ANY(CAST(:slugs AS text[]))"
                    ),
                    {"slugs": list(set(workspace_slugs.values()))},
                )
            ).all()
            slug_map = {str(r[0]): uuid.UUID(str(r[1])) for r in slug_rows}
            for ch, slug in workspace_slugs.items():
                ws_uuid = slug_map.get(slug)
                resolved[ch] = (
                    (f"workspace:{ws_uuid}", ws_uuid, "workspace")
                    if ws_uuid == workspace_id
                    else None
                )

        if project_keys:
            proj_rows = (
                await session.execute(
                    text(
                        "SELECT p.identifier, p.id FROM projects p "
                        "JOIN objects o ON o.id = p.id "
                        "WHERE p.workspace_id = :ws_id "
                        "  AND p.identifier = ANY(CAST(:idents AS text[])) "
                        "  AND o.deleted_at IS NULL"
                    ),
                    {"idents": list(set(project_keys.values())), "ws_id": workspace_id},
                )
            ).all()
            proj_map = {str(r[0]): uuid.UUID(str(r[1])) for r in proj_rows}
            for ch, ident in project_keys.items():
                pid = proj_map.get(ident)
                if pid is not None:
                    pending_auth[ch] = ("project", pid)
                else:
                    resolved[ch] = None

        return resolved, pending_auth

    async def _batch_resolve_issue_keys(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        issue_seq_keys: dict[str, tuple[str, int, str]],
        issue_fallback_keys: dict[str, str],
    ) -> tuple[dict[str, tuple[str, uuid.UUID, str] | None], dict[str, tuple[str, uuid.UUID]]]:
        """Batch-resolve human-readable issue keys (PROJ-123) and fallback object keys."""
        resolved: dict[str, tuple[str, uuid.UUID, str] | None] = {}
        pending_auth: dict[str, tuple[str, uuid.UUID]] = {}

        if issue_seq_keys:
            idents = list({v[0] for v in issue_seq_keys.values()})
            seqs = list({v[1] for v in issue_seq_keys.values()})
            seq_rows = (
                await session.execute(
                    text(
                        "SELECT p.identifier, i.sequence_id, i.id FROM issues i "
                        "JOIN projects p ON p.id = i.project_id "
                        "JOIN objects o ON o.id = i.id "
                        "WHERE p.identifier = ANY(CAST(:idents AS text[])) "
                        "  AND i.sequence_id = ANY(CAST(:seqs AS integer[])) "
                        "  AND i.workspace_id = :ws_id "
                        "  AND o.deleted_at IS NULL"
                    ),
                    {"idents": idents, "seqs": seqs, "ws_id": workspace_id},
                )
            ).all()
            seq_map = {(str(r[0]), int(r[1])): uuid.UUID(str(r[2])) for r in seq_rows}
            for ch, (ident, seq_num, raw_id) in issue_seq_keys.items():
                iid = seq_map.get((ident, seq_num))
                if iid is not None:
                    pending_auth[ch] = ("issue", iid)
                else:
                    issue_fallback_keys[ch] = raw_id

        if issue_fallback_keys:
            raw_list = list(set(issue_fallback_keys.values()))
            obj_rows = (
                await session.execute(
                    text(
                        "SELECT id, canonical_key, display_title FROM objects "
                        "WHERE workspace_id = :ws_id "
                        "  AND (canonical_key = ANY(CAST(:raw_ids AS text[])) "
                        "       OR display_title = ANY(CAST(:raw_ids AS text[]))) "
                        "  AND object_type = 'issue' AND deleted_at IS NULL"
                    ),
                    {"raw_ids": raw_list, "ws_id": workspace_id},
                )
            ).all()
            obj_map: dict[str, uuid.UUID] = {}
            for r in obj_rows:
                oid = uuid.UUID(str(r[0]))
                if r[1]:
                    obj_map.setdefault(str(r[1]), oid)
                if r[2]:
                    obj_map.setdefault(str(r[2]), oid)
            for ch, raw_id in issue_fallback_keys.items():
                oid_match = obj_map.get(raw_id)
                if oid_match is not None:
                    pending_auth[ch] = ("issue", oid_match)
                else:
                    resolved[ch] = None

        return resolved, pending_auth

    @classmethod
    def _classify_issue_or_workspace(
        cls,
        ch: str,
        kind: str,
        raw_id: str,
        workspace_id: uuid.UUID,
        buckets: dict[str, Any],
    ) -> None:
        """Classify workspace or issue channel string into batch resolution buckets."""
        if kind == "workspace":
            if raw_id == "stickies":
                buckets["resolved"][ch] = ("workspace:stickies", workspace_id, "workspace")
            elif (ws_uuid := cls._try_parse_uuid(raw_id)) is not None:
                buckets["resolved"][ch] = (
                    (f"workspace:{ws_uuid}", ws_uuid, "workspace")
                    if ws_uuid == workspace_id
                    else None
                )
            else:
                buckets["workspace_slugs"][ch] = raw_id
            return

        if (issue_uuid := cls._try_parse_uuid(raw_id)) is not None:
            buckets["pending_auth"][ch] = ("issue", issue_uuid)
        elif (
            "-" in raw_id
            and (seq_id := cls._parse_issue_sequence_id(raw_id.rsplit("-", 1)[1])) is not None
        ):
            ident = raw_id.rsplit("-", 1)[0]
            buckets["issue_seq_keys"][ch] = (ident.upper(), seq_id, raw_id)
        else:
            buckets["issue_fallback_keys"][ch] = raw_id

    @classmethod
    def _classify_channel_request(
        cls,
        ch: str,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        buckets: dict[str, Any],
    ) -> None:
        """Classify a single channel string into immediate resolution or batch lookup buckets."""
        parsed = cls._parse_channel_request(ch)
        if parsed is None:
            buckets["resolved"][ch] = None
            return
        kind, raw_id = parsed
        if kind in ("notifications", "user"):
            buckets["resolved"][ch] = cls._resolve_user_channel(principal_id, kind, raw_id)
        elif kind in ("workspace", "issue"):
            cls._classify_issue_or_workspace(ch, kind, raw_id, workspace_id, buckets)
        elif kind in ("project", "doc"):
            if (obj_uuid := cls._try_parse_uuid(raw_id)) is not None:
                buckets["pending_auth"][ch] = (kind, obj_uuid)
            elif kind == "project":
                buckets["project_keys"][ch] = raw_id.upper()
            else:
                buckets["resolved"][ch] = None
        else:
            buckets["resolved"][ch] = None

    async def _resolve_channels_batch(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        channels: Sequence[str],
    ) -> dict[str, tuple[str, uuid.UUID, str] | None]:
        """Batch-resolve and authorize unique channel names in O(1) SQL queries."""
        resolved: dict[str, tuple[str, uuid.UUID, str] | None] = {}
        pending_auth: dict[str, tuple[str, uuid.UUID]] = {}
        workspace_slugs: dict[str, str] = {}
        project_keys: dict[str, str] = {}
        issue_seq_keys: dict[str, tuple[str, int, str]] = {}
        issue_fallback_keys: dict[str, str] = {}
        buckets: dict[str, Any] = {
            "issue_fallback_keys": issue_fallback_keys,
            "issue_seq_keys": issue_seq_keys,
            "pending_auth": pending_auth,
            "project_keys": project_keys,
            "resolved": resolved,
            "workspace_slugs": workspace_slugs,
        }

        for ch in dict.fromkeys(channels):
            self._classify_channel_request(ch, workspace_id, principal_id, buckets)

        if workspace_slugs or project_keys or issue_seq_keys or issue_fallback_keys:
            await session.execute(
                text(
                    "SELECT set_config('app.workspace_id', :ws_id, true), "
                    "       set_config('app.principal_id', :pid, true)"
                ),
                {"pid": str(principal_id), "ws_id": str(workspace_id)},
            )
            slug_res, proj_auth = await self._batch_resolve_slugs_and_keys(
                session, workspace_id, workspace_slugs, project_keys
            )
            resolved.update(slug_res)
            pending_auth.update(proj_auth)

            issue_res, issue_auth = await self._batch_resolve_issue_keys(
                session, workspace_id, issue_seq_keys, issue_fallback_keys
            )
            resolved.update(issue_res)
            pending_auth.update(issue_auth)

        if pending_auth:
            authorized_ids = await authorize_principal_objects(
                session,
                workspace_id=workspace_id,
                principal_id=principal_id,
                object_ids=[uid for _, uid in pending_auth.values()],
            )
            for ch, (kind, target_uuid) in pending_auth.items():
                resolved[ch] = (
                    (f"{kind}:{target_uuid}", target_uuid, kind)
                    if target_uuid in authorized_ids
                    else None
                )

        await self._filter_authorized_workspace_channels(
            session, workspace_id, principal_id, resolved
        )
        return resolved

    async def _filter_authorized_workspace_channels(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        resolved: dict[str, tuple[str, uuid.UUID, str] | None],
    ) -> None:
        """Clear workspace channel entries when the principal lacks workspace membership."""
        workspace_keys = [
            (ch, val[0] == "workspace:stickies")
            for ch, val in resolved.items()
            if val is not None and val[2] == "workspace"
        ]
        if not workspace_keys:
            return

        need_basic = any(not is_stickies for _, is_stickies in workspace_keys)
        need_stickies = any(is_stickies for _, is_stickies in workspace_keys)
        can_basic = (
            await self._principal_can_subscribe_workspace(
                session, workspace_id, principal_id, require_role=False
            )
            if need_basic
            else False
        )
        can_stickies = (
            await self._principal_can_subscribe_workspace(
                session, workspace_id, principal_id, require_role=True
            )
            if need_stickies
            else False
        )
        for ch, is_stickies in workspace_keys:
            if not (can_stickies if is_stickies else can_basic):
                resolved[ch] = None

    @staticmethod
    def _get_channel_aliases(conn: RealtimeConnection) -> dict[str, str]:
        """Return connection alias->canonical mapping, or empty dict for minimal test doubles."""
        aliases = getattr(conn, "channel_aliases", None)
        return aliases if isinstance(aliases, dict) else {}

    @staticmethod
    def _purge_aliases_for_canonical(conn: RealtimeConnection, canonical_ch: str) -> None:
        """Remove all aliases on conn that map to canonical_ch."""
        aliases = getattr(conn, "channel_aliases", None)
        if not isinstance(aliases, dict) or not aliases:
            return
        to_delete = [alias for alias, target in aliases.items() if target == canonical_ch]
        for alias in to_delete:
            aliases.pop(alias, None)

    @classmethod
    def bind_connection_channel(
        cls,
        conn: RealtimeConnection,
        requested_ch: str,
        canonical_ch: str,
    ) -> bool:
        """Store only canonical_ch in subscribed_channels and record any non-canonical alias."""
        is_new = canonical_ch not in conn.subscribed_channels
        conn.subscribed_channels.add(canonical_ch)
        if requested_ch != canonical_ch:
            aliases = getattr(conn, "channel_aliases", None)
            if isinstance(aliases, dict):
                aliases[requested_ch] = canonical_ch
        return is_new

    async def handle_subscribe(
        self,
        session: AsyncSession,
        conn: RealtimeConnection,
        req_id: str,
        channels: Sequence[str],
        last_event_id: str | None = None,
    ) -> None:
        """Handle client subscribe request, validating limits and anti-enumeration permissions."""
        successful_channels: list[str] = []
        newly_subscribed_channels: list[str] = []
        resolved_map = await self._resolve_channels_batch(
            session, conn.workspace_id, conn.principal_id, channels
        )

        for ch in channels:
            resolved = resolved_map.get(ch)
            canonical_ch = resolved[0] if resolved is not None else None
            already_subscribed = (
                canonical_ch is not None and canonical_ch in conn.subscribed_channels
            )
            if (
                not already_subscribed
                and len(conn.subscribed_channels) >= MAX_CHANNELS_PER_CONNECTION
            ):
                await conn.send_json(
                    {
                        "code": "CHANNEL_LIMIT_EXCEEDED",
                        "channel": ch,
                        "req_id": req_id,
                        "type": "subscribe_error",
                    }
                )
                continue

            if resolved is None or canonical_ch is None:
                await conn.send_json(
                    {
                        "code": "NOT_FOUND",
                        "channel": ch,
                        "req_id": req_id,
                        "type": "subscribe_error",
                    }
                )
                continue

            is_new = self.bind_connection_channel(conn, ch, canonical_ch)
            successful_channels.append(ch)
            if is_new:
                newly_subscribed_channels.append(ch)
                if canonical_ch != ch:
                    newly_subscribed_channels.append(canonical_ch)

        if successful_channels:
            await conn.send_json(
                {
                    "channels": successful_channels,
                    "req_id": req_id,
                    "type": "subscribe_ack",
                }
            )

        if last_event_id is not None and newly_subscribed_channels:
            replay_res = await self._replayer.replay_events(
                session,
                workspace_id=conn.workspace_id,
                principal_id=conn.principal_id,
                channels=newly_subscribed_channels,
                last_event_id=last_event_id,
            )
            if replay_res.resync_required:
                await conn.send_json(
                    {
                        "latest_event_id": replay_res.latest_event_id,
                        "type": "resync_required",
                    }
                )
            else:
                for event in replay_res.events:
                    await conn.send_json(event.to_dict())

    @staticmethod
    def _needs_db_channel_resolution(channel: str) -> bool:
        """Return True when channel is a key/slug alias requiring DB resolution."""
        parsed = RealtimeHub._parse_channel_request(channel)
        if parsed is None:
            return False
        kind, raw_id = parsed
        if kind == "workspace":
            return raw_id != "stickies" and RealtimeHub._try_parse_uuid(raw_id) is None
        if kind in ("project", "issue"):
            return RealtimeHub._try_parse_uuid(raw_id) is None
        return False

    @staticmethod
    def _resolve_unsubscribe_canonical(
        channel: str,
        conn: RealtimeConnection,
        aliases: dict[str, str],
        fallback_resolved: dict[str, str],
    ) -> str | None:
        """Resolve an unsubscribe channel string to its canonical subscribed key if known."""
        if channel in aliases:
            return aliases[channel]
        if channel in fallback_resolved:
            return fallback_resolved[channel]
        parsed = RealtimeHub._parse_channel_request(channel)
        if parsed is not None:
            kind, raw_id = parsed
            parsed_uuid = RealtimeHub._try_parse_uuid(raw_id)
            if parsed_uuid is not None and kind in ("workspace", "project", "issue", "doc", "user"):
                if kind == "workspace" and parsed_uuid != conn.workspace_id:
                    return None
                if kind == "user" and parsed_uuid != conn.principal_id:
                    return None
                return f"{kind}:{parsed_uuid}"
        return None

    async def _resolve_unsubscribe_fallbacks(
        self,
        conn: RealtimeConnection,
        channels: Sequence[str],
        aliases: dict[str, str],
    ) -> dict[str, str]:
        """Resolve unmapped key/slug unsubscribe targets via DB when session_factory exists."""
        if not conn.subscribed_channels or self._session_factory is None:
            return {}
        user_chan = f"user:{conn.principal_id}"
        unresolved = [
            ch
            for ch in channels
            if ch not in ("notifications:self", user_chan)
            and ch not in conn.subscribed_channels
            and ch not in aliases
            and self._needs_db_channel_resolution(ch)
        ]
        if not unresolved:
            return {}

        resolved_map: dict[str, str] = {}
        ctx = RLSContext(
            principal_id=conn.principal_id,
            workspace_id=conn.workspace_id,
            token_scopes=("realtime",),
            aal_level=1,
        )
        async with self._session_factory.session(ctx) as session:
            for ch in dict.fromkeys(unresolved):
                resolved = await self.resolve_channel(
                    session, conn.workspace_id, conn.principal_id, ch
                )
                if resolved is not None:
                    resolved_map[ch] = resolved[0]
        return resolved_map

    async def handle_unsubscribe(
        self,
        conn: RealtimeConnection,
        req_id: str,
        channels: Sequence[str],
    ) -> None:
        """Handle client unsubscribe request, removing canonical keys and all matching aliases."""
        unsubscribed: list[str] = []
        user_chan = f"user:{conn.principal_id}"
        aliases = self._get_channel_aliases(conn)
        fallback_resolved = await self._resolve_unsubscribe_fallbacks(conn, channels, aliases)

        for ch in channels:
            if ch in ("notifications:self", user_chan):
                if (
                    user_chan in conn.subscribed_channels
                    or "notifications:self" in conn.subscribed_channels
                    or aliases.get("notifications:self") == user_chan
                ):
                    conn.subscribed_channels.discard("notifications:self")
                    conn.subscribed_channels.discard(user_chan)
                    self._purge_aliases_for_canonical(conn, user_chan)
                    unsubscribed.append(ch)
                continue

            canonical_ch = self._resolve_unsubscribe_canonical(ch, conn, aliases, fallback_resolved)
            if canonical_ch is not None and canonical_ch in conn.subscribed_channels:
                conn.subscribed_channels.remove(canonical_ch)
                self._purge_aliases_for_canonical(conn, canonical_ch)
                unsubscribed.append(ch)
            elif ch in conn.subscribed_channels:
                conn.subscribed_channels.remove(ch)
                self._purge_aliases_for_canonical(conn, ch)
                unsubscribed.append(ch)
            elif canonical_ch is not None:
                self._purge_aliases_for_canonical(conn, canonical_ch)

        await conn.send_json(
            {
                "channels": unsubscribed,
                "req_id": req_id,
                "type": "unsubscribe_ack",
            }
        )

    async def handle_security_event(self, envelope: OutboxEnvelope) -> None:
        """Close matching workspace-scoped connections within <= 250ms on security revocation."""
        payload_obj: object = envelope.payload
        raw_payload: dict[str, Any] = payload_obj if isinstance(payload_obj, dict) else {}
        target_session_id = _parse_optional_uuid(raw_payload.get("session_id"))
        target_principal_id = _parse_optional_uuid(raw_payload.get("principal_id"))

        if target_session_id is None and target_principal_id is None:
            return

        async with self._lock:
            matched_conns: list[RealtimeConnection] = [
                conn
                for conn in self._connections.values()
                if conn.workspace_id == envelope.workspace_id
                and (
                    (target_session_id is not None and conn.session_id == target_session_id)
                    or (
                        target_principal_id is not None and conn.principal_id == target_principal_id
                    )
                )
            ]

        if not matched_conns:
            return

        for conn in matched_conns:
            if isinstance(conn, SSEConnection):
                conn._close_and_drain()  # noqa: SLF001

        await asyncio.gather(
            *(self.unregister_connection(conn.id) for conn in matched_conns),
            return_exceptions=True,
        )
        await asyncio.gather(
            *(
                conn.close(code=WS_CLOSE_UNAUTHENTICATED, reason="SESSION_REVOKED")
                for conn in matched_conns
            ),
            return_exceptions=True,
        )

    @classmethod
    def _match_channel(
        cls,
        conn: RealtimeConnection,
        channels: tuple[str | None, ...],
        ws_chan: str,
        *,
        is_sticky: bool = False,
    ) -> str | None:
        aliases = cls._get_channel_aliases(conn)
        for chan in channels:
            if not chan:
                continue
            if chan in conn.subscribed_channels:
                return chan
            canonical = aliases.get(chan)
            if canonical is not None and canonical in conn.subscribed_channels:
                return chan
        if is_sticky and "workspace:stickies" in conn.subscribed_channels:
            return "workspace:stickies"
        if ws_chan in conn.subscribed_channels:
            return ws_chan
        return None

    async def _resolve_notification_candidates(
        self, envelope: OutboxEnvelope
    ) -> list[tuple[RealtimeConnection, str]]:
        """Resolve recipient-only connections subscribed to notifications:self or user:<uuid>."""
        raw_payload = envelope.payload or {}
        recipient_raw = raw_payload.get("recipient_principal_id")
        if not recipient_raw:
            return []
        try:
            recipient_uuid = uuid.UUID(str(recipient_raw))
        except (ValueError, TypeError, AttributeError):
            return []

        user_chan = f"user:{recipient_uuid}"
        notif_candidates: list[tuple[RealtimeConnection, str]] = []
        async with self._lock:
            user_conns = self.get_user_connections(envelope.workspace_id, recipient_uuid)

        for conn in user_conns:
            if conn.workspace_id != envelope.workspace_id or conn.principal_id != recipient_uuid:
                continue
            aliases = self._get_channel_aliases(conn)
            if (
                aliases.get("notifications:self") == user_chan
                and user_chan in conn.subscribed_channels
            ) or "notifications:self" in conn.subscribed_channels:
                notif_candidates.append((conn, "notifications:self"))
            elif user_chan in conn.subscribed_channels:
                notif_candidates.append((conn, user_chan))
        return notif_candidates

    async def _resolve_candidate_connections(
        self, envelope: OutboxEnvelope
    ) -> list[tuple[RealtimeConnection, str]]:
        """Identify active connections subscribed to matching channels for this envelope."""
        if envelope.topic in NOTIFICATION_TOPICS or envelope.topic.startswith("notification."):
            return await self._resolve_notification_candidates(envelope)

        ws_chan = f"workspace:{envelope.workspace_id}"
        proj_chan = f"project:{envelope.project_id}" if envelope.project_id is not None else None
        issue_chan = f"issue:{envelope.object_id}" if envelope.object_id is not None else None
        doc_chan = f"doc:{envelope.object_id}" if envelope.object_id is not None else None

        raw_payload = envelope.payload or {}
        issue_key = str(raw_payload.get("key") or raw_payload.get("issue_key") or "")
        proj_key = str(
            raw_payload.get("project_key")
            or (issue_key.split("-", 1)[0] if "-" in issue_key else "")
        )

        proj_key_chan = f"project:{proj_key}" if proj_key else None
        issue_key_chan = f"issue:{issue_key}" if issue_key else None

        candidates: list[tuple[RealtimeConnection, str]] = []
        async with self._lock:
            all_conns = list(self._connections.values())

        is_sticky = envelope.topic.startswith("sticky.")
        channel_priority = (issue_key_chan, issue_chan, doc_chan, proj_key_chan, proj_chan)

        for conn in all_conns:
            if conn.workspace_id != envelope.workspace_id:
                continue

            matching_chan = self._match_channel(
                conn, channel_priority, ws_chan, is_sticky=is_sticky
            )
            if matching_chan is not None:
                candidates.append((conn, matching_chan))

        return candidates

    @staticmethod
    async def _send_json_nonblocking(conn: RealtimeConnection, data: dict[str, Any]) -> bool:
        """Enqueue JSON frame for WebSocket connections without awaiting socket writes."""
        if isinstance(conn, WebSocketConnection):
            return conn.enqueue_json(data)
        await conn.send_json(data)
        return False

    @staticmethod
    async def _send_event_nonblocking(
        conn: RealtimeConnection, envelope: OutboxEnvelope, channel: str
    ) -> bool:
        """Enqueue event frame for WebSocket connections without awaiting socket writes."""
        if isinstance(conn, WebSocketConnection):
            return conn.enqueue_event(envelope, channel)
        await conn.send_event(envelope, channel)
        return False

    @classmethod
    async def _dispatch_notification_candidates(
        cls,
        envelope: OutboxEnvelope,
        candidates: list[tuple[RealtimeConnection, str]],
        authorized_principals: set[uuid.UUID],
    ) -> None:
        raw_payload = envelope.payload or {}
        recipient_uuid = _parse_optional_uuid(raw_payload.get("recipient_principal_id"))
        if recipient_uuid is None:
            return
        had_ws_enqueue = False
        for conn, matching_chan in candidates:
            if (
                conn.principal_id == recipient_uuid
                and conn.workspace_id == envelope.workspace_id
                and conn.principal_id in authorized_principals
            ):
                try:
                    if await cls._send_event_nonblocking(conn, envelope, matching_chan):
                        had_ws_enqueue = True
                except Exception:
                    logger.exception(
                        "Failed dispatching notification seq=%s to conn=%s; isolating failure",
                        envelope.seq,
                        conn.id,
                    )
        if had_ws_enqueue:
            await asyncio.sleep(0)

    @classmethod
    async def _dispatch_single_candidate(
        cls,
        conn: RealtimeConnection,
        matching_chan: str,
        envelope: OutboxEnvelope,
        authorized_principals: set[uuid.UUID],
        revoked_candidates: tuple[str | None, str | None],
    ) -> bool:
        """Deliver event or mid-session channel revocation to one candidate connection."""
        issue_chan, doc_chan = revoked_candidates
        try:
            if conn.principal_id in authorized_principals:
                return await cls._send_event_nonblocking(conn, envelope, matching_chan)

            revoked_chan: str | None = None
            if issue_chan and issue_chan in conn.subscribed_channels:
                revoked_chan = issue_chan
            elif doc_chan and doc_chan in conn.subscribed_channels:
                revoked_chan = doc_chan

            if revoked_chan is not None:
                conn.subscribed_channels.remove(revoked_chan)
                cls._purge_aliases_for_canonical(conn, revoked_chan)
                revoked_frame = {"type": "channel.revoked", "channel": revoked_chan}
                return await cls._send_json_nonblocking(conn, revoked_frame)
        except Exception:
            logger.exception(
                "Failed dispatching realtime envelope seq=%s to conn=%s; isolating failure",
                envelope.seq,
                conn.id,
            )
        return False

    async def dispatch_envelope(self, session: AsyncSession, envelope: OutboxEnvelope) -> None:
        """Route outbox envelope through delivery-time RLS filter to subscribed connections."""
        if envelope.topic in ("security.session_revoked", "security.principal_deactivated"):
            await self.handle_security_event(envelope)
            return

        candidates = await self._resolve_candidate_connections(envelope)
        if not candidates:
            return

        candidate_principals = {conn.principal_id for conn, _ in candidates}
        authorized_principals = await authorize_event_recipients(
            session, envelope, candidate_principals
        )

        if envelope.topic in NOTIFICATION_TOPICS or envelope.topic.startswith("notification."):
            await self._dispatch_notification_candidates(
                envelope, candidates, authorized_principals
            )
            return

        revoked_candidates = (
            f"issue:{envelope.object_id}" if envelope.object_id is not None else None,
            f"doc:{envelope.object_id}" if envelope.object_id is not None else None,
        )

        had_ws_enqueue = False
        for conn, matching_chan in candidates:
            if await self._dispatch_single_candidate(
                conn,
                matching_chan,
                envelope,
                authorized_principals,
                revoked_candidates,
            ):
                had_ws_enqueue = True

        if had_ws_enqueue:
            await asyncio.sleep(0)

    async def _broker_listener_loop(self) -> None:
        """Background loop reading from RealtimeBroker and dispatching envelopes."""
        if self._broker is None:
            return

        while self._running and not self._draining:
            try:
                async for envelope in self._broker.subscribe("*"):
                    try:
                        if envelope.topic in (
                            "security.session_revoked",
                            "security.principal_deactivated",
                        ):
                            await self.handle_security_event(envelope)
                        elif self._session_factory is not None:
                            ctx = RLSContext(
                                principal_id=uuid.UUID(int=0),
                                workspace_id=envelope.workspace_id,
                                token_scopes=("realtime",),
                                aal_level=1,
                            )
                            async with self._session_factory.session(ctx) as session:
                                await self.dispatch_envelope(session, envelope)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception(
                            "Failed processing realtime envelope seq=%s; isolating failure",
                            getattr(envelope, "seq", "unknown"),
                        )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Error in realtime broker listener loop; reconnecting...")
                await asyncio.sleep(0.5)

    async def _run_heartbeat_tick(self) -> None:
        """Send non-blocking heartbeats and evict WebSocket connections exceeding pong timeout."""
        async with self._lock:
            active_conns = list(self._connections.values())

        now = datetime.now(UTC)
        stale_conns: list[WebSocketConnection] = []
        had_ws_ping = False

        for conn in active_conns:
            if isinstance(conn, WebSocketConnection):
                if (now - conn.last_pong_at).total_seconds() > self._pong_timeout_s:
                    stale_conns.append(conn)
                    continue
                try:
                    if conn.enqueue_json({"type": "ping"}):
                        had_ws_ping = True
                except Exception:
                    logger.exception("Failed enqueueing heartbeat ping for conn=%s", conn.id)
            elif isinstance(conn, SSEConnection):
                with contextlib.suppress(Exception):
                    await conn.send_heartbeat()

        if had_ws_ping:
            await asyncio.sleep(0)

        if stale_conns:
            await asyncio.gather(
                *(self._evict_stale_pong_connection(conn) for conn in stale_conns),
                return_exceptions=True,
            )

    async def _heartbeat_loop(self) -> None:
        """Periodic server heartbeat ping (25s) and stale pong eviction."""
        while self._running and not self._draining:
            try:
                await asyncio.sleep(self._ping_interval_s)
                await self._run_heartbeat_tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Error in realtime heartbeat loop")

    async def _recheck_single_connection(self, conn: RealtimeConnection) -> None:
        """Verify a single connection session and ACTIVE principal without sliding idle timeout."""
        if (
            self._session_factory is None
            or self._session_service is None
            or conn.token_sha256 is None
        ):
            return
        try:
            ctx = RLSContext(
                principal_id=conn.principal_id,
                workspace_id=conn.workspace_id,
                token_scopes=("session",),
                aal_level=1,
            )
            async with self._session_factory.session(ctx) as session:
                user_session = await self._session_service.check_session_readonly(
                    session, conn.token_sha256
                )

            if (
                user_session is None
                or user_session.mfa_pending
                or user_session.principal_id != conn.principal_id
                or user_session.workspace_id != conn.workspace_id
            ):
                await self.unregister_connection(conn.id)
                await conn.close(code=WS_CLOSE_UNAUTHENTICATED, reason="SESSION_EXPIRED")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Failed rechecking session for conn=%s", conn.id)

    async def run_session_recheck_tick(self) -> None:
        """Run one non-sliding read-only session recheck pass with per-connection isolation."""
        if self._session_factory is None or self._session_service is None:
            return

        async with self._lock:
            active_conns = list(self._connections.values())

        for conn in active_conns:
            await self._recheck_single_connection(conn)

    async def _session_recheck_loop(self) -> None:
        """Periodic session idle and absolute expiration recheck (60s)."""
        while self._running and not self._draining:
            try:
                await asyncio.sleep(self._session_check_interval_s)
                await self.run_session_recheck_tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Error in realtime session recheck loop")
