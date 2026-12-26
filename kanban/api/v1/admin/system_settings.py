# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""REST API router for System Settings administration (KAN-316, KAN-863)."""

from __future__ import annotations

import json
import logging
import secrets
import uuid  # noqa: TC003  # Pydantic runtime schema inspection
from datetime import datetime  # noqa: TC003  # Pydantic runtime schema inspection
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kanban.api.deps import PrincipalContext, get_rls_session
from kanban.api.problems import ProblemException
from kanban.api.v1.admin.auth_cards import require_server_admin
from kanban.auth.mfa.policy import require_admin_aal2
from kanban.auth.origin_policy import (
    OriginPolicySnapshot,
    build_derived_origins_list,
    canonicalize_extra_origins_list,
    inspect_request_origin_telemetry,
    load_origin_policy_snapshot,
    update_origin_policy_cache,
)
from kanban.ops.fake_env_decoy import generate_fake_env_payload
from kanban.services.activity import ActivityEventType, record_activity
from kanban.settings import Settings, get_settings

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/system-settings",
    tags=["admin-system-settings"],
    dependencies=[Depends(require_admin_aal2), Depends(require_server_admin)],
)

Session = Annotated[AsyncSession, Depends(get_rls_session)]


class DerivedOriginEntry(BaseModel):
    """Derived WebAuthn rpId and activation state for a configured origin."""

    model_config = ConfigDict(extra="forbid")

    origin: str
    rp_id: str
    source: Literal["primary", "env", "admin"]
    active: bool


class OriginRequestTelemetry(BaseModel):
    """Live diagnostic telemetry comparing current HTTP request to active origin policy."""

    model_config = ConfigDict(extra="forbid")

    detected_origin: str
    derived_rp_id: str
    whitelist_match: bool
    rejection_reason: str | None = None


class SystemSettingsResponse(BaseModel):
    """System-level operational, governance, and WebAuthn origin policy settings."""

    model_config = ConfigDict(extra="forbid")

    enable_issue_export: bool = True
    enable_issue_import: bool = True
    deployment_mode: str = "production"
    air_gap_mode: bool = False
    webauthn_multi_origin_policy: Literal["allow", "deny"] = "deny"
    extra_public_origins: list[str] = Field(default_factory=list)
    env_extra_origins: list[str] = Field(default_factory=list)
    active_extra_origins: list[str] = Field(default_factory=list)
    primary_origin: str = ""
    primary_rp_id: str = ""
    derived_origins: list[DerivedOriginEntry] = Field(default_factory=list)
    request_telemetry: OriginRequestTelemetry
    fake_env_decoy_enabled: bool = False
    persisted: bool = False
    updated_at: datetime | None = None
    updated_by_principal_id: uuid.UUID | None = None


class SystemSettingsUpdate(BaseModel):
    """Payload for updating system-level governance and multi-origin settings."""

    model_config = ConfigDict(extra="forbid")

    enable_issue_export: bool | None = None
    enable_issue_import: bool | None = None
    webauthn_multi_origin_policy: Literal["allow", "deny"] | None = None
    extra_public_origins: list[str] | None = None
    fake_env_decoy_enabled: bool | None = None


def _resolve_settings(request: Request) -> Settings:
    """Resolve Settings from app.state if injected, else process singleton."""
    app_settings: Settings | None = getattr(getattr(request, "app", None), "state", None)
    cfg = getattr(app_settings, "settings", None)
    if isinstance(cfg, Settings):
        return cfg
    return get_settings()


def _build_response(
    request: Request,
    settings: Settings,
    snapshot: OriginPolicySnapshot,
) -> SystemSettingsResponse:
    """Assemble SystemSettingsResponse from Settings + live OriginPolicySnapshot."""
    telemetry = inspect_request_origin_telemetry(request, settings, snapshot)
    derived = build_derived_origins_list(snapshot, settings)
    return SystemSettingsResponse(
        enable_issue_export=snapshot.enable_issue_export,
        enable_issue_import=snapshot.enable_issue_import,
        deployment_mode=settings.deployment_mode,
        air_gap_mode=settings.air_gap_mode,
        webauthn_multi_origin_policy=snapshot.policy,
        extra_public_origins=list(snapshot.db_extra_origins),
        env_extra_origins=list(snapshot.env_extra_origins),
        active_extra_origins=list(snapshot.active_extra_origins),
        primary_origin=snapshot.primary_origin,
        primary_rp_id=snapshot.primary_rp_id,
        derived_origins=[
            DerivedOriginEntry(
                origin=item.origin,
                rp_id=item.rp_id,
                source=item.source,
                active=item.active,
            )
            for item in derived
        ],
        request_telemetry=OriginRequestTelemetry(
            detected_origin=telemetry.detected_origin,
            derived_rp_id=telemetry.derived_rp_id,
            whitelist_match=telemetry.whitelist_match,
            rejection_reason=telemetry.rejection_reason,
        ),
        fake_env_decoy_enabled=snapshot.fake_env_decoy_enabled,
        persisted=snapshot.persisted,
        updated_at=snapshot.updated_at,
        updated_by_principal_id=snapshot.updated_by_principal_id,
    )


def _assert_interactive_server_admin_session(
    caller: PrincipalContext,
    body: SystemSettingsUpdate,
) -> None:
    """Reject non-interactive MCP/API keys or headless tokens from mutating origin policy."""
    if (
        caller.is_mcp_credential
        or caller.credential_boundary is not None
        or caller.is_agent_or_mcp_caller
        or caller.token_kind in ("oauth", "workload", "mcp")
        or "session" not in caller.token_scopes
    ):
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Interactive Browser Session Required",
            detail=(
                "System security settings can only be modified from an interactive "
                "administrator browser session."
            ),
        )
    mutates_origin_policy = (
        body.webauthn_multi_origin_policy is not None or body.extra_public_origins is not None
    )
    if mutates_origin_policy and caller.session_id is None:
        raise ProblemException(
            code="FORBIDDEN",
            status=403,
            title="Interactive Browser Session Required",
            detail=(
                "WebAuthn origin policy modifications require an active interactive "
                "browser session."
            ),
        )


@router.get(
    "",
    response_model=SystemSettingsResponse,
    summary="Get system settings and WebAuthn origin policy (Server Admin + AAL2)",
)
async def get_system_settings(
    request: Request,
    session: Session,
    _caller: Annotated[PrincipalContext, Depends(require_server_admin)],
) -> SystemSettingsResponse:
    """Retrieve system-level governance flags and WebAuthn multi-origin security policy."""
    settings = _resolve_settings(request)
    snapshot = await load_origin_policy_snapshot(session, settings, force_refresh=True)
    return _build_response(request, settings, snapshot)


@router.patch(
    "",
    response_model=SystemSettingsResponse,
    summary="Update system settings and WebAuthn origin policy (Server Admin + AAL2)",
)
async def update_system_settings(
    body: SystemSettingsUpdate,
    request: Request,
    session: Session,
    caller: Annotated[PrincipalContext, Depends(require_server_admin)],
) -> SystemSettingsResponse:
    """Update system-level governance flags and WebAuthn multi-origin allowlist."""
    _assert_interactive_server_admin_session(caller, body)
    settings = _resolve_settings(request)
    current = await load_origin_policy_snapshot(session, settings, force_refresh=True)

    next_export = (
        body.enable_issue_export
        if body.enable_issue_export is not None
        else current.enable_issue_export
    )
    next_import = (
        body.enable_issue_import
        if body.enable_issue_import is not None
        else current.enable_issue_import
    )
    next_policy = (
        body.webauthn_multi_origin_policy
        if body.webauthn_multi_origin_policy is not None
        else current.policy
    )
    next_decoy_enabled = (
        body.fake_env_decoy_enabled
        if body.fake_env_decoy_enabled is not None
        else current.fake_env_decoy_enabled
    )
    if next_decoy_enabled and (
        not current.fake_env_decoy_salt or not current.fake_env_decoy_enabled
    ):
        next_decoy_salt = secrets.token_hex(32)
    else:
        next_decoy_salt = current.fake_env_decoy_salt or ""

    if body.extra_public_origins is not None:
        try:
            next_db_extras = canonicalize_extra_origins_list(
                body.extra_public_origins,
                settings=settings,
                primary_origin=settings.effective_origin,
            )
        except ValueError as exc:
            raise ProblemException(
                code="VALIDATION_ERROR",
                status=422,
                title="Invalid Extra Public Origin",
                detail=str(exc),
            ) from exc
    else:
        next_db_extras = current.db_extra_origins

    res = await session.execute(
        text(
            "SELECT * FROM kb_auth.system_settings_upsert("
            "  :enable_export, :enable_import, :policy, CAST(:extras AS jsonb), "
            "  :principal_id, :decoy_enabled, :decoy_salt"
            ")"
        ),
        {
            "enable_export": next_export,
            "enable_import": next_import,
            "policy": next_policy,
            "extras": json.dumps(list(next_db_extras)),
            "principal_id": caller.principal_id,
            "decoy_enabled": next_decoy_enabled,
            "decoy_salt": next_decoy_salt,
        },
    )
    row = res.mappings().first()

    # Keep process settings in sync for export/import flags and legacy tests
    settings.enable_issue_export = next_export
    settings.enable_issue_import = next_import
    global_settings = get_settings()
    if global_settings is not settings:
        global_settings.enable_issue_export = next_export
        global_settings.enable_issue_import = next_import

    resolved_decoy_enabled = bool(row["fake_env_decoy_enabled"]) if row else next_decoy_enabled
    resolved_decoy_salt = str(row["fake_env_decoy_salt"]) if row else next_decoy_salt
    app_state = getattr(getattr(request, "app", None), "state", None)
    if app_state is not None:
        app_state.fake_env_decoy_enabled = resolved_decoy_enabled
        app_state.fake_env_payload = (
            generate_fake_env_payload(resolved_decoy_salt) if resolved_decoy_enabled else None
        )

    updated_snapshot = update_origin_policy_cache(
        settings,
        persisted=True,
        enable_issue_export=bool(row["enable_issue_export"]) if row else next_export,
        enable_issue_import=bool(row["enable_issue_import"]) if row else next_import,
        policy=(
            "allow"
            if (row and row.get("webauthn_multi_origin_policy") == "allow")
            else ("allow" if not row and next_policy == "allow" else "deny")
        ),
        db_extra_origins=next_db_extras,
        fake_env_decoy_enabled=resolved_decoy_enabled,
        fake_env_decoy_salt=resolved_decoy_salt,
        updated_at=row.get("updated_at") if row else None,
        updated_by_principal_id=caller.principal_id,
    )

    await record_activity(
        session,
        workspace_id=caller.workspace_id,
        actor_principal_id=caller.principal_id,
        event_type=ActivityEventType.SYSTEM_SETTINGS_UPDATED,
        payload={
            "enable_issue_export": updated_snapshot.enable_issue_export,
            "enable_issue_import": updated_snapshot.enable_issue_import,
            "webauthn_multi_origin_policy": updated_snapshot.policy,
            "extra_public_origins": list(updated_snapshot.db_extra_origins),
            "fake_env_decoy_enabled": updated_snapshot.fake_env_decoy_enabled,
        },
    )

    logger.info(
        "System settings updated by principal=%s policy=%s extra_count=%d "
        "export=%s import=%s fake_env_decoy=%s",
        caller.principal_id,
        updated_snapshot.policy,
        len(updated_snapshot.db_extra_origins),
        updated_snapshot.enable_issue_export,
        updated_snapshot.enable_issue_import,
        updated_snapshot.fake_env_decoy_enabled,
    )
    return _build_response(request, settings, updated_snapshot)
