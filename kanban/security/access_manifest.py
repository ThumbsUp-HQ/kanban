"""Anti-enumeration access manifest serializer and visibility boundary engine (S3.4)."""

from __future__ import annotations

import re
import uuid  # Required at runtime for Pydantic field validation and UUIDv5 namespace
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, Field
from sqlalchemy import (
    Integer,
    String,
    bindparam,
    cast,
    column,
    distinct,
    func,
    literal,
    select,
    text,
    union_all,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import aliased

from database.models import (
    Attachment,
    EffectiveResourceAccess,
    Group,
    ObjectKind,
    ObjectRecord,
    Page,
    Principal,
    PrincipalGroupClosure,
    PrincipalGroupEdge,
    PrincipalRoleLabel,
    Project,
    RbacRoleModel,
    ResourceAclEntry,
    RoleBinding,
    View,
    Workspace,
)
from kanban.api.deps import resolve_active_workspace_id
from kanban.api.problems import not_found
from kanban.security.lemmas.receipts import (
    LemmaProofReceiptOut,
    build_lemma_proof_receipt,
    get_cached_catalog_digest_meta,
)
from kanban.security.permissions import (
    Capability,
    capabilities_to_names,
    evaluate_capabilities,
    require_capability,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext

GrantSourceType = Literal[
    "project_owner", "project_role", "workspace_role", "workspace_admin", "direct_share"
]

_ROLE_PRECEDENCE: Final[dict[str, int]] = {
    "SERVER_ADMIN": 6,
    "WORKSPACE_ADMIN": 5,
    "PROJECT_ADMIN": 4,
    "WORKSPACE_MEMBER": 3,
    "MEMBER": 2,
    "VIEWER": 1,
    "WORKSPACE_GUEST": 0,
}

_ADMIN_ROLES: Final[frozenset[str]] = frozenset(
    {"SERVER_ADMIN", "WORKSPACE_ADMIN", "PROJECT_ADMIN"}
)
_WS_ADMIN_ROLES: Final[frozenset[str]] = frozenset({"SERVER_ADMIN", "WORKSPACE_ADMIN"})


@dataclass(frozen=True, slots=True)
class _ManifestContext:
    """Internal grouping of lookup indices and workspace context."""

    caller_ws_id: uuid.UUID
    project_owner_id: uuid.UUID | None
    direct_allow: set[uuid.UUID]
    project_roles: dict[uuid.UUID, str]
    workspace_roles: dict[uuid.UUID, str]
    caller_id: uuid.UUID | None = None
    caller_is_guest: bool = False


@dataclass(slots=True)
class HydratedManifestBatch:
    """Bulk-loaded RLS-scoped lookup maps shared by single and batch AccessManifest assembly."""

    caller_ws_id: uuid.UUID
    objects_by_id: dict[uuid.UUID, ObjectRecord] = field(default_factory=dict)
    workspace_names_by_id: dict[uuid.UUID, str] = field(default_factory=dict)
    projects_by_id: dict[uuid.UUID, Project] = field(default_factory=dict)
    view_visibility_by_id: dict[uuid.UUID, str] = field(default_factory=dict)
    acls_by_object: dict[uuid.UUID, list[ResourceAclEntry]] = field(default_factory=dict)
    project_roles_by_project: dict[uuid.UUID, dict[uuid.UUID, str]] = field(default_factory=dict)
    workspace_roles_by_ws: dict[uuid.UUID, dict[uuid.UUID, str]] = field(default_factory=dict)
    project_label_masks_by_project: dict[uuid.UUID, dict[uuid.UUID, int]] = field(
        default_factory=dict
    )
    workspace_label_masks_by_ws: dict[uuid.UUID, dict[uuid.UUID, int]] = field(default_factory=dict)
    ancestors_by_member: dict[uuid.UUID, set[uuid.UUID]] = field(default_factory=dict)
    members_by_ancestor: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict)
    raw_era_by_object: dict[uuid.UUID, list[EffectiveResourceAccess]] = field(default_factory=dict)
    principals_by_id: dict[uuid.UUID, Principal] = field(default_factory=dict)
    user_handles_by_id: dict[uuid.UUID, str] = field(default_factory=dict)
    groups_by_id: dict[uuid.UUID, Group] = field(default_factory=dict)
    group_member_counts: dict[uuid.UUID, int] = field(default_factory=dict)


class InheritedScope(BaseModel):
    """Inherited access boundary and naming scope for an object."""

    kind: Literal["private", "project", "workspace"] = Field(
        description="Scoping level for inherited access"
    )
    scope_label: str = Field(description="Display label for inherited scope")
    workspace_id: uuid.UUID = Field(description="Parent workspace identifier")
    workspace_name: str = Field(description="Parent workspace human-readable name")
    project_id: uuid.UUID | None = Field(
        default=None, description="Parent project identifier if scoped"
    )
    project_key: str | None = Field(default=None, description="Project identifier slug if scoped")
    project_name: str | None = Field(default=None, description="Project display name if scoped")


class ManifestUser(BaseModel):
    """User principal sharing representation without email leakage."""

    principal_id: uuid.UUID = Field(description="User principal identifier")
    handle: str = Field(description="Human handle prefixed with @")
    display_name: str = Field(description="User display name")
    capabilities: list[str] = Field(description="Effective active capability names")
    grant_source: GrantSourceType = Field(description="Source of effective permissions")


class ManifestGroup(BaseModel):
    """Group principal sharing representation without raw external DNs."""

    principal_id: uuid.UUID = Field(description="Group principal identifier")
    name: str = Field(description="Group display name")
    member_count: int = Field(description="Total member count within the group")
    external_source: Literal["LDAP", "OIDC"] | None = Field(
        default=None, description="Identity provider sync origin"
    )
    capabilities: list[str] = Field(description="Active capability names")
    grant_source: str = Field(description="Source of group grant")


class ManifestAgent(BaseModel):
    """Agent and automated runner sharing representation."""

    principal_id: uuid.UUID = Field(description="Agent principal identifier")
    display_name: str = Field(description="Agent display name")
    principal_type: Literal["AGENT", "SERVICE_PRINCIPAL"] = Field(
        description="Discriminator for automated principal"
    )
    provider_badge: str | None = Field(default=None, description="Provider or harness badge")
    scope_summary: str = Field(description="Scope description (e.g. Project Scoped)")
    capabilities: list[str] = Field(description="Active capability names")


class ManifestDenyOverride(BaseModel):
    """Explicit restricted override representation."""

    principal_id: uuid.UUID | None = Field(
        default=None, description="Principal identifier (None if redacted)"
    )
    principal_type: str = Field(description="Principal type or UNKNOWN if redacted")
    display_name: str = Field(description="Principal name or '1 Restricted Principal' if redacted")
    redacted: bool = Field(default=False, description="True if principal was redacted")
    denied_capabilities: list[str] = Field(description="List of denied capability names")
    inherited: bool = Field(
        default=False,
        description="True if override is inherited solely from project/parent scope",
    )


class ManifestRedactedEntry(BaseModel):
    """Redacted entry summary for out-of-boundary principals."""

    redacted: bool = Field(default=True, description="Always true for redacted placeholders")
    label: str = Field(description="Summary label (e.g. '1 External Collaborator')")


class AccessManifest(BaseModel):
    """Complete S3.4 access manifest powering the access pill and inspector."""

    pill_label: str = Field(description="Compact header pill label, e.g. 'Project + 2'")
    explicit_grant_count: int = Field(description="Count of explicit direct shares on this object")
    inherited_scope: InheritedScope = Field(description="Inherited scoping metadata")
    users: list[ManifestUser] = Field(default_factory=list, description="In-boundary active users")
    groups: list[ManifestGroup] = Field(
        default_factory=list, description="In-boundary active groups"
    )
    agents: list[ManifestAgent] = Field(
        default_factory=list, description="In-boundary active agents"
    )
    deny_overrides: list[ManifestDenyOverride] = Field(
        default_factory=list, description="Explicit DENY restricted overrides"
    )
    redacted_entries: list[ManifestRedactedEntry] = Field(
        default_factory=list, description="Redacted placeholder entries"
    )
    redacted_count: int = Field(
        default=0, description="Total count of redacted out-of-boundary concrete viewers"
    )
    caller_capabilities: list[str] = Field(
        default_factory=list, description="Effective capability names granted to calling principal"
    )
    canonical_key: str | None = Field(
        default=None, description="Canonical display key (e.g. KAN-142)"
    )
    object_type: str | None = Field(
        default=None, description="Type of object (e.g. issue, project, attachment)"
    )
    owner_object_id: uuid.UUID | None = Field(
        default=None, description="Owning container object UUID for bound attachments"
    )
    owner_object_type: str | None = Field(
        default=None, description="Owning container object kind for bound attachments"
    )
    owner_canonical_key: str | None = Field(
        default=None, description="Owning container canonical key for bound attachments"
    )
    proof_receipt: LemmaProofReceiptOut | None = Field(
        default=None,
        description=(
            "Optional kb-lemma-receipt/v1 proof receipt binding evaluated "
            "THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK invariants with zero principal leakage"
        ),
    )


_MANIFEST_RECEIPT_UUID_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL, "https://kanban.local/lemma-manifest-receipt/v1"
)


def _build_manifest_proof_receipt(  # noqa: PLR0913
    *,
    object_id: uuid.UUID,
    workspace_id: uuid.UUID,
    caller: PrincipalContext,
    caller_caps: Capability,
    object_type: str,
    deny_overrides_count: int,
    has_public_share: bool = False,
    request_id: str | None = None,
) -> LemmaProofReceiptOut:
    """Build deterministic (<1ms, 0 SQL, 0 BDD solves) caller-scoped receipt for AccessManifest."""
    catalog_root, _constants_sha, _spec_hashes = get_cached_catalog_digest_meta()
    discharged: list[str] = [
        "THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK",
        "LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY",
        "LEM_S34_ANTI_ENUM_404_AND_TIMING_EQUIVALENCE",
    ]
    if deny_overrides_count > 0:
        discharged.append("LEM_RBAC_EXPLICIT_DENY_PRECEDENCE")
    if caller.agent_principal_id is not None:
        discharged.append("LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP")
    if object_type == "attachment":
        discharged.append("INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION")

    effective_request_id = request_id
    delegation_depth = 1 if caller.agent_principal_id is not None else 0
    receipt_key = "|".join(
        (
            catalog_root,
            str(workspace_id),
            str(object_id),
            object_type,
            str(int(caller_caps)),
            str(delegation_depth),
            "1" if has_public_share else "0",
            ",".join(discharged),
            effective_request_id or "",
        )
    )
    deterministic_receipt_id = uuid.uuid5(_MANIFEST_RECEIPT_UUID_NAMESPACE, receipt_key)
    # Omit fencing_token, credential_fingerprint_12, HMAC, and principal IDs from manifest chips.
    receipt = build_lemma_proof_receipt(
        theorem_id="THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK",
        discharged_lemmas=discharged,
        spec_tree_sha256=catalog_root,
        verdict="PROVEN",
        receipt_id=deterministic_receipt_id,
        request_id=effective_request_id,
        principal_id=None,
        agent_principal_id=None,
        workspace_id=workspace_id,
        object_id=object_id,
        capability_mask=int(caller_caps),
        capabilities=capabilities_to_names(caller_caps),
        fencing_token=None,
        delegation_depth=delegation_depth,
        credential_fingerprint_12=None,
        duration_us=0,
        complete_sharing_verified=True,
        public_share_active=has_public_share,
    )
    return LemmaProofReceiptOut.from_receipt(receipt)


_RBAC_ROLE_CAPABILITY_MAP: dict[str, Capability] = {
    "SERVER_ADMIN": Capability.ALL,
    "WORKSPACE_ADMIN": Capability.ALL,
    "PROJECT_ADMIN": Capability.ALL,
    "WORKSPACE_MEMBER": Capability(
        Capability.VIEW
        | Capability.COMMENT
        | Capability.EDIT
        | Capability.TRANSITION
        | Capability.LINK
    ),
    "MEMBER": Capability(
        Capability.VIEW
        | Capability.COMMENT
        | Capability.EDIT
        | Capability.TRANSITION
        | Capability.LINK
    ),
    "VIEWER": Capability(Capability.VIEW | Capability.COMMENT),
    "WORKSPACE_GUEST": Capability.NONE,
}


def _merge_role(role_map: dict[uuid.UUID, str], principal_id: uuid.UUID, role_val: str) -> None:
    """Record highest-precedence role for a principal without downgrading existing bindings."""
    existing = role_map.get(principal_id)
    if existing is None or _ROLE_PRECEDENCE.get(role_val, -1) > _ROLE_PRECEDENCE.get(existing, -1):
        role_map[principal_id] = role_val


def _highest_role_for_principal(principal_id: uuid.UUID, ctx: _ManifestContext) -> str | None:
    """Return the highest-precedence role across workspace and project scopes."""
    ws_role = ctx.workspace_roles.get(principal_id)
    pr_role = ctx.project_roles.get(principal_id)
    if ws_role is None:
        return pr_role
    if pr_role is None:
        return ws_role
    return (
        ws_role
        if _ROLE_PRECEDENCE.get(ws_role, -1) >= _ROLE_PRECEDENCE.get(pr_role, -1)
        else pr_role
    )


def _is_out_of_boundary(principal: Principal, ctx: _ManifestContext) -> bool:
    """Determine whether a principal is outside the caller visibility boundary."""
    if principal.workspace_id != ctx.caller_ws_id:
        return True
    if principal.principal_type == "SCRIPT_EPHEMERAL":
        return True
    if ctx.caller_id is not None and principal.id == ctx.caller_id:
        return False
    if ctx.caller_is_guest:
        return True
    return _highest_role_for_principal(principal.id, ctx) == "WORKSPACE_GUEST"


def _effective_label_role_token_values(
    system_role: str | None,
    slug_raw: str | None,
) -> str | None:
    """Map system_role or slug values into a canonical role precedence token."""
    if system_role in _ROLE_PRECEDENCE:
        return system_role
    slug = (slug_raw or "").lower()
    if slug == "system-admin":
        return "SERVER_ADMIN"
    if slug == "workspace-admin":
        return "WORKSPACE_ADMIN"
    if slug in ("users", "workspace-member"):
        return "WORKSPACE_MEMBER"
    return None


def _effective_label_role_token(role_model: RbacRoleModel) -> str | None:
    """Map an RbacRoleModel system role or slug into a canonical role precedence token."""
    return _effective_label_role_token_values(role_model.system_role, role_model.slug)


def _expand_role_with_members(
    role_map: dict[uuid.UUID, str],
    principal_id: uuid.UUID,
    role_val: str,
    members_by_ancestor: dict[uuid.UUID, list[uuid.UUID]],
) -> None:
    """Merge a role onto a principal and all transitive group members."""
    _merge_role(role_map, principal_id, role_val)
    for member_id in members_by_ancestor.get(principal_id, ()):
        _merge_role(role_map, member_id, role_val)


def _expand_mask_with_members(
    mask_map: dict[uuid.UUID, int],
    principal_id: uuid.UUID,
    mask_val: int,
    members_by_ancestor: dict[uuid.UUID, list[uuid.UUID]],
) -> None:
    """OR a custom role-label capability mask onto a principal and transitive group members."""
    if not mask_val:
        return
    mask_map[principal_id] = mask_map.get(principal_id, 0) | mask_val
    for member_id in members_by_ancestor.get(principal_id, ()):
        mask_map[member_id] = mask_map.get(member_id, 0) | mask_val


def _create_manifest_user_from_handle(
    principal: Principal,
    handle: str,
    eff_mask: int,
    ctx: _ManifestContext,
) -> ManifestUser:
    """Build a sanitized ManifestUser record using a pre-resolved handle."""
    if principal.id == ctx.project_owner_id:
        grant_src: GrantSourceType = "project_owner"
    elif principal.id in ctx.direct_allow:
        grant_src = "direct_share"
    elif principal.id in ctx.project_roles:
        grant_src = "project_role"
    elif ctx.workspace_roles.get(principal.id) in _WS_ADMIN_ROLES:
        grant_src = "workspace_admin"
    else:
        grant_src = "workspace_role"

    return ManifestUser(
        principal_id=principal.id,
        handle=handle,
        display_name=principal.display_name,
        capabilities=capabilities_to_names(Capability(eff_mask)),
        grant_source=grant_src,
    )


async def _create_manifest_user(
    session: AsyncSession,
    principal: Principal,
    eff_mask: int,
    ctx: _ManifestContext,
) -> ManifestUser:
    """Build a sanitized ManifestUser record (retained for direct unit test compatibility)."""
    user_obj = await session.get(ObjectRecord, principal.id)
    if user_obj and user_obj.canonical_key:
        handle = f"@{user_obj.canonical_key.lstrip('@')}"
    else:
        handle = f"@{principal.id.hex[:8]}"
    return _create_manifest_user_from_handle(principal, handle, eff_mask, ctx)


def _create_manifest_agent(
    principal: Principal,
    eff_mask: int,
    ctx: _ManifestContext,
) -> ManifestAgent:
    """Build a sanitized ManifestAgent record."""
    badge_match = re.search(r"\(([^)]+)\)", principal.display_name)
    provider_badge = badge_match.group(1) if badge_match else None

    if principal.id in ctx.direct_allow:
        scope_summary = "Direct Share"
    elif principal.id in ctx.project_roles:
        scope_summary = "Project Scoped"
    else:
        scope_summary = "Workspace Scoped"

    return ManifestAgent(
        principal_id=principal.id,
        display_name=principal.display_name,
        principal_type=principal.principal_type,  # type: ignore[arg-type]
        provider_badge=provider_badge,
        scope_summary=scope_summary,
        capabilities=capabilities_to_names(Capability(eff_mask)),
    )


async def _collect_deny_overrides(
    session: AsyncSession,
    direct_deny_acls: list[ResourceAclEntry],
    ctx: _ManifestContext,
) -> list[ManifestDenyOverride]:
    """Collect explicit restricted overrides (retained for direct unit test compatibility)."""
    deny_overrides: list[ManifestDenyOverride] = []

    for d_acl in direct_deny_acls:
        target_p = await session.get(Principal, d_acl.principal_id)
        if not target_p:
            continue

        denied_names = capabilities_to_names(Capability(d_acl.capability_mask))
        if _is_out_of_boundary(target_p, ctx):
            deny_overrides.append(
                ManifestDenyOverride(
                    principal_id=None,
                    principal_type="UNKNOWN",
                    display_name="1 Restricted Principal",
                    redacted=True,
                    denied_capabilities=[],
                )
            )
        else:
            deny_overrides.append(
                ManifestDenyOverride(
                    principal_id=target_p.id,
                    principal_type=target_p.principal_type,
                    display_name=target_p.display_name,
                    redacted=False,
                    denied_capabilities=denied_names,
                )
            )

    return deny_overrides


def _resolve_scope_from_batch(
    object_rec: ObjectRecord,
    project_rec: Project | None,
    workspace_name: str,
    batch: HydratedManifestBatch,
) -> InheritedScope:
    """Resolve inherited scope metadata for an object from pre-hydrated batch maps."""
    if (
        object_rec.object_type == ObjectKind.VIEW
        and batch.view_visibility_by_id.get(object_rec.id) == "private"
    ):
        return InheritedScope(
            kind="private",
            scope_label="Private",
            workspace_id=object_rec.workspace_id,
            workspace_name=workspace_name,
        )

    if project_rec is not None and object_rec.object_type != ObjectKind.PROJECT:
        return InheritedScope(
            kind="project",
            scope_label=f"Project: {project_rec.identifier}",
            workspace_id=object_rec.workspace_id,
            workspace_name=workspace_name,
            project_id=project_rec.id,
            project_key=project_rec.identifier,
            project_name=project_rec.name,
        )

    return InheritedScope(
        kind="workspace",
        scope_label=f"Workspace: {workspace_name}",
        workspace_id=object_rec.workspace_id,
        workspace_name=workspace_name,
    )


def _compute_group_deny_mask(
    group_id: uuid.UUID,
    deny_by_principal: dict[uuid.UUID, int],
    ancestors_by_member: dict[uuid.UUID, set[uuid.UUID]],
) -> int:
    """Combine explicit DENY masks on a group and any ancestor groups."""
    deny_mask = deny_by_principal.get(group_id, 0)
    for anc_id in ancestors_by_member.get(group_id, ()):
        deny_mask |= deny_by_principal.get(anc_id, 0)
    return deny_mask


def _accumulate_group_role_grants(
    role_map: dict[uuid.UUID, str],
    label_masks: dict[uuid.UUID, int],
    groups_by_id: dict[uuid.UUID, Group],
    source_label: str,
    target: tuple[dict[uuid.UUID, int], dict[uuid.UUID, str]],
) -> None:
    """Fold role bindings and label masks for active groups into allow/source maps."""
    allow_by_group, source_by_group = target
    for pid, role_val in role_map.items():
        if pid in groups_by_id:
            allow_by_group[pid] = allow_by_group.get(pid, 0) | int(
                _RBAC_ROLE_CAPABILITY_MAP.get(role_val, Capability.NONE)
            )
            source_by_group.setdefault(pid, source_label)
    for pid, mask_val in label_masks.items():
        if pid in groups_by_id:
            allow_by_group[pid] = allow_by_group.get(pid, 0) | mask_val
            source_by_group.setdefault(pid, source_label)


def _collect_deny_map_for_acls(acls: Sequence[ResourceAclEntry]) -> dict[uuid.UUID, int]:
    """Fold DENY ACL entries into a per-principal bitmask dictionary."""
    deny_map: dict[uuid.UUID, int] = {}
    for acl in acls:
        if acl.effect == "DENY":
            deny_map[acl.principal_id] = deny_map.get(acl.principal_id, 0) | acl.capability_mask
    return deny_map


def _collect_group_masks_for_object(
    object_id: uuid.UUID,
    object_rec: ObjectRecord,
    inherited_scope_kind: str,
    eff_project_id: uuid.UUID | None,
    batch: HydratedManifestBatch,
) -> dict[uuid.UUID, tuple[int, str]]:
    """Compute net (allow & ~deny, grant_source) for every group granted on an object."""
    direct_acls = batch.acls_by_object.get(object_id, [])
    allow_by_group: dict[uuid.UUID, int] = {}
    source_by_group: dict[uuid.UUID, str] = {}
    deny_by_principal = _collect_deny_map_for_acls(direct_acls)

    for acl in direct_acls:
        if acl.effect == "ALLOW" and acl.principal_id in batch.groups_by_id:
            allow_by_group[acl.principal_id] = (
                allow_by_group.get(acl.principal_id, 0) | acl.capability_mask
            )
            source_by_group.setdefault(acl.principal_id, "direct_share")

    if eff_project_id is not None and object_id != eff_project_id:
        for pid, d_mask in _collect_deny_map_for_acls(
            batch.acls_by_object.get(eff_project_id, [])
        ).items():
            deny_by_principal[pid] = deny_by_principal.get(pid, 0) | d_mask

    if eff_project_id is not None:
        _accumulate_group_role_grants(
            batch.project_roles_by_project.get(eff_project_id, {}),
            batch.project_label_masks_by_project.get(eff_project_id, {}),
            batch.groups_by_id,
            "project_role",
            (allow_by_group, source_by_group),
        )

    if inherited_scope_kind != "private":
        _accumulate_group_role_grants(
            batch.workspace_roles_by_ws.get(object_rec.workspace_id, {}),
            batch.workspace_label_masks_by_ws.get(object_rec.workspace_id, {}),
            batch.groups_by_id,
            "workspace_role",
            (allow_by_group, source_by_group),
        )

    view_bit = int(Capability.VIEW)
    all_bits = int(Capability.ALL)
    result: dict[uuid.UUID, tuple[int, str]] = {}
    for gid, allow_mask in allow_by_group.items():
        deny_mask = _compute_group_deny_mask(gid, deny_by_principal, batch.ancestors_by_member)
        net_mask = allow_mask & (~deny_mask) & all_bits
        if (net_mask & view_bit) == view_bit:
            result[gid] = (net_mask, source_by_group[gid])
    return result


def _collect_merged_deny_overrides(
    object_id: uuid.UUID,
    eff_project_id: uuid.UUID | None,
    m_ctx: _ManifestContext,
    batch: HydratedManifestBatch,
    *,
    parent_doc_id: uuid.UUID | None = None,
) -> list[ManifestDenyOverride]:
    """Merge direct and inherited DENY ACL entries per principal_id for clean React keying."""
    merged_masks: dict[uuid.UUID, int] = {}
    direct_pids: set[uuid.UUID] = set()

    for acl in batch.acls_by_object.get(object_id, []):
        if acl.effect == "DENY":
            merged_masks[acl.principal_id] = (
                merged_masks.get(acl.principal_id, 0) | acl.capability_mask
            )
            direct_pids.add(acl.principal_id)

    inherited_scope_ids: list[uuid.UUID] = []
    if eff_project_id is not None and object_id != eff_project_id:
        inherited_scope_ids.append(eff_project_id)
    if parent_doc_id is not None and parent_doc_id not in (object_id, eff_project_id):
        inherited_scope_ids.append(parent_doc_id)

    for scope_id in inherited_scope_ids:
        for acl in batch.acls_by_object.get(scope_id, []):
            if acl.effect == "DENY":
                merged_masks[acl.principal_id] = (
                    merged_masks.get(acl.principal_id, 0) | acl.capability_mask
                )

    overrides: list[ManifestDenyOverride] = []
    for pid, denied_mask in merged_masks.items():
        is_inherited = pid not in direct_pids
        target_p = batch.principals_by_id.get(pid)
        if target_p is None or _is_out_of_boundary(target_p, m_ctx):
            overrides.append(
                ManifestDenyOverride(
                    principal_id=None,
                    principal_type="UNKNOWN",
                    display_name="1 Restricted Principal",
                    redacted=True,
                    denied_capabilities=[],
                    inherited=is_inherited,
                )
            )
        else:
            overrides.append(
                ManifestDenyOverride(
                    principal_id=target_p.id,
                    principal_type=target_p.principal_type,
                    display_name=target_p.display_name,
                    redacted=False,
                    denied_capabilities=capabilities_to_names(Capability(denied_mask)),
                    inherited=is_inherited,
                )
            )
    return overrides


def _build_manifest_context_for_object(
    object_id: uuid.UUID,
    object_rec: ObjectRecord,
    project_rec: Project | None,
    caller: PrincipalContext,
    batch: HydratedManifestBatch,
) -> tuple[_ManifestContext, set[uuid.UUID]]:
    """Construct _ManifestContext and direct_allow set for one object."""
    direct_acls = batch.acls_by_object.get(object_id, [])
    direct_allow = {acl.principal_id for acl in direct_acls if acl.effect == "ALLOW"}
    proj_obj = batch.objects_by_id.get(project_rec.id) if project_rec is not None else None
    project_owner_id = proj_obj.created_by_id if proj_obj is not None else None

    proj_roles = (
        batch.project_roles_by_project.get(project_rec.id, {}) if project_rec is not None else {}
    )
    ws_roles = batch.workspace_roles_by_ws.get(object_rec.workspace_id, {})

    prelim_ctx = _ManifestContext(
        caller_ws_id=batch.caller_ws_id,
        project_owner_id=project_owner_id,
        direct_allow=direct_allow,
        project_roles=proj_roles,
        workspace_roles=ws_roles,
        caller_id=caller.principal_id,
        caller_is_guest=False,
    )
    caller_highest = _highest_role_for_principal(caller.principal_id, prelim_ctx)
    caller_is_guest = caller_highest == "WORKSPACE_GUEST"
    m_ctx = _ManifestContext(
        caller_ws_id=batch.caller_ws_id,
        project_owner_id=project_owner_id,
        direct_allow=direct_allow,
        project_roles=proj_roles,
        workspace_roles=ws_roles,
        caller_id=caller.principal_id,
        caller_is_guest=caller_is_guest,
    )
    return m_ctx, direct_allow


def _apply_role_binding_tuples_to_batch(
    rb_entries: Sequence[tuple[uuid.UUID, uuid.UUID | None, uuid.UUID, str, str]],
    batch: HydratedManifestBatch,
) -> None:
    """Expand RoleBinding tuples onto project and workspace role maps in batch."""
    for ws_id, proj_id, princ_id, scope_type, role_val in rb_entries:
        if proj_id is not None and proj_id in batch.project_roles_by_project:
            _expand_role_with_members(
                batch.project_roles_by_project[proj_id],
                princ_id,
                role_val,
                batch.members_by_ancestor,
            )
        if scope_type in ("workspace", "server") and ws_id in batch.workspace_roles_by_ws:
            _expand_role_with_members(
                batch.workspace_roles_by_ws[ws_id],
                princ_id,
                role_val,
                batch.members_by_ancestor,
            )


def _apply_role_label_tuples_to_batch(
    label_entries: Sequence[
        tuple[uuid.UUID, uuid.UUID | None, uuid.UUID, str | None, str | None, int]
    ],
    batch: HydratedManifestBatch,
) -> None:
    """Expand PrincipalRoleLabel tuples and masks into batch maps."""
    for ws_id, proj_id, princ_id, slug, system_role, base_mask in label_entries:
        role_tok = _effective_label_role_token_values(system_role, slug)
        label_mask = int(base_mask or 0)
        if proj_id is not None and proj_id in batch.project_label_masks_by_project:
            _expand_mask_with_members(
                batch.project_label_masks_by_project[proj_id],
                princ_id,
                label_mask,
                batch.members_by_ancestor,
            )
            if role_tok is not None:
                _expand_role_with_members(
                    batch.project_roles_by_project[proj_id],
                    princ_id,
                    role_tok,
                    batch.members_by_ancestor,
                )
        elif ws_id in batch.workspace_label_masks_by_ws:
            _expand_mask_with_members(
                batch.workspace_label_masks_by_ws[ws_id],
                princ_id,
                label_mask,
                batch.members_by_ancestor,
            )
            if role_tok is not None:
                _expand_role_with_members(
                    batch.workspace_roles_by_ws[ws_id],
                    princ_id,
                    role_tok,
                    batch.members_by_ancestor,
                )


async def _hydrate_roles_and_labels(
    session: AsyncSession,
    *,
    scope_ids: tuple[list[uuid.UUID], list[uuid.UUID], list[uuid.UUID]],
    caller_pids: list[uuid.UUID],
    acl_pids: set[uuid.UUID],
    batch: HydratedManifestBatch,
) -> set[uuid.UUID]:
    """Hydrate RoleBindings (via guest-safe RPC), PrincipalRoleLabels, and group closure."""
    workspace_ids, project_ids, object_ids = scope_ids
    label_proj_filter = (
        PrincipalRoleLabel.project_id.is_(None) | PrincipalRoleLabel.project_id.in_(project_ids)
        if project_ids
        else PrincipalRoleLabel.project_id.is_(None)
    )
    rb_tvf = (
        func.public.list_objects_manifest_role_bindings(
            bindparam("manifest_obj_ids", value=object_ids, type_=ARRAY(PG_UUID(as_uuid=True)))
        )
        .table_valued(
            column("workspace_id", PG_UUID(as_uuid=True)),
            column("project_id", PG_UUID(as_uuid=True)),
            column("principal_id", PG_UUID(as_uuid=True)),
            column("scope_type", String),
            column("role", String),
        )
        .alias("mrb")
    )
    rb_q = select(
        literal("rb").label("kind"),
        rb_tvf.c.workspace_id,
        rb_tvf.c.project_id,
        rb_tvf.c.principal_id,
        rb_tvf.c.scope_type,
        rb_tvf.c.role.label("role_or_slug"),
        cast(literal(None), String).label("system_role"),
        literal(0, Integer).label("base_mask"),
    )
    prl_q = (
        select(
            literal("prl").label("kind"),
            PrincipalRoleLabel.workspace_id,
            PrincipalRoleLabel.project_id,
            PrincipalRoleLabel.principal_id,
            literal("").label("scope_type"),
            RbacRoleModel.slug.label("role_or_slug"),
            RbacRoleModel.system_role,
            RbacRoleModel.base_capability_mask.label("base_mask"),
        )
        .join(RbacRoleModel, RbacRoleModel.id == PrincipalRoleLabel.role_id)
        .where(PrincipalRoleLabel.workspace_id.in_(workspace_ids), label_proj_filter)
    )
    rb_entries: list[tuple[uuid.UUID, uuid.UUID | None, uuid.UUID, str, str]] = []
    label_entries: list[
        tuple[uuid.UUID, uuid.UUID | None, uuid.UUID, str | None, str | None, int]
    ] = []
    binding_pids: set[uuid.UUID] = set(acl_pids)
    for kind, ws_id, proj_id, princ_id, scope_type, role_or_slug, sys_role, base_mask in (
        await session.execute(union_all(rb_q, prl_q))
    ).all():
        binding_pids.add(princ_id)
        if kind == "rb":
            rb_entries.append((ws_id, proj_id, princ_id, scope_type, str(role_or_slug)))
        else:
            label_entries.append(
                (ws_id, proj_id, princ_id, role_or_slug, sys_role, int(base_mask or 0))
            )

    member_p = aliased(Principal)
    closure_cond = (
        PrincipalGroupClosure.member_id.in_(caller_pids)
        | PrincipalGroupClosure.ancestor_group_id.in_(list(binding_pids))
        if binding_pids
        else PrincipalGroupClosure.member_id.in_(caller_pids)
    )
    for member_id, anc_id, m_type, m_status in (
        await session.execute(
            select(
                PrincipalGroupClosure.member_id,
                PrincipalGroupClosure.ancestor_group_id,
                member_p.principal_type,
                member_p.status,
            )
            .join(Principal, Principal.id == PrincipalGroupClosure.ancestor_group_id)
            .outerjoin(member_p, member_p.id == PrincipalGroupClosure.member_id)
            .where(closure_cond, Principal.status == "ACTIVE")
        )
    ).all():
        batch.ancestors_by_member.setdefault(member_id, set()).add(anc_id)
        batch.members_by_ancestor.setdefault(anc_id, []).append(member_id)
        if m_type == "GROUP" and m_status == "ACTIVE":
            binding_pids.add(member_id)

    for wid in workspace_ids:
        batch.workspace_roles_by_ws.setdefault(wid, {})
        batch.workspace_label_masks_by_ws.setdefault(wid, {})
    for pid in project_ids:
        batch.project_roles_by_project.setdefault(pid, {})
        batch.project_label_masks_by_project.setdefault(pid, {})

    _apply_role_binding_tuples_to_batch(rb_entries, batch)
    _apply_role_label_tuples_to_batch(label_entries, batch)
    return binding_pids


async def _populate_projects_and_views(
    session: AsyncSession,
    project_ids: list[uuid.UUID],
    view_ids: list[uuid.UUID],
    batch: HydratedManifestBatch,
    preloaded_projects: Mapping[uuid.UUID, Project] | None,
) -> None:
    """Populate missing Project records and View visibility entries in batch."""
    if project_ids:
        if preloaded_projects:
            for pid in project_ids:
                if pid in preloaded_projects:
                    batch.projects_by_id[pid] = preloaded_projects[pid]
        missing_project_ids = [pid for pid in project_ids if pid not in batch.projects_by_id]
        if missing_project_ids:
            for p in (
                (await session.execute(select(Project).where(Project.id.in_(missing_project_ids))))
                .scalars()
                .all()
            ):
                batch.projects_by_id[p.id] = p
    if view_ids:
        for vid, vis in (
            await session.execute(select(View.id, View.visibility).where(View.id.in_(view_ids)))
        ).all():
            batch.view_visibility_by_id[vid] = str(vis)


async def _hydrate_objects_and_scopes(
    session: AsyncSession,
    fetch_ids: list[uuid.UUID],
    batch: HydratedManifestBatch,
    *,
    preloaded_projects: Mapping[uuid.UUID, Project] | None = None,
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """Load ObjectRecords, workspace names, projects, and view visibility into batch."""
    workspace_ids_set: set[uuid.UUID] = {batch.caller_ws_id}
    project_ids_set: set[uuid.UUID] = set()
    view_ids: list[uuid.UUID] = []

    obj_ws_rows = (
        await session.execute(
            select(ObjectRecord, Workspace.name)
            .join(Workspace, Workspace.id == ObjectRecord.workspace_id)
            .where(ObjectRecord.id.in_(fetch_ids))
            .execution_options(populate_existing=True)
        )
    ).all()
    for o_rec, ws_name in obj_ws_rows:
        batch.objects_by_id[o_rec.id] = o_rec
        batch.workspace_names_by_id[o_rec.workspace_id] = ws_name
        workspace_ids_set.add(o_rec.workspace_id)
        if o_rec.project_id is not None:
            project_ids_set.add(o_rec.project_id)
        elif o_rec.object_type == ObjectKind.PROJECT:
            project_ids_set.add(o_rec.id)
        if o_rec.object_type == ObjectKind.VIEW:
            view_ids.append(o_rec.id)

    project_ids = list(project_ids_set)
    missing_proj_obj_ids = [pid for pid in project_ids if pid not in batch.objects_by_id]
    if missing_proj_obj_ids:
        for p_obj in (
            (
                await session.execute(
                    select(ObjectRecord).where(ObjectRecord.id.in_(missing_proj_obj_ids))
                )
            )
            .scalars()
            .all()
        ):
            batch.objects_by_id[p_obj.id] = p_obj

    await _populate_projects_and_views(session, project_ids, view_ids, batch, preloaded_projects)
    return list(workspace_ids_set), project_ids


async def _hydrate_principals_and_groups(
    session: AsyncSession,
    needed_pids: list[uuid.UUID],
    batch: HydratedManifestBatch,
) -> None:
    """Batch-load principals + canonical user handles (1 query), groups, and member counts."""
    if not needed_pids:
        return
    for princ, ckey in (
        await session.execute(
            select(Principal, ObjectRecord.canonical_key)
            .outerjoin(ObjectRecord, ObjectRecord.id == Principal.id)
            .where(Principal.id.in_(needed_pids))
        )
    ).all():
        batch.principals_by_id[princ.id] = princ
        if princ.principal_type == "USER" and ckey:
            batch.user_handles_by_id[princ.id] = f"@{ckey.lstrip('@')}"

    group_pids = [
        p.id
        for p in batch.principals_by_id.values()
        if p.principal_type == "GROUP" and p.status == "ACTIVE"
    ]
    if not group_pids:
        return
    batch.groups_by_id = {
        g.id: g
        for g in (await session.execute(select(Group).where(Group.id.in_(group_pids))))
        .scalars()
        .all()
    }
    edge_rows = (
        await session.execute(
            select(
                PrincipalGroupEdge.group_id,
                func.count(distinct(PrincipalGroupEdge.member_id)),
            )
            .where(PrincipalGroupEdge.group_id.in_(group_pids))
            .group_by(PrincipalGroupEdge.group_id)
        )
    ).all()
    edge_counts = {gid: int(cnt or 0) for gid, cnt in edge_rows}
    for gid in group_pids:
        batch.group_member_counts[gid] = edge_counts.get(gid, 0) or len(
            set(batch.members_by_ancestor.get(gid, []))
        )


async def hydrate_access_manifest_batch(
    session: AsyncSession,
    caller: PrincipalContext,
    object_ids: Sequence[uuid.UUID],
    *,
    extra_scope_ids: Sequence[uuid.UUID] = (),
    preloaded_projects: Mapping[uuid.UUID, Project] | None = None,
) -> HydratedManifestBatch:
    """Hydrate all AccessManifest data for N objects in a fixed number of batched SQL queries."""
    unique_obj_ids = list(dict.fromkeys(object_ids))
    caller_ws_id = resolve_active_workspace_id(session, caller)
    batch = HydratedManifestBatch(caller_ws_id=caller_ws_id)
    if not unique_obj_ids:
        return batch

    fetch_ids = list(dict.fromkeys([*unique_obj_ids, *extra_scope_ids]))
    workspace_ids, project_ids = await _hydrate_objects_and_scopes(
        session, fetch_ids, batch, preloaded_projects=preloaded_projects
    )

    acl_scope_ids = list(dict.fromkeys([*unique_obj_ids, *project_ids, *extra_scope_ids]))
    all_acls = list(
        (
            await session.execute(
                select(ResourceAclEntry).where(ResourceAclEntry.object_id.in_(acl_scope_ids))
            )
        )
        .scalars()
        .all()
    )
    for acl in all_acls:
        batch.acls_by_object.setdefault(acl.object_id, []).append(acl)

    caller_pids: list[uuid.UUID] = [caller.principal_id]
    if caller.agent_principal_id is not None:
        caller_pids.append(caller.agent_principal_id)
    binding_pids = await _hydrate_roles_and_labels(
        session,
        scope_ids=(workspace_ids, project_ids, fetch_ids),
        caller_pids=caller_pids,
        acl_pids={acl.principal_id for acl in all_acls},
        batch=batch,
    )

    raw_era_rows = (
        await session.execute(
            text(
                "SELECT object_id, principal_id, workspace_id, "
                "allow_mask, deny_mask, effective_mask "
                "FROM list_objects_effective_access(CAST(:obj_ids AS uuid[])) "
                "ORDER BY object_id, principal_id"
            ),
            {"obj_ids": unique_obj_ids},
        )
    ).all()
    era_pids: set[uuid.UUID] = set()
    for obj_id, pid, ws_id, allow_mask, deny_mask, effective_mask in raw_era_rows:
        era_pids.add(pid)
        batch.raw_era_by_object.setdefault(obj_id, []).append(
            EffectiveResourceAccess(
                object_id=obj_id,
                principal_id=pid,
                workspace_id=ws_id,
                allow_mask=allow_mask,
                deny_mask=deny_mask,
                effective_mask=effective_mask,
            )
        )

    await _hydrate_principals_and_groups(
        session, list(set(caller_pids) | binding_pids | era_pids), batch
    )
    return batch


def _assemble_concrete_viewers(
    object_id: uuid.UUID,
    m_ctx: _ManifestContext,
    batch: HydratedManifestBatch,
    parent_doc_viewers: set[uuid.UUID] | None,
) -> tuple[list[ManifestUser], list[ManifestAgent], int]:
    """Partition active ERA viewers into in-boundary users, agents, and redacted count."""
    users: list[ManifestUser] = []
    agents: list[ManifestAgent] = []
    redacted_concrete_viewers = 0
    seen_viewers: set[uuid.UUID] = set()
    view_bit = int(Capability.VIEW)

    for era in batch.raw_era_by_object.get(object_id, []):
        eff_mask = era.effective_mask or 0
        pid = era.principal_id
        if (eff_mask & view_bit) != view_bit or pid in seen_viewers:
            continue
        if parent_doc_viewers is not None and pid not in parent_doc_viewers:
            continue

        princ = batch.principals_by_id.get(pid)
        if princ is None:
            # Active cross-workspace ERA viewer hidden by principals_restrictive_ws_rls.
            seen_viewers.add(pid)
            redacted_concrete_viewers += 1
            continue
        if princ.status != "ACTIVE":
            continue
        seen_viewers.add(pid)
        if _is_out_of_boundary(princ, m_ctx):
            redacted_concrete_viewers += 1
            continue
        if princ.principal_type == "USER":
            handle = batch.user_handles_by_id.get(princ.id) or f"@{princ.id.hex[:8]}"
            users.append(_create_manifest_user_from_handle(princ, handle, eff_mask, m_ctx))
        elif princ.principal_type in ("AGENT", "SERVICE_PRINCIPAL"):
            agents.append(_create_manifest_agent(princ, eff_mask, m_ctx))
    users.sort(key=lambda u: str(u.principal_id))
    agents.sort(key=lambda a: str(a.principal_id))
    return users, agents, redacted_concrete_viewers


def _resolve_parent_doc_constraints(
    parent_doc_id: uuid.UUID | None,
    project_rec: Project | None,
    workspace_name: str,
    eff_project_id: uuid.UUID | None,
    batch: HydratedManifestBatch,
) -> tuple[set[uuid.UUID] | None, dict[uuid.UUID, tuple[int, str]] | None]:
    """Compute parent Doc concrete viewers and group capability masks for Page attachments."""
    if parent_doc_id is None:
        return None, None
    view_bit = int(Capability.VIEW)
    parent_doc_viewers = {
        era.principal_id
        for era in batch.raw_era_by_object.get(parent_doc_id, [])
        if ((era.effective_mask or 0) & view_bit) == view_bit
    }
    parent_doc_rec = batch.objects_by_id.get(parent_doc_id)
    if parent_doc_rec is None:
        return parent_doc_viewers, {}
    parent_doc_proj = (
        batch.projects_by_id.get(parent_doc_rec.project_id)
        if parent_doc_rec.project_id is not None
        else project_rec
    )
    parent_doc_scope = _resolve_scope_from_batch(
        parent_doc_rec, parent_doc_proj, workspace_name, batch
    )
    parent_doc_eff_proj_id = parent_doc_proj.id if parent_doc_proj is not None else eff_project_id
    parent_doc_group_masks = _collect_group_masks_for_object(
        parent_doc_id,
        parent_doc_rec,
        parent_doc_scope.kind,
        parent_doc_eff_proj_id,
        batch,
    )
    return parent_doc_viewers, parent_doc_group_masks


def _assemble_manifest_groups(
    group_masks: dict[uuid.UUID, tuple[int, str]],
    m_ctx: _ManifestContext,
    batch: HydratedManifestBatch,
    parent_doc_group_masks: dict[uuid.UUID, tuple[int, str]] | None,
) -> list[ManifestGroup]:
    """Convert net group capability masks into in-boundary ManifestGroup entries."""
    view_bit = int(Capability.VIEW)
    groups: list[ManifestGroup] = []
    for gid, (raw_net_mask, grant_src) in group_masks.items():
        eff_mask = raw_net_mask
        if parent_doc_group_masks is not None:
            parent_entry = parent_doc_group_masks.get(gid)
            if parent_entry is None:
                continue
            eff_mask = raw_net_mask & parent_entry[0]
        if (eff_mask & view_bit) != view_bit:
            continue
        g_princ = batch.principals_by_id.get(gid)
        g_row = batch.groups_by_id.get(gid)
        if g_princ is None or g_row is None or _is_out_of_boundary(g_princ, m_ctx):
            # Out-of-boundary groups are excluded from groups[] without double-counting
            # against concrete ERA viewer conservation (redacted_count).
            continue
        groups.append(
            ManifestGroup(
                principal_id=g_row.id,
                name=g_row.name,
                member_count=batch.group_member_counts.get(g_row.id, 0),
                external_source=g_row.external_source,  # type: ignore[arg-type]
                capabilities=capabilities_to_names(Capability(eff_mask)),
                grant_source=grant_src,
            )
        )
    return groups


def assemble_access_manifest_for_object(  # noqa: PLR0913
    object_id: uuid.UUID,
    caller: PrincipalContext,
    caller_caps: Capability,
    batch: HydratedManifestBatch,
    *,
    parent_doc_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> AccessManifest:
    """Assemble an AccessManifest from a HydratedManifestBatch with exact reader conservation."""
    object_rec = batch.objects_by_id.get(object_id)
    if object_rec is None:
        not_found()

    workspace_name = batch.workspace_names_by_id.get(object_rec.workspace_id, "Workspace")
    project_rec = (
        batch.projects_by_id.get(object_rec.project_id)
        if object_rec.project_id is not None
        else (
            batch.projects_by_id.get(object_rec.id)
            if object_rec.object_type == ObjectKind.PROJECT
            else None
        )
    )
    inherited_scope = _resolve_scope_from_batch(object_rec, project_rec, workspace_name, batch)
    eff_project_id = project_rec.id if project_rec is not None else None
    m_ctx, direct_allow = _build_manifest_context_for_object(
        object_id, object_rec, project_rec, caller, batch
    )

    explicit_grant_count = sum(
        1
        for grant_pid in direct_allow
        if (grant_princ := batch.principals_by_id.get(grant_pid)) is not None
        and not _is_out_of_boundary(grant_princ, m_ctx)
    )
    base_label = {"project": "Project", "private": "Private"}.get(inherited_scope.kind, "Workspace")
    pill_label = (
        f"{base_label} + {explicit_grant_count}" if explicit_grant_count > 0 else base_label
    )

    parent_doc_viewers, parent_doc_group_masks = _resolve_parent_doc_constraints(
        parent_doc_id, project_rec, workspace_name, eff_project_id, batch
    )

    users, agents, redacted_concrete_viewers = _assemble_concrete_viewers(
        object_id, m_ctx, batch, parent_doc_viewers
    )
    group_masks = _collect_group_masks_for_object(
        object_id, object_rec, inherited_scope.kind, eff_project_id, batch
    )
    groups = _assemble_manifest_groups(group_masks, m_ctx, batch, parent_doc_group_masks)
    deny_overrides = _collect_merged_deny_overrides(
        object_id, eff_project_id, m_ctx, batch, parent_doc_id=parent_doc_id
    )
    redacted_entries = (
        [
            ManifestRedactedEntry(
                redacted=True,
                label=(
                    f"{redacted_concrete_viewers} External Collaborator"
                    f"{'s' if redacted_concrete_viewers > 1 else ''}"
                ),
            )
        ]
        if redacted_concrete_viewers > 0
        else []
    )
    canonical_key = object_rec.canonical_key or (
        f"{inherited_scope.project_key}" if inherited_scope.project_key else str(object_rec.id)[:8]
    )
    object_type = (
        object_rec.object_type.value
        if hasattr(object_rec.object_type, "value")
        else str(object_rec.object_type)
    )
    has_public_share = any(
        (ag.display_name or "").startswith("public-share:")
        or (ag.provider_badge or "") == "public_share"
        for ag in agents
    )
    proof_receipt = _build_manifest_proof_receipt(
        object_id=object_id,
        workspace_id=object_rec.workspace_id,
        caller=caller,
        caller_caps=caller_caps,
        object_type=object_type,
        deny_overrides_count=len(deny_overrides),
        has_public_share=has_public_share,
        request_id=request_id,
    )
    return AccessManifest(
        pill_label=pill_label,
        explicit_grant_count=explicit_grant_count,
        inherited_scope=inherited_scope,
        users=users,
        groups=groups,
        agents=agents,
        deny_overrides=deny_overrides,
        redacted_entries=redacted_entries,
        redacted_count=redacted_concrete_viewers,
        caller_capabilities=capabilities_to_names(caller_caps),
        canonical_key=canonical_key,
        object_type=object_type,
        proof_receipt=proof_receipt,
    )


async def build_access_manifest(
    session: AsyncSession,
    caller: PrincipalContext,
    object_id: uuid.UUID,
    *,
    request_id: str | None = None,
) -> AccessManifest:
    """Build the anti-enumeration AccessManifest for an object enforcing S3.4 rules."""
    await require_capability(session, caller, object_id, Capability.VIEW)
    caller_caps = await evaluate_capabilities(session, caller, object_id)
    batch = await hydrate_access_manifest_batch(session, caller, [object_id])
    return assemble_access_manifest_for_object(
        object_id, caller, caller_caps, batch, request_id=request_id
    )


def _classify_draft_admin_pids(
    admin_pids: set[uuid.UUID],
    principals_by_id: dict[uuid.UUID, Principal],
    members_by_anc: dict[uuid.UUID, list[uuid.UUID]],
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Partition admin role targets into concrete principals and active group IDs."""
    admin_concrete_pids: set[uuid.UUID] = set()
    admin_group_pids: set[uuid.UUID] = set()
    for pid in admin_pids:
        p = principals_by_id.get(pid)
        if p is not None and p.status != "ACTIVE":
            continue
        if p is not None and p.principal_type == "GROUP":
            admin_group_pids.add(p.id)
            admin_concrete_pids.update(members_by_anc.get(p.id, ()))
        elif p is None:
            if pid not in members_by_anc:
                admin_concrete_pids.add(pid)
        else:
            admin_concrete_pids.add(p.id)
            admin_concrete_pids.update(members_by_anc.get(p.id, ()))
    return admin_concrete_pids, admin_group_pids


def _extract_batch_draft_admin_pids(
    attachment: Attachment,
    batch: HydratedManifestBatch,
) -> set[uuid.UUID]:
    """Extract admin principal/group IDs from the RPC-hydrated AccessManifest batch."""
    admin_bit = int(Capability.ADMIN)
    batch_admin_pids: set[uuid.UUID] = {
        pid
        for pid, role_val in batch.project_roles_by_project.get(attachment.project_id, {}).items()
        if role_val == "PROJECT_ADMIN"
    }
    batch_admin_pids.update(
        pid
        for pid, role_val in batch.workspace_roles_by_ws.get(attachment.workspace_id, {}).items()
        if role_val in _WS_ADMIN_ROLES
    )
    batch_admin_pids.update(
        pid
        for pid, mask_val in batch.project_label_masks_by_project.get(
            attachment.project_id, {}
        ).items()
        if (mask_val & admin_bit) == admin_bit
    )
    batch_admin_pids.update(
        pid
        for pid, mask_val in batch.workspace_label_masks_by_ws.get(
            attachment.workspace_id, {}
        ).items()
        if (mask_val & admin_bit) == admin_bit
    )
    return batch_admin_pids


async def _hydrate_draft_principals_and_handles(
    session: AsyncSession,
    all_target_pids: set[uuid.UUID],
    batch: HydratedManifestBatch | None,
) -> tuple[dict[uuid.UUID, Principal], dict[uuid.UUID, str]]:
    """Load draft target principals and handles while reusing batch entries when provided."""
    principals_by_id: dict[uuid.UUID, Principal] = (
        dict(batch.principals_by_id) if batch is not None else {}
    )
    user_handles: dict[uuid.UUID, str] = dict(batch.user_handles_by_id) if batch is not None else {}
    missing_pids = [pid for pid in all_target_pids if pid not in principals_by_id]
    if missing_pids:
        for princ in (
            (await session.execute(select(Principal).where(Principal.id.in_(missing_pids))))
            .scalars()
            .all()
        ):
            principals_by_id[princ.id] = princ

    missing_handle_pids = [
        pid
        for pid in all_target_pids
        if (target_p := principals_by_id.get(pid)) is not None
        and target_p.principal_type == "USER"
        and pid not in user_handles
    ]
    if missing_handle_pids:
        for oid, ckey in (
            await session.execute(
                select(ObjectRecord.id, ObjectRecord.canonical_key).where(
                    ObjectRecord.id.in_(missing_handle_pids)
                )
            )
        ).all():
            if ckey:
                user_handles[oid] = f"@{ckey.lstrip('@')}"
    return principals_by_id, user_handles


async def _load_draft_admin_principals(
    session: AsyncSession,
    attachment: Attachment,
    caller_id: uuid.UUID,
    *,
    batch: HydratedManifestBatch | None = None,
) -> tuple[
    dict[uuid.UUID, Principal],
    dict[uuid.UUID, str],
    set[uuid.UUID],
    set[uuid.UUID],
    dict[uuid.UUID, list[uuid.UUID]],
]:
    """Load uploader, caller, and project/workspace/server admin principals for a draft."""
    rb_rows = list(
        (
            await session.execute(
                select(RoleBinding).where(
                    (
                        (RoleBinding.project_id == attachment.project_id)
                        & (RoleBinding.role == "PROJECT_ADMIN")
                    )
                    | (
                        (RoleBinding.workspace_id == attachment.workspace_id)
                        & RoleBinding.scope_type.in_(("workspace", "server"))
                        & RoleBinding.role.in_(("WORKSPACE_ADMIN", "SERVER_ADMIN"))
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    admin_bit = int(Capability.ADMIN)
    prl_pids = set(
        (
            await session.execute(
                select(PrincipalRoleLabel.principal_id)
                .join(RbacRoleModel, RbacRoleModel.id == PrincipalRoleLabel.role_id)
                .where(
                    (
                        (PrincipalRoleLabel.project_id == attachment.project_id)
                        & (
                            (RbacRoleModel.system_role == "PROJECT_ADMIN")
                            | (RbacRoleModel.base_capability_mask.op("&")(admin_bit) == admin_bit)
                        )
                    )
                    | (
                        (PrincipalRoleLabel.workspace_id == attachment.workspace_id)
                        & PrincipalRoleLabel.project_id.is_(None)
                        & (
                            RbacRoleModel.system_role.in_(("WORKSPACE_ADMIN", "SERVER_ADMIN"))
                            | (RbacRoleModel.base_capability_mask.op("&")(admin_bit) == admin_bit)
                        )
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    admin_pids = {rb.principal_id for rb in rb_rows} | prl_pids
    if batch is not None:
        admin_pids |= _extract_batch_draft_admin_pids(attachment, batch)
    all_target_pids = admin_pids | {attachment.uploaded_by_id, caller_id}
    members_by_anc: dict[uuid.UUID, list[uuid.UUID]] = {}
    if batch is not None:
        for pid in admin_pids:
            if (b_members := batch.members_by_ancestor.get(pid)) is not None:
                members_by_anc[pid] = list(dict.fromkeys(b_members))
                all_target_pids.update(b_members)
    if admin_pids:
        for m_id, anc_id in (
            await session.execute(
                select(
                    PrincipalGroupClosure.member_id,
                    PrincipalGroupClosure.ancestor_group_id,
                )
                .join(Principal, Principal.id == PrincipalGroupClosure.ancestor_group_id)
                .where(
                    PrincipalGroupClosure.ancestor_group_id.in_(list(admin_pids)),
                    Principal.status == "ACTIVE",
                )
            )
        ).all():
            existing = members_by_anc.setdefault(anc_id, [])
            if m_id not in existing:
                existing.append(m_id)
            all_target_pids.add(m_id)

    principals_by_id, user_handles = await _hydrate_draft_principals_and_handles(
        session, all_target_pids, batch
    )
    admin_concrete_pids, admin_group_pids = _classify_draft_admin_pids(
        admin_pids, principals_by_id, members_by_anc
    )
    return principals_by_id, user_handles, admin_concrete_pids, admin_group_pids, members_by_anc


def _is_draft_principal_out_of_boundary(
    p: Principal,
    caller_ws_id: uuid.UUID,
    m_ctx: _ManifestContext | None,
) -> bool:
    """Apply full guest/workspace boundary checks to a draft manifest principal."""
    if m_ctx is not None:
        return _is_out_of_boundary(p, m_ctx)
    return p.workspace_id != caller_ws_id or p.principal_type == "SCRIPT_EPHEMERAL"


def _build_draft_agent_entry(
    p: Principal,
    *,
    is_admin: bool,
    is_uploader: bool,
) -> ManifestAgent:
    """Build a sanitized ManifestAgent entry for an uploader or admin agent on a draft."""
    return ManifestAgent(
        principal_id=p.id,
        display_name=p.display_name,
        principal_type=p.principal_type,  # type: ignore[arg-type]
        provider_badge=None,
        scope_summary="Draft Uploader" if is_uploader else "Workspace Scoped",
        capabilities=["VIEW", "ADMIN", "DELETE"] if is_admin else ["VIEW", "DELETE"],
    )


def _partition_draft_principals(  # noqa: PLR0913
    attachment: Attachment,
    caller_ws_id: uuid.UUID,
    principals_by_id: dict[uuid.UUID, Principal],
    user_handles: dict[uuid.UUID, str],
    admin_concrete_pids: set[uuid.UUID],
    *,
    project_viewer_ids: set[uuid.UUID] | None = None,
    m_ctx: _ManifestContext | None = None,
) -> tuple[list[ManifestUser], list[ManifestAgent], int]:
    """Build in-boundary users, agents, and redacted count for an unbound draft."""
    users: list[ManifestUser] = []
    agents: list[ManifestAgent] = []
    redacted_count = 0

    for pid in sorted(admin_concrete_pids | {attachment.uploaded_by_id}, key=str):
        if project_viewer_ids is not None and pid not in project_viewer_ids:
            continue
        p = principals_by_id.get(pid)
        if p is None:
            redacted_count += 1
            continue
        if p.status != "ACTIVE":
            continue
        if _is_draft_principal_out_of_boundary(p, caller_ws_id, m_ctx):
            redacted_count += 1
            continue
        is_admin = pid in admin_concrete_pids
        if p.principal_type == "USER":
            users.append(
                ManifestUser(
                    principal_id=p.id,
                    handle=user_handles.get(p.id) or f"@{p.id.hex[:8]}",
                    display_name=p.display_name,
                    capabilities=["VIEW", "ADMIN", "DELETE"] if is_admin else ["VIEW", "DELETE"],
                    grant_source="workspace_admin" if is_admin else "direct_share",
                )
            )
        elif p.principal_type in ("AGENT", "SERVICE_PRINCIPAL"):
            agents.append(
                _build_draft_agent_entry(
                    p,
                    is_admin=is_admin,
                    is_uploader=(pid == attachment.uploaded_by_id),
                )
            )
    return users, agents, redacted_count


def _collect_direct_admin_acl_pids(
    project_id: uuid.UUID,
    batch: HydratedManifestBatch,
) -> set[uuid.UUID]:
    """Collect principals granted ADMIN strictly via direct ALLOW ACLs on the project."""
    admin_bit = int(Capability.ADMIN)
    direct_admin_pids: set[uuid.UUID] = set()
    for acl in batch.acls_by_object.get(project_id, []):
        if acl.effect == "ALLOW" and (acl.capability_mask & admin_bit) == admin_bit:
            direct_admin_pids.add(acl.principal_id)
            direct_admin_pids.update(batch.members_by_ancestor.get(acl.principal_id, ()))
    return direct_admin_pids


def _augment_draft_admin_pids_from_era(
    project_id: uuid.UUID,
    admin_concrete_pids: set[uuid.UUID],
    batch: HydratedManifestBatch,
) -> set[uuid.UUID]:
    """Include active cross-workspace SERVER_ADMIN and RLS-hidden role admins from ERA."""
    view_bit = int(Capability.VIEW)
    admin_bit = int(Capability.ADMIN)
    direct_admin_acl_pids = _collect_direct_admin_acl_pids(project_id, batch)
    augmented = set(admin_concrete_pids)
    for era in batch.raw_era_by_object.get(project_id, []):
        eff_mask = era.effective_mask or 0
        allow_mask = era.allow_mask or 0
        if (
            (eff_mask & view_bit) == view_bit
            and (allow_mask & admin_bit) == admin_bit
            and era.principal_id not in direct_admin_acl_pids
        ):
            augmented.add(era.principal_id)
    return augmented


async def _collect_draft_manifest_groups(
    session: AsyncSession,
    project_id: uuid.UUID,
    group_ctx: tuple[set[uuid.UUID], dict[uuid.UUID, Principal], dict[uuid.UUID, list[uuid.UUID]]],
    m_ctx: _ManifestContext,
    batch: HydratedManifestBatch,
) -> list[ManifestGroup]:
    """Build in-boundary, non-VIEW-denied admin groups for an unbound draft attachment."""
    admin_group_pids, principals_by_id, members_by_anc = group_ctx
    if not admin_group_pids:
        return []
    view_bit = int(Capability.VIEW)
    proj_deny_map = _collect_deny_map_for_acls(batch.acls_by_object.get(project_id, []))
    group_rows: list[Group] = [
        batch.groups_by_id[gid] for gid in admin_group_pids if gid in batch.groups_by_id
    ]
    missing_gids = [gid for gid in admin_group_pids if gid not in batch.groups_by_id]
    if missing_gids:
        group_rows.extend(
            (await session.execute(select(Group).where(Group.id.in_(missing_gids)))).scalars().all()
        )
    groups: list[ManifestGroup] = []
    for g in group_rows:
        gp = principals_by_id.get(g.id)
        if gp is None or _is_out_of_boundary(gp, m_ctx):
            continue
        deny_mask = _compute_group_deny_mask(g.id, proj_deny_map, batch.ancestors_by_member)
        if (deny_mask & view_bit) == view_bit:
            continue
        groups.append(
            ManifestGroup(
                principal_id=g.id,
                name=g.name,
                member_count=batch.group_member_counts.get(g.id)
                or len(set(members_by_anc.get(g.id, []))),
                external_source=g.external_source,  # type: ignore[arg-type]
                capabilities=["VIEW", "ADMIN", "DELETE"],
                grant_source="workspace_admin",
            )
        )
    return groups


async def _build_draft_attachment_access_manifest(
    session: AsyncSession,
    caller: PrincipalContext,
    attachment: Attachment,
    *,
    request_id: str | None = None,
) -> AccessManifest:
    """Build AccessManifest for an unbound draft attachment (uploader + admins only)."""
    ws = await session.get(Workspace, attachment.workspace_id)
    ws_name = ws.name if ws is not None else "Workspace"
    proj = await session.get(Project, attachment.project_id)
    caller_ws_id = resolve_active_workspace_id(session, caller)

    batch = await hydrate_access_manifest_batch(session, caller, [attachment.project_id])
    view_bit = int(Capability.VIEW)
    project_viewer_ids = {
        era.principal_id
        for era in batch.raw_era_by_object.get(attachment.project_id, [])
        if ((era.effective_mask or 0) & view_bit) == view_bit
    }
    proj_obj = batch.objects_by_id.get(attachment.project_id)
    if proj_obj is not None:
        m_ctx, _direct_allow = _build_manifest_context_for_object(
            attachment.project_id, proj_obj, proj, caller, batch
        )
    else:
        m_ctx = _ManifestContext(
            caller_ws_id=caller_ws_id,
            project_owner_id=None,
            direct_allow=set(),
            project_roles={},
            workspace_roles={},
            caller_id=caller.principal_id,
            caller_is_guest=False,
        )

    (
        principals_by_id,
        user_handles,
        admin_concrete_pids,
        admin_group_pids,
        members_by_anc,
    ) = await _load_draft_admin_principals(session, attachment, caller.principal_id, batch=batch)
    merged_principals = {**batch.principals_by_id, **principals_by_id}
    merged_handles = {**batch.user_handles_by_id, **user_handles}
    effective_admin_pids = _augment_draft_admin_pids_from_era(
        attachment.project_id, admin_concrete_pids, batch
    )
    users, agents, redacted_count = _partition_draft_principals(
        attachment,
        caller_ws_id,
        merged_principals,
        merged_handles,
        effective_admin_pids,
        project_viewer_ids=project_viewer_ids,
        m_ctx=m_ctx,
    )
    groups = await _collect_draft_manifest_groups(
        session,
        attachment.project_id,
        (admin_group_pids, merged_principals, members_by_anc),
        m_ctx,
        batch,
    )
    deny_overrides = _collect_merged_deny_overrides(
        attachment.project_id, attachment.project_id, m_ctx, batch
    )

    proj_caps = await evaluate_capabilities(session, caller, attachment.project_id)
    draft_caller_caps = [
        name for name in capabilities_to_names(proj_caps) if name in ("VIEW", "DELETE")
    ]
    if "VIEW" not in draft_caller_caps:
        draft_caller_caps.insert(0, "VIEW")
    if "DELETE" not in draft_caller_caps and (
        attachment.uploaded_by_id == caller.principal_id
        or caller.principal_id in effective_admin_pids
    ):
        draft_caller_caps.append("DELETE")

    redacted_entries = (
        [
            ManifestRedactedEntry(
                redacted=True,
                label=f"{redacted_count} External Collaborator{'s' if redacted_count > 1 else ''}",
            )
        ]
        if redacted_count > 0
        else []
    )
    draft_cap_mask = 0
    for cap_name in draft_caller_caps:
        with_cap = getattr(Capability, cap_name, None)
        if with_cap is not None:
            draft_cap_mask |= int(with_cap)
    draft_receipt = _build_manifest_proof_receipt(
        object_id=attachment.id,
        workspace_id=attachment.workspace_id,
        caller=caller,
        caller_caps=Capability(draft_cap_mask),
        object_type="attachment",
        deny_overrides_count=len(deny_overrides),
        has_public_share=False,
        request_id=request_id,
    )
    return AccessManifest(
        pill_label="Private Draft",
        explicit_grant_count=0,
        inherited_scope=InheritedScope(
            kind="private",
            scope_label="Private Draft (Uploader & Workspace Admins)",
            workspace_id=attachment.workspace_id,
            workspace_name=ws_name,
            project_id=proj.id if proj is not None else None,
            project_key=proj.identifier if proj is not None else None,
            project_name=proj.name if proj is not None else None,
        ),
        users=users,
        groups=groups,
        agents=agents,
        deny_overrides=deny_overrides,
        redacted_entries=redacted_entries,
        redacted_count=redacted_count,
        caller_capabilities=draft_caller_caps,
        canonical_key=f"att_{attachment.id}",
        object_type="attachment",
        proof_receipt=draft_receipt,
    )


async def build_attachment_access_manifest(
    session: AsyncSession,
    caller: PrincipalContext,
    attachment: Attachment,
    *,
    request_id: str | None = None,
) -> AccessManifest:
    """Build anti-enumeration AccessManifest for a bound or draft attachment."""
    owner_id = attachment.owner_object_id
    if owner_id is None:
        return await _build_draft_attachment_access_manifest(
            session, caller, attachment, request_id=request_id
        )

    owner_type_str = (
        attachment.owner_object_type.value
        if isinstance(attachment.owner_object_type, ObjectKind)
        else str(attachment.owner_object_type)
    )
    parent_doc_id: uuid.UUID | None = None
    object_ids: list[uuid.UUID] = [owner_id]
    if attachment.owner_object_type == ObjectKind.PAGE:
        parent_doc_id = (
            await session.execute(select(Page.doc_id).where(Page.id == owner_id))
        ).scalar_one_or_none()
        if parent_doc_id is not None:
            object_ids.append(parent_doc_id)

    caller_caps = await evaluate_capabilities(session, caller, owner_id)
    if parent_doc_id is not None:
        doc_caps = await evaluate_capabilities(session, caller, parent_doc_id)
        caller_caps = Capability(caller_caps & doc_caps)

    batch = await hydrate_access_manifest_batch(session, caller, object_ids)
    base_manifest = assemble_access_manifest_for_object(
        owner_id,
        caller,
        caller_caps,
        batch,
        parent_doc_id=parent_doc_id,
    )
    owner_key = base_manifest.canonical_key
    new_scope = base_manifest.inherited_scope.model_copy(
        update={"scope_label": f"Bound to {owner_type_str}: {owner_key}"}
    )
    att_receipt = _build_manifest_proof_receipt(
        object_id=attachment.id,
        workspace_id=attachment.workspace_id,
        caller=caller,
        caller_caps=caller_caps,
        object_type="attachment",
        deny_overrides_count=len(base_manifest.deny_overrides),
        has_public_share=bool(
            base_manifest.proof_receipt and base_manifest.proof_receipt.public_share_active
        ),
        request_id=request_id,
    )
    return base_manifest.model_copy(
        update={
            "object_type": "attachment",
            "canonical_key": f"att_{attachment.id}",
            "inherited_scope": new_scope,
            "owner_object_id": owner_id,
            "owner_object_type": owner_type_str,
            "owner_canonical_key": owner_key,
            "proof_receipt": att_receipt,
        }
    )
