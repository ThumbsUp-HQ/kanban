# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and security isolation tests for kanban.sandbox.worker (KAN-611)."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import signal
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from kanban.sandbox.probe import SandboxProbeResult, SandboxUnavailableError
from kanban.sandbox.wasm_runner import TierAWasmRunner, WasmRunResult
from kanban.sandbox.worker import (
    DEFAULT_SANDBOX_SOCK_PATH,
    MAX_REQUEST_PAYLOAD_BYTES,
    MAX_RESPONSE_STDOUT_BYTES,
    SANDBOX_SOCK_ENV_VAR,
    SCRUBBED_SUBPROCESS_ENV,
    SandboxWorker,
    ScrubbingSubprocessLauncher,
    _async_main,
    build_scrubbed_subprocess_env,
    main,
    resolve_sandbox_socket_path,
    run_healthcheck,
    scrub_process_environ,
    send_raw_sandbox_frame,
    send_sandbox_request,
    zeroize_buffer,
)

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "wasm"


def _read_wasm_fixture(name: str) -> bytes:
    path = FIXTURES_DIR / name
    assert path.is_file(), f"Missing Wasm fixture {path}"
    return path.read_bytes()


class _FakeSubprocessLauncher:
    """Deterministic fake SubprocessLauncher capturing env and returning scripted output."""

    def __init__(
        self,
        *,
        stdout: bytes = b'{"result":"ok"}',
        stderr: bytes = b"",
        returncode: int = 0,
        raise_exc: Exception | None = None,
    ) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.raise_exc = raise_exc
        self.calls: list[dict[str, Any]] = []

    def run_sync(
        self,
        argv: list[str],
        *,
        timeout_seconds: float = 1.0,
    ) -> tuple[int, bytes, bytes]:
        self.calls.append({"mode": "sync", "argv": argv, "timeout": timeout_seconds})
        return 0, b"", b""

    async def run_async(
        self,
        argv: list[str],
        *,
        stdin_bytes: bytes | None = None,
        timeout_seconds: float = 3.0,
        env: dict[str, str] | None = None,
    ) -> tuple[int, bytes, bytes]:
        self.calls.append(
            {
                "mode": "async",
                "argv": list(argv),
                "stdin_bytes": stdin_bytes,
                "timeout": timeout_seconds,
                "env": None if env is None else dict(env),
            }
        )
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.returncode, self.stdout, self.stderr


def test_resolve_socket_path_and_buffer_zeroization(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify socket path precedence and in-place bytearray zeroization."""
    monkeypatch.delenv(SANDBOX_SOCK_ENV_VAR, raising=False)
    assert resolve_sandbox_socket_path() == DEFAULT_SANDBOX_SOCK_PATH

    env_sock = tmp_path / "env.sock"
    monkeypatch.setenv(SANDBOX_SOCK_ENV_VAR, str(env_sock))
    assert resolve_sandbox_socket_path() == env_sock

    override_sock = tmp_path / "override.sock"
    assert resolve_sandbox_socket_path(override_sock) == override_sock

    buf = bytearray(b"sensitive-payload-secret-12345")
    zeroize_buffer(buf)
    assert buf == bytearray(len(buf))
    zeroize_buffer(None)  # No-op safety


def test_scrub_process_environ_and_subprocess_env() -> None:
    """Verify non-allowlisted secrets are scrubbed from process and subprocess envs."""
    env_dict: dict[str, str] = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "KANBAN_SANDBOX_SOCK": "/run/kanban/sandbox/worker.sock",
        "KANBAN_MASTER_KEK": "top-secret-kek",
        "POSTGRES_PASSWORD": "db-password-secret",
        "AWS_SECRET_ACCESS_KEY": "aws-secret",
    }
    removed = scrub_process_environ(env_dict)
    assert set(removed) == {"KANBAN_MASTER_KEK", "POSTGRES_PASSWORD", "AWS_SECRET_ACCESS_KEY"}
    assert "KANBAN_MASTER_KEK" not in env_dict
    assert "POSTGRES_PASSWORD" not in env_dict
    assert env_dict["PATH"] == "/usr/bin:/bin"
    assert env_dict["KANBAN_SANDBOX_SOCK"] == "/run/kanban/sandbox/worker.sock"

    sub_env = build_scrubbed_subprocess_env()
    assert sub_env == SCRUBBED_SUBPROCESS_ENV
    assert "KANBAN_MASTER_KEK" not in sub_env


@pytest.mark.asyncio
async def test_tier_a_wasm_positive_execution_over_unix_socket(tmp_path: Path) -> None:
    """Positive: Tier A echo_cvss.wasm executes over dedicated Unix socket with mode 0600."""
    sock_dir = tmp_path / "sandbox"
    sock_path = sock_dir / "worker.sock"
    worker = SandboxWorker(
        socket_path=sock_path,
        probe_result=SandboxProbeResult(available=False, message="no nsjail in unit test"),
    )
    stop_event = asyncio.Event()
    ready_event = asyncio.Event()
    server_task = asyncio.create_task(worker.serve(stop_event=stop_event, ready_event=ready_event))
    await asyncio.wait_for(ready_event.wait(), timeout=2.0)

    try:
        assert stat.S_IMODE(sock_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(sock_dir.stat().st_mode) == 0o700

        wasm_b64 = base64.b64encode(_read_wasm_fixture("echo_cvss.wasm")).decode("ascii")
        input_b64 = base64.b64encode(
            json.dumps({"issue": {"score": 8.8, "label": "8.8 High"}}).encode("utf-8")
        ).decode("ascii")

        reply = await send_sandbox_request(
            sock_path,
            {
                "op": "execute",
                "tier": "tier_a",
                "wasm_b64": wasm_b64,
                "input_b64": input_b64,
                "limits": {
                    "max_fuel": 50_000_000,
                    "max_memory_bytes": 33_554_432,
                    "timeout_ms": 500,
                },
            },
        )
        assert reply["ok"] is True
        assert reply["tier"] == "tier_a"
        assert reply["fuel_consumed"] > 0
        assert reply["duration_ms"] < 500.0
        decoded = json.loads(base64.b64decode(reply["stdout_b64"]).decode("utf-8"))
        assert decoded == {"level": "high", "score": 8.8, "label": "8.8 High"}

        # Live healthcheck over socket
        hc_code, hc_payload = await run_healthcheck(sock_path, require_socket=True)
        assert hc_code == 0
        assert hc_payload["ok"] is True
        assert hc_payload["mode"] == "live_socket"
        assert hc_payload["socket_listening"] is True
        assert hc_payload["tier_a_available"] is True
        assert hc_payload["tier_b_available"] is False
    finally:
        stop_event.set()
        await asyncio.wait_for(server_task, timeout=2.0)
        assert not sock_path.exists()


@pytest.mark.asyncio
async def test_tier_a_runaway_wasm_forbidden_import_and_limits_rejected(tmp_path: Path) -> None:
    """Security: Runaway Wasm trapped <=500ms, forbidden imports and invalid limits rejected."""
    sock_path = tmp_path / "sandbox" / "worker.sock"
    worker = SandboxWorker(
        socket_path=sock_path,
        probe_result=SandboxProbeResult(available=False, message="disabled"),
    )
    stop_event = asyncio.Event()
    ready_event = asyncio.Event()
    server_task = asyncio.create_task(worker.serve(stop_event=stop_event, ready_event=ready_event))
    await asyncio.wait_for(ready_event.wait(), timeout=2.0)

    try:
        # 1. Runaway infinite_loop.wasm trapped within <= 500ms (epoch timeout)
        loop_b64 = base64.b64encode(_read_wasm_fixture("infinite_loop.wasm")).decode("ascii")
        t0 = time.perf_counter()
        timeout_reply = await send_sandbox_request(
            sock_path,
            {
                "op": "execute",
                "tier": "tier_a",
                "wasm_b64": loop_b64,
                "input_b64": base64.b64encode(b"{}").decode("ascii"),
                "limits": {
                    "max_fuel": 50_000_000,
                    "max_memory_bytes": 33_554_432,
                    "timeout_ms": 50,
                },
            },
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert timeout_reply["ok"] is False
        assert timeout_reply["error_code"] in ("SCRIPT_TIMEOUT", "SCRIPT_FUEL_EXHAUSTED")
        assert elapsed_ms < 500.0

        # 2. Fuel exhaustion
        fuel_reply = await send_sandbox_request(
            sock_path,
            {
                "op": "execute",
                "tier": "tier_a",
                "wasm_b64": loop_b64,
                "limits": {"max_fuel": 50_000, "max_memory_bytes": 33_554_432, "timeout_ms": 500},
            },
        )
        assert fuel_reply["ok"] is False
        assert fuel_reply["error_code"] == "SCRIPT_FUEL_EXHAUSTED"

        # 3. Forbidden WASI import
        wasi_b64 = base64.b64encode(_read_wasm_fixture("wasi_fs_import.wasm")).decode("ascii")
        wasi_reply = await send_sandbox_request(
            sock_path,
            {"op": "execute", "tier": "tier_a", "wasm_b64": wasi_b64},
        )
        assert wasi_reply["ok"] is False
        assert wasi_reply["error_code"] == "WASM_FORBIDDEN_IMPORT"

        # 4. Limits exceeding 50M fuel / 32 MiB memory / 500ms timeout
        echo_b64 = base64.b64encode(_read_wasm_fixture("echo_cvss.wasm")).decode("ascii")
        for bad_limits in (
            {"max_fuel": 50_000_001},
            {"max_memory_bytes": 33_554_433},
            {"timeout_ms": 501},
        ):
            lim_reply = await send_sandbox_request(
                sock_path,
                {
                    "op": "execute",
                    "tier": "tier_a",
                    "wasm_b64": echo_b64,
                    "limits": bad_limits,
                },
            )
            assert lim_reply["ok"] is False
            assert lim_reply["error_code"] == "INVALID_LIMITS"

        # 5. Non-dict limits and invalid base64
        bad_lim_type = await send_sandbox_request(
            sock_path,
            {"op": "execute", "tier": "tier_a", "wasm_b64": echo_b64, "limits": "bad"},
        )
        assert bad_lim_type["error_code"] == "INVALID_REQUEST"

        bad_b64 = await send_sandbox_request(
            sock_path,
            {"op": "execute", "tier": "tier_a", "wasm_b64": "!!!not-base64!!!"},
        )
        assert bad_b64["error_code"] == "INVALID_REQUEST"

        non_str_b64 = await send_sandbox_request(
            sock_path,
            {"op": "execute", "tier": "tier_a", "wasm_b64": 12345},
        )
        assert non_str_b64["error_code"] == "INVALID_REQUEST"

        # 6. Oversized Tier A stdout (> 65,536 bytes) rejected
        with patch.object(
            worker.wasm_runner,
            "run",
            return_value=WasmRunResult(
                output_bytes=b"x" * (MAX_RESPONSE_STDOUT_BYTES + 1),
                fuel_consumed=10,
                duration_ms=1.0,
            ),
        ):
            big_out = await send_sandbox_request(
                sock_path,
                {"op": "execute", "tier": "tier_a", "wasm_b64": echo_b64},
            )
            assert big_out["ok"] is False
            assert big_out["error_code"] == "SCRIPT_OUTPUT_TOO_LARGE"
    finally:
        stop_event.set()
        await asyncio.wait_for(server_task, timeout=2.0)


@pytest.mark.asyncio
async def test_oversized_payload_and_malformed_frames_rejected(tmp_path: Path) -> None:
    """Security: Frames > 262,144 bytes, empty frames, bad JSON, bad op/tier are rejected."""
    sock_path = tmp_path / "sandbox" / "worker.sock"
    worker = SandboxWorker(
        socket_path=sock_path,
        probe_result=SandboxProbeResult(available=False, message="disabled"),
    )
    stop_event = asyncio.Event()
    ready_event = asyncio.Event()
    server_task = asyncio.create_task(worker.serve(stop_event=stop_event, ready_event=ready_event))
    await asyncio.wait_for(ready_event.wait(), timeout=2.0)

    try:
        # 1. Declared length > 262,144 bytes rejected immediately before reading body
        oversized = await send_raw_sandbox_frame(
            sock_path,
            b"",
            declared_length=MAX_REQUEST_PAYLOAD_BYTES + 1,
        )
        assert oversized["ok"] is False
        assert oversized["error_code"] == "PAYLOAD_TOO_LARGE"

        # 2. Zero-length frame rejected
        empty = await send_raw_sandbox_frame(sock_path, b"", declared_length=0)
        assert empty["ok"] is False
        assert empty["error_code"] == "INVALID_REQUEST"

        # 3. Malformed JSON rejected
        bad_json = await send_raw_sandbox_frame(sock_path, b"{not-json")
        assert bad_json["ok"] is False
        assert bad_json["error_code"] == "INVALID_REQUEST"

        # 4. Non-object JSON rejected
        list_json = await send_raw_sandbox_frame(sock_path, b"[1,2,3]")
        assert list_json["ok"] is False
        assert list_json["error_code"] == "INVALID_REQUEST"

        # 5. Unsupported op & unsupported tier
        bad_op = await send_sandbox_request(sock_path, {"op": "exec_shell"})
        assert bad_op["error_code"] == "UNSUPPORTED_OP"

        bad_tier = await send_sandbox_request(sock_path, {"op": "execute", "tier": "tier_c"})
        assert bad_tier["error_code"] == "UNSUPPORTED_TIER"

        # 6. Oversized decoded input_b64 in Tier A and Tier B direct dispatch
        huge_b64 = base64.b64encode(b"A" * (MAX_REQUEST_PAYLOAD_BYTES + 1)).decode("ascii")
        echo_b64 = base64.b64encode(_read_wasm_fixture("echo_cvss.wasm")).decode("ascii")
        res_a = await worker.dispatch_payload(
            {"op": "execute", "tier": "tier_a", "wasm_b64": echo_b64, "input_b64": huge_b64}
        )
        assert res_a["error_code"] == "PAYLOAD_TOO_LARGE"

        worker_b = SandboxWorker(
            socket_path=sock_path,
            launcher=_FakeSubprocessLauncher(),
            probe_result=SandboxProbeResult(available=True),
        )
        res_b = await worker_b.dispatch_payload(
            {
                "op": "execute",
                "tier": "tier_b",
                "script_source": "print(1)",
                "input_b64": huge_b64,
            }
        )
        assert res_b["error_code"] == "PAYLOAD_TOO_LARGE"
    finally:
        stop_event.set()
        await asyncio.wait_for(server_task, timeout=2.0)


@pytest.mark.asyncio
async def test_tier_b_env_scrubbing_and_fail_closed_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security: Tier B scrubs env before nsjail launch and fails closed when userns is false."""
    monkeypatch.setenv("SUPER_SECRET_KEK", "must-never-leak-to-nsjail")
    monkeypatch.setenv("POSTGRES_PASSWORD", "must-never-leak-db-pw")

    # 1. Fail closed when probe_nsjail_userns is False
    sock_fail = tmp_path / "fail" / "worker.sock"
    fake_launcher_fail = _FakeSubprocessLauncher()
    worker_fail = SandboxWorker(
        socket_path=sock_fail,
        launcher=fake_launcher_fail,
        probe_result=SandboxProbeResult(
            available=False,
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            message="CLONE_NEWUSER denied by kernel",
        ),
    )
    resp_unavail = await worker_fail.dispatch_payload(
        {
            "op": "execute",
            "tier": "tier_b",
            "script_source": "print('hello')",
            "input_b64": base64.b64encode(b"{}").decode("ascii"),
        }
    )
    assert resp_unavail["ok"] is False
    assert resp_unavail["error_code"] == "SANDBOX_UNAVAILABLE"
    assert fake_launcher_fail.calls == []

    # 2. Live Tier B execution scrubs os.environ before subprocess launch
    with tempfile.TemporaryDirectory(prefix="kb_") as short_dir_str:
        short_dir = Path(short_dir_str)
        sock_ok = short_dir / "worker.sock"
        fake_launcher_ok = _FakeSubprocessLauncher(stdout=b'{"computed":42}', returncode=0)
        worker_ok = SandboxWorker(
            socket_path=sock_ok,
            launcher=fake_launcher_ok,
            probe_result=SandboxProbeResult(available=True),
            runtime_base_dir=short_dir,
            scrub_os_environ_before_tier_b=True,
        )
        resp_ok = await worker_ok.dispatch_payload(
            {
                "op": "execute",
                "tier": "tier_b",
                "script_source": "print('{\"computed\":42}')",
                "input_b64": base64.b64encode(b'{"x":1}').decode("ascii"),
                "timeout_ms": 1500,
            }
        )
        assert resp_ok["ok"] is True
        assert resp_ok["tier"] == "tier_b"
        assert base64.b64decode(resp_ok["stdout_b64"]) == b'{"computed":42}'

        # Assert launcher received strictly scrubbed env (never env=None and never secrets)
        assert len(fake_launcher_ok.calls) == 1
        passed_env = fake_launcher_ok.calls[0]["env"]
        assert passed_env == SCRUBBED_SUBPROCESS_ENV
        assert "SUPER_SECRET_KEK" not in passed_env
        assert "POSTGRES_PASSWORD" not in passed_env
        assert "SUPER_SECRET_KEK" not in os.environ
        assert "POSTGRES_PASSWORD" not in os.environ

        # 3. Tier B deterministic errors: empty script, bad timeout, big stdout, error exit
        empty_script = await worker_ok.dispatch_payload(
            {"op": "execute", "tier": "tier_b", "script_source": "   "}
        )
        assert empty_script["error_code"] == "INVALID_REQUEST"

        bad_timeout = await worker_ok.dispatch_payload(
            {"op": "execute", "tier": "tier_b", "script_source": "print(1)", "timeout_ms": 9999}
        )
        assert bad_timeout["error_code"] == "INVALID_LIMITS"

        bad_b64_b = await worker_ok.dispatch_payload(
            {"op": "execute", "tier": "tier_b", "script_source": "print(1)", "input_b64": "!!!"}
        )
        assert bad_b64_b["error_code"] == "INVALID_REQUEST"

        big_stdout_launcher = _FakeSubprocessLauncher(stdout=b"Y" * (MAX_RESPONSE_STDOUT_BYTES + 5))
        worker_big = SandboxWorker(
            socket_path=sock_ok,
            launcher=big_stdout_launcher,
            probe_result=SandboxProbeResult(available=True),
            runtime_base_dir=short_dir,
        )
        big_resp = await worker_big.dispatch_payload(
            {"op": "execute", "tier": "tier_b", "script_source": "print('Y'*70000)"}
        )
        assert big_resp["ok"] is False
        assert big_resp["error_code"] == "SCRIPT_OUTPUT_TOO_LARGE"

        err_launcher = _FakeSubprocessLauncher(stdout=b"", stderr=b"boom", returncode=1)
        worker_err = SandboxWorker(
            socket_path=sock_ok,
            launcher=err_launcher,
            probe_result=SandboxProbeResult(available=True),
            runtime_base_dir=short_dir,
        )
        err_resp = await worker_err.dispatch_payload(
            {"op": "execute", "tier": "tier_b", "script_source": "raise SystemExit(1)"}
        )
        assert err_resp["ok"] is False
        assert err_resp["error_code"] == "SCRIPT_ERROR_EXIT_1"

        # 4. SandboxUnavailableError raised from runner is mapped to SANDBOX_UNAVAILABLE
        unavail_launcher = _FakeSubprocessLauncher(
            raise_exc=SandboxUnavailableError(detail="userns blocked")
        )
        worker_exc = SandboxWorker(
            socket_path=sock_ok,
            launcher=unavail_launcher,
            probe_result=SandboxProbeResult(available=True),
            runtime_base_dir=short_dir,
        )
        exc_resp = await worker_exc.dispatch_payload(
            {"op": "execute", "tier": "tier_b", "script_source": "print(1)"}
        )
        assert exc_resp["ok"] is False
        assert exc_resp["error_code"] == "SANDBOX_UNAVAILABLE"


@pytest.mark.asyncio
async def test_once_mode_healthcheck_and_sigterm_drain_exit_zero(tmp_path: Path) -> None:  # noqa: PLR0915
    """Boundary: --once serves 1 request; --healthcheck and SIGTERM drain exit 0."""
    # 1. --once mode
    once_sock = tmp_path / "once" / "worker.sock"
    worker_once = SandboxWorker(
        socket_path=once_sock,
        probe_result=SandboxProbeResult(available=False, message="disabled"),
    )
    ready_once = asyncio.Event()
    once_task = asyncio.create_task(worker_once.serve(once=True, ready_event=ready_once))
    await asyncio.wait_for(ready_once.wait(), timeout=2.0)
    reply = await send_sandbox_request(once_sock, {"op": "healthcheck"})
    assert reply["ok"] is True
    await asyncio.wait_for(once_task, timeout=2.0)
    assert not once_sock.exists()

    # 2. Standalone --healthcheck without socket exits 0 (self_check)
    code_self, payload_self = await run_healthcheck(tmp_path / "missing.sock")
    assert code_self == 0
    assert payload_self["mode"] == "self_check"
    assert payload_self["ok"] is True

    # 3. --require-socket without socket exits 1
    code_req, payload_req = await run_healthcheck(tmp_path / "missing.sock", require_socket=True)
    assert code_req == 1
    assert payload_req["ok"] is False

    # 4. Stale socket file exits 1
    stale_sock = tmp_path / "stale.sock"
    stale_sock.write_text("not-a-socket", encoding="utf-8")
    code_stale, payload_stale = await run_healthcheck(stale_sock)
    assert code_stale == 1
    assert payload_stale["ok"] is False

    # 5. CLI --healthcheck exit 0 via _async_main and _async_main run --once
    assert await _async_main(["--healthcheck", "--socket", str(tmp_path / "missing2.sock")]) == 0

    cli_once_sock = tmp_path / "cli_once" / "worker.sock"
    with patch("kanban.sandbox.worker.scrub_process_environ"):
        cli_task = asyncio.create_task(
            _async_main(["run", "--once", "--socket", str(cli_once_sock)])
        )
        for _ in range(100):
            if cli_once_sock.exists():
                break
            await asyncio.sleep(0.02)
        assert cli_once_sock.exists()
        cli_hc = await send_sandbox_request(cli_once_sock, {"op": "healthcheck"})
        assert cli_hc["ok"] is True
        assert await asyncio.wait_for(cli_task, timeout=2.0) == 0

    # 6. Subprocess SIGTERM drain exits cleanly with code 0 and removes socket
    sig_sock = tmp_path / "sigterm" / "worker.sock"
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "kanban.sandbox.worker",
        "run",
        "--socket",
        str(sig_sock),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        for _ in range(200):
            if sig_sock.exists():
                break
            await asyncio.sleep(0.025)
        assert sig_sock.exists(), "Sandbox worker subprocess failed to bind Unix socket"

        live_code, live_data = await run_healthcheck(sig_sock, require_socket=True)
        assert live_code == 0
        assert live_data["ok"] is True
        assert live_data["socket_listening"] is True

        proc.send_signal(signal.SIGTERM)
        exit_code = await asyncio.wait_for(proc.wait(), timeout=5.0)
        assert exit_code == 0
        assert not sig_sock.exists()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def test_sync_main_healthcheck_and_scrubbing_launcher_sync(tmp_path: Path) -> None:
    """Verify sync main() --healthcheck entrypoint and ScrubbingSubprocessLauncher.run_sync."""
    rc = main(["--healthcheck", "--socket", str(tmp_path / "absent.sock")])
    assert rc == 0

    fake = _FakeSubprocessLauncher()
    wrapper = ScrubbingSubprocessLauncher(fake)
    ret, out, err = wrapper.run_sync(["/bin/true"], timeout_seconds=0.5)
    assert (ret, out, err) == (0, b"", b"")
    assert len(fake.calls) == 1
    assert fake.calls[0]["mode"] == "sync"

    # Also verify live probe fallback when probe_result is not injected
    worker_live_probe = SandboxWorker(
        socket_path=tmp_path / "p.sock",
        wasm_runner=TierAWasmRunner.get_instance(),
        nsjail_bin=tmp_path / "missing_nsjail",
    )
    probe_res = worker_live_probe.probe_tier_b()
    assert probe_res.available is False
