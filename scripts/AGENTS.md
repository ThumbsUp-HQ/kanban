# Scripts & CI Gates Manifest (`scripts`)

## Responsibility
CI/CD execution wrappers, `flock`-serialized Docker runners, security/policy gates, test database lifecycle helpers, and release automation:
- CI container & Dash helpers (`scripts/ci/with_ci_base.sh`, `upload_dash_log.sh`, `local_parallel_gate.py`, `run_and_log.sh`, `audit_ci_cutover.py`, `cold_boot_smoke_gate.sh`, `verify_github_security_policy.sh`).
- Security & static analysis gates (`scripts/ci/secret_scan_gate.py`, `run_trivy_gate.py`, `run_sonar_scan.py`, `sign_with_cosign.py`, `forgejo_pre_receive_secret_gate.sh`).
- Repository policy checkers (`scripts/license_gate.py`, `scripts/perf_budget_gate.py`, `scripts/check_no_dashes.py`, `scripts/check_compose_networks.py`, `scripts/check_docs_taxonomy.py`).
- Local hermetic test database lifecycle (`scripts/testdb_up.sh`, `scripts/testdb_down.sh`) and release tagging/publishing (`scripts/release/compute_release_tags.py`, `publish_github_release.py`).

## Depends On
- Root `pyproject.toml`, `uv.lock`, `deploy/compose/`, `deploy/ci/Dockerfile.ci-base`, and `docs/` taxonomy/policy rules.

## Depended On By
- Forgejo/GitHub Actions CI workflows, local pre-push verification (`local_parallel_gate.py`), and `scripts/tests/` unit suites.

## Inbound Contracts
- Invoked via `uv run python ...` or `bash scripts/...` with repository-relative paths and zero hardcoded secrets.
- `scripts/check_no_dashes.py --all` walks `docs/` and `.agents/` (`.md`, `.yaml`, `.yml`, `.toml`, `.txt`) for forbidden Unicode dashes (`\u2014`, `\u2013`); explicit paths outside those directories must be passed as positional arguments.
- `scripts/ci/secret_scan_gate.py --staged` scans staged files for leaked credentials.

## Outbound Contracts
- Deterministic exit codes (`0` pass, non-zero fail-closed on license, secret, dash, network, Trivy, Sonar, or perf-budget violations).
- Serialized `flock` locks inside `with_ci_base.sh` preventing concurrent Docker build/test resource contention.

## Performance Budgets
- Policy checkers (`check_no_dashes.py`, `secret_scan_gate.py`, `license_gate.py`, `check_compose_networks.py`) complete in < 5s locally.
- `local_parallel_gate.py` batches lint/type/unit checks for fast developer feedback.

## Failure Modes
- Any `GPL`/`AGPL`/`LGPL`/`SSPL` runtime dependency fails `license_gate.py`.
- Any Unicode em-dash (`\u2014`) or en-dash (`\u2013`) in guarded instruction files fails `check_no_dashes.py`.
- Any leaked credential pattern or high/critical unwaived CVE fails `secret_scan_gate.py` or `run_trivy_gate.py`.
