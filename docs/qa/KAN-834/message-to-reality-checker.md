## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `sonar-project.properties` | `L1-L22` | Primary Source (SonarQube Cloud config) |
| `kanban/web/vitest.config.ts` | `L17-L22` | Primary Source (Vitest LCOV reporter) |
| `scripts/ci/run_sonar_scan.py` | `L1-L471` | Primary Source (Hardened Sonar scanner CLI) |
| `.forgejo/workflows/ci.yml` | `L160-L170, L462-L521` | Primary Source (Forgejo CI export & Sonar gate) |
| `docs/CI.md` | `L23-L36, L47-L51, L121-L126` | Documentation |
| `scripts/tests/test_sonar_scan.py` | `L1-L494` | Test |
| `scripts/tests/test_ci_workflow.py` | `L102-L109, L289-L355, L432-L436, L972-L998` | Test |

---
# Verification Packet - KAN-834 (KB-TRUST-SONAR-CERT-02)

## Scope
N/A - Non-UI Ticket (CI/CD Pipeline, Dual-Stack Coverage Export, and Static Analysis Telemetry).

- **KAN-627 Forgejo-Native Execution Model:** Public GitHub Actions remain disabled (zero files under `.github/workflows/`, verified by `kanban/tests/ci/test_github_workflows.py` and `scripts/tests/test_ci_workflow.py`). All CI jobs, coverage aggregation (`coverage-gate`), and SonarQube Cloud certification run exclusively on the self-hosted Forgejo runner (`inferrence1`) via `.forgejo/workflows/ci.yml`.
- **UI & API Specialist Reviews:** `docs/qa/KAN-834/ui-specialist-review.md` and `docs/qa/KAN-834/api-specialist-review.md` are both explicitly stamped `N/A - Non-UI CI Pipeline & Static Analysis Telemetry Ticket` / `N/A - Non-API CI Pipeline & Static Analysis Telemetry Ticket` because no React UI components or HTTP/MCP endpoints were modified.

## Definition of Done Traceability

1. **SonarQube Cloud Configuration (`sonar-project.properties:L1-L22`)**
   - Declares `sonar.projectKey=ThumbsUp-HQ_kanban`, `sonar.organization=thumbsup-hq`, `sonar.projectName=thumbs-up-kanban`, `sonar.host.url=https://sonarcloud.io`, `sonar.sourceEncoding=UTF-8`, and `sonar.python.version=3.12`.
   - Sets `sonar.sources=database,kanban,mcp,agent,scripts,kanban/web/src`, `sonar.tests=database/tests,kanban/tests,mcp/tests,agent/tests,scripts/tests,tests,kanban/web/src`, and `sonar.test.inclusions=**/test_*.py,**/*_test.py,**/*.test.ts,**/*.test.tsx,**/*.spec.ts,**/*.spec.tsx` while keeping main source indexing disjoint via `sonar.exclusions`.
   - Mirrors `pyproject.toml` `[tool.coverage.run] omit` and `kanban/web/vitest.config.ts` `coverage.exclude` in `sonar.coverage.exclusions` (migrations, tests, `kanban/web/dist/**`, `kanban/web/src/api/schema.gen.ts`, `scripts/run_*.py`).
   - Sets `sonar.python.coverage.reportPaths=coverage.xml` and `sonar.javascript.lcov.reportPaths=kanban/web/coverage/lcov.info`.

2. **Frontend LCOV & Python Cobertura XML Export (`kanban/web/vitest.config.ts:L17-L22`, `.forgejo/workflows/ci.yml:L160-L171,L454-L510`)**
   - `kanban/web/vitest.config.ts` adds `'lcov'` alongside `'text'` in `test.coverage.reporter`, verified locally by `pnpm --dir kanban/web test:unit --coverage --maxWorkers=4` producing `kanban/web/coverage/lcov.info` (1.2M bytes, 334/334 test files, 5155/5155 tests passing).
   - `.forgejo/workflows/ci.yml` (`web-unit`) copies `kanban/web/coverage/lcov.info` to `/ci-cov/${GITHUB_SHA}/lcov.info`.
   - `.forgejo/workflows/ci.yml` (`coverage-gate`) depends on `[py-unit-fast, py-db-tests, py-kanban-api, py-kanban-core, web-unit]`, validates all 4 Python shards and `lcov.info`, runs `coverage combine --keep`, enforces `coverage report --fail-under=95`, exports `coverage xml -o "/ci-cov/${GITHUB_SHA}/coverage.xml"`, stages `coverage.xml` and `kanban/web/coverage/lcov.info` in the workspace for `run_sonar_scan.py`, runs cleanup (`if: always()`), and keeps `Upload logs to Dash` as the final `if: always()` step.

3. **Hardened Zero-Secret-Leak Sonar Runner (`scripts/ci/run_sonar_scan.py:L1-L471`)**
   - `--validate-config` (`validate_sonar_config`, `L140-L166`) verifies `sonar-project.properties`, all required keys, coverage report paths, and every `sonar.sources` / `sonar.tests` directory exists within the repository root.
   - `SONAR_TOKEN` is read exclusively from `os.environ` (`_prepare_scan_command`, `L307-L373`); `--token` on CLI argv raises `SystemExit(2)`; missing/empty `SONAR_TOKEN` prints `Notice: SONAR_TOKEN missing; skipping SonarQube Cloud upload` and exits `0`.
   - On `push` to `refs/heads/main` or `refs/tags/v*` (`is_trusted_sonar_event`, `L169-L173`), `build_docker_command` (`L188-L237`) constructs `docker run --rm --security-opt=no-new-privileges:true -e SONAR_TOKEN ...` using SHA256-pinned `sonarsource/sonar-scanner-cli@sha256:46341f2c2dc560381414e90347885f5cddc716db080adcbafc1cac13e1473094` with bounded `600s` subprocess timeout and full secret redaction (`scrub_secrets`, `L83-L89`) across `stdout`, `stderr`, timeout, and error streams.

4. **Tests & Static Verification (`docs/qa/KAN-834/unit-test-results.txt`, `docs/qa/KAN-834/build-check.txt`)**
   - `uv run pytest -W error scripts/tests/test_sonar_scan.py scripts/tests/test_ci_workflow.py kanban/tests/ci/test_github_workflows.py --cov=scripts.ci.run_sonar_scan --cov-report=term-missing -v`: `39 passed in 3.63s` (`98%` coverage on `scripts/ci/run_sonar_scan.py`).
   - `pnpm --dir kanban/web test:unit --coverage --maxWorkers=4`: `334` test files (`5155` tests) passed, `kanban/web/coverage/lcov.info` generated (`1.2M`).
   - `make check` (`ruff check .`, `ruff format --check .`, `mypy` 1852 files, `lint-imports` 2 kept 0 broken, `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, `database.migrations.cli check-migrations --static-only`), `python -m scripts.ci.run_sonar_scan --validate-config`, `pnpm --dir kanban/web typecheck`, and `actionlint` on `.forgejo/workflows/ci.yml` all exited `0`.
