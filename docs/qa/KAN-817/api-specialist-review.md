# API Specialist Review - KAN-817

- **Ticket:** `KAN-817` - `[SEC-PUBSHR-004][HIGH] Analytics-Only Public Shares Disclose Individual Issue Keys and Titles`
- **Commit:** Merged on `main` (`9dea14da`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

This change closes `SEC-PUBSHR-004` (`CWE-200`) in `kanban/services/public_share_service.py` while preserving identical wire DTO shapes and aggregate flow telemetry. When an active public share enables `"analytics"` without any effective issue-bearing view (`ISSUE_BEARING_VIEW_KEYS & set(bundle.effective_views)` is empty), per-issue `issue_key` and `title` fields are redacted with deterministic identifier-free ordering and isolated from issue-bearing cache entries.

## Technical Audit

### 1. Per-Issue Identifier Redaction & Cache Mode Isolation
- **File:** `kanban/services/public_share_service.py` (`_REDACTED_ANALYTICS_TITLE`, `_build_public_analytics_items`, `get_public_analytics`)
- **Verified Implementation:**
  - `get_public_analytics` computes `issue_views_enabled = bool(ISSUE_BEARING_VIEW_KEYS & set(bundle.effective_views))` and includes `issue_views_enabled` in the `_PUBLIC_ANALYTICS_CACHE` key, preventing cross-mode cache poisoning when an admin downgrades a share via `PATCH /public-shares/{id}` or toggles project feature overrides.
  - `_build_public_analytics_items` filters points and active WIP items against `active_keys` (non-deleted, non-archived). When `not issue_views_enabled`:
    - Sorts points and WIP items deterministically using only non-identifying telemetry tuples (`(completed_at, cycle_time_days, lead_time_days)` and `(state_name, age_in_current_state_hours, total_wip_hours, state_entered_at, first_started_at)`).
    - Emits anonymized placeholders (`"Completed #1"`, `"WIP #1"`, `title="Redacted"`) while preserving aggregate totals, percentiles, CFD series, and Monte Carlo throughput forecasts.
  - When an issue-bearing view is enabled alongside `"analytics"`, real non-archived issue keys and titles continue to be returned unchanged.
  - Also removes the 2 redundant `cast(...)` calls in `_sanitize_public_view_filters` and `_sanitize_public_view_display_props` (`L2125`, `L2189`), restoring zero-error `mypy` cleanliness.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-817/unit-test-results.txt`, `TESTS_EXIT=0`):**
  - `test_sec_pubshr_004.py` + public shares regression suites: **21 passed in 20.43s**.
- **Code Coverage (`docs/qa/KAN-817/unit-test-results.txt`):**
  - `kanban/services/public_share_service.py`: `776` stmts (`21` miss), `296` branches (`27` partial) -> **96%**.
  - `kanban/tests/api/test_sec_pubshr_004.py`: `159` stmts (`0` miss), `14` branches (`2` partial) -> **99%**.
  - Combined total: `935` stmts, `310` branches -> **96%**.
- **Static & Quality Gates (`docs/qa/KAN-817/build-check.txt`, `STATIC_GATES_EXIT=0`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3800 files already formatted`
  - `mypy`: `Success: no issues found in 1590 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1401 files, 5694 dependencies`)
  - `check_no_dashes --all`: passed.

## Final Verdict

**APPROVED** - `SEC-PUBSHR-004` (`KAN-817`) is cleanly closed on `main` (`9dea14da`) with identifier-free redaction, cross-mode cache isolation, `96%-99%` coverage, and clean static gates.
