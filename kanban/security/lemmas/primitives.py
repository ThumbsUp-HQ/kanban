"""Zero-database pure-Python security primitives and canonical policy tables.

Provides the single authoritative source of truth for Capability bitmasks,
CredentialBoundary confinement, surface scope matrices, S13.2 escalation tiers,
and MCP tool capability mappings so kanban, mcp, and agent share identical
fail-closed behavior without violating unidirectional import-linter boundaries.
"""

from __future__ import annotations

import ipaddress
import uuid
from dataclasses import dataclass
from enum import IntFlag
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from starlette.requests import Request

__all__ = [
    "ADMIN_DESTRUCTIVE_ACTIONS",
    "ADMIN_WRITE_ACTIONS",
    "ADMIN_WRITE_PREFIXES",
    "ALLOWED_SURFACES",
    "MUTATING_SCOPED_TOOLS",
    "ORDERED_CAPABILITIES",
    "PREFIX_TO_SURFACE",
    "REQUIRED_APPROVER_TIERS",
    "SCOPE_CAPABILITY_MAP",
    "SURFACE_ALLOWED_SCOPES",
    "SURFACE_KEY_PREFIXES",
    "TOOL_REQUIRED_CAPABILITIES",
    "Capability",
    "CredentialBoundary",
    "EmptyCapabilitySet",
    "SupportsIntrospection",
    "apply_explicit_deny_mask",
    "as_uuid_or_none",
    "capabilities_to_names",
    "compute_effective_capabilities",
    "evaluate_issue_lease_fencing",
    "evaluate_s132_cache_partition",
    "evaluate_s132_principal_separation",
    "get_required_tool_capability",
    "lookup_s132_approver_tier",
    "parse_token_scope_mask",
]


class Capability(IntFlag):
    """Granular 8-bit capability bitmask matching S3.2 / KB-P1-13 bit positions."""

    NONE = 0
    VIEW = 1 << 0  # 1
    COMMENT = 1 << 1  # 2
    EDIT = 1 << 2  # 4
    TRANSITION = 1 << 3  # 8
    LINK = 1 << 4  # 16
    SHARE = 1 << 5  # 32
    ADMIN = 1 << 6  # 64
    DELETE = 1 << 7  # 128
    ALL = 0xFF  # 255


ORDERED_CAPABILITIES: Final[tuple[tuple[Capability, str], ...]] = (
    (Capability.VIEW, "VIEW"),
    (Capability.COMMENT, "COMMENT"),
    (Capability.EDIT, "EDIT"),
    (Capability.TRANSITION, "TRANSITION"),
    (Capability.LINK, "LINK"),
    (Capability.SHARE, "SHARE"),
    (Capability.ADMIN, "ADMIN"),
    (Capability.DELETE, "DELETE"),
)

SCOPE_CAPABILITY_MAP: Final[dict[str, Capability]] = {
    "session": Capability.ALL,
    "read": Capability.VIEW,
    "realtime": Capability.VIEW,
    "agent:read": Capability.VIEW,
    "docs:read": Capability.VIEW,
    "admin:read": Capability.VIEW,
    "comment": Capability.VIEW | Capability.COMMENT,
    "write": (
        Capability.VIEW
        | Capability.COMMENT
        | Capability.EDIT
        | Capability.TRANSITION
        | Capability.LINK
    ),
    "agent:write": (
        Capability.VIEW
        | Capability.COMMENT
        | Capability.EDIT
        | Capability.TRANSITION
        | Capability.LINK
    ),
    "docs:write": (
        Capability.VIEW
        | Capability.COMMENT
        | Capability.EDIT
        | Capability.TRANSITION
        | Capability.LINK
    ),
    "share": Capability.VIEW | Capability.SHARE,
    "admin:write": Capability(Capability.ALL & ~Capability.DELETE),
    "admin:destructive": Capability.ALL,
}

ALLOWED_SURFACES: Final[frozenset[str]] = frozenset({"agent", "docs", "admin"})

SURFACE_KEY_PREFIXES: Final[dict[str, str]] = {
    "agent": "kb_agt_",
    "docs": "kb_doc_",
    "admin": "kb_adm_",
}

PREFIX_TO_SURFACE: Final[dict[str, str]] = {v: k for k, v in SURFACE_KEY_PREFIXES.items()}

SURFACE_ALLOWED_SCOPES: Final[dict[str, frozenset[str]]] = {
    "agent": frozenset({"agent:read", "agent:write"}),
    "docs": frozenset({"docs:read", "docs:write"}),
    "admin": frozenset({"admin:read", "admin:write", "admin:destructive"}),
}

REQUIRED_APPROVER_TIERS: Final[dict[tuple[str, str], str | None]] = {
    ("PROJECT", "INVOKING_USER"): None,
    ("PROJECT", "PROJECT_ADMIN_SP"): "PROJECT_ADMIN",
    ("WORKSPACE", "INVOKING_USER"): "WORKSPACE_ADMIN",
    ("WORKSPACE", "PROJECT_ADMIN_SP"): "WORKSPACE_ADMIN",
    ("SERVER", "INVOKING_USER"): "SERVER_ADMIN_DUAL",
    ("SERVER", "SERVER_ADMIN_SP"): "SERVER_ADMIN_DUAL",
}

MUTATING_SCOPED_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "create",
        "update",
        "create_ticket",
        "update_ticket",
        "delete_ticket",
        "transition_ticket",
        "begin_work",
        "complete_work",
        "manage_stickies",
        "upsert_doc",
        "architect_project",
        "update_workpad",
        "add_comment",
        "link_objects",
        "link_knowledge",
        "promote_sticky_to_doc",
        "override_ticket_provenance",
        "destructive_lifecycle",
        "create_doc",
        "update_doc",
    }
)

TOOL_REQUIRED_CAPABILITIES: Final[dict[str, Capability]] = {
    # Agent surface tools
    "ping_agent": Capability.VIEW,
    "kanban_validation_ping": Capability.VIEW,
    "search_tickets": Capability.VIEW,
    "read_ticket": Capability.VIEW,
    "create_ticket": Capability.EDIT,
    "update_ticket": Capability.EDIT,
    "begin_work": Capability.TRANSITION,
    "transition_ticket": Capability.TRANSITION,
    "complete_work": Capability.TRANSITION,
    "add_comment": Capability.COMMENT,
    "link_objects": Capability.LINK,
    "update_workpad": Capability.EDIT,
    "test_agent_write": Capability.EDIT,
    # Docs surface tools
    "ping_docs": Capability.VIEW,
    "search": Capability.VIEW,
    "search_docs": Capability.VIEW,
    "search_knowledge": Capability.VIEW,
    "read_doc": Capability.VIEW,
    "create": Capability.EDIT,
    "update": Capability.EDIT,
    "create_doc": Capability.EDIT,
    "update_doc": Capability.EDIT,
    "upsert_doc": Capability.EDIT,
    "manage_stickies": Capability.EDIT,
    "promote_sticky_to_doc": Capability.EDIT,
    "link_knowledge": Capability.LINK,
    # Admin surface tools
    "destructive_lifecycle": Capability.DELETE,
    "test_admin_destructive": Capability.DELETE,
}

ADMIN_DESTRUCTIVE_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "delete",
        "revoke",
        "purge",
        "reset",
        "wipe",
        "restore",
        "execute_delete",
        "request_delete",
        "detach",
        "unbind_project_repo",
        "purge_audited",
        "delete_field",
        "delete_agent_definition",
        "revoke_remote_runner",
    }
)

ADMIN_WRITE_PREFIXES: Final[tuple[str, ...]] = (
    "create_",
    "update_",
    "set_",
    "upsert_",
    "provision_",
    "bind_",
    "unbind_",
    "add_",
    "remove_",
    "attach",
    "apply",
    "plan",
    "mint_",
    "rotate_",
)

ADMIN_WRITE_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "override_creator",
        "override_hard_wip_move",
        "unarchive_issue",
        "run_audit",
        "refresh_repo_binding",
        "deactivate",
        "reactivate",
    }
)


def apply_explicit_deny_mask(allow_mask: int, deny_mask: int) -> Capability:
    """Compute effective capability bitmask enforcing S3.2 explicit deny precedence."""
    return Capability((int(allow_mask) & (~int(deny_mask))) & int(Capability.ALL))


def parse_token_scope_mask(token_scopes: Sequence[str]) -> Capability:
    """Parse a sequence of token scopes into an additive capability mask.

    Unknown or empty scopes fail closed and contribute Capability.NONE.
    """
    mask = Capability.NONE
    for scope in token_scopes:
        if scope in SCOPE_CAPABILITY_MAP:
            mask |= SCOPE_CAPABILITY_MAP[scope]
    return mask


def capabilities_to_names(caps: Capability) -> list[str]:
    """Convert an active capability bitmask into canonical uppercase capability names."""
    return [name for cap, name in ORDERED_CAPABILITIES if cap in caps]


def get_required_tool_capability(tool_name: str, action: str | None = None) -> Capability:
    """Return the Capability bit required to dispatch the specified MCP tool/action."""
    if tool_name in TOOL_REQUIRED_CAPABILITIES:
        return TOOL_REQUIRED_CAPABILITIES[tool_name]

    if action:
        act = str(action).strip().lower()
        if act.startswith(("delete_", "purge_", "revoke_")) or act in ADMIN_DESTRUCTIVE_ACTIONS:
            return Capability.DELETE
        if act.startswith(ADMIN_WRITE_PREFIXES) or act in ADMIN_WRITE_ACTIONS:
            return Capability.ADMIN

    return Capability.ADMIN


def compute_effective_capabilities(
    rbac_caps: Capability | Iterable[Capability] | Iterable[str],
    caller: object | None = None,
    project_id: uuid.UUID | str | None = None,
) -> Capability | frozenset[Capability] | frozenset[str] | EmptyCapabilitySet:
    """Compute effective capabilities enforcing caller.credential_boundary."""
    raw_first: object = rbac_caps
    actual_caller: Any = caller
    actual_caps: Any = raw_first
    if hasattr(raw_first, "credential_boundary") and not hasattr(caller, "credential_boundary"):
        actual_caller = raw_first
        actual_caps = caller

    boundary = getattr(actual_caller, "credential_boundary", None) if actual_caller else None
    if boundary is None:
        if isinstance(actual_caps, (set, frozenset, list, tuple)):
            return frozenset(actual_caps)
        return cast("Capability", actual_caps)

    if project_id is not None and not boundary.allows_project(project_id):
        return EmptyCapabilitySet()

    return cast(
        "Capability | frozenset[Capability] | frozenset[str] | EmptyCapabilitySet",
        boundary.effective_capabilities(actual_caps),
    )


def lookup_s132_approver_tier(target_scope: str, credential_mode: str) -> tuple[bool, str | None]:
    """Validate (target_scope, credential_mode) against S13.2 REQUIRED_APPROVER_TIERS.

    Returns `(is_valid_combo, required_tier_or_none)`.
    """
    key = (target_scope, credential_mode)
    if key not in REQUIRED_APPROVER_TIERS:
        return False, None
    return True, REQUIRED_APPROVER_TIERS[key]


def evaluate_s132_cache_partition(
    target_scope: str,
    credential_mode: str,
    caller_user_access_hash: bytes,
) -> tuple[bool, bytes]:
    """Compute S13.2 cache authorization flag and partitioned user_access_hash."""
    if target_scope == "SERVER":
        return (False, b"")
    if credential_mode in ("PROJECT_ADMIN_SP", "SERVER_ADMIN_SP"):
        return (True, b"")
    return (True, caller_user_access_hash)


def evaluate_s132_principal_separation(
    required_tier: str | None,
    *,
    requester_id: object,
    primary_approver_id: object | None,
    secondary_approver_id: object | None = None,
) -> tuple[bool, str | None]:
    """Verify S13.2 Separation-of-Duty across requester, primary, and secondary approvers.

    Returns `(is_valid, failure_code_or_none)`.
    """
    if required_tier is None:
        return True, None
    if primary_approver_id is None:
        return False, "PRIMARY_APPROVER_MISSING"
    if primary_approver_id == requester_id:
        return False, "SELF_APPROVAL_FORBIDDEN"
    if required_tier == "SERVER_ADMIN_DUAL" and (
        secondary_approver_id is None
        or secondary_approver_id in (primary_approver_id, requester_id)
    ):
        return False, "DUAL_CONTROL_DISTINCT_APPROVER_REQUIRED"
    return True, None


def evaluate_issue_lease_fencing(  # noqa: PLR0913
    *,
    current_fencing_token: int,
    presented_fencing_token: int | None,
    lease_active: bool,
    lease_holder_id: object | None,
    caller_id: object,
    admin_override: bool = False,
) -> tuple[bool, str | None]:
    """Evaluate monotonic fencing token check and active foreign-lease exclusion.

    Returns `(is_allowed, problem_code_or_none)` shared across `lease_service.py`
    and `INV_ISSUE_LEASE_FENCING_MONOTONICITY` DRT verification:
    - `presented_fencing_token < current_fencing_token` -> `(False, "FENCING_TOKEN_STALE")`
    - Unexpired foreign lease without `admin_override` -> `(False, "LEASE_HELD")`
    - Otherwise -> `(True, None)`
    """
    if presented_fencing_token is not None and presented_fencing_token < current_fencing_token:
        return False, "FENCING_TOKEN_STALE"
    if not admin_override and lease_active and lease_holder_id != caller_id:
        return False, "LEASE_HELD"
    return True, None


def as_uuid_or_none(val: object) -> uuid.UUID | None:
    """Safely convert value to UUID, returning None if unparseable."""
    if val is None:
        return None
    if isinstance(val, uuid.UUID):
        return val
    try:
        return uuid.UUID(str(val))
    except (ValueError, AttributeError, TypeError):
        return None


class EmptyCapabilitySet(frozenset[Any]):
    """Empty capability set that compares equal to frozenset() and Capability.NONE (0)."""

    def __hash__(self) -> int:
        """Return hash matching empty frozenset."""
        return super().__hash__()

    def __eq__(self, other: object) -> bool:
        """Compare equal to 0, Capability.NONE, or empty sets."""
        if isinstance(other, IntFlag) and int(other) == 0:
            return True
        if other == 0:
            return True
        return super().__eq__(other)

    def __int__(self) -> int:
        """Return integer representation 0."""
        return 0


class SupportsIntrospection(Protocol):
    """Structural protocol for token introspection payloads."""

    @property
    def scope_tier(self) -> str | None:
        """Return token scope tier."""

    @property
    def surface(self) -> str | None:
        """Return MCP surface name."""

    @property
    def token_kind(self) -> str | None:
        """Return token kind identifier."""

    @property
    def workspace_id(self) -> uuid.UUID | str | None:
        """Return bound workspace UUID."""

    @property
    def project_id(self) -> uuid.UUID | str | None:
        """Return bound project UUID."""

    @property
    def capability_mask(self) -> int | None:
        """Return 8-bit capability mask."""

    @property
    def allowed_tools(self) -> Iterable[str] | None:
        """Return optional allowlisted tool names."""

    @property
    def allowed_cidrs(self) -> Iterable[str] | None:
        """Return optional allowlisted CIDR strings."""

    @property
    def execution_id(self) -> uuid.UUID | None:
        """Return optional workflow execution UUID."""


def _normalize_uuid_frozenset(raw: object) -> frozenset[uuid.UUID]:
    """Normalize an optional iterable of UUIDs or UUID strings into a frozenset."""
    if isinstance(raw, frozenset) and all(isinstance(item, uuid.UUID) for item in raw):
        return cast("frozenset[uuid.UUID]", raw)
    if not raw or not isinstance(raw, (set, frozenset, list, tuple)):
        return frozenset()
    return frozenset(item if isinstance(item, uuid.UUID) else uuid.UUID(str(item)) for item in raw)


def _normalize_key_frozenset(raw: object) -> frozenset[str]:
    """Normalize an optional iterable of project keys into an uppercase frozenset."""
    if not raw or not isinstance(raw, (set, frozenset, list, tuple)):
        return frozenset()
    return frozenset(str(k).strip().upper() for k in raw if str(k).strip())


@dataclass(frozen=True, slots=True)
class CredentialBoundary:
    """Unified immutable boundary enforcing scoping, surface, CIDR, and capability invariants."""

    scope_tier: str = "workspace"
    surface: str = "agent"
    workspace_allowlist: frozenset[uuid.UUID] | Any = frozenset()
    project_allowlist: frozenset[uuid.UUID] | Any = frozenset()
    capability_mask: int = 255
    allowed_tools: frozenset[str] | Any = None
    allowed_cidrs: tuple[str, ...] | Any = ()
    execution_id: uuid.UUID | None = None
    has_aal2_provenance: bool = False
    project_key_allowlist: frozenset[str] | Any = frozenset()

    def __post_init__(self) -> None:
        """Normalize attributes upon construction."""
        if self.scope_tier == "server":
            object.__setattr__(self, "scope_tier", "global")

        if not (
            isinstance(self.workspace_allowlist, frozenset)
            and all(isinstance(w, uuid.UUID) for w in self.workspace_allowlist)
        ):
            object.__setattr__(
                self, "workspace_allowlist", _normalize_uuid_frozenset(self.workspace_allowlist)
            )

        if not (
            isinstance(self.project_allowlist, frozenset)
            and all(isinstance(p, uuid.UUID) for p in self.project_allowlist)
        ):
            object.__setattr__(
                self, "project_allowlist", _normalize_uuid_frozenset(self.project_allowlist)
            )

        object.__setattr__(
            self, "project_key_allowlist", _normalize_key_frozenset(self.project_key_allowlist)
        )

        if self.allowed_tools is not None and not isinstance(self.allowed_tools, frozenset):
            object.__setattr__(self, "allowed_tools", frozenset(self.allowed_tools))

        if not isinstance(self.allowed_cidrs, tuple):
            object.__setattr__(
                self, "allowed_cidrs", tuple(str(c) for c in (self.allowed_cidrs or ()))
            )

    @classmethod
    def from_introspection(cls, intro: SupportsIntrospection | Any) -> CredentialBoundary:  # noqa: ANN401
        """Construct an immutable CredentialBoundary from an active introspection result."""
        scope_tier = intro.scope_tier or "workspace"
        if scope_tier == "server":
            scope_tier = "global"

        ws_set: set[uuid.UUID] = set()
        allowed_ws_ids = getattr(intro, "allowed_workspace_ids", None)
        if allowed_ws_ids:
            ws_set.update(uuid.UUID(str(w)) for w in allowed_ws_ids)
        if intro.workspace_id and scope_tier in ("workspace", "project"):
            ws_set.add(uuid.UUID(str(intro.workspace_id)))

        proj_set: set[uuid.UUID] = set()
        allowed_proj_ids = getattr(intro, "allowed_project_ids", None)
        allowed_projs_legacy = getattr(intro, "allowed_projects", None)
        if allowed_proj_ids:
            proj_set.update(uuid.UUID(str(p)) for p in allowed_proj_ids)
        elif allowed_projs_legacy:
            for item in allowed_projs_legacy:
                parsed = as_uuid_or_none(item)
                if parsed is not None:
                    proj_set.add(parsed)
        if intro.project_id:
            parsed_proj = as_uuid_or_none(intro.project_id)
            if parsed_proj is not None:
                proj_set.add(parsed_proj)

        raw_proj_keys = getattr(intro, "allowed_project_keys", None)
        proj_key_set = _normalize_key_frozenset(raw_proj_keys)

        cap_mask = intro.capability_mask if intro.capability_mask is not None else 255
        allowed_tools = frozenset(intro.allowed_tools) if intro.allowed_tools is not None else None
        allowed_cidrs = tuple(str(c) for c in (intro.allowed_cidrs or ()))

        has_aal2_provenance = (
            intro.surface == "admin" and intro.token_kind == "api_key"  # noqa: S105
        )

        raw_surface = intro.surface or "agent"
        surface_val: Literal["agent", "docs", "admin"] = (
            cast("Literal['agent', 'docs', 'admin']", raw_surface)
            if raw_surface in ("agent", "docs", "admin")
            else "agent"
        )
        tier_val: Literal["global", "workspace", "project", "ephemeral", "validation"] = (
            cast(
                "Literal['global', 'workspace', 'project', 'ephemeral', 'validation']",
                scope_tier,
            )
            if scope_tier in ("global", "workspace", "project", "ephemeral", "validation")
            else "workspace"
        )

        return cls(
            scope_tier=tier_val,
            surface=surface_val,
            workspace_allowlist=frozenset(ws_set),
            project_allowlist=frozenset(proj_set),
            capability_mask=cap_mask,
            allowed_tools=allowed_tools,
            allowed_cidrs=allowed_cidrs,
            execution_id=intro.execution_id,
            has_aal2_provenance=has_aal2_provenance,
            project_key_allowlist=proj_key_set,
        )

    def allows_workspace(self, workspace_id: uuid.UUID | str | None) -> bool:
        """Check whether the workspace is permitted under this credential boundary."""
        if workspace_id is None:
            return True
        target = as_uuid_or_none(workspace_id)
        if target is None:
            return False
        if self.workspace_allowlist:
            return target in self.workspace_allowlist
        return self.scope_tier == "global"

    def allows_project(self, project_id: uuid.UUID | str | None) -> bool:
        """Check whether the project UUID or key is permitted under this boundary."""
        if project_id is None:
            return True
        target_uuid = as_uuid_or_none(project_id)
        if target_uuid is None:
            return self.allows_project_key(str(project_id))
        if self.project_allowlist:
            return target_uuid in self.project_allowlist
        return self.scope_tier != "project"

    def allows_project_key(self, project_key: str | None) -> bool:
        """Check whether a canonical human project key is permitted under this boundary."""
        if project_key is None:
            return True
        normalized = str(project_key).strip().upper()
        if not normalized:
            return False
        if self.project_key_allowlist:
            return normalized in self.project_key_allowlist
        if self.scope_tier == "ephemeral" and len(self.project_allowlist) <= 1:
            return True
        if self.project_allowlist:
            return False
        return self.scope_tier != "project"

    def allows_ip(self, client_ip: str | None) -> bool:
        """Check whether the client IP address is allowed under the CIDR allowlist.

        Enforces LEM_CIDR_FAIL_CLOSED_ON_MISSING_IP: when allowed_cidrs is non-empty,
        missing, empty, whitespace, or unparseable client_ip values fail closed (False).
        If client_ip carries a prefix length (e.g. a /64 rate-limit bucket), requires
        the entire prefix to be a subnet of an allowed CIDR (failing closed on /128).
        """
        if not self.allowed_cidrs:
            return True
        if not client_ip or not client_ip.strip():
            return False
        cleaned = client_ip.strip()
        try:
            allowed_nets = [ipaddress.ip_network(cidr, strict=False) for cidr in self.allowed_cidrs]
            if "/" in cleaned:
                cand_net = ipaddress.ip_network(cleaned, strict=False)
                if isinstance(cand_net, ipaddress.IPv4Network):
                    return any(
                        isinstance(net, ipaddress.IPv4Network) and cand_net.subnet_of(net)
                        for net in allowed_nets
                    )
                return any(
                    isinstance(net, ipaddress.IPv6Network) and cand_net.subnet_of(net)
                    for net in allowed_nets
                )
            ip = ipaddress.ip_address(cleaned)
            return any(ip in net for net in allowed_nets)
        except ValueError:
            return False

    def effective_capabilities(self, rbac_caps: object) -> object:
        """Intersect RBAC capabilities with this boundary's capability mask."""
        if isinstance(rbac_caps, (Capability, int)):
            return Capability(int(rbac_caps) & self.capability_mask)

        if isinstance(rbac_caps, (set, frozenset, list, tuple)):
            items = list(rbac_caps)
            if not items:
                return frozenset()
            if isinstance(items[0], IntFlag):
                return frozenset(c for c in items if (int(c) & self.capability_mask) == int(c))
            allowed_names = set(capabilities_to_names(Capability(self.capability_mask)))
            return frozenset(str(c).upper() for c in items if str(c).upper() in allowed_names)

        return rbac_caps

    def validate_request(self, request: Request, workspace_id: uuid.UUID | None = None) -> None:
        """Validate request client IP, workspace, and surface restrictions."""
        from kanban.api.problems import ProblemException  # noqa: PLC0415

        if self.allowed_cidrs:
            from kanban.security.client_ip import resolve_client_ip  # noqa: PLC0415

            client_ip = resolve_client_ip(request.scope, bucket_ipv6=False)
            if not self.allows_ip(client_ip):
                raise ProblemException(
                    code="CIDR_NOT_ALLOWED",
                    status=403,
                    title="CIDR Not Allowed",
                    detail=f"Client IP '{client_ip}' is outside allowed CIDRs.",
                )

        if workspace_id is not None and not self.allows_workspace(workspace_id):
            raise ProblemException(
                code="CREDENTIAL_SCOPE_VIOLATION",
                status=403,
                title="Credential Scope Violation",
                detail=f"Workspace '{workspace_id}' is outside allowed workspaces.",
            )

        path = request.url.path
        method = request.method.upper()

        if path.startswith("/api/v1/admin") and self.surface != "admin":
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=403,
                title="AAL2 Authentication Required",
                detail=(
                    f"Credential with surface '{self.surface}' cannot invoke "
                    "administrative endpoints."
                ),
            )

        if self.surface == "docs" and method in ("POST", "PUT", "PATCH", "DELETE"):
            is_doc_path = path.startswith(("/api/v1/docs", "/api/v1/pages", "/api/v1/stickies"))
            if not is_doc_path:
                raise ProblemException(
                    code="INSUFFICIENT_SCOPE",
                    status=403,
                    title="Insufficient Scope",
                    detail=(
                        f"Docs surface credential cannot invoke mutation endpoints "
                        f"on non-doc resources ({path})."
                    ),
                )
