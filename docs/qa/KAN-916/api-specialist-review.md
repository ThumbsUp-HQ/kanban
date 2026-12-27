Status: APPROVED

# API Specialist Review (Refreshed Round 2): KAN-916

- **Reviewer:** Backend Architect (read-only specialist audit)
- **Ticket:** **KAN-916** (`[KB-PERF-STICKIES-01] Batch stickies listing hydration & cap project limit <= 500`)
- **Worktree / Commits:** `swarm-b-kan916-e373514e` (QA head `852a70ae6a61af91e52a50747a96f456f28c3f67`; recorded code SHA `210acf05b3affe77b3301f380f72e17a21e7adc0`)
- **Scope:** Verification of all RC R1 fixes across `kanban/api/v1/stickies.py`, `kanban/services/stickies.py`, `kanban/tests/api/test_stickies.py`, `kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`, and refreshed `docs/qa/KAN-916/` artifacts.

## Verification Matrix

| Check | Status | Verification & Exact `file:line` Citations |
| :--- | :--- | :--- |
| **OpenAPI & TS Client Schema Parity** | PASS | `kanban/api/v1/stickies.py:41` declares `limit: Annotated[int, Query(ge=1, le=500)] = 200` on `GET /api/v1/projects/{project_ref}/stickies`. `kanban/web/openapi.json:51594-51605` declares query param `limit` (`type: "integer"`, `default: 200`, `minimum: 1`, `maximum: 500`). `kanban/web/src/api/schema.gen.ts:33572` declares `limit?: number;`. `docs/qa/KAN-916/build-check.txt:36-43` confirms `pnpm --dir kanban/web check:api` exited `0` with zero schema drift. |
| **Split-Brain OBO Promoted-`Doc` Test** | PASS | `test_list_stickies_security_parity_and_limit_bounds` (`kanban/tests/api/test_stickies.py`, `git-diff.patch:669-885`) creates `s_prom_split_obo` where human (`member`) is ALLOWED and delegated agent (`agent_id`) is DENIED on `split_obo_doc_id`. Asserts human sees `restricted=False` with exact `id` and `title` on project and workspace lists, while OBO agent sees the exact `restricted=True` placeholder (`id=None, canonical_key=None, title=None, root_page_id=None, root_page_canonical_key=None`) on project list, single GET, and workspace list. |
| **`limit` Boundary Enforcement** | PASS | `unit-test-results.txt:150-154` confirms `limit=500 -> 200 OK`, `limit=501 -> 422 Unprocessable Entity`, `limit=0 -> 422 Unprocessable Entity`, and `limit=1 -> 200 OK`. Service-layer bounds checks (`INVALID_LIMIT`, `422`) are also tested for both `list_project_stickies(limit=501)` and `list_workspace_stickies(limit=101)`. |
| **O(1) Constant SQL Statement Counts** | PASS | `unit-test-results.txt:119` records exact `STICKIES_SQL_COUNTS project_N2=16 project_N10=16 workspace_N2=13 workspace_N10=13 proj_era_eval_N10=1 ws_era_eval_N10=0`. Project listing executes 1 project-level `require_capability` ERA check; per-sticky ERA evaluation count is `0` across both endpoints. |
| **Deterministic `ORDER BY` & ERA Safety** | PASS | `list_project_stickies` (`kanban/services/stickies.py:772`) orders by `Sticky.sort_rank.collate("C").asc(), Sticky.id.asc()`. `list_workspace_stickies` (`:816`) orders by `ObjectRecord.created_at.desc(), Sticky.id.desc()`. `_batch_resolve_promoted_doc_summaries` (`:484-489`) orders pages by `Page.doc_id.asc(), Page.parent_page_id.is_(None).desc(), Page.sort_rank.collate("C").asc(), Page.id.asc()`. `_batch_evaluate_sticky_capabilities` (`:424-441`) combines `allow_mask` and `deny_mask` via commutative/associative bitwise OR, so `ERA` row iteration order cannot alter effective capabilities. |
| **Unit Tests & Branch Coverage** | PASS | `docs/qa/KAN-916/unit-test-results.txt` (`HEAD=210acf05b3affe77b3301f380f72e17a21e7adc0`) reports `11 passed in 16.90s` + `8 passed in 8.24s` (related `test_sec_domain_008.py` and `test_feature_toggles_kan602.py`) under `-W error`, `EXIT=0`. Branch coverage: `kanban/api/v1/stickies.py` **`100%`** (`67/67`), `kanban/services/stickies.py` **`96%`** (`666/695` = `95.83%`), **`TOTAL` `96%`** (`733/762` = `96.19%`). |
| **Static, Layer, Dash & Secret Gates** | PASS | `docs/qa/KAN-916/build-check.txt` (`HEAD=210acf05b3affe77b3301f380f72e17a21e7adc0`) reports `EXIT=0` for `ruff check`, `ruff format --check`, `mypy`, `lint-imports` (`2 kept, 0 broken`), `scripts.check_no_dashes --all`, `pnpm --dir kanban/web check:api`, and `secret_scan_gate.py --full-history` (`0 un-allowlisted secrets detected`). |
| **QA Packet Integrity (`docs/qa/KAN-916/`)** | PASS | `git-diff.patch` (`1161` lines) scopes strictly to the 5 target files (`kanban/api/v1/stickies.py`, `kanban/services/stickies.py`, `kanban/tests/api/test_stickies.py`, and the `limit` hunks in `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts`). `message-to-reality-checker.md` matches disk line ranges and `HEAD=210acf05b3affe77b3301f380f72e17a21e7adc0` with zero `Pending` placeholders. `changed-files-manifest.txt` tracks all `11/11` entries. |

## Non-Blocking Notes

1. `list_project_stickies` applies SQL `LIMIT limit` (`<= 500`, default `200`) before Python-side `Capability.VIEW` filtering in `_build_sticky_responses_batch` and returns `list[StickyResponse]` without pagination metadata; acceptable for bounded project sticky boards and preserves backward compatibility.
2. `_batch_resolve_promoted_doc_summaries` (`kanban/services/stickies.py:458-471`) relies on PostgreSQL `FORCE RLS` on `docs` (plus Python `_passes_scope_confinement`) to suppress unreadable promoted `Doc` rows into `PromotedDocSummary(restricted=True)`, verified end-to-end by the `s_prom_split_obo` HTTP test.
3. `docs/qa/KAN-916/ui-specialist-review.md` records `APPROVED` (`N/A - API/Perf Ticket`) refreshed at `852a70ae6a61af91e52a50747a96f456f28c3f67` verifying `openapi.json`/`schema.gen.ts` sync.

## Verdict

**`APPROVED`**
