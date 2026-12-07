# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and regression tests for SEC-RUNNR-001 (KAN-666).

Covers fail-closed Kafel seccomp policy enforcement, strict structured verdict
validation on non-zero exits, and pipe deadlock prevention in CliPipeHarness.
"""

from __future__ import annotations

import asyncio
import importlib.resources
import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agent.context.transition_context import RenderedContext, build_transition_context
from agent.gates.worker import GateWorker, HarnessRegistry
from agent.providers.base import CLIRunRequest, CLIRunResult
from agent.runners.cli_pipe import (
    DEFAULT_SECCOMP_POLICY_PATH,
    MAX_SECCOMP_POLICY_BYTES,
    MAX_STDERR_BYTES,
    MAX_STDOUT_BYTES,
    CliPipeHarness,
    CliRunnerExitError,
    CliStdoutTooLargeError,
    NsjailCLISubprocessRunner,
    _drain_remaining_stream,
    _feed_process_stdin,
    _read_stderr_drained,
    _read_stdout_bounded,
)
from agent.testing.fixtures import FixtureCLIRunner
from kanban.sandbox.probe import SandboxProbeResult, SandboxUnavailableError

FORBIDDEN_ESCAPE_SYSCALLS: tuple[str, ...] = (
    "ptrace",
    "mount",
    "umount2",
    "pivot_root",
    "chroot",
    "unshare",
    "setns",
    "clone3",
    "bpf",
    "perf_event_open",
    "userfaultfd",
    "io_uring_setup",
    "io_uring_enter",
    "keyctl",
    "add_key",
    "request_key",
    "kexec_load",
    "init_module",
    "finit_module",
    "acct",
    "swapon",
    "reboot",
    "syslog",
)


class _RecordingLauncher:
    """Faked SubprocessLauncher capturing nsjail argv and returning canned output."""

    def __init__(self, exit_code: int = 0, stdout: bytes = b"", stderr: bytes = b"") -> None:
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.calls: list[dict[str, Any]] = []

    def run_sync(
        self,
        argv: list[str],
        *,
        timeout_seconds: float = 1.0,
    ) -> tuple[int, bytes, bytes]:
        self.calls.append({"argv": argv, "timeout": timeout_seconds})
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
                "argv": list(argv),
                "stdin_bytes": stdin_bytes,
                "timeout": timeout_seconds,
                "env": dict(env) if env else {},
            }
        )
        return self.exit_code, self.stdout, self.stderr


class _MemoryCoordinator:
    """In-memory GateWorker coordinator recording decisions and failures."""

    def __init__(self) -> None:
        self.decisions: list[Any] = []
        self.failures: list[tuple[str, str, str]] = []

    async def record_decision(
        self, _execution_id: object, _hook_id: object, decision: object
    ) -> None:
        self.decisions.append(decision)

    async def record_failure(self, execution_id: object, hook_id: object, code: str) -> None:
        self.failures.append((str(execution_id), str(hook_id), code))


def _make_ctx(
    *,
    nonce: str = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6",
    allowed_mutable_fields: frozenset[str] = frozenset(),
) -> RenderedContext:
    return RenderedContext(
        yaml_bytes=b"schema: kb-transition-context/v1\n",
        sha256="0" * 64,
        delimiter="<<<UNTRUSTED_TICKET_DATA_0000>>>",
        verdict_nonce=nonce,
        ephemeral_token=bytearray(b"kb_agt_eph_test_token"),
        allowed_mutable_fields=allowed_mutable_fields,
    )


def _valid_verdict_bytes(
    *,
    nonce: str = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6",
    decision: str = "reject",
    field_updates: dict[str, Any] | None = None,
) -> bytes:
    payload = {
        "schema": "kb-transition-verdict/v1",
        "nonce": nonce,
        "decision": decision,
        "reason_markdown": "Structured verdict payload",
        "field_updates": field_updates or {},
        "add_labels": [],
        "add_links": [],
    }
    return json.dumps(payload).encode("utf-8")


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_sec_runnr_001_positive_kafel_default_and_cli_fixtures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shipped Kafel policy is absolute, valid, passed to nsjail, and preserves GateWorker flow."""
    assert DEFAULT_SECCOMP_POLICY_PATH.is_absolute()
    assert DEFAULT_SECCOMP_POLICY_PATH.is_file()
    policy_text = DEFAULT_SECCOMP_POLICY_PATH.read_text(encoding="utf-8")
    assert "DEFAULT ERRNO(1)" in policy_text
    assert "socket(family == 1)" in policy_text
    assert "ioctl(fd <= 2)" in policy_text
    for forbidden in FORBIDDEN_ESCAPE_SYSCALLS:
        assert forbidden not in policy_text

    # FixtureCLIRunner + GateWorker end-to-end non-regression
    runner_agy = FixtureCLIRunner(Path("tests/fixtures/ai/cli_agy_approve.yaml"))
    harness = CliPipeHarness(runner=runner_agy)
    registry = HarnessRegistry(register_defaults=False)
    registry.register("cli_pipe", harness)
    coord = _MemoryCoordinator()
    worker = GateWorker(registry=registry, coordinator=coord)
    await worker.handle_dispatch(
        {
            "execution": {
                "id": "0196ed40-7b2a-7000-8000-112233445566",
                "project_key": "KAN",
                "from_state": "In Review",
                "to_state": "Done",
                "actor": "@adam",
                "allowed_mutable_fields": ("labels", "priority"),
            },
            "issue": {
                "key": "KAN-666",
                "summary": "Harden CliPipeHarness",
                "priority": "Urgent",
                "labels": ["security"],
                "description_markdown": "Verify positive transition gate.",
            },
            "agent_def": {
                "slug": "agy-gate",
                "harness_kind": "cli_pipe",
                "cli_binary_allowlist_id": "agy",
                "cli_args_json": ["-p"],
                "timeout_ms": 15_000,
                "repo_access_mode": "none",
            },
            "mcp_urls": {
                "agent_url": "https://kanban.internal/mcp/agent",
                "docs_url": "https://kanban.internal/mcp/docs",
            },
        }
    )
    assert len(coord.decisions) == 1
    assert coord.decisions[0].decision == "approve"
    assert coord.failures == []

    # NsjailCLISubprocessRunner unconditionally passes --seccomp_policy <absolute_path>
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    launcher = _RecordingLauncher(exit_code=0, stdout=_valid_verdict_bytes(decision="approve"))
    nsjail_runner = NsjailCLISubprocessRunner(launcher=launcher)
    req = CLIRunRequest(argv=("/usr/local/bin/agy", "-p"), stdin_bytes=b"hello", timeout_s=5.0)
    res = await nsjail_runner.run(req)
    assert res.exit_code == 0
    assert len(launcher.calls) == 1
    argv = launcher.calls[0]["argv"]
    assert "--seccomp_policy" in argv
    policy_idx = argv.index("--seccomp_policy")
    assert argv[policy_idx + 1] == str(DEFAULT_SECCOMP_POLICY_PATH.resolve())


async def test_sec_runnr_001_positive_nonzero_exit_with_valid_verdict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-zero exit is tolerated ONLY when stdout parses as valid nonce-matched verdict."""
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    ctx = _make_ctx()
    try:
        valid_bytes = _valid_verdict_bytes(nonce=ctx.verdict_nonce, decision="reject")
        launcher = _RecordingLauncher(exit_code=1, stdout=valid_bytes, stderr=b"veto exit 1")
        harness = CliPipeHarness(runner=NsjailCLISubprocessRunner(launcher=launcher))
        out = await harness.run(ctx, {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]})
        assert out == valid_bytes
        assert harness.last_metadata is not None
        assert harness.last_metadata.exit_code == 1
    finally:
        ctx.destroy()

    # Also test stop_event provided when runner completes BEFORE stop_event fires
    ctx_fast = _make_ctx()
    try:
        fast_launcher = _RecordingLauncher(
            exit_code=0,
            stdout=_valid_verdict_bytes(nonce=ctx_fast.verdict_nonce, decision="approve"),
        )
        fast_harness = CliPipeHarness(runner=NsjailCLISubprocessRunner(launcher=fast_launcher))
        out_fast = await fast_harness.run(
            ctx_fast,
            {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]},
            stop_event=asyncio.Event(),
            execution_mode="validation_probe",
        )
        assert b'"decision": "approve"' in out_fast
    finally:
        ctx_fast.destroy()


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-RUNNR-001 Negative Security Invariants)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_name", "policy_content", "suffix"),
    [
        ("none_path", None, ".kafel"),
        ("missing_file", "__MISSING__", ".kafel"),
        ("empty_file", "   \n\t  ", ".kafel"),
        ("oci_json_braces", '{"defaultAction": "SCMP_ACT_ERRNO"}', ".kafel"),
        ("json_suffix", "POLICY a { ALLOW { read } } USE a DEFAULT ERRNO(1)", ".json"),
        ("default_allow", "POLICY a { ALLOW { read } } USE a DEFAULT ALLOW", ".kafel"),
        ("missing_default", "POLICY a { ALLOW { read } } USE a", ".kafel"),
        ("missing_allow_block", "DEFAULT ERRNO(1)\n", ".kafel"),
        ("empty_allow_block", "POLICY a { ALLOW { } } USE a DEFAULT ERRNO(1)", ".kafel"),
        (
            "forbidden_ptrace",
            "POLICY a { ALLOW { read, ptrace } } USE a DEFAULT ERRNO(1)",
            ".kafel",
        ),
        (
            "forbidden_bpf",
            "POLICY a { ALLOW { read, bpf } } USE a DEFAULT ERRNO(1)",
            ".kafel",
        ),
        (
            "unclosed_allow_block",
            "POLICY a { ALLOW { read USE a DEFAULT ERRNO(1)\n",
            ".kafel",
        ),
        (
            "nested_braces_forbidden_ptrace",
            "POLICY a { ALLOW { read, ptrace { pid == 1 } } } USE a DEFAULT ERRNO(1)",
            ".kafel",
        ),
    ],
)
async def test_sec_runnr_001_seccomp_fails_closed_on_missing_or_invalid_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case_name: str,
    policy_content: str | None,
    suffix: str,
) -> None:
    """Missing, JSON/OCI, fail-open, or escape-allowing seccomp policies fail closed."""
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    launcher = _RecordingLauncher()
    policy_path: Path | None
    if policy_content is None:
        policy_path = None
    elif policy_content == "__MISSING__":
        policy_path = tmp_path / "does-not-exist.kafel"
    else:
        policy_path = tmp_path / f"policy_{case_name}{suffix}"
        policy_path.write_text(policy_content, encoding="utf-8")

    runner = NsjailCLISubprocessRunner(launcher=launcher, seccomp_policy=policy_path)
    req = CLIRunRequest(argv=("/usr/local/bin/agy", "-p"), stdin_bytes=b"", timeout_s=5.0)
    with pytest.raises(SandboxUnavailableError) as exc_info:
        await runner.run(req)
    assert exc_info.value.code == "SANDBOX_UNAVAILABLE_IN_STANDALONE"
    assert len(launcher.calls) == 0


async def test_sec_runnr_001_oci_json_repo_profile_rejected_and_dir_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Passing deploy/seccomp/sandbox-profile.json or a directory fails closed."""
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    launcher = _RecordingLauncher()
    req = CLIRunRequest(argv=("/usr/local/bin/agy", "-p"), stdin_bytes=b"", timeout_s=5.0)

    json_runner = NsjailCLISubprocessRunner(
        launcher=launcher,
        seccomp_policy=Path("deploy/seccomp/sandbox-profile.json"),
    )
    with pytest.raises(SandboxUnavailableError):
        await json_runner.run(req)

    dir_runner = NsjailCLISubprocessRunner(launcher=launcher, seccomp_policy=tmp_path)
    with pytest.raises(SandboxUnavailableError):
        await dir_runner.run(req)

    # Non-UTF8 policy file fails closed
    bad_utf8_policy = tmp_path / "invalid_utf8.kafel"
    bad_utf8_policy.write_bytes(b"\xff\xfe\x00\x01")
    utf8_runner = NsjailCLISubprocessRunner(launcher=launcher, seccomp_policy=bad_utf8_policy)
    with pytest.raises(SandboxUnavailableError):
        await utf8_runner.run(req)

    # OSError during stat/resolve fails closed
    def _boom_resolve(_self: Path) -> Path:
        msg = "permission denied"
        raise OSError(msg)

    monkeypatch.setattr(Path, "resolve", _boom_resolve)
    oserr_runner = NsjailCLISubprocessRunner(
        launcher=launcher, seccomp_policy=tmp_path / "any.kafel"
    )
    with pytest.raises(SandboxUnavailableError):
        await oserr_runner.run(req)

    assert len(launcher.calls) == 0


async def test_sec_runnr_001_runtime_nsjail_seccomp_rejection_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If nsjail itself rejects the seccomp policy at runtime, raise SandboxUnavailableError."""
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    launcher = _RecordingLauncher(
        exit_code=255,
        stdout=b"",
        stderr=b"[E] Couldn't compile seccomp-bpf policy: kafel syntax error",
    )
    runner = NsjailCLISubprocessRunner(launcher=launcher)
    req = CLIRunRequest(argv=("/usr/local/bin/agy", "-p"), stdin_bytes=b"", timeout_s=5.0)
    with pytest.raises(SandboxUnavailableError) as exc_info:
        await runner.run(req)
    assert exc_info.value.code == "SANDBOX_UNAVAILABLE_IN_STANDALONE"
    assert exc_info.value.detail is not None
    assert "seccomp" in exc_info.value.detail.lower()


@pytest.mark.parametrize(
    ("vector_name", "bad_stdout"),
    [
        ("raw_substring", b"crash log mentioning kb-transition-verdict/v1 without json"),
        (
            "malformed_json_schema",
            b'{"schema": "kb-transition-verdict/v1", "decision": "approve"}',
        ),
        (
            "forged_nonce",
            _valid_verdict_bytes(nonce="f" * 32, decision="approve"),
        ),
        (
            "disallowed_field_update",
            _valid_verdict_bytes(
                nonce="a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6",
                decision="approve",
                field_updates={"state": "Done"},
            ),
        ),
        (
            "ambiguous_verdicts",
            (
                _valid_verdict_bytes(nonce="a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6", decision="approve")
                + b"\n"
                + _valid_verdict_bytes(nonce="a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6", decision="reject")
            ),
        ),
        (
            "invalid_utf8_with_substring",
            b'\xff\xfe{"schema":"kb-transition-verdict/v1"}',
        ),
    ],
)
async def test_sec_runnr_001_substring_verdict_exit_bypass_closed(
    monkeypatch: pytest.MonkeyPatch,
    vector_name: str,
    bad_stdout: bytes,
) -> None:
    """Non-zero CLI exits cannot be suppressed by raw substrings or invalid/forged verdicts."""
    del vector_name
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    ctx = build_transition_context(
        execution={
            "id": "0196ed40-7b2a-7000-8000-112233445566",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
            "actor": "@adam",
            "allowed_mutable_fields": ("labels",),
        },
        issue={"key": "KAN-666", "summary": "Test", "description_markdown": "Desc"},
        agent_def={"slug": "agy-gate", "cli_binary_allowlist_id": "agy"},
    )
    ctx.verdict_nonce = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6"
    try:
        launcher = _RecordingLauncher(
            exit_code=1,
            stdout=bad_stdout,
            stderr=b"agent crashed with exit 1",
        )
        harness = CliPipeHarness(runner=NsjailCLISubprocessRunner(launcher=launcher))
        with pytest.raises(CliRunnerExitError) as exc_info:
            await harness.run(ctx, {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]})
        assert exc_info.value.code == "CLI_NONZERO_EXIT"
        assert exc_info.value.exit_code == 1
        assert ctx.transcript_collector is not None
        assert ctx.transcript_collector.outcome_status == "error"
        assert ctx.transcript_collector.error_code == "CLI_NONZERO_EXIT"
    finally:
        ctx.destroy()

    # Also test stop_event provided when runner completes BEFORE stop_event fires
    ctx_fast = _make_ctx()
    try:
        fast_launcher = _RecordingLauncher(
            exit_code=0,
            stdout=_valid_verdict_bytes(nonce=ctx_fast.verdict_nonce, decision="approve"),
        )
        fast_harness = CliPipeHarness(runner=NsjailCLISubprocessRunner(launcher=fast_launcher))
        out_fast = await fast_harness.run(
            ctx_fast,
            {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]},
            stop_event=asyncio.Event(),
            execution_mode="validation_probe",
        )
        assert b'"decision": "approve"' in out_fast
    finally:
        ctx_fast.destroy()


async def test_sec_runnr_001_oversize_stdout_kills_child_without_deadlock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Child writing >1 MiB stdout while ignoring stdin is killed immediately without deadlock."""
    runner = NsjailCLISubprocessRunner()
    # Child writes 3 MiB to stdout without reading stdin and keeps stderr open until killed.
    script = (
        "import sys, time; "
        "chunk = b'X' * 65536; "
        "[sys.stdout.buffer.write(chunk) for _ in range(48)]; "
        "sys.stdout.buffer.flush(); "
        "time.sleep(30)"
    )
    t0 = time.monotonic()
    with pytest.raises(CliStdoutTooLargeError) as exc_info:
        await runner._exec_process(  # noqa: SLF001
            [sys.executable, "-c", script],
            stdin_bytes=b"Y" * 131_072,
            timeout_s=15.0,
            env={"PATH": "/usr/bin:/bin"},
        )
    elapsed = time.monotonic() - t0
    assert exc_info.value.code == "CLI_STDOUT_TOO_LARGE"
    # Must fail fast (< 2s) rather than deadlocking until timeout_s=15.0
    assert elapsed < 2.0

    # Also verify CliPipeHarness surfaces CliStdoutTooLargeError and records collector outcome
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    ctx = build_transition_context(
        execution={
            "id": "0196ed40-7b2a-7000-8000-112233445566",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
            "actor": "@adam",
        },
        issue={"key": "KAN-666", "summary": "Test", "description_markdown": "Desc"},
        agent_def={"slug": "agy-gate", "cli_binary_allowlist_id": "agy"},
    )
    try:
        # Use a Python script as fake_nsjail to exercise real _exec_process through CliPipeHarness
        class _OversizeProcRunner(NsjailCLISubprocessRunner):
            async def run(
                self,
                req: CLIRunRequest,
                *,
                mount_spec: object = None,
                env: dict[str, str] | None = None,
            ) -> CLIRunResult:
                del mount_spec, env
                rc, out, err = await self._exec_process(
                    [sys.executable, "-c", script],
                    stdin_bytes=req.stdin_bytes,
                    timeout_s=15.0,
                    env={"PATH": "/usr/bin:/bin"},
                )
                return CLIRunResult(stdout=out, stderr=err, exit_code=rc, duration_ms=1.0)

        harness = CliPipeHarness(runner=_OversizeProcRunner())
        with pytest.raises(CliStdoutTooLargeError):
            await harness.run(ctx, {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]})
        assert harness.last_metadata is not None
        assert harness.last_metadata.exit_code == -9
        assert ctx.transcript_collector is not None
        assert ctx.transcript_collector.error_code == "CLI_STDOUT_TOO_LARGE"
    finally:
        ctx.destroy()

    # Also test stop_event provided when runner completes BEFORE stop_event fires
    ctx_fast = _make_ctx()
    try:
        fast_launcher = _RecordingLauncher(
            exit_code=0,
            stdout=_valid_verdict_bytes(nonce=ctx_fast.verdict_nonce, decision="approve"),
        )
        fast_harness = CliPipeHarness(runner=NsjailCLISubprocessRunner(launcher=fast_launcher))
        out_fast = await fast_harness.run(
            ctx_fast,
            {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]},
            stop_event=asyncio.Event(),
            execution_mode="validation_probe",
        )
        assert b'"decision": "approve"' in out_fast
    finally:
        ctx_fast.destroy()


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_sec_runnr_001_outside_repo_cwd_and_package_resource_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Running from an unrelated working directory still loads absolute Kafel seccomp policy."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )

    kafel_res = importlib.resources.files("agent.runners").joinpath("seccomp_cli.kafel")
    assert kafel_res.is_file()

    launcher = _RecordingLauncher(exit_code=0, stdout=_valid_verdict_bytes(decision="approve"))
    runner = NsjailCLISubprocessRunner(launcher=launcher)
    req = CLIRunRequest(argv=("/usr/local/bin/agy", "-p"), stdin_bytes=b"", timeout_s=5.0)
    res = await runner.run(req)
    assert res.exit_code == 0
    argv = launcher.calls[0]["argv"]
    assert "--seccomp_policy" in argv
    policy_arg = argv[argv.index("--seccomp_policy") + 1]
    assert Path(policy_arg).is_absolute()
    assert await asyncio.to_thread(Path(policy_arg).is_file)


async def test_sec_runnr_001_validation_probe_abort_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation probe stop_event continues to abort cleanly without regression."""
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )

    class _SlowLauncher(_RecordingLauncher):
        async def run_async(
            self,
            argv: list[str],
            *,
            stdin_bytes: bytes | None = None,
            timeout_seconds: float = 3.0,
            env: dict[str, str] | None = None,
        ) -> tuple[int, bytes, bytes]:
            await asyncio.sleep(5.0)
            return await super().run_async(
                argv, stdin_bytes=stdin_bytes, timeout_seconds=timeout_seconds, env=env
            )

    stop_event = asyncio.Event()
    harness = CliPipeHarness(runner=NsjailCLISubprocessRunner(launcher=_SlowLauncher()))
    ctx = _make_ctx()
    try:
        task = asyncio.create_task(
            harness.run(
                ctx,
                {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]},
                stop_event=stop_event,
                execution_mode="validation_probe",
            )
        )
        await asyncio.sleep(0.05)
        stop_event.set()
        out = await task
        assert out == b""
        assert harness.last_metadata is not None
        assert harness.last_metadata.exit_code == 0
    finally:
        ctx.destroy()

    # Also test stop_event provided when runner completes BEFORE stop_event fires
    ctx_fast = _make_ctx()
    try:
        fast_launcher = _RecordingLauncher(
            exit_code=0,
            stdout=_valid_verdict_bytes(nonce=ctx_fast.verdict_nonce, decision="approve"),
        )
        fast_harness = CliPipeHarness(runner=NsjailCLISubprocessRunner(launcher=fast_launcher))
        out_fast = await fast_harness.run(
            ctx_fast,
            {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]},
            stop_event=asyncio.Event(),
            execution_mode="validation_probe",
        )
        assert b'"decision": "approve"' in out_fast
    finally:
        ctx_fast.destroy()


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


async def test_sec_runnr_001_exact_stdout_and_stderr_pipe_boundaries() -> None:
    """Exact MAX_STDOUT_BYTES succeeds; +1 byte fails fast; oversize stderr drains cleanly."""
    runner = NsjailCLISubprocessRunner()

    # Exact MAX_STDOUT_BYTES (1,048,576 bytes) succeeds
    exact_script = (
        f"import sys; sys.stdout.buffer.write(b'A' * {MAX_STDOUT_BYTES}); sys.stdout.buffer.flush()"
    )
    rc_exact, out_exact, _ = await runner._exec_process(  # noqa: SLF001
        [sys.executable, "-c", exact_script],
        stdin_bytes=b"",
        timeout_s=5.0,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert rc_exact == 0
    assert len(out_exact) == MAX_STDOUT_BYTES

    # MAX_STDOUT_BYTES + 1 raises CliStdoutTooLargeError immediately
    over_script = (
        f"import sys; sys.stdout.buffer.write(b'B' * {MAX_STDOUT_BYTES + 1}); "
        "sys.stdout.buffer.flush()"
    )
    with pytest.raises(CliStdoutTooLargeError):
        await runner._exec_process(  # noqa: SLF001
            [sys.executable, "-c", over_script],
            stdin_bytes=b"",
            timeout_s=5.0,
            env={"PATH": "/usr/bin:/bin"},
        )

    # Oversize stderr (>256 KiB) drains without deadlocking and caps retained bytes
    noisy_stderr_script = (
        f"import sys; sys.stderr.buffer.write(b'E' * {MAX_STDERR_BYTES * 2}); "
        "sys.stderr.buffer.flush(); "
        "sys.stdout.buffer.write(b'ok'); sys.stdout.buffer.flush()"
    )
    t0 = time.monotonic()
    rc_err, out_ok, err_capped = await runner._exec_process(  # noqa: SLF001
        [sys.executable, "-c", noisy_stderr_script],
        stdin_bytes=b"",
        timeout_s=10.0,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert time.monotonic() - t0 < 2.0
    assert rc_err == 0
    assert out_ok == b"ok"
    assert len(err_capped) == MAX_STDERR_BYTES


async def test_sec_runnr_001_seccomp_size_limit_and_concurrent_exec(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Oversize seccomp policy (>256 KiB) fails closed; concurrent subprocesses complete cleanly."""
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    oversize_policy = tmp_path / "oversize.kafel"
    oversize_policy.write_text(
        "POLICY a { ALLOW { read } } USE a DEFAULT ERRNO(1)\n" + ("# pad\n" * 60_000),
        encoding="utf-8",
    )
    assert oversize_policy.stat().st_size > MAX_SECCOMP_POLICY_BYTES
    runner_bad = NsjailCLISubprocessRunner(
        launcher=_RecordingLauncher(), seccomp_policy=oversize_policy
    )
    req = CLIRunRequest(argv=("/usr/local/bin/agy", "-p"), stdin_bytes=b"", timeout_s=5.0)
    with pytest.raises(SandboxUnavailableError):
        await runner_bad.run(req)

    # Concurrent _exec_process invocations
    runner = NsjailCLISubprocessRunner()
    results = await asyncio.gather(
        runner._exec_process(  # noqa: SLF001
            [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
            stdin_bytes=b"ping-1",
            timeout_s=5.0,
            env={"PATH": "/usr/bin:/bin"},
        ),
        runner._exec_process(  # noqa: SLF001
            [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
            stdin_bytes=b"ping-2",
            timeout_s=5.0,
            env={"PATH": "/usr/bin:/bin"},
        ),
    )
    assert results[0][0] == 0
    assert results[0][1] == b"ping-1"
    assert results[1][0] == 0
    assert results[1][1] == b"ping-2"


async def test_sec_runnr_001_stream_helpers_none_broken_pipe_and_collector_oversize(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover None stream guards, broken stdin pipe, and collector recording on oversize."""
    dummy_proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "pass",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await dummy_proc.wait()

    assert await _read_stdout_bounded(None, bytearray(), dummy_proc, dummy_proc.pid) == b""
    assert await _read_stderr_drained(None, bytearray()) == b""
    drain_buf = bytearray()
    await _drain_remaining_stream(None, drain_buf, 100)
    assert drain_buf == bytearray()
    await _feed_process_stdin(None, b"ignored")

    # Child exits immediately without reading large stdin -> BrokenPipeError handled cleanly
    runner = NsjailCLISubprocessRunner()
    rc_fast, _, _ = await runner._exec_process(  # noqa: SLF001
        [sys.executable, "-c", "import sys; sys.exit(0)"],
        stdin_bytes=b"Z" * 262_144,
        timeout_s=5.0,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert rc_fast == 0

    # CliStdoutTooLargeError with collector=None (RenderedContext) and collector!=None via launcher
    ctx_no_collector = _make_ctx()
    try:

        class _DirectOversizeRunner(NsjailCLISubprocessRunner):
            async def run(
                self,
                req: CLIRunRequest,
                *,
                mount_spec: object = None,
                env: dict[str, str] | None = None,
            ) -> CLIRunResult:
                del req, mount_spec, env
                raise CliStdoutTooLargeError(MAX_STDOUT_BYTES + 5, MAX_STDOUT_BYTES)

        h_no_col = CliPipeHarness(runner=_DirectOversizeRunner())
        with pytest.raises(CliStdoutTooLargeError):
            await h_no_col.run(
                ctx_no_collector,
                {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]},
            )
    finally:
        ctx_no_collector.destroy()

    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    ctx_with_col = build_transition_context(
        execution={
            "id": "0196ed40-7b2a-7000-8000-112233445566",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
            "actor": "@adam",
        },
        issue={"key": "KAN-666", "summary": "Test", "description_markdown": "Desc"},
        agent_def={"slug": "agy-gate", "cli_binary_allowlist_id": "agy"},
    )
    try:
        oversize_launcher = _RecordingLauncher(
            exit_code=0,
            stdout=b"A" * (MAX_STDOUT_BYTES + 16),
        )
        h_with_col = CliPipeHarness(runner=NsjailCLISubprocessRunner(launcher=oversize_launcher))
        with pytest.raises(CliStdoutTooLargeError):
            await h_with_col.run(
                ctx_with_col,
                {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"]},
            )
        assert ctx_with_col.transcript_collector is not None
        assert ctx_with_col.transcript_collector.error_code == "CLI_STDOUT_TOO_LARGE"
    finally:
        ctx_with_col.destroy()
