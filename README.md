# 👍kanban

**Open-source project boards, nested docs, and AI agent workflows without SaaS paywalls.**
Run an Apache-2.0 engineering workspace with Google/OIDC SSO, Passkeys, database-enforced privacy, and low-token coding agent tools locally in one Docker command.

[![Release](https://img.shields.io/github/v/release/ThumbsUp-HQ/kanban?include_prereleases&sort=semver&style=flat-square&label=Release&labelColor=111827&color=2563eb)](https://github.com/ThumbsUp-HQ/kanban/releases)
[![Docker Hub](https://img.shields.io/docker/pulls/adamoutler/thumbs-up-kanban?style=flat-square&label=Docker%20Hub&labelColor=111827&color=0ea5e9)](https://hub.docker.com/r/adamoutler/thumbs-up-kanban)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-2563eb?style=flat-square&labelColor=111827)](./LICENSE)
[![Primary Forgejo CI](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions/workflows/ci.yml/badge.svg?branch=main)](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions)
[![Combined Coverage (>=95% Gate)](https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=coverage)](https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=coverage)

> **Privacy & Data Collection:** We request your permission to collect the following data: nothing. `👍kanban` sends zero remote analytics, usage telemetry, or phone-home requests, enforced in the browser by a strict Content Security Policy (`connect-src 'self' wss://<authority>` when `KB_PUBLIC_ORIGIN` is configured, `'self'` baseline fallback) that blocks third-party HTTP/HTTPS fetch and beacon telemetry (with `KB_AIR_GAP_MODE=true` failing closed on server-side external egress).

[Getting Started](#getting-started) | [Quick Start (60s)](#quick-start-in-60-seconds) | [Why Teams Switch](#why-teams-switch-to-kanban) | [Import Jira/Linear/GitHub](#1-click-switching-from-jira-linear-github-issues-and-plane) | [Compare Trackers](#compare-kanban-against-other-trackers) | [Documentation Map](#documentation-map) | [Docker Hub](https://hub.docker.com/r/adamoutler/thumbs-up-kanban) | [GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases) | [CI/CD Status](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions) | [Architecture](#system-architecture) | [Engineering & CI/CD](#how-we-engineer-and-certify-every-commit) | [Local Dev & CLI](#local-development-and-cli-validation)

![👍kanban Board view showing Backlog, Todo, In Progress, and In Review columns with priority pills, assignee badges, and 5 project views](kanban/web/public/docs-images/06-board-view.png)
*Platform Core Kanban board with one-click switching across `Issues`, `Board`, `Table`, `Calendar`, and `Timeline`, column WIP counters, `States: Actionable (4)` filtering, and `Ctrl+K` global search.*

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

### Quick Start in 60 Seconds

Prefer to boot Docker yourself? Pick Docker Compose (recommended) or `docker run` below. All three tracks bind strictly to `127.0.0.1:8080` with persistent PostgreSQL 16 + `pgvector` storage in `kanban_data:/var/lib/kanban/data`.

#### Option 1: Docker Compose from Docker Hub (Recommended)

Save this `compose.yaml` into an **empty directory** and run `docker compose up -d --wait`:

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
      # Set true when exposed behind an HTTPS reverse proxy or non-loopback origin.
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

# From a cloned repository root, always pass -f deploy/standalone/compose.yaml:
docker compose -f deploy/standalone/compose.yaml up -d --wait
```

> **Cloned Repo Warning:** Never run bare `docker compose up -d` in the cloned repository root. The root `docker-compose.yml` defines the 9-service multi-container stack. Always replace `<RELEASE_DIGEST>` with the verified `@sha256:...` digest from the release manifest (avoid mutable tags like `adamoutler/thumbs-up-kanban:latest` in production), set `KB_BLOCK_CLEARTEXT_HTTP=true` when serving behind an HTTPS reverse proxy, and leave `KB_WEBAUTHN_RP_ID` unset so WebAuthn auto-derives cleanly from `KB_PUBLIC_ORIGIN`.

Prefer plain `docker run` with a digest-pinned image?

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

#### Option 2: Build and Run Directly from GitHub (Pinned Tag Ref, Zero Clone Required)

```bash
docker build --target standalone -t thumbs-up-kanban:v0.1.0 https://github.com/ThumbsUp-HQ/kanban.git#v0.1.0
docker run -d \
  --name thumbs-up-kanban --restart unless-stopped --stop-timeout 15 \
  --security-opt no-new-privileges:true --pids-limit 256 --memory 1g \
  -p 127.0.0.1:8080:8080 -e KB_PUBLIC_ORIGIN=http://localhost:8080 \
  -e KB_BLOCK_CLEARTEXT_HTTP=false \
  -v kanban_data:/var/lib/kanban/data --tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m \
  thumbs-up-kanban:v0.1.0
```

#### Option 3: Build and Run from Local Source (with Git Provenance)

```bash
docker build --target standalone \
  --build-arg KB_GIT_COMMIT="$(git rev-parse --short=12 HEAD)" \
  --build-arg KB_GIT_COMMIT_COUNT="$(git rev-list --count HEAD)" \
  --build-arg KB_BUILD_TIMESTAMP="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  -t thumbs-up-kanban:local .
docker run -d \
  --name thumbs-up-kanban --restart unless-stopped --stop-timeout 15 \
  -p 127.0.0.1:8080:8080 -e KB_PUBLIC_ORIGIN=http://localhost:8080 \
  -v kanban_data:/var/lib/kanban/data --tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m \
  thumbs-up-kanban:local
```

### First-Boot Claim Flow (Zero Default Passwords)

👍kanban ships zero default `admin/admin` passwords and redacts setup tokens (`[REDACTED:SETUP_TOKEN]`) from `docker logs`.

1. **Print your single-use setup link** once healthy:
   ```bash
   printf 'http://localhost:8080/setup?token=%s\n' "$(docker exec thumbs-up-kanban cat /run/kanban/setup_token)"
   ```
2. **Open the full `/setup?token=<TOKEN>` link in your browser** (never navigate to bare `/setup` without `?token=...`):
   - **On `http://localhost:8080` or HTTPS (`https://kanban.example.com`):** Both **Passkey (WebAuthn)** and **Authenticator App (TOTP)** work. For HTTPS proxies, set `KB_PUBLIC_ORIGIN=https://kanban.example.com` and `KB_TRUSTED_PROXIES=<PROXY_CIDR>` (disabled by default).
   - **On `http://127.0.0.1:8080` or a LAN IP:** Select **Authenticator App (TOTP)** in Step 2 (browsers restrict WebAuthn Passkeys on raw IP origins).
3. **Complete the 3-step wizard:** Create your admin account (14+ char password) and initial project, enroll 2FA, and save your 10 one-time recovery codes. Read the full walkthrough in [Getting Started with 👍kanban](https://github.com/ThumbsUp-HQ/kanban/wiki/Getting-Started).

### Connect Your Agent via /llms.txt on Your Deployment

Every running 👍kanban deployment serves live machine-readable instructions at **`<your-origin>/llms.txt`** (plus `/llms-full.txt` and `/llms-skills/*.md`), or copy the onboarding prompt and mint keys inside **Settings -> MCP Access** and **About -> Agent Instructions (`/llms.txt`)**:

```text
Read http://localhost:8080/llms.txt, learn 👍kanban's ticket workflow and MCP endpoints (/mcp/agent, /mcp/docs, /mcp/admin), interview me on Execution Mode (Single-Thread, Teamwork, or Swarm), Model/Quota Strategy (Quota-Sipping, Hybrid, or Unconstrained), and QA Rigor, and save my preferences strictly to the local project folder (.agents/skills/ and AGENTS.md) - do NOT modify global home/system directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents) unless I explicitly request global installation.
```

### Point Your Agent at This Page

Prefer to have your coding agent deploy Docker for you directly from this README?

```text
Read https://github.com/ThumbsUp-HQ/kanban and help me deploy 👍kanban locally with Docker (Option 1 standalone Compose with a digest-pinned release image, Option 2 pinned-tag GitHub docker build + run, Option 3 local source build, or the 5-network multi-container Compose stack). Verify persistent storage under /var/lib/kanban/data and wait for healthy startup. Do NOT read /run/kanban/setup_token or handle the first-boot setup URL; prompt me to retrieve the setup link in my own terminal, then walk me through connecting my coding agent via /llms.txt.
```

---

## Why Teams Switch to 👍kanban

### 1. Fast Boards, 5 Views, and Stickies-to-Docs
Switch the same backlog across **Board**, **List**, **Table** (inline editing), **Calendar**, and **Timeline** (`BLOCKS` arrows). Slice busy sprints into 2D swimlanes, expand any ticket to fullscreen without losing your place, add calculated custom fields, jot rough notes on color-coded **Stickies**, and promote mature notes into nested **Docs** with live Mermaid diagrams and permissions copied automatically.

| 2D Priority Swimlanes & Filters | Fullscreen Ticket & Custom Fields | 1-Click Sticky-to-Doc Promotion |
| :---: | :---: | :---: |
| ![2D swimlane board grouped by State and Priority with Urgent and High filters](kanban/web/public/docs-images/29-filter-and-2d-swimlanes.png) | ![Fullscreen work item view with Activity tabs, comment composer, and Custom Fields rail](kanban/web/public/docs-images/39-fullscreen-issue-view.png) | ![Promote Sticky to Document modal preserving explicit ACL grants with Markdown and Mermaid preview](kanban/web/public/docs-images/40-ai-sticky-doc-promotion-modal.png) |

### 2. Coding Agents Without Token Bloat or Per-Seat AI Fees
Typical MCP wrappers dump 50 to 120+ raw REST endpoints (30,000+ schema tokens) into your coding agent. 👍kanban splits **24 intent-driven tools** across **3 isolated surfaces** (`/mcp/agent`, `/mcp/docs`, `/mcp/admin`), returning compact YAML (`>=78%` fewer tokens than raw JSON) with `summary`, `standard`, and `full` detail tiers. Bring your own OpenAI or Gemini key or run 100% offline with Ollama, and attach background read-only Git QA gates that check unfinished tickets and bounce incomplete work back to `In Progress` before `Done`.

| 1-Click MCP Snippets for Every Agent | Automated Read-Only "Done" QA Gate |
| :---: | :---: |
| ![MCP Access Key & Config Snippet modal showing Claude Code, Cursor, Gemini CLI, Antigravity, OpenAI Codex, and OAuth 2.1 tabs](kanban/web/public/docs-images/58-mcp-client-snippets-mint.png) | ![Workflow Transition Gate Approved comment in Done ticket via local Ollama Reality-Checker agent](kanban/web/public/docs-images/66-qa-gate-positive-approved-done.png) |

### 3. Enterprise SSO, Passkeys, and Database-Enforced Privacy Free
Most trackers charge per-seat taxes for Google/OIDC SSO, Active Directory/LDAP, audit logs, and role permissions. 👍kanban ships all of them free in Apache-2.0, backed by database-enforced row permissions (`FORCE ROW LEVEL SECURITY`), a tamper-evident SHA-256 audit ledger, and the live `🛡️` Access Inspector showing exactly which people, groups, and agents can see any project, ticket, or doc.

| Multi-Card SSO, LDAPS & Passkeys | Live `🛡️` Access Inspector |
| :---: | :---: |
| ![Kanban Workspace Sign-in showing Passkey, Google Workspace OIDC, Corporate Active Directory LDAPS, and Local Admin](kanban/web/public/docs-images/02-multi-card-login.png) | ![Effective Access Inspector showing direct Users, Groups, active Agents with Kill Switch, and explicit DENY overrides](kanban/web/public/docs-images/17-access-visibility-inspector.png) |

---

## 1-Click Switching from Jira, Linear, GitHub Issues, and Plane

Move your backlog without losing formatting, history, or PR links:
- **Zero-risk dry-run preview:** Inspect exact counts for tickets to create, update, or skip before committing a single row.
- **Clean Markdown conversion:** Jira Atlassian Document Format (ADF) and HTML descriptions convert automatically into portable UTF-8 Markdown while streaming attachments safely.
- **Permanent old-key redirects:** Historical keys (`JIRA-101`, `ENG-42`, `GH-88`) stay clickable forever via automatic HTTP 308 browser redirects and `X-Kanban-Canonical-Key` API headers.

![Migration Import Studio showing Plane, Jira, GitHub Issues, and Linear tabs with file upload dropzone](kanban/web/public/docs-images/slice4-imports-multi-source-tabs.png)

Read the full step-by-step recipes in **[Importing from Jira, Linear, GitHub Issues, and Plane](https://github.com/ThumbsUp-HQ/kanban/wiki/Importing-from-Jira-Linear-GitHub-and-Plane)**.

---

## Compare 👍kanban Against Other Trackers

**Legend:** `✅` Included in core | `🆓🔌` Free add-on / separate server | `⚠️` Partial / capped / local-only | `💰` Paid per-seat tier | `💸` Extra product or metered credits | `❌` Not supported

| Capability | 👍kanban | Jira (Cloud) | Linear | Plane | GitHub Projects | Vibe Kanban |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **License & Self-Hosting** | ✅ Apache-2.0 | ❌ SaaS only | ❌ SaaS only | ⚠️ AGPLv3 CE / Paid | ⚠️ Proprietary | ✅ Apache-2.0 |
| **OIDC, LDAPS & Passkeys** | ✅ Free in core | 💸 Guard add-on | 💰 Enterprise SSO | 💰 Paid tiers | 💰 Enterprise SSO | ❌ Local single-user |
| **DB Tenant Isolation & Audit Log** | ✅ Postgres RLS + SHA-256 | 💰 Guard audit logs | 💰 Enterprise only | 💰 Paid tiers | 💰 Enterprise only | ❌ Local SQLite |
| **Low-Token Agent MCP** | ✅ 24 tools / 3 surfaces | 🆓🔌 Rovo MCP | ✅ Remote MCP | 🆓🔌 External (`~30`) | 🆓🔌 52 tools default | ✅ Built-in `--mcp` |
| **BYOK + Air-Gap Local AI** | ✅ OpenAI/Gemini + Ollama | 💰 + 💸 Rovo credits | 💰 Business+ AI | 💰 Air-gap Enterprise | ⚠️ Copilot capped/paid | ✅ Local agent CLIs |
| **Read-Only "Done" QA Gates** | ✅ Built-in (`⏳🤖` hold) | ❌ Paid rules | ❌ Webhooks | ❌ Paid workflows | 💸 Actions / Rulesets | ⚠️ RW worktrees |
| **5 Views + Stickies-to-Docs** | ✅ 5 Views + Stickies->Docs | ⚠️ Split Confluence | ⚠️ 250-doc free cap | ⚠️ Adv. Wiki paid | ⚠️ 3 Views | ⚠️ Remote only |

> See all 50 capabilities (plus OpenAI Symphony, Businessmap, Codebeamer, and honest non-goals) in **[Comparing 👍kanban against the others](https://github.com/ThumbsUp-HQ/kanban/wiki/Feature-Comparison)** or [`docs/FEATURE_COMPARISON.md`](./docs/FEATURE_COMPARISON.md).

---

## Documentation Map

Browse the full **[👍kanban Wiki](https://github.com/ThumbsUp-HQ/kanban/wiki/Home)** organized by task:

| Stage | Guides |
| :--- | :--- |
| **1. Start & Switch** | [Welcome Home](https://github.com/ThumbsUp-HQ/kanban/wiki/Home) · [Getting Started](https://github.com/ThumbsUp-HQ/kanban/wiki/Getting-Started) · [Import Jira, Linear, GitHub & Plane](https://github.com/ThumbsUp-HQ/kanban/wiki/Importing-from-Jira-Linear-GitHub-and-Plane) · [Feature Comparison](https://github.com/ThumbsUp-HQ/kanban/wiki/Feature-Comparison) |
| **2. Boards, Sprints & Docs** | [Boards, 5 Views & Swimlanes](https://github.com/ThumbsUp-HQ/kanban/wiki/Boards-Views-and-Swimlanes) · [Tickets & Activity](https://github.com/ThumbsUp-HQ/kanban/wiki/Tickets-Subtasks-and-Activity) · [Cycles & Modules](https://github.com/ThumbsUp-HQ/kanban/wiki/Cycles-Sprints-and-Modules) · [Stickies & Docs](https://github.com/ThumbsUp-HQ/kanban/wiki/Sticky-Notes-and-Project-Docs) · [Markdown & AI Autocomplete](https://github.com/ThumbsUp-HQ/kanban/wiki/Markdown-Editor-Diagrams-and-AI-Autocomplete) · [Custom Fields](https://github.com/ThumbsUp-HQ/kanban/wiki/Custom-Fields-and-Calculated-Metrics) · [Analytics & Forecasting](https://github.com/ThumbsUp-HQ/kanban/wiki/Delivery-Analytics-and-Forecasting) · [Shortcuts](https://github.com/ThumbsUp-HQ/kanban/wiki/Keyboard-Shortcuts-and-Command-Palette) |
| **3. AI & Coding Agents** | [Connect Coding Agents via MCP](https://github.com/ThumbsUp-HQ/kanban/wiki/Connecting-Coding-Agents-via-MCP) · [AI Agents & Runners](https://github.com/ThumbsUp-HQ/kanban/wiki/Using-AI-Agents-and-Runners) · [Workflows & QA Gates](https://github.com/ThumbsUp-HQ/kanban/wiki/Automating-Workflows-and-QA-Gates) · [MCP Tools & Commands](https://github.com/ThumbsUp-HQ/kanban/wiki/MCP-Tools-and-Commands) |
| **4. Self-Hosting, SSO & Admin** | [Self-Hosting & Backups](https://github.com/ThumbsUp-HQ/kanban/wiki/Self-Hosting-Docker-and-Backups) · [SSO, LDAP, Passkeys & 2FA](https://github.com/ThumbsUp-HQ/kanban/wiki/SSO-LDAP-Passkeys-and-2FA) · [Roles & Guest Access](https://github.com/ThumbsUp-HQ/kanban/wiki/Roles-Permissions-and-Guest-Access) · [Settings Guide](https://github.com/ThumbsUp-HQ/kanban/wiki/Workspace-Project-and-Admin-Settings) · [Health & Troubleshooting](https://github.com/ThumbsUp-HQ/kanban/wiki/System-Health-and-Troubleshooting) |
| **5. Security, API & Internals** | [REST API & OpenAPI](https://github.com/ThumbsUp-HQ/kanban/wiki/REST-API-and-OpenAPI-Guide) · [Postgres Row-Level Security](https://github.com/ThumbsUp-HQ/kanban/wiki/Database-Row-Level-Security-and-Access-Model) · [STRIDE Threat Model](https://github.com/ThumbsUp-HQ/kanban/wiki/Security-Architecture-and-Threat-Model) · [Workload OIDC](https://github.com/ThumbsUp-HQ/kanban/wiki/Workload-OIDC-and-Service-Authentication) · [Agent Leases & Secret Scan](https://github.com/ThumbsUp-HQ/kanban/wiki/How-Agent-Leases-and-Secret-Scanning-Work) · [5-Network Topology](https://github.com/ThumbsUp-HQ/kanban/wiki/Multi-Container-and-5-Network-Architecture) · [Object Graph & Link Auditor](https://github.com/ThumbsUp-HQ/kanban/wiki/Object-Graph-and-Link-Auditing-Architecture) · [Realtime & WebSockets](https://github.com/ThumbsUp-HQ/kanban/wiki/Real-Time-Updates-and-WebSockets) · [Markdown & Media Security](https://github.com/ThumbsUp-HQ/kanban/wiki/Markdown-Sanitization-and-Media-Security) · [Sandboxed Scripts & JSON Limits](https://github.com/ThumbsUp-HQ/kanban/wiki/Sandboxed-Custom-Scripts-and-JSON-Limits) |

---

## System Architecture

👍kanban is organized as a `uv` Python 3.12+ monorepo with `import-linter`-enforced unidirectional boundaries (`agent -> mcp -> kanban -> database`; `mcp` cannot import `database` directly) paired with a React 19 + TypeScript + Vite SPA (`kanban/web/`).

```mermaid
flowchart LR
    Humans["Humans (React 19 SPA)"] -->|"HTTPS / WS / SSE"| WebAPI["kanban/ (FastAPI, Auth, Views, Sandboxes)"]
    Agents["MCP Clients & CLI Runners"] -->|"Streamable HTTP 2025-06-18"| MCP["mcp/ (/mcp/agent, /mcp/docs, /mcp/admin)"]
    MCP -->|"Service & OBO Context"| WebAPI
    AgentRT["agent/ (OpenAI, Gemini, Ollama, cli_pipe, Sparkle)"] -->|"24 Intent YAML Tools"| MCP
    WebAPI -->|"Bound RLS Session (kanban_app)"| DB["database/ (PG16 + pgvector, FORCE RLS, UOG)"]
    WebAPI -->|"Tier A / Tier B"| Sandbox["Wasmtime & nsjail (:ro Repo Mounts)"]
```

In the 5-network multi-container Compose stack (`docker-compose.yml`), `mcp-server` runs out-of-process on `app_net` only, signs internal calls with a role-bound HMAC subkey, and verifies OAuth tokens against the public JWKS without ever holding `MASTER_KEK`; `kanban-api` reaches the isolated `script-sandbox` over an `internal: true` network and fails closed with `503` when it is unreachable; database, keyring, and Valkey credentials load from Docker secret files; and the Caddy edge returns `404` for `/api/v1/internal/*`.

| Package | Responsibility | Key Invariants |
| :--- | :--- | :--- |
| **`database/`** | 101 SQLAlchemy 2.0 models, 137 Alembic single-head migrations / SQL up files, typed cross-entity object graph (UOG), SHA-256 `activity_records` | `FORCE ROW LEVEL SECURITY` (`NOBYPASSRLS`), zero-context fail closed, canonical UTF-8 Markdown only |
| **`kanban/`** | FastAPI app (`332` paths, `439` operations, `469` schemas), Multi-Card Auth, Sanitization, Wasmtime/`nsjail`, React 19 SPA (`kanban/web/`) | `require_admin_aal2` step-up on `/api/v1/admin/*`, 25ms timing-floor `404`s, strict CSP + Trusted Types |
| **`mcp/`** | 3 isolated Streamable HTTP surfaces (`9` agent + `3` docs + `12` admin = `24` tools), OAuth 2.1 + PKCE `S256` | `InlineSafeDumper` detail-tier (LOD) YAML, 2-stage delete blast hash, explicit `CredentialBoundary` key scoping, forbidden from importing `database/` |
| **`agent/`** | LLM `ProviderRouter` (`openai`, `gemini`, `ollama`, `fixture`), Inline Editor AI Autocomplete (Sparkle `1.5s` cloud / `3s` Ollama), stdin-pipe CLI & mTLS `remote_runner` | `AirGapGuard` fail-closed egress, direct stdin-pipe `execve`, `kanban-agent validate-*` offline test workbench |

---

## How We Engineer and Certify Every Commit

Primary source control and continuous integration run on our self-hosted **[Forgejo Git server](https://git.adamoutler.com/ThumbsUp-HQ/kanban)** using dedicated bare-metal and ephemeral PR sandbox runners (`KAN-627`). The public GitHub repository (`github.com/ThumbsUp-HQ/kanban`) is an automatically synchronized code and release mirror where **GitHub Actions is intentionally disabled** (`.github/workflows/` is enforced empty) to eliminate third-party hosted-runner and fork-workflow attack surfaces (`pull_request_target` and secret exfiltration risks). Read the full specification in [`docs/ENGINEERING_AND_RELEASE_PROCESS.md`](./docs/ENGINEERING_AND_RELEASE_PROCESS.md).

[![Python 3.12+ | FastAPI](https://img.shields.io/badge/Python-3.12%2B%20%7C%20FastAPI-009688?style=flat-square&labelColor=111827)](./pyproject.toml)
[![PostgreSQL 16 | FORCE RLS](https://img.shields.io/badge/PostgreSQL%2016-FORCE%20RLS-336791?style=flat-square&labelColor=111827)](./docs/SECURITY.md)
[![MCP 2025-06-18 | 3 Surfaces | 24 Tools](https://img.shields.io/badge/MCP%202025--06--18-3%20Surfaces%20%7C%2024%20Tools-6f42c1?style=flat-square&labelColor=111827)](https://github.com/ThumbsUp-HQ/kanban/wiki/Connecting-Coding-Agents-via-MCP)
[![Dash CI: 12-Job Verified Logs](https://img.shields.io/badge/Dash%20CI-12--Job%20Verified%20Logs-16a34a?style=flat-square&labelColor=111827)](https://dash.hackedyour.info)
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
# 1. Download a SemVer release checksum manifest, Cosign signature bundle, and CycloneDX 1.5 SBOM
export VERSION="v0.1.0"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/SHA256SUMS.txt"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/SHA256SUMS.txt.sigstore.json"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/thumbs-up-kanban-${VERSION}-sbom.cdx.json"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/thumbs-up-kanban-${VERSION}-openapi.json"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/thumbs-up-kanban-${VERSION}-compose-bundle.tar.gz"

# 2. Verify Cosign signature against the pinned repository public key and SHA-256 manifest
cosign verify-blob --key cosign.pub \
  --bundle SHA256SUMS.txt.sigstore.json \
  SHA256SUMS.txt
sha256sum -c SHA256SUMS.txt

# 3. Query a running HTTPS deployment without placing Bearer tokens in process argv (set KB_BLOCK_CLEARTEXT_HTTP=true behind TLS)
printf 'header = "Authorization: Bearer %s"\n' "${KANBAN_TOKEN}" \
  | curl -fsS -K - https://kanban.example.com/api/v1/system/about \
  | jq '{version, git_commit, openapi_bundle_hash, frontend_bundle_hash}'
printf 'header = "Authorization: Bearer %s"\n' "${KANBAN_TOKEN}" \
  | curl -fsS -K - https://kanban.example.com/api/v1/system/sbom \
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

👍kanban stays focused on engineering delivery, agent orchestration, and canonical Markdown knowledge. It intentionally avoids becoming an arbitrary large binary DAM, a freeform infinite whiteboard, an ERP/billing suite, a DO-178C/ISO 26262 regulatory ALM platform, an omnichannel customer helpdesk, an unreviewed host plugin runtime, or a telemetry-collecting product analytics suite. See [`docs/FEATURE_COMPARISON.md`](./docs/FEATURE_COMPARISON.md) for the full routing guide and methodology notes.

---

## Security, Contributing, and License

- **Docker Hub & Container Tags:** Pull prebuilt multi-target images from [Docker Hub (`adamoutler/thumbs-up-kanban`)](https://hub.docker.com/r/adamoutler/thumbs-up-kanban) (`latest`, `<X.Y.Z>`, `runtime-slim`, `agent-runner`, `sandbox`).
- **GitHub Releases & SBOM Artifacts:** Download tagged releases, CycloneDX 1.5 SBOMs, and SHA-256 checksum manifests from [GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases).
- **CI/CD Status & Telemetry:** Inspect live pipelines on [Primary Forgejo Actions](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions), verified build logs on [Dash CI](https://dash.hackedyour.info), and code quality metrics on [SonarQube Cloud](https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban).
- **Security Disclosure:** Please report suspected vulnerabilities privately to **`security@hackedyour.info`** (do not open public GitHub issues for security bugs). Read [`docs/SECURITY.md`](./docs/SECURITY.md) for our STRIDE threat model, network boundaries, and 24-hour triage SLA.
- **Contributing:** Pull requests are welcome. Before opening a PR, verify `make check`, `make license`, and `uv run python -m scripts.check_no_dashes --all` pass cleanly (all public docs use plain ASCII hyphens instead of Unicode em-dashes or en-dashes).
- **License:** Licensed under the **[Apache License 2.0](./LICENSE)** (see [`NOTICE`](./NOTICE)). Zero `GPL`, `AGPL`, `LGPL`, or `SSPL` runtime dependencies (`Valkey 8` BSD-3 replaces Redis).
