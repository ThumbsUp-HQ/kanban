# UI, UX & AX Specialist Gate Review - KAN-845

- **Ticket:** `KAN-845` (`[KB-GATE-OLLAMA-RETRY] Add Bounded Single Retry (max_retries=1) on Transient Ollama HTTP 500 Malformed Tool-Call JSON in Read-Only Gate Turns`)
- **Commit Audited:** `6573cabebeeed7739ea9d575bf1239c007c5226c`
- **Reviewer:** `ux-architect` (Native Read-Only Custom Subagent)
- **Screenshots:** `N/A - Non-UI Backend Agent Harness Ticket` (pure backend `agent/providers/` and `agent/harnesses/` resilience and transcript telemetry change; zero frontend component, route, or CSS modifications)

## 1. Operator UX & Gate Status Stability (`agent/providers/ollama.py` & `agent/harnesses/in_app_sdk.py`)

- **Calm In-Place Recovery During Active Gates:** Extending `_PARSER_ERROR_MARKERS` (`ollama.py:261-271`) with `"expected '{' in tool call"`, `"expected '{'"`, `"failed to parse tool"`, and `"malformed tool"` ensures transient single-turn Ollama GBNF/tool-JSON HTTP 500 parser blips classify as `ProviderProtocolError(code="MALFORMED_PROVIDER_OUTPUT")` rather than availability faults. Executing at most `1` jittered retry (`_MAX_GATE_MALFORMED_500_RETRIES = 1`, `0.25s` jittered base) strictly on read-only gate turns (`is_read_only_gate`, when remaining `ttft_deadline_ms` exceeds `jittered_delay + 0.5s`) keeps UI gate banners smoothly in `pending_async` (`running`) rather than aborting multi-minute audits and forcing manual ticket re-transitions.
- **Non-Amplification & Deadline Respect:** HTTP `500` is intentionally kept out of `_RETRYABLE_STATUSES` (`{502, 503, 504}`), genuine OOM/CUDA/runner-crash 500s remain `ProviderHTTPError(status=500)` without malformed retry, non-gate / `read_only_gate=False` calls do not retry HTTP 500, and tight `ttft_deadline_ms` budgets skip sleeping and fail fast so UI countdowns and worker leases never stall past deadline.

## 2. Failure-Mode UX Integrity (Zero False `Grade F` Verdict Pollution)

- **Clean Infrastructure Error Escalation (`in_app_sdk.py:1709-1731`):** Previously, exhausting the single conversational `malformed_provider_retry` turn broke out of `_run_tool_loop` into final verdict synthesis, risking a fabricated 0-evidence `Grade F` / `NEEDS_WORK` code-quality rejection comment when the provider itself was failing to parse tool JSON. With `if not retried_malformed: break` followed by recording `llm_turn_count` and `raise`, persistent `MALFORMED_PROVIDER_OUTPUT` deterministically records `outcome_status = "error"` and `error_code = "MALFORMED_PROVIDER_OUTPUT"` (`HARNESS_ERROR`), leaving the ticket in `In Progress` as an honest provider/harness error without polluting ticket comment or verdict history.
- **Single-Shot Budget Reservation Hygiene (`in_app_sdk.py:2600-2604, 2892-2896, 2962-2966, 2981-2983`):** Clearing `reservation = None` atomically before `await budget_enforcer.settle(...)` and `await budget_enforcer.release(...)` guarantees token quota ledgers displayed in Admin Studio never suffer double-release or double-settle drift on cancellation or DB errors.

## 3. Forensic Transcript Observability & Secret-Scrubbed Error Surfaces

- **Structured Retry Telemetry (`base.py:499`, `in_app_sdk.py:467-476`):** `ChatTurnResponse.malformed_retries` (`default=0, ge=0`) is accumulated via `_record_provider_malformed_retries` across tool turns, final verdict generation, and verdict-repair turns into `collector.harness_metadata["provider_malformed_retries"]`. Offline CLI `validate-transition` cassette output in `unit-test-results.txt` confirms clean JSON reporting (`"provider_malformed_retries": 1, "llm_turn_count": 2`) for operator inspection in gate execution drawers.
- **Boundary-Safe Secret Redaction (`ollama.py:274-277, 759-767, 1152-1165`):** Both `_safe_body()` and `_scrub_body()` redact configured provider `api_key` values and run `scrub_text()` across a `16x` pre-truncation window (`_MAX_SCRUB_WINDOW_CHARS`) *before* slicing to `_MAX_ERROR_BODY_CHARS` (`512`). This closes the 512-char boundary-straddling seam so `kb_agt_eph_*` tokens or provider keys echoed in upstream HTTP 400/500 bodies never leak into UI/MCP error summaries or audit transcripts.
- **Immutable `Reality Checker` Prompt Parity:** `git-diff.patch` and `changed-files-manifest.txt` confirm zero edits to `.agents/agents/reality-checker.md`, `kanban/agents/reality_checker_persona.py`, `auditor.py`, or `llms_txt.py`.

## 4. Test, Coverage & Static Gate Verification

- **Unit, Regression & CLI Cassette Proofs (`unit-test-results.txt`):** `37` targeted tests in `test_ollama_schema_and_retry.py` and `test_in_app_sdk_ollama_retry.py` passed (`0` failures), `149` harness/provider regression tests passed, and offline `kanban-agent validate-transition` cassette replay verified end-to-end HTTP 500 -> HTTP 200 single-retry recovery.
- **Lint, Type, Layer & Zero-Dash Checks (`build-check.txt`):** `ruff check`, `ruff format --check`, `mypy`, `lint-imports` (`2 kept, 0 broken`), and `scripts.check_no_dashes --all` all exited `0`.

Verdict: APPROVED
