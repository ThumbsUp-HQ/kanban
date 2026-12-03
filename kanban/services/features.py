# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Workspace & Project Feature Toggle resolution and enforcement helpers (KAN-602).

Inheritance contract:
    ``effective[k] = override[k] if k in overrides else workspace_features[k]``
    ``effective['issues'] == True`` (immutable core invariant).

Non-destructive contract:
    Disabling a feature hides menus/routes and blocks feature endpoints with
    ``404 FEATURE_DISABLED`` without deleting underlying entities. Re-enabling
    immediately restores visibility.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select

from database.models.workspace_settings import WorkspaceSettings
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.features import (
    ALL_TOGGLEABLE_FEATURE_KEYS,
    PROJECT_SCOPED_FEATURE_KEYS,
    ProjectEffectiveFeatures,
    ProjectFeatureOverridesPatch,
    WorkspaceFeatures,
    WorkspaceFeaturesPatch,
)

if TYPE_CHECKING:
    import uuid
    from collections.abc import Mapping

    from sqlalchemy.ext.asyncio import AsyncSession

    from database.models.projects import Project

FEATURE_DISABLED_CODE: Final[str] = "FEATURE_DISABLED"

DEFAULT_WORKSPACE_FEATURES_DICT: Final[dict[str, bool]] = dict.fromkeys(
    ALL_TOGGLEABLE_FEATURE_KEYS, True
)


def parse_workspace_features(raw: Mapping[str, Any] | None) -> WorkspaceFeatures:
    """Normalize persisted JSONB dict into typed ``WorkspaceFeatures`` (defaults to True)."""
    merged: dict[str, Any] = {"issues": True}
    for key in ALL_TOGGLEABLE_FEATURE_KEYS:
        val = raw.get(key) if isinstance(raw, dict) else None
        merged[key] = val if isinstance(val, bool) else True
    return WorkspaceFeatures(**merged)


def workspace_features_to_json(features: WorkspaceFeatures) -> dict[str, bool]:
    """Serialize ``WorkspaceFeatures`` into the 13-key JSONB persistence dictionary."""
    dumped = features.model_dump()
    return {key: bool(dumped.get(key, True)) for key in ALL_TOGGLEABLE_FEATURE_KEYS}


def apply_workspace_features_patch(
    current_raw: Mapping[str, Any] | None,
    patch: WorkspaceFeaturesPatch,
) -> dict[str, bool]:
    """Merge ``WorkspaceFeaturesPatch`` onto current workspace features JSONB dictionary."""
    current = workspace_features_to_json(parse_workspace_features(current_raw))
    for key in ALL_TOGGLEABLE_FEATURE_KEYS:
        if key in patch.model_fields_set:
            val = getattr(patch, key)
            if isinstance(val, bool):
                current[key] = val
    return current


def normalize_project_overrides(raw: Mapping[str, Any] | None) -> dict[str, bool]:
    """Return clean per-project overrides containing only explicit boolean project keys."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, bool] = {}
    for key in PROJECT_SCOPED_FEATURE_KEYS:
        val = raw.get(key)
        if isinstance(val, bool):
            out[key] = val
    return out


def apply_project_overrides_patch(
    current_raw: Mapping[str, Any] | None,
    patch: ProjectFeatureOverridesPatch,
) -> dict[str, bool]:
    """Apply tri-state overrides patch (`True` | `False` | `None` -> delete key to inherit)."""
    current = normalize_project_overrides(current_raw)
    for key in PROJECT_SCOPED_FEATURE_KEYS:
        if key in patch.model_fields_set:
            val = getattr(patch, key)
            if val is None:
                current.pop(key, None)
            else:
                current[key] = bool(val)
    return current


def compute_effective_project_features(
    workspace_features: WorkspaceFeatures | Mapping[str, Any] | None,
    overrides_raw: Mapping[str, Any] | None,
    *,
    legacy_modules_enabled: bool | None = None,
) -> ProjectEffectiveFeatures:
    """Compute effective project features using ``override[k] if k in overrides else ws[k]``."""
    ws = (
        workspace_features
        if isinstance(workspace_features, WorkspaceFeatures)
        else parse_workspace_features(workspace_features)
    )
    ws_dump = ws.model_dump()
    overrides = normalize_project_overrides(overrides_raw)

    effective: dict[str, Any] = {"issues": True}
    for key in PROJECT_SCOPED_FEATURE_KEYS:
        if key in overrides:
            effective[key] = overrides[key]
        else:
            effective[key] = bool(ws_dump.get(key, True))

    if "modules" not in overrides and legacy_modules_enabled is False and ws.modules is True:
        effective["modules"] = False

    return ProjectEffectiveFeatures(**effective)


async def get_workspace_features(
    session: AsyncSession,
    workspace_id: uuid.UUID,
) -> WorkspaceFeatures:
    """Fetch ``WorkspaceFeatures`` for ``workspace_id`` (falls back to all-True if row absent)."""
    raw = (
        await session.execute(
            select(WorkspaceSettings.features_json).where(
                WorkspaceSettings.workspace_id == workspace_id
            )
        )
    ).scalar_one_or_none()
    return parse_workspace_features(raw)


async def get_project_effective_features(
    session: AsyncSession,
    project: Project,
    *,
    workspace_features: WorkspaceFeatures | None = None,
) -> ProjectEffectiveFeatures:
    """Compute ``ProjectEffectiveFeatures`` for ``project`` inside the active session."""
    ws_features = workspace_features or await get_workspace_features(session, project.workspace_id)
    return compute_effective_project_features(
        ws_features,
        getattr(project, "feature_overrides_json", None),
        legacy_modules_enabled=getattr(project, "modules_enabled", None),
    )


def raise_feature_disabled(detail: str, *, status: int = 404) -> None:
    """Raise canonical ``FEATURE_DISABLED`` RFC 7807 problem."""
    raise ProblemException(
        code=FEATURE_DISABLED_CODE,
        status=status,
        title="Feature Disabled",
        detail=detail,
    )


async def require_workspace_feature(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    feature: str,
    *,
    label: str | None = None,
    status: int = 404,
) -> None:
    """Ensure workspace-scoped feature is enabled, else raise ``FEATURE_DISABLED``."""
    if feature == "issues":
        return
    ws_features = await get_workspace_features(session, workspace_id)
    if not getattr(ws_features, feature, True):
        human = label or feature.replace("_", " ").capitalize()
        raise_feature_disabled(f"{human} is disabled for this workspace", status=status)


async def require_project_feature(
    session: AsyncSession,
    project: Project,
    feature: str,
    *,
    label: str | None = None,
    status: int = 404,
) -> None:
    """Ensure project-scoped feature is enabled, else raise ``FEATURE_DISABLED``."""
    if feature == "issues":
        return
    effective = await get_project_effective_features(session, project)
    if not getattr(effective, feature, True):
        human = label or feature.replace("_", " ").capitalize()
        raise_feature_disabled(f"{human} is disabled for this project", status=status)
