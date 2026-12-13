## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/harnesses/in_app_sdk.py` | `L7-L2825` | Primary Source |
| `agent/tests/context/test_transcript_collector.py` | `L146-L151` | Test |
| `agent/tests/harnesses/test_in_app_sdk.py` | `L597-L610` | Test |
| `agent/tests/harnesses/test_verdict_loop_and_vision_hardening.py` | `L302-L308, L354-L360` | Test |
| `agent/tests/test_sec_agent_004.py` | `L1-L543` | Test |

---

# Verification Orientation for reality-checker - KAN-683 (SEC-AGENT-004)

## Summary of Hardening Changes
KAN-683 closes `SEC-AGENT-004` (`CWE-345` - Unverified `verdict_nonce` Auto-Sealing and Swallowed `FATAL_POLICY_CODES` in `InAppSdkHarness`) additively inside `agent/harnesses/in_app_sdk.py` while preserving all existing authorized gate flows, `StrictVerdictSchema`/`StrictRcVerdictSchema` wire shapes, and `FixtureLLMProvider` offline execution:

1. **Exact Single-Object Final Verdict Parsing (`agent/harnesses/in_app_sdk.py`, `_extract_exact_verdict_json`):**
   - Replaced prose-scanning `extract_first_json_object(raw_text)` inside `_normalize_and_validate_verdict` with `_extract_exact_verdict_json`.
   - Strips `<think>...</think>` blocks (`strip_think_tags`), optional outer `<verdict>...</verdict>` wrapper, and optional outer fenced code block, then decodes strictly via `json.loads` requiring a single JSON object (`dict`) with zero leading/trailing prose or secondary JSON objects.

2. **Constant-Time `verdict_nonce` Verification (`_verify_verdict_nonce` and `_run_inner`):**
   - Added `_verify_verdict_nonce` verifying any echoed `"nonce"` via `hmac.compare_digest(raw_nonce, ctx.verdict_nonce)` (plus `require_nonce_echo=True` enforcement for strict callers) and rejecting empty, forged, or non-string nonces instead of silently overwriting them.
   - Added matching `hmac.compare_digest` verification guard in `InAppSdkHarness._run_inner` prior to canonical `kb-transition-verdict/v1` serialization, degrading any mismatch deterministically via `_build_fail_closed_verdict`.
   - Aligned stale fixture/test expectations in `agent/tests/harnesses/test_in_app_sdk.py` (`MockCapturingProvider` echoing system-prompt nonce), `agent/tests/context/test_transcript_collector.py`, and `agent/tests/harnesses/test_verdict_loop_and_vision_hardening.py`.

3. **No Auto-Populated `cited_files` on RC Approvals (`_normalize_and_validate_verdict`):**
   - Disabled `fallback_cited_files` auto-fill whenever `require_passing_grade and normalized.get("decision") == "approve"`, ensuring uncited RC approvals cannot borrow earlier draft citations and always trigger `_downgrade_rc_uncited_approve` (`INV-RC-CITED-01`), while keeping downgraded rejects (`decision == "reject"`) diagnostic-preserving.

4. **Immediate Propagation of `FATAL_POLICY_CODES` (`InAppSdkHarness._run_tool_loop`):**
   - Updated the `except (RepoToolPolicyError, ValueError, OSError)` block inside `_run_tool_loop` so any `RepoToolPolicyError` with `exc.code in FATAL_POLICY_CODES` (`TOOL_NOT_PERMITTED`, `MCP_CALL_CAP_EXCEEDED`, `TOOL_LOOP_LIMIT_EXCEEDED`) records a `FATAL_TOOL_ERROR` trace entry and immediately re-raises fail-closed instead of swallowing into a `TOOL_ERROR` message and advancing to the verdict turn.

## Observed Evidence & Metrics
- **Unit & Regression Tests (`docs/qa/KAN-683/unit-test-results.txt`):** `231 passed in 32.20s` under `pytest -W error` (0 warnings) across `agent/tests/test_sec_agent_004.py`, `agent/tests/harnesses/`, `agent/tests/context/`, `agent/tests/cli/{test_validate_transition,test_validate_transition_forensics}.py`, `agent/tests/gates/`, and `agent/tests/test_budget_real_wiring.py`.
- **Statement + Branch Coverage:** `agent/harnesses/in_app_sdk.py` = `96%`, `agent/tests/test_sec_agent_004.py` = `98%`, combined = `96%`.
- **Static Gates (`docs/qa/KAN-683/build-check.txt`):** `ruff check .` (0 errors), `ruff format --check .` (3632 files formatted), `mypy` (1544 source files, 0 issues), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exited `0`.
- **Visual Browser Screenshots:** `N/A - Non-UI Ticket (pure internal backend/DB/CLI/infrastructure security hardening with zero UI changes)`.
