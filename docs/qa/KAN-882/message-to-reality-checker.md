# Verification Proof Packet - KAN-882

**Ticket:** KAN-882 (`[KB-PUBLIC-SHARE-PAGINATION-AND-ACTIVE-BOARD]`)
**Branch:** `feat/KAN-882` (stacked cleanly on `feat/KAN-883`)

## Fast-Verify Index (`repo_read_file` Exact Line Ranges)

| File | Modified Line Ranges | Purpose |
| :--- | :--- | :--- |
| `kanban/api/v1/schemas/public_share.py` | `L506-L526` | Added `PublicShareSortKey` literal (`board_rank`, `updated_desc`, `sequence_desc`, `priority`) and extended `PublicShareIssueListResponse` with `total_project`, `state_counts`, `has_more`, `next_offset`. |
| `kanban/api/v1/public_shares.py` | `L530-L575` | Added `state_groups`, `state_ids`, `q`, `sort`, and `per_lane_limit` query parameters on `GET /api/v1/public/shares/{token}/issues`. |
| `kanban/services/public_share_service.py` | `L1944-L2200` | Implemented `_parse_public_state_groups`, `_parse_public_state_ids`, `_build_public_search_pattern`, `_validate_per_lane_limit`, `GROUP BY state_id` `state_counts`, `ROW_NUMBER()` per-lane windowing, escaped literal `ILIKE` search on `canonical_key`/`summary`, and 4-mode sorting preserving `SEC-PUBSHR-001` / `SEC-PUBSHR-002`. |
| `kanban/web/src/features/public-share/publicShareApi.ts` | `L630-L685` | Extended `fetchPublicShareIssues` with `stateGroups`, `stateIds`, `q`, `sort`, `perLaneLimit`, `limit`, `offset` (`credentials: 'omit'`). |
| `kanban/web/src/features/public-share/PublicShareShellRoute.tsx` | `L300-L515`, `L605-L1275`, `L1765-L1790` | Defaulted Board/List/Table to `state_groups=actionable`, built unified `States` popover (`tabular-nums`), 250ms debounced `?q=` search with closed-matches banner, `Sort` selector, per-column and List/Table `Load 50 more` with scroll preservation and `aria-live="polite"`. |
| `kanban/web/src/features/public-share/PublicShareShellRoute.css` | `L332-L420`, `L507-L715`, `L1330-L1375` | Bounded vertical board column scrolling (`max-height: calc(100dvh - 196px)`), unified filter toolbar, `States` popover styling, `tabular-nums`, and mobile responsive controls (`>=44px` tap targets). |
| `kanban/tests/api/test_public_share_pagination_and_filters.py` | `L1-L593` | Committed-DB integration + service unit tests covering `actionable` default, custom `Crazy_Ideas` state, `total_project`/`state_counts`, `per_lane_limit` paging, `ILIKE` escaping, redaction oracle protection, 4 sort modes, and 422 surrogate/bounds enforcement. |
| `kanban/web/src/features/public-share/__tests__/PublicShareShellRoute.test.tsx` | `L1405-L1805` | Vitest tests for Actionable default, `Load 50 more` column/list pagination, `States` popover, debounced `?q=`, closed-matches banner, `Sort`, `?states=` edge cases, and zero `/api/v1/auth/*` or `/ws` calls. |

## Verification Summary

- **Backend Integration & Unit Tests (`docs/qa/KAN-882/unit-test-results.txt`):**
  - `pytest -W error kanban/tests/api/test_public_shares_api.py kanban/tests/api/test_public_share_pagination_and_filters.py`: **5 passed in 10.11s** (zero warnings).
- **Frontend Unit Tests & V8 Coverage (`docs/qa/KAN-882/unit-test-results.txt`):**
  - `PublicIssueDrawer.test.tsx` (4 tests) + `PublicShareShellRoute.test.tsx` (14 tests): **2 / 2 test files passed, 18 / 18 tests passed**.
  - Combined V8 coverage across `publicShareApi.ts`, `PublicShareShellRoute.tsx`, and `PublicIssueDrawer.tsx`: **98.47% Statements, 95.05% Branches, 96.44% Functions, 98.37% Lines**.
- **Static Checks, Build & Repo Gates (`docs/qa/KAN-882/build-check.txt`):**
  - `uv run ruff check` on all 4 touched backend/test files: exit 0 (`All checks passed!`)
  - `uv run mypy` on all 4 touched backend/test files: exit 0 (`Success: no issues found in 4 source files`)
  - `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`): exit 0
  - `pnpm --dir kanban/web exec eslint --max-warnings 0 src/features/public-share/`: exit 0
  - `pnpm --dir kanban/web build`: exit 0 (`built in 1.53s`)
  - `uv run python scripts/check_no_dashes.py --all`: exit 0
- **Zero-Mock 870-Issue Playwright Verification (`docs/qa/KAN-882/screenshots/`):**
  - Seeded **870** visible issues (350 actionable across `Backlog` 120, `💡 Crazy_Ideas` 90, `In Progress` 140; 520 closed across `Done` 400, `Cancelled` 120) against live `uvicorn kanban.app:create_app` + PostgreSQL 16 (`kb_qa_882`) serving built `kanban/web/dist`.
  - Verified across `1440x900` & `390x844` (Light & Dark): Actionable default hides `Done`/`Cancelled` lanes and displays `520 closed hidden - Show all`; `Backlog` shows `50 / 120` and advances cleanly to `100 / 120` on `Load 50 more` with `scrollTop === 180` preserved and `aria-live="polite"` announcement; `States` popover renders grouped `tabular-nums` counts; debounced `q=needle` displays `Matches may exist in closed states (520 hidden)` + `Show all states`; mobile `Show all` (`?states=all`) and List `Showing 200 of 350` -> `250 of 350` render with zero page overflow, zero console/page errors, zero inline `style={{}}` attributes, and zero `/api/v1/auth/*`, `/api/v1/workspaces`, or `/ws` network requests.
