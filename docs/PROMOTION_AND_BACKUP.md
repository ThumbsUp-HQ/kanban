# 👍kanban: Production Promotion and Encrypted Backup Runbook

## 1. Overview and Architecture

The **`👍kanban`** (`thumbs-up-kanban`) platform supports two primary deployment topologies:
1. **Standalone Single-Container Mode (`docker run`):**
   An all-in-one container running PostgreSQL 16, pgvector, and FastAPI behind a PID-1 supervisor on an internal Unix domain socket.
2. **Hardened Multi-Container Production Stack (`docker compose`):**
   A distributed deployment enforcing a strict 5-network isolation matrix, external or clustered PostgreSQL 16 with pgvector, Valkey 8 caching, Caddy TLS 1.3 reverse proxy, and sandboxed execution tiers.

This runbook specifies the operator procedure for lossless promotion from standalone single-container mode to external PostgreSQL 16 production infrastructure using `kanban-ctl`.

---

## 2. Lossless Standalone-to-Production Promotion

### 2.1 The Lossless Invariant
Promoting from single-container mode to external PostgreSQL 16 preserves:
- 100% of workspace, project, issue, document, page, sticky, and object link records.
- Cryptographic hash-chained activity audit history verified via `verify_activity_chain()`.
- Envelope-encrypted authentication credentials by carrying over `MASTER_KEK`.
- Local Admin password hashes by carrying over `KB_AUTH_PEPPER`.
- Row-Level Security (`FORCE RLS`) policies and role privileges.

Simultaneously, promotion hardens transport security:
- Generates a fresh 256-bit CSPRNG `KB_SESSION_HMAC_KEY_B64`, terminating active sessions and requiring clean operator re-authentication on cutover.
- Rotates database transport credentials (`kanban_app`, `kanban_migrator`, `postgres`).
- Rotates Valkey cache authentication passwords.

---

## 3. Step-by-Step Operator Promotion Procedure

### Step 1: Pre-Flight Verification and Standalone Backup
Inside the standalone container or host environment, export an encrypted backup archive.

```bash
# Load 256-bit backup key without embedding secrets in command lines or scripts
umask 077
read -rsp "KB_BACKUP_KEY (base64url 32-byte key): " KB_BACKUP_KEY
echo
export KB_BACKUP_KEY

# Create atomic encrypted backup bundle with secrets carryover and attachment/icon blobs
kanban-ctl backup create \
  --out /var/lib/kanban/data/backups/promotion-cutover.kbbak \
  --key-env KB_BACKUP_KEY \
  --db-url "postgresql://postgres@/kanban?host=/var/run/postgresql" \
  --include-secrets \
  --keyring /var/lib/kanban/data/secrets/keyring.json \
  --attachments-dir /var/lib/kanban/data/attachments
```

Verify archive cryptographic integrity, framing, pgdump checksum, and attachment index SHA-256 prior to stopping standalone services:

```bash
kanban-ctl backup verify \
  --in /var/lib/kanban/data/backups/promotion-cutover.kbbak \
  --key-env KB_BACKUP_KEY
```

### Step 2: Export Multi-Container Production Bundle
Generate the production Compose configuration and Caddyfile for your production domain:

```bash
kanban-ctl promote export-compose \
  --out-dir /opt/kanban-prod \
  --domain kanban.example.com \
  --carry-over-keyring /var/lib/kanban/data/secrets/keyring.json
```

This creates:
- `/opt/kanban-prod/docker-compose.yml`: Configured with the 5-network isolation matrix.
- `/opt/kanban-prod/Caddyfile`: Configured for TLS 1.3, CSP, HSTS, and WebSocket reverse-proxying.
- `/opt/kanban-prod/.env.production` (permissions `0600`): Contains carried-over `MASTER_KEK` and `KB_AUTH_PEPPER`, rotated session keys, and freshly generated database/cache passwords.

### Step 3: Initialize Production Database and Restore
Start the production persistence layer (`postgres` and `valkey`):

```bash
cd /opt/kanban-prod
docker compose up -d postgres valkey
```

Execute lossless restore from the encrypted backup archive into external PostgreSQL 16 and the persistent `attachments_data` named volume. Because `postgres` is NOT published on the host and resides on `internal: true` `data_net`, run `kanban-ctl restore` inside a transient Compose container attached to `data_net` with a passwordless URL file (`--target-db-url-file`, avoiding credentials in argv) and `sslmode=verify-full` for TCP TLS connections:

```bash
docker compose run --rm --no-deps \
  -e KB_BACKUP_KEY \
  -v /var/lib/kanban/data/backups:/var/lib/kanban/data/backups:ro \
  -v attachments_data:/var/lib/kanban/data/attachments \
  -v /opt/kanban-prod/secrets/target_db_url:/run/secrets/target_db_url:ro \
  kanban-migrate \
  kanban-ctl restore \
    --in /var/lib/kanban/data/backups/promotion-cutover.kbbak \
    --key-env KB_BACKUP_KEY \
    --target-db-url-file /run/secrets/target_db_url \
    --restore-attachments-dir /var/lib/kanban/data/attachments \
    --confirm-overwrite
```

*(Store `postgresql://postgres@postgres:5432/kanban?sslmode=verify-full` with credentials supplied via `PGPASSFILE` or a mode `0600` secret file referenced by `--target-db-url-file`; never embed `${POSTGRES_PASSWORD}` in CLI argv.)*

### Step 4: Launch Complete Production Stack
Launch all remaining application and agent tiers (include `--profile sandbox` to enable the isolated `script-sandbox` worker on `sandbox_net`):

```bash
docker compose --profile sandbox up -d
```

Verify service status and health checks:
```bash
docker compose ps
```

---

## 4. Encrypted Archive Format Specification (`KBBAK1`)

The `kanban-ctl` backup subsystem produces authenticated `.kbbak` archives designed for confidentiality at rest and streaming verification without RAM bloat.

### 4.1 Binary Header Layout (37 bytes)
| Offset | Field | Type | Description |
|---|---|---|---|
| `0..7` | Magic | `bytes[8]` | Literal ASCII `KBBAK1\x00\x01` |
| `8` | KDF Mode | `uint8` | `0x01` = Raw 256-bit Key, `0x02` = Argon2id |
| `9..24` | Salt | `bytes[16]` | CSPRNG salt for Argon2id key derivation |
| `25..36` | Base Nonce | `bytes[12]` | CSPRNG base nonce for chunk counters |

### 4.2 Streaming Chunk Framing
Payloads are encrypted in 4 MiB (4,194,304 byte) chunks using `AES-256-GCM`:
- **Nonce Derivation:** Each chunk XORs the 12-byte base nonce with a monotonic uint64 chunk index:
  `nonce = base_nonce ^ (0x00000000 || chunk_index_uint64_be)`.
- **Authenticated Additional Data (AAD):** Binds monotonic index and chunk termination:
  `AAD = "KBBAK1:" || chunk_index_uint64_be || is_final_byte`.
- **Chunk Frame Structure:**
  - `payload_len`: 4 bytes big-endian `uint32` (ciphertext length including 16-byte GCM tag).
  - `is_final`: 1 byte `uint8` (`0x01` for final chunk, `0x00` otherwise).
  - `ciphertext`: `payload_len` bytes.

### 4.3 Inner Tar Bundle
The decrypted stream represents a deterministic POSIX tar archive containing:
1. `manifest.json`: JSON metadata including format version, created timestamp, Alembic migration revision, PostgreSQL engine version, and SHA-256 checksums.
2. `database.pgdump`: PostgreSQL custom format archive (`pg_dump -Fc --no-owner --no-privileges`).
3. `secrets_carryover.json` (optional): Bundles `MASTER_KEK` and `KB_AUTH_PEPPER` when `--include-secrets` is specified.
4. `attachments/` (optional): Content-addressed attachments verified against manifest index.

---

## 5. Security Invariants and Guardrails

1. **Process List Secret Hygiene (`SECRET_IN_ARGV_FORBIDDEN`):**
   Passing secrets directly as command-line arguments (e.g. `--key <value>` or `--passphrase <value>`) is strictly rejected with exit code 2. Secrets must be supplied via `--key-env`, `--passphrase-file`, or interactive stdin prompt.
2. **Fail-Closed Overwrite Protection:**
   The `restore` command inspects the target database schema. If any public tables exist, restore is halted with `TargetDatabaseNotEmptyError` unless explicitly confirmed via `--confirm-overwrite`.
3. **Post-Restore Cryptographic Audit Gate:**
   Every restore operation validates:
   - PostgreSQL role flags: `ALTER ROLE kanban_app NOBYPASSRLS` and `ALTER ROLE app_rls_reader NOBYPASSRLS`.
   - Migration revision: Current `alembic_version` matches `manifest.alembic_revision`.
   - Audit trail hash chains: `verify_activity_chain()` evaluates to valid across every workspace.
   - Object link integrity: `audit_object_links()` yields zero invalid or orphaned links.
   - Tenant isolation: `FORCE ROW LEVEL SECURITY` is verified active on all public tenant tables.
4. **Network Segmentation:**
   The exported `docker-compose.yml` places `mcp-server` strictly on `app_net`, preventing direct route or access to `data_net`. Persistence networks (`data_net`, `sandbox_net`) are marked `internal: true`.

---

## 6. Cascading Storage, Persisted URI, and Key-Derivation Contracts

All persistent storage roots, database-stored URI schemas, and cryptographic derivation domains are codified in `kanban/storage_contracts.py` and enforced at startup (`kanban/ops/storage_audit.py`) and in CI (`kanban/tests/contracts/test_storage_and_url_contracts.py`):

| Contract ID | Canonical Target / Pattern | Legacy / Alias Env Vars | Cascading Impact If Altered Without Migration |
|---|---|---|---|
| `STOR-01` | `/var/lib/kanban/data` (`kanban_data`) | `KB_DATA_DIR`, `KANBAN_DATA_DIR` | Standalone parent root for `pgdata`, blobs, mirrors, backups, imports, and `secrets/keyring.json`. |
| `STOR-02` | `/var/lib/kanban/data/attachments` (`attachments_data`) | `KANBAN_ATTACHMENT_DIR`, `KANBAN_ATTACHMENTS_DIR`, `KB_ATTACHMENT_DIR` | Content-addressed `sha256/aa/bb/<64hex>` blobs for attachments, workspace/project icons, and user avatars. |
| `STOR-03` | `/var/lib/kanban/data/git-mirrors` (`git_mirrors_data`) | `KANBAN_REPO_MIRROR_DIR`, `KANBAN_GIT_MIRRORS_DIR`, `KB_GIT_MIRRORS_DIR` | Bare git mirrors shared between `kanban-api` and `agent-runtime` for transition gate inspection. |
| `STOR-04` | `/var/lib/kanban/data/backups` (`backups_data`) | `KB_BACKUP_DIR`, `KANBAN_BACKUP_DIR` | Encrypted `.kbbak`/`.kbkp` snapshots and automated backup retention metadata. |
| `STOR-05` | `/var/lib/kanban/data/imports` (`imports_data`) | `KANBAN_IMPORTS_DIR`, `KB_IMPORTS_DIR` | Staged Plane, Jira, GitHub, and Linear import bundles referenced by `bundle_name`. |
| `STOR-06` | `/var/lib/kanban/data/secrets/keyring.json` | `KANBAN_KEYRING_FILE`, `KB_KEYRING_PATH` | Root symmetric keys (`MASTER_KEK`, `KB_AUTH_PEPPER`, `SESSION_HMAC_KEY`); NEVER regenerate `MASTER_KEK` or `KB_AUTH_PEPPER` on database restore. |
| `STOR-07` | `/run/kanban` (`tmpfs`) | `KB_RUN_DIR`, `KB_STANDALONE_STATUS_PATH`, `KB_SETUP_TOKEN_FILE` | Ephemeral runtime Unix sockets, `standalone_status.json`, and first-boot `setup_token`. |
| `STOR-08` | `/var/lib/kanban-runner` (`runner_state_data`) | `KB_RUNNER_STATE_DIR`, `KB_RUNNER_CONFIG` | Enrolled mTLS client private key, certificate, CA bundle, and `runner.toml` for `agent-runner`. |
| `URI-01` | `^sha256/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64}$` | - | Immutable blob storage key enforced by PostgreSQL `CHECK` constraints and `LocalFilesystemBlobStore`. |
| `URI-02` | `attachment://att_<uuid>` | `attachment://<uuid>`, `/api/v1/attachments/<uuid>` | Embedded Markdown attachment references; sanitizers and `mediaUrlResolver` preserve all 3 historical forms. |
| `URI-03` | `/api/v1/{workspaces\|projects}/{id}/icon?v={sha12}` | `/api/v1/users/{id}/avatar?v={sha12}` | Cache-busted entity icon and avatar endpoints served with `Content-Security-Policy: default-src 'none'; sandbox`. |
| `URI-04` | `<effective_rp_id>` | `KB_WEBAUTHN_RP_ID`, `KANBAN_WEBAUTHN_RP_ID` | WebAuthn Relying Party ID; changing `rp_id` permanently invalidates all enrolled FIDO2 passkeys. |
| `CRYP-01..04` | `b"kanban/" + purpose` & bound AES-GCM `AAD` | - | Frozen HKDF-SHA256 `purpose` and AES-256-GCM `AAD` KAT vectors for `MASTER_KEK`, `KB_AUTH_PEPPER`, and `SESSION_HMAC_KEY`. |

