# KAN-557 Verification Packet (`[KB-AGENT-VALIDATE-LIVE-API-UI]`)

## Scope Summary
Implemented live, end-to-end canary tool-call agent validation across `agent/validation/`, `kanban/api/v1/agent_definitions.py`, and `kanban/web/src/features/admin-agents/`, replacing the hardcoded `_execute_agent_validation` stub with a 3-phase DB-lock-free validation service and strict UI verdict modal:

1. **DB-Lock-Free 3-Phase Validation Service (`agent/validation/service.py`, `agent/validation/__init__.py`):**
   - Placed `AgentValidationService`, `AgentValidationOutcome`, `PreparedValidationProbe`, `MAX_VALIDATION_TIMEOUT_MS = 20_000`, and `VALIDATION_RESERVATION_TOKENS = 512` cleanly inside `agent/validation/` to preserve the unidirectional `agent -> mcp -> kanban -> database` `import-linter` contract.
   - **Phase 1 (Short DB Read + Policy/SSRF/Budget Guards):** Re-validates persisted `cli_pipe` / `remote_runner` arguments against `CliPolicyError` (`BANNED_CLI_FLAG`), checks `remote_runner` pool connectivity (`RUNNER_OFFLINE`), resolves an enabled `AIProviderConfig` strictly scoped to `(workspace_id == agent_def.workspace_id) AND (project_id == agent_def.project_id OR project_id IS NULL)` (`PROVIDER_NOT_CONFIGURED`), verifies `agent_def.model_id` in `model_allowlist` (`MODEL_NOT_ALLOWLISTED`), enforces `AirGapGuard.check` (`AIR_GAP_EGRESS_DENIED`), validates SSRF/CIDR pinning via `validate_base_url` and `resolve_and_pin` (`OLLAMA_METADATA_DENIED` / `OLLAMA_CIDR_DENIED` / `SSRF_BLOCKED`), unwraps encrypted API keys into mutable `bytearray` buffers and zeroizes them in `finally`, and reserves `512` tokens via `BudgetEnforcer.reserve` (`AI_BUDGET_EXCEEDED`). Phase 1 exits and releases its DB session strictly before Phase 2 starts.
   - **Phase 2 (Isolated Bounded Probe Execution):** Enforces `effective_timeout_ms = min(agent_def.timeout_ms, 20000)`, pins `repo_access_mode = "none"` and `mcp_allowed_tools = ["kanban_validation_ping"]`, and executes `run_provider_canary_probe` (`in_app_sdk`), `run_cli_canary_probe` (`cli_pipe`), or `run_remote_runner_canary_probe` (`remote_runner`).
   - **Phase 3 (Scrubbing, Budget Settlement & Forensic Report):** Settles used tokens or releases reservations on timeout/failure, scrubs all `challenge_nonce` and `kb_agt_val_*` secrets from `rendered_context`, `tool_trace`, `report_text`, and error details, and emits `tool_calls_count`, `canary_verified`, `session_killed_cleanly`, `error_code`, and actionable `remediation_hint`.

2. **REST API Hardening & IDOR Prevention (`kanban/api/v1/agent_definitions.py`):**
   - Preserved all existing route paths and `operation_id`s (`admin_validate_agent_definition_colon`, `admin_validate_agent_definition_slash`, `validate_agent_definition_colon`, `validate_agent_definition_slash`) verified by `test_export_openapi.py`.
   - Resolved `AgentValidationService` dynamically via `request.app.state.agent_validation_service` or `importlib.import_module("agent.validation.service")`.
   - Added `_authorize_validation_caller` enforcing `not caller.read_only` (`READ_ONLY_CREDENTIAL`), workspace parity (`404`), `caller.credential_boundary.allows_project(agent_def.project_id)` (`CREDENTIAL_SCOPE_VIOLATION`), and `AgentDefinitionService.require_admin_role(session, agent_def.project_id)` on BOTH standard and `/admin` validate routes.
   - Extended `AgentValidationResponse` with `tool_calls_count`, `canary_verified`, `session_killed_cleanly`, `error_code`, and `remediation_hint`.

3. **Frontend Validation Modal & API Client (`kanban/web/src/api/client.ts`, `agentDefinitionsApi.ts`, `AgentValidationModal.tsx`, `agentStudio.css`):**
   - Threaded `AbortSignal` and `timeoutMs: 25000` into `validateAgentDefinition(agent, { signal })` so unmounting/closing aborts in-flight probes cleanly.
   - Updated modal copy to `kanban-agent validate-tool-call`, added **`Re-run Probe`** (`data-testid="rerun-validation-btn"`), enforced strict PASS badge gating (`result.valid && canary_verified && tool_calls_count === 1 && session_killed_cleanly`), added status pills (`Tool Calls: X/1`, `Canary: Verified/Failed`, `Session Termination`), and rendered remediation boxes (`data-testid="validation-remediation-box"`) with zero inline JSX `style={{...}}` attributes.

## Evidence Files in `docs/qa/KAN-557/`
- `build-check.txt`: `ruff check kanban/ agent/ mcp/` (`All checks passed!`), `mypy agent/validation/ kanban/api/v1/agent_definitions.py` (`Success: no issues found in 4 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken.`), `scripts.check_no_dashes --all` (exited `0`), and `pnpm --dir kanban/web typecheck && lint && build` (exited `0`).
- `unit-test-results.txt`:
  - Backend Pytest + OpenAPI: `54 passed in 245.23s`
  - Backend Coverage (`coverage run` pre-import-safe): `39 passed in 44.13s`, `agent/validation/service.py` = `99%` (395 stmts, 1 miss), `kanban/api/v1/agent_definitions.py` = `98%` (199 stmts, 2 miss), TOTAL = `98%`.
  - Frontend Vitest Coverage: `38 passed in 2.86s`, `AgentValidationModal.tsx` = `100%` Stmts/Branch/Funcs/Lines, `agentDefinitionsApi.ts` = `100%` Stmts/Branch/Funcs/Lines.
- `screenshots/`: 6 live Playwright captures against temporary Kanban ASGI + PostgreSQL + loopback NDJSON Ollama streaming server (`scripts/run_kan557_screenshot_flow.py` + `scripts/capture_kan557_screenshots.mjs`):
  - `desktop-pass-light-1440x900.png`
  - `desktop-pass-dark-1440x900.png`
  - `desktop-fail-tool-not-called-light-1440x900.png`
  - `tablet-landscape-1024x768.png`
  - `tablet-portrait-768x1024.png`
  - `mobile-390x844.png`
- `git-diff.patch` & `changed-files-manifest.txt`: Exact diff and file list for all 12 source/test/script files on `feat/kan-557`.
