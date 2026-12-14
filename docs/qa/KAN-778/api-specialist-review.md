# API Specialist Gate Review - KAN-778 (`SEC-AUTH-018`)

- **Ticket:** `KAN-778` (`[SEC-AUTH-018][MEDIUM] Workspace-Scoped Workload JTI Replay Table Allowing Cross-Workspace / Cross-Policy Token Replay and Missing iss/aud Enforcement on introspect_subject_token`, `CWE-294`)
- **Specialist Reviewer:** `backend-architect` (API & Database Security Architecture Gate)
- **Merged Commit Audited:** `96e2abae9db276cce0b1200ca7b60ed0faa28a50` (`main` HEAD `e2f0660e8027ac87528077d3446d6bb3a4795f50`)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

Forensic audit of commit `96e2abae9db276cce0b1200ca7b60ed0faa28a50` (`main` HEAD `e2f0660e8027ac87528077d3446d6bb3a4795f50`) confirms that `SEC-AUTH-018` (`CWE-294`) is remediated fail-closed across both PostgreSQL persistence and JWT introspection layers with 100% wire contract backwards compatibility:

1. **Server-Wide Global `(issuer, jti)` Replay Uniqueness Under `FORCE RLS`:** Migration `p6_55_global_workload_jti_issuer_uniqueness` adds normalized `issuer TEXT NOT NULL` (`rtrim(issuer, '/')`) and server-wide `uq_workload_jti_replays_issuer_jti UNIQUE (issuer, jti)` to `public.workload_jti_replays`, backed by `SECURITY DEFINER` trigger `workload_jti_replays_populate_issuer_bi_trg` and updated `SECURITY DEFINER` RPC `record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ)`. External OIDC JWTs redeemed once against any Workload Identity policy fail closed with HTTP `401 WORKLOAD_TOKEN_REPLAYED` on any subsequent replay against another policy in the same workspace (including trailing-slash issuer variants) or in a different tenant workspace under `kanban_app` `FORCE ROW LEVEL SECURITY`.
2. **Mandatory `iss` and Canonical `aud` Enforcement in `introspect_subject_token`:** `kanban/security/mcp_keys.py` deterministically resolves `eff_issuer` and invokes `verify_access_token(..., expected_issuer=eff_issuer, require_issuer=True, require_audience=True)` across all MCP (`surface="agent"|"docs"|"admin"`) and REST (`surface=None` via `SessionCookieResolver`) call paths, rejecting foreign issuers, non-canonical audiences, cross-surface `aud` vs `surface` claim mismatches, foreign `expected_surface_url` origin overrides, and non-exact workload token audiences.
3. **ORM Parity, Branch Coverage, and Static Gate Verification:** `WorkloadJtiReplay` in `database/models/workload_identity.py` matches the migrated catalog (`test_orm_schema_parity` and bidirectional migration lifecycle `test_p6_55_global_workload_jti_issuer_uniqueness_migration_lifecycle` pass), all **125** automated tests pass (`0` failures), branch+statement coverage achieves **97%** on `workload.py`, **100%** on `jwt.py`, and **97%** on `mcp_keys.py` (**98%** combined), and all 6 repository-wide static and migration gates pass (`EXIT=0`).

---

## 2. Artifacts Audited Directly from Disk

- `database/migrations/sql/p6_55_global_workload_jti_issuer_uniqueness.up.sql` (lines 1-136)
- `database/migrations/sql/p6_55_global_workload_jti_issuer_uniqueness.down.sql` (lines 1-52)
- `database/migrations/versions/p6_55_global_workload_jti_issuer_uniqueness.py` (lines 1-28)
- `database/models/workload_identity.py` (lines 1-184)
- `kanban/auth/oidc/workload.py` (lines 1-261)
- `kanban/oauth/jwt.py` (lines 1-260)
- `kanban/security/mcp_keys.py` (lines 1-1494)
- `kanban/auth/sessions/resolver.py` (lines 1-283)
- `kanban/tests/api/test_sec_auth_018.py` (lines 1-984)
- `database/tests/migrations/test_p6_55_global_workload_jti_issuer_uniqueness_migration.py` (lines 1-63)
- `docs/qa/KAN-778/git-diff.patch` (lines 1-1665)
- `docs/qa/KAN-778/unit-test-results.txt` (lines 1-145)
- `docs/qa/KAN-778/build-check.txt` (lines 1-39)
- `docs/qa/KAN-778/contract-sample.json` (lines 1-52)

---

## 3. Forensic Security & Architecture Verification

### 3.1 Global `(issuer, jti)` Workload Replay Uniqueness & `FORCE RLS` Hardening

- **Schema Upgrade & Pre-Existing Data Hygiene (`database/migrations/sql/p6_55_global_workload_jti_issuer_uniqueness.up.sql:10-57`):**
  - Adds `issuer TEXT` (`lines 10-11`), backfills `rtrim(wp.issuer, '/')` from `public.workload_identity_policies` (`lines 14-18`), and deterministically prunes any historical cross-policy `(issuer, jti)` collisions keeping the earliest `created_at, id` row (`lines 21-28`) before setting `ALTER COLUMN issuer SET NOT NULL` (`lines 31-32`).
  - Enforces bounded non-empty issuer check `chk_workload_jti_replays_issuer_len CHECK (char_length(btrim(issuer)) BETWEEN 1 AND 500)` (`lines 42-45`) and server-wide constraint `uq_workload_jti_replays_issuer_jti UNIQUE (issuer, jti)` (`lines 53-56`) alongside the existing `(policy_id, jti)` constraint.
- **Direct-Write Normalization Trigger (`p6_55_global_workload_jti_issuer_uniqueness.up.sql:60-91`):**
  - `workload_jti_replays_populate_issuer_bi()` (`SECURITY DEFINER`, `SET search_path = pg_catalog, public`, owned by `kanban_migrator`, `REVOKE ALL ... FROM PUBLIC, app_rls_reader, kanban_relay` at `lines 60-85`) populates `NEW.issuer := rtrim(wp.issuer, '/')` from `public.workload_identity_policies` on `BEFORE INSERT OR UPDATE` (`lines 88-91`), ensuring direct SQL or ORM inserts cannot bypass trailing-slash normalization.
- **`SECURITY DEFINER` Atomic Replay RPC (`p6_55_global_workload_jti_issuer_uniqueness.up.sql:95-136`):**
  - `record_workload_jti_replay(p_workspace_id UUID, p_policy_id UUID, p_jti TEXT, p_expires_at TIMESTAMPTZ)` preserves the exact 4-argument signature (`lines 95-101`), runs as `kanban_migrator` (`SECURITY DEFINER`, `SET search_path = pg_catalog, public`, `REVOKE ALL ... FROM PUBLIC, app_rls_reader, kanban_relay`, `GRANT EXECUTE ... TO kanban_app, kanban_migrator` at `lines 103-104, 134-136`), rejects null/blank inputs (`lines 110-112`), verifies `wp.id = p_policy_id AND wp.workspace_id = p_workspace_id AND wp.is_enabled = TRUE` while extracting `rtrim(wp.issuer, '/')` (`lines 114-123`), and executes `INSERT INTO public.workload_jti_replays (workspace_id, policy_id, issuer, jti, expires_at) VALUES (...) ON CONFLICT DO NOTHING RETURNING id INTO v_id` (`lines 125-128`).
  - Because PostgreSQL unique indexes enforce uniqueness across the entire physical heap irrespective of tenant RLS visibility and the RPC runs under `kanban_migrator`, `ON CONFLICT DO NOTHING` returns `NULL` whenever `(issuer, jti)` was already recorded in another policy or workspace, without leaking cross-tenant metadata to `kanban_app`.
- **Reversible Downgrade & ORM Parity (`p6_55_global_workload_jti_issuer_uniqueness.down.sql:1-52`, `database/models/workload_identity.py:137-184`, `kanban/auth/oidc/workload.py:229-260`):**
  - `.down.sql` (`lines 5-51`) cleanly restores the prior 4-column `record_workload_jti_replay` definition, drops the trigger and trigger function, drops `uq_workload_jti_replays_issuer_jti` and `chk_workload_jti_replays_issuer_len`, and drops column `issuer`.
  - `WorkloadJtiReplay` (`database/models/workload_identity.py:141-165`) declares both `UniqueConstraint("policy_id", "jti", name="uq_workload_jti_replays_policy_jti")` and `UniqueConstraint("issuer", "jti", name="uq_workload_jti_replays_issuer_jti")` plus `issuer: Mapped[str] = mapped_column(String(500), nullable=False)`.
  - `validate_workload_jwt` (`kanban/auth/oidc/workload.py:230-259`) invokes `SELECT record_workload_jti_replay(:ws_id, :policy_id, :jti, :expires_at)` on live `AsyncSession` instances (`lines 230-241`), passes `issuer=configured_iss` on the unit-test mock insert fallback (`lines 243-255`), and raises `OAuth2Error(ERR_TOKEN_REPLAYED, ..., 401)` (`WORKLOAD_TOKEN_REPLAYED`) whenever `res_replay is None` (`lines 256-259`).

### 3.2 Strict `require_issuer=True` & Canonical `aud` Enforcement on JWT Verification and Introspection

- **Canonical Audience & Issuer Verifier (`kanban/oauth/jwt.py:110-260`):**
  - `_is_canonical_mcp_rel_path` (`lines 110-125`) permits strictly `/mcp`, `/mcp/{agent|docs|admin}`, `/mcp[/{agent|docs|admin}]/w/{ws_slug}`, and `/mcp[/{agent|docs|admin}]/w/{ws_slug}/p/{project_key}`, rejecting unknown surfaces and extra path segments.
  - `_is_canonical_audience` (`lines 127-162`) enforces case-insensitive `scheme` and `netloc` equality against `expected_issuer`, forbids userinfo (`username`/`password`), `query`, and `fragment` components (`lines 136-147`), handles subpath-mounted issuers (`iss_base_path` stripping at `lines 149-160`), and restricts relative paths to `""`, `"/api"`, or `_is_canonical_mcp_rel_path(rel_path)` (`line 161`).
  - `_validate_issuer_and_audience` (`lines 164-214`) fails closed with `OAuthTokenError(..., code="invalid_token")` when `require_issuer=True` and `expected_issuer` is missing/blank or `claims["iss"].strip().rstrip("/") != clean_expected_iss` (`lines 174-187`), and fails closed with `OAuthTokenError(..., code="SURFACE_KEY_MISMATCH")` when `require_audience=True` and `aud` is missing/blank or fails `expected_surface_url`, `expected_audiences`, or `_is_canonical_audience(aud, expected_issuer)` (`lines 188-214`).
- **Fail-Closed `introspect_subject_token` (`kanban/security/mcp_keys.py:840-911`):**
  - Deterministically resolves `eff_issuer` from explicit `expected_issuer` -> public origin environment variables (`KB_PUBLIC_ORIGIN`, `KANBAN_PUBLIC_ORIGIN`, `KB_PUBLIC_BASE_URL`, `KANBAN_PUBLIC_BASE_URL`, `PUBLIC_BASE_URL`) -> `resolve_public_base_url()` (`lines 847-862`), guaranteeing a non-null expected issuer even when `SessionCookieResolver._resolve_subject_token` (`kanban/auth/sessions/resolver.py:217`) calls `introspect_subject_token(session, raw_bearer, surface=None)`.
  - Calls `verify_access_token(token, expected_surface_url=expected_surface_url, expected_issuer=eff_issuer, require_issuer=True, require_audience=True)` (`lines 864-870`).
  - Enforces surface consistency on both MCP and REST paths:
    - Explicit MCP surface (`surface is not None`): requires `token_surface == surface and aud_surface == surface` (`lines 888-889`).
    - REST bearer path (`surface is None`): requires `token_surface == aud_surface` whenever `aud_surface is not None` (`lines 891-892`), preventing tokens with conflicting `surface="agent"` and `aud=".../mcp/docs"` claims from authenticating REST requests.
  - Defense-in-depth origin check (`lines 894-903`) verifies `token_aud` shares `scheme` and `netloc` with `clean_eff_iss` even if a caller supplied a foreign `expected_surface_url`.
  - Workload JWT containment (`lines 904-910`) restricts `token_kind == "workload"` to `target_wl_surface in ("agent", "docs")` and requires exact `token_aud == f"{clean_eff_iss}/mcp/{target_wl_surface}"` (blocking workspace-suffixed or `/api` workload audiences even when `surface=None`).

---

## 4. Wire Contract Stability & Non-Regression Assessment

Inspection of `docs/qa/KAN-778/contract-sample.json` (`lines 1-52`) and test suites (`test_sec_auth_018.py`, `test_oauth_flow.py`, `test_workload_oidc_exchange.py`, `test_workload_jwt_auth.py`) confirms 100% wire contract backwards compatibility:

- **RFC 8693 Workload Token Exchange (`POST /oauth/token`):** Valid first-time exchange returns HTTP `200` with `{access_token, issued_token_type, token_type: "Bearer", expires_in, scope}` (zero `refresh_token`); same-policy, same-workspace cross-policy, and cross-workspace replays all return the existing HTTP `401` JSON error contract `{"error": "WORKLOAD_TOKEN_REPLAYED", "error_description": "Workload token JTI '<jti>' has already been exchanged"}`.
- **OAuth 2.1 & Workload JWT Introspection (MCP + REST):** Standard minted OAuth 2.1 access tokens (`{origin}`, `{origin}/api`, `{origin}/mcp`, `{origin}/mcp/{agent|docs|admin}`, `{origin}/mcp[/surface]/w/{ws}`, `{origin}/mcp[/surface]/w/{ws}/p/{proj}`) and exchanged workload JWTs (`{origin}/mcp/{agent|docs}`) continue to introspect as `active=True` across `surface="agent"|"docs"|"admin"` and `surface=None` (`GET /api/v1/workspaces` -> HTTP `200`). Forged/foreign `iss` returns `active=False` (REST `401`) and non-canonical `aud` returns `active=False, reason="SURFACE_KEY_MISMATCH"` (REST `401`).

---

## 5. Automated Test, Coverage & Static Gate Evidence

- **Test Execution (`docs/qa/KAN-778/unit-test-results.txt:1-145`):**
  - **125 passed in 80.46s** (`0` failures, `0` errors), including:
    - `test_sec_auth_018_happy_path_non_regression` (`kanban/tests/api/test_sec_auth_018.py:220-365`)
    - `test_sec_auth_018_cross_policy_workload_jti_replay_same_and_cross_workspace` (`test_sec_auth_018.py:374-522`)
    - `test_sec_auth_018_rejects_mismatched_issuer_and_noncanonical_audience_surface_none` (`test_sec_auth_018.py:526-659`)
    - `test_sec_auth_018_verify_access_token_canonical_and_subpath_edges` (`test_sec_auth_018.py:663-802`)
    - `test_sec_auth_018_environment_mode_parity_standalone_vs_production` (`test_sec_auth_018.py:811-857`)
    - `test_sec_auth_018_concurrent_cross_policy_replay_and_rls_isolation` (`test_sec_auth_018.py:866-984`, verifying `asyncio.gather` cross-workspace race `[200, 401]` and `SET LOCAL ROLE kanban_app` `FORCE RLS` global JTI isolation)
    - `test_p6_55_global_workload_jti_issuer_uniqueness_migration_lifecycle` (`database/tests/migrations/test_p6_55_global_workload_jti_issuer_uniqueness_migration.py:13-63`)
    - `test_06_rls_catalog_gate` and `test_orm_schema_parity` (`unit-test-results.txt:28-29`)
- **Branch + Statement Coverage (`docs/qa/KAN-778/unit-test-results.txt:138-144`, `>=95%` mandate):**
  - `kanban/auth/oidc/workload.py`: **97%** (`145` stmts, `3` miss, `52` branches, `3` partial)
  - `kanban/oauth/jwt.py`: **100%** (`140` stmts, `0` miss, `56` branches, `0` partial)
  - `kanban/security/mcp_keys.py`: **97%** (`641` stmts, `4` miss, `378` branches, `24` partial)
  - **Combined Total:** **98%** (`926` stmts, `7` miss, `486` branches, `27` partial)
- **Repository-Wide Static & Migration Checks (`docs/qa/KAN-778/build-check.txt:1-39`):**
  - `ruff check .` -> `All checks passed! EXIT=0`
  - `ruff format --check .` -> `4355 files already formatted EXIT=0`
  - `mypy` -> `Success: no issues found in 1769 source files EXIT=0`
  - `lint-imports` -> `Analyzed 1562 files, 6861 dependencies. Contracts: 2 kept, 0 broken. EXIT=0`
  - `check_no_dashes --all` -> `EXIT=0`
  - `kanban-ctl db check-migrations --static-only` -> `OK: All 122 migrations valid. Single head: p6_55_global_workload_jti_issuer_uniqueness EXIT=0`

---

## 6. Gate Decision

**APPROVED** - Commit `96e2abae9db276cce0b1200ca7b60ed0faa28a50` (`main` HEAD `e2f0660e8027ac87528077d3446d6bb3a4795f50`) satisfies all security, database migration, `FORCE RLS`, wire-contract, static analysis, and `>=95%` branch+statement coverage requirements for `KAN-778` (`SEC-AUTH-018`).
