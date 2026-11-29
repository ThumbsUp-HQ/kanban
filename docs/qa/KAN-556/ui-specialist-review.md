# UI/CLI Specialist Review: KAN-556

- **Ticket:** `KAN-556` (`[KB-AGENT-CANARY-PROBE-CORE]`)
- **Reviewer Role:** UI/UX & CLI Specialist (`.agents/agents/ux-architect.md`)
- **UI Layout / Screenshots Scope:** `N/A - Pure Backend Runtime, MCP & CLI Ticket`
- **Inspected Artifacts:**
  - `agent/cli_commands/validate_tool_call.py`
  - `agent/cli.py`
  - `agent/cli_report.py`
  - `agent/validation/canary.py`
  - `mcp/protocol.py`
  - `docs/qa/KAN-556/unit-test-results.txt`

## 1. Direct Web UI Layout & Theme Impact

- **N/A - Pure Backend Runtime, MCP & CLI Ticket:** No HTML, CSS, JavaScript/TypeScript, layout, or theme files are part of `KAN-556`. Screenshots are not applicable.

## 2. CLI UX & Subcommand Ergonomics (`agent/cli.py`, `agent/cli_commands/validate_tool_call.py`)

- **Registry & Discovery (`agent/cli.py`):**
  - `validate-tool-call` is registered via `SubcommandSpec` with concise discovery help: `"Validate single-turn canary tool-calling support across providers and CLI harnesses"`.
  - `_CustomArgumentParser` enforces deterministic exit code `2` (`ExitCode.SCHEMA_OR_POLICY_VIOLATION`) with clear `error:` stderr formatting on invalid flags.
- **Flags & Defaults (`configure_validate_tool_call_parser`):**
  - Reuses `add_common_agent_flags` with `available_providers=("fixture", "ollama", "gemini", "openai", "router", "cli_pipe")`, maintaining parity across `--provider`, `--route`, `--air-gap`, `--model`, `--cassette`, `--http-cassette`, `--base-url`, `--verbose-tools`, and `--report`.
  - Subcommand-specific flags provide clear bounds and defaults in `--help`: `--ttft-deadline-ms` (`1..600000`), `--num-ctx` (`2048..262144`), `--api-key`, `--system-prompt`, `--cli-binary` (default: `agy`), `--cli-args` (default: `["-p"]`), `--timeout-ms` (default: `25000`), and `--mcp-url`.
  - Ergonomic `codex` preset handling in `_run_cli_pipe_probe`: when `--cli-binary codex` is selected without custom `--cli-args`, defaults automatically switch from `["-p"]` to `["exec", "-s", "read-only", "-"]`.
- **Secret & Nonce Hygiene:**
  - Raw `challenge_nonce` values are scrubbed to `[REDACTED_NONCE]` in both `rendered_context` and `tool_trace` via `scrub_canary_secrets`, paired with `scrub_text` and the injectable `scrubber` before output rendering.

## 3. 4-Section Forensic Report Output (`agent/cli_report.py`, `docs/qa/KAN-556/unit-test-results.txt`)

- **Canonical Text Output (`CLI SAMPLE 1: PASS (fixture)`):**
  - Renders all 4 standardized sections prefixed by semantic status icon (`👍` on pass, `⛔` on policy/validation failure, `❌` on runtime error):
    1. `=== 1. RENDERED CONTEXT ===`: Displays the zero-workspace canary prompt with `[REDACTED_NONCE]`.
    2. `=== 2. TOOL TRACE ===`: Shows `Calls: 1`, `Tool: kanban_validation_ping`, scrubbed JSON `Args` (`{"echo_nonce": "[REDACTED_NONCE]", "probe_status": "ready"}`), and `Result: {"aborted_early": true}` under `--verbose-tools`.
    3. `=== 3. LATENCY & TOKENS ===`: Displays `TTFT: 4.0ms | Total: 5.0ms | Tokens: 48 in, 18 out`.
    4. `=== 4. SCHEMA & POLICY STATUS ===`: Displays `Valid: true (valid: true) | Status: ok`.
  - Optional `=== 5. ROUTE TRACE ===` renders cleanly when `route_trace` is populated by `--provider router`.
- **Structured JSON Failure Output (`CLI SAMPLE 2: FAIL (TOOL_NOT_CALLED, expected exit 2)`):**
  - Emits valid `kb-cli-validation-report/v1` JSON with `tool_trace: []`, `schema_status.valid: false`, `status: "failed"`, `error_code: "TOOL_NOT_CALLED"`, `detail: "Model or agent did not emit any tool call."`, and exits with code `2` (`CLI_FAIL_EXIT=2`).
- **Verification Evidence (`docs/qa/KAN-556/unit-test-results.txt`):**
  - `353 passed in 16.72s` with `97%` combined coverage across `agent/cli_commands/validate_tool_call.py` (`96%`), `agent/validation/__init__.py` (`100%`), `agent/validation/canary.py` (`98%`), and `kanban/security/validation_mcp_tokens.py` (`98%`).

## 4. MCP Spec & Error Hints (`mcp/protocol.py`)

- **Schema Parity (`KANBAN_VALIDATION_PING_SPEC`):**
  - Exactly mirrors `CANARY_TOOL_PARAMETERS_SCHEMA` in `agent/validation/canary.py` (`surface=Surface.AGENT`, `additionalProperties=False`, `required=["echo_nonce", "probe_status"]`, `echo_nonce` string length `16..128`, `probe_status` enum `["ready"]`).
  - `_handle_tools_list` isolates `token_kind == "validation"` callers to return solely `KANBAN_VALIDATION_PING_SPEC`, avoiding tool catalog noise.
- **Self-Correcting Error UX (`_handle_validation_tools_call` & `_validate_tool_arguments_schema`):**
  - `VALIDATION_TOOL_FORBIDDEN` returns clear message, explicit `hint` (`"Validation tokens allow only 'kanban_validation_ping'."`), and `allowed_tools=["kanban_validation_ping"]`.
  - `VALIDATION_CALL_CAP_EXCEEDED` clearly reports `"Validation token call budget exceeded (max_calls=1)"` with `allowed_tools=["kanban_validation_ping"]`.
  - `TOKEN_EXPIRED_OR_REVOKED` and `UPSTREAM_UNAVAILABLE` return distinct structured `KbMcpError` YAML payloads.
  - Schema mismatches trigger `_validate_tool_arguments_schema` (providing `field`, `fix_hint`, `did_you_mean`, `valid_options`, and `cli_example`), plus explicit `echo_nonce` length feedback (`"Parameter 'echo_nonce' must be between 16 and 128 characters"`).
- **Note (Non-Blocking):** `_handle_validation_tools_call` populates `hint` on `VALIDATION_TOOL_FORBIDDEN` while omitting `hint` on `VALIDATION_CALL_CAP_EXCEEDED` and `TOKEN_EXPIRED_OR_REVOKED`; the `message` strings on those two codes are already clear and actionable, so this is cosmetic only.

Verdict: APPROVED
