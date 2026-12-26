# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Deterministic metric signal rules mapping domain activity to Meatloaf achievements."""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from kanban.achievements.schemas import ActorChannel, DefinitionChannel, MetricSignalSpec
from kanban.services.activity import ActivityEventType

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

EDIT_COALESCE_SECONDS: Final[int] = 120
MIN_FULL_READ_DWELL_MS: Final[int] = 2000
SPARKLE_NONCE_TTL_SECONDS: Final[int] = 300
UNIQUE_DEDUP_TTL_SECONDS: Final[int] = 315_360_000  # 10 years
SNAPBACK_TTL_SECONDS: Final[int] = 2_592_000  # 30 days
STALE_BACKLOG_DAYS: Final[int] = 30
DAILY_TRIAGE_THRESHOLD: Final[int] = 10
MASCOT_BOOP_FAST_COUNT: Final[int] = 5
MASCOT_BOOP_FAST_WINDOW_SECONDS: Final[int] = 10
MASCOT_BOOP_SUSTAINED_COUNT: Final[int] = 20
MASCOT_BOOP_SUSTAINED_WINDOW_SECONDS: Final[int] = 60

_HTTP_URL_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s<>)\"']+", re.IGNORECASE)
_NON_ALNUM_RE: Final[re.Pattern[str]] = re.compile(r"[^a-z0-9]")
_FULL_CAPABILITY_MASK: Final[int] = 31

VALID_WIKI_CHAPTER_SLUGS: Final[frozenset[str]] = frozenset(
    {
        "home",
        "admin-custom-scripted-fields-and-sandbox",
        "admin-diagnostics-and-link-inspector-studio",
        "agent-lease-fencing-workpads-and-push-protection",
        "architecture-delta-and-missing-features",
        "blinking-cursor-sparkle-completion-engine",
        "canonical-markdown-and-safe-media-pipeline",
        "clean-db-testing-and-governance-gates",
        "configuration-value-reference",
        "custom-scripts-and-json-security-architecture",
        "enterprise-whitespace-and-kanban-board",
        "feature-comparison",
        "guide-custom-fields",
        "hierarchical-docs-and-stickies-with-smart-promotion",
        "mcp-tools-reference",
        "migration-and-cutover-runbook",
        "multi-card-authentication-studio",
        "multi-provider-ai-engine-and-runners",
        "multi-source-migration-and-key-alias-redirects",
        "production-promotion-and-backup-runbook",
        "real-time-web-and-websocket-architecture",
        "rest-api-architecture-and-openapi-guide",
        "role-and-permission-matrix",
        "scripted-workflows-and-transition-helpers",
        "security-and-stride-threat-matrix",
        "statistical-flow-telemetry-and-lean-analytics",
        "studio-configuration-reference",
        "system-topology-and-multi-container-architecture",
        "three-surface-mcp-server-architecture",
        "ticket-screen-and-work-item-features",
        "universal-object-graph-and-link-auditor",
        "user-tasks-and-qa-matrix",
        "zero-trust-security-and-access-visibility",
        "zero-trust-service-auth-and-workload-oidc",
    }
)

VALID_SHORTCUT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "mod+k",
        "cmd+k",
        "ctrl+k",
        "shift+w",
        "shift+p",
        "[",
        "?",
        "esc",
        "escape",
        "mod+shift+f",
        "j",
        "k",
        "h",
        "l",
        "x",
        "shift+x",
        "c",
        "/",
        "mod+b",
        "mod+i",
        "mod+u",
        "mod+e",
        "mod+shift+x",
        "mod+shift+7",
        "mod+shift+8",
        "mod+enter",
        "shift+enter",
        "ctrl+space",
        "alt+right",
        "ctrl+right",
        "tab",
    }
)

_BULK_IMPORT_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        ActivityEventType.ISSUE_BULK_IMPORTED.value,
        ActivityEventType.PLANE_IMPORT_COMPLETED.value,
    }
)
_BULK_IMPORT_MARKER_VALUES: Final[frozenset[str]] = frozenset(
    {"issue.bulk_import", "bulk_import", "csv_import", "plane_import"}
)


@dataclass(frozen=True, slots=True)
class MetricRuleSpec:
    """Declarative specification for one of the 28 Meatloaf metric series or milestones."""

    metric_key: str
    thresholds: tuple[int, ...]
    actor_channel: DefinitionChannel
    is_progressive: bool
    is_secret: bool = False
    coalesce_seconds: int = 0
    is_streak: bool = False


PROGRESSIVE_SERIES_METRICS: Final[dict[str, MetricRuleSpec]] = {
    "view.full_read.any": MetricRuleSpec(
        metric_key="view.full_read.any",
        thresholds=(1, 50, 100, 500, 1500),
        actor_channel="all",
        is_progressive=True,
    ),
    "view.full_read.comment_thread": MetricRuleSpec(
        metric_key="view.full_read.comment_thread",
        thresholds=(1, 50, 100, 500, 1000),
        actor_channel="all",
        is_progressive=True,
    ),
    "edit.object.any": MetricRuleSpec(
        metric_key="edit.object.any",
        thresholds=(1, 25, 100, 500, 1000),
        actor_channel="all",
        is_progressive=True,
        coalesce_seconds=EDIT_COALESCE_SECONDS,
    ),
    "create.object.human": MetricRuleSpec(
        metric_key="create.object.human",
        thresholds=(1, 25, 100, 500, 1000),
        actor_channel="human",
        is_progressive=True,
    ),
    "agent.delegated.create": MetricRuleSpec(
        metric_key="agent.delegated.create",
        thresholds=(1, 50, 500, 2500, 10000),
        actor_channel="agent_delegated",
        is_progressive=True,
    ),
    "agent.delegated.transition_and_audit": MetricRuleSpec(
        metric_key="agent.delegated.transition_and_audit",
        thresholds=(1, 50, 500, 2500, 10000),
        actor_channel="agent_delegated",
        is_progressive=True,
    ),
    "workflow.triggered.any": MetricRuleSpec(
        metric_key="workflow.triggered.any",
        thresholds=(1, 50, 500, 2500, 10000),
        actor_channel="all",
        is_progressive=True,
    ),
    "ai.assist.accepted": MetricRuleSpec(
        metric_key="ai.assist.accepted",
        thresholds=(1, 25, 100, 500, 1000),
        actor_channel="all",
        is_progressive=True,
    ),
    "transition.issue.completed": MetricRuleSpec(
        metric_key="transition.issue.completed",
        thresholds=(1, 25, 100, 500, 1000),
        actor_channel="all",
        is_progressive=True,
    ),
    "quality.zero_defect_streak": MetricRuleSpec(
        metric_key="quality.zero_defect_streak",
        thresholds=(1, 10, 25, 50, 100),
        actor_channel="all",
        is_progressive=True,
        is_streak=True,
    ),
    "graph.link.created": MetricRuleSpec(
        metric_key="graph.link.created",
        thresholds=(1, 25, 100, 500, 1000),
        actor_channel="all",
        is_progressive=True,
    ),
    "collab.touch.any": MetricRuleSpec(
        metric_key="collab.touch.any",
        thresholds=(1, 25, 100, 500, 1000),
        actor_channel="all",
        is_progressive=True,
    ),
}

SINGLE_MILESTONE_METRICS: Final[dict[str, MetricRuleSpec]] = {
    "onboarding.first_board_action": MetricRuleSpec(
        metric_key="onboarding.first_board_action",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
    ),
    "onboarding.profile_complete": MetricRuleSpec(
        metric_key="onboarding.profile_complete",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
    ),
    "onboarding.workflow_and_repo_bound": MetricRuleSpec(
        metric_key="onboarding.workflow_and_repo_bound",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
    ),
    "security.webauthn_aal2": MetricRuleSpec(
        metric_key="security.webauthn_aal2",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
    ),
    "security.scoped_mcp_key": MetricRuleSpec(
        metric_key="security.scoped_mcp_key",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
    ),
    "security.hostile_paste_blocked": MetricRuleSpec(
        metric_key="security.hostile_paste_blocked",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
        is_secret=True,
    ),
    "resilience.snapback_recovered": MetricRuleSpec(
        metric_key="resilience.snapback_recovered",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
    ),
    "triage.backlog_cleanup_10": MetricRuleSpec(
        metric_key="triage.backlog_cleanup_10",
        thresholds=(10,),
        actor_channel="all",
        is_progressive=False,
    ),
    "delivery.cycle_100_pct": MetricRuleSpec(
        metric_key="delivery.cycle_100_pct",
        thresholds=(100,),
        actor_channel="all",
        is_progressive=False,
    ),
    "workflow.crazy_idea_parked": MetricRuleSpec(
        metric_key="workflow.crazy_idea_parked",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
    ),
    "graph.module_dash_linked": MetricRuleSpec(
        metric_key="graph.module_dash_linked",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
    ),
    "knowledge.first_sticky_promoted": MetricRuleSpec(
        metric_key="knowledge.first_sticky_promoted",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
    ),
    "ux.dark_theme_enabled": MetricRuleSpec(
        metric_key="ux.dark_theme_enabled",
        thresholds=(1,),
        actor_channel="human",
        is_progressive=False,
    ),
    "ux.keyboard_shortcuts_25": MetricRuleSpec(
        metric_key="ux.keyboard_shortcuts_25",
        thresholds=(25,),
        actor_channel="human",
        is_progressive=False,
    ),
    "secret.midnight_shipper": MetricRuleSpec(
        metric_key="secret.midnight_shipper",
        thresholds=(1,),
        actor_channel="all",
        is_progressive=False,
        is_secret=True,
    ),
    "secret.mascot_boop_5": MetricRuleSpec(
        metric_key="secret.mascot_boop_5",
        thresholds=(5,),
        actor_channel="human",
        is_progressive=False,
        is_secret=True,
    ),
}

ALL_METRIC_RULES: Final[dict[str, MetricRuleSpec]] = {
    **PROGRESSIVE_SERIES_METRICS,
    **SINGLE_MILESTONE_METRICS,
}

CREATE_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        ActivityEventType.ISSUE_CREATED.value,
        ActivityEventType.COMMENT_CREATED.value,
        ActivityEventType.DOC_CREATED.value,
        ActivityEventType.PAGE_CREATED.value,
        ActivityEventType.STICKY_CREATED.value,
        ActivityEventType.CYCLE_CREATED.value,
        ActivityEventType.MODULE_CREATED.value,
        ActivityEventType.VIEW_CREATED.value,
    }
)

EDIT_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        ActivityEventType.ISSUE_FIELD_CHANGED.value,
        ActivityEventType.ISSUE_DESCRIPTION_CHANGED.value,
        ActivityEventType.ISSUE_STATE_CHANGED.value,
        ActivityEventType.ISSUE_LABELS_CHANGED.value,
        ActivityEventType.ISSUE_MODULES_CHANGED.value,
        ActivityEventType.ISSUE_MODULE_ADDED.value,
        ActivityEventType.ISSUE_MODULE_REMOVED.value,
        ActivityEventType.ISSUE_CYCLE_CHANGED.value,
        ActivityEventType.ASSIGNEE_ADDED.value,
        ActivityEventType.ASSIGNEE_REMOVED.value,
        ActivityEventType.COMMENT_EDITED.value,
        ActivityEventType.DOC_UPDATED.value,
        ActivityEventType.PAGE_UPDATED.value,
        ActivityEventType.PAGE_MOVED.value,
        ActivityEventType.PAGE_VERSION_RESTORED.value,
        ActivityEventType.STICKY_UPDATED.value,
        ActivityEventType.STICKY_RECOLORED.value,
    }
)

BOARD_ACTION_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        ActivityEventType.ISSUE_CREATED.value,
        ActivityEventType.ISSUE_MOVED.value,
        ActivityEventType.ISSUE_RANK_MOVED.value,
        ActivityEventType.ISSUE_STATE_CHANGED.value,
        ActivityEventType.WORK_COMPLETED.value,
        ActivityEventType.STICKY_CREATED.value,
        ActivityEventType.STICKY_UPDATED.value,
    }
)

WORKFLOW_TRIGGER_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        ActivityEventType.SYNC_HOOK_APPROVED.value,
        ActivityEventType.SYNC_HOOK_REJECTED.value,
        ActivityEventType.GATE_APPROVED.value,
        ActivityEventType.GATE_REJECTED.value,
        ActivityEventType.GATE_TIMED_OUT.value,
        ActivityEventType.CUSTOM_FIELD_SERVER_INVOKED.value,
    }
)

AGENT_TRANSITION_AUDIT_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        ActivityEventType.ISSUE_STATE_CHANGED.value,
        ActivityEventType.WORK_COMPLETED.value,
        ActivityEventType.GATE_APPROVED.value,
        ActivityEventType.GATE_REJECTED.value,
        ActivityEventType.SYNC_HOOK_APPROVED.value,
        ActivityEventType.SYNC_HOOK_REJECTED.value,
    }
)


def make_dedup_key(namespace: str, *parts: str) -> bytes:
    """Compute a deterministic 32-byte SHA-256 deduplication key."""
    joined = "|".join((namespace, *parts))
    return hashlib.sha256(joined.encode("utf-8")).digest()


def is_crazy_ideas_state(name: str | None) -> bool:
    """Return True when a workflow state name matches Crazy_Ideas."""
    if not isinstance(name, str):
        return False
    normalized = _NON_ALNUM_RE.sub("", name.lower())
    return normalized == "crazyideas"


def should_silence_toast(toast_mode: str, rarity: str) -> bool:
    """Evaluate user preference toast suppression rule for an unlocked trophy."""
    if toast_mode == "silent":
        return True
    return toast_mode == "rare_plus" and rarity == "common"


def is_dash_or_external_url(text_val: str | None) -> bool:
    """Return True if text contains a Dash CI/CD or external HTTP(S) resource link."""
    if not isinstance(text_val, str) or not text_val:
        return False
    return bool(_HTTP_URL_RE.search(text_val))


def is_bulk_import_activity(event_type: str, payload: Mapping[str, Any]) -> bool:
    """Return True if an activity originated from CSV or Plane bulk import."""
    if event_type in _BULK_IMPORT_EVENT_TYPES:
        return True
    if payload.get("bulk_import") is True or payload.get("imported") is True:
        return True
    action = str(payload.get("action") or "").strip().lower()
    source = str(payload.get("source") or "").strip().lower()
    return action in _BULK_IMPORT_MARKER_VALUES or source in _BULK_IMPORT_MARKER_VALUES


def is_valid_gate_approved_payload(payload: Mapping[str, Any]) -> bool:
    """Return True only when a GATE_APPROVED payload represents a real, non-warned gate pass."""
    exec_id_raw = payload.get("execution_id")
    if not exec_id_raw or isinstance(exec_id_raw, bool):
        return False
    try:
        uuid.UUID(str(exec_id_raw))
    except (ValueError, TypeError, AttributeError):
        return False
    if payload.get("fail_open_warn") or payload.get("gate_bypassed"):
        return False
    return payload.get("gate_evaluated") is not False


def evaluate_boop_sliding_window(
    timestamps: Sequence[datetime],
    now: datetime,
) -> tuple[bool, int, int, list[datetime]]:
    """Evaluate 5-in-10s or 20-in-60s sliding window for secret.mascot_boop_5.

    Normalizes timestamps to UTC, prunes entries outside the trailing 60-second
    window, appends the current hit, and returns:
    ``(triggered, count_10s, count_60s, pruned_timestamps)``.
    """
    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    cutoff_60s = now_utc - timedelta(seconds=MASCOT_BOOP_SUSTAINED_WINDOW_SECONDS)
    cutoff_10s = now_utc - timedelta(seconds=MASCOT_BOOP_FAST_WINDOW_SECONDS)

    pruned: list[datetime] = []
    for ts in timestamps:
        ts_utc = ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)
        if cutoff_60s <= ts_utc <= now_utc:
            pruned.append(ts_utc)
    pruned.append(now_utc)
    pruned.sort()

    count_10s = sum(1 for ts in pruned if ts >= cutoff_10s)
    count_60s = len(pruned)
    triggered = count_10s >= MASCOT_BOOP_FAST_COUNT or count_60s >= MASCOT_BOOP_SUSTAINED_COUNT
    return triggered, count_10s, count_60s, pruned


def derive_simple_signals_for_activity(  # noqa: C901, PLR0912, PLR0913
    event_type: str,
    *,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    actor_channel: ActorChannel,
    object_id: uuid.UUID | None,
    activity_id: uuid.UUID | None,
    payload: Mapping[str, Any],
) -> list[MetricSignalSpec]:
    """Derive deterministic metric signals from a single activity or ephemeral event."""
    tx_ref = str(activity_id) if activity_id is not None else None
    signals: list[MetricSignalSpec] = []
    bulk_import = is_bulk_import_activity(event_type, payload)

    if event_type in CREATE_EVENT_TYPES and not bulk_import:
        create_key = (
            "agent.delegated.create"
            if actor_channel == "agent_delegated"
            else "create.object.human"
        )
        signals.append(
            MetricSignalSpec(
                metric_key=create_key,
                actor_channel=actor_channel,
                delta=1,
                transaction_ref=tx_ref,
                metadata={"event_type": event_type},
            )
        )
        if (
            event_type == ActivityEventType.COMMENT_CREATED.value
            and actor_channel == "agent_delegated"
        ):
            is_audit_comment = any(
                bool(payload.get(k)) for k in ("gate_id", "execution_id", "is_qa_audit", "verdict")
            )
            if is_audit_comment:
                signals.append(
                    MetricSignalSpec(
                        metric_key="agent.delegated.transition_and_audit",
                        actor_channel=actor_channel,
                        delta=1,
                        transaction_ref=tx_ref,
                        metadata={"event_type": event_type},
                    )
                )

    if event_type in EDIT_EVENT_TYPES:
        coalesce_target = str(object_id or activity_id or "global")
        signals.append(
            MetricSignalSpec(
                metric_key="edit.object.any",
                actor_channel=actor_channel,
                delta=1,
                dedup_key=make_dedup_key(
                    "edit_coalesce",
                    str(workspace_id),
                    str(principal_id),
                    coalesce_target,
                    actor_channel,
                ),
                dedup_ttl_seconds=EDIT_COALESCE_SECONDS,
                transaction_ref=tx_ref,
                metadata={"event_type": event_type},
            )
        )

    if event_type in BOARD_ACTION_EVENT_TYPES and not bulk_import:
        signals.append(
            MetricSignalSpec(
                metric_key="onboarding.first_board_action",
                actor_channel=actor_channel,
                delta=1,
                dedup_key=make_dedup_key(
                    "first_board_action",
                    str(workspace_id),
                    str(principal_id),
                ),
                dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                transaction_ref=tx_ref,
                metadata={"event_type": event_type},
            )
        )

    if actor_channel == "agent_delegated" and event_type in AGENT_TRANSITION_AUDIT_EVENT_TYPES:
        signals.append(
            MetricSignalSpec(
                metric_key="agent.delegated.transition_and_audit",
                actor_channel=actor_channel,
                delta=1,
                transaction_ref=tx_ref,
                metadata={"event_type": event_type},
            )
        )

    if event_type == ActivityEventType.ISSUE_STATE_CHANGED.value and is_crazy_ideas_state(
        payload.get("to_state")
    ):
        signals.append(
            MetricSignalSpec(
                metric_key="workflow.crazy_idea_parked",
                actor_channel=actor_channel,
                delta=1,
                dedup_key=make_dedup_key(
                    "crazy_idea",
                    str(workspace_id),
                    str(principal_id),
                ),
                dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                transaction_ref=tx_ref,
            )
        )

    if event_type == ActivityEventType.WORK_COMPLETED.value:
        unique_target = str(object_id or activity_id or "unknown")
        signals.append(
            MetricSignalSpec(
                metric_key="transition.issue.completed",
                actor_channel=actor_channel,
                delta=1,
                dedup_key=make_dedup_key(
                    "unique_completed",
                    str(workspace_id),
                    str(principal_id),
                    unique_target,
                ),
                dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                transaction_ref=tx_ref,
            )
        )

    if event_type in WORKFLOW_TRIGGER_EVENT_TYPES:
        signals.append(
            MetricSignalSpec(
                metric_key="workflow.triggered.any",
                actor_channel=actor_channel,
                delta=1,
                transaction_ref=tx_ref,
                metadata={"event_type": event_type},
            )
        )

    if event_type == ActivityEventType.GATE_APPROVED.value:
        if is_valid_gate_approved_payload(payload):
            signals.append(
                MetricSignalSpec(
                    metric_key="quality.zero_defect_streak",
                    actor_channel=actor_channel,
                    delta=1,
                    streak_mode="increment",
                    transaction_ref=tx_ref,
                    metadata={"event_type": event_type},
                )
            )
    elif event_type in (
        ActivityEventType.GATE_REJECTED.value,
        ActivityEventType.GATE_ABORTED_STALE.value,
        ActivityEventType.GATE_TIMED_OUT.value,
        ActivityEventType.SYNC_HOOK_REJECTED.value,
    ):
        signals.append(
            MetricSignalSpec(
                metric_key="quality.zero_defect_streak",
                actor_channel=actor_channel,
                delta=0,
                streak_mode="reset",
                transaction_ref=tx_ref,
                metadata={"event_type": event_type},
            )
        )

    if event_type == ActivityEventType.STICKY_PROMOTED_TO_DOC.value:
        signals.append(
            MetricSignalSpec(
                metric_key="ai.assist.accepted",
                actor_channel=actor_channel,
                delta=1,
                transaction_ref=tx_ref,
                metadata={"source": "sticky_promoted"},
            )
        )
        signals.append(
            MetricSignalSpec(
                metric_key="knowledge.first_sticky_promoted",
                actor_channel=actor_channel,
                delta=1,
                dedup_key=make_dedup_key(
                    "first_sticky_promoted",
                    str(workspace_id),
                    str(principal_id),
                ),
                dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                transaction_ref=tx_ref,
            )
        )

    if event_type == ActivityEventType.LINK_CREATED.value:
        signals.append(
            MetricSignalSpec(
                metric_key="graph.link.created",
                actor_channel=actor_channel,
                delta=1,
                transaction_ref=tx_ref,
            )
        )

    if event_type in (
        ActivityEventType.MENTION_ACCESS_ACKNOWLEDGED.value,
        ActivityEventType.ACL_ENTRY_GRANTED.value,
    ):
        signals.append(
            MetricSignalSpec(
                metric_key="collab.touch.any",
                actor_channel=actor_channel,
                delta=1,
                transaction_ref=tx_ref,
                metadata={"event_type": event_type},
            )
        )

    if event_type == ActivityEventType.WEBAUTHN_VERIFIED.value:
        signals.append(
            MetricSignalSpec(
                metric_key="security.webauthn_aal2",
                actor_channel=actor_channel,
                delta=1,
                dedup_key=make_dedup_key(
                    "webauthn_aal2",
                    str(workspace_id),
                    str(principal_id),
                ),
                dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                transaction_ref=tx_ref,
            )
        )

    if event_type == ActivityEventType.MCP_KEY_MINTED.value:
        is_scoped = (
            payload.get("scope_tier") == "project"
            or payload.get("project_id") is not None
            or bool(payload.get("allowed_tools"))
            or bool(payload.get("allowed_project_ids"))
            or (
                isinstance(payload.get("capability_mask"), int)
                and int(payload["capability_mask"]) < _FULL_CAPABILITY_MASK
            )
        )
        if is_scoped:
            signals.append(
                MetricSignalSpec(
                    metric_key="security.scoped_mcp_key",
                    actor_channel=actor_channel,
                    delta=1,
                    dedup_key=make_dedup_key(
                        "scoped_mcp_key",
                        str(workspace_id),
                        str(principal_id),
                    ),
                    dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                    transaction_ref=tx_ref,
                )
            )

    if (
        event_type == "HOSTILE_PASTE_BLOCKED"
        or payload.get("hostile_paste_blocked") is True
        or (
            isinstance(payload.get("hidden_nodes_pruned"), int)
            and int(payload["hidden_nodes_pruned"]) > 0
        )
        or (isinstance(payload.get("links_disarmed"), int) and int(payload["links_disarmed"]) > 0)
    ):
        signals.append(
            MetricSignalSpec(
                metric_key="security.hostile_paste_blocked",
                actor_channel=actor_channel,
                delta=1,
                dedup_key=make_dedup_key(
                    "hostile_paste_blocked",
                    str(workspace_id),
                    str(principal_id),
                ),
                dedup_ttl_seconds=UNIQUE_DEDUP_TTL_SECONDS,
                transaction_ref=tx_ref,
            )
        )

    return signals
