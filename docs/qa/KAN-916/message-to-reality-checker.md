## Turn-1 Primary Source Files

| File | Verified Range | Purpose |
| :--- | :--- | :--- |
| `kanban/api/v1/stickies.py` | `L29-L51` | Bounded `limit` (`ge=1, le=500`, default `200`) on `GET /projects/{project_ref}/stickies` |
| `kanban/services/stickies.py` | `L355-L448` | Workspace/project confinement, active principal fallback, and batch capability evaluator |
| `kanban/services/stickies.py` | `L450-L515` | 2-query batch `Doc` + root `Page` summary fetcher (`_batch_resolve_promoted_doc_summaries`) |
| `kanban/services/stickies.py` | `L517-L610` | `_build_sticky_responses_batch` using single `hydrate_access_manifest_batch` + `assemble_access_manifest_for_object` |
| `kanban/services/stickies.py` | `L743-L833` | `list_project_stickies` and `list_workspace_stickies` wired to `_build_sticky_responses_batch` |
| `kanban/tests/api/test_stickies.py` | `L792-L881` | `before_cursor_execute` statement-count test (`N=2` vs `N=10`, `<= 25` queries, `4` promoted stickies) |

# Verification Packet - KAN-916 (`[KB-PERF-STICKIES-01]`)

| Check | Outcome | Evidence |
| :--- | :--- | :--- |
| Batch Stickies Hydration & Limit Cap | Implemented (`<= 25` SQL queries, `limit <= 500`) | `git-diff.patch`, `unit-test-results.txt` |
| Targeted Pytest Suite (`-W error`, `--branch`) | PASS (`11 passed` + `8 passed` related) | `unit-test-results.txt` |
| Static & Hygiene Gates (`ruff`, `mypy`, `lint-imports`, dashes, secrets) | PASS (`EXIT=0` for all gates) | `build-check.txt` |
| Specialist Reviews (API route query-param gate) | Attached and APPROVED | `api-specialist-review.md`, `ui-specialist-review.md` |
| Integrity Manifest (`sha256sum`) | Verified via `verify-qa-packets` | `changed-files-manifest.txt` |
