# API and Backend Specialist Gate Review - KAN-845 (`[KB-GATE-OLLAMA-RETRY]`)

- **Ticket:** `KAN-845` (`[KB-GATE-OLLAMA-RETRY] Add Bounded Single Retry (max_retries=1) on Transient Ollama HTTP 500 Malformed Tool-Call JSON in Read-Only Gate Turns`)
- **Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Reviewed Commit:** `6573cabebeeed7739ea9d575bf1239c007c5226c`
- **Worktree Inspected:** `swarm-b-845-1a72daf3`

---

## 1. Provider Contract and DTO Compatibility (`agent/providers/base.py`)

- **Inspected Lines:** `agent/providers/base.py:488-501` (`ChatTurnResponse`).
- **Findings:**
  - `ChatTurnResponse` preserves `model_config = ConfigDict(frozen=True, extra="forbid")` and adds `malformed_retries: int = Field(default=0, ge=0)`.
  - Defaulting `malformed_retries` to `0` preserves full wire and Python call-site backward compatibility across `OpenAIProvider`, `GeminiProvider`, `FixtureLLMProvider`, and existing `ToolCallingProvider` callers while enforcing non-negative integer invariants.

## 2. Ollama HTTP 500 Classification, Secret Scrubbing, and Single-Retry Bounds (`agent/providers/ollama.py`)

- **Inspected Lines:** `agent/providers/ollama.py:255-277`, `741-790`, `955-1080`, `1149-1166`.
- **Findings:**
  - **Availability Retry Isolation:** `_RETRYABLE_STATUSES` (`L256`) remains `frozenset({502, 503, 504})`. HTTP `500` is excluded from `_post_with_availability_retry()`, preventing multiplicative 3x retry amplification on non-gate calls and preserving existing `_post_with_availability_retry` behavior (`test_xml_500_is_malformed_and_not_retried`).
  - **Parser 500 Classification vs Genuine Server Crash Isolation:** `_PARSER_ERROR_MARKERS` (`L261-271`) adds `"expected '{' in tool call"`, `"expected '{'"`, `"failed to parse tool"`, and `"malformed tool"`. In `_handle_error_response()` (`L782-789`), HTTP `500` bodies matching any lowercase parser marker raise `ProviderProtocolError(..., code="MALFORMED_PROVIDER_OUTPUT")` without tripping availability circuit breakers, whereas genuine OOM, CUDA assert, or runner-process crash `500` responses fall through to `ProviderHTTPError(..., status=500)`.
  - **Boundary-Safe Pre-Truncation Secret Scrubbing:** `_MAX_SCRUB_WINDOW_CHARS` (`L260`) sets an `8192`-character pre-scrub window (`_MAX_ERROR_BODY_CHARS * 16`). Both `_safe_body()` (`L274-276`) and `OllamaProvider._scrub_body()` (`L759-766`) scrub secrets across the `8192`-char window (with `_scrub_body()` redacting `settings.api_key` first, then running `kanban.security.scrubber.scrub_text(raw)`) before slicing to `[:_MAX_ERROR_BODY_CHARS]` (`512`). `_try_oom_stepdown()` (`L744`) and `probe_tool_call()` (`L1152`, `L1164`) also route through `self._scrub_body(response)`, eliminating secret-prefix leakage when credentials straddle character `512`.
  - **Read-Only Gate Scoping and Deadline Guard:** Inside `OllamaProvider.chat_turn()` (`L963-1025`), `is_read_only_gate` is true only when `(task_kind == "agent_gate" and req.metadata.get("read_only_gate") is not False) or (req.metadata.get("read_only_gate") is True)`. Non-gate `structured_synthesis` turns (`tools=()`, no `read_only_gate=True`) and explicit `read_only_gate=False` turns never retry HTTP `500`. When eligible and `malformed_500_retries < 1` (`_MAX_GATE_MALFORMED_500_RETRIES = 1`), `chat_turn()` computes `jittered_delay = 0.25 * (0.75 + random.random() * 0.5)` (`[0.1875s, 0.3125s]`), immediately re-raises without sleeping if `deadline_s` has `<= jittered_delay + 0.5` remaining (enforcing the `< 750ms` deadline reserve), sleeps once, increments `malformed_500_retries += 1`, and records `malformed_retries=malformed_500_retries` on `ChatTurnResponse` (`L1078`).

## 3. Harness Metadata Propagation, Persistent Error Escalation, and Budget Accounting (`agent/harnesses/in_app_sdk.py`)

- **Inspected Lines:** `agent/harnesses/in_app_sdk.py:462-476`, `1614-1631`, `1705-1744`, `2262-2326`, `2598-2605`, `2802-2808`, `2890-2897`, `2960-2985`.
- **Findings:**
  - **Read-Only Gate Metadata and Telemetry:** `_READ_ONLY_REPO_ACCESS_MODES` (`L462-464`) gates `read_only_gate` propagation (`L2805-2807`), setting `metadata["read_only_gate"] = True` (`L1629-1630`) across tool-loop, final-verdict (`L2260`), and verdict-repair (`L2319`) `ChatTurnRequest` calls. `_record_provider_malformed_retries()` (`L467-475`) safely accumulates integer `resp.malformed_retries` counts into `collector.harness_metadata["provider_malformed_retries"]`.
  - **Persistent `MALFORMED_PROVIDER_OUTPUT` Escalation:** In `_run_tool_loop()` (`L1705-1731`), after the single conversational `malformed_provider_retry` turn (`retried_malformed = True`) is exhausted, a subsequent `ProviderProtocolError` no longer executes `break` into a 0-evidence final verdict turn; instead it records `llm_turn_count` and re-raises `ProviderProtocolError`, recording `outcome_status = "error"` and `error_code = "MALFORMED_PROVIDER_OUTPUT"` (`HARNESS_ERROR`) so persistent local model parser failures never fabricate a `Grade F` code-quality rejection.
  - **Single-Shot `BudgetEnforcer` Settlement and Release:** At `L2600-2604`, `L2892-2896`, `L2962-2966`, and `L2981-2983`, `reservation` is moved into `active_reservation` and cleared to `None` prior to `await budget_enforcer.settle(...)` or `await budget_enforcer.release(...)`, preventing double-release or settle-then-release races under exceptions or `asyncio.CancelledError`.
  - **Sacred `Reality Checker` Prompt Invariant Verified:** `docs/qa/KAN-845/git-diff.patch` and `changed-files-manifest.txt` confirm zero edits to `.agents/agents/reality-checker.md`, `kanban/agents/reality_checker_persona.py`, `HARDENED_RC_GATE_PREAMBLE`, `auditor.py`, or `llms_txt.py`.

## 4. Test Coverage, Static Analysis, and Offline CLI Proof Verification

- **Unit and Regression Suites (`docs/qa/KAN-845/unit-test-results.txt`):**
  - `37 passed` across `agent/tests/providers/test_ollama_schema_and_retry.py` and `agent/tests/harnesses/test_in_app_sdk_ollama_retry.py`, covering parser vs non-parser `500` classification, char-`512`-straddling secret scrubbing (`kb_agt_eph_*` and `OllamaSettings.api_key`), single-retry recovery, 2-POST cap on persistent `500`, non-gate/opted-out non-retry, `< 750ms` deadline skip without sleep, harness `HARNESS_ERROR` escalation, and single-shot `BudgetEnforcer` release.
  - `149 passed` across the broader `agent/` harness and provider regression suite.
  - Offline `uv run kanban-agent validate-transition` HTTP-cassette replay verified `HTTP 500 -> 0.278s retry -> HTTP 200` recovery with `harness_metadata.provider_malformed_retries == 1` and `schema_status.valid == true`.
- **Static Checks (`docs/qa/KAN-845/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy agent` (`204` files, `0` issues), `lint-imports` (`2 kept, 0 broken`), and `scripts.check_no_dashes --all` all passed cleanly.

Verdict: APPROVED
