# Example: Stock `/swarm` Kanban Flow with Helium Workers & `ticket-closer`

This walkthrough shows the minimal Kanban overlay on top of stock `/swarm`: you remain the Coordinator/Leader on your active model, while `@worker_<ticket>`, optional `@validator_<ticket>`, `@merge-ci`, and `ticket-closer` all run on **Gemini Helium** (never Hydrogen).

## 1. Triage Tickets & Start the Swarm

1. **Read Full Ticket + All Comments:**
   - `search_tickets(project="KAN", lod="low")` -> pick disjoint tickets (e.g., `KAN-875`, `KAN-876`).
   - `read_ticket(identifier="KAN-875", lod="full")` -> read the entire body and **ALL comments in full** (no `comments_limit`).
   - `begin_work(identifier="KAN-875", ttl_seconds=3600, plan_markdown="...")`
2. **Spawn Swarm Roles on `gemini-helium-low`:**
   - Name the swarm: `swarm{action:"title", title:"KAN-875 & KAN-876"}`
   - Add `@merge-ci`:
     ```json
     {
       "action": "add",
       "name": "merge-ci",
       "model": "gemini-helium-low",
       "brief": "You are merge-ci. Wait for workers to hand you ready branches. For each branch: merge into main, run the build/tests, refresh docs/qa/<KEY>/changed-files-manifest.txt last (if used), push remote(s) and confirm mirror parity, verify CI passes, and post @coordinator [done] merged <KEY> (<SHA>)."
     }
     ```
   - Add `@worker_kan-875` (`workspace: "share"` - lowercase roster name `<=24` chars):
     ```json
     {
       "action": "add",
       "name": "worker_kan-875",
       "model": "gemini-helium-low",
       "workspace": "share",
       "brief": "You own KAN-875 (Target Files: ...). Do not touch other files and never call complete_work. Meet every literal clause of this Definition of Done: <exact ticket spec>. Write tests/proofs to docs/qa/KAN-875/ (and UI screenshots if applicable), commit on your branch, and post @merge-ci ready with your branch/commit summary. Then wait on the board in case the Kanban gate sends back revision items."
     }
     ```
   - *(Optional)* Add `@validator_kan-875` (`model: "gemini-helium-low"`) **only** when pre-screening a complex/UI-heavy ticket or conserving attempts near a gate lockout; otherwise skip it and let `@worker_kan-875` go straight to `@merge-ci` and test against the real gate.
   - *(If `swarm_narrator` / `swarm_monitor` are installed, add them pinned to `model: "gemini-helium-low"`.)*
   - Show the user the `open_board` line returned by `swarm`.

## 2. Spawn Persistent `ticket-closer` Subagent (Helium + Kanban MCP)

Because `/swarm` `add` workers do not mount MCP tools, register and launch one persistent `ticket-closer` subagent on `Gemini Helium (Low)`:

```python
define_subagent(
    Name="ticket-closer",
    Description="Serial 1-at-a-time Kanban gate closer using Kanban MCP tools.",
    SystemPrompt=(
        "You close pushed Kanban tickets strictly 1 at a time using Kanban MCP tools. "
        "Before calling complete_work, verify search_tickets(project='<PROJ>', gate_status='pending', lod='low') has total == 0. "
        "If complete_work returns pending_agent_gate, use schedule(DurationSeconds=120, ...) then 45-60s polls (never shell sleep). "
        "When a ticket reaches Done, report Done to parent and immediately submit the next queued ticket. "
        "When a ticket is rejected / NEEDS_WORK / GATE_TIMEOUT, call read_ticket(identifier='<KEY>', lod='full') to read ALL comments in full, "
        "send the verbatim gate rejection message back to parent via send_message, and immediately submit the next queued ticket."
    ),
    EnableMCPTools=True,
    EnableWriteTools=False,
)
invoke_subagent(
    TypeName="ticket-closer",
    Role="Kanban Gate Closer",
    Model="Gemini Helium (Low)",
    Prompt="Stand by to close pushed KAN tickets serially 1 at a time. First ready ticket: KAN-875 (commit <SHA>, proof in docs/qa/KAN-875/).",
)
```

## 3. Handling Gate `Done` vs. `NEEDS_WORK` Bounces

- **When `ticket-closer` reports `KAN-875 -> Done`:**
  - Kill the sleeping worker to free its `share` worktree:
    `swarm{action:"kill", name:"worker_kan-875"}`
- **When `ticket-closer` reports `KAN-875 -> NEEDS_WORK` with the gate's comment:**
  - Hand the exact gate message directly back to `@worker_kan-875` on the board:
    ```json
    {
      "text": "@worker_kan-875 Kanban gate returned NEEDS_WORK on KAN-875. First run `git rebase main` to sync your branch with main, then fix every item below, refresh docs/qa/KAN-875/, commit, and hand back to @merge-ci:\n\n<verbatim gate findings>"
    }
    ```
  - If `@worker_kan-875` bounces twice on the same issue, asks confused questions, or is approaching a gate retry lockout, upgrade its model in-place before waking it:
    `swarm{action:"model", name:"worker_kan-875", model:"gemini-helium-high"}` (or `"gemini-4-carbon-medium"` for genuinely hard tickets).
