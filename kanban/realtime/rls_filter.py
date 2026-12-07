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
    "EXCLUDED_CLIENT_TOPIC_PREFIXES",
    "EXTERNAL_COLLABORATOR_REDACTED",
    "NOTIFICATION_TOPICS",
    "WORKSPACE_ALLOWLISTED_TOPICS",
    "OutboxEventLike",
    "authorize_event_recipients",
    "authorize_principal_objects",
    "authorize_workspace_principals",
    "is_excluded_client_topic",
    "is_notification_topic",
    "redact_event_payload",
    "requires_object_id",
]

ACHIEVEMENT_NOTIFICATION_TOPIC: Final[str] = "notification.achievement_unlocked"

NOTIFICATION_TOPICS: Final[frozenset[str]] = frozenset(
    {
        "notification.created",
        "notification.read",
        "notification.read_all",
    }
)

EXCLUDED_CLIENT_TOPIC_PREFIXES: Final[tuple[str, ...]] = (
    "security.",
    "internal.",
    "system.",
    "audit.",
)

WORKSPACE_ALLOWLISTED_TOPICS: Final[frozenset[str]] = frozenset({"workspace.updated"})


def is_notification_topic(topic: str | None) -> bool:
    """Return True if topic is a recipient-scoped notification channel event."""
    if not isinstance(topic, str):
        return False
    return (
        topic in NOTIFICATION_TOPICS
        or topic == ACHIEVEMENT_NOTIFICATION_TOPIC
        or topic.startswith("notification.")
    )


def is_excluded_client_topic(topic: str | None) -> bool:
    """Return True if topic must never be delivered to client WS/SSE subscribers."""
    if not isinstance(topic, str):
        return False
    return topic.strip().lower().startswith(EXCLUDED_CLIENT_TOPIC_PREFIXES)


def requires_object_id(topic: str | None) -> bool:
    """Return True if topic requires a non-null object_id for per-object RLS authorization."""
    if not isinstance(topic, str):
        return False
    return topic.strip().lower().startswith("sticky.")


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


async def authorize_workspace_principals(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    candidate_principals: Sequence[uuid.UUID] | AbstractSet[uuid.UUID],
) -> set[uuid.UUID]:
    """Return active non-guest internal workspace members for allowlisted workspace-level topics."""
    if not candidate_principals:
        return set()

    candidates_list = list(dict.fromkeys(candidate_principals))
    await session.execute(
        text("SELECT set_config('app.workspace_id', :ws_id, true)"),
        {"ws_id": str(workspace_id)},
    )
    rows = (
        await session.scalars(
            text(
                "SELECT p.id "
                "FROM principals p "
                "WHERE p.id = ANY (CAST(:pids AS uuid[])) "
                "  AND p.workspace_id = :ws_id "
                "  AND p.status = 'ACTIVE' "
                "  AND p.principal_type <> 'SCRIPT_EPHEMERAL' "
                "  AND EXISTS ("
                "      SELECT 1 FROM role_bindings rb "
                "      WHERE rb.workspace_id = :ws_id "
                "        AND rb.scope_type IN ('workspace', 'server') "
                "        AND rb.role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN', 'WORKSPACE_MEMBER') "
                "        AND rb.principal_id = ANY (app_effective_principal_set_for(p.id))"
                "  ) "
                "  AND NOT EXISTS ("
                "      SELECT 1 FROM role_bindings g_rb "
                "      WHERE g_rb.workspace_id = :ws_id "
                "        AND g_rb.role = 'WORKSPACE_GUEST' "
                "        AND g_rb.principal_id = ANY (app_effective_principal_set_for(p.id))"
                "  )"
            ),
            {"pids": candidates_list, "ws_id": workspace_id},
        )
    ).all()
    return {uuid.UUID(str(pid)) for pid in rows}


async def _authorize_objectless_event(
    session: AsyncSession,
    topic: str | None,
    workspace_id: uuid.UUID | None,
    candidates_set: set[uuid.UUID],
) -> set[uuid.UUID]:
    """Fail-closed authorization for events with neither object_id nor project_id."""
    if is_notification_topic(topic):
        return candidates_set
    normalized_topic = topic.strip().lower() if isinstance(topic, str) else ""
    if normalized_topic in WORKSPACE_ALLOWLISTED_TOPICS and workspace_id is not None:
        return await authorize_workspace_principals(
            session,
            workspace_id=workspace_id,
            candidate_principals=candidates_set,
        )
    return set()


async def authorize_event_recipients(  # noqa: PLR0911
    session: AsyncSession,
    event: OutboxEventLike | object,
    candidate_principals: Sequence[uuid.UUID] | AbstractSet[uuid.UUID],
) -> set[uuid.UUID]:
    """Verify delivery-time VIEW access for candidate principals on an event's target object.

    Spec S3.3 / KB-P3-16 / SEC-RLTIME-004:
    - Rejects internal/security topics (security.*, internal.*, system.*, audit.*) fail-closed.
    - Requires non-null object_id on sticky.* events.
    - Rejects non-notification events lacking both object_id and project_id fail-closed unless
      explicitly allowlisted in WORKSPACE_ALLOWLISTED_TOPICS and backed by active workspace roles.
    - Runs one batched query against effective_resource_access evaluating
      (allow_mask & 1) = 1 AND (deny_mask & 1) = 0 on target_id for the event's workspace.
    """
    if not candidate_principals:
        return set()

    topic: str | None = getattr(event, "topic", None)
    if is_excluded_client_topic(topic):
        return set()

    candidates_set = _filter_notification_candidates(event, candidate_principals)
    if not candidates_set:
        return set()

    object_id: uuid.UUID | None = getattr(event, "object_id", None)
    workspace_id: uuid.UUID | None = getattr(event, "workspace_id", None)
    project_id: uuid.UUID | None = getattr(event, "project_id", None)

    if requires_object_id(topic) and object_id is None:
        return set()

    target_id = object_id if object_id is not None else project_id
    if target_id is None:
        return await _authorize_objectless_event(session, topic, workspace_id, candidates_set)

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
