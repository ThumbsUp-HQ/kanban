# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Telemetry beacon ingestion endpoint for client-observed Meatloaf metrics (KAN-588)."""

from __future__ import annotations

import uuid
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Issue, IssueComment
from kanban.achievements.evaluator import (
    apply_metric_signal_and_notify,
    consume_sparkle_nonce,
    record_mascot_boop,
)
from kanban.achievements.rules import (
    MIN_FULL_READ_DWELL_MS,
    UNIQUE_DEDUP_TTL_SECONDS,
    VALID_SHORTCUT_KEYS,
    VALID_WIKI_CHAPTER_SLUGS,
    make_dedup_key,
)
from kanban.achievements.schemas import (
    TelemetryBatchRequest,
    TelemetryBatchResponse,
    TelemetryEventPayload,
)
from kanban.api.deps import PrincipalContext, get_principal, get_rls_session
from kanban.security.permissions import Capability, evaluate_capabilities
from kanban.security.ratelimit import RateLimitPolicy, rate_limited

router = APIRouter(tags=["telemetry"])

Caller = Annotated[PrincipalContext, Depends(get_principal)]
Session = Annotated[AsyncSession, Depends(get_rls_session)]

TELEMETRY_METRICS_RATE_LIMIT: Final[RateLimitPolicy] = RateLimitPolicy(
    name="telemetry_metrics_principal",
    limit=60,
    window_seconds=60,
    fail_mode="open",
)

type _EventOutcome = tuple[Literal["accepted", "deduped", "rejected"], int]


async def _principal_rate_key(request: Request) -> list[str]:
    """Extract authenticated workspace + principal identifier for rate limiting."""
    caller = await get_principal(request)
    return [str(caller.workspace_id), str(caller.principal_id)]


async def _is_dedup_present(session: AsyncSession, dedup_key: bytes) -> bool:
    res = await session.execute(
        text("SELECT kb_infra.check_metric_dedup_present(:k)"),
        {"k": dedup_key},
    )
    return bool(res.scalar_one())


def _parse_uuid(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


async def _authorize_full_read_target(
    session: AsyncSession,
    caller: PrincipalContext,
    event: TelemetryEventPayload,
) -> bool:
    """Verify Capability.VIEW on the target object for full_read telemetry beacons."""
    raw_id = (event.object_id or "").strip()
    if not raw_id or event.object_kind is None:
        return False

    parsed_uuid = _parse_uuid(raw_id)
    if event.object_kind == "wiki" and parsed_uuid is None:
        return raw_id in VALID_WIKI_CHAPTER_SLUGS
    if parsed_uuid is None:
        return False

    target_obj_id = parsed_uuid
    if event.object_kind == "comment":
        comment_issue_id = (
            await session.execute(
                select(IssueComment.issue_id).where(IssueComment.id == parsed_uuid)
            )
        ).scalar_one_or_none()
        if comment_issue_id is not None:
            target_obj_id = comment_issue_id
        else:
            issue_exists = (
                await session.execute(select(Issue.id).where(Issue.id == parsed_uuid))
            ).scalar_one_or_none()
            if issue_exists is None:
                return False

    caps = await evaluate_capabilities(session, caller, target_obj_id)
    return Capability.VIEW in caps


async def _process_full_read(
    session: AsyncSession,
    caller: PrincipalContext,
    event: TelemetryEventPayload,
) -> _EventOutcome:
    if (
        event.dwell_ms is None
        or event.dwell_ms < MIN_FULL_READ_DWELL_MS
        or not await _authorize_full_read_target(session, caller, event)
        or event.object_id is None
        or event.object_kind is None
    ):
        return "rejected", 0

    obj_id_str = event.object_id.strip()
    revision = (event.content_revision or "v1").strip() or "v1"
    dedup_key = make_dedup_key(
        "full_read",
        str(caller.workspace_id),
        str(caller.principal_id),
        event.object_kind,
        obj_id_str,
        revision,
    )
    if await _is_dedup_present(session, dedup_key):
        return "deduped", 0

    metric_key = (
        "view.full_read.comment_thread" if event.object_kind == "comment" else "view.full_read.any"
    )
    unlocked = await apply_metric_signal_and_notify(
        session,
        workspace_id=caller.workspace_id,
        principal_id=caller.principal_id,
        metric_key=metric_key,
        actor_channel=caller.actor_channel,
        delta=1,
        dedup_key=dedup_key,
        dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
        transaction_ref=f"telemetry:full_read:{event.object_kind}:{obj_id_str}",
        metadata={
            "object_kind": event.object_kind,
            "object_id": obj_id_str,
            "content_revision": revision,
            "dwell_ms": event.dwell_ms,
        },
    )
    return "accepted", len(unlocked)


async def _process_sparkle_accepted(
    session: AsyncSession,
    caller: PrincipalContext,
    event: TelemetryEventPayload,
) -> _EventOutcome:
    comp_id = (event.completion_id or "").strip()
    if not comp_id or not await consume_sparkle_nonce(session, caller.principal_id, comp_id):
        return "rejected", 0

    unlocked = await apply_metric_signal_and_notify(
        session,
        workspace_id=caller.workspace_id,
        principal_id=caller.principal_id,
        metric_key="ai.assist.accepted",
        actor_channel=caller.actor_channel,
        delta=1,
        transaction_ref=f"sparkle:{comp_id}",
        metadata={"source": "sparkle_accepted", "completion_id": comp_id},
    )
    return "accepted", len(unlocked)


async def _process_shortcut_used(
    session: AsyncSession,
    caller: PrincipalContext,
    event: TelemetryEventPayload,
) -> _EventOutcome:
    shortcut = (event.shortcut_key or "").strip().lower()
    if not shortcut or shortcut not in VALID_SHORTCUT_KEYS:
        return "rejected", 0

    dedup_key = make_dedup_key(
        "shortcut_distinct",
        str(caller.workspace_id),
        str(caller.principal_id),
        shortcut,
    )
    if await _is_dedup_present(session, dedup_key):
        return "deduped", 0

    unlocked = await apply_metric_signal_and_notify(
        session,
        workspace_id=caller.workspace_id,
        principal_id=caller.principal_id,
        metric_key="ux.keyboard_shortcuts_25",
        actor_channel="human",
        delta=1,
        dedup_key=dedup_key,
        dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
        transaction_ref=f"shortcut:{shortcut}",
        metadata={"shortcut_key": shortcut},
    )
    return "accepted", len(unlocked)


async def _process_theme_dark(
    session: AsyncSession,
    caller: PrincipalContext,
) -> _EventOutcome:
    dedup_key = make_dedup_key(
        "theme_dark",
        str(caller.workspace_id),
        str(caller.principal_id),
    )
    if await _is_dedup_present(session, dedup_key):
        return "deduped", 0

    unlocked = await apply_metric_signal_and_notify(
        session,
        workspace_id=caller.workspace_id,
        principal_id=caller.principal_id,
        metric_key="ux.dark_theme_enabled",
        actor_channel="human",
        delta=1,
        dedup_key=dedup_key,
        dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
        transaction_ref="telemetry:theme_dark",
    )
    return "accepted", len(unlocked)


async def _process_mascot_boop(
    session: AsyncSession,
    caller: PrincipalContext,
) -> _EventOutcome:
    unlocked = await record_mascot_boop(
        session,
        workspace_id=caller.workspace_id,
        principal_id=caller.principal_id,
    )
    return "accepted", len(unlocked)


async def _process_single_event(
    session: AsyncSession,
    caller: PrincipalContext,
    event: TelemetryEventPayload,
) -> _EventOutcome:
    if event.event_kind == "full_read":
        return await _process_full_read(session, caller, event)
    if event.event_kind == "sparkle_accepted":
        return await _process_sparkle_accepted(session, caller, event)
    if event.event_kind == "shortcut_used":
        return await _process_shortcut_used(session, caller, event)
    if event.event_kind == "theme_dark":
        return await _process_theme_dark(session, caller)

    return await _process_mascot_boop(session, caller)


@router.post(
    "/telemetry/metrics",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=TelemetryBatchResponse,
    summary="Ingest client achievement telemetry beacons",
    dependencies=[
        Depends(rate_limited(TELEMETRY_METRICS_RATE_LIMIT, key_func=_principal_rate_key))
    ],
)
async def ingest_telemetry_metrics(
    body: TelemetryBatchRequest,
    caller: Caller,
    session: Session,
) -> TelemetryBatchResponse:
    """Validate and apply batched client telemetry signals (max 20 events)."""
    if caller.owner_kind == "service_bot" or caller.token_kind == "workload":  # noqa: S105
        return TelemetryBatchResponse(
            accepted=0,
            deduped=0,
            rejected=len(body.events),
            unlocked_count=0,
        )

    counts = {"accepted": 0, "deduped": 0, "rejected": 0}
    unlocked_count = 0

    for event in body.events:
        outcome, unlocked_delta = await _process_single_event(session, caller, event)
        counts[outcome] += 1
        unlocked_count += unlocked_delta

    return TelemetryBatchResponse(
        accepted=counts["accepted"],
        deduped=counts["deduped"],
        rejected=counts["rejected"],
        unlocked_count=unlocked_count,
    )
