# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Types and data structures for workflow gate decision evaluation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

MAX_GATE_TIMEOUT_MS: Final[int] = 3_600_000
DEFAULT_RC_DONE_GATE_TIMEOUT_MS: Final[int] = 1_800_000
MAX_REWORK_ATTEMPTS: Final[int] = 20
DEFAULT_MAX_REWORK_ATTEMPTS: Final[int] = 3


class GateEventType(StrEnum):
    """Event types for asynchronous transition gates."""

    DISPATCH = "workflow.gate.dispatch"
    PENDING = "workflow.gate.pending"
    APPROVED = "workflow.gate.approved"
    REJECTED = "workflow.gate.rejected"
    TIMED_OUT = "workflow.gate.timed_out"
    CANCELLED = "workflow.gate.cancelled"


class DeterministicGateType(StrEnum):
    """Deterministic non-LLM workflow transition gate types (KB-DEVSECOPS-ATTEST-01)."""

    COMMIT_SIGNATURE = "commit_signature"
    CI_CHECK_RUN = "ci_check_run"
    SLSA_PROVENANCE = "slsa_provenance"


@dataclass(frozen=True)
class ProvenanceGateVerdict:
    """Consolidated verdict payload from deterministic provenance gates."""

    decision: Literal["approve", "reject"]
    gate_type: str
    verified: bool
    reason_markdown: str
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LinkSpec:
    """Specification of an object link proposed by an agent gate."""

    link_type: Literal["RELATES_TO", "BLOCKS", "BLOCKED_BY", "VERIFIED_BY_DOC"]
    target: str


def resolve_effective_gate_timeout_ms(
    hook_timeout_ms: int | None = None,
    project_default_timeout_ms: int | None = None,
    agent_timeout_ms: int | None = None,
    fallback_default_ms: int = 60000,
) -> int:
    """Resolve effective workflow transition gate timeout with precedence and clamping.

    Precedence: hook -> project -> agent -> fallback (60000 ms).
    Result is strictly clamped to [1000, 3600000] ms (up to 60 minutes).
    """
    selected: int
    if isinstance(hook_timeout_ms, int) and not isinstance(hook_timeout_ms, bool):
        selected = hook_timeout_ms
    elif isinstance(project_default_timeout_ms, int) and not isinstance(
        project_default_timeout_ms, bool
    ):
        selected = project_default_timeout_ms
    elif isinstance(agent_timeout_ms, int) and not isinstance(agent_timeout_ms, bool):
        selected = agent_timeout_ms
    elif not isinstance(fallback_default_ms, bool):
        selected = fallback_default_ms
    else:
        selected = 60000
    return max(1000, min(MAX_GATE_TIMEOUT_MS, int(selected)))


def resolve_effective_max_rework_attempts(
    hook_max: int | None = None,
    project_default: int | None = None,
    fallback: int = DEFAULT_MAX_REWORK_ATTEMPTS,
) -> int:
    """Resolve effective rework breaker limit with explicit None checks (0 means disabled).

    Precedence: hook_max -> project_default -> fallback (3), clamped to [0, 20].
    """
    selected: int
    if isinstance(hook_max, int) and not isinstance(hook_max, bool):
        selected = hook_max
    elif isinstance(project_default, int) and not isinstance(project_default, bool):
        selected = project_default
    elif not isinstance(fallback, bool):
        selected = fallback
    else:
        selected = DEFAULT_MAX_REWORK_ATTEMPTS
    return max(0, min(MAX_REWORK_ATTEMPTS, int(selected)))


def compute_rework_remaining_attempts(
    streak: int,
    max_attempts: int,
    *,
    is_tripped: bool = False,
) -> int | None:
    """Return remaining failed attempts before lockout, or None when breaker is disabled."""
    if max_attempts <= 0:
        return None
    if is_tripped:
        return 0
    return max(0, max_attempts - max(0, streak))


def format_rework_countdown_warning(
    streak: int,
    max_attempts: int,
    *,
    is_tripped: bool,
) -> str | None:
    """Format human-facing countdown warning when rework breaker is enabled."""
    if max_attempts <= 0:
        return None
    if is_tripped:
        return "This ticket is now locked and requires human intervention to clear"
    remaining = max(0, max_attempts - streak)
    if remaining == 0:
        return "This ticket is now locked and requires human intervention to clear"
    if remaining == 1:
        return (
            "This ticket will become locked, requiring human intervention, "
            "in 1 more failed attempt"
        )
    return (
        f"This ticket will become locked, requiring human intervention, "
        f"in {remaining} more failed attempts"
    )


@dataclass(frozen=True)
class GateDecision:
    """Parsed and validated decision produced by an AI transition gate."""

    decision: Literal["approve", "reject"]
    reason_markdown: str
    field_updates: Mapping[str, Any] = field(default_factory=dict)
    add_labels: tuple[str, ...] = ()
    add_links: tuple[LinkSpec, ...] = ()
    cited_files: tuple[str, ...] = ()
    verdict_sha256: bytes = b""
    latency_ms: int = 0
    grade: str | None = None
