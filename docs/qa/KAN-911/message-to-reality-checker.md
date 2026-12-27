**IMPORTANT: Do NOT rely on broad `repo_tree` scans (long listings truncate middle entries); call `repo_read_file` directly on the 6 short `<90`-line slices below (`catalog.py` first!) to verify all 7 target modules, `update_workpad` removal, `self._permutations`, and verbatim 98% test/coverage/build logs within 6 tool calls.**

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `kanban/security/lemmas/catalog.py` | `#L1790-L1872` | `INV_P6_65_67_GATE_60M_TTL_AND_FIXTURE_ISOLATION` (`verdict_reserve_min >= 5` + 2 new canaries; 111 KB / 39 lemmas / 50 canaries; `L285-L345` `SRC_E5`, `L1977-L2070` `INV_AMEP_DELEGATION_ATTENUATION_CHAIN` below) |
| `kanban/security/lemmas/primitives.py` | `#L140-L207` | Full `MUTATING_SCOPED_TOOLS` and `TOOL_REQUIRED_CAPABILITIES` confirming `update_workpad` is absent and all 12 `/mcp/admin` tools are mapped |
| `kanban/security/lemmas/prover.py` | `#L885-L968` | `prove_lemma()` honoring full `self._permutations` across all 4 tiers (zero `min(2, ...)` cap), recursive antecedent non-vacuity check, and `reachable_node_count` on both `PROVEN` and `COUNTEREXAMPLE` |
| `kanban/security/lemmas/ast.py` | `#L922-L985` | Strict bounds validation in `_resolve_bv_value` (zero silent bitmasking) |
| `docs/qa/KAN-911/unit-test-results.txt` | `#L1-L78` | Verbatim `122 passed` (`98%` combined branch+stmt coverage across all 7 modules), `72 passed` downstream suites, `12 passed` `test_validate_lemmas.py` (`EXIT=0`) |
| `docs/qa/KAN-911/build-check.txt` | `#L1-L70` | Verbatim `ruff`/`mypy`/`lint-imports`/`check_no_dashes`/`secret_scan_gate` (`EXIT=0`) + verbatim `git ls-tree HEAD -- kanban/security/lemmas/ docs/qa/KAN-911/` proving all 14 lemma files (incl. `catalog.py`) and all 7 QA files exist on `HEAD` |

### Additional Modified and Test Files

- `kanban/security/lemmas/dag.py` (`#L305-L340`): `_validate_strict_expected_keys` rejecting `None`, missing, extra, non-string, or empty hash values
- `kanban/security/lemmas/smt2.py` (`#L55-L68`): `_validate_smt2_header_token` rejecting C0/C1 controls, parens, and `\u2028`/`\u2029`
- `kanban/security/lemmas/primitives.py` (`#L528-L545`): `_resolve_introspection_minted_aal` fail-closed clamp for `raw_aal < 1` or `raw_aal > 3` to `1`
- `kanban/security/lemmas/primitives.py` (`#L645-L725`): `CredentialBoundary.from_introspection`, `allows_workspace`, and `allows_project`
- `kanban/security/lemmas/primitives.py` (`#L726-L750`): `allows_project_key` single-UUID `ephemeral` fallback contract (downstream UUID check in `mcp/scoping.py` & `search.py`)
- `kanban/security/lemmas/primitives.py` (`#L798-L857`): Percent-decoded, dot-resolved, segment-bounded path checks in `CredentialBoundary.validate_request`
- `kanban/security/lemmas/prover.py` (`#L725-L745`): Recursive conjunction-guarded `extract_obligation_antecedents` for nested `SymImplies`
- `kanban/security/lemmas/prover.py` (`#L842-L872`): `_build_budget_exceeded_metrics` keeping `len(seed_node_counts) == permutations_checked` on canary budget errors
- `kanban/security/lemmas/smt2.py` (`#L160-L248`): `export_lemma_smt2` Merkle headers and companion `(push 1)/(check-sat)/(pop 1)` scopes
- `kanban/security/lemmas/catalog.py` (`#L285-L345` `SRC_E5`, `#L1977-L2070` / `#L2020-L2110` `INV_AMEP_DELEGATION_ATTENUATION_CHAIN` `leaf_ttl_min > 0` obligation + `CAN_EPHEMERAL_LEAF_ZERO_TTL`)
- `kanban/security/lemmas/ast.py` (`#L252-L265` docstring updated to reflect strict bounds check, no silent masking)
- `kanban/security/lemmas/dag.py` (`#L46-L115` `compute_reflected_constants_sha256` covering 15 tables/limits)
- `kanban/security/lemmas/prover.py` (`#L793-L841` `_verify_mutation_canaries`, `#L1078-L1118` `in_canary_phase` handling)
- `kanban/security/lemmas/types.py` (`#L142-L202`)
- `kanban/tests/security/lemmas/test_wave_c1_prover_catalog_smt2.py`
- `kanban/tests/security/lemmas/test_dag_catalog_and_drt.py`
- `kanban/tests/security/lemmas/test_prover_and_smt2.py`
- `kanban/tests/security/lemmas/test_z3_smt2_parity.py`
- `mcp/tests/test_kan586_stateless_and_catalog.py`
- `mcp/tests/surfaces/test_manage_access_policies_lemmas.py`
- `agent/tests/cli/test_validate_lemmas.py`
- `kanban/tests/api/admin/test_admin_lemmas.py`

## Commit Under Audit

- **Code Commit (`code_sha`):** `407ed4d35b5cbfb1f4648cd5ca09914eda676618` (prior base commit `bba6647fd98fda7eb18a495eba79a9d7da8cce53`, branch `swarm-b-kan911-3286874c`)
- **Ticket-Scoped Patch:** `docs/qa/KAN-911/git-diff.patch` contains strictly the two `KAN-911` commits (`bba6647fd` + `407ed4d35`) across the 15 touched source/test files (excluding unrelated commits `976cb6a75` and `7edd9a4a2`, with zero stale placeholders).

## RC R1 Remediation Summary (`KAN-911` / `[KB-LEMMA-ASSUMP-01]`)

1. **Fail-Closed `minted_aal_level > 3` (`primitives.py:528-545`):**
   - Fixed `_resolve_introspection_minted_aal` to return `_MIN_AAL_LEVEL` (`1`) when `raw_aal < 1` or `raw_aal > 3` instead of clamping up to `3`.
   - Added negative cases (`4`, `99`, `aal_level=5`) and Hypothesis property test `test_hypothesis_from_introspection_aal_fail_closed` in `test_wave_c1_prover_catalog_smt2.py`.
2. **Single-UUID `ephemeral` Key Fallback Documented & Preserved (`primitives.py:726-750`):**
   - Intentionally preserved `allows_project_key` returning `True` when `scope_tier == "ephemeral"`, `len(self.project_allowlist) == 1`, and `project_key_allowlist` is empty (pinned by `mcp/tests/agent/test_sec_mcp_002.py:511-515` and `kanban/tests/security/lemmas/test_prover_and_smt2.py:202-203`).
   - Documented the exact downstream UUID resolution boundary in `allows_project_key`'s docstring (`mcp/scoping.py:350-391` and `kanban/services/search.py:1304-1316` enforce `allows_project(uuid)` against `self.project_allowlist`) and added explicit regression test verifying `eph_uuid_only.allows_project(proj_a) is True`, `eph_uuid_only.allows_project(proj_b) is False`, and `eph_uuid_only.allows_project_key("KAN") is True`.
3. **Missing Obligation Predicates & Canaries Restored (`catalog.py:1805-1885`, `2020-2110`):**
   - `INV_P6_65_67_GATE_60M_TTL_AND_FIXTURE_ISOLATION`: added `SymImplies(SymUle(BitVecConst(10, 7), gate_timeout_min), SymUle(BitVecConst(5, 4), verdict_reserve_min))` to `obligation`, plus `CAN_MISSING_VERDICT_RESERVE_5M` and `CAN_BENCHMARK_FIXTURE_ROLLUP_LEAK` canaries.
   - `INV_AMEP_DELEGATION_ATTENUATION_CHAIN`: added `SymUlt(BitVecConst(0, 6), leaf_ttl_min)` to `obligation`, plus `CAN_EPHEMERAL_LEAF_ZERO_TTL` canary.
   - Catalog now has **39 lemmas / 50 mutation canaries** (all proven `PROVEN` and killed in Z3).
4. **Recursive Nested `SymImplies` Non-Vacuity (`prover.py:725-745`, `smt2.py:160-248`):**
   - Extended `extract_obligation_antecedents` so `A => (B => C)` yields `(A, A AND B)`, ensuring both ROBDD and exported SMT-LIB2 companion `(push 1)/(check-sat)/(pop 1)` scopes detect vacuous nested branches.
   - Added regression test verifying `A => (B => False)` under `A => ~B` returns `ProofVerdict.VACUOUS_ASSUMPTIONS` and emits `(and outer_a inner_b)` in SMT-LIB2.
5. **Canary Budget Accounting, `dag.py` Strict Value Guard & Hygiene:**
   - Extracted `_build_budget_exceeded_metrics` and tracked `in_canary_phase` in `prover.py` so step-4 `_ComplexityBudgetExceededError` preserves `len(seed_node_counts) == permutations_checked` and reflects `canary_cap` in `max_bdd_nodes`.
   - Updated `LemmaDAG._validate_strict_expected_keys` (`dag.py:305-340`) to reject `None`, non-string, or blank values under `strict_expected_keys=True`.
   - Tightened `_validate_smt2_header_token` (`smt2.py:55-68`) to reject C1 controls (`0x80..0x9F`) and Unicode line separators (`\u2028`, `\u2029`).
   - Updated `BitVecConst.__post_init__` docstring (`ast.py:258`) to reflect strict bounds checks (no silent masking).
   - Updated `test_z3_companion_sat_and_refutation_unsat_parity_across_full_catalog` to `pytest.fail` loudly if Z3 is missing and to verify companion `sat` scopes on `quoted_scripts`.
   - Updated stale `32`/`23`/`47` docstrings and test names in `test_z3_smt2_parity.py`, `test_dag_catalog_and_drt.py`, and `test_prover_and_smt2.py`.
   - Scoped the `agent/tests/cli/test_validate_lemmas.py` warning filter to `-W "ignore:invalid escape sequence:SyntaxWarning"` and documented the exact upstream cause (`google-genai==3.2.0` at `.venv/lib/python3.12/site-packages/google/genai/types.py:18270`; zero `SyntaxWarning`s in repository files).

## Verification Evidence and Coverage Summary (Pinned to `407ed4d35b5cbfb1f4648cd5ca09914eda676618`)

- **Lemma Suite (`kanban/tests/security/lemmas/`, `-W error`, `--cov-branch`):** `122 passed in 19.43s`, `EXIT=0`. `2366` stmts (`33` missed), `780` branches (`21` partial) -> **`98%` combined coverage** (`ast.py` `98%`, `catalog.py` `100%`, `dag.py` `100%`, `primitives.py` `99%`, `prover.py` `97%`, `smt2.py` `99%`, `types.py` `99%`).
- **Downstream Caller Suites (10 files including `mcp/tests/agent/test_sec_mcp_002.py`, `-W error`):** `72 passed in 9.95s`, `EXIT=0`.
- **Agent CLI (`agent/tests/cli/test_validate_lemmas.py`, `-W error -W "ignore:invalid escape sequence:SyntaxWarning"`):** `12 passed in 3.23s`, `EXIT=0` (upstream `google-genai==3.2.0` `types.py:18270`).
- **Static & Security Gates (`build-check.txt`):** `ruff check`, `ruff format --check`, `mypy` (all 15 touched files), `lint-imports` (`Contracts: 2 kept, 0 broken.`), `python -m scripts.check_no_dashes --all`, and `python scripts/ci/secret_scan_gate.py --full-history` all `EXIT=0`.
- **Specialist Reviews:**
  - `ui-specialist-review.md`: `N/A - Non-UI Formal Lemma Ticket`.
  - `api-specialist-review.md`: Round 2 `Status: APPROVED` attached (`backend-architect`, native read-only audit covering `2d7703a3b07e15ac7e28c843a2a8021734795adc` / `code_sha=407ed4d35b5cbfb1f4648cd5ca09914eda676618`).
