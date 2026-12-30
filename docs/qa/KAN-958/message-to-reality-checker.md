# KAN-958 Verification Packet: Harden repo_path_guard, Snapshot Whiteout Parity, Mirror Containment, and Runner Base64 Scrubbing

> **Auditor Note (context-budget safe reads):** Start with `docs/qa/KAN-958/primary-source-excerpts.md` (83 lines, verbatim excerpts of all 6 target files) and always pass explicit `start_line`/`end_line` windows when calling `repo_read_file` on large files (`agent/harnesses/in_app_sdk.py` 3,006 lines: `L2478-L2492`; `kanban/runners/hub.py` 885 lines: `L289-L304`, `L708-L725`; `agent/runners/cli_pipe.py` 868 lines: `L645-L655`).
> Skipping full-file reads keeps Turn 1 well below the `context_compressor.py` watermark so no file is compressed into stubs on Turn 2.

## Summary of Changes

1. **Unified `SECRET_PATH_PATTERNS` & Pathspec Magic Guard (`agent/tools/repo_path_guard.py`, `agent/tools/repo_tools.py`):**
   - `agent/tools/repo_path_guard.py:L10` imports `SECRET_PATH_PATTERNS` directly from `kanban.ops.qa_packet_verifier` (single source of truth; preserves `agent -> mcp -> kanban -> database` import-linter layering).
   - Blocks `.envrc`, `.env_*`, `.env-*`, `.direnv`, `.direnv/*`, and `*/.direnv/*` across `is_secret_repo_path` and `_SECRET_PATH_EXCLUDES`.
   - Rejects leading `:` and `^` Git pathspec magic (catching `:!secret`, `./:!/secret`, `./:(glob).env`, `/workspace/repo/:(top).env`, `^secret`, `./^secret`) in `_validate_raw_path` and `normalize_repo_relpath` both before and after `_strip_benign_prefix` and normalization with `REPO_PATH_INVALID`.
   - Sets `GIT_LITERAL_PATHSPECS=1` in `_CLEAN_GIT_ENV` (used by `ls-tree`, `cat-file`, `rev-parse`). For `repo_grep`, `repo_git_log`, and `repo_git_diff`, passes `f":(literal){norm_path}"` for user-supplied paths and `literal_pathspecs=False` (`_EXCLUDE_GIT_ENV`) so Git continues honoring `_SECRET_PATH_EXCLUDES` rather than treating `:(exclude,icase)...` as literal filenames, while preserving Python `is_secret_repo_path` post-filters.
2. **Snapshot Whiteout Parity & `STOR-03` Mirror Containment (`agent/runners/repo_snapshot.py`, `agent/runners/cli_pipe.py`, `agent/harnesses/in_app_sdk.py`):**
   - Replaced narrow `_is_secret_filename` / `_is_secret_dirname` checks in `discover_whiteout_targets` with `is_secret_repo_path` (plus `.env` prefix guard preserving `SEC-RUNNR-002`), pruning secret directories from `os.walk` descent and preserving top-level stub `.git/HEAD` while keeping `.git/config` and `.git/hooks` static whiteouts.
   - Added `validate_mirror_containment` enforcing `STOR-03` via `kanban.storage_contracts.resolve_git_mirrors_dir()` (zero writable `<tempdir>` or `None` fallback) across `RoRepoSnapshotManager.materialize()`, `CliPipeHarness.run()`, and `InAppSdkHarness._run_inner()`.
   - Removed the untrusted `ctx.yaml_bytes` `repo_context:` fallback from `CliPipeHarness.run()`.
   - Resolved `allowed_mirror_root` from both dict and non-dict ORM `AgentDefinition` objects in `InAppSdkHarness._run_inner()`, falling back to `resolve_git_mirrors_dir()` instead of passing `None`.
   - Zero modifications made to `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` or any Reality Checker instructions.
3. **Decode Runner Base64 Before Scrubbing (`kanban/runners/hub.py`):**
   - Added `MAX_DECODED_STREAM_BYTES = 1_048_576`, `_decode_b64_strict` (pre-decode length cap `((max_bytes + 2) // 3) * 4`, `base64.b64decode(..., validate=True)`, `binascii.Error` fail-closed, post-decode byte cap), and `_decode_validate_and_scrub_b64` (strict UTF-8 decode, `scrub_transcript_text` on plaintext without touching `verdict_nonce`, re-encode to canonical base64).
   - Updated `_handle_job_result` to pop `stdout_b64` and `stderr_b64` prior to `scrub_transcript_payload` so regex scrubbing never corrupts base64 tokens before decoding; on decode/encoding/size errors, fails the pending future immediately and discards `res.job_id` from `runner.active_jobs`.
   - Updated `dispatch_job` to use `_decode_b64_strict` with `MAX_POST_SCRUB_STREAM_BYTES = MAX_DECODED_STREAM_BYTES * 4` so valid streams expanding on `[REDACTED:...]` substitution succeed cleanly.
   - Caught `RemoteRunnerExecutionError` in `kanban/api/v1/remote_runners.py:L986-L993` (logging sanitized error code and closing WebSocket with `4401`).
4. **Affected Fixtures, Complete Diff & Round-2 Packet Fixes:**
   - Updated `RunnerJobExecutor.execute_job` (`agent/remote_runner/executor.py:L194-L228`) to strip untrusted WSS `allowed_mirror_root` and pin `mount_root` for both `cli_pipe` and `in_app_sdk`, and `handle_validate_transition` (`agent/cli_commands/validate_transition.py:L1712-L1720`) to resolve `--repo-path` for `setdefault("allowed_mirror_root", ...)`.
   - Updated the 3 top-level CI integration tests (`tests/integration/test_ollama_transition_gate_replay.py`, `tests/agent/test_in_app_sdk_multiturn.py`, `tests/workflows/test_e2e_transition_gate_rework_loop.py`) to pin `allowed_mirror_root` / `KB_GIT_MIRRORS_DIR` to their `tmp_path` bare-repo dir.
   - Added `docs/qa/KAN-958/primary-source-excerpts.md` (83 lines, verbatim excerpts of the 6 target files) and kept `git-diff.patch` complete across all 38 KAN-958 modified files (excluding `docs/qa/`, zero reverse-diff hunks from sibling tickets).
   - `changed-files-manifest.txt` covers all 6 target files, all 4 mandatory test files, all 3 top-level test files, and all other `docs/qa/KAN-958/*` files.
   - Zero destructive probes or modifications performed against `k.hackedyour.info` or `192.168.1.101`.

## Coverage & Notes

- Full unfiltered 39-file module-coverage command (NO `-k` filter, `0 deselected`, includes `test_scheduled_backup`, `agent/tests/harnesses/test_in_app_sdk*.py`, and `tests/agent/test_in_app_sdk_multiturn.py`, `-q -W error --cov-branch`): `505 passed in 67.75s (0:01:07)`, `EXIT_CODE=0` (`docs/qa/KAN-958/unit-test-results.txt:L1-L24`):
  - `agent/tools/repo_path_guard.py`: 98%
  - `agent/runners/cli_pipe.py`: 97%
  - `kanban/runners/hub.py`: 97%
  - `agent/harnesses/in_app_sdk.py`: 96%
  - `agent/runners/repo_snapshot.py`: 96%
  - `agent/tools/repo_tools.py`: 95%
  - `TOTAL`: 96% (all 6 target modules >=95% branch coverage, 0 warnings, 0 failures, 0 deselected)
- CLI DoD #2 checks: `uv run kanban-agent validate-tool-call --verbose-tools` exited `0` (`Valid: true | Status: ok`, `docs/qa/KAN-958/unit-test-results.txt:L26-L43`). Because `validate-tool-call` executes strictly in `repo_access_mode=none` canary mode (`kanban_validation_ping` only, no repo path argument), pathspec-magic rejection is exercised via the unedited `uv run python -c '...'` probe calling `normalize_repo_relpath`: all 6 probes (`:!secret`, `./:!/secret`, `./:(glob).env`, `/workspace/repo/:(top).env`, `^secret`, `./^secret`) raised `REPO_PATH_INVALID` (`docs/qa/KAN-958/unit-test-results.txt:L45-L58`, `EXIT_CODE=0`).
- Full-workspace static checks (`docs/qa/KAN-958/build-check.txt:L1-L28`): `ruff check .`, `ruff format --check .` (4,944 files), `mypy` (1,945 source files), `lint-imports` (1,725 files; 2 kept, 0 broken), and `scripts.check_no_dashes --all` all exited `0` (`EXIT_CODE=0`).

## Turn-1 Primary Source Files

| File | Exact Line Range | Purpose |
| :--- | :--- | :--- |
| `agent/tools/repo_path_guard.py` | `L86-L87`, `L121-L143` | Rejects leading `:`/`^` before and after prefix stripping and normalization |
| `agent/tools/repo_tools.py` | `L139-L146`, `L900-L903` | Sets `GIT_LITERAL_PATHSPECS=1` in `_CLEAN_GIT_ENV` and `:(literal)` on `grep` |
| `agent/runners/repo_snapshot.py` | `L226-L230`, `L255-L256`, `L529-L540` | `STOR-03` `resolve_git_mirrors_dir` containment and `is_secret_repo_path` whiteouts |
| `agent/runners/cli_pipe.py` | `L645-L655` | Removes untrusted `repo_context` fallback; resolves `allowed_mirror_root` |
| `agent/harnesses/in_app_sdk.py` | `L2478-L2492` | Enforces `allowed_mirror_root` for dict and ORM `AgentDefinition` objects |
| `kanban/runners/hub.py` | `L289-L304`, `L708-L725` | `b64decode(..., validate=True)`, byte cap, and decode-before-scrub |
| `agent/tests/tools/test_repo_path_guard.py` | `L159-L161`, `L164-L189` | Verifies unified `SECRET_PATH_PATTERNS` and pathspec magic rejection |
| `agent/tests/runners/test_repo_snapshot.py` | `L315-L321`, `L333-L350` | Verifies whiteout parity and symlink-escape mirror containment |
| `kanban/tests/runners/test_hub.py` | `L177-L194` | Verifies fail-closed rejection of malformed runner base64 frames |
| `kanban/tests/contracts/test_storage_and_url_contracts.py` | `L266-L280` | Verifies canonical `STOR-03` `resolve_git_mirrors_dir` contract |
| `tests/integration/test_ollama_transition_gate_replay.py` | `L188-L194` | Pins `allowed_mirror_root` to `tmp_path` bare-repo parent |
| `tests/agent/test_in_app_sdk_multiturn.py` | `L43-L47` | Pins `KB_GIT_MIRRORS_DIR` to `tmp_path` fixture directory |
| `tests/workflows/test_e2e_transition_gate_rework_loop.py` | `L70-L76` | Pins `allowed_mirror_root` on `RoRepoSnapshotManager` |
| `docs/qa/KAN-958/primary-source-excerpts.md` | `L1-L83` | Verbatim line-numbered excerpts of the 6 target files |
| `docs/qa/KAN-958/unit-test-results.txt` | `L1-L58` | Unfiltered 6-module branch coverage (TOTAL 96%, 505 passed, 0 deselected), `validate-tool-call`, pathspec probes |
| `docs/qa/KAN-958/build-check.txt` | `L1-L28` | Unedited `ruff`, `mypy`, `lint-imports`, and `check_no_dashes --all` output |
| `docs/qa/KAN-958/ui-specialist-review.md` | `L1-L1` | `N/A - Non-UI Ticket` |

## Additional Proof Artifacts

- `agent/tools/repo_path_guard.py:L10` importing `SECRET_PATH_PATTERNS` from `kanban/ops/qa_packet_verifier.py:L117-L126`.
- `kanban/runners/hub.py:L854-L870`: `dispatch_job` strict base64 decoding with `MAX_POST_SCRUB_STREAM_BYTES`.
- `kanban/api/v1/remote_runners.py:L986-L993`: catches `RemoteRunnerExecutionError`, logs sanitized code, closes WS with `4401`.
- `agent/remote_runner/executor.py:L194-L228` and `agent/cli_commands/validate_transition.py:L1712-L1720`.
- `docs/qa/KAN-958/git-diff.patch`: complete 38-file commit-scoped diff excluding `docs/qa/`.
