# API Specialist Gate Review: KAN-556

- **Ticket:** `KAN-556` (`[KB-AGENT-CANARY-PROBE-CORE]`)
- **Reviewer Role:** Backend Architect (`.agents/agents/backend-architect.md`)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-A-Engineer-for-KAN-556-Canary-Probe-Core-self-3706c585`
- **Review Scope:** Read-only inspection of `docs/qa/KAN-556/git-diff.patch`, `docs/qa/KAN-556/unit-test-results.txt`, `docs/qa/KAN-556/build-check.txt`, and modified/added files:
  - `agent/validation/canary.py`
  - `agent/providers/base.py`
  - `agent/providers/router.py`
  - `agent/providers/openai_provider.py`
  - `agent/providers/ollama.py`
  - `agent/providers/gemini.py`
  - `agent/testing/fixtures.py`
  - `kanban/security/validation_mcp_tokens.py`
  - `kanban/security/mcp_keys.py`
  - `kanban/security/scrubber.py`
  - `kanban/api/internal/mcp_introspect.py`
  - `mcp/auth.py`
  - `mcp/protocol.py`
  - `mcp/errors.py`
  - `mcp/scoping.py`
  - `agent/runners/cli_pipe.py`
  - `agent/harnesses/remote_runner.py`
  - `agent/remote_runner/executor.py`
  - `kanban/runners/hub.py`
  - `agent/cli_commands/validate_tool_call.py`

---

## 1. Canary Tool Contract & Validator (`agent/validation/canary.py`)

- **Strict `$defs`-Free Schema:** `CANARY_TOOL_PARAMETERS_SCHEMA` defines `kanban_validation_ping` with `additionalProperties: False`, `required: ["echo_nonce", "probe_status"]`, `echo_nonce` (`string`, `minLength: 16`, `maxLength: 128`), and `probe_status` (`enum: ["ready"]`). `CanaryPingArgs` mirrors this strictly with `ConfigDict(frozen=True, extra="forbid")`.
- **Per-Run Nonce & Constant-Time Check:** `generate_challenge_nonce()` produces a 128-bit URL-safe token (`secrets.token_urlsafe(16)`), and `validate_canary_tool_calls()` verifies `parsed.echo_nonce` via `hmac.compare_digest`.
- **Deterministic Validation Outcomes:** Explicitly distinguishes `TOOL_NOT_CALLED`, `MULTIPLE_TOOLS_CALLED`, `WRONG_TOOL_CALLED`, `SCHEMA_INVALID`, and `NONCE_MISMATCH` across `EmittedToolCall`, `ChatToolCall`, `ToolCallStep`, and raw `Mapping` inputs.
- **Zero-Workspace Isolation & Secret Scrubbing:**
  - `build_canary_cli_context()` constructs a minimal `kb-validation-probe/v1` payload with `repo_access_mode: none` and zero project/ticket data.
  - `_normalize_probe_agent_def()` hard-overrides `repo_access_mode = "none"`, `execution_mode = "validation_probe"`, and `mcp_allowed_tools = ["kanban_validation_ping"]`.
  - `scrub_canary_secrets()` replaces raw challenge nonces with `[REDACTED_NONCE]` and delegates to `kanban.security.scrubber.scrub_text`, which now also redacts `kb_agt_val_*` tokens (`_RE_KANBAN_KEY`).
  - `run_cli_canary_probe()` and `run_remote_runner_canary_probe()` unconditionally revoke the probe token, call `ctx.destroy()`, and zeroize `token_ba` in `finally`.

---

## 2. Streaming Provider Protocol & Early Abort (`agent/providers/*`, `agent/testing/fixtures.py`)

- **Protocol & DTOs (`agent/providers/base.py`):**
  - `ToolCallRequest` (`frozen=True, extra="forbid"`) enforces `tools` `min_length=1`, `max_output_tokens` `1..256`, and `num_ctx: StrictInt | None` (`2048..262_144`, `num_ctx > max_output_tokens`).
  - `ToolProbingProvider` (`@runtime_checkable`) defines `probe_tool_call(req: ToolCallRequest) -> ToolProbeResult`.
- **Adapter Streaming & Immediate Stream Closure:**
  - `OpenAIProvider.probe_tool_call`: Enforces `model_allowlist` and `store=False`, streams with `max_tokens <= 256`, aborts immediately (`aborted_early=True`) once tool index `0` has a valid JSON object argument payload or when a second tool index appears or `finish_reason == "tool_calls"`, always calling `await stream.aclose()` in `finally`. Maps HTTP 400 tool/unsupported responses to `ProviderPolicyError(..., code="TOOL_CALLING_UNSUPPORTED")`.
  - `OllamaProvider.probe_tool_call`: Enforces `model_allowlist` and `_resolve_num_ctx`, streams `/api/chat` with `num_predict <= 256` and `num_ctx`, reads streamed error bodies (`await response.aread()`) before handling `think` fallback or `TOOL_CALLING_UNSUPPORTED`, bounds line/stream sizes (`_MAX_LINE_BYTES`, `_MAX_STREAM_BYTES`), and closes the HTTP stream (`await response.aclose()`) immediately upon receiving `tool_calls`.
  - `GeminiProvider.probe_tool_call`: Enforces `model_allowlist` and custom base URL policy, streams `generate_content_stream` with `max_output_tokens <= 256`, checks chunk safety, enforces `_MAX_TOOL_CALLS` and `_MAX_TOOL_ARGS_BYTES`, breaks immediately upon receiving `function_call` parts (`aborted_early=True`), closes `stream.aclose()` in `finally`, and maps HTTP 400 tool-unsupported errors to `TOOL_CALLING_UNSUPPORTED`.
  - `ProviderRouter.probe_tool_call`: Respects residency/air-gap filtering (`_get_eligible_candidates()`), skips providers not implementing `ToolProbingProvider` (`skipped_unsupported`), raises `ProviderPolicyError(..., code="TOOL_CALLING_UNSUPPORTED")` if no eligible candidate supports probing, fails over only on availability failures, and enforces `ttft_deadline_ms`.
  - `FixtureLLMProvider.probe_tool_call` & `FixtureCLIRunner.run`: Deterministically substitute `{{challenge_nonce}}` in `tool_script` arguments, support `on_tool_call` hooks, and record `was_cancelled = True` on `asyncio.CancelledError`.

---

## 3. Single-Use `kb_agt_val_*` Tokens & MCP Enforcement (`kanban/security/*`, `mcp/*`)

- **In-Memory Store (`kanban/security/validation_mcp_tokens.py`):**
  - `ValidationProbeStore` mints `kb_agt_val_*` tokens as mutable `bytearray` buffers and stores only 32-byte SHA-256 digests (`token_sha256`), looked up via `hmac.compare_digest`. Plaintext tokens are never retained on `ValidationProbeRecord`.
  - Enforces strict bounds: `0 < ttl_s <= 25` (`MAX_VALIDATION_TTL_SECONDS`) and `max_calls == 1` (`MAX_VALIDATION_CALLS`), with stale record purging (`_PURGE_GRACE_SECONDS = 60.0`).
  - `consume_and_record()` is protected by `threading.Lock`: on the first call (whether `kanban_validation_ping` or a forbidden tool), it atomically increments `calls_used`, sets `revoked = True`, deep-copies arguments into `recorded_calls`, and signals `result_event` safely across event loops/threads (`_signal_event`).
- **Internal Introspection (`kanban/api/internal/mcp_introspect.py`, `kanban/security/mcp_keys.py`):**
  - Bypasses DB session acquisition for `kb_agt_val_*` tokens so validation introspection works without requiring database state.
  - Supports `consume_call=True` with `tool_name` and `tool_arguments`, returning `scope_tier="validation"`, `capability_mask=1`, `scopes=["agent:read"]`, and `allowed_tools=["kanban_validation_ping"]`.
- **MCP Gateway & Protocol Hardening (`mcp/auth.py`, `mcp/protocol.py`, `mcp/scoping.py`, `mcp/errors.py`):**
  - `McpAuthMiddleware` restricts `RESERVED_VALIDATION_PREFIX` (`kb_agt_val_`) exclusively to `Surface.AGENT` (returning HTTP 403 `SURFACE_KEY_MISMATCH` on `/mcp/docs` and `/mcp/admin`), handles non-ASCII bearer tokens cleanly (401), bypasses `IntrospectionCache` for both reads and writes, and pins `aal_level=1`, `capability_mask=1`, `read_only=True`, `scopes={"agent:read"}`, and `allowed_tools={"kanban_validation_ping"}`.
  - `McpProtocolHandler` ignores `x-kb-scopes` and `x-kb-aal-level` escalation headers for validation contexts, returns only `KANBAN_VALIDATION_PING_SPEC` on `tools/list`, routes `tools/call` through `_handle_validation_tools_call` (using `/internal/v1/mcp/introspect` or direct `ValidationProbeStore` fallback), and enforces strict JSON schema + nonce length (`16..128`) before returning YAML `status: ok` or structured `VALIDATION_TOOL_FORBIDDEN` / `VALIDATION_CALL_CAP_EXCEEDED` / `TOKEN_EXPIRED_OR_REVOKED` / `VALIDATION_FAILED` errors.

---

## 4. Harness Cancellation, Process Isolation, and CLI (`agent/runners/cli_pipe.py`, `agent/harnesses/remote_runner.py`, `kanban/runners/hub.py`, `agent/cli_commands/validate_tool_call.py`)

- **CLI Pipe Zero-Secret Env & Immediate SIGKILL (`agent/runners/cli_pipe.py`):**
  - `NsjailCLISubprocessRunner` passes `--env KANBAN_EPHEMERAL_MCP_TOKEN` (variable name only, omitting `=value`) so the secret never leaks into `nsjail` `argv`, `/proc/*/cmdline`, or `CliPipeRunMetadata.argv`.
  - `_exec_process` runs under a single `asyncio.timeout(timeout_s)` and executes `os.killpg(pgid, signal.SIGKILL)` on `TimeoutError`, `asyncio.CancelledError`, and `finally`.
  - `CliPipeHarness.run` forces `repo_access_mode="none"` for `validation_probe` / `stop_event`, races `self.runner.run` against `stop_event.wait()` (`FIRST_COMPLETED`) to cancel immediately upon canary receipt, and zeroizes `token_ba` in `finally`.
- **Remote Runner & Hub (`agent/harnesses/remote_runner.py`, `agent/remote_runner/executor.py`, `kanban/runners/hub.py`):**
  - `RemoteRunnerHarness.run` requires explicit `workspace_id` for `validation_probe` (blocking `UUID(int=0)` fallback), forces `repo_access_mode="none"`, `repo_context=None`, and `mcp_allowed_tools=["kanban_validation_ping"]`, and calls `hub.cancel_job(job_id, reason="validation_canary_satisfied")` immediately when `stop_event` fires.
  - `RunnerJobExecutor.execute_job` defensively forces `repo_access_mode="none"` whenever `execution_mode == "validation_probe"`.
  - `RunnerWssHub` shields `job.cancel` frame transmission with `asyncio.shield(...)` so cancellation frames are delivered reliably even while tasks are cancelling.
- **CLI Subcommand (`agent/cli_commands/validate_tool_call.py`):**
  - Registered as `validate-tool-call` across `fixture`, `ollama`, `gemini`, `openai`, `router`, and `cli_pipe` providers.
  - Enforces `--air-gap` via `AirGapGuard` / `ProviderRouter(air_gap_mode=...)`, wires `--num-ctx` into `OllamaSettings`, renders the 4-section `ValidationReport`, scrubs all nonces and secrets from output/error details, and maps exit codes deterministically (`0` OK, `2` policy/validation failure, `1` runtime error).

---

## 5. QA Evidence Verification (`docs/qa/KAN-556/`)

- `docs/qa/KAN-556/unit-test-results.txt` reports 353 passed in 16.72s with 97% combined coverage across `agent/cli_commands/validate_tool_call.py` (96%), `agent/validation/__init__.py` (100%), `agent/validation/canary.py` (98%), and `kanban/security/validation_mcp_tokens.py` (98%), plus CLI text PASS and JSON FAIL (`TOOL_NOT_CALLED`, exit code 2) samples with `[REDACTED_NONCE]` scrubbing.
- `docs/qa/KAN-556/build-check.txt` reports clean `ruff check`, clean `mypy` (288 source files), and `import-linter` (`Contracts: 2 kept, 0 broken`).

Verdict: APPROVED
