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
import uuid  # noqa: TC003  # Required at runtime for dataclass field annotations
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, NoReturn

from kanban.security.lemmas.primitives import Capability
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
    "MAX_DELEGATION_DEPTH",
    "MAX_EPHEMERAL_CALLS",
    "MAX_EPHEMERAL_TOOLS",
    "MAX_EPHEMERAL_TTL_NS",
    "DelegationAttenuationError",
    "DelegationRevokedError",
    "DelegationStep",
    "DelegationStepKind",
    "fingerprint_token_12",
    "verify_attenuation_chain",
]

MAX_DELEGATION_DEPTH: Final[int] = 4
MAX_EPHEMERAL_CALLS: Final[int] = 25
MAX_EPHEMERAL_TTL_NS: Final[int] = 3_600_000_000_000
MAX_EPHEMERAL_TOOLS: Final[int] = 4
_MAX_CAPABILITY_MASK: Final[int] = 0xFF
_FINGERPRINT_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{12}$")

ALLOWED_EPHEMERAL_TOOLS: Final[frozenset[str]] = frozenset(
    {"search_tickets", "read_ticket", "search_knowledge", "read_doc", "search"}
)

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


@dataclass(frozen=True, slots=True)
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
    surface: str | None = None
    issued_at_mono_ns: int | None = None

    def __post_init__(self) -> None:
        """Reject raw secrets in token_fingerprint_12 and malformed container/numeric inputs."""
        fp: object = self.token_fingerprint_12
        if fp is not None and not (isinstance(fp, str) and _FINGERPRINT_RE.fullmatch(fp)):
            # Never interpolate the rejected value into exception text.
            msg = "token_fingerprint_12 must be 12 lowercase hex characters."
            raise ValueError(msg)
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


def _validate_single_step(step: DelegationStep, idx: int, now_ns: int) -> None:
    """Validate AMEP_I3..AMEP_I6 invariants for an individual delegation step."""
    if not step.active:
        _raise_rev(
            "Delegation chain contains an inactive or revoked link.",
            step_index=idx,
            token_fingerprint_12=step.token_fingerprint_12,
        )
    if not (0 <= step.capability_mask <= _MAX_CAPABILITY_MASK):
        _raise_att("AMEP_I3", "capability_mask must be in [0, 255].", step_index=idx)
    if step.expires_at_mono_ns is not None and step.expires_at_mono_ns <= now_ns:
        _raise_att("AMEP_I5", "Delegation step has expired.", step_index=idx)
    if step.remaining_calls is not None and step.remaining_calls < 0:
        _raise_att("AMEP_I5", "remaining_calls must be non-negative.", step_index=idx)
    if step.step_kind == "ephemeral_token":
        _validate_ephemeral_step(step, idx, now_ns)


def _validate_ephemeral_step(step: DelegationStep, idx: int, now_ns: int) -> None:
    """Validate ephemeral read-only caps on tools, mask, call budget, and TTL."""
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
    ttl_base = min(now_ns, step.issued_at_mono_ns) if step.issued_at_mono_ns is not None else now_ns
    if (step.expires_at_mono_ns - ttl_base) > MAX_EPHEMERAL_TTL_NS:
        _raise_att(
            "AMEP_I5",
            "Ephemeral token TTL exceeds maximum 3600 seconds.",
            step_index=idx,
        )


def _validate_pair_narrowing(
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
    now_ns = time.monotonic_ns() if now_mono_ns is None else now_mono_ns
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
        _validate_single_step(step, idx, now_ns)
        if idx > 0:
            _validate_pair_narrowing(steps[idx - 1], step, idx, root.max_depth)

    leaf = steps[-1]
    ttl_ns = DEFAULT_WITNESS_TTL_NS
    if leaf.expires_at_mono_ns is not None:
        ttl_ns = min(DEFAULT_WITNESS_TTL_NS, leaf.expires_at_mono_ns - now_ns)
    resolved_ws = workspace_id
    if resolved_ws is None and leaf.workspace_allowlist and len(leaf.workspace_allowlist) == 1:
        resolved_ws = next(iter(leaf.workspace_allowlist))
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
    )
