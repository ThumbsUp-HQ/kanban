# Reality Checker Forensic Verification Packet - KAN-893

**Scope:** `N/A - Non-UI Agent Harness Ticket` (`[KB-GATE-60M-03] Raise Agent Harness & Provider Timeout Caps to 60m (3600s) & Cap InAppSdkHarness Verdict Reserve at 5m`).

**Screenshots:** `N/A - Non-UI Agent Harness Ticket`

## Turn-1 Primary Source Files

| File Path | Line Range | What to Verify |
| :--- | :---: | :--- |
| `agent/providers/base.py` | `L120-L220`, `L465-L560` | `MAX_PROVIDER_TIMEOUT_S = 3600.0`, `MAX_TTFT_DEADLINE_MS = 3_600_000`, `reject_bool_timeout`, `TimeoutSeconds`, `DeadlineMillis`, `CompletionRequest`, `StructuredRequest`, `ChatTurnRequest`, and `ToolCallRequest` `ttft_deadline_ms` (`ge=1, le=MAX_TTFT_DEADLINE_MS`) |
| `agent/providers/ollama.py` | `L150-L175` | `OllamaSettings.read_timeout_s` raised to `le=MAX_PROVIDER_TIMEOUT_S` (`3600.0`) with `allow_inf_nan=False` and `bool` rejection; `connect_timeout_s <= 10.0`, `_PROBE_HTTP_TIMEOUT_S = 2.0`, `8 MiB` stream cap, and SSRF DNS-pinning untouched |
| `agent/providers/gemini.py` | `L330-L350` | `GeminiSettings.timeout_s` raised to `le=MAX_PROVIDER_TIMEOUT_S` (`3600.0`) with `allow_inf_nan=False` and `bool` rejection |
| `agent/providers/openai_provider.py` | `L275-L295` | `OpenAISettings.timeout_s` raised to `le=MAX_PROVIDER_TIMEOUT_S` (`3600.0`) with `allow_inf_nan=False` and `bool` rejection |
| `agent/harnesses/in_app_sdk.py` | `L75-L145`, `L975-L995`, `L2815-L2835` | Exported `MAX_FINAL_VERDICT_RESERVE_MS = 300_000`, `_MAX_TTFT_DEADLINE_MS = 3_600_000`, `compute_final_verdict_reserve_ms(cutoff_ms)` proportional `<60s` scaling + `[18_000, 300_000]` bounds, and `StructuredRequest.ttft_deadline_ms` clamp |
| `agent/gates/worker.py` | `L440-L515` | `GateWorker.handle_dispatch` resolves `timeout_ms` (including object/payload `timeout_ms` and `bool` rejection) up to `3_600_000 ms` and propagates `float(timeout_ms) / 1000.0` (`3600.0s`) into `asyncio.timeout` |
| `agent/gates/runner.py` | `L1180-L1310`, `L1420-L1450` | `GateWorkerRunner._load_entities` and `poll_once` guard `bool` `prov_timeout`, clamp `cutoff_s` to `[1.0, 3600.0]`, and instantiate `OllamaSettings`, `GeminiSettings`, and `OpenAISettings` up to `3600.0s` without `ValidationError` |
| `agent/tests/test_in_app_sdk_long_timeout.py` | `L1-L675` | Full test coverage for `compute_final_verdict_reserve_ms`, all 4 DTOs (`3_600_000`/`3_600_001`/`bool`), all 3 provider settings (`3600.0`/`3600.1`/`bool`/`NaN`/`inf`), 60m tool loop + 5m reserve + RC prompt parity, `<60s` non-regression, `GateWorkerRunner` + `GateWorker` `3_600_000 ms` propagation, and sacred RC file parity |
| `agent/tests/providers/test_base_protocol.py` | `L205-L305` | Updated `CompletionRequest` and `StructuredRequest` upper bounds from `600000`/`600001` to `3600000`/`3600001` |
| `agent/tests/providers/test_ollama.py` | `L125-L142` | Updated `read_timeout_s` upper bound from `601.0` to `3600.0` valid / `3600.1` rejected |
| `agent/tests/gates/test_gate_runner_rls_session.py` | `L745-L785` | Updated `StructuredRequest` boundary test from `600001` to `3600000` valid / `3600001` rejected |

## 2. Summary of Proof & Verification Checks

- **Screenshots:** `N/A - Non-UI Agent Harness Ticket`
- **Sacred Prompt Invariant:** Zero diff on `.agents/agents/reality-checker.md`, `kanban/agents/reality_checker_persona.py`, `HARDENED_RC_GATE_PREAMBLE`, `agent/qa_validator/auditor.py`, and `kanban/ops/llms_txt.py` (verified via `git diff --exit-code` in `docs/qa/KAN-893/build-check.txt` and `test_reality_checker_prompt_file_parity`).
- **Tests & Coverage (`docs/qa/KAN-893/unit-test-results.txt`):**
  - `pytest -W error -W "ignore:invalid escape sequence:SyntaxWarning" agent/tests/test_in_app_sdk_long_timeout.py agent/tests/ -k "timeout" -q`: `60 passed, 1223 deselected in 8.54s`.
  - `pytest -W error -W "ignore:invalid escape sequence:SyntaxWarning" agent/tests/test_in_app_sdk_long_timeout.py agent/tests/harnesses/ agent/tests/providers/ agent/tests/gates/ -q --cov=...`: `515 passed in 33.36s` (`agent/providers/base.py` `98%`, `agent/harnesses/in_app_sdk.py` `95%`, `agent/providers/ollama.py` `95%`, `agent/gates/worker.py` `94%`, `agent/gates/runner.py` `92%`, `agent/providers/gemini.py` `90%`, `agent/providers/openai_provider.py` `86%`; 100% of KAN-893 modified lines covered).
- **Static Checks (`docs/qa/KAN-893/build-check.txt`):** `ruff check agent`, `ruff format --check agent` (`208 files already formatted`), `mypy agent` (`Success: no issues found in 206 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `python -m scripts.check_no_dashes --all` all exited `0`.
