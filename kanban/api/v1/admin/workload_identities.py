# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""REST API router for Workload Identity Federation policies (KB-AUTH-OIDC-EXCHANGE-01, KAN-74)."""

from __future__ import annotations

import fnmatch
import ipaddress
import re
import uuid
from datetime import datetime  # noqa: TC003
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.workload_identity import WorkloadIdentityPolicy
from kanban.api.deps import PrincipalContext, get_rls_session
from kanban.api.problems import ProblemException, not_found
from kanban.auth.mfa.policy import (
    require_admin_aal2,
    require_workspace_or_server_admin_aal2,
)
from kanban.auth.oidc.config import _validate_safe_url, resolve_and_validate_oidc_url
from kanban.security.mcp_keys import SURFACE_ALLOWED_SCOPES
from kanban.security.ssrf import SSRFBlockedError

MAX_POLICY_SCOPES: Final[int] = 16
MAX_SCOPE_LEN: Final[int] = 64
MAX_ALLOWED_CIDRS: Final[int] = 64
MAX_ALLOWED_PROJECT_IDS: Final[int] = 256
MAX_REQUIRED_CLAIMS_KEYS: Final[int] = 64

router = APIRouter(
    prefix="/admin/workload-identities",
    tags=["admin-workload-identities"],
    dependencies=[
        Depends(require_admin_aal2),
        Depends(require_workspace_or_server_admin_aal2),
    ],
)

Caller = Annotated[PrincipalContext, Depends(require_workspace_or_server_admin_aal2)]
Session = Annotated[AsyncSession, Depends(get_rls_session)]


def _validate_https_issuer(v: str) -> str:
    """Validate that workload identity issuer uses HTTPS scheme and passes SSRF URL/IP policy."""
    if not v or not v.strip().lower().startswith("https://"):
        msg = "Workload identity issuer must use HTTPS scheme. (https:// required)"
        raise ValueError(msg)
    validated = _validate_safe_url(v, "issuer")
    if validated is None:
        msg = "Workload identity issuer must use HTTPS scheme. (https:// required)"
        raise ValueError(msg)
    return validated


async def _validate_issuer_dns(issuer: str, request: Request) -> str:
    """Resolve issuer DNS asynchronously and verify all records pass OIDC SSRF policy."""
    dns_resolver = getattr(request.app.state, "oidc_dns_resolver", None) or getattr(
        request.app.state, "git_dns_resolver", None
    )
    try:
        cleaned, _pinned = await resolve_and_validate_oidc_url(
            issuer,
            field_name="issuer",
            resolver=dns_resolver,
        )
    except (ValueError, SSRFBlockedError, ProblemException) as err:
        detail = getattr(err, "detail", None) or str(err)
        raise ProblemException(
            code="INVALID_OIDC_ISSUER",
            status=422,
            title="Invalid OIDC Issuer",
            detail=str(detail),
        ) from err
    return cleaned


def _validate_non_blank_str(v: str, field_label: str) -> str:
    """Strip surrounding whitespace and reject blank strings."""
    v_strip = v.strip()
    if not v_strip:
        msg = f"{field_label} must not be blank."
        raise ValueError(msg)
    return v_strip


def _validate_glob_pattern(v: str) -> str:
    """Validate that subject pattern is non-blank and compiles as valid glob/regex."""
    v_strip = _validate_non_blank_str(v, "Subject pattern")
    try:
        re.compile(fnmatch.translate(v_strip))
    except Exception as e:
        msg = f"Invalid subject pattern: {e}"
        raise ValueError(msg) from e
    return v_strip


def _validate_cidr_list(v: list[str] | None) -> list[str] | None:
    """Validate bounded list of CIDR blocks."""
    if v is None:
        return None
    if len(v) > MAX_ALLOWED_CIDRS:
        msg = f"Too many CIDR blocks (maximum {MAX_ALLOWED_CIDRS})."
        raise ValueError(msg)
    normalized: list[str] = []
    for raw in v:
        cidr = raw.strip()
        try:
            ipaddress.ip_network(cidr, strict=False)
        except ValueError as exc:
            msg = f"Invalid CIDR block: {raw}"
            raise ValueError(msg) from exc
        normalized.append(cidr)
    return normalized


def _validate_project_id_list(v: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
    """Validate bounded list of allowed project UUIDs."""
    if v is not None and len(v) > MAX_ALLOWED_PROJECT_IDS:
        msg = f"Too many allowed project IDs (maximum {MAX_ALLOWED_PROJECT_IDS})."
        raise ValueError(msg)
    return v


def _validate_claims_dict(v: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate bounded required claims dictionary."""
    if v is not None and len(v) > MAX_REQUIRED_CLAIMS_KEYS:
        msg = f"Too many required claims keys (maximum {MAX_REQUIRED_CLAIMS_KEYS})."
        raise ValueError(msg)
    return v


def _validate_policy_scopes(surface: str, scopes: list[str]) -> list[str]:
    """Validate workload policy scopes against SURFACE_ALLOWED_SCOPES."""
    if surface not in ("agent", "docs") or surface not in SURFACE_ALLOWED_SCOPES:
        raise ProblemException(
            code="INVALID_SURFACE",
            status=422,
            title="Invalid Surface",
            detail=f"Workload policy surface {surface!r} is not allowed.",
        )
    if len(scopes) > MAX_POLICY_SCOPES:
        raise ProblemException(
            code="INVALID_SCOPE",
            status=422,
            title="Invalid Scope",
            detail=f"Too many scopes specified (maximum {MAX_POLICY_SCOPES}).",
        )
    allowed_scopes = SURFACE_ALLOWED_SCOPES[surface]
    invalid_scopes = [
        s[:MAX_SCOPE_LEN] for s in scopes if len(s) > MAX_SCOPE_LEN or s not in allowed_scopes
    ]
    if invalid_scopes:
        preview = invalid_scopes[:5]
        raise ProblemException(
            code="INVALID_SCOPE",
            status=422,
            title="Invalid Scope",
            detail=f"Scopes {preview} not allowed for surface {surface!r}.",
        )
    return list(dict.fromkeys(scopes))


async def _resolve_effective_workspace_id(
    session: AsyncSession,
    caller: PrincipalContext,
) -> uuid.UUID:
    """Resolve active RLS workspace ID, falling back to caller.workspace_id."""
    res = await session.execute(text("SELECT app_current_workspace_id()"))
    ws_val = res.scalar_one_or_none()
    if isinstance(ws_val, uuid.UUID):
        return ws_val
    return caller.workspace_id


async def _caller_is_server_admin(session: AsyncSession) -> bool:
    """Return True if active RLS caller possesses SERVER_ADMIN role."""
    stmt = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
    return bool((await session.execute(stmt)).scalar_one())


class WorkloadPolicyCreateRequest(BaseModel):
    """Payload for creating a workload identity policy."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    issuer: str = Field(min_length=1, max_length=500)
    client_id: str = Field(min_length=1, max_length=255)
    subject_pattern: str = Field(min_length=1, max_length=500)
    required_claims_json: dict[str, Any] = Field(default_factory=dict)
    surface: Literal["agent", "docs"]
    scopes: list[str] = Field(default_factory=list)
    allowed_project_ids: list[uuid.UUID] | None = None
    capability_mask: int = Field(default=255, ge=0, le=255)
    allowed_cidrs: list[str] | None = None
    max_ttl_seconds: int = Field(default=3600, ge=60, le=86400)
    is_enabled: bool = True

    @field_validator("name")
    @classmethod
    def validate_name_non_blank(cls, v: str) -> str:
        """Reject whitespace-only policy names."""
        return _validate_non_blank_str(v, "Policy name")

    @field_validator("client_id")
    @classmethod
    def validate_client_id_non_blank(cls, v: str) -> str:
        """Reject whitespace-only OIDC client_id values."""
        return _validate_non_blank_str(v, "Client ID")

    @field_validator("issuer")
    @classmethod
    def validate_issuer_https(cls, v: str) -> str:
        """Validate that workload identity issuer uses HTTPS scheme."""
        return _validate_https_issuer(v)

    @field_validator("subject_pattern")
    @classmethod
    def validate_subject_pattern(cls, v: str) -> str:
        """Validate that subject pattern compiles as valid glob/regex."""
        return _validate_glob_pattern(v)

    @field_validator("allowed_cidrs")
    @classmethod
    def validate_allowed_cidrs(cls, v: list[str] | None) -> list[str] | None:
        """Validate that allowed CIDRs are well-formed IP networks."""
        return _validate_cidr_list(v)

    @field_validator("allowed_project_ids")
    @classmethod
    def validate_allowed_project_ids(cls, v: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
        """Validate allowed project IDs count bound."""
        return _validate_project_id_list(v)

    @field_validator("required_claims_json")
    @classmethod
    def validate_required_claims_json(cls, v: dict[str, Any]) -> dict[str, Any]:
        """Validate required claims dictionary bound."""
        validated = _validate_claims_dict(v)
        return validated if validated is not None else {}


_NON_NULLABLE_POLICY_FIELDS: Final[tuple[str, ...]] = (
    "name",
    "issuer",
    "client_id",
    "subject_pattern",
    "required_claims_json",
    "surface",
    "scopes",
    "capability_mask",
    "max_ttl_seconds",
    "is_enabled",
)


class WorkloadPolicyUpdateRequest(BaseModel):
    """Payload for updating an existing workload identity policy."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    issuer: str | None = Field(default=None, min_length=1, max_length=500)
    client_id: str | None = Field(default=None, min_length=1, max_length=255)
    subject_pattern: str | None = Field(default=None, min_length=1, max_length=500)
    required_claims_json: dict[str, Any] | None = None
    surface: Literal["agent", "docs"] | None = None
    scopes: list[str] | None = None
    allowed_project_ids: list[uuid.UUID] | None = None
    capability_mask: int | None = Field(default=None, ge=0, le=255)
    allowed_cidrs: list[str] | None = None
    max_ttl_seconds: int | None = Field(default=None, ge=60, le=86400)
    is_enabled: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_name_non_blank(cls, v: str | None) -> str | None:
        """Reject whitespace-only policy names on update."""
        return _validate_non_blank_str(v, "Policy name") if v is not None else None

    @field_validator("client_id")
    @classmethod
    def validate_client_id_non_blank(cls, v: str | None) -> str | None:
        """Reject whitespace-only OIDC client_id values on update."""
        return _validate_non_blank_str(v, "Client ID") if v is not None else None

    @model_validator(mode="after")
    def reject_explicit_null_on_non_nullable_fields(self) -> WorkloadPolicyUpdateRequest:
        """Reject explicit JSON null on non-nullable database columns."""
        for field_name in _NON_NULLABLE_POLICY_FIELDS:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                msg = f"Field {field_name!r} cannot be null."
                raise ValueError(msg)
        return self

    @field_validator("issuer")
    @classmethod
    def validate_issuer_https(cls, v: str | None) -> str | None:
        """Validate that workload identity issuer uses HTTPS scheme."""
        return _validate_https_issuer(v) if v is not None else None

    @field_validator("subject_pattern")
    @classmethod
    def validate_subject_pattern(cls, v: str | None) -> str | None:
        """Validate that subject pattern compiles as valid glob/regex."""
        return _validate_glob_pattern(v) if v is not None else None

    @field_validator("allowed_cidrs")
    @classmethod
    def validate_allowed_cidrs(cls, v: list[str] | None) -> list[str] | None:
        """Validate that allowed CIDRs are well-formed IP networks."""
        return _validate_cidr_list(v)

    @field_validator("allowed_project_ids")
    @classmethod
    def validate_allowed_project_ids(cls, v: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
        """Validate allowed project IDs count bound."""
        return _validate_project_id_list(v)

    @field_validator("required_claims_json")
    @classmethod
    def validate_required_claims_json(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        """Validate required claims dictionary bound."""
        return _validate_claims_dict(v)


class WorkloadPolicyResponse(BaseModel):
    """Public representation of a workload identity policy."""

    model_config = ConfigDict(extra="ignore")

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    description: str | None = None
    issuer: str
    client_id: str
    subject_pattern: str
    required_claims_json: dict[str, Any]
    surface: str
    scopes: list[str]
    allowed_project_ids: list[uuid.UUID] | None = None
    capability_mask: int
    allowed_cidrs: list[str] | None = None
    max_ttl_seconds: int
    is_enabled: bool
    created_by_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


def _to_response(policy: WorkloadIdentityPolicy) -> WorkloadPolicyResponse:
    return WorkloadPolicyResponse(
        id=policy.id,
        workspace_id=policy.workspace_id,
        name=policy.name,
        description=policy.description,
        issuer=policy.issuer,
        client_id=policy.client_id,
        subject_pattern=policy.subject_pattern,
        required_claims_json=policy.required_claims_json or {},
        surface=policy.surface,
        scopes=policy.scopes or [],
        allowed_project_ids=policy.allowed_project_ids,
        capability_mask=policy.capability_mask,
        allowed_cidrs=policy.allowed_cidrs,
        max_ttl_seconds=policy.max_ttl_seconds,
        is_enabled=policy.is_enabled,
        created_by_id=policy.created_by_id,
        created_at=policy.created_at,
        updated_at=policy.updated_at,
    )


@router.get(
    "",
    response_model=list[WorkloadPolicyResponse],
    summary="List workload identity federation policies",
)
async def list_workload_policies(
    caller: Caller,
    session: Session,
    workspace_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[WorkloadPolicyResponse]:
    """Retrieve workload federation policies visible to administrator."""
    effective_ws = await _resolve_effective_workspace_id(session, caller)
    if workspace_id is not None and workspace_id != effective_ws:
        if (
            caller.credential_boundary is not None
            and not caller.credential_boundary.allows_workspace(workspace_id)
        ):
            raise ProblemException(
                code="CREDENTIAL_SCOPE_VIOLATION",
                status=403,
                title="Credential Scope Violation",
                detail="Credential boundary does not allow target workspace.",
            )
        if not await _caller_is_server_admin(session):
            raise ProblemException(
                code="INSUFFICIENT_CAPABILITY",
                status=403,
                title="Insufficient Capability",
                detail="Operation requires SERVER_ADMIN role to query another workspace.",
            )
        await session.execute(
            text("SELECT set_config('app.workspace_id', :ws, true)"),
            {"ws": str(workspace_id)},
        )

    ws = workspace_id or effective_ws
    stmt = (
        select(WorkloadIdentityPolicy)
        .where(WorkloadIdentityPolicy.workspace_id == ws)
        .order_by(WorkloadIdentityPolicy.created_at.desc())
    )

    result = await session.execute(stmt)
    policies = result.scalars().all()
    return [_to_response(p) for p in policies]


@router.post(
    "",
    response_model=WorkloadPolicyResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create workload identity federation policy",
)
async def create_workload_policy(
    body: WorkloadPolicyCreateRequest,
    request: Request,
    caller: Caller,
    session: Session,
) -> WorkloadPolicyResponse:
    """Create a new workload federation policy bound to caller's workspace."""
    validated_scopes = _validate_policy_scopes(body.surface, body.scopes)
    validated_issuer = await _validate_issuer_dns(body.issuer, request)
    effective_ws = await _resolve_effective_workspace_id(session, caller)
    policy = WorkloadIdentityPolicy(
        workspace_id=effective_ws,
        name=body.name,
        description=body.description,
        issuer=validated_issuer,
        client_id=body.client_id,
        subject_pattern=body.subject_pattern,
        required_claims_json=body.required_claims_json,
        surface=body.surface,
        scopes=validated_scopes,
        allowed_project_ids=body.allowed_project_ids,
        capability_mask=body.capability_mask,
        allowed_cidrs=body.allowed_cidrs,
        max_ttl_seconds=body.max_ttl_seconds,
        is_enabled=body.is_enabled,
        created_by_id=caller.principal_id,
    )
    session.add(policy)
    await session.commit()
    await session.refresh(policy)
    return _to_response(policy)


@router.get(
    "/{policy_id}",
    response_model=WorkloadPolicyResponse,
    summary="Get workload identity federation policy",
)
async def get_workload_policy(
    policy_id: uuid.UUID,
    caller: Caller,
    session: Session,
) -> WorkloadPolicyResponse:
    """Retrieve single workload policy by ID."""
    effective_ws = await _resolve_effective_workspace_id(session, caller)
    stmt = select(WorkloadIdentityPolicy).where(
        WorkloadIdentityPolicy.id == policy_id,
        WorkloadIdentityPolicy.workspace_id == effective_ws,
    )
    policy = (await session.execute(stmt)).scalar_one_or_none()
    if policy is None:
        raise not_found()
    return _to_response(policy)


@router.patch(
    "/{policy_id}",
    response_model=WorkloadPolicyResponse,
    summary="Update workload identity federation policy",
)
async def update_workload_policy(
    policy_id: uuid.UUID,
    body: WorkloadPolicyUpdateRequest,
    request: Request,
    caller: Caller,
    session: Session,
) -> WorkloadPolicyResponse:
    """Update fields on an existing workload federation policy."""
    effective_ws = await _resolve_effective_workspace_id(session, caller)
    stmt = select(WorkloadIdentityPolicy).where(
        WorkloadIdentityPolicy.id == policy_id,
        WorkloadIdentityPolicy.workspace_id == effective_ws,
    )
    policy = (await session.execute(stmt)).scalar_one_or_none()
    if policy is None:
        raise not_found()

    update_data = body.model_dump(exclude_unset=True)
    if "issuer" in update_data and update_data["issuer"] is not None:
        update_data["issuer"] = await _validate_issuer_dns(str(update_data["issuer"]), request)
    if "surface" in update_data or "scopes" in update_data:
        effective_surface = str(update_data.get("surface") or policy.surface)
        raw_scopes = (
            update_data["scopes"]
            if "scopes" in update_data and update_data["scopes"] is not None
            else (policy.scopes or [])
        )
        validated_scopes = _validate_policy_scopes(effective_surface, raw_scopes)
        if "scopes" in update_data:
            update_data["scopes"] = validated_scopes

    for field, value in update_data.items():
        setattr(policy, field, value)

    await session.commit()
    await session.refresh(policy)
    return _to_response(policy)


@router.delete(
    "/{policy_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete workload identity federation policy",
)
async def delete_workload_policy(
    policy_id: uuid.UUID,
    caller: Caller,
    session: Session,
) -> Response:
    """Delete a workload federation policy and all associated replay records."""
    effective_ws = await _resolve_effective_workspace_id(session, caller)
    stmt = select(WorkloadIdentityPolicy).where(
        WorkloadIdentityPolicy.id == policy_id,
        WorkloadIdentityPolicy.workspace_id == effective_ws,
    )
    policy = (await session.execute(stmt)).scalar_one_or_none()
    if policy is None:
        raise not_found()

    await session.delete(policy)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
