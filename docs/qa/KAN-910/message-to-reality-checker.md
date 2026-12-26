## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/drain_cancelled_gate_queue.py` | `#L75-L115` | M3 safe loopback `DEFAULT_BASE_URL` (`http://127.0.0.1:8080/mcp/agent`) and L3 `MAX_SESSION_ID_LEN` |
| `scripts/drain_cancelled_gate_queue.py` | `#L175-L200` | M1 expanded `_REJECTED_GATE_STATES` (`cancelled`, `timeout`, `needs work`) and `_PASSING_GATE_VERDICTS` |
| `scripts/drain_cancelled_gate_queue.py` | `#L1425-L1480` | L3 `_validate_session_id` (rejects non-str, control/C1/surrogates, length > 256) called in `_send_rpc` |
| `scripts/drain_cancelled_gate_queue.py` | `#L1780-L1835` | C1 `_is_non_passing_grade` and `_has_rejected_gate_verdict` for real sync `complete_work`/`transition_ticket` wire shapes |
| `scripts/drain_cancelled_gate_queue.py` | `#L1935-L2055` | M2/L2 per-ticket `McpToolError` isolation on `transition_ticket` & `update_ticket` plus `_assert_structured_response` |
| `scripts/tests/test_drain_cancelled_gate_queue.py` | `#L1945-L2045` | C1/M1 real `_gate_result_from_row` + `_format_complete_response` / `_format_transition_response` contract tests |
| `scripts/tests/test_drain_cancelled_gate_queue.py` | `#L2043-L2145` | M2/L2 `McpToolError` isolation, `update_ticket` structured check, M3 default URL, and L3 session-id tests |

Additional reference line anchors: `_extract_rc_sections` (`scripts/drain_cancelled_gate_queue.py#L515`), `_clean_ci_candidate_url` (`#L641`), `save_state_file_atomic` (`#L854`), `_parse_search_items` (`#L1607`), `_is_ticket_pending_in_search` (`#L1703`), `_poll_target_until_settled` (`#L1862`), `_build_complete_work_args` (`#L1886`), `drain_queue` (`#L2086`).

## Round 4 Remediation Summary (KAN-910-rc-r3.md)

All Round 3 Clean-Room Reality Checker findings (`C1`, `M1`, `M2`, `M3`, `M4`, `L2`, `L3`, `L4`) are fixed in `scripts/drain_cancelled_gate_queue.py` and `scripts/tests/test_drain_cancelled_gate_queue.py` while remaining 100% pure Python stdlib (zero subprocess/shell, enforced by AST test).

1. **C1 + M1 (Synchronous `complete_work`/`transition_ticket` verdict handling):**
   - Expanded `_REJECTED_GATE_STATES` (`#L178-L194`) to include `"cancelled"`, `"timeout"`, and `"needs work"`.
   - Added `_PASSING_GATE_VERDICTS = frozenset({"approve", "approved", "ready", "pass"})` and `_is_non_passing_grade` (`#L1782-L1787`).
   - Updated `_has_rejected_gate_verdict` (`#L1790-L1832`) to normalize top-level `verdict` (`.strip().lower()`) against `_REJECTED_GATE_STATES`, reject when `payload.get("passed") is False`, reject when `grade` is present and non-passing (`not in {"A", "A+", "A-"}`), reject when `comment`/`findings` keys are present with a non-passing verdict, apply the same checks on nested `gate` dicts, and normalize `latest_gate_verdict.verdict` against `_REJECTED_GATE_STATES`.
2. **M2 + L2 (Per-ticket `McpToolError` isolation & `update_ticket` structured assertion):**
   - `_transition_ticket_to_in_progress` (`#L1937-L1960`) and `_process_single_ticket` (`#L2015-L2035`) catch `McpToolError`, persist redacted `last_error` with `status="bounced"` and `retries + 1`, and continue draining remaining tickets.
   - Asserted `_assert_structured_response(update_res, "update_ticket")` on `update_ticket`.
3. **M3 (Safe loopback `DEFAULT_BASE_URL`):**
   - Changed `DEFAULT_BASE_URL` (`#L79`) from `https://k.hackedyour.info/mcp/agent` to `http://127.0.0.1:8080/mcp/agent` so bare invocations never target the protected pre-production instance.
4. **L3 + L4 (`Mcp-Session-Id` validation & test hygiene):**
   - Added `_validate_session_id` (`#L1428-L1443`) rejecting non-string header objects (e.g., `email.header.Header` from lone surrogates), control/C1/surrogate characters, and lengths over `256` bytes.
   - Removed the stray comment previously left after `test_transition_gate_handling_and_limit_after_skip`.
5. **Real Server Wire Contract Tests:**
   - Added unit tests calling real `kanban.workflows.async_gate._gate_result_from_row`, `mcp.surfaces.agent.complete_work._format_complete_response`, and `mcp.surfaces.agent.transition_ticket._format_transition_response` for `reject`, `error`, `cancelled`, and `timed_out` (with `state="Done"` / `state="In Progress"`), asserting `status == "bounced"` and zero `read_ticket`/`update_ticket`/`complete_work` calls after rejected `transition_ticket`.
   - Added tests for `_has_rejected_gate_verdict` edge cases, `M2` per-ticket `McpToolError` isolation with token redaction, `L2` non-structured `update_ticket` rejection, `M3` safe loopback default, and `L3` `Mcp-Session-Id` validation.
6. **M4 (Clean Proof Packet):**
   - Regenerated `docs/qa/KAN-910/git-diff.patch` strictly scoped to `scripts/drain_cancelled_gate_queue.py` and `scripts/tests/test_drain_cancelled_gate_queue.py` against merge-base `9e692b6773eb3064d8a6e31759545b2bf888eddf` (zero unrelated files).
   - Recorded `git rev-parse HEAD`, exact CLI commands, and `EXIT=0` in `unit-test-results.txt` and `build-check.txt`.
   - Attached `APPROVED` `KAN-910-r6-api-specialist-review.md` to `api-specialist-review.md`, kept `ui-specialist-review.md` as `N/A - Non-UI CLI Script Ticket`, and verified with `uv run kanban-ctl verify-qa-packets --ticket KAN-910 --refresh-manifests --check-line-ranges`.
