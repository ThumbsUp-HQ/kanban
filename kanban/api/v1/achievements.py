# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""User achievements & Trophy Yard read API (KAN-590)."""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal, cast

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: TC002  # Required at runtime by FastAPI

from kanban.api.deps import PrincipalContext, get_principal, get_rls_session

router = APIRouter(tags=["achievements"])

AchievementRarity = Literal["common", "silver", "gold", "epic", "legendary"]
AchievementToastMode = Literal["all", "rare_plus", "silent"]
SeriesActorChannel = Literal["human", "agent_delegated", "all"]

MAX_PINNED_ACHIEVEMENTS: Final[int] = 3

_VALID_RARITIES: Final[frozenset[str]] = frozenset(
    {"common", "silver", "gold", "epic", "legendary"}
)
_VALID_TOAST_MODES: Final[frozenset[str]] = frozenset({"all", "rare_plus", "silent"})
_VALID_ACTOR_CHANNELS: Final[frozenset[str]] = frozenset({"human", "agent_delegated", "all"})

RARITY_TREAT_POINTS: Final[dict[str, int]] = {
    "common": 10,
    "silver": 25,
    "gold": 50,
    "epic": 100,
    "legendary": 250,
}

MASKED_MYSTERY_TITLE: Final[str] = "???"
MASKED_MYSTERY_DESCRIPTION: Final[str] = "Secret Milestone - keep exploring Kanban to unlock!"
MASKED_LOCKED_TIER_DESCRIPTION: Final[str] = "Locked tier - keep progressing to reveal and unlock!"


class AchievementTierProgress(BaseModel):
    """Single tier entry inside a progressive 5-tier Meatloaf series."""

    model_config = ConfigDict(extra="forbid")

    achievement_id: str
    slug: str
    tier: int
    title: str
    description: str
    rarity: AchievementRarity
    threshold_value: int
    unlocked: bool
    unlocked_at: str | None = None


class SeriesProgressItem(BaseModel):
    """Progressive 5-tier achievement series with live metric counter progress."""

    model_config = ConfigDict(extra="forbid")

    series_slug: str
    metric_key: str
    actor_channel: SeriesActorChannel
    category: str
    icon_asset_path: str
    current_value: int
    current_streak: int
    best_streak: int
    highest_unlocked_tier: int
    next_threshold: int | None = None
    progress_pct: float
    tiers: list[AchievementTierProgress]


class SingleMilestoneItem(BaseModel):
    """Single-shot or secret Meatloaf milestone card."""

    model_config = ConfigDict(extra="forbid")

    achievement_id: str
    slug: str
    title: str
    description: str
    category: str
    rarity: AchievementRarity
    icon_asset_path: str
    is_secret: bool
    unlocked: bool
    unlocked_at: str | None = None


class AchievementsSummary(BaseModel):
    """Aggregate Trophy Yard statistics and user celebration preferences."""

    model_config = ConfigDict(extra="forbid")

    total_unlocked: int
    total_available: int
    treat_score: int
    human_actions_total: int
    agent_delegated_total: int
    current_zero_defect_streak: int = 0
    best_zero_defect_streak: int
    achievement_toast_mode: AchievementToastMode
    pinned_achievement_ids: list[str] = Field(default_factory=list)
    focus_mute_until: str | None = None


class UserAchievementsResponse(BaseModel):
    """Canonical Trophy Yard payload returned by GET /api/v1/users/me/achievements."""

    model_config = ConfigDict(extra="forbid")

    summary: AchievementsSummary
    series_progress: list[SeriesProgressItem]
    single_milestones: list[SingleMilestoneItem]


def _normalize_rarity(raw: object) -> AchievementRarity:
    val = str(raw).lower() if raw is not None else "common"
    if val in _VALID_RARITIES:
        return cast("AchievementRarity", val)
    return "common"


def _normalize_actor_channel(raw: object) -> SeriesActorChannel:
    val = str(raw).lower() if raw is not None else "all"
    if val in _VALID_ACTOR_CHANNELS:
        return cast("SeriesActorChannel", val)
    return "all"


def _normalize_toast_mode(raw: object) -> AchievementToastMode:
    val = str(raw).lower() if raw is not None else "all"
    if val in _VALID_TOAST_MODES:
        return cast("AchievementToastMode", val)
    return "all"


def _format_timestamp(raw: object) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.isoformat()
    return str(raw)


def _parse_pinned_ids(raw: object) -> list[str]:
    items: list[object]
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if not isinstance(decoded, list):
            return []
        items = decoded
    else:
        return []

    out: list[str] = []
    for item in items:
        try:
            parsed = uuid.UUID(str(item))
        except ValueError:
            continue
        out.append(str(parsed))
        if len(out) >= MAX_PINNED_ACHIEVEMENTS:
            break
    return out


def _is_series_group(rows: list[dict[str, Any]]) -> bool:
    """Distinguish progressive multi-tier series from single-shot/secret cards."""
    first = rows[0]
    series_slug = first.get("series_slug")
    if not series_slug:
        return False
    if len(rows) > 1:
        return True
    slug = str(first.get("slug", ""))
    tier = first.get("tier")
    criteria = first.get("criteria_rule")
    if isinstance(criteria, dict) and criteria.get("is_series") is True:
        return True
    return str(series_slug) != slug or (tier is not None and int(tier) > 1)


def _compute_series_counter(
    metric_key: str,
    actor_channel: SeriesActorChannel,
    counter_map: dict[tuple[str, str], tuple[int, int, int]],
) -> tuple[int, int, int]:
    """Resolve (current_value, current_streak, best_streak) for a progressive series."""
    if actor_channel in ("human", "agent_delegated"):
        raw_val, cur_streak, best_streak = counter_map.get((metric_key, actor_channel), (0, 0, 0))
    else:
        h_val, h_cur, h_best = counter_map.get((metric_key, "human"), (0, 0, 0))
        a_val, a_cur, a_best = counter_map.get((metric_key, "agent_delegated"), (0, 0, 0))
        raw_val = h_val + a_val
        cur_streak = max(h_cur, a_cur)
        best_streak = max(h_best, a_best)

    # Streak series: use best_streak because apply_metric_signal increments value monotonically
    # and never resets value on streak_mode='reset'.
    current_value = best_streak if metric_key == "quality.zero_defect_streak" else raw_val
    return current_value, cur_streak, best_streak


def _build_series_item(
    series_slug: str,
    group_rows: list[dict[str, Any]],
    counter_map: dict[tuple[str, str], tuple[int, int, int]],
    unlocked_map: dict[str, str | None],
) -> SeriesProgressItem:
    """Construct a SeriesProgressItem from grouped definition rows and counters."""
    sorted_rows = sorted(group_rows, key=lambda item: int(item.get("tier") or 0))
    lead = sorted_rows[0]
    metric_key = str(lead.get("metric_key") or "")
    actor_channel = _normalize_actor_channel(lead.get("actor_channel"))
    category = str(lead.get("category") or "milestone")
    icon_asset_path = str(lead.get("icon_asset_path") or "")

    current_value, current_streak, best_streak = _compute_series_counter(
        metric_key, actor_channel, counter_map
    )

    tiers: list[AchievementTierProgress] = []
    highest_unlocked_tier = 0
    next_threshold: int | None = None

    for tier_row in sorted_rows:
        tier_id = str(tier_row["id"])
        tier_num = int(tier_row.get("tier") or 1)
        threshold_val = int(tier_row.get("threshold_value") or 0)
        is_unlocked = tier_id in unlocked_map
        if is_unlocked:
            highest_unlocked_tier = max(highest_unlocked_tier, tier_num)
        elif next_threshold is None:
            next_threshold = threshold_val

        tiers.append(
            AchievementTierProgress(
                achievement_id=tier_id,
                slug=str(tier_row["slug"]),
                tier=tier_num,
                title=MASKED_MYSTERY_TITLE if not is_unlocked else str(tier_row["title"]),
                description=(
                    MASKED_LOCKED_TIER_DESCRIPTION
                    if not is_unlocked
                    else str(tier_row["description"])
                ),
                rarity=_normalize_rarity(tier_row.get("rarity")),
                threshold_value=threshold_val,
                unlocked=is_unlocked,
                unlocked_at=unlocked_map.get(tier_id),
            )
        )

    if next_threshold is None:
        progress_pct = 100.0
    elif next_threshold > 0:
        progress_pct = round(min(100.0, max(0.0, (current_value / next_threshold) * 100.0)), 1)
    else:
        progress_pct = 100.0 if highest_unlocked_tier > 0 else 0.0

    return SeriesProgressItem(
        series_slug=series_slug,
        metric_key=metric_key,
        actor_channel=actor_channel,
        category=category,
        icon_asset_path=icon_asset_path,
        current_value=current_value,
        current_streak=current_streak,
        best_streak=best_streak,
        highest_unlocked_tier=highest_unlocked_tier,
        next_threshold=next_threshold,
        progress_pct=progress_pct,
        tiers=tiers,
    )


def _build_single_milestone(
    row: dict[str, Any],
    unlocked_map: dict[str, str | None],
) -> SingleMilestoneItem:
    """Construct a SingleMilestoneItem, masking secret metadata while locked."""
    ach_id = str(row["id"])
    is_secret = bool(row.get("is_secret", False))
    is_unlocked = ach_id in unlocked_map
    masked = is_secret and not is_unlocked
    return SingleMilestoneItem(
        achievement_id=ach_id,
        slug=str(row["slug"]),
        title=MASKED_MYSTERY_TITLE if masked else str(row["title"]),
        description=MASKED_MYSTERY_DESCRIPTION if masked else str(row["description"]),
        category=str(row.get("category") or "milestone"),
        rarity=_normalize_rarity(row.get("rarity")),
        icon_asset_path=str(row.get("icon_asset_path") or ""),
        is_secret=is_secret,
        unlocked=is_unlocked,
        unlocked_at=unlocked_map.get(ach_id),
    )


async def _load_counter_stats(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> tuple[dict[tuple[str, str], tuple[int, int, int]], int, int, int, int]:
    """Load per-metric counters and aggregate human, agent, and streak totals."""
    counters_res = await session.execute(
        text(
            "SELECT metric_key, actor_channel, value, current_streak, best_streak "
            "FROM public.user_metric_counters "
            "WHERE workspace_id = :ws_id AND principal_id = :p_id"
        ),
        {"ws_id": workspace_id, "p_id": principal_id},
    )
    counter_map: dict[tuple[str, str], tuple[int, int, int]] = {}
    human_actions_total = 0
    agent_delegated_total = 0
    current_zero_defect_streak = 0
    best_zero_defect_streak = 0

    for row in counters_res.mappings().all():
        m_key = str(row["metric_key"])
        channel = str(row["actor_channel"])
        val = int(row["value"] or 0)
        cur_streak = int(row["current_streak"] or 0)
        best_streak = int(row["best_streak"] or 0)
        counter_map[(m_key, channel)] = (val, cur_streak, best_streak)
        if channel == "human":
            human_actions_total += val
        elif channel == "agent_delegated":
            agent_delegated_total += val
        if m_key == "quality.zero_defect_streak":
            current_zero_defect_streak = max(current_zero_defect_streak, cur_streak)
            best_zero_defect_streak = max(best_zero_defect_streak, best_streak)

    return (
        counter_map,
        human_actions_total,
        agent_delegated_total,
        current_zero_defect_streak,
        best_zero_defect_streak,
    )


@router.get(
    "/users/me/achievements",
    response_model=UserAchievementsResponse,
    summary="Get Current User Trophy Yard & Achievement Progress",
    description=(
        "Retrieve full Meatloaf achievement progress across 12 progressive 5-tier series "
        "and 16 single-shot or secret milestones under FORCE RLS."
    ),
)
async def get_my_achievements(
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> UserAchievementsResponse:
    """Return Trophy Yard summary, progressive series progress, and single milestones."""
    defs_res = await session.execute(
        text(
            "SELECT id, slug, series_slug, tier, title, description, category, rarity, "
            "       icon_asset_path, metric_key, actor_channel, threshold_value, "
            "       is_secret, criteria_rule "
            "FROM public.achievement_definitions "
            "WHERE is_active = TRUE "
            "ORDER BY icon_asset_path ASC, COALESCE(tier, 0) ASC, slug ASC"
        )
    )
    def_rows = [dict(row) for row in defs_res.mappings().all()]

    unlocked_res = await session.execute(
        text(
            "SELECT achievement_id, unlocked_at "
            "FROM public.user_achievements "
            "WHERE workspace_id = :ws_id AND principal_id = :p_id"
        ),
        {"ws_id": principal.workspace_id, "p_id": principal.principal_id},
    )
    unlocked_map: dict[str, str | None] = {
        str(row["achievement_id"]): _format_timestamp(row["unlocked_at"])
        for row in unlocked_res.mappings().all()
    }

    counter_map, human_total, agent_total, current_streak, best_streak = await _load_counter_stats(
        session, principal.workspace_id, principal.principal_id
    )

    pref_res = await session.execute(
        text(
            "SELECT achievement_toast_mode, pinned_achievement_ids, "
            "       achievement_focus_mute_until "
            "FROM public.user_preferences "
            "WHERE workspace_id = :ws_id AND principal_id = :p_id"
        ),
        {"ws_id": principal.workspace_id, "p_id": principal.principal_id},
    )
    pref_row = pref_res.mappings().first()
    toast_mode: AchievementToastMode = (
        _normalize_toast_mode(pref_row.get("achievement_toast_mode")) if pref_row else "all"
    )
    pinned_ids: list[str] = (
        _parse_pinned_ids(pref_row.get("pinned_achievement_ids")) if pref_row else []
    )
    raw_mute = pref_row.get("achievement_focus_mute_until") if pref_row else None
    focus_mute_until: str | None = None
    if isinstance(raw_mute, datetime):
        mute_utc = (
            raw_mute.replace(tzinfo=UTC) if raw_mute.tzinfo is None else raw_mute.astimezone(UTC)
        )
        if mute_utc > datetime.now(UTC):
            focus_mute_until = _format_timestamp(mute_utc)

    total_unlocked = 0
    treat_score = 0
    series_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    single_rows: list[dict[str, Any]] = []

    for row in def_rows:
        ach_id = str(row["id"])
        rarity = _normalize_rarity(row.get("rarity"))
        if ach_id in unlocked_map:
            total_unlocked += 1
            treat_score += RARITY_TREAT_POINTS.get(rarity, 10)

        s_slug = row.get("series_slug")
        if s_slug:
            series_buckets[str(s_slug)].append(row)
        else:
            single_rows.append(row)

    series_progress: list[SeriesProgressItem] = []
    for s_slug, group_rows in series_buckets.items():
        if _is_series_group(group_rows):
            series_progress.append(
                _build_series_item(s_slug, group_rows, counter_map, unlocked_map)
            )
        else:
            single_rows.extend(group_rows)

    series_progress.sort(key=lambda item: (item.icon_asset_path, item.series_slug))
    single_rows.sort(key=lambda item: (str(item.get("icon_asset_path") or ""), str(item["slug"])))
    single_milestones = [_build_single_milestone(row, unlocked_map) for row in single_rows]

    return UserAchievementsResponse(
        summary=AchievementsSummary(
            total_unlocked=total_unlocked,
            total_available=len(def_rows),
            treat_score=treat_score,
            human_actions_total=human_total,
            agent_delegated_total=agent_total,
            current_zero_defect_streak=current_streak,
            best_zero_defect_streak=best_streak,
            achievement_toast_mode=toast_mode,
            pinned_achievement_ids=pinned_ids,
            focus_mute_until=focus_mute_until,
        ),
        series_progress=series_progress,
        single_milestones=single_milestones,
    )
