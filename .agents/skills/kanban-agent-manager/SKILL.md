---
name: kanban-agent-manager
description: "Minimal Kanban layer on top of stock /swarm: keeps the session leader as coordinator, pins all workers/validators/merge-ci/ticket-closer to Gemini Helium (never Hydrogen), routes slow single-concurrency Kanban gate rejections directly back to the responsible @worker_<ticket>, and closes tickets serially via ticket-closer."
---

# Kanban Agent Manager (Minimal `/swarm` Overlay)

Thin Kanban lifecycle layer on top of stock `/swarm`. Follow stock `/swarm` mechanics (`swarm`, `post_message`, `read_board`, `swarm_wait`, standard `narrator`/`monitor` if available, and disjoint file ownership) with only the additions below to handle Kanban tickets and the slow, single-concurrency `reality-checker` Kanban gate.

Tickets follow [`../kanban-ticket/SKILL.md`](../kanban-ticket/SKILL.md). Read [`../kanban-admin/SKILL.md`](../kanban-admin/SKILL.md) before touching any live Kanban admin surface - **weakening, bypassing, or altering gate difficulty is strictly forbidden**.

---

## 1. Model Policy: Leader + Helium Everywhere (Zero Hydrogen)

- **Coordinator / Swarm Leader (`you`):** Stay on the user's active conversation model (for example, Gemini Carbon). Do **not** switch your own model on startup, and do **not** write feature code yourself.
- **All Other Roles (`Gemini Helium`):** Explicitly pin every `/swarm` worker and subagent to **Gemini Helium** (or the lowest acceptable mainstream fast model in Claude Code / Codex):
  - **Antigravity `/swarm` `add`:** `model: "gemini-helium-low"`
  - **Antigravity `invoke_subagent`:** `Model: "Gemini Helium (Low)"` (never `Model: "inherit"` from a Carbon/Neon leader, which clones the expensive leader model)
  - **Claude Code / Codex:** `haiku` / lowest mainstream fast execution model
- **Hard Ban on Hydrogen:** **Never use Gemini Hydrogen (`gemini-4-hydrogen-*` / `Gemini Hydrogen (*)`).**
- **Cheap Retries vs. Escalation:** Helium can retry ~30x against the Kanban gate for the cost of one frontier Carbon pass. Let Helium workers iterate on gate `NEEDS_WORK` feedback by default. Escalate a specific worker (`gemini-helium-medium` -> `gemini-helium-high` -> `gemini-helium-xhigh`, or `gemini-4-carbon-medium`) via `swarm{action:"model", name:"...", model:"..."}` only when:
  1. Ticket complexity genuinely requires heavy multi-file architectural synthesis,
  2. The worker asks nonsensical questions or repeats the exact same mistake across 2 gate bounces, or
  3. The ticket is approaching a Kanban gate retry/lockout cap (`rework_rejection_streak`).

---

## 2. Roles & Lifecycle (Close to Stock `/swarm`)

Swarm coding finishes quickly; the Kanban gate (running a local LLM with read-only repo access on a GB-10 supercomputer) evaluates **1 ticket at a time** and defaults to `NEEDS WORK` unless exact ticket verbiage and visual/test proofs are met. Keep each ticket's worker asleep (`waiting` = `0` tokens) until the gate certifies `Done` so gate rejections go straight back to the worker who built it.

| Role | Where It Runs | Model | Responsibility |
| :--- | :--- | :--- | :--- |
| **`coordinator` (you)** | Main session | Session model (e.g. Carbon) | Triages tickets (`read_ticket` w/ full comments), calls `begin_work`, assigns disjoint tickets, bridges `ticket-closer` bounces back to `@worker_<ticket>`, kills workers after `Done`. |
| **`@worker_<ticket>`** | `/swarm` `add` (`workspace: "share"`) | `gemini-helium-low` | Lowercase roster name `<=24` chars (e.g., `worker_kan-875` for `KAN-875`). Implements exact ticket spec, unit tests, and `docs/qa/<KEY>/` proof/screenshots on its branch. Sleeps in `waiting` after merge until gate returns `Done`, fixing any gate bounces in-place. |
| **`@validator_<ticket>`** *(optional)* | `/swarm` `add` (`inherit` workspace) or `invoke_subagent(TypeName="reality-checker")` | `gemini-helium-low` | **Optional - do not spawn by default** (saves tokens when Helium can test against the real gate directly). Add `validator_kan-875` (or run native read-only `reality-checker` subagent) only for tricky/UI-heavy tickets or before a final gate attempt near lockout. Reports findings to `@worker_<ticket>`; never edits files. |
| **`@merge-ci`** | `/swarm` `add` (default workspace) | `gemini-helium-low` | Persistent `waiting` worker. Merges ready worker branches onto `main`, runs build/tests, refreshes `docs/qa/<KEY>/changed-files-manifest.txt` if present, pushes remote(s), verifies CI is green, and posts `@coordinator [done] merged <KEY> (<SHA>)`. |
| **`ticket-closer`** | Persistent MCP subagent (`define_subagent` w/ `EnableMCPTools=True, EnableWriteTools=False`) | `Gemini Helium (Low)` | Last in line. `/swarm` `add` workers do not mount MCP tools, so run `ticket-closer` as a Helium MCP subagent. Drains pushed tickets through `complete_work` **1 at a time** and reports `Done` or verbatim gate rejections back to `coordinator` via `send_message`. |

*(If `swarm_narrator` or `swarm_monitor` is in your skill list, add `narrator` / `monitor` per stock `/swarm`, pinned to `model: "gemini-helium-low"`.)*

---

## 3. Minimal Kanban Ticket Loop

```mermaid
flowchart LR
    L["Coordinator (Leader)"] -->|"swarm add (share)"| W["@worker_kan-875 (Helium)"]
    W -.->|"optional pre-check"| V["@validator_kan-875 / reality-checker (Helium)"]
    V -.->|"fixes"| W
    W -->|"branch ready"| M["@merge-ci (Helium)"]
    M -->|"merged & pushed"| L
    L -->|"queue <KEY>"| C["ticket-closer (Helium MCP Subagent, 1-at-a-time)"]
    C -->|"Done"| K["Coordinator kills @worker_kan-875"]
    C -->|"NEEDS_WORK (full gate comment)"| L
    L -->|"hand gate message back"| W
```

### Step 1: Triage & Assign Disjoint Tickets
1. Scan open work with `search_tickets(project="<PROJ>", lod="low")`.
2. Before updating, starting, or re-assigning any ticket, call `read_ticket(identifier="<KEY>", lod="full")` and **read ALL comments in full** (never pass `comments_limit` - comments hold bounce forensics and scope rulings that override the initial body).
3. Pick non-overlapping tickets (disjoint `Target Files` so parallel workers never touch the same file; keep queued unclosed tickets reasonable, e.g., `<= 6-8` in flight, so worktrees do not pile up behind the slow gate).
4. Call `begin_work(identifier="<KEY>", ttl_seconds=3600, ...)` and spawn `worker_<lowercase-key>` (`model: "gemini-helium-low"`, `workspace: "share"`) with the exact ticket requirements, Definition of Done verbiage, and required proof artifacts/screenshots.
   - **Never allow workers to call `complete_work`.** If a ticket is closed prematurely, reopen it immediately (`transition_ticket` -> `In Progress`).

### Step 2: Build, Optional Validation, & Merge
1. `@worker_<ticket>` implements the ticket, runs tests/lints (redirecting verbose logs to `docs/qa/<KEY>/` when required by the ticket spec), captures required UI screenshots, commits on its worktree branch, and `@mentions` `@validator_<ticket>` (if assigned) or `@merge-ci`.
2. If an optional validator or native specialist (`backend-architect`, `ux-architect`, `ui-designer`, `security-engineer`, `reality-checker`) is needed, invoke it **natively by `TypeName`** on `Model="Gemini Helium (Low)"` (or external sandboxed `codex exec -s read-only -` for OpenAI Codex clean-room validation; never spawn a generic agent to `read_file` a persona `.md`, and never modify the verbatim `Reality Checker` prompt).
3. `@merge-ci` merges the worker branch into `main`, verifies the build/manifest and remote sync (if dual-remote, verify primary and mirror `main` SHAs match so the gate reads the pushed commit), ensures CI passes, and notifies `@coordinator`. Meanwhile `@worker_<ticket>` stays in `waiting` (`0` tokens).

### Step 3: Serialized `ticket-closer` & Bounce-Back to Responsible Worker
Because the GB-10 Kanban gate analyzes serially, `ticket-closer` stays online after coding finishes to close the tail **strictly 1 ticket at a time**:
1. **Check Gate Idle (`concurrency = 1`):** Call `search_tickets(project="<PROJ>", gate_status="pending", lod="low")`. If `total > 0`, arm `schedule(DurationSeconds=60, Prompt="Poll pending Kanban gate")` and end turn (never use shell `sleep`, and never submit concurrent `complete_work` calls).
2. **Submit 1 Ticket:** When `total == 0`, call `complete_work(identifier="<KEY>", to_state="Done", ...)` for a single ticket (never batch `identifiers[]`). If `complete_work` returns `status: pending_agent_gate` after its inline hold, arm `schedule(DurationSeconds=120, Prompt="Check pending gate for <KEY>")` (then `45-60s` polls) and end turn.
3. **On `Done`:** Report `<KEY> -> Done` to `coordinator` (and immediately submit the next queued ticket). `coordinator` runs `swarm{action:"kill", name:"worker_<lowercase-key>"}` (and any `validator_<lowercase-key>`) to clean up its worktree.
4. **On Rejection / `NEEDS_WORK` / `GATE_TIMEOUT`:**
   - The server records `audit_comment_id`, plain-text `reason_preview`, and `grade` on gate activity events; `ticket-closer` must still call `read_ticket(identifier="<KEY>", lod="full")` to capture the **entire verbatim gate verdict comment**, send `<KEY>` + the verbatim gate feedback to `coordinator` via `send_message`, and immediately move on to submit the next ready ticket so the gate never sits idle.
   - `coordinator` hands the verbatim gate rejection message directly back to `@worker_<lowercase-key>` on the `/swarm` board (escalating the worker's model first if it has bounced twice on the same issue or is nearing a gate attempt lockout).
   - **Worker Bounce Sync Rule:** Because `main` may have advanced while `@worker_<lowercase-key>` slept, the worker **must first sync with `main`** (`git rebase main`), fix every literal wording/code/screenshot gap cited by the gate, refresh `docs/qa/<KEY>/`, commit, and hand back to `@merge-ci` for push and re-queueing to `ticket-closer`.

---

## 4. Safety Guardrails
- **Protected `👍kanban` Instance (`test kanban` / `inferrence1` / `192.168.1.101` / `k.hackedyour.info`):** Never run destructive actions or automated test suites against this live pre-production instance or its `thumbsUpKanban*` MCP servers; use local hermetic fixtures.
- **Immutable Gate & `Reality Checker`:** Never alter, condense, or soften `Reality Checker` instructions or Kanban transition gates ([`./references/reality-checker.md`](./references/reality-checker.md)).
- **Gap Tickets:** When implementation exposes an out-of-scope bug or test gap, deduplicate with `search_tickets` first and create/update a [`kanban-ticket`](../kanban-ticket/SKILL.md) ticket.

## References & Examples
- [`./references/reality-checker.md`](./references/reality-checker.md) - Verbatim read-only `Reality Checker` prompt for optional local validation or boards without a native gate.
- [`./examples/single-ticket-and-canary-swarm.md`](./examples/single-ticket-and-canary-swarm.md) - Concrete `/swarm` + `@worker_<ticket>` + `@merge-ci` + `ticket-closer` bounce-back walkthrough on Gemini Helium.
- [`./examples/fullstack-monorepo-wave.md`](./examples/fullstack-monorepo-wave.md) - Optional repo-specific proof-packet & dual-remote tips for monorepos.
