# API and Backend Specialist Gate Review - KAN-892 (`[KB-GATE-60M-02]`)

- **Ticket:** `KAN-892` (`[KB-GATE-60M-02] Remove 120s Ephemeral MCP Token Hard Cap for Long-Running Gates`)
- **Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Reviewed Commit:** `b13cfd64db29fff5cd23c643242a64588be044be`
- **Worktree Inspected:** `swarm-b-892-7c47a684`

---

## 1. Ephemeral Token Ceiling, PostgreSQL Schema Parity, and Downgrade Safety

- **Inspected Files:** `kanban/security/ephemeral_mcp_tokens.py:52-58`, `kanban/security/lemmas/attenuation.py:42-48`, `245-252`, `database/models/mcp_ephemeral_token.py:49-53`, `database/migrations/sql/p6_66_ephemeral_mcp_token_ttl_3600s.{up,down}.sql`, and `database/tests/migrations/test_p6_66_ephemeral_mcp_token_ttl_3600s_migration.py`.
- **Findings:**
  - `MAX_EPHEMERAL_TTL_SECONDS` is raised to `3600` (`60` minutes) and `MAX_EPHEMERAL_TTL_NS` is raised to `3_600_000_000_000` (`AMEP_I5` error text updated to `"Ephemeral token TTL exceeds maximum 3600 seconds."`), while keeping default `ttl_seconds: int = 120` on `mint_ephemeral_token` and `renew_ephemeral_token` for backward compatibility.
  - `McpEphemeralToken` ORM `CheckConstraint` (`mcp_ephemeral_tokens_ttl_check`) and `p6_66_ephemeral_mcp_token_ttl_3600s.up.sql` match column-for-column (`expires_at > created_at AND expires_at <= created_at + interval '3600 seconds'`), cleanly dropping both the legacy unnamed Postgres table constraint (`mcp_ephemeral_tokens_check1`) and `mcp_ephemeral_tokens_ttl_check`.
  - `p6_66_ephemeral_mcp_token_ttl_3600s.down.sql` clamps existing rows with `expires_at > created_at + interval '120 seconds'` prior to restoring the `120 seconds` constraint, verified across `upgrade -> downgrade -> upgrade` in `MigrationHarness`.

## 2. AMEP `I1..I6` Confinement, Deadline Bounding, and Renewal Integrity

- **Inspected Lines:** `kanban/security/ephemeral_mcp_tokens.py:89-403`, `417-588`, `663-845`.
- **Findings:**
  - **Read-Only Surface and Tool Confinement Preserved (`AMEP_I3` / `AMEP_I4`):** Ephemeral tokens remain strictly restricted to `Capability.VIEW`, `agent` and `docs` surfaces (`admin` rejected with `SURFACE_KEY_MISMATCH`), `1..4` read-only tools in `ALLOWED_EPHEMERAL_TOOLS`, and `max_calls <= 25`.
  - **Execution Deadline and Parent Expiry Bound (`AMEP_I5`):** `_verify_active_execution_binding()` extracts the active running `workflow_hook_invocations.deadline_at` (with `output_json->>'deadline_at'` fallback). Both `mint_ephemeral_token()` and `renew_ephemeral_token()` reject already-expired execution deadlines fail-closed (`422 INVALID_EXPIRATION`), clamp `expires_at <= min(created_at + 3600s, execution_deadline)`, and pass `execution_deadline`, `issued_at_utc=created_at`, and `parent_step` into `_enforce_ephemeral_attenuation_or_raise()` (`403 DELEGATION_ATTENUATION_VIOLATION` when exceeding parent expiry).
  - **Fail-Closed Validation and `calls_used` Preservation (`AMEP_I6`):** Both `mint_ephemeral_token()` and `renew_ephemeral_token()` explicitly reject `bool` values (`isinstance(raw_ttl, bool)`), `<= 0`, and `> 3600` with RFC 7807 `422 INVALID_EXPIRATION`. `renew_ephemeral_token()` re-verifies active execution status (`running_sync` / `pending_async`), active `USER`/`AGENT` principals (`401 DELEGATION_CHAIN_REVOKED` when disabled), non-revoked/non-expired token state under `SELECT ... FOR UPDATE`, and updates only `expires_at` without resetting `calls_used` (verified under `kanban_app` `FORCE ROW LEVEL SECURITY`).

## 3. Internal Service Endpoint Security (`kanban/api/internal/mcp_ephemeral.py`)

- **Inspected Lines:** `kanban/api/internal/mcp_ephemeral.py:54-73`, `150-174`.
- **Findings:**
  - `POST /internal/v1/mcp/ephemeral-tokens/renew` is protected by `Depends(verify_mint_service_principal)`, enforcing cryptographic internal service authentication admitting only `agent-runtime` and `kanban-api` (`401` unauthenticated, `403 FORBIDDEN` for `mcp-gateway`).
  - `RenewEphemeralTokenRequest` delegates integer range validation to `renew_ephemeral_token()`, preserving RFC 7807 `422` `code = "INVALID_EXPIRATION"` parity with `/internal/v1/mcp/ephemeral-tokens`.

## 4. Runner TTL Alignment, Heartbeat Renewal, and Shielded Exit Revocation (`agent/gates/runner.py`)

- **Inspected Lines:** `agent/gates/runner.py:140-151`, `325-395`, `785-871`, `1525-1589`, `1642-1648`.
- **Findings:**
  - `resolve_ephemeral_gate_ttl_seconds(timeout_ms)` safely handles `None`, `bool`, `NaN`/`Inf`, non-positive, and sub-second inputs, aligning ephemeral TTL to `min(3600, max(1, ceil(timeout_ms / 1000.0)))`.
  - `attest_gate_dispatch_attenuation()` scales `step0` and `bounded_timeout_ns` cleanly to `MAX_EPHEMERAL_TTL_NS` (`3600s`) while rejecting `> 3600s` overrides with a `COUNTEREXAMPLE` proof receipt (`AMEP_I5`).
  - `GateWorkerRunner.poll_once()` mints an execution-bound token before dispatch, renews it alongside the worker lease inside `_heartbeat_lease()`, cancels and awaits `heartbeat_task` first inside `finally` (eliminating renew-after-revoke races), and executes `await asyncio.shield(self._revoke_execution_ephemeral_tokens_safe(exec_id))` across normal completion, `TimeoutError`, `asyncio.CancelledError`, and unhandled harness exceptions, scrubbing any warning message via `scrub_text()`.

## 5. Test Coverage, Formal Lemma Proofs, and Static Verification

- **Unit, RLS, and Runner Suites (`docs/qa/KAN-892/unit-test-results.txt`):** `134 passed` with `96%` aggregate coverage across all 5 touched runtime modules (`95%` `agent/gates/runner.py`, `100%` `database/models/mcp_ephemeral_token.py`, `97%` `kanban/api/internal/mcp_ephemeral.py`, `95%` `kanban/security/ephemeral_mcp_tokens.py`, `100%` `kanban/security/lemmas/attenuation.py`).
- **Static Analysis, Migrations, and Lemma Verification (`docs/qa/KAN-892/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy`, `lint-imports` (`2 kept, 0 broken`), `kanban-ctl db check-migrations`, `kanban-agent validate-lemmas` (`32/32 PROVEN`, `23/23` canaries killed, `512` DRT samples with `0` mismatches), and `scripts.check_no_dashes --all` all passed with exit code `0`.

Verdict: APPROVED
