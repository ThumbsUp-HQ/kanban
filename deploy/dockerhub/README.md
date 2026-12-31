# 👍kanban (`thumbs-up-kanban`)

**Open-source project boards, nested docs, and AI agent workflows without SaaS paywalls.**

[![Release](https://img.shields.io/github/v/release/ThumbsUp-HQ/kanban?include_prereleases&sort=semver&style=flat-square&label=Release&labelColor=111827&color=2563eb)](https://github.com/ThumbsUp-HQ/kanban/releases)
[![Sonar Quality Gate Status](https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban)
[![Combined Coverage (>=95% Gate)](https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=coverage)](https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=coverage)
[![Primary Forgejo CI](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions/workflows/ci.yml/badge.svg?branch=main)](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-2563eb?style=flat-square&labelColor=111827)](https://github.com/ThumbsUp-HQ/kanban/blob/main/LICENSE)

Self-hosted Kanban boards, nested project docs, sticky notes, and AI agent workflows backed by embedded PostgreSQL 16 + `pgvector`. Includes Google/OIDC SSO, Active Directory (LDAPS), hardware Passkeys, database-enforced row privacy, tamper-evident audit logs, 24 low-token MCP tools across 3 isolated surfaces (`/mcp/agent`, `/mcp/docs`, `/mcp/admin`), and read-only Git QA gates under Apache-2.0 with zero SaaS AI or SSO paywalls.

> **Privacy & Data Collection:** We request your permission to collect the following data: nothing. `👍kanban` sends zero remote analytics, usage telemetry, or phone-home requests, enforced in the browser by a strict Content Security Policy (`connect-src 'self' wss://<authority>` when `KB_PUBLIC_ORIGIN` is configured, `'self'` baseline fallback) that blocks third-party HTTP/HTTPS fetch and beacon telemetry (with `KB_AIR_GAP_MODE=true` failing closed on server-side external egress).

- **Docker Hub:** <https://hub.docker.com/r/adamoutler/thumbs-up-kanban>
- **Source Repository (GitHub Mirror):** <https://github.com/ThumbsUp-HQ/kanban>
- **GitHub Releases (SBOM & Checksums):** <https://github.com/ThumbsUp-HQ/kanban/releases>
- **Primary Forgejo Git & CI:** <https://git.adamoutler.com/ThumbsUp-HQ/kanban> ([CI Actions](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions))
- **Dash CI Verified Logs:** <https://dash.hackedyour.info>
- **SonarQube Cloud Certification:** <https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban>
- **Documentation Wiki:** <https://github.com/ThumbsUp-HQ/kanban/wiki>
- **Getting Started Guide:** <https://github.com/ThumbsUp-HQ/kanban/wiki/Getting-Started>
- **Importing from Jira, Linear, GitHub & Plane:** <https://github.com/ThumbsUp-HQ/kanban/wiki/Importing-from-Jira-Linear-GitHub-and-Plane>
- **Connect Coding Agents via MCP:** <https://github.com/ThumbsUp-HQ/kanban/wiki/Connecting-Coding-Agents-via-MCP>
- **Issue Tracker:** <https://github.com/ThumbsUp-HQ/kanban/issues>
- **Security Policy:** <https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/SECURITY.md>
- **Feature Comparison:** <https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/FEATURE_COMPARISON.md>
- **License (Apache-2.0):** <https://github.com/ThumbsUp-HQ/kanban/blob/main/LICENSE>

---

## Why Teams Run 👍kanban

- **Boards, 5 Views & Stickies-to-Docs:** Switch any backlog across Board, List, inline Table, Calendar, and dependency Timeline. Capture rough notes on color-coded Stickies and promote them into nested Markdown Docs with permissions copied automatically.
- **Coding Agents Without Token Bloat or AI Taxes:** Connect Claude Code, Cursor, Gemini CLI, Antigravity, or Codex over `/mcp/agent` (9 focused tools), `/mcp/docs` (3 tools), and `/mcp/admin` (12 tools) using compact YAML (`summary`, `standard`, `full`) instead of 100-endpoint JSON wrappers. Bring your own OpenAI or Gemini key or run 100% offline Ollama, and verify work automatically with read-only Git QA gates (`⏳🤖` -> `✅🤖` / `🛑🤖`).
- **Enterprise SSO, Passkeys & Database Privacy Included Free:** Google/OIDC SSO, Active Directory (LDAPS), Passkeys, TOTP, admin step-up MFA, immutable SHA-256 audit logs, and PostgreSQL row-level isolation with the live `🛡️` Access Inspector all ship in core Apache-2.0.

---

## Getting Started

### Setup: Just copy it to your agent

| 1. Paste 1 Prompt | 2. Agent Boots & Tailors Board | 3. You Take Over in 2 Tabs |
| :--- | :--- | :--- |
| Copy the 38-word setup prompt below into Claude Code, Codex, Gemini CLI / Antigravity, or Cursor. | Your agent boots 👍kanban locally on `127.0.0.1:8080`, reads `/llms.txt`, names your starter project, and tailors your board. | You rotate your initial password / MFA in Tab 1 and mint a scoped MCP key in Tab 2. |

```text
Goal: set up 👍kanban locally and hand control back to me. Read
https://raw.githubusercontent.com/ThumbsUp-HQ/kanban/v0.1.0/llms-setup.txt
and execute one step at a time: start Docker, read
http://localhost:8080/llms.txt, tailor my project and repo skills, then open
the password and MCP token tabs. Never read /run/kanban/setup_token; ask me
to retrieve it in my own terminal.
```

- **What your agent automates:** Starts the local container, discovers your repository context (automatically naming your starter project from the repo or defaulting to `General`), tailors columns and fields by role (such as `CVE / Advisory ID`, `Impact`, and `Likelihood` fields for security engineers vs lean boards for standard developers), and writes `.agents/skills/` and `AGENTS.md` strictly inside your repo folder.
- **What your agent never touches:** Global home/system directories (`~/.claude`, `~/.codex`, `~/.gemini`, `~/.agents`), your master password, MFA passkeys/TOTP secrets, or plaintext MCP tokens after minting.
- **Where you take over:** Complete the 2-tab human custody handover in your browser: Tab 1 rotates your initial password / MFA (`/settings/profile?onboarding=password#change-password`) and Tab 2 mints your scoped MCP key (`/settings/mcp?scope=project&onboarding=token`).

### Point Your Agent at This Page

Using **Claude Code**, **OpenAI Codex**, **Gemini CLI / Antigravity**, or **Cursor**? Copy this prompt to have your coding agent read the [👍kanban repository README](https://github.com/ThumbsUp-HQ/kanban), deploy 👍kanban, and walk you through setup:

```text
Read https://github.com/ThumbsUp-HQ/kanban and help me deploy 👍kanban locally with Docker (Option 1 standalone Compose with a digest-pinned release image, Option 2 pinned-tag GitHub docker build + run, Option 3 local source build, or the 5-network multi-container Compose stack). Verify persistent storage under /var/lib/kanban/data and wait for healthy startup. Do NOT read /run/kanban/setup_token or handle the setup URL; prompt me to retrieve it in my own terminal, then walk me through connecting my coding agent via /llms.txt.
```

### Connect Your Agent via /llms.txt on Your Deployment

Every running `👍kanban` deployment serves machine-readable agent instructions at **`<your-deployment-origin>/llms.txt`** (for example `http://localhost:8080/llms.txt` or `https://kanban.example.com/llms.txt`), alongside `/llms-full.txt` and `/llms-skills/*.md`. Inside the web UI, copy the canonical prompt and manage keys under **Settings -> MCP Access** and **About -> Agent Instructions (`/llms.txt`)**.

Point your coding agent at your live deployment's `/llms.txt` so it discovers `/mcp/agent`, `/mcp/docs`, and `/mcp/admin`, runs the onboarding interview, and saves `.agents/skills/` and `AGENTS.md` strictly inside your project folder:

```text
Read http://localhost:8080/llms.txt, learn 👍kanban's ticket workflow and MCP endpoints (/mcp/agent, /mcp/docs, /mcp/admin), interview me on Execution Mode (Single-Thread, Teamwork, or Swarm), Model/Quota Strategy (Quota-Sipping, Hybrid, or Unconstrained), and QA Rigor, and save my preferences strictly to the local project folder (.agents/skills/ and AGENTS.md) - do NOT modify global home/system directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents) unless I explicitly request global installation.
```

---

## Option 1: Docker Compose from Docker Hub (Recommended)

Save this `compose.yaml` into an **empty directory** (or use [`deploy/standalone/compose.yaml`](https://github.com/ThumbsUp-HQ/kanban/blob/main/deploy/standalone/compose.yaml) from a cloned repository) and run `docker compose up -d --wait`:

```yaml
services:
  kanban:
    image: "${KB_IMAGE:-ghcr.io/thumbsup-hq/thumbs-up-kanban:v0.1.0@sha256:<RELEASE_DIGEST>}"
    container_name: thumbs-up-kanban
    restart: unless-stopped
    stop_grace_period: 15s
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 256
    mem_limit: 1g
    ports:
      - "127.0.0.1:8080:8080"
    environment:
      KB_PUBLIC_ORIGIN: "${KB_PUBLIC_ORIGIN:-http://localhost:8080}"
      # Set true behind an HTTPS reverse proxy or non-loopback origin.
      KB_BLOCK_CLEARTEXT_HTTP: "${KB_BLOCK_CLEARTEXT_HTTP:-false}"
    volumes:
      - kanban_data:/var/lib/kanban/data
    tmpfs:
      - /run/kanban:rw,noexec,nosuid,nodev,size=16m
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

```bash
# In an empty directory containing compose.yaml:
docker compose up -d --wait

# Or from a cloned repo root, pass -f deploy/standalone/compose.yaml (never run bare docker compose up -d on the root 5-network docker-compose.yml):
docker compose -f deploy/standalone/compose.yaml up -d --wait
```

> Pin an immutable `@sha256:<RELEASE_DIGEST>` digest from [GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases) (or the [Docker Hub mirror](https://hub.docker.com/r/adamoutler/thumbs-up-kanban/tags)) and verify `SHA256SUMS.txt` with `cosign verify-blob --key cosign.pub --bundle SHA256SUMS.txt.sigstore.json SHA256SUMS.txt` before starting. Set `KB_BLOCK_CLEARTEXT_HTTP=true` behind HTTPS proxies, and leave `KB_WEBAUTHN_RP_ID` unset unless pinning a parent domain so WebAuthn auto-derives cleanly from `KB_PUBLIC_ORIGIN`.

---

## `docker run` with Digest Pinning & Build from Source

### Option 1B: `docker run` (Digest-Pinned Release Image)

Run the standalone all-in-one image (embedded PostgreSQL 16 + `pgvector`, FastAPI backend, and React 19 SPA on loopback `127.0.0.1:8080`) with persistent storage, hardening flags, and a built-in Python `urllib.request` healthcheck:

```bash
export KB_IMAGE="ghcr.io/thumbsup-hq/thumbs-up-kanban:v0.1.0@sha256:<RELEASE_DIGEST>"
docker run -d \
  --name thumbs-up-kanban \
  --restart unless-stopped \
  --stop-timeout 15 \
  --security-opt no-new-privileges:true \
  --pids-limit 256 \
  --memory 1g \
  -p 127.0.0.1:8080:8080 \
  -e KB_PUBLIC_ORIGIN=http://localhost:8080 \
  -e KB_BLOCK_CLEARTEXT_HTTP=false \
  -v kanban_data:/var/lib/kanban/data \
  --tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m \
  --health-cmd="/opt/kanban/.venv/bin/python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/healthz', timeout=3)\"" \
  --health-interval=30s \
  --health-timeout=5s \
  --health-retries=3 \
  --health-start-period=45s \
  "${KB_IMAGE}"
```

### Option 2: Build and Run Directly from GitHub (Pinned Tag Ref)

```bash
docker build --target standalone -t thumbs-up-kanban:v0.1.0 https://github.com/ThumbsUp-HQ/kanban.git#v0.1.0
docker run -d \
  --name thumbs-up-kanban \
  --restart unless-stopped \
  --stop-timeout 15 \
  --security-opt no-new-privileges:true \
  --pids-limit 256 \
  --memory 1g \
  -p 127.0.0.1:8080:8080 \
  -e KB_PUBLIC_ORIGIN=http://localhost:8080 \
  -e KB_BLOCK_CLEARTEXT_HTTP=false \
  -v kanban_data:/var/lib/kanban/data \
  --tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m \
  --health-cmd="/opt/kanban/.venv/bin/python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/healthz', timeout=3)\"" \
  --health-interval=30s \
  --health-timeout=5s \
  --health-retries=3 \
  --health-start-period=45s \
  thumbs-up-kanban:v0.1.0
```

### Option 3: Build and Run from Local Source (with Git Provenance)

```bash
docker build \
  --target standalone \
  --build-arg KB_GIT_COMMIT="$(git rev-parse --short=12 HEAD)" \
  --build-arg KB_GIT_COMMIT_COUNT="$(git rev-list --count HEAD)" \
  --build-arg KB_BUILD_TIMESTAMP="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  -t thumbs-up-kanban:local .
docker run -d \
  --name thumbs-up-kanban \
  --restart unless-stopped \
  --stop-timeout 15 \
  -p 127.0.0.1:8080:8080 \
  -e KB_PUBLIC_ORIGIN=http://localhost:8080 \
  -v kanban_data:/var/lib/kanban/data \
  --tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m \
  --health-cmd="/opt/kanban/.venv/bin/python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/healthz', timeout=3)\"" \
  --health-interval=30s \
  --health-timeout=5s \
  --health-retries=3 \
  --health-start-period=45s \
  thumbs-up-kanban:local
```

### Multi-Container 5-Network Production Topology

For hardened production deployments with external PostgreSQL 16 + `pgvector`, Valkey 8, Caddy TLS 1.3, and 5 isolated networks (`edge_net`, `app_net`, `data_net`, `sandbox_net`, `egress_llm_net`), use [`deploy/compose/docker-compose.yml`](https://github.com/ThumbsUp-HQ/kanban/blob/main/deploy/compose/docker-compose.yml) and the [Multi-Container Architecture Guide](https://github.com/ThumbsUp-HQ/kanban/wiki/Multi-Container-and-5-Network-Architecture).

Named persistent volumes in the multi-container stack:
- `pgdata`: External PostgreSQL 16 + `pgvector` cluster.
- `valkeydata`: Valkey 8 cache and rate-limit state.
- `attachments_data`: Content-addressed attachments and entity icons (`/var/lib/kanban/data/attachments`).
- `git_mirrors_data`: Shared bare git mirrors (`/var/lib/kanban/data/git-mirrors`).
- `backups_data`: Encrypted `.kbbak` archives (`/var/lib/kanban/data/backups`).
- `imports_data`: Staged import bundles (`/var/lib/kanban/data/imports`).

---

## First-Boot Admin Claim (Zero Default Passwords)

`👍kanban` never ships default `admin/admin` passwords and redacts setup tokens (`[REDACTED:SETUP_TOKEN]`) from `docker logs` stdout.

1. **Wait for healthy startup** (embedded PostgreSQL 16 initializes automatically on port `8080`):
   ```bash
   docker logs -f thumbs-up-kanban
   ```
2. **Human operator only - print the single-use setup URL** (`kb_setup_*`, 60-minute TTL, mode `0600`; never delegate this command to coding agents):
   ```bash
   printf 'http://localhost:8080/setup?token=%s\n' "$(docker exec thumbs-up-kanban cat /run/kanban/setup_token)"
   ```
3. **Open the full `/setup?token=<TOKEN>` URL in your browser** (never open bare `/setup` without `?token=...`):
   - **`http://localhost:8080`:** Supports both **Passkey (WebAuthn)** and **Authenticator App (TOTP)**.
   - **`http://127.0.0.1:8080` or `http://<LAN_IP>:8080`:** Select **Authenticator App (TOTP)** (browsers forbid WebAuthn Passkeys on non-localhost HTTP and raw IP origins; set `KB_PUBLIC_ORIGIN=http://<LAN_IP>:8080` and omit `KB_WEBAUTHN_RP_ID`).
   - **HTTPS Reverse Proxy:** Set `KB_PUBLIC_ORIGIN=https://kanban.example.com` and `KB_TRUSTED_PROXIES=<PROXY_CIDR>` (empty `""` / disabled by default). Both Passkeys and TOTP work.
4. **Complete all 3 wizard steps:** Create your initial admin account (14+ char password) and workspace/project, enroll 2FA, and save your 10 one-time recovery codes.

---

## Supported Tags, Targets, and Ports

| Tag / Target | Role | Default Port | Notes |
| :--- | :--- | :--- | :--- |
| `latest` (`standalone`) | All-in-one FastAPI + React SPA + embedded PG16 + `pgvector` | `8080` | Turnkey single-container deployment |
| `runtime-slim` | FastAPI + React SPA (`USER 65532:65532`, read-only friendly) | `8000` | Multi-container Compose with external PG16 + Valkey |
| `agent-runner` | Outbound TLS 1.3 mTLS remote agent worker (`USER 65532:65532`) | None (`EXPOSE` omitted) | Persists enrollment state in `/var/lib/kanban-runner` |
| `sandbox` | Isolated script worker (`USER 10001:10001`) | None | Hardened `sandbox_net` profile |

---

## Persistent Volume Layout & Encrypted Backups

Mount `-v kanban_data:/var/lib/kanban/data` in `standalone` mode to persist all platform state:

- `/var/lib/kanban/data/pgdata` - Embedded PostgreSQL 16 + `pgvector` cluster
- `/var/lib/kanban/data/attachments` - Content-addressed attachments and entity icons
- `/var/lib/kanban/data/git-mirrors` - Bare git mirrors for read-only agent QA gates
- `/var/lib/kanban/data/backups` - Scheduled and on-demand AES-256-GCM `.kbbak` backups
- `/var/lib/kanban/data/imports` - Staged import bundles
- `/var/lib/kanban/data/secrets/keyring.json` - Auto-generated `0600` cryptographic keyring (`MASTER_KEK`, `KB_AUTH_PEPPER`)
- `/run/kanban` - Ephemeral runtime tmpfs (`setup_token`, runtime status)

AES-256-GCM `.kbbak` archives bundle database state, `attachments/`, and root keys together so standalone instances upgrade cleanly to multi-container production without breaking encrypted provider keys or tokens. See [Self-Hosting with Docker, HTTPS Reverse Proxy, and Encrypted Backups](https://github.com/ThumbsUp-HQ/kanban/wiki/Self-Hosting-Docker-and-Backups).

---

## Canonical Environment Variables

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `KB_PUBLIC_ORIGIN` | `None` (inferred) | External HTTPS/HTTP origin for OAuth 2.1, MCP metadata, and WebAuthn origins |
| `KB_WEBAUTHN_RP_ID` | `None` (from origin) | Strict ASCII FQDN for WebAuthn Passkeys (for example `kanban.example.com`) |
| `KB_WEBAUTHN_RP_NAME` | `👍kanban` | Human-readable WebAuthn Relying Party display name |
| `KB_TRUSTED_PROXIES` | `""` (empty / disabled) | Trusted reverse-proxy CIDRs allowed to supply `X-Forwarded-*` headers |
| `KB_BLOCK_CLEARTEXT_HTTP` | `false` | Reject non-loopback cleartext HTTP requests when `true` |
| `KB_DATA_DIR` | `/var/lib/kanban/data` | Root directory for persistent platform state |
| `KB_BACKUP_DIR` | `/var/lib/kanban/data/backups` | Encrypted `.kbbak` backup archive directory |
| `KB_AIR_GAP_MODE` | `false` | Fail-closed server-side egress block for cloud LLMs, external media proxy fetches, non-local Git mirrors, and outbound webhooks |
| `KB_LOG_LEVEL` | `info` | Application log verbosity (`debug`, `info`, `warning`, `error`) |

---

## Project Links & Resources

- **Docker Hub Registry:** <https://hub.docker.com/r/adamoutler/thumbs-up-kanban>
- **GitHub Releases & SBOMs:** <https://github.com/ThumbsUp-HQ/kanban/releases>
- **Primary Forgejo Git & CI:** <https://git.adamoutler.com/ThumbsUp-HQ/kanban> ([Actions](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions))
- **Dash CI Verified Logs:** <https://dash.hackedyour.info>
- **SonarQube Cloud:** <https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban>
- **GitHub Repository:** <https://github.com/ThumbsUp-HQ/kanban>
- **Full Wiki & Guides:** <https://github.com/ThumbsUp-HQ/kanban/wiki/Home>
- **MCP Onboarding & `/llms.txt`:** <https://github.com/ThumbsUp-HQ/kanban/wiki/Connecting-Coding-Agents-via-MCP> ([`llms_txt.py`](https://github.com/ThumbsUp-HQ/kanban/blob/main/kanban/ops/llms_txt.py))
- **SSO, LDAP & Passkeys Guide:** <https://github.com/ThumbsUp-HQ/kanban/wiki/SSO-LDAP-Passkeys-and-2FA>
- **Issue Tracker:** <https://github.com/ThumbsUp-HQ/kanban/issues>
- **Security Policy (`security@hackedyour.info`):** <https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/SECURITY.md>
- **Feature Comparison Matrix:** <https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/FEATURE_COMPARISON.md>
- **Apache-2.0 License:** <https://github.com/ThumbsUp-HQ/kanban/blob/main/LICENSE>
