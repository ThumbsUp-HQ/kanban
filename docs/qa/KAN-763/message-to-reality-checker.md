## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/context/transition_context.py` | `L161-L167` | Primary Source |
| `agent/remote_runner/executor.py` | `L21-L27, L174-L189, L207-L216, L234-L245` | Primary Source |
| `agent/runners/cli_pipe.py` | `L11-L17, L21-L27, L659-L666, L700-L706` | Primary Source |
| `agent/runners/repo_snapshot.py` | `L7-L674` | Primary Source |
| `agent/tests/test_sec_runnr_007.py` | `L1-L425` | Test |

---

# Verification Packet: KAN-763 (SEC-RUNNR-007)

## Scope Summary
Closed `SEC-RUNNR-007` (`CWE-22`, `A01:2021 - Broken Access Control`) across `agent/runners/repo_snapshot.py` and `agent/runners/cli_pipe.py`, with dispatch context propagation in `agent/context/transition_context.py` and `agent/remote_runner/executor.py`, plus comprehensive tests in `agent/tests/test_sec_runnr_007.py`.

## Requirement-to-Proof Mapping

1. **Enforce strict single-segment `execution_id` and direct-child `staging_dir` containment**
   - Code: `agent/runners/repo_snapshot.py` lines 68-96 (`validate_execution_id`, `_validate_execution_id`), lines 196-218 (`_prepare_staging_dir`), line 356 (`RoRepoSnapshotManager.materialize`), and lines 510-523 (`RoRepoSnapshotManager.cleanup`).
   - Behavior: Rejects non-string `execution_id`, `""`, `"."`, `".."`, leading `"."`, `/`, `\`, spaces, NUL/control chars, quotes, and characters outside `^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$` BEFORE `materialize()` touches the filesystem (preserving `repo_context=None` fail-closed semantics as well). Rejects symlink `base_dir` (`INVALID_BASE_DIR`), rejects pre-existing symlink `staging_dir`, and asserts `staging_dir.resolve().parent == base_root` (preventing `is_relative_to(base_root)` from accepting `"."`). Hardens `cleanup()` to refuse `chmod`/`rmtree` if `staging_dir` is a symlink or outside `base_dir`.
   - Test proof: `test_sec_runnr_007_positive_snapshot_containment_and_executor_propagation`, `test_sec_runnr_007_traversal_and_arbitrary_deletion_blocked`, and `test_sec_runnr_007_symlink_containment_and_executor_dispatch_rejection` in `agent/tests/test_sec_runnr_007.py`.

2. **Eliminate hardcoded fallback UUID collision and propagate `dispatch.execution_id`**
   - Code: `agent/runners/cli_pipe.py` lines 651-664 and 702 (`CliPipeHarness.run`), `agent/context/transition_context.py` line 164 (`RenderedContext.execution_id`), and `agent/remote_runner/executor.py` lines 166-207 and 232-237 (`RunnerJobExecutor.execute_job`).
   - Behavior: Replaces hardcoded `"0196ed40-7b2a-7000-8000-112233445566"` fallback in `CliPipeHarness.run` with per-invocation `str(uuid.uuid4())` and validates all `execution_id` sources (including `ctx.yaml_bytes`) via `validate_execution_id(...)` before `RoRepoSnapshotManager` runs. `RunnerJobExecutor.execute_job` validates `dispatch.execution_id`, populates `RenderedContext.execution_id`, passes `{**agent_spec, "execution_id": safe_exec_id}` to `CliPipeHarness.run` without mutating the caller's dict, and returns `error_code="INVALID_EXECUTION_ID"` (with ephemeral token zeroization) on hostile dispatch IDs.
   - Test proof: `test_sec_runnr_007_positive_snapshot_containment_and_executor_propagation`, `test_sec_runnr_007_symlink_containment_and_executor_dispatch_rejection`, `test_sec_runnr_007_env_modes_and_offline_fixtures`, and `test_sec_runnr_007_concurrent_ro_vfs_mount_snapshot_isolation`.

## Verification & Coverage Evidence

- `agent/tests/test_sec_runnr_007.py` (`-q -W error`): `16 passed in 7.67s`, 0 warnings.
- Runners, Remote Runner, Context & Security Regression Suites (`agent/tests/runners/`, `agent/tests/remote_runner/`, `agent/tests/test_remote_runner.py`, `agent/tests/testing/`, `agent/tests/harnesses/test_remote_runner_harness.py`, `agent/tests/test_sec_runnr_001..003.py`, `agent/tests/context/`, `-q -W error`): `210 passed in 14.75s`, 0 warnings (`226 passed` total).
- Combined statement + branch coverage (`coverage report -m` in `docs/qa/KAN-763/unit-test-results.txt`):
  - `agent/context/transition_context.py`: `97%` (207 stmts, 5 miss, 44 branches, 2 partial)
  - `agent/remote_runner/executor.py`: `99%` (99 stmts, 0 miss, 28 branches, 1 partial)
  - `agent/runners/cli_pipe.py`: `98%` (401 stmts, 2 miss, 148 branches, 7 partial)
  - `agent/runners/repo_snapshot.py`: `97%` (267 stmts, 7 miss, 118 branches, 6 partial)
  - `agent/tests/test_sec_runnr_007.py`: `99%` (178 stmts, 1 miss, 12 branches, 1 partial)
  - Total across measured files: `98%`
- All 5 static gates in `docs/qa/KAN-763/build-check.txt` exited `0`:
  - `.venv/bin/ruff check .`: All checks passed
  - `.venv/bin/ruff format --check .`: 3791 files already formatted
  - `.venv/bin/mypy`: Success: no issues found in 1583 source files
  - `.venv/bin/lint-imports`: Contracts: 2 kept, 0 broken
  - `.venv/bin/python -m scripts.check_no_dashes --all`: exit 0
