# Verification Proof Packet - KAN-915 (`[KB-CI-DEP-AUDIT-01]`)

- **Branch / Commit Base:** `1f4a241c`
- **Pinned Scanner Digest:** `ghcr.io/google/osv-scanner@sha256:d643fe87a1690564aad3675d994a2b602b03ac8284f54ee832b2222d0c0c2612` (`v2.8.1` / `latest`, `Apache-2.0`, verified from `ghcr.io/v2/google/osv-scanner/manifests/latest` and `manifests/v2.8.1`)
- **UI Specialist Review:** `N/A` (Non-UI CI Script Ticket)
- **API/CI Specialist Review:** `Pending`

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/ci/python_dep_audit.py` | `#L347-L440` | `parse_and_validate_uv_lock` (v1, PyPI registry, SHA256 hashes, workspace members) and requirement continuation/line parser |
| `scripts/ci/python_dep_audit.py` | `#L459-L550` | `parse_and_validate_requirements`, `cross_check_lock_and_requirements`, and hardened Docker `build_osv_scan_cmd` |
| `scripts/ci/python_dep_audit.py` | `#L769-L840` | Fail-closed scanner process evaluation, `--offline-json`, `--validate-lock-only`, and `run_python_dep_audit` |
| `.forgejo/workflows/ci.yml` | `#L45-L85` | `license-gate` job wiring: `uv export`, `py-dep-audit` step, and `if: always()` cleanup before Dash upload |
| `scripts/tests/test_python_dep_audit.py` | `#L125-L170` | Real repo `uv.lock` `--validate-lock-only`, direct CLI invocation, and `uv export` cross-check parity test |
| `scripts/tests/test_ci_workflow.py` | `#L1020-L1050` | `test_forgejo_license_gate_wires_python_dep_audit_and_cleanup` CI workflow wiring regression test |
