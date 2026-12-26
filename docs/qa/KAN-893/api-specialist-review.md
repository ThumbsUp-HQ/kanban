# API and Backend Specialist Gate Review - KAN-893 (`[KB-GATE-60M-03]`)

- **Ticket:** `KAN-893` (`[KB-GATE-60M-03] Raise Agent Harness & Provider Timeout Caps to 60m (3600s) & Cap InAppSdkHarness Verdict Reserve at 5m`)
- **Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Reviewed Commit:** `8408de4abc786cdfbd1dcf3c3a749257c247eb99`
- **Worktree Inspected:** `swarm-b-893-99710ac4`

---

## 1. Provider Request DTOs and Timeout Settings Ceilings (`agent/providers/{base,ollama,gemini,openai_provider}.py`)

- **Inspected Lines:** `agent/providers/base.py:122-135`, `168`, `215`, `483`, `547`, `agent/providers/ollama.py:161-163`, `agent/providers/gemini.py:337-339`, and `agent/providers/openai_provider.py:283-285`.
- **Findings:**
  - `agent/providers/base.py` defines and exports `MAX_PROVIDER_TIMEOUT_S: Final[float] = 3600.0`, `MAX_TTFT_DEADLINE_MS: Final[int] = 3_600_000`, `reject_bool_timeout` (Pydantic `BeforeValidator` preventing `True`/`False` coercion to `1`/`0`), `TimeoutSeconds`, and `DeadlineMillis`.
  - All 4 provider request DTOs (`CompletionRequest`, `StructuredRequest`, `ChatTurnRequest`, and `ToolCallRequest`) enforce `ttft_deadline_ms: DeadlineMillis | None = Field(default=None, ge=1, le=MAX_TTFT_DEADLINE_MS)`.
  - `OllamaSettings.read_timeout_s`, `GeminiSettings.timeout_s`, and `OpenAISettings.timeout_s` all enforce `TimeoutSeconds = Field(default=30.0, ge=1.0, le=MAX_PROVIDER_TIMEOUT_S, allow_inf_nan=False)`, accepting `1.0..3600.0` seconds while rejecting `bool`, `NaN`, `Inf`, `-Inf`, `< 1.0`, and `> 3600.0`. Aggressive transport bounds (`OllamaSettings.connect_timeout_s <= 10.0`, `_PROBE_HTTP_TIMEOUT_S == 2.0`, and `_MAX_STREAM_BYTES == 8 MiB`) remain unchanged.

## 2. `InAppSdkHarness` Per-Turn Ceiling and `5m` Final-Verdict Reserve Cap (`agent/harnesses/in_app_sdk.py`)

- **Inspected Lines:** `agent/harnesses/in_app_sdk.py:84`, `129-133`, `979-987`, `2826`.
- **Findings:**
  - `_MAX_TTFT_DEADLINE_MS` is raised from `600_000` to `3_600_000` (`60` minutes), allowing multi-turn tool calls, final verdict synthesis, verdict repair, and single-shot `StructuredRequest` calls (`L2826`) to utilize full `30m`/`60m` gate budgets without premature `10m` per-turn clamping.
  - `MAX_FINAL_VERDICT_RESERVE_MS: Final[int] = 300_000` caps `compute_final_verdict_reserve_ms(cutoff_ms)`:
    - Returns `0` for `cutoff_ms <= 0`.
    - Scales proportionally (`max(1, (cutoff_ms * 90_000) // 300_000)`) for sub-`60s` cutoffs (`cutoff_ms < 60_000`) so short-timeout executions never starve Turn 0 of tool-loop time.
    - Enforces `min(300_000, max(18_000, (cutoff_ms * 90_000) // 300_000))` for `cutoff_ms >= 60_000` (`60_000 -> 18_000`, `300_000 -> 90_000`, `1_800_000 -> 300_000`, `3_600_000 -> 300_000`), preserving `55` minutes (`3_300_000 ms`) for the multi-turn tool inspection loop on a `60`-minute gate.
  - **Sacred `Reality Checker` Prompt Invariant Verified:** `docs/qa/KAN-893/git-diff.patch`, `build-check.txt`, and `test_reality_checker_prompt_file_parity` confirm zero characters modified in `.agents/agents/reality-checker.md`, `kanban/agents/reality_checker_persona.py`, `HARDENED_RC_GATE_PREAMBLE`, `auditor.py`, or `llms_txt.py`.

## 3. Gate Worker and Runner `3600s` Propagation (`agent/gates/{worker,runner}.py`)

- **Inspected Lines:** `agent/gates/worker.py:444-468` and `agent/gates/runner.py:1183-1194`, `1426-1435`.
- **Findings:**
  - `GateWorkerRunner._load_entities()` and `poll_once()` guard against boolean `settings_json["timeout_ms"]` values, floor valid provider overrides at `1000 ms`, and bound `cutoff_s = min(3600.0, max(1.0, float(base_timeout) / 1000.0))`, propagating `3600.0s` cleanly into `OllamaSettings`, `GeminiSettings`, and `OpenAISettings`.
  - `GateWorker.handle_dispatch()` resolves `timeout_ms` across `event_dict`, `payload`, `event`, and `agent_def` with explicit boolean rejection before passing `float(timeout_ms) / 1000.0` (up to `3600.0s`) into `asyncio.timeout(...)`.

## 4. Test Coverage and Static Analysis Verification

- **Unit and Regression Suites (`docs/qa/KAN-893/unit-test-results.txt`):** `60 passed` on `-k timeout` and `515 passed` across `agent/tests/{harnesses,providers,gates}` + `test_in_app_sdk_long_timeout.py` with `93%` aggregate coverage (`98%` `base.py`, `95%` `in_app_sdk.py`, `95%` `ollama.py`, `94%` `worker.py`, `92%` `runner.py`).
- **Static Checks (`docs/qa/KAN-893/build-check.txt`):** `ruff check agent`, `ruff format --check agent` (`208` files), `mypy agent` (`206` source files, `0` issues), `lint-imports` (`2 kept, 0 broken`), and `scripts.check_no_dashes --all` all passed with exit code `0`.

Verdict: APPROVED
