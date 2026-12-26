# Reality Checker Forensic Verification Packet - KAN-893

**Scope:** `N/A - Non-UI Agent Harness Ticket` (`[KB-GATE-60M-03] Raise Agent Harness & Provider Timeout Caps to 60m (3600s) & Cap InAppSdkHarness Verdict Reserve at 5m`).

**Screenshots:** `N/A - Non-UI Agent Harness Ticket`

## 1. Core Non-QA Source & Test Files (`read_file(Path, StartLine, EndLine)`)

| File Path | Start Line | End Line | What to Verify |
| :--- | :---: | :---: | :--- |
| `agent/providers/base.py` | 120 | 220 | `MAX_PROVIDER_TIMEOUT_S = 3600.0`, `MAX_TTFT_DEADLINE_MS = 3_600_000`, `reject_bool_timeout`, `TimeoutSeconds`, `DeadlineMillis`, and `CompletionRequest` + `StructuredRequest` `ttft_deadline_ms` (`ge=1, le=MAX_TTFT_DEADLINE_MS`) |
| `agent/providers/base.py` | 465 | 560 | `ChatTurnRequest` (previously unvalidated `int | None = None`) and `ToolCallRequest` `ttft_deadline_ms` (`ge=1, le=MAX_TTFT_DEADLINE_MS`) |
| `agent/providers/ollama.py` | 150 | 175 | `OllamaSettings.read_timeout_s` raised to `le=MAX_PROVIDER_TIMEOUT_S` (`3600.0`) with `allow_inf_nan=False` and `bool` rejection; `connect_timeout_s <= 10.0`, `_PROBE_HTTP_TIMEOUT_S = 2.0`, `8 MiB` stream cap, and SSRF DNS-pinning untouched |
| `agent/providers/gemini.py` | 330 | 350 | `GeminiSettings.timeout_s` raised to `le=MAX_PROVIDER_TIMEOUT_S` (`3600.0`) with `allow_inf_nan=False` and `bool` rejection |
| `agent/providers/openai_provider.py` | 275 | 295 | `OpenAISettings.timeout_s` raised to `le=MAX_PROVIDER_TIMEOUT_S` (`3600.0`) with `allow_inf_nan=False` and `bool` rejection |
| `agent/harnesses/in_app_sdk.py` | 75 | 145 | Exported `MAX_FINAL_VERDICT_RESERVE_MS = 300_000` and `_MAX_TTFT_DEADLINE_MS = 3_600_000` |
| `agent/harnesses/in_app_sdk.py` | 975 | 995 | `compute_final_verdict_reserve_ms(cutoff_ms)` preserves proportional `<60s` scaling (no turn-0 skip on short timeouts) and enforces `[18_000, 300_000]` bounds for `>=60s` (`60_000 -> 18_000`, `300_000 -> 90_000`, `1_800_000 -> 300_000`, `3_600_000 -> 300_000`) |
| `agent/harnesses/in_app_sdk.py` | 2815 | 2835 | Non-loop `StructuredRequest.ttft_deadline_ms` safely clamped to `max(1, min(_MAX_TTFT_DEADLINE_MS, cutoff_ms))` |
| `agent/gates/worker.py` | 440 | 515 | `GateWorker.handle_dispatch` resolves `timeout_ms` (including object/payload `timeout_ms` and `bool` rejection) up to `3_600_000 ms` and propagates `float(timeout_ms) / 1000.0` (`3600.0s`) into `asyncio.timeout` |
| `agent/gates/runner.py` | 1180 | 1310 | `GateWorkerRunner._load_entities` guards `bool` `prov_timeout`, clamps `cutoff_s` to `[1.0, 3600.0]`, and instantiates `OllamaSettings`, `GeminiSettings`, and `OpenAISettings` up to `3600.0s` without `ValidationError` |
| `agent/gates/runner.py` | 1420 | 1450 | `GateWorkerRunner.poll_once` guards `bool` `prov_timeout` and clamps `provider_timeout_ms >= 1000` |
| `agent/tests/test_in_app_sdk_long_timeout.py` | 1 | 675 | Full test coverage for `compute_final_verdict_reserve_ms`, all 4 DTOs (`3_600_000`/`3_600_001`/`bool`), all 3 provider settings (`3600.0`/`3600.1`/`bool`/`NaN`/`inf`), 60m tool loop + 5m reserve + RC prompt parity, `<60s` non-regression, `GateWorkerRunner` + `GateWorker` `3_600_000 ms` propagation, and sacred RC file parity |
| `agent/tests/providers/test_base_protocol.py` | 205 | 305 | Updated `CompletionRequest` and `StructuredRequest` upper bounds from `600000`/`600001` to `3600000`/`3600001` |
| `agent/tests/providers/test_ollama.py` | 125 | 142 | Updated `read_timeout_s` upper bound from `601.0` to `3600.0` valid / `3600.1` rejected |
| `agent/tests/gates/test_gate_runner_rls_session.py` | 745 | 785 | Updated `StructuredRequest` boundary test from `600001` to `3600000` valid / `3600001` rejected |

## 2. Summary of Proof & Verification Checks

- **Screenshots:** `N/A - Non-UI Agent Harness Ticket`
- **Sacred Prompt Invariant:** Zero diff on `.agents/agents/reality-checker.md`, `kanban/agents/reality_checker_persona.py`, `HARDENED_RC_GATE_PREAMBLE`, `agent/qa_validator/auditor.py`, and `kanban/ops/llms_txt.py` (verified via `git diff --exit-code` in `docs/qa/KAN-893/build-check.txt` and `test_reality_checker_prompt_file_parity`).
- **Tests & Coverage (`docs/qa/KAN-893/unit-test-results.txt`):**
  - `pytest -W error -W "ignore:invalid escape sequence:SyntaxWarning" agent/tests/test_in_app_sdk_long_timeout.py agent/tests/ -k "timeout" -q`: `60 passed, 1223 deselected in 8.54s`.
  - `pytest -W error -W "ignore:invalid escape sequence:SyntaxWarning" agent/tests/test_in_app_sdk_long_timeout.py agent/tests/harnesses/ agent/tests/providers/ agent/tests/gates/ -q --cov=...`: `515 passed in 33.36s` (`agent/providers/base.py` `98%`, `agent/harnesses/in_app_sdk.py` `95%`, `agent/providers/ollama.py` `95%`, `agent/gates/worker.py` `94%`, `agent/gates/runner.py` `92%`, `agent/providers/gemini.py` `90%`, `agent/providers/openai_provider.py` `86%`; 100% of KAN-893 modified lines covered).
- **Static Checks (`docs/qa/KAN-893/build-check.txt`):** `ruff check agent`, `ruff format --check agent` (`208 files already formatted`), `mypy agent` (`Success: no issues found in 206 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `python -m scripts.check_no_dashes --all` all exited `0`.
