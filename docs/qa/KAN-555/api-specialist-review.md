# API Specialist Gate Roll-Up Review - KAN-555 ([EPIC][KB-AGENT-LIVE-TOOL-VALIDATION])

- **Reviewer Persona:** Backend Architect (`backend-architect.md`)
- **Epic:** `KAN-555` (`[EPIC][KB-AGENT-LIVE-TOOL-VALIDATION]`)
- **Merged Child Tickets Reviewed:** `KAN-556` (`[KB-AGENT-CANARY-PROBE-CORE]`), `KAN-557` (`[KB-AGENT-VALIDATE-LIVE-API-UI]`)
- **Scope Audited (Read-Only on `main`):**
  - `agent/validation/canary.py`
  - `agent/validation/service.py`
  - `kanban/api/v1/agent_definitions.py`
  - `kanban/security/validation_mcp_tokens.py`
  - `mcp/auth.py`
  - `mcp/protocol.py`
  - `docs/qa/KAN-555/unit-test-results.txt`, `docs/qa/KAN-555/build-check.txt`, `docs/qa/KAN-555/message-to-reality-checker.md`

---

## 1. End-to-End Epic Architecture & Security Verification

### A. Canary Probe Core & Single-Tool MCP Isolation (`KAN-556`)
- **Strict Canary Contract (`agent/validation/canary.py`):**
  - Defines `$defs`-free `CANARY_TOOL_PARAMETERS_SCHEMA` (`kanban_validation_ping` requiring `echo_nonce` 16..128 chars, `probe_status='ready'`, `additionalProperties=False`).
  - `validate_canary_tool_calls` enforces single-call semantics (`TOOL_NOT_CALLED`, `MULTIPLE_TOOLS_CALLED`, `WRONG_TOOL_CALLED`, `SCHEMA_INVALID`) and constant-time nonce validation (`hmac.compare_digest` -> `NONCE_MISMATCH`).
  - `run_cli_canary_probe` and `run_remote_runner_canary_probe` force `repo_access_mode="none"`, `execution_mode="validation_probe"`, `mcp_allowed_tools=["kanban_validation_ping"]`, pass `stop_event=record.result_event` for immediate kill/cancel upon tool receipt, and unconditionally revoke tokens, destroy contexts, and zeroize token bytearrays in `finally:`.
- **Single-Use In-Memory Token Custody (`kanban/security/validation_mcp_tokens.py`):**
  - `ValidationProbeStore` mints `kb_agt_val_*` tokens into mutable `bytearray` buffers bounded to `MAX_VALIDATION_TTL_SECONDS = 25` and `MAX_VALIDATION_CALLS = 1`, stores SHA-256 digests (`hmac.compare_digest`), atomically consumes and revokes on first call in `consume_and_record`, signals `result_event` safely across event loops/threads, and exposes `zeroize_bytearray`.
- **MCP Auth & Protocol Hardening (`mcp/auth.py`, `mcp/protocol.py`):**
  - `McpAuthMiddleware` restricts `RESERVED_VALIDATION_PREFIX` (`kb_agt_val_`) strictly to `Surface.AGENT` (`403 SURFACE_KEY_MISMATCH` on `/mcp/docs` and `/mcp/admin`), bypasses the 15s `IntrospectionCache`, and assigns `token_kind="validation"` with `["agent:read"]`.
  - `McpProtocolHandler._handle_tools_list` exposes only `KANBAN_VALIDATION_PING_SPEC` for `token_kind == "validation"`, and `_handle_tools_call` routes to `_handle_validation_tools_call` for atomic in-memory consumption (`VALIDATION_TOOL_FORBIDDEN`, `VALIDATION_CALL_CAP_EXCEEDED`, `TOKEN_EXPIRED_OR_REVOKED`) without touching PostgreSQL.

### B. Live 3-Phase Validation API & Security Enforcement (`KAN-557`)
- **DB-Lock-Free 3-Phase Execution (`agent/validation/service.py`, `kanban/api/v1/agent_definitions.py`):**
  - **Phase 1** (`_open_rls_session` + `AgentValidationService.prepare`): resolves `AgentDefinition`, checks caller authorization, enforces `model_allowlist`, `air_gap_mode`, and SSRF/CIDR `resolve_and_pin`, unwraps/zeroizes API key `bytearray`, reserves `VALIDATION_RESERVATION_TOKENS = 512` via `BudgetEnforcer`, and exits the DB session before external I/O.
  - **Phase 2** (`_phase2_execute_probe`): executes provider/CLI/runner probe with zero DB sessions/locks under `asyncio.timeout` capped at `MAX_VALIDATION_TIMEOUT_MS = 20_000`.
  - **Phase 3** (`_phase3_settle_budget`): opens a fresh short RLS session to settle consumed tokens or release the reservation on timeout/error.
- **Authorization & Layer Compliance (`kanban/api/v1/agent_definitions.py`):**
  - Both standard (`/agent-definitions/{agent}:validate`) and AAL2-gated admin (`/admin/agent-definitions/{agent}:validate`) endpoints enforce `_authorize_validation_caller` (non-read-only, workspace match, `CredentialBoundary` workspace/project allowlists, and `AgentDefinitionService.require_admin_role`), resolving `AgentValidationService` via `importlib` to preserve `import-linter` boundaries.

---

## 2. Observed Epic Roll-Up Verification (`docs/qa/KAN-555/`)

- **Unit Tests & Coverage (`unit-test-results.txt`):**
  - `KAN-556` Pytest: `353 passed in 16.72s` (`validate_tool_call.py` 96%, `validation/__init__.py` 100%, `canary.py` 98%, `validation_mcp_tokens.py` 98%; combined 97%), plus CLI `PASS` and `FAIL` (`CLI_FAIL_EXIT=2`) samples.
  - `KAN-557` Pytest: `54 passed in 245.23s` (`agent/validation/service.py` 99%), plus pre-import-hook-safe run `39 passed in 44.13s` (`service.py` 99%, `agent_definitions.py` 98%; combined 98%).
  - `KAN-557` Vitest: `38 passed` in `2.86s` (`ValidationModal.tsx` 100%, `agentDefinitionsApi.ts` 100%).
- **Static Checks & Build (`build-check.txt`):**
  - `ruff check`, `mypy` (288 source files and 4 source files, 0 issues), `import-linter` (`Contracts: 2 kept, 0 broken`), `no-dashes` check (skipping pre-existing >5 MiB `docs/qa/KANBA-205/mcp-transcript.txt`), `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` (`4.11s`) all passed.

---

Verdict: APPROVED
