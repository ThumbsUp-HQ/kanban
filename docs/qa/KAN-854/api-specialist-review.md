# API & Backend Architecture Specialist Gate Review - KAN-854

- **Ticket:** `KAN-854` (`[KB-LEMMA-SEC-01] Implement 4-Tier QF_BV ROBDD Lemma DAG Prover, SMT-LIB2 Exporter, Seeded DRT & Zero-DB CredentialBoundary Unification`)
- **Specialist Reviewer:** `backend-architect` (Native Custom Subagent)
- **Review Rounds:** 3 (Round 1 identified 3 CIDR/DRT/manifest defects; Round 2 verified initial fixes; Round 3 verified all 4 live-function DRT coupling & untraced `<250ms` SLA refinements on disk)
- **Verdict:** `APPROVED`

---

## 1. Scope & Files Audited Directly on Disk

- Supply-chain & workspace manifests:
  - `pyproject.toml`, `database/pyproject.toml`, `kanban/pyproject.toml`, `mcp/pyproject.toml`, `agent/pyproject.toml`, `kanban/AGENTS.md` (`1-82`)
- Lemma engine & unified zero-DB primitives:
  - `kanban/security/lemmas/__init__.py` (`1-167`)
  - `kanban/security/lemmas/primitives.py` (`1-719`)
  - `kanban/security/lemmas/types.py` (`1-237`)
  - `kanban/security/lemmas/ast.py` (`1-896`)
  - `kanban/security/lemmas/prover.py` (`1-816`)
  - `kanban/security/lemmas/smt2.py` (`1-140`)
  - `kanban/security/lemmas/dag.py` (`1-362`)
  - `kanban/security/lemmas/catalog.py` (`1-1693`)
  - `kanban/security/lemmas/drt.py` (`1-605`)
- Unified production security, lease & gateway consumers:
  - `kanban/security/client_ip.py` (`1-202`)
  - `kanban/security/boundary.py` (`1-14`)
  - `kanban/security/permissions.py` (`1-226`)
  - `kanban/security/mcp_keys.py` (`1-200`)
  - `kanban/custom_fields/approvals.py` (`1-230`)
  - `kanban/issues/lease_service.py` (`1-314`)
  - `mcp/scoping.py` (`1-733`)
  - `mcp/auth.py` (`680-913`)
- Automated unit, property/DRT & performance test suites:
  - `kanban/tests/security/lemmas/test_prover_and_smt2.py` (`1-710`)
  - `kanban/tests/security/lemmas/test_dag_catalog_and_drt.py` (`1-425`)
  - `mcp/tests/test_mcp_capability_mask_and_cidr.py` (`1-922`)

---

## 2. Pillar-by-Pillar Architectural Audit

### 2.1 Zero-Dependency Supply-Chain & `import-linter` Layering (`AGENTS.md` Invariant #6)
- **Zero External Packages Added:** Verified `pyproject.toml:1-46`, `database/pyproject.toml:11-16`, `kanban/pyproject.toml:11-28`, `mcp/pyproject.toml:11-19`, and `agent/pyproject.toml:11-22` introduce `0` new runtime or dev dependencies.
- **Zero-Database & Zero-MCP Purity:** All 9 modules in `kanban/security/lemmas/` contain zero `database`, `mcp`, or `agent` imports (enforced via Python AST scan in `kanban/tests/security/lemmas/test_prover_and_smt2.py:109-125`), strictly honoring `[tool.importlinter]` unidirectional layering (`agent -> mcp -> kanban -> database` and `mcp -/-> database`).
- **Self-Describing Module Manifest:** `kanban/AGENTS.md:21` documents `kanban.security.lemmas` and `kanban.security.boundary`, including the 4-tier `LemmaDAG`, `FiniteDomainProver` arena bounds, SMT-LIB v2.6 exporter, seeded DRT harness, and `<120ms` full-catalog proof budget.

### 2.2 Zero-DB Security Primitive Unification Across `kanban` and `mcp`
- **Single Authoritative Primitive Module:** `kanban/security/lemmas/primitives.py` serves as the single zero-DB source of truth for:
  - `Capability`, `CredentialBoundary`, `EmptyCapabilitySet`, `SCOPE_CAPABILITY_MAP`, `SURFACE_ALLOWED_SCOPES`, `REQUIRED_APPROVER_TIERS`, and `TOOL_REQUIRED_CAPABILITIES` (`primitives.py:52-241`), re-exported/consumed by `kanban/security/boundary.py:12-14`, `kanban/security/permissions.py:16-26`, `kanban/security/mcp_keys.py:35-40`, `mcp/scoping.py:14-25`, and `mcp/auth.py:696-708`.
  - `apply_explicit_deny_mask(allow_mask, deny_mask)` (`primitives.py:244-246`), consumed directly by `kanban/security/permissions.py:161` and `_oracle_explicit_deny` (`drt.py:240`).
  - `lookup_s132_approver_tier`, `evaluate_s132_cache_partition`, and `evaluate_s132_principal_separation` (`primitives.py:309-355`), consumed directly by `kanban/custom_fields/approvals.py:59-78, 115-116, 177-189` and `_oracle_s132_escalation` (`drt.py:415-431`).
  - `evaluate_issue_lease_fencing` (`primitives.py:358-379`), consumed directly by `heartbeat_issue_lease` (`kanban/issues/lease_service.py:192-215`), `release_issue_lease` (`lease_service.py:250-271`), `validate_caller_lease_and_fencing` (`lease_service.py:288-313`), and `_oracle_lease_fencing` (`drt.py:454-460`).
- **Fail-Closed Client IP & Exact IPv6 `/128` CIDR Enforcement:**
  - `kanban/security/client_ip.py:79-90` and `168-202` provide `bucket_ipv6: bool = True` (preserving `/64` rate-limit subnet bucketing by default while returning exact normalized IPv6 addresses with `scope_id` stripped when `bucket_ipv6=False`).
  - `CredentialBoundary.allows_ip` (`primitives.py:623-652`) fails closed (`False`) when `allowed_cidrs` is non-empty and `client_ip` is `None`, `""`, whitespace, `"unknown"`, or malformed, and enforces `cand_net.subnet_of(net)` on prefix-bearing inputs (`/64` buckets fail closed under `/128` host rules).
  - Both REST (`CredentialBoundary.validate_request`, `primitives.py:674-684`) and MCP (`McpAuthMiddleware.__call__`, `mcp/auth.py:683-708`) resolve client IPs with `bucket_ipv6=False` and delegate to `CredentialBoundary.allows_ip`.
  - `CredentialBoundary.from_introspection` (`primitives.py:564-571`) preserves `"global"`, `"workspace"`, `"project"`, `"ephemeral"`, and `"validation"` scope tiers.

### 2.3 `QF_BV` AST, ROBDD Prover Soundness, Non-Vacuity, Stability & `SMT-LIB2` Export
- **Length-Prefixed Framing:** `length_prefixed_bytes` and `length_prefixed_sha256` (`kanban/security/lemmas/ast.py:63-79`) frame every variable-length component as `uint32_be(len) || utf8_bytes`, eliminating delimiter-shifting hash collisions across `compute_spec_sha256` (`types.py:137-158`), `compute_reflected_constants_sha256` (`dag.py:53-80`), and transitive `merkle_sha256` (`dag.py:179-218`).
- **Typed `QF_BV` & Small-Model Set Algebra:** `ast.py:94-664` enforces strict sort/width validation across all 21 `SymExpr` nodes and emits `domain_constraints_for_vars` (`ast.py:810-827`) clamping non-power-of-two `EnumVar` and `EntityVar` domains.
- **Component-Local Interleaved-Bit ROBDD Prover:** `FiniteDomainProver` (`prover.py:573-816`) enforces `MAX_BDD_NODES_PER_LEMMA = 16_384` and `GLOBAL_MAX_BDD_NODES = 65_536` (`prover.py:73-74, 98-99`), groups co-occurring bitvector variables via Union-Find (`prover.py:276-295`), interleaves LSB-to-MSB bit slices per component (`prover.py:343-364`), and compiles exact LSB-first ripple comparators (`prover.py:526-536`).
- **Mandatory Non-Vacuity, Concrete Cross-Check, 8-Permutation Stability & Mutation Canaries:**
  1. `prover.py:631-660` proves `SAT(Assumptions)` before refutation (`ProofVerdict.VACUOUS_ASSUMPTIONS` on contradiction) and cross-checks `non_vacuous_witness` via `eval_expr`.
  2. `prover.py:666-700` decodes counterexamples across all 5 variable types and cross-checks `Assumptions AND NOT Obligation` via `eval_expr`.
  3. `prover.py:702-731, 789-803` proves `[invariant]` and `[theorem]` specs across `K = 8` HMAC-SHA256-seeded permutations, enforcing `node_count_cv <= 0.15` whenever `max_bdd_nodes >= 32`.
  4. `prover.py:732-763` verifies every registered `MutationCanary` produces a non-zero refutation ROBDD (`MutationCanarySurvivedError` on survival).
- **`SMT-LIB2` (`QF_BV`) Exporter:** `smt2.py:54-140` emits standalone `(set-logic QF_BV)` scripts with balanced parentheses, unique `(declare-const ...)` headers, domain guards, assumptions, negated obligation, `(check-sat)`, and `(exit)`.

### 2.4 4-Tier `LemmaDAG`, 32-Lemma Catalog, Live-Coupled Seeded DRT & `<250ms` CI Gate
- **4-Tier DAG & Staleness Propagation:** `LemmaDAG` (`dag.py:122-176, 277-362`) enforces strict tier ordering (`SOURCES < REUSE <= INVARIANT <= THEOREM` with zero `SOURCES` dependencies on higher tiers), rejects same-tier cycles via 3-color DFS, reflects live policy constant digests into `merkle_sha256`, and marks downstream dependents `ProofVerdict.STALE_DEPENDENCY` on upstream failure or `spec_sha256` drift.
- **32-Lemma Catalog & Fencing Monotonicity Alignment:** `catalog.py:60-1693` defines 9 `[sources]`, 12 `[reuse]`, 6 `[invariant]`, and 5 `[theorem]` entries covering `E1..E8` and `A1..A6` with 23 `MutationCanary` definitions. `INV_ISSUE_LEASE_FENCING_MONOTONICITY` (`catalog.py:1273-1313`) specifies `SymUle(curr_token, presented_token)` (`presented_token >= curr_token`), matching `evaluate_issue_lease_fencing` and `kanban/issues/lease_service.py` verbatim.
- **Zero-Shadow-Logic Seeded DRT & Non-Tautological MCP Oracle:**
  - All 8 built-in DRT oracles in `drt.py:216-495` invoke live production functions (`CredentialBoundary.allows_ip`, `apply_explicit_deny_mask`, `parse_token_scope_mask`, `compute_effective_capabilities`, `CredentialBoundary.allows_workspace` / `allows_project` / `validate_request`, `get_required_tool_capability`, `evaluate_script_depth_headers`, `lookup_s132_approver_tier`, `evaluate_s132_cache_partition`, `evaluate_s132_principal_separation`, and `evaluate_issue_lease_fencing`) with zero inline shadow arithmetic.
  - `mcp/tests/test_mcp_capability_mask_and_cidr.py:750-922` exercises live `mcp.scoping.intersect_key_and_connection_scope` across 256 seeded DRT samples (`_eval_live_mcp_scope_sample` faithfully returns `accepted = True` if `is_multi_global` fails to raise `KbMcpError`, extracts `eff_projects` from `narrowed_scope.project_key`, and proves defect sensitivity via `_fail_open_global` delta-shrinking to `multi_proj_global_req=True, conn_accepted=True`).
  - `kanban/tests/security/lemmas/test_dag_catalog_and_drt.py:101-117` (`test_untraced_full_catalog_proof_and_256_sample_drt_under_250ms`) temporarily suspends `sys.settrace` inside a `try/finally` block to assert full `K = 8` + 23-canary `dag.prove_all` + 256-sample `run_drt_suite` executes in `< 250.0 ms` in CI while preserving full branch coverage tracking across all other tests.

---

## 3. Audit Remediation Log Across Rounds 1-3

| Round & Item | Severity | Description | Verified Resolution |
| :--- | :--- | :--- | :--- |
| **R1-1** | High | IPv6 `/64` rate-limit bucketing broke `CredentialBoundary.validate_request` and `mcp/auth.py` bypassed `CredentialBoundary.allows_ip` with `if client_ip:` and `split("/")[0]`. | Fixed via `bucket_ipv6=False` in `client_ip.py:79-90, 168-202`, prefix `subnet_of` support in `primitives.py:623-652`, and unified `allows_ip` enforcement in `primitives.py:677-684` and `mcp/auth.py:683-708`. |
| **R1-2 / R3-2** | High | Live `intersect_key_and_connection_scope` DRT oracle needed non-tautological fail-open detection and negative mutation verification. | Fixed in `mcp/tests/test_mcp_capability_mask_and_cidr.py:750-922` (`_eval_live_mcp_scope_sample` + `_fail_open_global` negative canary test). |
| **R3-1** | Medium | `IssueLease` fencing check in `lease_service.py` and `INV_ISSUE_LEASE_FENCING_MONOTONICITY` needed direct primitive unification (`presented_token >= curr_token`). | Extracted `evaluate_issue_lease_fencing` in `primitives.py:358-379`, wired into `lease_service.py:192, 250, 288` and `drt.py:454`, and aligned `catalog.py:1286` (`SymUle(curr_token, presented_token)`). |
| **R3-3** | Medium | Eliminate inline shadow bitmask and SoD checks in `_oracle_explicit_deny` and `_oracle_s132_escalation`. | Extracted `apply_explicit_deny_mask` and `evaluate_s132_principal_separation` into `primitives.py:244, 333` and wired into `permissions.py:161`, `approvals.py:177`, and `drt.py:240, 420`. |
| **R1-3 / R3-4** | Low | Preserve `"ephemeral"`/`"validation"` in `from_introspection`, update `kanban/AGENTS.md`, and enforce untraced `< 250ms` combined proof + DRT CI gate. | Fixed in `primitives.py:564-571`, `kanban/AGENTS.md:21`, and `test_dag_catalog_and_drt.py:101-117`. |

---

## VERDICT: APPROVED

All `KAN-854` formal-verification, ROBDD prover, `SMT-LIB2` export, 4-tier `LemmaDAG`, live-coupled seeded DRT, zero-DB `CredentialBoundary` & `IssueLease` unification, `import-linter`, and `<250ms` performance requirements are verified on disk with zero remaining defects.
