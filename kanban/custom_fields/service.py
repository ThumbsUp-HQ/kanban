# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Business logic and service operations for custom field definitions (KB-P5-11, KAN-577)."""

from __future__ import annotations

import base64
import binascii
import uuid
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from sqlalchemy import select, text

from database.models.custom_field import CustomFieldDefinition
from kanban.api.problems import ProblemException, not_found
from kanban.api.v1.schemas.custom_fields import (
    CustomFieldCreateRequest,
    CustomFieldResponse,
    CustomFieldUpdateRequest,
)
from kanban.content.unicode_guard import ContentNormalizeError
from kanban.custom_fields.approvals import required_approver_tier
from kanban.custom_fields.manifest import (
    compute_field_manifest_sha256,
    validate_egress_allowlist,
)
from kanban.custom_fields.output_formats import (
    EDITABLE_FORMAT_TYPES,
    OUTPUT_FORMAT_TYPES,
    check_no_surrogates,
    parse_editable_format_metadata,
    parse_output_format_metadata,
    scrub_editable_field_value,
    validate_editable_field_value,
)
from kanban.security.permissions import Capability, require_capability
from kanban.security.push_protection import enforce_secret_push_protection
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.projects import get_project_or_404
from kanban.standalone.export_service import get_standalone_status

if TYPE_CHECKING:
    from fastapi import Request
    from sqlalchemy.ext.asyncio import AsyncSession

    from database.models.projects import Project
    from kanban.api.deps import PrincipalContext

AAL2_MIN_LEVEL: Final[int] = 2
SHA256_BYTE_LEN: Final[int] = 32
_WASM_MAGIC_HEADER: Final[bytes] = b"\x00asm\x01\x00\x00\x00"


def is_tier_b_available(
    request: Request | None = None,
    *,
    override: bool | None = None,
) -> bool:
    """Return True if Tier B nsjail sandbox is available in the current environment."""
    if override is not None:
        return override
    if request is not None:
        if hasattr(request.app.state, "tier_b_sandbox_available"):
            return bool(request.app.state.tier_b_sandbox_available)
        settings = getattr(request.app.state, "settings", None)
        status_data = get_standalone_status(settings=settings)
        return bool(status_data.get("tier_b_sandbox_available", True))
    status_data = get_standalone_status()
    return bool(status_data.get("tier_b_sandbox_available", True))


def assert_tier_available(
    tier: str | None,
    *,
    request: Request | None = None,
    tier_b_sandbox_available: bool | None = None,
) -> None:
    """Validate that requested execution tier is supported in the current environment."""
    if tier == "nsjail" and not is_tier_b_available(
        request=request, override=tier_b_sandbox_available
    ):
        raise ProblemException(
            status=422,
            code="SANDBOX_UNAVAILABLE_IN_STANDALONE",
            title="Sandbox Unavailable In Standalone",
            detail=(
                "Isolated nsjail sandbox execution is unavailable in standalone mode. "
                "Use scalar, formula, or wasm execution tiers instead, "
                "or promote to multi-container compose."
            ),
        )


def _parse_wasm_sha256(hex_str: str) -> bytes:
    try:
        raw = bytes.fromhex(hex_str)
    except ValueError as exc:
        msg = f"Invalid hex for wasm_module_sha256: {exc}"
        raise ProblemException(
            code="INVALID_WASM_SHA256",
            status=422,
            title="Invalid WASM SHA256",
            detail=msg,
        ) from exc
    if len(raw) != SHA256_BYTE_LEN:
        msg = "WASM SHA256 must be 32 bytes (64 hex characters)"
        raise ProblemException(
            code="INVALID_WASM_SHA256",
            status=422,
            title="Invalid WASM SHA256",
            detail=msg,
        )
    return raw


def _validate_editable_default(
    output_format: str,
    metadata: dict[str, Any],
    default_val: object,
    slug: str,
) -> Any:  # noqa: ANN401
    if default_val is None:
        return None
    try:
        parsed_meta = parse_editable_format_metadata(output_format, metadata)
        validated = validate_editable_field_value(output_format, parsed_meta, default_val)
    except ContentNormalizeError as exc:
        raise ProblemException(
            code="INVALID_UTF8_SURROGATE",
            status=422,
            title="Invalid UTF-8 Surrogate",
            detail="UTF-16 lone surrogate characters are forbidden",
            field="default_value",
        ) from exc
    except Exception as exc:
        raise ProblemException(
            code="CUSTOM_FIELD_VALUE_INVALID",
            status=422,
            title="Invalid Default Value",
            detail=f"Invalid default_value for '{slug}': {exc}",
            field="default_value",
        ) from exc

    if output_format in ("text", "url") and isinstance(validated, str) and validated:
        enforce_secret_push_protection(validated, field="default_value")
    return validated


def _check_surrogates_or_422(value: object, *, field: str) -> None:
    try:
        check_no_surrogates(value)
    except ContentNormalizeError as exc:
        raise ProblemException(
            code="INVALID_UTF8_SURROGATE",
            status=422,
            title="Invalid UTF-8 Surrogate",
            detail="UTF-16 lone surrogate characters are forbidden",
            field=field,
        ) from exc


def validate_script_source_safety(
    script_source: str,
    *,
    tier: str | None = "wasm",
    field: str = "script_source",
) -> None:
    r"""Enforce unconditional surrogate rejection and tier-aware secret push protection.

    Non-Wasm tiers (e.g. ``nsjail``, editable) are always scanned as raw text.
    Wasm tier only treats ``script_source`` as base64 Wasm binary when non-comment
    lines decode strictly as base64 starting with the 8-byte Wasm v1 magic header
    ``\x00asm\x01\x00\x00\x00``; comment lines and UTF-8-decodable sections of
    valid Wasm binaries are still scanned for embedded secrets.
    """
    _check_surrogates_or_422(script_source, field=field)
    if tier != "wasm":
        enforce_secret_push_protection(script_source, field=field)
        return

    comment_lines: list[str] = []
    code_lines: list[str] = []
    for line in script_source.splitlines():
        stripped = line.strip()
        if stripped.startswith(("//", "#")):
            comment_lines.append(line)
        else:
            code_lines.append(line)

    if comment_lines:
        enforce_secret_push_protection("\n".join(comment_lines), field=field)

    clean_code = "\n".join(code_lines).strip()
    if not clean_code:
        return

    raw_wasm: bytes | None = None
    try:
        decoded = base64.b64decode(clean_code, validate=True)
    except (binascii.Error, ValueError):
        decoded = b""
    if decoded.startswith(_WASM_MAGIC_HEADER):
        raw_wasm = decoded

    if raw_wasm is not None:
        decoded_text = raw_wasm.decode("utf-8", errors="replace")
        enforce_secret_push_protection(decoded_text, field=field)
        return

    enforce_secret_push_protection(script_source, field=field)


class CustomFieldDefinitionService:
    """Service encapsulating custom field definition lifecycle, RLS gates, and auditing."""

    @staticmethod
    async def is_admin(
        session: AsyncSession,
        caller: PrincipalContext,
        project_id: uuid.UUID,
    ) -> bool:
        """Return True if caller holds PROJECT_ADMIN, WORKSPACE_ADMIN, or SERVER_ADMIN."""
        del caller  # Session binds caller RLS/GUC context
        stmt = text(
            "SELECT app_principal_has_role(:project_id, "
            "ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])"
        )
        return bool((await session.execute(stmt, {"project_id": project_id})).scalar_one())

    @classmethod
    async def require_admin_and_aal2(
        cls,
        session: AsyncSession,
        caller: PrincipalContext,
        project: Project,
    ) -> None:
        """Enforce PROJECT_ADMIN / SERVER_ADMIN role and AAL2 session level."""
        is_adm = await cls.is_admin(session, caller, project.id)
        if not is_adm:
            raise ProblemException(
                code="INSUFFICIENT_CAPABILITY",
                status=403,
                title="Insufficient Capability",
                detail="Caller lacks required admin role to manage custom field definitions",
            )
        if caller.aal_level < AAL2_MIN_LEVEL:
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=403,
                title="AAL2 Authentication Required",
                detail="This operation requires multi-factor authentication (AAL2).",
            )

    @classmethod
    def serialize(
        cls,
        row: CustomFieldDefinition,
        *,
        is_admin: bool,
        approval_status: str | None = None,
        required_approver_tier_override: str | None = None,
    ) -> CustomFieldResponse:
        """Serialize custom field definition, redacting script_source for non-admins."""
        kind = cast("Literal['scripted', 'editable']", row.field_kind or "scripted")
        if kind == "editable":
            final_status: str | None = None
            final_tier: str | None = None
        else:
            req_tier = required_approver_tier(row.target_scope, row.credential_mode)
            default_status = "default_no_escalation" if req_tier is None else "UNAPPROVED"
            final_status = approval_status or default_status
            final_tier = required_approver_tier_override or req_tier

        wasm_hex = row.wasm_module_sha256.hex() if row.wasm_module_sha256 else None
        return CustomFieldResponse(
            id=row.id,
            workspace_id=row.workspace_id,
            project_id=row.project_id,
            slug=row.slug,
            name=row.name,
            field_kind=kind,
            tier=row.tier if (is_admin and kind == "scripted") else None,
            output_format=row.output_format,
            output_format_metadata=dict(row.output_format_metadata),
            script_source=row.script_source if (is_admin and kind == "scripted") else None,
            wasm_module_sha256=wasm_hex,
            script_version=row.script_version,
            target_scope=row.target_scope if (is_admin and kind == "scripted") else None,
            credential_mode=row.credential_mode if (is_admin and kind == "scripted") else None,
            egress_allowlist=list(row.egress_allowlist),
            manifest_sha256=row.manifest_sha256.hex()
            if (is_admin and kind == "scripted")
            else None,
            is_enabled=row.is_enabled,
            is_required=row.is_required,
            show_in_create_modal=row.show_in_create_modal,
            default_value=scrub_editable_field_value(row.default_value),
            sort_order=row.sort_order,
            approval_status=final_status,
            required_approver_tier=final_tier,
            created_by_id=row.created_by_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @classmethod
    async def list_definitions(
        cls,
        session: AsyncSession,
        caller: PrincipalContext,
        project_ref: str,
    ) -> list[CustomFieldResponse]:
        """List custom field definitions for project visible to caller."""
        project = await get_project_or_404(session, caller, project_ref)
        await require_capability(session, caller, project.id, Capability.VIEW)

        is_adm = await cls.is_admin(session, caller, project.id)
        stmt = (
            select(CustomFieldDefinition)
            .where(
                CustomFieldDefinition.workspace_id == caller.workspace_id,
                CustomFieldDefinition.project_id == project.id,
            )
            .order_by(
                CustomFieldDefinition.sort_order.asc(),
                CustomFieldDefinition.created_at.asc(),
            )
        )
        rows = (await session.execute(stmt)).scalars().all()
        return [cls.serialize(row, is_admin=is_adm) for row in rows]

    @staticmethod
    def _validate_create_by_kind(
        payload: CustomFieldCreateRequest,
        *,
        request: Request | None,
        tier_b_sandbox_available: bool | None,
    ) -> tuple[str | None, str | None, bytes | None, list[str], Any]:
        """Validate create payload invariants for scripted vs editable fields."""
        _check_surrogates_or_422(payload.name, field="name")
        _check_surrogates_or_422(payload.output_format_metadata, field="output_format_metadata")

        if payload.field_kind == "editable":
            if (
                payload.tier is not None
                or payload.script_source is not None
                or payload.wasm_module_sha256 is not None
                or payload.egress_allowlist
                or payload.target_scope != "PROJECT"
                or payload.credential_mode != "INVOKING_USER"
            ):
                raise ProblemException(
                    code="INVALID_EDITABLE_DEFINITION",
                    status=422,
                    title="Invalid Editable Field Definition",
                    detail=(
                        "Editable custom fields cannot specify tier, script_source, "
                        "wasm_module_sha256, egress_allowlist, or elevated execution scopes"
                    ),
                )
            if payload.output_format not in EDITABLE_FORMAT_TYPES:
                raise ProblemException(
                    code="OUTPUT_FORMAT_INVALID",
                    status=422,
                    title="Output Format Invalid",
                    detail=(
                        f"Invalid editable output_format '{payload.output_format}'; "
                        f"must be one of {EDITABLE_FORMAT_TYPES}"
                    ),
                )
            try:
                parse_editable_format_metadata(
                    payload.output_format, payload.output_format_metadata
                )
            except Exception as exc:
                raise ProblemException(
                    code="OUTPUT_FORMAT_INVALID",
                    status=422,
                    title="Output Format Invalid",
                    detail=str(exc),
                ) from exc
            validated_default = _validate_editable_default(
                payload.output_format,
                payload.output_format_metadata,
                payload.default_value,
                payload.slug,
            )
            return None, None, None, [], validated_default

        # Scripted field validation
        eff_tier = payload.tier or "wasm"
        assert_tier_available(
            eff_tier,
            request=request,
            tier_b_sandbox_available=tier_b_sandbox_available,
        )
        if not payload.script_source:
            raise ProblemException(
                code="SCRIPT_SOURCE_REQUIRED",
                status=422,
                title="Script Source Required",
                detail="script_source is required when field_kind is 'scripted'",
                field="script_source",
            )
        _check_surrogates_or_422(payload.script_source, field="script_source")
        if payload.output_format not in OUTPUT_FORMAT_TYPES:
            raise ProblemException(
                code="OUTPUT_FORMAT_INVALID",
                status=422,
                title="Output Format Invalid",
                detail=(
                    f"Invalid scripted output_format '{payload.output_format}'; "
                    f"must be one of {OUTPUT_FORMAT_TYPES}"
                ),
            )
        try:
            parse_output_format_metadata(payload.output_format, payload.output_format_metadata)
        except Exception as exc:
            raise ProblemException(
                code="OUTPUT_FORMAT_INVALID",
                status=422,
                title="Output Format Invalid",
                detail=str(exc),
            ) from exc

        try:
            cleaned_egress = validate_egress_allowlist(payload.egress_allowlist)
        except Exception as exc:
            raise ProblemException(
                code="EGRESS_ALLOWLIST_INVALID",
                status=422,
                title="Egress Allowlist Invalid",
                detail=str(exc),
            ) from exc

        wasm_bytes = (
            _parse_wasm_sha256(payload.wasm_module_sha256) if payload.wasm_module_sha256 else None
        )
        return eff_tier, payload.script_source, wasm_bytes, cleaned_egress, None

    @classmethod
    async def create_definition(  # noqa: PLR0913
        cls,
        session: AsyncSession,
        caller: PrincipalContext,
        project_ref: str,
        payload: CustomFieldCreateRequest,
        *,
        request: Request | None = None,
        tier_b_sandbox_available: bool | None = None,
    ) -> CustomFieldResponse:
        """Create a new custom field definition with validation and activity recording."""
        if payload.field_kind == "scripted":
            assert_tier_available(
                payload.tier or "wasm",
                request=request,
                tier_b_sandbox_available=tier_b_sandbox_available,
            )

        project = await get_project_or_404(session, caller, project_ref)
        await cls.require_admin_and_aal2(session, caller, project)

        _check_surrogates_or_422(payload.name, field="name")
        if payload.name:
            enforce_secret_push_protection(payload.name, field="name")
        if payload.script_source is not None:
            eff_create_tier = None if payload.field_kind == "editable" else (payload.tier or "wasm")
            validate_script_source_safety(
                payload.script_source,
                tier=eff_create_tier,
                field="script_source",
            )

        existing = (
            await session.execute(
                select(CustomFieldDefinition.id).where(
                    CustomFieldDefinition.project_id == project.id,
                    CustomFieldDefinition.slug == payload.slug,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            msg = f"A custom field with slug '{payload.slug}' already exists in this project"
            raise ProblemException(
                code="SLUG_ALREADY_EXISTS",
                status=409,
                title="Slug Already Exists",
                detail=msg,
            )

        eff_tier, eff_source, wasm_bytes, cleaned_egress, validated_default = (
            cls._validate_create_by_kind(
                payload,
                request=request,
                tier_b_sandbox_available=tier_b_sandbox_available,
            )
        )

        manifest_bytes = compute_field_manifest_sha256(
            script_source=eff_source,
            output_format=payload.output_format,
            output_format_metadata=payload.output_format_metadata,
            tier=eff_tier,
            target_scope=payload.target_scope,
            credential_mode=payload.credential_mode,
            egress_allowlist=cleaned_egress,
            wasm_module_sha256=wasm_bytes,
        )

        row = CustomFieldDefinition(
            workspace_id=project.workspace_id,
            project_id=project.id,
            slug=payload.slug,
            name=payload.name,
            field_kind=payload.field_kind,
            tier=eff_tier,
            output_format=payload.output_format,
            output_format_metadata=payload.output_format_metadata,
            script_source=eff_source,
            wasm_module_sha256=wasm_bytes,
            script_version=1,
            target_scope=payload.target_scope,
            credential_mode=payload.credential_mode,
            egress_allowlist=cleaned_egress,
            manifest_sha256=manifest_bytes,
            is_enabled=payload.is_enabled,
            is_required=payload.is_required if payload.field_kind == "editable" else False,
            show_in_create_modal=(
                payload.show_in_create_modal if payload.field_kind == "editable" else False
            ),
            default_value=validated_default,
            sort_order=payload.sort_order,
            created_by_id=caller.principal_id,
        )
        session.add(row)
        await session.flush()

        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            object_id=project.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.CUSTOM_FIELD_CREATED,
            payload={
                "field_id": str(row.id),
                "slug": row.slug,
                "name": row.name,
                "field_kind": row.field_kind,
                "output_format": row.output_format,
                "tier": row.tier,
                "script_version": row.script_version,
                "manifest_sha256": row.manifest_sha256.hex(),
            },
        )

        return cls.serialize(row, is_admin=True)

    @classmethod
    def _apply_patch(  # noqa: C901, PLR0912
        cls,
        row: CustomFieldDefinition,
        payload: CustomFieldUpdateRequest,
    ) -> bool:
        """Apply patch values to definition row, returning True if manifest must update."""
        if payload.name is not None:
            _check_surrogates_or_422(payload.name, field="name")
            row.name = payload.name

        if payload.is_enabled is not None:
            row.is_enabled = payload.is_enabled

        if payload.sort_order is not None:
            row.sort_order = payload.sort_order

        if row.field_kind == "editable":
            if (
                payload.tier is not None
                or payload.script_source is not None
                or payload.wasm_module_sha256 is not None
                or payload.egress_allowlist
                or (payload.target_scope is not None and payload.target_scope != "PROJECT")
                or (
                    payload.credential_mode is not None
                    and payload.credential_mode != "INVOKING_USER"
                )
            ):
                raise ProblemException(
                    code="INVALID_EDITABLE_DEFINITION",
                    status=422,
                    title="Invalid Editable Field Definition",
                    detail="Editable custom fields cannot set script or sandbox parameters",
                )
            if payload.is_required is not None:
                row.is_required = payload.is_required
            if payload.show_in_create_modal is not None:
                row.show_in_create_modal = payload.show_in_create_modal

        spec_changed = False
        spec_fields = (
            ("tier", payload.tier),
            ("output_format", payload.output_format),
            ("output_format_metadata", payload.output_format_metadata),
            ("script_source", payload.script_source),
            ("target_scope", payload.target_scope),
            ("credential_mode", payload.credential_mode),
        )
        for attr, val in spec_fields:
            if val is not None and val != getattr(row, attr):
                setattr(row, attr, val)
                spec_changed = True

        if "default_value" in payload.model_fields_set and row.field_kind == "editable":
            row.default_value = _validate_editable_default(
                row.output_format,
                row.output_format_metadata,
                payload.default_value,
                row.slug,
            )

        if payload.egress_allowlist is not None:
            try:
                new_egress = validate_egress_allowlist(payload.egress_allowlist)
            except Exception as exc:
                raise ProblemException(
                    code="EGRESS_ALLOWLIST_INVALID",
                    status=422,
                    title="Egress Allowlist Invalid",
                    detail=str(exc),
                ) from exc
            if new_egress != row.egress_allowlist:
                row.egress_allowlist = new_egress
                spec_changed = True

        if payload.wasm_module_sha256 is not None:
            new_wasm = _parse_wasm_sha256(payload.wasm_module_sha256)
            if new_wasm != row.wasm_module_sha256:
                row.wasm_module_sha256 = new_wasm
                spec_changed = True

        return spec_changed

    @staticmethod
    def _validate_update_format_metadata(
        row: CustomFieldDefinition,
        payload: CustomFieldUpdateRequest,
    ) -> None:
        if payload.output_format is None and payload.output_format_metadata is None:
            return
        fmt = payload.output_format if payload.output_format is not None else row.output_format
        meta = (
            payload.output_format_metadata
            if payload.output_format_metadata is not None
            else row.output_format_metadata
        )
        _check_surrogates_or_422(meta, field="output_format_metadata")
        try:
            if row.field_kind == "editable":
                parse_editable_format_metadata(fmt, meta)
            else:
                parse_output_format_metadata(fmt, meta)
        except Exception as exc:
            raise ProblemException(
                code="OUTPUT_FORMAT_INVALID",
                status=422,
                title="Output Format Invalid",
                detail=str(exc),
            ) from exc

    @classmethod
    async def update_definition(  # noqa: PLR0913
        cls,
        session: AsyncSession,
        caller: PrincipalContext,
        project_ref: str,
        field_id: str,
        payload: CustomFieldUpdateRequest,
        *,
        request: Request | None = None,
        tier_b_sandbox_available: bool | None = None,
    ) -> CustomFieldResponse:
        """Update an existing custom field definition."""
        if payload.tier is not None:
            assert_tier_available(
                payload.tier,
                request=request,
                tier_b_sandbox_available=tier_b_sandbox_available,
            )
        project = await get_project_or_404(session, caller, project_ref)
        await cls.require_admin_and_aal2(session, caller, project)

        if payload.name is not None:
            _check_surrogates_or_422(payload.name, field="name")
            if payload.name:
                enforce_secret_push_protection(payload.name, field="name")
        if payload.script_source is not None:
            _check_surrogates_or_422(payload.script_source, field="script_source")

        row = await cls._find_definition(session, caller.workspace_id, project.id, field_id)
        if row is None:
            not_found()

        if payload.script_source:
            eff_update_tier = (
                None
                if row.field_kind == "editable"
                else (payload.tier if payload.tier is not None else row.tier)
            )
            validate_script_source_safety(
                payload.script_source,
                tier=eff_update_tier,
                field="script_source",
            )

        cls._validate_update_format_metadata(row, payload)

        spec_changed = cls._apply_patch(row, payload)
        if spec_changed:
            row.script_version += 1
            row.manifest_sha256 = compute_field_manifest_sha256(
                script_source=row.script_source,
                output_format=row.output_format,
                output_format_metadata=row.output_format_metadata,
                tier=row.tier,
                target_scope=row.target_scope,
                credential_mode=row.credential_mode,
                egress_allowlist=row.egress_allowlist,
                wasm_module_sha256=row.wasm_module_sha256,
            )

        await session.flush()

        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            object_id=project.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.CUSTOM_FIELD_UPDATED,
            payload={
                "field_id": str(row.id),
                "slug": row.slug,
                "field_kind": row.field_kind,
                "script_version": row.script_version,
                "manifest_sha256": row.manifest_sha256.hex(),
            },
        )

        return cls.serialize(row, is_admin=True)

    @classmethod
    async def delete_definition(
        cls,
        session: AsyncSession,
        caller: PrincipalContext,
        project_ref: str,
        field_id: str,
    ) -> None:
        """Delete an existing custom field definition."""
        project = await get_project_or_404(session, caller, project_ref)
        await cls.require_admin_and_aal2(session, caller, project)

        row = await cls._find_definition(session, caller.workspace_id, project.id, field_id)
        if row is None:
            not_found()

        deleted_id = str(row.id)
        deleted_slug = row.slug

        await session.delete(row)
        await session.flush()

        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            object_id=project.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.CUSTOM_FIELD_DELETED,
            payload={
                "field_id": deleted_id,
                "slug": deleted_slug,
            },
        )

    @staticmethod
    async def _find_definition(
        session: AsyncSession,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        field_ref: str,
    ) -> CustomFieldDefinition | None:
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
