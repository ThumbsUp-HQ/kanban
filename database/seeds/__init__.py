"""Authoritative database seed catalogs and idempotent upsert helpers."""

from database.seeds.achievement_catalog import (
    ACHIEVEMENT_CATALOG,
    ALLOWED_ACTOR_CHANNELS,
    ALLOWED_RARITIES,
    PROGRESSIVE_SERIES_COUNT,
    SINGLE_MILESTONE_COUNT,
    TOTAL_ACHIEVEMENT_COUNT,
    AchievementSeed,
    ActorChannel,
    Rarity,
    seed_achievement_definitions,
)

__all__ = [
    "ACHIEVEMENT_CATALOG",
    "ALLOWED_ACTOR_CHANNELS",
    "ALLOWED_RARITIES",
    "PROGRESSIVE_SERIES_COUNT",
    "SINGLE_MILESTONE_COUNT",
    "TOTAL_ACHIEVEMENT_COUNT",
    "AchievementSeed",
    "ActorChannel",
    "Rarity",
    "seed_achievement_definitions",
]
