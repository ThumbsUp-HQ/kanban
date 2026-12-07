# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Delivery-time Row-Level Security (RLS) authorization and redaction filter (KB-P3-16)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable

from sqlalchemy import text

if TYPE_CHECKING:
    from collections.abc import Sequence
    from collections.abc import Set as AbstractSet

    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "ACHIEVEMENT_NOTIFICATION_TOPIC",
    "EXTERNAL_COLLABORATOR_REDACTED",
    "NOTIFICATION_TOPICS",
    "OutboxEventLike",
    "authorize_event_recipients",
    "authorize_principal_objects",
    "is_notification_topic",
    "redact_event_payload",
]

ACHIEVEMENT_NOTIFICATION_TOPIC: Final[str] = "notification.achievement_unlocked"

NOTIFICATION_TOPICS: Final[frozenset[str]] = frozenset(
    {
        "notification.created",
        "notification.read",
        "notification.read_all",
    }
)


def is_notification_topic(topic: str | None) -> bool:
    """Return True if topic is a recipient-scoped notification channel event."""
    if not isinstance(topic, str):
        return False
    return (
        topic in NOTIFICATION_TOPICS
        or topic == ACHIEVEMENT_NOTIFICATION_TOPIC
        or topic.startswith("notification.")
    )


EXTERNAL_COLLABORATOR_REDACTED: Final[dict[str, Any]] = {
    "redacted": True,
    "label": "1 External Collaborator",
}


@runtime_checkable
class OutboxEventLike(Protocol):
    """Protocol matching domain outbox events and envelopes."""

    workspace_id: uuid.UUID
    object_id: uuid.UUID | None
    project_id: uuid.UUID | None


def redact_event_payload(payload: dict[str, Any], *, is_visible: bool = True) -> dict[str, Any]:
    """Redact actor metadata in outbox event payload when outside recipient visibility boundary.

    Spec S3.4: Replaces actor object with standard {"redacted": True, "label": "1 External
    Collaborator"} placeholder and eliminates actor identifiers from the top level.
    """
    if is_visible:
        return dict(payload)

    redacted = dict(payload)
    if "actor" in redacted:
        redacted["actor"] = dict(EXTERNAL_COLLABORATOR_REDACTED)

    # Cleanse any direct actor identifier leakage
    for sensitive_key in (
        "actor_principal_id",
        "actor_id",
        "actor_email",
        "actor_handle",
        "actor_name",
    ):
        redacted.pop(sensitive_key, None)

    return redacted


def _filter_notification_candidates(
    event: OutboxEventLike | object,
    candidate_principals: Sequence[uuid.UUID] | AbstractSet[uuid.UUID],
) -> set[uuid.UUID]:
    """Intersect candidates with recipient_principal_id for notification events."""
    topic: str | None = getattr(event, "topic", None)
    raw_payload: Any = getattr(event, "payload", None)
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}

    is_notif = is_notification_topic(topic) or "recipient_principal_id" in payload
    if not is_notif:
        return set(candidate_principals)

    recipient_raw = payload.get("recipient_principal_id")
    if not recipient_raw:
        return set()
    try:
        recipient_uuid = uuid.UUID(str(recipient_raw))
    except (ValueError, TypeError, AttributeError):
        return set()
    return set(candidate_principals) & {recipient_uuid}


async def authorize_event_recipients(
    session: AsyncSession,
    event: OutboxEventLike | object,
    candidate_principals: Sequence[uuid.UUID] | AbstractSet[uuid.UUID],
) -> set[uuid.UUID]:
    """Verify delivery-time VIEW access for candidate principals on an event's target object.

    Spec S3.3 / KB-P3-16: Runs one batched query against effective_resource_access evaluating
    (allow_mask & 1) = 1 AND (deny_mask & 1) = 0 on event.object_id (or project_id) for the
    event's workspace.
    """
    if not candidate_principals:
        return set()

    candidates_set = _filter_notification_candidates(event, candidate_principals)
    if not candidates_set:
        return set()

    object_id: uuid.UUID | None = getattr(event, "object_id", None)
    workspace_id: uuid.UUID | None = getattr(event, "workspace_id", None)
    project_id: uuid.UUID | None = getattr(event, "project_id", None)

    target_id = object_id if object_id is not None else project_id
    if target_id is None:
        # Event is not bound to a specific object or project; return remaining candidate principals.
        return candidates_set

    if workspace_id is None:
        ws_val = await session.scalar(
            text("SELECT workspace_id FROM objects WHERE id = :obj_id"),
            {"obj_id": target_id},
        )
        if ws_val is None:
            return set()
        workspace_id = uuid.UUID(str(ws_val))

    candidates_list = list(candidates_set)
    await session.execute(
        text("SELECT set_config('app.workspace_id', :ws_id, true)"),
        {"ws_id": str(workspace_id)},
    )
    active_pid = await session.scalar(
        text(
            "SELECT set_config("
            "  'app.principal_id',"
            "  COALESCE("
            "    NULLIF("
            "      CASE WHEN cardinality(app_effective_principal_set()) > 0 "
            "           THEN current_setting('app.principal_id', true) "
            "      END, ''"
            "    ),"
            "    (SELECT p_id::text "
            "     FROM unnest(CAST(:pids AS uuid[])) AS p_id "
            "     WHERE cardinality(app_effective_principal_set_for(p_id)) > 0 "
            "     LIMIT 1),"
            "    ''"
            "  ),"
            "  true"
            ")"
        ),
        {"pids": candidates_list},
    )
    if not active_pid:
        return set()

    rows = (
        await session.scalars(
            text(
                "SELECT DISTINCT era.principal_id "
                "FROM effective_resource_access era "
                "JOIN principals p ON p.id = era.principal_id "
                "WHERE era.object_id = :obj_id "
                "  AND era.workspace_id = :ws_id "
                "  AND era.principal_id = ANY (CAST(:pids AS uuid[])) "
                "  AND p.workspace_id = :ws_id "
                "  AND p.status = 'ACTIVE' "
                "  AND (era.allow_mask & 1) = 1 "
                "  AND (era.deny_mask & 1) = 0 "
                "  AND ("
                "      COALESCE("
                "          NULLIF("
                "              current_setting('app.credential_capability_mask', true), ''"
                "          )::integer,"
                "          1"
                "      ) & 1"
                "  ) = 1 "
                "  AND ("
                "      NULLIF(current_setting('app.agent_principal_id', true), '') IS NULL "
                "      OR EXISTS ("
                "          SELECT 1 FROM effective_resource_access agent_era "
                "          WHERE agent_era.object_id = era.object_id "
                "            AND agent_era.workspace_id = :ws_id "
                "            AND agent_era.principal_id = ANY ("
                "                app_effective_principal_set_for("
                "                    NULLIF("
                "                        current_setting('app.agent_principal_id', true), ''"
                "                    )::uuid"
                "                )"
                "            )"
                "            AND (agent_era.allow_mask & 1) = 1 "
                "            AND (agent_era.deny_mask & 1) = 0"
                "      )"
                "  )"
            ),
            {
                "obj_id": target_id,
                "pids": candidates_list,
                "ws_id": workspace_id,
            },
        )
    ).all()

    return {uuid.UUID(str(pid)) for pid in rows}


async def authorize_principal_objects(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    object_ids: Sequence[uuid.UUID] | AbstractSet[uuid.UUID],
) -> set[uuid.UUID]:
    """Batch-verify VIEW capability for one principal across multiple object/project IDs."""
    if not object_ids:
        return set()

    unique_ids = list(dict.fromkeys(object_ids))
    await session.execute(
        text(
            "SELECT set_config('app.workspace_id', :ws_id, true), "
            "       set_config('app.principal_id', :pid, true)"
        ),
        {"ws_id": str(workspace_id), "pid": str(principal_id)},
    )
    rows = (
        await session.scalars(
            text(
                "SELECT oid "
                "FROM unnest(CAST(:obj_ids AS uuid[])) AS oid "
                "WHERE app_has_object_capability(oid, 1)"
            ),
            {"obj_ids": unique_ids},
        )
    ).all()
    return {uuid.UUID(str(oid)) for oid in rows}
