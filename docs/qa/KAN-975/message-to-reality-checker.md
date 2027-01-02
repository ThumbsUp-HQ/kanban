# KAN-975 Verification Packet (SEC-CICD-005)

Ticket: `KAN-975` (`[SEC-CICD-005] Harden CI ssh-keygen Shim, OpenVEX Waiver Validation, and Trivy/OSV/Sonar Containers`)
Branch: `fix/kan975-r2` (base `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`; feature commit `7f2dd1e95`)
Environment Note: Read-only QA gate environment. Non-DB CI/security tests ran with `--noconftest` because `/tmp/kb-pgsock` is owned by UID 999 (expected 1000) in this shared worktree host.
UI Screenshots: `screenshots/ = N/A - Non-UI Ticket`
Specialist Review Note: `docs/qa/KAN-975/api-specialist-review.md` (`33` lines) is preserved intact for fresh replacement against merged HEAD. `docs/qa/KAN-975/ui-specialist-review.md` (`1` line) is `N/A - Non-UI Ticket`.

## First-Step Direct Read List

Read these exact files on disk first (all line counts verified from current `fix/kan975-r2` working tree):

1. `docs/qa/KAN-975/primary-source-excerpts.md` (`222` lines) - verbatim 1-indexed excerpts from disk (`EXCERPT_MISMATCHES=0`) covering `scripts/ci/bin/ssh-keygen`, `scripts/ci/run_sonar_scan.py`, and `security/openvex.json`.
2. `scripts/ci/bin/ssh-keygen` (`666` lines) - CI-only Ed25519 shim (`_read_ssh_str` `L56-L66`, `_validate_wire_pubkey` `L76-L80`, `_write_file_exclusive` `L115-L131`, `_parse_sig_inner` `L156-L168`, `_parse_sig_file` `L182-L209`, `_parse_signer_options` `L260-L284`, `_signer_allows` `L362-L374`, `_extract_y_op` `L397-L413`, `main` `L647-L662`).
3. `security/openvex.json` (`31` lines) - CVE-2026-137940 `not_affected` entry with future expiration `"2027-06-30T00:00:00Z"` and pinned `pkg:pypi/pillow@13.0.0`.
4. `docs/qa/KAN-975/unit-test-results.txt` (`143` lines) - fresh `-v -W error` pytest output with `COVERAGE_CORE=ctrace` branch coverage (`STEP_EXIT=0`, `EXIT=0`).
5. `docs/qa/KAN-975/build-check.txt` (`44` lines) - fresh `make check` 7/7 output (`STEP_EXIT=0` per step, overall `EXIT=0`).
6. `scripts/tests/test_ci_ssh_keygen.py` (`586` lines, `8` tests) - atomic key perms, `-Y` verb gate, wire-format bounds, `allowed_signers` fail-closed parsing, in-process CLI & cleanup.
7. `scripts/tests/test_sonar_scan.py` (`686` lines, `11` tests) - SHA256-pinned docker argv, token scrubbing, hardening flags, normalization & validation error paths.
8. `scripts/tests/test_trivy_gate.py` (`1150` lines, `12` tests) - OpenVEX validation, ephemeral-pr tarball scan, trusted-push flock, image pinning, symlink & PR base ref guards.
9. `scripts/tests/test_python_dep_audit.py` (`1690` lines, `11` tests) - `uv.lock` / `requirements.txt` hardening, OSV container flags, OpenVEX exact filtering, image pinning & PR base ref guards.
10. Supporting source files (full context if needed): `scripts/ci/run_sonar_scan.py` (`692` lines), `scripts/ci/run_trivy_gate.py` (`1175` lines), `scripts/ci/python_dep_audit.py` (`1292` lines).

## AST-Verified Case-Level Test Mapping

All line numbers extracted directly via Python `ast.parse` on current HEAD:

| Security Control / File | Test File | AST Test Function & Line |
| :--- | :--- | :--- |
| `ssh-keygen`: atomic `O_EXCL`/`0o600` key creation, no overwrite/symlink | `scripts/tests/test_ci_ssh_keygen.py` | `test_keygen_atomic_permissions_and_refuses_overwrite_and_symlinks@L65` |
| `ssh-keygen`: unknown `-Y` verbs rejected before touching `-f` | `scripts/tests/test_ci_ssh_keygen.py` | `test_unknown_y_verbs_fail_immediately_without_touching_f@L107` |
| `ssh-keygen`: sign/verify/find-principals/check-novalidate roundtrip | `scripts/tests/test_ci_ssh_keygen.py` | `test_sign_verify_find_principals_and_check_novalidate_roundtrip@L122` |
| `ssh-keygen`: `allowed_signers` fail-closed option parsing | `scripts/tests/test_ci_ssh_keygen.py` | `test_allowed_signers_options_and_fail_closed_parsing@L266` |
| `ssh-keygen`: wire-format bounds, magic/hash/length, trailing bytes | `scripts/tests/test_ci_ssh_keygen.py` | `test_sshsig_binary_bounds_and_format_rejections@L358` |
| `ssh-keygen`: in-process CLI keygen/sign/verify/find & cleanup | `scripts/tests/test_ci_ssh_keygen.py` | `test_in_process_cli_keygen_and_sign@L437`, `test_in_process_cli_verify_and_find@L471`, `test_io_and_keytype_fail_closed_cleanup@L531` |
| `run_sonar_scan.py`: config validation & path safety | `scripts/tests/test_sonar_scan.py` | `test_validate_config_parses_repo_properties_and_verifies_paths@L58`, `test_invalid_sonar_properties_validation_errors@L314` |
| `run_sonar_scan.py`: hardened pinned docker argv & secret redaction | `scripts/tests/test_sonar_scan.py` | `test_sonar_scan_constructs_sha256_pinned_docker_argv_without_leaking_token@L87`, `test_sonar_scan_redacts_token_from_failure_output_and_rejects_cli_token_flag@L165`, `test_sonar_scan_rejects_malformed_token_unpinned_image_and_path_traversal@L210` |
| `run_sonar_scan.py`: missing token, non-release skip, errors, normalization | `scripts/tests/test_sonar_scan.py` | `test_missing_or_empty_sonar_token_prints_notice_and_exits_zero@L253`, `test_non_release_event_or_branch_skips_upload_cleanly@L286`, `test_timeout_oserror_missing_reports_and_default_runner@L388`, `test_sonar_scope_exclusions_multicriteria_and_coverage_normalization@L523`, `test_sonar_scan_multicriteria_error_paths@L593`, `test_sonar_scan_normalization_error_paths@L637` |
| `run_trivy_gate.py`: OpenVEX baseline, negative cases & expiration | `scripts/tests/test_trivy_gate.py` | `test_validate_openvex_baseline_and_cli_mode@L85`, `test_validate_openvex_accepts_all_not_affected_justifications_and_statuses@L105`, `test_openvex_negative_validation_cases@L389` |
| `run_trivy_gate.py`: ephemeral-pr tarball scan, trusted-push flock, DinD | `scripts/tests/test_trivy_gate.py` | `test_run_trivy_gate_ephemeral_pr_scans_lockfiles_and_images_with_pinned_trivy@L135`, `test_run_trivy_gate_trusted_push_mounts_shared_cache_and_uses_flock@L220`, `test_trusted_push_docker_volume_lock_fallback_paths@L327`, `test_run_trivy_gate_volumes_from_in_dind_ci@L831` |
| `run_trivy_gate.py`: image pin, CI override, symlinks, PR base ref, edge cases | `scripts/tests/test_trivy_gate.py` | `test_sandbox_mode_and_input_validation_fail_closed@L620`, `test_trivy_nonzero_exit_propagates_immediately@L672`, `test_forgejo_workflow_and_ci_docs_wire_trivy_gate_before_dash_upload@L797`, `test_trivy_image_pin_ci_override_symlinks_pr_base_ref_and_lock_timeout@L913`, `test_trivy_edge_error_branches@L1035` |
| `python_dep_audit.py`: `uv.lock` / `requirements.txt` validation & drift | `scripts/tests/test_python_dep_audit.py` | `test_real_repo_uv_lock_validate_only_and_uv_export_parity@L130`, `test_parse_and_validate_uv_lock_rejects_malformed_and_untrusted_entries@L184`, `test_parse_and_validate_uv_lock_traverses_optional_dependencies@L416`, `test_parse_and_validate_requirements_rejects_hostile_directives@L465`, `test_cross_check_lock_and_requirements_detects_all_drift@L544` |
| `python_dep_audit.py`: OSV hardening, exact OpenVEX filtering, image pin & PR base ref | `scripts/tests/test_python_dep_audit.py` | `test_build_osv_scan_cmd_hardening_and_dind_volumes_from@L589`, `test_openvex_exact_filtering_and_offline_json_modes@L637`, `test_run_python_dep_audit_live_runner_and_fail_closed_branches@L1186`, `test_run_python_dep_audit_guards_and_sandbox_enforcement@L1396`, `test_run_python_dep_audit_subprocess_errors_and_unwaived_exit1@L1487`, `test_osv_image_pin_ci_override_symlinks_and_pr_base_ref@L1575` |

## Verification Proof Summary

- **Unit Tests & Coverage (`docs/qa/KAN-975/unit-test-results.txt`, `143` lines, `EXIT=0`):**
  - Core suite (`-v -W error`, `COVERAGE_CORE=ctrace`, `--cov-branch`): `44 passed in 6.48s`, `TOTAL 98%` (`python_dep_audit.py` `98%`, `run_sonar_scan.py` `97%`, `run_trivy_gate.py` `98%`).
  - `scripts/ci/bin/ssh-keygen` (`COVERAGE_CORE=ctrace`, `--branch`): `8 passed in 1.91s`, `TOTAL 96%`.
  - `run_trivy_gate --validate-openvex`: passed (`1 statements`).
  - `python_dep_audit --validate-lock-only`: passed (`122 external packages`).
  - Adjacent tests (`test_pillow_imagemath_forbidden.py`, `test_ci_workflow.py`): `30 passed in 6.27s`.
- **Static & Policy Gate (`docs/qa/KAN-975/build-check.txt`, `44` lines, `7/7`, `EXIT=0`):**
  - `ruff check .` (`STEP_EXIT=0`), `ruff format --check .` (`5103 files already formatted`, `STEP_EXIT=0`), `mypy` (`1963 source files`, `STEP_EXIT=0`), `lint-imports` (`2 kept, 0 broken`, `STEP_EXIT=0`), `check_no_dashes --all` (`STEP_EXIT=0`), `check_docs_taxonomy` (`STEP_EXIT=0`), `check-migrations --static-only` (`139 migrations valid`, single head `p6_72_customizable_rework_breaker_bounds`, `STEP_EXIT=0`).
- **Primary Source Excerpts (`docs/qa/KAN-975/primary-source-excerpts.md`, `222` lines):**
  - Generated programmatically from disk (`read_text().splitlines()`, 1-indexed) with `EXCERPT_MISMATCHES=0`.
- **Diff & Integrity:**
  - `docs/qa/KAN-975/git-diff.patch` - refreshed feature commit diff (`git diff 7f2dd1e95^1..7f2dd1e95 -- . ':(exclude)docs/qa/'`).
  - `docs/qa/KAN-975/changed-files-manifest.txt` - recomputed LAST over all QA packet files (excluding itself), all target files, and all mandated test files (`sha256sum -c`: `0 FAILED`).
