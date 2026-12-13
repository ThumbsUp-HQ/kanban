## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/remote_runner/executor.py` | `L21-L31, L152-L169, L202-L208` | Primary Source |
| `agent/runners/repo_snapshot.py` | `L18-L203, L501-L508, L534-L563` | Primary Source |
| `agent/tests/test_sec_runnr_008.py` | `L1-L382` | Test |

---

# Verification Packet: KAN-796 (SEC-RUNNR-008)

## Scope Summary
Closed `SEC-RUNNR-008` (`CWE-88`, `A03:2021 - Injection`) across `agent/runners/repo_snapshot.py` and `agent/remote_runner/executor.py`, with dedicated security and regression tests in `agent/tests/test_sec_runnr_008.py`.

## Requirement-to-Proof Mapping

1. **Validate `head_commit` strictly against `^(HEAD|[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$` before invoking git**
   - Code: `agent/runners/repo_snapshot.py` lines 51-58 (`validate_head_commit`) and line 501 (`RoRepoSnapshotManager.materialize`), plus `agent/remote_runner/executor.py` lines 158-169 and 206 (`RunnerJobExecutor.execute_job`).
   - Behavior: Rejects flag/option prefixes (`--output=...`, `--add-file=...`, `-c`, `-x`), short SHAs, branch names, refspecs/ranges, whitespace/newlines, and non-strings BEFORE any git subprocess is created. `RunnerJobExecutor` fails closed with `error_code="INVALID_HEAD_COMMIT"` and zeroizes `ephemeral_token` on invalid `dispatch.head_commit`.
   - Test proof: `test_sec_runnr_008_positive_hardened_git_archive_and_executor`, `test_sec_runnr_008_flag_injection_and_invalid_refs_blocked`, and `test_sec_runnr_008_executor_rejects_malicious_head_commit` in `agent/tests/test_sec_runnr_008.py`.

2. **Invoke `/usr/bin/git` with scrubbed environment, hook/fsmonitor disable flags, and `--` separator**
   - Code: `agent/runners/repo_snapshot.py` lines 39 (`GIT_ARCHIVE_BIN = "/usr/bin/git"`), 61-70 (`_build_git_archive_env`), and 147-187 (`_run_git_archive`).
   - Behavior: Spawns `/usr/bin/git` directly (never resolving `git` from `PATH`) with `-c core.hooksPath=/dev/null`, `-c core.fsmonitor=false`, `f"--git-dir={mirror_str}"`, `"archive"`, `"--format=tar"`, `"--"`, `head_commit`, and a scrubbed env (`PATH=/usr/bin:/bin`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_TERMINAL_PROMPT=0`), preventing inherited secrets, `GIT_SSH_COMMAND` hijacking, or untrusted git hook/config execution.
   - Test proof: `test_sec_runnr_008_positive_hardened_git_archive_and_executor` in `agent/tests/test_sec_runnr_008.py`.

3. **Enforce strict byte and timeout caps during `git archive` streaming**
   - Code: `agent/runners/repo_snapshot.py` lines 36-40 (`MAX_ARCHIVE_BYTES = 104_857_600`, `MAX_GIT_STDERR_BYTES = 65_536`, `GIT_ARCHIVE_TIMEOUT_S = 30.0`), 73-144 (`_read_bounded_stream`, `_terminate_subprocess`, `_collect_archive_outputs`), and 188-200 (`_run_git_archive` timeout/kill cleanup).
   - Behavior: Streams stdout and stderr incrementally in 64 KiB chunks, raises `GIT_ARCHIVE_TOO_LARGE` / `GIT_ARCHIVE_STDERR_TOO_LARGE` / `GIT_ARCHIVE_TIMEOUT` immediately upon cap breach or timeout, and kills/reaps unfinished subprocesses cleanly (while preserving `communicate()` mock compatibility in existing tests with post-read cap enforcement).
   - Test proof: `test_sec_runnr_008_archive_byte_cap_timeout_and_concurrency` in `agent/tests/test_sec_runnr_008.py`.

## Verification & Coverage Evidence

- `agent/tests/test_sec_runnr_008.py` (`-q -W error`): `18 passed in 7.36s`, 0 warnings.
- Runners, Remote Runner & Security Regression Suites (`agent/tests/runners/`, `agent/tests/remote_runner/`, `agent/tests/test_remote_runner.py`, `agent/tests/testing/`, `agent/tests/harnesses/test_remote_runner_harness.py`, `agent/tests/test_sec_runnr_001..003.py`, `agent/tests/test_sec_runnr_007.py`, `-q -W error`): `190 passed in 11.28s`, 0 warnings (`208 passed` total).
- Combined statement + branch coverage (`coverage report -m` in `docs/qa/KAN-796/unit-test-results.txt`):
  - `agent/remote_runner/executor.py`: `99%` (100 stmts, 0 miss, 28 branches, 1 partial)
  - `agent/runners/repo_snapshot.py`: `95%` (327 stmts, 12 miss, 136 branches, 10 partial)
  - `agent/tests/test_sec_runnr_008.py`: `99%` (172 stmts, 2 miss, 4 branches, 0 partial)
  - Total across measured files: `97%`
- All 5 static gates in `docs/qa/KAN-796/build-check.txt` exited `0`:
  - `.venv/bin/ruff check .`: All checks passed
  - `.venv/bin/ruff format --check .`: 3794 files already formatted
  - `.venv/bin/mypy`: Success: no issues found in 1584 source files
  - `.venv/bin/lint-imports`: Contracts: 2 kept, 0 broken
  - `.venv/bin/python -m scripts.check_no_dashes --all`: exit 0
