# Verification Proof Packet - KAN-912

- **Ticket:** `KAN-912` (`[KB-LEMMA-RLS-02] Replace Regex/Substring RLS Evaluation with SQL-Boolean AST Prover, Harden system_settings & app_has_object_capability GUCs (p6_69), and Wire Live DRT Oracles`)
- **Base Commit:** `1f4a241c230553b7417f4c24938660c54a1cf17e`
- **Visual Browser Screenshots:** `N/A - Non-UI Database & Security Prover Ticket` (zero files under `kanban/web/`, zero `.tsx`/`.css` files modified).
- **Specialist Reviews:** `docs/qa/KAN-912/ui-specialist-review.md` (`N/A - Non-UI Database & Security Prover Ticket`) and `docs/qa/KAN-912/api-specialist-review.md` (`Pending Round 2 backend-architect and security-engineer specialist review`).

## Turn-1 Primary Source Files

| File Path | Line Range | Summary |
| --- | --- | --- |
| `kanban/security/lemmas/rls_prover.py` | `L535-L625` | Strict SQL-boolean recursive-descent AST parser (`OR` -> `AND` -> `NOT` -> parens/atoms) |
| `kanban/security/lemmas/drt.py` | `L210-L283` | Multi-coordinate 1D + coupled 2D pair delta-shrinking (`shrink_drt_vector`) |
| `database/rls/catalog_inspector.py` | `L265-L355` | Fail-closed `security_invoker` boolean parser and secret return-column extractor |
| `database/migrations/versions/p6_69_harden_system_settings_and_rls_gucs.py` | `L1-L28` | Linear single-head Alembic revision (`down_revision = "p6_68_fake_env_decoy_settings"`) |
| `database/migrations/sql/p6_69_harden_system_settings_and_rls_gucs.up.sql` | `L1-L92` | `kb_auth.system_settings_get()` `fake_env_decoy_salt` redaction to AAL2 `SERVER_ADMIN` / privileged roles |
| `database/migrations/sql/p6_69_harden_system_settings_and_rls_gucs.down.sql` | `L1-L90` | Clean downgrade restoring `p6_68_fake_env_decoy_settings` RPC definitions |
| `kanban/tests/security/lemmas/test_wave_c2_rls_prover_drt.py` | `L145-L230` | Adversarial SQL-boolean predicate suite, 6-role/partition/SECDEF tests, and 13-oracle live DRT suite |
| `database/tests/migrations/test_p6_69_harden_system_settings_and_rls_gucs_migration.py` | `L175-L265` | `MigrationHarness` `up -> down -> up` and `FORCE RLS` `kanban_app` / `app_rls_reader` PG16 tests |
| `kanban/tests/security/lemmas/test_rls_equivalence_prover.py` | `L190-L210` | Approved legacy soundness alignment (`POSSIBLE -> LEAK` on unpinned `SECURITY DEFINER`, `3 -> 7` 6-role count) |

## Additional Source Ranges

- `kanban/security/lemmas/rls_prover.py`:
  - `L140-L205`: Added `"attachments"` to `_CAPABILITY_GATED_OBJECT_TABLES`, `_ALLOWED_ATTACHMENT_CAPABILITY_MASKS = {1, 3, 5, 64, 128}`, `_PRIVILEGED_NULL_WS_ROLES = {"SERVER_ADMIN", "WORKSPACE_ADMIN"}`, and 6-role `_ALL_REQUIRED_DB_ROLES`.
  - `L410-L534`: Strict SQL lexer (`_tokenize_sql_bool`) rejecting `--` and `/* */` comments, `E'...'`/`B'...'`/`X'...'` escaped literals, control characters, and malformed numeric identifiers, plus `_slice_looks_boolean` postfix guard.
  - `L795-L1180`: Exact `[<table_name>.]<col> = app_current_workspace_id()` qualifier enforcement, privileged nullable-workspace role allowlist, `(EXISTS (...))` `comment_reactions` join+workspace AST evaluation rejecting `UNION`/`INTERSECT`/`EXCEPT`/`LIMIT`/`OFFSET`/`FETCH`/`GROUP`/`HAVING`/`WINDOW`/`ORDER` clauses (`_FORBIDDEN_SUBQUERY_CLAUSES`), and distributive `_BoolAnd` -> `_BoolOr` fact propagation.
  - `L1220-L1375`: Grandparent partition hierarchy walker (`_ancestor_has_restrictive_guard`) and `p6_62` `attachments` `{1, 3, 5, 64, 128}` `VIEW`-bit symmetry auditor (`_audit_attachments_view_bit_symmetry`).
  - `L1495-L1630`: 6-role flag/membership auditor (`_audit_role_snapshots`), `app_rls_reader` write-privilege `LEAK` escalation, `kanban_relay_privileges` coverage, `SECURITY DEFINER` unpinned `search_path` / `PUBLIC EXECUTE` / secret-returning RPC `LEAK` escalation, and `relkind == "m"` materialized view `LEAK` check.
  - `L1940-L2145`: Expanded `SAVEPOINT` equivalence probes (`attachments_owner_capability_and_deny_parity`, `obo_empty_token_scopes_fail_closed`, `unknown_token_scope_fail_closed`, `malformed_rls_guc_casts_fail_closed`, `system_settings_decoy_salt_aal2_and_reader_redaction`).
- `database/rls/catalog_inspector.py`:
  - `L55-L160`: `AUDITED_DB_ROLES` (6 roles), PostgreSQL boolean spellings, and secret return-column patterns (`*_salt`, `*_secret`, `*_hash`, `*_key`) with benign identifier exclusions.
  - `L356-L720`: Quote-aware SQL comment stripper (`_strip_sql_comments_outside_quotes`) in `has_prosrc_auth_guard` (excluding bare local variable `v_can_read_decoy_salt`), plus SQL catalog queries capturing `kanban_relay_privileges`, `execute_roles`, `return_columns`, `secret_return_columns`, `prosrc_has_auth_guard`, and fail-closed `parse_security_invoker_reloption`.
- `database/migrations/sql/p6_69_harden_system_settings_and_rls_gucs.up.sql`:
  - `L95-L234`: `kb_auth.system_settings_upsert()` revoking `app_rls_reader`/`kanban_relay` and enforcing `app.aal_level >= 2` + active `SERVER_ADMIN` under `SET LOCAL ROLE` / `session_user`.
  - `L245-L440`: `public.app_has_object_capability()` enforcing `EXCEPTION WHEN OTHERS THEN RETURN FALSE` on all GUC integer/UUID/array casts and failing closed on invalid/empty token scopes while preserving human cookie sessions (`token_scopes='session'`) and non-token human/service `RLSContext` calls.
- `kanban/security/lemmas/drt.py`:
  - `L350-L465`: Lazy `importlib.import_module` cross-layer loaders keeping `0` static `database`/`mcp` AST imports (`uv run lint-imports` `2 kept, 0 broken`).
  - `L575-L954`: Live `mcp.scoping.{parse_connection_scope,intersect_key_and_connection_scope,enforce_credential_boundary_on_tool_call}`, live `ScriptDepthGuardMiddleware` ASGI dispatch, live `kanban.custom_fields.{approvals,manifest}`, and expanded CIDR/OBO/lease oracles.
  - `L955-L1520`: 5 extended live module DRT oracles (`amep_attenuation_chain`, `gdp_lemma_witness`, `lemma_proof_receipt`, `dsn_secret_and_host`, `verification_proof_validation`) and `run_extended_drt_suite()` (`13 * 256 = 3,328` samples, `0` mismatches).
- `kanban/tests/security/lemmas/test_rls_equivalence_prover.py`:
  - `L199-L201` and `L324-L326`: Minimal 2-assertion legacy update explicitly pre-approved by coordinator (board `#248`): unpinned `SECURITY DEFINER` now escalates from `POSSIBLE` to `LEAK`, and missing-role snapshot test now flags all 5 missing required roles from the 6-role `AUDITED_DB_ROLES` set (`7` total role violations instead of `3`).

## Test & Coverage Summary

- **PG16 Test Suite (`docs/qa/KAN-912/unit-test-results.txt`):** `128 passed in 47.68s` under `-W error` (`EXIT=0`) across `kanban/tests/security/lemmas/`, `database/tests/migrations/test_p6_69_harden_system_settings_and_rls_gucs_migration.py`, `kanban/tests/api/test_fake_env_decoy.py`, `kanban/tests/api/test_admin_system_settings_origins.py`, `kanban/tests/cli/test_ctl_db_audit_rls.py`, `database/tests/test_rls_credential_boundary.py`, `database/tests/test_sec_dbrls_008.py`, `database/tests/test_sec_dbrls_010.py`, and `agent/tests/test_sec_agent_003.py`.
- **Combined Statement + Branch Coverage (`>= 95.0%` required):**
  - `database/rls/catalog_inspector.py`: **`96%`** (`286` stmts / `6` miss, `100` branches / `9` partial -> `371/386 = 96.11%`)
  - `kanban/security/lemmas/drt.py`: **`96%`** (`613` stmts / `22` miss, `92` branches / `3` partial -> `680/705 = 96.45%`)
  - `kanban/security/lemmas/rls_prover.py`: **`96%`** (`967` stmts / `28` miss, `382` branches / `22` partial -> `1,299/1,349 = 96.29%`)
  - **TOTAL:** **`96%`** (`1,866` stmts / `56` miss, `574` branches / `34` partial -> `2,350/2,440 = 96.31%`)
- **Static & Governance Checks (`docs/qa/KAN-912/build-check.txt`):**
  - `uv run kanban-ctl db check-migrations --static-only`: `OK: All 136 migrations valid. Single head: p6_69_harden_system_settings_and_rls_gucs` (`EXIT=0`)
  - `uv run ruff check` & `uv run ruff format --check` across all 7 touched Python files: `EXIT=0`
  - `uv run mypy` across all 7 touched Python files: `Success: no issues found in 7 source files` (`EXIT=0`)
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`EXIT=0`)
  - `uv run python -m scripts.check_no_dashes --all`: `EXIT=0`
  - `python3 scripts/ci/secret_scan_gate.py --full-history`: `EXIT=0`
