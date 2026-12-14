# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Outbox replay service for Last-Event-ID resumption and anti-harvesting RLS checks (KB-P3-16)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import text

from kanban.realtime.rls_filter import (
    NOTIFICATION_TOPICS,
    WORKSPACE_ALLOWLISTED_TOPICS,
    OutboxEventLike,
    authorize_principal_objects,
    authorize_workspace_principals,
    is_excluded_client_topic,
    is_notification_topic,
    requires_object_id,
)
from kanban.security.scrubber import contains_lone_surrogates

if TYPE_CHECKING:
    from collections.abc import Sequence
    from collections.abc import Set as AbstractSet
    from datetime import datetime

    from sqlalchemy.engine import RowMapping
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "MAX_PG_BIGINT",
    "OutboxReplayer",
    "ReplayResult",
    "ReplayedEvent",
]

DEFAULT_MAX_REPLAY_EVENTS = 500
DEFAULT_RETENTION_MINUTES = 15
MAX_PG_BIGINT: Final[int] = (1 << 63) - 1
_MIN_SCAN_BATCH_SIZE: Final[int] = 500
_MAX_SCAN_BATCH_SIZE: Final[int] = 2000
_MAX_SCAN_BATCHES: Final[int] = 20


@dataclass(frozen=True, slots=True)
class ReplayedEvent:
    """Historical domain event retrieved from outbox_events during connection resume."""

    event_id: str
    channel: str
    topic: str
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    object_id: uuid.UUID | None
    payload: dict[str, Any]
    created_at: datetime

    def to_dict(self) -> dict[str, Any]:
        """Convert replayed event to canonical wire dictionary."""
        return {
            "channel": self.channel,
            "created_at": self.created_at.isoformat(),
            "event_id": self.event_id,
            "object_id": str(self.object_id) if self.object_id is not None else None,
            "payload": self.payload,
            "project_id": str(self.project_id) if self.project_id is not None else None,
            "topic": self.topic,
            "type": "event",
            "workspace_id": str(self.workspace_id),
        }

    def to_sse_frame(self) -> str:
        """Format as Server-Sent Event message frame."""
        data_json = json.dumps(self.to_dict(), separators=(",", ":"), sort_keys=True)
        return f"id: {self.event_id}\nevent: {self.topic}\ndata: {data_json}\n\n"


@dataclass(frozen=True, slots=True)
class ReplayResult:
    """Result of an outbox replay request."""

    resync_required: bool
    latest_event_id: str
    events: list[ReplayedEvent]


@dataclass(slots=True)
class _ReplayScanState:
    """Mutable per-request authorization cache and cursor state for bounded replay scans."""

    workspace_id: uuid.UUID
    principal_id: uuid.UUID
    channel_set: AbstractSet[str]
    target_auth_cache: dict[uuid.UUID, bool] = field(default_factory=dict)
    workspace_auth_cache: bool | None = None


class OutboxReplayer:
    """Service querying transactional outbox history with anti-harvesting RLS checks."""

    def __init__(
        self,
        *,
        max_events: int = DEFAULT_MAX_REPLAY_EVENTS,
        retention_minutes: int = DEFAULT_RETENTION_MINUTES,
    ) -> None:
        """Initialize replayer with maximum batch size and retention window in minutes."""
        self._max_events = max_events
        self._retention_minutes = retention_minutes

    async def _check_retention_workspace(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        last_seq: int,
    ) -> tuple[bool, int]:
        """Fallback workspace-wide retention check when caller channel scope is absent."""
        stats_stmt = text(
            "SELECT min_seq, max_seq, overall_max "
            "FROM get_outbox_retention_stats(:ws_id, :retention_minutes)"
        )
        stats_res = await session.execute(
            stats_stmt,
            {
                "ws_id": workspace_id,
                "retention_minutes": self._retention_minutes,
            },
        )
        row = stats_res.mappings().first()
        min_seq = int(row["min_seq"]) if row else 0
        max_seq = int(row["max_seq"]) if row else 0
        overall_max = int(row["overall_max"]) if row else 0

        if min_seq > 0 and last_seq < min_seq:
            return True, max_seq

        if min_seq == 0 and max_seq == 0:
            if overall_max > 0 and last_seq < overall_max:
                return True, overall_max
            return False, last_seq

        return False, max_seq

    async def _check_retention(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        last_seq: int,
        *,
        principal_id: uuid.UUID | None = None,
        channel_set: AbstractSet[str] | None = None,
    ) -> tuple[bool, int]:
        """Check if last_seq is valid or expired, scoped to caller channels when provided."""
        if principal_id is None or channel_set is None:
            return await self._check_retention_workspace(session, workspace_id, last_seq)

        if not channel_set:
            return False, last_seq

        (
            authorized_events,
            highest_seq,
            exceeded_limit,
            scan_cap_hit,
        ) = await self._scan_authorized_events(
            session,
            _ReplayScanState(
                workspace_id=workspace_id,
                principal_id=principal_id,
                channel_set=channel_set,
            ),
            last_seq=last_seq,
            max_events=self._max_events,
        )
        needs_resync = (last_seq == 0 and bool(authorized_events)) or exceeded_limit or scan_cap_hit
        return needs_resync, highest_seq

    @staticmethod
    def _match_notification_channel(
        channel_set: AbstractSet[str],
        payload: dict[str, Any] | None,
        principal_id: uuid.UUID | None,
    ) -> str | None:
        """Determine recipient-only channel for notification events."""
        if principal_id is None or not isinstance(payload, dict):
            return None
        recipient_raw = payload.get("recipient_principal_id")
        if not recipient_raw:
            return None
        try:
            recipient_uuid = uuid.UUID(str(recipient_raw))
        except (ValueError, TypeError, AttributeError):
            return None
        if recipient_uuid != principal_id:
            return None
        for chan in ("notifications:self", f"user:{principal_id}"):
            if chan in channel_set:
                return chan
        return None

    @staticmethod
    def _match_channel(
        channel_set: AbstractSet[str],
        ws_id: uuid.UUID,
        proj_id: uuid.UUID | None,
        obj_id: uuid.UUID | None,
        *,
        topic: str | None = None,
    ) -> str | None:
        """Determine matching subscribed channel pattern for event."""
        if obj_id is not None:
            issue_chan = f"issue:{obj_id}"
            if issue_chan in channel_set:
                return issue_chan
            doc_chan = f"doc:{obj_id}"
            if doc_chan in channel_set:
                return doc_chan

        if proj_id is not None:
            proj_chan = f"project:{proj_id}"
            if proj_chan in channel_set:
                return proj_chan

        if requires_object_id(topic) and "workspace:stickies" in channel_set:
            return "workspace:stickies"

        ws_chan = f"workspace:{ws_id}"
        if ws_chan in channel_set:
            return ws_chan

        return None

    def _build_candidate_event(
        self,
        row: RowMapping,
        scan_state: _ReplayScanState,
    ) -> tuple[ReplayedEvent, uuid.UUID | None, bool] | None:
        """Convert one outbox row into a candidate event if it matches caller scope."""
        row_ws_id = uuid.UUID(str(row["workspace_id"]))
        if row_ws_id != scan_state.workspace_id:
            return None

        row_topic = str(row["topic"])
        if is_excluded_client_topic(row_topic):
            return None

        row_obj_id = uuid.UUID(str(row["object_id"])) if row["object_id"] else None
        if requires_object_id(row_topic) and row_obj_id is None:
            return None

        row_proj_id = uuid.UUID(str(row["project_id"])) if row["project_id"] else None
        row_payload = dict(row["payload"]) if isinstance(row["payload"], dict) else {}
        is_notif = row_topic in NOTIFICATION_TOPICS or is_notification_topic(row_topic)
        matching_channel = (
            self._match_notification_channel(
                scan_state.channel_set, row_payload, scan_state.principal_id
            )
            if is_notif
            else self._match_channel(
                scan_state.channel_set, row_ws_id, row_proj_id, row_obj_id, topic=row_topic
            )
        )
        if matching_channel is None:
            return None

        target_id = row_obj_id if row_obj_id is not None else row_proj_id
        if (
            target_id is None
            and not is_notif
            and row_topic.strip().lower() not in WORKSPACE_ALLOWLISTED_TOPICS
        ):
            return None

        return (
            ReplayedEvent(
                event_id=str(row["seq"]),
                channel=matching_channel,
                topic=row_topic,
                workspace_id=row_ws_id,
                project_id=row_proj_id,
                object_id=row_obj_id,
                payload=row_payload,
                created_at=row["created_at"],
            ),
            target_id,
            is_notif,
        )

    def _collect_batch_candidates(
        self,
        rows: Sequence[RowMapping],
        scan_state: _ReplayScanState,
    ) -> tuple[list[tuple[ReplayedEvent, uuid.UUID | None, bool]], list[uuid.UUID], bool]:
        """Filter raw outbox rows by workspace, topic, and caller-subscribed channels."""
        candidates: list[tuple[ReplayedEvent, uuid.UUID | None, bool]] = []
        uncached_targets: list[uuid.UUID] = []
        seen_uncached: set[uuid.UUID] = set()
        needs_ws_auth = False

        for row in rows:
            candidate = self._build_candidate_event(row, scan_state)
            if candidate is None:
                continue
            _, target_id, is_notif = candidate
            if target_id is not None:
                if target_id not in scan_state.target_auth_cache and target_id not in seen_uncached:
                    uncached_targets.append(target_id)
                    seen_uncached.add(target_id)
            elif not is_notif and scan_state.workspace_auth_cache is None:
                needs_ws_auth = True
            candidates.append(candidate)

        return candidates, uncached_targets, needs_ws_auth

    async def _authorize_batch_candidates(
        self,
        session: AsyncSession,
        scan_state: _ReplayScanState,
        candidates: list[tuple[ReplayedEvent, uuid.UUID | None, bool]],
        uncached_targets: list[uuid.UUID],
        *,
        needs_ws_auth: bool,
    ) -> list[ReplayedEvent]:
        """Authorize candidate events using per-request cached object and workspace checks."""
        if not candidates:
            return []

        if uncached_targets:
            authorized_targets = await authorize_principal_objects(
                session,
                workspace_id=scan_state.workspace_id,
                principal_id=scan_state.principal_id,
                object_ids=uncached_targets,
            )
            for tid in uncached_targets:
                scan_state.target_auth_cache[tid] = tid in authorized_targets

        if needs_ws_auth and scan_state.workspace_auth_cache is None:
            ws_principals = await authorize_workspace_principals(
                session,
                workspace_id=scan_state.workspace_id,
                candidate_principals=[scan_state.principal_id],
            )
            scan_state.workspace_auth_cache = scan_state.principal_id in ws_principals

        ws_allowed = bool(scan_state.workspace_auth_cache)
        return [
            event
            for event, target_id, is_notif in candidates
            if (is_notif and target_id is None)
            or (target_id is not None and scan_state.target_auth_cache.get(target_id, False))
            or (not is_notif and target_id is None and ws_allowed)
        ]

    async def _scan_authorized_events(
        self,
        session: AsyncSession,
        scan_state: _ReplayScanState,
        *,
        last_seq: int,
        max_events: int,
    ) -> tuple[list[ReplayedEvent], int, bool, bool]:
        """Scan retained outbox rows in bounded batches, returning caller-authorized events."""
        batch_limit = min(max(max_events + 1, _MIN_SCAN_BATCH_SIZE), _MAX_SCAN_BATCH_SIZE)
        cursor_seq = last_seq
        authorized_events: list[ReplayedEvent] = []
        highest_authorized_seq = last_seq
        exceeded_limit = False
        scan_cap_hit = False

        events_stmt = text(
            "SELECT id, seq, workspace_id, project_id, object_id, topic, payload, created_at "
            "FROM fetch_replay_outbox_events(:ws_id, :last_seq, :retention_minutes, :limit)"
        )

        for _ in range(_MAX_SCAN_BATCHES):
            events_res = await session.execute(
                events_stmt,
                {
                    "ws_id": scan_state.workspace_id,
                    "last_seq": cursor_seq,
                    "retention_minutes": self._retention_minutes,
                    "limit": batch_limit,
                },
            )
            rows: Sequence[RowMapping] = events_res.mappings().all()
            if not rows:
                break

            next_cursor = int(rows[-1]["seq"])
            if next_cursor <= cursor_seq:
                break
            cursor_seq = next_cursor

            candidates, uncached_targets, needs_ws_auth = self._collect_batch_candidates(
                rows, scan_state
            )
            authorized_batch = await self._authorize_batch_candidates(
                session,
                scan_state,
                candidates,
                uncached_targets,
                needs_ws_auth=needs_ws_auth,
            )
            for event in authorized_batch:
                ev_seq = int(event.event_id)
                highest_authorized_seq = max(highest_authorized_seq, ev_seq)
                authorized_events.append(event)
                if len(authorized_events) > max_events:
                    exceeded_limit = True
                    break

            if exceeded_limit or len(rows) < batch_limit:
                break
        else:
            scan_cap_hit = True

        return authorized_events, highest_authorized_seq, exceeded_limit, scan_cap_hit

    async def _fetch_and_filter_events(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        channel_set: AbstractSet[str],
        last_seq: int,
    ) -> list[ReplayedEvent]:
        """Fetch candidate rows in bounded batches and filter each against delivery-time RLS."""
        events, _, _, _ = await self._scan_authorized_events(
            session,
            _ReplayScanState(
                workspace_id=workspace_id,
                principal_id=principal_id,
                channel_set=channel_set,
            ),
            last_seq=last_seq,
            max_events=self._max_events,
        )
        return events[: self._max_events]

    @staticmethod
    def _parse_cursor(last_event_id: str | int) -> int | None:
        """Parse non-negative 64-bit integer replay cursor, or return None if invalid."""
        if isinstance(last_event_id, bool):
            return None
        raw_cursor = str(last_event_id).strip()
        if (
            not raw_cursor
            or contains_lone_surrogates(raw_cursor)
            or not raw_cursor.isascii()
            or not raw_cursor.isdigit()
        ):
            return None
        last_seq = int(raw_cursor)
        if last_seq < 0 or last_seq > MAX_PG_BIGINT:
            return None
        return last_seq

    async def replay_events(
        self,
        session: AsyncSession,
        *,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
        channels: Sequence[str] | AbstractSet[str],
        last_event_id: str | int,
    ) -> ReplayResult:
        """Replay missed events for channels, filtering each event through current RLS."""
        last_seq = self._parse_cursor(last_event_id)
        if last_seq is None:
            return ReplayResult(resync_required=True, latest_event_id="0", events=[])

        channel_set = set(channels)
        if not channel_set:
            return ReplayResult(resync_required=False, latest_event_id=str(last_seq), events=[])

        (
            authorized_events,
            highest_authorized_seq,
            exceeded_limit,
            scan_cap_hit,
        ) = await self._scan_authorized_events(
            session,
            _ReplayScanState(
                workspace_id=workspace_id,
                principal_id=principal_id,
                channel_set=channel_set,
            ),
            last_seq=last_seq,
            max_events=self._max_events,
        )

        # A zero cursor with >=1 authorized retained events indicates the client has no
        # prior anchor inside retention; require resync with caller-scoped latest_event_id.
        if last_seq == 0 and authorized_events:
            return ReplayResult(
                resync_required=True,
                latest_event_id=str(highest_authorized_seq),
                events=[],
            )

        if exceeded_limit or scan_cap_hit:
            return ReplayResult(
                resync_required=True,
                latest_event_id=str(highest_authorized_seq),
                events=[],
            )

        return ReplayResult(
            resync_required=False,
            latest_event_id=str(highest_authorized_seq),
            events=authorized_events,
        )


@dataclass(frozen=True, slots=True)
class _SimpleEnvelope(OutboxEventLike):
    workspace_id: uuid.UUID
    object_id: uuid.UUID | None
    project_id: uuid.UUID | None
    topic: str = ""
    payload: dict[str, Any] | None = None
