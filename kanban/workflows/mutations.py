# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Allowed mutable field universe and field update application for workflow hooks.

KB-P5-17a, S14.1, S14.2, SEC-SNDBX-005 (KAN-756).
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import delete, select

from database.models.custom_field import CustomFieldDefinition
from database.models.issues import Issue, IssueAssignee, IssueLabel
from database.models.principals import Principal, User
from database.models.projects import Cycle, ProjectLabel, ProjectPriority
from kanban.api.problems import ProblemException
from kanban.content.unicode_guard import ContentNormalizeError
from kanban.custom_fields.output_formats import check_no_surrogates

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext

_CUSTOM_FIELD_SLUG_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")

MUTABLE_BASE_FIELDS: Final[frozenset[str]] = frozenset(
    {"labels", "priority", "assignees", "start_date", "due_date", "cycle"}
)

IMMUTABLE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "state",
        "state_id",
        "summary",
        "description_markdown",
        "created_by",
        "created_by_id",
        "original_created_by_id",
        "parent",
        "parent_issue_id",
        "id",
        "workspace_id",
        "project_id",
        "sequence_id",
    }
)

# Canonical set definition per spec
MUTABLE_FIELD_UNIVERSE: Final[frozenset[str]] = MUTABLE_BASE_FIELDS


def is_in_mutable_universe(field_name: str) -> bool:
    """Return True if field_name belongs to MUTABLE_FIELD_UNIVERSE or valid custom_fields.<slug>."""
    if field_name in MUTABLE_BASE_FIELDS:
        return True
    if field_name.startswith("custom_fields."):
        slug = field_name[len("custom_fields.") :]
        return bool(_CUSTOM_FIELD_SLUG_PATTERN.match(slug))
    return False


def validate_field_updates(
    allowed_mutable_fields: Collection[str],
    field_updates: Mapping[str, Any] | None,
) -> None:
    """Validate that every key in field_updates is permitted, in universe, and non-immutable."""
    if not field_updates:
        return

    allowed_set = set(allowed_mutable_fields)
    for key in field_updates:
        if key in IMMUTABLE_FIELDS:
            raise ProblemException(
                code="HOOK_MUTATION_NOT_ALLOWED",
                status=422,
                title="Hook Mutation Not Allowed",
                detail=f"Field '{key}' is immutable (TOCTOU security invariant)",
                field=key,
            )
        if not is_in_mutable_universe(key):
            raise ProblemException(
                code="HOOK_MUTATION_NOT_ALLOWED",
                status=422,
                title="Hook Mutation Not Allowed",
                detail=f"Field '{key}' is not in MUTABLE_FIELD_UNIVERSE",
                field=key,
            )
        if key not in allowed_set:
            raise ProblemException(
                code="HOOK_MUTATION_NOT_ALLOWED",
                status=422,
                title="Hook Mutation Not Allowed",
                detail=f"Field '{key}' is not in hook's allowed_mutable_fields",
                field=key,
            )


def _assert_clean_text(val: object, *, field: str) -> None:
    """Reject UTF-16 lone surrogates in hook mutation payloads."""
    try:
        check_no_surrogates(val)
    except ContentNormalizeError as exc:
        raise ProblemException(
            code="INVALID_UTF8_SURROGATE",
            status=422,
            title="Invalid UTF-8 Surrogate",
            detail="UTF-16 lone surrogate characters are forbidden",
            field=field,
        ) from exc


def _try_parse_uuid(raw: object) -> uuid.UUID | None:
    """Return parsed UUID when raw is a UUID or valid UUID string, else None."""
    if isinstance(raw, uuid.UUID):
        return raw
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw).strip())
    except ValueError:
        return None


def _parse_optional_date(val: object, *, field: str) -> dt.date | None:
    """Parse optional date value without raising unhandled ValueError."""
    if val is None:
        return None
    if isinstance(val, dt.datetime):
        return val.date()
    if isinstance(val, dt.date):
        return val
    _assert_clean_text(val, field=field)
    if isinstance(val, str):
        stripped = val.strip()
        if not stripped:
            return None
        try:
            return dt.date.fromisoformat(stripped)
        except ValueError as exc:
            raise ProblemException(
                code="INVALID_VALUE",
                status=422,
                title="Invalid Date Value",
                detail=f"Invalid ISO date format for '{field}'",
                field=field,
            ) from exc
    raise ProblemException(
        code="INVALID_VALUE",
        status=422,
        title="Invalid Date Value",
        detail=f"Expected ISO date string or date object for '{field}'",
        field=field,
    )


async def _apply_labels_update(
    session: AsyncSession,
    issue: Issue,
    val: object,
) -> tuple[Any, Any]:
    """Validate and apply project-scoped label updates to issue."""
    _assert_clean_text(val, field="labels")
    raw_labels: list[Any] = list(val) if isinstance(val, (list, tuple)) else [val]
    label_ids: list[uuid.UUID] = []

    for item in raw_labels:
        parsed_u = _try_parse_uuid(item)
        if parsed_u is not None:
            owned_id = (
                await session.execute(
                    select(ProjectLabel.id).where(
                        ProjectLabel.id == parsed_u,
                        ProjectLabel.workspace_id == issue.workspace_id,
                        ProjectLabel.project_id == issue.project_id,
                    )
                )
            ).scalar_one_or_none()
            if owned_id is None:
                raise ProblemException(
                    code="INVALID_REFERENCE",
                    status=422,
                    title="Invalid Label Reference",
                    detail=f"Label '{parsed_u}' does not belong to this project",
                    field="labels",
                )
            label_ids.append(owned_id)
            continue

        item_str = str(item).strip()
        if not item_str:
            raise ProblemException(
                code="INVALID_VALUE",
                status=422,
                title="Invalid Label Name",
                detail="Label name cannot be empty",
                field="labels",
            )
        found_id = (
            await session.execute(
                select(ProjectLabel.id).where(
                    ProjectLabel.workspace_id == issue.workspace_id,
                    ProjectLabel.project_id == issue.project_id,
                    ProjectLabel.name == item_str,
                )
            )
        ).scalar_one_or_none()
        if found_id is not None:
            label_ids.append(found_id)
        else:
            new_pl_id = uuid.uuid4()
            session.add(
                ProjectLabel(
                    id=new_pl_id,
                    workspace_id=issue.workspace_id,
                    project_id=issue.project_id,
                    name=item_str,
                    color_hex="#0284c7",
                )
            )
            await session.flush()
            label_ids.append(new_pl_id)

    unique_label_ids = list(dict.fromkeys(label_ids))
    await session.execute(delete(IssueLabel).where(IssueLabel.issue_id == issue.id))
    for lid in unique_label_ids:
        session.add(
            IssueLabel(
                issue_id=issue.id,
                label_id=lid,
                workspace_id=issue.workspace_id,
            )
        )
    return (None, [str(x) for x in unique_label_ids])


async def _apply_priority_update(
    session: AsyncSession,
    issue: Issue,
    val: object,
) -> tuple[str, str] | None:
    """Validate project-scoped priority UUID/name and update issue.priority_id."""
    _assert_clean_text(val, field="priority")
    prio_obj_id = _try_parse_uuid(val)
    if prio_obj_id is not None:
        owned_prio = (
            await session.execute(
                select(ProjectPriority.id).where(
                    ProjectPriority.id == prio_obj_id,
                    ProjectPriority.workspace_id == issue.workspace_id,
                    ProjectPriority.project_id == issue.project_id,
                )
            )
        ).scalar_one_or_none()
        if owned_prio is None:
            raise ProblemException(
                code="INVALID_REFERENCE",
                status=422,
                title="Invalid Priority Reference",
                detail=f"Priority '{prio_obj_id}' does not belong to this project",
                field="priority",
            )
        prio_obj_id = owned_prio
    elif val is not None:
        val_str = str(val).strip()
        p_stmt = select(ProjectPriority.id).where(
            ProjectPriority.workspace_id == issue.workspace_id,
            ProjectPriority.project_id == issue.project_id,
            (ProjectPriority.slug == val_str.lower()) | (ProjectPriority.label.ilike(val_str)),
        )
        prio_obj_id = (await session.execute(p_stmt)).scalar_one_or_none()

    if prio_obj_id is not None and prio_obj_id != issue.priority_id:
        old_prio = issue.priority_id
        issue.priority_id = prio_obj_id
        return (str(old_prio), str(prio_obj_id))
    return None


async def _apply_assignees_update(
    session: AsyncSession,
    issue: Issue,
    val: object,
) -> tuple[Any, list[Any]]:
    """Validate workspace-scoped assignees and update IssueAssignee rows."""
    _assert_clean_text(val, field="assignees")
    raw_assignees: list[Any] = list(val) if isinstance(val, (list, tuple)) else [val]
    resolved: list[tuple[uuid.UUID | None, str | None]] = []

    for a_item in raw_assignees:
        a_str = str(a_item).strip()
        if not a_str:
            continue
        parsed_p = _try_parse_uuid(a_str)
        if parsed_p is not None:
            owned_p_id = (
                await session.execute(
                    select(Principal.id).where(
                        Principal.id == parsed_p,
                        Principal.workspace_id == issue.workspace_id,
                        Principal.status == "ACTIVE",
                        Principal.principal_type.in_(("USER", "AGENT")),
                    )
                )
            ).scalar_one_or_none()
            if owned_p_id is None:
                raise ProblemException(
                    code="INVALID_REFERENCE",
                    status=422,
                    title="Invalid Assignee Reference",
                    detail=(
                        f"Assignee '{parsed_p}' does not belong to this workspace or is inactive"
                    ),
                    field="assignees",
                )
            resolved.append((owned_p_id, None))
            continue

        u_stmt = (
            select(User.id)
            .join(Principal, Principal.id == User.id)
            .where(
                User.workspace_id == issue.workspace_id,
                User.email == a_str,
                Principal.status == "ACTIVE",
                Principal.principal_type.in_(("USER", "AGENT")),
            )
        )
        target_p_id = (await session.execute(u_stmt)).scalar_one_or_none()
        if target_p_id is None:
            pr_stmt = select(Principal.id).where(
                Principal.workspace_id == issue.workspace_id,
                Principal.display_name == a_str,
                Principal.status == "ACTIVE",
                Principal.principal_type.in_(("USER", "AGENT")),
            )
            target_p_id = (await session.execute(pr_stmt)).scalar_one_or_none()

        resolved.append((target_p_id, a_str if target_p_id is None else None))

    await session.execute(delete(IssueAssignee).where(IssueAssignee.issue_id == issue.id))
    seen: set[tuple[uuid.UUID | None, str | None]] = set()
    for target_pid, free_text in resolved:
        dedupe_key = (target_pid, free_text)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        session.add(
            IssueAssignee(
                workspace_id=issue.workspace_id,
                issue_id=issue.id,
                principal_id=target_pid,
                free_text_assignee=free_text,
            )
        )
    return (None, raw_assignees)


async def _apply_cycle_update(
    session: AsyncSession,
    issue: Issue,
    val: object,
) -> tuple[str | None, str | None]:
    """Validate project-scoped cycle UUID/name and update issue.cycle_id."""
    _assert_clean_text(val, field="cycle")
    old_cy = issue.cycle_id
    new_cy_id = _try_parse_uuid(val)
    if new_cy_id is not None:
        owned_cy = (
            await session.execute(
                select(Cycle.id).where(
                    Cycle.id == new_cy_id,
                    Cycle.workspace_id == issue.workspace_id,
                    Cycle.project_id == issue.project_id,
                )
            )
        ).scalar_one_or_none()
        if owned_cy is None:
            raise ProblemException(
                code="INVALID_REFERENCE",
                status=422,
                title="Invalid Cycle Reference",
                detail=f"Cycle '{new_cy_id}' does not belong to this project",
                field="cycle",
            )
        new_cy_id = owned_cy
    elif val is not None:
        val_str = str(val).strip()
        cy_stmt = select(Cycle.id).where(
            Cycle.workspace_id == issue.workspace_id,
            Cycle.project_id == issue.project_id,
            Cycle.name.ilike(val_str),
        )
        new_cy_id = (await session.execute(cy_stmt)).scalar_one_or_none()

    issue.cycle_id = new_cy_id
    return (
        str(old_cy) if old_cy else None,
        str(new_cy_id) if new_cy_id else None,
    )


async def _apply_custom_fields_updates(
    session: AsyncSession,
    caller: PrincipalContext,
    issue: Issue,
    cf_updates: Mapping[str, object],
) -> dict[str, tuple[Any, Any]]:
    """Route editable custom_fields.<slug> updates via IssueCustomFieldValueService."""
    slugs = list(cf_updates.keys())
    defs_rows = (
        (
            await session.execute(
                select(CustomFieldDefinition).where(
                    CustomFieldDefinition.workspace_id == issue.workspace_id,
                    CustomFieldDefinition.project_id == issue.project_id,
                    CustomFieldDefinition.slug.in_(slugs),
                )
            )
        )
        .scalars()
        .all()
    )
    defs_by_slug = {d.slug: d for d in defs_rows}

    editable_values: dict[str, object] = {}
    for slug, val in cf_updates.items():
        cf_def = defs_by_slug.get(slug)
        if cf_def is None:
            continue
        if not cf_def.is_enabled or cf_def.field_kind != "editable":
            raise ProblemException(
                code="CUSTOM_FIELD_NOT_EDITABLE",
                status=422,
                title="Custom Field Not Editable",
                detail=(
                    f"Custom field '{slug}' is scripted or disabled and cannot be written by hooks"
                ),
                field=f"custom_fields.{slug}",
            )
        editable_values[slug] = val

    if not editable_values:
        return {}

    from kanban.custom_fields.values_service import (  # noqa: PLC0415
        IssueCustomFieldValueService,
    )

    applied = await IssueCustomFieldValueService.apply_to_issue_in_tx(
        session,
        caller=caller,
        issue=issue,
        values_map=editable_values,
        is_create=False,
    )
    applied_map = {slug: new_val for slug, _old_val, new_val in applied}
    changes: dict[str, tuple[Any, Any]] = {}
    for slug, raw_val in editable_values.items():
        changes[f"custom_fields.{slug}"] = (None, applied_map.get(slug, raw_val))
    return changes


def _apply_date_update(
    issue: Issue,
    key: str,
    val: object,
) -> tuple[str | None, str | None]:
    """Parse and apply start_date or due_date on issue."""
    old_val: dt.date | None = getattr(issue, key)
    new_val = _parse_optional_date(val, field=key)
    setattr(issue, key, new_val)
    return (
        old_val.isoformat() if old_val else None,
        new_val.isoformat() if new_val else None,
    )


async def _apply_base_field_update(
    session: AsyncSession,
    issue: Issue,
    key: str,
    val: object,
) -> tuple[str, tuple[Any, Any]] | None:
    """Apply one built-in mutable field update and return (field_key, change_tuple)."""
    if key == "labels":
        return ("labels", await _apply_labels_update(session, issue, val))
    if key == "priority":
        prio_change = await _apply_priority_update(session, issue, val)
        return ("priority", prio_change) if prio_change is not None else None
    if key == "assignees":
        return ("assignees", await _apply_assignees_update(session, issue, val))
    if key in ("start_date", "due_date"):
        return (key, _apply_date_update(issue, key, val))
    if key == "cycle":
        return ("cycle", await _apply_cycle_update(session, issue, val))
    return None


async def apply_field_updates(
    session: AsyncSession,
    issue: Issue,
    field_updates: Mapping[str, Any] | None,
    caller: PrincipalContext,
) -> dict[str, tuple[Any, Any]]:
    """Apply validated field_updates atomically within a SAVEPOINT, enforcing scope ownership."""
    if not field_updates:
        return {}

    changes: dict[str, tuple[Any, Any]] = {}
    cf_updates: dict[str, object] = {}

    async with session.begin_nested():
        for key, val in field_updates.items():
            if key.startswith("custom_fields."):
                cf_updates[key[len("custom_fields.") :]] = val
            else:
                res = await _apply_base_field_update(session, issue, key, val)
                if res is not None:
                    changes[res[0]] = res[1]

        if cf_updates:
            changes.update(await _apply_custom_fields_updates(session, caller, issue, cf_updates))

        await session.flush()

    return changes
