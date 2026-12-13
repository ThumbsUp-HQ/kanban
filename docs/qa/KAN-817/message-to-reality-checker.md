## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/services/public_share_service.py` | `L2123-L2129, L2186-L2192, L2303-L2368, L2380-L2395, L2435-L2446` | Primary Source |
| `kanban/tests/api/test_sec_pubshr_004.py` | `L1-L459` | Test |

---

# Forensic Verification Orientation: KAN-817 (`SEC-PUBSHR-004`)

## Summary of Hardening
`SEC-PUBSHR-004` (`CWE-200`, High) prevented unauthenticated disclosure of individual confidential `issue_key` and `title` values on analytics-only public shares (or any share where no issue-bearing view is enabled in `bundle.effective_views`).

## Requirements Mapping
1. **Effective Issue-Bearing View Guard (`kanban/services/public_share_service.py`)**:
   - In `get_public_analytics`, computes `issue_views_enabled = bool(ISSUE_BEARING_VIEW_KEYS & set(bundle.effective_views))` right after `_require_view_enabled(bundle, "analytics")` and `_validate_public_analytics_params(...)`.
   - Delegates serialization to `_build_public_analytics_items(...)`, which preserves archived/deleted issue exclusion (`active_keys`) first so counts (`total_completed_in_window`, `total_active_wip`), percentiles, CFD, and Monte Carlo stay exact.
   - When `issue_views_enabled` is `False`, deterministically sorts `filtered_points` and `filtered_wip` by telemetry values only (eliminating sequence/creation order correlation) and replaces `issue_key` with unique `"Completed #1..#N"` / `"WIP #1..#N"` and `title` with `"Redacted"`. This preserves wire DTO compatibility (`PublicShareCycleLeadPoint`, `PublicShareAgingWipIssue`) and React chart rendering (`CycleTimeScatterChart`, `AgingWipChart`) without exposing any issue identifiers.
   - Adds `issue_views_enabled` to `_PUBLIC_ANALYTICS_CACHE` `cache_key` so downgrading a share via `PATCH /public-shares/{id}` or disabling issue-bearing project feature toggles never serves cached unredacted issue keys/titles within the 30s TTL.
2. **Inherited Mypy Hygiene Fix (`kanban/services/public_share_service.py`)**:
   - Removed 2 redundant `cast(...)` calls flagged by `mypy` (`[redundant-cast]`) from `KAN-816` in `_sanitize_public_view_filters` and `_sanitize_public_view_display_props` so `uv run mypy` exits `0` across all 1590 source files.
3. **Mandatory 4-Case Security Test Suite (`kanban/tests/api/test_sec_pubshr_004.py`)**:
   - Case 1 & 2 (`test_case_1_and_2_analytics_only_redacts_issue_identifiers`): Proves issue-bearing+analytics preserves real non-archived keys/titles while analytics-only and non-issue (`analytics`+`project_docs`+`project_stickies`) shares block `/issues` (404) and redact all keys/titles across `cycle_lead_time.points` and `aging_wip.active_issues` while preserving metrics and counts.
   - Case 3 (`test_case_3_cache_mode_isolation_and_feature_override`): Proves cache key isolation across both admin `PATCH /public-shares/{id}` narrowing/widening and project `feature_overrides_json` (`{"board": false}`).
   - Case 4 (`test_case_4_analytics_boundaries_empty_project_and_disabled`): Proves `trials=5001` (422), empty-project analytics-only response (200), and disabled `analytics` feature override (404).

## Verification Results
- **Test Execution (`docs/qa/KAN-817/unit-test-results.txt`)**: `21 passed in 20.43s` (`0` warnings, `TESTS_EXIT=0`) across `test_sec_pubshr_004.py`, `test_sec_pubshr_003.py`, `test_sec_pubshr_002.py`, `test_sec_pubshr_001.py`, `test_public_shares_api.py`, and `test_public_shares_rls_and_scrubbing.py`. Branch+statement coverage: `kanban/services/public_share_service.py` **96%**, `kanban/tests/api/test_sec_pubshr_004.py` **99%**, combined **96%**.
- **Static Gates (`docs/qa/KAN-817/build-check.txt`)**: `ruff check .`, `ruff format --check .` (3800 files), `mypy` (1590 files, 0 errors), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exited `0` (`STATIC_GATES_EXIT=0`).
- **Visual Screenshots**: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
