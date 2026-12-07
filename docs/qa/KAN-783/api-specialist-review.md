# API Specialist Review - KAN-783

- **Ticket:** `KAN-783` - `[SEC-PUBSHR-002][HIGH] Archived Projects and Archived Entities Disclosed Across Public Share Endpoints`
- **Commit:** Merged on `main` (`9dea14da`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

This change closes `SEC-PUBSHR-002` (`CWE-200`) consistently across PostgreSQL token resolution (`p6_43_public_share_archived_filter`) and every public share query in `kanban/services/public_share_service.py`. Archived projects and archived entities (issues, parents, cycles, modules, docs, pages, pages under archived docs, stickies, saved views, analytics points, and attachments) are uniformly hidden/rejected fail-closed with zero wire contract regressions for active projects.

## Technical Audit

### 1. Forward Migration for `kb_auth.resolve_public_share_token`
- **Files:** `database/migrations/sql/p6_43_public_share_archived_filter.{up,down}.sql`, `database/migrations/versions/p6_43_public_share_archived_filter.py`, `database/tests/migrations/test_p6_43_public_share_archived_filter_migration.py`
- **Verified Implementation:**
  - Linearly chained after `p6_42_attachment_references`, updates `kb_auth.resolve_public_share_token(BYTEA)` (`SECURITY DEFINER`, `OWNER TO kb_auth_owner`, `EXECUTE` granted only to `kanban_app`) to enforce `AND o.archived_at IS NULL` alongside `s.revoked_at IS NULL AND o.deleted_at IS NULL`.
  - Clean reversible `.down.sql` and passing upgrade/downgrade/upgrade migration lifecycle test.

### 2. Universal `ObjectRecord.archived_at.is_(None)` Enforcement
- **File:** `kanban/services/public_share_service.py`
- **Verified Implementation:**
  - Adds `ObjectRecord.archived_at.is_(None)` across all 13 public share query surfaces:
    - `open_public_share_session` (project bootstrap),
    - `_hydrate_public_issues` (parent issues, cycles, modules),
    - `_resolve_public_issue_or_404` (closing single-issue, `/comments`, and `/history` sequential key enumeration),
    - `_load_history_cycle_names`,
    - `list_public_cycles` (cycles + `GROUP BY` issue counts),
    - `list_public_modules` (modules + `GROUP BY` issue counts),
    - `list_public_docs` (docs and nested pages),
    - `list_public_stickies`,
    - `list_public_views`,
    - `get_public_analytics` (`active_keys` filter),
    - `_has_live_attachment_source` (issues, issue comments, docs, pages with `aliased(ObjectRecord)` parent `doc_obj` archived/deleted check, stickies) and `_is_attachment_actively_referenced`.

## Verification Proof Audit

- **Targeted, Migration & Regression Suites (`docs/qa/KAN-783/unit-test-results.txt`):**
  - `test_sec_pubshr_002.py`, `test_public_shares.py`, and database RLS/ORM/migration parity tests: **27 passed in 21.25s**.
- **Code Coverage (`docs/qa/KAN-783/unit-test-results.txt`):**
  - `kanban/services/public_share_service.py`: `708` stmts (`20` miss), `268` branches (`26` partial) -> **95%**.
  - `kanban/tests/api/test_sec_pubshr_002.py`: `205` stmts (`1` miss), `16` branches (`1` partial) -> **99%**.
  - Combined total: `913` stmts, `284` branches -> **96%**.
- **Static & Migration Gates (`docs/qa/KAN-783/build-check.txt`):**
  - `ruff check`, `ruff format --check` (`3796` files), `mypy` (`1588` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes`, `check-migrations` (`OK: All 108 migrations valid. Single head: p6_43_public_share_archived_filter`).

## Final Verdict

**APPROVED** - `SEC-PUBSHR-002` (`KAN-783`) is thoroughly closed across DB token resolution and all public share service queries with `95%-99%` coverage and clean static/migration gates.
