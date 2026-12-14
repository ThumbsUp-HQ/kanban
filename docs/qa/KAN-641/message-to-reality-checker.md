## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/ops/compose_export.py` | `L14-L747` | Primary Source |
| `kanban/standalone/export_service.py` | `L52-L880` | Primary Source |
| `kanban/tests/contracts/test_storage_and_url_contracts.py` | `L441-L452` | Test |
| `kanban/tests/ops/test_compose_export.py` | `L95-L115` | Test |
| `kanban/tests/ops/test_sec_opsio_009.py` | `L1-L491` | Test |

---
# Verification Proof Packet: KAN-641 (SEC-OPSIO-009)

## Summary of Changes

Closed `SEC-OPSIO-009` (`CWE-250`: Over-Privileged Secret Sharing, Superuser DB Connection, and Missing Container Hardening in Compose Exporters):

1. **Least-Privilege Secret Scoping, Role Separation, and Hardening (`kanban/ops/compose_export.py`):**
   - Replaced monolithic `env_file: .env.production` across containers with split `0600` per-service environment files (`.env.api` for `kanban-api`, `.env.migrate` for `kanban-migrate`, `.env.relay` for `outbox-relay`) and dedicated `secrets/` files (`0700` dir, `0600` files created atomically via `O_CREAT | O_EXCL | O_NOFOLLOW`) while retaining `.env.production` (`0600`) for host Compose interpolation and `KAN-639` keyring carryover/rotation parity.
   - Isolated `KB_MASTER_KEK_B64`, `KB_AUTH_PEPPER_B64`, and `KB_SESSION_HMAC_KEY_B64` strictly to `kanban-api` (via `.env.api`). Removed `KB_MASTER_KEK_B64`, `KB_AUTH_PEPPER_B64`, `KB_SESSION_HMAC_KEY_B64`, and `POSTGRES_PASSWORD` from `agent-runtime`, `mcp-server`, `outbox-relay`, and `kanban-migrate`.
   - Switched `agent-runtime` to a derived HKDF subkey (`derive_subkey(master_kek, "internal-service-v2/agent-runtime")`) written to `secrets/agent_runtime_key.txt` and mounted via `KANBAN_SERVICE_KEY_FILE: "/run/secrets/agent_runtime_key"` (`secrets: [agent_runtime_key]`).
   - Separated database connections by least-privilege role: `kanban-api` connects as `kanban_app` (`NOBYPASSRLS`), `kanban-migrate` connects as `kanban_migrator` via `KANBAN_MIGRATOR_DATABASE_URL`, `outbox-relay` connects as `kanban_relay` via `KANBAN_RELAY_DATABASE_URL`, and `postgres` isolates `POSTGRES_PASSWORD` via `POSTGRES_PASSWORD_FILE` and provisions roles with `init-db-roles.sh`.
   - Hardened `valkey` with `--aclfile /run/secrets/valkey_acl`, explicit non-root `user` across all 9 services (`65532:65532`, `10001:10001`, `999:999`), bounded `noexec,nosuid,nodev` `tmpfs` mounts, and aligned `KAN-785` proxy trust (`--no-proxy-headers`, `app_net` subnet `172.28.0.0/16`, `reverse-proxy` static IP `172.28.0.10`, and `KB_TRUSTED_PROXIES=${KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}`).

2. **Least-Privilege DB Roles, Digest Pinning, and Hardening (`kanban/standalone/export_service.py`):**
   - Updated `generate_compose_export()` so `kanban` connects as `kanban_app` (`NOBYPASSRLS`), `kanban-migrate` connects as `kanban_migrator` via `KANBAN_MIGRATOR_DATABASE_URL`, and added `outbox-relay` connecting as `kanban_relay` via `KANBAN_RELAY_DATABASE_URL`, isolating `POSTGRES_PASSWORD` strictly to `postgres`.
   - Removed `KANBAN_MASTER_KEK` from `mcp-server` and `agent-runtime`; configured `agent-runtime` with `KANBAN_SERVICE_KEY_FILE: "/run/secrets/agent_runtime_key"` (`secrets: [agent_runtime_key]`) and updated `env_template` and `migration_steps_markdown` with derived subkey and least-privilege role setup.
   - Pinned `postgres` to `pgvector/pgvector:pg16@sha256:0dd3149a06e4579a0d70d8fef9945636cd514005e7237deb27f9b67886f8dc4f`, replaced `--proxy-headers` / `--forwarded-allow-ips=*` with `--no-proxy-headers` and `KB_TRUSTED_PROXIES=${KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}` (`app_net` `172.28.0.0/16`), and added `read_only: true`, non-root `user`, `cap_drop: [ALL]`, `security_opt: ["no-new-privileges:true"]`, `pids_limit`, `mem_limit`, and bounded `tmpfs` across all services.

3. **Security & Contract Tests (`kanban/tests/ops/test_sec_opsio_009.py`, `kanban/tests/ops/test_compose_export.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`):**
   - Added 4-category regression suite in `kanban/tests/ops/test_sec_opsio_009.py`.
   - Updated `kanban/tests/ops/test_compose_export.py` (`agent-runtime` environment assertion) and coordinator-approved (`#201`) `kanban/tests/contracts/test_storage_and_url_contracts.py:444-450` (`_assert_agent_runtime_parity`) to enforce `KANBAN_SERVICE_KEY_FILE` and zero root `MASTER_KEK` on both exporters.

## Verification Artifacts

- `docs/qa/KAN-641/unit-test-results.txt`: 121/121 tests passed (`-W error`, `PYTEST_EXIT=0`, unfiltered across `test_sec_opsio_009.py`, `test_compose_export.py`, `test_sec_opsio_007.py`, `test_sec_opsio_011.py`, `test_ops_coverage.py`, `test_storage_and_url_contracts.py`, `kanban/tests/standalone/test_compose_export.py`, `kanban/tests/standalone/test_entrypoint_env.py`); `kanban/ops/compose_export.py` at `97%` coverage (121 Stmts, 4 Miss, 10 Branch, 0 BrPart) and `kanban/standalone/export_service.py` at `99%` coverage (236 Stmts, 0 Miss, 76 Branch, 3 BrPart), combined `98%`.
- `docs/qa/KAN-641/build-check.txt`: `ruff format --check .`, `ruff check .` (0 issues), repo-wide `mypy` (0 issues across all source files), `lint-imports` (2 kept, 0 broken), `scripts.check_no_dashes --all` (0), and `scripts.check_compose_networks` (PASS), `BUILD_CHECK_EXIT=0`.
- `docs/qa/KAN-641/git-diff.patch`: Diff of `kanban/` from `HEAD`.
- `docs/qa/KAN-641/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
