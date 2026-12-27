# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""TCP listener tests for kanban.sandbox.worker plus worker/client integration (KAN-868)."""

# ruff: noqa: SLF001

from __future__ import annotations

import asyncio
import json
import socket
import struct
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from kanban.app import create_app
from kanban.sandbox.nsjail_runner import ScriptOutputTooLargeError, TierBNsjailRunner
from kanban.sandbox.probe import SandboxProbeResult, SandboxUnavailableError
from kanban.sandbox.remote_client import (
    MAX_RESPONSE_FRAME_BYTES,
    SANDBOX_ADDR_ENV_VAR,
    RemoteSandboxTierBRunner,
)
from kanban.sandbox.worker import (
    SANDBOX_TCP_ADDR_ENV_VAR,
    WORKER_ENV_ALLOWLIST,
    SandboxWorker,
    _async_main,
    resolve_sandbox_tcp_addr,
    scrub_process_environ,
    send_sandbox_request,
)
from kanban.settings import Settings
from kanban.tests.sandbox.test_sandbox_worker import _FakeSubprocessLauncher

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])  # loopback only


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _tcp_roundtrip(port: int, raw: bytes) -> dict[str, Any]:
    reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 2.0)
    try:
        writer.write(raw)
        await writer.drain()
        (length,) = struct.unpack(">I", await asyncio.wait_for(reader.readexactly(4), 2.0))
        body = await asyncio.wait_for(reader.readexactly(length), 2.0)
        parsed: dict[str, Any] = json.loads(body)
        return parsed
    finally:
        writer.close()
        await writer.wait_closed()


def test_tcp_addr_env_is_allowlisted_and_survives_scrub() -> None:
    """KANBAN_SANDBOX_TCP_ADDR is the only listener env var kept by the env scrubber."""
    assert SANDBOX_TCP_ADDR_ENV_VAR in WORKER_ENV_ALLOWLIST
    env = {SANDBOX_TCP_ADDR_ENV_VAR: "127.0.0.1:9", "OTHER_VAR": "x"}
    assert scrub_process_environ(env) == ["OTHER_VAR"]
    assert env == {SANDBOX_TCP_ADDR_ENV_VAR: "127.0.0.1:9"}


def test_resolve_tcp_addr_precedence_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Override beats env; blank disables; malformed raises ValueError."""
    monkeypatch.delenv(SANDBOX_TCP_ADDR_ENV_VAR, raising=False)
    assert resolve_sandbox_tcp_addr() is None
    monkeypatch.setenv(SANDBOX_TCP_ADDR_ENV_VAR, "  ")
    assert resolve_sandbox_tcp_addr() is None
    monkeypatch.setenv(SANDBOX_TCP_ADDR_ENV_VAR, "127.0.0.1:8001")
    assert resolve_sandbox_tcp_addr() == ("127.0.0.1", 8001)
    assert resolve_sandbox_tcp_addr("[::1]:8002") == ("::1", 8002)
    assert resolve_sandbox_tcp_addr("") is None
    for bad in (":8000", "host", "host:0", "host:99999"):
        with pytest.raises(ValueError, match="TCP"):
            resolve_sandbox_tcp_addr(bad)
    with pytest.raises(ValueError, match="TCP"):
        SandboxWorker(socket_path="/tmp/unused.sock", tcp_addr="nonsense")


async def test_worker_serves_tcp_and_unix_and_cleans_up() -> None:
    """With a TCP address the worker serves both transports and releases the port."""
    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="kb_") as tmp:
        sock = Path(tmp) / "w.sock"
        worker = SandboxWorker(
            socket_path=sock,
            tcp_addr=f"127.0.0.1:{port}",
            probe_result=SandboxProbeResult(available=False, message="off"),
        )
        stop, ready = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(worker.serve(stop_event=stop, ready_event=ready))
        await asyncio.wait_for(ready.wait(), 2.0)
        try:
            payload = json.dumps({"op": "healthcheck"}).encode()
            tcp_reply = await _tcp_roundtrip(port, struct.pack(">I", len(payload)) + payload)
            assert tcp_reply["ok"] is True
            assert tcp_reply["tcp_listening"] is True
            unix_reply = await send_sandbox_request(sock, {"op": "healthcheck"})
            assert unix_reply["ok"] is True
        finally:
            stop.set()
            await asyncio.wait_for(task, 3.0)
        assert not sock.exists()
        assert worker._tcp_server is None
        with pytest.raises(OSError):  # noqa: PT011
            await asyncio.open_connection("127.0.0.1", port)


async def test_tcp_enforces_request_cap_and_malformed_frames() -> None:
    """TCP connections share the 256 KiB cap, empty-frame, and bad-JSON handling."""
    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="kb_") as tmp:
        worker = SandboxWorker(
            socket_path=Path(tmp) / "w.sock",
            tcp_addr=f"127.0.0.1:{port}",
            probe_result=SandboxProbeResult(available=False, message="off"),
        )
        stop, ready = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(worker.serve(stop_event=stop, ready_event=ready))
        await asyncio.wait_for(ready.wait(), 2.0)
        try:
            too_big = await _tcp_roundtrip(port, struct.pack(">I", 262_145))
            assert too_big["error_code"] == "PAYLOAD_TOO_LARGE"
            empty = await _tcp_roundtrip(port, struct.pack(">I", 0))
            assert empty["error_code"] == "INVALID_REQUEST"
            bad = await _tcp_roundtrip(port, struct.pack(">I", 5) + b"{bad}")
            assert bad["error_code"] == "INVALID_REQUEST"
        finally:
            stop.set()
            await asyncio.wait_for(task, 3.0)


async def test_oversize_response_is_replaced_by_bounded_error() -> None:
    """The worker never writes a reply frame above 131072 bytes."""
    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="kb_") as tmp:
        worker = SandboxWorker(
            socket_path=Path(tmp) / "w.sock",
            tcp_addr=f"127.0.0.1:{port}",
            probe_result=SandboxProbeResult(available=False, message="off"),
        )

        async def _huge(payload: dict[str, Any]) -> dict[str, Any]:
            del payload
            return {"ok": True, "stdout_b64": "A" * (MAX_RESPONSE_FRAME_BYTES + 10)}

        stop, ready = asyncio.Event(), asyncio.Event()
        with patch.object(worker, "dispatch_payload", _huge):
            task = asyncio.create_task(worker.serve(stop_event=stop, ready_event=ready))
            await asyncio.wait_for(ready.wait(), 2.0)
            try:
                payload = json.dumps({"op": "execute"}).encode()
                reply = await _tcp_roundtrip(port, struct.pack(">I", len(payload)) + payload)
            finally:
                stop.set()
                await asyncio.wait_for(task, 3.0)
        assert reply["error_code"] == "RESPONSE_TOO_LARGE"

        # Client maps the worker-side verdict deterministically.
        with pytest.raises(ScriptOutputTooLargeError):
            raise RemoteSandboxTierBRunner._map_failure(reply)


async def test_tcp_bind_failure_cleans_unix_socket_and_raises() -> None:
    """If the TCP bind fails the Unix socket is torn down and the error propagates."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        port = int(blocker.getsockname()[1])
        with tempfile.TemporaryDirectory(prefix="kb_") as tmp:
            sock = Path(tmp) / "w.sock"
            worker = SandboxWorker(socket_path=sock, tcp_addr=f"127.0.0.1:{port}")
            with pytest.raises(OSError):  # noqa: PT011
                await asyncio.wait_for(worker.serve(), 3.0)
            assert not sock.exists()
            assert worker._server is None
            assert worker._tcp_server is None


async def test_once_mode_stops_after_single_tcp_connection() -> None:
    """--once also applies to TCP connections."""
    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="kb_") as tmp:
        worker = SandboxWorker(
            socket_path=Path(tmp) / "w.sock",
            tcp_addr=f"127.0.0.1:{port}",
            probe_result=SandboxProbeResult(available=False, message="off"),
        )
        ready = asyncio.Event()
        task = asyncio.create_task(worker.serve(once=True, ready_event=ready))
        await asyncio.wait_for(ready.wait(), 2.0)
        payload = json.dumps({"op": "healthcheck"}).encode()
        reply = await _tcp_roundtrip(port, struct.pack(">I", len(payload)) + payload)
        assert reply["ok"] is True
        await asyncio.wait_for(task, 3.0)


async def test_remote_client_end_to_end_against_tcp_worker() -> None:
    """RemoteSandboxTierBRunner executes Tier B through a live TCP SandboxWorker."""
    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="kb_") as tmp:
        launcher = _FakeSubprocessLauncher(stdout=b'{"computed":42}', returncode=0)
        worker = SandboxWorker(
            socket_path=Path(tmp) / "w.sock",
            tcp_addr=f"127.0.0.1:{port}",
            launcher=launcher,
            probe_result=SandboxProbeResult(available=True),
            runtime_base_dir=Path(tmp),
        )
        stop, ready = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(worker.serve(stop_event=stop, ready_event=ready))
        await asyncio.wait_for(ready.wait(), 2.0)
        try:
            runner = RemoteSandboxTierBRunner(f"127.0.0.1:{port}")
            out = await runner.run("print('x')", b'{"a":1}', timeout_ms=1500)
            assert out == b'{"computed":42}'
            assert len(launcher.calls) == 1

            # Client-side timeout_ms cap matches worker MAX_TIER_B_TIMEOUT_MS (3_000 ms).
            with pytest.raises(ValueError, match="timeout_ms"):
                await runner.run("print('x')", b"{}", timeout_ms=9999)

            # Worker-side verdicts (e.g. empty script_source) surface as typed errors.
            with pytest.raises(Exception, match="INVALID_REQUEST") as exc_info:
                await runner.run("", b"{}", timeout_ms=1500)
            assert getattr(exc_info.value, "error_code", None) == "INVALID_REQUEST"

            # Worker with a failed userns probe reports SANDBOX_UNAVAILABLE -> 503.
            worker._probe_result = SandboxProbeResult(available=False, message="denied")
            with pytest.raises(SandboxUnavailableError):
                await runner.run("print('x')", b"{}")
        finally:
            stop.set()
            await asyncio.wait_for(task, 3.0)

        # Worker gone: fail closed, no local fallback.
        with pytest.raises(SandboxUnavailableError):
            await runner.run("print('x')", b"{}")


async def test_cli_tcp_addr_argument_and_invalid_addr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--tcp-addr binds the listener; malformed values exit 2 without starting."""
    assert await _async_main(["run", "--tcp-addr", "not-an-addr", "--once"]) == 2
    assert "Invalid sandbox TCP address" in capsys.readouterr().err

    port = _free_port()
    with (
        tempfile.TemporaryDirectory(prefix="kb_") as tmp,
        patch("kanban.sandbox.worker.scrub_process_environ"),
    ):
        sock = Path(tmp) / "w.sock"
        task = asyncio.create_task(
            _async_main(["run", "--once", "--socket", str(sock), "--tcp-addr", f"127.0.0.1:{port}"])
        )
        for _ in range(100):
            try:
                payload = json.dumps({"op": "healthcheck"}).encode()
                reply = await _tcp_roundtrip(port, struct.pack(">I", len(payload)) + payload)
                break
            except OSError:
                await asyncio.sleep(0.02)
        else:
            pytest.fail("TCP listener never came up")
        assert reply["ok"] is True
        assert await asyncio.wait_for(task, 3.0) == 0


def test_create_app_wires_remote_runner_when_addr_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """KANBAN_SANDBOX_ADDR swaps in the remote runner and reflects endpoint reachability."""
    (tmp_path / "index.html").write_text("<!doctype html>", encoding="utf-8")
    settings = Settings(web_dist=tmp_path, deployment_mode="production")

    monkeypatch.delenv(SANDBOX_ADDR_ENV_VAR, raising=False)
    local_app = create_app(settings)
    assert isinstance(local_app.state.tier_b_runner, TierBNsjailRunner)

    # Non-loopback plaintext TCP fails closed in default production mode unless opted in.
    monkeypatch.delenv("KB_DEPLOYMENT_MODE", raising=False)
    monkeypatch.delenv("KANBAN_DEPLOYMENT_MODE", raising=False)
    monkeypatch.delenv("KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP", raising=False)
    monkeypatch.setenv(SANDBOX_ADDR_ENV_VAR, "script-sandbox:8123")
    with pytest.raises(ValueError, match="production mode"):
        create_app(settings)

    # Loopback TCP works cleanly in default production mode; unreachable port reports False.
    dead_loopback = f"127.0.0.1:{_free_port()}"
    monkeypatch.setenv(SANDBOX_ADDR_ENV_VAR, dead_loopback)
    loopback_app = create_app(settings)
    assert isinstance(loopback_app.state.tier_b_runner, RemoteSandboxTierBRunner)
    assert loopback_app.state.tier_b_sandbox_available is False

    # Explicit opt-in permits internal Compose bridge TCP sandbox endpoint.
    monkeypatch.setenv("KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP", "1")
    monkeypatch.setenv(SANDBOX_ADDR_ENV_VAR, "script-sandbox:8123")
    remote_app = create_app(settings)
    assert isinstance(remote_app.state.tier_b_runner, RemoteSandboxTierBRunner)
    assert remote_app.state.tier_b_sandbox_available is False
    assert remote_app.state.tier_b_runner.endpoint.host == "script-sandbox"

    # Reachable Unix socket sandbox: reports tier_b_sandbox_available = True.
    import socket as stdlib_socket  # noqa: PLC0415

    sock_path = tmp_path / "sandbox.sock"
    with stdlib_socket.socket(stdlib_socket.AF_UNIX, stdlib_socket.SOCK_STREAM) as srv:
        srv.bind(str(sock_path))
        srv.listen(1)
        monkeypatch.setenv(SANDBOX_ADDR_ENV_VAR, f"unix:{sock_path}")
        reachable_app = create_app(settings)
        assert isinstance(reachable_app.state.tier_b_runner, RemoteSandboxTierBRunner)
        assert reachable_app.state.tier_b_sandbox_available is True

    # Reachable TCP probe path (mocked connection so --disable-socket stays respected).
    monkeypatch.setenv(SANDBOX_ADDR_ENV_VAR, "script-sandbox:8765")
    with patch("kanban.app._probe_remote_sandbox_reachable", return_value=True):
        tcp_reachable_app = create_app(settings)
        assert tcp_reachable_app.state.tier_b_sandbox_available is True

    monkeypatch.setenv(SANDBOX_ADDR_ENV_VAR, "bad addr")
    with pytest.raises(ValueError, match="host:port"):
        create_app(settings)


def test_probe_remote_sandbox_reachable_edge_cases() -> None:
    """Verify _probe_remote_sandbox_reachable handles live TCP and malformed endpoints."""
    import socket as stdlib_socket  # noqa: PLC0415
    from types import SimpleNamespace  # noqa: PLC0415

    from kanban.app import _probe_remote_sandbox_reachable  # noqa: PLC0415

    assert _probe_remote_sandbox_reachable(SimpleNamespace(kind="unix", path="")) is False
    assert (
        _probe_remote_sandbox_reachable(SimpleNamespace(kind="tcp", host="", port="bad")) is False
    )
    assert _probe_remote_sandbox_reachable(SimpleNamespace(kind="other")) is False

    with stdlib_socket.socket(stdlib_socket.AF_INET, stdlib_socket.SOCK_STREAM) as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        assert (
            _probe_remote_sandbox_reachable(
                SimpleNamespace(kind="tcp", host="127.0.0.1", port=port)
            )
            is True
        )


@pytest.mark.asyncio
async def test_remote_runner_dynamic_probe_reachable_tcp_and_unix(tmp_path: Path) -> None:
    """RemoteSandboxTierBRunner.probe_reachable reflects live sandbox state dynamically."""
    dead_port = _free_port()
    dead_runner = RemoteSandboxTierBRunner(f"127.0.0.1:{dead_port}")
    assert await dead_runner.probe_reachable(timeout_s=0.1) is False

    # Bring up a live TCP listener on that port and verify dynamic flip to True
    server = await asyncio.start_server(lambda _r, w: w.close(), "127.0.0.1", dead_port)
    try:
        assert await dead_runner.probe_reachable(timeout_s=0.25) is True
    finally:
        server.close()
        await server.wait_closed()
    assert await dead_runner.probe_reachable(timeout_s=0.1) is False

    # Unix socket dynamic probe
    sock_path = tmp_path / "dyn.sock"
    unix_runner = RemoteSandboxTierBRunner(f"unix:{sock_path}")
    assert await unix_runner.probe_reachable(timeout_s=0.1) is False
    unix_srv = await asyncio.start_unix_server(lambda _r, w: w.close(), path=str(sock_path))
    sock_path.chmod(0o600)
    try:
        assert await unix_runner.probe_reachable(timeout_s=0.25) is True
    finally:
        unix_srv.close()
        await unix_srv.wait_closed()
