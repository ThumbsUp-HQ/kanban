# KAN-966 Verification Proof Packet (Round 4 Remediation)

Ticket: `KAN-966` (`[SEC-RTIME-001] Scrub Public Share Fields, History, Attachment Links, and Cross-Tenant Analytics Cache`)
Branch: `fix/kan966-r4` (base `main` `458811a16`)
Environment Safety: All tests ran strictly against an isolated local `pgvector/pgvector:pg16` PostgreSQL 16 test container (`COMPOSE_PROJECT_NAME=kan966r4`, `KB_TEST_DB_PREFIX=kanban_test_kan966r4`, `KB_TEST_PGSOCKET_DIR=/tmp/kb-pgsock-kan966r4`) as non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` enabled. Zero destructive probes or mutations were executed against `k.hackedyour.info` or `192.168.1.101`. Isolated PG16 container and socket directory were torn down cleanly after execution.

## Case-Level Test Mapping (Call `repo_read_file` Directly on Each Test File)

Reality Checker: please call `repo_read_file` directly on the test files below to verify each assertion line-by-line:

| Security / Functional Case | Test Target (`path::test_function_name`) | Line Ref | File Line Count |
| :--- | :--- | :--- | :--- |
| **Markdown reference definitions** (`![ref-img][r2]` / `[r2]: </api/v1/./attachments/...>`) stripped | `kanban/tests/services/test_public_share_sanitization.py::test_strip_inline_attachments_comprehensive_uri02_vectors` | `:434-498` (`:445`) | 949 lines |
| **Dot-segment attachment URLs** (`/api/v1/./attachments/...`, `/api/v1/foo/.././attachments/...`, `srcset`, CSS `url()`, protocol-relative `//`) stripped | `kanban/tests/services/test_public_share_sanitization.py::test_strip_inline_attachments_comprehensive_uri02_vectors` | `:441-460` (`:441-442,448,452,455,460`) | 949 lines |
| **Baseline URI-02 attachment link stripping** across inline links and Markdown forms | `kanban/tests/security/test_public_shares_rls_and_scrubbing.py::test_strip_inline_attachments_removes_all_uri_forms` | `:165-184` | 738 lines |
| **`avatar_url` unconditionally absent** in sanitized dicts, DTOs, and strict allowlist rejection (`PublicShareHistoryItem` + CF dict validator) | `kanban/tests/services/test_public_share_sanitization.py::test_cf_dict_strict_allowlist_and_key_value_scrubbing`, `::test_history_sanitizer_scrubs_strings_and_dto_rejects_unlisted_keys`, `kanban/tests/api/test_sec_pubshr_006.py::test_sec_pubshr_006_unit_safe_user_and_option_shapes` | `:149-258` (`:195-228`), `:333-339`, `:382-393` | 949 / 1357 lines |
| **Aggregate UTF-8 custom field byte cap** (`MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES`, multibyte + DB-seeded 5x16 KiB) | `kanban/tests/services/test_public_share_sanitization.py::test_custom_field_utf8_byte_caps_multibyte_and_aggregate`, `::test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation` | `:352-433` (`:389,418`), `:891` | 949 lines |
| **Cross-tenant analytics cache isolation** (`(workspace_id, project_id, share_id, policy_hash, query_params)` + anti-eviction + invalidation) | `kanban/tests/services/test_public_share_sanitization.py::test_analytics_cache_policy_hash_and_tenant_anti_eviction`, `::test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation` | `:501-603` (`:511,516,567`), `:915-949` | 949 lines |
| **Saved-view `visibility IN ('project')`, same-project restriction** (excludes `Private View A`, `Workspace View A`, `Cross Project View B`, and cross-project filter UUIDs) | `kanban/tests/services/test_public_share_sanitization.py::test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation` | `:703-795` (`:736-791`), `:895-913` (`:898-900`) | 949 lines |
| **Non-superuser `kanban_app` FORCE RLS isolation** across public shares and custom field values | `kanban/tests/security/test_public_shares_rls_and_scrubbing.py::test_force_rls_isolation_and_security_definer_resolver`, `kanban/tests/api/test_sec_pubshr_006.py::test_sec_pubshr_006_malformed_db_payload_no_500_and_rls_concurrency` | `:185-463` (`:342-352`), `:1093-1357` (`:1099,1322`) | 738 / 1357 lines |

## Round 4 Remediation Summary

1. **Full `make check` (`7/7` static gates, `EXIT=0`) saved verbatim to `docs/qa/KAN-966/build-check.txt`:**
   - `ruff check .` -> `All checks passed!` (`STEP_EXIT=0`).
   - `ruff format --check .` -> `5100 files already formatted` (`STEP_EXIT=0`).
   - `mypy` -> `Success: no issues found in 1963 source files` (`STEP_EXIT=0`).
   - `lint-imports` -> `Contracts: 2 kept, 0 broken.` (`STEP_EXIT=0`).
   - `check_no_dashes --all` -> `STEP_EXIT=0`.
   - `check_docs_taxonomy` -> `STEP_EXIT=0`.
   - `check-migrations --static-only` -> `OK: All 139 migrations valid. Single head: p6_72_customizable_rework_breaker_bounds` (`STEP_EXIT=0`).
   - Overall: `EXIT=0`.
2. **Isolated PG16 `FORCE RLS` `-W error` pytest + branch coverage (`EXIT=0`) saved verbatim to `docs/qa/KAN-966/unit-test-results.txt`:**
   - Command: `COVERAGE_CORE=ctrace uv run --no-sync coverage run --branch --include=... -m pytest -W error -q ... && uv run --no-sync coverage report -m` (note: `coverage run --branch` avoids the `pytest-cov` + `numpy` double-load `ImportError` during collection while collecting full branch coverage).
   - Result: `119 passed in 331.90s (0:05:31)`, `0` failures, `0` warnings, `EXIT=0`.
   - Per-module branch coverage:
     - `kanban/api/v1/schemas/public_share.py` (touched by KAN-966): **`96%`** (500 stmts, 15 miss, 88 branch, 10 brpart)
     - `kanban/services/public_share_service.py` (touched by KAN-966): **`96%`** (1557 stmts, 45 miss, 672 branch, 49 brpart)
     - `kanban/api/v1/public_shares.py` (untouched by KAN-966): `91%` (289 stmts, 18 miss, 46 branch, 4 brpart)
     - **`TOTAL`:** **`95%`** (2346 stmts, 78 miss, 806 branch, 63 brpart)
3. **Source-level security controls verified:**
   - `database/migrations/sql/p1_10_views.up.sql:139-140,157`: `CHECK (visibility IN ('private', 'project', 'workspace'))` and `CHECK (visibility <> 'project' OR project_id IS NOT NULL)`.
   - `kanban/services/public_share_service.py:3280`: `_ALLOWED_PUBLIC_VIEW_VISIBILITIES = ("project",)` (strict positive allowlist excluding `'private'` and `'workspace'`).
   - `kanban/services/public_share_service.py:3459-3489`: `list_public_views` enforces `View.workspace_id`, `View.project_id`, `ObjectRecord.project_id`, `View.visibility.in_(_ALLOWED_PUBLIC_VIEW_VISIBILITIES)`, `ObjectRecord.deleted_at IS NULL`, `ObjectRecord.archived_at IS NULL`.
   - `kanban/api/v1/public_shares.py:768-786`: `GET /api/v1/public/shares/{token}/views` delegates directly to `svc.list_public_views`.
   - `kanban/api/v1/schemas/public_share.py:394-419,507-524,663-683`: strict positive allowlist `ALLOWED_PUBLIC_CF_DICT_KEYS` and `model_config = ConfigDict(extra="forbid")` on all 39 `BaseModel` subclasses.
   - `kanban/services/public_share_service.py:82-83,925-926,1018,3605-3621,3725-3737`: shared allowlist imports and tenant/policy analytics cache keying `(workspace_id, project_id, share_id, policy_hash, query_params)`.

## Verification Proof Artifacts

- `docs/qa/KAN-966/build-check.txt`: verbatim `make check` (`7/7` gates, `mypy`: `1963` source files clean, `EXIT=0`).
- `docs/qa/KAN-966/unit-test-results.txt`: verbatim `119 passed in 331.90s`, `-W error`, branch coverage `schemas/public_share.py` **96%**, `public_share_service.py` **96%**, `TOTAL` **95%**, `EXIT=0`.
- `docs/qa/KAN-966/git-diff.patch`: r2+r3 remediation diff (`5577784b5^1..HEAD`) across touched `kanban/` files.
- `docs/qa/KAN-966/changed-files-manifest.txt`: SHA-256 manifest computed last and verified via `sha256sum -c` (`0 FAILED`), including all KAN-966 test files.
- `docs/qa/KAN-966/api-specialist-review.md`: preserved for fresh replacement by `Wave Security Engineer` against merged HEAD.
- `docs/qa/KAN-966/ui-specialist-review.md`: `N/A - Non-UI Ticket`.
