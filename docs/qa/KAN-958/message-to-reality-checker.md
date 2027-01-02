# KAN-958 Verification Packet: Harden repo_path_guard, Snapshot Whiteout Parity, Mirror Containment, and Runner Base64 Scrubbing

## First-Step Direct Read List

Read-only QA gate environment: rely on the verbatim excerpts, raw logs, and manifest digests below. Do NOT execute destructive probes against `k.hackedyour.info` or `192.168.1.101`. `screenshots/ = N/A - Non-UI Ticket`.

Start Turn 1 with these exact bounded reads (exact disk line counts verified on `dc2af21eb0113e0df62b5039006bd247cb7df520`):

1. `docs/qa/KAN-958/primary-source-excerpts.md` (`236` lines, `L1-L236`) - programmatically extracted verbatim 1-indexed excerpts from disk (`VERIFIED_LINES=197`, `EXCERPT_MISMATCHES=0`), including full `agent/tools/repo_path_guard.py:L59-L177` (`_validate_raw_path`, `_strip_benign_prefix`, `normalize_repo_relpath`, `is_secret_repo_path`) plus key snippets of `repo_tools.py`, `repo_snapshot.py`, `cli_pipe.py`, `in_app_sdk.py`, `kanban/storage_contracts.py`, `hub.py`, `remote_runners.py`, and `executor.py`.
2. `docs/qa/KAN-958/unit-test-results.txt` (`851` lines; **summary, `EXIT=0`, and per-module branch coverage right at `L1-L21`**, CLI probes at `L23-L51`) - unfiltered `COVERAGE_CORE=ctrace uv run --no-sync coverage run --branch -m pytest -v -W error` (ZERO `-W 'ignore:...'` flags!) across 41 test files including all 4 mandated suites (`test_repo_tools.py`, `test_repo_snapshot.py`, `test_hub.py`, `test_storage_and_url_contracts.py`) plus `test_repo_path_guard.py`: `647 passed in 59.12s`, `PYTEST_EXIT=0`, `COVERAGE_EXIT=0`, `CLI_EXIT=0`, literal `EXIT=0`.
3. `docs/qa/KAN-958/build-check.txt` (`53` lines, `L1-L53`) - full `7/7` `make check` on `dc2af21eb0113e0df62b5039006bd247cb7df520` (every `STEP_EXIT=0`, literal `EXIT=0`).
4. `docs/qa/KAN-958/api-specialist-review.md` (`36` lines, `L1-L36`) - substantive `file:line` security audit of all 6 target modules + `kanban/storage_contracts.py` (with `<MERGED_SHA>` stamp placeholder for merge-time stamping).
5. `docs/qa/KAN-958/manifest-verify.txt` - `sha256sum -c` verification output over all **`47`** entries in `docs/qa/KAN-958/changed-files-manifest.txt` (all `38` commit-scoped files in `git-diff.patch` + `2` `STOR-03` contract files + `7` `docs/qa/KAN-958/*` artifacts; `FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).
6. `docs/qa/KAN-958/ui-specialist-review.md` (`1` line, `L1-L1`) - `N/A - Non-UI Ticket`.

For direct source verification on large files, always pass explicit `start_line`/`end_line` windows:
- `agent/harnesses/in_app_sdk.py` (`3,240` lines): `L2698-L2707` (`raw_allowed_root` / `allowed_mirror_root`)
- `agent/runners/cli_pipe.py` (`868` lines): `L651-L655` (`allowed_mirror_root` / `resolve_git_mirrors_dir()`)
- `kanban/runners/hub.py` (`885` lines): `L69`, `L289-L300`, `L708-L724`, `L859` (strict base64 decode-before-scrub)
- `agent/tools/repo_tools.py` (`1,022` lines): `L101-L104`, `L140-L147`, `L667`, `L901-L904`, `L958-L961`, `L1009-L1015` (`.direnv` excludes, `GIT_LITERAL_PATHSPECS`, `:(literal)`)
- `agent/runners/repo_snapshot.py` (`754` lines): `L226-L230`, `L255`, `L529-L539` (`STOR-03` containment and whiteouts)
- `kanban/storage_contracts.py` (`600` lines): `L66`, `L177-L178`, `L507-L511` (`STOR-03` contract & `resolve_git_mirrors_dir`)
- `agent/tools/repo_path_guard.py` (`177` lines): `L10`, `L59-L177` (full unified `SECRET_PATH_PATTERNS` & pathspec magic guard)

## Summary of Verified Implementation (Base `dc2af21eb0113e0df62b5039006bd247cb7df520`)

1. **Unified `SECRET_PATH_PATTERNS` & Pathspec Magic Guard (`agent/tools/repo_path_guard.py`, `agent/tools/repo_tools.py`):**
   - `agent/tools/repo_path_guard.py:L10` imports `SECRET_PATH_PATTERNS` directly from `kanban.ops.qa_packet_verifier:L117-L126` (single source of truth; preserves `agent -> mcp -> kanban -> database` import-linter contract).
   - Blocks `.envrc`, `.env_*`, `.env-*`, `.direnv`, `.direnv/*`, and `*/.direnv/*`.
   - Rejects leading `:` and `^` Git pathspec magic in `_validate_raw_path` (`L86-L87`), after `_strip_benign_prefix` (`L122-L126`), and after normalization (`L142-L144`) with `REPO_PATH_INVALID`.
   - Sets `GIT_LITERAL_PATHSPECS=1` in `_CLEAN_GIT_ENV` (`L140-L147`). For `grep`, `log`, and `diff` (`L901-L904`, `L958-L961`, `L1009-L1015`), prefixes `:(literal){norm_path}` and passes `literal_pathspecs=False` (`_EXCLUDE_GIT_ENV`) so Git honors `_SECRET_PATH_EXCLUDES`.
2. **Snapshot Whiteout Parity & `STOR-03` Mirror Containment (`agent/runners/repo_snapshot.py`, `agent/runners/cli_pipe.py`, `agent/harnesses/in_app_sdk.py`, `kanban/storage_contracts.py`):**
   - `discover_whiteout_targets` (`L529-L539`) uses `is_secret_repo_path` (plus `.env` prefix guard preserving `SEC-RUNNR-002`).
   - `validate_mirror_containment` (`L226-L230`, `L255`) enforces `STOR-03` via `kanban.storage_contracts.resolve_git_mirrors_dir()` (`L507-L511`) with zero writable `<tempdir>` or `None` fallback across `RoRepoSnapshotManager.materialize()`, `CliPipeHarness.run()` (`L651-L655`), and `InAppSdkHarness._run_inner()` (`L2698-L2707`).
   - Removes untrusted `ctx.yaml_bytes` `repo_context:` fallback in `CliPipeHarness.run()`.
   - Resolves `allowed_mirror_root` from both dict and non-dict ORM `AgentDefinition` objects in `InAppSdkHarness._run_inner()`.
   - Zero modifications made to `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` or any Reality Checker instructions.
3. **Decode Runner Base64 Before Scrubbing (`kanban/runners/hub.py`):**
   - `_decode_b64_strict` (`L289-L300`) enforces pre-decode length cap `((max_bytes + 2) // 3) * 4`, `base64.b64decode(raw_ascii, validate=True)`, `binascii.Error` fail-closed `INVALID_RUNNER_BASE64`, and post-decode byte cap.
   - `_handle_job_result` (`L708-L724`) pops `stdout_b64` and `stderr_b64` prior to `scrub_transcript_payload` so regex scrubbing never corrupts base64 tokens before decoding.
   - `dispatch_job` (`L859`) decodes with `MAX_POST_SCRUB_STREAM_BYTES = MAX_DECODED_STREAM_BYTES * 4` (`L69`).
   - `kanban/api/v1/remote_runners.py:L986-L993` catches `RemoteRunnerExecutionError` and closes WS with `4401`.
   - `agent/remote_runner/executor.py:L195-L198` strips untrusted WSS `allowed_mirror_root` and pins `mount_root`.
   - `agent/cli_commands/validate_transition.py:L1841, L1959` pins `allowed_mirror_root` to resolved CLI repo path (`2,239` lines).

## AST-Verified Case-Level Test Mapping

| Case Type | Target Requirement | Test (`path::function`) | AST Range |
| :--- | :--- | :--- | :--- |
| Positive | Valid relative repo paths normalized | `agent/tests/tools/test_repo_path_guard.py::test_normalize_repo_relpath_valid` | `L17-L26` |
| Negative | Path traversal rejected | `agent/tests/tools/test_repo_path_guard.py::test_normalize_repo_relpath_traversal_rejected` | `L29-L41` |
| Negative | Option injection rejected | `agent/tests/tools/test_repo_path_guard.py::test_normalize_repo_relpath_option_injection_rejected` | `L44-L50` |
| Negative | Absolute paths rejected | `agent/tests/tools/test_repo_path_guard.py::test_normalize_repo_relpath_absolute_paths_rejected` | `L53-L59` |
| Negative | Leading `:` and `^` Git pathspec magic rejected | `agent/tests/tools/test_repo_path_guard.py::test_normalize_repo_relpath_rejects_git_pathspec_magic` | `L185-L189` |
| Boundary | Single-source `SECRET_PATH_PATTERNS` parity | `agent/tests/tools/test_repo_path_guard.py::test_secret_path_patterns_single_source_of_truth` | `L150-L161` |
| Negative | Secret path detection (`.envrc`, `.direnv`, etc.) | `agent/tests/tools/test_repo_path_guard.py::test_is_secret_repo_path_detection` | `L94-L131` |
| Positive | Non-secret paths allowed | `agent/tests/tools/test_repo_path_guard.py::test_is_secret_repo_path_non_secret` | `L134-L147` |
| Positive | Snapshot whiteouts match unified secret patterns | `agent/tests/runners/test_repo_snapshot.py::test_discover_whiteout_targets_unified_secret_patterns` | `L265-L321` |
| Negative | Mirror containment fail-closed on symlink escape | `agent/tests/runners/test_repo_snapshot.py::test_validate_mirror_containment_fail_closed` | `L324-L376` |
| Boundary | Whiteout target limit exceeded | `agent/tests/runners/test_repo_snapshot.py::test_discover_whiteout_targets_boundary_limit_exceeded` | `L100-L113` |
| Boundary | Strict base64 decode edge cases | `kanban/tests/runners/test_hub.py::test_decode_b64_strict_edge_cases` | `L60-L100` |
| Positive | Scrub decoded plaintext and preserve valid UTF-8 | `kanban/tests/runners/test_hub.py::test_decode_validate_and_scrub_b64_secrets_and_unicode` | `L103-L121` |
| Positive | Adversarial base64 matching `_RE_AWS_ACCESS_KEY` (`ASIA...`) decoded before scrubbing | `kanban/tests/runners/test_hub.py::test_handle_job_result_does_not_corrupt_base64_matching_secret_prefix` | `L153-L179` |
| Negative | Reject malformed and oversized base64 frames | `kanban/tests/runners/test_hub.py::test_handle_job_result_rejects_malformed_and_oversized_base64` | `L183-L236` |
| Boundary | Allow post-scrub redaction expansion | `kanban/tests/runners/test_hub.py::test_dispatch_job_allows_post_scrub_redaction_expansion` | `L281-L324` |
| Boundary | Canonical `STOR-03` registry completeness & zero `/tmp` defaults | `kanban/tests/contracts/test_storage_and_url_contracts.py::test_contract_registries_complete_and_zero_tmp_defaults` | `L247-L286` |
| Positive | Tree/grep/log exclude secrets in multi-turn harness | `tests/agent/test_in_app_sdk_multiturn.py::test_tree_grep_log_exclude_secrets` | `L453-L463` |
| Negative | Expanded secret paths blocked in multi-turn harness | `tests/agent/test_in_app_sdk_multiturn.py::test_expanded_secret_paths` | `L447-L450` |
| Positive | Replay pass scenario with pinned `allowed_mirror_root` | `tests/integration/test_ollama_transition_gate_replay.py::test_replay_pass_scenario` | `L309-L349` |
| Positive | E2E transition gate reject-rework-accept loop | `tests/workflows/test_e2e_transition_gate_rework_loop.py::test_e2e_transition_gate_reject_rework_accept_loop` | `L136-L540` |

## Fresh Verification Results

- **Pytest (41 files, unfiltered `-W error`, isolated `kan958r3` PG16):** `647 passed in 59.12s`, `PYTEST_EXIT=0`, `COVERAGE_EXIT=0`, `CLI_EXIT=0`, literal `EXIT=0` (`docs/qa/KAN-958/unit-test-results.txt:L1-L21`).
  - Transparent disclosure: ZERO `-W 'ignore:...'` flags were passed. Third-party `.venv/lib/python3.12/site-packages/google/genai/types.py` bytecode was pre-compiled once via `py_compile` before pytest so its upstream docstring `SyntaxWarning` (`invalid escape sequence '\/'` at `L18270`/`L18308`) did not abort collection.
  - Transparent disclosure: temporary host `pg_dump`/`pg_restore` shims pinned explicitly to `kan958r3-pg-test-1` were passed via `PATH` to avoid a cross-worker container-selection race in `test_storage_and_url_contracts.py::_ensure_pg_client_bins`; zero test-harness files were modified.
  - **Branch coverage (`TOTAL 96%`, all 6 target modules `>=95%`, `docs/qa/KAN-958/unit-test-results.txt:L11-L21`):**
    - `agent/tools/repo_path_guard.py`: `98%`
    - `agent/runners/cli_pipe.py`: `97%`
    - `kanban/runners/hub.py`: `97%`
    - `agent/harnesses/in_app_sdk.py`: `96%`
    - `agent/runners/repo_snapshot.py`: `96%`
    - `agent/tools/repo_tools.py`: `95%`
- **CLI DoD probes (`docs/qa/KAN-958/unit-test-results.txt:L23-L51`):**
  - `uv run --no-sync kanban-agent validate-tool-call --verbose-tools` -> `Valid: true (valid: true) | Status: ok`, `STEP_EXIT=0`.
  - 6/6 pathspec-magic probes (`:!secret`, `./:!/secret`, `./:(glob).env`, `/workspace/repo/:(top).env`, `^secret`, `./^secret`) -> `REPO_PATH_INVALID`, `STEP_EXIT=0`.
- **Full `make check` (`7/7`, `docs/qa/KAN-958/build-check.txt:L1-L53`):**
  - `ruff check .` (`STEP_EXIT=0`), `ruff format --check .` (`5,117` files, `STEP_EXIT=0`), `mypy` (`1,963` source files, `STEP_EXIT=0`), `lint-imports` (`1,741` files, `2` kept / `0` broken, `STEP_EXIT=0`), `check_no_dashes --all` (`STEP_EXIT=0`), `check_docs_taxonomy` (`STEP_EXIT=0`), `check-migrations --static-only` (`139` migrations valid, head `p6_72_customizable_rework_breaker_bounds`, `STEP_EXIT=0`), literal `EXIT=0`.
- **Complete Manifest & Verification:** `docs/qa/KAN-958/git-diff.patch` preserves the complete 38-file KAN-958 diff (excluding `docs/qa/`); `docs/qa/KAN-958/changed-files-manifest.txt` (`47` entries) recomputed last and verified into `docs/qa/KAN-958/manifest-verify.txt` (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).
- **Specialist Review Status:** `docs/qa/KAN-958/api-specialist-review.md` contains the full `file:line` security audit body with `<MERGED_SHA>` placeholder for merge-time stamping.
