# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Event-driven Meatloaf metric counter engine and achievement evaluator (KAN-588)."""

from kanban.achievements.evaluator import (
    apply_metric_signal_and_notify,
    clear_achievement_listener,
    consume_sparkle_nonce,
    evaluate_profile_completion,
    handle_activity_event,
    mint_sparkle_nonce,
    record_reaction_metric,
    record_repo_binding_metric,
    record_totp_confirm_metric,
    register_achievement_listener,
)
from kanban.achievements.rules import (
    ALL_METRIC_RULES,
    EDIT_COALESCE_SECONDS,
    PROGRESSIVE_SERIES_METRICS,
    SINGLE_MILESTONE_METRICS,
    SPARKLE_NONCE_TTL_SECONDS,
    make_dedup_key,
    should_silence_toast,
)
from kanban.achievements.schemas import (
    ActorChannel,
    MetricSignalSpec,
    Rarity,
    TelemetryBatchRequest,
    TelemetryBatchResponse,
    TelemetryEventKind,
    TelemetryEventPayload,
    TelemetryObjectKind,
    ToastMode,
    UnlockedAchievement,
)

__all__ = [
    "ALL_METRIC_RULES",
    "EDIT_COALESCE_SECONDS",
    "PROGRESSIVE_SERIES_METRICS",
    "SINGLE_MILESTONE_METRICS",
    "SPARKLE_NONCE_TTL_SECONDS",
    "ActorChannel",
    "MetricSignalSpec",
    "Rarity",
    "TelemetryBatchRequest",
    "TelemetryBatchResponse",
    "TelemetryEventKind",
    "TelemetryEventPayload",
    "TelemetryObjectKind",
    "ToastMode",
    "UnlockedAchievement",
    "apply_metric_signal_and_notify",
    "clear_achievement_listener",
    "consume_sparkle_nonce",
    "evaluate_profile_completion",
    "handle_activity_event",
    "make_dedup_key",
    "mint_sparkle_nonce",
    "record_reaction_metric",
    "record_repo_binding_metric",
    "record_totp_confirm_metric",
    "register_achievement_listener",
    "should_silence_toast",
]
