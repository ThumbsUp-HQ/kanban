"""Transactional OutboxRelay worker polling with SKIP LOCKED and PG NOTIFY wakeup."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import sys
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any
from uuid import UUID

import asyncpg  # type: ignore[import-untyped]
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from database.dsn import (
    resolve_cli_database_dsn,
    resolve_tcp_dsn_from_password_file,
    resolve_valkey_url_from_acl_file,
)
from database.outbox.broker import (
    OutboxEnvelope,
    RealtimeBroker,
    build_realtime_broker,
    sanitize_relay_error,
)
from database.outbox.valkey_broker import RespValkeyStreamClient

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger("database.outbox.relay")

EventHook = Callable[[OutboxEnvelope], Awaitable[None]]


def resolve_relay_database_dsn() -> str:
    """Resolve the PostgreSQL DSN for OutboxRelay, preferring dedicated kanban_relay credentials."""
    explicit = os.environ.get("KANBAN_RELAY_DATABASE_URL", "").strip()
    if explicit:
        return explicit

    tcp_dsn = resolve_tcp_dsn_from_password_file(
        default_user="kanban_relay",
        password_file_envs=("KANBAN_RELAY_PASSWORD_FILE", "KANBAN_DB_PASSWORD_FILE"),
        fallback_password_envs=("KANBAN_RELAY_PASSWORD", "KANBAN_DB_PASSWORD", "PGPASSWORD"),
    )
    if tcp_dsn is not None:
        return tcp_dsn

    return resolve_cli_database_dsn(
        env_keys=("KANBAN_RELAY_DATABASE_URL", "DATABASE_URL"),
        default_user_env=("KB_TEST_PGUSER",),
        default_user="kanban_relay",
        default_db_env=("KB_TEST_PGDATABASE",),
        default_db="kanban",
    )


def resolve_relay_valkey_url() -> str | None:
    """Resolve the Valkey URL for the relay: explicit KANBAN_VALKEY_URL, else the ACL file.

    The URL embeds credentials: callers must never log or repr it. Returns None when neither
    source is configured; a configured but unreadable KANBAN_VALKEY_ACL_FILE fails closed.
    """
    explicit = os.environ.get("KANBAN_VALKEY_URL", "").strip()
    if explicit:
        return explicit
    return resolve_valkey_url_from_acl_file()


class OutboxRelay:
    """Relay worker moving events from outbox_events to RealtimeBroker via SKIP LOCKED."""

    def __init__(  # noqa: PLR0913
        self,
        engine: AsyncEngine,
        listen_dsn: str,
        broker: RealtimeBroker,
        *,
        batch_size: int = 100,
        poll_interval_s: float = 1.0,
        max_attempts: int = 5,
        event_hooks: Sequence[Callable[[OutboxEnvelope], Awaitable[None]]] | None = None,
    ) -> None:
        """Initialize outbox relay with database engine, notification DSN, and target broker."""
        self._engine = engine
        self._listen_dsn = listen_dsn.replace("postgresql+asyncpg://", "postgresql://")
        self._broker = broker
        self._batch_size = batch_size
        self._poll_interval_s = poll_interval_s
        self._max_attempts = max_attempts
        self._event_hooks: list[Callable[[OutboxEnvelope], Awaitable[None]]] = (
            list(event_hooks) if event_hooks else []
        )
        self._running = False
        self._last_error: str | None = None

    @property
    def is_running(self) -> bool:
        """Whether the relay worker is actively running."""
        return self._running

    @property
    def last_error(self) -> str | None:
        """Last fatal or loop error observed by the relay worker, if any."""
        return self._last_error

    def add_event_hook(self, hook: Callable[[OutboxEnvelope], Awaitable[None]]) -> None:
        """Register an asynchronous event hook callback invoked on published outbox envelopes."""
        self._event_hooks.append(hook)

    async def get_diagnostics_snapshot(
        self,
        *,
        workspace_id: UUID | None = None,
    ) -> dict[str, Any]:
        """Return diagnostic status of outbox relay worker and pending event queue."""
        pending_count = 0
        dead_letter_count = 0
        try:
            async with self._engine.begin() as conn:
                res = await conn.execute(
                    text(
                        "SELECT pending_count, dead_letter_count "
                        "FROM public.get_outbox_diagnostics_stats(:ws_id)"
                    ),
                    {"ws_id": workspace_id},
                )
                row = res.mappings().first()
                if row is not None:
                    pending_count = int(row["pending_count"] or 0)
                    dead_letter_count = int(row["dead_letter_count"] or 0)
        except Exception as exc:
            logger.warning("Could not count outbox events: %s", exc, exc_info=True)

        return {
            "outbox_relay_running": self._running,
            "last_error": sanitize_relay_error(self._last_error),
            "batch_size": self._batch_size,
            "poll_interval_s": self._poll_interval_s,
            "max_attempts": self._max_attempts,
            "outbox_pending_count": pending_count,
            "outbox_dead_letter_count": dead_letter_count,
        }

    async def get_oldest_pending_age_seconds(
        self,
        *,
        workspace_id: UUID | None = None,
    ) -> float | None:
        """Return age in seconds of the oldest unpublished non-dead-lettered outbox event."""
        try:
            async with self._engine.begin() as conn:
                res = await conn.execute(
                    text(
                        "SELECT oldest_pending_age_seconds "
                        "FROM public.get_outbox_diagnostics_stats(:ws_id)"
                    ),
                    {"ws_id": workspace_id},
                )
                row = res.mappings().first()
                if row is not None and row["oldest_pending_age_seconds"] is not None:
                    return float(row["oldest_pending_age_seconds"])
        except Exception as exc:
            logger.warning("Could not query oldest pending age: %s", exc, exc_info=True)
        return None

    async def get_status(self, *, workspace_id: UUID | None = None) -> dict[str, Any]:
        """Alias for get_diagnostics_snapshot."""
        return await self.get_diagnostics_snapshot(workspace_id=workspace_id)

    async def _invoke_event_hooks(self, envelope: OutboxEnvelope) -> None:
        """Execute registered event hooks in order, suppressing and logging exceptions."""
        if not self._event_hooks:
            return
        for hook in self._event_hooks:
            try:
                await hook(envelope)
            except Exception as hook_exc:  # noqa: BLE001
                logger.warning(
                    "Event hook error for outbox event %s: %s",
                    envelope.id,
                    hook_exc,
                )

    async def drain_once(self) -> int:
        """Claim a batch of pending events, publish to broker, and update database state."""
        async with self._engine.begin() as conn:
            result = await conn.execute(
                text("SELECT * FROM claim_outbox_batch(:bs)"),
                {"bs": self._batch_size},
            )
            rows = result.mappings().all()

        if not rows:
            return 0

        succeeded_ids: list[UUID] = []
        failed_items: list[tuple[UUID, str]] = []

        for row in rows:
            event_id = UUID(str(row["id"]))

            envelope = OutboxEnvelope(
                id=event_id,
                seq=int(row["seq"]),
                workspace_id=UUID(str(row["workspace_id"])),
                project_id=UUID(str(row["project_id"])) if row.get("project_id") else None,
                object_id=UUID(str(row["object_id"])) if row.get("object_id") else None,
                topic=str(row["topic"]),
                payload=dict(row["payload"]),
                created_at=row["created_at"],
            )

            try:
                await self._broker.publish(envelope)
                await self._invoke_event_hooks(envelope)
                succeeded_ids.append(event_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Error publishing outbox event %s on topic %s: %s",
                    event_id,
                    envelope.topic,
                    exc,
                )
                failed_items.append((event_id, str(exc)))

        if succeeded_ids:
            async with self._engine.begin() as conn:
                await conn.execute(
                    text("SELECT mark_outbox_published(:ids)"),
                    {"ids": succeeded_ids},
                )

        if failed_items:
            for fid, err_msg in failed_items:
                async with self._engine.begin() as conn:
                    is_dead_lettered = await conn.scalar(
                        text("SELECT mark_outbox_failed(:id, :err, :max_att)"),
                        {"id": fid, "err": err_msg, "max_att": self._max_attempts},
                    )
                    if is_dead_lettered:
                        logger.error(
                            "OUTBOX_EVENT_DEAD_LETTERED: "
                            "Event %s dead-lettered after %d attempts: %s",
                            fid,
                            self._max_attempts,
                            err_msg,
                        )

        return len(rows)

    async def run_until_stopped(self, stop_event: asyncio.Event) -> None:
        """Run relay polling loop until stop_event is set, waking on outbox_wakeup NOTIFY."""
        wakeup_event = asyncio.Event()

        def on_wakeup(
            _conn: asyncpg.Connection,
            _pid: int,
            _channel: str,
            _payload: str,
        ) -> None:
            wakeup_event.set()

        listener_conn: asyncpg.Connection | None = None
        self._last_error = None
        self._running = True
        try:
            listener_conn = await asyncpg.connect(self._listen_dsn)
            await listener_conn.add_listener("outbox_wakeup", on_wakeup)
            logger.info("OutboxRelay listening on outbox_wakeup")

            while not stop_event.is_set():
                processed = await self.drain_once()
                if processed > 0:
                    continue

                wakeup_event.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(wakeup_event.wait(), timeout=self._poll_interval_s)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._last_error = sanitize_relay_error(f"{type(exc).__name__}: {exc}")
            logger.exception("OutboxRelay loop failed: %s", self._last_error)
            raise
        finally:
            self._running = False
            if listener_conn is not None and not listener_conn.is_closed():
                try:
                    await listener_conn.remove_listener("outbox_wakeup", on_wakeup)
                    await listener_conn.close()
                except Exception:
                    logger.debug("Error closing relay listener connection", exc_info=True)


class _DatabaseOutboxFormatter(logging.Formatter):
    """Stdlib-only log formatter attaching semantic status icons without upward imports."""

    def format(self, record: logging.LogRecord) -> str:
        icon = (
            "👍"
            if record.levelno < logging.WARNING
            else ("⛔" if record.levelno < logging.ERROR else "❌")
        )
        msg = super().format(record)
        if not msg.startswith(("👍", "⛔", "❌")):
            return f"{icon} {msg}"
        return msg


async def main(stop_event: asyncio.Event | None = None) -> None:
    """CLI entrypoint for running outbox relay as standalone service."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        _DatabaseOutboxFormatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)

    pg_dsn = resolve_relay_database_dsn()
    valkey_url = resolve_relay_valkey_url()
    valkey_client = RespValkeyStreamClient(valkey_url) if valkey_url is not None else None

    engine = create_async_engine(pg_dsn)
    broker = build_realtime_broker(
        "production" if valkey_client is not None else "standalone",
        pg_dsn=pg_dsn,
        valkey_client=valkey_client,
        require_valkey=valkey_client is not None,
    )
    relay = OutboxRelay(
        engine=engine,
        listen_dsn=pg_dsn,
        broker=broker,
        batch_size=int(os.environ.get("KB_RELAY_BATCH_SIZE", "100")),
        poll_interval_s=float(os.environ.get("KB_RELAY_POLL_INTERVAL", "1.0")),
    )

    if stop_event is None:
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop_event.set)

    try:
        await relay.run_until_stopped(stop_event)
    finally:
        await broker.close()
        if valkey_client is not None:
            await valkey_client.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
