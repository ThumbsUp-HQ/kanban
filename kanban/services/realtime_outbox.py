"""Realtime domain outbox activity listener.

Translates domain activity events (issues, comments, stickies, links) into
transactional OutboxEvent rows within the same database transaction.
Ensures zero mutation of Issue.updated_at or resource versions.
"""

from __future__ import annotations

import inspect
import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import select

from database.models import Issue, Project, Sticky
from database.outbox.broker import enqueue_outbox_event
from kanban.services.activity import (
    ActivityEnvelope,
    ActivityEventType,
    EphemeralEnvelope,
    _listeners,
    register_activity_listener,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("kanban.services.realtime_outbox")

_registered = False
_MIN_STICKY_CONTEXT_ROW_LEN = 2

_TOPIC_MAP: dict[str, tuple[str, bool]] = {
    ActivityEventType.ISSUE_CREATED.value: ("issue.created", False),
    ActivityEventType.ISSUE_STATE_CHANGED.value: ("issue.transitioned", False),
    ActivityEventType.WORK_COMPLETED.value: ("issue.transitioned", False),
    ActivityEventType.ISSUE_RANK_MOVED.value: ("issue.moved", False),
    ActivityEventType.ISSUE_MOVED.value: ("issue.moved", False),
    ActivityEventType.ISSUE_TRASHED.value: ("issue.deleted", False),
    ActivityEventType.ISSUE_PURGED.value: ("issue.deleted", False),
    ActivityEventType.ISSUE_FIELD_CHANGED.value: ("issue.updated", False),
    ActivityEventType.ISSUE_DESCRIPTION_CHANGED.value: ("issue.updated", False),
    ActivityEventType.ISSUE_LABELS_CHANGED.value: ("issue.updated", False),
    ActivityEventType.ISSUE_MODULES_CHANGED.value: ("issue.updated", False),
    ActivityEventType.ISSUE_MODULE_ADDED.value: ("issue.updated", False),
    ActivityEventType.ISSUE_MODULE_REMOVED.value: ("issue.updated", False),
    ActivityEventType.ASSIGNEE_ADDED.value: ("issue.updated", False),
    ActivityEventType.ASSIGNEE_REMOVED.value: ("issue.updated", False),
    ActivityEventType.ISSUE_CYCLE_CHANGED.value: ("issue.updated", False),
    ActivityEventType.ISSUE_ARCHIVED.value: ("issue.updated", False),
    ActivityEventType.ISSUE_UNARCHIVED.value: ("issue.updated", False),
    ActivityEventType.ISSUE_RESTORED.value: ("issue.updated", False),
    ActivityEventType.ISSUE_COPIED.value: ("issue.updated", False),
    ActivityEventType.LINK_CREATED.value: ("issue.updated", False),
    ActivityEventType.LINK_DELETED.value: ("issue.updated", False),
    ActivityEventType.WIP_HARD_LIMIT_OVERRIDDEN.value: ("issue.updated", False),
    ActivityEventType.WIP_LIMIT_OVERRIDDEN.value: ("issue.updated", False),
    ActivityEventType.COMMENT_CREATED.value: ("comment.created", False),
    ActivityEventType.COMMENT_EDITED.value: ("comment.updated", False),
    "COMMENT_UPDATED": ("comment.updated", False),
    ActivityEventType.COMMENT_DELETED.value: ("comment.deleted", False),
    ActivityEventType.STICKY_CREATED.value: ("sticky.created", True),
    ActivityEventType.STICKY_UNARCHIVED_COPY.value: ("sticky.created", True),
    ActivityEventType.STICKY_UPDATED.value: ("sticky.updated", True),
    ActivityEventType.STICKY_RECOLORED.value: ("sticky.updated", True),
    ActivityEventType.STICKY_PROMOTED_TO_DOC.value: ("sticky.promoted", True),
    "STICKY_PROMOTED": ("sticky.promoted", True),
    ActivityEventType.STICKY_TRASHED.value: ("sticky.deleted", True),
    "STICKY_DELETED": ("sticky.deleted", True),
}


def _extract_string(payload: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        val = payload.get(key)
        if isinstance(val, str) and val:
            return val
    return None


def _extract_uuid(payload: dict[str, Any], *keys: str) -> UUID | None:
    for key in keys:
        val = payload.get(key)
        if isinstance(val, UUID):
            return val
        if isinstance(val, str) and val:
            try:
                return UUID(val)
            except ValueError:
                continue
    return None


def _identity_map_get(session: AsyncSession, model: type[object], key_id: UUID | None) -> object:
    if key_id is None:
        return None
    imap = getattr(session, "identity_map", None)
    if isinstance(imap, dict):
        return imap.get((model, (key_id,)))
    return None


def _first_row(res: object) -> tuple[object, ...] | None:
    """Safely extract .first() without creating unawaited coroutines on unconfigured AsyncMocks."""
    first_fn = getattr(res, "first", None)
    if first_fn is None or inspect.iscoroutinefunction(first_fn):
        return None
    row = first_fn()
    if inspect.isawaitable(row):
        close_fn = getattr(row, "close", None)
        if callable(close_fn):
            close_fn()
        return None
    return row  # type: ignore[no-any-return]


async def _is_project_id(session: AsyncSession, candidate_id: UUID) -> bool:
    if _identity_map_get(session, Project, candidate_id) is not None:
        return True
    row = _first_row(await session.execute(select(Project.id).where(Project.id == candidate_id)))
    return row is not None and row[0] == candidate_id


async def _resolve_project_id_by_key(
    session: AsyncSession,
    workspace_id: UUID,
    project_key: str | None,
) -> UUID | None:
    if not project_key:
        return None
    row = _first_row(
        await session.execute(
            select(Project.id).where(
                Project.workspace_id == workspace_id,
                Project.identifier == project_key,
            )
        )
    )
    if row is not None and isinstance(row[0], UUID):
        return row[0]
    return None


def _cached_project_identifier(session: AsyncSession, project_id: UUID | None) -> str | None:
    cached_proj = _identity_map_get(session, Project, project_id)
    ident = getattr(cached_proj, "identifier", None) if cached_proj is not None else None
    return ident if isinstance(ident, str) and ident else None


async def _resolve_project_identifier(session: AsyncSession, project_id: UUID) -> str | None:
    ident = _cached_project_identifier(session, project_id)
    if ident is not None:
        return ident
    row = _first_row(
        await session.execute(select(Project.identifier).where(Project.id == project_id))
    )
    if row is not None and isinstance(row[0], str) and row[0]:
        return row[0]
    return None


async def _resolve_sticky_context(
    session: AsyncSession,
    object_id: UUID | None,
    raw_payload: dict[str, Any],
) -> tuple[UUID | None, str | None]:
    project_id = _extract_uuid(raw_payload, "project_id", "projectId")
    project_key = _extract_string(raw_payload, "project_key", "projectKey")

    if object_id is not None:
        cached_sticky = _identity_map_get(session, Sticky, object_id)
        pid = getattr(cached_sticky, "project_id", None) if cached_sticky is not None else None
        if isinstance(pid, UUID):
            project_id = pid
            project_key = _cached_project_identifier(session, project_id) or project_key

        if project_id is None or not project_key:
            stmt = (
                select(Sticky.project_id, Project.identifier)
                .join(Project, Project.id == Sticky.project_id)
                .where(Sticky.id == object_id)
            )
            row = _first_row(await session.execute(stmt))
            if row is not None and len(row) >= _MIN_STICKY_CONTEXT_ROW_LEN:
                project_id = row[0] if isinstance(row[0], UUID) else project_id
                project_key = row[1] if isinstance(row[1], str) and row[1] else project_key

    if project_id is not None and not project_key:
        project_key = await _resolve_project_identifier(session, project_id)

    return project_id, project_key


async def _resolve_purged_issue_context(
    session: AsyncSession,
    workspace_id: UUID,
    object_id: UUID | None,
    raw_payload: dict[str, Any],
    resolved: tuple[UUID | None, str | None],
) -> tuple[UUID | None, UUID | None]:
    project_id, issue_key = resolved
    payload_issue_id = _extract_uuid(raw_payload, "issue_id", "issueId", "purged_issue_id")
    outbox_object_id = object_id
    if object_id is not None and await _is_project_id(session, object_id):
        project_id = project_id or object_id
        outbox_object_id = payload_issue_id
    elif payload_issue_id is not None:
        outbox_object_id = payload_issue_id

    if project_id is None:
        inferred_pkey = (
            issue_key.split("-", 1)[0]
            if issue_key and "-" in issue_key
            else _extract_string(raw_payload, "project_key", "projectKey")
        )
        project_id = await _resolve_project_id_by_key(session, workspace_id, inferred_pkey)
    return project_id, outbox_object_id


async def _resolve_issue_context(
    session: AsyncSession,
    workspace_id: UUID,
    object_id: UUID | None,
    raw_payload: dict[str, Any],
    ev_type: str,
) -> tuple[UUID | None, UUID | None, str | None]:
    project_id = _extract_uuid(raw_payload, "project_id", "projectId")
    issue_key: str | None = None
    outbox_object_id: UUID | None = object_id

    cached_issue = _identity_map_get(session, Issue, object_id)
    if cached_issue is not None:
        pid = getattr(cached_issue, "project_id", None)
        project_id = pid if isinstance(pid, UUID) else project_id
        seq_id = getattr(cached_issue, "sequence_id", None)
        ident = _cached_project_identifier(session, project_id) if seq_id is not None else None
        if ident is not None and seq_id is not None:
            issue_key = f"{ident}-{seq_id}"

    if issue_key is None and object_id is not None:
        stmt = (
            select(Issue.project_id, Issue.sequence_id, Project.identifier)
            .join(Project, Project.id == Issue.project_id)
            .where(Issue.id == object_id)
        )
        row = _first_row(await session.execute(stmt))
        if row is not None:
            project_id = row[0] if isinstance(row[0], UUID) else project_id
            if isinstance(row[2], str) and row[1] is not None:
                issue_key = f"{row[2]}-{row[1]}"

    if issue_key is None:
        issue_key = _extract_string(raw_payload, "key", "issue_key", "issueKey")

    if ev_type == ActivityEventType.ISSUE_PURGED.value:
        project_id, outbox_object_id = await _resolve_purged_issue_context(
            session, workspace_id, object_id, raw_payload, (project_id, issue_key)
        )

    return project_id, outbox_object_id, issue_key


async def handle_activity_event(
    session: AsyncSession, envelope: ActivityEnvelope | EphemeralEnvelope
) -> None:
    """In-transaction activity listener translating mutations into outbox events."""
    ev_type = (
        envelope.event_type.value
        if hasattr(envelope.event_type, "value")
        else str(envelope.event_type)
    )

    mapping = _TOPIC_MAP.get(ev_type)
    if mapping is None:
        return

    topic, is_sticky = mapping
    workspace_id = envelope.workspace_id
    raw_payload = dict(envelope.payload) if envelope.payload else {}

    if is_sticky:
        sticky_project_id, sticky_project_key = await _resolve_sticky_context(
            session, envelope.object_id, raw_payload
        )
        sticky_payload: dict[str, Any] = {
            "id": str(envelope.object_id) if envelope.object_id else "",
            **raw_payload,
        }
        if sticky_project_id is not None:
            sticky_payload.setdefault("project_id", str(sticky_project_id))
        if sticky_project_key:
            sticky_payload.setdefault("project_key", sticky_project_key)
        await enqueue_outbox_event(
            session,
            workspace_id=workspace_id,
            project_id=sticky_project_id,
            object_id=envelope.object_id,
            topic=topic,
            payload=sticky_payload,
        )
        return

    project_id, outbox_object_id, issue_key = await _resolve_issue_context(
        session, workspace_id, envelope.object_id, raw_payload, ev_type
    )

    project_key = (
        issue_key.split("-", 1)[0]
        if issue_key and "-" in issue_key
        else _extract_string(raw_payload, "project_key", "projectKey") or ""
    )

    outbox_payload = {
        "key": issue_key or "",
        "issue_key": issue_key or "",
        "project_key": project_key,
        **{k: v for k, v in raw_payload.items() if k not in ("key", "issue_key", "project_key")},
    }

    await enqueue_outbox_event(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        object_id=outbox_object_id,
        topic=topic,
        payload=outbox_payload,
    )


def register_realtime_outbox_listener() -> None:
    """Register the realtime outbox activity listener idempotently."""
    global _registered  # noqa: PLW0603
    if handle_activity_event not in _listeners:
        register_activity_listener(handle_activity_event)
    _registered = True


def clear_realtime_outbox_listener() -> None:
    """Reset registration status for hermetic test suites."""
    global _registered  # noqa: PLW0603
    if handle_activity_event in _listeners:
        _listeners.remove(handle_activity_event)
    _registered = False
