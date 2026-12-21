# API & Backend Specialist Review - KAN-882

- **Ticket:** `KAN-882` (`[KB-PUBLIC-SHARE-PAGINATION-AND-ACTIVE-BOARD] Fix Public Share 200-Item Oldest-First Cutoff with Actionable-First Lane-Balanced Loading, True Totals & Load More`)
- **Specialist Role:** `backend-architect`
- **Reviewed Commit:** `1dbda413e5b2a7353ca2a1037fc4a68d1b0ce065`

---

## 1. Backend API, Pagination & SQL Query Audit

1. **Truthful Totals & Per-State Counts (`schemas/public_share.py:509-524`, `public_share_service.py:2081-2136, 2200-2213`):**
   - `PublicShareIssueListResponse` maintains `ConfigDict(extra="forbid")` and exposes `items`, `total`, `total_project`, `state_counts`, `filtered_state_counts`, `has_more`, and `next_offset`.
   - `state_counts` pre-seeds all project `WorkflowState.id` keys to `0` and populates exact per-state counts via a single `GROUP BY Issue.state_id` query over visible project issues (`deleted_at IS NULL AND archived_at IS NULL`), with `total_project = sum(state_counts.values())`.
   - `filtered_state_counts` reuses `dict(state_counts)` with zero extra SQL queries when no non-state filter (`q`, `cycle_id`, `module_id`) is active, and runs a bounded `GROUP BY Issue.state_id` over `non_state_filters` when active so Board lanes retain truthful `{loaded} / {total}` truncation counts and `Load 50 more` pagination during search.
   - `total` executes `SELECT count(issues.id)` over all active filters prior to `per_lane_limit`, `limit`, and `offset` (eliminating the prior `total=len(items)` bug).

2. **Lane-Balanced `per_lane_limit` Window Function (`public_shares.py:545-548`, `public_share_service.py:2031-2048, 2177-2204`):**
   - `per_lane_limit` is strictly bounded to `1..100` (`PUBLIC_SHARE_PER_LANE_MAX_LIMIT = 100`, rejecting booleans and out-of-range integers with HTTP `422` + `PUBLIC_SHARE_HEADERS`).
   - Window subquery computes `ROW_NUMBER() OVER (PARTITION BY issues.state_id ORDER BY <order_clauses>)` (joining `ProjectPriority` inside `ranked_base` when `sort == "priority"`) and filters `lane_rn <= per_lane_limit` under the outer `PUBLIC_SHARE_LIST_MAX_LIMIT = 500` ceiling so large `Done` or `Backlog` columns never starve `In Progress`, `Todo`, or custom non-terminal lanes.
   - When `per_lane_limit is not None`, `has_more = (offset + len(items)) < total` and `next_offset = None` so callers never follow a misleading global offset across partitioned lanes; when `per_lane_limit is None`, `next_offset = (offset + len(items)) if has_more else None`.

3. **State Groups, State IDs & Sort Modes (`public_share_service.py:1945-2004, 2156-2175`):**
   - `_parse_public_state_groups` validates tokens against `{"actionable", "backlog", "unstarted", "started", "completed", "cancelled"}` and handles `"actionable"` monotonically (`excluded = _TERMINAL_STATE_GROUPS - token_set`), preserving custom non-terminal `state_group` values both for `state_groups=actionable` and mixed combinations such as `state_groups=actionable,completed`.
   - `_parse_public_state_ids` deduplicates UUIDs and rejects `> 25` entries (`PUBLIC_SHARE_MAX_STATE_IDS_FILTER = 25`) or malformed UUIDs with `422 INVALID_PARAMETER` and `PUBLIC_SHARE_HEADERS`.
   - `sort` supports `board_rank` (`board_rank ASC, sequence_id ASC`), `updated_desc` (`objects.updated_at DESC, sequence_id DESC`), `sequence_desc` (`sequence_id DESC`), and `priority` (`project_priorities.sort_order ASC, sequence_id ASC`).

---

## 2. Security Invariants (`SEC-PUBSHR-001` & `SEC-PUBSHR-002`)

1. **Hostile Search Input & Redaction Oracle Prevention (`public_share_service.py:2007-2028, 2115-2121`):**
   - Raw `len(q) <= 128` (`PUBLIC_SHARE_SEARCH_MAX_LEN`) is checked prior to `.strip()` (rejecting `129`-character whitespace padding with `422`).
   - `reject_lone_surrogates(q)` blocks lone UTF-16 surrogates (`0xD800..0xDFFF`) with `422 INVALID_UTF8_SURROGATE` and `PUBLIC_SHARE_HEADERS`.
   - ASCII control bytes are stripped and SQL `ILIKE` wildcards (`%`, `_`, `\`) are escaped via `escape_ilike_literal` with `escape="\\"`.
   - Search matches **only** `ObjectRecord.canonical_key` and `Issue.summary` - never `description_markdown`, comments, or assignee names - preventing boolean search oracle leaks when `show_descriptions=False`, `show_comments=False`, or `show_assignees=False`.
2. **DoS, RLS, Soft-Delete/Archive & Cache Header Containment:**
   - `PUBLIC_SHARE_READ_IP` and `PUBLIC_SHARE_READ_TOKEN` rate limiters, `timing_floor(floor_ms=25.0)`, `open_public_share_session` (`FORCE RLS`, `read_only=True`), `limit <= 500`, `offset <= 50_000`, `deleted_at IS NULL AND archived_at IS NULL`, `PUBLIC_SHARE_HEADERS` (`Cache-Control: no-store, max-age=0`, `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex, nofollow, noarchive`), and `_hydrate_public_issues` `show_*` scrubbing remain strictly intact.

---

## 3. Frontend API Consumption & Test Coverage Verification

- **Actionable Default & View-Aware Default Sort (`PublicShareShellRoute.tsx`):** `Board`, `List`, and `Table` default to `state_groups=actionable`; `Board` requests `per_lane_limit=50&limit=500` (`board_rank`), while `List` and `Table` default `sortKey` to `'updated_desc'` (`limit=200`). Per-column Board pagination sends `state_id=<col>&offset=<loaded>&limit=50`, uses `filteredStateCounts` during search, deduplicates items by `key`, restores scroll positions, and keeps `credentials: 'omit'` (`0` `/api/v1/auth/*` or `/ws` calls).
- **Backend Unit & Security Suite (`docs/qa/KAN-882/unit-test-results.txt`):** `102 passed` (including `265`-issue scale fixture + `SCAL-263` search beyond `offset=200`); branch coverage `kanban/services/public_share_service.py` **`98%`**, `kanban/api/v1/schemas/public_share.py` **`96%`**, `TOTAL` **`97%`** (`>=95%` gate met).
- **Frontend Unit Suite (`docs/qa/KAN-882/unit-test-results.txt`):** `32 passed` (`99.69%` Stmts, `95.18%` Branch, `100%` Funcs; `publicShareApi.ts` `100%` Stmts / `97.56%` Branch).
- **Build & Dash Hygiene (`docs/qa/KAN-882/build-check.txt`):** Ruff, Mypy, `tsc -b --noEmit`, Vite build, and `scripts.check_no_dashes` all exit `0`.

---

Verdict: APPROVED
