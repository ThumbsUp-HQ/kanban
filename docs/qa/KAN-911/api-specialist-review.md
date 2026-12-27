Status: APPROVED

# API & Formal-Verification Specialist Review (Round 2) - KAN-911

- **Ticket:** `KAN-911` (`[KB-LEMMA-ASSUMP-01]`)
- **Reviewer:** `backend-architect` (Native Custom Subagent, Read-Only Audit)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-kan911-3286874c`
- **Reported Worktree Commit:** `2d7703a3b07e15ac7e28c843a2a8021734795adc` (code SHA in raw logs: `407ed4d35b5cbfb1f4648cd5ca09914eda676618`)

## 1. Round 1 Remediation Verification Against Live Source

1. **Fail-Closed `minted_aal_level` Bounds & Ephemeral Single-UUID Key Fallback (`kanban/security/lemmas/primitives.py`) - PASS:**
   - `_resolve_introspection_minted_aal` (`primitives.py:528-545`) returns `_MIN_AAL_LEVEL` (`1`) when `raw_aal` is a `bool`, non-`int`, `< 1`, or `> 3`.
   - `CredentialBoundary.from_introspection` (`primitives.py:645-702`) gates both explicit `has_aal2_provenance` and the admin `api_key` default on `aal2_eligible = minted_aal is None or minted_aal >= _AAL2_LEVEL`, and `CredentialBoundary.__post_init__` double-enforces clamping `has_aal2_provenance` to `False` when `minted_aal < 2` while `_validate_minted_aal_int` rejects out-of-range direct construction (`1..3`).
   - `allows_project_key` (`primitives.py:726-750`) preserves the single-UUID `ephemeral` pre-resolution fallback (`scope_tier == "ephemeral" and len(self.project_allowlist) == 1` when `project_key_allowlist` is empty) and explicitly documents the downstream UUID enforcement contract at `mcp/scoping.py:348-392` and `kanban/services/search.py:1303-1317`. Both downstream files were checked live and enforce `allows_project(uuid)` against `self.project_allowlist`.
   - Regression and property coverage verified in `kanban/tests/security/lemmas/test_wave_c1_prover_catalog_smt2.py` (including `4`, `99`, `aal_level=5`, and `test_hypothesis_from_introspection_aal_fail_closed`).

2. **Restored Obligation Predicates & Mutation Canaries (`kanban/security/lemmas/catalog.py`) - PASS:**
   - `INV_P6_65_67_GATE_60M_TTL_AND_FIXTURE_ISOLATION` (`catalog.py:1800-1895`) includes `SymImplies(SymUle(BitVecConst(10, 7), gate_timeout_min), SymUle(BitVecConst(5, 4), verdict_reserve_min))` in both `assumptions` and `obligation`, plus `CAN_MISSING_VERDICT_RESERVE_5M` and `CAN_BENCHMARK_FIXTURE_ROLLUP_LEAK` (keeping the rest of the gate/TTL constraints intact so each mutation kills cleanly on its intended defect).
   - `INV_AMEP_DELEGATION_ATTENUATION_CHAIN` (`catalog.py:2015-2120`) enforces `SymUlt(BitVecConst(0, 6), leaf_ttl_min)` inside `is_ephemeral_leaf` in both `assumptions` and `obligation`, plus `CAN_EPHEMERAL_LEAF_ZERO_TTL` (omitting only the `> 0` lower bound so `leaf_ttl_min == 0` produces the counterexample).
   - Catalog totals verified in `kanban/tests/security/lemmas/test_z3_smt2_parity.py` (`len(smt2_scripts) == 39`, `len(canaries) == 50`) and `kanban/tests/security/lemmas/test_dag_catalog_and_drt.py` (`39` lemmas, `K=8`, `50` canaries).

3. **Recursive Conjunction-Guarded Nested `SymImplies` Non-Vacuity (`prover.py`, `smt2.py`) - PASS:**
   - `extract_obligation_antecedents` (`kanban/security/lemmas/prover.py:725-745`) recursively yields `(A, A AND B)` for `A => (B => C)` and traverses `SymAnd` operands at arbitrary depth while correctly stopping at `SymOr` and `SymNot` so disjuncts are never over-constrained.
   - Both `_verify_antecedent_non_vacuity` (`prover.py`) and `export_lemma_smt2` (`kanban/security/lemmas/smt2.py:160-248`) consume `extract_obligation_antecedents`, emitting matching `(push 1)/(check-sat)/(pop 1)` companion `sat` scopes before the final refutation `unsat` check.
   - `test_nested_symimplies_vacuity_and_canary_budget_accounting` confirms `A => (B => False)` under `A => ~B` returns `ProofVerdict.VACUOUS_ASSUMPTIONS` and emits `(and outer_a inner_b)` with `2` push blocks.

4. **Canary Budget Accounting, `dag.py` Strict Keys, `smt2.py` Header Guard, `ast.py` Docstring, Z3 Failure Behavior & Warning Hygiene - PASS:**
   - `_build_budget_exceeded_metrics` (`prover.py:842-872`) paired with `in_canary_phase` (`prover.py:918`, `prover.py:1078-1102`) avoids the off-by-1 `seed_node_counts` mismatch when `_ComplexityBudgetExceededError` fires inside step-4 canary verification and sets `max_bdd_nodes` against `canary_cap = max(max_nodes, MAX_BDD_NODES_PER_LEMMA)`.
   - `LemmaDAG._validate_strict_expected_keys` (`kanban/security/lemmas/dag.py:305-340`) rejects `None` mappings, missing/extra keys, and any `None`, non-string, or blank hash value under `strict_expected_keys=True`.
   - `_validate_smt2_header_token` (`kanban/security/lemmas/smt2.py:55-68`) rejects empty tokens, C0 controls (`< 0x20`), DEL/C1 controls (`0x7F..0x9F`), parentheses `(`, `)`, and Unicode line separators `\u2028`, `\u2029`.
   - `BitVecConst.__post_init__` docstring (`kanban/security/lemmas/ast.py:258`) accurately states strict unsigned integer bounds checking with no silent masking, matching `_resolve_bv_value` (`ast.py:920-985`).
   - Z3 parity fails loudly when missing: `test_z3_smt2_parity.py:14` uses bare `import z3` (no `importorskip`), and `test_z3_companion_sat_and_refutation_unsat_parity_across_full_catalog` (`test_wave_c1_prover_catalog_smt2.py`) calls `pytest.fail(...)` when both CLI `z3` and `z3-solver` are absent.
   - `unit-test-results.txt` runs lemma and downstream suites strictly under `-W error`, and scopes the `agent/tests/cli/test_validate_lemmas.py` filter strictly to `-W "ignore:invalid escape sequence:SyntaxWarning"` with the exact third-party cause documented (`google-genai==3.2.0` at `.venv/lib/python3.12/site-packages/google/genai/types.py:18270`; zero `SyntaxWarning`s in repository files).

## 2. QA Evidence Packet & Coverage Arithmetic (`docs/qa/KAN-911/`)

- **`unit-test-results.txt` (pinned to `407ed4d35b5cbfb1f4648cd5ca09914eda676618`):**
  - Lemma suite (`-W error --cov-branch`): `122 passed in 19.43s`, `EXIT=0`.
  - Combined stmt+branch coverage verified from raw table: `ast.py` `711/729` (`97.53%`, reported `98%`), `catalog.py` `405/405` (`100.00%`), `dag.py` `290/290` (`100.00%`), `primitives.py` `514/518` (`99.23%`, reported `99%`), `prover.py` `856/886` (`96.61%`, reported `97%`), `smt2.py` `188/189` (`99.47%`, reported `99%`), `types.py` `128/129` (`99.22%`, reported `99%`). **`TOTAL`: `3092/3146` (`98.28%`, reported `98%`)**.
  - Downstream caller suites (10 files, `-W error`): `72 passed in 9.95s`, `EXIT=0`.
  - Agent CLI (`agent/tests/cli/test_validate_lemmas.py`): `12 passed in 3.23s`, `EXIT=0`.
- **`build-check.txt` (pinned to `407ed4d35b5cbfb1f4648cd5ca09914eda676618`):** `ruff check`, `ruff format --check`, `mypy` (15 source/test files), `lint-imports` (`Contracts: 2 kept, 0 broken.`), `python -m scripts.check_no_dashes --all`, and `python scripts/ci/secret_scan_gate.py --full-history` all report `EXIT=0`.
- **`git-diff.patch`:** Spot-checked head (`L1-L200`) and tail (`L5500-L5613`), confirming Round 2 `407ed4d35` additions (`CAN_MISSING_VERDICT_RESERVE_5M`, `CAN_BENCHMARK_FIXTURE_ROLLUP_LEAK`, `CAN_EPHEMERAL_LEAF_ZERO_TTL`, `47 -> 50`) are cumulatively included alongside `bba6647fd`.
- **`message-to-reality-checker.md`:** All 12 Turn-1 primary source ranges are <= 91 lines (max 91: `catalog.py#L2020-L2110`) and accurately summarize the Round 1 fixes.
- **`ui-specialist-review.md`:** `N/A - Non-UI Formal Lemma Ticket`.
- **`changed-files-manifest.txt`:** 21 `sha256sum` entries covering the 15 touched repo files plus 6 `docs/qa/KAN-911/*` artifacts.

## 3. Non-Blocking Coordinator Follow-Ups

1. **Refresh Packet Metadata After Writing This Review:** After saving this Round 2 review to `docs/qa/KAN-911/api-specialist-review.md`, clear the pending review note in `docs/qa/KAN-911/message-to-reality-checker.md` and regenerate `docs/qa/KAN-911/changed-files-manifest.txt`.
2. **Patch Header Comment (`git-diff.patch:2`):** The header comment mentions only `# Commit: bba6647fd98fda7eb18a495eba79a9d7da8cce53` even though the patch body cumulatively contains `407ed4d35` changes (verified at `L5500-L5613`). Listing both SHAs in a future regeneration avoids reviewer confusion.
3. **CLI Z3 Quoted-Identifier Coverage (`test_wave_c1_prover_catalog_smt2.py`):** `quoted_scripts` is verified under the `elif z3 is not None:` branch; if CLI `z3` is installed in an environment, running `quoted_scripts` in the `z3_bin is not None` branch too would ensure identical parity across both paths.
4. **Module-Scoped SyntaxWarning Filter:** In future test runs, narrowing `-W "ignore:invalid escape sequence:SyntaxWarning"` to `module=google\.genai\.types` tightens warning hygiene even further.
5. **Commit Parity Check:** Verify `git diff 407ed4d35b5cbfb1f4648cd5ca09914eda676618..2d7703a3b07e15ac7e28c843a2a8021734795adc` touches only `docs/qa/KAN-911/` packet artifacts.

Verdict: APPROVED
