# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security unit tests for KAN-738 (SEC-DBRLS-013): Activity Ledger Integrity.

Covers all 4 mandatory test categories under non-superuser kanban_app (FORCE RLS),
kanban_migrator, kb_auth_owner, and superuser with strict trigger enforcement:
1. Authorized Happy-Path Non-Regression (encryption_ver 0, 1, 2 chain + FK + kb_auth_owner).
2. Exploit / Bypass Closure (recorded_at spoofing, CHECK constraints, v2 hash collision
   resistance, TRUNCATE blocking, chain_heads immutability, kb_auth_owner policy narrowing,
   shredded_by_id FK).
3. Environment & Mode Compatibility Parity (dynamic partition TRUNCATE trigger + TZ parity).
4. Resource, Concurrency & Boundary Limits (nonce/aad exact boundaries, forward head update,
   SAVEPOINT-isolated kanban_app cross-tenant RLS).
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from database.models.activity_key import ActivityRecordKey
from database.tests.conftest import bind_ctx, bootstrap_workspace_admin

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def _pgcode(exc: BaseException) -> str | None:
    """Extract PostgreSQL SQLSTATE / pgcode from a SQLAlchemy DBAPIError."""
    orig = getattr(exc, "orig", None)
    code = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    return str(code) if code is not None else None


async def _exec_in_savepoint(
    session: AsyncSession,
    sql: str,
    params: dict[str, object] | None = None,
    *,
    role: str | None = None,
    enforce_super: bool = False,
) -> None:
    """Execute a single SQL statement inside a nested savepoint with optional role/GUC."""
    async with session.begin_nested():
        if role is not None:
            await session.execute(text(f"SET LOCAL ROLE {role}"))
        if enforce_super:
            await session.execute(
                text("SET LOCAL app.enforce_immutable_triggers_on_superuser = 'true'")
            )
        await session.execute(text(sql), params or {})


async def _create_principal(
    session: AsyncSession,
    ws_id: uuid.UUID,
    name: str = "Shred Operator",
) -> uuid.UUID:
    """Provision a principal in the workspace under migrator/superuser authority."""
    orig_user = await session.scalar(text("SELECT current_user"))
    p_id = uuid.uuid4()
    await session.execute(text("RESET SESSION AUTHORIZATION"))
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name) "
            "VALUES (:id, 'USER', :ws_id, :name)"
        ),
        {"id": p_id, "ws_id": ws_id, "name": name},
    )
    if orig_user == "kanban_app":
        await session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    elif orig_user:
        await session.execute(text(f"SET LOCAL SESSION AUTHORIZATION {orig_user}"))
    return p_id


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_dbrls_013_happy_path_v0_v1_v2_chain_and_fk(
    app_session: AsyncSession,
) -> None:
    """Category 1: v0, v1, and v2 encrypted rows append, verify, and honor shredded_by_id FK."""
    ws_id, admin_id = await bootstrap_workspace_admin(app_session, name="SEC-013 Happy WS")
    cur_role = await app_session.scalar(text("SELECT current_user"))
    assert cur_role == "kanban_app"

    # 1. Append v0 plaintext record
    r0 = await app_session.scalar(
        text(
            "SELECT append_activity(:ws, NULL, NULL, :actor, 'PLAINTEXT_EVENT', "
            "CAST(:payload AS jsonb))"
        ),
        {"ws": ws_id, "actor": admin_id, "payload": json.dumps({"msg": "hello"})},
    )
    assert isinstance(r0, uuid.UUID)

    # 2. Append v1 legacy encrypted record with '{"encrypted": true, "v": 1}'
    nonce_12 = os.urandom(12)
    aad_32 = hashlib.sha256(b"aad-v1").digest()
    ct_1 = os.urandom(32)
    r1 = await app_session.scalar(
        text(
            "SELECT append_activity(:ws, NULL, NULL, :actor, 'LEGACY_ENC_EVENT', "
            "CAST(:payload AS jsonb), 1::smallint, :ct, :nonce, :aad, :aid)"
        ),
        {
            "ws": ws_id,
            "actor": admin_id,
            "payload": json.dumps({"encrypted": True, "v": 1}),
            "ct": ct_1,
            "nonce": nonce_12,
            "aad": aad_32,
            "aid": uuid.uuid4(),
        },
    )
    assert isinstance(r1, uuid.UUID)

    # 3. Append v2 hardened encrypted record with payload = '{}'
    act_v2_id = uuid.uuid4()
    nonce_v2 = os.urandom(12)
    aad_v2 = hashlib.sha256(b"aad-v2").digest()
    ct_v2 = os.urandom(48)
    r2 = await app_session.scalar(
        text(
            "SELECT append_activity(:ws, NULL, NULL, :actor, 'HARDENED_ENC_EVENT', "
            "'{}'::jsonb, 2::smallint, :ct, :nonce, :aad, :aid)"
        ),
        {
            "ws": ws_id,
            "actor": admin_id,
            "ct": ct_v2,
            "nonce": nonce_v2,
            "aad": aad_v2,
            "aid": act_v2_id,
        },
    )
    assert r2 == act_v2_id

    # 4. Store ActivityRecordKey referencing valid shredded_by_id principal
    key_rec = ActivityRecordKey(
        workspace_id=ws_id,
        activity_id=act_v2_id,
        wrapped_dek=None,
        dek_nonce=None,
        dek_kid="kek-v1",
        shredded_at=datetime.now(UTC),
        shredded_by_id=admin_id,
        shred_reason="Authorized erasure",
    )
    app_session.add(key_rec)
    await app_session.flush()

    # 5. Verify full mixed v0+v1+v2 hash chain
    rep = (
        (
            await app_session.execute(
                text(
                    "SELECT is_valid, checked_rows, first_broken_seq, failure_reason "
                    "FROM verify_activity_chain(:ws)"
                ),
                {"ws": ws_id},
            )
        )
        .mappings()
        .one()
    )
    assert rep["is_valid"] is True
    assert rep["checked_rows"] == 3
    assert rep["first_broken_seq"] is None
    assert rep["failure_reason"] is None


@pytest.mark.asyncio
async def test_sec_dbrls_013_kb_auth_owner_can_append_activity(
    db_session: AsyncSession,
) -> None:
    """Category 1b: kb_auth_owner retains SELECT/INSERT on activity_records via narrowed RLS."""
    ws_id, admin_id = await bootstrap_workspace_admin(db_session, name="SEC-013 AuthOwner WS")
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    await db_session.execute(text("SET LOCAL ROLE kb_auth_owner"))

    act_id = await db_session.scalar(
        text(
            "SELECT append_activity_internal(:ws, NULL, NULL, :actor, 'AUTH_BREAK_GLASS', "
            '\'{"source": "recovery"}\'::jsonb)'
        ),
        {"ws": ws_id, "actor": admin_id},
    )
    assert isinstance(act_id, uuid.UUID)

    row_cnt = await db_session.scalar(
        text("SELECT count(*) FROM activity_records WHERE workspace_id = :ws AND id = :id"),
        {"ws": ws_id, "id": act_id},
    )
    assert row_cnt == 1

    rep = (
        (
            await db_session.execute(
                text("SELECT is_valid, checked_rows FROM verify_activity_chain(:ws)"),
                {"ws": ws_id},
            )
        )
        .mappings()
        .one()
    )
    assert rep["is_valid"] is True
    assert rep["checked_rows"] == 1


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-DBRLS-013 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_dbrls_013_recorded_at_spoofing_blocked(
    app_session: AsyncSession,
    db_session: AsyncSession,
) -> None:
    """Category 2a: Spoofed recorded_at is overwritten (same-month) or rejected (cross-month)."""
    ws_id, admin_id = await bootstrap_workspace_admin(app_session, name="SEC-013 Spoof TS WS")
    now_utc = datetime.now(UTC)
    same_month_past = now_utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if abs((now_utc - same_month_past).total_seconds()) < 120:
        same_month_past = now_utc + timedelta(hours=2)
    same_month_future = now_utc.replace(day=28, hour=23, minute=59, second=59, microsecond=0)
    if abs((same_month_future - now_utc).total_seconds()) < 120:
        same_month_future = now_utc.replace(day=15, hour=12, minute=0, second=0, microsecond=0)

    # 1. Non-superuser kanban_app same-month spoofs are overwritten to clock_timestamp()
    for spoof_ts in (same_month_past, same_month_future):
        row = (
            (
                await app_session.execute(
                    text(
                        "INSERT INTO activity_records ("
                        "  workspace_id, actor_id, event_type, payload, recorded_at"
                        ") VALUES ("
                        "  :ws, :actor, 'SPOOF_TIME_TEST', '{}'::jsonb, :ts"
                        ") RETURNING recorded_at, tableoid::regclass::text AS part_name"
                    ),
                    {"ws": ws_id, "actor": admin_id, "ts": spoof_ts},
                )
            )
            .mappings()
            .one()
        )
        assert row["recorded_at"] != spoof_ts
        assert abs((row["recorded_at"] - now_utc).total_seconds()) < 60
        expected_part = f"activity_records_y{now_utc:%Y}m{now_utc:%m}"
        assert row["part_name"] == expected_part

    # 2. Cross-month spoofs (missing partition -> 23514; different partition -> 0A000) fail closed
    cross_month_existing = now_utc + timedelta(days=45)
    for bad_ts in (
        datetime(2020, 1, 1, 0, 0, 0, tzinfo=UTC),
        datetime(2099, 6, 15, 12, 0, 0, tzinfo=UTC),
        cross_month_existing,
    ):
        with pytest.raises(DBAPIError) as exc_part:
            await _exec_in_savepoint(
                app_session,
                "INSERT INTO activity_records ("
                "  workspace_id, actor_id, event_type, payload, recorded_at"
                ") VALUES (:ws, :actor, 'CROSS_MONTH_SPOOF', '{}'::jsonb, :ts)",
                {"ws": ws_id, "actor": admin_id, "ts": bad_ts},
            )
        assert _pgcode(exc_part.value) in ("23514", "0A000")

    # 3. Non-superuser roles kanban_migrator and kb_auth_owner cannot spoof recorded_at either
    await app_session.execute(text("RESET SESSION AUTHORIZATION"))
    for role_name in ("kanban_migrator", "kb_auth_owner"):
        await app_session.execute(text(f"SET LOCAL ROLE {role_name}"))
        rec_at = await app_session.scalar(
            text(
                "INSERT INTO activity_records ("
                "  workspace_id, actor_id, event_type, payload, recorded_at"
                ") VALUES ("
                "  :ws, :actor, 'ROLE_SPOOF_TIME', '{}'::jsonb, :ts"
                ") RETURNING recorded_at"
            ),
            {"ws": ws_id, "actor": admin_id, "ts": same_month_past},
        )
        assert rec_at != same_month_past
        assert abs((rec_at - now_utc).total_seconds()) < 60
        await app_session.execute(text("RESET ROLE"))

    # 4. Superuser with app.enforce_immutable_triggers_on_superuser = 'true' also stamps clock
    await db_session.execute(text("SET LOCAL app.enforce_immutable_triggers_on_superuser = 'true'"))
    rec_super = await db_session.scalar(
        text(
            "INSERT INTO activity_records ("
            "  workspace_id, actor_id, event_type, payload, recorded_at"
            ") VALUES ("
            "  :ws, :actor, 'SUPER_SPOOF_TIME', '{}'::jsonb, :ts"
            ") RETURNING recorded_at"
        ),
        {"ws": ws_id, "actor": admin_id, "ts": same_month_past},
    )
    assert rec_super != same_month_past
    assert abs((rec_super - now_utc).total_seconds()) < 60


@pytest.mark.asyncio
async def test_sec_dbrls_013_encryption_envelope_checks(
    app_session: AsyncSession,
) -> None:
    """Category 2b: CHECK constraints reject malformed encryption_ver and envelope fields."""
    ws_id, admin_id = await bootstrap_workspace_admin(app_session, name="SEC-013 Envelope WS")
    valid_ct = b"ciphertext-bytes"
    valid_nonce = os.urandom(12)
    valid_aad = hashlib.sha256(b"aad").digest()

    async def _expect_check_violation(sql: str, params: dict[str, object]) -> None:
        with pytest.raises(IntegrityError) as exc_info:
            await _exec_in_savepoint(app_session, sql, params)
        assert _pgcode(exc_info.value) == "23514"

    insert_sql = (
        "INSERT INTO activity_records ("
        "  workspace_id, actor_id, event_type, payload, encryption_ver, "
        "  payload_ciphertext, payload_nonce, payload_aad_sha256"
        ") VALUES ("
        "  :ws, :actor, 'ENV_CHECK_TEST', CAST(:payload AS jsonb), :ver, :ct, :nonce, :aad"
        ")"
    )

    # Unsupported encryption_ver (-1, 3)
    for bad_ver in (-1, 3):
        await _expect_check_violation(
            insert_sql,
            {
                "ws": ws_id,
                "actor": admin_id,
                "payload": "{}",
                "ver": bad_ver,
                "ct": valid_ct,
                "nonce": valid_nonce,
                "aad": valid_aad,
            },
        )

    # encryption_ver = 0 with any encrypted column populated
    for field_set in (
        {"ct": valid_ct, "nonce": None, "aad": None},
        {"ct": None, "nonce": valid_nonce, "aad": None},
        {"ct": None, "nonce": None, "aad": valid_aad},
    ):
        await _expect_check_violation(
            insert_sql,
            {"ws": ws_id, "actor": admin_id, "payload": "{}", "ver": 0, **field_set},
        )

    # encryption_ver = 1 with arbitrary non-marker payload (secret smuggling)
    await _expect_check_violation(
        insert_sql,
        {
            "ws": ws_id,
            "actor": admin_id,
            "payload": '{"leaked_secret": "sk-live-123"}',
            "ver": 1,
            "ct": valid_ct,
            "nonce": valid_nonce,
            "aad": valid_aad,
        },
    )

    # encryption_ver = 2 with ANY non-empty payload (even legacy v1 markers rejected)
    for non_empty in ('{"encrypted": true}', '{"encrypted": true, "v": 1}', '{"k": "v"}'):
        await _expect_check_violation(
            insert_sql,
            {
                "ws": ws_id,
                "actor": admin_id,
                "payload": non_empty,
                "ver": 2,
                "ct": valid_ct,
                "nonce": valid_nonce,
                "aad": valid_aad,
            },
        )

    # encryption_ver IN (1, 2) with missing ciphertext, bad nonce length, or bad aad_sha256 length
    for ver in (1, 2):
        await _expect_check_violation(
            insert_sql,
            {
                "ws": ws_id,
                "actor": admin_id,
                "payload": "{}",
                "ver": ver,
                "ct": None,
                "nonce": valid_nonce,
                "aad": valid_aad,
            },
        )
        await _expect_check_violation(
            insert_sql,
            {
                "ws": ws_id,
                "actor": admin_id,
                "payload": "{}",
                "ver": ver,
                "ct": valid_ct,
                "nonce": b"short",
                "aad": valid_aad,
            },
        )
        await _expect_check_violation(
            insert_sql,
            {
                "ws": ws_id,
                "actor": admin_id,
                "payload": "{}",
                "ver": ver,
                "ct": valid_ct,
                "nonce": valid_nonce,
                "aad": b"short-aad",
            },
        )


@pytest.mark.asyncio
async def test_sec_dbrls_013_v2_hash_collision_resistance(
    db_session: AsyncSession,
) -> None:
    """Category 2c: v2 length-delimited hash rejects boundary shifts and version downgrades."""
    ws_id, admin_id = await bootstrap_workspace_admin(db_session, name="SEC-013 Hash V2 WS")
    prev = bytes(32)
    rec_id = uuid.uuid4()
    ts = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    aad = hashlib.sha256(b"aad-fixed").digest()

    # Boundary-shifted pair: ct_a || nonce_a == ct_b || nonce_b
    ct_a = b"AAAABBBB"
    nonce_a = b"CCCCDDDD0000"  # 12 bytes
    ct_b = b"AAAABBBBCCCC"
    nonce_b = b"DDDD0000"  # shifted boundary

    hash_sql = text(
        "SELECT compute_activity_row_hash("
        "  :prev, :ws, 1, :id, NULL, NULL, :actor, 'TEST_EVENT', :ts, '{}'::jsonb, "
        "  CAST(:ver AS smallint), :ct, :nonce, :aad"
        ")"
    )
    base_params: dict[str, object] = {
        "prev": prev,
        "ws": ws_id,
        "id": rec_id,
        "actor": admin_id,
        "ts": ts,
        "aad": aad,
    }
    h_v1_a = await db_session.scalar(
        hash_sql, {**base_params, "ver": 1, "ct": ct_a, "nonce": nonce_a}
    )
    h_v1_b = await db_session.scalar(
        hash_sql, {**base_params, "ver": 1, "ct": ct_b, "nonce": nonce_b}
    )
    assert h_v1_a == h_v1_b  # Historical v1 concatenated without lengths

    h_v2_a = await db_session.scalar(
        hash_sql, {**base_params, "ver": 2, "ct": ct_a, "nonce": nonce_a}
    )
    h_v2_b = await db_session.scalar(
        hash_sql, {**base_params, "ver": 2, "ct": ct_b, "nonce": nonce_b}
    )
    assert h_v2_a != h_v2_b  # v2 length-delimited encoding eliminates boundary-shift collision
    assert h_v2_a != h_v1_a  # v2 domain-separated from v1

    # Tampering encryption_ver on a persisted v2 row triggers ROW_HASH_MISMATCH
    await db_session.execute(
        text(
            "SELECT append_activity(:ws, NULL, NULL, :actor, 'TAMPER_VER_TEST', "
            "'{}'::jsonb, 2::smallint, :ct, :nonce, :aad, :aid)"
        ),
        {
            "ws": ws_id,
            "actor": admin_id,
            "ct": ct_a,
            "nonce": nonce_a,
            "aad": aad,
            "aid": rec_id,
        },
    )
    await db_session.execute(text("ALTER TABLE activity_records DISABLE TRIGGER USER"))
    await db_session.execute(
        text(
            "UPDATE activity_records SET encryption_ver = 1 WHERE workspace_id = :ws AND id = :id"
        ),
        {"ws": ws_id, "id": rec_id},
    )
    await db_session.execute(text("ALTER TABLE activity_records ENABLE TRIGGER USER"))

    rep = (
        (
            await db_session.execute(
                text("SELECT is_valid, failure_reason FROM verify_activity_chain(:ws)"),
                {"ws": ws_id},
            )
        )
        .mappings()
        .one()
    )
    assert rep["is_valid"] is False
    assert rep["failure_reason"] == "ROW_HASH_MISMATCH"


@pytest.mark.asyncio
async def test_sec_dbrls_013_truncate_blocked(
    db_session: AsyncSession,
) -> None:
    """Category 2d: TRUNCATE on activity_records and child partitions is blocked."""
    ws_id, admin_id = await bootstrap_workspace_admin(db_session, name="SEC-013 Truncate WS")
    part_name = await db_session.scalar(
        text(
            "INSERT INTO activity_records (workspace_id, actor_id, event_type, payload) "
            "VALUES (:ws, :actor, 'TRUNCATE_TEST', '{}'::jsonb) "
            "RETURNING tableoid::regclass::text"
        ),
        {"ws": ws_id, "actor": admin_id},
    )
    assert isinstance(part_name, str)
    assert part_name.startswith("activity_records_y")

    # 1. kanban_app & kb_auth_owner rejected at privilege layer (42501)
    for role_name in ("kanban_app", "kb_auth_owner"):
        with pytest.raises((ProgrammingError, DBAPIError)) as exc_priv:
            await _exec_in_savepoint(db_session, "TRUNCATE activity_records", role=role_name)
        assert _pgcode(exc_priv.value) == "42501"

    # 2. kanban_migrator (table owner!) blocked by BEFORE TRUNCATE trigger on parent & partition
    for target in ("activity_records", part_name):
        with pytest.raises(DBAPIError) as exc_trig:
            await _exec_in_savepoint(db_session, f"TRUNCATE {target}", role="kanban_migrator")
        assert _pgcode(exc_trig.value) == "42501"
        assert "ACTIVITY_LEDGER_IMMUTABLE" in str(exc_trig.value)

    # 3. Superuser with app.enforce_immutable_triggers_on_superuser='true' blocked by trigger
    with pytest.raises(DBAPIError) as exc_super:
        await _exec_in_savepoint(db_session, "TRUNCATE activity_records", enforce_super=True)
    assert _pgcode(exc_super.value) == "42501"
    assert "ACTIVITY_LEDGER_IMMUTABLE" in str(exc_super.value)


@pytest.mark.asyncio
async def test_sec_dbrls_013_chain_head_and_kb_auth_owner_hardening(
    db_session: AsyncSession,
) -> None:
    """Category 2e: Chain-head immutability trigger and narrowed kb_auth_owner policies."""
    ws1_id, admin1_id = await bootstrap_workspace_admin(db_session, name="SEC-013 Head WS1")
    ws2_id, _ = await bootstrap_workspace_admin(db_session, name="SEC-013 Head WS2")

    await db_session.execute(
        text("SELECT append_activity(:ws, NULL, NULL, :actor, 'HEAD_EVT_1', '{}'::jsonb)"),
        {"ws": ws1_id, "actor": admin1_id},
    )
    await db_session.execute(
        text("SELECT append_activity(:ws, NULL, NULL, :actor, 'HEAD_EVT_2', '{}'::jsonb)"),
        {"ws": ws1_id, "actor": admin1_id},
    )

    # 1. DELETE from activity_chain_heads blocked by trigger even for kanban_migrator & superuser
    for role in ("kanban_migrator", None):
        with pytest.raises(DBAPIError) as exc_del:
            await _exec_in_savepoint(
                db_session,
                "DELETE FROM activity_chain_heads WHERE workspace_id = :ws",
                {"ws": ws1_id},
                role=role,
            )
        assert _pgcode(exc_del.value) == "42501"
        assert "ACTIVITY_CHAIN_HEAD_IMMUTABLE" in str(exc_del.value)

    # 2. Regression or same-seq hash rewrite on activity_chain_heads blocked
    for bad_seq in (0, 1, 2):
        with pytest.raises(DBAPIError) as exc_reg:
            await _exec_in_savepoint(
                db_session,
                "UPDATE activity_chain_heads "
                "SET last_seq = :seq, last_hash = :h "
                "WHERE workspace_id = :ws",
                {"seq": bad_seq, "h": bytes(32), "ws": ws1_id},
            )
        assert _pgcode(exc_reg.value) == "42501"
        assert "ACTIVITY_CHAIN_HEAD_IMMUTABLE" in str(exc_reg.value)

    # 3. Mutating workspace_id on activity_chain_heads blocked
    with pytest.raises(DBAPIError) as exc_ws:
        await _exec_in_savepoint(
            db_session,
            "UPDATE activity_chain_heads "
            "SET workspace_id = :ws2, last_seq = 99 "
            "WHERE workspace_id = :ws1",
            {"ws1": ws1_id, "ws2": ws2_id},
        )
    assert _pgcode(exc_ws.value) == "42501"
    assert "ACTIVITY_CHAIN_HEAD_IMMUTABLE" in str(exc_ws.value)

    # 4. kb_auth_owner cannot UPDATE/DELETE activity_records or DELETE activity_chain_heads
    for bad_sql in (
        "UPDATE activity_records SET event_type = 'TAMPERED' WHERE workspace_id = :ws",
        "DELETE FROM activity_records WHERE workspace_id = :ws",
        "DELETE FROM activity_chain_heads WHERE workspace_id = :ws",
    ):
        with pytest.raises(DBAPIError) as exc_auth:
            await _exec_in_savepoint(db_session, bad_sql, {"ws": ws1_id}, role="kb_auth_owner")
        assert _pgcode(exc_auth.value) == "42501"

    # 5. Catalog assertion: zero FOR ALL/DELETE/activity_records UPDATE policies for kb_auth_owner
    pols = (
        (
            await db_session.execute(
                text(
                    "SELECT tablename, policyname, cmd "
                    "FROM pg_policies "
                    "WHERE schemaname = 'public' "
                    "  AND tablename IN ('activity_records', 'activity_chain_heads') "
                    "  AND 'kb_auth_owner' = ANY(roles)"
                )
            )
        )
        .mappings()
        .all()
    )
    ar_cmds = {p["cmd"] for p in pols if p["tablename"] == "activity_records"}
    ach_cmds = {p["cmd"] for p in pols if p["tablename"] == "activity_chain_heads"}
    assert ar_cmds == {"SELECT", "INSERT"}
    assert ach_cmds == {"SELECT", "INSERT", "UPDATE"}


@pytest.mark.asyncio
async def test_sec_dbrls_013_shredded_by_id_fk_enforced(
    app_session: AsyncSession,
) -> None:
    """Category 2f: activity_record_keys.shredded_by_id enforces FK to principals(id)."""
    ws_id, _ = await bootstrap_workspace_admin(app_session, name="SEC-013 FK WS")
    missing_principal = uuid.uuid4()

    with pytest.raises(IntegrityError) as exc_fk:
        await _exec_in_savepoint(
            app_session,
            "INSERT INTO activity_record_keys ("
            "  workspace_id, activity_id, dek_kid, shredded_at, shredded_by_id"
            ") VALUES ("
            "  :ws, :act, 'kek-v1', clock_timestamp(), :bad_pid"
            ")",
            {"ws": ws_id, "act": uuid.uuid4(), "bad_pid": missing_principal},
        )
    assert _pgcode(exc_fk.value) == "23503"

    # Deleting a principal sets shredded_by_id to NULL (ON DELETE SET NULL)
    op_id = await _create_principal(app_session, ws_id, "Temp Operator")
    act_id = uuid.uuid4()
    await app_session.execute(
        text(
            "INSERT INTO activity_record_keys ("
            "  workspace_id, activity_id, dek_kid, shredded_at, shredded_by_id"
            ") VALUES ("
            "  :ws, :act, 'kek-v1', clock_timestamp(), :pid"
            ")"
        ),
        {"ws": ws_id, "act": act_id, "pid": op_id},
    )
    await app_session.execute(text("RESET SESSION AUTHORIZATION"))
    await app_session.execute(text("DELETE FROM principals WHERE id = :pid"), {"pid": op_id})
    await app_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    shredder = await app_session.scalar(
        text(
            "SELECT shredded_by_id FROM activity_record_keys "
            "WHERE workspace_id = :ws AND activity_id = :act"
        ),
        {"ws": ws_id, "act": act_id},
    )
    assert shredder is None


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_dbrls_013_partition_and_timezone_parity(
    db_session: AsyncSession,
) -> None:
    """Category 3: Newly created partitions inherit FORCE RLS + BEFORE TRUNCATE; TZ invariant."""
    ws_id, admin_id = await bootstrap_workspace_admin(db_session, name="SEC-013 Parity WS")

    created = await db_session.scalar(
        text("SELECT ensure_activity_partitions('2028-06-15 00:00:00+00'::timestamptz, 0, 0)")
    )
    assert created == 1

    # Verify FORCE RLS and BEFORE TRUNCATE trigger exist on new partition
    part_meta = (
        (
            await db_session.execute(
                text(
                    "SELECT c.relrowsecurity, c.relforcerowsecurity "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relname = 'activity_records_y2028m06'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert part_meta["relrowsecurity"] is True
    assert part_meta["relforcerowsecurity"] is True

    with pytest.raises(DBAPIError) as exc_part_trunc:
        await _exec_in_savepoint(
            db_session,
            "TRUNCATE activity_records_y2028m06",
            role="kanban_migrator",
        )
    assert _pgcode(exc_part_trunc.value) == "42501"
    assert "ACTIVITY_LEDGER_IMMUTABLE" in str(exc_part_trunc.value)

    # Verify v2 chain verification across distinct PostgreSQL session timezones
    await db_session.execute(
        text(
            "SELECT append_activity(:ws, NULL, NULL, :actor, 'TZ_V2_EVENT', "
            "'{}'::jsonb, 2::smallint, :ct, :nonce, :aad, :aid)"
        ),
        {
            "ws": ws_id,
            "actor": admin_id,
            "ct": os.urandom(32),
            "nonce": os.urandom(12),
            "aad": hashlib.sha256(b"tz-aad").digest(),
            "aid": uuid.uuid4(),
        },
    )
    for tz in ("UTC", "America/New_York", "Asia/Tokyo"):
        await db_session.execute(text(f"SET LOCAL TIME ZONE '{tz}'"))
        rep = (
            (
                await db_session.execute(
                    text("SELECT is_valid, checked_rows FROM verify_activity_chain(:ws)"),
                    {"ws": ws_id},
                )
            )
            .mappings()
            .one()
        )
        assert rep["is_valid"] is True
        assert rep["checked_rows"] == 1


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_dbrls_013_boundary_and_rls_limits(
    app_session: AsyncSession,
) -> None:
    """Category 4: Exact nonce/aad byte-length boundaries and SAVEPOINT-isolated tenant RLS."""
    ws1_id, admin1_id = await bootstrap_workspace_admin(app_session, name="SEC-013 Boundary WS1")
    ws2_id, admin2_id = await bootstrap_workspace_admin(app_session, name="SEC-013 Boundary WS2")

    # Bind to ws1 as kanban_app
    await bind_ctx(app_session, principal_id=admin1_id, workspace_id=ws1_id)

    # Exact nonce lengths: 11 (fail), 12 (pass), 13 (fail)
    valid_ct = os.urandom(16)
    valid_aad = os.urandom(32)
    for bad_len in (11, 13):
        with pytest.raises(IntegrityError) as exc_n:
            await _exec_in_savepoint(
                app_session,
                "SELECT append_activity(:ws, NULL, NULL, :actor, 'NONCE_BND', "
                "'{}'::jsonb, 2::smallint, :ct, :nonce, :aad, :aid)",
                {
                    "ws": ws1_id,
                    "actor": admin1_id,
                    "ct": valid_ct,
                    "nonce": os.urandom(bad_len),
                    "aad": valid_aad,
                    "aid": uuid.uuid4(),
                },
            )
        assert _pgcode(exc_n.value) == "23514"

    # Exact aad lengths: 31 (fail), 32 (pass), 33 (fail)
    valid_nonce = os.urandom(12)
    for bad_aad_len in (31, 33):
        with pytest.raises(IntegrityError) as exc_a:
            await _exec_in_savepoint(
                app_session,
                "SELECT append_activity(:ws, NULL, NULL, :actor, 'AAD_BND', "
                "'{}'::jsonb, 2::smallint, :ct, :nonce, :aad, :aid)",
                {
                    "ws": ws1_id,
                    "actor": admin1_id,
                    "ct": valid_ct,
                    "nonce": valid_nonce,
                    "aad": os.urandom(bad_aad_len),
                    "aid": uuid.uuid4(),
                },
            )
        assert _pgcode(exc_a.value) == "23514"

    # Exact 12-byte nonce + 32-byte aad passes in ws1
    v2_id = await app_session.scalar(
        text(
            "SELECT append_activity(:ws, NULL, NULL, :actor, 'EXACT_BND_OK', "
            "'{}'::jsonb, 2::smallint, :ct, :nonce, :aad, :aid)"
        ),
        {
            "ws": ws1_id,
            "actor": admin1_id,
            "ct": valid_ct,
            "nonce": valid_nonce,
            "aad": valid_aad,
            "aid": uuid.uuid4(),
        },
    )
    assert isinstance(v2_id, uuid.UUID)

    # Switch RLS context to ws2 -> ws1's v2 row must be invisible under FORCE RLS
    await bind_ctx(app_session, principal_id=admin2_id, workspace_id=ws2_id)
    visible_in_ws2 = await app_session.scalar(
        text("SELECT count(*) FROM activity_records WHERE id = :id"),
        {"id": v2_id},
    )
    assert visible_in_ws2 == 0
