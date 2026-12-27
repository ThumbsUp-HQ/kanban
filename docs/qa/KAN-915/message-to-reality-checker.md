# Verification Proof Packet - KAN-915 (`[KB-CI-DEP-AUDIT-01]`)

- **Base Commit (`merge-base`):** `1f4a241c`
- **Code Commit (`HEAD` at test/build run):** `259241c782bfd8a8dbe35fd685b24af31b6f6682`
- **Pinned Scanner Digest:** `ghcr.io/google/osv-scanner@sha256:d643fe87a1690564aad3675d994a2b602b03ac8284f54ee832b2222d0c0c2612` (`v2.8.1`, `Apache-2.0`, verified via `docker buildx imagetools inspect ghcr.io/google/osv-scanner:v2.8.1` in `build-check.txt`)
- **Live OSV-Scanner Result:** `OSV-Scanner Python dependency audit passed (0 unwaived, 1 waived via OpenVEX)` (`EXIT=0`, using `kanban-ci-base:latest` `uv 0.13.7` with `--no-annotate` and hardened Docker flags `--cap-drop=ALL --pids-limit=256`)
- **Live Forgejo CI Run `1342` (`license-gate` job `5198`):** `status: "success"`, `SUMMARY python=120 node=1 violations=0`, `OSV-Scanner Python dependency audit passed (0 unwaived, 1 waived via OpenVEX)`, `Job succeeded` (evidence in `build-check.txt`)
- **UI Specialist Review:** `N/A - Non-UI CI Gate Ticket`
- **API/CI Specialist Review:** Attached and `APPROVED` (`docs/qa/KAN-915/api-specialist-review.md`, Round 3 at `1f59dbbdc74fc5eec6d8663efcaf01ad6405b9b6`, code SHA `259241c782bfd8a8dbe35fd685b24af31b6f6682`).

## Round 3 Remediation Summary (Addressing All RC R2 Findings)
1. **Strict 4-file `git-diff.patch`:** Regenerated from `1f4a241c..259241c782bfd8a8dbe35fd685b24af31b6f6682` covering strictly `.forgejo/workflows/ci.yml`, `scripts/ci/python_dep_audit.py`, `scripts/tests/test_ci_workflow.py`, and `scripts/tests/test_python_dep_audit.py` (`0` references to `drain_cancelled_gate_queue`).
2. **Comment continuation smuggling blocked (`scripts/ci/python_dep_audit.py#L493-L516`):** `_join_continuation_lines` rejects both standalone `# comment \` and inline `... # note \` trailing backslash continuations with `PythonDepAuditError` so comment lines can never swallow the next logical line.
3. **Unicode line separators rejected (`scripts/ci/python_dep_audit.py#L58-L165`):** `_UNICODE_LINE_SEPARATORS` (`0x2028`, `0x2029`) rejected by `validate_clean_string` across all inputs, including when `allow_newlines=True`.
4. **Subprocess exception handling (`scripts/ci/python_dep_audit.py#L955-L978`, `#L1035-L1104`):** Both `_default_runner` and `run_python_dep_audit` catch `(OSError, subprocess.TimeoutExpired)` and convert them to `PythonDepAuditError` (exiting `1` cleanly from `main()`).
5. **Container defense-in-depth & PEP 503 extra normalization (`scripts/ci/python_dep_audit.py#L48-L50`, `#L273-L343`, `#L637-L693`):** Added `--cap-drop=ALL` and `--pids-limit=256` to `build_osv_scan_cmd`; normalized `dependencies[].extra` and `optional-dependencies` keys with `normalize_package_name`, rejecting duplicate normalized keys.
6. **Negative regression tests (`scripts/tests/test_python_dep_audit.py`):** Added tests for `# comment \` / inline `# note \` / nested `# nested comment \` continuations, `U+2028`/`U+2029`, `hg+`/`svn+`/`bzr+`/`file:`, `-r`/`-c`, duplicate normalized extra keys, `--cap-drop=ALL`/`--pids-limit=256`, exit `1` unwaived finding, `TimeoutExpired`, and `FileNotFoundError`.
7. **Complete DoD build & CI proofs (`build-check.txt`, `unit-test-results.txt`):** `34 passed in 5.37s` with `-W error` and `99%` combined stmt+branch coverage (`705` stmts, `4` miss, `276` branches, `8` partial -> `969/981 = 98.78%`); `ruff check`, `ruff format --check`, `mypy`, `check_no_dashes --all`, `secret_scan_gate.py --full-history`, `make -C /home/adamoutler/kanban license`, pinned `rhysd/actionlint@sha256:887a259a5a534f3c4f36cb02dca341673c6089431057242cdc931e9f133147e9`, `kanban-ci-base:latest` `uv 0.13.7` `--no-annotate` export, live `osv-scanner`, and live Forgejo Run `1342` `license-gate` job `5198` all `EXIT=0`.

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/ci/python_dep_audit.py` | `#L45-L60` | `CONTAINER_PIDS_LIMIT` and `_UNICODE_LINE_SEPARATORS` constants |
| `scripts/ci/python_dep_audit.py` | `#L142-L166` | `normalize_package_name` and `validate_clean_string` rejecting `U+2028`/`U+2029` |
| `scripts/ci/python_dep_audit.py` | `#L273-L343` | `_validate_dep_list` and `_validate_optional_dependencies` PEP 503 extra normalization |
| `scripts/ci/python_dep_audit.py` | `#L409-L441` | `_collect_required_non_dev` active `optional-dependencies` extra graph traversal |
| `scripts/ci/python_dep_audit.py` | `#L493-L516` | `_join_continuation_lines` blocking comment backslash continuations |
| `scripts/ci/python_dep_audit.py` | `#L519-L586` | `_validate_requirement_line` and `parse_and_validate_requirements` |
| `scripts/ci/python_dep_audit.py` | `#L637-L693` | `build_osv_scan_cmd` (`--cap-drop=ALL`, `--pids-limit=256`, `--read-only`, `:ro`) |
| `scripts/ci/python_dep_audit.py` | `#L761-L843` | `_require_non_empty_str`, `_require_str_list`, `_validate_affected_entries`, `_extract_group_findings` |
| `scripts/ci/python_dep_audit.py` | `#L844-L934` | `_extract_pkg_findings` and `parse_osv_json_findings` fail-closed JSON parsing |
| `scripts/ci/python_dep_audit.py` | `#L936-L979` | `filter_findings_with_openvex` and `_default_runner` `(OSError, TimeoutExpired)` guard |
| `scripts/ci/python_dep_audit.py` | `#L981-L1033` | `_evaluate_findings` and `_handle_scanner_process` fail-closed exit handling |
| `scripts/ci/python_dep_audit.py` | `#L1035-L1105` | `run_python_dep_audit` sandbox, containment, and `(OSError, TimeoutExpired)` guards |
| `.forgejo/workflows/ci.yml` | `#L45-L85` | `license-gate` wiring: `uv export --no-annotate`, `py-dep-audit`, and `if: always()` cleanup |
| `scripts/tests/test_python_dep_audit.py` | `#L129-L181` | `test_real_repo_uv_lock_validate_only_and_uv_export_parity` and direct invocation |
| `scripts/tests/test_python_dep_audit.py` | `#L416-L463` | `test_parse_and_validate_uv_lock_traverses_optional_dependencies` PEP 503 extra test |
| `scripts/tests/test_python_dep_audit.py` | `#L465-L542` | `test_parse_and_validate_requirements_rejects_hostile_directives` negative tests |
| `scripts/tests/test_python_dep_audit.py` | `#L589-L635` | `test_build_osv_scan_cmd_hardening_and_dind_volumes_from` hardening assertions |
| `scripts/tests/test_python_dep_audit.py` | `#L1332-L1422` | `test_run_python_dep_audit_guards_and_sandbox_enforcement` traversal/symlink/sandbox tests |
| `scripts/tests/test_python_dep_audit.py` | `#L1423-L1508` | `test_run_python_dep_audit_subprocess_errors_and_unwaived_exit1` negative tests |
| `scripts/tests/test_ci_workflow.py` | `#L1023-L1050` | `test_forgejo_license_gate_wires_python_dep_audit_and_cleanup` CI workflow wiring test |
