# KAN-556 Verification Packet (`[KB-AGENT-CANARY-PROBE-CORE]`)

## Scope Summary
Implemented the zero-workspace-data canary tool-call probe core across `agent/`, `mcp/`, and `kanban/`:

1. **Canary Validation Core (`agent/validation/__init__.py`, `agent/validation/canary.py`):**
   - Defined `VALIDATION_CANARY_TOOL_NAME = "kanban_validation_ping"`, strict `$defs`-free `CANARY_TOOL_PARAMETERS_SCHEMA` (`additionalProperties: false`, required `echo_nonce` 16..128 chars, `probe_status` enum `["ready"]`), and strict Pydantic `CanaryPingArgs`.
   - Generates per-run 128-bit `challenge_nonce = secrets.token_urlsafe(16)` and minimal zero-workspace prompts/contexts (`repo_access_mode = "none"`).
   - `validate_canary_tool_calls` enforces single call, tool name, schema, and constant-time `hmac.compare_digest` nonce verification returning deterministic codes (`TOOL_NOT_CALLED`, `MULTIPLE_TOOLS_CALLED`, `WRONG_TOOL_CALLED`, `SCHEMA_INVALID`, `NONCE_MISMATCH`).

2. **Streaming Provider Probe & Early Abort (`agent/providers/`, `agent/testing/fixtures.py`):**
   - Added `ToolCallRequest`, `EmittedToolCall`, `ToolProbeResult`, and `@runtime_checkable class ToolProbingProvider` in `agent/providers/base.py` (leaving `ToolCallingProvider.chat_turn` untouched) and wired `ProviderRouter.probe_tool_call`.
   - Implemented streaming `probe_tool_call` with immediate stream close (`aborted_early=True`, `max_output_tokens <= 256`) and HTTP 400 tool-unsupported mapping (`ProviderPolicyError`, `TOOL_CALLING_UNSUPPORTED`) in `OpenAIProvider`, `OllamaProvider` (including `await response.aread()` before `_handle_error_response` on streamed error statuses), and `GeminiProvider`.
   - Implemented `FixtureLLMProvider.probe_tool_call` with `{{challenge_nonce}}` substitution.

3. **In-Memory Single-Use `kb_agt_val_*` Validation Tokens (`kanban/security/validation_mcp_tokens.py`, `mcp/`, `kanban/`):**
   - Created `ValidationProbeStore` with zero `database`/`mcp`/`agent` imports, `threading.Lock` concurrency protection, SHA-256-only digest storage, `hmac.compare_digest` verification, `ttl_s <= 25`, `max_calls = 1`, `bytearray` zeroization, and `UnicodeEncodeError` protection.
   - Added `agt_val` before `agt` in `kanban/security/scrubber.py`.
   - Wired `kb_agt_val_` in `kanban/security/mcp_keys.py` and `kanban/api/internal/mcp_introspect.py` (zero DB session/commit needed).
   - Wired `RESERVED_VALIDATION_PREFIX` in `mcp/auth.py` (rejecting `/mcp/docs` and `/mcp/admin` with `403 SURFACE_KEY_MISMATCH`, bypassing `IntrospectionCache`, pinning `token_kind="validation"`, `aal_level=1`, `capability_mask=1`, `read_only=True`, `allowed_tools=frozenset({"kanban_validation_ping"})`).
   - Updated `mcp/protocol.py` (`KANBAN_VALIDATION_PING_SPEC` excluded from `create_agent_registry()`, `tools/list` short-circuit, header escalation blocking, atomic single-call consumption in `_handle_tools_call` with `VALIDATION_TOOL_FORBIDDEN`, `VALIDATION_CALL_CAP_EXCEEDED`, and `result_event.set()`).

4. **Immediate Process/Job Cancellation (`agent/runners/cli_pipe.py`, `agent/harnesses/remote_runner.py`, `kanban/runners/hub.py`, `agent/remote_runner/executor.py`):**
   - Removed raw token from `nsjail_argv` (`--env KANBAN_EPHEMERAL_MCP_TOKEN` only; token passed in `env` and zeroized in `finally`).
   - Replaced `_exec_process` dual `wait_for` with single `asyncio.timeout` and immediate `os.killpg(pgid, signal.SIGKILL)` on `TimeoutError`/`CancelledError`/`finally`.
   - Raced `CliPipeHarness.run` and `RemoteRunnerHarness.run` against `probe.result_event.wait()`, rejecting missing `workspace_id` for `validation_probe` and shielding `JobCancelFrame` transmission in `RunnerWssHub`.

5. **CLI Workbench (`agent/cli_commands/validate_tool_call.py`, `agent/cli.py`, `agent/GEMINI.md`):**
   - Registered `kanban-agent validate-tool-call` rendering the 4-section `ValidationReport` with exit codes `0`, `2`, `1` and scrubbing nonces/tokens.

## Evidence Files in `docs/qa/KAN-556/`
- `build-check.txt`: `ruff check`, `mypy`, `lint-imports`, and `scripts.check_no_dashes --all` (all exited `0`).
- `unit-test-results.txt`: 353 passed tests (with 97% total coverage across `agent.validation`, `agent.cli_commands.validate_tool_call`, `kanban.security.validation_mcp_tokens`) plus `kanban-agent validate-tool-call` pass (exit 0) and fail (exit 2) sample runs.
- `git-diff.patch`: Full unified diff for `feat/kan-556`.
- `changed-files-manifest.txt`: Exact list of modified and added files.
