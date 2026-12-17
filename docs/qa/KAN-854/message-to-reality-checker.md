# Verification Proof Packet - KAN-854

- **Ticket:** `KAN-854` (`[KB-LEMMA-SEC-01] Implement 4-Tier QF_BV ROBDD Lemma DAG Prover, SMT-LIB2 Exporter, Seeded DRT & Zero-DB CredentialBoundary Unification`)
- **Requirement Traceability:** `[KB-LEMMA-SEC-01, S3.1, S3.2, S3.4, S3.5, S11.1, S13.2, S15.1]`
- **Visual Browser Screenshots:** `N/A - Non-UI Backend Engine Ticket` (explicitly designated non-UI backend verification engine ticket in `KAN-854` Forensic Verification Proof specification; zero files under `kanban/web/` modified).

---

## 1. Requirement-to-File/Line Forensic Map

### 1.1 Zero-Dependency Supply-Chain, Zero-DB Layering & `CredentialBoundary` Unification (Action 2)
- **Zero External Dependencies Added:** `pyproject.toml:1-46`, `kanban/pyproject.toml:11-28`, `mcp/pyproject.toml:11-19` contain `0` added third-party dependencies.
- **Zero `database` or `mcp` Imports in `kanban/security/lemmas/`:** Enforced across all 9 modules (`__init__.py`, `primitives.py`, `types.py`, `ast.py`, `prover.py`, `smt2.py`, `dag.py`, `catalog.py`, `drt.py`) and mechanically verified via Python AST import inspection in `kanban/tests/security/lemmas/test_prover_and_smt2.py:109-125` plus `uv run lint-imports` (`Contracts: 2 kept, 0 broken` in `docs/qa/KAN-854/build-check.txt`).
- **Unified Pure-Python `Capability` & `CredentialBoundary`:**
  - Single authoritative definitions in `kanban/security/lemmas/primitives.py:49-238` (`Capability`, `SCOPE_CAPABILITY_MAP`, `SURFACE_ALLOWED_SCOPES`, `REQUIRED_APPROVER_TIERS`, `TOOL_REQUIRED_CAPABILITIES`) and `kanban/security/lemmas/primitives.py:417-662` (`CredentialBoundary`, `EmptyCapabilitySet`).
  - Re-exported and delegated identically across `kanban/security/boundary.py:12-14`, `kanban/security/permissions.py:16-25`, `kanban/security/mcp_keys.py:35-40`, `kanban/custom_fields/approvals.py:29-32`, `mcp/scoping.py:14-25`, and `mcp/auth.py:28, 683-708`.
- **Fail-Closed CIDR & Exact IPv6 `/128` Remediation (`LEM_CIDR_FAIL_CLOSED_ON_MISSING_IP`):**
  - `kanban/security/lemmas/primitives.py:566-595`: `CredentialBoundary.allows_ip(client_ip)` returns `False` whenever `allowed_cidrs` is non-empty and `client_ip` is `None`, `""`, whitespace, `"unknown"`, or unparseable, and requires prefix-bearing inputs (`/64` rate-limit buckets) to satisfy `cand_net.subnet_of(net)`.
  - `kanban/security/client_ip.py:79-90, 168-202`: Added `bucket_ipv6: bool = True` so rate-limiters retain `/64` bucketing while `CredentialBoundary.validate_request` (`primitives.py:620`) and `McpAuthMiddleware.__call__` (`mcp/auth.py:696-708`) resolve exact unbucketed IPv6 host addresses (`bucket_ipv6=False`), closing both the legacy `mcp/scoping.py` `allows_ip(None) == True` fail-open divergence and the `mcp/auth.py` IPv6 `/64` truncation bypass.
  - Self-describing module manifest updated at `kanban/AGENTS.md:21`.

### 1.2 Quantifier-Free Bitvector & Small-Model Finite-Set AST (Action 3)
- **Core Enums & Proof Contracts (`kanban/security/lemmas/types.py:32-237`):**
  - `LemmaTier(StrEnum)` (`sources`, `reuse`, `invariant`, `theorem` with `tier_rank` `0..3` at `types.py:32-52`).
  - `ProofVerdict(StrEnum)` (`PROVEN`, `COUNTEREXAMPLE`, `STALE_DEPENDENCY`, `VACUOUS_ASSUMPTIONS`, `COMPLEXITY_BUDGET_EXCEEDED` at `types.py:54-62`).
  - `ComplexityMetrics`, `CounterexampleModel`, `MutationCanary`, `LemmaSpec`, and `LemmaProofResult` (`types.py:75-237`).
- **Typed `QF_BV` & Small-Model Set Expressions (`kanban/security/lemmas/ast.py:63-896`):**
  - Collision-free big-endian `uint32` length-prefixed framing (`struct.pack(">I", len(raw))`) in `length_prefixed_bytes` / `length_prefixed_sha256` (`ast.py:63-79`) powering deterministic `compute_spec_sha256` (`types.py:137-158`).
  - All 21 frozen `SymExpr` nodes (`BoolVar`, `BoolConst`, `BitVecVar`, `BitVecConst`, `EnumVar`, `EntityVar`, `FinSetVar`, `SymNot`, `SymAnd`, `SymOr`, `SymImplies`, `SymIff`, `SymEq`, `SymBitAnd`, `SymBitOr`, `SymBitNot`, `SymSubmask`, `SymSubset`, `SymUlt`, `SymUle`, `SymInSet`) with non-power-of-two domain guards (`domain_constraints_for_vars` at `ast.py:810-827`) and independent concrete evaluator `eval_expr` (`ast.py:850-896`).

### 1.3 Interleaved-Bit ROBDD Prover, Non-Vacuity Gate & `SMT-LIB2` Exporter (Action 4)
- **ROBDD Arena & Component-Local Bit-Slice Interleaving (`kanban/security/lemmas/prover.py:73-570`):**
  - `_RobddArena` (`prover.py:93-215`) enforces `MAX_BDD_NODES_PER_LEMMA = 16_384` and `GLOBAL_MAX_BDD_NODES = 65_536` (`prover.py:73-74`), canonical reduction, hash-consed unique table, memoized `ite`, satisfying path extraction, and live reachable node accounting (`reachable_node_count`).
  - `_build_interleaved_order` (`prover.py:367-413`) groups interacting bitvector variables via `_DisjointSet` Union-Find (`prover.py:223-295`) and interleaves LSB-to-MSB bit slices per connected component followed by control flags.
- **Mandatory Non-Vacuity, Independent Witness Cross-Check, 8-Permutation Stability & Canaries (`kanban/security/lemmas/prover.py:573-816`):**
  - Proves `SAT(Assumptions)` first (`prover.py:631-660`), returning `ProofVerdict.VACUOUS_ASSUMPTIONS` on contradiction and cross-checking the extracted witness against `eval_expr`.
  - Refutes `Assumptions AND NOT Obligation` (`prover.py:663-700`), decoding counterexamples into domain types (`bool`, `int`, `EnumVar` choice strings, `EntityVar` `"e0"` atoms, `FinSetVar` element tuples) and cross-checking via `eval_expr`.
  - Runs `K = 8` `HMAC-SHA256(spec_sha256, "perm-k")` seeded permutations on `[invariant]` and `[theorem]` specs (`prover.py:702-731, 789-803`), enforcing `node_count_cv <= 0.15` when `max_bdd_nodes >= 32`.
  - Executes every registered `MutationCanary` (`prover.py:732-763`), raising `MutationCanarySurvivedError` if any defective mutant fails to produce a counterexample.
- **Standard `SMT-LIB2` (`QF_BV`) Exporter (`kanban/security/lemmas/smt2.py:50-140`):**
  - `expr_to_smt2`, `export_lemma_smt2`, and `export_catalog_smt2` emit standalone `(set-logic QF_BV)` SMT-LIB v2.6 refutation scripts with balanced parentheses, `(declare-const ...)`, domain guards, `(assert ...)`, `(assert (not ...))`, `(check-sat)`, and `(exit)` (dumped in `docs/qa/KAN-854/catalog-export.smt2`).

### 1.4 Acyclic 4-Tier `LemmaDAG`, 32-Lemma Security Catalog & Seeded DRT (Action 5)
- **4-Tier `LemmaDAG` & `STALE_DEPENDENCY` Propagation (`kanban/security/lemmas/dag.py:53-362`):**
  - Enforces strict tier rank monotonicity (`[sources]` cannot depend on `[reuse] | [invariant] | [theorem]`; higher tiers never depend on lower rank inversions at `dag.py:122-146`), 3-color DFS cycle rejection (`dag.py:149-176`), live policy constant reflection (`compute_reflected_constants_sha256` at `dag.py:53-80`), transitive Merkle digests, and automatic downstream `ProofVerdict.STALE_DEPENDENCY` propagation (`dag.py:292-339`).
- **32-Lemma 4-Tier Security Catalog (`kanban/security/lemmas/catalog.py:60-1693`):**
  - `9` `[sources]` origin guards (`E1..E8` + 10-GUC DB transaction origin), `12` `[reuse]` lemmas (all 11 ticket-named `[reuse]` lemmas plus `LEM_RLS_RESTRICTIVE_FORCE_CONJUNCTION`), `6` `[invariant]` inductive transition lemmas, and all `5` top-level `[theorem]` guarantees (`THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK`, `THM_ADMIN_AND_ESCALATION_AAL2_INTEGRITY`, `THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION`, `THM_CONCURRENT_GRAPH_AND_LEDGER_INTEGRITY`, `THM_HOSTILE_CONTENT_AND_SECRET_NON_EXFILTRATION`), paired with `23` `MutationCanary` definitions (`100%` killed).
- **Deterministic Seeded DRT & Delta-Shrinking (`kanban/security/lemmas/drt.py:137-591`):**
  - `run_drt_suite(dag, seed=0x5F3759DF00000001, samples_per_lemma=256)` (`drt.py:502-591`) checks `2,048` deterministic samples across 8 live runtime oracles in `~45ms` (combined catalog proof + DRT `< 120ms`; recorded in `docs/qa/KAN-854/lemma-proof-and-drt-report.json`), plus 256-sample live override suites against `mcp.scoping.intersect_key_and_connection_scope` (`mcp/tests/test_mcp_capability_mask_and_cidr.py:747-850`) and `kanban.custom_fields.approvals.validate_escalation_tuple` / `compute_cache_partition_key` (`kanban/tests/security/lemmas/test_dag_catalog_and_drt.py:334-414`).

---

## 2. Verification Proof Artifacts in `docs/qa/KAN-854/`

1. `docs/qa/KAN-854/git-diff.patch` - Unified diff of code, manifest, and test changes for `KAN-854`.
2. `docs/qa/KAN-854/unit-test-results.txt` - Verbatim exit-`0` output of `uv run pytest -W error kanban/tests/security/lemmas/test_prover_and_smt2.py kanban/tests/security/lemmas/test_dag_catalog_and_drt.py mcp/tests/ --cov=kanban.security.lemmas --cov-branch --cov-report=term-missing -v` (`594 passed`, `0` warnings, `98%` branch coverage on `kanban.security.lemmas`).
3. `docs/qa/KAN-854/build-check.txt` - Verbatim exit-`0` output of `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy` (`1,828` files), `uv run lint-imports` (`2 kept, 0 broken`), `uv run python -m scripts.check_no_dashes --all`, and `uv run python -m scripts.license_gate` (`violations=0`).
4. `docs/qa/KAN-854/lemma-proof-and-drt-report.json` - Serialized JSON proof report (`32/32 PROVEN`, `23/23` canaries killed, 8-permutation complexity metrics) and 2,048-sample seeded DRT report (`all_passed=true`).
5. `docs/qa/KAN-854/catalog-export.smt2` - Complete 32-lemma `(set-logic QF_BV)` SMT-LIB v2.6 refutation bundle.
6. `docs/qa/KAN-854/api-specialist-review.md` - Native `backend-architect` audit (`VERDICT: APPROVED` after verifying Round 1 IPv6 CIDR, live DRT override, and introspection tier remediations).
7. `docs/qa/KAN-854/ui-specialist-review.md` - Native `ux-architect` audit (`VERDICT: APPROVED`, confirming RFC 9457 / `KbMcpError` S3.4 anti-enumeration, operator counterexample legibility for `KAN-859`, and `N/A - Non-UI Backend Engine Ticket` screenshot classification).
8. `docs/qa/KAN-854/changed-files-manifest.txt` - `sha256sum` manifest passing `sha256sum -c`.
9. `docs/qa/KAN-854/message-to-reality-checker.md` - This forensic traceability document.
