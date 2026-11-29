# KAN-556 Reality Checker Report

- **Ticket**: `KAN-556` - `[KB-AGENT-CANARY-PROBE-CORE] Implement Single-Tool Canary Validator, Immediate Stream/Process Kill & kanban-agent validate-tool-call Across agent/ and mcp/`
- **Reality Checker Verdict**: **Grade: A** | **Status: READY**
- **Audit Mode**: Passive Clean-Room Forensic Audit (read-only)
- **Worktree**: `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-A-Engineer-for-KAN-556-Canary-Probe-Core-self-3706c585`

## Reality Check Validation

Inspected all target source files, test files, `docs/qa/KAN-556/git-diff.patch` (5654 lines across 31 files matching `changed-files-manifest.txt`), build/test logs, and dual specialist gate reviews:

1. **Canary Tool Schema, Validator & Orchestrators (`agent/validation/__init__.py`, `agent/validation/canary.py`):**
   - Verified `VALIDATION_CANARY_TOOL_NAME = "kanban_validation_ping"`, `$defs`-free `CANARY_TOOL_PARAMETERS_SCHEMA` (`additionalProperties: False`, required `echo_nonce` string length `16..128`, `probe_status` enum `["ready"]`), and strict Pydantic `CanaryPingArgs` (`frozen=True, extra="forbid"`).
   - Verified per-run 128-bit `secrets.token_urlsafe(16)` nonce generation, constant-time `hmac.compare_digest` checking, and deterministic error codes (`TOOL_NOT_CALLED`, `MULTIPLE_TOOLS_CALLED`, `WRONG_TOOL_CALLED`, `SCHEMA_INVALID`, `NONCE_MISMATCH`) in `validate_canary_tool_calls()`.
   - Verified `run_provider_canary_probe()`, `run_cli_canary_probe()`, and `run_remote_runner_canary_probe()` force `repo_access_mode = "none"`, `execution_mode = "validation_probe"`, and `mcp_allowed_tools = ["kanban_validation_ping"]`, inject zero workspace/ticket/repo data, scrub challenge nonces (`[REDACTED_NONCE]`) and `kb_agt_val_*` tokens, and revoke/destroy/zeroize ephemeral buffers in `finally`.

2. **Streaming Provider Probe & Early Abort (`agent/providers/`, `agent/testing/fixtures.py`):**
   - Verified `ToolCallRequest` (`max_output_tokens <= 256`, `num_ctx > max_output_tokens`), `EmittedToolCall`, `ToolProbeResult`, and `@runtime_checkable class ToolProbingProvider` in `agent/providers/base.py` (lines 395-453).
   - Verified streaming `probe_tool_call()` with early stream abort and `aclose()` in `OpenAIProvider` (`openai_provider.py` lines 551-714), `OllamaProvider` (`ollama.py` lines 670-845, including `await response.aread()` prior to `_handle_error_response` on streamed HTTP `>= 300`), and `GeminiProvider` (`gemini.py` lines 668-783), all mapping HTTP 400 tool-unsupported errors to `ProviderPolicyError(..., code="TOOL_CALLING_UNSUPPORTED")`.
   - Verified `ProviderRouter.probe_tool_call()` failover/residency/air-gap isolation (`agent/providers/router.py`) and `FixtureLLMProvider.probe_tool_call()` `{{challenge_nonce}}` substitution (`agent/testing/fixtures.py`).

3. **In-Memory Single-Use `kb_agt_val_*` Tokens & MCP Isolation (`kanban/security/`, `kanban/api/internal/mcp_introspect.py`, `mcp/`):**
   - Verified `ValidationProbeStore` in `kanban/security/validation_mcp_tokens.py` (lines 1-384): zero `database`/`mcp`/`agent` imports, `MAX_VALIDATION_TTL_SECONDS = 25`, `MAX_VALIDATION_CALLS = 1`, SHA-256-only digest storage with `hmac.compare_digest` lookup, `threading.Lock` atomicity, `UnicodeEncodeError` protection, thread/loop-safe `_signal_event()`, and `zeroize_bytearray()`.
   - Verified `agt_val` redaction in `kanban/security/scrubber.py` and DB-free `kb_agt_val_*` routing in `kanban/security/mcp_keys.py` and `kanban/api/internal/mcp_introspect.py`.
   - Verified `mcp/auth.py` restricts `RESERVED_VALIDATION_PREFIX` (`kb_agt_val_`) exclusively to `Surface.AGENT` (returning `403 SURFACE_KEY_MISMATCH` on `/mcp/docs` and `/mcp/admin`), handles non-ASCII bearer strings with `401`, bypasses `IntrospectionCache`, and pins `token_kind="validation"`, `aal_level=1`, `capability_mask=1`, `read_only=True`, and `allowed_tools=frozenset({"kanban_validation_ping"})`.
   - Verified `mcp/protocol.py` ignores `x-kb-aal-level` and `x-kb-scopes` escalation headers for validation contexts, short-circuits `tools/list` to return solely `KANBAN_VALIDATION_PING_SPEC`, and enforces single-call consumption in `_handle_validation_tools_call()` with structured `VALIDATION_TOOL_FORBIDDEN`, `VALIDATION_CALL_CAP_EXCEEDED`, `TOKEN_EXPIRED_OR_REVOKED`, and `VALIDATION_FAILED` responses.

4. **Immediate Process/Job Cancellation & CLI (`agent/runners/cli_pipe.py`, `agent/harnesses/remote_runner.py`, `agent/remote_runner/executor.py`, `kanban/runners/hub.py`, `agent/cli_commands/validate_tool_call.py`):**
   - Verified `NsjailCLISubprocessRunner` passes `--env KANBAN_EPHEMERAL_MCP_TOKEN` without `=value`, uses a single `asyncio.timeout`, executes `os.killpg(pgid, signal.SIGKILL)` on `TimeoutError`, `asyncio.CancelledError`, and `finally`, and races `self.runner.run()` against `stop_event.wait()` (`FIRST_COMPLETED`).
   - Verified `RemoteRunnerHarness.run()` rejects missing `workspace_id` for `validation_probe`, forces `repo_access_mode="none"`, cancels jobs immediately via `hub.cancel_job(job_id, reason="validation_canary_satisfied")`, `RunnerJobExecutor` forces `repo_access_mode="none"`, and `RunnerWssHub` shields `job.cancel` frame writes with `asyncio.shield(...)`.
   - Verified `kanban-agent validate-tool-call` registration in `agent/cli.py`, implementation in `agent/cli_commands/validate_tool_call.py`, and module documentation in `agent/GEMINI.md`.

## QA, Test, Build & Dual Specialist Gate Evidence

- `docs/qa/KAN-556/unit-test-results.txt`: `353 passed in 16.72s` with `97%` combined coverage across `agent/cli_commands/validate_tool_call.py` (`96%`), `agent/validation/__init__.py` (`100%`), `agent/validation/canary.py` (`98%`), and `kanban/security/validation_mcp_tokens.py` (`98%`), plus sample `validate-tool-call` PASS (exit `0`, 4-section text report with `[REDACTED_NONCE]`) and FAIL (`TOOL_NOT_CALLED`, exit `2`, JSON report) runs.
- `docs/qa/KAN-556/build-check.txt`: `ruff check` (`All checks passed!`), `mypy` (`Success: no issues found in 288 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken.`), and `scripts.check_no_dashes --all` exited cleanly.
- `docs/qa/KAN-556/api-specialist-review.md`: `Verdict: APPROVED` by Backend Architect.
- `docs/qa/KAN-556/ui-specialist-review.md`: `Verdict: APPROVED` by UI/UX & CLI Specialist (`screenshots/`: `N/A - Pure Backend Runtime, MCP & CLI Ticket`).
- `docs/qa/KAN-556/changed-files-manifest.txt` and `docs/qa/KAN-556/message-to-reality-checker.md`: Complete and consistent with `git-diff.patch`.

## Realistic Quality Certification

- **Overall Quality Rating**: `A`
- **Design Implementation Level**: `Good` (strict clean-room tool-call isolation, immediate stream/SIGKILL/job cancellation, unidirectional import-linter boundaries kept, >=95% coverage)
- **Production Readiness**: `READY`
