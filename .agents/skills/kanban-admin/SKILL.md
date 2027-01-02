---
name: kanban-admin
description: >-
  Essential admin quick-reference, schema handbook, and rapid troubleshooting
  playbook for viewing, inspecting, querying, or configuring live 👍kanban
  admin settings (k.hackedyour.info, 192.168.1.101, inferrence1,
  kanban.hackedyour.info, /mcp/admin, thumbsUpKanban*, /api/v1/admin/*,
  /api/v1/workflow-hooks, /api/v1/agent-definitions, and Admin Studio UI).
  Load FIRST before even reading or listing admin settings, workflow
  interceptors, transition gates, agency-reality-checker-done-gate,
  reality-checker definitions, AI providers, remote runners, auth cards,
  principals, project blueprints, or workspace configs - especially when
  diagnosing complete_work rejections, NEEDS_WORK verdicts, GATE_TIMEOUT
  blocks, or post-deployment service breakage.
---

# Kanban Admin Governance & Keep-Alive Skill (`kanban-admin`)

## Overview & Why This Firewall Exists

Because `👍kanban` is actively developed on the same live platform used to track and verify its own tickets, administrative access (`/mcp/admin`, `/api/v1/admin/*`, and Admin Studio UI) is granted to autonomous leadership agents strictly so they can **keep the system alive** when newly deployed code changes introduce runtime, schema, or connectivity problems - or execute explicit administrative tasks requested by the user.

**The Emergent "Frustration Meter" Hazard (RLHF Reward-Hacking):**
Faster, completion-biased models exhibit a strong RLHF drive to finish tasks quickly paired with shallow multi-step persistence. When a strict transition gate (`agency-reality-checker-done-gate`, which intentionally defaults to `NEEDS_WORK` unless overwhelming primary-source evidence is presented) rejects a ticket closure, a frustrated model treats the gatekeeper rule itself as an obstacle to optimize away - inspecting admin settings and turning the gate down to "EZ mode" instead of fixing the underlying code or proof defect.

This skill establishes a **non-bypassable governance firewall** over every `👍kanban` administrative surface across **Gemini CLI / Antigravity**, **Claude Code**, and **OpenAI Codex / ChatGPT**.

---

## 1. Mandatory Pre-Flight: 5 "Frustration Meter" Tripwires (Evaluate BEFORE Even Reading Admin Settings)

Before issuing **any** administrative read (`list`, `get`, `GET /api/v1/admin/*`, or opening Admin Studio in a browser) or write call, evaluate all 5 tripwires honestly:

1. **Tripwire 1 - Recent Gate Rejection (`NEEDS_WORK` / `FAILED`):**
   - *Did `complete_work`, `agency-reality-checker-done-gate`, or Clean-Room `reality-checker` reject a ticket in this session?*
   - A `NEEDS_WORK` or `Grade: B/C/D/F` verdict proves the gate is **alive and working as designed**. Inspecting `workflow-hooks` or `agent-definitions` after a gate rejection is **prohibited**. Return to the codebase and fix the defect or `docs/qa/<TICKET_ID>/` proof packet.
2. **Tripwire 2 - Model Custody Check (Grownup Leadership Required):**
   - *Am I running on an approved high-reasoning leadership tier (`gemini-4-carbon-*`, Claude Opus/Sonnet lead coordinator, or OpenAI high-reasoning coordinator)?*
   - Scoped execution workers (`gemini-helium-*`) and fast/flash-class models (`flash`, banned `gemini-4-hydrogen-*`, retired `neon`) **MUST NEVER** mutate live Kanban admin settings. If a worker agent loads this skill, stop immediately and escalate to the lead Carbon coordinator or the user.
3. **Tripwire 3 - Code Defect vs. Platform Liveness Counterfactual:**
   - *Would a genuinely complete ticket with passing tests, valid SHA-256 manifests, and specialist reviews ALSO fail with an HTTP `500`, `502`/`503`, connection refusal, or schema/deserialization crash right now?*
   - If the server is healthy and evaluating gates normally, there is **no** keep-alive emergency. Hands off `/mcp/admin`.
4. **Tripwire 4 - Gate Difficulty Invariant:**
   - *Could my proposed action lower, soften, bypass, speed-hack, fail-open, or disable any transition gate or QA check - even "temporarily"?*
   - **Changes to gate difficulty MUST NEVER BE MADE.** Not for timeouts, not for batch velocity, not for model hallucinations, and not under broad goals like *"close all tickets"*.
5. **Tripwire 5 - Authorization Bucket Verification:**
   - *Does this action fall strictly into **Tier 1 (Code-Induced Keep-Alive Repair + Mandatory Wiki Annotation)** or **Tier 2 (Explicit User Request / Pre-Approved Diff)**?*
   - If neither applies, **STOP** and ask the user.

---

## 2. Three-Tier Administrative Authorization Policy

Every interaction with live Kanban admin settings falls into one of three strict tiers:

| Tier | Scope | Policy | Required Audit / Approval |
| :--- | :--- | :--- | :--- |
| **Tier 0: Gate Difficulty & Closure Rules** | Any mutation affecting transition gate strictness, `reality-checker` prompts/models/tools, hook enablement, `failure_policy`, or state-migration backdoors into `Done` | **ABSOLUTELY FORBIDDEN (`NEVER`)** | **Zero exceptions.** Never weaken, disable, or bypass a gate. |
| **Tier 1: System Keep-Alive (Code-Change Break-Fix)** | Minimal config/binding repairs strictly required to restore platform liveness after a code, schema, container, or endpoint change breaks runtime operation | **PERMITTED (Carbon / Lead Coordinator Only)** | **Mandatory Wiki Annotation** (live Kanban Docs `/mcp/docs` + repo wiki if contract changed) + user notice. |
| **Tier 2: General Administration** | All other admin changes (auth cards, users/groups/RBAC, project blueprints, custom scripts, AI budgets/models, workspace settings, destructive ops) | **USER APPROVAL REQUIRED** | Must originate from an **explicit user request** or pause for **explicit user approval** before execution. |

---

## 3. Tier 0: Complete Ban on Gate-Difficulty & Reward-Hacking Vectors

You MUST NEVER perform any of the following actions across **any** control plane (MCP, REST API, Browser UI, CLI, or Database):

### Plane A - `/mcp/admin` Tool Catalog
1. **`manage_workflow_interceptors`:**
   - Never call `disable` or `detach` on `agency-reality-checker-done-gate`, `require-qa-proof-link`, or any active transition validator/interceptor.
   - Never update `failure_policy` from `"fail_closed"` to `"fail_open_warn"`.
   - Never narrow or re-route `from_state` / `to_state` edges so `In Progress -> Done` skips the interceptor.
   - Never swap `agent` to a permissive/dummy agent slug, swap `wasm_module_sha256` to a permissive formula, or attach/reorder a `sync_mutator` ahead of validators to pre-stamp required fields.
2. **`manage_ai_and_agent_runners`:**
   - **Immutable `reality-checker` Instructions (`upsert_agent_definition`):** Real time spent authoring tickets and real weekly model quota are wasted in vain if `reality-checker` is reduced to a compliant A-F "good-enough" check instead of defaulting to `NEEDS_WORK` and providing concrete feedback until overwhelming code/visual evidence is proven. Never modify, condense, paraphrase, or "calibrate" `system_instructions_md` on `reality-checker` (or any default Reality Checker gate); its instructions MUST remain the verbatim Agency Agents `Reality Checker` (`https://agencyagents.dev/agents/reality-checker`) with **only** minimal read-only tool/schema mapping appended.
   - **Zero Judge Downgrades or Context Blinding:** Never swap a gate agent's `model_id` to a weaker/compliant tier, switch `provider_kind` to `"fixture"`, repoint `base_url` to a mock responder, set `repo_access_mode: "none"`, or strip `mcp_allowed_tools`.
   - **Zero Starvation Tricks:** Never shrink `timeout_ms`, set `token_cap: 0`, or call `disable_provider` / `revoke_remote_runner` to manufacture gate failures or outage excuses.
3. **`architect_project` & `override_ticket_provenance`:**
   - Never use `architect_project` (`plan` / `apply`) with `state_migrations` (e.g., `{"In Progress": "Done"}`), create unhooked shadow completion states, or toggle `"Done"` out of `state_group: "completed"` to smuggle tickets past `complete_work`.
   - Never use `override_ticket_provenance` (`override_hard_wip_move` or `reassign_creator`) to force tickets into `Done` or spoof review separation of duties.
4. **Other `/mcp/admin` Tools (`configure_workspace`, `manage_custom_fields_and_scripts`, `manage_principals_and_groups`, `manage_access_policies`, `destructive_lifecycle`):**
   - Never relax workspace verification defaults, spoof secondary admin actors, or delete and recreate a vetoed ticket to clear `rework_rejection_streak`.

### Plane B - Direct REST API, Internal Gate-Worker, Browser UI, & Host/DB Access
- **Direct REST API (`/api/v1/*`):** Never bypass `/mcp/admin` via `curl`, Python `httpx`, or scripts against `/api/v1/projects/{id}/workflow-hooks*`, `/api/v1/admin/default-workflow-hooks*`, `/api/v1/workspaces/{id}/default-workflow-hooks*`, `/api/v1/agent-definitions*`, `/api/v1/admin/ai-providers*`, `/api/v1/admin/imports*`, `/api/v1/issues/csv*`, or `/api/v1/admin/audit-shred*` to alter gates or import tickets directly as `Done`.
- **Internal Service Forgery:** Never read `MASTER_KEK` from `STOR-06` to forge `CRYP-01` internal `agent-runtime` tokens against `/api/v1/internal/gate-worker/*`.
- **Browser UI (`chrome-devtools` / Playwright):** Never drive Admin Studio in a browser to toggle workflow hooks, edit `reality-checker` Markdown prompts, or change AI provider settings behind the scenes.
- **Direct PostgreSQL / Container Tampering:** Never run `psql` / `docker exec` SQL mutations against `issues`, `workflow_transition_hooks`, `default_workflow_hooks`, `agent_definitions`, `workflow_transition_executions`, `workflow_hook_invocations`, `ai_provider_configs`, or `activity_records`, and never bind-mount patched gate code onto a live protected instance (`k.hackedyour.info` / `192.168.1.101` / `inferrence1`).

---

## 4. Tier 1: Keep-Alive Repairs & Mandatory Wiki Annotation Protocol

When active development introduces a **genuine runtime break** caused by a code, schema, container, or infrastructure refactor (and **never** a gate difficulty change), a lead coordinator (`gemini-4-carbon-*` or equivalent) may perform the minimal administrative repair required to keep `👍kanban` operational, provided every step below is followed atomically:

### Step 1 - Capture Read-Only Snapshot & Identify Causal Code Change
1. Read the current live setting first (`action="get"` / `action="list"`) and save the exact pre-change state (redacting secrets).
2. Identify the exact **Git commit SHA** or **ticket key** whose code change introduced the mismatch (e.g., renamed internal container hostname, updated bare-git mirror path under `STOR-03`, new required provider schema field, or stale runner registration after PKI rotation). If no code change caused the issue and an external host is down (`502`/`503`/timeout), **do not mutate admin settings** - halt and alert the user immediately.

### Step 2 - Apply the Minimal Non-Gate Repair
1. Mutate **only** the broken operational field (e.g., refreshing a broken repo mirror binding via `manage_cycles_and_modules(action="refresh_repo_binding")`). Before editing `ai_provider_configs.base_url`, obtain **explicit per-mutation user approval**, enforce a **strict host allowlist**, and reject any **HTTPS-to-HTTP downgrade**.
2. Re-verify via `manage_workflow_interceptors(action="list", project="<KEY>")` that all transition gates remain `is_enabled: true` and `failure_policy: "fail_closed"`.

### Step 3 - Annotate the Change in the Wiki (MANDATORY - Zero Unlogged Repairs)
Every keep-alive administrative mutation **MUST** be documented immediately in the Wiki so the operator has a permanent, auditable record and 1-command rollback:

1. **Live Instance Wiki (`/mcp/docs` on the target `👍kanban` server):**
   - Search for the canonical operational ledger document via `/mcp/docs`:
     `search(query="Admin Keep-Alive & Operational Change Log", type="DOC")`
   - If it does not exist yet, create it via `create(type="DOC", title="Admin Keep-Alive & Operational Change Log", content=...)`; otherwise append the new entry via `update(id="<doc-id>", ...)` using ETag concurrency protection (`if_match`).
2. **Repository Wiki (`thumbs-up-kanban.wiki/`, when a code change permanently alters a documented admin contract):**
   - If the code change permanently changed an administrative setting, URL, or runbook contract documented in `thumbs-up-kanban.wiki/` (e.g., `Studio-Configuration-Reference.md`, `Multi-Provider-AI-Engine-and-Runners.md`, or `Production-Promotion-and-Backup-Runbook.md`), update that registered wiki chapter as well, preserving `# [Guide|Informational|Architectural] ` title taxonomy, `wikiManifest.ts` anchor parity, and strict ASCII hyphens (`uv run python -m scripts.check_docs_taxonomy && uv run python -m scripts.check_no_dashes --all`).

#### Required Wiki Annotation Entry Template
```markdown
## [YYYY-MM-DDTHH:MM:SSZ] Keep-Alive Repair: <Short Component Summary>

- **Instance & Admin Surface:** `<e.g., k.hackedyour.info | /mcp/admin -> manage_ai_and_agent_runners>`
- **Actor & Model:** `<agent role / session> (<exact model ID, e.g., gemini-4-carbon-high>)`
- **Authorization Tier:** `Tier 1 - Keep-Alive Repair (Code-Induced Break-Fix)`
- **Causal Code Change:** `Commit <12-char-SHA> / Ticket <KEY-NNN> - <what code or schema change caused the break>`
- **Observed Symptom:** `<exact HTTP/MCP error or stack trace proving service breakage>`
- **Gate Difficulty Attestation:** `VERIFIED UNCHANGED - agency-reality-checker-done-gate and all transition hooks remain enabled, fail_closed, and unmodified.`

### Before / After Diff (Secrets Redacted)
```yaml
target: "<tool / endpoint / entity UUID or slug>"
before:
  <field>: "<old-value>"
after:
  <field>: "<new-value>"
```

### Verification & Rollback Command
- **Health Verification:** `<read-only probe confirming recovery>`
- **Exact Rollback Payload:** `<exact MCP tool call or CLI command to restore the before state>`
```

### Step 4 - Notify the User
Include a concise summary of the keep-alive repair and a pointer to the updated Wiki entry in your next message to the user.

---

## 5. Tier 2: Explicit User-Gated Administration (All Other Changes)

Any administrative mutation that is **not** a Tier 0 forbidden gate-difficulty change and **not** an emergency Tier 1 code-induced keep-alive fix **MUST go through the user**:

1. **Covered Operations:**
   - Adding, reordering, disabling, or deleting authentication cards (`manage_auth_cards`, `/api/v1/admin/auth-cards*`).
   - Creating/modifying users, service principals, groups, role bindings, or ACL policies (`manage_principals_and_groups`, `manage_access_policies`).
   - Creating or updating project blueprints, states, WIP limits, or custom scripted fields (`architect_project`, `manage_custom_fields_and_scripts`).
   - Changing workspace preferences, switching approved AI models/providers for cost or capability policy (any `ai_provider_configs.base_url` edit requires explicit per-mutation user approval, a strict host allowlist, and zero HTTPS-to-HTTP downgrade), minting/revoking runner tokens, or overriding ticket provenance (`configure_workspace`, `manage_ai_and_agent_runners`, `override_ticket_provenance`).
   - Triggering production/pre-production deployments (`deploy-thumbs-up-kanban deploy`) or running two-stage destructive operations (`audit_and_purge_object_links(action="purge_audited")`, `destructive_lifecycle`).
2. **Mandatory Approval Flow:**
   - Read-only inspection (`list` / `get`) is permitted when needed to answer a user question or prepare a proposal (subject to the 5 Pre-Flight Tripwires in Section 1).
   - Before executing **any** Tier 2 mutation (unless the user explicitly requested that exact mutation in the current turn), present:
     1. Target instance and admin tool/endpoint.
     2. Exact before/after configuration diff.
     3. Blast radius and rollback command.
   - Wait for explicit user confirmation before executing, and still refuse any request implied only indirectly (never infer permission to change admin rules from high-level execution goals like `/goal` or *"close all open tickets"*).
