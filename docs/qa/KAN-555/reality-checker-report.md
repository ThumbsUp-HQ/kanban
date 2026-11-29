# Reality Checker Forensic QA Roll-Up Report - KAN-555

- **Epic:** `KAN-555` (`[EPIC][KB-AGENT-LIVE-TOOL-VALIDATION] Validate Registered Agents via Isolated Single-Tool Canary Probe, Validator & Immediate Kill`)
- **Merged Child Tickets Audited:**
  - `KAN-556` (`[KB-AGENT-CANARY-PROBE-CORE]`) - Grade A `READY` (`docs/qa/KAN-556/reality-checker-report.md`)
  - `KAN-557` (`[KB-AGENT-VALIDATE-LIVE-API-UI]`) - Grade A `READY` (`docs/qa/KAN-557/reality-checker-report.md`)
- **Audit Mode:** Passive Clean-Room Forensic Verification (Read-Only on `/home/adamoutler/kanban`)
- **Specialist Gates Checked:**
  - `docs/qa/KAN-555/api-specialist-review.md`: `Verdict: APPROVED` (Backend Architect)
  - `docs/qa/KAN-555/ui-specialist-review.md`: `Verdict: APPROVED` (UX Architect / UI Specialist)
- **Overall Quality Rating:** `A`
- **Production Readiness:** `READY`

---

## 1. Reality Check Validation & Cross-Verification

All core implementation files, security boundaries, diff/manifest records, test/build logs, specialist reviews, and Playwright screenshot captures in `docs/qa/KAN-555/` were independently inspected on disk:

1. **Manifest & Diff Reconciliation:**
   - `docs/qa/KAN-555/changed-files-manifest.txt` contains 56 entries combining `KAN-556` (31 files) and `KAN-557` (25 files), aligning with `docs/qa/KAN-555/git-diff.patch` (10,473 lines).
   - `docs/qa/KAN-555/message-to-reality-checker.md` accurately summarizes the merged scope and verification evidence.

2. **Canary Tool-Call Probe Core & Immediate Kill (`agent/validation/canary.py`, `agent/runners/cli_pipe.py`, `agent/cli_commands/validate_tool_call.py`):**
   - `agent/validation/canary.py` defines `VALIDATION_CANARY_TOOL_NAME = "kanban_validation_ping"`, `$defs`-free `CANARY_TOOL_PARAMETERS_SCHEMA` (`additionalProperties: False`, required `echo_nonce` 16..128 chars, `probe_status` enum `["ready"]`), and strict `CanaryPingArgs` (`frozen=True, extra="forbid"`).
   - `generate_challenge_nonce()` mints a per-run 128-bit `secrets.token_urlsafe(16)` nonce; `validate_canary_tool_calls()` enforces single-call semantics (`TOOL_NOT_CALLED`, `MULTIPLE_TOOLS_CALLED`, `WRONG_TOOL_CALLED`, `SCHEMA_INVALID`) and constant-time `hmac.compare_digest` verification (`NONCE_MISMATCH`).
   - `run_provider_canary_probe()` bounds `max_output_tokens <= 256` and captures `aborted_early` and `route_trace`.
   - `run_cli_canary_probe()` and `run_remote_runner_canary_probe()` force `repo_access_mode="none"`, `execution_mode="validation_probe"`, and `mcp_allowed_tools=["kanban_validation_ping"]`, pass `stop_event=record.result_event`, and unconditionally call `probe_store.revoke(record.token_sha256)`, `ctx.destroy()`, and `zeroize_bytearray(token_ba)` in `finally:`.
   - `agent/runners/cli_pipe.py` passes `--env KANBAN_EPHEMERAL_MCP_TOKEN` without `=value`, races `run_task` against `stop_event.wait()` (`FIRST_COMPLETED`), cancels `run_task` immediately on signal, and kills the process group via `os.killpg(pgid, signal.SIGKILL)` on timeout, cancellation, and `finally:`.

3. **In-Memory Single-Use `kb_agt_val_*` Tokens & MCP Isolation (`kanban/security/validation_mcp_tokens.py`, `kanban/api/internal/mcp_introspect.py`, `kanban/security/mcp_keys.py`, `kanban/security/scrubber.py`, `mcp/auth.py`, `mcp/protocol.py`):**
   - `ValidationProbeStore` (`kanban/security/validation_mcp_tokens.py`) stores SHA-256 digests only (`hmac.compare_digest` lookup), enforces `MAX_VALIDATION_TTL_SECONDS = 25` and `MAX_VALIDATION_CALLS = 1`, guards with `threading.Lock`, rejects non-ASCII tokens (`INVALID_TOKEN`), rejects non-`agent` surfaces (`SURFACE_KEY_MISMATCH`), atomically consumes and revokes on first call in `consume_and_record`, and signals `result_event` across loops/threads via `_signal_event`.
   - `kanban/security/scrubber.py` redacts `kb_agt_val_*` keys via `_RE_KANBAN_KEY`; `kanban/security/mcp_keys.py` and `kanban/api/internal/mcp_introspect.py` route `kb_agt_val_*` tokens strictly through in-memory `ValidationProbeStore` without touching PostgreSQL.
   - `mcp/auth.py` restricts `RESERVED_VALIDATION_PREFIX` (`kb_agt_val_`) exclusively to `Surface.AGENT` (`403 SURFACE_KEY_MISMATCH` on `/mcp/docs` and `/mcp/admin`), bypasses the 15s `IntrospectionCache`, and pins `token_kind="validation"`, `scopes={"agent:read"}`, `allowed_tools={"kanban_validation_ping"}`, `aal_level=1`, `capability_mask=1`, and `read_only=True`.
   - `mcp/protocol.py` ignores header escalation for validation contexts, short-circuits `tools/list` to return solely `KANBAN_VALIDATION_PING_SPEC`, and routes `tools/call` to `_handle_validation_tools_call()` with structured `VALIDATION_CALL_CAP_EXCEEDED`, `VALIDATION_TOOL_FORBIDDEN`, `TOKEN_EXPIRED_OR_REVOKED`, and `VALIDATION_FAILED` responses.

4. **3-Phase DB-Lock-Free Service & Hardened API Routes (`agent/validation/service.py`, `kanban/api/v1/agent_definitions.py`):**
   - `AgentValidationService` (`agent/validation/service.py`) executes Phase 1 (`prepare`) under a short RLS session, checking `validate_cli_args` (`cli_pipe`/`remote_runner`), `hub.evict_stale_runners()` + `hub.get_pool_runners(...)` (`RUNNER_OFFLINE`), `AIProviderConfig` lookup, `model_allowlist` (`MODEL_NOT_ALLOWLISTED`), `_is_air_gap_active` + `_check_sdk_network_policy` (`AirGapGuard.check`, `validate_base_url`, `resolve_and_pin`), `bytearray` key unwrapping with unconditional `zeroize_bytearray(api_key_ba)` in `finally:`, and `BudgetEnforcer.reserve(..., estimate_tokens=512)` into an ORM-free `_PreparedProbe`.
   - Phase 2 (`execute_prepared` -> `_phase2_execute_probe`) runs outside any DB session under `asyncio.timeout` capped at `MAX_VALIDATION_TIMEOUT_MS = 20_000`.
   - Phase 3 (`_phase3_settle_budget`) opens a fresh short RLS session to settle `prompt_tokens + completion_tokens` or release the reservation on failure.
   - `kanban/api/v1/agent_definitions.py` exposes both standard (`/agent-definitions/{agent}:validate` and `/validate`) and AAL2-gated admin (`/admin/agent-definitions/{agent}:validate` and `/validate` with `Depends(require_admin_aal2)`) endpoints, enforcing `_authorize_validation_caller` (`READ_ONLY_CREDENTIAL`, workspace parity 404, `credential_boundary.allows_project`, and `AgentDefinitionService.require_admin_role`) and loading `AgentValidationService` dynamically via `importlib.import_module("agent.validation.service")` to keep `import-linter` contracts intact.

5. **Frontend Strict Telemetry Gating & Visual Evidence (`kanban/web/src/features/admin-agents/AgentValidationModal.tsx`, `agentDefinitionsApi.ts`, `agentStudio.css`, `docs/qa/KAN-555/screenshots/`):**
   - `AgentValidationModal.tsx` enforces `isPass = result !== null && result.valid && canaryVerified && toolCallsCount === 1 && sessionKilledCleanly`, cancels in-flight probes on unmount/re-run via `AbortController`, displays `Tool Calls: {n}/1`, `Canary: Verified|Failed`, `Session Termination: Killed Cleanly|Unclean / Timed Out`, conditional `role="status"` remediation callout, and 4-section scrubbed report with zero inline styles.
   - `AgentValidationResponse` in `agentDefinitionsApi.ts` matches backend `AgentValidationResponse` across all 15 fields.
   - Direct inspection of all 6 Playwright captures in `docs/qa/KAN-555/screenshots/`:
     - `desktop-pass-light-1440x900.png`: Centered light modal, `✓ PASS (Tool Call Verified)`, `Status: ok`, `Latency: 3.6 ms`, `Tokens: 56 in / 21 out`, 3 green pills on one row, dark report box showing `[REDACTED_NONCE]` and `Calls: 1; Tools: kanban_validation_ping`, unclipped `Re-run Probe` and `Done` footer buttons.
     - `desktop-pass-dark-1440x900.png`: Dark theme surfaces (`Latency: 3.2 ms`), high-contrast green PASS badge/pills, distinct `#374151` report border, and legible footer buttons.
     - `desktop-fail-tool-not-called-light-1440x900.png`: Red `✗ FAIL (Exit 2)`, `Status: failed`, `Latency: 2.3 ms`, `Tokens: 42 in / 14 out`, red pills (`Tool Calls: 0/1`, `Canary: Failed`, `Session Termination: Unclean / Timed Out`), remediation callout (`Error Code: TOOL_NOT_CALLED`), and `⛔`-prefixed report box with zero clipping.
     - `tablet-landscape-1024x768.png`: Clean fit inside 1024x768 with single-row pills and right-aligned footer buttons.
     - `tablet-portrait-768x1024.png`: Clean margins, single-row pills, and full-width stacked `Re-run Probe` above `Done`.
     - `mobile-390x844.png`: Header wraps without colliding with `✕`, metrics left-align below status, pills wrap onto 2 clean rows, report text wraps inside the box without horizontal overflow, and full-width stacked footer buttons fit cleanly in viewport.

---

## 2. Automated Test & Static Gate Evidence (`docs/qa/KAN-555/`)

- **`docs/qa/KAN-555/unit-test-results.txt`:**
  - `KAN-556` Pytest + Coverage: `353 passed in 16.72s`, `97%` combined coverage (`agent/cli_commands/validate_tool_call.py` 96%, `agent/validation/__init__.py` 100%, `agent/validation/canary.py` 98%, `kanban/security/validation_mcp_tokens.py` 98%).
  - CLI verification samples: `PASS` (`exit 0`, 4-section text report with `[REDACTED_NONCE]`) and `FAIL` (`TOOL_NOT_CALLED`, `CLI_FAIL_EXIT=2`, JSON schema report).
  - `KAN-557` Backend Pytest + OpenAPI: `54 passed in 245.23s` (`agent/validation/service.py` 99%).
  - `KAN-557` Pre-Import-Hook-Safe Coverage Run: `39 passed in 44.13s` (`agent/validation/service.py` 99%, `kanban/api/v1/agent_definitions.py` 98%, combined 98%).
  - `KAN-557` Frontend Vitest + Coverage (`AgentStudioPage.test.tsx`): `38 passed (38)` in `2.86s`, `100%` Stmts / `100%` Branch / `100%` Funcs / `100%` Lines on `AgentValidationModal.tsx` and `agentDefinitionsApi.ts` (note: pre-existing React `act(...)` warning emitted on an unrelated `AgentDefinitionEditorContent` test; 0 failures).
- **`docs/qa/KAN-555/build-check.txt`:**
  - `ruff check`: `All checks passed!`
  - `mypy`: `Success: no issues found in 288 source files` and `Success: no issues found in 4 source files`.
  - `import-linter`: `Contracts: 2 kept, 0 broken.`
  - `no-dashes` check: exited cleanly (skipping pre-existing >5 MiB `docs/qa/KANBA-205/mcp-transcript.txt`).
  - Frontend: `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `tsc -b && vite build` (`767 modules transformed`, `built in 4.11s`).

---

## 3. Non-Blocking Observations (Informational Only)

1. In `agent/validation/service.py` (lines 572-583), `execute_prepared` catches `Exception` before calling `_phase3_settle_budget`; an `asyncio.CancelledError` (`BaseException`, e.g., on client disconnect) would skip Phase 3 reservation release unless guarded in a shielded `finally:` block.
2. As noted in `ui-specialist-review.md`, `AgentValidationModal.tsx` can add `Escape` / backdrop dismissal and replace `<label className="kb-form-label">` above `<pre>` (line 183) with a semantic caption in a future polish pass.

---

## 4. Final Epic Certification

- **Overall Quality Rating:** `A`
- **Design Implementation Level:** `Excellent` (isolated zero-workspace canary probe, immediate stream/SIGKILL/job cancellation, DB-lock-free 3-phase service, unidirectional `import-linter` contracts kept, >=96% backend / 100% frontend coverage)
- **Production Readiness:** `READY`
