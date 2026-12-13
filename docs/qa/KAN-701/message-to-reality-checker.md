## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `Dockerfile` | `L51-L67` | Primary Source |
| `tests/deploy/test_sec_infra_002.py` | `L1-L177` | Test |

---

# Forensic Orientation: KAN-701 (SEC-INFRA-002 / CWE-276)

## Summary of Hardening
Closed `SEC-INFRA-002` (`CWE-276`: standalone persistent privilege escalation to UID 0 root and OS user `postgres` via UID 65532-owned `/opt/kanban`) in `Dockerfile` by transferring ownership of all `/opt/kanban` application code, `.venv`, configuration, and web assets to `0:0` (`root:root`) with non-writable group/other permissions (`chmod -R u=rwX,go=rX /opt/kanban`, producing `0755` for directories/executables and `0644` for non-executable files).

## Requirement-to-Proof Mapping

1. **`Dockerfile` (`runtime-slim` Stage Ownership & Permissions)**
   - **Requirement:** Change `Dockerfile` lines 54-62 from `COPY --chown=65532:65532` to `COPY --chown=0:0` (`root:root`) with read-only permissions for non-root users (`0755` for directories, `0644` for regular files, `0755` for executables) so neither UID `65532` (Uvicorn) nor OS user `postgres` can modify application code, `/opt/kanban/.venv`, or `/opt/kanban/deploy/standalone/entrypoint.py`.
   - **Code Proof:**
     - `Dockerfile` lines 54-62: All 9 `COPY` directives (`/opt/kanban/.venv`, `database/`, `kanban/`, `mcp/`, `agent/`, `deploy/`, `alembic.ini`, `LICENSE`/`NOTICE`/`license-allowlist.toml`, `web/dist`) use `COPY --chown=0:0`.
     - `Dockerfile` line 63: `RUN chmod -R u=rwX,go=rX /opt/kanban` strips all group and world write bits across `/opt/kanban` while preserving `0755` on directories/executables and `0644` on regular files; lines 64-69 install `/usr/local/bin/kanban-ctl` and `/usr/local/bin/kanban-agent` (`0755`, owned by `0:0`).
   - **Test Proof:**
     - `tests/deploy/test_sec_infra_002.py::test_sec_infra_002_dockerfile_opt_kanban_owned_by_root_and_readable`
     - `tests/deploy/test_sec_infra_002.py::test_sec_infra_002_blocks_uid_65532_and_postgres_write_access_to_opt_kanban`
     - `tests/deploy/test_sec_infra_002.py::test_sec_infra_002_stage_inheritance_and_compose_read_only_parity`
     - `tests/deploy/test_sec_infra_002.py::test_sec_infra_002_bytecode_flags_and_chmod_mode_boundaries`

2. **Contract & Mode Continuity (`STOR-01..08`, `agent-runner`, `sandbox`, `standalone`, Compose)**
   - **Requirement:** Preserve `USER 65532:65532` in `runtime-slim` and `agent-runner`, `USER 10001:10001` in `sandbox`, `USER root` + `setpriv` privilege drops in `standalone`, `65532:65532` ownership on `attachments`/`git-mirrors`/`backups`/`imports`, `0:0` `0700` on `secrets` (KAN-700), and all `kanban/storage_contracts.py` invariants.
   - **Test Proof:** `tests/deploy/test_sec_infra_002.py`, `tests/deploy/test_sec_infra_001.py`, `tests/deploy/test_dockerfile.py`, `tests/deploy/test_dockerfile_agent_runner.py`, `kanban/tests/ops/test_dockerfile_stages.py`, `tests/security/test_stride_standalone_misconfig.py`, and `kanban/tests/contracts/test_storage_and_url_contracts.py`.

## Verification Summary
- **Unit & Contract Tests:** All tests in `tests/deploy/test_sec_infra_002.py` and `kanban/tests/contracts/test_storage_and_url_contracts.py` plus deploy/Dockerfile regression tests passed with `-W error` (`0` warnings, `EXIT_CODE=0`, see `unit-test-results.txt`).
- **Static Gates:** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `scripts.check_compose_networks`, and `scripts.check_docs_taxonomy` all exited `0` (see `build-check.txt` / `build-or-typecheck.txt`).
- **Diff & Manifest:** `docs/qa/KAN-701/git-diff.patch` is scoped strictly against `fix/KAN-700-standalone-keyring-dir`, and `docs/qa/KAN-701/changed-files-manifest.txt` is verified via `sha256sum -c`.
