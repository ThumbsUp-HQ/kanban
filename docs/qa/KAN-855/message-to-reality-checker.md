# Verification Proof Packet - KAN-855

- **Ticket:** `KAN-855` (`[KB-LEMMA-SEC-02] Implement PostgreSQL pgrls 4-Verdict Equivalence Prover, AS RESTRICTIVE RLS & ERA Parity Migration (p6_57), Dev Z3/Hypothesis Suite & kanban-ctl db audit-rls`)
- **Requirement Traceability:** `[KB-LEMMA-SEC-02, S3.2, S3.3, S12.1, S15.1, KANBA-162]`
- **Visual Browser Screenshots:** `N/A - Non-UI Database & CLI Ticket` (explicitly designated non-UI database migration, catalog prover, and operator CLI ticket in `KAN-855` Forensic Verification Proof specification; zero files under `kanban/web/` modified).
- **Specialist Reviews:** Attached and `APPROVED` in `docs/qa/KAN-855/api-specialist-review.md` (`backend-architect` + `security-engineer`) and `docs/qa/KAN-855/ui-specialist-review.md` (`N/A - Non-UI Database & CLI Ticket`).

---

## 1. Requirement-to-File/Line Forensic Map

### 1.1 Dev-Only `z3-solver` & `hypothesis` Supply-Chain Pin & Runtime SBOM Parity (Action 2)
- **Exact Dev-Only Version Pins (`pyproject.toml`, `uv.lock`):**
  - `pyproject.toml:35-37`: `hypothesis==6.177.1` (`MPL-2.0`) and `z3-solver==4.15.4.0` (`MIT`) added strictly under `[dependency-groups] dev`. Zero packages added to `kanban/pyproject.toml`, `database/pyproject.toml`, `mcp/pyproject.toml`, or `agent/pyproject.toml`.
  - `pyproject.toml:149-151`: Added `[[tool.mypy.overrides]]` entry for `module = ["z3", "z3.*"]` (`ignore_missing_imports = true`).
  - `docs/qa/KAN-855/runtime-sbom-parity.txt:1-102`: Isolated `uv sync --locked --no-dev` CycloneDX 1.5 SBOM component inventory (`kanban.ops.sbom.generate_cyclonedx_1_5`) verified byte-identical before and after (`121` total components, `81` PyPI components, `HAS_Z3: False`, `HAS_HYPOTHESIS: False`).
- **Z3 SMT-LIB 2.6 (`QF_BV`) Parity Suite (`kanban/tests/security/lemmas/test_z3_smt2_parity.py:1-94`):**
  - `test_z3_proves_all_32_canonical_lemmas_and_non_vacuity` (`lines 30-60`): Feeds every `.smt2` script exported by `kanban.security.lemmas.smt2` across all 32 `KAN-854` lemmas into `z3.Solver()`, confirming `z3.sat` on all 32 non-vacuity `SAT(Assumptions)` checks and `z3.unsat` on all 32 refutation `UNSAT(Assumptions AND NOT Obligation)` checks.
  - `test_z3_kills_all_23_mutation_canaries` (`lines 63-94`): Exports all 23 registered `MutationCanary` formulas to `.smt2` and confirms `z3.sat` (counterexample exists) on 23/23 mutants, matching `FiniteDomainProver` 100%.

### 1.2 Forward Migration `p6_57_restrictive_rls_and_secdef_hardening` & 4 SQL/ERA Split-Brain Fixes (Action 3)
- **Migration Scaffold & Linear Single-Head Chain:**
  - `database/migrations/versions/p6_57_restrictive_rls_and_secdef_hardening.py:1-28`: Generated via `kanban-ctl db new-migration` with `revision = "p6_57_restrictive_rls_and_secdef_hardening"` and `down_revision = "p6_56_oauth_client_token_auth_lookup"` (paired with `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql:1-1357` and `.down.sql:1-673`).
  - Verified by `uv run kanban-ctl db check-migrations --static-only` (`124` migrations valid, single head `p6_57_restrictive_rls_and_secdef_hardening` in `docs/qa/KAN-855/build-check.txt`) and `upgrade -> downgrade -> upgrade` lifecycle test in `database/tests/migrations/test_p6_57_restrictive_rls_and_secdef_hardening_migration.py:29-92`.
- **`AS RESTRICTIVE` Tenant-Isolation Guards Across Workspace-Scoped `public` Tables:**
  - `p6_57_restrictive_rls_and_secdef_hardening.up.sql:1012-1260`: Installs `AS RESTRICTIVE FOR ALL TO kanban_app, app_rls_reader` policies (`<table>_restrictive_ws_rls`) with symmetric `USING` and `WITH CHECK` workspace predicates across all non-exempt, non-isolated `public` tables (`workspaces` `id = app_current_workspace_id()`, standard tenant tables `workspace_id = app_current_workspace_id()`, and nullable-workspace server-tier tables requiring server-tier role/scope when `workspace_id IS NULL`).
- **`SECURITY DEFINER` Function Hardening (`REVOKE PUBLIC` + Pinned `search_path = pg_catalog, public`):**
  - `p6_57_restrictive_rls_and_secdef_hardening.up.sql:1262-1345`: Iterates all `prosecdef = true` functions in `public`, `kb_auth`, and `kb_infra` (excluding `kb_harness`), revokes `PUBLIC` `EXECUTE`, preserves explicit `EXECUTE` grants on required non-public roles, and pins `search_path = pg_catalog, public` wherever `proconfig` lacked a safe `pg_catalog`-first path (remediating `public.rebuild_group_closure(uuid)` which previously had `search_path=public, pg_temp`).
- **4 SQL/ERA Capability Split-Brains Remediated:**
  1. *Project-Scoped `private` Saved Views:* `p6_57_restrictive_rls_and_secdef_hardening.up.sql:742-778, 982-1002` evaluates `WHEN p.object_type = 'view' AND p.view_visibility = 'private'` before `AGENT`/`SERVICE_PRINCIPAL` and `eff_project_id IS NOT NULL` branches in `rebuild_effective_access_for_workspace` (preserving `da.direct_allow`), upgrades `views_era_refresh_trg` to `AFTER INSERT OR UPDATE`, replaces `views_select_rls` with `workspace_id = app_current_workspace_id() AND app_has_object_capability(id, 1)`, and rebuilds `ERA` across existing workspaces (`lines 1348-1356`).
  2. *Cross-Workspace Human `SERVER_ADMIN` Parity:* `p6_57_restrictive_rls_and_secdef_hardening.up.sql:106-272, 665-692, 876-975` includes active cross-workspace `USER` `SERVER_ADMIN` principals (direct and group-bound) in `rebuild_effective_access_for_workspace` and its triggers, returns `ARRAY[p_principal_id]` in `app_effective_principal_set_for` for foreign-workspace active `SERVER_ADMIN`s while closing unbound `v_current_ws IS NULL` leaks for non-`SERVER_ADMIN`s, updates `kb_auth_can_access_workspace`, and exposes session-confined `SECURITY DEFINER` `app_is_active_effective_principal(uuid, uuid default null)` invoked by `_is_principal_active` in `kanban/security/permissions.py:88-98`.
  3. *SQL `app.token_scopes` Clamp:* `p6_57_restrictive_rls_and_secdef_hardening.up.sql:22-59, 481-612` adds `app_parse_token_scope_mask(text)` aligned 1:1 with `SCOPE_CAPABILITY_MAP` in `kanban/security/lemmas/primitives.py:78-110` (including `"realtime": Capability.VIEW`) and enforces `(app_parse_token_scope_mask(v_scopes) & p_mask) = p_mask` plus multi-group `BIT_OR(allow_mask) & ~BIT_OR(deny_mask)` aggregation inside `app_has_object_capability`. Canonical token scopes were also aligned across internal `RLSContext` call sites (`gate_worker.py`, `lease_sweeper.py`, `agent/gates/runner.py`, `agent/budget.py`, `webhooks_scm.py`, `outbound_dispatcher.py`, `sticky_promo_ai.py`, `validate_sparkle.py`).
  4. *`objects_select_rls` OBO & Boundary Parity:* `p6_57_restrictive_rls_and_secdef_hardening.up.sql:1004-1010` updates `objects_select_rls` to `workspace_id = app_current_workspace_id() AND app_has_object_capability(id, 1)`, paired with session-confined `app_lookup_object_project_scope` and `app_eval_principal_era_mask` in `kanban/security/permissions.py:39-85, 155-168` so `evaluate_capabilities` works identically under `SET LOCAL ROLE kanban_app` (`FORCE RLS`).

### 1.3 PostgreSQL Catalog Inspector (Action 4)
- **`database/rls/catalog_inspector.py:1-402` & `database/rls/__init__.py:1-45`:**
  - Defines `EXEMPT_RLS_TABLES = frozenset({"alembic_version", "link_type_matrix"})` (`line 35`), `EXPECTED_RLS_GUCS` (10 GUCs matching `database/rls/context.py` at `lines 42-54`), frozen snapshot dataclasses `RlsPolicyEntry` (`line 57`), `RlsTableSnapshot` (`line 71`), `RlsRoleSnapshot` (`line 91`), `SecurityDefinerFuncSnapshot` (`line 103`), `RlsExposedViewSnapshot` (`line 117`), `RlsCatalogSnapshot` (`line 130`), `is_pinned_safe_search_path` (`line 140`), and `inspect_rls_catalog(session)` (`line 303`) excluding `kb_harness` and maintaining `0` imports from `kanban`, `mcp`, or `agent` (`100%` branch coverage in `docs/qa/KAN-855/unit-test-results.txt`).

### 1.4 4-Verdict `pgrls` Prover & Operator CLI (Action 5)
- **Clean Layering Without `mcp -> database` Transitive Imports:**
  - `kanban/security/lemmas/__init__.py` does not export `rls_prover`, and `kanban/security/rls_bridge.py:1-19` bridges `database.rls` outside `kanban/security/lemmas/` so `kanban/security/lemmas/*.py` retains `0` `database` and `0` `mcp` AST imports (`uv run lint-imports` exits `0` with `2 kept, 0 broken`).
- **4-Verdict Catalog & `SAVEPOINT` Equivalence Prover (`kanban/security/lemmas/rls_prover.py:1-1479`):**
  - Defines `RlsVerdict(StrEnum)` (`PROVEN`, `LEAK`, `POSSIBLE`, `UNKNOWN` at `line 155`), `RlsTableProof` (`line 179`), `RlsEquivalenceProbeResult` (`line 214`), `RlsEquivalenceReport` (`schema_version = "kb-pgrls-audit/v1"` at `lines 152, 235`), structural predicate tree evaluator `_eval_predicate_tree` (`line 443`), unmerged partition auditing (`line 623`), capability-gated `PERMISSIVE` `SELECT` checks (`line 558`), `SECURITY DEFINER` and view/matview checks (`line 756`), and `verify_rls_catalog_equivalence(session, run_equivalence_probes=True)` (`line 1413`) executing rolled-back `SAVEPOINT` SQL-vs-Python equivalence probes under `SET LOCAL ROLE kanban_app` (`97%` branch coverage in `docs/qa/KAN-855/unit-test-results.txt`).
- **Operator CLI `kanban-ctl db audit-rls` (`kanban/cli/db.py:34-112, 212-246`):**
  - Adds `kanban-ctl db audit-rls [--equivalence / --no-equivalence] [--json-out <PATH|->]` enforcing `check_forbidden_secret_args` (`kanban/cli/ctl.py`), exiting `0` iff `LEAK == 0 and POSSIBLE == 0 and UNKNOWN == 0`, `2` on any non-`PROVEN` verdict, and `1` on runtime/connection error.

---

## 2. Mandatory Feature Unit Tests & Coverage Summary

- `kanban/tests/security/lemmas/test_z3_smt2_parity.py`: 32/32 lemma refutations (`unsat`) + 32/32 non-vacuity checks (`sat`) + 23/23 mutation canaries (`sat`) verified by `z3.Solver()`.
- `database/tests/migrations/test_p6_57_restrictive_rls_and_secdef_hardening_migration.py`: Full `p6_56 -> p6_57 -> p6_56 -> p6_57` migration lifecycle, `AS RESTRICTIVE` catalog count, `SECURITY DEFINER` `PUBLIC` revocation + `search_path` pinning, and 1:1 `app_parse_token_scope_mask` parity.
- `kanban/tests/security/lemmas/test_rls_equivalence_prover.py`: Clean catalog 100% `PROVEN` (`107` `PROVEN`, `2` `EXEMPT`, `0` `LEAK`/`POSSIBLE`/`UNKNOWN`) with `kb_harness` exclusion; negative `SAVEPOINT` DDL mutation traps `(a)`-`(f)` (`0` DDL residue); deterministic `Hypothesis` (`database=None, derandomize=True, deadline=None`) `SAVEPOINT` tests under `SET LOCAL ROLE kanban_app` verifying 8-bit `SQL_RowVisible <=> (Capability.VIEW in evaluate_capabilities)` across cross-workspace, explicit-deny, OBO agent, project-scoped `private` view (member denied, direct-shared user allowed), cross-workspace human `SERVER_ADMIN`, narrowed `app.token_scopes`, and project-clamped `CredentialBoundary`; plus direct `SECURITY DEFINER` cross-tenant oracle negative tests.
- `kanban/tests/cli/test_ctl_db_audit_rls.py`: Exit `0` live `kb-pgrls-audit/v1` JSON output (`-` and file path), exit `2` on `LEAK`/`POSSIBLE`, exit `1` on runtime error, and secret-flag rejection on `argv`.
- Branch coverage (`docs/qa/KAN-855/unit-test-results.txt`): **`100%`** on `database/rls/catalog_inspector.py` (`>= 95%` required) and **`97%`** on `kanban/security/lemmas/rls_prover.py` (`>= 95%` required), `0` warnings under `-W error`.

---

## 3. Forensic Verification Proof Files in `docs/qa/KAN-855/`

1. `docs/qa/KAN-855/git-diff.patch` - Complete unified `git diff` for `KAN-855`.
2. `docs/qa/KAN-855/unit-test-results.txt` - Verbatim exit-`0` output of the required `pytest -W error` + `--cov-branch` suite.
3. `docs/qa/KAN-855/build-check.txt` - Verbatim exit-`0` output of `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `license_gate`, and `kanban-ctl db check-migrations --static-only`.
4. `docs/qa/KAN-855/rls-equivalence-audit.json` - Raw JSON output of `uv run kanban-ctl db audit-rls --equivalence --json-out -` showing `overall_verdict: "PROVEN"` and `0` `LEAK`/`POSSIBLE`/`UNKNOWN` tables.
5. `docs/qa/KAN-855/runtime-sbom-parity.txt` - Isolated `uv sync --locked --no-dev` CycloneDX 1.5 SBOM component parity verification (`z3-solver` and `hypothesis` absent from runtime SBOM).
6. `docs/qa/KAN-855/api-specialist-review.md` - Attached and `APPROVED` `backend-architect` + `security-engineer` specialist audit reviews.
7. `docs/qa/KAN-855/ui-specialist-review.md` - Explicit `N/A - Non-UI Database & CLI Ticket` verification record.
8. `docs/qa/KAN-855/changed-files-manifest.txt` - `sha256sum` manifest passing `sha256sum -c`.
9. `docs/qa/KAN-855/message-to-reality-checker.md` - This forensic traceability map.
