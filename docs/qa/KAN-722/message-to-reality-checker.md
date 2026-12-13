## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/harnesses/remote_runner.py` | `L12-L18, L91-L113, L117-L124` | Primary Source |
| `agent/tests/harnesses/test_remote_runner_harness.py` | `L160-L166, L309-L321` | Test |
| `agent/tests/test_sec_agent_008.py` | `L1-L268` | Test |
| `kanban/agents/cli_policy.py` | `L18-L217` | Primary Source |
| `kanban/agents/schemas.py` | `L93-L123, L133-L151, L192-L199` | Primary Source |
| `kanban/agents/service.py` | `L81-L96, L103-L115, L249-L255, L325-L335` | Primary Source |
| `kanban/tests/api/test_sec_agent_008.py` | `L1-L305` | Test |

---

# Forensic Verification Orientation for KAN-722 (SEC-AGENT-008)

## Vulnerability Summary (CWE-88)
`AgentDefinitionCreate` (`kanban/agents/schemas.py`) and `_validate_patch_cli` (`kanban/agents/service.py`) skipped `BINARY_ALLOWLIST` and `validate_cli_args` when `harness_kind == "remote_runner"`, and `RemoteRunnerHarness.run` (`agent/harnesses/remote_runner.py`) forwarded `cli_binary_allowlist_id` / `cli_args` as `harness_kind = "cli_pipe"` without invoking `assert_runtime_argv`. Independently, `kanban/agents/cli_policy.py` omitted attached short-flag overrides (`-sdanger-full-access`, `-csandbox_mode=...`, `-pdefault`, `-a*`, `--add-dir`, `--cd`) and `gemini-cli`/`claude-code` bypass flags (`-y`, `--approval-mode`, `--permission-mode`, `--mcp-config`) via blocklist-only flag matching.

## Additive Hardening Applied
1. **`kanban/agents/cli_policy.py`:**
   - Added explicit per-binary flag allowlists (`ALLOWED_FLAGS_BY_BINARY` + `_VALUE_FLAGS`) in `_validate_single_arg` blocking all unlisted flags, attached short flags (`-pfoo`, `-sdanger-full-access`, `-csandbox_mode=...`), and non-value `=` assignments while preserving legitimate allowlisted flags and non-flag positional arguments.
   - Expanded `BANNED_FLAGS` (`-y`, `--yes`, `--approval-mode`, `--permission-mode`, `--mcp-config`, `--add-dir`, `--ask-for-approval`, `--allow-dangerously-skip-permissions`, `--bypass-sandbox`, `--no-sandbox`, `--auto-approve`, `--accept-edits`) and hardened `_is_codex_sandbox_override` / `_validate_codex_sandbox` to reject `-s*`, `-c*`, `-p*`, `-a*`, `--sandbox*`, `--config*`, `--profile*`, `--ask-for-approval*`, `--add-dir*`, and `--cd*` after `CODEX_PINNED_PREFIX`.
2. **`kanban/agents/schemas.py` & `kanban/agents/service.py`:**
   - Extracted `_validate_cli_selection` in `AgentDefinitionCreate` and added `_validate_remote_runner` enforcing `BINARY_ALLOWLIST` and `validate_cli_args` whenever `cli_binary_allowlist_id` or non-empty `cli_args` is supplied on a `remote_runner` agent (and rejecting orphaned `cli_args` without `cli_binary_allowlist_id`).
   - Updated `_validate_patch_cli` and `_resolved_audit_argv` in `kanban/agents/service.py` to enforce `validate_cli_args` and record audited `argv` across both `cli_pipe` and `remote_runner` lifecycle operations.
3. **`agent/harnesses/remote_runner.py`:**
   - Enforced `assert_runtime_argv` inside `RemoteRunnerHarness.run` whenever `cli_binary_allowlist_id` or non-empty `cli_args` is present prior to job spec construction or `hub.dispatch_job` execution (and aligned legacy synthetic test stubs in `agent/tests/harnesses/test_remote_runner_harness.py`).

## Verification Artifacts
- `kanban/tests/api/test_sec_agent_008.py` (21 test cases, `100%` cov): Positive `remote_runner` SDK/CLI creation + per-binary allowlisted flags, Negative `SEC-AGENT-008` exploits (CREATE/PATCH `remote_runner` bypasses, attached short flags, `gemini-cli`/`claude-code` bypasses), and `AgentDefinitionCreate` schema boundaries.
- `agent/tests/test_sec_agent_008.py` (5 tests, `100%` cov): Offline `FixtureLLMProvider` probe parity, `RemoteRunnerHarness.run` runtime sink enforcement (normal & `validation_probe` modes, concurrent dispatches, `stop_event` & collector telemetry).
- `docs/qa/KAN-722/unit-test-results.txt`: Standalone 26/26 passed in `1.31s` (`-q -W error`, 0 warnings), CLI `validate-tool-call --help` smoke check, and 235/235 full regression suite passed in `39.83s` (`98%` combined statement+branch coverage: `remote_runner.py` `99%`, `cli_policy.py` `97%`, `schemas.py` `98%`, `service.py` `98%`, both `test_sec_agent_008.py` `100%`).
- `docs/qa/KAN-722/build-check.txt`: All 5 static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports` 2 kept / 0 broken, `python -m scripts.check_no_dashes --all`) passed with exit code 0.
- `docs/qa/KAN-722/ui-specialist-review.md` & `docs/qa/KAN-722/api-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`.
