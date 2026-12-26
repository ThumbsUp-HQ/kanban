# Verification Proof Packet - KAN-915 (`[KB-CI-DEP-AUDIT-01]`)

- **Branch / Commit Base:** `1f4a241c`
- **Pinned Scanner Digest:** `ghcr.io/google/osv-scanner@sha256:d643fe87a1690564aad3675d994a2b602b03ac8284f54ee832b2222d0c0c2612` (`v2.8.1` / `latest`, `Apache-2.0`, verified from `ghcr.io/v2/google/osv-scanner/manifests/latest` and `manifests/v2.8.1`)
- **UI Specialist Review:** `N/A` (Non-UI CI Script Ticket)
- **API/CI Specialist Review:** `Attached and APPROVED`

## Round-2 Remediation Summary
1. `_extract_pkg_findings` (`scripts/ci/python_dep_audit.py#L654-L690`) now validates `id`, `package.name`, `package.version`, and `package.ecosystem` with explicit `isinstance(..., str)` checks so JSON `null` (`None`) or non-string values fail closed with `PythonDepAuditError` instead of coercing to `"None"`. Negative tests added in `scripts/tests/test_python_dep_audit.py`.
2. `build_osv_scan_cmd` (`scripts/ci/python_dep_audit.py#L532-L586`) mounts DinD workspaces read-only via `--volumes-from <hostname>:ro`, and `_default_runner` (`#L734-L750`) enforces `timeout=DEFAULT_SUBPROCESS_TIMEOUT_SECONDS` (`300s`).
3. Every `Turn-1 Primary Source Files` row below is strictly `< 95` lines and covers `_validate_requirement_line`, `build_osv_scan_cmd` hardening flags, OpenVEX filtering, and `test_real_repo_uv_lock_validate_only_and_uv_export_parity` assertions.

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/ci/python_dep_audit.py` | `#L414-L505` | `_validate_requirement_line`, `parse_and_validate_requirements`, and `cross_check_lock_and_requirements` |
| `scripts/ci/python_dep_audit.py` | `#L532-L586` | `build_osv_scan_cmd` hardening flags (`--read-only`, `--tmpfs`, `:ro`, `--volumes-from <host>:ro`) |
| `scripts/ci/python_dep_audit.py` | `#L631-L720` | OpenVEX exact `(ID, package, version)` waivers, strict string `_extract_pkg_findings`, and JSON filtering |
| `.forgejo/workflows/ci.yml` | `#L45-L85` | `license-gate` wiring: `uv export`, `py-dep-audit`, and `if: always()` cleanup before Dash upload |
| `scripts/tests/test_python_dep_audit.py` | `#L125-L185` | `test_real_repo_uv_lock_validate_only_and_uv_export_parity` assertions and direct script invocation |
| `scripts/tests/test_ci_workflow.py` | `#L1020-L1050` | `test_forgejo_license_gate_wires_python_dep_audit_and_cleanup` CI workflow wiring regression test |
