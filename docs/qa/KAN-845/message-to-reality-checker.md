# Reality Checker Forensic Verification Packet - KAN-845

**Scope:** `N/A - Non-UI Ticket` (Bounded single in-place retry on transient Ollama HTTP 500 malformed tool-call JSON in read-only transition gate turns, pre-truncation secret scrubbing, persistent failure escalation, and single-shot `BudgetEnforcer.release()` guard).

## 1. Core Non-QA Source & Test Files (`repo_read_file(path, start_line, end_line)`)

| File Path | Start Line | End Line | What to Verify |
| :--- | :---: | :---: | :--- |
| `agent/providers/base.py` | 488 | 501 | Backward-compatible `malformed_retries: int = Field(default=0, ge=0)` on frozen `ChatTurnResponse` |
| `agent/providers/ollama.py` | 255 | 277 | `_MAX_GATE_MALFORMED_500_RETRIES = 1`, `_MALFORMED_500_BACKOFF_S = 0.25`, `_MAX_SCRUB_WINDOW_CHARS = _MAX_ERROR_BODY_CHARS * 16`, extended `_PARSER_ERROR_MARKERS` (`"expected '{' in tool call"`, `"expected '{'"`, `"failed to parse tool"`, `"malformed tool"`), `500` kept out of `_RETRYABLE_STATUSES`, pre-truncation `_safe_body()` |
| `agent/providers/ollama.py` | 740 | 790 | Pre-truncation `_scrub_body()` redacting `settings.api_key` + `scrub_text()` over bounded 8192-char window before `[:512]`, `_try_oom_stepdown()` and `_handle_error_response()` routing through `_scrub_body()` |
| `agent/providers/ollama.py` | 960 | 1080 | `chat_turn()` `is_read_only_gate`, bounded single retry with jittered backoff `0.25 * (0.75..1.25)`, deadline guard `(deadline_s - elapsed) <= (jittered_delay + 0.5)`, and `malformed_retries=malformed_500_retries` |
| `agent/providers/ollama.py` | 1150 | 1166 | `probe_tool_call()` HTTP 400 error body routed through `self._scrub_body(response)` |
| `agent/harnesses/in_app_sdk.py` | 462 | 476 | `_READ_ONLY_REPO_ACCESS_MODES` and `_record_provider_malformed_retries()` |
| `agent/harnesses/in_app_sdk.py` | 1615 | 1750 | `_run_tool_loop()` `"read_only_gate": True` metadata propagation, `retried_malformed == True` escalation re-raising `ProviderProtocolError` (preserving low-time first-hit `break` compatibility), and `provider_malformed_retries` telemetry accumulation |
| `agent/harnesses/in_app_sdk.py` | 2595 | 2985 | Single-shot atomic `reservation = None` guard prior to `await budget_enforcer.settle(...)` / `release(...)` |
| `agent/tests/providers/test_ollama_schema_and_retry.py` | 215 | 548 | Classification, OOM/crash 500 non-retry, pre-truncation straddling-512 secret scrubbing, bounded 1-retry recovery, persistent 2-POST cap, opt-out/non-gate non-retry, tight deadline no-sleep guard |
| `agent/tests/harnesses/test_in_app_sdk_ollama_retry.py` | 1 | 416 | End-to-end `InAppSdkHarness` + `OllamaProvider` 500->200 recovery telemetry, persistent 500 escalation (`ProviderProtocolError`, single `release()`), `read_only_gate` flag, and single-shot release guard |

## 2. Summary of Proof & Specialist Reviews

- **API & Security Specialist Review:** Approved in `api-specialist-review.md`.
- **UI Specialist Review:** Approved in `ui-specialist-review.md`.
- **Sacred Prompt Invariant:** `git diff .agents/agents/reality-checker.md kanban/agents/reality_checker_persona.py kanban/workflows/auditor.py kanban/ops/llms_txt.py` is 100% empty.
- **Tests & CLI Cassette Validation (`docs/qa/KAN-845/unit-test-results.txt`):**
  - Targeted tests (`test_ollama_schema_and_retry.py` + `test_in_app_sdk_ollama_retry.py`): `37 passed` under `pytest -W error` (`0` warnings, `0` failures).
  - Full harness + Ollama provider regression suite: `149 passed` under `pytest -W error` (`0` warnings, `0` failures).
  - Offline manual CLI validation (`uv run kanban-agent validate-transition --provider ollama --num-ctx 32768 --http-cassette ...`): replayed HTTP 500 `{"error":"expected '{' in tool call"}` followed by HTTP 200 -> exited `0` with `decision: approve`, `grade: A`, `provider_malformed_retries: 1`.
- **Static Checks (`docs/qa/KAN-845/build-check.txt`):** `ruff check agent`, `ruff format --check agent`, `mypy agent`, `lint-imports`, and `python -m scripts.check_no_dashes --all` all exited `0`.
- **Screenshots:** `N/A - Non-UI Ticket`.
