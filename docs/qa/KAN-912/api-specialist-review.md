# API & Security Specialist Review - KAN-912

- **Ticket:** `KAN-912` (`[KB-LEMMA-RLS-02] SQL-Boolean AST rls_prover, p6_69 RLS/Settings Hardening & Live DRT Oracles`)
- **Status:** `Pending Round 2 backend-architect and security-engineer specialist review`
- **Scope Summary:**
  - `kanban/security/lemmas/rls_prover.py`: Strict SQL-boolean recursive-descent AST parser (`OR` -> `AND` -> `NOT` -> parens/atoms), `attachments` capability-gated `5`/`3` `VIEW`-bit symmetry, 6-role privilege audit, `app_rls_reader` write-privilege leak detection, grandparent partition walking, `relkind` materialized view checks, secret-returning `SECURITY DEFINER` RPC checks, and expanded `SAVEPOINT` equivalence probes.
  - `database/rls/catalog_inspector.py`: Added `AUDITED_DB_ROLES` (6 roles), `kanban_relay_privileges`, `execute_roles`, fail-closed PostgreSQL boolean `security_invoker` reloption parser, and secret return-column / `prosrc` guard extraction.
  - `database/migrations/sql/p6_69_harden_system_settings_and_rls_gucs.{up,down}.sql` & version script: Restricted `fake_env_decoy_salt` in `kb_auth.system_settings_get()`, required `AAL2` in `kb_auth.system_settings_upsert()`, and hardened `public.app_has_object_capability()` with `EXCEPTION` GUC cast guards and fail-closed empty/invalid token-scope handling.
  - `kanban/security/lemmas/drt.py`: Live `importlib` oracle wiring for `mcp.scoping`, `ScriptDepthGuardMiddleware`, `kanban.custom_fields.approvals`, `attenuation.py`, `witness.py`, `receipts.py`, `database/dsn.py`, and `kanban/issues/proof.py`, plus coupled 2-coordinate delta-shrinking (`shrink_drt_vector`).
