# KAN-966 Verification Proof Packet (Round 2 Remediation)

Ticket: `KAN-966` (`[SEC-RTIME-001] Scrub Public Share Fields, History, Attachment Links, and Cross-Tenant Analytics Cache`)
Branch: `fix/kan966-r2` (based on `3d2dfb6f0`)
Environment Safety: All tests ran strictly against an isolated local PostgreSQL test database (`KB_TEST_DB_PREFIX=kanban_test_kan966r2`, `KB_TEST_PGSOCKET_DIR=/tmp/kb-pgsock-kan966r2`) as non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` enabled. Zero destructive probes or mutations were executed against `k.hackedyour.info` or `192.168.1.101`.

## Round 2 Remediation Summary

1. **Replaced one-element denylist with strict positive allowlist (`kanban/api/v1/schemas/public_share.py`, `kanban/services/public_share_service.py`):**
   - Removed `_FORBIDDEN_PUBLIC_CF_DICT_KEYS = frozenset({"avatar_url"})` completely.
   - Defined canonical `PUBLIC_USER_CF_DICT_KEYS`, `PUBLIC_DISPLAY_CF_DICT_KEYS`, and `ALLOWED_PUBLIC_CF_DICT_KEYS` at `kanban/api/v1/schemas/public_share.py:394-419`.
   - Updated `_validate_public_cf_dict` (`kanban/api/v1/schemas/public_share.py:507-524`) to reject any key not in `ALLOWED_PUBLIC_CF_DICT_KEYS` (`"Custom field dict key '...' is not allowlisted on public shares"`).
   - Updated `kanban/services/public_share_service.py:82-83,925-926` to import and alias `PUBLIC_USER_CF_DICT_KEYS` and `PUBLIC_DISPLAY_CF_DICT_KEYS` as a single source of truth shared between schema and service.
   - Verified all 39 `BaseModel` subclasses in `kanban/api/v1/schemas/public_share.py` (including `PublicShareHistoryItem` at `L663`) declare `model_config = ConfigDict(extra="forbid")` (`classes: 39`, `extra=forbid: 39`). Added an automated reflection assertion in `test_cf_dict_strict_allowlist_and_key_value_scrubbing` to prevent regression.
2. **Verified `_PUBLIC_ANALYTICS_CACHE` tenant and policy keying (`kanban/services/public_share_service.py`):**
   - Confirmed `_build_public_analytics_policy_hash` (`L3605-L3621`) hashes canonical JSON of `metadata_policy`, sorted `effective_views`, and `issue_views_enabled` with SHA-256.
   - Confirmed `get_public_analytics` (`L3725-L3737`) keys `_PUBLIC_ANALYTICS_CACHE` by `(workspace_id, project_id, share_id, policy_hash, query_params)`.
   - Confirmed `invalidate_public_analytics_cache` is called on update, rotate, revoke, and revoke-all.
   - Expanded `test_analytics_cache_policy_hash_and_tenant_anti_eviction` to prove distinct cache-key isolation when `policy_hash` differs for the exact same `(workspace_id, project_id, share_id, query_params)`.
3. **Updated stale fixture in `kanban/tests/api/test_sec_pubshr_006.py`:**
   - Replaced unlisted keys (`count`, `active`, `note`) in the positive fixture with allowlisted keys (`value`, `label`, `status`, `text`, `color_token`) while keeping int/bool/None primitive coverage.
   - Added `{"count": 3, "active": True, "note": None}` to `invalid_values` to verify the new strict schema allowlist rejects non-allowlisted keys.
4. **OpenAPI sync note:**
   - Wire schemas (field names, types, constraints) in `kanban/api/v1/schemas/public_share.py` are unchanged; only runtime validation tightened from a denylist to a strict allowlist. `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` remain in sync.

## Exact File:Line Map

- `kanban/api/v1/schemas/public_share.py:394-419`: `PUBLIC_USER_CF_DICT_KEYS`, `PUBLIC_DISPLAY_CF_DICT_KEYS`, `ALLOWED_PUBLIC_CF_DICT_KEYS`
- `kanban/api/v1/schemas/public_share.py:507-524`: `_validate_public_cf_dict` strict allowlist enforcement
- `kanban/api/v1/schemas/public_share.py:663-683`: `PublicShareHistoryItem` (`extra="forbid"`) and `_validate_summary_fields`
- `kanban/services/public_share_service.py:82-83,925-926`: shared allowlist import and aliases
- `kanban/services/public_share_service.py:1018`: `_sanitize_cf_dict` using shared allowlists
- `kanban/services/public_share_service.py:3605-3621`: `_build_public_analytics_policy_hash`
- `kanban/services/public_share_service.py:3725-3737`: `get_public_analytics` cache key `(workspace_id, project_id, share_id, policy_hash, query_params)`
- `kanban/tests/services/test_public_share_sanitization.py`: expanded allowlist rejection, DTO `extra="forbid"` reflection check, and analytics cache policy-hash isolation tests
- `kanban/tests/api/test_sec_pubshr_006.py:939,975`: updated positive fixture to allowlisted keys and added negative assertion for unlisted keys

## Verification Proof Artifacts

- `docs/qa/KAN-966/unit-test-results.txt`: verbatim stdout/stderr of 119-test FORCE RLS pytest + coverage run (`119 passed in 68.10s`, `-W error`, `EXIT_CODE=0`). Coverage: `kanban/api/v1/schemas/public_share.py` 96%, `kanban/services/public_share_service.py` 96%, untouched `kanban/api/v1/public_shares.py` 91%, `TOTAL` 95%.
- `docs/qa/KAN-966/build-check.txt`: verbatim `ruff check .` (all passed), `ruff format --check .` (5088 files already formatted), targeted `mypy` on all 3 touched Python files (0 issues), `lint-imports` (2 kept, 0 broken), and `scripts.check_no_dashes --all` (`EXIT_CODE=0`). Note: repo-wide `mypy` reported 5 pre-existing errors exclusively in unrelated `docs/tickets/publish_to_board.py` (untouched by KAN-966).
- `docs/qa/KAN-966/git-diff.patch`: commit-scoped diff against `3d2dfb6f0` excluding `docs/qa/`.
- `docs/qa/KAN-966/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
- `docs/qa/KAN-966/ui-specialist-review.md`: `N/A - Non-UI Ticket`.
