# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Typed Pydantic v2 schemas for Workspace & Project Feature Toggles (KAN-602).

Core Invariant:
    ``issues`` (Work Items list view, creation, detail drawer, search, comments)
    is ALWAYS enabled (`True`) and cannot be disabled (`422` if passed as `False`).
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

WORKSPACE_SCOPED_FEATURE_KEYS: Final[tuple[str, ...]] = (
    "drafts",
    "workspace_stickies",
    "workspace_wiki",
)

PROJECT_SCOPED_FEATURE_KEYS: Final[tuple[str, ...]] = (
    "board",
    "table",
    "calendar",
    "timeline",
    "cycles",
    "modules",
    "project_stickies",
    "project_docs",
    "analytics",
    "saved_views",
)

ALL_TOGGLEABLE_FEATURE_KEYS: Final[tuple[str, ...]] = (
    *WORKSPACE_SCOPED_FEATURE_KEYS,
    *PROJECT_SCOPED_FEATURE_KEYS,
)

WorkspaceScopedFeatureKey = Literal[
    "drafts",
    "workspace_stickies",
    "workspace_wiki",
]

ProjectFeatureKey = Literal[
    "board",
    "table",
    "calendar",
    "timeline",
    "cycles",
    "modules",
    "project_stickies",
    "project_docs",
    "analytics",
    "saved_views",
]

ToggleableFeatureKey = Literal[
    "drafts",
    "workspace_stickies",
    "workspace_wiki",
    "board",
    "table",
    "calendar",
    "timeline",
    "cycles",
    "modules",
    "project_stickies",
    "project_docs",
    "analytics",
    "saved_views",
]


class WorkspaceFeatures(BaseModel):
    """Canonical workspace feature toggle map (3 workspace tools + 10 project defaults)."""

    model_config = ConfigDict(extra="forbid")

    issues: Literal[True] = Field(
        default=True,
        description="Core Work Items (Issues) feature - always enabled",
    )
    drafts: bool = Field(default=True, description="Enable Workspace Drafts view")
    workspace_stickies: bool = Field(default=True, description="Enable Workspace Stickies board")
    workspace_wiki: bool = Field(default=True, description="Enable Workspace Wiki documentation")
    board: bool = Field(default=True, description="Default enablement for Project Kanban Board")
    table: bool = Field(default=True, description="Default enablement for Project Table layout")
    calendar: bool = Field(
        default=True, description="Default enablement for Project Calendar layout"
    )
    timeline: bool = Field(
        default=True, description="Default enablement for Project Timeline layout"
    )
    cycles: bool = Field(default=True, description="Default enablement for Project Cycles")
    modules: bool = Field(default=True, description="Default enablement for Project Modules")
    project_stickies: bool = Field(
        default=True, description="Default enablement for Project Stickies"
    )
    project_docs: bool = Field(default=True, description="Default enablement for Project Docs")
    analytics: bool = Field(
        default=True, description="Default enablement for Project Flow Analytics"
    )
    saved_views: bool = Field(
        default=True, description="Default enablement for Project Saved Views"
    )


class WorkspaceFeaturesPatch(BaseModel):
    """Partial update payload for workspace feature toggles."""

    model_config = ConfigDict(extra="forbid")

    issues: bool | None = Field(
        default=None,
        description="Core Work Items (Issues) feature - rejects false with 422",
    )
    drafts: bool | None = None
    workspace_stickies: bool | None = None
    workspace_wiki: bool | None = None
    board: bool | None = None
    table: bool | None = None
    calendar: bool | None = None
    timeline: bool | None = None
    cycles: bool | None = None
    modules: bool | None = None
    project_stickies: bool | None = None
    project_docs: bool | None = None
    analytics: bool | None = None
    saved_views: bool | None = None

    @field_validator("issues")
    @classmethod
    def _validate_issues_always_true(cls, val: bool | None) -> bool | None:  # noqa: FBT001
        """Reject disabling the core Work Items (issues) feature."""
        if val is False:
            msg = "Core feature 'issues' is always enabled and cannot be disabled."
            raise ValueError(msg)
        return val


class ProjectEffectiveFeatures(BaseModel):
    """Computed effective feature flags for a project (override ?? workspace default)."""

    model_config = ConfigDict(extra="forbid")

    issues: Literal[True] = Field(
        default=True,
        description="Core Work Items (Issues) feature - always enabled",
    )
    board: bool = Field(default=True, description="Whether Kanban Board layout is enabled")
    table: bool = Field(default=True, description="Whether Table layout is enabled")
    calendar: bool = Field(default=True, description="Whether Calendar layout is enabled")
    timeline: bool = Field(default=True, description="Whether Timeline layout is enabled")
    cycles: bool = Field(default=True, description="Whether Cycles planning is enabled")
    modules: bool = Field(default=True, description="Whether Modules grouping is enabled")
    project_stickies: bool = Field(default=True, description="Whether Project Stickies are enabled")
    project_docs: bool = Field(default=True, description="Whether Project Docs are enabled")
    analytics: bool = Field(default=True, description="Whether Flow Analytics are enabled")
    saved_views: bool = Field(default=True, description="Whether Saved Views are enabled")


class ProjectFeatureOverridesPatch(BaseModel):
    """Per-project feature override update payload (`null` clears override to inherit workspace)."""

    model_config = ConfigDict(extra="forbid")

    issues: bool | None = Field(
        default=None,
        description="Core Work Items (Issues) feature - rejects false with 422",
    )
    board: bool | None = None
    table: bool | None = None
    calendar: bool | None = None
    timeline: bool | None = None
    cycles: bool | None = None
    modules: bool | None = None
    project_stickies: bool | None = None
    project_docs: bool | None = None
    analytics: bool | None = None
    saved_views: bool | None = None

    @field_validator("issues")
    @classmethod
    def _validate_issues_always_true(cls, val: bool | None) -> bool | None:  # noqa: FBT001
        """Reject disabling the core Work Items (issues) feature."""
        if val is False:
            msg = "Core feature 'issues' is always enabled and cannot be disabled."
            raise ValueError(msg)
        return val
