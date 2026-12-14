## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_55_global_workload_jti_issuer_uniqueness.down.sql` | `L1-L52` | Migration |
| `database/migrations/sql/p6_55_global_workload_jti_issuer_uniqueness.up.sql` | `L1-L136` | Migration |
| `database/migrations/versions/p6_55_global_workload_jti_issuer_uniqueness.py` | `L1-L28` | Migration |
| `database/models/workload_identity.py` | `L140-L146, L159-L168` | Primary Source |
| `database/tests/migrations/test_p6_55_global_workload_jti_issuer_uniqueness_migration.py` | `L1-L63` | Test |
| `kanban/auth/oidc/workload.py` | `L245-L255` | Primary Source |
| `kanban/oauth/jwt.py` | `L7-L13, L22-L28, L107-L176, L200-L227, L255-L260` | Primary Source |
| `kanban/security/mcp_keys.py` | `L842-L871, L888-L919` | Primary Source |
| `kanban/tests/achievements/test_token_attribution.py` | `L50-L56` | Test |
| `kanban/tests/api/test_sec_auth_002.py` | `L83-L89` | Test |
| `kanban/tests/api/test_sec_auth_004.py` | `L80-L87` | Test |
| `kanban/tests/api/test_sec_auth_010.py` | `L87-L94` | Test |
| `kanban/tests/api/test_sec_auth_012.py` | `L90-L97` | Test |
| `kanban/tests/api/test_sec_auth_013.py` | `L89-L96` | Test |
| `kanban/tests/api/test_sec_auth_018.py` | `L1-L984` | Test |
| `kanban/tests/oauth/test_oauth_flow.py` | `L69-L76, L2340-L2349, L2476-L2482, L2496-L2502, L2514-L2520` | Test |

---
# KAN-778 (SEC-AUTH-018) Verification Packet for Reality Checker

## Scope & Hardening Summary
- **CWE-294 / SEC-AUTH-018**: Closed two authentication bypass vectors:
  1. **Cross-Policy Workload JTI Replay (`database/migrations/versions/p6_55_global_workload_jti_issuer_uniqueness.py`, `database/migrations/sql/p6_55_global_workload_jti_issuer_uniqueness.up.sql`, `database/models/workload_identity.py`, `kanban/auth/oidc/workload.py`)**:
     - Added `issuer TEXT NOT NULL` (normalized via `rtrim(issuer, '/')`, backfilled from `workload_identity_policies`, length-checked `1..500`, populated/normalized via `BEFORE INSERT OR UPDATE` trigger `workload_jti_replays_populate_issuer_bi_trg`) and `UNIQUE (issuer, jti)` constraint (`uq_workload_jti_replays_issuer_jti`) to `public.workload_jti_replays`.
     - Updated `SECURITY DEFINER` `record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ)` (preserving the 4-argument RPC signature) to resolve normalized `rtrim(wp.issuer, '/')` from `workload_identity_policies` and enforce atomic server-wide `(issuer, jti)` deduplication (`ON CONFLICT DO NOTHING`) across all policies and workspaces, including under `kanban_app` `FORCE ROW LEVEL SECURITY`.
     - Updated the ORM `pg_insert(WorkloadJtiReplay)` non-PG fallback in `validate_workload_jwt` (`kanban/auth/oidc/workload.py`) to include `issuer=configured_iss` and `.on_conflict_do_nothing()`.
  2. **Mandatory Issuer & Canonical Audience Verification in JWT Introspection (`kanban/security/mcp_keys.py`, `kanban/oauth/jwt.py`)**:
     - Updated `introspect_subject_token` (`kanban/security/mcp_keys.py`) so `eff_issuer` is always resolved (`expected_issuer` -> `KB_PUBLIC_ORIGIN` / `KANBAN_PUBLIC_ORIGIN` / `KB_PUBLIC_BASE_URL` / `KANBAN_PUBLIC_BASE_URL` / `PUBLIC_BASE_URL` -> `resolve_public_base_url()`), and always calls `verify_access_token(..., expected_issuer=eff_issuer, require_issuer=True, require_audience=True)`.
     - Added `_is_canonical_mcp_rel_path`, `_is_canonical_audience`, and `expected_audiences` support to `verify_access_token` / `_validate_issuer_and_audience` (`kanban/oauth/jwt.py`) so `require_audience=True` with `expected_issuer` rejects foreign origins, query/fragment/userinfo smuggling, path prefixes like `/evil/mcp/agent`, and unrelated paths while accepting `{issuer}`, `{issuer}/api`, and canonical `/mcp/...` resource targets.
     - Enforced same-origin checks unconditionally and workload/surface consistency even when `surface=None` (e.g. REST bearer introspection via `SessionCookieResolver`).
- **Coordinator-Approved Test Updates (#219)**:
  - Set `KB_PUBLIC_ORIGIN` (and `KB_DEPLOYMENT_MODE=standalone` for `http://test` tests) in `kanban/tests/api/test_sec_auth_002.py`, `kanban/tests/api/test_sec_auth_004.py`, `kanban/tests/api/test_sec_auth_010.py`, `kanban/tests/api/test_sec_auth_012.py`, `kanban/tests/api/test_sec_auth_013.py`, `kanban/tests/achievements/test_token_attribution.py`, and `kanban/tests/oauth/test_oauth_flow.py`.

## Verification Evidence
- `docs/qa/KAN-778/unit-test-results.txt`: 125/125 tests passed (`-W error`, zero warnings), achieving `>=95%` coverage on all 3 target modules (`kanban/auth/oidc/workload.py`, `kanban/oauth/jwt.py`, `kanban/security/mcp_keys.py`), plus `test_p1_17_models.py`, `test_p1_14_rls_catalog.py`, `test_p6_55_global_workload_jti_issuer_uniqueness_migration.py`, `test_storage_and_url_contracts.py`, and existing MCP/OAuth/auth tests.
- `docs/qa/KAN-778/build-check.txt`: `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, and `kanban-ctl db check-migrations --static-only` all exited `0`.
- `docs/qa/KAN-778/git-diff.patch` & `docs/qa/KAN-778/changed-files-manifest.txt`: Exact commit diff and `sha256sum -c` verified.
