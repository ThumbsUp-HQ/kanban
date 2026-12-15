# API Specialist Review - KAN-834

**Status:** N/A - Non-API CI Pipeline & Static Analysis Telemetry Ticket

## Scope Assessment
KAN-834 introduces SonarQube Cloud configuration (`sonar-project.properties`), dual-stack coverage export (`coverage.xml` + `kanban/web/coverage/lcov.info`), a hardened container scanner CLI (`scripts/ci/run_sonar_scan.py`), Forgejo CI wiring (`.forgejo/workflows/ci.yml`), and CI documentation (`docs/CI.md`).

- **HTTP / FastAPI Routes Modified:** None (`0` files under `kanban/api/` or `mcp/` touched).
- **MCP Tool Surface Modified:** None.
- **OpenAPI Schema Drift:** None.
- **CLI / Environment Boundary Security (`scripts/ci/run_sonar_scan.py`):**
  - `SONAR_TOKEN` is read exclusively from `os.environ` and passed to `sonarsource/sonar-scanner-cli` via `-e SONAR_TOKEN` environment inheritance (never embedded in `docker run` argv; `--token` CLI flag is rejected with `SystemExit(2)`).
  - Scanner container image is pinned by immutable SHA256 digest (`sonarsource/sonar-scanner-cli@sha256:46341f2c2dc560381414e90347885f5cddc716db080adcbafc1cac13e1473094`).
  - Uploads are restricted to `push` events on `refs/heads/main` or `refs/tags/v*`; missing `SONAR_TOKEN` exits `0` with a notice so local and PR runs never break; captured `stdout`/`stderr` streams scrub `SONAR_TOKEN` and `Bearer` headers to `[REDACTED]`.
