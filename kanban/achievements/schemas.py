# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Pydantic and internal dataclass schemas for Meatloaf achievements and telemetry beacons."""

from __future__ import annotations

import uuid  # noqa: TC003
from dataclasses import dataclass, field
from datetime import datetime  # noqa: TC003
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

type ActorChannel = Literal["human", "agent_delegated"]
type DefinitionChannel = Literal["human", "agent_delegated", "all"]
type Rarity = Literal["common", "silver", "gold", "epic", "legendary"]
type ToastMode = Literal["all", "rare_plus", "silent"]
type TelemetryEventKind = Literal[
    "full_read",
    "sparkle_accepted",
    "shortcut_used",
    "theme_dark",
    "mascot_boop",
]
type TelemetryObjectKind = Literal["issue", "comment", "doc", "wiki"]
type StreakMode = Literal["none", "increment", "reset"]


class TelemetryEventPayload(BaseModel):
    """Single client telemetry beacon event sent to POST /api/v1/telemetry/metrics."""

    model_config = ConfigDict(extra="forbid")

    event_kind: TelemetryEventKind
    object_id: str | None = Field(default=None, max_length=128)
    object_kind: TelemetryObjectKind | None = None
    content_revision: str | None = Field(default=None, max_length=128)
    dwell_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    completion_id: str | None = Field(default=None, max_length=128)
    shortcut_key: str | None = Field(default=None, max_length=64)


class TelemetryBatchRequest(BaseModel):
    """Batched telemetry request capped at 20 events per request."""

    model_config = ConfigDict(extra="forbid")

    events: list[TelemetryEventPayload] = Field(min_length=1, max_length=20)


class TelemetryBatchResponse(BaseModel):
    """Summary returned by POST /api/v1/telemetry/metrics (202 Accepted)."""

    model_config = ConfigDict(extra="forbid")

    accepted: int
    deduped: int
    rejected: int
    unlocked_count: int


@dataclass(frozen=True, slots=True)
class MetricSignalSpec:
    """Normalized metric mutation emitted by domain activity or telemetry evaluation."""

    metric_key: str
    actor_channel: ActorChannel
    delta: int = 1
    streak_mode: StreakMode = "none"
    dedup_key: bytes | None = None
    dedup_ttl_seconds: int = 0
    transaction_ref: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class UnlockedAchievement:
    """Unlocked achievement row returned by kb_infra.apply_metric_signal."""

    achievement_id: uuid.UUID
    slug: str
    series_slug: str | None
    tier: int | None
    title: str
    description: str
    category: str
    rarity: Rarity
    icon_asset_path: str
    metric_key: str
    metric_value: int
    threshold_value: int
    unlocked_at: datetime
    trigger_channel: ActorChannel
