# API & CLI Specialist Review (Round 5): KAN-910

- **Reviewer:** Backend Architect (read-only specialist audit)
- **Ticket:** **KAN-910** (`[KB-OPS-GATE-QUEUE-01]`)
- **Worktree / Commit:** `swarm-b-910-r3-ef17216e` (`8c5fa78f`)
- **Baseline Audit:** `/home/adamoutler/.gemini/antigravity-cli/brain/8767cbda-b2ab-45a7-9298-b4ebce8f3242/scratch/reviews/KAN-910-rc-r2.md`
- **Live Contracts Cross-Checked:**
  - `mcp/yaml_out.py:72-93, 155-170` (`strip_empty`, `dump_yaml(strip_nulls=True)`)
  - `mcp/surfaces/agent/search_tickets.py:259-265, 300-335` (collision `ws/KAN-XX`, `{total, items, next_cursor?}`)
  - `mcp/surfaces/agent/read_ticket.py:714-744` (`gate = gate or pending_gate`, `latest_gate_verdict`)
  - `mcp/surfaces/agent/complete_work.py:249-280` (`pending_gate` `{key, status, execution_id}`, rejection receipt)
  - `mcp/surfaces/agent/transition_ticket.py:194-224` (`pending_gate` / rejection receipt)
  - `mcp/lod.py:229-236, 327-345, 545-556` (`_is_gate_pending`, `Lod.FULL` exposing `latest_gate_verdict`)
  - `kanban/issues/serializers.py:52-76, 146-189` (`PendingGateSummary`, `LatestGateVerdictSummary`)
  - `kanban/services/search.py:384-410` and `kanban/services/view_dsl.py:386-395` (`include_closed=True`, `pending_transition_exec_id.isnot(None)`)

---

## Executive Summary

Every Critical (**C1-C3**), Medium (**M1-M5**), and Low (**L1-L4**) finding from `KAN-910-rc-r2.md` is cleanly resolved and verified against the real `mcp/` and `kanban/` wire contracts, with zero regression to the Round 4 `CWE-1333` ReDoS fix. The script remains 100% pure Python stdlib with zero subprocess/shell imports, `28 passed in 8.83s` under `-W error`, exact combined stmt+branch coverage `97.85% (1820/1860)`, and all `build-check.txt` gates (including `secret_scan_gate.py --full-history`) exiting `0`.

---

## Round 2 RC Finding Verification (`KAN-910-rc-r2.md`)

| ID | Status | Verification & Exact `file:line` Citations |
| :--- | :--- | :--- |
| **C1** (`dump_yaml(strip_nulls=True)` omitting empty `items: []`) | PASS | `_parse_search_items` (`scripts/drain_cancelled_gate_queue.py:1584-1605`) treats missing `"items"` as `[]` **only** when `raw_total == 0` (non-bool `int`), while missing `"total"`, invalid `"total"`, `"total" > 0` without `"items"`, and non-list `"items"` all raise `McpTransportError`. Reused by `_fetch_cancelled_candidates` (`:1631`), `_wait_for_no_pending_gates` (`:1671`), and `_is_ticket_pending_in_search` (`:1701`). Verified with real `mcp.yaml_out.dump_yaml({"total": 0, "items": []}) == "total: 0\n"` in `test_real_yaml_wire_empty_search_and_query_dsl_normalization` (`scripts/tests/test_drain_cancelled_gate_queue.py:1597-1650`). |
| **C2** (`PendingGateSummary` premature bounce on async holds) | PASS | Because `mcp/lod.py:229-236, 342` strips `PendingGateSummary` (no `status` key) from `read_ticket`, `_poll_target_until_settled` (`scripts/drain_cancelled_gate_queue.py:1829-1848`) checks `_is_ticket_pending_in_search` (`:1680-1716`, querying `search_tickets(project=..., gate_status="pending", include_closed=True)` backed by `view_dsl.py:390`) **before** calling `read_ticket(..., lod="full")`. `_is_pending_gate_summary` (`:1727-1738`) and `_is_gate_pending_ticket` (`:1741-1754`) also recognize `PendingGateSummary` (`execution_id` + `deadline_at`) on both `gate` and `pending_gate`. Verified via real `dump_yaml` serialization in `test_real_pending_gate_summary_and_latest_gate_verdict_wire_contracts` (`scripts/tests/test_drain_cancelled_gate_queue.py:1653-1783`). |
| **C3** (`lod="full"` + `latest_gate_verdict.decision` + `execution_id` match) | PASS | `_poll_target_until_settled` reads settled tickets at `lod="full"` (`scripts/drain_cancelled_gate_queue.py:1841`), matching `mcp/lod.py:553-554`. `_has_rejected_gate_verdict` (`:1757-1788`) validates `latest_gate_verdict.execution_id` against `expected_execution_id` (populated from `complete_work` / `transition_ticket` via `_extract_execution_id` at `:1932, 1990`) and checks `decision` against `_REJECTED_GATE_STATES` (`:176-189`: `reject`, `rejected`, `fail`, `failed`, `needs_work`, `timed_out`, `error`, `block`, `blocked`, `hold`). Stale (`exec_old`) and unattributed (`execution_id=None`) verdicts are ignored when `expected_execution_id` is set (`scripts/tests/test_drain_cancelled_gate_queue.py:1704-1748`). |
| **M1** (`transition_ticket` return value discarded) | PASS | `_transition_ticket_to_in_progress` (`scripts/drain_cancelled_gate_queue.py:1902-1950`) checks `_assert_structured_response`, handles pending async gate holds (polling with `target_state="In Progress"` and `expected_execution_id`), and aborts with `status="bounced", last_error="transition_gate_rejected"` on immediate or settled rejection before calling `read_ticket`/`update_ticket`/`complete_work`. Tested in `test_transition_gate_handling_and_limit_after_skip` (`scripts/tests/test_drain_cancelled_gate_queue.py:1785-1844`) and `test_immediate_transition_reject_and_dry_run_limit` (`:1848-1878`). |
| **M2** (`_wait_for_no_pending_gates` missing `include_closed=True`) | PASS | Both `_wait_for_no_pending_gates` (`scripts/drain_cancelled_gate_queue.py:1665`) and `_is_ticket_pending_in_search` (`:1693`) send `include_closed=True`, preventing `kanban/services/search.py:400-406` from omitting closed/cancelled pending gates. Verified directly against `mcp.query_dsl.normalize_search_tickets_args` and `parse_search_query_dsl` (`scripts/tests/test_drain_cancelled_gate_queue.py:1628-1639`). |
| **M3** (`--limit` slicing before skipping `done`/`skipped`) | PASS | `drain_queue` (`scripts/drain_cancelled_gate_queue.py:2026-2090`) skips already-`done`/`skipped` entries and newly-skipped entries before checking `processed >= config.limit` (`:2070`), and caps `--dry-run` plan at `len(summary.plan) >= config.limit` (`:2048`). |
| **M4** (`_select_best_ci_url` arbitrary HTTPS fallback) | PASS | `_clean_ci_candidate_url` (`scripts/drain_cancelled_gate_queue.py:636-651`) requires `_CI_RUN_PATH_RE.search(parsed.path)`; `_select_best_ci_url` (`:654-666`) returns `None` when no real CI run URL exists, so `_build_complete_work_args` omits `verification_proof` cleanly. |
| **M5** (provenance & secret-scan scope) | PASS | `docs/qa/KAN-910/build-check.txt:16-19` ran `python3 scripts/ci/secret_scan_gate.py --full-history` (`EXIT=0`). `unit-test-results.txt`, `build-check.txt`, `git-diff.patch`, and `changed-files-manifest.txt` are refreshed for `swarm-b-910-r3-ef17216e`. Refresh `changed-files-manifest.txt` entry 1 (`docs/qa/KAN-910/api-specialist-review.md`) when committing this review. |
| **L1** (`save_state_file_atomic` fd cleanup before `os.fdopen`) | PASS | `fd_owned` guard (`scripts/drain_cancelled_gate_queue.py:862-875`) closes `fd` if `os.fchmod` or `os.fdopen` raises before ownership transfer, and unlinks the temp file. Tested with real `os.open`/`os.close` tracking in `test_fchmod_failure_closes_fd_and_cleans_tmp` (`scripts/tests/test_drain_cancelled_gate_queue.py:1880-1914`). |
| **L2** (retry semantics after move to `In Progress`) | PASS (note) | Safe against retry loops; tickets only re-enter `states=["Cancelled"]` if manually re-staged, where `--max-retries` applies. |
| **L3** (cross-workspace key collision `ws/KAN-XX`) | PASS | `_is_ticket_pending_in_search` matches `item_key == ticket_key or item_key.endswith(f"/{ticket_key}")` (`scripts/drain_cancelled_gate_queue.py:1707`), matching `search_tickets.py:264`; tested with `ws/KAN-50` (`scripts/tests/test_drain_cancelled_gate_queue.py:1755`). `has_reality_checker_report` fails closed on prefixed keys via `_KEY_SEQ_RE`. |
| **L4** (line-number drift in `message-to-reality-checker.md`) | PASS | Verified exact line anchors in `scripts/drain_cancelled_gate_queue.py`: `_extract_rc_sections` (`:510`), `_clean_ci_candidate_url` (`:636`), `save_state_file_atomic` (`:849`), `McpHttpClient._send_rpc` (`:1422`), `_parse_search_items` (`:1584`), `_is_ticket_pending_in_search` (`:1680`), `_build_complete_work_args` (`:1851`), `_transition_ticket_to_in_progress` (`:1902`), `drain_queue` (`:2026`). |

---

## Core Round 5 Verification Checklist

1. **Zero-regression CWE-1333 ReDoS fix:** PASS. `scripts/drain_cancelled_gate_queue.py:137-160` retains `r"NEEDS[\s_-]*WORK"`, `r"NOT[\s_-]*READY"`, and flattened `_EXTENDED_GRADE_RE` (`(?:[:=]|\|)[\*_`\[\( \t]*` and `[ \t]+(?:[\*_`\[\(]+[ \t]*)?`) with zero nested or overlapping whitespace quantifiers.
2. **Empty `search_tickets` YAML handling vs fail-closed `total > 0`:** PASS. `_parse_search_items` (`:1584-1605`) returns `(0, [])` only when `total == 0` and `"items"` is absent; `total > 0` without `"items"` raises `McpTransportError`.
3. **Pending async gate polling (`include_closed=True` + `PendingGateSummary` at `lod="full"`):** PASS. `_poll_target_until_settled` (`:1829-1848`) polls `search_tickets(..., gate_status="pending", include_closed=True)` via `_is_ticket_pending_in_search` (`:1680-1716`) before reading `lod="full"`, and `_is_gate_pending_ticket` (`:1741-1754`) recognizes `PendingGateSummary` (`execution_id` + `deadline_at`).
4. **Settled verdict `lod="full"` + `execution_id` matching:** PASS. `_has_rejected_gate_verdict` (`:1757-1788`) inspects `latest_gate_verdict.decision` and rejects stale/unattributed verdicts when `expected_execution_id` is set.
5. **Stdlib-only, zero subprocess/shell, coverage, echoed commands, full-history secret scan:**
   - Imports (`scripts/drain_cancelled_gate_queue.py:12-28`): strictly Python stdlib; zero `subprocess`, `os.system`, `eval`, or `exec`.
   - `docs/qa/KAN-910/unit-test-results.txt`: echoed command, `28 passed in 8.83s`, `-W error`, exact combined stmt+branch coverage `97.85% (1820/1860)` (`1301/1320` stmts + `519/540` branches, `>= 95.0%`), `EXIT=0`.
   - `docs/qa/KAN-910/build-check.txt`: echoed commands for `ruff check`, `ruff format --check`, `mypy`, `check_no_dashes.py --all`, and `secret_scan_gate.py --full-history`, all `EXIT=0`.
   - `docs/qa/KAN-910/changed-files-manifest.txt`: `9/9` entries present (refresh SHA-256 of `docs/qa/KAN-910/api-specialist-review.md` once this review is written).

---

## Non-Blocking Notes

- In `_has_rejected_gate_verdict` (`scripts/drain_cancelled_gate_queue.py:1762-1774`), top-level synchronous `verdict` checks `== "NEEDS_WORK"` only (whereas `latest_gate_verdict.decision` checks all of `_REJECTED_GATE_STATES`). This matches current `complete_work.py` / `transition_ticket.py` receipts and fails closed anyway when `state != "Done"`.
- In `docs/qa/KAN-910/changed-files-manifest.txt`, re-hash `docs/qa/KAN-910/api-specialist-review.md` after writing this review so all `9/9` digests match the sealed bundle.
- Existing optional future items (`proof.py:443` 4-backtick fence alignment, `Mcp-Session-Id` header char validation, `max_pages` cap alongside `seen_cursors`, prioritizing top-level proof files when >50 artifacts exist) remain non-blocking.

---

## Verdict

**`APPROVED`**
