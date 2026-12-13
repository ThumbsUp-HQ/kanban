## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `.dockerignore` | `L21-L30` | Primary Source |
| `.forgejo/workflows/ci.yml` | `L420-L443` | Primary Source |
| `Dockerfile` | `L56-L64` | Primary Source |
| `Makefile` | `L1-L4, L38-L66` | Primary Source |
| `tests/deploy/test_sec_infra_002.py` | `L43-L51` | Test |
| `tests/deploy/test_sec_infra_006.py` | `L1-L206` | Test |

---

# Forensic Verification Proof Packet: KAN-695 (SEC-INFRA-006)

## Summary of Remediation
Hardened `.dockerignore`, `Dockerfile`, `Makefile`, and `.forgejo/workflows/ci.yml` to close CWE-312 (`SEC-INFRA-006`) so `deploy/secrets/*.txt` (including `postgres_password.txt` and `master_kek.txt`) can never enter the Docker build context or immutable container image layers across `runtime-slim`, `agent-runner`, `sandbox`, and `standalone`:

1. **Build Context Exclusion (`.dockerignore` lines 17-27):**
   - Added explicit rules `deploy/secrets`, `deploy/secrets/**`, `**/deploy/secrets`, and `**/deploy/secrets/**` while preserving `.env*`, `*.pem`, `*.key`, `keyring.json`, `TOOLS.md`, and `.local`.
2. **Allowlisted `COPY` in `Dockerfile` (`runtime-slim` lines 59-61):**
   - Replaced the overly broad `COPY --chown=0:0 deploy/ /opt/kanban/deploy/` directive with explicit root-owned (`--chown=0:0`) allowlisted copies:
     - `COPY --chown=0:0 deploy/__init__.py /opt/kanban/deploy/__init__.py`
     - `COPY --chown=0:0 deploy/standalone/ /opt/kanban/deploy/standalone/`
     - `COPY --chown=0:0 deploy/seccomp/ /opt/kanban/deploy/seccomp/`
   - Preserves all runtime assets (`deploy/standalone/entrypoint.py`, `deploy/standalone/keyring.py`, `deploy/standalone/pg_config.py`, `deploy/standalone/storage_probe.py`, and `deploy/seccomp/sandbox-profile.json`) while ensuring `deploy/secrets`, `deploy/ci`, `deploy/compose`, and `deploy/caddy` never enter `runtime-slim` or downstream stages (`agent-runner`, `sandbox`, `standalone`).
   - Updated `tests/deploy/test_sec_infra_002.py` lines 46-48 (`expected_targets`) to assert all 3 allowlisted `/opt/kanban/deploy/*` targets retain `--chown=0:0`.
3. **`Makefile` & Forgejo CI Verification (`Makefile` lines 1, 37-65; `.forgejo/workflows/ci.yml` lines 405-419):**
   - Added `image-check-no-secrets` target in `Makefile` (`test ! -e /opt/kanban/deploy/secrets` + no `.txt` files under `/opt/kanban/deploy`) and wired it into `image-slim` and `image-standalone`.
   - Hardened `Makefile` `compose-check` with an `EXIT` trap that removes temporary placeholder `deploy/secrets/{postgres_password.txt,master_kek.txt}` only when `compose-check` itself created them, leaving pre-existing operator secrets untouched.
   - Added two verification steps to `.forgejo/workflows/ci.yml` (`docker-build`) asserting `test ! -e /opt/kanban/deploy/secrets` in built `runtime-slim` and `standalone` images.

## Mapping of Ticket Requirements & Test Proof

| Requirement | Implementation Reference | Automated Proof |
| :--- | :--- | :--- |
| Exclude `deploy/secrets` and `deploy/secrets/**` in `.dockerignore` | `.dockerignore` lines 22-25 | `tests/deploy/test_sec_infra_006.py::test_sec_infra_006_blocks_deploy_secrets_in_dockerignore_and_all_stages`, `test_sec_infra_006_boundary_paths_and_dockerignore_edge_cases` |
| Replace broad `COPY deploy/` with allowlisted subpaths (`--chown=0:0`) | `Dockerfile` lines 59-61; `tests/deploy/test_sec_infra_002.py` lines 46-48 | `tests/deploy/test_sec_infra_006.py::test_sec_infra_006_allowlisted_deploy_copies_and_runtime_artifacts`, `test_sec_infra_002.py`, `test_dockerfile.py` |
| Downstream stage isolation (`agent-runner`, `sandbox`, `standalone`) + `compose-check` hygiene | `Dockerfile` lines 84-146; `Makefile` lines 51-65 | `tests/deploy/test_sec_infra_006.py::test_sec_infra_006_downstream_stage_isolation_and_compose_check_parity`, `make compose-check` |
| CI & local image assertion verifying `/opt/kanban/deploy/secrets` absent | `.forgejo/workflows/ci.yml` lines 405-419; `Makefile` lines 37-50 | `tests/deploy/test_sec_infra_006.py::test_sec_infra_006_allowlisted_deploy_copies_and_runtime_artifacts` |

## Verification Metrics (`docs/qa/KAN-695/unit-test-results.txt` & `docs/qa/KAN-695/build-check.txt`)
- Required ticket + contract suite (`uv run pytest tests/deploy/test_sec_infra_006.py kanban/tests/contracts/test_storage_and_url_contracts.py -W error -v`): **15 passed** (0 warnings).
- Deploy + Dockerfile + Security Regression Suite (`-W error`): **21 passed** (`test_sec_infra_006.py`, `test_sec_infra_002.py`, `test_dockerfile.py`, `test_dockerfile_agent_runner.py`, **100%** statement+branch coverage on `tests/deploy/test_sec_infra_006.py`) + **17 passed** (`test_stride_standalone_misconfig.py`, `test_dockerfile_stages.py`, `test_storage_and_url_contracts.py`).
- `make compose-check`: exited 0 (`PASS: Docker Compose network isolation and hardening policies verified.`) and left zero placeholder `deploy/secrets` files on disk.
- Static Gates (`docs/qa/KAN-695/build-check.txt` / `docs/qa/KAN-695/build-or-typecheck.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`, `python -m scripts.check_compose_networks`, and `python -m scripts.check_docs_taxonomy` all exited 0.
- `docs/qa/KAN-695/changed-files-manifest.txt`: verified via `sha256sum -c` (0 mismatches).
