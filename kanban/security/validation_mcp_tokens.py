# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""In-memory single-tool kb_agt_val_* validation tokens (KAN-556)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import hashlib
import hmac
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "MAX_VALIDATION_CALLS",
    "MAX_VALIDATION_TTL_SECONDS",
    "VALIDATION_CANARY_TOOL_NAME",
    "VALIDATION_TOKEN_PREFIX",
    "ValidationIntrospectionOutcome",
    "ValidationProbeRecord",
    "ValidationProbeStore",
    "get_validation_probe_store",
    "zeroize_bytearray",
]

VALIDATION_TOKEN_PREFIX: Final[str] = "kb_agt_val_"  # noqa: S105
VALIDATION_CANARY_TOOL_NAME: Final[str] = "kanban_validation_ping"
MAX_VALIDATION_TTL_SECONDS: Final[int] = 25
MAX_VALIDATION_CALLS: Final[int] = 1
_PURGE_GRACE_SECONDS: Final[float] = 60.0


def zeroize_bytearray(buf: bytearray | None) -> None:
    """Overwrite mutable secret buffer bytes with zeros and clear length."""
    if buf is None:
        return
    for idx in range(len(buf)):
        buf[idx] = 0
    del buf[:]


@dataclass
class ValidationProbeRecord:
    """In-memory state for an active or completed single-use validation probe token."""

    probe_id: uuid.UUID
    token_sha256: bytes
    challenge_nonce: str
    workspace_id: uuid.UUID | None
    principal_id: uuid.UUID | None
    created_at_mono: float
    expires_at_mono: float
    expires_at: datetime
    max_calls: int = MAX_VALIDATION_CALLS
    calls_used: int = 0
    revoked: bool = False
    result_event: asyncio.Event = field(default_factory=asyncio.Event)
    loop: asyncio.AbstractEventLoop | None = None
    recorded_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    recorded_tool: str | None = None
    recorded_args: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ValidationIntrospectionOutcome:
    """Outcome of introspecting or consuming a kb_agt_val_* validation token."""

    active: bool
    probe_id: uuid.UUID | None = None
    principal_id: uuid.UUID | None = None
    workspace_id: uuid.UUID | None = None
    surface: str | None = None
    scopes: list[str] | None = None
    token_kind: str | None = None
    reason: str | None = None
    allowed_tools: list[str] | None = None
    calls_used: int | None = None
    max_calls: int | None = None
    expires_at: datetime | None = None
    capability_mask: int = 1


def _signal_event(
    event: asyncio.Event,
    loop: asyncio.AbstractEventLoop | None,
) -> None:
    """Signal an asyncio.Event safely from either the owning loop or another thread."""
    if loop is not None and not loop.is_closed():
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            event.set()
        else:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(event.set)
    else:
        event.set()


class ValidationProbeStore:
    """Thread-safe in-memory store for single-use kb_agt_val_* validation tokens."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        """Initialize store with synchronous threading lock and monotonic clock."""
        self._lock = threading.Lock()
        self._clock: Callable[[], float] = clock or time.monotonic
        self._records: dict[bytes, ValidationProbeRecord] = {}
        self._by_id: dict[uuid.UUID, ValidationProbeRecord] = {}

    def _purge_stale_locked(self, now_mono: float) -> None:
        stale_digests = [
            digest
            for digest, rec in self._records.items()
            if (now_mono - rec.expires_at_mono) > _PURGE_GRACE_SECONDS
        ]
        for digest in stale_digests:
            rec = self._records.pop(digest, None)
            if rec is not None:
                self._by_id.pop(rec.probe_id, None)

    def _find_by_digest_locked(self, digest: bytes) -> ValidationProbeRecord | None:
        matched: ValidationProbeRecord | None = None
        for stored_digest, rec in self._records.items():
            if hmac.compare_digest(stored_digest, digest):
                matched = rec
        return matched

    def mint(
        self,
        *,
        challenge_nonce: str,
        workspace_id: uuid.UUID | None = None,
        principal_id: uuid.UUID | None = None,
        ttl_s: float = float(MAX_VALIDATION_TTL_SECONDS),
        max_calls: int = MAX_VALIDATION_CALLS,
    ) -> tuple[ValidationProbeRecord, bytearray]:
        """Mint an in-memory kb_agt_val_* token, returning (record, mutable_token_bytearray)."""
        if ttl_s <= 0 or ttl_s > float(MAX_VALIDATION_TTL_SECONDS):
            msg = f"Validation token TTL must be between 0 and {MAX_VALIDATION_TTL_SECONDS}s"
            raise ValueError(msg)
        if max_calls != MAX_VALIDATION_CALLS:
            msg = f"Validation token max_calls must be {MAX_VALIDATION_CALLS}"
            raise ValueError(msg)
        if not challenge_nonce:
            msg = "challenge_nonce must not be empty"
            raise ValueError(msg)

        raw_bytes = secrets.token_bytes(32)
        b64_bytes = base64.urlsafe_b64encode(raw_bytes).rstrip(b"=")
        token_ba = bytearray(VALIDATION_TOKEN_PREFIX.encode("ascii"))
        token_ba.extend(b64_bytes)
        digest = hashlib.sha256(bytes(token_ba)).digest()

        now_mono = self._clock()
        now_utc = datetime.now(UTC)
        expires_at = now_utc + timedelta(seconds=ttl_s)
        loop: asyncio.AbstractEventLoop | None = None
        with contextlib.suppress(RuntimeError):
            loop = asyncio.get_running_loop()

        record = ValidationProbeRecord(
            probe_id=uuid.uuid4(),
            token_sha256=digest,
            challenge_nonce=challenge_nonce,
            workspace_id=workspace_id,
            principal_id=principal_id,
            created_at_mono=now_mono,
            expires_at_mono=now_mono + ttl_s,
            expires_at=expires_at,
            max_calls=max_calls,
            loop=loop,
        )

        with self._lock:
            self._purge_stale_locked(now_mono)
            self._records[digest] = record
            self._by_id[record.probe_id] = record

        return record, token_ba

    def get_probe(self, probe_id: uuid.UUID) -> ValidationProbeRecord | None:
        """Look up a validation probe record by probe_id."""
        with self._lock:
            return self._by_id.get(probe_id)

    def get_probe_by_digest(self, digest: bytes) -> ValidationProbeRecord | None:
        """Look up a validation probe record by SHA-256 token digest."""
        with self._lock:
            return self._find_by_digest_locked(digest)

    def introspect(  # noqa: PLR0911
        self,
        token: str,
        *,
        surface: str | None = None,
    ) -> ValidationIntrospectionOutcome:
        """Non-consuming introspection for a kb_agt_val_* validation token."""
        try:
            token_bytes = token.encode("ascii")
        except UnicodeEncodeError:
            return ValidationIntrospectionOutcome(active=False, reason="INVALID_TOKEN")

        if not token.startswith(VALIDATION_TOKEN_PREFIX):
            return ValidationIntrospectionOutcome(active=False, reason="SURFACE_KEY_MISMATCH")

        if surface is not None and surface != "agent":
            return ValidationIntrospectionOutcome(active=False, reason="SURFACE_KEY_MISMATCH")

        digest = hashlib.sha256(token_bytes).digest()
        now_mono = self._clock()

        with self._lock:
            rec = self._find_by_digest_locked(digest)
            if rec is None:
                return ValidationIntrospectionOutcome(active=False, reason="NOT_FOUND")
            if rec.calls_used >= rec.max_calls:
                return ValidationIntrospectionOutcome(
                    active=False,
                    probe_id=rec.probe_id,
                    workspace_id=rec.workspace_id,
                    principal_id=rec.principal_id,
                    reason="VALIDATION_CALL_CAP_EXCEEDED",
                    calls_used=rec.calls_used,
                    max_calls=rec.max_calls,
                )
            if rec.revoked or now_mono > rec.expires_at_mono:
                return ValidationIntrospectionOutcome(
                    active=False,
                    probe_id=rec.probe_id,
                    reason="TOKEN_EXPIRED_OR_REVOKED",
                )
            return ValidationIntrospectionOutcome(
                active=True,
                probe_id=rec.probe_id,
                principal_id=rec.principal_id,
                workspace_id=rec.workspace_id,
                surface="agent",
                scopes=["agent:read"],
                token_kind="validation",  # noqa: S106
                allowed_tools=[VALIDATION_CANARY_TOOL_NAME],
                calls_used=rec.calls_used,
                max_calls=rec.max_calls,
                expires_at=rec.expires_at,
                capability_mask=1,
            )

    def consume_and_record(  # noqa: PLR0911
        self,
        token: str,
        *,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        surface: str | None = None,
    ) -> ValidationIntrospectionOutcome:
        """Atomically consume the single call budget, record tool+args, and signal event."""
        try:
            token_bytes = token.encode("ascii")
        except UnicodeEncodeError:
            return ValidationIntrospectionOutcome(active=False, reason="INVALID_TOKEN")

        if not token.startswith(VALIDATION_TOKEN_PREFIX):
            return ValidationIntrospectionOutcome(active=False, reason="SURFACE_KEY_MISMATCH")

        if surface is not None and surface != "agent":
            return ValidationIntrospectionOutcome(active=False, reason="SURFACE_KEY_MISMATCH")

        digest = hashlib.sha256(token_bytes).digest()
        now_mono = self._clock()
        event_pair: tuple[asyncio.Event, asyncio.AbstractEventLoop | None] | None = None

        with self._lock:
            rec = self._find_by_digest_locked(digest)
            if rec is None:
                return ValidationIntrospectionOutcome(active=False, reason="NOT_FOUND")
            if rec.calls_used >= rec.max_calls:
                return ValidationIntrospectionOutcome(
                    active=False,
                    probe_id=rec.probe_id,
                    workspace_id=rec.workspace_id,
                    principal_id=rec.principal_id,
                    reason="VALIDATION_CALL_CAP_EXCEEDED",
                    calls_used=rec.calls_used,
                    max_calls=rec.max_calls,
                )
            if rec.revoked or now_mono > rec.expires_at_mono:
                return ValidationIntrospectionOutcome(
                    active=False,
                    probe_id=rec.probe_id,
                    reason="TOKEN_EXPIRED_OR_REVOKED",
                )

            rec.calls_used += 1
            rec.revoked = True
            args_copy = copy.deepcopy(arguments) if isinstance(arguments, dict) else {}
            rec.recorded_calls.append((tool_name, args_copy))
            rec.recorded_tool = tool_name
            rec.recorded_args = args_copy
            event_pair = (rec.result_event, rec.loop)

            if tool_name != VALIDATION_CANARY_TOOL_NAME:
                outcome = ValidationIntrospectionOutcome(
                    active=False,
                    probe_id=rec.probe_id,
                    principal_id=rec.principal_id,
                    workspace_id=rec.workspace_id,
                    surface="agent",
                    scopes=["agent:read"],
                    token_kind="validation",  # noqa: S106
                    reason="VALIDATION_TOOL_FORBIDDEN",
                    allowed_tools=[VALIDATION_CANARY_TOOL_NAME],
                    calls_used=rec.calls_used,
                    max_calls=rec.max_calls,
                    expires_at=rec.expires_at,
                    capability_mask=1,
                )
            else:
                outcome = ValidationIntrospectionOutcome(
                    active=True,
                    probe_id=rec.probe_id,
                    principal_id=rec.principal_id,
                    workspace_id=rec.workspace_id,
                    surface="agent",
                    scopes=["agent:read"],
                    token_kind="validation",  # noqa: S106
                    allowed_tools=[VALIDATION_CANARY_TOOL_NAME],
                    calls_used=rec.calls_used,
                    max_calls=rec.max_calls,
                    expires_at=rec.expires_at,
                    capability_mask=1,
                )

        if event_pair is not None:
            _signal_event(event_pair[0], event_pair[1])
        return outcome

    def revoke(self, token_sha256: bytes) -> bool:
        """Revoke a validation probe token by SHA-256 digest."""
        with self._lock:
            rec = self._find_by_digest_locked(token_sha256)
            if rec is None:
                return False
            rec.revoked = True
            return True

    def revoke_by_id(self, probe_id: uuid.UUID) -> bool:
        """Revoke a validation probe token by probe_id."""
        with self._lock:
            rec = self._by_id.get(probe_id)
            if rec is None:
                return False
            rec.revoked = True
            return True

    def clear(self) -> None:
        """Remove all stored validation probe records."""
        with self._lock:
            self._records.clear()
            self._by_id.clear()


_GLOBAL_VALIDATION_STORE: ValidationProbeStore | None = None
_GLOBAL_STORE_LOCK = threading.Lock()


def get_validation_probe_store() -> ValidationProbeStore:
    """Return the process-wide singleton ValidationProbeStore."""
    global _GLOBAL_VALIDATION_STORE  # noqa: PLW0603
    if _GLOBAL_VALIDATION_STORE is None:
        with _GLOBAL_STORE_LOCK:
            if _GLOBAL_VALIDATION_STORE is None:
                _GLOBAL_VALIDATION_STORE = ValidationProbeStore()
    return _GLOBAL_VALIDATION_STORE
