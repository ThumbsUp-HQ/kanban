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
import ipaddress
import json
import logging
import os
import re
import struct
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Final, Literal, NamedTuple

from kanban.sandbox.nsjail_runner import (
    SandboxExecutionError,
    ScriptOutputTooLargeError,
    ScriptTimeoutError,
)
from kanban.sandbox.probe import SandboxUnavailableError

if TYPE_CHECKING:
    from kanban.sandbox.egress_proxy import EgressProxyPolicy

logger = logging.getLogger(__name__)

SANDBOX_ADDR_ENV_VAR: Final[str] = "KANBAN_SANDBOX_ADDR"
SANDBOX_TCP_ADDR_ENV_VAR: Final[str] = "KANBAN_SANDBOX_TCP_ADDR"

# Frame caps mirrored from kanban.sandbox.worker (parity enforced by unit tests).
MAX_REQUEST_FRAME_BYTES: Final[int] = 262_144  # 256 KiB
MAX_RESPONSE_FRAME_BYTES: Final[int] = 131_072  # 128 KiB
MAX_STDOUT_BYTES: Final[int] = 65_536  # 64 KiB
MAX_TIER_B_TIMEOUT_MS: Final[int] = 3_000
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
    ) -> None:
        """Validate the endpoint and timeouts; raises ``ValueError`` on misconfiguration."""
        if connect_timeout_s <= 0 or io_timeout_s <= 0:
            msg = "Sandbox client timeouts must be positive"
            raise ValueError(msg)
        self._endpoint = parse_sandbox_endpoint(addr)
        self._connect_timeout_s = connect_timeout_s
        self._io_timeout_s = io_timeout_s

    @classmethod
    def from_env(
        cls, environ: dict[str, str] | os._Environ[str] | None = None
    ) -> RemoteSandboxTierBRunner | None:
        """Build a runner from ``KANBAN_SANDBOX_ADDR`` or return None when unset/blank."""
        env = os.environ if environ is None else environ
        raw = env.get(SANDBOX_ADDR_ENV_VAR, "").strip()
        if not raw:
            return None
        return cls(raw)

    @property
    def endpoint(self) -> SandboxEndpoint:
        """Validated endpoint this runner connects to."""
        return self._endpoint

    def __repr__(self) -> str:
        """Safe repr exposing only the endpoint kind (never payloads or secrets)."""
        return f"RemoteSandboxTierBRunner(kind={self._endpoint.kind!r})"

    async def _open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        ep = self._endpoint
        if ep.kind == "unix":
            coro = asyncio.open_unix_connection(ep.path)
        else:
            coro = asyncio.open_connection(ep.host, ep.port)
        return await asyncio.wait_for(coro, timeout=self._connect_timeout_s)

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
        if isinstance(timeout_ms, bool) or timeout_ms <= 0:
            msg = "timeout_ms must be a positive integer"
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
        reply = await self._exchange(
            frame, response_timeout_s=timeout_ms / 1000.0 + self._io_timeout_s
        )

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
