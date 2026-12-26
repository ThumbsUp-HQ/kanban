# Verification Proof Packet - KAN-915 (`[KB-CI-DEP-AUDIT-01]`)

- **Base Commit (`merge-base`):** `1f4a241c`
- **Pinned Scanner Digest:** `ghcr.io/google/osv-scanner@sha256:d643fe87a1690564aad3675d994a2b602b03ac8284f54ee832b2222d0c0c2612` (`v2.8.1`, `Apache-2.0`, verified via `docker buildx imagetools inspect ghcr.io/google/osv-scanner:v2.8.1` in `build-check.txt`)
- **Live OSV-Scanner Result:** `OSV-Scanner Python dependency audit passed (0 unwaived, 1 waived via OpenVEX)` (`EXIT=0`, host `uv 0.5.4`; CI `deploy/ci/Dockerfile.ci-base` pins `uv 0.13.7` for `--no-annotate`)
- **UI Specialist Review:** `N/A - Non-UI CI Gate Ticket`
- **API/CI Specialist Review:** `Pending Round 2 backend-architect review`

## Round 2 Remediation Summary
1. Fail-closed OSV-Scanner JSON parsing (`scripts/ci/python_dep_audit.py#L741-L915`): `_require_non_empty_str`, `_require_str_list`, `_validate_affected_entries`, `_extract_group_findings`, `_extract_pkg_findings`, and `parse_osv_json_findings` reject malformed/null/non-string `results[]`, `packages[]`, `package.{name,version,ecosystem}`, `vulnerabilities[]`, `aliases[]`, `affected[].package`, and `groups[].ids` with `PythonDepAuditError`; unlisted `groups[].ids` emit findings fail-closed.
2. Fail-closed scanner exit handling (`scripts/ci/python_dep_audit.py#L976-L1004`): exit `0` with empty or malformed stdout raises `PythonDepAuditError`, exit `1` with empty/malformed/zero-finding stdout raises `PythonDepAuditError`, and any exit code outside `{0, 1}` raises `PythonDepAuditError`.
3. Ecosystem-scoped OpenVEX matching (`scripts/ci/python_dep_audit.py#L916-L931`): `filter_findings_with_openvex` enforces `finding.ecosystem.lower() == "pypi"` before matching PyPI OpenVEX waivers.
4. `optional-dependencies` traversal (`scripts/ci/python_dep_audit.py#L268-L426`): `_validate_dep_list` and `_validate_optional_dependencies` fail closed on malformed `dependencies`/`extra`/`optional-dependencies`, and `_collect_required_non_dev` traverses active requested extras without pulling unused extras or dev dependencies.
5. Sandbox & path-containment guards (`scripts/ci/python_dep_audit.py#L1007-L1066`): `run_python_dep_audit` invokes `resolve_sandbox_mode` directly, rejects mismatched/disallowed `config.sandbox_mode`, removes the unreachable duplicate guard, and enforces `_resolve_contained_path` (blocking `..` traversal and symlink escapes) on `lock_path`, `openvex_path`, and `requirements_path`. Note: this module has no `DEFAULT_OUT_DIR` constant; `DEFAULT_REQUIREMENTS_REL` (`.ci-tmp/py-dep-audit/requirements.txt`) is guarded via `_resolve_contained_path`.
6. Test parity & coverage (`unit-test-results.txt`): `43 passed`, `99%` combined stmt+branch coverage (`677` stmts, `4` miss, `270` branches, `8` partial) with `-W error`. `test_real_repo_uv_lock_validate_only_and_uv_export_parity` passes `--no-annotate` automatically when supported by the installed `uv` binary.

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/ci/python_dep_audit.py` | `#L268-L355` | `_validate_dep_list` and `_validate_optional_dependencies` fail-closed lockfile parsing |
| `scripts/ci/python_dep_audit.py` | `#L397-L430` | `_collect_required_non_dev` active `optional-dependencies` extra graph traversal |
| `scripts/ci/python_dep_audit.py` | `#L619-L672` | `build_osv_scan_cmd` hardening flags (`--read-only`, `--tmpfs`, `:ro`, `--volumes-from <host>:ro`) |
| `scripts/ci/python_dep_audit.py` | `#L741-L823` | `_require_non_empty_str`, `_validate_affected_entries`, and `_extract_group_findings` |
| `scripts/ci/python_dep_audit.py` | `#L824-L915` | `_extract_pkg_findings` and `parse_osv_json_findings` fail-closed JSON parsing |
| `scripts/ci/python_dep_audit.py` | `#L916-L1004` | `filter_findings_with_openvex` PyPI ecosystem guard and `_handle_scanner_process` |
| `scripts/ci/python_dep_audit.py` | `#L1007-L1066` | `run_python_dep_audit` `resolve_sandbox_mode` and path/symlink containment guards |
| `.forgejo/workflows/ci.yml` | `#L45-L85` | `license-gate` wiring: `uv export --no-annotate`, `py-dep-audit`, and `if: always()` cleanup |
| `scripts/tests/test_python_dep_audit.py` | `#L129-L182` | `test_real_repo_uv_lock_validate_only_and_uv_export_parity` and direct script invocation |
| `scripts/tests/test_python_dep_audit.py` | `#L408-L456` | `test_parse_and_validate_uv_lock_traverses_optional_dependencies` positive extra test |
| `scripts/tests/test_python_dep_audit.py` | `#L1291-L1366` | `test_run_python_dep_audit_guards_and_sandbox_enforcement` traversal/symlink/sandbox tests |
| `scripts/tests/test_ci_workflow.py` | `#L1020-L1050` | `test_forgejo_license_gate_wires_python_dep_audit_and_cleanup` CI workflow wiring test |
