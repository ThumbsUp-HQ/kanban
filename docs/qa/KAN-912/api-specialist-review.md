Status: APPROVED

# Backend, Database & RLS-Lemma Specialist Review (Round 2) - KAN-912

- **Ticket:** `KAN-912` (`[KB-LEMMA-RLS-02]`)
- **Reviewer:** `backend-architect` (Native Custom Subagent, Read-Only Audit)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-kan912-b544df6a`
- **Reported Worktree Commit:** `a690261387f29673a720ec58bdd6ca94fa82da80` (code SHA in raw logs: `646eb6a4c2e7b6e57ef20d614f346ab66c8ff2ba`)

## 1. Round 1 Critical & Medium Remediation Verification Against Live Source

1. **`p6_69` `fake_env_decoy_salt` Persistence, ACL Hardening & Bootstrap Warmup - PASS:**
   - `database/migrations/sql/p6_69_harden_system_settings_and_rls_gucs.up.sql` revokes `ALL` on `kb_auth.system_settings_get()` from `PUBLIC, app_rls_reader, kanban_relay` and grants `EXECUTE` strictly to `kanban_app, kanban_migrator` (`L94-L97`), in addition to internal `v_caller_role NOT IN ('app_rls_reader', 'kanban_relay')` gating and AAL2 active `SERVER_ADMIN` checks. `system_settings_upsert()` enforces identical revokes and AAL2 checks.
   - `database/migrations/sql/p6_69_harden_system_settings_and_rls_gucs.down.sql` cleanly restores `p6_68_fake_env_decoy_settings` RPC definitions and grants (including `app_rls_reader`).
   - `database/tests/migrations/test_p6_69_harden_system_settings_and_rls_gucs_migration.py` is now internally consistent, asserting `asyncpg.InsufficientPrivilegeError` for both `app_rls_reader` and `kanban_relay` on `system_settings_get()` at both `L265-L282` and `L455-L460`.
   - `kanban/app.py:528-585` (`_warmup_origin_policy_cache`) hydrates via short-lived `KANBAN_MIGRATOR_DATABASE_URL` when present before falling back to `kanban_app` (`aal_level=1`).
   - `kanban/auth/origin_policy.py:466-481` (`load_origin_policy_snapshot`) preserves any already-cached persisted `fake_env_decoy_salt` when an AAL1/non-admin 5s TTL refresh returns redacted `''`.
   - Live PG16 regression test `test_fake_env_decoy_salt_persists_across_warmup_and_aal1_ttl_refresh` (`kanban/tests/api/test_fake_env_decoy.py:415-502`) verifies cold-boot hydration, direct `kanban_app` AAL1 SQL redaction to `''`, 5s TTL refresh preservation, and nil-UUID warmup preservation.

2. **Live DRT Oracle Exception Unmasking & `catalog.py` Alignment (`drt.py`, `catalog.py`, `mcp/tests/`) - PASS:**
   - `LEM_MCP_CONNECTION_SCOPE_NARROWING` (`kanban/security/lemmas/catalog.py:1180-1240`) requires `SymImplies(key_has_projects, req_has_projects)` in both `assumptions` and `obligation`, rejecting project-pinned keys in workspace-wide mode.
   - `kanban/security/lemmas/drt.py:623-720` invokes live `intersect_key_and_connection_scope` without masking workspace-mode `KbMcpError` drift and preserves the `b-kan906` merge-compatibility alignment at `drt.py:704-705` (`allowed_project_keys=key_projs if has_proj_scope else None`, `credential_boundary=boundary`).
   - `mcp/tests/test_mcp_capability_mask_and_cidr.py:750-815` matches live `intersect_key_and_connection_scope` semantics with explicit project-pinned workspace rejection and zero exception masking.

3. **Pure-AST `rls_prover.py` Hardening (Zero `re` Imports) - PASS:**
   - Confirmed zero `import re` in `kanban/security/lemmas/rls_prover.py:1-45`; strict recursive-descent SQL-boolean parser (`_SqlBoolParser`, `L548-L655`) drives all policy checks.
   - `_strip_public_prefix` (`rls_prover.py:673-694`) checks `not prev_is_dot` so only leading `public.` schema qualifiers are stripped and table/nested qualifiers stay intact.
   - `_node_enforces_capability_helper` (`rls_prover.py:1383-1396`) requires positive top-level capability helper conjuncts across every `OR` branch, rejecting `true OR ...`, `NOT ...`, `= false`, and `COALESCE(...)` (verified by negative bypass tests in `test_wave_c2_rls_prover_drt.py:1038-1100`).
   - `_audit_attachments_view_bit_symmetry` (`rls_prover.py:1463-1515`) parses AST calls, collects negated calls too (`_collect_capability_calls_from_ast`), rejects cast/expression masks via `_extract_strict_attachment_mask` (`NUMBER` literal only), and enforces command-to-mask bindings (`_ATTACHMENT_CAPABILITY_MASKS_BY_CMD`: `SELECT USING: {1}`, `INSERT WITH CHECK: {3, 5}`, `UPDATE USING: {1, 3, 5}`, `UPDATE WITH CHECK: {3, 5}`, `DELETE USING: {1, 3, 5, 64, 128}`).
   - `_ancestor_has_restrictive_guard` (`rls_prover.py:1269-1295`) passes `privilege_source=table` into `_has_valid_restrictive_guard` so grandparent restrictive policies must cover the union of ancestor and leaf partition role privileges.
   - `_audit_secdef_secret_exposure` (`rls_prover.py:1750-1778`) replaces blanket `*_hash` skipping with exact `_ALLOWLISTED_LOGIN_HASH_RPCS` (`rls_prover.py:176-182`).
   - `evaluate_capabilities` is imported directly from `kanban.security.permissions` (`rls_prover.py:30`).

4. **Hardened `database/rls/catalog_inspector.py` - PASS:**
   - `_strip_sql_comments_outside_quotes` (`catalog_inspector.py:513-554`) strips `--` line comments, nested `/* ... */` block comments, `$$...$$` / `$tag$...$tag$` dollar-quoted literals (`_DOLLAR_TAG_RE`), and `E'...'` backslash-escaped string literals (`_is_escape_string_prefix`, `_consume_quoted_sql_literal`), failing closed (returning `""`) on any unclosed comment or literal.
   - `has_prosrc_auth_guard` (`catalog_inspector.py:557-576`) removes bare `"current_setting('app.aal_level'"` from `_PROSRC_AUTH_GUARD_MARKERS` and requires `_PROSRC_AAL2_THRESHOLD_RE` plus a conditional/branch keyword (`if`/`elsif`/`case`/`raise`).
   - `classify_secret_return_columns` / `_extract_prosrc_return_projections` (`catalog_inspector.py:362-436`) inspects both declared return columns and every non-`INTO` `SELECT`/`RETURNING` projection (even when `return_columns` is non-empty), catching aliased secret columns and multi-column projections while ignoring dot-prefixed record qualifiers via `_SQL_IDENT_RE` and `_BOOLEAN_FLAG_PREFIXES`.

## 2. QA Evidence Packet & Coverage Arithmetic (`docs/qa/KAN-912/`)

- **`unit-test-results.txt` (pinned to `646eb6a4c2e7b6e57ef20d614f346ab66c8ff2ba`):** `165 passed in 88.00s` under `-W error --cov-branch`, `EXIT=0`.
- **Exact Combined Statement + Branch Coverage Verified:**
  - `database/rls/catalog_inspector.py`: `504/522 = 96.55%` (reported `97%`).
  - `kanban/security/lemmas/drt.py`: `693/702 = 98.72%` (reported `99%`).
  - `kanban/security/lemmas/rls_prover.py`: `1437/1490 = 96.44%` (reported `96%`).
  - **TOTAL:** **`2634/2714 = 97.05%`** (reported `97%`).
- **`build-check.txt` (pinned to `646eb6a4c2e7b6e57ef20d614f346ab66c8ff2ba`):** `7/7` checks report `EXIT=0` (`check-migrations --static-only` with `136` migrations and single head `p6_69_harden_system_settings_and_rls_gucs`, `ruff check`, `ruff format --check`, `mypy` 12 files, `lint-imports` `2 kept, 0 broken`, `check_no_dashes --all`, `secret_scan_gate.py --full-history`).
- **`message-to-reality-checker.md`:** Zero `"Pending"` placeholders; all 20 Turn-1 primary source slices are <= 91 lines.
- **`ui-specialist-review.md`:** `N/A - Non-UI Database/Lemma Ticket`.
- **`changed-files-manifest.txt`:** 20 `sha256sum` entries covering the 14 repo files plus 6 `docs/qa/KAN-912/*` artifacts.

## 3. Non-Blocking Coordinator Follow-Ups

1. **Refresh Packet Metadata After Writing This Review:** After saving this Round 2 review to `docs/qa/KAN-912/api-specialist-review.md`, update the specialist review bullet in `docs/qa/KAN-912/message-to-reality-checker.md` and regenerate `docs/qa/KAN-912/changed-files-manifest.txt`.
2. **Commit Parity Check:** Verify `git diff 646eb6a4c2e7b6e57ef20d614f346ab66c8ff2ba..a690261387f29673a720ec58bdd6ca94fa82da80` touches only `docs/qa/KAN-912/` artifacts.
3. **Optional Future Hardening (`rls_prover.py:1479`):** Flag permissive `INSERT` policies on `attachments` with `with_check=None` or `""`.
4. **Optional Future Hardening (`origin_policy.py:466-481`):** If an AAL2 `SERVER_ADMIN` intentionally clears `fake_env_decoy_salt` to `""` without calling `update_origin_policy_cache`, TTL cache preserves the prior salt until restart or explicit cache update.

Verdict: APPROVED
