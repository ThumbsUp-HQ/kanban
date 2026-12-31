# Deployment Architecture and Operations Guide

This directory contains container deployment configurations, reverse-proxy definitions, and secrets management guidelines for the Kanban platform (`deploy/compose/docker-compose.yml`).

## 1. Secrets Generation for Production Compose Stack (16 Secrets)

The production Compose stack (`deploy/compose/docker-compose.yml`) consumes runtime secrets exclusively via 16 Docker Compose secret mounts from `deploy/secrets/` (`../secrets/*.txt` relative to `deploy/compose/`). These files are strictly gitignored and must never be committed to source control.

Because Docker mounts secret files with host ownership and mode `0600`/`0400`, secrets are split per consumer UID across the 3-way UID boundary (`999:999` PG/Valkey vs `65532:65532` app services; `10001:10001` `script-sandbox` receives zero secrets):

```bash
# Create directory with restricted permissions and safe umask
umask 077
install -d -m 0700 deploy/secrets

# Generate paired database/Valkey secrets (UID 999:999 and UID 65532:65532)
for pair in \
  "postgres_kanban_app_password:kanban_app_password" \
  "postgres_kanban_migrator_password:kanban_migrator_password" \
  "postgres_kanban_relay_password:kanban_relay_password" \
  "postgres_kanban_agent_runtime_password:kanban_agent_runtime_password"; do
  pg_file="deploy/secrets/${pair%%:*}.txt"
  app_file="deploy/secrets/${pair##*:}.txt"
  val="$(openssl rand -base64 32)"
  printf '%s\n' "${val}" > "${pg_file}"
  printf '%s\n' "${val}" > "${app_file}"
  unset val
done

# Generate standalone infrastructure and application secrets
openssl rand -base64 32 > deploy/secrets/postgres_password.txt
openssl rand -base64 32 > deploy/secrets/master_kek.txt
openssl rand -base64 32 > deploy/secrets/auth_pepper.txt
openssl rand -base64 32 > deploy/secrets/session_hmac_key.txt
openssl rand -base64 32 > deploy/secrets/agent_runtime_key.txt
openssl rand -base64 32 > deploy/secrets/mcp_gateway_key.txt

# Populate valkey_server_acl.txt (UID 999:999) and valkey_acl.txt (UID 65532:65532) with matching ACL credentials
# Enforce strict ownership and permissions (adjust sudo as needed on host)
chmod 0600 deploy/secrets/*.txt
chown 999:999 deploy/secrets/postgres_password.txt deploy/secrets/postgres_kanban_*.txt deploy/secrets/valkey_server_acl.txt
chown 65532:65532 deploy/secrets/kanban_*.txt deploy/secrets/agent_runtime_key.txt deploy/secrets/valkey_acl.txt \
  deploy/secrets/master_kek.txt deploy/secrets/auth_pepper.txt deploy/secrets/session_hmac_key.txt deploy/secrets/mcp_gateway_key.txt
```

### Managed Secrets List (16 Total)

**UID `999:999` (`postgres` / `valkey`):**
1. `postgres_password` (`postgres_password.txt`): Superuser bootstrap password for PostgreSQL 16 (`postgres`).
2. `postgres_kanban_app_password` (`postgres_kanban_app_password.txt`): `kanban_app` role password consumed by PG init scripts.
3. `postgres_kanban_migrator_password` (`postgres_kanban_migrator_password.txt`): `kanban_migrator` role password consumed by PG init scripts.
4. `postgres_kanban_relay_password` (`postgres_kanban_relay_password.txt`): `kanban_relay` role password consumed by PG init scripts.
5. `postgres_kanban_agent_runtime_password` (`postgres_kanban_agent_runtime_password.txt`): `kanban_agent_runtime` role password consumed by PG init scripts.
6. `valkey_server_acl` (`valkey_server_acl.txt`): Valkey 8 server ACL file (`--aclfile`).

**UID `65532:65532` (application services):**
7. `kanban_app_password` (`kanban_app_password.txt`): `kanban_app` DB password for `kanban-api`.
8. `kanban_migrator_password` (`kanban_migrator_password.txt`): `kanban_migrator` DB password for `kanban-migrate`.
9. `kanban_relay_password` (`kanban_relay_password.txt`): `kanban_relay` DB password for `outbox-relay`.
10. `kanban_agent_runtime_password` (`kanban_agent_runtime_password.txt`): `kanban_agent_runtime` DB password for `kanban-api`.
11. `agent_runtime_key` (`agent_runtime_key.txt`): Scoped internal HMAC service key for `agent-runtime`.
12. `valkey_acl` (`valkey_acl.txt`): Valkey ACL credential file for `kanban-api` and `outbox-relay`.
13. `master_kek` (`master_kek.txt`): Master Key Encryption Key (256-bit AES-GCM) for `kanban-api` envelope encryption.
14. `auth_pepper` (`auth_pepper.txt`): Server-side Argon2id password hashing pepper for `kanban-api`.
15. `session_hmac_key` (`session_hmac_key.txt`): Session cookie/token HMAC signing key for `kanban-api`.
16. `mcp_gateway_key` (`mcp_gateway_key.txt`): Scoped internal HMAC service key for `mcp-server` (`KB_MCP_MODE=internal_hmac`; never holds `master_kek`).

*(Note: `script-sandbox` runs as UID `10001:10001` under `--profile sandbox` and mounts zero secrets.)*

---

## 2. Network Isolation Architecture

The production compose stack enforces strict network segmentation across five isolated networks:

1. `edge_net` (bridge):
   - Ingress network for external traffic.
   - Connected only to `reverse-proxy` (Caddy).
   - Only `reverse-proxy` publishes ports (`80:80`, `443:443`, `443:443/udp`, and dedicated mTLS runner ingress `8444:8444`).

2. `app_net` (`internal: true`, subnet `172.28.0.0/16`):
   - Internal application communication bus.
   - Connects `reverse-proxy` (`172.28.0.10`), `kanban-api`, `mcp-server`, and `agent-runtime`.
   - Has zero route to the external internet.

3. `data_net` (`internal: true`):
   - Internal persistence tier.
   - Connects `kanban-api`, `kanban-migrate`, `outbox-relay`, `postgres`, and `valkey`.
   - `mcp-server` has NO route to `data_net` (zero direct database connectivity).

4. `sandbox_net` (`internal: true`):
   - Isolated Tier B custom script execution environment.
   - Connects `kanban-api` (client to `script-sandbox:8765`) and `script-sandbox` (enabled via `--profile sandbox`, zero published ports).

5. `egress_llm_net` (bridge):
   - Dedicated outbound network for `agent-runtime` to reach allowlisted external LLM APIs (OpenAI, Gemini, Anthropic).

---

## 3. Container Hardening Invariants (3-Way UID Split)

Every production container adheres to strict security defaults:
- `read_only: true`: Root filesystem is mounted read-only with ephemeral `tmpfs` mounts for `/tmp` and service-scoped `/run` paths.
- `cap_drop: [ALL]`: All Linux capabilities dropped by default (`reverse-proxy` adds only `NET_BIND_SERVICE`).
- `security_opt: ["no-new-privileges:true"]`: Prevents privilege escalation.
- **3-way UID split:**
  - `user: "999:999"`: `postgres` and `valkey`.
  - `user: "65532:65532"`: `reverse-proxy`, `kanban-api`, `kanban-migrate`, `mcp-server`, `agent-runtime`, and `outbox-relay`.
  - `user: "10001:10001"`: `script-sandbox` (isolated `--profile sandbox` worker with dedicated `/run/kanban/sandbox` tmpfs).
- Resource limits: Explicit `mem_limit` and `pids_limit` constraints on every service.
