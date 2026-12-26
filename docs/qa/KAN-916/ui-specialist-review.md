# UI / UX Compatibility Specialist Review - KAN-916 (`[KB-PERF-STICKIES-01]`)

- **Ticket:** `KAN-916` (`[KB-PERF-STICKIES-01] Batch stickies listing hydration & cap project limit <= 500`)
- **Worktree / Commit:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-perf-stickies-a30200cb` (`d405eee2`)
- **Screenshots:** `N/A - API/Perf Ticket` (zero UI/CSS/TSX changes)
- **Reviewer Role:** `ux-architect` (Gemini Helium High, read-only sandbox)

## Verification Summary
1. **API-to-UI Backward Compatibility - PASS:** Optional `limit: Annotated[int, Query(ge=1, le=500)] = 200` on `GET /api/v1/projects/{project_ref}/stickies`; `fetchProjectStickies` omits `limit` and accepts `StickyItem[]` or `{ items }`; workspace `/api/v1/stickies` retains `limit=50` (`1..100`) and `next_cursor`; `response_model=list[StickyResponse]`, `sort_rank COLLATE "C" ASC, id ASC`, and `PromotedDocSummary(restricted=True)` all preserved.
2. **Zero UI/CSS/TSX Modifications - PASS:** Only `kanban/api/v1/stickies.py`, `kanban/services/stickies.py`, and `kanban/tests/api/test_stickies.py` changed.
3. **Non-Blocking Follow-Up Notes:** Projects with `> 200` stickies silently cap at 200 with no pagination metadata or truncation banner; SQL `LIMIT` runs before `Capability.VIEW` Python filtering; remember to check/regenerate `kanban/web/openapi.json` & `src/api/schema.gen.ts` if CI `check:api` diffs the new `limit` query param.

**Verdict: `APPROVED`**
