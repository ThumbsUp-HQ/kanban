## Turn-1 Primary Source Files

| File | Verified Range | Purpose |
| :--- | :--- | :--- |
| `kanban/api/v1/stickies.py` | `L30-L50` | Bounded `limit` (`ge=1, le=500`, default `200`) on `GET /api/v1/projects/{project_ref}/stickies` |
| `kanban/services/stickies.py` | `L355-L445` | Workspace/project confinement, active principal fallback, and batch capability evaluator |
| `kanban/services/stickies.py` | `L448-L512` | 2-query batch `Doc` + root `Page` summary fetcher (`_batch_resolve_promoted_doc_summaries`) |
| `kanban/services/stickies.py` | `L515-L606` | `_build_sticky_responses_batch` using single `hydrate_access_manifest_batch` + `assemble_access_manifest_for_object` |
| `kanban/services/stickies.py` | `L739-L829` | `list_project_stickies` and `list_workspace_stickies` wired to `_build_sticky_responses_batch` |
| `kanban/web/openapi.json` | `L51570-L51610` | OpenAPI query parameter `limit` (`default: 200`, `minimum: 1`, `maximum: 500`) synced via `258cea040` |
| `kanban/web/src/api/schema.gen.ts` | `L33568-L33579` | Generated TypeScript query parameter `limit?: number` verified by `pnpm --dir kanban/web check:api` |
| `kanban/tests/api/test_stickies.py` | `L782-L901` | `_measure_queries` + O(1) SQL count test (`N=2` vs `N=10`, prints `STICKIES_SQL_COUNTS`) |
| `kanban/tests/api/test_stickies.py` | `L904-L1161` | Security parity (split-brain OBO promoted `Doc`: human ALLOWED + agent DENIED -> `restricted=True`) and `limit=500 -> 200`, `limit=501 -> 422`, `limit=0 -> 422` bounds |

# Verification Packet - KAN-916 (`[KB-PERF-STICKIES-01]`) - Round 2

- **Tested Code Commit (`HEAD` in logs):** `210acf05b3affe77b3301f380f72e17a21e7adc0` (`210acf05b`)
- **Ticket Implementation Lineage:** `d405eee23` (batch hydration + `limit <= 500`), `fadb8cf4b` (branch coverage), `258cea040` (OpenAPI + `schema.gen.ts` stickies `limit` sync), `210acf05b` (split-brain OBO promoted-`Doc` test, `limit=500` boundary test, exact `STICKIES_SQL_COUNTS` output)

| Check | Outcome | Evidence |
| :--- | :--- | :--- |
| Batch Stickies Hydration & Limit Cap | Implemented (`project_N2=16 project_N10=16 workspace_N2=13 workspace_N10=13 proj_era_eval_N10=1 ws_era_eval_N10=0`; `limit` `1..500`, default `200`) | `git-diff.patch`, `unit-test-results.txt` |
| OpenAPI & Generated TS Client Parity | PASS (`limit` `1..500`, default `200` already synced in `258cea040`; `pnpm --dir kanban/web check:api` `EXIT=0`) | `git-diff.patch`, `build-check.txt` |
| Targeted Pytest Suite (`-s -W error`, `--branch`) | PASS (`11 passed in 16.90s` + `8 passed in 8.24s` related; `kanban/api/v1/stickies.py` `100%`, `kanban/services/stickies.py` `96%`, `TOTAL` `96%`) | `unit-test-results.txt` |
| Static & Hygiene Gates (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `pnpm --dir kanban/web check:api`, `secret_scan_gate.py --full-history`) | PASS (`EXIT=0` for all 7 gates at `210acf05b`) | `build-check.txt` |
| Specialist Reviews | Refreshed Round 2 `Status: APPROVED` reviews attached (`api-specialist-review.md` by `backend-architect`, `ui-specialist-review.md` by `ux-architect`, both `APPROVED` verifying `210acf05b` and `openapi.json`/`schema.gen.ts` parity) | `api-specialist-review.md`, `ui-specialist-review.md` |
| Integrity Manifest (`sha256sum`) | Verified `PASS` (`ok=True`) via `kanban-ctl verify-qa-packets --refresh-manifests --check-line-ranges KAN-916` | `changed-files-manifest.txt` |
| Live Zero-Mock Stickies Screenshots | PASS (local FastAPI + PG16 `FORCE RLS` + real `SessionCookieResolver` + built SPA; `GET /api/v1/projects/KAN/stickies` returned `200`, `6` stickies, `1` promoted stub, `overflowOk=true`, `0` console/page errors across `1440x900`, `768x1024`, `390x844`; note `ui-specialist-review.md` R2 already approved the OpenAPI/TS schema and coordinator may append screenshot sign-off if desired) | `screenshots/desktop-1440x900.png`, `screenshots/tablet-768x1024.png`, `screenshots/mobile-390x844.png` |

## Round 1 Findings Closed
1. **OpenAPI & `schema.gen.ts` sync:** Verified `kanban/web/openapi.json` (`L51570-L51610`) and `kanban/web/src/api/schema.gen.ts` (`L33568-L33579`) declare `limit` (`1..500`, default `200`); `pnpm --dir kanban/web check:api` exits `0`; stickies hunks included in `git-diff.patch`. Note: `kanban.tools.export_openapi` was dry-run compared against the repo copy and showed only unrelated changes from other tickets (`issued_at_unix_s`, `reflected_constants_sha256`) plus JSON unicode escape formatting, so `openapi.json` was left scoped and clean.
2. **Missing build checks in `build-check.txt`:** Re-ran and captured verbatim with `HEAD=210acf05b3affe77b3301f380f72e17a21e7adc0` and `EXIT=0`: `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `pnpm --dir kanban/web check:api`, and `secret_scan_gate.py --full-history`.
3. **New tests & SQL count output:** Added split-brain OBO promoted-`Doc` test (`s_prom_split_obo`: human ALLOWED sees `restricted=False`, delegated OBO agent DENIED sees exact restricted placeholder on project list, workspace list, and single GET), `limit=500 -> 200 OK` boundary test (alongside `limit=501 -> 422`, `limit=0 -> 422`), and printed exact `STICKIES_SQL_COUNTS project_N2=16 project_N10=16 workspace_N2=13 workspace_N10=13 proj_era_eval_N10=1 ws_era_eval_N10=0`.
4. **Line ranges, SHAs & manifest:** Updated `test_stickies.py` Turn-1 ranges (`L782-L901` after adding the SQL count print block, `L904-L1161` for security parity & limit bounds), aligned tested commit SHA `210acf05b3affe77b3301f380f72e17a21e7adc0` across `unit-test-results.txt`, `build-check.txt`, and this file, and refreshed `changed-files-manifest.txt`.
