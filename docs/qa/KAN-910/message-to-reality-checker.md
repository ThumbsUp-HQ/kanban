## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/drain_cancelled_gate_queue.py` | `#L636-L670` | M4 hardened `_clean_ci_candidate_url` and `_select_best_ci_url` (CI run paths only, no arbitrary HTTPS fallback) |
| `scripts/drain_cancelled_gate_queue.py` | `#L849-L880` | L1 `save_state_file_atomic` with `fd_owned` cleanup before `os.fdopen` takes ownership |
| `scripts/drain_cancelled_gate_queue.py` | `#L1584-L1677` | C1 `_parse_search_items` (missing `items` allowed only when `total == 0`), `_fetch_cancelled_candidates`, M2 `_wait_for_no_pending_gates` (`include_closed=True`) |
| `scripts/drain_cancelled_gate_queue.py` | `#L1680-L1769` | C2 `_is_ticket_pending_in_search`, `_is_pending_gate_summary`, `_is_gate_pending_ticket`, C3 `_has_rejected_gate_verdict` |
| `scripts/drain_cancelled_gate_queue.py` | `#L1770-L1849` | C3 `latest_gate_verdict.decision` + `execution_id` matching, `_poll_until_gate_settles`, `_poll_target_until_settled` (`lod="full"`) |
| `scripts/drain_cancelled_gate_queue.py` | `#L1902-L1988` | M1 `_transition_ticket_to_in_progress` and `_process_single_ticket` gate hold/reject handling |
| `scripts/drain_cancelled_gate_queue.py` | `#L2026-L2104` | M3 `drain_queue` applying `--limit` after skipping already-`done`/`skipped` entries |
| `scripts/tests/test_drain_cancelled_gate_queue.py` | `#L1597-L1689` | Real `mcp.yaml_out.dump_yaml` empty search and `mcp.query_dsl` normalization wire contract tests |
| `scripts/tests/test_drain_cancelled_gate_queue.py` | `#L1690-L1783` | Real `PendingGateSummary`, `LatestGateVerdictSummary`, stale `execution_id`, pagination, and cursor-loop wire tests |

Additional reference line anchors (L4 corrected): `_extract_rc_sections` (`scripts/drain_cancelled_gate_queue.py#L510`), `McpHttpClient._send_rpc` (`#L1422`), `_build_complete_work_args` (`#L1851`).

## Round 3 Remediation Summary (KAN-910-rc-r2.md)

All Round 2 Clean-Room Reality Checker Critical, Medium, and Low findings are resolved while keeping `scripts/drain_cancelled_gate_queue.py` 100% pure Python stdlib (zero subprocess/shell, enforced by AST test `test_script_imports_strictly_python_stdlib`). Validation passes with `28 passed in 8.83s` under `pytest -W error --cov-branch`, exact combined stmt+branch coverage **`97.85% (1820/1860)`**, `ruff check`, `ruff format --check`, `mypy`, `check_no_dashes.py --all`, and `secret_scan_gate.py --full-history` (all `EXIT=0` in `docs/qa/KAN-910/build-check.txt`).

1. **C1 (`dump_yaml(strip_nulls=True)` omitting empty `items: []`):** Added shared `_parse_search_items()` (`#L1584-L1605`) used by `_fetch_cancelled_candidates()`, `_wait_for_no_pending_gates()`, and `_is_ticket_pending_in_search()`. Missing `"items"` is treated as `[]` **only when `total == 0`** (integer, non-bool); missing `"total"`, invalid `"total"`, `"total" > 0` without `"items"`, or non-list `"items"` still fail closed with `McpTransportError`.
2. **C2 (`PendingGateSummary` premature bounce):** `_poll_target_until_settled()` now polls `search_tickets(project=..., gate_status="pending", include_closed=True, ...)` via `_is_ticket_pending_in_search()` before calling `read_ticket(..., lod="full")`. `_is_gate_pending_ticket()` also recognizes real `PendingGateSummary` dicts (`execution_id` + `deadline_at`) on both `gate` and `pending_gate`.
3. **C3 (`lod="full"` + `LatestGateVerdictSummary.decision` + `execution_id`):** `_poll_target_until_settled()` reads settled tickets with `lod="full"`. `_has_rejected_gate_verdict()` evaluates `latest_gate_verdict.decision` (including `reject`, `rejected`, `fail`, `failed`, `needs_work`, `timed_out`, `error`, `block`, `blocked`, `hold`) and ignores stale or unattributed verdicts when `expected_execution_id` does not match `latest_gate_verdict.execution_id`.
4. **M1 (`transition_ticket` return check):** `_transition_ticket_to_in_progress()` checks the `transition_ticket` response for pending gate holds (polling with `target_state="In Progress"`) or immediate rejection verdicts before invoking `read_ticket`/`update_ticket`/`complete_work`.
5. **M2 (`include_closed=True` on pending-gate checks):** Both `_wait_for_no_pending_gates()` and `_is_ticket_pending_in_search()` send `include_closed=True`, verified against `mcp.query_dsl.normalize_search_tickets_args()` and `parse_search_query_dsl()`.
6. **M3 (`--limit` after skipping `done`/`skipped`):** `drain_queue()` skips already-`done`/`skipped` state entries and newly-skipped entries before checking `processed >= config.limit`, and stops dry-run planning once `len(summary.plan) >= config.limit`.
7. **M4 (`_select_best_ci_url` strict CI run paths):** Removed arbitrary non-CI HTTPS fallback; `_clean_ci_candidate_url()` requires `_CI_RUN_PATH_RE` and returns `None` when no real CI run URL is present.
8. **M5 & L1-L4:** Added `fd_owned` tracking in `save_state_file_atomic()` so `fd` is closed if `os.fchmod()` raises before `os.fdopen()` takes ownership (L1); verified cross-workspace key `ws/KAN-20` fails closed cleanly (L3); corrected Turn-1 and reference line numbers (L4); ran `secret_scan_gate.py --full-history` and refreshed `unit-test-results.txt`, `build-check.txt`, `git-diff.patch`, and `changed-files-manifest.txt` against this commit (M5). `api-specialist-review.md` is set to `Pending Round 5 backend-architect review` and `ui-specialist-review.md` remains `N/A - Non-UI CLI Script Ticket`.
