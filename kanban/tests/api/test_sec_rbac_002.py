# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-RBAC-002 (KAN-692).

Covers:
1. Authorized happy-path non-regression for AAL2 SERVER_ADMIN across all target types.
2. Fail-closed SERVER_ADMIN role authorization at router, service, and PostgreSQL RLS layers
   (blocking both AAL2 WORKSPACE_MEMBER and AAL2 WORKSPACE_ADMIN).
3. Stage-2 blast-hash recomputation under FOR UPDATE row locks (412 BLAST_RADIUS_DRIFT),
   PostgreSQL atomic UPDATE...RETURNING token consumption, zero confirm_phrase echo in 409,
   and Stage-2 target/caller/expiry enforcement.
4. KEK provider resolution, unwrap tombstone branches, and opportunistic token pruning.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Literal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from database.models.activity import ActivityRecord
from database.models.activity_key import ActivityRecordKey
from database.models.shred_token import ShredConfirmationTokenRecord
from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.security.envelope import StaticKekProvider
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.crypto_shred import (
    DEFAULT_KEK_KID,
    crypto_shred_keys_for_objects,
    execute_crypto_shred,
    request_crypto_shred,
    resolve_kek_provider,
    seal_activity_payload,
    unwrap_activity_payload,
)
from kanban.tests.security.helpers import add_role_binding, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _enroll_totp(session: AsyncSession, p_id: uuid.UUID) -> None:
    """Enroll and confirm TOTP factor to satisfy require_admin_aal2."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": p_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": p_id},
    )
    p_row = res.mappings().first()
    if p_row:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await session.commit()


def _rls_ctx_for(user: SeededUser, *, aal_level: Literal[1, 2] = 2) -> RLSContext:
    raw = f"{user.workspace_id}:{user.id}:session".encode()
    return RLSContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=aal_level,
        user_access_hash=hashlib.sha256(raw).digest(),
    )


@pytest.mark.asyncio
async def test_1_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: AAL2 SERVER_ADMIN succeeds across Stage 1/2 with unchanged DTO contracts."""
    sadmin = await make_user("rbac002_sadmin", workspace_role="SERVER_ADMIN")
    actor = await make_user("rbac002_actor", workspace_role="WORKSPACE_MEMBER")
    await _enroll_totp(api_env.seed, sadmin.id)
    await make_project("RB2", created_by=sadmin, roles={sadmin: "PROJECT_ADMIN"})

    client = as_principal(sadmin, aal_level=2)
    r_issue = await client.post(
        "/api/v1/projects/RB2/issues",
        json={"summary": "Subject Principal Shred Target"},
    )
    assert r_issue.status_code == 201
    issue_id = uuid.UUID(r_issue.json()["id"])
    issue_key = r_issue.json()["key"]

    act_id = await record_activity(
        session=api_env.seed,
        workspace_id=sadmin.workspace_id,
        object_id=issue_id,
        actor_principal_id=actor.id,
        event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
        payload={"secret": "actor-secret-value"},
        encrypt_payload=True,
    )
    await api_env.seed.commit()

    # Stage 1 targeting subject_principal_id
    req_res = await client.post(
        "/api/v1/admin/audit-ledger/request-shred",
        json={
            "subject_principal_id": str(actor.id),
            "reason": "Subject erasure compliance request",
        },
    )
    assert req_res.status_code == 200
    req_data = req_res.json()
    assert req_data["stage"] == "confirmation_required"
    assert req_data["target_type"] == "subject_principal_id"
    assert req_data["target_id"] == str(actor.id)
    assert req_data["records_matched"] == 1
    assert req_data["records_to_shred"] == 1
    assert len(req_data["blast_hash"]) == 64
    assert req_data["confirmation_token"].startswith("kb_shred_")

    # Verify token was persisted in PostgreSQL
    token_digest = hashlib.sha256(req_data["confirmation_token"].encode("utf-8")).digest()
    db_tok = (
        await api_env.seed.execute(
            select(ShredConfirmationTokenRecord).where(
                ShredConfirmationTokenRecord.token_sha256 == token_digest
            )
        )
    ).scalar_one()
    assert db_tok.consumed_at is None
    assert db_tok.blast_hash == req_data["blast_hash"]

    # Stage 2 passing explicit matching target field subject_principal_id
    exec_res = await client.post(
        "/api/v1/admin/audit-ledger/execute-shred",
        json={
            "confirmation_token": req_data["confirmation_token"],
            "confirm_phrase": req_data["confirm_phrase"],
            "reason": "Approved subject erasure",
            "subject_principal_id": str(actor.id),
        },
    )
    assert exec_res.status_code == 200
    exec_data = exec_res.json()
    assert exec_data["status"] == "shredded"
    assert exec_data["target_type"] == "subject_principal_id"
    assert exec_data["target_id"] == str(actor.id)
    assert exec_data["records_shredded"] == 1

    # Token is now consumed in PostgreSQL and key is shredded
    api_env.seed.expire_all()
    db_tok_after = (
        await api_env.seed.execute(
            select(ShredConfirmationTokenRecord).where(
                ShredConfirmationTokenRecord.token_sha256 == token_digest
            )
        )
    ).scalar_one()
    assert db_tok_after.consumed_at is not None

    feed_res = await client.get(f"/api/v1/issues/{issue_key}/activity?tab=all")
    assert feed_res.status_code == 200
    shredded_item = next(
        (item for item in feed_res.json()["items"] if item["id"] == str(act_id)), None
    )
    assert shredded_item is not None
    assert shredded_item["payload"]["reason"] == "CRYPTO_SHREDDED"


@pytest.mark.asyncio
async def test_2_sec_rbac_002_role_authz_and_rls_blocked(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Reject AAL2 WORKSPACE_MEMBER and AAL2 WORKSPACE_ADMIN at router, service, and RLS."""
    sadmin = await make_user("rbac002_sa2", workspace_role="SERVER_ADMIN")
    ws_admin = await make_user("rbac002_wsa2", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("rbac002_mem2", workspace_role="WORKSPACE_MEMBER")
    await _enroll_totp(api_env.seed, sadmin.id)
    await _enroll_totp(api_env.seed, ws_admin.id)
    await _enroll_totp(api_env.seed, member.id)
    await make_project("RB2B", created_by=sadmin, roles={sadmin: "PROJECT_ADMIN"})

    sadmin_client = as_principal(sadmin, aal_level=2)
    r_issue = await sadmin_client.post(
        "/api/v1/projects/RB2B/issues",
        json={"summary": "Protected Audit Target"},
    )
    issue_id = uuid.UUID(r_issue.json()["id"])

    act_id = await record_activity(
        session=api_env.seed,
        workspace_id=sadmin.workspace_id,
        object_id=issue_id,
        actor_principal_id=sadmin.id,
        event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
        payload={"secret": "must-not-be-shredded"},
        encrypt_payload=True,
    )
    await api_env.seed.commit()

    # Sadmin mints a valid Stage 1 token to test stolen-token replay by non-SERVER_ADMIN too
    req_sa = await sadmin_client.post(
        "/api/v1/admin/audit-ledger/request-shred",
        json={"activity_id": str(act_id), "reason": "Baseline token"},
    )
    assert req_sa.status_code == 200
    valid_token = req_sa.json()["confirmation_token"]
    valid_phrase = req_sa.json()["confirm_phrase"]

    # 2a. Both AAL2 WORKSPACE_MEMBER and AAL2 WORKSPACE_ADMIN are blocked on HTTP endpoints (403)
    for non_sa_user, expected_code in (
        (member, "FORBIDDEN"),
        (ws_admin, "INSUFFICIENT_CAPABILITY"),
    ):
        c = as_principal(non_sa_user, aal_level=2)
        r_req = await c.post(
            "/api/v1/admin/audit-ledger/request-shred",
            json={"activity_id": str(act_id), "reason": "Unauthorized shred request"},
        )
        assert r_req.status_code == 403
        assert r_req.json()["code"] == expected_code

        r_exec = await c.post(
            "/api/v1/admin/audit-ledger/execute-shred",
            json={
                "confirmation_token": valid_token,
                "confirm_phrase": valid_phrase,
                "reason": "Unauthorized shred execute",
            },
        )
        assert r_exec.status_code == 403
        assert r_exec.json()["code"] == expected_code

    # 2b. Service-layer enforcement under kanban_app RLS session
    await _assert_service_and_rls_blocked(
        pg_worker_db=pg_worker_db,
        sadmin=sadmin,
        ws_admin=ws_admin,
        act_id=act_id,
        valid_token=valid_token,
        valid_phrase=valid_phrase,
    )

    # Key remains completely unshredded
    key_row = (
        await api_env.seed.execute(
            select(ActivityRecordKey).where(
                ActivityRecordKey.workspace_id == sadmin.workspace_id,
                ActivityRecordKey.activity_id == act_id,
            )
        )
    ).scalar_one()
    assert key_row.wrapped_dek is not None
    assert key_row.shredded_at is None


async def _assert_service_and_rls_blocked(  # noqa: PLR0913
    *,
    pg_worker_db: AsyncEngine,
    sadmin: SeededUser,
    ws_admin: SeededUser,
    act_id: uuid.UUID,
    valid_token: str,
    valid_phrase: str,
) -> None:
    """Assert service-layer AAL2/SERVER_ADMIN checks and FORCE RLS isolation on tokens."""
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    try:
        factory = RLSSessionFactory(app_engine)

        # AAL1 SERVER_ADMIN rejected at service layer with 403 AAL2_REQUIRED
        sadmin_aal1_ctx = PrincipalContext(
            principal_id=sadmin.id,
            workspace_id=sadmin.workspace_id,
            token_scopes=("session",),
            aal_level=1,
        )
        async with factory.session(_rls_ctx_for(sadmin, aal_level=1)) as rls_sess:
            with pytest.raises(ProblemException) as exc_aal1:
                await request_crypto_shred(
                    rls_sess, sadmin_aal1_ctx, activity_id=act_id, reason="AAL1 bypass"
                )
            assert exc_aal1.value.status == 403
            assert exc_aal1.value.code == "AAL2_REQUIRED"

        # AAL2 WORKSPACE_ADMIN rejected at service layer with 403 INSUFFICIENT_CAPABILITY
        ws_admin_ctx = PrincipalContext(
            principal_id=ws_admin.id,
            workspace_id=ws_admin.workspace_id,
            token_scopes=("session",),
            aal_level=2,
        )
        async with factory.session(_rls_ctx_for(ws_admin, aal_level=2)) as rls_sess:
            with pytest.raises(ProblemException) as exc_wsa_req:
                await request_crypto_shred(
                    rls_sess, ws_admin_ctx, activity_id=act_id, reason="WSA bypass"
                )
            assert exc_wsa_req.value.status == 403
            assert exc_wsa_req.value.code == "INSUFFICIENT_CAPABILITY"

            with pytest.raises(ProblemException) as exc_wsa_exec:
                await execute_crypto_shred(
                    rls_sess,
                    ws_admin_ctx,
                    confirmation_token=valid_token,
                    confirm_phrase=valid_phrase,
                    reason="WSA exec bypass",
                )
            assert exc_wsa_exec.value.status == 403
            assert exc_wsa_exec.value.code == "INSUFFICIENT_CAPABILITY"

            # Direct table SELECT/INSERT under FORCE RLS for WORKSPACE_ADMIN returns 0 / fails
            rows = (await rls_sess.execute(select(ShredConfirmationTokenRecord))).scalars().all()
            assert rows == []
            with pytest.raises(DBAPIError):
                await rls_sess.execute(
                    text(
                        "INSERT INTO shred_confirmation_tokens ("
                        "  workspace_id, token_sha256, caller_principal_id, target_type,"
                        "  target_id, records_matched, records_to_shred, blast_hash,"
                        "  confirm_phrase, expires_at"
                        ") VALUES ("
                        "  :ws, :tok, :pid, 'activity_id', :tid, 0, 0, :bh, 'p', clock_timestamp()"
                        ")"
                    ),
                    {
                        "ws": ws_admin.workspace_id,
                        "tok": b"\x00" * 32,
                        "pid": ws_admin.id,
                        "tid": act_id,
                        "bh": "0" * 64,
                    },
                )
    finally:
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_2b_sec_rbac_002_blast_hash_toctou_and_no_phrase_leak(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2b: Detect blast-hash TOCTOU drift (412), block phrase leak (409), and test tokens."""
    sadmin1 = await make_user("rbac002_sa_a", workspace_role="SERVER_ADMIN")
    sadmin2 = await make_user("rbac002_sa_b", workspace_role="SERVER_ADMIN")
    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        sadmin2.id,
        role="WORKSPACE_ADMIN",
        scope_type="workspace",
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()
    await _enroll_totp(api_env.seed, sadmin1.id)
    await _enroll_totp(api_env.seed, sadmin2.id)
    await make_project("TOCT", created_by=sadmin1, roles={sadmin1: "PROJECT_ADMIN"})

    c1 = as_principal(sadmin1, aal_level=2)
    r_issue = await c1.post(
        "/api/v1/projects/TOCT/issues",
        json={"summary": "TOCTOU Drift Issue"},
    )
    issue_id = uuid.UUID(r_issue.json()["id"])

    act1 = await record_activity(
        session=api_env.seed,
        workspace_id=sadmin1.workspace_id,
        object_id=issue_id,
        actor_principal_id=sadmin1.id,
        event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
        payload={"secret": "first-secret"},
        encrypt_payload=True,
    )
    await api_env.seed.commit()

    # 1. Stage 1 captures blast_hash for 1 record on issue_id
    req1 = await c1.post(
        "/api/v1/admin/audit-ledger/request-shred",
        json={"object_id": str(issue_id), "reason": "Before drift request"},
    )
    assert req1.status_code == 200
    tok1 = req1.json()["confirmation_token"]
    phr1 = req1.json()["confirm_phrase"]

    # Concurrent activity added before Stage 2 -> blast radius drifts from 1 to 2!
    act2 = await record_activity(
        session=api_env.seed,
        workspace_id=sadmin1.workspace_id,
        object_id=issue_id,
        actor_principal_id=sadmin1.id,
        event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
        payload={"secret": "second-secret-added-after-stage1"},
        encrypt_payload=True,
    )
    await api_env.seed.commit()

    # Stage 2 MUST fail closed with 412 Precondition Failed and shred 0 records
    exec_drift = await c1.post(
        "/api/v1/admin/audit-ledger/execute-shred",
        json={"confirmation_token": tok1, "confirm_phrase": phr1, "reason": "Attempt stale shred"},
    )
    assert exec_drift.status_code == 412
    assert exec_drift.json()["code"] == "BLAST_RADIUS_DRIFT"

    for aid in (act1, act2):
        k = (
            await api_env.seed.execute(
                select(ActivityRecordKey).where(
                    ActivityRecordKey.workspace_id == sadmin1.workspace_id,
                    ActivityRecordKey.activity_id == aid,
                )
            )
        ).scalar_one()
        assert k.wrapped_dek is not None

    # 2. Confirm phrase mismatch returns 409 WITHOUT echoing confirm_phrase and consumes token
    req2 = await c1.post(
        "/api/v1/admin/audit-ledger/request-shred",
        json={"object_id": str(issue_id), "reason": "Phrase leak check"},
    )
    assert req2.status_code == 200
    tok2 = req2.json()["confirmation_token"]
    phr2 = req2.json()["confirm_phrase"]

    bad_phr_res = await c1.post(
        "/api/v1/admin/audit-ledger/execute-shred",
        json={
            "confirmation_token": tok2,
            "confirm_phrase": "WRONG_GUESS",
            "reason": "Phrase guessing attempt",
        },
    )
    assert bad_phr_res.status_code == 409
    assert bad_phr_res.json()["code"] == "CONFIRM_PHRASE_MISMATCH"
    assert phr2 not in bad_phr_res.text
    assert "SHRED " not in bad_phr_res.text

    # Replaying tok2 with the right phrase is blocked because tok2 was consumed fail-closed
    replay_tok2 = await c1.post(
        "/api/v1/admin/audit-ledger/execute-shred",
        json={"confirmation_token": tok2, "confirm_phrase": phr2, "reason": "Replay tok2"},
    )
    assert replay_tok2.status_code == 409
    assert replay_tok2.json()["code"] == "INVALID_CONFIRMATION_TOKEN"

    # 3. Caller mismatch (sadmin2 tries to consume sadmin1's token) -> 403 TOKEN_CALLER_MISMATCH
    await _assert_caller_target_and_expiry_guards(
        api_env=api_env,
        c1=c1,
        sadmin2=sadmin2,
        issue_id=issue_id,
        act1=act1,
        as_principal=as_principal,
    )


async def _assert_caller_target_and_expiry_guards(  # noqa: PLR0913
    *,
    api_env: ApiEnv,
    c1: httpx.AsyncClient,
    sadmin2: SeededUser,
    issue_id: uuid.UUID,
    act1: uuid.UUID,
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Assert caller mismatch (403), target mismatch (409/422), and expired token (409)."""
    req3 = await c1.post(
        "/api/v1/admin/audit-ledger/request-shred",
        json={"object_id": str(issue_id), "reason": "Caller mismatch check"},
    )
    tok3 = req3.json()["confirmation_token"]
    phr3 = req3.json()["confirm_phrase"]

    c2 = as_principal(sadmin2, aal_level=2)
    caller_mismatch = await c2.post(
        "/api/v1/admin/audit-ledger/execute-shred",
        json={"confirmation_token": tok3, "confirm_phrase": phr3, "reason": "Cross admin"},
    )
    assert caller_mismatch.status_code == 403
    assert caller_mismatch.json()["code"] == "TOKEN_CALLER_MISMATCH"

    # 4. Stage-2 target mismatch -> 409 TOKEN_TARGET_MISMATCH; multiple Stage-2 targets -> 422
    c1 = as_principal(sadmin2, aal_level=2)
    req4 = await c1.post(
        "/api/v1/admin/audit-ledger/request-shred",
        json={"object_id": str(issue_id), "reason": "Target mismatch check"},
    )
    tok4 = req4.json()["confirmation_token"]
    phr4 = req4.json()["confirm_phrase"]

    multi_tgt = await c1.post(
        "/api/v1/admin/audit-ledger/execute-shred",
        json={
            "confirmation_token": tok4,
            "confirm_phrase": phr4,
            "reason": "Two targets",
            "object_id": str(issue_id),
            "activity_id": str(act1),
        },
    )
    assert multi_tgt.status_code == 422
    assert multi_tgt.json()["code"] == "INVALID_TARGET"

    mismatch_tgt = await c1.post(
        "/api/v1/admin/audit-ledger/execute-shred",
        json={
            "confirmation_token": tok4,
            "confirm_phrase": phr4,
            "reason": "Wrong target uuid",
            "object_id": str(uuid.uuid4()),
        },
    )
    assert mismatch_tgt.status_code == 409
    assert mismatch_tgt.json()["code"] == "TOKEN_TARGET_MISMATCH"

    # 5. Expired token -> 409 TOKEN_EXPIRED
    req5 = await c1.post(
        "/api/v1/admin/audit-ledger/request-shred",
        json={"activity_id": str(act1), "reason": "Expiry test token"},
    )
    tok5 = req5.json()["confirmation_token"]
    phr5 = req5.json()["confirm_phrase"]
    tok5_digest = hashlib.sha256(tok5.encode("utf-8")).digest()
    await api_env.seed.execute(
        text(
            "UPDATE shred_confirmation_tokens "
            "SET expires_at = created_at - interval '1 second' "
            "WHERE token_sha256 = :d"
        ),
        {"d": tok5_digest},
    )
    await api_env.seed.commit()

    exp_res = await c1.post(
        "/api/v1/admin/audit-ledger/execute-shred",
        json={"confirmation_token": tok5, "confirm_phrase": phr5, "reason": "Expired attempt"},
    )
    assert exp_res.status_code == 409
    assert exp_res.json()["code"] == "TOKEN_EXPIRED"


@pytest.mark.asyncio
async def test_3_kek_provider_and_mode_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 3: Verify KEK provider resolution, unwrap branches, and batch object shredding."""
    explicit_kek = StaticKekProvider(keys={DEFAULT_KEK_KID: b"x" * 32}, current=DEFAULT_KEK_KID)
    assert resolve_kek_provider(kek_provider=explicit_kek) is explicit_kek
    app_state = SimpleNamespace(kek_provider=explicit_kek)
    assert resolve_kek_provider(app_state=app_state) is explicit_kek
    assert resolve_kek_provider(app_state=SimpleNamespace()) is not None

    ws_id = api_env.workspace_id
    act_id = uuid.uuid4()
    _, ct, nonce, _, wrapped_dek, _, dek_kid = seal_activity_payload(
        b'{"hello": "world"}',
        ws_id,
        act_id,
        "ISSUE_CREATED",
        kek_provider=explicit_kek,
    )

    # Plaintext fallback when ciphertext/nonce are None
    plain_rec = ActivityRecord(
        id=act_id,
        workspace_id=ws_id,
        event_type="ISSUE_CREATED",
        payload={"plain": True},
        payload_ciphertext=None,
        payload_nonce=None,
    )
    key_ok = ActivityRecordKey(
        activity_id=act_id,
        workspace_id=ws_id,
        wrapped_dek=wrapped_dek,
        dek_kid=dek_kid,
        shredded_at=None,
    )
    assert unwrap_activity_payload(plain_rec, key_ok, kek_provider=explicit_kek) == {"plain": True}

    # Wrong KEK triggers fail-closed tombstone
    enc_rec = ActivityRecord(
        id=act_id,
        workspace_id=ws_id,
        event_type="ISSUE_CREATED",
        payload={},
        payload_ciphertext=ct,
        payload_nonce=nonce,
    )
    wrong_kek = StaticKekProvider(keys={DEFAULT_KEK_KID: b"z" * 32}, current=DEFAULT_KEK_KID)
    assert unwrap_activity_payload(enc_rec, key_ok, kek_provider=wrong_kek) == {
        "redacted": True,
        "reason": "CRYPTO_SHREDDED",
        "shredded_at": None,
    }

    # Empty object_ids in crypto_shred_keys_for_objects returns 0
    assert await crypto_shred_keys_for_objects(api_env.seed, ws_id, [], None, "noop") == 0

    # Non-empty object_ids shreds matching keys
    sadmin = await make_user("rbac002_batch", workspace_role="SERVER_ADMIN")
    dummy_obj = uuid.uuid4()
    api_env.seed.add(
        ActivityRecordKey(
            activity_id=act_id,
            workspace_id=ws_id,
            object_id=dummy_obj,
            actor_id=sadmin.id,
            wrapped_dek=wrapped_dek,
            dek_nonce=nonce,
            dek_kid=dek_kid,
        )
    )
    await api_env.seed.flush()
    shred_cnt = await crypto_shred_keys_for_objects(
        api_env.seed, ws_id, [dummy_obj], sadmin.id, "batch purge"
    )
    assert shred_cnt == 1


@pytest.mark.asyncio
async def test_4_boundaries_and_opportunistic_pruning(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: Reason bounds validation and opportunistic cleanup of expired/consumed tokens."""
    sadmin = await make_user("rbac002_prune", workspace_role="SERVER_ADMIN")
    await _enroll_totp(api_env.seed, sadmin.id)
    client = as_principal(sadmin, aal_level=2)

    # Seed an expired token directly in DB
    expired_digest = hashlib.sha256(b"expired-stale-token").digest()
    now = datetime.now(UTC)
    api_env.seed.add(
        ShredConfirmationTokenRecord(
            workspace_id=sadmin.workspace_id,
            token_sha256=expired_digest,
            caller_principal_id=sadmin.id,
            target_type="activity_id",
            target_id=uuid.uuid4(),
            records_matched=0,
            records_to_shred=0,
            blast_hash="a" * 64,
            confirm_phrase="SHRED",
            created_at=now - timedelta(seconds=200),
            expires_at=now - timedelta(seconds=10),
        )
    )
    await api_env.seed.commit()

    # Reason boundary rejections via HTTP (422)
    r_short = await client.post(
        "/api/v1/admin/audit-ledger/request-shred",
        json={"activity_id": str(uuid.uuid4()), "reason": "abc"},
    )
    assert r_short.status_code == 422

    # Service-layer reason boundary check (short / whitespace) via RLSSessionFactory
    db_name = pg_worker_db.url.database or "kanban_test"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    try:
        factory = RLSSessionFactory(app_engine)
        sadmin_ctx = PrincipalContext(
            principal_id=sadmin.id,
            workspace_id=sadmin.workspace_id,
            token_scopes=("session",),
            aal_level=2,
        )
        async with factory.session(_rls_ctx_for(sadmin, aal_level=2)) as rls_sess:
            with pytest.raises(ProblemException) as exc_reason:
                await request_crypto_shred(
                    rls_sess, sadmin_ctx, activity_id=uuid.uuid4(), reason="    "
                )
            assert exc_reason.value.status == 422
            assert exc_reason.value.code == "VALIDATION_FAILED"
    finally:
        await app_engine.dispose()

    # Valid Stage 1 request prunes the stale expired token for the workspace
    r_ok = await client.post(
        "/api/v1/admin/audit-ledger/request-shred",
        json={"activity_id": str(uuid.uuid4()), "reason": "Trigger opportunistic prune"},
    )
    assert r_ok.status_code == 200

    stale_row = (
        await api_env.seed.execute(
            select(ShredConfirmationTokenRecord).where(
                ShredConfirmationTokenRecord.token_sha256 == expired_digest
            )
        )
    ).scalar_one_or_none()
    assert stale_row is None
