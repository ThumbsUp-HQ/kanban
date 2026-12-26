"""Core data structures, tiers, verdicts, and proof result contracts for lemmas."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

from kanban.security.lemmas.ast import (
    SymExpr,
    canonical_expr_bytes,
    length_prefixed_bytes,
    length_prefixed_sha256,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "TIER_ORDER",
    "AssignmentValue",
    "ComplexityMetrics",
    "CounterexampleModel",
    "LemmaDomain",
    "LemmaProofResult",
    "LemmaSpec",
    "LemmaTier",
    "MutationCanary",
    "ProofVerdict",
    "compute_spec_sha256",
    "tier_rank",
]

AssignmentValue = int | bool | str | tuple[int, ...]


class LemmaTier(StrEnum):
    """Tamarin-inspired 4-tier structural hierarchy for compositional lemmas."""

    SOURCES = "sources"
    REUSE = "reuse"
    INVARIANT = "invariant"
    THEOREM = "theorem"


TIER_ORDER: Final[dict[LemmaTier, int]] = {
    LemmaTier.SOURCES: 0,
    LemmaTier.REUSE: 1,
    LemmaTier.INVARIANT: 2,
    LemmaTier.THEOREM: 3,
}


def tier_rank(tier: LemmaTier) -> int:
    """Return numeric rank 0..3 for strict DAG tier monotonicity checks."""
    return TIER_ORDER[tier]


class ProofVerdict(StrEnum):
    """Machine-checked verification verdict for a security lemma or theorem."""

    PROVEN = "PROVEN"
    COUNTEREXAMPLE = "COUNTEREXAMPLE"
    STALE_DEPENDENCY = "STALE_DEPENDENCY"
    VACUOUS_ASSUMPTIONS = "VACUOUS_ASSUMPTIONS"
    COMPLEXITY_BUDGET_EXCEEDED = "COMPLEXITY_BUDGET_EXCEEDED"


class LemmaDomain(StrEnum):
    """Authoritative Kanban security asset/subsystem domain classification."""

    AUTH_AAL2 = "auth_aal2"
    OBO_RBAC = "obo_rbac"
    AGENT_MCP_ATTENUATION = "agent_mcp_attenuation"
    POSTGRES_RLS = "postgres_rls"
    OBJECT_GRAPH_LEDGER = "object_graph_ledger"
    HOSTILE_CONTENT_SECRETS = "hostile_content_secrets"


@dataclass(frozen=True, slots=True)
class ComplexityMetrics:
    """ROBDD node-count and seed-permutation stability metrics (measure-complexity)."""

    permutations_checked: int
    seed_node_counts: tuple[int, ...]
    max_bdd_nodes: int
    mean_bdd_nodes: float
    node_count_cv: float
    solve_time_ms: float
    stable: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialize metrics to JSON-safe dictionary."""
        return {
            "permutations_checked": self.permutations_checked,
            "seed_node_counts": list(self.seed_node_counts),
            "max_bdd_nodes": self.max_bdd_nodes,
            "mean_bdd_nodes": round(self.mean_bdd_nodes, 3),
            "node_count_cv": round(self.node_count_cv, 4),
            "solve_time_ms": round(self.solve_time_ms, 4),
            "stable": self.stable,
        }


@dataclass(frozen=True, slots=True)
class CounterexampleModel:
    """Concrete refutation assignment falsifying a lemma obligation."""

    assignments: dict[str, AssignmentValue]
    decoded_summary: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize counterexample model to JSON-safe dictionary."""
        serializable: dict[str, Any] = {
            k: list(v) if isinstance(v, tuple) else v for k, v in sorted(self.assignments.items())
        }
        return {
            "assignments": serializable,
            "decoded_summary": self.decoded_summary,
        }


@dataclass(frozen=True, slots=True)
class MutationCanary:
    """Defective implementation or obligation mutant that MUST yield COUNTEREXAMPLE."""

    canary_id: str
    description: str
    defective_assumptions: tuple[SymExpr, ...] | None = None
    defective_obligation: SymExpr | None = None

    def __post_init__(self) -> None:
        """Require at least one mutated assumption set or obligation."""
        if self.defective_assumptions is None and self.defective_obligation is None:
            msg = (
                f"MutationCanary {self.canary_id!r} requires "
                "defective_assumptions or defective_obligation"
            )
            raise ValueError(msg)


def _canonical_canary_bytes(canary: MutationCanary) -> bytes:
    """Serialize a MutationCanary with injective length-prefixed framing."""
    parts: list[bytes | str] = [
        "MutationCanary",
        canary.canary_id,
        canary.description,
    ]
    if canary.defective_assumptions is None:
        parts.append("0")
    else:
        parts.extend(
            (
                "1",
                str(len(canary.defective_assumptions)),
                *(canonical_expr_bytes(a) for a in canary.defective_assumptions),
            )
        )
    if canary.defective_obligation is None:
        parts.append("0")
    else:
        parts.extend(("1", canonical_expr_bytes(canary.defective_obligation)))
    return length_prefixed_bytes(*parts)


def compute_spec_sha256(  # noqa: PLR0913
    *,
    lemma_id: str,
    tier: LemmaTier,
    domain: LemmaDomain,
    assumptions: tuple[SymExpr, ...],
    obligation: SymExpr,
    depends_on: tuple[str, ...],
    drt_oracle_id: str | None = None,
    mutation_canaries: tuple[MutationCanary, ...] = (),
) -> str:
    """Compute canonical length-prefixed SHA-256 digest of a lemma's logical spec."""
    parts: list[bytes | str] = [
        "kb-lemma-spec/v2",
        lemma_id,
        tier.value,
        domain.value,
        str(len(assumptions)),
        *(canonical_expr_bytes(a) for a in assumptions),
        canonical_expr_bytes(obligation),
        str(len(depends_on)),
        *sorted(depends_on),
    ]
    if drt_oracle_id is None:
        parts.append("0")
    else:
        parts.extend(("1", drt_oracle_id))
    parts.append(str(len(mutation_canaries)))
    parts.extend(_canonical_canary_bytes(canary) for canary in mutation_canaries)
    return length_prefixed_sha256(*parts)


@dataclass(frozen=True, slots=True)
class LemmaSpec:
    """Immutable specification of a machine-checkable security lemma or theorem."""

    lemma_id: str
    tier: LemmaTier
    domain: LemmaDomain
    title: str
    description: str
    assumptions: tuple[SymExpr, ...]
    obligation: SymExpr
    depends_on: tuple[str, ...] = ()
    pinned_dep_hashes: tuple[tuple[str, str], ...] = ()
    entrypoints: tuple[str, ...] = ()
    assets: tuple[str, ...] = ()
    mutation_canaries: tuple[MutationCanary, ...] = ()
    drt_oracle_id: str | None = None
    spec_sha256: str = ""

    def __post_init__(self) -> None:
        """Populate canonical spec_sha256 if omitted."""
        if not self.lemma_id:
            msg = "LemmaSpec.lemma_id must be non-empty"
            raise ValueError(msg)
        if not self.spec_sha256:
            digest = compute_spec_sha256(
                lemma_id=self.lemma_id,
                tier=self.tier,
                domain=self.domain,
                assumptions=self.assumptions,
                obligation=self.obligation,
                depends_on=self.depends_on,
                drt_oracle_id=self.drt_oracle_id,
                mutation_canaries=self.mutation_canaries,
            )
            object.__setattr__(self, "spec_sha256", digest)


@dataclass(frozen=True, slots=True)
class LemmaProofResult:
    """Complete machine-checked proof result for a single LemmaSpec."""

    lemma_id: str
    tier: LemmaTier
    domain: LemmaDomain
    spec_sha256: str
    merkle_sha256: str
    verdict: ProofVerdict
    non_vacuous_witness: Mapping[str, AssignmentValue] | None
    counterexample: CounterexampleModel | None
    complexity: ComplexityMetrics
    canaries_killed: int
    canaries_total: int
    stale_reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Serialize proof result to JSON-safe dictionary."""
        witness_dict: dict[str, Any] | None = None
        if self.non_vacuous_witness is not None:
            witness_dict = {
                k: list(v) if isinstance(v, tuple) else v
                for k, v in sorted(self.non_vacuous_witness.items())
            }
        return {
            "lemma_id": self.lemma_id,
            "tier": self.tier.value,
            "domain": self.domain.value,
            "spec_sha256": self.spec_sha256,
            "merkle_sha256": self.merkle_sha256,
            "verdict": self.verdict.value,
            "non_vacuous_witness": witness_dict,
            "counterexample": (
                self.counterexample.to_dict() if self.counterexample is not None else None
            ),
            "complexity": self.complexity.to_dict(),
            "canaries_killed": self.canaries_killed,
            "canaries_total": self.canaries_total,
            "stale_reasons": list(self.stale_reasons),
        }
