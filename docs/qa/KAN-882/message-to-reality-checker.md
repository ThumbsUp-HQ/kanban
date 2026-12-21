# Verification Proof Packet - KAN-882

**Ticket:** KAN-882 (`[KB-PUBLIC-SHARE-PAGINATION-AND-ACTIVE-BOARD]`)
**Branch:** `feat/KAN-882` (stacked cleanly on `feat/KAN-883`)

## Fast-Verify Index (`repo_read_file` Exact Line Ranges)

| File | Modified Line Ranges | Purpose |
| :--- | :--- | :--- |
| `kanban/api/v1/schemas/public_share.py` | `L506-L527` | Added `PublicShareSortKey` literal (`board_rank`, `updated_desc`, `sequence_desc`, `priority`) and extended `PublicShareIssueListResponse` with `total_project`, `state_counts`, `filtered_state_counts`, `has_more`, `next_offset`. |
| `kanban/api/v1/public_shares.py` | `L530-L575` | Added `state_groups`, `state_ids`, `q`, `sort`, and `per_lane_limit` query parameters on `GET /api/v1/public/shares/{token}/issues`. |
| `kanban/services/public_share_service.py` | `L1944-L2214` | Implemented `_parse_public_state_groups` (preserving custom non-terminal `state_group` values under `actionable,<terminal>`), `_parse_public_state_ids`, `_build_public_search_pattern`, `_validate_per_lane_limit`, `GROUP BY state_id` `state_counts` + non-state `filtered_state_counts`, `ROW_NUMBER()` per-lane windowing ordered by `order_clauses` (joining `ProjectPriority` when `sort="priority"`), `next_offset=None` when `per_lane_limit` is set, escaped literal `ILIKE` search on `canonical_key`/`summary`, and 4-mode sorting preserving `SEC-PUBSHR-001` / `SEC-PUBSHR-002`. |
| `kanban/web/src/features/public-share/publicShareApi.ts` | `L351-L374`, `L648-L670` | Added `PublicShareSortKey`, `filtered_state_counts`, and extended `fetchPublicShareIssues` with `stateId`, `stateGroups`, `stateIds`, `q`, `sort`, `perLaneLimit`, `limit`, `offset` (`credentials: 'omit'`). |
| `kanban/web/src/features/public-share/PublicShareShellRoute.tsx` | `L274-L325`, `L450-L510`, `L621-L760`, `L790-L1275`, `L1770-L1795` | Defaulted Board to `board_rank` and List/Table to `updated_desc` (omitting `?sort=` when on view default), defaulted Board/List/Table to `state_groups=actionable`, built unified `States` popover (`tabular-nums`), 250ms debounced `?q=` search with `filtered_state_counts` closed-matches banner & server-authoritative filtering, `Sort` selector, per-column `stateId` `Load 50 more` (`aria-live="polite"`, scroll preserved), and `N closed hidden - Show all` pill. |
| `kanban/web/src/features/public-share/PublicShareShellRoute.css` | `L332-L420`, `L507-L715`, `L1330-L1375` | Bounded vertical board column scrolling (`max-height: calc(100dvh - 196px)`), unified filter toolbar, `States` popover styling, `tabular-nums`, and mobile responsive controls (`>=44px` tap targets). |
| `kanban/tests/api/test_public_share_pagination_and_filters.py` | `L1-L759` | Committed-DB integration + service unit tests covering `actionable` default, custom `Crazy_Ideas` state, `actionable,completed` monotonicity, `total_project`/`state_counts`/`filtered_state_counts`, `per_lane_limit` paging (`next_offset=None`, `sort=priority`), `>250`-issue (`210` `Done` + `55` actionable) unstarved lanes & full offset walking past `200` with `q` at `seq=263`, `ILIKE` escaping, redaction oracle protection, 4 sort modes, and 422 surrogate/bounds enforcement. |
| `kanban/web/src/features/public-share/__tests__/PublicShareShellRoute.test.tsx` | `L1405-L1825` | Vitest tests for Actionable default, `List`/`Table` `updated_desc` sort default, `state_id` per-column & list `Load 50 more`, `filtered_state_counts` closed-matches banner, `States` popover, debounced `?q=`, `?states=` edge cases, and zero `/api/v1/auth/*` or `/ws` calls. |

## Verification Summary

- **Backend Integration, Security & Unit Tests (`docs/qa/KAN-882/unit-test-results.txt`):**
  - `pytest -v -W error kanban/tests/api/test_public_share*.py kanban/tests/api/test_sec_pubshr_*.py kanban/tests/security/test_public_shares_rls_and_scrubbing.py`: **102 passed in 165.71s** (zero warnings).
  - Combined branch coverage: **97% TOTAL** across 2,000 statements and 664 branches (`public_share_service.py`: **98%**, `schemas/public_share.py`: **96%**, `public_shares.py`: **91%**, with 100% of `KAN-882` lines covered).
- **Frontend Unit Tests & V8 Coverage (`docs/qa/KAN-882/unit-test-results.txt`):**
  - `PublicIssueDrawer.test.tsx` (4 tests) + `PublicShareShellRoute.test.tsx` (14 tests) + `ProjectPublicSharePanel.test.tsx` (14 tests): **3 / 3 test files passed, 32 / 32 tests passed**.
  - Combined V8 coverage across `publicShareApi.ts`, `PublicShareShellRoute.tsx`, and `PublicIssueDrawer.tsx`: **99.69% Statements, 95.18% Branches, 100% Functions, 99.67% Lines** (`publicShareApi.ts`: 100% Stmts / 97.56% Branch; `PublicIssueDrawer.tsx`: 100% Stmts / 98.40% Branch; `PublicShareShellRoute.tsx`: 99.58% Stmts / 94.03% Branch).
- **Static Checks, Formatting, Build & Repo Gates (`docs/qa/KAN-882/build-check.txt`):**
  - `uv run ruff check` & `uv run ruff format --check` on all 4 touched backend/test files: exit 0
  - `uv run mypy` on all 4 touched backend/test files: exit 0 (`Success: no issues found in 4 source files`)
  - `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`): exit 0
  - `pnpm --dir kanban/web exec eslint --max-warnings 0 src/features/public-share/`: exit 0
  - `pnpm --dir kanban/web build`: exit 0 (`built in 1.33s`)
  - `uv run python scripts/check_no_dashes.py --all`: exit 0
- **Zero-Mock 870-Issue Playwright Verification (`docs/qa/KAN-882/screenshots/`):**
  - Seeded **870** visible issues (350 actionable across `Backlog` 120, `💡 Crazy_Ideas` 90, `In Progress` 140; 520 closed across `Done` 400, `Cancelled` 120) against live `uvicorn kanban.app:create_app` + PostgreSQL 16 (`kb_qa_882`) serving built `kanban/web/dist`.
  - Verified across `1440x900` & `390x844` (Light & Dark): Actionable default hides `Done`/`Cancelled` lanes and displays `520 closed hidden - Show all`; `Backlog` shows `50 / 120` and advances cleanly to `100 / 120` on `Load 50 more` (`state_id=<col>`) with `scrollTop === 180` preserved and `aria-live="polite"` announcement; `States` popover renders grouped `tabular-nums` counts; `List` defaults to `updated_desc` cleanly without `?sort=`; debounced `q=needle` displays `Matches may exist in closed states (18 hidden)` + `Show all states`; mobile `Show all` (`?states=all`) and List `Showing 200 of 350` -> `250 of 350` render with zero page overflow, zero console/page errors, zero inline `style={{}}` attributes, and zero `/api/v1/auth/*`, `/api/v1/workspaces`, or `/ws` network requests.
