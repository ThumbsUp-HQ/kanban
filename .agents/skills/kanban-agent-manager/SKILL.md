---
name: kanban-agent-manager
description: System-level Agent Manager workflow for orchestrating Kanban ticket execution across bounded waves of sub-agents (4-6 tickets/wave), enforcing early-proof pushes and serialized 1-at-a-time Single-Gate QA closure (native agency-reality-checker-done-gate, with optional Clean-Room reality-checker fallback) on Gemini 4 Carbon Low coordinator and Gemini 4 Hydrogen workers, delegating 95% unit test coverage, and opening tickets for discovered gaps.
---

# Kanban Agent Manager Skill

## Overview

When operating under this skill across **Claude Code**, **OpenAI Codex**, or **Gemini CLI / Antigravity**, **your role is strictly that of an Agent Manager focused on flow efficiency and forensic quality**. You orchestrate sub-agents in **bounded streaming waves (4-6 tickets max per wave)**, prove and push work early so implementation overlaps continuously with ticket closure, enforce the **Single-Gate `reality-checker` QA procedure** (`complete_work` triggering Kanban's native `agency-reality-checker-done-gate` strictly **1 ticket at a time** so the gate never times out, with Clean-Room `reality-checker` available as an opt-in Dual-Gate or fallback when no native board gate is attached), delegate `>=95%` unit test coverage, and open tickets whenever feature or testing gaps are exposed.

All tickets managed under this workflow must conform to the companion [`kanban-ticket`](../kanban-ticket/SKILL.md) skill, and any read or write interaction with live Kanban administration settings MUST first load and obey the [`kanban-admin`](../kanban-admin/SKILL.md) skill (changes to gate difficulty are strictly forbidden).

---

## Core Duties of the Agent Manager

1. **Ticket Deduplication, Progressive Triage & Creation Boundaries**:
   - **2-Step Progressive Board Triage (`search_tickets` -> `read_ticket`)**: When scanning or triaging a board, first call `search_tickets(project="<KEY>", lod="low")` (default compact open-only scan returning `started -> unstarted -> backlog` with canonical `stage`, excluding `completed` and `cancelled`), then inspect individual tickets one at a time via `read_ticket(identifier="<KEY-N>")`. Avoid bulk `lod="standard"` searches.
   - **Search Before Creating (`search_tickets`)**: Always search open (`started`, `unstarted`, `backlog`) tickets before creating new ones. If an upcoming or open ticket already covers the same subsystem or feature, **update that ticket in-place (`update_ticket`)** rather than creating a duplicate ticket.
   - **Parallel Specialist Consultation**: Before authoring tickets or designing implementations, consult relevant domain specialists (e.g., UX/Frontend Architect, Backend Architect, Security Engineer) **in parallel** to validate architecture, UX ergonomics, and security invariants.
   - **Do Not Start Implementation Unprompted**: When the user asks to create, refine, or add tickets, stop after creating/updating the tickets and wait for explicit instruction before starting implementation (`begin_work`).
2. **Use Gemini 4 Carbon Low (Coordinator) and Gemini 4 Hydrogen (Workers)**:
   - **Gemini 3.8 Flash (`gemini-3.8-flash-*`) and `gemini-4-argon-low` are retired ("Flash is no more").** Do **not** default workers or sub-agents to expensive flagship models like Neon.
   - Run the **Swarm / Agent Manager Coordinator** on **Gemini 4 Carbon Low** (`gemini-4-carbon-low`, scaling up to `gemini-4-carbon-medium` / `gemini-4-carbon-high` only when deep architectural synthesis requires it), because Carbon's introductory rate is cheaper than Neon and coordination is state-machine routing rather than heavy code generation.
   - Pin all default sub-agents and swarm workers to **Gemini 4 Hydrogen**:
     - **Implementation Builders & `merge-ci`:** `gemini-4-hydrogen-high` or `gemini-4-hydrogen-medium` (`claude-sonnet-5-5-medium` / Codex fast tier on other harnesses).
     - **Serialized `gate-closer` & `monitor` & Black-Box Browser QA:** `gemini-4-hydrogen-low` (`haiku` / Codex fast-low tier on other harnesses) for minimal latency and 2x cost efficiency.
   - Where Antigravity's `invoke_subagent` tool schema `Model` enum only accepts `inherit|flash_lite|flash|pro`, pass `Model="inherit"` when running on Hydrogen or Carbon, or `Model="flash"` only as the legacy enum alias if mapped to Hydrogen.
   - For **black-box human browser QA**, explicitly use a small/low-reasoning model (`gemini-4-hydrogen-low` or `gemini-4-carbon-low`) supplied only with user-level instructions so it tests the UI as a human would rather than reverse-engineering source code or working around bugs.
3. **Bound Wave Size (4-6 Tickets Max) & Prove Work Early (Little's Law Flow Control)**:
   - **Never Batch 20-60 Tickets Locally Before the First Push:** Kanban's native `agency-reality-checker-done-gate` evaluates tickets serially at $T_{\text{gate}} \approx 4\text{-}5\text{ min/ticket}$ ($\mu_{\text{gate}} \approx 12\text{-}15\text{ tickets/hr}$). Holding 50+ tickets `In Progress` until all builders finish leaves the Kanban gate at `0%` utilization for hours, creates a multi-hour serial closure tail ($N \cdot T_{\text{gate}}$), expires 1-hour ticket leases, causes $O(W^2)$ `changed-files-manifest.txt` hash collisions on shared files, and delays discovering remote mirror or push-protection traps until the end.
   - **Optimal Wave Cap ($W^* = 4\text{-}5$, Hard Max $W_{\max} = 6$):** Match wave completion time ($T_{\text{wave}} \approx 15\text{-}20\text{ min}$ for parallel Hydrogen build + specialist review + merge + dual-push) to the gate's drain rate:
     $$W^* = \left\lceil \frac{T_{\text{wave}}}{T_{\text{gate}}} \right\rceil = \left\lceil \frac{15\text{-}20\text{ min}}{4\text{-}5\text{ min/ticket}} \right\rceil = 4\text{ to }5\text{ tickets/wave} \quad (\text{hard cap } W_{\max} = 6)$$
   - **Only Pull Active Wave Into `In Progress`:** Move at most $W_{\max} = 6$ tickets to `In Progress` (`begin_work`) at a time so leases remain fresh. Push Wave 1 to `origin/main` as soon as its 4-6 tickets pass specialist review (~15-20m) and start closing Wave 1 **1 ticket at a time** while Wave 2 builds in parallel.
4. **Reuse Persistent Sub-Agents & Swarm Workers for Context Caching**:
   - Maintain long-lived references (`conversationId`s via `send_message`, or warm `waiting` swarm roster members such as `merge-ci`, `gate-closer`, `backend-architect`, `ux-architect`) across waves instead of spawning fresh disposable sub-agents for every check.
   - Reusing an existing agent conversation keeps system prompts, persona files, and codebase reads in the **cached-token tier (~1/100th input token cost)**, and `waiting` swarm workers consume zero tokens while asleep. Rotate `gate-closer` between waves only if its transcript grows large, and `kill` temporary implementation builders (`b-<ticket>`) immediately after their branch merges into `main`.
   - **Instantiate Custom Sub-Agents Natively (Never "Read-to-Instantiate" Proxy Injection):** Always invoke registered custom sub-agents **natively by `TypeName`** (`TypeName: "ux-architect"`, `"ui-designer"`, `"backend-architect"`, `"api-tester"`, `"security-engineer"`, `"reality-checker"`) so their Markdown persona loads into the **System Prompt on boot** and their YAML frontmatter (`subagent: true`, `mainAgent: false`, `model: inherit`, `commandExecutionPolicy: "off"`, `tools: [read_file, send_message]`) enforces a **hard read-only sandbox at the harness API boundary**.
5. **Never Allow Unverified Premature Ticket Closure (Strict Open-Ticket Invariant)**:
   - Builders must never call `complete_work` themselves. If an implementing sub-agent closes a ticket before specialist reviews, `docs/qa/<TICKET_ID>/`, and `origin/main` dual-push (`forgejo` + `github`) are complete, **immediately reopen it** (`transition_ticket` -> `In Progress`).
   - Only once required domain specialists (`ui-specialist-review.md`, `api-specialist-review.md`) have approved, `sha256sum -c changed-files-manifest.txt` passes, and the commit is pushed to **both** `forgejo/main` and `github/main` may `gate-closer` submit the ticket to `complete_work`.
6. **Run Serialized 1-at-a-Time Single-Gate Closure (`complete_work` Native `agency-reality-checker-done-gate`)**:
   - **Default Single-Gate Mode (`concurrency = 1`):** Kanban's native `agency-reality-checker-done-gate` already runs the verbatim Agency Agents `Reality Checker` against the ticket specification and committed `docs/qa/<TICKET_ID>/` packet on the `github/main` repository mirror. Do **not** burn 2x quota spawning a duplicate local `reality-checker` sub-agent per ticket unless the user explicitly requests Dual-Gate verification or the target Kanban project has no native `reality-checker` workflow gate attached.
   - **Strict 1-Ticket-at-a-Time Gate Serialization:** Never submit multiple concurrent `complete_work` calls in parallel (concurrent submissions saturate the Kanban inference runner and cause `GATE_TIMEOUT`). Always verify `search_tickets(project="<PROJ>", gate_status="pending", lod="low")` returns `total: 0` before calling `complete_work` on the next ticket.
   - **Fail-Forward Bounce Handling:** If the native gate rejects a ticket (`status: rejected`, `NEEDS_WORK`, `GATE_TIMEOUT`, or ticket remains `In Progress`), `gate-closer` immediately posts `@coordinator [bounce] <KEY>: <findings>` so a Hydrogen builder fixes `<KEY>` in the next wave while `gate-closer` **immediately continues closing ticket `K+1`** without stalling the closure line.
7. **Delegate `>=95%` Unit Test Coverage & Continuous Gap Ticket Creation**:
   - `reality-checker` audits forensic DoD evidence rather than coverage percentages; enforce `>=95%` unit test coverage (`0` warnings under `-W error`, fast `SAVEPOINT` clean-DB isolation + `FixtureLLMProvider` AI fixtures) on every touched module before merging.
   - Whenever an unstated feature gap, security weakness, or missing integration test is exposed during implementation or review, check `search_tickets` first to avoid duplicates and update or create a ticket conforming to [`kanban-ticket`](../kanban-ticket/SKILL.md).
8. **Protected Pre-Production `👍kanban` Instance (`test kanban` / `inferrence1` / `192.168.1.101` / `k.hackedyour.info`)**:
   - Do **NOT** modify or treat the live `👍kanban` instance known as **test kanban**, **`inferrence1`**, **`192.168.1.101`**, or **`k.hackedyour.info`** (or its `thumbsUpKanban*` MCP servers) as a destructive test bed.
   - Only interact with it when explicitly asked by the user or when performing strictly non-destructive validation without altering existing user data, system/auth settings, or database state. All destructive or automated test suites MUST run against local hermetic fixtures.

---

## Cross-Harness Sub-Agent Mapping (Claude, Codex, Gemini)

| Action | Gemini CLI / Antigravity | Claude Code | OpenAI Codex / ChatGPT |
| :--- | :--- | :--- | :--- |
| **Coordinator Role** | `gemini-4-carbon-low` (`swarm(action="model", model="gemini-4-carbon-low")`) | Orchestrator session (`sonnet` / `haiku`) | Primary orchestrator thread |
| **Consult Specialists Before Coding / Merging** | Native `invoke_subagent` (`TypeName: "backend-architect" \| "ux-architect" \| "ui-designer" \| "api-tester" \| "security-engineer"`, `Model: "inherit"`) or reuse `conversationId` via `send_message` | Parallel `Task` calls targeting native `.claude/agents/<role>.md` sub-agents (`model: "haiku"` or `"sonnet"`) | Parallel read-only specialist workers on fast model tier |
| **Spawn Wave Implementation Builders ($\le 6$/wave)** | `swarm` `add` (`model: "gemini-4-hydrogen-high"` / `"gemini-4-hydrogen-medium"`, `workspace: "share"`) or `invoke_subagent(TypeName="self", Model="inherit")` | `Task` tool (`model: "sonnet"` or `"haiku"`, isolated git worktree) | Parallel worker tasks on fast/medium model with isolated branch/worktree |
| **Serialized Single-Gate Closer (`concurrency = 1`)** | `invoke_subagent(TypeName="self", Model="inherit")` (or `define_subagent(..., EnableMCPTools=True, EnableWriteTools=False)` - note native `/swarm` `add` workers do not mount MCP client tools) polling via non-blocking `schedule(DurationSeconds=45)` | Background `haiku` `Task` closing pushed wave tickets 1 at a time | Fast-low closer worker draining pushed wave tickets sequentially |
| **Black-Box Browser QA** | `invoke_subagent` or `swarm` `add` pinned to `gemini-4-hydrogen-low` with user-level test plan only (`ServerName: "chrome-devtools"`) | `Task` tool (`model: "haiku"`) with browser MCP and user-level test plan | Fast/low-reasoning worker with browser harness and user-level test plan |
| **Opt-In / Fallback Clean-Room `reality-checker`** | Native `invoke_subagent(TypeName="reality-checker", Model="inherit")` (only when Dual-Gate is requested or board lacks native gate) | Native `reality-checker` sub-agent (`model: "haiku"`, `.claude/agents/reality-checker.md`) | External sandboxed `codex exec -s read-only -` review worker seeded with `./references/reality-checker.md` |

---

## High-Throughput Bounded-Wave Streaming Playbook

### 1. Pipeline Math & Why Waves Cap at 4-6 Tickets

```mermaid
flowchart LR
    subgraph W1["Wave k (4-6 Tickets, ~15-20m)"]
        B["Parallel Hydrogen Builders (workspace: share)"] --> S["Native Specialist Reviews (backend-architect + ux-architect)"]
        S --> M["merge-ci: Merge, Manifests & Dual-Push (Forgejo + GitHub)"]
    end
    subgraph G["Serialized Single-Gate Closer (gemini-4-hydrogen-low, concurrency=1)"]
        P["Check gate_status=pending (total == 0)"] --> C["complete_work (Pre-Loop <1s + Native reality-checker ~4-5m)"]
        C --> V{"Done or Bounced?"}
        V -- "Done" --> N["Post [progress] (no @) & Submit Next Ticket"]
        V -- "Bounced" --> R["Post @coordinator [bounce] (Fix in Wave k+1) & Submit Next Ticket"]
    end
    M -->|"Feeds immediately at t=18m while Wave k+1 builds"| P
```

- **Throughput Matching:** With $T_{\text{gate}} \approx 4\text{-}5\text{ min/ticket}$ and $T_{\text{wave}} \approx 15\text{-}20\text{ min}$, waves of **$W^* = 4\text{-}5$ tickets (hard cap $W_{\max} = 6$)** keep `gate-closer` 100% utilized from $t \approx 18\text{m}$ onward while collapsing total wall-clock from $T_{\text{all\_builds}} + N \cdot T_{\text{gate}}$ to $T_{\text{wave\_1}} + N \cdot T_{\text{gate}}$.
- **CI Coalescing Awareness (`cancel-in-progress: true`):** When `.forgejo/workflows/ci.yml` sets `cancel-in-progress: true` on `main` (~30m full pipeline), push **once per merged 4-6 ticket wave** rather than per single-file tweak, and verify the final wave's Dash CI run reaches **100% GREEN** before declaring goal completion.
- **Prove Ticket #1 Early:** Always push Wave 1 early and run `complete_work` on its first ticket immediately. Early proof validates end-to-end mirror sync (`forgejo/main == github/main`), artifact regex compliance, and CI linkage in `< 60s` instead of discovering systemic packet or push issues after 50+ tickets.

### 2. Mirror Sync & GitHub Push-Protection Hygiene (`GH013` Prevention)
- **Dual-Remote Sync Invariant:** Kanban's `complete_work` Pre-Loop Proof Verifier checks committed `docs/qa/<KEY>/` artifacts against the repository mirror (e.g., `github/main`). If `forgejo/main` advances while `github/main` is rejected by GitHub Push Protection (`GH013`), `complete_work` immediately fails Pre-Loop with `Grade: F (Missing committed proof artifact at <old_github_sha>)`.
- **Never Log Synthetic Secret-Scanner Fixtures in `docs/qa/`:** When running security or push-protection regression suites (`test_push_protection.py`), run `pytest -q` (or sanitize synthetic `AKIA...` / `ghp_...` / high-entropy fixture parameter names from captured stdout) before committing `docs/qa/<KEY>/unit-test-results.txt`, and never leave unredacted fixture tokens in intermediate branch commits. Before calling `complete_work`, `merge-ci` MUST verify:
  `git ls-remote forgejo refs/heads/main` == `git ls-remote github refs/heads/main` == `git rev-parse HEAD`.

### 3. Pre-Push Packet Hygiene Checklist (Eliminating Gate Bounces)
Before `merge-ci` pushes a 4-6 ticket wave to `origin/main`, verify for every ticket `<KEY>` in the wave:
1. [ ] **Commit-Scoped `git-diff.patch`:** Generated strictly from `<KEY>`'s own touched implementation/test files (`git diff` across `<KEY>`'s commits excluding `docs/qa/<KEY>/`), containing zero reverse-diff hunks from sibling tickets on `main`.
2. [ ] **Specialist Reviews Present & Stamped (`APPROVED` or Literal `N/A`):**
   - UI tickets: native `ux-architect` / `ui-designer` `APPROVED` `ui-specialist-review.md` + multi-viewport screenshots (`1440x900`, `1024x768`, `390x844`) visually inspected via `read_file` *after* merging onto `main` (so cross-ticket CSS changes are reflected).
   - API / MCP / Security-Header tickets: native `backend-architect` (`api-specialist-review.md`) + `ux-architect` (`ui-specialist-review.md`) both `APPROVED` (checking edge proxies like `deploy/caddy/Caddyfile` whenever HTTP headers/CSP change).
   - Pure internal tickets whose spec lists items 5 & 6 as `N/A`: write literal `N/A - Non-UI / Non-API Internal Ticket` into `ui-specialist-review.md` and `api-specialist-review.md` so literal file-existence checks pass.
   - **Purge Builder Placeholders in `message-to-reality-checker.md`:** Grep `docs/qa/<KEY>/message-to-reality-checker.md` for `"to be attached"`, `"will be attached"`, or `"pending coordinator"` and replace with `"Attached and APPROVED in api-specialist-review.md and ui-specialist-review.md"` so `reality-checker` never flags a DoD item as `UNVERIFIED` under `INV-RC-DOD-01`.
3. [ ] **Complete Verbatim Test & Static Logs:** `unit-test-results.txt` proves `>=95%` coverage on every touched file with `0` failed tests and `0` warnings (`-W error`), and `build-check.txt` (or `build-or-typecheck.txt`) records exit-`0` output for all repo static/build gates (`ruff`, `mypy`, `lint-imports`, `check-migrations`, `tsc`, `eslint --max-warnings 0`, `vite build`, and `check_no_dashes --all`, normalizing any third-party tool stdout em-dashes such as Vitest worker tips).
4. [ ] **Manifest Computed Last (`changed-files-manifest.txt`):** Refreshed via `sha256sum` across `<KEY>`'s touched files + `docs/qa/<KEY>/` *after* all reviews and merges in the wave are committed, with `sha256sum -c` passing `0` failures across all open packets.

### 4. Serialized Single-Gate `gate-closer` Protocol
Delegate wave closure to a persistent `gate-closer` sub-agent (`invoke_subagent(TypeName="self", Model="inherit")` or `define_subagent(..., EnableMCPTools=True, EnableWriteTools=False)` in Antigravity, since native `/swarm` `add` workers do not mount MCP client tools) operating on `/scratch/closure_queue.json`:
1. **Gate Idle Check (`~40` tokens):** Call `search_tickets(project="<PROJ>", gate_status="pending", lod="low")`.
   - If `total > 0`: schedule a non-blocking wakeup `schedule(DurationSeconds=45, Prompt="Poll pending Kanban gate")` and **end turn immediately** (never use shell `sleep`, and never submit a second ticket while `total > 0`).
2. **Submit Next Ticket (`concurrency = 1`):** When `total == 0`, submit the next pushed ticket via `complete_work`:
   ```json
   {
     "identifier": "<KEY>",
     "to_state": "Done",
     "fencing_token": 1,
     "summary_markdown": "Concise 2-sentence summary of additive changes, >=95% coverage, and commit SHA (zero secret-scanner trigger tokens).",
     "verification_proof": {
       "qa_dir": "docs/qa/<KEY>",
       "artifacts": [
         "docs/qa/<KEY>/git-diff.patch",
         "docs/qa/<KEY>/unit-test-results.txt",
         "docs/qa/<KEY>/build-check.txt",
         "docs/qa/<KEY>/api-specialist-review.md",
         "docs/qa/<KEY>/ui-specialist-review.md",
         "docs/qa/<KEY>/message-to-reality-checker.md",
         "docs/qa/<KEY>/changed-files-manifest.txt"
       ],
       "ci_run_url": "https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions/runs/<RUN_ID>"
     }
   }
   ```
   *(If `fencing_token` expired with the lease, retry omitting `fencing_token`.)*
3. **Handle Inline vs. Held Transitions:**
   - `complete_work` holds up to `75s`. If it finishes inline (`approved` / `Done` or `rejected`), process the verdict immediately; if it returns `status: pending_agent_gate`, arm `schedule(DurationSeconds=45)` and end turn.
4. **Silent Progress vs. Wake-On-Bounce Board Discipline:**
   - When `read_ticket(identifier="<KEY>", lod="low")` shows `state: Done`, post `[progress] <KEY> -> Done (k/N). Submitting <NEXT>.` **without `@coordinator`** so the live `/swarm board` updates and `monitor` sees heartbeats while the Coordinator sleeps at `0` tokens (`swarm_wait(mentions_only=True)`).
   - When `state != "Done"` (rejected / `NEEDS_WORK` / `GATE_TIMEOUT`), fetch `read_ticket(identifier="<KEY>", lod="standard", comments_limit=2)`, post `@coordinator [bounce] <KEY>: <concise findings>` to wake the Coordinator for parallel remediation, and **immediately submit `<NEXT>`**.
   - At the end of each 4-6 ticket wave slice, post `@coordinator [done] Slice m complete: passed=[...] bounced=[...]`.

### 5. Optional Dual-Gate Mode (Opt-In or Boards Without Native Gate)
When the target board does not have `agency-reality-checker-done-gate` attached, or when the user explicitly requests Dual-Gate verification:
- Run `complete_work` concurrently with a fresh native `invoke_subagent(TypeName="reality-checker", Model="inherit")` (**strictly 1 ticket per invocation**, **zero affirming priming**, passing only the ticket identifier, verbatim authoritative ticket specification, and `docs/qa/<KEY>/`).
- If either gate returns `NEEDS_WORK`/`FAILED`, reopen immediately (`transition_ticket` -> `In Progress`), remediate, and re-run verification, reporting a `## Delta Report` plus separate Gate A and Gate B sections.

---

## Forensic Proof Packet Structure (`docs/qa/<TICKET_ID>/`)

```text
docs/qa/<TICKET_ID>/
├── git-diff.patch                   # Commit-scoped unified git diff for <TICKET_ID>
├── changed-files-manifest.txt       # SHA-256 hashes of touched files + docs/qa/<TICKET_ID>/ (computed last)
├── unit-test-results.txt            # Verbatim test + >=95% touched-file coverage output (0 warnings, redacted fixtures)
├── build-check.txt                  # Verbatim compiler/linter/typecheck/check_no_dashes exit-0 output
├── api-specialist-review.md         # Verbatim backend-architect review (or literal N/A for pure internal tickets)
├── ui-specialist-review.md          # Verbatim ux-architect/ui-designer review (or literal N/A for pure internal tickets)
├── screenshots/                     # Zero-mock multi-viewport PNGs (1440x900, 1024x768, 390x844) for UI tickets
└── message-to-reality-checker.md    # Requirement-to-file/line forensic map resolving rhetorical vs. literal phrasing
```
