## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/pyproject.toml` | `L35-L41` | Primary Source |
| `agent/runners/cli_pipe.py` | `L7-L838` | Primary Source |
| `agent/runners/seccomp_cli.kafel` | `L1-L70` | Primary Source |
| `agent/tests/test_sec_runnr_001.py` | `L1-L865` | Test |

---

# Forensic Proof Packet: KAN-666 (SEC-RUNNR-001)

## Vulnerability Summary & Remediation Mapping

KAN-666 (`SEC-RUNNR-001`, `CWE-693`) addressed three security and reliability defects in `agent/runners/cli_pipe.py`:

1. **Fail-Open & Format-Incompatible Seccomp Policy (`NsjailCLISubprocessRunner`):**
   - **Defect:** `NsjailCLISubprocessRunner.__init__` defaulted `seccomp_policy` to relative `Path("deploy/seccomp/sandbox-profile.json")` (OCI JSON incompatible with `nsjail --seccomp_policy` Kafel syntax), and `NsjailCLISubprocessRunner.run` silently omitted `--seccomp_policy` whenever `self.seccomp_policy.exists()` returned `False` (for example when running outside the repository root).
   - **Fix:**
     - Shipped a native Kafel policy at `agent/runners/seccomp_cli.kafel` (`POLICY sandbox_cli { ALLOW { ... ioctl(fd <= 2), socket(family == 1) } } USE sandbox_cli DEFAULT ERRNO(1)`) and registered `runners/*.kafel` in `agent/pyproject.toml` wheel includes.
     - Updated `DEFAULT_SECCOMP_POLICY_PATH` (`agent/runners/cli_pipe.py:L51`) to `Path(__file__).resolve().parent / "seccomp_cli.kafel"` and wired it as the default in `NsjailCLISubprocessRunner.__init__` (`L389`).
     - Added `_read_seccomp_policy_text`, `_validate_kafel_policy_syntax`, and `_validate_kafel_seccomp_policy` (`agent/runners/cli_pipe.py:L107-L202`) called unconditionally in `NsjailCLISubprocessRunner.run` (`L404`): fails closed with `SandboxUnavailableError(code="SANDBOX_UNAVAILABLE_IN_STANDALONE")` when `seccomp_policy` is `None`, missing, unreadable, empty, oversized, OCI/JSON (`{`/`[` or `.json`), `DEFAULT ALLOW`, missing fail-closed `DEFAULT ERRNO/KILL`, missing/empty `ALLOW` block, or allowing any of the 23 forbidden container-escape syscalls.
     - Passed `--seccomp_policy <resolved_abs_path>` unconditionally (`L461`) and added `_is_nsjail_seccomp_rejection` (`L205-L211`, checked at `L488-L493`) so runtime `nsjail` seccomp/Kafel parse failures also raise `SandboxUnavailableError`.
   - **Tests:** `test_sec_runnr_001_positive_kafel_default_and_cli_fixtures`, `test_sec_runnr_001_seccomp_fails_closed_on_missing_or_invalid_policy` (13 cases), `test_sec_runnr_001_oci_json_repo_profile_rejected_and_dir_rejected`, `test_sec_runnr_001_runtime_nsjail_seccomp_rejection_fails_closed`, `test_sec_runnr_001_outside_repo_cwd_and_package_resource_parity`, `test_sec_runnr_001_seccomp_size_limit_and_concurrent_exec`.

2. **Pipe Deadlock & Stream Bounding (`NsjailCLISubprocessRunner._exec_process`):**
   - **Defect:** `_exec_process` stopped draining stdout/stderr once `cap_stdout`/`cap_stderr` was reached before calling `await proc.wait()`, causing children writing >1 MiB stdout or >256 KiB stderr to block on pipe `write()` until `timeout_s` expired. In addition, Python `asyncio` `_UnixSubprocessTransport` waits for unread pipe EOF inside `proc.wait()` even after `SIGKILL`.
   - **Fix:**
     - Replaced `_read_stream` with `_read_stdout_bounded` (`L312-L329`), which immediately calls `_kill_proc_group(proc, pgid)` (`SIGKILL`) and raises `CliStdoutTooLargeError` as soon as `stdout` exceeds `MAX_STDOUT_BYTES` (`1,048,576` bytes).
     - Added `_read_stderr_drained` (`L332-L346`) to retain up to `MAX_STDERR_BYTES` (`262,144` bytes) while draining excess stderr to EOF without deadlocking.
     - Added `_close_proc_transport` and `_cleanup_exec_tasks` (`L284-L309`) to cancel pending pipe tasks, close unread transport pipes after `SIGKILL`, and reap `proc.wait()` cleanly; added `except CliStdoutTooLargeError` handling in `CliPipeHarness.run` (`L700-L717`) to record metadata and `TranscriptCollector` error outcome.
   - **Tests:** `test_sec_runnr_001_oversize_stdout_kills_child_without_deadlock`, `test_sec_runnr_001_exact_stdout_and_stderr_pipe_boundaries`, `test_sec_runnr_001_stream_helpers_none_broken_pipe_and_collector_oversize`.

3. **Substring Verdict Exit Bypass (`CliPipeHarness.run`):**
   - **Defect:** `CliPipeHarness.run` tolerated non-zero CLI exit codes whenever the raw literal substring `"kb-transition-verdict/v1"` appeared anywhere in decoded stdout.
   - **Fix:** Replaced the substring check (`agent/runners/cli_pipe.py:L775-L785`) with strict `parse_verdict_output(result.stdout, ctx)` validation (strict UTF-8 decoding, JSON schema `TransitionVerdict`, constant/exact `verdict_nonce` verification, `allowed_mutable_fields` enforcement, and ambiguity rejection). Only a genuinely valid, nonce-authenticated verdict permits non-zero exit tolerance; otherwise `CliRunnerExitError("CLI_NONZERO_EXIT", ...)` is raised.
   - **Tests:** `test_sec_runnr_001_positive_nonzero_exit_with_valid_verdict` and `test_sec_runnr_001_substring_verdict_exit_bypass_closed` (6 vectors: raw substring, malformed JSON schema, forged nonce, disallowed field update, conflicting verdicts, invalid UTF-8).

## Verification Summary

- **Feature Suite (`-W error`):** `agent/tests/test_sec_runnr_001.py` - 29/29 passed, 0 warnings.
- **Local CLI Validation:** `python -m agent.cli validate-transition --agent-config examples/agents/agy-gate.yaml --ticket-file examples/tickets/kan-142.yaml --repo-path . --from-state "In Review" --to-state "Done" --cassette tests/fixtures/ai/cli_agy_approve.yaml` - exited 0 (`Valid: true`, `decision: approve`).
- **Full Agent + Security Regression Suite:** `agent/tests/` + `tests/security/test_stride_cli_pipe_injection.py` - 1010/1010 passed; `agent/runners/cli_pipe.py` coverage **99%** (372 statements, 1 missed, 134 branches, 6 partial).
- **Static Gates:** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all` - all exited 0 (`docs/qa/KAN-666/build-check.txt` and `docs/qa/KAN-666/build-or-typecheck.txt`).
- **Non-UI / Non-API Declarations:** `ui-specialist-review.md` and `api-specialist-review.md` marked `N/A - Non-UI / Non-API Internal Ticket`.
