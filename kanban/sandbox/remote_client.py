# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Fail-closed remote Tier B sandbox client (KAN-868).

``RemoteSandboxTierBRunner`` satisfies the ``TierBRunner`` protocol by forwarding each
Tier B job to an isolated ``kanban.sandbox.worker`` over the worker's length-prefixed JSON
frame protocol (4-byte big-endian length + UTF-8 JSON object), via a TCP ``host:port`` or a
``unix:/absolute/path`` endpoint taken from ``KANBAN_SANDBOX_ADDR``.

Rules of engagement:

* One fresh connection per request; every connect, write, and read is bounded by a timeout.
* The worker's response frame length is validated against ``MAX_RESPONSE_FRAME_BYTES``
  BEFORE any body bytes are read, so a hostile or buggy peer cannot force allocation.
* Fail closed: unreachable, timed out, oversize, truncated, or malformed replies raise
  ``SandboxUnavailableError`` (HTTP 503 ``SANDBOX_UNAVAILABLE``). There is NO local
  fallback; the web process never executes untrusted scripts itself.
* Deterministic worker verdicts map onto ``ScriptTimeoutError``,
  ``ScriptOutputTooLargeError`` and ``SandboxExecutionError``.
* Egress policy, tokens and ASGI apps are never serialized to the wire; secrets are never
  placed in reprs, exception details or log lines.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import errno
import ipaddress
import json
import logging
import math
import os
import re
import stat
import struct
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final, Literal, NamedTuple

from kanban.sandbox.nsjail_runner import (
    SandboxExecutionError,
    ScriptOutputTooLargeError,
    ScriptTimeoutError,
)
from kanban.sandbox.probe import SandboxUnavailableError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from kanban.sandbox.egress_proxy import EgressProxyPolicy

logger = logging.getLogger(__name__)

SANDBOX_ADDR_ENV_VAR: Final[str] = "KANBAN_SANDBOX_ADDR"
SANDBOX_TCP_ADDR_ENV_VAR: Final[str] = "KANBAN_SANDBOX_TCP_ADDR"

# Frame caps mirrored from kanban.sandbox.worker (parity enforced by unit tests).
MAX_REQUEST_FRAME_BYTES: Final[int] = 262_144  # 256 KiB
MAX_RESPONSE_FRAME_BYTES: Final[int] = 131_072  # 128 KiB
MAX_STDOUT_BYTES: Final[int] = 65_536  # 64 KiB
MAX_TIER_B_TIMEOUT_MS: Final[int] = 3_000
MAX_CLIENT_TIMEOUT_MS: Final[int] = MAX_TIER_B_TIMEOUT_MS
MAX_CLIENT_TIMEOUT_S: Final[float] = 300.0
HEADER_STRUCT: Final[struct.Struct] = struct.Struct(">I")

DEFAULT_CONNECT_TIMEOUT_S: Final[float] = 2.0
DEFAULT_IO_TIMEOUT_S: Final[float] = 5.0
_ERROR_DETAIL_MAX_CHARS: Final[int] = 512
_ERROR_CODE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9_]{1,64}$")
_HOSTNAME_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)
_UNAVAILABLE_CODE: Final[str] = "SANDBOX_UNAVAILABLE"
_MAX_PORT_DIGITS: Final[int] = 5
_CODE_PAYLOAD_TOO_LARGE: Final[str] = "PAYLOAD_TOO_LARGE"
_MAX_PORT: Final[int] = 65_535
_MSG_INVALID_FRAME: Final[str] = "Sandbox worker returned an invalid response frame"
_MSG_UNREACHABLE: Final[str] = "Sandbox worker is unreachable or timed out"
_MSG_MALFORMED: Final[str] = "Sandbox worker returned a malformed response"
_MSG_MALFORMED_ERROR: Final[str] = "Sandbox worker returned a malformed error reply"
_MSG_REPORTED_UNAVAILABLE: Final[str] = "Sandbox worker reports sandbox unavailable"
_UNIX_PREFIX: Final[str] = "unix:"
_STANDALONE_MODES: Final[frozenset[str]] = frozenset({"standalone"})
_TRUE_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})


def _resolve_deployment_mode(env: Mapping[str, str]) -> str:
    """Resolve effective deployment mode, defaulting unset/blank to 'production'."""
    for env_key in ("KB_DEPLOYMENT_MODE", "KANBAN_DEPLOYMENT_MODE"):
        raw = (env.get(env_key) or "").strip().lower()
        if raw:
            return raw
    return "production"


def _is_loopback_host(host: str | None) -> bool:
    """Return True if host is localhost or a loopback IP literal (127.0.0.0/8 or ::1)."""
    if not host:
        return False
    cleaned = host.strip().lower()
    if cleaned == "localhost":
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def _validate_unix_socket_owner(st: os.stat_result) -> None:
    """Verify Unix socket owner UID is root or current process UID."""
    if not hasattr(os, "geteuid"):
        return
    uid = os.geteuid()
    if uid == 0 and st.st_uid != 0:
        msg = "Sandbox Unix socket must be owned by root"
        raise PermissionError(msg)
    if uid != 0 and st.st_uid not in (uid, 0):
        msg = "Sandbox Unix socket owner UID mismatch"
        raise PermissionError(msg)


def _validate_unix_socket_path(sock_path: str) -> None:
    """Enforce lstat, non-symlink safe ancestors, socket type, owner, and mode checks."""
    p = Path(sock_path)
    for ancestor in reversed(p.parents):
        if str(ancestor) == "/":
            continue
        anc_st = os.lstat(ancestor)
        if stat.S_ISLNK(anc_st.st_mode) or not stat.S_ISDIR(anc_st.st_mode):
            msg = "Sandbox Unix socket parent path must not be a symlink"
            raise OSError(errno.ELOOP, msg)
        anc_mode = stat.S_IMODE(anc_st.st_mode)
        if (anc_mode & 0o022) and not (anc_mode & stat.S_ISVTX):
            msg = (
                "Sandbox Unix socket parent directory is group- or world-writable "
                "without sticky bit"
            )
            raise PermissionError(msg)

    st = os.lstat(sock_path)
    if stat.S_ISLNK(st.st_mode):
        msg = "Sandbox Unix socket must not be a symlink"
        raise OSError(errno.ELOOP, msg)
    if not stat.S_ISSOCK(st.st_mode):
        msg = "Sandbox endpoint path is not a Unix domain socket"
        raise OSError(errno.ENOTSOCK, msg)
    if stat.S_IMODE(st.st_mode) & 0o022:
        msg = "Sandbox Unix socket permissions are too permissive"
        raise PermissionError(msg)
    _validate_unix_socket_owner(st)


class SandboxEndpoint(NamedTuple):
    """Validated sandbox worker endpoint (TCP host/port or Unix socket path)."""

    kind: Literal["tcp", "unix"]
    host: str | None = None
    port: int | None = None
    path: str | None = None


def parse_tcp_addr(addr: str) -> tuple[str, int]:
    """Strictly parse ``host:port`` or ``[ipv6]:port`` into ``(host, port)``.

    Rejects empty hosts (which would imply all interfaces), malformed hosts, whitespace,
    and ports outside 1..65535. ``0.0.0.0`` and ``::`` are accepted only when written
    explicitly. Raises ``ValueError`` without echoing the raw input.
    """
    if not addr or addr != addr.strip():
        msg = "TCP address must be a non-empty host:port string without surrounding whitespace"
        raise ValueError(msg)
    if addr.startswith("["):
        host_part, sep, port_part = addr[1:].partition("]:")
        if not sep:
            msg = "Bracketed IPv6 TCP address must look like [host]:port"
            raise ValueError(msg)
        try:
            ipaddress.IPv6Address(host_part)
        except ValueError as exc:
            msg = "TCP address host is not a valid IPv6 literal"
            raise ValueError(msg) from exc
        host = host_part
    else:
        host, sep, port_part = addr.rpartition(":")
        if not sep or not host or ":" in host:
            msg = "TCP address must look like host:port (IPv6 literals require brackets)"
            raise ValueError(msg)
        try:
            ipaddress.IPv4Address(host)
        except ValueError as exc:
            if not _HOSTNAME_RE.fullmatch(host):
                msg = "TCP address host is neither a valid IPv4 literal nor a hostname"
                raise ValueError(msg) from exc
    if not (port_part.isascii() and port_part.isdigit()) or len(port_part) > _MAX_PORT_DIGITS:
        msg = "TCP address port must be a decimal integer"
        raise ValueError(msg)
    port = int(port_part)
    if not 1 <= port <= _MAX_PORT:
        msg = "TCP address port must be between 1 and 65535"
        raise ValueError(msg)
    return host, port


def parse_sandbox_endpoint(addr: str) -> SandboxEndpoint:
    """Parse ``KANBAN_SANDBOX_ADDR``: ``host:port`` or ``unix:/absolute/path``."""
    if addr.startswith(_UNIX_PREFIX):
        raw_path = addr[len(_UNIX_PREFIX) :]
        if (
            not raw_path.startswith("/")
            or "\x00" in raw_path
            or raw_path != raw_path.strip()
            or ".." in PurePosixPath(raw_path).parts
            or raw_path.endswith("/")
        ):
            msg = "unix: sandbox address must be a clean absolute socket path"
            raise ValueError(msg)
        return SandboxEndpoint(kind="unix", path=raw_path)
    host, port = parse_tcp_addr(addr)
    return SandboxEndpoint(kind="tcp", host=host, port=port)


def _bounded(text: object) -> str:
    """Return a bounded, printable single-line excerpt of untrusted worker text."""
    raw = text if isinstance(text, str) else ""
    cleaned = "".join(ch if ch.isprintable() else " " for ch in raw)
    return cleaned[:_ERROR_DETAIL_MAX_CHARS]


def _unavailable(detail: str) -> SandboxUnavailableError:
    return SandboxUnavailableError(error_code=_UNAVAILABLE_CODE, detail=detail)


class RemoteSandboxTierBRunner:
    """TierBRunner that delegates execution to a remote isolated sandbox worker."""

    def __init__(
        self,
        addr: str,
        *,
        connect_timeout_s: float = DEFAULT_CONNECT_TIMEOUT_S,
        io_timeout_s: float = DEFAULT_IO_TIMEOUT_S,
        allow_non_loopback_tcp: bool | None = None,
    ) -> None:
        """Validate the endpoint and timeouts; raises ``ValueError`` on misconfiguration."""
        timeouts: tuple[object, ...] = (connect_timeout_s, io_timeout_s)
        for t_obj in timeouts:
            if (
                isinstance(t_obj, bool)
                or not isinstance(t_obj, (int, float))
                or math.isnan(t_obj)
                or math.isinf(t_obj)
                or t_obj <= 0
                or t_obj > MAX_CLIENT_TIMEOUT_S
            ):
                msg = "Sandbox client timeouts must be positive finite numbers"
                raise ValueError(msg)
        self._endpoint = parse_sandbox_endpoint(addr)
        if self._endpoint.kind == "tcp" and not _is_loopback_host(self._endpoint.host):
            mode = _resolve_deployment_mode(os.environ)
            opt_in = (
                os.environ.get("KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP") or ""
            ).strip().lower() in _TRUE_VALUES
            if allow_non_loopback_tcp is False or (
                allow_non_loopback_tcp is None and mode not in _STANDALONE_MODES and not opt_in
            ):
                msg = "Plaintext non-loopback TCP sandbox endpoint is disallowed in production mode"
                raise ValueError(msg)
        self._connect_timeout_s = float(connect_timeout_s)
        self._io_timeout_s = float(io_timeout_s)

    @classmethod
    def from_env(
        cls, environ: dict[str, str] | os._Environ[str] | None = None
    ) -> RemoteSandboxTierBRunner | None:
        """Build a runner from ``KANBAN_SANDBOX_ADDR`` or return None when unset/blank."""
        env = os.environ if environ is None else environ
        raw = env.get(SANDBOX_ADDR_ENV_VAR, "").strip()
        if not raw:
            return None
        mode = _resolve_deployment_mode(env)
        opt_in = (
            env.get("KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP") or ""
        ).strip().lower() in _TRUE_VALUES
        allow_tcp: bool | None = bool(mode in _STANDALONE_MODES or opt_in)
        return cls(raw, allow_non_loopback_tcp=allow_tcp)

    @property
    def endpoint(self) -> SandboxEndpoint:
        """Validated endpoint this runner connects to."""
        return self._endpoint

    def __repr__(self) -> str:
        """Safe repr exposing only the endpoint kind (never payloads or secrets)."""
        return f"RemoteSandboxTierBRunner(kind={self._endpoint.kind!r})"

    async def _open(
        self, *, timeout_s: float | None = None
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        ep = self._endpoint
        if ep.kind == "unix":
            if ep.path is None:
                raise _unavailable(_MSG_UNREACHABLE)
            _validate_unix_socket_path(ep.path)
            coro = asyncio.open_unix_connection(ep.path)
        else:
            coro = asyncio.open_connection(ep.host, ep.port)
        effective_timeout = self._connect_timeout_s if timeout_s is None else timeout_s
        return await asyncio.wait_for(coro, timeout=effective_timeout)

    async def probe_reachable(self, *, timeout_s: float = 0.25) -> bool:
        """Dynamically probe whether the remote sandbox endpoint accepts connections."""
        writer: asyncio.StreamWriter | None = None
        try:
            _reader, writer = await self._open(timeout_s=timeout_s)
        except (TimeoutError, OSError, SandboxUnavailableError, RuntimeError):
            return False
        else:
            return True
        finally:
            if writer is not None:
                writer.close()
                with contextlib.suppress(OSError, TimeoutError):
                    await asyncio.wait_for(writer.wait_closed(), timeout=0.25)

    async def _exchange(self, frame: bytes, *, response_timeout_s: float) -> dict[str, Any]:
        """Send one frame and read one bounded reply; map transport faults to 503."""
        writer: asyncio.StreamWriter | None = None
        try:
            reader, writer = await self._open()
            writer.write(HEADER_STRUCT.pack(len(frame)) + frame)
            await asyncio.wait_for(writer.drain(), timeout=self._io_timeout_s)
            hdr = await asyncio.wait_for(
                reader.readexactly(HEADER_STRUCT.size), timeout=response_timeout_s
            )
            (resp_len,) = HEADER_STRUCT.unpack(hdr)
            if resp_len == 0 or resp_len > MAX_RESPONSE_FRAME_BYTES:
                logger.warning("Sandbox worker sent out-of-bounds response frame length")
                raise _unavailable(_MSG_INVALID_FRAME)
            body = await asyncio.wait_for(reader.readexactly(resp_len), timeout=self._io_timeout_s)
            parsed = json.loads(body.decode("utf-8"))
        except SandboxUnavailableError:
            raise
        except (TimeoutError, OSError, asyncio.IncompleteReadError) as exc:
            logger.warning("Sandbox worker transport failure: %s", type(exc).__name__)
            raise _unavailable(_MSG_UNREACHABLE) from None
        except (UnicodeDecodeError, ValueError) as exc:
            logger.warning("Sandbox worker sent malformed reply: %s", type(exc).__name__)
            raise _unavailable(_MSG_MALFORMED) from None
        finally:
            if writer is not None:
                writer.close()
                with contextlib.suppress(OSError, TimeoutError):
                    await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
        if not isinstance(parsed, dict):
            raise _unavailable(_MSG_MALFORMED)
        return parsed

    @staticmethod
    def _map_failure(reply: dict[str, Any]) -> Exception:
        """Translate a worker ``ok: false`` reply into the matching exception."""
        code = reply.get("error_code")
        if not isinstance(code, str) or not _ERROR_CODE_RE.fullmatch(code):
            return _unavailable(_MSG_MALFORMED_ERROR)
        detail = _bounded(reply.get("detail"))
        if code == "SCRIPT_TIMEOUT":
            return ScriptTimeoutError()
        if code in {"SCRIPT_OUTPUT_TOO_LARGE", "RESPONSE_TOO_LARGE"}:
            return ScriptOutputTooLargeError()
        if code == _UNAVAILABLE_CODE:
            return _unavailable(_MSG_REPORTED_UNAVAILABLE)
        return SandboxExecutionError(code, f"Script execution failed with {code}: {detail}")

    async def run(  # noqa: PLR0913
        self,
        script_source: str,
        input_json: bytes,
        *,
        timeout_ms: int = MAX_TIER_B_TIMEOUT_MS,
        policy: EgressProxyPolicy | None = None,
        token: str | None = None,
        app: object | None = None,
        **kwargs: object,
    ) -> bytes:
        """Execute ``script_source`` remotely and return validated stdout bytes.

        ``policy``, ``token`` and ``app`` are intentionally never forwarded: the remote
        worker has no egress proxy channel, so secrets must not cross the wire.
        """
        del policy, token, app, kwargs
        timeout_obj: object = timeout_ms
        if (
            isinstance(timeout_obj, bool)
            or not isinstance(timeout_obj, int)
            or timeout_obj <= 0
            or timeout_obj > MAX_CLIENT_TIMEOUT_MS
        ):
            msg = f"timeout_ms must be a positive integer <= {MAX_CLIENT_TIMEOUT_MS}"
            raise ValueError(msg)
        request = {
            "op": "execute",
            "tier": "tier_b",
            "script_source": script_source,
            "input_b64": base64.b64encode(input_json).decode("ascii"),
            "timeout_ms": timeout_ms,
        }
        frame = json.dumps(request, separators=(",", ":")).encode("utf-8")
        if len(frame) > MAX_REQUEST_FRAME_BYTES:
            too_large = f"Request payload exceeds maximum {MAX_REQUEST_FRAME_BYTES} bytes"
            raise SandboxExecutionError(_CODE_PAYLOAD_TOO_LARGE, too_large)
        bounded_exec_s = min(timeout_ms, MAX_TIER_B_TIMEOUT_MS) / 1000.0
        reply = await self._exchange(frame, response_timeout_s=bounded_exec_s + self._io_timeout_s)

        if reply.get("ok") is not True:
            raise self._map_failure(reply)
        stdout_b64 = reply.get("stdout_b64")
        if not isinstance(stdout_b64, str):
            raise _unavailable(_MSG_MALFORMED)
        try:
            stdout = base64.b64decode(stdout_b64.encode("ascii"), validate=True)
        except (binascii.Error, UnicodeEncodeError, ValueError):
            raise _unavailable(_MSG_MALFORMED) from None
        if len(stdout) > MAX_STDOUT_BYTES:
            raise ScriptOutputTooLargeError
        return stdout
