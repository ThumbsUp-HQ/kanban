"""Valkey Stream and PubSub implementation of RealtimeBroker."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import ssl
import time
import uuid
from collections import defaultdict
from typing import TYPE_CHECKING, Final, Protocol, runtime_checkable
from urllib.parse import unquote, urlparse

from database.outbox.broker import OutboxEnvelope, RealtimeBroker, topic_matches

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping
    from uuid import UUID

logger = logging.getLogger("database.outbox.valkey_broker")

DEFAULT_STREAM = "kb:outbox:stream"
DEFAULT_PUBSUB_PREFIX = "kb:rt:"
MAX_QUEUE_SIZE = 1024
_MAX_TCP_PORT: Final[int] = 65535
_MAX_RESP_BULK_BYTES: Final[int] = 16 * 1024 * 1024
_MAX_RESP_ARRAY_LEN: Final[int] = 1024
_MAX_RESP_DEPTH: Final[int] = 8
_PAIR_STEP: Final[int] = 2
_SUPPORTED_VALKEY_SCHEMES: Final[frozenset[str]] = frozenset(
    {"redis", "rediss", "valkey", "valkeys"}
)
_TLS_VALKEY_SCHEMES: Final[frozenset[str]] = frozenset({"rediss", "valkeys"})


@runtime_checkable
class ValkeyStreamClient(Protocol):
    """Protocol for Valkey/Redis client operations required by ValkeyBroker."""

    async def xadd(
        self,
        stream: str,
        fields: Mapping[str, str],
        *,
        maxlen: int = 100_000,
    ) -> str:
        """Append an entry to a Valkey stream."""
        ...

    async def publish(self, channel: str, message: str) -> int:
        """Publish a message to a pubsub channel."""
        ...

    async def xread(
        self,
        streams: Mapping[str, str],
        *,
        count: int = 100,
        block_ms: int = 1000,
    ) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
        """Read entries from one or more streams."""
        ...


class ValkeyBroker(RealtimeBroker):
    """Multi-replica production broker backed by Valkey Streams and PubSub."""

    def __init__(
        self,
        client: ValkeyStreamClient,
        *,
        stream_name: str = DEFAULT_STREAM,
        pubsub_prefix: str = DEFAULT_PUBSUB_PREFIX,
        stream_poll_block_ms: int = 50,
    ) -> None:
        """Initialize broker with stream client, target stream, and pubsub prefix."""
        self._client = client
        self._stream_name = stream_name
        self._pubsub_prefix = pubsub_prefix
        self._stream_poll_block_ms = stream_poll_block_ms
        self._instance_id = uuid.uuid4().hex
        self._subscribers: dict[asyncio.Queue[OutboxEnvelope | None], str] = {}
        self._subscriber_workspaces: dict[asyncio.Queue[OutboxEnvelope | None], UUID | None] = {}
        self._stream_reader_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._closed = False

    def _dispatch_local(self, event: OutboxEnvelope) -> None:
        """Dispatch an envelope to matching in-process subscribers respecting workspace_id."""
        for queue, pattern in list(self._subscribers.items()):
            target_ws = self._subscriber_workspaces.get(queue)
            if target_ws is not None and event.workspace_id != target_ws:
                continue
            if topic_matches(pattern, event.topic):
                if queue.full():
                    with contextlib.suppress(asyncio.QueueEmpty):
                        queue.get_nowait()
                    logger.warning(
                        "REALTIME_SUBSCRIBER_LAGGED: dropped oldest envelope for topic %s",
                        event.topic,
                    )
                with contextlib.suppress(asyncio.QueueFull):
                    queue.put_nowait(event)

    async def _stream_reader_loop(self) -> None:
        """Poll Valkey Stream for envelopes published by peer replicas."""
        last_id = "0"
        while not self._closed:
            try:
                streams = await self._client.xread(
                    {self._stream_name: last_id},
                    count=100,
                    block_ms=self._stream_poll_block_ms,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Valkey stream xread error: %s", exc, exc_info=True)
                await asyncio.sleep(0.05)
                continue

            for _stream_name, entries in streams:
                for entry_id, fields in entries:
                    last_id = entry_id
                    if fields.get("broker_id") == self._instance_id:
                        continue
                    raw_event = fields.get("event")
                    if not raw_event:
                        continue
                    try:
                        envelope = OutboxEnvelope.from_wire_json(raw_event)
                    except Exception:
                        logger.warning(
                            "Failed to deserialize Valkey stream envelope %s",
                            entry_id,
                            exc_info=True,
                        )
                        continue
                    self._dispatch_local(envelope)

    def _ensure_stream_reader_locked(self) -> None:
        """Start background Valkey Stream reader task if not running (caller holds self._lock)."""
        if self._stream_reader_task is None or self._stream_reader_task.done():
            self._stream_reader_task = asyncio.create_task(self._stream_reader_loop())

    async def publish(self, event: OutboxEnvelope) -> None:
        """Publish an OutboxEnvelope to Valkey Stream and PubSub channel."""
        if self._closed:
            msg = "Broker is closed"
            raise RuntimeError(msg)

        wire_json = event.to_wire_json()
        await self._client.xadd(
            self._stream_name,
            {
                "broker_id": self._instance_id,
                "event": wire_json,
                "topic": event.topic,
                "workspace_id": str(event.workspace_id),
            },
            maxlen=100_000,
        )
        channel = f"{self._pubsub_prefix}{event.topic}"
        await self._client.publish(channel, wire_json)

        self._dispatch_local(event)

    async def subscribe(
        self,
        topic_pattern: str = "*",
        workspace_id: UUID | None = None,
    ) -> AsyncIterator[OutboxEnvelope]:
        """Subscribe to envelopes matching topic_pattern and optional workspace_id."""
        queue: asyncio.Queue[OutboxEnvelope | None] = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)
        async with self._lock:
            if self._closed:
                msg = "Broker is closed"
                raise RuntimeError(msg)
            self._subscribers[queue] = topic_pattern
            self._subscriber_workspaces[queue] = workspace_id
            self._ensure_stream_reader_locked()

        try:
            while not self._closed:
                item = await queue.get()
                if item is None:
                    break
                yield item
        finally:
            async with self._lock:
                self._subscribers.pop(queue, None)
                self._subscriber_workspaces.pop(queue, None)

    async def close(self) -> None:
        """Close broker, stop stream reader task, and wake pending subscriber loops."""
        reader_task: asyncio.Task[None] | None = None
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            reader_task = self._stream_reader_task
            self._stream_reader_task = None

            for queue in list(self._subscribers.keys()):
                with contextlib.suppress(asyncio.QueueFull):
                    queue.put_nowait(None)
            self._subscribers.clear()
            self._subscriber_workspaces.clear()

        if reader_task is not None and not reader_task.done():
            reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader_task


class FakeValkeyStreamClient:
    """In-memory mock of ValkeyStreamClient for testing without external Valkey."""

    def __init__(self) -> None:
        """Initialize in-memory streams and channel subscribers."""
        self._streams: dict[str, list[tuple[str, dict[str, str]]]] = defaultdict(list)
        self._channels: dict[str, list[asyncio.Queue[str]]] = defaultdict(list)
        self._seq = 0
        self._lock = asyncio.Lock()

    async def xadd(
        self,
        stream: str,
        fields: Mapping[str, str],
        *,
        maxlen: int = 100_000,
    ) -> str:
        """Append entry to in-memory stream with millisecond-seq ID."""
        async with self._lock:
            self._seq += 1
            entry_id = f"{int(time.time() * 1000)}-{self._seq}"
            entry = (entry_id, {k: str(v) for k, v in fields.items()})
            stream_list = self._streams[stream]
            stream_list.append(entry)
            if len(stream_list) > maxlen:
                del stream_list[:-maxlen]
            return entry_id

    async def publish(self, channel: str, message: str) -> int:
        """Publish message to registered channel queues."""
        async with self._lock:
            subscribers = self._channels.get(channel, [])
            for q in subscribers:
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(message)
            return len(subscribers)

    async def xread(
        self,
        streams: Mapping[str, str],
        *,
        count: int = 100,
        block_ms: int = 1000,
    ) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
        """Read entries newer than the specified stream ID."""
        results: list[tuple[str, list[tuple[str, dict[str, str]]]]] = []
        async with self._lock:
            for stream_name, last_id in streams.items():
                entries = self._streams.get(stream_name, [])
                matched: list[tuple[str, dict[str, str]]] = []
                for eid, fields in entries:
                    if last_id == "0" or eid > last_id:
                        matched.append((eid, dict(fields)))
                        if len(matched) >= count:
                            break
                if matched:
                    results.append((stream_name, matched))
        if not results and block_ms > 0:
            await asyncio.sleep(min(block_ms / 1000.0, 0.05))
        return results


class ValkeyStreamError(RuntimeError):
    """Raised when RESP2 Valkey stream transport or protocol fails."""


class _RespConnection:
    """Single authenticated RESP2 TCP/TLS stream connection with bounded decoding."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        host: str,
        port: int,
        username: str | None,
        password: str | None,
        db_index: int,
        connect_timeout: float,
        socket_timeout: float,
        ssl_context: ssl.SSLContext | None,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._db_index = db_index
        self._connect_timeout = connect_timeout
        self._socket_timeout = socket_timeout
        self._ssl_context = ssl_context
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()

    @staticmethod
    def _encode_command(*args: object) -> bytes:
        chunks: list[bytes] = [f"*{len(args)}\r\n".encode("ascii")]
        for item in args:
            raw = str(item).encode("utf-8", errors="strict")
            chunks.append(f"${len(raw)}\r\n".encode("ascii"))
            chunks.append(raw)
            chunks.append(b"\r\n")
        return b"".join(chunks)

    @classmethod
    async def _read_line(cls, reader: asyncio.StreamReader) -> bytes:
        line = await reader.readline()
        if not line or not line.endswith(b"\r\n"):
            msg = "Valkey connection closed unexpectedly while reading RESP line"
            raise ValkeyStreamError(msg)
        return line[:-2]

    @classmethod
    async def _read_resp_bulk(cls, reader: asyncio.StreamReader, body: bytes) -> str | None:
        length = int(body.decode("ascii"))
        if length == -1:
            return None
        if length < 0 or length > _MAX_RESP_BULK_BYTES:
            msg = f"Invalid RESP bulk string length: {length}"
            raise ValkeyStreamError(msg)
        payload = await reader.readexactly(length)
        trailer = await reader.readexactly(2)
        if trailer != b"\r\n":
            msg = "Malformed RESP bulk string terminator"
            raise ValkeyStreamError(msg)
        return payload.decode("utf-8", errors="replace")

    @classmethod
    async def _read_resp_array(
        cls,
        reader: asyncio.StreamReader,
        body: bytes,
        depth: int,
    ) -> list[object] | None:
        count = int(body.decode("ascii"))
        if count == -1:
            return None
        if count < 0 or count > _MAX_RESP_ARRAY_LEN:
            msg = f"Invalid RESP array length: {count}"
            raise ValkeyStreamError(msg)
        return [await cls._read_resp(reader, depth + 1) for _ in range(count)]

    @classmethod
    async def _read_resp(cls, reader: asyncio.StreamReader, depth: int = 0) -> object:
        if depth > _MAX_RESP_DEPTH:
            msg = "Exceeded maximum RESP nesting depth"
            raise ValkeyStreamError(msg)
        prefix_line = await cls._read_line(reader)
        if not prefix_line:
            msg = "Empty RESP frame received from Valkey"
            raise ValkeyStreamError(msg)
        frame_type = chr(prefix_line[0])
        body = prefix_line[1:]
        if frame_type == "+":
            return body.decode("utf-8", errors="replace")
        if frame_type == "-":
            raise ValkeyStreamError(body.decode("utf-8", errors="replace"))
        if frame_type == ":":
            return int(body.decode("ascii"))
        if frame_type == "$":
            return await cls._read_resp_bulk(reader, body)
        if frame_type == "*":
            return await cls._read_resp_array(reader, body, depth)
        msg = f"Unsupported RESP frame prefix: {frame_type!r}"
        raise ValkeyStreamError(msg)

    async def _reset_unlocked(self) -> None:
        writer = self._writer
        self._reader = None
        self._writer = None
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(writer.wait_closed(), timeout=0.5)

    async def _send_unlocked(self, *args: object, read_timeout: float) -> object:
        if self._reader is None or self._writer is None:
            msg = "Valkey transport stream is not connected"
            raise ValkeyStreamError(msg)
        self._writer.write(self._encode_command(*args))
        await asyncio.wait_for(self._writer.drain(), timeout=self._socket_timeout)
        return await asyncio.wait_for(self._read_resp(self._reader), timeout=read_timeout)

    async def _ensure_connected_unlocked(self) -> None:
        if self._reader is not None and self._writer is not None and not self._writer.is_closing():
            return
        await self._reset_unlocked()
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
                    await self._send_unlocked(
                        "AUTH", self._username, self._password, read_timeout=self._socket_timeout
                    )
                else:
                    await self._send_unlocked(
                        "AUTH", self._password, read_timeout=self._socket_timeout
                    )
            if self._db_index > 0:
                await self._send_unlocked(
                    "SELECT", self._db_index, read_timeout=self._socket_timeout
                )
        except Exception as exc:
            await self._reset_unlocked()
            if isinstance(exc, ValkeyStreamError):
                raise
            msg = f"Valkey handshake failed for {self._host}:{self._port}: {type(exc).__name__}"
            raise ValkeyStreamError(msg) from None

    async def execute(self, *args: object, read_timeout: float | None = None) -> object:
        """Execute one RESP2 command with a single reconnect retry on stale EOF."""
        effective_timeout = self._socket_timeout if read_timeout is None else read_timeout
        async with self._lock:
            last_exc: Exception | None = None
            for attempt in range(2):
                try:
                    await self._ensure_connected_unlocked()
                    return await self._send_unlocked(*args, read_timeout=effective_timeout)
                except (
                    ValkeyStreamError,
                    OSError,
                    TimeoutError,
                    asyncio.IncompleteReadError,
                    ValueError,
                ) as exc:
                    await self._reset_unlocked()
                    last_exc = exc
                    if attempt == 0:
                        continue
            if isinstance(last_exc, ValkeyStreamError):
                raise last_exc
            msg = f"Valkey command failed: {type(last_exc).__name__}"
            raise ValkeyStreamError(msg) from None

    async def close(self) -> None:
        """Close underlying TCP/TLS stream."""
        async with self._lock:
            await self._reset_unlocked()


class RespValkeyStreamClient:
    """Zero-dependency async RESP2 ValkeyStreamClient for OutboxRelay production wiring."""

    def __init__(
        self,
        valkey_url: str,
        *,
        connect_timeout: float = 2.0,
        socket_timeout: float = 2.0,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        """Parse and validate Valkey URL without logging credentials."""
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
        self._db_index = db_index
        self._use_tls = scheme in _TLS_VALKEY_SCHEMES
        self._socket_timeout = socket_timeout
        effective_ssl = (
            ssl_context
            if ssl_context is not None
            else (ssl.create_default_context() if self._use_tls else None)
        )
        username = unquote(parsed.username) if parsed.username else None
        password = unquote(parsed.password) if parsed.password else None

        def _make_conn() -> _RespConnection:
            return _RespConnection(
                host=host,
                port=port,
                username=username,
                password=password,
                db_index=db_index,
                connect_timeout=connect_timeout,
                socket_timeout=socket_timeout,
                ssl_context=effective_ssl,
            )

        self._cmd_conn = _make_conn()
        self._read_conn = _make_conn()

    def __repr__(self) -> str:
        """Return safe representation with credentials redacted."""
        proto = "valkeys" if self._use_tls else "valkey"
        return f"RespValkeyStreamClient({proto}://{self._host}:{self._port}/{self._db_index})"

    async def xadd(
        self,
        stream: str,
        fields: Mapping[str, str],
        *,
        maxlen: int = 100_000,
    ) -> str:
        """Append an entry to a Valkey stream with approximate MAXLEN trimming."""
        args: list[object] = ["XADD", stream, "MAXLEN", "~", maxlen, "*"]
        for key, val in fields.items():
            args.append(key)
            args.append(str(val))
        result = await self._cmd_conn.execute(*args)
        if not isinstance(result, str):
            msg = f"Unexpected XADD response type: {type(result).__name__}"
            raise ValkeyStreamError(msg)
        return result

    async def publish(self, channel: str, message: str) -> int:
        """Publish a message to a Valkey PubSub channel."""
        result = await self._cmd_conn.execute("PUBLISH", channel, message)
        if isinstance(result, bool) or not isinstance(result, int):
            msg = f"Unexpected PUBLISH response type: {type(result).__name__}"
            raise ValkeyStreamError(msg)
        return result

    @staticmethod
    def _parse_xread_reply(raw: object) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
        if raw is None:
            return []
        if not isinstance(raw, list):
            msg = f"Unexpected XREAD response type: {type(raw).__name__}"
            raise ValkeyStreamError(msg)
        parsed_streams: list[tuple[str, list[tuple[str, dict[str, str]]]]] = []
        for stream_entry in raw:
            if not isinstance(stream_entry, list) or len(stream_entry) != _PAIR_STEP:
                continue
            raw_items = stream_entry[1]
            if not isinstance(raw_items, list):
                continue
            items: list[tuple[str, dict[str, str]]] = []
            for item in raw_items:
                if (
                    not isinstance(item, list)
                    or len(item) != _PAIR_STEP
                    or not isinstance(item[1], list)
                ):
                    continue
                kv_list = item[1]
                fields = {
                    str(kv_list[idx]): str(kv_list[idx + 1])
                    for idx in range(0, len(kv_list) - 1, _PAIR_STEP)
                }
                items.append((str(item[0]), fields))
            if items:
                parsed_streams.append((str(stream_entry[0]), items))
        return parsed_streams

    async def xread(
        self,
        streams: Mapping[str, str],
        *,
        count: int = 100,
        block_ms: int = 1000,
    ) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
        """Read entries from one or more Valkey streams."""
        if not streams:
            return []
        stream_names = list(streams.keys())
        stream_ids = [streams[name] for name in stream_names]
        args: list[object] = ["XREAD", "COUNT", count]
        if block_ms > 0:
            args.extend(["BLOCK", block_ms])
        args.append("STREAMS")
        args.extend(stream_names)
        args.extend(stream_ids)
        read_timeout = max(self._socket_timeout, (block_ms / 1000.0) + self._socket_timeout)
        raw = await self._read_conn.execute(*args, read_timeout=read_timeout)
        return self._parse_xread_reply(raw)

    async def close(self) -> None:
        """Close command and stream-reader connections cleanly."""
        await self._cmd_conn.close()
        await self._read_conn.close()

    async def aclose(self) -> None:
        """Alias for close()."""
        await self.close()
