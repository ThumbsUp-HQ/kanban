# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Zero-shell CLI pipe harness running agents inside nsjail sandbox (S14.3, KB-P5-21)."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import signal
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable

import yaml

from agent.context.verdict import VerdictParseError, parse_verdict_output
from agent.providers.base import CLIRunRequest, CLIRunResult
from agent.providers.errors import ProviderTimeout
from agent.runners.repo_snapshot import RoRepoSnapshotManager, validate_execution_id
from kanban.agents.cli_policy import assert_runtime_argv
from kanban.sandbox.probe import (
    SandboxUnavailableError,
    SubprocessLauncher,
    probe_nsjail_userns,
)
from kanban.security.scrubber import scrub_text
from kanban.security.validation_mcp_tokens import zeroize_bytearray
from kanban.storage_contracts import resolve_git_mirrors_dir

if TYPE_CHECKING:
    from agent.context.transition_context import RenderedContext

__all__ = [
    "CLISubprocessRunner",
    "CliPipeHarness",
    "CliPipeRunMetadata",
    "CliRunnerExitError",
    "CliStdoutTooLargeError",
    "GateTimeoutError",
    "NsjailCLISubprocessRunner",
]

MAX_STDOUT_BYTES: int = 1_048_576  # 1 MiB
MAX_STDERR_BYTES: int = 262_144  # 256 KiB
MAX_SECCOMP_POLICY_BYTES: Final[int] = 262_144
DEFAULT_SECCOMP_POLICY_PATH: Final[Path] = Path(__file__).resolve().parent / "seccomp_cli.kafel"

_FORBIDDEN_SECCOMP_SYSCALLS: Final[frozenset[str]] = frozenset(
    {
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
    }
)
_RE_KAFEL_BLOCK_COMMENT: Final[re.Pattern[str]] = re.compile(r"/\*.*?\*/", re.DOTALL)
_RE_KAFEL_LINE_COMMENT: Final[re.Pattern[str]] = re.compile(r"(?:#|//)[^\n]*")
_RE_KAFEL_DEFAULT_ALLOW: Final[re.Pattern[str]] = re.compile(r"\bDEFAULT\s+ALLOW\b")
_RE_KAFEL_DEFAULT_FAIL_CLOSED: Final[re.Pattern[str]] = re.compile(
    r"\bDEFAULT\s+(?:ERRNO\s*\(\s*\d+\s*\)|(?:KILL_PROCESS|KILL_THREAD|KILL)\b)"
)
_RE_KAFEL_ALLOW_HEADER: Final[re.Pattern[str]] = re.compile(r"\bALLOW\s*\{")
_RE_IDENT: Final[re.Pattern[str]] = re.compile(r"\b([a-z_][a-z0-9_]*)\b")


def _extract_kafel_allow_blocks(clean_policy: str) -> list[str]:
    """Extract balanced-brace bodies of all ALLOW { ... } blocks."""
    blocks: list[str] = []
    for match in _RE_KAFEL_ALLOW_HEADER.finditer(clean_policy):
        depth = 1
        idx = match.end()
        start = idx
        while idx < len(clean_policy) and depth > 0:
            ch = clean_policy[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            idx += 1
        if depth == 0:
            blocks.append(clean_policy[start : idx - 1])
    return blocks


def _read_seccomp_policy_text(policy_path: Path | None) -> tuple[Path, str]:
    """Resolve and read a seccomp policy file, failing closed on missing/unreadable files."""
    if policy_path is None:
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail="Seccomp policy path is required; refusing to execute nsjail without seccomp",
        )

    try:
        resolved = policy_path.resolve()
        is_readable_file = resolved.is_file() and os.access(resolved, os.R_OK)
        size = resolved.stat().st_size if is_readable_file else 0
    except OSError as exc:
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail=f"Failed to stat seccomp policy {policy_path}: {exc}",
        ) from exc

    if not is_readable_file:
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail=f"Seccomp policy file missing or unreadable: {resolved}",
        )
    if size == 0 or size > MAX_SECCOMP_POLICY_BYTES:
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail=f"Seccomp policy file has invalid size ({size} bytes): {resolved}",
        )

    try:
        raw_text = resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail=f"Failed to read seccomp policy {resolved}: {exc}",
        ) from exc
    return resolved, raw_text


def _validate_kafel_policy_syntax(raw_text: str, resolved: Path) -> None:
    """Validate that seccomp policy text uses fail-closed Kafel syntax, not JSON/OCI."""
    stripped = raw_text.lstrip()
    if not stripped:
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail=f"Seccomp policy file is empty: {resolved}",
        )
    if resolved.suffix.lower() == ".json" or stripped.startswith(("{", "[")):
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail=(
                f"Seccomp policy {resolved} uses JSON/OCI format; "
                "nsjail --seccomp_policy requires Kafel syntax"
            ),
        )

    clean = _RE_KAFEL_BLOCK_COMMENT.sub(" ", raw_text)
    clean = _RE_KAFEL_LINE_COMMENT.sub(" ", clean)

    if _RE_KAFEL_DEFAULT_ALLOW.search(clean) or not _RE_KAFEL_DEFAULT_FAIL_CLOSED.search(clean):
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail=(
                f"Seccomp policy {resolved} must declare a fail-closed DEFAULT ERRNO/KILL action"
            ),
        )

    allow_blocks = _extract_kafel_allow_blocks(clean)
    if not allow_blocks:
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail=f"Seccomp policy {resolved} lacks a valid Kafel ALLOW {{ ... }} block",
        )

    allowed_idents: set[str] = set()
    for block in allow_blocks:
        allowed_idents.update(_RE_IDENT.findall(block))
    if not allowed_idents:
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail=f"Seccomp policy {resolved} has an empty ALLOW block",
        )
    forbidden_found = sorted(allowed_idents & _FORBIDDEN_SECCOMP_SYSCALLS)
    if forbidden_found:
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail=(
                f"Seccomp policy {resolved} allows forbidden escape syscall(s): "
                f"{', '.join(forbidden_found)}"
            ),
        )


def _validate_kafel_seccomp_policy(policy_path: Path | None) -> Path:
    """Validate that a Kafel seccomp policy exists and is fail-closed; raise if not."""
    resolved, raw_text = _read_seccomp_policy_text(policy_path)
    _validate_kafel_policy_syntax(raw_text, resolved)
    return resolved


_RE_PBTXT_QUOTED_ASSIGN: Final[re.Pattern[str]] = re.compile(
    r"""^\s*(?:mount\s*\{\s*)?[A-Za-z_][A-Za-z0-9_]*\s*:\s*(?:"[^"\\]*"|'[^'\\]*')\s*\}?\s*$"""
)
_RE_PBTXT_RW_TRUE: Final[re.Pattern[str]] = re.compile(r"\brw\s*:\s*true\b")
_ASCII_SPACE: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F


def _validate_nsjail_pbtxt_config(mount_spec: str) -> str:
    """Validate nsjail pbtxt config against control-char, quote-breakout, and rw: true injection."""
    if "\\" in mount_spec:
        raise SandboxUnavailableError(
            error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            detail="Backslash escape rejected in nsjail pbtxt configuration",
        )
    for ch in mount_spec:
        code_pt = ord(ch)
        if (code_pt < _ASCII_SPACE and ch not in ("\n", "\t")) or code_pt == _ASCII_DEL:
            raise SandboxUnavailableError(
                error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
                detail=f"Control character U+{code_pt:04X} rejected in nsjail pbtxt configuration",
            )
    for raw_line in mount_spec.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _RE_PBTXT_RW_TRUE.search(stripped):
            raise SandboxUnavailableError(
                error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
                detail="Writable mount directive 'rw: true' rejected in nsjail pbtxt config",
            )
        if ('"' in stripped or "'" in stripped) and not _RE_PBTXT_QUOTED_ASSIGN.match(stripped):
            raise SandboxUnavailableError(
                error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
                detail="Malformed or multi-line quoted string rejected in nsjail pbtxt config",
            )
    return mount_spec


def _write_nsjail_config_file(mount_spec: object) -> Path | None:
    """Validate and persist mount_spec to an owner-only 0600 temp pbtxt file."""
    if not isinstance(mount_spec, str) or not mount_spec.strip():
        return None
    validated_mount_spec = _validate_nsjail_pbtxt_config(mount_spec)
    fd, path_str = tempfile.mkstemp(prefix="nsjail-cfg-", suffix=".pbtxt")
    os.close(fd)
    config_file_path = Path(path_str)
    try:
        config_file_path.chmod(0o600)
        config_file_path.write_text(validated_mount_spec, encoding="utf-8")
    except Exception:
        config_file_path.unlink(missing_ok=True)
        raise
    return config_file_path


def _is_nsjail_seccomp_rejection(stderr: bytes) -> bool:
    """Return True if nsjail stderr indicates seccomp/Kafel policy rejection."""
    lowered = stderr.decode("utf-8", errors="replace").lower()
    if "kafel" in lowered:
        return True
    return "seccomp" in lowered and any(
        tok in lowered for tok in ("policy", "compile", "parse", "invalid", "error", "failed")
    )


class CliRunnerExitError(RuntimeError):
    """Raised when CLI process exits non-zero without emitting a valid verdict."""

    def __init__(self, code: str, exit_code: int, detail: str) -> None:
        """Initialize CliRunnerExitError with code, exit status, and detail."""
        super().__init__(f"{code} (exit {exit_code}): {detail}")
        self.code = code
        self.exit_code = exit_code
        self.detail = detail


class CliStdoutTooLargeError(ValueError):
    """Raised when child stdout exceeds the 1 MiB safety ceiling."""

    def __init__(self, size: int, cap: int = MAX_STDOUT_BYTES) -> None:
        """Initialize CliStdoutTooLargeError with size and capacity limit."""
        super().__init__(
            f"CLI_STDOUT_TOO_LARGE: Process stdout byte length {size} exceeds cap {cap}"
        )
        self.code = "CLI_STDOUT_TOO_LARGE"
        self.size = size
        self.cap = cap


class GateTimeoutError(TimeoutError):
    """Raised when execution exceeds the configured agent timeout."""

    def __init__(self, message: str = "GATE_TIMEOUT") -> None:
        """Initialize GateTimeoutError with message."""
        super().__init__(message)
        self.code = "GATE_TIMEOUT"


@dataclass(frozen=True, slots=True)
class CliPipeRunMetadata:
    """Captured telemetry and execution metadata for a CLI pipe invocation."""

    argv: tuple[str, ...]
    exit_code: int
    duration_ms: float
    stdout_bytes_len: int
    stderr_bytes_len: int
    whiteout_count: int = 0


@runtime_checkable
class CLISubprocessRunner(Protocol):
    """Protocol for launching CLI subprocesses with sandbox mounts and clean env."""

    async def run(
        self,
        req: CLIRunRequest,
        *,
        mount_spec: object = None,
        env: dict[str, str] | None = None,
    ) -> CLIRunResult:
        """Execute external command asynchronously and return result."""
        ...


def _kill_proc_group(proc: asyncio.subprocess.Process, pgid: int) -> None:
    """Send SIGKILL to the subprocess process group if still running."""
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(pgid, signal.SIGKILL)


def _close_proc_transport(proc: asyncio.subprocess.Process) -> None:
    """Close underlying asyncio subprocess transport so proc.wait() cannot hang on unread pipes."""
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        with contextlib.suppress(OSError, RuntimeError):
            transport.close()


async def _cleanup_exec_tasks(
    tasks: list[asyncio.Task[Any]],
    proc: asyncio.subprocess.Process,
    pgid: int,
    *,
    close_transport: bool = True,
) -> None:
    """Kill process group, cancel pending stream tasks, and reap child process."""
    _kill_proc_group(proc, pgid)
    for task in tasks:
        if not task.done():
            task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    if proc.returncode is None:
        if close_transport:
            _close_proc_transport(proc)
        with contextlib.suppress(TimeoutError, OSError):
            await asyncio.wait_for(proc.wait(), timeout=0.5)


async def _read_stdout_bounded(
    stream: asyncio.StreamReader | None,
    buf: bytearray,
    proc: asyncio.subprocess.Process,
    pgid: int,
) -> bytes:
    """Read stdout up to MAX_STDOUT_BYTES, killing child immediately if exceeded."""
    if stream is None:
        return b""
    while True:
        chunk = await stream.read(8192)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > MAX_STDOUT_BYTES:
            _kill_proc_group(proc, pgid)
            raise CliStdoutTooLargeError(len(buf), MAX_STDOUT_BYTES)
    return bytes(buf)


async def _read_stderr_drained(
    stream: asyncio.StreamReader | None,
    buf: bytearray,
) -> bytes:
    """Drain stderr to EOF while capping retained buffer at MAX_STDERR_BYTES."""
    if stream is None:
        return b""
    while True:
        chunk = await stream.read(8192)
        if not chunk:
            break
        remaining = MAX_STDERR_BYTES - len(buf)
        if remaining > 0:
            buf.extend(chunk[:remaining])
    return bytes(buf)


async def _drain_remaining_stream(
    stream: asyncio.StreamReader | None,
    buf: bytearray,
    max_cap: int,
) -> None:
    """Drain any remaining buffered pipe bytes after timeout kill."""
    if stream is None or len(buf) >= max_cap:
        return
    with contextlib.suppress(TimeoutError, OSError, ValueError):
        rem = await asyncio.wait_for(stream.read(max_cap - len(buf)), timeout=0.05)
        if rem:
            buf.extend(rem)


async def _feed_process_stdin(
    stream: asyncio.StreamWriter | None,
    stdin_bytes: bytes,
) -> None:
    """Write stdin payload to child process and close pipe."""
    if stream is None:
        return
    try:
        if stdin_bytes:
            stream.write(stdin_bytes)
            await stream.drain()
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            stream.close()


class NsjailCLISubprocessRunner:
    """Spawns CLI processes inside unprivileged nsjail user namespace sandbox."""

    def __init__(
        self,
        *,
        nsjail_bin: Path = Path("/usr/bin/nsjail"),
        launcher: SubprocessLauncher | None = None,
        seccomp_policy: Path | None = DEFAULT_SECCOMP_POLICY_PATH,
    ) -> None:
        """Initialize NsjailCLISubprocessRunner with binary path and launcher."""
        self.nsjail_bin = nsjail_bin
        self.launcher = launcher
        self.seccomp_policy = seccomp_policy

    async def run(
        self,
        req: CLIRunRequest,
        *,
        mount_spec: object = None,
        env: dict[str, str] | None = None,
    ) -> CLIRunResult:
        """Run CLI command inside nsjail, failing closed if sandbox or seccomp is unavailable."""
        validated_seccomp_path = _validate_kafel_seccomp_policy(self.seccomp_policy)
        probe = probe_nsjail_userns(nsjail_bin=self.nsjail_bin, runner=self.launcher)
        if not probe.available:
            raise SandboxUnavailableError(
                error_code=probe.error_code or "SANDBOX_UNAVAILABLE_IN_STANDALONE",
                detail=probe.message or "Tier B nsjail sandbox is unavailable in this environment",
            )

        # Build clean environment: PATH, HOME, LANG, and ephemeral token only
        clean_env: dict[str, str] = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": "/nonexistent",
            "LANG": "C.UTF-8",
        }
        token_ba: bytearray | None = None
        if env and "KANBAN_EPHEMERAL_MCP_TOKEN" in env and env["KANBAN_EPHEMERAL_MCP_TOKEN"]:
            token_ba = bytearray(env["KANBAN_EPHEMERAL_MCP_TOKEN"].encode("utf-8"))
            clean_env["KANBAN_EPHEMERAL_MCP_TOKEN"] = bytes(token_ba).decode("utf-8")

        # Validate and write mount configuration to a secure 0600 temp file if provided
        try:
            config_file_path = _write_nsjail_config_file(mount_spec)
        except Exception:
            zeroize_bytearray(token_ba)
            raise

        nsjail_argv: list[str] = [
            str(self.nsjail_bin),
            "--mode",
            "o",
            "--time_limit",
            str(max(1, int(req.timeout_s))),
            "--chroot",
            "/var/empty",
            "--keep_env=false",
            "--env",
            "PATH=/usr/local/bin:/usr/bin:/bin",
            "--env",
            "HOME=/nonexistent",
            "--env",
            "LANG=C.UTF-8",
        ]

        if "KANBAN_EPHEMERAL_MCP_TOKEN" in clean_env:
            # Pass var name only (never '=value') so the secret stays out of argv and cmdline.
            nsjail_argv.extend(["--env", "KANBAN_EPHEMERAL_MCP_TOKEN"])

        if config_file_path is not None:
            nsjail_argv.extend(["--config", str(config_file_path)])

        nsjail_argv.extend(["--seccomp_policy", str(validated_seccomp_path)])

        nsjail_argv.append("--")
        nsjail_argv.extend(req.argv)

        start_time = time.monotonic()
        try:
            if self.launcher is not None:
                rc, stdout, stderr = await self.launcher.run_async(
                    nsjail_argv,
                    stdin_bytes=req.stdin_bytes,
                    timeout_seconds=req.timeout_s,
                    env=clean_env,
                )
            else:
                rc, stdout, stderr = await self._exec_process(
                    nsjail_argv,
                    stdin_bytes=req.stdin_bytes,
                    timeout_s=req.timeout_s,
                    env=clean_env,
                )
        finally:
            clean_env.pop("KANBAN_EPHEMERAL_MCP_TOKEN", None)
            zeroize_bytearray(token_ba)
            if config_file_path is not None:
                config_file_path.unlink(missing_ok=True)

        if rc != 0 and not stdout.strip() and _is_nsjail_seccomp_rejection(stderr):
            scrubbed = scrub_text(stderr.decode("utf-8", errors="replace")).strip()
            raise SandboxUnavailableError(
                error_code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
                detail=f"nsjail rejected seccomp policy: {scrubbed}",
            )

        duration_ms = (time.monotonic() - start_time) * 1000.0
        return CLIRunResult(
            stdout=stdout,
            stderr=stderr,
            exit_code=rc,
            duration_ms=duration_ms,
        )

    async def _exec_process(
        self,
        argv: list[str],
        *,
        stdin_bytes: bytes,
        timeout_s: float,
        env: dict[str, str],
    ) -> tuple[int, bytes, bytes]:
        """Execute command asynchronously with bounded streams and process group kill."""
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            start_new_session=True,
        )

        stdout_buf = bytearray()
        stderr_buf = bytearray()
        pgid = proc.pid
        tasks: list[asyncio.Task[Any]] = [
            asyncio.create_task(_feed_process_stdin(proc.stdin, stdin_bytes)),
            asyncio.create_task(_read_stdout_bounded(proc.stdout, stdout_buf, proc, pgid)),
            asyncio.create_task(_read_stderr_drained(proc.stderr, stderr_buf)),
        ]
        try:
            async with asyncio.timeout(timeout_s):
                _, stdout, stderr = await asyncio.gather(*tasks)
                await proc.wait()
        except TimeoutError as err:
            await _cleanup_exec_tasks(tasks, proc, pgid, close_transport=False)
            await _drain_remaining_stream(proc.stdout, stdout_buf, MAX_STDOUT_BYTES)
            await _drain_remaining_stream(proc.stderr, stderr_buf, MAX_STDERR_BYTES)
            msg = "GATE_TIMEOUT"
            gate_err = GateTimeoutError(msg)
            gate_err.partial_stdout = bytes(stdout_buf)  # type: ignore[attr-defined]
            gate_err.partial_stderr = bytes(stderr_buf)  # type: ignore[attr-defined]
            raise gate_err from err
        finally:
            await _cleanup_exec_tasks(tasks, proc, pgid)

        return proc.returncode if proc.returncode is not None else 0, stdout, stderr


class CliPipeHarness:
    """Execution harness executing AI gates via zero-shell CLI pipes (S14.3)."""

    def __init__(
        self,
        runner: CLISubprocessRunner | None = None,
        snapshot_manager_factory: type[RoRepoSnapshotManager] = RoRepoSnapshotManager,
    ) -> None:
        """Initialize CliPipeHarness with subprocess runner and snapshot manager."""
        self.runner: CLISubprocessRunner = runner or NsjailCLISubprocessRunner()
        self.snapshot_manager_factory = snapshot_manager_factory
        self.last_metadata: CliPipeRunMetadata | None = None

    async def run(  # noqa: C901, PLR0912, PLR0915
        self,
        ctx: RenderedContext,
        agent_def: object,
        *,
        repo_context: object = None,
        stop_event: asyncio.Event | None = None,
        execution_mode: str | None = None,
    ) -> bytes:
        """Execute agent invocation and return raw stdout bytes."""
        # Step 1 - Runtime Policy Gate (KB-P5-16)
        validated = assert_runtime_argv(agent_def)  # type: ignore[arg-type]

        # Step 2 - Determine if read-only repo snapshot is required
        resolved_mode = execution_mode or (
            agent_def.get("execution_mode")
            if isinstance(agent_def, dict)
            else getattr(agent_def, "execution_mode", None)
        )
        is_validation_probe = resolved_mode == "validation_probe" or stop_event is not None
        repo_access_mode = (
            "none"
            if is_validation_probe
            else (
                getattr(agent_def, "repo_access_mode", None)
                or (agent_def.get("repo_access_mode") if isinstance(agent_def, dict) else None)
            )
        )
        resolved_repo_ctx = (
            repo_context
            or getattr(agent_def, "repo_context", None)
            or getattr(ctx, "repo_context", None)
        )
        raw_allowed_root = (
            agent_def.get("allowed_mirror_root")
            if isinstance(agent_def, dict)
            else getattr(agent_def, "allowed_mirror_root", None)
        )
        # CASCADING CONTRACT [STOR-03]: Fail-closed mirror containment using canonical root.
        allowed_mirror_root: Path | str = (
            raw_allowed_root
            if raw_allowed_root is not None and str(raw_allowed_root).strip()
            else resolve_git_mirrors_dir()
        )

        execution_id = getattr(ctx, "execution_id", None) or (
            agent_def.get("execution_id")
            if isinstance(agent_def, dict)
            else getattr(agent_def, "execution_id", None)
        )
        if not execution_id and b"execution_id:" in ctx.yaml_bytes:
            with contextlib.suppress(yaml.YAMLError, ValueError, UnicodeDecodeError):
                parsed_ctx = yaml.safe_load(ctx.yaml_bytes)
                if isinstance(parsed_ctx, dict):
                    execution_id = parsed_ctx.get("execution_id")
        if not execution_id:
            execution_id = str(uuid.uuid4())
        safe_execution_id = validate_execution_id(execution_id)

        # Step 3 - Stage repo snapshot if mode is ro_vfs_mount
        mount_spec: str | None = None
        whiteout_count = 0
        token_ba: bytearray | None = None
        env: dict[str, str] = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": "/nonexistent",
            "LANG": "C.UTF-8",
        }

        try:
            if getattr(ctx, "ephemeral_token", None):
                token_ba = bytearray(ctx.ephemeral_token)
                env["KANBAN_EPHEMERAL_MCP_TOKEN"] = bytes(token_ba).decode(
                    "utf-8", errors="replace"
                )

            timeout_ms = (
                getattr(agent_def, "timeout_ms", None)
                or (agent_def.get("timeout_ms") if isinstance(agent_def, dict) else None)
                or 30_000
            )
            timeout_s = float(timeout_ms) / 1000.0
            start_t = time.monotonic()
            collector = getattr(ctx, "transcript_collector", None)
            if collector is not None:
                collector.harness_kind = "cli_pipe"
                collector.harness_metadata["argv"] = list(validated.argv)
                collector.record_message(
                    "user",
                    ctx.yaml_bytes.decode("utf-8", errors="replace"),
                    turn_index=0,
                )

            try:
                if repo_access_mode == "ro_vfs_mount" and resolved_repo_ctx:
                    snapshot_mgr = self.snapshot_manager_factory(
                        execution_id=safe_execution_id,
                        repo_context=resolved_repo_ctx,
                        allowed_mirror_root=allowed_mirror_root,
                    )
                    async with snapshot_mgr:
                        mount_spec = snapshot_mgr.generate_nsjail_config()
                        whiteout_count = len(snapshot_mgr.whiteout_targets)
                        req = CLIRunRequest(
                            argv=validated.argv,
                            stdin_bytes=ctx.yaml_bytes,
                            timeout_s=timeout_s,
                            env_keys=("KANBAN_EPHEMERAL_MCP_TOKEN",),
                        )
                        result = await self.runner.run(req, mount_spec=mount_spec, env=env)
                else:
                    req = CLIRunRequest(
                        argv=validated.argv,
                        stdin_bytes=ctx.yaml_bytes,
                        timeout_s=timeout_s,
                        env_keys=("KANBAN_EPHEMERAL_MCP_TOKEN",),
                    )
                    if stop_event is not None:
                        run_task = asyncio.create_task(
                            self.runner.run(req, mount_spec=None, env=env)
                        )
                        event_task = asyncio.create_task(stop_event.wait())
                        done, _ = await asyncio.wait(
                            {run_task, event_task},
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if event_task in done:
                            if not run_task.done():
                                run_task.cancel()
                            with contextlib.suppress(asyncio.CancelledError, Exception):
                                await run_task
                            self.last_metadata = CliPipeRunMetadata(
                                argv=validated.argv,
                                exit_code=0,
                                duration_ms=(time.monotonic() - start_t) * 1000.0,
                                stdout_bytes_len=0,
                                stderr_bytes_len=0,
                                whiteout_count=0,
                            )
                            return b""
                        event_task.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await event_task
                        result = await run_task
                    else:
                        result = await self.runner.run(req, mount_spec=mount_spec, env=env)
            except CliStdoutTooLargeError as err:
                elapsed_ms = (time.monotonic() - start_t) * 1000.0
                self.last_metadata = CliPipeRunMetadata(
                    argv=validated.argv,
                    exit_code=-9,
                    duration_ms=elapsed_ms,
                    stdout_bytes_len=err.size,
                    stderr_bytes_len=0,
                    whiteout_count=whiteout_count,
                )
                if collector is not None:
                    collector.set_outcome(
                        "error",
                        is_partial=True,
                        error_code="CLI_STDOUT_TOO_LARGE",
                        duration_ms=round(elapsed_ms),
                    )
                raise
            except (TimeoutError, ProviderTimeout) as err:
                if collector is not None:
                    partial_out = getattr(err, "partial_stdout", None) or getattr(
                        err, "stdout", None
                    )
                    partial_err = getattr(err, "partial_stderr", None) or getattr(
                        err, "stderr", None
                    )
                    if isinstance(partial_out, (bytes, bytearray)):
                        partial_out = partial_out.decode("utf-8", errors="replace")
                    if isinstance(partial_err, (bytes, bytearray)):
                        partial_err = partial_err.decode("utf-8", errors="replace")
                    if isinstance(partial_out, str) and partial_out:
                        collector.record_stream("stdout", partial_out, is_partial=True)
                    if isinstance(partial_err, str) and partial_err:
                        collector.record_stream("stderr", partial_err, is_partial=True)
                    collector.set_outcome(
                        "timed_out",
                        is_partial=True,
                        error_code="GATE_TIMEOUT",
                        duration_ms=round((time.monotonic() - start_t) * 1000.0),
                    )
                msg = "GATE_TIMEOUT"
                raise GateTimeoutError(msg) from err

            # Record run metadata
            self.last_metadata = CliPipeRunMetadata(
                argv=validated.argv,
                exit_code=result.exit_code,
                duration_ms=result.duration_ms,
                stdout_bytes_len=len(result.stdout),
                stderr_bytes_len=len(result.stderr),
                whiteout_count=whiteout_count,
            )
            if collector is not None:
                collector.harness_metadata["exit_code"] = result.exit_code
                collector.harness_metadata["whiteout_count"] = whiteout_count
                if result.stdout:
                    collector.record_stream(
                        "stdout", result.stdout.decode("utf-8", errors="replace")
                    )
                if result.stderr:
                    collector.record_stream(
                        "stderr", result.stderr.decode("utf-8", errors="replace")
                    )

            # Step 4 - Enforce output limits and exit code checks
            if len(result.stdout) > MAX_STDOUT_BYTES:
                if collector is not None:
                    collector.set_outcome(
                        "error",
                        is_partial=True,
                        error_code="CLI_STDOUT_TOO_LARGE",
                        duration_ms=round(result.duration_ms),
                    )
                raise CliStdoutTooLargeError(len(result.stdout), MAX_STDOUT_BYTES)

            if result.exit_code != 0:
                has_valid_verdict = False
                if result.stdout:
                    try:
                        parse_verdict_output(result.stdout, ctx)
                        has_valid_verdict = True
                    except VerdictParseError:
                        has_valid_verdict = False

                if not has_valid_verdict:
                    raw_err = result.stderr.decode("utf-8", errors="replace")
                    scrubbed_err = scrub_text(raw_err).strip()
                    fallback_msg = f"CLI exited with exit status {result.exit_code}"
                    if collector is not None:
                        collector.set_outcome(
                            "error",
                            is_partial=True,
                            error_code="CLI_NONZERO_EXIT",
                            duration_ms=round(result.duration_ms),
                        )
                    raise CliRunnerExitError(
                        code="CLI_NONZERO_EXIT",
                        exit_code=result.exit_code,
                        detail=scrubbed_err or fallback_msg,
                    )

            if collector is not None:
                collector.set_outcome(
                    "completed",
                    is_partial=False,
                    duration_ms=round(result.duration_ms),
                )
            return result.stdout
        finally:
            env.pop("KANBAN_EPHEMERAL_MCP_TOKEN", None)
            zeroize_bytearray(token_ba)
