# API & Backend Specialist Forensic Audit: `KAN-597` (`[CI/DX] Parallelize CI & Local Test Suites into Zero-Wait t=0 Fan-Out Branches with Pre-Push & Publish Fan-In Gates`)

- **Ticket:** `KAN-597`
- **Audited Commit (`main`):** `a81f547bb1bd7bece179c1813f188cabba870b6c`
- **Reviewer:** `backend-architect` (Read-Only Specialist Subagent)
- **Scope:** Zero-wait `t = 0` CI fan-out and fan-in gates across Forgejo (`.forgejo/workflows/ci.yml`) and GitHub Actions (`.github/workflows/ci.yml`), shared Docker volume `flock` serialization (`upload_dash_log.sh`, `with_ci_base.sh`), PostgreSQL template advisory locking and `KB_TEST_DB_PREFIX` isolation (`pg_harness.py`, `test_timing.py`), local parallel pre-push orchestrator (`local_parallel_gate.py`), and 100% `**/test_*.py` shard-mapping verification (`test_ci_workflow.py`).

---

## 1. Evidence & Artifact Verification

1. **QA Proof Packet (`docs/qa/KAN-597/`):**
   - Verified `docs/qa/KAN-597/git-diff.patch`, `docs/qa/KAN-597/unit-test-results.txt` (`62 passed` with `97%` aggregate branch coverage: `scripts/ci/local_parallel_gate.py` at `98%` and `database/testing/pg_harness.py` at `96%`), `docs/qa/KAN-597/concurrency-and-cov-check.txt` (`6 passed` covering 100% shard mapping, orphan detection, `flock` serialization, and fail-closed coverage aggregation), `docs/qa/KAN-597/local-parallel-gate.txt`, `docs/qa/KAN-597/build-check.txt` (`ruff`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`, and SHA-pinned `rhysd/actionlint` `exit: 0`), and `docs/qa/KAN-597/message-to-reality-checker.md`.

2. **Forgejo & GitHub Actions Workflow Topology & Security Invariants:**
   - **Forgejo Pipeline (`.forgejo/workflows/ci.yml`):**
     - **11 `t = 0` Fan-Out Jobs (`needs: []`):** `lint-type`, `license-gate`, `py-unit-fast` (`KB_TEST_SKIP_PG_CHECK: "1"`), `web-check-build`, `web-unit` (`--maxWorkers=4`, `--coverage`), `py-db-tests`, `py-kanban-api`, `py-kanban-core`, `stride-security-gate`, `perf-budgets`, and `docker-build` (SHA-tagged `kanban:runtime-slim-${{ github.sha }}` and `kanban:standalone-${{ github.sha }}`).
     - **Job Identity & Resource Bounds:** Every job runs on `[inferrence1]` with `timeout-minutes: 20`, declares a unique `CI_JOB_NAME` matching `^[a-z0-9-]+$`, bounds `pytest-xdist` to `-n 2 --dist=loadscope`, isolates ephemeral PostgreSQL containers by `kanban-pg-test-${CI_JOB_NAME}` with `if: always()` teardown, pins all `uses:` actions to 40-char commit SHAs, omits unsupported `permissions:`/`upload-artifact` stanzas, and terminates with `Upload logs to Dash` (`if: always()`, `scripts/ci/upload_dash_log.sh <job-id>`) as the final step of all 13 jobs.
     - **Shared Coverage Volume & `coverage-gate` Fan-In:** All 4 Python coverage shards write `/ci-cov/${GITHUB_SHA}/.coverage.${CI_JOB_NAME}` on `-v kanban-ci-cov:/ci-cov` (`--cov-branch --cov-report=`). `coverage-gate` (`needs: [py-unit-fast, py-db-tests, py-kanban-api, py-kanban-core]`) verifies `test -s` non-empty presence of all 4 shard files, runs `coverage combine --keep` followed by `coverage report --fail-under=95`, and cleans `/ci-cov/${GITHUB_SHA}` in an `if: always()` step.
     - **`docker-push` Full Fan-In:** `needs` requires all 11 `t = 0` verification/build jobs plus `coverage-gate`, gated by `github.ref == 'refs/heads/main' && github.event_name == 'push'`, with `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` scoped exclusively to `docker-push`.
   - **Public GitHub Actions Pipeline (`.github/workflows/ci.yml`):**
     - **6 `t = 0` Fan-Out Jobs (`needs: []`):** `lint-and-syntax`, `py-fast-smoke` (`KB_TEST_SKIP_PG_CHECK: "1"`), `web-check-build`, `web-unit`, `docker-slim-smoke`, and `docker-standalone-smoke` all target `ubuntu-latest` with top-level `permissions: contents: read`, `timeout-minutes <= 20`, 40-char SHA-pinned actions, zero `inferrence1` / Dash / RFC 1918 references, and full 6-job fan-in on `docker-publish`.

3. **Concurrency Locking, PostgreSQL Harness Isolation & Local Parallel Gate:**
   - **Cross-Container `flock` Serialization (`upload_dash_log.sh` & `with_ci_base.sh`):**
     - Both scripts serialize concurrent critical sections (Dash GET-append-POST log updates per SHA and cold `kanban-ci-base` image builds per lockfile hash) using `flock` over `-v kanban-ci-locks:/locks` (direct `/locks` or `CI_LOCK_DIR` flock when mounted, and deadlock-free identically ordered FIFO handshake with a sibling lock container when invoked from `act_runner` containers).
     - `upload_dash_log.sh` preserves strict input validation (`^[a-z0-9-]+$` -> exit `64`), TLS certificate verification, token secrecy, and fail-open `exit 0` semantics on Dash errors; `with_ci_base.sh` mounts `-v kanban-ci-cov:/ci-cov` and `-v kanban-ci-locks:/locks` and forwards `GITHUB_SHA`, `CI_JOB_NAME`, `KB_TEST_SKIP_PG_CHECK`, `KB_TEST_DB_PREFIX`, and `COVERAGE_FILE`.
   - **PostgreSQL Advisory Locking & Prefix Isolation (`pg_harness.py` & `test_timing.py`):**
     - `validate_db_identifier` enforces `^[a-zA-Z_][a-zA-Z0-9_]{0,62}$` on `template_db_name`, `KB_TEST_DB_PREFIX`, and worker database identifiers before DDL interpolation, preventing SQL identifier injection.
     - `pg_advisory_lock(0x4B42544D504C)` serializes both `ensure_template()` creation/rebuild and `CREATE DATABASE ... TEMPLATE` worker clones, eliminating concurrent template-access collisions across parallel local shards and xdist workers.
     - `test_timing.py` honors `KB_TEST_DB_PREFIX` when opening `kanban_app` connections in `committed_db` anti-enumeration timing tests.
   - **Local Pre-Push Gate & 100% Test Shard Mapping (`local_parallel_gate.py`, `Makefile`, `test_ci_workflow.py`, `docs/CI.md`):**
     - `local_parallel_gate.py` pre-warms `kanban_template` once (`prewarm_template()`), executes shards concurrently with `KB_TEST_SKIP_PG_CHECK=1` and isolated `KB_TEST_DB_PREFIX=kb_local_<shard>` namespaces, combines shard coverage into a non-colliding `combined-coverage` file (`--fail-under=95`), buffers failure logs cleanly, and installs a worktree-safe `pre-push` hook via `git rev-parse --git-path hooks`.
     - `test_all_repo_test_files_mapped_to_ci_shards` and `test_negative_orphan_test_file_detected` mathematically verify that 100% of repository `**/test_*.py` files (excluding the two explicit `@pytest.mark.container` image tests) are assigned to at least one shard in both `.forgejo/workflows/ci.yml` and `local_parallel_gate.py`.

---

## 2. Security, Reliability & Performance Assessment

- **Zero Uncovered Orphans:** Automated discovery assertions fail CI immediately if any future `test_*.py` file is added outside existing shard paths.
- **Fail-Closed Coverage & Fan-In Gates:** Missing/empty shard coverage files, `<95%` combined branch coverage, or any failing `t = 0` verification shard deterministically block `coverage-gate` and `docker-push` / `docker-publish`.
- **Clean Concurrency & Supply-Chain Hygiene:** Zero new external dependencies introduced; all GitHub/Forgejo actions and helper container digests (`python:3.12-slim-bookworm@sha256:...`, `rhysd/actionlint@sha256:...`) are cryptographically pinned.

Verdict: APPROVED
