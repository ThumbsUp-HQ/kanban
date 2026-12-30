# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardened bare git mirror manager with strict protocol and SSRF isolation (KB-P5-19b, S14.3)."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import os
import re
import shlex
import shutil
import signal
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final, NamedTuple, NoReturn, Protocol, Self

from kanban.repos.url_policy import (
    RepoUrlRejectedError,
    ValidatedRemoteUrl,
    _is_ip_in_cidrs,
    async_validate_remote_url,
    classify_ip_address,
    validate_repo_credential,
)
from kanban.security.envelope import (
    EnvelopeDecryptError,
    KekProvider,
    SealedSecret,
    open_bound,
)
from kanban.security.scrubber import scrub_text

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence

    from database.models.repo_binding import ProjectRepoBinding

__all__ = [
    "ExecGitCommandRunner",
    "FakeGitCommandRunner",
    "GitCommandRunner",
    "GitExecutionError",
    "GitResult",
    "MirrorManager",
    "MirrorPolicy",
    "MirrorSizeLimitError",
    "MirrorTimeoutError",
    "is_dir_writable",
    "resolve_mirror_base_dir",
]

_MAX_MIRROR_SIZE_BYTES: Final[int] = 2 * 1024 * 1024 * 1024  # 2 GiB
_DEFAULT_TIMEOUT_SECONDS: Final[float] = 120.0
_COMMIT_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_SAFE_FETCH_REFSPECS: Final[tuple[str, ...]] = (
    "+refs/heads/*:refs/heads/*",
    "+refs/tags/*:refs/tags/*",
)
_ASCII_SPACE: Final[int] = 32
_ASCII_DEL: Final[int] = 127
_VIRTUAL_PROXY_PORT: Final[int] = 18080
_VIRTUAL_SSH_PORT: Final[int] = 2222
_PROXY_HEADER_MAX_BYTES: Final[int] = 8192
_PROXY_HEADER_TIMEOUT_SECONDS: Final[float] = 5.0
_UPSTREAM_CONNECT_TIMEOUT_SECONDS: Final[float] = 15.0
_RELAY_CHUNK_SIZE: Final[int] = 65536
_MAX_PORT: Final[int] = 65535
_HTTP_REQUEST_LINE_PARTS: Final[int] = 3


def is_dir_writable(path: Path) -> bool:
    """Test whether path can be created and written to by the current process UID."""
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o750)
        test_probe = path / f".probe_write_{os.getpid()}"
        test_probe.touch(exist_ok=True)
        test_probe.unlink(missing_ok=True)
    except (OSError, PermissionError):
        return False
    else:
        return True


def resolve_mirror_base_dir(override: Path | None = None) -> Path:
    """Derive default bare git mirror root with writable runtime fallback (KB-P3-AUDIT-04).

    Priority:
    1. Explicit override passed by caller.
    2. Unified STOR-03 resolver (KANBAN_REPO_MIRROR_DIR, KANBAN_GIT_MIRRORS_DIR,
       KB_GIT_MIRRORS_DIR, KB_REPO_MIRROR_DIR, KB_DATA_DIR/git-mirrors, or
       /var/lib/kanban/data/git-mirrors).
    3. /var/lib/kanban/git-mirrors (if /var/lib/kanban is writable).
    4. Runtime writable fallback when standard container paths are read-only on host:
       <tempdir>/kanban-git-mirrors.
    """
    from kanban.storage_contracts import resolve_git_mirrors_dir  # noqa: PLC0415

    # CASCADING CONTRACT [STOR-03]: Shared bare git mirror cache across kanban-api & agent-runtime.
    if override is not None:
        return override

    configured_dir = resolve_git_mirrors_dir()
    if is_dir_writable(configured_dir):
        return configured_dir

    standard_dir = Path("/var/lib/kanban/git-mirrors")
    if is_dir_writable(standard_dir):
        return standard_dir

    fallback = Path(tempfile.gettempdir()) / "kanban-git-mirrors"
    fallback.mkdir(parents=True, exist_ok=True, mode=0o750)
    return fallback


_MIRROR_LOCKS: dict[tuple[str, str], asyncio.Lock] = {}


class GitResult(NamedTuple):
    """Result of a git command execution."""

    returncode: int
    stdout: str
    stderr: str


class GitCommandRunner(Protocol):
    """Protocol for executing git commands with argv and replaced environment."""

    async def run(
        self,
        argv: Sequence[str],
        env: Mapping[str, str],
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    ) -> GitResult:
        """Execute command returning GitResult or raising timeout."""
        ...


class ExecGitCommandRunner:
    """Production git command runner using asyncio.create_subprocess_exec (never shell)."""

    async def run(
        self,
        argv: Sequence[str],
        env: Mapping[str, str],
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    ) -> GitResult:
        """Run git process inside a separate process group with hard deadline."""
        proc = await asyncio.create_subprocess_exec(
            *argv,
            env=dict(env),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,  # Create process group for clean killpg
        )
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(),
                timeout=timeout_seconds,
            )
            return GitResult(
                returncode=proc.returncode if proc.returncode is not None else 0,
                stdout=stdout_bytes.decode("utf-8", errors="replace"),
                stderr=stderr_bytes.decode("utf-8", errors="replace"),
            )
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError, OSError):
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            raise


class FakeGitCommandRunner:
    """Test git runner capturing exact argv/env calls and returning scripted responses."""

    def __init__(self, responses: list[GitResult] | None = None) -> None:
        """Initialize with empty call log and optional scripted responses."""
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        self.responses: list[GitResult] = list(responses or [])
        self.default_response: GitResult = GitResult(
            returncode=0,
            stdout="0123456789abcdef0123456789abcdef01234567\n",
            stderr="",
        )
        self.raise_timeout: bool = False

    async def run(
        self,
        argv: Sequence[str],
        env: Mapping[str, str],
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    ) -> GitResult:
        """Record invocation and return queued response or default."""
        del timeout_seconds
        self.calls.append((list(argv), dict(env)))
        if self.raise_timeout:
            msg = "Execution exceeded 120s timeout"
            raise TimeoutError(msg)
        if self.responses:
            return self.responses.pop(0)
        return self.default_response


class MirrorPolicy:
    """Security policy controlling file protocol allowance."""

    def __init__(
        self,
        allow_file_protocol: bool = False,  # noqa: FBT001, FBT002
    ) -> None:
        """Initialize policy. True is only constructible in tests."""
        self._allow_file_protocol = allow_file_protocol

    @property
    def allow_file_protocol(self) -> bool:
        """Whether file:// protocol is permitted for local test bare repos."""
        return self._allow_file_protocol


class MirrorSizeLimitError(RuntimeError):
    """Raised when repository mirror exceeds 2 GiB threshold."""


class MirrorTimeoutError(RuntimeError):
    """Raised when git operation exceeds 120s timeout limit."""


class GitExecutionError(RuntimeError):
    """Raised when git command exits with non-zero status."""


def _reject_pinned_ip(reason: str, detail: str) -> NoReturn:
    """Raise RepoUrlRejectedError with structured reason and detail."""
    raise RepoUrlRejectedError(reason, detail)


def _validate_default_ref(default_ref: str) -> str:
    """Validate binding default_ref against option injection, control chars, and refs/replace."""
    if not default_ref or not default_ref.strip():
        _reject_pinned_ip("INVALID_DEFAULT_REF", "default_ref cannot be empty")
    clean_ref = default_ref.strip()
    if clean_ref.startswith("-"):
        _reject_pinned_ip(
            "INVALID_DEFAULT_REF",
            "Leading option characters in default_ref are rejected",
        )
    if any(ch.isspace() or ord(ch) < _ASCII_SPACE or ord(ch) == _ASCII_DEL for ch in clean_ref):
        _reject_pinned_ip(
            "INVALID_DEFAULT_REF",
            "Whitespace or control characters in default_ref are rejected",
        )
    lowered = clean_ref.lower()
    if lowered == "refs/replace" or lowered.startswith("refs/replace/"):
        _reject_pinned_ip("INVALID_DEFAULT_REF", "refs/replace references are forbidden")
    return clean_ref


def _ensure_pinned_ip_allowed(
    pinned_ip: str,
    *,
    allowed_git_cidrs: Sequence[str] | None,
    air_gap_mode: bool,
) -> str:
    """Re-verify pinned IP against SSRF and air-gap rules immediately prior to dialing."""
    try:
        ip_obj = ipaddress.ip_address(pinned_ip)
    except ValueError:
        _reject_pinned_ip("INVALID_RESOLVED_IP", f"Invalid pinned IP address: {pinned_ip}")

    cidrs = list(allowed_git_cidrs or [])
    is_allowed = _is_ip_in_cidrs(ip_obj, cidrs)
    if air_gap_mode and not is_allowed:
        _reject_pinned_ip(
            "AIR_GAP_HOST_NOT_ALLOWED",
            f"Pinned IP ({pinned_ip}) is not in allowed_git_cidrs under air-gap mode",
        )
    if not is_allowed:
        risk = classify_ip_address(ip_obj)
        if risk:
            _reject_pinned_ip(risk, f"Pinned IP {pinned_ip} is forbidden")
    return str(ip_obj)


def _parse_connect_authority(authority: str) -> tuple[str, int] | None:
    """Parse HTTP CONNECT authority (host:port or [ipv6]:port)."""
    if authority.startswith("["):
        end_bracket = authority.find("]")
        if end_bracket == -1 or len(authority) <= end_bracket + 2:
            return None
        if authority[end_bracket + 1] != ":":
            return None
        host = authority[1:end_bracket]
        port_str = authority[end_bracket + 2 :]
    else:
        if ":" not in authority:
            return None
        host, port_str = authority.rsplit(":", 1)

    if not host or not port_str.isdigit():
        return None
    port = int(port_str)
    if port < 1 or port > _MAX_PORT:
        return None
    return host, port


async def _pipe_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Copy bytes from reader to writer until EOF or disconnect."""
    try:
        while True:
            chunk = await reader.read(_RELAY_CHUNK_SIZE)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (OSError, asyncio.CancelledError):
        return
    finally:
        with contextlib.suppress(OSError):
            if writer.can_write_eof():
                writer.write_eof()


async def _close_writer_quietly(writer: asyncio.StreamWriter) -> None:
    """Close an asyncio StreamWriter and suppress teardown transport errors."""
    with contextlib.suppress(OSError, Exception):
        writer.close()
        await writer.wait_closed()


async def _relay_bidirectional(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
) -> None:
    """Relay traffic bidirectionally until both streams reach EOF or disconnect."""
    t_up = asyncio.create_task(_pipe_stream(client_reader, upstream_writer))
    t_down = asyncio.create_task(_pipe_stream(upstream_reader, client_writer))
    try:
        await asyncio.gather(t_up, t_down, return_exceptions=True)
    except asyncio.CancelledError:
        for task in (t_up, t_down):
            task.cancel()
        await asyncio.gather(t_up, t_down, return_exceptions=True)
        raise
    finally:
        await _close_writer_quietly(upstream_writer)
        await _close_writer_quietly(client_writer)


@dataclass(frozen=True, slots=True)
class _PinnedTunnelTarget:
    """Immutable pinned-IP destination and policy parameters for loopback relays."""

    pinned_ip: str
    target_port: int
    allowed_git_cidrs: Sequence[str] | None
    air_gap_mode: bool


def _validate_connect_head(raw_head: bytes, expected_host: str, expected_port: int) -> str | None:
    """Validate HTTP CONNECT request head; return HTTP error status line or None if valid."""
    if len(raw_head) > _PROXY_HEADER_MAX_BYTES:
        return "431 Request Header Fields Too Large"

    first_line = raw_head.split(b"\r\n", 1)[0].decode("ascii", errors="replace").strip()
    parts = first_line.split(" ")
    if len(parts) != _HTTP_REQUEST_LINE_PARTS or not parts[2].upper().startswith("HTTP/1."):
        return "400 Bad Request"

    method, authority, _version = parts
    if method.upper() != "CONNECT":
        return "405 Method Not Allowed"

    parsed_auth = _parse_connect_authority(authority)
    if parsed_auth is None:
        return "400 Bad Request"

    req_host, req_port = parsed_auth
    if req_host.rstrip(".").lower() != expected_host or req_port != expected_port:
        return "403 Forbidden"

    return None


class _PinnedRelayBase:
    """Loopback TCP relay base bound only on 127.0.0.1 and targeting a pinned IP."""

    def __init__(
        self,
        target: _PinnedTunnelTarget,
        *,
        bind_socket: bool,
        virtual_port: int,
    ) -> None:
        self.pinned_ip = target.pinned_ip
        self.target_port = target.target_port
        self.allowed_git_cidrs = target.allowed_git_cidrs
        self.air_gap_mode = target.air_gap_mode
        self.bind_socket = bind_socket
        self.listen_port = virtual_port
        self._server: asyncio.AbstractServer | None = None
        self._active_tasks: set[asyncio.Task[None]] = set()

    async def __aenter__(self) -> Self:
        self.pinned_ip = _ensure_pinned_ip_allowed(
            self.pinned_ip,
            allowed_git_cidrs=self.allowed_git_cidrs,
            air_gap_mode=self.air_gap_mode,
        )
        if self.bind_socket:
            self._server = await asyncio.start_server(
                self._accept_client,
                host="127.0.0.1",
                port=0,
            )
            sockets = self._server.sockets
            if not sockets:  # pragma: no cover - defensive kernel invariant
                msg = "Loopback relay server failed to bind an ephemeral port"
                raise OSError(msg)
            self.listen_port = int(sockets[0].getsockname()[1])
        return self

    async def __aexit__(self, *_exc: object) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(OSError, Exception):
                await self._server.wait_closed()
        for task in list(self._active_tasks):
            task.cancel()
        for task in list(self._active_tasks):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._active_tasks.clear()

    def _accept_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        task = asyncio.create_task(self.handle_client(reader, writer))
        self._active_tasks.add(task)
        task.add_done_callback(self._active_tasks.discard)

    async def handle_client(
        self,
        _reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:  # pragma: no cover - overridden by subclasses
        await _close_writer_quietly(writer)


class _PinnedHttpConnectProxy(_PinnedRelayBase):
    """Local HTTP CONNECT proxy forcing git HTTPS egress to the validated pinned IP."""

    def __init__(
        self,
        target: _PinnedTunnelTarget,
        *,
        expected_host: str,
        bind_socket: bool,
    ) -> None:
        super().__init__(
            target,
            bind_socket=bind_socket,
            virtual_port=_VIRTUAL_PROXY_PORT,
        )
        self.expected_host = expected_host.rstrip(".").lower()

    async def _send_error(self, writer: asyncio.StreamWriter, status_line: str) -> None:
        with contextlib.suppress(OSError):
            writer.write(f"HTTP/1.1 {status_line}\r\nConnection: close\r\n\r\n".encode("ascii"))
            await writer.drain()
        await _close_writer_quietly(writer)

    async def handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Accept HTTP CONNECT for expected host:port and tunnel strictly to pinned_ip."""
        try:
            raw_head = await asyncio.wait_for(
                reader.readuntil(b"\r\n\r\n"),
                timeout=_PROXY_HEADER_TIMEOUT_SECONDS,
            )
        except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
            await self._send_error(writer, "400 Bad Request")
            return

        err_status = _validate_connect_head(raw_head, self.expected_host, self.target_port)
        if err_status is not None:
            await self._send_error(writer, err_status)
            return

        try:
            validated_ip = _ensure_pinned_ip_allowed(
                self.pinned_ip,
                allowed_git_cidrs=self.allowed_git_cidrs,
                air_gap_mode=self.air_gap_mode,
            )
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(host=validated_ip, port=self.target_port),
                timeout=_UPSTREAM_CONNECT_TIMEOUT_SECONDS,
            )
        except RepoUrlRejectedError:
            await self._send_error(writer, "403 Forbidden")
            return
        except (OSError, TimeoutError):
            await self._send_error(writer, "502 Bad Gateway")
            return

        try:
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
        except OSError:
            await _close_writer_quietly(upstream_writer)
            await _close_writer_quietly(writer)
            return

        await _relay_bidirectional(reader, writer, upstream_reader, upstream_writer)


class _PinnedTcpForwarder(_PinnedRelayBase):
    """Local TCP forwarder forcing SSH egress strictly through the validated pinned IP."""

    def __init__(
        self,
        target: _PinnedTunnelTarget,
        *,
        bind_socket: bool,
    ) -> None:
        super().__init__(
            target,
            bind_socket=bind_socket,
            virtual_port=_VIRTUAL_SSH_PORT,
        )

    async def handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Forward accepted SSH client connection strictly to pinned_ip."""
        try:
            validated_ip = _ensure_pinned_ip_allowed(
                self.pinned_ip,
                allowed_git_cidrs=self.allowed_git_cidrs,
                air_gap_mode=self.air_gap_mode,
            )
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(host=validated_ip, port=self.target_port),
                timeout=_UPSTREAM_CONNECT_TIMEOUT_SECONDS,
            )
        except (RepoUrlRejectedError, OSError, TimeoutError):
            await _close_writer_quietly(writer)
            return

        await _relay_bidirectional(reader, writer, upstream_reader, upstream_writer)


def _build_pinned_ssh_command(
    *,
    cred_file: Path | None,
    known_hosts_file: Path,
    local_port: int,
    host_key_alias: str,
) -> str:
    """Build hardened SSH command pinned to local loopback forwarder (zero SSH DNS)."""
    parts = ["ssh", "-F", "/dev/null"]
    if cred_file is not None:
        parts.extend(["-i", shlex.quote(str(cred_file))])
    parts.extend(
        [
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            f"UserKnownHostsFile={shlex.quote(str(known_hosts_file))}",
            "-o",
            "HostName=127.0.0.1",
            "-o",
            f"Port={local_port}",
            "-o",
            f"HostKeyAlias={shlex.quote(host_key_alias)}",
            "-o",
            "ProxyCommand=none",
        ]
    )
    return " ".join(parts)


@dataclass
class MirrorManager:
    """Manages hardened read-only bare Git mirrors for projects (KB-P5-19b, S14.3)."""

    base_dir: Path = field(default_factory=resolve_mirror_base_dir)
    policy: MirrorPolicy | None = None
    runner: GitCommandRunner | None = None
    kek_provider: KekProvider | None = None
    use_pinned_tunnel: bool | None = None

    def __post_init__(self) -> None:
        """Initialize default policy and command runner if unset."""
        if self.policy is None:
            self.policy = MirrorPolicy(allow_file_protocol=False)
        if self.runner is None:
            self.runner = ExecGitCommandRunner()

    def mirror_path(self, binding: ProjectRepoBinding) -> Path:
        """Derive absolute mirror path for binding: <base_dir>/<workspace_id>/<binding_id>.git."""
        return self.base_dir / str(binding.workspace_id) / f"{binding.id}.git"

    def _build_base_argv(self) -> list[str]:
        """Construct the hardened common git argv prefix."""
        allow_file = self.policy.allow_file_protocol if self.policy else False
        return [
            "git",
            "--no-replace-objects",
            "-c",
            "http.followRedirects=false",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            f"protocol.file.allow={'always' if allow_file else 'never'}",
            "-c",
            "protocol.ext.allow=never",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "submodule.recurse=false",
            "-c",
            "transfer.fsckObjects=true",
        ]

    def _build_env(
        self,
        tmp_dir: str,
        *,
        extra_env: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        """Construct replaced (not inherited) environment dictionary."""
        allow_file = self.policy.allow_file_protocol if self.policy else False
        env = {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "https:ssh:file" if allow_file else "https:ssh",
            "HOME": tmp_dir,
            "PATH": "/usr/bin:/bin",
        }
        if extra_env:
            env.update(extra_env)
        return env

    def _calculate_dir_size(self, path: Path) -> int:
        """Compute recursive disk usage of directory in bytes."""
        if not path.exists():
            return 0
        total = 0
        for entry in path.rglob("*"):
            if entry.is_file() and not entry.is_symlink():
                total += entry.stat().st_size
        return total

    async def clone_or_fetch(
        self,
        binding: ProjectRepoBinding,
        *,
        allowed_git_cidrs: Sequence[str] | None = None,
        air_gap_mode: bool = False,
        pinned_ip: str | None = None,
        resolver: Callable[[str], Sequence[str] | Awaitable[Sequence[str]]] | None = None,
    ) -> None:
        """Serialize clone/fetch per mirror via an asyncio.Lock, then run it."""
        key = (str(binding.workspace_id), str(binding.id))
        lock = _MIRROR_LOCKS.setdefault(key, asyncio.Lock())
        async with lock:
            await self._clone_or_fetch_locked(
                binding,
                allowed_git_cidrs=allowed_git_cidrs,
                air_gap_mode=air_gap_mode,
                pinned_ip=pinned_ip,
                resolver=resolver,
            )

    async def _clone_or_fetch_locked(  # noqa: C901, PLR0912, PLR0915
        self,
        binding: ProjectRepoBinding,
        *,
        allowed_git_cidrs: Sequence[str] | None = None,
        air_gap_mode: bool = False,
        pinned_ip: str | None = None,
        resolver: Callable[[str], Sequence[str] | Awaitable[Sequence[str]]] | None = None,
    ) -> None:
        """Clone bare mirror or fetch updates under strict sandbox isolation."""
        clean_default_ref = _validate_default_ref(binding.default_ref)
        allow_file = self.policy.allow_file_protocol if self.policy else False
        validated: ValidatedRemoteUrl | None = None
        dns_resolver: Callable[[str], Sequence[str] | Awaitable[Sequence[str]]] | None = (
            (lambda _h: [pinned_ip]) if pinned_ip else resolver
        )
        if not (allow_file and binding.remote_url.startswith("file://")):
            validated = await async_validate_remote_url(
                binding.remote_url,
                allowed_git_cidrs=allowed_git_cidrs,
                air_gap_mode=air_gap_mode,
                resolver=dns_resolver,
            )

        target_path = self.mirror_path(binding)
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
            with contextlib.suppress(OSError):
                target_path.parent.chmod(0o750)
        except (OSError, PermissionError):
            fallback_base = Path(tempfile.gettempdir()) / "kanban-git-mirrors"
            fallback_base.mkdir(parents=True, exist_ok=True, mode=0o750)
            self.base_dir = fallback_base
            target_path = self.mirror_path(binding)
            target_path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
            with contextlib.suppress(OSError):
                target_path.parent.chmod(0o750)

        # Decrypt credential if present into a mutable bytearray
        decrypted_ba: bytearray | None = None
        if binding.credential_ciphertext and binding.credential_dek_kid and self.kek_provider:
            try:
                ct = binding.credential_ciphertext
                wrapped_len = int.from_bytes(ct[:2], "big")
                wrapped_dek = ct[2 : 2 + wrapped_len]
                enc_blob = ct[2 + wrapped_len :]
                sealed = SealedSecret(
                    encrypted_secret_blob=enc_blob,
                    wrapped_dek=wrapped_dek,
                    dek_kid=binding.credential_dek_kid,
                )
                aad = f"kanban/repo-binding/v1|{binding.id}|{binding.project_id}".encode()
                decrypted_ba = open_bound(sealed, aad, self.kek_provider)
            except (EnvelopeDecryptError, Exception) as exc:
                binding.last_fetch_error = scrub_text(f"CREDENTIAL_DECRYPT_FAILED: {exc}")
                raise

        with tempfile.TemporaryDirectory() as tmp_dir:
            cred_file: Path | None = None
            known_hosts_file: Path | None = None
            extra_c_flags: list[str] = []

            try:
                runner = self.runner or ExecGitCommandRunner()
                bind_tunnel = (
                    self.use_pinned_tunnel
                    if self.use_pinned_tunnel is not None
                    else isinstance(runner, ExecGitCommandRunner)
                )
                effective_pinned_ip = pinned_ip or (validated.pinned_ip if validated else None)

                async with contextlib.AsyncExitStack() as egress_stack:
                    if validated and validated.scheme == "https" and effective_pinned_ip:
                        tunnel_target = _PinnedTunnelTarget(
                            pinned_ip=effective_pinned_ip,
                            target_port=validated.port,
                            allowed_git_cidrs=allowed_git_cidrs,
                            air_gap_mode=air_gap_mode,
                        )
                        proxy = await egress_stack.enter_async_context(
                            _PinnedHttpConnectProxy(
                                tunnel_target,
                                expected_host=validated.host,
                                bind_socket=bind_tunnel,
                            )
                        )
                        extra_c_flags.extend(
                            ["-c", f"http.proxy=http://127.0.0.1:{proxy.listen_port}"]
                        )

                    is_ssh = validated is not None and validated.scheme == "ssh"
                    https_cred_env: dict[str, str] = {}
                    if decrypted_ba is not None:
                        try:
                            raw_cred = decrypted_ba.decode("utf-8", errors="strict")
                        except UnicodeDecodeError:
                            detail = "Decrypted credential is not valid UTF-8"
                            reason_bad_cred = "INVALID_CREDENTIAL"
                            raise RepoUrlRejectedError(reason_bad_cred, detail) from None
                        clean_cred = validate_repo_credential(raw_cred, is_ssh=is_ssh)
                        if is_ssh:
                            cred_file = Path(tmp_dir) / "id_deploy"
                            flags = (
                                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                            )
                            fd = os.open(str(cred_file), flags, 0o600)
                            try:
                                os.fchmod(fd, 0o600)
                                payload = bytes(decrypted_ba)
                                written = 0
                                while written < len(payload):
                                    written += os.write(fd, payload[written:])
                            finally:
                                os.close(fd)
                        else:
                            # Pass Bearer token via GIT_CONFIG_* env vars instead of
                            # interpolating into an INI include.path file (SEC-CNTWEB-006).
                            https_cred_env = {
                                "GIT_CONFIG_COUNT": "1",
                                "GIT_CONFIG_KEY_0": "http.extraHeader",
                                "GIT_CONFIG_VALUE_0": f"Authorization: Bearer {clean_cred}",
                            }

                    if is_ssh:
                        if validated is None or not effective_pinned_ip:
                            reason_ssh = "SSH_HARDENING_REQUIRED"
                            detail_ssh = "SSH repository requires validated host and pinned IP"
                            raise RepoUrlRejectedError(reason_ssh, detail_ssh)
                        known_hosts_file = Path(tmp_dir) / "known_hosts"
                        known_hosts_file.touch(mode=0o600)
                        admin_known_hosts = getattr(binding, "ssh_known_hosts", None)
                        if isinstance(admin_known_hosts, str) and admin_known_hosts.strip():
                            known_hosts_file.write_text(
                                admin_known_hosts.strip() + "\n",
                                encoding="utf-8",
                            )
                        known_hosts_file.chmod(0o600)

                        ssh_target = _PinnedTunnelTarget(
                            pinned_ip=effective_pinned_ip,
                            target_port=validated.port,
                            allowed_git_cidrs=allowed_git_cidrs,
                            air_gap_mode=air_gap_mode,
                        )
                        forwarder = await egress_stack.enter_async_context(
                            _PinnedTcpForwarder(
                                ssh_target,
                                bind_socket=bind_tunnel,
                            )
                        )
                        ssh_cmd = _build_pinned_ssh_command(
                            cred_file=cred_file,
                            known_hosts_file=known_hosts_file,
                            local_port=forwarder.listen_port,
                            host_key_alias=validated.host,
                        )
                        extra_c_flags.extend(["-c", f"core.sshCommand={ssh_cmd}"])

                    base_env = self._build_env(tmp_dir)
                    clone_env = self._build_env(tmp_dir, extra_env=https_cred_env)
                    is_existing_mirror = (target_path / "HEAD").exists()
                    if is_existing_mirror:
                        replace_dir = target_path / "refs" / "replace"
                        if replace_dir.is_symlink() or replace_dir.is_file():
                            replace_dir.unlink(missing_ok=True)
                        elif replace_dir.is_dir():
                            shutil.rmtree(replace_dir, ignore_errors=True)

                    fetch_url = validated.normalized_url if validated else binding.remote_url
                    if not is_existing_mirror:
                        init_argv = [
                            *self._build_base_argv(),
                            "init",
                            "--bare",
                            "--",
                            str(target_path),
                        ]
                        try:
                            init_res = await runner.run(
                                init_argv, base_env, timeout_seconds=_DEFAULT_TIMEOUT_SECONDS
                            )
                        except TimeoutError:
                            shutil.rmtree(target_path, ignore_errors=True)
                            binding.last_fetch_error = "MIRROR_TIMEOUT"
                            msg_timeout = "Git operation timed out after 120s"
                            raise MirrorTimeoutError(msg_timeout) from None
                        if init_res.returncode != 0:
                            shutil.rmtree(target_path, ignore_errors=True)
                            err_snip = init_res.stderr.strip()[:200]
                            binding.last_fetch_error = scrub_text(
                                f"GIT_EXIT_{init_res.returncode}: {err_snip}"
                            )
                            msg_err = scrub_text(f"Git command failed: {init_res.stderr.strip()}")
                            raise GitExecutionError(msg_err)

                    argv = [
                        *self._build_base_argv(),
                        *extra_c_flags,
                        f"--git-dir={target_path}",
                        "fetch",
                        "--prune",
                        "--no-tags",
                        "--",
                        fetch_url,
                        *_SAFE_FETCH_REFSPECS,
                    ]

                    try:
                        res = await runner.run(
                            argv, clone_env, timeout_seconds=_DEFAULT_TIMEOUT_SECONDS
                        )
                    except TimeoutError:
                        if not is_existing_mirror:
                            shutil.rmtree(target_path, ignore_errors=True)
                        binding.last_fetch_error = "MIRROR_TIMEOUT"
                        msg_timeout = "Git operation timed out after 120s"
                        raise MirrorTimeoutError(msg_timeout) from None
                    finally:
                        https_cred_env.clear()
                        clone_env.pop("GIT_CONFIG_VALUE_0", None)

                if res.returncode != 0:
                    if not is_existing_mirror:
                        shutil.rmtree(target_path, ignore_errors=True)
                    err_snip = res.stderr.strip()[:200]
                    binding.last_fetch_error = scrub_text(f"GIT_EXIT_{res.returncode}: {err_snip}")
                    msg_err = scrub_text(f"Git command failed: {res.stderr.strip()}")
                    raise GitExecutionError(msg_err)

                # 2 GiB mirror size enforcement
                current_size = self._calculate_dir_size(target_path)
                if current_size > _MAX_MIRROR_SIZE_BYTES:
                    shutil.rmtree(target_path, ignore_errors=True)
                    binding.last_fetch_error = "MIRROR_SIZE_LIMIT"
                    msg_size = "Mirror exceeded 2 GiB limit; removed"
                    raise MirrorSizeLimitError(msg_size)

                # Resolve head commit for default_ref
                rev_argv = [
                    *self._build_base_argv(),
                    f"--git-dir={target_path}",
                    "rev-parse",
                    "--verify",
                    "--end-of-options",
                    f"{clean_default_ref}^{{commit}}",
                ]
                rev_res = await runner.run(
                    rev_argv, base_env, timeout_seconds=_DEFAULT_TIMEOUT_SECONDS
                )
                if rev_res.returncode == 0:
                    commit_hash = rev_res.stdout.strip()
                    if _COMMIT_RE.match(commit_hash):
                        binding.last_fetched_commit = commit_hash

                binding.last_fetch_error = None
                with contextlib.suppress(OSError):
                    target_path.chmod(0o750)

            finally:
                if cred_file and cred_file.exists():
                    fsize = cred_file.stat().st_size
                    cred_file.write_bytes(b"\x00" * fsize)
                    cred_file.unlink(missing_ok=True)
                if known_hosts_file and known_hosts_file.exists():
                    known_hosts_file.unlink(missing_ok=True)
                if decrypted_ba is not None:
                    for i in range(len(decrypted_ba)):
                        decrypted_ba[i] = 0
