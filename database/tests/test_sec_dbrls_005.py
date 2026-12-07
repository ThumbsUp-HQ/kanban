# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-748 (SEC-DBRLS-005, CWE-863).

Covers all 4 mandatory test categories:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (SEC-DBRLS-005 Negative Security Invariant)
3. Environment & Mode Compatibility Parity (Diagnostics logging, ACLs, Valkey xread resilience)
4. Resource, Concurrency & Boundary Limits (NULL_ARGUMENT, SAVEPOINT, queue/wire limits, close)
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from database.outbox.broker import (
    OutboxEnvelope,
    OutboxPayloadTooLargeError,
    build_realtime_broker,
    enqueue_outbox_event,
)
from database.outbox.pg_broker import PgNotifyBroker
from database.outbox.relay import OutboxRelay, _DatabaseOutboxFormatter
from database.outbox.valkey_broker import FakeValkeyStreamClient, ValkeyBroker
from database.rls.context import RLSContext, bind_rls_context
from database.tests.test_p1_14_rls_policies import _create_user, _create_workspace
from database.tests.test_p1_18_relay_concurrency import MockRecordingBroker

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

ZERO_UUID = uuid.UUID(int=0)


async def _bind_clean(
    session: AsyncSession,
    *,
    principal_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
    aal_level: int = 1,
    credential_workspaces: str = "",
) -> None:
    """Bind RLS session context as kanban_app clearing optional overrides."""
    await session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    if principal_id is not None and workspace_id is not None:
        aal_val: Literal[1, 2] = 2 if aal_level == 2 else 1
        await bind_rls_context(
            session,
            RLSContext(
                principal_id=principal_id,
                workspace_id=workspace_id,
                aal_level=aal_val,
            ),
        )
    else:
        await session.execute(
            text(
                "SELECT set_config('app.principal_id', :pid, true), "
                "set_config('app.workspace_id', :ws, true), "
                "set_config('app.aal_level', '1', true)"
            ),
            {
                "pid": str(principal_id) if principal_id is not None else "",
                "ws": str(workspace_id) if workspace_id is not None else "",
            },
        )

    await session.execute(
        text(
            "SELECT set_config('app.ephemeral_project_id', '', true), "
            "set_config('app.credential_workspaces', :cw, true), "
            "set_config('app.credential_projects', '', true), "
            "set_config('app.credential_capability_mask', '', true)"
        ),
        {"cw": credential_workspaces},
    )


def _make_envelope(workspace_id: uuid.UUID, topic: str, seq: int = 1) -> OutboxEnvelope:
    """Build deterministic OutboxEnvelope for broker isolation tests."""
    return OutboxEnvelope(
        id=uuid.uuid4(),
        seq=seq,
        workspace_id=workspace_id,
        project_id=None,
        object_id=uuid.uuid4(),
        topic=topic,
        payload={"seq": seq},
        created_at=datetime.now(UTC),
    )


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_01a_authorized_insert_replay_and_diagnostics(
    db_session: AsyncSession,
) -> None:
    """Active workspace user can insert/replay outbox events; diagnostics counts accurate rows."""
    ws_id = await _create_workspace(db_session, slug=f"sec005-pos-{uuid.uuid4().hex[:6]}")
    member_id, _ = await _create_user(db_session, ws_id, display_name="Active Member")

    await _bind_clean(db_session, principal_id=member_id, workspace_id=ws_id)
    ev1 = await enqueue_outbox_event(
        db_session,
        workspace_id=ws_id,
        topic="issue.created",
        payload={"key": "KAN-1"},
    )
    ev2 = await enqueue_outbox_event(
        db_session,
        workspace_id=ws_id,
        topic="issue.updated",
        payload={"key": "KAN-1"},
    )

    replayed = (
        await db_session.execute(
            text(
                "SELECT id, seq, workspace_id, topic "
                "FROM fetch_replay_outbox_events(:ws, 0, 60, 50)"
            ),
            {"ws": ws_id},
        )
    ).all()
    replayed_ids = {row.id for row in replayed}
    assert ev1 in replayed_ids
    assert ev2 in replayed_ids

    stats = (
        await db_session.execute(
            text("SELECT min_seq, max_seq, overall_max FROM get_outbox_retention_stats(:ws, 60)"),
            {"ws": ws_id},
        )
    ).one()
    assert stats.min_seq > 0
    assert stats.max_seq >= stats.min_seq
    assert stats.overall_max == stats.max_seq

    missed = (
        await db_session.execute(
            text("SELECT get_outbox_missed_count(:ws, 0, 60)"),
            {"ws": ws_id},
        )
    ).scalar_one()
    assert missed == 2


@pytest.mark.asyncio
async def test_01b_diagnostics_snapshot_real_columns_and_counts(
    pg_worker_db: AsyncEngine,
) -> None:
    """OutboxRelay.get_diagnostics_snapshot counts pending vs dead-lettered accurately."""
    ws_id = uuid.uuid4()
    pending_id = uuid.uuid4()
    pub_id = uuid.uuid4()
    dlq_id = uuid.uuid4()

    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, 'Diag WS')"),
            {"id": ws_id, "slug": f"diag-{ws_id.hex[:8]}"},
        )
        await conn.execute(
            text(
                "INSERT INTO outbox_events (id, workspace_id, topic, payload) "
                "VALUES (:id, :ws, 'issue.created', '{}'::jsonb)"
            ),
            {"id": pending_id, "ws": ws_id},
        )
        await conn.execute(
            text(
                "INSERT INTO outbox_events (id, workspace_id, topic, payload, published_at) "
                "VALUES (:id, :ws, 'issue.updated', '{}'::jsonb, clock_timestamp())"
            ),
            {"id": pub_id, "ws": ws_id},
        )
        await conn.execute(
            text(
                "INSERT INTO outbox_events (id, workspace_id, topic, payload, dead_lettered_at) "
                "VALUES (:id, :ws, 'issue.deleted', '{}'::jsonb, clock_timestamp())"
            ),
            {"id": dlq_id, "ws": ws_id},
        )

    broker = ValkeyBroker(FakeValkeyStreamClient())
    relay = OutboxRelay(engine=pg_worker_db, listen_dsn=str(pg_worker_db.url), broker=broker)
    try:
        snap = await relay.get_diagnostics_snapshot()
        assert snap["outbox_pending_count"] >= 1
        assert snap["outbox_dead_letter_count"] >= 1
        assert await relay.get_status() == snap
    finally:
        await broker.close()
        async with pg_worker_db.begin() as conn:
            await conn.execute(
                text("DELETE FROM outbox_events WHERE workspace_id = :ws"),
                {"ws": ws_id},
            )
            await conn.execute(text("DELETE FROM workspaces WHERE id = :ws"), {"ws": ws_id})


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-DBRLS-005 Negative Security Invariant)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_02a_replay_rpcs_fail_closed_on_unbound_and_mismatch(
    db_session: AsyncSession,
) -> None:
    """Replay RPCs fail closed for unbound sessions, cross-tenant callers, and bad credentials."""
    ws_victim = await _create_workspace(db_session, slug=f"sec005-vic-{uuid.uuid4().hex[:6]}")
    ws_attacker = await _create_workspace(db_session, slug=f"sec005-att-{uuid.uuid4().hex[:6]}")
    victim_uid, _ = await _create_user(db_session, ws_victim, display_name="Victim User")
    attacker_uid, _ = await _create_user(db_session, ws_attacker, display_name="Attacker User")

    # Seed victim outbox event as victim
    await _bind_clean(db_session, principal_id=victim_uid, workspace_id=ws_victim)
    await enqueue_outbox_event(
        db_session,
        workspace_id=ws_victim,
        topic="issue.created",
        payload={"secret": "victim-data"},
    )

    async def _assert_replay_closed() -> None:
        rows = (
            await db_session.execute(
                text("SELECT * FROM fetch_replay_outbox_events(:ws, 0, 60, 100)"),
                {"ws": ws_victim},
            )
        ).all()
        assert rows == []

        stats = (
            await db_session.execute(
                text("SELECT * FROM get_outbox_retention_stats(:ws, 60)"),
                {"ws": ws_victim},
            )
        ).all()
        assert stats == []

        missed = (
            await db_session.execute(
                text("SELECT get_outbox_missed_count(:ws, 0, 60)"),
                {"ws": ws_victim},
            )
        ).scalar_one()
        assert missed == 0

    # 1. Completely unbound session (previously bypassed workspace check!)
    await _bind_clean(db_session, principal_id=None, workspace_id=None)
    await _assert_replay_closed()

    # 2. Cross-tenant caller (attacker in ws_attacker targeting ws_victim)
    await _bind_clean(db_session, principal_id=attacker_uid, workspace_id=ws_attacker)
    await _assert_replay_closed()

    # 3. Spoofed app.workspace_id = ws_victim while principal belongs to ws_attacker
    await _bind_clean(db_session, principal_id=attacker_uid, workspace_id=ws_victim)
    await _assert_replay_closed()

    # 4. Valid victim principal + workspace, but credential_workspaces excludes ws_victim
    await _bind_clean(
        db_session,
        principal_id=victim_uid,
        workspace_id=ws_victim,
        credential_workspaces=str(ws_attacker),
    )
    await _assert_replay_closed()


@pytest.mark.asyncio
async def test_02b_outbox_insert_rls_blocks_spoofed_workspace_context(
    db_session: AsyncSession,
) -> None:
    """Attacker with X-KB-Scope-Workspace or disabled principal cannot insert into victim outbox."""
    ws_victim = await _create_workspace(db_session, slug=f"sec005-ins-v-{uuid.uuid4().hex[:6]}")
    ws_attacker = await _create_workspace(db_session, slug=f"sec005-ins-a-{uuid.uuid4().hex[:6]}")
    attacker_uid, _ = await _create_user(db_session, ws_attacker, display_name="Attacker")
    disabled_uid, _ = await _create_user(db_session, ws_victim, display_name="Disabled User")
    await db_session.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :pid"),
        {"pid": disabled_uid},
    )

    # 1. Attacker binds app.workspace_id=ws_victim with attacker's principal_id
    await _bind_clean(db_session, principal_id=attacker_uid, workspace_id=ws_victim)
    with pytest.raises(SQLAlchemyError):
        async with db_session.begin_nested():
            await enqueue_outbox_event(
                db_session,
                workspace_id=ws_victim,
                topic="issue.spoofed",
                payload={"forged": True},
            )

    # 2. Non-existent / fabricated principal_id fails cardinality(app_effective_principal_set()) > 0
    await _bind_clean(db_session, principal_id=uuid.uuid4(), workspace_id=ws_victim)
    with pytest.raises(SQLAlchemyError):
        async with db_session.begin_nested():
            await enqueue_outbox_event(
                db_session,
                workspace_id=ws_victim,
                topic="issue.spoofed",
                payload={"forged": True},
            )

    # 3. Disabled principal in ws_victim also fails insert RLS
    await _bind_clean(db_session, principal_id=disabled_uid, workspace_id=ws_victim)
    with pytest.raises(SQLAlchemyError):
        async with db_session.begin_nested():
            await enqueue_outbox_event(
                db_session,
                workspace_id=ws_victim,
                topic="issue.spoofed",
                payload={"forged": True},
            )


async def _consume_broker(
    broker_inst: PgNotifyBroker | ValkeyBroker,
    *,
    topic_pattern: str,
    ws: uuid.UUID,
    sink: list[OutboxEnvelope],
    target_len: int,
) -> None:
    """Collect up to target_len workspace-scoped envelopes from a broker."""
    async for item in broker_inst.subscribe(topic_pattern, workspace_id=ws):
        sink.append(item)
        if len(sink) >= target_len:
            break


@pytest.mark.asyncio
async def test_02c_pg_broker_enforces_workspace_isolation(
    pg_worker_db: AsyncEngine,
) -> None:
    """PgNotifyBroker isolates subscribers strictly by workspace_id."""
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    ev_a1 = _make_envelope(ws_a, "issue.created", seq=10)
    ev_b1 = _make_envelope(ws_b, "issue.created", seq=11)
    ev_a2 = _make_envelope(ws_a, "issue.updated", seq=12)

    pg_broker = PgNotifyBroker(str(pg_worker_db.url), channel=f"sec005_pg_{uuid.uuid4().hex[:8]}")
    got_pg_a: list[OutboxEnvelope] = []
    got_pg_b: list[OutboxEnvelope] = []
    try:
        t_pg_a = asyncio.create_task(
            _consume_broker(
                pg_broker, topic_pattern="issue.*", ws=ws_a, sink=got_pg_a, target_len=2
            )
        )
        t_pg_b = asyncio.create_task(
            _consume_broker(
                pg_broker, topic_pattern="issue.*", ws=ws_b, sink=got_pg_b, target_len=1
            )
        )
        await asyncio.sleep(0.05)

        await pg_broker.publish(ev_a1)
        await pg_broker.publish(ev_b1)
        await pg_broker.publish(ev_a2)

        await asyncio.wait_for(t_pg_a, timeout=2.0)
        await asyncio.wait_for(t_pg_b, timeout=2.0)

        assert [e.id for e in got_pg_a] == [ev_a1.id, ev_a2.id]
        assert [e.id for e in got_pg_b] == [ev_b1.id]
    finally:
        await pg_broker.close()


@pytest.mark.asyncio
async def test_02d_valkey_broker_cross_replica_workspace_isolation() -> None:
    """ValkeyBroker replicates across instances via Valkey Streams with workspace_id isolation."""
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    ev_a1 = _make_envelope(ws_a, "issue.created", seq=10)
    ev_b1 = _make_envelope(ws_b, "issue.created", seq=11)
    ev_a2 = _make_envelope(ws_a, "issue.updated", seq=12)

    shared_client = FakeValkeyStreamClient()
    replica_pub = ValkeyBroker(shared_client, stream_poll_block_ms=20)
    replica_sub = ValkeyBroker(shared_client, stream_poll_block_ms=20)
    got_vk_a: list[OutboxEnvelope] = []
    got_vk_b: list[OutboxEnvelope] = []
    try:
        t_vk_a = asyncio.create_task(
            _consume_broker(replica_sub, topic_pattern="*", ws=ws_a, sink=got_vk_a, target_len=2)
        )
        t_vk_b = asyncio.create_task(
            _consume_broker(replica_sub, topic_pattern="*", ws=ws_b, sink=got_vk_b, target_len=1)
        )
        await asyncio.sleep(0.05)

        # Publish strictly on replica_pub; replica_sub must receive via Valkey Stream xread
        await replica_pub.publish(ev_a1)
        await replica_pub.publish(ev_b1)
        await replica_pub.publish(ev_a2)

        await asyncio.wait_for(t_vk_a, timeout=2.0)
        await asyncio.wait_for(t_vk_b, timeout=2.0)

        assert [e.id for e in got_vk_a] == [ev_a1.id, ev_a2.id]
        assert [e.id for e in got_vk_b] == [ev_b1.id]
    finally:
        await replica_pub.close()
        await replica_sub.close()


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity (Diagnostics logging, ACLs, Resilience)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_03a_diagnostics_error_logs_warning_and_acls_enforced(
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OutboxRelay diagnostics failure logs at WARNING; replay & relay ACLs isolated."""

    class _BrokenEngine:
        def begin(self) -> object:
            err_msg = "simulated database failure"
            raise RuntimeError(err_msg)

    broker = ValkeyBroker(FakeValkeyStreamClient())
    relay = OutboxRelay(
        engine=_BrokenEngine(),  # type: ignore[arg-type]
        listen_dsn="postgresql://unused",
        broker=broker,
    )
    try:
        with caplog.at_level(logging.WARNING, logger="database.outbox.relay"):
            snap = await relay.get_diagnostics_snapshot()
        assert snap["outbox_pending_count"] == 0
        assert snap["outbox_dead_letter_count"] == 0
        assert any(
            rec.levelno >= logging.WARNING and "Could not count outbox events" in rec.message
            for rec in caplog.records
        )
    finally:
        await broker.close()

    # Check function ACLs as superuser
    for sig in (
        "public.fetch_replay_outbox_events(uuid,bigint,integer,integer)",
        "public.get_outbox_retention_stats(uuid,integer)",
        "public.get_outbox_missed_count(uuid,bigint,integer)",
    ):
        priv = (
            await db_session.execute(
                text(
                    "SELECT "
                    "  has_function_privilege('kanban_app', :sig, 'EXECUTE') AS app_ok, "
                    "  has_function_privilege('app_rls_reader', :sig, 'EXECUTE') AS rls_no, "
                    "  has_function_privilege('kanban_relay', :sig, 'EXECUTE') AS relay_no"
                ),
                {"sig": sig},
            )
        ).one()
        assert priv.app_ok is True
        assert priv.rls_no is False
        assert priv.relay_no is False


@pytest.mark.asyncio
async def test_03b_valkey_stream_error_and_malformed_entry_resilience(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """ValkeyBroker stream reader survives transient xread failures and malformed payloads."""

    class _FlakyClient(FakeValkeyStreamClient):
        def __init__(self) -> None:
            super().__init__()
            self._calls = 0

        async def xread(
            self,
            streams: Mapping[str, str],
            *,
            count: int = 100,
            block_ms: int = 1000,
        ) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
            self._calls += 1
            if self._calls == 1:
                err_msg = "transient stream hiccup"
                raise ConnectionError(err_msg)
            return await super().xread(streams, count=count, block_ms=block_ms)

    client = _FlakyClient()
    ws_a = uuid.uuid4()
    broker = ValkeyBroker(client, stream_poll_block_ms=10)
    await client.xadd(broker._stream_name, {"broker_id": "other", "event": "not-json"})  # noqa: SLF001
    await client.xadd(broker._stream_name, {"broker_id": "other"})  # noqa: SLF001
    valid_env = _make_envelope(ws_a, "doc.updated", seq=99)
    await client.xadd(
        broker._stream_name,  # noqa: SLF001
        {"broker_id": "other", "event": valid_env.to_wire_json()},
    )

    got: list[OutboxEnvelope] = []
    try:

        async def _sub() -> None:
            async for item in broker.subscribe("*", workspace_id=ws_a):
                got.append(item)
                break

        with caplog.at_level(logging.WARNING, logger="database.outbox.valkey_broker"):
            task = asyncio.create_task(_sub())
            await asyncio.wait_for(task, timeout=2.0)

        assert len(got) == 1
        assert got[0].id == valid_env.id
        assert any("Valkey stream xread error" in r.message for r in caplog.records)
        assert any(
            "Failed to deserialize Valkey stream envelope" in r.message for r in caplog.records
        )
    finally:
        await broker.close()


@pytest.mark.asyncio
async def test_03c_relay_hooks_and_pg_broker_diagnostics_parity(
    pg_worker_db: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OutboxRelay hooks/status, formatter, and PgNotifyBroker diagnostics operate cleanly."""
    pg_broker = PgNotifyBroker(str(pg_worker_db.url), channel=f"diag_pg_{uuid.uuid4().hex[:8]}")
    try:
        snap_init = pg_broker.get_diagnostics_snapshot()
        assert snap_init["broker_kind"] == "pg_notify"
        assert snap_init["listener_connected"] is False
        assert snap_init["publisher_connected"] is False
        assert pg_broker.get_status() == snap_init
        await pg_broker._ensure_listener()  # noqa: SLF001
        await pg_broker._ensure_publisher()  # noqa: SLF001
        snap_conn = pg_broker.get_diagnostics_snapshot()
        assert snap_conn["listener_connected"] is True
        assert snap_conn["publisher_connected"] is True
    finally:
        await pg_broker.close()

    class _EmptyMappingsResult:
        def mappings(self) -> _EmptyMappingsResult:
            return self

        def first(self) -> None:
            return None

    class _FakeConn:
        async def execute(self, *_args: object, **_kwargs: object) -> _EmptyMappingsResult:
            return _EmptyMappingsResult()

    class _FakeEngine:
        @contextlib.asynccontextmanager
        async def begin(self) -> AsyncIterator[_FakeConn]:
            yield _FakeConn()

    mock_broker = MockRecordingBroker()
    items = [ev async for ev in mock_broker.subscribe("*", workspace_id=uuid.uuid4())]
    assert items == []

    seen: list[uuid.UUID] = []

    async def _good_hook(env: OutboxEnvelope) -> None:
        seen.append(env.id)

    async def _bad_hook(_env: OutboxEnvelope) -> None:
        err_msg = "hook boom"
        raise RuntimeError(err_msg)

    relay = OutboxRelay(
        engine=_FakeEngine(),  # type: ignore[arg-type]
        listen_dsn="postgresql://unused",
        broker=mock_broker,
    )
    assert relay.is_running is False
    relay.add_event_hook(_good_hook)
    relay.add_event_hook(_bad_hook)

    snap_empty = await relay.get_diagnostics_snapshot()
    assert snap_empty["outbox_pending_count"] == 0
    assert snap_empty["outbox_dead_letter_count"] == 0

    env = _make_envelope(uuid.uuid4(), "issue.hooked", seq=7)
    with caplog.at_level(logging.WARNING, logger="database.outbox.relay"):
        await relay._invoke_event_hooks(env)  # noqa: SLF001
    assert seen == [env.id]
    assert any("Event hook error" in r.message for r in caplog.records)

    fmt = _DatabaseOutboxFormatter("%(message)s")
    rec = logging.LogRecord("test", logging.INFO, "", 0, "👍 already tagged", None, None)
    assert fmt.format(rec) == "👍 already tagged"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_04_null_arguments_savepoint_and_broker_boundaries(
    db_session: AsyncSession,
    pg_worker_db: AsyncEngine,
) -> None:
    """NULL workspace args fail inside SAVEPOINT; multi-tenant wildcard & close parity work."""
    ws_id = await _create_workspace(db_session, slug=f"sec005-bnd-{uuid.uuid4().hex[:6]}")
    uid, _ = await _create_user(db_session, ws_id, display_name="Boundary User")
    await _bind_clean(db_session, principal_id=uid, workspace_id=ws_id)

    for sql_call in (
        "SELECT * FROM fetch_replay_outbox_events(NULL, 0, 60, 10)",
        "SELECT * FROM get_outbox_retention_stats(NULL, 60)",
        "SELECT get_outbox_missed_count(NULL, 0, 60)",
    ):
        with pytest.raises(SQLAlchemyError) as exc_info:
            async with db_session.begin_nested():
                await db_session.execute(text(sql_call))
        assert "NULL_ARGUMENT" in str(exc_info.value)

    # Wire size boundary and build_realtime_broker parity
    oversized = OutboxEnvelope(
        id=uuid.uuid4(),
        seq=1,
        workspace_id=ws_id,
        project_id=None,
        object_id=None,
        topic="issue.updated",
        payload={"blob": "x" * 8000},
        created_at=datetime.now(UTC),
    )
    with pytest.raises(OutboxPayloadTooLargeError):
        oversized.to_wire_json()

    # Multi-tenant wildcard (workspace_id=None) coexists safely with workspace-scoped subscriber
    shared_vk = FakeValkeyStreamClient()
    vk_broker = build_realtime_broker(
        "production",
        pg_dsn=str(pg_worker_db.url),
        valkey_client=shared_vk,
    )
    assert isinstance(vk_broker, ValkeyBroker)
    ws_other = uuid.uuid4()
    got_all: list[OutboxEnvelope] = []
    got_scoped: list[OutboxEnvelope] = []
    try:

        async def _sub_all() -> None:
            async for item in vk_broker.subscribe("*"):
                got_all.append(item)
                if len(got_all) >= 2:
                    break

        async def _sub_scoped() -> None:
            async for item in vk_broker.subscribe("*", workspace_id=ws_id):
                got_scoped.append(item)
                break

        t_all = asyncio.create_task(_sub_all())
        t_scoped = asyncio.create_task(_sub_scoped())
        await asyncio.sleep(0.05)

        await vk_broker.publish(_make_envelope(ws_other, "issue.created", seq=1))
        await vk_broker.publish(_make_envelope(ws_id, "issue.created", seq=2))

        await asyncio.wait_for(t_all, timeout=2.0)
        await asyncio.wait_for(t_scoped, timeout=2.0)
        assert len(got_all) == 2
        assert len(got_scoped) == 1
        assert got_scoped[0].workspace_id == ws_id
    finally:
        await vk_broker.close()
        with contextlib.suppress(RuntimeError):
            await vk_broker.publish(_make_envelope(ws_id, "issue.created", seq=3))
