// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.
// Generated automatically by scripts/sync_wiki_bundle.py. Do not edit manually.

export type WikiChapterCategory = 'guide' | 'informational' | 'architectural';

export interface WikiSection {
  id: string;
  title: string;
  level: number;
}

export interface WikiChapter {
  slug: string;
  title: string;
  category: WikiChapterCategory;
  track: string;
  subtrack: string;
  audience: string;
  order: number;
  summary: string;
  sections: WikiSection[];
  content: string;
}

export interface WikiCategory {
  name: string;
  chapters: { slug: string; title: string; category?: WikiChapterCategory }[];
}

export type ConfigReferenceItem = Record<string, string>;

export const WIKI_CHAPTERS: WikiChapter[] = [
  {
    "slug": "home",
    "title": "Welcome to \ud83d\udc4dkanban Documentation",
    "category": "informational",
    "track": "Overview",
    "subtrack": "Overview",
    "audience": "All Roles & Stakeholders",
    "order": 1,
    "summary": "Everything your team needs to plan sprints, write engineering docs, and coordinate AI coding agents in one self-hosted workspace, with zero feature or SSO paywalls under Apache-2.0.",
    "sections": [
      {
        "id": "choose-your-starting-path",
        "title": "Choose Your Starting Path",
        "level": 2
      },
      {
        "id": "visual-tour",
        "title": "Visual Tour",
        "level": 2
      },
      {
        "id": "boards-5-project-views-and-swimlanes",
        "title": "Boards, 5 Project Views, and Swimlanes",
        "level": 3
      },
      {
        "id": "stickies-nested-docs-and-ai-agents",
        "title": "Stickies, Nested Docs, and AI Agents",
        "level": 3
      },
      {
        "id": "everyday-shortcuts",
        "title": "Everyday Shortcuts",
        "level": 2
      },
      {
        "id": "why-teams-switch-to-kanban",
        "title": "Why Teams Switch to \ud83d\udc4dkanban",
        "level": 2
      },
      {
        "id": "browse-all-guides",
        "title": "Browse All Guides",
        "level": 2
      },
      {
        "id": "start-switch",
        "title": "1. Start & Switch",
        "level": 3
      },
      {
        "id": "boards-sprints-docs-analytics",
        "title": "2. Boards, Sprints, Docs & Analytics",
        "level": 3
      },
      {
        "id": "ai-coding-agents-automated-workflows",
        "title": "3. AI, Coding Agents & Automated Workflows",
        "level": 3
      },
      {
        "id": "self-hosting-sso-admin",
        "title": "4. Self-Hosting, SSO & Admin",
        "level": 3
      },
      {
        "id": "under-the-hood-security-api-internals",
        "title": "5. Under the Hood: Security, API & Internals",
        "level": 3
      }
    ],
    "content": "# Welcome to \ud83d\udc4dkanban Documentation\n\nEverything your team needs to plan sprints, write engineering docs, and coordinate AI coding agents in one self-hosted workspace, with zero feature or SSO paywalls under Apache-2.0.\n\n---\n\n## Choose Your Starting Path\n\n| If you want to... | Start here | Time |\n| :--- | :--- | :--- |\n| **Start in 2 Minutes** | [Getting Started with \ud83d\udc4dkanban](Getting-Started) - Spin up Docker, claim your admin account, and create your first board | 2 min |\n| **Import from Jira, Linear, GitHub, or Plane** | [Importing from Jira, Linear, GitHub Issues, and Plane](Importing-from-Jira-Linear-GitHub-and-Plane) - Dry-run preview, Markdown conversion, and permanent old-key redirects | 5 min |\n| **Connect Claude Code, Cursor, Codex, or Gemini** | [Connecting Coding Agents via MCP](Connecting-Coding-Agents-via-MCP) - 60-second MCP setup with compact YAML and project-scoped keys | 2 min |\n| **Self-Host for Your Team** | [Self-Hosting with Docker, HTTPS Reverse Proxy, and Encrypted Backups](Self-Hosting-Docker-and-Backups) - Caddy/Nginx HTTPS, AES-256 backups, and Compose scaling | 10 min |\n\n---\n\n## Visual Tour\n\n### Boards, 5 Project Views, and Swimlanes\n\nSwitch between **Board**, **Issues** (List), **Table**, **Calendar**, and **Timeline** on the exact same backlog. Slice boards into 2D swimlanes, edit statuses inline in Table view, and trace `BLOCKS` dependency arrows across dates in Timeline view.\n\n| Kanban Board | Inline Table Editing | Dependency Timeline |\n| :---: | :---: | :---: |\n| ![Kanban Board view showing Backlog, Todo, In Progress, and In Review columns](images/06-board-view.png) | ![Table view with inline State dropdown and Cycle assignment](images/37-table-inline-editing.png) | ![Timeline view with dashed BLOCKS dependency arrows across weeks](images/38-timeline-blocks-arrows.png) |\n\n### Stickies, Nested Docs, and AI Agents\n\nJot fast notes on color-coded **Stickies** (`Coral`, `Lavender`, `Mint`, `Sky`, `Amber`) and promote mature notes into nested **Docs** with live Mermaid diagrams. Give coding agents scoped MCP keys and enforce read-only AI QA checks before tickets land in `Done`.\n\n| Project Stickies | Nested Docs & Diagrams | Scoped MCP Keys | Automated QA Done Gate |\n| :---: | :---: | :---: | :---: |\n| ![Workspace Stickies grid showing Coral, Lavender, Mint, Sky, and Amber cards](images/33-stickies-palette-grid.png) | ![Project Docs 3-pane editor with nested pages, Mermaid diagram, and Outline rail](images/11-docs-hierarchy-view.png) | ![MCP Access Key & Config Snippet modal for Claude Code, Cursor, Gemini CLI, Antigravity, and Codex](images/58-mcp-client-snippets-mint.png) | ![Ticket approved to Done by automated Reality-Checker QA gate](images/66-qa-gate-positive-approved-done.png) |\n\n---\n\n## Everyday Shortcuts\n\nFly through triage and navigation without touching the mouse:\n\n- `Ctrl+K` / `Cmd+K`: Open the global **Command Palette** to jump to any ticket, view, doc, or setting.\n- `C`: Open the quick-create ticket modal from anywhere in a project.\n- `Shift+W` / `Shift+P`: Switch workspaces or projects in place without losing your view.\n- `[`: Collapse or expand the left navigation sidebar.\n- `?`: Open the full keyboard shortcuts cheat sheet.\n\n![Global Command Palette showing quick navigation actions and issue search](images/23-command-palette.png)\n\n---\n\n## Why Teams Switch to \ud83d\udc4dkanban\n\n| What Matters | Typical SaaS Trackers | \ud83d\udc4dkanban (Apache-2.0) |\n| :--- | :--- | :--- |\n| **SSO, LDAP & Passkeys** | Locked behind Enterprise per-seat add-ons | Google/OIDC, Active Directory/LDAPS, Passkeys, and TOTP included free |\n| **AI Coding Agent Context** | 50 to 120+ raw JSON endpoints burning context tokens | 9 focused coding tools returning compact YAML (`>=78%` smaller) |\n| **Automated QA Gates** | Webhooks or paid marketplace plugins without repo verification | Built-in instant column rules + background read-only Git QA gates |\n| **Boards, Docs & Stickies** | Split across separate paid products (Jira + Confluence) | Unified workspace where Stickies promote to Docs in one click |\n| **Data Isolation** | Application-layer checks where bugs can leak rows | Database-enforced PostgreSQL Row-Level Security + `\ud83d\udee1\ufe0f` Access Inspector |\n| **Self-Hosting** | Cloud-only or complex multi-service stacks | Single `docker run` / Compose file up to 5-network production stack |\n\nLooking for the full 50-feature side-by-side breakdown (plus honest non-goals)? Read [Comparing \ud83d\udc4dkanban against the others](Feature-Comparison).\n\n---\n\n## Browse All Guides\n\n### 1. Start & Switch\n1. [Getting Started with \ud83d\udc4dkanban](Getting-Started) - Boot with Docker, claim admin access, create your first board, and connect a coding agent.\n2. [Importing from Jira, Linear, GitHub Issues, and Plane](Importing-from-Jira-Linear-GitHub-and-Plane) - Dry-run migrations, clean Markdown conversion, and permanent old-key redirects.\n3. [Comparing \ud83d\udc4dkanban against the others](Feature-Comparison) - 50-feature capability matrix and honest non-goals.\n\n### 2. Boards, Sprints, Docs & Analytics\n1. [Kanban Boards, 5 Project Views, and Swimlanes](Boards-Views-and-Swimlanes) - Drag-and-drop columns, WIP limits, filters, 2D swimlanes, and saved views.\n2. [Tickets, Sub-Tasks, Collaborators, and Activity History](Tickets-Subtasks-and-Activity) - Slide-over drawer, fullscreen studio, assignees, blockers, and safe delete.\n3. [Sprints (Cycles), Milestones (Modules), and Roadmaps](Cycles-Sprints-and-Modules) - Automatic sprint rollover and milestone progress tracking.\n4. [Sticky Notes, Project Docs, and One-Click AI Spec Promotion](Sticky-Notes-and-Project-Docs) - Color-coded stickies, nested doc trees, highlight-to-ticket, and diffs.\n5. [Rich Markdown Editor, Live Diagrams, and Inline AI Autocomplete](Markdown-Editor-Diagrams-and-AI-Autocomplete) - Mermaid previews and privacy-safe inline ghost text.\n6. [Custom Fields, Formulas, and Computed Badges](Custom-Fields-and-Calculated-Metrics) - Dropdowns, calculated formulas, display pills, and dry-run testing.\n7. [Delivery Analytics, Bottlenecks, and Release Forecasting](Delivery-Analytics-and-Forecasting) - Cumulative Flow, Cycle/Lead percentiles, Aging WIP, and ship-date forecasts.\n8. [Keyboard Shortcuts and Command Palette](Keyboard-Shortcuts-and-Command-Palette) - Fast keyboard triage and workspace switching.\n\n### 3. AI, Coding Agents & Automated Workflows\n1. [Connecting Coding Agents via MCP](Connecting-Coding-Agents-via-MCP) - Setup for Claude Code, Cursor, Codex, Antigravity, Gemini, and CI/CD OIDC.\n2. [Using AI Agents and Runners](Using-AI-Agents-and-Runners) - Bring-your-own OpenAI/Gemini or offline Ollama, spending caps, claims, and kill switches.\n3. [Automating Workflows and QA Gates](Automating-Workflows-and-QA-Gates) - Instant column rules and read-only AI \"Done\" gates.\n4. [MCP Tools and Commands](MCP-Tools-and-Commands) - Cheat sheet for all 24 coding, docs, and admin tools.\n\n### 4. Self-Hosting, SSO & Admin\n1. [Self-Hosting with Docker, HTTPS Reverse Proxy, and Encrypted Backups](Self-Hosting-Docker-and-Backups) - Single-container launch, Caddy/Nginx HTTPS, encrypted `.kbbak` backups, and Compose export.\n2. [Single Sign-On (SSO), Active Directory / LDAP, Passkeys, and 2FA](SSO-LDAP-Passkeys-and-2FA) - OIDC, LDAPS group sync, hardware Passkeys, TOTP, and lockout protection.\n3. [Roles, Team Permissions, and Guest Access](Roles-Permissions-and-Guest-Access) - Built-in tiers, guest isolation, custom role builder, and `\ud83d\udee1\ufe0f` Access Inspector.\n4. [Workspace, Project, and Admin Settings Guide](Workspace-Project-and-Admin-Settings) - Visual map of workspace, project, personal, and server settings.\n5. [System Health Checks, Troubleshooting, and Database Integrity](System-Health-and-Troubleshooting) - Live DB/WebSocket diagnostics and broken-link scanner.\n\n### 5. Under the Hood: Security, API & Internals\n1. [REST API, Webhooks, and OpenAPI Guide](REST-API-and-OpenAPI-Guide) - OpenAPI 3.1 endpoints, `/api/docs`, ETags, and RFC 7807 errors.\n2. [How Permissions and Database Row-Level Security Work](Database-Row-Level-Security-and-Access-Model) - PostgreSQL `FORCE RLS`, timing-normalized `404`s, and explicit `DENY` rules.\n3. [Network Isolation and STRIDE Threat Model](Security-Architecture-and-Threat-Model) - Five isolated container networks, CSP, key hierarchy, and threat mitigations.\n4. [Passwordless CI/CD OIDC and Service Authentication](Workload-OIDC-and-Service-Authentication) - Short-lived OIDC workload tokens with replay protection.\n5. [How Agent Leases, Workpads, and Secret Scanning Work](How-Agent-Leases-and-Secret-Scanning-Work) - Ticket leases, private workpads, rework circuit breakers, and entropy secret blocking.\n6. [Multi-Container Architecture and 5-Network Isolation](Multi-Container-and-5-Network-Architecture) - Scaling from standalone single-container to compartmentalized Compose.\n7. [How Connected Tickets, Docs, and Link Auditing Work](Object-Graph-and-Link-Auditing-Architecture) - Unified object graph and automated 7-class link auditing.\n8. [Real-Time Board Sync and WebSocket Resilience](Real-Time-Updates-and-WebSockets) - `/ws` and `/sse` fallback with reconnect replay.\n9. [Markdown Sanitization, Paste Protection, and Image Proxy](Markdown-Sanitization-and-Media-Security) - Paste-jacking pruning, sandboxed SVG/Mermaid, and SSRF-safe media proxy.\n10. [Sandboxed Custom Scripts and JSON Payload Limits](Sandboxed-Custom-Scripts-and-JSON-Limits) - Wasmtime/`nsjail` execution limits and iterative JSON depth/size guards.\n"
  },
  {
    "slug": "getting-started",
    "title": "Getting Started with \ud83d\udc4dkanban",
    "category": "guide",
    "track": "Getting Started & Switching",
    "subtrack": "Quickstart",
    "audience": "Evaluators, Engineers & Team Leads",
    "order": 2,
    "summary": "Go from an empty directory to a live Kanban board with embedded PostgreSQL, Passkey or Authenticator App (TOTP) login, team access controls, and connected coding agents in two minutes. Every feature ships free under Apache-2.0 with zero per-seat AI or Single Sign-On paywalls.",
    "sections": [
      {
        "id": "10-second-prerequisite-check",
        "title": "10-Second Prerequisite Check",
        "level": 2
      },
      {
        "id": "option-a-let-your-coding-agent-set-it-up-in-1-prompt",
        "title": "Option A: Let Your Coding Agent Set It Up in 1 Prompt",
        "level": 2
      },
      {
        "id": "setup-just-copy-it-to-your-agent",
        "title": "Setup: Just copy it to your agent",
        "level": 3
      },
      {
        "id": "option-b-run-locally-in-60-seconds-docker-compose",
        "title": "Option B: Run Locally in 60 Seconds (Docker Compose)",
        "level": 2
      },
      {
        "id": "claim-your-admin-account-zero-default-passwords",
        "title": "Claim Your Admin Account (Zero Default Passwords)",
        "level": 2
      },
      {
        "id": "tour-workspace-home-create-your-first-board-and-ticket",
        "title": "Tour Workspace Home & Create Your First Board and Ticket",
        "level": 2
      },
      {
        "id": "invite-teammates-inspect-access",
        "title": "Invite Teammates & Inspect Access",
        "level": 2
      },
      {
        "id": "connect-your-coding-agent-in-60-seconds",
        "title": "Connect Your Coding Agent in 60 Seconds",
        "level": 2
      },
      {
        "id": "day-zero-troubleshooting-faq",
        "title": "Day-Zero Troubleshooting FAQ",
        "level": 2
      },
      {
        "id": "next-steps",
        "title": "Next Steps",
        "level": 2
      }
    ],
    "content": "# Getting Started with \ud83d\udc4dkanban\n\nGo from an empty directory to a live Kanban board with embedded PostgreSQL, Passkey or Authenticator App (TOTP) login, team access controls, and connected coding agents in two minutes. Every feature ships free under Apache-2.0 with zero per-seat AI or Single Sign-On paywalls.\n\n---\n\n## 10-Second Prerequisite Check\n\nYou only need three things to run \ud83d\udc4dkanban locally:\n\n- **Docker Engine** (or Docker Desktop) with `docker compose` v2 (`docker compose version`)\n- **Port `8080` free on loopback** (`127.0.0.1:8080`)\n- **A modern browser** (Chrome, Firefox, Safari, or Edge)\n\n> **Important (Cloned Repo Users):** Never run bare `docker compose up -d` inside a cloned repository root. The root `docker-compose.yml` defines the 9-service multi-container production stack. Always use `deploy/standalone/compose.yaml` (`docker compose -f deploy/standalone/compose.yaml up -d --wait`) or copy the standalone `compose.yaml` below into an empty folder.\n\n---\n\n## Option A: Let Your Coding Agent Set It Up in 1 Prompt\n\n### Setup: Just copy it to your agent\n\n| 1. Paste 1 Prompt | 2. Agent Boots & Tailors Board | 3. You Take Over in 2 Tabs |\n| :--- | :--- | :--- |\n| Copy the 38-word setup prompt below into Claude Code, Codex, Gemini CLI / Antigravity, or Cursor. | Your agent boots \ud83d\udc4dkanban locally on `127.0.0.1:8080`, reads `/llms.txt`, names your starter project, and tailors your board. | You rotate your initial password / MFA in Tab 1 and mint a scoped MCP key in Tab 2. |\n\n```text\nGoal: set up \ud83d\udc4dkanban locally and hand control back to me. Read\nhttps://raw.githubusercontent.com/ThumbsUp-HQ/kanban/main/llms-setup.txt\nand execute one step at a time: start Docker, read\nhttp://localhost:8080/llms.txt, tailor my project and repo skills, then open\nthe password and MCP token tabs.\n```\n\n- **What your agent automates:** Starts the local container bound strictly to `127.0.0.1:8080`, discovers your repository context (automatically naming your starter project from the repo or defaulting to `General`), tailors columns and fields by role (such as `CVE / Advisory ID`, `Impact`, and `Likelihood` fields for security engineers vs lean boards for standard developers), and writes `.agents/skills/` and `AGENTS.md` strictly inside your repo folder.\n- **What your agent never touches:** Global home/system directories (`~/.claude`, `~/.codex`, `~/.gemini`, `~/.agents`), your master password, MFA passkeys/TOTP secrets, or plaintext MCP tokens after minting.\n- **Where you take over:** Complete the 2-tab human custody handover in your browser: Tab 1 rotates your initial password / MFA (`/settings/profile?onboarding=password#change-password`) and Tab 2 mints your scoped MCP key (`/settings/mcp?scope=project&onboarding=token`).\n\n---\n\n## Option B: Run Locally in 60 Seconds (Docker Compose)\n\nCreate an empty directory, save the following file as `compose.yaml`, and start the container:\n\n```yaml\nservices:\n  kanban:\n    image: \"${KB_IMAGE:-adamoutler/thumbs-up-kanban:latest}\"\n    container_name: thumbs-up-kanban\n    restart: unless-stopped\n    stop_grace_period: 15s\n    ports:\n      - \"127.0.0.1:8080:8080\"\n    environment:\n      KB_PUBLIC_ORIGIN: \"${KB_PUBLIC_ORIGIN:-http://localhost:8080}\"\n    volumes:\n      - kanban_data:/var/lib/kanban/data\n    tmpfs:\n      - /run/kanban:rw,noexec,nosuid,nodev,size=16m\n    healthcheck:\n      test:\n        [\n          \"CMD\",\n          \"/opt/kanban/.venv/bin/python\",\n          \"-c\",\n          \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/healthz', timeout=3)\",\n        ]\n      interval: 30s\n      timeout: 5s\n      retries: 3\n      start_period: 45s\n\nvolumes:\n  kanban_data:\n```\n\nStart \ud83d\udc4dkanban and wait for its embedded PostgreSQL database and health check to pass:\n\n```bash\ndocker compose up -d --wait\n```\n\nOnce you sign in, you can verify your persistent volume mount, built-in WebAssembly formula sandbox, and backup status at any time from the **System Storage, Backups & Deployment** modal in the admin settings area.\n\n![System Storage, Backups & Deployment modal showing mounted persistent volume and active WebAssembly formula sandbox](images/04-standalone-status-panel.png)\n\n---\n\n## Claim Your Admin Account (Zero Default Passwords)\n\n\ud83d\udc4dkanban never ships default `admin/admin` credentials. On first boot, the container creates a single-use setup link inside `/run/kanban/setup_token` and redacts it from `docker logs` so secrets never sit in shell history or log aggregators.\n\n1. **Print your one-time setup URL:**\n\n   ```bash\n   printf 'http://localhost:8080/setup?token=%s\\n' \"$(docker exec thumbs-up-kanban cat /run/kanban/setup_token)\"\n   ```\n\n   If you set a custom `KB_PUBLIC_ORIGIN`, replace `http://localhost:8080` with that exact URL. Always open the full `/setup?token=...` link rather than bare `/setup`.\n\n2. **Complete Step 1 (Account & Starter Workspace):** Enter your administrator username, display name, a 14+ character master password, and your initial workspace and project names (defaulting to `General` and `Default Project`).\n\n   ![Kanban Initial Setup wizard Step 1 showing administrator account, 14-character password requirement, and initial workspace/project fields](images/01-first-boot-setup.png)\n\n3. **Complete Step 2 (Choose Passkey or Authenticator App):**\n   - **On `http://localhost:8080` or HTTPS (`https://kanban.example.com`):** Both **Passkey (WebAuthn)** (Touch ID, Face ID, Windows Hello, or YubiKey) and **Authenticator App (TOTP)** work out of the box.\n   - **On `http://127.0.0.1:8080` or a LAN IP (`http://192.168.x.x:8080`):** Choose **Authenticator App (TOTP)**. Browsers block WebAuthn Passkeys on raw IP addresses and non-localhost HTTP origins. Leave `KB_WEBAUTHN_RP_ID` unset and set `KB_PUBLIC_ORIGIN=http://<LAN_IP>:8080`.\n\n4. **Complete Step 3 (Save Recovery Codes):** Copy or download your 10 one-time recovery codes before entering your workspace. Each code works once if you lose your 2FA device.\n\n   ![One-Time Recovery Codes modal displaying 10 backup codes with Copy Codes and confirmation buttons](images/34-mfa-recovery-codes.png)\n\n---\n\n## Tour Workspace Home & Create Your First Board and Ticket\n\nAfter setup, you land on **Workspace Home**, which lists every project card with direct links to `Work Items`, `Board`, `Stickies`, `Docs`, `Settings`, and `Custom Fields`.\n\n![Workspace Home displaying project cards with direct links to Work Items, Board, Stickies, Docs, Settings, and Custom Fields](images/05-workspace-home.png)\n\n1. **Create or open a project:** Click `+ Create Project` on Workspace Home (or `+ Project` in the left sidebar) and open its **Board** tab (`Issues`, `Board`, `Table`, `Calendar`, and `Timeline` sit across the top bar).\n2. **Create your first Markdown ticket:** Press `C`, click `+ New Issue` in the top bar, or click `+ New work item` at the bottom of any column (`Backlog`, `Todo`, `In Progress`, `In Review`). Write rich descriptions, checklists, or Mermaid diagrams directly in Markdown.\n\n   ![Create work item modal with Summary, Markdown Description, State, Priority, and Advanced Properties](images/08-quick-create-modal.png)\n\n3. **Drag, filter, and switch views:** Drag cards between columns, filter by `States`, `Group`, or `Sub-group` swimlanes, or switch to `Table` for inline editing and `Timeline` for dependency arrows.\n\n   ![Kanban Board view showing Backlog, Todo, In Progress, and In Review columns with priority badges and assignee pills](images/06-board-view.png)\n\n---\n\n## Invite Teammates & Inspect Access\n\nOpen **Project Settings -> Security -> Members & Access** to add teammates by name, `@handle`, or email with clear roles such as `Member (Read & Write)`. Click **Inspect Effective Access** at any time to verify exactly which users, groups, and agents can view or edit a project or individual ticket.\n\n![Project Settings Members & Access screen showing Add Project Member controls and Inspect Effective Access button](images/56-project-members-access-acl.png)\n\nWant your team to sign in with Google Workspace, Okta, Entra ID, or Active Directory (LDAPS)? Open **Admin -> Auth Cards** (the Authentication Studio) to add, reorder, and live-test SSO cards alongside your emergency break-glass local admin login.\n\n![Authentication Studio showing Google Workspace OIDC, Corporate Active Directory LDAPS, and Local Password login cards with Test handshake buttons](images/03-admin-auth-studio.png)\n\n---\n\n## Connect Your Coding Agent in 60 Seconds\n\nYou can connect Claude Code, Cursor, Gemini CLI, Antigravity, or OpenAI Codex without burning 30,000 context tokens on bloated REST wrappers.\n\n1. Open your user menu (`Settings -> MCP Access`) and click **+ Mint MCP Key**.\n2. Pick a scope (`Project` keeps the key locked to one project), copy the ready-to-paste config snippet for your client tab (`Claude Code`, `Cursor`, `Gemini CLI`, `Antigravity`, `OpenAI Codex`, or `OAuth 2.1`), and click **Done**.\n\n   ![MCP Access Key & Config Snippet modal showing a minted project-scoped key and tabs for Claude Code, Cursor, Gemini CLI, Antigravity, OpenAI Codex, and OAuth 2.1](images/58-mcp-client-snippets-mint.png)\n\n3. Want teammates' coding agents to auto-configure themselves for your repo? Open **Project Settings -> Advanced -> AI & Agents** to customize and copy your project's `/llms.txt` onboarding prompt.\n\n   ![Project Settings AI & Agents tab showing Agent Onboarding Prompt generator for persistence scope, execution topology, model strategy, and QA rigor](images/slice2-onboarding-1440x900-light.png)\n\n---\n\n## Day-Zero Troubleshooting FAQ\n\n- **Why does `/setup` show an invalid or expired token screen?**\n  Opening bare `http://localhost:8080/setup` without `?token=...` always fails closed. Re-run `printf 'http://localhost:8080/setup?token=%s\\n' \"$(docker exec thumbs-up-kanban cat /run/kanban/setup_token)\"` and open the full URL. Tokens expire after 60 minutes; restarting the unconfigured container issues a fresh token.\n- **Why is the Passkey option unavailable when accessing over a LAN IP?**\n  Browser WebAuthn rules forbid Passkeys on raw IP addresses (`127.0.0.1` or `192.168.x.x`) and non-localhost plain HTTP URLs. Pick **Authenticator App (TOTP)** during setup, or place Caddy/Nginx HTTPS with a real domain name in front and set `KB_PUBLIC_ORIGIN=https://kanban.example.com`.\n- **I see an ephemeral storage warning in the header or logs.**\n  Make sure `-v kanban_data:/var/lib/kanban/data` is attached to your container so PostgreSQL data, attachments, backups, and auto-generated keys survive restarts.\n- **`docker compose up -d` failed in the cloned repository directory.**\n  From a cloned repo root, pass the standalone file explicitly: `docker compose -f deploy/standalone/compose.yaml up -d --wait`.\n\n---\n\n## Next Steps\n\n- **Migrating an existing backlog?** Follow [Importing from Jira, Linear, GitHub Issues, and Plane](Importing-from-Jira-Linear-GitHub-and-Plane).\n- **Connecting AI workflows and QA gates?** Read [Connecting Coding Agents via MCP](Connecting-Coding-Agents-via-MCP) and [Automating Workflows and QA Gates](Automating-Workflows-and-QA-Gates).\n- **Deploying with HTTPS for your whole company?** See [Self-Hosting with Docker, HTTPS Reverse Proxy, and Encrypted Backups](Self-Hosting-Docker-and-Backups).\n"
  },
  {
    "slug": "importing-from-jira-linear-github-and-plane",
    "title": "Importing from Jira, Linear, GitHub Issues, and Plane",
    "category": "guide",
    "track": "Getting Started & Switching",
    "subtrack": "Data Migration",
    "audience": "Enterprise Administrators & Engineering Leads",
    "order": 3,
    "summary": "Bring your backlog, comments, labels, sprints, and attachments into \ud83d\udc4dkanban in minutes with a zero-risk dry-run preview. Messy Atlassian Document Format (ADF) and HTML descriptions convert cleanly into portable Markdown, and every old ticket ID (`JIRA-101`, `ENG-42`, `GH-88`) redirects automatically forever so links in pull requests, commits, and docs never break.",
    "sections": [
      {
        "id": "overview-and-lossless-migration-philosophy",
        "title": "1. Overview and Lossless Migration Philosophy",
        "level": 2
      },
      {
        "id": "what-carries-over-from-each-source",
        "title": "What Carries Over From Each Source",
        "level": 3
      },
      {
        "id": "four-step-self-serve-import-walkthrough",
        "title": "2. Four-Step Self-Serve Import Walkthrough",
        "level": 2
      },
      {
        "id": "setting-by-setting-technical-reference",
        "title": "Setting-by-Setting Technical Reference",
        "level": 3
      },
      {
        "id": "export-recipes-for-jira-linear-github-issues-and-plane",
        "title": "3. Export Recipes for Jira, Linear, GitHub Issues, and Plane",
        "level": 2
      },
      {
        "id": "importing-from-jira-cloud-or-serverdc",
        "title": "Importing from Jira Cloud or Server/DC",
        "level": 3
      },
      {
        "id": "importing-from-linear",
        "title": "Importing from Linear",
        "level": 3
      },
      {
        "id": "importing-from-github-issues",
        "title": "Importing from GitHub Issues",
        "level": 3
      },
      {
        "id": "importing-from-plane",
        "title": "Importing from Plane",
        "level": 3
      },
      {
        "id": "legacy-key-alias-routing-and-http-308-permalinks",
        "title": "4. Legacy Key Alias Routing and HTTP 308 Permalinks",
        "level": 2
      },
      {
        "id": "portable-workspace-bundles-targz",
        "title": "5. Portable Workspace Bundles (.tar.gz)",
        "level": 2
      },
      {
        "id": "production-cutover-checklist-for-large-teams",
        "title": "6. Production Cutover Checklist for Large Teams",
        "level": 2
      }
    ],
    "content": "# Importing from Jira, Linear, GitHub Issues, and Plane\n\nBring your backlog, comments, labels, sprints, and attachments into \ud83d\udc4dkanban in minutes with a zero-risk dry-run preview. Messy Atlassian Document Format (ADF) and HTML descriptions convert cleanly into portable Markdown, and every old ticket ID (`JIRA-101`, `ENG-42`, `GH-88`) redirects automatically forever so links in pull requests, commits, and docs never break.\n\n---\n\n## 1. Overview and Lossless Migration Philosophy\n\nSwitching issue trackers usually fails in three places: rich-text formatting turns into broken HTML, attachments get left behind on external storage, and historical ticket keys in git commits or PR descriptions turn into dead `404` links.\n\n\ud83d\udc4dkanban handles all four platforms in the built-in **Migration Import Studio** (`/admin/imports`) with three guarantees:\n\n1. **Zero-Surprise Dry-Run Preview:** Every import runs Stage 1 inside a database savepoint first (`dry_run=true`) so you can inspect exact counts of tickets to create, update, or leave unchanged before writing a single row.\n2. **Clean Markdown Conversion:** Proprietary Jira Atlassian Document Format (ADF) trees and raw HTML convert automatically into sanitized UTF-8 Markdown (with UTF-16 lone-surrogate rejection and hidden-DOM paste sanitization), while attachments stream safely into local content-addressed storage.\n3. **Permanent Redirects for Old Ticket Keys (`IssueKeyAlias`):** Historical IDs like `JIRA-101`, `ENG-42`, or `GH-88` stay registered permanently so both browsers and API clients still resolve them after cutover.\n\n![Migration Import Studio showing Linear source tab selected alongside Plane, Jira, and GitHub Issues tabs](images/slice4-imports-multi-source-tabs.png)\n\n### What Carries Over From Each Source\n\n| Source Tracker | Export Format | What Imports | Cycles, Labels & Relations | Attachments |\n| :--- | :--- | :--- | :--- | :--- |\n| **Jira Cloud & Server/DC** | JSON export bundle / REST dump | Issues, subtasks, comments, worklogs, links | ADF/HTML converted to Markdown; user mapping | Streamed via SSRF-guarded media shield |\n| **Linear** | Linear JSON or CSV export | Issues, cycles, modules, relations, triage states | Issue relations, blockers, and cycles preserved | Fetched with token authorization |\n| **GitHub Issues** | `gh issue list` or REST JSON | Issues, PR references, milestones, labels | Milestones mapped to Cycles; labels mapped to Project Labels | Downloaded and SHA-256 hashed |\n| **Plane** | Native Plane JSON export bundle | Workspaces, projects, states, issues, cycles, modules, comments, members | 1:1 graph preservation | Media streamed through media shield |\n| **Portable \ud83d\udc4dkanban Bundle** | `.tar.gz` archive | Full workspace entities, docs, pages, stickies, links | Preserves exact relationships and SHA-256 manifest | Included inside verified archive |\n\n---\n\n## 2. Four-Step Self-Serve Import Walkthrough\n\nOpen **Admin -> Migration** (`/admin/imports`) as a server administrator (confirming your AAL2 sudo prompt when asked):\n\n1. **Step 1 - Pick Your Source Tab & Upload Export:** Click **Plane**, **Jira**, **GitHub Issues**, or **Linear**, then drag and drop your export file (or click **Paste Raw JSON** / **Paste Raw JSON/CSV**).\n\n   ![Migration Import Studio Desktop Light view showing Plane export upload dropzone and Target Workspace Slug field](images/slice4-imports-1440x900-light.png)\n\n2. **Step 2 - Choose Target Workspace, Project & User Mapping:** Leave **Target Workspace Slug** blank to import into your active workspace, set a **Target Project Key** (defaults to `JIRA`, `GH`, or `LIN`, or point multiple imports into an existing key such as `KAN` to merge projects), and optionally expand **Advanced Import Options** to map legacy user IDs or emails to local accounts.\n3. **Step 3 - Preview Dry-Run Diff:** Click **Stage 1: Preview Dry-Run Diff** (`dry_run=true`). Review the exact cards for **Issues To Create**, **Issues To Update**, **Issues Unchanged**, and **Sequence Watermark** with zero database mutations.\n\n   ![Stage 1 Dry-Run Simulation Preview showing Issues To Create, Issues To Update, Issues Unchanged, Sequence Watermark, and Stage 2 Execute Live Import button](images/71-plane-migration-dry-run.png)\n\n4. **Step 4 - Execute Live Import:** Click **Stage 2: Execute Live Import** (`dry_run=false`). All records commit inside a single atomic PostgreSQL transaction.\n\n### Setting-by-Setting Technical Reference\n\nEach source tab posts to its dedicated backend endpoint (`POST /api/v1/admin/imports/plane`, `POST /api/v1/admin/imports/jira`, `POST /api/v1/admin/imports/github`, and `POST /api/v1/admin/imports/linear`) with these controls:\n\n1. **Source Bundle Payload (`bundle_data` or `bundle_name`):** The uploaded or pasted JSON/CSV export payload (or staged path under imports storage). Validates expected source schemas, maps workflow states to canonical categories, and normalizes descriptions and comments to CommonMark.\n2. **Target Workspace Slug (`workspace_slug`):** Optional destination workspace slug. Defaults to the caller's active workspace when omitted.\n3. **Target Project Key (`project_key`):** Optional destination prefix (2 to 10 uppercase alphanumeric characters such as `JIRA`, `GH`, `LIN`, or an existing key like `KAN`). Creates the project automatically if missing, or merges into an existing project while preserving every upstream key in `issue_key_aliases`.\n4. **Dry-Run Simulation Toggle (`dry_run`):** When `true`, executes inside a rollback savepoint and returns an `ImportDiffReport` without modifying PostgreSQL. When `false`, commits atomically only after full validation passes.\n5. **Custom User Mapping JSON (`user_map`):** Optional JSON dictionary mapping legacy usernames, emails, or external account IDs to \ud83d\udc4dkanban accounts:\n\n   ```json\n   {\n     \"557058:ba01fb4a-28e4-4a27-a641-752a71d87e0b\": \"alice@example.com\",\n     \"bob.builder@jira.local\": \"bob@example.com\"\n   }\n   ```\n\nThe Migration Import Studio is responsive across desktop light/dark themes, tablet, and mobile viewports so operators can inspect diffs or trigger exports from any screen:\n\n| Plane Source & Dark Theme | Tablet Landscape & Portrait | Mobile Portrait |\n| :---: | :---: | :---: |\n| ![Plane Import Studio](images/49-admin-plane-import-studio.png) ![Migration Import Studio Dark Theme](images/slice4-imports-1440x900-dark.png) | ![Migration Import Studio Tablet Landscape](images/slice4-imports-1024x768-tablet-landscape.png) ![Migration Import Studio Tablet Portrait](images/slice4-imports-768x1024-tablet-portrait.png) | ![Migration Import Studio Mobile Portrait](images/slice4-imports-390x844-mobile-portrait.png) |\n\n---\n\n## 3. Export Recipes for Jira, Linear, GitHub Issues, and Plane\n\n### Importing from Jira Cloud or Server/DC\n\n1. Export your project issues as JSON from Jira (or via Jira REST API search export). Ensure descriptions and comments include Atlassian Document Format (ADF) JSON or HTML.\n2. In `/admin/imports`, select the **Jira** tab and upload or paste the JSON bundle.\n3. Expand **Advanced Import Options** and paste your `user_map` JSON matching Jira account IDs or emails to \ud83d\udc4dkanban user emails or `@handles`.\n4. Run **Stage 1: Preview Dry-Run Diff** to verify ADF-to-Markdown conversion, then click **Stage 2: Execute Live Import**.\n\n### Importing from Linear\n\n1. In Linear, export your workspace data via **Settings -> Workspace -> Export** (JSON or CSV).\n2. In `/admin/imports`, select the **Linear** tab and upload or paste the file.\n3. Set **Target Project Key** (defaults to `LIN`) and supply optional `user_map` overrides.\n4. Run **Stage 1: Preview Dry-Run Diff**, verify cycle and relation counts, then click **Stage 2: Execute Live Import**.\n\n### Importing from GitHub Issues\n\n1. Export all issues (open and closed) with comments, labels, milestones, and assignees in one `gh` CLI command:\n\n   ```bash\n   gh issue list --state all --limit 1000 --json number,title,body,state,labels,milestone,comments,assignees > gh-issues.json\n   ```\n\n2. In `/admin/imports`, select the **GitHub Issues** tab and upload `gh-issues.json`.\n3. Milestones map automatically to Sprint Cycles and GitHub labels map to Project Labels.\n4. Run **Stage 1: Preview Dry-Run Diff**, then click **Stage 2: Execute Live Import**.\n\n### Importing from Plane\n\n1. Generate an export JSON bundle from Plane (**Settings -> Export -> JSON**, or `uv run kanban-ctl import plane dump-db --out-dir <export_dir>` using `PLANE_DATABASE_URL` or a mode `0600` secret file for direct self-hosted exports).\n2. In `/admin/imports`, select the **Plane** tab and upload or paste the export bundle.\n3. Run **Stage 1: Preview Dry-Run Diff**, confirm project/state/cycle counts, then click **Stage 2: Execute Live Import**.\n\n---\n\n## 4. Legacy Key Alias Routing and HTTP 308 Permalinks\n\nOnce your backlog moves to \ud83d\udc4dkanban, tickets receive clean sequential keys under your target project (such as `KAN-1`, `KAN-2`), while every imported legacy key (`JIRA-101`, `ENG-42`, `GH-88`) is saved in `issue_key_aliases`.\n\n- **Browser visits:** Navigating to `/api/v1/issues/JIRA-101` (with `Accept: text/html`) returns `HTTP 308 Permanent Redirect` pointing directly to `/projects/KAN/issues/KAN-1`.\n- **API & MCP clients:** Querying `GET /api/v1/issues/JIRA-101` with `Accept: application/json` returns `200 OK` JSON immediately along with the response header `X-Kanban-Canonical-Key: KAN-1`.\n- **Cross-project merging:** Import two or more legacy projects (`MOBILE` and `API`) into a single \ud83d\udc4dkanban project (`ENG`) by setting **Target Project Key** to `ENG` on each import. Both old prefixes resolve unambiguously to their merged tickets.\n\n<details>\n<summary><strong>Under the Hood: issue_key_aliases Schema & Redirect Flow</strong></summary>\n\n```sql\nCREATE TABLE issue_key_aliases (\n    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),\n    workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,\n    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,\n    issue_id UUID NOT NULL REFERENCES issues(id) ON DELETE CASCADE,\n    legacy_key VARCHAR(64) NOT NULL,\n    source_platform VARCHAR(32) NOT NULL,\n    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),\n    CONSTRAINT uq_issue_key_aliases_legacy_key UNIQUE (workspace_id, legacy_key)\n);\n```\n\n```mermaid\nsequenceDiagram\n    participant Browser as Web Browser (Accept: text/html)\n    participant APIClient as API Client (Accept: application/json)\n    participant API as FastAPI Issue Router (/api/v1/issues/{key})\n    participant DB as PostgreSQL (issues and issue_key_aliases)\n\n    Browser->>API: GET /api/v1/issues/JIRA-101 (Accept: text/html)\n    API->>DB: Query issue_key_aliases ('JIRA-101' -> 'KAN-1')\n    API-->>Browser: HTTP 308 Permanent Redirect (Location: /projects/KAN/issues/KAN-1)\n\n    APIClient->>API: GET /api/v1/issues/JIRA-101 (Accept: application/json)\n    API->>DB: Query issue_key_aliases ('JIRA-101' -> 'KAN-1')\n    API-->>APIClient: HTTP 200 OK (X-Kanban-Canonical-Key: KAN-1, JSON payload)\n```\n\n</details>\n\n---\n\n## 5. Portable Workspace Bundles (`.tar.gz`)\n\nMove or archive complete workspaces between \ud83d\udc4dkanban servers using human-readable `.tar.gz` bundles directly from the **Portable Workspace Export** card at the bottom of `/admin/imports` (or via `POST /api/v1/admin/exports/portable`):\n\n1. Enter **Export Workspace Slug** (leave blank to export your active workspace).\n2. Keep **Scrub secrets and sensitive tokens from markdown** enabled (`scrub: true`) when sharing archives across environments so API keys or high-entropy secrets in prose are redacted before download.\n3. Click **Download Portable Bundle (.tar.gz)**.\n\nEach archive packages four verified artifacts:\n- `entities.jsonl`: Universal spine of issues, stickies, docs, cycles, and modules.\n- `docs/`: Canonical UTF-8 Markdown pages with folder hierarchies intact.\n- `links.jsonl`: Typed cross-entity `object_links`.\n- `manifest.json`: SHA-256 checksums and schema metadata.\n\n---\n\n## 6. Production Cutover Checklist for Large Teams\n\nPlanning a formal weekend switchover for hundreds of users? Follow this seven-step cutover sequence:\n\n1. **Stand up target stack & SSO:** Deploy \ud83d\udc4dkanban, configure your OIDC/LDAP/Passkey login cards in **Admin -> Auth Cards**, and verify migrations with `uv run kanban-ctl db check-migrations`.\n2. **Freeze the legacy tracker:** Switch your old tracker to read-only mode, pause outgoing CI/CD webhooks, and save a timestamped snapshot (`sha256sum -c manifest.sha256`).\n3. **Run Stage 1 Dry-Run & verify counts:** Upload exports per project in `/admin/imports`, review entity counts (`Issues To Create`, `Issues To Update`), and adjust `user_map` until zero unexpected principals remain.\n4. **Execute Stage 2 Live Import:** Run **Stage 2: Execute Live Import** for each project and verify historical keys (`JIRA-101`) redirect via HTTP 308.\n5. **Run the Link Integrity Scan:** Open **Admin -> Diagnostics -> Link Inspector & Purger** (`/admin/link-auditor`), click **Run Integrity Scan**, and confirm zero dangling endpoints or cross-workspace leaks. Optionally run `kanban-ctl cutover verify --bundle-dir <path_to_export_dir> --workspace <slug> --project <key>`.\n\n   ![Invalid Object Link Auditor & Purger in Admin Diagnostics showing integrity metrics and Run Integrity Scan button](images/46-admin-link-auditor.png)\n\n6. **Verify MCP & Realtime health:** Confirm `/mcp/agent`, `/mcp/docs`, and `/mcp/admin` respond cleanly and `/ws` realtime sync passes in Diagnostics.\n7. **Switch DNS & keep a 7-day read-only window:** Point your domain to \ud83d\udc4dkanban. If an unexpected blocker forces a rollback, restore DNS and replay any new edits from the immutable `activity_records` audit ledger.\n"
  },
  {
    "slug": "feature-comparison",
    "title": "Comparing \ud83d\udc4dkanban against the others",
    "category": "informational",
    "track": "Getting Started & Switching",
    "subtrack": "Capability & Cost Matrix",
    "audience": "Technology Evaluators & Leadership",
    "order": 4,
    "summary": "A kanban is just a kanban until you start digging deeper. On the surface, every issue tracker presents identical columns, draggable cards, and basic workflow states. The real architectural divergence begins the moment you inspect paywalled enterprise controls, database-level security invariants, canonical Markdown integrity, multi-agent concurrency primitives, and native agent/MCP execution gates. While commercial SaaS, copyleft boards, and external agent runners lock custom properties, audit logs, Single Sign-On, and AI integrations behind per-seat subscription tiers, 1:1 REST-wrapper MCP schemas, or headless external-tracker daemons, `\ud83d\udc4dkanban` ships a unified, security-first, agent-first platform under a pure Apache-2.0 license. Below is the full 50-feature technical capability matrix comparing `\ud83d\udc4dkanban` directly against legacy trackers, modern boards, and autonomous agent orchestrators, followed by an honest non-goal compatibility and routing guide.",
    "sections": [
      {
        "id": "security-identity-audit-deployment",
        "title": "1. Security, Identity, Audit & Deployment",
        "level": 2
      },
      {
        "id": "agentic-tasks-mcp-ai-workflow-gates",
        "title": "2. Agentic Tasks, MCP, AI & Workflow Gates",
        "level": 2
      },
      {
        "id": "issue-tracker-kanban-board",
        "title": "3. Issue Tracker & Kanban Board",
        "level": 2
      },
      {
        "id": "docs-stickies-markdown-object-graph",
        "title": "4. Docs, Stickies, Markdown & Object Graph",
        "level": 2
      },
      {
        "id": "orchestration-provenance-day-2-operations",
        "title": "5. Orchestration, Provenance & Day-2 Operations",
        "level": 2
      },
      {
        "id": "skeptics-faq-methodology-notes",
        "title": "Skeptic's FAQ & Methodology Notes",
        "level": 2
      },
      {
        "id": "how-were-these-50-capabilities-scored-and-verified",
        "title": "How were these 50 capabilities scored and verified?",
        "level": 3
      },
      {
        "id": "why-does-kanban-exist-origin-upstream-mcp-post-mortem",
        "title": "Why does \ud83d\udc4dkanban exist? (Origin & Upstream MCP Post-Mortem)",
        "level": 3
      },
      {
        "id": "why-does-kanban-show-green-checkmarks-across-sections-1-through-5",
        "title": "Why does \ud83d\udc4dkanban show green checkmarks across Sections 1 through 5?",
        "level": 3
      },
      {
        "id": "can-inline-editor-ai-autocomplete-really-respond-in-under-150ms",
        "title": "Can Inline Editor AI Autocomplete really respond in under 150ms?",
        "level": 3
      },
      {
        "id": "how-can-security-claims-like-force-rls-and-zero-telemetry-be-verified-instead-of-trusted",
        "title": "How can security claims like FORCE RLS and zero telemetry be verified instead of trusted?",
        "level": 3
      },
      {
        "id": "when-kanban-is-not-the-right-fit-intentional-non-goals",
        "title": "6. When \ud83d\udc4dkanban Is Not the Right Fit (Intentional Non-Goals)",
        "level": 2
      }
    ],
    "content": "# Comparing \ud83d\udc4dkanban against the others\n\nA kanban is just a kanban until you start digging deeper. On the surface, every issue tracker presents identical columns, draggable cards, and basic workflow states. The real architectural divergence begins the moment you inspect paywalled enterprise controls, database-level security invariants, canonical Markdown integrity, multi-agent concurrency primitives, and native agent/MCP execution gates. While commercial SaaS, copyleft boards, and external agent runners lock custom properties, audit logs, Single Sign-On, and AI integrations behind per-seat subscription tiers, 1:1 REST-wrapper MCP schemas, or headless external-tracker daemons, `\ud83d\udc4dkanban` ships a unified, security-first, agent-first platform under a pure Apache-2.0 license. Below is the full 50-feature technical capability matrix comparing `\ud83d\udc4dkanban` directly against legacy trackers, modern boards, and autonomous agent orchestrators, followed by an honest non-goal compatibility and routing guide.\n\n**Edition & Verification Date:** 2026-12-26\n\n**Legend**\n\n* `\u2705` **Included:** Built into the core product (free in FOSS/free tiers, or included in the entry commercial plan when no free tier exists).\n* `\u26a0\ufe0f` **Partial / Limited Scope:** Basic, single-node, preview, or conditional subset is included with no commercial paywall; full enforcement, scale, or feature completeness is absent.\n* `\ud83d\udd10` **Paywall-Capped:** Included in the free or entry tier with user, quota, repo-visibility, or open-core limits; full scale or self-hosted/team governance is locked behind a paid tier.\n* `\ud83c\udd93\ud83d\udd0c` **Free Extension:** Free via a separate official plugin, external MCP server package, or external CLI harness.\n* `\ud83d\udcb0` **Paid Tier:** Locked behind higher per-seat subscription tiers (Pro, Business, Premium, or Enterprise).\n* `\ud83d\udcb8` **Extra Cost:** Separate paid product, paid Marketplace add-on, or metered credit/runner billing.\n* `\u274c` **None:** Unsupported.\n\n---\n\n## 1. Security, Identity, Audit & Deployment\n\n| Feature | \ud83d\udc4dkanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n| Permissive FOSS License | \u2705 | \u274c | \u274c | \u274c | \u2705 | \u2705 | \u274c | \u274c |\n| On-Prem Multi-Container | \u2705 | \u274c | \u2705 | \ud83d\udcb0 | \u26a0\ufe0f | \u274c | \u274c | \ud83d\udcb0 |\n| Single-Container Run | \u2705 | \u274c | \u274c | \u274c | \u2705 | \u274c | \u274c | \u274c |\n| Active Directory / LDAP | \u2705 | \ud83d\udcb8 | \ud83d\udcb0 | \ud83d\udcb0 | \u274c | \u274c | \ud83d\udcb8 | \u2705 |\n| OIDC | \u2705 | \ud83d\udcb8 | \ud83d\udcb0 | \ud83d\udcb0 | \u274c | \u274c | \ud83d\udcb8 | \u2705 |\n| Passkeys & Break-Glass | \u2705 | \u26a0\ufe0f | \ud83d\udcb0 | \u26a0\ufe0f | \u274c | \u274c | \ud83d\udcb0 | \ud83d\udcb0 |\n| Object RBAC & Explicit DENY | \u2705 | \ud83d\udcb0 | \ud83d\udcb0 | \ud83d\udcb0 | \u274c | \u274c | \u2705 | \u2705 |\n| Workspace/Issue/Field RBAC | \u2705 | \ud83d\udcb8 | \u274c | \u274c | \u274c | \u274c | \ud83d\udcb0 | \u2705 |\n| Shared-With Pill & DB RLS | \u2705 | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c |\n| Workspace Audit Logs | \u2705 | \ud83d\udcb0 | \ud83d\udcb0 | \ud83d\udcb0 | \u274c | \u274c | \ud83d\udcb0 | \u2705 |\n\nVibe Kanban and OpenAI Symphony are permissive `Apache-2.0` (`\u2705`): Vibe Kanban runs as a single-user local CLI/container (`\u2705`) and ships a separate `crates/remote` Postgres + ElectricSQL Docker Compose stack (`\u26a0\ufe0f`, configured with `ELECTRIC_INSECURE: true` and minimal GitHub/Google OAuth or shared-password admin auth), whereas OpenAI Symphony is documented as an engineering preview for trusted environments that runs as a host Elixir/OTP daemon or Burrito binary rather than OCI containers (`\u274c`), executes repo-local `WORKFLOW.md` hooks via `bash -lc`, omits multi-tenant auth/OIDC/LDAP/Passkeys/RBAC (`\u274c`), and keeps no persistent database or immutable audit ledger (`\u274c`). Plane supports multi-container self-hosting (`\u2705`), though its evaluation-only `plane-aio` image bundles stateless app processes that still require four external stateful services (`PostgreSQL`, `Redis`, `RabbitMQ`, and `S3/MinIO` -> `\u274c` on `Single-Container Run`). For enterprise identity, commercial vendors lock directory access and Single Sign-On behind steep paywalls: Jira requires Atlassian Guard ($3.00-$4.35/user/month) or separate Crowd/Data Center licenses for SAML/OIDC and directory sync (`\ud83d\udcb8`), while offering personal account passkeys without admin break-glass triggers (`\u26a0\ufe0f`) and product-level audit logs on paid plans (`\ud83d\udcb0`); Plane gates OIDC, SAML, and direct LDAP/Active Directory group sync behind paid commercial and Enterprise Grid plans (`\ud83d\udcb0`); GitHub restricts SAML/OIDC SSO and direct on-prem LDAP authentication to GitHub Enterprise (`\ud83d\udcb0`) while allowing personal passkeys without enterprise break-glass triggers (`\u26a0\ufe0f`); Businessmap requires a paid modular SSO add-on or custom Enterprise contract (`\ud83d\udcb8`); and only Codebeamer includes built-in direct LDAP/Active Directory bind and native OIDC Authorization Code support in its base platform (`\u2705`). Furthermore, only Codebeamer ships native per-field tracker RBAC (`\u2705`), while none of the seven enforces PostgreSQL Row-Level Security with a ubiquitous per-object `shared_with` pill (`\u274c`). **`\ud83d\udc4dkanban`** is 100% permissive `Apache-2.0` (`\u2705`) in its turnkey standalone (`docker run`) embedded-PG16 container (`\u2705`) and in the 5-network multi-container Docker Compose stack with out-of-process `mcp-server`, `script-sandbox` IPC over an isolated internal network, and `*_FILE` secret DSN wiring (`On-Prem Multi-Container` `\u2705`), shipping direct native `LDAPS`/`StartTLS` protocol bind with RFC 4515 escaping and directory group mapping alongside Multi-Card `OIDC`/`OAuth 2.0` with PKCE `S256` and JWKS claim validation, WebAuthn Passkeys with break-glass triggers and hardware MFA step-up enforcement (`AAL2`), 7-tier Object RBAC with explicit `DENY` ACLs, PostgreSQL 16 `FORCE ROW LEVEL SECURITY` surfaced via the `\ud83d\udee1\ufe0f` Shared-With Header Pill, an immutable SHA-256 hash-chained audit ledger, granular 30-permission Workspace, Issue, and Field-level RBAC across custom multi-role user labels, HKDF-HMAC internal service authentication, and monotonic `CredentialBoundary` capability bitmasks and CIDR whitelisting across REST, RLS, and MCP (`\u2705`).\n\n---\n\n## 2. Agentic Tasks, MCP, AI & Workflow Gates\n\n| Feature | \ud83d\udc4dkanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n| MCP Server | \u2705 | \ud83c\udd93\ud83d\udd0c | \ud83d\udd10 | \ud83c\udd93\ud83d\udd0c | \u2705 | \u274c | \u2705 | \u26a0\ufe0f |\n| Low-Token Scoped MCP | \u2705 | \u274c | \u274c | \u26a0\ufe0f | \u26a0\ufe0f | \u274c | \u274c | \u274c |\n| 2-Stage MCP Delete Gate | \u2705 | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c |\n| /llms.txt & Skills Discovery | \u2705 | \u26a0\ufe0f | \ud83d\udd10 | \ud83c\udd93\ud83d\udd0c | \u26a0\ufe0f | \u26a0\ufe0f | \u26a0\ufe0f | \u274c |\n| Cloud AI Integration | \u2705 | \ud83d\udcb0 | \ud83d\udcb8 | \ud83d\udd10 | \ud83d\udcb8 | \ud83d\udcb8 | \u2705 | \ud83d\udcb8 |\n| Air-Gap Local Ollama | \u2705 | \u274c | \u274c | \u274c | \ud83c\udd93\ud83d\udd0c | \ud83c\udd93\ud83d\udd0c | \u274c | \u274c |\n| Inline Editor AI Autocomplete | \u2705 | \ud83d\udcb8 | \ud83d\udcb0 | \ud83d\udcb8 | \u274c | \u274c | \u274c | \u274c |\n| Sync Transition Gates | \u2705 | \ud83d\udd10 | \ud83d\udcb0 | \u274c | \u274c | \u274c | \u2705 | \u2705 |\n| Async :ro Repo Gate | \u2705 | \u274c | \u274c | \ud83d\udcb8 | \u274c | \u274c | \u274c | \u274c |\n\nBusinessmap includes a native OAuth Remote MCP server in its entry Standard plan `AI Tools` (`\u2705`), Codebeamer announced a read-only `Codebeamer AI MCP Server` preview on December 1, 2026 under its paid Codebeamer AI add-on (`\u26a0\ufe0f`), Vibe Kanban bundles `--mcp` directly (`\u2705` with partial `--mode orchestrator` scoping `\u26a0\ufe0f`), and Jira and GitHub ship MCP through separate external connectors or packages (`\ud83c\udd93\ud83d\udd0c`) that expose broad JSON schemas rather than low-token YAML intent surfaces (GitHub's `github-mcp-server` supports `--toolsets` filtering `\u26a0\ufe0f`). Plane moved `plane-mcp-server` into a private closed-source repository on December 18, 2026 (`makeplane/plane-mcp-server#316` / `#324`), shipping prebuilt `plane-mcp-server` wheels to PyPI (`~30-33` action-dispatch tools) and hosting OAuth MCP at `mcp.plane.so` for Plane Cloud (`\ud83d\udd10`): self-hosted OAuth MCP app registration and bundled `/mcp` deployment require closed-source Plane Commercial Edition (self-hosted AGPLv3 Community Edition lacks OAuth app registration, forcing local `stdio` PAT mode where multiple `/api/v1/` endpoints and PQL filters `404` or silently no-op against CE), while native Plane AI, AI Credits (`0` on Free, `500/seat` on Pro, `1,000/seat` on Business), and native AI Agents require paid subscriptions (`\ud83d\udcb0` / `\ud83d\udcb8`). OpenAI Symphony does not expose an MCP server (`\u274c`): it drives a `codex app-server` subprocess over stdio JSON-RPC (relying on metered OpenAI/Codex billing `\ud83d\udcb8` or external `codex --oss` Ollama configuration `\ud83c\udd93\ud83d\udd0c`), passes through raw host-authenticated tracker tools (`linear_graphql`, `github_api`, `asana_api`) without project-boundary scoping or 2-stage delete gates (`\u274c`), and runs read-write workspace clones (`approval_policy: never`, `networkAccess: true`). On AI authoring, Atlassian Rovo (`\ud83d\udcb0` bundled into paid Cloud tiers with pooled monthly Rovo credits and `\ud83d\udcb8` metered credit overages, excluded on Free), Plane AI (`\ud83d\udcb0` / `\ud83d\udcb8`, excluded on Free and AGPLv3 CE), and GitHub Copilot (`\ud83d\udd10` free tier cap / `\ud83d\udcb8` paid) fairly offer prompt-driven generation, summaries, and chat assistance (with Copilot also providing inline IDE autocomplete), whereas **`\ud83d\udc4dkanban`** delivers built-in BYOK inline editor ghost-text autocomplete (Sparkle) directly inside ticket, sticky, comment, and doc editors with `<20ms` server-side RLS context assembly (`18ms` `READ ONLY` query) followed by provider-dependent streaming LLM generation (`1,500ms` cloud default, `3,000ms` local Ollama default with `think: false` and `num_ctx: 4096`). For machine-readable discovery and skills, GitHub ships the `gh skill` CLI (`v2.90.0`) alongside `docs.github.com/llms.txt` (`\ud83c\udd93\ud83d\udd0c`), while Jira (`atlassian.com/llms.txt`), Vibe Kanban (`vibekanban.com/docs/llms.txt`), OpenAI Symphony (repo-local `.codex/skills/`), and Businessmap (`businessmap.io/llms.txt`) publish vendor-hosted `llms.txt` or repo-skill subsets without per-instance signed catalogs (`\u26a0\ufe0f`), Plane pairs vendor-hosted `llms.txt` and `.well-known/agent-card.json` / `mcp.json` manifests with Pro-gated AI Skills (`\ud83d\udd10`), and Codebeamer omits both (`\u274c`). On synchronous workflow gates, Jira includes built-in blocking workflow validators (Field Required, Regex, Date, Parent, and Permission checks) on Free and Standard with a 10-user Free cap while custom expression or script validators require Forge `jira:workflowValidator` apps or paid ScriptRunner/JMWE (`\ud83d\udd10`), and Businessmap includes synchronous Arrival/Departure Rules and Exit Criteria in Standard (`\u2705`, whereas event-driven Business Rules automation is an add-on `\ud83d\udcb8`), alongside Codebeamer (`\u2705`). None of the other seven holds Kanban transitions in a non-blocking provisional gate while an agent forensically audits a read-only repository mount (`\u274c`) - GitHub only runs metered or capped post-event Actions or Copilot checks (`\ud83d\udcb8`). **`\ud83d\udc4dkanban`** ships three built-in intent-scoped MCP surfaces (`/mcp/agent` with 9 tools under `<= 2,450` estimated schema tokens `[chars/4]`, `/mcp/docs` with 3 tools under `<= 1,350` estimated schema tokens, and 12 isolated `/mcp/admin` governance tools, with configurable `summary`/`standard`/`full` compact YAML detail tiers cutting response payloads `>=78%` and 2-stage `request_delete` -> `execute_delete` confirmation), vendor-neutral BYOK Cloud AI (`openai`, `gemini`) and native air-gapped `ollama`, per-instance `GET /llms.txt`, `/llms-full.txt`, `/llms-skills/{slug}.md`, and `/api/v1/system/skills` with SHA-256 content checksums, `<25ms` synchronous Wasm transition validators, and two-phase non-blocking async agent transition gates (`\u23f3\ud83e\udd16` -> `\u2705\ud83e\udd16`/`\ud83d\uded1\ud83e\udd16`) over `:ro` repository mounts (`\u2705`). In addition, `\ud83d\udc4dkanban` delivers cached `summary` detail-tier responses for `<50ms` first-token agent reads and dedicated per-issue agent workpad slots with rework circuit breakers.\n\n---\n\n## 3. Issue Tracker & Kanban Board\n\n| Feature | \ud83d\udc4dkanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n| Free Forever Tier | \u2705 | \ud83d\udd10 | \u2705 | \u2705 | \u2705 | \u2705 | \u274c | \u274c |\n| Issue Tracker | \u2705 | \ud83d\udd10 | \u2705 | \u2705 | \u26a0\ufe0f | \u274c | \u2705 | \u2705 |\n| Kanban Board | \u2705 | \ud83d\udd10 | \u2705 | \u2705 | \u26a0\ufe0f | \u274c | \u2705 | \u2705 |\n| Five Native Views | \u2705 | \ud83d\udd10 | \u2705 | \u26a0\ufe0f | \u274c | \u274c | \u2705 | \u2705 |\n| 2D Swimlanes & Hard WIP | \u2705 | \u26a0\ufe0f | \u26a0\ufe0f | \u26a0\ufe0f | \u274c | \u274c | \u2705 | \u2705 |\n| Cycles & Hidden Modules | \u2705 | \ud83d\udd10 | \u2705 | \u26a0\ufe0f | \u274c | \u274c | \u274c | \u2705 |\n| Sub-Issue DAG & Links | \u2705 | \ud83d\udd10 | \ud83d\udd10 | \u2705 | \u26a0\ufe0f | \u274c | \u2705 | \u2705 |\n| Custom Properties | \u2705 | \u2705 | \ud83d\udcb0 | \u2705 | \u274c | \u274c | \u2705 | \u2705 |\n| Free-Text Assignee Tag | \u2705 | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c |\n| Audited Creator Override | \u2705 | \ud83d\udcb0 | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c |\n| Rule-Gated Archive | \u2705 | \ud83d\udcb0 | \u2705 | \u2705 | \u274c | \u274c | \u2705 | \u2705 |\n| Blast-Radius Soft Delete | \u2705 | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c |\n| Sandboxed Script Fields | \u2705 | \ud83d\udcb8 | \u274c | \u274c | \u274c | \u274c | \u274c | \u26a0\ufe0f |\n\nOpenAI Symphony is free `Apache-2.0` software (`\u2705`), but it is a headless polling orchestrator and Phoenix LiveView run monitor rather than an issue tracker or Kanban board - requiring an external system of record such as Linear, GitHub Issues, Jira Cloud, Asana, or GitLab (`\u274c` across both Issue Tracker and Kanban Board rows, as well as view, hierarchy, property, and lifecycle rows). In team environments, an **Issue Tracker** serves as the persistent multi-user transactional system of record (managing deterministic keys, lifecycles, states, priorities, types, links, and audit history), whereas a **Kanban Board** provides the interactive visual drag-and-drop workflow surface (columns, cards, WIP constraints, and stage velocity). Jira caps both its issue tracker and boards at 10 users on Free (`\ud83d\udd10`), gates cross-project Gantt plans, deep hierarchies, and archiving behind Premium (`\ud83d\udcb0`), provides swimlanes with soft visual WIP warnings rather than hard-blocking WIP enforcement (`\u26a0\ufe0f`), and requires paid Marketplace apps like ScriptRunner for scripted fields (`\ud83d\udcb8`). Plane Free and AGPLv3 CE include persistent issue tracking, board views, and all five native layouts (`List`, `Board`, `Calendar`, `Spreadsheet`, `Gantt` `\u2705`) while gating custom properties behind paid tiers (`\ud83d\udcb0`), sub-issue custom types/hierarchies behind paid plans (`\ud83d\udd10`), and omitting hard-blocking WIP limits (`\u26a0\ufe0f`). GitHub includes persistent issues and boards (`\u2705`) while offering 3 views (Table, Board, Roadmap) without Calendar views or hard-blocking WIP limits (`\u26a0\ufe0f`). Following Bloop's April 10, 2026 shutdown notice and May 2026 hosted cloud wind-down, Vibe Kanban `v0.1.44` (PR `#3387`) and `v0.1.47` (PR `#3516`) removed local Kanban boards and issue tracking from standalone `npx vibe-kanban` unless linked via `VK_SHARED_API_BASE` to a self-hosted `crates/remote` stack (`\u26a0\ufe0f`). Businessmap and Codebeamer provide robust issue systems, Kanban boards, and five native views (`\u2705`), though neither offers a free tier (`\u274c`), and Codebeamer ships declarative read-only JBoss EL / UEL computed formula fields natively while running custom Java extensions unsandboxed in the host JVM (`\u26a0\ufe0f`). **`\ud83d\udc4dkanban`** unifies both the persistent multi-user Issue Tracker and visual Kanban Board in its free `Apache-2.0` core (`\u2705`), shipping all five native views (`List`, `Board`, `Table`, `Calendar`, `Timeline`), 2D swimlanes with hard WIP limits, cycle-checked DAG hierarchies, hybrid principal + free-text `\ud83c\udff7\ufe0f` assignee tags, audited `\ud83d\udd04` creator overrides, blast-radius soft delete, and in-process Wasmtime and host-probed `nsjail` sandboxed script fields (`\u2705`). `\ud83d\udc4dkanban` also includes the Master-Detail Issue Navigator, Searchable State Filter Popovers with Active/All/None presets and cookie persistence, recipient-scoped realtime WS/SSE notifications with multi-tab synchronization, deterministic build version metadata `0.{release}.{commits}` with commit verification, and the Unified Admin Diagnostics & Link Inspector Studio at `/admin/diagnostics`.\n\n---\n\n## 4. Docs, Stickies, Markdown & Object Graph\n\n| Feature | \ud83d\udc4dkanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n| Project Docs / Wiki | \u2705 | \ud83d\udd10 | \ud83d\udd10 | \ud83d\udd10 | \u274c | \u274c | \u2705 | \u2705 |\n| Project Stickies | \u2705 | \ud83d\udd10 | \u2705 | \u274c | \u274c | \u274c | \u2705 | \u274c |\n| Smart Sticky -> Doc Promo | \u2705 | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c |\n| Canonical Markdown DB | \u2705 | \u274c | \u274c | \u2705 | \u2705 | \u274c | \u274c | \u274c |\n| Paste-Injection Pruner | \u2705 | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c |\n| Mermaid, Safe SVG & Proxy | \u2705 | \ud83d\udcb8 | \u274c | \u2705 | \u274c | \u274c | \u274c | \u274c |\n| Broken/ACL Link Auditor | \u2705 | \ud83d\udcb8 | \u274c | \u274c | \u274c | \u274c | \u274c | \u26a0\ufe0f |\n| Synaptic Hybrid Vector Search | \u2705 | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c |\n\nJira splits Docs and Stickies into the separate Confluence Cloud product, which offers a Free tier up to 10 users with unlimited pages and 3 active whiteboards per user without custom page or board permissions, and per-seat billing (`\ud83d\udcb8`) above 10 users (`\ud83d\udd10`), symmetric with GitHub restricting private-repo Wikis to paid plans (`\ud83d\udd10`) and Plane gating full team Wiki spaces (`\ud83d\udd10`). Businessmap includes native hierarchical Docs attachable to boards and cards alongside board stickies in its entry Standard plan (`\u2705`, storing rich HTML rather than canonical Markdown `\u274c`), Codebeamer includes native hierarchical document management (`\u2705`), and OpenAI Symphony is database-less - reading only a repo-local `WORKFLOW.md` YAML + Liquid prompt template with no Docs, Stickies, Markdown persistence DB, diagram pipeline, link auditor, or search index (`\u274c`). Across all seven competitor platforms, search remains limited to keyword text matching or requires external cloud-egress AI subscriptions (such as Atlassian Rovo, bundled into paid Cloud tiers with metered Rovo credit pools); none of the seven provides zero-egress local vector search or entity-graph activation spreading (`\u274c`). Only **`\ud83d\udc4dkanban`**, GitHub, and Vibe Kanban store pure Markdown records natively (`\u2705`), and only Codebeamer flags \"suspected\" upstream links manually without automated graph purging (`\u26a0\ufe0f`). **`\ud83d\udc4dkanban`** unifies `ltree` hierarchical Docs and Project Overview Stickies with 1-click ACL-preserving Sticky-to-Doc promotion (`\ud83d\udca1\ud83d\udcc4`), auto-converts pasted HTML/Rich Text into 100% canonical UTF-8 Markdown while pruning hidden-DOM paste-injection and UTF-16 lone surrogates, renders Web Worker Mermaid diagrams and `nh3`-scrubbed SVGs through an SSRF-guarded media proxy, and runs an automated 6-reason Object Link Auditor & Purger (`\u2705`). Furthermore, **`\ud83d\udc4dkanban`** delivers native `Synaptic Hybrid Vector Search` featuring zero-egress SHA-256-pinned local `bge-small-en-v1.5-int8` ONNX embeddings, `pgvector` HNSW index acceleration with `hnsw.iterative_scan`, Reciprocal Rank Fusion (RRF) combining vector and lexical rankings, and 2-hop RLS-governed activation spreading across typed `object_links` (`\u2705`). Strict Markdown-only prose persistence guarantees UTF-16 lone-surrogate rejection (`INVALID_UTF8_SURROGATE`) and DOM paste-jacking pruning across all ticket prose and document nodes.\n\n---\n\n## 5. Orchestration, Provenance & Day-2 Operations\n\n| Feature | \ud83d\udc4dkanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n| Atomic Agent Lease & Fencing | \u2705 | \u274c | \u274c | \u274c | \u26a0\ufe0f | \u26a0\ufe0f | \u274c | \u274c |\n| Provenance & Blast-Radius Gate | \u2705 | \u274c | \u274c | \u26a0\ufe0f | \u274c | \u274c | \u274c | \u274c |\n| Dedicated Agent Workpad Slot | \u2705 | \u274c | \u274c | \u274c | \u26a0\ufe0f | \ud83c\udd93\ud83d\udd0c | \u274c | \u274c |\n| Pre-Write Secret Redaction | \u2705 | \ud83d\udcb8 | \u274c | \ud83d\udd10 | \u274c | \u274c | \u274c | \u274c |\n| Crypto-Shredded Audit Chain | \u2705 | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c | \u274c |\n| Ephemeral OIDC Agent Auth | \u2705 | \ud83d\udcb0 | \u274c | \u2705 | \u274c | \u274c | \u274c | \ud83d\udcb0 |\n| Git Worktree / PR & Sig Gate | \u2705 | \ud83c\udd93\ud83d\udd0c | \ud83c\udd93\ud83d\udd0c | \u2705 | \u2705 | \ud83c\udd93\ud83d\udd0c | \ud83c\udd93\ud83d\udd0c | \u2705 |\n| Idempotent Import & Full Export | \u2705 | \u26a0\ufe0f | \u26a0\ufe0f | \u2705 | \u274c | \u274c | \ud83d\udcb0 | \u2705 |\n| Deterministic JSON/Unix CLI | \u2705 | \ud83c\udd93\ud83d\udd0c | \u274c | \u2705 | \u274c | \u274c | \u274c | \u274c |\n| Native CFD, Lead & Aging WIP | \u2705 | \u26a0\ufe0f | \ud83d\udcb0 | \ud83d\udd10 | \u274c | \u274c | \u2705 | \u26a0\ufe0f |\n\nOpenAI Symphony tracks single-daemon claims in volatile memory (`\u26a0\ufe0f`) and relies on external `WORKFLOW.md` comment scraping (`\ud83c\udd93\ud83d\udd0c`) with no Unix board CLI (`\u274c`), Vibe Kanban coordinates local single-node agent sessions and worktrees without multi-host database fencing (`\u26a0\ufe0f`), GitHub gates private-repo secret push-protection and historical Project Insights charts behind paid plans (`\ud83d\udd10`), Businessmap leads on native Lean flow analytics (`\u2705`), and Codebeamer enforces ALM commit/release traceability (`\u2705`) while offering CFD/metrics without native Aging WIP or Monte Carlo forecasting (`\u26a0\ufe0f`). **`\ud83d\udc4dkanban`** ships all ten Day-2 enterprise and fleet-scale capabilities directly in its free `Apache-2.0` core (`\u2705`): `Atomic Agent Lease & Fencing` via PostgreSQL `issue_leases` and monotonic `fencing_token` CAS; `Provenance & Blast-Radius Gate` via provenance trust tiers, CSPRNG delimiter spotlighting, and static PostgreSQL RLS `CredentialBoundary` capability/project scoping (replacing session-wide read-taint to contain unauthorized cross-project or secret exfiltration without preventing an LLM from acting within its granted write scope, whereas external `github-mcp-server` provides best-effort content sanitization and opt-in public-repo `--lockdown-mode` `\u26a0\ufe0f`); `Dedicated Agent Workpad Slot` via silent per-issue `issue_workpads` and rework-loop circuit breakers; `Pre-Write Secret Redaction` via synchronous pre-persistence Shannon-entropy secret push-protection; `Crypto-Shredded Audit Chain` via envelope-encrypted `activity_record_keys`; `Ephemeral OIDC Agent Auth` via RFC 8693 headless workload OIDC token exchange; `Git Worktree / PR & Sig Gate` via SSRF-hardened SCM webhooks and `SSH`/`GPG`/`Sigstore` & SLSA attestation gates; `Idempotent Import & Full Export` via idempotent SHA-256 Jira/GitHub/Linear/Plane Markdown and metadata importers with legacy key-alias redirects (with Jira ADF smart-link/card URL preservation tracked separately), CSV/AES-256 ZIP export, and deterministic `JSONL` + `.md` archives (whereas Jira and Plane provide non-idempotent CSV/JSON import and export subsets `\u26a0\ufe0f`); `Deterministic JSON/Unix CLI` via schema-driven `kanban-ctl` and `kanban-cli --filter ... --json` with `hnsw.iterative_scan` RLS vector recall; and `Native CFD, Lead & Aging WIP` via native CFD, Aging WIP, Cycle/Lead Time `p50`/`p85`/`p95` scatterplots, 10,000-iteration Monte Carlo forecasting, and Jinja2 multi-format compliance reporting.\n\n---\n\n## Skeptic's FAQ & Methodology Notes\n\n### How were these 50 capabilities scored and verified?\n- **Public Documentation & Entry-Tier Rule:** Every column reflects publicly documented capabilities across official pricing tiers, security docs, and open-source repositories. For freemium products (Jira Cloud, Plane, GitHub), `\u2705` indicates inclusion in the free or open-source core tier, `\u26a0\ufe0f` marks technically partial, single-node, preview, or conditional capabilities where no commercial paywall unlocks full completeness, `\ud83d\udd10` marks features present in the free or entry tier with user, quota, repo-visibility, or open-core limits where a paid tier/edition unlocks full scale or team governance, `\ud83d\udcb0` marks features gated behind paid per-seat plans, and `\ud83d\udcb8` marks separate paid products, Marketplace apps, or metered credit billing. Pure permissive `Apache-2.0` FOSS competitors (`\ud83d\udc4dkanban`, `Vibe Kanban`, `OpenAI Symphony`) never carry `\ud83d\udd10` or `\ud83d\udcb0` (since no commercial paywall unlocks missing capabilities; partial or single-node capabilities use `\u26a0\ufe0f` or `\u274c`). For commercial-only platforms with no free tier (Businessmap, Codebeamer), `\u2705` indicates inclusion in the entry commercial plan.\n- **Fair Credit for Competitor AI & Tooling:** Atlassian Rovo (`\ud83d\udcb0` bundled into paid Cloud tiers with pooled monthly credits + `\ud83d\udcb8` metered credit overages, excluded on Free), Plane AI (`\ud83d\udcb0` / `\ud83d\udcb8`), Linear AI (summarized in [`README.md`](https://github.com/ThumbsUp-HQ/kanban/blob/main/README.md)), and GitHub Copilot (`\ud83d\udd10` capped Free / `\ud83d\udcb8` paid) all ship real AI prompt, summary, triage, or chat assistance, and GitHub Copilot offers inline IDE autocomplete. The `Inline Editor AI Autocomplete` row distinguishes web editor ghost-text fill-in-the-middle completion using your own BYOK/local model from modal prompt/chat assistants.\n- **Linear & Other Trackers:** The [`README.md`](https://github.com/ThumbsUp-HQ/kanban/blob/main/README.md) summary matrix compares `\ud83d\udc4dkanban` directly against Jira Cloud, Linear, Plane, GitHub Projects + Issues, and Vibe Kanban; this extended 9-column matrix additionally evaluates headless/enterprise orchestrators and ALM suites (OpenAI Symphony, Businessmap, Codebeamer).\n\n### Why does \ud83d\udc4dkanban exist? (Origin & Upstream MCP Post-Mortem)\n- `\ud83d\udc4dkanban` exists directly because upstream attempts to solve agent context collapse inside Plane's MCP ecosystem were repeatedly sidelined and ultimately closed out when Plane took its MCP server private:\n  1. **March-September 2026 (`makeplane/plane-mcp-server#87` & `PR #99`):** Detailed architectural proposals and empirical A/B benchmarks (`#87`) alongside a working non-breaking 7-tool intent-driven `/agent` implementation (`PR #99`) showed how 1:1 REST-wrapper tools burned context and broke on self-hosted Community Edition. After sitting open for nearly five months, `#99` and `#87` were closed without merging in favor of a `~23k`-token 30-tool `action`-multiplexer consolidation that omitted `begin_work`/`complete_work` workflow macros, `summary`/`standard`/`full` detail tiers, compact YAML formatting, and 2-stage delete gates.\n  2. **November-December 2026 (`makeplane/plane-mcp-server#268` & `#324`):** A second non-breaking contribution (`PR #268`, preserving 100% byte-for-byte backwards compatibility on all 30 admin tools while adding scoped `/mcp/agent` and `/mcp/docs` surfaces cutting initial tool discovery by `89.1%` from `69.8 KB` to `7.6 KB`) went unreviewed until December 18, 2026, when Plane deleted the MCP server source from GitHub (`PR #316`), moved `plane-mcp-server` development into a private closed-source repository (`#324`), and bulk-closed open community PRs (`#268`, `#265`).\n  3. **Open-Core Split & Paid Agent/MCP Boundaries:** Plane operates a split open-core model (`AGPLv3` Community Edition vs. closed-source Commercial and Airgapped Editions). While prebuilt `plane-mcp-server` binaries remain published to PyPI and `mcp.plane.so` serves Plane Cloud, self-hosted OAuth MCP (`Build your own` OAuth app registration and bundled `/mcp` service hosting) is restricted to closed-source Commercial Edition, leaving self-hosted `AGPLv3` Community Edition limited to local `stdio` PAT mode where multiple `/api/v1/` routes (`dependencies`, `pages`, `work-items/count`, `work-item-types`, and PQL filters) are absent or `404` (`makeplane/plane#10135`, `plane-mcp-server#171`). Meanwhile, native Plane AI, monthly AI Credits, and native AI Agents are completely excluded from Free and Community Edition, requiring paid Pro (`$6/seat/mo`), Business (`$13/seat/mo`), or Enterprise Grid subscriptions.\n- Rather than depending on a partially open-source tracker whose MCP server is closed-source and whose agent/OAuth-MCP stack is tied to commercial tiers, `\ud83d\udc4dkanban` was built from scratch under permissive **`Apache-2.0`** so every multi-surface MCP endpoint (`/mcp/agent`, `/mcp/docs`, `/mcp/admin`), OAuth 2.1 + PKCE flow, BYOK/air-gapped local LLM provider, and read-only repo gate ships free and 100% open-source forever.\n\n### Why does \ud83d\udc4dkanban show green checkmarks across Sections 1 through 5?\n- Sections 1-5 specifically measure the five architectural requirements `\ud83d\udc4dkanban` was engineered to unify: database-enforced tenant isolation (`FORCE RLS`), low-token isolated MCP surfaces, multi-view Kanban + Issue tracking, canonical Markdown knowledge with paste-injection hygiene, and Day-2 agent orchestration. Note on deployment topology: standalone PG16 (`docker run`) runs all services (`kanban-api`, `/mcp/*`, `OutboxRelay`, `GateWorkerRunner`, and Wasmtime) turnkey in-process (`\u2705`), and the 5-network multi-container Docker Compose stack also scores `\u2705`: `mcp-server` runs out-of-process on `app_net` only, authenticating to `kanban-api` with a role-bound internal HMAC and verifying OAuth access tokens against the public JWKS without ever holding `MASTER_KEK`; `script-sandbox` is reached over a dedicated `internal: true` network with fail-closed `503` semantics; database, keyring, and Valkey credentials are loaded from Docker secret files; and the Caddy edge blocks `/api/v1/internal/*` with `404`.\n- To avoid one-sided marketing claims, **Section 6** immediately below documents seven entire product domains where `\ud83d\udc4dkanban` intentionally scores `\u274c` and recommends pairing or choosing dedicated alternatives instead.\n\n### Can Inline Editor AI Autocomplete really respond in under 150ms?\n- **No real remote or local LLM guarantees <150ms end-to-end generation on every hardware setup.** The `<20ms` number applies strictly to `\ud83d\udc4dkanban`'s server-side permission-filtered context retrieval (`app_rls_reader` with an `18ms` `statement_timeout`) and secret scrubbing before calling your model.\n- End-to-end suggestion latency is bounded by the configured LLM provider: `\ud83d\udc4dkanban` uses realistic provider-aware default timeouts of **`1,500ms` for cloud APIs** (OpenAI, Gemini) and **`3,000ms` for local Ollama** (sending `\"think\": false` and `options.num_ctx: 4096` to prevent reasoning-token stalls and unnecessary 64k KV-cache allocation). Fast `<150ms` p95 targets apply to deterministic offline fixture benchmarks ([`agent/tests/sparkle/test_latency_budget.py`](https://github.com/ThumbsUp-HQ/kanban/blob/main/agent/tests/sparkle/test_latency_budget.py)).\n\n### How can security claims like FORCE RLS and zero telemetry be verified instead of trusted?\n- **Zero Telemetry Enforcement:** `\ud83d\udc4dkanban` contains zero analytics SDKs or phone-home code. Every browser response sends `Content-Security-Policy` with `default-src 'none'` and `connect-src` narrowed to `'self' wss://<authority>` when `KB_PUBLIC_ORIGIN` (or `KB_EXTRA_PUBLIC_ORIGINS`) is configured (`connect-src 'self'` baseline fallback in [`kanban/security/headers.py`](https://github.com/ThumbsUp-HQ/kanban/blob/main/kanban/security/headers.py)), blocking third-party HTTP/HTTPS fetch and beacon egress. Self-hosted server processes contact only external hosts you explicitly configure (OIDC/LDAPS IdPs, BYOK LLM providers, or outbound webhooks), and `KB_AIR_GAP_MODE=true` (`KANBAN_AIR_GAP_MODE=true`) fails closed server-side on cloud LLMs, external media-proxy fetches, non-local Git mirrors, and outbound webhooks.\n- **Competitor Telemetry & Analytics Nuances (Verified 2026-12-26):** This row scores built-in product usage telemetry, analytics SDKs, and vendor usage reporting symmetrically (local application logs, health checks, and in-process token counters do not count as product telemetry). Compared platforms vary by deployment model: **Jira** (`\u2705`) collects automatic clickstream/interaction telemetry on Cloud with Data Center opt-out via `Basic`, `Advanced`, or `Disabled` under Administration > System > Advanced > Usage data sharing; **Plane** (`\u2705`) ships Cloud analytics/Sentry and self-hosted CE OpenTelemetry usage reporting (`is_telemetry_enabled=True` -> `telemetry.plane.so`, toggleable via `/god-mode` General > Chat + telemetry and disabled in air-gapped commercial editions); **GitHub** (`\u2705`) collects server-side analytics on GitHub.com and opt-out `gh` CLI telemetry (`GH_TELEMETRY=false` or `DO_NOT_TRACK=true`, skipped on GHES), while GHES (`3.19+`) defaults to local OpenTelemetry (retiring `collectd` in `3.23`) with no outbound phone-home; **Businessmap** (`\u2705`) applies its Privacy Policy across SaaS web/mobile apps, Microsoft/Google add-ins, and MCP server with Google Analytics, HubSpot, and Cookiebot-gated tracking; **Codebeamer** (`\u2705`) combines local System Monitoring / Server Status Dashboards and customer-operated OpenTelemetry Collector export with daily outbound Codebeamer AI telemetry sending aggregate active `AI Users` counts (no usernames or emails) to the PTC SaaS platform for license compliance verification; **Vibe Kanban** (`\u26a0\ufe0f`, Apache-2.0) bundles PostHog and Sentry (`posthog-js`, `@sentry/react`, `POSTHOG_API_KEY`, `POSTHOG_API_ENDPOINT`, `SENTRY_DSN`), turned off in this pinned commit (`Bootstrap.tsx`, `crates/utils/src/sentry.rs`, `crates/services/src/services/analytics.rs`) and disabled when build-time keys are empty; and **OpenAI Symphony** (`\u274c`, Apache-2.0) ships zero outbound product analytics SDKs, emitting only local structured runtime logs and in-memory session token/rate-limit state (`SPEC.md` Sections 3.1 and 13.5), symmetric with `\ud83d\udc4dkanban` (`\u274c`).\n- **Database Row-Level Isolation:** Tenant policies live in PostgreSQL migrations ([`database/migrations/sql/`](https://github.com/ThumbsUp-HQ/kanban/tree/main/database/migrations/sql)), execute under the unprivileged `kanban_app` (`NOBYPASSRLS`) role, and are exercised in CI by [`tests/security/`](https://github.com/ThumbsUp-HQ/kanban/tree/main/tests/security) alongside the per-object `\ud83d\udee1\ufe0f` Effective Access Inspector.\n\n---\n\n## 6. When \ud83d\udc4dkanban Is Not the Right Fit (Intentional Non-Goals)\n\nBecause `\ud83d\udc4dkanban` makes deliberate, opinionated trade-offs around **zero-trust security (Priority #0)**, **agent-first MCP ergonomics (Priority #1)**, and **100% canonical Markdown persistence** ([`docs/ARCHITECTURE_AND_PRODUCT_SPEC.md`](https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/ARCHITECTURE_AND_PRODUCT_SPEC.md)), there are specific use cases it is **not** designed to fit. First is how the 8 compared platforms handle these 7 non-goal domains, followed by a routing guide showing whether to pair a companion tool alongside `\ud83d\udc4dkanban` (`\ud83d\udd17 Companion`) or adopt a dedicated system of record instead (`\ud83e\udded Dedicated`):\n\n| Non-Goal Use Case | \ud83d\udc4dkanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n| Arbitrary Binary / DAM Hosting | \u274c | \ud83d\udd10 | \ud83d\udd10 | \ud83d\udd10 | \u274c | \u274c | \u26a0\ufe0f | \u2705 |\n| WYSIWYG & Freeform Whiteboards | \u274c | \ud83d\udcb8 | \u274c | \u274c | \u274c | \u274c | \u2705 | \u26a0\ufe0f |\n| Heavy ERP & Financial Billing | \u274c | \ud83d\udcb8 | \ud83d\udcb0 | \u274c | \u274c | \u274c | \u26a0\ufe0f | \u274c |\n| Regulated Safety-Critical ALM | \u274c | \ud83d\udcb8 | \u274c | \u274c | \u274c | \u274c | \u274c | \u2705 |\n| Customer Helpdesk / ITSM | \u274c | \ud83d\udcb8 | \ud83d\udcb0 | \u274c | \u274c | \u274c | \u274c | \u274c |\n| Unreviewed Host Plugins / Iframes | \u274c | \ud83c\udd93\ud83d\udd0c | \u274c | \ud83c\udd93\ud83d\udd0c | \u2705 | \u2705 | \u274c | \u26a0\ufe0f |\n| Telemetry & Usage Data Collection | \u274c | \u2705 | \u2705 | \u2705 | \u26a0\ufe0f | \u274c | \u2705 | \u2705 |\n\n* `\ud83d\udd17` **Companion:** Keep `\ud83d\udc4dkanban` as your hardened engineering and agentic hub, and bridge the specialized workload via links, safe SVG/PNG exports, REST, webhooks, or `/mcp/agent`.\n* `\ud83e\udded` **Dedicated:** Use a purpose-built platform as your primary system of record when this domain governs your daily workflow or regulatory boundary.\n\n| Use Case | \ud83d\udc4dkanban Fit | Recommended Tools (FOSS & Commercial) | How to Pair Alongside \ud83d\udc4dkanban (or When to Replace) |\n| --- | --- | --- | --- |\n| **1. Binary / DAM Hosting** | \ud83d\udd17 Companion | **FOSS:** SeaweedFS (`Apache-2.0`), Garage (`AGPLv3`), RustFS (`Apache-2.0`), Forgejo Releases, Immich, Nextcloud. **Commercial:** AWS S3, GitHub Releases/LFS, Artifactory, Bynder | Host large binaries, CAD, or raw video externally; attach immutable URLs in Markdown or `url`/`badge` custom fields, and embed `PNG`/`WebP`/`SVG` previews via `/api/v1/media-proxy`. |\n| **2. WYSIWYG & Whiteboards** | \ud83d\udd17 Companion | **FOSS:** Excalidraw (`MIT`), Penpot (`MPL-2.0`), BookStack (`MIT`), AFFiNE. **Commercial:** Businessmap Whiteboards, Miro, FigJam, Notion, Confluence | Sketch in Excalidraw/Penpot/Miro and paste exported `.svg`/`.png` snapshots into `\ud83d\udc4dkanban` (`nh3`-scrubbed), use Mermaid for architecture diagrams, and push action items via `/mcp/agent`. |\n| **3. Heavy ERP & Billing** | \ud83d\udd17 Companion | **FOSS:** Kimai (`AGPLv3`), ERPNext (`GPLv3`), Odoo CE. **Commercial:** Jira + Tempo, Harvest, NetSuite OpenAir, SAP S/4HANA | Run engineering delivery and native flow metrics in `\ud83d\udc4dkanban`, syncing issue keys and `activity_records` timestamps via REST or SCM webhooks; use an ERP directly if client billing is primary. |\n| **4. Safety-Critical ALM** | \ud83e\udded Dedicated | **FOSS:** StrictDoc (`Apache-2.0`), Doorstop, Tuleap. **Commercial:** PTC Codebeamer, Siemens Polarion ALM, Jama Connect | If auditors mandate single-tool DO-178C, ISO 26262, or FDA 21 CFR Part 11 qualification with ReqIF, FMEA, and e-signatures, choose Codebeamer/Polarion directly (or pair Git-backed `StrictDoc` for hybrid software delivery). |\n| **5. Customer Helpdesk / ITSM** | \ud83d\udd17 Companion | **FOSS:** Zammad (`AGPLv3`), Chatwoot (`MIT` CE), FreeScout, GLPI. **Commercial:** Jira Service Management, Zendesk, Freshdesk, ServiceNow | Keep public email intake, live chat, telephony/IVR, and SLA portals in Zammad/Chatwoot/JSM; escalate verified engineering bugs into `\ud83d\udc4dkanban` via REST or `/mcp/agent` `create_ticket` with `\ud83c\udff7\ufe0f` external tags. |\n| **6. Unreviewed Host Plugins** | \ud83e\udded Dedicated | **FOSS:** Mattermost Plugins (`Apache-2.0` / `AGPLv3`), Discourse, Jenkins. **Commercial:** Jira Marketplace apps, GitHub Apps, Chrome Extensions | If arbitrary third-party JavaScript or host-level iframe execution inside your project management UI is an architectural prerequisite, choose commercial marketplaces directly; `\ud83d\udc4dkanban` intentionally restricts custom logic to sandboxed Wasmtime / `nsjail` engines with explicit cryptographic approvals. |\n| **7. Telemetry & Usage Data Collection** | \ud83d\udd17 Companion | **FOSS:** OpenTelemetry Collector (`Apache-2.0`), Prometheus + Grafana (`Apache-2.0` / `AGPLv3`), Umami (`MIT`), Plausible CE (`AGPLv3`). **Commercial:** Datadog, PostHog Cloud, Sentry SaaS | Keep `\ud83d\udc4dkanban` zero-telemetry (`connect-src 'self' wss://<authority>` via `KB_PUBLIC_ORIGIN` and `KB_AIR_GAP_MODE=true`); collect infrastructure metrics at your reverse proxy or container host via OpenTelemetry/Prometheus, or self-host Umami/Plausible behind your own domain if web analytics are required. |\n"
  },
  {
    "slug": "boards-views-and-swimlanes",
    "title": "Kanban Boards, 5 Project Views, and Swimlanes",
    "category": "informational",
    "track": "Boards, Sprints & Docs",
    "subtrack": "Boards & Project Views",
    "audience": "All Team Members & Product Leads",
    "order": 5,
    "summary": "Move cards across columns with instant feedback, slice busy boards into horizontal swimlanes, and switch the exact same backlog across **Board**, **List**, **Table**, **Calendar**, and **Timeline** views in one click.",
    "sections": [
      {
        "id": "board-tour-light-dark-and-tablet",
        "title": "Board Tour: Light, Dark, and Tablet",
        "level": 2
      },
      {
        "id": "working-on-the-board",
        "title": "Working on the Board",
        "level": 3
      },
      {
        "id": "tablet-and-narrow-screen-layout",
        "title": "Tablet and Narrow-Screen Layout",
        "level": 3
      },
      {
        "id": "filtering-and-2d-horizontal-swimlanes",
        "title": "Filtering and 2D Horizontal Swimlanes",
        "level": 2
      },
      {
        "id": "search-basic-vs-query-mode-and-state-filters",
        "title": "Search, Basic vs Query Mode, and State Filters",
        "level": 3
      },
      {
        "id": "slicing-columns-with-group-and-sub-group",
        "title": "Slicing Columns with Group and Sub-group",
        "level": 3
      },
      {
        "id": "5-built-in-project-views",
        "title": "5 Built-In Project Views",
        "level": 2
      },
      {
        "id": "board-view-layoutboard",
        "title": "Board View (?layout=board)",
        "level": 3
      },
      {
        "id": "list-view-layoutlist",
        "title": "List View (?layout=list)",
        "level": 3
      },
      {
        "id": "table-view-layouttable",
        "title": "Table View (?layout=table)",
        "level": 3
      },
      {
        "id": "calendar-view-layoutcalendar",
        "title": "Calendar View (?layout=calendar)",
        "level": 3
      },
      {
        "id": "timeline-view-layouttimeline",
        "title": "Timeline View (?layout=timeline)",
        "level": 3
      },
      {
        "id": "inline-spreadsheet-editing-in-table-view",
        "title": "Inline Spreadsheet Editing in Table View",
        "level": 2
      },
      {
        "id": "timeline-view-and-blocker-dependency-arrows",
        "title": "Timeline View and Blocker Dependency Arrows",
        "level": 2
      },
      {
        "id": "saved-views-and-custom-presets",
        "title": "Saved Views and Custom Presets",
        "level": 2
      },
      {
        "id": "project-settings-studio-3-groups-14-tabs-and-governance",
        "title": "Project Settings Studio (3 Groups, 14 Tabs) and Governance",
        "level": 2
      },
      {
        "id": "group-1-standard-5-tabs",
        "title": "Group 1: Standard (5 Tabs)",
        "level": 3
      },
      {
        "id": "group-2-security-4-tabs",
        "title": "Group 2: Security (4 Tabs)",
        "level": 3
      },
      {
        "id": "group-3-advanced-5-tabs",
        "title": "Group 3: Advanced (5 Tabs)",
        "level": 3
      },
      {
        "id": "workflow-states-and-wip-limits",
        "title": "Workflow States and WIP Limits",
        "level": 3
      },
      {
        "id": "custom-priorities",
        "title": "Custom Priorities",
        "level": 3
      },
      {
        "id": "color-presets-and-contrast-standards",
        "title": "Color Presets and Contrast Standards",
        "level": 2
      },
      {
        "id": "curated-12-color-preset-palette",
        "title": "Curated 12-Color Preset Palette",
        "level": 3
      },
      {
        "id": "custom-hex-codes",
        "title": "Custom Hex Codes",
        "level": 3
      }
    ],
    "content": "# Kanban Boards, 5 Project Views, and Swimlanes\n\nMove cards across columns with instant feedback, slice busy boards into horizontal swimlanes, and switch the exact same backlog across **Board**, **List**, **Table**, **Calendar**, and **Timeline** views in one click.\n\nIf you have used Jira, Linear, or Trello, you already know how frustrating it feels to wait for page reloads when switching views or dragging tasks between columns. In \ud83d\udc4dkanban, every layout reads from the same live project backlog and updates immediately in your browser while syncing in the background.\n\n---\n\n## Board Tour: Light, Dark, and Tablet\n\nThe **Board** view gives your team a fast visual pipeline organized by workflow stage (`Backlog`, `Todo`, `In Progress`, `In Review`, `Done`, and `Cancelled`).\n\n![Kanban Board View in Light Theme](images/06-board-view.png)\n\n![Kanban Board View in Dark Theme](images/22-dark-theme-board.png)\n\n### Working on the Board\n\n- **Instant Drag-and-Drop:** Grab any card and drop it into a new column or rank position. The card moves immediately in the UI while \ud83d\udc4dkanban validates the transition and syncs it to everyone else viewing the board.\n- **Quick-Move and Touch Controls:** On tablets and phones (or when you prefer clicking over dragging), every card includes a `\u21c4 <State>` quick-move button and a touch reorder (`\u21c5`) popover so you can move cards between columns or jump to the top or bottom of a lane without dragging.\n- **Keyboard Movement:** Focus any card and press `Enter` or `Space` to open its preview drawer (press `Enter` or `Space` again on the active card to close it), or use `Alt+ArrowUp`, `Alt+ArrowDown`, `Alt+ArrowLeft`, and `Alt+ArrowRight` to move the card across positions and columns.\n- **Hover Status Badges:** Small emoji pills on each card stay compact while still giving full context when you hover or focus them:\n\n| Badge | Meaning | What Hovering Reveals |\n| :---: | :--- | :--- |\n| `\ud83d\udd25` `\u26a1` `\ud83d\udd39` `\ud83d\udd3d` | Priority | Priority tier (`Urgent`, `High`, `Medium`, `Low`), sort weight, and SLA target (press `P` to change) |\n| `\u23f3\ud83e\udd16` | Gate Pending | Active workflow check or AI reviewer currently running, with live elapsed time |\n| `\u2705\ud83e\udd16` | Gate Approved | Passing check or AI review, latency in ms, and verification hash |\n| `\ud83d\uded1\ud83e\udd16` | Gate Vetoed | Rejected transition with reason preview and jump link to the Activity tab |\n| `\ud83d\udee1\ufe0f` | Access Scope | Summary of who can see the item (Users, Groups, Agents, and Deny rules) |\n| `\ud83e\uddea` | Computed Field | Live custom field value and execution status |\n| `\ud83d\udd12` | Restricted Access | Private visibility override or explicit deny rule |\n| `\ud83d\udd78\ufe0f\u26a0\ufe0f` | Broken Link | Flagged dependency or severed cross-project reference |\n\n### Tablet and Narrow-Screen Layout\n\nOn tablets and smaller laptop windows, the left sidebar tucks behind the menu button and the layout tabs (`Issues`, `Board`, `Table`, `Calendar`, `Timeline`) collapse into a single `Layout: Board` dropdown so your cards keep plenty of room.\n\n![Responsive Tablet Kanban Board](images/30-responsive-tablet-layout.png)\n\n---\n\n## Filtering and 2D Horizontal Swimlanes\n\nBusy sprint boards get noisy fast when bugs, features, and urgent escalations all sit in one tall stack. \ud83d\udc4dkanban lets you filter down to what matters and split the board horizontally into **2D swimlanes**.\n\n![Filter Bar and 2D Horizontal Swimlanes](images/29-filter-and-2d-swimlanes.png)\n\n### Search, Basic vs Query Mode, and State Filters\n\n- **Search Bar (`Basic` / `Query`):** Type keywords or issue keys (`KAN-4`) in `Basic` mode, or flip to `Query` mode for structured filter predicates.\n- **States Dropdown (`States: Actionable (4)`):** By default, completed and cancelled items stay tucked out of sight so your active board stays focused. Open the `States` menu anytime to toggle individual stages or switch to `All`.\n- **Facet Filter Menu (`Filter /`):** Press `/` anywhere on the board to filter by **State**, **Priority**, **Assignee**, **Label**, **Cycle**, **Module**, **Due Date**, or **Gate Status**. Active filters appear as removable chips (`Priority: \ud83d\udd25 Urgent \u00d7`) with a `Clear all` button.\n\n### Slicing Columns with `Group` and `Sub-group`\n\n1. Use **Group** to pick what forms your vertical columns (defaults to `State`; also supports `Priority`, `Assignee`, `Cycle`, `Module`, `Label`, or `None`).\n2. Use **Sub-group** to split those columns into collapsible horizontal swimlanes (for example, `Group: State` + `Sub-group: Priority` or `Sub-group: Assignee`).\n3. Collapse any swimlane row (`\u25bc Urgent \ud83d\udd25 3`) to focus on the tier you are triaging right now.\n\n---\n\n## 5 Built-In Project Views\n\nClick the layout tabs in the top bar (`Issues`, `Board`, `Table`, `Calendar`, `Timeline`) or press `Cmd+K` / `Ctrl+K` to flip the exact same filtered set of tickets across five views without losing your place. Each layout updates the `?layout=` URL parameter so you can bookmark or share any view directly.\n\n```mermaid\nflowchart TD\n    Backlog[\"Project Backlog & Active Filters\"] --> Views[\"5 Project Views (?layout=)\"]\n    Views --> Board[\"Board (?layout=board): Drag-and-drop columns & 2D swimlanes\"]\n    Views --> List[\"List (?layout=list): 2-pane split with live ticket preview\"]\n    Views --> Table[\"Table (?layout=table): Spreadsheet grid & inline cell editing\"]\n    Views --> Calendar[\"Calendar (?layout=calendar): 2-week schedule grid & date drag\"]\n    Views --> Timeline[\"Timeline (?layout=timeline): Gantt bars, milestones & BLOCKS arrows\"]\n```\n\n### Board View (`?layout=board`)\n\nInteractive Kanban columns with instant drag-and-drop, Soft/Hard WIP limit indicators (`(WIP 6)`), 2D swimlanes, and quick-create footers (`+ New work item`) at the bottom of each column.\n\n### List View (`?layout=list`)\n\nBuilt for fast backlog grooming and daily triage:\n- **Left Master Rail:** Compact two-line ticket rows with `Order by` sorting (`Updated`, `Created`, `Priority`, `State`, `Key`, `Due Date`, or `Rank`), refresh button, and a draggable split-pane divider.\n- **Right Live Detail Pane:** Selecting any row (`J`/`K` or `ArrowUp`/`ArrowDown` or click) loads the full ticket immediately on the right without leaving the list.\n\n### Table View (`?layout=table`)\n\nA high-density spreadsheet grid for bulk editing, sorting, and scanning dozens of fields side by side. See [Inline Spreadsheet Editing in Table View](#inline-spreadsheet-editing-in-table-view) below for column customization and inline dropdowns.\n\n#### Table View and Column Customization\n\nClick the `Columns` button (showing `Columns (9/13)` by default, `8/13` when customized as shown below, or `8/12` when Modules are turned off) in the top-right corner of the Table view to show, hide, or reorder columns per project. `Key` and `Summary` stay pinned at the left so you never lose track of which ticket you are editing; optional columns include `State`, `Priority`, `Assignees`, `Labels`, `Cycle`, `Modules`, `Start date`, `Due date`, `Updated`, `Created by`, and `Access`.\n\n### Calendar View (`?layout=calendar`)\n\nA clean two-week scheduling grid anchored to `Today`, with `Prev` and `Next` navigation and an `Unscheduled` tray for tickets missing a due date.\n\n![Calendar View Two-Week Schedule Grid](images/07-list-table-calendar-timeline.png)\n\n- **Drag to Reschedule:** Drag any ticket pill onto a new day cell to update its due date (if the item also has a start date, the duration shifts with it).\n- **Keyboard Rescheduling:** Focus a ticket pill on the Calendar and press `Alt+ArrowLeft` / `Alt+ArrowRight` to shift by 1 day, or `Alt+ArrowUp` / `Alt+ArrowDown` to shift by 7 days.\n\n### Timeline View (`?layout=timeline`)\n\nA Gantt-style schedule canvas with zoom scales, clickable empty tracks, and live dependency arrows. See [Timeline View and Blocker Dependency Arrows](#timeline-view-and-blocker-dependency-arrows) below.\n\n---\n\n## Inline Spreadsheet Editing in Table View\n\nWhen you need to update ten tickets before standup, clicking into each card one by one is slow. **Table View** turns your backlog into an editable spreadsheet.\n\n![Table View Inline Cell Editing](images/37-table-inline-editing.png)\n\n- **Edit Cells in Place:** Click any **State**, **Priority**, **Cycle**, **Start date**, or **Due date** cell to change it immediately with an inline dropdown or picker. If a workflow rule or WIP limit rejects a state change, the cell rolls back cleanly and displays an error toast.\n- **Multi-Row Selection and Bulk Actions:** Use row checkboxes, or navigate with `J`/`K` and press `X` (or `Shift+X` for a range, up to 100 items) to open the bottom **Bulk Action Bar** for batch updates to `State`, `Priority`, `Assignees`, `Labels`, `Cycle`, `Module`, `Archive`, or `Delete`.\n- **Sortable Column Headers:** Sort by `Key`, `Summary`, `State`, `Priority`, `Start date`, `Due date`, `Updated`, or `Created by` with one click.\n\n---\n\n## Timeline View and Blocker Dependency Arrows\n\nSwitch to **Timeline** (`?layout=timeline`) to spot schedule overlaps, single-day milestones, and upstream blockers across your release window.\n\n![Timeline View with BLOCKS Dependency Arrows](images/38-timeline-blocks-arrows.png)\n\n- **Zoom and Navigation:** Switch between **Day**, **Week**, and **Quarter** scales, jump with `Prev` / `Next`, or click **Today** to center the timeline on the current date.\n- **Drag and Resize Bars:** Drag a bar horizontally to shift both start and due dates, or drag its left or right handle to adjust start or due dates independently. Focus a bar and press `ArrowLeft`/`ArrowRight` to shift dates by 1 day, or `Shift+ArrowLeft`/`Shift+ArrowRight` to resize the due date.\n- **Schedule Unscheduled Tickets:** Empty tracks display `Click track to schedule`. Click anywhere on the track (or focus it and press `Enter` / `Space`) to assign an initial date.\n- **Blocker Dependency Arrows (`Show BLOCKS arrows`):** Toggle the `Show BLOCKS arrows` checkbox to draw curved dependency connectors between blocking and blocked tickets. Uncheck it anytime to declutter dense roadmaps.\n\n---\n\n## Saved Views and Custom Presets\n\nOnce you dial in the right combination of layout, filters, search query, and 2D swimlanes, save it so you or your whole team can reopen it in one click.\n\n- **Save Any Viewport (`Display -> Save as view`):** Open the `Display` menu in the filter bar and choose **Save as view**. Every saved view preserves your active layout (`board`, `list`, `table`, `calendar`, or `timeline`), facet filters, search query, `Group` / `Sub-group` swimlane axes, and sort order.\n- **Private vs Shared Scope:** Save a view as **Private** (visible only to you) or **Workspace-Shared** (available to everyone in the project).\n- **Quick-Switch Strip (`VIEWS:`):** Saved views appear as quick chips right below the filter bar (`Active Sprint Security`, `Select view...`) and inside the **Views** tab in the sidebar, where you can duplicate, rename, set a default view, or remove old presets.\n- **CSV and Encrypted ZIP Export (`Display` menu):** From the same `Display` menu, export the currently filtered view to standard **CSV (`.csv`)**, **Password-Protected ZIP (AES-256)**, or formatted **Report Template...**, or open **Import Issues (CSV / ZIP)** to bring tickets in.\n\n---\n\n## Project Settings Studio (3 Groups, 14 Tabs) and Governance\n\nProject admins configure board columns, WIP thresholds, priorities, labels, permissions, workflows, and retention inside **Project Settings** (`/projects/{project_key}/settings`), organized into three clear groups:\n\n### Group 1: Standard (5 Tabs)\n1. **General:** Project name, project icon (letters, emoji, or uploaded image), Markdown description, module toggle and default modules, Agent-Safe issue numbering, auto-archive days, and default gate timeout.\n2. **Features:** Non-destructive per-project overrides (`Inherit (On/Off)`, `Enabled`, `Disabled`) for **Project Layouts** (`Board`, `Table`, `Calendar`, `Timeline`) and **Project Planning & Knowledge** (`Cycles`, `Modules`, `Project Stickies`, `Project Docs`, `Analytics`, `Saved Views`). **Work Items (Issues)** always remains active.\n3. **States & WIP:** Workflow columns mapped to lifecycle stages (`Backlog`, `Unstarted`, `Started`, `Completed`, `Cancelled`), sort order, custom column emojis, colors, default state, and Soft/Hard WIP limits.\n4. **Priorities:** Custom priorities with lowercase slugs, emojis, colors, sort order, and default priority.\n5. **Labels:** Color-coded labels and mutually exclusive label groups.\n\n### Group 2: Security (4 Tabs)\n6. **Members & Access:** Add Users, Groups, or AI Agents (`MEMBER`, `PROJECT_ADMIN`, `VIEWER`) and open the `\ud83d\udee1\ufe0f` Effective Access inspector.\n7. **Roles & Permissions:** Project-level capability rules across Workspace, Issue, and Field permissions.\n8. **MCP Keys:** Scoped Model Context Protocol API keys for coding agents connected to this project.\n9. **Public Share:** Optional read-only share links with per-view controls, field visibility switches, and instant revoke buttons.\n\n### Group 3: Advanced (5 Tabs)\n10. **Workflow Automation:** Default gate timeout, ordered transition validators, async AI review gates, dry-run testing, and read-only Git repository bindings.\n11. **Custom Fields:** Structured fields (Text, URL, Number, Select, Multi-Select, Date, Checkbox) and calculated/scripted fields with admin approval controls.\n12. **AI & Agents:** Project-level AI provider overrides, custom agent roles, and repository onboarding snippets.\n13. **Trash & Retention:** Soft-deleted tickets, cycles, modules, stickies, and docs with remaining retention days and one-click restore.\n14. **Danger Zone:** Two-stage project deletion (`Move Project to Trash`) and server-admin `Permanent Purge`.\n\n---\n\n### Workflow States and WIP Limits\n\nOpen **Project Settings -> Standard -> States & WIP** to tailor columns to how your team actually ships work.\n\n![Project Workflow States and WIP Limits](images/55-project-workflow-states-wip.png)\n\n- **Custom Column Emojis and Lifecycle Stages:** Map any column name (such as `In Review`, `QA`, or `\ud83d\udca1 Crazy_Ideas`) to one of the five lifecycle stages (`Backlog`, `Unstarted`, `Started`, `Completed`, `Cancelled`) so cycle burndowns, actionable filters, and analytics stay accurate.\n- **Soft WIP Limit:** Shows a clear visual warning on the board lane when active work exceeds your target threshold, nudging the team to finish in-flight tickets before pulling new ones.\n- **Hard WIP Limit (`hard >= soft`):** Blocks moves into an over-capacity column (`HARD_WIP_LIMIT_EXCEEDED`). Authorized admins can still override a hard limit in an emergency through the **Hard WIP Limit Exceeded** modal by entering an audited justification (at least 10 characters).\n\n### Custom Priorities\n\nOpen **Project Settings -> Standard -> Priorities** to customize priority names, emojis, colors, and sort ordering.\n\n![Project Priorities Settings](images/slice5-project-settings-priorities-desktop-1440x900-light.png)\n\n---\n\n## Color Presets and Contrast Standards\n\nEvery state column, priority badge, and label uses a curated 12-color palette calibrated for WCAG AA contrast (at least 4.5:1) in both Light and Dark themes.\n\n### Curated 12-Color Preset Palette\n\n| Preset Name | Hex Code | Recommended Use |\n| :--- | :--- | :--- |\n| Slate | `#64748b` | Neutral states, backlog items, archived tags |\n| Indigo | `#4f46e5` | Default color when no preset is chosen |\n| Blue | `#2563eb` | Active workflows, started tasks, primary badges |\n| Cyan | `#0891b2` | Informational tags, technical debt, infrastructure |\n| Teal | `#0d9488` | Verification stages, documentation, secondary labels |\n| Emerald | `#059669` | Completed milestones, passing checks, approved states |\n| Amber | `#d97706` | Pending review, warning stages, triage queues |\n| Orange | `#ea580c` | Medium priority, fast-track queues |\n| Rose | `#e11d48` | High priority tags, security advisories |\n| Red | `#dc2626` | Urgent blockers, cancelled states, critical defects |\n| Purple | `#7c3aed` | Feature epics, release milestones, architecture work |\n| Pink | `#db2777` | UX and design work, customer feedback |\n\n### Custom Hex Codes\n\n- **Default Fallback:** Creating a state, label, or priority without picking a color defaults to `#4f46e5` (Indigo).\n- **Custom Branding:** Enter any valid `#RRGGBB` hex code in the color picker when your team needs brand-specific badges. Keep foreground and surface contrast legible across both Light and Dark modes.\n"
  },
  {
    "slug": "tickets-subtasks-and-activity",
    "title": "Tickets, Sub-Tasks, Collaborators, and Activity History",
    "category": "informational",
    "track": "Boards, Sprints & Docs",
    "subtrack": "Tickets & Collaboration",
    "audience": "Engineers, Contributors & PMs",
    "order": 6,
    "summary": "Capture new tasks from any screen with `C`, inspect full specs in a wide slide-over drawer without losing your spot on the board, assign people, teams, or AI agents, and keep human comments cleanly separated from audit logs and automated QA checks.",
    "sections": [
      {
        "id": "overview",
        "title": "Overview",
        "level": 2
      },
      {
        "id": "quick-create-work-item-modal-c",
        "title": "Quick-Create Work Item Modal (C)",
        "level": 2
      },
      {
        "id": "how-quick-create-works",
        "title": "How Quick-Create Works",
        "level": 3
      },
      {
        "id": "slide-over-preview-drawer-vs-fullscreen-view",
        "title": "Slide-Over Preview Drawer vs Fullscreen View",
        "level": 2
      },
      {
        "id": "the-960px-ticket-peek-drawer-peek",
        "title": "The 960px Ticket Peek Drawer (?peek=)",
        "level": 3
      },
      {
        "id": "inline-markdown-mermaid-and-ai-completion",
        "title": "Inline Markdown, Mermaid, and AI Completion",
        "level": 3
      },
      {
        "id": "sub-tasks-blockers-and-linked-docs",
        "title": "Sub-Tasks, Blockers, and Linked Docs",
        "level": 2
      },
      {
        "id": "assignees-and-who-can-see-this-access-inspector",
        "title": "Assignees and \"Who Can See This?\" Access Inspector",
        "level": 2
      },
      {
        "id": "the-complete-17-enterprise-ticket-features",
        "title": "The Complete 17 Enterprise Ticket Features",
        "level": 2
      },
      {
        "id": "noise-free-activity-feed-and-pending-ai-gates",
        "title": "Noise-Free Activity Feed and Pending AI Gates",
        "level": 2
      },
      {
        "id": "4-tab-activity-feed-and-audit-history",
        "title": "4-Tab Activity Feed and Audit History",
        "level": 3
      },
      {
        "id": "planning-fields-auto-archive-and-labels",
        "title": "Planning Fields, Auto-Archive, and Labels",
        "level": 2
      },
      {
        "id": "modules",
        "title": "Modules",
        "level": 3
      },
      {
        "id": "auto-archive",
        "title": "Auto-Archive",
        "level": 3
      },
      {
        "id": "labels",
        "title": "Labels",
        "level": 3
      },
      {
        "id": "cloning-safe-delete-and-export",
        "title": "Cloning, Safe Delete, and Export",
        "level": 2
      },
      {
        "id": "postgresql-issue-copy-and-deep-subtree-duplication-procedure",
        "title": "PostgreSQL Issue Copy and Deep Subtree Duplication Procedure",
        "level": 3
      },
      {
        "id": "blast-radius-deletion-warning-modal",
        "title": "Blast Radius Deletion Warning Modal",
        "level": 3
      },
      {
        "id": "csv-and-password-protected-zip-aes-256-import-and-export",
        "title": "CSV and Password-Protected ZIP (AES-256) Import and Export",
        "level": 3
      }
    ],
    "content": "# Tickets, Sub-Tasks, Collaborators, and Activity History\n\nCapture new tasks from any screen with `C`, inspect full specs in a wide slide-over drawer without losing your spot on the board, assign people, teams, or AI agents, and keep human comments cleanly separated from audit logs and automated QA checks.\n\n## Overview\n\nIn legacy trackers, opening a ticket often throws away your board scroll position or buries comments beneath dozens of automated field-change lines. \ud83d\udc4dkanban keeps your board mounted behind a wide slide-over ticket preview, supports full-page distraction-free editing when you need it, and organizes conversations, edit history, and AI review gates into dedicated tabs.\n\n---\n\n## Quick-Create Work Item Modal (`C`)\n\nPress `C` anywhere in \ud83d\udc4dkanban (outside text fields) or click `+ New Issue` in the top bar to open the Quick-Create modal.\n\n![Quick-Create Work Item Modal](images/08-quick-create-modal.png)\n\n### How Quick-Create Works\n\n- **Fast Capture:** Enter a **Summary**, optional **Description (Markdown)**, **State**, **Priority**, and any project-required custom fields.\n- **Keep Work-in-Progress Drafts (`\u270d\ufe0f Keep work-in-progress`):** Check this box to save an unfinished ticket locally to **Drafts** (`/drafts`) instead of publishing it to the board. Your draft survives navigation and browser restarts until you are ready to publish it.\n- **Progressive Advanced Properties:** Expand **Advanced Properties** inside the modal when you want to set a **Module**, **Due Date**, **Parent Issue** (such as `KAN-100`), or optional custom fields.\n- **Stay in Flow After Creation:** Once saved, choose **View Issue** to open the new ticket immediately, **Create Another** to log the next item in a batch, or **Done** to return straight to what you were doing. Press `Escape` anytime to close the modal.\n\n---\n\n## Slide-Over Preview Drawer vs Fullscreen View\n\nClicking any card or list row opens the ticket in a wide slide-over drawer right over your board (`?peek=KAN-1`), while keeping the underlying board live and preserving your exact scroll position.\n\n![Slide-Over Ticket Preview Drawer](images/09-ticket-peek-drawer.png)\n\n```mermaid\nflowchart TD\n    subgraph PreviewDrawer[\"Slide-Over Ticket Drawer (?peek=KEY)\"]\n        Header[\"Header: Priority, State, Key/Link Copy, Access Badge, Subscribe, Links, Menu\"]\n        subgraph Body[\"Main Spec & Collaboration\"]\n            Spec[\"Markdown Editor: Live Mermaid Zoom & Inline AI Ghost Text (Tab)\"]\n            Sub[\"Sub-Issues & Linked Docs\"]\n            Feed[\"4-Tab Activity Feed: All, Comments, History, Gates\"]\n        end\n        subgraph Rail[\"Right Properties Rail\"]\n            Core[\"State, Priority, Assignees (Users, Groups, Agents)\"]\n            Plan[\"Start/Due Dates, Modules, Cycle, Parent, Labels\"]\n            Custom[\"Custom & Computed Fields\"]\n        end\n    end\n    Header --> Body\n    Body --- Rail\n```\n\n### The 960px Ticket Peek Drawer (`?peek=`)\n\n- **Shareable URLs:** Opening a drawer updates the URL to `?peek=KAN-12`. Reloading the browser or pasting the link to a teammate reopens the exact same ticket on top of the board.\n- **Zero-Wait Return:** Close the drawer with `Escape` or the `\u2192` button and you land back on the exact card and scroll position you left.\n- **One-Key Fullscreen Toggle (`Cmd+Shift+F` / `Ctrl+Shift+F`):** Need more space for long technical specs, wide tables, or code reviews? Press `Cmd+Shift+F` (`Ctrl+Shift+F` on Windows/Linux) or click the expand icon (`\u2197`) in the header to switch into the full-page view, and press it again (or `Escape`) to drop back to the slide-over drawer.\n\n![Fullscreen Issue View showing the 4-Tab Activity Feed, Comment Composer, and Custom Fields Rail](images/39-fullscreen-issue-view.png)\n\n### Inline Markdown, Mermaid, and AI Completion\n\n- **Portable Markdown:** Descriptions and comments store standard UTF-8 Markdown. If you paste formatted text from a web page or doc, \ud83d\udc4dkanban converts it to clean Markdown automatically while stripping hidden DOM clutter (`Cmd/Ctrl+Z` once reverts the paste to plain text).\n- **Live Mermaid Diagrams:** Sequence diagrams and flowcharts render inline with interactive zoom (`-`, `100%`, `+`), theme toggle, copy, and expand controls.\n- **Inline AI Ghost Text (`\u2728`):** Pause typing for a moment inside the editor and subtle ghost text suggests the next phrase. Press `Tab` or right-click to accept, or keep typing / press `Esc` to dismiss.\n\n---\n\n## Sub-Tasks, Blockers, and Linked Docs\n\nBreak large deliverables into trackable child tasks and map dependencies across tickets and project docs without leaving the header bar.\n\n![Ticket Links Popover showing Outbound BLOCKS Dependencies, Copy URL, and Markdown Citation](images/19-link-graph-popover.png)\n\n- **Parent and Sub-Tasks:** Attach a parent ticket from the right-hand **Parent** field (`+ Add Parent`) or create nested sub-issues (`\ud83d\udd12` badge on parent relationships). Circular parent links are automatically blocked.\n- **Typed Relationships (`\ud83d\udd17`):** Click the link icon in the ticket header to view **Outbound Links** and **Inbound Links** (`BLOCKS`, `BLOCKED_BY`, `RELATES_TO`, `DUPLICATES`, and linked docs) or add a new link by typing a target key.\n- **Quick Markdown Citation (`Cmd+Shift+C` / `Ctrl+Shift+C`):** Click `Copy [KEY](https://kanban.example.com/...) (Cmd+Shift+C)` inside the link popover, or press `Cmd/Ctrl+Shift+C` while viewing a ticket, to copy a ready-to-paste Markdown link straight to your clipboard.\n\n---\n\n## Assignees and \"Who Can See This?\" Access Inspector\n\n\ud83d\udc4dkanban lets you assign **human teammates**, **user groups**, **autonomous AI agents** (`\ud83e\udd16`), or even **external free-text labels** (`\ud83c\udff7\ufe0f`, such as a vendor name, which intentionally grants zero login access and sends zero notifications).\n\n![Access Visibility Inspector Popover](images/17-access-visibility-inspector.png)\n\nClick the **`\ud83d\udee1\ufe0f` Access badge** in the ticket header (for example, `\ud83d\udee1\ufe0f Project` or `\ud83d\udee1\ufe0f Project + 2`) to open the **Effective Access** inspector and answer \"Who can see this ticket?\" in one glance:\n- **Inherited Scope:** Shows which project and workspace the ticket inherits its baseline permissions from.\n- **Users and Groups:** Lists everyone with `Admin`, `Edit`, `Comment`, or `View` rights, along with why they have access (`[Project Owner]`, `[Project Role]`, or `[Direct Share]`).\n- **Agents and Workflow Runners (`\ud83e\udd16`):** Displays active AI agents with access to the ticket alongside an instant **`[Kill Switch]`** button to revoke an agent's access immediately if needed.\n- **Restricted Overrides (`\ud83d\udd12`):** Highlights any explicit `DENY` overrides where someone's access was restricted below the project baseline.\n\n---\n\n## The Complete 17 Enterprise Ticket Features\n\nEvery work item in \ud83d\udc4dkanban includes these 17 built-in capabilities out of the box:\n\n| # | Feature | What It Does |\n| :---: | :--- | :--- |\n| **1** | **Title and Markdown Spec** | Clean UTF-8 Markdown editor with tables, task lists, Mermaid diagrams, and inline AI autocomplete. |\n| **2** | **Workflow State Selector** | Transitions validated instantly by column rules and background QA gates. |\n| **3** | **Priority Tiering** | Clear visual tiers (`Urgent`, `High`, `Medium`, `Low`, `None`) with custom project slugs and colors. |\n| **4** | **Flexible Assignees** | Assign individuals, user groups, AI agents (`\ud83e\udd16`), or free-text external labels (`\ud83c\udff7\ufe0f`). |\n| **5** | **Created-By Audit Stamp** | Preserves the original reporter (`\ud83d\udd04` if reassigned by an admin) and creation timestamp. |\n| **6** | **Start and Due Dates** | Date pickers with overdue highlights (automatically cleared once completed or cancelled) and calendar/timeline sync. |\n| **7** | **Cycle (Sprint) Binding** | Assign tickets to active or upcoming sprints with automatic unfinished-work rollover. |\n| **8** | **Module Grouping** | Tie work items to multi-sprint feature modules and launches. |\n| **9** | **Parent Hierarchy (`\ud83d\udd12`)** | Nest child tasks under parent tickets with cycle detection. |\n| **10** | **Sub-Issue Decomposition** | Track child sub-tasks and Markdown checklists with roll-up progress. |\n| **11** | **Labels and Exclusive Groups** | Color-coded workspace and project tags, including mutually exclusive label categories. |\n| **12** | **Watchers (`\ud83d\udd14`)** | Subscribe or unsubscribe to notifications on comments, edits, and gate verdicts. |\n| **13** | **Deep Links (`\ud83d\udd17`)** | Copy canonical URLs, Markdown links (`Cmd/Ctrl+Shift+C`), or direct `#comment-...` links. |\n| **14** | **Access Inspector (`\ud83d\udee1\ufe0f`)** | Live breakdown of every user, group, agent, and deny rule that applies to the ticket. |\n| **15** | **Custom and Computed Fields (`\ud83e\uddea`)** | Admin-defined dropdowns, dates, numbers, and auto-calculated formulas in the right rail. |\n| **16** | **4-Tab Activity Stream** | Separate `All`, `Comments`, `History`, and `\ud83e\udd16 Gates` feeds so discussions never get buried. |\n| **17** | **Safe Delete Impact Preview** | Shows affected sub-issues, links, comments, and attachments before moving an item to 30-day trash. |\n\n---\n\n## Noise-Free Activity Feed and Pending AI Gates\n\nScroll below the ticket description to follow discussions, field edits, and automated QA checks without digging through noisy logs.\n\n![4-Tab Activity Stream and Comments](images/28-activity-stream-audit.png)\n\n### 4-Tab Activity Feed and Audit History\n\n- **`All`:** Combined chronological stream of comments, key edits, and gate verdicts.\n- **`Comments`:** Human and agent discussion with `@mentions`, emoji reactions, threaded replies, Markdown formatting toolbar, and `Cmd+Enter` / `Ctrl+Enter` quick submit. Click `#` on any comment to copy or jump to its direct anchor.\n- **`History`:** Tamper-evident record of state changes, assignee updates, priority edits, and label changes.\n- **`\ud83e\udd16 Gates`:** Dedicated view of automated transition checks and AI code/QA reviews.\n\n![Board Card with Pending AI Gate](images/35-board-pending-gate.png)\n\n- **Gate Status Badges:** Pending checks show `\u23f3\ud83e\udd16` with a live timer (on both the ticket and the board card), approved gates show `\u2705\ud83e\udd16` with latency and verdict digest, and rejected transitions show `\ud83d\uded1\ud83e\udd16` and bounce the card back to its previous column.\n- **Full Tool Transcript Viewer:** Click `View transcript (N tools) ->` on any gate row to inspect the scrubbed prompt, every read-only repository tool call or screenshot check the reviewer ran, and copy the JSON or Markdown report.\n\n---\n\n## Planning Fields, Auto-Archive, and Labels\n\n### Modules\n\nGroup related tickets across multiple sprints under functional Modules (such as *Zero-Trust Identity* or *Mobile Offline Sync*). Projects can turn Modules on or off and set default modules for new tickets under **Project Settings -> Standard -> General**. See [Sprints (Cycles), Milestones (Modules), and Roadmaps](Cycles-Sprints-and-Modules) for the full guide.\n\n### Auto-Archive\n\nKeep active backlogs clean by configuring **Auto-Archive** in Project Settings: completed tickets past your chosen retention window automatically move to archive storage while remaining searchable. In the Bulk Action Bar, `Archive` is enabled specifically when every selected item is in a `Completed` or `Cancelled` state.\n\n### Labels\n\nApply multiple color-coded labels from the right properties rail or bulk toolbar. Project admins can also group labels into **mutually exclusive groups** (for example, `size:S`, `size:M`, `size:L`) so applying one automatically replaces the others in that group.\n\n---\n\n## Cloning, Safe Delete, and Export\n\nOpen the `...` overflow menu in the ticket header to duplicate or delete a ticket, or use the `Display` menu on any project view for bulk CSV and encrypted ZIP import/export.\n\n### PostgreSQL Issue Copy and Deep Subtree Duplication Procedure\n\nChoose **Make a Copy** from the `...` overflow menu to clone a ticket cleanly:\n- **Summary Preview:** New copies are prefixed with `[Copy] ` (truncated safely at 500 characters).\n- **Granular Checkboxes (all off by default):** Choose whether to **Include sub-issues**, **Include attachments**, or **Link as RELATES_TO** back to the original ticket.\n- **Permission-Safe Subtree Cloning:** If you include sub-issues, any child ticket you do not have permission to view is automatically skipped fail-closed (`N restricted sub-issue(s) skipped`) without leaking its title or contents. Up to 200 items can be cloned in one operation.\n- **Agent-Safe Sequence Numbers:** When enabled on the project, newly allocated ticket numbers automatically skip distracting numbers (`13`, `69`, `88`, `404`, `420`, `666`, `1337`, `1488`) so coding agents never confuse a ticket number like `#404` with an HTTP error.\n\n### Blast Radius Deletion Warning Modal\n\nDeleting a ticket never catches your team off guard. Clicking **Delete** opens a two-step **Move `<KEY>` to Trash?** confirmation modal that computes the exact impact first:\n\n![Delete Blast Radius Warning Modal](images/20-delete-blast-radius.png)\n\n- **Impact Summary:** Displays exact counts of **sub-issues unparented**, **inbound links (`object_links`) flagged**, **outbound links**, **comments**, and **attachments**.\n- **Stale-Preview Protection:** If another teammate adds a comment or links a sub-issue while the modal is open (`BLAST_RADIUS_CHANGED`), \ud83d\udc4dkanban blocks the delete and refreshes the updated counts for you to review before confirming.\n- **30-Day Soft Trash:** Deleted items move to **Project Settings -> Advanced -> Trash & Retention** (default 30 days) where admins can restore them in one click before permanent purge.\n\n### CSV and Password-Protected ZIP (AES-256) Import and Export\n\nClick **Display** on any project view to export or bulk-import work items:\n- **CSV (`.csv`):** Fast RFC 4180 spreadsheet export reflecting your current search query and active filters (or selected issues).\n- **Password-Protected ZIP (AES-256):** Bundles exported ticket CSV data together with original attachments in an `attachments/` folder inside an encrypted AES-256 ZIP archive (enforces a minimum 12-character password).\n- **Dry-Run CSV / ZIP Import:** Download a ready-to-fill CSV template, drop your file (and password if encrypted), inspect the **Dry-Run preview diff table** showing every create, update, and validation error by row number, and commit atomically once clean.\n"
  },
  {
    "slug": "cycles-sprints-and-modules",
    "title": "Sprints (Cycles), Milestones (Modules), and Roadmaps",
    "category": "guide",
    "track": "Boards, Sprints & Docs",
    "subtrack": "Sprints & Roadmaps",
    "audience": "Engineering Leads, Scrum Masters & PMs",
    "order": 7,
    "summary": "Run predictable time-boxed sprints (**Cycles**) that roll unfinished work forward cleanly, while grouping multi-sprint features and launches into **Modules** you can track across your **Timeline**.",
    "sections": [
      {
        "id": "cycles-vs-modules-in-30-seconds",
        "title": "Cycles vs Modules in 30 Seconds",
        "level": 2
      },
      {
        "id": "running-time-boxed-sprints-with-automatic-rollover",
        "title": "Running Time-Boxed Sprints with Automatic Rollover",
        "level": 2
      },
      {
        "id": "creating-and-editing-cycles",
        "title": "Creating and Editing Cycles",
        "level": 3
      },
      {
        "id": "completing-a-cycle-and-rolling-over-unfinished-tickets",
        "title": "Completing a Cycle and Rolling Over Unfinished Tickets",
        "level": 3
      },
      {
        "id": "grouping-cross-sprint-features-and-launches-in-modules",
        "title": "Grouping Cross-Sprint Features and Launches in Modules",
        "level": 2
      },
      {
        "id": "organizing-work-with-modules",
        "title": "Organizing Work with Modules",
        "level": 3
      },
      {
        "id": "viewing-target-dates-and-dependencies-on-the-timeline",
        "title": "Viewing Target Dates and Dependencies on the Timeline",
        "level": 2
      },
      {
        "id": "default-modules-and-toggling-cyclesmodules-per-project",
        "title": "Default Modules and Toggling Cycles/Modules per Project",
        "level": 2
      },
      {
        "id": "turning-cycles-or-modules-on-and-off",
        "title": "Turning Cycles or Modules On and Off",
        "level": 3
      },
      {
        "id": "auto-attaching-default-modules-to-new-tickets",
        "title": "Auto-Attaching Default Modules to New Tickets",
        "level": 3
      }
    ],
    "content": "# Sprints (Cycles), Milestones (Modules), and Roadmaps\n\nRun predictable time-boxed sprints (**Cycles**) that roll unfinished work forward cleanly, while grouping multi-sprint features and launches into **Modules** you can track across your **Timeline**.\n\nIf you are coming from Jira or Linear, **Cycles** work like Sprints, and **Modules** work like Epics or Initiatives. Because a ticket in \ud83d\udc4dkanban can belong to both a Cycle and a Module at the same time, your team gets short-term sprint focus without losing sight of the bigger release.\n\n---\n\n## Cycles vs Modules in 30 Seconds\n\n| Question | Cycles (Sprints) | Modules (Milestones) |\n| :--- | :--- | :--- |\n| **Best for** | Fixed 1-week or 2-week delivery cadences | Cross-sprint features, launches, or workstreams |\n| **Time model** | Time-boxed (`Upcoming`, `Active`, `Completed`) | Lifecycle status (`Planned`, `Backlog`, `In Progress`, `Paused`, `Completed`, `Cancelled`) |\n| **When work finishes** | Complete the Cycle and roll unfinished items to the next Cycle or Backlog | Mark the Module `Completed` when the entire deliverable ships |\n| **Progress view** | Built-in daily **Burndown** chart and remaining scope badges | Cross-sprint ticket filtering, board swimlanes, and Timeline milestones |\n| **Tickets per item** | One active Cycle per ticket | One or more Modules per ticket (with optional Project Default Modules) |\n\n---\n\n## Running Time-Boxed Sprints with Automatic Rollover\n\nOpen **Cycles** in the project sidebar (`/projects/{key}/cycles`) to plan upcoming sprints, inspect daily burndown, and close out completed iterations.\n\n![Cycles and Sprint Planning View](images/24-cycles-sprints.png)\n\n### Creating and Editing Cycles\n\n1. In **Create New Cycle**, enter a **Cycle Name** (for example, `Cycle 15: Federation & Telemetry`) and optional **Start Date** and **End Date** (`End date cannot be earlier than start date`).\n2. Click `+ Create Cycle`. Each Cycle displays its status pill (`Upcoming`, `Active`, `Completed`) and date range.\n3. Click **Filter work items ->** on any Cycle row to jump straight to the project board or list filtered to that sprint, or click **Burndown** to expand the daily scope vs ideal linear burndown chart right below the row (with a toggleable daily breakdown table).\n\n### Completing a Cycle and Rolling Over Unfinished Tickets\n\nWhen a sprint ends, you do not have to move leftover cards manually:\n1. Click **Complete** on the Cycle row to open the **Complete Cycle** dialog.\n2. In **Rollover Unfinished Issues To**, pick the next `Upcoming` or `Active` Cycle, or choose **No rollover (Send to Backlog)** to clear the Cycle from open items.\n3. Click **Complete Cycle**. Finished tickets stay recorded in the completed Cycle for historical burndown and analytics, while incomplete tickets move cleanly to your chosen target.\n\n---\n\n## Grouping Cross-Sprint Features and Launches in Modules\n\nSome initiatives take three or four sprints to ship. Open **Modules** in the project sidebar (`/projects/{key}/modules`) to organize tickets around customer-facing capabilities instead of calendar weeks.\n\n![Modules and Feature Milestones View](images/25-modules-milestones.png)\n\n### Organizing Work with Modules\n\n- **Create a Module:** Enter a **Module Name**, pick a **Status** (`Planned (Default)`, `Backlog`, `In Progress`, `Paused`, `Completed`, or `Cancelled`), and expand **Optional Dates & Description** to add a **Start Date**, **Target Date**, and Markdown **Description**.\n- **Slice Boards by Module:** On your project Board (`?layout=board`), set **Group** or **Sub-group** to `Module` to see every column split by feature track, or press `M` on any focused ticket to assign a Module in one keystroke.\n- **Filter Everything to One Launch:** Click **View module work items ->** on any Module card to open the filtered Board, Table, Calendar, or Timeline for just that initiative.\n\n---\n\n## Viewing Target Dates and Dependencies on the Timeline\n\nOnce tickets inside your Cycles and Modules have start and due dates, switch to **Timeline** (`?layout=timeline`) to turn those dates into a visual release roadmap.\n\n![Timeline View with Dependency Arrows](images/38-timeline-blocks-arrows.png)\n\n- **Zoom Out to Quarter or In to Day:** Switch between **Day**, **Week**, and **Quarter** scales and click **Today** to stay oriented during release reviews.\n- **Spot Blockers Early:** Enable **Show BLOCKS arrows** to trace upstream dependencies across teams and modules before a slipped task stalls a launch.\n- **Adjust Dates Directly:** Drag schedule bars or resize handles (`Start` / `Due`) right on the timeline canvas, or press `ArrowLeft`/`ArrowRight` (and `Shift+ArrowLeft`/`Shift+ArrowRight`) on any focused bar.\n\n---\n\n## Default Modules and Toggling Cycles/Modules per Project\n\nNot every project needs both sprints and milestones. A fast-moving ops queue might use only a Kanban board, while a product team uses both Cycles and Modules.\n\n![Project Settings General Tab showing Project Icon, Name, and Metadata Controls](images/54-project-settings-studio.png)\n\n### Turning Cycles or Modules On and Off\n\n1. Open **Project Settings -> Standard -> Features**.\n2. Set **Cycles** and **Modules** independently to `Inherit (On/Off)`, `Enabled`, or `Disabled`.\n3. Disabling a feature hides it cleanly from the sidebar, Command Palette, filter bar, and quick-create modal without deleting any existing sprint or module data.\n\n### Auto-Attaching Default Modules to New Tickets\n\n1. Open **Project Settings -> Standard -> General**.\n2. Ensure **Enable Modules for this project** is checked.\n3. Under **Default Modules**, check any modules that should be automatically attached to newly created work items in that project (for example, routing all intake tickets in an infrastructure project into a `Platform Triage` module).\n"
  },
  {
    "slug": "sticky-notes-and-project-docs",
    "title": "Sticky Notes, Project Docs, and One-Click AI Spec Promotion",
    "category": "informational",
    "track": "Boards, Sprints & Docs",
    "subtrack": "Stickies & Nested Docs",
    "audience": "Product Managers & Technical Writers",
    "order": 8,
    "summary": "Stop scattering engineering context across paid wiki tools, disconnected sticky-note boards, and stale chat threads. \ud83d\udc4dkanban combines color-coded **Project Stickies**, **nested Project and Workspace Docs**, and **one-click AI promotion** in one connected workspace so rough brainstorms turn into versioned specifications without losing permissions, diagrams, or ticket links.",
    "sections": [
      {
        "id": "color-coded-project-stickies-for-fast-ideation",
        "title": "Color-Coded Project Stickies for Fast Ideation",
        "level": 2
      },
      {
        "id": "how-stickies-keep-brainstorms-organized",
        "title": "How Stickies Keep Brainstorms Organized",
        "level": 3
      },
      {
        "id": "one-click-ai-sticky-to-doc-promotion",
        "title": "One-Click AI Sticky-to-Doc Promotion",
        "level": 2
      },
      {
        "id": "when-kanban-suggests-promoting-a-note",
        "title": "When \ud83d\udc4dkanban Suggests Promoting a Note",
        "level": 3
      },
      {
        "id": "the-promotion-workflow-and-preview-modal",
        "title": "The Promotion Workflow and Preview Modal",
        "level": 3
      },
      {
        "id": "nested-project-and-workspace-docs-three-pane-editor",
        "title": "Nested Project and Workspace Docs (Three-Pane Editor)",
        "level": 2
      },
      {
        "id": "inside-the-three-pane-documentation-workspace",
        "title": "Inside the Three-Pane Documentation Workspace",
        "level": 3
      },
      {
        "id": "highlight-to-ticket-linking",
        "title": "Highlight-to-Ticket Linking",
        "level": 2
      },
      {
        "id": "visual-version-history-and-one-click-restore",
        "title": "Visual Version History and One-Click Restore",
        "level": 2
      },
      {
        "id": "under-the-hood-tree-storage-and-link-integrity",
        "title": "Under the Hood: Tree Storage and Link Integrity",
        "level": 2
      }
    ],
    "content": "# Sticky Notes, Project Docs, and One-Click AI Spec Promotion\n\nStop scattering engineering context across paid wiki tools, disconnected sticky-note boards, and stale chat threads. \ud83d\udc4dkanban combines color-coded **Project Stickies**, **nested Project and Workspace Docs**, and **one-click AI promotion** in one connected workspace so rough brainstorms turn into versioned specifications without losing permissions, diagrams, or ticket links.\n\n---\n\n## Color-Coded Project Stickies for Fast Ideation\n\nCapture meeting notes, architecture sketches, and sprint checklists in seconds on an interactive masonry board at `/stickies` (Workspace Stickies) or `/projects/<PROJECT_KEY>/overview` (Project Overview Stickies).\n\n![Workspace Stickies Grid showing Color-Coded Notes and a Promoted-to-Doc Stub](images/33-stickies-palette-grid.png)\n\n### How Stickies Keep Brainstorms Organized\n\n- **Six Color Categories:** Click any of the six color swatches on a card header to tag notes visually as **Amber**, **Mint**, **Sky**, **Lavender**, **Coral**, or **Slate**.\n- **Inline Markdown Toolbar:** Format bold, italics, inline code, links, task checklists, Mermaid diagrams, and attachments directly inside any card.\n- **Instant Autosave:** Changes save automatically after 1 second (`1000ms`) of idle time or immediately when you click outside the card, and broadcast to teammates over WebSockets in under 50ms.\n- **Zero-Clutter Archival:** Once a sticky is promoted into a formal document, it collapses into a tidy `Promoted to Doc` stub with **Open Doc** and **Unarchive Copy** actions so your ideation board stays clean.\n\n![Project Stickies and Smart Promotion Modal](images/10-stickies-and-doc-promotion.png)\n\n---\n\n## One-Click AI Sticky-to-Doc Promotion\n\nWhen a quick note grows into a real design proposal, \ud83d\udc4dkanban automatically surfaces a promotion nudge instead of forcing you to copy-paste text into a separate wiki.\n\n```mermaid\nflowchart TD\n    Sticky[\"Scratchpad Sticky Note (Markdown and initial thoughts)\"] --> Heuristics[\"Complexity Check (more than 600 chars, more than 10 lines, 2+ headings, table/Mermaid/SVG/long code block, or 3+ links/tickets)\"]\n    Heuristics -->|\"Threshold reached\"| RecPill[\"Promotion Recommended Nudge\"]\n    RecPill -->|\"Click Promote to Doc\"| AIStudio[\"Promote Sticky to Document Modal (AI drafts title, summary, and sections)\"]\n    AIStudio --> Confirm[\"Review in Edit Markdown or Rendered Preview and click Confirm Promotion\"]\n    Confirm --> NewDoc[\"New Nested Doc Created (ACL grants preserved)\"]\n    Confirm --> Link[\"Typed PROMOTED_TO_DOC Backlink Recorded\"]\n    Confirm --> Archive[\"Original Sticky Converts to Promoted Stub\"]\n```\n\n### When \ud83d\udc4dkanban Suggests Promoting a Note\n\nBehind the scenes, \ud83d\udc4dkanban watches five structural signals outside code fences:\n- Note length exceeds `600` characters or `10` lines.\n- Two or more headings (`## `) appear in the note.\n- You add a Markdown table, Mermaid diagram, SVG reference, or a code block longer than `6` lines.\n- You reference `3` or more external links or ticket keys (such as `[KAN-142]`).\n\nIf you are not ready to promote yet, you can snooze the prompt; \ud83d\udc4dkanban stays quiet until the note grows by at least 1.5x.\n\n### The Promotion Workflow and Preview Modal\n\nClicking **Promote to Doc** opens the **Promote Sticky to Document** modal, where \ud83d\udc4dkanban drafts a clean document structure and Mermaid flow preview from your rough notes:\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor User as Engineer or Manager\n    participant Sticky as Stickies Board\n    participant Modal as Promote Sticky Modal\n    participant AI as AI Engine (or Offline Fallback)\n    participant DB as Workspace Database\n\n    User->>Sticky: Click Promote to Doc\n    Sticky->>Modal: Open Promote Sticky to Document preview\n    Modal->>AI: Draft title, structured Markdown, and diagram\n    AI-->>Modal: Return structured proposal (or deterministic offline preview)\n    User->>Modal: Switch between Edit Markdown and Rendered Preview\n    User->>Modal: Click Confirm Promotion\n    Modal->>DB: Create Doc and copy explicit ACL grants verbatim\n    Modal->>DB: Record bidirectional PROMOTED_TO_DOC link\n    Modal->>DB: Mark origin sticky as promoted stub\n    DB-->>Sticky: Update board in real time with Open Doc link\n```\n\n![AI Sticky to Doc Promotion Preview Modal](images/40-ai-sticky-doc-promotion-modal.png)\n\n1. **Edit Markdown or Rendered Preview:** Inspect the AI-structured heading hierarchy and Mermaid diagram, edit any line inline, or flip to **Rendered Preview** before saving.\n2. **Permissions Preserved Automatically:** Every explicit user, group, or agent access grant (`\ud83d\udee1\ufe0f`) on the original sticky is copied verbatim onto the new Doc.\n3. **Permanent Traceability:** \ud83d\udc4dkanban records a bidirectional link (`PROMOTED_TO_DOC`) between the archived sticky stub and the live Doc, while keeping **Open Doc** and **Unarchive Copy** one click away.\n\n---\n\n## Nested Project and Workspace Docs (Three-Pane Editor)\n\nLong-lived architecture specs, onboarding playbooks, and runbooks live in Project Docs (`/projects/<PROJECT_KEY>/docs`) and Workspace Docs (`/workspace/docs`).\n\n![Hierarchical Docs Tree and Outline View](images/11-docs-hierarchy-view.png)\n\n### Inside the Three-Pane Documentation Workspace\n\n- **Left Pane (Nested Page Tree):** Browse expandable folders and child pages under **PAGES**, create nested sub-pages with **+ New Doc**, and drag or move branches without breaking links.\n- **Center Pane (Distraction-Free Editor & Toolbar):** See breadcrumbs, copy raw source with **Copy Markdown**, check the current version pill (`v2`), inspect page permissions (`\ud83d\udee1\ufe0f`), toggle the right rail, and edit Markdown with live zoomable Mermaid diagrams (`Edit Mermaid`, `- 100% +`, `Copy`, download, and fullscreen).\n- **Right Pane (Live Outline & Linked Work Items):** The **Outline** tab extracts `H1` through `H3` headings in real time for instant section jumps, and lists **Linked Work Items** with a **+ Link Issue** picker.\n\n![Three-Pane Interactive Documentation Editor](images/32-docs-three-pane-editor.png)\n\n```mermaid\ngraph TD\n    Root[\"Root (Project Docs)\"]\n    Arch[\"architecture\"]\n    API[\"api\"]\n    Sec[\"security\"]\n    Perf[\"perf\"]\n    REST[\"rest\"]\n    MCPDoc[\"mcp\"]\n\n    Root --> Arch\n    Root --> API\n    Arch --> Sec\n    Arch --> Perf\n    API --> REST\n    API --> MCPDoc\n```\n\n---\n\n## Highlight-to-Ticket Linking\n\nSpecs only stay accurate when requirements stay connected to engineering work. Highlight any phrase or sentence (`3` or more characters) inside a Doc and a floating action button appears right above your selection:\n\n1. Click the floating button to open the pre-filled ticket modal.\n2. \ud83d\udc4dkanban sets the first line of your selection as the ticket summary and quotes the full highlighted passage (up to `4,000` characters) inside the ticket description.\n3. Save to create the ticket and automatically attach a bidirectional link (`RELATES_TO` / `VERIFIED_BY_DOC`) visible in both the ticket and the Doc's **Linked Work Items** rail.\n\n---\n\n## Visual Version History and One-Click Restore\n\nEvery save appends an immutable snapshot so teams can review edits, audit compliance changes, and roll back mistakes without losing newer revisions.\n\n![Docs Version History Rail showing Line-by-Line Diff Preview and One-Click Restore](images/41-docs-pageversion-diff-restore.png)\n\n- **History Tab:** Switch the right rail from **Outline** to **History** to browse every saved snapshot (`v1`, `v2`, and beyond) with timestamp and author ID.\n- **Three Inspection Modes:** Toggle between **Diff vs Current** (green additions, red deletions, and `+N -M lines changed` summary), **Preview**, and **Raw Content**.\n- **One-Click Restore:** Click **Restore v1** (or any prior snapshot) to restore earlier content as a brand-new head version, keeping the full audit timeline intact.\n\n---\n\n## Under the Hood: Tree Storage and Link Integrity\n\nFor infrastructure engineers and database reviewers evaluating how Docs scale without slow recursive joins:\n\n- **Indexed Nested Page Paths:** Nested document paths (`workspace_1.project_kan.architecture.security`) are stored in indexed hierarchical path columns inside PostgreSQL, delivering sub-millisecond subtree queries, ancestor lookups, and database-enforced cycle prevention.\n- **Immutable `page_versions` Snapshots:** Document history writes append-only snapshots to `page_versions`, preventing destructive overwrites.\n- **Audited Graph Edges:** Sticky-to-Doc promotions (`PROMOTED_TO_DOC`) and Highlight-to-Ticket links (`RELATES_TO` / `VERIFIED_BY_DOC`) are stored as typed `object_links` audited across the workspace. See [How Connected Tickets, Docs, and Link Auditing Work](Object-Graph-and-Link-Auditing-Architecture) for the full database internals and link-auditor model.\n"
  },
  {
    "slug": "markdown-editor-diagrams-and-ai-autocomplete",
    "title": "Rich Markdown Editor, Live Diagrams, and Inline AI Autocomplete",
    "category": "informational",
    "track": "Boards, Sprints & Docs",
    "subtrack": "Editor, Mermaid & AI Assist",
    "audience": "Authors & Engineers",
    "order": 9,
    "summary": "Write specifications, bug reports, comments, and sticky notes in one fast editor that saves 100% portable UTF-8 Markdown, converts messy rich-text pastes cleanly, renders interactive Mermaid diagrams in place, and offers quiet inline AI autocomplete (`\u2728`) without popups or per-seat AI fees.",
    "sections": [
      {
        "id": "one-portable-markdown-editor-everywhere",
        "title": "One Portable Markdown Editor Everywhere",
        "level": 2
      },
      {
        "id": "key-editing-highlights",
        "title": "Key Editing Highlights",
        "level": 3
      },
      {
        "id": "live-mermaid-diagrams-and-zoomable-media",
        "title": "Live Mermaid Diagrams and Zoomable Media",
        "level": 2
      },
      {
        "id": "pause-to-preview-inline-ai-autocomplete",
        "title": "Pause-to-Preview Inline AI Autocomplete (\u2728)",
        "level": 2
      },
      {
        "id": "how-pause-to-preview-works",
        "title": "How Pause-to-Preview Works",
        "level": 3
      },
      {
        "id": "accepting-typing-through-and-right-click-shortcuts",
        "title": "Accepting, Typing Through, and Right-Click Shortcuts",
        "level": 2
      },
      {
        "id": "automatic-secret-redaction-and-100-offline-ollama-support",
        "title": "Automatic Secret Redaction and 100% Offline Ollama Support",
        "level": 2
      },
      {
        "id": "under-the-hood-architecture-and-editor-limits",
        "title": "Under the Hood: Architecture and Editor Limits",
        "level": 2
      }
    ],
    "content": "# Rich Markdown Editor, Live Diagrams, and Inline AI Autocomplete\n\nWrite specifications, bug reports, comments, and sticky notes in one fast editor that saves 100% portable UTF-8 Markdown, converts messy rich-text pastes cleanly, renders interactive Mermaid diagrams in place, and offers quiet inline AI autocomplete (`\u2728`) without popups or per-seat AI fees.\n\n---\n\n## One Portable Markdown Editor Everywhere\n\nIn \ud83d\udc4dkanban, ticket summaries, descriptions, comments, sticky notes, and project docs all share one unified Markdown editor. You never fight proprietary block-JSON exports or mismatched formatting toolbars.\n\n![Fullscreen Issue View showing the Activity Stream and Markdown Comment Composer Toolbar](images/39-fullscreen-issue-view.png)\n\n### Key Editing Highlights\n\n- **Type Markdown Naturally:** Start lines with `# ` through `###### ` for headings, `- ` or `1. ` for lists, `- [ ] ` for task checklists, `> ` for blockquotes, `---` for dividers, or wrap `**bold**`, `*italic*`, `~~strike~~`, and `` `code` `` inline.\n- **Instant Raw Markdown Toggle:** Press `Cmd/Ctrl+Shift+M` (or click the raw Markdown toggle in the toolbar) to inspect or edit the exact UTF-8 Markdown source at any time.\n- **Clean Paste from Notion, Confluence, Google Docs, and IDEs:**\n  - Pasting rich HTML (tables, lists, headings, code blocks) automatically converts to clean GitHub-Flavored Markdown while stripping hidden-DOM prompt-injection nodes and invisible Unicode control characters.\n  - Pasting syntax-highlighted code from VS Code or JetBrains IDEs drops wrapper HTML cleanly into fenced code blocks.\n  - Pasting or dropping images (PNG, JPEG, WebP, AVIF, GIF, or sanitized SVG up to `25 MiB`) uploads them securely as `attachment://att_<uuid>` links.\n  - **Two-Step Undo (`Cmd/Ctrl+Z`):** Undo once to inspect or adjust paste conversion, or undo again to remove the pasted content completely.\n\n---\n\n## Live Mermaid Diagrams and Zoomable Media\n\nSkip separate diagramming subscriptions. Type a fenced ```` ```mermaid ```` block anywhere in a ticket description, comment, sticky note, or doc, and \ud83d\udc4dkanban renders it live inside an isolated browser Web Worker.\n\n![Ticket Description Rendering Interactive Mermaid Architecture Diagram](images/31-mermaid-rendered-ticket.png)\n\n- **Interactive Diagram Viewport:** Pan and zoom smoothly from `10%` to `800%` using `- 100% +` controls, switch backdrops (theme, light, dark, or checkerboard), click **Copy**, download the SVG, open the fullscreen lightbox, or click **Edit Mermaid** to update diagram syntax inline.\n- **Safe Client-Side Rendering:** Diagrams render inside an isolated Web Worker with a `1,500ms` timeout and strict complexity bounds (up to `400` nodes, `1,000` edges, and `64 KB` source), falling back to a calm code block notice if syntax is incomplete.\n- **Mobile-Ready Inspection:** On smaller screens, tapping the expand icon launches a dedicated full-screen touch diagram viewer.\n\n---\n\n## Pause-to-Preview Inline AI Autocomplete (`\u2728`)\n\nMost AI writing tools interrupt your flow with modal boxes or slow chat sidebars. \ud83d\udc4dkanban keeps AI completely invisible while you type, then gently previews a continuation right ahead of your cursor when you pause.\n\n![Editor Showing Live Mermaid Diagram and Inline AI Sparkle Autocomplete](images/12-editor-mermaid-and-sparkle.png)\n\n### How Pause-to-Preview Works\n\n1. **Silent While Typing:** Once you type at least `4` printable characters, \ud83d\udc4dkanban waits quietly until you pause for `320ms`.\n2. **Context-Aware Preview:** After `320ms` of inactivity, the editor sends up to `1,500` characters before your cursor (`prefix`) and `500` characters after it (`suffix`) through the secret scrubber to your configured LLM.\n3. **Zero-Reflow Ghost Text:** A subtle `\u2728` badge appears at the cursor alongside muted inline ghost text showing the suggested completion without shifting your layout.\n\n```mermaid\nstateDiagram-v2\n    [*] --> Typing\n    Typing --> Fetching: \"Pause 320ms after 4+ chars\"\n    Fetching --> Typing: \"New keystroke aborts request\"\n    Fetching --> Previewing: \"Ghost text and sparkle badge ready\"\n    Previewing --> Accepted: \"Tab or click / right-click sparkle\"\n    Previewing --> Previewing: \"Type matching chars to advance\"\n    Previewing --> Dismissed: \"Escape, cursor move, or mismatch\"\n    Accepted --> [*]\n    Dismissed --> [*]\n```\n\n---\n\n## Accepting, Typing Through, and Right-Click Shortcuts\n\nYou stay in full control of what enters your document, and native browser menus like spellcheck and copy/paste always remain accessible.\n\n| Action | How to Trigger It | Behavior |\n| :--- | :--- | :--- |\n| **Accept Full Suggestion** | `Tab` or click `\u2728` badge | Inserts the entire ghost-text completion cleanly into your document. |\n| **Advance Word / Character-by-Character** | Keep typing matching text | Advances smoothly through the ghost text as you type, accepting only the portion you want. |\n| **Quick-Accept Near Cursor** | Right-click `\u2728` badge or within `28px` of caret | Accepts immediately when no text is selected and cursor is not over a spelling error. |\n| **Open Native Context Menu** | `Shift + Right-Click` (or select text / right-click `> 28px` away / over spelling error) | Preserves your standard browser Copy, Cut, Paste, and Spellcheck menu. |\n| **Dismiss Suggestion** | `Escape`, move cursor, or type different text | Clears the ghost text and returns immediately to normal editing. |\n\n---\n\n## Automatic Secret Redaction and 100% Offline Ollama Support\n\nSending half-written engineering specs to cloud LLMs creates real credential-leak risk if someone pastes an API token or config snippet. \ud83d\udc4dkanban enforces privacy safeguards before any completion request leaves your machine:\n\n- **Pre-Flight Secret Scrubbing:** Every prefix and suffix is scanned in memory before LLM dispatch. High-entropy patterns (AWS keys, GitHub tokens, Bearer headers, JWTs, and private keys) are automatically replaced with `[REDACTED_SECRET]`, and invisible Unicode Tag/BiDi characters are stripped.\n- **100% Local Ollama & Air-Gap Mode:** Point your workspace to a local **Ollama** instance in **AI & Agents** settings (or enable Air-Gap Mode) to keep all inline completions inside your private network with zero external egress.\n- **Provider-Aware Timeouts:** Cloud providers (OpenAI / Gemini) enforce a `1,500ms` time-to-first-token budget (`KANBAN_SPARKLE_CLOUD_TIMEOUT_MS`); local Ollama defaults to `3,000ms` (`KANBAN_SPARKLE_OLLAMA_TIMEOUT_MS`) so slower local models never drop prematurely. Slow or timed-out requests cancel silently with zero UI disruption.\n\n---\n\n## Under the Hood: Architecture and Editor Limits\n\n- **Streaming Endpoint:** `POST /api/v1/sparkle/complete` streams bounded Server-Sent Events (`8 KiB` response cap, `48` max output tokens, `400` character output cap) with `AbortController` cancellation on every new keystroke.\n- **Surface UTF-8 Size Limits:** `sticky` (`64 KiB`), `summary` (`64 KiB`), `comment` (`256 KiB`), `description` (`1 MiB`), and `doc` (`1 MiB`).\n- **Context & Sanitization Guarantees:** Completions use surrounding text context before and after the cursor after in-memory secret redaction. For full sanitization, paste-jacking protection, and media proxy internals, see [Markdown Sanitization, Paste Protection, and Image Proxy](Markdown-Sanitization-and-Media-Security).\n"
  },
  {
    "slug": "custom-fields-and-calculated-metrics",
    "title": "Custom Fields, Formulas, and Computed Badges",
    "category": "guide",
    "track": "Boards, Sprints & Docs",
    "subtrack": "Custom Fields & Formulas",
    "audience": "Project & Workspace Admins",
    "order": 10,
    "summary": "Extend any project with manual attributes (dropdowns, dates, URLs, numbers) or self-updating calculated metrics (SLA countdowns, sub-task completion percentages, blocker flags, and CVSS severity pills) rendered directly on Kanban cards, ticket sidebars, and editable spreadsheet tables without third-party plugins.",
    "sections": [
      {
        "id": "what-custom-fields-do-and-where-values-appear",
        "title": "What Custom Fields Do and Where Values Appear",
        "level": 2
      },
      {
        "id": "manual-fields-vs-auto-calculated-formulas",
        "title": "Manual Fields vs Auto-Calculated Formulas",
        "level": 2
      },
      {
        "id": "field-modes",
        "title": "Field Modes",
        "level": 3
      },
      {
        "id": "editable-types",
        "title": "Editable Types",
        "level": 3
      },
      {
        "id": "three-ready-to-copy-formula-recipes",
        "title": "Three Ready-to-Copy Formula Recipes",
        "level": 2
      },
      {
        "id": "recipe-1-priority-sla-turnaround-days",
        "title": "Recipe 1: Priority SLA Turnaround Days",
        "level": 3
      },
      {
        "id": "recipe-2-sub-issue-progress-percentage",
        "title": "Recipe 2: Sub-Issue Progress Percentage",
        "level": 3
      },
      {
        "id": "recipe-3-sla-breach-and-risk-severity-pill",
        "title": "Recipe 3: SLA Breach and Risk Severity Pill",
        "level": 3
      },
      {
        "id": "safe-formula-variables-and-built-in-functions",
        "title": "Safe Formula Variables and Built-In Functions",
        "level": 3
      },
      {
        "id": "choosing-between-execution-tiers",
        "title": "Choosing Between Execution Tiers",
        "level": 3
      },
      {
        "id": "all-seven-supported-output-formats-and-schemas",
        "title": "All Seven Supported Output Formats and Schemas",
        "level": 2
      },
      {
        "id": "text",
        "title": "1. text",
        "level": 3
      },
      {
        "id": "number",
        "title": "2. number",
        "level": 3
      },
      {
        "id": "badge",
        "title": "3. badge",
        "level": 3
      },
      {
        "id": "severity-pill",
        "title": "4. severity_pill",
        "level": 3
      },
      {
        "id": "url",
        "title": "5. url",
        "level": 3
      },
      {
        "id": "markdown-snippet",
        "title": "6. markdown_snippet",
        "level": 3
      },
      {
        "id": "json-table",
        "title": "7. json_table",
        "level": 3
      },
      {
        "id": "safe-dry-run-testing-with-test-execute",
        "title": "Safe Dry-Run Testing with Test Execute",
        "level": 2
      },
      {
        "id": "advanced-scripts-and-two-admin-mfa-sign-off",
        "title": "Advanced Scripts and Two-Admin MFA Sign-Off",
        "level": 2
      },
      {
        "id": "dual-control-escalation-approval",
        "title": "Dual-Control Escalation Approval",
        "level": 3
      },
      {
        "id": "custom-field-editor-controls-reference",
        "title": "Custom Field Editor Controls Reference",
        "level": 2
      },
      {
        "id": "display-name",
        "title": "Display Name",
        "level": 3
      },
      {
        "id": "slug",
        "title": "Slug",
        "level": 3
      },
      {
        "id": "flavors",
        "title": "Flavors",
        "level": 3
      },
      {
        "id": "output-formats",
        "title": "Output Formats",
        "level": 3
      },
      {
        "id": "format-metadata",
        "title": "Format Metadata",
        "level": 3
      },
      {
        "id": "script-source",
        "title": "Script Source",
        "level": 3
      },
      {
        "id": "sandbox-tier",
        "title": "Sandbox Tier",
        "level": 3
      },
      {
        "id": "target-scope",
        "title": "Target Scope",
        "level": 3
      },
      {
        "id": "credential-mode",
        "title": "Credential Mode",
        "level": 3
      },
      {
        "id": "egress-allowlist",
        "title": "Egress Allowlist",
        "level": 3
      },
      {
        "id": "aal2-stepup",
        "title": "AAL2 Stepup",
        "level": 3
      },
      {
        "id": "approvals",
        "title": "Approvals",
        "level": 3
      }
    ],
    "content": "# Custom Fields, Formulas, and Computed Badges\n\nExtend any project with manual attributes (dropdowns, dates, URLs, numbers) or self-updating calculated metrics (SLA countdowns, sub-task completion percentages, blocker flags, and CVSS severity pills) rendered directly on Kanban cards, ticket sidebars, and editable spreadsheet tables without third-party plugins.\n\n---\n\n## What Custom Fields Do and Where Values Appear\n\nCustom Fields attach structured team metadata and live calculated badges to every ticket in a project. Once configured under **Project Settings -> Advanced -> Custom Fields**, values update automatically and appear everywhere your team works:\n\n![Custom Fields on Ticket Properties Rail](images/36-rail-custom-fields.png)\n\n- **Ticket Properties Rail:** Editable fields (`Release Train`, `Story Points`, dates, dropdowns) appear in the main right-hand sidebar, while admin-defined calculated badges appear under **Advanced Properties -> Custom Fields** with a one-click recalculate (`\u21bb`) trigger.\n- **Spreadsheet Table View:** Add custom fields as sortable columns in **Table** view to compare SLA statuses, story points, or risk levels across dozens of tickets at once, or edit values inline.\n- **Kanban Board Cards:** Display compact badges, severity pills, or monospace tags directly on board cards for fast standup triage.\n- **Search and Saved Filters:** Filter boards and tables by custom field values to isolate overdue SLAs or `CRITICAL` items in one click.\n\n![Inline Editing Across Spreadsheet Table Columns](images/37-table-inline-editing.png)\n\n---\n\n## Manual Fields vs Auto-Calculated Formulas\n\nOpen **Project Settings -> Advanced -> Custom Fields** and click **+ New Field** (or pick one of the **1-Click Starter Presets**) to choose between manual data entry and live computation.\n\n![Custom Fields Studio with Starter Presets and Flavor Selector](images/14-custom-fields-studio.png)\n\n### Field Modes\n\nCustom fields support two modes:\n- **Editable Value:** Interactive per-ticket fields edited directly by project members on the ticket sidebar, spreadsheet table, and API.\n- **Scripted / Computed:** Read-only calculated values computed automatically from a static scalar, a safe single-ticket formula, a compiled WebAssembly module, or an isolated container script.\n\n### Editable Types\n\nWhen you choose **Editable Value**, you can select from seven validated field types:\n- `text`: Single-line strings with optional length caps, prefix, or monospace display.\n- `url`: Validated hyperlinks restricted to allowed schemes (`https`) and optional host allowlists.\n- `number`: Integers or decimals with precision controls and unit suffixes (such as `hrs`, `pts`, or `%`).\n- `select` (`single_select`): Dropdown menu with color-coded option pills.\n- `multi_select`: Tag-style multi-value selector with maximum selection limits.\n- `date`: Standardized ISO calendar date picker.\n- `boolean`: Toggle or checkbox with customizable true/false labels (such as `Yes` / `No`).\n\n---\n\n## Three Ready-to-Copy Formula Recipes\n\nClick **+ New Field**, pick **Scripted / Computed**, set **Field Flavor** to **Formula**, and paste any of these verified expressions directly into **Script Source Code** (with or without a leading `formula:` prefix).\n\n![Custom Field Editor Basic Configuration](images/slice5-custom-fields-editor-tier-a-desktop-1440x900-light.png)\n\n### Recipe 1: Priority SLA Turnaround Days\n\nCompute target SLA days directly from ticket priority:\n\n- **Field Name:** `Priority SLA Days`\n- **Identifier Slug:** `priority-sla-days`\n- **Field Flavor:** `formula`\n- **Output Format:** `number` (`{\"maximum_fraction_digits\": 0, \"unit_suffix\": \"d\", \"min_value\": 1, \"max_value\": 30}`)\n- **Script Source:**\n  ```python\n  1 if priority == 'URGENT' else 3 if priority == 'HIGH' else 7 if priority == 'MEDIUM' else 14\n  ```\n\n### Recipe 2: Sub-Issue Progress Percentage\n\nShow live child-task completion percentage on parent tickets and board cards:\n\n- **Field Name:** `Sub-Issue Completion %`\n- **Identifier Slug:** `sub-issue-completion`\n- **Field Flavor:** `formula`\n- **Output Format:** `number` (`{\"maximum_fraction_digits\": 1, \"unit_suffix\": \"%\", \"min_value\": 0.0, \"max_value\": 100.0}`)\n- **Script Source:**\n  ```python\n  round((completed_sub_issue_count * 100.0) / sub_issue_count, 1) if sub_issue_count > 0 else (100.0 if state in ('DONE', 'Done') else 0.0)\n  ```\n\n### Recipe 3: SLA Breach and Risk Severity Pill\n\nHighlight overdue or urgent tickets with a standardized color-coded risk pill:\n\n- **Field Name:** `SLA Risk Pill`\n- **Identifier Slug:** `sla-risk-pill`\n- **Field Flavor:** `formula`\n- **Output Format:** `severity_pill` (`{}`)\n- **Script Source:**\n  ```python\n  {\"level\": \"critical\", \"score\": 9.5, \"label\": \"SLA Breached\"} if ((days_until_due is not None and days_until_due < 0) or priority == \"URGENT\") else ({\"level\": \"high\", \"score\": 7.5, \"label\": \"Due Soon\"} if ((days_until_due is not None and days_until_due <= 2) or priority == \"HIGH\") else {\"level\": \"low\", \"score\": 2.0, \"label\": \"Within SLA\"})\n  ```\n\n### Safe Formula Variables and Built-In Functions\n\nFormulas accept both Python expressions (`a if cond else b`) and JavaScript ternaries (`cond ? a : b`, `===`, `!==`), and can reference ticket properties as either `issue.<field>` or `<field>` directly:\n\n| Variable | Type | Description |\n| :--- | :--- | :--- |\n| `id` | `str` | Ticket UUID |\n| `key` | `str` | Human-readable key (for example `KAN-32`) |\n| `summary` | `str` | Ticket title |\n| `description_markdown` | `str` | Raw Markdown body |\n| `state` | `str` | Current workflow column name (for example `In Progress`) |\n| `state_group` | `str` | Workflow stage category (`backlog`, `unstarted`, `started`, `completed`, `cancelled`) |\n| `priority` | `str` | Uppercase priority (`URGENT`, `HIGH`, `MEDIUM`, `LOW`, `NONE`) |\n| `priority_slug` | `str` | Lowercase priority slug (`urgent`, `high`, `medium`, `low`, `none`) |\n| `priority_label` | `str` | Display priority label (`Urgent`, `High`, etc.) |\n| `start_date` | `str` or `None` | ISO start date |\n| `due_date` | `str` or `None` | ISO due date |\n| `days_until_due` | `int` or `None` | Days remaining until due date (negative when overdue) |\n| `blocker_count` | `int` | Count of active `BLOCKED_BY` links on the ticket |\n| `sub_issue_count` | `int` | Total child sub-issues |\n| `completed_sub_issue_count` | `int` | Child sub-issues in `completed` stage |\n| `labels` | `list[str]` | Assigned label names |\n\n**Allowed Functions:** `round`, `int`, `float`, `min`, `max`, `len`, `abs`, `str`. Imports, filesystem access, dunder attribute lookups, and network calls are blocked at the AST layer (`<= 64` AST nodes, depth `<= 8`).\n\n### Choosing Between Execution Tiers\n\nFor **Scripted / Computed** fields, click **Compare Flavors** to pick the lightest execution model that fits your metric:\n\n| Tier / Flavor | Latency Budget | Single-Container Standalone | Multi-Container Compose | Best Used For |\n| :--- | :--- | :--- | :--- | :--- |\n| **Scalar (`scalar`)** | `<1ms` | Supported | Supported | Static environment pins, constant labels, default release tags |\n| **Formula (`formula`)** | `<5ms` | Supported | Supported | Math, SLA countdowns, conditionals, blocker flags, sub-task completion % |\n| **WebAssembly (`wasm`)** | `<25ms` | Supported | Supported | Deterministic compiled C, Rust, or AssemblyScript scoring (such as CVSS 3.1/4.0) |\n| **Isolated Sandbox (`nsjail`)** | `<=3,000ms` | **Gated (Unavailable)** | Supported | Cross-issue project rollups or external Git/PR lookups requiring allowlisted network egress |\n\n**Standalone vs Multi-Container Gating:** In Single-Container Standalone mode, `scalar`, `formula`, and `wasm` run natively out of the box. Attempting to create or run an `nsjail` field in Standalone mode fails closed with HTTP `422 SANDBOX_UNAVAILABLE_IN_STANDALONE`, and the UI badges `nsjail` options with **Multi-Container Compose Required**. Imported backups keep pre-existing `nsjail` definitions inspectable until you promote to Multi-Container Compose.\n\n---\n\n## All Seven Supported Output Formats and Schemas\n\nEvery computed custom field validates and renders its result through one of seven built-in display styles:\n\n![Custom Fields Structured Format Configuration](images/slice5-custom-fields-structured-format-desktop-1440x900-light.png)\n\n### 1. `text`\nSingle-line string with optional prefix, max length, and monospace typography.\n```json\n{\n  \"format\": \"text\",\n  \"max_length\": 128,\n  \"prefix\": \"REF-\",\n  \"monospace\": true\n}\n```\n\n### 2. `number`\nInteger or floating-point metric with decimal precision, unit suffix, and min/max bounds.\n```json\n{\n  \"format\": \"number\",\n  \"maximum_fraction_digits\": 2,\n  \"unit_suffix\": \" hrs\",\n  \"min_value\": 0.0,\n  \"max_value\": 1000.0\n}\n```\n\n### 3. `badge`\nStatus pill with semantic color token (`neutral`, `info`, `success`, `warning`, `danger`, `accent`) and an explicit allowlist of valid labels.\n```json\n{\n  \"format\": \"badge\",\n  \"color_token\": \"warning\",\n  \"allowed_labels\": [\"LOW\", \"ELEVATED\", \"CRITICAL\"]\n}\n```\n\n### 4. `severity_pill`\nRisk and vulnerability pill expecting `\"level\"` (`\"low\"`, `\"medium\"`, `\"high\"`, `\"critical\"`), optional numeric `\"score\"` (`0.0` to `10.0`), and optional plain-text `\"label\"` (up to `32` characters, zero HTML).\n```json\n{\n  \"format\": \"severity_pill\"\n}\n```\n\n### 5. `url`\nSanitized external link validated against allowed URI schemes and host suffixes.\n```json\n{\n  \"format\": \"url\",\n  \"allowed_schemes\": [\"https\"],\n  \"allowed_host_suffixes\": [\"github.com\", \"gitlab.com\"]\n}\n```\n\n### 6. `markdown_snippet`\nSanitized inline Markdown snippet rendered safely up to `2,000` characters.\n```json\n{\n  \"format\": \"markdown_snippet\",\n  \"max_chars\": 2000\n}\n```\n\n### 7. `json_table`\nStructured multi-row table rendered directly on the ticket view.\n```json\n{\n  \"format\": \"json_table\",\n  \"columns\": [\n    {\"key\": \"metric\", \"label\": \"Metric\"},\n    {\"key\": \"value\", \"label\": \"Score\"}\n  ],\n  \"max_rows\": 25\n}\n```\n\n---\n\n## Safe Dry-Run Testing with Test Execute\n\nNever save an untested formula onto live boards. Enter any existing ticket key (such as `KAN-1`) in **Test With Issue Key** and click **Test Execute** to run your draft in memory, inspect execution latency, preview the rendered output pill, and read execution logs without writing to the database or audit ledger.\n\n![Custom Fields Dry-Run Test Execute Results](images/53-custom-fields-test-execute.png)\n\nYou can also run dry-runs programmatically via REST:\n```http\nPOST /api/v1/projects/{project_ref}/custom-fields/test-execute\n```\n\n---\n\n## Advanced Scripts and Two-Admin MFA Sign-Off\n\nWhen simple formulas are not enough, administrators in Multi-Container Compose deployments can compile deterministic **WebAssembly (`wasm`)** modules or run **Linux container (`nsjail`)** scripts for cross-project rollups or external API metadata.\n\n```python\n# Tier B nsjail container Python script (isolated Linux namespaces)\nimport json\nimport sys\n\ndef main():\n    try:\n        data = json.loads(sys.stdin.read())\n        issue = data.get(\"issue\", {})\n        print(json.dumps(len(issue.get(\"summary\", \"\"))))\n    except Exception as e:\n        print(json.dumps({\"error\": str(e)}))\n\nif __name__ == \"__main__\":\n    main()\n```\n\n### Dual-Control Escalation Approval\n\nBy default, custom fields stay strictly inside a single **PROJECT** using the **INVOKING_USER** permissions. If a field needs to read across a **WORKSPACE** or **SERVER**, or execute with elevated service-principal authority (**PROJECT_ADMIN_SP** or **SERVER_ADMIN_SP**), \ud83d\udc4dkanban enforces two-person cryptographic sign-off:\n\n![Custom Fields Escalation and Security Approvals Panel](images/52-custom-fields-dual-control.png)\n\n1. Configure your field in **Custom Fields Studio** (`/projects/<PROJECT_KEY>/settings/custom-fields`) and switch **Target Scope** to `WORKSPACE` or `SERVER` (or **Credential Mode** to `PROJECT_ADMIN_SP` / `SERVER_ADMIN_SP`).\n2. Test your script with **Test Execute**, then save to submit an escalation approval request (`Pending approval`).\n3. A second administrator at the required target tier (`WORKSPACE_ADMIN` or `SERVER_ADMIN`) inspects the script hash (`SHA256`), scope, and amber blast-radius warning, checks the acknowledgment box, clicks **Approve Escalation**, and completes fresh multi-factor verification (**AAL2** Passkey or TOTP) before the field activates.\n\n---\n\n## Custom Field Editor Controls Reference\n\n### Display Name\nHuman-readable label shown on ticket sidebars, Kanban cards, and Table View column headers.\n\n### Slug\nUnique ASCII identifier (`a-z`, `0-9`, `-`) used in API payloads, query filters, and URL references.\n\n### Flavors\nCalculation engine for scripted fields: `scalar` (`<1ms`), `formula` (`<5ms`), `wasm` (`<25ms`), or `nsjail` (`<=3,000ms`, Multi-Container Compose only).\n\n### Output Formats\nValidated display schema applied to calculated output: `text`, `number`, `badge`, `severity_pill`, `url`, `markdown_snippet`, or `json_table`.\n\n### Format Metadata\nJSON configuration controlling precision, unit suffixes, badge color tokens, allowed labels, URL host allowlists, and table columns.\n\n### Script Source\nFormula expression, Base64/built-in WebAssembly reference, or sandboxed Python script evaluated on the server (never executed in the browser).\n\n### Sandbox Tier\nSelects between in-process WebAssembly (`wasm` / Tier A) and isolated Linux container namespaces (`nsjail` / Tier B).\n\n### Target Scope\nTenant boundary accessible during computation: `PROJECT`, `WORKSPACE`, or `SERVER`.\n\n### Credential Mode\nExecution identity used during evaluation: `INVOKING_USER` (default least privilege), `PROJECT_ADMIN_SP`, or `SERVER_ADMIN_SP`.\n\n### Egress Allowlist\nExplicit allowlist of outbound hosts permitted for `nsjail` Tier B scripts. Network access is disabled by default.\n\n### AAL2 Stepup\nAdministrative field edits, scope escalations, and approvals require fresh multi-factor authentication (Passkey or TOTP verified within `900` seconds).\n\n### Approvals\nCryptographic dual-control sign-off workflow tracking pending, approved, and tamper-revoked escalations across `WORKSPACE` and `SERVER` boundaries.\n"
  },
  {
    "slug": "delivery-analytics-and-forecasting",
    "title": "Delivery Analytics, Bottlenecks, and Release Forecasting",
    "category": "informational",
    "track": "Boards, Sprints & Docs",
    "subtrack": "Flow Analytics & Forecasting",
    "audience": "Engineering Leads, PMs & Scrum Masters",
    "order": 11,
    "summary": "Stop guessing delivery dates with subjective story points or misleading \"average velocity\" spreadsheets. \ud83d\udc4dkanban gives engineering leads and product managers built-in **Flow Analytics** (`/projects/<PROJECT_KEY>/analytics`) that pinpoint backed-up columns in 10 seconds, spotlight aging tickets before SLAs slip, and forecast realistic 50%, 85%, and 95% release dates from your team's actual daily throughput.",
    "sections": [
      {
        "id": "why-story-points-and-simple-averages-miss-70-of-deadlines",
        "title": "Why Story Points and Simple Averages Miss 70% of Deadlines",
        "level": 2
      },
      {
        "id": "spot-column-backups-in-10-seconds",
        "title": "Spot Column Backups in 10 Seconds",
        "level": 2
      },
      {
        "id": "reading-chart-band-shapes-at-a-glance",
        "title": "Reading Chart Band Shapes at a Glance",
        "level": 3
      },
      {
        "id": "cumulative-flow-diagram-cfd-engine",
        "title": "Cumulative Flow Diagram (CFD) Engine",
        "level": 3
      },
      {
        "id": "cycle-time-lead-time-and-stuck-work-radar-aging-wip",
        "title": "Cycle Time, Lead Time, and Stuck-Work Radar (Aging WIP)",
        "level": 2
      },
      {
        "id": "proactive-stuck-work-radar-aging-wip",
        "title": "Proactive Stuck-Work Radar (Aging WIP)",
        "level": 3
      },
      {
        "id": "monte-carlo-probabilistic-delivery-forecasting",
        "title": "Monte Carlo Probabilistic Delivery Forecasting",
        "level": 2
      },
      {
        "id": "flow-telemetry-studio-ui-walkthrough",
        "title": "Flow Telemetry Studio UI Walkthrough",
        "level": 2
      },
      {
        "id": "csv-encrypted-zip-and-jinja2-report-exports",
        "title": "CSV, Encrypted ZIP, and Jinja2 Report Exports",
        "level": 2
      },
      {
        "id": "rest-api-reference",
        "title": "REST API Reference",
        "level": 2
      },
      {
        "id": "query-parameters",
        "title": "Query Parameters",
        "level": 3
      },
      {
        "id": "response-schema-projectflowmetricsresponse",
        "title": "Response Schema (ProjectFlowMetricsResponse)",
        "level": 3
      },
      {
        "id": "lean-flow-principles-and-littles-law-foundation",
        "title": "Lean Flow Principles and Little's Law Foundation",
        "level": 2
      }
    ],
    "content": "# Delivery Analytics, Bottlenecks, and Release Forecasting\n\nStop guessing delivery dates with subjective story points or misleading \"average velocity\" spreadsheets. \ud83d\udc4dkanban gives engineering leads and product managers built-in **Flow Analytics** (`/projects/<PROJECT_KEY>/analytics`) that pinpoint backed-up columns in 10 seconds, spotlight aging tickets before SLAs slip, and forecast realistic 50%, 85%, and 95% release dates from your team's actual daily throughput.\n\n---\n\n## Why Story Points and Simple Averages Miss 70% of Deadlines\n\nMost delivery tools encourage teams to commit to dates using average cycle time or average sprint points. Both break down on real engineering teams because software delivery times do not follow a neat bell curve:\n\n- **Blocked Outliers Skew Averages:** A handful of tickets waiting on external reviews or environment fixes pull the arithmetic average upward, hiding how fast typical work moves.\n- **50/50 Coin-Flip Commitments:** When teams treat an average or median as a target deadline, roughly 60% to 70% of tasks miss their promised date when variation hits.\n\n\ud83d\udc4dkanban replaces guesswork with **empirical percentiles** computed straight from your project's completed work:\n\n| Benchmark | What It Means | Best Used For |\n| :--- | :--- | :--- |\n| **50th Percentile (`p50` / Median)** | Half of completed tickets finished in this time or faster | Internal pacing check (coin-flip confidence) |\n| **85th Percentile (`p85`)** | 85% of completed tickets finished in this time or faster | Standard sprint commitments and team SLAs |\n| **95th Percentile (`p95`)** | 95% of completed tickets finished in this time or faster | High-assurance external release dates and customer contracts |\n\n```\nDelivery Time Distribution (Skewed Long Tail):\nFrequency\n  ^\n  |    *\n  |   ***\n  |  *****\n  | *******     <- p50 (Median, e.g. 3.2 days)\n  |*********\n  |***********       <- p85 (Recommended Commitment Target, e.g. 7.5 days)\n  |*************\n  |*****************      <- p95 (High-Assurance Cap, e.g. 14.1 days)\n  |*********************-------------------------------*** (Blocked Outliers)\n  +---------------------------------------------------------> Elapsed Days\n```\n\n---\n\n## Spot Column Backups in 10 Seconds\n\nOpen `/projects/<PROJECT_KEY>/analytics` to inspect your **Cumulative Flow Diagram (CFD)**, then pair it with column Work-In-Progress (WIP) limits under **Project Settings -> Workflow States** to stop queues from piling up.\n\n![Project Workflow States and Soft/Hard WIP Limits](images/55-project-workflow-states-wip.png)\n\n### Reading Chart Band Shapes at a Glance\n\n```mermaid\ngraph TD\n    CFD[\"Cumulative Flow Chart\"] --> Parallel[\"Parallel Bands (Healthy steady flow)\"]\n    CFD --> Widening[\"Widening In-Progress Band (Active bottleneck - enforce WIP limits)\"]\n    CFD --> Flat[\"Flat Completed Band (Stalled delivery or blocked queue)\"]\n    CFD --> Jump[\"Sudden Vertical Step (Batch release instead of continuous flow)\"]\n```\n\n- **Parallel Bands:** Work is finishing at the same pace it starts. Lead times stay predictable.\n- **Widening `Started` Band:** New tickets are pulled into progress faster than `In Review` or `Testing` can clear them. Lower your **Soft** and **Hard WIP Limits** on that column (`In Progress` Soft `4` / Hard `6` shown above, reflected directly on the board header).\n- **Flat `Completed` Band:** Zero tickets crossed into `Done` over that span; check blockers or broken CI immediately.\n\n![Kanban Board Showing Column WIP Limits](images/06-board-view.png)\n\n### Cumulative Flow Diagram (CFD) Engine\n\nUnlike trackers that rely on fragile nightly cron snapshots, \ud83d\udc4dkanban (`kanban/services/flow_metrics.py`) reconstructs exact daily counts across any `1` to `366` day window by replaying immutable `ISSUE_CREATED` and `ISSUE_STATE_CHANGED` records from `activity_records`. Custom project columns map cleanly into five canonical stage groups:\n- **`backlog`:** Captured ideas not yet scheduled.\n- **`unstarted`:** Prioritized and ready to pick up.\n- **`started`:** Active Work In Progress (WIP) across coding, review, and QA columns.\n- **`completed`:** Shipped work meeting Definition of Done.\n- **`cancelled`:** Explicitly closed or abandoned scope.\n\n---\n\n## Cycle Time, Lead Time, and Stuck-Work Radar (Aging WIP)\n\n- **Lead Time:** Total elapsed calendar time from ticket creation (`created_at`) to completion (`completed_at`), measuring what stakeholders experience.\n- **Cycle Time:** Active execution time from the first transition into a `started` state to `completed_at`, measuring engineering and review speed.\n\n### Proactive Stuck-Work Radar (Aging WIP)\n\nCompleted percentiles tell you how fast you shipped yesterday; **Aging WIP** catches today's tickets before they blow past your SLA. For every active ticket currently in a `started` column, \ud83d\udc4dkanban compares its current time in column (`age_in_current_state_hours`) against that column's historical `p50_hours`, `p85_hours`, and `p95_hours` dashed threshold lines:\n\n- **Green (`Age < p50`):** Healthy pacing inside median column time.\n- **Amber (`p50 <= Age < p85`):** Maturing work; keep an eye on it at standup so it does not stall.\n- **Red (`Age >= p85`):** Highlighted in red and flagged with **`\u23f1\ufe0f Exceeds p85`** in the chart and accessibility table; unblock dependencies, pair up, or split scope today.\n\n---\n\n## Monte Carlo Probabilistic Delivery Forecasting\n\nReplace brittle single-date promises with a **10,000-run simulation** (`<30ms` server execution) that resamples your team's real historical daily throughput to answer both planning questions with calibrated probabilities:\n\n1. **Scope Forecast (\"When will N items complete?\"):** Set **Target Batch** (`target_items`, default `20`, up to `10,000`) to see `p50`, `p85`, and `p95` day counts and exact calendar dates.\n2. **Capacity Forecast (\"How many items can we ship in N days?\"):** Set **Horizon** (`horizon_days`, default `14`, up to `366`) to see `p50`, `p85`, and `p95` item counts for your next sprint or release window.\n\n![Sprint Cycles and Flow Analytics Navigation](images/24-cycles-sprints.png)\n\n```mermaid\ngraph TD\n    History[\"Historical Daily Throughput (past window)\"] --> Resample[\"10,000 Random Daily Resamples\"]\n    Resample --> Trials[\"Simulated Outcomes (10,000 independent trials)\"]\n    Trials --> P50[\"50% Confidence (p50 Median)\"]\n    Trials --> P85[\"85% Confidence (p85 Recommended Forecast)\"]\n    Trials --> P95[\"95% Confidence (p95 High-Assurance Target)\"]\n```\n\n- **Reproducible Simulations:** Pass an optional integer `seed` to the API when you need identical repeatable forecast outputs across audit reports.\n- **Sprint Cycle Burndown:** Switch directly between active or completed Cycles on the Flow Analytics screen to compare linear burndown trajectory against actual remaining scope.\n\n---\n\n## Flow Telemetry Studio UI Walkthrough\n\nOpen `/projects/<PROJECT_KEY>/analytics` (or click **View Flow Analytics Studio ->** from the **Cycles** page) to explore your live metrics:\n\n1. **Adjust Controls at the Top:** Pick a **Historical Window** (`30`, `60`, `90`, `180`, or `365` days), set **Horizon** (`14d` default), and set **Target Batch** (`20` items default).\n2. **Scan Headline KPI Cards:** Review **Throughput** (`issues/day` and total completed), **Cycle Time (P50 / P85)** alongside Lead Time, and **Active WIP Count**.\n3. **Inspect CFD and Sprint Cycle Burndown:** Toggle **Show Table (A11y)** on any chart for keyboard-navigable tabular numbers.\n4. **Expand Advanced Statistical Parameters & Simulation:** Open the collapsible section to inspect the **Cycle & Lead Time Scatterplot**, **Aging Work In Progress (WIP)** chart, and **Monte Carlo Forecasting** cards (`How Many Issues in N Days?` and `When Will N Issues Complete?`).\n\n---\n\n## CSV, Encrypted ZIP, and Jinja2 Report Exports\n\nShare data with finance, leadership, or external compliance auditors without buying spreadsheet plugins:\n\n- **CSV & Password-Protected ZIP Exports:** Export project or workspace issues via `POST /api/v1/projects/{project_ref}/issues/export` or `POST /api/v1/workspaces/{workspace_ref}/issues/export` (`format: \"csv\"` or `\"zip_csv\"` with AES-256 encryption).\n- **Custom Jinja2 Multi-Format Reports:** Generate formatted `PDF`, `XLSX`, `CSV`, `DOCX`, `ODT`, `HTML`, or `MD` reports from sandboxed templates via `POST /api/v1/projects/{project_ref}/reports/generate` and `POST /api/v1/workspaces/{workspace_ref}/reports/generate`.\n\n---\n\n## REST API Reference\n\nQuery flow analytics and 10,000-trial forecasts directly from CI pipelines or internal dashboards:\n\n`GET /api/v1/projects/{project_ref}/analytics/flow`\n\n### Query Parameters\n\n| Parameter | Type | Default | Constraints | Description |\n| :--- | :--- | :--- | :--- | :--- |\n| `window_days` | `integer` | `90` | `1` to `366` | Historical lookback window in calendar days |\n| `horizon_days` | `integer` | `14` | `1` to `366` | Future horizon for \"How Many?\" Monte Carlo simulation |\n| `target_items` | `integer` | `20` | `1` to `10000` | Target item count for \"When?\" Monte Carlo simulation |\n| `trials` | `integer` | `10000` | `10` to `50000` | Number of simulation trials |\n| `seed` | `integer` or `null` | `null` | Optional | Deterministic random seed for reproducible forecasts |\n\n### Response Schema (`ProjectFlowMetricsResponse`)\n\n```json\n{\n  \"project_id\": \"018f92b7-c4d1-73e2-8349-923fbc01e842\",\n  \"project_key\": \"KAN\",\n  \"window_days\": 90,\n  \"cfd\": {\n    \"points\": [\n      {\n        \"date\": \"2026-11-01\",\n        \"backlog\": 10,\n        \"unstarted\": 5,\n        \"started\": 8,\n        \"completed\": 20,\n        \"cancelled\": 2,\n        \"total\": 45,\n        \"counts_by_state\": {}\n      }\n    ],\n    \"states\": [],\n    \"state_groups\": [\"backlog\", \"unstarted\", \"started\", \"completed\", \"cancelled\"]\n  },\n  \"cycle_lead_time\": {\n    \"points\": [],\n    \"cycle_time_percentiles\": { \"p50\": 3.2, \"p85\": 7.5, \"p95\": 14.1 },\n    \"lead_time_percentiles\": { \"p50\": 4.1, \"p85\": 9.2, \"p95\": 16.8 },\n    \"total_completed_in_window\": 42\n  },\n  \"aging_wip\": {\n    \"active_issues\": [],\n    \"column_thresholds\": {},\n    \"total_active_wip\": 12\n  },\n  \"monte_carlo\": {\n    \"trials\": 10000,\n    \"historical_daily_throughput\": [1, 2, 0, 3],\n    \"average_daily_throughput\": 1.4,\n    \"how_many\": {\n      \"horizon_days\": 14,\n      \"p50\": 19,\n      \"p85\": 14,\n      \"p95\": 11,\n      \"distribution\": {}\n    },\n    \"when\": {\n      \"target_items\": 20,\n      \"p50_days\": 15,\n      \"p85_days\": 21,\n      \"p95_days\": 26,\n      \"p50_date\": \"2026-12-10\",\n      \"p85_date\": \"2026-12-16\",\n      \"p95_date\": \"2026-12-21\",\n      \"distribution\": {}\n    }\n  }\n}\n```\n\n---\n\n## Lean Flow Principles and Little's Law Foundation\n\nFor engineering leaders and operations analysts validating the math underneath the dashboard, \ud83d\udc4dkanban's metrics build directly on Little's Law:\n\n$$\\text{Work In Progress (WIP)} = \\text{Throughput} \\times \\text{Lead Time}$$\n\n$$L = \\lambda W$$\n\nWhere $L$ is the average active WIP count, $\\lambda$ is average departure rate (completed items per day), and $W$ is average Lead Time. To keep forecasts reliable:\n1. **Keep Flow Conserved:** Arrival rate should roughly match completion rate over the window rather than dumping unbounded scope into `started`.\n2. **Enforce WIP Limits:** Bounded active columns keep cycle times stable and prevent context-switching overload.\n3. **Close Abandoned Work:** Move dropped tasks to `cancelled` instead of leaving zombie tickets aging in `started`.\n4. **Measure Consistently:** Keep workflow state-group mappings consistent across sprints so historical throughput stays comparable.\n\n```mermaid\ngraph LR\n    Backlog[\"Backlog and Unstarted\"] -->|\"Arrival Rate\"| WIP[\"In Progress WIP (Bounded Capacity)\"]\n    WIP -->|\"Departure Rate\"| Done[\"Completed / Shipped\"]\n    WIP -.->|\"Little's Law: WIP = Throughput x Lead Time\"| Analytics[\"Percentiles and Forecasts\"]\n```\n"
  },
  {
    "slug": "keyboard-shortcuts-and-command-palette",
    "title": "Keyboard Shortcuts and Command Palette",
    "category": "informational",
    "track": "Boards, Sprints & Docs",
    "subtrack": "Keyboard & Command Palette",
    "audience": "Power Users & Engineers",
    "order": 12,
    "summary": "Navigate projects, switch between Board, Table, Calendar, and Timeline views, triage tickets, and accept inline AI completions without lifting your hands from the keyboard.",
    "sections": [
      {
        "id": "jump-anywhere-with-cmdk-ctrlk",
        "title": "Jump Anywhere with Cmd+K / Ctrl+K",
        "level": 2
      },
      {
        "id": "what-you-can-do-in-the-command-palette",
        "title": "What You Can Do in the Command Palette",
        "level": 3
      },
      {
        "id": "global-navigation-and-quick-actions",
        "title": "Global Navigation and Quick Actions",
        "level": 2
      },
      {
        "id": "zero-mouse-board-list-calendar-and-timeline-triage",
        "title": "Zero-Mouse Board, List, Calendar, and Timeline Triage",
        "level": 2
      },
      {
        "id": "focus-preview-and-multi-select",
        "title": "Focus, Preview, and Multi-Select",
        "level": 3
      },
      {
        "id": "single-key-property-triage",
        "title": "Single-Key Property Triage",
        "level": 3
      },
      {
        "id": "card-reordering-schedule-shifting-and-ticket-drawer",
        "title": "Card Reordering, Schedule Shifting, and Ticket Drawer",
        "level": 3
      },
      {
        "id": "markdown-editor-comments-and-inline-ai-autocomplete",
        "title": "Markdown Editor, Comments, and Inline AI Autocomplete",
        "level": 2
      }
    ],
    "content": "# Keyboard Shortcuts and Command Palette\n\nNavigate projects, switch between Board, Table, Calendar, and Timeline views, triage tickets, and accept inline AI completions without lifting your hands from the keyboard.\n\nEvery single-letter shortcut in \ud83d\udc4dkanban automatically pauses when your cursor is inside an input box, dropdown, or Markdown editor (or during IME text composition), so you never trigger accidental actions while typing.\n\n---\n\n## Jump Anywhere with `Cmd+K` / `Ctrl+K`\n\nPress **`Cmd+K`** (macOS/iOS) or **`Ctrl+K`** (Windows/Linux) from anywhere in the app, even while typing in a form or editor, to open the **Command Palette**.\n\n![Global Command Palette](images/23-command-palette.png)\n\n### What You Can Do in the Command Palette\n\n- **Hybrid Search Across Everything:** Start typing a ticket key (`KAN-42`), keyword, or concept to search live across **Issues**, **Docs**, **Pages**, and **Stickies** simultaneously.\n- **Instant View Switching:** Type `board`, `table`, `calendar`, `timeline`, `cycles`, `modules`, `analytics`, or `settings` to jump straight there without touching the sidebar.\n- **Quick Actions & Theme:** Trigger `Create work item`, `New Sticky`, `New Doc`, `Toggle sidebar`, `Keyboard Shortcuts Cheat Sheet`, or switch between `Theme: Light`, `Theme: Dark`, and `Theme: System`.\n- **Palette Controls:** Press `\u2191` / `\u2193` to highlight an entry, `Enter` to run it, or `Esc` to dismiss.\n\n---\n\n## Global Navigation and Quick Actions\n\nPress **`?`** anytime outside text inputs to pull up the built-in **Keyboard Shortcuts** cheat sheet modal inside \ud83d\udc4dkanban.\n\n| Key | Action | Works Inside Inputs? |\n| :--- | :--- | :---: |\n| **`Cmd+K`** / **`Ctrl+K`** | Open or close the **Command Palette** and hybrid search | Yes |\n| **`Shift+W`** | Open the **Workspace switcher** | No |\n| **`Shift+P`** | Open the **Project switcher** | No |\n| **`[`** | Collapse or expand the left sidebar navigation rail | No |\n| **`C`** | Open the **Quick-Create Work Item** modal | No |\n| **`/`** | Focus the work items **Filter** search bar | No |\n| **`?`** | Open the **Keyboard Shortcuts** cheat sheet modal | No |\n| **`Esc`** | Close the top open dialog, drawer, popover, or palette (or clear bulk selection when none is open) | Yes (closes active modal/drawer) |\n\n![Quick-Create Work Item Modal](images/08-quick-create-modal.png)\n\n---\n\n## Zero-Mouse Board, List, Calendar, and Timeline Triage\n\nWhen browsing tickets in **Board**, **List**, **Table**, **Calendar**, or **Timeline** views, use Vim-style navigation keys and single-letter field shortcuts to triage work in seconds.\n\n### Focus, Preview, and Multi-Select\n\n| Key | Action | Applies To |\n| :--- | :--- | :--- |\n| **`J`** or **`ArrowDown`** | Move focus down to the next work item (and auto-preview in List view) | All 5 views |\n| **`K`** or **`ArrowUp`** | Move focus up to the previous work item (and auto-preview in List view) | All 5 views |\n| **`H`** / **`L`** | Move focus left or right across board cards and columns | Board view |\n| **`Enter`** or **`Space`** | Open the slide-over preview drawer for the focused work item (or toggle it closed on a focused board card) | All 5 views |\n| **`X`** | Toggle selection on the focused work item for bulk actions (up to 100 items) | All 5 views |\n| **`Shift+X`** | Select a contiguous range from your last anchor item to the focused item | All 5 views |\n| **`Esc`** | Clear active bulk selection (when no modal or popover is open) | All 5 views |\n\n### Single-Key Property Triage\n\nWith any work item focused, press one key to open its quick-edit popover right at the card or row:\n\n| Key | Action | Notes |\n| :--- | :--- | :--- |\n| **`S`** | Change **State** (workflow column) | Opens the quick State popover |\n| **`P`** | Change **Priority** | `P` without `Shift` (`Shift+P` switches projects) |\n| **`A`** | Change **Assignees** | Opens the Assignee picker |\n| **`L`** | Edit **Labels** | Active in List, Table, Calendar, and Timeline views (`L` navigates cards on Board) |\n| **`M`** | Assign **Module** | Active when Modules are enabled for the project |\n| **`D`** | Set **Due Date** | Opens the quick Due Date picker |\n| **`I`** | Assign or unassign **yourself** | Toggles your own assignment immediately |\n\n### Card Reordering, Schedule Shifting, and Ticket Drawer\n\n| Context | Key | Action |\n| :--- | :--- | :--- |\n| **Board Card** | **`Alt+ArrowUp`** / **`Alt+ArrowDown`** | Reorder the focused card up or down within its column |\n| **Board Card** | **`Alt+ArrowLeft`** / **`Alt+ArrowRight`** | Move the focused card to the previous or next workflow column |\n| **Calendar Pill** | **`Alt+ArrowLeft`** / **`Alt+ArrowRight`** | Shift the ticket's schedule 1 day earlier or later |\n| **Calendar Pill** | **`Alt+ArrowUp`** / **`Alt+ArrowDown`** | Shift the ticket's schedule 7 days earlier or later |\n| **Timeline Bar** | **`ArrowLeft`** / **`ArrowRight`** | Shift both start and due dates by 1 day |\n| **Timeline Bar** | **`Shift+ArrowLeft`** / **`Shift+ArrowRight`** | Shrink or extend the due date by 1 day |\n| **Unscheduled Track** | **`Enter`** or **`Space`** | Schedule the unscheduled Timeline row for today |\n| **Ticket Drawer / Fullscreen** | **`Cmd+Shift+F`** / **`Ctrl+Shift+F`** | Toggle between the slide-over preview drawer and Fullscreen Issue View (works inside inputs) |\n| **Ticket Drawer / Fullscreen** | **`Cmd+Shift+C`** / **`Ctrl+Shift+C`** | Copy Markdown link `[KEY](https://kanban.example.com/...)` for the open ticket |\n| **Fullscreen Issue View** | **`Esc`** | Return to the slide-over preview drawer |\n\n---\n\n## Markdown Editor, Comments, and Inline AI Autocomplete\n\nInside ticket descriptions, Project Docs, Stickies, and comment boxes, standard Markdown formatting keys work alongside live AI ghost-text completion.\n\n| Context | Key | Action |\n| :--- | :--- | :--- |\n| **Markdown Editor** | **`Cmd+B`** / **`Ctrl+B`** | Toggle **Bold** |\n| **Markdown Editor** | **`Cmd+I`** / **`Ctrl+I`** | Toggle *Italic* |\n| **Markdown Editor** | **`Cmd+\\``** / **`Ctrl+\\``** | Toggle `Inline Code` |\n| **Markdown Editor** | **`Cmd+Shift+M`** / **`Ctrl+Shift+M`** | Toggle between WYSIWYG and Raw Markdown source view |\n| **Markdown Editor** | **`Cmd+Z`** / **`Ctrl+Z`** | Undo (after pasting rich HTML, press once to revert to plain text; press twice to undo the paste) |\n| **Markdown Editor** | **`Cmd+Y`** or **`Cmd+Shift+Z`** (`Ctrl+Y` / `Ctrl+Shift+Z`) | Redo |\n| **Lists & Checklists** | **`Cmd+[`** / **`Cmd+]`** (`Ctrl+[` / `Ctrl+]`) | Outdent or indent list and tasklist items |\n| **Code Blocks** | **`Shift+Enter`** | Exit a fenced code block |\n| **Markdown Tables** | **`Tab`** / **`Shift+Tab`** | Jump to the next or previous table cell |\n| **Comment Box** | **`Cmd+Enter`** / **`Ctrl+Enter`** | Submit comment |\n| **Docs Editor** | **`Cmd+S`** / **`Ctrl+S`** | Save current doc page |\n| **AI Ghost Text (`\u2728`)** | **`Tab`** (or **Right-Click** / click `\u2728` badge) | Accept inline AI completion (`Shift+Right-Click` opens the native browser menu) |\n| **AI Ghost Text (`\u2728`)** | **`Esc`** (or move cursor) | Dismiss inline AI completion |\n"
  },
  {
    "slug": "connecting-coding-agents-via-mcp",
    "title": "Connecting Coding Agents via MCP",
    "category": "guide",
    "track": "AI & Coding Agents",
    "subtrack": "MCP & Client Setup",
    "audience": "Developers & Coding Agent Users",
    "order": 13,
    "summary": "Most issue trackers bolt on the Model Context Protocol (MCP) by wrapping 70 to 120 raw REST endpoints 1:1. Before your coding agent reads its first ticket, that tool list burns 15,000 to 25,000 context tokens, crowds out your code, and tempts the model into multi-step CRUD mistakes.",
    "sections": [
      {
        "id": "60-second-copy-paste-setup-claude-cursor-codex-antigravity-gemini",
        "title": "60-Second Copy-Paste Setup (Claude, Cursor, Codex, Antigravity, Gemini)",
        "level": 2
      },
      {
        "id": "claude-code-claude-desktop",
        "title": "Claude Code & Claude Desktop",
        "level": 3
      },
      {
        "id": "cursor-vs-code",
        "title": "Cursor & VS Code",
        "level": 3
      },
      {
        "id": "openai-codex-cli",
        "title": "OpenAI Codex CLI",
        "level": 3
      },
      {
        "id": "google-antigravity-agy",
        "title": "Google Antigravity (agy)",
        "level": 3
      },
      {
        "id": "google-gemini-connected-apps",
        "title": "Google Gemini Connected Apps",
        "level": 3
      },
      {
        "id": "scope-tiers",
        "title": "Scope Tiers",
        "level": 2
      },
      {
        "id": "the-three-isolated-mcp-surfaces",
        "title": "The Three Isolated MCP Surfaces",
        "level": 3
      },
      {
        "id": "how-kanban-saves-context-tokens",
        "title": "How \ud83d\udc4dkanban Saves Context Tokens",
        "level": 2
      },
      {
        "id": "mcp-access-studio-and-key-management",
        "title": "MCP Access Studio and Key Management",
        "level": 2
      },
      {
        "id": "key-features",
        "title": "Key Features",
        "level": 3
      },
      {
        "id": "minting-a-scoped-api-key",
        "title": "Minting a Scoped API Key",
        "level": 3
      },
      {
        "id": "terminal-ssh-device-login-activate",
        "title": "Terminal & SSH Device Login (/activate)",
        "level": 3
      },
      {
        "id": "passwordless-cicd-access-workload-identity-federation",
        "title": "Passwordless CI/CD Access (Workload Identity Federation)",
        "level": 2
      },
      {
        "id": "configuring-a-cicd-workload-policy",
        "title": "Configuring a CI/CD Workload Policy",
        "level": 3
      },
      {
        "id": "oauth-21-pkce",
        "title": "OAuth 2.1 & PKCE",
        "level": 2
      },
      {
        "id": "admin-oauth-21-governance-studio-adminoauth",
        "title": "Admin OAuth 2.1 Governance Studio (/admin/oauth)",
        "level": 3
      },
      {
        "id": "daily-agent-workflow-and-transition-gates",
        "title": "Daily Agent Workflow and Transition Gates",
        "level": 2
      }
    ],
    "content": "# Connecting Coding Agents via MCP\n\nMost issue trackers bolt on the Model Context Protocol (MCP) by wrapping 70 to 120 raw REST endpoints 1:1. Before your coding agent reads its first ticket, that tool list burns 15,000 to 25,000 context tokens, crowds out your code, and tempts the model into multi-step CRUD mistakes.\n\n\ud83d\udc4dkanban takes the opposite approach. Its coding surface (`/mcp/agent`) exposes just **9 focused tools** under a 2,450-token schema ceiling (~1,759 tokens measured), uses plain ticket keys like `KAN-42` instead of UUIDs, returns compact YAML that cuts response size by ~35% compared to JSON, and gives coding sessions **zero delete or admin tools**.\n\n---\n\n## 60-Second Copy-Paste Setup (Claude, Cursor, Codex, Antigravity, Gemini)\n\nOpen **Personal MCP Keys & Connected Apps** at `/settings/mcp` and click **Connect OAuth App** (or **+ Mint MCP Key** if you prefer a static Bearer token). Pick your project or workspace scope, choose the **Agent Surface (`/mcp/agent`)**, and copy the snippet for your tool.\n\n![Connect OAuth Application Modal with CLI and IDE Snippets](images/slice3-connect-oauth-modal.png)\n\n### Claude Code & Claude Desktop\nFor Claude Code CLI, run the generated command:\n\n```bash\nclaude mcp add --transport http kanban https://kanban.example.com/mcp/agent/w/engineering/p/KAN\n```\n\nFor Claude Desktop, add this block to `claude_desktop_config.json`:\n\n```json\n{\n  \"mcpServers\": {\n    \"kanban\": {\n      \"url\": \"https://kanban.example.com/mcp/agent/w/engineering/p/KAN\"\n    }\n  }\n}\n```\n\n### Cursor & VS Code\nIn Cursor (**Settings > Features > MCP**) or VS Code MCP settings, add the server URL with OAuth 2.1 enabled:\n\n```json\n{\n  \"mcpServers\": {\n    \"kanban\": {\n      \"url\": \"https://kanban.example.com/mcp/agent/w/engineering/p/KAN\",\n      \"auth\": \"oauth\",\n      \"scopes\": [\"agent:read\", \"agent:write\"]\n    }\n  }\n}\n```\n\n### OpenAI Codex CLI\nRegister via CLI or add the block to your Codex MCP config:\n\n```bash\ncodex mcp add kanban https://kanban.example.com/mcp/agent/w/engineering/p/KAN --auth oauth\n```\n\n```json\n{\n  \"mcpServers\": {\n    \"kanban\": {\n      \"url\": \"https://kanban.example.com/mcp/agent/w/engineering/p/KAN\",\n      \"auth\": \"oauth\",\n      \"scopes\": [\"agent:read\", \"agent:write\"]\n    }\n  }\n}\n```\n\n### Google Antigravity (`agy`)\nAdd \ud83d\udc4dkanban using a scoped Bearer key minted in `/settings/mcp`:\n\n```bash\nagy mcp add --header \"Authorization: Bearer <your-mcp-key>\" kanban https://kanban.example.com/mcp/agent/w/engineering/p/KAN\n```\n\nOr paste the JSON entry directly:\n\n```json\n{\n  \"mcpServers\": {\n    \"kanban\": {\n      \"serverUrl\": \"https://kanban.example.com/mcp/agent/w/engineering/p/KAN\",\n      \"headers\": {\n        \"Authorization\": \"Bearer <your-mcp-key>\"\n      }\n    }\n  }\n}\n```\n\n### Google Gemini Connected Apps\n1. In `gemini.google.com`, open **Settings > Connected Apps > Add Custom MCP Server**.\n2. Set the MCP Server URL to `https://kanban.example.com/mcp/agent/w/engineering/p/KAN` (Streamable HTTP).\n3. Approve the OAuth 2.1 PKCE (`S256`) consent prompt when redirected to \ud83d\udc4dkanban.\n\n> [!TIP]\n> Want your coding agent to learn your team's ticket rules, branch/QA conventions, and local `.agents/skills/` workflow automatically? Open **Project Settings > Advanced > AI & Agents** (or `/settings/mcp`) and paste the generated `/llms.txt` onboarding prompt into your agent.\n\n![Agent Onboarding Prompt Card for Local Repository Setup](images/slice2-onboarding-1440x900-light.png)\n\n---\n\n## Scope Tiers\n### The Three Isolated MCP Surfaces\n\nInstead of mixing coding, documentation, and destructive server administration into one bloated endpoint, \ud83d\udc4dkanban splits its **24 tools** across three isolated streamable HTTP endpoints (`2025-06-18` MCP specification):\n\n```mermaid\nflowchart TD\n    subgraph Hub[\"\ud83d\udc4dkanban Isolated MCP Endpoints\"]\n        Agent[\"/mcp/agent - 9 Coding & QA Tools - <= 2,450 token budget - Zero delete/admin tools\"]\n        Docs[\"/mcp/docs - 3 Docs & Sticky Tools - <= 1,350 token budget - Search, Create, Diff-Patch\"]\n        Admin[\"/mcp/admin - 12 Admin & Ops Tools - Requires AAL2 - 2-Stage Delete Confirmation\"]\n    end\n\n    subgraph Agents[\"Who Connects Where\"]\n        CodingAgents[\"Coding & QA Agents (Claude Code, Cursor, Codex, Antigravity, Gemini)\"]\n        DocAgents[\"Documentation & Spec Agents\"]\n        AdminOperators[\"Platform & DevOps Admins\"]\n    end\n\n    CodingAgents --> Agent\n    DocAgents --> Docs\n    AdminOperators --> Admin\n```\n\n| Endpoint | Tools | Schema Size | Who Uses It | Safety Boundary |\n| :--- | :---: | :--- | :--- | :--- |\n| `/mcp/agent` | 9 | ~1,759 tokens (<= 2,450 cap) | Coding, testing, and QA agents | Read/write tickets, comments, links, workpads (via `update_ticket`), and workflow moves. Zero admin or delete tools. |\n| `/mcp/docs` | 3 | ~993 tokens (<= 1,350 cap) | Documentation and knowledge bots | `search`, `create`, and `update` (including surgical diff-patching) across Docs, Pages, and Stickies. |\n| `/mcp/admin` | 12 | ~6,167 tokens | DevOps and workspace admins | Requires AAL2 step-up auth plus two-stage cryptographic confirmation for destructive operations. |\n\nSee [MCP Tools and Commands](MCP-Tools-and-Commands) for the complete parameter reference across all 24 tools.\n\n---\n\n## How \ud83d\udc4dkanban Saves Context Tokens\n\nAgents burn fewer tokens and make fewer mistakes when responses are short, predictable, and free of UUID noise:\n\n```mermaid\nflowchart LR\n    Request[\"Agent Call: read_ticket(identifier='KAN-42')\"] --> Auth[\"Auth & Scope Check\"]\n    Auth --> Resolver[\"EntityResolver: Map KAN-42 to UUID\"]\n    Resolver --> DB[\"PostgreSQL FORCE RLS Query\"]\n    DB --> LODFilter[\"Detail Level: low / summary / standard / full\"]\n    LODFilter --> Dumper[\"InlineSafeDumper: Compact YAML (-35% vs JSON)\"]\n    Dumper --> Response[\"Streamable HTTP Response\"]\n```\n\n- **Plain Human Keys (`EntityResolver`):** Pass `KAN-42`, `CORE-101`, or doc slugs instead of 36-character UUIDs. The server resolves keys to internal UUIDs automatically.\n- **Compact YAML (`InlineSafeDumper`):** Responses use compact YAML (`mcp/yaml_out.py`) that strips null values, empty arrays, and sensitive fields, shrinking payloads by ~35% compared to raw JSON.\n- **Progressive Detail Levels (`lod`):** Start with `lod: \"low\"` or `lod: \"summary\"` when scanning boards (~40 tokens per item), use `lod: \"standard\"` when picking up a task, and request `lod: \"full\"` only when you need complete activity history and access metadata.\n\n---\n\n## MCP Access Studio and Key Management\n\nManage API keys, scope boundaries, and connected OAuth applications in one place at `/settings/mcp` (or `/admin/mcp` for workspace-wide governance).\n\n![Personal MCP Keys & Connected Apps Studio](images/13-mcp-access-studio.png)\n\n### Key Features\n- **Personal Keys vs. Service Bot Keys:** Personal keys inherit and narrow your own user permissions. Service Bot keys provide dedicated automation identities scoped to a project, workspace, or server.\n- **Scope Tiers & Visual Badges:** Confine any key to a **Single Project**, **Entire Workspace**, or **Server / Global** scope. Scope badges and capability masks render directly in the Active MCP Keys table.\n- **Monotonic Credential Boundaries:** Keys can only narrow access using capability masks (`0` deny-all to `255` full capability), per-tool toggles, and allowed IPv4/IPv6 CIDR subnets (such as `127.0.0.1/32` or `10.0.0.0/8`). PostgreSQL `FORCE ROW LEVEL SECURITY` enforces the same boundary across both `/mcp/*` and `/api/v1/*`.\n- **Write-Once Secret Reveal:** Newly minted keys (`kb_agt_...`, `kb_doc_...`, `kb_adm_...`) are shown once alongside ready-to-paste client configs and never echoed again.\n\n![Active MCP Keys with Scope Tier Badges](images/59-mcp-scope-badge.png)\n\n![Mint New MCP Access Key Modal](images/slice3-mcp-access-studio-mint-modal.png)\n\n![MCP Access Key & Config Snippet Modal](images/58-mcp-client-snippets-mint.png)\n\n### Minting a Scoped API Key\n1. Open `/settings/mcp` and click **+ Mint MCP Key**.\n2. Enter a descriptive label (for example `KAN Project Agent Key`), choose **Personal User** or **Service Bot**, and pick **Single Project**, **Entire Workspace**, or **Server / Global**.\n3. Select the target surface (`/mcp/agent`, `/mcp/docs`, or `/mcp/admin`) and an expiration preset (30, 60, 90 days, 1 year, or Unlimited with risk acknowledgment).\n4. Optionally expand **Advanced Capability & Network Restrictions** to set a CIDR allowlist, lower the capability bitmask, or turn off specific tools.\n5. Click **Mint Key** and copy either the raw key or the generated client snippet.\n\n### Terminal & SSH Device Login (`/activate`)\nWhen an agent runs inside a headless terminal or over SSH without a local browser, it uses the RFC 8628 device authorization flow. Open `/activate` (or click **Enter Device Code ->** in the Connect OAuth modal) and type the 8-consonant code (`XXXX-XXXX` format, excluding vowels and digits to avoid typos) shown in your terminal.\n\n![Connect CLI Device Authorization Page at /activate](images/slice3-device-activate-page.png)\n\n---\n\n## Passwordless CI/CD Access (Workload Identity Federation)\n\nStop storing long-lived static API keys in CI secrets. Under **Workload Identity Federation (RFC 8693)** on `/settings/mcp` and `/admin/mcp`, GitHub Actions, GitLab CI, and Kubernetes runners exchange short-lived native OIDC JWTs directly for scoped, time-bounded MCP tokens (`POST /oauth/token`).\n\n![Workload Identity Federation Policies for GitHub Actions and Kubernetes](images/slice3-workload-oidc-studio.png)\n\n### Configuring a CI/CD Workload Policy\n1. Open `/admin/mcp` (or `/settings/mcp`) and click **+ Add Workload Policy**.\n2. Pick a preset or enter custom claims:\n   - **GitHub Actions:** HTTPS issuer host `token.actions.githubusercontent.com` ([OIDC discovery](https://token.actions.githubusercontent.com/.well-known/openid-configuration)), Subject pattern `repo:my-org/my-repo:ref:refs/heads/main`.\n   - **GitLab CI:** Issuer `https://gitlab.com`, Subject pattern `project_path:my-group/my-project:ref_type:branch:ref:main`.\n   - **Kubernetes:** Cluster OIDC issuer (`https://oidc.eks.example.com/id/...` or internal `kubernetes.default.svc.cluster.local` over HTTPS), Subject pattern `system:serviceaccount:default:ci-runner`.\n3. Choose the target surface (`/mcp/agent` or `/mcp/docs`), allowed project scopes, capability mask, and maximum token TTL (`<= 86400` seconds).\n4. Save the policy. Your CI job can now request an ephemeral token per run with zero static passwords.\n\n---\n\n## OAuth 2.1 & PKCE\n### Admin OAuth 2.1 Governance Studio (`/admin/oauth`)\n\nCloud assistants and IDE integrations connect through \ud83d\udc4dkanban's built-in OAuth 2.1 authorization server with mandatory PKCE (`S256` challenge).\n\n```mermaid\nflowchart TD\n    subgraph OAuthGovernance[\"OAuth 2.1 & PKCE Flow\"]\n        ClientApp[\"IDE or Cloud Agent (Claude, Cursor, Gemini)\"]\n        AuthServer[\"\ud83d\udc4dkanban OAuth 2.1 Server (/admin/oauth)\"]\n        TokenEndpoint[\"Token Endpoint (/oauth/token)\"]\n        AdminAudit[\"Audit & Revocation Log\"]\n\n        ClientApp -->|1. Auth request + code_challenge S256| AuthServer\n        AuthServer -->|2. User signs in & approves scopes| ClientApp\n        ClientApp -->|3. POST /oauth/token + code_verifier| TokenEndpoint\n        TokenEndpoint -->|4. Verify S256 & mint short-lived JWT| ClientApp\n        TokenEndpoint -->|5. Record issuance| AdminAudit\n    end\n```\n\n- **Mandatory PKCE (`S256`):** Plain code challenges are rejected, protecting public desktop and CLI clients from authorization code interception.\n- **Large State Support (`MAX_STATE_LEN = 4096`):** Supports large serialized OAuth state payloads required by cloud platforms such as Google Gemini.\n- **Strict Scopes:** Scopes stay separated by surface (`agent:read`, `agent:write`, `docs:read`, `docs:write`, `admin:read`, `admin:write`, `admin:destructive`).\n- **One-Click Revocation & Bulk Cleanup:** Inspect, suspend, or revoke any registered OAuth client from `/admin/oauth`, or click **Purge Unused / Revoked Clients** (`POST /api/v1/admin/oauth-clients/bulk-delete`) to clear hundreds of stale Dynamic Client Registration (DCR) test clients in a single database transaction without disrupting active users.\n\n![OAuth 2.1 + PKCE Client Governance Studio](images/42-admin-oauth-governance.png)\n\n![Purging Revoked OAuth 2.1 Clients](images/slice3-oauth-governance-bulk-purge.png)\n\n![Paginated OAuth 2.1 Governance Table](images/slice3-oauth-governance-paginated-500.png)\n\n---\n\n## Daily Agent Workflow and Transition Gates\n\nCoding agents follow a four-step loop on `/mcp/agent`:\n\n1. `read_ticket(identifier=\"KAN-42\")` to inspect requirements and acceptance criteria.\n2. `begin_work(identifier=\"KAN-42\", plan=\"...\")` (accepting a single key or batch array up to 25 keys) to claim a 15-minute lease, move the card to `In Progress`, and record the plan.\n3. `update_ticket(identifier=\"KAN-42\", workpad=\"...\")` (or surgical `original_text` / `replacement_text` snippet patching) to log test runs and intermediate notes in the private `\ud83e\udd16 Workpad` without spamming human comments.\n4. `complete_work(identifier=\"KAN-42\", summary=\"...\", verification_proof={...})` (single or batch, waiting up to `45s` proxy-safely for attached gates) or `transition_ticket(identifier=\"KAN-42\", to_state=\"Done\")` to close the ticket.\n\nIf a [Workflow QA Gate](Automating-Workflows-and-QA-Gates) is attached to `Done`, the server runs the clean-room reviewer automatically, records its `{passed, comment}` review on the ticket, and returns self-guiding error codes if something needs fixing:\n\n- `LEASE_STALE`: Another agent or timeout claimed the ticket; call `begin_work` again.\n- `GATE_REJECTED`: Read the reviewer comment, fix the missing work or tests, and retry.\n- `GATE_TIMEOUT`: The upstream AI reviewer hit its deadline; retry the call.\n- `CAPABILITY_MISSING`: Your key lacks the required scope or capability bit.\n"
  },
  {
    "slug": "using-ai-agents-and-runners",
    "title": "Using AI Agents and Runners",
    "category": "guide",
    "track": "AI & Coding Agents",
    "subtrack": "AI Providers & Runners",
    "audience": "Platform Operators & Engineering Leads",
    "order": 14,
    "summary": "Most project trackers lock AI features behind per-seat monthly add-ons and force your team's private specs through their cloud proxy. \ud83d\udc4dkanban lets you bring your own OpenAI or Google Gemini key, or run **100% offline with local Ollama**, with zero per-seat AI fees, hard monthly spending caps, isolated agent scratchpads, and a 1-click kill switch.",
    "sections": [
      {
        "id": "ai-providers-and-token-caps-studio",
        "title": "AI Providers and Token Caps Studio",
        "level": 2
      },
      {
        "id": "connect-openai-gemini-or-air-gapped-local-ollama",
        "title": "Connect OpenAI, Gemini, or Air-Gapped Local Ollama",
        "level": 3
      },
      {
        "id": "security-custody-air-gap-protection",
        "title": "Security Custody & Air-Gap Protection",
        "level": 3
      },
      {
        "id": "budget-caps",
        "title": "Budget Caps",
        "level": 2
      },
      {
        "id": "supported-runtimes",
        "title": "Supported Runtimes",
        "level": 2
      },
      {
        "id": "provider-architecture-and-abstraction-layer",
        "title": "Provider Architecture and Abstraction Layer",
        "level": 2
      },
      {
        "id": "sampling-parameters",
        "title": "Sampling Parameters",
        "level": 2
      },
      {
        "id": "execution-harnesses",
        "title": "Execution Harnesses",
        "level": 2
      },
      {
        "id": "agent-definitions-studio",
        "title": "Agent Definitions Studio",
        "level": 2
      },
      {
        "id": "creating-and-testing-a-custom-agent-role",
        "title": "Creating and Testing a Custom Agent Role",
        "level": 3
      },
      {
        "id": "repository-access",
        "title": "Repository Access",
        "level": 2
      },
      {
        "id": "5-built-in-multi-agent-safety-guardrails",
        "title": "5 Built-In Multi-Agent Safety Guardrails",
        "level": 2
      },
      {
        "id": "agent-revocation-and-security-controls",
        "title": "Agent Revocation and Security Controls",
        "level": 2
      },
      {
        "id": "remote-runners",
        "title": "Remote Runners",
        "level": 2
      },
      {
        "id": "runner-infrastructure-and-protocol-security",
        "title": "Runner Infrastructure and Protocol Security",
        "level": 3
      },
      {
        "id": "multi-provider-benchmark-cutoff-timeout-guide",
        "title": "Multi-Provider Benchmark Cutoff Timeout Guide",
        "level": 2
      },
      {
        "id": "measured-in-transition-benchmarks-in-progress---done",
        "title": "Measured In-Transition Benchmarks (In Progress -> Done)",
        "level": 3
      },
      {
        "id": "choosing-a-cutoff-timeout",
        "title": "Choosing a Cutoff Timeout",
        "level": 3
      },
      {
        "id": "deterministic-testing-local-cli-diagnostics",
        "title": "Deterministic Testing & Local CLI Diagnostics",
        "level": 2
      },
      {
        "id": "onboarding-coding-assistants-via-llmstxt",
        "title": "Onboarding Coding Assistants via /llms.txt",
        "level": 2
      },
      {
        "id": "guide-e-using-the-local-folder-llmstxt-onboarding-prompt",
        "title": "Guide E: Using the Local-Folder /llms.txt Onboarding Prompt",
        "level": 3
      },
      {
        "id": "agent-onboarding-prompt-axes",
        "title": "Agent Onboarding Prompt Axes",
        "level": 3
      },
      {
        "id": "automation-levels-and-token-budgets",
        "title": "Automation Levels and Token Budgets",
        "level": 3
      },
      {
        "id": "customizing-skills-subagents-and-closing-gates",
        "title": "Customizing Skills, Subagents, and Closing Gates",
        "level": 3
      }
    ],
    "content": "# Using AI Agents and Runners\n\nMost project trackers lock AI features behind per-seat monthly add-ons and force your team's private specs through their cloud proxy. \ud83d\udc4dkanban lets you bring your own OpenAI or Google Gemini key, or run **100% offline with local Ollama**, with zero per-seat AI fees, hard monthly spending caps, isolated agent scratchpads, and a 1-click kill switch.\n\nEverything is configured visually from Workspace Settings (**AI Providers**, **Agents**, and **Remote Runners**), so your team can wire up AI ticket triage, inline autocomplete, and automated code reviewers without writing glue scripts.\n\n```mermaid\nflowchart TD\n    subgraph Core[\"\ud83d\udc4dkanban AI & Agent Control Plane\"]\n        App[\"Board, Docs & Workflow Gates\"]\n        Protocol[\"Unified Provider Layer (agent/providers/base.py)\"]\n    end\n\n    subgraph Providers[\"Choose Any Model or Runner\"]\n        OpenAI[\"OpenAI & Compatible Gateways (GPT-4o, vLLM, LiteLLM)\"]\n        Gemini[\"Google Gemini (Gemini 2.5 / Gemini 4)\"]\n        Ollama[\"Local Air-Gapped Ollama (Zero Cloud Egress)\"]\n        CLIPipe[\"Sandboxed CLI Agents (agy -p, codex exec, claude-code)\"]\n        Runner[\"Remote Build & Test Runners (Outbound mTLS :8444)\"]\n    end\n\n    App --> Protocol\n    Protocol --> OpenAI\n    Protocol --> Gemini\n    Protocol --> Ollama\n    Protocol --> CLIPipe\n    Protocol --> Runner\n```\n\n![Async Agent Gate Card States on the Kanban Board](images/16-async-agent-gate-states.png)\n\n---\n\n## AI Providers and Token Caps Studio\n\nConnect your AI models in **AI Providers & Token Caps Studio** (`/admin/ai`). You can stack multiple providers in priority order so if your primary local cluster is busy or offline, \ud83d\udc4dkanban fails over cleanly to your backup model.\n\n![AI Providers & Token Caps Studio showing Failover Priority Stack](images/slice2-ai-studio-1440x900-light.png)\n\n### Connect OpenAI, Gemini, or Air-Gapped Local Ollama\n1. Open `/admin/ai` and click **+ Register Provider** to open the provider editor drawer.\n2. Pick a quick preset (**Ollama Local**, **OpenAI**, or **Google Gemini**), or select **Protocol & Provider Engine** manually:\n   - **Local Ollama (Zero Egress):** Point **HTTP Base URL** to `http://127.0.0.1:11434` (or a LAN GPU server). No API key is required for local runtimes. Click **Probe Models** to auto-discover installed models (`nemotron-3-super:latest`, `qwen2.5-coder:32b`, `llama3.3:70b`) and click the model chips to populate your allowlist.\n   - **Google Gemini (Cloud):** Paste your API key in the **API Secret Key** field at the top of the drawer, keep the default Gemini API endpoint (`generativelanguage.googleapis.com` over HTTPS; see [Gemini API docs](https://ai.google.dev/gemini-api/docs)), and click **Probe Models** to verify live connectivity and select models.\n   - **OpenAI / Compatible:** Use the default OpenAI `/v1` base endpoint (`api.openai.com/v1` over HTTPS, or a local `http://127.0.0.1:8000/v1` vLLM, LM Studio, llama.cpp, or LiteLLM proxy URL), enter your key, and probe available models.\n3. Expand **Advanced Settings** if you need to adjust sampling parameters, `Context Window (num_ctx)` (for `ollama` providers), or optional mTLS client certificates.\n4. Click **Register Provider**, then use the **Up / Down** buttons on the provider cards to set your failover priority order.\n\n![Register AI Provider Drawer with Quick Presets](images/slice2-ai-provider-drawer-create.png)\n\n![Edit Local Ollama Inference Cluster with Live Probed Model Chips](images/63-ai-provider-ollama-probed-models.png)\n\n![Edit Google Gemini Provider with Write-Only Top Key and Probed Models](images/62-ai-provider-gemini-top-key-probe.png)\n\n### Security Custody & Air-Gap Protection\n- **Write-Only Key Custody:** API keys are encrypted with envelope encryption before storage and never sent back to the browser (`0` password inputs echo plaintext keys).\n- **Enterprise Air-Gap Mode:** Enabling `air_gap_mode: true` in Workspace Settings blocks all cloud egress at the network and API boundary. Requests to create or update `openai` or `gemini` providers return HTTP 409 `AIR_GAP_EGRESS_DENIED` (and probe/test endpoints return `{\"ok\": false, \"error_code\": \"AIR_GAP_EGRESS_DENIED\"}`), while local Ollama keeps running with zero external traffic.\n- **SSRF Pinning for Ollama:** `OllamaSettings` (`agent/providers/ollama.py`) requires at least one model in `model_allowlist` and pins allowed CIDRs (`allowed_ollama_cidrs`) with redirects and proxy env vars disabled.\n\n---\n\n## Budget Caps\n\nPrevent runaway bills with per-provider monthly or daily token limits in the **Token Budget & Usage Ledger** modal. Click **Token Budget** on any provider card to open it.\n\n- **Enforced Cap:** Select **Enforce Token Cap**, pick a quick preset (`1M`, `5M`, `25M`, `100M`) or enter an exact token limit. Once `tokens_used >= token_cap`, new completions fail closed with `BudgetExceeded` (and inline Sparkle autocomplete returns status `budget`).\n- **1-Click Hard AI Freeze:** Click **0 (Freeze)** to set `token_cap = 0` and immediately freeze all completions and agent runs through that provider.\n- **Unlimited Quota:** Select **Unlimited Quota (No Cap)** to track token usage in the ledger without enforcing an automated cutoff (internal ceiling `10_000_000_000` tokens).\n\n![Token Budget Modal showing Hard AI Freeze at Zero Tokens](images/slice2-ai-budget-modal-freeze.png)\n\n![Token Budget Modal showing Unlimited Quota](images/slice2-ai-budget-modal-unlimited.png)\n\n---\n\n## Supported Runtimes\n\n\ud83d\udc4dkanban routes requests across cloud APIs, local models, sandboxed CLI binaries, and remote build hosts through a single interface:\n\n| Provider Key | Best For | Streaming | Tool Calling | Network Zone |\n| :--- | :--- | :---: | :---: | :--- |\n| `gemini` | Large specs, screenshot vision QA, fast verdicts | Yes | Yes (Native Function Calling) | `egress_llm_net` |\n| `openai` | Complex planning, synthesis, code review | Yes | Yes (Native JSON Schema) | `egress_llm_net` |\n| `ollama` | Air-gapped teams, strict data privacy, zero API cost | Yes | Yes (Model dependent) | `data_net` / local |\n| `cli_pipe` | Deterministic CLI agents without bash exposure | No (Batch) | Pipe JSON protocol | `sandbox_net` (`nsjail`) |\n| `remote_runner` | Full test suites, builds, and browser E2E gates | Yes (WSS) | Streamable RPC | Dedicated mTLS `:8444` |\n\n---\n\n## Provider Architecture and Abstraction Layer\n\nUnder the hood, `agent/providers/base.py` exposes three async contracts so switching between OpenAI, Gemini, local Ollama, or test fixtures never changes workflow code:\n\n- **`LLMProvider`:** Handles text/streaming completions (`stream_complete`), typed JSON outputs (`generate_structured`), embeddings (`embed_batch`), and live health probes (`health_probe`).\n- **`ToolCallingProvider`:** Powers multi-turn code/repo inspection via `chat_turn(ChatTurnRequest) -> ChatTurnResponse`, carrying `ToolDefinition` schemas, `ChatToolCall` outputs, `num_ctx`, and multimodal `ChatImage` attachments (`image/png`, `image/jpeg`, `image/webp`, up to `8192x8192` px, `MAX_CHAT_IMAGES = 16`, `MAX_IMAGE_BASE64_CHARS = 7,000,000`).\n- **`ToolProbingProvider`:** Runs single-turn streaming tool probes (`probe_tool_call` / `kanban-agent validate-tool-call`) and stops as soon as the model emits its first valid `EmittedToolCall`.\n\nFor `ollama`, `OllamaSettings` enforces `model_allowlist` (`min_length=1`), `num_ctx` (`2048..262144`, default `65536`, overridable via `KANBAN_OLLAMA_NUM_CTX`), and `read_timeout_s` (`1.0..3600.0`, bounded by `MAX_PROVIDER_TIMEOUT_S`).\n\n---\n\n## Sampling Parameters\n\nTune model behavior per provider in **Advanced Settings**:\n\n| Parameter | UI Control / Settings Key | Range / Allowed Values | Default | What It Controls |\n| :--- | :--- | :--- | :--- | :--- |\n| `temperature` | `provider-temperature-input` (`settings.temperature`) | `0.0` to `2.0` | `0.7` | Randomness. Keep low (`0.1` to `0.3`) for deterministic QA verdicts and tool calls. |\n| `top_p` | `provider-top-p-input` (`settings.top_p`) | `0.0` to `1.0` | `1.0` | Nucleus sampling probability cutoff. |\n| `max_tokens` | `provider-max-tokens-input` (`settings.max_tokens`) | `1` to `128000` | `4096` | Maximum output tokens generated per response. |\n| `num_ctx` | `provider-num-ctx-input` (`settings.num_ctx`, `ollama` only) | `2048` to `262144` (integer, `> max_tokens`) | `65536` | Total prompt, tool, and output context window for Ollama; fallback `KANBAN_OLLAMA_NUM_CTX` or `--num-ctx`. |\n| `timeout_ms` / `cutoff_timeout_ms` | `provider-timeout-ms-input` (`settings.timeout_ms`, `settings.cutoff_timeout_ms`) | `1000` to `3600000` ms | `1800000` ms | Hard deadline (up to 60 minutes) before aborting a slow model call. |\n| `model_allowlist` | `provider-models-input` | `>= 1` non-empty model IDs | Probed list | Permitted model identifiers for completions and agent definitions. |\n| `mtls_client_cert_pem` | `provider-mtls-cert-input` (`settings.mtls_client_cert_pem`) | PEM Certificate | Empty | Optional client certificate for mutual TLS provider endpoints. |\n\n---\n\n## Execution Harnesses\n\nGiving an AI agent unrestricted bash access creates remote code execution risk. \ud83d\udc4dkanban runs agents inside one of three controlled harnesses:\n\n1. **`in_app_sdk`:** Calls your configured provider (`openai`, `gemini`, or `ollama`) directly from the worker process using strict JSON schemas and read-only tools.\n2. **`cli_pipe` (Zero-Shell CLI Pipe):** Runs pre-approved CLI harnesses (`agy -p`, `codex exec -s read-only -`, `gemini-cli`, `claude-code`) inside a hardened `nsjail` / `setpriv` sandbox with no interactive shell, a read-only root filesystem, disabled networking (`CLONE_NEWNET`), a 512 MB memory cap, and a 15-second timeout.\n3. **`remote_runner`:** Dispatches work over encrypted mTLS WebSockets to a dedicated build/test host in your own pool.\n\n```mermaid\nsequenceDiagram\n    autonumber\n    participant Engine as AI Orchestrator\n    participant Sandbox as nsjail Sandbox\n    participant Model as CLI Pipe (agy -p / codex exec -s read-only -)\n\n    Engine->>Sandbox: Start isolated process (CLONE_NEWNET, RO rootfs, 512MB RAM)\n    Engine->>Sandbox: Write structured prompt.json to STDIN\n    Sandbox->>Model: Run CLI harness with zero bash/shell\n    Model->>Sandbox: Emit structured JSON to STDOUT\n    Sandbox-->>Engine: Return validated output\n    Engine->>Engine: Check Pydantic response schema\n```\n\n```bash\n# Example zero-shell CLI pipe invocation (wrapped by nsjail/setpriv at the OS sandbox layer):\ncat prompt.json | agy -p > response.json\n```\n\n---\n\n## Agent Definitions Studio\n\nCreate specialized AI team members (such as `@reality-checker`, `@qa-gatekeeper`, or `@security-auditor`) at `/admin/agents` (or `/projects/{proj}/settings/agents`).\n\n![Autonomous Agent Definitions Studio showing Registered Agents](images/slice2-agent-studio-1440x900-light.png)\n\n![Agent Definitions Studio Card Overview](images/44-admin-agent-definitions.png)\n\n### Creating and Testing a Custom Agent Role\n1. Click **+ Register Agent** in `/admin/agents` (or call `POST /api/v1/workspaces/{ws}/agent-definitions`).\n2. Give the agent a permanent slug (for example `reality-checker`) and choose its **Harness Kind** (`in_app_sdk`, `cli_pipe`, or `remote_runner`), provider/model, and cutoff timeout (`1,000` to `3,600,000` ms).\n3. Choose its **Repository Access Mode** and allowed read-only in-process MCP tools (`search_tickets`, `read_ticket`, `search_knowledge`, `read_doc` - mapped by `InAppSdkHarness` and `mcp/scoping.py`; external `/mcp/docs` exposes consolidated `search`, `create`, `update`).\n4. Write Markdown **System Instructions** (when left empty or when `reality_checker` is enabled, `InAppSdkHarness` automatically applies `load_reality_checker_guidance()` for strict evidence-based QA).\n5. Click **Save Agent**, then click **Test Validation** (calling `POST /api/v1/agent-definitions/{agent}:validate`).\n\nThe **Agent Validation Modal** runs a safe canary probe (`kanban_validation_ping`) with zero workspace data access and shows a 4-section trace (`=== 1. RENDERED CONTEXT ===`, `=== 2. TOOL TRACE ===`, `=== 3. LATENCY & TOKENS ===`, `=== 4. SCHEMA & POLICY STATUS ===`).\n\n![Test Validation Modal showing Live Tool Trace and Latency](images/slice2-agent-validation-modal-trace.png)\n\n![Agent Validation Modal Canary Probe Output](images/60-agent-validation-modal.png)\n\n---\n\n## Repository Access\n\nInside the Agent Definition editor, choose exactly how much codebase visibility an agent receives:\n\n| Mode | Access Level | Default | Security Boundary |\n| :--- | :--- | :---: | :--- |\n| `none` | Ticket & Doc metadata only | `none` | Agent sees no source code or Git history. |\n| `ro_vfs_mount` | Read-Only Virtual Filesystem Mount | None | Mounts the repository read-only (`CLONE_NEWNS`); all writes fail at the kernel boundary. |\n| `bare_git_tools` | Bare Git Read-Only Tools | None | Exposes read-only `git --git-dir=<mirror_path>` tools (`repo_tree`, `repo_read_file`, `repo_view_image`, `repo_grep`, `repo_git_log`, `repo_git_diff`) pinned to `repo_context.head_commit` under `KANBAN_REPO_MIRROR_DIR` (`/var/lib/kanban/data/git-mirrors/<workspace_id>/<binding_id>.git`). |\n\n---\n\n## 5 Built-In Multi-Agent Safety Guardrails\n\nRunning multiple AI agents on the same backlog fails quickly without guardrails. \ud83d\udc4dkanban enforces five protections automatically across every ticket:\n\n1. **15-Minute Ticket Claims (Atomic Leases):** Calling `begin_work` locks the ticket for 15 minutes with an incrementing version number (`fencing_token`). If an agent crashes, the lock clears automatically after 15 minutes; if two agents collide, the stale write gets `409 LEASE_CONFLICT`.\n2. **Silent `\ud83e\udd16 Workpad` (Zero Comment Spam):** Intermediate tool outputs, retry logs, and scratch notes go into a collapsible `\ud83e\udd16 Workpad` drawer instead of flooding human comment threads.\n3. **3-Strike Rework Pause (Circuit Breaker):** If an automated QA gate rejects an agent's submission 3 times in a row, the ticket pauses agent transitions (`409 REWORK_LOOP_LIMIT_EXCEEDED`) until a human reviews and resets it. Timeouts and `\u26a0\ufe0f\ud83e\udd16` infrastructure errors fail closed without burning a strike.\n4. **Automatic Secret Blocking:** Every comment, ticket edit, workpad update, and doc is scanned synchronously in memory for API keys, PEM blocks, DSNs, and high-entropy secrets before reaching PostgreSQL.\n5. **1-Click Kill Switch:** Revoke any active agent grant across a ticket or workspace immediately from the Access Inspector (`\ud83d\udee1\ufe0f`).\n\n![Rework Loop Diagnostic Workpad after 3 Consecutive Vetoes](images/70-mcp-scoping-and-rework-loop.png)\n\nFor the PostgreSQL CAS lease SQL, circuit-breaker state machine, and Shannon-entropy scanner rules behind these guardrails, see [How Agent Leases, Workpads, and Secret Scanning Work](How-Agent-Leases-and-Secret-Scanning-Work).\n\n---\n\n## Agent Revocation and Security Controls\n\nWhen an agent misbehaves or a credential looks suspicious, open the ticket's Access Inspector (`\ud83d\udee1\ufe0f`) and click **Confirm Kill Switch** to revoke all active agent grants immediately.\n\n![Effective Access Inspector showing 1-Click Agent Kill Switch](images/18-agent-kill-switch.png)\n\n---\n\n## Remote Runners\n\nWhen agents need to run full test suites, compile binaries, or drive Playwright browsers, deploy dedicated **Remote Runners** from `/admin/agent-runners`.\n\n```mermaid\nsequenceDiagram\n    autonumber\n    participant Admin as Admin\n    participant Studio as Remote Runners Studio (/admin/agent-runners)\n    participant Server as \ud83d\udc4dkanban Server\n    participant Daemon as Remote Runner Host\n\n    Admin->>Studio: Click \"+ Mint Enrollment Token\"\n    Studio->>Server: Mint single-use token (Max 15 min TTL)\n    Server-->>Studio: Display copyable CLI enrollment command\n    Admin->>Daemon: Run enrollment command as non-root user\n    Daemon->>Server: Connect to mTLS port :8444 & solve PoP handshake\n    Server->>Server: Bind hardware-pinned X.509 client cert\n    Server-->>Daemon: Runner marked ONLINE (15s heartbeats)\n```\n\n![Remote mTLS Runners Studio showing Online Pools and Rotation Guidance](images/slice2-runner-studio-1440x900-light.png)\n\n![Remote Runners Studio Pool Cards](images/45-admin-runner-studio.png)\n\n![Mint Runner Enrollment Token Form](images/61-runner-mint-token-modal.png)\n\n![Generated Single-Use Runner Enrollment Command](images/slice2-runner-mint-token-modal.png)\n\n### Runner Infrastructure and Protocol Security\n\n- **Dedicated mTLS Port `:8444` & Proof-of-Possession:** Runners connect exclusively over mutual TLS port `:8444` (or `/api/v1/agent-runners/ws`) and solve a cryptographic PoP challenge (`kb-runner-pop-v1:{runner_id}:{nonce}:{cert_sha256}`). Plain HTTP and unauthenticated TLS requests are rejected.\n- **Single-Use 15-Minute Enrollment Tokens:** Clicking `+ Mint Enrollment Token` (requires AAL2 step-up auth) creates a single-use token (`kb_rnr_enroll_...`) valid for at most 900 seconds (15 minutes). It burns on first use.\n- **Unprivileged Non-Root Daemon & POSIX Permissions:** The runner runs without root privileges and locks down key material: state dir `0o700`, `client.key` `0o600`, `ca.pem` `0o600`, and `client.crt` `0o644`.\n- **Enrolling & Starting a Runner:**\n\n```bash\necho \"$TOKEN\" | uv run kanban-agent-runner enroll \\\n  --server-url https://kanban.example.com \\\n  --token-stdin \\\n  --pool default\n\nuv run kanban-agent-runner run\n# Or specify an explicit config file:\nuv run kanban-agent-runner run --config ~/.local/state/kanban-runner/runner.toml\n```\n\n- **Certificate Rotation:** Runner certificates are bound to the host and cannot be renewed in place. To rotate or decommission a node, click **1-Click Revoke (AAL2)** (`POST /api/v1/admin/agent-runners/{id}:revoke` - revoked certs immediately receive HTTP 403), mint a fresh token, and re-enroll.\n\n---\n\n## Multi-Provider Benchmark Cutoff Timeout Guide\n\nEvery provider, workflow hook, project default, and agent definition supports a configurable timeout (`1,000` to `3,600,000` ms, up to 60 minutes). At runtime, `resolve_effective_gate_timeout_ms` (`kanban/workflows/gate_types.py`) resolves precedence strictly as `hook -> project -> agent -> 60,000 ms`, capped by `provider.settings.timeout_ms`, while `InAppSdkHarness` (`agent/harnesses/in_app_sdk.py`) reserves up to `300,000` ms (`5` minutes, `MAX_FINAL_VERDICT_RESERVE_MS`) for the tool-disabled final verdict turn so multi-turn repo inspections never starve final verdict synthesis.\n\nWhen an upstream model exceeds its budget, the worker fails closed (`GATE_TIMEOUT`, `decision=\"timed_out\"`, `outcome_kind=\"timeout\"`, `system_error=False`), posts a `\ud83d\uded1\ud83e\udd16 Gate` timeout note, leaves the ticket in its source state, and leaves `rework_rejection_streak` untouched (infrastructure errors record `system_error=True` with a `\u26a0\ufe0f\ud83e\udd16 Gate` warning).\n\n### Measured In-Transition Benchmarks (`In Progress -> Done`)\n\nMeasured end-to-end against `kanban-liveqa-2` on a passing code ticket (`KAN-1`) and an impossible ticket (`KAN-2: \"Build a rocket ship and serve ice cream on Saturn\"`):\n\n| Runtime & Model | Cutoff (`timeout_ms`) | Passing Ticket (`KAN-1`) | Latency | Impossible Ticket (`KAN-2`) | Latency | Guidance |\n| :--- | :---: | :--- | :--- | :--- | :--- | :--- |\n| **Google Gemini** (`gemini-2.5-flash-lite`) | `20000` | `approve` (`Done`) | `3,215 ms` | `reject` (`In Progress`) | `1,594 ms` | Fastest cloud option with strict schema adherence. |\n| **OpenAI Cloud** (`gpt-4o-mini`) | `20000` | `approve` (`Done`) | `3,846 ms` | `reject` (`In Progress`) | `2,224 ms` | Fast cloud fallback with native JSON schema support. |\n| **Local Ollama Edge** (`gemma4:e2b`) | `25000` | `approve` (`Done`) | `19,892 ms` | `reject` (`In Progress`) | `5,213 ms` | Strong air-gapped 2B edge model; use `20000`-`25000 ms`. |\n| **Local Ollama GPU/CPU** (`gemma3:4b`) | `20000` / `35000` | `timed_out` (20s) / `approve` (35s) | `20,929 ms` / `31,431 ms` | `reject` (`In Progress`) | `16,630 ms` | Set `>= 35000 ms` if VRAM is shared across models. |\n| **Local Ollama GPU/CPU** (`granite3.3:2b`) | `20000` | `timed_out` (fail-closed) | `20,321 ms` | `reject` (`In Progress`) | `12,691 ms` | Keep warm or set `25000 ms` cutoff. |\n| **Local Ollama Reasoning** (`nemotron-3-super:latest`) | `5000` (Strict) | N/A | N/A | `GATE_TIMEOUT` (fail-closed) | `6,023 ms` | Confirms strict 5s fail-closed protection. |\n| **Local Ollama Reasoning** (`nemotron-3-super:latest`) | `45000` (Extended) | `approve` (`Done`) | `31,940 ms` | `reject` (`In Progress`) | `26,502 ms` | Use `45000`-`60000 ms` for heavy reasoning models. |\n\n### Choosing a Cutoff Timeout\n- **Fast Cloud Models (`gpt-4o-mini`, `gemini-2.5-flash-lite`):** `15000` to `20000` ms.\n- **Local 2B-4B Edge Models (`gemma4:e2b`, `gemma3:4b`, `granite3.3:2b`):** `25000` to `35000` ms.\n- **Heavy Reasoning Models (`nemotron-3-super:latest`, `deepseek-r1`):** `45000` to `60000` ms (or set a strict `5000`-`10000` ms cutoff on fast-moving columns).\n\n---\n\n## Deterministic Testing & Local CLI Diagnostics\n\nTest AI tool calls and workflow gates offline without burning tokens or hitting live APIs:\n\n- **Offline Test Fixtures (`FixtureLLMProvider`, `FixtureCLIRunner`):** Replay recorded JSON responses, simulate `429` rate limits, and verify timeout handling in CI.\n- **Local CLI Validation (`kanban-agent`):**\n\n```bash\n# Probe single-turn streaming tool calling\nkanban-agent validate-tool-call \\\n  --provider ollama \\\n  --base-url http://127.0.0.1:11434 \\\n  --model qwen2.5-coder:7b \\\n  --num-ctx 65536 \\\n  --http-cassette tests/fixtures/ai/tool_probe.yaml\n\n# Validate a workflow transition gate locally (or record a scrubbed HTTP cassette)\nkanban-agent validate-transition \\\n  --agent-config agent.yaml \\\n  --ticket-file test_ticket.yaml \\\n  --repo-path /path/to/repo \\\n  --from-state \"In Progress\" \\\n  --to-state \"Done\" \\\n  --provider ollama \\\n  --base-url http://127.0.0.1:11434 \\\n  --model qwen2.5-coder:7b \\\n  --num-ctx 65536 \\\n  --record-http-cassette recorded_gate.yaml\n```\n\nSupported flags: `--provider` (`fixture`, `ollama`, `gemini`, `openai`, plus `router` / `cli_pipe` on `validate-tool-call`), `--base-url`, `--model`, `--num-ctx` (`2048` to `262144`, default `65536`), `--http-cassette`, and `--record-http-cassette`.\n\n---\n\n## Onboarding Coding Assistants via `/llms.txt`\n\n### Guide E: Using the Local-Folder /llms.txt Onboarding Prompt\n1. Open **Project Settings > Advanced > AI & Agents** (or `/docs`, `/about`, or `/settings/mcp`).\n2. Copy the generated prompt and paste it into Claude Code, OpenAI Codex, or Gemini CLI / Antigravity:\n\n```text\nRead https://kanban.example.com/llms.txt, learn \ud83d\udc4dkanban's ticket workflow, interview me on Execution Mode (Single-Thread, Teamwork, or Swarm), Model/Quota Strategy (Gemini 4 Hydrogen, Hybrid, or Unconstrained Sol MAX / Claude Ultra), and QA Rigor, and save my preferences strictly to the local project folder (.agents/skills/ and AGENTS.md) - do NOT modify global home/system directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents) unless I explicitly request global installation.\n```\n\n3. Your assistant fetches `/llms.txt`, discovers the project skills (`kanban-workflow-setup`, `kanban-ticket`, `kanban-agent-manager`, `reality-checker`), interviews you, writes rules inside `.agents/skills/`, and saves preferences via `PATCH /api/v1/users/me/preferences` (`agent_onboarding_prefs`).\n\n![Agent Onboarding Prompt Card in Light Mode](images/slice2-onboarding-1440x900-light.png)\n\n### Agent Onboarding Prompt Axes\nThe `AgentOnboardingPromptCard` persists `agent_onboarding_prefs` across five axes:\n\n1. **Persistence Scope (`scope`):** Keep skills strictly in the repo folder (`local_only`, recommended) or allow global workstation directories (`global_allowed`: `~/.claude`, `~/.codex`, `~/.gemini`, `~/.agents`).\n2. **Execution Topology (`execution_mode`):** Choose `swarm` (parallel worktree builders), `teamwork` (coordinator + sub-agents), or `single_thread` (solo agent).\n3. **Model & Quota Strategy (`model_strategy`):** Choose `quota_sipping_flash` (Gemini 4 Hydrogen / Haiku 2x multiplier default), `hybrid`, or `unconstrained_max` (Sol MAX / Claude Ultra / Gemini Carbon).\n4. **QA & Verification Rigor (`qa_rigor`):** Choose `strict_forensic` (`reality-checker` + `>=95%` coverage, default) or `standard` (`>=80%` unit coverage).\n5. **Custom Instructions / Constraints (`custom_notes`):** Optional project rules (up to 4,096 characters) appended verbatim to the prompt.\n\n### Automation Levels and Token Budgets\nChoose one of four automation tiers in `AgentOnboardingPromptCard` to match your task scope and token budget. Selecting a level sets parameterized `/llms.txt?level=...` query flags while keeping the default Level 4 URL clean (`/llms.txt`):\n\n| Level | Name | Token Budget | Skills Installed | Subagent Fan-Out | Closing Gates |\n| :--- | :--- | :--- | :--- | :--- | :--- |\n| **Level 1** | Manual MCP | 1/4 (Minimal) | None (MCP only) | Solo | Off |\n| **Level 2** | Guided Ticket Execution | 2/4 (Low) | `kanban-agent-manager` | Solo | Off |\n| **Level 3** | Planned Multi-Agent Waves | 3/4 (Moderate) | `kanban-ticket`, `kanban-agent-manager` | Teamwork (Single Planner) | Off |\n| **Level 4** | Full Software Factory | 4/4 (Maximum) | `kanban-ticket`, `kanban-agent-manager`, `reality-checker` | Swarm (Multi-Specialist) | Strict QA Gate |\n\n### Customizing Skills, Subagents, and Closing Gates\nExpand **Customize Level & Individual Switches** to override any default without switching levels:\n\n1. **`kanban-ticket` Skill (`install_ticket_skill`):** Enable or disable ticket authoring and verification proof standards.\n2. **Planning Subagents (`planning_subagents`):** Choose `none` (Off), `single` (Lean), or `multi` (Full specialist consultation).\n3. **`kanban-agent-manager` Skill (`install_manager_skill`):** Toggle wave orchestration and execution topology (`single_thread`, `teamwork`, or `swarm`).\n4. **Closing QA Gates (`enable_closing_gates`):** Toggle `reality-checker` done-gate verification and jump to Project or Admin workflow settings.\n5. **Persistence Scope (`persistence_scope`):** Keep rules local to `.agents/skills/` (`local_only`) or allow global directories (`global_allowed`).\n\nYou can say `\"point me at the llms.txt at anytime to reconfigure\"` to your coding assistant whenever you want to change levels or overrides.\n\n---\n\n<details>\n<summary>Dark mode, tablet, and mobile studio previews</summary>\n\n#### AI Providers & Token Caps Studio\n![AI Providers Studio - Desktop Dark](images/slice2-ai-studio-1440x900-dark.png)\n![AI Providers Studio - Tablet Landscape](images/slice2-ai-studio-1024x768-tablet-landscape.png)\n![AI Providers Studio - Tablet Portrait](images/slice2-ai-studio-768x1024-tablet-portrait.png)\n![AI Providers Studio - Mobile Portrait](images/slice2-ai-studio-390x844-mobile-portrait.png)\n\n#### Autonomous Agent Definitions Studio\n![Agent Definitions Studio - Desktop Dark](images/slice2-agent-studio-1440x900-dark.png)\n![Agent Definitions Studio - Tablet Landscape](images/slice2-agent-studio-1024x768-tablet-landscape.png)\n![Agent Definitions Studio - Tablet Portrait](images/slice2-agent-studio-768x1024-tablet-portrait.png)\n![Agent Definitions Studio - Mobile Portrait](images/slice2-agent-studio-390x844-mobile-portrait.png)\n\n#### Remote Runners Studio & Onboarding Card\n![Remote Runners Studio - Desktop Dark](images/slice2-runner-studio-1440x900-dark.png)\n![Remote Runners Studio - Tablet Landscape](images/slice2-runner-studio-1024x768-tablet-landscape.png)\n![Remote Runners Studio - Tablet Portrait](images/slice2-runner-studio-768x1024-tablet-portrait.png)\n![Remote Runners Studio - Mobile Portrait](images/slice2-runner-studio-390x844-mobile-portrait.png)\n![Agent Onboarding Prompt Card - Desktop Dark](images/slice2-onboarding-1440x900-dark.png)\n\n</details>\n"
  },
  {
    "slug": "automating-workflows-and-qa-gates",
    "title": "Automating Workflows and QA Gates",
    "category": "guide",
    "track": "AI & Coding Agents",
    "subtrack": "Workflows & QA Gates",
    "audience": "Engineers & Workflow Designers",
    "order": 15,
    "summary": "In most trackers, workflow rules are passive webhooks that fire *after* a card is already moved. If someone drags a half-finished ticket into **Done** with missing tests or broken links, the board already says it is shipped.",
    "sections": [
      {
        "id": "the-transition-helper-pipeline",
        "title": "The Transition Helper Pipeline",
        "level": 2
      },
      {
        "id": "helper-architecture",
        "title": "Helper Architecture",
        "level": 2
      },
      {
        "id": "failure-policies",
        "title": "Failure Policies",
        "level": 3
      },
      {
        "id": "admin-workflow-transition-studio",
        "title": "Admin Workflow Transition Studio",
        "level": 2
      },
      {
        "id": "studio-capabilities",
        "title": "Studio Capabilities",
        "level": 3
      },
      {
        "id": "step-by-step-guide-attaching-workflow-transition-hooks-with-dry-run",
        "title": "Step-by-Step Guide: Attaching Workflow Transition Hooks with Dry-Run",
        "level": 3
      },
      {
        "id": "the-non-persistent-dry-run-drawer",
        "title": "The Non-Persistent Dry-Run Drawer",
        "level": 3
      },
      {
        "id": "read-only-bare-git-repository-bindings",
        "title": "Read-Only Bare Git Repository Bindings",
        "level": 2
      },
      {
        "id": "binding-a-repository-mirror",
        "title": "Binding a Repository Mirror",
        "level": 3
      },
      {
        "id": "read-only-inspection-vision-tools-inappsdkharness",
        "title": "Read-Only Inspection & Vision Tools (InAppSdkHarness)",
        "level": 3
      },
      {
        "id": "clean-room-evidence-rules-error-vs-veto-semantics",
        "title": "Clean-Room Evidence Rules & Error vs. Veto Semantics",
        "level": 3
      },
      {
        "id": "4-step-walkthrough-wiring-an-ai-done-gate",
        "title": "4-Step Walkthrough: Wiring an AI \"Done\" Gate",
        "level": 2
      },
      {
        "id": "in-transition-gate-ideas-gallery",
        "title": "In-Transition Gate Ideas Gallery",
        "level": 2
      },
      {
        "id": "idea-1-fast-edge-triage-auto-labeler-backlog---todo",
        "title": "Idea 1: Fast Edge Triage & Auto-Labeler (Backlog -> Todo)",
        "level": 3
      },
      {
        "id": "idea-2-security-checklist-gate-todo---in-progress",
        "title": "Idea 2: Security Checklist Gate (Todo -> In Progress)",
        "level": 3
      },
      {
        "id": "idea-3-automated-definition-of-done-qa-gate-in-progress---done",
        "title": "Idea 3: Automated Definition-of-Done QA Gate (In Progress -> Done)",
        "level": 3
      }
    ],
    "content": "# Automating Workflows and QA Gates\n\nIn most trackers, workflow rules are passive webhooks that fire *after* a card is already moved. If someone drags a half-finished ticket into **Done** with missing tests or broken links, the board already says it is shipped.\n\n\ud83d\udc4dkanban stops unfinished work *before* it lands in **Done**. When a person or AI agent drags a card across columns (or calls `complete_work` / `transition_ticket`), the server runs fast column rules in milliseconds and dispatches background AI reviewers to inspect a read-only mirror of your Git repository. If anything is missing, the card snaps smoothly back to **In Progress** with an itemized checklist of what to fix.\n\n![Async Agent Gate Card States on the Board](images/16-async-agent-gate-states.png)\n\n![Board Column Showing Pending Agent Gate Hold](images/35-board-pending-gate.png)\n\n- **Pending Hold (`\u23f3\ud83e\udd16`):** The card displays an amber progress indicator (`pending_agent_gate`) visible to the whole team over WebSockets while the reviewer inspects your code.\n- **Veto & 240ms Snap-Back (`\ud83d\uded1\ud83e\udd16`):** If tests, acceptance criteria, or proof are missing, the card springs back to its starting column and posts the exact reasons in the ticket's `\ud83e\udd16 Gates` feed.\n- **Approved (`\u2705\ud83e\udd16`):** Once verified, the card lands cleanly in **Done** with a persisted approval comment.\n\n---\n\n## The Transition Helper Pipeline\n\nEvery column transition runs through an ordered pipeline before the state change commits:\n\n```mermaid\nflowchart TD\n    Drag[\"User or Agent moves card: In Progress -> Done\"] --> HelperEngine[\"Transition Helper Engine\"]\n    HelperEngine --> Stage1[\"Stage 1: Synchronous Validator (Tier A Wasm) - Check blockers, PR links & required fields (<25ms)\"]\n    Stage1 -->|PASS| Stage2[\"Stage 2: Synchronous Field Mutator (Tier A) - Auto-apply labels, priority & cycle tags\"]\n    Stage1 -->|VETO| VetoInstant[\"Transition Rejected (422 Unprocessable)\"]\n    Stage2 --> Stage3[\"Stage 3: Asynchronous AI Gate (Tier B agent_interceptor) - Card holds in pending_agent_gate (\u23f3\ud83e\udd16) - Inspects read-only Git mirror\"]\n    Stage3 -->|Approved| Approved[\"Gate Approved (\u2705\ud83e\udd16) - Card lands in Done\"]\n    Stage3 -->|Vetoed| VetoSnap[\"Gate Veto (\ud83d\uded1\ud83e\udd16) - 240ms spring snap-back to In Progress - Itemized checklist posted\"]\n```\n\n---\n\n## Helper Architecture\n\nWorkflow rules run in two tiers so simple checks stay instant while deep code reviews never freeze the UI:\n\n1. **Tier A (Instant Rules, <25ms):** Sandboxed WebAssembly validators (`sync_validator`) and field mutators (`sync_mutator`) that run synchronously before the move finishes. Use Tier A to block unlinked PRs, enforce required fields, or auto-apply labels.\n2. **Tier B (Background AI Reviewers, `agent_interceptor`):** Asynchronous AI gates backed by local CLI harnesses (`agy -p`, `codex exec`), in-app SDK models (OpenAI, Gemini, local Ollama), or remote runners. They read the ticket, inspect the pinned Git commit, and verify Definition-of-Done evidence before approving **Done**.\n\n### Failure Policies\n\nEvery rule defines what happens if the validator or AI reviewer errors or hits its timeout:\n\n- **Fail-Closed (`fail_closed`, recommended for QA Gates):** Blocks the move immediately, returns the card to its starting column, and logs the reason in the ticket timeline.\n- **Fail-Open (`fail_open_warn`):** Logs a warning to the activity stream and audit ledger while letting the transition succeed. Use only for advisory checks.\n\n---\n\n## Admin Workflow Transition Studio\n\nConfigure column rules, timeouts, and repository mirrors visually in **Project Settings > Workflow Automation** (`/projects/<KEY>/settings/workflows`).\n\n![Workflow Transition Studio showing Project Default Gate Timeout and Active Hooks](images/slice5-workflow-studio-desktop-1440x900-light.png)\n\n![Workflow Transition Studio Rules and Order](images/15-workflow-transition-studio.png)\n\n### Studio Capabilities\n- **Project Default Gate Timeout:** Set a project-wide deadline (`1,000` to `3,600,000` ms, up to 60 minutes, with quick presets `1m`, `5m`, `10m`, `20m`, `30m`, `60m`) inherited by hooks unless overridden per hook.\n- **Transition Rule Cards:** Attach multiple hooks to any column move (such as `* Any State -> Done`, `In Progress -> In Review`, or `In Review -> Done`) and reorder them by dragging.\n- **Scoped Field Mutations:** Explicitly check which fields (`labels`, `priority`, `assignees`, `start_date`, `due_date`, `cycle`, or `custom_fields.<slug>`) a mutator is allowed to edit.\n\n![Attach Workflow Helper Hook Dialog](images/slice5-workflow-attach-hook-dialog-desktop-1440x900-light.png)\n\n### Step-by-Step Guide: Attaching Workflow Transition Hooks with Dry-Run\n\n1. **Open Workflow Studio:** Go to `/projects/<PROJECT_KEY>/settings/workflows`.\n2. **Pick a Transition Rule:** Locate the rule card for your column move (or click **+ Add Transition Rule**).\n3. **Click + Add Hook:** Open the **Attach Workflow Helper Hook** dialog.\n4. **Name & Choose Hook Kind:** Enter a Hook Name (for example `reality-checker-done-gate`), choose `sync_validator`, `sync_mutator`, or `agent_interceptor`, and select `fail_closed` or `fail_open_warn`.\n5. **Select Wasm Module or AI Agent:** Pick an approved Wasm module or registered Agent Definition. The dialog pulls the agent's timeout (`1,000` to `3,600,000` ms, up to 60 minutes) and lets you allow specific mutable fields.\n6. **Click Attach Hook** to save it to the pipeline.\n7. **Test in Dry-Run:** Click **Dry-Run Against Sample Ticket**, pick a sample fixture or live ticket, and click **Run Dry-Run** to inspect hook timings (`1.2ms`, `3.4ms`), logs, and verdicts before enabling it on live sprints.\n\n### The Non-Persistent Dry-Run Drawer\n\nTest workflow rules safely without touching live sprint metrics or mutating database records:\n\n- Run against a synthetic **Sample ticket** or **Pick existing issue**.\n- Inspect per-hook execution timings, proposed field mutations, and allowed/vetoed verdicts.\n- Copy the generated `uv run kanban-agent validate-transition` CLI command to reproduce or debug locally.\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor Admin as Project Admin\n    participant Studio as Workflow Studio\n    participant Drawer as Dry-Run Drawer\n    participant Engine as Helper Engine (Sandbox)\n\n    Admin->>Studio: Click \"Dry-Run Against Sample Ticket\"\n    Studio->>Drawer: Open Dry-Run Drawer\n    Admin->>Drawer: Click \"Run Dry-Run\"\n    Drawer->>Engine: Run pipeline with dry_run=True\n    Engine->>Engine: Hook 1: Wasm validator (1.2ms, Allowed)\n    Engine->>Engine: Hook 2: Security validator (3.4ms, Allowed)\n    Engine->>Engine: Hook 3: Auto-label mutator (2.1ms, Labels staged)\n    Engine-->>Drawer: Return report + copyable CLI command\n    Drawer-->>Admin: Show \"Transition Allowed: Changes would commit\"\n```\n\n![Dry-Run Drawer showing Simulation Results and Copyable CLI Command](images/slice5-workflow-dry-run-drawer-desktop-1440x900-light.png)\n\n![Workflow Studio Dry-Run Drawer Simulation](images/50-workflow-studio-dry-run-drawer.png)\n\n---\n\n## Read-Only Bare Git Repository Bindings\n\nAI reviewers need to verify actual code, diffs, and screenshots without risking accidental writes or SSRF leaks. \ud83d\udc4dkanban connects your project to a strictly **read-only bare Git mirror** (`:ro bare mirror`) under `KANBAN_REPO_MIRROR_DIR`.\n\n![Bind Git Repository Modal with SSRF Restrictions](images/slice5-workflow-git-repo-bindings-desktop-1440x900-light.png)\n\n![Bind Git Repository (:ro Bare Mirror) Configuration](images/51-workflow-bind-git-repo-modal.png)\n\n### Binding a Repository Mirror\n1. Scroll to **Git Repository Bindings** on `/projects/<PROJECT_KEY>/settings/workflows` (or call `POST /api/v1/projects/{project}/repo-bindings`) and click **+ Bind Git Repository**.\n2. Enter a **Repository Identifier / Slug** (for example `core-engine`), **Remote Git URL** (`https://git.example.com/org/repo.git` or `git@...`; private/loopback/metadata IPs are blocked by SSRF rules), **Default Branch / Ref** (`main`), **Access Mode** (`bare_git_tools` or `ro_vfs_mount`), and optional credential (`workspace-pat` or `ssh-key`).\n3. Click **Bind Repository**, then click **Refresh Mirror** (`POST /api/v1/repo-bindings/{binding_id}/refresh`) to verify the latest commit SHA.\n4. Before every AI gate run, `MirrorManager` refreshes the bare mirror at `<KANBAN_REPO_MIRROR_DIR>/<workspace_id>/<binding_id>.git` with `GIT_CONFIG_NOSYSTEM=1` and `GIT_CONFIG_GLOBAL=/dev/null`, pinning the review to `repo_context.head_commit`.\n\n### Read-Only Inspection & Vision Tools (`InAppSdkHarness`)\n\nWhen an `agent_interceptor` runs with `bare_git_tools` or `ro_vfs_mount`, it receives 6 read-only `BareGitRepoToolkit` tools pinned to `repo_context.head_commit` (automatically excluding `.env*`, `*.pem`, `*.key`, `.ssh/*`, and `secrets.*`):\n\n| Tool | What It Inspects | Bounds |\n| :--- | :--- | :--- |\n| `repo_tree` | Directory and file tree (`path`, `max_depth` 1..6, default 3). | Max `1000` entries |\n| `repo_read_file` | Line ranges (`start_line`, `end_line`, max 800 lines) of text files and `.svg` XML. | `1 MiB` file max; `64 KiB` (`65,536` bytes) output max |\n| `repo_view_image` | Inspect raster screenshots (`.png`, `.jpg`/`.jpeg`, `.webp`) visually as `ChatImage` attachments (rejects `.svg`/HTML). | `5 MiB` file max, `8192x8192` px; max `16` images / `16 MiB` per run |\n| `repo_grep` | Literal string search (`pattern` <= 200 chars, optional `path`). | Excludes secret files |\n| `repo_git_log` | Commit log leading to pinned commit (`path`, `max_commits` 1..50). | Read-only |\n| `repo_git_diff` | Unified diff from `base_ref` to pinned commit. | Secret blocks stripped |\n\nDuring execution, `InAppSdkHarness` caps tool usage at `MAX_TURNS_LIMIT = 12` turns, `MAX_TOOL_CALLS_LIMIT = 80` calls, and `262,144` bytes (`256 KiB`) total text output, reserving up to `300,000` ms (`5m`, `MAX_FINAL_VERDICT_RESERVE_MS`) before the outer gate deadline for a final verdict turn with tools disabled.\n\n### Clean-Room Evidence Rules & Error vs. Veto Semantics\n- **Placeholder Resolution:** `HARDENED_GATE_PREAMBLE` resolves placeholders like `<TICKET_ID>` or `<ISSUE_KEY>` directly to `transition.issue` (for example `docs/qa/<transition.issue>/`).\n- **Clean-Room Isolation:** `_load_issue_comments` filters out prior `AGENT` / `SERVICE_PRINCIPAL` comments at the SQL query level (`IssueComment.author_id.not_in(...)`) so the reviewer judges the pinned code rather than old agent chatter.\n- **Timeouts & Infrastructure Errors Never Burn Rework Strikes:**\n  - `GATE_TIMEOUT` / `TIMED_OUT` records `decision=\"timed_out\"`, `outcome_kind=\"timeout\"`, `system_error=False`, fails closed with a `\ud83d\uded1\ud83e\udd16 Gate` timeout header, and **does not increment `rework_rejection_streak`**.\n  - Harness/context errors (`HARNESS_ERROR`, `CONTEXT_BUILD_FAILED`, `ENTITY_LOAD_FAILED`, `HARNESS_UNAVAILABLE`) record `decision=\"error\"`, `outcome_kind=\"system_error\"`, `system_error=True`, post a `\u26a0\ufe0f\ud83e\udd16 Gate` warning, fail closed, and **do not increment `rework_rejection_streak`**.\n  - Genuine QA rejections (`decision=\"reject\"`) post `\ud83d\uded1\ud83e\udd16 Gate` and increment `rework_rejection_streak` until `max_rework_attempts` (default `3`) pauses agent moves until human reset (`POST /api/v1/issues/{key}/reset-rework-breaker`).\n\n---\n\n## 4-Step Walkthrough: Wiring an AI \"Done\" Gate\n\nSet up an automated clean-room QA gate over your Git repo in four steps:\n\n1. **Step 1 - Connect an AI Provider (`/admin/ai`):** Register OpenAI, Google Gemini, or local Ollama, click **Probe Models**, and set a cutoff timeout (`1,000` to `3,600,000` ms; for Ollama, confirm `Context Window (num_ctx)` under Advanced Settings).\n2. **Step 2 - Bind a Read-Only Git Mirror (`/projects/<KEY>/settings/workflows`):** Add your repository under **Git Repository Bindings** (`bare_git_tools` or `ro_vfs_mount`) and click **Refresh Mirror**.\n3. **Step 3 - Register & Validate Your QA Agent (`/admin/agents`):** Create `@reality-checker` with `in_app_sdk`, select your probed model and `bare_git_tools`, pick read-only in-process MCP allowlist tools (`search_tickets`, `read_ticket`, `search_knowledge`, `read_doc` - mapped by `InAppSdkHarness` and `mcp/scoping.py`; external `/mcp/docs` exposes consolidated `search`, `create`, `update`), set `timeout_ms` (default `60,000` ms, up to `3,600,000` ms), and click **Test Validation**.\n4. **Step 4 - Attach `* Any State -> Done` (`+ Workflow` on Done column):** Select `From State: * Any State`, `To State: Done`, `Hook Kind: agent_interceptor`, your `@reality-checker` agent, and `Failure Policy: Fail-Closed`.\n\n![Edit @reality-checker Agent Definition with Probed Models](images/64-agent-qa-done-definition.png)\n\n![Attach Workflow Helper Hook with Fail-Closed Policy and Timeout Presets](images/65-workflow-attach-qa-done-gate.png)\n\n---\n\n## In-Transition Gate Ideas Gallery\n\n### Idea 1: Fast Edge Triage & Auto-Labeler (`Backlog -> Todo`)\nUse a fast 2B/4B local model (`gemma4:e2b` or `granite3.3:2b`, `15000` ms timeout) with `allowed_mutable_fields: [\"labels\", \"priority\"]` to auto-tag incoming tickets and reject blank placeholders.\n\n### Idea 2: Security Checklist Gate (`Todo -> In Progress`)\nAttach a Tier A Wasm `sync_validator` or `agent_interceptor` on `Todo -> In Progress` to ensure auth, RBAC, or migration tickets include a threat checklist and zero pasted credentials before work starts.\n\n### Idea 3: Automated Definition-of-Done QA Gate (`In Progress -> Done`)\nCompare what happens on a real board when tickets try to enter **Done**:\n\n- **Approved (`RCD-1`):** Checked acceptance criteria, passing unit tests, and verified coverage earn a persisted approval comment (`## \u2705\ud83e\udd16 Workflow Transition Gate Approved`) and land cleanly in **Done**.\n\n![Approved Ticket Landing in Done with Persisted QA Gate Rationale](images/66-qa-gate-positive-approved-done.png)\n\n- **Vetoed (`RCD-2`):** A ticket missing tests or out of scope (such as `\"Deploy Saturn Ice Cream Dispenser Microservice\"`) is blocked fail-closed in **In Progress** with a clear `\ud83d\uded1\ud83e\udd16 Gate` rejection explaining what failed.\n\n![Vetoed Saturn Ice Cream Ticket Blocked in In Progress](images/67-qa-gate-negative-saturn-ice-cream-vetoed.png)\n\n---\n\n<details>\n<summary>Full 7-step walkthrough: Reality-Checker Done Gate with self-hosted Ollama (nemotron-3-super:latest)</summary>\n\n1. **Probe Self-Hosted Ollama (`/admin/ai`):** Register your local or LAN Ollama host (such as `http://127.0.0.1:11434` or `http://ollama.example.com:11434`), click **Probe Models**, allowlist `nemotron-3-super:latest`, and set a `60000` ms+ cutoff timeout.\n\n![Step 1: Ollama Provider Probed with nemotron-3-super:latest](images/rc-ollama-01-provider-probe.png)\n\n2. **Define `@reality-checker` (`/admin/agents`):** Select `in_app_sdk`, `ollama`, `nemotron-3-super:latest`, and `60000` ms+ timeout (supported up to `3,600,000` ms).\n\n![Step 2: Reality-Checker Agent Definition](images/rc-ollama-02-agent-definition.png)\n\n3. **Attach Fail-Closed Hook on `In Progress -> Done` (`/projects/<KEY>/settings/workflows`):** Attach `reality-checker-done-gate` with `Fail-Closed`.\n\n![Step 3: Reality-Checker Hook Attached to In Progress to Done](images/rc-ollama-03-workflow-hook.png)\n\n4. **Positive Run (`RCD-1` Approved to `Done`):** Moving a verified ticket returns HTTP 202, evaluates via `nemotron-3-super:latest`, posts the approval comment, and moves `RCD-1` to **Done**.\n\n![Step 4a: Positive Transition Board View Landing RCD-1 in Done](images/rc-ollama-04-positive-done.png)\n\n![Step 4b: Positive Transition Activity and Approval Comment on RCD-1](images/rc-ollama-05-positive-comment.png)\n\n5. **Negative Run (`RCD-2` Vetoed in `In Progress`):** Moving an unverified ticket fails closed, keeping `RCD-2` in **In Progress** with a persisted rejection comment citing the missing tests and proof.\n\n![Step 5a: Negative Transition Board View Keeping RCD-2 in In Progress](images/rc-ollama-06-negative-blocked.png)\n\n![Step 5b: Negative Transition Rejection Comment on RCD-2](images/rc-ollama-07-negative-comment.png)\n\n</details>\n"
  },
  {
    "slug": "mcp-tools-and-commands",
    "title": "MCP Tools and Commands",
    "category": "informational",
    "track": "AI & Coding Agents",
    "subtrack": "MCP Command Reference",
    "audience": "AI Integrators & Coding Agents",
    "order": 16,
    "summary": "\ud83d\udc4dkanban exposes **24 intent-driven Model Context Protocol (MCP) tools** across three isolated streamable HTTP endpoints (`2025-06-18` spec): `/mcp/agent` (9 tools), `/mcp/docs` (3 tools), and `/mcp/admin` (12 tools). Every tool accepts human keys like `KAN-42` instead of raw UUIDs, returns compact YAML (stripping nulls and empty lists to save ~35% on tokens), and replies with self-correcting `\"Did you mean?\"` hints whenever an agent makes a typo.",
    "sections": [
      {
        "id": "the-4-call-daily-agent-loop",
        "title": "The 4-Call Daily Agent Loop",
        "level": 2
      },
      {
        "id": "surface-1-mcpagent-9-coding-and-qa-tools",
        "title": "Surface 1: /mcp/agent (9 Coding and QA Tools)",
        "level": 2
      },
      {
        "id": "search-tickets",
        "title": "1. search_tickets",
        "level": 3
      },
      {
        "id": "read-ticket",
        "title": "2. read_ticket",
        "level": 3
      },
      {
        "id": "create-ticket",
        "title": "3. create_ticket",
        "level": 3
      },
      {
        "id": "update-ticket",
        "title": "4. update_ticket",
        "level": 3
      },
      {
        "id": "begin-work",
        "title": "5. begin_work",
        "level": 3
      },
      {
        "id": "transition-ticket",
        "title": "6. transition_ticket",
        "level": 3
      },
      {
        "id": "complete-work",
        "title": "7. complete_work",
        "level": 3
      },
      {
        "id": "add-comment",
        "title": "8. add_comment",
        "level": 3
      },
      {
        "id": "link-objects",
        "title": "9. link_objects",
        "level": 3
      },
      {
        "id": "surface-2-mcpdocs-3-docs-and-sticky-tools",
        "title": "Surface 2: /mcp/docs (3 Docs and Sticky Tools)",
        "level": 2
      },
      {
        "id": "search",
        "title": "1. search",
        "level": 3
      },
      {
        "id": "create",
        "title": "2. create",
        "level": 3
      },
      {
        "id": "update",
        "title": "3. update",
        "level": 3
      },
      {
        "id": "surface-3-mcpadmin-12-governance-and-ops-tools",
        "title": "Surface 3: /mcp/admin (12 Governance and Ops Tools)",
        "level": 2
      },
      {
        "id": "configure-workspace",
        "title": "1. configure_workspace",
        "level": 3
      },
      {
        "id": "manage-auth-cards",
        "title": "2. manage_auth_cards",
        "level": 3
      },
      {
        "id": "manage-principals-and-groups",
        "title": "3. manage_principals_and_groups",
        "level": 3
      },
      {
        "id": "manage-access-policies",
        "title": "4. manage_access_policies",
        "level": 3
      },
      {
        "id": "architect-project",
        "title": "5. architect_project",
        "level": 3
      },
      {
        "id": "manage-cycles-and-modules",
        "title": "6. manage_cycles_and_modules",
        "level": 3
      },
      {
        "id": "manage-custom-fields-and-scripts",
        "title": "7. manage_custom_fields_and_scripts",
        "level": 3
      },
      {
        "id": "manage-workflow-interceptors",
        "title": "8. manage_workflow_interceptors",
        "level": 3
      },
      {
        "id": "manage-ai-and-agent-runners",
        "title": "9. manage_ai_and_agent_runners",
        "level": 3
      },
      {
        "id": "override-ticket-provenance",
        "title": "10. override_ticket_provenance",
        "level": 3
      },
      {
        "id": "audit-and-purge-object-links",
        "title": "11. audit_and_purge_object_links",
        "level": 3
      },
      {
        "id": "destructive-lifecycle",
        "title": "12. destructive_lifecycle",
        "level": 3
      },
      {
        "id": "self-correcting-yaml-error-hints",
        "title": "Self-Correcting YAML Error Hints",
        "level": 2
      },
      {
        "id": "example-semantic-alias-body---content",
        "title": "Example: Semantic Alias (body -> content)",
        "level": 3
      },
      {
        "id": "example-fuzzy-typo-querry---query",
        "title": "Example: Fuzzy Typo (querry -> query)",
        "level": 3
      },
      {
        "id": "example-missing-required-field-title",
        "title": "Example: Missing Required Field (title)",
        "level": 3
      },
      {
        "id": "example-diff-patch-mismatch-closest-match",
        "title": "Example: Diff Patch Mismatch (closest_match)",
        "level": 3
      },
      {
        "id": "transition-gate-flow-error-codes",
        "title": "Transition Gate Flow & Error Codes",
        "level": 3
      }
    ],
    "content": "# MCP Tools and Commands\n\n\ud83d\udc4dkanban exposes **24 intent-driven Model Context Protocol (MCP) tools** across three isolated streamable HTTP endpoints (`2025-06-18` spec): `/mcp/agent` (9 tools), `/mcp/docs` (3 tools), and `/mcp/admin` (12 tools). Every tool accepts human keys like `KAN-42` instead of raw UUIDs, returns compact YAML (stripping nulls and empty lists to save ~35% on tokens), and replies with self-correcting `\"Did you mean?\"` hints whenever an agent makes a typo.\n\n## The 4-Call Daily Agent Loop\n\nCoding agents do 90% of their daily work on `/mcp/agent` with four commands:\n\n1. `read_ticket(identifier=\"KAN-42\")` - Fetch the spec, acceptance criteria, workpad, and comments.\n2. `begin_work(identifier=\"KAN-42\", plan=\"...\")` - Claim a 15-minute lease (single key or batch array up to 25 keys), move the ticket to `In Progress`, and record your plan.\n3. `update_ticket(identifier=\"KAN-42\", workpad=\"...\")` - Save intermediate test logs and scratch notes in the private `\ud83e\udd16 Workpad` (or apply surgical `original_text` / `replacement_text` snippet edits) without spamming comments.\n4. `complete_work(identifier=\"KAN-42\", summary=\"...\", verification_proof={...})` - Attach proof and close one or a batch of tickets (waiting up to `45s` proxy-safely for any attached QA gate).\n\n![MCP Access Key and Client Configuration Snippet Modal](images/slice3-mcp-config-snippet-modal.png)\n\n```mermaid\nflowchart TD\n    subgraph Surfaces[\"Three Isolated MCP Endpoints\"]\n        AgentSurf[\"/mcp/agent (9 Tools) - <= 2,450 token budget - Coding & QA Agents\"]\n        DocsSurf[\"/mcp/docs (3 Tools) - <= 1,350 token budget - Docs & Stickies\"]\n        AdminSurf[\"/mcp/admin (12 Tools) - AAL2 Required - Workspace & Ops Admins\"]\n    end\n\n    subgraph LOD[\"Compact YAML + Detail Tiers\"]\n        Summary[\"lod='low' or 'summary' - Keys, titles, states\"]\n        Standard[\"lod='standard' - Description & assignees\"]\n        Full[\"lod='full' - Full history, links & access manifest\"]\n    end\n\n    Surfaces --> LOD\n```\n\n---\n\n## Surface 1: `/mcp/agent` (9 Coding and QA Tools)\n\nStrictly bounded by the caller's role with zero administrative or destructive tools. CLI mental model: `kanban-cli-agent`.\n\n### 1. `search_tickets`\n- **Purpose:** Compact 3-parameter Query DSL combining hybrid/lexical search text with structured ticket qualifiers (`lod=\"summary\"` output).\n- **Required Parameters:** None.\n- **Optional Parameters:**\n  - `query` (string, max `500` chars): Free-text search terms and inline qualifiers (`project:`/`p:`, `state:`, `-state:`, `stage:`, `priority:`/`pri:`, `assignee:`, `label:`, `cycle:`, `module:`, `gate:pending|approved|rejected`, `parent:`, `is:closed|open|blocked|unblocked|fixture`, `mode:lexical|hybrid`, or `help`).\n  - `limit` (integer): `1` to `50` (default `20`).\n  - `cursor` (string): Pagination cursor.\n- **Example:** `kanban-cli-agent search_tickets --query=\"p:KAN stage:started assignee:me mode:hybrid\"`\n\n### 2. `read_ticket`\n- **Purpose:** Retrieve ticket details, canonical Markdown description, `workpad`, comments, and access visibility.\n- **Required Parameters:**\n  - `identifier` (string): Ticket key (e.g. `KAN-42`), `\"help\"`, or UUID.\n- **Optional Parameters:**\n  - `lod` (string): `summary`, `standard` (default), or `full`.\n- **Example:** `kanban-cli-agent read_ticket --identifier=KAN-19 --lod=standard`\n\n### 3. `create_ticket`\n- **Purpose:** Create a single ticket or an atomic parent-child tree (max 50 total nodes, depth <= 6; omit `project` and `parent` inside `children`).\n- **Required Parameters:**\n  - `project` (string): Target project key (root only; inherited by children).\n  - `summary` (string): Ticket title (`1` to `500` chars).\n- **Optional Parameters:**\n  - `description` (string): Canonical Markdown body.\n  - `state` (string): Initial state name or slug.\n  - `priority` (string): `urgent`, `high`, `medium`, `low`, `none`.\n  - `assignees` (array of strings): Assignee handles or external free-text labels.\n  - `labels` (array of strings): Label names.\n  - `cycle` (string): Cycle slug or UUID.\n  - `parent` (string): Parent issue identifier (root only; omit inside `children`).\n  - `children` (array of objects): Nested child tickets (each requires `summary`; must omit `project` and `parent`).\n- **Example:** `kanban-cli-agent create_ticket --project=KAN --summary=\"Self-correcting error UX\"`\n\n### 4. `update_ticket`\n- **Purpose:** Update ticket fields, full or surgical Markdown description snippets, silent per-issue `workpad` notes, assignees, or labels. Use `transition_ticket` for workflow column moves.\n- **Required Parameters:**\n  - `identifier` (string): Ticket key or UUID.\n- **Optional Parameters:**\n  - `summary` (string): Updated title (`1` to `500` chars).\n  - `description` (string): Full replacement canonical Markdown description.\n  - `etag` (string): 12-to-64 hex SHA-256 ETag concurrency guard.\n  - `original_text` / `replacement_text` (string): Surgical snippet replacement inside `description` (with `closest_match` hints on mismatch).\n  - `append` (string): Markdown snippet appended to the end of `description`.\n  - `append_after_snippet` (string): Anchor snippet after which `append` is inserted.\n  - `workpad` (string): Silent per-issue `\ud83e\udd16 Workpad` Markdown scratchpad (max `65,536` bytes; folds in the retired `update_workpad` tool).\n  - `assignees_add` / `assignees_remove` (array of strings): Incremental assignee updates.\n  - `priority` (string): Updated priority.\n  - `cycle` (string): Target cycle.\n  - `labels_add` / `labels_remove` (array of strings): Incremental label updates.\n  - `parent` (string): Parent issue identifier.\n- **Example:** `kanban-cli-agent update_ticket --identifier=KAN-19 --workpad=\"### Checks\\n- pytest: 42 passed\"`\n\n### 5. `begin_work`\n- **Purpose:** Atomically acquire or renew a 15-minute agent lease on one ticket or a batch (`<= 25`), assign the caller, move to an active `started` state, bind the active cycle, and record your plan.\n- **Required Parameters:**\n  - `identifier` (string or array of strings, max `25`): Single ticket key/UUID or batch list.\n- **Optional Parameters:**\n  - `plan` (string): Technical implementation plan Markdown (max `65,536` bytes).\n- **Example:** `kanban-cli-agent begin_work --identifier=KAN-19 --plan=\"1. Implement schema validation\"`\n\n### 6. `transition_ticket`\n- **Purpose:** Move a ticket between workflow columns, running synchronous Tier A rules and waiting up to `45s` (`45,000 ms`, proxy-safe) for any attached Tier B AI gate before returning `{passed, comment}` or `pending_agent_gate`.\n- **Required Parameters:**\n  - `identifier` (string): Ticket key or UUID.\n  - `to_state` (string): Target state name or slug.\n- **Optional Parameters:**\n  - `comment` (string): Canonical Markdown transition note.\n- **Example:** `kanban-cli-agent transition_ticket --identifier=KAN-19 --to-state=\"In Review\"`\n\n### 7. `complete_work`\n- **Purpose:** Complete one ticket or a batch (`<= 25`) through any attached clean-room Done gate (with a `45s` / `45,000 ms` proxy-safe synchronous wait), record proof, and release the lease.\n- **Required Parameters:**\n  - `identifier` (string or array of strings, max `25`): Single ticket key/UUID or batch list.\n- **Optional Parameters:**\n  - `summary` (string): Final delivery summary Markdown.\n  - `verification_proof` (object): Structured proof paths (`git_diff_patch`, `unit_test_results`, `build_check`, `screenshots`, specialist reviews).\n  - `to_state` (string): Target terminal state (defaults to `Done`).\n- **Example:** `kanban-cli-agent complete_work --identifier=KAN-19 --summary=\"Tests passing\"`\n\n### 8. `add_comment`\n- **Purpose:** Post a canonical Markdown comment on a ticket.\n- **Required Parameters:**\n  - `identifier` (string): Ticket key or UUID.\n  - `body` (string): Canonical Markdown comment body.\n- **Example:** `kanban-cli-agent add_comment --identifier=KAN-19 --body=\"PR review complete\"`\n\n### 9. `link_objects`\n- **Purpose:** Add or remove a typed Universal Object Graph relationship between two entities.\n- **Required Parameters:**\n  - `source` (string): Source key or UUID.\n  - `target` (string): Target key or UUID.\n  - `link_type` (string): Relationship kind (e.g. `blocks`, `relates_to`, `duplicates`, `parent_of`).\n- **Optional Parameters:**\n  - `action` (string): `add` (default) or `remove`.\n- **Example:** `kanban-cli-agent link_objects --source=KAN-19 --target=KAN-25 --link-type=\"relates_to\"`\n\n---\n\n## Surface 2: `/mcp/docs` (3 Docs and Sticky Tools)\n\nConsolidated into 3 high-leverage tools for docs, nested child pages, and color-coded stickies. CLI mental model: `kanban-cli-docs`.\n\n### 1. `search`\n- **Purpose:** Read by `id` (or `id=\"help\"`), list project docs/stickies, or run hybrid lexical/semantic knowledge search.\n- **Required Parameters:** None.\n- **Optional Parameters:**\n  - `id` (string): Document slug, sticky ID, or UUID (`id=\"help\"` returns surface help).\n  - `query` (string): Search text.\n  - `type` (string): `ALL` (default), `DOC`, `STICKY` (case-insensitive).\n  - `project` (string): Project key filter.\n  - `mode` (string): `hybrid` (default) or `lexical`.\n  - `lod` (string): `summary`, `standard` (default), or `full`.\n  - `include_tree` (boolean): Include nested child pages (default `false`).\n  - `limit` (integer): `1` to `50` (default `20`).\n  - `cursor` (string): Pagination cursor.\n- **Example:** `kanban-cli-docs search --query=\"architecture\" --type=DOC`\n\n### 2. `create`\n- **Purpose:** Create a Doc, nested child Page under `parent`, or Sticky note, with optional inline graph links.\n- **Required Parameters:**\n  - `type` (string): `DOC` or `STICKY` (case-insensitive).\n  - `title` (string): Document title or sticky heading.\n- **Optional Parameters:**\n  - `project` (string): Project key (required for stickies).\n  - `content` (string): Canonical Markdown body (default `\"\"`).\n  - `parent` (string): Parent Doc UUID or slug for nested pages.\n  - `color` (string): Sticky color (`amber` default, `mint`, `sky`, `lavender`, `coral`, `slate`).\n  - `links` (array of objects): Typed object links to attach inline.\n- **Example:** `kanban-cli-docs create --type=DOC --title=\"Architecture Guide\" --content=\"# Overview\"`\n\n### 3. `update`\n- **Purpose:** Update Markdown content, metadata, or run surgical line-level diff-patching with ETag safety, or promote a Sticky to a Doc (`type=\"DOC\"`).\n- **Required Parameters:**\n  - `id` (string): Doc slug, sticky ID, or UUID.\n- **Optional Parameters:**\n  - `type` (string): `DOC` or `STICKY` (case-insensitive; passing `DOC` on a sticky promotes it).\n  - `title` (string): Updated title.\n  - `content` (string): Complete replacement Markdown body.\n  - `parent` (string): New parent Doc UUID/slug.\n  - `color` (string): Updated sticky color.\n  - `original_text` (string): Exact snippet to replace during surgical diff-patching.\n  - `replacement_text` (string): Replacement snippet (paired with `original_text`).\n  - `if_match` (string): SHA-256 ETag version lock.\n  - `links` (array of objects): Object links to update.\n- **Examples:**\n  - Full update: `kanban-cli-docs update --id=\"docs/arch\" --type=DOC --content=\"# Updated\"`\n  - Diff patch: `kanban-cli-docs update --id=\"docs/arch\" --type=DOC --original-text=\"old line\" --replacement-text=\"new line\"`\n\n---\n\n## Surface 3: `/mcp/admin` (12 Governance and Ops Tools)\n\nEvery tool on `/mcp/admin` requires Authenticator Assurance Level 2 (AAL2) credentials, and every tool supports `action=\"help\"` for zero-error JIT reference. CLI mental model: `kanban-cli-admin`.\n\n![MCP Scope Badges Showing Global, Workspace, and Project Isolation](images/59-mcp-scope-badge.png)\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor Admin as Admin (AAL2)\n    participant MCP as /mcp/admin Surface\n    participant DB as PostgreSQL\n\n    Admin->>MCP: 1. destructive_lifecycle(action=\"request_delete\", target_kind=\"project\", target=\"KAN\")\n    MCP->>DB: Compute blast radius preview\n    DB-->>MCP: Affected tickets, docs, and links\n    MCP-->>Admin: Preview + short-lived confirmation_token\n\n    Admin->>MCP: 2. destructive_lifecycle(action=\"execute_delete\", confirmation_token=\"tok_...\", confirm_phrase=\"DELETE PROJECT KAN\", reason=\"...\")\n    MCP->>MCP: Verify AAL2 + token + phrase\n    MCP->>DB: Execute inside audited transaction\n    MCP-->>Admin: Purge complete + audit ledger ID\n```\n\n### 1. `configure_workspace`\n- **Purpose:** Read or update workspace branding, security defaults, retention windows, and `air_gap_mode`.\n- **Required:** `action` (`get`, `update`, `help`).\n- **Optional:** `settings` (object), `lod` (`summary` default, `standard`, `full`).\n\n### 2. `manage_auth_cards`\n- **Purpose:** Manage login provider cards, ordering, live handshakes, and anti-lockout guards.\n- **Required:** `action` (`list`, `get`, `create`, `update`, `enable`, `disable`, `reorder`, `test_handshake`, `delete`, `help`).\n- **Optional:** `card`, `slug`, `provider_kind` (`OIDC`, `OAUTH2`, `LDAP`, `LOCAL_ADMIN`), `display_name`, `button_subtext`, `icon_preset`, `public_config`, `secret`, `allowed_email_domains`, `auto_provision_users`, `after`, `confirm_slug`, `lod`.\n\n### 3. `manage_principals_and_groups`\n- **Purpose:** Provision or deactivate users, groups, and service agents, and bind RBAC roles.\n- **Required:** `action` (`list`, `get`, `provision_user`, `provision_group`, `provision_agent`, `deactivate`, `reactivate`, `add_member`, `remove_member`, `bind_role`, `unbind_role`, `help`).\n- **Optional:** `principal`, `group`, `handle`, `display_name`, `email`, `role`, `scope`, `filter` (`USER`, `GROUP`, `AGENT`, `SERVICE_PRINCIPAL`), `limit` (`1..100`, default `50`).\n\n### 4. `manage_access_policies`\n- **Purpose:** Inspect an object's `access_manifest`, grant or revoke `ALLOW`/`DENY` 8-bit capability entries (`VIEW` [0x01], `COMMENT` [0x02], `EDIT` [0x04], `TRANSITION` [0x08], `LINK` [0x10], `SHARE` [0x20], `ADMIN` [0x40], `DELETE` [0x80], `ALL` [0xFF]), or verify formal security lemmas.\n- **Required:** `action` (`inspect`, `grant`, `revoke`, `lemma_status`, `verify_lemmas`, `inspect_proof_receipts`, `help`).\n- **Optional:** `object`, `principal`, `effect` (`ALLOW`, `DENY`), `capabilities`, `lod`, `lemma_ids`, `drt_samples` (`16..2000`), `complexity_permutations` (`1..16`), `include_rls` (default `true`), `include_smt2` (default `false`), `limit` (`1..50`, default `20`).\n\n### 5. `architect_project`\n- **Purpose:** Read project configuration, compute diff plans, and apply declarative blueprints atomically.\n- **Required:** `action` (`get`, `plan`, `apply`, `help`).\n- **Optional:** `project`, `project_key`, `blueprint` (object), `plan_sha256`, `lod`.\n\n### 6. `manage_cycles_and_modules`\n- **Purpose:** Manage project cycles, sprint rollover, modules, saved views, and read-only project Git bindings.\n- **Required:** `action` (`list_cycles`, `create_cycle`, `update_cycle`, `start_cycle`, `complete_cycle`, `rollover`, `list_modules`, `create_module`, `update_module`, `list_views`, `create_view`, `update_view`, `bind_project_repo`, `list_repo_bindings`, `refresh_repo_binding`, `unbind_project_repo`, `help`).\n- **Optional:** `project`, `cycle`, `target_cycle`, `module`, `view`, `name`, `start_date`, `end_date`, `view_spec`, `lod`, `slug`, `remote_url`, `default_ref` (default `main`), `access_mode` (`bare_git_tools`, `ro_vfs_mount`), `credential`, `binding`, `confirm`.\n\n### 7. `manage_custom_fields_and_scripts`\n- **Purpose:** Manage admin-defined custom fields, Wasm modules, privilege escalation approvals, and field execution.\n- **Required:** `action` (`help`, `list_fields`, `upsert_field`, `delete_field`, `upload_wasm_module`, `request_escalation`, `approve_escalation`, `execute_field`).\n- **Optional:** `project`, `field`, `issue`, `name`, `slug`, `tier` (`wasm`, `nsjail`), `output_format` (`text`, `number`, `badge`, `markdown_snippet`, `url`, `json_table`, `severity_pill`), `output_format_metadata`, `script_source`, `wasm_module_sha256`, `target_scope` (`PROJECT`, `WORKSPACE`, `SERVER`), `credential_mode` (`INVOKING_USER`, `PROJECT_ADMIN_SP`, `SERVER_ADMIN_SP`), `egress_allowlist`, `is_enabled`, `wasm_base64`, `manifest_sha256`, `justification`, `sp_warning_acknowledged`, `force_refresh`, `confirm`, `lod`.\n\n### 8. `manage_workflow_interceptors`\n- **Purpose:** List, attach, update, reorder, toggle, detach, and dry-run workflow transition hooks (`sync_validator`, `sync_mutator`, `agent_interceptor`).\n- **Required:** `action` (`help`, `list`, `attach`, `update`, `reorder`, `enable`, `disable`, `detach`, `dry_run`).\n- **Optional:** `project`, `hook`, `name`, `from_state`, `to_state`, `hook_kind` (`sync_validator`, `sync_mutator`, `agent_interceptor`), `failure_policy` (`fail_closed`, `fail_open_warn`), `wasm_module_sha256`, `agent`, `allowed_mutable_fields`, `ordered_hook_ids`, `issue`, `sample_ticket`, `confirm`, `lod`.\n\n### 9. `manage_ai_and_agent_runners`\n- **Purpose:** Register AI providers, set token caps, define autonomous agents, mint single-use runner enrollment tokens, and revoke runners.\n- **Required:** `action` (`list_providers`, `upsert_provider`, `disable_provider`, `set_budget`, `get_budget_usage`, `upsert_agent_definition`, `list_agent_definitions`, `delete_agent_definition`, `mint_runner_enrollment_token`, `list_remote_runners`, `revoke_remote_runner`, `help`).\n- **Optional:** `id`, `provider_kind` (`openai`, `ollama`, `gemini`, `fixture`), `display_name`, `base_url`, `model_allowlist`, `residency_tier`, `priority`, `settings`, `api_key`, `is_enabled`, `project_id`, `project`, `project_key`, `provider_config_id`, `period_kind` (`daily`, `monthly`), `token_cap` (`0..10000000000`), `slug`, `agent`, `harness_kind` (`in_app_sdk`, `cli_pipe`, `remote_runner`), `model_id`, `cli_binary_allowlist_id` (`agy`, `codex`, `gemini-cli`, `claude-code`), `cli_args`, `remote_runner_pool_slug`, `repo_access_mode` (`none`, `bare_git_tools`, `ro_vfs_mount`), `mcp_allowed_tools`, `system_instructions_md`, `timeout_ms` (`1000..3600000`), `pool_slug`, `ttl_seconds` (`60..900`), `status`, `runner_id`, `confirm`, `lod`.\n\n### 10. `override_ticket_provenance`\n- **Purpose:** Audited admin overrides for `Created by`, Hard WIP limits, and issue unarchivals with a mandatory `reason`.\n- **Required:** `action` (`override_creator`, `override_hard_wip_move`, `unarchive_issue`, `help`).\n- **Optional:** `issue`, `new_creator`, `target_state`, `after_issue`, `before_issue`, `reason`.\n\n### 11. `audit_and_purge_object_links`\n- **Purpose:** Run the Universal Object Graph Auditor, inspect flagged links, and purge defective links with an immutable audit record.\n- **Required:** `action` (`run_audit`, `list_flagged`, `purge_audited`, `help`).\n- **Optional:** `reason_filter` (`DANGLING_SOURCE`, `DANGLING_TARGET`, `SOFT_DELETED_ENDPOINT`, `ARCHIVED_POLICY_VIOLATION`, `TYPE_MATRIX_VIOLATION`, `CROSS_WORKSPACE_LEAK`, `PERMISSION_SEVERED`), `audit_ids`, `reason`, `lod`, `limit` (`1..100`, default `50`), `cursor`.\n\n### 12. `destructive_lifecycle`\n- **Purpose:** Two-stage deletion and restoration gate for `issue`, `project`, `doc`, `page`, `sticky`, `cycle`, `module`, and `view` entities.\n- **Required:** `action` (`request_delete`, `execute_delete`, `restore`, `help`).\n- **Optional:** `target_kind` (`issue`, `project`, `doc`, `page`, `sticky`, `cycle`, `module`, `view`), `target`, `mode` (`trash` default, `permanent_purge`), `confirmation_token`, `confirm_phrase`, `reason`.\n\n---\n\n## Self-Correcting YAML Error Hints\n\nWhenever an agent guesses a wrong field name, omits a required parameter, or sends a stale ETag, `McpProtocolHandler._handle_tools_call` checks `SEMANTIC_ALIASES` (`body` -> `content`/`description_markdown`, `ticket_id` -> `identifier`, `title` -> `summary`, `originalText` -> `original_text`), computes `difflib` fuzzy matches, and returns a self-correcting YAML payload with `did_you_mean`, `valid_options`, `fix_hint`, `closest_match`, and a ready-to-run `cli_example`.\n\nCalls with `action=\"help\"` or `identifier=\"help\"` bypass required-field validation so help is always reachable.\n\n### Example: Semantic Alias (`body` -> `content`)\n\n```yaml\nerror:\n  code: VALIDATION_FAILED\n  message: Unknown parameter 'body' for tool 'update'\n  field: body\n  valid_options: [id, type, title, content, parent, color, original_text, replacement_text, if_match, links]\n  did_you_mean: [content]\n  hint: Unknown parameter 'body'. Did you mean 'content'?\n  fix_hint: Unknown parameter 'body'. Did you mean 'content'?\n  cli_example: kanban-cli-docs update --id=\"docs/arch\" --type=DOC --content=\"new content\"\n```\n\n### Example: Fuzzy Typo (`querry` -> `query`)\n\n```yaml\nerror:\n  code: VALIDATION_FAILED\n  message: Unknown parameter 'querry' for tool 'search'\n  field: querry\n  valid_options: [id, query, type, project, lod, include_tree, limit, cursor]\n  did_you_mean: [query, cursor]\n  hint: Unknown parameter 'querry'. Did you mean 'query'?\n  fix_hint: Unknown parameter 'querry'. Did you mean 'query'?\n  cli_example: kanban-cli-docs search --query=\"architecture\"\n```\n\n### Example: Missing Required Field (`title`)\n\n```yaml\nerror:\n  code: VALIDATION_FAILED\n  message: Missing required parameter 'title' for tool 'create'\n  field: title\n  hint: 'Missing required parameter: ''title''. Provide a value to proceed.'\n  fix_hint: 'Missing required parameter: ''title''. Provide a value to proceed.'\n  cli_example: kanban-cli-docs create --type=DOC --content=\"# Architecture\" --title=\"<title>\"\n```\n\n### Example: Diff Patch Mismatch (`closest_match`)\n\n```yaml\nerror:\n  code: PATCH_TARGET_NOT_FOUND\n  message: Target text not found in document\n  field: original_text\n  closest_match:\n    - line_start: 3\n      line_end: 3\n      similarity: 0.973\n      snippet: 'Section 1: Context'\n  hint: Verify exact whitespace and indentation, or inspect closest_match suggestions.\n  fix_hint: Target text not found in document. Inspect closest_match suggestions for exact whitespace/indentation.\n  cli_example: kanban-cli-docs update --id=\"<id>\" --original-text=\"<snippet from closest_match>\" --replacement-text=\"<new>\"\n```\n\n### Transition Gate Flow & Error Codes\n\nCalling `transition_ticket(KEY, \"Done\")` or `complete_work(identifier | identifiers)` automatically invokes any attached clean-room QA gate, posts its `{passed, comment}` review on the ticket, and returns self-guiding error codes when action is required:\n\n- `LEASE_STALE`: Call `begin_work` again to acquire a fresh lease.\n- `GATE_REJECTED`: Read the posted gate comment, fix the gaps, and retry.\n- `GATE_TIMEOUT`: Retry the same transition call.\n- `CAPABILITY_MISSING`: The active MCP key lacks the required scope or capability bit.\n"
  },
  {
    "slug": "self-hosting-docker-and-backups",
    "title": "Self-Hosting with Docker, HTTPS Reverse Proxy, and Encrypted Backups",
    "category": "guide",
    "track": "Self-Hosting, SSO & Administration",
    "subtrack": "Deployment & Backups",
    "audience": "DevOps & Self-Hosters",
    "order": 17,
    "summary": "Launch \ud83d\udc4dkanban with embedded PostgreSQL 16 in a single `docker run` command, put Caddy or Nginx HTTPS in front in minutes, and schedule AES-256 encrypted backups that bundle your database, uploaded attachments, and root encryption keys together. Whenever your team outgrows a single container, export a hardened 5-network `docker-compose.yml` directly from the web UI without losing data or reconfiguring accounts.",
    "sections": [
      {
        "id": "1-command-docker-launch-and-persistent-storage",
        "title": "1-Command Docker Launch and Persistent Storage",
        "level": 2
      },
      {
        "id": "run-with-docker-run",
        "title": "Run with docker run",
        "level": 3
      },
      {
        "id": "what-lives-in-varlibkanbandata",
        "title": "What Lives in /var/lib/kanban/data",
        "level": 3
      },
      {
        "id": "https-reverse-proxy-setup-caddy-nginx-and-custom-domains",
        "title": "HTTPS Reverse Proxy Setup (Caddy, Nginx, and Custom Domains)",
        "level": 2
      },
      {
        "id": "core-reverse-proxy-environment-variables",
        "title": "Core Reverse Proxy Environment Variables",
        "level": 3
      },
      {
        "id": "option-a-caddy-reverse-proxy-automatic-https",
        "title": "Option A: Caddy Reverse Proxy (Automatic HTTPS)",
        "level": 3
      },
      {
        "id": "option-b-nginx-nginx-proxy-manager",
        "title": "Option B: Nginx / Nginx Proxy Manager",
        "level": 3
      },
      {
        "id": "dual-san-multi-domain-https-hosting-nginx-proxy-manager",
        "title": "Dual-SAN / Multi-Domain HTTPS Hosting (Nginx Proxy Manager)",
        "level": 3
      },
      {
        "id": "visual-backup-promotion-studio-adminstandalone",
        "title": "Visual Backup & Promotion Studio (/admin/standalone)",
        "level": 2
      },
      {
        "id": "studio-controls-backend-setting-reference",
        "title": "Studio Controls & Backend Setting Reference",
        "level": 3
      },
      {
        "id": "scheduled-and-on-demand-encrypted-backups",
        "title": "Scheduled and On-Demand Encrypted Backups",
        "level": 2
      },
      {
        "id": "runbook-1-creating-an-encrypted-backup-snapshot",
        "title": "Runbook 1: Creating an Encrypted Backup Snapshot",
        "level": 3
      },
      {
        "id": "runbook-2-restoring-from-an-encrypted-backup-archive",
        "title": "Runbook 2: Restoring from an Encrypted Backup Archive",
        "level": 3
      },
      {
        "id": "standalone-to-production-promotion-workflow",
        "title": "Standalone to Production Promotion Workflow",
        "level": 2
      },
      {
        "id": "the-5-isolated-production-networks",
        "title": "The 5 Isolated Production Networks",
        "level": 3
      },
      {
        "id": "step-by-step-promotion-procedure",
        "title": "Step-by-Step Promotion Procedure",
        "level": 3
      },
      {
        "id": "responsive-studio-views-tablet-and-mobile",
        "title": "Responsive Studio Views (Tablet and Mobile)",
        "level": 3
      },
      {
        "id": "technical-appendix-kbbak-cryptographic-formats",
        "title": "Technical Appendix: .kbbak Cryptographic Formats",
        "level": 2
      },
      {
        "id": "encrypted-backup-formats-kbkp-streaming-vs-kbbak1-snapshots",
        "title": "Encrypted Backup Formats: KBKP Streaming vs KBBAK1 Snapshots",
        "level": 3
      },
      {
        "id": "server-side-automated-snapshots-kbbak1-format",
        "title": "Server-Side Automated Snapshots (KBBAK1 Format)",
        "level": 3
      }
    ],
    "content": "# Self-Hosting with Docker, HTTPS Reverse Proxy, and Encrypted Backups\n\nLaunch \ud83d\udc4dkanban with embedded PostgreSQL 16 in a single `docker run` command, put Caddy or Nginx HTTPS in front in minutes, and schedule AES-256 encrypted backups that bundle your database, uploaded attachments, and root encryption keys together. Whenever your team outgrows a single container, export a hardened 5-network `docker-compose.yml` directly from the web UI without losing data or reconfiguring accounts.\n\n---\n\n## 1-Command Docker Launch and Persistent Storage\n\nFor evaluation, homelabs, or small teams, \ud83d\udc4dkanban ships as a single self-contained image (`adamoutler/thumbs-up-kanban:latest`) with PostgreSQL 16 embedded inside the container. Every file that matters lives under `/var/lib/kanban/data`.\n\n![Standalone Storage and Capabilities Status Panel](images/04-standalone-status-panel.png)\n\n### Run with `docker run`\n\n```bash\ndocker run -d \\\n  --name thumbs-up-kanban \\\n  --restart unless-stopped \\\n  --stop-timeout 15 \\\n  -p 127.0.0.1:8080:8080 \\\n  -e KB_PUBLIC_ORIGIN=http://localhost:8080 \\\n  -v kanban_data:/var/lib/kanban/data \\\n  --tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m \\\n  --health-cmd=\"/opt/kanban/.venv/bin/python -c \\\"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/healthz', timeout=3)\\\"\" \\\n  --health-interval=30s \\\n  --health-timeout=5s \\\n  --health-retries=3 \\\n  --health-start-period=45s \\\n  adamoutler/thumbs-up-kanban:latest\n```\n\nOr launch with the official standalone Compose file (`deploy/standalone/compose.yaml`):\n\n```bash\ndocker compose -f deploy/standalone/compose.yaml up -d --wait\n```\n\n> [!IMPORTANT]\n> If you cloned the repository root, always pass `-f deploy/standalone/compose.yaml` for single-container startup. The root `docker-compose.yml` runs the 9-service, 5-network production stack and expects pre-generated files in `deploy/secrets/`.\n\n### What Lives in `/var/lib/kanban/data`\n\nBinding `-v kanban_data:/var/lib/kanban/data` (`KB_DATA_DIR`) persists all stateful data across container upgrades:\n\n| Subdirectory | Contract ID | What It Stores |\n| :--- | :--- | :--- |\n| `/var/lib/kanban/data/attachments` | `STOR-02` | Uploaded ticket files, custom project icons, and user avatars (`KANBAN_ATTACHMENT_DIR`) |\n| `/var/lib/kanban/data/git-mirrors` | `STOR-03` | Read-only bare Git mirrors inspected by AI QA gates (`KANBAN_REPO_MIRROR_DIR`) |\n| `/var/lib/kanban/data/backups` | `STOR-04` | Scheduled and manual encrypted `.kbbak` snapshots (`KB_BACKUP_DIR`) |\n| `/var/lib/kanban/data/imports` | `STOR-05` | Staged Jira, Linear, GitHub, and Plane import archives (`KANBAN_IMPORTS_DIR`) |\n| `/var/lib/kanban/data/secrets/keyring.json` | `STOR-06` | Root encryption keys (`MASTER_KEK`, `KB_AUTH_PEPPER`, `SESSION_HMAC_KEY`) |\n\n![Standalone Status and Backups Studio in Desktop Light Mode](images/slice4-standalone-1440x900-light.png)\n\n---\n\n## HTTPS Reverse Proxy Setup (Caddy, Nginx, and Custom Domains)\n\nTo expose \ud83d\udc4dkanban on a real domain with automatic TLS, place a reverse proxy in front of port `8080`, set `KB_PUBLIC_ORIGIN` to your exact HTTPS URL, and set `KB_TRUSTED_PROXIES` to the CIDR of your reverse proxy so `X-Forwarded-Proto` and `X-Forwarded-Host` are trusted safely.\n\n### Core Reverse Proxy Environment Variables\n\n| Variable | Example Value | Purpose |\n| :--- | :--- | :--- |\n| `KB_PUBLIC_ORIGIN` | `https://kanban.example.com` | Canonical HTTPS URL used for OIDC callbacks, CSP headers, WebSocket origins, and WebAuthn passkeys |\n| `KB_TRUSTED_PROXIES` | `172.28.0.10/32,127.0.0.1/32` | Comma-separated proxy CIDRs allowed to forward `X-Forwarded-*` headers (empty `\"\"` by default) |\n| `KB_EXTRA_PUBLIC_ORIGINS` | `https://board.example.com` | Optional comma-separated list of additional authorized HTTPS origins |\n| `KB_WEBAUTHN_RP_ID` | *(Leave unset in single-domain setups)* | Auto-derives from `KB_PUBLIC_ORIGIN`. Set only when intentionally pinning a parent domain |\n\n> [!TIP]\n> Leave `KB_WEBAUTHN_RP_ID` unset unless you explicitly need a parent domain suffix. Auto-deriving `rp_id` from `KB_PUBLIC_ORIGIN` prevents startup validation errors and passkey domain mismatches.\n\n### Option A: Caddy Reverse Proxy (Automatic HTTPS)\n\nThe repository ships a hardened production `Caddyfile` (`deploy/caddy/Caddyfile`) supporting HTTP/1.1, HTTP/2, HTTP/3, WebSockets (`/ws`), Server-Sent Events (`/sse`), MCP (`/mcp/*`), and optional port `:8444` mutual TLS for remote build runners. For a simple single-container proxy, use:\n\n```caddyfile\nkanban.example.com {\n    reverse_proxy 127.0.0.1:8080 {\n        flush_interval -1\n    }\n}\n```\n\nCaddy passes `Upgrade` and `Connection` headers automatically for `/ws` and streams `/sse` cleanly when `flush_interval -1` is set.\n\n### Option B: Nginx / Nginx Proxy Manager\n\nIn plain Nginx, enable HTTP/1.1 WebSocket upgrades for `/ws`, `/sse`, and `/api/v1/agent-runners/ws` and disable response buffering for streaming endpoints:\n\n```nginx\nserver {\n    listen 443 ssl http2;\n    server_name kanban.example.com;\n\n    location / {\n        proxy_pass http://127.0.0.1:8080;\n        proxy_http_version 1.1;\n        proxy_set_header Host $host;\n        proxy_set_header X-Real-IP $remote_addr;\n        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n        proxy_set_header X-Forwarded-Proto $scheme;\n        proxy_set_header X-Forwarded-Host $host;\n    }\n\n    location ~ ^/(ws|sse|api/v1/agent-runners/ws) {\n        proxy_pass http://127.0.0.1:8080;\n        proxy_http_version 1.1;\n        proxy_set_header Upgrade $http_upgrade;\n        proxy_set_header Connection \"upgrade\";\n        proxy_set_header Host $host;\n        proxy_set_header X-Forwarded-Proto $scheme;\n        proxy_set_header X-Forwarded-Host $host;\n        proxy_buffering off;\n        proxy_read_timeout 3600s;\n    }\n}\n```\n\n### Dual-SAN / Multi-Domain HTTPS Hosting (Nginx Proxy Manager)\n\nUse this procedure when serving one \ud83d\udc4dkanban instance simultaneously under multiple HTTPS domains (for example, `https://kanban.example.com` and `https://board.example.com`) behind a multi-SAN Let's Encrypt certificate.\n\n#### 1. DNS Prerequisites\n\nPoint every SAN domain (including any punycode IDN alias such as `xn--kanban-2e54e.example.com`) to your reverse proxy IP so Let's Encrypt HTTP-01 challenges succeed:\n\n```bash\ndig +short kanban.example.com\ndig +short board.example.com\n```\n\n#### 2. Configure the Multi-SAN Proxy Host in Nginx Proxy Manager\n\n1. Open **Hosts -> Proxy Hosts** and edit your proxy host.\n2. On the **Details** tab:\n   - Add every authorized hostname under **Domain Names** (for example, `kanban.example.com`, `xn--kanban-2e54e.example.com`, `board.example.com`).\n   - Set **Scheme** to `http`, **Forward Hostname / IP** to your container host (e.g., `127.0.0.1` or `<CONTAINER_HOST_IP>`), and **Forward Port** to `8080` (or your mapped host port).\n   - Enable **Block Common Exploits** and **Websockets Support**. Leave **Cache Assets** disabled.\n3. On the **SSL** tab:\n   - Select **Request a new SSL Certificate** (Let's Encrypt HTTP-01) to issue one multi-SAN certificate.\n   - Enable **Force SSL** and **HTTP/2 Support**, accept the Terms of Service, and click **Save**.\n4. Inspect the live certificate SAN list:\n   ```bash\n   echo | openssl s_client -servername board.example.com -connect board.example.com:443 2>/dev/null \\\n     | openssl x509 -noout -text | grep -A1 \"Subject Alternative Name\"\n   ```\n\n#### 3. Authorize the Secondary Origin in \ud83d\udc4dkanban\n\nRegister secondary HTTPS domains in `KB_EXTRA_PUBLIC_ORIGINS` alongside `KB_PUBLIC_ORIGIN` and `KB_TRUSTED_PROXIES`:\n\n```yaml\nservices:\n  thumbs-up-kanban:\n    image: adamoutler/thumbs-up-kanban:latest\n    environment:\n      KB_BLOCK_CLEARTEXT_HTTP: \"false\"\n      KB_PUBLIC_ORIGIN: \"https://kanban.example.com\"\n      KB_EXTRA_PUBLIC_ORIGINS: \"https://board.example.com\"\n      KB_WEBAUTHN_RP_ID: \"kanban.example.com\"\n      KB_TRUSTED_PROXIES: \"172.16.0.0/12,127.0.0.1/32,::1/128\"\n```\n\nSetting `KB_EXTRA_PUBLIC_ORIGINS` updates security boundaries safely without loosening origin checks:\n- **CSP `connect-src`:** Emits explicit `wss://` entries for both primary and extra origins.\n- **WebSocket `Origin` Validation (`/ws`, `/api/v1/ws`):** Accepts exact `(scheme, host, port)` matches for configured origins and rejects others with `WS_CLOSE_ORIGIN_MISMATCH`.\n- **OIDC Callbacks & OAuth/MCP Metadata:** Resolves rightmost `X-Forwarded-Proto` + `X-Forwarded-Host` (strictly from `KB_TRUSTED_PROXIES`) against the configured origin allowlist, failing closed to `KB_PUBLIC_ORIGIN` on spoofed headers.\n- **CSRF Same-Origin Verification:** Accepts `Origin` and `Referer` headers matching any configured origin.\n\n#### 4. Important Multi-Domain Security Invariants\n\n- **Host-Locked `__Host-` Cookies:** `__Host-kb_session`, `__Host-kb_csrf`, and `__Host-kb_oidc` omit `Domain=` by design, isolating login cookies per domain.\n- **WebAuthn Passkeys (`URI-04` Contract):** Keep `KB_WEBAUTHN_RP_ID` pinned to your primary domain (`kanban.example.com`). Changing `rp_id` invalidates enrolled passkeys, and W3C WebAuthn forbids sharing a single `rp_id` across unrelated registrable domains.\n- **External OIDC Providers:** Register the callback URL for every authorized domain (`https://<domain>/api/v1/auth/oidc/<slug>/callback`) in your Identity Provider.\n\n#### 5. Verify Both Domains\n\n```bash\ncurl -sf https://kanban.example.com/api/v1/healthz\ncurl -sf https://board.example.com/api/v1/healthz\ncurl -sI https://board.example.com/ | grep -i content-security-policy\n```\n\n---\n\n## Visual Backup & Promotion Studio (`/admin/standalone`)\n\nOpen **Administration -> System & Backups** (or `/admin/standalone`) to inspect storage mounts, trigger encrypted backups, schedule automatic snapshots, verify and restore archives, or download a multi-container Compose bundle.\n\nThe screen is organized into three tabs:\n1. **Storage & Capabilities Health:** Shows runtime mode, mounted volume health, database size, and sandbox readiness.\n2. **Backup, Auto-Backup & Restore:** Creates manual `.kbbak` downloads, runs scheduled server snapshots, and manages 2-stage verified restores.\n3. **Docker Compose Export:** Generates a hardened 5-network `docker-compose.yml` and `.env.example` template.\n\n![Standalone Status Studio in Desktop Dark Mode](images/slice4-standalone-1440x900-dark.png)\n\n### Studio Controls & Backend Setting Reference\n\n| Control / Setting | Allowed Values | Default | Behavior |\n| :--- | :--- | :--- | :--- |\n| `passphrase` | Minimum 16 characters | User-supplied | Encrypts `.kbbak` backups and unlocks restores; never stored in Postgres or logs |\n| `enabled`, `interval_hours` | `1` to `168` hours | `24` hours | Sets the recurring schedule for automated server snapshots |\n| `retention_count` | `1` to `90` snapshots | `7` snapshots | Automatically deletes oldest snapshots while keeping the newest N files |\n| `confirm_overwrite` | Exact uppercase `\"RESTORE\"` | None | Blocks destructive restores with HTTP 422 unless `\"RESTORE\"` is typed verbatim |\n\n---\n\n## Scheduled and On-Demand Encrypted Backups\n\n\ud83d\udc4dkanban backups bundle everything needed to rebuild an identical working server: PostgreSQL tables and sequences, uploaded files in `attachments/`, and your instance's `MASTER_KEK` and `KB_AUTH_PEPPER` root keys. Carrying over those root keys ensures existing OIDC/LDAP client secrets and Local Admin Argon2id password hashes keep working immediately after a restore.\n\n![Standalone Backups and Snapshot History](images/slice4-standalone-backups-snapshot-history.png)\n\n### Runbook 1: Creating an Encrypted Backup Snapshot\n\n1. Open `/admin/standalone` and select **Backup, Auto-Backup & Restore**.\n2. Under **Manual Encrypted Backup (.kbbak)**, enter a passphrase of at least 16 characters.\n3. Click **Download Encrypted Backup (.kbbak)** to stream an encrypted backup directly to your browser (`POST /api/v1/admin/standalone/backup`).\n4. To save snapshots on server disk (`/var/lib/kanban/data/backups`), enable **Automated Scheduled Backups**, choose an interval (`1` to `168` hours) and retention count (`1` to `90`), click **Save Schedule**, or click **Run Backup Now**.\n\n---\n\n### Runbook 2: Restoring from an Encrypted Backup Archive\n\nRestoring a snapshot replaces all current database state with the contents of the backup archive. A mandatory two-stage verification gate checks the AES-256-GCM cryptographic tag before touching any tables.\n\n![Backup, Auto-Backup, and 2-Stage Restore Screen](images/57-standalone-backup-restore-modal.png)\n\n1. In `/admin/standalone`, scroll to **Restore Database (2-Stage Verification)**.\n2. Choose an existing snapshot from the server list or upload a local `.kbbak` file.\n3. Enter the exact passphrase used when creating the backup.\n4. Click **Step 1: Verify Backup Archive**. The backend runs `POST /api/v1/admin/standalone/backup/verify` to validate the AES-256-GCM authentication tag and internal checksums without altering the live database. If even one byte was corrupted or the passphrase is wrong, verification fails closed with HTTP 422.\n5. Type the exact uppercase confirmation phrase `RESTORE`.\n6. Click **Step 2: Restore Database** (`POST /api/v1/admin/standalone/restore`). The backend drains connections, restores tables and sequences, carries over `MASTER_KEK` and `KB_AUTH_PEPPER`, re-verifies Row-Level Security (`FORCE RLS`), and brings the app back online.\n\n```mermaid\nsequenceDiagram\n    participant Admin as Administrator UI\n    participant API as FastAPI Backend (/api/v1/admin/standalone)\n    participant Ops as Ops Daemon (.kb_ops.sock)\n    participant DB as PostgreSQL 16 (kanban)\n\n    Admin->>API: POST /restore (archive, passphrase, confirm_overwrite=\"RESTORE\")\n    API->>API: Validate confirm_overwrite == \"RESTORE\" (422 if mismatched)\n    API->>API: Derive key and verify AES-256-GCM auth tag (422 if tampered)\n    API->>Ops: IPC restore_backup command\n    Ops->>DB: Terminate connections and recreate database objects\n    Ops->>DB: Restore database.pgdump, attachments, and root keys\n    Ops->>DB: Execute audit-rls (verify FORCE RLS on all tables)\n    Ops-->>API: Restore completed\n    API-->>Admin: HTTP 200 OK (Restore Successful)\n```\n\n---\n\n## Standalone to Production Promotion Workflow\n\nWhen your team needs multi-container scaling, Linux namespace (`nsjail`) script sandboxes, or dedicated Caddy TLS ingress, promote your standalone container to the 5-network Docker Compose stack in five steps:\n\n```mermaid\nflowchart TD\n    S1[\"Step 1: Drain Traffic - Stop standalone writes and flush PostgreSQL WAL\"]\n    S2[\"Step 2: Export Bundle - Download docker-compose.yml and .env.example from /admin/standalone\"]\n    S3[\"Step 3: Copy Persistent Data - Migrate /var/lib/kanban/data volumes to production host\"]\n    S4[\"Step 4: Start 5-Network Stack - Run docker compose up -d with Caddy and isolated networks\"]\n    S5[\"Step 5: Verify Health - Confirm /api/v1/healthz and kanban-ctl db check-migrations pass\"]\n\n    S1 --> S2\n    S2 --> S3\n    S3 --> S4\n    S4 --> S5\n```\n\n![Docker Compose Export and Promotion Modal](images/27-standalone-compose-export.png)\n\n### The 5 Isolated Production Networks\n\nThe exported `docker-compose.yml` separates services across five Docker networks so compromised components cannot reach your database or the public internet:\n\n1. **`edge_net`:** Connects the Caddy TLS reverse proxy to external clients. Neither PostgreSQL nor Valkey attaches to `edge_net`.\n2. **`app_net`:** Internal network connecting Caddy, `kanban-api`, `mcp-server`, and `agent-runtime`.\n3. **`data_net`:** Internal database network connecting `kanban-api`, `kanban-migrate`, and `outbox-relay` strictly to PostgreSQL 16 and Valkey. Edge and sandbox containers have zero route to `data_net`.\n4. **`sandbox_net`:** Internal network isolating `script-sandbox` with zero database or internet access.\n5. **`egress_llm_net`:** Outbound-only bridge network allowing `agent-runtime` to reach configured LLM providers (OpenAI, Gemini, or LAN Ollama) while blocking lateral access to `data_net`.\n\n### Step-by-Step Promotion Procedure\n\n1. Open `/admin/standalone`, switch to **Docker Compose Export**, and click **Download docker-compose.yml** and **Copy .env.example** (or run `kanban-ctl promote export-compose --out-dir /opt/kanban-prod --domain kanban.example.com`).\n2. Prepare your production directory:\n   ```bash\n   mkdir -p /opt/kanban-prod && cd /opt/kanban-prod\n   ```\n3. Copy your persistent data (`kanban_data` under `/var/lib/kanban/data`, including `attachments/`, `git-mirrors/`, `backups/`, `imports/`, and `secrets/keyring.json` holding `MASTER_KEK` and `KB_AUTH_PEPPER`):\n   ```bash\n   docker run --rm -v kanban_data:/from:ro -v kanban_prod_pgdata:/to alpine cp -a /from/. /to/\n   ```\n4. Populate your domain, secrets (`deploy/secrets/`), and `KB_TRUSTED_PROXIES` in `.env`, then launch the stack:\n   ```bash\n   docker compose up -d\n   ```\n5. Verify liveness, migration parity, and authenticated system status:\n   ```bash\n   docker compose ps\n   curl -sf http://localhost:8080/api/v1/healthz\n   docker compose exec kanban-api kanban-ctl db check-migrations\n   ```\n\n### Responsive Studio Views (Tablet and Mobile)\n\n![Standalone Status Studio Tablet Landscape](images/slice4-standalone-1024x768-tablet-landscape.png)\n![Standalone Status Studio Tablet Portrait](images/slice4-standalone-768x1024-tablet-portrait.png)\n![Standalone Status Studio Mobile Portrait](images/slice4-standalone-390x844-mobile-portrait.png)\n\n---\n\n## Technical Appendix: `.kbbak` Cryptographic Formats\n\n### Encrypted Backup Formats: KBKP Streaming vs KBBAK1 Snapshots\n\n\ud83d\udc4dkanban uses two authenticated AES-256-GCM archive formats depending on whether the backup streams straight to your browser or writes scheduled snapshots on server disk:\n\n```mermaid\nflowchart LR\n    subgraph DirectStream[\"Browser Download (KBKP Streaming)\"]\n        K1[\"POST /api/v1/admin/standalone/backup (AES-256-GCM Stream)\"] --> K2[\"Browser Download kanban-backup.kbbak (34-byte KBKP header)\"]\n    end\n\n    subgraph ServerSnapshot[\"Scheduled Server Snapshot (KBBAK1 Archive)\"]\n        B1[\"POST /api/v1/admin/standalone/backups/run-now (.kb_ops.sock)\"] --> B2[\"Saved to /var/lib/kanban/data/backups (KBBAK1 tar bundle)\"]\n    end\n```\n\n#### 1. Streaming Direct Download (`KBKP` Format)\n\n- **Endpoint:** `POST /api/v1/admin/standalone/backup`\n- **Mechanism:** Streams an AES-256-GCM encrypted `pg_dump --format=custom` payload straight to the browser without buffering the full archive on server disk.\n- **Envelope Header:** 34-byte binary header: `KBKP` (4-byte magic) + `version` (`1`, 1 byte) + `kdf_mode` (`1` for PBKDF2-HMAC-SHA256 600,000 iterations, `2` for HKDF-SHA256, 1 byte) + `salt` (16 bytes) + `nonce` (12 bytes), followed by AES-256-GCM ciphertext and a 16-byte authentication tag.\n\n### Server-Side Automated Snapshots (`KBBAK1` Format)\n\n- **Endpoint:** `POST /api/v1/admin/standalone/backups/run-now`\n- **Privilege-Separated Ops Daemon:** Automated snapshots and restores run through a root-privileged local daemon listening on UNIX domain socket `/run/postgresql/.kb_ops.sock` (mode `0660`, group `65532`). The unprivileged `kanban_app` web process can only send fixed-operation JSON commands (`\"pg_dump_raw\"`, `\"restore_backup\"`, `\"scheduled_backup\"`), never arbitrary shell commands.\n- **Storage Path:** Written to `/var/lib/kanban/data/backups` (`STOR-04`, `backups_data`) with ISO-8601 filenames such as `kanban-backup-20261125T144207Z.kbbak`.\n- **Archive Layout:** Prefixed with 37-byte header `KBBAK1\\x00\\x01` using Argon2id (`KDF_MODE_ARGON2ID`: 64 MiB memory, time cost 3, parallelism 4) or `KDF_MODE_RAW`, encrypting 4 MiB AES-256-GCM chunks of a tar archive containing `manifest.json`, `database.pgdump`, `attachments/`, and `secrets_carryover.json` (`MASTER_KEK` and `KB_AUTH_PEPPER`).\n"
  },
  {
    "slug": "sso-ldap-passkeys-and-2fa",
    "title": "Single Sign-On (SSO), Active Directory / LDAP, Passkeys, and 2FA",
    "category": "guide",
    "track": "Self-Hosting, SSO & Administration",
    "subtrack": "SSO, LDAP & MFA",
    "audience": "Security & Identity Administrators",
    "order": 18,
    "summary": "Zero SSO tax: Google Workspace, Okta, Microsoft Entra ID, Keycloak, Active Directory / LDAPS group sync, hardware Passkeys (YubiKey, Touch ID, Windows Hello), and TOTP 2FA are all included free under Apache-2.0. Configure, reorder, and test every login provider from one screen, backed by automatic admin lockout protection and 15-minute step-up verification that preserves unsaved form edits.",
    "sections": [
      {
        "id": "supported-login-and-2fa-methods",
        "title": "Supported Login and 2FA Methods",
        "level": 2
      },
      {
        "id": "first-boot-setup-wizard",
        "title": "First-Boot Setup Wizard",
        "level": 2
      },
      {
        "id": "bootstrap-security-invariants",
        "title": "Bootstrap Security Invariants",
        "level": 3
      },
      {
        "id": "multi-card-login-experience",
        "title": "Multi-Card Login Experience",
        "level": 2
      },
      {
        "id": "key-features-of-multi-card-login",
        "title": "Key Features of Multi-Card Login",
        "level": 3
      },
      {
        "id": "admin-authentication-studio",
        "title": "Admin Authentication Studio",
        "level": 2
      },
      {
        "id": "studio-controls-and-capabilities",
        "title": "Studio Controls and Capabilities",
        "level": 3
      },
      {
        "id": "envelope-encryption-master-kek",
        "title": "Envelope Encryption (MASTER_KEK)",
        "level": 3
      },
      {
        "id": "openid-connect-and-google-oauth-sso",
        "title": "OpenID Connect and Google OAuth SSO",
        "level": 2
      },
      {
        "id": "step-by-step-guide-configuring-google-and-keycloak-oidc",
        "title": "Step-by-Step Guide: Configuring Google and Keycloak OIDC",
        "level": 3
      },
      {
        "id": "active-directory-and-ldaps-integration",
        "title": "Active Directory and LDAPS Integration",
        "level": 2
      },
      {
        "id": "step-by-step-guide-connecting-active-directory",
        "title": "Step-by-Step Guide: Connecting Active Directory",
        "level": 3
      },
      {
        "id": "webauthn-passkeys-and-totp-enrollment",
        "title": "WebAuthn Passkeys and TOTP Enrollment",
        "level": 2
      },
      {
        "id": "step-by-step-guide-enrolling-passkeys-and-totp",
        "title": "Step-by-Step Guide: Enrolling Passkeys and TOTP",
        "level": 3
      },
      {
        "id": "mfa-enrollment",
        "title": "MFA Enrollment",
        "level": 2
      },
      {
        "id": "lockout-prevention",
        "title": "Lockout Prevention",
        "level": 2
      },
      {
        "id": "aal2-step-up",
        "title": "AAL2 Step-Up",
        "level": 2
      },
      {
        "id": "websudo-replay-architecture",
        "title": "WebSudo Replay Architecture",
        "level": 3
      },
      {
        "id": "password-security",
        "title": "Password Security",
        "level": 2
      },
      {
        "id": "webauthn-multi-origin-rp-id",
        "title": "WebAuthn Multi-Origin rp_id",
        "level": 2
      },
      {
        "id": "responsive-auth-studio-views",
        "title": "Responsive Auth Studio Views",
        "level": 3
      }
    ],
    "content": "# Single Sign-On (SSO), Active Directory / LDAP, Passkeys, and 2FA\n\nZero SSO tax: Google Workspace, Okta, Microsoft Entra ID, Keycloak, Active Directory / LDAPS group sync, hardware Passkeys (YubiKey, Touch ID, Windows Hello), and TOTP 2FA are all included free under Apache-2.0. Configure, reorder, and test every login provider from one screen, backed by automatic admin lockout protection and 15-minute step-up verification that preserves unsaved form edits.\n\n---\n\n## Supported Login and 2FA Methods\n\nRather than locking your team into a single identity vendor, \ud83d\udc4dkanban lets administrators combine multiple login providers on one clean `/login` screen:\n\n- **OAuth 2.0 / OpenID Connect (OIDC):** Enterprise SSO for Google Workspace, Okta, Microsoft Entra ID, Keycloak, Authentik, GitHub, and GitLab.\n- **Active Directory / OpenLDAP (`LDAPS` / `StartTLS`):** Encrypted directory authentication with custom CA certificates, SPKI public-key pinning, and nested group role sync.\n- **WebAuthn / Passkeys:** Phishing-resistant hardware keys (YubiKey, Titan) and platform biometrics (Touch ID, Face ID, Windows Hello) with Relying Party display name `\ud83d\udc4dkanban`.\n- **Authenticator App (`TOTP`):** Standard 6-digit RFC 6238 two-factor codes plus 10 single-use backup recovery codes.\n- **Local Admin (Break-Glass):** Argon2id-hashed local administrator accounts for initial setup and emergency recovery if external IdPs go offline.\n\n![Multi-Card Login Screen with Passkey, Google Workspace, Active Directory, and Local Admin](images/02-multi-card-login.png)\n\n```mermaid\nflowchart TD\n    Login[\"/login Surface (Ordered Provider Cards)\"] --> Cards[\"Cards Sorted by sort_rank\"]\n    Cards --> C1[\"Local Admin (Argon2id)\"]\n    Cards --> C2[\"OAuth2 / OIDC (Enterprise SSO)\"]\n    Cards --> C3[\"LDAPS / StartTLS (Active Directory)\"]\n    Cards --> C4[\"WebAuthn Passkeys (FIDO2 / Biometrics)\"]\n\n    C1 --> Verify[\"Verify Credentials\"]\n    C2 --> Verify\n    C3 --> Verify\n    C4 --> Verify\n\n    Verify --> MFA{\"MFA Required?\"}\n    MFA -->|Yes| TOTP[\"TOTP / Passkey / Recovery Code\"]\n    MFA -->|No| Session[\"AAL1 Session Issued\"]\n    TOTP --> AAL2[\"AAL2 Admin-Capable Session\"]\n```\n\nFrom **Administration -> Auth Cards** (`/admin/auth`), administrators manage authentication cards on the **Auth Provider Cards** tab and inspect or provision Users, Groups, and Agent principals on the **Users & Permissions** tab.\n\n![Authentication Studio Managing OIDC, LDAPS, and Local Admin Cards](images/03-admin-auth-studio.png)\n\n![Users and Permissions Principal Management Tabs for Users, Groups, and Agents](images/68-admin-browser-qa.png)\n\n---\n\n## First-Boot Setup Wizard\n\nOn a fresh install, \ud83d\udc4dkanban boots into a locked provisioning state until you claim the initial Server Administrator account.\n\n![First-Boot Setup Wizard](images/01-first-boot-setup.png)\n\n### Bootstrap Security Invariants\n\n1. **Single-Use Setup Token (`kb_setup_*`):** On first boot, the container writes a one-time setup token strictly to `/run/kanban/setup_token` (redacted from container logs as `[REDACTED:SETUP_TOKEN]`). Retrieve it with `docker exec thumbs-up-kanban cat /run/kanban/setup_token` and open `/setup?token=<TOKEN>`.\n2. **Pre-Session CSRF Protection:** Setup requests verify a double-submit CSRF cookie (`__Host-kb_csrf` over HTTPS, `kb_csrf` on local HTTP) so other processes on the network cannot hijack onboarding.\n3. **Atomic Initial Setup:** Submitting the wizard creates the initial `SERVER_ADMIN` account, provisions your first workspace and project, and permanently invalidates the setup token.\n\n---\n\n## Multi-Card Login Experience\n\nThe `/login` screen presents enabled providers as discrete cards in the exact order set by the administrator.\n\n![Multi-Card Login Experience in Desktop Light Mode](images/slice1-desktop-1440x900-light.png)\n\n### Key Features of Multi-Card Login\n\n- **Custom Card Order (`sort_rank`):** Drag cards in `/admin/auth` to place your primary SSO provider at the top while keeping fallback local admin login tucked cleanly below.\n- **No Silent Email Auto-Merge:** Many SaaS tools automatically merge external logins whenever email addresses match, opening an account-takeover path if an external provider skips verification. \ud83d\udc4dkanban never auto-merges accounts by email alone; linking an external provider to an existing account requires explicit user authorization with verified credentials.\n- **Passkey-First Sign-In:** Users with an enrolled Passkey can click **Sign in with Passkey** to log in with one touch, without typing a username or password.\n\n---\n\n## Admin Authentication Studio\n\nServer Administrators configure login providers, reorder cards, and run live connection checks at `/admin/auth`. Every action in this studio requires an active 15-minute 2FA admin session (AAL2).\n\n![Admin Authentication Studio in Desktop Dark Mode](images/slice1-desktop-1440x900-dark.png)\n\n### Studio Controls and Capabilities\n\n- **Instant Enable / Disable:** Turn any login card on or off without losing its saved settings.\n- **Drag-and-Drop Card Order:** Reorder cards on `/login` in real time.\n- **Write-Only Secrets:** OIDC client secrets and LDAP bind passwords are write-only; once saved, neither browsers nor admin APIs can read them back in plaintext.\n- **Live Handshake Tests (`Test Handshake`):**\n  - **Unsaved Drawer Settings:** `POST /api/v1/admin/auth-cards/test-handshake` tests TLS negotiation, OIDC discovery, or LDAP bind credentials before saving.\n  - **Saved Cards:** `POST /api/v1/admin/auth-cards/{card_ref}/test-handshake` probes an existing card against your live directory or IdP without touching active sessions.\n\n### Envelope Encryption (`MASTER_KEK`)\n\nEvery provider secret stored in PostgreSQL is protected with envelope encryption:\n- Each secret is encrypted with a unique AES-256-GCM data encryption key (DEK).\n- The DEK is encrypted under the platform's root Master Key Encryption Key (`MASTER_KEK`), stored in `/var/lib/kanban/data/secrets/keyring.json` or injected via Docker secret.\n\n---\n\n## OpenID Connect and Google OAuth SSO\n\nConnect Google Workspace, Okta, Microsoft Entra ID, Keycloak, Authentik, or any OpenID Connect provider with built-in verified-claim enforcement.\n\n![Connected OIDC Account Linked to User Profile](images/slice1-oidc-verified-claim-linked.png)\n\n### Step-by-Step Guide: Configuring Google and Keycloak OIDC\n\n1. **Register Your OAuth Client:** In Google Cloud Console, Okta, Entra ID, or Keycloak, create a Web Application client and add the callback URL `https://<your-domain>/api/v1/auth/oidc/<slug>/callback` (for example, `https://kanban.corp.example.com/api/v1/auth/oidc/google/callback`).\n2. **Add an OIDC Card:** Open `/admin/auth`, click **+ Add auth card**, and choose **OpenID Connect (OIDC)** or **Google Workspace**.\n3. **Enter Provider Details:**\n   - **Card Slug:** Lowercase ASCII identifier used in the callback path (e.g., `google` or `okta-corp`).\n   - **Display Name:** Label shown on the login button (e.g., `Sign in with Google Workspace`).\n   - **Issuer URL:** Discovery base URL (e.g., `https://accounts.google.com` or `https://keycloak.corp.example.com/realms/main`).\n4. **Add Credentials (or Import Google JSON):** Enter **Client ID** and **Client Secret**, or click **Import Google OAuth JSON** to upload the JSON file downloaded from Google Cloud Console.\n5. **Enforce Domain Allowlists & Verified Emails:** Set **Scopes** (comma-separated in the drawer, e.g., `openid, email, profile`). \ud83d\udc4dkanban strictly checks `email_verified: true` (rejecting unverified claims with HTTP 403 `EMAIL_NOT_VERIFIED`) and enforces any **Allowed Email Domains** you list.\n6. **Test and Save:** Click **Test Handshake** to verify OIDC discovery and JWKS reachability, then save and toggle the card on.\n\n---\n\n## Active Directory and LDAPS Integration\n\nConnect directly to Microsoft Active Directory or OpenLDAP over encrypted `ldaps://` (port 636) or `ldap://` with `StartTLS` (port 389). Unencrypted plaintext LDAP is blocked automatically.\n\n![Active Directory LDAPS Draft Handshake Test Succeeding in Auth Studio](images/slice1-ldap-test-draft-success.png)\n\n### Step-by-Step Guide: Connecting Active Directory\n\n1. **Open the Auth Card Drawer:** Navigate to `/admin/auth`, click **+ Add auth card**, and select **LDAP / Active Directory**.\n2. **Set the Directory Server URL:** Enter `ldaps://ad.corp.local:636` (or `ldap://ad.corp.local:389` with **StartTLS** enabled). Under **Optional & Advanced Settings**, upload your internal root **CA Certificate** (`ca_cert_pem`) if using private enterprise PKI. To pin exact public keys (`spki_sha256_pins`, up to 4 SHA-256 hex digests), configure pins via the admin REST API.\n3. **Enter Service Account Credentials:** Provide a read-only **Bind DN** (`service_bind_dn`, e.g., `CN=KanbanService,OU=ServiceAccounts,DC=corp,DC=example,DC=com`) and **Bind DN Password** (stored write-only via AES-256-GCM envelope encryption).\n4. **Configure User Lookup:** Enter **Base DN** (`base_dn`, e.g., `OU=Users,DC=corp,DC=example,DC=com`) and **User Search Filter** (default `(&(objectClass=person)(uid={username}))`; Active Directory preset `(&(objectCategory=person)(sAMAccountName={username}))`), plus attribute mappings (`subject_attribute`: `objectGUID` for AD or `entryUUID` for OpenLDAP; `email_attribute`: `mail`; `display_name_attribute`: `displayName` or `cn`).\n5. **Map AD Security Groups:** Set **Access Mode** (`any_user` or `group_restricted`), confirm **Member Of Attribute** (`memberOf`), and map group DNs in `group_dn_map` to \ud83d\udc4dkanban roles (`SERVER_ADMIN`, `WORKSPACE_ADMIN`, `PROJECT_ADMIN`, `WORKSPACE_MEMBER`). In `group_restricted` mode, populate **User Groups** and **Admin Groups** allowlists.\n6. **Verify Before Saving:** Click **Test Handshake** (`POST /api/v1/admin/auth-cards/test-handshake`) to confirm TLS negotiation and bind credentials succeed, then click **Save Changes**.\n\n---\n\n## WebAuthn Passkeys and TOTP Enrollment\n\nProtect accounts against credential stuffing and phishing with hardware security keys (YubiKey, Titan), platform biometrics (Touch ID, Face ID, Windows Hello), and mobile authenticator apps.\n\n![Registered YubiKey Passkey and Two-Factor Authentication Controls in Personal Settings](images/slice1-passkey-webauthn-registered.png)\n\n### Step-by-Step Guide: Enrolling Passkeys and TOTP\n\n1. Open **Personal Settings** (`/settings/profile`) and scroll to **Passkeys & Security Keys** and **Two-Factor Authentication (2FA)**.\n2. **Add a Passkey or Security Key:** Click **+ Add Passkey** (for Touch ID / Windows Hello / device passkeys) or **+ Add FIDO2 Security Key** (for USB/NFC hardware keys). Give the key a recognizable name (`MacBook Pro Touch ID`, `YubiKey 5C NFC`). Once added, use **Test Key**, **Rename**, or **Remove** directly from the table.\n3. **Add an Authenticator App (TOTP):** Enroll an RFC 6238 authenticator app (1Password, Bitwarden, Google Authenticator, Aegis) by scanning the QR code and entering the current 6-digit code.\n4. **Save Your 10 One-Time Recovery Codes:** Immediately copy or store the 10 generated recovery codes in your password manager. Each code works once if you ever lose your phone or security key.\n\n![One-Time MFA Recovery Codes Modal](images/34-mfa-recovery-codes.png)\n\n---\n\n## MFA Enrollment\n\nMulti-factor authentication is available to all users and mandatory for Server Administrators before opening any `/admin/*` configuration studio:\n\n- **TOTP Endpoints:**\n  - `POST /api/v1/auth/mfa/totp/enroll` generates the base32 secret and QR URI.\n  - `POST /api/v1/auth/mfa/totp/confirm` verifies the initial 6-digit code and activates TOTP.\n  - `POST /api/v1/auth/mfa/verify` validates 6-digit codes during sign-in or admin step-up.\n- **WebAuthn Passkeys:** Registered via `navigator.credentials.create` using Relying Party display name `rp.name = \"\ud83d\udc4dkanban\"` and strict ASCII FQDN `rp.id`.\n- **Break-Glass Recovery Codes:** Ten single-use codes (`RECOVERY_CODE_COUNT = 10`) stored as salted one-way hashes. Regenerate them anytime via `POST /api/v1/auth/mfa/recovery/regenerate` (which invalidates all previous unused codes).\n\n![Two-Factor Recovery Codes Confirmation Dialog](images/slice1-totp-recovery-codes.png)\n\n---\n\n## Lockout Prevention\n\nDisabling your local admin password before verifying SSO can lock everyone out of a platform. \ud83d\udc4dkanban enforces automatic multi-layer lockout protection (`LOCKOUT_PREVENTED`, HTTP `409 Conflict`):\n\n- **Sole Admin Card Protection:** You can never disable or delete the last remaining active administrator login card.\n- **15-Minute Verified External Admin Login (`handshake_probe_15m`):** Before disabling or deleting the `LOCAL_ADMIN` card, an external SSO or LDAP card must have an active `SERVER_ADMIN` mapping **and** have completed an interactive `SERVER_ADMIN` login within the past 15 minutes (`HANDSHAKE_PROBE_MAX_AGE_SECONDS = 900`). Running **Test Handshake** in the drawer checks network connectivity only and never bypasses this requirement.\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor Admin as Server Administrator\n    participant UI as Auth Studio (/admin/auth)\n    participant API as /api/v1/admin/auth-cards\n    participant DB as PostgreSQL (kb_auth)\n\n    Admin->>UI: Disable Local Admin card\n    UI->>API: PATCH /api/v1/admin/auth-cards/{id} (is_enabled false)\n    API->>DB: Check remaining active admin cards\n    alt No other active admin cards\n        DB-->>API: 0 active admin cards remain\n        API-->>UI: 409 Conflict (LOCKOUT_PREVENTED)\n        UI-->>Admin: Blocked: Cannot disable sole remaining admin card\n    else External card active but no interactive login within 15m\n        API-->>UI: 409 Conflict (LOCKOUT_PREVENTED handshake_probe_15m)\n        UI-->>Admin: Blocked: Interactive external SERVER_ADMIN login required within 15m\n    else External SERVER_ADMIN interactive login verified within 15m\n        API->>DB: UPDATE auth_provider_cards SET is_enabled = false\n        DB-->>API: 200 OK\n        API-->>UI: Local Admin card disabled\n    end\n```\n\n---\n\n## AAL2 Step-Up\n\nAll administrative routes (`/api/v1/admin/*`) require Authenticator Assurance Level 2 (`Depends(require_admin_aal2)`), valid for a 15-minute (900-second) sliding window. Look for the green `Sudo 14:52 | Lock` indicator in the admin header to see remaining time or click **Lock** (`POST /api/v1/auth/aal2/drop`) to step down immediately.\n\n![Admin Verification Required AAL2 Step-Up Modal Preserving Edits](images/slice1-websudo-replay-active.png)\n\n### WebSudo Replay Architecture\n\nIf your 15-minute AAL2 window expires while you are editing an LDAP card, workflow hook, or role matrix, you do not lose your unsaved changes:\n1. Submitting the form receives HTTP `403 AAL2_REQUIRED`.\n2. The UI queues the pending request in memory and opens the **Admin Verification Required (AAL2)** dialog right over your open drawer.\n3. Verify with your **Passkey** or **Authenticator code**.\n4. The frontend automatically replays the queued request with the fresh AAL2 session, keeping every unsaved field intact.\n\n---\n\n## Password Security\n\nFor accounts using local passwords or break-glass `LOCAL_ADMIN` access:\n- **Minimum Length:** 12 characters for standard users; 14 characters for Server Administrators.\n- **Argon2id + Server Pepper:** Passwords are salted and hashed with Argon2id (65,536 KiB memory, 3 iterations, parallelism 4) combined with `KB_AUTH_PEPPER`.\n- **Break-Glass Access:** Keeping Local Admin enabled behind a strong 14+ character password plus Passkey/TOTP ensures administrators can always recover the instance even if upstream SSO is down.\n\n---\n\n## WebAuthn Multi-Origin `rp_id`\n\nWhen an instance serves multiple domains (`KB_PUBLIC_ORIGIN` plus `KB_EXTRA_PUBLIC_ORIGINS` or Admin-Authorized Extra Public Origins in `/admin/auth?tab=passkey-policy` and `/admin/diagnostics`), WebAuthn enforces strict per-domain Relying Party (`rp_id`) rules:\n\n1. **Allow vs. Deny Multi-Origin Policy:**\n   - **Deny (Default without `KB_EXTRA_PUBLIC_ORIGINS`):** Only `KB_PUBLIC_ORIGIN` is permitted for WebAuthn registration and login; requests from unlisted hosts return HTTP `403 WEBAUTHN_ORIGIN_NOT_ALLOWED`.\n   - **Allow:** Explicitly configured `KB_EXTRA_PUBLIC_ORIGINS` and Admin-Authorized `https://` FQDNs derive their own canonical ASCII `rp_id` (or share a configured parent `KB_WEBAUTHN_RP_ID` suffix) and update CSRF, OIDC, WebSocket, and CSP `connect-src` rules together.\n2. **Per-Domain Passkey Binding:** Browsers bind passkeys to the `rp_id` where they were enrolled. Keys registered on a primary domain display `(this domain)` there and `(other domain)` when viewed from a secondary domain in `/settings/profile`.\n3. **Cross-Domain AAL2 Elevation:** Enrolling a new passkey on a second domain when you already have MFA requires an AAL2 step-up via TOTP or recovery code (`403 AAL2_REQUIRED`) before binding the new domain's passkey.\n4. **Hardened Proxy Origin Checks:** `X-Forwarded-Proto` and `X-Forwarded-Host` are trusted only from `KB_TRUSTED_PROXIES`; raw IP addresses, wildcards, and non-localhost `http://` origins are rejected with `WEBAUTHN_ORIGIN_NOT_ALLOWED`.\n\n### Responsive Auth Studio Views\n\n![Admin Authentication Studio Tablet Landscape](images/slice1-desktop-1024x768.png)\n![Admin Authentication Studio Tablet Portrait](images/slice1-tablet-portrait-768x1024.png)\n![Admin Authentication Studio Mobile Portrait](images/slice1-mobile-portrait-390x844.png)\n"
  },
  {
    "slug": "roles-permissions-and-guest-access",
    "title": "Roles, Team Permissions, and Guest Access",
    "category": "informational",
    "track": "Self-Hosting, SSO & Administration",
    "subtrack": "Roles & Permissions",
    "audience": "Workspace Admins & Security Officers",
    "order": 19,
    "summary": "Invite external clients, read-only stakeholders, and AI coding agents into specific projects or individual tickets without exposing private boards or your company user directory. Customize 30 granular permissions with a plain-English role builder, inspect exactly who can view or edit any ticket in one click, and rely on PostgreSQL database isolation so an application bug can never leak data across teams.",
    "sections": [
      {
        "id": "system-roles",
        "title": "System Roles",
        "level": 2
      },
      {
        "id": "workspace-level-roles",
        "title": "Workspace-Level Roles",
        "level": 2
      },
      {
        "id": "live-who-can-see-this-inspector",
        "title": "Live \"Who Can See This?\" Inspector",
        "level": 2
      },
      {
        "id": "granular-rbac-policy-builder",
        "title": "Granular RBAC Policy Builder",
        "level": 2
      },
      {
        "id": "narrative-policy-configuration-header",
        "title": "Narrative Policy Configuration Header",
        "level": 3
      },
      {
        "id": "step-by-step-guide-building-custom-rbac-roles",
        "title": "Step-by-Step Guide: Building Custom RBAC Roles",
        "level": 3
      },
      {
        "id": "30-permission-granular-engine",
        "title": "30-Permission Granular Engine",
        "level": 2
      },
      {
        "id": "workspace-tier-8-permissions",
        "title": "1. Workspace Tier (8 Permissions)",
        "level": 3
      },
      {
        "id": "issue-tier-10-permissions",
        "title": "2. Issue Tier (10 Permissions)",
        "level": 3
      },
      {
        "id": "field-tier-12-permissions",
        "title": "3. Field Tier (12 Permissions)",
        "level": 3
      },
      {
        "id": "master-capability-matrix",
        "title": "Master Capability Matrix",
        "level": 2
      },
      {
        "id": "detailed-condition-notes",
        "title": "Detailed Condition Notes",
        "level": 3
      },
      {
        "id": "under-the-hood-database-enforced-isolation",
        "title": "Under the Hood: Database-Enforced Isolation",
        "level": 2
      },
      {
        "id": "capability-bitmask-and-deny-precedence",
        "title": "Capability Bitmask and Deny Precedence",
        "level": 3
      },
      {
        "id": "architectural-security-invariants",
        "title": "Architectural Security Invariants",
        "level": 3
      }
    ],
    "content": "# Roles, Team Permissions, and Guest Access\n\nInvite external clients, read-only stakeholders, and AI coding agents into specific projects or individual tickets without exposing private boards or your company user directory. Customize 30 granular permissions with a plain-English role builder, inspect exactly who can view or edit any ticket in one click, and rely on PostgreSQL database isolation so an application bug can never leak data across teams.\n\n---\n\n## System Roles\n\n\ud83d\udc4dkanban assigns every human user, service account, and AI coding agent to one of seven clear roles:\n\n1. **Guest (`WORKSPACE_GUEST` / `PROJECT_GUEST`):** External contractor or client. Sees **only** the specific projects or items explicitly shared with them, with zero visibility into private boards or the workspace member directory.\n2. **Viewer (`WORKSPACE_VIEWER` / `PROJECT_VIEWER`):** Read-only stakeholder. Can browse workspace-public or assigned projects, boards, and docs without creating or editing items.\n3. **Member (`WORKSPACE_MEMBER` / `PROJECT_MEMBER`):** Day-to-day engineer or contributor. Creates, edits, comments on, and transitions tickets, stickies, and docs in assigned projects.\n4. **Project Admin (`PROJECT_ADMIN`):** Project lead. Manages workflow columns, WIP limits, project member access, custom fields, and project trash.\n5. **Workspace Admin (`WORKSPACE_ADMIN`):** Organization admin. Manages workspace policies, nested user groups, custom roles, retention rules, and workspace trash.\n6. **Server Admin (`SERVER_ADMIN`):** Infrastructure operator. Manages global SSO/LDAP cards, encrypted backups, air-gap flags, and irreversible permanent purges.\n7. **Scoped MCP Agent (Service Principal):** Coding agent or CI bot calling `/mcp/agent`, `/mcp/docs`, or `/mcp/admin` using a token restricted to explicit projects, scopes, and capability ceilings.\n\n![Project Members and Access Control List Settings](images/56-project-members-access-acl.png)\n\n---\n\n## Workspace-Level Roles\n\nWorkspace roles set a user's baseline access across the organization:\n\n- **Workspace Admin:** Full organization control over settings, user provisioning, nested groups, custom RBAC roles, and trash retention (protected by 15-minute AAL2 2FA).\n- **Workspace Member:** Standard team contributor who can collaborate in workspace-public projects and any private project they are invited to.\n- **Workspace Viewer:** Read-only auditor or stakeholder across workspace-public projects and docs.\n- **Workspace Guest:** Strictly sandboxed collaborator. Guests cannot browse the workspace member list or discover unshared projects; access is granted solely via explicit project or resource shares.\n\nPermissions combine additively across teams and groups unless an explicit **DENY** override is set. A Workspace Member can also be promoted to Project Admin on one project without gaining admin power over the rest of the organization.\n\n![Workspace Nested Groups and Group Hierarchy Management](images/slice5-workspace-settings-groups-nested-desktop-1440x900-light.png)\n\n---\n\n## Live \"Who Can See This?\" Inspector\n\nNever guess whether a contractor, teammate, or AI agent can read a sensitive ticket. Click the shield/access indicator on any ticket, doc, or sticky to open the live **Effective Access** inspector (`AccessInspectorPopover`), showing direct users, nested groups, active AI agents, and any explicit `DENY` blocks in one view.\n\n![Live Effective Access Inspector Showing Users, Groups, Agents, and Explicit DENY Overrides](images/17-access-visibility-inspector.png)\n\nWhen a user lacks permission to view a workspace setting or private resource, \ud83d\udc4dkanban fails closed without revealing whether the private object even exists, returning a timing-normalized `Not found or no access` response.\n\n![Standard User Failing Closed with Not Found or No Access on Admin Workspace Settings](images/69-standard-user-negative-rbac.png)\n\n---\n\n## Granular RBAC Policy Builder\n\nCreate custom roles tailored to QA leads, security auditors, or release managers inside **Workspace Settings -> Roles & Permissions** without touching config files.\n\n![Granular RBAC Policy Builder in Workspace Settings](images/slice1-custom-rbac-policy-builder.png)\n\n### Narrative Policy Configuration Header\n\nThe editor frames permissions as a plain-English sentence:\n\n> **\"As a [ system admin | workspace admin | project admin ] I want [ *create new* ] ... to have access to\"**\n\n- **Tier Scope Selector:** Choose whether the custom role applies at `system admin`, `workspace admin`, or `project admin` scope. Lower-tier admins cannot edit roles owned by higher tiers.\n- **Role Selector & Creation Popover:** Pick an existing role or click `*create new*` to name a custom role, slug, badge color, and description.\n- **Tri-State Checkboxes:**\n  - **Unchecked (`\u25cb`):** Not granted for any selected role.\n  - **Checked (`\u25cf`):** Granted across all selected roles.\n  - **Indeterminate (`-`):** Granted in some selected roles but not others (clicking grants it across all selected roles; this is partial coverage, not an explicit DENY).\n\n### Step-by-Step Guide: Building Custom RBAC Roles\n\n1. Open **Workspace Settings** (`/workspaces/<slug>/settings`) and click **Roles & Permissions**.\n2. Choose the target tier scope in the narrative header (for example, `workspace admin` or `project admin`).\n3. Click `*create new*` and enter a **Role Name** (e.g., `Security Auditor`), **Slug** (`security-auditor`), and badge **Color**.\n4. Check the exact permissions needed across the **Workspace**, **Issue**, and **Field** sections (or click **Read-Only** / **Select All** shortcuts).\n5. Changes save automatically to PostgreSQL (`PUT /api/v1/admin/rbac/roles/permissions:batch` or `PUT /api/v1/admin/rbac/roles/{role_id}/permissions`) after validating your active AAL2 admin session.\n\n---\n\n## 30-Permission Granular Engine\n\n\ud83d\udc4dkanban evaluates 30 fine-grained permissions organized across three tiers:\n\n### 1. Workspace Tier (8 Permissions)\n- `workspace:create` (**Create Workspaces**) - Create new tenant workspaces.\n- `workspace:edit_settings` (**Edit Settings**) - Update workspace policies, retention windows, and default visibility.\n- `workspace:manage_members` (**Manage Members**) - Invite, update, and deactivate workspace members.\n- `workspace:create_role` (**Manage Roles**, alias `workspace:manage_roles`) - Create and edit custom RBAC roles.\n- `workspace:manage_mcp_keys` (**Manage Integrations**, alias `workspace:manage_integrations`) - Mint, scope, and revoke MCP API keys.\n- `workspace:audit_logs` (**View Audit Logs**) - Inspect immutable workspace audit records.\n- `workspace:export_data` (**Export Data**) - Export workspace and project archives.\n- `workspace:manage_trash` (**Purge Trash**, alias `workspace:purge_trash`) - Inspect and permanently purge soft-deleted items.\n\n### 2. Issue Tier (10 Permissions)\n- `issue:create` (**Create Issues**) - Create new tickets, tasks, and bugs.\n- `issue:view` (**View Issues**) - Read ticket details, comments, and history.\n- `issue:comment` (**Comment on Issues**) - Post comments and replies.\n- `issue:transition` (**Transition States**) - Move tickets between workflow columns.\n- `issue:move_rank` (**Re-order / Move Rank**) - Reorder cards on boards and backlogs.\n- `issue:copy` (**Copy Issues**) - Duplicate tickets with selected metadata.\n- `issue:link` (**Link Objects**) - Link tickets, stickies, and docs together.\n- `issue:archive` (**Archive Issues**) - Move completed or stale tickets to the archive.\n- `issue:delete` (**Delete Issues**) - Move tickets to the project trash bin.\n- `issue:manage_acl` (**Subscribe to Issues**, alias `issue:subscribe`) - Share items with specific principals or manage item-level ACLs.\n\n### 3. Field Tier (12 Permissions)\n- `field:modify_summary` - Edit ticket title.\n- `field:modify_description` - Edit ticket Markdown description.\n- `field:modify_state` - Change workflow state.\n- `field:modify_priority` - Change priority (`urgent`, `high`, `medium`, `low`).\n- `field:modify_assignees` - Assign or unassign people and agents.\n- `field:modify_labels` - Add or remove labels.\n- `field:modify_dates` - Change start and due dates.\n- `field:modify_cycle` - Assign or remove sprint cycles.\n- `field:modify_modules` (UI: `field:modify_module`) - Assign or remove modules.\n- `field:modify_parent` - Set or change parent-child epic links.\n- `field:modify_custom_fields` - View and edit custom field values.\n- `field:attach_files` - Upload and remove file attachments.\n\n---\n\n## Master Capability Matrix\n\n| Symbol | Status | Meaning |\n| :---: | :--- | :--- |\n| **\u25cf** | **Allowed by Role** | Permitted natively for this role without extra sharing grants. |\n| **\u25d0** | **Conditional** | Requires an explicit share/ACL, matching token scope, ownership, or fresh AAL2 2FA. |\n| **\u25cb** | **Never Allowed** | Strictly blocked by API guards and PostgreSQL Row-Level Security. |\n\n| Operational Capability | Guest | Viewer | Member | Project Admin | Workspace Admin | Server Admin | Scoped MCP Agent |\n| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |\n| **Viewing Workspace-Public Objects** | \u25cb | \u25cf | \u25cf | \u25cf | \u25cf | \u25cf | \u25d0 (1) |\n| **Viewing Private Project Objects** | \u25d0 (2) | \u25d0 (2) | \u25d0 (2) | \u25cf | \u25cf | \u25cf | \u25d0 (1, 2) |\n| **Explicit ACL DENY Precedence** | \u25cf (3) | \u25cf (3) | \u25cf (3) | \u25cf (3) | \u25cf (3) | \u25cf (3) | \u25cf (3) |\n| **Authoring Issues, Stickies, and Docs** | \u25cb | \u25cb | \u25cf | \u25cf | \u25cf | \u25cf | \u25d0 (1) |\n| **Editing and Versioning Pages** | \u25cb | \u25cb | \u25cf | \u25cf | \u25cf | \u25cf | \u25d0 (1) |\n| **Managing Resource ACLs (Share / Revoke)** | \u25cb | \u25cb | \u25d0 (4) | \u25cf | \u25cf | \u25cf | \u25d0 (1, 4) |\n| **Project Studio and Workflow Management** | \u25cb | \u25cb | \u25cb | \u25cf | \u25cf | \u25cf | \u25d0 (1) |\n| **Custom Field and Script Definition** | \u25cb | \u25cb | \u25cb | \u25cb | \u25d0 (5) | \u25cf | \u25d0 (1, 5) |\n| **Soft-Trash Project Objects** | \u25cb | \u25cb | \u25d0 (6) | \u25cf | \u25cf | \u25cf | \u25d0 (1, 6) |\n| **Workspace Trash Studio Inspection** | \u25cb | \u25cb | \u25cb | \u25d0 (7) | \u25cf (8) | \u25cf (8) | \u25d0 (1, 8) |\n| **Restoring Soft-Deleted Objects** | \u25cb | \u25cb | \u25cb | \u25d0 (7) | \u25cf (8) | \u25cf (8) | \u25d0 (1, 8) |\n| **Workspace Retention Policy (7 to 365 Days)** | \u25cb | \u25cb | \u25cb | \u25cb | \u25cf (8) | \u25cf (8) | \u25cb |\n| **Automated Multi-Object Sweep (trash_purge)** | \u25cb | \u25cb | \u25cb | \u25cb | \u25cb | \u25cf (9) | \u25cb |\n| **2-Stage Permanent Purge (Cryptographic)** | \u25cb | \u25cb | \u25cb | \u25cb | \u25cb | \u25cf (8, 10) | \u25cb |\n| **Local User Provisioning and Password Reset** | \u25cb | \u25cb | \u25cb | \u25cb | \u25cf (8) | \u25cf (8) | \u25cb |\n| **Role Bindings and Group Hierarchy CRUD** | \u25cb | \u25cb | \u25cb | \u25d0 (11) | \u25cf (8) | \u25cf (8) | \u25cb |\n| **Multi-Card Auth Studio and Passkey Config** | \u25cb | \u25cb | \u25cb | \u25cb | \u25cb | \u25cf (8) | \u25cb |\n| **Minting Scoped MCP API Keys** | \u25cb | \u25cb | \u25cb | \u25cb | \u25cf (8) | \u25cf (8) | \u25cb |\n| **Immutable Audit Ledger (Inspection Only)** | \u25cb | \u25cb | \u25cb | \u25cb | \u25cf (8) | \u25cf (8) | \u25d0 (1) |\n| **Tampering with Audit Ledger Records** | \u25cb | \u25cb | \u25cb | \u25cb | \u25cb | \u25cb (12) | \u25cb |\n\n![Safe Two-Stage Delete Blast-Radius Modal Showing Impacted Sub-Issues and Links](images/20-delete-blast-radius.png)\n\n### Detailed Condition Notes\n\n1. **Token Scope Restriction:** Scoped MCP Agents can only perform actions covered by their minted token scopes (`agent:read`, `agent:write`, `docs:read`, `docs:write`, etc.) and capability ceiling. Out-of-scope calls return `403 FORBIDDEN`.\n2. **Explicit Project Membership / ACL Share:** Guests and Viewers cannot access private projects unless explicitly added to project bindings or granted an `ALLOW` entry in `resource_acl_entries`.\n3. **Absolute DENY Precedence:** Any explicit `DENY` entry on an object or inherited group overrides `ALLOW` grants (`allow & (~deny)`) for every role below Server Admin.\n4. **Ownership Share Delegation:** Standard Members can share items they authored when project policy allows member-level sharing.\n5. **Admin Approval Gate:** Only administrators can define custom fields or scripts. Escalating a script from Project scope to Workspace or Server scope requires fresh AAL2 approval from an administrator of that tier.\n6. **Author Deletion Scope:** Members may soft-delete their own drafts, comments, and unassigned stickies when granted `DELETE`. Moving shared project work items to Trash triggers blast-radius confirmation.\n7. **Project Scope Isolation:** Project Admins can view and restore trashed items strictly within projects where they hold `PROJECT_ADMIN`.\n8. **Fresh AAL2 Step-Up Requirement:** All `/api/v1/admin/*` routes enforce `Depends(require_admin_aal2)` within a 900-second (15-minute) MFA verification window.\n9. **Background Retention Sweep:** The `trash_purge` worker removes expired items only after their workspace `trash_retention_days` window lapses.\n10. **2-Stage Permanent Purge:** Permanent destruction is restricted to `SERVER_ADMIN` with fresh AAL2, requiring `POST /api/v1/admin/destructive:request` (minting an HMAC `confirmation_token` and `blast_hash`) followed by `POST /api/v1/admin/destructive:execute` with a 10-to-500-character reason.\n11. **Project-Level Role Delegation:** Project Admins manage role bindings only within their own project and cannot promote users to Workspace Admin or Server Admin.\n12. **Cryptographic Immutability:** `activity_records` and `activity_chain_heads` tables grant zero `UPDATE` or `DELETE` privileges to any database role, including `kanban_app` and `kanban_migrator`.\n\n---\n\n## Under the Hood: Database-Enforced Isolation\n\n### Capability Bitmask and Deny Precedence\n\nTo evaluate permissions in microseconds without expensive recursive joins, \ud83d\udc4dkanban compiles effective access into an 8-bit integer bitmask:\n\n```python\nclass Capability(IntFlag):\n    NONE = 0\n    VIEW = 1 << 0        # 1\n    COMMENT = 1 << 1     # 2\n    EDIT = 1 << 2        # 4\n    TRANSITION = 1 << 3  # 8\n    LINK = 1 << 4        # 16\n    SHARE = 1 << 5       # 32\n    ADMIN = 1 << 6       # 64\n    DELETE = 1 << 7      # 128\n    ALL = 0xFF           # 255\n```\n\nEffective permissions are always computed as:\n\n```text\nEffective Capability = (Inherited Allow | Direct Allow) & (~Direct Deny)\n```\n\nIf any direct or inherited ACL carries a `DENY` bit, that capability is stripped immediately regardless of group membership.\n\n### Architectural Security Invariants\n\n- **Database-Enforced Row-Level Security (`FORCE ROW LEVEL SECURITY`):** Every application query runs inside PostgreSQL as `kanban_app` (`NOBYPASSRLS`) with `FORCE ROW LEVEL SECURITY` active on every table. Even if an API endpoint forgot a `WHERE` filter, PostgreSQL returns zero rows outside the caller's tenant and ACL scope.\n- **Hostile Input Validation:** All incoming fields undergo strict Pydantic schema validation and UTF-16 lone-surrogate checks (`INVALID_UTF8_SURROGATE`) prior to storage.\n- **Volatile State Sanitization:** Ephemeral confirmation tokens and setup secrets live in memory or tmpfs only and are invalidated immediately after use.\n- **Zero SaaS Runtime Dependencies:** All authentication, authorization, and search enforcement runs locally inside your own container and PostgreSQL instance.\n"
  },
  {
    "slug": "workspace-project-and-admin-settings",
    "title": "Workspace, Project, and Admin Settings Guide",
    "category": "informational",
    "track": "Self-Hosting, SSO & Administration",
    "subtrack": "Workspace & Project Settings",
    "audience": "Workspace & Project Administrators",
    "order": 20,
    "summary": "Every workspace, project, personal, workflow, AI, MCP, import, and server setting in \ud83d\udc4dkanban lives directly inside the web UI with instant validation and audit logging - no hand-editing YAML files or restarting containers. Use the map below to jump straight to any settings screen, review allowed values and defaults, and see what changes in real time.",
    "sections": [
      {
        "id": "settings-navigation-map",
        "title": "Settings Navigation Map",
        "level": 2
      },
      {
        "id": "workspace-studio",
        "title": "Workspace Studio",
        "level": 2
      },
      {
        "id": "workspace-studio-configuration-table",
        "title": "Workspace Studio Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs-workspace-settings",
        "title": "Setting-by-Setting Technical Paragraphs (Workspace Settings)",
        "level": 3
      },
      {
        "id": "step-by-step-guide-configuring-workspace-policies-and-trash-retention",
        "title": "Step-by-Step Guide: Configuring Workspace Policies and Trash Retention",
        "level": 3
      },
      {
        "id": "project-studio-personal-settings",
        "title": "Project Studio & Personal Settings",
        "level": 2
      },
      {
        "id": "project-studio-configuration-table",
        "title": "Project Studio Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs-project-settings",
        "title": "Setting-by-Setting Technical Paragraphs (Project Settings)",
        "level": 3
      },
      {
        "id": "step-by-step-guide-setting-project-wip-limits-and-workflow-states",
        "title": "Step-by-Step Guide: Setting Project WIP Limits and Workflow States",
        "level": 3
      },
      {
        "id": "project-general-settings-and-icons",
        "title": "Project General Settings and Icons",
        "level": 3
      },
      {
        "id": "project-feature-toggles",
        "title": "Project Feature Toggles",
        "level": 3
      },
      {
        "id": "project-workflow-states-and-wip-limits",
        "title": "Project Workflow States and WIP Limits",
        "level": 3
      },
      {
        "id": "project-priorities",
        "title": "Project Priorities",
        "level": 3
      },
      {
        "id": "project-labels",
        "title": "Project Labels",
        "level": 3
      },
      {
        "id": "project-members-and-access",
        "title": "Project Members and Access",
        "level": 3
      },
      {
        "id": "project-trash-and-retention",
        "title": "Project Trash and Retention",
        "level": 3
      },
      {
        "id": "project-danger-zone-and-deletion",
        "title": "Project Danger Zone and Deletion",
        "level": 3
      },
      {
        "id": "personal-settings",
        "title": "Personal Settings",
        "level": 3
      },
      {
        "id": "personal-settings-configuration-table",
        "title": "Personal Settings Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs-personal-settings",
        "title": "Setting-by-Setting Technical Paragraphs (Personal Settings)",
        "level": 3
      },
      {
        "id": "user-avatars-profile-media",
        "title": "User Avatars & Profile Media",
        "level": 3
      },
      {
        "id": "workflow-transition-studio-git-repo-bindings",
        "title": "Workflow Transition Studio & Git Repo Bindings",
        "level": 2
      },
      {
        "id": "workflow-transition-studio-configuration-table",
        "title": "Workflow Transition Studio Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs-workflow-transition-studio-repo-bindings",
        "title": "Setting-by-Setting Technical Paragraphs (Workflow Transition Studio & Repo Bindings)",
        "level": 3
      },
      {
        "id": "step-by-step-guide-attaching-workflow-transition-hooks-with-dry-run",
        "title": "Step-by-Step Guide: Attaching Workflow Transition Hooks with Dry-Run",
        "level": 3
      },
      {
        "id": "step-by-step-guide-binding-git-repositories",
        "title": "Step-by-Step Guide: Binding Git Repositories",
        "level": 3
      },
      {
        "id": "custom-fields-studio-dual-control-escalation",
        "title": "Custom Fields Studio & Dual-Control Escalation",
        "level": 2
      },
      {
        "id": "custom-fields-studio-configuration-table",
        "title": "Custom Fields Studio Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs-custom-fields-studio-dual-control-escalation",
        "title": "Setting-by-Setting Technical Paragraphs (Custom Fields Studio & Dual-Control Escalation)",
        "level": 3
      },
      {
        "id": "step-by-step-guide-authoring-and-requesting-dual-control-custom-scripted-fields",
        "title": "Step-by-Step Guide: Authoring and Requesting Dual-Control Custom Scripted Fields",
        "level": 3
      },
      {
        "id": "authentication-studio",
        "title": "Authentication Studio",
        "level": 2
      },
      {
        "id": "authentication-studio-configuration-table",
        "title": "Authentication Studio Configuration Table",
        "level": 3
      },
      {
        "id": "active-directory-and-ldaps-configuration-table",
        "title": "Active Directory and LDAPS Configuration Table",
        "level": 3
      },
      {
        "id": "openid-connect-oidc-and-google-oauth-configuration-table",
        "title": "OpenID Connect (OIDC) and Google OAuth Configuration Table",
        "level": 3
      },
      {
        "id": "personal-security-and-multi-factor-authentication-configuration-table",
        "title": "Personal Security and Multi-Factor Authentication Configuration Table",
        "level": 3
      },
      {
        "id": "granular-rbac-policy-builder-configuration-table",
        "title": "Granular RBAC Policy Builder Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs",
        "title": "Setting-by-Setting Technical Paragraphs",
        "level": 3
      },
      {
        "id": "ai-providers-studio",
        "title": "AI Providers Studio",
        "level": 2
      },
      {
        "id": "ai-providers-studio-configuration-table",
        "title": "AI Providers Studio Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs-ai-providers-and-token-budgets",
        "title": "Setting-by-Setting Technical Paragraphs: AI Providers and Token Budgets",
        "level": 3
      },
      {
        "id": "agent-definitions-studio",
        "title": "Agent Definitions Studio",
        "level": 2
      },
      {
        "id": "agent-definitions-studio-configuration-table",
        "title": "Agent Definitions Studio Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs-agent-definitions-and-onboarding",
        "title": "Setting-by-Setting Technical Paragraphs: Agent Definitions and Onboarding",
        "level": 3
      },
      {
        "id": "remote-runners-studio",
        "title": "Remote Runners Studio",
        "level": 2
      },
      {
        "id": "remote-runners-studio-configuration-table",
        "title": "Remote Runners Studio Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs-remote-runners-fleet",
        "title": "Setting-by-Setting Technical Paragraphs: Remote Runners Fleet",
        "level": 3
      },
      {
        "id": "mcp-access-studio",
        "title": "MCP Access Studio",
        "level": 2
      },
      {
        "id": "mcp-access-studio-configuration-table",
        "title": "MCP Access Studio Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs-2",
        "title": "Setting-by-Setting Technical Paragraphs",
        "level": 3
      },
      {
        "id": "workload-identity-federation-settings",
        "title": "Workload Identity Federation Settings",
        "level": 3
      },
      {
        "id": "oauth-21-governance-studio",
        "title": "OAuth 2.1 Governance Studio",
        "level": 2
      },
      {
        "id": "oauth-21-governance-studio-configuration-table",
        "title": "OAuth 2.1 Governance Studio Configuration Table",
        "level": 3
      },
      {
        "id": "rfc-8628-activate-device-flow-and-bulk-purge",
        "title": "RFC 8628 /activate Device Flow and Bulk Purge",
        "level": 3
      },
      {
        "id": "standalone-promotion-studio",
        "title": "Standalone & Promotion Studio",
        "level": 2
      },
      {
        "id": "standalone-promotion-studio-configuration-table",
        "title": "Standalone & Promotion Studio Configuration Table",
        "level": 3
      },
      {
        "id": "migration-import-studio",
        "title": "Migration Import Studio",
        "level": 2
      },
      {
        "id": "migration-import-studio-configuration-table",
        "title": "Migration Import Studio Configuration Table",
        "level": 3
      },
      {
        "id": "setting-by-setting-technical-paragraphs-3",
        "title": "Setting-by-Setting Technical Paragraphs",
        "level": 3
      },
      {
        "id": "admin-diagnostics-realtime-probes-studio",
        "title": "Admin Diagnostics & Realtime Probes Studio",
        "level": 2
      },
      {
        "id": "admin-diagnostics-studio-configuration-table",
        "title": "Admin Diagnostics Studio Configuration Table",
        "level": 3
      },
      {
        "id": "universal-object-graph-link-auditor-studio",
        "title": "Universal Object Graph Link Auditor Studio",
        "level": 2
      },
      {
        "id": "link-auditor-studio-configuration-table",
        "title": "Link Auditor Studio Configuration Table",
        "level": 3
      }
    ],
    "content": "# Workspace, Project, and Admin Settings Guide\n\nEvery workspace, project, personal, workflow, AI, MCP, import, and server setting in \ud83d\udc4dkanban lives directly inside the web UI with instant validation and audit logging - no hand-editing YAML files or restarting containers. Use the map below to jump straight to any settings screen, review allowed values and defaults, and see what changes in real time.\n\n---\n\n## Settings Navigation Map\n\n| Where You Click in the UI | Route | Who Can Edit | What You Configure |\n| :--- | :--- | :--- | :--- |\n| **Workspace Settings** | `/workspaces/:ws/settings` | Workspace Admin (AAL2) | Workspace name, default project privacy, session timeouts, trash retention, air-gap mode, groups, custom roles |\n| **Project Settings** | `/projects/:proj/settings` | Project Admin | Project icon, feature toggles, workflow columns & WIP limits, priorities, labels, members, trash, danger zone |\n| **Personal Settings** | `/settings/profile` | Any signed-in user | Display name, timezone, cropped avatar, password, Passkeys, TOTP 2FA, recovery codes, linked SSO accounts |\n| **Workflow Automation & Git** | `/projects/:proj/settings/workflows` | Project Admin | Column transition rules, Wasm checks, AI QA gates, dry-run testing, read-only Git repo mirrors |\n| **Custom Fields** | `/projects/:proj/settings/custom-fields` | Project / Workspace Admin | Manual fields, formulas, Wasm scripts, and two-admin approval for Workspace/Server scope |\n| **Auth Cards** | `/admin/auth` | Server Admin (AAL2) | OIDC SSO, Active Directory / LDAPS, Local Admin card, users/groups/agents management |\n| **AI Providers & Budgets** | `/admin/ai` or `/workspaces/:ws/settings` | Workspace / Server Admin | OpenAI, Gemini, and local Ollama models, failover order, daily/monthly token caps, hard AI freeze |\n| **Autonomous Agents** | `/admin/agents` or `/projects/:proj/settings/agents` | Project / Server Admin | Agent personas, allowed MCP tools, CLI pipe (`agy`/`codex`), validation traces |\n| **Remote Runners** | `/admin/agent-runners` | Server Admin (AAL2) | mTLS build/test runner pools, 15-minute enrollment tokens, revocation |\n| **MCP Keys & OAuth Clients** | `/settings/mcp` & `/admin/oauth` | Users / Server Admin | Scoped MCP keys, OAuth client apps, RFC 8693 CI/CD federation, RFC 8628 `/activate` |\n| **Migration Imports** | `/admin/imports` | Server / Workspace Admin | Lossless dry-run & live imports from Jira, Linear, GitHub Issues, and Plane |\n| **System, Backups & Health** | `/admin/standalone`, `/admin/diagnostics`, `/admin/link-auditor` | Server Admin (AAL2) | Encrypted `.kbbak` backups, Compose export, 7-subsystem health probes, broken-link cleanup |\n\n---\n\n## Workspace Studio\n\nOpen **Workspace Settings** (`/workspaces/:ws/settings` or `/admin/workspace-settings`) to set organization-wide defaults: workspace display name, default project privacy, idle/absolute session timeouts, trash retention days, air-gap isolation, and export permissions. Saving requires an active 15-minute 2FA admin session (AAL2).\n\n![Workspace Settings General and Policy Tab in Desktop Light Mode](images/slice5-workspace-settings-general-desktop-1440x900-light.png)\n![Workspace Settings Nested Groups Management](images/slice5-workspace-settings-groups-nested-desktop-1440x900-light.png)\n![Workspace Settings Trash and Retention Policy](images/slice5-workspace-settings-trash-retention-desktop-1440x900-light.png)\n\n### Workspace Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `name` | Canonical internal name of the workspace | UTF-8 String (1 to 200 characters) | Required at provisioning | Tenant root identifier in PostgreSQL RLS context |\n| `slug` | URL-safe workspace slug used in REST routing and browser paths | Lowercase alphanumeric ASCII with hyphens (2 to 63 chars) | Derived from name | Immutable tenant boundary in database session context |\n| `display_name` | Human-readable workspace title displayed in navigation header | UTF-8 String (1 to 80 characters) | `\"Workspace\"` | Visible across topbar, breadcrumbs, and notification emails |\n| `default_project_visibility` | Baseline privacy level assigned to newly initialized projects | `\"private\"`, `\"workspace\"` | `\"private\"` | Prevents accidental cross-project disclosure in multi-team workspaces |\n| `session_idle_timeout_min` | Inactivity window before user session transitions to stale | Integer between 5 and 720 minutes | 60 | Enforces local re-authentication after inactivity period |\n| `session_absolute_timeout_min` | Maximum lifetime of an authentication session cookie | Integer between 60 and 10080 minutes | 720 (12h) | Requires full re-login upon absolute expiration |\n| `trash_retention_days` | Duration soft-deleted items remain in Trash before permanent purge | Integer between 7 and 365 days | 30 | Governs compliance data retention and recovery windows |\n| `mcp_key_max_ttl_days` | Maximum validity period permitted for minted MCP API keys | Integer between 1 and 365 days | 90 | Caps autonomous agent credential lifetimes |\n| `air_gap_mode` | Strict isolation mode blocking external cloud AI and external egress | Boolean (`true` / `false`) | `false` | When active, restricts AI execution strictly to local Ollama and on-prem runners |\n| `default_skip_loaded_sequence_numbers` | Agent-Safe Sequence Numbering policy toggle | Boolean (`true` / `false`) | `false` | Skips distracting sequence numbers (`13`, `69`, `88`, `404`, `420`, `666`, `1337`, `1488`) so AI agents stay focused on work |\n| `issue_export_enabled` | Allows exporting work items to JSON or CSV archives | Boolean (`true` / `false`) | `true` | Controlled data exfiltration prevention |\n| `issue_export_allowed_roles` | Explicit RBAC roles permitted to export work item data | List of role strings (`\"workspace_admin\"`, `\"project_admin\"`, `\"member\"`, `\"guest\"`) | `[\"workspace_admin\", \"project_admin\", \"member\"]` | Restricts bulk export capability to authorized team members |\n| `issue_import_enabled` | Allows lossless ingestion from external trackers | Boolean (`true` / `false`) | `true` | Gates administrative bulk ingestion workflows |\n| `report_export_enabled` | Allows exporting statistical flow reports and audit logs | Boolean (`true` / `false`) | `true` | Governs access to compliance and telemetry exports |\n| `report_export_allowed_roles` | Roles allowed to download statistical flow telemetry | List of role strings (`\"ADMIN\"`, `\"MEMBER\"`) | Both roles | Prevents unauthorized aggregation of engineering velocity data |\n\n### Setting-by-Setting Technical Paragraphs (Workspace Settings)\n\n- **name:** Internal database name representing the workspace tenant in PostgreSQL. Required during bootstrap and immutable across standard operation, binding the tenant scope for Row-Level Security policies.\n- **slug:** URL-safe ASCII slug identifying the tenant in REST API endpoints (`/api/v1/workspaces/{slug}`) and browser URL routes (`/{slug}/projects`). Must be between 2 and 63 alphanumeric characters and hyphens.\n- **display_name:** The human-facing label rendered on topbars, page document titles, mobile shells, and notification cards. Supports UTF-8 strings up to 80 characters.\n- **default_project_visibility:** Sets the default privacy tier assigned when users create new projects: `\"private\"` (visible only to invited members and project admins, default) or `\"workspace\"` (visible to all authenticated workspace members).\n- **session_idle_timeout_min:** Controls how long an idle user session stays active before requiring re-authentication (5 to 720 minutes, default 60 minutes).\n- **session_absolute_timeout_min:** Hard maximum duration for any active session cookie regardless of activity (60 to 10080 minutes, default 720 minutes / 12 hours).\n- **trash_retention_days:** Defines how many days soft-deleted work items, docs, stickies, and cycles stay in Trash (`/trash`) before automated permanent purge (7 to 365 days, default 30 days).\n- **mcp_key_max_ttl_days:** Maximum lifetime allowed when minting MCP API keys (1 to 365 days, default 90 days).\n- **air_gap_mode:** When `true`, blocks all outbound connections to cloud AI APIs and external webhooks at the transport layer, restricting AI execution strictly to LAN Ollama servers and on-prem runners.\n- **default_skip_loaded_sequence_numbers:** Agent-Safe Sequence Numbering policy (overridable per project via `skip_loaded_sequence_numbers`). When enabled, ticket creation skips distracting numbers (`13`, `69`, `88`, `404`, `420`, `666`, `1337`, `1488`) and writes a `SEQUENCE_SKIPPED` audit event so coding agents do not misread `#404` as HTTP 404 or fixate on superstitions around `#13`.\n- **issue_export_enabled:** Master toggle for `/api/v1/projects/{project}/issues/export` across UI and API.\n- **issue_export_allowed_roles:** Role allowlist permitted to export tickets, defaulting to `[\"workspace_admin\", \"project_admin\", \"member\"]` (excluding guests).\n- **issue_import_enabled:** Controls access to bulk external tracker imports under `/api/v1/admin/imports`.\n- **report_export_enabled:** Controls whether cycle-time and Monte Carlo flow telemetry reports can be downloaded as CSV or JSON.\n- **report_export_allowed_roles:** Minimum permission tier (`\"ADMIN\"` and/or `\"MEMBER\"`) allowed to export engineering flow reports.\n\n### Step-by-Step Guide: Configuring Workspace Policies and Trash Retention\n\n1. Click your workspace settings link in the sidebar (or navigate to `/workspaces/<slug>/settings`).\n2. Under **General & Policy**, update **Display Name**, confirm your **Workspace Slug**, and pick **Default Project Visibility** (`Private` or `Workspace`).\n3. Set **Session Idle Timeout** (default `60` minutes) and **Session Absolute Timeout** (default `720` minutes).\n4. Adjust **Trash Retention Days** (`7` to `365` days, default `30`).\n5. Enable **Air-Gap Mode** if running offline with local Ollama only, and confirm **Allowed Export Roles**.\n6. Click **Save Settings**. Changes apply immediately across the workspace.\n\n![Workspace Settings Dark and Responsive Viewports](images/slice5-workspace-settings-general-desktop-1440x900-dark.png)\n![Workspace Settings Tablet Landscape](images/slice5-workspace-settings-general-tablet-landscape-1024x768.png)\n![Workspace Settings Tablet Portrait](images/slice5-workspace-settings-general-tablet-portrait-768x1024.png)\n![Workspace Settings Mobile Portrait](images/slice5-workspace-settings-general-mobile-portrait-390x844.png)\n\n---\n\n## Project Studio & Personal Settings\n\n**Project Settings** (`/projects/:proj/settings`) organizes project governance into 3 top-level groups (**Standard**, **Security**, **Advanced**) across 14 focused tabs: General, Features, States & WIP, Priorities, Labels, Members & Access, Roles & Permissions, MCP Keys, Public Share, Workflow Automation, Custom Fields, AI & Agents, Trash & Retention, and Danger Zone. **Personal Settings** (`/settings/profile`) lets every user configure their display name, timezone, cropped avatar, password, Passkeys, TOTP 2FA, recovery codes, and linked SSO accounts.\n\n![Project Settings Standard General Tab](images/54-project-settings-studio.png)\n![Project Settings Priorities Tab in Desktop Light Mode](images/slice5-project-settings-priorities-desktop-1440x900-light.png)\n![Project Settings States and WIP Limits Form and Table](images/55-project-workflow-states-wip.png)\n![Project Settings WIP Limits Overview in Desktop Light Mode](images/slice5-project-settings-wip-limits-desktop-1440x900-light.png)\n![Project Settings Danger Zone Two-Stage Deletion](images/slice5-project-settings-danger-zone-desktop-1440x900-light.png)\n\n### Project Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `name` | Human-readable project display name | UTF-8 String (1 to 120 characters) | Required at creation | Scoped to workspace; surfaced in topbars and command palette |\n| `key` | Issue identifier prefix (e.g. `KAN`, `CORE`) | Uppercase ASCII alphanumeric `^[A-Z][A-Z0-9]{1,9}$` (2 to 10 chars) | Required at creation | Immutable; generates unique issue keys across all surfaces |\n| `skip_loaded_sequence_numbers` | Per-project Agent-Safe Sequence Numbering toggle | Boolean (`true` / `false`) | Inherits workspace default (`false`) | Skips distracting numbers (`13`, `69`, `88`, `404`, `420`, `666`, `1337`, `1488`) during allocation |\n| `state_name` | Name of workflow state (e.g. `In Progress`) | UTF-8 String (1 to 64 characters) | Required | Displayed on board columns, list groupings, and peek drawers |\n| `group` | Lifecycle category mapping | `\"backlog\"`, `\"unstarted\"`, `\"started\"`, `\"completed\"`, `\"cancelled\"` | Required | Drives cycle velocity metrics, burn-downs, and SLA calculations |\n| `color_hex` | Hexadecimal color accent for state badge | 7-character hex code (`^#[0-9A-Fa-f]{6}$`) | `#3B82F6` | Provides distinct visual identification across board and table views |\n| `sort_order` | Execution ordering of states across the board | Integer (0 to 1000) | `0` | Controls horizontal board lane arrangement and transition flow |\n| `is_default` | Default state assigned to newly created issues | Boolean (`true` / `false`) | `false` | Exactly one state per project can be designated default |\n| `wip_soft_limit` | Warning threshold for work-in-progress cards | Integer between 1 and 999 (or `null`) | `null` (None) | Renders subtle amber capacity warnings when column count is exceeded |\n| `wip_hard_limit` | Strict blocking limit for work-in-progress cards | Integer between 1 and 999 (or `null`) | `null` (None) | Disallows moving or creating cards into lane when limit is reached |\n| `priority_slug` | Normalized priority key (e.g. `urgent`, `high`) | Lowercase regex `^[a-z][a-z0-9_-]{0,31}$` | Required | Standardized priority value used in query filters and formula AST |\n| `priority_label` | Human-readable priority label with emoji | UTF-8 String (1 to 64 characters) | Required | Displayed on card badges, priority dropdowns, and peek rails |\n| `exclusive_group` | Mutual exclusion category for label grouping | Lowercase regex `^[a-z0-9][a-z0-9_-]{0,31}$` | `null` (Optional) | Enforces single-selection among conflicting tags (e.g. `env:prod`) |\n\n### Setting-by-Setting Technical Paragraphs (Project Settings)\n\n- **name:** Project title rendered in breadcrumbs, issue peek drawers, and workspace cards (max 120 characters).\n- **key:** Immutable uppercase prefix for ticket keys (`KAN-1`, `KAN-2`), matching `^[A-Z][A-Z0-9]{1,9}$` (2 to 10 characters).\n- **skip_loaded_sequence_numbers:** Per-project override for Agent-Safe Sequence Numbering, bypassing distracting numbers (`13`, `69`, `88`, `404`, `420`, `666`, `1337`, `1488`) and logging `SEQUENCE_SKIPPED`.\n- **state_name:** Column title (`Backlog`, `In Progress`, `In Review`, `Done`). Renaming updates active cards immediately without altering audit history.\n- **group:** Lifecycle phase (`backlog`, `unstarted`, `started`, `completed`, `cancelled`) powering cycle burn-downs, cumulative flow charts, and throughput forecasts.\n- **color_hex:** 7-character `#RRGGBB` accent color applied to column headers and state pills.\n- **sort_order:** Left-to-right column order on the Kanban board.\n- **is_default:** Initial state for newly quick-created issues (exactly one default state per project).\n- **wip_soft_limit:** Advisory WIP threshold (1 to 999) showing an amber badge when exceeded.\n- **wip_hard_limit:** Blocking WIP limit (1 to 999, `>= wip_soft_limit`) enforced at the API (`422 HARD_WIP_LIMIT_EXCEEDED`).\n- **priority_slug & priority_label:** Machine slug (`urgent`, `high`, `medium`, `low`) and human label with emoji.\n- **exclusive_group:** Optional tag group enforcing single-select mutual exclusion (picking `env:prod` automatically clears `env:staging`).\n\n### Step-by-Step Guide: Setting Project WIP Limits and Workflow States\n\n1. Open your project and select **Project Settings -> Standard -> States & WIP**.\n2. Click **Add State** (or **Edit** on an existing row) to set the **State Name**, **Lifecycle Stage** (`backlog`, `unstarted`, `started`, `completed`, `cancelled`), **Color**, and **Default** toggle.\n3. Expand **Advanced State Limits & Sorting** to set **Sort Order**, advisory **Soft WIP Limit**, and blocking **Hard WIP Limit** (`0` = unlimited).\n4. Reorder lanes with the up/down controls and save. Board columns update live across connected WebSockets.\n\n### Project General Settings and Icons\nThe **General** tab (`Standard -> General`) configures core project identity and default policies:\n- **Project Icon:** Uses `EntityIconPicker` to choose between auto-generated `letters`, semantic `emoji`, or uploaded `image` avatar (persisted under `URI-03` entity icon routes).\n- **Project Name & Description:** Display title (1 to 120 characters) and canonical UTF-8 Markdown project brief.\n- **Enable Modules & Default Modules:** Enables project modules and selects which modules auto-attach to newly created work items.\n- **Agent-Safe Sequence Numbering (`skip_loaded_sequence_numbers`):** Project-level override skipping distracting sequence numbers (`13`, `69`, `88`, `404`, `420`, `666`, `1337`, `1488`).\n- **Auto-Archive Days & Default Workflow Gate Timeout:** Optional archival window (1 to 365 days) after completion/cancellation, and project default workflow interceptor deadline (1,000 to 3,600,000 ms, or inherit agent default).\n\n### Project Feature Toggles\nThe **Features** tab (`Standard -> Features`) exposes non-destructive tri-state overrides (`Inherit (On/Off)`, `Enabled`, `Disabled`) per project without deleting existing items:\n- **Work Items (Issues):** Core issue list, issue creation, detail drawer, search, and comments remain permanently active (`issues: true`).\n- **Project Layouts:** Independently toggles **Board**, **Table**, **Calendar**, and **Timeline** layouts.\n- **Project Planning & Knowledge:** Independently toggles **Cycles**, **Modules**, **Project Stickies**, **Project Docs**, **Analytics**, and **Saved Views**.\n\n### Project Workflow States and WIP Limits\nThe **States & WIP** tab (`Standard -> States & WIP`) defines board columns and concurrency limits:\n- **State Group:** Maps each state to `backlog`, `unstarted`, `started`, `completed`, or `cancelled`.\n- **Default State:** Marks the initial column for new work items (exactly one default state per project).\n- **Sort Order & WIP Limits:** Sets horizontal column order (`sort_order`), advisory amber **Soft WIP Limit** (`wip_soft_limit`), and API-enforced **Hard WIP Limit** (`wip_hard_limit >= wip_soft_limit`, `0` = unlimited).\n\n### Project Priorities\nThe **Priorities** tab (`Standard -> Priorities`) manages custom priority tiers:\n- **Priority Slug:** Normalized lowercase key (`^[a-z][a-z0-9_-]{0,31}$`) used in filters, formulas, and MCP queries.\n- **Sort Order & Default:** Controls ranking order (`Auto (+10)`) and designates the fallback priority for new tickets.\n\n### Project Labels\nThe **Labels** tab (`Standard -> Labels`) defines color-coded tags and mutual-exclusion rules:\n- **Exclusive Group (`exclusive_group`):** Optional group tag (e.g., `env`, `tier`) enforcing single-selection per group.\n\n### Project Members and Access\nThe **Members & Access** tab (`Security -> Members & Access`) assigns Users, Groups, and Agent principals to project roles:\n- **Inspect Effective Access:** Opens the live `AccessInspectorPopover` showing direct role bindings, inherited workspace scopes, and effective capability masks.\n- **Member Role:** Assigns `MEMBER` (read & write), `PROJECT_ADMIN` (full project control), or `VIEWER` (read-only) alongside custom RBAC role labels.\n\n### Project Trash and Retention\nThe **Trash & Retention** tab (`Advanced -> Trash & Retention`) lists soft-deleted work items, cycles, modules, stickies, and docs filtered by entity kind, showing remaining retention days and 1-click **Restore**.\n\n### Project Danger Zone and Deletion\nThe **Danger Zone** tab (`Advanced -> Danger Zone`) requires two-stage confirmation (`destructive:request` + `destructive:execute`) with blast-radius counters and exact phrase matching:\n- **Move Project to Trash (Stage 1):** Soft-deletes the project and child items into Trash for the configured workspace retention period.\n- **Permanent Purge (Stage 2):** `SERVER_ADMIN`-only irreversible purge requiring fresh AAL2 step-up after Stage 1 trash placement.\n\n#### Responsive Project Settings Views (Dark, Tablet, Mobile)\n\n![Project Priorities Dark](images/slice5-project-settings-priorities-desktop-1440x900-dark.png)\n![Project Priorities Tablet Landscape](images/slice5-project-settings-priorities-tablet-landscape-1024x768.png)\n![Project Priorities Tablet Portrait](images/slice5-project-settings-priorities-tablet-portrait-768x1024.png)\n![Project Priorities Mobile Portrait](images/slice5-project-settings-priorities-mobile-portrait-390x844.png)\n![Project WIP Limits Dark](images/slice5-project-settings-wip-limits-desktop-1440x900-dark.png)\n![Project WIP Limits Tablet Landscape](images/slice5-project-settings-wip-limits-tablet-landscape-1024x768.png)\n![Project WIP Limits Tablet Portrait](images/slice5-project-settings-wip-limits-tablet-portrait-768x1024.png)\n![Project WIP Limits Mobile Portrait](images/slice5-project-settings-wip-limits-mobile-portrait-390x844.png)\n![Project Danger Zone Dark](images/slice5-project-settings-danger-zone-desktop-1440x900-dark.png)\n![Project Danger Zone Tablet Landscape](images/slice5-project-settings-danger-zone-tablet-landscape-1024x768.png)\n![Project Danger Zone Tablet Portrait](images/slice5-project-settings-danger-zone-tablet-portrait-768x1024.png)\n![Project Danger Zone Mobile Portrait](images/slice5-project-settings-danger-zone-mobile-portrait-390x844.png)\n\n---\n\n### Personal Settings\n\nOpen **Personal Settings** (`/settings/profile`) to update your display name, local timezone, cropped profile avatar, password, WebAuthn Passkeys, TOTP authenticator app, one-time recovery codes, and linked external SSO accounts.\n\n![Personal Settings Profile and Timezone Screen in Desktop Light Mode](images/slice5-personal-settings-desktop-1440x900-light.png)\n\n### Personal Settings Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `display_name` | Public user profile name displayed to colleagues | UTF-8 String (1 to 120 characters) | User's full name | Sanitized against invisible Unicode characters and control codes |\n| `timezone` | Canonical IANA timezone used for date formatting | 15 canonical timezones (e.g. `America/New_York`, `UTC`) | `UTC` | Localizes ticket creation, audit timestamps, and SLA due date displays |\n| `avatar` | User profile photograph or custom avatar | PNG, JPEG, or WebP image file (<= 2 MiB) | Default letter icon | Re-encoded server-side via Pillow; SVG uploads rejected fail-closed |\n| `current_password` | Verification of existing credentials before password update | String matching current password | Required on change | Prevents unauthorized password changes on unattended sessions |\n| `new_password` | Updated local authentication password | Min 12 chars (Min 14 for Server Admins) | User-supplied | Salted and hashed via Argon2id with server-side pepper |\n| `passkeys` | FIDO2 / WebAuthn biometric security keys | Platform (Touch ID/Hello) or Cross-Platform (YubiKey) | None enrolled | Hardware-bound cryptographic public key authentication |\n| `totp_enabled` | Time-based one-time password (RFC 6238) 2FA | 6-digit verification code from authenticator app | Disabled | Requires AAL2 step-up challenge to disable once activated |\n| `recovery_codes` | Single-use emergency account recovery backup codes | 10 alphanumeric single-use codes | Generated on 2FA setup | Stored hashed in PostgreSQL; invalidated upon individual consumption |\n| `linked_identities` | External OIDC, Google, GitHub, or LDAP accounts | Verified external provider identity claims | Primary login card | Enables single-sign-on without password storage; unlinking requires AAL2 |\n\n### Setting-by-Setting Technical Paragraphs (Personal Settings)\n\n- **display_name:** Public name rendered on comments, avatars, activity feeds, and assignees; stripped of zero-width and control characters.\n- **timezone:** Selected from 15 canonical IANA timezones (`America/New_York`, `Europe/London`, `Asia/Tokyo`, `UTC`). Timestamps stay stored as UTC in PostgreSQL and format locally in the browser.\n- **avatar:** Uploaded via `PUT /api/v1/auth/me/avatar`. Server checks MIME magic bytes, rejects SVG fail-closed, and re-encodes sanitized PNG output.\n- **current_password & new_password:** Rotating your local password via `POST /api/v1/auth/me/password` requires your current password plus 12+ characters (14+ for Server Admins) and revokes active sessions on other devices.\n- **passkeys:** Enrolls Touch ID, Face ID, Windows Hello, or hardware FIDO2 keys with **Test Key**, **Rename**, and **Remove** actions.\n- **totp_enabled & recovery_codes:** Configures RFC 6238 authenticator apps alongside 10 single-use recovery codes.\n- **linked_identities:** Connects or unlinks Google, GitHub, OIDC, or LDAP accounts (unlinking requires AAL2).\n\n### User Avatars & Profile Media\n\nUser profile pictures enforce strict client-side cropping and server-side image re-encoding:\n\n- **Supported Formats:** `image/png`, `image/jpeg`, and `image/webp`. Active SVG and scriptable formats are rejected fail-closed.\n- **Size Limit & Cropping:** Client accepts uploads up to 5 MB (5,242,880 bytes) inside `AvatarCropModal` (320x320 crop frame, 1.0x to 4.0x zoom, pointer drag, mouse wheel, keyboard arrows, pinch-to-zoom), exporting a normalized 512x512 PNG before `PUT /api/v1/auth/me/avatar` enforces the 2 MiB backend limit.\n- **Lightbox & EXIF Stripping:** `AvatarLightboxModal` inspects avatars in a 440x440 viewport up to 4.0x zoom, while the backend re-encodes uploads through Pillow to strip EXIF metadata and GPS tags.\n\n![Personal Settings Dark and Responsive Views](images/slice5-personal-settings-desktop-1440x900-dark.png)\n![Personal Settings Tablet Landscape](images/slice5-personal-settings-tablet-landscape-1024x768.png)\n![Personal Settings Tablet Portrait](images/slice5-personal-settings-tablet-portrait-768x1024.png)\n![Personal Settings Mobile Portrait](images/slice5-personal-settings-mobile-portrait-390x844.png)\n\n---\n\n## Workflow Transition Studio & Git Repo Bindings\n\nOpen **Project Settings -> Advanced -> Workflow Automation** (`/projects/:proj/settings/workflows`) to add fast column checks, attach AI QA gates, run non-destructive dry-run tests, and bind read-only Git repository mirrors.\n\n![Workflow Transition Studio Configuring Default Gate Timeout and Column Hooks](images/15-workflow-transition-studio.png)\n![Workflow Transition Studio Dry-Run Drawer Testing a Transition Hook](images/50-workflow-studio-dry-run-drawer.png)\n![Bind Read-Only Bare Git Mirror Modal](images/51-workflow-bind-git-repo-modal.png)\n\n### Workflow Transition Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `name` | Descriptive label for transition helper hook | UTF-8 String (1 to 120 characters) | Required | Displayed in pipeline lists, dry-run logs, and error explanations |\n| `from_state` | Origin workflow state of the transition rule | Valid state name or `null` (Any state) | `null` (Wildcard) | Restricts hook evaluation to specific card movements |\n| `to_state` | Destination workflow state of the transition | Valid project state name | Required | The target column being protected by the transition helper |\n| `hook_kind` | Execution engine and evaluation timing | `\"sync_validator\"`, `\"sync_mutator\"`, `\"agent_interceptor\"` | `\"sync_validator\"` | Governs execution latency and synchronous vs asynchronous processing |\n| `failure_policy` | Action taken if helper times out or rejects | `\"fail_closed\"`, `\"fail_open_warn\"` | `\"fail_closed\"` | Fail-closed guarantees invalid transitions never commit |\n| `wasm_module_sha256` | SHA-256 digest of sandboxed Wasm module | 64-character lowercase hex string | Required for Wasm | Verifies bytecode authenticity before in-process execution |\n| `agent` | Identifier of registered autonomous agent | Valid agent slug (e.g. `reality-checker`) | Required for Agent | Binds asynchronous gate to configured LLM or CLI runner harness |\n| `timeout_ms` | Maximum allowed execution time in milliseconds | Integer between 1000 and 3600000 ms (60m) | 60000 for Agent | Resolves `hook -> project -> agent -> 60000`, capped by `provider.settings.timeout_ms` (with up to 300000 ms / 5m reserved for final verdict turn) |\n| `allowed_mutable_fields` | Explicit field allowlist for mutator hooks | List of field names (`labels`, `priority`, `assignees`, `start_date`, `due_date`, `cycle`, `custom_fields.<slug>`) | `[]` (Empty) | Enforces least-privilege mutation; `state` and `description` are forbidden |\n| `repo_slug` | Identifier for project bare Git mirror | Regex `^[a-z0-9][a-z0-9-]{1,62}$` | Required | Names binding in API; bare mirror stored at `<KANBAN_REPO_MIRROR_DIR>/<workspace_id>/<binding_id>.git` |\n| `remote_url` | Upstream Git repository clone URL | HTTPS or SSH Git URL | Required | Validated against SSRF policy before initiating background fetch |\n| `default_ref` | Primary branch or ref used for agent diff inspections | Valid Git ref name (e.g. `main`, `master`) | `\"main\"` | Baseline target branch used by reality-checker audits |\n| `access_mode` | Storage access mode for repository mirror | `\"ro_vfs_mount\"`, `\"bare_git_tools\"` | `\"ro_vfs_mount\"` | Enforces read-only filesystem or git tool execution |\n| `credential` | Optional credential reference for private repository authentication | `null`, `\"workspace-pat\"`, `\"ssh-key\"` | `null` | Secure token reference stored in credentials vault |\n\n### Setting-by-Setting Technical Paragraphs (Workflow Transition Studio & Repo Bindings)\n\n- **name, from_state, to_state:** Names the rule (`qa-done-gatekeeper`) and matches moves from a specific column (or wildcard `null`) into a protected destination column (`Done`).\n- **hook_kind & failure_policy:** `sync_validator` runs fast in-process checks (<25ms); `sync_mutator` updates safe metadata fields; `agent_interceptor` runs an async AI reviewer against your read-only repo. `fail_closed` blocks incomplete moves; `fail_open_warn` logs warnings without blocking.\n- **wasm_module_sha256:** Pins the exact SHA-256 hash of compiled Wasm bytecode.\n- **agent & timeout_ms:** Selects the agent slug and timeout (`1,000` to `3,600,000` ms, default `60,000` ms, resolved `hook -> project -> agent -> 60000` and capped by provider timeout, with up to `300,000` ms / `5m` reserved for final verdict synthesis).\n- **allowed_mutable_fields:** Restricts mutators to `labels`, `priority`, `assignees`, `start_date`, `due_date`, `cycle`, and `custom_fields.<slug>` (never `state` or `description_markdown`).\n- **repo_slug, remote_url, default_ref, access_mode, credential:** Binds an HTTPS or SSH Git remote (with private-IP SSRF blocking) into `<KANBAN_REPO_MIRROR_DIR>/<workspace_id>/<binding_id>.git` for read-only inspection (`ro_vfs_mount` or `bare_git_tools`).\n\n### Step-by-Step Guide: Attaching Workflow Transition Hooks with Dry-Run\n\n1. Open `/projects/<PROJECT_KEY>/settings/workflows`.\n2. Locate your target transition (for example, `In Review -> Done`) and click **+ Add Hook**.\n3. Enter a **Hook Name**, choose **Hook Kind** (`sync_validator`, `sync_mutator`, or `agent_interceptor`), and choose **Failure Policy**.\n4. Pick the Wasm module, agent definition (with timeout between `1,000` and `3,600,000` ms), or allowed mutable fields, then save.\n5. Click **Dry-Run Against Sample Ticket** (or pick an existing issue) and click **Run Dry-Run** to verify timings and verdicts without changing database state.\n\n### Step-by-Step Guide: Binding Git Repositories\n\n1. Scroll to **Repository Bindings** on `/projects/<PROJECT_KEY>/settings/workflows` and click **+ Bind Git Repository**.\n2. Enter **Repository Identifier / Slug**, **Remote Git URL**, **Default Branch / Ref** (`main`), **Access Mode** (`Read-Only Virtual Filesystem Mount` or `Bare Git Tools`), and optional credential secret.\n3. Click **Bind Repository**, then **Refresh Mirror** to verify your initial read-only fetch completes.\n\n![Workflow Studio Dark and Responsive Views](images/slice5-workflow-studio-desktop-1440x900-dark.png)\n![Workflow Studio Tablet Landscape](images/slice5-workflow-studio-tablet-landscape-1024x768.png)\n![Workflow Studio Tablet Portrait](images/slice5-workflow-studio-tablet-portrait-768x1024.png)\n![Workflow Studio Mobile Portrait](images/slice5-workflow-studio-mobile-portrait-390x844.png)\n\n---\n\n## Custom Fields Studio & Dual-Control Escalation\n\nOpen **Project Settings -> Advanced -> Custom Fields** (`/projects/:proj/settings/custom-fields`) to add manual fields, formula badges, WebAssembly modules, or Linux-isolated scripts. Project-scoped fields work right away; requesting Workspace or Server scope triggers two-admin AAL2 sign-off.\n\n![Custom Fields Studio in Desktop Dark Mode](images/slice5-custom-fields-studio-desktop-1440x900-dark.png)\n![Custom Fields Tier A Wasm Editor](images/slice5-custom-fields-editor-tier-a-desktop-1440x900-light.png)\n![Custom Fields Structured Output Formats](images/slice5-custom-fields-structured-format-desktop-1440x900-light.png)\n![Custom Fields Two-Admin Dual-Control Escalation Approval](images/slice5-custom-fields-escalation-dual-control-desktop-1440x900-light.png)\n\n### Custom Fields Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `name` | Human-readable custom field title | String (1 to 80 characters) | Required | Displayed on ticket rails, table columns, and board badges |\n| `slug` | Unique identifier used in formulas and API queries | Lowercase alphanumeric ASCII with hyphens | Derived from name | Used in formula expressions and API JSON properties |\n| `flavor` | Execution tier and underlying calculation engine | `\"scalar\"`, `\"formula\"`, `\"wasm\"`, `\"nsjail\"` | `\"scalar\"` | Determines execution latency and Standalone mode compatibility |\n| `sandbox_tier` | Multi-tier sandbox engine used for execution | `\"scalar\"`, `\"wasm\"` (Tier A), `\"nsjail\"` (Tier B) | `\"wasm\"` | `nsjail` requires multi-container compose; fail-closed in standalone |\n| `credential_mode` | Identity token provided during script execution | `\"INVOKING_USER\"`, `\"PROJECT_ADMIN_SP\"`, `\"SERVER_ADMIN_SP\"` | `\"INVOKING_USER\"` | Elevated service principal modes require dual-control cryptographic approval |\n| `target_scope` | Maximum tenant visibility boundary of the field | `\"PROJECT\"`, `\"WORKSPACE\"`, `\"SERVER\"` | `\"PROJECT\"` | Escalation beyond `PROJECT` requires AAL2 administrative step-up |\n| `output_format` | Canonical schema used to format and render output | `\"text\"`, `\"number\"`, `\"badge\"`, `\"severity_pill\"`, `\"url\"`, `\"markdown_snippet\"`, `\"json_table\"` | `\"text\"` | Enforces strict Pydantic validation before persisting to JSONB |\n| `format_metadata` | Configuration options tailored to chosen format | JSON object matching format schema | `{}` | Governs decimal precision, color tokens, allowlists, or table headers |\n| `script_source` | Raw source code for formula or script evaluation | Python AST expression, Rust Wasm, or script | Required | Signed with SHA-256 digest upon commit; immutable against database tampering |\n| `egress_allowlist` | Allowed destination hostnames for nsjail tier | Line-delimited (`\\n`) domain list | Empty (Zero egress) | Network disabled by default via Linux kernel `CLONE_NEWNET` |\n| `approval_status` | Current dual-control escalation state | `\"PENDING\"`, `\"PENDING_SECOND_APPROVER\"`, `\"APPROVED\"`, `\"REVOKED\"` | `\"APPROVED\"` (Project) | Gated at `PENDING` when requesting Workspace or Server scope |\n| `aal2_freshness` | Maximum age of AAL2 verification for approval | Integer (Max 900 seconds / 15 minutes) | 900s | Enforces fresh multi-factor authentication on administrative step-up |\n\n### Setting-by-Setting Technical Paragraphs (Custom Fields Studio & Dual-Control Escalation)\n\n- **name & slug:** Display label (`1` to `80` characters) and derived ASCII key used in formulas and JSON payloads.\n- **flavor & sandbox_tier:** UI defaults to `\"scalar\"` (`CustomFieldDefinitionEditor.tsx`); `\"formula\"` runs Python AST math (<5ms); `\"wasm\"` runs WebAssembly via `wasmtime` (<25ms, API default); `\"nsjail\"` runs isolated container scripts (<250ms, gated in standalone mode).\n- **credential_mode & target_scope:** Defaults to `\"INVOKING_USER\"` in `\"PROJECT\"` scope. Requesting `\"PROJECT_ADMIN_SP\"`, `\"SERVER_ADMIN_SP\"`, `\"WORKSPACE\"`, or `\"SERVER\"` requires cryptographic two-admin approval.\n- **output_format & format_metadata:** Supports `text`, `number`, `badge`, `severity_pill`, `url`, `markdown_snippet`, and `json_table`.\n- **script_source & egress_allowlist:** Script contents are SHA-256 signed at commit; `nsjail` network egress is disabled unless domains are explicitly allowlisted.\n- **approval_status & aal2_freshness:** Tracks dual-control approval states requiring AAL2 verification within 900 seconds.\n\n### Step-by-Step Guide: Authoring and Requesting Dual-Control Custom Scripted Fields\n\n1. Open `/projects/<PROJECT_KEY>/settings/custom-fields` and click **+ New Field**.\n2. Enter **Name** and **Slug**, pick **Flavor** (`formula` or `wasm`), and select **Output Format**.\n3. If elevating **Target Scope** to `WORKSPACE` or `SERVER` (or selecting an elevated **Credential Mode**), review the Dual-Control warning banner.\n4. Click **Test Execute** to verify results in memory, then click **Save & Request Escalation**.\n5. A second Workspace or Server Administrator inspects the SHA-256 manifest, clicks **Approve Escalation**, and completes AAL2 verification.\n\n![Custom Fields Studio Responsive Tablet and Mobile Views](images/slice5-custom-fields-studio-tablet-landscape-1024x768.png)\n![Custom Fields Studio Tablet Portrait](images/slice5-custom-fields-studio-tablet-portrait-768x1024.png)\n![Custom Fields Studio Mobile Portrait](images/slice5-custom-fields-studio-mobile-portrait-390x844.png)\n\n---\n\n## Authentication Studio\n\nOpen **Administration -> Auth Cards** (`/admin/auth`) to configure SSO, Active Directory / LDAPS, Passkeys, TOTP 2FA, and **Workspace Settings -> Roles & Permissions** to customize RBAC roles. For step-by-step setup, see [Single Sign-On (SSO), Active Directory / LDAP, Passkeys, and 2FA](SSO-LDAP-Passkeys-and-2FA) and [Roles, Team Permissions, and Guest Access](Roles-Permissions-and-Guest-Access).\n\n![Multi-Card Authentication Login Surface in Desktop Light Mode](images/slice1-desktop-1440x900-light.png)\n\n### Authentication Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `provider_kind` | Underlying identity protocol card | `LOCAL_ADMIN`, `OAUTH2`, `OIDC`, `LDAP` | Required | Determines credential validation handshake, secret custody, and token exchange |\n| `slug` | URL-safe card identifier used in auth routes | Lowercase ASCII `^[a-z0-9][a-z0-9-]{1,46}[a-z0-9]$` (3 to 48 chars) | Required | Formats callback and login endpoints (e.g. `/api/v1/auth/oidc/{slug}/start`) |\n| `display_name` | User-facing card title rendered on `/login` screen | UTF-8 String (1 to 100 characters) | Required | Displayed directly on login buttons and cards |\n| `button_subtext` | Optional explanatory subtext beneath button | UTF-8 String (up to 200 characters) or null | None | Guides users on credential format or organizational tenant |\n| `icon_preset` | Visual icon rendered inside login card button | `key`, `shield`, `google`, `github`, `microsoft`, `ldap`, `terminal` | `key` | Provides immediate visual recognition on `/login` container |\n| `is_enabled` | Master active state toggle for the card | Boolean (`true` / `false`) | `false` | Disabled cards reject login attempts immediately with 403 FORBIDDEN |\n| `sort_rank` | Fractional rank ordering on `/login` screen | Fractional-index midpoint string (e.g. `\"V00V\"`, `\"kV0FV\"`) computed via `midpoint_rank()` | Derived | Lower ranks appear first; allows prioritizing corporate SSO over fallback admin |\n| `auto_provision_users` | Automatic local user creation on first SSO login | Boolean (`true` / `false`) | `false` | When true, new users are provisioned in workspace with default role |\n| `allowed_email_domains` | Domain allowlist for user registration and SSO | Array of domain strings (e.g. `[\"corp.example.com\"]`) | Empty list (Allow all) | Rejects unmatched email claims during OIDC and LDAP authentication |\n| `public_config` | Non-sensitive provider configuration dictionary | JSON object | `{}` | Exposes discovery URLs and client IDs without leaking secrets |\n| `secret` | Sensitive client secret or bind password | Write-only string | None | Encrypted at rest via AES-256-GCM envelope encryption (`MASTER_KEK`) |\n| `google_oauth_json` | Google Cloud Console client secret JSON | Valid JSON string (up to 32,768 characters) | None | Quick-import payload automatically parsed and verified by backend |\n\n### Active Directory and LDAPS Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `url` | Directory connection URL with scheme and host | `^(ldaps\\|ldap)://[A-Za-z0-9.-]+(:[0-9]{1,5})?$` | Required | Plaintext unencrypted LDAP rejected; requires `ldaps://` or `ldap://` with StartTLS |\n| `transport_mode` | Cryptographic transport security protocol | `ldaps` (implicit TLS on port 636), `starttls` (explicit StartTLS on port 389) | `ldaps` | Enforces TLS handshake before transmitting bind credentials |\n| `ca_cert_pem` | Custom enterprise Certificate Authority bundle | PEM-formatted X.509 certificate string (max 64 KiB) | None | Pins enterprise root CA; rejects untrusted self-signed certificates |\n| `spki_sha256_pins` | Subject Public Key Info SHA-256 pin hashes | Array of 64-hex SHA-256 strings (up to 4 pins) | `[]` | Cryptographically pins public key identity; prevents rogue CA issuance |\n| `service_bind_dn` | Service account Distinguished Name | LDAP DN string (up to 512 chars) or null | None | Read-only service principal used for user lookup and group searches |\n| `base_dn` | Directory search subtree root Distinguished Name | LDAP DN string (1 to 512 chars) | Required | Scopes user search to authorized organizational container (e.g. `OU=Users,DC=corp,DC=com`) |\n| `user_search_filter` | LDAP query filter for user account resolution | LDAP filter expression substituting `{username}` | `(&(objectClass=person)(uid={username}))` | Resolves login username to directory user; AD preset uses `sAMAccountName` |\n| `subject_attribute` | Attribute providing immutable user identity | ASCII attribute name (e.g. `entryUUID`, `objectGUID`) | `entryUUID` | Binds external user identity immutably across username renames |\n| `email_attribute` | Attribute containing user email address | ASCII attribute name (e.g. `mail`) | `mail` | Source of verified user email address for workspace mapping |\n| `display_name_attribute` | Attribute containing user full name | ASCII attribute name (e.g. `displayName`, `cn`) | `cn` | Displayed on user profile and activity ledger |\n| `member_of_attribute` | Attribute containing direct group memberships | ASCII attribute name (e.g. `memberOf`) | `memberOf` | Evaluated during group membership extraction and role mapping |\n| `group_dn_map` | Dictionary mapping directory group DNs to roles | JSON dictionary of `{dn: role_slug}` (up to 200 mappings) | `{}` | Automatically provisions mapped workspace and project roles upon login |\n| `access_mode` | Access restriction policy | `any_user` (all valid users), `group_restricted` (member of allowed group) | `any_user` | When restricted, users not in `user_groups` or `admin_groups` are denied entry |\n| `admin_groups` | Directory group names granting admin authority | Array of group names (up to 200 chars each) | `[]` | Grants `SERVER_ADMIN` or `WORKSPACE_ADMIN` to authenticated group members |\n| `user_groups` | Directory group names granting member authority | Array of group names (up to 200 chars each) | `[]` | Grants baseline member access when `access_mode` is `group_restricted` |\n\n### OpenID Connect (OIDC) and Google OAuth Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `issuer_url` | OIDC discovery endpoint base URL | Valid HTTPS URL | Required | Fetches `/.well-known/openid-configuration` and cryptographic JWKS keys |\n| `client_id` | OAuth application client identifier | ASCII string | Required | Identifies application to identity provider authorization server |\n| `client_secret` | OAuth application client secret | Write-only secret string | Required | Stored encrypted in PostgreSQL; never returned in REST responses |\n| `scopes` | OIDC OAuth scope parameters | Array of scope strings in API; comma-separated in drawer | `[\"openid\", \"email\", \"profile\"]` | Must include `openid` and `email` for verified claim extraction |\n| `redirect_uri` | Callback endpoint registered with IdP | Fixed format `/api/v1/auth/oidc/{slug}/callback` | Derived | Enforces strict origin matching against current deployment URL |\n| `require_email_verified` | Rejects unverified IdP email addresses | Boolean (`true`) | `true` | If `email_verified: false`, rejects authentication with 403 EMAIL_NOT_VERIFIED |\n\n### Personal Security and Multi-Factor Authentication Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `rp_name` | WebAuthn Relying Party display name | Canonical string `\ud83d\udc4dkanban` | `\ud83d\udc4dkanban` | Displayed by browser and hardware security keys during passkey prompts |\n| `rp_id` | WebAuthn Relying Party domain identifier | Strict ASCII FQDN without protocol or port | Hostname of deployment | Must match browser origin to prevent credential theft or relay attacks |\n| `totp_secret` | High-entropy base32 secret for TOTP | Base32 string (RFC 6238) | Generated on enroll | Validates 6-digit one-time codes with 30s step interval and +/- 1 drift |\n| `recovery_codes` | Backup emergency recovery codes | Array of 10 single-use high-entropy recovery codes | 10 codes | Single-use emergency codes stored as salted hashes for break-glass recovery |\n| `websudo_duration_seconds` | Duration of elevated AAL2 administrator session | Integer (seconds) | `900` (15 minutes) | Sliding window for sensitive mutations; explicit drop via `/aal2/drop` |\n| `lockout_prevention_layer` | Anti-lockout verification enforcement | `db_trigger`, `handshake_probe_15m` | Both active | Blocks disabling LOCAL_ADMIN without verified interactive admin login within 15m |\n\n### Granular RBAC Policy Builder Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `rbac_scope_tier` | Administrative scope tier of the role | `system admin`, `workspace admin`, `project admin` | `workspace admin` | Governs role hierarchy and locks lower-tier admins from editing parent roles |\n| `role_slug` | Unique lowercase identifier for custom role | Lowercase ASCII `^[a-z0-9][a-z0-9-]{1,46}[a-z0-9]$` | Required | Identifies role in database bindings and audit ledger records |\n| `role_name` | Human-readable role title | UTF-8 String (1 to 100 characters) | Required | Displayed on user management surfaces, member cards, and badges |\n| `color_hex` | UI badge accent color | 7-character hex code (e.g. `#4f46e5`) | `#6b7280` | Distinguishes role visually across member tables and peek drawers |\n| `rbac_permissions` | List of granted granular permissions | Array of permission strings from 30 canonical keys | `[]` | Evaluated with explicit DENY precedence (`effective = allow & (~deny)`) |\n\n![Custom RBAC Policy Builder in Workspace Settings](images/slice1-custom-rbac-policy-builder.png)\n\n### Setting-by-Setting Technical Paragraphs\n\n- **Authentication Cards (`provider_kind`, `slug`, `sort_rank`, `secret`, `google_oauth_json`):** Each card maps a login route (`/api/v1/auth/oidc/{slug}/start` or `/api/v1/auth/ldap/{slug}/login`), orders itself via fractional `midpoint_rank()`, and encrypts client secrets via AES-256-GCM envelope encryption (`MASTER_KEK`).\n- **LDAPS / Active Directory (`url`, `transport_mode`, `ca_cert_pem`, `spki_sha256_pins`, `group_dn_map`):** Rejects unencrypted plaintext LDAP, validates against custom CA bundles or up to 4 SHA-256 SPKI pins, and maps AD groups directly to roles.\n- **OIDC & Lockout Guard (`issuer_url`, `require_email_verified`, `lockout_prevention_layer`):** Requires verified email claims (`403 EMAIL_NOT_VERIFIED` if unverified) and blocks disabling `LOCAL_ADMIN` until an external `SERVER_ADMIN` has completed an interactive login within 15 minutes (`handshake_probe_15m`).\n\n---\n\n## AI Providers Studio\n\nOpen **Administration -> AI Providers** (`/admin/ai` or `/workspaces/:ws/settings`) to connect OpenAI, Google Gemini, or local Ollama models, set failover order, and enforce daily or monthly token budgets.\n\n![AI Providers and Token Caps Studio Listing Ollama and Gemini](images/43-admin-ai-studio-providers.png)\n![AI Providers Studio Desktop Light Overview](images/slice2-ai-studio-1440x900-light.png)\n![Register AI Provider Drawer with Write-Only API Secret Input](images/slice2-ai-provider-drawer-create.png)\n![Token Budget Modal with Unlimited Quota Option](images/slice2-ai-budget-modal-unlimited.png)\n![Token Budget Modal with Hard AI Freeze Warning](images/slice2-ai-budget-modal-freeze.png)\n\n### AI Providers Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `provider_kind` | Underlying AI runtime architecture | `gemini`, `openai`, `ollama` | Required | Governs protocol serialization, tool calling format, and streaming handlers |\n| `display_name` | Human-readable provider label | UTF-8 String (1 to 80 characters) | Required | Displayed on provider cards, failover stack, and token ledger |\n| `base_url` | Upstream API endpoint address | Valid HTTP or HTTPS URL | Provider default | Local Ollama uses `http://127.0.0.1:11434`; cloud requires HTTPS |\n| `api_key` | Secret cryptographic provider credential | String (Write-only custody) | None | Stored encrypted in PostgreSQL; zero `input[type=\"password\"]` fields in drawer DOM |\n| `model_allowlist` | Permitted model identifiers for dispatch | Array of strings (`>= 1` non-empty model IDs) | Probed list | Only allowlisted models are accessible for completion and agent execution |\n| `timeout_ms` / `cutoff_timeout_ms` | Hard ceiling on provider HTTP transactions | Integer between 1000 and 3600000 ms (60m) | 1800000 ms | Upstream requests exceeding timeout fail closed with `GATE_TIMEOUT` (up to 3600s) |\n| `temperature` | Randomness parameter for model sampling | Float between 0.0 and 2.0 | 0.7 | Low values (`0.1` to `0.3`) ensure deterministic verification gate verdicts |\n| `top_p` | Nucleus sampling probability cutoff | Float between 0.0 and 1.0 | 1.0 | Filters tail tokens; 1.0 evaluates the full cumulative distribution |\n| `max_tokens` | Maximum generation token ceiling | Integer between 1 and 128000 tokens | 4096 | Constrains generation size to avoid runaway completion loops |\n| `num_ctx` | Ollama context window token size (`provider-num-ctx-input`, `ollama` only) | Integer between 2048 and 262144 (`> max_tokens`) | 65536 | Stored in `settings.num_ctx` (or `KANBAN_OLLAMA_NUM_CTX` env); must exceed `max_tokens` |\n| `allowed_ollama_cidrs` | SSRF CIDR pinning allowlist for Ollama | List of IPv4/IPv6 CIDR networks | Auto from `base_url` | Prevents DNS rebinding/SSRF; auto-populates loopback or host `/32`/`/128` |\n| `mtls_client_cert_pem` | Client certificate for mutual TLS | Valid PEM certificate block or empty | None | Enables certificate-authenticated transport to private gateways |\n| `is_enabled` | Master active toggle for the provider | Boolean (`true` / `false`) | `true` | Disabled providers are skipped during model probing and runtime dispatch |\n| `period_kind` | Accounting duration for consumption caps | `daily` or `monthly` | `monthly` | Accounting period tier: daily or monthly (resets token consumption counter) |\n| `token_cap` | Monthly token consumption budget limit | Non-negative integer (0 to 10000000000) | 10000000000 | `0` enforces Hard AI Freeze; `10000000000` enables Unlimited Quota |\n\n### Setting-by-Setting Technical Paragraphs: AI Providers and Token Budgets\n\n- **provider_kind, base_url, api_key:** Supports `gemini`, `openai`, and `ollama`. API keys are write-only and encrypted with `MASTER_KEK`.\n- **model_allowlist & num_ctx:** Only allowlisted models can execute. For Ollama, `num_ctx` (`2,048` to `262,144`, default `65,536` via UI `provider-num-ctx-input`, `settings.num_ctx`, or `KANBAN_OLLAMA_NUM_CTX`) must strictly exceed `max_tokens`.\n- **timeout_ms & cutoff_timeout_ms:** Hard request timeout (`1,000` to `3,600,000` ms, default `1,800,000` ms). Gate timeouts resolve `hook -> project -> agent -> 60000` capped by `provider.settings.timeout_ms`.\n- **token_cap & failover order:** Setting `token_cap = 0` enforces an immediate Hard AI Freeze (`BudgetExceeded`); `PUT /api/v1/admin/ai/providers/order` controls failover priority.\n\n---\n\n## Agent Definitions Studio\n\nOpen **Administration -> Agents** (`/admin/agents` or `/projects/:proj/settings/agents`) to register AI reviewers, bind allowed MCP tools, test prompts with a 4-section trace, and customize onboarding instructions from `/llms.txt`.\n\n![Autonomous Agent Definitions Studio Cards](images/44-admin-agent-definitions.png)\n![Agent Definitions Studio Desktop Light](images/slice2-agent-studio-1440x900-light.png)\n![Agent Definitions Studio Desktop Dark](images/slice2-agent-studio-1440x900-dark.png)\n![Agent Validation Modal Showing 4-Section Trace](images/slice2-agent-validation-modal-trace.png)\n![Agent Onboarding Prompt Builder Card](images/slice2-onboarding-1440x900-light.png)\n\n### Agent Definitions Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `slug` | Unique URL-safe agent identifier | Lowercase alphanumeric ASCII with hyphens (1 to 64 chars) | Required | Used in ticket `@mentions`, API URLs, and activity logs |\n| `display_name` | Human-readable name of the agent | UTF-8 String (1 to 200 characters) | Required | Displayed on ticket assignment cards and inspection drawers |\n| `harness_kind` | Runtime execution environment | `in_app_sdk`, `cli_pipe`, `remote_runner` | `in_app_sdk` | Governs execution boundary, isolation model, and process privileges |\n| `provider_kind` | AI provider bound to the agent | `gemini`, `openai`, `ollama` | Provider default | Used when `harness_kind = in_app_sdk` to route LLM queries |\n| `model_id` | Model slug for agent reasoning | Valid model identifier string | Provider default | Controls reasoning depth and token processing speed |\n| `cli_binary_allowlist_id`| Pre-approved binary for CLI pipe harness | `agy`, `codex` | `agy` | Zero-shell execution over stdin/stdout inside hardened Linux jail |\n| `cli_args` | Command-line arguments for CLI pipe | Array of string arguments | `[\"-p\"]` | Structured arguments passed directly via `execve` (never shell) |\n| `remote_runner_pool_slug`| Target pool for remote worker dispatch | Valid pool slug identifier | `default` | Routes heavy build tasks to distributed mTLS worker nodes |\n| `repo_access_mode` | Repository filesystem access permissions | `none`, `ro_vfs_mount`, `bare_git_tools` | `none` | `ro_vfs_mount` mounts Git repo read-only; prevents code tampering |\n| `mcp_allowed_tools` | Permitted Model Context Protocol tools | Array of tool names | Basic read set | Restricts capabilities to least-privilege in-process read allowlist (`search_tickets`, `read_ticket`, `search_knowledge`, `read_doc`; external `/mcp/docs` consolidates doc tools to `search`, `create`, `update`) |\n| `system_instructions_md`| Persona prompt and operational charter | Canonical UTF-8 Markdown | `load_reality_checker_guidance()` when empty | Directs reasoning behavior and verification requirements |\n| `timeout_ms` | Maximum execution time before cancellation | Integer between 1000 and 3600000 ms (60m) | 60000 ms | Hard cutoff ceiling; uncompleted tasks fail closed safely (up to 3600s) |\n| `project_id` | Project scoping and tenancy binding | Valid UUID or null | Null (Workspace) | Enforces PostgreSQL `FORCE ROW LEVEL SECURITY` tenant isolation |\n| `agent_onboarding_prefs`| User preferences for agent onboarding | JSON object | `{}` | Stores execution mode, model strategy, and QA rigor from `/llms.txt` |\n\n### Setting-by-Setting Technical Paragraphs: Agent Definitions and Onboarding\n\n- **harness_kind (`in_app_sdk`, `cli_pipe`, `remote_runner`):** `in_app_sdk` calls your configured LLM providers; `cli_pipe` invokes allowlisted `agy` or `codex` binaries directly via `execve` (never `/bin/sh`) inside a zero-network jail; `remote_runner` dispatches to mTLS runners.\n- **repo_access_mode & mcp_allowed_tools:** Controls whether the agent sees ticket prose only (`none`) or a read-only repo (`ro_vfs_mount` / `bare_git_tools`), while locking tool visibility to an explicit allowlist.\n- **Test Validation (`:validate`):** Runs a non-destructive dry check returning `=== 1. RENDERED CONTEXT ===`, `=== 2. TOOL TRACE ===`, `=== 3. LATENCY & TOKENS ===`, and `=== 4. SCHEMA & POLICY STATUS ===`.\n\n---\n\n## Remote Runners Studio\n\nOpen **Administration -> Remote Runners** (`/admin/agent-runners`) to monitor distributed mTLS build/test runners, mint single-use 15-minute enrollment tokens, and revoke compromised or retired nodes.\n\n![Remote mTLS Runners Studio with Online Fleet Cards](images/45-admin-runner-studio.png)\n![Remote Runners Studio Desktop Light](images/slice2-runner-studio-1440x900-light.png)\n![Remote Runners Studio Desktop Dark](images/slice2-runner-studio-1440x900-dark.png)\n![Remote Runner Mint Enrollment Token Modal](images/slice2-runner-mint-token-modal.png)\n\n### Remote Runners Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `hostname` | Unique network hostname of the runner node | String (1 to 64 characters) | Required | Displayed in runner health cards and active execution telemetry |\n| `pool_slug` | Resource pool grouping for runner fleet | Lowercase ASCII slug | `default` | Allows target assignment of jobs to specialized hardware fleets |\n| `enrollment_token` | Single-use cryptographic enrollment token | Base64-encoded HMAC string | Minted on demand | Expires in 60s to 900s (max 15 min); burns upon first enrollment |\n| `client_cert_sha256_hex`| SHA-256 fingerprint of client certificate | 64-char hexadecimal string | Computed at enroll | Binds hardware identity to mTLS WebSocket connection over port :8444 |\n| `cert_expires_at` | Client certificate expiration timestamp | ISO-8601 Timestamp | 30 days from mint | Enforces periodic hardware credential rotation |\n| `status` | Current operational connectivity state | `online`, `offline`, `revoked` | `offline` | Only `online` runners receive dispatched build and verification jobs |\n| `last_heartbeat_at` | Timestamp of most recent daemon ping | ISO-8601 Timestamp or null | Null | Heartbeat frame received every 15s; missing 45s marks runner offline (`DEAD_EVICTION_S = 45.0`) |\n| `runner_cli_command` | Canonical enrollment CLI invocation | Shell command string | Auto-generated | `echo \"$TOKEN\" \\| uv run kanban-agent-runner enroll --server-url <origin> --token-stdin --pool <pool>` |\n| `state_dir_permissions` | POSIX permissions on runner daemon host | Octal mode (`0o700`, `0o600`, `0o644`) | Strict defaults | `0o700` state dir, `0o600` `client.key` & `ca.pem`, `0o644` `client.crt` |\n| `mtls_pop_challenge` | Challenge format for Proof-of-Possession | Text challenge string | Auto-generated | Syntax: `kb-runner-pop-v1:{runner_id}:{nonce}:{cert_sha256}` |\n\n### Setting-by-Setting Technical Paragraphs: Remote Runners Fleet\n\n- **enrollment_token & mtls_pop_challenge:** Single-use tokens expire in `60` to `900` seconds and enroll an unprivileged `kanban-agent-runner` daemon over port `:8444` (`/api/v1/agent-runners/ws`) using signed Proof-of-Possession (`kb-runner-pop-v1:{runner_id}:{nonce}:{cert_sha256}`).\n- **status, heartbeats, & revocation:** Runners heartbeat every 15 seconds (`DEAD_EVICTION_S = 45.0`). Revoking a runner closes its WebSocket and blocks its certificate immediately (`403 Forbidden`).\n\n---\n\n## MCP Access Studio\n\nOpen **Personal MCP Keys & Connected Apps** (`/settings/mcp`) or **Administration -> Bot API Keys** (`/admin/mcp`) to mint project-scoped MCP keys, restrict allowed IP CIDRs, copy setup snippets for Claude Code / Cursor / Codex / Antigravity / Gemini, and configure passwordless CI/CD Workload Identity Federation.\n\n![Personal MCP Keys and Connected Apps Studio](images/13-mcp-access-studio.png)\n![MCP Access Studio Mint Key Modal](images/slice3-mcp-access-studio-mint-modal.png)\n![Connect OAuth App Modal](images/slice3-connect-oauth-modal.png)\n![MCP Config Snippet Modal](images/slice3-mcp-config-snippet-modal.png)\n\n### MCP Access Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `surface_type` | Target isolated streamable endpoint | `/mcp/agent`, `/mcp/docs`, `/mcp/admin` | `/mcp/agent` | Determines tool catalog and token budget ceiling (<= 1,850 tokens for agent) |\n| `label` | Human-readable label identifying the key or client tool | String (1 to 120 characters) | None (Optional) | Surfaced in audit logs and active session inspector |\n| `owner_kind` | Identity persona bound to minted key | `personal_user`, `service_bot` | `personal_user` | Service bot keys enforce strict service account RLS boundaries |\n| `scope_tier` | Tenancy authorization scope boundary | `personal`, `project`, `workspace`, `global` | `workspace` | Restricts object graph access to specified tenant boundary |\n| `expires_in_days` | Key validity lifespan in days | `30`, `60`, `90`, `365`, `0` (Unlimited) | `60` (Studio mint) / `30` (Personal OAuth) | Expired keys reject calls with `401 UNAUTHORIZED`; Unlimited requires explicit risk confirmation |\n| `capability_mask` | Operational capability bitmask ceiling | Integer bitmask (0 to 255) | `31` (UI default) / `7` (API default) | Monotonic `CredentialBoundary` ceiling; mask 0 rejects all tools with `INSUFFICIENT_CAPABILITY` |\n| `allowed_tools` | Explicit whitelist of accessible tools | List of tool name strings | None (All tools in surface) | Restricts tool visibility and invocation to specified set |\n| `disabled_tools` | Explicit blacklist of prohibited tools | List of tool name strings | `[]` (Empty) | Blocks invocation of specified tools even if permitted by surface |\n| `allowed_cidrs` | Subnet IP allowlist for incoming MCP invocations | Comma or whitespace separated IPv4/IPv6 CIDRs | None (Allow all) | Rejects calls originating outside specified subnets with `403 FORBIDDEN_CIDR` |\n\n### Setting-by-Setting Technical Paragraphs\n\n- **`surface_type`:** Selects `/mcp/agent` (9 coding/QA tools), `/mcp/docs` (3 knowledge tools), or `/mcp/admin` (12 AAL2 admin tools).\n- **`scope_tier` & `capability_mask`:** Pins the key to `personal`, `project`, `workspace`, or `global` scope and caps capabilities (`0` deny-all, `1` read-only, `31` standard member UI default, `7` API default, `255` all).\n- **`allowed_cidrs`:** Rejects calls outside listed IPv4/IPv6 CIDR blocks with HTTP 403 `FORBIDDEN_CIDR`.\n\n![Workload OIDC Federation Studio](images/slice3-workload-oidc-studio.png)\n\n### Workload Identity Federation Settings\n\nConfigure passwordless RFC 8693 OIDC token exchange at `/settings/mcp` and `/admin/mcp` so GitHub Actions, GitLab CI, and Kubernetes pods exchange short-lived signed JWTs (`POST /oauth/token`) for ephemeral `kb_eat_*` MCP tokens without storing long-lived API keys.\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `name` | Descriptive policy identifier | String (1 to 120 characters) | Required at creation | Displayed in workload policy table and audit ledger |\n| `description` | Human-readable explanation of policy purpose | String (up to 500 characters) or None | None | Documents workload integration context and team ownership |\n| `issuer` | OpenID Connect token issuer URL (`Issuer URL`) | Strict HTTPS URL (1 to 500 characters) | Required at creation | Validates incoming JWT `iss` claim; plaintext HTTP rejected |\n| `client_id` | Expected audience claim (`Client ID / Audience`) | String (1 to 255 characters) | Required at creation | Matches incoming JWT `aud` claim to prevent token cross-use |\n| `subject_pattern` | Subject matching pattern (`Subject Pattern`) | Glob or Regex (1 to 500 characters) | Required at creation | Matches incoming JWT `sub` claim (e.g. `repo:org/repo:*`) |\n| `required_claims_json` | Exact claim match constraints | JSON Object | `{}` | Enforces additional claims (e.g. `{\"environment\": \"production\"}`) |\n| `surface` | Target streamable MCP surface (`Surface`) | `agent` or `docs` | `agent` | Determines which MCP endpoint the federated token can invoke |\n| `scopes` | Allowed OAuth privilege scopes | List of `SURFACE_SCOPES` strings | `[]` (Empty) | Bounds the granted scopes (e.g. `[\"agent:read\", \"agent:write\"]`) |\n| `allowed_project_ids` | Permitted project UUID boundaries | List of UUIDs or None | None (All accessible) | Limits workload token authority strictly to designated project IDs |\n| `allowed_cidrs` | Subnet IP allowlist for token exchange (`Allowed CIDRs`) | Comma or whitespace separated IPv4/IPv6 CIDRs | None (Allow all) | Restricts token exchange to specific runner network IP blocks |\n| `capability_mask` | Capability bitmask ceiling | Integer between 0 and 255 | 255 | Monotonic capability ceiling enforced by RLS |\n| `max_ttl_seconds` | Lifespan of issued ephemeral token (`Max TTL`) | Integer between 60 and 86400 seconds | 3600 (1 hour) | Limits exposure window of federated workload credentials |\n| `is_enabled` | Policy active toggle | Boolean (`true` / `false`) | `true` | Disabled policies immediately reject token exchange |\n\n---\n\n## OAuth 2.1 Governance Studio\n\nOpen **Administration -> OAuth 2.1 Clients** (`/admin/oauth`) to inspect, suspend, revoke, or bulk-purge OAuth 2.1 + PKCE (`S256`) client registrations and monitor RFC 8628 `/activate` terminal logins.\n\n![OAuth 2.1 and PKCE Client Governance Table](images/42-admin-oauth-governance.png)\n![OAuth Client Governance Bulk Purge Action](images/slice3-oauth-governance-bulk-purge.png)\n![OAuth Client Governance Paginated 500 Clients View](images/slice3-oauth-governance-paginated-500.png)\n![RFC 8628 Device Authorization Page at /activate](images/slice3-device-activate-page.png)\n\n### OAuth 2.1 Governance Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `client_name` | Name of the integrating client application | String (1 to 128 characters) | Required | Displayed on user authorization consent screens |\n| `client_id` | Unique OAuth client identifier | String prefixed with `client_` | Auto-generated | Public application key used during authorization code flow |\n| `client_type` | Client confidentiality tier | `public`, `confidential` | `public` | Confidential clients require client secret authentication |\n| `auth_method` | Client authentication method | `none`, `client_secret_post`, `client_secret_basic`, `private_key_jwt` | `none` for public | Governs how client verifies identity at token endpoint |\n| `redirect_uris` | Allowed callback URLs for authorization codes | List of strict HTTPS URLs (localhost allowed for dev) | Required | Exact string matching enforced; wildcards strictly forbidden |\n| `pkce_enforce` | Proof Key for Code Exchange requirement | Mandatory `S256` challenge | `true` (`S256`) | Rejects plaintext code challenges; mitigates authorization code interception |\n| `allowed_scopes` | List of privilege scopes client can request | `agent:read`, `agent:write`, `docs:read`, `docs:write`, `admin:read`, `admin:write`, `admin:destructive` | `agent:read` | Token capability bitmask cannot exceed granted scopes |\n| `access_token_ttl` | Lifetime of minted access tokens | Integer seconds (60 to 86400) | 3600 (1 hour, 900 for JWT) | Ephemeral lifetime limiting blast radius of token leakage |\n| `refresh_token_ttl` | Lifetime of rotating refresh tokens | Integer seconds (86400 to 2592000) | 2592000 (30 days) | Refresh tokens rotate upon use; reused tokens revoke family |\n| `max_state_len` | Maximum length of OAuth state parameter | 4096 characters | 4096 | Supports large serialized state payloads required by Google Gemini |\n| `status_filter` | Filter tabs for client lifecycle view | `all`, `active`, `suspended`, `revoked` | `all` | Isolates active integrations from suspended or revoked clients |\n| `device_code_charset` | RFC 8628 user code alphabet | Base20 consonants (`BCDFGHJKLMNPQRSTVWXZ`) | `BCDFGHJKLMNPQRSTVWXZ` | Excludes vowels and digits to prevent visual ambiguity |\n| `device_code_ttl` | RFC 8628 user code expiration window | Integer seconds (60 to 900 seconds) | 900 (15 minutes) | Expires pending device codes after 15 minutes |\n| `device_rate_limit_lockout` | Lockout threshold for invalid codes | 5 invalid attempts per 5-minute window | 5 attempts / 300s | Triggers 5-minute freeze (`RATE_LIMIT_EXCEEDED` HTTP 429) |\n| `device_polling_interval` | RFC 8628 CLI token poll cadence | Integer seconds (1 to 60 seconds) | 5 seconds | Governs `/oauth/token` poll rate (`slow_down` returned if faster) |\n\n### RFC 8628 `/activate` Device Flow and Bulk Purge\n\n- **Terminal Device Flow (`/activate`):** Headless CLIs request an 8-character Base20 code (`XXXX-XXXX`, expires in 15 minutes, 5-attempt rate limit) via `POST /oauth/device/authorize`. Users approve the requested surface and projects at `/activate`, and the CLI polls `/oauth/token` every 5 seconds.\n- **Bulk Purge Unused Clients:** **Purge Unused / Revoked Clients** (`POST /api/v1/admin/oauth-clients/bulk-delete`) removes stale dynamic client registrations with zero active grants or refresh tokens in one atomic database transaction.\n\n---\n\n## Standalone & Promotion Studio\n\nOpen **Administration -> System & Backups** (`/admin/standalone`) to check storage mounts, download or schedule `.kbbak` encrypted backups, run 2-stage verified restores, and export a 5-network `docker-compose.yml`. See [Self-Hosting with Docker, HTTPS Reverse Proxy, and Encrypted Backups](Self-Hosting-Docker-and-Backups) for step-by-step commands.\n\n![Standalone Status Studio Desktop Light](images/slice4-standalone-1440x900-light.png)\n![Standalone Backups and Snapshot History](images/slice4-standalone-backups-snapshot-history.png)\n\n### Standalone & Promotion Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `deployment_mode` | Current platform runtime environment | `standalone_embedded_pg`, `production_multi_container` | Detected at boot | Gates availability of `nsjail` container sandboxes and Valkey hubs |\n| `passphrase` | Secret passphrase used to derive AES-256 backup key | String (Minimum 16 characters) | User-supplied | Encrypts archive into streaming `KBKP` or snapshot `KBBAK1` format |\n| `auto_backup_enabled` | Recurring automated background snapshot toggle | Boolean (`true` / `false`) | `false` | Instructs `.kb_ops.sock` daemon to create automated snapshots |\n| `backup_interval_hours`| Frequency of automated snapshot execution | Integer between 1 and 168 hours | `24` | Governs Recovery Point Objective (RPO) and background IO scheduling |\n| `snapshot_retention_count` | Number of historical snapshot archives retained on disk | Integer between 1 and 90 | `7` | Purges older snapshots automatically while keeping latest N snapshots |\n| `confirm_overwrite` | Confirmation phrase required for destructive restore | Exact string `\"RESTORE\"` | None | Prevents accidental database erasure during snapshot restoration |\n| `backup_storage_path` | Local filesystem path where backups are stored | Directory path (`/var/lib/kanban/data/backups`) | `/var/lib/kanban/data/backups` | Isolated storage managed by `/run/postgresql/.kb_ops.sock` daemon |\n| `compose_networks` | Network isolation topology for exported compose bundle | 5 networks (`edge_net`, `app_net`, `data_net`, `sandbox_net`, `egress_llm_net`) | 5 networks | Eliminates single-network lateral movement across services |\n\n---\n\n## Migration Import Studio\n\nOpen **Administration -> Migration** (`/admin/imports`) to import projects, tickets, comments, cycles, and attachments from Plane, Jira, GitHub Issues, or Linear with zero-risk dry-run previews and automatic legacy key redirects (`JIRA-101`, `ENG-42`).\n\n![Migration Import Studio Plane Tab](images/49-admin-plane-import-studio.png)\n![Migration Import Studio Multi-Source Tabs](images/slice4-imports-multi-source-tabs.png)\n![Migration Import Studio Desktop Light](images/slice4-imports-1440x900-light.png)\n\n### Migration Import Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `workspace_slug` | Destination workspace tenant identifier | Lowercase alphanumeric ASCII with hyphens | Active workspace | Attaches imported entities to specified tenant under PostgreSQL RLS |\n| `project_key` | Destination project prefix key (e.g. `KAN`, `JIRA`) | Uppercase ASCII alphanumeric (2 to 10 chars) | Bundle default | Re-keys issues sequentially while preserving historical keys as aliases |\n| `dry_run` | Non-destructive simulation toggle | Boolean (`true` / `false`) | `false` | Calculates entity diffs inside a database savepoint without persisting |\n| `user_map` | Mapping dictionary from source users to canonical users | JSON dictionary of strings | `{}` | Binds historical authors, assignees, and commenters to active principals |\n| `export_workspace_slug` | Target workspace for generating portable bundles | Existing workspace slug | Current | Exports canonical `.tar.gz` archive containing entities, docs, and links |\n| `export_scrub` | Redacts sensitive secrets and tokens during export | Boolean (`true` / `false`) | `false` | Scrubs passwords, bearer tokens, and credentials from markdown before export |\n\n### Setting-by-Setting Technical Paragraphs\n\n- **`per_source_endpoints`:** Platform parsers at `/api/v1/admin/imports/{plane,jira,github,linear}` normalize rich text to sanitized UTF-8 CommonMark and record `issue_key_aliases` so legacy ticket URLs redirect cleanly (`HTTP 308` for browsers, `X-Kanban-Canonical-Key` header for APIs).\n- **`dry_run` & `export_scrub`:** Dry runs execute inside a PostgreSQL `SAVEPOINT` and roll back cleanly; portable exports (`POST /api/v1/admin/exports/portable`) support secret redaction via `scrub=true`.\n\n---\n\n## Admin Diagnostics & Realtime Probes Studio\n\nOpen **Administration -> Diagnostics** (`/admin/diagnostics`) for live subsystem health checks, PostgreSQL `LISTEN/NOTIFY` and WebSocket `/ws` latency probes, and container posture inspection. See [System Health Checks, Troubleshooting, and Database Integrity](System-Health-and-Troubleshooting) for full remediation steps.\n\n![Admin Diagnostics Studio Desktop Light](images/slice4-diagnostics-1440x900-light.png)\n![Admin Diagnostics Realtime Probe Active](images/slice4-diagnostics-realtime-probe-active.png)\n\n### Admin Diagnostics Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `postgresql_rls` | PostgreSQL connectivity, pool saturation, migrations, RLS | Single-head Alembic migrations, `FORCE RLS` | Continuous | Core persistence and tenant isolation; latency threshold < 15ms |\n| `realtime_hub_outbox` | Transactional outbox relay and dispatch loop | Backlog depth, lag seconds, listener status | Continuous | Event delivery to WebSocket subscribers; lag threshold < 5s |\n| `job_worker_pool` | Background asynchronous task execution engine | Active tasks, worker concurrency, DLQ depth | Continuous | Processes asynchronous jobs; dead-letter queue must equal 0 |\n| `wasm_script_sandbox` | Wasmtime AST compiler and script sandbox execution | Compiler state, memory limits, fuel budget | Continuous | Sandboxed custom fields; fuel caps prevent infinite execution loops |\n| `agent_runtime_providers`| Health and latency of active AI model providers | `openai`, `gemini`, `ollama` provider status | Continuous | Informs sparkle completions and AI gates; reports monthly budget |\n| `remote_runner_fleet` | Connected mTLS build runner nodes over port :8444 | Online runner count, heartbeat timestamp | Continuous | Distributed workload execution; heartbeats must arrive within 45s |\n| `rate_limiter` | Sliding-window rate limiter health | Backend (`memory` / `valkey`), throttle health | Continuous | Protects API endpoints from volumetric denial-of-service |\n| `realtime_pubsub_probe` | Active PostgreSQL `LISTEN/NOTIFY` latency measurement | Latency milliseconds (target < 1.0ms) | On Demand | Validates database pub/sub bus responsiveness |\n| `websocket_ws_probe` | Real WebSocket ping/pong frame roundtrip measurement | Latency milliseconds (target < 50ms) | On Demand | Validates client-to-server WebSocket bidirectional messaging |\n| `fake_env_decoy_enabled` | **Serve fake /.env to scanners** honeypot toggle (`kanban/ops/fake_env_decoy.py`) | Boolean (`true` / `false`) | `false` (`404`) | When enabled by a `SERVER_ADMIN` (AAL2), serves a rate-limited `<= 4,096`-byte synthetic `.env` using RFC 5737 / `.invalid` decoys with zero real config reads |\n\n---\n\n## Universal Object Graph Link Auditor Studio\n\nOpen **Administration -> Diagnostics -> Link Inspector & Purger** (`/admin/link-auditor`) to scan for broken or cross-workspace links across all 7 invalidity classes and purge confirmed anomalies with an immutable audit reason.\n\n![Link Auditor Studio Desktop Light](images/slice4-link-auditor-1440x900-light.png)\n![Link Auditor Integrity Scan Active](images/slice4-link-auditor-integrity-scan-active.png)\n\n### Link Auditor Studio Configuration Table\n\n| Field Name | What It Controls | Allowed Values / Format | Default | Security / Operational Impact |\n| :--- | :--- | :--- | :--- | :--- |\n| `audit_ids` | Flagged link audit record UUIDs selected for purge | List of 1 to 200 UUIDs | Mandatory in purge | Scope of destructive link deletion in single atomic transaction |\n| `reason` | Mandatory administrative justification for link purge | String (10 to 500 characters) | Mandatory in purge | Recorded in immutable activity ledger; rejects < 10 chars with 422 |\n| `status_filter` | Filter tabs for inspecting audit record lifecycle | `unpurged`, `purged`, `resolved`, `all` | `unpurged` | Isolates active anomalies from resolved historical records |\n| `reason_filter` | Filters links by formal invalidity category | All 7 `InvalidLinkReason` codes | `ALL` | Isolates specific defect patterns for forensic inspection |\n"
  },
  {
    "slug": "system-health-and-troubleshooting",
    "title": "System Health Checks, Troubleshooting, and Database Integrity",
    "category": "guide",
    "track": "Self-Hosting, SSO & Administration",
    "subtrack": "Health Checks & Diagnostics",
    "audience": "System Administrators & SREs",
    "order": 21,
    "summary": "Check PostgreSQL query latency, reverse-proxy WebSockets, background workers, and AI provider connectivity from one `/admin/diagnostics` screen, and scan or clean broken object links online with zero downtime. Built-in live probes pinpoint whether a slowdown sits in your reverse proxy, database pool, or LLM provider before your team notices.",
    "sections": [
      {
        "id": "executive-summary-and-architecture-overview",
        "title": "Executive Summary and Architecture Overview",
        "level": 2
      },
      {
        "id": "security-invariants-require-admin-aal2",
        "title": "Security Invariants (require_admin_aal2)",
        "level": 3
      },
      {
        "id": "real-time-telemetry-and-the-7-core-subsystems",
        "title": "Real-Time Telemetry and the 7 Core Subsystems",
        "level": 2
      },
      {
        "id": "subsystem-telemetry-breakdown",
        "title": "Subsystem Telemetry Breakdown",
        "level": 3
      },
      {
        "id": "active-latency-probes",
        "title": "Active Latency Probes",
        "level": 3
      },
      {
        "id": "container-and-security-posture-checks",
        "title": "Container and Security Posture Checks",
        "level": 2
      },
      {
        "id": "universal-object-graph-link-auditor-studio-adminlink-auditor",
        "title": "Universal Object Graph Link Auditor Studio (/admin/link-auditor)",
        "level": 2
      },
      {
        "id": "the-7-invalidity-classes",
        "title": "The 7 Invalidity Classes",
        "level": 3
      },
      {
        "id": "forensic-inspection-and-audited-purge",
        "title": "Forensic Inspection and Audited Purge",
        "level": 3
      },
      {
        "id": "operational-runbooks-inspections-and-remediation",
        "title": "Operational Runbooks: Inspections and Remediation",
        "level": 2
      },
      {
        "id": "runbook-1-routine-health-checks-and-latency-probing",
        "title": "Runbook 1: Routine Health Checks and Latency Probing",
        "level": 3
      },
      {
        "id": "runbook-2-scanning-and-purging-broken-object-links",
        "title": "Runbook 2: Scanning and Purging Broken Object Links",
        "level": 3
      }
    ],
    "content": "# System Health Checks, Troubleshooting, and Database Integrity\n\nCheck PostgreSQL query latency, reverse-proxy WebSockets, background workers, and AI provider connectivity from one `/admin/diagnostics` screen, and scan or clean broken object links online with zero downtime. Built-in live probes pinpoint whether a slowdown sits in your reverse proxy, database pool, or LLM provider before your team notices.\n\n---\n\n## Executive Summary and Architecture Overview\n\n**Administration -> Diagnostics** (`/admin/diagnostics` and `/admin/link-auditor`) gives platform operators real-time visibility into system health without SSHing into containers or locking production tables:\n\n1. **System Health & Live Probes (`/admin/diagnostics`):** Reports live health across 7 core operational subsystems (`postgresql_rls`, `realtime_hub_outbox`, `job_worker_pool`, `wasm_script_sandbox`, `agent_runtime_providers`, `remote_runner_fleet`, `rate_limiter`) plus formal security verification (`lemma_security`), alongside on-demand WebSocket `/ws` and PostgreSQL `LISTEN/NOTIFY` latency probes.\n2. **Broken Link Scanner & Audited Purger (`/admin/link-auditor`):** Scans `object_links` across 7 formal invalidity classes, inspects source/target snapshots in a forensic drawer, and removes confirmed defects with a mandatory written audit reason.\n\n![Unified Admin Diagnostics Studio Overview](images/26-system-settings.png)\n\n```mermaid\ngraph TD\n    UI[\"Admin Diagnostics UI (/admin/diagnostics and /admin/link-auditor)\"] --> AAL2[\"AAL2 Step-Up Gate (require_admin_aal2)\"]\n    AAL2 --> Router[\"FastAPI Diagnostics Router (/api/v1/admin/*)\"]\n    Router --> DBProbe[\"PostgreSQL Health, Migrations, and FORCE RLS Check\"]\n    Router --> RelayProbe[\"Outbox Relay Telemetry (database/outbox)\"]\n    Router --> WSProbe[\"WebSocket /ws Ping/Pong Latency Probe\"]\n    Router --> WasmProbe[\"Wasmtime and nsjail Sandbox Check\"]\n    Router --> Auditor[\"Link Auditor Scan (7 Invalidity Classes)\"]\n    Auditor --> Inspector[\"Forensic Link Inspection Drawer\"]\n    Auditor --> Purge[\"Audited Link Purge (reason >= 10 chars)\"]\n```\n\n### Security Invariants (`require_admin_aal2`)\n\nEvery route under `/api/v1/admin/diagnostics` and `/api/v1/admin/object-links:*` enforces both `Depends(require_admin_aal2)` and `Depends(require_server_admin)`. Build-time route audits (`assert_admin_routes_protected`) fail CI immediately if any admin endpoint lacks AAL2 protection, and unauthenticated requests receive RFC 7807 errors without leaking hostnames, schema versions, or CIDR blocks.\n\n![Admin Diagnostics Studio in Desktop Light Mode](images/slice4-diagnostics-1440x900-light.png)\n\n---\n\n## Real-Time Telemetry and the 7 Core Subsystems\n\nOpen `/admin/diagnostics` to inspect the **System Summary** cards (`Realtime Transport`, `Docker & Runtime`, `Configuration`, `Object Graph Links`) and the **Subsystem Operational Health (7 Subsystems)** grid.\n\n### Subsystem Telemetry Breakdown\n\n| Subsystem Key | What It Checks | Healthy Condition | When Degraded / Unhealthy | Quick Remediation |\n| :--- | :--- | :--- | :--- | :--- |\n| **`postgresql_rls`** | PostgreSQL latency, pool health, single-head Alembic migrations, `FORCE RLS` | Latency < 15ms, single Alembic head current, `FORCE RLS` verified | Missing migration or `FORCE RLS` unverified | Run `kanban-ctl db check-migrations` and `alembic upgrade head` |\n| **`realtime_hub_outbox`** | WebSocket/SSE hub state, `database/outbox/relay.py` worker, oldest pending age | Hub & relay running, `last_error` null, pending age < 15s | Relay stopped, dead-letter count > 0, or lag >= 15s | Check `outbox-relay` container logs and restart worker |\n| **`job_worker_pool`** | Periodic scheduler for backups, auto-archive, and trash purge | Scheduler running (`_running = true`) | Scheduler stopped | Inspect API/worker container logs for unhandled job errors |\n| **`wasm_script_sandbox`** | Wasmtime Tier A availability and Tier B `nsjail` status | `tier_a_wasm.available = true` (32 MiB memory cap, fuel metered) | Wasmtime unavailable | Verify container runtime integrity and custom field fuel limits |\n| **`agent_runtime_providers`** | Configured AI providers (`openai`, `gemini`, `ollama`), enabled count, air-gap flag | Providers configured and reachable within budget | Provider timeouts or air-gap blocking cloud | Check `/admin/ai` token budget cap or Ollama URL |\n| **`remote_runner_fleet`** | Connected mTLS runners over port `:8444` and heartbeat freshness | Runners online (heartbeats < 45s) | Runners offline or revoked | Mint fresh enrollment token in `/admin/agent-runners` and verify port `:8444` |\n| **`rate_limiter`** | Sliding-window rate limiter backend (`memory` or `valkey`) | Limiter active (`valkey_configured` if multi-container) | Valkey unreachable in cluster mode | Verify `VALKEY_URL` / `valkey` healthcheck in `data_net` |\n\nDiagnostics also surfaces an eighth verification card (`lemma_security`) summarizing cached QF_BV ROBDD formal security lemma proofs, delegation invariants, and RLS catalog equivalence checks.\n\n### Active Latency Probes\n\n![Admin Diagnostics Realtime WebSocket Ping Probe Active](images/slice4-diagnostics-realtime-probe-active.png)\n\n1. **WebSocket Ping (`/ws`):** Click **Run WS Ping** in the header bar. The browser opens or reuses a live `/ws` connection, sends a binary ping frame, and reports roundtrip latency in milliseconds (`WS Live (19ms)`). If `/ws` fails behind Caddy or Nginx, verify `Upgrade`/`Connection` forwarding and `KB_TRUSTED_PROXIES` + `KB_PUBLIC_ORIGIN`.\n2. **PostgreSQL `LISTEN/NOTIFY` Pub/Sub Probe (`POST /api/v1/admin/diagnostics/probes/realtime`):** Dispatches a synthetic transactional outbox event and measures database notification roundtrip time (typically `< 1.0 ms`).\n\n---\n\n## Container and Security Posture Checks\n\nThe **Docker & Runtime** and **Sanitized Configuration** tabs in `/admin/diagnostics` confirm your deployment posture at a glance:\n\n- **Non-Root Execution:** Confirms the application process runs under non-root UID `65532` (`is_non_root: true`) rather than `root`.\n- **Cgroup & Resource Limits:** Displays cgroup version (`v2`), memory limit/usage, CPU quota, and PIDs limit (`pids_current` / `pids_limit`).\n- **Sanitized Config & CSP:** Verifies `KB_PUBLIC_ORIGIN`, `KB_EXTRA_PUBLIC_ORIGINS`, `KB_TRUSTED_PROXIES`, and strict `Content-Security-Policy` headers without ever echoing API secrets, database passwords, or `MASTER_KEK`.\n- **Scanner Decoy & Dot-Segment Hardening:** Dot-prefixed paths (`/.git`, `/.DS_Store`, `/.htaccess`) always return HTTP `404` (`kanban/web_static.py`), while the optional **Serve fake /.env to scanners** toggle (`fake_env_decoy_enabled`, disabled by default) lets a `SERVER_ADMIN` (AAL2) serve a rate-limited, hermetic `<= 4,096`-byte synthetic `/.env` decoy (`kanban/ops/fake_env_decoy.py`) using RFC 5737 / `.invalid` endpoints.\n- **Liveness Endpoint (`/api/v1/healthz`):** Zero-DB liveness probe returning `{\"status\": \"ok\"}` for Docker healthchecks and load balancers.\n\n![Admin Diagnostics Studio Desktop Dark](images/slice4-diagnostics-1440x900-dark.png)\n![Admin Diagnostics Studio Tablet Landscape](images/slice4-diagnostics-1024x768-tablet-landscape.png)\n![Admin Diagnostics Studio Tablet Portrait](images/slice4-diagnostics-768x1024-tablet-portrait.png)\n![Admin Diagnostics Studio Mobile Portrait](images/slice4-diagnostics-390x844-mobile-portrait.png)\n\n---\n\n## Universal Object Graph Link Auditor Studio (`/admin/link-auditor`)\n\n\ud83d\udc4dkanban connects tickets, stickies, docs, cycles, and modules with typed `object_links`. Over time, hard-deleted external records, policy updates, or interrupted imports can leave orphaned links behind. The **Link Inspector & Purger** tab (`/admin/link-auditor`) finds and cleans those anomalies online without locking tables.\n\n![Link Inspector Overview Showing 7 Invalidity Metrics](images/46-admin-link-auditor.png)\n![Link Auditor Studio in Desktop Light Mode](images/slice4-link-auditor-1440x900-light.png)\n\n### The 7 Invalidity Classes\n\nClicking **Run Integrity Scan** (`POST /api/v1/admin/object-links:audit`) classifies every broken or policy-invalid link into seven categories:\n\n```mermaid\nflowchart TD\n    Scan[\"Integrity Audit Scan (POST /api/v1/admin/object-links:audit)\"] --> C1[\"1. DANGLING_SOURCE - Source UUID missing from PostgreSQL\"]\n    Scan --> C2[\"2. DANGLING_TARGET - Target UUID missing from PostgreSQL\"]\n    Scan --> C3[\"3. SOFT_DELETED_ENDPOINT - Endpoint soft-deleted past retention\"]\n    Scan --> C4[\"4. ARCHIVED_POLICY_VIOLATION - Active-to-archived policy mismatch\"]\n    Scan --> C5[\"5. TYPE_MATRIX_VIOLATION - Forbidden link kind between object types\"]\n    Scan --> C6[\"6. CROSS_WORKSPACE_LEAK - Cross-tenant boundary violation\"]\n    Scan --> C7[\"7. PERMISSION_SEVERED - Access severed across endpoint boundary\"]\n```\n\n1. **`DANGLING_SOURCE`:** Source object UUID no longer exists in the objects table.\n2. **`DANGLING_TARGET`:** Target object UUID does not exist in PostgreSQL.\n3. **`SOFT_DELETED_ENDPOINT`:** An endpoint was soft-deleted beyond the workspace retention window.\n4. **`ARCHIVED_POLICY_VIOLATION`:** Link joins active and archived entities against project policy.\n5. **`TYPE_MATRIX_VIOLATION`:** Link kind is outside the 16 allowed `LinkKind` types (`BLOCKS`, `BLOCKED_BY`, `RELATES_TO`, `DUPLICATES`, `PARENT_OF`, `ASSIGNED_TO`, `IN_CYCLE`, `IN_MODULE`, `PROMOTED_TO_DOC`, `VERIFIED_BY_DOC`, `DERIVED_FROM_STICKY`, `EMBEDS_OBJECT`, `GOVERNED_BY_VIEW`, `IMPLEMENTED_IN_PR`, `REFERENCED_BY_COMMIT`, `TRACKED_ON_BRANCH`).\n6. **`CROSS_WORKSPACE_LEAK`:** Link crosses disjoint workspace tenant boundaries.\n7. **`PERMISSION_SEVERED`:** Access permissions across the link endpoints were revoked.\n\n![Link Auditor Integrity Scan Complete with Zero Defects](images/slice4-link-auditor-integrity-scan-active.png)\n\n### Forensic Inspection and Audited Purge\n\nBefore removing any flagged link, click **Inspect** to review the frozen source object, target object, and link row snapshots in the slide-over drawer.\n\n![Link Auditor Forensic Inspection Drawer](images/47-admin-link-auditor-inspect-drawer.png)\n\nDeleting flagged links (`POST /api/v1/admin/object-links:purge`) requires a written **Mandatory Administrative Justification** (`reason` between `10` and `500` characters; shorter strings fail closed with HTTP 422). Every purge executes atomically, records an immutable `INVALID_OBJECT_LINK_PURGED` entry in `activity_records`, and returns `purged_count` and `activity_ids`.\n\n![Confirm Audited Link Purge Modal Requiring 10+ Character Reason](images/48-admin-link-auditor-purge-modal.png)\n\n```json\n{\n  \"audit_ids\": [\n    \"01935b62-1000-7000-8000-000000000001\",\n    \"01935b62-1000-7000-8000-000000000002\"\n  ],\n  \"reason\": \"Purging orphaned test links following cutover verification\"\n}\n```\n\n```json\n{\n  \"purged_count\": 2,\n  \"activity_ids\": [\n    \"01935b62-2000-7000-8000-000000000001\",\n    \"01935b62-2000-7000-8000-000000000002\"\n  ]\n}\n```\n\n![Link Auditor Dark and Responsive Views](images/slice4-link-auditor-1440x900-dark.png)\n![Link Auditor Tablet Landscape](images/slice4-link-auditor-1024x768-tablet-landscape.png)\n![Link Auditor Tablet Portrait](images/slice4-link-auditor-768x1024-tablet-portrait.png)\n![Link Auditor Mobile Portrait](images/slice4-link-auditor-390x844-mobile-portrait.png)\n\n---\n\n## Operational Runbooks: Inspections and Remediation\n\n### Runbook 1: Routine Health Checks and Latency Probing\n\n1. Sign in as a `SERVER_ADMIN`, navigate to `/admin/diagnostics`, and complete the AAL2 Passkey/TOTP prompt if asked.\n2. Confirm all 7 operational subsystems in **Subsystem Operational Health (7 Subsystems)** show `healthy` (`green`).\n3. Click **Run WS Ping** and **Refresh Diagnostics** to verify WebSocket RTT is `< 50 ms` and PostgreSQL latency is `< 15 ms`.\n4. Open the **Docker & Runtime** tab to confirm `Non-Root UID` execution and healthy cgroup memory headroom.\n\n### Runbook 2: Scanning and Purging Broken Object Links\n\n1. Open `/admin/link-auditor` (or click the **Link Inspector & Purger** tab inside `/admin/diagnostics`).\n2. Click **Run Integrity Scan** (`POST /api/v1/admin/object-links:audit`).\n3. Click **Inspect** on any flagged row to verify the source and target snapshots before removing it.\n4. Select the confirmed broken links, click **Purge Selected Links**, enter a justification of at least 10 characters, and click **Confirm Purge**.\n5. Re-run the scan to verify `0` unpurged defects remain.\n"
  },
  {
    "slug": "configuration-value-reference",
    "title": "Environment Variables, Docker Volumes, and Ports Reference",
    "category": "informational",
    "track": "Self-Hosting, SSO & Administration",
    "subtrack": "Environment, Volumes & Ports",
    "audience": "Self-Hosters & System Administrators",
    "order": 22,
    "summary": "Copy-paste cheat sheet of every `KB_*` and `KANBAN_*` environment variable, persistent `/var/lib/kanban/data` volume path, and container port.",
    "sections": [
      {
        "id": "minimal-production-env-template",
        "title": "Minimal Production .env Template",
        "level": 2
      },
      {
        "id": "environment-variables",
        "title": "Environment Variables",
        "level": 2
      },
      {
        "id": "persistent-docker-volumes-and-paths",
        "title": "Persistent Docker Volumes and Paths",
        "level": 2
      },
      {
        "id": "network-ports",
        "title": "Network Ports",
        "level": 2
      },
      {
        "id": "custom-field-execution-tiers",
        "title": "Custom Field Execution Tiers",
        "level": 2
      },
      {
        "id": "system-roles-and-capabilities",
        "title": "System Roles and Capabilities",
        "level": 2
      }
    ],
    "content": "# Environment Variables, Docker Volumes, and Ports Reference\n\nCopy-paste cheat sheet of every `KB_*` and `KANBAN_*` environment variable, persistent `/var/lib/kanban/data` volume path, and container port.\n\n## Minimal Production .env Template\n\n```dotenv\nKB_DOMAIN=kanban.example.com\nKB_PUBLIC_ORIGIN=https://kanban.example.com\nKB_TRUSTED_PROXIES=172.28.0.10/32,127.0.0.1/32\nKB_DATA_DIR=/var/lib/kanban/data\nKB_AIR_GAP_MODE=false\nAI_PROVIDER=gemini\nKANBAN_OLLAMA_NUM_CTX=65536\nKB_TRASH_RETENTION_DAYS=30\nKB_ENABLE_ISSUE_EXPORT=true\nKB_ENABLE_ISSUE_IMPORT=true\n```\n\n## Environment Variables\n\n| Key | Type | Default | Description |\n| :--- | :--- | :--- | :--- |\n| `KB_PUBLIC_ORIGIN` | string (origin URL) | `http://localhost:8080 (standalone) / https://kanban.example.com (prod)` | Canonical public origin for OIDC callbacks, CSP connect-src, WebSocket origin checks, and WebAuthn rp_id auto-derivation. |\n| `KB_EXTRA_PUBLIC_ORIGINS` | string (CSV or JSON array) | `(empty)` | Optional comma-separated extra authorized HTTPS origins for multi-domain SAN hosting. |\n| `KB_TRUSTED_PROXIES` | string (CSV CIDRs) | `\"\" (empty / disabled)` | Trusted reverse-proxy CIDRs permitted to supply X-Forwarded-Proto and X-Forwarded-Host headers (e.g. 172.28.0.10/32,127.0.0.1/32). |\n| `KB_WEBAUTHN_RP_ID` | string (ASCII FQDN) | `(auto-derived from KB_PUBLIC_ORIGIN)` | Optional WebAuthn Relying Party domain override. Leave unset in single-domain setups; changing invalidates existing passkeys (URI-04). |\n| `KB_DATA_DIR` | string (filesystem path) | `/var/lib/kanban/data` | Canonical persistent storage root (STOR-01) for attachments, git-mirrors, backups, imports, and secrets/keyring.json. |\n| `DATABASE_URL` | string (URL) | `postgresql://<db_user>:<db_password>@localhost:5432/kanban` | PostgreSQL connection string with UTF-8 and RLS support. |\n| `KANBAN_STANDALONE_MODE` | boolean | `false` | Single-container standalone flag. Gates nsjail sandboxes. |\n| `KANBAN_SECRET_KEY` | string (min 32 chars) | `(required)` | Cryptographic key for signing session cookies and tokens. |\n| `AI_PROVIDER` | enum (openai, gemini, ollama, custom) | `gemini` | Default active AI engine provider for sparkle completions. |\n| `RUNNER_MTLS_CERT_PATH` | string (filesystem path) | `/etc/kanban/certs/client.crt` | Client cert for outbound mTLS remote repository runners. |\n| `KANBAN_REPO_MIRROR_DIR` | string (filesystem path) | `/var/lib/kanban/data/git-mirrors` | Primary root directory for read-only project bare Git mirrors. |\n| `KANBAN_GIT_MIRRORS_DIR` | string (filesystem path) | `/var/lib/kanban/data/git-mirrors` | Fallback alias directory for bare Git mirror storage. |\n| `KANBAN_ALLOW_FILE_PROTOCOL_MIRRORS` | enum (0, 1) | `0` | Permit local file:// bare mirrors in gate worker tests (set 1 only in test harnesses). |\n| `KANBAN_OLLAMA_NUM_CTX` | integer (2048..262144) | `65536` | Default Ollama context window (num_ctx) when omitted from provider settings. |\n| `KB_AIR_GAP_MODE` | boolean | `false` | Fail-closed air-gap mode blocking cloud AI calls and external webhooks. |\n| `KB_MCP_MODE` | enum (in_process, internal_hmac) | `in_process (standalone) / internal_hmac (compose)` | MCP transport auth mode; internal_hmac signs app_net calls with role-bound HMAC and verifies OAuth JWTs via public JWKS without holding MASTER_KEK. |\n| `KANBAN_SANDBOX_ADDR` | string (host:port or unix:/path) | `script-sandbox:9050 (compose)` | Remote Tier B sandbox IPC endpoint for RemoteSandboxTierBRunner over isolated sandbox_net (fails closed with 503 SANDBOX_UNAVAILABLE). |\n| `KANBAN_DB_PASSWORD_FILE` | string (secret file path) | `/run/secrets/kanban_db_password (compose)` | Docker secret file supplying kanban_app PostgreSQL password via database/dsn.py. |\n| `KANBAN_MIGRATOR_PASSWORD_FILE` | string (secret file path) | `/run/secrets/kanban_migrator_password (compose)` | Docker secret file supplying kanban_migrator DDL password for migrations. |\n| `KANBAN_MASTER_KEK_FILE` | string (secret file path) | `/run/secrets/kanban_master_kek (compose)` | Docker secret file supplying root MASTER_KEK without cleartext env vars. |\n| `KANBAN_VALKEY_PASSWORD_FILE` | string (secret file path) | `/run/secrets/kanban_valkey_password (compose)` | Docker secret file supplying Valkey 8 ACL password on data_net. |\n\n## Persistent Docker Volumes and Paths\n\n| Contract | Container Path | Compose Volume | Env Override | Purpose |\n| :--- | :--- | :--- | :--- | :--- |\n| `STOR-01` | `/var/lib/kanban/data` | `kanban_data` | `KB_DATA_DIR` | Standalone persistent data root (embedded PG, blobs, backups, keyring). |\n| `STOR-02` | `/var/lib/kanban/data/attachments` | `attachments_data` | `KANBAN_ATTACHMENT_DIR` | Content-addressed ticket attachments, project icons, and avatars. |\n| `STOR-03` | `/var/lib/kanban/data/git-mirrors` | `git_mirrors_data` | `KANBAN_REPO_MIRROR_DIR` | Shared bare Git mirrors mounted :ro by agent-runtime for QA gates. |\n| `STOR-04` | `/var/lib/kanban/data/backups` | `backups_data` | `KB_BACKUP_DIR` | Encrypted .kbbak/.kbkp server snapshots and schedule retention files. |\n| `STOR-05` | `/var/lib/kanban/data/imports` | `imports_data` | `KANBAN_IMPORTS_DIR` | Staged Jira, Linear, GitHub, and Plane migration bundles. |\n| `STOR-06` | `/var/lib/kanban/data/secrets/keyring.json` | `kanban_data` | `KANBAN_KEYRING_FILE` | Root keyring (MASTER_KEK, KB_AUTH_PEPPER, SESSION_HMAC_KEY; mode 0600). |\n| `STOR-07` | `/run/kanban` | `(tmpfs, size=16m)` | `KB_RUN_DIR` | Ephemeral runtime setup token and local IPC sockets (never stateful). |\n| `STOR-08` | `/var/lib/kanban-runner` | `(host runner state)` | `KB_RUNNER_STATE_DIR` | Remote mTLS agent-runner daemon certificates and enrollment state. |\n\n## Network Ports\n\n| Port | Mode | Exposure | Purpose |\n| :--- | :--- | :--- | :--- |\n| `8080/tcp` | Standalone container | 127.0.0.1:8080:8080 (behind reverse proxy) | All-in-one Web UI, REST API, WebSocket /ws, SSE /sse, and /mcp/*. |\n| `80/tcp, 443/tcp+udp` | Production Compose (Caddy) | edge_net public ingress | HTTPS + HTTP/3 ingress with automatic Let's Encrypt TLS termination. |\n| `8444/tcp` | Production Compose (Caddy) | edge_net mTLS runner ingress | Mutual TLS WebSocket endpoint (/api/v1/agent-runners/ws) for runners. |\n| `8000/tcp` | Production Compose (internal) | app_net only (kanban-api, mcp-server) | Internal Uvicorn HTTP/WebSocket ports behind Caddy reverse proxy. |\n| `5432/tcp` | Production Compose (internal) | data_net only (postgres) | PostgreSQL 16 + pgvector DB tier (unreachable from edge_net/sandbox_net). |\n| `6379/tcp` | Production Compose (internal) | data_net only (valkey) | Valkey rate-limiter and pub/sub cache with ACL auth. |\n\n## Custom Field Execution Tiers\n\n| Tier | Latency Budget | Standalone Mode | Multi-Container Compose | Best Used For |\n| :--- | :--- | :--- | :--- | :--- |\n| **scalar** | <1ms | Supported | Supported | Static metadata, manual attributes, default strings. |\n| **formula** | <5ms | Supported | Supported | In-process Python AST math, date arithmetic, conditionals. |\n| **wasm** | <25ms | Supported | Supported | Compiled C, Rust, or AssemblyScript wasmtime runtime. |\n| **nsjail** | <250ms | Gated (Fail-closed) | Supported | Isolated Linux namespace sandbox container. |\n\n## System Roles and Capabilities\n\n| Role | Scope | Description |\n| :--- | :--- | :--- |\n| **SERVER_ADMIN** | Server | Full administrative authority over authentication and runners. |\n| **WORKSPACE_ADMIN** | Workspace | Workspace policy, user provisioning, and group management. |\n| **PROJECT_ADMIN** | Project | Project workflows, transition helpers, and custom fields. |\n| **MEMBER** | Project/Workspace | Create, edit, transition, and comment on work items and docs. |\n| **VIEWER** | Project/Workspace | Read-only access to work items, boards, and docs. |\n"
  },
  {
    "slug": "rest-api-and-openapi-guide",
    "title": "REST API, Webhooks, and OpenAPI Guide",
    "category": "informational",
    "track": "Security, API & Architecture",
    "subtrack": "REST API & Webhooks",
    "audience": "Integrators & Backend Developers",
    "order": 23,
    "summary": "Integrate internal dashboards, CI pipelines, and bidirectional sync bots against a self-hosted OpenAPI 3.1.0 backend that never drifts from production code. Built-in offline Swagger UI (`/api/docs`) and ReDoc (`/api/redoc`) eliminate third-party CDN dependencies, while `ETag` optimistic concurrency, scoped Bearer tokens, and structured RFC 7807 error responses prevent silent data overwrites and guesswork debugging.",
    "sections": [
      {
        "id": "overview",
        "title": "Overview",
        "level": 2
      },
      {
        "id": "documentation-and-schema-endpoints",
        "title": "Documentation and Schema Endpoints",
        "level": 2
      },
      {
        "id": "rest-api-architectural-principles",
        "title": "REST API Architectural Principles",
        "level": 2
      },
      {
        "id": "consistent-rfc-7807-error-responses",
        "title": "1. Consistent RFC 7807 Error Responses",
        "level": 3
      },
      {
        "id": "multi-factor-authenticator-assurance-level-2-aal2",
        "title": "2. Multi-Factor Authenticator Assurance Level 2 (AAL2)",
        "level": 3
      },
      {
        "id": "concurrency-protection-with-etag-and-if-match",
        "title": "3. Concurrency Protection with ETag and If-Match",
        "level": 3
      },
      {
        "id": "scoped-bearer-tokens-and-fail-closed-database-isolation",
        "title": "4. Scoped Bearer Tokens and Fail-Closed Database Isolation",
        "level": 3
      },
      {
        "id": "inbound-and-outbound-webhooks",
        "title": "Inbound and Outbound Webhooks",
        "level": 2
      },
      {
        "id": "route-module-organization",
        "title": "Route Module Organization",
        "level": 2
      },
      {
        "id": "generating-client-sdks-and-syncing-schemas",
        "title": "Generating Client SDKs and Syncing Schemas",
        "level": 2
      },
      {
        "id": "administrative-api-and-mcp-key-surfaces",
        "title": "Administrative API and MCP Key Surfaces",
        "level": 2
      }
    ],
    "content": "# REST API, Webhooks, and OpenAPI Guide\n\nIntegrate internal dashboards, CI pipelines, and bidirectional sync bots against a self-hosted OpenAPI 3.1.0 backend that never drifts from production code. Built-in offline Swagger UI (`/api/docs`) and ReDoc (`/api/redoc`) eliminate third-party CDN dependencies, while `ETag` optimistic concurrency, scoped Bearer tokens, and structured RFC 7807 error responses prevent silent data overwrites and guesswork debugging.\n\n---\n\n## Overview\n\nSoftware projects that manually maintain static wiki pages for hundreds of REST endpoints suffer from documentation drift: code evolves, parameters change, and static docs fall behind.\n\n\ud83d\udc4dkanban uses an **In-Code OpenAPI Single Source of Truth** architecture:\n- All REST endpoints declare Pydantic models, FastAPI docstrings, summaries, response schemas, and parameter constraints directly in Python source (`kanban/api/v1/*.py`).\n- The canonical OpenAPI 3.1.0 specification is generated automatically by FastAPI at `/api/openapi.json` (with `/openapi.json` redirecting HTTP `307`) and exported in-repo at `kanban/web/openapi.json` (`332` paths, `439` operations, `469` schemas, regenerated via `python -m kanban.tools.export_openapi kanban/web/openapi.json`).\n- Interactive documentation is served directly from the application server at `/api/docs` (offline Swagger UI with local `/api/docs/docs.css` and zero external CDNs) and `/api/redoc` (ReDoc).\n- The React frontend generates its strictly typed TypeScript SDK directly from the exported schema (`pnpm --dir kanban/web run gen:api` producing `kanban/web/src/api/schema.gen.ts`).\n\n```mermaid\nflowchart LR\n    subgraph Backend[\"FastAPI Backend Source\"]\n        Pydantic[\"Pydantic Schemas and Field Validators\"]\n        Routes[\"332 FastAPI Paths - kanban/api/v1/*.py\"]\n    end\n\n    subgraph SchemaGen[\"Canonical OpenAPI Export\"]\n        OpenAPI[\"OpenAPI 3.1.0 JSON - /api/openapi.json\"]\n    end\n\n    subgraph Frontend[\"TypeScript Client and UI\"]\n        TSGen[\"openapi-typescript - pnpm run gen:api\"]\n        SDK[\"Type-Safe Client SDK - src/api/schema.gen.ts\"]\n        UI[\"React 19 SPA - Board, Drawer, Studios\"]\n    end\n\n    Pydantic --> Routes\n    Routes -->|\"Automatic Introspection\"| OpenAPI\n    OpenAPI -->|\"Code Generation\"| TSGen\n    TSGen --> SDK\n    SDK --> UI\n```\n\n---\n\n## Documentation and Schema Endpoints\n\nWhen running \ud83d\udc4dkanban in either standalone mode or multi-container production mode, developers and integrators can inspect live API contracts at:\n\n| Endpoint / File | Interface | Purpose |\n| :--- | :--- | :--- |\n| **`/api/docs`** | Swagger UI | Interactive API explorer served with local `/api/docs/docs.css`, strict CSP headers, and zero external CDNs. |\n| **`/api/redoc`** | ReDoc | Responsive endpoint and schema reference rendered directly from the app server. |\n| **`/api/openapi.json`** | Raw OpenAPI 3.1.0 JSON | Machine-readable FastAPI schema (`332` paths, `439` operations, `469` schemas). |\n| **`/openapi.json`** | HTTP `307` Redirect | Redirects `GET` and `HEAD` requests to `/api/openapi.json`. |\n| **`kanban/web/openapi.json`** | In-Repo JSON Snapshot | Version-controlled OpenAPI specification validated in CI. |\n| **`kanban/web/src/api/schema.gen.ts`** | Generated TypeScript SDK | Strictly typed request parameters, payloads, and response schemas. |\n| **`kanban/api/v1/*.py`** | In-Code Python Source | Authoritative FastAPI route docstrings, tags, and Pydantic `Field` constraints. |\n\n---\n\n## REST API Architectural Principles\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor Client as Client / Agent\n    participant FastAPI as FastAPI Router\n    participant Auth as Auth and AAL2 Dependency\n    participant DB as PostgreSQL (FORCE RLS)\n    participant San as Markdown Sanitizer\n\n    Client->>FastAPI: HTTP PATCH /api/v1/issues/{id} (If-Match: ETag)\n    FastAPI->>Auth: Validate Session / Bearer Token and AAL2 Level\n    alt Invalid Auth or Missing AAL2\n        Auth-->>Client: 401 Unauthorized / 403 Forbidden (RFC 7807)\n    else Authenticated\n        Auth->>DB: BEGIN TX and SET LOCAL app.current_principal_id = :id\n        FastAPI->>DB: Check ETag and Select Row under FORCE RLS\n        alt ETag Mismatch (Lost Update Detected)\n            FastAPI-->>Client: 412 Precondition Failed\n        else ETag Matched\n            FastAPI->>San: Sanitize Hostile Unicode and HTML\n            San-->>FastAPI: Clean Canonical Markdown\n            FastAPI->>DB: UPDATE issue and Append Activity Ledger\n            DB-->>FastAPI: Commit TX\n            FastAPI-->>Client: 200 OK (New ETag, Sanitized Payload)\n        end\n    end\n```\n\nEvery REST endpoint in \ud83d\udc4dkanban enforces four architectural invariants:\n\n### 1. Consistent RFC 7807 Error Responses\nAll error responses return structured `application/problem+json` documents (`kanban/api/problems.py`) with a stable machine-readable `code`, correlating `request_id` (`x-request-id` header), and direct troubleshooting metadata (`doc_href`, `help_summary`):\n\n```json\n{\n  \"type\": \"urn:kanban:problem:LOCKOUT_PREVENTED\",\n  \"title\": \"Lockout Prevented\",\n  \"status\": 409,\n  \"code\": \"LOCKOUT_PREVENTED\",\n  \"detail\": \"Cannot disable the sole remaining active admin authentication card.\",\n  \"request_id\": \"req_01932e6b7341789abc01123456789abc\",\n  \"doc_href\": \"/docs/multi-card-authentication-studio#lockout-prevention\",\n  \"help_summary\": \"Cannot disable or delete the last active administrator authentication card.\"\n}\n```\n\n### 2. Multi-Factor Authenticator Assurance Level 2 (AAL2)\nEvery route under `/api/v1/admin/*` enforces multi-factor verification at the FastAPI dependency layer:\n\n```python\n@router.post(\n    \"/admin/auth/cards/{card_id}/reorder\",\n    dependencies=[Depends(require_admin_aal2)],\n    summary=\"Reorder Authentication Cards\",\n    description=\"Updates sort rank of an authentication card. Enforces AAL2 admin session.\"\n)\nasync def reorder_auth_card(...): ...\n```\n\nAutomated security contract tests execute `assert_admin_routes_protected`, failing CI if any route under `/api/v1/admin/*` omits `Depends(require_admin_aal2)`.\n\n### 3. Concurrency Protection with ETag and `If-Match`\nTo prevent lost updates when engineers or AI agents edit the same ticket concurrently:\n- Read endpoints return an `ETag` header derived from the object version.\n- Mutation endpoints (`PATCH /api/v1/issues/{id}`, `PUT /api/v1/docs/{id}`) accept an `If-Match` header.\n- If the stored database version differs from the client's `If-Match` header, the backend rejects the write with `412 Precondition Failed` (`current_etag` included in the RFC 7807 payload).\n\n### 4. Scoped Bearer Tokens and Fail-Closed Database Isolation\nIntegrations authenticate with either browser session cookies or scoped `Authorization: Bearer <token>` credentials (`kb_agt_*`, `kb_doc_*`, `kb_adm_*`, `kb_eat_*`) issued from MCP Access Studio or RFC 8693 workload exchange. Route handlers never query PostgreSQL as a superuser: each request binds `SET LOCAL app.current_principal_id` and `CredentialBoundary` context inside an explicit transaction so unprivileged `kanban_app` connections fail closed under `FORCE ROW LEVEL SECURITY`.\n\n---\n\n## Inbound and Outbound Webhooks\n\n\ud83d\udc4dkanban supports both incoming source-control webhooks and outgoing event subscriptions without exposing internal network targets:\n\n- **Inbound SCM Webhooks (`/api/v1/webhooks/git/*`):** Defined in `kanban/api/v1/webhooks_scm.py`, the inbound receiver handles GitHub (`x-github-event`, `x-github-delivery`), GitLab (`x-gitlab-event`), and Forgejo/Gitea (`x-forgejo-event`, `x-gitea-event`) payloads. It enforces a 1 MiB (`1_048_576` bytes) body limit, verifies provider signatures against envelope-encrypted secrets, rate limits by spoof-resistant client IP (`120` requests / 60s), and links referenced ticket keys (`[A-Z][A-Z0-9_]{1,15}-\\d+`) to issue provenance.\n- **Administrative Outbound Webhooks (`/api/v1/admin/webhooks`):** Managed in `kanban/api/v1/admin/webhooks.py` behind `Depends(require_admin_aal2)`, outbound subscriptions allow workspace or project-scoped event delivery. Signing secrets are sealed with `MASTER_KEK` envelope encryption, and delivery targets are resolved through `resolve_and_select_pinned_ip` to block SSRF into loopback, RFC 1918, or metadata networks.\n\n---\n\n## Route Module Organization\n\nThe `332` REST API paths (`439` operations across `469` schemas) are organized into domain modules under `kanban/api/v1/`:\n\n```\nkanban/api/v1/\n|-- auth_*.py                # Multi-card auth (cards, identities, ldap, local, mcp_keys, mfa, oidc, session, setup, webauthn)\n|-- workspaces.py            # Workspace provisioning, member invitations, workspace theme\n|-- projects.py              # Project lifecycle, custom states, member bindings, project_config.py\n|-- issues.py                # Work items, quick-create, property updates, sub-tasks, comments.py\n|-- issue_*.py               # Issue operations (archive, copy, csv, delete, move, provenance, trees, workflow, workpad)\n|-- cycles.py                # Sprint cycles, rollover automation, velocity tracking\n|-- modules.py               # Functional modules, completion tracking, feature grouping\n|-- docs.py                  # Hierarchical project documentation, ltree traversal, version diffs\n|-- stickies.py              # Digital stickies, color categorization, sticky_promo_ai.py smart promotion\n|-- custom_fields*.py        # Custom fields, custom_field_approvals.py, custom_field_execution.py\n|-- transitions.py           # Workflow transitions, workflow_hooks.py, gate evaluation\n|-- search.py                # Hybrid lexical and semantic search endpoints\n|-- media_proxy.py           # Cookieless, HMAC-signed external image proxy (GET /api/v1/media-proxy)\n|-- oauth.py                 # OAuth 2.0 / OIDC provider endpoints, PKCE, device code authorization\n|-- public_shares.py         # Scoped read-only project share tokens (shr_*)\n|-- remote_runners.py        # Distributed mTLS runner enrollment and WebSocket dispatch\n|-- repo_bindings.py         # Remote git repository bindings and runner pools\n|-- webhooks_scm.py          # Inbound GitHub, GitLab, and Forgejo/Gitea SCM webhooks\n|-- agent_definitions.py     # Agent definition catalog and validation\n|-- admin/                   # Admin-only AAL2 governance modules (Depends(require_admin_aal2))\n|   |-- auth_cards.py        # Multi-card auth administration\n|   |-- destructive.py       # Blast-radius calculations and 2-stage confirmations\n|   |-- link_auditor.py      # Universal Object Graph link audits and purge\n|   |-- webhooks.py          # Outbound webhook subscriptions and delivery logs\n|   |-- workload_identities.py # RFC 8693 OIDC workload identity policies\n|   `-- workspace_settings.py  # Workspace configuration and security controls\n`-- system*.py               # Platform summary, status, licensing, health, and CycloneDX 1.5 SBOM\n```\n\n---\n\n## Generating Client SDKs and Syncing Schemas\n\nTo update the frontend TypeScript client after modifying backend FastAPI route signatures:\n\n```bash\n# Step 1: Export latest OpenAPI JSON from the FastAPI application\npython -m kanban.tools.export_openapi kanban/web/openapi.json\n\n# Step 2: Regenerate the TypeScript SDK types\npnpm --dir kanban/web run gen:api\n\n# Step 3: Verify TypeScript compilation\npnpm --dir kanban/web run build\n```\n\nAutomated CI checks keep backend Python routes, `kanban/web/openapi.json`, and `schema.gen.ts` synchronized without manual maintenance.\n\n---\n\n## Administrative API and MCP Key Surfaces\n\nThe REST API shares its permission model with the Model Context Protocol (MCP) gateway, exposing token scoping, rotation, and live system health diagnostics in the admin interface.\n\n![Personal MCP Keys and Connected Apps studio showing Project, Workspace, and Global scope tiers](images/13-mcp-access-studio.png)\n\n![Unified Admin Diagnostics and Link Inspector Studio showing subsystem health cards](images/26-system-settings.png)\n"
  },
  {
    "slug": "database-row-level-security-and-access-model",
    "title": "How Permissions and Database Row-Level Security Work",
    "category": "architectural",
    "track": "Security, API & Architecture",
    "subtrack": "Row-Level Security & Access",
    "audience": "Security Architects & CISOs",
    "order": 24,
    "summary": "Most web applications rely on middleware `if` checks where a single forgotten filter leaks another team's tickets or documents. \ud83d\udc4dkanban enforces `FORCE ROW LEVEL SECURITY` directly inside PostgreSQL across 100% of tenant tables, so unbound database queries return zero rows, AI agent tokens are clamped by monotonic capability bitmasks, and unauthorized lookups return timing-normalized `404` responses.",
    "sections": [
      {
        "id": "overview",
        "title": "Overview",
        "level": 2
      },
      {
        "id": "authentication",
        "title": "Authentication",
        "level": 2
      },
      {
        "id": "universal-access-control-model",
        "title": "Universal Access Control Model",
        "level": 2
      },
      {
        "id": "effective-resource-access-era-evaluation",
        "title": "Effective Resource Access (ERA) Evaluation",
        "level": 3
      },
      {
        "id": "monotonic-credentialboundary-enforcement",
        "title": "Monotonic CredentialBoundary Enforcement",
        "level": 3
      },
      {
        "id": "postgresql-force-row-level-security-100-coverage",
        "title": "PostgreSQL FORCE ROW LEVEL SECURITY (100% Coverage)",
        "level": 2
      },
      {
        "id": "the-fail-closed-context-invariant",
        "title": "The Fail-Closed Context Invariant",
        "level": 3
      },
      {
        "id": "explicit-access-visibility-and-sharing-manifests",
        "title": "Explicit Access Visibility and Sharing Manifests",
        "level": 2
      },
      {
        "id": "anti-enumeration-and-timing-defense",
        "title": "Anti-Enumeration and Timing Defense",
        "level": 3
      },
      {
        "id": "explicit-credentialboundary-key-scoping-defense",
        "title": "Explicit CredentialBoundary Key Scoping Defense",
        "level": 2
      },
      {
        "id": "distributed-runner-dedicated-mtls-port-8444-and-pop-handshake",
        "title": "Distributed Runner Dedicated mTLS Port (:8444) and PoP Handshake",
        "level": 2
      },
      {
        "id": "private-only-internal-mcp-route-isolation-internalv1mcp",
        "title": "Private-Only Internal MCP Route Isolation (/internal/v1/mcp/*)",
        "level": 2
      },
      {
        "id": "stride-threat-mitigation-matrix",
        "title": "STRIDE Threat Mitigation Matrix",
        "level": 2
      },
      {
        "id": "public-project-sharing",
        "title": "Public Project Sharing",
        "level": 2
      }
    ],
    "content": "# How Permissions and Database Row-Level Security Work\n\nMost web applications rely on middleware `if` checks where a single forgotten filter leaks another team's tickets or documents. \ud83d\udc4dkanban enforces `FORCE ROW LEVEL SECURITY` directly inside PostgreSQL across 100% of tenant tables, so unbound database queries return zero rows, AI agent tokens are clamped by monotonic capability bitmasks, and unauthorized lookups return timing-normalized `404` responses.\n\n---\n\n## Overview\n\nSecurity is Priority 0 in \ud83d\udc4dkanban. Every request, query, and autonomous agent invocation is authenticated, scoped, and evaluated against database-enforced invariants rather than trusting application-layer filtering alone:\n1. **Database-Enforced PostgreSQL RLS:** `FORCE ROW LEVEL SECURITY` is enabled across 100% of tenant tables under an unprivileged `kanban_app` database role.\n2. **Fail-Closed Session Context:** Unbound database sessions return zero rows and permit zero writes.\n3. **Explicit Access Visibility:** Every ticket, doc, and sticky exposes a live sharing manifest showing who can view or edit it without enabling cross-tenant enumeration.\n4. **Agent On-Behalf-Of (OBO) Key Scoping:** Agent permissions equal the mathematical intersection of the calling user's permissions and the API key's scope constraints.\n5. **Monotonic `CredentialBoundary` Enforcement:** Enforces strict project, workspace, and global boundaries via PostgreSQL `FORCE RLS` and MCP pre-dispatch tool clamping.\n\n---\n\n## Authentication\n\nAccount passwords enforce minimum length and complexity checks (minimum 12 characters for standard users, 14 characters for Server Admins) hashed with Argon2id plus a server-side pepper (`KB_AUTH_PEPPER`). Supported sign-in cards include local passwords, WebAuthn Passkeys, TOTP two-factor authentication, LDAPS/Active Directory, and multi-card OIDC/OAuth providers. Sessions enforce monotonic idle and absolute timeout expirations.\n\n---\n\n## Universal Access Control Model\n\n\ud83d\udc4dkanban unifies human users, nested user groups, and autonomous agent service principals under a single Universal Object Graph access model.\n\n### Effective Resource Access (ERA) Evaluation\n\nAccess to any resource (`Project`, `Issue`, `Doc`, `Sticky`, `View`) is computed dynamically at request time:\n\n```mermaid\nflowchart TD\n    User[\"Principal (Human / Agent)\"] --> Inherited[\"Inherited RBAC (Workspace and Project Roles)\"]\n    User --> Direct[\"Direct Resource ACLs (Allow and Deny Masks)\"]\n    Inherited --> Combined[\"Effective User Access = (Inherited U Allow) minus Deny\"]\n    \n    subgraph AgentOBO[\"Agent On-Behalf-Of Clamping\"]\n        Combined --> Intersect{\"Intersection\"}\n        KeyScope[\"API Key Scope Constraints - Allowed surfaces, projects, tools\"] --> Intersect\n        AgentGrant[\"Explicit Agent Grant\"] --> Intersect\n        Intersect --> Effective[\"Final Effective Agent Permission\"]\n    end\n```\n\n- **Roles:** `Owner`, `Admin`, `Member`, `Guest`.\n- **Authoritative 8-Bit Capability Bitmask** (`Capability(IntFlag)`):\n  * `VIEW` (`0x01` / `1`): Read ticket summary, description, and metadata.\n  * `COMMENT` (`0x02` / `2`): Add comments to discussions and activity feeds.\n  * `EDIT` (`0x04` / `4`): Mutate scalar fields, tags, and assignments.\n  * `TRANSITION` (`0x08` / `8`): Move card state across workflow stages.\n  * `LINK` (`0x10` / `16`): Create or sever typed object links.\n  * `SHARE` (`0x20` / `32`): Modify access audience and direct object sharing.\n  * `ADMIN` (`0x40` / `64`): Manage permissions, scripted fields, and audit settings.\n  * `DELETE` (`0x80` / `128`): Soft-trash or permanently purge entities.\n  * `ALL` (`0xFF` / `255`): Full administrative capability mask.\n- **`SCOPE_CAPABILITY_MAP`:** Maps OAuth and API key scopes to capabilities:\n  * `session`: `Capability.ALL` (`0xFF`)\n  * `read`, `agent:read`, `docs:read`, `admin:read`: `Capability.VIEW` (`0x01`)\n  * `comment`: `Capability.VIEW | Capability.COMMENT` (`0x03`)\n  * `write`: `Capability.VIEW | Capability.COMMENT | Capability.EDIT | Capability.TRANSITION | Capability.LINK` (`0x1F`)\n  * `agent:write`: `Capability.VIEW | Capability.COMMENT | Capability.EDIT | Capability.TRANSITION | Capability.LINK` (`0x1F`)\n  * `docs:write`: `Capability.VIEW | Capability.COMMENT | Capability.EDIT | Capability.LINK` (`0x17`)\n  * `admin:write`: `Capability.ALL` (`0xFF`)\n- **Agent OBO Key Intersection:** When an autonomous agent acts on behalf of a user with an API key, effective permission is clamped:\n  ```text\n  AgentEffectiveAccess = UserPermissions INTERSECT KeyScopeConstraints\n  ```\n  An agent cannot escalate privileges beyond the user who minted the key, nor exceed the explicit constraints on the key itself.\n\n### Monotonic CredentialBoundary Enforcement\n\nAll issued credentials (MCP API keys, personal user tokens, and OAuth 2.1 access tokens) enforce a monotonic privilege ceiling via the `CredentialBoundary` kernel:\n\n- **Monotonic Clamping:** An issued key can only narrow privileges, never expand them. Effective token capability is computed as:\n  ```text\n  TokenEffectiveCapability = IssuerActiveCapability BITWISE-AND KeyCapabilityMask\n  ```\n- **Read-Only Scoping:** Minting a read-only token (`capability_mask = 1`, `VIEW` only) emits strictly read-only scopes (`${surface}:read`) and withholds write scopes (`${surface}:write`). Mutating payloads are rejected at the route gateway before reaching application logic.\n- **Allowed CIDRs (Optional Network Pinning):** Administrators and users can bind keys to IPv4 or IPv6 CIDR subnets (such as `192.168.1.0/24` or `2001:db8::/32`). Invocations outside the allowlist fail immediately with `403 Forbidden` (`FORBIDDEN_CIDR`).\n\n---\n\n## PostgreSQL FORCE ROW LEVEL SECURITY (100% Coverage)\n\nEvery tenant table in PostgreSQL enables and forces Row-Level Security:\n\n```sql\nALTER TABLE issues ENABLE ROW LEVEL SECURITY;\nALTER TABLE issues FORCE ROW LEVEL SECURITY;\n```\n\n### The Fail-Closed Context Invariant\n\nPostgreSQL application connections authenticate as the unprivileged database role `kanban_app`, which is stripped of `SUPERUSER` and `BYPASSRLS`. To read or mutate tenant data, the server establishes an explicit session context inside a transaction:\n\n```sql\nSET LOCAL app.current_principal_id = '01932e6b-7341-789a-bc01-123456789abc';\nSET LOCAL app.current_workspace_id = '01932e6b-7341-789a-bc01-def012345678';\n```\n\nIf any query runs without binding this transaction context, RLS policies evaluate to false: **zero rows are returned, and zero mutations succeed**.\n\n---\n\n## Explicit Access Visibility and Sharing Manifests\n\nSaaS trackers often bury sharing rules across nested admin pages, leading to accidental over-sharing. In \ud83d\udc4dkanban, every resource view exposes a sharing pill that opens the live **Effective Access** inspector:\n- **Explicit Principals:** Lists all users, groups, and autonomous agents with direct grants or explicit denies.\n- **Inherited Scope:** Displays parent project and workspace inheritance paths.\n- **Auditable Effective Mask:** Shows exact capability levels (`Admin`, `Edit`, `Comment`, `Gate`, `Explicit DENY`) for each principal.\n\n![Effective Access modal showing direct users, groups, active workflow runners, and explicit deny overrides on KAN-1](images/17-access-visibility-inspector.png)\n\n### Anti-Enumeration and Timing Defense\n\nTo prevent unauthorized actors from probing object IDs or usernames:\n- **Identical RFC 7807 `404` Responses:** Accessing an unauthorized resource returns the exact same `404 Not Found` (`NOT_FOUND`) response as a non-existent resource.\n- **25ms Timing Floor:** Resource lookups enforce a synthetic `25ms` timing floor to neutralize side-channel timing attacks that infer existence from index lookup latency.\n\n---\n\n## Explicit CredentialBoundary Key Scoping Defense\n\nAutonomous LLMs require deterministic, unbypassable boundary enforcement rather than fragile session-state heuristics. \ud83d\udc4dkanban guarantees boundary isolation through **Explicit CredentialBoundary Key Scoping**:\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor Agent as Autonomous Agent\n    participant Gateway as MCP Gateway\n    participant DB as PostgreSQL (FORCE RLS)\n    participant ProjA as Project A (Allowed Scope)\n    participant ProjB as Project B (Restricted Scope)\n\n    Note over Agent,Gateway: API Key Scoped to Project A (kb_agt_*)\n    Agent->>Gateway: read_ticket(key='PROJ-A-1')\n    Gateway->>DB: Query Ticket (RLSContext credential_boundary)\n    DB-->>Gateway: Row Verified and Delivered (HTTP 200)\n    Gateway-->>Agent: Ticket Markdown Delivered\n\n    Note over Agent: Agent attempts cross-project inspection\n    Agent->>Gateway: read_ticket(key='PROJ-B-1')\n    Gateway->>DB: Query Ticket (RLSContext credential_boundary)\n    DB-->>Gateway: RLS Filters Out Row (Zero Rows / 404 Not Found)\n    Gateway-->>Agent: 404 Not Found (Entity Not Visible)\n```\n\n![Effective Access modal displaying the inline Confirm Kill Switch banner to revoke active agent grants on KAN-1](images/18-agent-kill-switch.png)\n\nEvery MCP key declares an explicit boundary tier (`project`, `workspace`, or `global`) and an allowed capability bitmask. The backend injects `credential_boundary` directly into the PostgreSQL session via `RLSContext`, ensuring database policies (`app_credential_workspaces()`, `app_credential_projects()`) filter rows natively without stateful taint tracking.\n\n---\n\n## Distributed Runner Dedicated mTLS Port (:8444) and PoP Handshake\n\nRemote execution daemons and test runners never share general HTTP application ingress. Instead, they authenticate through a dedicated mutual TLS port:\n\n- **Dedicated Port `:8444`:** Distributed runners communicate exclusively with the orchestrator over port `:8444`, while standalone HTTP (`:8080`) or TLS reverse-proxy ingress (`:443`) serves human web traffic and REST/MCP calls. Port `:8444` requires client certificate verification on every TLS handshake.\n- **Cryptographic Proof-of-Possession (PoP):** During enrollment, the runner generates a local private key and submits a CSR with a 15-minute enrollment token. Every subsequent WebSocket connection verifies a cryptographic PoP challenge before dispatching build workloads.\n- **Hardware-Bound Certificate Rotation:** Certificates cannot be silently renewed. Rotating or revoking a runner happens under AAL2 step-up in `/admin/agent-runners`, requiring fresh enrollment.\n\n---\n\n## Private-Only Internal MCP Route Isolation (`/internal/v1/mcp/*`)\n\nInternal agent orchestration, runner dispatch, and token introspection are isolated from external ingress:\n\n- **Zero Edge Routing:** All `/internal/v1/mcp/*` endpoints bind strictly to internal container networks (`app_net`, `data_net`). Reverse proxies (`edge_net`) drop `/internal/*` request paths from external callers with `404`.\n- **Internal Service Verification:** Calls across internal MCP routes require valid internal HMAC-SHA256 service signatures (`verify_internal_service_auth`) or verified mTLS client certificates.\n\n---\n\n## STRIDE Threat Mitigation Matrix\n\nFor the complete asset inventory (`A1` to `A6`) and entry-point catalog (`E1` to `E8`), see [Network Isolation and STRIDE Threat Model](Security-Architecture-and-Threat-Model).\n\n| Threat Category | Potential Attack Vector | \ud83d\udc4dkanban Architectural Defense |\n| :--- | :--- | :--- |\n| **Spoofing** | Forged session cookies or stolen API tokens | Multi-Card AAL2 enforcement, cryptographic token binding, dedicated `:8444` mTLS PoP, and WebAuthn Passkeys. |\n| **Tampering** | Parameter manipulation or state corruption | PostgreSQL immutable audit ledger and Wasm state transition validators. |\n| **Repudiation** | Denying ticket edits or deletions | Append-only `audit_ledger` recording actor principal IDs, timestamps, and hash-chained events. |\n| **Information Disclosure** | Cross-tenant data leakage or ID enumeration | PostgreSQL `FORCE RLS` on 100% of tables, `/internal/v1/mcp/*` edge isolation, and uniform `404` anti-enumeration responses. |\n| **Denial of Service** | Deep query recursion or token exhaustion | Max 16 WebSocket connections per user, JSON depth/key caps, CIDR filtering, and MCP token budgets. |\n| **Elevation of Privilege** | Agent tool escalation or script escape | Sandboxed Wasm/nsjail execution, monotonic `CredentialBoundary` ceiling, and two-stage destructive confirmation tokens. |\n\n---\n\n## Public Project Sharing\n\nWorkspace Admins and Server Admins (with AAL2 verification) can publish scoped, read-only public share links per project under **Project Settings -> Security -> Public Share**. Each link uses a high-entropy bearer token (`shr_...`) stored with envelope encryption and bound to a per-project `VIEWER` service principal under PostgreSQL `FORCE ROW LEVEL SECURITY`.\n\n- **Role Governance:** Only Workspace Admins or Server Admins can create, edit, or rotate public share presets. Project Admins can inspect active and revoked presets, copy active links, and execute immediate 1-click **Revoke** or **Revoke All** kill switches.\n- **Default-Closed Disclosure:** Issue descriptions and static fields default ON; comments, work history, reactions, assignees/people, and attachments default OFF unless explicitly opted in per preset. Workflow gates, emails, principal UUIDs, private saved views, and scripted custom fields are never exposed.\n- **Isolated Viewer (`/share/:token`):** Anonymous viewers render inside a dedicated read-only shell that never invokes `/api/v1/auth/me`, `/api/v1/workspaces`, or `/ws`, lands on the preset's configured `default_view`, and returns an unavailable state immediately after revocation.\n"
  },
  {
    "slug": "security-architecture-and-threat-model",
    "title": "Network Isolation and STRIDE Threat Model",
    "category": "architectural",
    "track": "Security, API & Architecture",
    "subtrack": "Network & STRIDE Threat Model",
    "audience": "Security Officers & Compliance Auditors",
    "order": 25,
    "summary": "Enterprise security review boards need verifiable proof of how every network hop, secret, and subprocess is isolated before approving a self-hosted tool. This architecture reference maps \ud83d\udc4dkanban's five isolated container networks, `A1` through `A6` cryptographic asset controls, `E1` through `E8` entry-point trust boundaries, and verified STRIDE mitigations.",
    "sections": [
      {
        "id": "overview",
        "title": "Overview",
        "level": 2
      },
      {
        "id": "network-trust-boundaries-and-system-architecture",
        "title": "1. Network Trust Boundaries and System Architecture",
        "level": 2
      },
      {
        "id": "system-wide-trust-boundary-architecture",
        "title": "System-Wide Trust Boundary Architecture",
        "level": 3
      },
      {
        "id": "complete-asset-inventory-matrix-a1---a6",
        "title": "2. Complete Asset Inventory Matrix (A1 - A6)",
        "level": 2
      },
      {
        "id": "complete-entry-point-trust-boundary-catalog-e1---e8",
        "title": "3. Complete Entry Point & Trust Boundary Catalog (E1 - E8)",
        "level": 2
      },
      {
        "id": "e1---reverse-proxy-boundary",
        "title": "E1 - Reverse Proxy Boundary",
        "level": 3
      },
      {
        "id": "e2---primary-public-web-rest-asgi-application",
        "title": "E2 - Primary Public Web & REST ASGI Application",
        "level": 3
      },
      {
        "id": "e3---dedicated-internal-service-asgi-application",
        "title": "E3 - Dedicated Internal Service ASGI Application",
        "level": 3
      },
      {
        "id": "e4---realtime-multiplexers-runner-channels",
        "title": "E4 - Realtime Multiplexers & Runner Channels",
        "level": 3
      },
      {
        "id": "e5---3-surface-model-context-protocol-mcp-gateway",
        "title": "E5 - 3-Surface Model Context Protocol (MCP) Gateway",
        "level": 3
      },
      {
        "id": "e6---sandboxes-agent-harnesses",
        "title": "E6 - Sandboxes & Agent Harnesses",
        "level": 3
      },
      {
        "id": "e7---media-proxy-attachments-importersexporters",
        "title": "E7 - Media Proxy, Attachments & Importers/Exporters",
        "level": 3
      },
      {
        "id": "e8---operator-agent-clis",
        "title": "E8 - Operator & Agent CLIs",
        "level": 3
      },
      {
        "id": "comprehensive-stride-threat-mitigation-matrix",
        "title": "4. Comprehensive STRIDE Threat Mitigation Matrix",
        "level": 2
      }
    ],
    "content": "# Network Isolation and STRIDE Threat Model\n\nEnterprise security review boards need verifiable proof of how every network hop, secret, and subprocess is isolated before approving a self-hosted tool. This architecture reference maps \ud83d\udc4dkanban's five isolated container networks, `A1` through `A6` cryptographic asset controls, `E1` through `E8` entry-point trust boundaries, and verified STRIDE mitigations.\n\n---\n\n## Overview\n\nSecurity is Priority 0 in \ud83d\udc4dkanban. Rather than relying on perimeter firewalls or enterprise-only add-ons, \ud83d\udc4dkanban enforces defense-in-depth across every layer of the stack:\n1. Every input is hostile.\n2. Every external dependency is untrusted.\n3. Every component boundary fails closed.\n4. PostgreSQL Row-Level Security (`FORCE RLS`) is the authorization bedrock.\n5. Sensitive operations leave immutable forensic audit trails.\n\n---\n\n## 1. Network Trust Boundaries and System Architecture\n\nThe platform partitions execution across five distinct container network trust boundaries:\n\n```text\n[ External Wire / Browsers / Agents ]\n                 |\n                 v\n        +------------------+\n        |   1. edge_net    |  TLS 1.3 termination, CSRF validation, WebAuthn Relying Party\n        +------------------+\n                 |\n                 v (Unix socket / HTTP)\n        +------------------+\n        |   2. app_net     |  Uvicorn (UID 65532, setpriv drop), FastAPI, RLS session binding\n        +------------------+\n          |              |\n          | (Unix socket)| (nsjail CLI / IPC)\n          v              v\n+------------------+   +------------------+\n|   3. data_net    |   |  4. sandbox_net  |  Tier B nsjail containers, network-isolated,\n| PostgreSQL Unix  |   |                  |  MS_RDONLY repo mounts, secret whiteouts\n| socket, FORCE RLS|   +------------------+\n+------------------+\n          |\n          v (Outbound TLS via Outbound Secret Scrubber)\n+------------------+\n|5. egress_llm_net |  OpenAI, Gemini, Ollama API egress\n+------------------+\n```\n\n### System-Wide Trust Boundary Architecture\n\n```mermaid\nflowchart TD\n    subgraph E1[\"E1: Edge Reverse Proxy (Caddy :443 / :8444)\"]\n        Edge443[\"Public Port :443 - TLS 1.3, CSP, Rate Limits\"]\n        Edge8444[\"Dedicated Port :8444 - mTLS Runner PoP\"]\n    end\n\n    subgraph E2[\"E2: Primary Web and REST ASGI App (create_app)\"]\n        PublicAPI[\"Public and Auth Routes - /api/v1/auth, /oauth\"]\n        TenantAPI[\"Tenant REST Routes - /api/v1/issues, /docs\"]\n        AdminAPI[\"Admin Routes - /api/v1/admin/* with require_admin_aal2\"]\n    end\n\n    subgraph E3[\"E3: Dedicated Internal Service ASGI App (create_internal_app)\"]\n        InternalIntrospect[\"/internal/v1/mcp/introspect\"]\n        InternalEphemeral[\"/internal/v1/mcp/ephemeral-tokens/*\"]\n    end\n\n    subgraph E4[\"E4: Realtime Multiplexers and Runner Channels\"]\n        WebSockets[\"/ws - Max 16 conns/user, Origin Check\"]\n        SSEStream[\"/sse - Last-Event-ID, EventSource\"]\n        RunnerWS[\"/api/v1/agent-runners/ws - mTLS Hardware PoP\"]\n    end\n\n    subgraph E5[\"E5: 3-Surface MCP Gateway (create_mcp_app, 24 Tools Total)\"]\n        MCPAgent[\"/mcp/agent - 9 Execution and QA Tools\"]\n        MCPDocs[\"/mcp/docs - 3 Knowledge Tools: search, create, update\"]\n        MCPAdmin[\"/mcp/admin - 12 Tools, 2-Stage Confirmation\"]\n    end\n\n    subgraph E6[\"E6: Sandboxes and Agent Harnesses\"]\n        WasmRunner[\"TierAWasmRunner - Wasmtime Runtime\"]\n        NsjailRunner[\"TierBNsjailRunner and RemoteSandboxTierBRunner - Namespaces and sandbox_net IPC\"]\n        EgressProxy[\"TokenInjectingEgressProxy - Secret Scrubber\"]\n        PdfSanitizer[\"PDF Sanitizer Subprocess\"]\n    end\n\n    subgraph E7[\"E7: Media Proxy and Importers/Exporters\"]\n        MediaProxy[\"/api/v1/media-proxy - HMAC, DNS-Pinned SSRF Defense\"]\n        Attachments[\"/api/v1/projects/{p}/attachments - CAS Storage\"]\n        AdminMigrations[\"/api/v1/admin/imports/* and /exports/portable\"]\n    end\n\n    subgraph E8[\"E8: Operator and Agent CLIs\"]\n        KanbanCtl[\"kanban-ctl - Admin and DB Migrations\"]\n        KanbanAgent[\"kanban-agent - CLI Pipe and Workflow Harness\"]\n        LlmsCatalog[\"/llms.txt - Capability and Skills Catalog\"]\n    end\n\n    subgraph Storage[\"PostgreSQL 16 Universal Object Graph\"]\n        RLSSession[\"kanban_app - FORCE ROW LEVEL SECURITY, NOBYPASSRLS\"]\n        AuditLedger[\"Immutable Activity and Audit Ledger - Crypto-Shredded\"]\n    end\n\n    Edge443 --> PublicAPI\n    Edge443 --> TenantAPI\n    Edge443 --> AdminAPI\n    Edge443 --> WebSockets\n    Edge443 --> SSEStream\n    Edge443 --> MCPAgent\n    Edge443 --> MCPDocs\n    Edge443 --> MCPAdmin\n    Edge443 --> MediaProxy\n    Edge443 --> Attachments\n    Edge8444 --> RunnerWS\n\n    TenantAPI --> Storage\n    AdminAPI --> Storage\n    MCPAgent --> Storage\n    MCPDocs --> Storage\n    MCPAdmin --> Storage\n    InternalIntrospect --> Storage\n    InternalEphemeral --> Storage\n    WebSockets --> Storage\n\n    MCPAgent -.-> E3\n    TenantAPI -.-> WasmRunner\n    TenantAPI -.-> NsjailRunner\n    TenantAPI -.-> EgressProxy\n    Attachments -.-> PdfSanitizer\n```\n\n---\n\n## 2. Complete Asset Inventory Matrix (A1 - A6)\n\n| Asset ID | Asset Name & Code Location | Classification | Cryptographic & Storage Protection | Lifecycle & Destruction | Blast Radius Mitigation |\n| :--- | :--- | :--- | :--- | :--- | :--- |\n| **A1** | **Root Cryptographic Keyring**<br/>`kanban/security/envelope.py`<br/>`kanban/security/service_auth.py`<br/>`kanban/settings.py` | Critical System Secret | `MASTER_KEK` / `KB_MASTER_KEK_B64` loaded from env or `0600` keyring file. HKDF-SHA256 derivation for subkeys (`kanban/internal-service-auth/v1`, `media-proxy/url`). `KB_AUTH_PEPPER` for Argon2id. | Ephemeral in-process memory. Key rotation supported via key versioning (`kid`). Backup encryption keys (`KBBAK1`) separate. | Compromise of KEK allows offline decryption of wrapped DEKs; mitigated by HSM/KMS envelope wrapping, zero disk persistence of plaintext DEKs, and separate HMAC peppers. |\n| **A2** | **Envelope-Encrypted Tenant Secrets**<br/>`kanban/security/envelope.py`<br/>`database/models/auth.py` | High Tenant Secret | AES-256-GCM authenticated encryption per record using unique Data Encryption Keys (DEKs) wrapped by `MASTER_KEK`. Protects OAuth client secrets, LDAP bind passwords, AI provider keys, mTLS enrollment tokens, and webhook secrets. | Re-encrypted on key rotation. Instant crypto-shredding upon tenant workspace deletion by destroying record DEKs. | Compromise of a single DEK exposes only that specific secret record; adjacent tenant records remain encrypted under independent DEKs. |\n| **A3** | **User Authentication & AAL2 Credentials**<br/>`database/models/auth.py`<br/>`kanban/auth/guards.py`<br/>`kanban/auth/mfa/` | High Identity Asset | Passwords hashed with Argon2id (`m=64MiB`, `t=3`, `p=4`) plus server pepper. WebAuthn Passkeys with hardware COSE public keys and monotonic signature counters (`rp.name = \"\ud83d\udc4dkanban\"`, strict ASCII FQDN `rp.id`). TOTP seeds encrypted under AES-256-GCM. OAuth 2.1 authorization codes (`S256` PKCE). | Sessions expire on idle timeout or explicit logout. AAL2 elevation valid for max 900 seconds (`ADMIN_AAL2_MAX_AGE_SECONDS`). Recovery codes single-use hashed. | Account takeover bounded by mandatory AAL2 for all `/api/v1/admin/*` routes; stolen password cannot execute administrative actions without second factor. |\n| **A4** | **Scoped MCP API Keys & Ephemeral Tokens**<br/>`database/models/mcp_api_key.py`<br/>`kanban/security/boundary.py` | High Delegated Credential | Tokens hashed with SHA-256 (`token_hash`). Monotonic `Capability(IntFlag)` bitmask ceiling (`0x01`..`0xFF`), `SCOPE_CAPABILITY_MAP`, allowed project scope, tool allowlists, and optional `allowed_cidrs`. PostgreSQL `FORCE RLS` key-scoping (`app_credential_projects()`). | Short-lived ephemeral tokens (TTL <= 15m) tied to specific execution ID; instant revocation via `revoke_ephemeral_tokens_by_execution`. | Monotonic clamp ensures leaked token cannot exceed caller authority or configured CIDR/tool boundaries; explicit key scoping blocks cross-project exfiltration. |\n| **A5** | **Universal Object Graph & Tenant Content**<br/>`database/models/` (101 ORM models)<br/>`kanban/attachments/pdf.py`<br/>`kanban/security/push_protection.py` | Confidential Tenant Asset | Canonical UTF-8 Markdown only. Strict lone-surrogate rejection (`INVALID_UTF8_SURROGATE`). Pre-persistence Shannon-entropy secret push protection. Quarantined CAS attachment storage. Subprocess active-content PDF sanitizer. Lease concurrency fencing. | Soft-delete with tombstoning followed by cryptographic purge via Invalid Object Link Auditor. Workload OIDC federation. DNS-pinned SSRF transport. | Cross-tenant bleed prevented by 100% PostgreSQL `FORCE ROW LEVEL SECURITY`. Anti-enumeration timing floors (25ms) normalize unreadable vs non-existent objects. |\n| **A6** | **Authorization Graph & Forensic Audit Ledger**<br/>`database/models/audit_ledger.py`<br/>`database/session.py`<br/>`kanban/security/audit_crypto_shred.py` | Integrity & Compliance Asset | PostgreSQL Row-Level Security policies (`FORCE RLS`, `NOBYPASSRLS`). Effective Resource Access (`ERA`) cache. Append-only `audit_ledger` and `activity` streams with cryptographic event hashing and tenant-scoped crypto-shredding keys. | Immutable append-only ledger. Right-to-be-forgotten / GDPR compliance implemented via targeted DEK shredding without breaking hash continuity. | Unauthorized log modification prevented by immutable database triggers and append-only constraints; attribution guaranteed by cryptographic principal binding. |\n\n---\n\n## 3. Complete Entry Point & Trust Boundary Catalog (E1 - E8)\n\n### E1 - Reverse Proxy Boundary\n- **Code & Config:** `deploy/caddy/Caddyfile`, `kanban/web_static.py`, `kanban/ops/fake_env_decoy.py`\n- **Network Interfaces:** External TCP `:443` (HTTPS / WSS / HTTP/3), External TCP `:8444` (Dedicated Runner mTLS).\n- **Security Invariants:**\n  - TLS 1.3 mandatory with modern cipher suites.\n  - Strict Content-Security-Policy (CSP) with Trusted Types (`require-trusted-types-for 'script'; trusted-types kanban-sanitizer kanban-worker dompurify`).\n  - HSTS (`max-age=63072000; includeSubDomains`), `nosniff`, `frame-ancestors 'none'`, and `no-referrer`.\n  - Strips all client-supplied internal identity headers (`X-Client-Cert-*`, `X-KB-Service-Principal`, `X-KB-Internal-*`) on port `:443`.\n  - Drops external requests to `/internal/*` and `/api/v1/internal/*` with HTTP `404`.\n  - Caddy SPA fallback (`try_files {path} /index.html`) pairs with strict dot-segment `404` rejection in `PrecompressedSPAStaticApp` (`kanban/web_static.py`) and an opt-in, rate-limited synthetic `/.env` decoy (`kanban/ops/fake_env_decoy.py`, disabled by default and toggleable in `/admin/diagnostics`).\n  - Port `:8444` enforces mandatory mutual TLS client certificate verification (`client_auth { mode require }`) forwarding exclusively to runner endpoints.\n\n### E2 - Primary Public Web & REST ASGI Application\n- **Code & Config:** `kanban/app.py:create_app`, `kanban/api/v1/`, `kanban/auth/`\n- **Endpoints:** `332` OpenAPI 3.1 paths (`439` operations, `469` schemas) across `/api/v1/*`, `/oauth/*`, `/.well-known/*`.\n- **Security Invariants:**\n  - Explicit dependency-level authentication (`Depends(get_principal)`).\n  - Every administrative route under `/api/v1/admin/*` MUST declare `Depends(require_admin_aal2)` (`assert_admin_routes_protected`).\n  - RFC 7807 problem details returned for all errors, preventing stack trace or internal state leakage.\n  - Rate limiting enforced on authentication, media proxy, webhooks, and search endpoints.\n  - `ETag` and `If-Match` optimistic concurrency control on entity mutation endpoints.\n\n### E3 - Dedicated Internal Service ASGI Application\n- **Code & Config:** `kanban/app.py:create_internal_app`, `kanban/api/internal/`\n- **Endpoints:** `/internal/v1/mcp/introspect`, `/internal/v1/mcp/ephemeral-tokens`, `/internal/v1/mcp/ephemeral-tokens/by-execution/{id}/revoke`.\n- **Security Invariants:**\n  - Completely isolated from edge routing (zero reverse-proxy exposure; dropped with `404` at Caddy).\n  - Enforces `verify_internal_service_auth` on 100% of routes: validates `X-KB-Internal-Timestamp` (clock skew <= 300s) and `X-KB-Internal-Signature` (HMAC-SHA256 computed with HKDF-derived key `kanban/internal-service-auth/v1`).\n  - Used strictly for inter-service communication between MCP server containers and core API.\n\n### E4 - Realtime Multiplexers & Runner Channels\n- **Code & Config:** `kanban/api/ws.py`, `kanban/api/sse.py`, `kanban/api/v1/remote_runners.py`\n- **Endpoints:** `/ws`, `/api/v1/ws`, `/sse`, `/api/v1/agent-runners/ws`.\n- **Security Invariants:**\n  - `/ws` and `/sse`: Enforce origin validation against `settings.allowed_origins` and authenticated session resolution. Connection pool capped at 16 concurrent WebSockets per user (`WS_CLOSE_CONNECTION_LIMIT`). Frame size capped at 64 KiB (`WS_CLOSE_FRAME_TOO_LARGE`).\n  - `/api/v1/agent-runners/ws`: Dedicated distributed runner channel. Authenticates peer mTLS certificate fingerprint, verifies non-revoked runner registration, and executes cryptographic challenge Proof-of-Possession (PoP) before accepting runner workloads.\n\n### E5 - 3-Surface Model Context Protocol (MCP) Gateway\n- **Code & Config:** `mcp/app.py:create_mcp_app`, `mcp/protocol/handler.py`, `mcp/surfaces/`\n- **Surfaces & Endpoints (24 Tools Total):**\n  - `/mcp/agent` (and scoped sub-routes `/w/{workspace}/p/{project}`): `9` cohesive execution and QA tools (`search_tickets`, `read_ticket`, `create_ticket`, `update_ticket` including silent `workpad` & surgical snippet patching, `begin_work`, `transition_ticket`, `complete_work`, `add_comment`, `link_objects`) kept compact (~1,759 tokens, `<= 2,450` cap).\n  - `/mcp/docs` (and scoped sub-routes): `3` surgical knowledge tools (`search`, `create`, `update`).\n  - `/mcp/admin` (and scoped sub-routes): `12` intent-based administrative governance tools requiring 2-stage destructive confirmation.\n  - `/.well-known/oauth-protected-resource/*`: RFC 9728 discovery metadata.\n- **Security Invariants:**\n  - `McpAuthMiddleware`: Validates Bearer API keys and ephemeral tokens via internal HMAC introspection (`KB_MCP_MODE=internal_hmac` on `app_net`) and verifies OAuth 2.1 JWTs via public JWKS without holding `MASTER_KEK` on `mcp-server`.\n  - `CredentialBoundary`: Clamps tool availability and data access to key capability mask and allowed projects, enforced natively at both MCP dispatch and PostgreSQL `FORCE ROW LEVEL SECURITY`.\n\n### E6 - Sandboxes & Agent Harnesses\n- **Code & Config:** `kanban/sandbox/`, `agent/harnesses/`, `kanban/attachments/pdf.py`\n- **Engines:**\n  - `TierAWasmRunner` (`wasm_runner.py`): In-process Wasmtime engine executing validated WebAssembly custom field formulas and transition helpers with strict memory and instruction limits.\n  - `TierBNsjailRunner` (`nsjail_runner.py`): Local Linux user/net namespace container sandbox with zero network access, read-only mounts, and secret whiteout masks over credentials.\n  - `RemoteSandboxTierBRunner` (`kanban/sandbox/remote_client.py`): Multi-container Tier B IPC client over `internal: true` `sandbox_net` (`KANBAN_SANDBOX_ADDR`) using bounded length-prefixed JSON frames (`65,536`-byte stdout cap) and failing closed with HTTP `503 SANDBOX_UNAVAILABLE`.\n  - `TokenInjectingEgressProxy` (`egress_proxy.py`): Managed HTTP outbound proxy injecting ephemeral secrets for third-party tools while scrubbing credentials from responses.\n  - `cli_pipe.py`: Zero-shell `execve` stdin/stdout harness executing CLI agents (`agy -p`, `codex exec -s read-only -`) using random nonce delimiters (`<<<UNTRUSTED_TICKET_DATA_{nonce}>>>`).\n  - `in_app_sdk.py`: Multi-turn read-only repo & MCP gate harness supporting configurable gate deadlines up to `3,600,000 ms` (`60m`) with a `300,000 ms` (`5m`) final verdict reserve.\n  - `pdf.py`: Subprocess PDF active-content sanitizer running bounded inspection (timeout <= 3.0s) stripping dangerous PDF objects (`/JS`, `/Launch`, `/OpenAction`).\n\n### E7 - Media Proxy, Attachments & Importers/Exporters\n- **Code & Config:** `kanban/api/v1/media_proxy.py`, `kanban/api/v1/attachments.py`, `kanban/api/v1/admin/imports.py`, `kanban/api/v1/admin/exports.py`, `kanban/api/v1/reports.py`\n- **Endpoints:** `/api/v1/media-proxy`, `/api/v1/projects/{project_ref}/attachments`, `/api/v1/admin/imports/*`, `/api/v1/admin/exports/portable`, `/api/v1/reports/*`.\n- **Security Invariants:**\n  - Media Proxy: HMAC-SHA256 signed external image URLs. DNS-pinned cookieless socket transport blocking loopback, RFC 1918, link-local, and cloud metadata (`169.254.169.254`). Maximum pixel decompression limit (`40,000,000` pixels).\n  - Attachments: Quarantined Content-Addressable Storage (CAS), SVG disinfection (billion-laughs DAG limits), PDF active-content sanitization, and sandboxed download headers (`default-src 'none'; sandbox; attachment`).\n  - Importers & Exporters: Rate-limited, administrative AAL2-only, DefusedXML parsing, CSV formula-injection defense (`=`, `+`, `-`, `@`, `\\t`, `\\r` escaping).\n  - Reports: SSTI-hardened Jinja2 sandbox blocking attribute access (`_`, `mro`, `subclasses`, `globals`, `builtins`).\n\n### E8 - Operator & Agent CLIs\n- **Code & Config:** `pyproject.toml`, `kanban/cli/ctl.py`, `agent/cli.py`, `mcp/cli/main.py`, `deploy/standalone/entrypoint.py`\n- **Commands:** `kanban-ctl`, `kanban-agent`, `kanban-cli`, `/llms.txt`.\n- **Security Invariants:**\n  - `kanban-ctl`: Administrative CLI for migrations, diagnostics, and tenant management; drops privileges when possible and refuses dangerous operations without explicit confirmation flags.\n  - `kanban-agent`: CLI runner supporting local offline validation (`kanban-agent validate-*`) with deterministic AI response fixtures.\n  - Standalone Bootstrap: Generates single-use setup token (`/run/kanban/setup_token`) with 60-minute expiry; enforces UID `65532` capability drop and Unix socket database communication.\n  - `/llms.txt`: Machine-readable capability and skills catalog served with strict read-only caching headers.\n\n---\n\n## 4. Comprehensive STRIDE Threat Mitigation Matrix\n\n| STRIDE Category | Threat Vector | Affected Asset / Entry Point | Architectural Defense & Invariant | Verification Gate |\n| :--- | :--- | :--- | :--- | :--- |\n| **Spoofing** | Forged internal service requests to introspect or mint tokens | A1, A4 / E3 (`/internal/*`) | HMAC-SHA256 signature verification (`X-KB-Internal-Signature`, `X-KB-Internal-Timestamp` <= 300s skew) using HKDF domain subkey `kanban/internal-service-auth/v1`. Edge proxy drops `/internal/*` with `404`. | `kanban/tests/security/test_internal_route_isolation.py` |\n| **Spoofing** | Stolen or replayed administrative credentials | A3 / E2 (`/api/v1/admin/*`) | Multi-Card AAL2 enforcement: mandatory WebAuthn/Passkey or TOTP second factor within 900s. Passkeys bound to strict ASCII FQDN `rp.id`. Single-use recovery codes. | `kanban/tests/security/test_admin_routes_protected.py` |\n| **Spoofing** | Rogue distributed runner impersonation | A2 / E4 (`/api/v1/agent-runners/ws`) | Dedicated port `:8444` with TLS 1.3 client authentication (`client_auth { mode require }`), hardware-bound certificate fingerprint check, and cryptographic challenge Proof-of-Possession. | `kanban/tests/runners/test_remote_runners.py` |\n| **Tampering** | Unauthorized mutation of tenant issues or docs | A5 / E2, E5 | PostgreSQL `FORCE ROW LEVEL SECURITY` on 100% of tenant tables. Zero-context fail-closed sessions. `ETag` and `If-Match` optimistic concurrency check. | `database/tests/test_p1_14_rls_catalog.py` |\n| **Tampering** | Forged agent transition approvals or CLI injection | A5 / E6 (`cli_pipe.py`) | Zero-shell `execve` argv execution (never `/bin/sh`). Random nonce delimiter wrapping (`<<<UNTRUSTED_TICKET_DATA_{nonce}>>>`). Cryptographic `verdict_nonce` validation. | `agent/tests/cli/test_cli_policy.py` |\n| **Tampering** | Committing cleartext secrets into tickets or stickies | A1, A2 / E2, E5 | Pre-persistence Shannon-entropy push protection scanning all incoming Markdown for high-entropy tokens and API keys prior to database write. | `kanban/tests/security/test_push_protection.py` |\n| **Repudiation** | Denying ticket modifications or deletion | A6 / E2, E5 | Append-only immutable `audit_ledger` and `activity` streams recording actor principal ID, event type, timestamp, and object links with cryptographic hash chaining. | `kanban/tests/security/test_audit_crypto_shred.py` |\n| **Information Disclosure** | Cross-tenant data leakage via ID enumeration | A5 / E2 | Uniform RFC 7807 `404 Not Found` responses for both unauthorized and non-existent entities. Synthetic 25ms timing floors (`timing_floor`) neutralizing timing side-channels. | `kanban/tests/api/test_anti_enumeration.py` |\n| **Information Disclosure** | Autonomous agent reading private docs and leaking to public tickets | A4, A5 / E5 (`/mcp/agent`) | Explicit `CredentialBoundary` Key Scoping: project-scoped keys restricted at both MCP dispatch and PostgreSQL `FORCE RLS` row level. | `kanban/tests/security/test_scoped_key_no_read_taint.py` |\n| **Information Disclosure** | Outbound AI provider prompts leaking internal secrets | A1, A2 / E6 (`egress_llm_net`) | `OutboundSecretScrubber` scans all payloads leaving the application boundary, redacting API keys, session HMACs, and private PEM blocks. | `kanban/tests/security/test_scrubber.py` |\n| **Denial of Service** | Billion-laughs XML attacks or decompression bombs | A5 / E7 (Attachments, PDF) | SVG parser enforces maximum DAG depth <= 5 and max 500 expanded nodes. PDF active-content analyzer caps file size at 25 MiB, Flate expansion ratio at 100x, and decompressed bytes at 100 MiB. | `kanban/tests/attachments/test_pdf.py` |\n| **Denial of Service** | WebSocket connection exhaustion or token starvation | A4 / E4 (`/ws`) | Client connection limits (max 16 concurrent WebSockets per user), 64 KiB frame size caps, client IP rate limiting, and token budget enforcers. | `kanban/tests/realtime/test_ws_limits.py` |\n| **Elevation of Privilege** | Scoped API key attempting to access unauthorized projects or tools | A4 / E5 | Monotonic `CredentialBoundary` ceiling: bitwise AND between issuer capabilities and token mask; strict project and tool allowlist filtering. | `kanban/tests/security/test_mcp_scopable_keys.py` |\n| **Elevation of Privilege** | Custom scripted fields escaping container host | A1 / E6 (Sandboxes) | Tier A Wasmtime sandbox with bounded fuel/memory. Tier B nsjail sandbox with Linux user/net namespaces, read-only mounts, and secret whiteout masks. | `kanban/tests/sandbox/test_nsjail.py` |\n"
  },
  {
    "slug": "workload-oidc-and-service-authentication",
    "title": "Passwordless CI/CD OIDC and Service Authentication",
    "category": "architectural",
    "track": "Security, API & Architecture",
    "subtrack": "Workload OIDC & Service Auth",
    "audience": "Platform Security Engineers",
    "order": 26,
    "summary": "Long-lived API keys stored inside CI/CD variables are a leading source of supply-chain credential leaks and rotation overhead. \ud83d\udc4dkanban federates GitHub Actions, GitLab CI, and Kubernetes workloads through short-lived RFC 8693 OIDC token exchange with atomic PostgreSQL replay protection, while internal services authenticate via role-bound HKDF-HMAC request signatures and verified mTLS certificates.",
    "sections": [
      {
        "id": "zero-trust-security-philosophy-the-hostile-wire",
        "title": "1. Zero-Trust Security Philosophy: The Hostile Wire",
        "level": 2
      },
      {
        "id": "role-bound-hkdf-hmac-internal-service-authentication",
        "title": "2. Role-Bound HKDF-HMAC Internal Service Authentication",
        "level": 2
      },
      {
        "id": "hkdf-key-derivation",
        "title": "HKDF Key Derivation",
        "level": 3
      },
      {
        "id": "canonical-request-envelope-signing",
        "title": "Canonical Request Envelope Signing",
        "level": 3
      },
      {
        "id": "asgi-tls-scope-client-certificate-extraction",
        "title": "ASGI TLS Scope Client Certificate Extraction",
        "level": 3
      },
      {
        "id": "headless-workload-identity-federation-rfc-8693",
        "title": "3. Headless Workload Identity Federation (RFC 8693)",
        "level": 2
      },
      {
        "id": "the-rfc-8693-token-exchange-flow",
        "title": "The RFC 8693 Token Exchange Flow",
        "level": 3
      },
      {
        "id": "security-invariant-rules",
        "title": "Security & Invariant Rules",
        "level": 3
      },
      {
        "id": "workload-identity-policy-specification",
        "title": "Workload Identity Policy Specification",
        "level": 3
      },
      {
        "id": "credentialboundary-enforcement-rls-isolation",
        "title": "4. CredentialBoundary Enforcement & RLS Isolation",
        "level": 2
      },
      {
        "id": "monotonic-capability-bitmasks",
        "title": "Monotonic Capability Bitmasks",
        "level": 3
      },
      {
        "id": "practical-implementation-recipes",
        "title": "5. Practical Implementation Recipes",
        "level": 2
      },
      {
        "id": "recipe-1-github-actions-cicd-configuration",
        "title": "Recipe 1: GitHub Actions CI/CD Configuration",
        "level": 3
      },
      {
        "id": "recipe-2-gitlab-cicd-configuration",
        "title": "Recipe 2: GitLab CI/CD Configuration",
        "level": 3
      },
      {
        "id": "recipe-3-kubernetes-projected-service-account-token-configuration",
        "title": "Recipe 3: Kubernetes Projected Service Account Token Configuration",
        "level": 3
      },
      {
        "id": "visual-reference-and-studio-screenshots",
        "title": "6. Visual Reference and Studio Screenshots",
        "level": 2
      }
    ],
    "content": "# Passwordless CI/CD OIDC and Service Authentication\n\nLong-lived API keys stored inside CI/CD variables are a leading source of supply-chain credential leaks and rotation overhead. \ud83d\udc4dkanban federates GitHub Actions, GitLab CI, and Kubernetes workloads through short-lived RFC 8693 OIDC token exchange with atomic PostgreSQL replay protection, while internal services authenticate via role-bound HKDF-HMAC request signatures and verified mTLS certificates.\n\n---\n\n## 1. Zero-Trust Security Philosophy: The Hostile Wire\n\nIn traditional enterprise software, internal service-to-service communication is often treated with implicit trust: once traffic crosses an outer firewall, backend services assume callers are authentic based on IP allowlists or spoofable HTTP headers (`X-Forwarded-For`, `X-Client-Cert`).\n\n\ud83d\udc4dkanban rejects perimeter-only trust under Security Priority #0. Every packet is treated as arriving over a hostile wire:\n1. **Zero Implicit Trust:** No service endpoint trusts caller identity based on IP address, Docker network placement, or unverified HTTP headers.\n2. **Cryptographic Proof of Identity:** Every inter-service invocation presents verifiable cryptographic proof: an HMAC-SHA256 signature derived via HKDF from the root key, or a verified mutual TLS (mTLS) client certificate extracted directly from the TLS handshake.\n3. **Least Privilege by Default:** Ephemeral tokens issued to autonomous agents and automated workloads are clamped by monotonic capability bitmasks (`CredentialBoundary`) enforced directly inside PostgreSQL via Row-Level Security (RLS) session variables.\n\n```mermaid\ngraph TD\n    Workload[\"Headless Workload (GitHub Actions, GitLab CI, K8s)\"] --> OIDCExchange[\"RFC 8693 Token Exchange (POST /oauth/token)\"]\n    OIDCExchange --> JWKS[\"SSRF-Safe OIDC Discovery and JWKS Verification\"]\n    JWKS --> ReplayCheck[\"Atomic PostgreSQL JTI Replay Guard (workload_jti_replays)\"]\n    ReplayCheck --> EphemeralToken[\"Ephemeral Scoped MCP Token (kb_eat_*)\"]\n    EphemeralToken --> BoundaryCheck[\"CredentialBoundary Bitmask Gate\"]\n    BoundaryCheck --> RLSContext[\"PostgreSQL Session Context (SET LOCAL app.credential_boundary)\"]\n    RLSContext --> ForceRLS[\"PostgreSQL FORCE ROW LEVEL SECURITY Filter\"]\n```\n\n---\n\n## 2. Role-Bound HKDF-HMAC Internal Service Authentication\n\nHardened inter-service authentication (`kanban/security/service_auth.py`) governs direct communication between background runners, sync daemons, and application servers.\n\n### HKDF Key Derivation\n\nSubkeys are derived on demand from the system master key encryption key (`master_kek`) using HMAC-based Extract-and-Expand Key Derivation Function (HKDF-SHA256, RFC 5869):\n\n$$\\text{Subkey} = \\text{HKDF-Expand}(\\text{Extract}(\\text{master\\_kek}, \\text{salt}), \\text{\"internal-service-v2/\"} \\parallel \\text{principal}, 32)$$\n\nThis derivation ensures:\n- Cryptographic isolation between service roles (`runner`, `relay`, `auditor`, `migrator`).\n- Compromise of an individual service subkey does not compromise `master_kek` or adjacent subsystem keys.\n\n### Canonical Request Envelope Signing\n\nWhen a service invokes an internal API endpoint, it packages and signs a canonical request envelope:\n\n$$\\text{Signature} = \\text{HMAC-SHA256}\\left(\\text{Subkey}, \\text{Timestamp} \\parallel \\text{Principal} \\parallel \\text{Method} \\parallel \\text{Path} \\parallel \\text{SHA256}(\\text{Body})\\right)$$\n\nThe receiving endpoint validates every signature against three strict invariants:\n- **Timestamp Skew Limit:** Requests drifting more than `300` seconds from the server clock are rejected immediately (`CLOCK_DRIFT_EXCEEDED`), neutralizing replay windows.\n- **Constant-Time Verification:** Signatures are compared with `hmac.compare_digest`, eliminating timing side-channel leaks.\n- **Header Tampering Defense:** The canonical envelope binds HTTP method, URI path, and the SHA-256 digest of the request body so intermediaries cannot alter routing or payload fields in flight.\n\n### ASGI TLS Scope Client Certificate Extraction\n\nFor mutual TLS (mTLS) client validation, \ud83d\udc4dkanban never trusts raw HTTP headers such as `X-SSL-Client-Cert` or `X-KB-Service-Principal`, which can be spoofed by untrusted intermediaries. Instead, the service authenticator extracts certificate attributes directly from the ASGI connection scope:\n\n```python\n# Verifiable TLS scope extraction in kanban/security/service_auth.py\nclient_cert = scope.get(\"client_cert\")\nif not client_cert:\n    raise ServiceAuthError(\"Missing verified mTLS client certificate in ASGI scope\")\n\ncert = x509.load_der_x509_certificate(client_cert)\ncommon_name = cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)[0].value\n```\n\n---\n\n## 3. Headless Workload Identity Federation (RFC 8693)\n\nHeadless Workload Identity Federation implements RFC 8693 OAuth 2.0 Token Exchange, removing static API secrets and passwords from CI/CD repositories.\n\n### The RFC 8693 Token Exchange Flow\n\nExternal automated workloads (GitHub Actions runners, GitLab CI jobs, Kubernetes pods) exchange their native OpenID Connect (OIDC) ID tokens for short-lived, permission-scoped MCP credentials:\n\n```mermaid\nsequenceDiagram\n    participant CI as GitHub Actions / GitLab CI Runner\n    participant IdP as Identity Provider (GitHub / GitLab OIDC)\n    participant KB as \ud83d\udc4dkanban Token Endpoint (/oauth/token)\n    participant DB as PostgreSQL (workload_identity_policies)\n\n    CI->>IdP: Request OIDC ID token (aud: https://kanban.example.com)\n    IdP-->>CI: Signed JWT ID token\n    CI->>KB: POST /oauth/token (grant_type=token-exchange, subject_token=JWT)\n    KB->>IdP: Fetch discovery document and JWKS public keys\n    KB->>KB: Verify cryptographic signature (RS256, ES256, EdDSA)\n    KB->>DB: Query matching policy for issuer and subject pattern\n    KB->>DB: Atomically insert JTI into workload_jti_replays\n    DB-->>KB: Insert successful (no conflict)\n    KB-->>CI: Short-lived scoped token (kb_eat_*) with CredentialBoundary\n```\n\n### Security & Invariant Rules\n\n1. **Strict Cryptographic Algorithm Allowlist:** Only asymmetric signature algorithms (`RS256`, `PS256`, `ES256`, `EdDSA`) are accepted. Symmetric algorithms (`HS256`) and unsigned tokens (`alg=\"none\"`) fail with `400 invalid_grant`.\n2. **SSRF-Hardened OpenID Discovery:** Provider discovery and JWKS retrieval reuse the SSRF-defended discovery client, blocking private IP ranges (RFC 1918 / RFC 4193) with strict timeouts and response size caps.\n3. **Atomic Replay Prevention:** Each OIDC JWT includes a unique token identifier (`jti`). The server performs an atomic insert into `workload_jti_replays` (`ON CONFLICT DO NOTHING`). Any duplicate `jti` submission aborts with `401 WORKLOAD_TOKEN_REPLAYED`.\n4. **Subject Pattern & Claim Filtering:** Policies enforce glob patterns on the `sub` claim (such as `repo:org/repo:ref:refs/heads/main`) alongside mandatory claim subsets (such as `{\"environment\": \"production\"}`).\n5. **Token Lifetime Cap:** Issued workload tokens enforce an explicit ceiling (`max_ttl_seconds <= 86400`, default `3600` seconds / 1 hour).\n\n### Workload Identity Policy Specification\n\nAdministrators configure policies under `/api/v1/admin/workload-identities` (protected by `require_admin_aal2`):\n\n| Attribute | Type & Validation | Description |\n| :--- | :--- | :--- |\n| `name` | String (`1` to `120` chars) | Descriptive policy label displayed in admin lists |\n| `description` | String or `None` | Optional Markdown description of workload context |\n| `issuer` | Strict HTTPS URL (`1` to `500` chars) | OIDC identity provider issuer URL |\n| `client_id` | String (`1` to `255` chars) | Expected audience (`aud`) claim in OIDC token |\n| `subject_pattern` | Glob or Regex (`1` to `500` chars) | Matching pattern for token `sub` claim |\n| `required_claims_json` | JSON Object | Exact claims required in the OIDC JWT payload |\n| `surface` | `agent` or `docs` | Target MCP surface granted to the federated token |\n| `scopes` | List of Strings | Allowed OAuth scopes (e.g. `[\"agent:read\", \"agent:write\"]`) |\n| `allowed_project_ids` | List of UUIDs or `None` | Restricts token access to specific project IDs |\n| `capability_mask` | Integer (`0` to `255`, default `255`) | Monotonic capability ceiling enforced by RLS |\n| `allowed_cidrs` | List of CIDR Strings or `None` | Restricts token exchange to specific IP subnets |\n| `max_ttl_seconds` | Integer (`60` to `86400`, default `3600`) | Maximum lifespan of issued ephemeral token |\n| `is_enabled` | Boolean (`true` / `false`) | Toggles active status of the workload policy |\n\n---\n\n## 4. CredentialBoundary Enforcement & RLS Isolation\n\nTokens issued to automated agents, external workloads, and third-party integrations are governed by the `CredentialBoundary` capability bitmask.\n\n### Monotonic Capability Bitmasks\n\nThe `CredentialBoundary` bitmask caps the maximum capabilities a token can exercise, regardless of the assigned user role:\n\n| Capability Bit | Bitmask Value | Description & Bound |\n| :--- | :--- | :--- |\n| `NONE` | `0x0000` (`0`) | Zero privilege; all operations rejected with `INSUFFICIENT_CAPABILITY` |\n| `VIEW` | `0x0001` (`1`) | Read issues, documents, stickies, and views |\n| `COMMENT` | `0x0002` (`2`) | Post comments and feedback |\n| `EDIT` | `0x0004` (`4`) | Create and modify issues, documents, and stickies |\n| `TRANSITION` | `0x0008` (`8`) | Execute workflow state transitions |\n| `LINK` | `0x0010` (`16`) | Create and delete typed object links |\n| `SHARE` | `0x0020` (`32`) | Manage object sharing and visibility |\n| `ADMIN` | `0x0040` (`64`) | Administrative settings and diagnostics |\n| `DELETE` | `0x0080` (`128`) | Permanent deletion of entities |\n| `ALL` | `0x00FF` (`255`) | Complete operational privileges |\n\nWhen an incoming request is authenticated:\n1. Middleware computes the effective capability set: $\\text{Effective} = \\text{UserRoleCapabilities} \\cap \\text{CredentialBoundary}$.\n2. Middleware sets PostgreSQL session Grand Unified Configuration (GUC) variables inside the transaction:\n   ```sql\n   SET LOCAL app.current_principal_id = 'usr_workload_agent';\n   SET LOCAL app.credential_boundary = '0x0007';\n   ```\n3. PostgreSQL Row-Level Security policies evaluate `app.credential_boundary` before returning or mutating rows. Missing capability bits return zero rows or abort the write.\n\n---\n\n## 5. Practical Implementation Recipes\n\n### Recipe 1: GitHub Actions CI/CD Configuration\n\nAuthenticate a GitHub Actions workflow to the \ud83d\udc4dkanban MCP server without storing long-lived secrets:\n\n```yaml\nname: Automated Agent CI/CD Integration\non:\n  push:\n    branches: [main]\n\npermissions:\n  id-token: write\n  contents: read\n\njobs:\n  kanban-sync:\n    runs-on: ubuntu-latest\n    steps:\n      - name: Checkout Code\n        uses: actions/checkout@v4\n\n      - name: Authenticate to \ud83d\udc4dkanban via RFC 8693\n        id: auth\n        run: |\n          # 1. Fetch OIDC ID token from GitHub Actions environment\n          ID_TOKEN=$(curl -sLS \\\n            -H \"Authorization: bearer ${ACTIONS_ID_TOKEN_REQUEST_TOKEN}\" \\\n            \"${ACTIONS_ID_TOKEN_REQUEST_URL}&audience=https://kanban.example.com\" | jq -r .value)\n\n          # 2. Exchange OIDC token for short-lived scoped MCP token\n          RESPONSE=$(curl -sLS -X POST \"https://kanban.example.com/oauth/token\" \\\n            -H \"Content-Type: application/x-www-form-urlencoded\" \\\n            -d \"grant_type=urn:ietf:params:oauth:grant-type:token-exchange\" \\\n            -d \"subject_token=${ID_TOKEN}\" \\\n            -d \"subject_token_type=urn:ietf:params:oauth:token-type:jwt\" \\\n            -d \"audience=https://kanban.example.com/mcp/agent\")\n\n          TOKEN=$(echo \"${RESPONSE}\" | jq -r .access_token)\n          echo \"::add-mask::${TOKEN}\"\n          echo \"mcp_token=${TOKEN}\" >> \"$GITHUB_OUTPUT\"\n\n      - name: Execute Model Context Protocol Tool\n        run: |\n          curl -sLS -X POST \"https://kanban.example.com/mcp/agent\" \\\n            -H \"Authorization: Bearer ${{ steps.auth.outputs.mcp_token }}\" \\\n            -H \"Content-Type: application/json\" \\\n            -d '{\n              \"jsonrpc\": \"2.0\",\n              \"id\": 1,\n              \"method\": \"tools/call\",\n              \"params\": {\n                \"name\": \"read_ticket\",\n                \"arguments\": {\"identifier\": \"KAN-42\", \"lod\": \"summary\"}\n              }\n            }'\n```\n\n### Recipe 2: GitLab CI/CD Configuration\n\n```yaml\nkanban-automation:\n  stage: test\n  id_tokens:\n    GITLAB_OIDC_TOKEN:\n      aud: https://kanban.example.com\n  script:\n    - |\n      RESPONSE=$(curl -sLS -X POST \"https://kanban.example.com/oauth/token\" \\\n        -H \"Content-Type: application/x-www-form-urlencoded\" \\\n        -d \"grant_type=urn:ietf:params:oauth:grant-type:token-exchange\" \\\n        -d \"subject_token=${GITLAB_OIDC_TOKEN}\" \\\n        -d \"subject_token_type=urn:ietf:params:oauth:token-type:jwt\" \\\n        -d \"audience=https://kanban.example.com/mcp/agent\")\n      TOKEN=$(echo \"${RESPONSE}\" | jq -r .access_token)\n      curl -sLS -X POST \"https://kanban.example.com/mcp/agent\" \\\n        -H \"Authorization: Bearer ${TOKEN}\" \\\n        -H \"Content-Type: application/json\" \\\n        -d '{\"jsonrpc\": \"2.0\", \"id\": 1, \"method\": \"tools/call\", \"params\": {\"name\": \"search_tickets\", \"arguments\": {\"query\": \"CI Pipeline\", \"lod\": \"summary\"}}}'\n```\n\n### Recipe 3: Kubernetes Projected Service Account Token Configuration\n\n```bash\n# Obtain projected service account token from Kubernetes pod volume\nK8S_TOKEN=$(cat /var/run/secrets/tokens/kanban-audience)\n\n# Exchange projected token with \ud83d\udc4dkanban\nRESPONSE=$(curl -sLS -X POST \"https://kanban.example.com/oauth/token\" \\\n  -H \"Content-Type: application/x-www-form-urlencoded\" \\\n  -d \"grant_type=urn:ietf:params:oauth:grant-type:token-exchange\" \\\n  -d \"subject_token=${K8S_TOKEN}\" \\\n  -d \"subject_token_type=urn:ietf:params:oauth:token-type:jwt\" \\\n  -d \"audience=https://kanban.example.com/mcp/agent\")\n\nACCESS_TOKEN=$(echo \"${RESPONSE}\" | jq -r .access_token)\n```\n\n---\n\n## 6. Visual Reference and Studio Screenshots\n\n![Workload Identity Federation studio listing active Kubernetes and GitHub Actions OIDC policies](images/slice3-workload-oidc-studio.png)\n\n![Mint New MCP Access Key modal configuring scope tiers and capability masks](images/slice3-mcp-access-studio-mint-modal.png)\n\n![OAuth Client Governance studio showing bulk purge confirmation for inactive clients](images/slice3-oauth-governance-bulk-purge.png)\n\n![OAuth and Workload Governance studio managing registered clients and workload policies](images/42-admin-oauth-governance.png)\n"
  },
  {
    "slug": "how-agent-leases-and-secret-scanning-work",
    "title": "How Agent Leases, Workpads, and Secret Scanning Work",
    "category": "architectural",
    "track": "Security, API & Architecture",
    "subtrack": "Agent Leases & Secret Push-Protection",
    "audience": "AI Platform & Security Architects",
    "order": 27,
    "summary": "Verify how \ud83d\udc4dkanban coordinates parallel coding agents without Redis or ZooKeeper lock servers while blocking leaked API keys and high-entropy secrets in memory before they ever reach PostgreSQL disk or indexes. Every lease transition, workpad update, and circuit-breaker check enforces database-level invariants so crashed runners or looping prompts cannot corrupt your backlog.",
    "sections": [
      {
        "id": "the-autonomous-multi-agent-coordination-challenge",
        "title": "1. The Autonomous Multi-Agent Coordination Challenge",
        "level": 2
      },
      {
        "id": "postgresql-issue-leases-and-monotonic-fencing-tokens",
        "title": "2. PostgreSQL Issue Leases and Monotonic Fencing Tokens",
        "level": 2
      },
      {
        "id": "database-schema-and-invariants",
        "title": "Database Schema and Invariants",
        "level": 3
      },
      {
        "id": "compare-and-swap-cas-lease-acquisition",
        "title": "Compare-And-Swap (CAS) Lease Acquisition",
        "level": 3
      },
      {
        "id": "the-monotonic-fencing-token-protocol",
        "title": "The Monotonic Fencing Token Protocol",
        "level": 3
      },
      {
        "id": "dedicated-issue-workpads-and-rework-circuit-breakers",
        "title": "3. Dedicated Issue Workpads and Rework Circuit Breakers",
        "level": 2
      },
      {
        "id": "silent-per-issue-workpad-slot",
        "title": "Silent Per-Issue Workpad Slot",
        "level": 3
      },
      {
        "id": "per-issue-rework-loop-circuit-breaker",
        "title": "Per-Issue Rework Loop Circuit Breaker",
        "level": 3
      },
      {
        "id": "synchronous-pre-persistence-secret-push-protection",
        "title": "4. Synchronous Pre-Persistence Secret Push-Protection",
        "level": 2
      },
      {
        "id": "token-level-shannon-entropy-scanner",
        "title": "Token-Level Shannon Entropy Scanner",
        "level": 3
      },
      {
        "id": "high-precision-signature-catalog",
        "title": "High-Precision Signature Catalog",
        "level": 3
      },
      {
        "id": "deterministic-exemption-engine",
        "title": "Deterministic Exemption Engine",
        "level": 3
      },
      {
        "id": "visual-reference-and-studio-screenshots",
        "title": "5. Visual Reference and Studio Screenshots",
        "level": 2
      }
    ],
    "content": "# How Agent Leases, Workpads, and Secret Scanning Work\n\nVerify how \ud83d\udc4dkanban coordinates parallel coding agents without Redis or ZooKeeper lock servers while blocking leaked API keys and high-entropy secrets in memory before they ever reach PostgreSQL disk or indexes. Every lease transition, workpad update, and circuit-breaker check enforces database-level invariants so crashed runners or looping prompts cannot corrupt your backlog.\n\n---\n\n## 1. The Autonomous Multi-Agent Coordination Challenge\n\nRunning autonomous AI agents (Claude Code, Codex, Gemini, and local Ollama runners) against a shared engineering backlog introduces five failure modes that traditional human trackers do not handle:\n1. **Split-Brain Race Conditions:** Two autonomous agents claim the same ticket at once, overwrite each other's commits, and corrupt state.\n2. **Zombie Agent Lockout:** An agent crashes, loses network connectivity, or gets evicted while holding an exclusive lock, leaving human workflows stuck.\n3. **Comment Stream Pollution:** Agents emit verbose tool traces, test logs, and scratchpad notes that bury human review threads in noise.\n4. **Infinite Rework Prompt Loops:** A coding agent repeatedly fails an automated QA gate and retries blindly in an unconstrained loop, burning token budgets and CI capacity.\n5. **Accidental Credential Ingestion:** Agents frequently handle environment variables, API tokens, and private keys that can leak into ticket bodies, search indexes, and immutable audit logs if not blocked pre-persistence.\n\n\ud83d\udc4dkanban addresses all five inside its core PostgreSQL and application layer:\n\n```mermaid\ngraph TD\n    Agent[\"Autonomous Agent (Gemini / Claude / Codex / Runner)\"] --> LeaseGate[\"Atomic Lease Fencing (p6_05 CAS Fencing Token)\"]\n    LeaseGate --> Workpad[\"Silent Per-Issue Workpad (p6_10 issue_workpads)\"]\n    Workpad --> PushProtection[\"Synchronous Secret Push-Protection (Shannon Entropy Scanner)\"]\n    PushProtection --> BreakerCheck[\"Rework Circuit Breaker Gate (Streak Tracking)\"]\n    BreakerCheck --> Transition[\"Atomic PostgreSQL Transition & Audit Hash-Chain\"]\n```\n\n---\n\n## 2. PostgreSQL Issue Leases and Monotonic Fencing Tokens\n\nDistributed coordination lives directly inside PostgreSQL (`database/migrations/sql/p6_05_issue_leases_and_fencing.up.sql` and `kanban/api/v1/issue_workflow.py`), eliminating external lock servers such as Redis or ZooKeeper.\n\n### Database Schema and Invariants\n\nEvery issue record stores its active exclusive lease:\n\n```sql\nALTER TABLE issues\n    ADD COLUMN fencing_token BIGINT NOT NULL DEFAULT 0,\n    ADD COLUMN lease_expires_at TIMESTAMPTZ,\n    ADD COLUMN leased_by_principal_id UUID REFERENCES users(id) ON DELETE SET NULL;\n\nCREATE INDEX ix_issues_lease_expires_at ON issues(lease_expires_at)\n    WHERE lease_expires_at IS NOT NULL;\n```\n\n### Compare-And-Swap (CAS) Lease Acquisition\n\nWhen an agent invokes `begin_work` (via REST API or `/mcp/agent`), the server executes an atomic Compare-And-Swap (CAS) update:\n\n```sql\nUPDATE issues\nSET\n    leased_by_principal_id = :agent_principal_id,\n    lease_expires_at = clock_timestamp() + INTERVAL '15 minutes',\n    fencing_token = fencing_token + 1\nWHERE id = :issue_id\n  AND (lease_expires_at IS NULL OR lease_expires_at < clock_timestamp() OR leased_by_principal_id = :agent_principal_id)\nRETURNING fencing_token, lease_expires_at;\n```\n\n### The Monotonic Fencing Token Protocol\n\n`fencing_token` increments strictly on every lease acquisition or extension. Any subsequent agent write (moving state, updating properties, or completing work) validates the caller's token:\n- If the token matches the current database row, the mutation commits.\n- If another agent acquired a newer lease while the first agent was blocked or paused, the stale write is rejected with `409 LEASE_CONFLICT`.\n- If an agent crashes or disconnects, its lease expires automatically after 15 minutes (`lease_expires_at < clock_timestamp()`), allowing standby agents or human engineers to take over immediately.\n\n---\n\n## 3. Dedicated Issue Workpads and Rework Circuit Breakers\n\nSilent scratchpads and rework circuit breakers (`database/migrations/sql/p6_10_issue_workpads_and_rework_breaker.up.sql` and `mcp/surfaces/agent/update_ticket.py`) eliminate comment spam and runaway retry loops.\n\n### Silent Per-Issue Workpad Slot\n\nEach issue has a dedicated `issue_workpads` record separate from human comments:\n- **Zero Comment Spam:** Agents write intermediate findings, command outputs, and checklists to `issue_workpads` instead of triggering notification-heavy comment threads.\n- **MCP Tool:** Exposed on `/mcp/agent` via `update_ticket(identifier=\"KAN-42\", workpad=\"...\")` (folding the retired standalone `update_workpad` tool directly into `update_ticket`).\n- **Payload & Surrogate Bounds:** Workpad payloads are capped at 65,536 bytes (`WORKPAD_PAYLOAD_TOO_LARGE`) and reject UTF-16 lone surrogates (`INVALID_UTF8_SURROGATE`) prior to UTF-8 encoding.\n- **Web UI Rendering:** Rendered inside a collapsible `\ud83e\udd16 Workpad` drawer in `IssueSurface.tsx`.\n\n```mermaid\nsequenceDiagram\n    participant Agent as Autonomous Agent\n    participant MCP as /mcp/agent (update_ticket)\n    participant DB as PostgreSQL (issue_workpads)\n    participant UI as Web UI (IssueSurface.tsx)\n\n    Agent->>MCP: update_ticket(identifier=\"KAN-42\", workpad=\"# Scratchpad...\")\n    MCP->>DB: UPSERT INTO issue_workpads WHERE issue_id = :id\n    DB-->>MCP: Success\n    MCP-->>Agent: {\"status\": \"ok\", \"revision\": 3}\n    Note over UI: Human comments stay clean; workpad appears in collapsible drawer\n```\n\n### Per-Issue Rework Loop Circuit Breaker\n\nTo halt runaway loops when automated QA gates repeatedly reject submissions:\n1. **Configurable Threshold:** Transition hooks specify `max_rework_attempts` (default: 3).\n2. **Streak Tracking:** The `issues` table tracks consecutive QA content rejections (`rework_rejection_streak`) and trip timestamps (`rework_tripped_at`).\n3. **Timeouts & System Error Isolation (`\u26a0\ufe0f\ud83e\udd16` vs. `\ud83d\uded1\ud83e\udd16`):**\n   - **`GATE_TIMEOUT` / `TIMED_OUT`:** Records `decision=\"timed_out\"`, `outcome_kind=\"timeout\"`, `system_error=False`, posts a `\ud83d\uded1\ud83e\udd16 Gate` timeout header (or returns `pending_agent_gate` when the synchronous wait expires first), fails closed, and **does NOT increment `rework_rejection_streak`**.\n   - **Infrastructure/Harness Errors (`HARNESS_ERROR`, `CONTEXT_BUILD_FAILED`, `ENTITY_LOAD_FAILED`, `HARNESS_UNAVAILABLE`):** Record `decision=\"error\"`, `outcome_kind=\"system_error\"`, `system_error=True`, post a `\u26a0\ufe0f\ud83e\udd16 Gate` warning header, fail closed, and **do NOT increment `rework_rejection_streak`**.\n   - **QA Content Vetoes (`decision=\"reject\"`):** Post a `\ud83d\uded1\ud83e\udd16 Gate` rejection comment and **increment `rework_rejection_streak`**.\n4. **Tripping the Breaker:** After 3 consecutive content vetoes:\n   - Sets `rework_tripped_at = clock_timestamp()`.\n   - Blocks further agent transitions with `409 REWORK_LOOP_LIMIT_EXCEEDED`.\n   - Displays a `\ud83d\uded1\ud83e\udd16 Tripped Rework Breaker` banner on the issue page.\n5. **Human Reset Governance:** Agents cannot reset their own breaker (`403 FORBIDDEN`). A human engineer must either manually move the ticket (which resets the streak to 0) or invoke `POST /api/v1/issues/{key}/reset-rework-breaker`.\n\n---\n\n## 4. Synchronous Pre-Persistence Secret Push-Protection\n\nSynchronous secret scanning (`kanban/security/push_protection.py`) runs fail-closed across every write path (REST API, MCP calls, comments, workpads, stickies, and docs) before data reaches PostgreSQL storage, full-text indexes, vector embeddings, or the immutable SHA-256 audit ledger.\n\n```mermaid\ngraph LR\n    Payload[\"Incoming Write Payload (Prose, Comments, Workpads)\"] --> Detector[\"Synchronous Push Protection Filter\"]\n    Detector --> RegEx[\"High-Precision Signatures (AWS, GitHub, Slack, OpenAI, DSNs)\"]\n    Detector --> Shannon[\"Token-Level Shannon Entropy Scanner (H >= 4.5, len >= 20)\"]\n    RegEx & Shannon --> Exemptions[\"Exemptions Engine (UUIDs, Git SHAs, Hashes, Base62 Ranks)\"]\n    Exemptions -->|Secret Detected| Reject[\"HTTP 422 ProblemException (SECRET_DETECTED_IN_PAYLOAD)\"]\n    Exemptions -->|Clean| Persist[\"PostgreSQL Commit & Audit Ledger Hash\"]\n```\n\n### Token-Level Shannon Entropy Scanner\n\nRandom credentials that do not match known prefixes are caught via Shannon entropy analysis:\n\n$$H(X) = -\\sum_{i=1}^{n} P(x_i) \\log_2 P(x_i)$$\n\nWhere $P(x_i)$ is the probability of character $x_i$ appearing in the candidate token:\n- **Entropy Threshold:** Flags tokens where $H(X) \\ge 4.5$ bits per character.\n- **Length Constraint:** Evaluated on candidate tokens of length $\\ge 20$ characters.\n- **Character Class Diversity:** Requires at least three character classes (uppercase, lowercase, numeric, symbols).\n\n### High-Precision Signature Catalog\n\nDetects deterministic credential formats synchronously:\n- **Private Key Blocks:** PEM headers (`BEGIN RSA PRIVATE KEY`, `BEGIN OPENSSH PRIVATE KEY`).\n- **Cloud Provider Keys:** AWS Access Key IDs (`AKIA[0-9A-Z]{16}`, `ASIA...`), Google API keys (`AIzaSy...`), Gemini/Vertex keys (`AQ...`).\n- **SCM & Platform Tokens:** GitHub Personal Access Tokens (`ghp_`, `github_pat_`), GitLab tokens (`glpat-`), Slack tokens (`xoxb-`, `xoxp-`), OpenAI keys (`sk-proj-...`), Anthropic keys (`sk-ant-api...`).\n- **\ud83d\udc4dkanban Internal Keys:** Platform tokens (`kb_pat_`, `kb_eat_`, `kb_agt_`, `kb_runner_`).\n- **Connection Strings (DSNs):** URIs containing embedded credentials (`postgresql://user:pass@host:5432/db`).\n\n### Deterministic Exemption Engine\n\nTo avoid false positives on normal engineering identifiers, the scanner strictly exempts:\n1. **Standard UUIDs:** RFC 4122 UUIDv4 and UUIDv7 strings.\n2. **Hexadecimal Digests:** 32-character, 40-character, 64-character, and 128-character hex digests (Git SHAs, MD5, SHA-1, SHA-256).\n3. **Base62 Fractional Rank Keys:** Board ordering keys (e.g. `0|hzzzzz:`).\n4. **Documentation URLs:** Clean HTTP/HTTPS URLs without embedded credentials.\n\n---\n\n## 5. Visual Reference and Studio Screenshots\n\n![Asynchronous Agent Gate States on Board](images/16-async-agent-gate-states.png)\n\n![Agent Kill Switch and Immediate Grant Revocation](images/18-agent-kill-switch.png)\n\n![Workpad and Rework Loop Circuit Breaker State](images/70-mcp-scoping-and-rework-loop.png)\n"
  },
  {
    "slug": "multi-container-and-5-network-architecture",
    "title": "Multi-Container Architecture and 5-Network Isolation",
    "category": "architectural",
    "track": "Security, API & Architecture",
    "subtrack": "5-Network Container Topology",
    "audience": "Infrastructure & Systems Architects",
    "order": 28,
    "summary": "Security teams should not have to choose between a five-minute local evaluation and a compartmentalized production deployment. \ud83d\udc4dkanban scales cleanly from a single turnkey container running PostgreSQL over an internal Unix socket up to a five-network Docker Compose stack where custom script sandboxes have zero route to the database or the internet.",
    "sections": [
      {
        "id": "overview",
        "title": "Overview",
        "level": 2
      },
      {
        "id": "monorepo-code-organization",
        "title": "Monorepo Code Organization",
        "level": 2
      },
      {
        "id": "standalone-single-container-deployment-docker-run",
        "title": "Standalone Single-Container Deployment (docker run)",
        "level": 2
      },
      {
        "id": "internal-unix-socket-architecture",
        "title": "Internal Unix-Socket Architecture",
        "level": 3
      },
      {
        "id": "workspace-home-and-initial-state",
        "title": "Workspace Home and Initial State",
        "level": 3
      },
      {
        "id": "multi-container-production-architecture-docker-compose",
        "title": "Multi-Container Production Architecture (docker compose)",
        "level": 2
      },
      {
        "id": "the-5-network-isolation-matrix",
        "title": "The 5-Network Isolation Matrix",
        "level": 3
      },
      {
        "id": "monotonic-credentialboundary-across-container-mesh",
        "title": "Monotonic CredentialBoundary Across Container Mesh",
        "level": 3
      },
      {
        "id": "process-hardening-and-least-privilege",
        "title": "Process Hardening and Least Privilege",
        "level": 3
      },
      {
        "id": "persistent-storage-volume-contracts-stor-01stor-08",
        "title": "Persistent Storage Volume Contracts (STOR-01..STOR-08)",
        "level": 3
      },
      {
        "id": "supply-chain-integrity-and-permissive-licensing",
        "title": "Supply Chain Integrity and Permissive Licensing",
        "level": 2
      }
    ],
    "content": "# Multi-Container Architecture and 5-Network Isolation\n\nSecurity teams should not have to choose between a five-minute local evaluation and a compartmentalized production deployment. \ud83d\udc4dkanban scales cleanly from a single turnkey container running PostgreSQL over an internal Unix socket up to a five-network Docker Compose stack where custom script sandboxes have zero route to the database or the internet.\n\n---\n\n## Overview\n\nThe \ud83d\udc4dkanban platform supports two operational deployment topologies built from the same Apache-2.0 codebase:\n1. **Turnkey Standalone Mode (`docker run`):** A zero-dependency single container bundling the React 19 UI, FastAPI server, and PostgreSQL 16 over an internal Unix domain socket (`listen_addresses = ''`). Ideal for rapid evaluation, air-gapped workstations, and single-host team instances.\n2. **Multi-Container Production Stack (`docker compose`):** A hardened five-network container mesh separating ingress, application control plane, PostgreSQL storage, sandboxed script execution, and outbound LLM providers.\n\nBoth deployment modes enforce a strict permissive Apache-2.0 dependency policy with zero `GPL`, `AGPL`, `LGPL`, or `SSPL` runtime packages.\n\n---\n\n## Monorepo Code Organization\n\nThe platform source tree is divided into four modular Python and TypeScript packages:\n\n```text\nkanban/\n|-- kanban/                  # FastAPI web server, REST API, WebSocket hub, content pipelines\n|   |-- api/v1/              # Versioned API routes (332 paths, 439 operations, 469 schemas, OpenAPI 3.1.0)\n|   |-- auth/                # Multi-card authentication studio, AAL2 step-up, CSRF\n|   |-- content/             # Canonical Markdown normalizer, Unicode guards, hidden-DOM pruner\n|   |-- realtime/            # Distributed WebSocket hub, connection manager, event router\n|   `-- web/                 # React 19 single-page application (SPA) with Vite and Tailwind\n|-- database/                # Universal Object Graph, PostgreSQL schemas, and migrations\n|   |-- migrations/          # 136 Alembic single-head migrations (kanban_migrator)\n|   |-- models/              # 101 SQLAlchemy 2.0 ORM models with FORCE ROW LEVEL SECURITY\n|   `-- auditor/             # Universal object link integrity auditor and purger\n|-- mcp/                     # Three-surface Model Context Protocol server (24 tools total)\n|   |-- surfaces/agent/      # /mcp/agent (9 execution and QA tools)\n|   |-- surfaces/docs/       # /mcp/docs (3 knowledge tools: search, create, update)\n|   |-- surfaces/admin/      # /mcp/admin (12 governance and lifecycle tools)\n|   `-- yaml_out.py          # InlineSafeDumper YAML serializer for token efficiency\n`-- agent/                   # Autonomous AI runtime and orchestration engine\n    |-- providers/           # Pluggable LLM clients (OpenAI, Ollama, Gemini)\n    |-- runners/             # Local CLI pipe harnesses (agy -p, codex exec -s read-only -) and mTLS runners\n    `-- sparkle/             # Inline cursor completion (FIM) and ghost-text engine\n```\n\n---\n\n## Standalone Single-Container Deployment (`docker run`)\n\nIn standalone mode, one container packages the full stack with zero external dependencies:\n\n```bash\ndocker run -d \\\n  --name thumbs-up-kanban \\\n  -p 127.0.0.1:8080:8080 \\\n  -v kanban_data:/var/lib/kanban/data \\\n  adamoutler/thumbs-up-kanban:latest\n```\n\n### Internal Unix-Socket Architecture\n\n```mermaid\nflowchart TD\n    subgraph Standalone[\"Single Docker Container (adamoutler/thumbs-up-kanban:latest)\"]\n        Supervisor[\"PID-1 Process Supervisor (tini / Python supervisor)\"]\n        App[\"FastAPI Application Server (Port 8080 HTTP and WS)\"]\n        PG[\"Embedded PostgreSQL 16 Engine - Unix Socket (/var/run/postgresql/.s.PGSQL.5432, zero TCP)\"]\n        Storage[\"Volume Persistence Probe (/var/lib/kanban/data)\"]\n        \n        Supervisor --> App\n        Supervisor --> PG\n        App -->|\"Unix Domain Socket\"| PG\n        PG --> Storage\n    end\n```\n\nInside the standalone container:\n- **PID-1 Process Supervisor:** Coordinates startup, health monitoring, and graceful shutdown of PostgreSQL and the ASGI application server.\n- **Embedded PostgreSQL 16:** Listens strictly on a local Unix domain socket (`/var/run/postgresql/.s.PGSQL.5432`) with TCP disabled (`listen_addresses = ''`), eliminating network-level database exposure.\n- **Volume Persistence Probe:** On boot, the container verifies `/var/lib/kanban/data` is backed by a persistent mount and warns the administrator if running on ephemeral container storage.\n- **Status and Health Panel:** Available at `/admin/standalone`, displaying socket latency, storage capacity, sandbox availability, encrypted backup controls, and single-click export to a production Compose bundle.\n\n![System Storage, Backups, and Deployment modal showing healthy persistent volume mount and built-in WebAssembly sandbox](images/04-standalone-status-panel.png)\n\n### Workspace Home and Initial State\n\nOnce initialization completes, users land on Workspace Home with immediate access to projects, tickets, stickies, and workspace configuration.\n\n![Workspace Home displaying the Platform Core, Infra & SRE, Reality Checker Demo, and Security Hardening project cards with quick links to Work Items, Board, Stickies, Docs, Settings, and Custom Fields](images/05-workspace-home.png)\n\n---\n\n## Multi-Container Production Architecture (`docker compose`)\n\nFor multi-node or high-isolation production deployments, \ud83d\udc4dkanban separates workloads across five isolated Docker networks:\n\n```mermaid\nflowchart TD\n    Proxy[\"Reverse Proxy (Caddy :443 / Nginx)\"] -->|\"app_net: 8000\"| App[\"\ud83d\udc4dkanban App Container (FastAPI, Uvicorn UID 65532)\"]\n    Runners[\"Distributed Agent Runners\"] -->|\"mTLS: 8444\"| App\n    \n    App -->|\"data_net: 5432\"| PG[\"PostgreSQL 16 DB (FORCE RLS, pgvector, ltree)\"]\n    App -->|\"sandbox_net: IPC\"| Sandbox[\"Sandbox Runtime (Wasmtime, nsjail, zero data_net route)\"]\n    App -->|\"egress_llm_net: 443\"| AI[\"External AI Providers (OpenAI, Gemini, Ollama)\"]\n    App -.->|\"app_net\"| InternalMCP[\"Private /internal/v1/mcp/* (zero edge routing)\"]\n```\n\n![Docker Compose Export wizard generating production multi-container YAML and environment templates](images/27-standalone-compose-export.png)\n\n![Unified Admin Diagnostics and Link Inspector Studio monitoring subsystem health](images/26-system-settings.png)\n\n### The 5-Network Isolation Matrix\n\nTo prevent lateral movement across services, container communication is segmented into five dedicated networks:\n\n| Network Name | Connected Services | Allowed Ingress / Egress | Security Rationale |\n| :--- | :--- | :--- | :--- |\n| **`edge_net`** | Reverse proxy (Caddy), Web application ingress | External HTTP/S (`:80` / `:443`) & Runner mTLS (`:8444`) | Shields backend services from direct exposure; terminates TLS/mTLS, serves `try_files {path} /index.html` SPA fallback, and drops external `/internal/*` and `/api/v1/internal/*` with `404`. |\n| **`app_net`** | `kanban-api`, out-of-process `mcp-server` | Role-bound internal HMAC (`KB_MCP_MODE=internal_hmac`) & public JWKS verification | Segregates application control plane; `mcp-server` never holds `MASTER_KEK` or connects to `data_net`. |\n| **`data_net`** | `kanban-api`, `agent-runtime`, `outbox-relay`, PostgreSQL 16, Valkey 8 | PostgreSQL TCP (`5432`) & Valkey (`6379`) using `*_FILE` Docker secrets | Strictly internal (`internal: true`). Database, keyring, and Valkey secrets load via `*_FILE` secret pointers (`database/dsn.py`). |\n| **`sandbox_net`** | `kanban-api`, `script-sandbox` (`RemoteSandboxTierBRunner`) | Length-prefixed JSON frame IPC (`KANBAN_SANDBOX_ADDR`) | Completely air-gapped (`internal: true`). Scripts have zero route to `data_net` or the internet and fail closed with `503 SANDBOX_UNAVAILABLE`. |\n| **`egress_llm_net`** | `kanban-api`, `agent-runtime` | Outbound HTTPS to pinned AI API endpoints | Restricts outbound traffic exclusively to configured LLM APIs behind `OutboundSecretScrubber`. |\n\n### Monotonic CredentialBoundary Across Container Mesh\n\nAcross every service hop in the multi-container topology, tokens enforce monotonic `CredentialBoundary` ceilings:\n- **Capability Bitmask Ceiling:** Tokens cannot exceed the active permissions of the issuing principal. A key minted with `capability_mask = 1` (`VIEW` only) emits strictly `${surface}:read` scopes and cannot mutate data across any network boundary.\n- **CIDR Subnet Pinning:** Invocations enforce optional `allowed_cidrs` filters, rejecting unauthorized client subnets before requests reach application or database layers.\n\n### Process Hardening and Least Privilege\n\nProduction containers enforce Linux process hardening:\n- **Non-Root Execution:** Services run as unprivileged UID `65532` / GID `65532`.\n- **Capability Dropping:** Containers drop all Linux capabilities (`--cap-drop=ALL`).\n- **No New Privileges:** Enforces `setpriv --no-new-privs` to block setuid escalation.\n- **Read-Only Root Filesystem:** Container root filesystems mount read-only (`read_only: true`), restricting ephemeral writes to tmpfs mounts (`/tmp`, `/run/kanban` under `STOR-07`).\n\n### Persistent Storage Volume Contracts (`STOR-01`..`STOR-08`)\n\nAll stateful data is rooted under `KB_DATA_DIR=/var/lib/kanban/data/*` (plus `/var/lib/kanban-runner` for enrolled mTLS runners) with zero `/tmp` production defaults:\n- `STOR-01` (`/var/lib/kanban/data`, `kanban_data`): Standalone persistent root.\n- `STOR-02` (`/var/lib/kanban/data/attachments`, `attachments_data`): Content-addressed `sha256/aa/bb/<64hex>` blobs for attachments, icons, and avatars.\n- `STOR-03` (`/var/lib/kanban/data/git-mirrors`, `git_mirrors_data`): Bare git mirrors shared between `kanban-api` and `agent-runtime`.\n- `STOR-04` (`/var/lib/kanban/data/backups`, `backups_data`): Encrypted `.kbbak`/`.kbkp` snapshots.\n- `STOR-05` (`/var/lib/kanban/data/imports`, `imports_data`): Staged external import bundles.\n- `STOR-06` (`/var/lib/kanban/data/secrets/keyring.json`): Root symmetric keys (`MASTER_KEK`, `KB_AUTH_PEPPER`, `SESSION_HMAC_KEY`), carried over on DB restore without regenerating root keys.\n- `STOR-07` (`/run/kanban`, `tmpfs`): Ephemeral runtime sockets, `standalone_status.json`, and `setup_token`.\n- `STOR-08` (`/var/lib/kanban-runner`, `runner_state_data`): Remote mTLS `agent-runner` enrollment state.\n\n---\n\n## Supply Chain Integrity and Permissive Licensing\n\nEvery dependency in the stack meets enterprise procurement and licensing standards:\n- **Pure Apache-2.0:** All platform source code, libraries, and build targets ship under Apache-2.0.\n- **Zero Copyleft Runtime Dependencies:** CI audits the dependency graph to reject `GPL`, `AGPL`, `LGPL`, and `SSPL` runtime packages.\n- **Pinned Lockfiles:** Python dependencies (`pyproject.toml` / `uv.lock`) and JavaScript packages (`package.json` / `pnpm-lock.yaml`) are locked with exact cryptographic hashes.\n"
  },
  {
    "slug": "object-graph-and-link-auditing-architecture",
    "title": "How Connected Tickets, Docs, and Link Auditing Work",
    "category": "architectural",
    "track": "Security, API & Architecture",
    "subtrack": "Universal Object Graph & Auditing",
    "audience": "Database Engineers & Core Architects",
    "order": 29,
    "summary": "Fragmented foreign keys across tickets, documents, and sprints break silently whenever items are deleted, archived, or moved between projects. \ud83d\udc4dkanban stores every entity on a unified UUIDv7 object spine with 16 typed, workspace-scoped relationships and an automated Link Auditor that detects, inspects, and purges broken edges with full forensic audit trails.",
    "sections": [
      {
        "id": "overview",
        "title": "Overview",
        "level": 2
      },
      {
        "id": "the-unified-object-spine-architecture",
        "title": "The Unified Object Spine Architecture",
        "level": 2
      },
      {
        "id": "key-spine-invariants",
        "title": "Key Spine Invariants",
        "level": 3
      },
      {
        "id": "the-16-typed-object-relationships",
        "title": "The 16 Typed Object Relationships",
        "level": 2
      },
      {
        "id": "invalid-object-link-auditor-and-purger",
        "title": "Invalid Object Link Auditor and Purger",
        "level": 2
      },
      {
        "id": "the-7-class-invalid-link-detection-matrix",
        "title": "The 7-Class Invalid Link Detection Matrix",
        "level": 3
      },
      {
        "id": "audited-purging-and-two-stage-remediation",
        "title": "Audited Purging and Two-Stage Remediation",
        "level": 3
      },
      {
        "id": "admin-link-auditor-studio-adminlink-auditor",
        "title": "Admin Link Auditor Studio (/admin/link-auditor)",
        "level": 2
      },
      {
        "id": "seven-class-breakdown-cards",
        "title": "1. Seven-Class Breakdown Cards",
        "level": 3
      },
      {
        "id": "inspect-link-drawer",
        "title": "2. Inspect Link Drawer",
        "level": 3
      },
      {
        "id": "audited-purge-modal",
        "title": "3. Audited Purge Modal",
        "level": 3
      },
      {
        "id": "postgresql-issue-copy-and-subtree-graph-synthesis",
        "title": "PostgreSQL Issue Copy and Subtree Graph Synthesis",
        "level": 2
      },
      {
        "id": "state-deletion-and-dependency-remapping",
        "title": "State Deletion and Dependency Remapping",
        "level": 2
      },
      {
        "id": "pre-delete-reverse-audit-inspection",
        "title": "1. Pre-Delete Reverse-Audit Inspection",
        "level": 3
      },
      {
        "id": "non-bypassable-hard-deletion-blocks",
        "title": "2. Non-Bypassable Hard Deletion Blocks",
        "level": 3
      },
      {
        "id": "dependency-remapping-rules",
        "title": "3. Dependency Remapping Rules",
        "level": 3
      }
    ],
    "content": "# How Connected Tickets, Docs, and Link Auditing Work\n\nFragmented foreign keys across tickets, documents, and sprints break silently whenever items are deleted, archived, or moved between projects. \ud83d\udc4dkanban stores every entity on a unified UUIDv7 object spine with 16 typed, workspace-scoped relationships and an automated Link Auditor that detects, inspects, and purges broken edges with full forensic audit trails.\n\n---\n\n## Overview\n\nTraditional project trackers rely on ad-hoc join tables connecting tickets, documents, and attachments, leading to dangling pointers, orphaned files, and accidental cross-workspace leaks. \ud83d\udc4dkanban solves this with the **Universal Object Graph (UOG)**: every major entity inherits from a unified object spine, and every relationship is stored as a typed, bidirectional, audited graph edge.\n\n---\n\n## The Unified Object Spine Architecture\n\nThe Universal Object Graph defines 10 canonical object kinds (`ObjectKind` in `database/models/base.py`: `ISSUE`, `STICKY`, `DOC`, `USER`, `PROJECT`, `CYCLE`, `MODULE`, `VIEW`, `PAGE`, `SCM_ARTIFACT`) anchored to the object spine (`database/models/spine.py`):\n\n```mermaid\nflowchart TD\n    Spine[\"Universal Object Spine - UUIDv7, entity_kind (10 ObjectKind values), workspace_id, ACLs\"]\n    \n    Spine --> Issue[\"ISSUE\"]\n    Spine --> Doc[\"DOC\"]\n    Spine --> Sticky[\"STICKY\"]\n    Spine --> Cycle[\"CYCLE\"]\n    Spine --> Module[\"MODULE\"]\n    Spine --> View[\"VIEW\"]\n    Spine --> Page[\"PAGE\"]\n    Spine --> Project[\"PROJECT\"]\n    Spine --> User[\"USER\"]\n    Spine --> ScmArtifact[\"SCM_ARTIFACT\"]\n```\n\n![Object Graph popover on KAN-1 showing outbound BLOCKS link and one-click link copying](images/19-link-graph-popover.png)\n\n### Key Spine Invariants\n1. **Monotonic UUIDv7 Identifiers:** All objects use UUIDv7 keys, delivering temporal ordering, B-tree index locality, and fast insert throughput in PostgreSQL.\n2. **Mandatory Tenant Boundary:** Every spine row requires a `workspace_id`. Cross-workspace objects cannot exist in the spine.\n3. **Canonical UTF-8 Markdown Content:** Textual fields store normalized Markdown exclusively.\n\n---\n\n## The 16 Typed Object Relationships\n\nAll inter-object edges live in the centralized `object_links` table typed by the canonical `LinkKind` enum (`database/models/base.py`), covering dependency, hierarchy, planning, knowledge promotion, and SCM traceability relationships:\n\n| `LinkKind` Value | Inbound / Inverse | Typical Entity Pairs | Semantic Meaning |\n| :--- | :--- | :--- | :--- |\n| **`BLOCKS`** | `BLOCKED_BY` | `ISSUE` -> `ISSUE` | Dependency blocker preventing completion. |\n| **`BLOCKED_BY`** | `BLOCKS` | `ISSUE` -> `ISSUE` | Dependent item waiting on prerequisite. |\n| **`RELATES_TO`** | `RELATES_TO` | Any -> Any | Non-blocking topical association. |\n| **`DUPLICATES`** | `DUPLICATES` | `ISSUE` -> `ISSUE` | Identifies redundant work items. |\n| **`PARENT_OF`** | Parent/child hierarchy | `ISSUE` -> `ISSUE`, `DOC` -> `DOC` | Hierarchical parent-child composition. |\n| **`ASSIGNED_TO`** | Assignee edge | `ISSUE` -> `USER` | Links work item to assigned human or service principal. |\n| **`IN_CYCLE`** | Cycle membership | `ISSUE` -> `CYCLE` | Associates a work item with a time-boxed sprint cycle. |\n| **`IN_MODULE`** | Module membership | `ISSUE` -> `MODULE` | Groups work items into a functional milestone module. |\n| **`PROMOTED_TO_DOC`** | `DERIVED_FROM_STICKY` | `STICKY` -> `DOC` | Captures forward promotion from ideation sticky to structured doc. |\n| **`VERIFIED_BY_DOC`** | Verification reference | `ISSUE` -> `DOC` | Links an issue to verification documentation. |\n| **`DERIVED_FROM_STICKY`** | `PROMOTED_TO_DOC` | `DOC` -> `STICKY` | Points back to source ideation sticky. |\n| **`EMBEDS_OBJECT`** | Embedded reference | `DOC`/`ISSUE` -> Any | Tracks embedded UOG object citations. |\n| **`GOVERNED_BY_VIEW`** | View governance | `PROJECT`/`ISSUE` -> `VIEW` | Associates saved views and filter governance edges. |\n| **`IMPLEMENTED_IN_PR`** | SCM PR provenance | `ISSUE` -> `SCM_ARTIFACT` | Connects a ticket to its implementing pull request. |\n| **`REFERENCED_BY_COMMIT`** | SCM commit provenance | `ISSUE` -> `SCM_ARTIFACT` | Tracks commit references citing a ticket key. |\n| **`TRACKED_ON_BRANCH`** | SCM branch provenance | `ISSUE` -> `SCM_ARTIFACT` | Links a ticket to its active Git development branch. |\n\n---\n\n## Invalid Object Link Auditor and Purger\n\nSoft deletes, project migrations, and permission changes can leave stale or policy-violating edges over time. Instead of silently dropping links or exposing restricted titles, \ud83d\udc4dkanban runs an automated **Invalid Object Link Auditor** (`database/auditor/`).\n\n### The 7-Class Invalid Link Detection Matrix\n\nThe auditor scans `object_links` and classifies defects into 7 `InvalidLinkReason` categories:\n\n```mermaid\nflowchart LR\n    Scan[\"Auditor Background Worker\"] --> Check{\"Analyze object_links\"}\n    Check --> C1[\"1. DANGLING_SOURCE\"]\n    Check --> C2[\"2. DANGLING_TARGET\"]\n    Check --> C3[\"3. SOFT_DELETED_ENDPOINT\"]\n    Check --> C4[\"4. ARCHIVED_POLICY_VIOLATION\"]\n    Check --> C5[\"5. TYPE_MATRIX_VIOLATION\"]\n    Check --> C6[\"6. CROSS_WORKSPACE_LEAK\"]\n    Check --> C7[\"7. PERMISSION_SEVERED\"]\n    \n    C1 --> Remediate[\"Remediation Action\"]\n    C2 --> Remediate\n    C3 --> Remediate\n    C4 --> Remediate\n    C5 --> Remediate\n    C6 --> Remediate\n    C7 --> Remediate\n    \n    Remediate --> ScanRep[\"POST /api/v1/admin/object-links:audit\"]\n    Remediate --> PurgeRep[\"POST /api/v1/admin/object-links:purge\"]\n```\n\n1. **`DANGLING_SOURCE`:** The source object ID does not exist in the active universal object spine.\n2. **`DANGLING_TARGET`:** The target object ID does not exist or has been hard-deleted.\n3. **`SOFT_DELETED_ENDPOINT`:** One or both endpoints reference an object soft-deleted beyond the retention window.\n4. **`ARCHIVED_POLICY_VIOLATION`:** The link connects an active entity to an archived entity in violation of project archiving policy.\n5. **`TYPE_MATRIX_VIOLATION`:** The relation violates the registered link type matrix allowlist.\n6. **`CROSS_WORKSPACE_LEAK`:** Source and target objects belong to different workspaces, violating multi-tenant isolation.\n7. **`PERMISSION_SEVERED`:** Link endpoints span access boundaries where caller or entity permissions were severed.\n\n### Audited Purging and Two-Stage Remediation\n\nAdministrators inspect and clean graph defects through AAL2-protected APIs and the visual studio at `/admin/link-auditor`:\n- **Audit Scan:** `POST /api/v1/admin/object-links:audit` traverses `object_links` and returns breakdown counts by invalidity reason.\n- **Audited Purge:** `POST /api/v1/admin/object-links:purge` accepts `audit_ids` (`1` to `200` UUIDs) and a mandatory `reason` (`10` to `500` characters), returning `purged_count` and emitting immutable `INVALID_OBJECT_LINK_PURGED` events into the hash-chained `activity_records` ledger.\n\n```bash\n# Run link audit integrity scan via REST API\ncurl -X POST https://kanban.example.com/api/v1/admin/object-links:audit \\\n  -H \"Authorization: Bearer <ADMIN_TOKEN>\"\n\n# Execute audited purge of corrupted links with mandatory reason (>=10 chars)\ncurl -X POST https://kanban.example.com/api/v1/admin/object-links:purge \\\n  -H \"Authorization: Bearer <ADMIN_TOKEN>\" \\\n  -H \"Content-Type: application/json\" \\\n  -d '{\"audit_ids\": [\"0192e4a1-0000-7000-8000-000000000001\"], \"reason\": \"Monthly maintenance cycle\"}'\n```\n\nEvery purged link writes operator ID, timestamp, and violation class to `audit_ledger` for compliance review.\n\n![Delete Blast Radius confirmation modal showing affected tickets, sub-tasks, and linked records before deletion](images/20-delete-blast-radius.png)\n\n---\n\n## Admin Link Auditor Studio (`/admin/link-auditor`)\n\nWorkspace and Server Administrators can inspect and purge flagged graph edges interactively at `/admin/link-auditor`.\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor Admin as Workspace / Server Admin (AAL2)\n    participant Studio as Link Auditor Studio (/admin/link-auditor)\n    participant Drawer as Inspect Link Drawer\n    participant Modal as 2-Stage Purge Modal\n    participant Engine as Auditor Engine and DB\n\n    Admin->>Studio: Navigate to /admin/link-auditor\n    Studio->>Engine: Run Integrity Scan across object_links\n    Engine-->>Studio: Return breakdown counts and keyset-paginated invalid links\n    Admin->>Studio: Click Inspect on flagged link\n    Studio->>Drawer: Open Inspect Link Drawer (source, target, violation rationale)\n    Admin->>Studio: Click Purge Selected Links\n    Studio->>Modal: Open 2-Stage Purge Confirmation Modal\n    Modal->>Admin: Require typed confirmation and reason\n    Admin->>Modal: Submit cryptographic confirmation\n    Modal->>Engine: Atomic DELETE invalid links and INSERT audit_ledger\n    Engine-->>Studio: Links purged - real-time table update\n```\n\n![Invalid Object Link Auditor and Purger studio showing 7 anomaly counters and flagged links](images/46-admin-link-auditor.png)\n\n### 1. Seven-Class Breakdown Cards\nThe top summary row tracks live counts across all 7 anomaly classes:\n- **Dangling Source:** Source entity is missing from the universal object spine.\n- **Dangling Target:** Target entity does not exist or was permanently removed.\n- **Soft-Deleted Endpoint:** Endpoint entity is soft-deleted while the edge remains active.\n- **Archived Policy Violation:** Edge connects an active entity to an archived entity against policy.\n- **Cross-Workspace Leak:** Edge crosses workspace boundaries without a multi-tenant grant.\n- **Type Matrix Violation:** Edge pairs entity kinds prohibited by the type matrix.\n- **Permission Severed:** Access boundary severed between linked entities.\n\n### 2. Inspect Link Drawer\nClicking **Inspect** on any flagged row opens a forensic drawer showing endpoint metadata, timestamps, link provenance, and violation rationale:\n\n![Inspect Link Drawer displaying source and target object details and violation rationale](images/47-admin-link-auditor-inspect-drawer.png)\n\n### 3. Audited Purge Modal\nPurging invalid links requires two-stage confirmation:\n- Displays exact counts of affected links and entity keys.\n- Requires an explicit audit reason recorded permanently in `audit_ledger`.\n- Executes inside an atomic PostgreSQL transaction with SHA-256 hash-chained audit entries.\n\n![Audited Purge confirmation modal requiring a mandatory audit reason](images/48-admin-link-auditor-purge-modal.png)\n\n---\n\n## PostgreSQL Issue Copy and Subtree Graph Synthesis\n\nCloning tickets, nested sub-tasks, and attachments uses an atomic, permission-checked PostgreSQL and service pipeline (`kanban/services/issue_copy.py` and `p3_08_issue_copy.up.sql`):\n\n1. **Authorization Gate:** Requires `Capability.VIEW` (`0x01`) on the source issue and `Capability.EDIT` (`0x04`) on the target project; missing permissions fail closed with `404` or `403`.\n2. **Subtree Traversal and Fail-Closed Pruning:** Calls `issues_get_copy_subtrees(p_root_id uuid)` (`SECURITY DEFINER`, `ltree` depth `<= 6`) and evaluates `app_has_object_capability(r.id, 1)` per descendant. Restricted sub-issues are pruned fail-closed and counted in `skipped.restricted_sub_issues` without leaking titles.\n3. **Safety Caps:** Enforces `MAX_READABLE_ISSUES_LIMIT = 200` to bound memory and transaction latency during deep tree copies.\n4. **Agent-Safe Sequence Allocation:** Calls `allocate_issue_sequences(p_project_id, p_count, false)` (`p4_24_agent_safe_sequences.up.sql`) to skip distracting numbers (`13`, `69`, `88`, `404`, `420`, `666`, `1337`, `1488`) when `skip_loaded_sequence_numbers` is enabled, recording `SEQUENCE_SKIPPED` ledger entries.\n5. **Atomic Savepoint Registration:** Executes inside `session.begin_nested()`, registers spine rows via `register_object(CAST('issue' AS object_kind), ...)`, optionally copies attachments and `RELATES_TO` edges, and emits `ISSUE_CREATED` and `ISSUE_COPIED` activity events.\n\n---\n\n## State Deletion and Dependency Remapping\n\n<a id=\"state-deletion\"></a>\n\nDeleting a workflow state or label affects active tickets, automation hooks, and saved views. Rather than letting cascade deletes break filters or orphan hooks, \ud83d\udc4dkanban enforces pre-delete reverse-auditing and atomic remapping via `DeleteAuditModal`.\n\n### 1. Pre-Delete Reverse-Audit Inspection\n\nBefore deletion, the UI requests `/api/v1/projects/:key/states/:id/audit-impact` to measure the full blast radius:\n- **Active Issues:** Count and sample keys of active work items assigned to the state.\n- **Automation Hooks:** Enabled and disabled workflow hooks referencing `from_state_id` or `to_state_id`.\n- **In-Flight Executions:** Background transitions currently running.\n- **Historical Executions:** Past execution records requiring referential integrity.\n- **Saved Views:** Project and personal filter views referencing the state.\n\n### 2. Non-Bypassable Hard Deletion Blocks\n\nDeletion fails closed under three safety invariants:\n- **`DEFAULT_STATE`:** The state is the project's default intake state. Reassign the default first.\n- **`LAST_STATE_IN_GROUP`:** The state is the sole remaining state in its workflow group (`backlog`, `unstarted`, `started`, `completed`, `cancelled`).\n- **`TRANSITION_IN_FLIGHT`:** Background workflow transition helpers or AI QA gates are currently executing against issues in this state.\n\n### 3. Dependency Remapping Rules\n\nWhen dependencies exist, administrators select an eligible replacement state within the project:\n- **Issue Reassignment:** All issues in the deleted state move atomically to the replacement state.\n- **Saved Filter Views:** Queries referencing the deleted state are inspected so boards and dashboards stay valid.\n- **Workflow Hook Migration:** Enabling `migrate_hooks: true` remaps inbound and outbound transition rules to the replacement state; otherwise, active hooks must be reassigned or disabled first.\n- **Audited Ledger Trail:** State removal and remapping commit inside one PostgreSQL transaction, writing structured records to `audit_ledger`.\n"
  },
  {
    "slug": "real-time-updates-and-websockets",
    "title": "Real-Time Board Sync and WebSocket Resilience",
    "category": "architectural",
    "track": "Security, API & Architecture",
    "subtrack": "WebSockets & Realtime Sync",
    "audience": "Realtime Systems & Network Engineers",
    "order": 30,
    "summary": "Distributed engineering teams and background AI reviewers cannot wait on manual page refreshes when cards move or verification gates finish. \ud83d\udc4dkanban delivers sub-50ms permission-filtered board updates over `/ws`, automatically downgrades to Server-Sent Events (`/sse`) behind strict corporate proxies, and replays missed events cleanly after laptop sleep or VPN reconnects.",
    "sections": [
      {
        "id": "overview",
        "title": "Overview",
        "level": 2
      },
      {
        "id": "websocket-hub-architecture",
        "title": "WebSocket Hub Architecture",
        "level": 2
      },
      {
        "id": "connection-security-and-rate-limiting-controls",
        "title": "Connection Security and Rate-Limiting Controls",
        "level": 2
      },
      {
        "id": "strict-origin-and-csrf-validation",
        "title": "1. Strict Origin and CSRF Validation",
        "level": 3
      },
      {
        "id": "session-authentication-and-privilege-resolution",
        "title": "2. Session Authentication and Privilege Resolution",
        "level": 3
      },
      {
        "id": "maximum-16-concurrent-connections-per-principal",
        "title": "3. Maximum 16 Concurrent Connections per Principal",
        "level": 3
      },
      {
        "id": "channel-subscription-and-event-model",
        "title": "Channel Subscription and Event Model",
        "level": 2
      },
      {
        "id": "core-broadcast-events",
        "title": "Core Broadcast Events",
        "level": 3
      },
      {
        "id": "client-resilience-and-reconnection-strategy",
        "title": "Client Resilience and Reconnection Strategy",
        "level": 2
      }
    ],
    "content": "# Real-Time Board Sync and WebSocket Resilience\n\nDistributed engineering teams and background AI reviewers cannot wait on manual page refreshes when cards move or verification gates finish. \ud83d\udc4dkanban delivers sub-50ms permission-filtered board updates over `/ws`, automatically downgrades to Server-Sent Events (`/sse`) behind strict corporate proxies, and replays missed events cleanly after laptop sleep or VPN reconnects.\n\n---\n\n## Overview\n\nWhen a developer drags a card on the board, posts a comment, or triggers an automated QA gate, every teammate viewing that workspace sees the update immediately. \ud83d\udc4dkanban's **Real-Time WebSocket Hub** (`kanban/realtime/hub.py` and `kanban/api/ws.py`) enforces origin checks, principal connection limits, and row-level permission filtering before fanning out any event.\n\n---\n\n## WebSocket Hub Architecture\n\n```mermaid\nflowchart TD\n    subgraph Clients[\"Subscribed Clients\"]\n        Browser[\"Browser Clients (Chrome / Firefox / Safari)\"]\n        Agents[\"Autonomous Agents and IDE Integrations\"]\n    end\n\n    subgraph Gateway[\"Realtime Ingress (/ws, /api/v1/ws, /sse)\"]\n        Ingress[\"FastAPI WebSocket and SSE Handlers - Origin check, auth resolution, 16-conn limit\"]\n    end\n\n    subgraph Router[\"Realtime Hub Event Router\"]\n        Hub[\"Hub Event Router (kanban/realtime/hub.py) - workspace:{id}, project:{id}, issue:{id}, doc:{id}\"]\n    end\n\n    subgraph Surfaces[\"Live UI Surfaces\"]\n        BoardUI[\"Board View - Instant Card Moves (<12ms)\"]\n        DrawerUI[\"Ticket Drawer - Live Activity and Gate Timers\"]\n        StickyUI[\"Stickies Grid - Collaborative Autosave\"]\n    end\n\n    Browser --> Ingress\n    Agents --> Ingress\n    Ingress --> Hub\n    Hub --> BoardUI\n    Hub --> DrawerUI\n    Hub --> StickyUI\n```\n\n![Board view on tablet viewport reflecting live column moves and state badges](images/30-responsive-tablet-layout.png)\n\n---\n\n## Connection Security and Rate-Limiting Controls\n\nPersistent bidirectional sockets can be abused for denial-of-service or cross-origin event eavesdropping if left unguarded. \ud83d\udc4dkanban enforces three transport controls:\n\n### 1. Strict Origin and CSRF Validation\nDuring the WebSocket upgrade handshake (`GET /ws` or `/api/v1/ws`), the server checks the incoming `Origin` header against `settings.allowed_origins` and rejects untrusted origins with HTTP `403 Forbidden`. When corporate proxies block WebSocket upgrades, clients automatically fall back to Server-Sent Events (`GET /sse`).\n\n### 2. Session Authentication and Privilege Resolution\n- `/ws` and `/sse` connections authenticate via encrypted session cookies (`__Host-kb_session`) or scoped Bearer API tokens.\n- Anonymous connections are rejected fail-closed.\n- Upon upgrade, the hub binds the caller's principal ID, workspace, and project memberships so events never leak across tenant boundaries.\n\n### 3. Maximum 16 Concurrent Connections per Principal\nTo prevent browser tab floods or socket exhaustion:\n- `ConnectionManager` tracks active sockets per `principal_id`.\n- Connections exceeding `16` concurrent WebSockets per user or service principal are closed with status code `4429 Too Many Connections`, and frames exceeding `64 KiB` are rejected (`WS_CLOSE_FRAME_TOO_LARGE`).\n\n---\n\n## Channel Subscription and Event Model\n\nClients subscribe only to the channels needed for their active route, minimizing fan-out bandwidth:\n\n| Channel Pattern | Granularity | Typical Subscribers | Broadcast Events |\n| :--- | :--- | :--- | :--- |\n| **`workspace:{workspace_id}`** | Workspace | Active workspace members | `project.created`, system announcements, `sticky.*` grid updates. |\n| **`project:{project_id}`** | Project | Users viewing Board, List, Table, Calendar, or Timeline | `issue.created`, `issue.updated`, `issue.transitioned`, `issue.moved`, `issue.deleted`, `cycle.*`, `module.*`. |\n| **`issue:{issue_id}`** | Ticket | Users viewing Ticket Peek Drawer or Fullscreen Issue View | `comment.*`, `workflow.gate.*`, `issue.updated`, `assignee.*`. |\n| **`doc:{id}`** | Document | Users viewing or editing project documentation | `doc.updated`, `doc.page.created`, `doc.page.updated`, `doc.page.deleted`. |\n\n### Core Broadcast Events\n\n- **`issue.moved`:** Dispatched when a card changes column state or swimlane rank, carrying `state_id`, previous state, sort rank, and initiating operator.\n- **`issue.created`:** Dispatched when a new work item enters a project.\n- **`issue.updated`:** Broadcasts property, label, assignee, or description updates.\n- **`issue.transitioned`:** Broadcasts workflow state transitions across views.\n- **`issue.deleted`:** Broadcasts work item archive or removal events.\n- **`workflow.gate.*`:** Broadcasts async AI gate lifecycle transitions (`pending_agent_gate`, `vetoed`, `approved`) so cards update countdown timers and snap back smoothly on veto.\n- **`comment.*`:** Broadcasts discussion replies, edits, and mentions.\n- **`sticky.*`:** Broadcasts color changes, text edits, and doc promotions on the stickies grid.\n\n---\n\n## Client Resilience and Reconnection Strategy\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor User as Connected Operator\n    participant Client as React 19 WebSocket Client\n    participant Hub as Realtime Hub\n    participant DB as PostgreSQL Ledger\n\n    Note over Client,Hub: Normal Operation (Receiving Events)\n    Hub->>Client: Event issue.moved (seq 42)\n    Note over Client,Hub: Network Partition / Laptop Lid Closed\n    Client->>Client: Connection Lost - Activate Reconnecting Pill\n    Note over Client,Hub: Network Restored\n    Client->>Hub: Reconnect Handshake and Resume (last_seq 42)\n    Hub->>DB: Query Activity Ledger WHERE seq > 42\n    DB-->>Hub: Return Events [seq 43, 44, 45]\n    Hub-->>Client: Replay Catch-Up Events [43, 44, 45]\n    Client->>Client: Update State Store and Set Status Pill to Connected\n```\n\nDeveloper laptops routinely switch Wi-Fi networks, suspend, or renegotiate VPN tunnels. The \ud83d\udc4dkanban web client handles transient drops automatically:\n- **Exponential Backoff with Full Jitter:** Reconnection starts at `500ms` and doubles with full jitter up to a maximum `15-second` (`15000ms`) retry cap to prevent thundering herd reconnect storms.\n- **Automatic SSE Fallback:** After `3` consecutive failed WebSocket attempts (`WS_FAILURES_BEFORE_SSE = 3`), the client automatically switches to Server-Sent Events (`/sse`).\n- **Monotonic Event Sequence Catch-Up:** Every event includes a monotonically increasing `seq` integer so reconnecting clients request missed events since their last acknowledged `seq` without manual refreshes.\n- **Visual Connection Pill:** A subtle status indicator reports live connectivity (`Connected`, `Reconnecting`, `Offline`).\n\n![Board view showing real-time async agent gate countdowns, vetoed red indicator, and approved green badges](images/16-async-agent-gate-states.png)\n"
  },
  {
    "slug": "markdown-sanitization-and-media-security",
    "title": "Markdown Sanitization, Paste Protection, and Image Proxy",
    "category": "architectural",
    "track": "Security, API & Architecture",
    "subtrack": "Markdown Sanitization & Media Proxy",
    "audience": "Application Security Engineers",
    "order": 31,
    "summary": "Storing raw HTML or proprietary rich-text JSON exposes teams to stored XSS, invisible paste-jacking prompt injections, and broken exports, while loading external images directly from a browser leaks employee IP addresses. \ud83d\udc4dkanban stores 100% portable UTF-8 Markdown, strips hidden-DOM paste payloads at ingestion, renders Mermaid diagrams inside isolated Web Workers, and routes external images through a DNS-pinned SSRF-defended proxy.",
    "sections": [
      {
        "id": "overview",
        "title": "Overview",
        "level": 2
      },
      {
        "id": "ingestion-sanitization-architecture",
        "title": "Ingestion Sanitization Architecture",
        "level": 2
      },
      {
        "id": "unicode-lone-surrogate-rejection",
        "title": "1. Unicode Lone Surrogate Rejection",
        "level": 3
      },
      {
        "id": "hidden-dom-paste-jacking-defense",
        "title": "2. Hidden-DOM Paste-Jacking Defense",
        "level": 3
      },
      {
        "id": "lossless-markdown-normalization",
        "title": "3. Lossless Markdown Normalization",
        "level": 3
      },
      {
        "id": "safe-media-and-client-side-rendering",
        "title": "Safe Media and Client-Side Rendering",
        "level": 2
      },
      {
        "id": "client-side-mermaid-diagrams-beautiful-mermaid",
        "title": "Client-Side Mermaid Diagrams (beautiful-mermaid)",
        "level": 3
      },
      {
        "id": "vector-graphics-and-svg-sandboxing",
        "title": "Vector Graphics and SVG Sandboxing",
        "level": 3
      },
      {
        "id": "media-proxying-mediaviewport-and-ssrf-protection",
        "title": "Media Proxying, <MediaViewport>, and SSRF Protection",
        "level": 3
      }
    ],
    "content": "# Markdown Sanitization, Paste Protection, and Image Proxy\n\nStoring raw HTML or proprietary rich-text JSON exposes teams to stored XSS, invisible paste-jacking prompt injections, and broken exports, while loading external images directly from a browser leaks employee IP addresses. \ud83d\udc4dkanban stores 100% portable UTF-8 Markdown, strips hidden-DOM paste payloads at ingestion, renders Mermaid diagrams inside isolated Web Workers, and routes external images through a DNS-pinned SSRF-defended proxy.\n\n---\n\n## Overview\n\n\ud83d\udc4dkanban enforces a strict **Canonical Markdown Pipeline**:\n- **Canonical UTF-8 Markdown Only:** Tickets, stickies, doc pages, and comments persist exclusively as canonical UTF-8 Markdown with zero raw HTML stored in PostgreSQL.\n- **Hostile Input Sanitization:** Pre-encoding validators reject malformed UTF-16 surrogates and strip hidden-DOM paste-jacking payloads at the API boundary.\n- **Isolated Client Rendering:** Syntax highlighting, Mermaid diagram compilation, and SVG rendering execute inside sandboxed browser boundaries without DOM or cookie access.\n\n---\n\n## Ingestion Sanitization Architecture\n\n```mermaid\nflowchart TD\n    Input[\"User Input / Clipboard / API Payload\"] --> Surrogate[\"Unicode Surrogate Guard - rejects 0xD800 to 0xDFFF lone surrogates\"]\n    Surrogate --> DOMPrune[\"Hidden-DOM Paste-Jacking Pruner - strips zero-width chars and hidden CSS nodes\"]\n    DOMPrune --> Normalizer[\"Auto-Format Conversion Engine - normalizes Plain Text, Markdown, or HTML to CommonMark\"]\n    Normalizer --> DB[\"PostgreSQL Universal Object Graph - Clean UTF-8 Canonical Markdown\"]\n```\n\n### 1. Unicode Lone Surrogate Rejection\n\nPostgreSQL text columns require valid UTF-8. Malicious or corrupted payloads containing UTF-16 lone surrogates (`0xD800` through `0xDFFF`) cannot encode to UTF-8 and can crash or desynchronize downstream parsers.\n\nThe `unicode_guard` validator inspects incoming strings before `.encode(\"utf-8\")`:\n\n```python\nfor char in content:\n    if 0xD800 <= ord(char) <= 0xDFFF:\n        raise HTTPException(\n            status_code=422,\n            detail={\"error\": \"INVALID_UTF8_SURROGATE\", \"codepoint\": hex(ord(char))}\n        )\n```\n\n### 2. Hidden-DOM Paste-Jacking Defense\n\nAttackers craft pages where copying a seemingly harmless snippet silently injects hidden HTML commands or invisible LLM prompt instructions onto the user's clipboard.\n\nThe `hidden_dom` pruner sanitizes clipboard HTML prior to persistence:\n- Drops elements styled with `display: none`, `visibility: hidden`, `opacity: 0`, or off-screen positioning.\n- Strips non-printable zero-width characters (`\\u200B`, `\\u200C`, `\\u200D`, `\\uFEFF`) used for hidden steganographic prompt injection.\n\n### 3. Lossless Markdown Normalization\n\nWhen rich text, spreadsheets, or HTML tables are pasted into the editor, the normalizer converts structures into clean CommonMark pipe tables, fenced code blocks, and nested lists before saving.\n\n---\n\n## Safe Media and Client-Side Rendering\n\nEngineering specs require architecture diagrams, screenshots, and vector graphics without sacrificing browser isolation.\n\n![Markdown editor rendering live Mermaid flowchart alongside Sparkle inline AI completion](images/12-editor-mermaid-and-sparkle.png)\n\n### Client-Side Mermaid Diagrams (`beautiful-mermaid`)\n\nMermaid fenced blocks (` ```mermaid ... ``` `) compile and render locally inside the browser:\n- **Web Worker Isolation:** Diagram layout and SVG generation execute inside a dedicated Web Worker.\n- **Zero DOM Access:** The worker thread has zero access to document DOM nodes, session cookies, or local storage.\n- **Instant Live Preview:** Diagram previews update immediately as authors type.\n\n![Fullscreen ticket view displaying a rendered interactive Mermaid workflow diagram with pan and zoom controls](images/31-mermaid-rendered-ticket.png)\n\n### Vector Graphics and SVG Sandboxing\n\nUploaded or embedded SVGs can hide `<script>` elements, `<foreignObject>` tags, or inline event handlers (`onload`, `onerror`):\n- SVGs are sanitized server-side on upload to strip scripts, external references, and dangerous tags, enforcing DAG expansion bounds against billion-laughs payloads.\n- In the browser, SVGs render inside sandboxed `<img>` tags or `<iframe>` containers where script execution is disabled.\n\n### Media Proxying, `<MediaViewport>`, and SSRF Protection\n\nExternal Markdown image URLs load through a hardened server-side proxy and render inside `<MediaViewport>` (`10% - 800%` pan/zoom, backdrop toggle, lightbox, and non-blocking error fallback):\n- **Dual-Auth Access (`sig`/`exp` OR Authenticated Session):** `GET /api/v1/media-proxy?u=<url>` requires either a valid HMAC-SHA256 signature (`sig` + `exp`[, `ws`]) OR an authenticated session/Bearer principal, failing closed (`401`/`403`) before any URL parsing or DNS resolution.\n- **Private Subnet Blocking & Bounded SSRF-Pinned Redirects:** After DNS resolution, the proxy pins the resolved socket IP and blocks loopback (`127.0.0.0/8`), link-local (`169.254.0.0/16`), and private RFC 1918 subnets (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), following at most `<= 3` SSRF-pinned redirects (`MAX_REDIRECT_HOPS = 3`). Split-horizon internal hosts can be explicitly allowlisted via `KANBAN_MEDIA_PROXY_ALLOWED_HOSTS`.\n- **IP Leak Prevention:** Fetching through the cookieless backend proxy prevents third-party image hosts from harvesting viewer IP addresses or browser fingerprints.\n- **Image Validation:** Magic-byte inspection ensures only genuine image MIME types (`image/png`, `image/jpeg`, `image/webp`, `image/gif`) are streamed back to clients.\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor Browser as User Browser\n    participant App as Media Proxy (GET /api/v1/media-proxy)\n    participant DNS as DNS Resolver and IP Validator\n    participant Ext as Remote Image Host\n\n    Browser->>App: GET /api/v1/media-proxy?u=<url>\n    App->>App: Verify HMAC (sig/exp) OR Authenticated Session\n    App->>DNS: Resolve Hostname to IP and Pin Socket (<= 3 redirects)\n    alt IP in RFC 1918 / Loopback / Link-Local (not allowlisted)\n        DNS-->>App: Rejected (SSRF Blocked)\n        App-->>Browser: 403 Forbidden (MediaViewport fallback)\n    else Public Internet IP\n        DNS-->>App: Approved Public IP\n        App->>Ext: GET Request (Strict Timeout and Size <= 10 MB)\n        Ext-->>App: Image Stream\n        App->>App: Verify Image Magic Bytes and MIME Type\n        App-->>Browser: Proxied Image (Cache-Control public, max-age=86400)\n    end\n```\n"
  },
  {
    "slug": "sandboxed-custom-scripts-and-json-limits",
    "title": "Sandboxed Custom Scripts and JSON Payload Limits",
    "category": "architectural",
    "track": "Security, API & Architecture",
    "subtrack": "Script Sandboxes & JSON Caps",
    "audience": "Security Architects & Sandbox Engineers",
    "order": 32,
    "summary": "Custom calculated fields and extensible APIs often become the fastest path to server-side request forgery, privilege escalation, or denial-of-service freezes. \ud83d\udc4dkanban isolates custom formulas and WebAssembly modules behind AAL2 cryptographic approvals, zero-network sandboxes (`Wasmtime` and `nsjail`), AST complexity caps, and iterative ASGI JSON size and depth guards.",
    "sections": [
      {
        "id": "overview",
        "title": "Overview",
        "level": 2
      },
      {
        "id": "admin-only-definition-security-gate",
        "title": "Admin-Only Definition Security Gate",
        "level": 2
      },
      {
        "id": "the-custom-fields-studio",
        "title": "The Custom Fields Studio",
        "level": 2
      },
      {
        "id": "studio-capabilities",
        "title": "Studio Capabilities",
        "level": 3
      },
      {
        "id": "test-execute-sandbox-modal",
        "title": "Test-Execute Sandbox Modal",
        "level": 2
      },
      {
        "id": "multi-tier-execution-sandbox-architecture",
        "title": "Multi-Tier Execution Sandbox Architecture",
        "level": 2
      },
      {
        "id": "tier-a-webassembly-runtime-wasmtime",
        "title": "Tier A: WebAssembly Runtime (Wasmtime)",
        "level": 3
      },
      {
        "id": "tier-b-hardened-container-jail-nsjail",
        "title": "Tier B: Hardened Container Jail (nsjail)",
        "level": 3
      },
      {
        "id": "ephemeral-scoped-tokens-and-tiered-privilege-escalation",
        "title": "Ephemeral Scoped Tokens and Tiered Privilege Escalation",
        "level": 2
      },
      {
        "id": "dual-control-principle",
        "title": "Dual-Control Principle",
        "level": 3
      },
      {
        "id": "admin-escalation-sandbox-approvals",
        "title": "Admin Escalation & Sandbox Approvals",
        "level": 2
      },
      {
        "id": "the-approval-lifecycle",
        "title": "The Approval Lifecycle",
        "level": 3
      },
      {
        "id": "cryptographic-signature-integrity-requirements",
        "title": "Cryptographic Signature & Integrity Requirements",
        "level": 3
      },
      {
        "id": "tier-b-nsjail-network-and-filesystem-policies",
        "title": "Tier B (nsjail) Network and Filesystem Policies",
        "level": 3
      },
      {
        "id": "wasm-module-sha-256-binding-and-manifest-integrity",
        "title": "Wasm Module SHA-256 Binding and Manifest Integrity",
        "level": 2
      },
      {
        "id": "postgresql-tamper-revocation-trigger",
        "title": "PostgreSQL Tamper-Revocation Trigger",
        "level": 3
      },
      {
        "id": "test-execute-security-and-re-entrancy-protection",
        "title": "Test-Execute Security and Re-entrancy Protection",
        "level": 2
      },
      {
        "id": "administrative-access-control",
        "title": "Administrative Access Control",
        "level": 3
      },
      {
        "id": "re-entrancy-and-recursion-blocking",
        "title": "Re-entrancy and Recursion Blocking",
        "level": 3
      },
      {
        "id": "formula-ast-execution-bounds-denial-of-service-defense",
        "title": "Formula AST Execution Bounds (Denial-of-Service Defense)",
        "level": 2
      },
      {
        "id": "static-ast-complexity-checks",
        "title": "Static AST Complexity Checks",
        "level": 3
      },
      {
        "id": "arithmetic-and-allocation-bounds",
        "title": "Arithmetic and Allocation Bounds",
        "level": 3
      },
      {
        "id": "global-asgi-json-limits-middleware",
        "title": "Global ASGI JSON Limits Middleware",
        "level": 2
      },
      {
        "id": "streaming-body-size-caps",
        "title": "Streaming Body Size Caps",
        "level": 3
      },
      {
        "id": "utf-16-lone-surrogate-rejection",
        "title": "UTF-16 Lone-Surrogate Rejection",
        "level": 3
      },
      {
        "id": "non-recursive-iterative-structural-validation",
        "title": "Non-Recursive Iterative Structural Validation",
        "level": 3
      },
      {
        "id": "client-side-safe-json-and-trusted-types",
        "title": "Client-Side Safe JSON and Trusted Types",
        "level": 2
      },
      {
        "id": "safe-json-parsing-safejsonparse",
        "title": "Safe JSON Parsing (safeJsonParse)",
        "level": 3
      },
      {
        "id": "unified-trusted-types-policy",
        "title": "Unified Trusted Types Policy",
        "level": 3
      },
      {
        "id": "verification-and-audit-matrix",
        "title": "Verification and Audit Matrix",
        "level": 2
      }
    ],
    "content": "# Sandboxed Custom Scripts and JSON Payload Limits\n\nCustom calculated fields and extensible APIs often become the fastest path to server-side request forgery, privilege escalation, or denial-of-service freezes. \ud83d\udc4dkanban isolates custom formulas and WebAssembly modules behind AAL2 cryptographic approvals, zero-network sandboxes (`Wasmtime` and `nsjail`), AST complexity caps, and iterative ASGI JSON size and depth guards.\n\n---\n\n## Overview\n\nModern teams need dynamic ticket metadata: computed SLA countdowns, risk badges, and release readiness scores. Permitting custom logic and arbitrary JSON payloads without hard boundaries exposes five attack vectors:\n1. **Unapproved Logic & Binary Tampering:** Swapping an approved Wasm binary or script definition after admin sign-off.\n2. **Re-entrant Privilege Escalation:** Invoking `test-execute`, `dry-run`, or `/mcp/*` endpoints recursively from inside a custom script.\n3. **AST CPU & Memory Exhaustion:** Freezing Python workers via giant exponentiation (`999999 ** 999999`), sequence multiplication, or deep syntax trees.\n4. **JSON Payload Bombs:** Exhausting server memory or overflowing stacks with deeply nested arrays (`[[[[...]]]]`), thousands of keys, or UTF-16 lone surrogates.\n5. **Browser Prototype Pollution & DOM XSS:** Polluting JavaScript prototypes via `__proto__` or `constructor` keys in parsed payloads.\n\n\ud83d\udc4dkanban neutralizes all five layers from the ASGI edge down to PostgreSQL triggers and browser sanitizers.\n\n---\n\n## Admin-Only Definition Security Gate\n\nOnly verified Server Administrators or Project Administrators with active Authenticator Assurance Level 2 (AAL2) verification can create, edit, or delete custom field scripts:\n- **Route Protection:** All custom field definition endpoints under `/api/v1/projects/{project_id}/custom-fields` declare `Depends(require_admin_aal2)`.\n- **Immutable Script Signatures:** Saving a scripted field records a canonical SHA-256 manifest digest (`manifest_sha256`). Any out-of-band tampering immediately invalidates execution.\n\n---\n\n## The Custom Fields Studio\n\nAdministrators manage custom fields visually at `/projects/:key/settings/custom-fields`.\n\n![Custom Fields Studio listing scripted fields and escalation status badges](images/slice5-custom-fields-studio-desktop-1440x900-light.png)\n\n### Studio Capabilities\n- **Field Types:** String, Integer, Float, Boolean, Date, Multi-Select, and Computed Script (Safe Formula, Tier A WebAssembly, or Tier B nsjail).\n- **Execution Engine Selection:** Pick between fast in-process WebAssembly (`Wasmtime`) or isolated Linux container execution (`nsjail`).\n- **Execution Badging:** Computed fields display a subtle status badge on the ticket properties rail showing evaluation status and latency.\n- **Pre-Commit Test Execution:** Test draft script logic against real sample ticket payloads before saving to production.\n\n![Custom Fields Editor configured for Tier A WebAssembly sandboxed execution](images/slice5-custom-fields-editor-tier-a-desktop-1440x900-light.png)\n\n---\n\n## Test-Execute Sandbox Modal\n\nBefore deploying a scripted field to active boards, administrators validate behavior inside an interactive test runner:\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor Admin as Project Admin (AAL2)\n    participant Studio as Custom Fields Studio\n    participant Modal as Test-Execute Modal\n    participant Sandbox as Wasm / nsjail Sandbox\n\n    Admin->>Studio: Author script source (e.g. risk calculation)\n    Admin->>Studio: Click Test-Execute\n    Studio->>Modal: Open Test-Execute Modal with sample ticket JSON\n    Admin->>Modal: Click Run Test\n    Modal->>Sandbox: Execute script against sample properties\n    Sandbox-->>Modal: Return evaluated output, execution time, stdout logs\n    Modal-->>Admin: Render live output pill preview (e.g. ELEVATED)\n```\n\n![Test Execute panel validating a Wasm risk evaluator against KAN-1 with 15.0 ms latency and truncated logs](images/53-custom-fields-test-execute.png)\n\nThe Test-Execute panel displays execution status, millisecond latency, rendered pill formatting, and truncated stdout logs so infinite loops or formatting bugs are caught prior to deployment.\n\n---\n\n## Multi-Tier Execution Sandbox Architecture\n\nWhen a work item is created or updated, active scripted fields run inside an isolated multi-tier runtime (`kanban/sandbox/`):\n\n```mermaid\nflowchart TD\n    Update[\"Work Item Updated - State or Properties Changed\"] --> Dispatcher[\"Sandbox Dispatcher (kanban/sandbox/)\"]\n    \n    Dispatcher -->|\"Lightweight Math / Formats\"| TierA[\"Tier A: Wasmtime Engine - Sub-ms, zero OS syscalls, 16 MB cap\"]\n    Dispatcher -->|\"Complex Logic / Scripts\"| TierB[\"Tier B: nsjail Container Jail - CLONE_NEWNET, read-only root, 5s / 512 MB cap\"]\n    \n    TierA --> Verify[\"Verify Computed Value vs Pydantic Schema\"]\n    TierB --> Verify\n    Verify --> Store[\"Recorded in work item properties JSONB\"]\n```\n\n![Ticket properties rail rendering live computed custom field values](images/36-rail-custom-fields.png)\n\n### Tier A: WebAssembly Runtime (`Wasmtime`)\n- Executes compiled WebAssembly modules in-process in under a millisecond.\n- Zero capability to open network sockets, touch host filesystems, or spawn subprocesses.\n- Hard 16 MB memory cap and instruction fuel limits prevent infinite loops.\n\n### Tier B: Hardened Container Jail (`nsjail`)\n- Isolates execution inside Linux kernel namespaces (`CLONE_NEWPID`, `CLONE_NEWNET`, `CLONE_NEWNS`).\n- Mounts the root filesystem strictly read-only.\n- Disables networking completely by default (`CLONE_NEWNET`).\n- Enforces cgroup resource limits (`512 MB` RAM, `5-second` wall-clock timeout).\n\n---\n\n## Ephemeral Scoped Tokens and Tiered Privilege Escalation\n\nCustom scripts sometimes need to read broader project or workspace metadata. To block lateral privilege escalation:\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor Script as Custom Scripted Field\n    participant Gate as Authorization Gate\n    participant Admin as Server/Workspace Admin (AAL2)\n    participant TokenService as Ephemeral Token Minter\n\n    Note over Script,TokenService: Default Execution - Project Scoped\n    Script->>Gate: Execute with default Project-scoped ephemeral token\n    \n    Note over Script,TokenService: Escalation Request - Workspace or Server\n    Script->>Gate: Request Escalated Scope (WORKSPACE or SERVER)\n    Gate->>Admin: Display Blast Radius Warning Banner\n    Admin->>Gate: Cryptographic Signature with AAL2 Confirmation\n    Gate->>TokenService: Mint Time-Limited Ephemeral Escalated Token\n    TokenService-->>Script: Deliver Ephemeral Token for Execution\n```\n\n1. **Ephemeral Project Tokens:** By default, scripts execute with an ephemeral API token restricted strictly to the current **Project** and invoking user permissions.\n2. **Cryptographic Privilege Escalation:** Requesting **Workspace** or **Server** scope (or Project/Server Admin service-principal credentials) displays an unmissable blast-radius warning banner and requires explicit AAL2 sign-off by an administrator of that target tier.\n\n![Custom Fields Escalation studio showing dual-control approval banner and pending status](images/slice5-custom-fields-escalation-dual-control-desktop-1440x900-light.png)\n\n![Escalation and Security Approvals panel requiring explicit acknowledgement before approving WORKSPACE scope](images/52-custom-fields-dual-control.png)\n\n### Dual-Control Principle\nTo enforce SOC 2 and ISO 27001 separation of duties:\n- A project administrator can author and request an escalated field.\n- A distinct, independent administrator holding target-tier authority must review the blast radius and complete AAL2 step-up verification before activation.\n- All escalation grants write SHA-256 manifest digests into `audit_ledger`.\n\n---\n\n## Admin Escalation & Sandbox Approvals\n\nElevated capabilities such as Tier B (`nsjail`) outbound allowlisted proxies, ephemeral scratch storage, or cross-project/server data queries pass through the **Admin Escalation & Security Approvals** state machine managed by `EscalationApprovalPanel`:\n\n```mermaid\nsequenceDiagram\n    autonumber\n    actor Dev as Project Developer / Admin\n    participant Panel as EscalationApprovalPanel (UI)\n    participant API as Custom Fields API (/api/v1)\n    participant Approver as Distinct Tier Approver (AAL2)\n    participant Sandbox as Tier B Sandbox (nsjail)\n\n    Dev->>Panel: Define Tier B script needing egress or workspace scope\n    Dev->>Panel: Submit Escalation Request with justification\n    Panel->>API: POST /approvals (records manifest SHA-256, status PENDING)\n    Note over Panel,Approver: Dual-Control and Scope Matrix Evaluation\n    Approver->>Panel: Inspect blast radius, manifest digest, and justification\n    Approver->>Panel: Complete AAL2 step-up verification\n    Approver->>API: POST /approvals/:id/approve (signs SHA-256 digest)\n    API-->>Sandbox: Authorize time-bounded execution token with nsjail flags\n    Note over Panel,Sandbox: Script tampering auto-revokes approval immediately\n```\n\n### The Approval Lifecycle\n\n1. **`Default` (No Approval Needed):** Standard Tier A (`Wasmtime`) or Safe Formula fields running with Project scope and Invoking User credentials require no escalation.\n2. **`Pending Approval`:** Escalated scopes (`WORKSPACE`, `SERVER`) or elevated credentials (`PROJECT_ADMIN_SP`, `SERVER_ADMIN_SP`) pause execution in `PENDING` until an authorized approver reviews the request.\n3. **`Pending Second Approver`:** Server-wide scope or Server Admin service principals require a second distinct administrator sign-off.\n4. **`Approved`:** After AAL2 verification and blast-radius acknowledgement, the signed `manifest_sha256` activates execution.\n5. **`Revoked`:** Any edit to script source, output schema, egress allowlist, Wasm binary, or target scope invalidates `manifest_sha256`, automatically transitioning status to `REVOKED` and halting execution until re-approved.\n\n### Cryptographic Signature & Integrity Requirements\n\n- **Manifest SHA-256 Binding:** Every approval binds cryptographically to `manifest_sha256` covering script source, tier, credential mode, target scope, egress allowlist, output format metadata, and `wasm_module_sha256`.\n- **AAL2 Re-Authentication:** Approving an escalation triggers an interactive WebSudo AAL2 challenge (Passkey or TOTP).\n- **Anti-Tamper Auto-Revocation:** Before invocation, the dispatcher recomputes the manifest hash; any mismatch aborts immediately with `MANIFEST_MISMATCH`.\n- **Audit Ledger Logging:** All requests, approvals, and auto-revocations append immutable entries to `audit_ledger`.\n\n### Tier B (`nsjail`) Network and Filesystem Policies\n\n| Sandbox Capability | Default Execution | Approved Escalated Execution |\n| :--- | :--- | :--- |\n| **Network Egress** | Disabled (`CLONE_NEWNET`) | Explicit allowlisted egress proxies with mTLS authentication |\n| **Filesystem Access** | Read-only root mount | Isolated ephemeral scratch mount shredded on completion |\n| **Credential Mode** | Invoking user token | Project Admin or Server Admin Service Principal (Dual-Control) |\n| **Target Scope** | Project-only metadata | Workspace or Server metadata with rate limiting and audit logging |\n\n---\n\n## Wasm Module SHA-256 Binding and Manifest Integrity\n\nUnder `kanban/custom_fields/manifest.py`, `compute_field_manifest_sha256` includes the compiled binary hash `wasm_module_sha256` inside the canonical signed dictionary:\n\n```python\ncanonical_manifest = {\n    \"credential_mode\": credential_mode,\n    \"egress_allowlist\": sorted(egress_allowlist),\n    \"output_format\": output_format,\n    \"output_format_metadata\": output_format_metadata,\n    \"script_source\": script_source,\n    \"target_scope\": target_scope,\n    \"tier\": tier,\n    \"wasm_module_sha256\": wasm_module_sha256,\n}\n```\n\n### PostgreSQL Tamper-Revocation Trigger\nWhen a field definition changes (`spec_changed = True` in `kanban/custom_fields/service.py`), the database trigger `custom_field_manifest_tamper_revoke` automatically revokes active escalations (`status = 'REVOKED'`, `revoked_reason = 'MANIFEST_SHA256_CHANGED'`) so an attacker or editor cannot swap in a modified Wasm binary under an old approval.\n\n---\n\n## Test-Execute Security and Re-entrancy Protection\n\n### Administrative Access Control\n`POST /api/v1/projects/{project}/custom-fields/test-execute` enforces `PROJECT_ADMIN` membership with active AAL2 (`CustomFieldDefinitionService.require_admin_and_aal2`). AAL1 callers receive `403 AAL2_REQUIRED`, and unapproved Wasm hashes return `404 WASM_MODULE_NOT_FOUND`.\n\n### Re-entrancy and Recursion Blocking\nTo stop custom scripts or workflow hooks from calling privileged execution endpoints recursively, `ScriptDepthGuardMiddleware` (`kanban/api/middleware/script_depth.py`) inspects `X-Kanban-Script-Depth` headers fail-closed. Duplicate headers, non-digit values, or any `depth >= 1` attempting to reach blocked execution paths are rejected with HTTP `409 SCRIPT_RECURSION_BLOCKED`:\n- `/api/v1/issues/[^/]+/custom-fields/[^/]+/execute`\n- `/api/v1/issues/[^/]+/transitions`\n- `/api/v1/issues/[^/]+/(?:transition|begin-work|complete-work)`\n- `/api/v1/projects/[^/]+/custom-fields/test-execute`\n- `/api/v1/projects/[^/]+/workflow-hooks/dry-run`\n- `/mcp(?:/.*)?`\n\n---\n\n## Formula AST Execution Bounds (Denial-of-Service Defense)\n\nSafe formula evaluation (`kanban/custom_fields/executor.py`) enforces static and runtime bounds before and during AST execution:\n\n### Static AST Complexity Checks\n`_check_formula_ast_bounds` validates the parsed AST before evaluation:\n- **Node Count Limit:** Total AST nodes `<= 64`.\n- **Depth Limit:** Maximum AST nesting depth `<= 8`.\n- Formulas exceeding either cap return `None` (`test-execute` returns HTTP `200` with `status=\"ERROR\", value=null`).\n\n### Arithmetic and Allocation Bounds\n- **Power Operator (`ast.Pow`):** Exponents capped at `<= 64`, base values capped at `abs(base) <= 1_000_000`, and division errors such as `0 ** -1` return `None`.\n- **Multiplication Operator (`ast.Mult`):** Sequence repetition (`'A' * 1000000`) is capped at `4096` elements or characters.\n- **Attribute Access (`ast.Attribute`):** Python object introspection (`__class__`, `__mro__`, `__subclasses__`) is blocked; only dictionary key lookups (`dict.get` / `dict[...]`) are allowed.\n\n---\n\n## Global ASGI JSON Limits Middleware\n\n`JsonLimitsMiddleware` (`kanban/api/middleware/json_limits.py`) validates inbound payloads at the ASGI boundary before FastAPI or Pydantic buffering:\n\n```mermaid\nflowchart TD\n    Client[\"Client / External Agent\"] -->|\"HTTP / JSON Payload\"| JsonMiddleware[\"JsonLimitsMiddleware (ASGI)\"]\n    JsonMiddleware -->|\"1. Size Check\"| SizeCheck{\"Within Route Cap?\"}\n    SizeCheck -->|\"No\"| R413[\"413 PAYLOAD_TOO_LARGE\"]\n    SizeCheck -->|\"Yes\"| SurrogateCheck{\"UTF-16 Lone Surrogates?\"}\n    SurrogateCheck -->|\"Yes\"| R422S[\"422 INVALID_UTF8_SURROGATE\"]\n    SurrogateCheck -->|\"No\"| IterativeParser{\"Iterative JSON Scanner\"}\n    IterativeParser -->|\"Depth > 32\"| R422D[\"422 JSON_DEPTH_EXCEEDED\"]\n    IterativeParser -->|\"Keys > 5000\"| R422K[\"422 JSON_KEYS_EXCEEDED\"]\n    IterativeParser -->|\"Valid\"| Router[\"FastAPI Router\"]\n```\n\n### Streaming Body Size Caps\n- **Default API Cap:** `2 MiB` (`2,097,152` bytes) for standard JSON endpoints.\n- **Icon & Avatar Uploads:** `2 MiB + 64 KiB` (`2,162,688` bytes) for workspace/project icons and `/api/v1/auth/me/avatar`.\n- **Attachments & Imports:** `25 MiB` (`26,214,400` bytes) for `/api/v1/(projects|issues)/[^/]+/attachments`, `/api/v1/attachments/upload`, and `/api/v1/admin/imports/*` (plus `/api/v1/admin/import/plane/*`).\n- **Encrypted Backup Restores:** `512 MiB + 64 KiB` for `/api/v1/admin/standalone/(restore|backup/verify)`.\n- Requests exceeding their route ceiling fail immediately with HTTP `413 PAYLOAD_TOO_LARGE`.\n\n### UTF-16 Lone-Surrogate Rejection\nIncoming bodies containing unpaired UTF-16 surrogate code points (`0xD800` through `0xDFFF`) fail immediately with HTTP `422 INVALID_UTF8_SURROGATE`.\n\n### Non-Recursive Iterative Structural Validation\nFor `application/json`, `text/json`, `application/x-json`, and `+json` payloads, an iterative byte/character scanner enforces limits without recursive stack frames:\n- **Maximum Nesting Depth:** `MAX_JSON_DEPTH = 32` -> returns HTTP `422 JSON_DEPTH_EXCEEDED`.\n- **Maximum Key Count:** `MAX_JSON_KEYS = 5000` -> returns HTTP `422 JSON_KEYS_EXCEEDED`.\n- **Non-JSON Passthrough:** Multipart binary streams, SSE, and static assets bypass JSON structural scanning.\n\n---\n\n## Client-Side Safe JSON and Trusted Types\n\nBrowser defenses (`kanban/web/`) mirror backend invariants:\n\n### Safe JSON Parsing (`safeJsonParse`)\nIn `kanban/web/src/utils/safeJson.ts`, `safeJsonParse` strips `__proto__`, `constructor`, and `prototype` keys during `JSON.parse` (used across `draftsStore.ts` and `CustomFieldDefinitionEditor.tsx`) to block client-side prototype pollution:\n\n```typescript\nexport function safeJsonParse<T = unknown>(text: string): T {\n  return JSON.parse(text, (key, value) => {\n    if (key === '__proto__' || key === 'constructor' || key === 'prototype') {\n      return undefined;\n    }\n    return value;\n  });\n}\n```\n\n### Unified Trusted Types Policy\nIn `kanban/web/src/editor/clipboard/trustedTypes.ts`, the `kanban-sanitizer` and `dompurify` Trusted Types policies pass all HTML through `DOMPurify.sanitize(html, { RETURN_TRUSTED_TYPE: false })` before creating `TrustedHTML` objects.\n\n---\n\n## Verification and Audit Matrix\n\n| Security Layer | Implementation File | Verification Test | Expected Defense Behavior |\n| :--- | :--- | :--- | :--- |\n| **Wasm Hash Binding** | `kanban/custom_fields/manifest.py` | `test_manifest_and_formula_security.py` | Changing `wasm_module_sha256` updates `manifest_sha256` and revokes approvals via `custom_field_manifest_tamper_revoke`. |\n| **Admin `test-execute` Gate** | `kanban/api/v1/custom_field_execution.py` | `test_manifest_and_formula_security.py` | Non-admin returns `403 INSUFFICIENT_CAPABILITY`; AAL1 returns `403 AAL2_REQUIRED`; unapproved Wasm returns `404 WASM_MODULE_NOT_FOUND`. |\n| **Script Depth Guard** | `kanban/api/middleware/script_depth.py` | `test_script_depth_middleware.py` | Re-entrant execution, transitions, or `/mcp` calls return `409 SCRIPT_RECURSION_BLOCKED`. |\n| **AST Node & Depth Bounds** | `kanban/custom_fields/executor.py` | `test_manifest_and_formula_security.py` | Nodes > `64` or depth > `8` return `None` (`status=\"ERROR\", value=null`). |\n| **AST Math & Sequence Bounds** | `kanban/custom_fields/executor.py` | `test_safe_formula_unit.py` | `ast.Pow` bounded to `64`; `0 ** -1` returns `None`; sequence mult capped at `4096`; dict-only attributes. |\n| **ASGI Size Caps** | `kanban/api/middleware/json_limits.py` | `test_json_limits_middleware.py` | Payloads exceeding route caps (`2 MiB` / `25 MiB` / `512 MiB`) return `413 PAYLOAD_TOO_LARGE`. |\n| **ASGI Surrogate Rejection** | `kanban/api/middleware/json_limits.py` | `test_json_limits_middleware.py` | Lone surrogates `0xD800..0xDFFF` return `422 INVALID_UTF8_SURROGATE`. |\n| **ASGI JSON Depth / Keys** | `kanban/api/middleware/json_limits.py` | `test_json_limits_middleware.py` | Depth > `32` returns `422 JSON_DEPTH_EXCEEDED`; keys > `5000` return `422 JSON_KEYS_EXCEEDED`. |\n| **Client Safe JSON** | `kanban/web/src/utils/safeJson.ts` | `safeJson.test.ts` | Strips `__proto__`, `constructor`, `prototype` keys to stop prototype pollution. |\n| **Client Trusted Types** | `kanban/web/src/editor/clipboard/trustedTypes.ts` | `trustedTypes.test.ts` | Enforces `DOMPurify.sanitize` across `createHTML` sinks. |\n"
  }
];

export const WIKI_CATEGORIES: WikiCategory[] = [
  {
    "name": "Overview",
    "chapters": [
      {
        "slug": "home",
        "title": "Welcome to \ud83d\udc4dkanban Documentation",
        "category": "informational"
      }
    ]
  },
  {
    "name": "Getting Started & Switching",
    "chapters": [
      {
        "slug": "getting-started",
        "title": "Getting Started with \ud83d\udc4dkanban",
        "category": "guide"
      },
      {
        "slug": "importing-from-jira-linear-github-and-plane",
        "title": "Importing from Jira, Linear, GitHub Issues, and Plane",
        "category": "guide"
      },
      {
        "slug": "feature-comparison",
        "title": "Comparing \ud83d\udc4dkanban against the others",
        "category": "informational"
      }
    ]
  },
  {
    "name": "Boards, Sprints & Docs",
    "chapters": [
      {
        "slug": "boards-views-and-swimlanes",
        "title": "Kanban Boards, 5 Project Views, and Swimlanes",
        "category": "informational"
      },
      {
        "slug": "tickets-subtasks-and-activity",
        "title": "Tickets, Sub-Tasks, Collaborators, and Activity History",
        "category": "informational"
      },
      {
        "slug": "cycles-sprints-and-modules",
        "title": "Sprints (Cycles), Milestones (Modules), and Roadmaps",
        "category": "guide"
      },
      {
        "slug": "sticky-notes-and-project-docs",
        "title": "Sticky Notes, Project Docs, and One-Click AI Spec Promotion",
        "category": "informational"
      },
      {
        "slug": "markdown-editor-diagrams-and-ai-autocomplete",
        "title": "Rich Markdown Editor, Live Diagrams, and Inline AI Autocomplete",
        "category": "informational"
      },
      {
        "slug": "custom-fields-and-calculated-metrics",
        "title": "Custom Fields, Formulas, and Computed Badges",
        "category": "guide"
      },
      {
        "slug": "delivery-analytics-and-forecasting",
        "title": "Delivery Analytics, Bottlenecks, and Release Forecasting",
        "category": "informational"
      },
      {
        "slug": "keyboard-shortcuts-and-command-palette",
        "title": "Keyboard Shortcuts and Command Palette",
        "category": "informational"
      }
    ]
  },
  {
    "name": "AI & Coding Agents",
    "chapters": [
      {
        "slug": "connecting-coding-agents-via-mcp",
        "title": "Connecting Coding Agents via MCP",
        "category": "guide"
      },
      {
        "slug": "using-ai-agents-and-runners",
        "title": "Using AI Agents and Runners",
        "category": "guide"
      },
      {
        "slug": "automating-workflows-and-qa-gates",
        "title": "Automating Workflows and QA Gates",
        "category": "guide"
      },
      {
        "slug": "mcp-tools-and-commands",
        "title": "MCP Tools and Commands",
        "category": "informational"
      }
    ]
  },
  {
    "name": "Self-Hosting, SSO & Administration",
    "chapters": [
      {
        "slug": "self-hosting-docker-and-backups",
        "title": "Self-Hosting with Docker, HTTPS Reverse Proxy, and Encrypted Backups",
        "category": "guide"
      },
      {
        "slug": "sso-ldap-passkeys-and-2fa",
        "title": "Single Sign-On (SSO), Active Directory / LDAP, Passkeys, and 2FA",
        "category": "guide"
      },
      {
        "slug": "roles-permissions-and-guest-access",
        "title": "Roles, Team Permissions, and Guest Access",
        "category": "informational"
      },
      {
        "slug": "workspace-project-and-admin-settings",
        "title": "Workspace, Project, and Admin Settings Guide",
        "category": "informational"
      },
      {
        "slug": "system-health-and-troubleshooting",
        "title": "System Health Checks, Troubleshooting, and Database Integrity",
        "category": "guide"
      },
      {
        "slug": "configuration-value-reference",
        "title": "Environment Variables, Docker Volumes, and Ports Reference",
        "category": "informational"
      }
    ]
  },
  {
    "name": "Security, API & Architecture",
    "chapters": [
      {
        "slug": "rest-api-and-openapi-guide",
        "title": "REST API, Webhooks, and OpenAPI Guide",
        "category": "informational"
      },
      {
        "slug": "database-row-level-security-and-access-model",
        "title": "How Permissions and Database Row-Level Security Work",
        "category": "architectural"
      },
      {
        "slug": "security-architecture-and-threat-model",
        "title": "Network Isolation and STRIDE Threat Model",
        "category": "architectural"
      },
      {
        "slug": "workload-oidc-and-service-authentication",
        "title": "Passwordless CI/CD OIDC and Service Authentication",
        "category": "architectural"
      },
      {
        "slug": "how-agent-leases-and-secret-scanning-work",
        "title": "How Agent Leases, Workpads, and Secret Scanning Work",
        "category": "architectural"
      },
      {
        "slug": "multi-container-and-5-network-architecture",
        "title": "Multi-Container Architecture and 5-Network Isolation",
        "category": "architectural"
      },
      {
        "slug": "object-graph-and-link-auditing-architecture",
        "title": "How Connected Tickets, Docs, and Link Auditing Work",
        "category": "architectural"
      },
      {
        "slug": "real-time-updates-and-websockets",
        "title": "Real-Time Board Sync and WebSocket Resilience",
        "category": "architectural"
      },
      {
        "slug": "markdown-sanitization-and-media-security",
        "title": "Markdown Sanitization, Paste Protection, and Image Proxy",
        "category": "architectural"
      },
      {
        "slug": "sandboxed-custom-scripts-and-json-limits",
        "title": "Sandboxed Custom Scripts and JSON Payload Limits",
        "category": "architectural"
      }
    ]
  }
];

export const CONFIG_REFERENCES: Record<string, ConfigReferenceItem[]> = {
  "environment_variables": [
    {
      "key": "KB_PUBLIC_ORIGIN",
      "type": "string (origin URL)",
      "default": "http://localhost:8080 (standalone) / https://kanban.example.com (prod)",
      "description": "Canonical public origin for OIDC callbacks, CSP connect-src, WebSocket origin checks, and WebAuthn rp_id auto-derivation."
    },
    {
      "key": "KB_EXTRA_PUBLIC_ORIGINS",
      "type": "string (CSV or JSON array)",
      "default": "(empty)",
      "description": "Optional comma-separated extra authorized HTTPS origins for multi-domain SAN hosting."
    },
    {
      "key": "KB_TRUSTED_PROXIES",
      "type": "string (CSV CIDRs)",
      "default": "\"\" (empty / disabled)",
      "description": "Trusted reverse-proxy CIDRs permitted to supply X-Forwarded-Proto and X-Forwarded-Host headers (e.g. 172.28.0.10/32,127.0.0.1/32)."
    },
    {
      "key": "KB_WEBAUTHN_RP_ID",
      "type": "string (ASCII FQDN)",
      "default": "(auto-derived from KB_PUBLIC_ORIGIN)",
      "description": "Optional WebAuthn Relying Party domain override. Leave unset in single-domain setups; changing invalidates existing passkeys (URI-04)."
    },
    {
      "key": "KB_DATA_DIR",
      "type": "string (filesystem path)",
      "default": "/var/lib/kanban/data",
      "description": "Canonical persistent storage root (STOR-01) for attachments, git-mirrors, backups, imports, and secrets/keyring.json."
    },
    {
      "key": "DATABASE_URL",
      "type": "string (URL)",
      "default": "postgresql://<db_user>:<db_password>@localhost:5432/kanban",
      "description": "PostgreSQL connection string with UTF-8 and RLS support."
    },
    {
      "key": "KANBAN_STANDALONE_MODE",
      "type": "boolean",
      "default": "false",
      "description": "Single-container standalone flag. Gates nsjail sandboxes."
    },
    {
      "key": "KANBAN_SECRET_KEY",
      "type": "string (min 32 chars)",
      "default": "(required)",
      "description": "Cryptographic key for signing session cookies and tokens."
    },
    {
      "key": "AI_PROVIDER",
      "type": "enum (openai, gemini, ollama, custom)",
      "default": "gemini",
      "description": "Default active AI engine provider for sparkle completions."
    },
    {
      "key": "RUNNER_MTLS_CERT_PATH",
      "type": "string (filesystem path)",
      "default": "/etc/kanban/certs/client.crt",
      "description": "Client cert for outbound mTLS remote repository runners."
    },
    {
      "key": "KANBAN_REPO_MIRROR_DIR",
      "type": "string (filesystem path)",
      "default": "/var/lib/kanban/data/git-mirrors",
      "description": "Primary root directory for read-only project bare Git mirrors."
    },
    {
      "key": "KANBAN_GIT_MIRRORS_DIR",
      "type": "string (filesystem path)",
      "default": "/var/lib/kanban/data/git-mirrors",
      "description": "Fallback alias directory for bare Git mirror storage."
    },
    {
      "key": "KANBAN_ALLOW_FILE_PROTOCOL_MIRRORS",
      "type": "enum (0, 1)",
      "default": "0",
      "description": "Permit local file:// bare mirrors in gate worker tests (set 1 only in test harnesses)."
    },
    {
      "key": "KANBAN_OLLAMA_NUM_CTX",
      "type": "integer (2048..262144)",
      "default": "65536",
      "description": "Default Ollama context window (num_ctx) when omitted from provider settings."
    },
    {
      "key": "KB_AIR_GAP_MODE",
      "type": "boolean",
      "default": "false",
      "description": "Fail-closed air-gap mode blocking cloud AI calls and external webhooks."
    },
    {
      "key": "KB_MCP_MODE",
      "type": "enum (in_process, internal_hmac)",
      "default": "in_process (standalone) / internal_hmac (compose)",
      "description": "MCP transport auth mode; internal_hmac signs app_net calls with role-bound HMAC and verifies OAuth JWTs via public JWKS without holding MASTER_KEK."
    },
    {
      "key": "KANBAN_SANDBOX_ADDR",
      "type": "string (host:port or unix:/path)",
      "default": "script-sandbox:9050 (compose)",
      "description": "Remote Tier B sandbox IPC endpoint for RemoteSandboxTierBRunner over isolated sandbox_net (fails closed with 503 SANDBOX_UNAVAILABLE)."
    },
    {
      "key": "KANBAN_DB_PASSWORD_FILE",
      "type": "string (secret file path)",
      "default": "/run/secrets/kanban_db_password (compose)",
      "description": "Docker secret file supplying kanban_app PostgreSQL password via database/dsn.py."
    },
    {
      "key": "KANBAN_MIGRATOR_PASSWORD_FILE",
      "type": "string (secret file path)",
      "default": "/run/secrets/kanban_migrator_password (compose)",
      "description": "Docker secret file supplying kanban_migrator DDL password for migrations."
    },
    {
      "key": "KANBAN_MASTER_KEK_FILE",
      "type": "string (secret file path)",
      "default": "/run/secrets/kanban_master_kek (compose)",
      "description": "Docker secret file supplying root MASTER_KEK without cleartext env vars."
    },
    {
      "key": "KANBAN_VALKEY_PASSWORD_FILE",
      "type": "string (secret file path)",
      "default": "/run/secrets/kanban_valkey_password (compose)",
      "description": "Docker secret file supplying Valkey 8 ACL password on data_net."
    }
  ],
  "docker_volumes": [
    {
      "contract": "STOR-01",
      "container_path": "/var/lib/kanban/data",
      "compose_volume": "kanban_data",
      "env_override": "KB_DATA_DIR",
      "description": "Standalone persistent data root (embedded PG, blobs, backups, keyring)."
    },
    {
      "contract": "STOR-02",
      "container_path": "/var/lib/kanban/data/attachments",
      "compose_volume": "attachments_data",
      "env_override": "KANBAN_ATTACHMENT_DIR",
      "description": "Content-addressed ticket attachments, project icons, and avatars."
    },
    {
      "contract": "STOR-03",
      "container_path": "/var/lib/kanban/data/git-mirrors",
      "compose_volume": "git_mirrors_data",
      "env_override": "KANBAN_REPO_MIRROR_DIR",
      "description": "Shared bare Git mirrors mounted :ro by agent-runtime for QA gates."
    },
    {
      "contract": "STOR-04",
      "container_path": "/var/lib/kanban/data/backups",
      "compose_volume": "backups_data",
      "env_override": "KB_BACKUP_DIR",
      "description": "Encrypted .kbbak/.kbkp server snapshots and schedule retention files."
    },
    {
      "contract": "STOR-05",
      "container_path": "/var/lib/kanban/data/imports",
      "compose_volume": "imports_data",
      "env_override": "KANBAN_IMPORTS_DIR",
      "description": "Staged Jira, Linear, GitHub, and Plane migration bundles."
    },
    {
      "contract": "STOR-06",
      "container_path": "/var/lib/kanban/data/secrets/keyring.json",
      "compose_volume": "kanban_data",
      "env_override": "KANBAN_KEYRING_FILE",
      "description": "Root keyring (MASTER_KEK, KB_AUTH_PEPPER, SESSION_HMAC_KEY; mode 0600)."
    },
    {
      "contract": "STOR-07",
      "container_path": "/run/kanban",
      "compose_volume": "(tmpfs, size=16m)",
      "env_override": "KB_RUN_DIR",
      "description": "Ephemeral runtime setup token and local IPC sockets (never stateful)."
    },
    {
      "contract": "STOR-08",
      "container_path": "/var/lib/kanban-runner",
      "compose_volume": "(host runner state)",
      "env_override": "KB_RUNNER_STATE_DIR",
      "description": "Remote mTLS agent-runner daemon certificates and enrollment state."
    }
  ],
  "network_ports": [
    {
      "port": "8080/tcp",
      "mode": "Standalone container",
      "exposure": "127.0.0.1:8080:8080 (behind reverse proxy)",
      "description": "All-in-one Web UI, REST API, WebSocket /ws, SSE /sse, and /mcp/*."
    },
    {
      "port": "80/tcp, 443/tcp+udp",
      "mode": "Production Compose (Caddy)",
      "exposure": "edge_net public ingress",
      "description": "HTTPS + HTTP/3 ingress with automatic Let's Encrypt TLS termination."
    },
    {
      "port": "8444/tcp",
      "mode": "Production Compose (Caddy)",
      "exposure": "edge_net mTLS runner ingress",
      "description": "Mutual TLS WebSocket endpoint (/api/v1/agent-runners/ws) for runners."
    },
    {
      "port": "8000/tcp",
      "mode": "Production Compose (internal)",
      "exposure": "app_net only (kanban-api, mcp-server)",
      "description": "Internal Uvicorn HTTP/WebSocket ports behind Caddy reverse proxy."
    },
    {
      "port": "5432/tcp",
      "mode": "Production Compose (internal)",
      "exposure": "data_net only (postgres)",
      "description": "PostgreSQL 16 + pgvector DB tier (unreachable from edge_net/sandbox_net)."
    },
    {
      "port": "6379/tcp",
      "mode": "Production Compose (internal)",
      "exposure": "data_net only (valkey)",
      "description": "Valkey rate-limiter and pub/sub cache with ACL auth."
    }
  ],
  "custom_field_tiers": [
    {
      "tier": "scalar",
      "latency_budget": "<1ms",
      "standalone": "Supported",
      "compose": "Supported",
      "description": "Static metadata, manual attributes, default strings."
    },
    {
      "tier": "formula",
      "latency_budget": "<5ms",
      "standalone": "Supported",
      "compose": "Supported",
      "description": "In-process Python AST math, date arithmetic, conditionals."
    },
    {
      "tier": "wasm",
      "latency_budget": "<25ms",
      "standalone": "Supported",
      "compose": "Supported",
      "description": "Compiled C, Rust, or AssemblyScript wasmtime runtime."
    },
    {
      "tier": "nsjail",
      "latency_budget": "<250ms",
      "standalone": "Gated (Fail-closed)",
      "compose": "Supported",
      "description": "Isolated Linux namespace sandbox container."
    }
  ],
  "system_roles_and_capabilities": [
    {
      "role": "SERVER_ADMIN",
      "scope": "Server",
      "description": "Full administrative authority over authentication and runners."
    },
    {
      "role": "WORKSPACE_ADMIN",
      "scope": "Workspace",
      "description": "Workspace policy, user provisioning, and group management."
    },
    {
      "role": "PROJECT_ADMIN",
      "scope": "Project",
      "description": "Project workflows, transition helpers, and custom fields."
    },
    {
      "role": "MEMBER",
      "scope": "Project/Workspace",
      "description": "Create, edit, transition, and comment on work items and docs."
    },
    {
      "role": "VIEWER",
      "scope": "Project/Workspace",
      "description": "Read-only access to work items, boards, and docs."
    }
  ]
};

export const SLUG_ALIASES: Record<string, string> = {
  "custom-fields": "guide-custom-fields",
  "roles": "role-and-permission-matrix",
  "permissions": "role-and-permission-matrix",
  "auth": "multi-card-authentication-studio",
  "mcp": "mcp-tools-reference",
  "mcp-server": "three-surface-mcp-server-architecture",
  "api": "rest-api-architecture-and-openapi-guide",
  "workflows": "scripted-workflows-and-transition-helpers",
  "ai": "multi-provider-ai-engine-and-runners",
  "standalone": "production-promotion-and-backup-runbook",
  "links": "universal-object-graph-and-link-auditor",
  "config": "configuration-value-reference",
  "configuration": "configuration-value-reference",
  "studio-config": "studio-configuration-reference",
  "studio-configuration": "studio-configuration-reference",
  "workspace-settings": "studio-configuration-reference",
  "project-settings": "studio-configuration-reference",
  "personal-settings": "studio-configuration-reference",
  "user-profile-and-personal-settings": "studio-configuration-reference",
  "diagnostics": "admin-diagnostics-and-link-inspector-studio",
  "link-inspector": "admin-diagnostics-and-link-inspector-studio",
  "migration": "multi-source-migration-and-key-alias-redirects",
  "migrations": "multi-source-migration-and-key-alias-redirects",
  "importers": "multi-source-migration-and-key-alias-redirects",
  "service-auth": "zero-trust-service-auth-and-workload-oidc",
  "workload-oidc": "zero-trust-service-auth-and-workload-oidc",
  "flow": "statistical-flow-telemetry-and-lean-analytics",
  "flow-telemetry": "statistical-flow-telemetry-and-lean-analytics",
  "analytics": "statistical-flow-telemetry-and-lean-analytics",
  "lease": "agent-lease-fencing-workpads-and-push-protection",
  "leases": "agent-lease-fencing-workpads-and-push-protection",
  "workpad": "agent-lease-fencing-workpads-and-push-protection",
  "push-protection": "agent-lease-fencing-workpads-and-push-protection",
  "rbac": "role-and-permission-matrix",
  "auth-studio": "multi-card-authentication-studio",
  "migration-and-cutover-runbook": "importing-from-jira-linear-github-and-plane",
  "multi-source-migration-and-key-alias-redirects": "importing-from-jira-linear-github-and-plane",
  "enterprise-whitespace-and-kanban-board": "boards-views-and-swimlanes",
  "ticket-screen-and-work-item-features": "tickets-subtasks-and-activity",
  "hierarchical-docs-and-stickies-with-smart-promotion": "sticky-notes-and-project-docs",
  "blinking-cursor-sparkle-completion-engine": "markdown-editor-diagrams-and-ai-autocomplete",
  "guide-custom-fields": "custom-fields-and-calculated-metrics",
  "statistical-flow-telemetry-and-lean-analytics": "delivery-analytics-and-forecasting",
  "three-surface-mcp-server-architecture": "connecting-coding-agents-via-mcp",
  "multi-provider-ai-engine-and-runners": "using-ai-agents-and-runners",
  "scripted-workflows-and-transition-helpers": "automating-workflows-and-qa-gates",
  "mcp-tools-reference": "mcp-tools-and-commands",
  "agent-lease-fencing-workpads-and-push-protection": "how-agent-leases-and-secret-scanning-work",
  "production-promotion-and-backup-runbook": "self-hosting-docker-and-backups",
  "multi-card-authentication-studio": "sso-ldap-passkeys-and-2fa",
  "role-and-permission-matrix": "roles-permissions-and-guest-access",
  "studio-configuration-reference": "workspace-project-and-admin-settings",
  "admin-diagnostics-and-link-inspector-studio": "system-health-and-troubleshooting",
  "rest-api-architecture-and-openapi-guide": "rest-api-and-openapi-guide",
  "zero-trust-security-and-access-visibility": "database-row-level-security-and-access-model",
  "security-and-stride-threat-matrix": "security-architecture-and-threat-model",
  "zero-trust-service-auth-and-workload-oidc": "workload-oidc-and-service-authentication",
  "system-topology-and-multi-container-architecture": "multi-container-and-5-network-architecture",
  "universal-object-graph-and-link-auditor": "object-graph-and-link-auditing-architecture",
  "real-time-web-and-websocket-architecture": "real-time-updates-and-websockets",
  "canonical-markdown-and-safe-media-pipeline": "markdown-sanitization-and-media-security",
  "admin-custom-scripted-fields-and-sandbox": "sandboxed-custom-scripts-and-json-limits",
  "custom-scripts-and-json-security-architecture": "sandboxed-custom-scripts-and-json-limits",
  "architecture-delta-and-missing-features": "cycles-sprints-and-modules",
  "user-tasks-and-qa-matrix": "tickets-subtasks-and-activity",
  "clean-db-testing-and-governance-gates": "system-health-and-troubleshooting",
  "quickstart": "getting-started",
  "import": "importing-from-jira-linear-github-and-plane",
  "cutover": "importing-from-jira-linear-github-and-plane",
  "compare": "feature-comparison",
  "boards": "boards-views-and-swimlanes",
  "views": "boards-views-and-swimlanes",
  "tickets": "tickets-subtasks-and-activity",
  "issues": "tickets-subtasks-and-activity",
  "cycles": "cycles-sprints-and-modules",
  "sprints": "cycles-sprints-and-modules",
  "modules": "cycles-sprints-and-modules",
  "stickies": "sticky-notes-and-project-docs",
  "docs": "sticky-notes-and-project-docs",
  "docs-and-stickies": "sticky-notes-and-project-docs",
  "markdown": "markdown-editor-diagrams-and-ai-autocomplete",
  "sparkle": "markdown-editor-diagrams-and-ai-autocomplete",
  "editor": "markdown-editor-diagrams-and-ai-autocomplete",
  "shortcuts": "keyboard-shortcuts-and-command-palette",
  "command-palette": "keyboard-shortcuts-and-command-palette",
  "mcp-setup": "connecting-coding-agents-via-mcp",
  "coding-agents": "connecting-coding-agents-via-mcp",
  "agents": "using-ai-agents-and-runners",
  "ai-agents": "using-ai-agents-and-runners",
  "runners": "using-ai-agents-and-runners",
  "mcp-tools": "mcp-tools-and-commands",
  "mcp-commands": "mcp-tools-and-commands",
  "qa-gates": "automating-workflows-and-qa-gates",
  "workflow-gates": "automating-workflows-and-qa-gates",
  "self-hosting": "self-hosting-docker-and-backups",
  "backups": "self-hosting-docker-and-backups",
  "docker": "self-hosting-docker-and-backups",
  "sso": "sso-ldap-passkeys-and-2fa",
  "oidc": "sso-ldap-passkeys-and-2fa",
  "ldap": "sso-ldap-passkeys-and-2fa",
  "passkeys": "sso-ldap-passkeys-and-2fa",
  "2fa": "sso-ldap-passkeys-and-2fa",
  "guests": "roles-permissions-and-guest-access",
  "settings": "workspace-project-and-admin-settings",
  "health": "system-health-and-troubleshooting",
  "troubleshooting": "system-health-and-troubleshooting",
  "environment-variables-and-docker-reference": "configuration-value-reference",
  "env-vars": "configuration-value-reference",
  "volumes": "configuration-value-reference",
  "ports": "configuration-value-reference",
  "rls": "database-row-level-security-and-access-model",
  "security": "security-architecture-and-threat-model",
  "threat-model": "security-architecture-and-threat-model",
  "topology": "multi-container-and-5-network-architecture",
  "realtime": "real-time-updates-and-websockets",
  "websockets": "real-time-updates-and-websockets",
  "media": "markdown-sanitization-and-media-security",
  "sandbox": "sandboxed-custom-scripts-and-json-limits"
};

export const IMAGE_DIMENSIONS: Record<string, { width: number; height: number }> = {
  "01-first-boot-setup.png": {
    "width": 1440,
    "height": 900
  },
  "02-multi-card-login.png": {
    "width": 1440,
    "height": 900
  },
  "03-admin-auth-studio.png": {
    "width": 1440,
    "height": 900
  },
  "04-standalone-status-panel.png": {
    "width": 1440,
    "height": 900
  },
  "05-workspace-home.png": {
    "width": 1440,
    "height": 900
  },
  "06-board-view.png": {
    "width": 1440,
    "height": 900
  },
  "07-list-table-calendar-timeline.png": {
    "width": 1440,
    "height": 900
  },
  "08-quick-create-modal.png": {
    "width": 1440,
    "height": 900
  },
  "09-ticket-peek-drawer.png": {
    "width": 1440,
    "height": 900
  },
  "10-stickies-and-doc-promotion.png": {
    "width": 1440,
    "height": 900
  },
  "11-docs-hierarchy-view.png": {
    "width": 1440,
    "height": 900
  },
  "12-editor-mermaid-and-sparkle.png": {
    "width": 1440,
    "height": 900
  },
  "13-mcp-access-studio.png": {
    "width": 1440,
    "height": 900
  },
  "14-custom-fields-studio.png": {
    "width": 1440,
    "height": 900
  },
  "15-workflow-transition-studio.png": {
    "width": 1440,
    "height": 900
  },
  "16-async-agent-gate-states.png": {
    "width": 1440,
    "height": 900
  },
  "17-access-visibility-inspector.png": {
    "width": 1440,
    "height": 900
  },
  "18-agent-kill-switch.png": {
    "width": 1440,
    "height": 900
  },
  "19-link-graph-popover.png": {
    "width": 1440,
    "height": 900
  },
  "20-delete-blast-radius.png": {
    "width": 1440,
    "height": 900
  },
  "22-dark-theme-board.png": {
    "width": 1440,
    "height": 900
  },
  "23-command-palette.png": {
    "width": 1440,
    "height": 900
  },
  "24-cycles-sprints.png": {
    "width": 1440,
    "height": 900
  },
  "25-modules-milestones.png": {
    "width": 1440,
    "height": 900
  },
  "26-system-settings.png": {
    "width": 1440,
    "height": 900
  },
  "27-standalone-compose-export.png": {
    "width": 1440,
    "height": 900
  },
  "28-activity-stream-audit.png": {
    "width": 1440,
    "height": 900
  },
  "29-filter-and-2d-swimlanes.png": {
    "width": 1440,
    "height": 900
  },
  "30-responsive-tablet-layout.png": {
    "width": 1024,
    "height": 768
  },
  "31-mermaid-rendered-ticket.png": {
    "width": 1440,
    "height": 900
  },
  "32-docs-three-pane-editor.png": {
    "width": 1440,
    "height": 900
  },
  "33-stickies-palette-grid.png": {
    "width": 1440,
    "height": 900
  },
  "34-mfa-recovery-codes.png": {
    "width": 1440,
    "height": 900
  },
  "35-board-pending-gate.png": {
    "width": 1440,
    "height": 900
  },
  "36-rail-custom-fields.png": {
    "width": 1440,
    "height": 900
  },
  "37-table-inline-editing.png": {
    "width": 1440,
    "height": 900
  },
  "38-timeline-blocks-arrows.png": {
    "width": 1440,
    "height": 900
  },
  "39-fullscreen-issue-view.png": {
    "width": 1440,
    "height": 900
  },
  "40-ai-sticky-doc-promotion-modal.png": {
    "width": 1440,
    "height": 900
  },
  "41-docs-pageversion-diff-restore.png": {
    "width": 1440,
    "height": 900
  },
  "42-admin-oauth-governance.png": {
    "width": 1440,
    "height": 900
  },
  "43-admin-ai-studio-providers.png": {
    "width": 1440,
    "height": 900
  },
  "44-admin-agent-definitions.png": {
    "width": 1440,
    "height": 900
  },
  "45-admin-runner-studio.png": {
    "width": 1440,
    "height": 900
  },
  "46-admin-link-auditor.png": {
    "width": 1440,
    "height": 900
  },
  "47-admin-link-auditor-inspect-drawer.png": {
    "width": 1440,
    "height": 900
  },
  "48-admin-link-auditor-purge-modal.png": {
    "width": 1440,
    "height": 900
  },
  "49-admin-plane-import-studio.png": {
    "width": 1440,
    "height": 900
  },
  "50-workflow-studio-dry-run-drawer.png": {
    "width": 1440,
    "height": 900
  },
  "51-workflow-bind-git-repo-modal.png": {
    "width": 1440,
    "height": 900
  },
  "52-custom-fields-dual-control.png": {
    "width": 1440,
    "height": 900
  },
  "53-custom-fields-test-execute.png": {
    "width": 1440,
    "height": 900
  },
  "54-project-settings-studio.png": {
    "width": 1440,
    "height": 900
  },
  "55-project-workflow-states-wip.png": {
    "width": 1440,
    "height": 900
  },
  "56-project-members-access-acl.png": {
    "width": 1440,
    "height": 900
  },
  "57-standalone-backup-restore-modal.png": {
    "width": 1440,
    "height": 900
  },
  "58-mcp-client-snippets-mint.png": {
    "width": 1440,
    "height": 900
  },
  "59-mcp-scope-badge.png": {
    "width": 1440,
    "height": 900
  },
  "60-agent-validation-modal.png": {
    "width": 1440,
    "height": 900
  },
  "61-runner-mint-token-modal.png": {
    "width": 1440,
    "height": 900
  },
  "62-ai-provider-gemini-top-key-probe.png": {
    "width": 1440,
    "height": 900
  },
  "63-ai-provider-ollama-probed-models.png": {
    "width": 1440,
    "height": 900
  },
  "64-agent-qa-done-definition.png": {
    "width": 1440,
    "height": 900
  },
  "65-workflow-attach-qa-done-gate.png": {
    "width": 1440,
    "height": 900
  },
  "66-qa-gate-positive-approved-done.png": {
    "width": 1440,
    "height": 900
  },
  "67-qa-gate-negative-saturn-ice-cream-vetoed.png": {
    "width": 1440,
    "height": 900
  },
  "68-admin-browser-qa.png": {
    "width": 1440,
    "height": 900
  },
  "69-standard-user-negative-rbac.png": {
    "width": 1440,
    "height": 900
  },
  "70-mcp-scoping-and-rework-loop.png": {
    "width": 1440,
    "height": 900
  },
  "71-plane-migration-dry-run.png": {
    "width": 1440,
    "height": 900
  },
  "rc-ollama-01-provider-probe.png": {
    "width": 1440,
    "height": 900
  },
  "rc-ollama-02-agent-definition.png": {
    "width": 1440,
    "height": 900
  },
  "rc-ollama-03-workflow-hook.png": {
    "width": 1440,
    "height": 900
  },
  "rc-ollama-04-positive-done.png": {
    "width": 1440,
    "height": 900
  },
  "rc-ollama-05-positive-comment.png": {
    "width": 1440,
    "height": 900
  },
  "rc-ollama-06-negative-blocked.png": {
    "width": 1440,
    "height": 900
  },
  "rc-ollama-07-negative-comment.png": {
    "width": 1440,
    "height": 900
  },
  "slice1-custom-rbac-policy-builder.png": {
    "width": 1440,
    "height": 900
  },
  "slice1-desktop-1024x768.png": {
    "width": 1024,
    "height": 768
  },
  "slice1-desktop-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice1-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice1-ldap-test-draft-success.png": {
    "width": 1440,
    "height": 900
  },
  "slice1-mobile-portrait-390x844.png": {
    "width": 390,
    "height": 844
  },
  "slice1-oidc-verified-claim-linked.png": {
    "width": 1440,
    "height": 900
  },
  "slice1-passkey-webauthn-registered.png": {
    "width": 1440,
    "height": 900
  },
  "slice1-tablet-portrait-768x1024.png": {
    "width": 768,
    "height": 1024
  },
  "slice1-totp-recovery-codes.png": {
    "width": 1440,
    "height": 900
  },
  "slice1-websudo-replay-active.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-agent-studio-1024x768-tablet-landscape.png": {
    "width": 1024,
    "height": 768
  },
  "slice2-agent-studio-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-agent-studio-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-agent-studio-390x844-mobile-portrait.png": {
    "width": 390,
    "height": 844
  },
  "slice2-agent-studio-768x1024-tablet-portrait.png": {
    "width": 768,
    "height": 1024
  },
  "slice2-agent-validation-modal-trace.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-ai-budget-modal-freeze.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-ai-budget-modal-unlimited.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-ai-provider-drawer-create.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-ai-studio-1024x768-tablet-landscape.png": {
    "width": 1024,
    "height": 768
  },
  "slice2-ai-studio-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-ai-studio-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-ai-studio-390x844-mobile-portrait.png": {
    "width": 390,
    "height": 844
  },
  "slice2-ai-studio-768x1024-tablet-portrait.png": {
    "width": 768,
    "height": 1024
  },
  "slice2-onboarding-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-onboarding-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-runner-mint-token-modal.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-runner-studio-1024x768-tablet-landscape.png": {
    "width": 1024,
    "height": 768
  },
  "slice2-runner-studio-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-runner-studio-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice2-runner-studio-390x844-mobile-portrait.png": {
    "width": 390,
    "height": 844
  },
  "slice2-runner-studio-768x1024-tablet-portrait.png": {
    "width": 768,
    "height": 1024
  },
  "slice3-connect-oauth-modal.png": {
    "width": 1440,
    "height": 900
  },
  "slice3-device-activate-page.png": {
    "width": 1440,
    "height": 900
  },
  "slice3-mcp-access-studio-mint-modal.png": {
    "width": 1440,
    "height": 900
  },
  "slice3-mcp-config-snippet-modal.png": {
    "width": 1440,
    "height": 900
  },
  "slice3-oauth-governance-bulk-purge.png": {
    "width": 1440,
    "height": 900
  },
  "slice3-oauth-governance-paginated-500.png": {
    "width": 1440,
    "height": 900
  },
  "slice3-workload-oidc-studio.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-diagnostics-1024x768-tablet-landscape.png": {
    "width": 1024,
    "height": 768
  },
  "slice4-diagnostics-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-diagnostics-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-diagnostics-390x844-mobile-portrait.png": {
    "width": 390,
    "height": 844
  },
  "slice4-diagnostics-768x1024-tablet-portrait.png": {
    "width": 768,
    "height": 1024
  },
  "slice4-diagnostics-realtime-probe-active.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-imports-1024x768-tablet-landscape.png": {
    "width": 1024,
    "height": 768
  },
  "slice4-imports-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-imports-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-imports-390x844-mobile-portrait.png": {
    "width": 390,
    "height": 844
  },
  "slice4-imports-768x1024-tablet-portrait.png": {
    "width": 768,
    "height": 1024
  },
  "slice4-imports-multi-source-tabs.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-link-auditor-1024x768-tablet-landscape.png": {
    "width": 1024,
    "height": 768
  },
  "slice4-link-auditor-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-link-auditor-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-link-auditor-390x844-mobile-portrait.png": {
    "width": 390,
    "height": 844
  },
  "slice4-link-auditor-768x1024-tablet-portrait.png": {
    "width": 768,
    "height": 1024
  },
  "slice4-link-auditor-integrity-scan-active.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-standalone-1024x768-tablet-landscape.png": {
    "width": 1024,
    "height": 768
  },
  "slice4-standalone-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-standalone-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice4-standalone-390x844-mobile-portrait.png": {
    "width": 390,
    "height": 844
  },
  "slice4-standalone-768x1024-tablet-portrait.png": {
    "width": 768,
    "height": 1024
  },
  "slice4-standalone-backups-snapshot-history.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-custom-fields-editor-tier-a-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-custom-fields-escalation-dual-control-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-custom-fields-structured-format-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-custom-fields-studio-desktop-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-custom-fields-studio-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-custom-fields-studio-mobile-portrait-390x844.png": {
    "width": 390,
    "height": 844
  },
  "slice5-custom-fields-studio-tablet-landscape-1024x768.png": {
    "width": 1024,
    "height": 768
  },
  "slice5-custom-fields-studio-tablet-portrait-768x1024.png": {
    "width": 768,
    "height": 1024
  },
  "slice5-personal-settings-desktop-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-personal-settings-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-personal-settings-mobile-portrait-390x844.png": {
    "width": 390,
    "height": 844
  },
  "slice5-personal-settings-tablet-landscape-1024x768.png": {
    "width": 1024,
    "height": 768
  },
  "slice5-personal-settings-tablet-portrait-768x1024.png": {
    "width": 768,
    "height": 1024
  },
  "slice5-project-settings-danger-zone-desktop-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-project-settings-danger-zone-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-project-settings-danger-zone-mobile-portrait-390x844.png": {
    "width": 390,
    "height": 844
  },
  "slice5-project-settings-danger-zone-tablet-landscape-1024x768.png": {
    "width": 1024,
    "height": 768
  },
  "slice5-project-settings-danger-zone-tablet-portrait-768x1024.png": {
    "width": 768,
    "height": 1024
  },
  "slice5-project-settings-priorities-desktop-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-project-settings-priorities-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-project-settings-priorities-mobile-portrait-390x844.png": {
    "width": 390,
    "height": 844
  },
  "slice5-project-settings-priorities-tablet-landscape-1024x768.png": {
    "width": 1024,
    "height": 768
  },
  "slice5-project-settings-priorities-tablet-portrait-768x1024.png": {
    "width": 768,
    "height": 1024
  },
  "slice5-project-settings-wip-limits-desktop-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-project-settings-wip-limits-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-project-settings-wip-limits-mobile-portrait-390x844.png": {
    "width": 390,
    "height": 844
  },
  "slice5-project-settings-wip-limits-tablet-landscape-1024x768.png": {
    "width": 1024,
    "height": 768
  },
  "slice5-project-settings-wip-limits-tablet-portrait-768x1024.png": {
    "width": 768,
    "height": 1024
  },
  "slice5-workflow-attach-hook-dialog-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-workflow-dry-run-drawer-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-workflow-git-repo-bindings-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-workflow-studio-desktop-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-workflow-studio-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-workflow-studio-mobile-portrait-390x844.png": {
    "width": 390,
    "height": 844
  },
  "slice5-workflow-studio-tablet-landscape-1024x768.png": {
    "width": 1024,
    "height": 768
  },
  "slice5-workflow-studio-tablet-portrait-768x1024.png": {
    "width": 768,
    "height": 1024
  },
  "slice5-workspace-settings-general-desktop-1440x900-dark.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-workspace-settings-general-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-workspace-settings-general-mobile-portrait-390x844.png": {
    "width": 390,
    "height": 844
  },
  "slice5-workspace-settings-general-tablet-landscape-1024x768.png": {
    "width": 1024,
    "height": 768
  },
  "slice5-workspace-settings-general-tablet-portrait-768x1024.png": {
    "width": 768,
    "height": 1024
  },
  "slice5-workspace-settings-groups-nested-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  },
  "slice5-workspace-settings-trash-retention-desktop-1440x900-light.png": {
    "width": 1440,
    "height": 900
  }
};

export const CHAPTER_BY_SLUG: Record<string, WikiChapter> = Object.fromEntries(
  WIKI_CHAPTERS.map((ch) => [ch.slug, ch]),
);

export function resolveChapterSlug(slugOrAlias: string): string {
  let normalized = slugOrAlias.toLowerCase().trim();
  while (normalized.startsWith('#')) {
    normalized = normalized.slice(1);
  }
  const maxHops = 8;
  const visited = new Set<string>([normalized]);
  let current = normalized;
  for (let hop = 0; hop < maxHops; hop += 1) {
    if (Object.prototype.hasOwnProperty.call(CHAPTER_BY_SLUG, current)) {
      return current;
    }
    const rawNext = Object.prototype.hasOwnProperty.call(SLUG_ALIASES, current)
      ? SLUG_ALIASES[current]
      : undefined;
    if (!rawNext) {
      return current;
    }
    const nextSlug = rawNext.toLowerCase().trim();
    if (!nextSlug || visited.has(nextSlug)) {
      return current;
    }
    visited.add(nextSlug);
    current = nextSlug;
  }
  return current;
}

export function getChapter(slugOrAlias: string): WikiChapter | undefined {
  const resolved = resolveChapterSlug(slugOrAlias);
  return CHAPTER_BY_SLUG[resolved];
}
