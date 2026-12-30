# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""WSS Hub: Connection pool, heartbeat tracking, dispatch & cancellation (KB-P5-22a, S14.2)."""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import inspect
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal

import asyncpg  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from kanban.api.problems import ProblemException
from kanban.logging import sanitize_log_arg
from kanban.security.scrubber import (
    contains_lone_surrogates,
    scrub_transcript_payload,
    scrub_transcript_text,
)

logger: Final = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.websockets import WebSocket

__all__ = [
    "EVICTION_CLOSE_CODE",
    "MAX_DECODED_STREAM_BYTES",
    "MAX_FRAME_BYTES",
    "MAX_JOB_TOOL_EVENTS",
    "REVOKED_CLOSE_CODE",
    "RUNNER_REVOCATION_CHANNEL",
    "ChallengeHelloFrame",
    "ChallengeResponseFrame",
    "ConnectedRunner",
    "CrossRunnerJobForgeryError",
    "HeartbeatFrame",
    "HelloAckFrame",
    "HelloFrame",
    "JobCancelFrame",
    "JobDispatchFrame",
    "JobResultFrame",
    "JobToolEventFrame",
    "RemoteRunnerDisconnectedError",
    "RemoteRunnerError",
    "RemoteRunnerExecutionError",
    "RemoteRunnerRevokedError",
    "RemoteRunnerUnavailableError",
    "RunnerAlreadyConnectedError",
    "RunnerRevocationListener",
    "RunnerWssHub",
    "extract_pg_dsn_from_session_factory",
    "get_global_hub",
]

MAX_FRAME_BYTES: Final[int] = 1_310_720
MAX_DECODED_STREAM_BYTES: Final[int] = 1_048_576
MAX_POST_SCRUB_STREAM_BYTES: Final[int] = MAX_DECODED_STREAM_BYTES * 4
MAX_JOB_TOOL_EVENTS: Final[int] = 1_000
HEARTBEAT_INTERVAL_S: Final[int] = 15
DEAD_EVICTION_S: Final[float] = 45.0
EVICTION_CLOSE_CODE: Final[int] = 4008
REVOKED_CLOSE_CODE: Final[int] = 4003
RUNNER_REVOCATION_CHANNEL: Final[str] = "runner_revocations"


# --- Exceptions ---


class RemoteRunnerError(Exception):
    """Base exception for remote runner infrastructure errors."""

    def __init__(self, code: str, detail: str = "") -> None:
        """Initialize with machine-readable code and optional explanation."""
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


class RemoteRunnerUnavailableError(RemoteRunnerError):
    """Raised when no online runners are available in the requested pool."""


class RemoteRunnerDisconnectedError(RemoteRunnerError):
    """Raised when runner disconnects or heartbeat times out during execution."""


class RemoteRunnerRevokedError(RemoteRunnerError):
    """Raised when runner certificate is revoked during job execution."""


class RunnerAlreadyConnectedError(RemoteRunnerError):
    """Raised when registering a runner slot that is already actively connected."""

    def __init__(self, code: str = "ALREADY_CONNECTED", detail: str = "") -> None:
        """Initialize with error code ALREADY_CONNECTED and descriptive detail."""
        super().__init__(code, detail or "Runner is already connected")


class CrossRunnerJobForgeryError(RemoteRunnerError):
    """Raised when runner attempts to submit results or events for another runner's job."""

    def __init__(
        self,
        code: str = "CROSS_RUNNER_FORGERY_DETECTED",
        detail: str = "Runner does not own the specified job",
    ) -> None:
        """Initialize with error code CROSS_RUNNER_FORGERY_DETECTED and descriptive detail."""
        super().__init__(code, detail)


class RemoteRunnerExecutionError(RemoteRunnerError):
    """Raised when runner returns an error status payload."""

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        exit_code: int | None = None,
        stdout_bytes: bytes | None = None,
    ) -> None:
        """Initialize with error code, detail, exit code, and captured stdout."""
        super().__init__(code, detail)
        self.exit_code = exit_code
        self.stdout_bytes = stdout_bytes


# --- Typed Protocol Frames (extra="forbid") ---


class ChallengeHelloFrame(BaseModel):
    """Pre-registration Proof-of-Possession challenge hello from server to runner."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["challenge_hello"] = "challenge_hello"
    nonce: str
    runner_id: uuid.UUID


class ChallengeResponseFrame(BaseModel):
    """Proof-of-Possession challenge response from runner to server."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["challenge_response"] = "challenge_response"
    signature_b64: str


class HelloFrame(BaseModel):
    """Inbound handshake frame from runner to server."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["hello"] = "hello"
    schema_version: Literal["kb-runner-ws/v1"] = Field(alias="schema")
    runner_id: uuid.UUID
    max_concurrency: int = Field(default=1, ge=1, le=8)
    capabilities: dict[str, Any] = Field(default_factory=dict)


class HelloAckFrame(BaseModel):
    """Outbound handshake acknowledgement from server to runner."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["hello_ack"] = "hello_ack"
    heartbeat_interval_s: int = HEARTBEAT_INTERVAL_S


class HeartbeatFrame(BaseModel):
    """Periodic health beacon from runner."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["heartbeat"] = "heartbeat"
    runner_id: uuid.UUID
    active_jobs: list[str] = Field(default_factory=list)


class JobToolEventFrame(BaseModel):
    """Granular progress event reported during tool execution."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["job.tool_event"] = "job.tool_event"
    job_id: str
    tool_name: str
    duration_ms: int = Field(ge=0)
    status: str
    call_id: str | None = None
    turn_index: int = 0
    args_redacted: dict[str, Any] | None = None
    output_preview: str | None = None
    output_bytes: int = 0


class JobResultFrame(BaseModel):
    """Final job completion or failure frame from runner."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["job.result"] = "job.result"
    job_id: str
    status: Literal["ok", "error"] | None = None
    exit_code: int | None = None
    stdout_b64: str | None = None
    stderr_b64: str | None = None
    error_code: str | None = None
    messages: list[dict[str, Any]] | None = None
    tool_calls: list[dict[str, Any]] | None = None


class JobDispatchFrame(BaseModel):
    """Job assignment frame dispatched to runner."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["job.dispatch"] = "job.dispatch"
    job_id: str
    execution_id: str
    agent_spec: dict[str, Any]
    context_yaml_b64: str
    ephemeral_mcp_token: str
    head_commit: str | None = None


class JobCancelFrame(BaseModel):
    """Job cancellation notice sent to runner."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["job.cancel"] = "job.cancel"
    job_id: str
    reason: str


# --- Hub Architecture ---


@dataclass
class ConnectedRunner:
    """State tracking for an active WebSocket connection to a remote runner."""

    runner_id: uuid.UUID
    workspace_id: uuid.UUID
    pool_slug: str
    hostname: str
    websocket: WebSocket
    max_concurrency: int = 1
    capabilities: dict[str, Any] = field(default_factory=dict)
    active_jobs: set[str] = field(default_factory=set)
    last_heartbeat_at: float = field(default_factory=time.monotonic)
    status: str = "online"
    closed_event: asyncio.Event = field(default_factory=asyncio.Event)


def _decode_b64_strict(
    raw_b64: object,
    *,
    field_name: str,
    max_bytes: int = MAX_DECODED_STREAM_BYTES,
) -> bytes:
    """Validate and strictly decode base64 bytes with an explicit decoded byte cap."""
    if raw_b64 is None or raw_b64 == "":
        return b""
    if not isinstance(raw_b64, str):
        err_code = "INVALID_RUNNER_BASE64"
        msg = f"Runner {field_name} must be a base64 string"
        raise RemoteRunnerExecutionError(err_code, msg)
    try:
        raw_ascii = raw_b64.encode("ascii")
    except UnicodeEncodeError as exc:
        err_code = "INVALID_RUNNER_BASE64"
        msg = f"Runner {field_name} contains non-ASCII characters"
        raise RemoteRunnerExecutionError(err_code, msg) from exc
    max_encoded_len = ((max_bytes + 2) // 3) * 4
    if len(raw_ascii) > max_encoded_len:
        err_code = "RUNNER_OUTPUT_TOO_LARGE"
        msg = f"Runner {field_name} exceeds maximum decoded size of {max_bytes} bytes"
        raise RemoteRunnerExecutionError(err_code, msg)
    try:
        decoded = base64.b64decode(raw_ascii, validate=True)
    except (binascii.Error, ValueError) as exc:
        err_code = "INVALID_RUNNER_BASE64"
        msg = f"Runner {field_name} contains invalid base64"
        raise RemoteRunnerExecutionError(err_code, msg) from exc
    if len(decoded) > max_bytes:
        err_code = "RUNNER_OUTPUT_TOO_LARGE"
        msg = f"Runner {field_name} exceeds maximum decoded size of {max_bytes} bytes"
        raise RemoteRunnerExecutionError(err_code, msg)
    return decoded


def _decode_validate_and_scrub_b64(
    raw_b64: str | None,
    *,
    field_name: str,
    max_bytes: int = MAX_DECODED_STREAM_BYTES,
) -> str | None:
    """Decode base64 strictly, scrub decoded UTF-8 plaintext, and re-encode to base64."""
    if raw_b64 is None:
        return None
    if raw_b64 == "":
        return ""
    decoded_bytes = _decode_b64_strict(raw_b64, field_name=field_name, max_bytes=max_bytes)
    try:
        plaintext = decoded_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        err_code = "INVALID_RUNNER_OUTPUT_ENCODING"
        msg = f"Runner {field_name} is not valid UTF-8"
        raise RemoteRunnerExecutionError(err_code, msg) from exc
    scrubbed_text = scrub_transcript_text(plaintext)
    return base64.b64encode(scrubbed_text.encode("utf-8")).decode("ascii")


async def _close_websocket_safely(ws: WebSocket, *, code: int, reason: str) -> None:
    """Best-effort close of a runner WebSocket, suppressing already-closed errors."""
    with contextlib.suppress(Exception):
        res = ws.close(code=code, reason=reason)
        if inspect.isawaitable(res):
            await res


def extract_pg_dsn_from_session_factory(session_factory: Any) -> str | None:  # noqa: ANN401
    """Extract an asyncpg-compatible PostgreSQL DSN from an RLSSessionFactory, if present."""
    engine = getattr(session_factory, "_engine", None) or getattr(session_factory, "engine", None)
    url = getattr(engine, "url", None) if engine is not None else None
    if url is None or not hasattr(url, "render_as_string"):
        return None
    raw_dsn = str(url.render_as_string(hide_password=False))
    if not raw_dsn.startswith("postgresql"):
        return None
    return raw_dsn.replace("postgresql+asyncpg://", "postgresql://")


class RunnerRevocationListener:
    """Background PostgreSQL LISTEN subscriber propagating runner revocations to a hub."""

    def __init__(
        self,
        pg_dsn: str,
        hub: RunnerWssHub,
        channel: str = RUNNER_REVOCATION_CHANNEL,
    ) -> None:
        """Initialize listener targeting ``channel`` on PostgreSQL ``pg_dsn``."""
        self._dsn = pg_dsn.replace("postgresql+asyncpg://", "postgresql://")
        self._hub = hub
        self._channel = channel
        self._conn: asyncpg.Connection | None = None
        self._lock = asyncio.Lock()
        self._revoke_tasks: set[asyncio.Task[None]] = set()
        self._stopped = False

    @property
    def is_listening(self) -> bool:
        """Return True when the underlying asyncpg connection is open and listening."""
        return self._conn is not None and not self._conn.is_closed()

    async def start(self) -> None:
        """Connect to PostgreSQL and register LISTEN handler on the revocation channel."""
        async with self._lock:
            self._stopped = False
            if self._conn is not None and not self._conn.is_closed():
                return
            conn = await asyncpg.connect(self._dsn)
            try:
                await conn.add_listener(self._channel, self._on_notification)
            except BaseException:
                with contextlib.suppress(Exception):
                    await conn.close()
                raise
            self._conn = conn

    def _on_notification(
        self,
        _connection: Any,  # noqa: ANN401
        _pid: int,
        _channel: str,
        payload: str,
    ) -> None:
        """Handle incoming NOTIFY payload by closing any matching local runner socket."""
        if self._stopped:
            return
        try:
            runner_id = uuid.UUID(payload.strip())
        except (AttributeError, ValueError):
            logger.warning("Ignoring malformed runner revocation notification payload")
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._hub.revoke_runner(runner_id))
        self._revoke_tasks.add(task)
        task.add_done_callback(self._revoke_tasks.discard)

    async def drain(self) -> None:
        """Await any in-flight revocation tasks triggered by notifications."""
        if self._revoke_tasks:
            await asyncio.gather(*list(self._revoke_tasks), return_exceptions=True)

    async def stop(self) -> None:
        """Unsubscribe listener, drain pending revocations, and close connection."""
        async with self._lock:
            self._stopped = True
            tasks = list(self._revoke_tasks)
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            self._revoke_tasks.clear()
            if self._conn is not None:
                with contextlib.suppress(Exception):
                    if not self._conn.is_closed():
                        await self._conn.remove_listener(self._channel, self._on_notification)
                        await self._conn.close()
                self._conn = None


class RunnerWssHub:
    """Central server-side control hub managing connected remote runner WebSockets."""

    def __init__(self, time_func: Callable[[], float] | None = None) -> None:
        """Initialize empty hub registry."""
        self._runners: dict[uuid.UUID, ConnectedRunner] = {}
        self._pending_jobs: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._job_to_runner: dict[str, uuid.UUID] = {}
        self._time_func: Callable[[], float] = (
            time_func if time_func is not None else time.monotonic
        )
        self._job_tool_events: dict[str, list[dict[str, Any]]] = {}
        self._close_tasks: set[asyncio.Task[None]] = set()
        self._revocation_listener: RunnerRevocationListener | None = None
        self._listener_refs: int = 0
        self._listener_lock: asyncio.Lock | None = None

    def set_time_func(self, time_func: Callable[[], float]) -> None:
        """Override clock source for deterministic timeout testing."""
        self._time_func = time_func

    @property
    def _connections(self) -> dict[uuid.UUID, ConnectedRunner]:
        """Expose active runner connections dictionary."""
        return self._runners

    def register_runner(  # noqa: PLR0913, PLR0917
        self,
        runner_id: uuid.UUID,
        workspace_id: uuid.UUID,
        pool_slug: str,
        hostname: str,
        websocket: WebSocket,
        max_concurrency: int = 1,
        capabilities: dict[str, Any] | None = None,
    ) -> ConnectedRunner:
        """Register newly connected runner socket."""
        if runner_id in self._connections:
            existing = self._connections[runner_id]
            if existing.status == "online":
                msg = f"Runner {runner_id} already has an active live connection slot"
                err_code = "ALREADY_CONNECTED"
                raise RunnerAlreadyConnectedError(err_code, msg)

        runner = ConnectedRunner(
            runner_id=runner_id,
            workspace_id=workspace_id,
            pool_slug=pool_slug,
            hostname=hostname,
            websocket=websocket,
            max_concurrency=max(1, min(max_concurrency, 8)),
            capabilities=capabilities or {},
            last_heartbeat_at=self._time_func(),
            status="online",
        )
        self._runners[runner_id] = runner
        return runner

    register = register_runner

    def unregister_runner(
        self,
        runner_id: uuid.UUID,
        reason: str = "disconnected",
        *,
        websocket: WebSocket | None = None,
    ) -> bool:
        """Unregister runner socket and fail any in-flight jobs.

        When ``websocket`` is provided, only unregisters if the currently registered
        runner still owns that exact socket (``runner.websocket is websocket``),
        preventing a late cleanup of an evicted socket from destroying a healthy
        reconnected session.
        """
        existing = self._runners.get(runner_id)
        if existing is None:
            return False
        if websocket is not None and existing.websocket is not websocket:
            return False
        runner = self._runners.pop(runner_id, None)
        if runner is None:
            return False
        runner.status = "offline"
        runner.closed_event.set()
        exc_cls = RemoteRunnerRevokedError if reason == "revoked" else RemoteRunnerDisconnectedError
        fail_code = "REMOTE_RUNNER_REVOKED" if reason == "revoked" else "REMOTE_RUNNER_DISCONNECTED"
        owned_jobs = set(runner.active_jobs) | {
            jid for jid, owner_id in self._job_to_runner.items() if owner_id == runner_id
        }
        for job_id in owned_jobs:
            owner_id = self._job_to_runner.get(job_id)
            if owner_id is not None and owner_id != runner_id:
                logger.warning(
                    "Blocked cross-runner job abort on unregister: runner %s attempted to clear "
                    "job %s owned by %s",
                    sanitize_log_arg(runner_id),
                    sanitize_log_arg(job_id),
                    sanitize_log_arg(owner_id),
                )
                continue
            fut = self._pending_jobs.pop(job_id, None)
            self._job_to_runner.pop(job_id, None)
            self._job_tool_events.pop(job_id, None)
            if fut and not fut.done():
                fut.set_exception(exc_cls(fail_code, f"Runner {reason} during execution"))
        runner.active_jobs.clear()
        return True

    def has_active_runner(self, runner_id: uuid.UUID) -> bool:
        """Return True if runner_id currently holds an active online connection."""
        runner = self._runners.get(runner_id)
        return runner is not None and runner.status == "online"

    def _schedule_close_stale_socket(self, ws: WebSocket) -> None:
        """Actively close an evicted stale socket without blocking synchronous callers."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            with contextlib.suppress(Exception):
                asyncio.run(
                    _close_websocket_safely(
                        ws,
                        code=EVICTION_CLOSE_CODE,
                        reason="heartbeat timeout",
                    )
                )
        else:
            task = loop.create_task(
                _close_websocket_safely(
                    ws,
                    code=EVICTION_CLOSE_CODE,
                    reason="heartbeat timeout",
                )
            )
            self._close_tasks.add(task)
            task.add_done_callback(self._close_tasks.discard)

    async def drain_close_tasks(self) -> None:
        """Await any pending background stale-socket close tasks."""
        if self._close_tasks:
            await asyncio.gather(*list(self._close_tasks), return_exceptions=True)

    async def acquire_revocation_listener(self, pg_dsn: str) -> RunnerRevocationListener | None:
        """Reference-counted acquisition of the PostgreSQL LISTEN revocation subscriber."""
        if self._listener_lock is None:
            self._listener_lock = asyncio.Lock()
        async with self._listener_lock:
            if self._revocation_listener is not None and self._revocation_listener.is_listening:
                self._listener_refs += 1
                return self._revocation_listener
            listener = RunnerRevocationListener(pg_dsn, self)
            try:
                await listener.start()
            except Exception:
                logger.warning(
                    "Unable to start PostgreSQL runner revocation listener",
                    exc_info=True,
                )
                return None
            self._revocation_listener = listener
            self._listener_refs += 1
            return listener

    async def release_revocation_listener(self) -> None:
        """Release a revocation listener reference and stop listening when count hits zero."""
        if self._listener_lock is None:
            return
        async with self._listener_lock:
            self._listener_refs = max(0, self._listener_refs - 1)
            if self._listener_refs == 0 and self._revocation_listener is not None:
                listener = self._revocation_listener
                self._revocation_listener = None
                await listener.stop()

    async def revoke_runner(self, runner_id: uuid.UUID) -> None:
        """Immediately close active runner socket with 4003 and cancel in-flight jobs."""
        runner = self._runners.get(runner_id)
        if runner is not None:
            ws = runner.websocket
            self.unregister_runner(runner_id, reason="revoked", websocket=ws)
            await _close_websocket_safely(ws, code=4003, reason="runner revoked")

    def evict_stale_runners(self, now: float | None = None) -> list[uuid.UUID]:
        """Evict runners whose heartbeat has exceeded DEAD_EVICTION_S (45s) and close sockets."""
        current_time = now if now is not None else self._time_func()
        evicted: list[uuid.UUID] = []
        stale_sockets: list[WebSocket] = []
        for runner_id, runner in list(self._runners.items()):
            elapsed = current_time - runner.last_heartbeat_at
            if runner.status == "online" and (elapsed > DEAD_EVICTION_S):
                ws = runner.websocket
                if self.unregister_runner(runner_id, reason="heartbeat_timeout", websocket=ws):
                    evicted.append(runner_id)
                    stale_sockets.append(ws)
        for ws in stale_sockets:
            self._schedule_close_stale_socket(ws)
        return evicted

    def get_pool_runners(self, workspace_id: uuid.UUID, pool_slug: str) -> list[ConnectedRunner]:
        """Return list of connected runners in the given workspace and pool."""
        return [
            r
            for r in self._runners.values()
            if r.workspace_id == workspace_id and r.pool_slug == pool_slug and r.status == "online"
        ]

    def select_runner(self, workspace_id: uuid.UUID, pool_slug: str) -> ConnectedRunner | None:
        """Select least-loaded eligible runner with available capacity, or None if full/offline."""
        eligible = [
            r
            for r in self._runners.values()
            if r.workspace_id == workspace_id
            and r.pool_slug == pool_slug
            and r.status == "online"
            and len(r.active_jobs) < r.max_concurrency
        ]
        if not eligible:
            return None
        return min(eligible, key=lambda r: len(r.active_jobs) / max(1, r.max_concurrency))

    async def cancel_job(self, job_id: str, reason: str = "cancelled") -> bool:
        """Cancel an in-flight job by sending job.cancel frame and cancelling pending future."""
        runner_id = self._job_to_runner.get(job_id)
        if runner_id is None:
            return False
        runner = self._runners.get(runner_id)
        cancel_frame = JobCancelFrame(job_id=job_id, reason=reason)
        if runner is not None:
            with contextlib.suppress(Exception):
                await asyncio.shield(self._send_frame(runner.websocket, cancel_frame))
            runner.active_jobs.discard(job_id)
        fut = self._pending_jobs.pop(job_id, None)
        self._job_to_runner.pop(job_id, None)
        self._job_tool_events.pop(job_id, None)
        if fut and not fut.done():
            fut.cancel()
        return True

    def notify_runner_revoked(self, runner_id: uuid.UUID) -> None:
        """Notify that a runner was revoked, cancelling its pending jobs and evicting it."""
        self.unregister_runner(runner_id, reason="revoked")

    def _handle_tool_event(self, runner_id: uuid.UUID, data: dict[str, Any]) -> None:
        """Validate ownership, scrub, and record a bounded per-job tool event."""
        event = JobToolEventFrame.model_validate(data)
        owner_runner_id = self._job_to_runner.get(event.job_id)
        if owner_runner_id is None or owner_runner_id != runner_id:
            msg = (
                f"Cross-runner tool event forgery: runner {runner_id} does not own "
                f"job {event.job_id} (assigned to {owner_runner_id})"
            )
            logger.warning(msg)
            err_code = "CROSS_RUNNER_FORGERY_DETECTED"
            raise CrossRunnerJobForgeryError(err_code, msg)
        scrubbed_event = scrub_transcript_payload(event.model_dump())
        job_events = self._job_tool_events.setdefault(event.job_id, [])
        if len(job_events) < MAX_JOB_TOOL_EVENTS:
            job_events.append(scrubbed_event)

    def _handle_job_result(self, runner_id: uuid.UUID, data: dict[str, Any]) -> None:
        """Validate ownership, decode/scrub base64 streams, and resolve pending job future."""
        res = JobResultFrame.model_validate(data)
        owner_runner_id = self._job_to_runner.get(res.job_id)
        if owner_runner_id is None or owner_runner_id != runner_id:
            msg = (
                f"Cross-runner result forgery: runner {runner_id} does not own "
                f"job {res.job_id} (assigned to {owner_runner_id})"
            )
            logger.warning(msg)
            err_code = "CROSS_RUNNER_FORGERY_DETECTED"
            raise CrossRunnerJobForgeryError(err_code, msg)
        fut = self._pending_jobs.get(res.job_id)
        if fut and not fut.done():
            dumped = res.model_dump()
            raw_stdout_b64 = dumped.pop("stdout_b64", None)
            raw_stderr_b64 = dumped.pop("stderr_b64", None)
            dumped["tool_events"] = list(self._job_tool_events.get(res.job_id, []))
            try:
                scrubbed_stdout_b64 = _decode_validate_and_scrub_b64(
                    raw_stdout_b64, field_name="stdout_b64"
                )
                scrubbed_stderr_b64 = _decode_validate_and_scrub_b64(
                    raw_stderr_b64, field_name="stderr_b64"
                )
            except RemoteRunnerExecutionError as exc:
                fut.set_exception(exc)
                runner = self._runners.get(runner_id)
                if runner is not None:
                    runner.active_jobs.discard(res.job_id)
                raise
            scrubbed_payload = scrub_transcript_payload(dumped)
            scrubbed_payload["stdout_b64"] = scrubbed_stdout_b64
            scrubbed_payload["stderr_b64"] = scrubbed_stderr_b64
            fut.set_result(scrubbed_payload)
        runner = self._runners.get(runner_id)
        if runner is not None:
            runner.active_jobs.discard(res.job_id)

    def handle_frame(
        self,
        runner_id: uuid.UUID,
        frame_data: dict[str, Any] | None = None,
        *,
        frame: dict[str, Any] | None = None,
    ) -> None:
        """Handle incoming parsed JSON frame from a runner."""
        raw_payload: object = (
            frame if frame is not None else (frame_data if frame_data is not None else {})
        )
        if not isinstance(raw_payload, dict):
            msg = "Remote runner frame payload must be a JSON object"
            raise TypeError(msg)
        data: dict[str, Any] = raw_payload
        runner = self._runners.get(runner_id)
        if runner is None:
            return

        frame_type = data.get("type")
        if contains_lone_surrogates(data):
            raise ProblemException(
                code="INVALID_UTF8_SURROGATE",
                status=422,
                title="Invalid UTF-8 Surrogate",
                detail="Remote runner payload contains lone UTF-16 surrogates.",
            )
        if frame_type == "heartbeat":
            hb = HeartbeatFrame.model_validate(data)
            if hb.runner_id != runner_id:
                msg = (
                    f"Heartbeat runner_id spoofing detected: expected {runner_id}, "
                    f"got {hb.runner_id}"
                )
                logger.warning(msg)
                err_code = "CROSS_RUNNER_FORGERY_DETECTED"
                raise CrossRunnerJobForgeryError(err_code, msg)
            runner.last_heartbeat_at = self._time_func()
        elif frame_type == "job.tool_event":
            self._handle_tool_event(runner_id, data)
        elif frame_type == "job.result":
            self._handle_job_result(runner_id, data)

    def get_job_tool_events(self, job_id: str) -> list[dict[str, Any]]:
        """Return scrubbed tool events recorded for a specific remote runner job."""
        return list(self._job_tool_events.get(job_id, []))

    async def _send_frame(self, ws: Any, frame: BaseModel) -> None:  # noqa: ANN401
        """Serialize and send typed frame over WebSocket."""
        payload = frame.model_dump(by_alias=True)
        raw_text = json.dumps(payload)
        if hasattr(ws, "send_text"):
            await ws.send_text(raw_text)
        else:
            await ws.send(raw_text)

    async def dispatch_job(
        self,
        workspace_id: uuid.UUID,
        pool_slug: str,
        job_spec: dict[str, Any],
        timeout_s: float | None = None,
    ) -> bytes:
        """Dispatch job to least-loaded online runner in pool and await result bytes."""
        self.evict_stale_runners()
        await self.drain_close_tasks()

        runner = self.select_runner(workspace_id, pool_slug)
        if runner is None:
            has_online = bool(self.get_pool_runners(workspace_id, pool_slug))
            err_code = (
                "REMOTE_RUNNER_POOL_AT_CAPACITY" if has_online else "REMOTE_RUNNER_POOL_OFFLINE"
            )
            raise RemoteRunnerUnavailableError(err_code)

        job_id = str(job_spec.get("job_id") or f"job-{uuid.uuid4()}")
        runner.active_jobs.add(job_id)
        self._job_to_runner[job_id] = runner.runner_id

        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_jobs[job_id] = future

        dispatch_frame = JobDispatchFrame(
            job_id=job_id,
            execution_id=str(job_spec.get("execution_id", "")),
            agent_spec=job_spec.get("agent_spec", {}),
            context_yaml_b64=job_spec.get("context_yaml_b64", ""),
            ephemeral_mcp_token=job_spec.get("ephemeral_mcp_token", ""),
            head_commit=job_spec.get("head_commit"),
        )

        try:
            await self._send_frame(runner.websocket, dispatch_frame)
        except Exception as exc:
            runner.active_jobs.discard(job_id)
            self._pending_jobs.pop(job_id, None)
            self._job_to_runner.pop(job_id, None)
            self._job_tool_events.pop(job_id, None)
            msg = "REMOTE_RUNNER_DISCONNECTED"
            raise RemoteRunnerDisconnectedError(msg) from exc

        try:
            if timeout_s is not None and timeout_s > 0:
                async with asyncio.timeout(timeout_s):
                    result = await future
            else:
                result = await future
        except (TimeoutError, asyncio.CancelledError) as err:
            cancel_frame = JobCancelFrame(
                job_id=job_id,
                reason="timeout" if isinstance(err, TimeoutError) else "cancelled",
            )
            with contextlib.suppress(Exception):
                await asyncio.shield(self._send_frame(runner.websocket, cancel_frame))
            raise
        finally:
            runner.active_jobs.discard(job_id)
            self._pending_jobs.pop(job_id, None)
            self._job_to_runner.pop(job_id, None)
            self._job_tool_events.pop(job_id, None)

        status = result.get("status")
        exit_code = result.get("exit_code")
        if status == "ok" or (status is None and exit_code == 0):
            stdout_b64 = result.get("stdout_b64")
            return _decode_b64_strict(
                stdout_b64, field_name="stdout_b64", max_bytes=MAX_POST_SCRUB_STREAM_BYTES
            )
        error_code = result.get("error_code") or "REMOTE_RUNNER_ERROR"
        stdout_b64 = result.get("stdout_b64")
        stdout_bytes = (
            _decode_b64_strict(
                stdout_b64, field_name="stdout_b64", max_bytes=MAX_POST_SCRUB_STREAM_BYTES
            )
            if stdout_b64
            else None
        )
        raise RemoteRunnerExecutionError(
            error_code,
            exit_code=exit_code,
            stdout_bytes=stdout_bytes,
        )


_GLOBAL_HUB: RunnerWssHub | None = None


def get_global_hub() -> RunnerWssHub:
    """Retrieve or initialize singleton RunnerWssHub."""
    global _GLOBAL_HUB  # noqa: PLW0603
    if _GLOBAL_HUB is None:
        _GLOBAL_HUB = RunnerWssHub()
    return _GLOBAL_HUB
