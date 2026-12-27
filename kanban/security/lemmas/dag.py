"""Acyclic 4-tier LemmaDAG with Merkle constant reflection and staleness propagation.

Enforces Tamarin-inspired structural rules:
- Tier rank monotonicity (`SOURCES` cannot depend on `REUSE | INVARIANT | THEOREM`;
  higher tiers may only depend on lower or equal tiers),
- Cycle rejection via 3-color DFS with deterministic cycle path reporting,
- Live policy constant reflection (`SCOPE_CAPABILITY_MAP`, `SURFACE_ALLOWED_SCOPES`,
  `REQUIRED_APPROVER_TIERS`, `TOOL_REQUIRED_CAPABILITIES`), and
- Automatic downstream `STALE_DEPENDENCY` invalidation whenever an upstream lemma
  fails or its `spec_sha256` drifts from a pinned expectation.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from kanban.security.lemmas import primitives as _primitives
from kanban.security.lemmas.ast import length_prefixed_sha256
from kanban.security.lemmas.prover import FiniteDomainProver
from kanban.security.lemmas.types import (
    ComplexityMetrics,
    LemmaProofResult,
    LemmaSpec,
    LemmaTier,
    ProofVerdict,
    tier_rank,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = [
    "CatalogProofReport",
    "LemmaDAG",
    "LemmaDAGError",
    "compute_reflected_constants_sha256",
]


class LemmaDAGError(ValueError):
    """Raised when a LemmaDAG violates uniqueness, tier ordering, or acyclicity."""


def compute_reflected_constants_sha256() -> str:
    """Hash live Python security constant tables into a single length-prefixed SHA-256."""
    from kanban.security.lemmas import attenuation as _attenuation  # noqa: PLC0415

    parts: list[str] = ["kb-reflected-policy-constants/v2"]

    parts.extend(("SCOPE_CAPABILITY_MAP", str(len(_primitives.SCOPE_CAPABILITY_MAP))))
    for scope_key, cap in sorted(_primitives.SCOPE_CAPABILITY_MAP.items()):
        parts.extend((scope_key, str(int(cap))))

    parts.extend(("SURFACE_KEY_PREFIXES", str(len(_primitives.SURFACE_KEY_PREFIXES))))
    for surf, prefix in sorted(_primitives.SURFACE_KEY_PREFIXES.items()):
        parts.extend((surf, prefix))

    parts.extend(("SURFACE_ALLOWED_SCOPES", str(len(_primitives.SURFACE_ALLOWED_SCOPES))))
    for surf, scopes in sorted(_primitives.SURFACE_ALLOWED_SCOPES.items()):
        parts.extend((surf, str(len(scopes)), *sorted(scopes)))

    parts.extend(("ALLOWED_SURFACES", str(len(_primitives.ALLOWED_SURFACES))))
    parts.extend(sorted(_primitives.ALLOWED_SURFACES))

    parts.extend(("REQUIRED_APPROVER_TIERS", str(len(_primitives.REQUIRED_APPROVER_TIERS))))
    for (target_scope, cred_mode), approver_tier in sorted(
        _primitives.REQUIRED_APPROVER_TIERS.items()
    ):
        parts.extend((target_scope, cred_mode, "0" if approver_tier is None else "1"))
        if approver_tier is not None:
            parts.append(approver_tier)

    parts.extend(("TOOL_REQUIRED_CAPABILITIES", str(len(_primitives.TOOL_REQUIRED_CAPABILITIES))))
    for tool_name, req_cap in sorted(_primitives.TOOL_REQUIRED_CAPABILITIES.items()):
        parts.extend((tool_name, str(int(req_cap))))

    parts.extend(("MUTATING_SCOPED_TOOLS", str(len(_primitives.MUTATING_SCOPED_TOOLS))))
    parts.extend(sorted(_primitives.MUTATING_SCOPED_TOOLS))

    parts.extend(("ADMIN_DESTRUCTIVE_ACTIONS", str(len(_primitives.ADMIN_DESTRUCTIVE_ACTIONS))))
    parts.extend(sorted(_primitives.ADMIN_DESTRUCTIVE_ACTIONS))

    parts.extend(("ADMIN_WRITE_PREFIXES", str(len(_primitives.ADMIN_WRITE_PREFIXES))))
    parts.extend(_primitives.ADMIN_WRITE_PREFIXES)

    parts.extend(("ADMIN_WRITE_ACTIONS", str(len(_primitives.ADMIN_WRITE_ACTIONS))))
    parts.extend(sorted(_primitives.ADMIN_WRITE_ACTIONS))

    parts.extend(("ALLOWED_EPHEMERAL_TOOLS", str(len(_attenuation.ALLOWED_EPHEMERAL_TOOLS))))
    parts.extend(sorted(_attenuation.ALLOWED_EPHEMERAL_TOOLS))

    parts.extend(
        (
            "AMEP_SCALAR_LIMITS",
            "MAX_DELEGATION_DEPTH",
            str(int(_attenuation.MAX_DELEGATION_DEPTH)),
            "MAX_EPHEMERAL_CALLS",
            str(int(_attenuation.MAX_EPHEMERAL_CALLS)),
            "MAX_EPHEMERAL_TTL_NS",
            str(int(_attenuation.MAX_EPHEMERAL_TTL_NS)),
            "MAX_EPHEMERAL_TOOLS",
            str(int(_attenuation.MAX_EPHEMERAL_TOOLS)),
        )
    )

    return length_prefixed_sha256(*parts)


@dataclass(frozen=True, slots=True)
class CatalogProofReport:
    """Aggregate machine-checked verification report across a complete LemmaDAG."""

    schema_version: str
    catalog_merkle_root: str
    reflected_constants_sha256: str
    all_proven: bool
    total_duration_ms: float
    results: tuple[LemmaProofResult, ...]
    summary_counts: Mapping[str, int]

    def to_dict(self) -> dict[str, Any]:
        """Serialize report into a JSON-safe dictionary (`kb-lemma-report/v1`)."""
        return {
            "schema_version": self.schema_version,
            "catalog_merkle_root": self.catalog_merkle_root,
            "reflected_constants_sha256": self.reflected_constants_sha256,
            "all_proven": self.all_proven,
            "total_duration_ms": round(self.total_duration_ms, 3),
            "summary_counts": dict(self.summary_counts),
            "lemmas": [r.to_dict() for r in self.results],
        }


def _index_unique_specs(specs: Iterable[LemmaSpec]) -> dict[str, LemmaSpec]:
    """Index LemmaSpecs by ID and enforce non-empty uniqueness."""
    by_id: dict[str, LemmaSpec] = {}
    for spec in specs:
        if spec.lemma_id in by_id:
            msg = f"Duplicate lemma_id in LemmaDAG: {spec.lemma_id!r}"
            raise LemmaDAGError(msg)
        by_id[spec.lemma_id] = spec
    if not by_id:
        msg = "LemmaDAG requires at least one LemmaSpec"
        raise LemmaDAGError(msg)
    return by_id


def _validate_dependencies_and_tiers(by_id: Mapping[str, LemmaSpec]) -> None:
    """Enforce dependency existence, self-cycle rejection, and Tamarin tier ordering."""
    for spec in by_id.values():
        node_rank = tier_rank(spec.tier)
        for dep_id in spec.depends_on:
            dep = by_id.get(dep_id)
            if dep is None:
                msg = f"Lemma {spec.lemma_id!r} depends on unknown lemma {dep_id!r}"
                raise LemmaDAGError(msg)
            if dep_id == spec.lemma_id:
                msg = f"Self-dependency cycle on lemma {spec.lemma_id!r}"
                raise LemmaDAGError(msg)
            if spec.tier == LemmaTier.SOURCES and dep.tier != LemmaTier.SOURCES:
                msg = (
                    f"[sources] lemma {spec.lemma_id!r} cannot depend on "
                    f"[{dep.tier.value}] lemma {dep_id!r}"
                )
                raise LemmaDAGError(msg)
            if tier_rank(dep.tier) > node_rank:
                msg = (
                    f"Tier inversion: [{spec.tier.value}] {spec.lemma_id!r} cannot "
                    f"depend on higher-tier [{dep.tier.value}] {dep_id!r}"
                )
                raise LemmaDAGError(msg)


def _topological_sort_specs(by_id: Mapping[str, LemmaSpec]) -> tuple[str, ...]:
    """Perform 3-color DFS cycle detection and return deterministic topological order."""
    unvisited = 0
    visiting = 1
    visited = 2
    state: dict[str, int] = {}
    stack: list[str] = []
    topo_ids: list[str] = []

    def _dfs(lid: str) -> None:
        state[lid] = visiting
        stack.append(lid)
        for dep_id in sorted(by_id[lid].depends_on):
            dep_state = state.get(dep_id, unvisited)
            if dep_state == visiting:
                cycle_start = stack.index(dep_id)
                cycle_path = " -> ".join([*stack[cycle_start:], dep_id])
                msg = f"Cycle detected in LemmaDAG: {cycle_path}"
                raise LemmaDAGError(msg)
            if dep_state == unvisited:
                _dfs(dep_id)
        stack.pop()
        state[lid] = visited
        topo_ids.append(lid)

    for lid in sorted(by_id):
        if state.get(lid, unvisited) == unvisited:
            _dfs(lid)
    return tuple(topo_ids)


def _compute_merkle_map(
    by_id: Mapping[str, LemmaSpec],
    topo_ids: Sequence[str],
    constants_sha256: str,
) -> dict[str, str]:
    """Compute transitive Merkle hashes across topological lemma order."""
    merkle_by_id: dict[str, str] = {}
    for lid in topo_ids:
        spec = by_id[lid]
        dep_merkles = [merkle_by_id[d] for d in sorted(spec.depends_on)]
        merkle_by_id[lid] = length_prefixed_sha256(
            "kb-lemma-merkle/v1",
            spec.lemma_id,
            spec.spec_sha256,
            constants_sha256,
            *dep_merkles,
        )
    return merkle_by_id


class LemmaDAG:
    """Immutable validated DAG of compositional security lemmas and theorems."""

    def __init__(self, specs: Iterable[LemmaSpec]) -> None:
        """Validate uniqueness, dependency existence, tier rank, and acyclicity."""
        by_id = _index_unique_specs(specs)
        _validate_dependencies_and_tiers(by_id)
        topo_ids = _topological_sort_specs(by_id)
        constants_sha256 = compute_reflected_constants_sha256()
        merkle_by_id = _compute_merkle_map(by_id, topo_ids, constants_sha256)

        self._specs = by_id
        self._topo_ids = topo_ids
        self._constants_sha256 = constants_sha256
        self._merkle_by_id = merkle_by_id
        self._catalog_merkle_root = length_prefixed_sha256(
            "kb-lemma-catalog-root/v1",
            self._constants_sha256,
            *(merkle_by_id[lid] for lid in sorted(merkle_by_id)),
        )

    @property
    def catalog_merkle_root(self) -> str:
        """Return transitive SHA-256 Merkle root covering all specs and constants."""
        return self._catalog_merkle_root

    @property
    def reflected_constants_sha256(self) -> str:
        """Return SHA-256 digest of reflected live runtime policy constants."""
        return self._constants_sha256

    def __len__(self) -> int:
        """Return total number of lemmas in the DAG."""
        return len(self._specs)

    def get(self, lemma_id: str) -> LemmaSpec:
        """Return LemmaSpec by ID, raising KeyError if absent."""
        return self._specs[lemma_id]

    def merkle_hash_for(self, lemma_id: str) -> str:
        """Return transitive Merkle SHA-256 for a specific lemma."""
        return self._merkle_by_id[lemma_id]

    def topological_specs(self) -> tuple[LemmaSpec, ...]:
        """Return all LemmaSpecs ordered dependencies-first."""
        return tuple(self._specs[lid] for lid in self._topo_ids)

    def with_replaced_lemma(
        self,
        updated_spec: LemmaSpec,
        *,
        pin_previous_hashes: bool = True,
    ) -> LemmaDAG:
        """Return a new LemmaDAG replacing `updated_spec.lemma_id`.

        When `pin_previous_hashes=True`, direct dependents of the replaced lemma
        retain a pin to the previous `spec_sha256` unless explicitly re-pinned,
        allowing tests and drift detectors to verify `STALE_DEPENDENCY` propagation.
        """
        target_id = updated_spec.lemma_id
        if target_id not in self._specs:
            msg = f"Cannot replace unknown lemma_id {target_id!r}"
            raise LemmaDAGError(msg)
        old_hash = self._specs[target_id].spec_sha256
        new_specs: list[LemmaSpec] = []
        for lid, existing in self._specs.items():
            if lid == target_id:
                new_specs.append(updated_spec)
            elif pin_previous_hashes and target_id in existing.depends_on:
                existing_pins = dict(existing.pinned_dep_hashes)
                existing_pins.setdefault(target_id, old_hash)
                new_specs.append(
                    replace(existing, pinned_dep_hashes=tuple(sorted(existing_pins.items())))
                )
            else:
                new_specs.append(existing)
        return LemmaDAG(new_specs)

    def _validate_strict_expected_keys(
        self,
        expected_spec_hashes: Mapping[str, str] | None,
    ) -> None:
        if expected_spec_hashes is None:
            msg = "strict_expected_keys=True requires expected_spec_hashes"
            raise LemmaDAGError(msg)
        dag_keys = set(self._specs)
        provided_keys = set(expected_spec_hashes)
        missing_keys = sorted(dag_keys - provided_keys)
        unexpected_keys = sorted(provided_keys - dag_keys)
        if missing_keys or unexpected_keys:
            msg = (
                "expected_spec_hashes key mismatch under strict_expected_keys=True: "
                f"missing={missing_keys}, unexpected={unexpected_keys}"
            )
            raise LemmaDAGError(msg)
        invalid_value_keys: list[str] = []
        for k, v in expected_spec_hashes.items():
            raw_v: object = v
            if not isinstance(raw_v, str) or not raw_v.strip():
                invalid_value_keys.append(k)
        invalid_value_keys.sort()
        if invalid_value_keys:
            msg = (
                "expected_spec_hashes contains None or non-string/empty hash values "
                f"under strict_expected_keys=True: invalid={invalid_value_keys}"
            )
            raise LemmaDAGError(msg)

    def prove_all(
        self,
        prover: FiniteDomainProver | None = None,
        *,
        verify_canaries: bool = True,
        expected_spec_hashes: Mapping[str, str] | None = None,
        strict_expected_keys: bool = False,
    ) -> CatalogProofReport:
        """Prove all lemmas in topological order, propagating upstream staleness."""
        if strict_expected_keys:
            self._validate_strict_expected_keys(expected_spec_hashes)
        t0 = time.perf_counter()
        engine = prover if prover is not None else FiniteDomainProver()
        results_by_id: dict[str, LemmaProofResult] = {}

        for lid in self._topo_ids:
            spec = self._specs[lid]
            merkle = self._merkle_by_id[lid]
            stale_reasons: list[str] = []

            if expected_spec_hashes is not None:
                expected_self = expected_spec_hashes.get(lid)
                if expected_self is not None and expected_self != spec.spec_sha256:
                    stale_reasons.append(
                        f"Spec hash drifted on {lid}: expected {expected_self[:12]}, "
                        f"got {spec.spec_sha256[:12]}"
                    )

            pin_map = dict(spec.pinned_dep_hashes)
            for dep_id in sorted(spec.depends_on):
                dep_spec = self._specs[dep_id]
                dep_res = results_by_id[dep_id]
                pinned_hash = pin_map.get(dep_id)
                if pinned_hash is not None and dep_spec.spec_sha256 != pinned_hash:
                    stale_reasons.append(
                        f"Upstream {dep_id} spec_sha256 drifted from pinned {pinned_hash[:12]} "
                        f"to {dep_spec.spec_sha256[:12]}"
                    )
                if dep_res.verdict != ProofVerdict.PROVEN:
                    stale_reasons.append(
                        f"Upstream {dep_id} not PROVEN (verdict={dep_res.verdict.value})"
                    )

            if stale_reasons:
                results_by_id[lid] = LemmaProofResult(
                    lemma_id=lid,
                    tier=spec.tier,
                    domain=spec.domain,
                    spec_sha256=spec.spec_sha256,
                    merkle_sha256=merkle,
                    verdict=ProofVerdict.STALE_DEPENDENCY,
                    non_vacuous_witness=None,
                    counterexample=None,
                    complexity=ComplexityMetrics(
                        permutations_checked=0,
                        seed_node_counts=(),
                        max_bdd_nodes=0,
                        mean_bdd_nodes=0.0,
                        node_count_cv=0.0,
                        solve_time_ms=0.0,
                        stable=True,
                    ),
                    canaries_killed=0,
                    canaries_total=len(spec.mutation_canaries),
                    stale_reasons=tuple(stale_reasons),
                )
            else:
                results_by_id[lid] = engine.prove_lemma(
                    spec, merkle_sha256=merkle, verify_canaries=verify_canaries
                )

        ordered_results = tuple(results_by_id[lid] for lid in self._topo_ids)
        counts: dict[str, int] = {v.value: 0 for v in ProofVerdict}
        for res in ordered_results:
            counts[res.verdict.value] += 1
        counts["total"] = len(ordered_results)

        total_ms = (time.perf_counter() - t0) * 1000.0
        all_proven = all(r.verdict == ProofVerdict.PROVEN for r in ordered_results)

        return CatalogProofReport(
            schema_version="kb-lemma-report/v1",
            catalog_merkle_root=self._catalog_merkle_root,
            reflected_constants_sha256=self._constants_sha256,
            all_proven=all_proven,
            total_duration_ms=total_ms,
            results=ordered_results,
            summary_counts=counts,
        )
