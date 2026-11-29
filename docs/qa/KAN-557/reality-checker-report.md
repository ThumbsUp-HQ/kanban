# Reality Checker Forensic QA Gate Report - KAN-557

- **Ticket:** `KAN-557` (`[KB-AGENT-VALIDATE-LIVE-API-UI]`)
- **Worktree Audited (Read-Only):** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-B-Engineer-for-KAN-557-Live-Agent-Validate-API---UI-self-9ef712c7`
- **Audit Mode:** Passive Clean-Room Forensic Verification (Read-Only)
- **Specialist Gates Checked:**
  - `docs/qa/KAN-557/api-specialist-review.md`: `Verdict: APPROVED` (Backend Architect)
  - `docs/qa/KAN-557/ui-specialist-review.md`: `Verdict: APPROVED` (UI Designer)
- **Grade:** A
- **Verdict:** READY

---

## 1. Forensic Verification Summary

All backend orchestration, API authorization, frontend TypeScript/UI implementation, automated test evidence, static analysis, and live-rendered Playwright screenshots in `docs/qa/KAN-557/` were independently verified against on-disk files. The hardcoded validation stub has been replaced with a 3-phase DB-lock-free canary tool-call probe (`kanban_validation_ping`) across `in_app_sdk`, `cli_pipe`, and `remote_runner` harnesses, paired with strict UI verdict gating and accessible remediation reporting.

---

## 2. Backend & Security Invariant Verification

1. **DB-Lock-Free 3-Phase Lifecycle (`kanban/api/v1/agent_definitions.py`, `agent/validation/service.py`):**
   - **Phase 1:** `_run_agent_validation` (`agent_definitions.py:234-265`) opens a short-lived RLS session via `_open_rls_session`, resolves the `AgentDefinition`, authorizes the caller, and calls `service.prepare(...)` (`service.py:576-588`). `_prepare_with_session` extracts plain values into `_PreparedProbe` (an ORM-free `slots=True` dataclass), enforces `repo_access_mode="none"` and `mcp_allowed_tools=[VALIDATION_CANARY_TOOL_NAME]`, validates policy/network rules, unwraps/zeroizes keys, and reserves `VALIDATION_RESERVATION_TOKENS = 512`. The `async with _open_rls_session` block exits before Phase 2 starts.
   - **Phase 2:** `execute_prepared` (`service.py:590-627`) runs `_phase2_execute_probe` (`service.py:1112-1170`) with zero open DB sessions under `async with asyncio.timeout(timeout_s):`, clamping `effective_timeout_ms` via `min(max(int(agent_def.timeout_ms), 1000), MAX_VALIDATION_TIMEOUT_MS)` where `MAX_VALIDATION_TIMEOUT_MS = 20_000`.
   - **Phase 3:** `_phase3_settle_budget` (`service.py:1172-1189`) opens a fresh short RLS session via `session_opener` only when `reservation.reserved_ledger_ids` is non-empty, settling `prompt_tokens + completion_tokens` on outcome or releasing on timeout/exception.
   - Verified in `test_kan557_db_lock_free_phase_isolation` (`test_agent_definitions_api.py:1373`) asserting `session_events == ["enter", "exit", "phase2_probe"]`.

2. **Cross-Project IDOR, Credential Boundary, & Admin Role Enforcement (`kanban/api/v1/agent_definitions.py`):**
   - Both standard (`POST /agent-definitions/{agent}:validate` and `/validate`, lines `355-370`) and admin (`POST /admin/agent-definitions/{agent}:validate` and `/validate` under `Depends(require_admin_aal2)`, lines `373-454`) routes invoke `_run_agent_validation` -> `_authorize_validation_caller` (`lines 198-222`).
   - Enforces `not caller.read_only` (`403 READ_ONLY_CREDENTIAL`), workspace parity (`404 not_found()`), `caller.credential_boundary.allows_project(agent_def.project_id)` (`403 CREDENTIAL_SCOPE_VIOLATION`), workspace header boundary `allows_workspace(target_ws_id)`, and `AgentDefinitionService.require_admin_role(session, agent_def.project_id)`.
   - Verified in `test_kan557_cross_project_idor_and_credential_boundary` (`test_agent_definitions_api.py:1135-1286`).

3. **`air_gap_mode`, SSRF/CIDR Pinning, `model_allowlist`, & `bytearray` Zeroization (`agent/validation/service.py`):**
   - `_is_air_gap_active` (`lines 446-462`) checks `KANBAN_AIR_GAP_MODE`/`KB_AIR_GAP_MODE`, `app_state.settings.air_gap_mode`, and `WorkspaceSettings.air_gap_mode`.
   - `_check_sdk_network_policy` (`lines 865-923`) enforces `AirGapGuard.check`, `validate_base_url`, and `resolve_and_pin` with `LOCAL_AND_PRIVATE_CIDRS` / `allowed_ollama_cidrs`.
   - `_prepare_in_app_sdk` (`lines 1037-1055`) rejects missing or unlisted `model_id` values with `MODEL_NOT_ALLOWLISTED` (`status="policy_violation"`).
   - `_construct_sdk_provider` (`lines 939-991`) unwraps encrypted provider keys into `bytearray` and unconditionally calls `zeroize_bytearray(api_key_ba)` in `finally:`. `_scrub` (`lines 336-337`) runs `scrub_text(scrub_canary_secrets(...))` across `rendered_context`, `report_text`, `detail`, and `remediation_hint`.
   - Verified in `test_kan557_policy_ssrf_and_airgap_guards`, `test_kan557_key_zeroization_and_budget_reserve_settle_release`, `test_kan557_probe_provider_error_outcomes`, `test_kan557_harness_and_sandbox_guards`, and `test_kan557_service_helpers_and_kek_branches`.

4. **Module Layer & Schema Parity:**
   - `kanban/api/v1/agent_definitions.py:225-231` resolves `AgentValidationService` dynamically via `app.state.agent_validation_service` or `importlib.import_module("agent.validation.service")`, keeping `import-linter` contracts intact (`2 kept, 0 broken`).
   - Backend `AgentValidationResponse` (`agent_definitions.py:41-58`) and frontend `AgentValidationResponse` (`agentDefinitionsApi.ts:58-74`) match field-for-field across all 15 fields.

---

## 3. Frontend & Visual Screenshot Verification

1. **Strict Pass Gating & Lifecycle (`kanban/web/src/features/admin-agents/AgentValidationModal.tsx`):**
   - `isPass` (`lines 64-69`) strictly requires `result !== null && result.valid && canaryVerified && toolCallsCount === 1 && sessionKilledCleanly`. Unclean session termination or `tool_calls_count !== 1` forces `FAIL` badge styling even if `result.valid` were true.
   - Displays `Tool Calls: {toolCallsCount}/1`, `Canary: {Verified|Failed}`, `Session Termination: {Killed Cleanly|Unclean / Timed Out}`, conditional `validation-remediation-box` (`role="status"`), `Re-run Probe` button (`data-testid="rerun-validation-btn"`), and zero inline `style={{...}}` attributes.
   - `useEffect` (`lines 29-52`) passes `AbortController.signal` into `validateAgentDefinition(agent.id, { signal })` (`agentDefinitionsApi.ts:128-140`, `timeoutMs: 25000`, `api/client.ts:211-217`) and aborts on unmount or re-run.

2. **Live Playwright Screenshot Inspection (All 6 Captures in `docs/qa/KAN-557/screenshots/`):**
   - Generated via real temporary ASGI + PostgreSQL + loopback NDJSON Ollama streaming server (`scripts/run_kan557_screenshot_flow.py`, `scripts/capture_kan557_screenshots.mjs`).
   - `desktop-pass-light-1440x900.png`: Clean centered modal, green `PASS (Tool Call Verified)` badge, `Status: ok`, `Latency: 3.6 ms`, `Tokens: 56 in / 21 out`, single-row green pills (`Tool Calls: 1/1`, `Canary: Verified`, `Session Termination: Killed Cleanly`), dark `#111827` forensic report with `#10b981` output showing `[REDACTED_NONCE]`, and `Re-run Probe` + `Done` footer buttons.
   - `desktop-pass-dark-1440x900.png`: Crisp dark surfaces, legible dark-mode PASS badge and pills, distinct `#374151` border around the forensic report box, and properly contrasted footer buttons.
   - `desktop-fail-tool-not-called-light-1440x900.png`: Clear red `FAIL (Exit 2)` badge, `Status: failed`, `Tool Calls: 0/1`, `Canary: Failed`, `Session Termination: Unclean / Timed Out`, remediation callout displaying `Error Code: TOOL_NOT_CALLED` and guidance, and unclipped footer.
   - `tablet-landscape-1024x768.png` and `tablet-portrait-768x1024.png`: Balanced modal sizing and margins; portrait viewport cleanly stacks full-width `Re-run Probe` above `Done`.
   - `mobile-390x844.png`: Header wraps without colliding with close button, summary metrics left-align under status, pills wrap onto 2 clean rows, report text wraps inside box, and full-width stacked footer buttons remain completely inside the viewport.

---

## 4. Test & Static Check Evidence (`docs/qa/KAN-557/`)

- **`docs/qa/KAN-557/unit-test-results.txt`:**
  - Backend Pytest + OpenAPI: `54 passed in 245.23s` (`agent/validation/service.py` = `99%`, 395 stmts, 1 miss, 104 branches, 6 partial).
  - Backend Pre-Import-Hook-Safe Coverage: `39 passed in 44.13s` (`agent/validation/service.py` = `99%`, `kanban/api/v1/agent_definitions.py` = `98%`, combined `98%`).
  - Frontend Vitest Coverage (`AgentStudioPage.test.tsx`): `38 passed (38)` in `2.86s`, `100%` Stmts / `100%` Branch / `100%` Funcs / `100%` Lines on `AgentValidationModal.tsx` and `agentDefinitionsApi.ts`. *(Note: stderr shows a pre-existing React `act(...)` warning on an unrelated editor test `creating an agent with custom system_instructions_md...`; all 38 tests passed with 0 failures.)*
- **`docs/qa/KAN-557/build-check.txt`:**
  - `ruff check`: `All checks passed!`
  - `mypy`: `Success: no issues found in 4 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken.`
  - `no-dashes` check: exited cleanly (skipping pre-existing >5 MiB `docs/qa/KANBA-205/mcp-transcript.txt`).
  - Frontend: `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `tsc -b && vite build` (`767 modules transformed`, `built in 4.11s`) all passed with 0 errors/warnings.

---

## 5. Non-Blocking Observations (Informational Only)

1. In `agent/validation/service.py:604-614`, `execute_prepared` catches `Exception` to settle/release `BudgetEnforcer` reservations; an `asyncio.CancelledError` (`BaseException`, such as client disconnect) would bypass Phase 3 budget release. Shielding budget release in a `finally:` block on cancellation can be tracked as a minor hardening follow-up.
2. As noted in `ui-specialist-review.md`, `AgentValidationModal.tsx` can adopt `useBackdropDismiss` / `Escape` handling and replace `<label className="kb-form-label">` (`line 183`) above `<pre>` with a semantic caption in a future polish pass.

---

## 6. Final Certification

- **Grade:** A
- **Verdict:** READY
