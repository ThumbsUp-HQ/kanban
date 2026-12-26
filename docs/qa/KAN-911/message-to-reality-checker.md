## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `kanban/security/lemmas/ast.py` | `#L922-L985` | Strict bounds validation in `_resolve_bv_value` for `BitVecVar`, `EntityVar`, `FinSetVar`, and `EnumVar` (zero silent bitmasking) |
| `kanban/security/lemmas/primitives.py` | `#L645-L735` | `CredentialBoundary.from_introspection` (`minted_aal_level` gating `has_aal2_provenance`) and fail-closed `ephemeral`/`validation` allowlists |
| `kanban/security/lemmas/primitives.py` | `#L788-L847` | Percent-decoded, dot-resolved, segment-bounded path checks in `CredentialBoundary.validate_request` |
| `kanban/security/lemmas/dag.py` | `#L46-L115` | `compute_reflected_constants_sha256` covering all 15 policy, admin-action, surface, and AMEP limits |
| `kanban/security/lemmas/prover.py` | `#L724-L810` | `SymImplies` antecedent-trigger non-vacuity (`SAT(all_assumptions AND antecedent)`) and `eval_expr` canary cross-verification |
| `kanban/security/lemmas/smt2.py` | `#L158-L245` | `export_lemma_smt2` Merkle/constants headers, identifier validation/quoting, and companion `(push 1)/(check-sat)/(pop 1)` checks |

### Additional Modified and Test Files

- `kanban/security/lemmas/types.py` (`#L142-L202`)
- `kanban/security/lemmas/catalog.py` (`#L541-L625`)
- `kanban/tests/security/lemmas/test_wave_c1_prover_catalog_smt2.py` (`#L890-L975`)
- `kanban/tests/security/lemmas/test_dag_catalog_and_drt.py` (`#L43-L125`)
- `kanban/tests/security/lemmas/test_prover_and_smt2.py` (`#L680-L710`)
- `kanban/tests/security/lemmas/test_z3_smt2_parity.py` (`#L30-L94`)
- `mcp/tests/test_kan586_stateless_and_catalog.py` (`#L35-L52`)
- `agent/tests/cli/test_validate_lemmas.py` (`#L595-L615`)
- `kanban/tests/api/admin/test_admin_lemmas.py` (`#L1168-L1185`)
- `mcp/tests/surfaces/test_manage_access_policies_lemmas.py` (`#L478-L498`)

## Summary of Spec C1 Changes (`KAN-911` / `[KB-LEMMA-ASSUMP-01]`)

1. **`kanban/security/lemmas/ast.py`:**
   - Added `SMTLIB2_RESERVED_IDENTIFIERS` and tightened `_validate_identifier` (`\A[A-Za-z][A-Za-z0-9_]{0,127}\Z`) to reject all SMT-LIB v2.6 reserved keywords, commands, Core/QF_BV symbols, empty names, leading underscores, and non-ASCII characters.
   - Replaced silent bitmasking in `_resolve_bv_value` with strict non-boolean integer/atom bounds checks across `BitVecVar`, `EnumVar`, `EntityVar`, and `FinSetVar` (plus strict `int` check in `finset_const`).
2. **`kanban/security/lemmas/primitives.py`:**
   - Removed retired `"update_workpad"` from `MUTATING_SCOPED_TOOLS` and `TOOL_REQUIRED_CAPABILITIES`, and added all 11 missing active `/mcp/admin` tools to `TOOL_REQUIRED_CAPABILITIES` while preserving action-level `Capability.DELETE` escalation in `get_required_tool_capability`.
   - Enforced `0 <= capability_mask <= 255` in `CredentialBoundary.__post_init__`.
   - Failed closed in `allows_project` and `allows_project_key` when `scope_tier in ("project", "ephemeral", "validation")` and allowlists are empty.
   - Normalized URL paths (iterative percent-decode, backslash/multi-slash collapse, `posixpath.normpath`, control-char rejection) and enforced segment boundaries (`/api/v1/admin`, `/api/v1/docs`, `/api/v1/pages`, `/api/v1/stickies`) in `validate_request`.
   - Added backward-compatible `minted_aal_level: int | None = None` gating `has_aal2_provenance` (preserving explicit `has_aal2_provenance=True` when `minted_aal_level` is `None` or `>= 2`, while denying promotion when `minted_aal_level == 1`).
3. **`kanban/security/lemmas/types.py` & `kanban/security/lemmas/dag.py`:**
   - Included length-prefixed `drt_oracle_id` and `mutation_canaries` in `compute_spec_sha256`.
   - Included `ALLOWED_SURFACES`, `ADMIN_DESTRUCTIVE_ACTIONS`, `ADMIN_WRITE_PREFIXES`, `ADMIN_WRITE_ACTIONS`, `ALLOWED_EPHEMERAL_TOOLS`, `MAX_DELEGATION_DEPTH`, `MAX_EPHEMERAL_CALLS`, `MAX_EPHEMERAL_TTL_NS`, and `MAX_EPHEMERAL_TOOLS` in `compute_reflected_constants_sha256`.
   - Added `strict_expected_keys: bool = False` validation in `LemmaDAG.prove_all`.
4. **`kanban/security/lemmas/prover.py` & `kanban/security/lemmas/smt2.py`:**
   - Added `SymImplies` antecedent-trigger non-vacuity checking (`SAT(all_assumptions AND antecedent)`), removed the `min(2, ...)` permutation cap across all 4 tiers, reported `reachable_node_count` consistently across `PROVEN`/`COUNTEREXAMPLE`/`VACUOUS_ASSUMPTIONS`, tracked exact `permutations_checked` on `COMPLEXITY_BUDGET_EXCEEDED`, and cross-verified all killed mutation canaries via `eval_expr`.
   - Hardened `smt2.py` with `format_smt2_identifier`, header injection validation, `SymInSet` `pad == 0` guard, Merkle/reflected-constants headers, and companion `(push 1)/(check-sat)/(pop 1)` non-vacuity scopes.
5. **`kanban/security/lemmas/catalog.py`:**
   - Added mutation canaries to all 9 `[sources]` lemmas and tightened `SRC_E1`, `SRC_E5`, `SRC_E6`, `SRC_E7`, `SRC_E8`, `SRC_DB`, `LEM_ADMIN_ROUTE_AAL2_TOTALITY`, `LEM_S34_ANTI_ENUM_404_AND_TIMING_EQUIVALENCE`, `LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT`, `LEM_S132_ESCALATION_MATRIX_AND_DUAL_CONTROL`, `INV_AAL2_FRESHNESS_AND_LOCKOUT_SAFETY`, `INV_AMEP_DELEGATION_ATTENUATION_CHAIN`, `INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION` (`_bv_succ_eq` exact `next_seq == prev_seq + 1`), and multi-stage Tier 3 `[theorem]` derivations.
   - Added 7 new canary-backed lemmas covering `KAN-906` (`LEM_MCP_NESTED_KEY_AND_DSL_CONFINEMENT`, `LEM_DSN_SECRET_FILE_AND_HOST_HYGIENE`, `LEM_RC_PROOF_CONTRADICTION_AND_FENCE_INTEGRITY`) and `p6_60..p6_68` (`INV_P6_60_62_ATTACHMENT_CAS_AND_VIEW_SYMMETRY`, `LEM_P6_63_64_MANIFEST_RPC_GUEST_CONFINEMENT`, `INV_P6_65_67_GATE_60M_TTL_AND_FIXTURE_ISOLATION`, `LEM_P6_68_SYSTEM_SETTINGS_DECOY_SALT_AAL2`), expanding the canonical catalog from 32 lemmas / 23 canaries to 39 lemmas / 47 canaries.
6. **Existing Test Assertion Updates (Documented per Spec C1 Brief):**
   - Updated hardcoded catalog size (`32 -> 39`, `23 -> 47`), Python 3.12 `sys.monitoring` pause in `test_untraced_...`, and retired `update_workpad` assertions in `test_dag_catalog_and_drt.py`, `test_prover_and_smt2.py`, `test_z3_smt2_parity.py`, `mcp/tests/test_kan586_stateless_and_catalog.py`, `agent/tests/cli/test_validate_lemmas.py`, `kanban/tests/api/admin/test_admin_lemmas.py`, and `mcp/tests/surfaces/test_manage_access_policies_lemmas.py`.

## Verification Evidence and Coverage Summary

- **Combined Statement + Branch Coverage (`kanban/tests/security/lemmas/`, `-W error`):** `52 passed`, `2344` statements (`33` missed), `770` branches (`21` partial) -> **`98%` combined coverage** (`ast.py` `98%`, `catalog.py` `100%`, `dag.py` `100%`, `primitives.py` `99%`, `prover.py` `97%`, `smt2.py` `99%`, `types.py` `99%`).
- **Downstream Caller Suites (`-W error`):** `72 passed` across API admin lemmas, MCP `manage_access_policies`, capability/CIDR, stateless catalog, connection scoping, `SEC-MCP-002/008/009`, `kanban-ctl lemmas`, and REST `CredentialBoundary`; `12 passed` in `agent/tests/cli/test_validate_lemmas.py`.
- **Static & Security Gates (`build-check.txt`):** `ruff check`, `ruff format --check`, `mypy` (all 15 touched source and test modules), `lint-imports`, `python -m scripts.check_no_dashes --all`, and `python scripts/ci/secret_scan_gate.py --full-history` all `EXIT=0`.
- **Specialist Reviews:** `ui-specialist-review.md` (`N/A - Non-UI`); `api-specialist-review.md` (`Pending backend-architect and security-engineer specialist review.`).
