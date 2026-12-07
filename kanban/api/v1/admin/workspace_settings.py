# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""REST API router for Workspace Settings administration (KB-P4-09a, S11.4, S4.1, S10.2)."""

from __future__ import annotations

import logging
import re
import uuid  # noqa: TC003
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.spine import Workspace
from database.models.workspace_settings import WorkspaceSettings
from kanban.api.deps import PrincipalContext, get_rls_session
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.features import WorkspaceFeatures, WorkspaceFeaturesPatch
from kanban.auth.mfa.policy import require_admin_aal2
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.entity_icons import build_entity_icon_url, resolve_icon_fields
from kanban.services.features import (
    DEFAULT_WORKSPACE_FEATURES_DICT,
    apply_workspace_features_patch,
    parse_workspace_features,
    workspace_features_to_json,
)

logger = logging.getLogger(__name__)

_AAL2_MIN_LEVEL: Final[int] = 2
_AAL2_FRESHNESS_MAX_AGE_SECONDS: Final[int] = 900
_MAX_WORKSPACE_NAME_LEN: Final[int] = 200


class WorkspaceSettingsResponse(BaseModel):
    """Schema representing current workspace settings."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    workspace_id: uuid.UUID
    name: str = "Workspace"
    slug: str = "default"
    display_name: str = Field(
        deprecated=True,
        description="Deprecated alias for name; mirrors authoritative workspaces.name.",
    )
    default_project_visibility: Literal["private", "workspace"]
    session_idle_timeout_min: int
    session_absolute_timeout_min: int
    trash_retention_days: int
    mcp_key_max_ttl_days: int
    air_gap_mode: bool
    default_skip_loaded_sequence_numbers: bool = False
    issue_export_enabled: bool = True
    issue_import_enabled: bool = True
    issue_export_allowed_roles: list[str] = Field(
        default_factory=lambda: ["workspace_admin", "project_admin", "member"]
    )
    report_export_enabled: bool = True
    report_export_allowed_roles: list[str] = Field(default_factory=lambda: ["ADMIN", "MEMBER"])
    features: WorkspaceFeatures = Field(default_factory=WorkspaceFeatures)
    icon_type: Literal["letters", "emoji", "image"] = "letters"
    icon_emoji: str | None = None
    icon_url: str | None = None
    updated_at: datetime


class WorkspaceSettingsUpdate(BaseModel):
    """Schema for updating workspace settings fields."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    slug: str | None = Field(default=None, min_length=2, max_length=63)
    display_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        deprecated=True,
        description="Deprecated alias for name; writes to authoritative workspaces.name.",
    )
    icon_type: Literal["letters", "emoji"] | None = None
    icon_emoji: str | None = None
    default_project_visibility: Literal["private", "workspace"] | None = None
    session_idle_timeout_min: int | None = Field(default=None, ge=5, le=720)
    session_absolute_timeout_min: int | None = Field(default=None, ge=60, le=10080)
    trash_retention_days: int | None = Field(default=None, ge=7, le=365)
    mcp_key_max_ttl_days: int | None = Field(default=None, ge=1, le=365)
    air_gap_mode: bool | None = None
    default_skip_loaded_sequence_numbers: bool | None = None
    issue_export_enabled: bool | None = None
    issue_import_enabled: bool | None = None
    issue_export_allowed_roles: list[str] | None = None
    report_export_enabled: bool | None = None
    report_export_allowed_roles: list[str] | None = None
    features: WorkspaceFeaturesPatch | None = None


def resolve_effective_workspace_name(body: WorkspaceSettingsUpdate) -> str | None:
    """Resolve canonical workspace name preferring ``name`` over deprecated ``display_name``."""
    if body.name is not None:
        return body.name
    raw_alias = body.__dict__.get("display_name")
    return raw_alias if isinstance(raw_alias, str) else None


async def require_workspace_or_server_admin(
    caller: Annotated[PrincipalContext, Depends(require_admin_aal2)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> PrincipalContext:
    """Verify caller possesses SERVER_ADMIN or WORKSPACE_ADMIN role."""
    stmt = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])")
    is_admin = bool((await session.execute(stmt)).scalar_one())
    if not is_admin:
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail="Operation requires SERVER_ADMIN or WORKSPACE_ADMIN role.",
        )
    return caller


router = APIRouter(
    prefix="/admin/workspace-settings",
    tags=["admin-workspace-settings"],
    dependencies=[Depends(require_admin_aal2), Depends(require_workspace_or_server_admin)],
)

Caller = Annotated[PrincipalContext, Depends(require_workspace_or_server_admin)]
Session = Annotated[AsyncSession, Depends(get_rls_session)]


async def _get_or_create_settings(
    session: AsyncSession,
    workspace_id: uuid.UUID,
) -> WorkspaceSettings:
    """Retrieve existing WorkspaceSettings row or create default for the workspace."""
    stmt = (
        select(WorkspaceSettings)
        .where(WorkspaceSettings.workspace_id == workspace_id)
        .with_for_update()
    )
    result = await session.execute(stmt)
    settings = result.scalar_one_or_none()
    if settings is not None:
        return settings

    # Fetch workspace metadata
    ws_stmt = select(Workspace).where(Workspace.id == workspace_id)
    ws = (await session.execute(ws_stmt)).scalar_one_or_none()
    trash_days = ws.trash_retention_days if ws and ws.trash_retention_days else 30

    settings = WorkspaceSettings(
        workspace_id=workspace_id,
        default_project_visibility="private",
        session_idle_timeout_min=60,
        session_absolute_timeout_min=720,
        trash_retention_days=trash_days,
        mcp_key_max_ttl_days=90,
        air_gap_mode=False,
        default_skip_loaded_sequence_numbers=False,
        issue_export_enabled=True,
        issue_import_enabled=True,
        issue_export_allowed_roles=["workspace_admin", "project_admin", "member"],
        report_export_enabled=True,
        report_export_allowed_roles=["ADMIN", "MEMBER"],
        features_json=dict(DEFAULT_WORKSPACE_FEATURES_DICT),
    )
    session.add(settings)
    await session.flush()
    await session.refresh(settings)
    return settings


def build_workspace_settings_response(
    settings: WorkspaceSettings,
    ws: Workspace | None,
) -> WorkspaceSettingsResponse:
    """Assemble ``WorkspaceSettingsResponse`` including workspace icon metadata."""
    icon_type = ws.icon_type if ws is not None else "letters"
    icon_emoji = ws.icon_emoji if ws is not None else None
    icon_url = (
        build_entity_icon_url("workspaces", ws.id, ws.icon_type, ws.icon_sha256)
        if ws is not None
        else None
    )
    resolved_name = ws.name if ws is not None else "Workspace"
    return WorkspaceSettingsResponse(
        workspace_id=settings.workspace_id,
        name=resolved_name,
        slug=ws.slug if ws else "default",
        display_name=resolved_name,
        default_project_visibility=settings.default_project_visibility,  # type: ignore[arg-type]
        session_idle_timeout_min=settings.session_idle_timeout_min,
        session_absolute_timeout_min=settings.session_absolute_timeout_min,
        trash_retention_days=settings.trash_retention_days,
        mcp_key_max_ttl_days=settings.mcp_key_max_ttl_days,
        air_gap_mode=settings.air_gap_mode,
        default_skip_loaded_sequence_numbers=settings.default_skip_loaded_sequence_numbers,
        issue_export_enabled=settings.issue_export_enabled,
        issue_import_enabled=settings.issue_import_enabled,
        issue_export_allowed_roles=list(
            settings.issue_export_allowed_roles or ["workspace_admin", "project_admin", "member"]
        ),
        report_export_enabled=settings.report_export_enabled,
        report_export_allowed_roles=list(
            settings.report_export_allowed_roles or ["ADMIN", "MEMBER"]
        ),
        features=parse_workspace_features(getattr(settings, "features_json", None)),
        icon_type=icon_type,  # type: ignore[arg-type]
        icon_emoji=icon_emoji,
        icon_url=icon_url,
        updated_at=settings.updated_at,
    )


@router.get(
    "",
    response_model=WorkspaceSettingsResponse,
    summary="Get workspace settings",
)
async def get_workspace_settings(
    caller: Caller,
    session: Session,
) -> WorkspaceSettingsResponse:
    """Retrieve security defaults, timeouts, and air-gap mode for active workspace."""
    settings = await _get_or_create_settings(session, caller.workspace_id)
    ws_stmt = select(Workspace).where(Workspace.id == caller.workspace_id)
    ws = (await session.execute(ws_stmt)).scalar_one_or_none()
    return build_workspace_settings_response(settings, ws)


@router.patch(
    "",
    response_model=WorkspaceSettingsResponse,
    summary="Update workspace settings",
)
async def update_workspace_settings(  # noqa: C901, PLR0912, PLR0915
    body: WorkspaceSettingsUpdate,
    caller: Caller,
    session: Session,
) -> WorkspaceSettingsResponse:
    """Update workspace settings, enforce timeout invariants, and record audit activity."""
    settings = await _get_or_create_settings(session, caller.workspace_id)
    ws_stmt = select(Workspace).where(Workspace.id == caller.workspace_id)
    ws = (await session.execute(ws_stmt)).scalar_one_or_none()

    # Validate relative timeout constraint
    eff_idle = (
        body.session_idle_timeout_min
        if body.session_idle_timeout_min is not None
        else settings.session_idle_timeout_min
    )
    eff_abs = (
        body.session_absolute_timeout_min
        if body.session_absolute_timeout_min is not None
        else settings.session_absolute_timeout_min
    )
    if eff_abs < eff_idle:
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=422,
            title="Validation Failed",
            detail="session_absolute_timeout_min must be >= session_idle_timeout_min.",
        )

    # Check AAL2 enforcement when toggling air_gap_mode
    air_gap_toggled = body.air_gap_mode is not None and body.air_gap_mode != settings.air_gap_mode
    if air_gap_toggled and caller.aal_level < _AAL2_MIN_LEVEL:
        raise ProblemException(
            code="AAL2_REQUIRED",
            status=403,
            title="AAL2 Required",
            detail="Toggling air_gap_mode requires AAL2 authentication.",
        )

    # Check fresh AAL2 (<= 900s) when updating trash_retention_days
    retention_changed = (
        body.trash_retention_days is not None
        and body.trash_retention_days != settings.trash_retention_days
    )
    if retention_changed:
        if (
            "session" not in caller.token_scopes
            or caller.is_mcp_credential
            or caller.credential_boundary is not None
        ):
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=403,
                title="Interactive AAL2 Session Required",
                detail=(
                    "Updating trash_retention_days requires an interactive fresh AAL2 session."
                ),
            )
        if caller.aal_level < _AAL2_MIN_LEVEL:
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=403,
                title="AAL2 Required",
                detail="Updating trash_retention_days requires AAL2 authentication.",
            )
        verified_at = caller.aal2_verified_at
        if verified_at is None:
            raise ProblemException(
                code="AAL2_STALE",
                status=403,
                title="AAL2 Session Stale",
                detail=(
                    "AAL2 verification timestamp is missing or stale. "
                    "Your 15-minute Admin 2FA security window "
                    "(Authenticator Assurance Level 2) requires re-verification "
                    "with your Passkey or Authenticator app (TOTP) to continue."
                ),
            )
        now_utc = datetime.now(UTC)
        if verified_at.tzinfo is None:
            verified_at = verified_at.replace(tzinfo=UTC)
        age_sec = (now_utc - verified_at).total_seconds()
        if age_sec > _AAL2_FRESHNESS_MAX_AGE_SECONDS:
            stale_msg = (
                f"AAL2 verification is stale ({int(age_sec)}s > "
                f"{_AAL2_FRESHNESS_MAX_AGE_SECONDS}s). "
                "Your 15-minute Admin 2FA security window "
                "(Authenticator Assurance Level 2) has expired; please re-verify "
                "with your Passkey or Authenticator app (TOTP) to continue."
            )
            raise ProblemException(
                code="AAL2_STALE",
                status=403,
                title="AAL2 Session Stale",
                detail=stale_msg,
            )

    before: dict[str, Any] = {
        "name": ws.name if ws is not None else "Workspace",
        "slug": ws.slug if ws else "default",
        "icon_type": ws.icon_type if ws else "letters",
        "icon_emoji": ws.icon_emoji if ws else None,
        "default_project_visibility": settings.default_project_visibility,
        "session_idle_timeout_min": settings.session_idle_timeout_min,
        "session_absolute_timeout_min": settings.session_absolute_timeout_min,
        "trash_retention_days": settings.trash_retention_days,
        "mcp_key_max_ttl_days": settings.mcp_key_max_ttl_days,
        "air_gap_mode": settings.air_gap_mode,
        "default_skip_loaded_sequence_numbers": settings.default_skip_loaded_sequence_numbers,
        "issue_export_enabled": settings.issue_export_enabled,
        "issue_import_enabled": settings.issue_import_enabled,
        "issue_export_allowed_roles": list(
            settings.issue_export_allowed_roles or ["workspace_admin", "project_admin", "member"]
        ),
        "report_export_enabled": settings.report_export_enabled,
        "report_export_allowed_roles": settings.report_export_allowed_roles,
        "features": workspace_features_to_json(parse_workspace_features(settings.features_json)),
    }

    diff: dict[str, Any] = {}
    icon_changed = False

    if ws is not None:
        new_icon_type, new_icon_emoji, icon_changed = resolve_icon_fields(
            body.icon_type,
            body.icon_emoji,
            current_icon_type=ws.icon_type,
            current_icon_emoji=ws.icon_emoji,
            fields_set=body.model_fields_set,
        )
        if icon_changed:
            ws.icon_type = new_icon_type
            ws.icon_emoji = new_icon_emoji
            ws.icon_storage_key = None
            ws.icon_content_type = None
            ws.icon_sha256 = None
            diff["icon_type"] = new_icon_type
            diff["icon_emoji"] = new_icon_emoji

    effective_name = resolve_effective_workspace_name(body)
    if effective_name is not None and ws is not None:
        cleaned_name = effective_name.strip()
        if not (1 <= len(cleaned_name) <= _MAX_WORKSPACE_NAME_LEN):
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Validation Failed",
                detail=f"name must be between 1 and {_MAX_WORKSPACE_NAME_LEN} characters.",
            )
        if cleaned_name != ws.name:
            diff["name"] = cleaned_name
            ws.name = cleaned_name

    if body.slug is not None and ws is not None:
        cleaned_slug = body.slug.strip().lower()
        if not re.match(r"^[a-z0-9][a-z0-9-]{1,62}$", cleaned_slug):
            raise ProblemException(
                code="VALIDATION_FAILED",
                status=422,
                title="Validation Failed",
                detail="slug must match ^[a-z0-9][a-z0-9-]{1,62}$",
            )
        if cleaned_slug != ws.slug:
            existing_ws_id = (
                await session.execute(
                    text("SELECT resolve_workspace_by_slug_or_id(:ident)"),
                    {"ident": cleaned_slug},
                )
            ).scalar_one_or_none()
            if existing_ws_id is not None and str(existing_ws_id) != str(caller.workspace_id):
                raise ProblemException(
                    code="WORKSPACE_SLUG_CONFLICT",
                    status=409,
                    title="Workspace Slug Conflict",
                    detail=f"Workspace slug '{cleaned_slug}' is already taken.",
                )
            diff["slug"] = cleaned_slug
            ws.slug = cleaned_slug

    if (
        body.default_project_visibility is not None
        and body.default_project_visibility != settings.default_project_visibility
    ):
        diff["default_project_visibility"] = body.default_project_visibility
        settings.default_project_visibility = body.default_project_visibility

    if (
        body.session_idle_timeout_min is not None
        and body.session_idle_timeout_min != settings.session_idle_timeout_min
    ):
        diff["session_idle_timeout_min"] = body.session_idle_timeout_min
        settings.session_idle_timeout_min = body.session_idle_timeout_min

    if (
        body.session_absolute_timeout_min is not None
        and body.session_absolute_timeout_min != settings.session_absolute_timeout_min
    ):
        diff["session_absolute_timeout_min"] = body.session_absolute_timeout_min
        settings.session_absolute_timeout_min = body.session_absolute_timeout_min

    if (
        body.trash_retention_days is not None
        and body.trash_retention_days != settings.trash_retention_days
    ):
        diff["trash_retention_days"] = body.trash_retention_days
        settings.trash_retention_days = body.trash_retention_days
        # Synchronize with workspaces.trash_retention_days
        if ws is not None:
            ws.trash_retention_days = body.trash_retention_days

    if (
        body.mcp_key_max_ttl_days is not None
        and body.mcp_key_max_ttl_days != settings.mcp_key_max_ttl_days
    ):
        diff["mcp_key_max_ttl_days"] = body.mcp_key_max_ttl_days
        settings.mcp_key_max_ttl_days = body.mcp_key_max_ttl_days

    old_air_gap = settings.air_gap_mode
    if air_gap_toggled:
        diff["air_gap_mode"] = body.air_gap_mode
        settings.air_gap_mode = bool(body.air_gap_mode)

    skip_seq = body.default_skip_loaded_sequence_numbers
    if skip_seq is not None and skip_seq != settings.default_skip_loaded_sequence_numbers:
        diff["default_skip_loaded_sequence_numbers"] = skip_seq
        settings.default_skip_loaded_sequence_numbers = skip_seq

    if (
        body.issue_export_enabled is not None
        and body.issue_export_enabled != settings.issue_export_enabled
    ):
        diff["issue_export_enabled"] = body.issue_export_enabled
        settings.issue_export_enabled = body.issue_export_enabled

    if (
        body.issue_import_enabled is not None
        and body.issue_import_enabled != settings.issue_import_enabled
    ):
        diff["issue_import_enabled"] = body.issue_import_enabled
        settings.issue_import_enabled = body.issue_import_enabled

    if (
        body.issue_export_allowed_roles is not None
        and body.issue_export_allowed_roles != settings.issue_export_allowed_roles
    ):
        diff["issue_export_allowed_roles"] = body.issue_export_allowed_roles
        settings.issue_export_allowed_roles = body.issue_export_allowed_roles

    if (
        body.report_export_enabled is not None
        and body.report_export_enabled != settings.report_export_enabled
    ):
        diff["report_export_enabled"] = body.report_export_enabled
        settings.report_export_enabled = body.report_export_enabled

    if (
        body.report_export_allowed_roles is not None
        and body.report_export_allowed_roles != settings.report_export_allowed_roles
    ):
        diff["report_export_allowed_roles"] = body.report_export_allowed_roles
        settings.report_export_allowed_roles = body.report_export_allowed_roles

    if body.features is not None:
        current_features = workspace_features_to_json(
            parse_workspace_features(settings.features_json)
        )
        next_features = apply_workspace_features_patch(current_features, body.features)
        if next_features != current_features:
            diff["features"] = {
                k: next_features[k]
                for k in next_features
                if next_features[k] != current_features.get(k)
            }
            settings.features_json = next_features

    if diff:
        await session.flush()
        await session.refresh(settings)

        after: dict[str, Any] = {
            "name": ws.name if ws is not None else "Workspace",
            "slug": ws.slug if ws else "default",
            "icon_type": ws.icon_type if ws else "letters",
            "icon_emoji": ws.icon_emoji if ws else None,
            "default_project_visibility": settings.default_project_visibility,
            "session_idle_timeout_min": settings.session_idle_timeout_min,
            "session_absolute_timeout_min": settings.session_absolute_timeout_min,
            "trash_retention_days": settings.trash_retention_days,
            "mcp_key_max_ttl_days": settings.mcp_key_max_ttl_days,
            "air_gap_mode": settings.air_gap_mode,
            "default_skip_loaded_sequence_numbers": settings.default_skip_loaded_sequence_numbers,
            "issue_export_enabled": settings.issue_export_enabled,
            "issue_import_enabled": settings.issue_import_enabled,
            "issue_export_allowed_roles": list(
                settings.issue_export_allowed_roles
                or ["workspace_admin", "project_admin", "member"]
            ),
            "report_export_enabled": settings.report_export_enabled,
            "report_export_allowed_roles": settings.report_export_allowed_roles,
            "features": workspace_features_to_json(
                parse_workspace_features(settings.features_json)
            ),
        }

        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.WORKSPACE_SETTINGS_CHANGED,
            payload={"diff": diff, "before": before, "after": after},
        )

        if icon_changed and ws is not None:
            icon_event = (
                ActivityEventType.WORKSPACE_ICON_REMOVED
                if ws.icon_type == "letters"
                else ActivityEventType.WORKSPACE_ICON_UPDATED
            )
            await record_activity(
                session,
                workspace_id=caller.workspace_id,
                actor_principal_id=caller.principal_id,
                event_type=icon_event,
                payload={"icon_type": ws.icon_type, "icon_emoji": ws.icon_emoji},
            )

        if air_gap_toggled:
            await record_activity(
                session,
                workspace_id=caller.workspace_id,
                actor_principal_id=caller.principal_id,
                event_type=ActivityEventType.AIR_GAP_MODE_CHANGED,
                payload={"air_gap_mode": settings.air_gap_mode, "previous": old_air_gap},
            )

        if (
            body.trash_retention_days is not None
            and body.trash_retention_days < before["trash_retention_days"]
        ):
            logger.warning(
                "Trash retention shortened for workspace %s: %d -> %d days",
                caller.workspace_id,
                before["trash_retention_days"],
                body.trash_retention_days,
            )
            await record_activity(
                session,
                workspace_id=caller.workspace_id,
                actor_principal_id=caller.principal_id,
                event_type=ActivityEventType.TRASH_RETENTION_SHORTENED_WARN,
                payload={
                    "previous_retention_days": before["trash_retention_days"],
                    "new_retention_days": body.trash_retention_days,
                    "warning": (
                        "Shortening trash retention accelerates permanent deletion "
                        "of soft-trashed items."
                    ),
                },
            )

    await session.commit()

    return build_workspace_settings_response(settings, ws)
