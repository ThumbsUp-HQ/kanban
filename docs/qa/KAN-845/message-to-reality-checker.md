# Reality Checker Forensic Verification Packet - KAN-845

**Scope:** `N/A - Non-UI Ticket` (Bounded single in-place retry on transient Ollama HTTP 500 malformed tool-call JSON in read-only transition gate turns, pre-truncation secret scrubbing, persistent failure escalation, and single-shot `BudgetEnforcer.release()` guard).

## Turn-1 Primary Source Files

- `agent/providers/ollama.py` (lines `L255-L277`, `L740-L790`, `L960-L1080`, `L1150-L1166`)
- `agent/harnesses/in_app_sdk.py` (lines `L462-L476`, `L1615-L1750`, `L2595-L2985`)
- `agent/providers/base.py` (lines `L488-L501`)
- `agent/tests/providers/test_ollama_schema_and_retry.py` (lines `L215-L548`)
- `agent/tests/harnesses/test_in_app_sdk_ollama_retry.py` (lines `L1-L416`)

| File Path | Line Range | What to Verify |
| :--- | :---: | :--- |
| `agent/providers/base.py` | `L488-L501` | Backward-compatible `malformed_retries: int = Field(default=0, ge=0)` on frozen `ChatTurnResponse` |
| `agent/providers/ollama.py` | `L255-L277`, `L740-L790`, `L960-L1080`, `L1150-L1166` | `_MAX_GATE_MALFORMED_500_RETRIES = 1`, `_MALFORMED_500_BACKOFF_S = 0.25`, `_MAX_SCRUB_WINDOW_CHARS = _MAX_ERROR_BODY_CHARS * 16`, extended `_PARSER_ERROR_MARKERS` (`"expected '{' in tool call"`, `"expected '{'"`, `"failed to parse tool"`, `"malformed tool"`), `500` kept out of `_RETRYABLE_STATUSES`, pre-truncation `_safe_body()` / `_scrub_body()`, `chat_turn()` `is_read_only_gate` single retry + deadline guard, and `probe_tool_call()` scrubbing |
| `agent/harnesses/in_app_sdk.py` | `L462-L476`, `L1615-L1750`, `L2595-L2985` | `_READ_ONLY_REPO_ACCESS_MODES`, `_record_provider_malformed_retries()`, `_run_tool_loop()` `"read_only_gate": True` propagation, `retried_malformed == True` escalation re-raising `ProviderProtocolError`, and single-shot atomic `reservation = None` guard prior to `settle()` / `release()` |
| `agent/tests/providers/test_ollama_schema_and_retry.py` | `L215-L548` | Classification, OOM/crash 500 non-retry, pre-truncation straddling-512 secret scrubbing, bounded 1-retry recovery, persistent 2-POST cap, opt-out/non-gate non-retry, tight deadline no-sleep guard |
| `agent/tests/harnesses/test_in_app_sdk_ollama_retry.py` | `L1-L416` | End-to-end `InAppSdkHarness` + `OllamaProvider` 500->200 recovery telemetry, persistent 500 escalation (`ProviderProtocolError`, single `release()`), `read_only_gate` flag, and single-shot release guard |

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
