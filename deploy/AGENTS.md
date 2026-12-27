# Deployment & Infrastructure Manifest (`deploy`)

## Responsibility
Production container, reverse proxy, network-isolation, and standalone runtime configuration for `👍kanban`:
- Multi-container production Compose topology (`deploy/compose/docker-compose.yml`, `deploy/compose/init-db-roles.sh`) enforcing 5 isolated Docker networks (`edge_net`, `app_net`, `data_net`, `sandbox_net`, `egress_llm_net`).
- Caddy reverse proxy TLS/HSTS termination and runner mTLS CA routing (`deploy/caddy/Caddyfile`, `deploy/caddy/runner-ca.d/`).
- Standalone all-in-one container runtime (`deploy/standalone/entrypoint.py`, `keyring.py`, `pg_config.py`, `storage_probe.py`, `compose.yaml`) managing PostgreSQL/Valkey bootstrap, persistent `/var/lib/kanban/data` storage checks (`STOR-01`..`STOR-08`), and mode `0600` keyring generation (`MASTER_KEK`, `KB_AUTH_PEPPER`, `SESSION_HMAC_KEY`).
- Tier B sandbox seccomp-BPF policy (`deploy/seccomp/sandbox-profile.json`), remote runner Compose example (`deploy/runner/docker-compose.runner.example.yml`), CI base image (`deploy/ci/Dockerfile.ci-base`), and DockerHub documentation (`deploy/dockerhub/README.md`).

## Depends On
- `kanban`, `database`, `mcp`, `agent` application entrypoints and `kanban/storage_contracts.py` (`STOR-01`..`STOR-08`, `CRYP-01`..`CRYP-04`).

## Depended On By
- Container builds, `scripts/check_compose_networks.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`, and `tests/deploy/`.

## Inbound Contracts
- Environment configuration (`KB_DATA_DIR`, `KB_RUNNER_STATE_DIR`, `KB_PUBLIC_ORIGIN`, `KANBAN_DB_PASSWORD_FILE`, `KANBAN_MIGRATOR_PASSWORD_FILE`, `KANBAN_RELAY_PASSWORD_FILE`, `KANBAN_VALKEY_ACL_FILE`) and mounted secrets (`0700` directory / `0600` files under `deploy/secrets/`).
- TLS ingress via Caddy on `edge_net` forwarding to `kanban-api` and `mcp-server` on `app_net`.

## Outbound Contracts
- Isolated 5-network Compose wiring: `kanban-api` never shares `egress_llm_net` with untrusted sandbox containers, `mcp-server` never mounts `data_net` or PostgreSQL credentials, and persistent named volumes (`attachments_data`, shared `git_mirrors_data`, `backups_data`, `imports_data`) avoid `/tmp` defaults.
- Hardened PostgreSQL role separation (`kanban_migrator` vs non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` and `app_rls_reader`).

## Performance Budgets
- Standalone cold boot and storage persistence audit (`storage_probe.py`) completes within container healthcheck startup grace window.
- Caddy TLS termination and static proxy overhead < 5ms.

## Failure Modes
- Ephemeral `/tmp`, `tmpfs`, or anonymous volume mounts for stateful data trigger `EPHEMERAL_STORAGE_WARNING` or fail `storage_probe.py`.
- Network topology drift across Compose files fails `scripts/check_compose_networks.py`.
- Missing or overly permissive secret/keyring file modes (`!= 0600`) fail closed at container startup.
