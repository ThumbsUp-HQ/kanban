# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Persistence, validation, RBAC, and hydration for editable custom field values (KAN-577)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from database.models import (
    CustomFieldDefinition,
    Issue,
    IssueCustomFieldValue,
    ObjectKind,
    ObjectRecord,
)
from kanban.api.problems import ProblemException, not_found
from kanban.api.v1.schemas.custom_fields import CustomFieldValueItem
from kanban.attachments.reference_guard import guard_and_bind_attachment_references
from kanban.content.unicode_guard import ContentNormalizeError
from kanban.custom_fields.output_formats import (
    check_no_surrogates,
    parse_editable_format_metadata,
    scrub_editable_field_value,
    validate_editable_field_value,
)
from kanban.security.granular_permissions import GranularPermission, require_permissions
from kanban.security.permissions import Capability, require_capability
from kanban.security.push_protection import enforce_secret_push_protection
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.issue_keys import resolve_issue_ref

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext


def _is_empty_required_value(output_format: str, val: object) -> bool:
    if val is None:
        return True
    if output_format in ("text", "url", "select", "date") and isinstance(val, str):
        return val.strip() == ""
    return output_format == "multi_select" and isinstance(val, list) and len(val) == 0


def _assert_no_surrogates_or_422(val: object, *, field: str | None = None) -> None:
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


def validate_and_scan_editable_value(
    defn: CustomFieldDefinition,
    raw_value: object,
    *,
    enforce_required: bool = True,
) -> Any:  # noqa: ANN401
    """Validate an editable custom field value, check surrogates, and enforce push protection.

    Returns ``None`` when an optional field is explicitly cleared (`None` or empty string).
    """
    _assert_no_surrogates_or_422(raw_value, field=defn.slug)

    # Treat empty string as clear/unset for url/date/select when not required
    normalized_raw = raw_value
    if (
        isinstance(normalized_raw, str)
        and normalized_raw.strip() == ""
        and defn.output_format in ("url", "date", "select")
    ):
        normalized_raw = None

    if normalized_raw is None:
        if enforce_required and defn.is_required:
            raise ProblemException(
                code="CUSTOM_FIELD_REQUIRED",
                status=422,
                title="Custom Field Required",
                detail=f"Custom field '{defn.name}' ({defn.slug}) is required",
                field=defn.slug,
            )
        return None

    try:
        meta = parse_editable_format_metadata(defn.output_format, defn.output_format_metadata)
        validated = validate_editable_field_value(defn.output_format, meta, normalized_raw)
    except (ValueError, TypeError) as exc:
        raise ProblemException(
            code="CUSTOM_FIELD_VALUE_INVALID",
            status=422,
            title="Invalid Custom Field Value",
            detail=f"Invalid value for '{defn.slug}' ({defn.output_format}): {exc}",
            field=defn.slug,
        ) from exc

    if (
        enforce_required
        and defn.is_required
        and _is_empty_required_value(defn.output_format, validated)
    ):
        raise ProblemException(
            code="CUSTOM_FIELD_REQUIRED",
            status=422,
            title="Custom Field Required",
            detail=f"Custom field '{defn.name}' ({defn.slug}) cannot be empty",
            field=defn.slug,
        )

    if defn.output_format in ("text", "url") and isinstance(validated, str) and validated:
        enforce_secret_push_protection(validated, field=defn.slug)

    return validated


def serialize_editable_value_item(
    defn: CustomFieldDefinition,
    row: IssueCustomFieldValue | None,
) -> CustomFieldValueItem:
    """Serialize an editable definition and optional stored value into CustomFieldValueItem."""
    if row is not None:
        raw_val = scrub_editable_field_value(row.value_json)
        status_str = "stored"
        updated_at_str = row.updated_at.isoformat()
        updated_by_str = str(row.updated_by_id) if row.updated_by_id is not None else None
    else:
        raw_val = (
            scrub_editable_field_value(defn.default_value)
            if defn.default_value is not None
            else None
        )
        status_str = "unset"
        updated_at_str = None
        updated_by_str = None

    return CustomFieldValueItem(
        field_id=str(defn.id),
        slug=defn.slug,
        name=defn.name,
        field_kind="editable",
        output_format=defn.output_format,
        output_format_metadata=dict(defn.output_format_metadata),
        is_required=defn.is_required,
        show_in_create_modal=defn.show_in_create_modal,
        default_value=scrub_editable_field_value(defn.default_value),
        sort_order=defn.sort_order,
        value=raw_val,
        updated_at=updated_at_str,
        updated_by_id=updated_by_str,
        computed_at=updated_at_str,
        last_latency_ms=0,
        tier=None,
        token_scope=defn.target_scope,
        credential_mode=defn.credential_mode,
        status=status_str,
    )


async def _assert_issue_mutable_for_custom_fields(
    session: AsyncSession,
    caller: PrincipalContext,
    issue: Issue,
    *,
    fencing_token: int | None = None,
) -> Issue:
    """Lock target Issue FOR UPDATE, then enforce lease/fencing, locks, EDIT cap, and RBAC."""
    from kanban.issues.lease_service import validate_caller_lease_and_fencing  # noqa: PLC0415

    locked_issue = (
        await session.execute(
            select(Issue)
            .where(Issue.id == issue.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if locked_issue is None:  # pragma: no cover
        not_found()
    issue = locked_issue

    await validate_caller_lease_and_fencing(session, caller, issue, fencing_token=fencing_token)

    obj = await session.get(ObjectRecord, issue.id, populate_existing=True)
    if obj is not None and obj.archived_at is not None:
        raise ProblemException(
            code="ISSUE_ARCHIVED",
            status=409,
            title="Issue Archived",
            detail="Archived issues are read-only and cannot be modified",
        )

    if issue.pending_transition_exec_id is not None:
        raise ProblemException(
            code="TRANSITION_HELD",
            status=409,
            title="Transition Held",
            detail="Issue modification is blocked while an asynchronous transition gate is pending",
        )

    await require_capability(session, caller, issue.id, Capability.EDIT)
    await require_permissions(
        session,
        caller,
        issue.workspace_id,
        {GranularPermission.FIELD_MODIFY_CUSTOM_FIELDS.value},
        project_id=issue.project_id,
        object_readable=True,
        object_id=issue.id,
    )
    return issue


async def find_project_field(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    field_ref: str,
) -> CustomFieldDefinition | None:
    """Resolve a project custom field definition by UUID or slug."""
    stmt = select(CustomFieldDefinition).where(
        CustomFieldDefinition.workspace_id == workspace_id,
        CustomFieldDefinition.project_id == project_id,
    )
    try:
        uid = uuid.UUID(field_ref)
        stmt = stmt.where(CustomFieldDefinition.id == uid)
    except ValueError:
        stmt = stmt.where(CustomFieldDefinition.slug == field_ref)
    return (await session.execute(stmt)).scalar_one_or_none()


_find_project_field = find_project_field


async def _upsert_or_delete_value(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    issue_id: uuid.UUID,
    field_id: uuid.UUID,
    actor_id: uuid.UUID,
    validated_value: object,
) -> tuple[Any, IssueCustomFieldValue | None]:
    """Upsert or delete a single issue_custom_field_values row, returning (old_val, new_row)."""
    existing = (
        await session.execute(
            select(IssueCustomFieldValue).where(
                IssueCustomFieldValue.issue_id == issue_id,
                IssueCustomFieldValue.field_id == field_id,
            )
        )
    ).scalar_one_or_none()
    old_val = existing.value_json if existing is not None else None

    if validated_value is None:
        if existing is not None:
            await session.delete(existing)
            await session.flush()
        return old_val, None

    now = datetime.now(UTC)
    if existing is not None:
        existing.value_json = validated_value
        existing.updated_by_id = actor_id
        existing.updated_at = now
        await session.flush()
        return old_val, existing

    stmt = (
        insert(IssueCustomFieldValue)
        .values(
            workspace_id=workspace_id,
            project_id=project_id,
            issue_id=issue_id,
            field_id=field_id,
            value_json=validated_value,
            updated_by_id=actor_id,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[IssueCustomFieldValue.issue_id, IssueCustomFieldValue.field_id],
            set_={
                "value_json": validated_value,
                "updated_by_id": actor_id,
                "updated_at": now,
            },
        )
        .returning(IssueCustomFieldValue)
        .execution_options(populate_existing=True)
    )
    row = (await session.execute(stmt)).scalar_one()
    await session.flush()
    return old_val, row


class IssueCustomFieldValueService:
    """Service managing per-issue editable custom field reads and writes."""

    @classmethod
    async def put_single_field(  # noqa: PLR0913, PLR0917
        cls,
        session: AsyncSession,
        caller: PrincipalContext,
        issue_key: str,
        field_ref: str,
        raw_value: object,
        fencing_token: int | None = None,
    ) -> CustomFieldValueItem:
        """Set or clear a single editable custom field value on an issue."""
        issue = await resolve_issue_ref(session, caller, issue_key)
        issue = await _assert_issue_mutable_for_custom_fields(
            session, caller, issue, fencing_token=fencing_token
        )

        defn = await _find_project_field(session, issue.workspace_id, issue.project_id, field_ref)
        if defn is None or not defn.is_enabled:
            not_found()

        if defn.field_kind != "editable":
            raise ProblemException(
                code="CUSTOM_FIELD_NOT_EDITABLE",
                status=422,
                title="Custom Field Not Editable",
                detail=(
                    f"Custom field '{defn.slug}' is a scripted/computed field and cannot be "
                    "manually edited"
                ),
                field=defn.slug,
            )

        validated = validate_and_scan_editable_value(defn, raw_value, enforce_required=True)
        existing_cf = (
            await session.execute(
                select(IssueCustomFieldValue).where(
                    IssueCustomFieldValue.issue_id == issue.id,
                    IssueCustomFieldValue.field_id == defn.id,
                )
            )
        ).scalar_one_or_none()
        await guard_and_bind_attachment_references(
            session,
            caller,
            workspace_id=issue.workspace_id,
            project_id=issue.project_id,
            target_owner_id=issue.id,
            target_owner_type=ObjectKind.ISSUE,
            new_payload=validated,
            old_payload=existing_cf.value_json if existing_cf is not None else None,
        )
        old_val, saved_row = await _upsert_or_delete_value(
            session,
            workspace_id=issue.workspace_id,
            project_id=issue.project_id,
            issue_id=issue.id,
            field_id=defn.id,
            actor_id=caller.principal_id,
            validated_value=validated,
        )

        if old_val != validated:
            await session.execute(
                update(ObjectRecord)
                .where(ObjectRecord.id == issue.id)
                .values(updated_at=datetime.now(UTC))
            )
            await record_activity(
                session,
                workspace_id=issue.workspace_id,
                object_id=issue.id,
                actor_principal_id=caller.principal_id,
                event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
                payload={
                    "field": f"custom_field:{defn.slug}",
                    "old": old_val,
                    "new": validated,
                },
            )
            await session.flush()

        return serialize_editable_value_item(defn, saved_row)

    @classmethod
    async def patch_fields_batch(
        cls,
        session: AsyncSession,
        caller: PrincipalContext,
        issue_key: str,
        values_map: Mapping[str, object],
        fencing_token: int | None = None,
    ) -> list[CustomFieldValueItem]:
        """Batch-update editable custom fields on an issue atomically."""
        _assert_no_surrogates_or_422(dict(values_map))

        issue = await resolve_issue_ref(session, caller, issue_key)
        issue = await _assert_issue_mutable_for_custom_fields(
            session, caller, issue, fencing_token=fencing_token
        )

        async with session.begin_nested():
            changes = await cls.apply_to_issue_in_tx(
                session,
                caller=caller,
                issue=issue,
                values_map=values_map,
                is_create=False,
            )
        if changes:
            await session.execute(
                update(ObjectRecord)
                .where(ObjectRecord.id == issue.id)
                .values(updated_at=datetime.now(UTC))
            )
            for slug, old_val, new_val in changes:
                await record_activity(
                    session,
                    workspace_id=issue.workspace_id,
                    object_id=issue.id,
                    actor_principal_id=caller.principal_id,
                    event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
                    payload={
                        "field": f"custom_field:{slug}",
                        "old": old_val,
                        "new": new_val,
                    },
                )
            await session.flush()

        return await cls.list_editable_items_for_issue(session, issue)

    @staticmethod
    def _resolve_create_inputs_map(
        all_defs: Sequence[CustomFieldDefinition],
        provided: Mapping[str, object],
    ) -> dict[uuid.UUID, object]:
        defs_by_slug = {d.slug: d for d in all_defs}
        defs_by_id = {str(d.id): d for d in all_defs}
        resolved_inputs: dict[uuid.UUID, object] = {}
        for ref_key, raw_val in provided.items():
            defn = defs_by_slug.get(ref_key) or defs_by_id.get(ref_key)
            if defn is None:
                raise ProblemException(
                    code="INVALID_REFERENCE",
                    status=422,
                    title="Invalid Custom Field Reference",
                    detail=f"Custom field '{ref_key}' does not exist in this project",
                    field=ref_key,
                )
            if defn.field_kind != "editable":
                raise ProblemException(
                    code="CUSTOM_FIELD_NOT_EDITABLE",
                    status=422,
                    title="Custom Field Not Editable",
                    detail=f"Custom field '{defn.slug}' is scripted and cannot be manually set",
                    field=defn.slug,
                )
            resolved_inputs[defn.id] = raw_val
        return resolved_inputs

    @classmethod
    async def validate_for_issue_create(
        cls,
        session: AsyncSession,
        caller: PrincipalContext,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        values_map: Mapping[str, object] | None,
    ) -> list[tuple[CustomFieldDefinition, Any]]:
        """Validate custom_fields payload and defaults prior to issue INSERT."""
        provided = dict(values_map or {})
        if provided:
            _assert_no_surrogates_or_422(provided)

            await require_permissions(
                session,
                caller,
                workspace_id,
                {GranularPermission.FIELD_MODIFY_CUSTOM_FIELDS.value},
                project_id=project_id,
                object_readable=True,
            )

        all_defs = list(
            (
                await session.execute(
                    select(CustomFieldDefinition)
                    .where(
                        CustomFieldDefinition.workspace_id == workspace_id,
                        CustomFieldDefinition.project_id == project_id,
                        CustomFieldDefinition.is_enabled.is_(True),
                    )
                    .order_by(
                        CustomFieldDefinition.sort_order.asc(),
                        CustomFieldDefinition.created_at.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        resolved_inputs = cls._resolve_create_inputs_map(all_defs, provided)

        to_persist: list[tuple[CustomFieldDefinition, Any]] = []
        for defn in all_defs:
            if defn.field_kind != "editable":
                continue
            source_val = resolved_inputs.get(defn.id, defn.default_value)
            if defn.id in resolved_inputs or source_val is not None:
                val = validate_and_scan_editable_value(defn, source_val, enforce_required=True)
                if val is not None:
                    to_persist.append((defn, val))
            elif defn.is_required:
                raise ProblemException(
                    code="CUSTOM_FIELD_REQUIRED",
                    status=422,
                    title="Custom Field Required",
                    detail=f"Custom field '{defn.name}' ({defn.slug}) is required",
                    field=defn.slug,
                )

        return to_persist

    @classmethod
    async def persist_validated_on_create(
        cls,
        session: AsyncSession,
        caller: PrincipalContext,
        issue: Issue,
        validated_pairs: Sequence[tuple[CustomFieldDefinition, Any]],
    ) -> None:
        """Insert pre-validated editable custom field rows inside create_issue SAVEPOINT."""
        now = datetime.now(UTC)
        for defn, val in validated_pairs:
            session.add(
                IssueCustomFieldValue(
                    workspace_id=issue.workspace_id,
                    project_id=issue.project_id,
                    issue_id=issue.id,
                    field_id=defn.id,
                    value_json=val,
                    updated_by_id=caller.principal_id,
                    created_at=now,
                    updated_at=now,
                )
            )
        if validated_pairs:
            await session.flush()

    @classmethod
    async def apply_to_issue_in_tx(  # noqa: PLR0913
        cls,
        session: AsyncSession,
        *,
        caller: PrincipalContext,
        issue: Issue,
        values_map: Mapping[str, object],
        is_create: bool = False,
        fencing_token: int | None = None,
    ) -> list[tuple[str, Any, Any]]:
        """Validate and upsert/delete editable custom fields for an existing issue."""
        del is_create
        if fencing_token is not None:
            from kanban.issues.lease_service import validate_caller_lease_and_fencing  # noqa: PLC0415

            await validate_caller_lease_and_fencing(
                session, caller, issue, fencing_token=fencing_token
            )
        _assert_no_surrogates_or_422(dict(values_map))

        prepared: list[tuple[CustomFieldDefinition, Any]] = []
        for ref_key, raw_val in values_map.items():
            defn = await _find_project_field(session, issue.workspace_id, issue.project_id, ref_key)
            if defn is None or not defn.is_enabled:
                raise ProblemException(
                    code="INVALID_REFERENCE",
                    status=422,
                    title="Invalid Custom Field Reference",
                    detail=f"Custom field '{ref_key}' does not exist in this project",
                    field=ref_key,
                )
            if defn.field_kind != "editable":
                raise ProblemException(
                    code="CUSTOM_FIELD_NOT_EDITABLE",
                    status=422,
                    title="Custom Field Not Editable",
                    detail=f"Custom field '{defn.slug}' is scripted and cannot be manually set",
                    field=defn.slug,
                )
            validated = validate_and_scan_editable_value(defn, raw_val, enforce_required=True)
            prepared.append((defn, validated))

        changes: list[tuple[str, Any, Any]] = []
        for defn, validated in prepared:
            existing_cf = (
                await session.execute(
                    select(IssueCustomFieldValue).where(
                        IssueCustomFieldValue.issue_id == issue.id,
                        IssueCustomFieldValue.field_id == defn.id,
                    )
                )
            ).scalar_one_or_none()
            await guard_and_bind_attachment_references(
                session,
                caller,
                workspace_id=issue.workspace_id,
                project_id=issue.project_id,
                target_owner_id=issue.id,
                target_owner_type=ObjectKind.ISSUE,
                new_payload=validated,
                old_payload=existing_cf.value_json if existing_cf is not None else None,
            )
            old_val, _ = await _upsert_or_delete_value(
                session,
                workspace_id=issue.workspace_id,
                project_id=issue.project_id,
                issue_id=issue.id,
                field_id=defn.id,
                actor_id=caller.principal_id,
                validated_value=validated,
            )
            if old_val != validated:
                changes.append((defn.slug, old_val, validated))
        return changes

    @classmethod
    async def list_editable_items_for_issue(
        cls,
        session: AsyncSession,
        issue: Issue,
    ) -> list[CustomFieldValueItem]:
        """Return serialized CustomFieldValueItems for all enabled editable fields on issue."""
        defs = list(
            (
                await session.execute(
                    select(CustomFieldDefinition)
                    .where(
                        CustomFieldDefinition.workspace_id == issue.workspace_id,
                        CustomFieldDefinition.project_id == issue.project_id,
                        CustomFieldDefinition.is_enabled.is_(True),
                        CustomFieldDefinition.field_kind == "editable",
                    )
                    .order_by(
                        CustomFieldDefinition.sort_order.asc(),
                        CustomFieldDefinition.name.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not defs:
            return []

        rows_by_field = {
            r.field_id: r
            for r in (
                await session.execute(
                    select(IssueCustomFieldValue).where(
                        IssueCustomFieldValue.issue_id == issue.id,
                        IssueCustomFieldValue.field_id.in_([d.id for d in defs]),
                    )
                )
            )
            .scalars()
            .all()
        }
        return [serialize_editable_value_item(d, rows_by_field.get(d.id)) for d in defs]

    @classmethod
    async def hydrate_custom_fields_map_for_issues(
        cls,
        session: AsyncSession,
        issue_ids: Sequence[uuid.UUID],
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Batch-fetch scrubbed editable custom field values keyed by slug for issues."""
        if not issue_ids:
            return {}
        out: dict[uuid.UUID, dict[str, Any]] = {iid: {} for iid in issue_ids}
        stmt = (
            select(
                IssueCustomFieldValue.issue_id,
                CustomFieldDefinition.slug,
                IssueCustomFieldValue.value_json,
            )
            .join(
                CustomFieldDefinition,
                CustomFieldDefinition.id == IssueCustomFieldValue.field_id,
            )
            .where(
                IssueCustomFieldValue.issue_id.in_(list(issue_ids)),
                CustomFieldDefinition.is_enabled.is_(True),
                CustomFieldDefinition.field_kind == "editable",
            )
            .order_by(
                CustomFieldDefinition.sort_order.asc(),
                CustomFieldDefinition.slug.asc(),
            )
        )
        for iid, slug, val_json in (await session.execute(stmt)).all():
            out.setdefault(iid, {})[slug] = scrub_editable_field_value(val_json)
        return out
