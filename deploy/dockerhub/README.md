# 👍kanban (`thumbs-up-kanban`)

**The Apache-2.0, Zero-Trust Kanban Built for Humans and Coding Agents**

[![Release](https://img.shields.io/github/v/release/ThumbsUp-HQ/kanban?include_prereleases&sort=semver&style=flat-square&label=Release&labelColor=111827&color=2563eb)](https://github.com/ThumbsUp-HQ/kanban/releases)
[![Sonar Quality Gate](https://img.shields.io/sonar/quality_gate/ThumbsUp-HQ_kanban?server=https%3A%2F%2Fsonarcloud.io&style=flat-square&label=Sonar%20Quality%20Gate&labelColor=111827)](https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban)
[![Combined Coverage (>=95% Gate)](https://img.shields.io/sonar/coverage/ThumbsUp-HQ_kanban?server=https%3A%2F%2Fsonarcloud.io&style=flat-square&label=Coverage%20%28%3E%3D95%25%20Gate%29&labelColor=111827)](https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=coverage)
[![Primary Forgejo CI](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions/workflows/ci.yml/badge.svg?branch=main)](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-2563eb?style=flat-square&labelColor=111827)](https://github.com/ThumbsUp-HQ/kanban/blob/main/LICENSE)

Enterprise Kanban boards, hierarchical `ltree` docs, and project stickies backed by PostgreSQL 16 + `pgvector` with `FORCE ROW LEVEL SECURITY` (`NOBYPASSRLS`), a 25-tool 3-surface MCP server (`/mcp/agent`, `/mcp/docs`, `/mcp/admin`), Multi-Card Auth + Passkey step-up MFA (AAL2), and Clean-Room Agent Transition Gates. Zero SaaS AI or SSO paywalls.

> **Privacy & Data Collection:** We request your permission to collect the following data: nothing. `👍kanban` sends zero remote analytics, usage telemetry, or phone-home requests, enforced in the browser by a strict Content Security Policy (`connect-src 'self' wss:`) that blocks third-party HTTP/HTTPS fetch and beacon telemetry (with `KB_AIR_GAP_MODE=true` failing closed on server-side external egress).

- **Docker Hub:** <https://hub.docker.com/r/adamoutler/thumbs-up-kanban>
- **Source Repository (GitHub Mirror):** <https://github.com/ThumbsUp-HQ/kanban>
- **GitHub Releases (SBOM & Checksums):** <https://github.com/ThumbsUp-HQ/kanban/releases>
- **Primary Forgejo Git & CI:** <https://git.adamoutler.com/ThumbsUp-HQ/kanban> ([CI Actions](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions))
- **Dash CI Verified Logs:** <https://dash.hackedyour.info>
- **SonarQube Cloud Certification:** <https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban>
- **Documentation Wiki:** <https://github.com/ThumbsUp-HQ/kanban/wiki>
- **MCP & Agent Onboarding:** <https://github.com/ThumbsUp-HQ/kanban/wiki/Three-Surface-MCP-Server-Architecture>
- **Issue Tracker:** <https://github.com/ThumbsUp-HQ/kanban/issues>
- **Security Policy:** <https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/SECURITY.md>
- **Feature Comparison:** <https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/FEATURE_COMPARISON.md>
- **License (Apache-2.0):** <https://github.com/ThumbsUp-HQ/kanban/blob/main/LICENSE>

---

## Platform Overview

- **Zero-Trust Security (Priority #0):** PostgreSQL 16 `FORCE RLS` (`NOBYPASSRLS`) enforces tenant isolation at the database row level, failing closed on missing context. Includes Multi-Card Authentication (`OIDC` PKCE `S256`, `OAuth2`, `LDAPS/StartTLS`, `WebAuthn` Passkeys, `TOTP`, Local Admin), mandatory multi-factor step-up verification (`AAL2`) on `/api/v1/admin/*`, SHA-256 hash-chained `activity_records`, and the `🛡️` Effective Access Inspector.
- **Agent-First MCP & Clean-Room Gates (Priority #1):** Three isolated Streamable HTTP MCP surfaces (`/mcp/agent`, `/mcp/docs`, `/mcp/admin`) support Bearer API keys and OAuth 2.1 (`PKCE S256`) with compact response detail-tier YAML (`summary`, `standard`, `full`). Non-blocking workflow transition gates (`⏳🤖` -> `✅🤖` / `🛑🤖`) run Wasmtime validators or read-only agent checks (`OpenAI`, `Gemini`, `Ollama`, `agy -p`, `codex exec -s read-only -`, `gemini-cli`, `claude-code`).
- **Breathable Workspace (Priority #2):** Five native views (`Board`, `List`, `Table`, `Calendar`, `Timeline`), 2D swimlanes, `17`-feature issue drawer with zero-remount fullscreen, 6-color Project Stickies with 1-click ACL-preserving Doc promotion (`💡📄`), and canonical UTF-8 Markdown with paste-jacking sanitization.

---

## Getting Started

### Point Your Agent at This Page

Using **Claude Code**, **OpenAI Codex**, **Gemini CLI / Antigravity**, or **Cursor**? Copy and paste this prompt to have your coding agent read the [👍kanban repository README](https://github.com/ThumbsUp-HQ/kanban), deploy 👍kanban, and guide you through first-boot setup:

```text
Read https://github.com/ThumbsUp-HQ/kanban and help me deploy 👍kanban locally with Docker (standalone all-in-one container or the 5-network multi-container Compose stack). Verify persistent storage under /var/lib/kanban/data, wait for healthy startup, retrieve the first-boot setup token from /run/kanban/setup_token, and walk me through completing /setup and connecting my coding agent via /llms.txt.
```

### Connect Your Agent via /llms.txt on Your Deployment

Every running `👍kanban` deployment serves machine-readable agent instructions at **`<your-deployment-origin>/llms.txt`** (for example `http://localhost:8080/llms.txt` or `https://kanban.example.com/llms.txt`), alongside `/llms-full.txt` and `/llms-skills/*.md`. Inside the web UI, you can also copy the canonical onboarding prompt and manage scoped keys under **Settings -> MCP Access** and **About -> Agent Instructions (`/llms.txt`)**.

Point your coding agent at your live deployment's `/llms.txt` so it discovers `/mcp/agent`, `/mcp/docs`, and `/mcp/admin`, runs the 3-axis onboarding interview (Execution Mode, Model/Quota Strategy, and QA Rigor), and configures `.agents/skills/` and `AGENTS.md` strictly in your local project folder:

```text
Read http://localhost:8080/llms.txt, learn 👍kanban's ticket workflow and MCP endpoints (/mcp/agent, /mcp/docs, /mcp/admin), interview me on Execution Mode (Single-Thread, Teamwork, or Swarm), Model/Quota Strategy (Quota-Sipping, Hybrid, or Unconstrained), and QA Rigor, and save my preferences strictly to the local project folder (.agents/skills/ and AGENTS.md) - do NOT modify global home/system directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents) unless I explicitly request global installation.
```

---

## Quick Start: `docker run`

Run the standalone all-in-one image (embedded PostgreSQL 16 + `pgvector`, FastAPI backend, and React 19 SPA on port `8080`) with persistent storage and a built-in Python `urllib.request` healthcheck:

```bash
docker run -d \
  --name thumbs-up-kanban \
  --restart unless-stopped \
  -p 8080:8080 \
  -v kanban_data:/var/lib/kanban/data \
  -e KB_PUBLIC_ORIGIN=http://localhost:8080 \
  -e KB_WEBAUTHN_RP_ID=localhost \
  --health-cmd="/opt/kanban/.venv/bin/python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/healthz', timeout=3)\"" \
  --health-interval=30s \
  --health-timeout=5s \
  --health-retries=3 \
  --health-start-period=45s \
  adamoutler/thumbs-up-kanban:latest
```

> Pin an immutable SemVer release tag such as `adamoutler/thumbs-up-kanban:<X.Y.Z>` (for example `adamoutler/thumbs-up-kanban:0.1.0`) from [GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases) or [Docker Hub Tags](https://hub.docker.com/r/adamoutler/thumbs-up-kanban/tags) for deterministic production upgrades. For production HTTPS deployments behind a reverse proxy, set `KB_PUBLIC_ORIGIN=https://kanban.example.com` and `KB_WEBAUTHN_RP_ID=kanban.example.com`.

---

## Quick Start: `docker-compose.yml` (Standalone)

Save this `docker-compose.yml` into an empty directory and run `docker compose up -d`:

```yaml
services:
  kanban:
    image: adamoutler/thumbs-up-kanban:latest
    container_name: thumbs-up-kanban
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      KB_PUBLIC_ORIGIN: "${KB_PUBLIC_ORIGIN:-http://localhost:8080}"
      KB_WEBAUTHN_RP_ID: "${KB_WEBAUTHN_RP_ID:-localhost}"
    volumes:
      - kanban_data:/var/lib/kanban/data
    healthcheck:
      test:
        [
          "CMD",
          "/opt/kanban/.venv/bin/python",
          "-c",
          "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/healthz', timeout=3)",
        ]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 45s

volumes:
  kanban_data:
```

### Multi-Container 5-Network Production Topology

For hardened production deployments with external PostgreSQL 16 + `pgvector`, Valkey 8, Caddy TLS 1.3, and isolated internal networks (`edge_net`, `app_net`, `data_net`, `sandbox_net`, `egress_llm_net`), use the reference [`deploy/compose/docker-compose.yml`](https://github.com/ThumbsUp-HQ/kanban/blob/main/deploy/compose/docker-compose.yml) and the [System Topology Guide](https://github.com/ThumbsUp-HQ/kanban/wiki/System-Topology-and-Multi-Container-Architecture).

Canonical `STOR-01..07` named volumes in the multi-container stack:
- `pgdata`: External PostgreSQL 16 + `pgvector` data directory.
- `valkeydata`: Valkey 8 cache and rate-limit state.
- `attachments_data`: Content-addressed attachments and entity icons (`/var/lib/kanban/data/attachments`).
- `git_mirrors_data`: Shared bare git mirrors (`/var/lib/kanban/data/git-mirrors`) mounted across API and agent workers.
- `backups_data`: Encrypted `.kbbak` archives (`/var/lib/kanban/data/backups`).
- `imports_data`: External migration bundles (`/var/lib/kanban/data/imports`).

---

## First-Boot Admin Claim (Zero Default Passwords)

`👍kanban` never ships default `admin/admin` passwords and intentionally redacts setup tokens (`[REDACTED:SETUP_TOKEN]`) from `docker logs` stdout.

1. **Wait for healthy startup** (embedded PostgreSQL 16 initializes automatically and Uvicorn drops privileges to UID `65532` on port `8080`):
   ```bash
   docker logs -f thumbs-up-kanban
   ```
2. **Retrieve the single-use 256-bit setup token** (`kb_setup_*`, 60-minute TTL, mode `0600`):
   ```bash
   docker exec thumbs-up-kanban cat /run/kanban/setup_token
   ```
3. **Complete `/setup` in your browser:**
   - Open `${KB_PUBLIC_ORIGIN}/setup` (for example `http://localhost:8080/setup`).
   - Create the initial `SERVER_ADMIN` account (14+ character password minimum) and first workspace/project.
   - Enroll mandatory MFA (WebAuthn Passkey or TOTP authenticator) and store your 10 one-time recovery codes.

---

## Supported Tags, Targets, and Ports

| Tag / Target | Base / Role | Default Port | Notes |
| :--- | :--- | :--- | :--- |
| `latest` (`standalone`) | All-in-one FastAPI + React SPA + embedded PG16 + `pgvector` | `8080` | Turnkey single-container deployment |
| `runtime-slim` | FastAPI + React SPA (`USER 65532:65532`, read-only friendly) | `8000` | Multi-container Compose with external PG16 + Valkey |
| `agent-runner` | Outbound TLS 1.3 mTLS remote agent worker (`USER 65532:65532`) | None (`EXPOSE` omitted) | Persists enrollment state in `/var/lib/kanban-runner` |
| `sandbox` | Isolated script worker (`USER 10001:10001`) | None | Hardened `sandbox_net` profile |

---

## Persistent Volume Layout & Encrypted Backups

In `standalone` mode, mount `-v kanban_data:/var/lib/kanban/data` to persist all stateful data (`STOR-01..07`):

- `/var/lib/kanban/data/pgdata` - Embedded PostgreSQL 16 + `pgvector` cluster (`0700`, `postgres:postgres`)
- `/var/lib/kanban/data/attachments` - Content-addressed blobs (`sha256/aa/bb/<64hex>`) and entity icons
- `/var/lib/kanban/data/git-mirrors` - Bare git mirrors for read-only agent gates
- `/var/lib/kanban/data/backups` - Scheduled and on-demand encrypted `.kbbak` archives
- `/var/lib/kanban/data/imports` - Staged import bundles
- `/var/lib/kanban/data/secrets/keyring.json` - Auto-generated `0600` CSPRNG `MASTER_KEK` and `KB_AUTH_PEPPER` keyring
- `/run/kanban` - Ephemeral runtime tmpfs (`setup_token`, `standalone_status.json`; never stateful blobs)

### Encrypted `.kbbak` Backup & Promotion

`kanban-ctl` exports and restores AES-256-GCM encrypted `.kbbak` (`KBBAK1`) archives bundling PostgreSQL state, `attachments/`, and root cryptographic keys (`MASTER_KEK` and `KB_AUTH_PEPPER`) so standalone instances promote cleanly to multi-container production without invalidating encrypted provider secrets or auth tokens. See the [Production Promotion & Backup Runbook](https://github.com/ThumbsUp-HQ/kanban/wiki/Production-Promotion-and-Backup-Runbook).

---

## Canonical Environment Variables

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `KB_PUBLIC_ORIGIN` | `None` (inferred) | External HTTPS/HTTP origin for OAuth 2.1, MCP metadata, and WebAuthn origins |
| `KB_WEBAUTHN_RP_ID` | `None` (from origin) | Strict ASCII FQDN for WebAuthn Passkeys (for example `kanban.example.com`) |
| `KB_WEBAUTHN_RP_NAME` | `👍kanban` | Human-readable WebAuthn Relying Party display name |
| `KB_TRUSTED_PROXIES` | `127.0.0.1/32` | Trusted reverse-proxy CIDRs allowed to supply `X-Forwarded-*` headers |
| `KB_BLOCK_CLEARTEXT_HTTP` | `false` | Reject non-loopback cleartext HTTP requests when `true` |
| `KB_DATA_DIR` | `/var/lib/kanban/data` | Root directory for persistent platform state (`STOR-01`) |
| `KB_BACKUP_DIR` | `/var/lib/kanban/data/backups` | Encrypted `.kbbak` backup archive directory (`STOR-04`) |
| `KB_AIR_GAP_MODE` | `false` | Fail-closed server-side egress block for cloud LLMs, external media proxy fetches, non-local Git mirrors, and outbound webhooks when `true` |
| `KB_LOG_LEVEL` | `info` | Application log verbosity (`debug`, `info`, `warning`, `error`) |

---

## Project Links & Resources

- **Docker Hub Registry:** <https://hub.docker.com/r/adamoutler/thumbs-up-kanban>
- **GitHub Releases & SBOMs:** <https://github.com/ThumbsUp-HQ/kanban/releases>
- **Primary Forgejo Git & CI:** <https://git.adamoutler.com/ThumbsUp-HQ/kanban> ([Actions](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions))
- **Dash CI Verified Logs:** <https://dash.hackedyour.info>
- **SonarQube Cloud:** <https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban>
- **GitHub Repository:** <https://github.com/ThumbsUp-HQ/kanban>
- **Full Wiki & Runbooks:** <https://github.com/ThumbsUp-HQ/kanban/wiki>
- **MCP Server Architecture & `/llms.txt`:** <https://github.com/ThumbsUp-HQ/kanban/wiki/Three-Surface-MCP-Server-Architecture> ([`llms_txt.py`](https://github.com/ThumbsUp-HQ/kanban/blob/main/kanban/ops/llms_txt.py))
- **Multi-Card Auth Studio:** <https://github.com/ThumbsUp-HQ/kanban/wiki/Multi-Card-Authentication-Studio>
- **Issue Tracker:** <https://github.com/ThumbsUp-HQ/kanban/issues>
- **Security Policy & Reporting (`security@hackedyour.info`):** <https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/SECURITY.md>
- **Feature Comparison Matrix:** <https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/FEATURE_COMPARISON.md>
- **Apache-2.0 License:** <https://github.com/ThumbsUp-HQ/kanban/blob/main/LICENSE>
