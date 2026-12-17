# API & Backend Architecture Specialist Gate Review - KAN-854

- **Ticket:** `KAN-854` (`[KB-LEMMA-SEC-01] Implement 4-Tier QF_BV ROBDD Lemma DAG Prover, SMT-LIB2 Exporter, Seeded DRT & Zero-DB CredentialBoundary Unification`)
- **Specialist Reviewer:** `backend-architect` (Native Custom Subagent)
- **Review Rounds:** 2 (Round 1 identified 3 defects; Round 2 verified complete remediation on disk)
- **Verdict:** `APPROVED`

---

## 1. Scope & Files Audited Directly on Disk

- Supply-chain & workspace manifests: `pyproject.toml`, `database/pyproject.toml`, `kanban/pyproject.toml`, `mcp/pyproject.toml`, `agent/pyproject.toml`, `kanban/AGENTS.md`
- Lemma engine & unified primitives:
  - `kanban/security/lemmas/__init__.py` (`1-167`)
  - `kanban/security/lemmas/primitives.py` (`1-662`)
  - `kanban/security/lemmas/types.py` (`1-237`)
  - `kanban/security/lemmas/ast.py` (`1-896`)
  - `kanban/security/lemmas/prover.py` (`1-816`)
  - `kanban/security/lemmas/smt2.py` (`1-140`)
  - `kanban/security/lemmas/dag.py` (`1-362`)
  - `kanban/security/lemmas/catalog.py` (`1-1693`)
  - `kanban/security/lemmas/drt.py` (`1-591`)
- Unified authorization & gateway consumers:
  - `kanban/security/client_ip.py` (`1-202`)
  - `kanban/security/boundary.py` (`1-14`)
  - `kanban/security/permissions.py` (`1-225`)
  - `kanban/security/mcp_keys.py` (`1-200`)
  - `kanban/custom_fields/approvals.py` (`1-205`)
  - `mcp/scoping.py` (`1-733`)
  - `mcp/auth.py` (`680-913`)
- Automated unit & integration test suites:
  - `kanban/tests/security/lemmas/test_prover_and_smt2.py` (`1-661`)
  - `kanban/tests/security/lemmas/test_dag_catalog_and_drt.py` (`1-414`)
  - `mcp/tests/test_mcp_capability_mask_and_cidr.py` (`1-850`)

---

## 2. Pillar-by-Pillar Architectural Audit

### 2.1 Zero-Dependency Supply-Chain & `import-linter` Layering (`AGENTS.md` Invariant #6)
- **Zero External Packages Added:** Verified `pyproject.toml:1-46`, `database/pyproject.toml:11-16`, `kanban/pyproject.toml:11-28`, `mcp/pyproject.toml:11-19`, and `agent/pyproject.toml:11-22` add `0` new runtime or dev dependencies.
- **Zero-Database & Zero-MCP Purity:** All 9 modules in `kanban/security/lemmas/` contain zero `database`, `mcp`, or `agent` imports (enforced via Python AST scan in `kanban/tests/security/lemmas/test_prover_and_smt2.py:109-125`), preserving `[tool.importlinter]` unidirectional layering (`agent -> mcp -> kanban -> database` and `mcp -/-> database`).
- **Self-Describing Module Manifest:** `kanban/AGENTS.md:21` documents `kanban.security.lemmas` and `kanban.security.boundary`, including the 4-tier `LemmaDAG`, `FiniteDomainProver` arena bounds, SMT-LIB v2.6 exporter, seeded DRT harness, and `<120ms` full-catalog proof budget.

### 2.2 Zero-DB `CredentialBoundary` Unification & Fail-Closed CIDR Remediation
- **Single Source of Truth:** `Capability`, `CredentialBoundary`, `EmptyCapabilitySet`, `SCOPE_CAPABILITY_MAP`, `SURFACE_ALLOWED_SCOPES`, `REQUIRED_APPROVER_TIERS`, and `TOOL_REQUIRED_CAPABILITIES` are defined once in `kanban/security/lemmas/primitives.py:49-238` and consumed identically by `kanban/security/boundary.py:12-14`, `kanban/security/permissions.py:16-25`, `kanban/security/mcp_keys.py:35-40`, `kanban/custom_fields/approvals.py:29-32`, `mcp/scoping.py:14-25`, and `mcp/auth.py:696-708`.
- **Fail-Closed Missing/Malformed Client IP & Exact IPv6 `/128` Enforcement (Round 1 Defect 1 Verified Fixed):**
  - `kanban/security/client_ip.py:79-90` and `168-202` add `bucket_ipv6: bool = True`, preserving `/64` rate-limit subnet bucketing by default while returning exact normalized IPv6 addresses (with `scope_id` stripped and IPv4-mapped IPv6 normalized) when `bucket_ipv6=False`.
  - `CredentialBoundary.allows_ip` (`kanban/security/lemmas/primitives.py:566-595`) returns `False` whenever `allowed_cidrs` is non-empty and `client_ip` is `None`, `""`, whitespace, `"unknown"`, or unparseable, and requires prefix-bearing inputs (`/64` buckets) to satisfy `cand_net.subnet_of(net)` under matching IP version (failing closed against narrower `/128` rules).
  - Both REST (`CredentialBoundary.validate_request` at `kanban/security/lemmas/primitives.py:617-627`) and MCP (`McpAuthMiddleware.__call__` at `mcp/auth.py:683-708`) resolve client IPs with `bucket_ipv6=False` and delegate to `CredentialBoundary.allows_ip`, eliminating both the legacy `mcp/scoping.py` `allows_ip(None) == True` bug and the `mcp/auth.py` `if client_ip:` / `split("/")[0]` IPv6 truncation bypass.
- **Introspection Scope Tier Preservation (Round 1 Defect 3 Verified Fixed):** `CredentialBoundary.from_introspection` (`kanban/security/lemmas/primitives.py:507-514`) preserves `"ephemeral"` and `"validation"` tiers alongside `"global"`, `"workspace"`, and `"project"` while defaulting unrecognized strings to `"workspace"`.

### 2.3 `QF_BV` AST, ROBDD Prover Soundness, Non-Vacuity, Stability & `SMT-LIB2` Export
- **Length-Prefixed Framing:** `length_prefixed_bytes` and `length_prefixed_sha256` (`kanban/security/lemmas/ast.py:63-79`) frame every component as `uint32_be(len) || utf8_bytes`, preventing tuple boundary-shifting hash collisions across `compute_spec_sha256` (`kanban/security/lemmas/types.py:137-158`), `compute_reflected_constants_sha256` (`kanban/security/lemmas/dag.py:53-80`), and `LemmaDAG` Merkle hashes (`kanban/security/lemmas/dag.py:179-218`).
- **Typed `QF_BV` & Small-Model Set Algebra:** `kanban/security/lemmas/ast.py:94-664` enforces strict sort/width invariants across all 21 `SymExpr` nodes (`BoolVar`, `BoolConst`, `BitVecVar`, `BitVecConst`, `EnumVar`, `EntityVar`, `FinSetVar`, `SymNot`, `SymAnd`, `SymOr`, `SymImplies`, `SymIff`, `SymEq`, `SymBitAnd`, `SymBitOr`, `SymBitNot`, `SymSubmask`, `SymSubset`, `SymUlt`, `SymUle`, `SymInSet`) and emits `domain_constraints_for_vars` (`ast.py:810-827`) clamping non-power-of-two `EnumVar`/`EntityVar` domains.
- **Component-Local Interleaved-Bit ROBDD Prover:** `FiniteDomainProver` (`kanban/security/lemmas/prover.py:573-816`) enforces `MAX_BDD_NODES_PER_LEMMA = 16_384` and `GLOBAL_MAX_BDD_NODES = 65_536` (`prover.py:73-74, 98-99`), groups co-occurring bitvector variables via Union-Find (`prover.py:276-295`), interleaves LSB-to-MSB bit slices per component (`prover.py:343-364`), and implements exact LSB-first ripple comparison (`prover.py:526-536`).
- **Non-Vacuity, Independent Concrete Cross-Checks, Stability & Canaries:**
  1. `prover.py:631-660` proves `SAT(Assumptions)` before refutation, returning `ProofVerdict.VACUOUS_ASSUMPTIONS` on contradictory assumptions and cross-checking the extracted witness via `eval_expr`.
  2. `prover.py:666-700` decodes counterexamples across all 5 variable kinds and cross-checks `Assumptions AND NOT Obligation` via `eval_expr` (`LemmaVerificationInternalError` on mismatch).
  3. `prover.py:702-731, 789-803` runs `K = 8` HMAC-SHA256-seeded variable/assumption permutations on `[invariant]` and `[theorem]` specs, enforcing `node_count_cv <= 0.15` whenever `max_bdd_nodes >= 32` (failing closed to `COMPLEXITY_BUDGET_EXCEEDED`).
  4. `prover.py:732-763` verifies every registered `MutationCanary` produces a non-zero refutation BDD, raising `MutationCanarySurvivedError` if any defective mutant survives.
- **`SMT-LIB2` (`QF_BV`) Exporter:** `kanban/security/lemmas/smt2.py:54-140` emits standalone `(set-logic QF_BV)` scripts with balanced parentheses, unique `(declare-const ...)` headers, domain guards, assumptions, negated obligation `(assert (not ...))`, `(check-sat)`, and `(exit)`.

### 2.4 4-Tier `LemmaDAG`, 32-Lemma Catalog & Seeded DRT With Delta-Shrinking
- **4-Tier DAG & Staleness Cascade:** `LemmaDAG` (`kanban/security/lemmas/dag.py:122-176, 277-362`) enforces tier monotonicity (`SOURCES` cannot depend on `REUSE | INVARIANT | THEOREM`; zero higher-tier inversions), detects same-tier cycles via 3-color DFS with explicit cycle paths, reflects live policy constant tables into `merkle_sha256`, and marks downstream dependents `ProofVerdict.STALE_DEPENDENCY` when upstream proofs fail or `spec_sha256` drifts from pinned expectations.
- **Complete 32-Lemma Security Catalog:** `kanban/security/lemmas/catalog.py:60-1693` defines 9 `[sources]` guards (`E1..E8` + 10-GUC DB transaction origin), 12 `[reuse]` lemmas, 6 `[invariant]` state-transition lemmas, and 5 `[theorem]` guarantees covering all 6 asset classes (`A1..A6`), paired with 23 `MutationCanary` definitions.
- **Seeded DRT & Live Function Parity (Round 1 Defect 2 Verified Fixed):** `run_drt_suite` (`kanban/security/lemmas/drt.py:502-591`) executes deterministic seeded PRNG + corner vectors with bitwise/halving delta-shrinking (`shrink_drt_vector`, `drt.py:152-171`) across all 8 built-in oracles, complemented by 256-sample live override DRT suites exercising `mcp.scoping.intersect_key_and_connection_scope` (`mcp/tests/test_mcp_capability_mask_and_cidr.py:747-850`) and `kanban.custom_fields.approvals.validate_escalation_tuple` / `compute_cache_partition_key` (`kanban/tests/security/lemmas/test_dag_catalog_and_drt.py:334-414`).

---

## 3. Round 1 Remediation Summary

| Finding ID | Severity | Description | Resolution Verified |
| :--- | :--- | :--- | :--- |
| **Defect 1** | High | IPv6 `/64` rate-limit bucketing broke `CredentialBoundary.validate_request`, while `mcp/auth.py` bypassed `CredentialBoundary.allows_ip` with `if client_ip:` and `split("/")[0]` `/64` truncation. | Fixed in `kanban/security/client_ip.py:79-90, 168-202`, `kanban/security/lemmas/primitives.py:566-595, 620-627`, and `mcp/auth.py:683-708`; covered by IPv6 `/128` and `client=None` tests in `test_prover_and_smt2.py:149-160` and `test_mcp_capability_mask_and_cidr.py:652-745`. |
| **Defect 2** | Medium | Live `intersect_key_and_connection_scope` and `validate_escalation_tuple` were not directly invoked in seeded DRT runs. | Fixed via 256-sample live DRT override tests in `mcp/tests/test_mcp_capability_mask_and_cidr.py:747-850` and `kanban/tests/security/lemmas/test_dag_catalog_and_drt.py:334-414`. |
| **Defect 3** | Low | `CredentialBoundary.from_introspection` coerced `"ephemeral"` and `"validation"` `scope_tier` values to `"workspace"`, and `kanban/AGENTS.md` lacked the `kanban.security.lemmas` manifest bullet. | Fixed in `kanban/security/lemmas/primitives.py:507-514` (tested at `test_prover_and_smt2.py:301-308`) and `kanban/AGENTS.md:21`. |

---

## VERDICT: APPROVED

All `KAN-854` architectural, formal-verification, supply-chain, `import-linter`, fail-closed CIDR unification, and automated test coverage requirements are satisfied with zero remaining defects.
