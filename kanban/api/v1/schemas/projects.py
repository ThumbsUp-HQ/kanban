"""Project request/response schemas (S7.2 8c, 8f, 8p; S12.2 ``projects`` DDL).

All request models forbid unknown keys. ``identifier`` is immutable after creation; it is
accepted by ``ProjectPatch`` only so the service can answer ``422 IDENTIFIER_IMMUTABLE``.
"""

from __future__ import annotations

import uuid  # noqa: TC003  # Required at runtime by Pydantic field resolution
from datetime import datetime  # noqa: TC003
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from kanban.api.v1.schemas.features import (
    ProjectEffectiveFeatures,
    ProjectFeatureOverridesPatch,
)
from kanban.security.access_manifest import AccessManifest  # noqa: TC001  # Pydantic runtime type

IDENTIFIER_PATTERN = r"^[A-Z][A-Z0-9]{1,9}$"

ProjectName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
AutoArchiveDays = Annotated[int, Field(ge=1, le=365)]


class ProjectCreate(BaseModel):
    """Body of ``POST /api/v1/projects``."""

    model_config = ConfigDict(extra="forbid")

    identifier: str = Field(
        pattern=IDENTIFIER_PATTERN,
        description="Unique uppercase project identifier slug (2 to 10 chars, e.g. KAN)",
    )
    name: ProjectName = Field(description="Human-readable project display name")
    description_markdown: str = Field(
        default="", description="Detailed project description in canonical Markdown"
    )
    modules_enabled: bool = Field(
        default=False, description="Whether sub-project modules feature is enabled"
    )
    feature_overrides: ProjectFeatureOverridesPatch | None = Field(
        default=None,
        description="Optional per-project feature overrides (`null` inherits workspace default)",
    )
    skip_loaded_sequence_numbers: bool | None = Field(
        default=None,
        description=(
            "Whether to skip culturally loaded sequence numbers "
            "(defaults to workspace setting if omitted)"
        ),
    )
    is_benchmark_fixture: bool = Field(
        default=False,
        description=(
            "Whether this project is a benchmark fixture excluded from unscoped search by default"
        ),
    )
    auto_archive_days: AutoArchiveDays | None = Field(
        default=None, description="Number of days after completion before auto-archiving issues"
    )
    default_gate_timeout_ms: int | None = Field(
        default=None,
        ge=1000,
        le=3_600_000,
        description="Default workflow transition gate timeout in milliseconds (1000..3600000)",
    )
    default_max_rework_attempts: int = Field(
        default=3,
        ge=0,
        le=20,
        description=(
            "Default maximum rework attempts before locking agent transitions "
            "(0 = disabled, 1..20 = limit)"
        ),
    )
    icon_type: Literal["letters", "emoji"] | None = Field(
        default=None,
        description="Optional icon mode ('letters' or 'emoji')",
    )
    icon_emoji: str | None = Field(
        default=None,
        description="Single grapheme emoji when icon_type is 'emoji'",
    )


class ProjectPatch(BaseModel):
    """Body of ``PATCH /api/v1/projects/{project_ref}`` (omitted keys are unchanged)."""

    model_config = ConfigDict(extra="forbid")

    identifier: str | None = Field(
        default=None,
        description="Immutable identifier (rejects with 422 if client attempts mutation)",
    )
    name: ProjectName | None = Field(
        default=None, description="Updated human-readable project display name"
    )
    description_markdown: str | None = Field(
        default=None, description="Updated project description in canonical Markdown"
    )
    modules_enabled: bool | None = Field(
        default=None, description="Updated modules feature enablement toggle"
    )
    feature_overrides: ProjectFeatureOverridesPatch | None = Field(
        default=None,
        description="Per-project feature overrides (`true`/`false`, or `null` to inherit)",
    )
    skip_loaded_sequence_numbers: bool | None = Field(
        default=None, description="Updated skip loaded sequence numbers toggle"
    )
    is_benchmark_fixture: bool | None = Field(
        default=None, description="Updated benchmark fixture exclusion toggle"
    )
    auto_archive_days: AutoArchiveDays | None = Field(
        default=None, description="Updated auto-archive retention threshold in days"
    )
    default_gate_timeout_ms: int | None = Field(
        default=None,
        ge=1000,
        le=3_600_000,
        description=(
            "Updated default workflow gate timeout in milliseconds (1000..3600000, or null)"
        ),
    )
    default_max_rework_attempts: int | None = Field(
        default=None,
        ge=0,
        le=20,
        description=(
            "Updated default maximum rework attempts before locking agent transitions "
            "(0 = disabled, 1..20 = limit)"
        ),
    )
    icon_type: Literal["letters", "emoji"] | None = Field(
        default=None,
        description="Updated icon mode ('letters' or 'emoji')",
    )
    icon_emoji: str | None = Field(
        default=None,
        description="Updated single grapheme emoji when icon_type is 'emoji'",
    )


class ModuleDefaultsPut(BaseModel):
    """Body of ``PUT /api/v1/projects/{project_ref}/module-defaults``."""

    model_config = ConfigDict(extra="forbid")

    module_ids: list[uuid.UUID] = Field(
        max_length=20,
        description="List of module UUIDs automatically assigned to newly created issues",
    )

    @field_validator("module_ids")
    @classmethod
    def _unique(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        """Reject duplicate module identifiers."""
        if len(set(value)) != len(value):
            msg = "module_ids must be unique"
            raise ValueError(msg)
        return value


class ProjectResponse(BaseModel):
    """Canonical project representation returned by every project read and write."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(description="Unique project UUID identifier")
    identifier: str = Field(description="Project uppercase identifier slug (e.g. KAN)")
    name: str = Field(description="Project human-readable display name")
    description_markdown: str = Field(description="Project description in canonical Markdown")
    modules_enabled: bool = Field(description="Whether the modules feature is enabled")
    feature_overrides: dict[str, bool] = Field(
        default_factory=dict,
        description="Explicit per-project feature overrides (absent keys inherit workspace)",
    )
    effective_features: ProjectEffectiveFeatures = Field(
        default_factory=ProjectEffectiveFeatures,
        description="Computed effective project features (override ?? workspace default)",
    )
    skip_loaded_sequence_numbers: bool = Field(
        description="Whether culturally loaded sequence numbers are skipped"
    )
    is_benchmark_fixture: bool = Field(
        default=False,
        description="Whether this project is marked as a benchmark fixture",
    )
    default_module_ids: list[uuid.UUID] = Field(
        description="Module UUIDs assigned by default to newly created issues"
    )
    auto_archive_days: int | None = Field(
        description="Configured auto-archive retention threshold in days, if enabled"
    )
    default_gate_timeout_ms: int | None = Field(
        default=None,
        description="Configured default workflow gate timeout in milliseconds",
    )
    default_max_rework_attempts: int = Field(
        default=3,
        ge=0,
        le=20,
        description="Configured default rework circuit breaker threshold (0 = disabled)",
    )
    access_manifest: AccessManifest = Field(
        description="Anti-enumeration access manifest metadata (S3.4)"
    )
    capabilities: list[str] = Field(
        description="Effective capabilities held by the calling principal on this project"
    )
    is_project_admin: bool = Field(
        default=False,
        description="Whether the caller is an administrator of this project",
    )
    project_role: str | None = Field(
        default=None,
        description="Role held by caller on this project (PROJECT_ADMIN, MEMBER, VIEWER)",
    )
    icon_type: Literal["letters", "emoji", "image"] = Field(
        default="letters",
        description="Project icon mode ('letters', 'emoji', or 'image')",
    )
    icon_emoji: str | None = Field(
        default=None,
        description="Single grapheme emoji when icon_type is 'emoji'",
    )
    icon_url: str | None = Field(
        default=None,
        description="Cache-busted icon endpoint URL when icon_type is 'image'",
    )
    workspace_id: uuid.UUID = Field(description="Owning workspace UUID")
    workspace_slug: str = Field(description="Owning workspace URL slug")
    workspace_name: str = Field(description="Owning workspace display name")
    workspace_icon_type: Literal["letters", "emoji", "image"] = Field(
        default="letters",
        description="Owning workspace icon mode ('letters', 'emoji', or 'image')",
    )
    workspace_icon_emoji: str | None = Field(
        default=None,
        description="Owning workspace emoji icon when workspace_icon_type is 'emoji'",
    )
    workspace_icon_url: str | None = Field(
        default=None,
        description="Cache-busted icon endpoint URL when workspace_icon_type is 'image'",
    )


class ProjectMemberAdd(BaseModel):
    """Payload for adding or updating a member on a project."""

    model_config = ConfigDict(extra="forbid")

    principal_id: uuid.UUID = Field(description="Principal UUID to bind to the project")
    role: Literal["PROJECT_ADMIN", "MEMBER", "VIEWER"] = Field(
        default="MEMBER",
        description="Role to grant on project scope",
    )


class ProjectMemberResponse(BaseModel):
    """Member binding on a project."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(description="Unique role binding UUID")
    principal_id: uuid.UUID = Field(description="Bound principal UUID")
    project_id: uuid.UUID = Field(description="Target project UUID")
    role: str = Field(description="Assigned role: PROJECT_ADMIN, MEMBER, or VIEWER")
    display_name: str | None = Field(default=None, description="Principal display name")
    handle: str | None = Field(default=None, description="User handle or slug")
    email: str | None = Field(default=None, description="User email address if user principal")
    created_at: datetime = Field(description="Binding creation timestamp")


class ProjectList(BaseModel):
    """Keyset-paginated project listing."""

    model_config = ConfigDict(extra="forbid")

    items: list[ProjectResponse] = Field(description="List of project responses matching query")
    next_cursor: str | None = Field(
        default=None, description="Opaque keyset cursor for fetching the next page"
    )


class ProjectAutocompleteItem(BaseModel):
    """Lightweight project item returned by ``GET /api/v1/projects/autocomplete``."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(description="Unique project UUID identifier")
    workspace_id: uuid.UUID = Field(description="Owning workspace UUID")
    identifier: str = Field(description="Project uppercase identifier slug (e.g. KAN)")
    name: str = Field(description="Project human-readable display name")
    icon_type: Literal["letters", "emoji", "image"] = Field(
        default="letters",
        description="Project icon mode ('letters', 'emoji', or 'image')",
    )
    icon_emoji: str | None = Field(
        default=None,
        description="Single grapheme emoji when icon_type is 'emoji'",
    )
    icon_url: str | None = Field(
        default=None,
        description="Cache-busted icon endpoint URL when icon_type is 'image'",
    )
    is_project_admin: bool = Field(
        default=False,
        description="Whether the caller holds ADMIN capability on this project",
    )
    modules_enabled: bool = Field(
        default=True,
        description="Effective modules feature state for quick navigation filtering",
    )
    is_benchmark_fixture: bool = Field(
        default=False,
        description="Whether this project is marked as a benchmark fixture",
    )
    feature_overrides: dict[str, bool] = Field(
        default_factory=dict,
        description="Explicit per-project feature overrides (absent keys inherit workspace)",
    )
    effective_features: ProjectEffectiveFeatures = Field(
        default_factory=ProjectEffectiveFeatures,
        description="Computed effective project features without N+1 fetches",
    )


class ProjectAutocompleteResponse(BaseModel):
    """Response payload for ``GET /api/v1/projects/autocomplete``."""

    model_config = ConfigDict(extra="forbid")

    items: list[ProjectAutocompleteItem] = Field(
        description="Matching projects visible to the calling principal"
    )
    has_more: bool = Field(
        description="Whether additional matching projects exist beyond the returned items"
    )
    total_count: int = Field(
        description="Total number of matching projects visible to the calling principal"
    )
