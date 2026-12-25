# 👍kanban

**The Apache-2.0, Zero-Trust Kanban Built for Humans and Coding Agents**

*Enterprise boards, hierarchical docs, and stickies backed by PostgreSQL `FORCE RLS`, 25 low-token MCP tools across 3 isolated surfaces, and zero SaaS AI paywalls.*

[![Release](https://img.shields.io/github/v/release/ThumbsUp-HQ/kanban?include_prereleases&sort=semver&style=flat-square&label=Release&labelColor=111827&color=2563eb)](https://github.com/ThumbsUp-HQ/kanban/releases)
[![Docker Hub](https://img.shields.io/docker/pulls/adamoutler/thumbs-up-kanban?style=flat-square&label=Docker%20Hub&labelColor=111827&color=0ea5e9)](https://hub.docker.com/r/adamoutler/thumbs-up-kanban)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-2563eb?style=flat-square&labelColor=111827)](./LICENSE)
[![Python 3.12+ | FastAPI](https://img.shields.io/badge/Python-3.12%2B%20%7C%20FastAPI-009688?style=flat-square&labelColor=111827)](./pyproject.toml)
[![PostgreSQL 16 | FORCE RLS](https://img.shields.io/badge/PostgreSQL%2016-FORCE%20RLS-336791?style=flat-square&labelColor=111827)](./docs/SECURITY.md)
[![MCP 2025-06-18 | 3 Surfaces | 25 Tools](https://img.shields.io/badge/MCP%202025--06--18-3%20Surfaces%20%7C%2025%20Tools-6f42c1?style=flat-square&labelColor=111827)](https://github.com/ThumbsUp-HQ/kanban/wiki/Three-Surface-MCP-Server-Architecture)
<br/>
[![Primary Forgejo CI](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions/workflows/ci.yml/badge.svg?branch=main)](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions)
[![Dash CI: 12-Job Verified Logs](https://img.shields.io/badge/Dash%20CI-12--Job%20Verified%20Logs-16a34a?style=flat-square&labelColor=111827)](https://dash.hackedyour.info)
[![Combined Coverage (>=95% Gate)](https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=coverage)](https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=coverage)
[![STRIDE & FORCE RLS Security Gate](https://img.shields.io/badge/Security%20Gate-STRIDE%20%26%20FORCE%20RLS-15803d?style=flat-square&labelColor=111827)](./.forgejo/workflows/ci.yml)
[![<20ms RLS SLA Perf Budgets](https://img.shields.io/badge/Perf%20Budgets-%3C20ms%20RLS%20SLA-0f766e?style=flat-square&labelColor=111827)](./.forgejo/workflows/ci.yml)
<br/>
[![Sonar Quality Gate Status](https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban)
[![Sonar Security Rating](https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=security_rating)](https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=security_rating)
[![Sonar Reliability Rating](https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=reliability_rating)](https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=reliability_rating)
[![Sonar Maintainability Rating](https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=sqale_rating)](https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=sqale_rating)
[![Sonar Vulnerabilities](https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=vulnerabilities)](https://sonarcloud.io/project/issues?id=ThumbsUp-HQ_kanban&types=VULNERABILITY&resolved=false)
[![Sonar Duplicated Lines (%)](https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=duplicated_lines_density)](https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=duplicated_lines_density)
<br/>
[![CycloneDX 1.5 SBOM & SHA-256 Checksums](https://img.shields.io/badge/SBOM-CycloneDX%201.5%20%2B%20SHA--256-1d4ed8?style=flat-square&labelColor=111827)](https://github.com/ThumbsUp-HQ/kanban/releases)
[![Container SEC-INFRA-006 Zero-Secrets Verified](https://img.shields.io/badge/SEC--INFRA--006-Zero--Secrets%20Verified-16a34a?style=flat-square&labelColor=111827)](./.forgejo/workflows/ci.yml)
[![Zero Copyleft Supply-Chain Gate](https://img.shields.io/badge/Supply%20Chain-Zero%20Copyleft%20Gate-15803d?style=flat-square&labelColor=111827)](./scripts/license_gate.py)
[![SHA-384 Frontend SRI & Zero-Telemetry CSP](https://img.shields.io/badge/Browser%20Hardening-SHA--384%20SRI%20%26%20CSP-0f766e?style=flat-square&labelColor=111827)](./docs/SECURITY.md)

Most issue trackers bolt AI onto a per-seat SaaS paywall and wrap 70 to 120+ REST endpoints into a context-burning MCP server. **👍kanban** (`thumbs-up-kanban`) flips the stack: **Security is Priority #0**, **Agent-First Ergonomics are Priority #1**, and **Breathable UI is Priority #2**. Run a full 5-view engineering workspace (`Board`, `List`, `Table`, `Calendar`, `Timeline`), `ltree` Docs, and Project Stickies in one `Apache-2.0` container with embedded PostgreSQL 16 + `pgvector`, Multi-Card OIDC/LDAPS/Passkeys, and native `OpenAI`, `Gemini`, `Ollama`, `Codex`, `Claude Code`, and `Antigravity` workflow gates.

> **Privacy & Data Collection:** We request your permission to collect the following data: nothing. `👍kanban` sends zero remote analytics, usage telemetry, or phone-home requests, enforced in the browser by a strict Content Security Policy (`connect-src 'self' wss:`) that blocks third-party HTTP/HTTPS fetch and beacon telemetry (with `KB_AIR_GAP_MODE=true` failing closed on server-side external egress).

[Getting Started](#getting-started) | [Quick Start (60s)](#quick-start-in-60-seconds) | [Docker Hub](https://hub.docker.com/r/adamoutler/thumbs-up-kanban) | [GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases) | [CI/CD Status](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions) | [Full Start Guide (Wiki)](#full-start-guide-and-documentation) | [Feature Comparison](#features-comparison) | [Why Teams Switch](#why-teams-switch-to-kanban) | [Architecture](#system-architecture) | [Engineering & CI/CD](#how-we-engineer-and-certify-every-commit) | [Local Dev & CLI](#local-development-and-cli-validation)

![👍kanban 2D swimlane board showing State columns, Priority lanes (Urgent and High), and active filter chips](kanban/web/public/docs-images/29-filter-and-2d-swimlanes.png)
*2D swimlane board (`State` x `Priority`) with active `Urgent` and `High` filter chips across `Backlog`, `Todo`, `In Progress`, and `In Review`.*

---

## Why You Need 👍kanban

- **Zero SaaS AI or SSO Paywalls:** Multi-Card `OIDC`, `LDAPS`, `WebAuthn` Passkeys, immutable audit logs, custom fields, and BYOK/local AI ship free in the `Apache-2.0` core.
- **No More MCP Context Collapse:** Instead of dumping 30,000 to 60,000+ schema tokens of raw REST wrappers into an LLM window, **25 intent-driven MCP tools** across **3 isolated surfaces** return compact YAML with `summary`, `standard`, and `full` detail tiers (LOD, `>=78%` token reduction vs JSON).
- **Authorization Enforced in PostgreSQL, Not Just Middleware:** Every tenant table enforces `FORCE ROW LEVEL SECURITY` (`NOBYPASSRLS`), fails closed without bound session context, normalizes `404` responses to a 25ms timing floor, and exposes effective readers via the `🛡️` Access Inspector pill.
- **Boards, Docs, and Stickies in One Graph:** Issues, `ltree` Docs, and 6-color Project Stickies share one unified PostgreSQL cross-entity object graph (Universal Object Graph) storing canonical UTF-8 Markdown only, with 1-click ACL-preserving Sticky-to-Doc promotion (`💡📄`) and an automated 6-class Link Auditor.
- **Safe, Non-Blocking Agent Execution:** Run `agy -p`, `codex exec -s read-only -`, `gemini-cli`, or `claude-code` over read-only repository mounts via direct stdin-pipe CLI runners (zero-shell `execve`), or hold workflow transitions on provisional async gates (`⏳🤖` -> `✅🤖` / `🛑🤖`) without locking human work.

---

## Getting Started

### Setup: Just copy it to your agent

| 1. Paste 1 Prompt | 2. Agent Boots & Tailors Board | 3. You Take Over in 2 Tabs |
| :--- | :--- | :--- |
| Copy the 38-word setup prompt below into Claude Code, Codex, Gemini CLI / Antigravity, or Cursor. | Your agent boots 👍kanban locally on `127.0.0.1:8080`, reads `/llms.txt`, names your starter project, and tailors your board. | You rotate your initial password / MFA in Tab 1 and mint a scoped MCP key in Tab 2. |

```text
Goal: set up 👍kanban locally and hand control back to me. Read
https://raw.githubusercontent.com/ThumbsUp-HQ/kanban/main/llms-setup.txt
and execute one step at a time: start Docker, read
http://localhost:8080/llms.txt, tailor my project and repo skills, then open
the password and MCP token tabs.
```

- **What your agent automates:** Starts the local container, discovers your repository context (automatically naming your starter project from the repo or defaulting to `General`), tailors columns and fields by role (such as `CVE / Advisory ID`, `Impact`, and `Likelihood` fields for security engineers vs lean boards for standard developers), and writes `.agents/skills/` and `AGENTS.md` strictly inside your repo folder.
- **What your agent never touches:** Global home/system directories (`~/.claude`, `~/.codex`, `~/.gemini`, `~/.agents`), your master password, MFA passkeys/TOTP secrets, or plaintext MCP tokens after minting.
- **Where you take over:** Complete the 2-tab human custody handover in your browser: Tab 1 rotates your initial password / MFA (`/settings/profile?onboarding=password#change-password`) and Tab 2 mints your scoped MCP key (`/settings/mcp?scope=project&onboarding=token`).

### Point Your Agent at This Page

Prefer to point your coding agent directly at this README instead? Copy and paste this prompt:

```text
Read https://github.com/ThumbsUp-HQ/kanban and help me deploy 👍kanban locally with Docker (Option 1 standalone Compose from Docker Hub, Option 2 direct GitHub docker build + run, Option 3 local source build, or the 5-network multi-container Compose stack). Verify persistent storage under /var/lib/kanban/data, wait for healthy startup, retrieve the first-boot setup token from /run/kanban/setup_token to build the /setup?token=... claim URL, and walk me through completing the setup wizard and connecting my coding agent via /llms.txt.
```

### Quick Start in 60 Seconds

Choose one of three validated single-container installation tracks below. All three tracks start the same container name (`thumbs-up-kanban`) bound to loopback `127.0.0.1:8080` with persistent PostgreSQL 16 + `pgvector` storage in `kanban_data:/var/lib/kanban/data`, ephemeral runtime state in `/run/kanban` (`tmpfs`), and a shared first-boot claim flow.

#### Option 1: Docker Compose from Docker Hub (Recommended Premier Path)

Save the following standalone `compose.yaml` into an **empty directory** (or use [`deploy/standalone/compose.yaml`](./deploy/standalone/compose.yaml) from a cloned repository) and run `docker compose up -d --wait`:

```yaml
services:
  kanban:
    image: "${KB_IMAGE:-adamoutler/thumbs-up-kanban:latest}"
    container_name: thumbs-up-kanban
    restart: unless-stopped
    stop_grace_period: 15s
    ports:
      - "127.0.0.1:8080:8080"
    environment:
      KB_PUBLIC_ORIGIN: "${KB_PUBLIC_ORIGIN:-http://localhost:8080}"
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
# In an empty directory containing the standalone compose.yaml above:
docker compose up -d --wait

# Or from a cloned repository root, always target deploy/standalone/compose.yaml:
docker compose -f deploy/standalone/compose.yaml up -d --wait
```

> **Warning (Cloned Repo Root `docker-compose.yml`):** Do **not** run bare `docker compose up -d` in the cloned repository root. The root `docker-compose.yml` defines the 9-service, 5-network production stack (requiring `deploy/secrets/` and Caddy TLS). Always pass `-f deploy/standalone/compose.yaml` when running from the repository checkout.

> **Pinning a Stable Release Tag:** For production or deterministic upgrades, pin an immutable SemVer release tag `adamoutler/thumbs-up-kanban:<X.Y.Z>` (for example `KB_IMAGE=adamoutler/thumbs-up-kanban:0.1.0` or `vX.Y.Z` release tags) published alongside CycloneDX 1.5 SBOM and SHA-256 checksums on [GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases) and [Docker Hub Tags](https://hub.docker.com/r/adamoutler/thumbs-up-kanban/tags). Notice `KB_WEBAUTHN_RP_ID` is intentionally omitted so `effective_rp_id` auto-derives from `KB_PUBLIC_ORIGIN` without startup `ValueError` mismatches.

Prefer plain `docker run` from Docker Hub without Compose? Run:

```bash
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
  adamoutler/thumbs-up-kanban:latest
```

#### Option 2: Build and Run Directly from GitHub (`docker run`, Zero Clone Required)

Build the `standalone` image directly from GitHub without cloning locally. Pass the `.git` repository URL (`https://github.com/ThumbsUp-HQ/kanban.git#main`), because `docker build` requires a Git remote URL rather than a GitHub archive tarball URL:

```bash
docker build --target standalone -t thumbs-up-kanban:github https://github.com/ThumbsUp-HQ/kanban.git#main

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
  thumbs-up-kanban:github
```

#### Option 3: Build and Run from Local Source (`docker run` with Git Provenance)

From a local `git clone`, embed commit SHA, commit count, and UTC build timestamp into the `standalone` image:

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

### First-Boot Claim Flow (Zero Default Passwords)

👍kanban refuses to ship default `admin/admin` credentials and intentionally redacts the setup token (`[REDACTED:SETUP_TOKEN]`) from `docker logs` stdout.

1. **Wait for healthy startup** (embedded Unix-socket PostgreSQL 16 initializes automatically and Uvicorn drops to UID `65532` on port `8080`):
   ```bash
   docker logs -f thumbs-up-kanban
   ```
2. **Print the single-use 256-bit setup URL** (`kb_setup_*`, 60-minute TTL, mode `0600`) with newline-safe `printf`:
   ```bash
   printf 'http://localhost:8080/setup?token=%s\n' "$(docker exec thumbs-up-kanban cat /run/kanban/setup_token)"
   ```
   (If you set a custom `KB_PUBLIC_ORIGIN`, replace `http://localhost:8080` with that exact origin.)
3. **Open the full `/setup?token=<TOKEN>` URL in your browser** (never navigate to bare `/setup` without `?token=...`, which displays an invalid link screen; the page strips `?token=` from browser history immediately after loading):
   - **`http://localhost:8080`:** Both **Passkeys (WebAuthn)** and **Authenticator App (TOTP)** are supported.
   - **`http://127.0.0.1:8080` or `http://<LAN_IP>:8080`:** Select **Authenticator App (TOTP)** in Step 2. W3C WebAuthn forbids non-localhost plain HTTP origins and raw IP `rp.id` values (`127.0.0.1` or LAN IPs), and the wizard automatically selects TOTP on plain non-localhost HTTP. Set `KB_PUBLIC_ORIGIN=http://<LAN_IP>:8080` and leave `KB_WEBAUTHN_RP_ID` unset so `effective_rp_id` derives cleanly.
   - **HTTPS FQDN Reverse Proxy:** Set `KB_PUBLIC_ORIGIN=https://kanban.example.com` and `KB_TRUSTED_PROXIES=<PROXY_CIDR>` (empty `""` / disabled by default; for example `127.0.0.1/32` or your proxy CIDR). Both Passkeys and TOTP work cleanly.
4. **Complete all 3 wizard steps:**
   - Step 1: Create the initial `SERVER_ADMIN` account (14+ character password minimum) and first workspace/project.
   - Step 2: Enroll mandatory MFA (WebAuthn Passkey or Authenticator App / TOTP).
   - Step 3: Store your 10 one-time recovery codes before entering the workspace.

> **Deployment Accuracy Note:** `adamoutler/thumbs-up-kanban:latest` runs this repository's `Dockerfile` `standalone` stage on port `8080` with persistent state (`STOR-01..08` under `KB_DATA_DIR=/var/lib/kanban/data/*`: PostgreSQL `pgdata`, `0600` CSPRNG keyring, `attachments_data`, `git_mirrors_data`, `backups_data`, and `imports_data`, with zero `/tmp` production defaults) stored in `/var/lib/kanban/data`. Omitting `-v kanban_data:/var/lib/kanban/data` triggers an ephemeral storage warning in logs and the UI header. Repository Forgejo CI publishes `adamoutler/thumbs-up-kanban:latest` and SemVer tags `adamoutler/thumbs-up-kanban:<X.Y.Z>`. Standalone is the turnkey single-container runtime today; for hardened 5-network production topology and encrypted `KBBAK1` promotion (with `MASTER_KEK`/`KB_AUTH_PEPPER` carryover on DB restore), see the [Full Start Guide on the Wiki](https://github.com/ThumbsUp-HQ/kanban/wiki/System-Topology-and-Multi-Container-Architecture).

### Connect Your Agent via /llms.txt on Your Deployment

Every running `👍kanban` deployment serves machine-readable agent instructions at **`<your-deployment-origin>/llms.txt`** (for example `http://localhost:8080/llms.txt` or `https://kanban.example.com/llms.txt`), alongside `/llms-full.txt` and `/llms-skills/*.md`. Inside the web UI, you can also copy the canonical onboarding prompt and manage scoped keys under **Settings -> MCP Access** and **About -> Agent Instructions (`/llms.txt`)**.

Point your coding agent at your live deployment's `/llms.txt` so it discovers `/mcp/agent`, `/mcp/docs`, and `/mcp/admin`, runs the 3-axis onboarding interview (Execution Mode, Model/Quota Strategy, and QA Rigor), and configures `.agents/skills/` and `AGENTS.md` strictly in your local project folder:

```text
Read http://localhost:8080/llms.txt, learn 👍kanban's ticket workflow and MCP endpoints (/mcp/agent, /mcp/docs, /mcp/admin), interview me on Execution Mode (Single-Thread, Teamwork, or Swarm), Model/Quota Strategy (Quota-Sipping, Hybrid, or Unconstrained), and QA Rigor, and save my preferences strictly to the local project folder (.agents/skills/ and AGENTS.md) - do NOT modify global home/system directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents) unless I explicitly request global installation.
```

---

## Full Start Guide and Documentation

Read the complete installation, authentication, MCP integration, and production operations manual in the **[👍kanban Project Wiki](https://github.com/ThumbsUp-HQ/kanban/wiki)**.

| Guide | What It Covers |
| :--- | :--- |
| **[Wiki Home & Onboarding](https://github.com/ThumbsUp-HQ/kanban/wiki/Home)** | Full start guide, UI tour, keyboard shortcuts, and architectural entry points |
| **[System Topology & Multi-Container Architecture](https://github.com/ThumbsUp-HQ/kanban/wiki/System-Topology-and-Multi-Container-Architecture)** | 5-network production isolation (`edge_net`, `app_net`, `data_net`, `sandbox_net`, `egress_llm_net`), Caddy TLS 1.3, and `Valkey 8` |
| **[Three-Surface MCP Server](https://github.com/ThumbsUp-HQ/kanban/wiki/Three-Surface-MCP-Server-Architecture) & [Tools Reference](https://github.com/ThumbsUp-HQ/kanban/wiki/MCP-Tools-Reference)** | `/mcp/agent`, `/mcp/docs`, `/mcp/admin`, OAuth 2.1 + PKCE `S256`, compact detail-tier YAML (LOD), and explicit `CredentialBoundary` key scoping |
| **[Zero-Trust Security](https://github.com/ThumbsUp-HQ/kanban/wiki/Zero-Trust-Security-and-Access-Visibility) & [Multi-Card Auth Studio](https://github.com/ThumbsUp-HQ/kanban/wiki/Multi-Card-Authentication-Studio)** | PostgreSQL `FORCE RLS`, OIDC/OAuth2/LDAPS/Passkeys, multi-factor admin step-up gates (AAL2), and `🛡️` Access Inspector |
| **[Scripted Workflows & Transition Helpers](https://github.com/ThumbsUp-HQ/kanban/wiki/Scripted-Workflows-and-Transition-Helpers)** | Wasmtime validators, `nsjail` sandboxes, and `:ro` async agent transition gates |
| **[Production Promotion & Backup](https://github.com/ThumbsUp-HQ/kanban/wiki/Production-Promotion-and-Backup-Runbook) & [Migration Runbook](https://github.com/ThumbsUp-HQ/kanban/wiki/Migration-and-Cutover-Runbook)** | `kanban-ctl` AES-256-GCM `.kbbak` archives, standalone promotion, and importers |

---

## Features Comparison

Every Kanban board looks identical until you inspect who controls the auth cards, who pays the metered AI credit tax, and what happens when an autonomous agent opens 100 JSON tools.

**Legend:** `✅` Included in core | `🆓🔌` Free external add-on / separate server | `⚠️` Partial / capped / local-only / conditional | `💰` Paid per-seat tier | `💸` Extra product or metered usage credits | `❌` Not supported

| Capability | 👍kanban | Jira (Cloud) | Linear | Plane | GitHub Projects | Vibe Kanban |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **License & Self-Hosting** | ✅ Apache-2.0 (Self-hosted) | ❌ Proprietary SaaS (1) | ❌ Cloud-only SaaS | ⚠️ AGPLv3 CE / Commercial | ⚠️ Proprietary (2) | ✅ Apache-2.0 (Local-first) (3) |
| **1-Command Standalone + Prod Stack** | ✅ Standalone PG16 (5-net Compose preview) (4) | ❌ Cloud-only | ❌ Cloud-only | ⚠️ Multi-container only | ❌ SaaS / GHES VM | ⚠️ Local CLI (+ remote Compose) |
| **OIDC, LDAPS & Passkey Auth** | ✅ Core (Multi-Card Studio) | 💸 Paid (Atlassian Guard) | 💰 SAML SSO Enterprise (Passkeys core) | 💰 Paid Commercial tiers | 💰 Org SSO Enterprise (Passkeys core) | ❌ Single-user local |
| **Database Tenant Isolation (Row-Level Security)** | ✅ Postgres `FORCE RLS` + 🛡️ Pill | ❌ App-layer RBAC | ❌ App-layer only | ❌ App-layer RBAC | ❌ Org/Repo ACLs | ❌ Local SQLite |
| **Immutable Audit Ledger** | ✅ Core (SHA-256 hash-chained) | 💰 Paid (Guard adds org logs) | 💰 Enterprise only | 💰 Paid Commercial tiers | 💰 Enterprise only | ❌ None |
| **MCP Server Architecture** | ✅ 3 Intent Surfaces (25 tools) | 🆓🔌 Rovo MCP (5) | ✅ Remote SaaS MCP | 🆓🔌 External (`~30` tools) | 🆓🔌 External (52 default) (6) | ✅ Built-in (`--mcp`) |
| **Token-Efficient Detail Tiers & 2-Stage Delete** | ✅ Core (`>=78%` cut, blast-hash) | ❌ JSON / single-step | ❌ JSON / single-step | ❌ JSON / single-step | ❌ JSON / single-step | ❌ JSON / local |
| **AI Providers & Air-Gap Mode** | ✅ BYOK (OpenAI/Gemini) + Ollama | 💰 Paid tiers + 💸 Rovo credits (5) | 💰 Business+ AI ($16+/seat) | 💰 Air-gap Enterprise only | ⚠️ Copilot Free cap / Paid ($10-$39+) | ✅ Local agent CLIs |
| **Async Read-Only Repo Transition Gates** | ✅ Core (`⏳🤖` hold + snap-back) | ❌ Paid automation rules | ❌ Webhooks / Business agents | ❌ Paid workflows / webhooks | 💸 Actions / Rulesets | ⚠️ RW git worktree runner |
| **Inline Editor AI Autocomplete** | ✅ Core (`<20ms` ctx + BYOK/local LLM) (8) | 💸 Rovo prompt/chat assist | 💰 Triage/drafting AI (no FIM) | 💰 Plane AI prompt/chat assist | 💸 Paid Copilot IDE/Issues | ❌ None (IDE/CLI agents) |
| **Canonical Markdown & Paste-Jacking Guard** | ✅ Core (100% MD + hidden-DOM pruner) | ❌ ADF JSON | ⚠️ Markdown (no pruner) | ❌ HTML/JSON | ⚠️ Markdown (no pruner) | ⚠️ Local Markdown |
| **Views & Knowledge Lifecycle** | ✅ 5 Views + 2D Swimlanes + Stickies->Docs | ⚠️ Split Confluence/Whiteboards (<=10 free) | ⚠️ List/Board/Roadmap + Docs (250 free cap) | ⚠️ 5 Views + Pages (CE, adv. paid) (7) | ⚠️ 3 Views (no Calendar/Hard WIP) | ⚠️ Board via self-hosted remote (3) |
| **Admin Sandboxed Scripts & Link Auditor** | ✅ Core (Wasm/nsjail + 6-class auditor) | 💸 Paid Marketplace apps | ❌ None | ❌ None | ❌ None | ❌ None |

> **Notes:** (1) Jira Data Center ended new sales on March 30, 2026 and reaches End of Life on March 28, 2029. (2) Self-hosted GitHub Enterprise Server requires Enterprise licensing ($21/user/mo). (3) Following Bloop's April 10, 2026 shutdown notice and May 2026 hosted cloud wind-down, Vibe Kanban (`v0.1.44`/`v0.1.47`) removed local Kanban boards from standalone `npx vibe-kanban` unless linked via `VK_SHARED_API_BASE` to a self-hosted `crates/remote` stack. (4) Standalone PG16 is the turnkey runtime today; `docker-compose.yml` defines the 5-network topology while its `mcp-server`/`agent-runtime` placeholder services and `script-sandbox` worker remain preview stubs. (5) Atlassian Rovo is bundled into paid Cloud tiers (excluded on Free) with pooled monthly Rovo credits and `$0.01/credit` overage billing on enriched Teamwork Graph/MCP calls. (6) `github-mcp-server` exposes 52 tools (~30.3k tokens) by default across 5 core toolsets, with `projects` disabled unless manually enabled. (7) Plane CE includes all 5 core views (`List`, `Board`, `Calendar`, `Gantt`, `Spreadsheet`) and basic Pages, while Published Views, custom Work Item Types, and advanced Wiki capabilities are gated behind commercial tiers. (8) Inline Editor AI Autocomplete performs `<20ms` server-side permission-filtered context retrieval (`app_rls_reader`) followed by provider-dependent streaming generation (`1,500ms` cloud / `3,000ms` local Ollama default timeouts); Atlassian Rovo, Plane AI, Linear AI, and GitHub Copilot provide prompt/chat or IDE-based AI generation rather than built-in BYOK web editor ghost-text completion.
>
> Looking for the full 50-feature matrix (including OpenAI Symphony, Businessmap, Codebeamer, methodology notes, and intentional non-goals)? Read [`docs/FEATURE_COMPARISON.md`](./docs/FEATURE_COMPARISON.md) or the [Wiki Feature Comparison Matrix](https://github.com/ThumbsUp-HQ/kanban/wiki/Feature-Comparison).

---

## Why Teams Switch to 👍kanban

### Priority #0: Zero-Trust Security and Transparent Access
- **PostgreSQL 16 `FORCE ROW LEVEL SECURITY`:** All tenant tables enforce `FORCE RLS` under `kanban_app` (`NOBYPASSRLS`). Zero-context queries fail closed returning `0` rows, and unreadable resources return byte-identical RFC 7807 `404` responses behind a 25ms timing floor.
- **Ubiquitous `🛡️` Effective Access Inspector:** Every Project, Issue, Sticky, Doc, Page, and View surfaces who can access it (`Users`, synced `Groups`, active `Agents`, `Inherited Scope`, and explicit `DENY` overrides) with an inline agent kill switch.
- **Multi-Card Auth Studio + Hardware MFA Step-Up (AAL2) Admin Enforcement:** Enable and order simultaneous `OIDC` (PKCE `S256`), `OAuth2` (with manual claim mapping for non-OIDC providers), `LDAPS/StartTLS`, `WebAuthn` Passkeys (`rp.name = "👍kanban"`), `TOTP`, and `Local Admin` (`Argon2id` + HMAC pepper) cards with `LOCKOUT_PREVENTED` safeguards and mandatory `require_admin_aal2` step-up verification on `/api/v1/admin/*`.
- **Hostile Input and Media Sanitization:** Rejects UTF-16 lone surrogates (`INVALID_UTF8_SURROGATE`), strips hidden-DOM paste-jacking elements (`display:none`, `opacity:0`, zero-width/BiDi/Plane-14 characters), sanitizes HTML/SVG with `nh3` + `DOMPurify`, renders Mermaid inside a Web Worker, proxies external images via Dual-Auth SSRF-guarded `/api/v1/media-proxy` (signed `sig`/`exp` or authenticated session, `<= 3` DNS-pinned redirects, `KANBAN_MEDIA_PROXY_ALLOWED_HOSTS`, `<MediaViewport>` fallback), and enforces `default-src 'none'; script-src 'self'; require-trusted-types-for 'script'`.
- **Tamper-Evident SHA-256 Activity Ledger:** `activity_records` and `activity_chain_heads` record edits, ACL changes, creator overrides, workflow verdicts, and link purges in an append-only hash chain.

| Multi-Card Authentication Studio | `🛡️` Effective Access Inspector |
| :---: | :---: |
| ![Multi-Card Sign-in with WebAuthn Passkeys, OIDC, and Local Admin](kanban/web/public/docs-images/02-multi-card-login.png) | ![Effective Access Inspector showing Users, Groups, Agents, and explicit DENY overrides](kanban/web/public/docs-images/17-access-visibility-inspector.png) |

---

### Priority #1: Agent-First Architecture and 25-Tool Isolated MCP
- **25 Intent-Driven Tools Across 3 Isolated Surfaces:** Streamable HTTP JSON-RPC 2.0 (`MCP-Protocol-Version: 2025-06-18`) separates blast radius cleanly:
  - `/mcp/agent` (**10 tools**): `search_tickets`, `read_ticket`, `create_ticket`, `update_ticket`, `begin_work`, `transition_ticket`, `complete_work`, `add_comment`, `link_objects`, `update_workpad` (schema budget `<= 2,450` tokens).
  - `/mcp/docs` (**3 consolidated tools**): `search`, `create`, `update` with surgical diff-patching and `if_match` ETag concurrency protection (schema budget `<= 1,350` tokens).
  - `/mcp/admin` (**12 tools**): governance, auth cards, workflow hooks, custom fields, link auditor, and 2-stage `destructive_lifecycle` (`request_delete` -> `execute_delete` with 5-minute token, confirmation phrase, and SHA-256 blast hash).
- **Compact Response Detail Tiers (LOD) & Explicit Key-Scoping:** `InlineSafeDumper` strips nulls and empty containers while `lod=summary|standard|full` lets agents request only the fields they need (`93.91%` reduction in `mcp/bench/token_benchmark.py` vs raw REST JSON). Explicit `CredentialBoundary` key-scoping (`project`, `workspace`, `global`) combined with PostgreSQL `FORCE RLS` strictly enforces tenant and project boundaries at the database row level without stateful taint overhead.
  ```yaml
  key: KAN-1
  issue_key: KAN-1
  sequence_number: 1
  summary: Realistic REST Issue 1 - Database indexing and cache performance tuning
  state: Todo
  priority: high
  assignees: ['@engineer1']
  ```
- **BYOK Providers, Air-Gap Guard, and Read-Only CLI Runners:** Native adapters support **OpenAI** (ZDR `store=False`), **Gemini** (Vertex / paid AI Studio), and local **Ollama** (CIDR-pinned SSRF protection + fail-closed `AirGapGuard`), alongside direct stdin-pipe CLI runners (zero-shell `execve`: `agy -p`, `codex exec -s read-only -`, `gemini-cli`, `claude-code`) and outbound TLS 1.3 mTLS `kanban-agent-runner` workers.
- **Inline Editor AI Autocomplete (Sparkle `✨`) & Hybrid Search:** ProseMirror caret completion pairs an `18ms` `READ ONLY` `app_rls_reader` context query with outbound secret scrubbing, a 6-row right-click accept matrix, and provider-aware generation budgets (`1,500ms` cloud default, `3,000ms` local Ollama default with `think: false` and `num_ctx: 4096`). Search (`kanban/services/search.py`) combines lexical (`tsvector` + `pg_trgm`) and hybrid (`bge-small-en-v1.5` 384-d ONNX + `pgvector` RRF + 2-hop synaptic spreading) retrieval; supply `model_int8.onnx` and `tokenizer.json` at runtime via `KANBAN_EMBED_MODEL_DIR` (weights are not bundled in the repository or container image), or fall back automatically to `FixtureEmbedder` / lexical search.
- **Provisional Async Agent Transition Gates:** Transitions stay non-blocking (`⏳🤖` -> `✅🤖` / `🛑🤖`), running Wasmtime validators (`Tier A`) or read-only agent forensic checks (`Tier B`) with automatic snap-back and rework comments on veto.

| Personal MCP Keys & OAuth Apps | Wasm & `:ro` CLI Workflow Gates | Approved `✅🤖` Transition Audit |
| :---: | :---: | :---: |
| ![Personal MCP Keys and Connected OAuth Apps studio](kanban/web/public/docs-images/13-mcp-access-studio.png) | ![Scripted Workflows & Transition Helpers showing Wasm validators and codex :ro CLI agent gate](kanban/web/public/docs-images/15-workflow-transition-studio.png) | ![Workflow Transition Gate Approved audit entry via local Ollama agent](kanban/web/public/docs-images/66-qa-gate-positive-approved-done.png) |

---

### Priority #2: Breathable Workspace, Stickies, and Unified Object Graph
- **5 Native Views + 2D Swimlanes:** Switch smoothly across `Board` (sub-16ms drag-and-drop with Base-62 fractional ranks, card flip/reverse-flip peek, and `44x44px` touch reorder pills), `List`, `Table` (inline editing), `Calendar`, and `Timeline` (with `BLOCKS` dependency arrows), paired with 2D `Group By x Sub-Group By` swimlanes, soft/hard WIP limits, custom workflow state emojis (e.g. `💡 Crazy_Ideas`), 10-tab Project Settings, custom workspace/project icons (`General` `👍` default), in-place combobox switchers, and `Cmd/Ctrl+K`, `Shift+W`, `Shift+P`, `?` navigation hotkeys.
- **17-Feature Split Drawer & Zero-Remount Fullscreen:** Inspect and edit tickets inside a `960px` peek drawer (`640px` prose + `320px` properties rail) that expands to fullscreen without remounting editor state, featuring 21-emoji `<EmojiHint>` hover elaboration, hybrid assignees + free-text `🏷️` tags, audited creator overrides (`🔄`), and blast-radius soft delete.
- **Hierarchical `ltree` Docs & Smart Sticky Promotion:** Draft fast notes on 6-color Project Stickies; when complexity grows, click `Promote to Doc` (`💡📄`) to synthesize structured Markdown and copy `resource_acl_entries` verbatim into `ltree` Docs with `PageVersion` history.
- **Unified Cross-Entity Object Graph (Universal Object Graph) & 6-Class Link Auditor:** All 9 entity kinds (`ObjectKind`) and 13 typed cross-entity links (`object_links`, `ON DELETE RESTRICT`) are continuously audited for missing targets, cross-workspace leakage, disallowed kind pairs, self-links, and unauthorized targets.

| Fullscreen Issue View & Custom Fields | AI Sticky-to-Doc Smart Promotion | `ltree` Docs & Rendered Mermaid |
| :---: | :---: | :---: |
| ![Fullscreen work item view with Activity tabs, safe Markdown composer, and admin-defined Custom Fields rail](kanban/web/public/docs-images/39-fullscreen-issue-view.png) | ![AI Sticky-to-Doc smart promotion preview modal with ACL provenance summary](kanban/web/public/docs-images/40-ai-sticky-doc-promotion-modal.png) | ![Hierarchical ltree Docs view with rendered Mermaid architecture diagram and Outline/History rail](kanban/web/public/docs-images/11-docs-hierarchy-view.png) |

---

## System Architecture

👍kanban is organized as a `uv` Python 3.12+ monorepo with `import-linter`-enforced unidirectional boundaries (`agent -> mcp -> kanban -> database`; `mcp` cannot import `database` directly) paired with a React 19 + TypeScript + Vite SPA (`kanban/web/`).

```mermaid
flowchart LR
    Humans["Humans (React 19 SPA)"] -->|"HTTPS / WS / SSE"| WebAPI["kanban/ (FastAPI, Auth, Views, Sandboxes)"]
    Agents["MCP Clients & CLI Runners"] -->|"Streamable HTTP 2025-06-18"| MCP["mcp/ (/mcp/agent, /mcp/docs, /mcp/admin)"]
    MCP -->|"Service & OBO Context"| WebAPI
    AgentRT["agent/ (OpenAI, Gemini, Ollama, cli_pipe, Sparkle)"] -->|"25 Intent YAML Tools"| MCP
    WebAPI -->|"Bound RLS Session (kanban_app)"| DB["database/ (PG16 + pgvector, FORCE RLS, UOG)"]
    WebAPI -->|"Tier A / Tier B"| Sandbox["Wasmtime & nsjail (:ro Repo Mounts)"]
```

| Package | Responsibility | Key Invariants |
| :--- | :--- | :--- |
| **`database/`** | 101 SQLAlchemy 2.0 models, 129 Alembic single-head migrations / SQL up files, typed cross-entity object graph (UOG), SHA-256 `activity_records` | `FORCE ROW LEVEL SECURITY` (`NOBYPASSRLS`), zero-context fail closed, canonical UTF-8 Markdown only |
| **`kanban/`** | FastAPI app (`329` paths, `436` operations, `461` schemas), Multi-Card Auth, Sanitization, Wasmtime/`nsjail`, React 19 SPA (`kanban/web/`) | `require_admin_aal2` step-up on `/api/v1/admin/*`, 25ms timing-floor `404`s, strict CSP + Trusted Types |
| **`mcp/`** | 3 isolated Streamable HTTP surfaces (`10` agent + `3` docs + `12` admin = `25` tools), OAuth 2.1 + PKCE `S256` | `InlineSafeDumper` detail-tier (LOD) YAML, 2-stage delete blast hash, explicit `CredentialBoundary` key scoping, forbidden from importing `database/` |
| **`agent/`** | LLM `ProviderRouter` (`openai`, `gemini`, `ollama`, `fixture`), Inline Editor AI Autocomplete (Sparkle `1.5s` cloud / `3s` Ollama), stdin-pipe CLI & mTLS `remote_runner` | `AirGapGuard` fail-closed egress, direct stdin-pipe `execve`, `kanban-agent validate-*` offline test workbench |

---

## How We Engineer and Certify Every Commit

Primary source control and continuous integration run on our self-hosted **[Forgejo Git server](https://git.adamoutler.com/ThumbsUp-HQ/kanban)** using dedicated bare-metal and ephemeral PR sandbox runners (`KAN-627`). The public GitHub repository (`github.com/ThumbsUp-HQ/kanban`) is an automatically synchronized code and release mirror where **GitHub Actions is intentionally disabled** (`.github/workflows/` is enforced empty) to eliminate third-party hosted-runner and fork-workflow attack surfaces (`pull_request_target` and secret exfiltration risks). Read the full specification in [`docs/ENGINEERING_AND_RELEASE_PROCESS.md`](./docs/ENGINEERING_AND_RELEASE_PROCESS.md).

```mermaid
flowchart LR
    S1["1. Scoped Ticket & Specialist Design"] --> S2["2. Primary Forgejo Git (git.adamoutler.com)"]
    S2 --> S3["3. 12-Job CI & Dash Telemetry (>=95% FORCE RLS Cov, STRIDE, Perf)"]
    S3 --> S4["4. SonarQube Cloud & Zero-Secrets Image Cert"]
    S4 --> S5["5. Dual-Gate Reality Checker QA"]
    S5 --> S6["6. Tagged GitHub Release & Docker Hub Promotion"]
```

### System of Record & Public Proof

| Lifecycle Stage | Enforced Gate & Invariant | Public Proof & Reference |
| :--- | :--- | :--- |
| **Primary Git & Workflow Runs** | Self-hosted Forgejo primary origin; GitHub Actions disabled (`KAN-627`), 40-hex SHA-pinned actions, `<=20m` bounded jobs | [Forgejo Repo](https://git.adamoutler.com/ThumbsUp-HQ/kanban) \| [Forgejo Actions](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions) |
| **Live CI/CD Log Telemetry** | 12 concurrent verification jobs (`lint-type`, `license-gate`, web, 4 `FORCE RLS` Python shards, `coverage-gate >=95%`, `stride-security-gate`, `perf-budgets`, `docker-build`) streamed with `if: always()` to Dash | [Dash CI Telemetry](https://dash.hackedyour.info) \| [`ci.yml`](./.forgejo/workflows/ci.yml) |
| **Independent Static & Coverage Certification** | Unified Python Cobertura (`>=95%` combined gate) + Web LCOV coverage, security/reliability/maintainability ratings, zero new vulnerabilities | [SonarQube Cloud (`ThumbsUp-HQ_kanban`)](https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban) |
| **Dual-Gate `Reality Checker` Forensic QA** | Independent clean-room `Reality Checker` (`Gate B`) + calibrated `GATELAB` harness (`Gate A`) verifying `docs/qa/<TICKET>/` proof packets | [GATELAB Evaluation](./docs/GATELAB_EVALUATION.md) \| [Engineering & Release Process](./docs/ENGINEERING_AND_RELEASE_PROCESS.md) |
| **Stable Releases & Container Registry** | Tag-driven (`v*`) Cosign `@sha256` signatures (`cosign.pub`), CycloneDX 1.5 SBOM, OpenAPI JSON, Compose bundle, `SHA256SUMS.txt`, and multi-target Docker images | [GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases) \| [Docker Hub (`adamoutler/thumbs-up-kanban`)](https://hub.docker.com/r/adamoutler/thumbs-up-kanban) |

### Verify Release and Container Integrity

Verify downloaded release bundles against `SHA256SUMS.txt` (and optionally `SHA256SUMS.txt.sigstore.json` via [`cosign.pub`](./cosign.pub)), then cross-check a running container's live build hashes and CycloneDX 1.5 SBOM:

```bash
# 1. Download a SemVer release checksum manifest and CycloneDX 1.5 SBOM from GitHub Releases
export VERSION="v0.1.0"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/SHA256SUMS.txt"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/thumbs-up-kanban-${VERSION}-sbom.cdx.json"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/thumbs-up-kanban-${VERSION}-openapi.json"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/thumbs-up-kanban-${VERSION}-compose-bundle.tar.gz"

# 2. Verify cryptographic SHA-256 integrity of all downloaded release artifacts
sha256sum -c SHA256SUMS.txt

# 3. Query a running container (authenticated) to verify live build provenance and CycloneDX 1.5 SBOM
curl -fsS -H "Authorization: Bearer ${KANBAN_TOKEN}" http://localhost:8080/api/v1/system/about \
  | jq '{version, git_commit, openapi_bundle_hash, frontend_bundle_hash}'
curl -fsS -H "Authorization: Bearer ${KANBAN_TOKEN}" http://localhost:8080/api/v1/system/sbom \
  | jq '{bomFormat, specVersion, components_count: (.components | length)}'
```

<details>
<summary><strong>12-Job Forgejo CI Shard Breakdown (Click to Expand)</strong></summary>

1. `lint-type`: `ruff check .`, `ruff format --check .`, strict `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, and static Alembic single-head migration checks.
2. `license-gate`: `scripts.license_gate` verifying Apache-2.0 allowlist parity across Python and `pnpm` dependencies (zero GPL/AGPL/SSPL).
3. `web-check-build`: `pnpm --dir kanban/web` `typecheck`, `lint`, `check:api` OpenAPI schema parity, and Vite + SRI production bundle build.
4. `web-unit`: Vitest suite with LCOV coverage (`kanban/web/coverage/lcov.info`) exported to shared CI coverage aggregation.
5. `py-unit-fast`: Non-DB Python unit, MCP, CI, docs, sandbox, and utility test shard (`KB_TEST_SKIP_PG_CHECK=1`).
6. `py-db-tests`: `database/tests` against isolated `tmpfs` PostgreSQL 16 verifying `FORCE ROW LEVEL SECURITY` (`kanban_app` `NOBYPASSRLS`).
7. `py-kanban-api`: `kanban/tests/api`, `kanban/tests/mcp`, and DB-backed `mcp/tests` under bound `FORCE RLS` session context.
8. `py-kanban-core`: Core `kanban/tests`, `agent/tests`, and workflow engine suites against `tmpfs` PostgreSQL 16.
9. `coverage-gate`: Combines all 4 Python `.coverage.*` shards + web `lcov.info`, enforces `--fail-under=95`, and publishes Cobertura/LCOV reports to SonarQube Cloud on `main` and `v*` tags.
10. `stride-security-gate`: `tests/security` STRIDE suite and Alembic upgrade/downgrade/upgrade migration lifecycle verification.
11. `perf-budgets`: `tests/perf` SLA latency suite (`<20ms` RLS context retrieval) and `scripts/perf_budget_gate.py --evaluate-only`.
12. `docker-build`: Builds `runtime-slim` and `standalone` images, validates `SEC-INFRA-006` (zero `deploy/secrets` inside images), and executes the Trivy + OpenVEX `CRITICAL,HIGH` vulnerability gate (`docker-push` then promotes `main` images and Cosign `@sha256` signatures).

</details>

---

## Local Development and CLI Validation

Run the full quality, license, and clean-database test suite locally (PostgreSQL tests use `tmpfs` template cloning + sub-millisecond `SAVEPOINT` rollback):

```bash
# 1. Install locked Python workspace dependencies
uv sync --locked

# 2. Run lint, formatting, strict mypy, import-linter, zero-dash, and migration checks
make check

# 3. Verify Apache-2.0 dependency allowlist (blocks GPL/AGPL/SSPL)
make license

# 4. Boot tmpfs test database and run Python suite (>=95% coverage gate; skips container smoke tests requiring make image-standalone)
make testdb-up
uv run pytest -m "not container" --cov=database --cov=kanban --cov=mcp --cov=agent --cov-fail-under=95

# 5. Run React/TypeScript frontend unit tests
pnpm --dir kanban/web test:unit
```

### Offline Agent CLI Validation Workbench

Validate inline AI autocomplete (Sparkle), transition gates, sticky-to-doc promotion, and QA proof packets deterministically without external API calls using `FixtureLLMProvider`:

```bash
uv run kanban-agent validate-sparkle --provider fixture --cassette <cassette.yaml> --input-markdown <cursor_snippet.md> --project <KEY> --as-user <@handle>
uv run kanban-agent validate-transition --provider fixture --cassette <cassette.yaml> --agent-config <agent.yaml> --ticket-file <ticket.yaml> --from-state "In Review" --to-state "Done"
uv run kanban-agent validate-sticky-promo --provider fixture --cassette <cassette.yaml> --sticky-file <sticky.md>
uv run kanban-agent validate-qa-packet --provider fixture --cassette <cassette.yaml> --ticket-file <ticket.yaml> --proof-dir <docs/qa/TICKET>
uv run kanban-agent benchmark-gatelab --provider fixture --repo-source synthetic --trials 2 --verify-tool-delivery
```

For the 15-scenario transition-gate calibration suite, Dual-Gate A/B comparison protocol, and statistical scoring reference, see [`docs/GATELAB_EVALUATION.md`](./docs/GATELAB_EVALUATION.md).

---

## Honest Scope and Intentional Non-Goals

👍kanban stays focused on engineering delivery, agent orchestration, and canonical Markdown knowledge. It intentionally avoids becoming an arbitrary large binary DAM, a freeform infinite whiteboard, an ERP/billing suite, a DO-178C/ISO 26262 regulatory ALM platform, an omnichannel customer helpdesk, or an unreviewed host plugin runtime. See [`docs/FEATURE_COMPARISON.md`](./docs/FEATURE_COMPARISON.md) for the full routing guide and methodology notes.

---

## Security, Contributing, and License

- **Docker Hub & Container Tags:** Pull prebuilt multi-target images from [Docker Hub (`adamoutler/thumbs-up-kanban`)](https://hub.docker.com/r/adamoutler/thumbs-up-kanban) (`latest`, `<X.Y.Z>`, `runtime-slim`, `agent-runner`, `sandbox`).
- **GitHub Releases & SBOM Artifacts:** Download tagged releases, CycloneDX 1.5 SBOMs, and SHA-256 checksum manifests from [GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases).
- **CI/CD Status & Telemetry:** Inspect live pipelines on [Primary Forgejo Actions](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions), verified build logs on [Dash CI](https://dash.hackedyour.info), and code quality metrics on [SonarQube Cloud](https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban).
- **Security Disclosure:** Please report suspected vulnerabilities privately to **`security@hackedyour.info`** (do not open public GitHub issues for security bugs). Read [`docs/SECURITY.md`](./docs/SECURITY.md) for our STRIDE threat model, network boundaries, and 24-hour triage SLA.
- **Contributing:** Pull requests are welcome. Before opening a PR, verify `make check`, `make license`, and `uv run python -m scripts.check_no_dashes --all` pass cleanly (all public docs use plain ASCII hyphens instead of Unicode em-dashes or en-dashes).
- **License:** Licensed under the **[Apache License 2.0](./LICENSE)** (see [`NOTICE`](./NOTICE)). Zero `GPL`, `AGPL`, `LGPL`, or `SSPL` runtime dependencies (`Valkey 8` BSD-3 replaces Redis).
