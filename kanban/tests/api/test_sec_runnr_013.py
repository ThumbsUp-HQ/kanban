# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Server-side security and regression tests for SEC-RUNNR-013 (KAN-659).

Covers:
1. Bounded per-job tool events and eviction in RunnerWssHub (removing unbounded _tool_events).
2. HelloFrame 5s asyncio.timeout (4408), non-dict JSON guard (4401), and CrossRunnerJobForgeryError
   handling (4401) in remote_runner_websocket_endpoint.
"""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from typing import TYPE_CHECKING, Any, cast

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlalchemy import text
from starlette.websockets import WebSocket

from kanban.api.v1.remote_runners import remote_runner_websocket_endpoint
from kanban.runners.hub import (
    MAX_JOB_TOOL_EVENTS,
    ChallengeHelloFrame,
    ChallengeResponseFrame,
    HelloAckFrame,
    HelloFrame,
    RemoteRunnerDisconnectedError,
    RunnerWssHub,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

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
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-sec-013")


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

    async def disconnect(self, code: int = 1000) -> None:
        await self.inbound.put({"type": "websocket.disconnect", "code": code})

    async def receive_msg(self) -> dict[str, Any]:
        return await self.outbound.get()


class _HubMockWs:
    """Minimal mock WebSocket for unit testing RunnerWssHub directly."""

    def __init__(self, *, fail_send: bool = False) -> None:
        self.sent: list[str] = []
        self.sent_event = asyncio.Event()
        self.closed_calls: list[tuple[int, str]] = []
        self.fail_send = fail_send

    async def send_text(self, text_msg: str) -> None:
        if self.fail_send:
            raise ConnectionResetError
        self.sent.append(text_msg)
        self.sent_event.set()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed_calls.append((code, reason))


async def _enroll_totp(api_env: ApiEnv, principal_id: uuid.UUID) -> None:
    """Enroll and confirm active TOTP factor to satisfy require_admin_aal2."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": principal_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": principal_id},
    )
    p_row = res.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()


async def _enroll_test_runner(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> tuple[uuid.UUID, str, str, ec.EllipticCurvePrivateKey, Any]:
    """Mint enrollment token, enroll runner, and return PKI/app artifacts."""
    admin = await make_user(f"rnr013-{uuid.uuid4().hex[:6]}", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin.id)
    admin_client = as_principal(admin, aal_level=2)
    mint_resp = await admin_client.post(
        "/api/v1/admin/agent-runners/enrollment-tokens",
        json={"pool_slug": "sec013-pool", "ttl_seconds": 300},
    )
    assert mint_resp.status_code == 201
    token = mint_resp.json()["enrollment_token"]

    runner_key = ec.generate_private_key(ec.SECP256R1())
    csr_pem = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sec-013-node")]))
        .sign(runner_key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
        .decode("ascii")
    )

    api_env.resolver.principal = None
    enroll_resp = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={"enrollment_token": token, "csr_pem": csr_pem, "hostname": "sec-013-node"},
    )
    assert enroll_resp.status_code == 201
    data = enroll_resp.json()
    runner_uuid = uuid.UUID(data["runner_id"])
    leaf_pem = str(data["client_cert_pem"])
    fp_hex = (
        x509.load_pem_x509_certificate(leaf_pem.encode("ascii")).fingerprint(hashes.SHA256()).hex()
    )
    transport = cast("Any", api_env.client._transport)  # noqa: SLF001
    return runner_uuid, leaf_pem, fp_hex, runner_key, transport.app


async def _complete_pop_only(
    session: _WsHarness,
    runner_uuid: uuid.UUID,
    fp_hex: str,
    runner_key: ec.EllipticCurvePrivateKey,
) -> None:
    """Complete WebSocket PoP handshake without yet sending HelloFrame."""
    accept_msg = await session.receive_msg()
    assert accept_msg["type"] == "websocket.accept"
    ch_msg = await session.receive_msg()
    ch = ChallengeHelloFrame.model_validate_json(ch_msg["text"])
    pop_payload = f"kb-runner-pop-v1:{runner_uuid}:{ch.nonce}:{fp_hex}".encode()
    sig = runner_key.sign(pop_payload, ec.ECDSA(hashes.SHA256()))
    await session.send_text(ChallengeResponseFrame(signature_b64=_b64(sig)).model_dump_json())


async def _complete_full_handshake(
    session: _WsHarness,
    runner_uuid: uuid.UUID,
    fp_hex: str,
    runner_key: ec.EllipticCurvePrivateKey,
) -> None:
    """Complete PoP + HelloFrame handshake and assert HelloAckFrame."""
    await _complete_pop_only(session, runner_uuid, fp_hex, runner_key)
    hello = HelloFrame(schema="kb-runner-ws/v1", runner_id=runner_uuid, max_concurrency=1)
    await session.send_text(hello.model_dump_json(by_alias=True))
    ack_msg = await session.receive_msg()
    HelloAckFrame.model_validate_json(ack_msg["text"])


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_013_positive_hub_dispatch_tool_events_and_cleanup() -> None:
    """Hub captures bounded scrubbed tool events during job and cleans up on completion."""
    hub = RunnerWssHub()
    assert not hasattr(hub, "_tool_events")

    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    mock_ws = _HubMockWs()
    hub.register_runner(runner_id, ws_id, "pool-a", "host-a", cast("Any", mock_ws))

    observed_during_job: list[dict[str, Any]] = []

    async def _simulate_runner() -> None:
        await mock_ws.sent_event.wait()
        job_id = json.loads(mock_ws.sent[0])["job_id"]
        hub.handle_frame(
            runner_id,
            {
                "type": "job.tool_event",
                "job_id": job_id,
                "tool_name": "repo_grep",
                "duration_ms": 15,
                "status": "ok",
            },
        )
        observed_during_job.extend(hub.get_job_tool_events(job_id))
        hub.handle_frame(
            runner_id,
            {
                "type": "job.result",
                "job_id": job_id,
                "status": "ok",
                "exit_code": 0,
                "stdout_b64": _b64(b"approved"),
            },
        )

    sim_task = asyncio.create_task(_simulate_runner())
    out = await hub.dispatch_job(ws_id, "pool-a", {"job_id": "job-pos-1", "execution_id": "e1"})
    await sim_task

    assert out == b"approved"
    assert len(observed_during_job) == 1
    assert observed_during_job[0]["tool_name"] == "repo_grep"
    assert hub.get_job_tool_events("job-pos-1") == []


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-RUNNR-013 Negative Security Invariants)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_013_tool_event_cap_and_eviction_on_disconnect_and_cancel() -> None:
    """Flooding job.tool_event is capped; disconnect, cancel, and send error evict events."""
    hub = RunnerWssHub()
    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    mock_ws = _HubMockWs()
    hub.register_runner(runner_id, ws_id, "pool-flood", "host-flood", cast("Any", mock_ws))

    runner = hub._runners[runner_id]  # noqa: SLF001
    runner.active_jobs.add("job-flood")
    hub._job_to_runner["job-flood"] = runner_id  # noqa: SLF001
    for i in range(MAX_JOB_TOOL_EVENTS + 75):
        hub.handle_frame(
            runner_id,
            {
                "type": "job.tool_event",
                "job_id": "job-flood",
                "tool_name": f"tool-{i}",
                "duration_ms": 1,
                "status": "ok",
            },
        )
    assert len(hub.get_job_tool_events("job-flood")) == MAX_JOB_TOOL_EVENTS

    hub.unregister_runner(runner_id, reason="disconnected")
    assert hub.get_job_tool_events("job-flood") == []

    runner_id_2 = uuid.uuid4()
    hub.register_runner(runner_id_2, ws_id, "pool-flood", "host-2", cast("Any", _HubMockWs()))
    hub._runners[runner_id_2].active_jobs.add("job-cancel")  # noqa: SLF001
    hub._job_to_runner["job-cancel"] = runner_id_2  # noqa: SLF001
    hub.handle_frame(
        runner_id_2,
        {
            "type": "job.tool_event",
            "job_id": "job-cancel",
            "tool_name": "grep",
            "duration_ms": 2,
            "status": "ok",
        },
    )
    assert len(hub.get_job_tool_events("job-cancel")) == 1
    assert await hub.cancel_job("job-cancel")
    assert hub.get_job_tool_events("job-cancel") == []

    fail_runner = uuid.uuid4()
    hub.register_runner(
        fail_runner, ws_id, "pool-fail", "host-fail", cast("Any", _HubMockWs(fail_send=True))
    )
    hub._job_tool_events["job-send-fail"] = [{"tool_name": "stale"}]  # noqa: SLF001
    with pytest.raises(RemoteRunnerDisconnectedError):
        await hub.dispatch_job(ws_id, "pool-fail", {"job_id": "job-send-fail", "execution_id": "e"})
    assert hub.get_job_tool_events("job-send-fail") == []


@pytest.mark.asyncio
async def test_sec_runnr_013_ws_hello_timeout_non_dict_json_and_forgery_closure(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing HelloFrame times out (4408); non-dict JSON & forgery close cleanly with 4401."""
    runner_uuid, leaf_pem, fp_hex, runner_key, app = await _enroll_test_runner(
        api_env, make_user, as_principal
    )

    # Non-dict JSON during PoP closes 4401
    ws_pop_arr = _WsHarness(app, client_cert=leaf_pem)
    t_pop_arr = asyncio.create_task(remote_runner_websocket_endpoint(ws_pop_arr.ws))
    await ws_pop_arr.receive_msg()
    await ws_pop_arr.receive_msg()
    await ws_pop_arr.send_text("[]")
    assert (await ws_pop_arr.receive_msg())["code"] == 4401
    await t_pop_arr

    # Non-dict JSON at HelloFrame wait closes 4401
    ws_hello_num = _WsHarness(app, client_cert=leaf_pem)
    t_hello_num = asyncio.create_task(remote_runner_websocket_endpoint(ws_hello_num.ws))
    await _complete_pop_only(ws_hello_num, runner_uuid, fp_hex, runner_key)
    await ws_hello_num.send_text("123")
    assert (await ws_hello_num.receive_msg())["code"] == 4401
    await t_hello_num

    # Non-dict JSON inside active WebSocket loop closes 4401 cleanly
    ws_loop_arr = _WsHarness(app, client_cert=leaf_pem)
    t_loop_arr = asyncio.create_task(remote_runner_websocket_endpoint(ws_loop_arr.ws))
    await _complete_full_handshake(ws_loop_arr, runner_uuid, fp_hex, runner_key)
    await ws_loop_arr.send_text("[]")
    assert (await ws_loop_arr.receive_msg())["code"] == 4401
    await t_loop_arr

    # CrossRunnerJobForgeryError in active loop closes 4401 cleanly
    ws_forge = _WsHarness(app, client_cert=leaf_pem)
    t_forge = asyncio.create_task(remote_runner_websocket_endpoint(ws_forge.ws))
    await _complete_full_handshake(ws_forge, runner_uuid, fp_hex, runner_key)
    await ws_forge.send_text(
        json.dumps(
            {
                "type": "job.result",
                "job_id": "unassigned-job-999",
                "status": "ok",
                "exit_code": 0,
            }
        )
    )
    close_forge = await ws_forge.receive_msg()
    assert close_forge["code"] == 4401
    assert "forgery" in close_forge["reason"]
    await t_forge

    # Lone surrogate ProblemException in active loop closes 4401 cleanly
    ws_surr = _WsHarness(app, client_cert=leaf_pem)
    t_surr = asyncio.create_task(remote_runner_websocket_endpoint(ws_surr.ws))
    await _complete_full_handshake(ws_surr, runner_uuid, fp_hex, runner_key)
    await ws_surr.send_text('{"type": "heartbeat", "extra": "\\ud800"}')
    assert (await ws_surr.receive_msg())["code"] == 4401
    await t_surr

    # HelloFrame wait timeout closes 4408
    orig_timeout = asyncio.timeout
    timeout_calls = 0

    def _selective_timeout(secs: float) -> Any:  # noqa: ANN401
        nonlocal timeout_calls
        timeout_calls += 1
        return orig_timeout(secs if timeout_calls == 1 else 0.02)

    monkeypatch.setattr(asyncio, "timeout", _selective_timeout)
    ws_to = _WsHarness(app, client_cert=leaf_pem)
    t_to = asyncio.create_task(remote_runner_websocket_endpoint(ws_to.ws))
    await _complete_pop_only(ws_to, runner_uuid, fp_hex, runner_key)
    close_to = await ws_to.receive_msg()
    assert close_to["code"] == 4408
    await t_to
    monkeypatch.setattr(asyncio, "timeout", orig_timeout)


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_013_mode_parity_stashed_hello(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Stashed HelloFrame sent during PoP remains fully supported."""
    runner_uuid, leaf_pem, fp_hex, runner_key, app = await _enroll_test_runner(
        api_env, make_user, as_principal
    )
    ws_stash = _WsHarness(app, client_cert=leaf_pem)
    t_stash = asyncio.create_task(remote_runner_websocket_endpoint(ws_stash.ws))
    await ws_stash.receive_msg()
    ch_msg = await ws_stash.receive_msg()
    ch = ChallengeHelloFrame.model_validate_json(ch_msg["text"])
    hello = HelloFrame(schema="kb-runner-ws/v1", runner_id=runner_uuid, max_concurrency=1)
    await ws_stash.send_text(hello.model_dump_json(by_alias=True))
    pop_payload = f"kb-runner-pop-v1:{runner_uuid}:{ch.nonce}:{fp_hex}".encode()
    sig = runner_key.sign(pop_payload, ec.ECDSA(hashes.SHA256()))
    await ws_stash.send_text(ChallengeResponseFrame(signature_b64=_b64(sig)).model_dump_json())
    ack_msg = await ws_stash.receive_msg()
    HelloAckFrame.model_validate_json(ack_msg["text"])
    await ws_stash.disconnect()
    await t_stash


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_013_exact_cap_boundary_and_concurrent_job_isolation() -> None:
    """Cap keeps N events, drops N+1, isolates concurrent jobs, and rejects non-dicts."""
    hub = RunnerWssHub()
    ws_id = uuid.uuid4()
    r1 = uuid.uuid4()
    r2 = uuid.uuid4()
    ws1 = _HubMockWs()
    ws2 = _HubMockWs()
    hub.register_runner(r1, ws_id, "pool-b", "h1", cast("Any", ws1))
    hub.register_runner(r2, ws_id, "pool-b", "h2", cast("Any", ws2))

    with pytest.raises(TypeError, match="JSON object"):
        hub.handle_frame(r1, frame=cast("Any", ["not-a-dict"]))

    hub._runners[r1].active_jobs.add("job-b1")  # noqa: SLF001
    hub._runners[r2].active_jobs.add("job-b2")  # noqa: SLF001
    hub._job_to_runner["job-b1"] = r1  # noqa: SLF001
    hub._job_to_runner["job-b2"] = r2  # noqa: SLF001

    for i in range(MAX_JOB_TOOL_EVENTS):
        hub.handle_frame(
            r1,
            {
                "type": "job.tool_event",
                "job_id": "job-b1",
                "tool_name": f"ev-{i}",
                "duration_ms": 1,
                "status": "ok",
            },
        )
    events_b1 = hub.get_job_tool_events("job-b1")
    assert len(events_b1) == MAX_JOB_TOOL_EVENTS
    assert events_b1[-1]["tool_name"] == f"ev-{MAX_JOB_TOOL_EVENTS - 1}"

    hub.handle_frame(
        r1,
        {
            "type": "job.tool_event",
            "job_id": "job-b1",
            "tool_name": "overflow-event",
            "duration_ms": 1,
            "status": "ok",
        },
    )
    assert len(hub.get_job_tool_events("job-b1")) == MAX_JOB_TOOL_EVENTS
    assert all(ev["tool_name"] != "overflow-event" for ev in hub.get_job_tool_events("job-b1"))

    hub.handle_frame(
        r2,
        {
            "type": "job.tool_event",
            "job_id": "job-b2",
            "tool_name": "sibling-ev",
            "duration_ms": 2,
            "status": "ok",
        },
    )
    hub.unregister_runner(r1)
    assert hub.get_job_tool_events("job-b1") == []
    assert len(hub.get_job_tool_events("job-b2")) == 1
    hub.unregister_runner(r2)
    assert hub.get_job_tool_events("job-b2") == []
