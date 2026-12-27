# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""AMEP I1..I6 multi-hop delegation attenuation verifier (KB-LEMMA-SEC-03).

Zero runtime database or sqlalchemy imports so kanban, mcp, and agent share
identical attenuation enforcement without violating import-linter boundaries.
"""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, NoReturn, cast

from kanban.security.lemmas.primitives import ALLOWED_SURFACES, Capability
from kanban.security.lemmas.witness import (
    DEFAULT_WITNESS_TTL_NS,
    AttenuatedDelegationProven,
    LemmaWitness,
    _mint_witness,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "ALLOWED_EPHEMERAL_TOOLS",
    "CREDENTIAL_STEP_KINDS",
    "MAX_DELEGATION_DEPTH",
    "MAX_EPHEMERAL_CALLS",
    "MAX_EPHEMERAL_TOOLS",
    "MAX_EPHEMERAL_TTL_NS",
    "SURFACE_ALLOWED_EPHEMERAL_TOOLS",
    "SURFACE_ALLOWED_TOOLS",
    "DelegationAttenuationError",
    "DelegationRevokedError",
    "DelegationStep",
    "DelegationStepKind",
    "DelegationSurface",
    "fingerprint_token_12",
    "verify_attenuation_chain",
]

MAX_DELEGATION_DEPTH: Final[int] = 4
MAX_EPHEMERAL_CALLS: Final[int] = 25
MAX_EPHEMERAL_TTL_NS: Final[int] = 3_600_000_000_000
MAX_EPHEMERAL_TOOLS: Final[int] = 4
_MAX_CAPABILITY_MASK: Final[int] = 0xFF
_FINGERPRINT_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{12}$")

DelegationSurface = Literal["agent", "docs", "admin"]

ALLOWED_EPHEMERAL_TOOLS: Final[frozenset[str]] = frozenset(
    {"search_tickets", "read_ticket", "search_knowledge", "read_doc", "search"}
)

SURFACE_ALLOWED_EPHEMERAL_TOOLS: Final[dict[str, frozenset[str]]] = {
    "agent": frozenset({"search_tickets", "read_ticket"}),
    "docs": frozenset({"search_knowledge", "read_doc", "search"}),
    "admin": frozenset(),
}

SURFACE_ALLOWED_TOOLS: Final[dict[str, frozenset[str]]] = {
    "agent": frozenset(
        {
            "ping_agent",
            "kanban_validation_ping",
            "search_tickets",
            "read_ticket",
            "create_ticket",
            "update_ticket",
            "begin_work",
            "transition_ticket",
            "complete_work",
            "add_comment",
            "link_objects",
            "update_workpad",
            "test_agent_write",
        }
    ),
    "docs": frozenset(
        {
            "ping_docs",
            "search",
            "create",
            "update",
            "search_docs",
            "search_knowledge",
            "read_doc",
            "create_doc",
            "update_doc",
            "upsert_doc",
            "manage_stickies",
            "promote_sticky_to_doc",
            "link_knowledge",
        }
    ),
    "admin": frozenset(
        {
            "ping_admin",
            "configure_workspace",
            "manage_auth_cards",
            "manage_principals_and_groups",
            "manage_access_policies",
            "architect_project",
            "manage_cycles_and_modules",
            "manage_custom_fields_and_scripts",
            "manage_workflow_interceptors",
            "audit_links",
            "override_ticket_provenance",
            "audit_and_purge_object_links",
            "manage_ai_and_agent_runners",
            "destructive_lifecycle",
            "test_admin_destructive",
        }
    ),
}

DelegationStepKind = Literal[
    "session",
    "oauth_grant",
    "oauth_token",
    "workload_policy",
    "workload_token",
    "mcp_api_key",
    "connection_scope",
    "workflow_execution",
    "ephemeral_token",
    "tool_call",
]

_ALLOWED_STEP_KINDS: Final[frozenset[str]] = frozenset(
    {
        "session",
        "oauth_grant",
        "oauth_token",
        "workload_policy",
        "workload_token",
        "mcp_api_key",
        "connection_scope",
        "workflow_execution",
        "ephemeral_token",
        "tool_call",
    }
)

CREDENTIAL_STEP_KINDS: Final[frozenset[str]] = frozenset(
    {
        "oauth_token",
        "workload_token",
        "mcp_api_key",
        "ephemeral_token",
    }
)


class DelegationAttenuationError(RuntimeError):
    """Raised when a delegation chain violates AMEP_I1..AMEP_I5."""

    def __init__(self, invariant_id: str, detail: str, *, step_index: int | None = None) -> None:
        """Initialize attenuation violation error with invariant ID and step index."""
        super().__init__(f"{invariant_id}: {detail}")
        self.invariant_id = invariant_id
        self.step_index = step_index
        self.detail = detail


class DelegationRevokedError(RuntimeError):
    """Raised when any root or intermediate link in a delegation chain is inactive (AMEP_I6)."""

    def __init__(
        self,
        detail: str,
        *,
        step_index: int,
        token_fingerprint_12: str | None = None,
    ) -> None:
        """Initialize revocation error carrying only non-secret step metadata."""
        super().__init__(f"AMEP_I6: {detail}")
        self.invariant_id: Final[str] = "AMEP_I6"
        self.step_index = step_index
        self.token_fingerprint_12 = token_fingerprint_12
        self.detail = detail


_TOKEN_FINGERPRINT_DOMAIN: Final[bytes] = b"kb-amep-token-fp/v1\x00"


def fingerprint_token_12(raw: str | bytes) -> str:
    """Compute a domain-separated 12-char lowercase hex SHA-256 fingerprint."""
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    return hashlib.sha256(_TOKEN_FINGERPRINT_DOMAIN + data).hexdigest()[:12]


def _is_subset_optional(
    parent: frozenset[object] | None,
    child: frozenset[object] | None,
) -> bool:
    """Return True iff child is equal to or narrower than parent (None = universe)."""
    if parent is None:
        return True
    if child is None:
        return False
    return child.issubset(parent)


def _normalize_tool_set(tools: frozenset[str], surface: str | None) -> frozenset[str]:
    """Normalize docs 'search' alias onto 'search_knowledge' when comparing docs tool sets."""
    if surface == "docs" and "search" in tools:
        return (tools - {"search"}) | {"search_knowledge"}
    return tools


def _raise_att(invariant_id: str, detail: str, *, step_index: int | None = None) -> NoReturn:
    raise DelegationAttenuationError(invariant_id, detail, step_index=step_index)


def _raise_rev(
    detail: str,
    *,
    step_index: int,
    token_fingerprint_12: str | None = None,
) -> NoReturn:
    raise DelegationRevokedError(
        detail,
        step_index=step_index,
        token_fingerprint_12=token_fingerprint_12,
    )


@dataclass(frozen=True, slots=True, init=False)
class DelegationStep:
    """Secret-free representation of one hop in a delegated credential chain."""

    step_kind: DelegationStepKind
    credential_id: uuid.UUID | None
    token_fingerprint_12: str | None
    principal_id: uuid.UUID
    agent_principal_id: uuid.UUID | None = None
    workspace_allowlist: frozenset[uuid.UUID] | None = None
    project_allowlist: frozenset[uuid.UUID] | None = None
    capability_mask: int = int(Capability.ALL)
    allowed_tools: frozenset[str] | None = None
    remaining_calls: int | None = None
    expires_at_mono_ns: int | None = None
    depth: int = 0
    max_depth: int = MAX_DELEGATION_DEPTH
    active: bool = True
    surface: DelegationSurface | None = None
    issued_at_mono_ns: int | None = None

    def __init__(  # noqa: PLR0913, PLR0917
        self,
        step_kind: DelegationStepKind,
        credential_id: uuid.UUID | None,
        token_fingerprint_12: str | None,
        principal_id: uuid.UUID,
        agent_principal_id: uuid.UUID | None = None,
        workspace_allowlist: frozenset[uuid.UUID] | None = None,
        project_allowlist: frozenset[uuid.UUID] | None = None,
        capability_mask: int = int(Capability.ALL),
        allowed_tools: frozenset[str] | None = None,
        remaining_calls: int | None = None,
        expires_at_mono_ns: int | None = None,
        depth: int = 0,
        max_depth: int = MAX_DELEGATION_DEPTH,
        active: bool = True,  # noqa: FBT001, FBT002
        surface: DelegationSurface | str | None = None,
        issued_at_mono_ns: int | None = None,
    ) -> None:
        """Initialize and validate a DelegationStep with constrained surface and container types."""
        raw_kind: object = step_kind
        if not isinstance(raw_kind, str) or raw_kind not in _ALLOWED_STEP_KINDS:
            msg = f"Invalid step_kind: {raw_kind!r}."
            raise ValueError(msg)
        validated_surface = _validate_step_surface(surface)
        object.__setattr__(self, "step_kind", raw_kind)
        object.__setattr__(self, "credential_id", credential_id)
        object.__setattr__(self, "token_fingerprint_12", token_fingerprint_12)
        object.__setattr__(self, "principal_id", principal_id)
        object.__setattr__(self, "agent_principal_id", agent_principal_id)
        object.__setattr__(self, "workspace_allowlist", workspace_allowlist)
        object.__setattr__(self, "project_allowlist", project_allowlist)
        object.__setattr__(self, "capability_mask", capability_mask)
        object.__setattr__(self, "allowed_tools", allowed_tools)
        object.__setattr__(self, "remaining_calls", remaining_calls)
        object.__setattr__(self, "expires_at_mono_ns", expires_at_mono_ns)
        object.__setattr__(self, "depth", depth)
        object.__setattr__(self, "max_depth", max_depth)
        object.__setattr__(self, "active", active)
        object.__setattr__(self, "surface", validated_surface)
        object.__setattr__(self, "issued_at_mono_ns", issued_at_mono_ns)
        self.__post_init__()

    def __post_init__(self) -> None:
        """Reject raw secrets in token_fingerprint_12 and malformed container/numeric inputs."""
        fp: object = self.token_fingerprint_12
        if fp is not None and not (isinstance(fp, str) and _FINGERPRINT_RE.fullmatch(fp)):
            # Never interpolate the rejected value into exception text.
            msg = "token_fingerprint_12 must be 12 lowercase hex characters."
            raise ValueError(msg)
        raw_active: object = self.active
        if not isinstance(raw_active, bool):
            msg = "active must be a boolean."
            raise TypeError(msg)
        containers: tuple[tuple[str, object], ...] = (
            ("workspace_allowlist", self.workspace_allowlist),
            ("project_allowlist", self.project_allowlist),
            ("allowed_tools", self.allowed_tools),
        )
        for field_name, val in containers:
            if val is not None and (
                isinstance(val, (str, bytes)) or not isinstance(val, frozenset)
            ):
                msg = f"{field_name} must be a frozenset or None."
                raise TypeError(msg)
        nums: tuple[tuple[str, object], ...] = (
            ("capability_mask", self.capability_mask),
            ("depth", self.depth),
            ("max_depth", self.max_depth),
        )
        for num_name, num_val in nums:
            if isinstance(num_val, bool) or not isinstance(num_val, int):
                msg = f"{num_name} must be an integer."
                raise TypeError(msg)
        opts: tuple[tuple[str, object], ...] = (
            ("remaining_calls", self.remaining_calls),
            ("expires_at_mono_ns", self.expires_at_mono_ns),
            ("issued_at_mono_ns", self.issued_at_mono_ns),
        )
        for opt_name, opt_val in opts:
            if opt_val is not None and (isinstance(opt_val, bool) or not isinstance(opt_val, int)):
                msg = f"{opt_name} must be an integer or None."
                raise TypeError(msg)


def _validate_step_surface(surface: object) -> DelegationSurface | None:
    """Validate DelegationStep.surface is None or one of 'agent', 'docs', 'admin'."""
    if surface is None:
        return None
    if not isinstance(surface, str):
        msg = "surface must be a string or None."
        raise TypeError(msg)
    if surface not in ALLOWED_SURFACES:
        msg = f"surface must be one of {sorted(ALLOWED_SURFACES)} or None, got {surface!r}."
        raise ValueError(msg)
    return cast("DelegationSurface", surface)


def _validate_surface_tools(step: DelegationStep, idx: int) -> None:
    """Enforce per-surface tool allowlist boundaries on surface-bound delegation steps.

    Note: ``workflow_execution`` and ``ephemeral_token`` steps intentionally permit the
    read-only ``ALLOWED_EPHEMERAL_TOOLS`` union because ``ephemeral_mcp_tokens.py``
    persists dual-surface read-only tokens and narrows per surface at introspection
    via ``_compute_surface_tools``.
    """
    if step.surface is None:
        return
    if step.step_kind in ("workflow_execution", "ephemeral_token"):
        if step.surface == "admin":
            _raise_att(
                "AMEP_I2",
                f"{step.step_kind} steps are forbidden on the 'admin' surface.",
                step_index=idx,
            )
        if step.allowed_tools is not None:
            allowed_dual = SURFACE_ALLOWED_TOOLS[step.surface] | ALLOWED_EPHEMERAL_TOOLS
            if not step.allowed_tools.issubset(allowed_dual):
                _raise_att(
                    "AMEP_I4",
                    f"allowed_tools contains tools forbidden on surface {step.surface!r}.",
                    step_index=idx,
                )
            if step.step_kind == "ephemeral_token" and step.allowed_tools.isdisjoint(
                SURFACE_ALLOWED_EPHEMERAL_TOOLS[step.surface]
            ):
                _raise_att(
                    "AMEP_I4",
                    f"Ephemeral token allowed_tools lacks any valid {step.surface!r} surface tool.",
                    step_index=idx,
                )
        return
    if step.allowed_tools is not None and not step.allowed_tools.issubset(
        SURFACE_ALLOWED_TOOLS[step.surface]
    ):
        _raise_att(
            "AMEP_I4",
            f"allowed_tools contains tools outside surface {step.surface!r} allowlist.",
            step_index=idx,
        )


def _validate_single_step_core(step: DelegationStep, idx: int, now_ns: int) -> None:
    """Validate liveness, credential fingerprint, mask, and timing bounds for one step."""
    if not step.active:
        _raise_rev(
            "Delegation chain contains an inactive or revoked link.",
            step_index=idx,
            token_fingerprint_12=step.token_fingerprint_12,
        )
    if step.step_kind in CREDENTIAL_STEP_KINDS and step.token_fingerprint_12 is None:
        _raise_att(
            "AMEP_I2",
            f"Credential step {step.step_kind!r} requires a non-None token_fingerprint_12.",
            step_index=idx,
        )
    if not (0 <= step.capability_mask <= _MAX_CAPABILITY_MASK):
        _raise_att("AMEP_I3", "capability_mask must be in [0, 255].", step_index=idx)
    if step.expires_at_mono_ns is not None and step.expires_at_mono_ns <= now_ns:
        _raise_att("AMEP_I5", "Delegation step has expired.", step_index=idx)
    if step.issued_at_mono_ns is not None:
        if step.issued_at_mono_ns > now_ns:
            _raise_att(
                "AMEP_I5",
                "Delegation step issued_at_mono_ns cannot be in the future.",
                step_index=idx,
            )
        if (
            step.expires_at_mono_ns is not None
            and step.issued_at_mono_ns >= step.expires_at_mono_ns
        ):
            _raise_att(
                "AMEP_I5",
                "Delegation step issued_at_mono_ns must precede expires_at_mono_ns.",
                step_index=idx,
            )
    if step.remaining_calls is not None and step.remaining_calls < 0:
        _raise_att("AMEP_I5", "remaining_calls must be non-negative.", step_index=idx)


def _validate_ephemeral_step(step: DelegationStep, idx: int) -> None:
    """Validate ephemeral read-only caps on tools, mask, call budget, issued_at, and TTL."""
    if (step.capability_mask & ~int(Capability.VIEW)) != 0:
        _raise_att("AMEP_I3", "Ephemeral tokens may only carry VIEW capability.", step_index=idx)
    if (
        step.allowed_tools is None
        or not (1 <= len(step.allowed_tools) <= MAX_EPHEMERAL_TOOLS)
        or not step.allowed_tools.issubset(ALLOWED_EPHEMERAL_TOOLS)
    ):
        _raise_att(
            "AMEP_I4",
            "Ephemeral token allowed_tools must contain 1..4 read-only allowed tools.",
            step_index=idx,
        )
    if step.remaining_calls is None or step.remaining_calls > MAX_EPHEMERAL_CALLS:
        _raise_att(
            "AMEP_I5",
            f"Ephemeral token remaining_calls must be explicit and <= {MAX_EPHEMERAL_CALLS}.",
            step_index=idx,
        )
    if step.expires_at_mono_ns is None:
        _raise_att(
            "AMEP_I5",
            "Ephemeral token expires_at_mono_ns is required.",
            step_index=idx,
        )
    if step.issued_at_mono_ns is None:
        _raise_att(
            "AMEP_I5",
            "Ephemeral token issued_at_mono_ns is required.",
            step_index=idx,
        )
    if (step.expires_at_mono_ns - step.issued_at_mono_ns) > MAX_EPHEMERAL_TTL_NS:
        _raise_att(
            "AMEP_I5",
            "Ephemeral token TTL exceeds maximum 3600 seconds.",
            step_index=idx,
        )


def _validate_pair_narrowing(  # noqa: C901
    parent: DelegationStep,
    child: DelegationStep,
    child_idx: int,
    root_max_depth: int,
) -> None:
    """Validate monotonic narrowing between adjacent (parent, child) steps."""
    if (
        child.depth != parent.depth + 1
        or child.depth > root_max_depth
        or child.depth > child.max_depth
        or child.max_depth > parent.max_depth
    ):
        _raise_att(
            "AMEP_I1",
            "Delegation depth must advance by 1 and remain within root max_depth.",
            step_index=child_idx,
        )
    if child.principal_id != parent.principal_id or (
        parent.agent_principal_id is not None
        and child.agent_principal_id != parent.agent_principal_id
    ):
        _raise_att(
            "AMEP_I2",
            "Delegation principal identity cannot widen or switch mid-chain.",
            step_index=child_idx,
        )
    if parent.surface is not None and child.surface != parent.surface:
        _raise_att("AMEP_I2", "Delegation surface cannot switch mid-chain.", step_index=child_idx)
    # Documented exception: root session(depth=0, surface=None) may narrow to "admin"
    # to support kb_adm_* API key introspection (kanban/security/mcp_keys.py:815-846).
    # All non-session parents and depth >= 1 sessions are strictly blocked from escalating.
    if (
        parent.surface is None
        and child.surface == "admin"
        and (parent.step_kind != "session" or parent.depth != 0)
    ):
        _raise_att(
            "AMEP_I2",
            "Non-session or non-root unsurfaced parent cannot escalate to 'admin' surface.",
            step_index=child_idx,
        )
    if not _is_subset_optional(parent.workspace_allowlist, child.workspace_allowlist):
        _raise_att(
            "AMEP_I2",
            "workspace_allowlist cannot widen beyond parent step.",
            step_index=child_idx,
        )
    if not _is_subset_optional(parent.project_allowlist, child.project_allowlist):
        _raise_att(
            "AMEP_I2",
            "project_allowlist cannot widen beyond parent step.",
            step_index=child_idx,
        )
    if (child.capability_mask & ~parent.capability_mask) != 0:
        _raise_att(
            "AMEP_I3",
            "capability_mask cannot widen beyond parent step.",
            step_index=child_idx,
        )
    parent_tools = (
        _normalize_tool_set(parent.allowed_tools, parent.surface or child.surface)
        if parent.allowed_tools is not None
        else None
    )
    child_tools = (
        _normalize_tool_set(child.allowed_tools, child.surface)
        if child.allowed_tools is not None
        else None
    )
    if not _is_subset_optional(parent_tools, child_tools):
        _raise_att(
            "AMEP_I4", "allowed_tools cannot widen beyond parent step.", step_index=child_idx
        )
    if parent.expires_at_mono_ns is not None and (
        child.expires_at_mono_ns is None or child.expires_at_mono_ns > parent.expires_at_mono_ns
    ):
        _raise_att(
            "AMEP_I5",
            "expires_at_mono_ns cannot extend beyond parent step.",
            step_index=child_idx,
        )
    if parent.remaining_calls is not None and (
        child.remaining_calls is None or child.remaining_calls > parent.remaining_calls
    ):
        _raise_att(
            "AMEP_I5",
            "remaining_calls cannot exceed parent step budget.",
            step_index=child_idx,
        )


def _resolve_chain_workspace(
    leaf: DelegationStep,
    leaf_idx: int,
    workspace_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """Validate optional caller workspace_id against leaf.workspace_allowlist."""
    if workspace_id is not None:
        raw_ws: object = workspace_id
        if not isinstance(raw_ws, uuid.UUID):
            _raise_att(
                "AMEP_I2",
                "workspace_id must be a uuid.UUID or None.",
                step_index=leaf_idx,
            )
        norm_ws = raw_ws if type(raw_ws) is uuid.UUID else uuid.UUID(bytes=raw_ws.bytes)
        if leaf.workspace_allowlist is not None and norm_ws not in leaf.workspace_allowlist:
            _raise_att(
                "AMEP_I2",
                "Requested workspace_id is outside leaf workspace_allowlist.",
                step_index=leaf_idx,
            )
        return norm_ws
    if leaf.workspace_allowlist and len(leaf.workspace_allowlist) == 1:
        return next(iter(leaf.workspace_allowlist))
    return None


def verify_attenuation_chain(
    steps: Sequence[DelegationStep],
    *,
    now_mono_ns: int | None = None,
    workspace_id: uuid.UUID | None = None,
    rls_tx_epoch: int | str | None = None,
    request_id: str = "amep-chain",
) -> LemmaWitness[AttenuatedDelegationProven]:
    """Verify AMEP I1..I6 across steps and mint LemmaWitness[AttenuatedDelegationProven]."""
    if not steps:
        _raise_att("AMEP_I1", "Delegation chain must contain at least one root step.")
    now_ns: object = time.monotonic_ns() if now_mono_ns is None else now_mono_ns
    if isinstance(now_ns, bool) or not isinstance(now_ns, int):
        _raise_att("AMEP_I5", "now_mono_ns must be an integer.")

    root = steps[0]
    if root.depth != 0 or not (0 <= root.max_depth <= MAX_DELEGATION_DEPTH):
        _raise_att(
            "AMEP_I1",
            f"Root step must start at depth 0 with 0 <= max_depth <= {MAX_DELEGATION_DEPTH}.",
            step_index=0,
        )

    for idx, step in enumerate(steps):
        _validate_single_step_core(step, idx, now_ns)
        if idx > 0:
            _validate_pair_narrowing(steps[idx - 1], step, idx, root.max_depth)
        if step.step_kind == "ephemeral_token":
            _validate_ephemeral_step(step, idx)
        _validate_surface_tools(step, idx)

    leaf = steps[-1]
    resolved_ws = _resolve_chain_workspace(leaf, len(steps) - 1, workspace_id)
    ttl_ns = DEFAULT_WITNESS_TTL_NS
    if leaf.expires_at_mono_ns is not None:
        ttl_ns = min(DEFAULT_WITNESS_TTL_NS, leaf.expires_at_mono_ns - now_ns)

    return _mint_witness(
        lemma_id="INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        principal_id=leaf.principal_id,
        agent_principal_id=leaf.agent_principal_id,
        workspace_id=resolved_ws,
        object_id=None,
        capability_mask=leaf.capability_mask,
        rls_tx_epoch=rls_tx_epoch,
        request_id=request_id,
        issued_at_mono_ns=now_ns,
        ttl_ns=ttl_ns,
        delegation_depth=leaf.depth,
        surface=leaf.surface,
        project_allowlist=leaf.project_allowlist,
        allowed_tools=leaf.allowed_tools,
        remaining_calls=leaf.remaining_calls,
        token_fingerprint_12=leaf.token_fingerprint_12,
    )
