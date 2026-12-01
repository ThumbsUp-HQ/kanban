# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Pydantic schemas for Custom Field definitions and values REST API (KB-P5-11, KAN-577)."""

from __future__ import annotations

import uuid  # noqa: TC003  # Required at runtime by Pydantic
from datetime import datetime  # noqa: TC003  # Required at runtime by Pydantic
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kanban.custom_fields.output_formats import (  # noqa: TC001  # Pydantic runtime
    AllOutputFormatType,
    OutputFormatType,
)


class CustomFieldCreateRequest(BaseModel):
    """Payload to create a new admin-defined scripted or editable custom field."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str = Field(min_length=1, max_length=80)
    field_kind: Literal["scripted", "editable"] = "scripted"
    tier: Literal["wasm", "nsjail"] | None = None
    output_format: AllOutputFormatType
    output_format_metadata: dict[str, Any] = Field(default_factory=dict)
    script_source: str | None = Field(default=None, min_length=1, max_length=131072)
    wasm_module_sha256: str | None = None
    target_scope: Literal["PROJECT", "WORKSPACE", "SERVER"] = "PROJECT"
    credential_mode: Literal["INVOKING_USER", "PROJECT_ADMIN_SP", "SERVER_ADMIN_SP"] = (
        "INVOKING_USER"
    )
    egress_allowlist: list[str] = Field(default_factory=list, max_length=16)
    is_enabled: bool = True
    is_required: bool = False
    show_in_create_modal: bool = True
    default_value: Any = None
    sort_order: int = Field(default=0, ge=-10000, le=10000)


class CustomFieldUpdateRequest(BaseModel):
    """Payload to update an existing admin-defined custom field."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    tier: Literal["wasm", "nsjail"] | None = None
    output_format: AllOutputFormatType | None = None
    output_format_metadata: dict[str, Any] | None = None
    script_source: str | None = Field(default=None, min_length=1, max_length=131072)
    wasm_module_sha256: str | None = None
    target_scope: Literal["PROJECT", "WORKSPACE", "SERVER"] | None = None
    credential_mode: Literal["INVOKING_USER", "PROJECT_ADMIN_SP", "SERVER_ADMIN_SP"] | None = None
    egress_allowlist: list[str] | None = Field(default=None, max_length=16)
    is_enabled: bool | None = None
    is_required: bool | None = None
    show_in_create_modal: bool | None = None
    default_value: Any = None
    sort_order: int | None = Field(default=None, ge=-10000, le=10000)


class CustomFieldResponse(BaseModel):
    """Public projection of a custom field definition."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    slug: str
    name: str
    field_kind: Literal["scripted", "editable"] = "scripted"
    tier: str | None = None
    output_format: str
    output_format_metadata: dict[str, Any]
    script_source: str | None = None
    wasm_module_sha256: str | None = None
    script_version: int
    target_scope: str | None = None
    credential_mode: str | None = None
    egress_allowlist: list[str]
    manifest_sha256: str | None = None
    is_enabled: bool
    is_required: bool = False
    show_in_create_modal: bool = True
    default_value: Any = None
    sort_order: int = 0
    approval_status: str | None = None
    required_approver_tier: str | None = None
    created_by_id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class CustomFieldApprovalRequestCreate(BaseModel):
    """Payload to request escalation approval for a custom field."""

    model_config = ConfigDict(extra="forbid")

    manifest_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    justification: str = Field(min_length=10, max_length=2000)


class CustomFieldApprovalApproveRequest(BaseModel):
    """Payload to approve a pending custom field escalation."""

    model_config = ConfigDict(extra="forbid")

    manifest_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    sp_warning_acknowledged: bool = False


class CustomFieldApprovalResponse(BaseModel):
    """Public projection of a custom field escalation approval record."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    field_id: uuid.UUID
    manifest_sha256: str
    target_scope: str
    credential_mode: str
    required_tier: str
    status: str
    requested_by_id: uuid.UUID
    justification: str
    primary_approver_id: uuid.UUID | None = None
    primary_approver_aal: int | None = None
    primary_approved_at: datetime | None = None
    secondary_approver_id: uuid.UUID | None = None
    secondary_approver_aal: int | None = None
    secondary_approved_at: datetime | None = None
    sp_warning_acknowledged: bool
    revoked_at: datetime | None = None
    revoked_reason: str | None = None
    created_at: datetime


class WasmModuleUploadRequest(BaseModel):
    """Payload to upload and validate a WebAssembly module."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    wasm_base64: str = Field(
        min_length=1,
        max_length=1_398_104,
        description="Base64-encoded WebAssembly binary (max 1 MiB binary)",
    )


class WasmModuleResponse(BaseModel):
    """Projection of an approved WebAssembly module."""

    sha256: str
    name: str
    size_bytes: int


class CustomFieldValueItem(BaseModel):
    """Single custom field evaluation result, cached output, or persisted editable value."""

    field_id: str
    slug: str
    name: str
    field_kind: Literal["scripted", "editable"] = "scripted"
    output_format: str
    output_format_metadata: dict[str, Any] = Field(default_factory=dict)
    is_required: bool = False
    show_in_create_modal: bool = True
    default_value: Any = None
    sort_order: int = 0
    value: Any = None
    updated_at: str | None = None
    updated_by_id: str | None = None
    computed_at: str | None = None
    last_latency_ms: int = 0
    tier: str | None = "wasm"
    token_scope: str = "PROJECT"  # noqa: S105
    credential_mode: str = "INVOKING_USER"
    status: str = "computed"


class IssueCustomFieldValueUpdateRequest(BaseModel):
    """Payload for PUT /api/v1/issues/{issue_key}/custom-fields/{field_ref}."""

    model_config = ConfigDict(extra="forbid")

    value: Any = Field(
        default=None,
        description=(
            "Structured value matching the editable field type, or null to clear optional field"
        ),
    )


class IssueCustomFieldsPatchRequest(BaseModel):
    """Payload for PATCH /api/v1/issues/{issue_key}/custom-fields."""

    model_config = ConfigDict(extra="forbid")

    values: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Map of editable custom field slug or UUID to value (null clears optional field)"
        ),
    )
    custom_fields: dict[str, Any] | None = Field(
        default=None,
        description="Alias map of editable custom field slug or UUID to value",
    )

    @model_validator(mode="after")
    def _ensure_payload_present(self) -> IssueCustomFieldsPatchRequest:
        if self.values is None and self.custom_fields is None:
            msg = "Either 'values' or 'custom_fields' mapping must be provided"
            raise ValueError(msg)
        return self

    def merged_values(self) -> dict[str, Any]:
        """Return merged field-ref -> value mapping."""
        merged: dict[str, Any] = {}
        if self.custom_fields is not None:
            merged.update(self.custom_fields)
        if self.values is not None:
            merged.update(self.values)
        return merged


class CustomFieldTestExecuteRequest(BaseModel):
    """Payload to test-execute an unsaved or draft custom field definition."""

    model_config = ConfigDict(extra="forbid")

    issue_key: str = Field(min_length=1, max_length=64)
    tier: Literal["wasm", "nsjail"] = "wasm"
    output_format: OutputFormatType
    output_format_metadata: dict[str, Any] = Field(default_factory=dict)
    script_source: str = Field(min_length=1, max_length=131072)
    wasm_module_sha256: str | None = None
    target_scope: Literal["PROJECT", "WORKSPACE", "SERVER"] = "PROJECT"
    credential_mode: Literal["INVOKING_USER", "PROJECT_ADMIN_SP", "SERVER_ADMIN_SP"] = (
        "INVOKING_USER"
    )


class CustomFieldTestExecuteResponse(BaseModel):
    """Result of test execution."""

    output_format: str
    value: Any = None
    latency_ms: int = 0
    logs: str = ""
    status: str = "SUCCESS"
    error: str | None = None
