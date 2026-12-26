# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for the fail-closed remote Tier B sandbox client (KAN-868)."""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import struct
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from kanban.api.problems import ProblemException
from kanban.sandbox import RemoteSandboxTierBRunner as ExportedRunner
from kanban.sandbox import worker as worker_mod
from kanban.sandbox.nsjail_runner import (
    SandboxExecutionError,
    ScriptOutputTooLargeError,
    ScriptTimeoutError,
)
from kanban.sandbox.probe import SandboxUnavailableError
from kanban.sandbox.remote_client import (
    HEADER_STRUCT,
    MAX_REQUEST_FRAME_BYTES,
    MAX_RESPONSE_FRAME_BYTES,
    MAX_STDOUT_BYTES,
    MAX_TIER_B_TIMEOUT_MS,
    SANDBOX_ADDR_ENV_VAR,
    RemoteSandboxTierBRunner,
    SandboxEndpoint,
    _bounded,
    parse_sandbox_endpoint,
    parse_tcp_addr,
)

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])  # loopback only

Reply = bytes | Callable[[asyncio.StreamWriter], Awaitable[None]]


def _frame(obj: object) -> bytes:
    body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    return struct.pack(">I", len(body)) + body


class _FakeWorker:
    """Scriptable in-process sandbox worker capturing the decoded request frame."""

    def __init__(self, reply: Reply) -> None:
        self.reply = reply
        self.requests: list[dict[str, Any]] = []
        self.tasks: set[asyncio.Task[Any]] = set()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        current = asyncio.current_task()
        if current is not None:
            self.tasks.add(current)
        try:
            hdr = await reader.readexactly(4)
            (length,) = struct.unpack(">I", hdr)
            body = await reader.readexactly(length)
            self.requests.append(json.loads(body))
            if callable(self.reply):
                await self.reply(writer)
            else:
                writer.write(self.reply)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()


async def _tcp_worker(reply: Reply) -> tuple[asyncio.AbstractServer, _FakeWorker, str]:
    fake = _FakeWorker(reply)
    server = await asyncio.start_server(fake.handle, host="127.0.0.1", port=0)
    port = server.sockets[0].getsockname()[1]
    return server, fake, f"127.0.0.1:{port}"


@pytest.fixture
async def serve() -> AsyncIterator[Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]]]:
    """Start scriptable fake TCP workers and close them after the test."""
    servers: list[asyncio.AbstractServer] = []
    fakes: list[_FakeWorker] = []

    async def _start(reply: Reply) -> tuple[_FakeWorker, str]:
        server, fake, addr = await _tcp_worker(reply)
        servers.append(server)
        fakes.append(fake)
        return fake, addr

    yield _start
    for fake in fakes:
        for task in list(fake.tasks):
            task.cancel()
    for server in servers:
        server.close()
        await server.wait_closed()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _ok_reply(stdout: bytes = b'{"v":1}') -> bytes:
    return _frame({"ok": True, "tier": "tier_b", "stdout_b64": base64.b64encode(stdout).decode()})


# ---------------------------------------------------------------------------
# Address parsing and construction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("addr", "expected"),
    [
        ("127.0.0.1:9000", ("127.0.0.1", 9000)),
        ("script-sandbox:8123", ("script-sandbox", 8123)),
        ("localhost:1", ("localhost", 1)),
        ("[::1]:65535", ("::1", 65535)),
        ("0.0.0.0:7000", ("0.0.0.0", 7000)),  # noqa: S104 - explicit wildcard is allowed
    ],
)
def test_parse_tcp_addr_accepts_strict_forms(addr: str, expected: tuple[str, int]) -> None:
    """Well-formed host:port values parse; wildcard binds only when written explicitly."""
    assert parse_tcp_addr(addr) == expected


@pytest.mark.parametrize(
    "addr",
    [
        "",
        " 127.0.0.1:80",
        "127.0.0.1:80 ",
        ":8080",
        "host",
        "host:",
        "host:0",
        "host:65536",
        "host:-1",
        "host:8x",
        "host:123456",
        "host:\u0663\u0663",
        "a:b:80",
        "bad_host!:80",
        "-bad.example:80",
        "[::1]80",
        "[zzz]:80",
        "[::1]:",
        "[]:80",
    ],
)
def test_parse_tcp_addr_rejects_malformed(addr: str) -> None:
    """Malformed addresses are rejected without echoing the raw input."""
    with pytest.raises(ValueError, match=r"^[^\n]+$"):
        parse_tcp_addr(addr)


def test_parse_tcp_addr_errors_do_not_echo_input() -> None:
    """Rejection messages never contain the raw (possibly sensitive) input."""
    for raw in ("zq7marker", "zq7marker:99999", "zq7_marker:80", "[zq7marker]:80"):
        with pytest.raises(ValueError, match="TCP") as exc_info:
            parse_tcp_addr(raw)
        assert "zq7marker" not in str(exc_info.value)


def test_parse_sandbox_endpoint_variants() -> None:
    """TCP and unix endpoints parse; unclean unix paths are rejected."""
    assert parse_sandbox_endpoint("db-sandbox:9") == SandboxEndpoint("tcp", "db-sandbox", 9, None)
    assert parse_sandbox_endpoint("unix:/run/kanban/sandbox/worker.sock") == SandboxEndpoint(
        "unix", None, None, "/run/kanban/sandbox/worker.sock"
    )
    for bad in (
        "unix:relative.sock",
        "unix:",
        "unix:/run/../etc/x.sock",
        "unix:/run/kanban/sandbox/",
        "unix:/run/x\x00.sock",
        "unix:/run/x.sock ",
    ):
        with pytest.raises(ValueError, match="unix"):
            parse_sandbox_endpoint(bad)
    with pytest.raises(ValueError, match="host:port"):
        parse_sandbox_endpoint("no-port")


def test_runner_construction_env_repr_and_exports(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runner validates timeouts, builds from env, and never reveals secrets in repr."""
    assert ExportedRunner is RemoteSandboxTierBRunner
    for kwargs in ({"connect_timeout_s": 0}, {"io_timeout_s": -1.0}):
        with pytest.raises(ValueError, match="positive"):
            RemoteSandboxTierBRunner("127.0.0.1:9", **kwargs)
    runner = RemoteSandboxTierBRunner("127.0.0.1:9")
    assert runner.endpoint.kind == "tcp"
    assert repr(runner) == "RemoteSandboxTierBRunner(kind='tcp')"
    assert "127.0.0.1" not in repr(runner)

    monkeypatch.delenv(SANDBOX_ADDR_ENV_VAR, raising=False)
    assert RemoteSandboxTierBRunner.from_env() is None
    monkeypatch.setenv(SANDBOX_ADDR_ENV_VAR, "   ")
    assert RemoteSandboxTierBRunner.from_env() is None
    monkeypatch.setenv(SANDBOX_ADDR_ENV_VAR, " unix:/tmp/w.sock ")
    from_env = RemoteSandboxTierBRunner.from_env()
    assert from_env is not None
    assert from_env.endpoint.path == "/tmp/w.sock"
    assert RemoteSandboxTierBRunner.from_env({SANDBOX_ADDR_ENV_VAR: "127.0.0.1:1"}) is not None
    with pytest.raises(ValueError, match="production mode"):
        RemoteSandboxTierBRunner.from_env({SANDBOX_ADDR_ENV_VAR: "h:1"})
    assert (
        RemoteSandboxTierBRunner.from_env(
            {SANDBOX_ADDR_ENV_VAR: "h:1", "KB_DEPLOYMENT_MODE": "standalone"}
        )
        is not None
    )
    monkeypatch.setenv(SANDBOX_ADDR_ENV_VAR, "bogus")
    with pytest.raises(ValueError, match="host:port"):
        RemoteSandboxTierBRunner.from_env()


def test_constants_match_worker_protocol() -> None:
    """Client frame caps stay in lockstep with the worker (drift guard)."""
    assert MAX_REQUEST_FRAME_BYTES == worker_mod.MAX_REQUEST_PAYLOAD_BYTES == 262_144
    assert MAX_RESPONSE_FRAME_BYTES == worker_mod.MAX_RESPONSE_FRAME_BYTES == 131_072
    assert MAX_STDOUT_BYTES == worker_mod.MAX_RESPONSE_STDOUT_BYTES == 65_536
    assert MAX_TIER_B_TIMEOUT_MS == worker_mod.MAX_TIER_B_TIMEOUT_MS
    assert HEADER_STRUCT.format == worker_mod.HEADER_STRUCT.format


def test_bounded_sanitizes_untrusted_text() -> None:
    """Worker-supplied detail is truncated, single-line, and type-checked."""
    assert _bounded(None) == ""
    assert _bounded(42) == ""
    cleaned = _bounded("a\nb\x00c" + "z" * 2000)
    assert "\n" not in cleaned
    assert "\x00" not in cleaned
    assert len(cleaned) == 512


# ---------------------------------------------------------------------------
# Happy path and request shape
# ---------------------------------------------------------------------------


async def test_run_success_sends_expected_request_without_secrets(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
) -> None:
    """A successful round trip returns stdout and never serializes token or policy."""
    fake, addr = await serve(_ok_reply(b'{"answer":42}'))
    runner = RemoteSandboxTierBRunner(addr)
    secret = "tok-" + base64.b64encode(b"\x01\x02\x03\x04\x05\x06\x07").decode()
    out = await runner.run(
        "print(1)",
        b'{"x":1}',
        timeout_ms=1500,
        token=secret,
        policy=object(),  # type: ignore[arg-type]
        app=object(),
        extra="ignored",
    )
    assert out == b'{"answer":42}'
    (req,) = fake.requests
    assert req == {
        "op": "execute",
        "tier": "tier_b",
        "script_source": "print(1)",
        "input_b64": base64.b64encode(b'{"x":1}').decode(),
        "timeout_ms": 1500,
    }
    assert secret not in json.dumps(req)


async def test_run_over_unix_socket() -> None:
    """unix:/path endpoints use the same framed protocol."""
    with tempfile.TemporaryDirectory(prefix="kb_") as tmp:
        sock = Path(tmp) / "w.sock"
        fake = _FakeWorker(_ok_reply(b"{}"))
        server = await asyncio.start_unix_server(fake.handle, path=str(sock))
        try:
            runner = RemoteSandboxTierBRunner(f"unix:{sock}")
            assert await runner.run("x", b"{}") == b"{}"
            assert fake.requests[0]["timeout_ms"] == MAX_TIER_B_TIMEOUT_MS
        finally:
            server.close()
            await server.wait_closed()


@pytest.mark.parametrize("bad_timeout", [0, -5, True])
async def test_run_rejects_invalid_timeout_locally(bad_timeout: Any) -> None:  # noqa: ANN401
    """Invalid timeouts raise ValueError before any network activity."""
    runner = RemoteSandboxTierBRunner(f"127.0.0.1:{_free_port()}")
    with pytest.raises(ValueError, match="timeout_ms"):
        await runner.run("x", b"{}", timeout_ms=bad_timeout)


async def test_run_rejects_oversize_request_without_connecting() -> None:
    """Requests above the 256 KiB frame cap fail locally with PAYLOAD_TOO_LARGE."""
    runner = RemoteSandboxTierBRunner(f"127.0.0.1:{_free_port()}")
    with pytest.raises(SandboxExecutionError) as exc_info:
        await runner.run("x", b"a" * MAX_REQUEST_FRAME_BYTES)
    assert exc_info.value.error_code == "PAYLOAD_TOO_LARGE"
    assert not isinstance(exc_info.value, SandboxUnavailableError)


# ---------------------------------------------------------------------------
# Worker verdict mapping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "exc_type", "code"),
    [
        ({"ok": False, "error_code": "SCRIPT_TIMEOUT", "detail": "x"}, ScriptTimeoutError, None),
        (
            {"ok": False, "error_code": "SCRIPT_OUTPUT_TOO_LARGE"},
            ScriptOutputTooLargeError,
            None,
        ),
        ({"ok": False, "error_code": "RESPONSE_TOO_LARGE"}, ScriptOutputTooLargeError, None),
        (
            {"ok": False, "error_code": "SANDBOX_UNAVAILABLE", "detail": "no userns"},
            SandboxUnavailableError,
            "SANDBOX_UNAVAILABLE",
        ),
        (
            {"ok": False, "error_code": "INVALID_LIMITS", "detail": "timeout\nbad"},
            SandboxExecutionError,
            "INVALID_LIMITS",
        ),
        (
            {"ok": False, "error_code": "lowercase-bad", "detail": "x"},
            SandboxUnavailableError,
            "SANDBOX_UNAVAILABLE",
        ),
        ({"ok": False, "detail": "no code"}, SandboxUnavailableError, "SANDBOX_UNAVAILABLE"),
        ({"ok": "yes", "stdout_b64": ""}, SandboxUnavailableError, "SANDBOX_UNAVAILABLE"),
    ],
)
async def test_worker_failures_map_to_typed_errors(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
    reply: dict[str, Any],
    exc_type: type[Exception],
    code: str | None,
) -> None:
    """Worker error codes map to the existing deterministic exception types."""
    _, addr = await serve(_frame(reply))
    runner = RemoteSandboxTierBRunner(addr)
    with pytest.raises(exc_type) as exc_info:
        await runner.run("x", b"{}")
    assert type(exc_info.value) is exc_type
    if code is not None:
        got = getattr(exc_info.value, "error_code", None) or getattr(exc_info.value, "code", None)
        assert got == code
    if exc_type is SandboxUnavailableError:
        assert isinstance(exc_info.value, ProblemException)
        assert exc_info.value.status == 503


async def test_unavailable_detail_never_echoes_worker_text(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
) -> None:
    """503 problem details are fixed strings, never worker-controlled text."""
    _, addr = await serve(
        _frame({"ok": False, "error_code": "SANDBOX_UNAVAILABLE", "detail": "LEAKY-INTERNAL"})
    )
    with pytest.raises(SandboxUnavailableError) as exc_info:
        await RemoteSandboxTierBRunner(addr).run("x", b"{}")
    assert "LEAKY-INTERNAL" not in str(exc_info.value.detail)
    assert addr not in str(exc_info.value.detail)


# ---------------------------------------------------------------------------
# Fail-closed transport and framing behavior
# ---------------------------------------------------------------------------


async def test_oversize_response_header_rejected_before_body_read(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
) -> None:
    """A declared reply length above 131072 fails immediately, with no body read."""

    async def _header_only(writer: asyncio.StreamWriter) -> None:
        writer.write(struct.pack(">I", MAX_RESPONSE_FRAME_BYTES + 1))
        await writer.drain()
        await asyncio.sleep(30)  # a client that tried readexactly() would block here

    _, addr = await serve(_header_only)
    runner = RemoteSandboxTierBRunner(addr, io_timeout_s=30.0)
    with pytest.raises(SandboxUnavailableError):
        await asyncio.wait_for(runner.run("x", b"{}", timeout_ms=1000), timeout=3.0)


async def test_response_exactly_at_cap_is_read(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
) -> None:
    """A reply exactly at the cap is accepted by the framing layer."""
    pad_len = MAX_RESPONSE_FRAME_BYTES - len(b'{"ok":false,"error_code":"X_ERR","detail":""}')
    body = json.dumps({"ok": False, "error_code": "X_ERR", "detail": "d" * pad_len}).encode()
    body = body.replace(b'": ', b'":').replace(b', "', b',"')
    assert len(body) == MAX_RESPONSE_FRAME_BYTES
    _, addr = await serve(struct.pack(">I", len(body)) + body)
    with pytest.raises(SandboxExecutionError) as exc_info:
        await RemoteSandboxTierBRunner(addr).run("x", b"{}")
    assert exc_info.value.error_code == "X_ERR"
    assert len(str(exc_info.value)) < 700


@pytest.mark.parametrize(
    "raw",
    [
        struct.pack(">I", 0),
        struct.pack(">I", 50) + b"short",
        b"\x00\x00",
        _frame("just-a-string"),
        _frame([1, 2]),
        struct.pack(">I", 5) + b"{bad}",
        struct.pack(">I", 3) + b"\xff\xfe\xfd",
        _frame({"ok": True}),
        _frame({"ok": True, "stdout_b64": 5}),
        _frame({"ok": True, "stdout_b64": "***not-base64***"}),
        _frame({"ok": True, "stdout_b64": "caf\u00e9"}),
        b"",
    ],
)
async def test_malformed_replies_fail_closed(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
    raw: bytes,
) -> None:
    """Truncated, empty, non-JSON, wrong-shape, or bad-base64 replies raise 503."""
    _, addr = await serve(raw)
    with pytest.raises(SandboxUnavailableError):
        await RemoteSandboxTierBRunner(addr, io_timeout_s=1.0).run("x", b"{}", timeout_ms=100)


async def test_stdout_above_cap_is_rejected(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
) -> None:
    """Decoded stdout above 64 KiB maps to ScriptOutputTooLargeError."""
    _, addr = await serve(_ok_reply(b"a" * (MAX_STDOUT_BYTES + 1)))
    with pytest.raises(ScriptOutputTooLargeError):
        await RemoteSandboxTierBRunner(addr).run("x", b"{}")


async def test_stdout_exactly_at_cap_is_accepted(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
) -> None:
    """Exactly 64 KiB of stdout is accepted."""
    _, addr = await serve(_ok_reply(b"a" * MAX_STDOUT_BYTES))
    out = await RemoteSandboxTierBRunner(addr).run("x", b"{}")
    assert len(out) == MAX_STDOUT_BYTES


async def test_connection_refused_fails_closed() -> None:
    """An unreachable worker yields SandboxUnavailableError with zero local fallback."""
    runner = RemoteSandboxTierBRunner(f"127.0.0.1:{_free_port()}")
    with pytest.raises(SandboxUnavailableError) as exc_info:
        await runner.run("x", b"{}")
    assert exc_info.value.status == 503
    assert exc_info.value.code == "SANDBOX_UNAVAILABLE"


async def test_missing_unix_socket_fails_closed(tmp_path: Path) -> None:
    """A missing unix socket also fails closed."""
    runner = RemoteSandboxTierBRunner(f"unix:{tmp_path / 'absent.sock'}")
    with pytest.raises(SandboxUnavailableError):
        await runner.run("x", b"{}")


async def test_silent_worker_times_out_with_503(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
) -> None:
    """A worker that never replies is cut off by the bounded response timeout."""

    async def _silent(writer: asyncio.StreamWriter) -> None:
        del writer
        await asyncio.sleep(30)

    _, addr = await serve(_silent)
    runner = RemoteSandboxTierBRunner(addr, io_timeout_s=0.2)
    with pytest.raises(SandboxUnavailableError):
        await asyncio.wait_for(runner.run("x", b"{}", timeout_ms=50), timeout=5.0)


async def test_slow_body_times_out_with_503(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
) -> None:
    """A worker that sends a header but stalls on the body hits the I/O timeout."""

    async def _stall(writer: asyncio.StreamWriter) -> None:
        writer.write(struct.pack(">I", 100) + b"{")
        await writer.drain()
        await asyncio.sleep(30)

    _, addr = await serve(_stall)
    runner = RemoteSandboxTierBRunner(addr, io_timeout_s=0.2)
    with pytest.raises(SandboxUnavailableError):
        await asyncio.wait_for(runner.run("x", b"{}", timeout_ms=50), timeout=5.0)


async def test_connect_timeout_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A black-holed connect attempt is bounded by connect_timeout_s."""

    async def _never_connects(*args: object, **kwargs: object) -> None:
        del args, kwargs
        await asyncio.sleep(30)

    monkeypatch.setattr(asyncio, "open_connection", _never_connects)
    runner = RemoteSandboxTierBRunner(
        "203.0.113.1:9", connect_timeout_s=0.05, allow_non_loopback_tcp=True
    )
    with pytest.raises(SandboxUnavailableError):
        await asyncio.wait_for(runner.run("x", b"{}"), timeout=3.0)


async def test_cancellation_is_not_swallowed(
    serve: Callable[[Reply], Awaitable[tuple[_FakeWorker, str]]],
) -> None:
    """Task cancellation propagates instead of being converted into a 503."""

    async def _silent(writer: asyncio.StreamWriter) -> None:
        del writer
        await asyncio.sleep(30)

    _, addr = await serve(_silent)
    task = asyncio.create_task(RemoteSandboxTierBRunner(addr, io_timeout_s=20.0).run("x", b"{}"))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
