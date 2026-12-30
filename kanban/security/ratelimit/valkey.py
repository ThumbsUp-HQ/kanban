"""Valkey-backed sliding-window rate limiter using atomic Lua script (S2.4, S3.3)."""

from __future__ import annotations

import asyncio
import binascii
import contextlib
import datetime as dt
import math
import ssl
import time
from typing import TYPE_CHECKING, Any, Final, Protocol
from urllib.parse import unquote, urlparse

from kanban.security.ratelimit.base import RateLimitDecision

if TYPE_CHECKING:
    from collections.abc import Sequence

    from kanban.security.ratelimit.base import RateLimitPolicy

_KEY_LENGTH: Final[int] = 32
_VALKEY_HASH_SLOTS: Final[int] = 16384
_MAX_TCP_PORT: Final[int] = 65535
_EVAL_RESULT_MIN_LEN: Final[int] = 3
_MAX_RESP_BULK_BYTES: Final[int] = 16 * 1024 * 1024
_MAX_RESP_ARRAY_LEN: Final[int] = 1024
_MAX_RESP_DEPTH: Final[int] = 8
_SUPPORTED_VALKEY_SCHEMES: Final[frozenset[str]] = frozenset(
    {"redis", "rediss", "valkey", "valkeys"}
)
_TLS_VALKEY_SCHEMES: Final[frozenset[str]] = frozenset({"rediss", "valkeys"})

SLIDING_WINDOW_LUA = """
local curr_key = KEYS[1]
local prev_key = KEYS[2]
local limit = tonumber(ARGV[1])
local window = tonumber(ARGV[2])

local now_sec, now_usec
if #ARGV >= 3 and ARGV[3] ~= nil and ARGV[3] ~= "" then
    local ts = tonumber(ARGV[3])
    now_sec = math.floor(ts)
    now_usec = math.floor((ts - now_sec) * 1000000)
else
    local redis_time = redis.call('TIME')
    now_sec = tonumber(redis_time[1])
    now_usec = tonumber(redis_time[2])
end

local curr_count = tonumber(redis.call('GET', curr_key) or "0")
local prev_count = tonumber(redis.call('GET', prev_key) or "0")

local elapsed = (now_sec % window) + (now_usec / 1000000.0)
local weight = (window - elapsed) / window
if weight < 0.0 then
    weight = 0.0
end
if weight > 1.0 then
    weight = 1.0
end

local estimated_hits = math.floor((prev_count * weight) + curr_count)

if estimated_hits >= limit then
    local retry_after = math.ceil(window - elapsed)
    if retry_after < 1 then
        retry_after = 1
    end
    return {0, 0, retry_after}
end

local new_curr = redis.call('INCR', curr_key)
if new_curr == 1 then
    redis.call('EXPIRE', curr_key, window * 2)
end

local new_estimated = math.floor((prev_count * weight) + new_curr)
local remaining = limit - new_estimated
if remaining < 0 then
    remaining = 0
end

return {1, remaining, 0}
"""

_RESET_LUA = """
redis.call('DEL', KEYS[1], KEYS[2], KEYS[3])
return {1, 0, 0}
"""


class ValkeyClientError(RuntimeError):
    """Base error for async Valkey RESP2 transport or protocol failures."""


class ValkeyResponseError(ValkeyClientError):
    """Raised when Valkey responds with a RESP error frame (for example CROSSSLOT)."""


def valkey_hash_slot(key: str) -> int:
    """Compute the 14-bit Valkey Cluster hash slot (CRC16-CCITT mod 16384)."""
    start = key.find("{")
    if start != -1:
        end = key.find("}", start + 1)
        if end != -1 and end != start + 1:
            key = key[start + 1 : end]
    return binascii.crc_hqx(key.encode("utf-8"), 0) % _VALKEY_HASH_SLOTS


class AsyncRespValkeyClient:
    """Zero-dependency async RESP2 Valkey/Redis client supporting EVAL, AUTH, SELECT, and TLS."""

    def __init__(
        self,
        valkey_url: str,
        *,
        connect_timeout: float = 2.0,
        socket_timeout: float = 2.0,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        """Parse and validate Valkey connection parameters without logging secrets."""
        parsed = urlparse(valkey_url.strip())
        scheme = parsed.scheme.lower()
        if scheme not in _SUPPORTED_VALKEY_SCHEMES:
            msg = f"Unsupported Valkey URL scheme: {scheme!r}"
            raise ValueError(msg)

        host = parsed.hostname
        if not host:
            msg = "Valkey URL must include a hostname"
            raise ValueError(msg)

        port = parsed.port if parsed.port is not None else 6379
        if not (1 <= port <= _MAX_TCP_PORT):
            msg = f"Valkey URL port out of range: {port}"
            raise ValueError(msg)

        db_index = 0
        raw_path = parsed.path.lstrip("/")
        if raw_path:
            if not raw_path.isdigit():
                msg = f"Invalid Valkey database index in URL path: {parsed.path!r}"
                raise ValueError(msg)
            db_index = int(raw_path)

        self._host = host
        self._port = port
        self._use_tls = scheme in _TLS_VALKEY_SCHEMES
        self._username = unquote(parsed.username) if parsed.username else None
        self._password = unquote(parsed.password) if parsed.password else None
        self._db_index = db_index
        self._connect_timeout = connect_timeout
        self._socket_timeout = socket_timeout
        self._ssl_context = (
            ssl_context
            if ssl_context is not None
            else (ssl.create_default_context() if self._use_tls else None)
        )
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:
        """Return safe representation with credentials redacted."""
        proto = "valkeys" if self._use_tls else "valkey"
        return f"AsyncRespValkeyClient({proto}://{self._host}:{self._port}/{self._db_index})"

    @staticmethod
    def _encode_command(*args: object) -> bytes:
        """Serialize a command into a RESP2 array of bulk strings."""
        chunks: list[bytes] = [f"*{len(args)}\r\n".encode("ascii")]
        for item in args:
            raw = str(item).encode("utf-8", errors="strict")
            chunks.append(f"${len(raw)}\r\n".encode("ascii"))
            chunks.append(raw)
            chunks.append(b"\r\n")
        return b"".join(chunks)

    @classmethod
    async def _read_line(cls, reader: asyncio.StreamReader) -> bytes:
        """Read a CRLF-terminated RESP line safely."""
        line = await reader.readline()
        if not line or not line.endswith(b"\r\n"):
            msg = "Valkey connection closed unexpectedly while reading RESP line"
            raise ValkeyClientError(msg)
        return line[:-2]

    @classmethod
    async def _read_resp_bulk(cls, reader: asyncio.StreamReader, body: bytes) -> str | None:
        """Read a RESP2 bulk string frame after its length header."""
        length = int(body.decode("ascii"))
        if length == -1:
            return None
        if length < 0 or length > _MAX_RESP_BULK_BYTES:
            msg = f"Invalid RESP bulk string length: {length}"
            raise ValkeyClientError(msg)
        payload = await reader.readexactly(length)
        trailer = await reader.readexactly(2)
        if trailer != b"\r\n":
            msg = "Malformed RESP bulk string terminator"
            raise ValkeyClientError(msg)
        return payload.decode("utf-8", errors="replace")

    @classmethod
    async def _read_resp_array(
        cls,
        reader: asyncio.StreamReader,
        body: bytes,
        depth: int,
    ) -> list[object] | None:
        """Read a RESP2 array frame after its element-count header."""
        count = int(body.decode("ascii"))
        if count == -1:
            return None
        if count < 0 or count > _MAX_RESP_ARRAY_LEN:
            msg = f"Invalid RESP array length: {count}"
            raise ValkeyClientError(msg)
        return [await cls._read_resp(reader, depth + 1) for _ in range(count)]

    @classmethod
    async def _read_resp(cls, reader: asyncio.StreamReader, depth: int = 0) -> object:
        """Decode a single RESP2 frame with bounded size and recursion depth."""
        if depth > _MAX_RESP_DEPTH:
            msg = "Exceeded maximum RESP nesting depth"
            raise ValkeyClientError(msg)

        prefix_line = await cls._read_line(reader)
        if not prefix_line:
            msg = "Empty RESP frame received from Valkey"
            raise ValkeyClientError(msg)

        frame_type = chr(prefix_line[0])
        body = prefix_line[1:]

        if frame_type == "+":
            return body.decode("utf-8", errors="replace")
        if frame_type == "-":
            raise ValkeyResponseError(body.decode("utf-8", errors="replace"))
        if frame_type == ":":
            return int(body.decode("ascii"))
        if frame_type == "$":
            return await cls._read_resp_bulk(reader, body)
        if frame_type == "*":
            return await cls._read_resp_array(reader, body, depth)

        msg = f"Unsupported RESP frame prefix: {frame_type!r}"
        raise ValkeyClientError(msg)

    async def _reset_connection_unlocked(self) -> None:
        """Close active stream writer if open without holding callers up."""
        writer = self._writer
        self._reader = None
        self._writer = None
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(writer.wait_closed(), timeout=0.5)

    async def _send_unlocked(self, *args: object) -> object:
        """Transmit encoded command and read single RESP response under lock."""
        if self._reader is None or self._writer is None:
            msg = "Valkey transport stream is not connected"
            raise ValkeyClientError(msg)

        payload = self._encode_command(*args)
        self._writer.write(payload)
        await asyncio.wait_for(self._writer.drain(), timeout=self._socket_timeout)
        return await asyncio.wait_for(
            self._read_resp(self._reader),
            timeout=self._socket_timeout,
        )

    async def _ensure_connected_unlocked(self) -> None:
        """Open connection and perform optional AUTH and SELECT handshake."""
        if self._reader is not None and self._writer is not None and not self._writer.is_closing():
            return

        await self._reset_connection_unlocked()
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(
                    host=self._host,
                    port=self._port,
                    ssl=self._ssl_context,
                ),
                timeout=self._connect_timeout,
            )
            self._reader = reader
            self._writer = writer

            if self._password is not None:
                if self._username is not None:
                    await self._send_unlocked("AUTH", self._username, self._password)
                else:
                    await self._send_unlocked("AUTH", self._password)

            if self._db_index > 0:
                await self._send_unlocked("SELECT", self._db_index)
        except Exception as exc:
            await self._reset_connection_unlocked()
            if isinstance(exc, ValkeyClientError):
                raise
            msg = f"Valkey handshake failed for {self._host}:{self._port}: {type(exc).__name__}"
            raise ValkeyClientError(msg) from exc

    async def execute(self, *args: object) -> object:
        """Execute an arbitrary Valkey command safely with bounded retry on stale EOF."""
        async with self._lock:
            last_exc: Exception | None = None
            for attempt in range(2):
                try:
                    await self._ensure_connected_unlocked()
                    return await self._send_unlocked(*args)
                except ValkeyResponseError:
                    raise
                except (
                    ValkeyClientError,
                    OSError,
                    TimeoutError,
                    asyncio.IncompleteReadError,
                    ValueError,
                ) as exc:
                    await self._reset_connection_unlocked()
                    last_exc = exc
                    if attempt == 0:
                        continue
            if isinstance(last_exc, ValkeyClientError):
                raise last_exc
            msg = f"Valkey command failed: {type(last_exc).__name__}"
            raise ValkeyClientError(msg) from last_exc

    async def ping(self) -> str:
        """Send PING health-check command to Valkey."""
        result = await self.execute("PING")
        return str(result)

    async def eval(self, script: str, numkeys: int, *args: object) -> list[int]:
        """Execute a Lua script via EVAL and normalize integer result array."""
        result = await self.execute("EVAL", script, numkeys, *args)
        if not isinstance(result, list) or len(result) < _EVAL_RESULT_MIN_LEN:
            msg = f"Unexpected EVAL response from Valkey: {type(result).__name__}"
            raise ValkeyClientError(msg)
        return [int(str(item)) for item in result]

    async def close(self) -> None:
        """Close the active Valkey connection cleanly."""
        async with self._lock:
            await self._reset_connection_unlocked()

    async def aclose(self) -> None:
        """Alias for close() matching httpx/async resource conventions."""
        await self.close()


def build_valkey_client(
    valkey_url: str,
    *,
    connect_timeout: float = 2.0,
    socket_timeout: float = 2.0,
    ssl_context: ssl.SSLContext | None = None,
) -> AsyncRespValkeyClient:
    """Construct a concrete async Valkey client from a Valkey/Redis URL."""
    return AsyncRespValkeyClient(
        valkey_url,
        connect_timeout=connect_timeout,
        socket_timeout=socket_timeout,
        ssl_context=ssl_context,
    )


class ValkeyCommands(Protocol):
    """Protocol for Valkey/Redis client supporting Lua eval."""

    async def eval(self, script: str, numkeys: int, *args: object) -> list[int]:
        """Execute Lua script returning integer status and metrics."""
        ...


class ValkeyRateLimiter:
    """Valkey-backed sliding-window rate limiter using atomic Lua script."""

    def __init__(self, client: ValkeyCommands, *, key_prefix: str = "kb:rl") -> None:
        """Initialize Valkey rate limiter with client instance and key prefix."""
        self._client = client
        self._key_prefix = key_prefix.rstrip(":")

    def _resolve_now_sec(self, now: float | dt.datetime | None) -> float:
        """Resolve effective UNIX timestamp, honoring test-double clocks when provided."""
        if now is not None:
            return now.timestamp() if isinstance(now, dt.datetime) else float(now)
        get_time_fn = getattr(self._client, "get_time", None)
        if callable(get_time_fn):
            return float(get_time_fn())
        return time.time()

    def build_window_keys(
        self,
        policy: RateLimitPolicy,
        key: bytes,
        window_idx: int,
    ) -> tuple[str, str, str]:
        """Build hash-tagged Cluster-safe curr/prev/next window keys."""
        if len(key) != _KEY_LENGTH:
            msg = f"Rate limit key must be exactly {_KEY_LENGTH} bytes (got {len(key)})"
            raise ValueError(msg)
        hash_tag = f"{{{policy.name}:{key.hex()}}}"
        prefix = f"{self._key_prefix}:{hash_tag}"
        return (
            f"{prefix}:{window_idx}",
            f"{prefix}:{window_idx - 1}",
            f"{prefix}:{window_idx + 1}",
        )

    async def hit(
        self,
        policy: RateLimitPolicy,
        key: bytes,
        now: float | dt.datetime | None = None,
    ) -> RateLimitDecision:
        """Record hit against Valkey sliding-window bucket and return decision."""
        now_sec = self._resolve_now_sec(now)
        window_idx = math.floor(now_sec / policy.window_seconds)
        curr_key, prev_key, _next_key = self.build_window_keys(policy, key, window_idx)

        args: list[Any] = [str(policy.limit), str(policy.window_seconds), f"{now_sec:.6f}"]
        try:
            res: Sequence[int] = await self._client.eval(
                SLIDING_WINDOW_LUA, 2, curr_key, prev_key, *args
            )
        except ValkeyClientError:
            raise
        except Exception as exc:
            if policy.fail_mode == "closed":
                msg = (
                    f"Valkey rate limit backend failure for policy {policy.name!r}: "
                    f"{type(exc).__name__}"
                )
                raise ValkeyClientError(msg) from exc
            raise

        if not isinstance(res, (list, tuple)) or len(res) < _EVAL_RESULT_MIN_LEN:
            actual = len(res) if isinstance(res, (list, tuple)) else type(res).__name__
            msg = (
                f"Unexpected EVAL response from Valkey for policy {policy.name!r}: "
                f"expected at least {_EVAL_RESULT_MIN_LEN} items, got {actual}"
            )
            raise ValkeyClientError(msg)

        try:
            allowed = bool(int(res[0]))
            remaining = max(0, int(res[1]))
            retry_after = max(0, int(res[2]))
        except (TypeError, ValueError) as exc:
            msg = f"Malformed integer values in Valkey EVAL response for policy {policy.name!r}"
            raise ValkeyClientError(msg) from exc

        return RateLimitDecision(
            allowed=allowed,
            remaining=remaining,
            retry_after_seconds=retry_after,
        )

    async def reset(
        self,
        policy: RateLimitPolicy,
        key: bytes,
        now: float | dt.datetime | None = None,
    ) -> None:
        """Clear rate limit keys for the specified policy and key."""
        now_sec = self._resolve_now_sec(now)
        window_idx = math.floor(now_sec / policy.window_seconds)
        curr_key, prev_key, next_key = self.build_window_keys(policy, key, window_idx)

        args: list[Any] = [str(policy.window_seconds), f"{now_sec:.6f}"]
        await self._client.eval(_RESET_LUA, 3, curr_key, prev_key, next_key, *args)

    async def close(self) -> None:
        """Close the underlying Valkey client connection if supported."""
        close_fn = getattr(self._client, "close", None)
        if callable(close_fn):
            await close_fn()
