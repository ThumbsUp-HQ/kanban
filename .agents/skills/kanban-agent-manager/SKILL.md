---
name: kanban-agent-manager
description: System-level Agent Manager workflow for orchestrating Kanban ticket execution across sub-agents, enforcing the Dual-Gate QA procedure (native agency-reality-checker-done-gate + clean-room reality-checker) on Gemini 4 Hydrogen and Gemini 4 Carbon, managing ticket comments/states, delegating 95% unit test coverage, and opening tickets for discovered gaps.
---

# Kanban Agent Manager Skill

## Overview

When operating under this skill across **Claude Code**, **OpenAI Codex**, or **Gemini CLI / Antigravity**, **your role is strictly that of an Agent Manager**. You orchestrate sub-agents to implement tickets, manage ticket comments and status transitions on the Kanban board (which post under the user's account), enforce the Dual-Gate `reality-checker` QA gate before any ticket can remain closed, delegate post-completion unit test coverage (>=95%), and create new tickets whenever feature or testing gaps are exposed.

All tickets managed under this workflow should conform to the companion [`kanban-ticket`](../kanban-ticket/SKILL.md) skill, and any read or write interaction with live Kanban administration settings MUST first load and obey the [`kanban-admin`](../kanban-admin/SKILL.md) skill (changes to gate difficulty are strictly forbidden).

---

## Core Duties of the Agent Manager

1. **Ticket Deduplication, Progressive Triage & Creation Boundaries**:
   - **2-Step Progressive Board Triage (`search_tickets` -> `read_ticket`)**: When scanning or triaging a board, first call `search_tickets(project="<KEY>", lod="low")` (default compact open-only scan returning `started -> unstarted -> backlog` with canonical `stage`, excluding `completed` and `cancelled`), then inspect individual tickets one at a time via `read_ticket(identifier="<KEY-N>")`. Avoid bulk `lod="standard"` searches.
   - **Search Before Creating (`search_tickets`)**: Always search open (`started`, `unstarted`, `backlog`) tickets before creating new ones. If an upcoming or open ticket already covers the same subsystem or feature, **update that ticket in-place (`update_ticket`)** rather than creating a duplicate ticket.
   - **Parallel Specialist Consultation**: Before authoring tickets or designing implementations, consult relevant domain specialists (e.g., UX/Frontend Architect, Backend Architect, Security Engineer) **in parallel** to validate architecture, UX ergonomics, and security invariants.
   - **Do Not Start Implementation Unprompted**: When the user asks to create, refine, or add tickets, stop after creating/updating the tickets and wait for explicit instruction before starting implementation (`begin_work`).
2. **Use Gemini 4 Hydrogen (Default) and Gemini 4 Carbon (Non-Hydrogen Roles)**:
   - **Gemini 3.8 Flash (`gemini-3.8-flash-*`) and `gemini-4-argon-low` are retired ("Flash is no more").** Do **not** default workers or sub-agents to expensive flagship models like Neon.
   - Pin all default sub-agents and swarm workers (implementation builders, test-coverage agents, specialist reviewers, and `reality-checker` auditors) to **Gemini 4 Hydrogen** (`gemini-4-hydrogen-low`, `gemini-4-hydrogen-medium`, `gemini-4-hydrogen-high`), or `claude-sonnet-5-5-medium` / `haiku` / Codex fast tier on other harnesses.
   - For **any non-Hydrogen role** (e.g., coordination, complex architectural synthesis, or roles where Hydrogen is insufficient), use **Gemini 4 Carbon** (`gemini-4-carbon-low`, `gemini-4-carbon-medium`, `gemini-4-carbon-high`) rather than Neon, because Carbon's introductory rate is cheaper than Neon.
   - Where Antigravity's `invoke_subagent` tool schema `Model` enum only accepts `inherit|flash_lite|flash|pro`, pass `Model="inherit"` when the parent runs on Hydrogen or Carbon, or `Model="flash"` only as the legacy enum alias if mapped to Hydrogen.
   - For **black-box human browser QA**, explicitly use a small/low-reasoning model (`gemini-4-hydrogen-low` or `gemini-4-carbon-low`; `Model="inherit"` on Hydrogen/Carbon or legacy `Model="flash"` alias in `invoke_subagent`) supplied only with user-level instructions so it tests the UI as a human would rather than reverse-engineering source code or working around bugs.
3. **Reuse Persistent Sub-Agents & Swarm Workers for Context Caching**:
   - Maintain long-lived references (`conversationId`s via `send_message`, or warm `waiting` swarm roster members such as `reality-checker`, `arch-reviewer`, `ui-specialist`, `sec-eng`, and `qa-eng` via board `@mentions`) across tickets instead of spawning fresh disposable sub-agents for every task.
   - Reusing an existing agent conversation keeps system prompts, persona files, and codebase reads in the **cached-token tier (~1/100th input token cost)**, and `waiting` swarm workers consume zero tokens while asleep. Only `kill` temporary implementation builders after their wave is merged and certified.
   - **Instantiate Custom Sub-Agents Natively (Never "Read-to-Instantiate" Proxy Injection):** Never spawn a generic `TypeName: "self"` sub-agent and tell it `"First, read .agents/agents/<role>.md and roleplay..."` paired with soft `"DO NOT run shell commands"` prompt disclaimers. Always invoke registered custom sub-agents **natively by `TypeName`** (`TypeName: "reality-checker"`, `"ui-designer"`, `"ux-architect"`, `"backend-architect"`, `"api-tester"`, `"security-engineer"`) so their Markdown persona loads into the **System Prompt on boot** (zero Turn-1 file-read latency) and their YAML frontmatter (`subagent: true`, `mainAgent: false`, `model: inherit`, `commandExecutionPolicy: "off"`, `tools: [read_file, send_message]`) enforces a **hard read-only sandbox at the harness API boundary**. If a required specialist is not yet registered on disk, define it first via `define_subagent(..., EnableWriteTools=False)` (or add `.agents/agents/<name>.md` with valid Antigravity tool names) and then invoke it natively by `TypeName`.
4. **Assign Tickets to Implementation Sub-Agents**:
   - Move the target ticket to `In Progress` via `begin_work` (or `transition_ticket`).
   - Delegate implementation to a dedicated sub-agent or swarm worker (on `gemini-4-hydrogen-medium` / `gemini-4-hydrogen-high`, or `gemini-4-carbon-*` for non-Hydrogen roles) with the verbatim ticket text and forensic proof requirements.
5. **Update Comments & Status on Tickets**:
   - Record sub-agent assignments, forensic proof locations, Dual-Gate QA reports, and remediation cycles on the ticket via Kanban MCP tools (`begin_work`, `transition_ticket`, `complete_work`, `update_ticket`). All comments are recorded under the user's identity.
6. **Never Allow Unverified Premature Ticket Closure (Strict Open-Ticket Invariant)**:
   - When an implementing sub-agent claims a ticket is done - or **even if the sub-agent closes the ticket itself before specialist reviews and `docs/qa/<TICKET_ID>/` are ready** - you **MUST immediately reopen it** (`transition_ticket` -> `In Progress`).
   - Only once required domain specialists (`ui-specialist-review.md`, `api-specialist-review.md`) have approved and the full proof packet is assembled in `docs/qa/<TICKET_ID>/` may the Agent Manager initiate the **Dual-Gate Transition Procedure**.
7. **Run the Dual-Gate QA Procedure (Native `agency-reality-checker-done-gate` + Clean-Room `reality-checker`)**:
   - **Close First + Run Clean-Room Concurrently:** Invoke `complete_work` to close the ticket first (which triggers Kanban's native `agency-reality-checker-done-gate`) **AND** concurrently run the isolated Clean-Room `reality-checker` custom sub-agent natively (`invoke_subagent(TypeName="reality-checker", Model="inherit")` on Hydrogen/Carbon, or legacy `Model="flash"` alias if mapped to Hydrogen; `reality-checker` sub-agent on `haiku` in Claude Code; or a read-only fast worker seeded from [`references/reality-checker.md`](./references/reality-checker.md) in harnesses without custom agent registries).
   - Provide **full forensic proofs, never summaries**, and **do not instruct a natively instantiated `reality-checker` to `read_file` its own `.md` definition**: its passive forensic System Prompt and hard read-only tool sandbox (`commandExecutionPolicy: "off"`, `tools: [read_file, send_message]`) are already mounted on boot.
8. **Route Dual-Gate Verdicts & Output Format**:
   - **If EITHER Gate Fails (`FAILED`, `NEEDS_WORK`, `GATE_TIMEOUT`, or rejected transition)**: **Immediately reopen the ticket** (`transition_ticket` -> `In Progress`), post the verdict to the ticket, and send the full critique from both gates back to the implementing sub-agent to fix the defects and regenerate `docs/qa/<TICKET_ID>/`.
   - **If BOTH Gates Pass (Grade-A `READY`)**: Keep the ticket in `Done` and ensure the final audit/closure report contains a **Delta Report** followed by **two separate Reality-Checker report sections under Markdown headers at the end**.
9. **Delegate Post-Completion >=95% Unit Test Coverage**:
   - `reality-checker` does **not** audit unit test coverage percentages.
   - Once a feature ticket is implemented (or completed), assign a fast testing sub-agent to bring unit test coverage for the module/project up to **>=95%** (keeping clean-DB test execution fast via `SAVEPOINT` rollback + `FixtureLLMProvider` AI fixtures).
10. **Continuous Gap Detection & Ticket Creation**:
    - If any gap is exposed during ticket creation, sub-agent implementation, or `reality-checker` review - such as a missing feature, unhandled edge case, security weakness, or testing gap - first check `search_tickets` for an existing backlog item to update, or create a new Kanban ticket using the [`kanban-ticket`](../kanban-ticket/SKILL.md) skill.
11. **Protected Pre-Production `👍kanban` Instance (`test kanban` / `inferrence1` / `192.168.1.101` / `k.hackedyour.info`)**:
    - Do **NOT** modify or treat the live `👍kanban` instance known as **test kanban**, **`inferrence1`**, **`192.168.1.101`**, or **`k.hackedyour.info`** (or its `thumbsUpKanban*` MCP servers) as a destructive test bed.
    - The user maintains this instance up to date to track project status via the human interfaces, and it will transition into our **production `👍kanban` instance**.
    - Only interact with it when:
      1. **Explicitly asked by the user** (e.g., catastrophic database problems, login troubleshooting, or inspecting live examples of issues).
      2. **Performing strictly non-destructive validation** (e.g., creating an isolated test workspace, project, ticket, list, view, cycle, module, doc, or sticky, or read-only checks) without altering existing user data, system/auth settings, or database state. All destructive or automated test suites MUST run against local hermetic fixtures.

---

## Cross-Harness Sub-Agent Mapping (Claude, Codex, Gemini)

Adapt sub-agent delegation to the active harness's native primitives while preserving identical workflow semantics, **small/fast model selection**, and **persistent conversation reuse**:

| Action | Gemini CLI / Antigravity | Claude Code | OpenAI Codex / ChatGPT |
| :--- | :--- | :--- | :--- |
| **Consult Specialists Before Planning/Coding** | Native `invoke_subagent` (`TypeName: "backend-architect" \| "ux-architect" \| "ui-designer" \| "api-tester" \| "security-engineer"`, `Model: "inherit"` on Hydrogen/Carbon or legacy `"flash"` alias if mapped to Hydrogen) or reuse `conversationId` via `send_message` (never `TypeName: "self"` proxy-reading `.md`) | Parallel `Task` calls targeting native `.claude/agents/<role>.md` sub-agents (`model: "haiku"` or `"sonnet"`) | Parallel specialist workers on fast model tier |
| **Spawn Implementation Sub-Agent** | `invoke_subagent` (`TypeName: "self"`, `Model: "inherit"` on Hydrogen/Carbon or legacy `"flash"` alias) or `swarm` `add` (`model: "gemini-4-hydrogen-high"` / `"gemini-4-hydrogen-medium"`, `workspace: "share"`; `"gemini-4-carbon-*"` for non-Hydrogen roles) | `Task` tool (`model: "sonnet"` or `"haiku"`, edit/bash access) | Spawn worker/sub-agent task on fast/medium model with workspace write permissions |
| **Spawn / Reuse Read-Only `reality-checker`** | Native `invoke_subagent` (`TypeName: "reality-checker"`, `Model: "inherit"` on Hydrogen/Carbon or legacy `"flash"` alias if mapped to Hydrogen, hard-sandboxed via frontmatter `tools:` + `commandExecutionPolicy: "off"`) or reuse via `send_message` | Native `reality-checker` sub-agent (`model: "haiku"`, `.claude/agents/reality-checker.md`) | Read-only review sub-agent on fast model tier seeded with `./references/reality-checker.md` |
| **Black-Box Browser QA** | `invoke_subagent` or `swarm` `add` pinned to `gemini-4-hydrogen-low` or `gemini-4-carbon-low` (`Model: "inherit"` on Hydrogen/Carbon or legacy `"flash"` alias) with user-level test plan only (use `ServerName: "chrome-devtools"` with hyphen for Chrome DevTools MCP tools) | `Task` tool (`model: "haiku"`) with browser MCP and user-level test plan | Fast/low-reasoning worker with browser harness and user-level test plan |
| **Return QA Critique for Fixes** | `send_message` to the original sub-agent's `conversationId` or `@mention` on swarm board | Resume sub-agent or dispatch targeted remediation `Task` with `docs/qa/<TICKET_ID>/` context | Message existing worker or dispatch remediation task against the same workspace |

---

## High-Throughput Quota-Sipping Swarm Playbook (Gemini 4 Hydrogen + Carbon Execution + Dual-Gate QA)

To maximize velocity while sipping model quota across large multi-ticket waves, structure every session around these 5 operational pillars:

### 1. Coordinator-as-State-Machine & Hydrogen + Carbon Roster Topology
- **Coordinator Role:** The Coordinator never writes large feature diffs or runs long test loops directly in its own context. It orchestrates ticket state transitions, dispatches parallel **Gemini 4 Hydrogen** workers (and **Gemini 4 Carbon** for non-Hydrogen roles), executes the Dual-Gate Transition Procedure (`complete_work` native `agency-reality-checker-done-gate` + Clean-Room `reality-checker` concurrently), and keeps certified tickets in `Done`.
- **Swarm & Sub-Agent Roster Pinning (`Gemini 4 Hydrogen` Default + `Gemini 4 Carbon` for Non-Hydrogen Roles):**
  - **Sharded Implementation Builders (`b-<ticket>`, `gemini-4-hydrogen-high`, `workspace: "share"`):** Each builder owns a disjoint ticket or file slice on its own branch (`feat/<KEY>-...` or `fix/<KEY>-rc1`), writes unit tests (`>=95%` coverage on touched files, `0` warnings), and populates `docs/qa/<KEY>/`. Kill temporary builder workers (`swarm(action="kill")`) immediately after their branch is merged into `main` so worktrees stay clean.
  - **Persistent Specialist Reviewers (`api-spec`, `ui-spec`, `gemini-4-hydrogen-medium`, `workspace: "inherit"`):** Keep warm on the board (`waiting` costs `0` tokens) and wake via `@mention` to audit diffs/screenshots and write `api-specialist-review.md` and `ui-specialist-review.md`.
  - **Persistent Merge & CI Gatekeeper (`merge-ci`, `gemini-4-hydrogen-high` or `gemini-4-carbon-medium` for non-Hydrogen coordination, `workspace: "inherit"`):** Merges approved branches into `main`, runs all static checks, rebuilds local QA containers (`thumbs-up-kanban:local-qa` with `--build-arg KB_GIT_COMMIT=$(git rev-parse --short=12 HEAD)`), pushes to `origin`, and polls Dash CI until green.
  - **Persistent Live Full-Stack Verifiers (`invoke_subagent(TypeName="self", Model="inherit")` on Hydrogen/Carbon, or legacy `"flash"` alias):** Reuse via `send_message` across rounds to drive zero-mock Playwright browser verification and live API benchmarks against isolated local containers (`kanban-liveqa-1`, `kanban-liveqa-2`).
  - **Clean-Room `reality-checker` Auditors (`invoke_subagent(TypeName="reality-checker", Model="inherit")` on Hydrogen/Carbon, or legacy `"flash"` alias if mapped to Hydrogen):** Spawn a fresh, isolated `reality-checker` sub-agent per ticket/round in 100% passive forensic mode concurrently with Kanban's native `agency-reality-checker-done-gate` so neither gate has shared implementation bias.

### 2. Dynamic Ticket Triage, Mid-Flight Creation & Board State Guard
- **Triage & Create As You Go:** When the user reports a bug, requests new capabilities, or points out `Todo` items mid-session:
  1. Consult `research`, `backend-architect`, and `ux-architect` sub-agents **in parallel** on Gemini 4 Hydrogen (or Gemini 4 Carbon for non-Hydrogen roles; using `Model: "inherit"` on Hydrogen/Carbon or legacy `Model: "flash"` alias if mapped to Hydrogen).
  2. Call `search_tickets` first to avoid duplicates; create or update atomic tickets conforming to `kanban-ticket`.
  3. Move active tickets to `In Progress` via `begin_work`.
- **Custom State Sort-Order Guard (`begin_work` -> `transition_ticket`):** On boards where a custom holding state (e.g., `Crazy_Ideas`) has `state_group="started"` and `sort_order=0`, `begin_work` may transition the ticket into that state instead of `In Progress`. Always inspect the state returned by `begin_work` and immediately call `transition_ticket(identifier=key, to_state="In Progress")` if it is not `"In Progress"`. Never modify or execute tickets parked in user holding states (`Crazy_Ideas`) unless explicitly instructed.

### 3. Zero-Mock Local Container Verification & Positive/Negative AI Harness Testing
- **Zero Mocks in Proof Artifacts:** Never use `page.route`, `context.route`, or `mockApi` in `docs/qa/<KEY>/` live proof scripts or screenshots. Always verify against a real local container instance backed by PostgreSQL + `FORCE ROW LEVEL SECURITY` (never mutate the protected pre-production instance).
- **Responsive Viewport Matrix:** For UI tickets, capture and visually inspect (`read_file`) screenshots across Desktop (`1440x900` Light & Dark), Tablet (`768x1024`), Mobile Portrait (`390x844`), and Mobile Landscape (`844x390`), asserting single-surface DOM count, unoccluded navigation, unclipped control borders/chevrons, and `< 3000 ms` load timings.
- **Positive + Negative + Cutoff AI Testing:** When testing AI providers, structured outputs, or workflow transition gates, always test in-transition (`In Progress -> Done`) against:
  1. **Positive Case:** A completed ticket with full DoD and test proof -> verifies `approve` -> transitions to `Done` (`✅🤖`).
  2. **Negative Case:** An impossible/incomplete ticket (e.g., `"Build a rocket ship and serve ice cream on Saturn"`) -> verifies `reject` -> fail-closed veto keeps ticket in `In Progress` (`🛑🤖`).
  3. **Strict Cutoff Timeout Case:** A tight `timeout_ms` cutoff -> verifies `GATE_TIMEOUT` aborts cleanly and fails closed without hanging workers.

### 4. Pre-Audit Packet Hygiene Checklist (Eliminating Round-2 Bounces)
Before launching a Clean-Room `reality-checker` sub-agent on `docs/qa/<KEY>/`, verify:
1. [ ] **Specialist Reviews Re-Stamped:** `api-specialist-review.md`, `ui-specialist-review.md`, and `message-to-reality-checker.md` all cite the **current merged commit SHA**, current test counts, and exact current screenshot filenames (zero stale SHAs or deleted Round-0 filenames).
2. [ ] **Complete Verbatim Test & Coverage Logs (`unit-test-results.txt`):** Contains both the full suite run and the targeted per-module coverage table proving `>=95%` coverage on every touched file and `0` warnings (never overwrite Python backend coverage logs when appending frontend or docs tests).
3. [ ] **Complete Verbatim Static Gate Logs (`build-or-typecheck.txt`):** Contains verbatim command headers and exit-0 output for every gate claimed (`check-migrations`, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `eslint --report-unused-disable-directives . --max-warnings 0`, `tsc -b`, `vite build`, and `check_no_dashes`).
4. [ ] **Zero Secret Leaks & Zero Em/En-Dashes:** Any test API keys used during live benchmarking are redacted (`AQ....REDACTED`, `sk-proj-...REDACTED`) with raw secret-scan output (`0` matches) recorded in `live-fullstack-proof.txt`, and `check_no_dashes` exits `0`.
5. [ ] **Manifest Computed Last (`changed-files-manifest.txt`):** Generated via `sha256sum` across all modified files in `git-diff.patch` + `docs/qa/<KEY>/` *after* all markdown reviews and messages are finalized, and verified with `sha256sum -c` (`0` mismatches).

### 5. Dash CI Verification & Dual-Gate `complete_work` Closure
- After specialist reviews and `docs/qa/<KEY>/` packets are finalized for the wave:
  1. Commit and push `.wiki` (if modified) and `main` (never staging runtime artifacts like `.backup_schedule.json` or `backups/`).
  2. Poll `https://dash.hackedyour.info/api/status?query=<repo>` (without `&sha=`) until the CI run completes **100% GREEN**.
  3. Execute the **Dual-Gate Transition Procedure** for each ticket:
     - **Close First (`complete_work`)** passing `summary_markdown`, `to_state: "Done"`, and the structured `verification_proof` object (triggering Kanban's native `agency-reality-checker-done-gate`) **AND** concurrently run the Clean-Room `reality-checker` sub-agent (`invoke_subagent(TypeName="reality-checker", Model="inherit")` on Hydrogen/Carbon, or legacy `Model="flash"` alias if mapped to Hydrogen).
     - **Anti-Rubber-Stamp Clean-Room Rules (ZERO EXCEPTIONS):**
       1. **Strictly 1 ticket per Clean-Room `reality-checker` invocation** - NEVER batch multiple tickets into one `reality-checker` sub-agent.
       2. **Zero leading/affirming priming** - NEVER tell `reality-checker` that `"CI is 13/13 green"`, `"all criteria passed"`, or `"specialist reviews approved"` in the dispatch prompt. Give it ONLY the ticket identifier, the path to the authoritative ticket specification, and `docs/qa/<KEY>/`, and let it audit cold from primary source & test files.
       3. **Authoritative Ticket Spec First** - Always provide the full Kanban ticket spec (or cached YAML/Markdown spec) so `reality-checker` audits against the actual Definition of Done rather than the builder's `message-to-reality-checker.md`.
     - If **either** gate fails (`FAILED`, `NEEDS_WORK`, `GATE_TIMEOUT`, or rejected transition), immediately reopen the ticket (`transition_ticket` -> `In Progress`), remediate, and re-run both gates.
     - Format the final verification summary with a **Delta Report** followed by **two separate Reality-Checker report sections under Markdown headers at the end** (`## Delta Report`, `## Gate A: Native Kanban \`agency-reality-checker-done-gate\` Report`, `## Gate B: Clean-Room \`reality-checker\` Sub-Agent Report`):
     ```json
     {
       "qa_dir": "docs/qa/<KEY>",
       "artifacts": [
         "docs/qa/<KEY>/unit-test-results.txt",
         "docs/qa/<KEY>/build-or-typecheck.txt",
         "docs/qa/<KEY>/live-fullstack-proof.txt",
         "docs/qa/<KEY>/api-specialist-review.md",
         "docs/qa/<KEY>/ui-specialist-review.md"
       ],
       "reality_checker": {
         "verdict": "READY",
         "grade": "A",
         "report_path": "docs/qa/<KEY>/reality-checker-report.md"
       },
       "ci_run_url": "https://github.com/ThumbsUp-HQ/kanban/actions/runs/<RUN_ID>"
     }
     ```

---

## Forensic Proof Packet Architecture (Full Proofs, Not Summaries)

Because `reality-checker` is a skeptical QA role that evaluates evidence passively without executing commands or visiting live URLs, the implementing sub-agent's job is to produce **indisputable, forensically auditable proof** that every requirement in the ticket was satisfied.

### Required Proof Directory Structure

For every ticket `<TICKET_ID>` (e.g., `PROJ-3`), the implementing sub-agent must create and populate:

```text
docs/qa/<TICKET_ID>/
├── git-diff.patch                   # Complete unified git diff of all changes for this ticket
├── changed-files-manifest.txt       # List of created/modified files with SHA-256 hashes and line counts
├── unit-test-results.txt            # Full, unedited stdout/stderr from running the feature unit tests
├── build-or-typecheck.txt           # Full, unedited compiler/bundler/linter output (if applicable)
├── artifacts/                       # Any ticket-specific raw outputs (HTTP captures, JSON schemas, screenshots)
│   └── ...
└── message-to-reality-checker.md    # Optional: Context note resolving rhetorical vs. literal phrasing
```

### The "Message to Reality-Checker" Mechanism

Tickets occasionally contain rhetorical phrasing, architectural shorthand, or UI-oriented template sections that do not apply 1:1 to a pure backend/library ticket (for example, a ticket referencing a metaphorical "rocket" or `reality-checker` looking for responsive mobile screenshots on a CLI Python module).

- The implementing sub-agent may include `docs/qa/<TICKET_ID>/message-to-reality-checker.md` (and/or a dedicated `## Message to Reality-Checker` section in its completion message).
- This message explains any discrepancy between rhetorical wording and literal engineering reality, mapping each ticket requirement to the exact file and line in `docs/qa/<TICKET_ID>/`.

---

## Step-by-Step Agent Manager Execution Lifecycle

```mermaid
flowchart TD
    A["1. Read Ticket (read_ticket) & Move to In Progress (begin_work)"] --> B["2. Assign to Implementation Sub-Agent (Gemini 4 Hydrogen / Carbon)"]
    B --> C["3. Sub-Agent Implements Feature + Unit Tests & Writes Forensic Proof Packet to docs/qa/<TICKET_ID>/"]
    C --> D{"Did Sub-Agent Close Ticket Prematurely?"}
    D -- Yes --> E["Reopen Immediately to In Progress (transition_ticket)"]
    D -- No --> F["Enforce Specialist Reviews & Verify Proof Packet in docs/qa/<TICKET_ID>/"]
    E --> F
    F --> G["4. Dual-Gate QA: Close Ticket via complete_work (Native agency-reality-checker-done-gate) AND Run Clean-Room reality-checker Concurrently"]
    G --> H{"Did BOTH Gates Pass (Grade-A READY)?"}
    H -- "No (Either Gate Failed)" --> I["Reopen Immediately (transition_ticket -> In Progress), Post Delta + Dual Critiques & Return to Sub-Agent"]
    I --> C
    H -- "Yes (Both Gates READY)" --> J["5. Keep Ticket Done; Publish Delta Report + Two Separate Reality-Checker Report Sections"]
    J --> K["6. Optional: Assign Coverage Sub-Agent to Reach >=95% Unit Coverage"]
    J --> L["7. If Any Gaps Exposed -> Create New Ticket (kanban-ticket skill)"]
```

### Step 1: Initialize & Assign Ticket

1. Call `read_ticket` to fetch the authoritative ticket specification.
2. Call `begin_work` to move the ticket to `In Progress` and record that an implementation sub-agent is being assigned.
3. Launch the implementation sub-agent (on Gemini 4 Hydrogen by default, or Gemini 4 Carbon for non-Hydrogen roles) with:
   - The verbatim ticket text.
   - Explicit instructions to:
     - Implement the scoped feature and its unit tests.
     - Populate `docs/qa/<TICKET_ID>/` with full, unedited forensic evidence (`git-diff.patch`, `unit-test-results.txt`, relevant artifacts, and optional `message-to-reality-checker.md`).
     - **Never** close the Kanban ticket itself.
     - **Never** spawn recursive sub-agents.

### Step 2: Receive Sub-Agent Output, Enforce Specialist Gates & Open-Ticket Gate

When the implementing sub-agent reports completion:
1. Call `read_ticket` to check the ticket's current state on the board.
2. If the sub-agent called `complete_work` or transitioned the ticket to `Done`/`Completed`, **immediately reopen it** by calling `transition_ticket` with `state_name="In Progress"` and a comment noting that the ticket awaits specialist and Dual-Gate `reality-checker` verification.
3. **Enforce Mandatory Project Specialist Reviews BEFORE Dual-Gate QA (Native Sub-Agent Invocation):**
   - **UI Changes:** Invoke the `ui-designer` or `ux-architect` custom sub-agent **natively by `TypeName`** (`invoke_subagent(TypeName="ui-designer", Model="inherit")` or `TypeName="ux-architect"` when running on Hydrogen/Carbon, or legacy `Model="flash"` alias if mapped to Hydrogen, defined in `../../agents/` - never via `TypeName="self"` proxy file-reading) to review the UI diff and screenshots. If issues are found, return them to the implementing sub-agent; once approved, save the verbatim review to `docs/qa/<TICKET_ID>/ui-specialist-review.md`.
   - **API / MCP Changes:** Invoke **both** the `backend-architect` (or `api-tester`) custom sub-agent **and** the `ui-designer` (or `ux-architect`) custom sub-agent **natively by `TypeName`**. Remediate any cited findings and save verbatim approvals to `docs/qa/<TICKET_ID>/api-specialist-review.md` and `docs/qa/<TICKET_ID>/ui-specialist-review.md`.
4. Verify that `docs/qa/<TICKET_ID>/` contains all raw proof files (not summaries), including required specialist reviews.

### Step 3: QA Gate - Dual-Gate Transition Procedure (Native Gate + Clean-Room `reality-checker`)

Once specialist reviews and the `docs/qa/<TICKET_ID>/` proof packet are complete, run **both** reality-checker gates concurrently:

1. **Gate A - Close First via `complete_work` (Native `agency-reality-checker-done-gate`):**
   - Call `complete_work` on the ticket first (passing `to_state: "Done"`, the proof manifest, and `summary_markdown`), which triggers Kanban's native `agency-reality-checker-done-gate` workflow hook.
2. **Gate B - Run Clean-Room `reality-checker` Concurrently (`invoke_subagent`):**
   - In the same step/turn, invoke the registered read-only `reality-checker` custom sub-agent **natively by `TypeName`** (`invoke_subagent(TypeName="reality-checker", Model="inherit")` when running on Gemini 4 Hydrogen or Gemini 4 Carbon, or `Model="flash"` only as the legacy Antigravity `invoke_subagent` enum alias if mapped to Hydrogen).
   - Do **NOT** read `../../agents/reality-checker.md` into the parent context, do **NOT** instruct the sub-agent to `read_file` its own `.md` file on Turn 1, and do **NOT** rely on prompt-level `"DO NOT run shell commands"` band-aids: `.agents/agents/reality-checker.md` boots directly as the child's **System Prompt** with a hard harness sandbox (`subagent: true`, `mainAgent: false`, `model: inherit`, `commandExecutionPolicy: "off"`, `tools: [read_file, send_message]`).
   - *(Fallback for Harnesses Without Custom Subagent Registries, e.g., Codex):* Spawn a read-only fast-model review worker seeded with [`references/reality-checker.md`](./references/reality-checker.md).
   - Pass Clean-Room `reality-checker` **only** the task-specific audit payload in `Prompt`:
     - The **verbatim Kanban ticket text** (or ticket identifier if `kanban` MCP `read_ticket` is mounted, plus any comment requirement deltas).
     - The **exact path and manifest of `docs/qa/<TICKET_ID>/`** (`git-diff.patch`, `changed-files-manifest.txt`, `unit-test-results.txt`, `build-check.txt` / `build-or-typecheck.txt`, `api-specialist-review.md`, `ui-specialist-review.md`, and `screenshots/*.png`) so `reality-checker` reads every proof artifact, source file, and screenshot directly from disk.
     - The implementing sub-agent's **Message to Reality-Checker** (`docs/qa/<TICKET_ID>/message-to-reality-checker.md`, if present).
     - Reminder note on scope: feature unit tests and touched-file `>=95%` coverage in `unit-test-results.txt` are verified per ticket, while repo-wide global coverage gates are enforced by CI.

### Step 4: Act on Dual-Gate Verdicts & Required Report Structure

- **If EITHER Gate A (`agency-reality-checker-done-gate`) OR Gate B (Clean-Room `reality-checker`) returns `FAILED`, `NEEDS WORK` (`NEEDS_WORK`), `GATE_TIMEOUT`, or rejects closure**:
  1. **Immediately reopen the ticket** by calling `transition_ticket` with `to_state="In Progress"` (fail-closed invariant: never leave a ticket in `Done` if either gate failed).
  2. Post the Dual-Gate verdict as a comment on the ticket (`transition_ticket` to `In Progress` or `update_ticket` with the report in `comment`).
  3. Send the full critique from both gates back to the implementing sub-agent, instructing it to fix every cited issue and update `docs/qa/<TICKET_ID>/`.
  4. When the sub-agent responds with updated proof, re-run the Dual-Gate Transition Procedure (Step 3).

- **If BOTH Gates Certify Grade-A `READY`**:
  1. Keep the ticket in `Done` (or ensure `complete_work` reflects final proof if amended).
  2. Produce a **Delta Report** followed by **two separate Reality-Checker report sections under explicit Markdown headers at the end** using this structure:
     ```markdown
     ## Delta Report
     - **Gate A (`agency-reality-checker-done-gate`) Verdict:** READY (Grade A)
     - **Gate B (Clean-Room `reality-checker`) Verdict:** READY (Grade A)
     - **Cross-Gate Delta:** [Any findings, discrepancies, or remediations verified between Gate A and Gate B; or "None - full parity across both gates."]

     ## Gate A: Native Kanban `agency-reality-checker-done-gate` Report
     [Verbatim native gate verdict, checks, and transition result]

     ## Gate B: Clean-Room `reality-checker` Sub-Agent Report
     [Verbatim Clean-Room reality-checker audit report]
     ```

### Step 5: Post-Completion 95% Unit Coverage Delegation

- After a ticket (or group of related feature tickets) passes `reality-checker` and is marked `Done` (or right after feature implementation), check whether unit test coverage for the affected module meets the **>=95%** engineering standard.
- If coverage is below 95%, spawn a dedicated unit-test coverage sub-agent tasked solely with expanding fast clean-DB unit tests (using `SAVEPOINT` isolation and `FixtureLLMProvider` fixtures) to achieve >=95% coverage without altering production behavior.

### Step 6: Continuous Gap Ticket Creation

- Whenever an implementation sub-agent or `reality-checker` uncovers:
  - A missing feature or unstated dependency,
  - A security boundary gap,
  - An untested integration path or missing regression test,
- Immediately create a new ticket via `create_ticket` formatted according to the [`kanban-ticket`](../kanban-ticket/SKILL.md) skill.
