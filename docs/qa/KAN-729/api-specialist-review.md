# API Specialist Review - KAN-729

- **Ticket:** `KAN-729` - `[SEC-PUBSHR-001][CRITICAL] Unauthenticated CPU, Memory, and Database DoS Amplification on Analytics, List, and Attachment Endpoints`
- **Commit:** `a295319f` (merged on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `a295319f` comprehensively closes `SEC-PUBSHR-001` (`CWE-400`) across the public project share API, service layer, and database schema without breaking any anonymous `/share/:token` wire contracts. Heavy Monte Carlo `/analytics` calls are now capped at `<= 5000` trials, protected by fail-closed per-IP and per-token rate limiters plus a bounded 30s LRU response cache; all 7 previously unbounded public list endpoints now enforce explicit SQL `LIMIT`/`OFFSET` pagination and SQL `GROUP BY` aggregations; and all 5 unindexed `ILIKE '%%'` attachment scans are replaced by an indexed `attachment_references` table maintained by PostgreSQL triggers under `FORCE ROW LEVEL SECURITY`.

## Technical Audit

### 1. Analytics Amplification Controls, Rate Limiting & Caching
- **Files:** `kanban/api/v1/public_shares.py`, `kanban/services/public_share_service.py`
- **Verified Implementation:**
  - **Dual IP + Token Rate Limits:** Adds fail-closed `PUBLIC_SHARE_READ_TOKEN` (`300/60s`) alongside `PUBLIC_SHARE_READ_IP` (`120/60s`) on all public share routes, and stricter fail-closed `PUBLIC_SHARE_ANALYTICS_IP` (`15/60s`) + `PUBLIC_SHARE_ANALYTICS_TOKEN` (`30/60s`) specifically on `GET /analytics`. Token keys use SHA-256 digests (`_token_rl_parts`) so raw share tokens are never stored in rate-limit backends, and `_run_rate_limiters` preserves `PUBLIC_SHARE_HEADERS` on `429`/`503`.
  - **Trial & Parameter Caps:** Caps `trials` to `[10, 5000]` (default `2000`) at both FastAPI `Query` validation and `_validate_public_analytics_params` (`422 INVALID_PARAMETER` with `PUBLIC_SHARE_HEADERS`).
  - **Bounded Short-Lived Cache:** `_PUBLIC_ANALYTICS_CACHE` (`OrderedDict`, max `256` entries, `30.0s` TTL) keyed by `(workspace_id, project_id, share_id, window_days, horizon_days, target_items, trials, seed)` returns `model_copy(deep=True)` to avoid cross-request mutation.
  - **Scoped Active-Key Lookup:** `get_public_analytics` restricts `ObjectRecord.canonical_key.in_(candidate_keys)` rather than loading every issue key in the project.

### 2. Bounded Pagination & SQL `GROUP BY` Aggregation on Public List Endpoints
- **Files:** `kanban/api/v1/public_shares.py`, `kanban/services/public_share_service.py`
- **Verified Implementation:**
  - Enforces explicit `limit` and `offset` (`offset <= 50_000`) at both router `Query` parameters and `_validate_list_pagination` across `/issues`, `/comments`, `/history`, `/cycles`, `/modules`, `/docs` (default `50`, max `100`, nested pages capped at `PUBLIC_SHARE_DOC_PAGES_MAX_PER_REQUEST = 500`), `/stickies`, and `/views` (default `200`, max `500`), with deterministic `id ASC` tie-breakers.
  - `list_public_cycles` and `list_public_modules` replace Python-side iteration with SQL `GROUP BY` and `func.count(...).filter(WorkflowState.state_group == "completed")`.
  - `list_public_issue_history` scopes cycle name lookups strictly to `Cycle.id.in_(needed_cids)` referenced in the paginated activity rows.

### 3. Indexed Attachment Reference Tracking & Schema/ORM Parity
- **Files:** `database/migrations/sql/p6_42_attachment_references.{up,down}.sql`, `database/migrations/versions/p6_42_attachment_references.py`, `database/models/attachments.py`, `database/models/__init__.py`, `kanban/services/public_share_service.py`
- **Verified Implementation:**
  - Migration `p6_42_attachment_references` (linearly chained after `p6_42_harden_outbox_rls_and_replay`) creates `attachment_references` with composite PK `(attachment_id, source_type, source_id)`, `source_type` `CHECK` constraint, partial composite index `attachment_references_project_att_idx (project_id, attachment_id, source_type) WHERE project_id IS NOT NULL`, `FORCE ROW LEVEL SECURITY` with workspace-scoped policies, and explicit `GRANT`s to `kanban_app` and `app_rls_reader`.
  - `extract_attachment_reference_ids(TEXT)` matches `URI-02` `attachment://(att_)?<uuid>` and `/api/v1/(public/shares/.../)?attachments/<uuid>` links; 5 `AIUD` triggers (`issues`, `issue_comments`, `docs`, `pages`, `stickies`) maintain real-time sync (including `issue_comments.deleted_at` cleanup and `docs.project_id` propagation to `pages`), paired with backfill SQL and clean `.down.sql` teardown.
  - `AttachmentReference` ORM model in `database/models/attachments.py` matches DDL columns, constraints, and indexes 1:1.
  - `_is_attachment_actively_referenced` replaces all 5 unindexed `ILIKE '%%'` scans with a single indexed query on `AttachmentReference` (`.limit(500)`) followed by PK-indexed liveness checks (`_has_live_attachment_source`) confirming `deleted_at IS NULL`.

## Verification Proof Audit

- **Unit, Migration & Regression Suites (`docs/qa/KAN-729/unit-test-results.txt`):**
  - `test_sec_pubshr_001.py`, `test_public_shares.py`, and database RLS/ORM/migration parity tests (including `test_p6_42_attachment_references_migration.py`): **25 passed in 16.96s**.
- **Code Coverage (`docs/qa/KAN-729/unit-test-results.txt`):**
  - `database/models/attachments.py`: `31` stmts -> **100%**.
  - `kanban/api/v1/public_shares.py`: `229` stmts (`7` miss), `22` branches (`3` partial) -> **96%**.
  - `kanban/services/public_share_service.py`: `706` stmts (`20` miss), `268` branches (`26` partial) -> **95%**.
  - `kanban/tests/api/test_sec_pubshr_001.py`: `278` stmts (`1` miss), `36` branches (`1` partial) -> **99%**.
  - Combined total: `1244` stmts, `326` branches -> **96%**.
- **Static & Migration Gates (`docs/qa/KAN-729/build-check.txt`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3792 files already formatted`
  - `mypy`: `Success: no issues found in 1585 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1396 files, 5676 dependencies`)
  - `check_no_dashes`: passed.
  - `check-migrations`: `OK: All 107 migrations valid. Single head: p6_42_attachment_references`.

## Final Verdict

**APPROVED** - Commit `a295319f` cleanly closes `SEC-PUBSHR-001` (`KAN-729`) across analytics bounds/caching, dual rate limiting, bounded pagination, SQL `GROUP BY` counts, and indexed attachment reference tracking with full migration/ORM parity, `95%-100%` coverage, and clean static gates.
