# API Specialist Gate Review - KAN-557 ([KB-AGENT-VALIDATE-LIVE-API-UI])

- **Reviewer Persona:** Backend Architect (`backend-architect.md`)
- **Ticket:** `KAN-557` (`[KB-AGENT-VALIDATE-LIVE-API-UI]`)
- **Scope Audited (Read-Only):**
  - `agent/validation/service.py`
  - `kanban/api/v1/agent_definitions.py`
  - `kanban/web/src/features/admin-agents/agentDefinitionsApi.ts`
  - Supporting contracts inspected: `database/session.py`, `agent/budget.py`, `kanban/agents/service.py`, `kanban/security/validation_mcp_tokens.py`, `kanban/tests/agents/test_agent_definitions_api.py`
  - `docs/qa/KAN-557/unit-test-results.txt`, `docs/qa/KAN-557/build-check.txt`, `docs/qa/KAN-557/git-diff.patch`

---

## 1. Architecture & Security Checklist Verification

| Requirement | Implementation Evidence Verified | Status |
| :--- | :--- | :--- |
| **DB-lock-free 3-phase lifecycle** | `kanban/api/v1/agent_definitions.py` (`_run_agent_validation`, lines 235-266) + `agent/validation/service.py` (`prepare`, `execute_prepared`, `validate`): **Phase 1** resolves `AgentDefinition`, authorizes caller, validates provider/SSRF/air-gap, unwraps/zeroizes API key, reserves `VALIDATION_RESERVATION_TOKENS = 512`, and detaches plain `_PreparedProbe` dataclass before `_open_rls_session` exits (auto-committing via `RLSSessionFactory.session` in `database/session.py`). **Phase 2** (`_phase2_execute_probe`) executes external provider/CLI/runner probe with zero DB sessions/locks. **Phase 3** (`_phase3_settle_budget`) opens a fresh short RLS session via `session_opener` to settle or release the reservation. | **PASS** |
| **Cross-project IDOR & admin role checks (standard + `/admin` `:validate`)** | Standard routes (`POST /agent-definitions/{agent}:validate` and `/validate`, lines 356-371) and admin routes (`POST /admin/agent-definitions/{agent}:validate` and `/validate`, lines 439-454 under router-level `Depends(require_admin_aal2)`) both execute `_run_agent_validation` -> `AgentDefinitionService.get_by_ref` -> `_authorize_validation_caller` (lines 198-223): enforces `not caller.read_only` (`403 READ_ONLY_CREDENTIAL`), workspace isolation (`404` anti-enumeration), `CredentialBoundary.allows_project(agent_def.project_id)` and `allows_workspace(target_ws_id)` (`403 CREDENTIAL_SCOPE_VIOLATION`), and `AgentDefinitionService.require_admin_role(session, agent_def.project_id)` (`403 INSUFFICIENT_CAPABILITY`, verifying `PROJECT_ADMIN` / `WORKSPACE_ADMIN` / `SERVER_ADMIN` even if caller holds `PROJECT_ADMIN` in another project). | **PASS** |
| **`air_gap_mode` + SSRF / CIDR pinning** | `_is_air_gap_active` (`service.py` lines 420-436) honors `KANBAN_AIR_GAP_MODE`/`KB_AIR_GAP_MODE`, `app_state.settings.air_gap_mode`, and `WorkspaceSettings.air_gap_mode`. `_check_sdk_network_policy` (lines 871-929) enforces `AirGapGuard.check`, `validate_base_url`, and `resolve_and_pin(host, port, allowed_cidrs=..., resolver=...)` with `LOCAL_AND_PRIVATE_CIDRS` / `allowed_ollama_cidrs` blocking metadata (`OLLAMA_METADATA_DENIED`) and non-allowlisted egress (`AIR_GAP_EGRESS_DENIED`, `SSRF_BLOCKED`). | **PASS** |
| **`model_allowlist` enforcement** | `_prepare_in_app_sdk` (lines 1044-1062) verifies `target_model` is non-empty and in `config.model_allowlist`, failing closed with `MODEL_NOT_ALLOWLISTED` (`status="policy_violation"`). | **PASS** |
| **`bytearray` API key zeroization** | `_construct_sdk_provider` (lines 955-997) unwraps the envelope key into `api_key_ba: bytearray | None` via `AIProviderConfigService.unwrap_api_key` and unconditionally invokes `zeroize_bytearray(api_key_ba)` (`kanban/security/validation_mcp_tokens.py` lines 43-49) in a `finally:` block, paired with `_scrub` (`scrub_text(scrub_canary_secrets(...))`) on all output text fields. Verified in `test_kan557_key_zeroization_and_budget_reserve_settle_release`. | **PASS** |
| **`BudgetEnforcer` reserve / settle / release** | Phase 1 atomically reserves `VALIDATION_RESERVATION_TOKENS = 512` (`BudgetExceeded` -> `AI_BUDGET_EXCEEDED` `policy_violation`). Phase 3 (`_phase3_settle_budget`, lines 1179-1196) settles `prompt_tokens + completion_tokens` via `enforcer.settle(reservation, actual_tokens)` when a probe outcome returns, or releases the reservation via `enforcer.release(reservation)` on timeout/exception. | **PASS** |
| **`<= 20s` hard timeout cap** | `MAX_VALIDATION_TIMEOUT_MS = 20_000` (`service.py` line 89); clamped via `min(max(int(agent_def.timeout_ms), 1000), MAX_VALIDATION_TIMEOUT_MS)` (line 640) and enforced with `async with asyncio.timeout(timeout_s):` (line 1126), while `MAX_VALIDATION_TTL_SECONDS = 25` bounds ephemeral canary token TTL (`ttl_s = min(25.0, timeout_s + 2.0)`). Frontend `validateAgentDefinition` sets `timeoutMs: 25000` with `AbortSignal` support. | **PASS** |
| **OpenAPI & frontend TypeScript parity** | `AgentValidationResponse` in `kanban/api/v1/agent_definitions.py` (lines 41-58) and `AgentValidationResponse` in `kanban/web/src/features/admin-agents/agentDefinitionsApi.ts` (lines 58-74) match field-for-field across all 15 properties (`valid`, `exit_code`, `status`, `command`, `latency_ms`, `tokens_in`, `tokens_out`, `rendered_context`, `tool_trace`, `report_text`, `tool_calls_count`, `canary_verified`, `session_killed_cleanly`, `error_code`, `remediation_hint`), with `validateAgentDefinition` targeting `POST /api/v1/agent-definitions/{agent}:validate`. All 15 `test_export_openapi.py` checks passed. | **PASS** |
| **`import-linter` layer compliance** | `kanban/api/v1/agent_definitions.py` resolves `AgentValidationService` via `app.state.agent_validation_service` or dynamic `importlib.import_module("agent.validation.service")` (`lines 226-232`). `build-check.txt` confirms `Contracts: 2 kept, 0 broken` (`agent -> mcp -> kanban -> database`). | **PASS** |

*(Non-blocking hardening note: in `agent/validation/service.py` `execute_prepared` lines 578-588, `except Exception` catches `TimeoutError` and provider failures to trigger `_phase3_settle_budget`, whereas a client-disconnect `asyncio.CancelledError` (`BaseException`) would skip Phase 3 cleanup; wrapping Phase 3 in `finally:` or shielding `release(reservation)` on `BaseException` is a minor future improvement.)*

---

## 2. Observed Test & Build Verification (`docs/qa/KAN-557/`)

- **Backend Pytest + Coverage (`unit-test-results.txt`):**
  - `54 passed in 245.23s` across `test_workspace_project_ai_agents.py`, `test_agent_definitions_api.py`, and `test_export_openapi.py` (`agent/validation/service.py` 99% coverage: 395 stmts, 1 miss).
  - Pre-import-hook-safe coverage run: `39 passed in 44.13s` (`agent/validation/service.py` 99%, `kanban/api/v1/agent_definitions.py` 98%, combined 98%).
- **Frontend Vitest + Coverage (`unit-test-results.txt`):**
  - `src/features/admin-agents/__tests__/AgentStudioPage.test.tsx`: `38 passed (38)` in `2.86s`, 100% statements/branches/functions/lines on `ValidationModal.tsx` and `agentDefinitionsApi.ts`.
- **Static Checks & Web Build (`build-check.txt`):**
  - `ruff check`, `mypy` (4 source files, 0 issues), `import-linter` (2 contracts kept, 0 broken), `no-dashes` check (skipping pre-existing >5 MiB `docs/qa/KANBA-205/mcp-transcript.txt`), `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` (`4.11s`) all passed.

---

Verdict: APPROVED
