# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""SQLAlchemy 2.0 ORM models for Meatloaf achievements and metric counters (KAN-588)."""

from __future__ import annotations

import uuid  # noqa: TC003
from datetime import datetime  # noqa: TC003
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database.models.base import Base


class AchievementDefinition(Base):
    """Global catalog definition for a Meatloaf achievement badge or progressive tier."""

    __tablename__ = "achievement_definitions"
    __table_args__ = (
        UniqueConstraint("slug", name="achievement_definitions_slug_key"),
        UniqueConstraint(
            "series_slug", "tier", name="achievement_definitions_series_slug_tier_key"
        ),
        CheckConstraint(
            "tier IS NULL OR tier >= 1",
            name="achievement_definitions_tier_check",
        ),
        CheckConstraint(
            "rarity IN ('common', 'silver', 'gold', 'epic', 'legendary')",
            name="achievement_definitions_rarity_check",
        ),
        CheckConstraint(
            "actor_channel IN ('human', 'agent_delegated', 'all')",
            name="achievement_definitions_actor_channel_check",
        ),
        CheckConstraint(
            "threshold_value >= 1",
            name="achievement_definitions_threshold_value_check",
        ),
        Index("idx_achievement_definitions_metric_active", "metric_key", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    series_slug: Mapped[str | None] = mapped_column(Text, nullable=True)
    tier: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    category: Mapped[str] = mapped_column(Text, nullable=False)
    rarity: Mapped[str] = mapped_column(Text, nullable=False)
    icon_asset_path: Mapped[str] = mapped_column(Text, nullable=False)
    metric_key: Mapped[str] = mapped_column(Text, nullable=False)
    actor_channel: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'all'"))
    threshold_value: Mapped[int] = mapped_column(BigInteger, nullable=False)
    is_secret: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    criteria_rule: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class UserMetricCounter(Base):
    """Per-workspace, per-principal metric counter and streak ledger."""

    __tablename__ = "user_metric_counters"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "principal_id",
            "metric_key",
            "actor_channel",
            name="user_metric_counters_ws_principal_metric_channel_key",
        ),
        CheckConstraint(
            "actor_channel IN ('human', 'agent_delegated')",
            name="user_metric_counters_actor_channel_check",
        ),
        CheckConstraint("value >= 0", name="user_metric_counters_value_check"),
        CheckConstraint("current_streak >= 0", name="user_metric_counters_current_streak_check"),
        CheckConstraint("best_streak >= 0", name="user_metric_counters_best_streak_check"),
        Index(
            "idx_user_metric_counters_lookup",
            "workspace_id",
            "principal_id",
            "metric_key",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE"), nullable=False
    )
    metric_key: Mapped[str] = mapped_column(Text, nullable=False)
    actor_channel: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    current_streak: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    best_streak: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    last_event_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class UserAchievement(Base):
    """Unlocked Meatloaf achievement record for a workspace principal."""

    __tablename__ = "user_achievements"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "principal_id",
            "achievement_id",
            name="user_achievements_ws_principal_achievement_key",
        ),
        CheckConstraint(
            "trigger_channel IN ('human', 'agent_delegated')",
            name="user_achievements_trigger_channel_check",
        ),
        Index(
            "idx_user_achievements_ws_principal",
            "workspace_id",
            "principal_id",
            "unlocked_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE"), nullable=False
    )
    achievement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("achievement_definitions.id", ondelete="CASCADE"), nullable=False
    )
    unlocked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    trigger_channel: Mapped[str] = mapped_column(
        Text, nullable=False, default="human", server_default=text("'human'")
    )
    transaction_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
