# API & Backend Architecture Specialist Review - KAN-958

- **Ticket:** KAN-958
- **Reviewer:** backend-architect (Native Custom Subagent)
- **Commit Audited:** `7d10ce8ed78c646c9a302c9b3eea7776d06a8c76`
- **Verdict: APPROVED**

## 1. Architecture, Security & Contract Audit

1. **Unified `SECRET_PATH_PATTERNS` & Git Pathspec Magic Guard (`agent/tools/repo_path_guard.py:10, 86-88, 123-125, 141-143`, `agent/tools/repo_tools.py:98-147, 642-676, 900-1015`):**
   - `agent/tools/repo_path_guard.py:10` imports `SECRET_PATH_PATTERNS` directly from `kanban.ops.qa_packet_verifier`, enforcing a single source of truth (`AGENT_PATTERNS is KANBAN_PATTERNS`, `agent/tests/tools/test_repo_path_guard.py:159`) while preserving the `agent -> mcp -> kanban -> database` import-linter contract (`docs/qa/KAN-958/build-check.txt:21-25`, `2 kept, 0 broken`).
   - Blocks `.envrc`, `.env_*`, `.env-*`, `.direnv`, `.direnv/*`, and `*/.direnv/*` across `is_secret_repo_path` and `_SECRET_PATH_EXCLUDES`.
   - `_validate_raw_path` and `normalize_repo_relpath` reject leading `:` and `^` Git pathspec magic both before and after `_strip_benign_prefix` and segment normalization (`:!secret`, `///:!secret`, `./:!/secret`, `./:(glob).env`, `/workspace/repo/:(top).env`, `^secret`, `./^secret`) with `REPO_PATH_INVALID`.
   - `_CLEAN_GIT_ENV` sets `"GIT_LITERAL_PATHSPECS": "1"` for `ls-tree`, `cat-file`, and `rev-parse`, while `repo_grep`, `repo_git_log`, and `repo_git_diff` wrap user-supplied paths in `:(literal){norm_path}` under `_EXCLUDE_GIT_ENV` so `_SECRET_PATH_EXCLUDES` magic exclusions remain active alongside Python `is_secret_repo_path` post-filters.
2. **Snapshot Whiteout Parity & `STOR-03` / `STOR-08` Mirror Containment (`agent/runners/repo_snapshot.py:209-261, 502-609`, `agent/runners/cli_pipe.py:640-655, 706-711`, `agent/harnesses/in_app_sdk.py:2475-2492`, `agent/remote_runner/executor.py:196-226`, `agent/cli_commands/validate_transition.py:1712-1725, 1840-1842, 1957-1960`):**
   - `discover_whiteout_targets` uses unified `is_secret_repo_path`, prunes secret directories from `os.walk` descent, and preserves top-level stub `.git/HEAD` while masking `.git/config` and `.git/hooks`.
   - `validate_mirror_containment` enforces `STOR-03` via `kanban.storage_contracts.resolve_git_mirrors_dir()` with strict symlink-resolved `.is_relative_to(...)` containment and zero writable `<tempdir>` fallback.
   - `CliPipeHarness.run` removes the untrusted `ctx.yaml_bytes` `repo_context:` fallback, and `InAppSdkHarness._run_inner` closes the `allowed_mirror_root=None` bypass for non-dict ORM `AgentDefinition` objects (`agent/tests/harnesses/test_in_app_sdk.py:1502-1531`).
   - `RunnerJobExecutor.execute_job` (`agent/remote_runner/executor.py:197-199`) strips any inbound `allowed_mirror_root` from WSS `dispatch.agent_spec` and pins `sanitized_spec["allowed_mirror_root"] = str(mount_root)` for both `cli_pipe` and `in_app_sdk` jobs (`agent/tests/remote_runner/test_daemon_e2e.py:742-830`), and `handle_validate_transition` binds explicit CLI `--repo-path` invocations via `setdefault("allowed_mirror_root", str(resolved_cli_repo))` without masking fixtures.
   - Zero modifications made to `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` or any Reality Checker instructions.
3. **Decode-Before-Scrub Remote Runner Base64 Hardening (`kanban/runners/hub.py:67-69, 270-326, 693-730, 854-876`, `kanban/api/v1/remote_runners.py:986-993`):**
   - `_decode_b64_strict` enforces ASCII validation, pre-decode length bounds, `base64.b64decode(..., validate=True)`, and `MAX_DECODED_STREAM_BYTES = 1_048_576`, raising `RemoteRunnerExecutionError` (`INVALID_RUNNER_BASE64` / `RUNNER_OUTPUT_TOO_LARGE`).
   - `_handle_job_result` pops `stdout_b64` and `stderr_b64` before `scrub_transcript_payload`, decodes UTF-8 strictly (`INVALID_RUNNER_OUTPUT_ENCODING`), scrubs plaintext via `scrub_transcript_text`, re-encodes canonical base64, and on failure immediately fails the pending future, discards `res.job_id` from `runner.active_jobs`, and closes the runner WebSocket with `4401` (`remote_runners.py:986-993`).
   - `dispatch_job` validates post-scrub output using `MAX_POST_SCRUB_STREAM_BYTES = MAX_DECODED_STREAM_BYTES * 4` so valid streams expanding on `[REDACTED:...]` substitution succeed cleanly (`kanban/tests/runners/test_hub.py:275-318`).

## 2. Test Coverage, Line Bounds & Gate Evidence

- **Coverage & Tests (`docs/qa/KAN-958/unit-test-results.txt:357-382`):** `357 passed in 52.60s` (`-v -W error`, 0 warnings) with `repo_path_guard.py` at `98%`, `cli_pipe.py` at `97%`, `hub.py` at `97%`, `repo_snapshot.py` at `96%`, `repo_tools.py` at `95%`, and `TOTAL` at `96%`.
- **Static & Packet Verification (`docs/qa/KAN-958/build-check.txt:1-28`, `docs/qa/KAN-958/message-to-reality-checker.md:1-65`):** `ruff check`, `ruff format --check`, `mypy` (1927 files), `lint-imports` (2 kept, 0 broken), `check_no_dashes --all`, and `validate-tool-call --verbose-tools` all exited `0`, and all cited `file:Lstart-Lend` ranges in `message-to-reality-checker.md` fall strictly within actual file line counts.

**Verdict: APPROVED**
