# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Granular RBAC 30-permission engine, multi-role label evaluation, and enforcement.

(KB-GRANULAR-RBAC, KAN-83).
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import select, text

from database.models import (
    Principal,
    PrincipalGroupClosure,
    PrincipalRoleLabel,
    RbacRoleModel,
    RbacRolePermission,
    ResourceAclEntry,
    RoleBinding,
)
from kanban.api.problems import ProblemException, not_found
from kanban.security.permissions import (
    Capability,
    _check_boundary_project_allowlist,
    _check_ephemeral_confinement,
)

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext


class GranularPermission(StrEnum):
    """Canonical 30 granular permission keys across workspace, issue, and field tiers."""

    # Workspace Tier (8)
    WORKSPACE_CREATE = "workspace:create"
    WORKSPACE_EDIT_SETTINGS = "workspace:edit_settings"
    WORKSPACE_MANAGE_MEMBERS = "workspace:manage_members"
    WORKSPACE_MANAGE_GROUPS = "workspace:manage_groups"
    WORKSPACE_CREATE_ROLE = "workspace:create_role"
    WORKSPACE_CREATE_PROJECT = "workspace:create_project"
    WORKSPACE_MANAGE_TRASH = "workspace:manage_trash"
    WORKSPACE_MANAGE_MCP_KEYS = "workspace:manage_mcp_keys"

    # Issue Tier (10)
    ISSUE_CREATE = "issue:create"
    ISSUE_VIEW = "issue:view"
    ISSUE_COMMENT = "issue:comment"
    ISSUE_TRANSITION = "issue:transition"
    ISSUE_MOVE_RANK = "issue:move_rank"
    ISSUE_LINK = "issue:link"
    ISSUE_COPY = "issue:copy"
    ISSUE_ARCHIVE = "issue:archive"
    ISSUE_DELETE = "issue:delete"
    ISSUE_MANAGE_ACL = "issue:manage_acl"

    # Field Tier (12)
    FIELD_MODIFY_SUMMARY = "field:modify_summary"
    FIELD_MODIFY_DESCRIPTION = "field:modify_description"
    FIELD_MODIFY_STATE = "field:modify_state"
    FIELD_MODIFY_PRIORITY = "field:modify_priority"
    FIELD_MODIFY_ASSIGNEES = "field:modify_assignees"
    FIELD_MODIFY_LABELS = "field:modify_labels"
    FIELD_MODIFY_DATES = "field:modify_dates"
    FIELD_MODIFY_CYCLE = "field:modify_cycle"
    FIELD_MODIFY_MODULES = "field:modify_modules"
    FIELD_MODIFY_PARENT = "field:modify_parent"
    FIELD_MODIFY_CUSTOM_FIELDS = "field:modify_custom_fields"
    FIELD_ATTACH_FILES = "field:attach_files"


WORKSPACE_PERMISSIONS: frozenset[str] = frozenset(
    {
        GranularPermission.WORKSPACE_CREATE.value,
        GranularPermission.WORKSPACE_EDIT_SETTINGS.value,
        GranularPermission.WORKSPACE_MANAGE_MEMBERS.value,
        GranularPermission.WORKSPACE_MANAGE_GROUPS.value,
        GranularPermission.WORKSPACE_CREATE_ROLE.value,
        GranularPermission.WORKSPACE_CREATE_PROJECT.value,
        GranularPermission.WORKSPACE_MANAGE_TRASH.value,
        GranularPermission.WORKSPACE_MANAGE_MCP_KEYS.value,
    }
)

ISSUE_PERMISSIONS: frozenset[str] = frozenset(
    {
        GranularPermission.ISSUE_CREATE.value,
        GranularPermission.ISSUE_VIEW.value,
        GranularPermission.ISSUE_COMMENT.value,
        GranularPermission.ISSUE_TRANSITION.value,
        GranularPermission.ISSUE_MOVE_RANK.value,
        GranularPermission.ISSUE_LINK.value,
        GranularPermission.ISSUE_COPY.value,
        GranularPermission.ISSUE_ARCHIVE.value,
        GranularPermission.ISSUE_DELETE.value,
        GranularPermission.ISSUE_MANAGE_ACL.value,
    }
)

FIELD_PERMISSIONS: frozenset[str] = frozenset(
    {
        GranularPermission.FIELD_MODIFY_SUMMARY.value,
        GranularPermission.FIELD_MODIFY_DESCRIPTION.value,
        GranularPermission.FIELD_MODIFY_STATE.value,
        GranularPermission.FIELD_MODIFY_PRIORITY.value,
        GranularPermission.FIELD_MODIFY_ASSIGNEES.value,
        GranularPermission.FIELD_MODIFY_LABELS.value,
        GranularPermission.FIELD_MODIFY_DATES.value,
        GranularPermission.FIELD_MODIFY_CYCLE.value,
        GranularPermission.FIELD_MODIFY_MODULES.value,
        GranularPermission.FIELD_MODIFY_PARENT.value,
        GranularPermission.FIELD_MODIFY_CUSTOM_FIELDS.value,
        GranularPermission.FIELD_ATTACH_FILES.value,
    }
)

ALL_PERMISSIONS: frozenset[str] = WORKSPACE_PERMISSIONS | ISSUE_PERMISSIONS | FIELD_PERMISSIONS

# Map field permissions to issue response editable_field property names
FIELD_PERMISSION_PROPERTY_MAP: dict[str, str] = {
    GranularPermission.FIELD_MODIFY_SUMMARY.value: "summary",
    GranularPermission.FIELD_MODIFY_DESCRIPTION.value: "description",
    GranularPermission.FIELD_MODIFY_STATE.value: "state",
    GranularPermission.FIELD_MODIFY_PRIORITY.value: "priority",
    GranularPermission.FIELD_MODIFY_ASSIGNEES.value: "assignees",
    GranularPermission.FIELD_MODIFY_LABELS.value: "labels",
    GranularPermission.FIELD_MODIFY_DATES.value: "dates",
    GranularPermission.FIELD_MODIFY_CYCLE.value: "cycle",
    GranularPermission.FIELD_MODIFY_MODULES.value: "modules",
    GranularPermission.FIELD_MODIFY_PARENT.value: "parent",
    GranularPermission.FIELD_MODIFY_CUSTOM_FIELDS.value: "custom_fields",
    GranularPermission.FIELD_ATTACH_FILES.value: "attachments",
}

DEFAULT_BUILTIN_ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "SERVER_ADMIN": ALL_PERMISSIONS,
    "system-admin": ALL_PERMISSIONS,
    "WORKSPACE_ADMIN": ALL_PERMISSIONS - {GranularPermission.WORKSPACE_CREATE.value},
    "workspace-admin": ALL_PERMISSIONS - {GranularPermission.WORKSPACE_CREATE.value},
    "PROJECT_ADMIN": ISSUE_PERMISSIONS | FIELD_PERMISSIONS,
    "project-admin": ISSUE_PERMISSIONS | FIELD_PERMISSIONS,
    "WORKSPACE_MEMBER": frozenset(
        {
            GranularPermission.ISSUE_CREATE.value,
            GranularPermission.ISSUE_VIEW.value,
            GranularPermission.ISSUE_COMMENT.value,
            GranularPermission.ISSUE_TRANSITION.value,
            GranularPermission.ISSUE_MOVE_RANK.value,
            GranularPermission.ISSUE_LINK.value,
            GranularPermission.ISSUE_COPY.value,
        }
    )
    | FIELD_PERMISSIONS,
    "MEMBER": frozenset(
        {
            GranularPermission.ISSUE_CREATE.value,
            GranularPermission.ISSUE_VIEW.value,
            GranularPermission.ISSUE_COMMENT.value,
            GranularPermission.ISSUE_TRANSITION.value,
            GranularPermission.ISSUE_MOVE_RANK.value,
            GranularPermission.ISSUE_LINK.value,
            GranularPermission.ISSUE_COPY.value,
        }
    )
    | FIELD_PERMISSIONS,
    "users": frozenset(
        {
            GranularPermission.ISSUE_CREATE.value,
            GranularPermission.ISSUE_VIEW.value,
            GranularPermission.ISSUE_COMMENT.value,
            GranularPermission.ISSUE_TRANSITION.value,
            GranularPermission.ISSUE_MOVE_RANK.value,
            GranularPermission.ISSUE_LINK.value,
            GranularPermission.ISSUE_COPY.value,
        }
    )
    | FIELD_PERMISSIONS,
    "VIEWER": frozenset(
        {
            GranularPermission.ISSUE_VIEW.value,
            GranularPermission.ISSUE_COMMENT.value,
        }
    ),
    "viewer": frozenset(
        {
            GranularPermission.ISSUE_VIEW.value,
            GranularPermission.ISSUE_COMMENT.value,
        }
    ),
    "WORKSPACE_GUEST": frozenset(
        {
            GranularPermission.ISSUE_VIEW.value,
        }
    ),
    "guest": frozenset(
        {
            GranularPermission.ISSUE_VIEW.value,
        }
    ),
}

RESERVED_BUILTIN_ROLE_SLUGS: frozenset[str] = frozenset(
    {*(k.lower() for k in DEFAULT_BUILTIN_ROLE_PERMISSIONS), "server-admin", "system_admin"}
)


async def _is_principal_active(session: AsyncSession, principal_id: uuid.UUID) -> bool:
    stmt = select(Principal.status).where(Principal.id == principal_id)
    status = (await session.execute(stmt)).scalar_one_or_none()
    return status == "ACTIVE"


async def _get_principal_closure_ids(
    session: AsyncSession,
    principal_id: uuid.UUID,
) -> set[uuid.UUID]:
    subq = select(PrincipalGroupClosure.ancestor_group_id).where(
        PrincipalGroupClosure.member_id == principal_id
    )
    ancestors = (await session.execute(subq)).scalars().all()
    return {principal_id, *ancestors}


def _capability_mask_to_granular_permissions(mask: int) -> set[str]:
    """Map a Capability bitmask to the corresponding granular permission keys."""
    perms: set[str] = set()
    if mask & Capability.VIEW:
        perms.add(GranularPermission.ISSUE_VIEW.value)
    if mask & Capability.COMMENT:
        perms.add(GranularPermission.ISSUE_COMMENT.value)
    if mask & Capability.EDIT:
        perms |= FIELD_PERMISSIONS | {
            GranularPermission.ISSUE_CREATE.value,
            GranularPermission.ISSUE_MOVE_RANK.value,
            GranularPermission.ISSUE_COPY.value,
        }
    if mask & Capability.TRANSITION:
        perms |= {
            GranularPermission.ISSUE_TRANSITION.value,
            GranularPermission.FIELD_MODIFY_STATE.value,
        }
    if mask & Capability.LINK:
        perms.add(GranularPermission.ISSUE_LINK.value)
    if mask & Capability.SHARE:
        perms.add(GranularPermission.ISSUE_MANAGE_ACL.value)
    if mask & Capability.DELETE:
        perms |= {
            GranularPermission.ISSUE_DELETE.value,
            GranularPermission.ISSUE_ARCHIVE.value,
        }
    return perms


async def _evaluate_single_principal_permissions(  # noqa: C901, PLR0912
    session: AsyncSession,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    object_id: uuid.UUID | None = None,
) -> set[str]:
    """Resolve effective granular permissions for a single principal (ALLOW union minus DENY)."""
    if not await _is_principal_active(session, principal_id):
        return set()

    pset = await _get_principal_closure_ids(session, principal_id)
    granted: set[str] = set()
    denied: set[str] = set()

    # 1. System role bindings
    rb_stmt = select(RoleBinding).where(
        RoleBinding.principal_id.in_(pset),
        RoleBinding.workspace_id == workspace_id,
    )
    role_bindings = (await session.execute(rb_stmt)).scalars().all()

    for rb in role_bindings:
        role_str = str(rb.role.value if hasattr(rb.role, "value") else rb.role)
        if role_str == "SERVER_ADMIN":
            granted = set(ALL_PERMISSIONS)
        elif role_str == "WORKSPACE_ADMIN":
            granted |= DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_ADMIN"]
        elif role_str == "PROJECT_ADMIN":
            if rb.project_id is None or rb.project_id == project_id:
                granted |= DEFAULT_BUILTIN_ROLE_PERMISSIONS["PROJECT_ADMIN"]
        elif role_str in ("WORKSPACE_MEMBER", "MEMBER"):
            if rb.project_id is None or rb.project_id == project_id:
                granted |= DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_MEMBER"]
        elif role_str == "VIEWER":
            if rb.project_id is None or rb.project_id == project_id:
                granted |= DEFAULT_BUILTIN_ROLE_PERMISSIONS["VIEWER"]
        elif role_str == "WORKSPACE_GUEST":
            granted |= DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_GUEST"]

    prl_scope = (
        PrincipalRoleLabel.project_id.is_(None)
        if project_id is None
        else (
            PrincipalRoleLabel.project_id.is_(None) | (PrincipalRoleLabel.project_id == project_id)
        )
    )
    role_perm_scope = (
        RbacRolePermission.project_id.is_(None)
        if project_id is None
        else (
            RbacRolePermission.project_id.is_(None) | (RbacRolePermission.project_id == project_id)
        )
    )

    # 2. Custom role permissions (ALLOW and explicit DENY) via principal_role_labels
    prl_stmt = (
        select(RbacRolePermission.permission_key, RbacRolePermission.effect)
        .select_from(PrincipalRoleLabel)
        .join(RbacRoleModel, RbacRoleModel.id == PrincipalRoleLabel.role_id)
        .join(RbacRolePermission, RbacRolePermission.role_id == RbacRoleModel.id)
        .where(
            PrincipalRoleLabel.principal_id.in_(pset),
            PrincipalRoleLabel.workspace_id == workspace_id,
            prl_scope,
            RbacRolePermission.effect.in_(("ALLOW", "DENY")),
            role_perm_scope,
        )
    )
    for perm_key, effect in (await session.execute(prl_stmt)).all():
        if effect == "ALLOW":
            granted.add(perm_key)
        elif effect == "DENY":
            denied.add(perm_key)

    # 3. Direct role labels (including built-ins attached via label)
    label_roles_stmt = (
        select(RbacRoleModel)
        .join(PrincipalRoleLabel, PrincipalRoleLabel.role_id == RbacRoleModel.id)
        .where(
            PrincipalRoleLabel.principal_id.in_(pset),
            PrincipalRoleLabel.workspace_id == workspace_id,
            prl_scope,
        )
    )
    for role_obj in (await session.execute(label_roles_stmt)).scalars().all():
        if not role_obj.is_system:
            continue
        if role_obj.slug in DEFAULT_BUILTIN_ROLE_PERMISSIONS:
            granted |= DEFAULT_BUILTIN_ROLE_PERMISSIONS[role_obj.slug]
        if role_obj.system_role in DEFAULT_BUILTIN_ROLE_PERMISSIONS:
            granted |= DEFAULT_BUILTIN_ROLE_PERMISSIONS[role_obj.system_role]

    # 4. Direct resource ACL entries on target project or object (ALLOW union, DENY subtracted)
    acl_targets = [tid for tid in (project_id, object_id) if tid is not None]
    if acl_targets:
        acl_stmt = select(ResourceAclEntry.capability_mask, ResourceAclEntry.effect).where(
            ResourceAclEntry.workspace_id == workspace_id,
            ResourceAclEntry.principal_id.in_(pset),
            ResourceAclEntry.object_id.in_(acl_targets),
        )
        allow_mask = 0
        deny_mask = 0
        for mask_val, effect_val in (await session.execute(acl_stmt)).all():
            if effect_val == "ALLOW":
                allow_mask |= int(mask_val)
            elif effect_val == "DENY":
                deny_mask |= int(mask_val)
        eff_mask = allow_mask & (~deny_mask)
        granted |= _capability_mask_to_granular_permissions(eff_mask)
        denied |= _capability_mask_to_granular_permissions(deny_mask)

    return granted - denied


_WRITE_EXCLUDED_ISSUE_PERMISSIONS: frozenset[str] = frozenset(
    {
        GranularPermission.ISSUE_DELETE.value,
        GranularPermission.ISSUE_ARCHIVE.value,
        GranularPermission.ISSUE_MANAGE_ACL.value,
    }
)


def _filter_permissions_by_token_scope(
    permissions: set[str],
    token_scopes: tuple[str, ...],
) -> set[str]:
    """Narrow permissions if token scopes restrict access (fail closed on empty scopes)."""
    if not token_scopes:
        return set()

    if "session" in token_scopes or "admin:destructive" in token_scopes:
        return permissions

    filtered = set()
    has_read = (
        "read" in token_scopes
        or "realtime" in token_scopes
        or "agent:read" in token_scopes
        or "docs:read" in token_scopes
    )
    has_write = (
        "write" in token_scopes or "agent:write" in token_scopes or "docs:write" in token_scopes
    )
    has_comment = "comment" in token_scopes
    has_share = "share" in token_scopes
    has_admin_write = "admin:write" in token_scopes

    for perm in permissions:
        if has_read and perm == GranularPermission.ISSUE_VIEW.value:
            filtered.add(perm)
        if has_comment and perm in (
            GranularPermission.ISSUE_VIEW.value,
            GranularPermission.ISSUE_COMMENT.value,
        ):
            filtered.add(perm)
        if has_write and (
            (perm in ISSUE_PERMISSIONS and perm not in _WRITE_EXCLUDED_ISSUE_PERMISSIONS)
            or perm in FIELD_PERMISSIONS
        ):
            filtered.add(perm)
        if has_share and perm in (
            GranularPermission.ISSUE_VIEW.value,
            GranularPermission.ISSUE_MANAGE_ACL.value,
        ):
            filtered.add(perm)
        if has_admin_write and perm != GranularPermission.ISSUE_DELETE.value:
            filtered.add(perm)

    return filtered


def _filter_permissions_by_boundary(
    permissions: set[str],
    credential_boundary: object | None,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> set[str]:
    """Narrow permissions by credential boundary allowlists and capability bitmask."""
    if credential_boundary is None:
        return permissions

    if workspace_id is not None:
        allows_ws = getattr(credential_boundary, "allows_workspace", None)
        if callable(allows_ws) and not allows_ws(workspace_id):
            return set()

    if project_id is not None:
        allows_proj = getattr(credential_boundary, "allows_project", None)
        if callable(allows_proj) and not allows_proj(project_id):
            return set()

    mask = getattr(credential_boundary, "capability_mask", None)
    if mask is None:
        return permissions & ALL_PERMISSIONS

    filtered = set()
    for perm in permissions:
        if (
            (perm == GranularPermission.ISSUE_VIEW.value and (mask & Capability.VIEW))
            or (perm == GranularPermission.ISSUE_COMMENT.value and (mask & Capability.COMMENT))
            or (
                (
                    perm in FIELD_PERMISSIONS
                    or perm
                    in (
                        GranularPermission.ISSUE_CREATE.value,
                        GranularPermission.ISSUE_MOVE_RANK.value,
                        GranularPermission.ISSUE_COPY.value,
                    )
                )
                and (mask & Capability.EDIT)
            )
            or (
                perm == GranularPermission.ISSUE_TRANSITION.value and (mask & Capability.TRANSITION)
            )
            or (perm == GranularPermission.ISSUE_LINK.value and (mask & Capability.LINK))
            or (perm == GranularPermission.ISSUE_MANAGE_ACL.value and (mask & Capability.SHARE))
            or (
                perm
                in (
                    GranularPermission.ISSUE_DELETE.value,
                    GranularPermission.ISSUE_ARCHIVE.value,
                )
                and (mask & Capability.DELETE)
            )
            or (perm in WORKSPACE_PERMISSIONS and (mask & Capability.ADMIN))
        ):
            filtered.add(perm)

    return filtered


async def _passes_active_principals(
    session: AsyncSession,
    caller: PrincipalContext,
) -> bool:
    """Verify human and optional delegated OBO agent principals are ACTIVE."""
    if not await _is_principal_active(session, caller.principal_id):
        return False
    return caller.agent_principal_id is None or await _is_principal_active(
        session, caller.agent_principal_id
    )


async def _passes_ephemeral_scope(
    session: AsyncSession,
    ephemeral_project_id: uuid.UUID,
    project_id: uuid.UUID | None,
    object_id: uuid.UUID | None,
) -> bool:
    """Enforce ephemeral script token confinement to a single project."""
    if project_id is not None and project_id != ephemeral_project_id:
        return False
    if object_id is not None:
        return await _check_ephemeral_confinement(session, ephemeral_project_id, object_id)
    return project_id is not None


async def _passes_boundary_scope(
    session: AsyncSession,
    boundary: object,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    object_id: uuid.UUID | None,
) -> bool:
    """Enforce CredentialBoundary workspace and project allowlists."""
    allows_ws = getattr(boundary, "allows_workspace", None)
    if callable(allows_ws) and not allows_ws(workspace_id):
        return False
    allows_proj = getattr(boundary, "allows_project", None)
    if project_id is not None and callable(allows_proj) and not allows_proj(project_id):
        return False
    if object_id is not None:
        return await _check_boundary_project_allowlist(session, boundary, object_id)
    return True


async def _passes_ephemeral_and_boundary_scope(
    session: AsyncSession,
    caller: PrincipalContext,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    object_id: uuid.UUID | None,
) -> bool:
    """Enforce active status, ephemeral project confinement, and CredentialBoundary allowlists."""
    if not await _passes_active_principals(session, caller):
        return False
    if caller.ephemeral_project_id is not None and not await _passes_ephemeral_scope(
        session, caller.ephemeral_project_id, project_id, object_id
    ):
        return False
    if caller.credential_boundary is not None:
        return await _passes_boundary_scope(
            session, caller.credential_boundary, workspace_id, project_id, object_id
        )
    return True


async def evaluate_granular_permissions(
    session: AsyncSession,
    caller: PrincipalContext,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    object_id: uuid.UUID | None = None,
) -> set[str]:
    """Evaluate full additive union of granular permissions for caller context."""
    if not await _passes_ephemeral_and_boundary_scope(
        session, caller, workspace_id, project_id, object_id
    ):
        return set()

    # 1. Base human permissions (SERVER_ADMIN starts with ALL_PERMISSIONS before narrowing)
    is_server_admin = bool(getattr(caller, "is_server_admin", False))
    if not is_server_admin:
        try:
            stmt = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            res = await session.execute(stmt)
            is_server_admin = bool(res.scalar_one())
        except Exception:  # noqa: BLE001
            is_server_admin = False

    if is_server_admin:
        perms = set(ALL_PERMISSIONS)
    else:
        perms = await _evaluate_single_principal_permissions(
            session, caller.principal_id, workspace_id, project_id, object_id
        )

    # 2. OBO Delegated Agent intersection (also constrains SERVER_ADMIN delegations)
    if caller.agent_principal_id is not None:
        agent_perms = await _evaluate_single_principal_permissions(
            session, caller.agent_principal_id, workspace_id, project_id, object_id
        )
        perms = perms & agent_perms

    # 3. Unconditionally enforce token scope and credential boundary narrowing
    perms = _filter_permissions_by_token_scope(perms, caller.token_scopes)
    perms = _filter_permissions_by_boundary(
        perms, caller.credential_boundary, workspace_id=workspace_id, project_id=project_id
    )

    if caller.ephemeral_project_id is not None or (
        caller.credential_boundary is not None
        and getattr(caller.credential_boundary, "scope_tier", None) == "project"
    ):
        perms -= WORKSPACE_PERMISSIONS

    return perms


async def require_permissions(  # noqa: PLR0913, PLR0917
    session: AsyncSession,
    caller: PrincipalContext,
    workspace_id: uuid.UUID,
    required: set[str] | str,
    project_id: uuid.UUID | None = None,
    object_readable: bool = True,  # noqa: FBT001, FBT002
    object_id: uuid.UUID | None = None,
    error_code: str = "INSUFFICIENT_PERMISSION",
) -> set[str]:
    """Enforce required granular permissions with S3.4 anti-enumeration 404 discipline."""
    req_set = {required} if isinstance(required, str) else set(required)

    if not object_readable:
        not_found()

    perms = await evaluate_granular_permissions(
        session, caller, workspace_id, project_id, object_id
    )
    missing = req_set - perms

    if missing:
        if GranularPermission.ISSUE_VIEW.value in missing:
            not_found()

        missing_list = sorted(missing)
        raise ProblemException(
            code=error_code,
            status=403,
            title="Insufficient Permission"
            if error_code == "INSUFFICIENT_PERMISSION"
            else "Insufficient Capability",
            detail=f"Missing required permission(s): {', '.join(missing_list)}",
            extra={"missing_permissions": missing_list},
        )

    return perms
