## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/runners/cli_pipe.py` | `L205-L266, L477-L488` | Primary Source |
| `agent/runners/repo_snapshot.py` | `L27-L632` | Primary Source |
| `agent/tests/runners/test_repo_snapshot.py` | `L48-L76, L80-L92` | Test |
| `agent/tests/test_sec_runnr_002.py` | `L1-L493` | Test |

---

# Forensic Proof Packet: KAN-667 (SEC-RUNNR-002)

## Vulnerability Summary & Remediation Mapping

KAN-667 (`SEC-RUNNR-002`, `CWE-74`) closed protobuf text-format (`pbtxt`) configuration injection via untrusted repository filenames in `RoRepoSnapshotManager` and `NsjailCLISubprocessRunner`:

1. **Physical Deletion of Discovered Secret Targets (`agent/runners/repo_snapshot.py`):**
   - **Defect:** `RoRepoSnapshotManager.materialize()` kept `.env*`, `*.pem`, and `*.key` files on disk inside `staging_dir` and emitted dynamic `mount { dst: "/workspace/repo/<target>" ... }` pbtxt entries for every discovered filename without escaping quotes, backslashes, or newlines.
   - **Fix:**
     - Added `_purge_discovered_secret_files(staging_dir, targets)` (`agent/runners/repo_snapshot.py:L84-L121`), invoked in `RoRepoSnapshotManager.materialize()` (`L309-L312`), which physically unlinks/deletes all discovered `.env*`, `*.pem`, and `*.key` files and directories from `staging_dir` (including read-only `0555` directories via temporary owner `0700` chmod, while enforcing `is_relative_to(staging_root)` containment and rejecting `..`/absolute paths with `INVALID_SNAPSHOT_TARGET`).
     - Retained only the fixed static `.git/config` and `.git/hooks` 0000 whiteout mount entries in `self.whiteout_targets`, eliminating untrusted repo filenames from `nsjail` pbtxt config generation while preserving `whiteout_count > 0` telemetry.
     - Updated `agent/tests/runners/test_repo_snapshot.py:L51-L91` (`test_case_4_ro_repo_snapshot_and_whiteouts`) to assert that `.env`, `config/.env.local`, `tls/private.key`, and `certs/ca.pem` are physically deleted from `staging_dir` (`purged_secret_targets`) and absent from `generate_nsjail_config()`, while `.git/config` and `.git/hooks` 0000 whiteouts remain intact.

2. **Strict Fail-Closed `pbtxt` Path & `execution_id` Validation (`agent/runners/repo_snapshot.py`):**
   - Added `validate_pbtxt_path(raw_path, field_name=...)` (`L35-L64`) rejecting empty strings, control characters (`< 0x20` and `0x7F`, including `\n`, `\r`, `\t`, `\0`), `"`, `'`, `\`, and `..` traversal segments with `RepoSnapshotError(code="INVALID_PBTXT_PATH")`.
   - Added `_validate_execution_id` (`L67-L74`) and `_prepare_staging_dir` (`L124-L141`) validating `execution_id` and enforcing `staging_dir.resolve().is_relative_to(base_root)` (`INVALID_EXECUTION_ID`).
   - Enforced `validate_pbtxt_path` on both `snapshot_path` (`L331-L334`) and every `whiteout_target` (`L364-L367`) in `RoRepoSnapshotManager.generate_nsjail_config()`.

3. **Defense-in-Depth `mount_spec` Verification (`agent/runners/cli_pipe.py`):**
   - Added `_validate_nsjail_pbtxt_config` (`agent/runners/cli_pipe.py:L215-L243`) and `_write_nsjail_config_file` (`L246-L260`), invoked unconditionally in `NsjailCLISubprocessRunner.run` (`L480-L484`) with `zeroize_bytearray(token_ba)` on rejection.
   - Fails closed with `SandboxUnavailableError(code="SANDBOX_UNAVAILABLE_IN_STANDALONE")` if `mount_spec` contains `\`, disallowed control characters, `rw: true`, or malformed/multi-line quoted strings.

## Verification Summary

- **Feature Suite (`-W error`):** `agent/tests/test_sec_runnr_002.py` - 29/29 passed, 0 warnings.
- **Local CLI Validation:** `python -m agent.cli validate-transition --agent-config examples/agents/agy-gate.yaml --ticket-file examples/tickets/kan-142.yaml --repo-path . --from-state "In Review" --to-state "Done" --cassette tests/fixtures/ai/cli_agy_approve.yaml` - exited 0 (`Valid: true`, `decision: approve`).
- **Full Agent + Security Regression Suite:** `agent/tests/` + `tests/security/test_stride_cli_pipe_injection.py` - 1039/1039 passed; `agent/runners/cli_pipe.py` coverage **98%**, `agent/runners/repo_snapshot.py` coverage **98%**.
- **Static Gates:** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all` - all exited 0 (`docs/qa/KAN-667/build-check.txt` and `docs/qa/KAN-667/build-or-typecheck.txt`).
- **Non-UI / Non-API Declarations:** `ui-specialist-review.md` and `api-specialist-review.md` marked `N/A - Non-UI / Non-API Internal Ticket`.
