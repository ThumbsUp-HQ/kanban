# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Daemon-side security and regression tests for SEC-RUNNR-013 (KAN-659).

Covers RunnerDaemon handshake PoP runner_id binding, post-handshake challenge_hello
oracle rejection, _running_tasks cancellation across disconnects, and signing key bounds.
"""

from __future__ import annotations

import asyncio
import base64
import json
import ssl
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from cryptography.x509.oid import NameOID

from agent.remote_runner.config import RunnerConfig
from agent.remote_runner.daemon import RunnerDaemon
from kanban.runners.hub import (
    ChallengeHelloFrame,
    HelloAckFrame,
    JobResultFrame,
    JobToolEventFrame,
)

if TYPE_CHECKING:
    from pathlib import Path


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


class _DaemonFakeWs:
    """In-memory fake websockets client connection for deterministic RunnerDaemon tests."""

    def __init__(self, inbound_frames: list[str]) -> None:
        self._inbound: asyncio.Queue[str | None] = asyncio.Queue()
        for frame in inbound_frames:
            self._inbound.put_nowait(frame)
        self._inbound.put_nowait(None)
        self.sent: list[str] = []
        self.result_event = asyncio.Event()

    async def send(self, data: str) -> None:
        self.sent.append(data)
        if '"job.result"' in data:
            self.result_event.set()

    async def recv(self) -> str:
        item = await self._inbound.get()
        assert item is not None
        return item

    def __aiter__(self) -> _DaemonFakeWs:
        return self

    async def __anext__(self) -> str:
        item = await self._inbound.get()
        if item is None:
            raise StopAsyncIteration
        return item


class _DaemonWsContext:
    """Async context manager yielding a _DaemonFakeWs."""

    def __init__(self, ws: _DaemonFakeWs) -> None:
        self._ws = ws

    async def __aenter__(self) -> _DaemonFakeWs:
        return self._ws

    async def __aexit__(self, *args: object) -> None:
        return None


def _write_daemon_cert_pair(
    tmp_path: Path, runner_id: uuid.UUID
) -> tuple[Path, Path, Path, ec.EllipticCurvePrivateKey]:
    """Write self-signed CA + runner leaf certificate and 0600 private key."""
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"runner:{runner_id}")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    ca_path = tmp_path / "ca.crt"
    cert_path = tmp_path / "runner.crt"
    key_path = tmp_path / "runner.key"
    pem_cert = cert.public_bytes(serialization.Encoding.PEM)
    pem_key = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    ca_path.write_bytes(pem_cert)
    cert_path.write_bytes(pem_cert)
    key_path.write_bytes(pem_key)
    key_path.chmod(0o600)
    return ca_path, cert_path, key_path, key


@pytest.mark.asyncio
async def test_sec_runnr_013_positive_daemon_handshake_and_job_execution(tmp_path: Path) -> None:
    """RunnerDaemon accepts valid matching challenge_hello, completes job, and exits cleanly."""
    runner_id = uuid.uuid4()
    ca_path, cert_path, key_path, _key = _write_daemon_cert_pair(tmp_path, runner_id)
    cfg = RunnerConfig(
        server_url="https://kanban.internal:8444",
        pool_slug="pool-pos",
        runner_id=runner_id,
        client_cert_path=cert_path,
        client_key_path=key_path,
        ca_cert_path=ca_path,
        heartbeat_interval_s=60.0,
    )

    class _FakeExecutor:
        async def execute_job(
            self,
            dispatch: Any,  # noqa: ANN401
            *,
            on_tool_event: Any,  # noqa: ANN401
        ) -> JobResultFrame:
            await on_tool_event(
                JobToolEventFrame(
                    job_id=dispatch.job_id,
                    tool_name="repo_read_file",
                    duration_ms=5,
                    status="ok",
                )
            )
            return JobResultFrame(
                job_id=dispatch.job_id,
                status="ok",
                exit_code=0,
                stdout_b64=_b64(b"ok"),
            )

    ch = ChallengeHelloFrame(nonce="a" * 64, runner_id=runner_id).model_dump_json()
    ack = HelloAckFrame(heartbeat_interval_s=3600).model_dump_json()
    dispatch_msg = json.dumps(
        {
            "type": "job.dispatch",
            "job_id": "job-daemon-ok",
            "execution_id": "exec-ok",
            "agent_spec": {"slug": "check"},
            "context_yaml_b64": _b64(b"ok: true"),
            "ephemeral_mcp_token": "tok-1",
        }
    )

    fake_ws = _DaemonFakeWs([ch, ack, dispatch_msg])
    daemon = RunnerDaemon(
        cfg,
        executor=cast("Any", _FakeExecutor()),
        ws_connector=lambda *_a, **_kw: _DaemonWsContext(fake_ws),
    )

    async def _stop_after_result() -> None:
        await fake_ws.result_event.wait()
        fake_ws._inbound.put_nowait(None)  # noqa: SLF001

    stopper = asyncio.create_task(_stop_after_result())
    await daemon._connect_and_run(  # noqa: SLF001
        "wss://kanban.internal:8444/ws", ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    )
    await stopper

    assert any(json.loads(s).get("type") == "challenge_response" for s in fake_ws.sent)
    assert any(json.loads(s).get("type") == "job.result" for s in fake_ws.sent)
    assert daemon._running_tasks == {}  # noqa: SLF001


@pytest.mark.asyncio
async def test_sec_runnr_013_daemon_rejects_mid_session_oracle_and_foreign_runner_id(
    tmp_path: Path,
) -> None:
    """Daemon rejects foreign runner_id during handshake and any post-handshake challenge_hello."""
    runner_id = uuid.uuid4()
    foreign_id = uuid.uuid4()
    ca_path, cert_path, key_path, _key = _write_daemon_cert_pair(tmp_path, runner_id)
    cfg = RunnerConfig(
        server_url="https://kanban.internal:8444",
        pool_slug="pool-oracle",
        runner_id=runner_id,
        client_cert_path=cert_path,
        client_key_path=key_path,
        ca_cert_path=ca_path,
        heartbeat_interval_s=60.0,
    )

    # Direct _sign_challenge rejects foreign runner_id
    daemon = RunnerDaemon(cfg)
    with pytest.raises(ValueError, match="mismatched runner_id"):
        daemon._sign_challenge("n" * 64, foreign_id)  # noqa: SLF001

    # Handshake challenge_hello with foreign runner_id raises and never signs
    bad_hs_ch = ChallengeHelloFrame(nonce="b" * 64, runner_id=foreign_id).model_dump_json()
    ws_foreign = _DaemonFakeWs([bad_hs_ch])
    daemon_hs = RunnerDaemon(cfg, ws_connector=lambda *_a, **_kw: _DaemonWsContext(ws_foreign))
    with pytest.raises(ValueError, match="runner_id mismatch"):
        await daemon_hs._connect_and_run(  # noqa: SLF001
            "wss://kanban.internal:8444/ws", ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        )
    assert not any(json.loads(s).get("type") == "challenge_response" for s in ws_foreign.sent)

    # Mid-session challenge_hello AFTER HelloAckFrame is rejected even if runner_id matches
    valid_ch = ChallengeHelloFrame(nonce="c" * 64, runner_id=runner_id).model_dump_json()
    ack = HelloAckFrame(heartbeat_interval_s=3600).model_dump_json()
    mid_oracle_ch = ChallengeHelloFrame(nonce="d" * 64, runner_id=runner_id).model_dump_json()
    ws_mid = _DaemonFakeWs([valid_ch, ack, mid_oracle_ch])
    daemon_mid = RunnerDaemon(cfg, ws_connector=lambda *_a, **_kw: _DaemonWsContext(ws_mid))
    with pytest.raises(ValueError, match="Post-handshake challenge_hello"):
        await daemon_mid._connect_and_run(  # noqa: SLF001
            "wss://kanban.internal:8444/ws", ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        )
    responses = [s for s in ws_mid.sent if json.loads(s).get("type") == "challenge_response"]
    assert len(responses) == 1, "Only the initial handshake PoP challenge may be signed"


@pytest.mark.asyncio
async def test_sec_runnr_013_daemon_cancels_running_tasks_on_disconnect(tmp_path: Path) -> None:
    """Disconnect cancels _running_tasks so stale job.result never leaks onto next connection."""
    runner_id = uuid.uuid4()
    ca_path, cert_path, key_path, _key = _write_daemon_cert_pair(tmp_path, runner_id)
    cfg = RunnerConfig(
        server_url="https://kanban.internal:8444",
        pool_slug="pool-cancel",
        runner_id=runner_id,
        client_cert_path=cert_path,
        client_key_path=key_path,
        ca_cert_path=ca_path,
        heartbeat_interval_s=60.0,
    )

    started = asyncio.Event()
    cancelled = asyncio.Event()

    class _SlowExecutor:
        async def execute_job(
            self,
            dispatch: Any,  # noqa: ANN401
            *,
            on_tool_event: Any,  # noqa: ANN401
        ) -> JobResultFrame:
            del dispatch, on_tool_event
            started.set()
            try:
                await asyncio.sleep(30.0)
            except asyncio.CancelledError:
                cancelled.set()
                raise
            return JobResultFrame(job_id="unused", status="ok", exit_code=0)

    valid_ch = ChallengeHelloFrame(nonce="e" * 64, runner_id=runner_id).model_dump_json()
    ack = HelloAckFrame(heartbeat_interval_s=3600).model_dump_json()
    dispatch_msg = json.dumps(
        {
            "type": "job.dispatch",
            "job_id": "job-slow-stale",
            "execution_id": "exec-slow",
            "agent_spec": {"slug": "check"},
            "context_yaml_b64": _b64(b"ok: true"),
            "ephemeral_mcp_token": "tok-2",
        }
    )
    ws_conn1 = _DaemonFakeWs([valid_ch, ack, dispatch_msg])
    ws_conn1._inbound = asyncio.Queue()  # noqa: SLF001
    ws_conn1._inbound.put_nowait(valid_ch)  # noqa: SLF001
    ws_conn1._inbound.put_nowait(ack)  # noqa: SLF001
    ws_conn1._inbound.put_nowait(dispatch_msg)  # noqa: SLF001

    daemon = RunnerDaemon(
        cfg,
        executor=cast("Any", _SlowExecutor()),
        ws_connector=lambda *_a, **_kw: _DaemonWsContext(ws_conn1),
    )

    async def _drop_once_started() -> None:
        await started.wait()
        ws_conn1._inbound.put_nowait(None)  # noqa: SLF001

    dropper = asyncio.create_task(_drop_once_started())
    await daemon._connect_and_run(  # noqa: SLF001
        "wss://kanban.internal:8444/ws", ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    )
    await dropper

    assert cancelled.is_set()
    assert daemon._running_tasks == {}  # noqa: SLF001
    assert daemon._active_jobs == set()  # noqa: SLF001
    assert not any(json.loads(s).get("type") == "job.result" for s in ws_conn1.sent)


@pytest.mark.asyncio
async def test_sec_runnr_013_daemon_legacy_cfg_and_non_dict_frame(tmp_path: Path) -> None:
    """Legacy cert_path/key_path config parity and non-dict JSON ignored cleanly in main loop."""
    runner_id = uuid.uuid4()
    ca_path, cert_path, key_path, _key = _write_daemon_cert_pair(tmp_path, runner_id)
    cfg = RunnerConfig(
        server_url="https://kanban.internal:8444",
        pool_slug="pool-legacy-cfg",
        runner_id=runner_id,
        cert_path=cert_path,
        key_path=key_path,
        ca_cert_path=ca_path,
        heartbeat_interval_s=60.0,
    )
    valid_ch = ChallengeHelloFrame(nonce="f" * 64, runner_id=runner_id).model_dump_json()
    ack = HelloAckFrame(heartbeat_interval_s=3600).model_dump_json()
    ws_daemon = _DaemonFakeWs([valid_ch, ack, "[]"])
    daemon = RunnerDaemon(cfg, ws_connector=lambda *_a, **_kw: _DaemonWsContext(ws_daemon))
    await daemon._connect_and_run(  # noqa: SLF001
        "wss://kanban.internal:8444/ws", ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    )


def test_sec_runnr_013_daemon_sign_challenge_key_types_and_bounds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Ed25519, RSA-PSS, missing-cert, and unsupported key errors in _sign_challenge."""
    runner_id = uuid.uuid4()
    priv_keys: list[ed25519.Ed25519PrivateKey | rsa.RSAPrivateKey] = [
        ed25519.Ed25519PrivateKey.generate(),
        rsa.generate_private_key(public_exponent=65537, key_size=2048),
    ]
    for idx, priv_key in enumerate(priv_keys):
        sub_dir = tmp_path / f"alg-{idx}"
        sub_dir.mkdir()
        now = datetime.now(UTC)
        subj = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"r-{runner_id}")])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subj)
            .issuer_name(subj)
            .public_key(priv_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=1))
            .sign(
                priv_key,
                None if isinstance(priv_key, ed25519.Ed25519PrivateKey) else hashes.SHA256(),
            )
        )
        cert_path = sub_dir / "runner.crt"
        key_path = sub_dir / "runner.key"
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(
            priv_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        key_path.chmod(0o600)
        d = RunnerDaemon(
            RunnerConfig(
                server_url="https://kanban.internal:8444",
                pool_slug="pool-alg",
                runner_id=runner_id,
                client_cert_path=cert_path,
                client_key_path=key_path,
                ca_cert_path=cert_path,
            )
        )
        nonce = "a" * 64
        sig = base64.b64decode(d._sign_challenge(nonce, runner_id))  # noqa: SLF001
        fp_hex = cert.fingerprint(hashes.SHA256()).hex()
        payload = f"kb-runner-pop-v1:{runner_id}:{nonce}:{fp_hex}".encode()
        if isinstance(priv_key, ed25519.Ed25519PrivateKey):
            priv_key.public_key().verify(sig, payload)
        else:
            priv_key.public_key().verify(
                sig,
                payload,
                padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
                hashes.SHA256(),
            )

    monkeypatch.setattr(serialization, "load_pem_private_key", lambda *_a, **_kw: object())
    with pytest.raises(TypeError, match="Unsupported key type"):
        d._sign_challenge("b" * 64, runner_id)  # noqa: SLF001

    d.config = cast(
        "Any",
        SimpleNamespace(
            client_cert_path=None,
            cert_path=None,
            client_key_path=None,
            key_path=None,
        ),
    )
    with pytest.raises(ValueError, match="Missing client certificate or key path"):
        d._sign_challenge("c" * 64, runner_id)  # noqa: SLF001
