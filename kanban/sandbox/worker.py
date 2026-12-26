# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardened isolated sandbox worker process entrypoint (KB-P5-14, S13.3, KAN-611).

Runs as non-root UID 10001:10001 on sandbox_net, listening on a dedicated Unix domain
socket inside /run/kanban/sandbox (mode 0700) without sharing root /run/kanban (STOR-07).
Executes Tier A WebAssembly (fuel <= 50M, memory <= 32 MiB, timeout <= 500ms) and
Tier B nsjail (scrubbed environment, fail-closed when CLONE_NEWUSER probe fails).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import contextlib
import json
import logging
import os
import signal
import struct
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from kanban.sandbox.nsjail_runner import (
    MAX_STDOUT_BYTES,
    MAX_TIMEOUT_MS,
    DefaultSubprocessLauncher,
    TierBNsjailRunner,
)
from kanban.sandbox.probe import (
    SandboxProbeResult,
    SandboxUnavailableError,
    SubprocessLauncher,
    probe_nsjail_userns,
)
from kanban.sandbox.remote_client import parse_tcp_addr
from kanban.sandbox.wasm_runner import (
    TierAWasmRunner,
    WasmRunError,
    WasmRunLimits,
)

if TYPE_CHECKING:
    from collections.abc import MutableMapping, Sequence

logger = logging.getLogger(__name__)

DEFAULT_SANDBOX_SOCK_DIR: Final[Path] = Path("/run/kanban/sandbox")
_ALLOWED_NSJAIL_BINS: Final[dict[str, Path]] = {
    "/usr/bin/nsjail": Path("/usr/bin/nsjail"),
    "/usr/local/bin/nsjail": Path("/usr/local/bin/nsjail"),
    "/bin/nsjail": Path("/bin/nsjail"),
}
DEFAULT_SANDBOX_SOCK_PATH: Final[Path] = DEFAULT_SANDBOX_SOCK_DIR / "worker.sock"
SANDBOX_SOCK_ENV_VAR: Final[str] = "KANBAN_SANDBOX_SOCK"
SANDBOX_TCP_ADDR_ENV_VAR: Final[str] = "KANBAN_SANDBOX_TCP_ADDR"

MAX_REQUEST_PAYLOAD_BYTES: Final[int] = 262_144  # 256 KiB
MAX_RESPONSE_STDOUT_BYTES: Final[int] = MAX_STDOUT_BYTES  # 65,536 bytes (64 KiB)
MAX_RESPONSE_FRAME_BYTES: Final[int] = 131_072  # 128 KiB reply frame cap (client enforces too)
MAX_TIER_A_FUEL: Final[int] = 50_000_000
MAX_TIER_A_MEMORY_BYTES: Final[int] = 33_554_432  # 32 MiB
MAX_TIER_A_TIMEOUT_MS: Final[int] = 500
MAX_TIER_B_TIMEOUT_MS: Final[int] = MAX_TIMEOUT_MS  # 3,000 ms
DEFAULT_MAX_CONCURRENCY: Final[int] = 8
DEFAULT_READ_TIMEOUT_S: Final[float] = 5.0
HEADER_STRUCT: Final[struct.Struct] = struct.Struct(">I")
SOCKET_FILE_MODE: Final[int] = 0o600
SOCKET_DIR_MODE: Final[int] = 0o700

SCRUBBED_SUBPROCESS_ENV: Final[dict[str, str]] = {
    "PATH": "/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
}

WORKER_ENV_ALLOWLIST: Final[frozenset[str]] = frozenset(
    {
        "PATH",
        "LANG",
        "LC_ALL",
        "TZ",
        "PYTHONPATH",
        "VIRTUAL_ENV",
        "PYTEST_CURRENT_TEST",
        SANDBOX_SOCK_ENV_VAR,
        SANDBOX_TCP_ADDR_ENV_VAR,
    }
)


def resolve_sandbox_socket_path(override: str | Path | None = None) -> Path:
    """Resolve dedicated sandbox IPC socket path (never sharing root /run/kanban)."""
    if override is not None and str(override).strip():
        return Path(override)
    env_val = os.environ.get(SANDBOX_SOCK_ENV_VAR, "").strip()
    if env_val:
        return Path(env_val)
    return DEFAULT_SANDBOX_SOCK_PATH


def resolve_sandbox_tcp_addr(override: str | None = None) -> tuple[str, int] | None:
    """Resolve the optional TCP listener as a validated ``(host, port)`` or None.

    Precedence: explicit override, then ``KANBAN_SANDBOX_TCP_ADDR``. Blank means disabled
    (Unix socket only). Malformed values raise ``ValueError`` so the worker fails closed
    at startup instead of silently binding somewhere unintended.
    """
    raw = override if override is not None else os.environ.get(SANDBOX_TCP_ADDR_ENV_VAR, "")
    if not raw.strip():
        return None
    return parse_tcp_addr(raw.strip())


def zeroize_buffer(buf: bytearray | None) -> None:
    """Overwrite every byte of a mutable bytearray in place with NUL bytes."""
    if buf is None:
        return
    for idx in range(len(buf)):
        buf[idx] = 0


def build_scrubbed_subprocess_env() -> dict[str, str]:
    """Return a minimal, secret-free environment dictionary for Tier B subprocesses."""
    return dict(SCRUBBED_SUBPROCESS_ENV)


def scrub_process_environ(
    environ: MutableMapping[str, str] | None = None,
    *,
    allowlist: frozenset[str] = WORKER_ENV_ALLOWLIST,
) -> list[str]:
    """Remove all non-allowlisted environment variables in place and return removed keys."""
    target = os.environ if environ is None else environ
    removed = [key for key in list(target.keys()) if key not in allowlist]
    for key in removed:
        target.pop(key, None)
    return removed


class ScrubbingSubprocessLauncher:
    """SubprocessLauncher wrapper guaranteeing a scrubbed env on every Tier B launch."""

    def __init__(self, inner: SubprocessLauncher | None = None) -> None:
        """Wrap an underlying SubprocessLauncher with mandatory env scrubbing."""
        self._inner: SubprocessLauncher = inner or DefaultSubprocessLauncher()
        self.last_env: dict[str, str] | None = None

    def run_sync(
        self,
        argv: list[str],
        *,
        timeout_seconds: float = 1.0,
    ) -> tuple[int, bytes, bytes]:
        """Delegate synchronous probe commands to the wrapped launcher."""
        return self._inner.run_sync(argv, timeout_seconds=timeout_seconds)

    async def run_async(
        self,
        argv: list[str],
        *,
        stdin_bytes: bytes | None = None,
        timeout_seconds: float = 3.0,
        env: dict[str, str] | None = None,
    ) -> tuple[int, bytes, bytes]:
        """Execute subprocess with strictly scrubbed env (never inheriting os.environ)."""
        del env
        scrubbed = build_scrubbed_subprocess_env()
        self.last_env = dict(scrubbed)
        return await self._inner.run_async(
            argv,
            stdin_bytes=stdin_bytes,
            timeout_seconds=timeout_seconds,
            env=scrubbed,
        )


def _decode_b64_to_bytearray(value: object, field_name: str) -> bytearray:
    """Decode a base64 string into a mutable bytearray for deterministic zeroization."""
    if not isinstance(value, str):
        msg = f"Field '{field_name}' must be a base64-encoded string"
        raise TypeError(msg)
    try:
        decoded = base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        msg = f"Field '{field_name}' is not valid base64: {exc}"
        raise ValueError(msg) from exc
    return bytearray(decoded)


class SandboxWorker:
    """Bounded async Unix-socket IPC server dispatching Tier A Wasm and Tier B nsjail jobs."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        socket_path: Path | str | None = None,
        wasm_runner: TierAWasmRunner | None = None,
        nsjail_bin: Path = Path("/usr/bin/nsjail"),
        seccomp_policy: Path | None = Path("deploy/seccomp/sandbox-profile.json"),
        launcher: SubprocessLauncher | None = None,
        probe_result: SandboxProbeResult | None = None,
        runtime_base_dir: Path | None = None,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        read_timeout_s: float = DEFAULT_READ_TIMEOUT_S,
        scrub_os_environ_before_tier_b: bool = False,
        tcp_addr: str | None = None,
    ) -> None:
        """Initialize SandboxWorker with Tier A Wasm and Tier B nsjail runners."""
        self.socket_path = resolve_sandbox_socket_path(socket_path)
        self.tcp_addr: tuple[str, int] | None = resolve_sandbox_tcp_addr(tcp_addr)
        self._tcp_server: asyncio.AbstractServer | None = None
        self.wasm_runner = wasm_runner or TierAWasmRunner.get_instance()
        self.nsjail_bin = nsjail_bin
        self.seccomp_policy = seccomp_policy
        self.scrubbing_launcher = ScrubbingSubprocessLauncher(launcher)
        self._probe_result = probe_result
        self.runtime_base_dir = runtime_base_dir
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self.read_timeout_s = read_timeout_s
        self.scrub_os_environ_before_tier_b = scrub_os_environ_before_tier_b
        self._in_flight: set[asyncio.Task[None]] = set()
        self._server: asyncio.AbstractServer | None = None
        self._handled_requests: int = 0

    def probe_tier_b(self) -> SandboxProbeResult:
        """Return injected or live CLONE_NEWUSER probe result for Tier B nsjail."""
        if self._probe_result is not None:
            return self._probe_result
        self._probe_result = probe_nsjail_userns(
            nsjail_bin=self.nsjail_bin,
            runner=self.scrubbing_launcher,
        )
        return self._probe_result

    def _build_tier_b_runner(self, probe: SandboxProbeResult) -> TierBNsjailRunner:
        return TierBNsjailRunner(
            nsjail_bin=self.nsjail_bin,
            seccomp_policy=self.seccomp_policy,
            runtime_base_dir=self.runtime_base_dir or self.socket_path.parent,
            launcher=self.scrubbing_launcher,
            probe_result=probe,
        )

    def _healthcheck_payload(self) -> dict[str, Any]:
        tier_a = self.wasm_runner.get_diagnostics_snapshot()
        tier_b_probe = self.probe_tier_b()
        return {
            "ok": bool(tier_a.get("available", False)),
            "status": "ok" if tier_a.get("available", False) else "degraded",
            "tier_a_available": bool(tier_a.get("available", False)),
            "tier_b_available": bool(tier_b_probe.available),
            "tier_b_reason": tier_b_probe.message,
            "socket_path": str(self.socket_path),
            "tcp_listening": self._tcp_server is not None,
            "handled_requests": self._handled_requests,
        }

    async def _execute_tier_a(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute a Tier A WebAssembly job under strict fuel, memory, and timeout caps."""
        wasm_buf: bytearray | None = None
        input_buf: bytearray | None = None
        try:
            wasm_buf = _decode_b64_to_bytearray(payload.get("wasm_b64"), "wasm_b64")
            raw_input = payload.get("input_b64", "")
            input_buf = (
                _decode_b64_to_bytearray(raw_input, "input_b64") if raw_input else bytearray()
            )
            if len(input_buf) > MAX_REQUEST_PAYLOAD_BYTES:
                return {
                    "ok": False,
                    "tier": "tier_a",
                    "error_code": "PAYLOAD_TOO_LARGE",
                    "detail": (
                        f"Input payload ({len(input_buf)} bytes) exceeds "
                        f"{MAX_REQUEST_PAYLOAD_BYTES} bytes"
                    ),
                }

            raw_limits = payload.get("limits")
            if raw_limits is None:
                limits = WasmRunLimits(
                    max_fuel=MAX_TIER_A_FUEL,
                    max_memory_bytes=MAX_TIER_A_MEMORY_BYTES,
                    timeout_ms=MAX_TIER_A_TIMEOUT_MS,
                )
            elif isinstance(raw_limits, dict):
                limits = WasmRunLimits(
                    max_fuel=int(raw_limits.get("max_fuel", MAX_TIER_A_FUEL)),
                    max_memory_bytes=int(
                        raw_limits.get("max_memory_bytes", MAX_TIER_A_MEMORY_BYTES)
                    ),
                    timeout_ms=int(raw_limits.get("timeout_ms", MAX_TIER_A_TIMEOUT_MS)),
                )
            else:
                msg = "Field 'limits' must be a JSON object"
                raise ValueError(msg)  # noqa: TRY301

            result = await self.wasm_runner.run(wasm_buf, bytes(input_buf), limits=limits)
            if len(result.output_bytes) > MAX_RESPONSE_STDOUT_BYTES:
                return {
                    "ok": False,
                    "tier": "tier_a",
                    "error_code": "SCRIPT_OUTPUT_TOO_LARGE",
                    "detail": f"Script output exceeds {MAX_RESPONSE_STDOUT_BYTES} bytes",
                }
            return {
                "ok": True,
                "tier": "tier_a",
                "stdout_b64": base64.b64encode(result.output_bytes).decode("ascii"),
                "fuel_consumed": result.fuel_consumed,
                "duration_ms": result.duration_ms,
            }
        except WasmRunError as exc:
            return {
                "ok": False,
                "tier": "tier_a",
                "error_code": exc.code,
                "detail": exc.message,
            }
        except (TypeError, ValueError) as exc:
            err_code = "INVALID_LIMITS" if "must be between" in str(exc) else "INVALID_REQUEST"
            return {
                "ok": False,
                "tier": "tier_a",
                "error_code": err_code,
                "detail": str(exc),
            }
        finally:
            zeroize_buffer(wasm_buf)
            zeroize_buffer(input_buf)

    async def _execute_tier_b(self, payload: dict[str, Any]) -> dict[str, Any]:  # noqa: PLR0911
        """Execute a Tier B nsjail job with scrubbed env and fail-closed probe check."""
        input_buf: bytearray | None = None
        try:
            probe = self.probe_tier_b()
            if not probe.available:
                return {
                    "ok": False,
                    "tier": "tier_b",
                    "error_code": "SANDBOX_UNAVAILABLE",
                    "detail": probe.message or "Tier B nsjail userns probe failed",
                }

            script_source = payload.get("script_source")
            if not isinstance(script_source, str) or not script_source.strip():
                return {
                    "ok": False,
                    "tier": "tier_b",
                    "error_code": "INVALID_REQUEST",
                    "detail": "Field 'script_source' must be a non-empty string",
                }

            raw_input = payload.get("input_b64", "")
            input_buf = (
                _decode_b64_to_bytearray(raw_input, "input_b64") if raw_input else bytearray()
            )
            if len(input_buf) > MAX_REQUEST_PAYLOAD_BYTES:
                return {
                    "ok": False,
                    "tier": "tier_b",
                    "error_code": "PAYLOAD_TOO_LARGE",
                    "detail": (
                        f"Input payload ({len(input_buf)} bytes) exceeds "
                        f"{MAX_REQUEST_PAYLOAD_BYTES} bytes"
                    ),
                }

            raw_timeout = payload.get("timeout_ms", MAX_TIER_B_TIMEOUT_MS)
            timeout_ms = int(raw_timeout)
            if timeout_ms <= 0 or timeout_ms > MAX_TIER_B_TIMEOUT_MS:
                return {
                    "ok": False,
                    "tier": "tier_b",
                    "error_code": "INVALID_LIMITS",
                    "detail": f"timeout_ms must be between 1 and {MAX_TIER_B_TIMEOUT_MS}",
                }

            if self.scrub_os_environ_before_tier_b:
                scrub_process_environ()

            runner = self._build_tier_b_runner(probe)
            res = await runner.execute(
                script_source=script_source,
                input_json=bytes(input_buf),
                timeout_ms=timeout_ms,
            )
            if res.error_code is not None:
                return {
                    "ok": False,
                    "tier": "tier_b",
                    "error_code": res.error_code,
                    "detail": res.stderr.decode("utf-8", errors="replace").strip()
                    or res.error_code,
                    "returncode": res.returncode,
                }
            if len(res.stdout) > MAX_RESPONSE_STDOUT_BYTES:
                return {
                    "ok": False,
                    "tier": "tier_b",
                    "error_code": "SCRIPT_OUTPUT_TOO_LARGE",
                    "detail": f"Script stdout exceeds {MAX_RESPONSE_STDOUT_BYTES} bytes",
                }
            return {
                "ok": True,
                "tier": "tier_b",
                "stdout_b64": base64.b64encode(res.stdout).decode("ascii"),
                "returncode": res.returncode,
            }
        except SandboxUnavailableError as exc:
            return {
                "ok": False,
                "tier": "tier_b",
                "error_code": "SANDBOX_UNAVAILABLE",
                "detail": exc.detail,
            }
        except (TypeError, ValueError) as exc:
            return {
                "ok": False,
                "tier": "tier_b",
                "error_code": "INVALID_REQUEST",
                "detail": str(exc),
            }
        finally:
            zeroize_buffer(input_buf)

    async def dispatch_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a decoded IPC request object to healthcheck, Tier A, or Tier B."""
        op = payload.get("op")
        if op == "healthcheck":
            return self._healthcheck_payload()
        if op != "execute":
            return {
                "ok": False,
                "error_code": "UNSUPPORTED_OP",
                "detail": f"Unsupported operation: {op!r}",
            }

        tier = payload.get("tier")
        if tier == "tier_a":
            return await self._execute_tier_a(payload)
        if tier == "tier_b":
            return await self._execute_tier_b(payload)
        return {
            "ok": False,
            "error_code": "UNSUPPORTED_TIER",
            "detail": f"Unsupported execution tier: {tier!r}",
        }

    async def _write_response(self, writer: asyncio.StreamWriter, response: dict[str, Any]) -> None:
        encoded = json.dumps(response, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_RESPONSE_FRAME_BYTES:
            encoded = json.dumps(
                {
                    "ok": False,
                    "error_code": "RESPONSE_TOO_LARGE",
                    "detail": f"Response frame exceeds {MAX_RESPONSE_FRAME_BYTES} bytes",
                },
                separators=(",", ":"),
            ).encode("utf-8")
        writer.write(HEADER_STRUCT.pack(len(encoded)) + encoded)
        await writer.drain()

    async def _handle_connection(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        once_event: asyncio.Event | None = None,
    ) -> None:
        """Handle one length-prefixed IPC request with strict size bounds and zeroization."""
        frame_buf: bytearray | None = None
        async with self._semaphore:
            try:
                header_bytes = await asyncio.wait_for(
                    reader.readexactly(HEADER_STRUCT.size),
                    timeout=self.read_timeout_s,
                )
                (frame_len,) = HEADER_STRUCT.unpack(header_bytes)
                if frame_len == 0:
                    await self._write_response(
                        writer,
                        {
                            "ok": False,
                            "error_code": "INVALID_REQUEST",
                            "detail": "Request payload must not be empty",
                        },
                    )
                    return
                if frame_len > MAX_REQUEST_PAYLOAD_BYTES:
                    await self._write_response(
                        writer,
                        {
                            "ok": False,
                            "error_code": "PAYLOAD_TOO_LARGE",
                            "detail": (
                                f"Request payload ({frame_len} bytes) exceeds "
                                f"maximum {MAX_REQUEST_PAYLOAD_BYTES} bytes"
                            ),
                        },
                    )
                    return

                raw_bytes = await asyncio.wait_for(
                    reader.readexactly(frame_len),
                    timeout=self.read_timeout_s,
                )
                frame_buf = bytearray(raw_bytes)
                try:
                    decoded_obj = json.loads(frame_buf.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    await self._write_response(
                        writer,
                        {
                            "ok": False,
                            "error_code": "INVALID_REQUEST",
                            "detail": f"Malformed JSON payload: {exc}",
                        },
                    )
                    return

                if not isinstance(decoded_obj, dict):
                    await self._write_response(
                        writer,
                        {
                            "ok": False,
                            "error_code": "INVALID_REQUEST",
                            "detail": "JSON request root must be an object",
                        },
                    )
                    return

                response = await self.dispatch_payload(decoded_obj)
                self._handled_requests += 1
                await self._write_response(writer, response)
            except (asyncio.IncompleteReadError, TimeoutError, ConnectionError, OSError):
                return
            finally:
                zeroize_buffer(frame_buf)
                writer.close()
                with contextlib.suppress(OSError):
                    await writer.wait_closed()
                if once_event is not None:
                    once_event.set()

    def _prepare_socket_path(self) -> None:
        parent = self.socket_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            parent.chmod(SOCKET_DIR_MODE)
        if self.socket_path.exists() or self.socket_path.is_symlink():
            self.socket_path.unlink()

    def _cleanup_socket_path(self) -> None:
        with contextlib.suppress(OSError):
            if self.socket_path.exists() or self.socket_path.is_symlink():
                self.socket_path.unlink()

    async def serve(
        self,
        stop_event: asyncio.Event | None = None,
        *,
        once: bool = False,
        ready_event: asyncio.Event | None = None,
    ) -> None:
        """Start Unix (and optional TCP) listeners, serve until stop_event or --once, drain."""
        effective_stop = stop_event or asyncio.Event()
        once_event = effective_stop if once else None
        self._prepare_socket_path()

        def _client_connected(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            task = asyncio.create_task(
                self._handle_connection(reader, writer, once_event=once_event)
            )
            self._in_flight.add(task)
            task.add_done_callback(self._in_flight.discard)

        server = await asyncio.start_unix_server(_client_connected, path=str(self.socket_path))
        self._server = server
        with contextlib.suppress(OSError):
            self.socket_path.chmod(SOCKET_FILE_MODE)
        if self.tcp_addr is not None:
            try:
                self._tcp_server = await asyncio.start_server(
                    _client_connected, host=self.tcp_addr[0], port=self.tcp_addr[1]
                )
            except BaseException:
                server.close()
                await server.wait_closed()
                self._server = None
                self._cleanup_socket_path()
                raise
        if ready_event is not None:
            ready_event.set()

        try:
            await effective_stop.wait()
        finally:
            server.close()
            if self._tcp_server is not None:
                self._tcp_server.close()
            if self._in_flight:
                await asyncio.gather(*list(self._in_flight), return_exceptions=True)
            await server.wait_closed()
            if self._tcp_server is not None:
                await self._tcp_server.wait_closed()
                self._tcp_server = None
            self._server = None
            self._cleanup_socket_path()


async def send_sandbox_request(
    socket_path: Path | str,
    payload: dict[str, Any],
    *,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Send one length-prefixed JSON request to a running SandboxWorker socket."""
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return await send_raw_sandbox_frame(socket_path, encoded, timeout_s=timeout_s)


async def send_raw_sandbox_frame(
    socket_path: Path | str,
    frame_bytes: bytes,
    *,
    declared_length: int | None = None,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Send a raw length-prefixed frame to a SandboxWorker Unix socket and decode reply."""
    reader, writer = await asyncio.wait_for(
        asyncio.open_unix_connection(str(socket_path)),
        timeout=timeout_s,
    )
    try:
        length = len(frame_bytes) if declared_length is None else declared_length
        writer.write(HEADER_STRUCT.pack(length) + frame_bytes)
        await asyncio.wait_for(writer.drain(), timeout=timeout_s)
        hdr = await asyncio.wait_for(reader.readexactly(HEADER_STRUCT.size), timeout=timeout_s)
        (resp_len,) = HEADER_STRUCT.unpack(hdr)
        body = await asyncio.wait_for(reader.readexactly(resp_len), timeout=timeout_s)
        parsed = json.loads(body.decode("utf-8"))
        if not isinstance(parsed, dict):
            msg = "Sandbox worker returned non-object JSON response"
            raise TypeError(msg)
        return parsed
    finally:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()


async def run_healthcheck(
    socket_path: Path | str | None = None,
    *,
    require_socket: bool = False,
    nsjail_bin: Path = Path("/usr/bin/nsjail"),
    timeout_s: float = 2.0,
) -> tuple[int, dict[str, Any]]:
    """Probe a live sandbox worker socket if present, or perform a Tier A/B engine self-check."""
    resolved = resolve_sandbox_socket_path(socket_path)
    if resolved.exists():
        try:
            reply = await send_sandbox_request(
                resolved,
                {"op": "healthcheck"},
                timeout_s=timeout_s,
            )
            reply["mode"] = "live_socket"
            reply["socket_listening"] = True
            return (0 if reply.get("ok") else 1), reply
        except (OSError, TimeoutError, asyncio.IncompleteReadError, ValueError) as exc:
            return 1, {
                "ok": False,
                "status": "unhealthy",
                "mode": "live_socket",
                "socket_path": str(resolved),
                "socket_listening": False,
                "detail": str(exc),
            }

    if require_socket:
        return 1, {
            "ok": False,
            "status": "unhealthy",
            "mode": "live_socket",
            "socket_path": str(resolved),
            "socket_listening": False,
            "detail": f"Sandbox socket not listening at {resolved}",
        }

    # Standalone engine self-check when daemon is not running
    wasm_diag = TierAWasmRunner.get_instance().get_diagnostics_snapshot()
    tier_b_probe = probe_nsjail_userns(nsjail_bin=nsjail_bin)
    ok = bool(wasm_diag.get("available", False))
    payload: dict[str, Any] = {
        "ok": ok,
        "status": "ok" if ok else "unhealthy",
        "mode": "self_check",
        "tier_a_available": ok,
        "tier_b_available": bool(tier_b_probe.available),
        "tier_b_reason": tier_b_probe.message,
        "socket_path": str(resolved),
        "socket_listening": False,
    }
    return (0 if ok else 1), payload


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m kanban.sandbox.worker",
        description="Isolated Tier A/B sandbox IPC worker (UID 10001:10001).",
    )
    parser.add_argument(
        "mode",
        nargs="?",
        choices=("run", "healthcheck"),
        default="run",
        help="Worker execution mode (default: run).",
    )
    parser.add_argument(
        "--socket",
        type=str,
        default=None,
        help=(
            f"Unix domain socket path (default: ${SANDBOX_SOCK_ENV_VAR} "
            f"or {DEFAULT_SANDBOX_SOCK_PATH})."
        ),
    )
    parser.add_argument(
        "--tcp-addr",
        type=str,
        default=None,
        help=(
            "Optional TCP listener host:port (or [ipv6]:port), in addition to the Unix "
            f"socket (default: ${SANDBOX_TCP_ADDR_ENV_VAR}; disabled when unset). "
            "Bind 0.0.0.0 only inside an internal sandbox network, and only explicitly."
        ),
    )
    parser.add_argument(
        "--once",
        action="store_true",
        default=False,
        help="Handle a single IPC connection and exit cleanly.",
    )
    parser.add_argument(
        "--healthcheck",
        action="store_true",
        default=False,
        help="Run sandbox worker healthcheck and exit 0 when healthy.",
    )
    parser.add_argument(
        "--require-socket",
        action="store_true",
        default=False,
        help="Require a live listening Unix socket during --healthcheck.",
    )
    parser.add_argument(
        "--max-concurrency",
        type=int,
        default=DEFAULT_MAX_CONCURRENCY,
        help="Maximum concurrent sandbox executions.",
    )
    parser.add_argument(
        "--nsjail-bin",
        type=str,
        default="/usr/bin/nsjail",
        choices=tuple(_ALLOWED_NSJAIL_BINS),
        help="Path to nsjail binary for Tier B execution.",
    )
    return parser


async def _async_main(argv: Sequence[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    safe_nsjail_bin = _ALLOWED_NSJAIL_BINS[args.nsjail_bin]

    if args.healthcheck or args.mode == "healthcheck":
        code, payload = await run_healthcheck(
            socket_path=args.socket,
            require_socket=args.require_socket,
            nsjail_bin=safe_nsjail_bin,
        )
        stream = sys.stdout if code == 0 else sys.stderr
        stream.write(json.dumps(payload, sort_keys=True) + "\n")
        return code

    # Scrub parent process environment before entering the sandbox execution loop
    scrub_process_environ()

    try:
        worker = SandboxWorker(
            socket_path=args.socket,
            nsjail_bin=safe_nsjail_bin,
            max_concurrency=args.max_concurrency,
            scrub_os_environ_before_tier_b=True,
            tcp_addr=args.tcp_addr,
        )
    except ValueError as exc:
        sys.stderr.write(f"Invalid sandbox TCP address: {exc}\n")
        return 2
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, stop_event.set)

    with contextlib.suppress(asyncio.CancelledError, KeyboardInterrupt):
        await worker.serve(stop_event=stop_event, once=args.once)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run sandbox worker CLI synchronously."""
    return asyncio.run(_async_main(argv))


if __name__ == "__main__":
    sys.exit(main())
