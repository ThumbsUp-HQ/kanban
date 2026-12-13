## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/context/transition_context.py` | `L161-L167` | Primary Source |
| `agent/remote_runner/executor.py` | `L21-L29, L174-L190, L207-L216, L234-L245` | Primary Source |
| `agent/runners/cli_pipe.py` | `L11-L17, L21-L27, L651-L664, L700-L706` | Primary Source |
| `agent/runners/repo_snapshot.py` | `L1-L694` | Primary Source |
| `agent/tests/test_sec_runnr_007.py` | `L1-L460` | Test |

---

# Verification Packet: KAN-763 (SEC-RUNNR-007)

## Scope Summary
Closed `SEC-RUNNR-007` (`CWE-22`, `A01:2021 - Broken Access Control`) and remediated the `Grade: B-` (`execution_id: 9c6c4823`) spec-compliance veto across `agent/runners/repo_snapshot.py`, `agent/runners/cli_pipe.py`, `agent/context/transition_context.py`, and `agent/remote_runner/executor.py`, with updated test fixtures across `agent/tests/` and strict regression coverage in `agent/tests/test_sec_runnr_007.py`.

## Remediation Delta (Addressing Veto `9c6c4823`)
1. **Strict `uuid.UUID(str(execution_id))` Validation (`agent/runners/repo_snapshot.py` L233-L263):**
   - Replaced the permissive `^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$` regex in `validate_execution_id` with strict `uuid.UUID(str(execution_id))` parsing plus explicit guards rejecting non-`str`, empty strings, non-ASCII characters, whitespace/control chars, and non-canonical UUID forms (`urn:uuid:...`, `{...}`, unhyphenated 32-hex). Normalizes uppercase canonical UUIDs to lowercase and passes `validate_pbtxt_path` defense-in-depth, raising `RepoSnapshotError(code="INVALID_EXECUTION_ID", ...)` on any invalid input.
2. **Eager Validation in `RoRepoSnapshotManager.__post_init__()` (`agent/runners/repo_snapshot.py` L509-L522):**
   - `RoRepoSnapshotManager.__post_init__()` now calls `self.execution_id = validate_execution_id(self.execution_id)` eagerly before creating or touching any base/staging directories, failing closed at instantiation time on hostile or non-UUID `execution_id` values.
   - Defense-in-depth `validate_execution_id(self.execution_id)` and `staging_dir.resolve().parent == base_root` / `self.base_dir.resolve()` assertions remain enforced in `_prepare_staging_dir` (`L363-L385`), `materialize` (`L524-L545`), and `cleanup` (`L666-L680`).
3. **Caller & Test Fixture Audit (`agent/` and `kanban/`):**
   - Verified all production callers (`CliPipeHarness`, `RunnerJobExecutor`, `RemoteRunnerHarness`, `canary.py`, `validate_transition.py`, `worker.py`) pass valid UUIDs or reject untrusted non-UUID `JobDispatchFrame.execution_id` / `ctx.yaml_bytes` payloads fail-closed.
   - Updated synthetic non-UUID test fixtures in `agent/tests/runners/test_repo_snapshot.py`, `agent/tests/runners/test_cli_pipe.py`, `agent/tests/test_sec_runnr_002.py`, `agent/tests/test_sec_runnr_003.py`, `agent/tests/context/test_transcript_collector.py`, and `agent/tests/validation/test_canary_tool_probe.py` to use `uuid.uuid4()`, and expanded `agent/tests/test_sec_runnr_007.py` to assert instantiation-time (`__post_init__`) rejection of non-UUID alphanumeric strings (e.g. `"not-a-uuid-123"`, `"test-exec-1"`), non-canonical UUID wrappers, traversal vectors, symlink escapes, and concurrent `uuid.uuid4()` isolation.

## Requirement-to-Proof Mapping

1. **Validate `execution_id` strictly with `uuid.UUID(str(execution_id))` in `RoRepoSnapshotManager.__post_init__()` and assert `staging_dir.resolve().parent == self.base_dir.resolve()`**
   - Code: `agent/runners/repo_snapshot.py` lines 233-263 (`validate_execution_id`, `_validate_execution_id`), lines 363-385 (`_prepare_staging_dir`), lines 509-522 (`RoRepoSnapshotManager.__post_init__`), lines 524-545 (`RoRepoSnapshotManager.materialize`), and lines 666-680 (`RoRepoSnapshotManager.cleanup`).
   - Test proof: `test_sec_runnr_007_positive_snapshot_containment_and_executor_propagation`, `test_sec_runnr_007_traversal_and_arbitrary_deletion_blocked`, and `test_sec_runnr_007_symlink_containment_and_executor_dispatch_rejection` in `agent/tests/test_sec_runnr_007.py`.

2. **Pass `dispatch.execution_id` from `RunnerJobExecutor` into `RenderedContext`/`agent_spec`, and replace the hardcoded fallback UUID in `CliPipeHarness` with `uuid.uuid4()`**
   - Code: `agent/runners/cli_pipe.py` lines 651-663 and 701-704 (`CliPipeHarness.run`), `agent/context/transition_context.py` line 164 (`RenderedContext.execution_id`), and `agent/remote_runner/executor.py` lines 177-187 and 210-215 (`RunnerJobExecutor.execute_job`).
   - Test proof: `test_sec_runnr_007_positive_snapshot_containment_and_executor_propagation`, `test_sec_runnr_007_symlink_containment_and_executor_dispatch_rejection`, `test_sec_runnr_007_env_modes_and_offline_fixtures`, and `test_sec_runnr_007_concurrent_ro_vfs_mount_snapshot_isolation`.

## Verification & Coverage Evidence

- `agent/tests/test_sec_runnr_007.py` (`-q -W error`): `25 passed in 2.58s`, 0 warnings.
- Runners, Remote Runner, Context & Security Regression Suites (`-q -W error`): `253 passed in 13.69s`, 0 warnings.
- Full `agent/tests/` Regression Suite (`pytest agent/tests/ -q`): `1187 passed, 3 warnings in 40.72s` (the 3 warnings are pre-existing in unrelated `test_validate_sparkle.py` and `test_router_endpoint.py`).
- Combined statement + branch coverage (`coverage report -m` in `docs/qa/KAN-763/unit-test-results.txt`):
  - `agent/context/transition_context.py`: `97%` (207 stmts, 5 miss, 44 branches, 2 partial)
  - `agent/remote_runner/executor.py`: `99%` (100 stmts, 0 miss, 28 branches, 1 partial)
  - `agent/runners/cli_pipe.py`: `98%` (401 stmts, 2 miss, 148 branches, 7 partial)
  - `agent/runners/repo_snapshot.py`: `95%` (330 stmts, 11 miss, 134 branches, 10 partial)
  - `agent/tests/test_sec_runnr_007.py`: `99%` (194 stmts, 1 miss, 14 branches, 1 partial)
  - Total across measured files: `98%`
- All 5 static gates in `docs/qa/KAN-763/build-check.txt` exited `0`:
  - `uv run ruff check .`: All checks passed
  - `uv run ruff format --check .`: 4175 files already formatted
  - `uv run mypy`: Success: no issues found in 1699 source files
  - `uv run lint-imports`: Contracts: 2 kept, 0 broken
  - `uv run python -m scripts.check_no_dashes --all`: exit 0
