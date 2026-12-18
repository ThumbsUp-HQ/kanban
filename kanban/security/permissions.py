"""Capability bitmask evaluator and On-Behalf-Of (OBO) delegation logic (S3.2)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import text

from kanban.api.problems import ProblemException, not_found
from kanban.security.lemmas.primitives import (
    ORDERED_CAPABILITIES as _ORDERED_CAPABILITIES,
)
from kanban.security.lemmas.primitives import (
    SCOPE_CAPABILITY_MAP,
    Capability,
    capabilities_to_names,
    compute_effective_capabilities,
    parse_token_scope_mask,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext

__all__ = [
    "SCOPE_CAPABILITY_MAP",
    "Capability",
    "capabilities_to_names",
    "compute_effective_capabilities",
    "evaluate_capabilities",
    "parse_token_scope_mask",
    "require_capability",
]


async def _check_ephemeral_confinement(
    session: AsyncSession,
    ephemeral_project_id: uuid.UUID,
    object_id: uuid.UUID,
) -> bool:
    """Verify that the object is confined to the ephemeral project."""
    obj_stmt = text(
        "SELECT project_id, object_type FROM public.app_lookup_object_project_scope(:oid)"
    )
    obj_row = (await session.execute(obj_stmt, {"oid": object_id})).first()
    if obj_row is None:
        return False
    proj_id, obj_type = obj_row[0], obj_row[1]
    if str(obj_type) == "project":
        return bool(object_id == ephemeral_project_id)
    return bool(proj_id == ephemeral_project_id)


async def _check_boundary_project_allowlist(
    session: AsyncSession,
    boundary: object,
    object_id: uuid.UUID,
) -> bool:
    """Verify that the object is permitted under the boundary's project allowlist."""
    obj_stmt = text(
        "SELECT project_id, object_type FROM public.app_lookup_object_project_scope(:oid)"
    )
    obj_row = (await session.execute(obj_stmt, {"oid": object_id})).first()
    if obj_row is None:
        return False
    proj_id, obj_type = obj_row[0], obj_row[1]
    target_proj_id = object_id if str(obj_type) == "project" else proj_id
    allows_project_fn = getattr(boundary, "allows_project", None)
    is_project_scoped = (
        getattr(boundary, "scope_tier", None) == "project"
        or bool(getattr(boundary, "project_allowlist", None))
        or bool(getattr(boundary, "allowed_project_ids", None))
    )
    # Workspace-level objects (target_proj_id IS NULL: views, stickies, docs, pages,
    # workspaces, principals) are outside every project allowlist: fail closed.
    if target_proj_id is None and is_project_scoped:
        return False
    return not (
        target_proj_id is not None
        and callable(allows_project_fn)
        and not allows_project_fn(target_proj_id)
    )


async def _is_principal_active(
    session: AsyncSession,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
) -> bool:
    """Check whether a principal is ACTIVE and valid in workspace_id (including SERVER_ADMIN)."""
    stmt = text("SELECT public.app_is_active_effective_principal(:pid, :ws_id)")
    is_active = (
        await session.execute(stmt, {"pid": principal_id, "ws_id": workspace_id})
    ).scalar_one_or_none()
    return bool(is_active)


def _resolve_active_session_workspace_id(
    session: AsyncSession,
    principal_ctx: PrincipalContext,
) -> uuid.UUID:
    """Resolve active request workspace_id (preferring X-KB-Scope-Workspace bound on session)."""
    info = getattr(session, "info", None)
    if isinstance(info, dict):
        ws_val = info.get("workspace_id")
        if isinstance(ws_val, uuid.UUID):
            return ws_val
        scoped_val = info.get("scoped_workspace_id")
        if isinstance(scoped_val, uuid.UUID):
            return scoped_val
        rls_ctx = info.get("rls_context")
        rls_ws = getattr(rls_ctx, "workspace_id", None)
        if (
            isinstance(rls_ws, uuid.UUID)
            and rls_ws.int != 0
            and getattr(rls_ctx, "principal_id", None) == principal_ctx.principal_id
        ):
            return rls_ws
    return principal_ctx.workspace_id


async def _check_credential_boundary(
    session: AsyncSession,
    principal_ctx: PrincipalContext,
    object_id: uuid.UUID,
    active_ws_id: uuid.UUID,
) -> bool:
    """Verify CredentialBoundary workspace and project allowlists when present."""
    boundary = principal_ctx.credential_boundary
    if boundary is None:
        return True
    ws_allowlist = getattr(boundary, "workspace_allowlist", None)
    allows_ws_fn = getattr(boundary, "allows_workspace", None)
    if ws_allowlist and callable(allows_ws_fn) and not allows_ws_fn(active_ws_id):
        return False
    return await _check_boundary_project_allowlist(session, boundary, object_id)


async def evaluate_capabilities(  # noqa: PLR0911
    session: AsyncSession,
    principal_ctx: PrincipalContext,
    object_id: uuid.UUID,
) -> Capability:
    """Evaluate effective capabilities enforcing explicit-deny precedence and OBO intersection.

    S3.2:
    - Human or Autonomous Agent:
        EffectivePerms(u, r) = _principal_mask(u, r) & parse_token_scope_mask(token_scopes)
    - Delegated User Agent (OBO):
        EffectivePerms(a_obo(u), r) = (
            _principal_mask(u, r) & _principal_mask(a, r) & parse_token_scope_mask(t)
        )
    """
    active_ws_id = _resolve_active_session_workspace_id(session, principal_ctx)

    # 0. Enforce ephemeral project confinement if ephemeral_project_id is set
    if principal_ctx.ephemeral_project_id is not None and not await _check_ephemeral_confinement(
        session, principal_ctx.ephemeral_project_id, object_id
    ):
        return Capability.NONE

    # 0b. Enforce CredentialBoundary workspace and project allowlists
    if not await _check_credential_boundary(session, principal_ctx, object_id, active_ws_id):
        return Capability.NONE

    # 1. Verify human principal exists and is ACTIVE in target workspace
    if not await _is_principal_active(session, principal_ctx.principal_id, active_ws_id):
        return Capability.NONE

    # 2. If OBO delegated agent, verify agent principal exists and is ACTIVE in target workspace
    if principal_ctx.agent_principal_id is not None and not await _is_principal_active(
        session, principal_ctx.agent_principal_id, active_ws_id
    ):
        return Capability.NONE

    # 3. Helper to aggregate effective perms across principal + active group closure
    async def _principal_mask(p_id: uuid.UUID) -> Capability:
        stmt = text("SELECT public.app_eval_principal_era_mask(:pid, :ws_id, :oid)")
        raw_mask = (
            await session.execute(
                stmt,
                {
                    "pid": p_id,
                    "ws_id": active_ws_id,
                    "oid": object_id,
                },
            )
        ).scalar_one_or_none()
        return Capability(int(raw_mask or 0) & int(Capability.ALL))

    token_mask = parse_token_scope_mask(principal_ctx.token_scopes)
    if token_mask == Capability.NONE:
        return Capability.NONE

    human_mask = await _principal_mask(principal_ctx.principal_id)

    if principal_ctx.agent_principal_id is None:
        base_caps = Capability(human_mask & token_mask)
    else:
        agent_mask = await _principal_mask(principal_ctx.agent_principal_id)
        base_caps = Capability(human_mask & agent_mask & token_mask)

    if principal_ctx.credential_boundary is not None:
        return Capability(base_caps & principal_ctx.credential_boundary.capability_mask)
    return base_caps


async def require_capability(
    session: AsyncSession,
    principal_ctx: PrincipalContext,
    object_id: uuid.UUID,
    required: Capability,
) -> Capability:
    """Enforce required capability with S3.4 anti-enumeration 404 discipline.

    - If caller lacks VIEW: raises 404 NOT_FOUND (never 403, preventing object existence leaks).
    - If caller holds VIEW but lacks required: raises 403 INSUFFICIENT_CAPABILITY.
    - Returns effective capabilities for serializer reuse.
    """
    caps = await evaluate_capabilities(session, principal_ctx, object_id)

    if Capability.VIEW not in caps:
        not_found()

    if (caps & required) != required:
        missing_mask = required & ~caps
        missing_caps = [name for cap, name in _ORDERED_CAPABILITIES if cap in missing_mask]
        cap_names = ", ".join(missing_caps) if missing_caps else str(required)

        if missing_mask & (Capability.ADMIN | Capability.DELETE | Capability.SHARE):
            role_hint = "requires Project Admin, Workspace Admin, or Server Admin role"
        elif missing_mask & (
            Capability.EDIT | Capability.COMMENT | Capability.TRANSITION | Capability.LINK
        ):
            role_hint = (
                "requires Project Member, Project Admin, Workspace Admin, or Server Admin role"
            )
        elif missing_mask & Capability.VIEW:
            role_hint = (
                "requires Project Viewer, Project Member, Project Admin, "
                "Workspace Admin, or Server Admin role"
            )
        else:
            role_hint = "requires Project Admin, Workspace Admin, or Server Admin role"

        detail = f"Missing required capability: {cap_names} ({role_hint})."
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail=detail,
        )

    return caps
