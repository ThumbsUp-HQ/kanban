# Verification Proof Packet - KAN-912

- **Ticket:** `KAN-912` (`[KB-LEMMA-RLS-02] Replace Regex/Substring RLS Evaluation with SQL-Boolean AST Prover, Harden system_settings & app_has_object_capability GUCs (p6_69), and Wire Live DRT Oracles`)
- **Base Commit:** `1f4a241c230553b7417f4c24938660c54a1cf17e` (R2 remediation on `main` `7edd9a4a2`)
- **Code Commit Audited:** `646eb6a4c2e7b6e57ef20d614f346ab66c8ff2ba`
- **Visual Browser Screenshots:** `N/A - Non-UI Database/Lemma Ticket` (zero files under `kanban/web/`, zero `.tsx`/`.css` files modified).
- **Specialist Reviews:** `docs/qa/KAN-912/ui-specialist-review.md` (`N/A - Non-UI Database/Lemma Ticket`) and `docs/qa/KAN-912/api-specialist-review.md` (verbatim Round 2 `backend-architect` `Status: APPROVED` review pinned to `646eb6a4c2e7b6e57ef20d614f346ab66c8ff2ba`).

## Turn-1 Primary Source Files

> Call `repo_read_file` directly on the listed paths plus `docs/qa/KAN-912/unit-test-results.txt`, `build-check.txt`, `changed-files-manifest.txt`, and `git-diff.patch` rather than unfiltered `repo_tree`.

| File Path | Line Range | Summary |
| --- | --- | --- |
| `kanban/security/lemmas/rls_prover.py` | `L548-L635` | Strict SQL-boolean recursive-descent AST parser (`OR` -> `AND` -> `NOT` -> parens/atoms) |
| `kanban/security/lemmas/drt.py` | `L623-L715` | Live `mcp.scoping.intersect_key_and_connection_scope` DRT oracle with zero `KbMcpError` masking |
| `kanban/security/lemmas/catalog.py` | `L1180-L1235` | Strengthened `LEM_MCP_CONNECTION_SCOPE_NARROWING` rejecting project-pinned keys in workspace-wide mode |
| `database/rls/catalog_inspector.py` | `L350-L435` | Multi-column & aliased `SELECT`/`RETURNING` projection scanner (`classify_secret_return_columns`) |
| `database/migrations/sql/p6_69_harden_system_settings_and_rls_gucs.up.sql` | `L15-L100` | `kb_auth.system_settings_get()` AAL2 salt redaction and `REVOKE ALL FROM PUBLIC, app_rls_reader, kanban_relay` |
| `kanban/auth/origin_policy.py` | `L460-L505` | Preserves cached persisted `fake_env_decoy_salt` when AAL1/non-admin 5s TTL refresh returns redacted `''` |

### Additional Modified and Test Files

| File Path | Line Range | Summary |
| --- | --- | --- |
| `kanban/security/lemmas/rls_prover.py` | `L1345-L1435` | AST-aware positive top-level capability conjunct enforcement (`_node_enforces_capability_helper`) |
| `kanban/security/lemmas/rls_prover.py` | `L1440-L1525` | Pure-AST `attachments` VIEW-bit symmetry & command-to-mask binding (zero regexes in module) |
| `kanban/security/lemmas/rls_prover.py` | `L1750-L1795` | Explicit `_ALLOWLISTED_LOGIN_HASH_RPCS` check in `_audit_secdef_secret_exposure` |
| `kanban/security/lemmas/drt.py` | `L1255-L1335` | Live `database.dsn` DRT oracle calling `build_asyncpg_tcp_dsn` directly with Unicode/port/percent vectors |
| `database/rls/catalog_inspector.py` | `L480-L570` | Hardened `has_prosrc_auth_guard` stripping `$$...$$`, `$tag$...$tag$`, `E'...'` and requiring AAL2 branch |
| `database/migrations/versions/p6_69_harden_system_settings_and_rls_gucs.py` | `L1-L28` | Linear single-head Alembic revision (`down_revision = "p6_68_fake_env_decoy_settings"`) |
| `database/migrations/sql/p6_69_harden_system_settings_and_rls_gucs.down.sql` | `L1-L90` | Clean downgrade restoring `p6_68_fake_env_decoy_settings` RPC definitions and grants |
| `kanban/app.py` | `L528-L615` | Privileged bootstrap warmup (`KANBAN_MIGRATOR_DATABASE_URL`) + `kanban_app` AAL1 fallback preserving decoy salt |
| `database/tests/migrations/test_p6_69_harden_system_settings_and_rls_gucs_migration.py` | `L260-L290` | Consistent `InsufficientPrivilegeError` assertions for `app_rls_reader` & `kanban_relay` (matching `L454-L478`) |
| `kanban/tests/api/test_fake_env_decoy.py` | `L415-L502` | Live PG16 regression test proving cold-boot warmup & `kanban_app` AAL1 5s TTL refresh preserve persisted salt |
| `kanban/tests/security/lemmas/test_wave_c2_rls_prover_drt.py` | `L1038-L1125` | Negative bypass suite for AST capability checks, cast/expr masks, command-mask binding, and partition privileges |
| `kanban/tests/security/lemmas/test_wave_c2_rls_prover_drt.py` | `L1255-L1345` | Negative DRT `KbMcpError` drift-detection test & live PG16 `p6_69` + 12-probe `PROVEN` verification |
| `mcp/tests/test_mcp_capability_mask_and_cidr.py` | `L750-L835` | Live `intersect_key_and_connection_scope` DRT test aligned with zero exception masking |
| `kanban/tests/security/lemmas/test_rls_equivalence_prover.py` | `L190-L215` | Legacy soundness alignment (`POSSIBLE -> LEAK` on unpinned `SECURITY DEFINER`, 6-role catalog count) |

## RC R1 Remediation Summary (`646eb6a4c2e7b6e57ef20d614f346ab66c8ff2ba`)

1. **`p6_69` `fake_env_decoy_salt` persistence & `app_rls_reader` ACL consistency:**
   - Tightened `p6_69_harden_system_settings_and_rls_gucs.up.sql:94-97` to `REVOKE ALL ON FUNCTION kb_auth.system_settings_get() FROM PUBLIC, app_rls_reader, kanban_relay` and grant `EXECUTE` strictly to `kanban_app, kanban_migrator` (closing the asyncpg prepared-statement schema-cache bypass and resolving the `test_p6_69:269-272` vs `453-456` contradiction).
   - Updated `kanban/app.py:528-588` (`_warmup_origin_policy_cache`) to hydrate persisted salt via short-lived `KANBAN_MIGRATOR_DATABASE_URL` when configured before falling back to `kanban_app` (`aal_level=1`).
   - Updated `kanban/auth/origin_policy.py:466-498` (`load_origin_policy_snapshot`) so AAL1/non-admin 5s TTL refreshes receiving redacted `fake_env_decoy_salt = ''` never overwrite an already-hydrated persisted salt in `_CACHED_DB_ROW`.
   - Added live PG16 regression test `test_fake_env_decoy_salt_persists_across_warmup_and_aal1_ttl_refresh` in `kanban/tests/api/test_fake_env_decoy.py:415-502`.
2. **Removed DRT `KbMcpError` exception masking & hardened extended oracles:**
   - Strengthened `LEM_MCP_CONNECTION_SCOPE_NARROWING` in `kanban/security/lemmas/catalog.py:1180-1225` to require non-empty `req_projects` whenever `key_projects` is non-empty, matching `mcp/scoping.py:525-541`.
   - Removed the `KbMcpError` catch-and-override and hardcoded `(0, 1, 2, 3)` in `kanban/security/lemmas/drt.py:623-668` and `mcp/tests/test_mcp_capability_mask_and_cidr.py:790-805`, plus added `test_drt_mcp_connection_scope_detects_workspace_mode_fail_open_drift`.
   - Removed private `_validate_drt_dsn_host` in `drt.py` so `build_asyncpg_tcp_dsn` exercises `_validate_db_host` directly; added `\x85`/`\u2028`/`\u2029` secret-file fixtures, `:port` / `%` host smuggling vectors, 4-backtick vs 3-backtick fence mismatch, and `FAIL-GATE` contradiction markers.
3. **Pure-AST `rls_prover.py` capability & attachments checks (zero regexes):**
   - Deleted `_ATTACHMENT_OWNER_CAP_RE`, `_ATTACHMENT_OBJ_CAP_RE`, and `import re` from `kanban/security/lemmas/rls_prover.py`.
   - Replaced token-adjacency checks with `_node_enforces_capability_helper` (requiring positive top-level capability conjuncts across all `OR` branches, rejecting `true OR ...`, `NOT ...`, `= false`, `COALESCE(...)`).
   - Made `_audit_attachments_view_bit_symmetry` AST-aware, rejecting cast/expression masks (`4::integer`, `CAST(4 AS integer)`, `(2 + 2)`) and enforcing per-`(cmd, label)` mask bindings (`SELECT`: `{1}`, `INSERT`: `{3, 5}`, `UPDATE USING`: `{1, 3, 5}`, `UPDATE WITH CHECK`: `{3, 5}`, `DELETE`: `{1, 3, 5, 64, 128}`).
   - Fixed `_ancestor_has_restrictive_guard` to evaluate ancestor policies against child partition privileges (`privilege_source=table`), replaced blanket `*_hash` skip with explicit `_ALLOWLISTED_LOGIN_HASH_RPCS`, wired `attachments_owner_capability_and_deny_parity` to live `evaluate_capabilities()`, updated `_SecDefSnapshotProto`, and restricted `_strip_public_prefix` to schema-qualifier position.
4. **Hardened `database/rls/catalog_inspector.py`:**
   - Upgraded `_strip_sql_comments_outside_quotes` to strip `$$...$$`, `$tag$...$tag$`, and `E'...'` backslash-escaped string literals fail-closed.
   - Removed bare `"current_setting('app.aal_level'"` from `_PROSRC_AUTH_GUARD_MARKERS` and required an explicit AAL2 threshold comparison + conditional branch (`if`/`elsif`/`case`/`raise`).
   - Replaced `_PROSRC_SELECT_SECRET_RE` with `_extract_prosrc_return_projections` scanning all projected columns in non-`INTO` `SELECT`/`RETURNING` clauses even when `return_columns` is non-empty (ignoring dot-prefixed record qualifiers and boolean guard flags).

## Test & Coverage Summary (Pinned to `646eb6a4c2e7b6e57ef20d614f346ab66c8ff2ba`)

- **PG16 Test Suite (`docs/qa/KAN-912/unit-test-results.txt`):** `165 passed in 88.00s` under `-W error` (`EXIT=0`) across `kanban/tests/security/lemmas/`, `database/tests/migrations/test_p6_69_harden_system_settings_and_rls_gucs_migration.py`, `kanban/tests/api/test_fake_env_decoy.py`, `kanban/tests/api/test_admin_system_settings_origins.py`, `kanban/tests/cli/test_ctl_db_audit_rls.py`, `database/tests/test_rls_credential_boundary.py`, `database/tests/test_sec_dbrls_008.py`, `database/tests/test_sec_dbrls_010.py`, `agent/tests/test_sec_agent_003.py`, and `mcp/tests/test_mcp_capability_mask_and_cidr.py`.
- **Combined Statement + Branch Coverage (`>= 95.0%` required):**
  - `database/rls/catalog_inspector.py`: **`97%`** (`376` stmts / `7` miss, `146` branches / `11` partial -> `504/522 = 96.55%`)
  - `kanban/security/lemmas/drt.py`: **`99%`** (`614` stmts / `8` miss, `88` branches / `1` partial -> `693/702 = 98.72%`)
  - `kanban/security/lemmas/rls_prover.py`: **`96%`** (`1,068` stmts / `29` miss, `422` branches / `24` partial -> `1,437/1,490 = 96.44%`)
  - **TOTAL:** **`97%`** (`2,058` stmts / `44` miss, `656` branches / `36` partial -> `2,634/2,714 = 97.05%`)
- **Static & Governance Checks (`docs/qa/KAN-912/build-check.txt`, all `EXIT=0`):**
  - `uv run kanban-ctl db check-migrations --static-only`: `OK: All 136 migrations valid. Single head: p6_69_harden_system_settings_and_rls_gucs`
  - `uv run ruff check` & `uv run ruff format --check` across all 12 touched Python files
  - `uv run mypy` across all 12 touched Python files: `Success: no issues found in 12 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken`
  - `uv run python -m scripts.check_no_dashes --all`: `EXIT=0`
  - `python3 scripts/ci/secret_scan_gate.py --full-history`: `SECRET GATE PASSED`
