"""Realtime domain outbox activity listener.

Translates domain activity events (issues, comments, stickies, links) into
transactional OutboxEvent rows within the same database transaction.
Ensures zero mutation of Issue.updated_at or resource versions.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Issue, ObjectRecord, Principal, Project, Sticky, WorkflowState
from database.outbox.broker import MAX_PAYLOAD_BYTES, enqueue_outbox_event
from kanban.services.activity import (
    ActivityEnvelope,
    ActivityEventType,
    EphemeralEnvelope,
    _listeners,
    register_activity_listener,
)

logger = logging.getLogger("kanban.services.realtime_outbox")

_registered = False
_MIN_STICKY_CONTEXT_ROW_LEN = 2
_MIN_ACTOR_ROW_LEN = 3
_MAX_ACTOR_LABEL_CHARS = 64
_MIN_JSON_QUOTES_BYTES = 2
_MIN_SUFFIX_JSON_BYTES = 5
_MIN_PRINTABLE_CP = 0x20
_MAX_UNICODE_CP = 0x10FFFF
_SURROGATE_START = 0xD800
_SURROGATE_END = 0xDFFF
_MAX_COMPACT_DEPTH = 3
_MAX_LEAF_DICT_KEYS = 8
_SECRET_PREFIX_RE = re.compile(r"^(?:bearer\s+|sk-|ghp_|gho_|kb_)", re.IGNORECASE)
_CORE_OUTBOX_KEYS: tuple[str, ...] = (
    "key",
    "issue_key",
    "project_key",
    "project_id",
    "activity_event_type",
    "actor_label",
    "to_state_id",
    "to_state_name",
    "from_state_id",
    "from_state",
    "to_state",
    "transition_execution_id",
    "execution_id",
    "comment_id",
    "audit_comment_id",
    "grade",
    "link_id",
    "link_type",
    "source_id",
    "target_id",
    "id",
)
_PRESERVED_PROOF_KEYS: frozenset[str] = frozenset(
    {"ticket_key", "verdict", "grade", "qa_dir", "report_path"}
)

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


def _is_real_async_session(session: object) -> bool:
    """Return True for genuine SQLAlchemy AsyncSession instances (False for test AsyncMocks)."""
    return isinstance(session, AsyncSession)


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


def _json_ascii_size(payload: Mapping[str, Any]) -> int:
    """Measure serialized JSON byte length matching broker.enqueue_outbox_event."""
    return len(
        json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode(
            "utf-8"
        )
    )


def bound_json_ascii_str(value: str, max_json_bytes: int = 512) -> str:
    """Truncate string so json.dumps(result, ensure_ascii=True) stays within max_json_bytes."""
    if max_json_bytes <= _MIN_JSON_QUOTES_BYTES:
        return ""
    if len(json.dumps(value, ensure_ascii=True).encode("utf-8")) <= max_json_bytes:
        return value
    suffix = "..." if max_json_bytes >= _MIN_SUFFIX_JSON_BYTES else ""
    lo, hi = 0, len(value)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        candidate = f"{value[:mid]}{suffix}"
        if len(json.dumps(candidate, ensure_ascii=True).encode("utf-8")) <= max_json_bytes:
            lo = mid
        else:
            hi = mid - 1
    return f"{value[:lo]}{suffix}"


def sanitize_actor_label(raw: str | None) -> str | None:
    """Normalize display handle/label while stripping control chars, emails, and secrets."""
    if not isinstance(raw, str):
        return None
    cleaned = "".join(
        ch
        for ch in raw
        if _MIN_PRINTABLE_CP <= ord(ch) <= _MAX_UNICODE_CP
        and not (_SURROGATE_START <= ord(ch) <= _SURROGATE_END)
    ).strip()
    if not cleaned or _SECRET_PREFIX_RE.match(cleaned):
        return None
    if "@" in cleaned and " " not in cleaned and not cleaned.startswith("@"):
        local_part, _, domain_part = cleaned.partition("@")
        if "." in domain_part and local_part:
            cleaned = f"@{local_part}"
    return cleaned[:_MAX_ACTOR_LABEL_CHARS]


def _extract_actor_label_from_payload(raw_payload: Mapping[str, Any] | None) -> str | None:
    if not raw_payload:
        return None
    for key in ("actor_label", "actorHandle", "actor_handle", "actor_display_name", "actor_name"):
        candidate = sanitize_actor_label(
            raw_payload.get(key) if isinstance(raw_payload.get(key), str) else None
        )
        if candidate:
            return candidate
    actor_obj = raw_payload.get("actor")
    if isinstance(actor_obj, Mapping) and not actor_obj.get("redacted"):
        for key in ("handle", "slug", "display_name", "label"):
            candidate = sanitize_actor_label(
                actor_obj.get(key) if isinstance(actor_obj.get(key), str) else None
            )
            if candidate:
                return candidate
    return None


def _format_principal_label(
    canonical_key: object,
    display_name: object,
    principal_type: object,
) -> str | None:
    if isinstance(canonical_key, str) and canonical_key:
        if principal_type == "USER":
            return sanitize_actor_label(f"@{canonical_key.lstrip('@')}")
        return sanitize_actor_label(canonical_key)
    if isinstance(display_name, str) and display_name:
        return sanitize_actor_label(display_name)
    return None


async def resolve_actor_label(
    session: AsyncSession,
    actor_principal_id: UUID | None,
    raw_payload: Mapping[str, Any] | None = None,
) -> str:
    """Resolve a safe display handle/label for an actor without leaking secrets or email PII."""
    from_payload = _extract_actor_label_from_payload(raw_payload)
    if from_payload:
        return from_payload
    if actor_principal_id is None:
        return "system"

    cached_principal = _identity_map_get(session, Principal, actor_principal_id)
    cached_obj = _identity_map_get(session, ObjectRecord, actor_principal_id)
    if cached_principal is not None or cached_obj is not None:
        formatted = _format_principal_label(
            getattr(cached_obj, "canonical_key", None),
            getattr(cached_principal, "display_name", None),
            getattr(cached_principal, "principal_type", None),
        )
        if formatted:
            return formatted

    if _is_real_async_session(session):
        stmt = (
            select(Principal.display_name, Principal.principal_type, ObjectRecord.canonical_key)
            .outerjoin(ObjectRecord, ObjectRecord.id == Principal.id)
            .where(Principal.id == actor_principal_id)
        )
        row = _first_row(await session.execute(stmt))
        if row is not None and len(row) >= _MIN_ACTOR_ROW_LEN:
            formatted = _format_principal_label(row[2], row[0], row[1])
            if formatted:
                return formatted

    return f"@{actor_principal_id.hex[:8]}"


def _compact_mapping(
    mapping: Mapping[Any, Any],
    *,
    max_str_bytes: int,
    max_list_items: int,
    depth: int,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    items = list(mapping.items())
    if depth >= _MAX_COMPACT_DEPTH:
        for k, v in items[:_MAX_LEAF_DICT_KEYS]:
            if isinstance(v, str | int | float | bool) or v is None:
                out[str(k)] = bound_json_ascii_str(v, max_str_bytes) if isinstance(v, str) else v
        if len(items) > len(out):
            out["truncated"] = True
        return out
    for k, v in items:
        key_str = str(k)
        if key_str in _PRESERVED_PROOF_KEYS and isinstance(v, str):
            out[key_str] = bound_json_ascii_str(v, max_str_bytes)
        else:
            out[key_str] = _compact_value(
                v,
                max_str_bytes=max_str_bytes,
                max_list_items=max_list_items,
                depth=depth + 1,
            )
    return out


def _compact_value(
    value: Any,  # noqa: ANN401
    *,
    max_str_bytes: int,
    max_list_items: int,
    depth: int,
) -> Any:  # noqa: ANN401
    if isinstance(value, str):
        return bound_json_ascii_str(value, max_str_bytes)
    if isinstance(value, list | tuple):
        compacted_items = [
            _compact_value(
                item,
                max_str_bytes=max_str_bytes,
                max_list_items=max_list_items,
                depth=depth + 1,
            )
            for item in value[:max_list_items]
        ]
        if len(value) > max_list_items:
            compacted_items.append(f"...(+{len(value) - max_list_items} more)")
        return compacted_items
    if isinstance(value, Mapping):
        return _compact_mapping(
            value,
            max_str_bytes=max_str_bytes,
            max_list_items=max_list_items,
            depth=depth,
        )
    return value


def compact_outbox_payload(
    payload: dict[str, Any],
    *,
    max_bytes: int = MAX_PAYLOAD_BYTES,
) -> dict[str, Any]:
    """Ensure serialized JSON stays <= max_bytes under ensure_ascii=True."""
    if _json_ascii_size(payload) <= max_bytes:
        return payload

    core_set = set(_CORE_OUTBOX_KEYS)
    compacted: dict[str, Any] = {}
    for str_cap, list_cap in ((256, 3), (128, 2), (64, 1)):
        compacted = {"truncated": True}
        for key, val in payload.items():
            if key in core_set:
                compacted[key] = val
            else:
                compacted[key] = _compact_value(
                    val,
                    max_str_bytes=str_cap,
                    max_list_items=list_cap,
                    depth=0,
                )
        if _json_ascii_size(compacted) <= max_bytes:
            return compacted

    non_core_keys = sorted(
        (k for k in compacted if k not in core_set and k != "truncated"),
        key=lambda k: len(json.dumps(compacted[k], ensure_ascii=True, default=str)),
        reverse=True,
    )
    for k in non_core_keys:
        compacted.pop(k, None)
        if _json_ascii_size(compacted) <= max_bytes:
            return compacted

    minimal: dict[str, Any] = {"truncated": True}
    for key in _CORE_OUTBOX_KEYS:
        if key in payload:
            val = payload[key]
            minimal[key] = bound_json_ascii_str(val, 128) if isinstance(val, str) else val
    return minimal


async def _lookup_issue_state(
    session: AsyncSession,
    issue_id: UUID,
) -> tuple[UUID | None, str | None]:
    cached_issue = _identity_map_get(session, Issue, issue_id)
    cached_sid = getattr(cached_issue, "state_id", None) if cached_issue is not None else None
    if isinstance(cached_sid, UUID):
        return cached_sid, None
    if not _is_real_async_session(session):
        return None, None
    row = _first_row(
        await session.execute(
            select(Issue.state_id, WorkflowState.name)
            .join(WorkflowState, WorkflowState.id == Issue.state_id)
            .where(Issue.id == issue_id)
        )
    )
    if row is None:
        return None, None
    sid = row[0] if isinstance(row[0], UUID) else None
    sname = row[1] if isinstance(row[1], str) and row[1] else None
    return sid, sname


async def _lookup_state_name(session: AsyncSession, state_id: UUID) -> str | None:
    cached_state = _identity_map_get(session, WorkflowState, state_id)
    cached_name = getattr(cached_state, "name", None) if cached_state is not None else None
    if isinstance(cached_name, str) and cached_name:
        return cached_name
    if not _is_real_async_session(session):
        return None
    row = _first_row(
        await session.execute(select(WorkflowState.name).where(WorkflowState.id == state_id))
    )
    if row is not None and isinstance(row[0], str) and row[0]:
        return row[0]
    return None


async def _resolve_transition_state(
    session: AsyncSession,
    issue_id: UUID | None,
    raw_payload: dict[str, Any],
    ev_type: str,
) -> tuple[str | None, str | None]:
    """Resolve to_state_id and to_state_name for state transitions and WORK_COMPLETED."""
    to_state_uuid = _extract_uuid(raw_payload, "to_state_id", "toStateId")
    to_state_id = (
        str(to_state_uuid)
        if to_state_uuid is not None
        else _extract_string(raw_payload, "to_state_id", "toStateId")
    )
    to_state_name = _extract_string(
        raw_payload, "to_state_name", "to_state", "toStateName", "toState"
    )

    is_transition = ev_type in (
        ActivityEventType.ISSUE_STATE_CHANGED.value,
        ActivityEventType.WORK_COMPLETED.value,
    )
    if not is_transition:
        return to_state_id, to_state_name

    if to_state_uuid is None and issue_id is not None:
        resolved_sid, resolved_sname = await _lookup_issue_state(session, issue_id)
        if resolved_sid is not None:
            to_state_uuid = resolved_sid
            to_state_id = str(resolved_sid)
        if resolved_sname:
            to_state_name = to_state_name or resolved_sname

    if to_state_uuid is not None and not to_state_name:
        to_state_name = await _lookup_state_name(session, to_state_uuid)

    return to_state_id, to_state_name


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
    actor_label = await resolve_actor_label(
        session,
        getattr(envelope, "actor_principal_id", None),
        raw_payload,
    )

    if is_sticky:
        sticky_project_id, sticky_project_key = await _resolve_sticky_context(
            session, envelope.object_id, raw_payload
        )
        sticky_payload: dict[str, Any] = {
            "id": str(envelope.object_id) if envelope.object_id else "",
            "activity_event_type": ev_type,
            "actor_label": actor_label,
            **{
                k: v
                for k, v in raw_payload.items()
                if k
                not in (
                    "id",
                    "key",
                    "issue_key",
                    "project_key",
                    "activity_event_type",
                    "actor_label",
                )
            },
        }
        if sticky_project_id is not None:
            sticky_payload["project_id"] = str(sticky_project_id)
        if sticky_project_key:
            sticky_payload["project_key"] = sticky_project_key
        await enqueue_outbox_event(
            session,
            workspace_id=workspace_id,
            project_id=sticky_project_id,
            object_id=envelope.object_id,
            topic=topic,
            payload=compact_outbox_payload(sticky_payload),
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
    if not project_key and project_id is not None:
        project_key = (
            _cached_project_identifier(session, project_id)
            or (
                await _resolve_project_identifier(session, project_id)
                if _is_real_async_session(session)
                else None
            )
            or ""
        )

    to_state_id, to_state_name = await _resolve_transition_state(
        session, outbox_object_id, raw_payload, ev_type
    )

    outbox_payload: dict[str, Any] = {
        "key": issue_key or "",
        "issue_key": issue_key or "",
        "project_key": project_key,
        "activity_event_type": ev_type,
        "actor_label": actor_label,
        **{
            k: v
            for k, v in raw_payload.items()
            if k not in ("key", "issue_key", "project_key", "activity_event_type", "actor_label")
        },
    }
    if project_id is not None:
        outbox_payload["project_id"] = str(project_id)
    if to_state_id is not None:
        outbox_payload["to_state_id"] = to_state_id
    if to_state_name is not None:
        outbox_payload["to_state_name"] = to_state_name

    if (
        ev_type == ActivityEventType.WORK_COMPLETED.value
        and "verification_proof" in outbox_payload
        and _json_ascii_size(outbox_payload) > MAX_PAYLOAD_BYTES
    ):
        outbox_payload["verification_proof"] = _compact_value(
            outbox_payload["verification_proof"],
            max_str_bytes=256,
            max_list_items=3,
            depth=0,
        )
        outbox_payload["truncated"] = True

    await enqueue_outbox_event(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        object_id=outbox_object_id,
        topic=topic,
        payload=compact_outbox_payload(outbox_payload),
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
