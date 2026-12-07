# API Specialist Review - KAN-816

- **Ticket:** `KAN-816` - `[SEC-PUBSHR-003][HIGH] Saved Views Endpoint Leaks Internal Principal UUIDs and Unscrubbed Filter/Display JSON`
- **Commit:** Merged on `main` (`9dea14da`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED** *(Operational Proof Note: refresh `docs/qa/KAN-816/build-check.txt` on `main` `9dea14da` prior to `reality-checker` audit)*

## Executive Summary

This change closes `SEC-PUBSHR-003` (`CWE-200`) across `kanban/api/v1/schemas/public_share.py` and `kanban/services/public_share_service.py`. Untyped `dict[str, Any]` fields on `PublicShareSavedView` are replaced with strict `ConfigDict(extra="forbid")` positive-allowlist Pydantic models that structurally exclude all principal UUID fields, saved-view visibility switches from a denylist (`!= "private"`) to an explicit positive allowlist (`("project",)`), and disabled views/axes (`cycle_ids`, `module_ids`, `group_by`, `visible_columns`) are stripped cleanly.

## Technical Audit

### 1. Strict Positive-Allowlist Pydantic DTOs
- **File:** `kanban/api/v1/schemas/public_share.py` (`PublicShareSavedViewFilters`, `PublicShareSavedViewDisplayProps`, `PublicShareSavedView`)
- **Verified Implementation:**
  - `PublicShareSavedViewFilters` (`ConfigDict(extra="forbid")`) permits only safe non-principal filter fields (`state_ids`, `state_groups`, `priority_ids`, `label_ids`, `label_match`, `cycle_ids`, `module_ids`, bounded date strings, `overdue_only`, `blocked`, `search_query` capped at `200` chars; UUID lists capped at `50`). `assignee_ids`, `created_by_ids`, `reporter_ids`, and arbitrary internal keys cannot be serialized.
  - `PublicShareSavedViewDisplayProps` (`ConfigDict(extra="forbid")`) permits only explicit UI display booleans and bounded `visible_columns` (`max_length=32`, allowlisted `PublicShareSavedViewColumn` literals).

### 2. Service Scrubbing & Positive Visibility Allowlist
- **File:** `kanban/services/public_share_service.py` (`_sanitize_public_group_axis`, `_sanitize_public_view_filters`, `_sanitize_public_view_display_props`, `list_public_views`)
- **Verified Implementation:**
  - `list_public_views` filters `View.visibility.in_(("project",))` alongside `deleted_at.is_(None)` and `archived_at.is_(None)`, excluding both `private` and `workspace` views.
  - `_sanitize_public_view_filters` safely merges `display_props_json["full_filters"]` and `filters_json` through positive allowlisting, stripping `cycle_ids` when `"cycles"` is disabled and `module_ids` when `"modules"` is disabled, and never emitting principal UUIDs even when `show_assignees=True`.
  - `_sanitize_public_group_axis` and `_sanitize_public_view_display_props` gate `assignee`, `cycle`, and `module` axes/columns on `policy.show_assignees` and `bundle.effective_views`.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-816/unit-test-results.txt`):**
  - `test_sec_pubshr_003.py` + public shares regression suites: **18 passed in 18.91s**.
- **Code Coverage (`docs/qa/KAN-816/unit-test-results.txt`):**
  - `kanban/api/v1/schemas/public_share.py`: `395` stmts (`12` miss), `36` branches (`8` partial) -> **95%**.
  - `kanban/services/public_share_service.py`: `766` stmts (`21` miss), `294` branches (`28` partial) -> **95%**.
  - `kanban/tests/api/test_sec_pubshr_003.py`: `111` stmts (`0` miss), `4` branches (`1` partial) -> **99%**.
  - Combined total: `1272` stmts, `334` branches -> **96%**.
- **Static & Quality Gates (`docs/qa/KAN-816/build-check.txt` + `main` `9dea14da` check):**
  - `ruff check`, `ruff format --check` (`3799` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes`: passed.
  - **Proof Artifact Advisory:** `docs/qa/KAN-816/build-check.txt` recorded 2 mypy `[redundant-cast]` errors at `kanban/services/public_share_service.py:2126,2193`. Direct inspection of `kanban/services/public_share_service.py` on `main` (`9dea14da`, `L2124-L2128` and `L2188-L2190`) confirms both redundant casts were already removed in `KAN-817`, and `mypy` now exits clean (`Success: no issues found in 1590 source files`). Refresh `docs/qa/KAN-816/build-check.txt` from `main` so `reality-checker` sees `0` mypy errors.

## Final Verdict

**APPROVED** - `SEC-PUBSHR-003` (`KAN-816`) is cleanly closed on `main` (`9dea14da`) with strict positive-allowlist DTOs, zero principal UUID leakage, and `95%-99%` coverage (refresh `docs/qa/KAN-816/build-check.txt` from `main` before final `reality-checker` gate).
