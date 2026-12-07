# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & regression tests for SEC-RUNNR-009 (KAN-797).

Covers:
1. Socket identity check in RunnerWssHub.unregister_runner(..., websocket=ws) and active
   closing of evicted stale sockets so reconnected WS2 is never disrupted by stale WS1.
2. Mid-session revocation (4003) and certificate expiration (4401) enforcement on every
   heartbeat cycle and periodic/expiry timeout, preserving 'revoked' DB status.
3. Multi-worker revocation propagation via PostgreSQL LISTEN/NOTIFY strictly after DB commit.
"""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlalchemy import select, text, update
from starlette.websockets import WebSocket

from database.models.remote_runner import RemoteRunner
from database.session import RLSContext
from kanban.api.v1 import remote_runners as remote_runners_mod
from kanban.api.v1.remote_runners import (
    _check_runner_session_validity,
    _resolve_runner_pg_dsn,
    publish_runner_revocation,
    remote_runner_websocket_endpoint,
)
from kanban.runners.hub import (
    DEAD_EVICTION_S,
    EVICTION_CLOSE_CODE,
    ChallengeResponseFrame,
    RemoteRunnerRevokedError,
    RunnerRevocationListener,
    RunnerWssHub,
    extract_pg_dsn_from_session_factory,
    get_global_hub,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


@pytest.fixture(autouse=True)
def _setup_test_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure deterministic test key material per test."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-sec-009")


class _WsHarness:
    """In-memory ASGI WebSocket simulator with scope['client_cert']."""

    def __init__(self, app: Any, *, client_cert: str | bytes) -> None:  # noqa: ANN401
        self.scope: dict[str, Any] = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "server": ("127.0.0.1", 8000),
            "client": ("127.0.0.1", 54321),
            "scheme": "wss",
            "path": "/api/v1/agent-runners/ws",
            "raw_path": b"/api/v1/agent-runners/ws",
            "query_string": b"",
            "headers": [],
            "app": app,
            "client_cert": client_cert,
        }
        self.inbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.inbound.put_nowait({"type": "websocket.connect"})
        self.outbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.ws = WebSocket(
            self.scope,
            receive=self.inbound.get,
            send=self.outbound.put,  # type: ignore[arg-type]
        )

    async def send_text(self, text_msg: str) -> None:
        await self.inbound.put({"type": "websocket.receive", "text": text_msg})

    async def receive_msg(self, timeout_s: float = 3.0) -> dict[str, Any]:
        return await asyncio.wait_for(self.outbound.get(), timeout=timeout_s)

    async def disconnect(self, code: int = 1000) -> None:
        await self.inbound.put({"type": "websocket.disconnect", "code": code})


class _HubMockWs:
    """Minimal mock WebSocket recording sent frames and close invocations."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed: list[tuple[int, str]] = []

    async def send_text(self, payload: str) -> None:
        self.sent.append(payload)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed.append((code, reason))


async def _enroll_totp(session: AsyncSession, p_id: uuid.UUID) -> None:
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
    row = res.mappings().first()
    if row is not None:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": row["id"]},
        )
    await session.commit()


async def _enroll_test_runner(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    *,
    handle_suffix: str,
) -> tuple[uuid.UUID, str, str, ec.EllipticCurvePrivateKey, Any, httpx.AsyncClient]:
    admin = await make_user(f"runner-adm-{handle_suffix}", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, admin.id)
    admin_client = as_principal(admin, aal_level=2)

    mint_resp = await admin_client.post(
        "/api/v1/admin/agent-runners/enrollment-tokens",
        json={"pool_slug": "sec-009-pool", "ttl_seconds": 300},
    )
    assert mint_resp.status_code == 201

    runner_key = ec.generate_private_key(ec.SECP256R1())
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sec-009-node")]))
        .sign(runner_key, hashes.SHA256())
    )
    csr_pem = csr.public_bytes(serialization.Encoding.PEM).decode("ascii")

    api_env.resolver.principal = None
    enroll_resp = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={
            "enrollment_token": mint_resp.json()["enrollment_token"],
            "csr_pem": csr_pem,
            "hostname": "sec-009-node",
        },
    )
    assert enroll_resp.status_code == 201
    data = enroll_resp.json()
    runner_uuid = uuid.UUID(data["runner_id"])
    leaf_pem = data["client_cert_pem"]
    leaf_cert = x509.load_pem_x509_certificate(leaf_pem.encode("ascii"))
    fp_hex = leaf_cert.fingerprint(hashes.SHA256()).hex()
    transport = cast("Any", api_env.client._transport)  # noqa: SLF001
    admin_client = as_principal(admin, aal_level=2)
    return runner_uuid, leaf_pem, fp_hex, runner_key, transport.app, admin_client


async def _connect_and_handshake(
    app: Any,  # noqa: ANN401
    runner_uuid: uuid.UUID,
    fp_hex: str,
    leaf_pem: str,
    runner_key: ec.EllipticCurvePrivateKey,
) -> tuple[_WsHarness, asyncio.Task[None]]:
    session = _WsHarness(app, client_cert=leaf_pem)
    task = asyncio.create_task(remote_runner_websocket_endpoint(session.ws))
    acc = await session.receive_msg()
    assert acc["type"] == "websocket.accept"
    ch = await session.receive_msg()
    ch_data = json.loads(ch["text"])
    pop_payload = f"kb-runner-pop-v1:{runner_uuid}:{ch_data['nonce']}:{fp_hex}".encode()
    sig = runner_key.sign(pop_payload, ec.ECDSA(hashes.SHA256()))
    await session.send_text(
        ChallengeResponseFrame(
            signature_b64=base64.b64encode(sig).decode("ascii")
        ).model_dump_json()
    )
    await session.send_text(
        json.dumps(
            {
                "type": "hello",
                "schema": "kb-runner-ws/v1",
                "runner_id": str(runner_uuid),
                "max_concurrency": 2,
                "capabilities": {"os": "linux"},
            }
        )
    )
    ack = await session.receive_msg()
    assert json.loads(ack["text"])["type"] == "hello_ack"
    return session, task


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_009_authorized_lifecycle_and_clean_unregister(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Authorized connect, heartbeat, clean disconnect, and admin revoke work end-to-end."""
    runner_uuid, leaf_pem, fp_hex, runner_key, app, admin_client = await _enroll_test_runner(
        api_env, make_user, as_principal, handle_suffix="pos-009"
    )
    hub = get_global_hub()

    ws_sess, ws_task = await _connect_and_handshake(app, runner_uuid, fp_hex, leaf_pem, runner_key)
    assert hub.has_active_runner(runner_uuid) is True

    await ws_sess.send_text(
        json.dumps({"type": "heartbeat", "runner_id": str(runner_uuid), "active_jobs": []})
    )
    await asyncio.sleep(0.05)

    db_status = (
        await api_env.seed.execute(
            select(RemoteRunner.status).where(RemoteRunner.id == runner_uuid)
        )
    ).scalar_one()
    assert db_status == "online"

    await ws_sess.disconnect()
    await asyncio.wait_for(ws_task, timeout=3.0)
    assert hub.has_active_runner(runner_uuid) is False

    db_status_after = (
        await api_env.seed.execute(
            select(RemoteRunner.status).where(RemoteRunner.id == runner_uuid)
        )
    ).scalar_one()
    assert db_status_after == "offline"

    rev_resp = await admin_client.post(f"/api/v1/admin/agent-runners/{runner_uuid}:revoke")
    assert rev_resp.status_code == 200
    assert rev_resp.json()["status"] == "revoked"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-RUNNR-009 Negative Security Invariants)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_009_stale_eviction_closes_ws1_and_protects_ws2_unit_and_db(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Evicting WS1 actively closes WS1 and late WS1 unregister cannot touch healthy WS2."""
    # Unit-level verification on RunnerWssHub
    clock = 100.0
    unit_hub = RunnerWssHub(time_func=lambda: clock)
    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    ws1_mock = _HubMockWs()
    ws2_mock = _HubMockWs()

    unit_hub.register_runner(runner_id, ws_id, "pool-1", "host-1", cast("Any", ws1_mock))
    clock += DEAD_EVICTION_S + 1.0
    evicted = unit_hub.evict_stale_runners()
    await unit_hub.drain_close_tasks()
    assert evicted == [runner_id]
    assert ws1_mock.closed == [(EVICTION_CLOSE_CODE, "heartbeat timeout")]

    # Reconnect healthy WS2 and dispatch a job
    unit_hub.register_runner(runner_id, ws_id, "pool-1", "host-1", cast("Any", ws2_mock))
    job_task = asyncio.create_task(
        unit_hub.dispatch_job(ws_id, "pool-1", {"job_id": "job-ws2-1", "execution_id": "e1"})
    )
    await asyncio.sleep(0.02)

    # Late cleanup from stale WS1 MUST be ignored completely
    assert unit_hub.unregister_runner(runner_id, websocket=cast("Any", ws1_mock)) is False
    assert unit_hub.has_active_runner(runner_id) is True
    assert not job_task.done()

    # Complete job on WS2 cleanly
    unit_hub.handle_frame(
        runner_id,
        {
            "type": "job.result",
            "job_id": "job-ws2-1",
            "status": "ok",
            "exit_code": 0,
            "stdout_b64": _b64(b"healthy"),
        },
    )
    assert await job_task == b"healthy"
    assert unit_hub.unregister_runner(runner_id, websocket=cast("Any", ws2_mock)) is True

    # End-to-end WebSocket endpoint + PostgreSQL state verification
    runner_uuid, leaf_pem, fp_hex, runner_key, app, _admin_client = await _enroll_test_runner(
        api_env, make_user, as_principal, handle_suffix="evict-e2e"
    )
    hub = get_global_hub()
    ws1, t1 = await _connect_and_handshake(app, runner_uuid, fp_hex, leaf_pem, runner_key)

    # Force WS1 stale and evict
    hub._runners[runner_uuid].last_heartbeat_at -= DEAD_EVICTION_S + 5.0  # noqa: SLF001
    evicted_e2e = hub.evict_stale_runners()
    await hub.drain_close_tasks()
    assert evicted_e2e == [runner_uuid]

    close_msg_1 = await ws1.receive_msg()
    assert close_msg_1["type"] == "websocket.close"
    assert close_msg_1["code"] == EVICTION_CLOSE_CODE

    # Reconnect WS2 immediately before WS1 finishes cleanup
    ws2, t2 = await _connect_and_handshake(app, runner_uuid, fp_hex, leaf_pem, runner_key)
    try:
        await asyncio.wait_for(t1, timeout=3.0)

        # WS2 must remain active in hub and DB status must stay 'online'
        assert hub.has_active_runner(runner_uuid) is True
        assert hub._runners[runner_uuid].websocket is ws2.ws  # noqa: SLF001
        api_env.seed.expire_all()
        db_status = (
            await api_env.seed.execute(
                select(RemoteRunner.status).where(RemoteRunner.id == runner_uuid)
            )
        ).scalar_one()
        assert db_status == "online"
    finally:
        await ws2.disconnect()
        await asyncio.wait_for(t2, timeout=3.0)


@pytest.mark.asyncio
async def test_sec_runnr_009_mid_session_revocation_on_heartbeat_preserves_revoked_status(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Mid-session DB revocation closes active WS with 4003 on heartbeat & cancels jobs."""
    runner_uuid, leaf_pem, fp_hex, runner_key, app, _admin_client = await _enroll_test_runner(
        api_env, make_user, as_principal, handle_suffix="hb-rev"
    )
    hub = get_global_hub()
    ws_sess, ws_task = await _connect_and_handshake(app, runner_uuid, fp_hex, leaf_pem, runner_key)

    job_task = asyncio.create_task(
        hub.dispatch_job(
            api_env.workspace_id,
            "sec-009-pool",
            {"job_id": "job-hb-rev", "execution_id": "e-rev"},
        )
    )
    dispatch_msg = await ws_sess.receive_msg()
    assert dispatch_msg["type"] == "websocket.send"
    assert json.loads(dispatch_msg["text"])["type"] == "job.dispatch"

    # Simulate another worker committing revocation without NOTIFY delivery
    await api_env.seed.execute(
        update(RemoteRunner)
        .where(RemoteRunner.id == runner_uuid)
        .values(status="revoked", revoked_at=datetime.now(UTC))
    )
    await api_env.seed.commit()

    await ws_sess.send_text(
        json.dumps({"type": "heartbeat", "runner_id": str(runner_uuid), "active_jobs": []})
    )
    close_msg = await ws_sess.receive_msg()
    assert close_msg["type"] == "websocket.close"
    assert close_msg["code"] == 4003
    assert close_msg["reason"] == "runner revoked"
    await asyncio.wait_for(ws_task, timeout=3.0)

    with pytest.raises(RemoteRunnerRevokedError):
        await job_task

    # Disconnect cleanup marking runner offline must never overwrite 'revoked' in PostgreSQL.
    api_env.seed.expire_all()
    final_status = (
        await api_env.seed.execute(
            select(RemoteRunner.status).where(RemoteRunner.id == runner_uuid)
        )
    ).scalar_one()
    assert final_status == "revoked"


@pytest.mark.asyncio
async def test_sec_runnr_009_mid_session_cert_expiry_on_heartbeat_and_idle_timeout(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Certificate expiry mid-session closes with 4401 on heartbeat and on idle timeout."""
    # Case 1: Expiry detected on heartbeat
    runner_uuid, leaf_pem, fp_hex, runner_key, app, _admin_client = await _enroll_test_runner(
        api_env, make_user, as_principal, handle_suffix="exp-hb"
    )
    ws1, t1 = await _connect_and_handshake(app, runner_uuid, fp_hex, leaf_pem, runner_key)
    await api_env.seed.execute(
        update(RemoteRunner)
        .where(RemoteRunner.id == runner_uuid)
        .values(cert_expires_at=datetime.now(UTC) - timedelta(seconds=2))
    )
    await api_env.seed.commit()

    await ws1.send_text(
        json.dumps({"type": "heartbeat", "runner_id": str(runner_uuid), "active_jobs": []})
    )
    close_hb = await ws1.receive_msg()
    assert close_hb["type"] == "websocket.close"
    assert close_hb["code"] == 4401
    assert close_hb["reason"] == "certificate expired"
    await asyncio.wait_for(t1, timeout=3.0)

    # Case 2: Expiry enforced automatically while connection sits idle (no frames sent)
    runner_2, leaf_2, fp_2, key_2, app_2, _ = await _enroll_test_runner(
        api_env, make_user, as_principal, handle_suffix="exp-idle"
    )
    monkeypatch.setattr(remote_runners_mod, "_WS_RECHECK_INTERVAL_S", 0.08)
    await api_env.seed.execute(
        update(RemoteRunner)
        .where(RemoteRunner.id == runner_2)
        .values(cert_expires_at=datetime.now(UTC) + timedelta(milliseconds=40))
    )
    await api_env.seed.commit()

    ws2, t2 = await _connect_and_handshake(app_2, runner_2, fp_2, leaf_2, key_2)
    close_idle = await ws2.receive_msg(timeout_s=3.0)
    assert close_idle["type"] == "websocket.close"
    assert close_idle["code"] == 4401
    assert close_idle["reason"] == "certificate expired"
    await asyncio.wait_for(t2, timeout=3.0)

    # Case 3: Missing runner row mid-session fails closed with 4401
    runner_3, leaf_3, fp_3, key_3, app_3, _ = await _enroll_test_runner(
        api_env, make_user, as_principal, handle_suffix="row-gone"
    )
    ws3, t3 = await _connect_and_handshake(app_3, runner_3, fp_3, leaf_3, key_3)
    await api_env.seed.execute(
        text("DELETE FROM remote_runners WHERE id = :rid"), {"rid": runner_3}
    )
    await api_env.seed.commit()
    await ws3.send_text(
        json.dumps({"type": "heartbeat", "runner_id": str(runner_3), "active_jobs": []})
    )
    close_missing = await ws3.receive_msg(timeout_s=3.0)
    assert close_missing["type"] == "websocket.close"
    assert close_missing["code"] == 4401
    assert close_missing["reason"] == "unregistered certificate"
    await asyncio.wait_for(t3, timeout=3.0)

    # Case 4: Pre-receive remaining_cert_s <= 0 check triggers on loop re-entry after frame
    runner_4, leaf_4, fp_4, key_4, app_4, _ = await _enroll_test_runner(
        api_env, make_user, as_principal, handle_suffix="exp-reenter"
    )
    await api_env.seed.execute(
        update(RemoteRunner)
        .where(RemoteRunner.id == runner_4)
        .values(cert_expires_at=datetime.now(UTC) + timedelta(milliseconds=150))
    )
    await api_env.seed.commit()
    ws4, t4 = await _connect_and_handshake(app_4, runner_4, fp_4, leaf_4, key_4)
    await ws4.send_text("non-json-tick")
    close_reenter = await ws4.receive_msg(timeout_s=3.0)
    assert close_reenter["type"] == "websocket.close"
    assert close_reenter["code"] == 4401
    assert close_reenter["reason"] == "certificate expired"
    await asyncio.wait_for(t4, timeout=3.0)


@pytest.mark.asyncio
async def test_sec_runnr_009_multi_worker_pg_notify_revocation_after_commit(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoke on Worker A propagates via committed PG NOTIFY to Worker B hub and closes 4003."""
    runner_uuid, leaf_pem, fp_hex, runner_key, app, admin_client = await _enroll_test_runner(
        api_env, make_user, as_principal, handle_suffix="multi-worker"
    )
    worker_a_hub = RunnerWssHub()
    worker_b_hub = RunnerWssHub()

    # Worker B owns the live runner WebSocket and listens via PostgreSQL LISTEN/NOTIFY
    monkeypatch.setattr(remote_runners_mod, "get_global_hub", lambda: worker_b_hub)
    ws_b, task_b = await _connect_and_handshake(app, runner_uuid, fp_hex, leaf_pem, runner_key)
    job_task_b = asyncio.create_task(
        worker_b_hub.dispatch_job(
            api_env.workspace_id,
            "sec-009-pool",
            {"job_id": "job-worker-b", "execution_id": "e-multi"},
        )
    )
    dispatch_b = await ws_b.receive_msg()
    assert dispatch_b["type"] == "websocket.send"
    assert json.loads(dispatch_b["text"])["type"] == "job.dispatch"

    # Worker A handles HTTP :revoke on a completely separate empty RunnerWssHub
    monkeypatch.setattr(remote_runners_mod, "get_global_hub", lambda: worker_a_hub)
    events: list[str] = []
    orig_publish = remote_runners_mod.publish_runner_revocation

    async def _recording_publish(session: AsyncSession, r_id: uuid.UUID) -> None:
        # Confirm DB commit has already persisted status='revoked' before NOTIFY fires
        committed_status = (
            await api_env.seed.execute(select(RemoteRunner.status).where(RemoteRunner.id == r_id))
        ).scalar_one()
        assert committed_status == "revoked"
        events.append("after_commit_notify")
        await orig_publish(session, r_id)

    monkeypatch.setattr(remote_runners_mod, "publish_runner_revocation", _recording_publish)
    resp = await admin_client.post(f"/api/v1/admin/agent-runners/{runner_uuid}:revoke")
    assert resp.status_code == 200
    assert events == ["after_commit_notify"]

    # Worker B must receive 4003 close promptly via Postgres LISTEN/NOTIFY
    close_b = await ws_b.receive_msg(timeout_s=3.0)
    assert close_b["type"] == "websocket.close"
    assert close_b["code"] == 4003
    assert close_b["reason"] == "runner revoked"
    await asyncio.wait_for(task_b, timeout=3.0)

    with pytest.raises(RemoteRunnerRevokedError):
        await job_task_b


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_009_dsn_extraction_and_listener_fallback_modes(
    api_env: ApiEnv,
) -> None:
    """Verify DSN parsing, non-PG fallback, listener error resilience, and payload safety."""

    class _FakeUrl:
        def __init__(self, raw: str) -> None:
            self._raw = raw

        def render_as_string(self, *, hide_password: bool = False) -> str:
            _ = hide_password
            return self._raw

    class _FakeEngine:
        def __init__(self, raw: str) -> None:
            self.url = _FakeUrl(raw)

    class _FakeFactory:
        def __init__(self, raw: str) -> None:
            self._engine = _FakeEngine(raw)

    assert extract_pg_dsn_from_session_factory(None) is None
    assert extract_pg_dsn_from_session_factory(_FakeFactory("sqlite+aiosqlite:///tmp/x.db")) is None
    assert (
        extract_pg_dsn_from_session_factory(
            _FakeFactory("postgresql+asyncpg://kanban_app@/db?host=/tmp/sock")
        )
        == "postgresql://kanban_app@/db?host=/tmp/sock"
    )

    hub = RunnerWssHub()
    with patch("kanban.runners.hub.asyncpg.connect", side_effect=OSError("unreachable")):
        assert await hub.acquire_revocation_listener("postgresql://invalid/db") is None
    await hub.release_revocation_listener()

    listener = RunnerRevocationListener("postgresql://unused/db", hub)
    # Malformed UUID payload is ignored cleanly
    listener._on_notification(None, 1, "runner_revocations", "not-a-uuid")  # noqa: SLF001
    # Valid UUID notification schedules revoke_runner task and drain() awaits it
    listener._on_notification(None, 1, "runner_revocations", str(uuid.uuid4()))  # noqa: SLF001
    await listener.drain()
    # Stopped listener ignores notifications
    listener._stopped = True  # noqa: SLF001
    listener._on_notification(None, 1, "runner_revocations", str(uuid.uuid4()))  # noqa: SLF001

    # Listener start idempotency and add_listener failure cleanup
    fake_conn = AsyncMock()
    fake_conn.is_closed = lambda: False
    fake_conn.add_listener = AsyncMock()
    fake_conn.remove_listener = AsyncMock()
    fake_conn.close = AsyncMock()
    with patch("kanban.runners.hub.asyncpg.connect", return_value=fake_conn):
        await listener.start()
        await listener.start()  # Idempotent when already listening
        listener._on_notification(None, 1, "runner_revocations", str(uuid.uuid4()))  # noqa: SLF001
        await listener.stop()
    with patch("kanban.runners.hub.asyncio.get_running_loop", side_effect=RuntimeError("no loop")):
        listener._stopped = False  # noqa: SLF001
        listener._on_notification(None, 1, "runner_revocations", str(uuid.uuid4()))  # noqa: SLF001

    # Pending slow task cancelled cleanly during stop()
    async def _slow_revoke(_rid: uuid.UUID) -> None:
        await asyncio.sleep(5.0)

    with (
        patch("kanban.runners.hub.asyncpg.connect", return_value=fake_conn),
        patch.object(hub, "revoke_runner", side_effect=_slow_revoke),
    ):
        await listener.start()
        listener._on_notification(None, 1, "runner_revocations", str(uuid.uuid4()))  # noqa: SLF001
        await listener.stop()
    fake_conn_err = AsyncMock()
    fake_conn_err.add_listener = AsyncMock(side_effect=RuntimeError("listen denied"))
    fake_conn_err.close = AsyncMock()
    with (
        patch("kanban.runners.hub.asyncpg.connect", return_value=fake_conn_err),
        pytest.raises(RuntimeError, match="listen denied"),
    ):
        await listener.start()
    fake_conn_err.close.assert_awaited_once()

    # publish_runner_revocation handles DB execution errors gracefully
    bad_session = AsyncMock()
    bad_session.execute = AsyncMock(side_effect=RuntimeError("notify fail"))
    await publish_runner_revocation(bad_session, uuid.uuid4())
    assert api_env.workspace_id is not None

    fake_ws_pg = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(database_url="postgresql+asyncpg://u@h/d")
            )
        )
    )
    fake_ws_none = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=None)))
    assert (
        _resolve_runner_pg_dsn(
            cast("Any", fake_ws_pg),
            cast("Any", _FakeFactory("sqlite+aiosqlite:///tmp/x.db")),
        )
        == "postgresql://u@h/d"
    )
    assert (
        _resolve_runner_pg_dsn(
            cast("Any", fake_ws_none),
            cast("Any", _FakeFactory("sqlite+aiosqlite:///tmp/x.db")),
        )
        is None
    )


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_009_listener_refcount_unregister_bounds_and_fail_closed_db(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify refcounted listener shutdown, pre-ack race closure, and fail-closed DB errors."""
    transport = cast("Any", api_env.client._transport)  # noqa: SLF001
    pg_dsn = extract_pg_dsn_from_session_factory(transport.app.state.session_factory)
    assert pg_dsn is not None

    hub = RunnerWssHub()
    # Unknown runner unregister -> False; synchronous no-loop eviction closes mock WS safely
    assert hub.unregister_runner(uuid.uuid4()) is False
    assert hub.has_active_runner(uuid.uuid4()) is False

    l1 = await hub.acquire_revocation_listener(pg_dsn)
    l2 = await hub.acquire_revocation_listener(pg_dsn)
    assert l1 is not None
    assert l1 is l2
    assert bool(l1.is_listening) is True

    await hub.release_revocation_listener()
    assert bool(l1.is_listening) is True  # Still held by second reference
    await hub.release_revocation_listener()
    assert bool(l1.is_listening) is False  # Stopped when refcount reached 0

    # Fail-closed session check on DB unavailability
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0))
    broken_factory = AsyncMock()
    broken_factory.session = MagicAsyncCtxFail()
    close_info, exp = await _check_runner_session_validity(
        broken_factory,
        anon_ctx,
        runner_id=uuid.uuid4(),
        cert_sha256=b"\x00" * 32,
        update_heartbeat=False,
    )
    assert close_info == (1011, "internal server error")
    assert exp is None

    # Pre-ack race closure: DB flips to revoked right after handshake before hello_ack
    runner_uuid, leaf_pem, fp_hex, runner_key, app, _ = await _enroll_test_runner(
        api_env, make_user, as_principal, handle_suffix="pre-ack"
    )
    orig_check = remote_runners_mod._check_runner_session_validity  # noqa: SLF001

    async def _revoke_before_ack(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        await api_env.seed.execute(
            update(RemoteRunner).where(RemoteRunner.id == runner_uuid).values(status="revoked")
        )
        await api_env.seed.commit()
        return await orig_check(*args, **kwargs)

    monkeypatch.setattr(remote_runners_mod, "_check_runner_session_validity", _revoke_before_ack)
    ws_race = _WsHarness(app, client_cert=leaf_pem)
    t_race = asyncio.create_task(remote_runner_websocket_endpoint(ws_race.ws))
    assert (await ws_race.receive_msg())["type"] == "websocket.accept"
    ch = await ws_race.receive_msg()
    ch_data = json.loads(ch["text"])
    pop_payload = f"kb-runner-pop-v1:{runner_uuid}:{ch_data['nonce']}:{fp_hex}".encode()
    sig = runner_key.sign(pop_payload, ec.ECDSA(hashes.SHA256()))
    await ws_race.send_text(
        ChallengeResponseFrame(
            signature_b64=base64.b64encode(sig).decode("ascii")
        ).model_dump_json()
    )
    await ws_race.send_text(
        json.dumps(
            {
                "type": "hello",
                "schema": "kb-runner-ws/v1",
                "runner_id": str(runner_uuid),
                "max_concurrency": 1,
            }
        )
    )
    race_close = await ws_race.receive_msg()
    assert race_close["type"] == "websocket.close"
    assert race_close["code"] == 4003
    await asyncio.wait_for(t_race, timeout=3.0)


class MagicAsyncCtxFail:
    """Helper async context manager raising RuntimeError on __aenter__."""

    def __call__(self, *_args: object, **_kwargs: object) -> MagicAsyncCtxFail:
        """Return self as an async context manager instance."""
        return self

    async def __aenter__(self) -> AsyncSession:
        """Raise RuntimeError immediately to simulate database outage."""
        msg = "db unavailable"
        raise RuntimeError(msg)

    async def __aexit__(self, *_args: object) -> None:
        """Exit async context manager without suppressing exceptions."""
        return
