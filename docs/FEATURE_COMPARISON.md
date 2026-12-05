# Feature Comparison

A kanban is just a kanban until you start digging deeper. On the surface, every issue tracker presents identical columns, draggable cards, and basic workflow states. The real architectural divergence begins the moment you inspect paywalled enterprise controls, database-level security invariants, canonical Markdown integrity, multi-agent concurrency primitives, and native agent/MCP execution gates. While commercial SaaS, copyleft boards, and external agent runners lock custom properties, audit logs, Single Sign-On, and AI integrations behind per-seat subscription tiers, 1:1 REST-wrapper MCP schemas, or headless external-tracker daemons, `👍kanban` ships a unified, security-first, agent-first platform under a pure Apache-2.0 license. Below is the full 50-feature technical capability matrix comparing `👍kanban` directly against legacy trackers, modern boards, and autonomous agent orchestrators, followed by an honest non-goal compatibility and routing guide.

**Edition & Verification Date:** 2026-12-04

**Legend**

* `✅` **Included:** Built into the core product (free in FOSS/free tiers, or included in the entry commercial plan when no free tier exists).
* `🔐` **Partial / Paywall-Capped:** Basic, single-node, or subset capability is included; full enforcement, scale, or hierarchy is missing or locked behind a paid tier.
* `🆓🔌` **Free Extension:** Free via a separate official plugin, external MCP server package, or external CLI harness.
* `💰` **Paid Tier:** Locked behind higher per-seat subscription tiers (Pro, Business, Premium, or Enterprise).
* `💸` **Extra Cost:** Separate paid product, paid Marketplace add-on, or metered credit/runner billing.
* `❌` **None:** Unsupported.

---

## 1. Security, Identity, Audit & Deployment

| Feature | 👍kanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Permissive FOSS License | ✅ | ❌ | ❌ | ❌ | ✅ | ✅ | ❌ | ❌ |
| On-Prem Multi-Container | 🔐 | ❌ | ✅ | 💰 | 🔐 | ❌ | ❌ | 💰 |
| Single-Container Run | ✅ | ❌ | ❌ | ❌ | ✅ | ❌ | ❌ | ❌ |
| Active Directory / LDAP | ✅ | 💸 | 💰 | 💰 | ❌ | ❌ | 💸 | ✅ |
| OIDC | ✅ | 💸 | 💰 | 💰 | ❌ | ❌ | 💸 | ✅ |
| Passkeys & Break-Glass | ✅ | 🔐 | 💰 | 🔐 | ❌ | ❌ | 💰 | 💰 |
| Object RBAC & Explicit DENY | ✅ | 💰 | 💰 | 💰 | ❌ | ❌ | ✅ | ✅ |
| Workspace/Issue/Field RBAC | ✅ | 💸 | ❌ | ❌ | ❌ | ❌ | 💰 | ✅ |
| Shared-With Pill & DB RLS | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Workspace Audit Logs | ✅ | 💰 | 💰 | 💰 | ❌ | ❌ | 💰 | ✅ |

Vibe Kanban and OpenAI Symphony are permissive `Apache-2.0` (`✅`): Vibe Kanban runs as a single-user local CLI/container (`✅`) and ships a separate `crates/remote` Postgres + ElectricSQL Docker Compose stack (`🔐`, configured with `ELECTRIC_INSECURE: true` and minimal GitHub/Google OAuth or shared-password admin auth), whereas OpenAI Symphony is documented as an engineering preview for trusted environments that runs as a host Elixir/OTP daemon or Burrito binary rather than OCI containers (`❌`), executes repo-local `WORKFLOW.md` hooks via `bash -lc`, omits multi-tenant auth/OIDC/LDAP/Passkeys/RBAC (`❌`), and keeps no persistent database or immutable audit ledger (`❌`). Plane supports multi-container self-hosting (`✅`), though its evaluation-only `plane-aio` image bundles stateless app processes that still require four external stateful services (`PostgreSQL`, `Redis`, `RabbitMQ`, and `S3/MinIO` -> `❌` on `Single-Container Run`). For enterprise identity, commercial vendors lock directory access and Single Sign-On behind steep paywalls: Jira requires Atlassian Guard ($3.00-$4.35/user/month) or separate Crowd/Data Center licenses for SAML/OIDC and directory sync (`💸`), while offering personal account passkeys (`🔐`) and product-level audit logs on paid plans (`💰`); Plane gates OIDC, SAML, and direct LDAP/Active Directory group sync behind paid commercial and Enterprise Grid plans (`💰`); GitHub restricts SAML/OIDC SSO and direct on-prem LDAP authentication to GitHub Enterprise (`💰`) while allowing personal passkeys (`🔐`); Businessmap requires a paid modular SSO add-on or custom Enterprise contract (`💸`); and only Codebeamer includes built-in direct LDAP/Active Directory bind and native OIDC Authorization Code support in its base platform (`✅`). Furthermore, only Codebeamer ships native per-field tracker RBAC (`✅`), while none of the seven enforces PostgreSQL Row-Level Security with a ubiquitous per-object `shared_with` pill (`❌`). **`👍kanban`** is 100% permissive `Apache-2.0` (`✅`) across its turnkey standalone (`docker run`) embedded-PG16 container and 5-network Docker Compose topology (preview for dedicated `agent-runtime` and `script-sandbox` service stubs while `GateWorkerRunner` and Wasmtime execute in-process), shipping direct native `LDAPS`/`StartTLS` protocol bind with RFC 4515 escaping and directory group mapping alongside Multi-Card `OIDC`/`OAuth 2.0` with PKCE `S256` and JWKS claim validation, WebAuthn Passkeys with break-glass triggers and hardware MFA step-up enforcement (`AAL2`), 7-tier Object RBAC with explicit `DENY` ACLs, PostgreSQL 16 `FORCE ROW LEVEL SECURITY` surfaced via the `🛡️` Shared-With Header Pill, an immutable SHA-256 hash-chained audit ledger, granular 30-permission Workspace, Issue, and Field-level RBAC across custom multi-role user labels, HKDF-HMAC internal service authentication, and monotonic `CredentialBoundary` capability bitmasks and CIDR whitelisting across REST, RLS, and MCP (`✅`).

---

## 2. Agentic Tasks, MCP, AI & Workflow Gates

| Feature | 👍kanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| MCP Server | ✅ | 🆓🔌 | 🆓🔌 | 🆓🔌 | ✅ | ❌ | ✅ | 🔐 |
| Low-Token Scoped MCP | ✅ | ❌ | ❌ | 🔐 | 🔐 | ❌ | ❌ | ❌ |
| 2-Stage MCP Delete Gate | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| /llms.txt & Skills Discovery | ✅ | 🔐 | 🔐 | 🆓🔌 | 🔐 | 🔐 | 🔐 | ❌ |
| Cloud AI Integration | ✅ | 💰 | 💸 | 🔐 | 💸 | 💸 | ✅ | 💸 |
| Air-Gap Local Ollama | ✅ | ❌ | ❌ | ❌ | 🆓🔌 | 🆓🔌 | ❌ | ❌ |
| Inline Editor AI Autocomplete | ✅ | 💸 | 💰 | 💸 | ❌ | ❌ | ❌ | ❌ |
| Sync Transition Gates | ✅ | 🔐 | 💰 | ❌ | ❌ | ❌ | ✅ | ✅ |
| Async :ro Repo Gate | ✅ | ❌ | ❌ | 💸 | ❌ | ❌ | ❌ | ❌ |

Businessmap includes a native OAuth Remote MCP server in its entry Standard plan `AI Tools` (`✅`), Codebeamer announced a read-only `Codebeamer AI MCP Server` preview on December 1, 2026 under its paid Codebeamer AI add-on (`🔐`), Vibe Kanban bundles `--mcp` directly (`✅` with partial `--mode orchestrator` scoping `🔐`), and Jira, Plane, and GitHub ship MCP through separate external connectors or packages (`🆓🔌`) that expose broad JSON schemas rather than low-token YAML intent surfaces (GitHub's `github-mcp-server` supports `--toolsets` filtering `🔐`). OpenAI Symphony does not expose an MCP server (`❌`): it drives a `codex app-server` subprocess over stdio JSON-RPC (relying on metered OpenAI/Codex billing `💸` or external `codex --oss` Ollama configuration `🆓🔌`), passes through raw host-authenticated tracker tools (`linear_graphql`, `github_api`, `asana_api`) without project-boundary scoping or 2-stage delete gates (`❌`), and runs read-write workspace clones (`approval_policy: never`, `networkAccess: true`). On AI authoring, Atlassian Rovo (`💰` bundled into paid Cloud tiers with pooled monthly Rovo credits and `💸` metered credit overages, excluded on Free), Plane AI (`💰` / `💸`), and GitHub Copilot (`🔐` free tier cap / `💸` paid) fairly offer prompt-driven generation, summaries, and chat assistance (with Copilot also providing inline IDE autocomplete), whereas **`👍kanban`** delivers built-in BYOK inline editor ghost-text autocomplete (Sparkle) directly inside ticket, sticky, comment, and doc editors with `<20ms` server-side RLS context assembly (`18ms` `READ ONLY` query) followed by provider-dependent streaming LLM generation (`1,500ms` cloud default, `3,000ms` local Ollama default with `think: false` and `num_ctx: 4096`). For machine-readable discovery and skills, GitHub ships the `gh skill` CLI (`v2.90.0`) alongside `docs.github.com/llms.txt` (`🆓🔌`), while Jira (`atlassian.com/llms.txt`), Plane (`plane.so/llms.txt`, `docs.plane.so/llms.txt` + `llms-full.txt`, `developers.plane.so/llms.txt`, `.well-known/agent-card.json` & `mcp.json`, and Pro-gated AI Skills), Vibe Kanban (`vibekanban.com/docs/llms.txt`), OpenAI Symphony (repo-local `.codex/skills/`), and Businessmap (`businessmap.io/llms.txt`) publish vendor-hosted `llms.txt`, `.well-known`, or repo-skill subsets (`🔐`; Codebeamer `❌`). On synchronous workflow gates, Jira includes built-in blocking workflow validators (Field Required, Regex, Date, Parent, and Permission checks) on Free and Standard with a 10-user Free cap while custom expression or script validators require Forge `jira:workflowValidator` apps or paid ScriptRunner/JMWE (`🔐`), and Businessmap includes synchronous Arrival/Departure Rules and Exit Criteria in Standard (`✅`, whereas event-driven Business Rules automation is an add-on `💸`), alongside Codebeamer (`✅`). None of the other seven holds Kanban transitions in a non-blocking provisional gate while an agent forensically audits a read-only repository mount (`❌`) - GitHub only runs metered or capped post-event Actions or Copilot checks (`💸`). **`👍kanban`** ships three built-in intent-scoped MCP surfaces (`/mcp/agent` with 10 tools under `<= 2,450` estimated schema tokens `[chars/4]`, `/mcp/docs` with 3 tools under `<= 1,350` estimated schema tokens, and 12 isolated `/mcp/admin` governance tools, with configurable `summary`/`standard`/`full` compact YAML detail tiers cutting response payloads `>=78%` and 2-stage `request_delete` -> `execute_delete` confirmation), vendor-neutral BYOK Cloud AI (`openai`, `gemini`) and native air-gapped `ollama`, per-instance `GET /llms.txt`, `/llms-full.txt`, `/llms-skills/{slug}.md`, and `/api/v1/system/skills` with SHA-256 content checksums, `<25ms` synchronous Wasm transition validators, and two-phase non-blocking async agent transition gates (`⏳🤖` -> `✅🤖`/`🛑🤖`) over `:ro` repository mounts (`✅`). In addition, `👍kanban` delivers cached `summary` detail-tier responses for `<50ms` first-token agent reads and dedicated per-issue agent workpad slots with rework circuit breakers.

---

## 3. Issue Tracker & Kanban Board

| Feature | 👍kanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Free Forever Tier | ✅ | 🔐 | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| Issue Tracker | ✅ | 🔐 | ✅ | ✅ | 🔐 | ❌ | ✅ | ✅ |
| Kanban Board | ✅ | 🔐 | ✅ | ✅ | 🔐 | ❌ | ✅ | ✅ |
| Five Native Views | ✅ | 🔐 | ✅ | 🔐 | ❌ | ❌ | ✅ | ✅ |
| 2D Swimlanes & Hard WIP | ✅ | 🔐 | 🔐 | 🔐 | ❌ | ❌ | ✅ | ✅ |
| Cycles & Hidden Modules | ✅ | 🔐 | ✅ | 🔐 | ❌ | ❌ | ❌ | ✅ |
| Sub-Issue DAG & Links | ✅ | 🔐 | 🔐 | ✅ | 🔐 | ❌ | ✅ | ✅ |
| Custom Properties | ✅ | ✅ | 💰 | ✅ | ❌ | ❌ | ✅ | ✅ |
| Free-Text Assignee Tag | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Audited Creator Override | ✅ | 💰 | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Rule-Gated Archive | ✅ | 💰 | ✅ | ✅ | ❌ | ❌ | ✅ | ✅ |
| Blast-Radius Soft Delete | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Sandboxed Script Fields | ✅ | 💸 | ❌ | ❌ | ❌ | ❌ | ❌ | 🔐 |

OpenAI Symphony is free `Apache-2.0` software (`✅`), but it is a headless polling orchestrator and Phoenix LiveView run monitor rather than an issue tracker or Kanban board - requiring an external system of record such as Linear, GitHub Issues, Jira Cloud, Asana, or GitLab (`❌` across both Issue Tracker and Kanban Board rows, as well as view, hierarchy, property, and lifecycle rows). In team environments, an **Issue Tracker** serves as the persistent multi-user transactional system of record (managing deterministic keys, lifecycles, states, priorities, types, links, and audit history), whereas a **Kanban Board** provides the interactive visual drag-and-drop workflow surface (columns, cards, WIP constraints, and stage velocity). Jira caps both its issue tracker and boards at 10 users on Free (`🔐`) and gates cross-project Gantt plans, deep hierarchies, and archiving behind Premium (`💰`), while scripted fields require paid Marketplace apps like ScriptRunner (`💸`). Plane Free and AGPLv3 CE include persistent issue tracking, board views, and all five native layouts (`List`, `Board`, `Calendar`, `Spreadsheet`, `Gantt` `✅`) while gating custom properties behind paid tiers (`💰`), and GitHub includes persistent issues and boards (`✅`) while lacking Calendar views and hard-blocking WIP limits (`🔐`). Following Bloop's April 10, 2026 shutdown notice and May 2026 hosted cloud wind-down, Vibe Kanban `v0.1.44` (PR `#3387`) and `v0.1.47` (PR `#3516`) removed local Kanban boards and issue tracking from standalone `npx vibe-kanban` unless linked via `VK_SHARED_API_BASE` to a self-hosted `crates/remote` stack (`🔐`). Businessmap and Codebeamer provide robust issue systems, Kanban boards, and five native views (`✅`), though neither offers a free tier (`❌`), and Codebeamer ships declarative read-only JBoss EL / UEL computed formula fields natively while running custom Java extensions unsandboxed in the host JVM (`🔐`). **`👍kanban`** unifies both the persistent multi-user Issue Tracker and visual Kanban Board in its free `Apache-2.0` core (`✅`), shipping all five native views (`List`, `Board`, `Table`, `Calendar`, `Timeline`), 2D swimlanes with hard WIP limits, cycle-checked DAG hierarchies, hybrid principal + free-text `🏷️` assignee tags, audited `🔄` creator overrides, blast-radius soft delete, and in-process Wasmtime and host-probed `nsjail` sandboxed script fields (`✅`). `👍kanban` also includes the Master-Detail Issue Navigator, Searchable State Filter Popovers with Active/All/None presets and cookie persistence, recipient-scoped realtime WS/SSE notifications with multi-tab synchronization, deterministic build version metadata `0.{release}.{commits}` with commit verification, and the Unified Admin Diagnostics & Link Inspector Studio at `/admin/diagnostics`.

---

## 4. Docs, Stickies, Markdown & Object Graph

| Feature | 👍kanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Project Docs / Wiki | ✅ | 🔐 | 🔐 | 🔐 | ❌ | ❌ | ✅ | ✅ |
| Project Stickies | ✅ | 🔐 | ✅ | ❌ | ❌ | ❌ | ✅ | ❌ |
| Smart Sticky -> Doc Promo | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Canonical Markdown DB | ✅ | ❌ | ❌ | ✅ | ✅ | ❌ | ❌ | ❌ |
| Paste-Injection Pruner | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Mermaid, Safe SVG & Proxy | ✅ | 💸 | ❌ | ✅ | ❌ | ❌ | ❌ | ❌ |
| Broken/ACL Link Auditor | ✅ | 💸 | ❌ | ❌ | ❌ | ❌ | ❌ | 🔐 |
| Synaptic Hybrid Vector Search | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |

Jira splits Docs and Stickies into the separate Confluence Cloud product, which offers a Free tier up to 10 users with unlimited pages and 3 active whiteboards per user without custom page or board permissions, and per-seat billing (`💸`) above 10 users (`🔐`), symmetric with GitHub restricting private-repo Wikis to paid plans (`🔐`) and Plane gating full team Wiki spaces (`🔐`). Businessmap includes native hierarchical Docs attachable to boards and cards alongside board stickies in its entry Standard plan (`✅`, storing rich HTML rather than canonical Markdown `❌`), Codebeamer includes native hierarchical document management (`✅`), and OpenAI Symphony is database-less - reading only a repo-local `WORKFLOW.md` YAML + Liquid prompt template with no Docs, Stickies, Markdown persistence DB, diagram pipeline, link auditor, or search index (`❌`). Across all seven competitor platforms, search remains limited to keyword text matching or requires external cloud-egress AI subscriptions (such as Atlassian Rovo, bundled into paid Cloud tiers with metered Rovo credit pools); none of the seven provides zero-egress local vector search or entity-graph activation spreading (`❌`). Only **`👍kanban`**, GitHub, and Vibe Kanban store pure Markdown records natively (`✅`), and only Codebeamer flags "suspected" upstream links manually without automated graph purging (`🔐`). **`👍kanban`** unifies `ltree` hierarchical Docs and Project Overview Stickies with 1-click ACL-preserving Sticky-to-Doc promotion (`💡📄`), auto-converts pasted HTML/Rich Text into 100% canonical UTF-8 Markdown while pruning hidden-DOM paste-injection and UTF-16 lone surrogates, renders Web Worker Mermaid diagrams and `nh3`-scrubbed SVGs through an SSRF-guarded media proxy, and runs an automated 6-reason Object Link Auditor & Purger (`✅`). Furthermore, **`👍kanban`** delivers native `Synaptic Hybrid Vector Search` featuring zero-egress SHA-256-pinned local `bge-small-en-v1.5-int8` ONNX embeddings, `pgvector` HNSW index acceleration with `hnsw.iterative_scan`, Reciprocal Rank Fusion (RRF) combining vector and lexical rankings, and 2-hop RLS-governed activation spreading across typed `object_links` (`✅`). Strict Markdown-only prose persistence guarantees UTF-16 lone-surrogate rejection (`INVALID_UTF8_SURROGATE`) and DOM paste-jacking pruning across all ticket prose and document nodes.

---

## 5. Orchestration, Provenance & Day-2 Operations

| Feature | 👍kanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Atomic Agent Lease & Fencing | ✅ | ❌ | ❌ | ❌ | 🔐 | 🔐 | ❌ | ❌ |
| Provenance & Blast-Radius Gate | ✅ | ❌ | ❌ | 🔐 | ❌ | ❌ | ❌ | ❌ |
| Dedicated Agent Workpad Slot | ✅ | ❌ | ❌ | ❌ | 🔐 | 🆓🔌 | ❌ | ❌ |
| Pre-Write Secret Redaction | ✅ | 💸 | ❌ | 🔐 | ❌ | ❌ | ❌ | ❌ |
| Crypto-Shredded Audit Chain | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Ephemeral OIDC Agent Auth | ✅ | 💰 | ❌ | ✅ | ❌ | ❌ | ❌ | 💰 |
| Git Worktree / PR & Sig Gate | ✅ | 🆓🔌 | 🆓🔌 | ✅ | ✅ | 🆓🔌 | 🆓🔌 | ✅ |
| Idempotent Import & Full Export | ✅ | 🔐 | 🔐 | ✅ | ❌ | ❌ | 💰 | ✅ |
| Deterministic JSON/Unix CLI | ✅ | 🆓🔌 | ❌ | ✅ | ❌ | ❌ | ❌ | ❌ |
| Native CFD, Lead & Aging WIP | ✅ | 🔐 | 💰 | 🔐 | ❌ | ❌ | ✅ | 🔐 |

OpenAI Symphony tracks single-daemon claims in volatile memory (`🔐`) and relies on external `WORKFLOW.md` comment scraping (`🆓🔌`) with no Unix board CLI (`❌`), while GitHub gates private-repo secret push-protection (`🔐`), Businessmap leads on native Lean flow analytics (`✅`), and Codebeamer enforces ALM commit/release traceability (`✅`). **`👍kanban`** ships all ten Day-2 enterprise and fleet-scale capabilities directly in its free `Apache-2.0` core (`✅`): `Atomic Agent Lease & Fencing` via PostgreSQL `issue_leases` and monotonic `fencing_token` CAS; `Provenance & Blast-Radius Gate` via provenance trust tiers, CSPRNG delimiter spotlighting, and static PostgreSQL RLS `CredentialBoundary` capability/project scoping (replacing session-wide read-taint to contain unauthorized cross-project or secret exfiltration without preventing an LLM from acting within its granted write scope, whereas external `github-mcp-server` provides best-effort content sanitization and opt-in public-repo `--lockdown-mode` `🔐`); `Dedicated Agent Workpad Slot` via silent per-issue `issue_workpads` and rework-loop circuit breakers; `Pre-Write Secret Redaction` via synchronous pre-persistence Shannon-entropy secret push-protection; `Crypto-Shredded Audit Chain` via envelope-encrypted `activity_record_keys`; `Ephemeral OIDC Agent Auth` via RFC 8693 headless workload OIDC token exchange; `Git Worktree / PR & Sig Gate` via SSRF-hardened SCM webhooks and `SSH`/`GPG`/`Sigstore` & SLSA attestation gates; `Idempotent Import & Full Export` via idempotent SHA-256 Jira/GitHub/Linear/Plane Markdown and metadata importers with legacy key-alias redirects (with Jira ADF smart-link/card URL preservation tracked separately), CSV/AES-256 ZIP export, and deterministic `JSONL` + `.md` archives; `Deterministic JSON/Unix CLI` via schema-driven `kanban-ctl` and `kanban-cli --filter ... --json` with `hnsw.iterative_scan` RLS vector recall; and `Native CFD, Lead & Aging WIP` via native CFD, Aging WIP, Cycle/Lead Time `p50`/`p85`/`p95` scatterplots, 10,000-iteration Monte Carlo forecasting, and Jinja2 multi-format compliance reporting.

---

## Skeptic's FAQ & Methodology Notes

### How were these 50 capabilities scored and verified?
- **Public Documentation & Entry-Tier Rule:** Every column reflects publicly documented capabilities across official pricing tiers, security docs, and open-source repositories. For freemium products (Jira Cloud, Plane, GitHub), `✅` indicates inclusion in the free or open-source core tier, `🔐` marks features present with user/usage caps or partial scope, `💰` marks features gated behind paid per-seat plans, and `💸` marks separate paid products, Marketplace apps, or metered credit billing. For commercial-only platforms with no free tier (Businessmap, Codebeamer), `✅` indicates inclusion in the entry commercial plan.
- **Fair Credit for Competitor AI & Tooling:** Atlassian Rovo (`💰` bundled into paid Cloud tiers with pooled monthly credits + `💸` metered credit overages, excluded on Free), Plane AI (`💰` / `💸`), Linear AI (summarized in [`README.md`](https://github.com/ThumbsUp-HQ/kanban/blob/main/README.md)), and GitHub Copilot (`🔐` capped Free / `💸` paid) all ship real AI prompt, summary, triage, or chat assistance, and GitHub Copilot offers inline IDE autocomplete. The `Inline Editor AI Autocomplete` row distinguishes web editor ghost-text fill-in-the-middle completion using your own BYOK/local model from modal prompt/chat assistants.
- **Linear & Other Trackers:** The [`README.md`](https://github.com/ThumbsUp-HQ/kanban/blob/main/README.md) summary matrix compares `👍kanban` directly against Jira Cloud, Linear, Plane, GitHub Projects + Issues, and Vibe Kanban; this extended 9-column matrix additionally evaluates headless/enterprise orchestrators and ALM suites (OpenAI Symphony, Businessmap, Codebeamer).

### Why does 👍kanban show green checkmarks across Sections 1 through 5?
- Sections 1-5 specifically measure the five architectural requirements `👍kanban` was engineered to unify: database-enforced tenant isolation (`FORCE RLS`), low-token isolated MCP surfaces, multi-view Kanban + Issue tracking, canonical Markdown knowledge with paste-injection hygiene, and Day-2 agent orchestration. Note on deployment topology: standalone PG16 (`docker run`) runs all services (`kanban-api`, `/mcp/*`, `OutboxRelay`, `GateWorkerRunner`, and Wasmtime) turnkey in-process today, whereas dedicated `agent-runtime` and `script-sandbox` service containers in the 5-network Docker Compose topology remain preview stubs.
- To avoid one-sided marketing claims, **Section 6** immediately below documents six entire product domains where `👍kanban` intentionally scores `❌` and recommends pairing or choosing dedicated alternatives instead.

### Can Inline Editor AI Autocomplete really respond in under 150ms?
- **No real remote or local LLM guarantees <150ms end-to-end generation on every hardware setup.** The `<20ms` number applies strictly to `👍kanban`'s server-side permission-filtered context retrieval (`app_rls_reader` with an `18ms` `statement_timeout`) and secret scrubbing before calling your model.
- End-to-end suggestion latency is bounded by the configured LLM provider: `👍kanban` uses realistic provider-aware default timeouts of **`1,500ms` for cloud APIs** (OpenAI, Gemini) and **`3,000ms` for local Ollama** (sending `"think": false` and `options.num_ctx: 4096` to prevent reasoning-token stalls and unnecessary 64k KV-cache allocation). Fast `<150ms` p95 targets apply to deterministic offline fixture benchmarks ([`agent/tests/sparkle/test_latency_budget.py`](https://github.com/ThumbsUp-HQ/kanban/blob/main/agent/tests/sparkle/test_latency_budget.py)).

### How can security claims like FORCE RLS and zero telemetry be verified instead of trusted?
- **Zero Telemetry Enforcement:** `👍kanban` contains zero analytics SDKs or phone-home code. Every browser response sends `Content-Security-Policy` with `default-src 'none'; connect-src 'self' wss:` ([`kanban/security/headers.py`](https://github.com/ThumbsUp-HQ/kanban/blob/main/kanban/security/headers.py)), blocking third-party HTTP/HTTPS fetch and beacon egress (bare `wss:` preserves reverse-proxy WebSocket compatibility while host-pinned `wss://<domain>` can be set at Caddy). Self-hosted server processes contact only external hosts you explicitly configure (OIDC/LDAPS IdPs, BYOK LLM providers, or outbound webhooks), and `KB_AIR_GAP_MODE=true` (`KANBAN_AIR_GAP_MODE=true`) fails closed server-side on cloud LLMs, external media-proxy fetches, non-local Git mirrors, and outbound webhooks.
- **Database Row-Level Isolation:** Tenant policies live in PostgreSQL migrations ([`database/migrations/sql/`](https://github.com/ThumbsUp-HQ/kanban/tree/main/database/migrations/sql)), execute under the unprivileged `kanban_app` (`NOBYPASSRLS`) role, and are exercised in CI by [`tests/security/`](https://github.com/ThumbsUp-HQ/kanban/tree/main/tests/security) alongside the per-object `🛡️` Effective Access Inspector.

---

## 6. When 👍kanban Is Not the Right Fit (Intentional Non-Goals)

Because `👍kanban` makes deliberate, opinionated trade-offs around **zero-trust security (Priority #0)**, **agent-first MCP ergonomics (Priority #1)**, and **100% canonical Markdown persistence** ([`docs/ARCHITECTURE_AND_PRODUCT_SPEC.md`](https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/ARCHITECTURE_AND_PRODUCT_SPEC.md)), there are specific use cases it is **not** designed to fit. First is how the 8 compared platforms handle these 6 non-goal domains, followed by a routing guide showing whether to pair a companion tool alongside `👍kanban` (`🔗 Companion`) or adopt a dedicated system of record instead (`🧭 Dedicated`):

| Non-Goal Use Case | 👍kanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Arbitrary Binary / DAM Hosting | ❌ | 🔐 | 🔐 | 🔐 | ❌ | ❌ | 🔐 | ✅ |
| WYSIWYG & Freeform Whiteboards | ❌ | 💸 | ❌ | ❌ | ❌ | ❌ | ✅ | 🔐 |
| Heavy ERP & Financial Billing | ❌ | 💸 | 💰 | ❌ | ❌ | ❌ | 🔐 | ❌ |
| Regulated Safety-Critical ALM | ❌ | 💸 | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ |
| Customer Helpdesk / ITSM | ❌ | 💸 | 💰 | ❌ | ❌ | ❌ | ❌ | ❌ |
| Unreviewed Host Plugins / Iframes | ❌ | 🆓🔌 | ❌ | 🆓🔌 | ✅ | ✅ | ❌ | 🔐 |

* `🔗` **Companion:** Keep `👍kanban` as your hardened engineering and agentic hub, and bridge the specialized workload via links, safe SVG/PNG exports, REST, webhooks, or `/mcp/agent`.
* `🧭` **Dedicated:** Use a purpose-built platform as your primary system of record when this domain governs your daily workflow or regulatory boundary.

| Use Case | 👍kanban Fit | Recommended Tools (FOSS & Commercial) | How to Pair Alongside 👍kanban (or When to Replace) |
| --- | --- | --- | --- |
| **1. Binary / DAM Hosting** | 🔗 Companion | **FOSS:** SeaweedFS (`Apache-2.0`), Garage (`AGPLv3`), RustFS (`Apache-2.0`), Forgejo Releases, Immich, Nextcloud. **Commercial:** AWS S3, GitHub Releases/LFS, Artifactory, Bynder | Host large binaries, CAD, or raw video externally; attach immutable URLs in Markdown or `url`/`badge` custom fields, and embed `PNG`/`WebP`/`SVG` previews via `/api/v1/media-proxy`. |
| **2. WYSIWYG & Whiteboards** | 🔗 Companion | **FOSS:** Excalidraw (`MIT`), Penpot (`MPL-2.0`), BookStack (`MIT`), AFFiNE. **Commercial:** Businessmap Whiteboards, Miro, FigJam, Notion, Confluence | Sketch in Excalidraw/Penpot/Miro and paste exported `.svg`/`.png` snapshots into `👍kanban` (`nh3`-scrubbed), use Mermaid for architecture diagrams, and push action items via `/mcp/agent`. |
| **3. Heavy ERP & Billing** | 🔗 Companion | **FOSS:** Kimai (`AGPLv3`), ERPNext (`GPLv3`), Odoo CE. **Commercial:** Jira + Tempo, Harvest, NetSuite OpenAir, SAP S/4HANA | Run engineering delivery and native flow metrics in `👍kanban`, syncing issue keys and `activity_records` timestamps via REST or SCM webhooks; use an ERP directly if client billing is primary. |
| **4. Safety-Critical ALM** | 🧭 Dedicated | **FOSS:** StrictDoc (`Apache-2.0`), Doorstop, Tuleap. **Commercial:** PTC Codebeamer, Siemens Polarion ALM, Jama Connect | If auditors mandate single-tool DO-178C, ISO 26262, or FDA 21 CFR Part 11 qualification with ReqIF, FMEA, and e-signatures, choose Codebeamer/Polarion directly (or pair Git-backed `StrictDoc` for hybrid software delivery). |
| **5. Customer Helpdesk / ITSM** | 🔗 Companion | **FOSS:** Zammad (`AGPLv3`), Chatwoot (`MIT` CE), FreeScout, GLPI. **Commercial:** Jira Service Management, Zendesk, Freshdesk, ServiceNow | Keep public email intake, live chat, telephony/IVR, and SLA portals in Zammad/Chatwoot/JSM; escalate verified engineering bugs into `👍kanban` via REST or `/mcp/agent` `create_ticket` with `🏷️` external tags. |
| **6. Unreviewed Host Plugins** | 🧭 Dedicated | **FOSS:** Mattermost Plugins (`Apache-2.0` / `AGPLv3`), Discourse, Jenkins. **Commercial:** Jira Marketplace apps, GitHub Apps, Chrome Extensions | If arbitrary third-party JavaScript or host-level iframe execution inside your project management UI is an architectural prerequisite, choose commercial marketplaces directly; `👍kanban` intentionally restricts custom logic to sandboxed Wasmtime / `nsjail` engines with explicit cryptographic approvals. |
