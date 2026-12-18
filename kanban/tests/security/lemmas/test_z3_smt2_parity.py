# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Independent Z3 SMT-LIB2 cross-verification of the 32-lemma security catalog (KAN-855).

Verifies that 100% of `.smt2` formulas exported by `kanban.security.lemmas.smt2` agree
with Microsoft Research Z3 (`z3-solver` in `[dependency-groups] dev` only):
1. Every canonical lemma refutation `(Assumptions AND NOT Obligation)` is `unsat` in Z3.
2. Every canonical lemma's assumptions `SAT(Assumptions)` are `sat` (non-vacuous) in Z3.
3. Every registered `MutationCanary` refutation is `sat` (killed with a model) in Z3.
"""

from __future__ import annotations

import z3

from kanban.security.lemmas.ast import BoolConst
from kanban.security.lemmas.catalog import build_canonical_lemma_dag
from kanban.security.lemmas.prover import FiniteDomainProver
from kanban.security.lemmas.smt2 import export_catalog_smt2, export_lemma_smt2
from kanban.security.lemmas.types import LemmaSpec, ProofVerdict


def _z3_check_smt2(script: str) -> z3.CheckSatResult:
    ctx = z3.Context()
    solver = z3.Solver(ctx=ctx)
    solver.from_string(script)
    return solver.check()


def test_z3_proves_all_32_canonical_lemmas_and_non_vacuity() -> None:
    """Every canonical lemma refutation is UNSAT in Z3 and non-vacuous (Assumptions SAT)."""
    dag = build_canonical_lemma_dag()
    prover = FiniteDomainProver(permutations=2)
    report = dag.prove_all(prover, verify_canaries=False)
    robdd_results = {res.lemma_id: res for res in report.results}
    smt2_scripts = export_catalog_smt2(dag)

    assert len(smt2_scripts) == 32

    for lemma_id, script in smt2_scripts.items():
        spec = dag.get(lemma_id)
        assert robdd_results[lemma_id].verdict == ProofVerdict.PROVEN

        # 1. Refutation check: Assumptions AND NOT Obligation must be UNSAT in Z3
        assert _z3_check_smt2(script) == z3.unsat, f"Z3 found counterexample for {lemma_id}"

        # 2. Non-vacuity check: Assumptions AND NOT False (== Assumptions) must be SAT in Z3
        non_vacuity_spec = LemmaSpec(
            lemma_id=f"{lemma_id}__NON_VACUITY",
            tier=spec.tier,
            domain=spec.domain,
            title=spec.title,
            description=spec.description,
            assumptions=spec.assumptions,
            obligation=BoolConst(value=False),
        )
        non_vacuity_smt2 = export_lemma_smt2(non_vacuity_spec)
        assert _z3_check_smt2(non_vacuity_smt2) == z3.sat, (
            f"Z3 detected vacuous assumptions on {lemma_id}"
        )


def test_z3_kills_all_23_mutation_canaries() -> None:
    """Every registered defective MutationCanary yields SAT (counterexample) in Z3."""
    dag = build_canonical_lemma_dag()
    canaries = [
        (base_spec, canary)
        for base_spec in dag.topological_specs()
        for canary in base_spec.mutation_canaries
    ]
    assert len(canaries) == 23

    for base_spec, canary in canaries:
        mutated_spec = LemmaSpec(
            lemma_id=f"{base_spec.lemma_id}__CANARY_{canary.canary_id}",
            tier=base_spec.tier,
            domain=base_spec.domain,
            title=f"Canary {canary.canary_id}",
            description=canary.description,
            assumptions=(
                canary.defective_assumptions
                if canary.defective_assumptions is not None
                else base_spec.assumptions
            ),
            obligation=(
                canary.defective_obligation
                if canary.defective_obligation is not None
                else base_spec.obligation
            ),
        )
        canary_smt2 = export_lemma_smt2(mutated_spec)
        assert _z3_check_smt2(canary_smt2) == z3.sat, (
            f"Mutation canary {canary.canary_id} on {base_spec.lemma_id} survived Z3!"
        )
