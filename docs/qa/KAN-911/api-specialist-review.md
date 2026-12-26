# API & Formal-Verification Specialist Review: KAN-911

- **Ticket:** `KAN-911` (`[KB-LEMMA-ASSUMP-01]`)
- **Worktree / Commit:** `swarm-b-lemma-c1-6c0d677e` / `bba6647f`
- **Reviewer:** `backend-architect` (API & Formal-Verification Specialist Gate, read-only review)
- **Verdict:** **`APPROVED`**

---

## 1. Soundness, AST & SMT-LIB2 Verification - PASS

- **`SMTLIB2_RESERVED_IDENTIFIERS` & `_validate_identifier` (`kanban/security/lemmas/ast.py:64-175`):**
  - `_IDENTIFIER_RE` (`\A[A-Za-z][A-Za-z0-9_]{0,127}\Z`) rejects empty strings, leading digits/underscores, hyphens (blocking command tokens like `check-sat`, `declare-const`, `set-logic`), control characters, and non-ASCII characters.
  - `SMTLIB2_RESERVED_IDENTIFIERS` covers all alphanumeric SMT-LIB v2.6 general reserved words, command names, and Core/QF_BV sorts, constants, and operators (`assert`, `let`, `exists`, `forall`, `bvadd`..`bvxor`, `sat`, `unsat`, `unknown`, `true`, `false`, etc.).
- **Zero silent bitmasking in `_resolve_bv_value` (`kanban/security/lemmas/ast.py:922-982`):**
  - `_resolve_int_in_bounds` (`ast.py:922-930`) rejects `bool`, non-`int`, `< 0`, and `> upper_inclusive` across `BitVecVar`, `EnumVar`, `EntityVar`, and `FinSetVar`.
  - `_resolve_entity_value` (`ast.py:933-950`) rejects leading-zero atoms (`e01`), non-ASCII digits, empty/malformed suffixes, and out-of-range indices `>= var.universe`.
  - `_resolve_finset_value` (`ast.py:953-966`) and `finset_const` (`ast.py:372-380`) reject `bool`, non-`int`, and out-of-universe element indices; integer masks are bounds-checked against `(1 << var.bit_width) - 1`.
- **SMT-LIB2 export hardening (`kanban/security/lemmas/smt2.py:55-255`):**
  - `_validate_smt2_header_token` (`smt2.py:55-64`) blocks control chars, newlines, `(`, and `)` in `lemma_id`, `spec_sha256`, `merkle_sha256`, `reflected_constants_sha256`, and `catalog_merkle_root`.
  - `format_smt2_identifier` (`smt2.py:67-83`) blocks control chars, non-ASCII, `|`, and `\`, enforcing `_validate_identifier` when `quote=False` and pipe-quoting `|{name}|` when `quote=True`.
  - `SymInSet` (`smt2.py:143-155`) handles `pad == 0` without invalid `zero_extend 0` and raises `ValueError` on `pad < 0`.
  - `export_lemma_smt2` (`smt2.py:158-236`) emits companion `(push 1)/(check-sat)/(pop 1)` scopes for every extracted antecedent (or full assumptions when no `SymImplies` exists) before the final refutation `(check-sat)`.
- **Non-vacuity, permutations, and canary cross-verification (`kanban/security/lemmas/prover.py:724-1098`):**
  - `extract_obligation_antecedents` (`prover.py:724-732`) collects top-level `SymImplies` antecedents (recursing through top-level `SymAnd`).
  - `_verify_antecedent_non_vacuity` (`prover.py:735-779`) verifies `SAT(all_assumptions AND antecedent)` for every top-level `SymImplies` conjunct (returning `VACUOUS_ASSUMPTIONS` if any antecedent is unreachable) and independently cross-checks every witness via `eval_expr`. (Non-blocking note: nested `SymImplies` inside consequents are not recursively extracted, and `smt2.py` reuses the exact same extractor so ROBDD and Z3 remain 1:1.)
  - `_verify_mutation_canaries` (`prover.py:782-824`) raises `MutationCanarySurvivedError` if any canary is `UNSAT` and cross-checks every canary counterexample via `eval_expr`.
  - `prove_lemma` (`prover.py:841-1098`) removes the old permutation cap (`for perm_idx in range(1, perm_count)`), reports `reachable_node_count` consistently across `PROVEN`/`COUNTEREXAMPLE`/`VACUOUS_ASSUMPTIONS`, and tracks `permutations_checked=max(1, perms_attempted)` on `COMPLEXITY_BUDGET_EXCEEDED`.
  - `_RobddArena` keys (`(level << 32) | (low << 16) | high`, `(a << 16) | b` at `prover.py:138,174,204`) remain overflow-free because `GLOBAL_MAX_BDD_NODES = 65_536` (`prover.py:73,100`) enforces `node_id < 65536`.
- **Merkle & constant reflection (`kanban/security/lemmas/types.py:142-194`, `dag.py:46-109,286-315`):**
  - `compute_spec_sha256` (`types.py:165-194`) uses `"kb-lemma-spec/v2"` with length-prefixed `drt_oracle_id` and `mutation_canaries` (`_canonical_canary_bytes` at `types.py:142-162`).
  - `compute_reflected_constants_sha256` (`dag.py:46-109`) uses `"kb-reflected-policy-constants/v2"` covering all 15 tables/scalars (`SCOPE_CAPABILITY_MAP`, `SURFACE_KEY_PREFIXES`, `SURFACE_ALLOWED_SCOPES`, `ALLOWED_SURFACES`, `REQUIRED_APPROVER_TIERS`, `TOOL_REQUIRED_CAPABILITIES`, `MUTATING_SCOPED_TOOLS`, `ADMIN_DESTRUCTIVE_ACTIONS`, `ADMIN_WRITE_PREFIXES` in order, `ADMIN_WRITE_ACTIONS`, `ALLOWED_EPHEMERAL_TOOLS`, `MAX_DELEGATION_DEPTH`, `MAX_EPHEMERAL_CALLS`, `MAX_EPHEMERAL_TTL_NS`, `MAX_EPHEMERAL_TOOLS`).
  - `LemmaDAG.prove_all(..., strict_expected_keys=True)` (`dag.py:286-315`) rejects `None`, missing, or unexpected hash keys with `LemmaDAGError`.
- **Catalog & Z3 parity (`kanban/security/lemmas/catalog.py`, `test_z3_smt2_parity.py`, `test_wave_c1_prover_catalog_smt2.py`):**
  - 39 lemmas (9 `[sources]`, 17 `[reuse]`, 8 `[invariant]`, 5 `[theorem]`) and 47 mutation canaries; all 9 `[sources]` lemmas and all 7 new `KAN-906`/`p6_60..p6_68` lemmas carry `>= 1` canary (`test_wave_c1_prover_catalog_smt2.py:1049-1071`).
  - `_bv_succ_eq` (`catalog.py:60-77`) implements exact carry-ripple unsigned `next == prev + 1` with zero wraparound at `2^width - 1`, exhaustively verified on 4-bit (256 pairs) and 8-bit boundary cases (`test_wave_c1_prover_catalog_smt2.py:1073-1113`).
  - Strict Z3 `sat` (companion non-vacuity scopes) + `unsat` (refutation and quoted identifiers) parity passes across all 39 lemmas (`test_wave_c1_prover_catalog_smt2.py:977-1044`) and all 47 canaries yield `z3.sat` (`test_z3_smt2_parity.py:64-94`).

## 2. API Security Primitives (`kanban/security/lemmas/primitives.py`) - PASS

- **`update_workpad` retired:** Absent from both `MUTATING_SCOPED_TOOLS` (`primitives.py:138-161`) and `TOOL_REQUIRED_CAPABILITIES` (`primitives.py:163-208`).
- **11 `/mcp/admin` tools mapped to `Capability.ADMIN` (`primitives.py:194-207`):** `configure_workspace`, `manage_auth_cards`, `manage_principals_and_groups`, `manage_access_policies`, `architect_project`, `manage_cycles_and_modules`, `manage_custom_fields_and_scripts`, `manage_workflow_interceptors`, `manage_ai_and_agent_runners`, `override_ticket_provenance`, and `audit_and_purge_object_links` (alongside `destructive_lifecycle` and `test_admin_destructive` -> `Capability.DELETE`). `get_required_tool_capability` (`primitives.py:270-282`) checks `base_cap != Capability.ADMIN` before early return so destructive `action` values still escalate to `Capability.DELETE`.
- **Fail-closed project allowlists (`primitives.py:482,693-716`):** `_FAIL_CLOSED_PROJECT_TIERS = {"project", "ephemeral", "validation"}`. `allows_project` fails closed on empty `project_allowlist` for all three tiers; `allows_project_key` tightens `len(self.project_allowlist) == 1` (was `<= 1`) so empty allowlists fail closed.
- **`validate_request` path normalization (`primitives.py:495-514,788-847`):** `_normalize_http_request_path` rejects raw and percent-decoded ASCII control chars (`< 0x20`, `0x7F..0x9F`), iteratively percent-decodes up to 3 passes, normalizes `\` to `/`, collapses multi-slashes, and runs `posixpath.normpath` + leading-slash collapse. `_matches_segment_prefix` enforces exact or `/` segment boundaries on `/api/v1/admin`, `/api/v1/docs`, `/api/v1/pages`, and `/api/v1/stickies`. `docs` surface rejects any method outside `{"GET", "HEAD", "OPTIONS"}` on non-doc paths.
- **`has_aal2_provenance` & `minted_aal_level` (`primitives.py:517-530,592-600,645-674`):** `_validate_capability_mask_int` enforces strict `int` in `0..255`; `_validate_minted_aal_int` enforces `int` in `1..3` (or `None`). `__post_init__` forces `has_aal2_provenance=False` when `minted_aal_level < 2`, and `from_introspection` gates both explicit and derived `has_aal2_provenance` on `aal2_eligible` (`minted_aal is None or minted_aal >= 2`). Malformed/bool/<=0 introspection AAL values resolve to `1` (fail-closed).

## 3. Test Suite, Coverage Arithmetic & Build Gates - PASS

- **Test count & `-W error` (`docs/qa/KAN-911/unit-test-results.txt`):**
  - `kanban/tests/security/lemmas/`: `52 passed in 12.40s`, `EXIT=0` (`-W error`, `--cov-branch`).
  - Downstream caller suites (10 files): `72 passed in 9.25s`, `EXIT=0` (`-W error`).
  - `agent/tests/cli/test_validate_lemmas.py`: `12 passed in 3.40s`, `EXIT=0` (`-W error -W "ignore::SyntaxWarning"`).
  - Total: **`136 passed`** (`52 + 72 + 12 = 136`).
- **Exact combined statement + branch coverage arithmetic (`unit-test-results.txt:23-33`):**
  - `ast.py`: `(539 + 190 - 13 - 5) / 729 = 711 / 729 = 97.53%` (`98%`)
  - `catalog.py`: `(397 + 8) / 405 = 405 / 405 = 100.00%` (`100%`)
  - `dag.py`: `(203 + 72) / 275 = 275 / 275 = 100.00%` (`100%`)
  - `primitives.py`: `(354 + 164 - 1 - 3) / 518 = 514 / 518 = 99.23%` (`99%`)
  - `prover.py`: `(605 + 264 - 19 - 11) / 869 = 839 / 869 = 96.55%` (`97%`)
  - `smt2.py`: `(131 + 58 - 0 - 1) / 189 = 188 / 189 = 99.47%` (`99%`)
  - `types.py`: `(115 + 14 - 0 - 1) / 129 = 128 / 129 = 99.22%` (`99%`)
  - `TOTAL`: `Stmts=2344, Miss=33, Branch=770, BrPart=21` -> `(3114 - 54) / 3114 = 3060 / 3114 = 98.27%` -> **`98%`** (every module `>= 97%`, well above `>= 95%`).
- **Build & security gates (`docs/qa/KAN-911/build-check.txt`):** Echoed commands and `EXIT=0` for `ruff check`, `ruff format --check` (15 files), `mypy` (15 source files), `lint-imports` (`Contracts: 2 kept, 0 broken.`), `python -m scripts.check_no_dashes --all`, and `python scripts/ci/secret_scan_gate.py --full-history` (0 un-allowlisted secrets).

## 4. Diff Scope, Manifest & Turn-1 Ranges - PASS

- **Scope & exclusions (`changed-files-manifest.txt`, `build-check.txt`, `message-to-reality-checker.md`, `git-diff.patch`):** 21 entries total (15 touched source/test files + 6 `docs/qa/KAN-911/*` artifacts). Confirmed zero touches to `rls_prover.py`, `drt.py`, `attenuation.py`, `guards.py`, `receipts.py`, or `witness.py` in the manifest, `build-check.txt` 15-file commands, and Turn-1/Additional file lists.
- **Turn-1 ranges (`docs/qa/KAN-911/message-to-reality-checker.md:1-10`):** All 6 rows are `< 95` lines:
  - `ast.py#L922-L985` (64 lines; `_resolve_bv_value` ends at `L982`)
  - `primitives.py#L645-L735` (91 lines; `allows_project_key` finishes at `L739`)
  - `primitives.py#L788-L847` (60 lines; exact)
  - `dag.py#L46-L115` (70 lines; exact)
  - `prover.py#L724-L810` (87 lines; `_verify_mutation_canaries` finishes at `L824`)
  - `smt2.py#L158-L245` (88 lines; exact)
- **Unicode dashes:** `check_no_dashes --all` exited `0` (only pre-existing 6.5 MB `docs/qa/KANBA-205/mcp-transcript.txt` skipped).

## Non-Blocking Observations (Optional Follow-Ups)

1. `kanban/tests/security/lemmas/test_z3_smt2_parity.py:3,30,64` still mentions `32` / `23` in its docstring and test names even though the assertions correctly enforce `39` and `47`.
2. `kanban/security/lemmas/catalog.py:1769-1794` (`INV_P6_65_67_GATE_60M_TTL_AND_FIXTURE_ISOLATION`) constrains `gate_timeout_min >= 10 => verdict_reserve_min >= 5` in `assumptions` without repeating `verdict_reserve_min >= 5` inside `obligation`.
3. `kanban/security/lemmas/primitives.py:528` clamps unexpected `minted_aal_level > 3` to `3` (still `>= 2`); consider failing closed to `1` if out-of-range values should be untrusted. Also `allows_project_key` (`primitives.py:735-736`) still permits unknown keys when `scope_tier == "ephemeral"` and `len(project_allowlist) == 1` with empty `project_key_allowlist` (relying on callers resolving keys to UUIDs).
4. `docs/qa/KAN-911/message-to-reality-checker.md` Turn-1 pointers slightly clip tails on `primitives.py:736-739` and `prover.py:811-824` (still accurate entry points, all `< 95` lines).

Verdict: **`APPROVED`**
