# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""PostgreSQL-backed Meatloaf achievement evaluator and domain hooks (KAN-588)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import event, func, insert, select, text

from database.models import (
    ActivityRecord,
    Cycle,
    Issue,
    McpApiKey,
    Module,
    ObjectKind,
    ObjectLink,
    ObjectRecord,
    OutboxEvent,
    Principal,
    ProjectRepoBinding,
    UserPreference,
    WorkflowHookInvocation,
    WorkflowState,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from kanban.achievements.rules import (
    DAILY_TRIAGE_THRESHOLD,
    MASCOT_BOOP_FAST_COUNT,
    SNAPBACK_TTL_SECONDS,
    SPARKLE_NONCE_TTL_SECONDS,
    STALE_BACKLOG_DAYS,
    UNIQUE_DEDUP_TTL_SECONDS,
    derive_simple_signals_for_activity,
    evaluate_boop_sliding_window,
    is_crazy_ideas_state,
    is_dash_or_external_url,
    is_valid_gate_approved_payload,
    make_dedup_key,
    should_silence_toast,
)
from kanban.achievements.schemas import (
    ActorChannel,
    MetricSignalSpec,
    Rarity,
    StreakMode,
    UnlockedAchievement,
)
from kanban.realtime.rls_filter import ACHIEVEMENT_NOTIFICATION_TOPIC
from kanban.services.activity import (
    EVENT_CATEGORY,
    ActivityEnvelope,
    ActivityEventType,
    EphemeralEnvelope,
    _listeners,
    register_activity_listener,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from sqlalchemy.ext.asyncio import AsyncSession

    from database.session import RLSSessionFactory
    from kanban.api.deps import PrincipalContext

logger = logging.getLogger("kanban.achievements.evaluator")

_registered = False
_MAX_BOOP_TRACKED_USERS = 10_000
_BOOP_WINDOW_MAXLEN = 64
_BOOP_LOCK = threading.Lock()
_BOOP_WINDOWS: OrderedDict[tuple[uuid.UUID, uuid.UUID], deque[datetime]] = OrderedDict()


@dataclass(frozen=True, slots=True)
class _EvalContext:
    """Bundled context passed to conditional domain evaluators."""

    event_type: str
    workspace_id: uuid.UUID
    principal_id: uuid.UUID
    actor_channel: ActorChannel
    object_id: uuid.UUID | None
    payload: Mapping[str, Any]
    tx_ref: str | None
    now_utc: datetime


def _now_utc(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


async def mint_metric_nonce(
    session: AsyncSession,
    dedup_key: bytes,
    ttl_seconds: int = SPARKLE_NONCE_TTL_SECONDS,
) -> bool:
    """Persist a single-use or time-bounded nonce in kb_infra.metric_dedup_ledger."""
    res = await session.execute(
        text("SELECT kb_infra.mint_metric_nonce(:dedup_key, :ttl_seconds)"),
        {"dedup_key": dedup_key, "ttl_seconds": ttl_seconds},
    )
    return bool(res.scalar_one())


async def consume_metric_nonce(session: AsyncSession, dedup_key: bytes) -> bool:
    """Atomically consume an unexpired nonce from kb_infra.metric_dedup_ledger."""
    res = await session.execute(
        text("SELECT kb_infra.consume_metric_nonce(:dedup_key)"),
        {"dedup_key": dedup_key},
    )
    return bool(res.scalar_one())


async def mint_sparkle_nonce(
    session: AsyncSession,
    principal_id: uuid.UUID,
    completion_id: str,
    ttl_seconds: int = SPARKLE_NONCE_TTL_SECONDS,
) -> bool:
    """Mint a single-use 5-minute Sparkle completion nonce bound to principal_id."""
    key = make_dedup_key("sparkle_nonce", str(principal_id), completion_id)
    return await mint_metric_nonce(session, key, ttl_seconds=ttl_seconds)


async def consume_sparkle_nonce(
    session: AsyncSession,
    principal_id: uuid.UUID,
    completion_id: str,
) -> bool:
    """Consume a single-use Sparkle completion nonce bound to principal_id."""
    key = make_dedup_key("sparkle_nonce", str(principal_id), completion_id)
    return await consume_metric_nonce(session, key)


async def _get_notification_prefs(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> tuple[str, datetime | None]:
    stmt = select(
        UserPreference.achievement_toast_mode,
        UserPreference.achievement_focus_mute_until,
    ).where(
        UserPreference.principal_id == principal_id,
        UserPreference.workspace_id == workspace_id,
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return "all", None
    raw_mode, raw_mute = row
    mode = raw_mode if raw_mode in ("all", "rare_plus", "silent") else "all"
    return mode, raw_mute


async def _emit_unlock_notifications(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    unlocked_items: list[UnlockedAchievement],
) -> None:
    if not unlocked_items:
        return

    now_utc = _now_utc()
    toast_mode, focus_mute_until = await _get_notification_prefs(
        session, workspace_id, principal_id
    )
    focus_mute_active = focus_mute_until is not None and _now_utc(focus_mute_until) > now_utc
    for item in unlocked_items:
        silent = should_silence_toast(toast_mode, item.rarity) or focus_mute_active
        payload: dict[str, Any] = {
            "topic": ACHIEVEMENT_NOTIFICATION_TOPIC,
            "recipient_principal_id": str(principal_id),
            "event": "ACHIEVEMENT_UNLOCKED",
            "achievement_id": str(item.achievement_id),
            "slug": item.slug,
            "series_slug": item.series_slug,
            "tier": item.tier,
            "title": item.title,
            "description": item.description,
            "rarity": item.rarity,
            "category": item.category,
            "icon_asset_path": item.icon_asset_path,
            "metric_key": item.metric_key,
            "metric_value": item.metric_value,
            "threshold_value": item.threshold_value,
            "unlocked_at": item.unlocked_at.isoformat(),
            "silent": silent,
        }
        await session.execute(
            insert(OutboxEvent)
            .inline()
            .values(
                workspace_id=workspace_id,
                project_id=None,
                object_id=None,
                topic=ACHIEVEMENT_NOTIFICATION_TOPIC,
                payload=payload,
            )
        )


async def apply_metric_signal_and_notify(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    metric_key: str,
    actor_channel: ActorChannel = "human",
    delta: int = 1,
    streak_mode: StreakMode = "none",
    dedup_key: bytes | None = None,
    dedup_ttl_seconds: int = 0,
    transaction_ref: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> list[UnlockedAchievement]:
    """Mutate counter/streak via SECURITY DEFINER RPC and emit outbox events for unlocks."""
    meta_json = json.dumps(dict(metadata or {}), ensure_ascii=False)
    stmt = text(
        "SELECT achievement_id, slug, series_slug, tier, title, description, "
        "       category, rarity, icon_asset_path, metric_key, metric_value, "
        "       threshold_value, unlocked_at, trigger_channel "
        "FROM kb_infra.apply_metric_signal("
        "    :workspace_id, :principal_id, :metric_key, :actor_channel, "
        "    :delta, :streak_mode, :dedup_key, :dedup_ttl_seconds, "
        "    :transaction_ref, CAST(:metadata AS jsonb)"
        ")"
    )
    res = await session.execute(
        stmt,
        {
            "workspace_id": workspace_id,
            "principal_id": principal_id,
            "metric_key": metric_key,
            "actor_channel": actor_channel,
            "delta": delta,
            "streak_mode": streak_mode,
            "dedup_key": dedup_key,
            "dedup_ttl_seconds": dedup_ttl_seconds,
            "transaction_ref": transaction_ref,
            "metadata": meta_json,
        },
    )
    rows = res.mappings().all()
    unlocked: list[UnlockedAchievement] = [
        UnlockedAchievement(
            achievement_id=uuid.UUID(str(row["achievement_id"])),
            slug=str(row["slug"]),
            series_slug=str(row["series_slug"]) if row["series_slug"] is not None else None,
            tier=int(row["tier"]) if row["tier"] is not None else None,
            title=str(row["title"]),
            description=str(row["description"]),
            category=str(row["category"]),
            rarity=cast("Rarity", str(row["rarity"])),
            icon_asset_path=str(row["icon_asset_path"]),
            metric_key=str(row["metric_key"]),
            metric_value=int(row["metric_value"]),
            threshold_value=int(row["threshold_value"]),
            unlocked_at=row["unlocked_at"],
            trigger_channel=cast("ActorChannel", str(row["trigger_channel"])),
        )
        for row in rows
    ]
    if unlocked:
        await _emit_unlock_notifications(session, workspace_id, principal_id, unlocked)
    return unlocked


async def _dispatch_signals(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    signals: list[MetricSignalSpec],
) -> list[UnlockedAchievement]:
    unlocked_all: list[UnlockedAchievement] = []
    for sig in signals:
        unlocked = await apply_metric_signal_and_notify(
            session,
            workspace_id=workspace_id,
            principal_id=principal_id,
            metric_key=sig.metric_key,
            actor_channel=sig.actor_channel,
            delta=sig.delta,
            streak_mode=sig.streak_mode,
            dedup_key=sig.dedup_key,
            dedup_ttl_seconds=sig.dedup_ttl_seconds,
            transaction_ref=sig.transaction_ref,
            metadata=sig.metadata,
        )
        unlocked_all.extend(unlocked)
    return unlocked_all


def _is_non_attributable_principal_ctx(principal_ctx: Any) -> bool:  # noqa: ANN401
    if principal_ctx is None:
        return False
    owner_kind = getattr(principal_ctx, "owner_kind", None)
    token_kind = getattr(principal_ctx, "token_kind", None)
    return owner_kind == "service_bot" or token_kind == "workload"  # noqa: S105


def _resolve_actor_channel(session: AsyncSession) -> ActorChannel:
    raw_channel = session.info.get("actor_channel")
    if raw_channel in ("human", "agent_delegated"):
        return cast("ActorChannel", raw_channel)

    principal_ctx = session.info.get("principal_context")
    if principal_ctx is not None:
        ctx_channel = getattr(principal_ctx, "actor_channel", None)
        if ctx_channel in ("human", "agent_delegated"):
            return cast("ActorChannel", ctx_channel)

    rls_ctx = session.info.get("rls_context")
    if rls_ctx is not None and getattr(rls_ctx, "agent_principal_id", None) is not None:
        return "agent_delegated"

    return "human"


_GATE_ATTRIBUTION_EVENT_TYPES: frozenset[str] = frozenset(
    {
        ActivityEventType.GATE_APPROVED.value,
        ActivityEventType.GATE_REJECTED.value,
        ActivityEventType.GATE_ABORTED_STALE.value,
        ActivityEventType.GATE_TIMED_OUT.value,
        ActivityEventType.SYNC_HOOK_REJECTED.value,
    }
)
_DEGRADED_HOOK_INVOCATION_STATUSES: frozenset[str] = frozenset(
    {"error", "timed_out", "rejected", "skipped"}
)
_PASSED_HOOK_INVOCATION_STATUSES: frozenset[str] = frozenset({"allowed", "mutated"})


async def _resolve_gate_execution_actor_channel(
    session: AsyncSession,
    *,
    exec_uuid: uuid.UUID,
    workspace_id: uuid.UUID,
    payload: Mapping[str, Any],
) -> ActorChannel:
    """Resolve consistent actor_channel for gate approvals, rejections, and timeouts."""
    payload_ch = payload.get("actor_channel")
    if payload_ch in ("human", "agent_delegated"):
        return cast("ActorChannel", payload_ch)

    inv_outputs = (
        (
            await session.execute(
                select(WorkflowHookInvocation.output_json)
                .where(
                    WorkflowHookInvocation.execution_id == exec_uuid,
                    WorkflowHookInvocation.workspace_id == workspace_id,
                )
                .order_by(WorkflowHookInvocation.started_at.asc())
            )
        )
        .scalars()
        .all()
    )
    for out in inv_outputs:
        if isinstance(out, dict):
            ch = out.get("actor_channel")
            if ch in ("human", "agent_delegated"):
                return cast("ActorChannel", ch)

    pending_payloads = (
        (
            await session.execute(
                select(ActivityRecord.payload)
                .where(
                    ActivityRecord.workspace_id == workspace_id,
                    ActivityRecord.event_type == ActivityEventType.GATE_PENDING.value,
                )
                .order_by(ActivityRecord.recorded_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    exec_str = str(exec_uuid)
    for p in pending_payloads:
        if isinstance(p, dict) and str(p.get("execution_id") or "") == exec_str:
            ch = p.get("actor_channel")
            if ch in ("human", "agent_delegated"):
                return cast("ActorChannel", ch)

    return _resolve_actor_channel(session)


async def _resolve_target_principal_and_channel(
    session: AsyncSession,
    *,
    event_type: str,
    workspace_id: uuid.UUID,
    actor_principal_id: uuid.UUID | None,
    payload: Mapping[str, Any],
) -> tuple[uuid.UUID, ActorChannel] | None:
    if event_type in _GATE_ATTRIBUTION_EVENT_TYPES:
        exec_id_raw = payload.get("execution_id")
        if exec_id_raw and not isinstance(exec_id_raw, bool):
            with contextlib.suppress(ValueError, TypeError):
                exec_uuid = uuid.UUID(str(exec_id_raw))
                invoker_id = (
                    await session.execute(
                        select(WorkflowTransitionExecution.invoking_principal_id).where(
                            WorkflowTransitionExecution.id == exec_uuid,
                            WorkflowTransitionExecution.workspace_id == workspace_id,
                        )
                    )
                ).scalar_one_or_none()
                if invoker_id is not None:
                    inv_type = (
                        await session.execute(
                            select(Principal.principal_type).where(Principal.id == invoker_id)
                        )
                    ).scalar_one_or_none()
                    if inv_type == "USER":
                        gate_channel = await _resolve_gate_execution_actor_channel(
                            session,
                            exec_uuid=exec_uuid,
                            workspace_id=workspace_id,
                            payload=payload,
                        )
                        return invoker_id, gate_channel

    principal_ctx = session.info.get("principal_context")
    if _is_non_attributable_principal_ctx(principal_ctx):
        return None

    payload_ch = payload.get("actor_channel")
    is_gate_event = event_type in _GATE_ATTRIBUTION_EVENT_TYPES
    actor_channel: ActorChannel = (
        cast("ActorChannel", payload_ch)
        if (is_gate_event and payload_ch in ("human", "agent_delegated"))
        else _resolve_actor_channel(session)
    )
    if actor_principal_id is None or actor_principal_id == uuid.UUID(int=0):
        return None

    p_type = (
        await session.execute(
            select(Principal.principal_type).where(Principal.id == actor_principal_id)
        )
    ).scalar_one_or_none()

    if p_type == "USER":
        return actor_principal_id, actor_channel

    return None


async def _verify_real_gate_execution_pass(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    payload: Mapping[str, Any],
) -> bool:
    """Verify execution and >=1 enabled non-degraded hook invocation in workspace_id."""
    if not is_valid_gate_approved_payload(payload):
        return False

    try:
        exec_uuid = uuid.UUID(str(payload["execution_id"]))
    except (ValueError, TypeError, AttributeError):
        return False

    exec_row = (
        await session.execute(
            select(
                WorkflowTransitionExecution.status,
                WorkflowTransitionExecution.verdict_json,
            ).where(
                WorkflowTransitionExecution.id == exec_uuid,
                WorkflowTransitionExecution.workspace_id == workspace_id,
            )
        )
    ).first()
    if exec_row is None or exec_row[0] != "approved":
        return False

    verdict = exec_row[1] if isinstance(exec_row[1], dict) else {}
    if (
        verdict.get("fail_open_warn")
        or verdict.get("gate_bypassed")
        or verdict.get("gate_evaluated") is False
    ):
        return False

    inv_rows = (
        await session.execute(
            select(
                WorkflowHookInvocation.status,
                WorkflowTransitionHook.is_enabled,
            )
            .outerjoin(
                WorkflowTransitionHook,
                WorkflowTransitionHook.id == WorkflowHookInvocation.hook_id,
            )
            .where(
                WorkflowHookInvocation.execution_id == exec_uuid,
                WorkflowHookInvocation.workspace_id == workspace_id,
            )
        )
    ).all()
    if not inv_rows or any(
        str(status) in _DEGRADED_HOOK_INVOCATION_STATUSES for status, _ in inv_rows
    ):
        return False

    return any(
        is_enabled is True and str(status) in _PASSED_HOOK_INVOCATION_STATUSES
        for status, is_enabled in inv_rows
    )


async def _evaluate_issue_created_extras(
    session: AsyncSession,
    ctx: _EvalContext,
) -> list[MetricSignalSpec]:
    if ctx.object_id is None:
        return []
    state_name = (
        await session.execute(
            select(WorkflowState.name)
            .join(Issue, Issue.state_id == WorkflowState.id)
            .where(Issue.id == ctx.object_id)
        )
    ).scalar_one_or_none()
    if is_crazy_ideas_state(state_name):
        return [
            MetricSignalSpec(
                metric_key="workflow.crazy_idea_parked",
                actor_channel=ctx.actor_channel,
                delta=1,
                dedup_key=make_dedup_key(
                    "crazy_idea", str(ctx.workspace_id), str(ctx.principal_id)
                ),
                dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                transaction_ref=ctx.tx_ref,
            )
        ]
    return []


async def _evaluate_midnight_shipper(
    session: AsyncSession,
    ctx: _EvalContext,
) -> list[MetricSignalSpec]:
    tz_name = (
        await session.execute(
            select(UserPreference.timezone).where(
                UserPreference.principal_id == ctx.principal_id,
                UserPreference.workspace_id == ctx.workspace_id,
            )
        )
    ).scalar_one_or_none() or "UTC"
    try:
        zone = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        zone = ZoneInfo("UTC")

    local_dt = ctx.now_utc.astimezone(zone)
    if 0 <= local_dt.hour < 4:  # noqa: PLR2004
        return [
            MetricSignalSpec(
                metric_key="secret.midnight_shipper",
                actor_channel=ctx.actor_channel,
                delta=1,
                dedup_key=make_dedup_key(
                    "midnight_shipper", str(ctx.workspace_id), str(ctx.principal_id)
                ),
                dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                transaction_ref=ctx.tx_ref,
                metadata={"local_hour": local_dt.hour, "timezone": tz_name},
            )
        ]
    return []


def _is_eligible_triage_transition(event_type: str, state_group: str, from_state: str) -> bool:
    if event_type in (
        ActivityEventType.ISSUE_ARCHIVED.value,
        ActivityEventType.ISSUE_TRASHED.value,
    ):
        return state_group == "backlog" or "backlog" in from_state
    if event_type == ActivityEventType.ISSUE_STATE_CHANGED.value:
        return state_group in ("completed", "cancelled") and "backlog" in from_state
    return True


async def _evaluate_stale_backlog_triage(
    session: AsyncSession,
    ctx: _EvalContext,
) -> list[MetricSignalSpec]:
    if ctx.object_id is None:
        return []

    row = (
        await session.execute(
            select(ObjectRecord.created_at, WorkflowState.state_group)
            .join(Issue, Issue.id == ObjectRecord.id)
            .join(WorkflowState, WorkflowState.id == Issue.state_id)
            .where(ObjectRecord.id == ctx.object_id)
        )
    ).first()
    if row is None:
        return []

    issue_created_at, state_group = row
    if issue_created_at.tzinfo is None:
        issue_created_at = issue_created_at.replace(tzinfo=UTC)
    stale_cutoff = ctx.now_utc - timedelta(days=STALE_BACKLOG_DAYS)
    if issue_created_at > stale_cutoff:
        return []

    from_state = str(ctx.payload.get("from_state") or "").lower()
    if not _is_eligible_triage_transition(ctx.event_type, state_group, from_state):
        return []

    day_start = ctx.now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)

    count_stmt = text(
        "SELECT COUNT(DISTINCT ar.object_id) "
        "FROM activity_records ar "
        "JOIN objects o ON o.id = ar.object_id "
        "JOIN issues i ON i.id = o.id "
        "WHERE ar.workspace_id = :ws_id "
        "  AND ar.actor_id = :pid "
        "  AND ar.recorded_at >= :day_start "
        "  AND ar.recorded_at < :day_end "
        "  AND ar.event_type IN ("
        "      'ISSUE_ARCHIVED', 'ISSUE_TRASHED', 'WORK_COMPLETED', 'ISSUE_STATE_CHANGED'"
        "  ) "
        "  AND o.created_at <= :stale_cutoff"
    )
    triaged_today = int(
        (
            await session.execute(
                count_stmt,
                {
                    "ws_id": ctx.workspace_id,
                    "pid": ctx.principal_id,
                    "day_start": day_start,
                    "day_end": day_end,
                    "stale_cutoff": stale_cutoff,
                },
            )
        ).scalar_one()
        or 0
    )
    if triaged_today < DAILY_TRIAGE_THRESHOLD:
        return []

    return [
        MetricSignalSpec(
            metric_key="triage.backlog_cleanup_10",
            actor_channel=ctx.actor_channel,
            delta=DAILY_TRIAGE_THRESHOLD,
            dedup_key=make_dedup_key("triage_unlock", str(ctx.workspace_id), str(ctx.principal_id)),
            dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
            transaction_ref=ctx.tx_ref,
            metadata={"triaged_today": triaged_today},
        )
    ]


async def _evaluate_snapback_extras(
    session: AsyncSession,
    ctx: _EvalContext,
) -> list[MetricSignalSpec]:
    if ctx.object_id is None:
        return []
    snap_key = make_dedup_key("snapback", str(ctx.workspace_id), str(ctx.object_id))
    if ctx.event_type == ActivityEventType.GATE_REJECTED.value:
        await mint_metric_nonce(session, snap_key, ttl_seconds=SNAPBACK_TTL_SECONDS)
        return []
    if ctx.event_type == ActivityEventType.GATE_APPROVED.value and await consume_metric_nonce(
        session, snap_key
    ):
        return [
            MetricSignalSpec(
                metric_key="resilience.snapback_recovered",
                actor_channel=ctx.actor_channel,
                delta=1,
                dedup_key=make_dedup_key(
                    "snapback_unlock", str(ctx.workspace_id), str(ctx.principal_id)
                ),
                dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                transaction_ref=ctx.tx_ref,
                metadata={"issue_id": str(ctx.object_id)},
            )
        ]
    return []


async def _evaluate_cycle_completed_extras(
    session: AsyncSession,
    ctx: _EvalContext,
) -> list[MetricSignalSpec]:
    if ctx.object_id is None or ctx.payload.get("rolled_over_count") != 0:
        return []

    cycle = await session.get(Cycle, ctx.object_id)
    if cycle is None:
        return []
    if cycle.end_date is not None and ctx.now_utc.date() > cycle.end_date:
        return []

    issue_count = int(
        (
            await session.execute(select(func.count(Issue.id)).where(Issue.cycle_id == cycle.id))
        ).scalar_one()
        or 0
    )
    if issue_count < 1:
        return []

    return [
        MetricSignalSpec(
            metric_key="delivery.cycle_100_pct",
            actor_channel=ctx.actor_channel,
            delta=100,
            dedup_key=make_dedup_key("cycle_100_pct", str(ctx.workspace_id), str(ctx.principal_id)),
            dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
            transaction_ref=ctx.tx_ref,
            metadata={"cycle_id": str(cycle.id), "issue_count": issue_count},
        )
    ]


async def _evaluate_workflow_hook_attached_extras(
    session: AsyncSession,
    ctx: _EvalContext,
) -> list[MetricSignalSpec]:
    proj_id = ctx.object_id
    if proj_id is None and ctx.payload.get("project_id"):
        with contextlib.suppress(ValueError, TypeError):
            proj_id = uuid.UUID(str(ctx.payload["project_id"]))
    if proj_id is None:
        return []

    has_repo = (
        await session.execute(
            select(ProjectRepoBinding.id).where(ProjectRepoBinding.project_id == proj_id).limit(1)
        )
    ).scalar_one_or_none()
    if has_repo is None:
        return []

    return [
        MetricSignalSpec(
            metric_key="onboarding.workflow_and_repo_bound",
            actor_channel=ctx.actor_channel,
            delta=1,
            dedup_key=make_dedup_key(
                "workflow_and_repo_bound", str(ctx.workspace_id), str(ctx.principal_id)
            ),
            dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
            transaction_ref=ctx.tx_ref,
            metadata={"project_id": str(proj_id)},
        )
    ]


async def _evaluate_module_dash_extras(
    session: AsyncSession,
    ctx: _EvalContext,
) -> list[MetricSignalSpec]:
    matched = False
    if ctx.event_type in (
        ActivityEventType.MODULE_CREATED.value,
        ActivityEventType.MODULE_UPDATED.value,
    ):
        matched = is_dash_or_external_url(
            str(ctx.payload.get("dash_url") or ctx.payload.get("external_url") or "")
        )
        if not matched and ctx.object_id is not None:
            desc = (
                await session.execute(
                    select(Module.description_markdown).where(Module.id == ctx.object_id)
                )
            ).scalar_one_or_none()
            matched = is_dash_or_external_url(desc)
    elif ctx.event_type == ActivityEventType.LINK_CREATED.value and ctx.object_id is not None:
        mod_link = (
            await session.execute(
                select(ObjectLink.id)
                .where(
                    ObjectLink.source_id == ctx.object_id,
                    ObjectLink.source_type == ObjectKind.MODULE,
                    ObjectLink.target_type.in_([ObjectKind.SCM_ARTIFACT, ObjectKind.DOC]),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        matched = mod_link is not None

    if not matched:
        return []
    return [
        MetricSignalSpec(
            metric_key="graph.module_dash_linked",
            actor_channel=ctx.actor_channel,
            delta=1,
            dedup_key=make_dedup_key(
                "module_dash_linked", str(ctx.workspace_id), str(ctx.principal_id)
            ),
            dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
            transaction_ref=ctx.tx_ref,
        )
    ]


async def _evaluate_mcp_key_minted_extras(
    session: AsyncSession,
    ctx: _EvalContext,
) -> list[MetricSignalSpec]:
    key_id_raw = ctx.payload.get("key_id")
    if not key_id_raw:
        return []
    with contextlib.suppress(ValueError, TypeError):
        key_uuid = uuid.UUID(str(key_id_raw))
        key_row = await session.get(McpApiKey, key_uuid)
        if key_row is not None and (
            key_row.scope_tier == "project"
            or key_row.project_id is not None
            or key_row.allowed_tools is not None
            or bool(key_row.allowed_project_ids)
            or key_row.capability_mask < 31  # noqa: PLR2004
        ):
            return [
                MetricSignalSpec(
                    metric_key="security.scoped_mcp_key",
                    actor_channel=ctx.actor_channel,
                    delta=1,
                    dedup_key=make_dedup_key(
                        "scoped_mcp_key", str(ctx.workspace_id), str(ctx.principal_id)
                    ),
                    dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                    transaction_ref=ctx.tx_ref,
                )
            ]
    return []


async def _collect_conditional_signals(
    session: AsyncSession,
    ctx: _EvalContext,
    base_signals: list[MetricSignalSpec],
) -> list[MetricSignalSpec]:
    extras: list[MetricSignalSpec] = []
    ev = ctx.event_type

    if ev == ActivityEventType.ISSUE_CREATED.value:
        extras.extend(await _evaluate_issue_created_extras(session, ctx))
    elif ev == ActivityEventType.WORK_COMPLETED.value:
        extras.extend(await _evaluate_midnight_shipper(session, ctx))
        extras.extend(await _evaluate_stale_backlog_triage(session, ctx))
    elif ev in (
        ActivityEventType.ISSUE_ARCHIVED.value,
        ActivityEventType.ISSUE_TRASHED.value,
        ActivityEventType.ISSUE_STATE_CHANGED.value,
    ):
        extras.extend(await _evaluate_stale_backlog_triage(session, ctx))
    elif ev in (ActivityEventType.GATE_APPROVED.value, ActivityEventType.GATE_REJECTED.value):
        extras.extend(await _evaluate_snapback_extras(session, ctx))
    elif ev == ActivityEventType.CYCLE_COMPLETED.value:
        extras.extend(await _evaluate_cycle_completed_extras(session, ctx))
    elif ev == ActivityEventType.WORKFLOW_HOOK_ATTACHED.value:
        extras.extend(await _evaluate_workflow_hook_attached_extras(session, ctx))
    elif ev in (
        ActivityEventType.MODULE_CREATED.value,
        ActivityEventType.MODULE_UPDATED.value,
        ActivityEventType.LINK_CREATED.value,
    ):
        extras.extend(await _evaluate_module_dash_extras(session, ctx))
    elif ev == ActivityEventType.MCP_KEY_MINTED.value and not any(
        s.metric_key == "security.scoped_mcp_key" for s in base_signals
    ):
        extras.extend(await _evaluate_mcp_key_minted_extras(session, ctx))

    return extras


async def handle_activity_event(
    session: AsyncSession,
    envelope: ActivityEnvelope | EphemeralEnvelope,
    *,
    now: datetime | None = None,
) -> None:
    """In-transaction activity listener translating domain events into metric signals."""
    if not hasattr(session, "begin_nested"):
        return

    ev_type = (
        envelope.event_type.value
        if hasattr(envelope.event_type, "value")
        else str(envelope.event_type)
    )
    payload = dict(envelope.payload) if envelope.payload else {}
    activity_id = getattr(envelope, "activity_id", None)
    tx_ref = str(activity_id) if activity_id is not None else None

    if (
        session.info.get("_in_ephemeral_agent_scope")
        and ev_type == ActivityEventType.GATE_APPROVED.value
    ):
        deferred = session.info.setdefault("_deferred_gate_envelopes", [])
        if isinstance(deferred, list):
            deferred.append((handle_activity_event, envelope))
        return

    async with session.begin_nested():
        if activity_id is not None:
            eval_key = make_dedup_key("activity_eval", str(activity_id))
            already_done = (
                await session.execute(
                    text("SELECT kb_infra.check_metric_dedup_present(:k)"),
                    {"k": eval_key},
                )
            ).scalar_one()
            if already_done:
                return
            await mint_metric_nonce(session, eval_key, ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS)

        resolved = await _resolve_target_principal_and_channel(
            session,
            event_type=ev_type,
            workspace_id=envelope.workspace_id,
            actor_principal_id=envelope.actor_principal_id,
            payload=payload,
        )
        if resolved is None:
            return
        principal_id, actor_channel = resolved

        ctx = _EvalContext(
            event_type=ev_type,
            workspace_id=envelope.workspace_id,
            principal_id=principal_id,
            actor_channel=actor_channel,
            object_id=envelope.object_id,
            payload=payload,
            tx_ref=tx_ref,
            now_utc=_now_utc(now),
        )
        signals = derive_simple_signals_for_activity(
            ev_type,
            workspace_id=ctx.workspace_id,
            principal_id=ctx.principal_id,
            actor_channel=ctx.actor_channel,
            object_id=ctx.object_id,
            activity_id=activity_id,
            payload=payload,
        )
        if any(
            s.metric_key == "quality.zero_defect_streak" and s.streak_mode == "increment"
            for s in signals
        ):
            verified_gate = await _verify_real_gate_execution_pass(
                session,
                workspace_id=ctx.workspace_id,
                payload=payload,
            )
            if not verified_gate:
                signals = [
                    s
                    for s in signals
                    if not (
                        s.metric_key == "quality.zero_defect_streak"
                        and s.streak_mode == "increment"
                    )
                ]
        signals.extend(await _collect_conditional_signals(session, ctx, signals))

        if signals:
            await _dispatch_signals(
                session,
                workspace_id=ctx.workspace_id,
                principal_id=ctx.principal_id,
                signals=signals,
            )


async def record_reaction_metric(
    session: AsyncSession,
    *,
    caller: PrincipalContext,
    issue_id: uuid.UUID,
    comment_id: uuid.UUID,
    emoji: str,
) -> list[UnlockedAchievement]:
    """Domain hook invoked when a new emoji reaction is added to a comment."""
    if _is_non_attributable_principal_ctx(caller):
        return []
    return await apply_metric_signal_and_notify(
        session,
        workspace_id=caller.workspace_id,
        principal_id=caller.principal_id,
        metric_key="collab.touch.any",
        actor_channel=caller.actor_channel,
        delta=1,
        transaction_ref=f"reaction:{comment_id}",
        metadata={"issue_id": str(issue_id), "comment_id": str(comment_id), "emoji": emoji},
    )


async def record_repo_binding_metric(
    session: AsyncSession,
    *,
    caller: PrincipalContext,
    project_id: uuid.UUID,
    binding_id: uuid.UUID,
) -> list[UnlockedAchievement]:
    """Domain hook invoked when a repository binding is created on a project."""
    if _is_non_attributable_principal_ctx(caller):
        return []
    has_hook = (
        await session.execute(
            select(WorkflowTransitionHook.id)
            .where(WorkflowTransitionHook.project_id == project_id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if has_hook is None:
        return []
    return await apply_metric_signal_and_notify(
        session,
        workspace_id=caller.workspace_id,
        principal_id=caller.principal_id,
        metric_key="onboarding.workflow_and_repo_bound",
        actor_channel=caller.actor_channel,
        delta=1,
        dedup_key=make_dedup_key(
            "workflow_and_repo_bound", str(caller.workspace_id), str(caller.principal_id)
        ),
        dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
        transaction_ref=f"repo_binding:{binding_id}",
        metadata={"project_id": str(project_id), "binding_id": str(binding_id)},
    )


async def record_totp_confirm_metric(
    session: AsyncSession,
    *,
    principal: PrincipalContext,
) -> list[UnlockedAchievement]:
    """Domain hook invoked when a user confirms a TOTP enrollment factor."""
    if _is_non_attributable_principal_ctx(principal):
        return []
    has_passkey = (
        await session.execute(
            text("SELECT 1 FROM kb_auth.mfa_status(:p_id) WHERE webauthn_credential_count > 0"),
            {"p_id": principal.principal_id},
        )
    ).scalar_one_or_none()
    if has_passkey is None:
        return []
    return await apply_metric_signal_and_notify(
        session,
        workspace_id=principal.workspace_id,
        principal_id=principal.principal_id,
        metric_key="security.webauthn_aal2",
        actor_channel=principal.actor_channel,
        delta=1,
        dedup_key=make_dedup_key(
            "webauthn_aal2", str(principal.workspace_id), str(principal.principal_id)
        ),
        dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
        transaction_ref="totp_confirm",
        metadata={"method": "totp_confirm"},
    )


async def evaluate_profile_completion(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    actor_channel: ActorChannel = "human",
) -> list[UnlockedAchievement]:
    """Check if user completed profile display name, timezone, and avatar setup."""
    row = (
        await session.execute(
            select(
                Principal.display_name,
                UserPreference.timezone,
                UserPreference.avatar_storage_key,
            )
            .join(UserPreference, UserPreference.principal_id == Principal.id)
            .where(
                Principal.id == principal_id,
                UserPreference.workspace_id == workspace_id,
            )
        )
    ).first()
    if row is None:
        return []
    display_name, timezone, avatar_storage_key = row
    if not display_name or not timezone or not avatar_storage_key:
        return []
    return await apply_metric_signal_and_notify(
        session,
        workspace_id=workspace_id,
        principal_id=principal_id,
        metric_key="onboarding.profile_complete",
        actor_channel=actor_channel,
        delta=1,
        dedup_key=make_dedup_key("profile_complete", str(workspace_id), str(principal_id)),
        dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
        transaction_ref="profile_complete",
    )


def clear_boop_windows() -> None:
    """Clear in-memory Meatloaf boop sliding windows for hermetic test suites."""
    with _BOOP_LOCK:
        _BOOP_WINDOWS.clear()


async def record_mascot_boop(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    now: datetime | None = None,
) -> list[UnlockedAchievement]:
    """Record a mascot boop and unlock secret.mascot_boop_5 only on 5/10s or 20/60s bursts."""
    now_utc = _now_utc(now)
    key = (workspace_id, principal_id)
    with _BOOP_LOCK:
        window = _BOOP_WINDOWS.get(key)
        if window is None:
            if len(_BOOP_WINDOWS) >= _MAX_BOOP_TRACKED_USERS:
                _BOOP_WINDOWS.popitem(last=False)
            window = deque(maxlen=_BOOP_WINDOW_MAXLEN)
            _BOOP_WINDOWS[key] = window
        else:
            _BOOP_WINDOWS.move_to_end(key)

        triggered, count_10s, count_60s, kept = evaluate_boop_sliding_window(
            list(window),
            now_utc,
        )
        window.clear()
        window.extend(kept[-_BOOP_WINDOW_MAXLEN:])

    if not triggered:
        return []

    return await apply_metric_signal_and_notify(
        session,
        workspace_id=workspace_id,
        principal_id=principal_id,
        metric_key="secret.mascot_boop_5",
        actor_channel="human",
        delta=max(MASCOT_BOOP_FAST_COUNT, count_10s),
        dedup_key=make_dedup_key(
            "mascot_boop_unlock",
            str(workspace_id),
            str(principal_id),
        ),
        dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
        transaction_ref="telemetry:mascot_boop",
        metadata={"count_10s": count_10s, "count_60s": count_60s},
    )


async def record_hostile_paste_metric(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    actor_channel: ActorChannel = "human",
    object_id: uuid.UUID | None = None,
) -> list[UnlockedAchievement]:
    """Emit security.hostile_paste_blocked when paste sanitizer strips a hostile payload."""
    return await apply_metric_signal_and_notify(
        session,
        workspace_id=workspace_id,
        principal_id=principal_id,
        metric_key="security.hostile_paste_blocked",
        actor_channel=actor_channel,
        delta=1,
        dedup_key=make_dedup_key("hostile_paste_blocked", str(workspace_id), str(principal_id)),
        dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
        transaction_ref=f"hostile_paste:{object_id}" if object_id is not None else "hostile_paste",
        metadata={"object_id": str(object_id)} if object_id is not None else {},
    )


class AchievementEvaluatorWorker:
    """Durable background and after_commit achievement evaluator with watermark sweep.

    Supports both:
    1. Post-commit signal wakeup (``enqueue_after_commit``) via SQLAlchemy ``after_commit``
       and ``after_rollback`` listeners so work only dispatches once transactions commit.
    2. Durable ``activity_records`` catch-up sweep (``sweep_unprocessed_activities``) backed by
       the PostgreSQL ``activity_eval`` dedup ledger so missed events survive restarts cleanly.
    """

    def __init__(self, *, poll_interval_seconds: float = 5.0) -> None:
        """Initialize the evaluator worker queue and polling cadence."""
        self._poll_interval_seconds = poll_interval_seconds
        self._pending_targets: deque[tuple[uuid.UUID, uuid.UUID]] = deque()
        self._pending_set: set[tuple[uuid.UUID, uuid.UUID]] = set()
        self._wakeup: asyncio.Event | None = None
        self._stop_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None

    def enqueue(self, workspace_id: uuid.UUID, principal_id: uuid.UUID) -> None:
        """Schedule a non-blocking post-commit evaluation sweep for a workspace."""
        target = (workspace_id, principal_id)
        if target not in self._pending_set:
            self._pending_set.add(target)
            self._pending_targets.append(target)
        if self._wakeup is not None:
            self._wakeup.set()

    def pending_count(self) -> int:
        """Return number of queued workspace sweep targets waiting to drain."""
        return len(self._pending_targets)

    def clear_pending(self) -> None:
        """Clear queued pending workspace sweep targets."""
        self._pending_targets.clear()
        self._pending_set.clear()

    def enqueue_after_commit(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        principal_id: uuid.UUID,
    ) -> None:
        """Register post-commit wakeup on ``session``; discards target on rollback."""
        sync_session = getattr(session, "sync_session", None)
        if sync_session is None:
            self.enqueue(workspace_id, principal_id)
            return

        staged: set[tuple[uuid.UUID, uuid.UUID]] = session.info.setdefault(
            "_meatloaf_post_commit_targets", set()
        )
        staged.add((workspace_id, principal_id))
        if session.info.get("_meatloaf_commit_hooks_installed"):
            return
        session.info["_meatloaf_commit_hooks_installed"] = True

        worker = self

        def _on_after_commit(sess: object) -> None:
            targets = getattr(sess, "info", {}).pop("_meatloaf_post_commit_targets", set())
            for ws_id, pid in targets:
                worker.enqueue(ws_id, pid)

        def _on_after_rollback(sess: object) -> None:
            getattr(sess, "info", {}).pop("_meatloaf_post_commit_targets", None)

        event.listen(sync_session, "after_commit", _on_after_commit)
        event.listen(sync_session, "after_rollback", _on_after_rollback)

    async def sweep_unprocessed_activities(
        self,
        session: AsyncSession,
        *,
        workspace_id: uuid.UUID,
        limit: int = 100,
    ) -> int:
        """Evaluate any ``activity_records`` not yet recorded in ``activity_eval`` ledger."""
        rows = (
            await session.execute(
                select(
                    ActivityRecord.id,
                    ActivityRecord.workspace_id,
                    ActivityRecord.object_id,
                    ActivityRecord.actor_id,
                    ActivityRecord.event_type,
                    ActivityRecord.payload,
                )
                .where(ActivityRecord.workspace_id == workspace_id)
                .order_by(ActivityRecord.chain_seq.asc())
                .limit(limit)
            )
        ).all()

        processed = 0
        for act_id, ws_id, obj_id, actor_id, ev_type_str, payload in rows:
            eval_key = make_dedup_key("activity_eval", str(act_id))
            already_done = (
                await session.execute(
                    text("SELECT kb_infra.check_metric_dedup_present(:k)"),
                    {"k": eval_key},
                )
            ).scalar_one()
            if already_done:
                continue

            try:
                ev_enum = ActivityEventType(str(ev_type_str))
            except ValueError:
                await mint_metric_nonce(session, eval_key, ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS)
                continue

            envelope = ActivityEnvelope(
                activity_id=act_id,
                workspace_id=ws_id,
                object_id=obj_id,
                actor_principal_id=actor_id,
                event_type=ev_enum,
                category=EVENT_CATEGORY[ev_enum],
                payload=dict(payload) if isinstance(payload, dict) else {},
            )
            await handle_activity_event(session, envelope)
            processed += 1

        return processed

    async def drain(
        self,
        session_factory: RLSSessionFactory,
        *,
        limit: int = 100,
    ) -> int:
        """Process all pending queued workspace targets immediately and return handled count."""
        from database.session import RLSContext  # noqa: PLC0415

        total = 0
        while self._pending_targets:
            target = self._pending_targets.popleft()
            self._pending_set.discard(target)
            ws_id, principal_id = target
            rls_ctx = RLSContext(principal_id=principal_id, workspace_id=ws_id, aal_level=1)
            async with session_factory.session(rls_ctx) as session:
                total += await self.sweep_unprocessed_activities(
                    session, workspace_id=ws_id, limit=limit
                )
        return total

    def start(self, session_factory: RLSSessionFactory) -> asyncio.Task[None]:
        """Start the background asyncio loop if not already running."""
        if self._task is not None and not self._task.done():
            return self._task
        wakeup = asyncio.Event()
        stop_event = asyncio.Event()
        self._wakeup = wakeup
        self._stop_event = stop_event
        self._task = asyncio.create_task(self._run_loop(session_factory, wakeup, stop_event))
        return self._task

    async def stop(self) -> None:
        """Stop the background asyncio loop gracefully."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._wakeup is not None:
            self._wakeup.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run_loop(
        self,
        session_factory: RLSSessionFactory,
        wakeup: asyncio.Event,
        stop_event: asyncio.Event,
    ) -> None:
        while not stop_event.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wakeup.wait(), timeout=self._poll_interval_seconds)
            wakeup.clear()
            if stop_event.is_set():
                break
            try:
                await self.drain(session_factory)
            except Exception:
                logger.exception("AchievementEvaluatorWorker drain iteration failed")


def register_achievement_listener() -> None:
    """Register the Meatloaf achievement activity listener idempotently."""
    global _registered  # noqa: PLW0603
    if handle_activity_event not in _listeners:
        register_activity_listener(handle_activity_event)
    _registered = True


def clear_achievement_listener() -> None:
    """Remove the Meatloaf achievement activity listener for hermetic test suites."""
    global _registered  # noqa: PLW0603
    if handle_activity_event in _listeners:
        _listeners.remove(handle_activity_event)
    clear_boop_windows()
    _registered = False
