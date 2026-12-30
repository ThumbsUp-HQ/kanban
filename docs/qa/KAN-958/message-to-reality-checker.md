# KAN-958 Verification Packet: Harden repo_path_guard, Snapshot Whiteout Parity, Mirror Containment, and Runner Base64 Scrubbing

## Summary of Changes

1. **Unified `SECRET_PATH_PATTERNS` & Pathspec Magic Guard (`agent/tools/repo_path_guard.py`, `agent/tools/repo_tools.py`):**
   - `agent/tools/repo_path_guard.py` imports `SECRET_PATH_PATTERNS` directly from `kanban.ops.qa_packet_verifier` (single source of truth; preserves `agent -> mcp -> kanban -> database` import-linter layering).
   - Blocks `.envrc`, `.env_*`, `.env-*`, `.direnv`, `.direnv/*`, and `*/.direnv/*` across `is_secret_repo_path` and `_SECRET_PATH_EXCLUDES`.
   - Rejects leading `:` and `^` Git pathspec magic (catching `:!secret`, `./:!/secret`, `./:(glob).env`, `/workspace/repo/:(top).env`, `^secret`, `./^secret`) in `_validate_raw_path` and `normalize_repo_relpath` both before and after `_strip_benign_prefix` and normalization with `REPO_PATH_INVALID`.
   - Sets `GIT_LITERAL_PATHSPECS=1` in `_CLEAN_GIT_ENV` (used by `ls-tree`, `cat-file`, `rev-parse`). For `repo_grep`, `repo_git_log`, and `repo_git_diff`, passes `f":(literal){norm_path}"` for user-supplied paths and `literal_pathspecs=False` (`_EXCLUDE_GIT_ENV`) so Git continues honoring `_SECRET_PATH_EXCLUDES` rather than treating `:(exclude,icase)...` as literal filenames, while preserving Python `is_secret_repo_path` post-filters.
2. **Snapshot Whiteout Parity & `STOR-03` Mirror Containment (`agent/runners/repo_snapshot.py`, `agent/runners/cli_pipe.py`, `agent/harnesses/in_app_sdk.py`):**
   - Replaced `_is_secret_filename` / `_is_secret_dirname` narrow checks in `discover_whiteout_targets` with `is_secret_repo_path` (plus `.env` prefix guard to preserve hostile `'.env"\n...'` rejection from `SEC-RUNNR-002`), pruning secret directories from `os.walk` descent and preserving the top-level stub `.git/HEAD` while keeping `.git/config` and `.git/hooks` static whiteouts.
   - Added `validate_mirror_containment` enforcing `STOR-03` via `kanban.storage_contracts.resolve_git_mirrors_dir()` (zero writable `<tempdir>` fallback) across `RoRepoSnapshotManager.materialize()`, `CliPipeHarness.run()`, and `InAppSdkHarness._run_inner()`.
   - Removed the untrusted `ctx.yaml_bytes` `repo_context:` fallback from `CliPipeHarness.run()`.
   - Resolved `allowed_mirror_root` from both dict and non-dict ORM `AgentDefinition` objects in `InAppSdkHarness._run_inner()`, falling back to `resolve_git_mirrors_dir()` instead of passing `None`.
   - Zero modifications made to `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` or any Reality Checker instructions.
3. **Decode Runner Base64 Before Scrubbing (`kanban/runners/hub.py`):**
   - Added `MAX_DECODED_STREAM_BYTES = 1_048_576`, `_decode_b64_strict` (pre-decode length cap `((max_bytes + 2) // 3) * 4`, `base64.b64decode(..., validate=True)`, post-decode byte cap, fail-closed `RemoteRunnerExecutionError` on non-str/non-ASCII/`binascii.Error`/size overflow), and `_decode_validate_and_scrub_b64` (strict UTF-8 decode, `scrub_transcript_text` on plaintext without touching `verdict_nonce`, re-encode to canonical base64).
   - Updated `_handle_job_result` to pop `stdout_b64` and `stderr_b64` prior to `scrub_transcript_payload` so regex scrubbing never corrupts base64 tokens before decoding; on decode/encoding/size errors, fails the pending future immediately and discards `res.job_id` from `runner.active_jobs`.
   - Updated `dispatch_job` to use `_decode_b64_strict` with `MAX_POST_SCRUB_STREAM_BYTES = MAX_DECODED_STREAM_BYTES * 4` so valid streams near `MAX_DECODED_STREAM_BYTES` that expand on redaction (e.g. `PASSWORD=abc` -> `PASSWORD=[REDACTED:ENV_SECRET]`) succeed cleanly.
   - Caught `RemoteRunnerExecutionError` in `kanban/api/v1/remote_runners.py:986-993` (logging the sanitized error code and closing the WebSocket cleanly with `4401`) so malformed `job.result` frames never escape as unhandled ASGI exceptions.
4. **Affected Test Fixtures Updated (`agent/tests/`):**
   - Updated `RunnerJobExecutor.execute_job` (`agent/remote_runner/executor.py:97-99, 194-228`) to strip any untrusted `allowed_mirror_root` arriving over WSS in `dispatch.agent_spec` and pin `sanitized_spec["allowed_mirror_root"] = str(mount_root)` for both `cli_pipe` and `in_app_sdk` execution paths when `resolved_repo_path is not None`.
   - Updated `handle_validate_transition` (`agent/cli_commands/validate_transition.py:1675-1677, 1712-1720, 1834-1838, 1953-1959`) to resolve `resolved_cli_repo = repo_path.resolve(strict=True)` when `--repo-path` is explicitly provided and `setdefault("allowed_mirror_root", str(resolved_cli_repo))` on both `in_app_sdk` and `cli_pipe` configs (preserving explicit mismatches so they still fail closed).
   - Removed masking `_allow_tmp_git_mirrors` fixtures from `test_daemon_e2e.py`, `test_validate_transition.py`, `test_validate_transition_forensics.py`, and `test_benchmark_gatelab.py`, and added `test_executor_strips_hostile_allowed_mirror_root_and_pins_mount_root` (`test_daemon_e2e.py:742-830`).
   - Updated the 3 top-level CI integration tests (`tests/integration/test_ollama_transition_gate_replay.py`, `tests/agent/test_in_app_sdk_multiturn.py`, `tests/workflows/test_e2e_transition_gate_rework_loop.py`) to pass `allowed_mirror_root` / `KB_GIT_MIRRORS_DIR` pointing to their `tmp_path` bare-repo dir (fixing Forgejo CI Run `1453` failures without relaxing production containment).
   - Added `kanban/tests/runners/test_hub.py` covering strict base64 validation, decode-before-scrubbing, byte caps, invalid UTF-8, non-corruption round-trip, and pending-future fail-closed behavior.
   - Zero destructive probes or modifications performed against `k.hackedyour.info` or `192.168.1.101`.

## Coverage & Notes

- `agent/tools/repo_path_guard.py`: 98%
- `agent/runners/cli_pipe.py`: 97%
- `agent/runners/repo_snapshot.py`: 96%
- `agent/tools/repo_tools.py`: 95%
- `kanban/runners/hub.py`: 97% (DB-backed runner suite included via `KB_TEST_DB_PREFIX=kb_k958`; 100% of new base64 decode/scrub lines covered).
- `TOTAL` across all 5 core modified modules: **96%** (`357 passed in 52.60s`, `-v -W error`, 0 warnings, 0 failures).
- Static checks: `ruff check .`, `ruff format --check .`, `mypy` (1927 source files), `lint-imports` (2 kept, 0 broken), and `scripts.check_no_dashes --all` all exited `0`.
- CLI checks: `uv run kanban-agent validate-tool-call --verbose-tools` exited `0`, and pathspec magic probes (`:!secret`, `./:!/secret`, `./:(glob).env`, `/workspace/repo/:(top).env`, `^secret`, `./^secret`) all raised `REPO_PATH_INVALID`.
- Zero-echo secret scan on `docs/qa/KAN-958/unit-test-results.txt` and `docs/qa/KAN-958/build-check.txt`: 0 findings.

## Turn-1 Primary Source Files

| File | Exact Line Range | Purpose |
| :--- | :--- | :--- |
| `agent/tools/repo_path_guard.py` | `L80-L130` | Imports unified `SECRET_PATH_PATTERNS`, rejects leading `:` and `^` before and after prefix stripping |
| `agent/tools/repo_tools.py` | `L135-L152` | Sets `GIT_LITERAL_PATHSPECS=1` in `_CLEAN_GIT_ENV` and defines `_EXCLUDE_GIT_ENV` |
| `agent/runners/repo_snapshot.py` | `L209-L250` | `validate_mirror_containment` enforcing `STOR-03` via `resolve_git_mirrors_dir` |
| `agent/runners/repo_snapshot.py` | `L505-L550` | Unified `discover_whiteout_targets` via `is_secret_repo_path` |
| `agent/runners/cli_pipe.py` | `L638-L660` | Removes untrusted `ctx.yaml_bytes` `repo_context` fallback; resolves `allowed_mirror_root` |
| `agent/harnesses/in_app_sdk.py` | `L2474-L2496` | Enforces `allowed_mirror_root` for dict and ORM `AgentDefinition` objects |
| `kanban/runners/hub.py` | `L269-L322` | `_decode_b64_strict` and `_decode_validate_and_scrub_b64` |
| `kanban/runners/hub.py` | `L692-L729` | `_handle_job_result` decode-before-scrub and pending-future fail-closed cleanup |
| `kanban/api/v1/remote_runners.py` | `L980-L997` | Catches `RemoteRunnerExecutionError`, logs sanitized code, closes WS with `4401` |
| `agent/remote_runner/executor.py` | `L194-L228` | Strips untrusted WSS `allowed_mirror_root` and pins `mount_root` for `cli_pipe` and `in_app_sdk` |
| `agent/cli_commands/validate_transition.py` | `L1712-L1720` | Resolves `--repo-path` for `setdefault("allowed_mirror_root", ...)` on CLI invocations |
| `docs/qa/KAN-958/unit-test-results.txt` | `L1-L2`, `L369-L382` | Command header and coverage table (all 5 modules >=95%, TOTAL 96%, 357 passed, `-W error`) |
| `docs/qa/KAN-958/build-check.txt` | `L1-L28` | Raw `ruff check`, `ruff format`, `mypy`, `lint-imports`, and `check_no_dashes --all` output |
| `docs/qa/KAN-958/ui-specialist-review.md` | `L1-L1` | `N/A - Non-UI Ticket` |

## Additional Proof Artifacts

- `kanban/runners/hub.py` (`L850-L876`): `dispatch_job` strict base64 decoding with `MAX_POST_SCRUB_STREAM_BYTES`.
- `agent/tools/repo_tools.py` (`L640-L680`, `L895-L1018`): `:(literal){norm_path}` + `literal_pathspecs=False` on `grep`/`log`/`diff`.
- `agent/tests/remote_runner/test_daemon_e2e.py` (`L742-L830`), `agent/tests/tools/test_repo_path_guard.py` (`L95-L201`), `agent/tests/runners/test_repo_snapshot.py` (`L250-L376`), `kanban/tests/runners/test_hub.py` (`L1-L318`).
- `docs/qa/KAN-958/unit-test-results.txt` (`L383-L410`): `validate-tool-call` and pathspec magic probes.
- `docs/qa/KAN-958/git-diff.patch`: Full commit-scoped diff excluding `docs/qa/` (includes the 3 top-level CI test fixture updates).
